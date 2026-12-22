using System;
using System.Threading;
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
        internal LocalModelConnectionWindow(Window owner, IEnumerable<AgentPlannerCapability> agents = null, string runtimeRoot = null)
        {
            Owner = owner; Title = T("title"); ShowInTaskbar = false; WindowStartupLocation = WindowStartupLocation.CenterOwner;
            Width = Math.Min(600, SystemParameters.WorkArea.Width - 24); MaxHeight = SystemParameters.WorkArea.Height - 24; SizeToContent = SizeToContent.Height;
            Background = Paint.Brush("#F3F1E8"); Foreground = Paint.Brush("#1E322B");
            var panel = new StackPanel { Margin = new Thickness(24, 16, 24, 16) };
            panel.Children.Add(new TextBlock { Text = T("intro"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 8) });
            provider.ItemsSource = new[] { T("paired_agent"), T("api_fallback") + " · OpenAI", T("api_fallback") + " · DeepSeek", T("api_fallback") + " · Alibaba Cloud", T("api_fallback") + " · " + T("custom"), T("codex_route"), I18n.T("dsh.route") };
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
                    if (!chosen.HasValue || !setupAvailable) return;
                    string python = Path.Combine(runtimeRoot, ".venv", "Scripts", "python.exe");
                    if (!File.Exists(python)) { result.Text = T("pair_setup_missing"); return; }
                    // User-triggered copy only. Never write third-party Agent config or import keys.
                    Clipboard.SetText(LocalAgentConnector.PairSnippet(chosen.Value, python)); result.Text = T("pair_setup_copied");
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
            provider.SelectionChanged += delegate {
                if (loading) return;
                InvalidateModelProbe();
                if (dshProbe != null) dshProbe.Cancel();
                LoadSelectedRoute();
                UpdateRouteUi();
            };
            pairTarget.SelectionChanged += delegate { InvalidateModelProbe(); UpdateRouteUi(); };
            endpoint.TextChanged += delegate { if (!loading) { InvalidateModelProbe(); key.Clear(); } };
            model.TextChanged += delegate { InvalidateModelProbe(); };
            key.PasswordChanged += delegate { InvalidateModelProbe(); };
            save.Click += async delegate {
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
                var candidate = Candidate(); if (candidate.IsNativeCodex && !CodexExperimental.IsEnabled(candidate.CodexGeneration)) { result.Text=T("codex_disabled"); return; } if (!candidate.Valid()) { result.Text = provider.SelectedIndex == 0 ? T("pair_invalid") : T("invalid"); return; }
                var operation = modelProbe.Begin();
                if (operation == null) return;
                test.IsEnabled = save.IsEnabled = remove.IsEnabled = false; result.Text = I18n.T("sidekick.planner_testing");
                try
                {
                    var check = await TextPlanner.TestConnection(candidate, operation.Token);
                    if (modelProbe.CanPublish(operation))
                        result.Text = I18n.T(check.MessageKey ?? "model_connection.connection_failed");
                }
                catch { if (modelProbe.CanPublish(operation)) result.Text = T("connection_failed"); }
                finally
                {
                    modelProbe.Complete(operation);
                    if (!modelProbe.IsClosed) test.IsEnabled = save.IsEnabled = remove.IsEnabled = true;
                }
            };
            remove.Click += delegate { try { if(original!=null&&original.IsDsh)DshHostClient.Disable(); if (original != null && original.IsNativeCodex) { CodexExperimental.Disable(); loadingConsent=true; nativeConsent.IsChecked=false; loadingConsent=false; } PlannerSettings.ClearLocal(); original = new PlannerSettings(); LoadOriginal(); result.Text = T("disconnected"); } catch(PlannerConnectionException ex){result.Text=I18n.T(ex.ErrorKey);} catch { result.Text = T("invalid_saved"); } };
            close.Click += delegate { Close(); }; Closed += delegate { modelProbe.Close(); if(dshProbe!=null)dshProbe.Cancel(); key.Clear(); original = null; };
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
            var httpVisibility = pair || native || dsh ? Visibility.Collapsed : Visibility.Visible;
            endpoint.Visibility = endpointLabel.Visibility = model.Visibility = modelLabel.Visibility = httpVisibility;
            endpoint.IsEnabled = model.IsEnabled = !pair && !native && !dsh;
            key.Visibility = secretLabel.Visibility = native || dsh ? Visibility.Collapsed : Visibility.Visible;
            pairTarget.Visibility = pairTargetLabel.Visibility = pair ? Visibility.Visible : Visibility.Collapsed;
            secretLabel.Text = pair ? I18n.T("bar.code") : T("key");
            AutomationProperties.SetName(key, secretLabel.Text);
            var snippetKind = SelectedPairSnippetKind();
            string pairHint = pairTarget.SelectedIndex < 0 ? "" :
                (snippetKind == LocalAgentKind.Continue ? T("pair_setup_continue") :
                (snippetKind.HasValue ? T("pair_setup_hint") : T("pair_setup_manual")));
            routeHint.Text = dsh ? I18n.T("dsh.hint") + (original!=null&&original.IsDsh ? "\n"+ I18n.F("dsh.saved_route",original.DshProvider,original.DshModel) : "") : native ? T("codex_text_only") : pair ? (pairTarget.SelectedIndex < 0 ? T("pair_select_required") + "\n\n" : I18n.F("model_connection.pair_chosen", pairTarget.SelectedItem) + "\n\n") + pairHint : T("key_hint");
            copySetup.Visibility = pair ? Visibility.Visible : Visibility.Collapsed;
            copySetup.IsEnabled = pair && setupAvailable && snippetKind.HasValue;
        }
        private bool NeedsPairTarget()
        {
            // A newly entered code must have an explicit user-selected setup target.
            // Unchanged previously saved code may be retained, still never displayed.
            return provider.SelectedIndex == 0 && pairTarget.SelectedIndex < 0 && (key.Password.Length > 0 || original == null || !original.IsAgent || !original.Valid());
        }
        private void LoadSelectedRoute()
        {
            key.Clear();
            int selected = provider.SelectedIndex == 6 ? 7 : provider.SelectedIndex == 5 ? 6 : provider.SelectedIndex == 0 ? 5 : provider.SelectedIndex;
            bool restore = original != null && original.Valid() && original.Provider == selected;
            endpoint.Text = restore ? original.Endpoint : DefaultEndpoints[Math.Min(4,Math.Max(0,provider.SelectedIndex))];
            model.Text = restore && !original.IsAgent && !original.IsNativeCodex && !original.IsDsh ? original.Model : "";
        }
        private void LoadOriginal()
        {
            loading = true;
            try
            {
                provider.SelectedIndex = original.IsDsh ? 6 : original.IsNativeCodex ? 5 : original.Provider >= 1 && original.Provider <= 4 ? original.Provider : 0;
                pairTarget.SelectedIndex = -1;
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
            if (provider.SelectedIndex == 5) return new PlannerSettings { Provider=6, Model="Codex", Endpoint="", Key="", Pixels=false, CodexGeneration=CodexExperimental.CurrentGeneration() };
            int selected = provider.SelectedIndex == 0 ? 5 : provider.SelectedIndex;
            return PlannerSettings.FromEditor(selected, endpoint.Text.Trim(), model.Text.Trim(), key.Password.Trim(), false, previous);
        }

    }
}
