"""Offline shutdown-receipt checks; every service/runtime dependency is mocked."""
from contextlib import ExitStack
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import MagicMock, patch

from open_computeruse import __main__ as launcher


class SafeModeShutdownTests(unittest.TestCase):
    def run_fixture(self, transport, *, stopped=False, accepted=False,
                    close_results=(True,), confirmed=True, mac=False,
                    thread_alive=(False,), runtime_error=None, registered=True):
        controls = MagicMock()
        controls.stopped = threading.Event()
        controls.latch_stop.side_effect = controls.stopped.set
        controls.shutdown.side_effect = controls.stopped.set
        if stopped:
            controls.stopped.set()
        state = MagicMock()
        state.folder = Path("synthetic-fixture")
        hotkey = MagicMock()
        hotkey.start.return_value = registered
        hotkey.accepted_stop = accepted
        hotkey.close.side_effect = close_results
        hotkey._thread.is_alive.side_effect = thread_alive
        listener = MagicMock()
        listener.getsockname.return_value = ("fixture", 0)
        fake_server = MagicMock()
        with ExitStack() as stack:
            for name, value in {
                "LocalState": state, "default_state_dir": state.folder,
                "initialize_policy": None, "Controls": controls,
                "is_macos": mac, "is_windows": not mac,
                "StopHotkey": hotkey, "MacOSEscapeMonitor": hotkey,
                "enable_per_monitor_dpi": None, "update_recovery_pending": False,
                "default_access_mode": "safe", "listen": listener,
                "wgc_status": (True, None), "_env_hub_port": None,
                "default_hub_runtime_path": Path("synthetic-fixture/hub.json"),
                "build_hub_runtime_info": {}, "write_hub_runtime": None,
                "create_app": object(), "create_stdio_server": fake_server,
            }.items():
                stack.enter_context(patch.object(launcher, name, return_value=value))
            stack.enter_context(patch.object(launcher.uvicorn, "Server", return_value=fake_server))
            stack.enter_context(patch.object(launcher.uvicorn, "Config"))
            stack.enter_context(patch.object(launcher.secrets, "token_urlsafe", return_value="fixture"))
            clear_runtime = stack.enter_context(patch.object(launcher, "clear_hub_runtime", side_effect=runtime_error))
            confirm = stack.enter_context(patch.object(launcher, "_confirm_stopped_before_shutdown", return_value=confirmed))
            stack.enter_context(patch.object(launcher, "_warn_unconfirmed_emergency_stop"))
            stack.enter_context(patch.object(sys, "argv", ["open-computeruse", "serve", "--access-mode", "safe"]))
            entry = launcher.main if transport == "http" else lambda: launcher.serve_stdio(no_bridge=True)
            if runtime_error:
                with self.assertRaises(type(runtime_error)):
                    entry()
                code = None
            else:
                code = entry()
        controls.shutdown.assert_called_once()
        if transport == "http":
            clear_runtime.assert_called_once()
        if registered:
            fake_server.run.assert_called_once()
        else:
            fake_server.run.assert_not_called()
        return code, controls, hotkey, confirm

    def test_clean_exit_never_converts_shutdown_to_emergency_stop(self):
        for transport in ("http", "stdio"):
            for mac in (False, True):
                with self.subTest(transport=transport, mac=mac):
                    code, controls, hotkey, confirm = self.run_fixture(transport, mac=mac)
                    self.assertEqual(code, 0)
                    hotkey.close.assert_called_once()
                    controls.latch_stop.assert_not_called()
                    confirm.assert_not_called()

    def test_latched_stop_without_receipt_exits_unconfirmed(self):
        for transport in ("http", "stdio"):
            for mac in (False, True):
                with self.subTest(transport=transport, mac=mac):
                    code, controls, _, confirm = self.run_fixture(transport, stopped=True, confirmed=False, mac=mac)
                    self.assertEqual(code, launcher.EMERGENCY_STOP_SHUTDOWN_UNCONFIRMED_EXIT)
                    confirm.assert_called_once_with(controls)

    def test_latched_confirmed_stop_exits_successfully(self):
        for transport in ("http", "stdio"):
            for mac in (False, True):
                with self.subTest(transport=transport, mac=mac):
                    code, controls, _, confirm = self.run_fixture(transport, stopped=True, mac=mac)
                    self.assertEqual(code, 0)
                    confirm.assert_called_once_with(controls)

    def test_windows_late_accepted_hotkey_requires_confirmation(self):
        for transport in ("http", "stdio"):
            with self.subTest(transport=transport):
                code, controls, _, confirm = self.run_fixture(transport, accepted=True, confirmed=False)
                self.assertEqual(code, launcher.EMERGENCY_STOP_SHUTDOWN_UNCONFIRMED_EXIT)
                controls.latch_stop.assert_called_once()
                confirm.assert_called_once_with(controls)

    def test_uncertain_hotkey_retirement_is_never_clean_exit(self):
        for transport in ("http", "stdio"):
            for mac in (False, True):
                with self.subTest(transport=transport, mac=mac):
                    code, controls, hotkey, confirm = self.run_fixture(
                        transport, mac=mac, close_results=(False, False), thread_alive=(True, True))
                    self.assertEqual(code, launcher.EMERGENCY_STOP_SHUTDOWN_UNCONFIRMED_EXIT)
                    self.assertEqual(hotkey.close.call_count, 2)
                    controls.latch_stop.assert_called_once()
                    confirm.assert_called_once_with(controls)

    def test_retirement_retry_and_confirmed_stop_can_succeed(self):
        for mac in (False, True):
            with self.subTest(mac=mac):
                code, controls, hotkey, confirm = self.run_fixture(
                    "stdio", mac=mac, close_results=(False, True), thread_alive=(True, False))
                self.assertEqual(code, 0)
                self.assertEqual(hotkey.close.call_count, 2)
                controls.latch_stop.assert_called_once()
                confirm.assert_called_once_with(controls)

    def test_runtime_cleanup_error_still_closes_and_shuts_down(self):
        _, controls, hotkey, confirm = self.run_fixture("http", stopped=True, confirmed=False, runtime_error=OSError("fixture"))
        hotkey.close.assert_called_once()
        confirm.assert_called_once_with(controls)

    def test_unavailable_hotkey_preserves_startup_exit(self):
        for transport in ("http", "stdio"):
            with self.subTest(transport=transport):
                code, controls, hotkey, confirm = self.run_fixture(transport, registered=False)
                self.assertEqual(code, launcher.EMERGENCY_HOTKEY_UNAVAILABLE_EXIT)
                controls.latch_stop.assert_called_once()
                hotkey.close.assert_called_once()
                confirm.assert_called_once_with(controls)


if __name__ == "__main__":
    unittest.main()
