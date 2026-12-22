"""Isolated remote-switch transactions; no live OCU server or user state."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from open_computeruse.full_access_tokens import FullAccessTokenStore, RemoteSwitchConflict


class RemoteSwitchCasTests(unittest.TestCase):
    def test_revocation_in_other_process_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            store.ensure_tokens()
            prior = store.set_remote_switch(True, auto_close_hours=8)
            child = subprocess.run([sys.executable, "-c", """
from pathlib import Path
import sys
from open_computeruse.full_access_tokens import FullAccessTokenStore
s = FullAccessTokenStore(Path(sys.argv[1]), use_os_keychain=False)
s.set_remote_switch(False)
""", directory], env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), capture_output=True, timeout=10)
            self.assertEqual(child.returncode, 0, child.stderr)
            with self.assertRaises(RemoteSwitchConflict):
                store.set_remote_switch(True, auto_close_hours=8,
                    expected_generation=prior["remote_generation"], expected_allowed=True)
            self.assertFalse(store.status()["remote_allowed"])
            # Close is always available even with an invalid precondition.
            store.set_remote_switch(False, expected_generation=object(), expected_allowed=object())
            current = store.status()
            enabled = store.set_remote_switch(True, auto_close_hours=8,
                expected_generation=current["remote_generation"], expected_allowed=False)
            self.assertTrue(enabled["remote_allowed"])
            self.assertNotEqual(enabled["remote_generation"], current["remote_generation"])

    def test_first_enable_expiry_and_invalid_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            now = [1700000000.0]
            store = FullAccessTokenStore(Path(directory), clock=lambda: now[0], use_os_keychain=False)
            store.ensure_tokens()
            for generation, allowed in ((False, False), ("", False), (None, "false"), (None, None)):
                with self.subTest(generation=generation, allowed=allowed), self.assertRaises(ValueError):
                    store.set_remote_switch(True, expected_generation=generation, expected_allowed=allowed)
            initial = store.set_remote_switch(True, auto_close_hours=1,
                expected_generation=None, expected_allowed=False)
            now[0] += 3601
            with self.assertRaises(RemoteSwitchConflict):
                store.set_remote_switch(True, auto_close_hours=1,
                    expected_generation=initial["remote_generation"], expected_allowed=True)
            self.assertFalse(store.status()["remote_allowed"])
            # Legacy caller remains compatible; new clients never downgrade to it.
            self.assertTrue(store.set_remote_switch(True, auto_close_hours=1)["remote_allowed"])

    def test_malformed_durable_state_cannot_match_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            store.ensure_tokens()
            initial = store.status()
            meta = store.meta_path
            data = json.loads(meta.read_text(encoding="utf-8"))
            for name, bad in (("auto_close_hours", "8"), ("remote_expires_at", True), ("remote_generation", False)):
                with self.subTest(name=name):
                    corrupt = dict(data, **{name: bad})
                    meta.write_text(json.dumps(corrupt), encoding="utf-8")
                    with self.assertRaises(RemoteSwitchConflict):
                        store.set_remote_switch(True, expected_generation=initial["remote_generation"], expected_allowed=False)
                    self.assertEqual(json.loads(meta.read_text(encoding="utf-8")), corrupt)

    def test_protocol_no_silent_downgrade(self):
        root = Path(__file__).resolve().parents[1]
        csharp = (root / "desktop/FullAccessTokenClient.cs").read_text(encoding="utf-8-sig")
        server = (root / "src/open_computeruse/server.py").read_text(encoding="utf-8")
        self.assertIn('compare ? "/_hub/admin/tokens/remote-switch-cas" : "/_hub/admin/tokens/remote-switch"', csharp)
        self.assertIn('return 409, {"ok": False, "error": "remote_switch_changed"}', server)
        self.assertIn('if "expected_generation" not in body or "expected_allowed" not in body', server)


class RemoteSwitchProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_and_legacy_admin_routes_are_real_asgi_dispatches(self):
        from starlette.applications import Starlette
        from open_computeruse.server import BearerGate, _admin_token_action
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            store.ensure_tokens()
            gate = BearerGate(Starlette(), Starlette(), "unused", ["localhost:1234"], [], lambda *_: None,
                hub_local_token="fixture-admin", full_access_tokens=store,
                admin_tokens_handler=lambda action, body: _admin_token_action(store, action, body))
            async def call(action, body, credential="fixture-admin", forwarded=False):
                sent = []
                async def send(message): sent.append(message)
                async def receive(): return {"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}
                headers = [(b"host", b"localhost:1234"), (b"authorization", ("Bearer " + credential).encode())]
                if forwarded: headers.append((b"x-forwarded-for", b"203.0.113.9"))
                await gate._http({"type": "http", "method": "POST", "path": "/_hub/admin/tokens/" + action,
                    "headers": headers, "client": ("127.0.0.1", 123), "query_string": b""}, receive, send)
                return sent[0]["status"]
            self.assertEqual(await call("remote-switch-cas", {"enabled": True}), 400)
            init = {"enabled": True, "expected_generation": None, "expected_allowed": False}
            self.assertIn(await call("remote-switch-cas", init, credential="wrong"), (401, 403))
            self.assertIn(await call("remote-switch-cas", init, forwarded=True), (401, 403))
            self.assertEqual(await call("remote-switch-cas", init), 200)
            current = store.status()
            self.assertEqual(await call("remote-switch", {"enabled": False}), 200)
            self.assertEqual(await call("remote-switch-cas", {"enabled": True,
                "expected_generation": current["remote_generation"], "expected_allowed": True}), 409)
            self.assertFalse(store.status()["remote_allowed"])
            self.assertEqual(await call("remote-switch", {"enabled": True}), 200)
            self.assertTrue(store.status()["remote_allowed"])
            self.assertEqual(await call("remote-switch-cas", {"enabled": False, "expected_generation": "bogus"}), 200)
            self.assertFalse(store.status()["remote_allowed"])
