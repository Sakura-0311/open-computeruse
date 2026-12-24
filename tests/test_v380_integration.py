"""Integration contracts for the 3.8.0 console and capsule."""
from pathlib import Path
import json
import unittest

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "desktop"

class IntegratedSidekickContracts(unittest.TestCase):
    def test_model_menu_is_live(self):
        src = (D / "SettingsNavigation.cs").read_text(encoding="utf-8")
        implementation = (D / "DesktopLocalModel.cs").read_text(encoding="utf-8")
        self.assertIn('Find<Button>("LocalModelConnectionLauncher").Click', src)
        self.assertIn("new LocalModelConnectionWindow(window, AgentPlannerCapability.FromExistingDetection(detectedAgents), runtime.Root).ShowDialog()", implementation)

    def test_capture_and_route_lifecycle_both_guard_execution(self):
        src = (D / "TextBar.cs").read_text(encoding="utf-8")
        self.assertIn("PlannerSettings.Changed += OnPlannerConfigurationChanged", src)
        self.assertIn("PlannerSettings.Changed -= OnPlannerConfigurationChanged", src)
        self.assertIn("if (!Excluded()) throw new OperationCanceledException()", src)
        self.assertIn("CapsuleText.Safe(saved.DisplayModel,70)", src)
        self.assertIn('if (lastState != "unknown") lastState = "failed"', src)
        self.assertIn('!ReferenceEquals(qaOwner, cancel)', src)
        self.assertIn("captureWatch.Stop()", src)
        self.assertIn('decision != "once" && decision != "deny"', src)

    def test_master_off_does_not_open_or_dispatch_work(self):
        app = (D / "DesktopApp.cs").read_text(encoding="utf-8")
        page = (D / "SidekickPage.cs").read_text(encoding="utf-8")
        bar = (D / "TextBar.cs").read_text(encoding="utf-8")
        templates = (D / "SidekickTemplates.cs").read_text(encoding="utf-8")
        opening = app.split("private async void OpenSidekickBar()", 1)[1].split("private Task<bool> sidekickRetirement", 1)[0]
        self.assertLess(opening.index("await StopSidekickAsync()"), opening.index("!sidekickSettings.Enabled"))
        self.assertLess(opening.index("!sidekickSettings.Enabled"), opening.index("new TextBar"))
        for start, end in (("sidekickPage.RunTemplateRequested +=", "sidekickPage.SubtitlePreviewRequested +="),
                           ('Find<Button>("TextBarButton").Click +=', "UpdateSidekickStatusPill();")):
            action = app.split(start, 1)[1].split(end, 1)[0]
            self.assertIn("!sidekickSettings.Enabled", action)
            self.assertNotIn("sidekickSettings.Enabled = true", action)
        self.assertIn("openBarBtn.IsEnabled = enabled", page)
        self.assertIn("templatesView.SetRunEnabled(enabled)", page)
        self.assertIn("runEnabled && RunTemplateRequested != null", templates)
        self.assertIn("!previewOnly && !closing && sidekickSettings != null && sidekickSettings.Enabled", bar)
        for method in ("CheckInbox()", "AnswerMidTaskQuestion(string question)", "Begin(bool resuming)", "RunTemplate(TaskTemplate tpl)"):
            body = bar.split(method + "\n        {", 1)[1]
            self.assertIn("!MasterAllowsWork()", body.split("\n            }", 1)[0])
        toggle = page.split("masterToggle.Click +=", 1)[1].split("toggleRow.Child", 1)[0]
        self.assertLess(toggle.index("next.Save()"), toggle.index("sidekickSettings = next"))

    def test_locales_contain_complete_new_feature_key_sets(self):
        locales = [json.loads(p.read_text(encoding="utf-8")) for p in (D / "locales").glob("*.json")]
        self.assertEqual(len(locales), 9)
        keysets = [{k for k in x if k.startswith(("capsule.", "navigation.", "model_connection."))} for x in locales]
        self.assertTrue(keysets[0])
        for keys in keysets[1:]:
            self.assertEqual(keysets[0], keys)

