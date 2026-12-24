"""Regression tests for shared Esc emergency stop and fail-closed launch gate."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from open_computeruse import approval
from open_computeruse import __main__ as launcher


@unittest.skipUnless(os.name == "nt", "Windows global hotkey sharing requires Win32")
class SharedEscHotkeyTests(unittest.TestCase):
    def test_two_instances_share_real_esc_broadcast_and_auto_takeover(self):
        # Pre-existing signal from an earlier session must never stop a fresh instance.
        with tempfile.TemporaryDirectory(prefix="ocu-esc-share-") as directory:
            signal_file = Path(directory) / "esc-stop-broadcast.json"
            signal_file.write_text(json.dumps({"ts": time.time() - 60}), encoding="utf-8")

            count_a, count_b = [], []
            lock = threading.Lock()
            owner = approval.StopHotkey(lambda: (lock.acquire(), count_a.append(1), lock.release()), broadcast_path=signal_file)
            follower = approval.StopHotkey(lambda: (lock.acquire(), count_b.append(1), lock.release()), broadcast_path=signal_file)
            try:
                self.assertTrue(owner.start(), "owner must register shared Esc")
                self.assertTrue(owner._registered, "first instance should hold global Esc")
                self.assertTrue(follower.start(), "second instance must join shared Esc instead of failing")
                self.assertFalse(follower._registered, "second instance should share rather than duplicate global Esc")

                time.sleep(0.35)
                self.assertEqual(count_a, [], "stale signal from earlier session must not trigger owner")
                self.assertEqual(count_b, [], "stale signal from earlier session must not trigger follower")

                # Deliver a real WM_HOTKEY message to the owner's message thread (no physical keypress).
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                ok = user32.PostThreadMessageW(wintypes.DWORD(owner._thread.native_id), wintypes.UINT(approval._WM_HOTKEY), wintypes.WPARAM(approval._HOTKEY_ID), wintypes.LPARAM(0))
                self.assertTrue(ok, "PostThreadMessageW failed")

                deadline = time.time() + 3.0
                while time.time() < deadline and (len(count_a) < 1 or len(count_b) < 1):
                    time.sleep(0.05)
                self.assertEqual(count_a, [1], "owner callback must fire exactly once on Esc")
                self.assertEqual(count_b, [1], "follower callback must fire via broadcast on shared Esc")
                self.assertTrue(owner.accepted_stop)
                self.assertTrue(follower.accepted_stop)

                # Owner exits -> follower automatically takes over global Esc registration.
                self.assertTrue(owner.close())
                deadline = time.time() + 3.0
                while time.time() < deadline and not follower._registered:
                    time.sleep(0.05)
                self.assertTrue(follower._registered, "follower should take over Esc after owner exits")
            finally:
                owner.close()
                follower.close()

            # After all instances close, Esc must be free to register again.
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            self.assertTrue(user32.RegisterHotKey(None, 0x777, 0x4000, 0x1B), "Esc must be released after close")
            user32.UnregisterHotKey(None, 0x777)

    def test_fail_closed_when_both_hotkey_and_broadcast_unavailable(self):
        with tempfile.TemporaryDirectory(prefix="ocu-esc-closed-") as directory:
            blocker = Path(directory) / "not-a-dir"
            blocker.write_text("regular file", encoding="utf-8")
            bad_path = blocker / "sub" / "esc-stop.json"  # parent is a regular file -> cannot create directory

            with patch("open_computeruse.approval.ctypes.WinDLL") as win_dll:
                user32 = MagicMock()
                user32.RegisterHotKey.return_value = False
                user32.PeekMessageW.return_value = 0
                win_dll.return_value = user32
                hk = approval.StopHotkey(lambda: None, broadcast_path=bad_path)
                try:
                    self.assertFalse(hk.start(), "must fail closed when neither hotkey nor shared channel works")
                finally:
                    hk.close()

            # Launcher gate still latches stop and refuses to start the server (existing safety invariant).
            controls = MagicMock()
            hotkey = MagicMock()
            hotkey.start.return_value = False
            with patch.object(launcher, "_confirm_stopped_before_shutdown", return_value=True), \
                 patch.object(launcher.sys, "stderr"):
                self.assertFalse(launcher.require_emergency_hotkey(controls, hotkey))
            controls.latch_stop.assert_called_once()
            hotkey.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
