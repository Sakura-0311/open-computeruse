"""Offline source contracts only; no process launch, network, or credential reads."""
from pathlib import Path
import json
import unittest

ROOT = Path(__file__).resolve().parents[1]

def source(name):
    return (ROOT / "desktop" / name).read_text(encoding="utf-8-sig")

class DefensiveReleaseGuards(unittest.TestCase):
    def test_existing_credentials_not_substituted_on_read_failure(self):
        text = source("FullAccessTokenClient.cs")
        for method in ("Rotate", "Revoke"):
            chunk = text.split("internal static FullAccessTokensSnapshot " + method + "(", 1)[1]
            chunk = chunk.split("WriteSecretsOffline(secrets);", 1)[0]
            with self.subTest(method=method):
                self.assertIn("IsMissing(SecretsPath()) && IsMissing(MetaPath())", chunk)
                self.assertIn("ReadSecretsOffline(strict: !fresh)", chunk)
                self.assertIn("ReadMetaOffline(strict: !fresh)", chunk)
        rotate = text.split("internal static FullAccessTokensSnapshot Rotate(", 1)[1]
        self.assertLess(rotate.index("Credential storage requires recovery"), rotate.index("NewToken("))

    def test_safe_session_rejects_restart_after_fault(self):
        text = source("RuntimeController.cs")
        self.assertIn("if (restartBlocked || run.EmergencyObserved ||", text)
        exit_path = text.split("private void AcceptExit(", 1)[1]
        self.assertIn("&& !run.EmergencyObserved", exit_path)
        self.assertLess(exit_path.index("if (!userStopClean && (exitCode == 25 || exitCode == 26 || run.EmergencyObserved || run.ForcedStop ||"),
                        exit_path.index("else if (TryScheduleWatchdogRestart(run))"))
        self.assertIn("phase == \"control-activity\" && reason == \"emergency\"", text)

    def test_full_controller_keeps_fault_and_receives_exit(self):
        text = source("FullAccessController.cs")
        self.assertIn("code == 25 || code == 26 || stopUnconfirmed || (stopRequested && code != 0)", text)
        self.assertIn("private volatile bool stopUnconfirmed;", text)
        stop = text.split("private void RequestStop(", 1)[1].split("private static void KillTree(", 1)[0]
        self.assertLess(stop.index("stopUnconfirmed = true;", stop.index("WaitForExit")), stop.index("KillTree(pid);"))
        self.assertIn("requested && !restartBlocked ? FullAccessMode.Idle", text)
        self.assertIn("return !restartBlocked && CanStartEnvironment;", text)
        self.assertIn("internal bool CanStartEnvironment", text)
        self.assertIn("code != 25 && code != 26", source("FullAccessShim.cs"))

    def test_localized_warning_exists_in_all_nine_languages(self):
        locales = sorted((ROOT / "desktop" / "locales").glob("*.json"))
        self.assertEqual(len(locales), 9)
        for file in locales:
            self.assertTrue(json.loads(file.read_text(encoding="utf-8"))["explain.emergency_restart_blocked"])

if __name__ == "__main__":
    unittest.main()
