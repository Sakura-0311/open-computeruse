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
    /// Always-on-top, non-modal companion window that shows the 6-digit OAuth consent code.
    ///
    /// The console window owns this window's lifetime: it opens it when a fresh pending
    /// authorization appears in admin status, refreshes it in place when a new request
    /// replaces the previous code, and closes it when the console window closes.
    /// ShowActivated is false so the popup never steals keyboard focus while the user is
    /// typing into the client or the browser consent page.
    ///
    /// The code is rendered here only. It is never written to a log, never audited and never
    /// sent over any network interface; the clipboard copy is an explicit user action.
    /// </summary>
    internal sealed class OAuthConsentWindow : Window
    {
        private const string MaskedCode = "\u2022\u2022\u2022\u2022\u2022\u2022";

        private static readonly Brush Ink = Paint.Brush("#1E322B");
        private static readonly Brush Muted = Paint.Brush("#52665D");
        private static readonly Brush Line = Paint.Brush("#DCE0D3");
        private static readonly Brush Inset = Paint.Brush("#F5F6ED");
        private static readonly Brush Paper = Paint.Brush("#FCFCF6");
        private static readonly Brush SuccessInk = Paint.Brush("#1D5B44");
        private static readonly Brush ErrorInk = Paint.Brush("#954635");
        private static readonly Brush PendingInk = Paint.Brush("#8A4A12");

        private readonly TextBlock titleText;
        private readonly TextBlock introText;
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

        private string currentRequestId;
        private string currentCode;
        private string currentClientName;
        private long currentExpiresAt;
        private string statusKey;
        private Brush statusBrush;
        private long noticeUntil;
        private bool revealed = true;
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
            Background = Paint.Brush("#F3F1E8");
            UseLayoutRounding = true;

            var page = new StackPanel { Margin = new Thickness(20, 16, 20, 18) };

            titleText = Text(I18n.T("oauth.popup.title"), 16, Ink, new Thickness(0, 0, 0, 6), true);
            page.Children.Add(titleText);

            introText = Text("", 11.5, Muted, new Thickness(0, 0, 0, 10), false);
            introText.TextWrapping = TextWrapping.Wrap;
            page.Children.Add(introText);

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
                Foreground = Ink,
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
            var area = SystemParameters.WorkArea;
            Left = Math.Max(area.Left + 12, area.Right - Width - 18);
            Top = Math.Max(area.Top + 12, area.Bottom - 340);
            Show();
        }

        /// <summary>
        /// Renders one pending authorization. Calling it again with a different request id is the
        /// "new request replaced the code" path: the digits swap in place and the window says so.
        /// </summary>
        internal void ApplyConsent(string requestId, string clientName, string code, long expiresAt, long now)
        {
            closeTimer.Stop();
            terminal = false;
            statusKey = null;

            var replaced = !string.IsNullOrEmpty(currentRequestId) &&
                !string.Equals(currentRequestId, requestId, StringComparison.Ordinal);

            currentRequestId = requestId;
            currentClientName = clientName;
            currentCode = code;
            currentExpiresAt = expiresAt;

            codeText.FontSize = 34;
            codeText.Foreground = Ink;
            codeText.Text = revealed ? currentCode : MaskedCode;

            if (replaced)
                noticeUntil = now + 20;
            var showNotice = now < noticeUntil;
            noticeText.Text = showNotice ? I18n.T("oauth.popup.replaced") : "";
            noticeText.Visibility = showNotice ? Visibility.Visible : Visibility.Collapsed;
            stateText.Visibility = Visibility.Collapsed;
            stateText.Text = "";

            introText.Text = string.IsNullOrEmpty(clientName)
                ? I18n.T("oauth.popup.intro_anonymous")
                : I18n.F("oauth.popup.intro", clientName);

            copyButton.IsEnabled = true;
            SyncRevealLabel();
            UpdateCountdown(now);
        }

        /// <summary>Countdown tick; expires the code in place once the window is gone.</summary>
        internal void Tick(long now)
        {
            if (terminal || string.IsNullOrEmpty(currentCode))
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
                codeText.Foreground = Muted;
                return;
            }
            countdownText.Text = I18n.F("oauth.popup.countdown", remaining);
            countdownText.Foreground = PendingInk;
        }

        private void SyncRevealLabel()
        {
            revealLabel.Text = revealed ? I18n.T("oauth.popup.hide") : I18n.T("oauth.popup.reveal");
            AutomationProperties.SetName(revealButton, I18n.T("oauth.popup.reveal_name"));
        }

        private void ToggleRevealed()
        {
            revealed = !revealed;
            codeText.Text = revealed ? currentCode : MaskedCode;
            SyncRevealLabel();
        }

        private void CopyCode()
        {
            if (string.IsNullOrEmpty(currentCode))
                return;
            try
            {
                Clipboard.SetText(currentCode);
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

        /// <summary>Keeps the popup glued to the bottom-right corner of the work area as it grows or shrinks.</summary>
        private void ClampToWorkArea()
        {
            var area = SystemParameters.WorkArea;
            if (ActualWidth > 0)
                Left = Math.Min(Math.Max(area.Right - ActualWidth - 18, area.Left + 12), area.Right - ActualWidth - 12);
            if (ActualHeight > 0)
                Top = Math.Min(Math.Max(area.Bottom - ActualHeight - 18, area.Top + 12), area.Bottom - ActualHeight - 12);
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
