using System;
using System.Globalization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Media;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    /// <summary>
    /// Always-on-top, non-modal local OAuth approval prompt. The verification code
    /// stays unavailable until a human explicitly approves this exact request.
    ///
    /// The console window owns this window's lifetime: it opens it when a fresh pending
    /// authorization appears on the private admin endpoint, and closes it when the console closes.
    /// Client display names can be self-asserted; the exact client ID and redirect are also displayed.
    /// ShowActivated is false so the popup never steals keyboard focus while the user is
    /// typing into the client or the browser consent page.
    ///
    /// The code is rendered here only. It is never written to a log, never audited and never
    /// sent over any network interface; the clipboard copy is an explicit user action.
    /// </summary>
    internal sealed class OAuthConsentWindow : Window
    {
        private const string MaskedCode = "\u2022\u2022\u2022\u2022\u2022\u2022";

        private static Brush Ink { get { return UiTokens.Get("DsInk", "#EBF4EE"); } }
        private static Brush Muted { get { return UiTokens.Get("DsMuted", "#9DBBA9"); } }
        private static Brush Line { get { return UiTokens.Get("Line", "#25483A"); } }
        private static Brush Inset { get { return UiTokens.Get("Inset", "#0E231A"); } }
        private static Brush Paper { get { return UiTokens.Get("Paper", "#132B21"); } }
        private static Brush SuccessInk { get { return UiTokens.Get("SemanticFg_Ok", "#63E79E"); } }
        private static Brush ErrorInk { get { return UiTokens.Get("SemanticFg_Error", "#FF898F"); } }
        private static Brush PendingInk { get { return UiTokens.Get("SemanticFg_Warn", "#FBBF58"); } }

        private readonly TextBlock titleText;
        private readonly TextBlock introText;
        private readonly TextBlock detailsText;
        private readonly Border webScopePanel;
        private readonly TextBlock webScopeTitleText;
        private readonly RadioButton scopeRoomMemberRadio;
        private readonly RadioButton scopeNormalClientRadio;
        private readonly TextBlock callbackLockedText;
        private readonly StackPanel webMemberFieldsPanel;
        private readonly TextBlock webPlatformLabel;
        private readonly ComboBox webPlatformCombo;
        private readonly TextBlock webAliasLabel;
        private readonly TextBox webAliasInput;
        private readonly TextBlock webCodeStepsText;
        private readonly Button denyButton;
        private readonly TextBlock codeCaption;
        private readonly TextBlock codeText;
        private readonly TextBlock countdownText;
        private readonly TextBlock stateText;
        private readonly TextBlock noticeText;
        private readonly TextBlock feedbackText;
        private readonly Button copyButton;
        private readonly Button revealButton;
        private readonly TextBlock copyLabel;
        private readonly TextBlock revealLabel;
        private readonly DispatcherTimer feedbackTimer;
        private readonly DispatcherTimer closeTimer;
        private readonly DispatcherTimer privacyTimer;
        private IntPtr consentHwnd;
        private bool captureLost;

        private string currentRequestId;
        private string currentCode;
        private string currentNonce;
        private string currentClientName;
        private string currentClientId, currentRedirect, currentIssuer, currentResource, currentSource, currentMode;
        private bool currentWebMcpEnabled;
        private bool currentIsPublicRequest;
        private bool currentCallbackLocked;
        private bool webAliasUserEdited;
        private bool syncingWebScope;
        private bool approved;
        private long currentExpiresAt;
        private string statusKey;
        private Brush statusBrush;
        private bool revealed;
        private bool terminal;

        internal OAuthConsentWindow(Window owner)
        {
            Owner = owner;
            Title = I18n.T("oauth.popup.title");
            WindowStyle = WindowStyle.ToolWindow;
            ResizeMode = ResizeMode.NoResize;
            SizeToContent = SizeToContent.Height;
            WindowStartupLocation = WindowStartupLocation.Manual;
            ShowInTaskbar = false;
            ShowActivated = false;
            Topmost = true;
            Width = 392;
            FontFamily = owner.FontFamily;
            Foreground = Ink;
            Background = UiTokens.Get("Canvas", "#0B1D16");
            UseLayoutRounding = true;

            var page = new StackPanel { Margin = new Thickness(20, 16, 20, 18) };

            titleText = Text(I18n.T("oauth.popup.title"), 16, Ink, new Thickness(0, 0, 0, 6), true);
            page.Children.Add(titleText);

            introText = Text("", 11.5, Muted, new Thickness(0, 0, 0, 10), false);
            introText.TextWrapping = TextWrapping.Wrap;
            page.Children.Add(introText);
            detailsText = Text("", 11, Ink, new Thickness(0, 0, 0, 6), false);
            detailsText.TextWrapping = TextWrapping.Wrap;
            page.Children.Add(new ScrollViewer { Content = detailsText, MaxHeight = 118,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto });

            // Web MCP member scope panel (shown only for public_tunnel or known web AI callbacks)
            webScopePanel = new Border
            {
                Background = Inset,
                BorderBrush = Line,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(10),
                Padding = new Thickness(10, 8, 10, 8),
                Margin = new Thickness(0, 4, 0, 8),
                Visibility = Visibility.Collapsed
            };
            var wsStack = new StackPanel();
            webScopeTitleText = Text(I18n.T("webmcp.consent.scope_panel_title"), 11, Ink, new Thickness(0, 0, 0, 4), true);
            wsStack.Children.Add(webScopeTitleText);

            scopeRoomMemberRadio = new RadioButton
            {
                Content = I18n.T("webmcp.consent.scope_room_member"),
                Foreground = Ink,
                FontSize = 11,
                Margin = new Thickness(0, 2, 0, 2),
                IsChecked = true,
                GroupName = "OAuthWebScope"
            };
            scopeNormalClientRadio = new RadioButton
            {
                Content = I18n.T("webmcp.consent.scope_normal_client"),
                Foreground = Muted,
                FontSize = 11,
                Margin = new Thickness(0, 2, 0, 2),
                GroupName = "OAuthWebScope"
            };
            scopeRoomMemberRadio.Checked += delegate { if (!syncingWebScope) SyncWebScopeFields(); };
            scopeNormalClientRadio.Checked += delegate { if (!syncingWebScope) SyncWebScopeFields(); };
            wsStack.Children.Add(scopeRoomMemberRadio);
            wsStack.Children.Add(scopeNormalClientRadio);

            callbackLockedText = Text(I18n.T("webmcp.consent.callback_locked_hint"), 10.5, PendingInk, new Thickness(0, 2, 0, 4), false);
            callbackLockedText.TextWrapping = TextWrapping.Wrap;
            callbackLockedText.Visibility = Visibility.Collapsed;
            wsStack.Children.Add(callbackLockedText);

            webMemberFieldsPanel = new StackPanel { Margin = new Thickness(0, 4, 0, 0) };
            webPlatformLabel = Text(I18n.T("webmcp.consent.platform_label"), 10.5, Muted, new Thickness(0, 2, 0, 2), false);
            webPlatformCombo = new ComboBox { FontSize = 11, MinHeight = 26, Margin = new Thickness(0, 0, 0, 4) };
            webPlatformCombo.Items.Add(new ComboBoxItem { Tag = WebMcpGuideContent.PlatformGeminiWeb, Content = I18n.T("webmcp.conn.tab_gemini") });
            webPlatformCombo.Items.Add(new ComboBoxItem { Tag = WebMcpGuideContent.PlatformClaudeWeb, Content = I18n.T("webmcp.conn.tab_claude") });
            webPlatformCombo.Items.Add(new ComboBoxItem { Tag = WebMcpGuideContent.PlatformMetaMuse, Content = I18n.T("webmcp.conn.tab_muse") });
            webPlatformCombo.SelectedIndex = 2;
            webPlatformCombo.SelectionChanged += delegate
            {
                if (!syncingWebScope && !webAliasUserEdited)
                    webAliasInput.Text = WebMcpGuideContent.DefaultAliasForPlatform(SelectedWebPlatform);
            };
            webMemberFieldsPanel.Children.Add(webPlatformLabel);
            webMemberFieldsPanel.Children.Add(webPlatformCombo);

            webAliasLabel = Text(I18n.T("webmcp.consent.alias_label"), 10.5, Muted, new Thickness(0, 2, 0, 2), false);
            webAliasInput = new TextBox { FontSize = 11.5, MinHeight = 26, MaxLength = 40, Padding = new Thickness(6, 2, 6, 2) };
            webAliasInput.TextChanged += delegate
            {
                if (!syncingWebScope) webAliasUserEdited = true;
            };
            webMemberFieldsPanel.Children.Add(webAliasLabel);
            webMemberFieldsPanel.Children.Add(webAliasInput);

            wsStack.Children.Add(webMemberFieldsPanel);
            webScopePanel.Child = wsStack;
            page.Children.Add(webScopePanel);

            codeCaption = Text(I18n.T("oauth.popup.code_label"), 11, Muted, new Thickness(0, 0, 0, 5), false);
            page.Children.Add(codeCaption);

            var codeHost = new Border
            {
                Background = Inset,
                BorderBrush = Line,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(10),
                Padding = new Thickness(12, 10, 12, 10),
                Margin = new Thickness(0, 0, 0, 9)
            };
            codeText = new TextBlock
            {
                Text = "",
                FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New"),
                FontSize = 34,
                FontWeight = FontWeights.Bold,
                Foreground = UiTokens.Get("CodeInk", "#8CF5B4"),
                TextAlignment = TextAlignment.Center,
                HorizontalAlignment = HorizontalAlignment.Stretch,
                TextWrapping = TextWrapping.NoWrap
            };
            Typography.SetNumeralAlignment(codeText, FontNumeralAlignment.Tabular);
            AutomationProperties.SetName(codeText, I18n.T("oauth.popup.code_name"));
            AutomationProperties.SetLiveSetting(codeText, AutomationLiveSetting.Polite);
            codeHost.Child = codeText;
            page.Children.Add(codeHost);

            countdownText = Text("", 11.5, PendingInk, new Thickness(0, 0, 0, 4), true);
            countdownText.TextWrapping = TextWrapping.Wrap;
            AutomationProperties.SetLiveSetting(countdownText, AutomationLiveSetting.Polite);
            page.Children.Add(countdownText);

            webCodeStepsText = Text("", 10.5, Muted, new Thickness(0, 2, 0, 2), false);
            webCodeStepsText.TextWrapping = TextWrapping.Wrap;
            webCodeStepsText.Visibility = Visibility.Collapsed;
            page.Children.Add(webCodeStepsText);

            stateText = Text("", 12, Ink, new Thickness(0, 2, 0, 0), true);
            stateText.TextWrapping = TextWrapping.Wrap;
            stateText.Visibility = Visibility.Collapsed;
            AutomationProperties.SetLiveSetting(stateText, AutomationLiveSetting.Polite);
            page.Children.Add(stateText);

            noticeText = Text("", 11, ErrorInk, new Thickness(0, 7, 0, 0), false);
            noticeText.TextWrapping = TextWrapping.Wrap;
            noticeText.Visibility = Visibility.Collapsed;
            page.Children.Add(noticeText);

            feedbackText = Text("", 11, SuccessInk, new Thickness(0, 7, 0, 0), false);
            feedbackText.Visibility = Visibility.Collapsed;
            AutomationProperties.SetLiveSetting(feedbackText, AutomationLiveSetting.Polite);
            page.Children.Add(feedbackText);

            var actions = new WrapPanel { Margin = new Thickness(0, 12, 0, 0) };
            var secondaryStyle = owner.FindResource("SecondaryButton") as Style;
            var primaryStyle = owner.FindResource("PrimaryButton") as Style;

            copyButton = new Button();
            if (primaryStyle != null)
                copyButton.Style = primaryStyle;
            copyButton.MinWidth = 0;
            copyButton.MinHeight = 30;
            copyButton.Padding = new Thickness(14, 4, 14, 4);
            copyButton.Margin = new Thickness(0, 0, 8, 0);
            copyLabel = new TextBlock { Text = I18n.T("oauth.popup.copy"), FontSize = 11.5 };
            copyButton.Content = copyLabel;
            AutomationProperties.SetName(copyButton, I18n.T("oauth.popup.copy_name"));
            copyButton.Click += delegate { CopyCode(); };
            actions.Children.Add(copyButton);

            revealButton = new Button();
            if (secondaryStyle != null)
                revealButton.Style = secondaryStyle;
            revealButton.MinWidth = 0;
            revealButton.MinHeight = 30;
            revealButton.Padding = new Thickness(14, 4, 14, 4);
            revealLabel = new TextBlock { Text = I18n.T("oauth.popup.reveal"), FontSize = 11.5 };
            revealButton.Content = revealLabel;
            AutomationProperties.SetName(revealButton, I18n.T("oauth.popup.reveal_name"));
            revealButton.Click += delegate { ToggleRevealed(); };
            actions.Children.Add(revealButton);
            denyButton = new Button { MinHeight = 30, Padding = new Thickness(12, 4, 12, 4),
                Content = I18n.T("oauth.popup.deny_action") };
            if (secondaryStyle != null) denyButton.Style = secondaryStyle;
            denyButton.Click += delegate { DenyRequest(); };
            actions.Children.Add(denyButton);

            page.Children.Add(actions);

            Content = new Border
            {
                Background = Paper,
                BorderBrush = Line,
                BorderThickness = new Thickness(0),
                Child = page
            };

            feedbackTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2.4) };
            feedbackTimer.Tick += delegate
            {
                feedbackTimer.Stop();
                feedbackText.Visibility = Visibility.Collapsed;
                feedbackText.Text = "";
            };

            closeTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(4.5) };
            closeTimer.Tick += delegate
            {
                closeTimer.Stop();
                Close();
            };

            privacyTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(100) };
            privacyTimer.Tick += delegate { if (!CaptureProtected()) privacyTimer.Stop(); };
            SourceInitialized += delegate {
                consentHwnd = new System.Windows.Interop.WindowInteropHelper(this).Handle;
                if (!MonitorPlacement.SetWindowDisplayAffinity(consentHwnd, MonitorPlacement.WDA_EXCLUDEFROMCAPTURE)
                        || !CaptureProtected()) LoseCaptureProtection();
                else privacyTimer.Start();
            };
            Closed += delegate { privacyTimer.Stop(); consentHwnd = IntPtr.Zero; currentCode = null; };
            DesignSystem.Apply(this);
            Loaded += delegate { ClampToWorkArea(); };
            SizeChanged += delegate { ClampToWorkArea(); };
        }

        /// <summary>Request id the visible code belongs to, or an empty string.</summary>
        internal string RequestId
        {
            get { return currentRequestId; }
        }

        /// <summary>True once the attempt reached a terminal stage and the window is closing itself.</summary>
        internal bool IsTerminal
        {
            get { return terminal; }
        }

        /// <summary>Shows the window without activating it, so the user keeps typing where they were.</summary>
        internal void ShowWithoutActivation()
        {
            var area = MonitorPlacement.HostWorkArea(Owner);
            MaxWidth = Math.Max(260, area.Width - 24);
            MaxHeight = Math.Max(200, area.Height - 24);
            double w = Width > 0 ? Width : 380;
            double h = ActualHeight > 0 ? ActualHeight : 340;
            Left = Math.Max(area.Left + 12, area.Right - w - 18);
            Top = Math.Max(area.Top + 12, area.Bottom - h);
            Show();
            ClampToWorkArea();
        }

        /// <summary>
        /// Renders a server-issued pending authorization and its exact binding. A new
        /// request never inherits a previous request's code or local approval.
        /// </summary>
        internal bool SelectedAsRoomMember
        {
            get { return currentIsPublicRequest && scopeRoomMemberRadio != null && scopeRoomMemberRadio.IsChecked == true; }
        }

        internal string SelectedWebPlatform
        {
            get
            {
                var item = webPlatformCombo != null ? webPlatformCombo.SelectedItem as ComboBoxItem : null;
                string tag = item != null && item.Tag != null ? Convert.ToString(item.Tag, CultureInfo.InvariantCulture) : null;
                return string.IsNullOrEmpty(tag) ? WebMcpGuideContent.PlatformMetaMuse : tag;
            }
        }

        internal string EnteredAlias
        {
            get { return webAliasInput != null ? (webAliasInput.Text ?? "").Trim() : ""; }
        }

        internal void ApplyConsent(string requestId, string clientName, string nonce,
            string clientId, string redirect, string issuer, string resource, string source,
            string accessMode, bool locallyApproved, long expiresAt, long now)
        {
            ApplyConsent(requestId, clientName, nonce, clientId, redirect, issuer, resource, source,
                accessMode, locallyApproved, expiresAt, now, false, null);
        }

        internal void ApplyConsent(string requestId, string clientName, string nonce,
            string clientId, string redirect, string issuer, string resource, string source,
            string accessMode, bool locallyApproved, long expiresAt, long now,
            bool webMcpEnabled, string preferredWebPlatform)
        {
            closeTimer.Stop();
            terminal = false;
            var replaced = !string.Equals(currentRequestId, requestId, StringComparison.Ordinal);
            if (replaced)
            {
                currentCode = null;
                revealed = false;
                webAliasUserEdited = false;
                stateText.Visibility = Visibility.Collapsed;
                stateText.Text = "";
                statusKey = null;
            }
            currentRequestId = requestId;
            currentNonce = nonce;
            currentClientName = DisplayField(clientName);
            currentClientId = DisplayField(clientId);
            currentRedirect = DisplayField(redirect);
            currentIssuer = DisplayField(issuer);
            currentResource = DisplayField(resource);
            currentSource = DisplayField(source);
            currentMode = DisplayField(accessMode);
            currentExpiresAt = expiresAt;
            currentWebMcpEnabled = webMcpEnabled;
            bool isKnownWebCb = WebMcpGuideContent.IsKnownWebCallback(redirect);
            currentCallbackLocked = false;
            currentIsPublicRequest = isKnownWebCb ||
                (source != null && source.IndexOf("public_tunnel", StringComparison.OrdinalIgnoreCase) >= 0);

            if (replaced)
            {
                syncingWebScope = true;
                try
                {
                    if (currentIsPublicRequest)
                    {
                        string matchedByCb = WebMcpGuideContent.MatchPlatformByRedirectUri(redirect);
                        string prePlat = !string.IsNullOrEmpty(matchedByCb)
                            ? matchedByCb
                            : (!string.IsNullOrEmpty(preferredWebPlatform)
                                ? preferredWebPlatform
                                : WebMcpGuideContent.GuessPlatform(redirect, clientName));
                        SelectWebPlatformTag(prePlat);
                        if (!webAliasUserEdited)
                            webAliasInput.Text = WebMcpGuideContent.DefaultAliasForPlatform(prePlat);
                        bool defaultRoomOnly = webMcpEnabled;
                        scopeRoomMemberRadio.IsChecked = defaultRoomOnly;
                        scopeNormalClientRadio.IsChecked = !defaultRoomOnly;
                    }
                }
                finally { syncingWebScope = false; }
            }
            SyncWebScopeFields();

            approved = locallyApproved || !string.IsNullOrEmpty(currentCode);
            codeText.FontSize = 34;
            codeText.Foreground = UiTokens.Get("CodeInk", "#8CF5B4");
            codeText.Text = revealed && !string.IsNullOrEmpty(currentCode) ? currentCode : MaskedCode;
            introText.Text = string.IsNullOrEmpty(currentClientName)
                ? I18n.T("oauth.popup.intro_anonymous")
                : I18n.F("oauth.popup.intro", currentClientName);
            RenderDetails();
            copyButton.IsEnabled = approved && !string.IsNullOrEmpty(currentCode);
            revealButton.IsEnabled = !captureLost && (!approved || !string.IsNullOrEmpty(currentCode));
            denyButton.IsEnabled = true;
            if (captureLost) SetStatus("oauth.popup.capture_unavailable", ErrorInk);
            SyncRevealLabel();
            UpdateCountdown(now);
        }

        private void SelectWebPlatformTag(string platform)
        {
            if (webPlatformCombo == null) return;
            for (int i = 0; i < webPlatformCombo.Items.Count; i++)
            {
                var item = webPlatformCombo.Items[i] as ComboBoxItem;
                if (item != null && string.Equals(Convert.ToString(item.Tag, CultureInfo.InvariantCulture), platform, StringComparison.OrdinalIgnoreCase))
                {
                    webPlatformCombo.SelectedIndex = i;
                    return;
                }
            }
            if (webPlatformCombo.Items.Count > 2) webPlatformCombo.SelectedIndex = 2;
        }

        private void SyncWebScopeFields()
        {
            if (webScopePanel == null) return;
            if (!currentIsPublicRequest)
            {
                webScopePanel.Visibility = Visibility.Collapsed;
                webCodeStepsText.Visibility = Visibility.Collapsed;
                return;
            }
            webScopePanel.Visibility = Visibility.Visible;
            scopeNormalClientRadio.IsEnabled = !approved;
            scopeNormalClientRadio.Visibility = Visibility.Visible;
            callbackLockedText.Visibility = Visibility.Collapsed;
            scopeRoomMemberRadio.IsEnabled = !approved;
            bool roomMode = scopeRoomMemberRadio.IsChecked == true;
            webMemberFieldsPanel.Visibility = roomMode ? Visibility.Visible : Visibility.Collapsed;
            webPlatformCombo.IsEnabled = !approved && roomMode;
            webAliasInput.IsEnabled = !approved && roomMode;
        }

        internal static string DisplayField(string value)
        {
            // No invisible format/control characters can forge another field.
            var safe = new System.Text.StringBuilder();
            foreach (char c in value ?? "")
            {
                if (char.IsControl(c) || char.GetUnicodeCategory(c) == UnicodeCategory.Format
                    || char.GetUnicodeCategory(c) == UnicodeCategory.LineSeparator
                    || char.GetUnicodeCategory(c) == UnicodeCategory.ParagraphSeparator)
                    safe.Append("\\u").Append(((int)c).ToString("X4", CultureInfo.InvariantCulture));
                else safe.Append(c);
            }
            return safe.ToString();
        }

        internal void BringToFrontForUser()
        {
            try
            {
                if (!IsVisible) ShowWithoutActivation();
                if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
                Activate();
                Topmost = true;
            }
            catch (InvalidOperationException) { }
        }

        private void RenderDetails()
        {
            string mode = currentMode == "full" ? I18n.T("mode.desc_full") : I18n.T("mode.desc_safe");
            detailsText.Text = I18n.F("oauth.popup.request_details", currentClientId, currentRedirect,
                currentIssuer, currentResource, currentSource, mode);
        }

        /// <summary>Countdown tick; expires the code in place once the window is gone.</summary>
        internal void Tick(long now)
        {
            if (terminal || string.IsNullOrEmpty(currentRequestId))
                return;
            UpdateCountdown(now);
        }

        /// <summary>The code was accepted; the client is exchanging it for a token right now.</summary>
        internal void ApplyAccepted()
        {
            if (terminal)
                return;
            terminal = true;
            closeTimer.Stop();
            SetStatus("oauth.popup.accepted", SuccessInk);
            countdownText.Text = "";
            copyButton.IsEnabled = false;
            revealButton.IsEnabled = false;
            denyButton.IsEnabled = false;
            currentCode = null;
            codeText.Text = MaskedCode;
            codeText.Foreground = Muted;
        }

        /// <summary>Terminal stage: show success or denied, then close automatically.</summary>
        internal void ApplyTerminal(bool success)
        {
            terminal = true;
            closeTimer.Stop();
            if (success)
            {
                SetStatus("oauth.popup.success", SuccessInk);
                codeText.Foreground = Muted;
            }
            else
            {
                SetStatus("oauth.popup.denied", ErrorInk);
                codeText.Foreground = Muted;
            }
            countdownText.Text = "";
            copyButton.IsEnabled = false;
            revealButton.IsEnabled = false;
            denyButton.IsEnabled = false;
            currentCode = null;
            codeText.Text = MaskedCode;
            closeTimer.Start();
        }

        /// <summary>Re-renders every localized label after a UI language change.</summary>
        internal void Retranslate()
        {
            Title = I18n.T("oauth.popup.title");
            titleText.Text = I18n.T("oauth.popup.title");
            codeCaption.Text = I18n.T("oauth.popup.code_label");
            copyLabel.Text = I18n.T("oauth.popup.copy");
            AutomationProperties.SetName(copyButton, I18n.T("oauth.popup.copy_name"));
            AutomationProperties.SetName(codeText, I18n.T("oauth.popup.code_name"));
            if (string.IsNullOrEmpty(currentClientName))
                introText.Text = I18n.T("oauth.popup.intro_anonymous");
            else
                introText.Text = I18n.F("oauth.popup.intro", currentClientName);
            SyncRevealLabel();
            denyButton.Content = I18n.T("oauth.popup.deny_action");
            RenderDetails();
            webScopeTitleText.Text = I18n.T("webmcp.consent.scope_panel_title");
            scopeRoomMemberRadio.Content = I18n.T("webmcp.consent.scope_room_member");
            scopeNormalClientRadio.Content = I18n.T("webmcp.consent.scope_normal_client");
            callbackLockedText.Text = I18n.T("webmcp.consent.callback_locked_hint");
            webPlatformLabel.Text = I18n.T("webmcp.consent.platform_label");
            webAliasLabel.Text = I18n.T("webmcp.consent.alias_label");
            if (webPlatformCombo.Items.Count >= 3)
            {
                ((ComboBoxItem)webPlatformCombo.Items[0]).Content = I18n.T("webmcp.conn.tab_gemini");
                ((ComboBoxItem)webPlatformCombo.Items[1]).Content = I18n.T("webmcp.conn.tab_claude");
                ((ComboBoxItem)webPlatformCombo.Items[2]).Content = I18n.T("webmcp.conn.tab_muse");
            }
            if (!string.IsNullOrEmpty(statusKey))
            {
                stateText.Foreground = statusBrush;
                stateText.Text = I18n.T(statusKey);
            }
            if (noticeText.Visibility == Visibility.Visible)
                noticeText.Text = I18n.T("oauth.popup.replaced");
            if (!terminal)
                UpdateCountdown(NowEpoch());
        }

        private void SetStatus(string key, Brush brush)
        {
            statusKey = key;
            statusBrush = brush;
            stateText.Text = I18n.T(key);
            stateText.Foreground = brush;
            stateText.Visibility = Visibility.Visible;
        }

        private void UpdateCountdown(long now)
        {
            var remaining = currentExpiresAt - now;
            if (remaining <= 0)
            {
                countdownText.Text = I18n.T("oauth.popup.expired");
                countdownText.Foreground = ErrorInk;
                copyButton.IsEnabled = false;
                revealButton.IsEnabled = false;
                denyButton.IsEnabled = false;
                currentCode = null;
                codeText.Text = MaskedCode;
                codeText.Foreground = Muted;
                return;
            }
            countdownText.Text = I18n.F("oauth.popup.countdown", remaining);
            countdownText.Foreground = remaining <= 60 ? ErrorInk : PendingInk;
            if (currentIsPublicRequest && approved && !string.IsNullOrEmpty(currentCode))
            {
                webCodeStepsText.Text = I18n.F("webmcp.consent.code_steps", remaining);
                webCodeStepsText.Visibility = Visibility.Visible;
            }
            else
            {
                webCodeStepsText.Visibility = Visibility.Collapsed;
            }
        }

        private void SyncRevealLabel()
        {
            revealLabel.Text = !approved ? I18n.T("oauth.popup.approve_reveal") :
                revealed ? I18n.T("oauth.popup.hide") : I18n.T("oauth.popup.reveal");
            AutomationProperties.SetName(revealButton, revealLabel.Text);
        }

        private bool CaptureProtected()
        {
            if (captureLost) return false;
            uint affinity;
            if (consentHwnd != IntPtr.Zero && MonitorPlacement.GetWindowDisplayAffinity(consentHwnd, out affinity)
                    && affinity == MonitorPlacement.WDA_EXCLUDEFROMCAPTURE) return true;
            LoseCaptureProtection();
            return false;
        }

        private void LoseCaptureProtection()
        {
            if (captureLost) return;
            captureLost = true;
            bool hadCode = !string.IsNullOrEmpty(currentCode);
            currentCode = null;
            revealed = false;
            codeText.Text = MaskedCode;
            copyButton.IsEnabled = false;
            revealButton.IsEnabled = false;
            SetStatus("oauth.popup.capture_unavailable", ErrorInk);
            if (hadCode)
            {
                string unused;
                DesktopView.ResolveOAuthConsent(currentRequestId, currentNonce, "deny", out unused);
            }
        }

        private void ToggleRevealed()
        {
            if (terminal || currentExpiresAt <= NowEpoch() || !CaptureProtected()) return;
            if (!approved)
            {
                bool asRoom = SelectedAsRoomMember;
                string errMsg = null;
                if (asRoom && !currentWebMcpEnabled)
                {
                    stateText.Text = I18n.T("webmcp.consent.err_exp_disabled");
                    stateText.Foreground = ErrorInk;
                    stateText.Visibility = Visibility.Visible;
                    return;
                }
                string obtained;
                bool ok = currentIsPublicRequest
                    ? DesktopView.ResolveOAuthConsent(currentRequestId, currentNonce, "approve", asRoom,
                        asRoom ? SelectedWebPlatform : null, asRoom ? EnteredAlias : null, out obtained, out errMsg)
                    : DesktopView.ResolveOAuthConsent(currentRequestId, currentNonce, "approve", out obtained);
                if (!ok)
                {
                    if (!currentIsPublicRequest)
                        SetStatus("oauth.popup.approve_failed", ErrorInk);
                    else
                    {
                        stateText.Text = !string.IsNullOrEmpty(errMsg) ? errMsg : I18n.T("oauth.popup.approve_failed");
                        stateText.Foreground = ErrorInk;
                        stateText.Visibility = Visibility.Visible;
                    }
                    return;
                }
                currentCode = obtained;
                if (!CaptureProtected()) return;
                approved = true;
                revealed = true;
                copyButton.IsEnabled = true;
                stateText.Visibility = Visibility.Collapsed;
                SyncWebScopeFields();
                UpdateCountdown(NowEpoch());
            }
            else if (!string.IsNullOrEmpty(currentCode)) revealed = !revealed;
            codeText.Text = revealed && !string.IsNullOrEmpty(currentCode) ? currentCode : MaskedCode;
            SyncRevealLabel();
        }

        private void DenyRequest()
        {
            if (terminal) return;
            string unused;
            if (DesktopView.ResolveOAuthConsent(currentRequestId, currentNonce, "deny", out unused))
                ApplyTerminal(false);
            else SetStatus("oauth.popup.approve_failed", ErrorInk);
        }

        private void CopyCode()
        {
            if (!approved || terminal || currentExpiresAt <= NowEpoch() || string.IsNullOrEmpty(currentCode) || !CaptureProtected())
                return;
            try
            {
                DesktopView.SetPrivateClipboardText(currentCode);
            }
            catch (System.Runtime.InteropServices.COMException)
            {
                return;
            }
            feedbackText.Text = I18n.T("oauth.popup.copied");
            feedbackText.Visibility = Visibility.Visible;
            feedbackTimer.Stop();
            feedbackTimer.Start();
        }

        /// <summary>Keeps the popup glued to the bottom-right corner of the owner monitor's work area as it grows or shrinks.</summary>
        private void ClampToWorkArea()
        {
            var hostArea = MonitorPlacement.HostWorkArea(Owner);
            MaxWidth = Math.Max(260, hostArea.Width - 24);
            MaxHeight = Math.Max(200, hostArea.Height - 24);
            if (!MonitorPlacement.PlaceWindowInOwnerWorkArea(
                    this, Owner,
                    ActualWidth > 0 ? ActualWidth : Width,
                    ActualHeight > 0 ? ActualHeight : 340,
                    true, 18, false))
            {
                if (ActualWidth > 0)
                    Left = Math.Min(Math.Max(hostArea.Right - ActualWidth - 18, hostArea.Left + 12), hostArea.Right - ActualWidth - 12);
                if (ActualHeight > 0)
                    Top = Math.Min(Math.Max(hostArea.Bottom - ActualHeight - 18, hostArea.Top + 12), hostArea.Bottom - ActualHeight - 12);
            }
        }

        private static long NowEpoch()
        {
            return (long)(DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
        }

        private static TextBlock Text(string value, double size, Brush brush, Thickness margin, bool bold)
        {
            return new TextBlock
            {
                Text = value,
                FontSize = size,
                Foreground = brush,
                Margin = margin,
                FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal,
                VerticalAlignment = VerticalAlignment.Center
            };
        }
    }
}
