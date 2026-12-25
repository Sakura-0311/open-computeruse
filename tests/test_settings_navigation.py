"""Ensure the legacy control instances remain in the correct settings routes."""
import json
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1] / "desktop"
NAME = "{http://schemas.microsoft.com/winfx/2006/xaml}Name"
ROUTES = ("Connection", "Sidekick", "Plugin", "Isolated", "Authorization", "Remote", "LocalAgent", "Collaboration", "Swarm", "Advanced", "About")
# Primary destinations are first-level tabs; the settings dropdown keeps only secondary ones.
MENU_ROUTES = ("Isolated", "Advanced", "About")
TABS = ("NavConsoleTab", "NavSidekickTab", "NavLocalAgentTab", "NavCollabTab", "NavPluginTab",
        "NavAuthorizationTab", "NavRemoteTab")

class SettingsNavigationTests(unittest.TestCase):
    def setUp(self):
        self.tree = ET.parse(ROOT / "View.xaml")
        self.named = {node.attrib[NAME]: node for node in self.tree.iter() if NAME in node.attrib}

    def names(self, key):
        return {node.attrib[NAME] for node in self.named[key].iter() if NAME in node.attrib}

    def test_menu_order_before_language_and_all_routes(self):
        parent = next(node for node in self.tree.iter() if self.named["LanguageSelector"] in list(node))
        self.assertLess(list(parent).index(self.named["SettingsMenu"]), list(parent).index(self.named["LanguageSelector"]))
        self.assertEqual([node.attrib[NAME] for node in self.named["SettingsMenuRoot"]], ["Menu" + r for r in MENU_ROUTES])
        self.assertEqual(len(self.named), sum(NAME in node.attrib for node in self.tree.iter()))
        for r in ROUTES:
            self.assertIn("Legacy" + r, self.named)
            self.assertIn("SidekickPageHost" if r == "Sidekick" else "Settings" + r + "Page", self.named)

    def test_primary_navigation_is_one_level(self):
        for tab in TABS:
            self.assertIn(tab, self.named)
            self.assertIn(tab + "Label", self.named)
        # Only the three secondary destinations stay in the dropdown.
        for r in ROUTES:
            if r in MENU_ROUTES:
                self.assertIn("Menu" + r, self.named)
            else:
                self.assertNotIn("Menu" + r, self.named)
        self.assertIn("NavScroll", self.named)
        self.assertEqual(self.named["NavScroll"].attrib["HorizontalScrollBarVisibility"], "Auto")
        nav = (ROOT / "SettingsNavigation.cs").read_text(encoding="utf-8")
        self.assertIn("private static readonly string[] TabRoutes", nav)
        self.assertIn("private bool TryNavigateTabShortcut(KeyEventArgs e)", nav)
        self.assertIn("window.TryFindResource(\"DsTabActive\")", nav)

    def test_original_controls_partition_and_main(self):
        groups = {
            "SettingsConnectionPage": {"InstallButton", "InstallLogButton", "Health", "LocalModelConnectionLauncher"},
            "SettingsPluginPage": {"TabCard", "TabEnabled", "TabFullEnabled", "TabConfirmation", "TabSites"},
            "SettingsIsolatedPage": {"EgoCard", "EgoBackend", "EgoExternalOption"},
            "SettingsAuthorizationPage": {"AuthorizationButton", "ScopeCard", "FullAccessTokensCard", "PersistFullTokensToggle", "LocalTokenRotateButton", "TunnelTokenRevokeButton"},
            "SettingsRemotePage": {"PublicEntryModeRow", "CustomDomainPanel", "RemoteAccessSwitchToggle", "RemoteAccessHoursCombo", "TailscaleExtensionCard", "TunnelAutoFallbackToggle", "TunnelLogButton"},
            "SettingsLocalAgentPage": {"LocalAgentCard", "LocalAgentRows", "TextBarButton"},
            "SettingsSwarmPage": {"CoordinationCard", "SwarmStateBadge", "SwarmStateDot", "SwarmAgentRows",
                                 "SwarmEmptyState", "SwarmEmptyTitle", "SwarmEmptyHint", "PauseResumeSwarmButton"},
            "SettingsAdvancedPage": {"ControlButton", "ControlStatus", "AdvancedCard", "AuthorizationProgressCard", "RequestCard"},
            "SettingsAboutPage": {"UpdateButton", "AboutVersionText"},
        }
        main = self.names("ConsolePage")
        for page, controls in groups.items():
            self.assertTrue(controls <= self.names(page), page)
            self.assertFalse(controls & main, page)
        self.assertTrue({"ActionButton", "ModeCard", "AddressRow", "CopyButton", "MainSidekickToggle"} <= main)
        self.assertIn("ElementName=FullAccessTokensCard", self.named["RemoteMasterCard"].attrib["Visibility"])
        self.assertEqual(self.named["FullAccessTokensCard"].attrib["Visibility"], "Collapsed")

    def test_mode_context_and_explicit_legacy_links(self):
        self.assertEqual(self.named["SettingsPageHeading"].attrib["Visibility"], "Collapsed")
        self.assertEqual(self.named["SettingsPageTitle"].attrib["TextWrapping"], "Wrap")
        self.assertEqual(self.named["SettingsModeText"].attrib["TextWrapping"], "Wrap")
        self.assertEqual(self.named["MainSidekickToggleLabel"].attrib["TextWrapping"], "Wrap")
        for name in ("LegacyHeaderAuthorization", "LegacyCompactAuthorization", "LegacyHeaderUpdate", "LegacyCompactUpdate", "LegacyInstallLink", "PinnedControlButton"):
            self.assertIn(name, self.named)
        code=(ROOT / "SettingsNavigation.cs").read_text(encoding="utf-8")
        self.assertIn('I18n.T(full ? "mode.full" : "mode.safe")', code)
        self.assertIn('Find<Grid>("SettingsPageHeading").Visibility = home ?', code)

    def test_scoped_grants_direct_entry_and_localized_explanations(self):
        self.assertTrue({"RememberedGrantsCard", "RememberedGrantsButton", "RememberedGrantsTitle",
                         "RememberedGrantsHint"} <= self.names("SettingsAuthorizationPage"))
        code=(ROOT / "SettingsNavigation.cs").read_text(encoding="utf-8")
        self.assertIn('Find<Button>("RememberedGrantsButton").Click', code)
        self.assertIn('new GrantsWindow(window, runtime.Root).ShowDialog()', code)
        window=(ROOT / "GrantsWindow.cs").read_text(encoding="utf-8")
        self.assertIn('T("source") + "  " + scope["source"]', window)
        self.assertIn('T("current_app") : boundary', window)
        self.assertIn('bool scopedEnabled = enabled.IsChecked == true;', window)
        self.assertIn('bool trustOnly = !scopedEnabled && confirmedTrustedSidekick == true;', window)
        self.assertIn('mode.Text = T(scopedEnabled ? "state_on" : trustOnly ? "state_sidekick_only" : "state_off");', window)
        self.assertIn('rows.Children.Add(Entry(item));', window)
        self.assertIn('notice.Text = !scopedEnabled ? T(trustOnly ? "inactive_trusted_sidekick" : "inactive") : rows.Children.Count == 0 ? T("empty") : "";', window)
        self.assertIn('notice.Visibility = String.IsNullOrEmpty(notice.Text) ? Visibility.Collapsed : Visibility.Visible;', window)
        keys={"grants."+k for k in ("card_title","card_hint","help","eligibility","source","current_app","inactive",
                                    "launch_optin","launch_optin_help","launch_exact","state_on","state_off",
                                    "state_sidekick_only","inactive_trusted_sidekick","empty")}
        transport=(ROOT/"ApprovalScopeSettings.cs").read_text(encoding="utf-8")
        self.assertIn('operation == "enable_remembered_launch"', transport)
        self.assertIn('launchConsent ? 35000 : tabs ? 25000 : 5000', transport)
        self.assertIn('rememberedLaunch.IsChecked = confirmedRememberedLaunch ?? false;', window)
        for locale in (ROOT/"locales").glob("*.json"):
            data=json.loads(locale.read_text(encoding="utf-8"))
            self.assertTrue(keys <= data.keys(), locale.name)
            self.assertTrue(all(data[k] and data[k] != k for k in keys), locale.name)
            self.assertNotEqual(data["grants.state_sidekick_only"], data["grants.state_off"], locale.name)
            self.assertNotEqual(data["grants.inactive_trusted_sidekick"], data["grants.inactive"], locale.name)
            self.assertIn("SHA-256", data["grants.help"], locale.name)
            self.assertIn("L3", data["grants.eligibility"], locale.name)

    def test_pause_is_pinned_and_uses_existing_control_not_navigation(self):
        self.assertTrue({"PinnedControlStrip","PinnedControlButton","PinnedControlLabel","PinnedControlStatus"}
                        <= self.names("StatusBarStrip"))
        self.assertNotIn("PinnedControlButton",self.names("BodyScroll"))
        self.assertNotIn("LegacyPauseLink",self.named)
        self.assertIn("ControlButton",self.names("SettingsAdvancedPage"))
        button=self.named["PinnedControlButton"]
        self.assertIn("ElementName=ControlButton",button.attrib["IsEnabled"])
        self.assertIn("ElementName=ControlLabel",self.named["PinnedControlLabel"].attrib["Text"])
        self.assertIn("ElementName=ControlStatus",self.named["PinnedControlStatus"].attrib["Text"])
        nav=(ROOT/"SettingsNavigation.cs").read_text(encoding="utf-8")
        app=(ROOT/"DesktopApp.cs").read_text(encoding="utf-8")
        self.assertIn('Find<Button>("PinnedControlButton").Click += ToggleControl;',nav)
        self.assertIn('control.Click += ToggleControl;',app)
        self.assertIn('if (closing || FullAccess) return;',app)
        self.assertIn('if (!runtime.ToggleControl())',app)
        self.assertIn('control.IsEnabled = false;',app.split("private void UpdateFullAccessView()",1)[1].split("private void",1)[0])
        for file in (ROOT/"locales").glob("*.json"):
            data=json.loads(file.read_text(encoding="utf-8"))
            self.assertTrue({"control."+k for k in ("pause","resume","unavailable","full_unavailable","full_running_unavailable")}<=data.keys(),file.name)

    def test_all_nine_locales(self):
        expected = {"navigation." + r for r in ROUTES + ("settings", "legacy", "legacy_install", "legacy_pause", "legacy_authorization", "legacy_update")}
        expected |= {"navigation.tab_console", "navigation.tab_sidekick", "navigation.tab_local_agent",
                     "navigation.tab_collab", "navigation.tab_plugin", "navigation.tab_authorization",
                     "navigation.tab_remote", "navigation.shortcut_hint", "navigation.tab_active"}
        expected |= {"swarm.empty_title", "swarm.empty_hint"}
        expected |= {"navigation.Collaboration", "collab.title", "collab.tab_matrix", "collab.tab_chat",
                     "collab.tab_timeline", "collab.tab_swarm", "collab.badge_user_source",
                     "collab.badge_other_agent", "collab.st_queued_limited"}
        locales=list((ROOT / "locales").glob("*.json"))
        self.assertEqual(len(locales), 9)
        for locale in locales:
            data=json.loads(locale.read_text(encoding="utf-8"))
            self.assertTrue(expected <= data.keys(), locale.name)
            self.assertTrue(all(data[k] and data[k] != k for k in expected),locale.name)
