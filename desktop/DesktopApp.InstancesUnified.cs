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
            if (!unifiedInstancesMounted || unifiedInstancesCardsWrap == null) return;

            var agents = detectedAgents ?? new List<LocalAgentDescriptor>();
            int onlineCount = 0;
            var kinds = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < agents.Count; i++)
            {
                if (agents[i] == null) continue;
                if (agents[i].IsRunning) onlineCount++;
                kinds.Add(ResolveAgentKindSlugForHome(agents[i]));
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
            TextBlock onlineTb;
            var onlinePill = NewPillBadge(agent.IsRunning ? UiStr("inst.online", "在线") : UiStr("inst.offline", "离线"), out onlineTb);
            if (agent.IsRunning)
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
            string poolName = qPool != null
                ? GroupChatJsonStr(qPool, "label", GroupChatJsonStr(qPool, "pool_short", UiStr("inst.pool_unbound", "未归池")))
                : UiStr("inst.pool_unbound", "未归池");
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

            // Action buttons: 绑定 / 改名 / 移除
            var actions = new UniformGrid { Columns = 3 };
            LocalAgentDescriptor capAgent = agent;
            var bindBtn = new Button { Content = UiStr("inst.btn_bind", "绑定"), FontSize = 11.5, MinHeight = 28, Padding = new Thickness(4, 2, 4, 2), Margin = new Thickness(0, 0, 6, 0) };
            SetDynamicStyle(bindBtn, "DsButtonBase");
            bindBtn.Click += delegate
            {
                try { HandleBindInstanceDirectory(capAgent); } catch { }
                RenderUnifiedInstancesPage();
            };

            var renameBtn = new Button { Content = UiStr("inst.btn_rename", "改名"), FontSize = 11.5, MinHeight = 28, Padding = new Thickness(4, 2, 4, 2), Margin = new Thickness(0, 0, 6, 0) };
            SetDynamicStyle(renameBtn, "DsButtonBase");
            renameBtn.Click += delegate { OpenUnifiedRenameInstanceDialog(capAgent); };

            var removeBtn = new Button { Content = UiStr("inst.btn_remove", "移除"), FontSize = 11.5, MinHeight = 28, Padding = new Thickness(4, 2, 4, 2) };
            SetDynamicStyle(removeBtn, "DsButtonBase");
            removeBtn.IsEnabled = !agent.IsDefaultInstance && !agent.IsRunning && agent.IsProfileBound;
            removeBtn.Click += delegate
            {
                try { HandleRemoveInstanceRecord(capAgent); } catch { }
                RenderUnifiedInstancesPage();
            };

            actions.Children.Add(bindBtn);
            actions.Children.Add(renameBtn);
            actions.Children.Add(removeBtn);
            stack.Children.Add(actions);

            card.Child = stack;
            return card;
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
                    try { RefreshLocalAgents(false); } catch { }
                    RenderUnifiedInstancesPage();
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

            // 2. Exact resolved home path match.
            if (!string.IsNullOrEmpty(agentHome))
            {
                for (int i = 0; i < quotaInstancesList.Count; i++)
                {
                    var inst = quotaInstancesList[i];
                    if (inst == null) continue;
                    string ik = GroupChatJsonStr(inst, "kind", "");
                    if (!QuotaKindMatches(ik, slug)) continue;
                    string ih = NormalizeQuotaHomePath(GroupChatJsonStr(inst, "home_path_resolved", ""));
                    if (!string.IsNullOrEmpty(ih) && string.Equals(ih, agentHome, StringComparison.Ordinal))
                        return inst;
                }
            }

            // 3. Never fall back across accounts when this agent has a distinct fingerprint
            // or when multiple agents/records exist for the same kind.
            if (!string.IsNullOrEmpty(fp))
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
    }
}
