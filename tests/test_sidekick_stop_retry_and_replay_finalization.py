"""Offline receipt classifier and WPF wiring checks; no native UI or app session."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
BAR = (DESKTOP / "TextBar.cs").read_text(encoding="utf-8")


def section(start, end):
    return BAR.split(start, 1)[1].split(end, 1)[0]


class SidekickRetryAndReplayTests(unittest.TestCase):
    def test_retry_updates_capsule_and_subtitle_after_ack_only(self):
        mark = section("void MarkStopUnconfirmed(", "private bool decliningIncoming")
        self.assertLess(mark.index('lastState == "unknown"'), mark.index('lastState = "unknown"'))
        retry = section("async Task StopFromUi()", "async void Dismiss()")
        classify = retry.index("ConfirmedRetryStatus(ack, actionUnknownBeforeStopFailure)")
        self.assertGreater(retry.index("unconfirmedStop=null;"), classify)
        self.assertIn('SetStatus(confirmedStatus ?? "unknown")', retry)
        self.assertIn('if (confirmedStatus == "stopped") subtitle.ShowStopped()', retry)
        self.assertIn('else if (confirmedStatus == "unknown") subtitle.ShowMessage(T("unknown")', retry)
        self.assertIn('else subtitle.ShowMessage(I18n.T("capsule.stop_unconfirmed")', retry)

    def test_only_resume_reuses_paused_replay(self):
        reset = section("void ResetPausedTask(bool keepQuestionDraft = false)", "void HandleEnterInput()")
        self.assertIn('FinishReplay(lastState == "unknown" ? "unknown" : "stopped")', reset)
        begin = section("async void Begin(bool resuming)", "private Task polling;")
        self.assertIn('if (!resuming)\n            {\n                if (taskPaused) ResetPausedTask();', begin)
        self.assertIn('if (resuming && !PlannerSettings.SameRoute(saved, currentPlanner)) { ResetPausedTask(true);', begin)
        closed = section("Closed += delegate", "SourceInitialized += delegate")
        self.assertIn('if (taskPaused) FinishReplay', closed)
        finish = BAR.split("private async Task Finish(", 1)[1]
        self.assertIn('if (!taskPaused)\n            {\n                currentTaskIdentity = null;\n                FinishReplay(lastState ?? "finished");', finish)

    def test_receipt_matrix_compiles_and_runs(self):
        csc = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if os.name != "nt" or not csc.is_file():
            self.skipTest("Windows C# compiler unavailable")
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / "retry.exe"
            result = subprocess.run([
                str(csc), "/nologo", "/target:exe", "/langversion:5", f"/out:{exe}",
                str(DESKTOP / "SidekickStopReceipt.cs"),
                str(ROOT / "tests/fixtures/sidekick_retry_status_fixture.cs"),
            ], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS 7", result.stdout)


if __name__ == "__main__":
    unittest.main()
