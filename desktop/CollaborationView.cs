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
        private string collabSelectedSessionId = "";
        private string collabHighlightedMessageId = "";
        private string collabSelectedAgentFilter = "";
        private bool collabShowArchived;
        private int lastChatMessageCount = -1;
        private string lastCollabMatrixSig;
        private string lastCollabSessionsSig;
        private string lastCollabChatSig;
        private string lastCollabTimelineSig;
        private string lastCollabInterjectTargetSig;
        private readonly List<ComboBox> collabMatrixCombos = new List<ComboBox>();
        private bool collabMatrixDeferred;
        private Dictionary<string, object> deferredMatrixInterop;
        internal bool MatrixDropDownOpenForTest;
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
            Find<Button>("CollabChatPauseButton").Click += delegate { HandleCollabToggleSessionPause(); };
            Find<Button>("CollabChatGlobalPauseButton").Click += delegate { HandleCollabToggleGlobalPause(); };
            Find<Button>("CollabChatNewSessionButton").Click += delegate { ShowCreateSessionDialog(); };
            Find<Button>("CollabSessionCancelQueuedButton").Click += delegate { HandleCollabCancelSessionQueued(); };
            Find<Button>("CollabSessionArchiveButton").Click += delegate { HandleCollabToggleSessionArchive(); };
            Find<Button>("CollabSessionRoundsApplyButton").Click += delegate { HandleCollabApplySessionRounds(); };
            Find<CheckBox>("CollabChatShowArchivedToggle").Click += delegate
            {
                collabShowArchived = Find<CheckBox>("CollabChatShowArchivedToggle").IsChecked == true;
                lastCollabSessionsSig = null;
                lastCollabChatSig = null;
                RenderCollabSessions(lastInteropSnapshot);
                RenderCollabChat(lastInteropSnapshot);
            };
            Find<TextBox>("CollabContextRoundsBox").TextChanged += delegate { UpdateContextRoundsHintUi(); };
            Find<TextBox>("CollabSessionRoundsBox").TextChanged += delegate { UpdateSessionRoundsHintUi(); };
            Find<Button>("CollabInterjectButton").Click += delegate { HandleCollabUserInterject(); };
            Find<CheckBox>("SwarmMasterToggle").Click += delegate { HandleSwarmMasterToggle(); };
            Find<Button>("CollabSidebarToggleButton").Click += delegate { ToggleCollaborationSidebar(); };
            Find<Button>("CollabSidebarEdgeButton").Click += delegate { FlipCollaborationSidebarEdge(); };
            Find<Button>("CollabChatClearAgentFilterButton").Click += delegate
            {
                collabSelectedAgentFilter = "";
                UpdateCollabAgentFilterBanner();
                lastCollabChatSig = null;
                RenderCollabChat(lastInteropSnapshot);
            };
            Find<ComboBox>("CollabChatChainFilter").SelectionChanged += delegate
            {
                if (collabSuppressEvents) return;
                var box = Find<ComboBox>("CollabChatChainFilter");
                var item = box.SelectedItem as ComboBoxItem;
                collabSelectedChainFilter = item != null && item.Tag != null ? item.Tag.ToString() : "";
                if (!string.IsNullOrEmpty(collabSelectedChainFilter))
                    collabSelectedSessionId = collabSelectedChainFilter;
                lastCollabChatSig = null;
                RenderCollabChat(lastInteropSnapshot);
            };
            collabViewReady = true;
            SelectCollabSubTab("Matrix");
            TranslateCollaborationView();
            UpdateCollabSidebarControls();
            InitializeGroupChatRoomView();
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
            string jumpChain = "";
            string jumpMsg = "";
            if (lastInteropSnapshot != null)
            {
                var nodes = JsonArray(lastInteropSnapshot, "nodes");
                if (nodes != null)
                {
                    foreach (var obj in nodes)
                    {
                        var n = obj as Dictionary<string, object>;
                        if (n != null && JsonString(n, "fingerprint") == fingerprint)
                        {
                            jumpChain = JsonString(n, "latest_active_chain_id") ?? "";
                            jumpMsg = JsonString(n, "latest_message_id") ?? "";
                            break;
                        }
                    }
                }
            }
            if (!string.IsNullOrEmpty(jumpChain))
            {
                collabSelectedSessionId = jumpChain;
                collabSelectedChainFilter = jumpChain;
            }
            collabHighlightedMessageId = jumpMsg;
            NavigateSettings("Collaboration");
            SelectCollabSubTab("Chat");
            UpdateCollabAgentFilterBanner();
            lastCollabSessionsSig = null;
            lastCollabChatSig = null;
            RenderCollabSessions(lastInteropSnapshot);
            RenderCollabChat(lastInteropSnapshot);
            SendInteropAdminPost("/_hub/admin/interop/mark-read", new Dictionary<string, object> { { "fingerprint", fingerprint } }, "");
            if (!string.IsNullOrEmpty(jumpChain))
                SendInteropAdminPost("/_hub/admin/interop/session/read", new Dictionary<string, object> { { "chain_id", jumpChain } }, "");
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
            Find<TextBlock>("CollabContextRoundsLabel").Text = I18n.T("collab.ctx_default_label");
            Find<TextBlock>("CollabRemoteToggleLabel").Text = I18n.T("collab.remote_toggle");
            Find<TextBlock>("CollabSaveLimitsLabel").Text = I18n.T("collab.save_limits");
            Find<TextBlock>("CollabChatTitle").Text = I18n.T("collab.chat_title");
            Find<TextBlock>("CollabChatHint").Text = I18n.T("collab.chat_hint");
            Find<TextBlock>("CollabChatObserverText").Text = I18n.T("collab.chat_observer");
            Find<TextBlock>("CollabChatShowArchivedLabel").Text = I18n.T("collab.session_show_archived");
            Find<TextBlock>("CollabChatNewSessionLabel").Text = I18n.T("collab.session_new");
            Find<TextBlock>("CollabSessionCancelQueuedLabel").Text = I18n.T("collab.session_cancel_queued");
            Find<TextBlock>("CollabSessionRoundsLabel").Text = I18n.T("collab.ctx_session_label");
            Find<TextBlock>("CollabSessionRoundsApplyLabel").Text = I18n.T("collab.ctx_apply");
            Find<TextBlock>("CollabSessionsEmpty").Text = I18n.T("collab.session_empty");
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
            UpdateContextRoundsHintUi();
            UpdateSessionRoundsHintUi();
            UpdateCollabSidebarControls();
            UpdateCollabAgentFilterBanner();
            if (collabSidebar != null)
                collabSidebar.UpdateTranslations();
            lastCollabMatrixSig = null;
            lastCollabSessionsSig = null;
            lastCollabChatSig = null;
            lastCollabTimelineSig = null;
            lastCollabInterjectTargetSig = null;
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
                Find<Button>("CollabChatGlobalPauseButton").IsEnabled = false;
                Find<Button>("CollabChatNewSessionButton").IsEnabled = false;
                Find<Button>("CollabSessionCancelQueuedButton").IsEnabled = false;
                Find<Button>("CollabSessionArchiveButton").IsEnabled = false;
                Find<Button>("CollabSessionRoundsApplyButton").IsEnabled = false;
                Find<CheckBox>("SwarmMasterToggle").IsEnabled = false;
                Find<Border>("CollabSharedBearerBanner").Visibility = Visibility.Collapsed;
                RenderCollabMatrix(null);
                RenderCollabSessions(null);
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
            Find<Button>("CollabChatGlobalPauseButton").IsEnabled = true;
            Find<Button>("CollabChatNewSessionButton").IsEnabled = true;
            Find<Button>("CollabSessionCancelQueuedButton").IsEnabled = true;
            Find<Button>("CollabSessionArchiveButton").IsEnabled = true;
            Find<Button>("CollabSessionRoundsApplyButton").IsEnabled = true;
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
                    if (!Find<TextBox>("CollabContextRoundsBox").IsKeyboardFocused)
                        Find<TextBox>("CollabContextRoundsBox").Text = JsonLong(limits, "default_context_rounds").ToString(CultureInfo.InvariantCulture);
                    Find<CheckBox>("CollabRemoteToggle").IsChecked = JsonBool(limits, "allow_remote_interop");
                    bool globalPaused = JsonBool(limits, "global_paused");
                    Find<TextBlock>("CollabChatGlobalPauseLabel").Text = I18n.T(globalPaused ? "collab.session_global_resume" : "collab.session_global_pause");
                }
                UpdateContextRoundsHintUi();
                Find<CheckBox>("SwarmMasterToggle").IsChecked = JsonBool(interop, "swarm_enabled");
                RefreshChainFilterOptions(interop);
            }
            finally
            {
                collabSuppressEvents = false;
            }

            RenderCollabMatrix(interop);
            RenderCollabSessions(interop);
            RenderCollabChat(interop);
            RefreshInterjectTargetOptions(interop);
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

        private static string FormatContextRoundsEstimate(int rounds)
        {
            if (rounds <= 0)
                return I18n.T("collab.ctx_zero_note");
            int approxChars = rounds * 150;
            return I18n.F("collab.ctx_est_fmt", approxChars.ToString(CultureInfo.InvariantCulture));
        }

        private void UpdateContextRoundsHintUi()
        {
            var box = Find<TextBox>("CollabContextRoundsBox");
            var est = Find<TextBlock>("CollabContextRoundsEstimate");
            var warn = Find<TextBlock>("CollabContextRoundsWarn");
            if (box == null || est == null || warn == null) return;
            int rounds;
            if (!int.TryParse((box.Text ?? "").Trim(), out rounds)) rounds = 10;
            rounds = Math.Max(0, Math.Min(50, rounds));
            est.Text = FormatContextRoundsEstimate(rounds);
            if (rounds >= 50)
            {
                warn.Text = I18n.T("collab.ctx_max_warn");
                warn.Visibility = Visibility.Visible;
            }
            else
            {
                warn.Text = "";
                warn.Visibility = Visibility.Collapsed;
            }
        }

        private void UpdateSessionRoundsHintUi()
        {
            var box = Find<TextBox>("CollabSessionRoundsBox");
            var hint = Find<TextBlock>("CollabSessionRoundsHint");
            if (box == null || hint == null) return;
            string raw = (box.Text ?? "").Trim();
            if (string.IsNullOrEmpty(raw))
            {
                int defRounds = 10;
                if (lastInteropSnapshot != null)
                {
                    var lim = JsonDict(lastInteropSnapshot, "limits");
                    if (lim != null) defRounds = (int)JsonLong(lim, "default_context_rounds");
                }
                hint.Text = I18n.F("collab.ctx_inherit_fmt", defRounds.ToString(CultureInfo.InvariantCulture)) + " · " + FormatContextRoundsEstimate(defRounds);
                hint.Foreground = Muted;
                return;
            }
            int rounds;
            if (!int.TryParse(raw, out rounds)) rounds = 10;
            rounds = Math.Max(0, Math.Min(50, rounds));
            hint.Text = FormatContextRoundsEstimate(rounds) + (rounds >= 50 ? (" · " + I18n.T("collab.ctx_max_warn")) : "");
            hint.Foreground = rounds >= 50 ? AmberInk : Muted;
        }

        private string SessionDisplayTitle(Dictionary<string, object> chain)
        {
            if (chain == null) return "—";
            if (JsonBool(chain, "is_legacy_history"))
                return I18n.T("collab.session_legacy_title");
            string title = (JsonString(chain, "title") ?? "").Trim();
            if (!string.IsNullOrEmpty(title)) return title;
            string cid = JsonString(chain, "chain_id") ?? "—";
            return cid;
        }

        private List<Dictionary<string, object>> GetVisibleSessions(Dictionary<string, object> interop)
        {
            var result = new List<Dictionary<string, object>>();
            var chains = interop != null ? JsonArray(interop, "chains") : null;
            if (chains == null) return result;
            foreach (var obj in chains)
            {
                var c = obj as Dictionary<string, object>;
                if (c == null) continue;
                if (!collabShowArchived && JsonBool(c, "archived")) continue;
                result.Add(c);
            }
            return result;
        }

        private Dictionary<string, object> FindSelectedSession(Dictionary<string, object> interop)
        {
            var visible = GetVisibleSessions(interop);
            if (visible.Count == 0)
            {
                collabSelectedSessionId = "";
                return null;
            }
            if (!string.IsNullOrEmpty(collabSelectedSessionId))
            {
                foreach (var c in visible)
                {
                    if (JsonString(c, "chain_id") == collabSelectedSessionId)
                        return c;
                }
            }
            collabSelectedSessionId = JsonString(visible[0], "chain_id") ?? "";
            return visible[0];
        }

        private void RenderCollabSessions(Dictionary<string, object> interop)
        {
            var listPanel = Find<StackPanel>("CollabSessionList");
            var empty = Find<TextBlock>("CollabSessionsEmpty");
            if (listPanel == null || empty == null) return;
            var visible = GetVisibleSessions(interop);
            var active = FindSelectedSession(interop);
            string activeId = active != null ? (JsonString(active, "chain_id") ?? "") : "";

            var sb = new StringBuilder();
            sb.Append(I18n.CurrentLocale).Append('|').Append(collabShowArchived ? '1' : '0').Append('|').Append(activeId).Append('|');
            foreach (var c in visible)
            {
                sb.Append(JsonString(c, "chain_id")).Append(':')
                  .Append(JsonString(c, "title")).Append(':')
                  .Append(JsonString(c, "status")).Append(':')
                  .Append(JsonBool(c, "archived") ? '1' : '0').Append(':')
                  .Append(JsonLong(c, "unread_count")).Append(':')
                  .Append(JsonLong(c, "message_count")).Append(':')
                  .Append(JsonString(c, "last_message_summary")).Append(';');
            }
            string sig = sb.ToString();
            if (string.Equals(sig, lastCollabSessionsSig, StringComparison.Ordinal))
                return;
            lastCollabSessionsSig = sig;

            listPanel.Children.Clear();
            if (visible.Count == 0)
            {
                empty.Visibility = Visibility.Visible;
                return;
            }
            empty.Visibility = Visibility.Collapsed;

            foreach (var c in visible)
            {
                string cid = JsonString(c, "chain_id") ?? "";
                bool isSelected = cid == activeId;
                string status = JsonString(c, "status") ?? "active";
                bool isArchived = JsonBool(c, "archived");
                long unread = JsonLong(c, "unread_count");
                string lastSum = JsonString(c, "last_message_summary") ?? "";
                var partNames = new List<string>();
                var partsArr = JsonArray(c, "participants");
                if (partsArr != null)
                {
                    foreach (var pObj in partsArr)
                    {
                        var pd = pObj as Dictionary<string, object>;
                        if (pd != null)
                            partNames.Add(JsonString(pd, "display_name") ?? ShortFp(JsonString(pd, "fingerprint")));
                    }
                }
                string statusLabel = isArchived
                    ? I18n.T("collab.session_st_archived")
                    : status == "paused"
                        ? I18n.T("collab.session_st_paused")
                        : status == "ended"
                            ? I18n.T("collab.session_st_ended")
                            : I18n.T("collab.session_st_active");
                SemanticTone tone = isArchived ? SemanticTone.Neutral
                    : status == "paused" ? SemanticTone.Warn
                    : status == "ended" ? SemanticTone.Neutral
                    : SemanticTone.Ok;

                var btn = new Button
                {
                    HorizontalContentAlignment = HorizontalAlignment.Stretch,
                    Padding = new Thickness(8, 7, 8, 7),
                    Margin = new Thickness(0, 0, 0, 6),
                    Background = DesktopTheme.Brush(isSelected ? "Accent" : "Surface"),
                    BorderBrush = DesktopTheme.Brush(isSelected ? "Accent" : "Line"),
                    BorderThickness = new Thickness(1)
                };
                var sp = new StackPanel();
                var topRow = new DockPanel { LastChildFill = false };
                var titleTb = new TextBlock
                {
                    Text = SessionDisplayTitle(c),
                    FontSize = 12,
                    FontWeight = isSelected ? FontWeights.Bold : FontWeights.SemiBold,
                    Foreground = isSelected ? DesktopTheme.Brush("AccentInk") : CollabInk,
                    TextTrimming = TextTrimming.CharacterEllipsis,
                    MaxWidth = 135
                };
                DockPanel.SetDock(titleTb, Dock.Left);
                topRow.Children.Add(titleTb);
                if (unread > 0)
                {
                    var badge = new Border
                    {
                        Background = DesktopTheme.Brush(isSelected ? "AccentInk" : "Accent"),
                        CornerRadius = DesktopTheme.Radius("InsetRadius"),
                        Padding = new Thickness(5, 0, 5, 0),
                        VerticalAlignment = VerticalAlignment.Center,
                        Child = new TextBlock { Text = unread.ToString(CultureInfo.InvariantCulture), FontSize = 10, Foreground = DesktopTheme.Brush(isSelected ? "Accent" : "AccentInk") }
                    };
                    DockPanel.SetDock(badge, Dock.Right);
                    topRow.Children.Add(badge);
                }
                sp.Children.Add(topRow);
                sp.Children.Add(new TextBlock
                {
                    Text = statusLabel + (partNames.Count > 0 ? (" · " + string.Join(", ", partNames.ToArray())) : ""),
                    FontSize = 10,
                    Foreground = isSelected ? DesktopTheme.Brush("AccentInk") : SemanticFg(tone),
                    TextTrimming = TextTrimming.CharacterEllipsis,
                    Margin = new Thickness(0, 2, 0, 0)
                });
                if (!string.IsNullOrEmpty(lastSum))
                {
                    sp.Children.Add(new TextBlock
                    {
                        Text = lastSum,
                        FontSize = 10,
                        Foreground = isSelected ? DesktopTheme.Brush("AccentInk") : Muted,
                        TextTrimming = TextTrimming.CharacterEllipsis,
                        Margin = new Thickness(0, 2, 0, 0)
                    });
                }
                btn.Content = sp;
                string capCid = cid;
                long capUnread = unread;
                btn.Click += delegate
                {
                    collabSelectedSessionId = capCid;
                    collabSelectedChainFilter = capCid;
                    collabHighlightedMessageId = "";
                    lastCollabSessionsSig = null;
                    lastCollabChatSig = null;
                    lastCollabInterjectTargetSig = null;
                    RenderCollabSessions(lastInteropSnapshot);
                    RenderCollabChat(lastInteropSnapshot);
                    RefreshInterjectTargetOptions(lastInteropSnapshot);
                    if (capUnread > 0)
                        SendInteropAdminPost("/_hub/admin/interop/session/read", new Dictionary<string, object> { { "chain_id", capCid } }, "");
                };
                listPanel.Children.Add(btn);
            }
        }

        private void RefreshInterjectTargetOptions(Dictionary<string, object> interop)
        {
            var box = Find<ComboBox>("CollabInterjectTarget");
            if (box == null || box.IsDropDownOpen) return;
            var active = FindSelectedSession(interop);
            var activeParts = active != null ? JsonArray(active, "participants") : null;
            var items = new List<KeyValuePair<string, string>>();
            items.Add(new KeyValuePair<string, string>("*", I18n.T("collab.session_interject_all")));
            if (activeParts != null && activeParts.Length > 0)
            {
                foreach (var obj in activeParts)
                {
                    var d = obj as Dictionary<string, object>;
                    if (d == null) continue;
                    var fp = JsonString(d, "fingerprint");
                    var name = JsonString(d, "display_name");
                    items.Add(new KeyValuePair<string, string>(fp, name + " (" + ShortFp(fp) + ")"));
                }
            }
            else if (interop != null)
            {
                var nodes = JsonArray(interop, "nodes");
                if (nodes != null)
                {
                    foreach (var obj in nodes)
                    {
                        var d = obj as Dictionary<string, object>;
                        if (d == null) continue;
                        var fp = JsonString(d, "fingerprint");
                        var name = JsonString(d, "display_name");
                        items.Add(new KeyValuePair<string, string>(fp, name + " (" + ShortFp(fp) + ")"));
                    }
                }
            }
            var sb = new StringBuilder();
            sb.Append(I18n.CurrentLocale).Append('|').Append(collabSelectedSessionId).Append('|');
            foreach (var kv in items) sb.Append(kv.Key).Append('=').Append(kv.Value).Append(';');
            string sig = sb.ToString();
            if (string.Equals(sig, lastCollabInterjectTargetSig, StringComparison.Ordinal))
                return;
            lastCollabInterjectTargetSig = sig;

            var prevTag = "";
            var prevItem = box.SelectedItem as ComboBoxItem;
            if (prevItem != null && prevItem.Tag != null) prevTag = prevItem.Tag.ToString();
            box.Items.Clear();
            int selectedIdx = 0;
            for (int i = 0; i < items.Count; i++)
            {
                box.Items.Add(new ComboBoxItem { Content = items[i].Value, Tag = items[i].Key });
                if (items[i].Key == prevTag) selectedIdx = i;
            }
            box.SelectedIndex = selectedIdx;
        }

        private bool IsAnyCollabMatrixDropDownOpen()
        {
            if (MatrixDropDownOpenForTest) return true;
            for (int i = 0; i < collabMatrixCombos.Count; i++)
            {
                if (collabMatrixCombos[i] != null && collabMatrixCombos[i].IsDropDownOpen)
                    return true;
            }
            return false;
        }

        private void FlushDeferredCollabMatrix()
        {
            if (!collabMatrixDeferred || IsAnyCollabMatrixDropDownOpen())
                return;
            var pending = deferredMatrixInterop;
            deferredMatrixInterop = null;
            collabMatrixDeferred = false;
            RenderCollabMatrix(pending);
        }

        private string ComputeCollabMatrixSignature(Dictionary<string, object> interop)
        {
            var sb = new StringBuilder();
            sb.Append(I18n.CurrentLocale).Append('|');
            if (interop == null) return sb.Append("null").ToString();
            sb.Append(JsonLong(interop, "matrix_revision")).Append("|");
            sb.Append(JsonBool(interop, "delegate_tier_enabled") ? '1' : '0').Append('|');
            var nodes = JsonArray(interop, "nodes");
            if (nodes != null)
            {
                foreach (var obj in nodes)
                {
                    var d = obj as Dictionary<string, object>;
                    if (d == null) continue;
                    sb.Append(JsonString(d, "fingerprint")).Append(':').Append(JsonString(d, "display_name")).Append(':').Append(JsonString(d, "client_type")).Append(';');
                }
            }
            sb.Append('|');
            var matrixArr = JsonArray(interop, "matrix");
            if (matrixArr != null)
            {
                foreach (var obj in matrixArr)
                {
                    var d = obj as Dictionary<string, object>;
                    if (d == null) continue;
                    sb.Append(JsonString(d, "commander_fp")).Append('>').Append(JsonString(d, "target_fp")).Append('=').Append(JsonString(d, "level")).Append(';');
                }
            }
            return sb.ToString();
        }

        private string ComputeCollabChatSignature(Dictionary<string, object> interop)
        {
            var active = FindSelectedSession(interop);
            string activeId = active != null ? (JsonString(active, "chain_id") ?? "") : "";
            var sb = new StringBuilder();
            sb.Append(I18n.CurrentLocale).Append('|')
              .Append(activeId).Append('|')
              .Append(collabSelectedAgentFilter ?? "").Append('|')
              .Append(collabHighlightedMessageId ?? "").Append('|');
            if (interop == null) return sb.Append("null").ToString();
            sb.Append(JsonBool(JsonDict(interop, "limits"), "global_paused") ? '1' : '0').Append('|');
            if (active != null)
            {
                sb.Append(JsonString(active, "status")).Append(':')
                  .Append(JsonBool(active, "paused") ? '1' : '0').Append(':')
                  .Append(JsonBool(active, "archived") ? '1' : '0').Append(':')
                  .Append(JsonLong(active, "queued_count")).Append(':')
                  .Append(JsonLong(active, "context_rounds")).Append(':')
                  .Append(JsonLong(active, "effective_context_rounds")).Append(':')
                  .Append(JsonString(active, "title")).Append('|');
            }
            var msgs = JsonArray(interop, "messages");
            if (msgs != null)
            {
                foreach (var obj in msgs)
                {
                    var m = obj as Dictionary<string, object>;
                    if (m == null) continue;
                    if (!string.IsNullOrEmpty(activeId) && JsonString(m, "chain_id") != activeId)
                        continue;
                    sb.Append(JsonString(m, "id")).Append(':')
                      .Append(JsonString(m, "delivery_status")).Append(':')
                      .Append(JsonBool(m, "chain_broken") ? '1' : '0').Append(':')
                      .Append(JsonBool(m, "limited") ? '1' : '0').Append(':')
                      .Append((JsonString(m, "result_summary") ?? "").Length).Append(':')
                      .Append((JsonString(m, "status_note") ?? "").Length).Append(';');
                }
            }
            return sb.ToString();
        }

        private string ComputeCollabTimelineSignature(Dictionary<string, object> interop)
        {
            var sb = new StringBuilder();
            sb.Append(I18n.CurrentLocale).Append('|');
            if (interop == null) return sb.Append("null").ToString();
            var rows = JsonArray(interop, "timeline");
            if (rows != null)
            {
                foreach (var obj in rows)
                {
                    var ev = obj as Dictionary<string, object>;
                    if (ev == null) continue;
                    sb.Append(JsonDouble(ev, "ts").ToString("R", CultureInfo.InvariantCulture)).Append(':')
                      .Append(JsonString(ev, "event_type")).Append(':')
                      .Append(JsonString(ev, "summary")).Append(':')
                      .Append(JsonString(ev, "chain_id")).Append(':')
                      .Append(JsonString(ev, "approval_record")).Append(';');
                }
            }
            return sb.ToString();
        }

        private void RenderCollabMatrix(Dictionary<string, object> interop)
        {
            if (IsAnyCollabMatrixDropDownOpen())
            {
                deferredMatrixInterop = interop;
                collabMatrixDeferred = true;
                return;
            }
            string sig = ComputeCollabMatrixSignature(interop);
            if (string.Equals(sig, lastCollabMatrixSig, StringComparison.Ordinal))
                return;
            lastCollabMatrixSig = sig;
            collabMatrixCombos.Clear();

            RenderPresets(interop);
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
                header.Children.Add(new TextBlock { Text = JsonString(n, "display_name"), FontSize = 12, FontWeight = FontWeights.SemiBold, Foreground = NodeHeaderBrush(n, CollabInk), TextTrimming = TextTrimming.CharacterEllipsis });
                header.Children.Add(new TextBlock { Text = TypeAndTransportText(n) + " · " + ShortFp(JsonString(n, "fingerprint")), FontSize = 10, Foreground = Muted });
                Grid.SetRow(header, 0);
                Grid.SetColumn(header, c + 1);
                grid.Children.Add(header);
            }

            for (int r = 0; r < nodeList.Count; r++)
            {
                var rowNode = nodeList[r];
                var rowFp = JsonString(rowNode, "fingerprint");
                var rowHeader = new StackPanel { Margin = new Thickness(4, 6, 8, 6), VerticalAlignment = VerticalAlignment.Center };
                rowHeader.Children.Add(new TextBlock { Text = JsonString(rowNode, "display_name"), FontSize = 12, FontWeight = FontWeights.SemiBold, Foreground = NodeHeaderBrush(rowNode, CollabInk), TextTrimming = TextTrimming.CharacterEllipsis });
                rowHeader.Children.Add(new TextBlock { Text = TypeAndTransportText(rowNode) + " · " + ShortFp(rowFp), FontSize = 10, Foreground = Muted });
                if (JsonBool(rowNode, "is_stale")) rowHeader.Children.Add(CreateStalePruneButton(interop, rowNode, rowFp));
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
                    combo.DropDownClosed += delegate { FlushDeferredCollabMatrix(); };
                    combo.SelectionChanged += delegate
                    {
                        var sel = combo.SelectedItem as ComboBoxItem;
                        var nextLvl = sel != null && sel.Tag != null ? sel.Tag.ToString() : "off";
                        if (nextLvl == prevLvl) return;
                        HandleCollabMatrixChange(cmdFp, tgtFp, cmdName, tgtName, prevLvl, nextLvl);
                    };
                    collabMatrixCombos.Add(combo);

                    Grid.SetRow(combo, r + 1);
                    Grid.SetColumn(combo, c + 1);
                    grid.Children.Add(combo);
                }
            }
        }

        private void RenderCollabChat(Dictionary<string, object> interop)
        {
            string sig = ComputeCollabChatSignature(interop);
            if (string.Equals(sig, lastCollabChatSig, StringComparison.Ordinal))
                return;
            lastCollabChatSig = sig;

            var container = Find<StackPanel>("CollabChatMessages");
            var empty = Find<Border>("CollabChatEmpty");
            var pauseLabel = Find<TextBlock>("CollabChatPauseLabel");
            var archiveLabel = Find<TextBlock>("CollabSessionArchiveLabel");
            var titleTb = Find<TextBlock>("CollabActiveSessionTitle");
            var statusBorder = Find<Border>("CollabActiveSessionStatus");
            var statusTb = Find<TextBlock>("CollabActiveSessionStatusText");
            var partsTb = Find<TextBlock>("CollabActiveSessionParticipants");
            var sessRoundsBox = Find<TextBox>("CollabSessionRoundsBox");
            var active = FindSelectedSession(interop);
            string activeId = active != null ? (JsonString(active, "chain_id") ?? "") : "";

            container.Children.Clear();
            if (active != null)
            {
                titleTb.Text = SessionDisplayTitle(active);
                bool sessPaused = JsonBool(active, "paused");
                bool sessArchived = JsonBool(active, "archived");
                string sessStatus = JsonString(active, "status") ?? "active";
                pauseLabel.Text = I18n.T(sessPaused ? "collab.session_resume" : "collab.session_pause");
                archiveLabel.Text = I18n.T(sessArchived ? "collab.session_unarchive" : "collab.session_archive");
                SemanticTone stTone = sessArchived ? SemanticTone.Neutral : sessPaused ? SemanticTone.Warn : sessStatus == "ended" ? SemanticTone.Neutral : SemanticTone.Ok;
                statusBorder.Background = SemanticBg(stTone);
                statusBorder.BorderBrush = SemanticBorder(stTone);
                statusTb.Foreground = SemanticFg(stTone);
                statusTb.Text = sessArchived ? I18n.T("collab.session_st_archived") : sessPaused ? I18n.T("collab.session_st_paused") : sessStatus == "ended" ? I18n.T("collab.session_st_ended") : I18n.T("collab.session_st_active");
                var pNames = new List<string>();
                var pArr = JsonArray(active, "participants");
                if (pArr != null)
                    foreach (var pObj in pArr)
                    {
                        var pd = pObj as Dictionary<string, object>;
                        if (pd != null) pNames.Add(JsonString(pd, "display_name") ?? ShortFp(JsonString(pd, "fingerprint")));
                    }
                partsTb.Text = pNames.Count > 0 ? I18n.F("collab.session_participants_fmt", string.Join(", ", pNames.ToArray())) : "";
                if (!sessRoundsBox.IsKeyboardFocused)
                {
                    object rawCtx;
                    if (active.TryGetValue("context_rounds", out rawCtx) && rawCtx != null)
                        sessRoundsBox.Text = Convert.ToInt64(rawCtx, CultureInfo.InvariantCulture).ToString(CultureInfo.InvariantCulture);
                    else
                        sessRoundsBox.Text = "";
                }
                UpdateSessionRoundsHintUi();
            }
            else
            {
                titleTb.Text = "—";
                statusTb.Text = "";
                partsTb.Text = "";
                pauseLabel.Text = I18n.T("collab.session_pause");
                archiveLabel.Text = I18n.T("collab.session_archive");
            }

            var msgs = interop != null ? JsonArray(interop, "messages") : null;
            if (msgs == null || msgs.Length == 0 || string.IsNullOrEmpty(activeId))
            {
                empty.Visibility = Visibility.Visible;
                return;
            }

            int shown = 0;
            FrameworkElement highlightedEl = null;
            foreach (var obj in msgs)
            {
                var m = obj as Dictionary<string, object>;
                if (m == null) continue;
                if (JsonString(m, "chain_id") != activeId)
                    continue;
                if (!string.IsNullOrEmpty(collabSelectedAgentFilter))
                {
                    var fromFp = JsonString(m, "from_fp") ?? "";
                    var toFp = JsonString(m, "to_fp") ?? "";
                    if (fromFp != collabSelectedAgentFilter && toFp != collabSelectedAgentFilter && toFp != "*")
                        continue;
                }
                var bubble = BuildChatBubble(m);
                if (!string.IsNullOrEmpty(collabHighlightedMessageId) && JsonString(m, "id") == collabHighlightedMessageId)
                {
                    var bd = bubble as Border;
                    if (bd != null)
                    {
                        bd.BorderBrush = DesktopTheme.Brush("Accent");
                        bd.BorderThickness = new Thickness(2);
                    }
                    highlightedEl = bubble as FrameworkElement;
                }
                container.Children.Add(bubble);
                shown++;
            }
            empty.Visibility = shown == 0 ? Visibility.Visible : Visibility.Collapsed;
            if (highlightedEl != null)
            {
                try { highlightedEl.BringIntoView(); } catch { }
            }
            else if (shown != lastChatMessageCount)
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

            Brush bg = DesktopTheme.Brush(isUser ? "Inset" : "Paper");
            Brush border = DesktopTheme.Brush(isBlocked ? "LineStrong" : "Line");

            var card = new Border
            {
                Background = bg,
                BorderBrush = border,
                BorderThickness = new Thickness(1),
                CornerRadius = DesktopTheme.Radius("InsetRadius"),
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
                    Background = DesktopTheme.Brush("Accent"),
                    CornerRadius = new CornerRadius(4),
                    Padding = new Thickness(6, 1, 6, 1),
                    Margin = new Thickness(0, 0, 6, 0),
                    Child = new TextBlock { Text = I18n.T("collab.badge_user_source"), FontSize = 10, FontWeight = FontWeights.SemiBold, Foreground = DesktopTheme.Brush("AccentInk") }
                });
            }
            else
            {
                routePanel.Children.Add(new Border
                {
                    Background = DesktopTheme.Brush("Inset"),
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
            string sig = ComputeCollabTimelineSignature(interop);
            if (string.Equals(sig, lastCollabTimelineSig, StringComparison.Ordinal))
                return;
            lastCollabTimelineSig = sig;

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
                    Background = DesktopTheme.Brush(warn ? "Hover" : "Inset"),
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

        private void RenderPresets(Dictionary<string,object> snapshot)
        {
            var panel = Find<WrapPanel>("MatrixPresets");
            panel.Children.Clear();
            if(snapshot == null) return;
            var nodes = new List<string>();
            var names = new Dictionary<string,string>();
            var visibleFps = new List<string>();
            var first = new ComboBox { MaxWidth=210, Margin=new Thickness(3) };
            var second = new ComboBox { MaxWidth=210, Margin=new Thickness(3) };
            PopulatePresetNodes(snapshot, nodes, names, visibleFps, first, second);
            var levels = new Dictionary<string,string>();
            foreach(var obj in JsonArray(snapshot,"matrix") ?? new object[0])
            {
                var row=obj as Dictionary<string,object>;
                levels[JsonString(row,"commander_fp")+"|"+JsonString(row,"target_fp")]=JsonString(row,"level");
            }
            var enabled = JsonBool(snapshot,"delegate_tier_enabled");
            var revision = JsonLong(snapshot,"matrix_revision");
            foreach(string op in new[]{enabled?"lock":"unlock","message","delegate","out","star","pair"})
            {
                bool toggle = op=="lock" || op=="unlock";
                if(op=="out"){
                    first.ToolTip=I18n.T("v46.main"); second.ToolTip=I18n.T("v46.peer");
                    System.Windows.Automation.AutomationProperties.SetName(first, (string)first.ToolTip);
                    System.Windows.Automation.AutomationProperties.SetName(second, (string)second.ToolTip);
                    panel.Children.Add(first);panel.Children.Add(second);
                }
                var button = new Button {Content=I18n.T("v46."+op),Margin=new Thickness(3),
                    Padding=new Thickness(9,4,9,4), IsEnabled=toggle || (nodes.Count>=2 && (op!="delegate" || enabled))};
                panel.Children.Add(button);
                string action=op;
                button.Click += delegate {
                    var a=SelectedComboTag(first);
                    var b=SelectedComboTag(second);
                    if(((action=="star"||action=="out"||action=="pair")&&a=="") ||
                       (action=="pair"&&(a==b||b==""))){ShowCollabFeedback(I18n.T("v46.select"),SemanticTone.Warn);return;}
                    bool onlyFiltered;
                    var scopeFps = GetEffectivePresetScope(nodes, out onlyFiltered);
                    if(!ValidatePresetScopeForAction(action, scopeFps, a, b, onlyFiltered))return;
                    var changes=new List<string>();
                    if(action!="lock" && action!="unlock")
                    foreach(var x in scopeFps) foreach(var y in scopeFps){
                        if(x==y || action=="out"&&x!=a || action=="star"&&x!=a&&y!=a ||
                           action=="pair"&&!((x==a&&y==b)||(x==b&&y==a)))continue;
                        string old;
                        levels.TryGetValue(x+"|"+y,out old);
                        if(old=="delegate" || old=="message" && action!="delegate")continue;
                        changes.Add(names[x]+" → "+names[y]);
                    }
                    string details=I18n.T("v46."+action)+"\n"+I18n.T("v46.risk");
                    if(action!="unlock"&&action!="lock")
                        details+="\n"+changes.Count+" →\n"+String.Join("\n",changes.GetRange(0,Math.Min(10,changes.Count)).ToArray())+(changes.Count>10?"\n…":"");
                    details+=BuildPresetScopeSummary(action,nodes.Count,scopeFps.Count,onlyFiltered,changes.Count);
                    if(action!="lock" && MessageBox.Show(window,details,I18n.T("collab.risk_confirm_title"),
                        MessageBoxButton.OKCancel,MessageBoxImage.Warning,MessageBoxResult.Cancel)!=MessageBoxResult.OK)return;
                    var sorted=nodes.ToArray(); Array.Sort(sorted,StringComparer.Ordinal);
                    var presetBody=new Dictionary<string,object>{
                        {"revision",revision},{"preset",action},{"nodes",sorted},{"main",a},{"peer",b},{"risk_acknowledged",true}
                    };
                    if(onlyFiltered) presetBody["selected_nodes"]=SortedStringArray(scopeFps);
                    SendInteropAdminPost("/_hub/admin/interop/matrix/preset",presetBody,I18n.T("collab.saved_ok"));
                };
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
            if (nextLvl != "off" && (prevLvl == "off" || nextLvl == "delegate"))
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
                { "revision", JsonLong(lastInteropSnapshot, "matrix_revision") },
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
            int depth, chainCap, hourlyCap, ctxRounds;
            if (!int.TryParse(Find<TextBox>("CollabLimitDepthBox").Text, out depth) ||
                !int.TryParse(Find<TextBox>("CollabLimitChainBox").Text, out chainCap) ||
                !int.TryParse(Find<TextBox>("CollabLimitHourlyBox").Text, out hourlyCap) ||
                !int.TryParse(Find<TextBox>("CollabContextRoundsBox").Text, out ctxRounds))
            {
                ShowCollabFeedback(I18n.T("collab.invalid_limits"), SemanticTone.Error);
                return;
            }
            ctxRounds = Math.Max(0, Math.Min(50, ctxRounds));
            var body = new Dictionary<string, object>
            {
                { "max_delegation_depth", depth },
                { "max_chain_messages", chainCap },
                { "max_delegations_per_hour", hourlyCap },
                { "default_context_rounds", ctxRounds },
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

        private void HandleCollabToggleGlobalPause()
        {
            bool globalPaused = lastInteropSnapshot != null && JsonBool(JsonDict(lastInteropSnapshot, "limits"), "global_paused");
            var path = globalPaused ? "/_hub/admin/interop/chain/resume" : "/_hub/admin/interop/chain/pause";
            SendInteropAdminPost(path, new Dictionary<string, object>(), I18n.T(globalPaused ? "collab.chain_resumed_ok" : "collab.chain_paused_ok"));
        }

        private void HandleCollabToggleSessionPause()
        {
            var active = FindSelectedSession(lastInteropSnapshot);
            if (active == null) return;
            string cid = JsonString(active, "chain_id") ?? "";
            bool currentlyPaused = JsonBool(active, "paused");
            var path = currentlyPaused ? "/_hub/admin/interop/chain/resume" : "/_hub/admin/interop/chain/pause";
            SendInteropAdminPost(path, new Dictionary<string, object> { { "chain_id", cid } },
                I18n.T(currentlyPaused ? "collab.chain_resumed_ok" : "collab.chain_paused_ok"));
        }

        private void HandleCollabCancelSessionQueued()
        {
            var active = FindSelectedSession(lastInteropSnapshot);
            if (active == null) return;
            string cid = JsonString(active, "chain_id") ?? "";
            SendInteropAdminPost("/_hub/admin/interop/session/cancel-queued",
                new Dictionary<string, object> { { "chain_id", cid } },
                I18n.T("collab.canceled_ok"));
        }

        private void HandleCollabToggleSessionArchive()
        {
            var active = FindSelectedSession(lastInteropSnapshot);
            if (active == null) return;
            string cid = JsonString(active, "chain_id") ?? "";
            bool nextArch = !JsonBool(active, "archived");
            SendInteropAdminPost("/_hub/admin/interop/session/archive",
                new Dictionary<string, object> { { "chain_id", cid }, { "archived", nextArch } },
                I18n.T(nextArch ? "collab.session_archived_ok" : "collab.session_unarchived_ok"));
        }

        private void HandleCollabApplySessionRounds()
        {
            var active = FindSelectedSession(lastInteropSnapshot);
            if (active == null) return;
            string cid = JsonString(active, "chain_id") ?? "";
            string raw = (Find<TextBox>("CollabSessionRoundsBox").Text ?? "").Trim();
            var body = new Dictionary<string, object> { { "chain_id", cid } };
            if (string.IsNullOrEmpty(raw))
                body["clear_context_rounds"] = true;
            else
            {
                int val;
                if (!int.TryParse(raw, out val) || val < 0 || val > 50)
                {
                    ShowCollabFeedback(I18n.T("collab.ctx_invalid"), SemanticTone.Error);
                    return;
                }
                body["context_rounds"] = val;
            }
            SendInteropAdminPost("/_hub/admin/interop/session/settings", body, I18n.T("collab.saved_ok"));
        }

        private void ShowCreateSessionDialog()
        {
            var area = MonitorPlacement.HostWorkArea(window);
            var dlg = new Window
            {
                Owner = window,
                Title = I18n.T("collab.session_new_title"),
                Width = Math.Min(460, Math.Max(320, area.Width - 40)),
                MaxHeight = Math.Max(260, area.Height - 40),
                SizeToContent = SizeToContent.Height,
                WindowStartupLocation = WindowStartupLocation.CenterOwner,
                ResizeMode = ResizeMode.NoResize
            };
            DesignSystem.Apply(dlg);
            var root = new StackPanel { Margin = new Thickness(18) };
            root.Children.Add(new TextBlock { Text = I18n.T("collab.session_new_hint"), FontSize = 12, Foreground = Muted, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 10) });
            root.Children.Add(new TextBlock { Text = I18n.T("collab.session_name_label"), FontSize = 12, Foreground = CollabInk, Margin = new Thickness(0, 0, 0, 4) });
            var titleBox = new TextBox { MinHeight = 30, MaxLength = 80, Margin = new Thickness(0, 0, 0, 10) };
            root.Children.Add(titleBox);
            root.Children.Add(new TextBlock { Text = I18n.T("collab.session_pick_agents"), FontSize = 12, Foreground = CollabInk, Margin = new Thickness(0, 0, 0, 4) });
            var partChecks = new List<KeyValuePair<string, CheckBox>>();
            var partPanel = new StackPanel { Margin = new Thickness(0, 0, 0, 10) };
            var nodes = lastInteropSnapshot != null ? JsonArray(lastInteropSnapshot, "nodes") : null;
            if (nodes != null)
            {
                foreach (var obj in nodes)
                {
                    var n = obj as Dictionary<string, object>;
                    if (n == null) continue;
                    string fp = JsonString(n, "fingerprint") ?? "";
                    string name = JsonString(n, "display_name") ?? ShortFp(fp);
                    var cb = new CheckBox { Content = name + " (" + ShortFp(fp) + ")", Margin = new Thickness(0, 2, 0, 2), Foreground = CollabInk };
                    partChecks.Add(new KeyValuePair<string, CheckBox>(fp, cb));
                    partPanel.Children.Add(cb);
                }
            }
            root.Children.Add(partPanel);
            root.Children.Add(new TextBlock { Text = I18n.T("collab.ctx_session_label"), FontSize = 12, Foreground = CollabInk, Margin = new Thickness(0, 0, 0, 4) });
            var roundsRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 4) };
            var roundsBox = new TextBox { Width = 72, MinHeight = 28 };
            var estTb = new TextBlock { FontSize = 11, Foreground = Muted, Margin = new Thickness(8, 0, 0, 0), VerticalAlignment = VerticalAlignment.Center };
            Action updateEst = delegate
            {
                string raw = (roundsBox.Text ?? "").Trim();
                int r;
                if (string.IsNullOrEmpty(raw)) { estTb.Text = I18n.T("collab.ctx_inherit_short"); estTb.Foreground = Muted; }
                else if (int.TryParse(raw, out r) && r >= 0 && r <= 50)
                {
                    estTb.Text = FormatContextRoundsEstimate(r) + (r >= 50 ? (" · " + I18n.T("collab.ctx_max_warn")) : "");
                    estTb.Foreground = r >= 50 ? AmberInk : Muted;
                }
                else { estTb.Text = I18n.T("collab.ctx_invalid"); estTb.Foreground = ErrorInk; }
            };
            roundsBox.TextChanged += delegate { updateEst(); };
            updateEst();
            roundsRow.Children.Add(roundsBox);
            roundsRow.Children.Add(estTb);
            root.Children.Add(roundsRow);

            var btns = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 14, 0, 0) };
            var cancelBtn = new Button { Content = I18n.T("collab.session_cancel"), Style = window.TryFindResource("SecondaryButton") as Style, MinHeight = 30, Padding = new Thickness(14, 4, 14, 4), Margin = new Thickness(0, 0, 8, 0) };
            var okBtn = new Button { Content = I18n.T("collab.session_create"), Style = window.TryFindResource("PrimaryButton") as Style, MinHeight = 30, Padding = new Thickness(14, 4, 14, 4) };
            cancelBtn.Click += delegate { dlg.Close(); };
            okBtn.Click += delegate
            {
                var selected = new List<string>();
                foreach (var kv in partChecks)
                    if (kv.Value.IsChecked == true) selected.Add(kv.Key);
                var body = new Dictionary<string, object>
                {
                    { "title", (titleBox.Text ?? "").Trim() },
                    { "participants", selected.ToArray() }
                };
                string rawR = (roundsBox.Text ?? "").Trim();
                if (!string.IsNullOrEmpty(rawR))
                {
                    int rv;
                    if (!int.TryParse(rawR, out rv) || rv < 0 || rv > 50)
                    {
                        ShowCollabFeedback(I18n.T("collab.ctx_invalid"), SemanticTone.Error);
                        return;
                    }
                    body["context_rounds"] = rv;
                }
                dlg.Close();
                Task.Run(delegate
                {
                    Dictionary<string, object> resp = null;
                    bool ok = TryPostHubAdminJson("/_hub/admin/interop/session/create", body, out resp);
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (ok && resp != null)
                        {
                            string newCid = JsonString(resp, "chain_id") ?? "";
                            if (!string.IsNullOrEmpty(newCid))
                            {
                                collabSelectedSessionId = newCid;
                                collabSelectedChainFilter = newCid;
                                collabHighlightedMessageId = "";
                                lastCollabSessionsSig = null;
                                lastCollabChatSig = null;
                            }
                            var interop = JsonDict(resp, "interop");
                            if (interop != null) ApplyInteropSnapshot(interop);
                            ShowCollabFeedback(I18n.T("collab.session_created_ok"), SemanticTone.Ok);
                        }
                        else
                        {
                            ShowCollabFeedback(I18n.T("collab.action_failed"), SemanticTone.Error);
                        }
                    }));
                });
            };
            btns.Children.Add(cancelBtn);
            btns.Children.Add(okBtn);
            root.Children.Add(btns);
            dlg.Content = root;
            dlg.ShowDialog();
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
            var active = FindSelectedSession(lastInteropSnapshot);
            var body = new Dictionary<string, object>
            {
                { "text", text },
                { "to_fp", toFp }
            };
            if (active != null)
                body["chain_id"] = JsonString(active, "chain_id") ?? "";
            else if (!string.IsNullOrEmpty(collabSelectedChainFilter))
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
                using (var errResp = ex.Response as HttpWebResponse)
                {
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
