using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    // P2-C 全新「群聊」聊天框 partial 实现。0 改 XAML / build.ps1 / locales。
    // 所有中文文案集中在私有静态类 G 中；品牌图标应用图标仅用于标识对应第三方客户端，商标归各自权利人所有。
    internal sealed partial class DesktopView
    {
        private static class G
        {
            internal static string TabTitle { get { return UiStr("gc.tab_title", "群聊"); } }
            internal static string NewRoom { get { return UiStr("gc.new_room", "+ 新建群聊"); } }
            internal static string SearchRooms { get { return UiStr("gc.search_rooms", "搜索群聊或成员"); } }
            internal static string SearchCandidates { get { return UiStr("gc.search_candidates", "搜索多接口实例名称或类型"); } }
            internal static string CreateAndEnter { get { return UiStr("gc.create_and_enter", "创建并进入群聊"); } }
            internal static string Creating { get { return UiStr("gc.creating", "正在创建…"); } }
            internal static string Cancel { get { return UiStr("common.cancel", "取消"); } }
            internal static string Send { get { return UiStr("gc.send", "发送"); } }
            internal const string CloseX = "×";
            internal static string Settings { get { return UiStr("gc.settings", "设置"); } }
            internal static string Members { get { return UiStr("gc.members", "成员"); } }
            internal static string InviteMembers { get { return UiStr("gc.invite_members", "邀请成员"); } }
            internal static string PickAllOnline { get { return UiStr("gc.pick_all_online", "全选在线"); } }
            internal static string ClearPick { get { return UiStr("gc.clear_pick", "清空选择"); } }
            internal static string PickInstances { get { return UiStr("gc.pick_instances", "选择实例成员"); } }
            internal static string PickKindOnline { get { return UiStr("gc.online", "在线"); } }
            internal static string PickKindOffline { get { return UiStr("gc.offline", "离线"); } }
            internal static string OfflinePrepullSuffix { get { return UiStr("gc.offline_prepull_suffix", " · 离线预拉，上线自动入群"); } }
            internal static string SelectedSummaryPrefix { get { return UiStr("gc.selected_summary_prefix", "已选 "); } }
            internal static string SelectedSummarySuffix { get { return UiStr("gc.selected_summary_suffix", " 个实例 · 来源：多接口实例列表"); } }
            internal static string GrantMessageLabel { get { return UiStr("gc.grant_message_label", "自动为群成员两两开通 message 互通权限"); } }
            internal static string GrantMessageHint { get { return UiStr("gc.grant_message_hint", "创建时自动写入批准矩阵，无需先去矩阵页逐对开启；仅限文字消息，不含桌面操控"); } }
            internal static string GrantDelegateLabel { get { return UiStr("gc.grant_delegate_label", "同时允许群内委派桌面任务（delegate）"); } }
            internal static string GrantDelegateHint { get { return UiStr("gc.grant_delegate_hint", "涉及桌面操作的高风险权限，默认关闭"); } }
            internal static string DelegateRiskTitle { get { return UiStr("gc.delegate_risk_title", "桌面委派权限风险确认"); } }
            internal static string DelegateRiskBody { get { return UiStr("gc.delegate_risk_body", "勾选 delegate 后，群成员之间可以互相委派桌面操作任务，风险高于纯文字消息。确认同时开通 delegate？"); } }
            internal static string NewRoomTitle { get { return UiStr("gc.new_room_title", "新建群聊"); } }
            internal static string GroupNamePlaceholder { get { return UiStr("gc.group_name_placeholder", "群名称（选填，不填自动按成员命名）"); } }
            internal static string LoadingCandidates { get { return UiStr("gc.loading_candidates", "正在加载多接口实例…"); } }
            internal static string CandidatesFailed { get { return UiStr("gc.candidates_failed", "实例列表加载失败"); } }
            internal static string Retry { get { return UiStr("gc.retry", "重试"); } }
            internal static string MoreCredNodes { get { return UiStr("gc.more_cred_nodes", "更多：已连入的通用凭据节点（高级）"); } }
            internal static string RoomNameBoxHint { get { return UiStr("gc.room_name_box_hint", "输入群名称"); } }
            internal static string InputPlaceholder { get { return UiStr("gc.input_placeholder", "发消息给群成员… (Enter 发送，Shift+Enter 换行)"); } }
            internal static string InputHintRight { get { return UiStr("gc.input_hint_right", "Enter 发送   |   Shift+Enter 换行"); } }
            internal static string TargetAll { get { return UiStr("gc.target_all", "发送给：全群成员"); } }
            internal static string TargetPrefix { get { return UiStr("gc.target_prefix", "发送给：@"); } }
            internal static string TargetOnlyPrefix { get { return UiStr("gc.target_only_prefix", "仅发给：@"); } }
            internal static string FileAttach { get { return UiStr("gc.file_attach", "文件"); } }
            internal const string AtMention = "@";
            internal static string Download { get { return UiStr("gc.download", "下载"); } }
            internal static string ExpandFull { get { return UiStr("gc.expand_full", "展开全文"); } }
            internal static string CollapseText { get { return UiStr("gc.collapse_text", "收起"); } }
            internal static string LoadEarlier { get { return UiStr("gc.load_earlier", "加载更早消息"); } }
            internal static string NewMessagesPrefix { get { return UiStr("gc.new_messages_prefix", "↓ 有 "); } }
            internal static string NewMessagesSuffix { get { return UiStr("gc.new_messages_suffix", " 条新消息"); } }
            internal static string ScriptTag { get { return UiStr("gc.script_tag", "脚本文件"); } }
            internal static string CloudShortTag { get { return UiStr("gc.cloud_short_tag", "云端"); } }
            internal static string CloudBadgeFull { get { return UiStr("gc.cloud_badge_full", "云端远程 · 回合制"); } }
            internal const string QuotaPlaceholder = "—";
            internal static string QuotaPlaceholderTip { get { return UiStr("gc.quota_placeholder_tip", "额度数据待采集"); } }
            internal static string MatrixGapHint { get { return UiStr("gc.matrix_gap_hint", "有成员之间还没开启 message 消息互通，部分消息可能未送达。"); } }
            internal static string GrantMatrixNow { get { return UiStr("gc.grant_matrix_now", "一键补齐互通"); } }
            internal static string GrantMatrixShort { get { return UiStr("gc.grant_matrix_short", "一键开启本群 message 互通"); } }
            internal static string RevokeMatrix { get { return UiStr("gc.revoke_matrix", "撤销本群开通的 message 互通"); } }
            internal static string RevokeMatrixConfirm { get { return UiStr("gc.revoke_matrix_confirm", "仅会把本群自动开通的 message 矩阵边恢复为 off，不影响手动开通的边与 delegate 边。确认撤销？"); } }
            internal static string KickConfirmPrefix { get { return UiStr("gc.kick_confirm_prefix", "确认将成员 "); } }
            internal static string KickConfirmSuffix { get { return UiStr("gc.kick_confirm_suffix", " 移出群聊？移出后立即收不到本群消息；不会自动删除其全局私聊矩阵边。"); } }
            internal static string WelcomeTitle { get { return UiStr("gc.welcome_title", "开始你的多模型群聊"); } }
            internal static string WelcomeSubtitle { get { return UiStr("gc.welcome_subtitle", "把 Codex、Claude Code、Antigravity 拉进同一个群直接聊"); } }
            internal static string WelcomeBody { get { return UiStr("gc.welcome_body", "无需先去批准矩阵逐对开边：一键拉群自动开启消息互通，进群即可 @成员 定向讨论或共享文件。"); } }
            internal static string MeLabel { get { return UiStr("gc.me_label", "我"); } }
            internal static string SystemLabel { get { return UiStr("gc.system_label", "系统"); } }
            internal static string AdminRole { get { return UiStr("gc.admin_role", "管理员"); } }
            internal static string MemberRole { get { return UiStr("gc.member_role", "成员"); } }
            internal static string RemoteRole { get { return UiStr("gc.remote_role", "云端成员"); } }
            internal static string SetAdmin { get { return UiStr("gc.set_admin", "设为管理员"); } }
            internal static string SetMember { get { return UiStr("gc.set_member", "设为普通成员"); } }
            internal static string KickMember { get { return UiStr("gc.kick_member", "移出群聊"); } }
            internal static string RenameRoomTitle { get { return UiStr("gc.rename_room_title", "重命名群聊"); } }
            internal static string RoomSettingsTitle { get { return UiStr("gc.room_settings_title", "群设置"); } }
            internal static string Save { get { return UiStr("common.save", "保存"); } }
            internal static string RoomNameLabel { get { return UiStr("gc.room_name_label", "群名称"); } }
            internal static string PauseRoomToggle { get { return UiStr("gc.pause_room_toggle", "暂停本群发言与消息投递（paused）"); } }
            internal static string SharedFilesToggle { get { return UiStr("gc.shared_files_toggle", "允许群内共享文件（shared_files_enabled）"); } }
            internal static string AllowNewViewHistory { get { return UiStr("gc.allow_new_view_history", "允许新成员查看入群前历史"); } }
            internal static string AdvancedFold { get { return UiStr("gc.advanced_fold", "高级选项（远程准入 / 互通矩阵 / 诊断）"); } }
            internal static string RemoteAllowToggleLabel { get { return UiStr("gc.remote_allow_toggle_label", "允许远程成员加入本群（allow_remote_members）"); } }
            internal static string RemoteAllowConfirmTitle { get { return UiStr("gc.remote_allow_confirm_title", "远程内容出境确认"); } }
            internal static string RemoteAllowConfirmBody { get { return UiStr("gc.remote_allow_confirm_body", "开启后，本群的新消息与共享文本将发送给外部云端 Agent 模型服务商。确认开启本群远程成员准入？"); } }
            internal static string RemoteAllowEnabled { get { return UiStr("gc.remote_allow_enabled", "远程成员准入已开启（点击关闭）"); } }
            internal static string RemoteAllowDisabled { get { return UiStr("gc.remote_allow_disabled", "开启远程成员准入（默认关闭）"); } }
            internal static string RemotePrincipalsTitle { get { return UiStr("gc.remote_principals_title", "受限远程主体（Muse 等）："); } }
            internal static string PullPrincipalIn { get { return UiStr("gc.pull_principal_in", "拉入本群"); } }
            internal static string DiagLegacyButton { get { return UiStr("gc.diag_legacy_button", "高级诊断：临时唤出旧链路旁观察卡片"); } }
            internal static string DiagBackButton { get { return UiStr("gc.diag_back_button", "退出高级诊断，返回群聊"); } }
            internal static string ScriptDownloadConfirmTitle { get { return UiStr("gc.script_download_confirm_title", "脚本文件下载提示"); } }
            internal static string ScriptDownloadConfirmBody { get { return UiStr("gc.script_download_confirm_body", "该附件被识别为脚本类文件，运行前请确认来源可信。仍要下载保存吗？"); } }
            internal static string FileTooLargeLocal { get { return UiStr("gc.file_too_large_local", "单个附件不能超过 8 MiB，请选择更小的文件。"); } }
            internal static string ConfirmUploadTitle { get { return UiStr("gc.confirm_upload_title", "确认上传文件到本群"); } }
            internal static string SendFailedDefault { get { return UiStr("gc.send_failed_default", "发送失败，输入内容与附件已保留，请重试。"); } }
            internal static string ErrorPrefix { get { return UiStr("gc.error_prefix", "提示："); } }
            internal static string RemotePrincipalsLoading { get { return UiStr("gc.remote_principals_loading", "正在加载受限远程主体…"); } }
            internal static string InviteOkPrefix { get { return UiStr("gc.invite_ok_prefix", "已邀请："); } }
        }

        private const string GcAdminPrefix = "/_hub/admin/interop/";
        private const string GcUploadPath = "/_hub/admin/room-attachment/upload";
        private const string GcDownloadPath = "/_hub/admin/room-attachment/download";
        private const double GcRoomListWidth = 250.0;
        private const double GcDrawerWidth = 240.0;
        private const int GcPageSize = 50;
        private const uint GcGcsCompStr = 0x0008;

        [DllImport("imm32.dll")]
        private static extern IntPtr ImmGetContext(IntPtr hWnd);

        [DllImport("imm32.dll")]
        private static extern bool ImmReleaseContext(IntPtr hWnd, IntPtr hImc);

        [DllImport("imm32.dll", CharSet = CharSet.Unicode)]
        private static extern int ImmGetCompositionStringW(IntPtr hImc, uint dwIndex, byte[] lpBuf, uint dwBufLen);

        private static readonly object roomBrandIconLock = new object();
        private static readonly Dictionary<string, ImageSource> roomBrandIconCache = new Dictionary<string, ImageSource>(StringComparer.OrdinalIgnoreCase);

        private bool roomChatViewInitialized;
        private Grid roomChatRoot;
        private Border roomLegacyBar;

        private ListBox roomListBox;
        private TextBox roomSearchBox;
        private TextBlock roomSearchHint;
        private StackPanel roomLeftHintPanel;
        private TextBlock roomInviteHintText;

        private Border roomEmptyStatePanel;
        private Grid roomChatContentGrid;
        private Grid roomRightHost;
        private StackPanel roomTopBannersStack;

        private TextBlock roomHeaderTitleText;
        private TextBlock roomHeaderSubText;
        private Border roomPausedBadge;
        private Button roomRenameButton;
        private Button roomMembersToggleButton;
        private Button roomSettingsButton;
        private StackPanel roomHeaderMembersPanel;

        private Grid roomMiddleSplitGrid;
        private ColumnDefinition roomDrawerColumn;
        private Border roomMemberDrawer;
        private StackPanel roomDrawerMembersStack;
        private TextBlock roomDrawerTitleText;
        private TextBlock roomDrawerRemoteStateText;
        private StackPanel roomDrawerRemoteStack;

        private Border roomMatrixBanner;
        private TextBlock roomMatrixBannerText;
        private ScrollViewer roomMsgScroll;
        private StackPanel roomMessagesStack;
        private Button roomLoadEarlierButton;
        private Button roomNewMessagesPill;
        private TextBlock roomNewMessagesText;
        private int roomNewWhileAwayCount;
        private bool roomUserAtBottom = true;

        private Border roomInputErrorBanner;
        private TextBlock roomInputErrorText;
        private TextBlock roomTargetScopeLabel;
        private Button roomTargetClearButton;
        private WrapPanel roomPendingFilesPanel;
        private TextBox roomInputText;
        private TextBlock roomInputHintText;
        private Button roomSendButton;
        private Button roomAttachButton;
        private Button roomMentionButton;
        private TextBlock roomStatusBarText;

        private readonly DispatcherTimer roomChatTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
        private bool roomSuppressEvents;
        private bool roomSending;
        private bool roomTimerTickInProgress;
        private bool roomListRefreshInProgress;
        private bool roomDiagShowLegacy;
        private string currentRoomId = "";
        private readonly List<Dictionary<string, object>> roomAllRooms = new List<Dictionary<string, object>>();
        private List<Dictionary<string, object>> roomCurrentMembers = new List<Dictionary<string, object>>();
        private Dictionary<string, int> roomKindIndexMap = new Dictionary<string, int>(StringComparer.Ordinal);
        private Dictionary<string, int> roomKindTotalMap = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        private sealed class GroupChatDraftState
        {
            internal string Text = "";
            internal long Version;
            internal long TextVersion;
            internal long TargetVersion;
            internal List<Dictionary<string, object>> PendingFiles = new List<Dictionary<string, object>>();
            internal List<string> ForcedTargets = new List<string>();
        }

        private readonly Dictionary<string, GroupChatDraftState> roomDraftsByRoomId = new Dictionary<string, GroupChatDraftState>(StringComparer.Ordinal);
        private readonly Dictionary<string, long> roomLastMarkedReadSeq = new Dictionary<string, long>(StringComparer.Ordinal);
        private readonly Dictionary<string, long> roomPendingMarkReadSeq = new Dictionary<string, long>(StringComparer.Ordinal);
        private long roomCurrentDraftVersion;
        private long roomCurrentTextDraftVersion;
        private long roomCurrentTargetDraftVersion;
        private bool roomRestoringDraft;
        private readonly List<Dictionary<string, object>> roomPendingFiles = new List<Dictionary<string, object>>();
        private readonly List<string> roomForcedTargetKeys = new List<string>();
        private readonly Dictionary<long, Dictionary<string, object>> roomMessagesBySeq = new Dictionary<long, Dictionary<string, object>>();
        private readonly Dictionary<string, FrameworkElement> roomBubbleByMessageId = new Dictionary<string, FrameworkElement>(StringComparer.Ordinal);
        private long roomMinLoadedSeq;
        private long roomMaxLoadedSeq;
        private bool roomHasMoreEarlier;
        private string roomLastKnownTitle = "";

        private static Brush GcBrush(string hex)
        {
            try
            {
                object conv = ColorConverter.ConvertFromString(hex);
                var c = (Color)conv;
                var b = new SolidColorBrush(c);
                b.Freeze();
                return b;
            }
            catch
            {
                return Brushes.White;
            }
        }

        private static Brush GcBrushAlpha(byte alpha, string hex)
        {
            try
            {
                object conv = ColorConverter.ConvertFromString(hex);
                var c = (Color)conv;
                c.A = alpha;
                var b = new SolidColorBrush(c);
                b.Freeze();
                return b;
            }
            catch
            {
                return Brushes.Transparent;
            }
        }

        private static CornerRadius GcCorners(double r)
        {
            return new CornerRadius(r);
        }

        private static TextBlock GcText(string text, double size, Brush fg, FontWeight weight)
        {
            return new TextBlock
            {
                Text = text ?? "",
                FontSize = size,
                Foreground = fg,
                FontWeight = weight,
                TextWrapping = TextWrapping.Wrap,
                FontFamily = new FontFamily("Microsoft YaHei UI, Microsoft YaHei")
            };
        }

        private static TextBlock GcInlineText(string text, double size, Brush fg, FontWeight weight)
        {
            var t = GcText(text, size, fg, weight);
            t.TextWrapping = TextWrapping.NoWrap;
            return t;
        }

        private static Button GcFlatButton(string text, double bgHexBrushlessFallback, Brush bg, Brush fg, Brush border)
        {
            var b = new Button
            {
                Content = text,
                Background = bg,
                Foreground = fg,
                BorderBrush = border ?? bg,
                BorderThickness = border != null ? new Thickness(1) : new Thickness(0),
                Padding = new Thickness(10, 4, 10, 4),
                MinHeight = 28,
                Cursor = Cursors.Hand,
                FontSize = 12,
                FontFamily = new FontFamily("Microsoft YaHei UI, Microsoft YaHei")
            };
            try
            {
                var style = new Style(typeof(Button));
                var template = new ControlTemplate(typeof(Button));
                var borderFactory = new FrameworkElementFactory(typeof(Border));
                borderFactory.Name = "Bd";
                borderFactory.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(Button.BackgroundProperty));
                borderFactory.SetValue(Border.BorderBrushProperty, new TemplateBindingExtension(Button.BorderBrushProperty));
                borderFactory.SetValue(Border.BorderThicknessProperty, new TemplateBindingExtension(Button.BorderThicknessProperty));
                borderFactory.SetValue(Border.CornerRadiusProperty, new CornerRadius(6));
                borderFactory.SetValue(Border.PaddingProperty, new TemplateBindingExtension(Button.PaddingProperty));
                var cp = new FrameworkElementFactory(typeof(ContentPresenter));
                cp.SetValue(FrameworkElement.HorizontalAlignmentProperty, HorizontalAlignment.Center);
                cp.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
                borderFactory.AppendChild(cp);
                template.VisualTree = borderFactory;

                var trigHover = new Trigger { Property = UIElement.IsMouseOverProperty, Value = true };
                var darker = GcBrush("#EEF2FF");
                if (bg != null && BrushEqualsHex(bg, "#4F6BFF")) darker = GcBrush("#4338CA");
                else if (bg != null && BrushEqualsHex(bg, "#4F6BFF") == false) darker = GcBrush("#E5E7EB");
                trigHover.Setters.Add(new Setter(Button.BackgroundProperty, darker));
                template.Triggers.Add(trigHover);

                var trigDis = new Trigger { Property = UIElement.IsEnabledProperty, Value = false };
                trigDis.Setters.Add(new Setter(UIElement.OpacityProperty, 0.55));
                template.Triggers.Add(trigDis);

                style.Setters.Add(new Setter(Button.TemplateProperty, template));
                b.Style = style;
            }
            catch { }
            return b;
        }

        private static bool BrushEqualsHex(Brush b, string hex)
        {
            var sb = b as SolidColorBrush;
            if (sb == null) return false;
            var target = ColorConverter.ConvertFromString(hex);
            return sb.Color.Equals(target);
        }

        private void RegisterGroupChatName(string name, DependencyObject el)
        {
            try
            {
                if (window == null || el == null) return;
                if (window.FindName(name) == null)
                    window.RegisterName(name, el);
            }
            catch { }
        }

        private void InitializeGroupChatRoomView()
        {
            if (roomChatViewInitialized) return;
            try
            {
                var chatPanel = Find<StackPanel>("CollabChatPanel");
                if (chatPanel == null || window == null) return;
                var parent = chatPanel.Parent as Panel;
                if (parent == null) return;

                roomChatViewInitialized = true;

                // 旧卡片对象保留，Children 绝不清空，仅设 Collapsed（D16-A）。
                chatPanel.Visibility = Visibility.Collapsed;

                roomChatRoot = new Grid
                {
                    MinHeight = 560,
                    VerticalAlignment = VerticalAlignment.Stretch,
                    HorizontalAlignment = HorizontalAlignment.Stretch,
                    Background = GcBrush("#FFFFFF"),
                    Margin = new Thickness(0, 4, 0, 4)
                };
                RegisterGroupChatName("roomChatRoot", roomChatRoot);

                BuildGroupChatShell(roomChatRoot);
                BuildGroupChatChatContent(roomChatContentGrid);

                int chatIdx = parent.Children.IndexOf(chatPanel);
                if (chatIdx < 0) chatIdx = parent.Children.Count - 1;
                parent.Children.Insert(chatIdx, roomChatRoot);

                // 高级诊断返回条（默认隐藏，不清除旧卡片任何节点）。
                roomLegacyBar = new Border
                {
                    Background = GcBrush("#EEF2FF"),
                    CornerRadius = GcCorners(8),
                    Padding = new Thickness(12, 8, 12, 8),
                    Margin = new Thickness(0, 4, 0, 6),
                    Visibility = Visibility.Collapsed
                };
                var legacyDock = new DockPanel();
                var backBtn = GcFlatButton(G.DiagBackButton, 0, GcBrush("#4F6BFF"), Brushes.White, GcBrush("#4F6BFF"));
                backBtn.Click += delegate(object s, RoutedEventArgs e) { ExitGroupChatLegacyDiag(); };
                DockPanel.SetDock(backBtn, Dock.Right);
                legacyDock.Children.Add(backBtn);
                var legacyTip = GcText(UiStr("gc.diag_legacy_banner", "当前为群设置中临时唤出的旧链路旁观察卡片（只读诊断视图）。"), 12, GcBrush("#4B5563"), FontWeights.Normal);
                legacyTip.VerticalAlignment = VerticalAlignment.Center;
                legacyDock.Children.Add(legacyTip);
                roomLegacyBar.Child = legacyDock;
                parent.Children.Insert(parent.Children.IndexOf(roomChatRoot), roomLegacyBar);

                // 子 Tab 同步挂载。
                HookGroupChatSubTab("CollabSubTabMatrix", false);
                HookGroupChatSubTab("CollabSubTabTimeline", false);
                HookGroupChatSubTab("CollabSubTabSwarm", false);
                HookGroupChatSubTab("CollabSubTabChat", true);
                HookGroupChatSwarmReturn("SwarmGoToMatrixButton");

                roomChatRoot.IsVisibleChanged += delegate(object s, DependencyPropertyChangedEventArgs e)
                {
                    try
                    {
                        if (roomChatRoot.IsVisible)
                        {
                            RefreshGroupChatRoomList(true);
                            RefreshGroupChatIncremental(false);
                            if (!roomChatTimer.IsEnabled) roomChatTimer.Start();
                        }
                        else
                        {
                            if (roomChatTimer.IsEnabled) roomChatTimer.Stop();
                        }
                    }
                    catch { }
                };

                roomChatTimer.Tick += delegate(object s, EventArgs e)
                {
                    if (roomTimerTickInProgress) return;
                    roomTimerTickInProgress = true;
                    try { GroupChatTimerTick(); } catch { }
                    finally { roomTimerTickInProgress = false; }
                };

                // D16-A：默认落点「群聊」，标签文字置为「群聊」。
                var chatLabel = Find<TextBlock>("CollabSubTabChatLabel");
                if (chatLabel != null) chatLabel.Text = G.TabTitle;
                collabSubTab = "Chat";
                SelectCollabSubTab("Chat");
                SyncGroupChatMountVisibility();
                RefreshGroupChatRoomList(true);
                if (roomChatTimer.Interval < TimeSpan.FromMilliseconds(500))
                    roomChatTimer.Interval = TimeSpan.FromSeconds(2);
                roomChatTimer.Start();
                InitializeStopHotkeySettings();
                InitializeQuotaPanel();
                InitializeUnifiedShell();
            }
            catch
            {
                // 无 Hub / 测试无完整窗口时静默降级，绝不影响既有协作面板。
            }
        }

        private void HookGroupChatSubTab(string controlName, bool isChatTab)
        {
            try
            {
                var btn = Find<Button>(controlName);
                if (btn == null) return;
                btn.Click += delegate(object s, RoutedEventArgs e)
                {
                    try
                    {
                        if (isChatTab)
                        {
                            collabSubTab = "Chat";
                            roomDiagShowLegacy = false;
                            var lbl = Find<TextBlock>("CollabSubTabChatLabel");
                            if (lbl != null) lbl.Text = G.TabTitle;
                            SyncGroupChatMountVisibility();
                            RefreshGroupChatRoomList(false);
                            RefreshGroupChatIncremental(false);
                            if (roomInputText != null) roomInputText.Focus();
                        }
                        else
                        {
                            SyncGroupChatMountVisibility();
                        }
                    }
                    catch { }
                };
            }
            catch { }
        }

        private void HookGroupChatSwarmReturn(string controlName)
        {
            try
            {
                var btn = Find<Button>(controlName);
                if (btn == null) return;
                btn.Click += delegate(object s, RoutedEventArgs e) { SyncGroupChatMountVisibility(); };
            }
            catch { }
        }

        private void SyncGroupChatMountVisibility()
        {
            if (roomChatRoot == null) return;
            var lbl = Find<TextBlock>("CollabSubTabChatLabel");
            if (lbl != null && lbl.Text != G.TabTitle) lbl.Text = G.TabTitle;

            bool otherPanelVisible = IsGroupChatOtherPanelVisible("CollabMatrixPanel")
                || IsGroupChatOtherPanelVisible("CollabTimelinePanel")
                || IsGroupChatOtherPanelVisible("SettingsSwarmPage");
            bool wantChat = string.Equals(collabSubTab, "Chat", StringComparison.Ordinal) && !otherPanelVisible;

            var chatPanel = Find<StackPanel>("CollabChatPanel");
            if (chatPanel != null) chatPanel.Visibility = Visibility.Collapsed;

            if (roomLegacyBar != null) roomLegacyBar.Visibility = Visibility.Collapsed;
            if (!wantChat)
            {
                roomChatRoot.Visibility = Visibility.Collapsed;
                return;
            }

            if (roomDiagShowLegacy)
            {
                roomChatRoot.Visibility = Visibility.Collapsed;
                if (chatPanel != null)
                {
                    chatPanel.Visibility = Visibility.Visible;
                    foreach (UIElement child in chatPanel.Children)
                    {
                        var el = child as UIElement;
                        if (el != null) { el.Visibility = Visibility.Visible; break; }
                    }
                }
                if (roomLegacyBar != null) roomLegacyBar.Visibility = Visibility.Visible;
            }
            else
            {
                roomChatRoot.Visibility = Visibility.Visible;
            }
        }

        private bool IsGroupChatOtherPanelVisible(string panelName)
        {
            try
            {
                var p = Find<UIElement>(panelName);
                return p != null && p.Visibility == Visibility.Visible;
            }
            catch { return false; }
        }

        private void ExitGroupChatLegacyDiag()
        {
            roomDiagShowLegacy = false;
            collabSubTab = "Chat";
            SelectCollabSubTab("Chat");
            SyncGroupChatMountVisibility();
            RefreshGroupChatRoomList(false);
            RefreshGroupChatIncremental(false);
        }

        private void GroupChatTimerTick()
        {
            SyncGroupChatMountVisibility();
            if (roomChatRoot == null || roomChatRoot.Visibility != Visibility.Visible) return;
            if (roomSending) return;
            RefreshGroupChatRoomList(false);
            if (!string.IsNullOrEmpty(currentRoomId)) RefreshGroupChatIncremental(false);
            OnGroupChatTimerQuotaTick();
        }

        private void BuildGroupChatShell(Grid root)
        {
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });

            var mainGrid = new Grid { Background = GcBrush("#FFFFFF") };
            mainGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(GcRoomListWidth, GridUnitType.Pixel) });
            mainGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            // 左栏：房间列表。
            var leftBorder = new Border
            {
                Background = GcBrush("#FAFBFC"),
                BorderBrush = GcBrush("#E5E7EB"),
                BorderThickness = new Thickness(0, 0, 1, 0),
                Width = GcRoomListWidth,
                HorizontalAlignment = HorizontalAlignment.Left
            };
            var leftDock = new DockPanel();

            var leftTop = new StackPanel { Margin = new Thickness(12, 12, 12, 8) };
            DockPanel.SetDock(leftTop, Dock.Top);
            var searchHost = new Grid { Height = 32, Margin = new Thickness(0, 0, 0, 8) };
            roomSearchBox = new TextBox
            {
                Height = 32,
                Padding = new Thickness(12, 5, 12, 5),
                FontSize = 12,
                VerticalContentAlignment = VerticalAlignment.Center,
                Background = GcBrush("#F3F4F6"),
                BorderBrush = GcBrush("#E5E7EB"),
                BorderThickness = new Thickness(1),
                FontFamily = new FontFamily("Microsoft YaHei UI, Microsoft YaHei")
            };
            roomSearchHint = GcText(G.SearchRooms, 12, GcBrush("#9CA3AF"), FontWeights.Normal);
            roomSearchHint.IsHitTestVisible = false;
            roomSearchHint.Margin = new Thickness(12, 0, 0, 0);
            roomSearchHint.VerticalAlignment = VerticalAlignment.Center;
            roomSearchHint.HorizontalAlignment = HorizontalAlignment.Left;
            searchHost.Children.Add(roomSearchBox);
            searchHost.Children.Add(roomSearchHint);
            roomSearchBox.TextChanged += delegate(object s, TextChangedEventArgs e)
            {
                UpdateGroupChatSearchHint();
                if (!roomSuppressEvents) RenderGroupChatRoomListItems(false);
            };
            roomSearchBox.GotKeyboardFocus += delegate(object s, KeyboardFocusChangedEventArgs e) { UpdateGroupChatSearchHint(); };
            roomSearchBox.LostKeyboardFocus += delegate(object s, KeyboardFocusChangedEventArgs e) { UpdateGroupChatSearchHint(); };
            leftTop.Children.Add(searchHost);

            var newRoomBtn = new Button
            {
                Content = G.NewRoom,
                Height = 34,
                HorizontalAlignment = HorizontalAlignment.Stretch,
                FontWeight = FontWeights.SemiBold,
                FontSize = 13
            };
            SetDynamicStyle(newRoomBtn, "DsPrimaryButton");
            newRoomBtn.Click += delegate(object s, RoutedEventArgs e) { OpenGroupChatCreateDialog(); };
            leftTop.Children.Add(newRoomBtn);
            MountQuotaSidebarEntry(leftTop);

            roomLeftHintPanel = new StackPanel { Margin = new Thickness(0, 8, 0, 0), Visibility = Visibility.Collapsed };
            roomInviteHintText = GcText("", 11, GcBrush("#4338CA"), FontWeights.Normal);
            roomInviteHintText.TextWrapping = TextWrapping.Wrap;
            roomInviteHintText.MouseLeftButtonUp += delegate(object s, MouseButtonEventArgs e)
            {
                string targetRid = roomInviteHintText.Tag as string;
                if (!string.IsNullOrEmpty(targetRid)) OpenGroupChatRoom(targetRid);
            };
            roomLeftHintPanel.Children.Add(roomInviteHintText);
            leftTop.Children.Add(roomLeftHintPanel);
            leftDock.Children.Add(leftTop);

            roomListBox = new ListBox
            {
                BorderThickness = new Thickness(0),
                Background = Brushes.Transparent,
                HorizontalContentAlignment = HorizontalAlignment.Stretch
            };
            ScrollViewer.SetHorizontalScrollBarVisibility(roomListBox, ScrollBarVisibility.Disabled);
            RegisterGroupChatName("roomListBox", roomListBox);
            roomListBox.SelectionChanged += delegate(object s, SelectionChangedEventArgs e)
            {
                if (roomSuppressEvents) return;
                var lbi = roomListBox.SelectedItem as ListBoxItem;
                if (lbi == null || lbi.Tag == null) return;
                string rid = lbi.Tag.ToString();
                if (!string.IsNullOrEmpty(rid)) OpenGroupChatRoom(rid);
            };
            leftDock.Children.Add(roomListBox);
            leftBorder.Child = leftDock;
            mainGrid.Children.Add(leftBorder);
            Grid.SetColumn(leftBorder, 0);

            // 右侧主区域容器（空态与聊天内容叠放）。
            roomRightHost = new Grid();
            mainGrid.Children.Add(roomRightHost);
            Grid.SetColumn(roomRightHost, 1);

            roomChatContentGrid = new Grid { Background = GcBrush("#F5F6FA") };
            roomRightHost.Children.Add(roomChatContentGrid);

            roomEmptyStatePanel = BuildGroupChatEmptyState();
            roomRightHost.Children.Add(roomEmptyStatePanel);
            roomRightHost.Visibility = Visibility.Visible;
            MountQuotaOverviewHost(roomRightHost);

            root.Children.Add(mainGrid);
            Grid.SetRow(mainGrid, 0);
        }

        private Border BuildGroupChatEmptyState()
        {
            var outer = new Border { Background = GcBrush("#F5F6FA"), Visibility = Visibility.Visible };
            var stack = new StackPanel { HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center, MaxWidth = 460 };
            var iconGrid = new Grid { Width = 68, Height = 68, HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0, 0, 0, 18) };
            var iconBg = new Border { Width = 64, Height = 64, CornerRadius = GcCorners(20), Background = GcBrush("#EEF2FF"), HorizontalAlignment = HorizontalAlignment.Center };
            var iconImg = new Image { Source = GetAgentBrandIcon("ocu"), Width = 38, Height = 38, Stretch = Stretch.Uniform, HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center };
            iconGrid.Children.Add(iconBg);
            iconGrid.Children.Add(iconImg);
            stack.Children.Add(iconGrid);

            var title = GcText(G.WelcomeTitle, 20, GcBrush("#111827"), FontWeights.Bold);
            title.HorizontalAlignment = HorizontalAlignment.Center;
            title.TextAlignment = TextAlignment.Center;
            stack.Children.Add(title);

            var sub = GcText(G.WelcomeSubtitle, 14, GcBrush("#4F6BFF"), FontWeights.SemiBold);
            sub.HorizontalAlignment = HorizontalAlignment.Center;
            sub.TextAlignment = TextAlignment.Center;
            sub.Margin = new Thickness(0, 10, 0, 0);
            stack.Children.Add(sub);

            var body = GcText(G.WelcomeBody, 12.5, GcBrush("#6B7280"), FontWeights.Normal);
            body.HorizontalAlignment = HorizontalAlignment.Center;
            body.TextAlignment = TextAlignment.Center;
            body.Margin = new Thickness(0, 12, 0, 24);
            stack.Children.Add(body);

            var btn = new Button
            {
                Content = G.NewRoom,
                Width = 200,
                Height = 42,
                FontSize = 14,
                FontWeight = FontWeights.SemiBold,
                HorizontalAlignment = HorizontalAlignment.Center
            };
            SetDynamicStyle(btn, "DsPrimaryButton");
            btn.Click += delegate(object s, RoutedEventArgs e) { OpenGroupChatCreateDialog(); };
            stack.Children.Add(btn);

            outer.Child = stack;
            return outer;
        }

        private void BuildGroupChatChatContent(Grid contentHost)
        {
            contentHost.RowDefinitions.Add(new RowDefinition { Height = new GridLength(68, GridUnitType.Pixel) });
            contentHost.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });

            // 右头部 Header Bar。
            var header = new Border
            {
                Background = Brushes.White,
                BorderBrush = GcBrush("#E5E7EB"),
                BorderThickness = new Thickness(0, 0, 0, 1),
                Padding = new Thickness(16, 8, 14, 8),
                MinHeight = 60
            };
            Grid.SetRow(header, 0);
            var headerGrid = new Grid();
            headerGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            headerGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            headerGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var leftHeaderStack = new StackPanel { Margin = new Thickness(0, 0, 16, 0), VerticalAlignment = VerticalAlignment.Center, MinWidth = 130 };
            var titleRow = new StackPanel { Orientation = Orientation.Horizontal };
            roomHeaderTitleText = GcInlineText(UiStr("gc.no_room_selected", "未选择群聊"), 15, GcBrush("#111827"), FontWeights.Bold);
            roomHeaderTitleText.VerticalAlignment = VerticalAlignment.Center;
            roomHeaderTitleText.MaxWidth = 240;
            roomHeaderTitleText.TextTrimming = TextTrimming.CharacterEllipsis;
            titleRow.Children.Add(roomHeaderTitleText);

            roomRenameButton = GcFlatButton("✎", 0, Brushes.Transparent, GcBrush("#6B7280"), Brushes.Transparent);
            roomRenameButton.Padding = new Thickness(4, 0, 4, 0);
            roomRenameButton.Margin = new Thickness(4, 0, 0, 0);
            roomRenameButton.ToolTip = G.RenameRoomTitle;
            roomRenameButton.Click += delegate(object s, RoutedEventArgs e) { OpenGroupChatRenameDialog(); };
            titleRow.Children.Add(roomRenameButton);

            roomPausedBadge = new Border
            {
                Background = GcBrush("#FEF3C7"),
                CornerRadius = GcCorners(8),
                Padding = new Thickness(6, 1, 6, 1),
                Margin = new Thickness(6, 0, 0, 0),
                Visibility = Visibility.Collapsed,
                VerticalAlignment = VerticalAlignment.Center
            };
            roomPausedBadge.Child = GcInlineText(UiStr("gc.paused_badge", "已暂停"), 10, GcBrush("#B45309"), FontWeights.SemiBold);
            titleRow.Children.Add(roomPausedBadge);
            leftHeaderStack.Children.Add(titleRow);

            roomHeaderSubText = GcText(UiFmt("gc.header_sub_fmt", "{0} 位成员 · {1} 个在线", 0, 0), 11, GcBrush("#6B7280"), FontWeights.Normal);
            roomHeaderSubText.Margin = new Thickness(0, 3, 0, 0);
            leftHeaderStack.Children.Add(roomHeaderSubText);
            headerGrid.Children.Add(leftHeaderStack);
            Grid.SetColumn(leftHeaderStack, 0);

            var membersScroll = new ScrollViewer
            {
                HorizontalScrollBarVisibility = ScrollBarVisibility.Hidden,
                VerticalScrollBarVisibility = ScrollBarVisibility.Disabled,
                VerticalAlignment = VerticalAlignment.Center
            };
            roomHeaderMembersPanel = new StackPanel { Orientation = Orientation.Horizontal };
            membersScroll.Content = roomHeaderMembersPanel;
            headerGrid.Children.Add(membersScroll);
            Grid.SetColumn(membersScroll, 1);

            var rightHeaderBtns = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(10, 0, 0, 0) };
            MountQuotaHeaderButton(rightHeaderBtns);
            roomMembersToggleButton = GcFlatButton(G.Members, 0, GcBrush("#F3F4F6"), GcBrush("#374151"), GcBrush("#E5E7EB"));
            roomMembersToggleButton.Margin = new Thickness(0, 0, 6, 0);
            roomMembersToggleButton.Click += delegate(object s, RoutedEventArgs e)
            {
                bool show = roomDrawerColumn.Width.Value <= 1;
                SetGroupChatDrawerVisible(show);
            };
            rightHeaderBtns.Children.Add(roomMembersToggleButton);

            roomSettingsButton = GcFlatButton(G.Settings, 0, Brushes.White, GcBrush("#374151"), GcBrush("#E5E7EB"));
            roomSettingsButton.Click += delegate(object s, RoutedEventArgs e) { OpenGroupChatSettingsDialog(); };
            rightHeaderBtns.Children.Add(roomSettingsButton);
            headerGrid.Children.Add(rightHeaderBtns);
            Grid.SetColumn(rightHeaderBtns, 2);
            header.Child = headerGrid;
            contentHost.Children.Add(header);

            // 中部主区 + 可选成员抽屉。
            roomMiddleSplitGrid = new Grid();
            roomMiddleSplitGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            roomDrawerColumn = new ColumnDefinition { Width = new GridLength(0, GridUnitType.Pixel) };
            roomMiddleSplitGrid.ColumnDefinitions.Add(roomDrawerColumn);
            Grid.SetRow(roomMiddleSplitGrid, 1);
            contentHost.Children.Add(roomMiddleSplitGrid);

            var chatColumnGrid = new Grid();
            chatColumnGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            chatColumnGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            chatColumnGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            chatColumnGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            roomMiddleSplitGrid.Children.Add(chatColumnGrid);
            Grid.SetColumn(chatColumnGrid, 0);

            // 矩阵未通提示条。
            roomMatrixBanner = new Border
            {
                Background = GcBrush("#FFF7ED"),
                BorderBrush = GcBrush("#FED7AA"),
                BorderThickness = new Thickness(0, 0, 0, 1),
                Padding = new Thickness(14, 7, 14, 7),
                Visibility = Visibility.Collapsed
            };
            var matrixBannerGrid = new Grid();
            matrixBannerGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            matrixBannerGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            roomMatrixBannerText = GcText(G.MatrixGapHint, 12, GcBrush("#9A3412"), FontWeights.Normal);
            roomMatrixBannerText.VerticalAlignment = VerticalAlignment.Center;
            matrixBannerGrid.Children.Add(roomMatrixBannerText);
            var grantBtn = GcFlatButton(G.GrantMatrixNow, 0, GcBrush("#F97316"), Brushes.White, GcBrush("#F97316"));
            grantBtn.Margin = new Thickness(10, 0, 0, 0);
            grantBtn.Click += delegate(object s, RoutedEventArgs e) { CallGroupChatGrantMatrix(false); };
            matrixBannerGrid.Children.Add(grantBtn);
            Grid.SetColumn(grantBtn, 1);
            roomMatrixBanner.Child = matrixBannerGrid;
            roomTopBannersStack = new StackPanel();
            roomTopBannersStack.Children.Add(roomMatrixBanner);
            MountQuotaAlertBanner(roomTopBannersStack);
            chatColumnGrid.Children.Add(roomTopBannersStack);
            Grid.SetRow(roomTopBannersStack, 0);

            // 消息流 ScrollViewer + 悬浮胶囊。
            var msgAreaGrid = new Grid();
            roomMsgScroll = new ScrollViewer
            {
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
                CanContentScroll = false,
                Padding = new Thickness(16, 12, 16, 8)
            };
            roomMessagesStack = new StackPanel();
            roomMsgScroll.Content = roomMessagesStack;
            roomMsgScroll.ScrollChanged += delegate(object s, ScrollChangedEventArgs e)
            {
                if (roomMsgScroll.ScrollableHeight <= 0) roomUserAtBottom = true;
                else roomUserAtBottom = (roomMsgScroll.VerticalOffset >= roomMsgScroll.ScrollableHeight - 40);
                if (roomUserAtBottom && roomNewWhileAwayCount > 0)
                {
                    roomNewWhileAwayCount = 0;
                    UpdateGroupChatNewMessagesPill();
                }
                if (roomUserAtBottom && roomMaxLoadedSeq > 0 && !string.IsNullOrEmpty(currentRoomId))
                    MarkGroupChatReadUpToRendered(currentRoomId, roomMaxLoadedSeq);
            };
            msgAreaGrid.Children.Add(roomMsgScroll);

            roomLoadEarlierButton = GcFlatButton("↑ " + G.LoadEarlier, 0, Brushes.White, GcBrush("#4F6BFF"), GcBrush("#C7D2FE"));
            roomLoadEarlierButton.HorizontalAlignment = HorizontalAlignment.Center;
            roomLoadEarlierButton.VerticalAlignment = VerticalAlignment.Top;
            roomLoadEarlierButton.Margin = new Thickness(0, 8, 0, 0);
            roomLoadEarlierButton.Padding = new Thickness(12, 4, 12, 4);
            roomLoadEarlierButton.Visibility = Visibility.Collapsed;
            roomLoadEarlierButton.Click += delegate(object s, RoutedEventArgs e) { LoadGroupChatEarlierMessages(); };
            msgAreaGrid.Children.Add(roomLoadEarlierButton);

            roomNewMessagesPill = GcFlatButton("", 0, GcBrush("#4F6BFF"), Brushes.White, GcBrush("#4F6BFF"));
            roomNewMessagesPill.HorizontalAlignment = HorizontalAlignment.Right;
            roomNewMessagesPill.VerticalAlignment = VerticalAlignment.Bottom;
            roomNewMessagesPill.Margin = new Thickness(0, 0, 24, 16);
            roomNewMessagesPill.Visibility = Visibility.Collapsed;
            roomNewMessagesText = GcInlineText(G.NewMessagesPrefix + "1" + G.NewMessagesSuffix, 12, Brushes.White, FontWeights.SemiBold);
            roomNewMessagesPill.Content = roomNewMessagesText;
            roomNewMessagesPill.Click += delegate(object s, RoutedEventArgs e)
            {
                roomMsgScroll.ScrollToEnd();
                roomUserAtBottom = true;
                roomNewWhileAwayCount = 0;
                UpdateGroupChatNewMessagesPill();
                if (roomMaxLoadedSeq > 0 && !string.IsNullOrEmpty(currentRoomId))
                    MarkGroupChatReadUpToRendered(currentRoomId, roomMaxLoadedSeq);
            };
            msgAreaGrid.Children.Add(roomNewMessagesPill);

            chatColumnGrid.Children.Add(msgAreaGrid);
            Grid.SetRow(msgAreaGrid, 1);

            // 底部输入区。
            var inputOuter = new Border
            {
                Background = GcBrush("#F5F6FA"),
                Padding = new Thickness(14, 4, 14, 8)
            };
            var inputCard = new Border
            {
                Background = Brushes.White,
                BorderBrush = GcBrush("#E5E7EB"),
                BorderThickness = new Thickness(1),
                CornerRadius = GcCorners(12),
                Padding = new Thickness(12, 8, 12, 8)
            };
            var inputStack = new StackPanel();

            // 工具行。
            var toolbarGrid = new Grid { Margin = new Thickness(0, 0, 0, 4) };
            toolbarGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            toolbarGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var toolsLeft = new StackPanel { Orientation = Orientation.Horizontal };
            roomAttachButton = GcFlatButton("📎 " + G.FileAttach, 0, Brushes.Transparent, GcBrush("#4B5563"), Brushes.Transparent);
            roomAttachButton.FontFamily = new FontFamily("Segoe UI Emoji, Microsoft YaHei UI");
            roomAttachButton.Click += delegate(object s, RoutedEventArgs e) { PickAndUploadGroupChatFile(); };
            toolsLeft.Children.Add(roomAttachButton);

            roomMentionButton = GcFlatButton(G.AtMention, 0, Brushes.Transparent, GcBrush("#4B5563"), Brushes.Transparent);
            roomMentionButton.FontWeight = FontWeights.Bold;
            roomMentionButton.Margin = new Thickness(4, 0, 0, 0);
            roomMentionButton.Click += delegate(object s, RoutedEventArgs e) { OpenGroupChatMentionMenu(); };
            toolsLeft.Children.Add(roomMentionButton);
            toolbarGrid.Children.Add(toolsLeft);

            var targetRight = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            roomTargetScopeLabel = GcInlineText(G.TargetAll, 11, GcBrush("#6B7280"), FontWeights.Normal);
            roomTargetScopeLabel.VerticalAlignment = VerticalAlignment.Center;
            targetRight.Children.Add(roomTargetScopeLabel);
            roomTargetClearButton = GcFlatButton(G.CloseX, 0, Brushes.Transparent, GcBrush("#6B7280"), Brushes.Transparent);
            roomTargetClearButton.Padding = new Thickness(4, 0, 4, 0);
            roomTargetClearButton.MinHeight = 20;
            roomTargetClearButton.Visibility = Visibility.Collapsed;
            roomTargetClearButton.Click += delegate(object s, RoutedEventArgs e)
            {
                roomForcedTargetKeys.Clear();
                roomCurrentDraftVersion++;
                roomCurrentTargetDraftVersion++;
                UpdateGroupChatTargetScopeLabel();
            };
            targetRight.Children.Add(roomTargetClearButton);
            toolbarGrid.Children.Add(targetRight);
            Grid.SetColumn(targetRight, 1);
            inputStack.Children.Add(toolbarGrid);

            // 错误提示条。
            roomInputErrorBanner = new Border
            {
                Background = GcBrush("#FEF2F2"),
                CornerRadius = GcCorners(6),
                Padding = new Thickness(10, 4, 10, 4),
                Margin = new Thickness(0, 0, 0, 6),
                Visibility = Visibility.Collapsed
            };
            roomInputErrorText = GcText("", 11, GcBrush("#DC2626"), FontWeights.Normal);
            roomInputErrorBanner.Child = roomInputErrorText;
            inputStack.Children.Add(roomInputErrorBanner);

            // 待发附件胶囊区。
            roomPendingFilesPanel = new WrapPanel { Visibility = Visibility.Collapsed, Margin = new Thickness(0, 0, 0, 4) };
            inputStack.Children.Add(roomPendingFilesPanel);

            // 输入框 + 发送按钮。
            var inputRowGrid = new Grid();
            inputRowGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            inputRowGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var inputBoxHost = new Grid { MinHeight = 44, MaxHeight = 120 };
            roomInputText = new TextBox
            {
                AcceptsReturn = true,
                TextWrapping = TextWrapping.Wrap,
                MinHeight = 44,
                MaxHeight = 120,
                Padding = new Thickness(10, 8, 10, 8),
                FontSize = 13,
                BorderThickness = new Thickness(0),
                Background = Brushes.Transparent,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                FontFamily = new FontFamily("Microsoft YaHei UI, Microsoft YaHei")
            };
            RegisterGroupChatName("roomInputText", roomInputText);
            roomInputHintText = GcText(G.InputPlaceholder, 12.5, GcBrush("#9CA3AF"), FontWeights.Normal);
            roomInputHintText.Margin = new Thickness(10, 9, 10, 0);
            roomInputHintText.VerticalAlignment = VerticalAlignment.Top;
            roomInputHintText.IsHitTestVisible = false;
            inputBoxHost.Children.Add(roomInputText);
            inputBoxHost.Children.Add(roomInputHintText);

            roomInputText.TextChanged += delegate(object s, TextChangedEventArgs e)
            {
                if (!roomRestoringDraft)
                {
                    roomCurrentDraftVersion++;
                    roomCurrentTextDraftVersion++;
                }
                UpdateGroupChatInputHintAndSendState();
                UpdateGroupChatTargetScopeLabel();
            };
            roomInputText.GotKeyboardFocus += delegate(object s, KeyboardFocusChangedEventArgs e) { UpdateGroupChatInputHintAndSendState(); };
            roomInputText.LostKeyboardFocus += delegate(object s, KeyboardFocusChangedEventArgs e) { UpdateGroupChatInputHintAndSendState(); };
            roomInputText.PreviewKeyDown += delegate(object s, KeyEventArgs e)
            {
                try
                {
                    if (e.Key == Key.ImeProcessed) return;
                    if (e.Key == Key.Return)
                    {
                        if ((Keyboard.Modifiers & ModifierKeys.Shift) == ModifierKeys.Shift) return;
                        if (IsImeComposing()) return;
                        e.Handled = true;
                        SendGroupChatMessage();
                    }
                }
                catch { }
            };
            inputRowGrid.Children.Add(inputBoxHost);

            roomSendButton = new Button
            {
                Content = G.Send,
                Width = 84,
                MinHeight = 44,
                Height = 44,
                FontSize = 13.5,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(10, 0, 0, 0),
                Cursor = Cursors.Hand
            };
            SetDynamicStyle(roomSendButton, "DsPrimaryButton");
            RegisterGroupChatName("roomSendButton", roomSendButton);
            roomSendButton.Click += delegate(object s, RoutedEventArgs e) { SendGroupChatMessage(); };
            inputRowGrid.Children.Add(roomSendButton);
            Grid.SetColumn(roomSendButton, 1);
            inputStack.Children.Add(inputRowGrid);

            var bottomHintRow = new Grid { Margin = new Thickness(2, 4, 2, 0) };
            bottomHintRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            bottomHintRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var hintLeft = GcText(UiStr("gc.ime_tooltip", "支持中文输入法；组合未上屏时按 Enter 不会发送。"), 10, GcBrush("#9CA3AF"), FontWeights.Normal);
            bottomHintRow.Children.Add(hintLeft);
            var hintRight = GcInlineText(G.InputHintRight, 10, GcBrush("#9CA3AF"), FontWeights.Normal);
            bottomHintRow.Children.Add(hintRight);
            Grid.SetColumn(hintRight, 1);
            inputStack.Children.Add(bottomHintRow);

            inputCard.Child = inputStack;
            inputOuter.Child = inputCard;
            chatColumnGrid.Children.Add(inputOuter);
            Grid.SetRow(inputOuter, 2);

            // 底部状态栏（效果图 v1.1：在线 x · 忙碌 y · 离线 z | 群聊 N 成员 + 右侧设置图标）。
            var statusBar = new Border { Background = Brushes.White, BorderBrush = GcBrush("#E5E7EB"), BorderThickness = new Thickness(0, 1, 0, 0), Padding = new Thickness(16, 5, 16, 5) };
            var statusGrid = new Grid();
            statusGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            statusGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            roomStatusBarText = GcText(UiFmt("gc.status_bar_fmt", "在线 {0}  ·  忙碌 {1}  ·  离线 {2}    |    群聊 {3} 成员", 0, 0, 0, 0), 11, GcBrush("#6B7280"), FontWeights.Normal);
            statusGrid.Children.Add(roomStatusBarText);
            var statusSettingsBtn = GcFlatButton(UiStr("gc.settings_gear_btn", "⚙ 群设置"), 0, Brushes.Transparent, GcBrush("#6B7280"), Brushes.Transparent);
            statusSettingsBtn.Padding = new Thickness(6, 2, 6, 2);
            statusSettingsBtn.MinHeight = 22;
            statusSettingsBtn.Click += delegate(object s, RoutedEventArgs e) { OpenGroupChatSettingsDialog(); };
            statusGrid.Children.Add(statusSettingsBtn);
            Grid.SetColumn(statusSettingsBtn, 1);
            statusBar.Child = statusGrid;
            chatColumnGrid.Children.Add(statusBar);
            Grid.SetRow(statusBar, 3);

            // 右侧成员抽屉。
            roomMemberDrawer = new Border
            {
                Background = Brushes.White,
                BorderBrush = GcBrush("#E5E7EB"),
                BorderThickness = new Thickness(1, 0, 0, 0),
                Padding = new Thickness(12, 10, 12, 10),
                Visibility = Visibility.Collapsed
            };
            var drawerDock = new DockPanel();
            var drawerTop = new StackPanel { Margin = new Thickness(0, 0, 0, 8) };
            DockPanel.SetDock(drawerTop, Dock.Top);
            roomDrawerTitleText = GcText(UiFmt("gc.drawer_members_fmt", "群成员 ({0})", 0), 13, GcBrush("#111827"), FontWeights.Bold);
            drawerTop.Children.Add(roomDrawerTitleText);
            var inviteBtn = GcFlatButton("+ " + G.InviteMembers, 0, GcBrush("#EEF2FF"), GcBrush("#4338CA"), GcBrush("#E0E7FF"));
            inviteBtn.Margin = new Thickness(0, 8, 0, 0);
            inviteBtn.Click += delegate(object s, RoutedEventArgs e) { OpenGroupChatInviteDialog(); };
            drawerTop.Children.Add(inviteBtn);
            drawerDock.Children.Add(drawerTop);

            var drawerBottom = new StackPanel { Margin = new Thickness(0, 8, 0, 0) };
            DockPanel.SetDock(drawerBottom, Dock.Bottom);
            roomDrawerRemoteStateText = GcText("", 11, GcBrush("#6B7280"), FontWeights.Normal);
            drawerBottom.Children.Add(roomDrawerRemoteStateText);
            roomDrawerRemoteStack = new StackPanel();
            drawerBottom.Children.Add(roomDrawerRemoteStack);
            drawerDock.Children.Add(drawerBottom);

            var drawerScroll = new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
            roomDrawerMembersStack = new StackPanel();
            drawerScroll.Content = roomDrawerMembersStack;
            drawerDock.Children.Add(drawerScroll);

            roomMemberDrawer.Child = drawerDock;
            roomMiddleSplitGrid.Children.Add(roomMemberDrawer);
            Grid.SetColumn(roomMemberDrawer, 1);

            UpdateGroupChatInputHintAndSendState();
            UpdateGroupChatEmptyAndContentVisibility();
        }

        private void UpdateGroupChatSearchHint()
        {
            if (roomSearchHint == null || roomSearchBox == null) return;
            bool empty = string.IsNullOrEmpty(roomSearchBox.Text);
            roomSearchHint.Visibility = empty ? Visibility.Visible : Visibility.Collapsed;
        }

        private void UpdateGroupChatInputHintAndSendState()
        {
            if (roomInputText == null) return;
            bool hasText = !string.IsNullOrEmpty(roomInputText.Text) && roomInputText.Text.Trim().Length > 0;
            bool composing = IsImeComposing();
            if (roomInputHintText != null)
                roomInputHintText.Visibility = (string.IsNullOrEmpty(roomInputText.Text) && !roomInputText.IsKeyboardFocused) ? Visibility.Visible : Visibility.Collapsed;
            if (roomSendButton != null)
                roomSendButton.IsEnabled = !roomSending && (hasText || roomPendingFiles.Count > 0 || composing);
        }

        private bool IsImeComposing()
        {
            IntPtr hwnd = IntPtr.Zero;
            IntPtr himc = IntPtr.Zero;
            try
            {
                Window w = window != null ? window : (roomChatRoot != null ? Window.GetWindow(roomChatRoot) : null);
                if (w == null) return false;
                hwnd = new System.Windows.Interop.WindowInteropHelper(w).Handle;
                if (hwnd == IntPtr.Zero) return false;
                himc = ImmGetContext(hwnd);
                if (himc == IntPtr.Zero) return false;
                byte[] buf = new byte[512];
                int bytes = ImmGetCompositionStringW(himc, GcGcsCompStr, buf, (uint)buf.Length);
                if (bytes < 0) return true;
                return bytes > 0;
            }
            catch
            {
                return true;
            }
            finally
            {
                try
                {
                    if (himc != IntPtr.Zero && hwnd != IntPtr.Zero) ImmReleaseContext(hwnd, himc);
                }
                catch { }
            }
        }

        private void UpdateGroupChatEmptyAndContentVisibility()
        {
            bool hasRoom = !string.IsNullOrEmpty(currentRoomId);
            if (roomEmptyStatePanel != null) roomEmptyStatePanel.Visibility = hasRoom ? Visibility.Collapsed : Visibility.Visible;
            if (roomChatContentGrid != null) roomChatContentGrid.Visibility = hasRoom ? Visibility.Visible : Visibility.Collapsed;
        }

        private void SetGroupChatDrawerVisible(bool visible)
        {
            if (roomDrawerColumn == null || roomMemberDrawer == null) return;
            roomDrawerColumn.Width = new GridLength(visible ? GcDrawerWidth : 0.0, GridUnitType.Pixel);
            roomMemberDrawer.Visibility = visible ? Visibility.Visible : Visibility.Collapsed;
        }

        private void UpdateGroupChatNewMessagesPill()
        {
            if (roomNewMessagesPill == null || roomNewMessagesText == null) return;
            bool show = roomNewWhileAwayCount > 0 && !roomUserAtBottom;
            roomNewMessagesPill.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
            if (show) roomNewMessagesText.Text = G.NewMessagesPrefix + roomNewWhileAwayCount.ToString(CultureInfo.InvariantCulture) + G.NewMessagesSuffix;
        }

        private void ShowGroupChatInputError(string msg)
        {
            if (roomInputErrorBanner == null || roomInputErrorText == null) return;
            if (string.IsNullOrEmpty(msg))
            {
                roomInputErrorBanner.Visibility = Visibility.Collapsed;
                return;
            }
            roomInputErrorText.Text = G.ErrorPrefix + msg;
            roomInputErrorBanner.Visibility = Visibility.Visible;
        }

        // ==================================================================
        // HTTP 辅助与数据解析
        // ==================================================================

        private static bool PostGroupChatRoute(string subPath, Dictionary<string, object> body, out Dictionary<string, object> resp)
        {
            resp = null;
            string full = subPath.StartsWith("/_hub/", StringComparison.Ordinal) ? subPath : GcAdminPrefix + subPath;
            bool ok = PostGroupChatJsonUnlimited(full, body ?? new Dictionary<string, object>(), out resp);
            if (!ok) return false;
            object okObj;
            if (resp != null && resp.TryGetValue("ok", out okObj) && okObj is bool && !(bool)okObj) return false;
            return true;
        }

        private static bool PostGroupChatJsonUnlimited(string fullPath, Dictionary<string, object> body, out Dictionary<string, object> resp)
        {
            resp = null;
            try
            {
                int port;
                string localToken;
                if (!TryReadHubEndpoint(out port, out localToken))
                {
                    System.Threading.Thread.Sleep(50);
                    if (!TryReadHubEndpoint(out port, out localToken)) return false;
                }
                string url = string.Format("http://127.0.0.1:{0}{1}", port, fullPath);
                var req = (HttpWebRequest)WebRequest.Create(url);
                req.Method = "POST";
                req.KeepAlive = false;
                req.ServicePoint.Expect100Continue = false;
                req.Proxy = null;
                req.ContentType = "application/json; charset=utf-8";
                req.Accept = "application/json";
                req.Timeout = 20000;
                req.ReadWriteTimeout = 20000;
                if (!string.IsNullOrEmpty(localToken))
                    req.Headers["Authorization"] = "Bearer " + localToken;

                var ser = new System.Web.Script.Serialization.JavaScriptSerializer { MaxJsonLength = int.MaxValue };
                byte[] payload = Encoding.UTF8.GetBytes(ser.Serialize(body ?? new Dictionary<string, object>()));
                req.ContentLength = payload.Length;
                using (var rs = req.GetRequestStream())
                    rs.Write(payload, 0, payload.Length);

                try
                {
                    using (var r = (HttpWebResponse)req.GetResponse())
                    using (var sr = new StreamReader(r.GetResponseStream(), Encoding.UTF8))
                    {
                        string text = sr.ReadToEnd();
                        if (string.IsNullOrEmpty(text)) return true;
                        resp = ser.DeserializeObject(text) as Dictionary<string, object>;
                        return true;
                    }
                }
                catch (WebException wex)
                {
                    using (var er = wex.Response as HttpWebResponse)
                    {
                        if (er == null) return false;
                        using (var sr = new StreamReader(er.GetResponseStream(), Encoding.UTF8))
                        {
                            string text = sr.ReadToEnd();
                            if (!string.IsNullOrEmpty(text))
                            {
                                try { resp = ser.DeserializeObject(text) as Dictionary<string, object>; }
                                catch { }
                            }
                        }
                    }
                    return false;
                }
            }
            catch
            {
                resp = null;
                return false;
            }
        }

        private static string RespGroupChatError(Dictionary<string, object> resp, string fallback)
        {
            if (resp != null)
            {
                string m = JsonString(resp, "message");
                if (!string.IsNullOrEmpty(m)) return m;
                string e = JsonString(resp, "error");
                if (!string.IsNullOrEmpty(e)) return e;
                string c = JsonString(resp, "code");
                if (!string.IsNullOrEmpty(c)) return c;
            }
            return fallback;
        }

        private static string GroupChatJsonStr(Dictionary<string, object> d, string key, string defVal)
        {
            object v;
            if (d != null && d.TryGetValue(key, out v) && v != null) return Convert.ToString(v, CultureInfo.InvariantCulture);
            return defVal;
        }

        private static double GroupChatJsonNum(Dictionary<string, object> d, string key, double defVal)
        {
            object v;
            if (d == null || !d.TryGetValue(key, out v) || v == null) return defVal;
            try { return Convert.ToDouble(v, CultureInfo.InvariantCulture); } catch { return defVal; }
        }

        private static bool GroupChatJsonBool(Dictionary<string, object> d, string key, bool defVal)
        {
            object v;
            if (d == null || !d.TryGetValue(key, out v) || v == null) return defVal;
            if (v is bool) return (bool)v;
            bool b;
            return bool.TryParse(Convert.ToString(v, CultureInfo.InvariantCulture), out b) ? b : defVal;
        }

        private static List<Dictionary<string, object>> GroupChatJsonDictList(Dictionary<string, object> d, string key)
        {
            var list = new List<Dictionary<string, object>>();
            object raw;
            if (d == null || !d.TryGetValue(key, out raw) || raw == null) return list;
            var arr = raw as object[];
            if (arr != null)
            {
                foreach (object o in arr) { var dd = o as Dictionary<string, object>; if (dd != null) list.Add(dd); }
                return list;
            }
            var arrList = raw as System.Collections.ArrayList;
            if (arrList != null)
            {
                foreach (object o in arrList) { var dd = o as Dictionary<string, object>; if (dd != null) list.Add(dd); }
            }
            return list;
        }

        private static List<string> GroupChatJsonStrList(Dictionary<string, object> d, string key)
        {
            var list = new List<string>();
            object raw;
            if (d == null || !d.TryGetValue(key, out raw) || raw == null) return list;
            if (raw is string)
            {
                string s = raw as string;
                if (!string.IsNullOrEmpty(s)) list.Add(s);
                return list;
            }
            var enumerable = raw as System.Collections.IEnumerable;
            if (enumerable != null)
            {
                foreach (object o in enumerable) { if (o != null) list.Add(Convert.ToString(o, CultureInfo.InvariantCulture)); }
            }
            return list;
        }

        // ==================================================================
        // 左栏房间列表
        // ==================================================================

        private void RefreshGroupChatRoomList(bool forceSelect)
        {
            if (roomChatRoot == null) return;
            if (roomListRefreshInProgress && !forceSelect) return;
            roomListRefreshInProgress = true;
            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = false;
                try { ok = PostGroupChatRoute("room/list", new Dictionary<string, object>(), out resp); }
                catch { }
                if (window == null) { roomListRefreshInProgress = false; return; }
                try
                {
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        try
                        {
                            if (!ok || resp == null) return;
                            var fresh = GroupChatJsonDictList(resp, "rooms");
                            ApplyGroupChatRoomList(fresh, forceSelect);
                            UpdateGroupChatInviteHint(GroupChatJsonDictList(resp, "pending_invites"));
                        }
                        catch { }
                        finally { roomListRefreshInProgress = false; }
                    }));
                }
                catch { roomListRefreshInProgress = false; }
            });
        }

        private void UpdateGroupChatInviteHint(List<Dictionary<string, object>> invites)
        {
            if (roomLeftHintPanel == null || roomInviteHintText == null) return;
            if (invites == null || invites.Count == 0)
            {
                roomInviteHintText.Text = "";
                roomInviteHintText.Tag = null;
                roomInviteHintText.Cursor = Cursors.Arrow;
                roomLeftHintPanel.Visibility = Visibility.Collapsed;
                return;
            }
            var titles = new List<string>();
            string firstRid = "";
            for (int i = 0; i < invites.Count && i < 2; i++)
            {
                var iv = invites[i];
                string t = GroupChatJsonStr(iv, "room_title", "");
                if (string.IsNullOrEmpty(t)) t = GroupChatJsonStr(iv, "title", G.TabTitle);
                titles.Add(t);
                if (i == 0) firstRid = GroupChatJsonStr(iv, "room_id", "");
            }
            string tail = invites.Count > 2 ? UiStr("gc.etc_suffix", " 等") : "";
            roomInviteHintText.Text = UiFmt("gc.pending_invites_fmt", "收到 {0} 条入群邀请：{1}（点击查看）", invites.Count, string.Join(", ", titles.ToArray()) + tail);
            roomInviteHintText.Tag = firstRid;
            roomInviteHintText.Cursor = Cursors.Hand;
            roomLeftHintPanel.Visibility = Visibility.Visible;
        }

        private void ApplyGroupChatRoomList(List<Dictionary<string, object>> fresh, bool forceSelect)
        {
            string selectedBefore = currentRoomId;
            roomAllRooms.Clear();
            roomAllRooms.AddRange(fresh);
            RenderGroupChatRoomListItems(forceSelect && string.IsNullOrEmpty(selectedBefore));

            if (!string.IsNullOrEmpty(currentRoomId))
            {
                bool stillExists = false;
                foreach (var r in roomAllRooms)
                    if (string.Equals(GroupChatJsonStr(r, "room_id", ""), currentRoomId, StringComparison.Ordinal)) { stillExists = true; UpdateGroupChatHeaderSummary(r); break; }
                if (!stillExists)
                {
                    SwitchGroupChatRoom("", false);
                }
            }
        }

        private void RenderGroupChatRoomListItems(bool autoSelectFirst)
        {
            if (roomListBox == null) return;
            string filter = roomSearchBox != null ? (roomSearchBox.Text ?? "").Trim().ToLowerInvariant() : "";
            string selectedRid = currentRoomId;

            roomSuppressEvents = true;
            try
            {
                roomListBox.Items.Clear();
                ListBoxItem firstVisible = null;
                ListBoxItem toSelect = null;
                foreach (var r in roomAllRooms)
                {
                    string rid = GroupChatJsonStr(r, "room_id", "");
                    string title = GroupChatJsonStr(r, "title", rid);
                    var brief = GroupChatJsonListLoose(r, "members_preview");
                    if (!string.IsNullOrEmpty(filter))
                    {
                        bool match = title.ToLowerInvariant().Contains(filter);
                        if (!match)
                        {
                            foreach (var m in brief)
                                if (GroupChatJsonStr(m, "alias", "").ToLowerInvariant().Contains(filter)) { match = true; break; }
                        }
                        if (!match) continue;
                    }
                    var lbi = new ListBoxItem
                    {
                        Content = BuildGroupChatRoomListRow(r),
                        Tag = rid,
                        HorizontalContentAlignment = HorizontalAlignment.Stretch,
                        Padding = new Thickness(0),
                        Margin = new Thickness(6, 3, 6, 3),
                        BorderThickness = new Thickness(0),
                        Background = Brushes.Transparent
                    };
                    ApplyGroupChatListItemSelectionVisual(lbi, string.Equals(rid, selectedRid, StringComparison.Ordinal));
                    roomListBox.Items.Add(lbi);
                    if (firstVisible == null) firstVisible = lbi;
                    if (string.Equals(rid, selectedRid, StringComparison.Ordinal)) toSelect = lbi;
                }
                if (toSelect != null) roomListBox.SelectedItem = toSelect;
                else if (autoSelectFirst && firstVisible != null)
                {
                    roomListBox.SelectedItem = firstVisible;
                    string autoRid = firstVisible.Tag as string;
                    if (!string.IsNullOrEmpty(autoRid))
                    {
                        SwitchGroupChatRoom(autoRid, true);
                    }
                }
            }
            finally
            {
                roomSuppressEvents = false;
            }
            UpdateGroupChatEmptyAndContentVisibility();
            int navUnreadTotal = 0;
            for (int ui = 0; ui < roomAllRooms.Count; ui++)
            {
                var ur = roomAllRooms[ui];
                if (GroupChatJsonBool(ur, "archived", false)) continue;
                string urid = GroupChatJsonStr(ur, "room_id", "");
                if (string.Equals(unifiedRoute, "GroupChat", StringComparison.Ordinal) &&
                    !string.IsNullOrEmpty(selectedRid) &&
                    string.Equals(urid, selectedRid, StringComparison.Ordinal))
                    continue;
                int uu = (int)GroupChatJsonNum(ur, "unread_for_user", 0);
                if (uu > 0) navUnreadTotal += uu;
            }
            UpdateUnifiedGroupChatUnreadBadge(navUnreadTotal);
        }

        private static List<Dictionary<string, object>> GroupChatJsonListLoose(Dictionary<string, object> d, string key)
        {
            return GroupChatJsonDictList(d, key);
        }

        private static void ApplyGroupChatListItemSelectionVisual(ListBoxItem lbi, bool selected)
        {
            lbi.Background = selected ? GcBrush("#EEF2FF") : Brushes.Transparent;
            var borderStyle = new Style(typeof(ListBoxItem));
            var template = new ControlTemplate(typeof(ListBoxItem));
            var bd = new FrameworkElementFactory(typeof(Border));
            bd.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(ListBoxItem.BackgroundProperty));
            bd.SetValue(Border.CornerRadiusProperty, new CornerRadius(8));
            bd.SetValue(Border.PaddingProperty, new TemplateBindingExtension(ListBoxItem.PaddingProperty));
            var cp = new FrameworkElementFactory(typeof(ContentPresenter));
            bd.AppendChild(cp);
            template.VisualTree = bd;
            var trig = new Trigger { Property = ListBoxItem.IsSelectedProperty, Value = true };
            trig.Setters.Add(new Setter(ListBoxItem.BackgroundProperty, GcBrush("#EEF2FF")));
            template.Triggers.Add(trig);
            var trigHover = new Trigger { Property = UIElement.IsMouseOverProperty, Value = true };
            trigHover.Setters.Add(new Setter(ListBoxItem.BackgroundProperty, GcBrush("#F3F4F6")));
            template.Triggers.Add(trigHover);
            borderStyle.Setters.Add(new Setter(ListBoxItem.TemplateProperty, template));
            lbi.Style = borderStyle;
        }

        private UIElement BuildGroupChatRoomListRow(Dictionary<string, object> room)
        {
            string rid = GroupChatJsonStr(room, "room_id", "");
            string title = GroupChatJsonStr(room, "title", rid);
            int unread = (int)GroupChatJsonNum(room, "unread_for_user", 0);
            int mc = (int)GroupChatJsonNum(room, "member_count", 0);
            int oc = (int)GroupChatJsonNum(room, "online_count", 0);
            double lastAt = GroupChatJsonNum(room, "last_message_at", GroupChatJsonNum(room, "updated_at", 0));

            var rootGrid = new Grid { MinHeight = 64, Margin = new Thickness(8, 5, 8, 5) };
            rootGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            rootGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            // 左侧 40x40 2x2 色块马赛克群头像（非字母头像）。
            var tileOuter = new Border
            {
                Width = 40, Height = 40, CornerRadius = GcCorners(10),
                Background = Brushes.White, BorderBrush = GcBrush("#E5E7EB"), BorderThickness = new Thickness(1),
                Padding = new Thickness(4), VerticalAlignment = VerticalAlignment.Center
            };
            var mosaic = new UniformGrid { Rows = 2, Columns = 2 };
            string[] palette = { "#818CF8", "#60A5FA", "#34D399", "#FBBF24", "#F472B6", "#A78BFA", "#38BDF8", "#FB923C" };
            int seed = Math.Abs(rid.GetHashCode());
            for (int i = 0; i < 4; i++)
            {
                var sq = new Border
                {
                    Background = GcBrush(palette[(seed + i * 3) % palette.Length]),
                    CornerRadius = GcCorners(2),
                    Margin = new Thickness(1)
                };
                mosaic.Children.Add(sq);
            }
            tileOuter.Child = mosaic;
            rootGrid.Children.Add(tileOuter);

            var rightStack = new StackPanel { Margin = new Thickness(10, 0, 0, 0), VerticalAlignment = VerticalAlignment.Center };
            var row1 = new Grid();
            row1.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            row1.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var titleTb = GcInlineText(title, 13, GcBrush("#111827"), FontWeights.SemiBold);
            titleTb.TextTrimming = TextTrimming.CharacterEllipsis;
            row1.Children.Add(titleTb);
            var timeTb = GcInlineText(FormatGroupChatListTime(lastAt), 10, GcBrush("#9CA3AF"), FontWeights.Normal);
            timeTb.Margin = new Thickness(4, 0, 0, 0);
            row1.Children.Add(timeTb);
            Grid.SetColumn(timeTb, 1);
            rightStack.Children.Add(row1);

            var row2 = new Grid { Margin = new Thickness(0, 4, 0, 0) };
            row2.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            row2.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            string preview = GroupChatJsonStr(room, "last_message_preview", "");
            string previewClean = preview.Replace("\r", " ").Replace("\n", " ").Trim();
            if (previewClean.Length > 24) previewClean = previewClean.Substring(0, 24) + "…";
            if (string.IsNullOrEmpty(previewClean)) previewClean = UiFmt("gc.room_list_sub_fmt", "共 {0} 人 · 在线 {1}", mc, oc);
            var prevTb = GcInlineText(previewClean, 11, GcBrush("#6B7280"), FontWeights.Normal);
            prevTb.TextTrimming = TextTrimming.CharacterEllipsis;
            row2.Children.Add(prevTb);

            if (unread > 0)
            {
                string badgeText = unread > 99 ? "99+" : unread.ToString(CultureInfo.InvariantCulture);
                var badge = new Border
                {
                    Background = GcBrush("#EF4444"),
                    CornerRadius = GcCorners(8),
                    MinWidth = 17,
                    Padding = new Thickness(4, 0, 4, 0),
                    Margin = new Thickness(4, 0, 0, 0),
                    HorizontalAlignment = HorizontalAlignment.Right,
                    VerticalAlignment = VerticalAlignment.Center
                };
                var bt = GcInlineText(badgeText, 10, Brushes.White, FontWeights.Bold);
                bt.HorizontalAlignment = HorizontalAlignment.Center;
                badge.Child = bt;
                row2.Children.Add(badge);
                Grid.SetColumn(badge, 1);
            }
            else
            {
                var ocTb = GcInlineText(oc.ToString(CultureInfo.InvariantCulture) + "/" + mc.ToString(CultureInfo.InvariantCulture), 10, GcBrush("#9CA3AF"), FontWeights.Normal);
                row2.Children.Add(ocTb);
                Grid.SetColumn(ocTb, 1);
            }
            rightStack.Children.Add(row2);
            rootGrid.Children.Add(rightStack);
            Grid.SetColumn(rightStack, 1);
            return rootGrid;
        }

        private static string FormatGroupChatListTime(double ts)
        {
            if (ts <= 0) return "";
            try
            {
                var dt = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(ts).ToLocalTime();
                var now = DateTime.Now;
                if (dt.Date == now.Date) return dt.ToString("HH:mm", CultureInfo.InvariantCulture);
                if (dt.Date == now.Date.AddDays(-1)) return UiStr("gc.yesterday", "昨天");
                return dt.ToString("MM-dd", CultureInfo.InvariantCulture);
            }
            catch { return ""; }
        }

        private static string FormatGroupChatTime(double ts)
        {
            if (ts <= 0) return "";
            try { return new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(ts).ToLocalTime().ToString("HH:mm", CultureInfo.InvariantCulture); }
            catch { return ""; }
        }

        private void SaveCurrentGroupChatDraft(string rid)
        {
            if (string.IsNullOrEmpty(rid)) return;
            var d = new GroupChatDraftState
            {
                Text = roomInputText != null ? (roomInputText.Text ?? "") : "",
                Version = roomCurrentDraftVersion,
                TextVersion = roomCurrentTextDraftVersion,
                TargetVersion = roomCurrentTargetDraftVersion,
                PendingFiles = new List<Dictionary<string, object>>(roomPendingFiles),
                ForcedTargets = new List<string>(roomForcedTargetKeys)
            };
            roomDraftsByRoomId[rid] = d;
        }

        private void RestoreGroupChatDraft(string rid)
        {
            GroupChatDraftState d = null;
            if (!string.IsNullOrEmpty(rid))
                roomDraftsByRoomId.TryGetValue(rid, out d);
            roomRestoringDraft = true;
            try
            {
                roomPendingFiles.Clear();
                roomForcedTargetKeys.Clear();
                if (d != null)
                {
                    roomCurrentDraftVersion = d.Version;
                    roomCurrentTextDraftVersion = d.TextVersion;
                    roomCurrentTargetDraftVersion = d.TargetVersion;
                    if (roomInputText != null) roomInputText.Text = d.Text ?? "";
                    if (d.PendingFiles != null) roomPendingFiles.AddRange(d.PendingFiles);
                    if (d.ForcedTargets != null) roomForcedTargetKeys.AddRange(d.ForcedTargets);
                }
                else
                {
                    roomCurrentDraftVersion = 0;
                    roomCurrentTextDraftVersion = 0;
                    roomCurrentTargetDraftVersion = 0;
                    if (roomInputText != null) roomInputText.Text = "";
                }
            }
            finally
            {
                roomRestoringDraft = false;
            }
            RenderGroupChatPendingFiles();
            UpdateGroupChatTargetScopeLabel();
            UpdateGroupChatInputHintAndSendState();
        }

        private static bool StringListsEqualOrdinal(List<string> a, List<string> b)
        {
            if (a == null && b == null) return true;
            if (a == null || b == null || a.Count != b.Count) return false;
            for (int i = 0; i < a.Count; i++)
                if (!string.Equals(a[i], b[i], StringComparison.Ordinal)) return false;
            return true;
        }

        private static void PruneSubmittedGroupChatDraft(
            ref string draftText,
            List<Dictionary<string, object>> pendingFiles,
            List<string> forcedTargets,
            string submittedRawText,
            HashSet<string> submittedFileIds,
            List<string> submittedForcedTargets,
            long currentTextVersion,
            long submittedTextVersion,
            long currentTargetVersion,
            long submittedTargetVersion)
        {
            // R3-I03: only clear text/targets if the draft version is unchanged since submit.
            // Deleting and re-typing identical text (or clearing and re-selecting identical targets)
            // increments the version and must NEVER be wiped by the earlier response.
            if (currentTextVersion == submittedTextVersion &&
                string.Equals(draftText ?? "", submittedRawText ?? "", StringComparison.Ordinal))
            {
                draftText = "";
            }
            if (pendingFiles != null && submittedFileIds != null && submittedFileIds.Count > 0)
            {
                for (int i = pendingFiles.Count - 1; i >= 0; i--)
                {
                    var pf = pendingFiles[i];
                    if (pf == null || GroupChatJsonBool(pf, "uploading", false)) continue;
                    string fid = GroupChatJsonStr(pf, "file_id", "");
                    if (!string.IsNullOrEmpty(fid) && submittedFileIds.Contains(fid))
                        pendingFiles.RemoveAt(i);
                }
            }
            if (forcedTargets != null &&
                currentTargetVersion == submittedTargetVersion &&
                StringListsEqualOrdinal(forcedTargets, submittedForcedTargets))
            {
                forcedTargets.Clear();
            }
        }

        private void MarkGroupChatReadUpToRendered(string rid, long renderedMaxSeq)
        {
            if (string.IsNullOrEmpty(rid) || renderedMaxSeq <= 0) return;
            if (!string.Equals(currentRoomId, rid, StringComparison.Ordinal)) return;
            long lastMarked = 0;
            roomLastMarkedReadSeq.TryGetValue(rid, out lastMarked);
            long pendingMarked = 0;
            roomPendingMarkReadSeq.TryGetValue(rid, out pendingMarked);
            if (renderedMaxSeq <= lastMarked || renderedMaxSeq <= pendingMarked) return;

            roomPendingMarkReadSeq[rid] = renderedMaxSeq;
            string capturedRid = rid;
            long seqToMark = renderedMaxSeq;
            Task.Run(delegate
            {
                Dictionary<string, object> markResp = null;
                bool okMark = PostGroupChatRoute("room/mark-read", new Dictionary<string, object> { { "room_id", capturedRid }, { "up_to_seq", seqToMark } }, out markResp);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    long curPending = 0;
                    if (roomPendingMarkReadSeq.TryGetValue(capturedRid, out curPending) && curPending == seqToMark)
                        roomPendingMarkReadSeq.Remove(capturedRid);
                    if (okMark)
                    {
                        long curLast = 0;
                        roomLastMarkedReadSeq.TryGetValue(capturedRid, out curLast);
                        if (seqToMark > curLast) roomLastMarkedReadSeq[capturedRid] = seqToMark;
                    }
                }));
            });
        }

        private void SwitchGroupChatRoom(string targetRid, bool alreadyRenderingList)
        {
            string oldRid = currentRoomId ?? "";
            string nextRid = targetRid ?? "";
            if (!string.IsNullOrEmpty(oldRid) && !string.Equals(oldRid, nextRid, StringComparison.Ordinal))
            {
                SaveCurrentGroupChatDraft(oldRid);
            }
            currentRoomId = nextRid;
            if (string.IsNullOrEmpty(nextRid))
            {
                if (!string.IsNullOrEmpty(oldRid))
                {
                    roomDraftsByRoomId.Remove(oldRid);
                    roomLastMarkedReadSeq.Remove(oldRid);
                    roomPendingMarkReadSeq.Remove(oldRid);
                }
                roomCurrentMembers.Clear();
                if (roomMessagesBySeq != null) roomMessagesBySeq.Clear();
                if (roomBubbleByMessageId != null) roomBubbleByMessageId.Clear();
                if (roomMessagesStack != null) roomMessagesStack.Children.Clear();
                roomMinLoadedSeq = 0;
                roomMaxLoadedSeq = 0;
                roomHasMoreEarlier = false;
                roomNewWhileAwayCount = 0;
                RestoreGroupChatDraft("");
                UpdateGroupChatNewMessagesPill();
                UpdateGroupChatEmptyAndContentVisibility();
                return;
            }
            RestoreGroupChatDraft(nextRid);
            roomDiagShowLegacy = false;
            SetQuotaOverviewVisible(false);
            ShowGroupChatInputError(null);
            if (!alreadyRenderingList) RenderGroupChatRoomListItems(false);
            SyncGroupChatMountVisibility();
            LoadGroupChatRoomInitial(nextRid);
        }

        private void OpenGroupChatRoom(string rid)
        {
            if (string.IsNullOrEmpty(rid)) return;
            SwitchGroupChatRoom(rid, false);
            if (roomInputText != null) roomInputText.Focus();
        }

        private void LoadGroupChatRoomInitial(string rid)
        {
            roomMessagesBySeq.Clear();
            roomBubbleByMessageId.Clear();
            roomMessagesStack.Children.Clear();
            roomMinLoadedSeq = 0;
            roomMaxLoadedSeq = 0;
            roomHasMoreEarlier = false;
            roomNewWhileAwayCount = 0;
            UpdateGroupChatNewMessagesPill();
            UpdateGroupChatEmptyAndContentVisibility();

            Task.Run(delegate
            {
                var body = new Dictionary<string, object> { { "room_id", rid }, { "limit", GcPageSize } };
                Dictionary<string, object> msgResp = null;
                Dictionary<string, object> memResp = null;
                bool okMsg = PostGroupChatRoute("room/messages", body, out msgResp);
                bool okMem = PostGroupChatRoute("room/members", new Dictionary<string, object> { { "room_id", rid } }, out memResp);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    try
                    {
                        if (!string.Equals(currentRoomId, rid, StringComparison.Ordinal)) return;
                        if (okMsg && msgResp != null)
                        {
                            roomLastKnownTitle = GroupChatJsonStr(msgResp, "title", roomLastKnownTitle);
                            var msgs = GroupChatJsonDictList(msgResp, "messages");
                            roomHasMoreEarlier = GroupChatJsonBool(msgResp, "has_more", msgs.Count >= GcPageSize);
                            RenderGroupChatFullMessages(msgs, true);
                            // I14/I05: mark read ONLY after messages render successfully, using actual max rendered seq.
                            MarkGroupChatReadUpToRendered(rid, roomMaxLoadedSeq);
                        }
                        if (okMem && memResp != null)
                        {
                            ApplyGroupChatMembers(GroupChatJsonDictList(memResp, "members"));
                        }
                    }
                    catch { }
                }));
            });
        }

        private void UpdateGroupChatHeaderSummary(Dictionary<string, object> room)
        {
            if (roomHeaderTitleText == null) return;
            roomLastKnownTitle = GroupChatJsonStr(room, "title", roomLastKnownTitle);
            roomHeaderTitleText.Text = roomLastKnownTitle;
            int mc = (int)GroupChatJsonNum(room, "member_count", roomCurrentMembers.Count);
            int oc = (int)GroupChatJsonNum(room, "online_count", 0);
            roomHeaderSubText.Text = UiFmt("gc.header_sub_fmt", "{0} 位成员 · {1} 个在线", mc, oc);
            bool paused = GroupChatJsonBool(room, "paused", false);
            roomPausedBadge.Visibility = paused ? Visibility.Visible : Visibility.Collapsed;
            RefreshGroupChatRemoteDrawerState(room);
        }

        private void RefreshGroupChatRemoteDrawerState(Dictionary<string, object> room)
        {
            if (roomDrawerRemoteStateText == null) return;
            bool allow = GroupChatJsonBool(room, "allow_remote_members", false);
            roomDrawerRemoteStateText.Text = allow
                ? UiStr("gc.drawer_remote_on", "本群远程准入：已开启（点击右侧切换）")
                : UiStr("gc.drawer_remote_off", "本群远程准入：关闭（点击开启）");
            roomDrawerRemoteStateText.Cursor = Cursors.Hand;
            roomDrawerRemoteStateText.ToolTip = UiStr("gc.drawer_remote_tip", "点击切换远程成员准入（开启需确认内容出境说明）");
        }

        private void ApplyGroupChatMembers(List<Dictionary<string, object>> members)
        {
            roomCurrentMembers = new List<Dictionary<string, object>>();
            roomKindIndexMap = new Dictionary<string, int>(StringComparer.Ordinal);
            roomKindTotalMap = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);

            var byKind = new Dictionary<string, List<Dictionary<string, object>>>(StringComparer.OrdinalIgnoreCase);
            int onlineCnt = 0, busyCnt = 0, offlineCnt = 0, activeCount = 0;
            foreach (var m in members)
            {
                if (!GroupChatJsonBool(m, "active", true)) continue;
                activeCount++;
                roomCurrentMembers.Add(m);
                string mk = GroupChatJsonStr(m, "member_key", "");
                string alias = GroupChatJsonStr(m, "alias", mk);
                string mkind = GroupChatJsonStr(m, "member_kind", "");
                string kind = ResolveGroupChatMemberKind(mk, alias, mkind);
                if (!byKind.ContainsKey(kind)) byKind[kind] = new List<Dictionary<string, object>>();
                byKind[kind].Add(m);

                string ps = GroupChatJsonStr(m, "presence_state", "offline");
                if (ps == "online") onlineCnt++;
                else if (ps == "busy") busyCnt++;
                else offlineCnt++;
            }
            foreach (var kv in byKind)
            {
                kv.Value.Sort(delegate(Dictionary<string, object> a, Dictionary<string, object> b)
                {
                    return string.CompareOrdinal(GroupChatJsonStr(a, "member_key", ""), GroupChatJsonStr(b, "member_key", ""));
                });
                int idx = 1;
                foreach (var m in kv.Value)
                {
                    string mk = GroupChatJsonStr(m, "member_key", "");
                    roomKindIndexMap[mk] = idx++;
                }
                roomKindTotalMap[kv.Key] = kv.Value.Count;
            }

            // 头部成员紧凑圆环 / 同 Agent 叠加头像。
            if (roomHeaderMembersPanel != null)
                RenderGroupChatHeaderMembers();

            // 头部计数与底部状态栏。
            if (roomHeaderSubText != null) roomHeaderSubText.Text = UiFmt("gc.header_sub_fmt", "{0} 位成员 · {1} 个在线", activeCount, onlineCnt);
            if (roomStatusBarText != null)
                roomStatusBarText.Text = UiFmt("gc.status_bar_fmt", "在线 {0}  ·  忙碌 {1}  ·  离线 {2}    |    群聊 {3} 成员", onlineCnt, busyCnt, offlineCnt, activeCount);
            if (roomDrawerTitleText != null)
                roomDrawerTitleText.Text = UiFmt("gc.drawer_members_fmt", "群成员 ({0})", activeCount);

            RenderGroupChatDrawerMembers();
            UpdateGroupChatTargetScopeLabel();
            if (!string.IsNullOrEmpty(currentRoomId)) RefreshGroupChatRoomListKeepBadge();
        }

        private void RefreshGroupChatRoomListKeepBadge()
        {
            // 轻量后台刷 room/list 但保留当前会话未读已清除显示。
            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/list", new Dictionary<string, object>(), out resp);
                if (!ok || resp == null || window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    try
                    {
                        var fresh = GroupChatJsonDictList(resp, "rooms");
                        foreach (var r in fresh)
                            if (string.Equals(GroupChatJsonStr(r, "room_id", ""), currentRoomId, StringComparison.Ordinal))
                                r["unread_for_user"] = 0;
                        roomAllRooms.Clear();
                        roomAllRooms.AddRange(fresh);
                        RenderGroupChatRoomListItems(false);
                    }
                    catch { }
                }));
            });
        }

        private void RenderGroupChatHeaderMembers()
        {
            if (roomHeaderMembersPanel == null) return;
            roomHeaderMembersPanel.Children.Clear();
            if (roomCurrentMembers == null || roomCurrentMembers.Count == 0) return;

            var order = new List<string>();
            var groups = new Dictionary<string, List<Dictionary<string, object>>>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < roomCurrentMembers.Count; i++)
            {
                var m = roomCurrentMembers[i];
                if (m == null) continue;
                string mk = GroupChatJsonStr(m, "member_key", "");
                string alias = GroupChatJsonStr(m, "alias", mk);
                string mkind = GroupChatJsonStr(m, "member_kind", "");
                string kind = ResolveGroupChatMemberKind(mk, alias, mkind);
                List<Dictionary<string, object>> list;
                if (!groups.TryGetValue(kind, out list))
                {
                    list = new List<Dictionary<string, object>>();
                    groups[kind] = list;
                    order.Add(kind);
                }
                list.Add(m);
            }

            for (int i = 0; i < order.Count; i++)
            {
                string kind = order[i];
                var grp = groups[kind];
                if (grp.Count == 1)
                    roomHeaderMembersPanel.Children.Add(BuildHeaderSingleMemberRing(grp[0], kind));
                else
                    roomHeaderMembersPanel.Children.Add(BuildHeaderStackedGroup(kind, grp));
            }
        }

        private static System.Windows.Shapes.Path BuildQuotaArcPath(double size, double stroke, double pct, string colorHex)
        {
            double clamped = Math.Max(0.0, Math.Min(100.0, pct));
            double r = (size - stroke) / 2.0;
            double cx = size / 2.0;
            double cy = size / 2.0;
            var path = new System.Windows.Shapes.Path
            {
                Stroke = GcBrush(colorHex),
                StrokeThickness = stroke,
                StrokeStartLineCap = PenLineCap.Round,
                StrokeEndLineCap = PenLineCap.Round,
                Width = size,
                Height = size,
                IsHitTestVisible = false
            };
            if (clamped <= 0.1) return path;
            if (clamped >= 99.9)
            {
                var el = new EllipseGeometry(new Point(cx, cy), r, r);
                path.Data = el;
                return path;
            }
            double angleRad = (clamped / 100.0) * Math.PI * 2.0;
            double startX = cx;
            double startY = cy - r;
            double endX = cx + r * Math.Sin(angleRad);
            double endY = cy - r * Math.Cos(angleRad);
            var seg = new ArcSegment(
                new Point(endX, endY),
                new Size(r, r),
                0.0,
                clamped > 50.0,
                SweepDirection.Clockwise,
                true);
            var fig = new PathFigure { StartPoint = new Point(startX, startY), IsClosed = false };
            fig.Segments.Add(seg);
            var geo = new PathGeometry();
            geo.Figures.Add(fig);
            path.Data = geo;
            return path;
        }

        private UIElement BuildHeaderSingleMemberRing(Dictionary<string, object> m, string kind)
        {
            string mk = GroupChatJsonStr(m, "member_key", "");
            string alias = GroupChatJsonStr(m, "alias", mk);
            string mkind = GroupChatJsonStr(m, "member_kind", "");
            string ps = GroupChatJsonStr(m, "presence_state", "offline");
            bool isRemote = mkind == "remote" || mkind == "remote_agent";

            double? pct;
            string badgeText;
            string ringColor;
            string tipDetail;
            TryGetMemberQuotaRingInfo(mk, isRemote, out pct, out badgeText, out ringColor, out tipDetail);

            double size = 38.0;
            var host = new Grid
            {
                Width = size,
                Height = size,
                Margin = new Thickness(0, 0, 8, 0),
                VerticalAlignment = VerticalAlignment.Center,
                Cursor = Cursors.Hand,
                Tag = "gc_header_member:" + mk,
                Background = Brushes.Transparent,
                ToolTip = alias + " · " + ps + " · " + badgeText + (string.IsNullOrEmpty(tipDetail) ? "" : ("\n" + tipDetail))
            };

            // 背景轨道圆环 + 剩余额度进度圆弧
            host.Children.Add(new System.Windows.Shapes.Ellipse
            {
                Width = size,
                Height = size,
                Stroke = GcBrush("#E5E7EB"),
                StrokeThickness = 2.6,
                IsHitTestVisible = false
            });
            if (pct.HasValue)
            {
                host.Children.Add(BuildQuotaArcPath(size, 2.6, pct.Value, ringColor));
            }
            else if (!isRemote)
            {
                host.Children.Add(new System.Windows.Shapes.Ellipse
                {
                    Width = size,
                    Height = size,
                    Stroke = GcBrush("#CBD5E1"),
                    StrokeThickness = 2.2,
                    StrokeDashArray = new DoubleCollection { 2.0, 2.0 },
                    IsHitTestVisible = false
                });
            }

            // 居中圆形品牌图标
            var av = new Border
            {
                Width = 26,
                Height = 26,
                CornerRadius = new CornerRadius(13),
                Background = Brushes.White,
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center,
                ClipToBounds = true
            };
            av.Clip = new EllipseGeometry(new Point(13, 13), 13, 13);
            var img = new Image
            {
                Source = GetAgentBrandIcon(kind),
                Width = 24,
                Height = 24,
                Stretch = Stretch.UniformToFill,
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };
            RenderOptions.SetBitmapScalingMode(img, BitmapScalingMode.HighQuality);
            av.Child = img;
            host.Children.Add(av);

            // 右下角在线状态圆点
            host.Children.Add(new System.Windows.Shapes.Ellipse
            {
                Width = 9,
                Height = 9,
                Fill = GroupChatStatusColor(ps),
                Stroke = Brushes.White,
                StrokeThickness = 1.5,
                HorizontalAlignment = HorizontalAlignment.Right,
                VerticalAlignment = VerticalAlignment.Bottom,
                Margin = new Thickness(0, 0, 1, 1)
            });

            string capAlias = alias;
            string capPs = ps;
            string capBadge = badgeText;
            host.MouseLeftButtonUp += delegate(object s, MouseButtonEventArgs e)
            {
                e.Handled = true;
                var cm = new ContextMenu();
                cm.Items.Add(new MenuItem
                {
                    Header = capAlias + " · " + capPs + " · " + UiStr("quota.remaining_label", "额度") + ": " + capBadge,
                    IsEnabled = false
                });
                if (!isRemote)
                {
                    var qItem = new MenuItem { Header = UiStr("quota.open_overview", "打开额度总览") };
                    qItem.Click += delegate { NavigateUnifiedRoute("Quota", null); };
                    cm.Items.Add(qItem);
                }
                cm.PlacementTarget = host;
                cm.Placement = PlacementMode.Bottom;
                cm.IsOpen = true;
            };
            return host;
        }

        private UIElement BuildHeaderStackedGroup(string kind, List<Dictionary<string, object>> grp)
        {
            var outer = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                Margin = new Thickness(0, 0, 8, 0),
                VerticalAlignment = VerticalAlignment.Center,
                Cursor = Cursors.Hand,
                Tag = "gc_header_stack:" + kind,
                Background = Brushes.Transparent,
                ToolTip = string.Format(CultureInfo.InvariantCulture, "{0} ×{1}（点击查看各实例与额度）", kind, grp.Count)
            };

            var stackGrid = new Grid { Height = 36, VerticalAlignment = VerticalAlignment.Center };
            int show = Math.Min(3, grp.Count);
            double totalW = 32.0 + (show - 1) * 18.0;
            stackGrid.Width = totalW + 8.0;
            for (int i = 0; i < show; i++)
            {
                var av = new Border
                {
                    Width = 32,
                    Height = 32,
                    CornerRadius = new CornerRadius(16),
                    Background = Brushes.White,
                    BorderBrush = Brushes.White,
                    BorderThickness = new Thickness(2),
                    HorizontalAlignment = HorizontalAlignment.Left,
                    VerticalAlignment = VerticalAlignment.Center,
                    Margin = new Thickness(i * 18.0, 0, 0, 0),
                    ClipToBounds = true
                };
                var imgHost = new Grid { Width = 28, Height = 28, Clip = new EllipseGeometry(new Point(14, 14), 14, 14) };
                var img = new Image
                {
                    Source = GetAgentBrandIcon(kind),
                    Width = 28,
                    Height = 28,
                    Stretch = Stretch.UniformToFill
                };
                RenderOptions.SetBitmapScalingMode(img, BitmapScalingMode.HighQuality);
                imgHost.Children.Add(img);
                av.Child = imgHost;
                Panel.SetZIndex(av, show - i);
                stackGrid.Children.Add(av);
            }

            var cntBadge = new Border
            {
                Background = GcBrush("#1F2937"),
                BorderBrush = Brushes.White,
                BorderThickness = new Thickness(1.5),
                CornerRadius = new CornerRadius(8),
                Padding = new Thickness(4, 0, 4, 0),
                HorizontalAlignment = HorizontalAlignment.Right,
                VerticalAlignment = VerticalAlignment.Bottom,
                Margin = new Thickness(0, 0, 0, 1)
            };
            cntBadge.Child = GcInlineText("×" + grp.Count.ToString(CultureInfo.InvariantCulture), 9.5, Brushes.White, FontWeights.Bold);
            Panel.SetZIndex(cntBadge, 20);
            stackGrid.Children.Add(cntBadge);
            outer.Children.Add(stackGrid);

            List<Dictionary<string, object>> capGrp = new List<Dictionary<string, object>>(grp);
            outer.MouseLeftButtonUp += delegate(object s, MouseButtonEventArgs e)
            {
                e.Handled = true;
                var cm = new ContextMenu();
                for (int i = 0; i < capGrp.Count; i++)
                {
                    var gm = capGrp[i];
                    string gmk = GroupChatJsonStr(gm, "member_key", "");
                    string gal = GroupChatJsonStr(gm, "alias", gmk);
                    string gps = GroupChatJsonStr(gm, "presence_state", "offline");
                    string gmkind = GroupChatJsonStr(gm, "member_kind", "");
                    bool gisRemote = gmkind == "remote" || gmkind == "remote_agent";
                    double? gpct;
                    string gbadge;
                    string gring;
                    string gtip;
                    TryGetMemberQuotaRingInfo(gmk, gisRemote, out gpct, out gbadge, out gring, out gtip);
                    cm.Items.Add(new MenuItem
                    {
                        Header = gal + " · " + gps + " · " + gbadge,
                        IsEnabled = false
                    });
                }
                cm.Items.Add(new Separator());
                var qItem = new MenuItem { Header = UiStr("quota.open_overview", "打开额度总览") };
                qItem.Click += delegate { NavigateUnifiedRoute("Quota", null); };
                cm.Items.Add(qItem);
                cm.PlacementTarget = outer;
                cm.Placement = PlacementMode.Bottom;
                cm.IsOpen = true;
            };
            return outer;
        }

        private UIElement BuildGroupChatMemberCapsule(Dictionary<string, object> m)
        {
            string mk = GroupChatJsonStr(m, "member_key", "");
            string alias = GroupChatJsonStr(m, "alias", mk);
            string mkind = GroupChatJsonStr(m, "member_kind", "");
            string kind = ResolveGroupChatMemberKind(mk, alias, mkind);
            string ps = GroupChatJsonStr(m, "presence_state", "offline");
            string transport = GroupChatJsonStr(m, "transport_kind", "");
            bool isRemote = mkind == "remote" || mkind == "remote_agent";
            int idx = roomKindIndexMap.ContainsKey(mk) ? roomKindIndexMap[mk] : 1;
            int tot = roomKindTotalMap.ContainsKey(kind) ? roomKindTotalMap[kind] : 1;

            var outer = new Border
            {
                Background = GcBrush("#F3F4F6"),
                CornerRadius = GcCorners(14),
                Padding = new Thickness(8, 4, 10, 4),
                Margin = new Thickness(0, 0, 6, 0),
                MinHeight = 34,
                VerticalAlignment = VerticalAlignment.Center,
                ToolTip = alias + " (" + (isRemote ? UiStr("gc.kind_remote_cloud", "远程云端成员") : UiStr("gc.kind_local_instance", "本地实例/成员"))
                    + ")  " + UiStr("gc.transport_label", "传输") + ": " + (string.IsNullOrEmpty(transport) ? UiStr("gc.unreported", "未上报") : transport) + "\n" + G.QuotaPlaceholderTip
            };
            var row = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            row.Children.Add(BuildGroupChatBrandAvatar(kind, 26, tot > 1, idx, GroupChatStatusColor(ps), false));
            row.Children.Add(new System.Windows.Controls.Border { Width = 5, Background = Brushes.Transparent });

            string shortAlias = alias.Length > 10 ? alias.Substring(0, 9) + "…" : alias;
            var nameTb = GcInlineText(shortAlias, 12, GcBrush("#1F2937"), FontWeights.SemiBold);
            nameTb.Margin = new Thickness(4, 0, 0, 0);
            row.Children.Add(nameTb);

            if (isRemote)
            {
                var cloudTag = new Border
                {
                    Background = GcBrush("#E0E7FF"),
                    CornerRadius = GcCorners(5),
                    Padding = new Thickness(4, 0, 4, 0),
                    Margin = new Thickness(5, 0, 0, 0)
                };
                cloudTag.Child = GcInlineText(G.CloudShortTag, 9.5, GcBrush("#4338CA"), FontWeights.SemiBold);
                row.Children.Add(cloudTag);
            }

            var quotaTb = GcInlineText(G.QuotaPlaceholder, 11, GcBrush("#6B7280"), FontWeights.Normal);
            quotaTb.Margin = new Thickness(6, 0, 0, 0);
            quotaTb.ToolTip = G.QuotaPlaceholderTip;
            row.Children.Add(quotaTb);

            outer.Child = row;
            ApplyQuotaToMemberCapsule(outer, quotaTb, mk, kind, isRemote, alias, transport);
            return outer;
        }

        private static Brush GroupChatStatusColor(string ps)
        {
            if (ps == "online") return GcBrush("#22C55E");
            if (ps == "busy") return GcBrush("#F97316");
            if (ps == "idle") return GcBrush("#EAB308");
            return GcBrush("#9CA3AF");
        }

        private static string ResolveGroupChatMemberKind(string memberKey, string alias, string memberKind)
        {
            if (!string.IsNullOrEmpty(memberKey) && memberKey.StartsWith("inst:", StringComparison.Ordinal))
            {
                string rest = memberKey.Substring(5);
                int colon = rest.IndexOf(':');
                if (colon > 0) return rest.Substring(0, colon);
            }
            string al = (alias ?? "").ToLowerInvariant();
            if (al.Contains("gemini")) return memberKind == "remote" ? "gemini-web" : "gemini";
            if (al.Contains("claude")) return memberKind == "remote" ? "claude-web" : "claude-code";
            if (al.Contains("codex")) return "codex";
            if (al.Contains("antigravity") || al.StartsWith("ag ") || al.StartsWith("ag-") || al.StartsWith("ag_") || al == "ag" || al.Contains("agy")) return "antigravity";
            if (al.Contains("cursor")) return "cursor";
            if (al.Contains("windsurf")) return "windsurf";
            if (al.Contains("trae")) return "trae";
            if (al.Contains("muse")) return "muse-web";
            if (memberKind == "remote") return "muse-web";
            return "ocu";
        }

        // ==================================================================
        // 品牌图标提取（品牌头像 + 同类型数字角标；不用字母头像，不落盘）
        // ==================================================================

        private static ImageSource LoadEmbeddedBrandPng(string key)
        {
            try
            {
                string resName = "OpenComputerUseDesktop.assets." + key + ".png";
                using (var rs = Assembly.GetExecutingAssembly().GetManifestResourceStream(resName))
                {
                    if (rs != null)
                    {
                        var frame = BitmapFrame.Create(rs, BitmapCreateOptions.PreservePixelFormat, BitmapCacheOption.OnLoad);
                        frame.Freeze();
                        return frame;
                    }
                }
            }
            catch { }
            return null;
        }

        private static ImageSource GetAgentBrandIcon(string kind)
        {
            string key = string.IsNullOrEmpty(kind) ? "ocu" : kind.Trim().ToLowerInvariant();
            if (key == "gemini-web") key = "gemini";
            else if (key == "muse-web") key = "muse";
            lock (roomBrandIconLock)
            {
                ImageSource cached;
                if (roomBrandIconCache.TryGetValue(key, out cached) && cached != null) return cached;
            }

            ImageSource result = null;
            bool preferEmbedded = (key == "gemini" || key == "claude-web" || key == "muse" || key == "codex");
            if (preferEmbedded)
            {
                result = LoadEmbeddedBrandPng(key);
            }

            // For local desktop apps/IDEs, prefer the real installed official app icon (.ico / .exe).
            if (result == null && key != "ocu")
            {
                try
                {
                    var candidates = CollectGroupChatBrandExeCandidates(key);
                    foreach (string p in candidates)
                    {
                        if (string.IsNullOrEmpty(p) || !File.Exists(p)) continue;
                        result = TryExtractGroupChatIconFromExe(p);
                        if (result != null) break;
                    }
                }
                catch { }
            }

            // Fallback to the app's own dedicated embedded PNG (never the OCU green icon).
            if (result == null && !preferEmbedded && key != "ocu")
            {
                result = LoadEmbeddedBrandPng(key);
            }

            if (result == null)
            {
                // 仅 "ocu" 或真正未知的占位类型回退 OCU 自身图标。
                try
                {
                    lock (roomBrandIconLock)
                    {
                        ImageSource fb;
                        if (!roomBrandIconCache.TryGetValue("__ocu_fallback__", out fb) || fb == null)
                        {
                            fb = null;
                            string selfExe = Assembly.GetExecutingAssembly().Location;
                            if (!string.IsNullOrEmpty(selfExe) && File.Exists(selfExe))
                                fb = TryExtractGroupChatIconFromExe(selfExe);
                            if (fb == null)
                            {
                                using (var s = Assembly.GetExecutingAssembly().GetManifestResourceStream("OpenComputerUseDesktop.App.ico"))
                                {
                                    if (s != null)
                                    {
                                        var bmp = BitmapFrame.Create(s, BitmapCreateOptions.PreservePixelFormat, BitmapCacheOption.OnLoad);
                                        bmp.Freeze();
                                        fb = bmp;
                                    }
                                }
                            }
                            if (fb != null) roomBrandIconCache["__ocu_fallback__"] = fb;
                        }
                        result = fb;
                    }
                }
                catch { }
            }

            if (result == null)
            {
                try
                {
                    using (var ms = new MemoryStream())
                    {
                        var pen = new System.Drawing.Pen(System.Drawing.Color.FromArgb(79, 107, 255), 2);
                        using (var bmp = new System.Drawing.Bitmap(32, 32, System.Drawing.Imaging.PixelFormat.Format32bppArgb))
                        using (var g = System.Drawing.Graphics.FromImage(bmp))
                        {
                            g.Clear(System.Drawing.Color.FromArgb(238, 242, 255));
                            using (var brush = new System.Drawing.SolidBrush(System.Drawing.Color.FromArgb(79, 107, 255)))
                                g.FillEllipse(brush, 7, 7, 18, 18);
                            bmp.Save(ms, System.Drawing.Imaging.ImageFormat.Png);
                        }
                        ms.Position = 0;
                        var frame = BitmapFrame.Create(ms, BitmapCreateOptions.PreservePixelFormat, BitmapCacheOption.OnLoad);
                        frame.Freeze();
                        result = frame;
                    }
                }
                catch { }
            }

            lock (roomBrandIconLock)
            {
                if (result != null) roomBrandIconCache[key] = result;
            }
            return result;
        }

        private static ImageSource TryExtractGroupChatIconFromExe(string exePath)
        {
            try
            {
                if (exePath.EndsWith(".ico", StringComparison.OrdinalIgnoreCase))
                {
                    using (var ico = new System.Drawing.Icon(exePath, 64, 64))
                    using (var bmp = ico.ToBitmap())
                    using (var ms = new MemoryStream())
                    {
                        bmp.Save(ms, System.Drawing.Imaging.ImageFormat.Png);
                        ms.Position = 0;
                        BitmapFrame frame = BitmapFrame.Create(ms, BitmapCreateOptions.PreservePixelFormat, BitmapCacheOption.OnLoad);
                        frame.Freeze();
                        return frame;
                    }
                }
                using (var icon = System.Drawing.Icon.ExtractAssociatedIcon(exePath))
                {
                    if (icon == null) return null;
                    using (var bmp = icon.ToBitmap())
                    using (var ms = new MemoryStream())
                    {
                        bmp.Save(ms, System.Drawing.Imaging.ImageFormat.Png);
                        ms.Position = 0;
                        BitmapFrame frame = BitmapFrame.Create(ms, BitmapCreateOptions.PreservePixelFormat, BitmapCacheOption.OnLoad);
                        frame.Freeze();
                        return frame;
                    }
                }
            }
            catch { return null; }
        }

        private static bool startMenuCacheLoaded;
        private static readonly object startMenuCacheLock = new object();
        private static List<KeyValuePair<string, string[]>> startMenuShortcutsCache = new List<KeyValuePair<string, string[]>>();

        private static void EnsureStartMenuShortcutsLoaded()
        {
            lock (startMenuCacheLock)
            {
                if (startMenuCacheLoaded) return;
                startMenuCacheLoaded = true;
                try
                {
                    Type shellType = Type.GetTypeFromProgID("WScript.Shell");
                    if (shellType == null) return;
                    object shell = Activator.CreateInstance(shellType);
                    string[] roots = new string[]
                    {
                        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "Microsoft", "Windows", "Start Menu", "Programs"),
                        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Microsoft", "Windows", "Start Menu", "Programs")
                    };
                    for (int r = 0; r < roots.Length; r++)
                    {
                        if (!Directory.Exists(roots[r])) continue;
                        string[] lnks;
                        try { lnks = Directory.GetFiles(roots[r], "*.lnk", SearchOption.AllDirectories); }
                        catch { continue; }
                        for (int i = 0; i < lnks.Length; i++)
                        {
                            try
                            {
                                string baseName = Path.GetFileNameWithoutExtension(lnks[i]).ToLowerInvariant();
                                object sc = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { lnks[i] });
                                if (sc == null) continue;
                                string iconLoc = Convert.ToString(sc.GetType().InvokeMember("IconLocation", BindingFlags.GetProperty, null, sc, null)) ?? "";
                                string target = Convert.ToString(sc.GetType().InvokeMember("TargetPath", BindingFlags.GetProperty, null, sc, null)) ?? "";
                                int comma = iconLoc.LastIndexOf(',');
                                if (comma > 0) iconLoc = iconLoc.Substring(0, comma);
                                iconLoc = iconLoc.Trim();
                                startMenuShortcutsCache.Add(new KeyValuePair<string, string[]>(baseName, new string[] { iconLoc, target }));
                            }
                            catch { }
                        }
                    }
                }
                catch { }
            }
        }

        private static void AddStartMenuIconCandidates(string[] exactNames, Action<string> add)
        {
            EnsureStartMenuShortcutsLoaded();
            lock (startMenuCacheLock)
            {
                for (int e = 0; e < exactNames.Length; e++)
                {
                    string want = exactNames[e].ToLowerInvariant();
                    for (int i = 0; i < startMenuShortcutsCache.Count; i++)
                    {
                        var kv = startMenuShortcutsCache[i];
                        if (string.Equals(kv.Key, want, StringComparison.Ordinal))
                        {
                            string iconPath = kv.Value[0];
                            string targetPath = kv.Value[1];
                            if (!string.IsNullOrEmpty(iconPath) && (iconPath.EndsWith(".ico", StringComparison.OrdinalIgnoreCase) || iconPath.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)))
                                add(iconPath);
                            if (!string.IsNullOrEmpty(targetPath) && targetPath.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) &&
                                targetPath.IndexOf("powershell.exe", StringComparison.OrdinalIgnoreCase) < 0 &&
                                targetPath.IndexOf("wscript.exe", StringComparison.OrdinalIgnoreCase) < 0 &&
                                targetPath.IndexOf("chrome_proxy.exe", StringComparison.OrdinalIgnoreCase) < 0)
                                add(targetPath);
                        }
                    }
                }
            }
        }

        private static List<string> CollectGroupChatBrandExeCandidates(string kind)
        {
            var list = new List<string>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            Action<string> add = delegate(string p) { if (!string.IsNullOrEmpty(p) && seen.Add(p)) list.Add(p); };

            string localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string roaming = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);

            string[] cmdNames = { kind };
            if (kind == "claude-code" || kind == "claude") cmdNames = new string[] { "claude" };
            else if (kind == "antigravity") cmdNames = new string[] { "antigravity", "agy" };
            else if (kind == "muse" || kind == "ocu" || kind == "gemini-web" || kind == "claude-web" || kind == "muse-web") cmdNames = new string[0];

            if (kind == "antigravity")
            {
                add(Path.Combine(localApp, "Programs", "antigravity", "Antigravity.exe"));
                add(Path.Combine(localApp, "Programs", "Antigravity IDE", "Antigravity IDE.exe"));
                add(Path.Combine(localApp, "Programs", "Antigravity", "Antigravity.exe"));
                AddStartMenuIconCandidates(new string[] { "antigravity", "antigravity ide" }, add);
            }
            else if (kind == "claude-code" || kind == "claude")
            {
                add(Path.Combine(home, ".local", "bin", "claude.exe"));
                add(Path.Combine(localApp, "Programs", "claude", "Claude.exe"));
                AddStartMenuIconCandidates(new string[] { "claude" }, add);
            }
            else if (kind == "codex")
            {
                // Prefer the official Codex/ChatGPT app icon over the bare CLI codex.exe generic icon.
                AddStartMenuIconCandidates(new string[] { "codex" }, add);
                add(Path.Combine(localApp, "Programs", "codex", "Codex.exe"));
                try
                {
                    string patchedRoot = Path.Combine(home, ".codex", "zh-cn-patched");
                    if (Directory.Exists(patchedRoot))
                    {
                        foreach (string ico in Directory.GetFiles(patchedRoot, "chatgpt-app*.ico", SearchOption.AllDirectories))
                            add(ico);
                    }
                }
                catch { }
                cmdNames = new string[0];
            }
            else if (kind == "cursor")
            {
                add(Path.Combine(localApp, "Programs", "cursor", "Cursor.exe"));
                add("D:\\cursor\\Cursor.exe");
                AddStartMenuIconCandidates(new string[] { "cursor" }, add);
            }
            else if (kind == "trae")
            {
                AddStartMenuIconCandidates(new string[] { "trae" }, add);
                add(Path.Combine(localApp, "Programs", "Trae", "Trae.exe"));
                add("E:\\Trae\\Trae.exe");
                cmdNames = new string[0];
            }
            else if (kind == "trae-cn")
            {
                AddStartMenuIconCandidates(new string[] { "trae cn", "traecode cn" }, add);
                add(Path.Combine(localApp, "Programs", "Trae CN", "Trae CN.exe"));
                add("E:\\Trae CN\\Trae CN.exe");
                cmdNames = new string[0];
            }
            else if (kind == "qoder")
            {
                AddStartMenuIconCandidates(new string[] { "qoder" }, add);
                add(Path.Combine(localApp, "Qoder", "Qoder Launcher", "Qoder Launcher.exe"));
                cmdNames = new string[0];
            }
            else if (kind == "qoder-cn")
            {
                AddStartMenuIconCandidates(new string[] { "qoder cn" }, add);
                add(Path.Combine(localApp, "Qoder CN", "Qoder CN Launcher", "Qoder CN Launcher.exe"));
                cmdNames = new string[0];
            }
            else if (kind == "opencode")
            {
                AddStartMenuIconCandidates(new string[] { "opencode" }, add);
                add(Path.Combine(localApp, "Programs", "@opencode-aidesktop", "OpenCode.exe"));
                cmdNames = new string[0];
            }
            else if (kind == "workbuddy")
            {
                AddStartMenuIconCandidates(new string[] { "workbuddy" }, add);
                add(Path.Combine(localApp, "Programs", "WorkBuddy", "WorkBuddy.exe"));
                cmdNames = new string[0];
            }
            else if (kind == "codebuddy")
            {
                AddStartMenuIconCandidates(new string[] { "codebuddy" }, add);
                add(Path.Combine(localApp, "Programs", "CodeBuddy", "CodeBuddy.exe"));
                cmdNames = new string[0];
            }
            else if (kind == "dsh")
            {
                AddStartMenuIconCandidates(new string[] { "deepseek harness", "deepseek-harness-desktop" }, add);
                add(Path.Combine(localApp, "Programs", "Deepseek-Harness-Desktop", "Deepseek-Harness-Desktop.exe"));
                cmdNames = new string[0];
            }
            else if (kind == "windsurf")
            {
                AddStartMenuIconCandidates(new string[] { "windsurf" }, add);
                add(Path.Combine(localApp, "Programs", "Windsurf", "Windsurf.exe"));
                cmdNames = new string[0];
            }

            foreach (string cmd in cmdNames)
            {
                foreach (string found in FindGroupChatCommandPaths(cmd))
                {
                    if (string.IsNullOrEmpty(found)) continue;
                    if (found.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
                    {
                        add(found);
                    }
                    else
                    {
                        // npm/cmd 启动器通常位于 bin 目录下：向上找应用主 exe。
                        try
                        {
                            var dir = new DirectoryInfo(found is string ? Path.GetDirectoryName(found) ?? found : "");
                            string baseExeName = cmd == "agy" ? "Antigravity.exe" : (char.ToUpperInvariant(cmd[0]) + cmd.Substring(1) + ".exe");
                            for (int up = 0; up < 5 && dir != null; up++)
                            {
                                string cand = Path.Combine(dir.FullName, baseExeName);
                                if (File.Exists(cand)) { add(cand); break; }
                                if (dir.Name.Equals("Programs", StringComparison.OrdinalIgnoreCase)) break;
                                dir = dir.Parent;
                            }
                        }
                        catch { }
                    }
                }
            }
            return list;
        }

        private static List<string> FindGroupChatCommandPaths(string commandName)
        {
            var res = new List<string>();
            Process proc = null;
            try
            {
                var psi = new ProcessStartInfo("where.exe", commandName)
                {
                    UseShellExecute = false,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    CreateNoWindow = true
                };
                proc = Process.Start(psi);
                if (proc == null) return res;
                // O03: read stdout asynchronously before WaitForExit so ReadToEnd never bypasses timeout.
                var lines = new List<string>();
                var linesLock = new object();
                proc.OutputDataReceived += delegate(object senderObj, DataReceivedEventArgs ev)
                {
                    if (ev != null && !string.IsNullOrEmpty(ev.Data))
                    {
                        string t = ev.Data.Trim();
                        if (t.Length > 0) { lock (linesLock) lines.Add(t); }
                    }
                };
                proc.BeginOutputReadLine();
                if (!proc.WaitForExit(700))
                {
                    try { proc.Kill(); } catch { }
                    return res;
                }
                proc.WaitForExit();
                lock (linesLock) res.AddRange(lines);
            }
            catch { }
            finally
            {
                try { if (proc != null) proc.Dispose(); } catch { }
            }
            return res;
        }

        private static void FindFirstGroupChatExe(string rootDir, string exeFileName, int maxDepth, int maxDirs, List<string> output)
        {
            try
            {
                if (maxDepth < 0 || maxDirs <= 0 || string.IsNullOrEmpty(rootDir) || !Directory.Exists(rootDir)) return;
                var rootInfo = new DirectoryInfo(rootDir);
                if ((rootInfo.Attributes & FileAttributes.ReparsePoint) == FileAttributes.ReparsePoint) return;
                string direct = Path.Combine(rootDir, exeFileName);
                if (File.Exists(direct)) { output.Add(direct); return; }
                if (maxDepth == 0) return;
                foreach (string sub in Directory.GetDirectories(rootDir))
                {
                    int before = output.Count;
                    FindFirstGroupChatExe(sub, exeFileName, maxDepth - 1, maxDirs - 1, output);
                    if (output.Count > before) return;
                }
            }
            catch { }
        }

        private static Grid BuildGroupChatBrandAvatar(string kind, double iconSize, bool showBadge, int badgeIndex, Brush statusDotBrush, bool showStatusWhenNoBadge)
        {
            double outer = Math.Max(30, iconSize + 6);
            var grid = new Grid { Width = outer, Height = outer, VerticalAlignment = VerticalAlignment.Top };
            double boxSize = iconSize + 2;
            var box = new Border
            {
                Width = boxSize,
                Height = boxSize,
                CornerRadius = GcCorners(Math.Max(7, boxSize * 0.28)),
                Background = Brushes.White,
                BorderBrush = GcBrush("#E5E7EB"),
                BorderThickness = new Thickness(1),
                HorizontalAlignment = HorizontalAlignment.Left,
                VerticalAlignment = VerticalAlignment.Top,
                Padding = new Thickness(1)
            };
            var img = new Image
            {
                Source = GetAgentBrandIcon(kind),
                Width = iconSize - 2,
                Height = iconSize - 2,
                Stretch = Stretch.Uniform,
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };
            box.Child = img;
            grid.Children.Add(box);

            if (showBadge)
            {
                var badge = new Border
                {
                    Width = 15,
                    Height = 15,
                    CornerRadius = GcCorners(8),
                    Background = GcBrush("#2563EB"),
                    BorderBrush = Brushes.White,
                    BorderThickness = new Thickness(1),
                    HorizontalAlignment = HorizontalAlignment.Right,
                    VerticalAlignment = VerticalAlignment.Bottom
                };
                var t = GcInlineText(badgeIndex.ToString(CultureInfo.InvariantCulture), 8.5, Brushes.White, FontWeights.Bold);
                t.HorizontalAlignment = HorizontalAlignment.Center;
                t.VerticalAlignment = VerticalAlignment.Center;
                badge.Child = t;
                grid.Children.Add(badge);
            }
            else if (showStatusWhenNoBadge && statusDotBrush != null)
            {
                var dot = new System.Windows.Shapes.Ellipse
                {
                    Width = 9, Height = 9,
                    Fill = statusDotBrush,
                    Stroke = Brushes.White,
                    StrokeThickness = 1.5,
                    HorizontalAlignment = HorizontalAlignment.Right,
                    VerticalAlignment = VerticalAlignment.Bottom
                };
                grid.Children.Add(dot);
            }
            return grid;
        }

        // ==================================================================
        // 消息流渲染与分页
        // ==================================================================

        private void RefreshGroupChatIncremental(bool forceBottom)
        {
            if (string.IsNullOrEmpty(currentRoomId) || roomChatRoot == null) return;
            string rid = currentRoomId;
            long after = roomMaxLoadedSeq;
            bool wasAtBottom = roomUserAtBottom;
            Task.Run(delegate
            {
                var body = new Dictionary<string, object> { { "room_id", rid }, { "limit", 100 } };
                if (after > 0) body["after_seq"] = after;
                else body["limit"] = GcPageSize;
                Dictionary<string, object> msgResp = null;
                bool okMsg = PostGroupChatRoute("room/messages", body, out msgResp);
                Dictionary<string, object> memResp = null;
                PostGroupChatRoute("room/members", new Dictionary<string, object> { { "room_id", rid } }, out memResp);

                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    try
                    {
                        if (!string.Equals(currentRoomId, rid, StringComparison.Ordinal)) return;
                        if (memResp != null) ApplyGroupChatMembersCapsuleDataOnly(GroupChatJsonDictList(memResp, "members"));
                        if (!okMsg || msgResp == null) return;
                        var msgs = GroupChatJsonDictList(msgResp, "messages");
                        if (after <= 0)
                        {
                            RenderGroupChatFullMessages(msgs, true);
                            MarkGroupChatReadUpToRendered(rid, roomMaxLoadedSeq);
                            return;
                        }
                        if (msgs.Count > 0)
                        {
                            bool markAfterAppend = forceBottom || wasAtBottom;
                            AppendGroupChatMessages(msgs, markAfterAppend);
                            if (markAfterAppend || roomUserAtBottom)
                                MarkGroupChatReadUpToRendered(rid, roomMaxLoadedSeq);
                        }
                    }
                    catch { }
                }));
            });
        }

        private void ApplyGroupChatMembersCapsuleDataOnly(List<Dictionary<string, object>> members)
        {
            roomCurrentMembers = new List<Dictionary<string, object>>();
            roomKindIndexMap = new Dictionary<string, int>(StringComparer.Ordinal);
            roomKindTotalMap = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
            var byKind = new Dictionary<string, List<Dictionary<string, object>>>(StringComparer.OrdinalIgnoreCase);
            int onlineCnt = 0, busyCnt = 0, offlineCnt = 0, activeCount = 0;
            foreach (var m in members)
            {
                if (!GroupChatJsonBool(m, "active", true)) continue;
                activeCount++;
                roomCurrentMembers.Add(m);
                string mk = GroupChatJsonStr(m, "member_key", "");
                string alias = GroupChatJsonStr(m, "alias", mk);
                string mkind = GroupChatJsonStr(m, "member_kind", "");
                string kind = ResolveGroupChatMemberKind(mk, alias, mkind);
                if (!byKind.ContainsKey(kind)) byKind[kind] = new List<Dictionary<string, object>>();
                byKind[kind].Add(m);
                string ps = GroupChatJsonStr(m, "presence_state", "offline");
                if (ps == "online") onlineCnt++;
                else if (ps == "busy") busyCnt++;
                else offlineCnt++;
            }
            foreach (var kv in byKind)
            {
                kv.Value.Sort(delegate(Dictionary<string, object> a, Dictionary<string, object> b)
                {
                    return string.CompareOrdinal(GroupChatJsonStr(a, "member_key", ""), GroupChatJsonStr(b, "member_key", ""));
                });
                int idx = 1;
                foreach (var m in kv.Value) roomKindIndexMap[GroupChatJsonStr(m, "member_key", "")] = idx++;
                roomKindTotalMap[kv.Key] = kv.Value.Count;
            }
            if (roomHeaderMembersPanel != null)
                RenderGroupChatHeaderMembers();
            if (roomHeaderSubText != null)
                roomHeaderSubText.Text = UiFmt("gc.header_sub_fmt", "{0} 位成员 · {1} 个在线", activeCount, onlineCnt);
            if (roomStatusBarText != null)
                roomStatusBarText.Text = UiFmt("gc.status_bar_fmt", "在线 {0}  ·  忙碌 {1}  ·  离线 {2}    |    群聊 {3} 成员", onlineCnt, busyCnt, offlineCnt, activeCount);
            UpdateGroupChatTargetScopeLabel();
        }

        private void RenderGroupChatFullMessages(List<Dictionary<string, object>> msgs, bool scrollBottom)
        {
            roomMessagesBySeq.Clear();
            roomBubbleByMessageId.Clear();
            roomMessagesStack.Children.Clear();
            roomMinLoadedSeq = 0;
            roomMaxLoadedSeq = 0;
            foreach (var m in msgs)
            {
                long seq = (long)GroupChatJsonNum(m, "seq", 0);
                if (seq <= 0) continue;
                roomMessagesBySeq[seq] = m;
                if (roomMinLoadedSeq == 0 || seq < roomMinLoadedSeq) roomMinLoadedSeq = seq;
                if (seq > roomMaxLoadedSeq) roomMaxLoadedSeq = seq;
                roomMessagesStack.Children.Add(BuildGroupChatItem(m));
            }
            roomLoadEarlierButton.Visibility = (roomHasMoreEarlier || msgs.Count >= GcPageSize) && roomMinLoadedSeq > 1 ? Visibility.Visible : Visibility.Collapsed;
            if (scrollBottom)
            {
                roomUserAtBottom = true;
                roomNewWhileAwayCount = 0;
                UpdateGroupChatNewMessagesPill();
                ScrollGroupChatToBottomAsync();
            }
        }

        private void AppendGroupChatMessages(List<Dictionary<string, object>> msgs, bool scrollBottom)
        {
            var newOnes = new List<Dictionary<string, object>>();
            foreach (var m in msgs)
            {
                long seq = (long)GroupChatJsonNum(m, "seq", 0);
                if (seq <= 0 || roomMessagesBySeq.ContainsKey(seq)) continue;
                roomMessagesBySeq[seq] = m;
                if (seq > roomMaxLoadedSeq) roomMaxLoadedSeq = seq;
                newOnes.Add(m);
            }
            newOnes.Sort(delegate(Dictionary<string, object> a, Dictionary<string, object> b)
            {
                return GroupChatJsonNum(a, "seq", 0).CompareTo(GroupChatJsonNum(b, "seq", 0));
            });
            foreach (var m in newOnes)
                roomMessagesStack.Children.Add(BuildGroupChatItem(m));

            if (newOnes.Count > 0)
            {
                if (scrollBottom || roomUserAtBottom)
                {
                    roomUserAtBottom = true;
                    ScrollGroupChatToBottomAsync();
                }
                else
                {
                    roomNewWhileAwayCount += newOnes.Count;
                    UpdateGroupChatNewMessagesPill();
                }
            }
            else if (scrollBottom)
            {
                ScrollGroupChatToBottomAsync();
            }
        }

        private void LoadGroupChatEarlierMessages()
        {
            if (string.IsNullOrEmpty(currentRoomId) || roomMinLoadedSeq <= 1) return;
            string rid = currentRoomId;
            long before = roomMinLoadedSeq;
            roomLoadEarlierButton.IsEnabled = false;
            Task.Run(delegate
            {
                var body = new Dictionary<string, object> { { "room_id", rid }, { "limit", GcPageSize }, { "before_seq", before } };
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/messages", body, out resp);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    try
                    {
                        roomLoadEarlierButton.IsEnabled = true;
                        if (!ok || resp == null || !string.Equals(currentRoomId, rid, StringComparison.Ordinal)) return;
                        var older = GroupChatJsonDictList(resp, "messages");
                        roomHasMoreEarlier = GroupChatJsonBool(resp, "has_more", older.Count >= GcPageSize);
                        double oldHeight = roomMsgScroll.ExtentHeight;
                        double oldOffset = roomMsgScroll.VerticalOffset;
                        PrependGroupChatMessages(older);
                        roomLoadEarlierButton.Visibility = (roomHasMoreEarlier && roomMinLoadedSeq > 1) ? Visibility.Visible : Visibility.Collapsed;
                        roomMsgScroll.UpdateLayout();
                        double delta = roomMsgScroll.ExtentHeight - oldHeight;
                        if (delta > 0) roomMsgScroll.ScrollToVerticalOffset(oldOffset + delta);
                    }
                    catch { }
                }));
            });
        }

        private void PrependGroupChatMessages(List<Dictionary<string, object>> older)
        {
            var fresh = new List<Dictionary<string, object>>();
            foreach (var m in older)
            {
                long seq = (long)GroupChatJsonNum(m, "seq", 0);
                if (seq <= 0 || roomMessagesBySeq.ContainsKey(seq)) continue;
                roomMessagesBySeq[seq] = m;
                fresh.Add(m);
            }
            fresh.Sort(delegate(Dictionary<string, object> a, Dictionary<string, object> b)
            {
                return GroupChatJsonNum(a, "seq", 0).CompareTo(GroupChatJsonNum(b, "seq", 0));
            });
            for (int i = fresh.Count - 1; i >= 0; i--)
            {
                var m = fresh[i];
                long seq = (long)GroupChatJsonNum(m, "seq", 0);
                if (roomMinLoadedSeq == 0 || seq < roomMinLoadedSeq) roomMinLoadedSeq = seq;
                roomMessagesStack.Children.Insert(0, BuildGroupChatItem(m));
            }
        }

        private void ScrollGroupChatToBottomAsync()
        {
            if (roomMsgScroll == null) return;
            roomMsgScroll.Dispatcher.BeginInvoke(new Action(delegate
            {
                try { if (roomMsgScroll != null) { roomMsgScroll.UpdateLayout(); roomMsgScroll.ScrollToEnd(); } } catch { }
            }), DispatcherPriority.Loaded);
        }

        private double ComputeGroupChatBubbleMaxWidth()
        {
            double vw = roomMsgScroll != null ? roomMsgScroll.ViewportWidth : 0;
            if (vw < 200) vw = 640;
            return Math.Max(240, Math.Min(760, vw * 0.68));
        }

        private UIElement BuildGroupChatItem(Dictionary<string, object> msg)
        {
            object revokedObj;
            if (msg.TryGetValue("revoked_at", out revokedObj) && revokedObj != null && !(revokedObj is string && string.IsNullOrEmpty((string)revokedObj)) && !(revokedObj is double && (double)revokedObj <= 0))
            {
                var rb = new Border { Background = Brushes.Transparent, HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0, 6, 0, 6) };
                rb.Child = GcText(UiStr("gc.msg_revoked_text", "一条消息已被撤回"), 11, GcBrush("#9CA3AF"), FontWeights.Normal);
                return rb;
            }

            string msgType = GroupChatJsonStr(msg, "msg_type", "chat");
            string senderKind = GroupChatJsonStr(msg, "sender_kind", "agent");
            string senderMk = GroupChatJsonStr(msg, "sender_member_key", "");
            if (msgType == "system" || senderKind == "system")
            {
                var b = new Border
                {
                    Background = GcBrush("#E9EBF0"),
                    CornerRadius = GcCorners(12),
                    Padding = new Thickness(12, 4, 12, 4),
                    HorizontalAlignment = HorizontalAlignment.Center,
                    Margin = new Thickness(0, 6, 0, 10),
                    MaxWidth = 680
                };
                var t = GcText(GroupChatJsonStr(msg, "text", ""), 11, GcBrush("#6B7280"), FontWeights.Normal);
                t.HorizontalAlignment = HorizontalAlignment.Center;
                t.TextAlignment = TextAlignment.Center;
                b.Child = t;
                return b;
            }

            bool isLocalUser = senderKind == "local_user" || senderMk == "local_user";
            string visibility = GroupChatJsonStr(msg, "visibility", "room");
            bool targeted = string.Equals(visibility, "targeted", StringComparison.Ordinal);
            string text = GroupChatJsonStr(msg, "text", "");
            double createdAt = GroupChatJsonNum(msg, "created_at", 0);
            string msgId = GroupChatJsonStr(msg, "message_id", GroupChatJsonStr(msg, "id", ""));

            if (isLocalUser)
                return BuildGroupChatOwnRow(msg, text, createdAt, visibility, targeted, msgId);

            string alias = GroupChatJsonStr(msg, "sender_alias", senderMk);
            string memberKind = GroupChatJsonStr(msg, "sender_member_kind", "agent");
            bool isRemoteSender = memberKind == "remote" || GroupChatJsonBool(msg, "is_remote_sender", false);
            string kind = ResolveGroupChatMemberKind(senderMk, alias, memberKind);
            string ps = "online";
            foreach (var m in roomCurrentMembers)
                if (string.Equals(GroupChatJsonStr(m, "member_key", ""), senderMk, StringComparison.Ordinal))
                    ps = GroupChatJsonStr(m, "presence_state", "online");
            int idx = roomKindIndexMap.ContainsKey(senderMk) ? roomKindIndexMap[senderMk] : 1;
            int tot = roomKindTotalMap.ContainsKey(kind) ? roomKindTotalMap[kind] : 1;

            var root = new Grid { HorizontalAlignment = HorizontalAlignment.Left, Margin = new Thickness(0, 0, 0, 14), MaxWidth = ComputeGroupChatBubbleMaxWidth() + 44 };
            root.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            root.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            var avatarHost = new StackPanel { VerticalAlignment = VerticalAlignment.Top, Margin = new Thickness(0, 1, 10, 0) };
            avatarHost.Children.Add(BuildGroupChatBrandAvatar(kind, 30, tot > 1, idx, GroupChatStatusColor(ps), true));
            root.Children.Add(avatarHost);
            Grid.SetColumn(avatarHost, 0);

            var bodyStack = new StackPanel();
            var metaRow = new WrapPanel { Margin = new Thickness(0, 0, 0, 4) };
            var aliasTb = GcInlineText(alias, 12, GcBrush("#4B5563"), FontWeights.SemiBold);
            aliasTb.Margin = new Thickness(0, 0, 6, 0);
            metaRow.Children.Add(aliasTb);

            if (tot > 1)
            {
                var multiTag = new Border { Background = GcBrush("#EFF6FF"), CornerRadius = GcCorners(4), Padding = new Thickness(4, 0, 4, 0), Margin = new Thickness(0, 0, 6, 0) };
                multiTag.Child = GcInlineText(UiStr("gc.instance_prefix", "实例 ") + idx.ToString(CultureInfo.InvariantCulture), 9.5, GcBrush("#2563EB"), FontWeights.SemiBold);
                metaRow.Children.Add(multiTag);
            }
            if (isRemoteSender)
            {
                var cloudTag = new Border { Background = GcBrush("#E0E7FF"), CornerRadius = GcCorners(4), Padding = new Thickness(5, 0, 5, 0), Margin = new Thickness(0, 0, 6, 0) };
                cloudTag.Child = GcInlineText(G.CloudBadgeFull, 9.5, GcBrush("#4338CA"), FontWeights.SemiBold);
                metaRow.Children.Add(cloudTag);
            }
            if (msgType == "delegate" || string.Equals(GroupChatJsonStr(msg, "origin_type", ""), "delegate", StringComparison.Ordinal))
            {
                var tag = new Border { Background = GcBrush("#F3F4F6"), CornerRadius = GcCorners(4), Padding = new Thickness(5, 0, 5, 0), Margin = new Thickness(0, 0, 6, 0) };
                tag.Child = GcInlineText(UiStr("gc.type_delegate", "任务委派"), 9.5, GcBrush("#4B5563"), FontWeights.Normal);
                metaRow.Children.Add(tag);
            }
            else if (msgType == "result")
            {
                var tag = new Border { Background = GcBrush("#ECFDF5"), CornerRadius = GcCorners(4), Padding = new Thickness(5, 0, 5, 0), Margin = new Thickness(0, 0, 6, 0) };
                tag.Child = GcInlineText(UiStr("gc.type_result", "任务结果"), 9.5, GcBrush("#047857"), FontWeights.Normal);
                metaRow.Children.Add(tag);
            }
            metaRow.Children.Add(GcInlineText(FormatGroupChatTime(createdAt), 10.5, GcBrush("#9CA3AF"), FontWeights.Normal));
            if (targeted) metaRow.Children.Add(BuildGroupChatTargetedPill(msg, 6));
            bodyStack.Children.Add(metaRow);

            AddGroupChatReplyQuote(bodyStack, msg);

            var bubble = new Border
            {
                Background = Brushes.White,
                BorderBrush = GcBrush("#E5E7EB"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(4, 12, 12, 12),
                Padding = new Thickness(12, 8, 12, 8),
                MaxWidth = ComputeGroupChatBubbleMaxWidth(),
                HorizontalAlignment = HorizontalAlignment.Left
            };
            BuildGroupChatBubbleContent(bubble, text, false, msg);
            bodyStack.Children.Add(bubble);

            root.Children.Add(bodyStack);
            Grid.SetColumn(bodyStack, 1);
            if (!string.IsNullOrEmpty(msgId)) roomBubbleByMessageId[msgId] = root;
            return root;
        }

        private UIElement BuildGroupChatOwnRow(Dictionary<string, object> msg, string text, double createdAt, string visibility, bool targeted, string msgId)
        {
            var root = new Grid { HorizontalAlignment = HorizontalAlignment.Stretch, Margin = new Thickness(0, 0, 0, 14) };
            root.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            root.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            root.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var rightCol = new StackPanel { HorizontalAlignment = HorizontalAlignment.Right };

            var metaRow = new WrapPanel { HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 0, 8, 4) };
            if (targeted) metaRow.Children.Add(BuildGroupChatTargetedPill(msg, 6));
            metaRow.Children.Add(GcInlineText(FormatGroupChatTime(createdAt), 10.5, GcBrush("#9CA3AF"), FontWeights.Normal));
            rightCol.Children.Add(metaRow);

            var bubble = new Border
            {
                Background = GcBrush("#4F6BFF"),
                CornerRadius = new CornerRadius(12, 4, 12, 12),
                Padding = new Thickness(12, 9, 12, 9),
                Margin = new Thickness(0, 0, 8, 0),
                MaxWidth = ComputeGroupChatBubbleMaxWidth(),
                HorizontalAlignment = HorizontalAlignment.Right
            };
            BuildGroupChatBubbleContent(bubble, text, true, msg);
            rightCol.Children.Add(bubble);

            root.Children.Add(rightCol);
            Grid.SetColumn(rightCol, 1);

            // 「我」头像（设计规格明确为本机用户专用）。
            var meAvatar = new Border
            {
                Width = 30, Height = 30, CornerRadius = GcCorners(15), Background = GcBrush("#4F6BFF"),
                Margin = new Thickness(0, 2, 0, 0), VerticalAlignment = VerticalAlignment.Top
            };
            var meT = GcInlineText(G.MeLabel, 12, Brushes.White, FontWeights.Bold);
            meT.HorizontalAlignment = HorizontalAlignment.Center;
            meT.VerticalAlignment = VerticalAlignment.Center;
            meAvatar.Child = meT;
            root.Children.Add(meAvatar);
            Grid.SetColumn(meAvatar, 2);

            if (!string.IsNullOrEmpty(msgId)) roomBubbleByMessageId[msgId] = root;
            return root;
        }

        private UIElement BuildGroupChatTargetedPill(Dictionary<string, object> msg, double rightMargin)
        {
            var tkeys = GroupChatJsonStrList(msg, "target_member_keys");
            var names = new List<string>();
            foreach (string tk in tkeys)
            {
                string al = null;
                foreach (var m in roomCurrentMembers)
                    if (string.Equals(GroupChatJsonStr(m, "member_key", ""), tk, StringComparison.Ordinal)) { al = GroupChatJsonStr(m, "alias", tk); break; }
                names.Add(al ?? (tk.Length > 10 ? tk.Substring(0, 8) + "…" : tk));
            }
            string label;
            if (names.Count == 0) label = UiStr("gc.targeted_selected_only", "仅发给指定成员");
            else if (names.Count <= 2) label = G.TargetOnlyPrefix + string.Join(", @", names.ToArray());
            else label = G.TargetOnlyPrefix + names[0] + UiFmt("gc.targeted_more_fmt", " 等 {0} 人", names.Count);
            var b = new Border { Background = GcBrush("#FFF7ED"), CornerRadius = GcCorners(6), Padding = new Thickness(6, 1, 6, 1), Margin = new Thickness(0, 0, rightMargin, 0) };
            b.Child = GcInlineText(label, 10.5, GcBrush("#C2410C"), FontWeights.SemiBold);
            return b;
        }

        private void AddGroupChatReplyQuote(StackPanel parent, Dictionary<string, object> msg)
        {
            string replyId = GroupChatJsonStr(msg, "reply_to_message_id", "");
            if (string.IsNullOrEmpty(replyId)) return;
            string refAlias = UiStr("gc.quoted_message", "引用消息");
            string refText = "";
            foreach (var kv in roomMessagesBySeq)
            {
                if (string.Equals(GroupChatJsonStr(kv.Value, "message_id", GroupChatJsonStr(kv.Value, "id", "")), replyId, StringComparison.Ordinal))
                {
                    refAlias = GroupChatJsonStr(kv.Value, "sender_alias", G.MemberRole);
                    refText = GroupChatJsonStr(kv.Value, "text", "");
                    break;
                }
            }
            if (refText.Length > 60) refText = refText.Substring(0, 60) + "…";
            var quoteBorder = new Border
            {
                Background = GcBrush("#F3F4F6"),
                BorderBrush = GcBrush("#9CA3AF"),
                BorderThickness = new Thickness(3, 0, 0, 0),
                CornerRadius = GcCorners(3),
                Padding = new Thickness(8, 4, 8, 4),
                Margin = new Thickness(0, 0, 0, 4),
                HorizontalAlignment = HorizontalAlignment.Stretch,
                Cursor = Cursors.Hand,
                ToolTip = UiStr("gc.click_locate_origin", "点击定位原消息")
            };
            quoteBorder.Child = GcText(refAlias + "：" + refText, 11, GcBrush("#6B7280"), FontWeights.Normal);
            string targetId = replyId;
            quoteBorder.MouseLeftButtonUp += delegate(object s, MouseButtonEventArgs e)
            {
                FrameworkElement targetEl;
                if (roomBubbleByMessageId.TryGetValue(targetId, out targetEl) && targetEl != null)
                {
                    targetEl.BringIntoView();
                    Border targetBorder = targetEl as Border;
                    if (targetBorder != null)
                    {
                        Brush prevBrush = targetBorder.Background;
                        targetBorder.Background = GcBrush("#DBEAFE");
                        var hlTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(1100) };
                        hlTimer.Tick += delegate(object hs, EventArgs he)
                        {
                            var dt = hs as DispatcherTimer;
                            if (dt != null) dt.Stop();
                            try { targetBorder.Background = prevBrush; } catch { }
                        };
                        hlTimer.Start();
                    }
                }
            };
            parent.Children.Add(quoteBorder);
        }

        private void BuildGroupChatBubbleContent(Border bubble, string text, bool isOwn, Dictionary<string, object> msg)
        {
            var stack = new StackPanel();
            string fullText = text ?? "";
            if (fullText.Length > 800)
            {
                BuildGroupChatTextSegments(stack, fullText.Substring(0, 800), isOwn, true);
                bool expanded = false;
                var toggleBtn = new Button
                {
                    Content = G.ExpandFull,
                    Foreground = isOwn ? GcBrush("#DBEAFE") : GcBrush("#4F6BFF"),
                    Background = Brushes.Transparent,
                    BorderThickness = new Thickness(0),
                    Padding = new Thickness(0, 4, 0, 0),
                    HorizontalAlignment = HorizontalAlignment.Left,
                    Cursor = Cursors.Hand,
                    FontSize = 11.5
                };
                var extraHolder = new StackPanel { Visibility = Visibility.Collapsed };
                BuildGroupChatTextSegments(extraHolder, fullText.Substring(800), isOwn, false);
                stack.Children.Add(extraHolder);
                toggleBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    expanded = !expanded;
                    extraHolder.Visibility = expanded ? Visibility.Visible : Visibility.Collapsed;
                    toggleBtn.Content = expanded ? G.CollapseText : G.ExpandFull;
                };
                stack.Children.Add(toggleBtn);
            }
            else
            {
                BuildGroupChatTextSegments(stack, fullText, isOwn, false);
            }

            // 附件文件卡片。
            var files = GroupChatJsonDictList(msg, "files");
            foreach (var f in files)
                stack.Children.Add(BuildGroupChatFileCard(f, isOwn));

            bubble.Child = stack;
        }

        private static void BuildGroupChatTextSegments(StackPanel stack, string segment, bool isOwn, bool ellipsis)
        {
            if (string.IsNullOrEmpty(segment)) return;
            string[] parts = segment.Split(new string[] { "```" }, StringSplitOptions.None);
            for (int i = 0; i < parts.Length; i++)
            {
                string part = parts[i];
                if (part.Length == 0) continue;
                if (i % 2 == 1)
                {
                    string code = part;
                    int nl = code.IndexOf('\n');
                    if (nl > 0 && nl < 24 && !code.Substring(0, nl).Contains(" ") && !code.Substring(0, nl).Contains("("))
                        code = code.Substring(nl + 1);
                    code = code.TrimEnd('\r', '\n');
                    var codeBox = new Border
                    {
                        Background = isOwn ? GcBrush("#3B5BDB") : GcBrush("#F3F4F6"),
                        CornerRadius = GcCorners(6),
                        Padding = new Thickness(10, 6, 10, 6),
                        Margin = new Thickness(0, 4, 0, 4)
                    };
                    var ct = new TextBlock
                    {
                        Text = code,
                        FontFamily = new FontFamily("Consolas, Microsoft YaHei UI"),
                        FontSize = 12,
                        Foreground = isOwn ? Brushes.White : GcBrush("#1F2937"),
                        TextWrapping = TextWrapping.Wrap
                    };
                    codeBox.Child = ct;
                    stack.Children.Add(codeBox);
                }
                else
                {
                    string plain = part;
                    if (ellipsis && i == parts.Length - 1) plain += "…";
                    var tb = new TextBlock
                    {
                        Text = plain,
                        FontSize = 13.5,
                        Foreground = isOwn ? Brushes.White : GcBrush("#1F2937"),
                        TextWrapping = TextWrapping.Wrap,
                        LineHeight = 20,
                        FontFamily = new FontFamily("Microsoft YaHei UI, Microsoft YaHei")
                    };
                    stack.Children.Add(tb);
                }
            }
        }

        private static string FormatGroupChatSize(double bytes)
        {
            if (bytes < 1024) return bytes.ToString("0", CultureInfo.InvariantCulture) + " B";
            if (bytes < 1024 * 1024) return (bytes / 1024.0).ToString("0.#", CultureInfo.InvariantCulture) + " KB";
            return (bytes / (1024.0 * 1024.0)).ToString("0.#", CultureInfo.InvariantCulture) + " MB";
        }

        private UIElement BuildGroupChatFileCard(Dictionary<string, object> f, bool isOwn)
        {
            string fid = GroupChatJsonStr(f, "file_id", "");
            string name = GroupChatJsonStr(f, "display_name", UiStr("gc.attachment_default", "附件"));
            double size = GroupChatJsonNum(f, "size_bytes", 0);
            bool scriptLike = GroupChatJsonBool(f, "script_like", false);
            double expiresAt = GroupChatJsonNum(f, "expires_at", 0);

            var card = new Border
            {
                Background = GcBrush("#F8FAFC"),
                BorderBrush = GcBrush("#E2E8F0"),
                BorderThickness = new Thickness(1),
                CornerRadius = GcCorners(8),
                Padding = new Thickness(8, 6, 8, 6),
                Margin = new Thickness(0, 6, 0, 0),
                MinWidth = 230
            };
            var g = new Grid();
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var iconBox = new Border { Width = 28, Height = 30, CornerRadius = GcCorners(4), Background = GcBrush("#DBEAFE"), VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 0) };
            var iconTb = GcInlineText("▤", 15, GcBrush("#2563EB"), FontWeights.Bold);
            iconTb.HorizontalAlignment = HorizontalAlignment.Center;
            iconTb.VerticalAlignment = VerticalAlignment.Center;
            iconBox.Child = iconTb;
            g.Children.Add(iconBox);

            var infoStack = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            var nameRow = new WrapPanel();
            nameRow.Children.Add(GcInlineText(name, 12, GcBrush("#1E293B"), FontWeights.SemiBold));
            if (scriptLike)
            {
                var st = new Border { Background = GcBrush("#FFEDD5"), CornerRadius = GcCorners(4), Padding = new Thickness(4, 0, 4, 0), Margin = new Thickness(4, 0, 0, 0) };
                st.Child = GcInlineText(G.ScriptTag, 9, GcBrush("#C2410C"), FontWeights.SemiBold);
                nameRow.Children.Add(st);
            }
            infoStack.Children.Add(nameRow);
            string sub = FormatGroupChatSize(size);
            if (expiresAt > 0 && expiresAt < (DateTime.UtcNow.Subtract(new DateTime(1970, 1, 1)).TotalSeconds)) sub += UiStr("gc.expired_suffix", " · 已过期");
            infoStack.Children.Add(GcInlineText(sub, 10.5, GcBrush("#64748B"), FontWeights.Normal));
            g.Children.Add(infoStack);
            Grid.SetColumn(infoStack, 1);

            var dlBtn = GcFlatButton(G.Download, 0, GcBrush("#EEF2FF"), GcBrush("#4338CA"), GcBrush("#C7D2FE"));
            dlBtn.Padding = new Thickness(8, 2, 8, 2);
            dlBtn.MinHeight = 26;
            dlBtn.Margin = new Thickness(8, 0, 0, 0);
            dlBtn.VerticalAlignment = VerticalAlignment.Center;
            var capturedFile = new Dictionary<string, object>(f);
            dlBtn.Click += delegate(object s, RoutedEventArgs e) { DownloadGroupChatAttachment(capturedFile); };
            g.Children.Add(dlBtn);
            Grid.SetColumn(dlBtn, 2);

            card.Child = g;
            return card;
        }

        // ==================================================================
        // 发送、@ 提及与待发附件
        // ==================================================================

        private List<string> ResolveGroupChatMentionTargets()
        {
            var targets = new List<string>();
            foreach (string k in roomForcedTargetKeys) if (!targets.Contains(k)) targets.Add(k);
            string text = roomInputText != null ? (roomInputText.Text ?? "") : "";
            foreach (var m in roomCurrentMembers)
            {
                string alias = GroupChatJsonStr(m, "alias", "");
                string mk = GroupChatJsonStr(m, "member_key", "");
                if (string.IsNullOrEmpty(alias) || mk == "local_user" || string.IsNullOrEmpty(mk)) continue;
                if (targets.Contains(mk)) continue;
                string token = "@" + alias;
                int pos = 0;
                while (pos < text.Length)
                {
                    int idx = text.IndexOf(token, pos, StringComparison.Ordinal);
                    if (idx < 0) break;
                    int end = idx + token.Length;
                    bool startOk = (idx == 0 || char.IsWhiteSpace(text[idx - 1]) || text[idx - 1] == '，' || text[idx - 1] == '。' || text[idx - 1] == '、' || text[idx - 1] == '(' || text[idx - 1] == '（');
                    bool endOk = (end >= text.Length || char.IsWhiteSpace(text[end]) || text[end] == '，' || text[end] == '。' || text[end] == ',' || text[end] == '、' || text[end] == ':' || text[end] == '：' || text[end] == ')' || text[end] == '）');
                    if (startOk && endOk) { targets.Add(mk); break; }
                    pos = idx + 1;
                }
            }
            return targets;
        }

        private void UpdateGroupChatTargetScopeLabel()
        {
            if (roomTargetScopeLabel == null) return;
            var targets = ResolveGroupChatMentionTargets();
            if (targets.Count == 0)
            {
                roomTargetScopeLabel.Text = G.TargetAll;
                roomTargetScopeLabel.Foreground = GcBrush("#6B7280");
                roomTargetScopeLabel.FontWeight = FontWeights.Normal;
                if (roomTargetClearButton != null) roomTargetClearButton.Visibility = Visibility.Collapsed;
            }
            else
            {
                var names = new List<string>();
                foreach (string tk in targets)
                {
                    string al = tk;
                    foreach (var m in roomCurrentMembers)
                        if (string.Equals(GroupChatJsonStr(m, "member_key", ""), tk, StringComparison.Ordinal)) { al = GroupChatJsonStr(m, "alias", tk); break; }
                    names.Add(al);
                }
                string disp = string.Join("、", names.ToArray());
                if (disp.Length > 36) disp = disp.Substring(0, 35) + "…";
                roomTargetScopeLabel.Text = G.TargetPrefix + disp;
                roomTargetScopeLabel.Foreground = GcBrush("#4F6BFF");
                roomTargetScopeLabel.FontWeight = FontWeights.SemiBold;
                if (roomTargetClearButton != null)
                {
                    roomTargetClearButton.Visibility = roomForcedTargetKeys.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
                    roomTargetClearButton.ToolTip = UiStr("gc.clear_targets_tip", "清除手动定向目标（手打 @ 文本需手动删去）");
                }
            }
        }

        private void OpenGroupChatMentionMenu()
        {
            var menu = new ContextMenu();
            bool any = false;
            foreach (var m in roomCurrentMembers)
            {
                string mk = GroupChatJsonStr(m, "member_key", "");
                string alias = GroupChatJsonStr(m, "alias", mk);
                if (mk == "local_user" || string.IsNullOrEmpty(mk)) continue;
                string capturedMk = mk;
                string capturedAlias = alias;
                var item = new MenuItem { Header = alias + " (" + GroupChatJsonStr(m, "presence_state", "offline") + ")" };
                item.Click += delegate(object s, RoutedEventArgs e)
                {
                    if (!roomForcedTargetKeys.Contains(capturedMk))
                    {
                        roomForcedTargetKeys.Add(capturedMk);
                        roomCurrentDraftVersion++;
                        roomCurrentTargetDraftVersion++;
                    }
                    if (roomInputText != null)
                    {
                        int caret = roomInputText.CaretIndex;
                        string t = roomInputText.Text ?? "";
                        if (caret < 0 || caret > t.Length) caret = t.Length;
                        string insert = "@" + capturedAlias + " ";
                        roomInputText.Text = t.Insert(caret, insert);
                        roomInputText.CaretIndex = caret + insert.Length;
                        roomInputText.Focus();
                    }
                    UpdateGroupChatTargetScopeLabel();
                };
                menu.Items.Add(item);
                any = true;
            }
            if (!any)
            {
                menu.Items.Add(new MenuItem { Header = UiStr("gc.no_other_members", "当前房间暂无其他可定向成员"), IsEnabled = false });
            }
            if (roomMentionButton != null)
            {
                menu.PlacementTarget = roomMentionButton;
                menu.Placement = PlacementMode.Top;
                menu.IsOpen = true;
            }
        }

        private void SendGroupChatMessage()
        {
            if (roomSending || string.IsNullOrEmpty(currentRoomId)) return;
            string submittedRawText = roomInputText != null ? (roomInputText.Text ?? "") : "";
            string text = submittedRawText.Trim();
            var fileIds = new List<string>();
            var submittedFileIdSet = new HashSet<string>(StringComparer.Ordinal);
            foreach (var pf in roomPendingFiles)
            {
                string fid = GroupChatJsonStr(pf, "file_id", "");
                if (!string.IsNullOrEmpty(fid) && !GroupChatJsonBool(pf, "uploading", false))
                {
                    fileIds.Add(fid);
                    submittedFileIdSet.Add(fid);
                }
            }
            if (text.Length == 0 && fileIds.Count == 0) return;
            if (text.Length > 5000)
            {
                ShowGroupChatInputError(UiStr("gc.msg_too_long", "单条文本消息最多 5000 字，超长内容请先保存为文件后作为附件发送。"));
                return;
            }

            string rid = currentRoomId;
            string clientMsgId = Guid.NewGuid().ToString("N");
            long submittedTextVersion = roomCurrentTextDraftVersion;
            long submittedTargetVersion = roomCurrentTargetDraftVersion;
            var submittedForcedTargets = new List<string>(roomForcedTargetKeys);
            var targets = ResolveGroupChatMentionTargets();
            var body = new Dictionary<string, object>
            {
                { "room_id", rid },
                { "text", text },
                { "client_msg_id", clientMsgId }
            };
            if (targets.Count > 0) body["target_member_keys"] = targets.ToArray();
            if (fileIds.Count > 0) body["file_ids"] = fileIds.ToArray();

            roomSending = true;
            roomSendButton.IsEnabled = false;
            roomSendButton.Content = UiStr("gc.sending", "发送中…");
            ShowGroupChatInputError(null);

            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/post", body, out resp);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    roomSending = false;
                    if (roomSendButton != null) roomSendButton.Content = G.Send;
                    try
                    {
                        if (ok && resp != null)
                        {
                            // I13/I04: prune ONLY the submitted snapshot so post-submit edits are never clobbered.
                            bool sameRoom = string.Equals(currentRoomId, rid, StringComparison.Ordinal);
                            if (sameRoom)
                            {
                                string curDraftText = roomInputText != null ? (roomInputText.Text ?? "") : "";
                                PruneSubmittedGroupChatDraft(
                                    ref curDraftText,
                                    roomPendingFiles,
                                    roomForcedTargetKeys,
                                    submittedRawText,
                                    submittedFileIdSet,
                                    submittedForcedTargets,
                                    roomCurrentTextDraftVersion,
                                    submittedTextVersion,
                                    roomCurrentTargetDraftVersion,
                                    submittedTargetVersion);
                                roomRestoringDraft = true;
                                try
                                {
                                    if (roomInputText != null && !string.Equals(roomInputText.Text ?? "", curDraftText, StringComparison.Ordinal))
                                        roomInputText.Text = curDraftText;
                                }
                                finally
                                {
                                    roomRestoringDraft = false;
                                }
                                if (string.IsNullOrEmpty(curDraftText) && roomPendingFiles.Count == 0 && roomForcedTargetKeys.Count == 0)
                                    roomDraftsByRoomId.Remove(rid);
                                else
                                    SaveCurrentGroupChatDraft(rid);
                                RenderGroupChatPendingFiles();
                                UpdateGroupChatInputHintAndSendState();
                                UpdateGroupChatTargetScopeLabel();
                                if (roomMatrixBanner != null) roomMatrixBanner.Visibility = Visibility.Collapsed;
                                // I05: never mark sentSeq read before RefreshGroupChatIncremental actually renders messages.
                                RefreshGroupChatIncremental(true);
                            }
                            else
                            {
                                GroupChatDraftState saved;
                                if (roomDraftsByRoomId.TryGetValue(rid, out saved) && saved != null)
                                {
                                    string savedText = saved.Text ?? "";
                                    PruneSubmittedGroupChatDraft(
                                        ref savedText,
                                        saved.PendingFiles,
                                        saved.ForcedTargets,
                                        submittedRawText,
                                        submittedFileIdSet,
                                        submittedForcedTargets,
                                        saved.TextVersion,
                                        submittedTextVersion,
                                        saved.TargetVersion,
                                        submittedTargetVersion);
                                    saved.Text = savedText;
                                    saved.Version++;
                                    bool emptyText = string.IsNullOrEmpty(saved.Text);
                                    bool emptyFiles = saved.PendingFiles == null || saved.PendingFiles.Count == 0;
                                    bool emptyTargets = saved.ForcedTargets == null || saved.ForcedTargets.Count == 0;
                                    if (emptyText && emptyFiles && emptyTargets)
                                        roomDraftsByRoomId.Remove(rid);
                                }
                            }
                        }
                        else
                        {
                            string code = resp != null ? GroupChatJsonStr(resp, "code", GroupChatJsonStr(resp, "error", "")) : "";
                            if (code == "MATRIX_NOT_APPROVED")
                            {
                                if (roomMatrixBanner != null) roomMatrixBanner.Visibility = Visibility.Visible;
                            }
                            ShowGroupChatInputError(RespGroupChatError(resp, G.SendFailedDefault));
                            UpdateGroupChatInputHintAndSendState();
                        }
                    }
                    catch
                    {
                        ShowGroupChatInputError(G.SendFailedDefault);
                        UpdateGroupChatInputHintAndSendState();
                    }
                    if (roomInputText != null && ok) roomInputText.Focus();
                }));
            });
        }

        private void RenderGroupChatPendingFiles()
        {
            if (roomPendingFilesPanel == null) return;
            roomPendingFilesPanel.Children.Clear();
            roomPendingFilesPanel.Visibility = roomPendingFiles.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
            foreach (var f in roomPendingFiles)
            {
                var captured = f;
                bool uploading = GroupChatJsonBool(f, "uploading", false);
                string name = GroupChatJsonStr(f, "display_name", UiStr("gc.attachment_default", "附件"));
                double size = GroupChatJsonNum(f, "size_bytes", 0);
                var chip = new Border { Background = GcBrush("#EEF2FF"), BorderBrush = GcBrush("#E0E7FF"), BorderThickness = new Thickness(1), CornerRadius = GcCorners(8), Padding = new Thickness(8, 3, 6, 3), Margin = new Thickness(0, 0, 6, 4) };
                var row = new StackPanel { Orientation = Orientation.Horizontal };
                string prefix = uploading ? UiStr("gc.uploading_prefix", "上传中… ") : "";
                row.Children.Add(GcInlineText(prefix + name + " (" + FormatGroupChatSize(size) + ")", 11, GcBrush("#3730A3"), FontWeights.Normal));
                var rm = GcFlatButton(G.CloseX, 0, Brushes.Transparent, GcBrush("#4338CA"), Brushes.Transparent);
                rm.Padding = new Thickness(4, 0, 2, 0);
                rm.MinHeight = 20;
                rm.IsEnabled = !uploading;
                rm.Click += delegate(object s, RoutedEventArgs e)
                {
                    roomPendingFiles.Remove(captured);
                    roomCurrentDraftVersion++;
                    RenderGroupChatPendingFiles();
                    UpdateGroupChatInputHintAndSendState();
                };
                row.Children.Add(rm);
                chip.Child = row;
                roomPendingFilesPanel.Children.Add(chip);
            }
        }

        private void PickAndUploadGroupChatFile()
        {
            if (string.IsNullOrEmpty(currentRoomId))
            {
                MessageBox.Show(window, UiStr("gc.select_room_first_upload", "请先选择一个群聊再上传文件。"), G.FileAttach, MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            string pickedPath = null;
            try
            {
                using (var dlg = new System.Windows.Forms.OpenFileDialog())
                {
                    dlg.Title = UiStr("gc.pick_file_title", "选择要分享到本群的文件");
                    dlg.Multiselect = false;
                    if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK) pickedPath = dlg.FileName;
                }
            }
            catch (Exception ex)
            {
                ShowGroupChatInputError(UiStr("gc.file_picker_failed_prefix", "打开文件选择器失败：") + ex.Message);
                return;
            }
            if (string.IsNullOrEmpty(pickedPath) || !File.Exists(pickedPath)) return;

            var fi = new FileInfo(pickedPath);
            if (fi.Length > 8L * 1024L * 1024L)
            {
                ShowGroupChatInputError(G.FileTooLargeLocal);
                return;
            }
            string sizeText = FormatGroupChatSize(fi.Length);
            string warn = UiFmt("gc.confirm_upload_body_fmt", "文件路径：{0}\n文件大小：{1}\n\n注意：服务端会执行敏感文件名与密钥内容扫描，凭据/私钥类文件将被拒绝并删除暂存文件。确认上传？", fi.FullName, sizeText);
            var confirm = MessageBox.Show(window, warn, G.ConfirmUploadTitle, MessageBoxButton.YesNo, MessageBoxImage.Question);
            if (confirm != MessageBoxResult.Yes) return;

            var placeholder = new Dictionary<string, object>
            {
                { "file_id", "" },
                { "display_name", fi.Name },
                { "size_bytes", (double)fi.Length },
                { "uploading", true }
            };
            roomPendingFiles.Add(placeholder);
            roomCurrentDraftVersion++;
            RenderGroupChatPendingFiles();
            UpdateGroupChatInputHintAndSendState();

            string rid = currentRoomId;
            string capturedPath = pickedPath;
            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                string errMsg = null;
                bool ok = UploadGroupChatFileStream(capturedPath, rid, out resp, out errMsg);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    try
                    {
                        bool sameRoom = string.Equals(currentRoomId, rid, StringComparison.Ordinal);
                        List<Dictionary<string, object>> targetPending = roomPendingFiles;
                        if (!sameRoom)
                        {
                            GroupChatDraftState d;
                            if (!roomDraftsByRoomId.TryGetValue(rid, out d) || d == null)
                            {
                                d = new GroupChatDraftState();
                                roomDraftsByRoomId[rid] = d;
                            }
                            targetPending = d.PendingFiles;
                        }
                        targetPending.Remove(placeholder);
                        if (ok && resp != null)
                        {
                            var fmeta = JsonDict(resp, "file");
                            if (fmeta != null)
                            {
                                targetPending.Add(fmeta);
                            }
                            else if (sameRoom)
                            {
                                ShowGroupChatInputError(UiStr("gc.upload_missing_meta", "上传响应缺少文件元数据。"));
                            }
                        }
                        else if (sameRoom)
                        {
                            ShowGroupChatInputError(errMsg ?? RespGroupChatError(resp, UiStr("gc.upload_failed", "文件上传失败。")));
                        }
                        if (sameRoom)
                        {
                            RenderGroupChatPendingFiles();
                            UpdateGroupChatInputHintAndSendState();
                        }
                    }
                    catch { }
                }));
            });
        }

        private static bool UploadGroupChatFileStream(string filePath, string roomId, out Dictionary<string, object> resp, out string errMsg)
        {
            resp = null;
            errMsg = null;
            int port;
            string token;
            if (!TryReadHubEndpoint(out port, out token))
            {
                errMsg = UiStr("gc.hub_endpoint_missing", "未读取到本机 Hub 端口或 local_token。");
                return false;
            }
            FileStream fs = null;
            try
            {
                var fi = new FileInfo(filePath);
                fs = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read);
                string b64 = Convert.ToBase64String(Encoding.UTF8.GetBytes(fi.Name)).TrimEnd('=').Replace('+', '-').Replace('/', '_');
                var request = (HttpWebRequest)WebRequest.Create(string.Format("http://127.0.0.1:{0}{1}", port, GcUploadPath));
                request.Method = "POST";
                request.KeepAlive = false;
                request.ServicePoint.Expect100Continue = false;
                request.Proxy = null;
                request.Timeout = 20000;
                request.ReadWriteTimeout = 20000;
                request.ContentType = "application/octet-stream";
                request.ContentLength = fi.Length;
                request.Headers["Authorization"] = "Bearer " + token;
                request.Headers["X-Room-Id"] = roomId;
                request.Headers["X-File-Name-B64"] = b64;
                request.Accept = "application/json";

                using (var reqStream = request.GetRequestStream())
                {
                    var buf = new byte[65536];
                    int read;
                    while ((read = fs.Read(buf, 0, buf.Length)) > 0)
                        reqStream.Write(buf, 0, read);
                }
                fs.Close();
                fs.Dispose();
                fs = null;

                using (var response = (HttpWebResponse)request.GetResponse())
                {
                    int code = (int)response.StatusCode;
                    using (var stream = response.GetResponseStream())
                    using (var reader = new StreamReader(stream ?? Stream.Null, Encoding.UTF8))
                    {
                        string raw = reader.ReadToEnd();
                        var ser = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
                        resp = ser.DeserializeObject(raw) as Dictionary<string, object>;
                    }
                    if (code >= 200 && code < 300 && resp != null && GroupChatJsonBool(resp, "ok", false)) return true;
                    errMsg = RespGroupChatError(resp, UiFmt("gc.upload_rejected_http_fmt", "上传被拒绝（HTTP {0}）。", code));
                    return false;
                }
            }
            catch (WebException wex)
            {
                try
                {
                    using (var er = wex.Response as HttpWebResponse)
                    {
                        if (er != null)
                        {
                            using (var st = er.GetResponseStream())
                            using (var sr = new StreamReader(st ?? Stream.Null, Encoding.UTF8))
                            {
                                string raw = sr.ReadToEnd();
                                resp = new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.DeserializeObject(raw) as Dictionary<string, object>;
                            }
                        }
                    }
                }
                catch { }
                errMsg = RespGroupChatError(resp, wex.Message);
                return false;
            }
            catch (Exception ex)
            {
                errMsg = ex.Message;
                return false;
            }
            finally
            {
                try { if (fs != null) fs.Dispose(); } catch { }
            }
        }

        private void DownloadGroupChatAttachment(Dictionary<string, object> fileMeta)
        {
            string fid = GroupChatJsonStr(fileMeta, "file_id", "");
            string displayName = GroupChatJsonStr(fileMeta, "display_name", "attachment.bin");
            bool scriptLike = GroupChatJsonBool(fileMeta, "script_like", false);
            if (string.IsNullOrEmpty(fid)) return;

            if (scriptLike)
            {
                var r = MessageBox.Show(window, G.ScriptDownloadConfirmBody, G.ScriptDownloadConfirmTitle, MessageBoxButton.YesNo, MessageBoxImage.Warning);
                if (r != MessageBoxResult.Yes) return;
            }

            string defaultName = MakeGroupChatSafeLocalFileName(displayName);
            string savePath = null;
            try
            {
                using (var dlg = new System.Windows.Forms.SaveFileDialog())
                {
                    dlg.Title = UiStr("gc.save_attachment_title", "保存群聊附件");
                    dlg.FileName = defaultName;
                    dlg.OverwritePrompt = true;
                    dlg.AddExtension = true;
                    if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK) savePath = dlg.FileName;
                }
            }
            catch (Exception ex)
            {
                MessageBox.Show(window, UiStr("gc.save_dialog_failed_prefix", "打开保存对话框失败：") + ex.Message, UiStr("gc.download_title", "下载附件"), MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
            if (string.IsNullOrEmpty(savePath)) return;

            string targetPath = savePath;
            Task.Run(delegate
            {
                string errMsg = null;
                bool ok = DownloadGroupChatFileCoreChecked(fid, targetPath, fileMeta, out errMsg);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    if (ok)
                    {
                        MessageBox.Show(window, UiStr("gc.download_saved_prefix", "附件已保存到：\n") + targetPath, UiStr("gc.download_done_title", "下载完成"), MessageBoxButton.OK, MessageBoxImage.Information);
                    }
                    else
                    {
                        MessageBox.Show(window, errMsg ?? UiStr("gc.download_failed_default", "附件下载失败（可能已撤回、过期或已被清理）。"), UiStr("gc.download_failed_title", "下载失败"), MessageBoxButton.OK, MessageBoxImage.Warning);
                    }
                }));
            });
        }

        private bool DownloadGroupChatFileCore(string fileId, string targetPath, out string errMsg)
        {
            return DownloadGroupChatFileCoreChecked(fileId, targetPath, null, out errMsg);
        }

        private bool DownloadGroupChatFileCoreChecked(string fileId, string targetPath, Dictionary<string, object> expectedMeta, out string errMsg)
        {
            errMsg = null;
            Dictionary<string, object> ticketResp = null;
            if (!PostGroupChatRoute("room/file-ticket", new Dictionary<string, object> { { "file_id", fileId } }, out ticketResp) || ticketResp == null)
            {
                errMsg = RespGroupChatError(ticketResp, UiStr("gc.ticket_exchange_failed", "换取下载票据失败。"));
                return false;
            }
            string ticket = GroupChatJsonStr(ticketResp, "ticket", "");
            if (string.IsNullOrEmpty(ticket))
            {
                errMsg = UiStr("gc.ticket_empty", "下载票据为空。");
                return false;
            }

            int port;
            string localToken;
            if (!TryReadHubEndpoint(out port, out localToken))
            {
                System.Threading.Thread.Sleep(50);
                if (!TryReadHubEndpoint(out port, out localToken))
                {
                    errMsg = UiStr("gc.download_no_token", "未读取到 Hub local_token，无法通过本机门禁下载。");
                    return false;
                }
            }

            string tmpPart = targetPath + ".ocu-download-" + Guid.NewGuid().ToString("N") + ".part";
            try
            {
                // 服务端处于 BearerGate local_token 门禁内，下载用带 local_token 的 POST（ticket 作二次一次性凭证）。
                string url = string.Format("http://127.0.0.1:{0}{1}?ticket={2}", port, GcDownloadPath, Uri.EscapeDataString(ticket));
                var req = (HttpWebRequest)WebRequest.Create(url);
                req.Method = "POST";
                req.KeepAlive = false;
                req.ServicePoint.Expect100Continue = false;
                req.Proxy = null;
                req.ContentLength = 0;
                req.Timeout = 20000;
                req.ReadWriteTimeout = 20000;
                req.Headers["Authorization"] = "Bearer " + localToken;
                req.Accept = "application/octet-stream";

                using (var response = (HttpWebResponse)req.GetResponse())
                {
                    if ((int)response.StatusCode < 200 || (int)response.StatusCode >= 300)
                    {
                        errMsg = UiFmt("gc.download_http_status_fmt", "下载返回状态码 {0}", (int)response.StatusCode);
                        return false;
                    }
                    using (var rs = response.GetResponseStream())
                    using (var fs = new FileStream(tmpPart, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    {
                        if (rs != null)
                        {
                            var buf = new byte[65536];
                            int n;
                            while ((n = rs.Read(buf, 0, buf.Length)) > 0)
                                fs.Write(buf, 0, n);
                        }
                    }
                }
                if (expectedMeta != null)
                {
                    string expectedSha = GroupChatJsonStr(expectedMeta, "sha256", "");
                    long expectedSize = -1L;
                    object szObj;
                    if (expectedMeta.TryGetValue("size_bytes", out szObj) && szObj != null)
                    {
                        try { expectedSize = Convert.ToInt64(szObj, CultureInfo.InvariantCulture); } catch { }
                    }
                    long actualSize = new FileInfo(tmpPart).Length;
                    if (expectedSize >= 0 && actualSize != expectedSize)
                    {
                        try { File.Delete(tmpPart); } catch { }
                        errMsg = UiStr("gc.download_size_mismatch", "下载文件大小校验不一致，已丢弃临时文件。");
                        return false;
                    }
                    if (!string.IsNullOrEmpty(expectedSha) && expectedSha.Length == 64)
                    {
                        string actualSha = "";
                        using (var sha = System.Security.Cryptography.SHA256.Create())
                        using (var fsh = new FileStream(tmpPart, FileMode.Open, FileAccess.Read, FileShare.Read))
                        {
                            byte[] hb = sha.ComputeHash(fsh);
                            for (int i = 0; i < hb.Length; i++) actualSha += hb[i].ToString("x2", CultureInfo.InvariantCulture);
                        }
                        if (!string.Equals(actualSha, expectedSha, StringComparison.OrdinalIgnoreCase))
                        {
                            try { File.Delete(tmpPart); } catch { }
                            errMsg = UiStr("gc.download_sha_mismatch", "下载文件 SHA-256 完整性校验失败，已丢弃临时文件。");
                            return false;
                        }
                    }
                }
                File.Copy(tmpPart, targetPath, true);
                try { File.Delete(tmpPart); } catch { }
                return true;
            }
            catch (WebException wex)
            {
                try { if (File.Exists(tmpPart)) File.Delete(tmpPart); } catch { }
                string detail = wex.Message;
                try
                {
                    using (var er = wex.Response as HttpWebResponse)
                    {
                        if (er != null && er.StatusCode == HttpStatusCode.Gone) detail = UiStr("gc.attachment_revoked_or_expired", "附件已撤回或已过期。");
                        else if (er != null && er.StatusCode == HttpStatusCode.Forbidden) detail = UiStr("gc.attachment_unauthorized", "附件下载凭证已失效或无权下载。");
                    }
                }
                catch { }
                errMsg = detail;
                return false;
            }
            catch (Exception ex)
            {
                try { if (File.Exists(tmpPart)) File.Delete(tmpPart); } catch { }
                errMsg = ex.Message;
                return false;
            }
        }

        private static string MakeGroupChatSafeLocalFileName(string raw)
        {
            string name = string.IsNullOrEmpty(raw) ? "attachment.bin" : raw.Trim();
            foreach (char c in Path.GetInvalidFileNameChars()) name = name.Replace(c, '_');
            name = name.Replace('/', '_').Replace('\\', '_');
            if (name.Length > 120) name = name.Substring(0, 110) + Path.GetExtension(name);
            return name;
        }

        // ==================================================================
        // 一键拉群弹窗与邀请成员弹窗
        // ==================================================================

        private void OpenGroupChatCreateDialog()
        {
            OpenGroupChatCandidatePickerWindow(false);
        }

        private void OpenGroupChatInviteDialog()
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            OpenGroupChatCandidatePickerWindow(true);
        }

        private void OpenGroupChatCandidatePickerWindow(bool inviteMode)
        {
            if (window == null) return;
            try
            {
                var dlg = new Window
                {
                    Title = inviteMode ? UiStr("gc.invite_dialog_title", "邀请成员加入本群") : G.NewRoomTitle,
                    Width = 600,
                    SizeToContent = SizeToContent.Height,
                    MaxHeight = 780,
                    WindowStartupLocation = WindowStartupLocation.CenterOwner,
                    ResizeMode = ResizeMode.NoResize,
                    Background = Brushes.White,
                    Owner = window
                };

                var outer = new StackPanel { Margin = new Thickness(24, 20, 24, 20) };

                // 1. 标题行。
                var titleGrid = new Grid { Margin = new Thickness(0, 0, 0, 14) };
                titleGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                titleGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                titleGrid.Children.Add(GcText(inviteMode ? UiStr("gc.invite_dialog_title", "邀请成员加入本群") : G.NewRoomTitle, 18, GcBrush("#111827"), FontWeights.Bold));
                var closeBtn = GcFlatButton(G.CloseX, 0, Brushes.Transparent, GcBrush("#6B7280"), Brushes.Transparent);
                closeBtn.FontSize = 16;
                closeBtn.Padding = new Thickness(8, 0, 8, 0);
                closeBtn.Click += delegate(object s, RoutedEventArgs e) { dlg.DialogResult = false; dlg.Close(); };
                titleGrid.Children.Add(closeBtn);
                Grid.SetColumn(closeBtn, 1);
                outer.Children.Add(titleGrid);

                // 2. 群名称输入。
                TextBox titleBox = null;
                if (!inviteMode)
                {
                    var tbHost = new Grid { Margin = new Thickness(0, 0, 0, 14) };
                    titleBox = new TextBox
                    {
                        Height = 38, MaxLength = 60, Padding = new Thickness(12, 8, 12, 8), FontSize = 13,
                        VerticalContentAlignment = VerticalAlignment.Center,
                        BorderBrush = GcBrush("#D1D5DB"), BorderThickness = new Thickness(1),
                        FontFamily = new FontFamily("Microsoft YaHei UI, Microsoft YaHei")
                    };
                    var tbHint = GcText(G.GroupNamePlaceholder, 12.5, GcBrush("#9CA3AF"), FontWeights.Normal);
                    tbHint.Margin = new Thickness(12, 0, 0, 0);
                    tbHint.VerticalAlignment = VerticalAlignment.Center;
                    tbHint.IsHitTestVisible = false;
                    tbHost.Children.Add(titleBox);
                    tbHost.Children.Add(tbHint);
                    titleBox.TextChanged += delegate(object s, TextChangedEventArgs e) { tbHint.Visibility = string.IsNullOrEmpty(titleBox.Text) ? Visibility.Visible : Visibility.Collapsed; };
                    titleBox.GotKeyboardFocus += delegate(object s, KeyboardFocusChangedEventArgs e) { tbHint.Visibility = Visibility.Collapsed; };
                    titleBox.LostKeyboardFocus += delegate(object s, KeyboardFocusChangedEventArgs e) { if (string.IsNullOrEmpty(titleBox.Text)) tbHint.Visibility = Visibility.Visible; };
                    outer.Children.Add(tbHost);
                }

                // 3. 选择标题 + 全选在线 / 清空。
                var pickHeader = new Grid { Margin = new Thickness(0, 0, 0, 8) };
                pickHeader.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                pickHeader.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                pickHeader.Children.Add(GcText(G.PickInstances, 13, GcBrush("#1F2937"), FontWeights.Bold));
                var pickBtns = new StackPanel { Orientation = Orientation.Horizontal };
                var allOnlineBtn = GcFlatButton(G.PickAllOnline, 0, Brushes.Transparent, GcBrush("#4F6BFF"), Brushes.Transparent);
                allOnlineBtn.Padding = new Thickness(6, 2, 6, 2);
                pickBtns.Children.Add(allOnlineBtn);
                var clearPickBtn = GcFlatButton(G.ClearPick, 0, Brushes.Transparent, GcBrush("#6B7280"), Brushes.Transparent);
                clearPickBtn.Padding = new Thickness(6, 2, 6, 2);
                clearPickBtn.Margin = new Thickness(8, 0, 0, 0);
                pickBtns.Children.Add(clearPickBtn);
                pickHeader.Children.Add(pickBtns);
                Grid.SetColumn(pickBtns, 1);
                outer.Children.Add(pickHeader);

                // 4. 搜索框。
                var candSearchHost = new Grid { Margin = new Thickness(0, 0, 0, 10) };
                var candSearch = new TextBox
                {
                    Height = 34, Padding = new Thickness(12, 6, 12, 6), FontSize = 12.5,
                    VerticalContentAlignment = VerticalAlignment.Center,
                    Background = GcBrush("#F9FAFB"), BorderBrush = GcBrush("#E5E7EB"), BorderThickness = new Thickness(1),
                    FontFamily = new FontFamily("Microsoft YaHei UI, Microsoft YaHei")
                };
                var candSearchHint = GcText(G.SearchCandidates, 12, GcBrush("#9CA3AF"), FontWeights.Normal);
                candSearchHint.Margin = new Thickness(12, 0, 0, 0);
                candSearchHint.VerticalAlignment = VerticalAlignment.Center;
                candSearchHint.IsHitTestVisible = false;
                candSearchHost.Children.Add(candSearch);
                candSearchHost.Children.Add(candSearchHint);
                candSearch.TextChanged += delegate(object s, TextChangedEventArgs e) { candSearchHint.Visibility = string.IsNullOrEmpty(candSearch.Text) ? Visibility.Visible : Visibility.Collapsed; };
                candSearch.GotKeyboardFocus += delegate(object s, KeyboardFocusChangedEventArgs e) { candSearchHint.Visibility = Visibility.Collapsed; };
                candSearch.LostKeyboardFocus += delegate(object s, KeyboardFocusChangedEventArgs e) { if (string.IsNullOrEmpty(candSearch.Text)) candSearchHint.Visibility = Visibility.Visible; };
                outer.Children.Add(candSearchHost);

                // 状态与候选列表容器。
                var statusText = GcText(G.LoadingCandidates, 12.5, GcBrush("#6B7280"), FontWeights.Normal);
                statusText.Margin = new Thickness(0, 10, 0, 10);
                statusText.TextAlignment = TextAlignment.Center;
                outer.Children.Add(statusText);

                var listScroll = new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Auto, MaxHeight = 300 };
                var listStack = new StackPanel();
                listScroll.Content = listStack;
                listScroll.Visibility = Visibility.Collapsed;
                outer.Children.Add(listScroll);

                // 通用凭据节点折叠区。
                var moreFoldBtn = GcFlatButton(G.MoreCredNodes, 0, Brushes.Transparent, GcBrush("#6B7280"), Brushes.Transparent);
                moreFoldBtn.HorizontalAlignment = HorizontalAlignment.Left;
                moreFoldBtn.FontSize = 11.5;
                moreFoldBtn.Padding = new Thickness(2, 6, 6, 6);
                moreFoldBtn.Margin = new Thickness(0, 4, 0, 4);
                outer.Children.Add(moreFoldBtn);

                var morePanel = new Border
                {
                    BorderBrush = GcBrush("#E5E7EB"), BorderThickness = new Thickness(1), CornerRadius = GcCorners(8),
                    Padding = new Thickness(8), Margin = new Thickness(0, 0, 0, 8), Visibility = Visibility.Collapsed, MaxHeight = 180
                };
                var moreScroll = new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
                var moreStack = new StackPanel();
                moreScroll.Content = moreStack;
                morePanel.Child = moreScroll;
                morePanel.Visibility = Visibility.Collapsed;
                outer.Children.Add(morePanel);

                // 已选摘要胶囊。
                var summaryPill = new Border { Background = GcBrush("#EEF2FF"), CornerRadius = GcCorners(12), Padding = new Thickness(12, 6, 12, 6), Margin = new Thickness(0, 6, 0, 12), HorizontalAlignment = HorizontalAlignment.Center };
                var summaryText = GcInlineText(G.SelectedSummaryPrefix + "0" + G.SelectedSummarySuffix, 12, GcBrush("#4338CA"), FontWeights.Medium);
                summaryPill.Child = summaryText;
                outer.Children.Add(summaryPill);

                // 权限说明卡片（浅蓝紫 #EEF2FF）。
                var permCard = new Border { Background = GcBrush("#EEF2FF"), CornerRadius = GcCorners(10), Padding = new Thickness(14, 12, 14, 12), Margin = new Thickness(0, 0, 0, 10) };
                var permStack = new StackPanel();

                var grantMsgBox = new CheckBox { IsChecked = true, Content = G.GrantMessageLabel, FontSize = 13, FontWeight = FontWeights.SemiBold, Foreground = GcBrush("#1F2937"), VerticalAlignment = VerticalAlignment.Center };
                permStack.Children.Add(grantMsgBox);
                var gmHint = GcText(G.GrantMessageHint, 11.5, GcBrush("#6B7280"), FontWeights.Normal);
                gmHint.Margin = new Thickness(24, 3, 0, 10);
                permStack.Children.Add(gmHint);

                var grantDelBox = new CheckBox { IsChecked = false, Content = G.GrantDelegateLabel, FontSize = 13, FontWeight = FontWeights.Medium, Foreground = GcBrush("#374151"), VerticalAlignment = VerticalAlignment.Center };
                permStack.Children.Add(grantDelBox);
                var gdHint = GcText(G.GrantDelegateHint, 11.5, GcBrush("#6B7280"), FontWeights.Normal);
                gdHint.Margin = new Thickness(24, 3, 0, 0);
                permStack.Children.Add(gdHint);

                permCard.Child = permStack;
                outer.Children.Add(permCard);

                // 高级折叠区（允许查看历史）。
                var advFoldBtn = GcFlatButton(UiStr("gc.advanced_history_fold", "高级选项（入群历史可见性） ▾"), 0, Brushes.Transparent, GcBrush("#6B7280"), Brushes.Transparent);
                advFoldBtn.HorizontalAlignment = HorizontalAlignment.Left;
                advFoldBtn.FontSize = 11.5;
                advFoldBtn.Padding = new Thickness(2, 2, 6, 4);
                outer.Children.Add(advFoldBtn);
                var advPanel = new StackPanel { Visibility = Visibility.Collapsed, Margin = new Thickness(6, 0, 0, 10) };
                var historyFullBox = new CheckBox { IsChecked = false, Content = G.AllowNewViewHistory, FontSize = 12, Foreground = GcBrush("#4B5563") };
                advPanel.Children.Add(historyFullBox);
                outer.Children.Add(advPanel);
                advFoldBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    advPanel.Visibility = advPanel.Visibility == Visibility.Visible ? Visibility.Collapsed : Visibility.Visible;
                };
                if (inviteMode)
                {
                    permCard.Visibility = Visibility.Collapsed;
                    advFoldBtn.Visibility = Visibility.Collapsed;
                    advPanel.Visibility = Visibility.Collapsed;
                }

                // 底部错误提示。
                var errorText = GcText("", 12, GcBrush("#DC2626"), FontWeights.Normal);
                errorText.Margin = new Thickness(0, 0, 0, 6);
                errorText.Visibility = Visibility.Collapsed;
                outer.Children.Add(errorText);

                // 底部操作行。
                var footer = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 8, 0, 0) };
                var cancelBtn = GcFlatButton(G.Cancel, 0, Brushes.White, GcBrush("#374151"), GcBrush("#D1D5DB"));
                cancelBtn.Width = 84;
                cancelBtn.Height = 38;
                cancelBtn.Click += delegate(object s, RoutedEventArgs e) { dlg.DialogResult = false; dlg.Close(); };
                footer.Children.Add(cancelBtn);

                var createBtn = GcFlatButton(inviteMode ? UiStr("gc.invite_submit_btn", "邀请并加入群聊") : G.CreateAndEnter, 0, GcBrush("#4F6BFF"), Brushes.White, GcBrush("#4F6BFF"));
                createBtn.Width = 164;
                createBtn.Height = 38;
                createBtn.Margin = new Thickness(12, 0, 0, 0);
                createBtn.FontWeight = FontWeights.SemiBold;
                createBtn.IsEnabled = false;
                footer.Children.Add(createBtn);
                outer.Children.Add(footer);

                dlg.Content = outer;

                // 候选状态与刷新逻辑。
                var candidates = new List<Dictionary<string, object>>();
                var checkMap = new Dictionary<CheckBox, Dictionary<string, object>>();
                var groupCountLabels = new List<TextBlock>();
                var groupRowItems = new List<KeyValuePair<string, StackPanel>>();
                    var kindTotalInGroup = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);

                Action updateSelectionUi = delegate
                {
                    int selectedInstances = 0;
                    foreach (var kv in checkMap)
                    {
                        if (kv.Key.IsChecked == true) selectedInstances++;
                    }
                    int selectedCred = 0;
                    foreach (UIElement el in moreStack.Children)
                    {
                        var cb = el as CheckBox;
                        if (cb != null && cb.IsChecked == true) selectedCred++;
                    }
                    summaryText.Text = G.SelectedSummaryPrefix + (selectedInstances + selectedCred).ToString(CultureInfo.InvariantCulture) + G.SelectedSummarySuffix;
                    createBtn.IsEnabled = (selectedInstances + selectedCred) >= 1;
                };

                Action renderCandidateRows = delegate
                {
                    listStack.Children.Clear();
                    groupCountLabels.Clear();
                    groupRowItems.Clear();
                    kindTotalInGroup.Clear();
                    string filter = (candSearch.Text ?? "").Trim().ToLowerInvariant();

                    var grouped = new Dictionary<string, List<Dictionary<string, object>>>(StringComparer.OrdinalIgnoreCase);
                    foreach (var inst in candidates)
                    {
                        string k = GroupChatJsonStr(inst, "kind", "other");
                        if (!grouped.ContainsKey(k)) grouped[k] = new List<Dictionary<string, object>>();
                        grouped[k].Add(inst);
                    }
                    foreach (var kv in grouped)
                        kindTotalInGroup[kv.Key] = kv.Value.Count;

                    var orderedKinds = new List<string>();
                    string[] priority = { "codex", "claude-code", "claude", "antigravity", "cursor" };
                    foreach (string p in priority) if (grouped.ContainsKey(p) && !orderedKinds.Contains(p)) orderedKinds.Add(p);
                    var restKeys = new List<string>(grouped.Keys);
                    restKeys.Sort(StringComparer.OrdinalIgnoreCase);
                    foreach (string rk in restKeys) if (!orderedKinds.Contains(rk)) orderedKinds.Add(rk);

                    foreach (string kind in orderedKinds)
                    {
                        var items = grouped[kind];
                        var visibleItems = new List<Dictionary<string, object>>();
                        foreach (var inst in items)
                        {
                            string al = GroupChatJsonStr(inst, "alias", "");
                            if (!string.IsNullOrEmpty(filter) && !al.ToLowerInvariant().Contains(filter) && !kind.ToLowerInvariant().Contains(filter))
                                continue;
                            visibleItems.Add(inst);
                        }
                        if (visibleItems.Count == 0) continue;

                        string headerTitle = GroupChatKindDisplayName(kind);
                        var gHeaderGrid = new Grid { Margin = new Thickness(0, 8, 0, 4) };
                        gHeaderGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                        gHeaderGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                        gHeaderGrid.Children.Add(GcText(headerTitle, 12, GcBrush("#6B7280"), FontWeights.SemiBold));
                        var gcLabel = GcInlineText(UiFmt("gc.selected_count_fmt", "已选 {0}/{1}", 0, visibleItems.Count), 11, GcBrush("#9CA3AF"), FontWeights.Normal);
                        gHeaderGrid.Children.Add(gcLabel);
                        Grid.SetColumn(gcLabel, 1);
                        listStack.Children.Add(gHeaderGrid);

                        var cardList = new StackPanel();
                        cardList.Margin = new Thickness(0, 0, 0, 6);
                        foreach (var inst in visibleItems)
                        {
                            string ik = GroupChatJsonStr(inst, "kind", kind);
                            string alias = GroupChatJsonStr(inst, "alias", GroupChatJsonStr(inst, "display_name", ik));
                            bool online = GroupChatJsonBool(inst, "online", false);
                            string capturedKind = ik;
                            int instanceNumber = items.IndexOf(inst) + 1;
                            // 同 kind 多实例显示稳定数字角标（不随搜索过滤重排），同 kind 仅 1 实例不显示数字。
                            int totalForKind = kindTotalInGroup.ContainsKey(ik) ? kindTotalInGroup[ik] : 1;
                            bool showNum = totalForKind > 1;

                            var rowBorder = new Border
                            {
                                Background = Brushes.White,
                                BorderBrush = GcBrush("#E5E7EB"),
                                BorderThickness = new Thickness(1),
                                CornerRadius = GcCorners(8),
                                Padding = new Thickness(10, 7, 12, 7),
                                Margin = new Thickness(0, 0, 0, 5),
                                MinHeight = 48
                            };
                            var rowGrid = new Grid();
                            rowGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                            rowGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                            rowGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                            rowGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                            var cb = new CheckBox { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 0), Tag = inst };
                            // 默认勾选在线实例（与确认效果图一致，离线可手动勾选预拉）。
                            bool defaultCheck = GroupChatJsonBool(inst, "online", false);
                            cb.IsChecked = defaultCheck;
                            checkMap[cb] = inst;
                            cb.Click += delegate(object s, RoutedEventArgs e)
                            {
                                RefreshCandidateGroupCounts(groupRowItems, groupCountLabels);
                                updateSelectionUi();
                            };
                            rowGrid.Children.Add(cb);

                            var avatarHost = BuildGroupChatBrandAvatar(capturedKind, 28, showNum, instanceNumber, GroupChatStatusColor(online ? "online" : "offline"), true);
                            avatarHost.Margin = new Thickness(0, 0, 10, 0);
                            avatarHost.VerticalAlignment = VerticalAlignment.Center;
                            rowGrid.Children.Add(avatarHost);
                            Grid.SetColumn(avatarHost, 1);

                            var infoSp = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
                            infoSp.Children.Add(GcInlineText(alias, 12.5, GcBrush("#111827"), FontWeights.SemiBold));
                            string subLine = GroupChatKindDisplayName(capturedKind) + (online ? "" : G.OfflinePrepullSuffix);
                            infoSp.Children.Add(GcInlineText(subLine, 10.5, GcBrush("#9CA3AF"), FontWeights.Normal));
                            rowGrid.Children.Add(infoSp);
                            Grid.SetColumn(infoSp, 2);

                            var onlineRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                            onlineRow.Children.Add(new System.Windows.Shapes.Ellipse { Width = 7, Height = 7, Fill = GroupChatStatusColor(online ? "online" : "offline"), Margin = new Thickness(0, 0, 5, 0) });
                            onlineRow.Children.Add(GcInlineText(online ? G.PickKindOnline : G.PickKindOffline, 11.5, online ? GcBrush("#16A34A") : GcBrush("#9CA3AF"), FontWeights.Normal));
                            rowGrid.Children.Add(onlineRow);
                            Grid.SetColumn(onlineRow, 3);

                            // 整行点击切换勾选。
                            var capturedCb = cb;
                            rowBorder.MouseLeftButtonUp += delegate(object s, MouseButtonEventArgs e)
                            {
                                if (e.OriginalSource is CheckBox) return;
                                capturedCb.IsChecked = capturedCb.IsChecked != true;
                                RefreshCandidateGroupCounts(groupRowItems, groupCountLabels);
                                updateSelectionUi();
                            };
                            rowBorder.Child = rowGrid;
                            cardList.Children.Add(rowBorder);
                            groupRowItems.Add(new KeyValuePair<string, StackPanel>(kind, cardList));
                        }
                        listStack.Children.Add(cardList);
                        groupCountLabels.Add(gcLabel);
                    }
                    if (listStack.Children.Count == 0)
                    {
                        listStack.Children.Add(GcText(UiStr("gc.no_matching_candidates", "未找到匹配的多接口实例。可在「多接口实例」页先添加实例配置，或点击重试刷新。"), 12, GcBrush("#6B7280"), FontWeights.Normal));
                    }
                    RefreshCandidateGroupCounts(groupRowItems, groupCountLabels);
                    updateSelectionUi();
                };

                allOnlineBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    foreach (var kv in checkMap)
                        if (GroupChatJsonBool(kv.Value, "online", false)) kv.Key.IsChecked = true;
                    RefreshCandidateGroupCounts(groupRowItems, groupCountLabels);
                    updateSelectionUi();
                };
                clearPickBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    foreach (var kv in checkMap) kv.Key.IsChecked = false;
                    foreach (UIElement el in moreStack.Children) { var cb = el as CheckBox; if (cb != null) cb.IsChecked = false; }
                    RefreshCandidateGroupCounts(groupRowItems, groupCountLabels);
                    updateSelectionUi();
                };
                candSearch.TextChanged += delegate(object s, TextChangedEventArgs e)
                {
                    if (candidates.Count > 0) renderCandidateRows();
                };
                moreFoldBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    morePanel.Visibility = morePanel.Visibility == Visibility.Visible ? Visibility.Collapsed : Visibility.Visible;
                };

                // 异步加载候选源 room/candidate-instances（绝不拿 nodes 冒充主候选）。
                Func<bool> loadCandidates = null;
                loadCandidates = delegate
                {
                    statusText.Text = G.LoadingCandidates;
                    statusText.Foreground = GcBrush("#6B7280");
                    statusText.Visibility = Visibility.Visible;
                    listScroll.Visibility = Visibility.Collapsed;
                    Task.Run(delegate
                    {
                        Dictionary<string, object> resp = null;
                        bool ok = PostGroupChatRoute("room/candidate-instances", new Dictionary<string, object> { { "include_offline", true } }, out resp);
                        // 折叠区通用凭据节点只来自现有快照，不冒充主候选列表。
                        if (window != null)
                        {
                            window.Dispatcher.BeginInvoke(new Action(delegate
                            {
                                try
                                {
                                    if (!ok || resp == null)
                                    {
                                        statusText.Visibility = Visibility.Visible;
                                        statusText.Foreground = GcBrush("#DC2626");
                                        statusText.Text = G.CandidatesFailed + UiStr("gc.click_retry_suffix", "（点击重试）");
                                        statusText.Cursor = Cursors.Hand;
                                        return;
                                    }
                                    candidates.Clear();
                                    candidates.AddRange(GroupChatJsonDictList(resp, "instances"));
                                    checkMap.Clear();
                                    statusText.Visibility = Visibility.Collapsed;
                                    listScroll.Visibility = Visibility.Visible;

                                    // 填充分组内同 kind 序号前先重置计数（序号按每组内顺序稳定）。
                                    renderCandidateRows();

                                    // 通用凭据节点折叠区（默认收起）。
                                    moreStack.Children.Clear();
                                    var nodes = lastInteropSnapshot != null ? GroupChatJsonListLoose(lastInteropSnapshot, "nodes") : new List<Dictionary<string, object>>();
                                    foreach (var node in nodes)
                                    {
                                        string fp = GroupChatJsonStr(node, "fingerprint", "");
                                        if (string.IsNullOrEmpty(fp)) continue;
                                        string name = GroupChatJsonStr(node, "display_name", fp);
                                        var cb = new CheckBox { Content = name + " (cred:" + fp.Substring(0, Math.Min(8, fp.Length)) + ")", Margin = new Thickness(2, 3, 2, 3), Tag = "cred:" + fp, FontSize = 11.5 };
                                        cb.Click += delegate(object s, RoutedEventArgs e) { updateSelectionUi(); };
                                        moreStack.Children.Add(cb);
                                    }
                                    updateSelectionUi();
                                }
                                catch (Exception ex)
                                {
                                    statusText.Text = G.CandidatesFailed + "：" + ex.Message;
                                }
                            }));
                        }
                    });
                    return true;
                };
                // 上面 renderCandidateRows 内按可见列表顺序递增 instanceNumber，需保证 group 内序号在过滤后稳定：
                statusText.MouseLeftButtonUp += delegate(object s, MouseButtonEventArgs e) { loadCandidates(); };
                dlg.Loaded += delegate(object s, RoutedEventArgs e) { loadCandidates(); };

                createBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    var instanceRefs = new List<Dictionary<string, object>>();
                    foreach (var kv in checkMap)
                    {
                        if (kv.Key.IsChecked != true) continue;
                        var d = new Dictionary<string, object>
                        {
                            { "kind", GroupChatJsonStr(kv.Value, "kind", "") },
                            { "profile", GroupChatJsonStr(kv.Value, "profile", "") }
                        };
                        string alias = GroupChatJsonStr(kv.Value, "alias", "");
                        if (!string.IsNullOrEmpty(alias)) d["alias"] = alias;
                        instanceRefs.Add(d);
                    }
                    var extraMemberKeys = new List<string>();
                    foreach (UIElement el in moreStack.Children)
                    {
                        var cb = el as CheckBox;
                        if (cb != null && cb.IsChecked == true && cb.Tag != null) extraMemberKeys.Add(cb.Tag.ToString());
                    }

                    bool wantDelegate = !inviteMode && grantDelBox.IsChecked == true;
                    if (wantDelegate)
                    {
                        var rc = MessageBox.Show(window, G.DelegateRiskBody, G.DelegateRiskTitle, MessageBoxButton.YesNo, MessageBoxImage.Warning);
                        if (rc != MessageBoxResult.Yes) return;
                    }

                    bool grantMessage = grantMsgBox.IsChecked == true;
                    string rawTitle = titleBox != null ? (titleBox.Text ?? "").Trim() : "";
                    createBtn.IsEnabled = false;
                    createBtn.Content = G.Creating;
                    errorText.Visibility = Visibility.Collapsed;

                    if (inviteMode)
                    {
                        var mrefs = new List<string>();
                        foreach (var ir in instanceRefs)
                            mrefs.Add("inst:" + GroupChatJsonStr(ir, "kind", "") + ":" + GroupChatJsonStr(ir, "profile", ""));
                        mrefs.AddRange(extraMemberKeys);
                        string targetRid = currentRoomId;
                        Task.Run(delegate
                        {
                            Dictionary<string, object> body = new Dictionary<string, object> { { "room_id", targetRid }, { "member_refs", mrefs.ToArray() } };
                            Dictionary<string, object> resp = null;
                            bool ok = PostGroupChatRoute("room/invite", body, out resp);
                            window.Dispatcher.BeginInvoke(new Action(delegate
                            {
                                if (ok && resp != null)
                                {
                                    dlg.DialogResult = true;
                                    dlg.Close();
                                    RefreshGroupChatRoomList(false);
                                    RefreshGroupChatIncremental(true);
                                }
                                else
                                {
                                    createBtn.IsEnabled = true;
                                    createBtn.Content = UiStr("gc.invite_submit_btn", "邀请并加入群聊");
                                    errorText.Text = RespGroupChatError(resp, UiStr("gc.invite_failed", "邀请成员失败。"));
                                    errorText.Visibility = Visibility.Visible;
                                }
                            }));
                        });
                        return;
                    }

                    var createBody = new Dictionary<string, object>
                    {
                        { "instance_refs", instanceRefs.ToArray() },
                        { "member_keys", extraMemberKeys.ToArray() },
                        { "grant_matrix_message", grantMessage },
                        { "grant_matrix_delegate", wantDelegate },
                        { "shared_files_enabled", true },
                        { "auto_title", true }
                    };
                    if (!string.IsNullOrEmpty(rawTitle)) createBody["title"] = rawTitle;
                    if (historyFullBox.IsChecked == true) createBody["history_visibility"] = "full";
                    else createBody["history_visibility"] = "from_join";

                    Task.Run(delegate
                    {
                        Dictionary<string, object> resp = null;
                        // 普通 message 拉群全程唯一确认、绝不弹二次确认框。
                        bool ok = PostGroupChatRoute("room/create", createBody, out resp);
                        window.Dispatcher.BeginInvoke(new Action(delegate
                        {
                            try
                            {
                                if (ok && resp != null && !string.IsNullOrEmpty(GroupChatJsonStr(resp, "room_id", "")))
                                {
                                    string newRid = GroupChatJsonStr(resp, "room_id", "");
                                    dlg.DialogResult = true;
                                    dlg.Close();
                                    OpenGroupChatRoom(newRid);
                                    RefreshGroupChatRoomList(false);
                                    if (roomInputText != null) roomInputText.Dispatcher.BeginInvoke(new Action(delegate { try { roomInputText.Focus(); } catch { } }), DispatcherPriority.Input);
                                }
                                else
                                {
                                    createBtn.IsEnabled = true;
                                    createBtn.Content = G.CreateAndEnter;
                                    errorText.Text = RespGroupChatError(resp, UiStr("gc.create_room_failed", "创建群聊失败，所有成员与矩阵边已整体回滚。"));
                                    errorText.Visibility = Visibility.Visible;
                                }
                            }
                            catch (Exception ex)
                            {
                                createBtn.IsEnabled = true;
                                createBtn.Content = G.CreateAndEnter;
                                errorText.Text = ex.Message;
                                errorText.Visibility = Visibility.Visible;
                            }
                        }));
                    });
                };

                dlg.ShowDialog();
            }
            catch (Exception ex)
            {
                try { ShowCollabFeedback(ex.Message, SemanticTone.Error); } catch { }
            }
        }

        private static void RefreshCandidateGroupCounts(List<KeyValuePair<string, StackPanel>> groupRowItems, List<TextBlock> labels)
        {
            // 每组仅有一个对应 label 的顺序列表：按首次出现的组聚合刷新。
            var distinctOrder = new List<string>();
            foreach (var kv in groupRowItems)
                if (!distinctOrder.Contains(kv.Key)) distinctOrder.Add(kv.Key);
            int n = Math.Min(distinctOrder.Count, labels.Count);
            for (int gi = 0; gi < n; gi++)
            {
                string gKey = distinctOrder[gi];
                StackPanel panel = null;
                foreach (var kv in groupRowItems) if (string.Equals(kv.Key, gKey, StringComparison.OrdinalIgnoreCase)) { panel = kv.Value; break; }
                if (panel == null || labels[gi] == null) continue;
                int total = 0, checkedCnt = 0;
                foreach (UIElement el in panel.Children)
                {
                    var bd = el as Border;
                    if (bd == null) continue;
                    var cb = FindGroupChatCheckBoxInTree(bd);
                    if (cb != null)
                    {
                        total++;
                        if (cb.IsChecked == true) checkedCnt++;
                    }
                }
                labels[gi].Text = UiFmt("gc.selected_count_fmt", "已选 {0}/{1}", checkedCnt, total);
            }
        }

        private static CheckBox FindGroupChatCheckBoxInTree(DependencyObject root)
        {
            if (root == null) return null;
            var direct = root as CheckBox;
            if (direct != null) return direct;
            int count = VisualTreeHelper.GetChildrenCount(root);
            for (int i = 0; i < count; i++)
            {
                var found = FindGroupChatCheckBoxInTree(VisualTreeHelper.GetChild(root, i));
                if (found != null) return found;
            }
            return null;
        }

        private static string GroupChatKindDisplayName(string kind)
        {
            string k = (kind ?? "").ToLowerInvariant();
            if (k == "codex") return "Codex";
            if (k == "claude-code" || k == "claude") return "Claude Code";
            if (k == "antigravity") return "Antigravity";
            if (k == "cursor") return "Cursor";
            if (k == "muse") return "Muse";
            if (string.IsNullOrEmpty(kind)) return UiStr("gc.other_group", "其他");
            return char.ToUpperInvariant(kind[0]) + kind.Substring(1);
        }

        // ==================================================================
        // 成员抽屉、群设置与远程准入（§5.2.5）
        // ==================================================================

        private void RenderGroupChatDrawerMembers()
        {
            if (roomDrawerMembersStack == null) return;
            roomDrawerMembersStack.Children.Clear();
            foreach (var m in roomCurrentMembers)
            {
                var captured = m;
                string mk = GroupChatJsonStr(m, "member_key", "");
                string alias = GroupChatJsonStr(m, "alias", mk);
                string role = GroupChatJsonStr(m, "role", "member");
                bool isRemote = GroupChatJsonStr(m, "member_kind", "") == "remote";
                string ps = GroupChatJsonStr(m, "presence_state", "offline");
                string kind = ResolveGroupChatMemberKind(mk, alias, GroupChatJsonStr(m, "member_kind", ""));
                int idx = roomKindIndexMap.ContainsKey(mk) ? roomKindIndexMap[mk] : 1;
                int tot = roomKindTotalMap.ContainsKey(kind) ? roomKindTotalMap[kind] : 1;

                var card = new Border { BorderBrush = GcBrush("#F3F4F6"), BorderThickness = new Thickness(0, 0, 0, 1), Padding = new Thickness(0, 6, 0, 6) };
                var g = new Grid();
                g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                var av = BuildGroupChatBrandAvatar(kind, 24, tot > 1, idx, GroupChatStatusColor(ps), true);
                av.Margin = new Thickness(0, 0, 8, 0);
                g.Children.Add(av);

                var sp = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
                sp.Children.Add(GcInlineText(alias, 12, GcBrush("#1F2937"), FontWeights.SemiBold));
                string roleLabel = isRemote ? UiStr("webmcp.group.member_web_tag", "网页 · 全工具") : (role == "owner" || role == "admin" ? G.AdminRole : G.MemberRole);
                sp.Children.Add(GcInlineText(roleLabel + " · " + ps, 10, GcBrush("#6B7280"), FontWeights.Normal));
                g.Children.Add(sp);
                Grid.SetColumn(sp, 1);

                if (mk != "local_user" && !isRemote)
                {
                    var menuBtn = GcFlatButton("⋯", 0, Brushes.Transparent, GcBrush("#4B5563"), Brushes.Transparent);
                    menuBtn.Padding = new Thickness(6, 0, 6, 0);
                    menuBtn.MinHeight = 24;
                    var cm = new ContextMenu();
                    var adminItem = new MenuItem { Header = G.SetAdmin };
                    adminItem.Click += delegate(object s, RoutedEventArgs e) { ChangeGroupChatMemberRole(captured, "admin"); };
                    cm.Items.Add(adminItem);
                    var memberItem = new MenuItem { Header = G.SetMember };
                    memberItem.Click += delegate(object s, RoutedEventArgs e) { ChangeGroupChatMemberRole(captured, "member"); };
                    cm.Items.Add(memberItem);
                    cm.Items.Add(new Separator());
                    var kickItem = new MenuItem { Header = G.KickMember };
                    kickItem.Click += delegate(object s, RoutedEventArgs e) { ConfirmAndKickGroupChatMember(captured); };
                    cm.Items.Add(kickItem);
                    menuBtn.Click += delegate(object s, RoutedEventArgs e)
                    {
                        cm.PlacementTarget = menuBtn;
                        cm.Placement = PlacementMode.Bottom;
                        cm.IsOpen = true;
                    };
                    g.Children.Add(menuBtn);
                    Grid.SetColumn(menuBtn, 2);
                }
                card.Child = g;
                roomDrawerMembersStack.Children.Add(card);
            }
            LoadGroupChatRemotePrincipalsIntoDrawer();
        }

        private void ChangeGroupChatMemberRole(Dictionary<string, object> member, string newRole)
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            string mk = GroupChatJsonStr(member, "member_key", "");
            string rid = currentRoomId;
            Task.Run(delegate
            {
                var body = new Dictionary<string, object> { { "room_id", rid }, { "member_key", mk }, { "role", newRole } };
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/role", body, out resp);
                if (window != null)
                {
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (!ok) ShowGroupChatInputError(RespGroupChatError(resp, UiStr("gc.role_change_failed", "修改角色失败。")));
                        RefreshGroupChatMembersOnly();
                    }));
                }
            });
        }

        private void ConfirmAndKickGroupChatMember(Dictionary<string, object> member)
        {
            string mk = GroupChatJsonStr(member, "member_key", "");
            string alias = GroupChatJsonStr(member, "alias", mk);
            if (string.IsNullOrEmpty(currentRoomId)) return;
            var r = MessageBox.Show(window, G.KickConfirmPrefix + alias + G.KickConfirmSuffix, UiStr("gc.kick_confirm_title", "移出成员确认"), MessageBoxButton.YesNo, MessageBoxImage.Warning);
            if (r != MessageBoxResult.Yes) return;
            string rid = currentRoomId;
            Task.Run(delegate
            {
                var body = new Dictionary<string, object> { { "room_id", rid }, { "member_key", mk } };
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/kick", body, out resp);
                if (window != null)
                {
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (!ok) ShowGroupChatInputError(RespGroupChatError(resp, UiStr("gc.kick_failed", "移出成员失败。")));
                        RefreshGroupChatMembersOnly();
                        RefreshGroupChatIncremental(true);
                    }));
                }
            });
        }

        private void RefreshGroupChatMembersOnly()
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            string rid = currentRoomId;
            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/members", new Dictionary<string, object> { { "room_id", rid } }, out resp);
                if (window != null && ok && resp != null)
                {
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        try { ApplyGroupChatMembersCapsuleDataOnly(GroupChatJsonDictList(resp, "members")); RenderGroupChatDrawerMembers(); } catch { }
                    }));
                }
            });
        }

        private void CallGroupChatGrantMatrix(bool fromDialog)
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            string rid = currentRoomId;
            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/grant-matrix", new Dictionary<string, object> { { "room_id", rid } }, out resp);
                if (window != null)
                {
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (ok)
                        {
                            if (roomMatrixBanner != null) roomMatrixBanner.Visibility = Visibility.Collapsed;
                            if (!fromDialog) ShowCollabFeedback(UiStr("gc.grant_matrix_ok", "已补齐本群 message 互通矩阵边。"), SemanticTone.Ok);
                            RefreshGroupChatIncremental(true);
                        }
                        else
                        {
                            ShowGroupChatInputError(RespGroupChatError(resp, UiStr("gc.grant_matrix_failed", "补齐互通失败。")));
                        }
                    }));
                }
            });
        }

        private void CallGroupChatRevokeMatrix()
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            var r = MessageBox.Show(window, G.RevokeMatrixConfirm, UiStr("gc.revoke_matrix_title", "撤销互通确认"), MessageBoxButton.YesNo, MessageBoxImage.Warning);
            if (r != MessageBoxResult.Yes) return;
            string rid = currentRoomId;
            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/revoke-matrix", new Dictionary<string, object> { { "room_id", rid } }, out resp);
                if (window != null)
                {
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (ok) ShowCollabFeedback(UiStr("gc.revoke_matrix_ok", "已撤销本群开通的 message 互通边。"), SemanticTone.Ok);
                        else ShowGroupChatInputError(RespGroupChatError(resp, UiStr("gc.revoke_matrix_failed", "撤销互通失败。")));
                    }));
                }
            });
        }

        private void ToggleGroupChatRemoteAllow(bool currentAllow)
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            bool target = !currentAllow;
            if (target)
            {
                // 必须显式确认外部云端模型出境提示后才开启；未确认时绝不调用接口。
                var r = MessageBox.Show(window, G.RemoteAllowConfirmBody, G.RemoteAllowConfirmTitle, MessageBoxButton.YesNo, MessageBoxImage.Warning);
                if (r != MessageBoxResult.Yes) return;
            }
            string rid = currentRoomId;
            Task.Run(delegate
            {
                var body = new Dictionary<string, object>
                {
                    { "room_id", rid },
                    { "enabled", target },
                    { "confirm_remote_context_export", target }
                };
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/remote-allow", body, out resp);
                if (window != null)
                {
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (!ok) ShowGroupChatInputError(RespGroupChatError(resp, UiStr("gc.remote_toggle_failed", "修改远程准入开关失败。")));
                        RefreshGroupChatRoomList(false);
                        RefreshGroupChatMembersOnly();
                    }));
                }
            });
        }

        private void LoadGroupChatRemotePrincipalsIntoDrawer()
        {
            if (roomDrawerRemoteStack == null || string.IsNullOrEmpty(currentRoomId)) return;
            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/remote-principals", new Dictionary<string, object>(), out resp);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    try
                    {
                        roomDrawerRemoteStack.Children.Clear();
                        if (!ok || resp == null) return;
                        var principals = GroupChatJsonDictList(resp, "principals");
                        foreach (var p in principals)
                        {
                            if (GroupChatJsonStr(p, "status", "active") != "active") continue;
                            string pk = GroupChatJsonStr(p, "principal_key", "");
                            string inviteRef = GroupChatJsonStr(p, "invite_ref", "");
                            if (string.IsNullOrEmpty(inviteRef)) inviteRef = GroupChatJsonStr(p, "member_key", "");
                            if (string.IsNullOrEmpty(inviteRef)) inviteRef = pk;
                            string alias = GroupChatJsonStr(p, "alias", GroupChatJsonStr(p, "client_name", pk));
                            if (string.IsNullOrEmpty(inviteRef)) continue;
                            string plat = GroupChatJsonStr(p, "platform", "generic_remote");
                            string prefix = UiStr("gc.cloud_prefix", "云端：");
                            if (plat == "gemini_web") prefix = UiStr("webmcp.group.drawer_prefix_gemini", "Gemini 网页：");
                            else if (plat == "claude_web") prefix = UiStr("webmcp.group.drawer_prefix_claude", "Claude 网页：");
                            else if (plat == "meta_muse") prefix = UiStr("webmcp.group.drawer_prefix_muse", "Muse 云端：");
                            var row = new Grid { Margin = new Thickness(0, 4, 0, 0) };
                            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                            row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                            row.Children.Add(GcInlineText(prefix + alias, 10.5, GcBrush("#4338CA"), FontWeights.Normal));
                            var pullBtn = GcFlatButton(G.PullPrincipalIn, 0, GcBrush("#EEF2FF"), GcBrush("#4338CA"), GcBrush("#E0E7FF"));
                            pullBtn.Padding = new Thickness(5, 1, 5, 1);
                            pullBtn.FontSize = 10;
                            pullBtn.MinHeight = 22;
                            string capturedPk = inviteRef;
                            pullBtn.Click += delegate(object s, RoutedEventArgs e) { InviteGroupChatRemotePrincipal(capturedPk); };
                            row.Children.Add(pullBtn);
                            Grid.SetColumn(pullBtn, 1);
                            roomDrawerRemoteStack.Children.Add(row);
                        }
                    }
                    catch { }
                }));
            });
        }

        private void InviteGroupChatRemotePrincipal(string principalKey)
        {
            if (string.IsNullOrEmpty(currentRoomId) || string.IsNullOrEmpty(principalKey)) return;
            string rid = currentRoomId;
            Task.Run(delegate
            {
                var body = new Dictionary<string, object> { { "room_id", rid }, { "member_key", principalKey } };
                Dictionary<string, object> resp = null;
                bool ok = PostGroupChatRoute("room/invite", body, out resp);
                if (window != null)
                {
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (!ok) ShowGroupChatInputError(RespGroupChatError(resp, UiStr("gc.pull_remote_failed", "拉入远程主体失败（需先开启本群远程准入）。")));
                        else if (resp != null && GroupChatJsonBool(resp, "scheduled", false)) ShowCollabFeedback(UiStr("webmcp.inst.pull_scheduled_ok", "已预约拉入，该网页成员首次同步群消息时将自动入群。"), SemanticTone.Ok);
                        else ShowCollabFeedback(UiStr("gc.pull_remote_ok", "已拉入远程主体。"), SemanticTone.Ok);
                        RefreshGroupChatMembersOnly();
                    }));
                }
            });
        }

        private void OpenGroupChatRenameDialog()
        {
            if (string.IsNullOrEmpty(currentRoomId)) return;
            try
            {
                var dlg = new Window { Title = G.RenameRoomTitle, Width = 380, SizeToContent = SizeToContent.Height, WindowStartupLocation = WindowStartupLocation.CenterOwner, ResizeMode = ResizeMode.NoResize, Background = Brushes.White, Owner = window };
                var sp = new StackPanel { Margin = new Thickness(20) };
                sp.Children.Add(GcText(G.RoomNameLabel, 12, GcBrush("#374151"), FontWeights.SemiBold));
                var tb = new TextBox { Text = roomLastKnownTitle, Height = 36, Margin = new Thickness(0, 6, 0, 14), Padding = new Thickness(8, 6, 8, 6), MaxLength = 60, FontSize = 13 };
                sp.Children.Add(tb);
                var saveBtn = GcFlatButton(G.Save, 0, GcBrush("#4F6BFF"), Brushes.White, GcBrush("#4F6BFF"));
                saveBtn.Width = 96;
                saveBtn.Height = 34;
                saveBtn.HorizontalAlignment = HorizontalAlignment.Right;
                string rid = currentRoomId;
                saveBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    string t = (tb.Text ?? "").Trim();
                    if (t.Length == 0) { dlg.Close(); return; }
                    Task.Run(delegate
                    {
                        Dictionary<string, object> resp = null;
                        bool ok = PostGroupChatRoute("room/settings", new Dictionary<string, object> { { "room_id", rid }, { "title", t } }, out resp);
                        window.Dispatcher.BeginInvoke(new Action(delegate
                        {
                            dlg.Close();
                            if (ok) { roomLastKnownTitle = t; roomHeaderTitleText.Text = t; RefreshGroupChatRoomList(false); }
                            else ShowGroupChatInputError(RespGroupChatError(resp, UiStr("gc.rename_failed", "重命名失败。")));
                        }));
                    });
                };
                sp.Children.Add(saveBtn);
                dlg.Content = sp;
                dlg.ShowDialog();
                tb.Focus();
            }
            catch { }
        }

        private void OpenGroupChatSettingsDialog()
        {
            if (string.IsNullOrEmpty(currentRoomId))
            {
                MessageBox.Show(window, UiStr("gc.select_room_first", "请先选择一个群聊。"), G.RoomSettingsTitle, MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            try
            {
                string rid = currentRoomId;
                var dlg = new Window { Title = G.RoomSettingsTitle, Width = 500, SizeToContent = SizeToContent.Height, MaxHeight = 760, WindowStartupLocation = WindowStartupLocation.CenterOwner, ResizeMode = ResizeMode.NoResize, Background = Brushes.White, Owner = window };
                var outer = new StackPanel { Margin = new Thickness(22, 18, 22, 20) };
                outer.Children.Add(GcText(G.RoomSettingsTitle + " · " + roomLastKnownTitle, 16, GcBrush("#111827"), FontWeights.Bold));

                outer.Children.Add(GcText(G.RoomNameLabel, 12, GcBrush("#374151"), FontWeights.SemiBold));
                var titleBox = new TextBox { Text = roomLastKnownTitle, Height = 34, MaxLength = 60, Margin = new Thickness(0, 4, 0, 12), Padding = new Thickness(8, 5, 8, 5) };
                outer.Children.Add(titleBox);

                bool curPaused = roomPausedBadge.Visibility == Visibility.Visible;
                var pauseBox = new CheckBox { Content = G.PauseRoomToggle, IsChecked = curPaused, Margin = new Thickness(0, 0, 0, 10), FontSize = 12.5, Foreground = GcBrush("#1F2937") };
                outer.Children.Add(pauseBox);

                bool curShared = true;
                foreach (var r in roomAllRooms)
                    if (string.Equals(GroupChatJsonStr(r, "room_id", ""), rid, StringComparison.Ordinal)) curShared = GroupChatJsonBool(r, "shared_files_enabled", true);
                var sharedBox = new CheckBox { Content = G.SharedFilesToggle, IsChecked = curShared, Margin = new Thickness(0, 0, 0, 12), FontSize = 12.5, Foreground = GcBrush("#1F2937") };
                outer.Children.Add(sharedBox);

                var saveBtn = GcFlatButton(G.Save + " " + UiStr("gc.basic_settings", "基本设置"), 0, GcBrush("#4F6BFF"), Brushes.White, GcBrush("#4F6BFF"));
                saveBtn.Width = 132;
                saveBtn.Height = 34;
                saveBtn.HorizontalAlignment = HorizontalAlignment.Left;
                saveBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    var body = new Dictionary<string, object>
                    {
                        { "room_id", rid },
                        { "title", (titleBox.Text ?? "").Trim() },
                        { "paused", pauseBox.IsChecked == true },
                        { "shared_files_enabled", sharedBox.IsChecked == true }
                    };
                    Task.Run(delegate
                    {
                        Dictionary<string, object> resp = null;
                        bool ok = PostGroupChatRoute("room/settings", body, out resp);
                        window.Dispatcher.BeginInvoke(new Action(delegate
                        {
                            if (ok)
                            {
                                dlg.Close();
                                roomLastKnownTitle = (titleBox.Text ?? "").Trim();
                                roomHeaderTitleText.Text = roomLastKnownTitle;
                                RefreshGroupChatRoomList(false);
                            }
                            else ShowGroupChatInputError(RespGroupChatError(resp, UiStr("gc.save_settings_failed", "保存群设置失败。")));
                        }));
                    });
                };
                outer.Children.Add(saveBtn);

                // 高级折叠区。
                var advToggle = GcFlatButton(G.AdvancedFold + " ▾", 0, Brushes.Transparent, GcBrush("#4338CA"), Brushes.Transparent);
                advToggle.HorizontalAlignment = HorizontalAlignment.Left;
                advToggle.Margin = new Thickness(-8, 12, 0, 4);
                outer.Children.Add(advToggle);

                var advPanel = new StackPanel { Visibility = Visibility.Collapsed, Margin = new Thickness(0, 4, 0, 0) };
                advToggle.Click += delegate(object s, RoutedEventArgs e)
                {
                    advPanel.Visibility = advPanel.Visibility == Visibility.Visible ? Visibility.Collapsed : Visibility.Visible;
                };

                // 远程准入开关与说明（§5.2.5）。
                bool curAllowRemote = false;
                foreach (var r in roomAllRooms)
                    if (string.Equals(GroupChatJsonStr(r, "room_id", ""), rid, StringComparison.Ordinal)) curAllowRemote = GroupChatJsonBool(r, "allow_remote_members", false);
                var remoteBtn = GcFlatButton(curAllowRemote ? G.RemoteAllowEnabled : G.RemoteAllowDisabled, 0, curAllowRemote ? GcBrush("#FEE2E2") : GcBrush("#EEF2FF"), curAllowRemote ? GcBrush("#B91C1C") : GcBrush("#4338CA"), GcBrush("#E0E7FF"));
                remoteBtn.HorizontalAlignment = HorizontalAlignment.Stretch;
                remoteBtn.Margin = new Thickness(0, 0, 0, 8);
                remoteBtn.ToolTip = G.RemoteAllowConfirmBody;
                remoteBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    dlg.Close();
                    ToggleGroupChatRemoteAllow(curAllowRemote);
                };
                advPanel.Children.Add(remoteBtn);

                advPanel.Children.Add(GcText(G.RemotePrincipalsTitle, 11.5, GcBrush("#6B7280"), FontWeights.SemiBold));
                var remotePrincipalsBox = new StackPanel { Margin = new Thickness(0, 4, 0, 10) };
                remotePrincipalsBox.Children.Add(GcText(G.RemotePrincipalsLoading, 11, GcBrush("#9CA3AF"), FontWeights.Normal));
                advPanel.Children.Add(remotePrincipalsBox);
                Task.Run(delegate
                {
                    Dictionary<string, object> presp = null;
                    bool ok = PostGroupChatRoute("room/remote-principals", new Dictionary<string, object>(), out presp);
                    if (window == null) return;
                    window.Dispatcher.BeginInvoke(new Action(delegate
                    {
                        try
                        {
                            remotePrincipalsBox.Children.Clear();
                            if (!ok || presp == null) { remotePrincipalsBox.Children.Add(GcText(UiStr("gc.remote_principals_unavailable", "（远程主体列表暂不可用）"), 11, GcBrush("#9CA3AF"), FontWeights.Normal)); return; }
                            var plist = GroupChatJsonDictList(presp, "principals");
                            if (plist.Count == 0) { remotePrincipalsBox.Children.Add(GcText(UiStr("gc.remote_principals_empty", "暂无已登记的受限远程主体。"), 11, GcBrush("#9CA3AF"), FontWeights.Normal)); return; }
                            foreach (var p in plist)
                            {
                                string pk = GroupChatJsonStr(p, "principal_key", "");
                                string inviteRef = GroupChatJsonStr(p, "invite_ref", "");
                                if (string.IsNullOrEmpty(inviteRef)) inviteRef = GroupChatJsonStr(p, "member_key", "");
                                if (string.IsNullOrEmpty(inviteRef)) inviteRef = pk;
                                string al = GroupChatJsonStr(p, "alias", GroupChatJsonStr(p, "client_name", pk));
                                string st = GroupChatJsonStr(p, "status", "");
                                string plat = GroupChatJsonStr(p, "platform", "generic_remote");
                                string prefix = UiStr("gc.cloud_prefix", "云端：");
                                if (plat == "gemini_web") prefix = UiStr("webmcp.group.drawer_prefix_gemini", "Gemini 网页：");
                                else if (plat == "claude_web") prefix = UiStr("webmcp.group.drawer_prefix_claude", "Claude 网页：");
                                else if (plat == "meta_muse") prefix = UiStr("webmcp.group.drawer_prefix_muse", "Muse 云端：");
                                var rgrid = new Grid { Margin = new Thickness(0, 2, 0, 2) };
                                rgrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                                rgrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                                rgrid.Children.Add(GcInlineText(prefix + al + " [" + st + "]", 11, GcBrush("#374151"), FontWeights.Normal));
                                if (st == "active" && !string.IsNullOrEmpty(inviteRef))
                                {
                                    var b = GcFlatButton(G.PullPrincipalIn, 0, GcBrush("#EEF2FF"), GcBrush("#4338CA"), GcBrush("#E0E7FF"));
                                    b.Padding = new Thickness(6, 2, 6, 2);
                                    b.FontSize = 10.5;
                                    string cpk = inviteRef;
                                    b.Click += delegate(object s, RoutedEventArgs e) { dlg.Close(); InviteGroupChatRemotePrincipal(cpk); };
                                    rgrid.Children.Add(b);
                                    Grid.SetColumn(b, 1);
                                }
                                remotePrincipalsBox.Children.Add(rgrid);
                            }
                        }
                        catch { }
                    }));
                });

                var grantBtn = GcFlatButton(G.GrantMatrixShort, 0, Brushes.White, GcBrush("#374151"), GcBrush("#D1D5DB"));
                grantBtn.HorizontalAlignment = HorizontalAlignment.Stretch;
                grantBtn.Margin = new Thickness(0, 0, 0, 8);
                grantBtn.Click += delegate(object s, RoutedEventArgs e) { dlg.Close(); CallGroupChatGrantMatrix(true); };
                advPanel.Children.Add(grantBtn);

                var revokeBtn = GcFlatButton(G.RevokeMatrix, 0, Brushes.White, GcBrush("#B91C1C"), GcBrush("#FCA5A5"));
                revokeBtn.HorizontalAlignment = HorizontalAlignment.Stretch;
                revokeBtn.Margin = new Thickness(0, 0, 0, 8);
                revokeBtn.Click += delegate(object s, RoutedEventArgs e) { dlg.Close(); CallGroupChatRevokeMatrix(); };
                advPanel.Children.Add(revokeBtn);

                var diagBtn = GcFlatButton(G.DiagLegacyButton, 0, Brushes.White, GcBrush("#4B5563"), GcBrush("#D1D5DB"));
                diagBtn.HorizontalAlignment = HorizontalAlignment.Stretch;
                diagBtn.Margin = new Thickness(0, 0, 0, 8);
                diagBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    dlg.Close();
                    roomDiagShowLegacy = true;
                    collabSubTab = "Chat";
                    SelectCollabSubTab("Chat");
                    SyncGroupChatMountVisibility();
                };
                advPanel.Children.Add(diagBtn);

                // 提示：也可打开右侧成员抽屉管理成员。
                advPanel.Children.Add(GcText(UiStr("gc.drawer_hint_footer", "提示：成员移出/设管理员/邀请新成员可在右侧「成员」抽屉中操作。"), 11, GcBrush("#9CA3AF"), FontWeights.Normal));
                outer.Children.Add(advPanel);

                var closeRow = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 14, 0, 0) };
                var closeBtn = GcFlatButton(UiStr("gc.close_btn", "关闭"), 0, Brushes.White, GcBrush("#374151"), GcBrush("#D1D5DB"));
                closeBtn.Width = 80;
                closeBtn.Click += delegate(object s, RoutedEventArgs e) { dlg.Close(); };
                closeRow.Children.Add(closeBtn);
                outer.Children.Add(closeRow);

                dlg.Content = outer;
                dlg.ShowDialog();
            }
            catch (Exception ex)
            {
                try { ShowCollabFeedback(ex.Message, SemanticTone.Error); } catch { }
            }
        }
    }
}
