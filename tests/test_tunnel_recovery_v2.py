"""Isolated fault injection for public tunnel recovery. No external service."""
from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys
from pathlib import Path
import socket
import ssl
import subprocess
import threading
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import URLError

from test_tunnel_reconnect import load_launcher, _FakeSSH
from open_computeruse import tunnel_network as net
from open_computeruse.tailscale_funnel import TailscaleFunnelManager


@contextmanager
def harness():
    la = load_launcher()
    with TemporaryDirectory() as tmp, patch.object(la, "APP_DIRECTORY", Path(tmp)), \
            patch.object(la, "getproxies", return_value={}):
        yield la, Path(tmp) / ".state" / "ssh-v2" / "tunnel.log"


def test_health_weak_link_throttles_and_drops_without_false_disconnect():
    # A real loopback HTTP peer throttles successful replies and drops two
    # consecutive connections; a third success must reset the miss counter.
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            calls.append(1)
            if len(calls) in {2, 3, 5, 6}:
                self.close_connection = True
                try: self.connection.shutdown(socket.SHUT_RDWR)
                except OSError: pass
                return
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"supportedVersions": ["2026-07-28"]}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            # Slow delivery (~100 B/s), but well within the 3-second socket timeout.
            for start in range(0, len(body), 8):
                self.wfile.write(body[start:start+8])
                self.wfile.flush()
                time.sleep(.05)
        def log_message(self, *_): pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True); worker.start()
    try:
        with harness() as (la, log):
            original = la.gateway_is_ready
            stop, attempt_done, reconnect, healthy = (threading.Event() for _ in range(4))
            reports = []
            def probe(url):
                if len(calls) >= 7:
                    stop.set()
                    return False
                return original(url)
            with patch.multiple(la, gateway_is_ready=probe, report=lambda *a: reports.append(a),
                                backend_is_ready=lambda: True, GATEWAY_PROBE_OK_SECONDS=.01,
                                GATEWAY_PROBE_FAIL_SECONDS=.01, GATEWAY_RECONNECT_WINDOW_SECONDS=0):
                la.confirm_gateway(f"http://127.0.0.1:{server.server_port}/mcp",
                                   Mock(poll=lambda: None), stop, attempt_done, reconnect, 0,
                                   gui=True, healthy=healthy)
            assert len(calls) == 7 and healthy.is_set() and not reconnect.is_set()
            assert reports == [(True, "online")]
            assert log.read_text(encoding="utf-8").count("Public HTTPS entry probe failed") == 4
    finally:
        server.shutdown(); server.server_close(); worker.join(2)


def test_probe_timeout_three_seconds_and_reason_codes():
    assert net.PROBE_TIMEOUT == 3.0
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(3.4)
        def log_message(self, *_): pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True); worker.start()
    try:
        with harness() as (la, _):
            started=time.monotonic()
            ready, reason=la._public_probe(f"http://127.0.0.1:{server.server_port}/mcp","full")
            elapsed=time.monotonic()-started
            assert not ready and reason=="connect-timeout"
            assert 2.8 <= elapsed <= 4.5
    finally:
        server.shutdown(); server.server_close(); worker.join(2)
    samples = [
        (URLError(socket.gaierror(11001,"test")), "dns-failed"),
        (TimeoutError("test"), "connect-timeout"),
        (ssl.SSLError("test"), "tls-failed"),
        (ConnectionRefusedError("test"), "node-refused"),
        (OSError("Tunnel connection failed: 407 Proxy Authentication Required"),"proxy-blocked"),
        ("Host key verification failed.","ssh-security"),
        ("Permission denied (publickey).","ssh-security"),
    ]
    for error, reason in samples: assert net.classify_failure(error)==reason


def test_primary_eight_retries_then_funnel_without_duplicate_budget():
    with harness() as (la, log):
        stop=threading.Event()
        gateway=SimpleNamespace(host="example.invalid",port=22,origin="https://example.invalid")
        spawned=[]; reports=[]; backup=Mock(return_value="fallback-disabled")
        def spawn(_):
            child=_FakeSSH(); child._returncode=255; child.stderr.close(); spawned.append(child); return child
        wait=Mock(return_value=False)
        with patch.multiple(la,start_ssh=spawn,backend_is_ready=lambda:True,
                            compute_backoff=lambda *_a,**_k:0,report=lambda *a:reports.append(a),
                            supervise_fallback=backup,wait_for_recovery=wait,ssh_proxy=lambda *_:None):
            la.supervise_tunnel(gateway,None,stop,"https://example.invalid/private/mcp")
        assert len(spawned)==1+la.MAX_RECONNECTS==9
        assert [entry[-1] for entry in reports if entry[1]=="reconnecting"]==list(range(1,9))
        backup.assert_called_once()
        assert wait.call_args.kwargs["fallback_reason"]=="fallback-disabled"
        assert "retry=8" in log.read_text(encoding="utf-8")


