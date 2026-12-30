using System;
using System.Collections.Generic;
using System.Reflection;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Threading;
using WinForms = System.Windows.Forms;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private const double UnifiedNavExpandedWidth = 172.0;
        private const double UnifiedNavCollapsedWidth = 56.0;

        private static readonly string[] UnifiedRouteKeys = new string[] {
            "Home", "Control", "GroupChat", "Instances", "Quota", "Sidekick", "Plugin", "Settings"
        };
        private static readonly string[] UnifiedRouteI18nKeys = new string[] {
            "nav.home", "nav.control", "nav.groupchat", "nav.instances",
            "nav.quota", "nav.sidekick", "nav.plugin", "nav.settings"
        };
        private static readonly string[] UnifiedRouteFallbacks = new string[] {
            "连接", "操控", "群聊", "实例", "额度", "伴行", "插件", "设置"
        };
        private static readonly string[] UnifiedRouteIconPaths = new string[] {
            "M 7,12 C 5.5,12 4,10.5 4,9 C 4,7.5 5.5,6 7,6 L 9,6 M 11,6 L 13,6 C 14.5,6 16,7.5 16,9 C 16,10.5 14.5,12 13,12 L 11,12 M 7,9 H 13",
            "M 3,4 H 17 V 14 H 3 Z M 6,8 L 8.5,10 L 6,12 M 10,12 H 14",
            "M 3,4 H 17 V 13 H 8 L 4,16 V 13 H 3 Z",
            "M 3,4 H 17 V 9 H 3 Z M 3,11 H 17 V 16 H 3 Z M 6,6.5 H 7 M 6,13.5 H 7",
            "M 3,5 H 17 V 15 H 3 Z M 3,8.5 H 17 M 6.5,12 H 10",
            "M 10,2 L 11.8,7.2 L 17,9 L 11.8,10.8 L 10,16 L 8.2,10.8 L 3,9 L 8.2,7.2 Z",
            "M 7,3 V 6 H 4 V 14 H 16 V 6 H 13 V 3 Z M 8,10 H 12",
            "M 10,6.5 A 3.5,3.5 0 1 0 10,13.5 A 3.5,3.5 0 1 0 10,6.5 M 10,2 V 4.5 M 10,15.5 V 18 M 2,10 H 4.5 M 15.5,10 H 18 M 4.3,4.3 L 6.1,6.1 M 13.9,13.9 L 15.7,15.7 M 15.7,4.3 L 13.9,6.1 M 6.1,13.9 L 4.3,15.7"
        };

        private bool unifiedShellInitialized;
        private bool unifiedNavCollapsed;
        private bool unifiedTrayEnriched;
        private string unifiedRoute = "Home";
        private string unifiedControlSubTab = "Auth";
        private string unifiedPluginSubTab = "Tabs";
        private string unifiedSettingsSubTab = "Overview";

        private Grid unifiedMainSplit;
        private ColumnDefinition unifiedNavCol;
        private Border unifiedNavRail;
        private Button unifiedNavCollapseBtn;
        private Path unifiedNavCollapseGlyph;
        private TextBlock unifiedNavCollapseLabel;
        private readonly Dictionary<string, Button> unifiedNavButtons = new Dictionary<string, Button>(StringComparer.Ordinal);
        private readonly Dictionary<string, TextBlock> unifiedNavLabels = new Dictionary<string, TextBlock>(StringComparer.Ordinal);
        private Border unifiedGroupChatUnreadBadge;
        private TextBlock unifiedGroupChatUnreadText;
        private int unifiedGroupChatUnreadCount;
        private DateTime lastBackgroundUnreadPollUtc = DateTime.MinValue;
        private bool backgroundUnreadPollBusy;

        private Border unifiedBottomBar;
        private Button unifiedBottomHintBtn;
        private TextBlock unifiedBottomHintText;
        private Border unifiedVersionPill;
        private TextBlock unifiedVersionText;
        private string unifiedBackendEmergencyKey;
        private string unifiedBackendEmergencyKeyConfigured;
        private string unifiedLastKnownActiveStopHotkeyLabel;

        private Border unifiedControlHeaderBar;
        private readonly Dictionary<string, Button> unifiedControlTabButtons = new Dictionary<string, Button>(StringComparer.Ordinal);
        private Button unifiedControlPauseBtn;
        private TextBlock unifiedControlPauseLabel;

        private Border unifiedPluginHeaderBar;
        private readonly Dictionary<string, Button> unifiedPluginTabButtons = new Dictionary<string, Button>(StringComparer.Ordinal);

        private Border unifiedSettingsHeaderBar;
        private readonly Dictionary<string, Button> unifiedSettingsTabButtons = new Dictionary<string, Button>(StringComparer.Ordinal);

        private DispatcherTimer unifiedSyncTimer;
        private ScrollViewer smoothScrollViewer;
        private double smoothScrollTarget;
        private bool smoothScrollActive;
        private EventHandler smoothScrollRenderHandler;

        private WinForms.ToolStripMenuItem trayStatusHeaderItem;
        private WinForms.ToolStripMenuItem trayGroupChatItem;
        private WinForms.ToolStripMenuItem trayQuotaItem;
        private WinForms.ToolStripMenuItem traySidekickItem;
        private WinForms.ToolStripMenuItem trayToggleControlItem;

        private static string UiStr(string key, string fallback)
        {
            try
            {
                string val = I18n.T(key);
                if (!string.IsNullOrEmpty(val) && !string.Equals(val, key, StringComparison.Ordinal))
                    return val;
            }
            catch { }
            return fallback;
        }

        private static string UiFmt(string key, string fallback, params object[] args)
        {
            string fmt = UiStr(key, fallback);
            if (args == null || args.Length == 0) return fmt;
            try { return string.Format(System.Globalization.CultureInfo.InvariantCulture, fmt, args); }
            catch (FormatException) { return fmt; }
        }

        private void RegisterUnifiedName(string name, DependencyObject el)
        {
            if (window == null || el == null || string.IsNullOrEmpty(name)) return;
            try
            {
                if (window.FindName(name) == null)
                    window.RegisterName(name, el);
            }
            catch { }
        }

        private void InitializeUnifiedShell()
        {
            if (unifiedShellInitialized || window == null || !settingsNavigationReady) return;
            var rootGrid = window.Content as Grid;
            var bodyScroll = Find<ScrollViewer>("BodyScroll");
            if (rootGrid == null || bodyScroll == null) return;

            unifiedShellInitialized = true;

            try
            {
                if (window.MinWidth < 760) window.MinWidth = 760;
                if (window.Width < 1160) window.Width = 1180;
            }
            catch { }

            RefineUnifiedHeader(rootGrid);
            HideLegacyShellChrome();
            unifiedNavCollapsed = LoadUnifiedNavRailCollapsedPref();
            BuildUnifiedNavSplit(rootGrid, bodyScroll);
            SetUnifiedNavRailCollapsed(unifiedNavCollapsed);
            BuildUnifiedBottomHintBar(rootGrid);
            BuildUnifiedSubTabHeaders();
            BuildConnectionHomeView();
            EnhanceGroupChatForUnifiedShell();
            MountUnifiedInstancesView();
            BuildUnifiedSettingsOverview();
            if (stopHotkeyCard != null) stopHotkeyCard.Visibility = Visibility.Collapsed;

            // Clean padding for Sidekick host without touching any Sidekick source file.
            var sidekickHost = Find<ContentControl>("SidekickPageHost");
            if (sidekickHost != null) sidekickHost.Margin = new Thickness(0, 4, 0, 8);

            window.PreviewKeyDown += OnUnifiedShellPreviewKeyDown;
            DesktopTheme.Changed += OnUnifiedShellThemeChanged;
            I18n.Changed += OnUnifiedShellLanguageChanged;

            unifiedSyncTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(1) };
            unifiedSyncTimer.Tick += delegate(object s, EventArgs e) { OnUnifiedShellTick(); };
            unifiedSyncTimer.Start();

            window.Closed += delegate
            {
                StopSmoothScroll();
                try { if (unifiedSyncTimer != null) unifiedSyncTimer.Stop(); } catch { }
                try { DesktopTheme.Changed -= OnUnifiedShellThemeChanged; } catch { }
                try { I18n.Changed -= OnUnifiedShellLanguageChanged; } catch { }
                try { window.PreviewKeyDown -= OnUnifiedShellPreviewKeyDown; } catch { }
            };

            // Schedule tray enrichment after DesktopView constructor calls InitializeTrayIcon().
            try
            {
                window.Dispatcher.BeginInvoke(DispatcherPriority.Loaded, new Action(EnrichUnifiedTrayMenu));
            }
            catch { }

            NavigateUnifiedRoute("Home", null);
            unifiedLastKnownActiveStopHotkeyLabel = ReadSavedStopHotkeyLabel();
            UpdateUnifiedBottomHintText();
        }

        private void RefineUnifiedHeader(Grid rootGrid)
        {
            var header = Find<Grid>("Header");
            if (header != null)
            {
                header.MaxWidth = double.PositiveInfinity;
                header.Margin = new Thickness(16, 6, 12, 6);
                header.Background = Brushes.Transparent;
            }

            var headerLine = new Border
            {
                BorderThickness = new Thickness(0, 0, 0, 1),
                VerticalAlignment = VerticalAlignment.Bottom,
                IsHitTestVisible = false
            };
            headerLine.SetResourceReference(Border.BorderBrushProperty, "Line");
            Grid.SetRow(headerLine, 0);
            rootGrid.Children.Add(headerLine);

            var brandTitle = Find<TextBlock>("BrandTitle");
            if (brandTitle != null)
            {
                brandTitle.Text = "open-computeruse";
                brandTitle.FontSize = 15;
                var brandPanel = brandTitle.Parent as StackPanel;
                if (brandPanel != null && unifiedVersionPill == null)
                {
                    brandPanel.Orientation = Orientation.Horizontal;
                    brandPanel.VerticalAlignment = VerticalAlignment.Center;
                    string ver = Assembly.GetExecutingAssembly().GetName().Version.ToString(3);
                    unifiedVersionText = new TextBlock
                    {
                        Text = "v" + ver,
                        FontSize = 11,
                        VerticalAlignment = VerticalAlignment.Center
                    };
                    unifiedVersionText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                    unifiedVersionPill = new Border
                    {
                        CornerRadius = new CornerRadius(6),
                        Padding = new Thickness(6, 1, 6, 1),
                        Margin = new Thickness(8, 1, 0, 0),
                        VerticalAlignment = VerticalAlignment.Center,
                        Child = unifiedVersionText
                    };
                    unifiedVersionPill.SetResourceReference(Border.BackgroundProperty, "Inset");
                    brandPanel.Children.Add(unifiedVersionPill);
                }
            }

            var subtitle = Find<TextBlock>("HeaderSubtitle");
            if (subtitle != null) subtitle.Visibility = Visibility.Collapsed;

            var modeChip = Find<Border>("HeaderModeChip");
            if (modeChip != null)
            {
                modeChip.CornerRadius = new CornerRadius(10);
                modeChip.Padding = new Thickness(9, 2, 10, 2);
                modeChip.Margin = new Thickness(10, 0, 0, 0);
            }
        }

        private void HideLegacyShellChrome()
        {
            CollapseNamed("SettingsMenu");
            CollapseNamed("LegacyHeaderUpdate");
            CollapseNamed("LegacyHeaderAuthorization");
            CollapseNamed("NavStrip");
            CollapseNamed("StatusBarStrip");
            CollapseNamed("PinnedControlStrip");
            CollapseNamed("SettingsPageHeading");
        }

        private void CollapseNamed(string name)
        {
            var el = Find<UIElement>(name);
            if (el != null) el.Visibility = Visibility.Collapsed;
        }

        private void BuildUnifiedNavSplit(Grid rootGrid, ScrollViewer bodyScroll)
        {
            unifiedMainSplit = new Grid();
            unifiedNavCol = new ColumnDefinition { Width = new GridLength(UnifiedNavExpandedWidth) };
            unifiedMainSplit.ColumnDefinitions.Add(unifiedNavCol);
            unifiedMainSplit.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            unifiedNavRail = new Border
            {
                BorderThickness = new Thickness(0, 0, 1, 0),
                Padding = new Thickness(8, 10, 8, 10)
            };
            unifiedNavRail.SetResourceReference(Border.BackgroundProperty, "NavRailBg");
            unifiedNavRail.SetResourceReference(Border.BorderBrushProperty, "Line");
            RegisterUnifiedName("UnifiedNavRail", unifiedNavRail);

            var railDock = new DockPanel { LastChildFill = true };

            // Top collapse/expand button — ALWAYS VISIBLE on every page!
            unifiedNavCollapseBtn = new Button
            {
                MinHeight = 32,
                Margin = new Thickness(0, 0, 0, 8),
                Padding = new Thickness(9, 5, 9, 5),
                HorizontalContentAlignment = HorizontalAlignment.Left,
                Visibility = Visibility.Visible,
                ToolTip = UiStr("nav.collapse", "收起侧边导航")
            };
            SetDynamicStyle(unifiedNavCollapseBtn, "DsGhostButton");
            AutomationProperties.SetName(unifiedNavCollapseBtn, UiStr("nav.collapse", "收起侧边导航"));

            var collapseRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            unifiedNavCollapseGlyph = new Path
            {
                Data = Geometry.Parse("M 13,4 L 7,10 L 13,16 M 4,4 V 16"),
                Width = 14,
                Height = 14,
                Stretch = Stretch.Uniform,
                StrokeThickness = 1.6,
                StrokeStartLineCap = PenLineCap.Round,
                StrokeEndLineCap = PenLineCap.Round,
                StrokeLineJoin = PenLineJoin.Round,
                VerticalAlignment = VerticalAlignment.Center
            };
            unifiedNavCollapseGlyph.SetResourceReference(Shape.StrokeProperty, "Muted");
            unifiedNavCollapseLabel = new TextBlock
            {
                Text = UiStr("nav.collapse_short", "收起"),
                FontSize = 12,
                Margin = new Thickness(9, 0, 0, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            unifiedNavCollapseLabel.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            collapseRow.Children.Add(unifiedNavCollapseGlyph);
            collapseRow.Children.Add(unifiedNavCollapseLabel);
            unifiedNavCollapseBtn.Content = collapseRow;
            unifiedNavCollapseBtn.Click += delegate { ToggleUnifiedNavRailCollapsed(); };
            RegisterUnifiedName("UnifiedNavCollapseButton", unifiedNavCollapseBtn);
            DockPanel.SetDock(unifiedNavCollapseBtn, Dock.Top);
            railDock.Children.Add(unifiedNavCollapseBtn);

            var navItemsStack = new StackPanel();
            for (int i = 0; i < UnifiedRouteKeys.Length; i++)
            {
                string routeKey = UnifiedRouteKeys[i];
                string label = UiStr(UnifiedRouteI18nKeys[i], UnifiedRouteFallbacks[i]);
                var btn = new Button
                {
                    Margin = new Thickness(0, 0, 0, 3),
                    MinHeight = 36,
                    Padding = new Thickness(11, 7, 11, 7),
                    HorizontalContentAlignment = HorizontalAlignment.Left,
                    ToolTip = label + " (Ctrl+" + (i + 1) + ")"
                };
                SetDynamicStyle(btn, i == 0 ? "DsNavRailItemActive" : "DsNavRailItem");
                AutomationProperties.SetName(btn, label);

                var row = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                var icon = new Path
                {
                    Data = Geometry.Parse(UnifiedRouteIconPaths[i]),
                    Width = 16,
                    Height = 16,
                    Stretch = Stretch.Uniform,
                    Fill = Brushes.Transparent,
                    StrokeThickness = 1.55,
                    StrokeStartLineCap = PenLineCap.Round,
                    StrokeEndLineCap = PenLineCap.Round,
                    StrokeLineJoin = PenLineJoin.Round,
                    VerticalAlignment = VerticalAlignment.Center
                };
                icon.SetBinding(Shape.StrokeProperty, new System.Windows.Data.Binding("Foreground") { RelativeSource = new System.Windows.Data.RelativeSource(System.Windows.Data.RelativeSourceMode.FindAncestor, typeof(Button), 1) });
                var tb = new TextBlock
                {
                    Text = label,
                    FontSize = 13,
                    Margin = new Thickness(10, 0, 0, 0),
                    VerticalAlignment = VerticalAlignment.Center
                };
                row.Children.Add(icon);
                row.Children.Add(tb);
                if (string.Equals(routeKey, "GroupChat", StringComparison.Ordinal))
                {
                    btn.HorizontalContentAlignment = HorizontalAlignment.Stretch;
                    var dock = new DockPanel { LastChildFill = true };
                    unifiedGroupChatUnreadText = new TextBlock
                    {
                        Text = "",
                        FontSize = 10.5,
                        FontWeight = FontWeights.Bold,
                        Foreground = Brushes.White,
                        HorizontalAlignment = HorizontalAlignment.Center,
                        VerticalAlignment = VerticalAlignment.Center
                    };
                    unifiedGroupChatUnreadBadge = new Border
                    {
                        Background = UiTokens.Raw("#EF4444"),
                        CornerRadius = new CornerRadius(9),
                        MinWidth = 18,
                        Height = 18,
                        Padding = new Thickness(5, 0, 5, 0),
                        HorizontalAlignment = HorizontalAlignment.Right,
                        VerticalAlignment = VerticalAlignment.Center,
                        Visibility = Visibility.Collapsed,
                        Tag = "nav_unread_badge:GroupChat",
                        Child = unifiedGroupChatUnreadText
                    };
                    RegisterUnifiedName("UnifiedNavGroupChatUnreadBadge", unifiedGroupChatUnreadBadge);
                    RegisterUnifiedName("UnifiedNavGroupChatUnreadText", unifiedGroupChatUnreadText);
                    DockPanel.SetDock(unifiedGroupChatUnreadBadge, Dock.Right);
                    dock.Children.Add(unifiedGroupChatUnreadBadge);
                    dock.Children.Add(row);
                    btn.Content = dock;
                }
                else
                {
                    btn.Content = row;
                }

                string capRoute = routeKey;
                btn.Click += delegate { NavigateUnifiedRoute(capRoute, null); };

                unifiedNavButtons[routeKey] = btn;
                unifiedNavLabels[routeKey] = tb;
                RegisterUnifiedName("UnifiedNavBtn_" + routeKey, btn);
                navItemsStack.Children.Add(btn);
            }
            railDock.Children.Add(navItemsStack);
            unifiedNavRail.Child = railDock;

            Grid.SetColumn(unifiedNavRail, 0);
            unifiedMainSplit.Children.Add(unifiedNavRail);

            // Reparent BodyScroll into Column 1 safely.
            rootGrid.Children.Remove(bodyScroll);
            Grid.SetRow(bodyScroll, 0);
            Grid.SetColumn(bodyScroll, 1);
            bodyScroll.Background = Brushes.Transparent;
            bodyScroll.PreviewMouseWheel += OnUnifiedBodyPreviewMouseWheel;
            bodyScroll.PreviewMouseDown += delegate { StopSmoothScroll(); };
            unifiedMainSplit.Children.Add(bodyScroll);

            var page = Find<Grid>("Page");
            if (page != null)
            {
                page.MaxWidth = 1240;
                page.Margin = new Thickness(20, 14, 20, 20);
            }

            Grid.SetRow(unifiedMainSplit, 3);
            rootGrid.Children.Add(unifiedMainSplit);
        }

        private void BuildUnifiedBottomHintBar(Grid rootGrid)
        {
            while (rootGrid.RowDefinitions.Count < 5)
                rootGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            unifiedBottomBar = new Border
            {
                BorderThickness = new Thickness(0, 1, 0, 0),
                Padding = new Thickness(12, 5, 12, 5)
            };
            unifiedBottomBar.SetResourceReference(Border.BackgroundProperty, "BottomBarBg");
            unifiedBottomBar.SetResourceReference(Border.BorderBrushProperty, "Line");
            RegisterUnifiedName("UnifiedBottomBar", unifiedBottomBar);

            unifiedBottomHintBtn = new Button
            {
                MinHeight = 24,
                Padding = new Thickness(10, 2, 10, 2),
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center,
                ToolTip = UiStr("nav.bottom_hint_tip", "点击前往设置修改停止快捷键")
            };
            SetDynamicStyle(unifiedBottomHintBtn, "DsGhostButton");

            var row = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            var kbIcon = new Path
            {
                Data = Geometry.Parse("M 2,5 H 18 V 14 H 2 Z M 5,8 H 6.5 M 8.5,8 H 10 M 12,8 H 13.5 M 15,8 H 16 M 6,11.5 H 14"),
                Width = 14,
                Height = 12,
                Stretch = Stretch.Uniform,
                StrokeThickness = 1.25,
                StrokeStartLineCap = PenLineCap.Round,
                StrokeEndLineCap = PenLineCap.Round,
                Margin = new Thickness(0, 0, 7, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            kbIcon.SetResourceReference(Shape.StrokeProperty, "Muted");
            unifiedBottomHintText = new TextBlock
            {
                FontSize = 12,
                VerticalAlignment = VerticalAlignment.Center
            };
            unifiedBottomHintText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            RegisterUnifiedName("UnifiedBottomHintText", unifiedBottomHintText);

            row.Children.Add(kbIcon);
            row.Children.Add(unifiedBottomHintText);
            unifiedBottomHintBtn.Content = row;
            unifiedBottomHintBtn.Click += delegate
            {
                OpenStopHotkeyDialog();
                UpdateUnifiedBottomHintText();
                RefreshUnifiedSettingsOverview();
            };

            unifiedBottomBar.Child = unifiedBottomHintBtn;
            Grid.SetRow(unifiedBottomBar, 4);
            rootGrid.Children.Add(unifiedBottomBar);
        }

        private void BuildUnifiedSubTabHeaders()
        {
            var page = Find<Grid>("Page");
            if (page == null) return;

            var hostStack = new StackPanel { Margin = new Thickness(0, 0, 0, 12) };
            Grid.SetRow(hostStack, 0);

            // Control sub-tab bar: 授权与范围 / 互通矩阵 / 蜂群
            unifiedControlHeaderBar = BuildSubTabHeaderCard(
                UiStr("control.page_title", "操控与权限"),
                new string[] { "Auth", "Matrix", "Swarm" },
                new string[] {
                    UiStr("control.subtab_auth", "授权与范围"),
                    UiStr("control.subtab_matrix", "互通矩阵"),
                    UiStr("control.subtab_swarm", "蜂群")
                },
                unifiedControlTabButtons,
                delegate(string tab) { NavigateUnifiedRoute("Control", tab); },
                true);
            hostStack.Children.Add(unifiedControlHeaderBar);

            // Plugin sub-tab bar: 浏览器插件 / 隔离浏览器
            unifiedPluginHeaderBar = BuildSubTabHeaderCard(
                UiStr("plugin.page_title", "插件与浏览器"),
                new string[] { "Tabs", "Isolated" },
                new string[] {
                    UiStr("plugin.subtab_tabs", "浏览器插件"),
                    UiStr("plugin.subtab_isolated", "隔离浏览器")
                },
                unifiedPluginTabButtons,
                delegate(string tab) { NavigateUnifiedRoute("Plugin", tab); },
                false);
            hostStack.Children.Add(unifiedPluginHeaderBar);

            // Settings sub-tab bar: 总览 (2x2) / 高级 / 远程与隧道 / 环境与模型
            unifiedSettingsHeaderBar = BuildSubTabHeaderCard(
                UiStr("settings.page_title", "设置"),
                new string[] { "Overview", "Advanced", "Remote", "Connection", "About" },
                new string[] {
                    UiStr("settings_ui.tab_overview", "总览"),
                    UiStr("settings_ui.tab_advanced", "高级"),
                    UiStr("settings_ui.tab_remote", "远程与隧道"),
                    UiStr("settings_ui.tab_connection", "环境与模型"),
                    UiStr("settings_ui.tab_about", "关于")
                },
                unifiedSettingsTabButtons,
                delegate(string tab) { NavigateUnifiedRoute("Settings", tab); },
                false);
            hostStack.Children.Add(unifiedSettingsHeaderBar);

            page.Children.Add(hostStack);
        }

        private Border BuildSubTabHeaderCard(
            string title,
            string[] tabKeys,
            string[] tabLabels,
            Dictionary<string, Button> btnStore,
            Action<string> onSelect,
            bool includeControlPause)
        {
            var card = new Border
            {
                Padding = new Thickness(16, 12, 16, 12),
                CornerRadius = new CornerRadius(14),
                BorderThickness = new Thickness(1),
                Visibility = Visibility.Collapsed
            };
            card.SetResourceReference(Border.BackgroundProperty, "CardBg");
            card.SetResourceReference(Border.BorderBrushProperty, "CardBorder");

            var dock = new DockPanel { LastChildFill = true };
            var titleTb = new TextBlock
            {
                Text = title,
                FontSize = 16,
                FontWeight = FontWeights.SemiBold,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 16, 0)
            };
            titleTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            DockPanel.SetDock(titleTb, Dock.Left);
            dock.Children.Add(titleTb);

            if (includeControlPause)
            {
                unifiedControlPauseLabel = new TextBlock { Text = UiStr("control.pause", "暂停操控"), FontSize = 12 };
                unifiedControlPauseBtn = new Button
                {
                    Content = unifiedControlPauseLabel,
                    MinHeight = 30,
                    Padding = new Thickness(12, 4, 12, 4),
                    VerticalAlignment = VerticalAlignment.Center
                };
                SetDynamicStyle(unifiedControlPauseBtn, "DsSoftButton");
                unifiedControlPauseBtn.Click += delegate { ToggleControl(unifiedControlPauseBtn, new RoutedEventArgs()); };
                DockPanel.SetDock(unifiedControlPauseBtn, Dock.Right);
                dock.Children.Add(unifiedControlPauseBtn);
            }

            var tabWrap = new WrapPanel { VerticalAlignment = VerticalAlignment.Center };
            for (int i = 0; i < tabKeys.Length; i++)
            {
                string key = tabKeys[i];
                var btn = new Button
                {
                    Content = tabLabels[i],
                    MinHeight = 30,
                    Padding = new Thickness(13, 4, 13, 4),
                    Margin = new Thickness(0, 0, 6, 0),
                    FontSize = 12.5
                };
                SetDynamicStyle(btn, i == 0 ? "DsPrimaryButton" : "DsGhostButton");
                string capKey = key;
                btn.Click += delegate { onSelect(capKey); };
                btnStore[key] = btn;
                tabWrap.Children.Add(btn);
            }
            dock.Children.Add(tabWrap);
            card.Child = dock;
            return card;
        }

        private static string UnifiedNavRailPrefPath()
        {
            return System.IO.Path.Combine(AppPaths.GetUserDataDir(), "ui-nav-rail.txt");
        }

        private static bool LoadUnifiedNavRailCollapsedPref()
        {
            try
            {
                string p = UnifiedNavRailPrefPath();
                if (System.IO.File.Exists(p))
                    return string.Equals((System.IO.File.ReadAllText(p) ?? "").Trim(), "collapsed", StringComparison.OrdinalIgnoreCase);
            }
            catch { }
            return false;
        }

        private static void SaveUnifiedNavRailCollapsedPref(bool collapsed)
        {
            try
            {
                string p = UnifiedNavRailPrefPath();
                string dir = System.IO.Path.GetDirectoryName(p);
                if (!string.IsNullOrEmpty(dir)) System.IO.Directory.CreateDirectory(dir);
                System.IO.File.WriteAllText(p, collapsed ? "collapsed" : "expanded");
            }
            catch { }
        }

        private void ToggleUnifiedNavRailCollapsed()
        {
            SetUnifiedNavRailCollapsed(!unifiedNavCollapsed);
            SaveUnifiedNavRailCollapsedPref(unifiedNavCollapsed);
        }

        private void SetUnifiedNavRailCollapsed(bool collapsed)
        {
            unifiedNavCollapsed = collapsed;
            if (unifiedNavCol != null)
                unifiedNavCol.Width = new GridLength(collapsed ? UnifiedNavCollapsedWidth : UnifiedNavExpandedWidth);
            if (unifiedNavCollapseBtn != null)
            {
                unifiedNavCollapseBtn.Visibility = Visibility.Visible;
                unifiedNavCollapseBtn.HorizontalContentAlignment = collapsed ? HorizontalAlignment.Center : HorizontalAlignment.Left;
                unifiedNavCollapseBtn.Padding = collapsed ? new Thickness(0, 5, 0, 5) : new Thickness(9, 5, 9, 5);
                string tip = collapsed ? UiStr("nav.expand", "展开侧边导航") : UiStr("nav.collapse", "收起侧边导航");
                unifiedNavCollapseBtn.ToolTip = tip;
                AutomationProperties.SetName(unifiedNavCollapseBtn, tip);
            }
            if (unifiedNavCollapseGlyph != null)
            {
                unifiedNavCollapseGlyph.Data = Geometry.Parse(collapsed
                    ? "M 7,4 L 13,10 L 7,16 M 16,4 V 16"
                    : "M 13,4 L 7,10 L 13,16 M 4,4 V 16");
            }
            if (unifiedNavCollapseLabel != null)
                unifiedNavCollapseLabel.Visibility = collapsed ? Visibility.Collapsed : Visibility.Visible;

            foreach (var entry in unifiedNavLabels)
                entry.Value.Visibility = collapsed ? Visibility.Collapsed : Visibility.Visible;
            foreach (var entry in unifiedNavButtons)
            {
                bool isGroupChatBtn = string.Equals(entry.Key, "GroupChat", StringComparison.Ordinal);
                entry.Value.HorizontalContentAlignment = collapsed ? HorizontalAlignment.Center : (isGroupChatBtn ? HorizontalAlignment.Stretch : HorizontalAlignment.Left);
                entry.Value.Padding = collapsed ? new Thickness(0, 7, 0, 7) : new Thickness(11, 7, 11, 7);
            }
            if (unifiedGroupChatUnreadBadge != null)
            {
                unifiedGroupChatUnreadBadge.Padding = collapsed ? new Thickness(3, 0, 3, 0) : new Thickness(5, 0, 5, 0);
                unifiedGroupChatUnreadBadge.MinWidth = collapsed ? 16 : 18;
                unifiedGroupChatUnreadBadge.Height = collapsed ? 16 : 18;
                unifiedGroupChatUnreadBadge.Margin = collapsed ? new Thickness(2, 0, 0, 0) : new Thickness(4, 0, 0, 0);
                unifiedGroupChatUnreadBadge.Visibility = unifiedGroupChatUnreadCount > 0 ? Visibility.Visible : Visibility.Collapsed;
            }
        }

        internal void UpdateUnifiedGroupChatUnreadBadge(int totalUnread)
        {
            unifiedGroupChatUnreadCount = totalUnread < 0 ? 0 : totalUnread;
            if (unifiedGroupChatUnreadText != null)
                unifiedGroupChatUnreadText.Text = unifiedGroupChatUnreadCount > 99 ? "99+" : unifiedGroupChatUnreadCount.ToString(System.Globalization.CultureInfo.InvariantCulture);
            if (unifiedGroupChatUnreadBadge != null)
                unifiedGroupChatUnreadBadge.Visibility = unifiedGroupChatUnreadCount > 0 ? Visibility.Visible : Visibility.Collapsed;
        }

        private void PollGroupChatUnreadCountBackgroundAsync()
        {
            if (backgroundUnreadPollBusy || closing) return;
            if ((DateTime.UtcNow - lastBackgroundUnreadPollUtc).TotalSeconds < 3.0) return;
            lastBackgroundUnreadPollUtc = DateTime.UtcNow;
            backgroundUnreadPollBusy = true;
            System.Threading.Tasks.Task.Run(delegate
            {
                int total = 0;
                bool ok = false;
                try
                {
                    Dictionary<string, object> resp = null;
                    ok = PostGroupChatRoute("room/list", new Dictionary<string, object>(), out resp);
                    if (ok && resp != null)
                    {
                        var rooms = GroupChatJsonDictList(resp, "rooms");
                        for (int i = 0; i < rooms.Count; i++)
                        {
                            var r = rooms[i];
                            if (GroupChatJsonBool(r, "archived", false)) continue;
                            int u = (int)GroupChatJsonNum(r, "unread_for_user", 0);
                            if (u > 0) total += u;
                        }
                    }
                }
                catch { ok = false; }
                finally { backgroundUnreadPollBusy = false; }
                if (!ok || window == null) return;
                try
                {
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (!closing) UpdateUnifiedGroupChatUnreadBadge(total);
                    }));
                }
                catch { }
            });
        }

        private void NavigateUnifiedRoute(string routeKey, string subTab)
        {
            if (!unifiedShellInitialized) return;
            StopSmoothScroll();
            if (Array.IndexOf(UnifiedRouteKeys, routeKey) < 0) routeKey = "Home";
            unifiedRoute = routeKey;

            // Update left rail active indicators.
            foreach (var entry in unifiedNavButtons)
                SetDynamicStyle(entry.Value, entry.Key == routeKey ? "DsNavRailItemActive" : "DsNavRailItem");

            // Keep legacy bars collapsed permanently while in unified shell.
            HideLegacyShellChrome();

            // Hide all sub-tab header bars by default.
            if (unifiedControlHeaderBar != null) unifiedControlHeaderBar.Visibility = Visibility.Collapsed;
            if (unifiedPluginHeaderBar != null) unifiedPluginHeaderBar.Visibility = Visibility.Collapsed;
            if (unifiedSettingsHeaderBar != null) unifiedSettingsHeaderBar.Visibility = Visibility.Collapsed;
            if (unifiedSettingsOverviewGrid != null) unifiedSettingsOverviewGrid.Visibility = Visibility.Collapsed;

            // Always ensure legacy Console Hero/Body stay collapsed while unifiedConnectionHome handles Home.
            if (routeKey == "Home")
            {
                NavigateSettings("Home");
                HideLegacyShellChrome();
                CollapseNamed("Hero");
                CollapseNamed("Body");
                if (unifiedConnectionHome != null) unifiedConnectionHome.Visibility = Visibility.Visible;
                RefreshConnectionHomeUi();
                RefreshConnectionOAuthClientsAsync(false);
            }
            else if (routeKey == "Control")
            {
                if (!string.IsNullOrEmpty(subTab)) unifiedControlSubTab = subTab;
                if (unifiedControlSubTab != "Auth" && unifiedControlSubTab != "Matrix" && unifiedControlSubTab != "Swarm")
                    unifiedControlSubTab = "Auth";
                if (unifiedConnectionHome != null) unifiedConnectionHome.Visibility = Visibility.Collapsed;
                if (unifiedControlHeaderBar != null) unifiedControlHeaderBar.Visibility = Visibility.Visible;
                UpdateSubTabButtonStyles(unifiedControlTabButtons, unifiedControlSubTab);

                if (unifiedControlSubTab == "Auth")
                {
                    NavigateSettings("Authorization");
                    HideLegacyShellChrome();
                }
                else
                {
                    NavigateSettings("Collaboration");
                    HideLegacyShellChrome();
                    HideLegacyCollabHeaderCard(true);
                    if (roomLegacyBar != null) roomLegacyBar.Visibility = Visibility.Collapsed;
                    if (unifiedControlSubTab == "Swarm")
                    {
                        SelectCollabSubTab("Swarm");
                        OnCollabRouteEntered("Swarm");
                    }
                    else
                    {
                        SelectCollabSubTab("Matrix");
                        OnCollabRouteEntered("Matrix");
                    }
                    SyncGroupChatMountVisibility();
                }
                UpdateUnifiedControlPauseUi();
            }
            else if (routeKey == "GroupChat")
            {
                if (unifiedConnectionHome != null) unifiedConnectionHome.Visibility = Visibility.Collapsed;
                NavigateSettings("Collaboration");
                HideLegacyShellChrome();
                HideLegacyCollabHeaderCard(true);
                if (roomLegacyBar != null) roomLegacyBar.Visibility = Visibility.Collapsed;
                SelectCollabSubTab("Chat");
                SetGroupChatLeftListCollapsedForQuota(unifiedRoomListCollapsed);
                SetQuotaOverviewVisible(false);
                SyncGroupChatMountVisibility();
                SyncUnifiedGroupChatHeaderState();
            }
            else if (routeKey == "Instances")
            {
                if (unifiedConnectionHome != null) unifiedConnectionHome.Visibility = Visibility.Collapsed;
                NavigateSettings("LocalAgent");
                HideLegacyShellChrome();
                try { RefreshLocalAgents(false); } catch { }
                RenderUnifiedInstancesPage();
            }
            else if (routeKey == "Quota")
            {
                if (unifiedConnectionHome != null) unifiedConnectionHome.Visibility = Visibility.Collapsed;
                NavigateSettings("Collaboration");
                HideLegacyShellChrome();
                HideLegacyCollabHeaderCard(true);
                if (roomLegacyBar != null) roomLegacyBar.Visibility = Visibility.Collapsed;
                SelectCollabSubTab("Chat");
                SyncGroupChatMountVisibility();
                SetGroupChatLeftListCollapsedForQuota(true);
                SetQuotaOverviewVisible(true);
                try { RefreshQuotaOverview(true); } catch { }
            }
            else if (routeKey == "Sidekick")
            {
                if (unifiedConnectionHome != null) unifiedConnectionHome.Visibility = Visibility.Collapsed;
                NavigateSettings("Sidekick");
                HideLegacyShellChrome();
            }
            else if (routeKey == "Plugin")
            {
                if (!string.IsNullOrEmpty(subTab)) unifiedPluginSubTab = subTab;
                if (unifiedPluginSubTab != "Tabs" && unifiedPluginSubTab != "Isolated")
                    unifiedPluginSubTab = "Tabs";
                if (unifiedConnectionHome != null) unifiedConnectionHome.Visibility = Visibility.Collapsed;
                if (unifiedPluginHeaderBar != null) unifiedPluginHeaderBar.Visibility = Visibility.Visible;
                UpdateSubTabButtonStyles(unifiedPluginTabButtons, unifiedPluginSubTab);
                NavigateSettings(unifiedPluginSubTab == "Isolated" ? "Isolated" : "Plugin");
                HideLegacyShellChrome();
            }
            else if (routeKey == "Settings")
            {
                if (!string.IsNullOrEmpty(subTab)) unifiedSettingsSubTab = subTab;
                if (unifiedSettingsSubTab != "Overview" && unifiedSettingsSubTab != "Advanced" &&
                    unifiedSettingsSubTab != "Remote" && unifiedSettingsSubTab != "Connection" &&
                    unifiedSettingsSubTab != "About")
                    unifiedSettingsSubTab = "Overview";
                if (unifiedConnectionHome != null) unifiedConnectionHome.Visibility = Visibility.Collapsed;
                if (unifiedSettingsHeaderBar != null) unifiedSettingsHeaderBar.Visibility = Visibility.Visible;
                UpdateSubTabButtonStyles(unifiedSettingsTabButtons, unifiedSettingsSubTab);
                if (unifiedSettingsSubTab == "Overview")
                {
                    NavigateSettings("Advanced");
                    HideLegacyShellChrome();
                    CollapseNamed("SettingsAdvancedPage");
                    if (unifiedSettingsOverviewGrid != null) unifiedSettingsOverviewGrid.Visibility = Visibility.Visible;
                    RefreshUnifiedSettingsOverview();
                }
                else
                {
                    NavigateSettings(unifiedSettingsSubTab);
                    HideLegacyShellChrome();
                    if (stopHotkeyCard != null) stopHotkeyCard.Visibility = Visibility.Collapsed;
                }
            }

            // Guarantee collapse button stays visible across every single route.
            if (unifiedNavCollapseBtn != null) unifiedNavCollapseBtn.Visibility = Visibility.Visible;
            UpdateUnifiedBottomHintText();
        }

        private void HideLegacyCollabHeaderCard(bool hide)
        {
            var collabPage = Find<StackPanel>("SettingsCollaborationPage");
            if (collabPage != null && collabPage.Children.Count > 0)
            {
                var firstCard = collabPage.Children[0] as UIElement;
                if (firstCard != null) firstCard.Visibility = hide ? Visibility.Collapsed : Visibility.Visible;
            }
        }

        private void SetGroupChatLeftListCollapsedForQuota(bool hideList)
        {
            if (roomChatRoot == null || roomChatRoot.Children.Count == 0) return;
            var mainGrid = roomChatRoot.Children[0] as Grid;
            if (mainGrid == null || mainGrid.ColumnDefinitions.Count < 2) return;
            mainGrid.ColumnDefinitions[0].Width = hideList ? new GridLength(0) : GridLength.Auto;
            foreach (UIElement child in mainGrid.Children)
            {
                if (Grid.GetColumn(child) == 0)
                    child.Visibility = hideList ? Visibility.Collapsed : Visibility.Visible;
            }
        }

        private void UpdateSubTabButtonStyles(Dictionary<string, Button> store, string activeKey)
        {
            foreach (var entry in store)
                SetDynamicStyle(entry.Value, entry.Key == activeKey ? "DsPrimaryButton" : "DsGhostButton");
        }

        private void SetDynamicStyle(FrameworkElement el, string styleKey)
        {
            if (el == null || string.IsNullOrEmpty(styleKey)) return;
            var style = window != null ? window.TryFindResource(styleKey) as Style : null;
            if (style != null) el.Style = style;
        }

        private void OnUnifiedShellPreviewKeyDown(object sender, KeyEventArgs e)
        {
            if (!unifiedShellInitialized || e == null || e.Handled) return;
            if (e.KeyboardDevice.Modifiers != ModifierKeys.Control) return;
            if (IsNavigationShortcutBlockedByFocus(e.OriginalSource as DependencyObject) ||
                IsNavigationShortcutBlockedByFocus(Keyboard.FocusedElement as DependencyObject))
                return;
            Key key = e.Key == Key.System ? e.SystemKey : e.Key;
            if (key < Key.D1 || key > Key.D8) return;
            int idx = key - Key.D1;
            if (idx >= 0 && idx < UnifiedRouteKeys.Length)
            {
                NavigateUnifiedRoute(UnifiedRouteKeys[idx], null);
                e.Handled = true;
            }
        }

        private string ReadSavedStopHotkeyLabel()
        {
            try
            {
                uint m, v;
                string lbl;
                LoadStopHotkeyConfig(out m, out v, out lbl);
                if (!string.IsNullOrEmpty(lbl)) return lbl;
            }
            catch { }
            return "Esc";
        }

        private bool IsBackendRunningForStopHotkeyHint()
        {
            try
            {
                if (FullAccess) return fullAccess != null && fullAccess.IsRunning;
                return runtime != null && (runtime.Mode == LauncherMode.Online
                    || runtime.Mode == LauncherMode.Connecting
                    || runtime.Mode == LauncherMode.Reconnecting
                    || runtime.Mode == LauncherMode.Starting);
            }
            catch { return false; }
        }

        internal void ApplyBackendEmergencyKeyStatus(string activeKey, string configuredKey)
        {
            string normActive = string.IsNullOrEmpty(activeKey) ? null : activeKey.Trim();
            string normCfg = string.IsNullOrEmpty(configuredKey) ? null : configuredKey.Trim();
            if (string.IsNullOrEmpty(normActive)) normActive = null;
            if (string.IsNullOrEmpty(normCfg)) normCfg = null;
            unifiedBackendEmergencyKey = normActive;
            unifiedBackendEmergencyKeyConfigured = normCfg;
            if (!string.IsNullOrEmpty(normActive))
                unifiedLastKnownActiveStopHotkeyLabel = normActive;
            else if (!IsBackendRunningForStopHotkeyHint())
                unifiedLastKnownActiveStopHotkeyLabel = ReadSavedStopHotkeyLabel();
            UpdateUnifiedBottomHintText();
        }

        internal void NotifyStopHotkeyConfigSaved(string savedLabel)
        {
            string norm = string.IsNullOrEmpty(savedLabel) ? null : savedLabel.Trim();
            if (string.IsNullOrEmpty(norm)) norm = "Esc";
            if (!string.IsNullOrEmpty(unifiedBackendEmergencyKey))
            {
                unifiedBackendEmergencyKeyConfigured = string.Equals(norm, unifiedBackendEmergencyKey, StringComparison.OrdinalIgnoreCase)
                    ? null
                    : norm;
            }
            else if (!IsBackendRunningForStopHotkeyHint())
            {
                unifiedLastKnownActiveStopHotkeyLabel = norm;
            }
            UpdateUnifiedBottomHintText();
        }

        private void ResolveUnifiedStopHotkeyState(out string activeKey, out string pendingRestartKey)
        {
            if (!string.IsNullOrEmpty(unifiedBackendEmergencyKey))
            {
                activeKey = unifiedBackendEmergencyKey;
                pendingRestartKey = (!string.IsNullOrEmpty(unifiedBackendEmergencyKeyConfigured)
                    && !string.Equals(unifiedBackendEmergencyKeyConfigured, activeKey, StringComparison.OrdinalIgnoreCase))
                    ? unifiedBackendEmergencyKeyConfigured
                    : null;
                return;
            }
            string savedKey = ReadSavedStopHotkeyLabel();
            if (IsBackendRunningForStopHotkeyHint() && !string.IsNullOrEmpty(unifiedLastKnownActiveStopHotkeyLabel))
            {
                activeKey = unifiedLastKnownActiveStopHotkeyLabel;
                pendingRestartKey = (!string.IsNullOrEmpty(savedKey)
                    && !string.Equals(savedKey, activeKey, StringComparison.OrdinalIgnoreCase))
                    ? savedKey
                    : null;
                return;
            }
            activeKey = savedKey;
            pendingRestartKey = null;
        }

        private string ResolveUnifiedStopHotkeyLabel()
        {
            string activeKey;
            string pendingRestartKey;
            ResolveUnifiedStopHotkeyState(out activeKey, out pendingRestartKey);
            return activeKey;
        }

        private void UpdateUnifiedBottomHintText()
        {
            if (unifiedBottomHintText == null) return;
            string activeKey;
            string pendingRestartKey;
            ResolveUnifiedStopHotkeyState(out activeKey, out pendingRestartKey);
            if (!string.IsNullOrEmpty(pendingRestartKey))
            {
                unifiedBottomHintText.Text = UiFmt(
                    "shell.bottom_stop_hint_pending_fmt",
                    "操控进行时按 {0} 退出（新键 {1} 重启服务后生效）",
                    activeKey,
                    pendingRestartKey);
            }
            else
            {
                unifiedBottomHintText.Text = UiFmt(
                    "shell.bottom_stop_hint_fmt",
                    "操控进行时按 {0} 退出（可在设置改键）",
                    activeKey);
            }
        }

        private void UpdateUnifiedControlPauseUi()
        {
            if (unifiedControlPauseBtn == null || unifiedControlPauseLabel == null) return;
            var ctrlLabel = Find<TextBlock>("ControlLabel");
            if (ctrlLabel != null && !string.IsNullOrEmpty(ctrlLabel.Text))
                unifiedControlPauseLabel.Text = ctrlLabel.Text;
            unifiedControlPauseBtn.IsEnabled = !FullAccess && control != null && control.IsEnabled;
            unifiedControlPauseBtn.Visibility = FullAccess ? Visibility.Collapsed : Visibility.Visible;
        }

        private void OnUnifiedShellTick()
        {
            if (!unifiedShellInitialized || closing) return;
            UpdateUnifiedBottomHintText();
            UpdateUnifiedControlPauseUi();
            if (unifiedRoute == "Home") RefreshConnectionHomeUi();
            else if (unifiedRoute == "GroupChat") SyncUnifiedGroupChatHeaderState();
            else if (unifiedRoute == "Instances") RenderUnifiedInstancesPage(false);
            else if (unifiedRoute == "Settings" && unifiedSettingsSubTab == "Overview") RefreshUnifiedSettingsOverview();
            if (unifiedRoute != "GroupChat") PollGroupChatUnreadCountBackgroundAsync();
            RefreshUnifiedTrayStatus();
        }

        private void OnUnifiedShellThemeChanged()
        {
            if (!unifiedShellInitialized) return;
            try
            {
                ApplyUnifiedGroupChatTheme();
                if (unifiedRoute == "Home") RefreshConnectionHomeUi();
                else if (unifiedRoute == "Instances") RenderUnifiedInstancesPage(false);
                else if (unifiedRoute == "Settings") RefreshUnifiedSettingsOverview();
                RefreshUnifiedTrayStatus();
            }
            catch { }
        }

        private void OnUnifiedShellLanguageChanged(object sender, EventArgs e)
        {
            if (!unifiedShellInitialized || window == null || closing) return;
            try
            {
                window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
                {
                    if (closing) return;
                    for (int i = 0; i < UnifiedRouteKeys.Length; i++)
                    {
                        string rk = UnifiedRouteKeys[i];
                        string lbl = UiStr(UnifiedRouteI18nKeys[i], UnifiedRouteFallbacks[i]);
                        TextBlock tb;
                        if (unifiedNavLabels.TryGetValue(rk, out tb) && tb != null) tb.Text = lbl;
                        Button btn;
                        if (unifiedNavButtons.TryGetValue(rk, out btn) && btn != null)
                        {
                            btn.ToolTip = lbl + " (Ctrl+" + (i + 1) + ")";
                            AutomationProperties.SetName(btn, lbl);
                        }
                    }
                    if (unifiedNavCollapseLabel != null)
                        unifiedNavCollapseLabel.Text = UiStr("nav.collapse_short", "收起");
                    SetUnifiedNavRailCollapsed(unifiedNavCollapsed);
                    if (unifiedBottomHintBtn != null)
                        unifiedBottomHintBtn.ToolTip = UiStr("nav.bottom_hint_tip", "点击前往设置修改停止快捷键");
                    UpdateUnifiedBottomHintText();
                    if (unifiedControlTabButtons.ContainsKey("Auth")) unifiedControlTabButtons["Auth"].Content = UiStr("control.subtab_auth", "授权与范围");
                    if (unifiedControlTabButtons.ContainsKey("Matrix")) unifiedControlTabButtons["Matrix"].Content = UiStr("control.subtab_matrix", "互通矩阵");
                    if (unifiedControlTabButtons.ContainsKey("Swarm")) unifiedControlTabButtons["Swarm"].Content = UiStr("control.subtab_swarm", "蜂群");
                    if (unifiedPluginTabButtons.ContainsKey("Tabs")) unifiedPluginTabButtons["Tabs"].Content = UiStr("plugin.subtab_tabs", "浏览器插件");
                    if (unifiedPluginTabButtons.ContainsKey("Isolated")) unifiedPluginTabButtons["Isolated"].Content = UiStr("plugin.subtab_isolated", "隔离浏览器");
                    if (unifiedSettingsTabButtons.ContainsKey("Overview")) unifiedSettingsTabButtons["Overview"].Content = UiStr("settings_ui.tab_overview", "总览");
                    if (unifiedSettingsTabButtons.ContainsKey("Advanced")) unifiedSettingsTabButtons["Advanced"].Content = UiStr("settings_ui.tab_advanced", "高级");
                    if (unifiedSettingsTabButtons.ContainsKey("Remote")) unifiedSettingsTabButtons["Remote"].Content = UiStr("settings_ui.tab_remote", "远程与隧道");
                    if (unifiedSettingsTabButtons.ContainsKey("Connection")) unifiedSettingsTabButtons["Connection"].Content = UiStr("settings_ui.tab_connection", "环境与模型");
                    if (unifiedSettingsTabButtons.ContainsKey("About")) unifiedSettingsTabButtons["About"].Content = UiStr("settings_ui.tab_about", "关于");
                    if (trayGroupChatItem != null) trayGroupChatItem.Text = UiStr("tray.groupchat", "打开群聊");
                    if (trayQuotaItem != null) trayQuotaItem.Text = UiStr("tray.quota", "打开额度总览");
                    if (traySidekickItem != null) traySidekickItem.Text = UiStr("tray.sidekick", "打开伴行");
                    RefreshConnectionHomeUi();
                    RenderUnifiedInstancesPage();
                    RefreshUnifiedSettingsOverview();
                    RefreshUnifiedTrayStatus();
                }));
            }
            catch { }
        }

        private void StopSmoothScroll()
        {
            if (smoothScrollActive && smoothScrollRenderHandler != null)
            {
                try { CompositionTarget.Rendering -= smoothScrollRenderHandler; } catch { }
            }
            smoothScrollActive = false;
            smoothScrollViewer = null;
        }

        private void OnSmoothScrollRendering(object sender, EventArgs e)
        {
            if (closing || !smoothScrollActive || smoothScrollViewer == null)
            {
                StopSmoothScroll();
                return;
            }
            double cur = smoothScrollViewer.VerticalOffset;
            double target = Math.Max(0.0, Math.Min(smoothScrollViewer.ScrollableHeight, smoothScrollTarget));
            double diff = target - cur;
            if (Math.Abs(diff) < 0.75)
            {
                smoothScrollViewer.ScrollToVerticalOffset(target);
                StopSmoothScroll();
                return;
            }
            smoothScrollViewer.ScrollToVerticalOffset(cur + diff * 0.34);
        }

        private void OnUnifiedBodyPreviewMouseWheel(object sender, MouseWheelEventArgs e)
        {
            var bodyScroll = sender as ScrollViewer;
            if (bodyScroll == null || e == null || e.Delta == 0) return;

            var inner = FindEnclosingScrollViewer(e.OriginalSource as DependencyObject, bodyScroll);
            if (inner != null && inner != bodyScroll)
            {
                bool canInnerScroll = inner.ScrollableHeight > 0.5 &&
                    ((e.Delta > 0 && inner.VerticalOffset > 0.5) ||
                     (e.Delta < 0 && inner.VerticalOffset < inner.ScrollableHeight - 0.5));
                if (canInnerScroll)
                    return;
            }

            if (bodyScroll.ScrollableHeight > 0.5)
            {
                double baseOffset = (smoothScrollActive && smoothScrollViewer == bodyScroll)
                    ? smoothScrollTarget
                    : bodyScroll.VerticalOffset;
                double step = -e.Delta * 0.85;
                smoothScrollTarget = Math.Max(0.0, Math.Min(bodyScroll.ScrollableHeight, baseOffset + step));
                smoothScrollViewer = bodyScroll;
                if (!smoothScrollActive)
                {
                    if (smoothScrollRenderHandler == null)
                        smoothScrollRenderHandler = new EventHandler(OnSmoothScrollRendering);
                    smoothScrollActive = true;
                    CompositionTarget.Rendering += smoothScrollRenderHandler;
                }
                e.Handled = true;
            }
        }

        private static ScrollViewer FindEnclosingScrollViewer(DependencyObject start, ScrollViewer boundary)
        {
            DependencyObject cur = start;
            while (cur != null && cur != boundary)
            {
                var sv = cur as ScrollViewer;
                if (sv != null)
                {
                    // Skip TextBox/PasswordBox internal ScrollViewers that don't actually scroll vertically.
                    if (sv.ScrollableHeight > 0.5)
                        return sv;
                }
                DependencyObject parent = null;
                if (cur is Visual || cur is System.Windows.Media.Media3D.Visual3D)
                    parent = VisualTreeHelper.GetParent(cur);
                if (parent == null)
                    parent = LogicalTreeHelper.GetParent(cur);
                cur = parent;
            }
            return null;
        }

        private void EnrichUnifiedTrayMenu()
        {
            if (trayMenu == null || trayMenu.IsDisposed || unifiedTrayEnriched) return;
            unifiedTrayEnriched = true;

            trayStatusHeaderItem = new WinForms.ToolStripMenuItem { Enabled = false };
            trayStatusHeaderItem.Padding = new WinForms.Padding(10, 6, 10, 6);

            trayGroupChatItem = new WinForms.ToolStripMenuItem(UiStr("tray.groupchat", "打开群聊"));
            trayGroupChatItem.Padding = new WinForms.Padding(10, 7, 10, 7);
            trayGroupChatItem.Click += delegate
            {
                window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
                {
                    RestoreFromTray();
                    NavigateUnifiedRoute("GroupChat", null);
                }));
            };

            trayQuotaItem = new WinForms.ToolStripMenuItem(UiStr("tray.quota", "打开额度总览"));
            trayQuotaItem.Padding = new WinForms.Padding(10, 7, 10, 7);
            trayQuotaItem.Click += delegate
            {
                window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
                {
                    RestoreFromTray();
                    NavigateUnifiedRoute("Quota", null);
                }));
            };

            traySidekickItem = new WinForms.ToolStripMenuItem(UiStr("tray.sidekick", "打开伴行"));
            traySidekickItem.Padding = new WinForms.Padding(10, 7, 10, 7);
            traySidekickItem.Click += delegate
            {
                window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
                {
                    RestoreFromTray();
                    NavigateUnifiedRoute("Sidekick", null);
                }));
            };

            trayToggleControlItem = new WinForms.ToolStripMenuItem(UiStr("tray.toggle_control", "暂停操控"));
            trayToggleControlItem.Padding = new WinForms.Padding(10, 7, 10, 7);
            trayToggleControlItem.Click += delegate
            {
                window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
                {
                    ToggleControl(null, null);
                }));
            };

            trayMenu.Items.Clear();
            trayMenu.Items.Add(trayStatusHeaderItem);
            trayMenu.Items.Add(new WinForms.ToolStripSeparator());
            if (trayOpenItem != null) trayMenu.Items.Add(trayOpenItem);
            trayMenu.Items.Add(trayGroupChatItem);
            trayMenu.Items.Add(trayQuotaItem);
            trayMenu.Items.Add(traySidekickItem);
            trayMenu.Items.Add(trayToggleControlItem);
            trayMenu.Items.Add(new WinForms.ToolStripSeparator());
            if (trayExitItem != null) trayMenu.Items.Add(trayExitItem);

            RefreshUnifiedTrayStatus();
        }

        private void RefreshUnifiedTrayStatus()
        {
            if (trayMenu == null || trayMenu.IsDisposed || !unifiedTrayEnriched) return;
            var ink = TrayColorTable.Token("Ink");
            var muted = TrayColorTable.Token("Muted");

            if (trayStatusHeaderItem != null)
            {
                var stateTb = Find<TextBlock>("HeroState");
                string stateTxt = stateTb != null && !string.IsNullOrEmpty(stateTb.Text) ? stateTb.Text : UiStr("tray.not_running", "未运行");
                string modeTxt = FullAccess ? UiStr("mode.full", "完全访问") : UiStr("mode.safe", "安全日常");
                trayStatusHeaderItem.Text = "MCP " + stateTxt + " · " + modeTxt;
                trayStatusHeaderItem.ForeColor = muted;
            }
            if (trayToggleControlItem != null)
            {
                var ctrlLabel = Find<TextBlock>("ControlLabel");
                trayToggleControlItem.Text = ctrlLabel != null && !string.IsNullOrEmpty(ctrlLabel.Text)
                    ? ctrlLabel.Text
                    : UiStr("control.pause", "暂停操控");
                trayToggleControlItem.Enabled = !FullAccess && control != null && control.IsEnabled;
                trayToggleControlItem.ForeColor = ink;
            }
            if (trayGroupChatItem != null) trayGroupChatItem.ForeColor = ink;
            if (trayQuotaItem != null) trayQuotaItem.ForeColor = ink;
            if (traySidekickItem != null) traySidekickItem.ForeColor = ink;
            if (trayOpenItem != null) trayOpenItem.ForeColor = ink;
            if (trayExitItem != null) trayExitItem.ForeColor = ink;
            trayMenu.Invalidate();
        }
    }
}
