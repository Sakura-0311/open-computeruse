using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private Grid unifiedConnectionHome;
        private bool connPublicUrlMasked = true;
        private bool connOAuthCodeMasked = true;
        private bool connOAuthUrlMasked = true;
        private bool connRestartInProgress;
        private bool connOAuthClientsFetchBusy;
        private DateTime connOAuthClientsLastFetchUtc = DateTime.MinValue;
        private List<Dictionary<string, object>> connCachedOAuthClients = new List<Dictionary<string, object>>();
        private string connCachedExtensionVersion;

        // Hero card controls
        private Ellipse connHeroDot;
        private TextBlock connHeroStateText;
        private Border connHeroModePill;
        private TextBlock connHeroModeText;
        private Button connSafeModeBtn;
        private Button connFullModeBtn;
        private TextBlock connLocalUrlText;
        private Button connLocalUrlCopyBtn;
        private TextBlock connPortStatusText;
        private Border connHeroAlertBanner;
        private TextBlock connHeroAlertText;
        private Button connHeroSettingsBtn;
        private Button connActionBtn;
        private TextBlock connActionLabel;
        private Button connRestartBtn;

        // Remote connection card controls
        private Border connRemoteStatusBadge;
        private TextBlock connRemoteStatusText;
        private Border connRemoteModeBadge;
        private TextBlock connRemoteModeText;
        private Ellipse connNodeLocal;
        private Ellipse connNodeTunnel;
        private Ellipse connNodeEntry;
        private Line connLine1;
        private Line connLine2;
        private Ellipse connRouteDot1;
        private Ellipse connRouteDot2;
        private TextBlock connNodeLocalLabel;
        private TextBlock connPublicUrlText;
        private Button connPublicUrlEyeBtn;
        private Button connPublicUrlCopyBtn;
        private TextBlock connRemoteFooterText;

        // OAuth card controls
        private Border connOAuthCountdownBadge;
        private TextBlock connOAuthCountdownText;
        private Button connOAuthRefreshBtn;
        private TextBlock connOAuthCodeText;
        private Button connOAuthCodeEyeBtn;
        private Button connOAuthCodeCopyBtn;
        private WrapPanel connOAuthPendingBar;
        private TextBlock connOAuthUrlText;
        private Button connOAuthUrlEyeBtn;
        private Button connOAuthUrlCopyBtn;
        private WrapPanel connOAuthClientsWrap;
        private TextBlock connOAuthClientsEmpty;

        // Browser plugin card controls
        private Border connPluginStatusBadge;
        private TextBlock connPluginStatusText;
        private TextBlock connPluginVersionText;
        private TextBlock connPluginSummaryText;
        private CheckBox connPluginFullToggle;
        private bool connSyncingPluginToggle;

        // Connected instances card controls
        private TextBlock connInstancesCountText;
        private Button connQuickGroupBtn;
        private UniformGrid connInstancesGrid;

        // Web MCP Guide Card state & controls
        private bool cachedWebMcpEnabled;
        private bool cachedWebWakeEnabled = true;
        private bool cachedWebMcpAllowInterop;
        private bool cachedWebMcpRemoteAllowed = true;
        private string cachedWebMcpRemoteReason = "";
        private double cachedWebMcpRemoteExpiresAt;
        private double cachedWebMcpAutoCloseHours = 8.0;
        private int cachedWebMcpActiveCount;
        private string preferredWebMcpPlatform;
        private DateTime preferredWebMcpPlatformAtUtc = DateTime.MinValue;
        private bool connWebMcpExpanded;
        private string connWebMcpActiveTab = WebMcpGuideContent.PlatformGeminiWeb;
        private Border connWebMcpGuideCard;
        private Border connWebMcpHeaderBadge;
        private TextBlock connWebMcpHeaderBadgeText;
        private Button connWebMcpExpandBtn;
        private StackPanel connWebMcpBodyPanel;
        private Border connWebMcpLightExpDot;
        private TextBlock connWebMcpLightExpText;
        private Button connWebMcpGoSettingsBtn;
        private Border connWebMcpLightTunnelDot;
        private TextBlock connWebMcpLightTunnelText;
        private TextBlock connWebMcpModeChipText;
        private Border connWebMcpPortWarnBox;
        private Border connWebMcpLightInteropDot;
        private TextBlock connWebMcpLightInteropText;
        private Button connWebMcpOpenInteropBtn;
        private DockPanel connWebMcpFullSwitchRow;
        private Border connWebMcpLightFullSwDot;
        private TextBlock connWebMcpLightFullSwText;
        private Button connWebMcpEnableFullSwBtn;
        private Border connWebMcpFullPersistRow;
        private CheckBox connWebMcpFullPersistCheck;
        private bool connSyncingWebMcpPersist;
        private TextBlock connWebMcpFullPersistHint;
        private Button connWebMcpFullRestartBtn;
        private TextBlock connWebMcpMcpUrlText;
        private Button connWebMcpCopyUrlBtn;
        private Border connWebMcpCountdownBar;
        private TextBlock connWebMcpCountdownText;
        private TextBlock connWebMcpConflictText;
        private StackPanel connWebMcpTabContent;
        private Dictionary<string, Button> connWebMcpTabBtns = new Dictionary<string, Button>(StringComparer.Ordinal);
        private DispatcherTimer connWebMcpUiTimer;
        private DateTime connWebMcpLastFetchUtc = DateTime.MinValue;
        private bool connWebMcpFetchBusy;
        private string lastConnOAuthClientsSig;
        private string lastConnInstancePillsSig;
        private bool? cachedConnPersistFullTokens;

        private string GetActivePreferredWebPlatform()
        {
            if (string.IsNullOrEmpty(preferredWebMcpPlatform)) return null;
            if ((DateTime.UtcNow - preferredWebMcpPlatformAtUtc).TotalMinutes > 15.0)
            {
                preferredWebMcpPlatform = null;
                return null;
            }
            return preferredWebMcpPlatform;
        }

        private static string WebMcpGuideExpandPrefPath()
        {
            return System.IO.Path.Combine(AppPaths.GetUserDataDir(), "webmcp-guide-expanded.txt");
        }

        private static bool ReadWebMcpGuideExpanded()
        {
            try
            {
                string p = WebMcpGuideExpandPrefPath();
                if (File.Exists(p)) return File.ReadAllText(p).Trim() == "1";
            }
            catch { }
            return false;
        }

        private static void SaveWebMcpGuideExpanded(bool expanded)
        {
            try
            {
                string p = WebMcpGuideExpandPrefPath();
                string dir = System.IO.Path.GetDirectoryName(p);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                File.WriteAllText(p, expanded ? "1" : "0");
            }
            catch { }
        }

        private void BuildConnectionHomeView()
        {
            var consolePage = Find<Grid>("ConsolePage");
            if (consolePage == null || unifiedConnectionHome != null) return;

            unifiedConnectionHome = new Grid
            {
                Margin = new Thickness(0, 0, 0, 4)
            };
            unifiedConnectionHome.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            unifiedConnectionHome.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            unifiedConnectionHome.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            unifiedConnectionHome.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            RegisterUnifiedName("UnifiedConnectionHome", unifiedConnectionHome);

            // Row 0: Hero Card
            var heroCard = BuildConnectionHeroCard();
            Grid.SetRow(heroCard, 0);
            unifiedConnectionHome.Children.Add(heroCard);

            // Row 1: Remote Connection + OAuth
            var midGrid = new Grid { Margin = new Thickness(0, 16, 0, 0) };
            midGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            midGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(16, GridUnitType.Pixel) });
            midGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            var remoteCard = BuildConnectionRemoteCard();
            Grid.SetColumn(remoteCard, 0);
            midGrid.Children.Add(remoteCard);

            var oauthCard = BuildConnectionOAuthCard();
            Grid.SetColumn(oauthCard, 2);
            midGrid.Children.Add(oauthCard);

            Grid.SetRow(midGrid, 1);
            unifiedConnectionHome.Children.Add(midGrid);

            // Row 2: Collapsible Web AI MCP Onboarding Guide Card
            connWebMcpExpanded = ReadWebMcpGuideExpanded();
            connWebMcpGuideCard = BuildConnectionWebMcpGuideCard();
            Grid.SetRow(connWebMcpGuideCard, 2);
            unifiedConnectionHome.Children.Add(connWebMcpGuideCard);

            // Row 3: Browser Plugin + Connected Instances
            var botGrid = new Grid { Margin = new Thickness(0, 16, 0, 0) };
            botGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.0, GridUnitType.Star) });
            botGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(16, GridUnitType.Pixel) });
            botGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.45, GridUnitType.Star) });

            var pluginCard = BuildConnectionPluginCard();
            Grid.SetColumn(pluginCard, 0);
            botGrid.Children.Add(pluginCard);

            var instancesCard = BuildConnectionInstancesCard();
            Grid.SetColumn(instancesCard, 2);
            botGrid.Children.Add(instancesCard);

            Grid.SetRow(botGrid, 3);
            unifiedConnectionHome.Children.Add(botGrid);

            consolePage.Children.Add(unifiedConnectionHome);
            InitWebMcpTimer();
            RefreshConnectionHomeUi();
            RefreshWebMcpStateForGuideAsync(true);
        }

        private void InitWebMcpTimer()
        {
            if (connWebMcpUiTimer != null) return;
            connWebMcpUiTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(1) };
            connWebMcpUiTimer.Tick += delegate
            {
                if (unifiedConnectionHome == null || unifiedConnectionHome.Visibility != Visibility.Visible || !unifiedConnectionHome.IsVisible)
                    return;
                UpdateWebMcpCountdownBar();
                if (connWebMcpExpanded && (DateTime.UtcNow - connWebMcpLastFetchUtc).TotalSeconds >= 4.0)
                    RefreshWebMcpStateForGuideAsync(false);
            };
            connWebMcpUiTimer.Start();
        }

        private Border BuildConnectionWebMcpGuideCard()
        {
            if (connWebMcpTabBtns == null)
                connWebMcpTabBtns = new Dictionary<string, Button>(StringComparer.Ordinal);
            if (string.IsNullOrEmpty(connWebMcpActiveTab))
                connWebMcpActiveTab = WebMcpGuideContent.PlatformGeminiWeb;
            var card = NewDsCard(new Thickness(20, 14, 20, 14));
            card.Margin = new Thickness(0, 16, 0, 0);
            RegisterUnifiedName("ConnWebMcpGuideCard", card);

            var root = new StackPanel();
            var hdr = new DockPanel { LastChildFill = true };

            connWebMcpExpandBtn = new Button
            {
                Content = connWebMcpExpanded ? UiStr("webmcp.conn.collapse", "收起") : UiStr("webmcp.conn.expand", "展开引导"),
                FontSize = 11.5,
                MinHeight = 28,
                Padding = new Thickness(12, 3, 12, 3)
            };
            SetDynamicStyle(connWebMcpExpandBtn, "DsButtonBase");
            connWebMcpExpandBtn.Click += delegate
            {
                connWebMcpExpanded = !connWebMcpExpanded;
                SaveWebMcpGuideExpanded(connWebMcpExpanded);
                if (connWebMcpExpanded) RefreshWebMcpStateForGuideAsync(true);
                RefreshConnectionWebMcpGuideUi();
            };
            DockPanel.SetDock(connWebMcpExpandBtn, Dock.Right);
            hdr.Children.Add(connWebMcpExpandBtn);

            var titleWrap = new WrapPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            var title = new TextBlock
            {
                Text = UiStr("webmcp.conn.card_title", "网页版 AI 接入群聊引导（实验）"),
                FontSize = 14.5,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(0, 0, 10, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            title.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            titleWrap.Children.Add(title);
            connWebMcpHeaderBadge = NewPillBadge(UiStr("webmcp.conn.card_badge_off", "实验开关未开启"), out connWebMcpHeaderBadgeText);
            titleWrap.Children.Add(connWebMcpHeaderBadge);
            hdr.Children.Add(titleWrap);
            root.Children.Add(hdr);

            connWebMcpBodyPanel = new StackPanel { Margin = new Thickness(0, 14, 0, 0), Visibility = connWebMcpExpanded ? Visibility.Visible : Visibility.Collapsed };

            // 1. Pre-flight status lights
            var lightsCard = new Border
            {
                CornerRadius = new CornerRadius(10),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(12, 10, 12, 10),
                Margin = new Thickness(0, 0, 0, 10)
            };
            lightsCard.SetResourceReference(Border.BackgroundProperty, "Inset");
            lightsCard.SetResourceReference(Border.BorderBrushProperty, "Line");
            var lightsStack = new StackPanel();

            lightsStack.Children.Add(BuildWebMcpLightRow(out connWebMcpLightExpDot, out connWebMcpLightExpText, out connWebMcpGoSettingsBtn, UiStr("webmcp.conn.btn_go_settings", "去设置开启"), delegate
            {
                NavigateUnifiedRoute("Settings", null);
            }));

            var tunnelRow = new DockPanel { Margin = new Thickness(0, 5, 0, 0) };
            connWebMcpModeChipText = new TextBlock { FontSize = 11, FontWeight = FontWeights.SemiBold, VerticalAlignment = VerticalAlignment.Center };
            connWebMcpModeChipText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            DockPanel.SetDock(connWebMcpModeChipText, Dock.Right);
            tunnelRow.Children.Add(connWebMcpModeChipText);
            var tunnelLeft = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            connWebMcpLightTunnelDot = new Border { Width = 9, Height = 9, CornerRadius = new CornerRadius(5), Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center };
            connWebMcpLightTunnelText = new TextBlock { FontSize = 12, VerticalAlignment = VerticalAlignment.Center };
            connWebMcpLightTunnelText.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            tunnelLeft.Children.Add(connWebMcpLightTunnelDot);
            tunnelLeft.Children.Add(connWebMcpLightTunnelText);
            tunnelRow.Children.Add(tunnelLeft);
            lightsStack.Children.Add(tunnelRow);

            connWebMcpPortWarnBox = new Border
            {
                CornerRadius = new CornerRadius(7),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(9, 5, 9, 5),
                Margin = new Thickness(0, 5, 0, 0),
                Visibility = Visibility.Collapsed
            };
            connWebMcpPortWarnBox.SetResourceReference(Border.BackgroundProperty, "StatusWarnBg");
            connWebMcpPortWarnBox.SetResourceReference(Border.BorderBrushProperty, "StatusWarnBorder");
            var portWarnTb = new TextBlock { Text = UiStr("webmcp.conn.port_443_warn", "当前公网地址带非标准端口，Claude 自定义连接器要求 443 端口，请在反代或隧道入口改用 443。"), FontSize = 11, TextWrapping = TextWrapping.Wrap };
            portWarnTb.SetResourceReference(TextBlock.ForegroundProperty, "StatusWarnInk");
            connWebMcpPortWarnBox.Child = portWarnTb;
            lightsStack.Children.Add(connWebMcpPortWarnBox);

            lightsStack.Children.Add(BuildWebMcpLightRow(out connWebMcpLightInteropDot, out connWebMcpLightInteropText, out connWebMcpOpenInteropBtn, UiStr("webmcp.conn.btn_open_interop", "开启远程互通"), delegate
            {
                EnableRemoteInteropFromWebMcpGuide();
            }));

            connWebMcpFullSwitchRow = BuildWebMcpLightRow(out connWebMcpLightFullSwDot, out connWebMcpLightFullSwText, out connWebMcpEnableFullSwBtn, UiStr("webmcp.conn.btn_enable_remote_sw", "开启远程访问"), delegate
            {
                EnableFullRemoteSwitchFromWebMcpGuide();
            });
            lightsStack.Children.Add(connWebMcpFullSwitchRow);

            // Full-mode PersistFullTokens checkbox (reuses ConsoleSettingsStore)
            connWebMcpFullPersistRow = new Border { Margin = new Thickness(0, 8, 0, 0), Padding = new Thickness(0, 6, 0, 0), BorderThickness = new Thickness(0, 1, 0, 0), Visibility = Visibility.Collapsed };
            connWebMcpFullPersistRow.SetResourceReference(Border.BorderBrushProperty, "Line");
            var fpStack = new StackPanel();
            var fpDock = new DockPanel();
            connWebMcpFullRestartBtn = new Button { Content = UiStr("webmcp.conn.btn_restart_apply", "重启服务生效"), FontSize = 11, MinHeight = 24, Padding = new Thickness(10, 2, 10, 2), Visibility = Visibility.Collapsed };
            SetDynamicStyle(connWebMcpFullRestartBtn, "DsButtonBase");
            connWebMcpFullRestartBtn.Click += delegate { HandleUnifiedRestartServiceAsync(); };
            DockPanel.SetDock(connWebMcpFullRestartBtn, Dock.Right);
            fpDock.Children.Add(connWebMcpFullRestartBtn);
            connWebMcpFullPersistCheck = new CheckBox { Content = UiStr("webmcp.conn.full_persist_label", "重启后保持授权连接（完全模式）"), FontSize = 11.5, VerticalAlignment = VerticalAlignment.Center };
            connWebMcpFullPersistCheck.SetResourceReference(Control.ForegroundProperty, "Ink");
            connWebMcpFullPersistCheck.Click += delegate
            {
                if (connSyncingWebMcpPersist) return;
                bool en = connWebMcpFullPersistCheck.IsChecked == true;
                cachedConnPersistFullTokens = en;
                try
                {
                    if (fullAccess != null) fullAccess.PersistFullTokens = en;
                    if (runtime != null) new ConsoleSettingsStore(runtime.Root).SavePersistFullTokens(en);
                    if (persistFullTokensToggle != null) persistFullTokensToggle.IsChecked = en;
                }
                catch { }
                if (connWebMcpFullPersistHint != null)
                {
                    connWebMcpFullPersistHint.Text = UiStr("webmcp.conn.full_persist_restart_hint", "已保存，将在下次重启 MCP 服务后生效。紧急停止仍会立即清除并吊销。");
                }
                if (connWebMcpFullRestartBtn != null && fullAccess != null && fullAccess.IsRunning)
                    connWebMcpFullRestartBtn.Visibility = Visibility.Visible;
            };
            fpDock.Children.Add(connWebMcpFullPersistCheck);
            fpStack.Children.Add(fpDock);
            connWebMcpFullPersistHint = new TextBlock { Text = UiStr("webmcp.conn.full_switch_guide", "完全模式下默认 8 小时自动关闭远程总开关；到期后重新开启即可恢复（无需重输 6 位码）。"), FontSize = 10.5, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 3, 0, 0) };
            connWebMcpFullPersistHint.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            fpStack.Children.Add(connWebMcpFullPersistHint);
            connWebMcpFullPersistRow.Child = fpStack;
            lightsStack.Children.Add(connWebMcpFullPersistRow);

            lightsCard.Child = lightsStack;
            connWebMcpBodyPanel.Children.Add(lightsCard);

            // 2. Public MCP URL Copy Row
            var urlBox = new Border { CornerRadius = new CornerRadius(9), BorderThickness = new Thickness(1), Padding = new Thickness(12, 7, 8, 7), Margin = new Thickness(0, 0, 0, 6) };
            urlBox.SetResourceReference(Border.BackgroundProperty, "Inset");
            urlBox.SetResourceReference(Border.BorderBrushProperty, "Line");
            var uDock = new DockPanel();
            connWebMcpCopyUrlBtn = new Button { Content = UiStr("webmcp.conn.copy_mcp_url", "复制 MCP 地址"), FontSize = 11.5, MinHeight = 26, Padding = new Thickness(12, 2, 12, 2) };
            SetDynamicStyle(connWebMcpCopyUrlBtn, "DsPrimaryButton");
            connWebMcpCopyUrlBtn.Click += delegate
            {
                string raw = ResolveCurrentPublicUrlRaw();
                if (!string.IsNullOrEmpty(raw))
                    CopyTextWithFlash(raw, connWebMcpCopyUrlBtn, UiStr("webmcp.conn.copy_mcp_url", "复制 MCP 地址"));
            };
            DockPanel.SetDock(connWebMcpCopyUrlBtn, Dock.Right);
            uDock.Children.Add(connWebMcpCopyUrlBtn);
            connWebMcpMcpUrlText = new TextBlock { Text = "https://<your-public-domain>/mcp", FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New"), FontSize = 12, TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 10, 0) };
            connWebMcpMcpUrlText.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            uDock.Children.Add(connWebMcpMcpUrlText);
            urlBox.Child = uDock;
            connWebMcpBodyPanel.Children.Add(urlBox);

            var urlHint = new TextBlock { Text = UiStr("webmcp.conn.mcp_url_hint", "三家统一填这个 MCP 地址；不要填上方 OAuth 展示框里的地址。"), FontSize = 11, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 4) };
            urlHint.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            connWebMcpBodyPanel.Children.Add(urlHint);

            var fixedHint = new TextBlock { Text = UiStr("webmcp.conn.fixed_issuer_hint", "授权期间请保持公网入口域名、入口类型和运行模式（安全/完全）不变；自有域名反代需透传公网 Host、保留 X-Forwarded-Proto、SSE 不缓冲且超时不少于 60 秒。"), FontSize = 10.5, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 10) };
            fixedHint.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            connWebMcpBodyPanel.Children.Add(fixedHint);

            // 3. 300s OAuth Countdown Bar
            connWebMcpCountdownBar = new Border { CornerRadius = new CornerRadius(8), BorderThickness = new Thickness(1), Padding = new Thickness(10, 6, 10, 6), Margin = new Thickness(0, 0, 0, 10) };
            connWebMcpCountdownBar.SetResourceReference(Border.BackgroundProperty, "Inset");
            connWebMcpCountdownBar.SetResourceReference(Border.BorderBrushProperty, "Line");
            var cdStack = new StackPanel();
            connWebMcpCountdownText = new TextBlock { Text = UiStr("webmcp.conn.countdown_none", "当前没有等待批准的授权请求。"), FontSize = 11.5, TextWrapping = TextWrapping.Wrap };
            connWebMcpCountdownText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            cdStack.Children.Add(connWebMcpCountdownText);
            connWebMcpConflictText = new TextBlock { FontSize = 11, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 3, 0, 0), Visibility = Visibility.Collapsed };
            connWebMcpConflictText.SetResourceReference(TextBlock.ForegroundProperty, "StatusDangerInk");
            cdStack.Children.Add(connWebMcpConflictText);
            connWebMcpCountdownBar.Child = cdStack;
            connWebMcpBodyPanel.Children.Add(connWebMcpCountdownBar);

            // 4. Platform Tabs
            var tabRow = new WrapPanel { Margin = new Thickness(0, 0, 0, 8) };
            connWebMcpTabBtns.Clear();
            AddWebMcpTabButton(tabRow, WebMcpGuideContent.PlatformGeminiWeb, UiStr("webmcp.conn.tab_gemini", "Gemini 网页版"));
            AddWebMcpTabButton(tabRow, WebMcpGuideContent.PlatformClaudeWeb, UiStr("webmcp.conn.tab_claude", "Claude 网页版"));
            AddWebMcpTabButton(tabRow, WebMcpGuideContent.PlatformMetaMuse, UiStr("webmcp.conn.tab_muse", "Meta Muse"));
            connWebMcpBodyPanel.Children.Add(tabRow);

            connWebMcpTabContent = new StackPanel();
            connWebMcpBodyPanel.Children.Add(connWebMcpTabContent);

            root.Children.Add(connWebMcpBodyPanel);
            card.Child = root;
            RenderWebMcpTabContent();
            return card;
        }

        private DockPanel BuildWebMcpLightRow(out Border dot, out TextBlock label, out Button actionBtn, string btnText, Action onClick)
        {
            var row = new DockPanel { Margin = new Thickness(0, 5, 0, 0) };
            actionBtn = new Button { Content = btnText, FontSize = 11, MinHeight = 24, Padding = new Thickness(10, 2, 10, 2), Visibility = Visibility.Collapsed };
            SetDynamicStyle(actionBtn, "DsButtonBase");
            Action capClick = onClick;
            actionBtn.Click += delegate { if (capClick != null) capClick(); };
            DockPanel.SetDock(actionBtn, Dock.Right);
            row.Children.Add(actionBtn);

            var left = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            dot = new Border { Width = 9, Height = 9, CornerRadius = new CornerRadius(5), Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center };
            dot.SetResourceReference(Border.BackgroundProperty, "Faint");
            label = new TextBlock { FontSize = 12, VerticalAlignment = VerticalAlignment.Center };
            label.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            left.Children.Add(dot);
            left.Children.Add(label);
            row.Children.Add(left);
            return row;
        }

        private void AddWebMcpTabButton(WrapPanel row, string platform, string label)
        {
            var btn = new Button { Content = label, FontSize = 12, MinHeight = 28, Padding = new Thickness(14, 3, 14, 3), Margin = new Thickness(0, 0, 8, 0) };
            string capPlat = platform;
            btn.Click += delegate
            {
                connWebMcpActiveTab = capPlat;
                RenderWebMcpTabContent();
                UpdateWebMcpCountdownBar();
            };
            connWebMcpTabBtns[platform] = btn;
            row.Children.Add(btn);
        }

        private void RenderWebMcpTabContent()
        {
            if (connWebMcpTabContent == null) return;
            if (string.IsNullOrEmpty(connWebMcpActiveTab))
                connWebMcpActiveTab = WebMcpGuideContent.PlatformGeminiWeb;
            if (connWebMcpTabBtns != null)
            {
                foreach (var kv in connWebMcpTabBtns)
                    SetDynamicStyle(kv.Value, string.Equals(kv.Key, connWebMcpActiveTab, StringComparison.Ordinal) ? "DsPrimaryButton" : "DsButtonBase");
            }

            connWebMcpTabContent.Children.Clear();
            var box = new Border { CornerRadius = new CornerRadius(10), BorderThickness = new Thickness(1), Padding = new Thickness(12, 10, 12, 10) };
            box.SetResourceReference(Border.BackgroundProperty, "Inset");
            box.SetResourceReference(Border.BorderBrushProperty, "Line");
            var sp = new StackPanel();

            string stepsKey = "webmcp.guide.muse.steps";
            string caveatKey = "webmcp.guide.muse.caveat";
            if (connWebMcpActiveTab == WebMcpGuideContent.PlatformGeminiWeb)
            {
                stepsKey = "webmcp.guide.gemini.steps";
                caveatKey = "webmcp.guide.gemini.caveat";
            }
            else if (connWebMcpActiveTab == WebMcpGuideContent.PlatformClaudeWeb)
            {
                stepsKey = "webmcp.guide.claude.steps";
                caveatKey = "webmcp.guide.claude.caveat";
            }

            var stepsTb = new TextBlock { Text = I18n.T(stepsKey), FontSize = 12, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 6) };
            stepsTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            sp.Children.Add(stepsTb);

            var cavBox = new Border { CornerRadius = new CornerRadius(7), BorderThickness = new Thickness(1), Padding = new Thickness(9, 6, 9, 6), Margin = new Thickness(0, 0, 0, 8) };
            cavBox.SetResourceReference(Border.BackgroundProperty, "StatusWarnBg");
            cavBox.SetResourceReference(Border.BorderBrushProperty, "StatusWarnBorder");
            var cavTb = new TextBlock { Text = I18n.T(caveatKey), FontSize = 11.2, TextWrapping = TextWrapping.Wrap };
            cavTb.SetResourceReference(TextBlock.ForegroundProperty, "StatusWarnInk");
            cavBox.Child = cavTb;
            sp.Children.Add(cavBox);

            var btns = new WrapPanel();
            string capPlat = connWebMcpActiveTab;
            var prepBtn = new Button { Content = UiStr("webmcp.conn.prepare_btn", "准备接收授权"), FontSize = 11.5, MinHeight = 28, Padding = new Thickness(12, 3, 12, 3), Margin = new Thickness(0, 0, 8, 0) };
            SetDynamicStyle(prepBtn, "DsPrimaryButton");
            prepBtn.Click += delegate
            {
                long rem = oauthBarExpiresAt > 0 ? (oauthBarExpiresAt - NowEpoch()) : 0;
                if (!string.IsNullOrEmpty(oauthBarRequestId) && rem > 0)
                {
                    if (connWebMcpConflictText != null)
                    {
                        connWebMcpConflictText.Text = UiFmt("webmcp.conn.pending_conflict_hint", "已有另一笔授权正在等待处理（剩余 {0} 秒）。请先完成或拒绝后再连下一家。", rem);
                        connWebMcpConflictText.Visibility = Visibility.Visible;
                    }
                    return;
                }
                preferredWebMcpPlatform = capPlat;
                preferredWebMcpPlatformAtUtc = DateTime.UtcNow;
                FlashButtonText(prepBtn, UiStr("webmcp.conn.prepare_ready", "已就绪（15分钟内有效）"), UiStr("webmcp.conn.prepare_btn", "准备接收授权"));
            };
            btns.Children.Add(prepBtn);

            if (connWebMcpActiveTab == WebMcpGuideContent.PlatformMetaMuse)
            {
                var copyMuseBtn = new Button { Content = UiStr("webmcp.guide.muse.copy_dialog_btn", "复制发给 Muse 的接入指令"), FontSize = 11.5, MinHeight = 28, Padding = new Thickness(12, 3, 12, 3) };
                SetDynamicStyle(copyMuseBtn, "DsButtonBase");
                copyMuseBtn.Click += delegate
                {
                    string txt = WebMcpGuideContent.BuildMuseDialogInstruction(ResolveCurrentPublicUrlRaw());
                    CopyTextWithFlash(txt, copyMuseBtn, UiStr("webmcp.guide.muse.copy_dialog_btn", "复制发给 Muse 的接入指令"));
                };
                btns.Children.Add(copyMuseBtn);
            }

            sp.Children.Add(btns);
            box.Child = sp;
            connWebMcpTabContent.Children.Add(box);
        }

        private void UpdateWebMcpCountdownBar()
        {
            if (connWebMcpCountdownText == null || connWebMcpCountdownBar == null) return;
            long rem = oauthBarExpiresAt > 0 ? (oauthBarExpiresAt - NowEpoch()) : 0;
            bool hasPending = !string.IsNullOrEmpty(oauthBarRequestId) && rem > 0;
            if (!hasPending)
            {
                connWebMcpCountdownText.Text = UiStr("webmcp.conn.countdown_none", "当前没有等待批准的授权请求。");
                connWebMcpCountdownText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                connWebMcpCountdownBar.SetResourceReference(Border.BackgroundProperty, "Inset");
                connWebMcpCountdownBar.SetResourceReference(Border.BorderBrushProperty, "Line");
                if (connWebMcpConflictText != null) connWebMcpConflictText.Visibility = Visibility.Collapsed;
                return;
            }
            long mins = rem / 60;
            long secs = rem % 60;
            string tpl = rem <= 60
                ? UiStr("webmcp.conn.countdown_warn", "授权即将超时：剩余 {0}:{1}，请尽快在置顶弹窗批准并提交 6 位码。")
                : UiStr("webmcp.conn.countdown_active", "有授权等待批准：剩余 {0}:{1}（本机批准不重置倒计时）。");
            connWebMcpCountdownText.Text = string.Format(CultureInfo.InvariantCulture, tpl,
                mins.ToString("00", CultureInfo.InvariantCulture),
                secs.ToString("00", CultureInfo.InvariantCulture));
            connWebMcpCountdownText.SetResourceReference(TextBlock.ForegroundProperty, rem <= 60 ? "StatusDangerInk" : "StatusWarnInk");
            connWebMcpCountdownBar.SetResourceReference(Border.BackgroundProperty, rem <= 60 ? "StatusDangerBg" : "StatusWarnBg");
            connWebMcpCountdownBar.SetResourceReference(Border.BorderBrushProperty, rem <= 60 ? "StatusDangerBorder" : "StatusWarnBorder");
        }

        private void RefreshWebMcpStateForGuideAsync(bool force)
        {
            if (connWebMcpFetchBusy) return;
            if (!force && (DateTime.UtcNow - connWebMcpLastFetchUtc).TotalSeconds < 3.0) return;
            connWebMcpFetchBusy = true;
            connWebMcpLastFetchUtc = DateTime.UtcNow;
            Task.Run(delegate
            {
                int st;
                string err;
                var resp = WebMcpAdminRequest("GET", "members", null, out st, out err);
                if (window == null) { connWebMcpFetchBusy = false; return; }
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    connWebMcpFetchBusy = false;
                    if (resp != null && st == 200 && JsonBool(resp, "ok"))
                    {
                        cachedWebMcpEnabled = JsonBool(resp, "web_mcp_members_enabled");
                        cachedWebMcpAllowInterop = JsonBool(resp, "allow_remote_interop");
                        var items = WebMcpGuideContent.ParseMembersResponse(resp);
                        int activeCnt = 0;
                        for (int i = 0; i < items.Count; i++)
                            if (items[i].Status == "active") activeCnt++;
                        cachedWebMcpActiveCount = activeCnt;
                        object rsObj;
                        if (resp.TryGetValue("remote_switch", out rsObj))
                        {
                            var rs = rsObj as Dictionary<string, object>;
                            if (rs != null)
                            {
                                cachedWebMcpRemoteAllowed = JsonBool(rs, "remote_allowed");
                                cachedWebMcpRemoteReason = JsonString(rs, "remote_reason") ?? "";
                                object expObj;
                                if (rs.TryGetValue("remote_expires_at", out expObj) && expObj != null)
                                    try { cachedWebMcpRemoteExpiresAt = Convert.ToDouble(expObj, CultureInfo.InvariantCulture); } catch { cachedWebMcpRemoteExpiresAt = 0; }
                                else cachedWebMcpRemoteExpiresAt = 0;
                                object achObj;
                                if (rs.TryGetValue("auto_close_hours", out achObj) && achObj != null)
                                    try { cachedWebMcpAutoCloseHours = Convert.ToDouble(achObj, CultureInfo.InvariantCulture); } catch { cachedWebMcpAutoCloseHours = 8.0; }
                            }
                        }
                    }
                    RefreshConnectionWebMcpGuideUi();
                }));
            });
        }

        private void RefreshConnectionWebMcpGuideUi()
        {
            if (connWebMcpGuideCard == null) return;
            if (connWebMcpExpandBtn != null)
                connWebMcpExpandBtn.Content = connWebMcpExpanded ? UiStr("webmcp.conn.collapse", "收起") : UiStr("webmcp.conn.expand", "展开引导");
            if (connWebMcpBodyPanel != null)
                connWebMcpBodyPanel.Visibility = connWebMcpExpanded ? Visibility.Visible : Visibility.Collapsed;
            if (connWebMcpHeaderBadge != null && connWebMcpHeaderBadgeText != null)
            {
                connWebMcpHeaderBadgeText.Text = cachedWebMcpEnabled
                    ? UiStr("webmcp.conn.card_badge_on", "实验开关已开启")
                    : UiStr("webmcp.conn.card_badge_off", "实验开关未开启");
                SetBadgeTone(connWebMcpHeaderBadge, connWebMcpHeaderBadgeText,
                    cachedWebMcpEnabled ? "StatusOkBg" : "Inset",
                    cachedWebMcpEnabled ? "StatusOkBorder" : "Line",
                    cachedWebMcpEnabled ? "StatusOkInk" : "Muted");
            }
            if (connWebMcpLightExpDot != null && connWebMcpLightExpText != null)
            {
                connWebMcpLightExpDot.SetResourceReference(Border.BackgroundProperty, cachedWebMcpEnabled ? "StatusOk" : "Faint");
                connWebMcpLightExpText.Text = UiStr("webmcp.conn.light_exp", "实验开关：") + (cachedWebMcpEnabled ? UiStr("webmcp.conn.state_on", "已开启") : UiStr("webmcp.conn.state_off", "未开启"));
                if (connWebMcpGoSettingsBtn != null) connWebMcpGoSettingsBtn.Visibility = cachedWebMcpEnabled ? Visibility.Collapsed : Visibility.Visible;
            }
            string pubRaw = ResolveCurrentPublicUrlRaw();
            bool pubReady = !string.IsNullOrEmpty(pubRaw) && pubRaw.StartsWith("https://", StringComparison.OrdinalIgnoreCase);
            if (connWebMcpLightTunnelDot != null && connWebMcpLightTunnelText != null)
            {
                connWebMcpLightTunnelDot.SetResourceReference(Border.BackgroundProperty, pubReady ? "StatusOk" : "StatusDanger");
                connWebMcpLightTunnelText.Text = UiStr("webmcp.conn.light_tunnel", "公网入口：") + (pubReady ? UiStr("webmcp.conn.state_ready", "已就绪") : UiStr("webmcp.conn.state_not_ready", "未就绪"));
            }
            if (connWebMcpModeChipText != null)
                connWebMcpModeChipText.Text = FullAccess ? UiStr("mode.full", "完全访问") : UiStr("mode.safe", "安全日常");
            if (connWebMcpPortWarnBox != null)
                connWebMcpPortWarnBox.Visibility = WebMcpGuideContent.HasNonStandardHttpsPort(pubRaw) ? Visibility.Visible : Visibility.Collapsed;
            if (connWebMcpMcpUrlText != null)
                connWebMcpMcpUrlText.Text = string.IsNullOrEmpty(pubRaw) ? "https://<your-public-domain>/mcp" : pubRaw;
            if (connWebMcpCopyUrlBtn != null)
                connWebMcpCopyUrlBtn.IsEnabled = !string.IsNullOrEmpty(pubRaw);

            if (connWebMcpLightInteropDot != null && connWebMcpLightInteropText != null)
            {
                connWebMcpLightInteropDot.SetResourceReference(Border.BackgroundProperty, cachedWebMcpAllowInterop ? "StatusOk" : "StatusWarn");
                connWebMcpLightInteropText.Text = UiStr("webmcp.conn.light_interop", "全局远程互通：") + (cachedWebMcpAllowInterop ? UiStr("webmcp.conn.state_on", "已开启") : UiStr("webmcp.conn.state_off", "未开启"));
                if (connWebMcpOpenInteropBtn != null) connWebMcpOpenInteropBtn.Visibility = cachedWebMcpAllowInterop ? Visibility.Collapsed : Visibility.Visible;
            }
            if (connWebMcpFullSwitchRow != null)
            {
                connWebMcpFullSwitchRow.Visibility = FullAccess ? Visibility.Visible : Visibility.Collapsed;
                if (FullAccess && connWebMcpLightFullSwDot != null && connWebMcpLightFullSwText != null)
                {
                    if (cachedWebMcpRemoteAllowed)
                    {
                        connWebMcpLightFullSwDot.SetResourceReference(Border.BackgroundProperty, "StatusOk");
                        double autoCloseHours = cachedWebMcpAutoCloseHours <= 0 ? 8.0 : cachedWebMcpAutoCloseHours;
                        string remTxt = autoCloseHours == 0
                            ? UiStr("webmcp.conn.full_sw_permanent", "常开")
                            : (cachedWebMcpRemoteExpiresAt > 0
                                ? string.Format(CultureInfo.InvariantCulture, UiStr("webmcp.conn.full_sw_left_fmt", "剩余 {0:0.0} 小时"), Math.Max(0.0, (cachedWebMcpRemoteExpiresAt - NowEpoch()) / 3600.0))
                                : UiStr("webmcp.conn.state_on", "已开启"));
                        connWebMcpLightFullSwText.Text = UiStr("webmcp.conn.light_full_sw", "远程访问总开关：") + remTxt;
                    }
                    else
                    {
                        connWebMcpLightFullSwDot.SetResourceReference(Border.BackgroundProperty, "StatusDanger");
                        string reasonStr = cachedWebMcpRemoteReason ?? "";
                        string why = string.Equals(reasonStr, "remote_access_expired", StringComparison.Ordinal)
                            ? UiStr("webmcp.conn.full_sw_expired", "已到期自动关闭")
                            : UiStr("webmcp.conn.state_off", "已关闭");
                        connWebMcpLightFullSwText.Text = UiStr("webmcp.conn.light_full_sw", "远程访问总开关：") + why;
                    }
                    if (connWebMcpEnableFullSwBtn != null)
                        connWebMcpEnableFullSwBtn.Visibility = cachedWebMcpRemoteAllowed ? Visibility.Collapsed : Visibility.Visible;
                }
            }
            if (connWebMcpFullPersistRow != null)
            {
                connWebMcpFullPersistRow.Visibility = FullAccess ? Visibility.Visible : Visibility.Collapsed;
                if (FullAccess && connWebMcpFullPersistCheck != null && runtime != null)
                {
                    if (!cachedConnPersistFullTokens.HasValue)
                    {
                        try { cachedConnPersistFullTokens = new ConsoleSettingsStore(runtime.Root).ReadPersistFullTokens(); }
                        catch { cachedConnPersistFullTokens = false; }
                    }
                    connSyncingWebMcpPersist = true;
                    try { connWebMcpFullPersistCheck.IsChecked = cachedConnPersistFullTokens.Value; }
                    catch { }
                    finally { connSyncingWebMcpPersist = false; }
                }
            }
            UpdateWebMcpCountdownBar();
        }

        private void EnableRemoteInteropFromWebMcpGuide()
        {
            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = TryPostHubAdminJson("/_hub/admin/interop/limits", new Dictionary<string, object> { { "allow_remote_interop", true } }, out resp);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    if (ok) cachedWebMcpAllowInterop = true;
                    RefreshConnectionWebMcpGuideUi();
                    RefreshWebMcpStateForGuideAsync(true);
                }));
            });
        }

        private void EnableFullRemoteSwitchFromWebMcpGuide()
        {
            double hrs = cachedWebMcpAutoCloseHours >= 0 ? cachedWebMcpAutoCloseHours : 8.0;
            bool confirmPerm = hrs == 0;
            if (confirmPerm)
            {
                var r = MessageBox.Show(window, I18n.T("tokens.confirm_permanent_body"), I18n.T("tokens.confirm_permanent_title"), MessageBoxButton.YesNo, MessageBoxImage.Warning);
                if (r != MessageBoxResult.Yes) return;
            }
            Task.Run(delegate
            {
                try
                {
                    var snap = FullAccessTokenClient.SetRemoteSwitch(true, hrs, confirmPerm);
                    if (window == null) return;
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (snap != null)
                        {
                            cachedWebMcpRemoteAllowed = snap.RemoteAllowed;
                            cachedWebMcpRemoteReason = snap.RemoteReason ?? "";
                        }
                        RefreshConnectionWebMcpGuideUi();
                        RefreshWebMcpStateForGuideAsync(true);
                    }));
                }
                catch { }
            });
        }

        private Border BuildConnectionHeroCard()
        {
            var card = NewDsCard(new Thickness(22, 18, 22, 18));
            var grid = new Grid();
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var left = new StackPanel { VerticalAlignment = VerticalAlignment.Center };

            // Top line: dot + state title + mode badge + compact mode switch
            var topLine = new WrapPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            connHeroDot = new Ellipse { Width = 10, Height = 10, Margin = new Thickness(0, 0, 9, 0), VerticalAlignment = VerticalAlignment.Center };
            connHeroDot.SetResourceReference(Shape.FillProperty, "Faint");
            topLine.Children.Add(connHeroDot);

            connHeroStateText = new TextBlock
            {
                Text = UiStr("conn.mcp_not_running", "MCP 服务未运行"),
                FontSize = 20,
                FontWeight = FontWeights.SemiBold,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 10, 0)
            };
            connHeroStateText.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            topLine.Children.Add(connHeroStateText);

            connHeroModeText = new TextBlock { Text = UiStr("mode.safe", "安全日常"), FontSize = 11.5, FontWeight = FontWeights.SemiBold };
            connHeroModePill = new Border
            {
                CornerRadius = new CornerRadius(10),
                Padding = new Thickness(9, 2, 9, 2),
                BorderThickness = new Thickness(1),
                Margin = new Thickness(0, 0, 10, 0),
                VerticalAlignment = VerticalAlignment.Center,
                Child = connHeroModeText
            };
            topLine.Children.Add(connHeroModePill);

            var modeTrack = new Border
            {
                CornerRadius = new CornerRadius(12),
                Padding = new Thickness(3),
                BorderThickness = new Thickness(1),
                VerticalAlignment = VerticalAlignment.Center
            };
            modeTrack.SetResourceReference(Border.BackgroundProperty, "ModeTrack");
            modeTrack.SetResourceReference(Border.BorderBrushProperty, "Line");
            var modeRow = new StackPanel { Orientation = Orientation.Horizontal };
            connSafeModeBtn = new Button { Content = UiStr("conn.mode_safe_short", "安全"), FontSize = 11.5, MinHeight = 24, MinWidth = 48, Padding = new Thickness(10, 1, 10, 1), Margin = new Thickness(0, 0, 4, 0) };
            connFullModeBtn = new Button { Content = UiStr("conn.mode_full_short", "完全"), FontSize = 11.5, MinHeight = 24, MinWidth = 48, Padding = new Thickness(10, 1, 10, 1) };
            connSafeModeBtn.Click += delegate { TrySwitchConnectionMode("safe"); };
            connFullModeBtn.Click += delegate { TrySwitchConnectionMode("full"); };
            modeRow.Children.Add(connSafeModeBtn);
            modeRow.Children.Add(connFullModeBtn);
            modeTrack.Child = modeRow;
            topLine.Children.Add(modeTrack);

            left.Children.Add(topLine);

            // Second line: local endpoint pill + copy + port status chip
            var addrLine = new WrapPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 12, 0, 0), VerticalAlignment = VerticalAlignment.Center };

            var localBox = new Border
            {
                CornerRadius = new CornerRadius(9),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(10, 5, 6, 5),
                Margin = new Thickness(0, 0, 10, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            localBox.SetResourceReference(Border.BackgroundProperty, "Inset");
            localBox.SetResourceReference(Border.BorderBrushProperty, "Line");
            var localInner = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            connLocalUrlText = new TextBlock
            {
                Text = "http://127.0.0.1:--/mcp",
                FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New"),
                FontSize = 12.5,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 6, 0)
            };
            connLocalUrlText.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            connLocalUrlCopyBtn = new Button
            {
                Content = UiStr("conn.copy", "复制"),
                FontSize = 11.5,
                MinHeight = 24,
                Padding = new Thickness(8, 1, 8, 1)
            };
            SetDynamicStyle(connLocalUrlCopyBtn, "DsGhostButton");
            connLocalUrlCopyBtn.Click += delegate
            {
                CopyTextWithFlash(connLocalUrlText.Text, connLocalUrlCopyBtn, UiStr("conn.copy", "复制"));
            };
            localInner.Children.Add(connLocalUrlText);
            localInner.Children.Add(connLocalUrlCopyBtn);
            localBox.Child = localInner;
            addrLine.Children.Add(localBox);

            connPortStatusText = new TextBlock
            {
                Text = UiStr("conn.not_listening", "未监听"),
                FontSize = 12,
                VerticalAlignment = VerticalAlignment.Center
            };
            connPortStatusText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            var portChip = new Border
            {
                CornerRadius = new CornerRadius(8),
                Padding = new Thickness(9, 4, 9, 4),
                VerticalAlignment = VerticalAlignment.Center,
                Child = connPortStatusText
            };
            portChip.SetResourceReference(Border.BackgroundProperty, "Inset");
            addrLine.Children.Add(portChip);

            left.Children.Add(addrLine);

            // Inline fault / mode-switch warning banner with direct Settings jump for hotkey conflicts
            connHeroAlertBanner = new Border
            {
                CornerRadius = new CornerRadius(10),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(12, 7, 12, 7),
                Margin = new Thickness(0, 10, 0, 0),
                Visibility = Visibility.Collapsed
            };
            connHeroAlertBanner.SetResourceReference(Border.BackgroundProperty, "StatusWarnBg");
            connHeroAlertBanner.SetResourceReference(Border.BorderBrushProperty, "StatusWarnBorder");
            var alertRow = new DockPanel();
            connHeroSettingsBtn = new Button
            {
                Content = UiStr("conn.go_settings_hotkey", "前往设置改键"),
                FontSize = 11.5,
                MinHeight = 24,
                Padding = new Thickness(10, 2, 10, 2),
                Margin = new Thickness(10, 0, 0, 0),
                VerticalAlignment = VerticalAlignment.Center,
                Visibility = Visibility.Collapsed
            };
            SetDynamicStyle(connHeroSettingsBtn, "DsButtonBase");
            connHeroSettingsBtn.Click += delegate { NavigateUnifiedRoute("Settings", "Overview"); };
            DockPanel.SetDock(connHeroSettingsBtn, Dock.Right);
            alertRow.Children.Add(connHeroSettingsBtn);
            connHeroAlertText = new TextBlock
            {
                Text = "",
                FontSize = 12,
                TextWrapping = TextWrapping.Wrap,
                VerticalAlignment = VerticalAlignment.Center
            };
            connHeroAlertText.SetResourceReference(TextBlock.ForegroundProperty, "StatusWarnInk");
            alertRow.Children.Add(connHeroAlertText);
            connHeroAlertBanner.Child = alertRow;
            left.Children.Add(connHeroAlertBanner);

            Grid.SetColumn(left, 0);
            grid.Children.Add(left);

            // Right actions: Start/Stop + Restart
            var right = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(16, 0, 0, 0) };
            connActionLabel = new TextBlock { Text = UiStr("conn.start_mcp", "启动 MCP"), FontSize = 13, FontWeight = FontWeights.SemiBold };
            connActionBtn = new Button
            {
                Content = connActionLabel,
                MinHeight = 38,
                MinWidth = 112,
                Padding = new Thickness(18, 6, 18, 6),
                Margin = new Thickness(0, 0, 10, 0)
            };
            SetDynamicStyle(connActionBtn, "DsPrimaryButton");
            connActionBtn.Click += delegate
            {
                if (action != null) ToggleConnection(action, new RoutedEventArgs());
            };
            RegisterUnifiedName("ConnHeroActionButton", connActionBtn);
            right.Children.Add(connActionBtn);

            connRestartBtn = new Button
            {
                Content = UiStr("conn.restart_service", "重启服务"),
                MinHeight = 38,
                Padding = new Thickness(14, 6, 14, 6)
            };
            SetDynamicStyle(connRestartBtn, "DsButtonBase");
            connRestartBtn.Click += delegate { HandleUnifiedRestartServiceAsync(); };
            RegisterUnifiedName("ConnHeroRestartButton", connRestartBtn);
            right.Children.Add(connRestartBtn);

            Grid.SetColumn(right, 1);
            grid.Children.Add(right);

            card.Child = grid;
            return card;
        }

        private Border BuildConnectionRemoteCard()
        {
            var card = NewDsCard(new Thickness(20, 18, 20, 18));
            var stack = new StackPanel();

            var hdr = new WrapPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 0, 14) };
            var title = new TextBlock { Text = UiStr("conn.remote_title", "远程连接"), FontSize = 15, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 10, 0), VerticalAlignment = VerticalAlignment.Center };
            title.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            hdr.Children.Add(title);

            connRemoteStatusBadge = NewPillBadge(UiStr("conn.disconnected", "未连接"), out connRemoteStatusText);
            connRemoteStatusBadge.Margin = new Thickness(0, 0, 6, 0);
            hdr.Children.Add(connRemoteStatusBadge);

            connRemoteModeBadge = NewPillBadge(UiStr("conn.mode_standard_tunnel", "标准隧道"), out connRemoteModeText);
            hdr.Children.Add(connRemoteModeBadge);
            stack.Children.Add(hdr);

            // 3-node route diagram preserving live pulse animation
            var routeHost = new Border
            {
                CornerRadius = new CornerRadius(12),
                Padding = new Thickness(10, 14, 10, 14),
                Margin = new Thickness(0, 0, 0, 14)
            };
            routeHost.SetResourceReference(Border.BackgroundProperty, "Inset");

            var routeGrid = new Grid();
            routeGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            routeGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            routeGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            routeGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            routeGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var nLocal = BuildRouteNodePill(UiFmt("conn.node_local_fmt", "本机 :{0}", "--"), out connNodeLocal, out connNodeLocalLabel);
            Grid.SetColumn(nLocal, 0);
            routeGrid.Children.Add(nLocal);

            var seg1 = BuildRouteConnector(out connLine1, out connRouteDot1);
            Grid.SetColumn(seg1, 1);
            routeGrid.Children.Add(seg1);

            TextBlock tunnelLbl;
            var nTunnel = BuildRouteNodePill(UiStr("conn.node_builtin_tunnel", "内置隧道"), out connNodeTunnel, out tunnelLbl);
            Grid.SetColumn(nTunnel, 2);
            routeGrid.Children.Add(nTunnel);

            var seg2 = BuildRouteConnector(out connLine2, out connRouteDot2);
            Grid.SetColumn(seg2, 3);
            routeGrid.Children.Add(seg2);

            TextBlock entryLbl;
            var nEntry = BuildRouteNodePill(UiStr("conn.node_public_entry", "公网入口"), out connNodeEntry, out entryLbl);
            Grid.SetColumn(nEntry, 4);
            routeGrid.Children.Add(nEntry);

            routeHost.Child = routeGrid;
            stack.Children.Add(routeHost);

            // Public URL row with mask + copy
            var urlRow = new Border
            {
                CornerRadius = new CornerRadius(10),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(11, 6, 6, 6),
                Margin = new Thickness(0, 0, 0, 10)
            };
            urlRow.SetResourceReference(Border.BackgroundProperty, "Inset");
            urlRow.SetResourceReference(Border.BorderBrushProperty, "Line");
            var urlDock = new DockPanel { LastChildFill = true };

            var urlBtns = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            connPublicUrlEyeBtn = new Button { Content = UiStr("conn.show", "显示"), FontSize = 11.5, MinHeight = 26, Padding = new Thickness(8, 2, 8, 2), Margin = new Thickness(4, 0, 4, 0) };
            SetDynamicStyle(connPublicUrlEyeBtn, "DsGhostButton");
            connPublicUrlEyeBtn.Click += delegate
            {
                connPublicUrlMasked = !connPublicUrlMasked;
                RefreshConnectionHomeUi();
            };
            connPublicUrlCopyBtn = new Button { Content = UiStr("conn.copy", "复制"), FontSize = 11.5, MinHeight = 26, Padding = new Thickness(10, 2, 10, 2) };
            SetDynamicStyle(connPublicUrlCopyBtn, "DsButtonBase");
            connPublicUrlCopyBtn.Click += delegate
            {
                string raw = ResolveCurrentPublicUrlRaw();
                if (!string.IsNullOrEmpty(raw))
                    CopyTextWithFlash(raw, connPublicUrlCopyBtn, UiStr("conn.copy", "复制"));
            };
            urlBtns.Children.Add(connPublicUrlEyeBtn);
            urlBtns.Children.Add(connPublicUrlCopyBtn);
            DockPanel.SetDock(urlBtns, Dock.Right);
            urlDock.Children.Add(urlBtns);

            connPublicUrlText = new TextBlock
            {
                Text = UiStr("conn.public_url_placeholder", "启动服务后生成公网入口"),
                FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New"),
                FontSize = 12,
                TextTrimming = TextTrimming.CharacterEllipsis,
                VerticalAlignment = VerticalAlignment.Center
            };
            connPublicUrlText.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            urlDock.Children.Add(connPublicUrlText);
            urlRow.Child = urlDock;
            stack.Children.Add(urlRow);

            // Footer summary + remote config link
            var footer = new DockPanel { LastChildFill = true };
            var cfgLink = new Button
            {
                Content = UiStr("conn.remote_config_link", "远程配置 >"),
                FontSize = 11.5,
                MinHeight = 24,
                Padding = new Thickness(8, 2, 4, 2)
            };
            SetDynamicStyle(cfgLink, "DsGhostButton");
            cfgLink.Click += delegate { NavigateUnifiedRoute("Settings", "Remote"); };
            DockPanel.SetDock(cfgLink, Dock.Right);
            footer.Children.Add(cfgLink);

            connRemoteFooterText = new TextBlock
            {
                Text = UiStr("conn.remote_footer_hint", "支持自有域名与 Tailscale Funnel 自动回退"),
                FontSize = 11.5,
                TextWrapping = TextWrapping.Wrap,
                VerticalAlignment = VerticalAlignment.Center
            };
            connRemoteFooterText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            footer.Children.Add(connRemoteFooterText);
            stack.Children.Add(footer);

            card.Child = stack;
            return card;
        }

        private Border BuildConnectionOAuthCard()
        {
            var card = NewDsCard(new Thickness(20, 18, 20, 18));
            var stack = new StackPanel();

            var hdr = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 12) };
            connOAuthRefreshBtn = new Button
            {
                Content = UiStr("inst.refresh", "刷新"),
                FontSize = 11.5,
                MinHeight = 28,
                Padding = new Thickness(12, 3, 12, 3)
            };
            SetDynamicStyle(connOAuthRefreshBtn, "DsButtonBase");
            connOAuthRefreshBtn.Click += delegate
            {
                try { RefreshCoordinationStatusAsync(); } catch { }
                RefreshConnectionOAuthClientsAsync(true);
                RefreshConnectionHomeUi();
            };
            DockPanel.SetDock(connOAuthRefreshBtn, Dock.Right);
            hdr.Children.Add(connOAuthRefreshBtn);

            var titleWrap = new WrapPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            var title = new TextBlock { Text = UiStr("conn.oauth_title", "OAuth 授权"), FontSize = 15, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 10, 0), VerticalAlignment = VerticalAlignment.Center };
            title.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            titleWrap.Children.Add(title);
            connOAuthCountdownBadge = NewPillBadge(UiStr("conn.oauth_idle", "空闲"), out connOAuthCountdownText);
            titleWrap.Children.Add(connOAuthCountdownBadge);
            hdr.Children.Add(titleWrap);
            stack.Children.Add(hdr);

            // Code box
            var codeRow = new Border
            {
                CornerRadius = new CornerRadius(10),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(12, 7, 6, 7),
                Margin = new Thickness(0, 0, 0, 8)
            };
            codeRow.SetResourceReference(Border.BackgroundProperty, "Inset");
            codeRow.SetResourceReference(Border.BorderBrushProperty, "Line");
            var codeDock = new DockPanel { LastChildFill = true };
            var codeBtns = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            connOAuthCodeEyeBtn = new Button { Content = UiStr("conn.show", "显示"), FontSize = 11.5, MinHeight = 26, Padding = new Thickness(8, 2, 8, 2), Margin = new Thickness(4, 0, 4, 0) };
            SetDynamicStyle(connOAuthCodeEyeBtn, "DsGhostButton");
            connOAuthCodeEyeBtn.Click += delegate
            {
                connOAuthCodeMasked = !connOAuthCodeMasked;
                RefreshConnectionHomeUi();
            };
            connOAuthCodeCopyBtn = new Button { Content = UiStr("conn.copy", "复制"), FontSize = 11.5, MinHeight = 26, Padding = new Thickness(10, 2, 10, 2) };
            SetDynamicStyle(connOAuthCodeCopyBtn, "DsButtonBase");
            connOAuthCodeCopyBtn.Click += delegate
            {
                if (!string.IsNullOrEmpty(oauthBarCodeValue))
                {
                    OnOAuthBarCopy(connOAuthCodeCopyBtn, new RoutedEventArgs());
                    FlashButtonText(connOAuthCodeCopyBtn, UiStr("conn.copied", "已复制"), UiStr("conn.copy", "复制"));
                }
            };
            codeBtns.Children.Add(connOAuthCodeEyeBtn);
            codeBtns.Children.Add(connOAuthCodeCopyBtn);
            DockPanel.SetDock(codeBtns, Dock.Right);
            codeDock.Children.Add(codeBtns);

            connOAuthCodeText = new TextBlock
            {
                Text = UiStr("conn.oauth_no_pending_code", "暂无待确认授权码"),
                FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New"),
                FontSize = 15,
                FontWeight = FontWeights.Bold,
                VerticalAlignment = VerticalAlignment.Center
            };
            connOAuthCodeText.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            codeDock.Children.Add(connOAuthCodeText);
            codeRow.Child = codeDock;
            stack.Children.Add(codeRow);

            // Inline approve/deny bar when a pending OAuth request arrives
            connOAuthPendingBar = new WrapPanel { Margin = new Thickness(0, 0, 0, 8), Visibility = Visibility.Collapsed };
            var approveBtn = new Button { Content = UiStr("conn.oauth_approve_btn", "批准并生成授权码"), FontSize = 12, MinHeight = 28, Padding = new Thickness(12, 3, 12, 3), Margin = new Thickness(0, 0, 8, 0) };
            SetDynamicStyle(approveBtn, "DsPrimaryButton");
            approveBtn.Click += delegate { OnOAuthBarApprove(approveBtn, new RoutedEventArgs()); };
            var denyBtn = new Button { Content = UiStr("conn.oauth_deny_btn", "拒绝"), FontSize = 12, MinHeight = 28, Padding = new Thickness(12, 3, 12, 3) };
            SetDynamicStyle(denyBtn, "DsButtonBase");
            denyBtn.Click += delegate { OnOAuthBarDeny(denyBtn, new RoutedEventArgs()); };
            connOAuthPendingBar.Children.Add(approveBtn);
            connOAuthPendingBar.Children.Add(denyBtn);
            stack.Children.Add(connOAuthPendingBar);

            // OAuth URL row
            var oauthUrlRow = new Border
            {
                CornerRadius = new CornerRadius(10),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(11, 5, 6, 5),
                Margin = new Thickness(0, 0, 0, 6)
            };
            oauthUrlRow.SetResourceReference(Border.BackgroundProperty, "Inset");
            oauthUrlRow.SetResourceReference(Border.BorderBrushProperty, "Line");
            var ouDock = new DockPanel { LastChildFill = true };
            var ouBtns = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            connOAuthUrlEyeBtn = new Button { Content = UiStr("conn.show", "显示"), FontSize = 11.5, MinHeight = 24, Padding = new Thickness(8, 1, 8, 1), Margin = new Thickness(4, 0, 4, 0) };
            SetDynamicStyle(connOAuthUrlEyeBtn, "DsGhostButton");
            connOAuthUrlEyeBtn.Click += delegate
            {
                connOAuthUrlMasked = !connOAuthUrlMasked;
                RefreshConnectionHomeUi();
            };
            connOAuthUrlCopyBtn = new Button { Content = UiStr("conn.copy", "复制"), FontSize = 11.5, MinHeight = 24, Padding = new Thickness(10, 1, 10, 1) };
            SetDynamicStyle(connOAuthUrlCopyBtn, "DsButtonBase");
            connOAuthUrlCopyBtn.Click += delegate
            {
                string ou = ResolveCurrentOAuthUrlRaw();
                if (!string.IsNullOrEmpty(ou))
                    CopyTextWithFlash(ou, connOAuthUrlCopyBtn, UiStr("conn.copy", "复制"));
            };
            ouBtns.Children.Add(connOAuthUrlEyeBtn);
            ouBtns.Children.Add(connOAuthUrlCopyBtn);
            DockPanel.SetDock(ouBtns, Dock.Right);
            ouDock.Children.Add(ouBtns);

            connOAuthUrlText = new TextBlock
            {
                Text = UiStr("conn.oauth_url_placeholder", "启动公网入口后生成 OAuth 链接"),
                FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New"),
                FontSize = 12,
                TextTrimming = TextTrimming.CharacterEllipsis,
                VerticalAlignment = VerticalAlignment.Center
            };
            connOAuthUrlText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            ouDock.Children.Add(connOAuthUrlText);
            oauthUrlRow.Child = ouDock;
            stack.Children.Add(oauthUrlRow);

            var hint = new TextBlock { Text = UiStr("conn.oauth_hint", "在客户端填入授权码完成连接"), FontSize = 11.5, Margin = new Thickness(0, 0, 0, 10) };
            hint.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            stack.Children.Add(hint);

            // Authorized clients chips
            var authRow = new DockPanel { LastChildFill = true };
            var authLabel = new TextBlock { Text = UiStr("conn.oauth_authorized_label", "已授权："), FontSize = 12, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 4, 0) };
            authLabel.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            DockPanel.SetDock(authLabel, Dock.Left);
            authRow.Children.Add(authLabel);

            connOAuthClientsWrap = new WrapPanel { VerticalAlignment = VerticalAlignment.Center };
            connOAuthClientsEmpty = new TextBlock { Text = UiStr("conn.oauth_no_clients", "暂无已授权客户端"), FontSize = 11.5, VerticalAlignment = VerticalAlignment.Center };
            connOAuthClientsEmpty.SetResourceReference(TextBlock.ForegroundProperty, "Faint");
            connOAuthClientsWrap.Children.Add(connOAuthClientsEmpty);
            authRow.Children.Add(connOAuthClientsWrap);
            stack.Children.Add(authRow);

            card.Child = stack;
            return card;
        }

        private Border BuildConnectionPluginCard()
        {
            var card = NewDsCard(new Thickness(20, 18, 20, 18));
            var stack = new StackPanel();

            var hdr = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 10) };
            connPluginVersionText = new TextBlock { Text = ReadLocalExtensionVersion(), FontSize = 11.5, VerticalAlignment = VerticalAlignment.Center };
            connPluginVersionText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            DockPanel.SetDock(connPluginVersionText, Dock.Right);
            hdr.Children.Add(connPluginVersionText);

            var titleWrap = new WrapPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            var title = new TextBlock { Text = UiStr("conn.plugin_title", "浏览器插件"), FontSize = 15, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 10, 0), VerticalAlignment = VerticalAlignment.Center };
            title.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            titleWrap.Children.Add(title);
            connPluginStatusBadge = NewPillBadge(UiStr("conn.disconnected", "未连接"), out connPluginStatusText);
            titleWrap.Children.Add(connPluginStatusBadge);
            hdr.Children.Add(titleWrap);
            stack.Children.Add(hdr);

            var summaryBtn = new Button
            {
                HorizontalContentAlignment = HorizontalAlignment.Left,
                MinHeight = 32,
                Padding = new Thickness(10, 5, 10, 5),
                Margin = new Thickness(0, 0, 0, 12)
            };
            SetDynamicStyle(summaryBtn, "DsGhostButton");
            connPluginSummaryText = new TextBlock
            {
                Text = UiFmt("conn.plugin_summary_fmt", "{0} · 白名单 {1} 个域名", UiStr("conn.plugin_bridge_unready", "桥接未就绪"), 0),
                FontSize = 12
            };
            connPluginSummaryText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            summaryBtn.Content = connPluginSummaryText;
            summaryBtn.Click += delegate { NavigateUnifiedRoute("Plugin", "Tabs"); };
            var summaryBox = new Border
            {
                CornerRadius = new CornerRadius(9),
                Child = summaryBtn,
                Margin = new Thickness(0, 0, 0, 12)
            };
            summaryBox.SetResourceReference(Border.BackgroundProperty, "Inset");
            stack.Children.Add(summaryBox);

            var switchDock = new DockPanel { LastChildFill = true };
            connPluginFullToggle = new CheckBox
            {
                VerticalAlignment = VerticalAlignment.Center,
                Content = null
            };
            SetDynamicStyle(connPluginFullToggle, "DsToggleSwitch");
            AutomationProperties.SetName(connPluginFullToggle, UiStr("conn.plugin_full_toggle", "完全模式开关"));
            connPluginFullToggle.Click += delegate
            {
                if (connSyncingPluginToggle) return;
                HandleUnifiedPluginFullToggle(connPluginFullToggle.IsChecked == true);
            };
            DockPanel.SetDock(connPluginFullToggle, Dock.Right);
            switchDock.Children.Add(connPluginFullToggle);

            var switchText = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            var stTitle = new TextBlock { Text = UiStr("conn.plugin_full_toggle", "完全模式开关"), FontSize = 13, FontWeight = FontWeights.SemiBold };
            stTitle.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            var stDesc = new TextBlock { Text = UiStr("conn.plugin_full_desc", "完全访问下允许插件"), FontSize = 11.5, Margin = new Thickness(0, 2, 0, 0) };
            stDesc.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            switchText.Children.Add(stTitle);
            switchText.Children.Add(stDesc);
            switchDock.Children.Add(switchText);
            stack.Children.Add(switchDock);

            card.Child = stack;
            return card;
        }

        private Border BuildConnectionInstancesCard()
        {
            var card = NewDsCard(new Thickness(20, 18, 20, 18));
            var stack = new StackPanel();

            var hdr = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 12) };
            connQuickGroupBtn = new Button
            {
                Content = UiStr("conn.quick_group", "一键拉群"),
                FontSize = 12,
                MinHeight = 30,
                Padding = new Thickness(14, 4, 14, 4)
            };
            SetDynamicStyle(connQuickGroupBtn, "DsPrimaryButton");
            connQuickGroupBtn.Click += delegate
            {
                NavigateUnifiedRoute("GroupChat", null);
                try { OpenGroupChatCreateDialog(); } catch { }
            };
            RegisterUnifiedName("ConnQuickGroupButton", connQuickGroupBtn);
            DockPanel.SetDock(connQuickGroupBtn, Dock.Right);
            hdr.Children.Add(connQuickGroupBtn);

            var titleWrap = new WrapPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            var title = new TextBlock { Text = UiStr("conn.instances_title", "已连接 Agent 实例"), FontSize = 15, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center };
            title.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            titleWrap.Children.Add(title);
            var countBadge = NewPillBadge("0", out connInstancesCountText);
            titleWrap.Children.Add(countBadge);
            hdr.Children.Add(titleWrap);
            stack.Children.Add(hdr);

            connInstancesGrid = new UniformGrid { Columns = 2 };
            stack.Children.Add(connInstancesGrid);

            card.Child = stack;
            return card;
        }

        private Border NewDsCard(Thickness padding)
        {
            var card = new Border
            {
                CornerRadius = new CornerRadius(16),
                BorderThickness = new Thickness(1),
                Padding = padding
            };
            card.SetResourceReference(Border.BackgroundProperty, "CardBg");
            card.SetResourceReference(Border.BorderBrushProperty, "CardBorder");
            return card;
        }

        private Border NewPillBadge(string text, out TextBlock label)
        {
            label = new TextBlock { Text = text, FontSize = 11.5, FontWeight = FontWeights.SemiBold, VerticalAlignment = VerticalAlignment.Center };
            label.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            var pill = new Border
            {
                CornerRadius = new CornerRadius(10),
                Padding = new Thickness(8, 2, 8, 2),
                BorderThickness = new Thickness(1),
                VerticalAlignment = VerticalAlignment.Center,
                Child = label
            };
            pill.SetResourceReference(Border.BackgroundProperty, "Inset");
            pill.SetResourceReference(Border.BorderBrushProperty, "Line");
            return pill;
        }

        private Border BuildRouteNodePill(string label, out Ellipse dot, out TextBlock labelTb)
        {
            dot = new Ellipse { Width = 7, Height = 7, Margin = new Thickness(0, 0, 6, 0), VerticalAlignment = VerticalAlignment.Center };
            dot.SetResourceReference(Shape.FillProperty, "Faint");
            labelTb = new TextBlock { Text = label, FontSize = 11.5, FontWeight = FontWeights.SemiBold, VerticalAlignment = VerticalAlignment.Center };
            labelTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            var row = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            row.Children.Add(dot);
            row.Children.Add(labelTb);
            var b = new Border
            {
                CornerRadius = new CornerRadius(9),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(10, 6, 10, 6),
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center,
                Child = row
            };
            b.SetResourceReference(Border.BackgroundProperty, "CardBg");
            b.SetResourceReference(Border.BorderBrushProperty, "Line");
            return b;
        }

        private Grid BuildRouteConnector(out Line line, out Ellipse pulseDot)
        {
            var g = new Grid { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(4, 0, 4, 0), Height = 16 };
            line = new Line
            {
                X1 = 0,
                X2 = 1,
                Y1 = 8,
                Y2 = 8,
                Stretch = Stretch.Fill,
                StrokeThickness = 2,
                VerticalAlignment = VerticalAlignment.Center
            };
            line.SetResourceReference(Shape.StrokeProperty, "LineStrong");
            pulseDot = new Ellipse
            {
                Width = 8,
                Height = 8,
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };
            pulseDot.SetResourceReference(Shape.FillProperty, "Faint");
            g.Children.Add(line);
            g.Children.Add(pulseDot);
            return g;
        }

        private void TrySwitchConnectionMode(string mode)
        {
            try
            {
                bool switching = (string.Equals(mode, "full", StringComparison.Ordinal) && !FullAccess)
                    || (string.Equals(mode, "safe", StringComparison.Ordinal) && FullAccess);
                if (switching && cachedWebMcpActiveCount > 0)
                {
                    var warn = MessageBox.Show(
                        window,
                        UiStr("webmcp.mode_switch.warn_web_tokens", "切换运行模式后，已授权的网页成员需要重新授权才能恢复收发，它们的群成员身份会保留。是否继续？"),
                        UiStr("webmcp.conn.card_title", "网页版 AI 接入群聊引导（实验）"),
                        MessageBoxButton.YesNo,
                        MessageBoxImage.Warning);
                    if (warn != MessageBoxResult.Yes) return;
                }
                if (string.Equals(mode, "full", StringComparison.Ordinal) && !FullAccess)
                    SelectMode(ConsoleModeStore.FullAccessMode);
                else if (string.Equals(mode, "safe", StringComparison.Ordinal) && FullAccess)
                    SelectMode(ConsoleModeStore.SafeMode);
                RefreshConnectionHomeUi();
                RefreshConnectionWebMcpGuideUi();
            }
            catch { }
        }

        private async void HandleUnifiedRestartServiceAsync()
        {
            if (connRestartInProgress || closing) return;
            connRestartInProgress = true;
            if (connRestartBtn != null) connRestartBtn.IsEnabled = false;
            try
            {
                if (FullAccess)
                {
                    if (fullAccess != null && fullAccess.IsRunning)
                        await fullAccess.StopAsync();
                    if (!closing && fullAccess != null && fullAccess.CanStartEnvironment)
                        fullAccess.Start(fullAccess.PortProbeTimedOut);
                }
                else
                {
                    if (runtime != null && runtime.Mode != LauncherMode.Idle && runtime.Mode != LauncherMode.Faulted)
                        await runtime.StopAsync();
                    if (!closing && action != null)
                        ToggleConnection(action, new RoutedEventArgs());
                }
            }
            catch { }
            finally
            {
                connRestartInProgress = false;
                RefreshConnectionHomeUi();
            }
        }

        private string ResolveEndpointFromConfigFile()
        {
            try
            {
                string[] dirs = new string[]
                {
                    runtime != null ? runtime.Root : null,
                    AppPaths.GetUserDataDir()
                };
                for (int i = 0; i < dirs.Length; i++)
                {
                    if (string.IsNullOrEmpty(dirs[i])) continue;
                    string epPath = System.IO.Path.Combine(dirs[i], "mcp-endpoint.json");
                    if (!File.Exists(epPath)) continue;
                    var dict = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(epPath)) as Dictionary<string, object>;
                    if (dict == null) continue;
                    string host = GroupChatJsonStr(dict, "bind_host", "127.0.0.1");
                    long port = JsonLong(dict, "bind_port");
                    string path = GroupChatJsonStr(dict, "path", "/mcp");
                    if (string.IsNullOrEmpty(path)) path = "/mcp";
                    if (!path.StartsWith("/", StringComparison.Ordinal)) path = "/" + path;
                    if (!string.IsNullOrEmpty(host) && port > 0 && port <= 65535)
                        return "http://" + host + ":" + port.ToString(CultureInfo.InvariantCulture) + path;
                }
            }
            catch { }
            return null;
        }

        private string ResolveCurrentLocalUrlRaw()
        {
            try
            {
                var localTb = Find<TextBlock>("LocalAddress");
                if (localTb != null && !string.IsNullOrEmpty(localTb.Text) && localTb.Text.IndexOf(':') >= 0)
                    return localTb.Text;
                if (fullAccess != null && !string.IsNullOrEmpty(fullAccess.LocalAddress) && fullAccess.LocalAddress.IndexOf(':') >= 0)
                    return fullAccess.LocalAddress;
                string fromCfg = ResolveEndpointFromConfigFile();
                if (!string.IsNullOrEmpty(fromCfg))
                    return fromCfg;
            }
            catch { }
            return "http://127.0.0.1:--/mcp";
        }

        private string ResolveCurrentPublicUrlRaw()
        {
            try
            {
                if (CustomDomainActive)
                    return customDomainConfig.url;
                if (FullAccess)
                {
                    if (!string.IsNullOrEmpty(fullAccessPublicAddress))
                        return fullAccessPublicAddress;
                    if (fullAccess != null && !string.IsNullOrEmpty(fullAccess.TunnelPublicUrl))
                        return fullAccess.TunnelPublicUrl;
                    if (runtime != null)
                    {
                        try
                        {
                            string u = runtime.ReadPublicUrl();
                            if (!string.IsNullOrEmpty(u)) return u;
                        }
                        catch { }
                    }
                }
                else if (runtime != null)
                {
                    if (!string.IsNullOrEmpty(runtime.FallbackUrl) && runtime.Reason == "fallback-online")
                        return runtime.FallbackUrl;
                    string u = runtime.ReadPublicUrl();
                    if (!string.IsNullOrEmpty(u)) return u;
                }
            }
            catch { }
            return "";
        }

        private string ResolveCurrentOAuthUrlRaw()
        {
            string pub = ResolveCurrentPublicUrlRaw();
            if (string.IsNullOrEmpty(pub)) return "";
            string trimmed = pub.TrimEnd('/');
            if (trimmed.EndsWith("/mcp", StringComparison.OrdinalIgnoreCase))
                return trimmed.Substring(0, trimmed.Length - 4) + "/oauth";
            return trimmed + "/oauth";
        }

        private static string MaskUrlDisplay(string rawUrl)
        {
            if (string.IsNullOrEmpty(rawUrl)) return "";
            Uri uri;
            if (!Uri.TryCreate(rawUrl, UriKind.Absolute, out uri))
                return "https://••••••••";
            string host = uri.Host;
            int dot = host.IndexOf('.');
            string maskedHost = dot > 0 ? "••••••••" + host.Substring(dot) : "••••••••";
            return uri.Scheme + "://" + maskedHost + uri.PathAndQuery;
        }

        private void CopyTextWithFlash(string text, Button btn, string restoreLabel)
        {
            if (string.IsNullOrEmpty(text)) return;
            try
            {
                SetPrivateClipboardText(text);
                FlashButtonText(btn, UiStr("conn.copied", "已复制"), restoreLabel);
            }
            catch { }
        }

        private void FlashButtonText(Button btn, string tempLabel, string restoreLabel)
        {
            if (btn == null) return;
            btn.Content = tempLabel;
            var timer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(1.8) };
            timer.Tick += delegate
            {
                timer.Stop();
                if (btn != null) btn.Content = restoreLabel;
            };
            timer.Start();
        }

        private void SetBadgeTone(Border badge, TextBlock label, string bgKey, string borderKey, string fgKey)
        {
            if (badge == null || label == null) return;
            badge.SetResourceReference(Border.BackgroundProperty, bgKey);
            badge.SetResourceReference(Border.BorderBrushProperty, borderKey);
            label.SetResourceReference(TextBlock.ForegroundProperty, fgKey);
        }

        private string ReadLocalExtensionVersion()
        {
            if (!string.IsNullOrEmpty(connCachedExtensionVersion)) return connCachedExtensionVersion;
            try
            {
                string root = runtime != null ? runtime.Root : null;
                if (!string.IsNullOrEmpty(root))
                {
                    string mf = System.IO.Path.Combine(root, "extension", "manifest.json");
                    if (File.Exists(mf))
                    {
                        var dict = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(mf)) as Dictionary<string, object>;
                        if (dict != null && dict.ContainsKey("version"))
                        {
                            connCachedExtensionVersion = UiFmt("conn.plugin_ext_version_fmt", "Chrome 扩展 v{0}", Convert.ToString(dict["version"], CultureInfo.InvariantCulture));
                            return connCachedExtensionVersion;
                        }
                    }
                }
            }
            catch { }
            return UiStr("conn.plugin_ext_default", "Chrome 扩展");
        }

        private int CountConfiguredTabDomains()
        {
            try
            {
                var sitesTb = Find<TextBox>("TabSites");
                if (sitesTb == null || string.IsNullOrEmpty(sitesTb.Text)) return 0;
                int count = 0;
                string[] lines = sitesTb.Text.Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
                for (int i = 0; i < lines.Length; i++)
                {
                    string trimmed = lines[i].Trim();
                    if (trimmed.Length > 0 && !trimmed.StartsWith("#", StringComparison.Ordinal))
                        count++;
                }
                return count;
            }
            catch { return 0; }
        }

        private void RefreshConnectionHomeUi()
        {
            if (unifiedConnectionHome == null) return;

            bool full = FullAccess;
            bool running = full
                ? (fullAccess != null && fullAccess.IsRunning)
                : (runtime != null && (runtime.Mode == LauncherMode.Online || runtime.Mode == LauncherMode.Connecting || runtime.Mode == LauncherMode.Reconnecting || runtime.Mode == LauncherMode.Starting));

            // 1. Hero card
            var heroState = Find<TextBlock>("HeroState");
            string stateLabel = heroState != null && !string.IsNullOrEmpty(heroState.Text) ? heroState.Text : UiStr("tray.not_running", "未运行");
            if (connHeroStateText != null) connHeroStateText.Text = UiStr("conn.mcp_service_prefix", "MCP 服务") + stateLabel;
            if (connHeroDot != null)
            {
                string dotKey = running ? "StatusOk" : "Faint";
                connHeroDot.SetResourceReference(Shape.FillProperty, dotKey);
                DesignSystem.UpdateDotBreathing(connHeroDot, running && (full ? (fullAccess != null && fullAccess.Mode != FullAccessMode.Running) : (runtime != null && runtime.Mode != LauncherMode.Online)));
            }
            if (connHeroModeText != null && connHeroModePill != null)
            {
                connHeroModeText.Text = full ? UiStr("mode.full", "完全访问") : UiStr("mode.safe", "安全日常");
                SetBadgeTone(connHeroModePill, connHeroModeText,
                    full ? "StatusWarnBg" : "StatusOkBg",
                    full ? "StatusWarnBorder" : "StatusOkBorder",
                    full ? "StatusWarnInk" : "StatusOkInk");
            }
            if (connSafeModeBtn != null && connFullModeBtn != null)
            {
                SetDynamicStyle(connSafeModeBtn, !full ? "DsPrimaryButton" : "DsGhostButton");
                SetDynamicStyle(connFullModeBtn, full ? "DsDangerButton" : "DsGhostButton");
                connSafeModeBtn.BorderThickness = new Thickness(!full ? 1 : 0);
                connFullModeBtn.BorderThickness = new Thickness(full ? 1 : 0);
            }

            string localUrl = ResolveCurrentLocalUrlRaw();
            if (connLocalUrlText != null) connLocalUrlText.Text = localUrl;
            string portPart = "--";
            string parseUrl = (localUrl.IndexOf("://", StringComparison.Ordinal) >= 0) ? localUrl : ("http://" + localUrl);
            Uri localUri;
            if (Uri.TryCreate(parseUrl, UriKind.Absolute, out localUri) && localUri.Port > 0)
                portPart = localUri.Port.ToString(CultureInfo.InvariantCulture);
            if (connPortStatusText != null)
                connPortStatusText.Text = running
                    ? UiFmt("conn.port_listening_fmt", "端口 {0} · 监听正常", portPart)
                    : UiFmt("conn.port_not_listening_fmt", "端口 {0} · 未监听", portPart);
            if (connNodeLocalLabel != null)
                connNodeLocalLabel.Text = UiFmt("conn.node_local_fmt", "本机 :{0}", portPart);

            if (connHeroAlertBanner != null && connHeroAlertText != null)
            {
                var modeStatusTb = Find<TextBlock>("ModeStatus");
                var heroExplainTb = Find<TextBlock>("HeroExplain");
                string modeMsg = (modeStatusTb != null && !string.IsNullOrEmpty(modeStatusTb.Text)) ? modeStatusTb.Text.Trim() : "";
                string explainMsg = (heroExplainTb != null && !string.IsNullOrEmpty(heroExplainTb.Text)) ? heroExplainTb.Text.Trim() : "";
                string failureReason = full
                    ? (fullAccess != null ? (fullAccess.Reason ?? "") : "")
                    : (runtime != null ? (runtime.Reason ?? "") : "");
                bool isHotkeyFault = string.Equals(failureReason, "emergency-hotkey-unavailable", StringComparison.OrdinalIgnoreCase);
                string alertText = "";
                if (!string.IsNullOrEmpty(modeMsg))
                    alertText = modeMsg;
                else if (!running && (isHotkeyFault || !string.IsNullOrEmpty(explainMsg)))
                    alertText = explainMsg;
                if (!string.IsNullOrEmpty(alertText))
                {
                    connHeroAlertText.Text = alertText;
                    connHeroAlertBanner.Visibility = Visibility.Visible;
                    if (connHeroSettingsBtn != null)
                        connHeroSettingsBtn.Visibility = isHotkeyFault ? Visibility.Visible : Visibility.Collapsed;
                }
                else
                {
                    connHeroAlertBanner.Visibility = Visibility.Collapsed;
                    if (connHeroSettingsBtn != null)
                        connHeroSettingsBtn.Visibility = Visibility.Collapsed;
                }
            }

            var actLbl = Find<TextBlock>("ActionLabel");
            if (connActionLabel != null && actLbl != null && !string.IsNullOrEmpty(actLbl.Text))
                connActionLabel.Text = actLbl.Text;
            if (connActionBtn != null)
                connActionBtn.IsEnabled = action != null && action.IsEnabled;
            if (connRestartBtn != null)
                connRestartBtn.IsEnabled = running && !connRestartInProgress && !closing;

            // 2. Remote card (Optimization 3: use structured tunnel/launcher state rather than localized text matching)
            var tunnelLbl = Find<TextBlock>("BarTunnelValue");
            var barLocalDot = Find<Ellipse>("BarLocalDot");
            var barTunnelDot = Find<Ellipse>("BarTunnelDot");
            var barEntryDot = Find<Ellipse>("BarEntryDot");
            string tunnelText = tunnelLbl != null && !string.IsNullOrEmpty(tunnelLbl.Text) ? tunnelLbl.Text : UiStr("conn.disconnected", "未连接");
            bool tunnelOk = false;
            bool tunnelBusy = false;
            if (full)
            {
                if (CustomDomainActive)
                {
                    tunnelOk = customDomainProbe != null && customDomainProbe.TunnelConnected;
                    tunnelBusy = customDomainProbeInProgress != 0;
                }
                else
                {
                    tunnelOk = fullAccessTunnelStatus == FullAccessTunnelState.Connected;
                    tunnelBusy = fullAccessTunnelStatus == FullAccessTunnelState.Checking ||
                                 fullAccessTunnelStatus == FullAccessTunnelState.Reconnecting;
                }
            }
            else if (tailscaleExtensionActive)
            {
                tunnelOk = true;
            }
            else if (customDomainConfig != null && customDomainConfig.enabled && !string.IsNullOrEmpty(customDomainConfig.url))
            {
                tunnelOk = customDomainProbe != null && customDomainProbe.TunnelConnected;
                tunnelBusy = customDomainProbeInProgress != 0;
            }
            else if (runtime != null)
            {
                tunnelOk = runtime.Mode == LauncherMode.Online;
                tunnelBusy = runtime.Mode == LauncherMode.Starting ||
                             runtime.Mode == LauncherMode.Connecting ||
                             runtime.Mode == LauncherMode.Reconnecting;
            }

            if (connRemoteStatusBadge != null && connRemoteStatusText != null)
            {
                connRemoteStatusText.Text = tunnelOk
                    ? UiStr("conn.tunnel_connected", "隧道已连")
                    : (tunnelBusy ? UiStr("conn.connecting", "连接中") : tunnelText);
                SetBadgeTone(connRemoteStatusBadge, connRemoteStatusText,
                    tunnelOk ? "StatusOkBg" : (tunnelBusy ? "StatusInfoBg" : "Inset"),
                    tunnelOk ? "StatusOkBorder" : (tunnelBusy ? "StatusInfoBorder" : "Line"),
                    tunnelOk ? "StatusOkInk" : (tunnelBusy ? "StatusInfoInk" : "Muted"));
            }
            if (connRemoteModeBadge != null && connRemoteModeText != null)
            {
                string modeName = tailscaleExtensionActive
                    ? "Tailscale Funnel"
                    : (customDomainConfig != null && customDomainConfig.enabled && !string.IsNullOrEmpty(customDomainConfig.url)
                        ? UiStr("conn.mode_custom_domain", "自有域名")
                        : UiStr("conn.mode_standard_tunnel", "标准隧道"));
                connRemoteModeText.Text = modeName;
            }
            if (connNodeLocal != null && barLocalDot != null) connNodeLocal.Fill = barLocalDot.Fill;
            if (connNodeTunnel != null && barTunnelDot != null) connNodeTunnel.Fill = barTunnelDot.Fill;
            if (connNodeEntry != null && barEntryDot != null) connNodeEntry.Fill = barEntryDot.Fill;
            if (connLine1 != null) connLine1.SetResourceReference(Shape.StrokeProperty, tunnelOk ? "StatusOk" : "LineStrong");
            if (connLine2 != null) connLine2.SetResourceReference(Shape.StrokeProperty, tunnelOk ? "StatusOk" : "LineStrong");
            if (connRouteDot1 != null)
            {
                connRouteDot1.SetResourceReference(Shape.FillProperty, tunnelOk ? "StatusOk" : (tunnelBusy ? "StatusInfo" : "Faint"));
                DesignSystem.UpdateDotBreathing(connRouteDot1, tunnelOk || tunnelBusy);
            }
            if (connRouteDot2 != null)
            {
                connRouteDot2.SetResourceReference(Shape.FillProperty, tunnelOk ? "StatusOk" : (tunnelBusy ? "StatusInfo" : "Faint"));
                DesignSystem.UpdateDotBreathing(connRouteDot2, tunnelOk || tunnelBusy);
            }

            string pubRaw = ResolveCurrentPublicUrlRaw();
            if (connPublicUrlText != null)
                connPublicUrlText.Text = string.IsNullOrEmpty(pubRaw) ? UiStr("conn.public_url_placeholder", "启动服务后生成公网入口") : (connPublicUrlMasked ? MaskUrlDisplay(pubRaw) : pubRaw);
            if (connPublicUrlEyeBtn != null)
                connPublicUrlEyeBtn.Content = connPublicUrlMasked ? UiStr("conn.show", "显示") : UiStr("conn.hide", "隐藏");
            if (connPublicUrlCopyBtn != null)
                connPublicUrlCopyBtn.IsEnabled = !string.IsNullOrEmpty(pubRaw);

            // 3. OAuth card
            long remaining = oauthBarExpiresAt > 0 ? (oauthBarExpiresAt - NowEpoch()) : 0;
            bool hasPending = !string.IsNullOrEmpty(oauthBarRequestId) && remaining > 0;
            if (connOAuthCountdownBadge != null && connOAuthCountdownText != null)
            {
                if (hasPending)
                {
                    long mins = remaining / 60;
                    long secs = remaining % 60;
                    connOAuthCountdownText.Text = UiFmt("conn.oauth_remaining_fmt", "剩余 {0}:{1}",
                        mins.ToString("00", CultureInfo.InvariantCulture),
                        secs.ToString("00", CultureInfo.InvariantCulture));
                    SetBadgeTone(connOAuthCountdownBadge, connOAuthCountdownText, "StatusOkBg", "StatusOkBorder", "StatusOkInk");
                }
                else
                {
                    connOAuthCountdownText.Text = UiStr("conn.oauth_idle", "空闲");
                    SetBadgeTone(connOAuthCountdownBadge, connOAuthCountdownText, "Inset", "Line", "Muted");
                }
            }
            if (connOAuthCodeText != null)
            {
                if (!string.IsNullOrEmpty(oauthBarCodeValue))
                    connOAuthCodeText.Text = connOAuthCodeMasked ? "••••••" : oauthBarCodeValue;
                else
                    connOAuthCodeText.Text = hasPending
                        ? UiStr("conn.oauth_waiting_approval", "等待批准生成授权码")
                        : UiStr("conn.oauth_no_pending_code", "暂无待确认授权码");
            }
            if (connOAuthCodeEyeBtn != null) connOAuthCodeEyeBtn.Content = connOAuthCodeMasked ? UiStr("conn.show", "显示") : UiStr("conn.hide", "隐藏");
            if (connOAuthCodeCopyBtn != null) connOAuthCodeCopyBtn.IsEnabled = !string.IsNullOrEmpty(oauthBarCodeValue);
            if (connOAuthPendingBar != null)
                connOAuthPendingBar.Visibility = (oauthBarPendingSnapshot != null && !oauthBarIdle && hasPending) ? Visibility.Visible : Visibility.Collapsed;

            string oauthUrlRaw = ResolveCurrentOAuthUrlRaw();
            if (connOAuthUrlText != null)
                connOAuthUrlText.Text = string.IsNullOrEmpty(oauthUrlRaw) ? UiStr("conn.oauth_url_placeholder", "启动公网入口后生成 OAuth 链接") : (connOAuthUrlMasked ? MaskUrlDisplay(oauthUrlRaw) : oauthUrlRaw);
            RefreshConnectionWebMcpGuideUi();
            if (connOAuthUrlEyeBtn != null) connOAuthUrlEyeBtn.Content = connOAuthUrlMasked ? UiStr("conn.show", "显示") : UiStr("conn.hide", "隐藏");
            if (connOAuthUrlCopyBtn != null) connOAuthUrlCopyBtn.IsEnabled = !string.IsNullOrEmpty(oauthUrlRaw);

            RenderConnectionOAuthClientChips();

            // 4. Browser Plugin card
            bool pluginConnected = tabChecks != null && string.Equals(Convert.ToString(tabChecks.ContainsKey("extension_status") ? tabChecks["extension_status"] : ""), "connected", StringComparison.OrdinalIgnoreCase);
            if (connPluginStatusBadge != null && connPluginStatusText != null)
            {
                connPluginStatusText.Text = pluginConnected ? UiStr("conn.connected", "已连接") : UiStr("conn.disconnected", "未连接");
                SetBadgeTone(connPluginStatusBadge, connPluginStatusText,
                    pluginConnected ? "StatusOkBg" : "Inset",
                    pluginConnected ? "StatusOkBorder" : "Line",
                    pluginConnected ? "StatusOkInk" : "Muted");
            }
            if (connPluginVersionText != null) connPluginVersionText.Text = ReadLocalExtensionVersion();
            int domainCount = CountConfiguredTabDomains();
            if (connPluginSummaryText != null)
                connPluginSummaryText.Text = UiFmt("conn.plugin_summary_fmt", "{0} · 白名单 {1} 个域名",
                    pluginConnected ? UiStr("conn.plugin_bridge_ready", "桥接正常") : UiStr("conn.plugin_bridge_unready", "桥接未就绪"),
                    domainCount);
            if (connPluginFullToggle != null)
            {
                if (runtime != null && tabSiteDraft != null && !updatingTabStatusUi && tabChecks == null && !tabBusy && !tabAutoReadRequested)
                {
                    tabAutoReadRequested = true;
                    try { LoadTabs("read"); } catch { }
                }
                connSyncingPluginToggle = true;
                try
                {
                    connPluginFullToggle.IsChecked = TabFlag(tabChecks, "full_access_enabled");
                    connPluginFullToggle.IsEnabled = CanToggleUnifiedPluginFullAccess();
                    connPluginFullToggle.ToolTip = FullAccess
                        ? null
                        : UiStr("conn.plugin_full_need_full_mode", "请先切换至完全访问模式后再开启");
                }
                finally { connSyncingPluginToggle = false; }
            }

            // 5. Connected Agent Instances card
            RenderConnectionInstancePills();
        }

        private void RefreshConnectionOAuthClientsAsync(bool force)
        {
            if (closing || connOAuthClientsFetchBusy) return;
            if (!force && (DateTime.UtcNow - connOAuthClientsLastFetchUtc).TotalSeconds < 10) return;
            connOAuthClientsFetchBusy = true;
            connOAuthClientsLastFetchUtc = DateTime.UtcNow;

            Task.Run(delegate
            {
                Dictionary<string, object> data = null;
                try { data = OAuthClientsAdminRequest("GET", "/_hub/admin/oauth/clients", null); }
                catch { }
                try
                {
                    window.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                    {
                        connOAuthClientsFetchBusy = false;
                        if (closing) return;
                        if (data != null && JsonBool(data, "ok"))
                        {
                            var list = new List<Dictionary<string, object>>();
                            object arrObj;
                            var items = data.TryGetValue("clients", out arrObj) ? arrObj as object[] : null;
                            if (items != null)
                            {
                                foreach (var o in items)
                                {
                                    var d = o as Dictionary<string, object>;
                                    if (d != null) list.Add(d);
                                }
                            }
                            connCachedOAuthClients = list;
                        }
                        RenderConnectionOAuthClientChips();
                    }));
                }
                catch { connOAuthClientsFetchBusy = false; }
            });
        }

        private void RenderConnectionOAuthClientChips()
        {
            if (connOAuthClientsWrap == null) return;
            var csb = new System.Text.StringBuilder(128);
            csb.Append(I18n.CurrentLocale ?? "").Append('|')
               .Append(DesktopTheme.SkinId ?? "").Append('|')
               .Append(DesktopTheme.Effective ?? "").Append('|');
            if (connCachedOAuthClients != null)
            {
                int clim = Math.Min(connCachedOAuthClients.Count, 6);
                csb.Append(connCachedOAuthClients.Count).Append(':');
                for (int i = 0; i < clim; i++)
                {
                    var it = connCachedOAuthClients[i];
                    csb.Append(JsonString(it, "client_id") ?? "").Append(',')
                       .Append(JsonString(it, "client_name") ?? "").Append(';');
                }
            }
            string csig = csb.ToString();
            if (string.Equals(csig, lastConnOAuthClientsSig, StringComparison.Ordinal))
                return;
            lastConnOAuthClientsSig = csig;
            connOAuthClientsWrap.Children.Clear();
            if (connCachedOAuthClients == null || connCachedOAuthClients.Count == 0)
            {
                if (connOAuthClientsEmpty != null) connOAuthClientsWrap.Children.Add(connOAuthClientsEmpty);
                return;
            }
            int limit = Math.Min(connCachedOAuthClients.Count, 6);
            for (int i = 0; i < limit; i++)
            {
                var item = connCachedOAuthClients[i];
                string cid = JsonString(item, "client_id") ?? "";
                string cname = JsonString(item, "client_name") ?? cid;
                if (string.IsNullOrEmpty(cname)) cname = "Client";

                var chip = new Border
                {
                    CornerRadius = new CornerRadius(12),
                    BorderThickness = new Thickness(1),
                    Padding = new Thickness(8, 2, 6, 2),
                    Margin = new Thickness(0, 0, 6, 4)
                };
                chip.SetResourceReference(Border.BackgroundProperty, "Inset");
                chip.SetResourceReference(Border.BorderBrushProperty, "Line");

                var row = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                var nameTb = new TextBlock { Text = cname, FontSize = 11.5, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 5, 0) };
                nameTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
                row.Children.Add(nameTb);

                var revBtn = new Button
                {
                    Content = UiStr("conn.oauth_revoke", "撤销"),
                    FontSize = 11,
                    MinHeight = 18,
                    Padding = new Thickness(4, 0, 4, 0),
                    Cursor = System.Windows.Input.Cursors.Hand
                };
                SetDynamicStyle(revBtn, "DsGhostButton");
                revBtn.SetResourceReference(Control.ForegroundProperty, "StatusDangerInk");
                string capId = cid;
                string capName = cname;
                revBtn.Click += delegate
                {
                    HandleOAuthClientRevoke(capId, capName);
                    RefreshConnectionOAuthClientsAsync(true);
                };
                row.Children.Add(revBtn);
                chip.Child = row;
                connOAuthClientsWrap.Children.Add(chip);
            }
        }

        private void RenderConnectionInstancePills()
        {
            if (connInstancesGrid == null || connInstancesCountText == null) return;
            var agents = detectedAgents ?? new List<LocalAgentDescriptor>();
            var psb = new System.Text.StringBuilder(192);
            psb.Append(I18n.CurrentLocale ?? "").Append('|')
               .Append(DesktopTheme.SkinId ?? "").Append('|')
               .Append(DesktopTheme.Effective ?? "").Append('|')
               .Append(agents.Count).Append(':');
            int pshown = Math.Min(agents.Count, 6);
            for (int i = 0; i < pshown; i++)
            {
                var ag = agents[i];
                if (ag == null) continue;
                psb.Append(ag.Id ?? "").Append(',')
                   .Append(ag.DisplayName ?? "").Append(',')
                   .Append(ag.IsRunning ? '1' : '0').Append(';');
            }
            var qList = quotaInstancesList;
            if (qList != null)
            {
                psb.Append('|').Append(qList.Count).Append(':');
                for (int i = 0; i < qList.Count; i++)
                {
                    var qi = qList[i];
                    if (qi == null) continue;
                    psb.Append(JsonString(qi, "member_key") ?? "").Append(',')
                       .Append(JsonString(qi, "remaining_pct_worst") ?? "").Append(',')
                       .Append(JsonString(qi, "collect_status") ?? "").Append(',')
                       .Append(JsonBool(qi, "is_estimated") ? '1' : '0').Append(';');
                }
            }
            string psig = psb.ToString();
            if (string.Equals(psig, lastConnInstancePillsSig, StringComparison.Ordinal))
                return;
            lastConnInstancePillsSig = psig;
            connInstancesGrid.Children.Clear();

            connInstancesCountText.Text = agents.Count.ToString(CultureInfo.InvariantCulture);

            if (agents.Count == 0)
            {
                var emptyTb = new TextBlock
                {
                    Text = UiStr("conn.no_instances", "暂未检测到本地 Agent 实例"),
                    FontSize = 12,
                    Margin = new Thickness(4, 8, 4, 4)
                };
                emptyTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                connInstancesGrid.Children.Add(emptyTb);
                return;
            }

            int shown = Math.Min(agents.Count, 6);
            for (int i = 0; i < shown; i++)
            {
                var agent = agents[i];
                if (agent == null) continue;
                string kindSlug = ResolveAgentKindSlugForHome(agent);

                var pillFrame = new Border
                {
                    CornerRadius = new CornerRadius(10),
                    BorderThickness = new Thickness(1),
                    Padding = new Thickness(10, 7, 10, 7),
                    Margin = new Thickness(0, 0, (i % 2 == 0) ? 8 : 0, 8),
                    Cursor = System.Windows.Input.Cursors.Hand
                };
                pillFrame.SetResourceReference(Border.BackgroundProperty, "Inset");
                pillFrame.SetResourceReference(Border.BorderBrushProperty, "Line");
                pillFrame.MouseLeftButtonUp += delegate { NavigateUnifiedRoute("Instances", null); };

                var dock = new DockPanel { LastChildFill = true };

                string qText, qBg, qFg;
                FormatConnectionInstanceQuotaBadge(agent, out qText, out qBg, out qFg);
                var qTb = new TextBlock { Text = qText, FontSize = 11.5, FontWeight = FontWeights.SemiBold, VerticalAlignment = VerticalAlignment.Center };
                qTb.SetResourceReference(TextBlock.ForegroundProperty, qFg);
                var qBadge = new Border
                {
                    CornerRadius = new CornerRadius(8),
                    Padding = new Thickness(7, 2, 7, 2),
                    VerticalAlignment = VerticalAlignment.Center,
                    Child = qTb
                };
                qBadge.SetResourceReference(Border.BackgroundProperty, qBg);
                DockPanel.SetDock(qBadge, Dock.Right);
                dock.Children.Add(qBadge);

                var leftRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                try
                {
                    var iconSrc = GetAgentBrandIcon(kindSlug);
                    if (iconSrc != null)
                        leftRow.Children.Add(new Image { Source = iconSrc, Width = 18, Height = 18, Stretch = Stretch.Uniform, Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center });
                }
                catch { }
                var onlineDot = new Ellipse { Width = 6, Height = 6, Margin = new Thickness(0, 0, 6, 0), VerticalAlignment = VerticalAlignment.Center };
                onlineDot.SetResourceReference(Shape.FillProperty, agent.IsRunning ? "StatusOk" : "Faint");
                leftRow.Children.Add(onlineDot);

                var nameTb = new TextBlock
                {
                    Text = !string.IsNullOrEmpty(agent.DisplayLabel) ? agent.DisplayLabel : (agent.DisplayName ?? agent.Id ?? kindSlug),
                    FontSize = 12.5,
                    FontWeight = FontWeights.SemiBold,
                    TextTrimming = TextTrimming.CharacterEllipsis,
                    VerticalAlignment = VerticalAlignment.Center
                };
                nameTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
                leftRow.Children.Add(nameTb);
                dock.Children.Add(leftRow);

                pillFrame.Child = dock;
                connInstancesGrid.Children.Add(pillFrame);
            }
        }

        private static string ResolveAgentKindSlugForHome(LocalAgentDescriptor agent)
        {
            if (agent == null) return "ocu";
            if (agent.AgentProfile != null && !string.IsNullOrEmpty(agent.AgentProfile.KindSlug))
                return agent.AgentProfile.KindSlug;
            var spec = AgentRegistry.Find(agent.Kind);
            if (spec != null && !string.IsNullOrEmpty(spec.KindSlug))
                return spec.KindSlug;
            return agent.Kind.ToString().ToLowerInvariant();
        }

        private static string NormalizeQuotaKind(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            string norm = raw.Trim().ToLowerInvariant().Replace("-", "").Replace("_", "");
            if (norm == "claude") return "claudecode";
            return norm;
        }

        private static bool QuotaKindMatches(string a, string b)
        {
            string na = NormalizeQuotaKind(a);
            string nb = NormalizeQuotaKind(b);
            return na.Length > 0 && string.Equals(na, nb, StringComparison.Ordinal);
        }

        private void FormatConnectionInstanceQuotaBadge(LocalAgentDescriptor agent, out string text, out string bgKey, out string fgKey)
        {
            text = "--";
            bgKey = "QuotaMutedBg";
            fgKey = "QuotaMutedFg";
            if (agent == null) return;

            string slug = ResolveAgentKindSlugForHome(agent);
            Dictionary<string, object> matched = FindExactOrUniqueQuotaInstance(agent, slug);

            if (matched == null) return;
            string status = (JsonString(matched, "collect_status") ?? JsonString(matched, "status") ?? "").ToLowerInvariant();
            if (status == "not_logged_in")
            {
                text = UiStr("quota.not_logged_in", "未登录");
                return;
            }
            if (status == "ls_not_running")
            {
                text = UiStr("quota.ls_not_running", "LS未运行");
                return;
            }
            object rawPct;
            if (!matched.TryGetValue("remaining_pct_worst", out rawPct) || rawPct == null)
            {
                if (!matched.TryGetValue("remaining_pct", out rawPct) || rawPct == null)
                    return;
            }
            double pct;
            try { pct = Convert.ToDouble(rawPct, CultureInfo.InvariantCulture); }
            catch { return; }
            if (double.IsNaN(pct) || double.IsInfinity(pct)) return;

            bool est = JsonBool(matched, "is_estimated");
            int rounded = (int)Math.Round(pct);
            text = (est ? "~" : "") + rounded.ToString(CultureInfo.InvariantCulture) + "%";
            if (pct <= 10.0)
            {
                bgKey = "QuotaDangerBg";
                fgKey = "QuotaDangerFg";
            }
            else if (pct <= 20.0)
            {
                bgKey = "QuotaWarnBg";
                fgKey = "QuotaWarnFg";
            }
            else
            {
                bgKey = "QuotaOkBg";
                fgKey = "QuotaOkFg";
            }
        }
    }
}
