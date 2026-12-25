using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
using System.Windows.Shapes;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private Brush CollabInk { get { return window.TryFindResource("Ink") as Brush ?? Brushes.White; } }
        private string collabSubTab = "Matrix";
        private bool collabViewReady;
        private bool collabSuppressEvents;
        private Dictionary<string, object> lastInteropSnapshot;
        private string collabSelectedChainFilter = "";
        private string collabSelectedAgentFilter = "";
        private int lastChatMessageCount = -1;
        private CollaborationSidebar collabSidebar;
        private bool collabSidebarVisible;

        partial void InitializeCollaborationView()
        {
            Find<Button>("CollabSubTabMatrix").Click += delegate { SelectCollabSubTab("Matrix"); };
            Find<Button>("CollabSubTabChat").Click += delegate { SelectCollabSubTab("Chat"); };
            Find<Button>("CollabSubTabTimeline").Click += delegate { SelectCollabSubTab("Timeline"); };
            Find<Button>("CollabSubTabSwarm").Click += delegate { SelectCollabSubTab("Swarm"); };
            Find<Button>("SwarmGoToMatrixButton").Click += delegate { SelectCollabSubTab("Matrix"); };
            Find<Button>("CollabKillAllButton").Click += delegate { HandleCollabKillAll(); };
            Find<Button>("CollabSaveLimitsButton").Click += delegate { HandleCollabSaveLimits(); };
            Find<Button>("CollabChatPauseButton").Click += delegate { HandleCollabToggleChainPause(); };
            Find<Button>("CollabInterjectButton").Click += delegate { HandleCollabUserInterject(); };
            Find<CheckBox>("SwarmMasterToggle").Click += delegate { HandleSwarmMasterToggle(); };
            Find<Button>("CollabSidebarToggleButton").Click += delegate { ToggleCollaborationSidebar(); };
            Find<Button>("CollabSidebarEdgeButton").Click += delegate { FlipCollaborationSidebarEdge(); };
            Find<Button>("CollabChatClearAgentFilterButton").Click += delegate
            {
                collabSelectedAgentFilter = "";
                UpdateCollabAgentFilterBanner();
                RenderCollabChat(lastInteropSnapshot);
            };
            Find<ComboBox>("CollabChatChainFilter").SelectionChanged += delegate
            {
                if (collabSuppressEvents) return;
                var box = Find<ComboBox>("CollabChatChainFilter");
                var item = box.SelectedItem as ComboBoxItem;
                collabSelectedChainFilter = item != null && item.Tag != null ? item.Tag.ToString() : "";
                RenderCollabChat(lastInteropSnapshot);
            };
            collabViewReady = true;
            SelectCollabSubTab("Matrix");
            TranslateCollaborationView();
            UpdateCollabSidebarControls();
        }

        private CollaborationSidebar EnsureCollaborationSidebar()
        {
            if (collabSidebar == null)
            {
                collabSidebar = new CollaborationSidebar(OpenCollabChatForAgent);
                collabSidebar.PreferenceChanged += delegate { UpdateCollabSidebarControls(); };
                if (lastInteropSnapshot != null)
                    collabSidebar.ApplySnapshot(lastInteropSnapshot);
            }
            return collabSidebar;
        }

        private void ToggleCollaborationSidebar()
        {
            collabSidebarVisible = !collabSidebarVisible;
            if (collabSidebarVisible)
            {
                var sb = EnsureCollaborationSidebar();
                sb.UpdateTranslations();
                sb.ApplySnapshot(lastInteropSnapshot);
                sb.Show();
                sb.RepositionToCurrentMonitor();
            }
            else if (collabSidebar != null)
            {
                collabSidebar.Hide();
            }
            UpdateCollabSidebarControls();
        }

        private void FlipCollaborationSidebarEdge()
        {
            var sb = EnsureCollaborationSidebar();
            sb.SwitchEdge();
            UpdateCollabSidebarControls();
        }

        private void UpdateCollabSidebarControls()
        {
            if (!collabViewReady) return;
            Find<TextBlock>("CollabSidebarToggleLabel").Text = I18n.T(collabSidebarVisible ? "collab.sidebar_hide" : "collab.sidebar_show");
            bool isLeft = collabSidebar != null && collabSidebar.DockEdge == SidebarDockEdge.Left;
            Find<TextBlock>("CollabSidebarEdgeLabel").Text = I18n.T(isLeft ? "collab.sidebar_edge_left" : "collab.sidebar_edge_right");
        }

        private void UpdateCollabAgentFilterBanner()
        {
            if (!collabViewReady) return;
            var banner = Find<Border>("CollabChatAgentFilterBanner");
            if (string.IsNullOrEmpty(collabSelectedAgentFilter))
            {
                banner.Visibility = Visibility.Collapsed;
                return;
            }
            string display = ShortFp(collabSelectedAgentFilter);
            if (lastInteropSnapshot != null)
            {
                var nodes = JsonArray(lastInteropSnapshot, "nodes");
                if (nodes != null)
                {
                    foreach (var obj in nodes)
                    {
                        var n = obj as Dictionary<string, object>;
                        if (n != null && JsonString(n, "fingerprint") == collabSelectedAgentFilter)
                        {
                            display = (JsonString(n, "display_name") ?? display) + " (" + ShortFp(collabSelectedAgentFilter) + ")";
                            break;
                        }
                    }
                }
            }
            Find<TextBlock>("CollabChatAgentFilterText").Text = I18n.F("collab.sidebar_filter_active", display);
            Find<TextBlock>("CollabChatClearAgentFilterLabel").Text = I18n.T("collab.sidebar_filter_clear");
            banner.Visibility = Visibility.Visible;
        }

        internal void OpenCollabChatForAgent(string fingerprint)
        {
            if (!collabViewReady || string.IsNullOrEmpty(fingerprint)) return;
            try
            {
                if (!window.IsVisible) window.Show();
                if (window.WindowState == WindowState.Minimized) window.WindowState = WindowState.Normal;
                window.Activate();
            }
            catch { }
            collabSelectedAgentFilter = fingerprint;
            NavigateSettings("Collaboration");
            SelectCollabSubTab("Chat");
            UpdateCollabAgentFilterBanner();
            RenderCollabChat(lastInteropSnapshot);
            SendInteropAdminPost("/_hub/admin/interop/mark-read", new Dictionary<string, object> { { "fingerprint", fingerprint } }, "");
        }

        partial void CloseCollaborationSidebar()
        {
            if (collabSidebar != null)
            {
                try { collabSidebar.CloseSidebar(); }
                catch { }
                collabSidebar = null;
            }
        }

        partial void OnCollabRouteEntered(string subTab)
        {
            if (!collabViewReady) return;
            if (!string.IsNullOrEmpty(subTab))
                SelectCollabSubTab(subTab);
            else
                SelectCollabSubTab(collabSubTab);
            if (lastInteropSnapshot != null)
                ApplyInteropSnapshot(lastInteropSnapshot);
        }

        private void SelectCollabSubTab(string name)
        {
            if (!collabViewReady) return;
            if (name != "Matrix" && name != "Chat" && name != "Timeline" && name != "Swarm")
                name = "Matrix";
            collabSubTab = name;
            Find<StackPanel>("CollabMatrixPanel").Visibility = name == "Matrix" ? Visibility.Visible : Visibility.Collapsed;
            Find<StackPanel>("CollabChatPanel").Visibility = name == "Chat" ? Visibility.Visible : Visibility.Collapsed;
            Find<StackPanel>("CollabTimelinePanel").Visibility = name == "Timeline" ? Visibility.Visible : Visibility.Collapsed;
            Find<StackPanel>("SettingsSwarmPage").Visibility = name == "Swarm" ? Visibility.Visible : Visibility.Collapsed;

            var active = window.TryFindResource("DsTabActive") as Style;
            var idle = window.TryFindResource("DsTab") as Style;
            if (active != null && idle != null)
            {
                Find<Button>("CollabSubTabMatrix").Style = name == "Matrix" ? active : idle;
                Find<Button>("CollabSubTabChat").Style = name == "Chat" ? active : idle;
                Find<Button>("CollabSubTabTimeline").Style = name == "Timeline" ? active : idle;
                Find<Button>("CollabSubTabSwarm").Style = name == "Swarm" ? active : idle;
            }
        }

        partial void TranslateCollaborationView()
        {
            if (!collabViewReady) return;
            Find<TextBlock>("CollabPageTitle").Text = I18n.T("collab.title");
            Find<TextBlock>("CollabPageSubtitle").Text = I18n.T("collab.subtitle");
            Find<TextBlock>("CollabKillAllLabel").Text = I18n.T("collab.kill_all");
            Find<TextBlock>("CollabSubTabMatrixLabel").Text = I18n.T("collab.tab_matrix");
            Find<TextBlock>("CollabSubTabChatLabel").Text = I18n.T("collab.tab_chat");
            Find<TextBlock>("CollabSubTabTimelineLabel").Text = I18n.T("collab.tab_timeline");
            Find<TextBlock>("CollabSubTabSwarmLabel").Text = I18n.T("collab.tab_swarm");
            Find<TextBlock>("CollabMatrixTitle").Text = I18n.T("collab.matrix_title");
            Find<TextBlock>("CollabMatrixHint").Text = I18n.T("collab.matrix_hint");
            Find<TextBlock>("CollabSharedBearerText").Text = I18n.T("collab.shared_bearer_hint");
            Find<TextBlock>("CollabMatrixEmptyText").Text = I18n.T("collab.matrix_empty");
            Find<TextBlock>("CollabLimitsTitle").Text = I18n.T("collab.limits_title");
            Find<TextBlock>("CollabLimitDepthLabel").Text = I18n.T("collab.limit_depth");
            Find<TextBlock>("CollabLimitChainLabel").Text = I18n.T("collab.limit_chain");
            Find<TextBlock>("CollabLimitHourlyLabel").Text = I18n.T("collab.limit_hourly");
            Find<TextBlock>("CollabRemoteToggleLabel").Text = I18n.T("collab.remote_toggle");
            Find<TextBlock>("CollabSaveLimitsLabel").Text = I18n.T("collab.save_limits");
            Find<TextBlock>("CollabChatTitle").Text = I18n.T("collab.chat_title");
            Find<TextBlock>("CollabChatHint").Text = I18n.T("collab.chat_hint");
            Find<TextBlock>("CollabChatObserverText").Text = I18n.T("collab.chat_observer");
            Find<TextBlock>("CollabChatEmptyText").Text = I18n.T("collab.chat_empty");
            Find<TextBlock>("CollabInterjectLabel").Text = I18n.T("collab.interject_send");
            Find<TextBlock>("CollabTimelineTitle").Text = I18n.T("collab.timeline_title");
            Find<TextBlock>("CollabTimelineHint").Text = I18n.T("collab.timeline_hint");
            Find<TextBlock>("CollabTimelineEmptyText").Text = I18n.T("collab.timeline_empty");
            Find<TextBlock>("SwarmSubFeatureTitle").Text = I18n.T("collab.swarm_title");
            Find<TextBlock>("SwarmSubFeatureHint").Text = I18n.T("collab.swarm_hint");
            Find<TextBlock>("SwarmMasterToggleLabel").Text = I18n.T("collab.swarm_toggle");
            Find<TextBlock>("SwarmReadonlyTitle").Text = I18n.T("collab.swarm_readonly_title");
            Find<TextBlock>("SwarmGoToMatrixLabel").Text = I18n.T("collab.swarm_go_matrix");
            Find<TextBlock>("SwarmMatrixReadonlyEmpty").Text = I18n.T("collab.swarm_readonly_empty");
            UpdateCollabSidebarControls();
            UpdateCollabAgentFilterBanner();
            if (collabSidebar != null)
                collabSidebar.UpdateTranslations();
            ApplyInteropSnapshot(lastInteropSnapshot);
        }

        private void ShowCollabFeedback(string message, SemanticTone tone)
        {
            var tb = Find<TextBlock>("CollabFeedbackText");
            if (string.IsNullOrEmpty(message))
            {
                tb.Text = "";
                tb.Visibility = Visibility.Collapsed;
                return;
            }
            tb.Text = message;
            tb.Foreground = SemanticFg(tone);
            tb.Visibility = Visibility.Visible;
        }

        private void ApplyInteropSnapshot(Dictionary<string, object> interop)
        {
            if (!collabViewReady) return;
            lastInteropSnapshot = interop;
            if (interop == null)
            {
                ApplySemanticPill(
                    Find<Border>("CollabStatusBadge"),
                    Find<Ellipse>("CollabStatusDot"),
                    Find<TextBlock>("CollabStatusText"),
                    I18n.T("collab.status_offline"),
                    SemanticTone.Neutral);
                Find<Button>("CollabKillAllButton").IsEnabled = false;
                Find<Button>("CollabSaveLimitsButton").IsEnabled = false;
                Find<Button>("CollabInterjectButton").IsEnabled = false;
                Find<Button>("CollabChatPauseButton").IsEnabled = false;
                Find<CheckBox>("SwarmMasterToggle").IsEnabled = false;
                Find<Border>("CollabSharedBearerBanner").Visibility = Visibility.Collapsed;
                RenderCollabMatrix(null);
                RenderCollabChat(null);
                RenderCollabTimeline(null);
                RenderSwarmReadonlyMatrix(null);
                if (collabSidebar != null)
                    collabSidebar.ApplySnapshot(null);
                return;
            }

            Find<Border>("CollabSharedBearerBanner").Visibility =
                JsonBool(interop, "shared_bearer_single_client") ? Visibility.Visible : Visibility.Collapsed;

            Find<Button>("CollabKillAllButton").IsEnabled = true;
            Find<Button>("CollabSaveLimitsButton").IsEnabled = true;
            Find<Button>("CollabInterjectButton").IsEnabled = true;
            Find<Button>("CollabChatPauseButton").IsEnabled = true;
            Find<CheckBox>("SwarmMasterToggle").IsEnabled = true;

            bool emergency = JsonBool(interop, "emergency_stopped");
            int enabledEdges = 0;
            var matrixArr = JsonArray(interop, "matrix");
            if (matrixArr != null)
            {
                foreach (var obj in matrixArr)
                {
                    var d = obj as Dictionary<string, object>;
                    if (d != null && JsonString(d, "level") != "off")
                        enabledEdges++;
                }
            }
            if (emergency)
            {
                ApplySemanticPill(
                    Find<Border>("CollabStatusBadge"),
                    Find<Ellipse>("CollabStatusDot"),
                    Find<TextBlock>("CollabStatusText"),
                    I18n.T("collab.status_emergency"),
                    SemanticTone.Error);
            }
            else if (enabledEdges > 0)
            {
                ApplySemanticPill(
                    Find<Border>("CollabStatusBadge"),
                    Find<Ellipse>("CollabStatusDot"),
                    Find<TextBlock>("CollabStatusText"),
                    I18n.F("collab.status_active", enabledEdges),
                    SemanticTone.Ok);
            }
            else
            {
                ApplySemanticPill(
                    Find<Border>("CollabStatusBadge"),
                    Find<Ellipse>("CollabStatusDot"),
                    Find<TextBlock>("CollabStatusText"),
                    I18n.T("collab.status_all_off"),
                    SemanticTone.Neutral);
            }

            collabSuppressEvents = true;
            try
            {
                var limits = JsonDict(interop, "limits");
                if (limits != null)
                {
                    if (!Find<TextBox>("CollabLimitDepthBox").IsKeyboardFocused)
                        Find<TextBox>("CollabLimitDepthBox").Text = JsonLong(limits, "max_delegation_depth").ToString(CultureInfo.InvariantCulture);
                    if (!Find<TextBox>("CollabLimitChainBox").IsKeyboardFocused)
                        Find<TextBox>("CollabLimitChainBox").Text = JsonLong(limits, "max_chain_messages").ToString(CultureInfo.InvariantCulture);
                    if (!Find<TextBox>("CollabLimitHourlyBox").IsKeyboardFocused)
                        Find<TextBox>("CollabLimitHourlyBox").Text = JsonLong(limits, "max_delegations_per_hour").ToString(CultureInfo.InvariantCulture);
                    Find<CheckBox>("CollabRemoteToggle").IsChecked = JsonBool(limits, "allow_remote_interop");
                }
                Find<CheckBox>("SwarmMasterToggle").IsChecked = JsonBool(interop, "swarm_enabled");
                RefreshChainFilterOptions(interop);
                RefreshInterjectTargetOptions(interop);
            }
            finally
            {
                collabSuppressEvents = false;
            }

            RenderCollabMatrix(interop);
            RenderCollabChat(interop);
            RenderCollabTimeline(interop);
            RenderSwarmReadonlyMatrix(interop);
            if (collabSidebar != null)
                collabSidebar.ApplySnapshot(interop);
        }

        private void RefreshChainFilterOptions(Dictionary<string, object> interop)
        {
            var box = Find<ComboBox>("CollabChatChainFilter");
            box.Items.Clear();
            box.Items.Add(new ComboBoxItem { Content = I18n.T("collab.chain_all"), Tag = "" });
            var chains = JsonArray(interop, "chains");
            var selectedIdx = 0;
            if (chains != null)
            {
                int idx = 1;
                foreach (var obj in chains)
                {
                    var d = obj as Dictionary<string, object>;
                    if (d == null) continue;
                    var cid = JsonString(d, "chain_id");
                    if (string.IsNullOrEmpty(cid)) continue;
                    bool paused = JsonBool(d, "paused");
                    bool broken = JsonBool(d, "broken_by_emergency");
                    var label = cid + (broken ? " [✕]" : paused ? " [⏸]" : "");
                    box.Items.Add(new ComboBoxItem { Content = label, Tag = cid });
                    if (cid == collabSelectedChainFilter) selectedIdx = idx;
                    idx++;
                }
            }
            box.SelectedIndex = selectedIdx;
        }

        private void RefreshInterjectTargetOptions(Dictionary<string, object> interop)
        {
            var box = Find<ComboBox>("CollabInterjectTarget");
            var prevTag = "";
            var prevItem = box.SelectedItem as ComboBoxItem;
            if (prevItem != null && prevItem.Tag != null) prevTag = prevItem.Tag.ToString();
            box.Items.Clear();
            box.Items.Add(new ComboBoxItem { Content = I18n.T("collab.interject_all"), Tag = "*" });
            var nodes = JsonArray(interop, "nodes");
            int selectedIdx = 0;
            if (nodes != null)
            {
                int idx = 1;
                foreach (var obj in nodes)
                {
                    var d = obj as Dictionary<string, object>;
                    if (d == null) continue;
                    var fp = JsonString(d, "fingerprint");
                    var name = JsonString(d, "display_name");
                    box.Items.Add(new ComboBoxItem { Content = name + " (" + ShortFp(fp) + ")", Tag = fp });
                    if (fp == prevTag) selectedIdx = idx;
                    idx++;
                }
            }
            box.SelectedIndex = selectedIdx;
        }

        private void RenderCollabMatrix(Dictionary<string, object> interop)
        {
            var grid = Find<Grid>("CollabMatrixGrid");
            var empty = Find<Border>("CollabMatrixEmpty");
            grid.Children.Clear();
            grid.RowDefinitions.Clear();
            grid.ColumnDefinitions.Clear();

            var nodes = interop != null ? JsonArray(interop, "nodes") : null;
            if (nodes == null || nodes.Length == 0)
            {
                empty.Visibility = Visibility.Visible;
                return;
            }
            empty.Visibility = Visibility.Collapsed;

            var nodeList = new List<Dictionary<string, object>>();
            foreach (var obj in nodes)
            {
                var d = obj as Dictionary<string, object>;
                if (d != null) nodeList.Add(d);
            }

            var levelMap = new Dictionary<string, string>();
            var matrixArr = JsonArray(interop, "matrix");
            if (matrixArr != null)
            {
                foreach (var obj in matrixArr)
                {
                    var d = obj as Dictionary<string, object>;
                    if (d == null) continue;
                    var key = JsonString(d, "commander_fp") + "|" + JsonString(d, "target_fp");
                    levelMap[key] = JsonString(d, "level") ?? "off";
                }
            }

            // Columns: corner + 1 per target node
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(160) });
            for (int c = 0; c < nodeList.Count; c++)
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(150) });

            // Rows: header + 1 per commander node
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            for (int r = 0; r < nodeList.Count; r++)
                grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            var corner = new TextBlock
            {
                Text = I18n.T("collab.matrix_axis"),
                FontSize = 11,
                Foreground = Muted,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(4, 4, 8, 6)
            };
            Grid.SetRow(corner, 0);
            Grid.SetColumn(corner, 0);
            grid.Children.Add(corner);

            for (int c = 0; c < nodeList.Count; c++)
            {
                var n = nodeList[c];
                var header = new StackPanel { Margin = new Thickness(4, 2, 4, 6) };
                header.Children.Add(new TextBlock { Text = JsonString(n, "display_name"), FontSize = 12, FontWeight = FontWeights.SemiBold, Foreground = CollabInk, TextTrimming = TextTrimming.CharacterEllipsis });
                header.Children.Add(new TextBlock { Text = ShortFp(JsonString(n, "fingerprint")), FontSize = 10, Foreground = Muted });
                Grid.SetRow(header, 0);
                Grid.SetColumn(header, c + 1);
                grid.Children.Add(header);
            }

            for (int r = 0; r < nodeList.Count; r++)
            {
                var rowNode = nodeList[r];
                var rowFp = JsonString(rowNode, "fingerprint");
                var rowHeader = new StackPanel { Margin = new Thickness(4, 6, 8, 6), VerticalAlignment = VerticalAlignment.Center };
                rowHeader.Children.Add(new TextBlock { Text = JsonString(rowNode, "display_name"), FontSize = 12, FontWeight = FontWeights.SemiBold, Foreground = CollabInk, TextTrimming = TextTrimming.CharacterEllipsis });
                rowHeader.Children.Add(new TextBlock { Text = ShortFp(rowFp) + " · " + JsonString(rowNode, "client_type"), FontSize = 10, Foreground = Muted });
                Grid.SetRow(rowHeader, r + 1);
                Grid.SetColumn(rowHeader, 0);
                grid.Children.Add(rowHeader);

                for (int c = 0; c < nodeList.Count; c++)
                {
                    var colFp = JsonString(nodeList[c], "fingerprint");
                    if (rowFp == colFp)
                    {
                        var dash = new Border
                        {
                            Margin = new Thickness(4, 4, 4, 4),
                            Padding = new Thickness(8, 6, 8, 6),
                            CornerRadius = new CornerRadius(6),
                            Background = window.TryFindResource("InsetBg") as Brush ?? Brushes.Transparent,
                            Child = new TextBlock { Text = "—", Foreground = Muted, HorizontalAlignment = HorizontalAlignment.Center, FontSize = 12 }
                        };
                        Grid.SetRow(dash, r + 1);
                        Grid.SetColumn(dash, c + 1);
                        grid.Children.Add(dash);
                        continue;
                    }

                    string currentLevel;
                    if (!levelMap.TryGetValue(rowFp + "|" + colFp, out currentLevel))
                        currentLevel = "off";

                    bool delegateEnabled = JsonBool(interop, "delegate_tier_enabled");
                    var combo = new ComboBox { MinHeight = 28, Margin = new Thickness(4, 4, 4, 4), FontSize = 11 };
                    combo.Items.Add(new ComboBoxItem { Content = I18n.T("collab.level_off"), Tag = "off" });
                    combo.Items.Add(new ComboBoxItem { Content = I18n.T("collab.level_message"), Tag = "message" });
                    var delegateItem = new ComboBoxItem
                    {
                        Content = I18n.T(delegateEnabled ? "collab.level_delegate" : "collab.level_delegate_unavailable"),
                        Tag = "delegate",
                        IsEnabled = delegateEnabled
                    };
                    combo.Items.Add(delegateItem);
                    if (delegateEnabled)
                        combo.SelectedIndex = currentLevel == "delegate" ? 2 : currentLevel == "message" ? 1 : 0;
                    else
                        combo.SelectedIndex = (currentLevel == "message" || currentLevel == "delegate") ? 1 : 0;

                    var cmdFp = rowFp;
                    var tgtFp = colFp;
                    var prevLvl = currentLevel;
                    var cmdName = JsonString(rowNode, "display_name");
                    var tgtName = JsonString(nodeList[c], "display_name");
                    combo.SelectionChanged += delegate
                    {
                        var sel = combo.SelectedItem as ComboBoxItem;
                        var nextLvl = sel != null && sel.Tag != null ? sel.Tag.ToString() : "off";
                        if (nextLvl == prevLvl) return;
                        HandleCollabMatrixChange(cmdFp, tgtFp, cmdName, tgtName, prevLvl, nextLvl);
                    };

                    Grid.SetRow(combo, r + 1);
                    Grid.SetColumn(combo, c + 1);
                    grid.Children.Add(combo);
                }
            }
        }

        private void RenderCollabChat(Dictionary<string, object> interop)
        {
            var container = Find<StackPanel>("CollabChatMessages");
            var empty = Find<Border>("CollabChatEmpty");
            var pauseLabel = Find<TextBlock>("CollabChatPauseLabel");
            container.Children.Clear();

            var msgs = interop != null ? JsonArray(interop, "messages") : null;
            if (msgs == null || msgs.Length == 0)
            {
                empty.Visibility = Visibility.Visible;
                pauseLabel.Text = I18n.T("collab.pause_chain");
                return;
            }

            bool anyPaused = JsonBool(JsonDict(interop, "limits"), "global_paused");
            var chains = JsonArray(interop, "chains");
            if (chains != null)
            {
                foreach (var chObj in chains)
                {
                    var ch = chObj as Dictionary<string, object>;
                    if (ch == null) continue;
                    var cid = JsonString(ch, "chain_id");
                    if (string.IsNullOrEmpty(collabSelectedChainFilter) || cid == collabSelectedChainFilter)
                    {
                        if (JsonBool(ch, "paused")) anyPaused = true;
                    }
                }
            }
            pauseLabel.Text = I18n.T(anyPaused ? "collab.resume_chain" : "collab.pause_chain");

            int shown = 0;
            foreach (var obj in msgs)
            {
                var m = obj as Dictionary<string, object>;
                if (m == null) continue;
                var cid = JsonString(m, "chain_id");
                if (!string.IsNullOrEmpty(collabSelectedChainFilter) && cid != collabSelectedChainFilter)
                    continue;
                if (!string.IsNullOrEmpty(collabSelectedAgentFilter))
                {
                    var fromFp = JsonString(m, "from_fp") ?? "";
                    var toFp = JsonString(m, "to_fp") ?? "";
                    if (fromFp != collabSelectedAgentFilter && toFp != collabSelectedAgentFilter && toFp != "*")
                        continue;
                }
                container.Children.Add(BuildChatBubble(m));
                shown++;
            }
            empty.Visibility = shown == 0 ? Visibility.Visible : Visibility.Collapsed;
            if (shown != lastChatMessageCount)
            {
                lastChatMessageCount = shown;
                Find<ScrollViewer>("CollabChatScroll").ScrollToBottom();
            }
        }

        private UIElement BuildChatBubble(Dictionary<string, object> m)
        {
            var senderKind = JsonString(m, "sender_kind") ?? "agent";
            var kind = JsonString(m, "kind") ?? "message";
            var status = JsonString(m, "delivery_status") ?? "queued";
            bool isUser = senderKind == "user";
            bool isBlocked = kind == "blocked_secret" || status == "blocked";
            bool isLimited = JsonBool(m, "limited");
            bool isBroken = JsonBool(m, "chain_broken");
            var msgId = JsonString(m, "id") ?? "";
            var fromLabel = JsonString(m, "from_label") ?? "";
            var toLabel = JsonString(m, "to_label") ?? "";
            var fromFp = JsonString(m, "from_fp") ?? "";
            var toFp = JsonString(m, "to_fp") ?? "";
            var body = JsonString(m, "text") ?? "";
            var resultSummary = JsonString(m, "result_summary") ?? "";
            var note = JsonString(m, "status_note") ?? "";

            Brush bg = isUser
                ? new SolidColorBrush(Color.FromArgb(48, 59, 130, 246))
                : isBlocked
                    ? new SolidColorBrush(Color.FromArgb(44, 239, 68, 68))
                    : new SolidColorBrush(Color.FromArgb(24, 255, 255, 255));
            Brush border = isUser
                ? new SolidColorBrush(Color.FromArgb(140, 96, 165, 250))
                : isBlocked
                    ? new SolidColorBrush(Color.FromArgb(150, 248, 113, 113))
                    : (window.TryFindResource("Line") as Brush ?? Brushes.Gray);

            var card = new Border
            {
                Background = bg,
                BorderBrush = border,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(8),
                Padding = new Thickness(12, 9, 12, 9),
                Margin = new Thickness(0, 0, 0, 7)
            };

            var stack = new StackPanel();
            var header = new DockPanel { LastChildFill = false };

            var routePanel = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            if (isUser)
            {
                routePanel.Children.Add(new Border
                {
                    Background = new SolidColorBrush(Color.FromArgb(90, 59, 130, 246)),
                    CornerRadius = new CornerRadius(4),
                    Padding = new Thickness(6, 1, 6, 1),
                    Margin = new Thickness(0, 0, 6, 0),
                    Child = new TextBlock { Text = I18n.T("collab.badge_user_source"), FontSize = 10, FontWeight = FontWeights.SemiBold, Foreground = Brushes.White }
                });
            }
            else
            {
                routePanel.Children.Add(new Border
                {
                    Background = new SolidColorBrush(Color.FromArgb(50, 245, 158, 11)),
                    CornerRadius = new CornerRadius(4),
                    Padding = new Thickness(6, 1, 6, 1),
                    Margin = new Thickness(0, 0, 6, 0),
                    Child = new TextBlock { Text = I18n.T("collab.badge_other_agent"), FontSize = 10, Foreground = AmberInk }
                });
            }

            routePanel.Children.Add(new TextBlock
            {
                Text = fromLabel + " (" + ShortFp(fromFp) + ")  →  " + toLabel + (string.IsNullOrEmpty(toFp) || toFp == "*" ? "" : " (" + ShortFp(toFp) + ")"),
                FontSize = 12,
                FontWeight = FontWeights.SemiBold,
                Foreground = CollabInk,
                VerticalAlignment = VerticalAlignment.Center
            });
            DockPanel.SetDock(routePanel, Dock.Left);
            header.Children.Add(routePanel);

            var statusTag = FormatInteropStatusBadge(status, isLimited, isBroken);
            var statusTone = status == "replied" ? SemanticTone.Ok
                : (status == "blocked" || status == "voided_emergency" || status == "timed_out" || isBroken) ? SemanticTone.Error
                : (status == "queued" || status == "in_progress") ? SemanticTone.Warn
                : SemanticTone.Neutral;

            var statusPill = new Border
            {
                Background = SemanticBg(statusTone),
                BorderBrush = SemanticBorder(statusTone),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(10),
                Padding = new Thickness(8, 2, 8, 2),
                Child = new TextBlock { Text = statusTag, FontSize = 10, Foreground = SemanticFg(statusTone) }
            };
            DockPanel.SetDock(statusPill, Dock.Right);
            header.Children.Add(statusPill);
            stack.Children.Add(header);

            var preview = body.Length > 180 ? body.Substring(0, 180) + "…" : body;
            stack.Children.Add(new TextBlock
            {
                Text = preview,
                FontSize = 12,
                Foreground = CollabInk,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 5, 0, 0)
            });

            if (!string.IsNullOrEmpty(resultSummary))
            {
                stack.Children.Add(new TextBlock
                {
                    Text = I18n.F("collab.result_prefix", resultSummary),
                    FontSize = 11,
                    Foreground = OnlineInk,
                    TextWrapping = TextWrapping.Wrap,
                    Margin = new Thickness(0, 4, 0, 0)
                });
            }
            if (!string.IsNullOrEmpty(note))
            {
                stack.Children.Add(new TextBlock
                {
                    Text = note,
                    FontSize = 10,
                    Foreground = isBroken || isBlocked ? ErrorInk : Muted,
                    TextWrapping = TextWrapping.Wrap,
                    Margin = new Thickness(0, 3, 0, 0)
                });
            }

            var actions = new WrapPanel { Margin = new Thickness(0, 6, 0, 0) };
            var detailBtn = new Button
            {
                Content = I18n.T("collab.view_detail"),
                Style = window.TryFindResource("SmallActionButton") as Style,
                Padding = new Thickness(8, 2, 8, 2),
                Margin = new Thickness(0, 0, 6, 0),
                FontSize = 11
            };
            detailBtn.Click += delegate { ShowCollabMessageDetailDialog(m); };
            actions.Children.Add(detailBtn);

            if (status == "queued" && !isUser)
            {
                var cancelBtn = new Button
                {
                    Content = I18n.T("collab.cancel_queued"),
                    Style = window.TryFindResource("SmallActionButton") as Style,
                    Padding = new Thickness(8, 2, 8, 2),
                    Margin = new Thickness(0, 0, 6, 0),
                    FontSize = 11
                };
                cancelBtn.Click += delegate { HandleCollabCancelMessage(msgId); };
                actions.Children.Add(cancelBtn);
            }
            actions.Children.Add(new TextBlock
            {
                Text = FormatUnixTs(JsonDouble(m, "created_at")) + " · " + (JsonString(m, "chain_id") ?? ""),
                FontSize = 10,
                Foreground = Muted,
                VerticalAlignment = VerticalAlignment.Center
            });
            stack.Children.Add(actions);

            card.Child = stack;
            return card;
        }

        private void RenderCollabTimeline(Dictionary<string, object> interop)
        {
            var container = Find<StackPanel>("CollabTimelineRows");
            var empty = Find<Border>("CollabTimelineEmpty");
            container.Children.Clear();
            var rows = interop != null ? JsonArray(interop, "timeline") : null;
            if (rows == null || rows.Length == 0)
            {
                empty.Visibility = Visibility.Visible;
                return;
            }
            empty.Visibility = Visibility.Collapsed;
            foreach (var obj in rows)
            {
                var ev = obj as Dictionary<string, object>;
                if (ev == null) continue;
                var evType = JsonString(ev, "event_type") ?? "";
                bool warn = evType.StartsWith("blocked") || evType == "rejected_spoof" || evType == "emergency_stop_break";
                var rowBorder = new Border
                {
                    Background = new SolidColorBrush(Color.FromArgb(warn ? (byte)36 : (byte)16, warn ? (byte)239 : (byte)255, warn ? (byte)68 : (byte)255, warn ? (byte)68 : (byte)255)),
                    CornerRadius = new CornerRadius(6),
                    Padding = new Thickness(10, 6, 10, 6),
                    Margin = new Thickness(0, 0, 0, 5)
                };
                var sp = new StackPanel();
                sp.Children.Add(new TextBlock
                {
                    Text = "[" + FormatUnixTs(JsonDouble(ev, "ts")) + "]  " + (JsonString(ev, "summary") ?? ""),
                    FontSize = 12,
                    Foreground = warn ? ErrorInk : CollabInk,
                    TextWrapping = TextWrapping.Wrap
                });
                var meta = new List<string>();
                var cid = JsonString(ev, "chain_id");
                var appr = JsonString(ev, "approval_record");
                if (!string.IsNullOrEmpty(cid)) meta.Add("chain=" + cid);
                if (!string.IsNullOrEmpty(appr)) meta.Add("approval=" + appr);
                if (meta.Count > 0)
                {
                    sp.Children.Add(new TextBlock
                    {
                        Text = string.Join("  ·  ", meta.ToArray()),
                        FontSize = 10,
                        Foreground = Muted,
                        Margin = new Thickness(0, 2, 0, 0)
                    });
                }
                rowBorder.Child = sp;
                container.Children.Add(rowBorder);
            }
        }

        private void RenderSwarmReadonlyMatrix(Dictionary<string, object> interop)
        {
            var container = Find<StackPanel>("SwarmMatrixReadonlyRows");
            var empty = Find<TextBlock>("SwarmMatrixReadonlyEmpty");
            container.Children.Clear();
            var list = interop != null ? JsonArray(interop, "swarm_readonly_members") : null;
            if (list == null || list.Length == 0)
            {
                empty.Visibility = Visibility.Visible;
                return;
            }
            empty.Visibility = Visibility.Collapsed;
            foreach (var obj in list)
            {
                var item = obj as Dictionary<string, object>;
                if (item == null) continue;
                var lvl = JsonString(item, "level") ?? "off";
                var lvlText = lvl == "delegate" ? I18n.T("collab.level_delegate") : I18n.T("collab.level_message");
                container.Children.Add(new TextBlock
                {
                    Text = string.Format("• {0} ({1})  →  {2} ({3})   [{4}]",
                        JsonString(item, "commander_name"),
                        ShortFp(JsonString(item, "commander_fp")),
                        JsonString(item, "target_name"),
                        ShortFp(JsonString(item, "target_fp")),
                        lvlText),
                    FontSize = 12,
                    Foreground = CollabInk,
                    Margin = new Thickness(0, 2, 0, 2),
                    TextWrapping = TextWrapping.Wrap
                });
            }
        }

        private void HandleCollabMatrixChange(string cmdFp, string tgtFp, string cmdName, string tgtName, string prevLvl, string nextLvl)
        {
            if (nextLvl == "delegate" && !JsonBool(lastInteropSnapshot, "delegate_tier_enabled"))
            {
                ShowCollabFeedback(I18n.T("collab.level_delegate_unavailable"), SemanticTone.Warn);
                ApplyInteropSnapshot(lastInteropSnapshot);
                return;
            }
            bool ack = false;
            if (nextLvl != "off" && prevLvl == "off")
            {
                var msg = I18n.F("collab.risk_confirm_body", cmdName, tgtName);
                var result = MessageBox.Show(window, msg, I18n.T("collab.risk_confirm_title"), MessageBoxButton.OKCancel, MessageBoxImage.Warning);
                if (result != MessageBoxResult.OK)
                {
                    ApplyInteropSnapshot(lastInteropSnapshot);
                    return;
                }
                ack = true;
            }
            var body = new Dictionary<string, object>
            {
                { "commander_fp", cmdFp },
                { "target_fp", tgtFp },
                { "level", nextLvl },
                { "risk_acknowledged", ack }
            };
            SendInteropAdminPost("/_hub/admin/interop/matrix", body, I18n.T("collab.saved_ok"));
        }

        private void HandleCollabKillAll()
        {
            SendInteropAdminPost("/_hub/admin/interop/matrix/disable-all", new Dictionary<string, object>(), I18n.T("collab.killed_all_ok"));
        }

        private void HandleCollabSaveLimits()
        {
            int depth, chainCap, hourlyCap;
            if (!int.TryParse(Find<TextBox>("CollabLimitDepthBox").Text, out depth) ||
                !int.TryParse(Find<TextBox>("CollabLimitChainBox").Text, out chainCap) ||
                !int.TryParse(Find<TextBox>("CollabLimitHourlyBox").Text, out hourlyCap))
            {
                ShowCollabFeedback(I18n.T("collab.invalid_limits"), SemanticTone.Error);
                return;
            }
            var body = new Dictionary<string, object>
            {
                { "max_delegation_depth", depth },
                { "max_chain_messages", chainCap },
                { "max_delegations_per_hour", hourlyCap },
                { "allow_remote_interop", Find<CheckBox>("CollabRemoteToggle").IsChecked == true }
            };
            SendInteropAdminPost("/_hub/admin/interop/limits", body, I18n.T("collab.saved_ok"));
        }

        private void HandleSwarmMasterToggle()
        {
            if (collabSuppressEvents) return;
            bool enabled = Find<CheckBox>("SwarmMasterToggle").IsChecked == true;
            SendInteropAdminPost("/_hub/admin/interop/swarm-toggle", new Dictionary<string, object> { { "enabled", enabled } }, I18n.T("collab.saved_ok"));
        }

        private void HandleCollabToggleChainPause()
        {
            bool currentlyPaused = Find<TextBlock>("CollabChatPauseLabel").Text == I18n.T("collab.resume_chain");
            var path = currentlyPaused ? "/_hub/admin/interop/chain/resume" : "/_hub/admin/interop/chain/pause";
            var body = new Dictionary<string, object>();
            if (!string.IsNullOrEmpty(collabSelectedChainFilter))
                body["chain_id"] = collabSelectedChainFilter;
            SendInteropAdminPost(path, body, I18n.T(currentlyPaused ? "collab.chain_resumed_ok" : "collab.chain_paused_ok"));
        }

        private void HandleCollabCancelMessage(string msgId)
        {
            SendInteropAdminPost("/_hub/admin/interop/message/cancel", new Dictionary<string, object> { { "message_id", msgId } }, I18n.T("collab.canceled_ok"));
        }

        private void HandleCollabUserInterject()
        {
            var input = Find<TextBox>("CollabInterjectInput");
            var text = (input.Text ?? "").Trim();
            if (string.IsNullOrEmpty(text)) return;
            var targetBox = Find<ComboBox>("CollabInterjectTarget");
            var targetItem = targetBox.SelectedItem as ComboBoxItem;
            var toFp = targetItem != null && targetItem.Tag != null ? targetItem.Tag.ToString() : "*";
            var body = new Dictionary<string, object>
            {
                { "text", text },
                { "to_fp", toFp }
            };
            if (!string.IsNullOrEmpty(collabSelectedChainFilter))
                body["chain_id"] = collabSelectedChainFilter;
            input.Text = "";
            SendInteropAdminPost("/_hub/admin/interop/interject", body, I18n.T("collab.interject_ok"));
        }

        private void ShowCollabMessageDetailDialog(Dictionary<string, object> m)
        {
            var dlg = new Window
            {
                Owner = window,
                Title = I18n.T("collab.detail_title"),
                Width = 620,
                Height = 460,
                WindowStartupLocation = WindowStartupLocation.CenterOwner,
                ResizeMode = ResizeMode.CanResizeWithGrip
            };
            DesignSystem.Apply(dlg);
            var root = new StackPanel { Margin = new Thickness(18) };
            root.Children.Add(new TextBlock
            {
                Text = string.Format("{0} ({1}) → {2} ({3}) · {4}",
                    JsonString(m, "from_label"), ShortFp(JsonString(m, "from_fp")),
                    JsonString(m, "to_label"), ShortFp(JsonString(m, "to_fp")),
                    JsonString(m, "id")),
                FontSize = 12,
                FontWeight = FontWeights.SemiBold,
                Foreground = CollabInk,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 0, 0, 8)
            });
            var sb = new StringBuilder();
            sb.AppendLine(I18n.T("collab.detail_body_label"));
            sb.AppendLine(JsonString(m, "text") ?? "");
            var resultFull = JsonString(m, "result_full");
            if (!string.IsNullOrEmpty(resultFull))
            {
                sb.AppendLine();
                sb.AppendLine(I18n.T("collab.detail_result_label"));
                sb.AppendLine(resultFull);
            }
            var note = JsonString(m, "status_note");
            if (!string.IsNullOrEmpty(note))
            {
                sb.AppendLine();
                sb.AppendLine(I18n.T("collab.detail_note_label") + ": " + note);
            }
            var box = new TextBox
            {
                Text = sb.ToString(),
                IsReadOnly = true,
                TextWrapping = TextWrapping.Wrap,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                Height = 320
            };
            root.Children.Add(box);
            var closeBtn = new Button { Content = I18n.T("common.close"), Style = window.TryFindResource("SecondaryButton") as Style, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 12, 0, 0), Padding = new Thickness(16, 5, 16, 5) };
            closeBtn.Click += delegate { dlg.Close(); };
            root.Children.Add(closeBtn);
            dlg.Content = root;
            dlg.ShowDialog();
        }

        private void SendInteropAdminPost(string path, Dictionary<string, object> body, string okMessage)
        {
            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = TryPostHubAdminJson(path, body, out resp);
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    if (ok && resp != null)
                    {
                        var interop = JsonDict(resp, "interop");
                        if (interop != null) ApplyInteropSnapshot(interop);
                        ShowCollabFeedback(okMessage, SemanticTone.Ok);
                    }
                    else
                    {
                        var err = resp != null ? (JsonString(resp, "message") ?? JsonString(resp, "error") ?? I18n.T("collab.action_failed")) : I18n.T("collab.action_failed");
                        ShowCollabFeedback(err, SemanticTone.Error);
                    }
                }));
            });
        }

        private static bool TryPostHubAdminJson(string routePath, Dictionary<string, object> body, out Dictionary<string, object> payload)
        {
            payload = null;
            int port;
            string token;
            if (!TryReadHubEndpoint(out port, out token))
                return false;
            var json = new JavaScriptSerializer().Serialize(body ?? new Dictionary<string, object>());
            var bytes = Encoding.UTF8.GetBytes(json);
            var request = (HttpWebRequest)WebRequest.Create(string.Format("http://127.0.0.1:{0}{1}", port, routePath));
            request.Method = "POST";
            request.Timeout = 8000;
            request.ReadWriteTimeout = 8000;
            request.ContentType = "application/json; charset=utf-8";
            request.ContentLength = bytes.Length;
            request.Headers["Authorization"] = "Bearer " + token;
            request.Accept = "application/json";
            try
            {
                using (var reqStream = request.GetRequestStream())
                    reqStream.Write(bytes, 0, bytes.Length);
                using (var response = (HttpWebResponse)request.GetResponse())
                using (var stream = response.GetResponseStream())
                {
                    if (stream != null)
                        using (var reader = new StreamReader(stream, Encoding.UTF8))
                            payload = new JavaScriptSerializer().DeserializeObject(reader.ReadToEnd()) as Dictionary<string, object>;
                    return (int)response.StatusCode >= 200 && (int)response.StatusCode < 300;
                }
            }
            catch (WebException ex)
            {
                var errResp = ex.Response as HttpWebResponse;
                if (errResp != null)
                {
                    try
                    {
                        using (var stream = errResp.GetResponseStream())
                            if (stream != null)
                                using (var reader = new StreamReader(stream, Encoding.UTF8))
                                    payload = new JavaScriptSerializer().DeserializeObject(reader.ReadToEnd()) as Dictionary<string, object>;
                    }
                    catch { }
                }
                return false;
            }
        }

        private static string FormatInteropStatusBadge(string status, bool limited, bool broken)
        {
            if (broken) return I18n.T("collab.st_broken");
            switch (status)
            {
                case "queued": return limited ? I18n.T("collab.st_queued_limited") : I18n.T("collab.st_queued");
                case "delivered": return I18n.T("collab.st_delivered");
                case "in_progress": return I18n.T("collab.st_in_progress");
                case "replied": return I18n.T("collab.st_replied");
                case "canceled": return I18n.T("collab.st_canceled");
                case "voided_emergency": return I18n.T("collab.st_voided");
                case "timed_out": return I18n.T("collab.st_timed_out");
                case "blocked": return I18n.T("collab.st_blocked");
                default: return status;
            }
        }

        private static string ShortFp(string fp)
        {
            if (string.IsNullOrEmpty(fp)) return "—";
            if (fp == "local_user") return "local";
            if (fp == "*") return "*";
            return fp.Length > 8 ? fp.Substring(fp.Length - 8) : fp;
        }

        private static string FormatUnixTs(double ts)
        {
            if (ts <= 0) return "";
            var dt = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(ts).ToLocalTime();
            return dt.ToString("HH:mm:ss", CultureInfo.InvariantCulture);
        }

        private static Dictionary<string, object> JsonDict(Dictionary<string, object> obj, string key)
        {
            object v;
            return (obj != null && obj.TryGetValue(key, out v)) ? v as Dictionary<string, object> : null;
        }

        private static object[] JsonArray(Dictionary<string, object> obj, string key)
        {
            object v;
            return (obj != null && obj.TryGetValue(key, out v)) ? v as object[] : null;
        }

        private static double JsonDouble(Dictionary<string, object> obj, string key)
        {
            object v;
            if (obj == null || !obj.TryGetValue(key, out v) || v == null) return 0;
            try { return Convert.ToDouble(v, CultureInfo.InvariantCulture); }
            catch { return 0; }
        }
    }
}
