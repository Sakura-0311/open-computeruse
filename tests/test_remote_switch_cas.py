"""Isolated remote-switch transactions; no live OCU server or user state."""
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

    def test_protocol_no_silent_downgrade(self):
        root = Path(__file__).resolve().parents[1]
        csharp = (root / "desktop/FullAccessTokenClient.cs").read_text(encoding="utf-8-sig")
        server = (root / "src/open_computeruse/server.py").read_text(encoding="utf-8")
        self.assertIn('compare ? "/_hub/admin/tokens/remote-switch-cas" : "/_hub/admin/tokens/remote-switch"', csharp)
        self.assertIn('return 409, {"ok": False, "error": "remote_switch_changed"}', server)
        self.assertIn('if "expected_generation" not in body or "expected_allowed" not in body', server)
