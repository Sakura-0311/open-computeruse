using System;
using System.Threading;
using System.Threading.Tasks;
using System.Collections.Generic;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    // Separate from third-party agent MCP connection settings. Never import their keys.
    internal sealed class LocalModelConnectionWindow : Window
    {
        private readonly ModelRoutePicker provider = new ModelRoutePicker();
        private readonly TextBox endpoint = new TextBox { MaxLength = 400 };
        private readonly TextBox model = new TextBox { MaxLength = 120 };
        private readonly PasswordBox key = new PasswordBox { MaxLength = 1024 };
        private readonly TextBlock result = new TextBlock { TextWrapping = TextWrapping.Wrap };
        private TextBlock secretLabel, endpointLabel, modelLabel, pairTargetLabel;
        private readonly ComboBox pairTarget = new ComboBox();
        private readonly Dictionary<string, AgentPlannerCapability> pairChoices =
            new Dictionary<string, AgentPlannerCapability>(StringComparer.Ordinal);
        private readonly ComboBox acpKind = new ComboBox();
        private readonly TextBox acpExecutable = new TextBox { MaxLength = 1024 };
        private TextBlock acpKindLabel, acpExecutableLabel;
        private Button acpBrowse;
        private readonly TextBox acpNode = new TextBox { MaxLength = 1024 };
        private TextBlock acpNodeLabel;
        private Button acpNodeBrowse;
        private readonly string[] acpKinds = { "gemini", "antigravity", "qoder", "opencode", "copilot", "qwen", "kimi", "claude", "cline", "cursor", "grok", "custom" };
        private readonly StackPanel acpDiscoveryPanel = new StackPanel();
        private readonly ListBox acpCandidates = new ListBox { MaxHeight = 150 };
        private readonly TextBlock acpDiscoveryStatus = new TextBlock { TextWrapping = TextWrapping.Wrap };
        private Button acpRefresh, acpChoose;
        private int acpDiscoveryRevision;
        private bool acpApplying, acpPathLocked, acpAutoFilled, acpActionBusy;
        private bool acpDraftRemembered; private int acpDraftKind, previousRoute;
        private string acpDraftExecutable, acpDraftNode;
        private bool acpDraftLocked, acpDraftAutoFilled;
        private Task<List<AcpDiscovery.Candidate>> acpDiscoveryWorker;
        private CancellationTokenSource acpDiscoveryCancellation;
        private readonly Func<string, CancellationToken, List<AcpDiscovery.Candidate>> findAcp;
        private readonly Func<CancellationToken, List<AcpDiscovery.Candidate>> findAllAcp;
        private bool setupAvailable;
        private CheckBox nativeConsent;
        private bool loadingConsent;
        private readonly TextBlock routeHint = new TextBlock { TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 8) };
        private Button copySetup;
        private PlannerSettings original;
        private bool loading;
        private CancellationTokenSource dshProbe;
        private readonly ModelProbeRevision modelProbe = new ModelProbeRevision();
        private static string T(string key) { return I18n.T("model_connection." + key); }
        internal static readonly string[] DefaultEndpoints = new[] { "", "https://api.openai.com/v1/chat/completions", "https://api.deepseek.com/chat/completions", "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions", "" };
        internal LocalModelConnectionWindow(Window owner, IEnumerable<AgentPlannerCapability> agents = null, string runtimeRoot = null, Func<string, CancellationToken, List<AcpDiscovery.Candidate>> discoverAcp = null, Func<CancellationToken, List<AcpDiscovery.Candidate>> discoverAllAcp = null)
        {
            findAcp = discoverAcp ?? (discoverAllAcp == null
                ? new Func<string, CancellationToken, List<AcpDiscovery.Candidate>>(AcpDiscovery.Find)
                : new Func<string, CancellationToken, List<AcpDiscovery.Candidate>>((kind, token) => discoverAllAcp(token).FindAll(candidate => candidate.Kind == kind)));
            // An injected per-vendor discovery must never fall through to
            // real filesystem discovery during a synthetic all-vendor test.
            findAllAcp = discoverAllAcp ?? (discoverAcp == null
                ? new Func<CancellationToken, List<AcpDiscovery.Candidate>>(AcpDiscovery.FindAll)
                : new Func<CancellationToken, List<AcpDiscovery.Candidate>>(token => { var rows = new List<AcpDiscovery.Candidate>(); foreach (string kind in acpKinds) if (kind != "custom") { token.ThrowIfCancellationRequested(); rows.AddRange(findAcp(kind, token)); } token.ThrowIfCancellationRequested(); return rows; }));
            Owner = owner; Title = T("title"); ShowInTaskbar = false; WindowStartupLocation = WindowStartupLocation.CenterOwner;
            var hostArea = MonitorPlacement.HostWorkArea(owner);
            Width = Math.Min(600, hostArea.Width - 24); MaxHeight = hostArea.Height - 24; SizeToContent = SizeToContent.Height;
            Background = UiTokens.Get("Canvas", "#0B1D16"); Foreground = UiTokens.Get("DsInk", "#EBF4EE");
            var panel = new StackPanel { Margin = new Thickness(24, 16, 24, 16) };
            panel.Children.Add(new TextBlock { Text = T("intro"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 8) });
            provider.ItemsSource = new[] { T("paired_agent"), T("api_fallback") + " · OpenAI", T("api_fallback") + " · DeepSeek", T("api_fallback") + " · Alibaba Cloud", T("api_fallback") + " · " + T("custom"), T("codex_route"), I18n.T("dsh.route"), T("acp_route") };
            var routeLabel = new TextBlock { Text = T("route_select"), FontSize = 14, FontWeight = FontWeights.SemiBold,
                TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 6, 0, 8) };
            AutomationProperties.SetLabeledBy(provider, routeLabel);
            panel.Children.Add(routeLabel);
            panel.Children.Add(provider);
            var capabilityNotice = new TextBlock { Text = T("codex_notice"), TextWrapping = TextWrapping.Wrap, FontWeight = FontWeights.SemiBold };
            var notice = new Border { Child = capabilityNotice, CornerRadius = new CornerRadius(9), Padding = new Thickness(12), Margin = new Thickness(0, 0, 0, 12), BorderThickness = new Thickness(1) };
            notice.SetResourceReference(Border.BackgroundProperty, "DsSurface");
            notice.SetResourceReference(Border.BorderBrushProperty, "DsLine");
            nativeConsent = new CheckBox { Content = T("codex_enable"), Margin = new Thickness(0,0,0,12) };
            nativeConsent.IsChecked = CodexExperimental.CurrentGeneration() != null;
            nativeConsent.Checked += delegate
            {
                if (loadingConsent) return;
                InvalidateModelProbe();
                if (MessageBox.Show(T("codex_risk"), T("codex_enable"), MessageBoxButton.YesNo,
                    MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes)
                { loadingConsent = true; nativeConsent.IsChecked = false; loadingConsent = false; return; }
                try { CodexExperimental.Enable(); result.Text = T("codex_enabled"); }
                catch { loadingConsent = true; nativeConsent.IsChecked = false; loadingConsent = false; result.Text = T("invalid_saved"); }
                UpdateRouteUi();
            };
            nativeConsent.Unchecked += delegate
            {
                if (loadingConsent) return;
                InvalidateModelProbe();
                try { CodexExperimental.Disable(); result.Text = T("codex_disabled"); }
                catch { result.Text = T("codex_revoke_failed"); }
                UpdateRouteUi();
            };
            var capabilities = agents ?? new List<AgentPlannerCapability>();
            var inventory = new StackPanel(); var choices = new List<string>();
            foreach (var agent in capabilities)
            {
                inventory.Children.Add(new TextBlock { Text = agent.Name + " · MCP: " + I18n.T(agent.StatusKey) + " · " + (agent.Name == "Codex" ? T("codex_inventory") : T("direct_not_verified")), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 0, 4) });
                if (agent.CanGuidePairing && !pairChoices.ContainsKey(agent.Name))
                { choices.Add(agent.Name); pairChoices.Add(agent.Name, agent); }
            }
            choices.Add(T("pair_other"));
            pairTarget.ItemsSource = choices; pairTarget.SelectedIndex = -1;
            pairTargetLabel = AddField(panel, T("pair_target"), pairTarget);
            acpKind.ItemsSource = new[] { "Gemini", "Antigravity", "Qoder", "OpenCode", "Copilot", "Qwen", "Kimi", "Claude ACP adapter", "Cline", "Cursor", "Grok", T("acp_custom") };
            acpKindLabel = AddField(panel, T("acp_vendor"), acpKind);
            acpExecutableLabel = AddField(panel, T("acp_executable"), acpExecutable);
            acpBrowse = Button(T("acp_browse")); DesignSystem.StyleAction(acpBrowse);
            acpBrowse.Click += delegate { CancelAcpDiscovery(false); RefreshAcpPathStatus(); var picker = new Microsoft.Win32.OpenFileDialog { Filter = "ACP (*.exe;*.js;*.mjs;*.cjs)|*.exe;*.js;*.mjs;*.cjs", CheckFileExists = true, Multiselect = false }; if (picker.ShowDialog(this) == true) acpExecutable.Text = picker.FileName; };
            panel.Children.Add(acpBrowse);
            acpNodeLabel = AddField(panel, T("acp_node"), acpNode);
            acpNodeBrowse = Button(T("acp_browse_node")); DesignSystem.StyleAction(acpNodeBrowse);
            acpNodeBrowse.Click += delegate { CancelAcpDiscovery(false); RefreshAcpPathStatus(); var picker = new Microsoft.Win32.OpenFileDialog { Filter = "node.exe|node.exe", CheckFileExists = true, Multiselect = false }; if (picker.ShowDialog(this) == true) acpNode.Text = picker.FileName; };
            panel.Children.Add(acpNodeBrowse);
            acpRefresh = Button(T("acp_discover")); DesignSystem.StyleAction(acpRefresh);
            acpChoose = Button(T("acp_discover_use")); DesignSystem.StyleAction(acpChoose);
            acpDiscoveryPanel.Children.Add(new TextBlock { Text = T("acp_discover_help"), TextWrapping = TextWrapping.Wrap });
            acpDiscoveryPanel.Children.Add(acpRefresh);
            acpDiscoveryPanel.Children.Add(acpDiscoveryStatus);
            AutomationProperties.SetName(acpCandidates, T("acp_discover_results"));
            acpDiscoveryPanel.Children.Add(acpCandidates);
            acpDiscoveryPanel.Children.Add(acpChoose);
            panel.Children.Add(acpDiscoveryPanel);
            acpRefresh.Click += delegate { StartAcpDiscovery(); };
            acpCandidates.SelectionChanged += delegate { UpdateAcpDiscoveryControls(); };
            acpChoose.Click += delegate { var row = acpCandidates.SelectedItem as ListBoxItem; if (row != null) ApplyAcpCandidate((AcpDiscovery.Candidate)row.Tag, true); };

            endpointLabel = AddField(panel, T("endpoint"), endpoint);
            modelLabel = AddField(panel, I18n.T("bar.model"), model);
            secretLabel = AddField(panel, T("key"), key);
            panel.Children.Add(routeHint);
            copySetup = Button(T("copy_pair_setup"));
            DesignSystem.StyleAction(copySetup);
            copySetup.HorizontalAlignment = HorizontalAlignment.Left;
            setupAvailable = !String.IsNullOrWhiteSpace(runtimeRoot);
            copySetup.IsEnabled = false;
            copySetup.Click += delegate
            {
                try
                {
                    var chosen = SelectedPairSnippetKind();
                    if (!setupAvailable || pairTarget.SelectedIndex < 0) return;
                    string python = Path.Combine(runtimeRoot, ".venv", "Scripts", "python.exe");
                    if (!File.Exists(python)) { result.Text = T("pair_setup_missing"); return; }
                    // User-triggered copy only. Never write third-party Agent config or import keys.
                    Clipboard.SetText(chosen.HasValue ? LocalAgentConnector.PairSnippet(chosen.Value, python) : LocalAgentConnector.GenericPairSnippet(python)); result.Text = T("pair_setup_copied");
                }
                catch { result.Text = T("pair_setup_missing"); }
            };
            panel.Children.Add(copySetup);
            var disclosures = new StackPanel { Margin = new Thickness(0, 12, 0, 0) };
            disclosures.Children.Add(notice);
            disclosures.Children.Add(nativeConsent);
            if (inventory.Children.Count > 0) disclosures.Children.Add(new ScrollViewer { Content = inventory, MaxHeight = 136, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
            disclosures.Children.Add(new TextBlock { Text = T("detection_note"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 10) });
            panel.Children.Add(disclosures);
            // Keep actions and test feedback visible on short or scaled screens.
            var footer = new StackPanel { Margin = new Thickness(24, 8, 24, 8) };
            footer.Children.Add(new ScrollViewer { Content = result, MaxHeight = 100, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
            var buttons = new WrapPanel { Margin = new Thickness(0, 8, 0, 0) };
            var save = Button(I18n.T("bar.save")); var test = Button(I18n.T("sidekick.planner_test")); var remove = Button(T("disconnect")); var close = Button(I18n.T("app_dlg.close"));
            DesignSystem.StyleAction(save, primary: true); DesignSystem.StyleAction(test); DesignSystem.StyleAction(remove, destructive: true); DesignSystem.StyleTertiary(close);
            buttons.Children.Add(save); buttons.Children.Add(test); buttons.Children.Add(remove); buttons.Children.Add(close); footer.Children.Add(buttons);
            var footerFrame = new Border { Child = footer, BorderThickness = new Thickness(0, 1, 0, 0) };
            footerFrame.SetResourceReference(Border.BackgroundProperty, "DsSurface");
            footerFrame.SetResourceReference(Border.BorderBrushProperty, "DsLine");
            var layout = new Grid();
            layout.RowDefinitions.Add(new RowDefinition());
            layout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            layout.Children.Add(new ScrollViewer { Content = panel, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
            Grid.SetRow(footerFrame, 1);
            layout.Children.Add(footerFrame);
            Content = layout;
            try { original = PlannerSettings.ReadLocal(); } catch { original = new PlannerSettings(); result.Text = T("invalid_saved"); }
            LoadOriginal();
            previousRoute = provider.SelectedIndex;
            provider.SelectionChanged += delegate {
                if (loading) return;
                InvalidateModelProbe();
                if (dshProbe != null) dshProbe.Cancel();
                CancelAcpDiscovery();
                if (previousRoute == 7) RememberAcpDraft();
                loading = true;
                try { LoadSelectedRoute(); } finally { loading = false; }
                previousRoute = provider.SelectedIndex;
                UpdateRouteUi();
                if (provider.SelectedIndex == 7 && !AcpHasPath()) StartAcpDiscovery();
            };
            pairTarget.SelectionChanged += delegate { InvalidateModelProbe(); UpdateRouteUi(); };
            acpKind.SelectionChanged += delegate {
                InvalidateModelProbe(); UpdateRouteUi();
                if (loading || acpApplying) return;
                CancelAcpDiscovery();
                // Only an automatic draft may be discarded for a different vendor.
                if (acpAutoFilled && !acpPathLocked)
                {
                    acpApplying = true;
                    try { acpExecutable.Clear(); acpNode.Clear(); } finally { acpApplying = false; acpAutoFilled = false; }
                }
                StartAcpDiscovery();
            };
            acpExecutable.TextChanged += delegate { InvalidateModelProbe(); AcpPathEdited(); };
            acpNode.TextChanged += delegate { InvalidateModelProbe(); AcpPathEdited(); };
            Loaded += delegate { if (provider.SelectedIndex == 7 && !AcpHasPath()) StartAcpDiscovery(); };
            endpoint.TextChanged += delegate { if (!loading) { InvalidateModelProbe(); key.Clear(); } };
            model.TextChanged += delegate { InvalidateModelProbe(); };
            key.PasswordChanged += delegate { InvalidateModelProbe(); };
            save.Click += async delegate {
                if (provider.SelectedIndex == 7)
                {
                    CancelAcpDiscovery(); acpActionBusy = true; UpdateAcpDiscoveryControls();
                    save.IsEnabled = test.IsEnabled = remove.IsEnabled = provider.IsEnabled = acpKind.IsEnabled = acpExecutable.IsEnabled = acpNode.IsEnabled = acpBrowse.IsEnabled = acpNodeBrowse.IsEnabled = false;
                    try
                    {
                        if (acpKind.SelectedIndex < 0) { result.Text = T("acp_unavailable"); return; }
                        var expected = original;
                        string kind = acpKinds[acpKind.SelectedIndex], executable = acpExecutable.Text.Trim();
                        string node = acpNode.Text.Trim();
                        if (String.IsNullOrEmpty(node)) node = null;
                        var pins = await System.Threading.Tasks.Task.Run(() => {
                            string hash = node == null ? AcpAgentClient.Fingerprint(executable) : AcpAgentClient.FingerprintEntrypoint(executable);
                            string nodeHash = node == null ? null : AcpAgentClient.FingerprintNode(node);
                            return AcpAgentClient.ValidRoute(kind, executable, hash, node, nodeHash) ? new[] { hash, nodeHash } : null;
                        });
                        if (modelProbe.IsClosed) return;
                        if (pins == null) { result.Text = T("acp_unavailable"); return; }
                        if (MessageBox.Show(this, T("acp_risk") + "\n\n" + executable + "\nSHA-256: " + pins[0] + (node == null ? "" : "\n" + node + "\nSHA-256: " + pins[1]), T("acp_route"), MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes) return;
                        var saved = await System.Threading.Tasks.Task.Run(() => {
                            bool priorConsentRevoked;
                            var binding = PlannerSettings.SaveAcpLocal(expected, kind, executable, pins[0], out priorConsentRevoked, node, pins[1]);
                            return Tuple.Create(binding, priorConsentRevoked);
                        });
                        if (modelProbe.IsClosed) return;
                        original = saved.Item1;
                        acpPathLocked = true; acpAutoFilled = false; RememberAcpDraft();
                        result.Text = T("acp_saved") + (saved.Item2 ? "" : "\n" + I18n.T("dsh.revoke_failed"));
                    }
                    catch (PlannerConnectionException ex) { if (!modelProbe.IsClosed) result.Text = I18n.T(ex.ErrorKey); }
                    catch { if (!modelProbe.IsClosed) result.Text = T("acp_unavailable"); }
                    finally { acpActionBusy = false; if (!modelProbe.IsClosed) { save.IsEnabled = test.IsEnabled = remove.IsEnabled = provider.IsEnabled = acpKind.IsEnabled = acpExecutable.IsEnabled = acpNode.IsEnabled = acpBrowse.IsEnabled = acpNodeBrowse.IsEnabled = true; UpdateAcpDiscoveryControls(); } }
                    return;
                }
                if(provider.SelectedIndex==6)
                {
                    save.IsEnabled=test.IsEnabled=remove.IsEnabled=false;
                    try
                    {
                        var status=await ReadDshStatus();if(status==null||provider.SelectedIndex!=6)return;
                        if(MessageBox.Show(this,I18n.F("dsh.consent",status.Provider,status.Model+(String.IsNullOrEmpty(status.Effort)?"":" / "+status.Effort)),I18n.T("dsh.route"),MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)!=MessageBoxResult.Yes)return;
                        // Re-probe after the user's decision; no stale route may inherit approval.
                        var verified=await ReadDshStatus();if(verified==null||provider.SelectedIndex!=6||status.Generation!=verified.Generation||status.Provider!=verified.Provider||status.Model!=verified.Model||status.Effort!=verified.Effort||status.Identity!=verified.Identity){result.Text=I18n.T("dsh.changed");return;}
                        bool changed;
                        original = PlannerSettings.SaveDshLocal(original, verified, out changed);
                        result.Text = I18n.T("dsh.ready") + (changed ? "\n" + I18n.T("dsh.route_rebound") : "");
                    }
                    catch(PlannerConnectionException ex){result.Text=I18n.T(ex.ErrorKey);}
                    catch{result.Text=I18n.T("dsh.failed");}
                    finally{save.IsEnabled=test.IsEnabled=remove.IsEnabled=true;}
                    return;
                }
                try { if (NeedsPairTarget()) { result.Text = T("pair_select_required"); return; } var candidate = Candidate(); if (candidate.IsNativeCodex && !CodexExperimental.IsEnabled(candidate.CodexGeneration)) { result.Text=T("codex_disabled"); return; } bool priorConsentRevoked = candidate.SaveLocalReplacing(original); original = candidate; key.Clear(); result.Text = T("saved") + (priorConsentRevoked ? "" : "\n" + I18n.T("dsh.revoke_failed")); }
                catch(PlannerConnectionException ex){result.Text=I18n.T(ex.ErrorKey);}
                catch { result.Text = provider.SelectedIndex == 0 ? T("pair_invalid") : T("invalid"); }
            };
            test.Click += async delegate {
                if(provider.SelectedIndex==6){test.IsEnabled=save.IsEnabled=remove.IsEnabled=false;try{await ReadDshStatus();}finally{test.IsEnabled=save.IsEnabled=remove.IsEnabled=true;}return;}
                if (NeedsPairTarget()) { result.Text = T("pair_select_required"); return; }
                var candidate = Candidate(); if (candidate == null) { result.Text = T("acp_save_first"); return; } if (candidate.IsNativeCodex && !CodexExperimental.IsEnabled(candidate.CodexGeneration)) { result.Text=T("codex_disabled"); return; } if (!candidate.Valid()) { result.Text = provider.SelectedIndex == 0 ? T("pair_invalid") : T("invalid"); return; }
                CancelAcpDiscovery(); acpActionBusy = true; UpdateAcpDiscoveryControls();
                var operation = modelProbe.Begin();
                if (operation == null) { acpActionBusy = false; UpdateAcpDiscoveryControls(); return; }
                test.IsEnabled = save.IsEnabled = remove.IsEnabled = false; result.Text = candidate.IsNativeCodex ? T("codex_testing") : I18n.T("sidekick.planner_testing");
                try
                {
                    var check = await TextPlanner.TestConnection(candidate, operation.Token);
                    if (modelProbe.CanPublish(operation))
                        result.Text = I18n.T(check.MessageKey ?? "model_connection.connection_failed") + (candidate.IsNativeCodex && !String.IsNullOrEmpty(check.Message) ? ": " + check.Message : "");
                }
                catch { if (modelProbe.CanPublish(operation)) result.Text = T("connection_failed"); }
                finally
                {
                    modelProbe.Complete(operation); acpActionBusy = false; UpdateAcpDiscoveryControls();
                    if (!modelProbe.IsClosed) { test.IsEnabled = save.IsEnabled = remove.IsEnabled = true; if (provider.SelectedIndex == 7 && !AcpHasPath()) StartAcpDiscovery(); }
                }
            };
            remove.Click += async delegate {
                CancelAcpDiscovery(); acpActionBusy = true; UpdateAcpDiscoveryControls();
                test.IsEnabled = save.IsEnabled = remove.IsEnabled = false;
                try {
                    var expected = original;
                    // Commit local detach first; this is useful even if the old hub
                    // stopped or restarted. Stale editor rejection occurs before any RPC.
                    PlannerSettings.ClearLocalExpected(expected);
                    if (expected != null && expected.IsNativeCodex) { loadingConsent=true; nativeConsent.IsChecked=false; loadingConsent=false; }
                    original = new PlannerSettings(); acpDraftRemembered = false; LoadOriginal(); previousRoute = provider.SelectedIndex; result.Text = T("disconnected");
                    if (expected != null && expected.IsAgent)
                    {
                        string outcome = "pair_revoke_failed";
                        try
                        {
                            int port; string bearer;
                            if (DesktopView.TryReadHubEndpoint(out port, out bearer))
                            using (var cancel = new CancellationTokenSource(TimeSpan.FromSeconds(10)))
                            {
                                var reply = await new TextPlanner(port, bearer).Call("revoke", cancel.Token, new Dictionary<string, object> { { "code", expected.Model } });
                                var state = reply != null && reply.ContainsKey("state") ? Convert.ToString(reply["state"]) : "";
                                if (state == "revoked") outcome = reply.ContainsKey("unknown") && Object.Equals(reply["unknown"], true) ? "pair_revoke_unknown" : "disconnected";
                            }
                        }
                        catch { /* Local detach remains committed. Remote status is unknown. */ }
                        if (!modelProbe.IsClosed) result.Text = T(outcome);
                    }
                } catch(PlannerConnectionException ex){result.Text=I18n.T(ex.ErrorKey);} catch { result.Text = T("invalid_saved"); }
                finally { acpActionBusy = false; if (!modelProbe.IsClosed) { test.IsEnabled = save.IsEnabled = remove.IsEnabled = true; UpdateAcpDiscoveryControls(); } }
            };
            close.Click += delegate { Close(); }; Closed += delegate { modelProbe.Close(); CancelAcpDiscovery(); if(dshProbe!=null)dshProbe.Cancel(); key.Clear(); original = null; };
            if (owner != null) DialogTheme.Apply(this, owner, Title);
        }
        private void InvalidateModelProbe()
        {
            if (loading || modelProbe.IsClosed) return;
            modelProbe.Invalidate();
            result.Text = "";
        }
        private static Button Button(string label) { return DesignSystem.ActionButton(label); }
        private static TextBlock AddField(StackPanel panel, string label, Control input)
        {
            var title = new TextBlock { Text = label, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 8), TextWrapping = TextWrapping.Wrap };
            panel.Children.Add(title);
            input.Margin = new Thickness(0, 0, 0, 16); input.MinHeight = input.Height = 40;
            input.Padding = new Thickness(12, 8, 12, 8);
            AutomationProperties.SetLabeledBy(input, title); AutomationProperties.SetName(input, label);
            panel.Children.Add(input); return title;
        }
        private LocalAgentKind? SelectedPairSnippetKind()
        {
            string name = pairTarget.SelectedItem as string;
            AgentPlannerCapability agent;
            return name != null && pairChoices.TryGetValue(name, out agent) &&
                LocalAgentConnector.SupportsPairSnippet(agent.Kind) ? (LocalAgentKind?)agent.Kind : null;
        }
        private void UpdateRouteUi()
        {
            bool pair = provider.SelectedIndex == 0;
            bool native = provider.SelectedIndex == 5;
            bool dsh = provider.SelectedIndex == 6;
            bool acp = provider.SelectedIndex == 7;
            var httpVisibility = pair || native || dsh || acp ? Visibility.Collapsed : Visibility.Visible;
            endpoint.Visibility = endpointLabel.Visibility = model.Visibility = modelLabel.Visibility = httpVisibility;
            endpoint.IsEnabled = model.IsEnabled = !pair && !native && !dsh && !acp;
            key.Visibility = secretLabel.Visibility = native || dsh || acp ? Visibility.Collapsed : Visibility.Visible;
            acpKind.Visibility = acpKindLabel.Visibility = acpExecutable.Visibility = acpExecutableLabel.Visibility = acpBrowse.Visibility = acpNode.Visibility = acpNodeLabel.Visibility = acpNodeBrowse.Visibility = acp ? Visibility.Visible : Visibility.Collapsed;
            acpDiscoveryPanel.Visibility = acp ? Visibility.Visible : Visibility.Collapsed;
            UpdateAcpDiscoveryControls();
            pairTarget.Visibility = pairTargetLabel.Visibility = pair ? Visibility.Visible : Visibility.Collapsed;
            secretLabel.Text = pair ? I18n.T("bar.code") : T("key");
            AutomationProperties.SetName(key, secretLabel.Text);
            var snippetKind = SelectedPairSnippetKind();
            string pairHint = pairTarget.SelectedIndex < 0 ? "" :
                (snippetKind == LocalAgentKind.Continue ? T("pair_setup_continue") :
                (snippetKind.HasValue ? T("pair_setup_hint") : T("pair_setup_manual")));
            routeHint.Text = acp ? T("acp_hint") + (acpKind.SelectedIndex >= 0 && acpKinds[acpKind.SelectedIndex] == "grok" ? "\n" + T("acp_grok_hint") : "") : dsh ? I18n.T("dsh.hint") + (original!=null&&original.IsDsh ? "\n"+ I18n.F("dsh.saved_route",original.DshProvider,original.DshModel) : "") : native ? T("codex_text_only") : pair ? (pairTarget.SelectedIndex < 0 ? T("pair_select_required") + "\n\n" : I18n.F("model_connection.pair_chosen", pairTarget.SelectedItem) + "\n\n") + pairHint : T("key_hint");
            copySetup.Visibility = pair ? Visibility.Visible : Visibility.Collapsed;
            copySetup.IsEnabled = pair && setupAvailable && pairTarget.SelectedIndex >= 0;
        }
        private string SelectedPairVendor()
        {
            if (pairTarget.SelectedIndex < 0) return null;
            var label = pairTarget.SelectedItem as string;
            return label == T("pair_other") ? "other" : label;
        }
        private bool NeedsPairTarget()
        {
            // A newly entered code must have an explicit user-selected setup target.
            // Unchanged previously saved code may be retained, still never displayed.
            if (provider.SelectedIndex != 0) return false;
            string vendor = SelectedPairVendor();
            if (vendor == null) return key.Password.Length > 0 || original == null || !original.IsAgent || !original.Valid();
            return original != null && original.IsAgent && !String.Equals(original.PairVendor, vendor, StringComparison.Ordinal) && (key.Password.Length == 0 || key.Password.Trim() == original.Model);
        }
        private void LoadSelectedRoute()
        {
            key.Clear();
            int selected = provider.SelectedIndex == 7 ? 8 : provider.SelectedIndex == 6 ? 7 : provider.SelectedIndex == 5 ? 6 : provider.SelectedIndex == 0 ? 5 : provider.SelectedIndex;
            bool restore = original != null && original.Valid() && original.Provider == selected;
            if (selected == 8 && acpDraftRemembered)
            {
                acpKind.SelectedIndex = acpDraftKind; acpExecutable.Text = acpDraftExecutable; acpNode.Text = acpDraftNode;
                acpPathLocked = acpDraftLocked; acpAutoFilled = acpDraftAutoFilled;
            }
            else
            {
                // Preserve even an invalid/stale saved ACP path for explicit correction.
                bool savedAcp = selected == 8 && original != null && original.IsAcp;
                acpKind.SelectedIndex = savedAcp ? Array.IndexOf(acpKinds, original.AcpKind) : -1;
                acpExecutable.Text = savedAcp ? original.AcpExecutable ?? "" : "";
                acpNode.Text = savedAcp ? original.AcpNodeExecutable ?? "" : "";
                acpPathLocked = savedAcp; acpAutoFilled = false;
            }
            endpoint.Text = restore ? original.Endpoint : DefaultEndpoints[Math.Min(4,Math.Max(0,provider.SelectedIndex))];
            model.Text = restore && !original.IsAgent && !original.IsNativeCodex && !original.IsDsh && !original.IsAcp ? original.Model : "";
        }
        private bool AcpHasPath() { return !String.IsNullOrWhiteSpace(acpExecutable.Text) || !String.IsNullOrWhiteSpace(acpNode.Text); }
        private void RememberAcpDraft()
        {
            acpDraftRemembered = true; acpDraftKind = acpKind.SelectedIndex; acpDraftExecutable = acpExecutable.Text; acpDraftNode = acpNode.Text;
            acpDraftLocked = acpPathLocked; acpDraftAutoFilled = acpAutoFilled;
        }
        private void CancelAcpDiscovery(bool clearResults = true)
        {
            ++acpDiscoveryRevision;
            var cancellation = acpDiscoveryCancellation; acpDiscoveryCancellation = null;
            if (cancellation != null) CancelScanToken(cancellation);
            if (clearResults) { acpCandidates.Items.Clear(); acpDiscoveryStatus.Text = ""; }
            UpdateAcpDiscoveryControls();
        }
        private static void CancelScanToken(CancellationTokenSource cancellation)
        {
            // The background completion owns disposal. A simultaneous
            // completion may have disposed the token immediately before cancel.
            lock (cancellation) { try { cancellation.Cancel(); } catch (ObjectDisposedException) { } }
        }
        private void AcpPathEdited()
        {
            if (loading || acpApplying || provider.SelectedIndex != 7) return;
            CancelAcpDiscovery(false); acpPathLocked = AcpHasPath(); acpAutoFilled = false;
            RefreshAcpPathStatus();
        }
        private void RefreshAcpPathStatus()
        {
            if (AcpHasPath() || acpPathLocked) acpDiscoveryStatus.Text = T("acp_discover_preserve");
            else if (acpCandidates.Items.Count > 0) { int valid = 0; foreach (ListBoxItem row in acpCandidates.Items) if (!((AcpDiscovery.Candidate)row.Tag).Blocked) valid++; acpDiscoveryStatus.Text = T(valid == 0 ? "acp_discover_blocked_only" : valid == 1 ? "acp_discover_found" : "acp_discover_multiple"); }
            else acpDiscoveryStatus.Text = "";
            UpdateAcpDiscoveryControls();
        }
        private void UpdateAcpDiscoveryControls()
        {
            if (acpRefresh == null || acpChoose == null) return;
            var row = acpCandidates.SelectedItem as ListBoxItem;
            bool available = !acpActionBusy && provider.SelectedIndex == 7 && !modelProbe.IsClosed;
            acpRefresh.IsEnabled = available;
            acpChoose.IsEnabled = available && row != null && !((AcpDiscovery.Candidate)row.Tag).Blocked && !AcpHasPath() && !acpPathLocked;
        }
        private void ApplyAcpCandidate(AcpDiscovery.Candidate candidate, bool explicitChoice)
        {
            int kind = Array.IndexOf(acpKinds, candidate.Kind);
            if (candidate.Blocked || kind < 0 || candidate.Kind == "custom" || acpActionBusy || modelProbe.IsClosed || provider.SelectedIndex != 7 || AcpHasPath() || acpPathLocked) return;
            acpApplying = true;
            try
            {
                acpKind.SelectedIndex = kind; acpExecutable.Text = candidate.Executable; acpNode.Text = candidate.NodeExecutable ?? "";
                acpPathLocked = explicitChoice; acpAutoFilled = !explicitChoice;
            }
            finally { acpApplying = false; }
            acpDiscoveryStatus.Text = T("acp_discover_found"); UpdateAcpDiscoveryControls();
        }
        private async void StartAcpDiscovery()
        {
            if (provider.SelectedIndex != 7 || acpActionBusy || modelProbe.IsClosed) return;
            CancelAcpDiscovery(); int revision = acpDiscoveryRevision;
            int selected = acpKind.SelectedIndex;
            if (selected >= 0 && acpKinds[selected] == "custom") { acpDiscoveryStatus.Text = T("acp_discover_none"); return; }
            string requestedKind = selected >= 0 ? acpKinds[selected] : null;
            acpDiscoveryStatus.Text = T("acp_discover_scanning");
            try
            {
                // At most one scanner per editor. A timed out or superseded
                // synchronous filesystem probe may finish late but never publish.
                var previous = acpDiscoveryWorker;
                if (previous != null && !previous.IsCompleted)
                {
                    if (await Task.WhenAny(previous, Task.Delay(5000)) != previous)
                    { if (CanPublishAcp(revision)) acpDiscoveryStatus.Text = T("acp_discover_failed"); return; }
                }
                if (!CanPublishAcp(revision)) return;
                var cancellation = new CancellationTokenSource(); acpDiscoveryCancellation = cancellation;
                var token = cancellation.Token;
                var worker = Task.Run(() => requestedKind == null ? findAllAcp(token) : findAcp(requestedKind, token), token);
                acpDiscoveryWorker = worker;
                // Observe all terminal states even when the UI discarded the
                // scan. Only completion disposes its token, never a new scan.
                worker.ContinueWith(t => { GC.KeepAlive(t.Exception); lock (cancellation) { cancellation.Dispose(); } }, TaskScheduler.Default);
                if (await Task.WhenAny(worker, Task.Delay(5000)) != worker)
                { CancelScanToken(cancellation); if (CanPublishAcp(revision)) acpDiscoveryStatus.Text = T("acp_discover_failed"); return; }
                var candidates = await worker;
                if (!CanPublishAcp(revision)) return;
                int eligible = 0, blocked = 0; AcpDiscovery.Candidate single = null;
                foreach (var candidate in candidates)
                {
                    int kind = Array.IndexOf(acpKinds, candidate.Kind);
                    if (kind < 0 || candidate.Kind == "custom" || (selected >= 0 && kind != selected)) continue;
                    string sourceKey = candidate.Source == "path" ? "acp_discover_source_path" : candidate.Source == "known-install" ? "acp_discover_source_known" : candidate.Source == "node-package" ? "acp_discover_source_node" : "acp_discover_source_unknown";
                    if (candidate.Blocked) blocked++; else { eligible++; single = candidate; }
                    acpCandidates.Items.Add(new ListBoxItem { Tag = candidate, IsEnabled = !candidate.Blocked,
                        Content = new TextBlock { TextWrapping = TextWrapping.Wrap, Text = Convert.ToString(acpKind.Items[kind]) + " · " + T(sourceKey) + (candidate.Blocked ? " · " + T("acp_discover_blocked") : "") + "\n" + candidate.Executable + (String.IsNullOrEmpty(candidate.NodeExecutable) ? "" : "\nNode: " + candidate.NodeExecutable) } });
                }
                if (AcpHasPath() || acpPathLocked) acpDiscoveryStatus.Text = T("acp_discover_preserve");
                else if (eligible == 1) ApplyAcpCandidate(single, false);
                else acpDiscoveryStatus.Text = T(eligible == 0 ? (blocked == 0 ? "acp_discover_none" : "acp_discover_blocked_only") : "acp_discover_multiple");
                UpdateAcpDiscoveryControls();
            }
            catch { if (CanPublishAcp(revision)) acpDiscoveryStatus.Text = T("acp_discover_failed"); }
        }
        private bool CanPublishAcp(int revision)
        {
            return revision == acpDiscoveryRevision && provider.SelectedIndex == 7 && !acpActionBusy && !modelProbe.IsClosed;
        }
        private void LoadOriginal()
        {
            loading = true;
            try
            {
                provider.SelectedIndex = original.IsAcp ? 7 : original.IsDsh ? 6 : original.IsNativeCodex ? 5 : original.Provider >= 1 && original.Provider <= 4 ? original.Provider : 0;
                pairTarget.SelectedItem = original.IsAgent ? (original.PairVendor == "other" ? T("pair_other") : original.PairVendor) : null;
                LoadSelectedRoute(); UpdateRouteUi();
            }
            finally { loading = false; }
        }
        private async System.Threading.Tasks.Task<DshHostClient.Status> ReadDshStatus()
        {
            if(dshProbe!=null)dshProbe.Cancel();var operation=new CancellationTokenSource();dshProbe=operation;
            try{var status=await DshHostClient.ProbeStatus(operation.Token);if(operation.IsCancellationRequested||provider.SelectedIndex!=6)return null;result.Text=I18n.F("dsh.status",status.Provider,status.Model+(String.IsNullOrEmpty(status.Effort)?"":" / "+status.Effort),I18n.T(status.AsrReady&&status.Asr?"dsh.asr_ready":"dsh.asr_unavailable"));return status.Plan?status:null;}
            catch(PlannerConnectionException ex){if(!operation.IsCancellationRequested)result.Text=I18n.T(ex.ErrorKey);return null;}
            catch(OperationCanceledException){return null;}
            catch{if(!operation.IsCancellationRequested)result.Text=I18n.T("dsh.failed");return null;}
            finally{if(dshProbe==operation)dshProbe=null;operation.Dispose();}
        }
        private PlannerSettings Candidate()
        {
            PlannerSettings previous = null;
            try { var current = PlannerSettings.ReadLocal(); if (PlannerSettings.SameRoute(original, current)) previous = current; } catch { }
            if (provider.SelectedIndex == 7)
            {
                return previous != null && previous.IsAcp && acpKind.SelectedIndex >= 0 && previous.AcpKind == acpKinds[acpKind.SelectedIndex] && previous.AcpExecutable == acpExecutable.Text.Trim() && (previous.AcpNodeExecutable ?? "") == acpNode.Text.Trim() ? previous : null;
            }
            if (provider.SelectedIndex == 5) return new PlannerSettings { Provider=6, Model="Codex", Endpoint="", Key="", Pixels=false, CodexGeneration=CodexExperimental.CurrentGeneration() };
            int selected = provider.SelectedIndex == 0 ? 5 : provider.SelectedIndex;
            var candidate = PlannerSettings.FromEditor(selected, endpoint.Text.Trim(), model.Text.Trim(), key.Password.Trim(), false, previous);
            if (candidate.IsAgent && SelectedPairVendor() != null) candidate.PairVendor = SelectedPairVendor();
            return candidate;
        }

    }
}
