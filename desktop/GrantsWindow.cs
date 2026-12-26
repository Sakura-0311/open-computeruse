using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    internal sealed class GrantsWindow : Window
    {
        private readonly ApprovalScopeSettingsStore store;
        private ConsolePregrantStore preStore;
        private ConsolePregrantStore.State preState;
        private readonly ComboBox preMode = new ComboBox { MinHeight = 32 };
        private readonly ComboBox preSource = new ComboBox { MinHeight = 32 };
        private readonly ListBox preActions = new ListBox { SelectionMode = SelectionMode.Multiple, MaxHeight = 152 };
        private readonly ComboBox preRisk = new ComboBox { MinHeight = 32 };
        private readonly ComboBox preDuration = new ComboBox { MinHeight = 32 };
        private readonly CheckBox preAck = new CheckBox { IsChecked = false };
        private readonly TextBlock preStatus = Line("", 13), preModeStatus = Line("", 13);
        private readonly TextBox auditPath = Copyable("", 11);
        private readonly StackPanel preRows = new StackPanel();
        private Button preSave;
        private bool preLoading, preBusy;
        private ConsolePregrantStore.MasterState preMasterState;
        private bool FullPreMode { get { return preMode.SelectedIndex == 1; } }
        private static string Pre(string key) { return T("pre_" + key); }

        private readonly StackPanel rows = new StackPanel();
        private readonly TextBlock notice = Line("", 13);
        private readonly TextBlock count = Line("", 13);
        private readonly TextBlock mode = Line("", 12);
        private readonly Border modeBadge = new Border { CornerRadius = new CornerRadius(10), Padding = new Thickness(10, 4, 10, 4) };
        private readonly CheckBox enabled = new CheckBox { FontSize = 15, FontWeight = FontWeights.SemiBold };
        private readonly CheckBox rememberedLaunch = new CheckBox { FontSize = 14, FontWeight = FontWeights.SemiBold, IsChecked = false, IsEnabled = false };
        private Border rememberedLaunchCard;
        private bool? confirmedRememberedLaunch;
        private readonly CheckBox trustedSidekick = new CheckBox { FontSize = 14, FontWeight = FontWeights.SemiBold, IsChecked = false, IsEnabled = false };
        private Border trustedSidekickCard;
        private bool? confirmedTrustedSidekick;
        private readonly DockPanel page = new DockPanel { Margin = new Thickness(24, 20, 24, 18) };

        private static string T(string key) { return I18n.T("grants." + key); }
        private static Brush Ink(string hex)
        {
            if (SystemParameters.HighContrast) return SystemColors.WindowTextBrush;
            switch (hex.ToUpperInvariant())
            {
                case "#872F23": return UiTokens.Get("SemanticFg_Error", "#FF898F");
                case "#805514": case "#785412": case "#6A4A20": return UiTokens.Get("SemanticFg_Warn", "#FBBF58");
                case "#344F72": return UiTokens.Get("SemanticFg_Progress", "#72C4FF");
                case "#5C7168": case "#54615B": return UiTokens.Get("Muted", "#9DBBA9");
                case "#20563F": return UiTokens.Get("SemanticFg_Ok", "#63E79E");
                default: return UiTokens.Get("Ink", "#EBF4EE");
            }
        }

        private static Brush Surface(string hex)
        {
            if (SystemParameters.HighContrast) return SystemColors.WindowBrush;
            switch (hex.ToUpperInvariant())
            {
                case "#F4F7F4": return UiTokens.Get("Canvas", "#0B1D16");
                case "#FCEDE7": return UiTokens.Get("SemanticBg_Error", "#3E1D20");
                case "#FFF5DD": case "#FFF0D4": case "#FAEAC9": return UiTokens.Get("SemanticBg_Warn", "#3B2C14");
                case "#FFFDF6": return UiTokens.Get("SecondaryBg", "#1A3B2D");
                case "#EDF6EF": case "#D6ECDB": return UiTokens.Get("SemanticBg_Ok", "#153A2B");
                case "#EEF2F7": return UiTokens.Get("SemanticBg_Progress", "#14314A");
                case "#E8EDE9": return UiTokens.Get("SecondaryBg", "#1A3B2D");
                case "#E8F1EC": case "#EAF3ED": return UiTokens.Get("SecondaryBg", "#1A3B2D");
                default: return UiTokens.Get("Surface", "#183628");
            }
        }

        private static Brush Edge(string hex)
        {
            if (SystemParameters.HighContrast) return SystemColors.WindowTextBrush;
            if (string.Equals(hex, "#E6C2B7", StringComparison.OrdinalIgnoreCase))
                return UiTokens.Get("SemanticBorder_Error", "#8B3B41");
            return UiTokens.Get("Line", "#25483A");
        }

        private static TextBlock Line(string value, int size)
        {
            return new TextBlock { Text = value, TextWrapping = TextWrapping.Wrap, FontSize = size,
                Margin = new Thickness(0, 2, 0, 2), Foreground = Ink("#203F35") };
        }

        private static TextBox Copyable(string value, int size)
        {
            return new TextBox { Text = value, TextWrapping = TextWrapping.Wrap, FontSize = size,
                IsReadOnly = true, BorderThickness = new Thickness(0), Background = Brushes.Transparent,
                Foreground = Ink("#415D53"), Padding = new Thickness(1, 3, 1, 3) };
        }

        private static Button Command(string title, bool danger = false)
        {
            var button = new Button { Content = title, Padding = new Thickness(15, 7, 15, 7),
                MinHeight = 34, Margin = new Thickness(0, 0, 8, 0), BorderThickness = new Thickness(1),
                BorderBrush = Edge(danger ? "#E6C2B7" : "#C4D9CC"),
                Background = Surface(danger ? "#FCEDE7" : "#E8F1EC"),
                Foreground = Ink(danger ? "#872F23" : "#174B38"), Cursor = Cursors.Hand };
            AutomationProperties.SetName(button, title);
            return button;
        }

        private static Border Card(UIElement child, string background, Thickness margin)
        {
            return new Border { Background = Surface(background), BorderBrush = Edge("#DCE7DF"),
                BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(12),
                Padding = new Thickness(16, 10, 16, 10), Margin = margin, Child = child };
        }

        private static Border Badge(string label, string background, string color)
        {
            var text = Line(label, 12);
            text.Foreground = Ink(color);
            text.FontWeight = FontWeights.SemiBold;
            text.Margin = new Thickness(0);
            return new Border { Background = Surface(background), BorderBrush = Edge("#DCE7DF"),
                BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(8),
                Padding = new Thickness(9, 4, 9, 4), Margin = new Thickness(0, 0, 7, 5), Child = text };
        }

        internal GrantsWindow(Window owner, string root)
        {
            if (owner != null) Owner = owner;
            store = new ApprovalScopeSettingsStore(root);
            Title = I18n.T("bar.remember");
            WindowStartupLocation = WindowStartupLocation.CenterOwner;
            Background = Surface("#F4F7F4");
            var hostArea = MonitorPlacement.HostWorkArea(owner);
            Width = Math.Min(800, Math.Max(320, hostArea.Width - 32));
            Height = Math.Min(720, Math.Max(240, hostArea.Height - 32));
            SourceInitialized += delegate {
                MonitorPlacement.PlaceWindowInOwnerWorkArea(this, owner, Width, Height, false, 16, false);
            };
            FontFamily = owner == null ? new FontFamily("Segoe UI, Microsoft YaHei UI") : owner.FontFamily;

            var heading = new StackPanel();
            var title = Line(Title, 24);
            title.FontWeight = FontWeights.SemiBold;
            heading.Children.Add(title);
            heading.Children.Add(Line("opencomputeruse  /  DPAPI", 12));
            heading.Children.Add(preModeStatus);
            var switchBox = new StackPanel();
            var switchRow = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 8) };
            mode.Margin = new Thickness(0);
            mode.FontWeight = FontWeights.SemiBold;
            modeBadge.Child = mode;
            DockPanel.SetDock(modeBadge, Dock.Right);
            switchRow.Children.Add(modeBadge);
            enabled.Content = T("enable");
            enabled.VerticalAlignment = VerticalAlignment.Center;
            enabled.Foreground = Ink("#203F35");
            enabled.Click += delegate { LoadEntries(enabled.IsChecked == true ? "enable" : "disable", null); };
            switchRow.Children.Add(enabled);
            switchBox.Children.Add(switchRow);
            switchBox.Children.Add(Line(T("help"), 13));
            switchBox.Children.Add(Line(T("eligibility"), 12));
            heading.Children.Add(Card(switchBox, "#EAF3ED", new Thickness(0, 12, 0, 14)));

            var tools = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 8) };
            var buttons = new WrapPanel { HorizontalAlignment = HorizontalAlignment.Right };
            var refresh = Command(T("refresh"));
            refresh.Click += delegate { LoadEntries("list", null); };
            buttons.Children.Add(refresh);
            var clear = Command(T("clear"), true);
            clear.Click += delegate {
                if (MessageBox.Show(this, T("confirm"), Title, MessageBoxButton.YesNo,
                                    MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes)
                    LoadEntries("clear", null);
            };
            buttons.Children.Add(clear);
            DockPanel.SetDock(buttons, Dock.Right);
            tools.Children.Add(buttons);
            count.FontWeight = FontWeights.SemiBold;
            count.VerticalAlignment = VerticalAlignment.Center;
            tools.Children.Add(count);
            heading.Children.Add(tools);
            notice.Foreground = Ink("#6A4A20");
            heading.Children.Add(notice);
            DockPanel.SetDock(heading, Dock.Top);
            page.Children.Add(heading);

            var footer = new StackPanel { Margin = new Thickness(0, 10, 0, 0) };
            var audit = Line(T("audit"), 12);
            audit.FontWeight = FontWeights.SemiBold;
            footer.Children.Add(audit);
            footer.Children.Add(auditPath);
            DockPanel.SetDock(footer, Dock.Bottom);
            page.Children.Add(footer);

            // Keep the extra risk card in the scrollable portion; it must not
            // push the list and its revoke buttons outside small viewports.
            var list = new StackPanel();
            list.Children.Add(BuildPregrantCard());
            list.Children.Add(Line(Pre("legacy"), 13));
            var launchBox = new StackPanel();
            rememberedLaunch.Content = Line(T("launch_optin"), 14);
            rememberedLaunch.VerticalAlignment = VerticalAlignment.Center;
            rememberedLaunch.VerticalContentAlignment = VerticalAlignment.Center;
            rememberedLaunch.Foreground = Ink("#805514");
            AutomationProperties.SetName(rememberedLaunch, T("launch_optin"));
            AutomationProperties.SetHelpText(rememberedLaunch, T("launch_optin_help"));
            rememberedLaunch.Click += ChangeRememberedLaunch;
            launchBox.Children.Add(rememberedLaunch);
            launchBox.Children.Add(Line(T("launch_optin_help"), 12));
            rememberedLaunchCard = Card(launchBox, "#FFF5DD", new Thickness(0, 0, 2, 10));
            rememberedLaunchCard.Visibility = Visibility.Collapsed;
            list.Children.Add(rememberedLaunchCard);
            var sidekickBox = new StackPanel();
            trustedSidekick.Content = Line(T("trusted_sidekick"), 14);
            trustedSidekick.VerticalContentAlignment = VerticalAlignment.Center;
            trustedSidekick.Foreground = Ink("#805514");
            AutomationProperties.SetName(trustedSidekick, T("trusted_sidekick"));
            AutomationProperties.SetHelpText(trustedSidekick, T("trusted_sidekick_help"));
            trustedSidekick.Click += ChangeTrustedSidekick;
            sidekickBox.Children.Add(trustedSidekick);
            sidekickBox.Children.Add(Line(T("trusted_sidekick_help"), 12));
            trustedSidekickCard = Card(sidekickBox, "#FFF5DD", new Thickness(0, 0, 2, 10));
            trustedSidekickCard.Visibility = Visibility.Collapsed;
            list.Children.Add(trustedSidekickCard);
            list.Children.Add(rows);
            page.Children.Add(new ScrollViewer { Content = list, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled, Padding = new Thickness(0, 1, 3, 1) });
            Content = page;
            DialogTheme.Apply(this, owner, Title);
            Loaded += delegate { LoadEntries("list", null); };
        }

        private static void AddPreField(StackPanel panel, string text, Control control)
        {
            var label = Line(text, 13); label.FontWeight = FontWeights.SemiBold;
            panel.Children.Add(label); AutomationProperties.SetLabeledBy(control, label);
            control.Margin = new Thickness(0, 3, 0, 8); panel.Children.Add(control);
        }
        private Border BuildPregrantCard()
        {
            preLoading = true;
            var panel = new StackPanel(); var title = Line(Pre("title"), 19); title.FontWeight = FontWeights.SemiBold;
            panel.Children.Add(title); panel.Children.Add(Line(Pre("help"), 13));
            panel.Children.Add(Line(Pre("boundary"), 12));
            preMode.ItemsSource = new[] { Pre("mode_safe"), Pre("mode_full") }; preMode.SelectedIndex = 0;
            AddPreField(panel, Pre("mode"), preMode);
            AddPreField(panel, Pre("source"), preSource);
            foreach (string action in ConsolePregrantStore.SelectableActions)
                preActions.Items.Add(new ListBoxItem { Content = T(action), Tag = action });
            AddPreField(panel, Pre("actions"), preActions);
            preRisk.ItemsSource = new[] { Pre("risk_l1"), Pre("risk_l2"), Pre("risk_l3") }; preRisk.SelectedIndex = 0;
            AddPreField(panel, Pre("risk"), preRisk);
            preDuration.ItemsSource = new[] { T("7d"), T("30d"), T("forever") }; preDuration.SelectedIndex = 1;
            AddPreField(panel, Pre("duration"), preDuration);
            preAck.Content = Line(Pre("ack"), 13); preAck.VerticalContentAlignment = VerticalAlignment.Center;
            AutomationProperties.SetName(preAck, Pre("ack")); preAck.Margin = new Thickness(0, 5, 0, 8);
            panel.Children.Add(preAck);
            preSave = Command(Pre("save")); preSave.HorizontalAlignment = HorizontalAlignment.Left; preSave.Click += SavePregrant;
            panel.Children.Add(preSave); preStatus.Foreground = Ink("#805514"); panel.Children.Add(preStatus);
            var rules = Line(Pre("rules"), 15); rules.FontWeight = FontWeights.SemiBold; panel.Children.Add(rules); panel.Children.Add(preRows);
            PopulatePreSources(); preLoading = false;
            preMode.SelectionChanged += delegate {
                if (preLoading) return;
                preLoading = true; preState = null; preStore = null; preMasterState = ConsolePregrantStore.MasterState.Disabled; enabled.IsChecked = null;
                PopulatePreSources(); preActions.UnselectAll(); preRisk.SelectedIndex = 0; preDuration.SelectedIndex = 1; preAck.IsChecked = false;
                preRows.Children.Clear(); preLoading = false; UpdatePreDraft(); LoadEntries("list", null);
            };
            preSource.SelectionChanged += delegate { PreDraftChanged(); };
            preActions.SelectionChanged += delegate { PreDraftChanged(); };
            preRisk.SelectionChanged += delegate { PreDraftChanged(); };
            preDuration.SelectionChanged += delegate { PreDraftChanged(); };
            preAck.Click += delegate { UpdatePreDraft(); };
            UpdatePreDraft(); return Card(panel, "#FFFDF6", new Thickness(0, 0, 2, 10));
        }
        private void PopulatePreSources()
        {
            var names = new List<string>();
            foreach (string source in FullPreMode ? ConsolePregrantStore.FullSources : ConsolePregrantStore.SafeSources) names.Add(Pre("source_" + source));
            preSource.ItemsSource = names; preSource.SelectedIndex = -1;
            preModeStatus.Text = Pre("selected_mode") + "  " + Pre(FullPreMode ? "mode_full" : "mode_safe");
        }
        private void PreDraftChanged()
        {
            if (preLoading) return;
            preAck.IsChecked = false; UpdatePreDraft();
        }
        private string SelectedPreSource()
        {
            var sources = FullPreMode ? ConsolePregrantStore.FullSources : ConsolePregrantStore.SafeSources;
            return preSource.SelectedIndex >= 0 && preSource.SelectedIndex < sources.Length ? sources[preSource.SelectedIndex] : null;
        }
        private List<string> SelectedPreActions()
        {
            var actions = new List<string>(); foreach (ListBoxItem item in preActions.SelectedItems) actions.Add((string)item.Tag); return actions;
        }
        private string SelectedPreRisk() { return preRisk.SelectedIndex >= 0 ? ConsolePregrantStore.Risks[preRisk.SelectedIndex] : null; }
        private string SelectedPreDuration() { return preDuration.SelectedIndex >= 0 ? ConsolePregrantStore.Durations[preDuration.SelectedIndex] : null; }
        private void UpdatePreDraft()
        {
            if (preSave == null) return;
            preAck.Visibility = ConsolePregrantStore.RequiresRiskAcknowledgment(SelectedPreRisk()) ? Visibility.Visible : Visibility.Collapsed;
            preSave.IsEnabled = !preBusy && preState != null && preMasterState == ConsolePregrantStore.MasterState.Enabled && ConsolePregrantStore.ValidDraft(enabled.IsChecked == true, FullPreMode, SelectedPreSource(), SelectedPreActions(), SelectedPreRisk(), SelectedPreDuration(), preAck.IsChecked == true);
        }
        private void RenderPregrants(ConsolePregrantStore.State state, string status)
        {
            preState = state; preRows.Children.Clear();
            if (state == null) { preStatus.Text = Pre(preMasterState == ConsolePregrantStore.MasterState.RevocationPending ? "pending" : "error"); UpdatePreDraft(); return; }
            preStatus.Text = preMasterState == ConsolePregrantStore.MasterState.RevocationPending ? Pre("pending") : status ?? Pre(preMasterState == ConsolePregrantStore.MasterState.Enabled ? "ready" : "inactive");
            if (state.rules.Count == 0) preRows.Children.Add(Line(Pre("empty"), 12));
            foreach (var rule in state.rules)
            {
                var body = new StackPanel(); var line = new DockPanel { LastChildFill = true };
                var revoke = Command(I18n.T("tokens.revoke"), true); DockPanel.SetDock(revoke, Dock.Right); line.Children.Add(revoke);
                var id = rule.id; var revision = state.revision;
                revoke.Click += delegate { RevokePregrant(revision, id); };
                var action = Line(T(rule.action), 14); action.FontWeight = FontWeights.SemiBold; line.Children.Add(action); body.Children.Add(line);
                body.Children.Add(Line(Pre("source") + ": " + Pre("source_" + rule.source) + "  ·  " + rule.max_risk, 12));
                var expiry = rule.expires.HasValue ? Local(rule.expires.Value).ToString("g") : T("forever");
                bool expired = rule.expires.HasValue && rule.expires.Value <= ConsolePregrantStore.Now();
                body.Children.Add(Line(T(rule.duration) + "  ·  " + expiry + (expired ? "  ·  " + T("expired") : ""), 12));
                preRows.Children.Add(Card(body, "#FFFFFF", new Thickness(0, 4, 0, 3)));
            }
            UpdatePreDraft();
        }
        private async void SavePregrant(object sender, RoutedEventArgs e)
        {
            if (preBusy || preStore == null || preState == null || !preSave.IsEnabled) return;
            var selectedStore = preStore; var revision = preState.revision; var source = SelectedPreSource(); var actions = SelectedPreActions(); var risk = SelectedPreRisk(); var duration = SelectedPreDuration(); bool ack = preAck.IsChecked == true;
            if (preMasterState != ConsolePregrantStore.MasterState.Enabled || !ConsolePregrantStore.ValidDraft(enabled.IsChecked == true, FullPreMode, source, actions, risk, duration, ack)) return;
            preBusy = true; page.IsEnabled = false; UpdatePreDraft();
            try
            {
                bool failed = false;
                try
                {
                    var state = await Task.Run(() => selectedStore.Save(revision, source, actions, risk, duration, ack));
                    preLoading = true; preActions.UnselectAll(); preAck.IsChecked = false; preLoading = false;
                    preMasterState = await Task.Run(() => selectedStore.MasterStatus());
                    RenderPregrants(state, Pre(preMasterState == ConsolePregrantStore.MasterState.Enabled ? "saved" : "stale"));
                }
                catch { failed = true; }
                if (failed) await ReloadPregrantAfterError(selectedStore);
            }
            finally { preBusy = false; page.IsEnabled = true; UpdatePreDraft(); }
        }
        private async void RevokePregrant(string revision, string id)
        {
            if (preBusy || preStore == null || preState == null) return;
            var selectedStore = preStore; preBusy = true; page.IsEnabled = false; UpdatePreDraft();
            try
            {
                bool failed = false;
                try { var state = await Task.Run(() => selectedStore.Revoke(revision, id)); RenderPregrants(state, Pre("revoked")); }
                catch { failed = true; }
                if (failed) await ReloadPregrantAfterError(selectedStore);
            }
            finally { preBusy = false; page.IsEnabled = true; UpdatePreDraft(); }
        }
        private async Task ReloadPregrantAfterError(ConsolePregrantStore selectedStore)
        {
            preAck.IsChecked = false;
            try
            {
                preMasterState = await Task.Run(() => selectedStore.MasterStatus());
                var state = await Task.Run(() => selectedStore.Read());
                if (preMasterState != ConsolePregrantStore.MasterState.RevocationPending && enabled.IsChecked != (preMasterState == ConsolePregrantStore.MasterState.Enabled)) enabled.IsChecked = null; // clear stale master display; require Refresh.
                RenderPregrants(state, Pre("stale"));
            }
            catch { RenderPregrants(null, null); }
        }

        private static DateTime Local(object seconds)
        {
            return new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(Convert.ToDouble(seconds)).ToLocalTime();
        }

        // Called only by the local management checkbox. The authoritative
        // backend enable operation also requires its own native L3 consent.
        internal static string RememberedLaunchOperation(bool? confirmed, bool requested, bool ordinaryEnabled)
        {
            if (!confirmed.HasValue || confirmed.Value == requested) return null;
            if (requested && !ordinaryEnabled) return null;
            return requested ? "enable_remembered_launch" : "disable_remembered_launch";
        }

        private void ChangeRememberedLaunch(object sender, RoutedEventArgs e)
        {
            bool requested = rememberedLaunch.IsChecked == true;
            // Do not depict approval before the native risk confirmation and
            // authoritative DPAPI response. An unsuccessful change stays off.
            rememberedLaunch.IsChecked = confirmedRememberedLaunch ?? false;
            string operation = RememberedLaunchOperation(confirmedRememberedLaunch, requested, enabled.IsChecked == true);
            if (operation != null) LoadEntries(operation, null);
        }

        private void RenderRememberedLaunch(Dictionary<string, object> data)
        {
            object value;
            confirmedRememberedLaunch = data != null && data.TryGetValue("allow_remembered_launch", out value) && value is bool
                ? (bool?)value : null;
            rememberedLaunch.IsChecked = confirmedRememberedLaunch ?? false;
            rememberedLaunchCard.Visibility = confirmedRememberedLaunch.HasValue ? Visibility.Visible : Visibility.Collapsed;
            // If the broad scoped approval feature is disabled, the user may
            // still revoke a previously enabled opt-in, but never enable it.
            rememberedLaunch.IsEnabled = confirmedRememberedLaunch.HasValue &&
                (enabled.IsChecked == true || confirmedRememberedLaunch == true);
        }

        internal static string TrustedSidekickOperation(bool? confirmed, bool requested)
        {
            if (!confirmed.HasValue || confirmed.Value == requested) return null;
            return requested ? "enable_trusted_sidekick" : "disable_trusted_sidekick";
        }

        private void ChangeTrustedSidekick(object sender, RoutedEventArgs e)
        {
            bool requested = trustedSidekick.IsChecked == true;
            trustedSidekick.IsChecked = confirmedTrustedSidekick ?? false;
            string operation = TrustedSidekickOperation(confirmedTrustedSidekick, requested);
            if (operation != null) LoadEntries(operation, null);
        }

        private void RenderTrustedSidekick(Dictionary<string, object> data)
        {
            object value;
            confirmedTrustedSidekick = data != null && data.TryGetValue("allow_trusted_sidekick", out value) && value is bool
                ? (bool?)value : null;
            trustedSidekick.IsChecked = confirmedTrustedSidekick ?? false;
            trustedSidekickCard.Visibility = confirmedTrustedSidekick.HasValue ? Visibility.Visible : Visibility.Collapsed;
            trustedSidekick.IsEnabled = confirmedTrustedSidekick.HasValue;
        }

        private static bool IsRememberedLaunch(Dictionary<string, object> scope)
        {
            object action, risk, boundary, subject;
            return scope != null && scope.TryGetValue("action", out action) && (string)action == "launch"
                && scope.TryGetValue("risk", out risk) && (string)risk == "L3"
                && scope.TryGetValue("boundary", out boundary) && (string)boundary == "typed-installed-launch:no-args"
                && scope.TryGetValue("source", out subject)
                && ((string)subject ?? "").StartsWith("MCP full-access-local_http ", StringComparison.Ordinal);
        }

        private Border Entry(Dictionary<string, object> entry)
        {
            var scope = (Dictionary<string, object>)entry["scope"];
            var body = new StackPanel();
            var head = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 5) };
            var revoke = Command(I18n.T("tokens.revoke"), true);
            revoke.Margin = new Thickness(8, 0, 0, 0);
            revoke.VerticalAlignment = VerticalAlignment.Top;
            revoke.Click += delegate { LoadEntries("revoke", (string)entry["id"]); };
            DockPanel.SetDock(revoke, Dock.Right);
            head.Children.Add(revoke);
            var title = Line(Path.GetFileName((string)scope["path"]), 17);
            title.FontWeight = FontWeights.SemiBold;
            title.VerticalAlignment = VerticalAlignment.Center;
            head.Children.Add(title);
            body.Children.Add(head);

            var badges = new WrapPanel { Margin = new Thickness(0, 0, 0, 3) };
            badges.Children.Add(Badge(T((string)scope["action"]), "#EDF6EF", "#20563F"));
            var risk = (string)scope["risk"];
            badges.Children.Add(Badge(risk, risk == "L1" ? "#EDF6EF" : "#FFF0D4", risk == "L1" ? "#20563F" : "#805514"));
            if (IsRememberedLaunch(scope))
                badges.Children.Add(Badge(T("launch_exact"), "#FCEDE7", "#872F23"));
            var duration = T((string)entry["duration"]);
            bool expired = false;
            if (entry["expires"] != null) {
                var until = Local(entry["expires"]);
                duration += " → " + until.ToString("g");
                expired = until <= DateTime.Now;
            }
            if (expired) duration += " · " + T("expired");
            badges.Children.Add(Badge(duration, expired ? "#FCEDE7" : "#EEF2F7", expired ? "#872F23" : "#344F72"));
            body.Children.Add(badges);

            var timestamps = Line(T("created") + "  " + Local(entry["created"]).ToString("g")
                + "     " + T("used") + "  " + Local(entry["last_used"]).ToString("g"), 12);
            timestamps.Foreground = Ink("#5C7168");
            body.Children.Add(timestamps);
            body.Children.Add(Copyable((string)scope["path"], 12));
            var boundary = Convert.ToString(scope["boundary"]);
            body.Children.Add(Line(T("boundary") + "  " + (String.IsNullOrEmpty(boundary) ? T("current_app") : boundary), 12));
            body.Children.Add(Line(T("source") + "  " + scope["source"], 12));

            var detail = new StackPanel { Margin = new Thickness(9, 5, 0, 0) };
            detail.Children.Add(Copyable("ID  " + entry["id"], 11));
            detail.Children.Add(Copyable("SHA-256  " + scope["sha256"], 11));
            var more = new Expander { Header = T("details"), IsExpanded = false,
                Foreground = Ink("#355D4D"), Margin = new Thickness(0, 4, 0, 0), Content = detail };
            body.Children.Add(more);
            return Card(body, "#FFFFFF", new Thickness(0, 0, 2, 10));
        }

        private void RenderEntries(Dictionary<string, object> data)
        {
            rows.Children.Clear();
            enabled.IsChecked = (bool)data["enabled"];
            object pending;
            if (data.TryGetValue("console_revoke_pending", out pending) && Object.Equals(pending, true))
                preMasterState = ConsolePregrantStore.MasterState.RevocationPending;
            RenderRememberedLaunch(data);
            RenderTrustedSidekick(data);
            bool scopedEnabled = enabled.IsChecked == true;
            bool trustOnly = !scopedEnabled && confirmedTrustedSidekick == true;
            mode.Text = T(scopedEnabled ? "state_on" : trustOnly ? "state_sidekick_only" : "state_off");
            mode.Foreground = Ink(scopedEnabled ? "#20563F" : trustOnly ? "#785412" : "#54615B");
            modeBadge.Background = Surface(scopedEnabled ? "#D6ECDB" : trustOnly ? "#FAEAC9" : "#E8EDE9");
            foreach (Dictionary<string, object> item in (IEnumerable)data["grants"])
                rows.Children.Add(Entry(item));
            count.Text = String.Format(T("count"), rows.Children.Count);
            notice.Text = !scopedEnabled ? T(trustOnly ? "inactive_trusted_sidekick" : "inactive") : rows.Children.Count == 0 ? T("empty") : "";
            notice.Visibility = String.IsNullOrEmpty(notice.Text) ? Visibility.Collapsed : Visibility.Visible;
        }

        private async void LoadEntries(string operation, string id)
        {
            page.IsEnabled = false;
            bool fullMode = FullPreMode;
            preState = null; preMasterState = ConsolePregrantStore.MasterState.Disabled; UpdatePreDraft();
            notice.Visibility = Visibility.Visible;
            notice.Text = "…";
            try
            {
                bool failed = false;
                try
                {
                    var data = await Task.Run(() => store.GrantsForMode(operation, id, fullMode));
                    RenderEntries(data);
                    try { preStore = ConsolePregrantStore.ForMode(fullMode); auditPath.Text = Path.Combine(fullMode ? AppPaths.GetFullAccessDataDir() : AppPaths.GetUserDataDir(), "scope-grants.jsonl"); preMasterState = await Task.Run(() => preStore.MasterStatus()); RenderPregrants(await Task.Run(() => preStore.Read()), null); }
                    catch { RenderPregrants(null, null); }
                }
                catch (Exception) { failed = true; }
                if (failed)
                {
                    bool reloaded = false;
                    if (operation == "enable_remembered_launch" || operation == "disable_remembered_launch" ||
                        operation == "enable_trusted_sidekick" || operation == "disable_trusted_sidekick" ||
                        operation == "clear" || operation == "disable")
                    {
                        // An enable can be declined at the native risk prompt.
                        // A failed disable must not be shown as successful.
                        // An interrupted clear may have committed its revocation barrier.
                        // Reload it so the user sees the recovery instructions immediately.
                        try
                        {
                            var actual = await Task.Run(() => store.GrantsForMode("list", null, fullMode));
                            RenderEntries(actual);
                            try { preStore = ConsolePregrantStore.ForMode(fullMode); preMasterState = await Task.Run(() => preStore.MasterStatus()); RenderPregrants(await Task.Run(() => preStore.Read()), null); } catch { RenderPregrants(null, null); }
                            reloaded = true;
                        }
                        catch (Exception) { }
                    }
                    if (!reloaded)
                    {
                        enabled.IsChecked = null;
                        RenderRememberedLaunch(null);
                        RenderTrustedSidekick(null);
                        rows.Children.Clear();
                        RenderPregrants(null, null);
                        count.Text = "";
                        mode.Text = "—";
                        modeBadge.Background = Surface("#E8EDE9");
                    }
                    notice.Text = T("error");
                    notice.Visibility = Visibility.Visible;
                }
            }
            finally { page.IsEnabled = true; UpdatePreDraft(); }
        }
    }
}
