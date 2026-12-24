"""Offline source-contract tests; no WPF, controller, process or network startup."""
import json
import unittest
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
FULL = (DESKTOP / "FullAccessController.cs").read_text(encoding="utf-8")
RUNTIME = (DESKTOP / "RuntimeController.cs").read_text(encoding="utf-8")
APP = (DESKTOP / "DesktopApp.cs").read_text(encoding="utf-8")


class OrderlyCloseContract(unittest.TestCase):
    def test_repeated_stop_joins_existing_operation(self):
        stop = FULL.split("internal Task StopAsync()", 1)[1].split("private async Task", 1)[0]
        self.assertLess(stop.index("if (stopTask != null) return stopTask;"), stop.index("if (process == null)"))
        self.assertIn("if (exitCleanupPending) return exitCleanupTask;", stop)

    def test_stop_waits_for_dispatcher_cleanup(self):
        stop = FULL.split("private async Task StopOwnedProcessAsync", 1)[1].split("private void RequestStop", 1)[0]
        self.assertLess(stop.index("await Task.Run"), stop.index("Sample();"))
        self.assertLess(stop.index("Sample();"), stop.index("await exitCleanupTask;"))
        sample = FULL.split("private void Sample()", 1)[1].split("private int SafeExitCode()", 1)[0]
        self.assertLess(sample.index("exitCleanupTask = completion.Task;"), sample.index("StopTunnelSupervisor();"))
        self.assertLess(sample.index("StopTunnelSupervisor();"), sample.index("completion.TrySetResult(null);"))

    def test_supervisor_uncertainty_remains_latched(self):
        cleanup = FULL.split("private void StopTunnelSupervisor()", 1)[1].split("internal Task StopAsync", 1)[0]
        self.assertIn("stopUnconfirmed = true;", cleanup)
        self.assertIn("process.ExitCode != 0", cleanup)
        self.assertIn("restartBlocked |= stopUnconfirmed;", FULL)
        event = FULL.split("private void HandleTunnelSupervisorExit(", 1)[1].split("private void ScheduleTunnelRestart(", 1)[0]
        self.assertLess(event.index("tunnelExitUnconfirmed = source.ExitCode != 0;"), event.index("tunnelSupervisor = null;"))
        self.assertIn("stopUnconfirmed |= tunnelExitUnconfirmed;", cleanup)
        self.assertIn("stopTask.Status == TaskStatus.RanToCompletion", FULL)
        self.assertIn("!restartBlocked && !stopUnconfirmed", FULL.split("internal bool OwnedStopConfirmed", 1)[1].split("}", 1)[0])

    def test_close_requires_success_and_leaves_window_open_on_failure(self):
        close = APP.split("private async void OnClosing", 1)[1].split("private sealed class", 1)[0]
        self.assertIn("runtime.OwnedStopConfirmed && fullAccess.OwnedStopConfirmed", close)
        self.assertIn("&& !extensionStopUnconfirmed", close)
        self.assertIn("Equals(active, false)", close)
        self.assertIn("extensionStopUnconfirmed = !stopped;", close)
        self.assertNotIn("var safeIdle =", close)
        self.assertIn("Task.WhenAny(safeStop, Task.Delay", close)
        self.assertIn("Task.WhenAny(fullStop, Task.Delay", close)
        failure = close.split("if (!confirmed)", 1)[1].split("closeApproved = true;", 1)[0]
        self.assertIn("closeApproved = false;", failure)
        self.assertIn("window.Show();", failure)
        self.assertIn('"explain.controller_stop_unconfirmed"', failure)
        self.assertIn("return;", failure)
        self.assertIn("!restartBlocked", RUNTIME.split("internal bool OwnedStopConfirmed", 1)[1].split("}", 1)[0])

    def test_warning_locales(self):
        locales = sorted((DESKTOP / "locales").glob("*.json"))
        self.assertEqual(len(locales), 9)
        for locale in locales:
            with self.subTest(locale=locale.name):
                message = json.loads(locale.read_text(encoding="utf-8"))["explain.controller_stop_unconfirmed"]
                self.assertGreater(len(message), 15)
                self.assertNotIn("\ufffd", message)


if __name__ == "__main__":
    unittest.main()
