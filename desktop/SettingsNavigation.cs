using System;
using System.Reflection;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private static readonly string[] SettingsRoutes = {"Connection", "Sidekick", "Plugin", "Isolated", "Authorization", "Remote", "LocalAgent", "Advanced", "About"};
        private string settingsRoute = "Home";
        private bool updatingMainSidekick;
        private bool settingsNavigationReady;
        partial void OpenLocalModelConnectionSettings();

        private void InitializeSettingsNavigation()
        {
            foreach (var route in SettingsRoutes)
            {
                var target = route;
                Find<MenuItem>("Menu" + route).Click += delegate { NavigateSettings(target); };
                Find<Button>("Legacy" + route).Click += delegate { NavigateSettings(target); };
            }
            Find<Button>("LegacyInstallLink").Click += delegate { NavigateSettings("Connection"); };
            Find<Button>("PinnedControlButton").Click += ToggleControl;
            Find<Button>("LegacyHeaderAuthorization").Click += delegate { NavigateSettings("Authorization"); };
            Find<Button>("LegacyCompactAuthorization").Click += delegate { NavigateSettings("Authorization"); };
            Find<Button>("LegacyHeaderUpdate").Click += delegate { NavigateSettings("About"); };
            Find<Button>("LegacyCompactUpdate").Click += delegate { NavigateSettings("About"); };
            Find<Button>("MainSidekickSettings").Click += delegate { NavigateSettings("Sidekick"); };
            Find<Button>("LocalModelConnectionLauncher").Click += delegate { OpenLocalModelConnectionSettings(); };
            Find<CheckBox>("MainSidekickToggle").Click += delegate { ChangeMainSidekick(); };
            Find<Button>("RememberedGrantsButton").Click += delegate {
                if (runtime.Root != null) new GrantsWindow(window, runtime.Root).ShowDialog();
            };
            settingsNavigationReady = true;
            TranslateSettingsNavigation();
            NavigateSettings("Home");
        }

        private void TranslateSettingsNavigation()
        {
            if (!settingsNavigationReady) return;
            Find<MenuItem>("SettingsMenuRoot").Header = I18n.T("navigation.settings") + " ▾";
            AutomationProperties.SetName(Find<MenuItem>("SettingsMenuRoot"), I18n.T("navigation.settings"));
            foreach (var route in SettingsRoutes)
            {
                var title = I18n.T("navigation." + route);
                Find<MenuItem>("Menu" + route).Header = title;
                Find<Button>("Legacy" + route).Content = title;
            }
            Find<Expander>("LegacySettingsLinks").Header = I18n.T("navigation.legacy");
            Find<Button>("LegacyInstallLink").Content = I18n.T("navigation.legacy_install");
            foreach (var key in new[] {"HeaderAuthorization", "CompactAuthorization", "HeaderUpdate", "CompactUpdate"})
            {
                var button = Find<Button>("Legacy" + key);
                var text = I18n.T(key.EndsWith("Authorization", StringComparison.Ordinal) ? "navigation.legacy_authorization" : "navigation.legacy_update");
                button.Content = text;
                button.ToolTip = text;
                AutomationProperties.SetName(button, text);
            }
            Find<Button>("MainSidekickSettings").Content = I18n.T("navigation.Sidekick");
            Find<TextBlock>("MainSidekickToggleLabel").Text = I18n.T("sidekick.master_switch");
            AutomationProperties.SetName(Find<CheckBox>("MainSidekickToggle"), I18n.T("sidekick.master_switch"));
            var label = I18n.T("model_connection.title");
            var model = Find<Button>("LocalModelConnectionLauncher");
            model.Content = label;
            Find<TextBlock>("LocalModelCardTitle").Text = label;
            Find<TextBlock>("LocalModelCardDescription").Text = I18n.T("model_connection.intro");
            Find<TextBlock>("AuthorizationCardTitle").Text = I18n.T("auth_dlg.title");
            Find<TextBlock>("AuthorizationCardDescription").Text = I18n.T("auth_dlg.safety_note");
            Find<TextBlock>("RememberedGrantsTitle").Text = I18n.T("grants.card_title");
            Find<TextBlock>("RememberedGrantsHint").Text = I18n.T("grants.card_hint");
            var grantsButton = Find<Button>("RememberedGrantsButton");
            grantsButton.Content = I18n.T("bar.remember");
            grantsButton.IsEnabled = runtime.Root != null;
            AutomationProperties.SetName(grantsButton, I18n.T("bar.remember"));
            model.Visibility = label == "model_connection.title" ? Visibility.Collapsed : Visibility.Visible;
            Find<TextBlock>("AboutVersionText").Text = "Open Computer Use v" + Assembly.GetExecutingAssembly().GetName().Version.ToString(3);
            Find<TextBlock>("SettingsPageTitle").Text = settingsRoute == "Home" ? "" : I18n.T("navigation." + settingsRoute);
            SyncSettingsModeBadge();
            SyncMainSidekickToggle();
        }

        // Single routing entry point: all original controls remain mounted in the Window namescope.
        // No controller or settings store gets recreated on navigation.
        private void NavigateSettings(string route)
        {
            if (route != "Home" && Array.IndexOf(SettingsRoutes, route) < 0) throw new ArgumentException("Unknown settings page", "route");
            settingsRoute = route;
            bool home = route == "Home";
            bool sidekick = route == "Sidekick";
            showingSidekickPage = sidekick;
            Find<Grid>("ConsolePage").Visibility = home ? Visibility.Visible : Visibility.Collapsed;
            Find<ContentControl>("SidekickPageHost").Visibility = sidekick ? Visibility.Visible : Visibility.Collapsed;
            Find<Grid>("SettingsPages").Visibility = !home && !sidekick ? Visibility.Visible : Visibility.Collapsed;
            foreach (var item in SettingsRoutes)
            {
                if (item != "Sidekick") Find<StackPanel>("Settings" + item + "Page").Visibility = item == route ? Visibility.Visible : Visibility.Collapsed;
                Find<MenuItem>("Menu" + item).IsChecked = item == route;
            }
            var consoleTab = Find<Button>("NavConsoleTab");
            var sidekickTab = Find<Button>("NavSidekickTab");
            consoleTab.Background = home ? Paint.Brush("#FCFCF7") : Brushes.Transparent;
            consoleTab.BorderBrush = home ? Paint.Brush("#C3CBB9") : Brushes.Transparent;
            sidekickTab.Background = sidekick ? Paint.Brush("#FCFCF7") : Brushes.Transparent;
            sidekickTab.BorderBrush = sidekick ? Paint.Brush("#C3CBB9") : Brushes.Transparent;
            Find<TextBlock>("SettingsPageTitle").Text = home ? "" : I18n.T("navigation." + route);
            Find<Grid>("SettingsPageHeading").Visibility = home ? Visibility.Collapsed : Visibility.Visible;
            SyncSettingsModeBadge();
            if (sidekick && sidekickPage != null) sidekickPage.UpdateSuiteSummary();
            Find<ScrollViewer>("BodyScroll").ScrollToTop();
        }

        private void SyncSettingsModeBadge()
        {
            if (!settingsNavigationReady) return;
            var full = FullAccess;
            var text = Find<TextBlock>("SettingsModeText");
            text.Text = I18n.T("mode.section_title") + ": " + I18n.T(full ? "mode.full" : "mode.safe");
            text.Foreground = Paint.Brush(full ? "#8A4A12" : "#28503F");
            var badge = Find<Border>("SettingsModeBadge");
            badge.Background = Paint.Brush(full ? "#F9E8D0" : "#E5F2EB");
            badge.BorderBrush = Paint.Brush(full ? "#DAA56A" : "#B8DBC8");
            AutomationProperties.SetName(badge, text.Text);
        }

        private void ArrangeLegacyHeaderLinks(double width)
        {
            // Original header locations are retained when they fit. In compact windows the same
            // explicit links wrap immediately below the header, rather than crowd the language menu.
            var wide = width >= 1000;
            Find<TextBlock>("BrandTitle").FontSize = width < 760 ? 12.5 : 15;
            Find<Button>("LegacyHeaderAuthorization").Visibility = wide ? Visibility.Visible : Visibility.Collapsed;
            Find<Button>("LegacyHeaderUpdate").Visibility = wide ? Visibility.Visible : Visibility.Collapsed;
            Find<Button>("LegacyCompactAuthorization").Visibility = wide ? Visibility.Collapsed : Visibility.Visible;
            Find<Button>("LegacyCompactUpdate").Visibility = wide ? Visibility.Collapsed : Visibility.Visible;
        }

        private void ArrangePolishedConnectionCard(bool compact)
        {
            var button = Find<Button>("LocalModelConnectionLauncher");
            Grid.SetColumn(button, compact ? 0 : 1);
            Grid.SetRow(button, compact ? 1 : 0);
            button.HorizontalAlignment = compact ? HorizontalAlignment.Left : HorizontalAlignment.Right;
            button.Margin = compact ? new Thickness(0, 16, 0, 0) : new Thickness(0);
            Find<StackPanel>("LocalModelCardCopy").Margin = compact ? new Thickness(0) : new Thickness(0, 0, 16, 0);
        }

        private void ArrangeSettingsStatusBar(bool compact)
        {
            var grid = Find<Grid>("StatusBarGrid");
            var oldLink = Find<Border>("BarSidekickPill");
            // At narrow widths the three connection lights take the full row. The main-page
            // Sidekick switch and legacy navigation button remain available.
            grid.ColumnDefinitions[3].Width = compact ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
            oldLink.Visibility = compact ? Visibility.Collapsed : Visibility.Visible;
            foreach (var name in new[] {"Local", "Tunnel", "Entry", "Sidekick"})
            {
                var layout = Find<Grid>("Bar" + name + "Layout");
                var value = Find<TextBlock>("Bar" + name + "Value");
                // Long localized labels and live status values each get their own line in compact
                // windows instead of being clipped by an unbounded horizontal StackPanel.
                layout.RowDefinitions[1].Height = compact ? GridLength.Auto : new GridLength(0);
                layout.ColumnDefinitions[2].Width = compact ? new GridLength(0) : GridLength.Auto;
                Grid.SetRow(value, compact ? 1 : 0);
                Grid.SetColumn(value, compact ? 1 : 2);
                value.Margin = compact ? new Thickness(0, 3, 0, 0) : new Thickness(0);
            }
        }

        private void SyncMainSidekickToggle()
        {
            if (!settingsNavigationReady) return;
            updatingMainSidekick = true;
            try { Find<CheckBox>("MainSidekickToggle").IsChecked = sidekickSettings != null && sidekickSettings.Enabled; }
            finally { updatingMainSidekick = false; }
        }

        private void ChangeMainSidekick()
        {
            if (updatingMainSidekick || sidekickSettings == null) return;
            bool enable = Find<CheckBox>("MainSidekickToggle").IsChecked == true;
            var feedback = Find<TextBlock>("MainSidekickFeedback");
            string blocked = enable ? SidekickEnableBlockReason() : null;
            if (blocked != null)
            {
                SyncMainSidekickToggle();
                feedback.Text = blocked;
                return;
            }
            var next = sidekickSettings.Clone();
            next.Enabled = enable;
            try { next.Save(); }
            catch (Exception error)
            {
                if (!ApprovalScopeSettingsStore.IsSettingsError(error)) throw;
                feedback.Text = I18n.T("sidekick.save_failed");
                SyncMainSidekickToggle();
                return;
            }
            feedback.Text = "";
            sidekickSettings = next;
            if (sidekickPage != null) sidekickPage.SyncExternalSettings(next, null, null, null);
            if (!next.Enabled) StopAllSidekickComponents();
            else if (textBar == null) OpenSidekickBar();
            UpdateSidekickStatusPill();
        }
    }
}
