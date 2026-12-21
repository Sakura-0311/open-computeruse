"""Tests for dual-name exe lookup and one-shot idempotent state directory migration."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from open_computeruse.state_migration import (
    CANONICAL_EXE_NAME,
    LEGACY_APP_DIR_NAME,
    LEGACY_EXE_NAME,
    MIGRATION_MARKER,
    NEW_APP_DIR_NAME,
    resolve_and_migrate_state_dir,
    resolve_desktop_exe,
)
from open_computeruse.updater import _build_worker_script

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"


class StateMigrationPythonTests(unittest.TestCase):
    def test_old_imports_share_the_same_authorization_and_locks(self):
        probe = """
import gemini_computer_use as old
import open_computeruse as current
from gemini_computer_use import coordination, desktop_auth
assert old.VERSION == current.VERSION
assert coordination is current.coordination
assert desktop_auth is current.desktop_auth
assert coordination.__spec__.name == 'open_computeruse.coordination'
"""
        run = subprocess.run([sys.executable, "-Wd", "-c", probe], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("DeprecationWarning: gemini_computer_use", run.stderr)

    def test_fresh_install_uses_new_dir(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            res = resolve_and_migrate_state_dir(base_dir=base, env_override="")
            self.assertEqual(res.active_dir, (base / NEW_APP_DIR_NAME).resolve())
            self.assertFalse(res.migrated)
            self.assertFalse(res.failed)
            self.assertTrue(res.active_dir.is_dir())

    def test_legacy_migration_backup_and_idempotency(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy = base / LEGACY_APP_DIR_NAME
            (legacy / "nested").mkdir(parents=True)
            (legacy / "config.toml").write_text('disable_update_check = false\n', encoding="utf-8")
            (legacy / "token.dpapi").write_bytes(b"\x01\x02\x03\x04dpapi")
            (legacy / "oauth-clients.json").write_text('{"clients":[]}\n', encoding="utf-8")
            (legacy / "update-state.json").write_text('{"latest_version":"3.2.0"}\n', encoding="utf-8")
            (legacy / "nested" / "keep.txt").write_text("ok", encoding="utf-8")
            (legacy / "hub-boot.lock").write_text("lock", encoding="utf-8")

            first = resolve_and_migrate_state_dir(base_dir=base, env_override="")
            self.assertTrue(first.migrated)
            self.assertFalse(first.failed)
            self.assertEqual(first.active_dir, (base / NEW_APP_DIR_NAME).resolve())
            self.assertIsNotNone(first.backup_dir)
            self.assertTrue(first.backup_dir.is_dir())
            self.assertEqual((first.active_dir / "config.toml").read_text(encoding="utf-8"), 'disable_update_check = false\n')
            self.assertEqual((first.active_dir / "token.dpapi").read_bytes(), b"\x01\x02\x03\x04dpapi")
            self.assertEqual((first.active_dir / "oauth-clients.json").read_text(encoding="utf-8"), '{"clients":[]}\n')
            self.assertEqual((first.active_dir / "update-state.json").read_text(encoding="utf-8"), '{"latest_version":"3.2.0"}\n')
            self.assertEqual((first.active_dir / "nested" / "keep.txt").read_text(encoding="utf-8"), "ok")
            self.assertFalse((first.active_dir / "hub-boot.lock").exists())

            marker = json.loads((first.active_dir / MIGRATION_MARKER).read_text(encoding="utf-8"))
            self.assertEqual(marker["file_count"], 5)

            # Repeat call must be idempotent and create NO additional backups.
            backups_before = list(base.glob(f"{LEGACY_APP_DIR_NAME}.migration-backup-*"))
            second = resolve_and_migrate_state_dir(base_dir=base, env_override="")
            backups_after = list(base.glob(f"{LEGACY_APP_DIR_NAME}.migration-backup-*"))
            self.assertFalse(second.migrated)
            self.assertTrue(second.already_migrated)
            self.assertEqual(second.active_dir, first.active_dir)
            self.assertEqual(backups_before, backups_after)

    def test_migration_failure_rolls_back_to_legacy_dir(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy = base / LEGACY_APP_DIR_NAME
            legacy.mkdir()
            (legacy / "a.txt").write_text("alpha", encoding="utf-8")
            (legacy / "b.txt").write_text("bravo", encoding="utf-8")

            def fail_on_second(src: Path, dst: Path):
                if src.name == "b.txt":
                    raise OSError("disk full simulated")
                shutil.copy2(src, dst)

            res = resolve_and_migrate_state_dir(base_dir=base, env_override="", copy_fn=fail_on_second)
            self.assertTrue(res.failed)
            self.assertFalse(res.migrated)
            self.assertEqual(res.active_dir, legacy.resolve())
            self.assertIn("迁移失败", res.message)
            self.assertFalse((base / NEW_APP_DIR_NAME).exists())
            self.assertEqual(list(base.glob(f"{NEW_APP_DIR_NAME}.migrating-*")), [])
            self.assertEqual((legacy / "a.txt").read_text(encoding="utf-8"), "alpha")
            self.assertEqual((legacy / "b.txt").read_text(encoding="utf-8"), "bravo")

    def test_dual_name_exe_resolution_and_updater_script(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(resolve_desktop_exe(root))
            old_exe = root / LEGACY_EXE_NAME
            old_exe.write_bytes(b"old")
            self.assertEqual(resolve_desktop_exe(root), old_exe.resolve())
            new_exe = root / CANONICAL_EXE_NAME
            new_exe.write_bytes(b"new")
            self.assertEqual(resolve_desktop_exe(root), new_exe.resolve())

            script = _build_worker_script(
                target_pid=999,
                install_dir=root,
                payload_dir=root / "payload",
                staging_dir=root / "staging",
                backup_dir=root / "backup",
                log_path=root / "update.log",
                restart_exe=str(old_exe),
                restart_args=[],
            )
            self.assertIn(CANONICAL_EXE_NAME, script)
            self.assertIn(LEGACY_EXE_NAME, script)


@unittest.skipUnless(sys.platform == "win32" and CSC_PATH.is_file(), "Requires Windows .NET Framework csc.exe")
class StateMigrationCSharpTests(unittest.TestCase):
    def test_csharp_app_paths_migration_rollback_and_dual_exe(self):
        harness = r"""
