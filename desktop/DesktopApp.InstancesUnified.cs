using System;
using System.Collections.Generic;
using System.Globalization;
using System.Threading.Tasks;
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
        private bool unifiedInstancesMounted;
        private StackPanel unifiedInstancesRoot;
        private TextBlock unifiedInstancesSummaryText;
        private ComboBox unifiedInstancesAppFilter;
        private WrapPanel unifiedInstancesCardsWrap;
        private TextBlock unifiedInstancesPresetStatusText;
        private string unifiedInstancesSelectedKind = "";
        private bool unifiedInstancesSyncingFilter;
        private List<WebMcpMemberItem> cachedWebMcpMembers = new List<WebMcpMemberItem>();
        private bool webMcpMembersFetchBusy;
        private DateTime webMcpMembersLastFetchUtc = DateTime.MinValue;
        private bool webMcpShowRevokedSection;
        private string lastInstancesRenderSig;
        private static readonly object runningAgentKindsLock = new object();
        private static DateTime runningAgentKindsCacheUtc = DateTime.MinValue;
        private static HashSet<string> runningAgentKindsCache = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        private static HashSet<string> GetRunningLocalAgentKindsSnapshot()
        {
            lock (runningAgentKindsLock)
            {
                if ((DateTime.UtcNow - runningAgentKindsCacheUtc).TotalSeconds < 2.5)
                    return runningAgentKindsCache;
                var found = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                try
                {
                    var procs = System.Diagnostics.Process.GetProcesses();
                    for (int i = 0; i < procs.Length; i++)
                    {
                        var p = procs[i];
                        try
                        {
                            string n = (p.ProcessName ?? "").Trim().ToLowerInvariant();
                            if (n.Length == 0 ||
                                n.IndexOf("updateservice", StringComparison.Ordinal) >= 0 ||
                                n.IndexOf("crashpad", StringComparison.Ordinal) >= 0 ||
                                n.IndexOf("sandbox", StringComparison.Ordinal) >= 0)
                                continue;
                            if (n == "codex" || n == "codex-app") found.Add("codex");
                            else if (n == "antigravity") found.Add("antigravity");
                            else if (n == "claude") found.Add("claude-code");
                            else if (n == "cursor") found.Add("cursor");
                            else if (n == "trae") found.Add("trae");
                            else if (n == "trae cn") found.Add("trae-cn");
                            else if (n == "qoder" || n == "qoder launcher") found.Add("qoder");
                            else if (n == "qoder cn" || n == "qoder cn launcher") found.Add("qoder-cn");
                            else if (n == "opencode" || n == "opencode-cli") found.Add("opencode");
                            else if (n == "workbuddy") found.Add("workbuddy");
                            else if (n == "codebuddy") found.Add("codebuddy");
                            else if (n == "deepseek harness" || n == "deepseek-harness-desktop" || n == "dsh") found.Add("dsh");
                            else if (n == "windsurf") found.Add("windsurf");
                            else if (n == "gemini") found.Add("gemini-cli");
                        }
                        catch { }
                        finally
                        {
                            try { p.Dispose(); } catch { }
                        }
                    }
                }
                catch { }
                runningAgentKindsCache = found;
                runningAgentKindsCacheUtc = DateTime.UtcNow;
                return found;
            }
        }

        private bool IsLocalInstanceAlive(LocalAgentDescriptor agent, string slug)
        {
            if (agent == null) return false;
            if (agent.IsRunning) return true;
            if (IsInstanceAliveInInteropSnapshot(agent, slug)) return true;
            if ((agent.IsDefaultInstance || !agent.IsProfileBound) && !string.IsNullOrEmpty(slug))
            {
                if (GetRunningLocalAgentKindsSnapshot().Contains(slug))
                    return true;
            }
            return false;
        }

        private void MountUnifiedInstancesView()
        {
            if (unifiedInstancesMounted) return;
            var localPage = Find<StackPanel>("SettingsLocalAgentPage");
            if (localPage == null) return;
            unifiedInstancesMounted = true;

            // Hide legacy stacked row card visually while keeping all XAML x:Name controls mounted.
            var legacyCard = Find<UIElement>("LocalAgentCard");
            if (legacyCard != null) legacyCard.Visibility = Visibility.Collapsed;

            unifiedInstancesRoot = new StackPanel { Margin = new Thickness(0, 0, 0, 12) };
            RegisterUnifiedName("UnifiedInstancesRoot", unifiedInstancesRoot);

            // Top bar card: Title + count + App Filter + Interop Matrix Presets + Refresh + Add Instance
            var headerCard = NewDsCard(new Thickness(18, 14, 18, 14));
            headerCard.Margin = new Thickness(0, 0, 0, 14);
            var hStack = new StackPanel();

            var topRow = new DockPanel { LastChildFill = true };
            var rightBtns = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };

            var refreshBtn = new Button
            {
                Content = UiStr("inst.refresh", "刷新"),
                FontSize = 12,
                MinHeight = 32,
                Padding = new Thickness(12, 4, 12, 4),
                Margin = new Thickness(0, 0, 8, 0)
            };
            SetDynamicStyle(refreshBtn, "DsButtonBase");
            refreshBtn.Click += delegate
            {
                try { RefreshLocalAgents(true); } catch { }
                try { RefreshQuotaOverview(true); } catch { }
                RenderUnifiedInstancesPage();
            };

            var addBtn = new Button
            {
                Content = UiStr("inst.add_instance", "+ 添加实例"),
                FontSize = 12,
                MinHeight = 32,
                Padding = new Thickness(14, 4, 14, 4)
            };
            SetDynamicStyle(addBtn, "DsPrimaryButton");
            addBtn.Click += delegate
            {
                try { ShowAddInstanceDirectoryDialog(); } catch { }
                RenderUnifiedInstancesPage();
            };
            RegisterUnifiedName("UnifiedInstancesAddButton", addBtn);
            rightBtns.Children.Add(refreshBtn);
            rightBtns.Children.Add(addBtn);
            DockPanel.SetDock(rightBtns, Dock.Right);
            topRow.Children.Add(rightBtns);

            var titleWrap = new WrapPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            var titleTb = new TextBlock
            {
                Text = UiStr("inst.page_title", "本地 Agent 实例"),
                FontSize = 16,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(0, 0, 10, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            titleTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            titleWrap.Children.Add(titleTb);
            var summaryPill = NewPillBadge(UiFmt("inst.summary_fmt", "{0} 个已检测 · {1} 在线", 0, 0), out unifiedInstancesSummaryText);
            titleWrap.Children.Add(summaryPill);
            topRow.Children.Add(titleWrap);
            hStack.Children.Add(topRow);

            // Second row: App Filter + Interop Matrix Presets
            var filterRow = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 12, 0, 0) };

            var presetWrap = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            var presetLabel = new TextBlock
            {
                Text = UiStr("inst.matrix_preset_label", "互通矩阵预设："),
                FontSize = 12,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 6, 0)
            };
            presetLabel.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            presetWrap.Children.Add(presetLabel);

            string[][] presets = new string[][] {
                new string[] { "disable_all", UiStr("inst.preset_off", "全关") },
                new string[] { "message", UiStr("inst.preset_message", "仅消息") },
                new string[] { "delegate", UiStr("inst.preset_delegate", "协同委派") },
                new string[] { "star", UiStr("inst.preset_swarm", "蜂群全开") }
            };
            for (int i = 0; i < presets.Length; i++)
            {
                string act = presets[i][0];
                string lbl = presets[i][1];
                var pBtn = new Button
                {
                    Content = lbl,
                    FontSize = 11.5,
                    MinHeight = 28,
                    Padding = new Thickness(10, 2, 10, 2),
                    Margin = new Thickness(0, 0, 4, 0)
                };
                SetDynamicStyle(pBtn, act == "delegate" ? "DsSoftButton" : "DsButtonBase");
                string capAct = act;
                pBtn.Click += delegate { ApplyQuickInteropMatrixPreset(capAct); };
                presetWrap.Children.Add(pBtn);
            }
            DockPanel.SetDock(presetWrap, Dock.Right);
            filterRow.Children.Add(presetWrap);

            var filterLeft = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            var filterLbl = new TextBlock
            {
                Text = UiStr("inst.filter_app", "按应用筛选："),
                FontSize = 12,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 6, 0)
            };
            filterLbl.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            unifiedInstancesAppFilter = new ComboBox
            {
                MinWidth = 148,
                MinHeight = 30
            };
            unifiedInstancesAppFilter.SelectionChanged += delegate
            {
                if (unifiedInstancesSyncingFilter) return;
                var item = unifiedInstancesAppFilter.SelectedItem as ComboBoxItem;
                unifiedInstancesSelectedKind = item != null ? Convert.ToString(item.Tag) : "";
                RenderUnifiedInstancesPage();
            };
            RegisterUnifiedName("UnifiedInstancesAppFilter", unifiedInstancesAppFilter);
            filterLeft.Children.Add(filterLbl);
            filterLeft.Children.Add(unifiedInstancesAppFilter);
            filterRow.Children.Add(filterLeft);

            hStack.Children.Add(filterRow);
            unifiedInstancesPresetStatusText = new TextBlock
            {
                Text = "",
                FontSize = 11.5,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 8, 0, 0),
                Visibility = Visibility.Collapsed
            };
            unifiedInstancesPresetStatusText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            RegisterUnifiedName("UnifiedInstancesPresetStatusText", unifiedInstancesPresetStatusText);
            hStack.Children.Add(unifiedInstancesPresetStatusText);
            headerCard.Child = hStack;
            unifiedInstancesRoot.Children.Add(headerCard);

            // Per-instance cards container (NEVER aggregated by app!)
            unifiedInstancesCardsWrap = new WrapPanel { Orientation = Orientation.Horizontal };
            RegisterUnifiedName("UnifiedInstancesCardsWrap", unifiedInstancesCardsWrap);
            unifiedInstancesRoot.Children.Add(unifiedInstancesCardsWrap);

            localPage.Children.Insert(0, unifiedInstancesRoot);
            RenderUnifiedInstancesPage();
        }

        private void ShowUnifiedInstancesPresetStatus(string message, bool isError)
        {
            if (unifiedInstancesPresetStatusText == null) return;
            unifiedInstancesPresetStatusText.Text = message ?? "";
            unifiedInstancesPresetStatusText.SetResourceReference(TextBlock.ForegroundProperty, isError ? "StatusDangerInk" : "StatusOkInk");
            unifiedInstancesPresetStatusText.Visibility = string.IsNullOrEmpty(message) ? Visibility.Collapsed : Visibility.Visible;
        }

        private static bool BuildQuickInteropPresetRequest(
            string presetAction,
            Dictionary<string, object> snapshot,
            out string route,
            out Dictionary<string, object> body,
            out bool enableSwarmAfter,
            out string confirmTitle,
            out string confirmMessage,
            out string blockedMessage)
        {
            route = "";
            body = null;
            enableSwarmAfter = false;
            confirmTitle = I18n.T("collab.risk_confirm_title");
            confirmMessage = "";
            blockedMessage = "";

            if (string.Equals(presetAction, "disable_all", StringComparison.Ordinal))
            {
                route = "/_hub/admin/interop/matrix/disable-all";
                body = new Dictionary<string, object>();
                return true;
            }

            var nodes = new List<string>();
            var names = new Dictionary<string, string>(StringComparer.Ordinal);
            string preferredMain = "";
            if (snapshot != null)
            {
                var arr = JsonArray(snapshot, "nodes");
                if (arr != null)
                {
                    foreach (var obj in arr)
                    {
                        var n = obj as Dictionary<string, object>;
                        if (n == null) continue;
                        string fp = JsonString(n, "fingerprint") ?? "";
                        if (string.IsNullOrEmpty(fp)) continue;
                        nodes.Add(fp);
                        string dname = JsonString(n, "display_name");
                        names[fp] = !string.IsNullOrEmpty(dname) ? dname : fp;
                        string status = (JsonString(n, "status") ?? "").ToLowerInvariant();
                        if (string.IsNullOrEmpty(preferredMain) && status != "offline")
                            preferredMain = fp;
                    }
                }
            }
            nodes.Sort(StringComparer.Ordinal);
            if (nodes.Count < 2)
            {
                blockedMessage = UiStr("inst.preset_need_two", "至少需要 2 个已连接节点才能应用互通矩阵预设。");
                return false;
            }
            if (string.Equals(presetAction, "delegate", StringComparison.Ordinal) &&
                (snapshot == null || !JsonBool(snapshot, "delegate_tier_enabled")))
            {
                blockedMessage = I18n.T("collab.level_delegate_unavailable");
                return false;
            }

            long rev = snapshot != null ? JsonLong(snapshot, "matrix_revision") : 0L;
            route = "/_hub/admin/interop/matrix/preset";
            body = new Dictionary<string, object>
            {
                { "revision", rev },
                { "preset", presetAction },
                { "nodes", nodes.ToArray() },
                { "risk_acknowledged", true }
            };

            if (string.Equals(presetAction, "star", StringComparison.Ordinal))
            {
                string mainFp = !string.IsNullOrEmpty(preferredMain) ? preferredMain : nodes[0];
                string mainName = names.ContainsKey(mainFp) ? names[mainFp] : mainFp;
                body["main"] = mainFp;
                enableSwarmAfter = true;
                confirmMessage = UiFmt("inst.preset_star_detail_fmt", "将以 {0} 为主助手，开启主助手与各成员的双向消息互通，并启用蜂群模式。", mainName)
                    + "\n" + I18n.T("v46.risk");
            }
            else if (string.Equals(presetAction, "delegate", StringComparison.Ordinal))
            {
                confirmMessage = I18n.T("v46.delegate") + "\n" + I18n.T("v46.risk");
            }
            else
            {
                confirmMessage = I18n.T("v46.message") + "\n" + I18n.T("v46.risk");
            }
            return true;
        }

        private void ApplyQuickInteropMatrixPreset(string presetAction)
        {
            string route;
            Dictionary<string, object> body;
            bool enableSwarmAfter;
            string confirmTitle;
            string confirmMessage;
            string blockedMessage;
            if (!BuildQuickInteropPresetRequest(
                presetAction,
                lastInteropSnapshot,
                out route,
                out body,
                out enableSwarmAfter,
                out confirmTitle,
                out confirmMessage,
                out blockedMessage))
            {
                ShowUnifiedInstancesPresetStatus(blockedMessage, true);
                if (window != null && !string.IsNullOrEmpty(blockedMessage))
                    MessageBox.Show(window, blockedMessage, confirmTitle, MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }

            if (!string.IsNullOrEmpty(confirmMessage))
            {
                var answer = MessageBox.Show(
                    window,
                    confirmMessage,
                    confirmTitle,
                    MessageBoxButton.OKCancel,
                    MessageBoxImage.Warning,
                    MessageBoxResult.Cancel);
                if (answer != MessageBoxResult.OK)
                    return;
            }

            string okText = string.Equals(presetAction, "disable_all", StringComparison.Ordinal)
                ? I18n.T("collab.killed_all_ok")
                : UiStr("inst.preset_applied_ok", "互通矩阵预设已生效。");

            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = TryPostHubAdminJson(route, body, out resp);
                if (ok && enableSwarmAfter)
                {
                    Dictionary<string, object> swarmResp = null;
                    bool swarmOk = TryPostHubAdminJson("/_hub/admin/interop/swarm-toggle", new Dictionary<string, object> { { "enabled", true } }, out swarmResp);
                    if (swarmOk && swarmResp != null) resp = swarmResp;
                    else ok = false;
                }
                if (window == null) return;
                try
                {
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (closing) return;
                        if (ok && resp != null)
                        {
                            var interop = JsonDict(resp, "interop");
                            if (interop != null) ApplyInteropSnapshot(interop);
                            ShowCollabFeedback(okText, SemanticTone.Ok);
                            ShowUnifiedInstancesPresetStatus(okText, false);
                        }
                        else
                        {
                            string err = resp != null
                                ? (JsonString(resp, "message") ?? JsonString(resp, "error") ?? I18n.T("collab.action_failed"))
                                : I18n.T("collab.action_failed");
                            ShowCollabFeedback(err, SemanticTone.Error);
                            ShowUnifiedInstancesPresetStatus(err, true);
                        }
                    }));
                }
                catch { }
            });
        }

        private void RenderUnifiedInstancesPage()
        {
            RenderUnifiedInstancesPage(true);
        }

        private string BuildInstancesRenderSignature(List<LocalAgentDescriptor> agents)
        {
            var sb = new System.Text.StringBuilder(256);
            sb.Append(I18n.CurrentLocale ?? "").Append('|')
              .Append(DesktopTheme.SkinId ?? "").Append('|')
              .Append(DesktopTheme.Effective ?? "").Append('|')
              .Append(unifiedInstancesSelectedKind ?? "").Append('|')
              .Append(webMcpShowRevokedSection ? '1' : '0').Append('|');
            for (int i = 0; i < agents.Count; i++)
            {
                var a = agents[i];
                if (a == null) continue;
                string aSlug = ResolveAgentKindSlugForHome(a);
                bool aTesting = !string.IsNullOrEmpty(a.Id) && agentTestingIds != null && agentTestingIds.ContainsKey(a.Id) && agentTestingIds[a.Id];
                LocalAgentOpResult aOut = null;
                bool hasOut = !string.IsNullOrEmpty(a.Id) && agentTestOutcomes != null && agentTestOutcomes.TryGetValue(a.Id, out aOut) && aOut != null;
                sb.Append(a.Id ?? "").Append(':')
                  .Append(a.DisplayName ?? "").Append(':')
                  .Append(IsLocalInstanceAlive(a, aSlug) ? '1' : '0').Append(':')
                  .Append((int)a.State).Append(':')
                  .Append(a.VerifiedConnected ? '1' : '0').Append(':')
                  .Append(a.IsProfileBound ? '1' : '0').Append(':')
                  .Append((int)a.DetectedTransport).Append(':')
                  .Append(aTesting ? '1' : '0').Append(':')
                  .Append(hasOut ? (aOut.Ok ? "OK" : ("ER" + (aOut.Message ?? "").GetHashCode())) : "-").Append(':')
                  .Append(aSlug).Append(';');
            }
            sb.Append('|');
            var qList = quotaInstancesList;
            if (qList != null)
            {
                sb.Append(qList.Count).Append(':');
                for (int i = 0; i < qList.Count; i++)
                {
                    var qi = qList[i];
                    if (qi == null) continue;
                    sb.Append(JsonString(qi, "member_key") ?? "").Append(',')
                      .Append(JsonString(qi, "remaining_pct_worst") ?? "").Append(',')
                      .Append(JsonString(qi, "collect_status") ?? "").Append(',')
                      .Append(JsonString(qi, "quota_state") ?? "").Append(';');
                }
            }
            sb.Append('|');
            var pList = quotaPoolsList;
            sb.Append(pList != null ? pList.Count : 0).Append('|');
            bool anyActiveConnectedWeb = false;
            for (int w = 0; w < cachedWebMcpMembers.Count; w++)
            {
                var wm = cachedWebMcpMembers[w];
                if (wm == null) continue;
                bool activeConn = !string.Equals(wm.Status, "revoked", StringComparison.OrdinalIgnoreCase) && wm.HasNodeFp;
                if (activeConn) anyActiveConnectedWeb = true;
                sb.Append(wm.PrincipalKey ?? "").Append(',')
                  .Append(wm.Status ?? "").Append(',')
                  .Append(wm.StatusCode ?? "").Append(',')
                  .Append(wm.Alias ?? "").Append(',')
                  .Append(wm.HasNodeFp ? '1' : '0').Append(',')
                  .Append(wm.Rooms != null ? wm.Rooms.Count : 0).Append(',')
                  .Append(wm.PendingRooms != null ? wm.PendingRooms.Count : 0).Append(',')
                  .Append(wm.TargetedUnackedCount).Append(',')
                  .Append((long)(wm.LastSeenAt / 30.0)).Append(';');
            }
            if (anyActiveConnectedWeb)
                sb.Append('|').Append(NowEpoch() / 30);
            return sb.ToString();
        }

        private void RenderUnifiedInstancesPage(bool force)
        {
            if (!unifiedInstancesMounted || unifiedInstancesCardsWrap == null) return;
            if (cachedWebMcpMembers == null)
                cachedWebMcpMembers = new List<WebMcpMemberItem>();

            var agents = detectedAgents ?? new List<LocalAgentDescriptor>();
            string sig = BuildInstancesRenderSignature(agents);
            if (!force && string.Equals(sig, lastInstancesRenderSig, StringComparison.Ordinal))
            {
                if ((DateTime.UtcNow - webMcpMembersLastFetchUtc).TotalSeconds >= 5.0)
                    RefreshUnifiedWebMemberCardsAsync(false);
                return;
            }
            lastInstancesRenderSig = sig;
            int onlineCount = 0;
            var kinds = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < agents.Count; i++)
            {
                if (agents[i] == null) continue;
                string kSlug = ResolveAgentKindSlugForHome(agents[i]);
                if (IsLocalInstanceAlive(agents[i], kSlug)) onlineCount++;
                kinds.Add(kSlug);
            }

            if (unifiedInstancesSummaryText != null)
            {
                unifiedInstancesSummaryText.Text = string.Format(
                    CultureInfo.InvariantCulture,
                    UiStr("inst.summary_fmt", "{0} 个已检测 · {1} 在线"),
                    agents.Count,
                    onlineCount);
            }

            // Populate app filter dropdown preserving current selection.
            if (unifiedInstancesAppFilter != null)
            {
                unifiedInstancesSyncingFilter = true;
                try
                {
                    unifiedInstancesAppFilter.Items.Clear();
                    var allItem = new ComboBoxItem { Tag = "", Content = UiStr("inst.filter_all", "全部应用") };
                    unifiedInstancesAppFilter.Items.Add(allItem);
                    int selIdx = 0;
                    int idx = 1;
                    foreach (string k in kinds)
                    {
                        var it = new ComboBoxItem { Tag = k, Content = k };
                        unifiedInstancesAppFilter.Items.Add(it);
                        if (string.Equals(k, unifiedInstancesSelectedKind, StringComparison.OrdinalIgnoreCase))
                            selIdx = idx;
                        idx++;
                    }
                    // Append web AI member filter options without altering local kind items
                    string[] webSlugs = new string[] { WebMcpGuideContent.SlugGeminiWeb, WebMcpGuideContent.SlugClaudeWeb, WebMcpGuideContent.SlugMuseWeb };
                    string[] webLabels = new string[] {
                        UiStr("webmcp.inst.filter_gemini", "网页 · Gemini"),
                        UiStr("webmcp.inst.filter_claude", "网页 · Claude"),
                        UiStr("webmcp.inst.filter_muse", "网页 · Muse")
                    };
                    for (int wi = 0; wi < webSlugs.Length; wi++)
                    {
                        var wit = new ComboBoxItem { Tag = webSlugs[wi], Content = webLabels[wi] };
                        unifiedInstancesAppFilter.Items.Add(wit);
                        if (string.Equals(webSlugs[wi], unifiedInstancesSelectedKind, StringComparison.OrdinalIgnoreCase))
                            selIdx = idx;
                        idx++;
                    }
                    unifiedInstancesAppFilter.SelectedIndex = selIdx;
                }
                finally { unifiedInstancesSyncingFilter = false; }
            }

            unifiedInstancesCardsWrap.Children.Clear();

            // Render ONE card per individual instance (NO aggregation by app!).
            for (int i = 0; i < agents.Count; i++)
            {
                var agent = agents[i];
                if (agent == null) continue;
                string slug = ResolveAgentKindSlugForHome(agent);
                if (!string.IsNullOrEmpty(unifiedInstancesSelectedKind) &&
                    !string.Equals(slug, unifiedInstancesSelectedKind, StringComparison.OrdinalIgnoreCase))
                    continue;
                unifiedInstancesCardsWrap.Children.Add(BuildUnifiedInstanceCard(agent, slug));
            }

            // Dual-source merge: render active web AI member cards alongside local instances (never mixing local registry).
            if (cachedWebMcpMembers == null)
                cachedWebMcpMembers = new List<WebMcpMemberItem>();
            var revokedWebMembers = new List<WebMcpMemberItem>();
            for (int w = 0; w < cachedWebMcpMembers.Count; w++)
            {
                var wm = cachedWebMcpMembers[w];
                if (wm == null) continue;
                if (!string.IsNullOrEmpty(unifiedInstancesSelectedKind) &&
                    !string.Equals(wm.Slug, unifiedInstancesSelectedKind, StringComparison.OrdinalIgnoreCase))
                    continue;
                if (string.Equals(wm.Status, "revoked", StringComparison.OrdinalIgnoreCase))
                {
                    // Skip auto-archived never-connected OAuth ghosts so the revoked section stays clean.
                    if (wm.HasNodeFp || (wm.Rooms != null && wm.Rooms.Count > 0) || (wm.PendingRooms != null && wm.PendingRooms.Count > 0))
                        revokedWebMembers.Add(wm);
                }
                else
                    unifiedInstancesCardsWrap.Children.Add(BuildUnifiedWebMemberCard(wm));
            }

            if (revokedWebMembers.Count > 0)
            {
                var revToggle = new Button
                {
                    Content = (webMcpShowRevokedSection ? "▾ " : "▸ ") + string.Format(CultureInfo.InvariantCulture, UiStr("webmcp.inst.revoked_section_fmt", "已撤销网页成员（{0}）"), revokedWebMembers.Count),
                    FontSize = 11.5,
                    MinHeight = 28,
                    Padding = new Thickness(12, 3, 12, 3),
                    Margin = new Thickness(0, 0, 14, 14),
                    VerticalAlignment = VerticalAlignment.Top
                };
                SetDynamicStyle(revToggle, "DsGhostButton");
                revToggle.Click += delegate
                {
                    webMcpShowRevokedSection = !webMcpShowRevokedSection;
                    RenderUnifiedInstancesPage();
                };
                unifiedInstancesCardsWrap.Children.Add(revToggle);
                if (webMcpShowRevokedSection)
                {
                    for (int r = 0; r < revokedWebMembers.Count; r++)
                        unifiedInstancesCardsWrap.Children.Add(BuildUnifiedWebMemberCard(revokedWebMembers[r]));
                }
            }

            if ((DateTime.UtcNow - webMcpMembersLastFetchUtc).TotalSeconds >= 5.0)
                RefreshUnifiedWebMemberCardsAsync(false);

            // Dashed "+ 手动添加实例" card at the end of the grid.
            var dashed = new Border
            {
                Width = 286,
                MinHeight = 196,
                CornerRadius = new CornerRadius(14),
                BorderThickness = new Thickness(1.5),
                Margin = new Thickness(0, 0, 14, 14),
                Cursor = System.Windows.Input.Cursors.Hand
            };
            dashed.SetResourceReference(Border.BackgroundProperty, "Inset");
            dashed.SetResourceReference(Border.BorderBrushProperty, "LineStrong");
            var addStack = new StackPanel { VerticalAlignment = VerticalAlignment.Center, HorizontalAlignment = HorizontalAlignment.Center };
            var plusTb = new TextBlock { Text = "+", FontSize = 26, FontWeight = FontWeights.Light, HorizontalAlignment = HorizontalAlignment.Center };
            plusTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            var addLbl = new TextBlock { Text = UiStr("inst.manual_add_card", "手动添加实例"), FontSize = 12.5, Margin = new Thickness(0, 4, 0, 0), HorizontalAlignment = HorizontalAlignment.Center };
            addLbl.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            addStack.Children.Add(plusTb);
            addStack.Children.Add(addLbl);
            dashed.Child = addStack;
            dashed.MouseLeftButtonUp += delegate
            {
                try { ShowAddInstanceDirectoryDialog(); } catch { }
                RenderUnifiedInstancesPage();
            };
            unifiedInstancesCardsWrap.Children.Add(dashed);
        }

        private Border BuildUnifiedInstanceCard(LocalAgentDescriptor agent, string slug)
        {
            var card = NewDsCard(new Thickness(14, 13, 14, 13));
            card.Width = 286;
            card.MinHeight = 196;
            card.Margin = new Thickness(0, 0, 14, 14);
            card.Tag = "instance_card:" + (agent.Id ?? slug);

            var stack = new StackPanel();

            // Header: brand icon + display label + account tail + online pill
            var hdr = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 8) };
            bool isAlive = IsLocalInstanceAlive(agent, slug);
            TextBlock onlineTb;
            var onlinePill = NewPillBadge(isAlive ? UiStr("inst.online", "在线") : UiStr("inst.offline", "离线"), out onlineTb);
            if (isAlive)
                SetBadgeTone(onlinePill, onlineTb, "StatusOkBg", "StatusOkBorder", "StatusOkInk");
            DockPanel.SetDock(onlinePill, Dock.Right);
            hdr.Children.Add(onlinePill);

            var leftHdr = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            try
            {
                var icon = GetAgentBrandIcon(slug);
                if (icon != null)
                    leftHdr.Children.Add(new Image { Source = icon, Width = 22, Height = 22, Stretch = Stretch.Uniform, Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center });
            }
            catch { }

            var nameStack = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            string displayName = !string.IsNullOrEmpty(agent.DisplayLabel) ? agent.DisplayLabel : (agent.DisplayName ?? agent.Id ?? slug);
            var nameTb = new TextBlock { Text = displayName, FontSize = 13.5, FontWeight = FontWeights.SemiBold, TextTrimming = TextTrimming.CharacterEllipsis, MaxWidth = 158 };
            nameTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            nameStack.Children.Add(nameTb);

            string fp = agent.ProfileFingerprint ?? "";
            string tail = fp.Length >= 8 ? ("#" + fp.Substring(fp.Length - 8)) : (string.IsNullOrEmpty(agent.Id) ? slug : agent.Id);
            var subTb = new TextBlock { Text = slug + " · " + tail, FontSize = 11, FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New") };
            subTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            nameStack.Children.Add(subTb);
            leftHdr.Children.Add(nameStack);
            hdr.Children.Add(leftHdr);
            stack.Children.Add(hdr);

            // MCP Connection status row
            bool testing = !string.IsNullOrEmpty(agent.Id) && agentTestingIds != null && agentTestingIds.ContainsKey(agent.Id) && agentTestingIds[agent.Id];
            bool isDsh = agent.Kind == LocalAgentKind.Dsh;
            bool isConfigured = (agent.State == LocalAgentConfigState.Connected || agent.State == LocalAgentConfigState.ConfiguredUnverified);
            string connDotKey = "Faint";
            string connFgKey = "Muted";
            string connText;
            if (isDsh)
            {
                connDotKey = "StatusInfo";
                connFgKey = "StatusInfoInk";
                connText = UiStr("inst.conn_dsh_builtin", "内置桥接");
            }
            else if (testing)
            {
                connDotKey = "StatusWarn";
                connFgKey = "StatusWarnInk";
                connText = UiStr("inst.conn_testing", "正在检测连接...");
            }
            else if (agent.State == LocalAgentConfigState.Connected)
            {
                connDotKey = "StatusOk";
                connFgKey = "StatusOkInk";
                string tr = agent.DetectedTransport == LocalAgentTransport.LocalHttp ? "HTTP" : "Stdio";
                connText = UiStr("inst.conn_connected", "已连接") + " · " + tr;
                if (agent.VerifiedElapsedMs > 0)
                    connText += " · " + (agent.VerifiedElapsedMs / 1000.0).ToString("0.0", CultureInfo.InvariantCulture) + "s";
            }
            else if (agent.State == LocalAgentConfigState.ConfiguredUnverified)
            {
                connDotKey = "StatusInfo";
                connFgKey = "StatusInfoInk";
                string tr = agent.DetectedTransport == LocalAgentTransport.LocalHttp ? "HTTP" : "Stdio";
                connText = UiStr("inst.conn_configured", "已配置（待检测）") + " · " + tr;
            }
            else if (agent.State == LocalAgentConfigState.ConfigError)
            {
                connDotKey = "StatusDanger";
                connFgKey = "StatusDangerInk";
                connText = UiStr("inst.conn_error", "配置异常");
            }
            else
            {
                connText = UiStr("inst.conn_disconnected", "未连接");
            }
            var connRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 4) };
            var connDot = new Ellipse { Width = 7, Height = 7, Margin = new Thickness(0, 1, 6, 0), VerticalAlignment = VerticalAlignment.Center };
            connDot.SetResourceReference(Shape.FillProperty, connDotKey);
            var connTb = new TextBlock { Text = connText, FontSize = 11, FontWeight = FontWeights.Medium, TextTrimming = TextTrimming.CharacterEllipsis, MaxWidth = 236 };
            connTb.SetResourceReference(TextBlock.ForegroundProperty, connFgKey);
            connRow.Children.Add(connDot);
            connRow.Children.Add(connTb);
            stack.Children.Add(connRow);

            LocalAgentOpResult lastOutcome = null;
            if (!isDsh && !testing && !string.IsNullOrEmpty(agent.Id) && agentTestOutcomes != null && agentTestOutcomes.TryGetValue(agent.Id, out lastOutcome) && lastOutcome != null)
            {
                string outcomeMsg = lastOutcome.Ok
                    ? UiFmt("inst.test_ok_short_fmt", "检测通过 ({0}s)", ((lastOutcome.ElapsedMs > 0 ? lastOutcome.ElapsedMs : 0) / 1000.0).ToString("0.0", CultureInfo.InvariantCulture))
                    : (LocalAgentConnector.CategoryLabel(lastOutcome.Category) + ": " + (lastOutcome.Message ?? ""));
                var outTb = new TextBlock
                {
                    Text = outcomeMsg,
                    ToolTip = lastOutcome.Message ?? outcomeMsg,
                    FontSize = 10.5,
                    TextTrimming = TextTrimming.CharacterEllipsis,
                    Margin = new Thickness(0, 0, 0, 4)
                };
                outTb.SetResourceReference(TextBlock.ForegroundProperty, lastOutcome.Ok ? "StatusOkInk" : "StatusDangerInk");
                stack.Children.Add(outTb);
            }

            // HOME path & Pool info
            string homePath = agent.ProfileHome ?? agent.UserDataDir ?? agent.ConfigPath ?? "";
            if (string.IsNullOrEmpty(homePath)) homePath = UiStr("inst.home_default", "默认目录");
            var homeTb = new TextBlock
            {
                Text = "HOME: " + homePath,
                FontSize = 11,
                TextTrimming = TextTrimming.CharacterEllipsis,
                ToolTip = homePath,
                Margin = new Thickness(0, 0, 0, 3)
            };
            homeTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            stack.Children.Add(homeTb);

            Dictionary<string, object> qInst, qPool;
            ResolveInstanceQuotaRecord(agent, slug, out qInst, out qPool);
            bool hasLocalCollector = (slug == "antigravity" || slug == "codex" || slug == "claude-code" || slug == "opencode");
            string poolName;
            if (qPool != null)
                poolName = GroupChatJsonStr(qPool, "label", GroupChatJsonStr(qPool, "pool_short", UiStr("inst.pool_unbound", "未归池")));
            else if (!hasLocalCollector)
                poolName = UiStr("inst.pool_no_collector", "本地直连（不采集额度）");
            else
                poolName = UiStr("inst.pool_unbound", "未归池");
            var poolTb = new TextBlock
            {
                Text = UiStr("inst.pool_prefix", "账户池：") + poolName,
                FontSize = 11,
                TextTrimming = TextTrimming.CharacterEllipsis,
                Margin = new Thickness(0, 0, 0, 8)
            };
            poolTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            stack.Children.Add(poolTb);

            // Dual Quota Windows box (5h + weekly)
            var quotaBox = new Border
            {
                CornerRadius = new CornerRadius(9),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(9, 6, 9, 6),
                Margin = new Thickness(0, 0, 0, 10)
            };
            quotaBox.SetResourceReference(Border.BackgroundProperty, "Inset");
            quotaBox.SetResourceReference(Border.BorderBrushProperty, "Line");
            var qStack = new StackPanel();
            RenderCompactDualQuotaRows(qStack, qInst, qPool);
            quotaBox.Child = qStack;
            stack.Children.Add(quotaBox);

            // Action buttons: 连接/断开(或绑定目录) / 检测连接 / 改名
            var actions = new UniformGrid { Columns = 3 };
            LocalAgentDescriptor capAgent = agent;
            var primaryBtn = new Button { FontSize = 11.5, MinHeight = 28, Padding = new Thickness(4, 2, 4, 2), Margin = new Thickness(0, 0, 6, 0) };
            if (!agent.IsProfileBound)
            {
                primaryBtn.Content = UiStr("inst.btn_bind_dir", "绑定目录");
                SetDynamicStyle(primaryBtn, "DsButtonBase");
                primaryBtn.Click += delegate
                {
                    try { HandleBindInstanceDirectory(capAgent); } catch { }
                    RenderUnifiedInstancesPage(true);
                };
            }
            else if (isDsh)
            {
                primaryBtn.Content = UiStr("inst.conn_dsh_builtin", "内置桥接");
                SetDynamicStyle(primaryBtn, "DsButtonBase");
                primaryBtn.IsEnabled = false;
            }
            else if (isConfigured)
            {
                primaryBtn.Content = UiStr("inst.btn_disconnect", "断开");
                SetDynamicStyle(primaryBtn, "DsButtonBase");
                primaryBtn.IsEnabled = !testing && !closing;
                primaryBtn.Click += delegate { HandleAgentToggle(capAgent, false); };
            }
            else
            {
                primaryBtn.Content = UiStr("inst.btn_connect", "连接");
                SetDynamicStyle(primaryBtn, "DsPrimaryButton");
                primaryBtn.IsEnabled = !testing && !closing;
                primaryBtn.Click += delegate { HandleAgentToggle(capAgent, true); };
            }

            var testConnBtn = new Button
            {
                Content = testing ? UiStr("inst.conn_testing", "检测中...") : UiStr("inst.btn_test_conn", "检测连接"),
                FontSize = 11.5,
                MinHeight = 28,
                Padding = new Thickness(4, 2, 4, 2),
                Margin = new Thickness(0, 0, 6, 0),
                IsEnabled = !isDsh && agent.IsProfileBound && !testing && !closing && isConfigured,
                Tag = "inst_test_conn:" + (agent.Id ?? slug)
            };
            SetDynamicStyle(testConnBtn, isConfigured ? "DsSoftButton" : "DsButtonBase");
            testConnBtn.Click += delegate { HandleAgentTestConnection(capAgent); };

            var renameBtn = new Button { Content = UiStr("inst.btn_rename", "改名"), FontSize = 11.5, MinHeight = 28, Padding = new Thickness(4, 2, 4, 2) };
            SetDynamicStyle(renameBtn, "DsButtonBase");
            renameBtn.Click += delegate { OpenUnifiedRenameInstanceDialog(capAgent); };

            actions.Children.Add(primaryBtn);
            actions.Children.Add(testConnBtn);
            actions.Children.Add(renameBtn);
            stack.Children.Add(actions);

            bool canRemove = !agent.IsDefaultInstance && !isAlive && agent.IsProfileBound && !isDsh;
            string capWatchLabel = displayName;
            string capWatchSlug = slug;
            var watchBtn = new Button
            {
                Content = UiStr("inst.btn_watch_prompt", "值守提示词"),
                FontSize = 11.5,
                MinHeight = 26,
                Padding = new Thickness(6, 2, 6, 2),
                Margin = new Thickness(0, 6, canRemove ? 6 : 0, 0),
                Tag = "inst_watch_prompt:" + (agent.Id ?? slug)
            };
            SetDynamicStyle(watchBtn, "DsSoftButton");
            watchBtn.Click += delegate
            {
                string prompt = WebMcpGuideContent.BuildLocalWatchLoopPrompt(capWatchLabel, capWatchSlug);
                CopyTextWithFlash(prompt, watchBtn, UiStr("inst.watch_prompt_copied", "已复制值守提示词"));
                ShowUnifiedInstancesPresetStatus(UiStr("inst.watch_prompt_copied", "已复制值守提示词"), false);
            };
            if (canRemove)
            {
                var subRow = new UniformGrid { Columns = 2 };
                subRow.Children.Add(watchBtn);
                var removeBtn = new Button { Content = UiStr("inst.btn_remove", "移除"), FontSize = 11.5, MinHeight = 26, Padding = new Thickness(4, 2, 4, 2), Margin = new Thickness(0, 6, 0, 0) };
                SetDynamicStyle(removeBtn, "DsButtonBase");
                removeBtn.Click += delegate
                {
                    try { HandleRemoveInstanceRecord(capAgent); } catch { }
                    RenderUnifiedInstancesPage(true);
                };
                subRow.Children.Add(removeBtn);
                stack.Children.Add(subRow);
            }
            else
            {
                stack.Children.Add(watchBtn);
            }

            card.Child = stack;
            return card;
        }

        private bool IsInstanceAliveInInteropSnapshot(LocalAgentDescriptor agent, string slug)
        {
            if (agent == null || lastInteropSnapshot == null) return false;
            var arr = JsonArray(lastInteropSnapshot, "nodes");
            if (arr == null) return false;
            string fp = (agent.ProfileFingerprint ?? "").Trim();
            for (int i = 0; i < arr.Length; i++)
            {
                var n = arr.GetValue(i) as Dictionary<string, object>;
                if (n == null) continue;
                string status = (JsonString(n, "status") ?? "").Trim().ToLowerInvariant();
                if (status != "online" && status != "busy" && status != "idle") continue;
                string scope = (JsonString(n, "auth_scope_summary") ?? "").ToLowerInvariant();
                string nfp = (JsonString(n, "fingerprint") ?? "").ToLowerInvariant();
                if (!string.IsNullOrEmpty(fp) && (scope.IndexOf(fp.ToLowerInvariant(), StringComparison.Ordinal) >= 0 || nfp.IndexOf(fp.ToLowerInvariant(), StringComparison.Ordinal) >= 0))
                    return true;
                if (string.IsNullOrEmpty(fp) && !string.IsNullOrEmpty(slug) && scope.IndexOf(slug.ToLowerInvariant(), StringComparison.Ordinal) >= 0)
                    return true;
            }
            return false;
        }

        private void OpenUnifiedRenameInstanceDialog(LocalAgentDescriptor agent)
        {
            if (agent == null) return;
            var dlg = new Window
            {
                Owner = window,
                Title = UiStr("inst.rename_title", "重命名实例"),
                Width = 400,
                Height = 190,
                WindowStartupLocation = WindowStartupLocation.CenterOwner
            };
            var root = new StackPanel { Margin = new Thickness(18, 10, 18, 18) };
            var box = new TextBox { Text = agent.DisplayLabel ?? agent.DisplayName ?? "" };
            DesignSystem.FormField(root, UiStr("inst.rename_prompt", "输入新的实例别名："), box);
            var btns = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            var cancel = DesignSystem.ActionButton(UiStr("common.cancel", "取消"));
            cancel.IsCancel = true;
            var save = DesignSystem.ActionButton(UiStr("common.save", "保存"), true);
            save.Click += delegate
            {
                string next = (box.Text ?? "").Trim();
                if (!string.IsNullOrEmpty(next))
                {
                    try { LocalAgentConnector.RenameAgentInstance(agent, next); } catch { }
                    try { LocalAgentConnector.SaveInstanceBindingSnapshot(detectedAgents); } catch { }
                    try { RefreshLocalAgents(false); } catch { }
                    RenderUnifiedInstancesPage(true);
                }
                dlg.Close();
            };
            btns.Children.Add(cancel);
            btns.Children.Add(save);
            root.Children.Add(btns);
            dlg.Content = root;
            DialogTheme.Apply(dlg, window, dlg.Title);
            dlg.ShowDialog();
        }

        private static string NormalizeQuotaHomePath(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            try { return System.IO.Path.GetFullPath(raw.Trim()).TrimEnd('\\', '/').ToLowerInvariant(); }
            catch { return raw.Trim().Replace('/', '\\').TrimEnd('\\').ToLowerInvariant(); }
        }

        private Dictionary<string, object> FindExactOrUniqueQuotaInstance(LocalAgentDescriptor agent, string slug)
        {
            if (agent == null || quotaInstancesList == null || quotaInstancesList.Count == 0)
                return null;

            string fp = (agent.ProfileFingerprint ?? "").Trim();
            string agentHome = NormalizeQuotaHomePath(agent.ProfileHome ?? agent.UserDataDir ?? "");

            // 1. Exact fingerprint match in member_key.
            if (!string.IsNullOrEmpty(fp))
            {
                for (int i = 0; i < quotaInstancesList.Count; i++)
                {
                    var inst = quotaInstancesList[i];
                    if (inst == null) continue;
                    string mk = GroupChatJsonStr(inst, "member_key", "");
                    if (mk.IndexOf(fp, StringComparison.OrdinalIgnoreCase) >= 0)
                        return inst;
                }
            }

            // 2. Exact resolved home path match (including standard CLI sub-directory conventions).
            if (!string.IsNullOrEmpty(agentHome))
            {
                string subClaude = NormalizeQuotaHomePath(System.IO.Path.Combine(agentHome, ".claude"));
                string subCodex = NormalizeQuotaHomePath(System.IO.Path.Combine(agentHome, ".codex"));
                string subOpenCode = NormalizeQuotaHomePath(System.IO.Path.Combine(agentHome, ".local", "share", "opencode"));
                for (int i = 0; i < quotaInstancesList.Count; i++)
                {
                    var inst = quotaInstancesList[i];
                    if (inst == null) continue;
                    string ik = GroupChatJsonStr(inst, "kind", "");
                    if (!QuotaKindMatches(ik, slug)) continue;
                    string ih = NormalizeQuotaHomePath(GroupChatJsonStr(inst, "home_path_resolved", ""));
                    if (string.IsNullOrEmpty(ih)) continue;
                    if (string.Equals(ih, agentHome, StringComparison.Ordinal) ||
                        (slug == "claude-code" && string.Equals(ih, subClaude, StringComparison.Ordinal)) ||
                        (slug == "codex" && string.Equals(ih, subCodex, StringComparison.Ordinal)) ||
                        (slug == "opencode" && string.Equals(ih, subOpenCode, StringComparison.Ordinal)))
                        return inst;
                }
            }

            // 3. Default instance fallback (matches inst:<slug>:default or unique record for same kind).
            if (agent.IsDefaultInstance)
            {
                string defaultKey = "inst:" + slug + ":default";
                for (int i = 0; i < quotaInstancesList.Count; i++)
                {
                    var inst = quotaInstancesList[i];
                    if (inst == null) continue;
                    if (string.Equals(GroupChatJsonStr(inst, "member_key", ""), defaultKey, StringComparison.OrdinalIgnoreCase))
                        return inst;
                }
            }

            if (!string.IsNullOrEmpty(fp) && !agent.IsDefaultInstance)
                return null;

            int sameKindAgents = 0;
            if (detectedAgents != null)
            {
                for (int i = 0; i < detectedAgents.Count; i++)
                {
                    var other = detectedAgents[i];
                    if (other != null && QuotaKindMatches(ResolveAgentKindSlugForHome(other), slug))
                        sameKindAgents++;
                }
            }
            if (sameKindAgents > 1)
                return null;

            Dictionary<string, object> singleMatch = null;
            int sameKindQuota = 0;
            for (int i = 0; i < quotaInstancesList.Count; i++)
            {
                var inst = quotaInstancesList[i];
                if (inst == null) continue;
                string ik = GroupChatJsonStr(inst, "kind", "");
                if (QuotaKindMatches(ik, slug))
                {
                    singleMatch = inst;
                    sameKindQuota++;
                }
            }
            return sameKindQuota == 1 ? singleMatch : null;
        }

        private void ResolveInstanceQuotaRecord(LocalAgentDescriptor agent, string slug, out Dictionary<string, object> matchedInst, out Dictionary<string, object> matchedPool)
        {
            matchedInst = FindExactOrUniqueQuotaInstance(agent, slug);
            matchedPool = null;
            if (matchedInst != null && quotaPoolsByKey != null)
            {
                string pk = GroupChatJsonStr(matchedInst, "pool_key", "");
                if (!string.IsNullOrEmpty(pk))
                    quotaPoolsByKey.TryGetValue(pk, out matchedPool);
            }
        }

        private void RenderCompactDualQuotaRows(StackPanel host, Dictionary<string, object> qInst, Dictionary<string, object> qPool)
        {
            string status = qInst != null ? GroupChatJsonStr(qInst, "collect_status", GroupChatJsonStr(qInst, "status", "")).ToLowerInvariant() : "";
            if (status == "not_logged_in")
            {
                var tb = new TextBlock { Text = UiStr("quota.not_logged_in_detail", "未登录（不显示 100%）"), FontSize = 11.5 };
                tb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                host.Children.Add(tb);
                return;
            }
            if (status == "ls_not_running")
            {
                var tb = new TextBlock { Text = UiStr("quota.ls_not_running", "LS未运行"), FontSize = 11.5 };
                tb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                host.Children.Add(tb);
                return;
            }

            Dictionary<string, object> w5h, wWeek;
            ExtractDualWindows(qPool, out w5h, out wWeek);

            if (w5h == null && wWeek == null)
            {
                string fallbackText = UiStr("quota.no_window_data", "5小时 --  ·  周窗口 --");
                var tb = new TextBlock { Text = fallbackText, FontSize = 11.5 };
                tb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                host.Children.Add(tb);
                return;
            }

            host.Children.Add(BuildSingleCompactWindowRow(UiStr("quota.win_5h", "5h 窗口"), w5h));
            host.Children.Add(BuildSingleCompactWindowRow(UiStr("quota.win_weekly", "周窗口"), wWeek));
        }

        private DockPanel BuildSingleCompactWindowRow(string label, Dictionary<string, object> win)
        {
            var row = new DockPanel { Margin = new Thickness(0, 1, 0, 1) };
            string valText = "--";
            string fgKey = "Muted";
            if (win != null)
            {
                double? pct = QuotaJsonNullableDouble(win, "remaining_pct");
                bool isEst = GroupChatJsonBool(win, "is_estimated", false);
                double? cd = QuotaJsonNullableDouble(win, "countdown_s");
                if (pct.HasValue)
                {
                    double clamped = Math.Max(0.0, Math.Min(100.0, pct.Value));
                    valText = (isEst ? "~" : "") + Math.Round(clamped).ToString("0", CultureInfo.InvariantCulture) + "%";
                    if (cd.HasValue && cd.Value > 0) valText += " · " + FormatQuotaCountdown(cd);
                    fgKey = clamped <= 10.0 ? "QuotaDangerFg" : (clamped <= 20.0 ? "QuotaWarnFg" : "QuotaOkFg");
                }
            }
            var valTb = new TextBlock { Text = valText, FontSize = 11.5, FontWeight = FontWeights.SemiBold };
            valTb.SetResourceReference(TextBlock.ForegroundProperty, fgKey);
            DockPanel.SetDock(valTb, Dock.Right);
            row.Children.Add(valTb);

            var lblTb = new TextBlock { Text = label, FontSize = 11.5 };
            lblTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            row.Children.Add(lblTb);
            return row;
        }

        private void RefreshUnifiedWebMemberCardsAsync(bool force)
        {
            if (webMcpMembersFetchBusy) return;
            if (!force && (DateTime.UtcNow - webMcpMembersLastFetchUtc).TotalSeconds < 4.0) return;
            webMcpMembersFetchBusy = true;
            webMcpMembersLastFetchUtc = DateTime.UtcNow;
            Task.Run(delegate
            {
                int st;
                string err;
                var resp = WebMcpAdminRequest("GET", "members", null, out st, out err);
                if (window == null) { webMcpMembersFetchBusy = false; return; }
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    webMcpMembersFetchBusy = false;
                    if (resp != null && st == 200 && JsonBool(resp, "ok"))
                    {
                        cachedWebMcpMembers = WebMcpGuideContent.ParseMembersResponse(resp);
                        cachedWebMcpEnabled = JsonBool(resp, "web_mcp_members_enabled");
                        int ac = 0;
                        for (int i = 0; i < cachedWebMcpMembers.Count; i++)
                            if (cachedWebMcpMembers[i].Status == "active") ac++;
                        cachedWebMcpActiveCount = ac;
                        if (unifiedInstancesMounted) RenderUnifiedInstancesPage();
                    }
                }));
            });
        }

        private string FormatWebMcpStatusLabel(WebMcpMemberItem m)
        {
            string code = m != null ? (m.StatusCode ?? "offline_long") : "offline_long";
            string key = "webmcp.status." + code;
            string txt = I18n.T(key);
            if (string.IsNullOrEmpty(txt) || string.Equals(txt, key, StringComparison.Ordinal))
                txt = UiStr("webmcp.status.offline_long", "未在轮询，消息已离线保存");
            return txt;
        }

        private string WebMcpStatusTonePrefix(string code)
        {
            if (code == "online_waiting" || code == "online_syncing") return "Ok";
            if (code == "idle_recent" || code == "pending_join_only" || code == "room_gate_closed") return "Warn";
            if (code == "emergency_stopped" || code == "full_remote_switch_off" || code == "full_remote_switch_expired" || code == "subject_revoked" || code == "tunnel_offline" || code == "recent_timeout_error") return "Danger";
            return "Muted";
        }

        private Border BuildUnifiedWebMemberCard(WebMcpMemberItem member)
        {
            bool isRevoked = string.Equals(member.Status, "revoked", StringComparison.OrdinalIgnoreCase);
            var card = NewDsCard(new Thickness(14, 13, 14, 13));
            card.Width = 286;
            card.MinHeight = 196;
            card.Margin = new Thickness(0, 0, 14, 14);
            card.Tag = "web_member_card:" + (member.PrincipalKey ?? member.MemberKey);

            var stack = new StackPanel();

            // Header: icon + alias + "网页" badge
            var hdr = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 6) };
            TextBlock badgeTb;
            var badgePill = NewPillBadge(isRevoked ? UiStr("webmcp.inst.revoked_badge", "已撤销") : UiStr("webmcp.inst.badge_web", "网页"), out badgeTb);
            if (isRevoked) SetBadgeTone(badgePill, badgeTb, "StatusDangerBg", "StatusDangerBorder", "StatusDangerInk");
            else SetBadgeTone(badgePill, badgeTb, "StatusInfoBg", "StatusInfoBorder", "StatusInfoInk");
            DockPanel.SetDock(badgePill, Dock.Right);
            hdr.Children.Add(badgePill);

            var leftHdr = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            try
            {
                var icon = GetAgentBrandIcon(member.Slug);
                if (icon != null)
                    leftHdr.Children.Add(new Image { Source = icon, Width = 22, Height = 22, Stretch = Stretch.Uniform, Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center });
            }
            catch { }

            var nameStack = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            string titleStr = !string.IsNullOrEmpty(member.Alias) ? member.Alias : WebMcpGuideContent.DefaultAliasForPlatform(member.Platform);
            var nameTb = new TextBlock { Text = titleStr, FontSize = 13.5, FontWeight = FontWeights.SemiBold, TextTrimming = TextTrimming.CharacterEllipsis, MaxWidth = 152 };
            nameTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            nameStack.Children.Add(nameTb);
            string idSub = WebMcpGuideContent.PlatformDisplayName(member.Platform) + " · #" + (string.IsNullOrEmpty(member.OAuthClientIdTail) ? "web" : member.OAuthClientIdTail);
            var subTb = new TextBlock { Text = idSub, FontSize = 10.5, FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New") };
            subTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            nameStack.Children.Add(subTb);
            leftHdr.Children.Add(nameStack);
            hdr.Children.Add(leftHdr);
            stack.Children.Add(hdr);

            // Status row with live recent activity display
            string tone = WebMcpStatusTonePrefix(member.StatusCode);
            string statusLabel = FormatWebMcpStatusLabel(member);
            if (!isRevoked && member.HasNodeFp && member.LastSeenAt > 0)
            {
                long ageSec = Math.Max(0, NowEpoch() - (long)member.LastSeenAt);
                string ageTxt;
                if (ageSec < 60)
                    ageTxt = "刚刚活跃";
                else if (ageSec < 3600)
                    ageTxt = string.Format(CultureInfo.InvariantCulture, "{0} 分钟前活跃", ageSec / 60);
                else if (ageSec < 86400)
                    ageTxt = string.Format(CultureInfo.InvariantCulture, "{0} 小时前活跃", ageSec / 3600);
                else
                    ageTxt = string.Format(CultureInfo.InvariantCulture, "{0} 天前活跃", ageSec / 86400);
                if (ageSec < 300)
                {
                    tone = "Ok";
                    statusLabel = "已连入 · " + ageTxt;
                }
                else
                {
                    statusLabel = "已连入 · 最近 " + ageTxt;
                }
            }
            else if (!isRevoked && !member.HasNodeFp && member.LastSeenAt <= 0 &&
                     (member.StatusCode == "offline_long" || string.IsNullOrEmpty(member.StatusCode)))
            {
                statusLabel = "已批准 · 等待首次连入";
            }
            var statusRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 4) };
            var sDot = new Ellipse { Width = 7, Height = 7, Margin = new Thickness(0, 1, 6, 0), VerticalAlignment = VerticalAlignment.Center };
            sDot.SetResourceReference(Shape.FillProperty, tone == "Ok" ? "StatusOk" : (tone == "Warn" ? "StatusWarn" : (tone == "Danger" ? "StatusDanger" : "Faint")));
            var sTb = new TextBlock { Text = statusLabel, FontSize = 11, TextWrapping = TextWrapping.Wrap, MaxWidth = 238 };
            sTb.SetResourceReference(TextBlock.ForegroundProperty, tone == "Danger" ? "StatusDangerInk" : (tone == "Warn" ? "StatusWarnInk" : (tone == "Ok" ? "StatusOkInk" : "Muted")));
            statusRow.Children.Add(sDot);
            statusRow.Children.Add(sTb);
            stack.Children.Add(statusRow);

            // Rooms & pending rooms
            var roomNames = new List<string>();
            for (int i = 0; i < member.Rooms.Count; i++)
                roomNames.Add(string.IsNullOrEmpty(member.Rooms[i].Title) ? member.Rooms[i].RoomId : member.Rooms[i].Title);
            string roomSummary = roomNames.Count > 0
                ? string.Format(CultureInfo.InvariantCulture, UiStr("webmcp.inst.rooms_in", "已在 {0} 个房间：{1}"), roomNames.Count, string.Join("、", roomNames.ToArray()))
                : UiStr("webmcp.inst.rooms_none", "尚未加入任何群聊房间");
            var roomTb = new TextBlock { Text = roomSummary, FontSize = 11, TextTrimming = TextTrimming.CharacterEllipsis, ToolTip = roomSummary, Margin = new Thickness(0, 0, 0, 2) };
            roomTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            stack.Children.Add(roomTb);

            if (member.PendingRooms.Count > 0)
            {
                var pNames = new List<string>();
                for (int i = 0; i < member.PendingRooms.Count; i++)
                    pNames.Add(string.IsNullOrEmpty(member.PendingRooms[i].Title) ? member.PendingRooms[i].RoomId : member.PendingRooms[i].Title);
                var pTb = new TextBlock { Text = string.Format(CultureInfo.InvariantCulture, UiStr("webmcp.inst.rooms_pending", "待拉入：{0}（首次同步自动入群）"), string.Join("、", pNames.ToArray())), FontSize = 10.5, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 2) };
                pTb.SetResourceReference(TextBlock.ForegroundProperty, "StatusWarnInk");
                stack.Children.Add(pTb);
            }

            if (member.TargetedUnackedCount >= 150)
            {
                var blTb = new TextBlock { Text = string.Format(CultureInfo.InvariantCulture, UiStr("webmcp.group.backlog_warn", "未读定向消息积压较多（{0}/200），建议先唤醒它同步。"), member.TargetedUnackedCount), FontSize = 10.5, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 2) };
                blTb.SetResourceReference(TextBlock.ForegroundProperty, "StatusWarnInk");
                stack.Children.Add(blTb);
            }

            var permTb = new TextBlock { Text = UiStr("webmcp.inst.perm_only_room", "桌面操控 + 群聊全工具"), FontSize = 10.5, Margin = new Thickness(0, 0, 0, 6) };
            permTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            stack.Children.Add(permTb);

            // Unknown quota box (never fake 100%, never borrow CLI collector)
            var qBox = new Border { CornerRadius = new CornerRadius(9), BorderThickness = new Thickness(1), Padding = new Thickness(9, 6, 9, 6), Margin = new Thickness(0, 0, 0, 9) };
            qBox.SetResourceReference(Border.BackgroundProperty, "Inset");
            qBox.SetResourceReference(Border.BorderBrushProperty, "Line");
            var qStack = new StackPanel();
            string unk = UiStr("webmcp.inst.quota_unknown", "未知");
            qStack.Children.Add(BuildUnknownQuotaRow(UiStr("webmcp.inst.quota_label_1", "平台会话额度"), unk));
            qStack.Children.Add(BuildUnknownQuotaRow(UiStr("webmcp.inst.quota_label_2", "订阅 / 剩余配额"), unk));
            var qNote = new TextBlock { Text = UiStr("webmcp.inst.quota_unknown_note", "网页端不开放额度查询接口，我不显示估算值。"), FontSize = 10, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 0, 0) };
            qNote.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            qStack.Children.Add(qNote);
            qBox.Child = qStack;
            stack.Children.Add(qBox);

            // Action buttons
            WebMcpMemberItem capM = member;
            if (!isRevoked)
            {
                var actions = new UniformGrid { Columns = 3 };
                var pullBtn = new Button { Content = UiStr("webmcp.inst.btn_pull_room", "拉入房间"), FontSize = 11.5, MinHeight = 28, Padding = new Thickness(4, 2, 4, 2), Margin = new Thickness(0, 0, 6, 0) };
                SetDynamicStyle(pullBtn, "DsButtonBase");
                pullBtn.Click += delegate { OpenWebMemberPullRoomDialog(capM); };

                var promptBtn = new Button { Content = UiStr("webmcp.inst.btn_prompt", "提示词"), FontSize = 11.5, MinHeight = 28, Padding = new Thickness(4, 2, 4, 2), Margin = new Thickness(0, 0, 6, 0) };
                SetDynamicStyle(promptBtn, "DsButtonBase");
                promptBtn.Click += delegate { OpenWebMemberPromptDialog(capM); };

                var revokeBtn = new Button { Content = UiStr("webmcp.inst.btn_revoke", "撤销"), FontSize = 11.5, MinHeight = 28, Padding = new Thickness(4, 2, 4, 2) };
                SetDynamicStyle(revokeBtn, "DsButtonBase");
                revokeBtn.SetResourceReference(Control.ForegroundProperty, "StatusDangerInk");
                revokeBtn.Click += delegate { ConfirmAndRevokeWebMember(capM); };

                actions.Children.Add(pullBtn);
                actions.Children.Add(promptBtn);
                actions.Children.Add(revokeBtn);
                stack.Children.Add(actions);
            }
            else
            {
                var gotoConn = new Button { Content = UiStr("webmcp.inst.btn_goto_oauth_revoke", "去连接页吊销 OAuth"), FontSize = 11.5, MinHeight = 28, Padding = new Thickness(8, 2, 8, 2) };
                SetDynamicStyle(gotoConn, "DsButtonBase");
                gotoConn.Click += delegate { NavigateUnifiedRoute("Connection", null); };
                stack.Children.Add(gotoConn);
            }

            card.Child = stack;
            return card;
        }

        private static DockPanel BuildUnknownQuotaRow(string label, string unknownText)
        {
            var row = new DockPanel { Margin = new Thickness(0, 1, 0, 1) };
            var valTb = new TextBlock { Text = unknownText, FontSize = 11.5, FontWeight = FontWeights.SemiBold };
            valTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            DockPanel.SetDock(valTb, Dock.Right);
            row.Children.Add(valTb);
            var lblTb = new TextBlock { Text = label, FontSize = 11.5 };
            lblTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            row.Children.Add(lblTb);
            return row;
        }

        private void ConfirmAndRevokeWebMember(WebMcpMemberItem member)
        {
            if (member == null) return;
            var res = MessageBox.Show(
                window,
                UiStr("webmcp.inst.revoke_confirm", "撤销后，我会立即把这个网页成员移出所有房间、关闭它的消息矩阵边，并取消未生效的拉入预约。它的 OAuth 授权令牌会保留（它将无法再通过任何群聊工具收发消息）。如果你还想彻底作废它的登录令牌，可以到连接页的 OAuth 已授权客户端列表中单独吊销。确定撤销吗？"),
                UiStr("webmcp.inst.btn_revoke", "撤销"),
                MessageBoxButton.YesNo,
                MessageBoxImage.Warning);
            if (res != MessageBoxResult.Yes) return;
            Task.Run(delegate
            {
                int st;
                string err;
                var body = new Dictionary<string, object>
                {
                    { "principal_key", member.PrincipalKey ?? "" },
                    { "oauth_client_id", member.OAuthClientId ?? "" },
                    { "member_key", member.MemberKey ?? "" }
                };
                var resp = WebMcpAdminRequest("POST", "revoke", body, out st, out err);
                bool ok = resp != null && st == 200 && JsonBool(resp, "ok");
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    if (!ok)
                        MessageBox.Show(window, err ?? "revoke_failed", UiStr("webmcp.inst.btn_revoke", "撤销"), MessageBoxButton.OK, MessageBoxImage.Warning);
                    RefreshUnifiedWebMemberCardsAsync(true);
                }));
            });
        }

        private void OpenWebMemberPromptDialog(WebMcpMemberItem member)
        {
            if (member == null) return;
            string roomId = "";
            string roomTitle = "";
            if (member.Rooms.Count > 0)
            {
                roomId = member.Rooms[0].RoomId;
                roomTitle = member.Rooms[0].Title;
            }
            else if (member.PendingRooms.Count > 0)
            {
                roomId = member.PendingRooms[0].RoomId;
                roomTitle = member.PendingRooms[0].Title;
            }
            else
            {
                MessageBox.Show(window, UiStr("webmcp.inst.prompt_need_room", "请先把这个网页成员拉入一个群聊房间，再复制上岗提示词。"), UiStr("webmcp.group.prompt_window_title", "上岗提示词"), MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            string promptText = string.Equals(member.Platform, WebMcpGuideContent.PlatformMetaMuse, StringComparison.OrdinalIgnoreCase)
                ? WebMcpGuideContent.BuildMuseScheduledPollPrompt(roomId, roomTitle)
                : WebMcpGuideContent.BuildOnboardingPrompt(roomId, roomTitle);
            var dlg = new Window { Owner = window, Title = UiStr("webmcp.group.prompt_window_title", "上岗提示词"), Width = 560, Height = 430, WindowStartupLocation = WindowStartupLocation.CenterOwner, Background = UiTokens.Get("Canvas", "#0B1D16") };
            var sp = new DockPanel { Margin = new Thickness(16), LastChildFill = true };
            var btnRow = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 10, 0, 0) };
            var copyBtn = new Button { Content = UiStr("conn.copy", "复制"), MinHeight = 30, Padding = new Thickness(16, 4, 16, 4), Margin = new Thickness(0, 0, 8, 0) };
            SetDynamicStyle(copyBtn, "DsPrimaryButton");
            copyBtn.Click += delegate { CopyTextWithFlash(promptText, copyBtn, UiStr("conn.copy", "复制")); };
            var closeBtn = new Button { Content = UiStr("gc.close_btn", "关闭"), MinHeight = 30, Padding = new Thickness(14, 4, 14, 4) };
            SetDynamicStyle(closeBtn, "DsButtonBase");
            closeBtn.Click += delegate { dlg.Close(); };
            btnRow.Children.Add(copyBtn);
            btnRow.Children.Add(closeBtn);
            DockPanel.SetDock(btnRow, Dock.Bottom);
            sp.Children.Add(btnRow);
            var tb = new TextBox { Text = promptText, IsReadOnly = true, TextWrapping = TextWrapping.Wrap, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, FontSize = 12, Padding = new Thickness(10) };
            sp.Children.Add(tb);
            dlg.Content = sp;
            DesignSystem.Apply(dlg);
            dlg.ShowDialog();
        }

        private void OpenWebMemberPullRoomDialog(WebMcpMemberItem member)
        {
            if (member == null) return;
            Task.Run(delegate
            {
                Dictionary<string, object> listResp = null;
                bool ok = PostGroupChatRoute("room/list", new Dictionary<string, object>(), out listResp);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    if (!ok || listResp == null) return;
                    var rooms = GroupChatJsonDictList(listResp, "rooms");
                    if (rooms.Count == 0)
                    {
                        MessageBox.Show(window, UiStr("webmcp.inst.no_rooms", "目前没有可用的群聊房间，请先在群聊页创建一个房间。"), UiStr("webmcp.inst.btn_pick_room_title", "选择要拉入的房间"), MessageBoxButton.OK, MessageBoxImage.Information);
                        return;
                    }
                    var dlg = new Window { Owner = window, Title = UiStr("webmcp.inst.btn_pick_room_title", "选择要拉入的房间"), Width = 420, MaxHeight = 460, SizeToContent = SizeToContent.Height, WindowStartupLocation = WindowStartupLocation.CenterOwner, Background = UiTokens.Get("Canvas", "#0B1D16") };
                    var outer = new StackPanel { Margin = new Thickness(16) };
                    for (int i = 0; i < rooms.Count; i++)
                    {
                        var r = rooms[i];
                        string rid = GroupChatJsonStr(r, "room_id", "");
                        string rtitle = GroupChatJsonStr(r, "title", rid);
                        bool allowRem = GroupChatJsonBool(r, "allow_remote_members", false);
                        var btn = new Button
                        {
                            Content = rtitle + (allowRem ? "" : (" " + UiStr("webmcp.inst.pick_room_closed_flag", "（需先开启远程准入）"))),
                            HorizontalContentAlignment = HorizontalAlignment.Left,
                            MinHeight = 32,
                            Padding = new Thickness(12, 5, 12, 5),
                            Margin = new Thickness(0, 0, 0, 6)
                        };
                        SetDynamicStyle(btn, "DsButtonBase");
                        string capRid = rid;
                        bool capAllow = allowRem;
                        btn.Click += delegate
                        {
                            if (!capAllow)
                            {
                                var cf = MessageBox.Show(dlg, G.RemoteAllowConfirmBody, G.RemoteAllowConfirmTitle, MessageBoxButton.YesNo, MessageBoxImage.Warning);
                                if (cf != MessageBoxResult.Yes) return;
                            }
                            dlg.Close();
                            PullWebMemberIntoRoom(member, capRid, !capAllow);
                        };
                        outer.Children.Add(btn);
                    }
                    dlg.Content = new ScrollViewer { Content = outer, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
                    DesignSystem.Apply(dlg);
                    dlg.ShowDialog();
                }));
            });
        }

        private void PullWebMemberIntoRoom(WebMcpMemberItem member, string roomId, bool enableRoomRemoteFirst)
        {
            Task.Run(delegate
            {
                if (enableRoomRemoteFirst)
                {
                    Dictionary<string, object> raResp = null;
                    bool raOk = PostGroupChatRoute("room/remote-allow", new Dictionary<string, object>
                    {
                        { "room_id", roomId },
                        { "enabled", true },
                        { "confirm_remote_context_export", true }
                    }, out raResp);
                    if (!raOk)
                    {
                        if (window != null)
                            window.Dispatcher.BeginInvoke(new Action(delegate
                            {
                                MessageBox.Show(window, RespGroupChatError(raResp, UiStr("gc.remote_toggle_failed", "修改远程准入开关失败。")), UiStr("webmcp.inst.btn_pull_room", "拉入房间"), MessageBoxButton.OK, MessageBoxImage.Warning);
                            }));
                        return;
                    }
                }
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/invite", new Dictionary<string, object>
                {
                    { "room_id", roomId },
                    { "member_key", member.MemberKey ?? member.PrincipalKey }
                }, out resp);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    if (!ok)
                        MessageBox.Show(window, RespGroupChatError(resp, UiStr("gc.pull_remote_failed", "拉入远程主体失败。")), UiStr("webmcp.inst.btn_pull_room", "拉入房间"), MessageBoxButton.OK, MessageBoxImage.Warning);
                    else if (resp != null && GroupChatJsonBool(resp, "scheduled", false))
                        ShowCollabFeedback(UiStr("webmcp.inst.pull_scheduled_ok", "已预约拉入，该网页成员首次同步群消息时将自动入群。"), SemanticTone.Ok);
                    else
                        ShowCollabFeedback(UiStr("gc.pull_remote_ok", "已拉入远程主体。"), SemanticTone.Ok);
                    RefreshUnifiedWebMemberCardsAsync(true);
                }));
            });
        }
    }
}
