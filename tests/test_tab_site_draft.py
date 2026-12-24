"""Run the Windows plugin-scope draft regression without a browser or real permissions."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


@unittest.skipUnless(sys.platform == "win32" and CSC.is_file(), "Requires Windows C# compiler")
class TabSiteDraftContracts(unittest.TestCase):
    def test_draft_and_revocation_transitions(self):
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(ROOT / "tests/Test-TabSiteDraft.ps1")],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60
        )
        self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
        self.assertIn("PASS: 15 synthetic plugin-scope draft assertions", result.stdout)
