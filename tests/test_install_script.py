"""Tests for install.ps1 failure logging and non-flash-crash pause guard."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]


class InstallScriptTests(unittest.TestCase):
    def test_pause_guard_present_in_script(self):
        script = (REPO_ROOT / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("[switch]$NoPause", script)
        self.assertIn("install.log", script)
        self.assertIn("Read-Host", script)

    @unittest.skipUnless(os.name == "nt", "Requires Windows PowerShell")
    def test_failure_writes_install_log_and_exits_nonzero(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copy2(REPO_ROOT / "install.ps1", root / "install.ps1")
            # Put a fake uv.cmd on PATH that fails deterministically so we never touch the network.
            fake_bin = root / "bin"
            fake_bin.mkdir()
            (fake_bin / "uv.cmd").write_text("@echo simulated uv failure 1>&2\r\n@exit /b 42\r\n", encoding="utf-8")
            env = os.environ.copy()
            env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(root / "install.ps1"), "-NoPause"],
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            log_path = root / ".state" / "install.log"
            self.assertTrue(log_path.is_file(), "install.log must be written on failure")
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
            self.assertIn("simulated uv failure", log_text)
            self.assertIn("[EXIT]", log_text)
