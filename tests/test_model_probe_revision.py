"""Offline checks for draft-revision ownership of connection test results."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


class ModelProbeRevisionTests(unittest.TestCase):
    def test_dialog_invalidates_every_config_edit_and_guards_publication(self):
        form = (ROOT / "desktop/LocalModelConnectionWindow.cs").read_text(encoding="utf-8-sig")
        for event in ("provider.SelectionChanged", "pairTarget.SelectionChanged", "endpoint.TextChanged",
                      "model.TextChanged", "key.PasswordChanged"):
            handler = form.split(event + " += delegate", 1)[1].split("};", 1)[0]
            self.assertIn("InvalidateModelProbe()", handler, event)
        invalidate = form.split("private void InvalidateModelProbe()", 1)[1].split("private static Button", 1)[0]
        self.assertIn("modelProbe.Invalidate()", invalidate)
        self.assertIn('result.Text = ""', invalidate)
        probe = form.split("test.Click += async delegate", 1)[1].split("remove.Click", 1)[0]
        self.assertIn("TestConnection(candidate, operation.Token)", probe)
        self.assertEqual(probe.count("if (modelProbe.CanPublish(operation))"), 2)
        self.assertIn("Closed += delegate { modelProbe.Close();", form)

    @unittest.skipUnless(sys.platform == "win32" and CSC.is_file(), "Requires Windows C# compiler")
    def test_synthetic_cancelled_and_out_of_order_probes(self):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "ModelProbeFixture.exe"
            build = subprocess.run(
                [str(CSC), "/nologo", "/utf8output", "/langversion:5", f"/out:{exe}",
                 str(ROOT / "desktop/ModelProbeRevision.cs"), str(ROOT / "tests/fixtures/model_probe_revision_fixture.cs")],
                capture_output=True, encoding="utf-8", errors="replace", timeout=30,
            )
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            result = subprocess.run([str(exe)], capture_output=True, encoding="utf-8", errors="replace", timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS: stale results cannot publish", result.stdout)
