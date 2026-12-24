"""Isolated remote-switch transactions; no live OCU server or user state."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from open_computeruse.full_access_tokens import FullAccessTokenStore, RemoteSwitchConflict, TokenStorageError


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
                expected_generation=store.status()["remote_generation"], expected_allowed=False)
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
                    with self.assertRaises((RemoteSwitchConflict, TokenStorageError)):
                        store.set_remote_switch(True, expected_generation=initial["remote_generation"], expected_allowed=False)
                    self.assertEqual(json.loads(meta.read_text(encoding="utf-8")), corrupt)

    def test_corrupt_or_partial_pair_cannot_enable_or_reissue(self):
        for damage in ("missing_secrets", "bad_secrets", "missing_meta", "missing_scope"):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as directory:
                store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
                store.ensure_tokens()
                initial = store.status()
                if damage == "missing_secrets": store.secrets_path.unlink()
                elif damage == "bad_secrets": store.secrets_path.write_bytes(b"invalid")
                elif damage == "missing_meta": store.meta_path.unlink()
                else:
                    meta = json.loads(store.meta_path.read_text(encoding="utf-8"))
                    del meta["scopes"]["public_tunnel"]
                    store.meta_path.write_text(json.dumps(meta), encoding="utf-8")
                with self.assertRaises(TokenStorageError):
                    store.set_remote_switch(True, expected_generation=initial["remote_generation"], expected_allowed=False)
                with self.assertRaises(TokenStorageError): store.ensure_tokens()

    def test_fresh_close_then_ensure_and_rotated_preview_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            store.set_remote_switch(False)
            self.assertTrue(store.secrets_path.is_file())
            store.ensure_tokens()
            snapshot = store.status()
            previous = store.meta_path.read_bytes()
            store.rotate("public_tunnel")
            store.meta_path.write_bytes(previous)  # emulate failed second durable write
            with self.assertRaises(TokenStorageError):
                store.set_remote_switch(True, expected_generation=snapshot["remote_generation"], expected_allowed=False)
            with self.assertRaises(TokenStorageError): store.ensure_tokens()

    def test_revoked_pair_missing_metadata_close_does_not_reissue(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            store.ensure_tokens(); store.revoke("both")
            store.meta_path.unlink()
            store.set_remote_switch(False)
            self.assertFalse(store.is_remote_allowed()[0])
            self.assertTrue(json.loads(store.meta_path.read_text(encoding="utf-8"))["credential_recovery_required"])
            reopened = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            with self.assertRaises(TokenStorageError): reopened.ensure_tokens()
            self.assertIsNone(reopened.get_token("local_http"))
            self.assertIsNone(reopened.get_token("public_tunnel"))
            with self.assertRaises(TokenStorageError): reopened.set_remote_switch(True)

    def test_usage_flush_cannot_normalize_interrupted_rotation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            store.ensure_tokens()
            store.set_remote_switch(True, auto_close_hours=1)
            previous = store.meta_path.read_bytes()
            store.rotate("public_tunnel")
            store.meta_path.write_bytes(previous)
            self.assertFalse(store.is_remote_allowed(now=253402300799)[0])
            self.assertEqual(store.meta_path.read_bytes(), previous)  # TTL cannot normalize the corrupt pair
            store.record_usage("local_http", source="fixture", tool="fixture", force_flush=True)
            self.assertTrue(json.loads(store.meta_path.read_text(encoding="utf-8"))["credential_recovery_required"])
            with self.assertRaises(TokenStorageError): store.ensure_tokens()

    def test_recovery_veto_persists_before_repaired_secret_and_failed_second_write(self):
        from unittest.mock import patch
        for op in ("rotate", "revoke"):
            with self.subTest(op=op), tempfile.TemporaryDirectory() as directory:
                store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
                store.set_remote_switch(False)  # valid genuinely unissued pair
                store.secrets_path.unlink()
                actual_write = store._write_meta
                calls = [0]
                def write(meta):
                    calls[0] += 1
                    if calls[0] == 2: raise OSError("fixture second metadata write failure")
                    actual_write(meta)
                with patch.object(store, "_write_meta", side_effect=write):
                    with self.assertRaises(OSError): getattr(store, op)("both")
                self.assertEqual(calls[0], 2)
                rebuilt = FullAccessTokenStore(Path(directory), use_os_keychain=False)
                self.assertTrue(rebuilt.status()["credential_recovery_required"])
                self.assertFalse(rebuilt.status()["remote_enabled"])
                with self.assertRaises(TokenStorageError): rebuilt.ensure_tokens()
            with self.subTest(op=op, failure="first"), tempfile.TemporaryDirectory() as directory:
                store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
                store.set_remote_switch(False); store.secrets_path.unlink()
                with patch.object(store, "_write_meta", side_effect=OSError("fixture first write failure")):
                    with self.assertRaises(OSError): getattr(store, op)("both")
                self.assertFalse(store.secrets_path.exists())

    def test_native_binding_or_pending_never_falls_back_to_file_pair(self):
        from unittest.mock import patch
        from open_computeruse.full_access_tokens import KEYCHAIN_BINDING_FILENAME, KEYCHAIN_PENDING_FILENAME
        module = "open_computeruse.full_access_tokens."
        for marker in (KEYCHAIN_BINDING_FILENAME, KEYCHAIN_PENDING_FILENAME):
            with self.subTest(marker=marker), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                with patch(module + "_native_keychain_enabled", return_value=False):
                    original = FullAccessTokenStore(folder, use_os_keychain=False)
                    original.ensure_tokens(); original.set_remote_switch(True)
                    creds = original.secrets_path.read_bytes()
                    metadata = original.meta_path.read_bytes()
                (folder / marker).write_text("{}", encoding="utf-8")
                with patch(module + "_native_keychain_enabled", return_value=True), \
                     patch(module + "_unprotect_secret_bytes", side_effect=AssertionError("file decryption forbidden")) as decrypt, \
                     patch(module + "_macos_keychain_read", side_effect=AssertionError("real Keychain forbidden")), \
                     patch(module + "_macos_keychain_write", side_effect=AssertionError("real Keychain forbidden")):
                    store = FullAccessTokenStore(folder, use_os_keychain=False)
                    self.assertIsNone(store.get_token("local_http"))
                    self.assertIsNone(store.get_token("public_tunnel"))
                    self.assertFalse(store.status()["remote_allowed"])
                    with self.assertRaises(TokenStorageError): store.ensure_tokens()
                    decrypt.assert_not_called()
                    self.assertEqual(original.secrets_path.read_bytes(), creds)
                    self.assertEqual(original.meta_path.read_bytes(), metadata)

    def test_initial_store_identity_is_distinct(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            left = FullAccessTokenStore(Path(a), use_os_keychain=False)
            right = FullAccessTokenStore(Path(b), use_os_keychain=False)
            left.ensure_tokens(); right.ensure_tokens()
            with self.assertRaises(RemoteSwitchConflict):
                right.set_remote_switch(True, expected_generation=left.status()["remote_generation"], expected_allowed=False)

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
            partial = iter([{"type": "http.request", "body": json.dumps({"enabled": True}).encode(), "more_body": True}, {"type": "http.disconnect"}])
            async def partial_receive(): return next(partial)
            async def ignore_send(message): pass
            await gate._http({"type": "http", "method": "POST", "path": "/_hub/admin/tokens/remote-switch", "headers": [(b"host", b"localhost:1234"), (b"authorization", b"Bearer fixture-admin")], "client": ("127.0.0.1", 123), "query_string": b""}, partial_receive, ignore_send)
            self.assertFalse(store.status()["remote_allowed"])
            self.assertEqual(await call("remote-switch-cas", {"enabled": True}), 400)
            init = {"enabled": True, "expected_generation": store.status()["remote_generation"], "expected_allowed": False}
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
