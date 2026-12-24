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
    PREVIOUS_EXE_NAME,
    MIGRATION_MARKER,
    NEW_APP_DIR_NAME,
    resolve_and_migrate_state_dir,
    resolve_and_migrate_full_access_dir,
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

    def test_partial_target_merges_per_file_without_overwrite(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            old = base / LEGACY_APP_DIR_NAME
            new = base / NEW_APP_DIR_NAME
            (old / "nested").mkdir(parents=True)
            (new / "nested").mkdir(parents=True)
            (old / "token.dpapi").write_bytes(b"legacy")
            (old / "nested" / "keep").write_bytes(b"old")
            (old / "nested" / "missing").write_bytes(b"missing")
            (new / "nested" / "keep").write_bytes(b"new")
            (new / "plugin-control.json").write_bytes(b"existing")
            result = resolve_and_migrate_state_dir(base, env_override="")
            self.assertTrue(result.migrated)
            self.assertEqual(result.file_count, 2)
            self.assertEqual((new / "nested" / "keep").read_bytes(), b"new")
            self.assertEqual((new / "nested" / "missing").read_bytes(), b"missing")
            self.assertEqual((new / "token.dpapi").read_bytes(), b"legacy")
            self.assertEqual((new / "plugin-control.json").read_bytes(), b"existing")
            self.assertEqual((result.backup_dir / "nested" / "keep").read_bytes(), b"old")

    def test_full_access_selective_migration(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            old = base / "GeminiComputerUse-FullAccess"
            new = base / "OpenComputerUse-FullAccess"
            (old / "tab-native").mkdir(parents=True)
            new.mkdir()
            (old / "tabs.toml").write_bytes(b"old")
            (old / "ego-backend.json").write_bytes(b"ego")
            (old / "tab-native" / "host.json").write_bytes(b"legacy host")
            (old / "tab-native" / "instance.json").write_bytes(b"stale instance")
            (old / "tab-native" / "TabFixtureHost.exe").write_bytes(b"stale program")
            (old / "tab-native" / "connected-chrome").write_bytes(b"stale marker")
            (old / "tab-native" / "settings.txt").write_bytes(b"host settings")
            (old / "runtime-token").write_bytes(b"excluded")
            (new / "tabs.toml").write_bytes(b"new")
            result = resolve_and_migrate_full_access_dir(base)
            self.assertTrue(result.migrated)
            self.assertEqual((new / "tabs.toml").read_bytes(), b"new")
            self.assertEqual((new / "ego-backend.json").read_bytes(), b"ego")
            self.assertEqual((new / "tab-native" / "settings.txt").read_bytes(), b"host settings")
            for transient in ("host.json", "instance.json", "TabFixtureHost.exe", "connected-chrome"):
                self.assertFalse((new / "tab-native" / transient).exists())
                self.assertTrue((old / "tab-native" / transient).exists())
            self.assertFalse((new / "runtime-token").exists())

    def test_dual_name_exe_resolution_and_updater_script(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(resolve_desktop_exe(root))
            old_exe = root / LEGACY_EXE_NAME
            old_exe.write_bytes(b"old")
            self.assertEqual(resolve_desktop_exe(root), old_exe.resolve())
            previous_exe = root / PREVIOUS_EXE_NAME
            previous_exe.write_bytes(b"previous")
            self.assertEqual(resolve_desktop_exe(root), previous_exe.resolve())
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
            self.assertIn(PREVIOUS_EXE_NAME, script)
            self.assertIn(LEGACY_EXE_NAME, script)


@unittest.skipUnless(sys.platform == "win32" and CSC_PATH.is_file(), "Requires Windows .NET Framework csc.exe")
class StateMigrationCSharpTests(unittest.TestCase):
    def test_native_host_legacy_claim_only_matching_known_manifest(self):
        # Parse and invoke only the pure owner-validation function; never execute registry code.
        harness = r"""
param([string]$Installer, [string]$LocalBase)
$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Installer, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) { throw ($errors | Out-String) }
$fn = $ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Test-LegacyHostRegistration'}, $true)
. ([scriptblock]::Create($fn.Extent.Text))
$old = Join-Path $LocalBase 'GeminiComputerUse-FullAccess\tab-native'
$new = Join-Path $LocalBase 'OpenComputerUse-FullAccess\tab-native'
New-Item -ItemType Directory -Path $old | Out-Null
$manifest = Join-Path $old 'host.json'
$exe = Join-Path $old 'TabFixtureHost.exe'
[IO.File]::WriteAllText($exe, 'synthetic')
$record = @{name='com.gemini_mcp.tab_fixture'; type='stdio'; path=$exe;
    allowed_origins=@('chrome-extension://mlpbfolfbhdcgikodafakfpgbcghgmgf/')}
[IO.File]::WriteAllText($manifest, ($record | ConvertTo-Json))
if (-not (Test-LegacyHostRegistration $manifest $new $LocalBase)) { throw 'matching legacy host refused' }
if (Test-LegacyHostRegistration $manifest $old $LocalBase) { throw 'wrong target accepted' }
if (Test-LegacyHostRegistration (Join-Path $LocalBase 'stranger.json') $new $LocalBase) { throw 'stranger accepted' }
$record.path = Join-Path $LocalBase 'untrusted.exe'
[IO.File]::WriteAllText($manifest, ($record | ConvertTo-Json))
if (Test-LegacyHostRegistration $manifest $new $LocalBase) { throw 'wrong executable accepted' }
$record.path = $exe; $record.allowed_origins = @('chrome-extension://unknown/')
[IO.File]::WriteAllText($manifest, ($record | ConvertTo-Json))
if (Test-LegacyHostRegistration $manifest $new $LocalBase) { throw 'wrong extension accepted' }
Write-Output 'LEGACY_HOST_OK'
"""
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            probe = base / "probe.ps1"
            probe.write_text(harness, encoding="utf-8")
            ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            result = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                     "-File", str(probe), str(REPO_ROOT / "native_host/Install-TabFixtureHost.ps1"),
                                     str(base)], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("LEGACY_HOST_OK", result.stdout)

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
            if (args.Length == 2 && args[1] == "race") {
                string raceWarn;
                AppPaths.ResolveAndMigrateStateDir(tmp, out raceWarn);
                Assert(raceWarn == null, "Race migration failed");
                return 0;
            }
            string documents = Path.Combine(tmp, "Documents");
            string stale = Path.Combine(documents, "ChatGPT", "open-computeruse");
            string own = Path.Combine(tmp, "new-install");
            foreach (string project in new [] { stale, own }) {
                Directory.CreateDirectory(Path.Combine(project, "src", "open_computeruse"));
                File.WriteAllText(Path.Combine(project, "start-public.py"), "");
                File.WriteAllText(Path.Combine(project, "src", "open_computeruse", "__main__.py"), "");
            }
            string runtime = Path.Combine(own, "desktop");
            Directory.CreateDirectory(runtime);
            Assert(AppPaths.FindProjectRoot(runtime, documents, "open-computeruse") == own, "Stale Documents root hijacked new installation");
            string noProject = Path.Combine(tmp, "a", "b", "c", "d", "e", "f");
            Directory.CreateDirectory(noProject);
            Assert(AppPaths.FindProjectRoot(noProject, documents, "open-computeruse") == stale, "Documents fallback missing");
            string baseDir = Path.Combine(tmp, "lad");
            string legacy = Path.Combine(baseDir, AppPaths.LegacyAppDirName);
            Directory.CreateDirectory(legacy);
            File.WriteAllText(Path.Combine(legacy, "update-state.json"), "{\"v\":1}");
            File.WriteAllBytes(Path.Combine(legacy, "token.dpapi"), new byte[] { 9, 8, 7 });

            string preexisting = Path.Combine(baseDir, AppPaths.NewAppDirName);
            Directory.CreateDirectory(preexisting);
            File.WriteAllText(Path.Combine(preexisting, "plugin-control.json"), "new");
            File.WriteAllText(Path.Combine(legacy, "plugin-control.json"), "old");
            string warn;
            string active1 = AppPaths.ResolveAndMigrateStateDir(baseDir, out warn);
            Assert(warn == null, "Unexpected warning: " + warn);
            Assert(File.ReadAllText(Path.Combine(active1, "plugin-control.json")) == "new", "Overwrote newer settings");
            Assert(active1 == Path.Combine(baseDir, AppPaths.NewAppDirName), "Expected new dir");
            Assert(File.Exists(Path.Combine(active1, "update-state.json")), "Missing migrated file");
            Assert(File.Exists(Path.Combine(active1, AppPaths.MigrationMarkerFile)), "Missing marker");
            Assert(Directory.GetDirectories(baseDir, "GeminiComputerUseMCP.migration-backup-*").Length == 1, "Expected 1 backup");

            string active2 = AppPaths.ResolveAndMigrateStateDir(baseDir, out warn);
            Assert(active2 == active1, "Repeat call mismatch");
            Assert(Directory.GetDirectories(baseDir, "GeminiComputerUseMCP.migration-backup-*").Length == 1, "Repeat call created extra backup!");

            string oldFull = Path.Combine(baseDir, "GeminiComputerUse-FullAccess");
            Directory.CreateDirectory(oldFull);
            File.WriteAllText(Path.Combine(oldFull, "ego-backend.json"), "ego");
            File.WriteAllText(Path.Combine(oldFull, "runtime-token"), "excluded");
            string native = Path.Combine(oldFull, "tab-native");
            Directory.CreateDirectory(native);
            File.WriteAllText(Path.Combine(native, "host.json"), "stale");
            File.WriteAllText(Path.Combine(native, "instance.json"), "stale");
            File.WriteAllText(Path.Combine(native, "settings.txt"), "retain");
            string newFull = AppPaths.ResolveAndMigrateFullAccessStateDir(baseDir, out warn);
            Assert(warn == null && File.Exists(Path.Combine(newFull, "ego-backend.json")), "Full access migration failed");
            Assert(!File.Exists(Path.Combine(newFull, "runtime-token")), "Migrated obsolete runtime token");
            Assert(!File.Exists(Path.Combine(newFull, "tab-native", "host.json")), "Migrated stale host manifest");
            Assert(!File.Exists(Path.Combine(newFull, "tab-native", "instance.json")), "Migrated stale instance");
            Assert(File.Exists(Path.Combine(newFull, "tab-native", "settings.txt")), "Lost native settings");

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
            race = t / "race"
            old = race / LEGACY_APP_DIR_NAME
            new = race / NEW_APP_DIR_NAME
            old.mkdir(parents=True)
            new.mkdir()
            for i in range(100):
                (old / f"old-{i}").write_bytes(b"old")
            (new / "old-0").write_bytes(b"new")
            child = subprocess.Popen([str(exe), str(race), "race"])
            try:
                result = resolve_and_migrate_state_dir(race, env_override="")
                self.assertFalse(result.failed)
                self.assertEqual(child.wait(timeout=30), 0)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=30)
            self.assertEqual(len(list(race.glob(LEGACY_APP_DIR_NAME + ".migration-backup-*"))), 1)
            self.assertEqual((new / "old-0").read_bytes(), b"new")
            self.assertEqual((new / "old-99").read_bytes(), b"old")



if __name__ == "__main__":
    unittest.main()