def test_outage_budget_rearms_only_after_network_returns():
    with harness() as (la, log):
        stop=threading.Event()
        gateway=SimpleNamespace(host="example.invalid",port=22)
        readings=iter([False,False,True])
        with patch.multiple(la,_network_available=lambda *_:next(readings),RECOVERY_WAIT_SECONDS=.01,report=Mock()):
            assert la.wait_for_recovery(gateway,None,stop,gui=True,reason="connect-timeout",fallback_reason="fallback-disabled")
            la.report.assert_any_call(True,"failed-waiting","connect-timeout",8)
        assert "Network recovered" in log.read_text(encoding="utf-8")


def test_funnel_uses_verified_address_and_owns_only_automatic_route():
    with harness() as (la, log):
        stop=threading.Event(); trace=[]
        ext={"public_url":"https://node.demo.ts.net","mcp_url":"https://node.demo.ts.net/mcp",
             "funnel_running":True,"fallback_owned":True}
        def admin(action, mode):
            trace.append((action, mode));return {"ok":True,"tunnel_extension":ext}
        probes=iter([(False,"connect-timeout"),(True,""),(False,"connect-timeout"),(False,"node-refused"),(True,"")])
        reports=[]
        def probe(*_):
            try: return next(probes)
            except StopIteration: stop.set();return False,"connect-timeout"
        with patch.multiple(la,hub_funnel_call=admin,fallback_enabled=lambda:True,
                            _public_probe=probe,report=lambda *a:reports.append(a),
                            GATEWAY_PROBE_OK_SECONDS=.01,GATEWAY_PROBE_FAIL_SECONDS=.01):
            assert la.supervise_fallback(stop,"safe",gui=True)=="stopped"
        assert trace[0]==("fallback-start","safe") and trace[-1]==("fallback-stop","safe")
        assert reports==[(True,"reconnecting","fallback-trying",8),(True,"fallback-online","https://node.demo.ts.net/mcp")]
        content=log.read_text(encoding="utf-8")
        assert "public address switched" in content
        assert "node.demo.ts.net" not in content
        assert "reason=connect-timeout" in content
        # A manual Funnel is reused rather than stopped.
        ext["fallback_owned"]=False;trace.clear();reports.clear();stop.clear()
        with patch.multiple(la,hub_funnel_call=admin,fallback_enabled=lambda:True,
                            _public_probe=lambda *_:(stop.set() or False,"gateway-check"),
                            report=lambda *a:reports.append(a)):
            assert la.supervise_fallback(stop,"full",gui=True)=="stopped"
        assert not any(x[0]=="fallback-stop" for x in trace)


def test_funnel_failure_and_opt_out_dont_report_online():
    with harness() as (la, log):
        stop=threading.Event()
        ext={"public_url":"https://node.demo.ts.net","mcp_url":"https://node.demo.ts.net/mcp","funnel_running":True,"fallback_owned":True}
        admin=Mock(return_value={"ok":True,"tunnel_extension":ext})
        with patch.multiple(la,hub_funnel_call=admin,fallback_enabled=lambda:False,report=Mock()):
            assert la.supervise_fallback(stop,"safe",gui=True)=="fallback-disabled"
            admin.assert_not_called()
        with patch.multiple(la,hub_funnel_call=admin,fallback_enabled=lambda:True,report=Mock(),
                            _public_probe=lambda *_:(False,"tls-failed"),FALLBACK_START_PROBES=3,GATEWAY_PROBE_FAIL_SECONDS=.01):
            assert la.supervise_fallback(stop,"safe",gui=True)=="tls-failed"
            assert not any(c.args[1]=="fallback-online" for c in la.report.call_args_list)
            admin.assert_called_with("fallback-stop","safe")
        assert log.read_text(encoding="utf-8").count("reason=tls-failed")==3