using System;
using System.IO;
using OpenComputerUseDesktop;

class MigrationHarness {
    static void Assert(bool cond, string msg) { if (!cond) throw new Exception("ASSERT: " + msg); }
    static int Main(string[] args) {
        try {
            string tmp = args[0];
            string baseDir = Path.Combine(tmp, "lad");
            string legacy = Path.Combine(baseDir, AppPaths.LegacyAppDirName);
            Directory.CreateDirectory(legacy);
            File.WriteAllText(Path.Combine(legacy, "update-state.json"), "{\"v\":1}");
            File.WriteAllBytes(Path.Combine(legacy, "token.dpapi"), new byte[] { 9, 8, 7 });

            string warn;
            string active1 = AppPaths.ResolveAndMigrateStateDir(baseDir, out warn);
            Assert(warn == null, "Unexpected warning: " + warn);
            Assert(active1 == Path.Combine(baseDir, AppPaths.NewAppDirName), "Expected new dir");
            Assert(File.Exists(Path.Combine(active1, "update-state.json")), "Missing migrated file");
            Assert(File.Exists(Path.Combine(active1, AppPaths.MigrationMarkerFile)), "Missing marker");
            Assert(Directory.GetDirectories(baseDir, "GeminiComputerUseMCP.migration-backup-*").Length == 1, "Expected 1 backup");

            string active2 = AppPaths.ResolveAndMigrateStateDir(baseDir, out warn);
            Assert(active2 == active1, "Repeat call mismatch");
            Assert(Directory.GetDirectories(baseDir, "GeminiComputerUseMCP.migration-backup-*").Length == 1, "Repeat call created extra backup!");

            string installDir = Path.Combine(tmp, "install");
            Directory.CreateDirectory(installDir);
            Assert(AppPaths.ResolveDesktopExe(installDir) == null, "Expected null exe");
            string oldExe = Path.Combine(installDir, AppPaths.LegacyExeName);
            File.WriteAllText(oldExe, "old");
            Assert(string.Equals(AppPaths.ResolveDesktopExe(installDir), Path.GetFullPath(oldExe), StringComparison.OrdinalIgnoreCase), "Should resolve legacy exe");
            string newExe = Path.Combine(installDir, AppPaths.CanonicalExeName);
            File.WriteAllText(newExe, "new");
            Assert(string.Equals(AppPaths.ResolveDesktopExe(installDir), Path.GetFullPath(newExe), StringComparison.OrdinalIgnoreCase), "Should prefer canonical exe");

            Console.WriteLine("CS_MIGRATION_OK");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine(ex.Message);
            return 2;
        }
    }
}
"""
        with TemporaryDirectory() as tmp:
            t = Path(tmp)
            cs = t / "MigrationHarness.cs"
            exe = t / "MigrationHarness.exe"
            cs.write_text(harness, encoding="utf-8")
            fw = CSC_PATH.parent
            res = subprocess.run(
                [
                    str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5", "/codepage:65001",
                    f"/out:{exe}", f"/reference:{fw / 'System.Web.Extensions.dll'}",
                    str(REPO_ROOT / "desktop" / "AppPaths.cs"), str(cs),
                ],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
            run_res = subprocess.run([str(exe), str(t)], capture_output=True, text=True, timeout=30)
            self.assertEqual(run_res.returncode, 0, msg=run_res.stdout + run_res.stderr)
            self.assertIn("CS_MIGRATION_OK", run_res.stdout)


if __name__ == "__main__":
    unittest.main()
