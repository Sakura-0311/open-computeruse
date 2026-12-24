"""Offline process-state fixtures for the public supervisor's shutdown receipt."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location("shutdown_launcher_fixture", ROOT / "start-public.py")
launcher = module_from_spec(spec)
spec.loader.exec_module(launcher)


class FakeChild:
    def __init__(self, code=None, wait_codes=()):
        self.code = code
        self.wait_codes = iter(wait_codes)
        self.stdin = Mock()
        self.terminate = Mock()
        self.kill = Mock()

    def poll(self):
        return self.code

    def wait(self, timeout):
        self.code = next(self.wait_codes)
        if self.code is None:
            raise subprocess.TimeoutExpired("synthetic child", timeout)
        return self.code


class PublicShutdownTests(unittest.TestCase):
    def assert_blocked(self, child, *, stop_requested):
        with self.assertRaises(launcher.LauncherError) as caught:
            launcher.finish_backend_shutdown(child, gui=True, stop_requested=stop_requested)
        self.assertEqual(caught.exception.reason, "emergency-restart-blocked")

    def test_confirmed_normal_stop(self):
        child = FakeChild(wait_codes=[0])
        launcher.finish_backend_shutdown(child, gui=True, stop_requested=True)
        child.stdin.close.assert_called_once()
        child.terminate.assert_not_called()

    def test_previous_clean_exit(self):
        child = FakeChild(0)
        launcher.finish_backend_shutdown(child, gui=True, stop_requested=True)
        child.stdin.close.assert_not_called()

    def test_known_unsafe_exits_always_block(self):
        for code in (25, 26):
            for requested in (False, True):
                with self.subTest(code=code, requested=requested):
                    self.assert_blocked(FakeChild(code), stop_requested=requested)

    def test_nonzero_stop_receipt_blocks(self):
        self.assert_blocked(FakeChild(wait_codes=[3]), stop_requested=True)

    def test_forced_termination_even_zero_exit_blocks(self):
        child = FakeChild(wait_codes=[None, 0])
        self.assert_blocked(child, stop_requested=False)
        child.terminate.assert_called_once()
        child.kill.assert_not_called()

    def test_forced_kill_even_zero_exit_blocks(self):
        child = FakeChild(wait_codes=[None, None, 0])
        with patch.object(launcher, "_log_tunnel"):
            self.assert_blocked(child, stop_requested=True)
        child.kill.assert_called_once()

    def test_unretired_child_blocks(self):
        child = FakeChild(wait_codes=[None, None, None])
        with patch.object(launcher, "_log_tunnel"):
            self.assert_blocked(child, stop_requested=True)
        self.assertIsNone(child.poll())

    def test_existing_startup_failure_remains_distinct(self):
        for code in (23, 24):
            with self.subTest(code=code):
                launcher.finish_backend_shutdown(FakeChild(code), gui=True, stop_requested=False)

    def test_supervisor_and_desktop_share_warning_contract(self):
        # This is a source boundary check, not a live WPF or service test.
        source = (ROOT / "start-public.py").read_text(encoding="utf-8")
        self.assertIn('finish_backend_shutdown(backend, gui=args.gui, stop_requested=stop.is_set())', source)
        self.assertIn('raise SystemExit(26 if getattr(error, "reason", "") == "emergency-restart-blocked" else 1)', source)
        runtime = (ROOT / "desktop" / "RuntimeController.cs").read_text(encoding="utf-8")
        self.assertIn('run.FailureReason == "emergency-restart-blocked" ||', runtime)
        self.assertIn('run.EmergencyObserved || run.ForcedStop ||', runtime)
        self.assertIn('run.StopRequested && (exitCode != 0 || (!run.LocalOnly && !run.ReportedStopped))', runtime)
        self.assertIn('restartBlocked = true;', runtime)


if __name__ == "__main__":
    unittest.main()
