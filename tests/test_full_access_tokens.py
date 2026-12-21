"""Tests for Full Access long-lived DPAPI-encrypted scoped tokens and Remote Access Master Switch."""

from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

import uvicorn

from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore, META_FILENAME, SECRETS_FILENAME
from open_computeruse.server import create_app
from open_computeruse.state import LocalState


class FullAccessTokenStoreTests(unittest.IsolatedAsyncioTestCase):
    def test_dpapi_storage_persistence_rotate_revoke_and_expiry(self):
        with TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            audits: list[tuple] = []
            now_box = [1_700_000_000.0]

            def clock():
                return now_box[0]

            def audit(tool, risk, outcome, duration_ms, *, detail=None, **kwargs):
                audits.append((tool, outcome, detail))

            store = FullAccessTokenStore(state_dir, audit_fn=audit, clock=clock, use_os_keychain=False)
            issued = store.ensure_tokens()
            local_tok = issued["local_http"]
            pub_tok = issued["public_tunnel"]
            self.assertTrue(local_tok.startswith("gcu-fal."))
            self.assertTrue(pub_tok.startswith("gcu-fap."))
            self.assertNotEqual(local_tok, pub_tok)

            # Encrypted secret file must NOT contain plaintext token prefixes on Windows.
            raw_secret = (state_dir / SECRETS_FILENAME).read_bytes()
            if os.name == "nt":
                self.assertNotIn(b"gcu-fal.", raw_secret)
                self.assertNotIn(b"gcu-fap.", raw_secret)
            meta_text = (state_dir / META_FILENAME).read_text(encoding="utf-8")
            self.assertNotIn(local_tok, meta_text)
            self.assertNotIn(pub_tok, meta_text)

            # Persist across reloads.
            reloaded = FullAccessTokenStore(state_dir, audit_fn=audit, clock=clock, use_os_keychain=False)
            self.assertEqual(reloaded.get_token("local_http"), local_tok)
            self.assertEqual(reloaded.get_token("public_tunnel"), pub_tok)

            # Scope isolation: local_http cannot auth public_tunnel and vice versa.
            c_local, _ = reloaded.authenticate(f"Bearer {local_tok}".encode("ascii"), "local_http")
            self.assertIsNotNone(c_local)
            c_cross1, _ = reloaded.authenticate(f"Bearer {pub_tok}".encode("ascii"), "local_http")
            self.assertIsNone(c_cross1)

            # Remote switch defaults OFF -> rejects even valid public token.
            c_pub_off, reason_off = reloaded.authenticate(f"Bearer {pub_tok}".encode("ascii"), "public_tunnel")
            self.assertIsNone(c_pub_off)
            self.assertEqual(reason_off, "remote_access_disabled")

            # Turn ON with 1 hour auto-close -> accepts public token, rejects local token on public scope.
            reloaded.set_remote_switch(True, auto_close_hours=1.0)
            c_pub_on, reason_on = reloaded.authenticate(f"Bearer {pub_tok}".encode("ascii"), "public_tunnel")
            self.assertIsNotNone(c_pub_on)
            self.assertIsNone(reason_on)
            c_cross2, _ = reloaded.authenticate(f"Bearer {local_tok}".encode("ascii"), "public_tunnel")
            self.assertIsNone(c_cross2)

            # Auto-close expiry after 1 hour.
            now_box[0] += 3601.0
            c_exp, reason_exp = reloaded.authenticate(f"Bearer {pub_tok}".encode("ascii"), "public_tunnel")
            self.assertIsNone(c_exp)
            self.assertEqual(reason_exp, "remote_access_expired")
            self.assertFalse(reloaded.status()["remote_enabled"])

            # Rotate invalidates old token immediately.
            reloaded.rotate("local_http")
            new_local = reloaded.get_token("local_http")
            self.assertNotEqual(new_local, local_tok)
            self.assertIsNone(reloaded.authenticate(f"Bearer {local_tok}".encode("ascii"), "local_http")[0])
            self.assertIsNotNone(reloaded.authenticate(f"Bearer {new_local}".encode("ascii"), "local_http")[0])

            # Revoke invalidates token and does not auto-reissue on ensure_tokens.
            reloaded.revoke("local_http")
            self.assertIsNone(reloaded.get_token("local_http"))
            reloaded.ensure_tokens()
            self.assertIsNone(reloaded.get_token("local_http"))

            events = {e[0] for e in audits}
            self.assertIn("full_access_token_issue", events)
            self.assertIn("full_access_token_rotate", events)
            self.assertIn("full_access_token_revoke", events)
            self.assertIn("full_access_remote_switch", events)
            self.assertIn("full_access_remote_auto_closed", events)

    def test_bearer_gate_enforces_scopes_switch_audit_and_legacy_compat(self):
        def _req(port: int, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, str]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                hdrs = dict(headers or {})
                data = None
                if body is not None:
                    data = json.dumps(body).encode("utf-8")
                    hdrs["Content-Type"] = "application/json"
                conn.request(method, path, body=data, headers=hdrs)
                resp = conn.getresponse()
                return resp.status, resp.read().decode("utf-8", errors="replace")
            finally:
                conn.close()

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            state_dir.mkdir()
            state = LocalState(state_dir, startup_config={
                "public_url": "https://mcp.example.com/p/mcp",
                "data_roots": [],
            })
            activation = FullAccess.issue()
            controls = Controls(state, full_access=activation, coordination_db_path=state_dir / "coord.db")
            controls.hotkey_registered = True
            token_store = FullAccessTokenStore(state_dir, audit_fn=state.audit, use_os_keychain=False)
            issued = token_store.ensure_tokens()
            local_tok = issued["local_http"]
            pub_tok = issued["public_tunnel"]
            legacy_tok = activation.local_credential()

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            port = sock.getsockname()[1]
            server = None
            t = None
            try:
                app = create_app(
                    state, controls, port=port,
                    hub_local_token="hub-admin-secret",
                    full_access_tokens=token_store,
                )
                server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
                t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
                t.start()
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline and not server.started:
                    time.sleep(0.05)
                self.assertTrue(server.started, "uvicorn failed to start")

                call_body = {
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "get_status", "arguments": {}},
                }
                # 1. Local HTTP accepts local_http token, rejects public_tunnel token.
                st_cross, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {pub_tok}",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertEqual(st_cross, 401)

                st_local, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {local_tok}",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertNotIn(st_local, (401, 403))
                meta = token_store.status()["scopes"]["local_http"]
                self.assertEqual(meta["last_tool"], "get_status")
                self.assertIsNotNone(meta["last_used_at"])

                # 2. Forwarded/public request rejected with 403 while remote switch is OFF.
                st_pub_off, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {pub_tok}",
                    "X-Forwarded-For": "203.0.113.9",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertEqual(st_pub_off, 403)
                with patch("open_computeruse.tunnel_network.fallback_enabled", return_value=True):
                    st_fallback_off, fallback_off = _req(port, "POST",
                        "/_hub/admin/tunnel-extension/fallback-start", {}, {"Authorization": "Bearer hub-admin-secret"})
                self.assertEqual(st_fallback_off, 403)
                self.assertEqual(json.loads(fallback_off)["error"], "remote-disabled")

                # 3. Enable remote switch via admin API -> public token allowed, local token still 401.
                st_sw, body_sw = _req(port, "POST", "/_hub/admin/tokens/remote-switch",
                                      {"enabled": True, "auto_close_hours": 8},
                                      {"Authorization": "Bearer hub-admin-secret"})
                self.assertEqual(st_sw, 200)
                self.assertTrue(json.loads(body_sw)["full_access_tokens"]["remote_enabled"])

                st_pub_cross, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {local_tok}",
                    "X-Forwarded-For": "203.0.113.9",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertEqual(st_pub_cross, 401)

                st_pub_on, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {pub_tok}",
                    "X-Forwarded-For": "203.0.113.9",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertNotIn(st_pub_on, (401, 403))

                # 4. Legacy one-time credential still accepted for backward compatibility.
                st_legacy, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {legacy_tok}",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertNotIn(st_legacy, (401, 403))

                # 5. Rotate local token via admin API -> old token immediately returns 401.
                st_rot, _ = _req(port, "POST", "/_hub/admin/tokens/rotate",
                                 {"scope": "local_http"},
                                 {"Authorization": "Bearer hub-admin-secret"})
                self.assertEqual(st_rot, 200)
                st_old_local, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {local_tok}",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertEqual(st_old_local, 401)
            finally:
                if server is not None:
                    server.should_exit = True
                if t is not None:
                    t.join(timeout=5)
                sock.close()
                controls.shutdown()


if __name__ == "__main__":
    unittest.main()