def test_settings_and_proxy_connect_stream_without_secret_logging():
    with TemporaryDirectory() as tmp:
        cfg=Path(tmp)/"tunnel-recovery.json"
        assert net.fallback_enabled(cfg)
        cfg.write_text('{"auto_fallback":false}',encoding="utf-8")
        assert not net.fallback_enabled(cfg)
        cfg.write_text('bad',encoding="utf-8")
        assert not net.fallback_enabled(cfg)
    with patch.object(net,"proxy_bypass",return_value=False):
        assert net.ssh_proxy("node.invalid",{"all":"socks5h://127.0.0.1:1080"})=="socks5h://127.0.0.1:1080"
    listener=socket.socket();listener.bind(("127.0.0.1",0));listener.listen(1)
    captured=[]
    def proxy():
        with listener.accept()[0] as client:
            buf=bytearray()
            while not buf.endswith(b"\r\n\r\n"):buf.extend(client.recv(1))
            captured.append(bytes(buf))
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\nSSH-2.0-FIXTURE\r\n")
    t=threading.Thread(target=proxy,daemon=True);t.start()
    try:
        with net.connect_via_proxy("http://127.0.0.1:"+str(listener.getsockname()[1]),"node.invalid",22) as stream:
            assert net._read_exact(stream,len(b"SSH-2.0-FIXTURE\r\n"))==b"SSH-2.0-FIXTURE\r\n"
        t.join(2)
        assert captured[0].startswith(b"CONNECT node.invalid:22 HTTP/1.1\r\n")
    finally: listener.close()


def test_automatic_funnel_never_replaces_existing_service():
    runner=Mock(return_value=subprocess.CompletedProcess([],0,stdout='{"TCP":{"443":{"HTTPS":true}}}',stderr=""))
    manager=TailscaleFunnelManager(which=lambda _:"fixture-tailscale",runner=runner)
    assert not manager.can_start_automatic()
    runner.return_value=subprocess.CompletedProcess([],0,stdout="{}",stderr="")
    assert manager.can_start_automatic()
    runner.return_value=subprocess.CompletedProcess([],1,stdout="",stderr="failure")
    assert not manager.can_start_automatic()



def test_resume_gap_replaces_only_ssh_and_restores_online():
    with harness() as (la, log):
        stop=threading.Event()
        first,second=Mock(poll=lambda:None),Mock(poll=lambda:None)
        backend=Mock(poll=lambda:None)
        starts=[];closed=[];reports=[]
        ticks=iter([0.,100.,100.,100.,100.,100.2,100.4])
        clock=SimpleNamespace(monotonic=lambda:next(ticks,100.6))
        def observe(_process, confirmed, _gui): confirmed.set()
        def confirm(_endpoint, _ssh, shutdown, _done, _refresh, _allowed_at, *, gui):
            reports.append((gui,"online"));shutdown.set()
        class InlineThread:
            def __init__(self, *, target,args,kwargs=None,daemon):
                self.call=lambda:target(*args,**(kwargs or {}))
            def start(self): self.call()
            def join(self,timeout): pass
        def spawn(gw): starts.append(gw); return second
        gateway=object()
        with patch.multiple(la,time=clock,threading=SimpleNamespace(Event=threading.Event,Thread=InlineThread),
                            backend_is_ready=lambda:True, observe_ssh_lines=observe, confirm_gateway=confirm,
                            stop_process=lambda child:closed.append(child),start_ssh=spawn,
                            compute_backoff=lambda *_a,**_k:0,report=lambda *a:reports.append(a)):
            la.supervise_tunnel(gateway,backend,stop,"https://example.invalid/mcp",initial_ssh=first)
        assert starts==[gateway] and closed==[first,second]
        assert (True,"reconnecting","resume",1) in reports
        assert (True,"online") in reports
        assert "System resume detected" in log.read_text(encoding="utf-8")


def test_verified_funnel_loss_starts_fresh_recovery_episode():
    with harness() as (la, log):
        stop=threading.Event()
        ext={"public_url":"https://node.demo.ts.net","mcp_url":"https://node.demo.ts.net/mcp",
             "funnel_running":True,"fallback_owned":True}
        admin=Mock(return_value={"ok":True,"tunnel_extension":ext})
        probes=iter([(True,""),(False,"connect-timeout"),(False,"connect-timeout"),(False,"connect-timeout")])
        with patch.multiple(la,hub_funnel_call=admin,fallback_enabled=lambda:True,report=Mock(),
                            _public_probe=lambda *_:next(probes),GATEWAY_PROBE_OK_SECONDS=.01,GATEWAY_PROBE_FAIL_SECONDS=.01):
            assert la.supervise_fallback(stop,"safe",gui=True)=="fallback-lost"
            admin.assert_called_with("fallback-stop","safe")
        assert "reason=connect-timeout" in log.read_text(encoding="utf-8")


