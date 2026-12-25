"""Tests for Phase A multi-agent coordination, anti-collision arbitration, async mail, and --stdio daemon bridging."""

from __future__ import annotations

from contextlib import closing, contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from fixture_cleanup import RetiringTemporaryDirectory
from open_computeruse.worker_job import WorkerJob
import threading
import time
import unittest
from unittest.mock import patch

import uvicorn

from desktop_smoke import Client, FixtureObserver, fixture_approvals, use_fixture_observer
from open_computeruse.coordination import CoordinationHub, normalize_windows_path, paths_conflict
from open_computeruse.core import Controls
from open_computeruse.server import create_app
from open_computeruse.state import LocalState


REPO_ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def stage_hub(folder: Path, listener: socket.socket, *, hub_local_token: str = "hub-admin-secret-token"):
    (folder / "config.toml").write_text('tool_profile = "gemini_v1_full"\n', encoding="ascii")
    state = LocalState(folder)
    state.initialize()
    controls = Controls(state, coordination_db_path=folder / "coordination.db")
    from hashlib import sha256
    from open_computeruse.interop import fingerprint_from_credential_material
    shared_fp = fingerprint_from_credential_material(
        "bearer:" + sha256(f"Bearer {state.token()}".encode("latin-1")).hexdigest()
    )
    controls.interop.set_swarm_enabled(True)
    controls.interop.set_matrix_entry(shared_fp, "fp_fixture_peer", "message", risk_acknowledged=True)
    observer = use_fixture_observer(controls)
    port = listener.getsockname()[1]
    with listener.dup() as candidate_socket:
        app = create_app(state, controls, port=port, hub_local_token=hub_local_token)
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))

        def serve():
            import asyncio

            with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                runner.run(server.serve(sockets=[candidate_socket]))

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 8.0
            while not server.started:
                assert worker.is_alive() and time.monotonic() < deadline
                time.sleep(0.03)
            yield state, controls, observer, port
        finally:
            server.should_exit = True
            worker.join(8)
            controls.shutdown()


