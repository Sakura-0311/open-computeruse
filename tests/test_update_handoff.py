"""Offline tests of the Windows updater failure path, without starting app or worker."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"


class UpdateHandoffTests(unittest.TestCase):
    def test_prepares_worker_before_stopping_and_exits_only_after_launch(self):
        manager = (DESKTOP / "UpdateManager.cs").read_text(encoding="utf-8")
        launch = manager.split("string error = await UpdateHandoff.RunAsync(", 1)[1].split(
            "private UpdateStatusSnapshot ParseReleaseResponse", 1
        )[0]
        order = (
            "ValidateSnapshot(snapshot, TrustedRepo())",
            "VerifySha256(zipPath, expectedHash)",
            "ValidateArchive(zipPath)",
            "BuildWorkerScript(",
            "File.WriteAllText(workerPath",
            "Directory.CreateDirectory(userDataDir)",
            "delegate { return getBlockReason(true); },",
            "stopServicesAsync,",
            "Process.Start(worker)",
            "if (error != null)",
            "exitForRestart();",
        )
        positions = [launch.index(marker) for marker in order]
        self.assertEqual(positions, sorted(positions))

    def test_console_releases_ui_only_before_worker_handoff(self):
        app = (DESKTOP / "DesktopApp.cs").read_text(encoding="utf-8")
        wrapper = app.split("private async void HandleUpdateClick", 1)[1].split(
            "private async Task RunUpdateClickAsync", 1
        )[0]
        self.assertIn("catch (Exception ex)", wrapper)
        self.assertIn("finally", wrapper)
        self.assertIn("if (!handedToWorker)", wrapper)
        self.assertIn("updateInProgress = false;", wrapper)
        self.assertIn("RefreshUpdateButton();", wrapper)
        staging = app.split("private async Task RunUpdateClickAsync", 1)[1].split("private static void Notify", 1)[0]
        self.assertIn("snap,\n                StopSidekickAsync,\n                GetUpdateBlockReason,", staging)
        self.assertLess(staging.index("GetUpdateBlockReason(false)"), staging.index("StageAndLaunchUpdateAsync("))
        self.assertNotIn("fullAccess.StopAsync()", staging)
        gate = app.split("private string GetUpdateBlockReason", 1)[1].split("private async Task RunUpdateClickAsync", 1)[0]
        self.assertIn("runtime.CanToggleControl && runtime.Activity == ControlActivity.Idle", gate)
        self.assertIn("fullAccess.HasStoppedForUpdate(ownedIdleSafeBackend)", gate)
        full = (DESKTOP / "FullAccessController.cs").read_text(encoding="utf-8")
        full_gate = full.split("internal bool HasStoppedForUpdate", 1)[1].split("internal bool IsPortListening", 1)[0]
        self.assertIn("IsRunning || current != null || exitCleanupPending", full_gate)
        self.assertIn("GetActiveTcpListeners()", full_gate)
        self.assertLess(staging.index("workerStarted();"), staging.index("window.Close();"))

    def test_release_mismatch_precedes_retirement_staging_and_download(self):
        manager = (DESKTOP / "UpdateManager.cs").read_text(encoding="utf-8")
        stage = manager.split("internal async Task<string> StageAndLaunchUpdateAsync", 1)[1]
        markers = (
            "await CheckManuallyAsync()",
            "!SameReleaseAssets(confirmed, snapshot)",
            'return I18n.T("update.release_changed");',
            "getBlockReason(false)",
            "await retireSidekickAsync()",
            "getBlockReason(true)",
            "Directory.CreateDirectory(stagingDir)",
            "DownloadString(snapshot.Sha256Url",
            "DownloadFile(snapshot.ZipUrl",
        )
        locations = [stage.index(marker) for marker in markers]
        self.assertEqual(locations, sorted(locations))

    def test_manual_path_has_distinct_disabled_failure_and_current_states(self):
        manager = (DESKTOP / "UpdateManager.cs").read_text(encoding="utf-8")
        manual = manager.split("internal Task<UpdateStatusSnapshot> CheckManuallyAsync()", 1)[1].split(
            "internal bool HasVerifiedUpdateAssets", 1
        )[0]
        self.assertIn("IsCheckDisabled() ? null : CheckWithETag()", manual)
        self.assertNotIn("catch", manual)
        app = (DESKTOP / "DesktopApp.cs").read_text(encoding="utf-8").split(
            "private async Task RunUpdateClickAsync", 1
        )[1].split("string blockReason", 1)[0]
        self.assertNotIn("CheckSilentAsync", app)
        failure = app.index('I18n.T("update.check_failed")')
        disabled = app.index('I18n.T("update.check_disabled")')
        current = app.index('I18n.F("update.already_latest"')
        self.assertLess(failure, disabled)
        self.assertLess(disabled, current)
        self.assertIn("return;", app[failure:disabled])
        self.assertIn("return;", app[disabled:current])

    def test_failure_copy_available_in_nine_languages(self):
        locale_files = list((DESKTOP / "locales").glob("*.json"))
        self.assertEqual(9, len(locale_files))
        for file in locale_files:
            locale = json.loads(file.read_text(encoding="utf-8-sig"))
            for key, markers in (("update.launch_failed", 0), ("update.launch_failed_detail", 1),
                                 ("update.worker_waiting_exit", 1), ("update.check_failed", 0),
                                 ("update.check_disabled", 0), ("update.release_changed", 0),
                                 ("update.assets_unavailable", 0), ("update.full_access_stop_required", 0)):
                with self.subTest(file=file.name, key=key):
                    self.assertEqual(markers, locale[key].count("{0}"))
                    self.assertTrue(locale[key].strip())

    def test_handoff_failure_matrix(self):
        csc = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if os.name != "nt" or not csc.is_file():
            self.skipTest("Windows C# compiler unavailable")
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / "handoff-fixture.exe"
            result = subprocess.run([
                str(csc), "/nologo", "/target:exe", "/langversion:5", f"/out:{exe}",
                str(DESKTOP / "UpdateHandoff.cs"), str(ROOT / "tests/fixtures/update_handoff_fixture.cs"),
            ], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS 12", result.stdout)


if __name__ == "__main__":
    unittest.main()
