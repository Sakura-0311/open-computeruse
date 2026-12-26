using System;
using System.Reflection;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private static readonly string[] SettingsRoutes = {"Connection", "Sidekick", "Plugin", "Isolated", "Authorization", "Remote", "LocalAgent", "Collaboration", "Swarm", "Advanced", "About"};
        // Primary destinations live on the nav strip; the dropdown keeps only secondary ones.
        private static readonly string[] MenuRoutes = {"Isolated", "Advanced", "About"};
        private static readonly string[] TabRoutes = {"Home", "Sidekick", "LocalAgent", "Collaboration", "Plugin", "Authorization", "Remote"};
        private static readonly string[] TabNames = {"NavConsoleTab", "NavSidekickTab", "NavLocalAgentTab", "NavCollabTab", "NavPluginTab", "NavAuthorizationTab", "NavRemoteTab"};
        private static readonly string[] TabLabelKeys = {"navigation.tab_console", "navigation.tab_sidekick", "navigation.tab_local_agent", "navigation.tab_collab", "navigation.tab_plugin", "navigation.tab_authorization", "navigation.tab_remote"};
        private string settingsRoute = "Home";
        private bool updatingMainSidekick;
        private bool settingsNavigationReady;
        partial void OpenLocalModelConnectionSettings();
        partial void InitializeCollaborationView();
        partial void TranslateCollaborationView();
        partial void OnCollabRouteEntered(string subTab);
        partial void OnAuthorizationRouteEntered();

        private void InitializeSettingsNavigation()
        {
            foreach (var route in SettingsRoutes)
            {
                var target = route;
                Find<Button>("Legacy" + route).Click += delegate { NavigateSettings(target); };
            }
            foreach (var route in MenuRoutes)
            {
                var target = route;
                Find<MenuItem>("Menu" + route).Click += delegate { NavigateSettings(target); };
            }
            for (var index = 0; index < TabNames.Length; index++)
            {
                var target = TabRoutes[index];
                var tab = Find<Button>(TabNames[index]);
                tab.Click += delegate { NavigateSettings(target); };
                AutomationProperties.SetName(tab, I18n.T(TabLabelKeys[index]));
                tab.ToolTip = I18n.T(TabLabelKeys[index]) + "  (Ctrl " + (index + 1) + ")";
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
            var theme = Find<ComboBox>("ThemeSelector");
            theme.SelectedValue = DesktopTheme.Preference;
            theme.SelectionChanged += delegate
            {
                string choice = theme.SelectedValue as string;
                if (choice == null || choice == DesktopTheme.Preference) return;
                var notice = Find<TextBlock>("ThemeNotice");
                if (!DesktopTheme.SavePreference(choice))
                {
                    theme.SelectedValue = DesktopTheme.Preference;
                    notice.Text = I18n.T("theme.save_failed");
                    notice.Visibility = Visibility.Visible;
                    return;
                }
                notice.Visibility = Visibility.Collapsed;
                DesktopTheme.Select(choice);
            };
            settingsNavigationReady = true;
            TranslateSettingsNavigation();
            NavigateSettings("Home");
        }

        // Ctrl 1-7 jump straight to the primary destinations.
        private static bool IsNavigationShortcutBlockedByFocus(DependencyObject node)
        {
            var current = node;
            while (current != null)
            {
                if (current is TextBoxBase || current is PasswordBox || current is ContextMenu)
                    return true;
                var combo = current as ComboBox;
                if (combo != null && (combo.IsDropDownOpen || combo.IsEditable))
                    return true;
                var menuItem = current as MenuItem;
                if (menuItem != null)
                    return true;
                var menu = current as MenuBase;
                if (menu != null)
                    return true;
                DependencyObject parent = null;
                if (current is Visual || current is System.Windows.Media.Media3D.Visual3D)
                    parent = VisualTreeHelper.GetParent(current);
                if (parent == null)
                    parent = LogicalTreeHelper.GetParent(current);
                var content = current as ContentElement;
                if (parent == null && content != null)
                    parent = ContentOperations.GetParent(content);
                var frameworkContent = current as FrameworkContentElement;
                if (parent == null && frameworkContent != null)
                    parent = frameworkContent.Parent;
                if (parent == current) break;
                current = parent;
            }
            return false;
        }

        private bool TryNavigateTabShortcut(KeyEventArgs e)
        {
            if (!settingsNavigationReady || e == null || e.Handled) return false;
            if (e.KeyboardDevice.Modifiers != ModifierKeys.Control) return false;
            if (IsNavigationShortcutBlockedByFocus(e.OriginalSource as DependencyObject) ||
                IsNavigationShortcutBlockedByFocus(Keyboard.FocusedElement as DependencyObject))
                return false;
            var key = e.Key == Key.System ? e.SystemKey : e.Key;
            if (key < Key.D1 || key > Key.D7) return false;
            var index = key - Key.D1;
            if (index < 0 || index >= TabRoutes.Length) return false;
            NavigateSettings(TabRoutes[index]);
            return true;
        }

        private void TranslateSettingsNavigation()
        {
            if (!settingsNavigationReady) return;
            Find<TextBlock>("ThemeHeading").Text = I18n.T("theme.title");
            Find<TextBlock>("ThemeNotice").Text = I18n.T("theme.save_failed");
            foreach (ComboBoxItem choice in Find<ComboBox>("ThemeSelector").Items)
                choice.Content = I18n.T("theme." + choice.Tag);
            Find<MenuItem>("SettingsMenuRoot").Header = I18n.T("navigation.settings") + " ▾";
            AutomationProperties.SetName(Find<MenuItem>("SettingsMenuRoot"), I18n.T("navigation.settings"));
            foreach (var route in SettingsRoutes)
            {
                var title = I18n.T("navigation." + route);
                Find<Button>("Legacy" + route).Content = title;
            }
            foreach (var route in MenuRoutes)
                Find<MenuItem>("Menu" + route).Header = I18n.T("navigation." + route);
            for (var index = 0; index < TabNames.Length; index++)
            {
                Find<TextBlock>(TabNames[index] + "Label").Text = I18n.T(TabLabelKeys[index]);
                var tab = Find<Button>(TabNames[index]);
                AutomationProperties.SetName(tab, I18n.T(TabLabelKeys[index]));
                tab.ToolTip = I18n.T(TabLabelKeys[index]) + "  (Ctrl " + (index + 1) + ")";
            }
            Find<TextBlock>("NavShortcutHint").Text = I18n.T("navigation.shortcut_hint");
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
            Find<TextBlock>("SwarmEmptyTitle").Text = I18n.T("swarm.empty_title");
            Find<TextBlock>("SwarmEmptyHint").Text = I18n.T("swarm.empty_hint");
            Find<TextBlock>("AboutVersionText").Text = "opencomputeruse v" + Assembly.GetExecutingAssembly().GetName().Version.ToString(3);
            Find<TextBlock>("SettingsPageTitle").Text = settingsRoute == "Home" ? "" : I18n.T("navigation." + settingsRoute);
            SyncSettingsModeBadge();
            SyncMainSidekickToggle();
        }

        // Single routing entry point: all original controls remain mounted in the Window namescope.
        // No controller or settings store gets recreated on navigation.
        private void NavigateSettings(string route)
        {
            if (route != "Home" && Array.IndexOf(SettingsRoutes, route) < 0) throw new ArgumentException("Unknown settings page", "route");
            if (route == "Swarm")
            {
                // Swarm has been demoted to a sub-feature of Collaboration Mode.
                NavigateSettings("Collaboration");
                OnCollabRouteEntered("Swarm");
                return;
            }
            settingsRoute = route;
            bool home = route == "Home";
            bool sidekick = route == "Sidekick";
            showingSidekickPage = sidekick;
            Find<Grid>("ConsolePage").Visibility = home ? Visibility.Visible : Visibility.Collapsed;
            Find<ContentControl>("SidekickPageHost").Visibility = sidekick ? Visibility.Visible : Visibility.Collapsed;
            Find<Grid>("SettingsPages").Visibility = !home && !sidekick ? Visibility.Visible : Visibility.Collapsed;
            foreach (var item in SettingsRoutes)
            {
                if (item != "Sidekick" && item != "Swarm")
                    Find<StackPanel>("Settings" + item + "Page").Visibility = item == route ? Visibility.Visible : Visibility.Collapsed;
            }
            foreach (var item in MenuRoutes)
                Find<MenuItem>("Menu" + item).IsChecked = item == route;
            var active = window.TryFindResource("DsTabActive") as Style;
            var idle = window.TryFindResource("DsTab") as Style;
            for (var index = 0; index < TabNames.Length; index++)
            {
                var tab = Find<Button>(TabNames[index]);
                var on = TabRoutes[index] == route;
                if (active != null && idle != null) tab.Style = on ? active : idle;
                AutomationProperties.SetHelpText(tab, on ? I18n.T("navigation.tab_active") : "");
            }
            Find<TextBlock>("SettingsPageTitle").Text = home ? "" : I18n.T("navigation." + route);
            // The home page owns the single primary action; other routes keep the pinned control.
            Find<Grid>("PinnedControlStrip").Visibility = home ? Visibility.Collapsed : Visibility.Visible;
            Find<Grid>("SettingsPageHeading").Visibility = home ? Visibility.Collapsed : Visibility.Visible;
            SyncSettingsModeBadge();
            if (sidekick && sidekickPage != null) sidekickPage.UpdateSuiteSummary();
            if (route == "Collaboration") OnCollabRouteEntered(null);
            if (route == "Authorization") OnAuthorizationRouteEntered();
            Find<ScrollViewer>("BodyScroll").ScrollToTop();
            FrameworkElement shownPage = home ? (FrameworkElement)Find<Grid>("ConsolePage") : sidekick ? (FrameworkElement)Find<ContentControl>("SidekickPageHost") : (FrameworkElement)Find<StackPanel>("Settings" + route + "Page");
            DesignSystem.PlayEntrance(shownPage);
        }

        private void SyncSettingsModeBadge()
        {
            if (!settingsNavigationReady) return;
            var full = FullAccess;
            var text = Find<TextBlock>("SettingsModeText");
            text.Text = I18n.T("mode.section_title") + ": " + I18n.T(full ? "mode.full" : "mode.safe");
            text.Foreground = SemanticFg(full ? SemanticTone.Warn : SemanticTone.Ok);
            Find<Ellipse>("SettingsModeDot").Fill = SemanticDotBrush(full ? SemanticTone.Warn : SemanticTone.Ok);
            var badge = Find<Border>("SettingsModeBadge");
            badge.CornerRadius = DesktopTheme.Radius("BadgeRadius");
            badge.Background = SemanticBg(full ? SemanticTone.Warn : SemanticTone.Ok);
            badge.BorderBrush = SemanticBorder(full ? SemanticTone.Warn : SemanticTone.Ok);
            badge.BorderThickness = new Thickness(1);
            badge.Padding = new Thickness(10, 4, 12, 4);
            AutomationProperties.SetName(badge, text.Text);
        }

        private void ArrangeLegacyHeaderLinks(double width)
        {
            // Original header locations are retained when they fit. In compact windows the same
            // explicit links move into the nav strip rather than crowd the language menu.
            var wide = width >= 760;
            Find<TextBlock>("BrandTitle").FontSize = wide ? 15 : 13;
            Find<Button>("LegacyHeaderAuthorization").Visibility = Visibility.Collapsed;
            Find<Button>("LegacyHeaderUpdate").Visibility = wide ? Visibility.Visible : Visibility.Collapsed;
            Find<Button>("LegacyCompactAuthorization").Visibility = Visibility.Collapsed;
            Find<Button>("LegacyCompactUpdate").Visibility = wide ? Visibility.Collapsed : Visibility.Visible;
            Find<TextBlock>("NavShortcutHint").Visibility = Visibility.Collapsed;
        }

        private void ArrangePolishedConnectionCard(bool compact)
        {
            var route = Find<StackPanel>("RoutePanel");
            var copy = Find<StackPanel>("HeroContent");
            Grid.SetColumn(route, compact ? 0 : 1);
            Grid.SetRow(route, compact ? 1 : 0);
            Grid.SetColumnSpan(route, compact ? 2 : 1);
            Grid.SetColumnSpan(copy, compact ? 2 : 1);
            route.Margin = compact ? new Thickness(0, 16, 0, 0) : new Thickness(24, 0, 0, 0);
            route.HorizontalAlignment = compact ? HorizontalAlignment.Center : HorizontalAlignment.Right;
            Find<Border>("HeroModeBadge").HorizontalAlignment = compact ? HorizontalAlignment.Center : HorizontalAlignment.Right;
            var modeCopy = Find<StackPanel>("ModeCopy");
            var modeSelector = Find<Border>("ModeSwitchHost");
            Grid.SetColumnSpan(modeCopy, compact ? 2 : 1);
            Grid.SetColumn(modeSelector, compact ? 0 : 1);
            Grid.SetRow(modeSelector, compact ? 1 : 0);
            Grid.SetColumnSpan(modeSelector, compact ? 2 : 1);
            modeSelector.Margin = compact ? new Thickness(0, 12, 0, 0) : new Thickness(0);
            modeSelector.MinWidth = compact ? 0 : 260;
            var addressBox = Find<Border>("AddressField");
            var addressActions = Find<StackPanel>("AddressActions");
            Grid.SetColumnSpan(addressBox, compact ? 2 : 1);
            Grid.SetColumn(addressActions, compact ? 0 : 1);
            Grid.SetRow(addressActions, compact ? 1 : 0);
            Grid.SetColumnSpan(addressActions, compact ? 2 : 1);
            addressBox.Margin = compact ? new Thickness(0, 0, 0, 10) : new Thickness(0, 0, 10, 0);
            var button = Find<Button>("LocalModelConnectionLauncher");
            Grid.SetColumn(button, compact ? 0 : 1);
            Grid.SetRow(button, compact ? 1 : 0);
            button.HorizontalAlignment = compact ? HorizontalAlignment.Left : HorizontalAlignment.Right;
            button.Margin = compact ? new Thickness(0, 16, 0, 0) : new Thickness(0);
            Find<StackPanel>("LocalModelCardCopy").Margin = compact ? new Thickness(0) : new Thickness(0, 0, 16, 0);
        }

        private void ArrangeSettingsStatusBar(bool compact)
        {
            foreach (var name in new[] {"Local", "Tunnel", "Entry", "Sidekick"})
            {
                var card = Find<Border>("Bar" + name + "Pill");
                card.Padding = compact ? new Thickness(8, 9, 8, 9) : new Thickness(16, 12, 16, 12);
                card.Margin = new Thickness(0, 0, name == "Sidekick" ? 0 : compact ? 6 : 12, 0);
                Find<TextBlock>("Bar" + name + "Value").FontSize = compact ? 13 : 15;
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