def admin_request(
    port: int,
    method: str,
    path: str,
    token: str | None,
    *,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict | None]:
    headers = {"Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
        conn.request(method, path, body=b"" if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        data = json.loads(raw.decode("utf-8")) if raw else None
        return resp.status, data


class MultiAgentCoordinationTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows-only path/COM/job-object semantics")
    def test_windows_path_normalization_and_prefix_conflicts(self):
        canonical, norm = normalize_windows_path("D:\\Proj\\Src\\")
        self.assertEqual(canonical, r"D:\Proj\Src")
        self.assertEqual(norm, r"d:\proj\src")
        self.assertTrue(paths_conflict(norm, normalize_windows_path("d:/proj/src/a.py")[1]))
        self.assertTrue(paths_conflict(normalize_windows_path(r"D:\proj\src\a.py")[1], normalize_windows_path(r"D:\proj")[1]))
        self.assertFalse(paths_conflict(norm, normalize_windows_path(r"D:\proj\src2\a.py")[1]))
        self.assertFalse(paths_conflict(norm, normalize_windows_path(r"D:\proj\docs")[1]))

    @unittest.skipUnless(os.name == "nt", "Windows-only path/COM/job-object semantics")
    def test_dual_agent_locks_path_prefix_and_ttl_reclaim(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with stage_hub(Path(tmp), listener) as (state, _controls, _obs, port):
                codex = Client(port, state.token())
                claude = Client(port, state.token())
                try:
                    reg_a = codex.tool("agent_register", action="register", agent_id="codex", client_type="codex")
                    reg_b = claude.tool("agent_register", action="register", agent_id="claude", client_type="claude")
                    self.assertEqual(reg_a["agent_id"], "codex")
                    self.assertEqual(reg_b["agent_id"], "claude")

                    listed = claude.tool("agent_register", action="list")
                    self.assertEqual({a["agent_id"] for a in listed["agents"]}, {"codex", "claude"})

                    # Path normalization & parent/child prefix exclusion
                    lock1 = codex.tool("hub_lock", action="acquire", resource=r"path:D:\proj\src", ttl_s=60)
                    self.assertTrue(lock1["acquired"])
                    conflict_child = claude.tool("hub_lock", action="acquire", resource="path:d:/proj/src/a.py", ttl_s=60)
                    self.assertFalse(conflict_child["acquired"])
                    self.assertEqual(conflict_child["error_code"], "LOCK_HELD")
                    self.assertEqual(conflict_child["holder_agent_id"], "codex")
                    conflict_parent = claude.tool("hub_lock", action="acquire", resource=r"path:D:\proj", ttl_s=60)
                    self.assertFalse(conflict_parent["acquired"])
                    self.assertEqual(conflict_parent["error_code"], "LOCK_HELD")

                    sibling = claude.tool("hub_lock", action="acquire", resource=r"path:D:\proj\docs", ttl_s=60)
                    self.assertTrue(sibling["acquired"])

                    win_lock = codex.tool("hub_lock", action="acquire", resource="window:101", ttl_s=60)
                    self.assertTrue(win_lock["acquired"])
                    win_conflict = claude.tool("hub_lock", action="acquire", resource="window:101", ttl_s=60)
                    self.assertEqual(win_conflict["error_code"], "LOCK_HELD")
                    codex.tool("hub_lock", action="release", resource="window:101")

                    br_lock = codex.tool("hub_lock", action="acquire", resource="browser:default", ttl_s=60)
                    self.assertTrue(br_lock["acquired"])
                    br_conflict = claude.tool("hub_lock", action="acquire", resource="browser:DEFAULT", ttl_s=60)
                    self.assertEqual(br_conflict["error_code"], "LOCK_HELD")
                    codex.tool("hub_lock", action="release", resource="browser:default")

                    # Renew & explicit release
                    renewed = codex.tool("hub_lock", action="renew", resource=r"path:D:\proj\src", ttl_s=45)
                    self.assertTrue(renewed["renewed"])
                    rel = codex.tool("hub_lock", action="release", resource=r"path:D:\proj\src")
                    self.assertTrue(rel["released"])

                    # TTL expiration avoids deadlock without release
                    short_lock = codex.tool("hub_lock", action="acquire", resource="foreground_input", ttl_s=1)
                    self.assertTrue(short_lock["acquired"])
                    waited = claude.tool("hub_lock", action="acquire", resource="foreground_input", ttl_s=20, wait_timeout_s=3.0)
                    self.assertTrue(waited["acquired"])
                    self.assertEqual(waited["holder_agent_id"], "claude")
                finally:
                    codex.request("DELETE")
                    claude.request("DELETE")

    def test_foreground_input_lock_blocks_before_os_input_and_shared_read_allows_concurrency(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with (
                stage_hub(Path(tmp), listener) as (state, _controls, observer, port),
                fixture_approvals(),
            ):
                codex = Client(port, state.token())
                claude = Client(port, state.token())
                try:
                    codex.tool("agent_register", action="register", agent_id="codex", client_type="codex")
                    claude.tool("agent_register", action="register", agent_id="claude", client_type="claude")

                    win_ref = codex.tool("list_windows")["windows"][0]["window"]
                    win_b_ref = claude.tool("list_windows")["windows"][0]["window"]

                    # Exclusive foreground lock held by codex blocks claude before focus_window/type_text touch OS
                    acq = codex.tool("hub_lock", action="acquire", resource="foreground_input", ttl_s=30)
                    self.assertTrue(acq["acquired"])

                    # Claude tries focus_window & type_text -> blocked with LOCK_HELD before calling observer.focus_window
                    grant_a = codex.tool("select_window", window=win_ref, focus=False)
                    self.assertEqual(grant_a["lease_mode"], "exclusive")

                    # Another agent trying exclusive select on the SAME window gets LOCK_HELD
                    err_win = claude.tool("select_window", window=win_b_ref, focus=False, denied=True)
                    self.assertIn("LOCK_HELD", json.dumps(err_win))

                    # Now release codex window grant & test foreground_input lock against another window/action
                    codex.tool("end_desktop_session", desktop_session=grant_a["desktop_session"])
                    grant_b = claude.tool("select_window", window=win_b_ref, focus=False)

                    focus_calls = 0
                    orig_focus = observer.focus_window

                    def tracked_focus(hwnd, **kwargs):
                        nonlocal focus_calls
                        focus_calls += 1
                        return orig_focus(hwnd, **kwargs)

                    with patch.object(observer, "focus_window", side_effect=tracked_focus), patch(
                        "open_computeruse.desktop.send_input"
                    ) as mock_send:
                        err_focus = claude.tool("focus_window", lease=grant_b["lease"], denied=True)
                        self.assertIn("LOCK_HELD", json.dumps(err_focus))
                        err_type = claude.tool("type_text", lease=grant_b["lease"], text="hello", denied=True)
                        self.assertIn("LOCK_HELD", json.dumps(err_type))
                        self.assertEqual(focus_calls, 0)
                        mock_send.assert_not_called()

                    codex.tool("hub_lock", action="release", resource="foreground_input")
                    ok_focus = claude.tool("focus_window", lease=grant_b["lease"])
                    self.assertTrue(ok_focus["foreground"])
                    claude.tool("end_desktop_session", desktop_session=grant_b["desktop_session"])

                    # Concurrent shared_read leases on same window succeed for read-only, block writes
                    s1 = codex.tool(
                        "select_window", window=win_ref, background=True, focus=False, lease_mode="shared_read"
                    )
                    s2 = claude.tool(
                        "select_window", window=win_b_ref, background=True, focus=False, lease_mode="shared_read"
                    )
                    self.assertEqual(s1["lease_mode"], "shared_read")
                    self.assertEqual(s2["lease_mode"], "shared_read")
                    err_write = claude.tool("focus_window", lease=s2["lease"], denied=True)
                    self.assertIn("LOCK_HELD", json.dumps(err_write))
                finally:
                    codex.request("DELETE")
                    claude.request("DELETE")

    @unittest.skipUnless(os.name == "nt", "Windows-only path/COM/job-object semantics")
    def test_async_mail_wakeup_status_emergency_stop_and_admin_release(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with stage_hub(Path(tmp), listener, hub_local_token="secret-hub-token") as (state, _controls, _obs, port):
                codex = Client(port, state.token())
                claude = Client(port, state.token())
                try:
                    codex.tool("agent_register", action="register", agent_id="codex", client_type="codex")
                    claude.tool("agent_register", action="register", agent_id="claude", client_type="claude")

                    # Unauthorized admin calls must fail closed
                    self.assertEqual(admin_request(port, "GET", "/_hub/admin/status", None)[0], 401)
                    self.assertEqual(admin_request(port, "POST", "/_hub/admin/release-all-locks", "wrong")[0], 401)

                    wait_result: dict = {}

                    def wait_thread():
                        wait_result["resp"] = claude.tool("hub_mail", action="wait", timeout_s=8.0)

                    t0 = time.monotonic()
                    thread = threading.Thread(target=wait_thread, daemon=True)
                    thread.start()
                    time.sleep(0.25)
                    sent = codex.tool(
                        "hub_mail",
                        action="send",
                        to_agent="claude",
                        subject="ui-ready",
                        body="Patch applied cleanly",
                        artifacts=[r"src\open_computeruse\coordination.py"],
                    )
                    thread.join(timeout=4.0)
                    elapsed = time.monotonic() - t0
                    self.assertFalse(thread.is_alive())
                    self.assertLess(elapsed, 2.5)
                    waited = wait_result["resp"]
                    self.assertFalse(waited["timed_out"])
                    self.assertEqual(waited["count"], 1)
                    msg = waited["messages"][0]
                    self.assertEqual(msg["id"], sent["message_id"])
                    self.assertEqual(msg["from_agent"], "codex")
                    self.assertEqual(msg["artifacts"], [r"src\open_computeruse\coordination.py"])

                    ack = claude.tool("hub_mail", action="ack", message_ids=[msg["id"]])
                    self.assertEqual(ack["acked_count"], 1)
                    inbox_after = claude.tool("hub_mail", action="inbox")
                    self.assertEqual(inbox_after["count"], 0)

                    # Lock + get_status coordination summary + admin release-all-locks + audit
                    codex.tool("hub_lock", action="acquire", resource="foreground_input", ttl_s=60)
                    status_tool = codex.tool("get_status")
                    self.assertEqual(status_tool["coordination"]["online_count"], 2)
                    self.assertEqual(status_tool["coordination"]["lock_count"], 1)

                    adm_code, adm_body = admin_request(port, "GET", "/_hub/admin/status", "secret-hub-token")
                    self.assertEqual(adm_code, 200)
                    self.assertEqual(adm_body["coordination"]["lock_count"], 1)

                    rel_code, rel_body = admin_request(port, "POST", "/_hub/admin/release-all-locks", "secret-hub-token")
                    self.assertEqual(rel_code, 200)
                    self.assertEqual(rel_body["released"], 1)
                    self.assertEqual(rel_body["coordination"]["lock_count"], 0)

                    audit_events = codex.tool("get_audit_log", limit=10)["events"]
                    self.assertTrue(any(ev.get("tool") == "hub_release_all_locks" for ev in audit_events))

                    # Emergency stop clears locks & freezes acquisitions
                    codex.tool("hub_lock", action="acquire", resource="path:C:/temp/work", ttl_s=60)
                    stop_res = codex.tool("emergency_stop")
                    self.assertTrue(stop_res["stopped"])
                    self.assertEqual(stop_res["coordination"]["lock_count"], 0)
                    self.assertTrue(stop_res["coordination"]["emergency_stopped"])
                    frozen = claude.tool("hub_lock", action="acquire", resource="foreground_input", ttl_s=10, denied=True)
                    frozen_text = frozen["content"][0]["text"]
                    self.assertIn("EMERGENCY_STOPPED", frozen_text)
                finally:
                    codex.request("DELETE")
                    claude.request("DELETE")

    def test_admin_emergency_stop_endpoint_security_and_execution(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with stage_hub(Path(tmp), listener, hub_local_token="secret-hub-token") as (state, controls, _obs, port):
                codex = Client(port, state.token())
                try:
                    codex.tool("agent_register", action="register", agent_id="codex", client_type="codex")
                    codex.tool("hub_lock", action="acquire", resource="foreground_input", ttl_s=60)

                    # Auth, proxy header, and method guards
                    self.assertEqual(admin_request(port, "POST", "/_hub/admin/emergency-stop", None)[0], 401)
                    self.assertEqual(admin_request(port, "POST", "/_hub/admin/emergency-stop", "bad-token")[0], 401)
                    self.assertEqual(
                        admin_request(
                            port,
                            "POST",
                            "/_hub/admin/emergency-stop",
                            "secret-hub-token",
                            extra_headers={"X-Forwarded-For": "203.0.113.5"},
                        )[0],
                        403,
                    )
                    self.assertEqual(admin_request(port, "GET", "/_hub/admin/emergency-stop", "secret-hub-token")[0], 405)

                    # Valid loopback emergency stop releases locks and halts controls
                    code, body = admin_request(port, "POST", "/_hub/admin/emergency-stop", "secret-hub-token")
                    self.assertEqual(code, 200)
                    self.assertTrue(body["ok"])
                    self.assertTrue(body["emergency_stopped"])
                    self.assertEqual(body["released"], 1)
                    self.assertEqual(body["coordination"]["lock_count"], 0)
                    self.assertTrue(body["coordination"]["emergency_stopped"])
                    self.assertTrue(controls.stopped.is_set())
                finally:
                    codex.request("DELETE")

    @unittest.skipUnless(os.name == "nt", "Windows-only path/COM/job-object semantics")
    def test_dual_stdio_subprocesses_share_single_hub_daemon(self):
        import ctypes
        user32_probe = ctypes.WinDLL("user32", use_last_error=True)
        if not user32_probe.RegisterHotKey(None, 0x778, 0x4000, 0x1B):
            self.skipTest(
                "Global Esc hotkey is currently held by another live process on this host "
                "(e.g., running OCU session); skipped to avoid disturbing host state"
            )
        user32_probe.UnregisterHotKey(None, 0x778)
        with RetiringTemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime_path = root / "hub-runtime.json"
            state_dir = root / "state"
            db_path = root / "coordination.db"
            env = {
                **os.environ,
                "PYTHONPATH": str(REPO_ROOT / "src"),
                "GEMINI_MCP_DISABLE_UPDATE_CHECK": "1",
                "GEMINI_MCP_HUB_RUNTIME_PATH": str(runtime_path),
                "GEMINI_MCP_STATE_DIR": str(state_dir),
                "GEMINI_MCP_COORDINATION_DB": str(db_path),
                "GEMINI_MCP_HUB_PORT": "0",
                "GEMINI_MCP_TOOL_PROFILE": "gemini_v1_full",
                "PYTHONUTF8": "1",
            }
            env.pop("GEMINI_MCP_NO_HUB_BRIDGE", None)

            job = WorkerJob()

            def launch_stdio():
                # A Windows venv redirector can spawn its real interpreter
                # before we assign the launcher to a Job. The owned stdout
                # pipe identifies that interpreter; it waits for a start byte
                # before importing OCU or launching the shared daemon.
                bootstrap = ("import os,runpy,sys; print(os.getpid(),flush=True); "
                             "assert sys.stdin.buffer.read(1)==b'!'; "
                             "runpy.run_module('open_computeruse',run_name='__main__')")
                proc = subprocess.Popen(
                    [sys.executable, "-c", bootstrap, "--stdio"],
                    cwd=str(root),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                )
                try:
                    job.add_handle(int(proc._handle))  # owned, exact launcher handle
                    actual_pid = int(proc.stdout.readline().strip())
                    if not job.contains(actual_pid):
                        job.add_process(actual_pid)
                    self.assertTrue(job.contains(actual_pid))
                    proc.stdin.write(b"!")
                    proc.stdin.flush()
                    return proc
                except BaseException:
                    proc.kill()
                    proc.wait(timeout=10)
                    for stream in (proc.stdin, proc.stdout, proc.stderr):
                        stream.close()
                    raise

            def close_stdio(proc):
                if proc is None:
                    return
                try:
                    if proc.stdin and not proc.stdin.closed:
                        proc.stdin.close()
                    proc.wait(timeout=10)
                finally:
                    for stream in (proc.stdin, proc.stdout, proc.stderr):
                        if stream and not stream.closed:
                            stream.close()

            def rpc(proc: subprocess.Popen, req_id: int, method: str, params: dict | None = None, *, notice: bool = False):
                assert proc.stdin is not None and proc.stdout is not None
                payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
                if not notice:
                    payload["id"] = req_id
                proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                proc.stdin.flush()
                if notice:
                    return None
                while True:
                    raw = proc.stdout.readline()
                    if not raw:
                        err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
                        self.fail(f"EOF from bridged --stdio process; stderr={err}")
                    msg = json.loads(raw.decode("utf-8"))
                    if msg.get("id") == req_id:
                        return msg

            def init_proc(proc: subprocess.Popen, name: str):
                init_resp = rpc(
                    proc, 1, "initialize",
                    {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": name, "version": "1.0"},
                    },
                )
                self.assertIn("result", init_resp)
                rpc(proc, 0, "notifications/initialized", {}, notice=True)

            def call_tool(proc: subprocess.Popen, req_id: int, name: str, arguments: dict) -> dict:
                resp = rpc(proc, req_id, "tools/call", {"name": name, "arguments": arguments})
                self.assertFalse(resp["result"].get("isError", False), f"{name} returned error: {resp}")
                return json.loads(resp["result"]["content"][0]["text"])

            p1 = p2 = None
            try:
                p1 = launch_stdio()
                init_proc(p1, "codex-stdio")
                self.assertTrue(runtime_path.is_file())
                runtime_data = json.loads(runtime_path.read_text(encoding="utf-8"))
                daemon_pid = int(runtime_data["pid"])
                self.assertNotEqual(daemon_pid, p1.pid)
                self.assertTrue(job.contains(daemon_pid), "fixture daemon must belong to the isolated Job")

                # Opt the isolated daemon into Swarm + matrix approval under the unified gate.
                from hashlib import sha256
                from open_computeruse.interop import fingerprint_from_credential_material
                d_port = int(runtime_data["port"])
                d_tok = str(runtime_data["local_token"])
                bridge_fp = fingerprint_from_credential_material(
                    "bearer:" + sha256(f"Bearer {d_tok}".encode("latin-1")).hexdigest()
                )
                for _path, _body in (
                    ("/_hub/admin/interop/swarm-toggle", {"enabled": True}),
                    ("/_hub/admin/interop/matrix", {"commander_fp": bridge_fp, "target_fp": "fp_fixture_peer", "level": "message", "risk_acknowledged": True}),
                ):
                    with closing(HTTPConnection("127.0.0.1", d_port, timeout=5)) as _conn:
                        _conn.request(
                            "POST",
                            _path,
                            body=json.dumps(_body).encode("utf-8"),
                            headers={"Authorization": f"Bearer {d_tok}", "Content-Type": "application/json"},
                        )
                        _resp = _conn.getresponse()
                        _raw = _resp.read()
                        self.assertEqual(_resp.status, 200, f"{_path} failed: {_resp.status} {_raw!r}")

                p2 = launch_stdio()
                try:
                    init_proc(p2, "claude-stdio")
                    runtime_data_2 = json.loads(runtime_path.read_text(encoding="utf-8"))
                    self.assertEqual(int(runtime_data_2["pid"]), daemon_pid)
                    self.assertTrue(job.contains(daemon_pid))

                    call_tool(p1, 2, "agent_register", {"action": "register", "agent_id": "codex", "client_type": "codex"})
                    call_tool(p2, 2, "agent_register", {"action": "register", "agent_id": "claude", "client_type": "claude"})

                    agents = call_tool(p2, 3, "agent_register", {"action": "list"})
                    self.assertEqual({a["agent_id"] for a in agents["agents"]}, {"codex", "claude"})

                    lock_res = call_tool(p1, 3, "hub_lock", {"action": "acquire", "resource": "foreground_input", "ttl_s": 30})
                    self.assertTrue(lock_res["acquired"])
                    blocked = call_tool(p2, 4, "hub_lock", {"action": "acquire", "resource": "foreground_input", "ttl_s": 30})
                    self.assertFalse(blocked["acquired"])
                    self.assertEqual(blocked["error_code"], "LOCK_HELD")
                    self.assertEqual(blocked["holder_agent_id"], "codex")

                    call_tool(
                        p1, 4, "hub_mail",
                        {"action": "send", "to_agent": "claude", "subject": "handoff", "body": "Ready for review"},
                    )
                    inbox = call_tool(p2, 5, "hub_mail", {"action": "inbox"})
                    self.assertEqual(inbox["count"], 1)
                    self.assertEqual(inbox["messages"][0]["from_agent"], "codex")
                    self.assertEqual(inbox["messages"][0]["body"], "Ready for review")
                finally:
                    close_stdio(p2)
            finally:
                try:
                    close_stdio(p1)
                finally:
                    # The detached daemon is intended to outlive a bridge in
                    # production. For this fixture it must retire, including
                    # all descendants, before deleting state or releasing the
                    # port. Never kill a PID recovered from a file.
                    try:
                        job.terminate()
                        self.assertTrue(job.wait_for_exit(10), "fixture Job failed to retire")
                    finally:
                        job.stop()
                runtime_path.unlink(missing_ok=True)

    def test_oauth_client_switch_connections_no_self_lock_and_cross_client_mutex(self):
        import ast
        from starlette.testclient import TestClient
        from open_computeruse.core import Controls
        from open_computeruse.oauth import MCP_SCOPE
        from open_computeruse.server import MCP_TRANSPORT_IDLE_SECONDS, create_app
        from open_computeruse.state import LocalState

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            sf = root / "state"
            sf.mkdir()
            (sf / "config.toml").write_text('tool_profile = "gemini_v1_full"\n', encoding="ascii")
            state = LocalState(sf)
            state.initialize()
            controls = Controls(state, coordination_db_path=root / "coord.db")
            try:
                app = create_app(
                    state,
                    controls,
                    port=8094,
                    public_url="https://gemini.example.com/mcp",
                    oauth_clients_path=root / "oauth-clients.json",
                )
                from open_computeruse.oauth import OAuthClient
                for cid in ("client-gemini-a", "client-gemini-b"):
                    app.oauth._clients[cid] = OAuthClient(cid, ("http://127.0.0.1:9999/cb",), "Fixture", issuer=app.oauth.endpoints.issuer)
                tok_a = json.loads(app.oauth._issue_token_pair("client-gemini-a", MCP_SCOPE, "https://gemini.example.com/mcp", "fam-a").body)["access_token"]
                tok_b = json.loads(app.oauth._issue_token_pair("client-gemini-b", MCP_SCOPE, "https://gemini.example.com/mcp", "fam-b").body)["access_token"]
                from hashlib import sha256
                from open_computeruse.interop import fingerprint_from_credential_material
                fp_a = fingerprint_from_credential_material("oauth:oauth-family:" + sha256(json.dumps(["oauth-family", "client-gemini-a", "fam-a", "https://gemini.example.com/mcp", MCP_SCOPE, "local_http"], ensure_ascii=True).encode()).hexdigest())
                fp_b = fingerprint_from_credential_material("oauth:oauth-family:" + sha256(json.dumps(["oauth-family", "client-gemini-b", "fam-b", "https://gemini.example.com/mcp", MCP_SCOPE, "local_http"], ensure_ascii=True).encode()).hexdigest())
                fp_bridge = fingerprint_from_credential_material(
                    "bearer:" + sha256(f"Bearer {state.token()}".encode("latin-1")).hexdigest()
                )
                controls.interop.set_swarm_enabled(True)
                controls.interop.set_matrix_entry(fp_b, fp_a, "message", risk_acknowledged=True)
                controls.interop.set_matrix_entry(fp_bridge, fp_a, "message", risk_acknowledged=True)

                def init_session(client: TestClient, headers: dict[str, str]) -> str:
                    r = client.post(
                        "/mcp",
                        headers={**headers, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
                        json={
                            "jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
                        },
                    )
                    self.assertEqual(r.status_code, 200)
                    sid = r.headers.get("mcp-session-id")
                    self.assertTrue(sid)
                    client.post(
                        "/mcp",
                        headers={**headers, "Mcp-Session-Id": sid, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
                        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                    )
                    return sid

                def call_hub_lock(client: TestClient, headers: dict[str, str], sid: str, req_id: int) -> dict:
                    r = client.post(
                        "/mcp",
                        headers={**headers, "Mcp-Session-Id": sid, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
                        json={
                            "jsonrpc": "2.0", "id": req_id, "method": "tools/call",
                            "params": {"name": "hub_lock", "arguments": {"action": "acquire", "resource": "foreground_input", "ttl_s": 30}},
                        },
                    )
                    self.assertEqual(r.status_code, 200)
                    body_text = r.text
                    for line in body_text.splitlines():
                        if line.startswith("data:"):
                            payload = json.loads(line[5:].strip())
                            if "result" in payload:
                                return json.loads(payload["result"]["content"][0]["text"])
                    return json.loads(body_text)["result"]

                with TestClient(app, base_url="http://127.0.0.1:8094") as http_client:
                    hdr_a = {"Host": "127.0.0.1:8094", "Authorization": f"Bearer {tok_a}", "User-Agent": "Google-Connector/1.0"}
                    hdr_b = {"Host": "127.0.0.1:8094", "Authorization": f"Bearer {tok_b}", "User-Agent": "Google-Connector/1.0"}
                    hdr_bridge = {"Host": "127.0.0.1:8094", "Authorization": f"Bearer {state.token()}", "X-Gemini-Bridge-Id": "codex-bridge-001"}

                    sid_a1 = init_session(http_client, hdr_a)
                    res_a1 = call_hub_lock(http_client, hdr_a, sid_a1, 2)
                    self.assertTrue(res_a1["acquired"])

                    # Same OAuth client switches to a brand-new HTTP/MCP session -> must NOT self-lock!
                    sid_a2 = init_session(http_client, hdr_a)
                    self.assertNotEqual(sid_a1, sid_a2)
                    res_a2 = call_hub_lock(http_client, hdr_a, sid_a2, 3)
                    self.assertTrue(res_a2["acquired"])
                    self.assertEqual(res_a2["holder_agent_id"], res_a1["holder_agent_id"])
                    self.assertTrue(res_a2["holder_agent_id"].startswith("anon:oauth-family:"))
                    self.assertNotIn("client-gemini-a",res_a2["holder_agent_id"])

                    # Different OAuth client must still be blocked with LOCK_HELD
                    sid_b = init_session(http_client, hdr_b)
                    res_b = call_hub_lock(http_client, hdr_b, sid_b, 4)
                    self.assertFalse(res_b["acquired"])
                    self.assertEqual(res_b["error_code"], "LOCK_HELD")

                    # B uses A's exact bridge ID and known registered Agent name.
                    # The server-derived OAuth grant owns that identity, not the header.
                    hdr_a["X-Gemini-Bridge-Id"] = hdr_b["X-Gemini-Bridge-Id"] = "shared-attacker-bridge"
                    def tool(headers, sid, req_id, name, **args):
                        response = http_client.post("/mcp", headers={**headers,"Mcp-Session-Id":sid,
                            "Content-Type":"application/json","Accept":"application/json, text/event-stream"},
                            json={"jsonrpc":"2.0","id":req_id,"method":"tools/call",
                                  "params":{"name":name,"arguments":args}})
                        self.assertEqual(response.status_code,200)
                        for line in response.text.splitlines():
                            if line.startswith("data:"):
                                payload=json.loads(line[5:].strip())
                                if "result" in payload:
                                    return payload["result"]
                        return response.json()["result"]
                    self.assertFalse(tool(hdr_a,sid_a1,61,"agent_register",action="register",agent_id="oauth-a").get("isError"))
                    self.assertFalse(tool(hdr_b,sid_b,62,"agent_register",action="register",agent_id="oauth-b").get("isError"))
                    self.assertFalse(tool(hdr_b,sid_b,63,"hub_mail",action="send",to_agent="oauth-a",
                                          subject="fixture",body="private-fixture-text").get("isError"))
                    # Same verified grant across reconnect can read its inbox.
                    own=tool(hdr_a,sid_a2,64,"hub_mail",action="inbox",agent_id="oauth-a")
                    self.assertIn("private-fixture-text",own["content"][0]["text"])
                    for name,args in [
                        ("agent_register",{"action":"heartbeat","agent_id":"oauth-a"}),
                        ("agent_register",{"action":"unregister","agent_id":"oauth-a"}),
                        ("agent_register",{"action":"register","agent_id":"oauth-a"}),
                        ("hub_mail",{"action":"inbox","agent_id":"oauth-a"}),
                        ("hub_lock",{"action":"release","resource":"foreground_input","agent_id":"oauth-a"}),
                        ("hub_task",{"action":"create","title":"forgery","created_by":"oauth-a"}),
                    ]:
                        denied = tool(hdr_b,sid_b,65,name,**args)
                        self.assertTrue(denied.get("isError"),(name,denied))
                        self.assertNotIn("private-fixture-text",denied["content"][0]["text"])
                    self.assertFalse(tool(hdr_a,sid_a2,66,"agent_register",action="unregister",agent_id="oauth-a").get("isError"))
                    self.assertTrue(tool(hdr_b,sid_b,67,"agent_register",action="register",agent_id="oauth-a").get("isError"))
                    self.assertFalse(tool(hdr_a,sid_a1,68,"agent_register",action="register",agent_id="oauth-a").get("isError"))

                    # Local stdio bridge must also be isolated and blocked with LOCK_HELD
                    sid_br = init_session(http_client, hdr_bridge)
                    res_br = call_hub_lock(http_client, hdr_bridge, sid_br, 5)
                    self.assertFalse(res_br["acquired"])
                    self.assertEqual(res_br["error_code"], "LOCK_HELD")
            finally:
                controls.shutdown()

    def test_uvicorn_keepalive_and_caddy_transport_config(self):
        import ast
        from open_computeruse.server import MCP_TRANSPORT_IDLE_SECONDS

        self.assertGreaterEqual(MCP_TRANSPORT_IDLE_SECONDS, 900)

        main_src = (REPO_ROOT / "src" / "open_computeruse" / "__main__.py").read_text(encoding="utf-8")
        tree = ast.parse(main_src)
        uvicorn_calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "Config"
        ]
        self.assertGreaterEqual(len(uvicorn_calls), 2)
        for call in uvicorn_calls:
            kw = {k.arg: k.value for k in call.keywords if k.arg}
            self.assertIn("timeout_keep_alive", kw)
            val = ast.literal_eval(kw["timeout_keep_alive"])
            self.assertGreaterEqual(val, 75)

        caddy_doc = (REPO_ROOT / "docs" / "SHARED_PUBLIC_TUNNEL_SETUP.md").read_text(encoding="utf-8")
        for directive in ("flush_interval -1", "keepalive 30s", "response_header_timeout 120s", "read_timeout 0", "write_timeout 0"):
            self.assertIn(directive, caddy_doc)

    def test_concurrent_hub_lock_status_and_coord_never_hangs(self):
        import asyncio
        from concurrent.futures import ThreadPoolExecutor

        with TemporaryDirectory() as tmp, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with stage_hub(Path(tmp), listener) as (state, controls, _obs, port):
                token = state.token()
                root = Path(tmp)
                seed_client = Client(port, token)
                seed_client.tool("agent_register", action="register", agent_id="seed-agent", client_type="codex")
                # Seed an already-expiring lock and let it expire to confirm lock_status does not write-lock to clean up.
                seed_client.tool(
                    "hub_lock",
                    action="acquire",
                    resource=f"path:{root / 'temp_expire.txt'}",
                    agent_id="seed-agent",
                    ttl_s=1,
                )
                created = seed_client.tool("hub_task", action="create", title="Concurrency check task")
                self.assertTrue(created["ok"])
                time.sleep(1.05)

                worker_clients = [Client(port, token) for _ in range(6)]

                def worker_call(worker_idx: int) -> list[tuple[str, dict]]:
                    cli = worker_clients[worker_idx]
                    cli.tool("agent_register",action="register",agent_id=f"worker-{worker_idx}")
                    worker_results: list[tuple[str, dict]] = []
                    for step in range(6):
                        idx = worker_idx * 6 + step
                        kind = idx % 4
                        if kind == 0:
                            # Test both filtered (with resource & agent_id) and unfiltered status short-circuit.
                            res_arg = "foreground_input" if idx % 8 == 0 else None
                            agent_arg = f"agent-{idx}" if idx % 8 == 0 else None
                            out = cli.tool("hub_lock", action="status", resource=res_arg, agent_id=agent_arg)
                            worker_results.append(("status", out))
                        elif kind == 1:
                            out = cli.tool(
                                "hub_lock",
                                action="acquire",
                                resource=f"path:{root / 'src' / f'mod_{idx % 3}.py'}",
                                agent_id=f"worker-{worker_idx}",
                                ttl_s=10,
                                wait_timeout_s=0.0,
                            )
                            worker_results.append(("acquire", out))
                        elif kind == 2:
                            out = cli.tool("agent_register", action="list")
                            worker_results.append(("register_list", out))
                        else:
                            out = cli.tool("hub_task", action="list")
                            worker_results.append(("task_list", out))
                    return worker_results

                started = time.monotonic()
                with ThreadPoolExecutor(max_workers=6) as pool:
                    futures = [pool.submit(worker_call, w) for w in range(6)]
                    results = [item for fut in futures for item in fut.result(timeout=3.0)]
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 3.0, f"Concurrent MCP hub calls took {elapsed:.3f}s")
                self.assertEqual(len(results), 36)
                for kind, out in results:
                    if kind == "status":
                        self.assertTrue(out["ok"])
                        self.assertIn("locks", out)
                        # Expired seed lock must not be reported as active.
                        self.assertFalse(
                            any("temp_expire.txt" in lk.get("resource", "") for lk in out["locks"])
                        )
                    elif kind == "register_list":
                        self.assertTrue(out["ok"])
                        self.assertIn("agents", out)
                    elif kind == "task_list":
                        self.assertTrue(out["ok"])
                        self.assertGreaterEqual(out["count"], 1)

                # Also stress async lock_async + synchronous lock_status under asyncio.wait_for < 3s.
                async def async_stress():
                    async def one_round(i: int):
                        if i % 2 == 0:
                            return await asyncio.to_thread(controls.hub.lock_status)
                        return await controls.hub.acquire_lock_async(
                            resource=f"path:{root / f'async_{i % 2}.py'}",
                            agent_id=f"async-agent-{i % 3}",
                            session_key=f"sess-{i % 3}",
                            ttl_s=5,
                            wait_timeout_s=0.05,
                        )

                    await asyncio.wait_for(
                        asyncio.gather(*(one_round(i) for i in range(20))),
                        timeout=3.0,
                    )

                asyncio.run(async_stress())

                # Verify audit write/read path consistency via get_audit_log.
                audit_res = seed_client.tool("get_audit_log", limit=30)
                events = audit_res.get("events", [])
                tools_logged = {ev.get("tool") for ev in events}
                self.assertIn("hub_lock", tools_logged)
                self.assertIn("agent_register", tools_logged)
                self.assertIn("hub_task", tools_logged)

    @unittest.skipUnless(os.name == "nt", "Windows-only path/COM/job-object semantics")
    def test_wgc_status_and_get_status_error_reporting(self):
        from open_computeruse.capture_worker import wgc_status

        if sys.platform == "win32":
            ok_real, err_real = wgc_status()
            self.assertTrue(ok_real, f"Expected WGC available on Windows host, got error: {err_real}")
            self.assertIsNone(err_real)

        with patch("open_computeruse.capture_worker.find_spec", return_value=None):
            ok_missing, err_missing = wgc_status()
            self.assertFalse(ok_missing)
            self.assertIn("windows-capture", err_missing or "")

            with TemporaryDirectory() as tmp, socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                with stage_hub(Path(tmp), listener) as (state, _controls, _obs, port):
                    cli = Client(port, state.token())
                    status_out = cli.tool("get_status")
                    self.assertFalse(status_out["background_capture_available"])
                    self.assertIn("windows-capture", status_out.get("background_capture_error", ""))

        with (
            patch("open_computeruse.capture_worker.find_spec", return_value=object()),
            patch("open_computeruse.capture_worker.importlib.import_module", side_effect=ImportError("mock winrt dll missing")),
        ):
            ok_imp, err_imp = wgc_status()
            self.assertFalse(ok_imp)
            self.assertIn("ImportError", err_imp or "")
            self.assertIn("mock winrt dll missing", err_imp or "")
