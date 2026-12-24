"""Offline source contracts for fail-closed shim shutdown status propagation."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHIM = (ROOT / "desktop" / "FullAccessShim.cs").read_text(encoding="utf-8-sig")
CONTROLLER = (ROOT / "desktop" / "FullAccessController.cs").read_text(encoding="utf-8-sig")
BACKEND = (ROOT / "src" / "open_computeruse" / "__main__.py").read_text(encoding="utf-8-sig")


class FullAccessShimExitStatusTests(unittest.TestCase):
    def test_wait_failure_cannot_be_treated_as_known(self):
        self.assertIn("private const uint WaitObject0 = 0;", SHIM)
        self.assertIn("var waitResult = WaitForSingleObject(created.process, Infinite);", SHIM)
        self.assertIn(
            "var known = waitResult == WaitObject0 && GetExitCodeProcess(created.process, out code);",
            SHIM,
        )

    def test_unknown_exit_is_existing_unconfirmed_status(self):
        self.assertIn("private const int ShutdownUnconfirmedExit = 26;", SHIM)
        self.assertIn("EMERGENCY_STOP_SHUTDOWN_UNCONFIRMED_EXIT = 26", BACKEND)
        self.assertIn("return known ? unchecked((int)code) : ShutdownUnconfirmedExit;", SHIM)

    def test_unknown_and_safety_stop_statuses_do_not_wait_for_input(self):
        self.assertIn(
            "if (known && code != 0 && code != ControlCExit && code != 25 && code != 26 && !interrupted)",
            SHIM,
        )
        self.assertLess(SHIM.index("if (known && code != 0"), SHIM.index("Console.ReadLine();"))

    def test_controller_latches_unconfirmed_status_instead_of_idle(self):
        self.assertIn(
            "if (code == 25 || code == 26 || stopUnconfirmed || (stopRequested && code != 0))",
            CONTROLLER,
        )
        self.assertIn("requested && !restartBlocked ? FullAccessMode.Idle : FullAccessMode.Faulted", CONTROLLER)


if __name__ == "__main__":
    unittest.main()
