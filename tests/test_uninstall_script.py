"""Regression tests for uninstall.ps1 endpoint fields, native host key names, and DSH consent cleanup."""
from pathlib import Path
import os
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class UninstallScriptTests(unittest.TestCase):
    def test_uninstall_script_targets_real_keys_and_endpoint_fields(self):
        text = (ROOT / "uninstall.ps1").read_text(encoding="utf-8")
        self.assertIn("com.gemini_mcp.tab_fixture", text)
        self.assertIn("bind_port", text)
        self.assertIn("$ep.path", text)
        self.assertIn("[switch]$RemoveDshConsent", text)
        self.assertIn("DshHostConsent", text)
        self.assertIn("dsh-ocu-consent", text)
        self.assertIn("$RemoveDshConsent = $true", text)

    @unittest.skipUnless(os.name == "nt", "PowerShell syntax check requires Windows")
    def test_uninstall_script_parses_cleanly(self):
        script = str((ROOT / "uninstall.ps1").resolve())
        ps = (
            "$errs = $null; "
            "[void][System.Management.Automation.Language.Parser]::ParseFile($env:OCU_UNINSTALL, [ref]$null, [ref]$errs); "
            "if ($errs -and $errs.Count -gt 0) { $errs | ForEach-Object { Write-Error $_.Message }; exit 1 }; "
            "Write-Output 'PARSE_OK'"
        )
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
            env={**os.environ, "OCU_UNINSTALL": script},
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("PARSE_OK", res.stdout)
