"""Tests for Tailscale Funnel domainless extension mode, OAuth hot-reload, and security isolation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient

from open_computeruse.core import Controls
from open_computeruse.endpoint import (
    load_tunnel_extension_config,
    save_tunnel_extension_config,
    validate_tailscale_public_base_url,
)
from open_computeruse.server import create_app
from open_computeruse.state import LocalState
from open_computeruse.tailscale_funnel import TailscaleFunnelManager, preflight_tailscale_funnel


class _FakeJob:
    def __init__(self) -> None:
        self.pids: list[int] = []
        self.closed = False

    def add_process(self, pid: int) -> None:
        self.pids.append(pid)

    def close(self) -> None:
        self.closed = True


class _FakeProc:
    def __init__(self, pid: int = 42424) -> None:
        self.pid = pid
        self.returncode = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout: float | None = None) -> int:
        self.returncode = 0
        return 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class TailscaleFunnelExtensionTests(unittest.TestCase):
    def test_standard_mode_zero_regression_and_isolated_config(self):
        with TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "tunnel-extension.json"
            cfg = load_tunnel_extension_config(cfg_path)
            self.assertEqual(cfg, {"mode": "standard", "tailscale_funnel": {"enabled": False, "port": 443}})

            saved = save_tunnel_extension_config(
                {"mode": "tailscale_funnel", "tailscale_funnel": {"enabled": True, "port": 443}},
                cfg_path,
            )
            self.assertTrue(cfg_path.is_file())
            self.assertEqual(saved["mode"], "tailscale_funnel")
            self.assertEqual(validate_tailscale_public_base_url("https://Demo-PC.tail1234.ts.net/mcp"), "https://demo-pc.tail1234.ts.net")
            with self.assertRaises(ValueError):
                validate_tailscale_public_base_url("https://*.tail1234.ts.net")
            with self.assertRaises(ValueError):
                validate_tailscale_public_base_url("https://example.com")

    def test_preflight_parsing_all_four_states(self):
        missing = preflight_tailscale_funnel(which=lambda _name: None)
        self.assertFalse(missing.ok)
        self.assertEqual(missing.code, "TAILSCALE_NOT_INSTALLED")

        def run_stopped(_argv, **_kw):
            return subprocess.CompletedProcess(
                _argv, 0, stdout=json.dumps({"BackendState": "NeedsLogin", "Self": {"DNSName": ""}}), stderr=""
            )

        not_logged = preflight_tailscale_funnel(which=lambda _n: "C:\\tailscale.exe", runner=run_stopped)
        self.assertFalse(not_logged.ok)
        self.assertEqual(not_logged.code, "TAILSCALE_NOT_LOGGED_IN")

        def run_no_funnel(_argv, **_kw):
            return subprocess.CompletedProcess(
                _argv,
                0,
                stdout=json.dumps({
                    "BackendState": "Running",
                    "Self": {"DNSName": "My-PC.tail1234.ts.net.", "Capabilities": ["https://tailscale.com/cap/https"]},
                }),
                stderr="",
            )

        disabled = preflight_tailscale_funnel(which=lambda _n: "C:\\tailscale.exe", runner=run_no_funnel)
        self.assertFalse(disabled.ok)
        self.assertEqual(disabled.code, "TAILSCALE_FUNNEL_DISABLED")
        self.assertEqual(disabled.dns_name, "my-pc.tail1234.ts.net")

        def run_ready(_argv, **_kw):
            return subprocess.CompletedProcess(
                _argv,
                0,
                stdout=json.dumps({
                    "BackendState": "Running",
                    "Self": {
                        "DNSName": "My-PC.tail1234.ts.net.",
                        "Capabilities": ["https://tailscale.com/cap/https", "https://tailscale.com/cap/funnel"],
                    },
                }),
                stderr="",
            )

        ready = preflight_tailscale_funnel(which=lambda _n: "C:\\tailscale.exe", runner=run_ready)
        self.assertTrue(ready.ok)
        self.assertEqual(ready.code, "READY")
        self.assertEqual(ready.dns_name, "my-pc.tail1234.ts.net")
        self.assertEqual(ready.public_base_url, "https://my-pc.tail1234.ts.net")
        self.assertEqual(ready.mcp_url, "https://my-pc.tail1234.ts.net/mcp")

    def test_dynamic_oauth_metadata_host_whitelist_and_admin_proxy_isolation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            state = LocalState(state_dir)
            state.initialize()
            clients_path = root / "oauth-clients.json"
            std_url = "https://std.example.com/p/mcp"
            # Seed a standard-mode OAuth client before enabling Tailscale extension
            std_controls = Controls(state, coordination_db_path=root / "std_coord.db")
            try:
                std_app = create_app(
                    state,
                    std_controls,
                    port=8088,
                    public_url=std_url,
                    oauth_clients_path=clients_path,
                )
                with TestClient(std_app, base_url="http://127.0.0.1:8088") as std_client:
                    reg = std_client.post(
                        "/register",
                        json={"redirect_uris": ["https://claude.ai/api/mcp/auth_callback"], "client_name": "Std"},
                    )
                    self.assertEqual(reg.status_code, 201)
            finally:
                std_controls.shutdown()

            std_clients_before = json.loads(clients_path.read_text(encoding="utf-8"))["clients"]
            self.assertEqual(len(std_clients_before), 1)
            self.assertEqual(std_clients_before[0]["issuer"], "https://std.example.com/p")

            controls = Controls(state, coordination_db_path=root / "coord.db")
            try:
                hub_token = "hub-local-secret-token"
                with patch.dict(os.environ, {"LOCALAPPDATA": str(root / "localappdata")}):
                    app = create_app(
                        state,
                        controls,
                        port=8089,
                        public_url=std_url,
                        oauth_clients_path=clients_path,
                        hub_local_token=hub_token,
                    )
                    with TestClient(app, base_url="http://127.0.0.1:8089") as client:
                        # Proxy headers on /_hub/admin/* must return 403
                        for bad_hdr in ("X-Forwarded-For", "Tailscale-User-Login"):
                            resp = client.post(
                                "/_hub/admin/public-url",
                                headers={
                                    "Host": "127.0.0.1:8089",
                                    "Authorization": f"Bearer {hub_token}",
                                    bad_hdr: "1.2.3.4",
                                },
                                json={"public_url": "https://demo-pc.tail1234.ts.net"},
                            )
                            self.assertEqual(resp.status_code, 403)

                        resp = client.post(
                            "/_hub/admin/release-all-locks",
                            headers={
                                "Host": "127.0.0.1:8089",
                                "Authorization": f"Bearer {hub_token}",
                                "X-Forwarded-For": "1.2.3.4",
                            },
                        )
                        self.assertEqual(resp.status_code, 403)

                        # Hot-update public URL via loopback admin API
                        resp = client.post(
                            "/_hub/admin/public-url",
                            headers={
                                "Host": "127.0.0.1:8089",
                                "Authorization": f"Bearer {hub_token}",
                            },
                            json={"public_url": "https://demo-pc.tail1234.ts.net"},
                        )
                        self.assertEqual(resp.status_code, 200)
                        self.assertTrue(resp.json()["tunnel_extension"]["active"])

                        # Exact Tailscale host allowed; wildcard/other *.ts.net rejected with 421
                        prm_resp = client.get(
                            "/.well-known/oauth-protected-resource",
                            headers={"Host": "demo-pc.tail1234.ts.net"},
                        )
                        self.assertEqual(prm_resp.status_code, 200)
                        prm = prm_resp.json()
                        self.assertEqual(prm["resource"], "https://demo-pc.tail1234.ts.net/mcp")
                        self.assertEqual(prm["authorization_servers"], ["https://demo-pc.tail1234.ts.net"])

                        asm_resp = client.get(
                            "/.well-known/oauth-authorization-server",
                            headers={"Host": "demo-pc.tail1234.ts.net"},
                        )
                        self.assertEqual(asm_resp.status_code, 200)
                        asm = asm_resp.json()
                        self.assertEqual(asm["issuer"], "https://demo-pc.tail1234.ts.net")
                        self.assertEqual(asm["token_endpoint"], "https://demo-pc.tail1234.ts.net/token")

                        evil_resp = client.get(
                            "/.well-known/oauth-protected-resource",
                            headers={"Host": "evil.tail1234.ts.net"},
                        )
                        self.assertEqual(evil_resp.status_code, 421)

                        # Register Tailscale DCR client and ensure standard-mode client is preserved
                        reg_resp = client.post(
                            "/register",
                            headers={"Host": "demo-pc.tail1234.ts.net"},
                            json={"redirect_uris": ["https://claude.ai/api/mcp/auth_callback"], "client_name": "TS"},
                        )
                        self.assertEqual(reg_resp.status_code, 201)
                        self.assertEqual(reg_resp.json()["issuer"], "https://demo-pc.tail1234.ts.net")
                        all_clients = json.loads(clients_path.read_text(encoding="utf-8"))["clients"]
                        self.assertEqual(len(all_clients), 2)
                        self.assertEqual({c.get("issuer") for c in all_clients}, {"https://std.example.com/p", "https://demo-pc.tail1234.ts.net"})

                        # Standard-mode client must be isolated from Tailscale issuer
                        std_client_id = std_clients_before[0]["client_id"]
                        cross_resp = client.get(
                            "/authorize",
                            headers={"Host": "demo-pc.tail1234.ts.net"},
                            params={
                                "response_type": "code",
                                "client_id": std_client_id,
                                "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
                                "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
                                "code_challenge_method": "S256",
                                "resource": "https://demo-pc.tail1234.ts.net/mcp",
                            },
                        )
                        self.assertEqual(cross_resp.status_code, 400)
                        self.assertIn("invalid_client", cross_resp.text)

                        # Authenticated POST /mcp must pass BOTH BearerGate and TransportSecurityMiddleware on exact Tailscale host
                        mcp_init_resp = client.post(
                            "/mcp",
                            headers={
                                "Host": "demo-pc.tail1234.ts.net",
                                "Authorization": f"Bearer {state.token()}",
                                "Accept": "application/json, text/event-stream",
                                "Content-Type": "application/json",
                            },
                            json={
                                "jsonrpc": "2.0",
                                "id": 1,
                                "method": "initialize",
                                "params": {
                                    "protocolVersion": "2025-03-26",
                                    "capabilities": {},
                                    "clientInfo": {"name": "ts-test", "version": "1.0"},
                                },
                            },
                        )
                        self.assertEqual(mcp_init_resp.status_code, 200)

                        # Non-loopback TCP peer must be rejected on /_hub/admin/* even without forwarding headers
                        non_loopback_sent: list[dict] = []

                        async def _non_loopback_receive():
                            return {"type": "http.request", "body": b"{}", "more_body": False}

                        async def _non_loopback_send(msg):
                            non_loopback_sent.append(msg)

                        import asyncio
                        asyncio.run(app(
                            {
                                "type": "http",
                                "asgi": {"version": "3.0"},
                                "http_version": "1.1",
                                "method": "POST",
                                "scheme": "http",
                                "path": "/_hub/admin/public-url",
                                "raw_path": b"/_hub/admin/public-url",
                                "query_string": b"",
                                "headers": [
                                    (b"host", b"127.0.0.1:8089"),
                                    (b"authorization", f"Bearer {hub_token}".encode("ascii")),
                                ],
                                "client": ("100.64.0.99", 54321),
                                "server": ("127.0.0.1", 8089),
                            },
                            _non_loopback_receive,
                            _non_loopback_send,
                        ))
                        self.assertEqual(non_loopback_sent[0]["status"], 403)

                        # Reset back to standard mode -> exact Tailscale host is immediately rejected
                        reset_resp = client.post(
                            "/_hub/admin/public-url",
                            headers={
                                "Host": "127.0.0.1:8089",
                                "Authorization": f"Bearer {hub_token}",
                            },
                            json={"public_url": None},
                        )
                        self.assertEqual(reset_resp.status_code, 200)
                        after_reset = client.get(
                            "/.well-known/oauth-protected-resource",
                            headers={"Host": "demo-pc.tail1234.ts.net"},
                        )
                        self.assertEqual(after_reset.status_code, 421)
            finally:
                controls.shutdown()

    def test_admin_tunnel_extension_endpoints_and_crash_autoreset(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = LocalState(root / "state")
            state.initialize()
            controls = Controls(state, coordination_db_path=root / "coord.db")
            runner_calls: list[list[str]] = []
            fake_proc = _FakeProc(pid=55555)
            fake_job = _FakeJob()

            def fake_runner(argv, **_kw):
                runner_calls.append(list(argv))
                if len(argv) >= 3 and argv[1] == "status":
                    return subprocess.CompletedProcess(
                        argv,
                        0,
                        stdout=json.dumps({
                            "BackendState": "Running",
                            "Self": {
                                "DNSName": "NodeA.tail999.ts.net.",
                                "Capabilities": ["https://tailscale.com/cap/https", "https://tailscale.com/cap/funnel"],
                            },
                        }),
                        stderr="",
                    )
                if argv[1:3] == ["funnel", "status"]:
                    return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")
                return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

            controls.tailscale_funnel = TailscaleFunnelManager(
                which=lambda _n: "C:\\tailscale.exe",
                runner=fake_runner,
                popen_factory=lambda _argv, **_kw: fake_proc,
                job_factory=lambda: fake_job,
            )
            try:
                hub_token = "hub-local-token-xyz"
                with patch.dict(os.environ, {"LOCALAPPDATA": str(root / "localappdata")}):
                    app = create_app(
                        state,
                        controls,
                        port=8091,
                        public_url="https://std.example.com/p/mcp",
                        oauth_clients_path=root / "oauth-clients.json",
                        hub_local_token=hub_token,
                    )
                    with TestClient(app, base_url="http://127.0.0.1:8091") as client:
                        auth_hdr = {"Host": "127.0.0.1:8091", "Authorization": f"Bearer {hub_token}"}
                        pre = client.get("/_hub/admin/tunnel-extension/preflight", headers=auth_hdr)
                        self.assertEqual(pre.status_code, 200)
                        self.assertEqual(pre.json()["preflight"]["mcp_url"], "https://nodea.tail999.ts.net/mcp")

                        started = client.post("/_hub/admin/tunnel-extension/start", headers=auth_hdr)
                        self.assertEqual(started.status_code, 200)
                        self.assertTrue(started.json()["tunnel_extension"]["active"])
                        self.assertEqual(load_tunnel_extension_config()["mode"], "tailscale_funnel")

                        # keep_config=1 preserves tunnel-extension.json across window close while stopping funnel
                        kept = client.post("/_hub/admin/tunnel-extension/stop?keep_config=1", headers=auth_hdr)
                        self.assertEqual(kept.status_code, 200)
                        self.assertFalse(kept.json()["tunnel_extension"]["active"])
                        self.assertEqual(load_tunnel_extension_config()["mode"], "tailscale_funnel")

                        # Restart and simulate unexpected child exit -> status auto-resets active_public_base_url
                        fake_proc.returncode = None
                        fake_proc.terminated = False
                        started2 = client.post("/_hub/admin/tunnel-extension/start", headers=auth_hdr)
                        self.assertEqual(started2.status_code, 200)
                        fake_proc.returncode = 1
                        st = client.get("/_hub/admin/tunnel-extension/status", headers=auth_hdr)
                        self.assertEqual(st.status_code, 200)
                        self.assertFalse(st.json()["tunnel_extension"]["active"])

                        # Full stop clears config back to standard
                        stopped = client.post("/_hub/admin/tunnel-extension/stop", headers=auth_hdr)
                        self.assertEqual(stopped.status_code, 200)
                        self.assertEqual(load_tunnel_extension_config()["mode"], "standard")

                        # Automatic backup uses exactly the existing loopback admin
                        # authorization, never changes the configured default mode,
                        # and only stops routes it owns.
                        for headers in ({"Host": "nodea.tail999.ts.net", "Authorization": f"Bearer {hub_token}"},
                                        {**auth_hdr, "X-Forwarded-For": "192.0.2.10"},
                                        {"Host": "127.0.0.1:8091"}):
                            denied = client.post("/_hub/admin/tunnel-extension/fallback-start", headers=headers)
                            self.assertIn(denied.status_code, {401, 403, 421})
                        fake_proc.returncode = None
                        fake_proc.terminated = False
                        with patch("open_computeruse.tunnel_network.fallback_enabled", return_value=True):
                            auto = client.post("/_hub/admin/tunnel-extension/fallback-start", headers=auth_hdr)
                            self.assertEqual(auto.status_code, 200)
                            self.assertTrue(auto.json()["tunnel_extension"]["fallback_owned"])
                            self.assertEqual(load_tunnel_extension_config()["mode"], "standard")
                            auto_stop = client.post("/_hub/admin/tunnel-extension/fallback-stop", headers=auth_hdr)
                            self.assertEqual(auto_stop.status_code, 200)
                            self.assertFalse(auto_stop.json()["tunnel_extension"]["active"])
                            self.assertEqual(load_tunnel_extension_config()["mode"], "standard")
                            fake_proc.returncode = None
                            fake_proc.terminated = False
                            manual = client.post("/_hub/admin/tunnel-extension/start", headers=auth_hdr)
                            self.assertTrue(manual.json()["tunnel_extension"]["active"])
                            existing = client.post("/_hub/admin/tunnel-extension/fallback-start", headers=auth_hdr)
                            self.assertFalse(existing.json()["tunnel_extension"]["fallback_owned"])
                            still = client.post("/_hub/admin/tunnel-extension/fallback-stop", headers=auth_hdr)
                            self.assertTrue(still.json()["tunnel_extension"]["active"])
                            client.post("/_hub/admin/tunnel-extension/stop", headers=auth_hdr)
                            controls.hub.set_emergency_stopped(True)
                            blocked = client.post("/_hub/admin/tunnel-extension/fallback-start", headers=auth_hdr)
                            self.assertEqual(blocked.status_code, 403)
            finally:
                controls.shutdown()

    @unittest.skipUnless(os.name == "nt", "Windows-only path/COM/job-object semantics")
    def test_job_object_hosting_and_emergency_stop_cleanup(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = LocalState(root / "state")
            state.initialize()
            controls = Controls(state, coordination_db_path=root / "coord.db")
            try:
                spawned_argvs: list[list[str]] = []
                runner_calls: list[list[str]] = []
                fake_proc = _FakeProc(pid=98765)
                fake_job = _FakeJob()

                def fake_popen(argv, **_kw):
                    spawned_argvs.append(list(argv))
                    return fake_proc

                def fake_runner(argv, **_kw):
                    runner_calls.append(list(argv))
                    return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

                controls.tailscale_funnel = TailscaleFunnelManager(
                    which=lambda _n: "C:\\tailscale.exe",
                    runner=fake_runner,
                    popen_factory=fake_popen,
                    job_factory=lambda: fake_job,
                )
                reset_calls: list[str | None] = []
                controls.set_public_url_listener(reset_calls.append)

                controls.tailscale_funnel.start(
                    8089,
                    public_base_url="https://demo-pc.tail1234.ts.net",
                    on_public_url=controls.set_active_public_url,
                )
                self.assertEqual(spawned_argvs[0], ["C:\\tailscale.exe", "funnel", "http://127.0.0.1:8089"])
                self.assertNotIn("--bg", spawned_argvs[0])
                self.assertEqual(fake_job.pids, [98765])
                self.assertTrue(controls.tunnel_extension_status()["active"])

                # Trigger Esc emergency stop -> must terminate funnel process, run `funnel --https=443 off`, close job, reset URL
                controls.stop()
                self.assertTrue(fake_proc.terminated)
                self.assertTrue(fake_job.closed)
                self.assertIn(["C:\\tailscale.exe", "funnel", "--https=443", "off"], runner_calls)
                self.assertFalse(controls.tunnel_extension_status()["active"])
                self.assertIsNone(reset_calls[-1])
            finally:
                controls.shutdown()


if __name__ == "__main__":
    unittest.main()