def test_ssh_configured_proxy_preserves_pinned_identity_and_never_puts_secret_in_argv():
    with harness() as (la, _):
        gw=SimpleNamespace(host="node.invalid",port=22,account="test",identity=Path("fixture-id"),
                           known_hosts=Path("fixture-known-hosts"))
        proxy="http://fixture-user:fixture-password@127.0.0.1:12345"
        with patch.multiple(la,ssh_proxy=lambda _host:proxy,getproxies=lambda:{"https":proxy}), \
                patch.object(la.subprocess,"Popen") as popen:
            la.start_ssh(gw,use_proxy=True)
        args=popen.call_args.args[0];env=popen.call_args.kwargs["env"]
        assert any("ProxyCommand=" in arg for arg in args)
        assert "StrictHostKeyChecking=yes" in args and "IdentitiesOnly=yes" in args
        assert la.FORWARD in args and env[net.PROXY_KEY]==proxy and env["HTTPS_PROXY"]==proxy
        assert not any("fixture-password" in arg for arg in args)


def test_real_proxycommand_stdio_and_socks5_loopback():
    listener=socket.socket();listener.bind(("127.0.0.1",0));listener.listen(1);listener.settimeout(5)
    seen=[]
    def serve():
        with listener.accept()[0] as conn:
            conn.settimeout(5)
            assert net._read_exact(conn,3)==b"\x05\x01\x00"
            conn.sendall(b"\x05\x00")
            assert net._read_exact(conn,4)==b"\x05\x01\x00\x03"
            n=net._read_exact(conn,1)[0]
            host=net._read_exact(conn,n)
            port=int.from_bytes(net._read_exact(conn,2),"big")
            seen.append((host,port))
            conn.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
            msg=net._read_exact(conn,len(b"isolated-proxy-test\x00\x1a\r\n\xff"))
            conn.sendall(b"echo:"+msg)
    t=threading.Thread(target=serve,daemon=True);t.start()
    try:
        env={**os.environ, "PYTHONPATH":str(Path(__file__).resolve().parents[1]/"src"),
             net.PROXY_KEY:"socks5h://127.0.0.1:"+str(listener.getsockname()[1]),
             "PYTHONUNBUFFERED":"1"}
        proc=subprocess.run([sys.executable,"-B","-m","open_computeruse.tunnel_network","fixture.invalid","22"],
                            input=b"isolated-proxy-test\x00\x1a\r\n\xff",capture_output=True,timeout=10,env=env)
        t.join(2)
        assert proc.returncode==0,proc.stderr
        assert proc.stdout==b"echo:isolated-proxy-test\x00\x1a\r\n\xff"
        assert seen==[(b"fixture.invalid",22)]
    finally: listener.close()

def test_proxycommand_exits_when_peer_closes_before_stdin():
    # OpenSSH may keep its write pipe open when the proxy connection dies.
    # The helper must exit without a daemon holding a buffered stdin lock.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5)
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
               net.PROXY_KEY: "socks5h://127.0.0.1:" + str(listener.getsockname()[1]),
               "PYTHONUNBUFFERED": "1"}
        proc = subprocess.Popen(
            [sys.executable, "-B", "-m", "open_computeruse.tunnel_network", "fixture.invalid", "22"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
        )
        try:
            with listener.accept()[0] as conn:
                conn.settimeout(5)
                assert net._read_exact(conn, 3) == b"\x05\x01\x00"
                conn.sendall(b"\x05\x00")
                assert net._read_exact(conn, 4) == b"\x05\x01\x00\x03"
                n = net._read_exact(conn, 1)[0]
                assert net._read_exact(conn, n) == b"fixture.invalid"
                assert net._read_exact(conn, 2) == b"\x00\x16"
                conn.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
                time.sleep(0.1)
                conn.sendall(b"\x00\x1a\r\n\xff")
            assert proc.stdin is not None and not proc.stdin.closed
            assert proc.wait(timeout=5) == 0
            stdout, stderr = proc.communicate(timeout=2)
            assert stdout == b"\x00\x1a\r\n\xff"
            assert stderr == b""
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                if pipe is not None:
                    pipe.close()