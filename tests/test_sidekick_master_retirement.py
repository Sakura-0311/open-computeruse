from pathlib import Path
import unittest

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"


def source(name):
    return (DESKTOP / name).read_text(encoding="utf-8")


def between(text, start, end):
    return text.split(start, 1)[1].split(end, 1)[0]


class SidekickMasterRetirementTests(unittest.TestCase):
    def test_home_off_during_stop_persists_before_retirement(self):
        handler = between(source("SettingsNavigation.cs"), "private void ChangeMainSidekick()", "            UpdateSidekickStatusPill();")
        self.assertNotIn("StopPending", handler)
        self.assertIn("string blocked = enable ? SidekickEnableBlockReason() : null;", handler)
        self.assertIn("SyncMainSidekickToggle();\n                feedback.Text = blocked;\n                return;", handler)
        self.assertLess(handler.index("next.Save()"), handler.index("sidekickSettings = next;"))
        self.assertLess(handler.index("sidekickSettings = next;"), handler.index("if (!next.Enabled) StopAllSidekickComponents();"))

    def test_settings_on_during_retirement_reverts_without_save(self):
        page = source("SidekickPage.cs")
        handler = between(page, "masterToggle.Click +=", "toggleRow.Child")
        self.assertIn("next.Enabled && SidekickEnableBlockReason != null ? SidekickEnableBlockReason() : null", handler)
        self.assertIn("masterToggle.IsChecked = sidekickSettings.Enabled;\n                    ShowFeedback(blocked, true);\n                    return;", handler)
        self.assertLess(handler.index("next.Save()"), handler.index("sidekickSettings = next;"))
        self.assertLess(handler.index("sidekickSettings = next;"), handler.index("NotifyAll();"))
        app = source("DesktopApp.cs")
        self.assertIn("sidekickPage.SidekickEnableBlockReason = SidekickEnableBlockReason;", app)
        changed = between(app, "sidekickPage.SettingsChanged +=", 'Find<ContentControl>("SidekickPageHost")')
        self.assertIn("if (!sidekickSettings.Enabled)\n                {\n                    StopAllSidekickComponents();", changed)

    def test_pending_and_unknown_stop_block_enable_but_keep_retry(self):
        app = source("DesktopApp.cs")
        guard = between(app, "private string SidekickEnableBlockReason()", "private Task<bool> sidekickRetirement;")
        self.assertIn('textBar.StopUnconfirmed) return I18n.T("capsule.stop_unconfirmed")', guard)
        self.assertIn('sidekickRetirement != null || (textBar != null && textBar.StopPending)', guard)
        self.assertIn("return null;", guard)
        opening = between(app, "private async void OpenSidekickBar()", "private string SidekickEnableBlockReason()")
        self.assertLess(opening.index("await StopSidekickAsync()"), opening.index("!sidekickSettings.Enabled"))
        bar_stop = between(source("TextBar.cs"), "internal async Task<bool> ForceStopAllAndClose()", "private void HideInlineApproval()")
        self.assertIn("if (unconfirmedStop != null)\n            {\n                await StopFromUi();", bar_stop)

    def test_master_off_disables_screen_preview_not_subtitle_edits(self):
        page = source("SidekickPage.cs")
        self.assertIn("subtitlePreviewBtn.IsEnabled = enabled;", page)
        preview_event = between(page, "private void TriggerSubtitlePreview()", "private void UpdateGuideColorSwatches()")
        self.assertIn("if (sidekickSettings.Enabled && SubtitlePreviewRequested != null)", preview_event)
        save = between(page, "private void SaveAndPreviewSubtitle()", "private void TriggerSubtitlePreview()")
        self.assertIn("next.Save()", save)
        self.assertNotIn("sidekickSettings.Enabled", save)
        preview = between(source("DesktopApp.cs"), "private void ShowSubtitlePreview(string sample)", "private void UpdateSidekickStatusPill()")
        guard = preview.index("if (sidekickSettings == null || !sidekickSettings.Enabled) return;")
        self.assertLess(guard, preview.index("PreviewSubtitle(sample)"))
        self.assertLess(guard, preview.index("new TextBar(true)"))

    def test_uncommitted_guide_policy_cannot_be_published_by_other_settings(self):
        page = source("SidekickPage.cs")
        for policy in ("true", "false"):
            self.assertIn(f"SaveAndNotifySidekick(next => next.GuideAutoExecuteLowRisk = {policy});", page)
        self.assertNotIn("sidekickSettings.GuideAutoExecuteLowRisk =", page)
        save = between(page, "private bool SaveAndNotifySidekick(", "private void NotifyAll()")
        self.assertLess(save.index("sidekickSettings.Clone()"), save.index("edit(next)"))
        self.assertLess(save.index("next.Save()"), save.index("sidekickSettings = next;"))
        self.assertLess(save.index("sidekickSettings = next;"), save.index("NotifyAll();"))
        rollback = between(save, "catch", "sidekickSettings = next;")
        self.assertIn("LoadSidekickToUi();", rollback)
        self.assertIn("return false;", rollback)
        self.assertNotIn("NotifyAll();", rollback)

    def test_failed_subtitle_save_does_not_change_active_settings_or_preview(self):
        page = source("SidekickPage.cs")
        save = between(page, "private void SaveAndPreviewSubtitle()", "private void TriggerSubtitlePreview()")
        self.assertLess(save.index("next.Save()"), save.index("subtitleSettings = next;"))
        self.assertLess(save.index("subtitleSettings = next;"), save.index("NotifyAll();"))
        self.assertLess(save.index("NotifyAll();"), save.index("TriggerSubtitlePreview();"))
        rollback = between(save, "catch", "subtitleSettings = next;")
        self.assertIn("LoadSubtitleToUi();", rollback)
        self.assertIn("return;", rollback)
        self.assertNotIn("NotifyAll", rollback)


if __name__ == "__main__":
    unittest.main()
