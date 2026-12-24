"""Test pinned first-observe ordering without launching WPF or a hub."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
BAR = (DESKTOP / "TextBar.cs").read_text(encoding="utf-8")


class SidekickObserveAdmissionTests(unittest.TestCase):
    def test_native_paths_share_the_frame_barrier(self):
        run = BAR.split("private async Task RunMultiStep", 1)[1].split("private async Task CloseActiveStep", 1)[0]
        start = run.index('var admission = SidekickObserveAdmission.Start(token,')
        self.assertLess(run.rindex("EnsurePinnedPlanner(token);", 0, start), start)
        self.assertIn('observeToken => pinnedSession.Call("observe_pinned", observeToken, fields)', run)
        sent = run.index("var snapshot = await admission.Observation;")
        published = run.index("session = pinnedSession;")
        self.assertLess(start, published)
        self.assertLess(published, sent)
        self.assertLess(sent, run.index("EnsurePinnedPlanner(token);", sent))
        self.assertLess(run.index("EnsurePinnedPlanner(token);", sent), run.index("TextPlanner.PlanNextStep", sent))
        self.assertIn("retirement.Request(op, observeAdmission.Retire)", BAR)
        self.assertIn("retirement.Wait(() => true, observeAdmission.Retire)", BAR)
        self.assertIn("retirement.Wait(() => closing || stopRequired, observeAdmission.Retire)", BAR)
        self.assertIn('var ack=await unconfirmedStop.Call("stop",CancellationToken.None);', BAR)

    def test_pinned_admissions_compile_and_run(self):
        csc = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if os.name != "nt" or not csc.is_file():
            self.skipTest("Windows C# compiler unavailable")
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / "admission.exe"
            result = subprocess.run([
                str(csc), "/nologo", "/target:exe", "/langversion:5", f"/out:{exe}",
                str(DESKTOP / "SidekickStopReceipt.cs"),
                str(ROOT / "tests/fixtures/sidekick_observe_admission_fixture.cs"),
            ], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS 5 admission cases", result.stdout)
