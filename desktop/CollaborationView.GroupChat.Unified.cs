using System;
using System.Collections.Generic;
using System.Globalization;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private bool unifiedGroupChatEnhanced;
        private bool unifiedRoomListCollapsed;
        private Button roomListCollapseBtn;
        private Button roomListPanelCollapseBtn;
        private Button roomListFloatingExpandBtn;
        private Button roomTasksBtn;
        private Button roomSummariesBtn;
        private Button roomPauseToggleBtn;
        private Button roomRevokeBtn;
        private CheckBox roomDrawerRemoteToggle;
        private CheckBox roomDrawerSharedFilesToggle;
        private bool roomDrawerSyncingToggles;

        private void EnhanceGroupChatForUnifiedShell()
        {
            if (unifiedGroupChatEnhanced || roomChatRoot == null) return;
            unifiedGroupChatEnhanced = true;

            // 1. Keep legacy observer chat permanently hidden under unified shell.
            var legacyChat = Find<UIElement>("CollabChatPanel");
            if (legacyChat != null) legacyChat.Visibility = Visibility.Collapsed;
            if (roomLegacyBar != null) roomLegacyBar.Visibility = Visibility.Collapsed;

            // 1b. Add always-visible collapse header on the left room list panel (works in empty state too).
            if (roomSearchBox != null)
            {
                var searchHost = roomSearchBox.Parent as Grid;
                var leftTop = searchHost != null ? searchHost.Parent as StackPanel : null;
                if (leftTop != null)
                {
                    var panelHdr = new DockPanel { Margin = new Thickness(0, 0, 0, 8) };
                    roomListPanelCollapseBtn = new Button
                    {
                        Content = "« " + UiStr("gc.collapse_room_list_short", "收起"),
                        FontSize = 11.5,
                        MinHeight = 24,
                        Padding = new Thickness(8, 1, 8, 1),
                        VerticalAlignment = VerticalAlignment.Center,
                        ToolTip = UiStr("gc.toggle_room_list", "收起/展开房间列表")
                    };
                    SetDynamicStyle(roomListPanelCollapseBtn, "DsGhostButton");
                    AutomationProperties.SetName(roomListPanelCollapseBtn, UiStr("gc.toggle_room_list", "收起/展开房间列表"));
                    roomListPanelCollapseBtn.Click += delegate { ToggleGroupChatRoomListCollapsed(); };
                    RegisterUnifiedName("UnifiedRoomListPanelCollapseButton", roomListPanelCollapseBtn);
                    DockPanel.SetDock(roomListPanelCollapseBtn, Dock.Right);
                    panelHdr.Children.Add(roomListPanelCollapseBtn);

                    var panelTitle = new TextBlock
                    {
                        Text = UiStr("gc.tab_title", "群聊"),
                        FontSize = 13.5,
                        FontWeight = FontWeights.SemiBold,
                        VerticalAlignment = VerticalAlignment.Center
                    };
                    panelTitle.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
                    panelHdr.Children.Add(panelTitle);

                    leftTop.Children.Insert(0, panelHdr);
                }
            }

            // 1c. Floating expand button shown on empty state when the room list is collapsed.
            if (roomRightHost != null)
            {
                roomListFloatingExpandBtn = new Button
                {
                    Content = "» " + UiStr("gc.expand_room_list_short", "展开列表"),
                    FontSize = 11.5,
                    MinHeight = 28,
                    Padding = new Thickness(10, 3, 10, 3),
                    HorizontalAlignment = HorizontalAlignment.Left,
                    VerticalAlignment = VerticalAlignment.Top,
                    Margin = new Thickness(12, 12, 0, 0),
                    Visibility = Visibility.Collapsed,
                    ToolTip = UiStr("gc.expand_room_list", "展开房间列表")
                };
                SetDynamicStyle(roomListFloatingExpandBtn, "DsButtonBase");
                AutomationProperties.SetName(roomListFloatingExpandBtn, UiStr("gc.expand_room_list", "展开房间列表"));
                roomListFloatingExpandBtn.Click += delegate { ToggleGroupChatRoomListCollapsed(); };
                Panel.SetZIndex(roomListFloatingExpandBtn, 60);
                RegisterUnifiedName("UnifiedRoomListFloatingExpandButton", roomListFloatingExpandBtn);
                roomRightHost.Children.Add(roomListFloatingExpandBtn);
            }

            // 2. Add collapsible room list toggle button at start of chat header title row.
            if (roomHeaderTitleText != null)
            {
                var titleRow = roomHeaderTitleText.Parent as StackPanel;
                if (titleRow != null)
                {
                    roomListCollapseBtn = new Button
                    {
                        Content = "«",
                        FontSize = 12,
                        MinWidth = 26,
                        MinHeight = 26,
                        Padding = new Thickness(5, 1, 5, 1),
                        Margin = new Thickness(0, 0, 8, 0),
                        VerticalAlignment = VerticalAlignment.Center,
                        ToolTip = UiStr("gc.toggle_room_list", "收起/展开房间列表")
                    };
                    SetDynamicStyle(roomListCollapseBtn, "DsGhostButton");
                    AutomationProperties.SetName(roomListCollapseBtn, UiStr("gc.toggle_room_list", "收起/展开房间列表"));
                    roomListCollapseBtn.Click += delegate { ToggleGroupChatRoomListCollapsed(); };
                    RegisterUnifiedName("UnifiedRoomListCollapseButton", roomListCollapseBtn);
                    titleRow.Children.Insert(0, roomListCollapseBtn);
                }
            }

            // 3. Add Task Status, Summary Viewer, Pause/Resume, and Revoke buttons in header toolbar.
            if (roomMembersToggleButton != null)
            {
                var toolbar = roomMembersToggleButton.Parent as StackPanel;
                if (toolbar != null)
                {
                    roomTasksBtn = MakeCompactGcToolbarButton(UiStr("gc.tasks_btn", "任务"), "UnifiedRoomTasksButton");
                    roomTasksBtn.Click += delegate { OpenGroupChatTasksDialog(); };

                    roomSummariesBtn = MakeCompactGcToolbarButton(UiStr("gc.summaries_btn", "摘要"), "UnifiedRoomSummariesButton");
                    roomSummariesBtn.Click += delegate { OpenGroupChatSummariesDialog(); };

                    roomPauseToggleBtn = MakeCompactGcToolbarButton(UiStr("gc.pause_btn", "暂停"), "UnifiedRoomPauseButton");
                    roomPauseToggleBtn.Click += delegate { ToggleCurrentRoomPaused(); };

                    roomRevokeBtn = MakeCompactGcToolbarButton(UiStr("gc.revoke_btn", "撤回"), "UnifiedRoomRevokeButton");
                    roomRevokeBtn.Click += delegate { OpenGroupChatRevokeMessageDialog(); };

                    int insertIdx = toolbar.Children.IndexOf(roomMembersToggleButton);
                    if (insertIdx < 0) insertIdx = 0;
                    toolbar.Children.Insert(insertIdx, roomTasksBtn);
                    toolbar.Children.Insert(insertIdx + 1, roomSummariesBtn);
                    toolbar.Children.Insert(insertIdx + 2, roomPauseToggleBtn);
                    toolbar.Children.Insert(insertIdx + 3, roomRevokeBtn);
                }
            }

            // 4. Add bottom inline toggles (允许远程成员 / 共享文件) inside collapsible right member drawer.
            if (roomDrawerRemoteStack != null)
            {
                var drawerParent = roomDrawerRemoteStack.Parent as StackPanel;
                if (drawerParent != null)
                {
                    var toggleCard = new Border
                    {
                        CornerRadius = new CornerRadius(10),
                        BorderThickness = new Thickness(1),
                        Padding = new Thickness(10, 8, 10, 8),
                        Margin = new Thickness(0, 12, 0, 4)
                    };
                    toggleCard.SetResourceReference(Border.BackgroundProperty, "Inset");
                    toggleCard.SetResourceReference(Border.BorderBrushProperty, "Line");

                    var tStack = new StackPanel();
                    roomDrawerRemoteToggle = new CheckBox
                    {
                        Content = UiStr("gc.allow_remote_members", "允许远程成员"),
                        Margin = new Thickness(0, 0, 0, 6)
                    };
                    SetDynamicStyle(roomDrawerRemoteToggle, "DsToggleSwitch");
                    roomDrawerRemoteToggle.Click += delegate
                    {
                        if (roomDrawerSyncingToggles) return;
                        PostRoomQuickSetting("allow_remote_members", roomDrawerRemoteToggle.IsChecked == true);
                    };
                    RegisterUnifiedName("UnifiedRoomDrawerRemoteToggle", roomDrawerRemoteToggle);

                    roomDrawerSharedFilesToggle = new CheckBox
                    {
                        Content = UiStr("gc.shared_files", "共享文件")
                    };
                    SetDynamicStyle(roomDrawerSharedFilesToggle, "DsToggleSwitch");
                    roomDrawerSharedFilesToggle.Click += delegate
                    {
                        if (roomDrawerSyncingToggles) return;
                        PostRoomQuickSetting("shared_files_enabled", roomDrawerSharedFilesToggle.IsChecked == true);
                    };
                    RegisterUnifiedName("UnifiedRoomDrawerSharedFilesToggle", roomDrawerSharedFilesToggle);

                    tStack.Children.Add(roomDrawerRemoteToggle);
                    tStack.Children.Add(roomDrawerSharedFilesToggle);
                    toggleCard.Child = tStack;
                    drawerParent.Children.Add(toggleCard);
                }
            }

            ApplyUnifiedGroupChatTheme();
            SyncUnifiedGroupChatHeaderState();
        }

        private Button MakeCompactGcToolbarButton(string label, string name)
        {
            var btn = new Button
            {
                Content = label,
                FontSize = 11.5,
                MinHeight = 28,
                Padding = new Thickness(9, 3, 9, 3),
                Margin = new Thickness(0, 0, 6, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            SetDynamicStyle(btn, "DsButtonBase");
            AutomationProperties.SetName(btn, label);
            RegisterUnifiedName(name, btn);
            return btn;
        }

        private void ToggleGroupChatRoomListCollapsed()
        {
            SetGroupChatRoomListCollapsed(!unifiedRoomListCollapsed);
        }

        private void SetGroupChatRoomListCollapsed(bool collapsed)
        {
            unifiedRoomListCollapsed = collapsed;
            if (roomListCollapseBtn != null)
            {
                roomListCollapseBtn.Content = collapsed ? "»" : "«";
                roomListCollapseBtn.ToolTip = collapsed
                    ? UiStr("gc.expand_room_list", "展开房间列表")
                    : UiStr("gc.collapse_room_list", "收起房间列表");
            }
            if (unifiedRoute == "GroupChat")
            {
                SetGroupChatLeftListCollapsedForQuota(collapsed);
            }
            SyncUnifiedGroupChatHeaderState();
        }

        private void ApplyUnifiedGroupChatTheme()
        {
            if (roomChatRoot == null) return;
            roomChatRoot.SetResourceReference(Panel.BackgroundProperty, "CardBg");
            if (roomChatContentGrid != null)
                roomChatContentGrid.SetResourceReference(Panel.BackgroundProperty, "Canvas");
        }

        private Dictionary<string, object> FindCurrentRoomDict()
        {
            if (string.IsNullOrEmpty(currentRoomId) || roomAllRooms == null) return null;
            for (int i = 0; i < roomAllRooms.Count; i++)
            {
                var r = roomAllRooms[i];
                if (r != null && string.Equals(GroupChatJsonStr(r, "room_id", ""), currentRoomId, StringComparison.Ordinal))
                    return r;
            }
            return null;
        }

        private void SyncUnifiedGroupChatHeaderState()
        {
            if (!unifiedGroupChatEnhanced) return;
            var room = FindCurrentRoomDict();
            bool hasRoom = room != null && !string.IsNullOrEmpty(currentRoomId);
            bool paused = room != null && GroupChatJsonBool(room, "paused", false);
            bool allowRemote = room != null && GroupChatJsonBool(room, "allow_remote_members", false);
            bool sharedFiles = room != null && GroupChatJsonBool(room, "shared_files_enabled", true);

            if (roomPauseToggleBtn != null)
            {
                roomPauseToggleBtn.IsEnabled = hasRoom;
                roomPauseToggleBtn.Content = paused ? UiStr("gc.resume_btn", "恢复") : UiStr("gc.pause_btn", "暂停");
            }
            if (roomTasksBtn != null) roomTasksBtn.IsEnabled = hasRoom;
            if (roomSummariesBtn != null) roomSummariesBtn.IsEnabled = hasRoom;
            if (roomRevokeBtn != null) roomRevokeBtn.IsEnabled = hasRoom;
            if (roomListFloatingExpandBtn != null)
            {
                bool showFloat = unifiedRoomListCollapsed && unifiedRoute == "GroupChat" && !quotaOverviewVisible && string.IsNullOrEmpty(currentRoomId);
                roomListFloatingExpandBtn.Visibility = showFloat ? Visibility.Visible : Visibility.Collapsed;
            }

            if (roomDrawerRemoteToggle != null || roomDrawerSharedFilesToggle != null)
            {
                roomDrawerSyncingToggles = true;
                try
                {
                    if (roomDrawerRemoteToggle != null)
                    {
                        roomDrawerRemoteToggle.IsChecked = allowRemote;
                        roomDrawerRemoteToggle.IsEnabled = hasRoom;
                    }
                    if (roomDrawerSharedFilesToggle != null)
                    {
                        roomDrawerSharedFilesToggle.IsChecked = sharedFiles;
                        roomDrawerSharedFilesToggle.IsEnabled = hasRoom;
                    }
                }
                finally { roomDrawerSyncingToggles = false; }
            }
        }

        private void ToggleCurrentRoomPaused()
        {
            var room = FindCurrentRoomDict();
            if (room == null || string.IsNullOrEmpty(currentRoomId)) return;
            bool nextPaused = !GroupChatJsonBool(room, "paused", false);
            PostRoomQuickSetting("paused", nextPaused);
        }

        private void PostRoomQuickSetting(string fieldName, bool value)
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            string rid = currentRoomId;
            Task.Run(delegate
            {
                Dictionary<string, object> resp;
                bool ok = false;
                try
                {
                    ok = PostGroupChatRoute("room/settings", new Dictionary<string, object> {
                        { "room_id", rid }, { fieldName, value }
                    }, out resp);
                }
                catch { }
                try
                {
                    window.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                    {
                        if (closing) return;
                        if (ok) RefreshGroupChatRoomList(true);
                        SyncUnifiedGroupChatHeaderState();
                    }));
                }
                catch { }
            });
        }

        private void OpenGroupChatRevokeMessageDialog()
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            var msgs = new List<Dictionary<string, object>>();
            if (roomMessagesBySeq != null)
            {
                foreach (var kv in roomMessagesBySeq)
                {
                    var m = kv.Value;
                    if (m == null) continue;
                    string mtype = GroupChatJsonStr(m, "msg_type", "chat");
                    if (mtype == "system") continue;
                    if (m.ContainsKey("revoked_at") && m["revoked_at"] != null) continue;
                    msgs.Add(m);
                }
            }
            msgs.Sort(delegate(Dictionary<string, object> a, Dictionary<string, object> b)
            {
                return JsonLong(b, "seq").CompareTo(JsonLong(a, "seq"));
            });

            var dlg = new Window
            {
                Owner = window,
                Title = UiStr("gc.revoke_title", "撤回群聊消息"),
                Width = 520,
                Height = 380,
                WindowStartupLocation = WindowStartupLocation.CenterOwner
            };
            var root = new DockPanel { Margin = new Thickness(18, 10, 18, 18) };
            var hint = new TextBlock
            {
                Text = msgs.Count > 0
                    ? UiStr("gc.revoke_hint", "选择要撤回的消息（撤回后关联摘要将同步失效）：")
                    : UiStr("gc.revoke_empty", "当前群聊暂无可撤回的消息。"),
                FontSize = 12.5,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 0, 0, 10)
            };
            hint.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            DockPanel.SetDock(hint, Dock.Top);
            root.Children.Add(hint);

            var list = new ListBox { Margin = new Thickness(0, 0, 0, 12) };
            for (int i = 0; i < Math.Min(msgs.Count, 30); i++)
            {
                var m = msgs[i];
                string mid = GroupChatJsonStr(m, "id", GroupChatJsonStr(m, "message_id", ""));
                long seq = JsonLong(m, "seq");
                string sender = GroupChatJsonStr(m, "sender_alias", GroupChatJsonStr(m, "sender_member_key", ""));
                string txt = GroupChatJsonStr(m, "text", "").Replace("\r", " ").Replace("\n", " ");
                if (txt.Length > 60) txt = txt.Substring(0, 60) + "…";
                list.Items.Add(new ListBoxItem { Tag = mid, Content = "#" + seq + " [" + sender + "] " + txt });
            }
            if (list.Items.Count > 0) list.SelectedIndex = 0;

            var footer = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            var cancelBtn = DesignSystem.ActionButton(UiStr("common.cancel", "取消"));
            cancelBtn.IsCancel = true;
            var okBtn = DesignSystem.ActionButton(UiStr("gc.revoke_confirm_btn", "撤回所选消息"), false, true);
            okBtn.IsEnabled = list.Items.Count > 0;
            string rid = currentRoomId;
            okBtn.Click += delegate
            {
                var item = list.SelectedItem as ListBoxItem;
                string mid = item != null ? Convert.ToString(item.Tag) : "";
                if (string.IsNullOrEmpty(mid)) return;
                okBtn.IsEnabled = false;
                Task.Run(delegate
                {
                    Dictionary<string, object> resp;
                    try
                    {
                        PostGroupChatRoute("room/revoke-message", new Dictionary<string, object> {
                            { "room_id", rid }, { "message_id", mid }, { "reason", UiStr("gc.revoke_reason_local_user", "本机用户撤回") }
                        }, out resp);
                    }
                    catch { }
                    try
                    {
                        window.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                        {
                            try { dlg.Close(); } catch { }
                            if (!closing) RefreshGroupChatIncremental(true);
                        }));
                    }
                    catch { }
                });
            };
            footer.Children.Add(cancelBtn);
            footer.Children.Add(okBtn);
            DockPanel.SetDock(footer, Dock.Bottom);
            root.Children.Add(footer);
            root.Children.Add(list);

            dlg.Content = root;
            DialogTheme.Apply(dlg, window, dlg.Title);
            dlg.ShowDialog();
        }

        private void OpenGroupChatTasksDialog()
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            string rid = currentRoomId;
            var dlg = new Window
            {
                Owner = window,
                Title = UiStr("gc.tasks_title", "委派任务状态"),
                Width = 620,
                Height = 440,
                WindowStartupLocation = WindowStartupLocation.CenterOwner
            };
            var root = new DockPanel { Margin = new Thickness(18, 10, 18, 18) };
            var statusTb = new TextBlock { Text = UiStr("common.loading", "正在加载…"), FontSize = 12, Margin = new Thickness(0, 0, 0, 8) };
            statusTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            DockPanel.SetDock(statusTb, Dock.Top);
            root.Children.Add(statusTb);

            var listPanel = new StackPanel();
            var scroll = new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Content = listPanel };
            root.Children.Add(scroll);

            dlg.Content = root;
            DialogTheme.Apply(dlg, window, dlg.Title);

            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = false;
                try { ok = PostGroupChatRoute("room/tasks", new Dictionary<string, object> { { "room_id", rid }, { "limit", 50 } }, out resp); }
                catch { }
                try
                {
                    dlg.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                    {
                        listPanel.Children.Clear();
                        if (!ok || resp == null)
                        {
                            statusTb.Text = UiStr("gc.tasks_load_failed", "未能加载任务列表（请确认本地服务已运行）。");
                            return;
                        }
                        var tasks = GroupChatJsonDictList(resp, "tasks");
                        statusTb.Text = string.Format(CultureInfo.InvariantCulture, UiStr("gc.tasks_count_fmt", "共 {0} 条委派任务"), tasks.Count);
                        if (tasks.Count == 0)
                        {
                            var empty = new TextBlock { Text = UiStr("gc.tasks_empty", "当前房间暂无委派任务记录。"), FontSize = 12.5, Margin = new Thickness(0, 12, 0, 0) };
                            empty.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                            listPanel.Children.Add(empty);
                            return;
                        }
                        foreach (var t in tasks)
                        {
                            string state = GroupChatJsonStr(t, "state", "pending");
                            string assignee = GroupChatJsonStr(t, "assignee_member_key", "");
                            string txt = GroupChatJsonStr(t, "text", "");
                            string err = GroupChatJsonStr(t, "last_error", "");
                            var card = NewDsCard(new Thickness(12, 10, 12, 10));
                            card.Margin = new Thickness(0, 0, 0, 8);
                            var sp = new StackPanel();
                            var top = new DockPanel();
                            TextBlock pillTb;
                            var pill = NewPillBadge(FormatTaskStateLabel(state), out pillTb);
                            if (state == "completed") SetBadgeTone(pill, pillTb, "StatusOkBg", "StatusOkBorder", "StatusOkInk");
                            else if (state == "failed" || state == "timed_out") SetBadgeTone(pill, pillTb, "StatusDangerBg", "StatusDangerBorder", "StatusDangerInk");
                            else if (state == "in_progress") SetBadgeTone(pill, pillTb, "StatusInfoBg", "StatusInfoBorder", "StatusInfoInk");
                            DockPanel.SetDock(pill, Dock.Right);
                            top.Children.Add(pill);
                            var who = new TextBlock { Text = assignee, FontSize = 12.5, FontWeight = FontWeights.SemiBold, VerticalAlignment = VerticalAlignment.Center };
                            who.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
                            top.Children.Add(who);
                            sp.Children.Add(top);
                            if (!string.IsNullOrEmpty(txt))
                            {
                                var bodyTb = new TextBlock { Text = txt, FontSize = 12, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 4, 0, 0) };
                                bodyTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                                sp.Children.Add(bodyTb);
                            }
                            if (!string.IsNullOrEmpty(err))
                            {
                                var errTb = new TextBlock { Text = err, FontSize = 11.5, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 4, 0, 0) };
                                errTb.SetResourceReference(TextBlock.ForegroundProperty, "StatusDangerInk");
                                sp.Children.Add(errTb);
                            }
                            card.Child = sp;
                            listPanel.Children.Add(card);
                        }
                    }));
                }
                catch { }
            });
            dlg.ShowDialog();
        }

        private static string FormatTaskStateLabel(string state)
        {
            if (state == "completed") return UiStr("gc.task_completed", "已完成");
            if (state == "in_progress") return UiStr("gc.task_in_progress", "进行中");
            if (state == "failed") return UiStr("gc.task_failed", "失败");
            if (state == "timed_out") return UiStr("gc.task_timed_out", "已超时");
            if (state == "canceled") return UiStr("gc.task_canceled", "已取消");
            if (state == "revoked") return UiStr("gc.task_revoked", "已撤回");
            return UiStr("gc.task_pending", "待处理");
        }

        private void OpenGroupChatSummariesDialog()
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            string rid = currentRoomId;
            var dlg = new Window
            {
                Owner = window,
                Title = UiStr("gc.summaries_title", "上下文摘要查看器"),
                Width = 640,
                Height = 460,
                WindowStartupLocation = WindowStartupLocation.CenterOwner
            };
            var root = new DockPanel { Margin = new Thickness(18, 10, 18, 18) };
            var statusTb = new TextBlock { Text = UiStr("common.loading", "正在加载…"), FontSize = 12, Margin = new Thickness(0, 0, 0, 8) };
            statusTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            DockPanel.SetDock(statusTb, Dock.Top);
            root.Children.Add(statusTb);

            var listPanel = new StackPanel();
            var scroll = new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Content = listPanel };
            root.Children.Add(scroll);

            dlg.Content = root;
            DialogTheme.Apply(dlg, window, dlg.Title);

            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = false;
                try { ok = PostGroupChatRoute("room/summaries", new Dictionary<string, object> { { "room_id", rid }, { "limit", 50 } }, out resp); }
                catch { }
                try
                {
                    dlg.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                    {
                        listPanel.Children.Clear();
                        if (!ok || resp == null)
                        {
                            statusTb.Text = UiStr("gc.summaries_load_failed", "未能加载上下文摘要。");
                            return;
                        }
                        var items = GroupChatJsonDictList(resp, "summaries");
                        statusTb.Text = string.Format(CultureInfo.InvariantCulture, UiStr("gc.summaries_count_fmt", "共 {0} 段公共摘要（仅公共消息，不含私聊）"), items.Count);
                        if (items.Count == 0)
                        {
                            var empty = new TextBlock { Text = UiStr("gc.summaries_empty", "当前房间尚未触发摘要压缩。"), FontSize = 12.5, Margin = new Thickness(0, 12, 0, 0) };
                            empty.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                            listPanel.Children.Add(empty);
                            return;
                        }
                        foreach (var s in items)
                        {
                            long s1 = JsonLong(s, "start_seq");
                            long s2 = JsonLong(s, "end_seq");
                            long tok = JsonLong(s, "token_estimate");
                            string src = GroupChatJsonStr(s, "source", "extractive");
                            string txt = GroupChatJsonStr(s, "summary_text", "");
                            var card = NewDsCard(new Thickness(12, 10, 12, 10));
                            card.Margin = new Thickness(0, 0, 0, 8);
                            var sp = new StackPanel();
                            var meta = new TextBlock
                            {
                                Text = "#" + s1 + " – #" + s2 + "  ·  " + src + "  ·  ~" + tok + " tokens",
                                FontSize = 11.5,
                                FontWeight = FontWeights.SemiBold
                            };
                            meta.SetResourceReference(TextBlock.ForegroundProperty, "Accent");
                            sp.Children.Add(meta);
                            var body = new TextBlock
                            {
                                Text = txt,
                                FontSize = 12.5,
                                TextWrapping = TextWrapping.Wrap,
                                Margin = new Thickness(0, 5, 0, 0)
                            };
                            body.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
                            sp.Children.Add(body);
                            card.Child = sp;
                            listPanel.Children.Add(card);
                        }
                    }));
                }
                catch { }
            });
            dlg.ShowDialog();
        }
    }
}
