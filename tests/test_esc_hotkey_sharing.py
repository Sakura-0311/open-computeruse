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
        user32_probe = ctypes.WinDLL("user32", use_last_error=True)
        if not user32_probe.RegisterHotKey(None, 0x778, 0x4000, 0x1B):
            self.skipTest(
                "Global Esc hotkey is currently held by another live process on this host "
                "(e.g., running OCU session); skipped to avoid disturbing host state"
            )
        user32_probe.UnregisterHotKey(None, 0x778)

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

            def fake_windll(name, use_last_error=False):
                if name.lower() == "kernel32":
                    k32 = MagicMock()
                    k32.OpenMutexW.return_value = 0
                    return k32
                return user32

            with patch("open_computeruse.approval.ctypes.WinDLL", side_effect=fake_windll):
                user32 = MagicMock()
                user32.RegisterHotKey.return_value = False
                user32.PeekMessageW.return_value = 0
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

    def test_fail_closed_when_third_party_holds_esc_even_with_writable_broadcast(self):
        with tempfile.TemporaryDirectory(prefix="ocu-esc-3p-") as directory:
            signal_file = Path(directory) / "esc-stop-broadcast.json"
            user32 = MagicMock()
            user32.RegisterHotKey.return_value = False
            user32.PeekMessageW.return_value = 0
            k32 = MagicMock()
            k32.OpenMutexW.return_value = 0  # No live OCU owner mutex

            def fake_windll(name, use_last_error=False):
                return k32 if name.lower() == "kernel32" else user32

            with patch("open_computeruse.approval.ctypes.WinDLL", side_effect=fake_windll):
                hk = approval.StopHotkey(lambda: None, broadcast_path=signal_file)
                try:
                    self.assertFalse(hk.start(), "must fail closed when a third-party app occupies Esc")
                finally:
                    hk.close()

    def test_owner_follower_broadcast_and_takeover_with_real_mutex(self):
        with tempfile.TemporaryDirectory(prefix="ocu-esc-mutex-") as directory:
            signal_file = Path(directory) / "esc-stop-broadcast.json"
            holder_lock = threading.Lock()
            holder_id = [None]
            real_windll = ctypes.WinDLL

            def make_fake_user32(tag):
                u32 = MagicMock()
                pending_msg = threading.Event()
                u32._pending_msg = pending_msg

                def register_hk(_hwnd, _id, _mods, _vk):
                    with holder_lock:
                        if holder_id[0] is None or holder_id[0] == tag:
                            holder_id[0] = tag
                            return 1
                        return 0

                def unregister_hk(_hwnd, _id):
                    with holder_lock:
                        if holder_id[0] == tag:
                            holder_id[0] = None
                    return 1

                def peek_msg(msg_ptr, _hwnd, _min, _max, remove_flag):
                    if remove_flag == 1 and pending_msg.is_set():
                        pending_msg.clear()
                        msg_obj = ctypes.cast(msg_ptr, ctypes.POINTER(approval._Message)).contents
                        msg_obj.message = approval._WM_HOTKEY
                        msg_obj.wParam = approval._HOTKEY_ID
                        return 1
                    return 0

                u32.RegisterHotKey.side_effect = register_hk
                u32.UnregisterHotKey.side_effect = unregister_hk
                u32.PeekMessageW.side_effect = peek_msg
                u32.PostThreadMessageW.return_value = 1
                return u32

            u32_a = make_fake_user32("owner")
            u32_b = make_fake_user32("follower")
            next_u32 = iter([u32_a, u32_b])

            def fake_windll(name, use_last_error=False):
                if name.lower() == "user32":
                    # Only serve our two fake user32 handles on thread start; close() may also call user32.
                    try:
                        return next(next_u32)
                    except StopIteration:
                        return MagicMock(PostThreadMessageW=MagicMock(return_value=1))
                return real_windll(name, use_last_error=use_last_error)

            count_a, count_b = [], []
            lock = threading.Lock()
            owner = approval.StopHotkey(lambda: (lock.acquire(), count_a.append(1), lock.release()), broadcast_path=signal_file)
            follower = approval.StopHotkey(lambda: (lock.acquire(), count_b.append(1), lock.release()), broadcast_path=signal_file)
            try:
                with patch("open_computeruse.approval.ctypes.WinDLL", side_effect=fake_windll):
                    self.assertTrue(owner.start(), "owner must register and acquire real named mutex")
                    self.assertTrue(owner._registered)
                    self.assertIsNotNone(owner._owner_mutex)

                    # Follower sees real Win32 named mutex held by owner -> joins as follower.
                    self.assertTrue(follower.start(), "follower must join when real OCU owner mutex is alive")
                    self.assertFalse(follower._registered)

                    # Simulate Esc press on owner -> broadcasts to follower.
                    u32_a._pending_msg.set()
                    deadline = time.time() + 3.0
                    while time.time() < deadline and (len(count_a) < 1 or len(count_b) < 1):
                        time.sleep(0.05)
                    self.assertEqual(count_a, [1])
                    self.assertEqual(count_b, [1])

                    # Owner exits -> releases Esc & mutex -> follower takes over and acquires real mutex.
                    self.assertTrue(owner.close())
                    deadline = time.time() + 3.0
                    while time.time() < deadline and not follower._registered:
                        time.sleep(0.05)
                    self.assertTrue(follower._registered, "follower must take over after owner closes")
                    self.assertIsNotNone(follower._owner_mutex)
            finally:
                owner.close()
                follower.close()


if __name__ == "__main__":
    unittest.main()
