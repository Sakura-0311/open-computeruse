"""Run the self-contained Windows voice preference and revocation fixture."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


@unittest.skipUnless(sys.platform == "win32" and CSC.is_file(), "Requires Windows C# compiler and DPAPI")
class VoiceOffPreferenceContracts(unittest.TestCase):
    def test_off_preferences_and_locked_revocation(self):
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(ROOT / "tests/Test-VoiceOffPreferences.ps1")],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60
        )
        self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
        self.assertIn("PASS: Off restart, re-enable, binding normalization, and locked-file revocation", result.stdout)
        self.assertIn("PASS: 9 locale voice settings/failure keys", result.stdout)
