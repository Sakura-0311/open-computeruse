using System;
using System.Collections.Generic;
using System.Globalization;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    // P3-C 桌面额度面板 partial 实现。
    // 严格兼容 C# 5（无插值字符串、无 nameof、无空条件运算符、无表达式体成员、无自动属性初始化器）。
    // 独立文件挂载到 CollaborationView.GroupChat.cs 的中性钩子，0 改既有 tracked 桌面文件。
    internal sealed partial class DesktopView
    {
        private static class Q
        {
            internal static string SidebarTitle { get { return UiStr("quota.sidebar_title", "额度总览"); } }
            internal static string HeaderButton { get { return UiStr("quota.header_btn", "额度"); } }
            internal static string BackToChat { get { return UiStr("quota.back_to_chat", "返回群聊"); } }
            internal static string RefreshNow { get { return UiStr("quota.refresh_now", "立即刷新额度"); } }
            internal static string Refreshing { get { return UiStr("quota.refreshing", "正在刷新…"); } }
            internal static string ViewQuota { get { return UiStr("quota.view_quota", "查看额度"); } }
            internal static string AckAlert { get { return UiStr("quota.ack_alert", "知道了"); } }

            internal static string NotLoggedIn { get { return UiStr("quota.not_logged_in", "未登录"); } }
            internal static string LsNotRunning { get { return UiStr("quota.ls_not_running", "LS未运行"); } }
            internal static string Disabled { get { return UiStr("quota.disabled", "已禁用"); } }
            internal static string Exhausted { get { return UiStr("quota.exhausted", "已耗尽"); } }
            internal static string Estimated { get { return UiStr("quota.estimated_tag", "估算"); } }
            internal static string Direct { get { return UiStr("quota.direct", "直读"); } }
            internal static string ConsumptionOnly { get { return UiStr("quota.consumption_only", "仅消耗"); } }
            internal static string Pending { get { return UiStr("quota.pending", "待观测"); } }
            internal static string Unknown { get { return UiStr("quota.unknown", "未知"); } }
            internal static string CircuitOpen { get { return UiStr("quota.circuit_open", "熔断冷却中"); } }
            internal static string Low20 { get { return UiStr("quota.low_20", "≤20% 低额度"); } }
            internal static string Critical10 { get { return UiStr("quota.critical_10", "≤10% 严重低额度"); } }
            internal static string NormalOk { get { return UiStr("quota.normal_ok", "正常"); } }
            internal static string StaleTag { get { return UiStr("quota.stale_tag", "已陈旧"); } }

            internal static string CloudSectionTitle { get { return UiStr("quota.cloud_section_title", "采集开关与说明"); } }
            internal static string CloudToggleLabel { get { return UiStr("quota.cloud_toggle_label", "允许 Claude / Antigravity 云端额度查询（默认关闭）"); } }
            internal static string CloudNote { get { return UiStr("quota.cloud_note", "本地 Codex / Antigravity LS / Claude 本地消耗 / OpenCode DB 均离线只读采集，不消耗云端接口。未登录实例显示「未登录」（绝不显示 100%）；估算额度明确标注「估算」，不会自动触发硬熔断。"); } }
            internal static string AlertsSectionTitle { get { return UiStr("quota.alerts_section_title", "未确认阈值告警"); } }
            internal static string PoolsSectionTitle { get { return UiStr("quota.pools_section_title", "账户池"); } }
            internal static string PoolsEmpty { get { return UiStr("quota.pools_empty", "暂无已归池的额度数据。点击右上角「立即刷新额度」或等待自动采集。"); } }
            internal static string UnboundSectionTitle { get { return UiStr("quota.unbound_section_title", "未登录 / 未归池实例"); } }
            internal static string DailySectionTitle { get { return UiStr("quota.daily_section_title", "每日消耗历史"); } }
            internal static string DailyEmpty { get { return UiStr("quota.daily_empty", "所选时间范围内暂无消耗记录。"); } }
            internal static string Days7 { get { return UiStr("quota.days_7", "近 7 天"); } }
            internal static string Days30 { get { return UiStr("quota.days_30", "近 30 天"); } }
            internal static string Unblock30m { get { return UiStr("quota.unblock_30m", "临时恢复 30 分钟"); } }
            internal static string DisableDispatch { get { return UiStr("quota.disable_dispatch", "禁用派活"); } }
            internal static string EnableDispatch { get { return UiStr("quota.enable_dispatch", "恢复派活"); } }
            internal static string RemoteTip { get { return UiStr("quota.remote_tip", "远程云端成员暂不采集本机额度"); } }
        }

        private const double QuotaRefreshIntervalSeconds = 30.0;
        private const string QuotaOverviewRoute = "room/quota-overview";
        private const string QuotaActionRoute = "room/quota-action";

        private bool quotaPanelInitialized;
        private bool quotaOverviewVisible;
        private bool quotaFetchInProgress;
        private bool quotaPendingForceRefresh;
        private long quotaFetchSeq;
        private bool quotaSuppressEvents;
        private bool quotaHasLoadedOnce;
        private bool quotaHubOffline;
        private bool quotaCloudApiEnabled;
        private double quotaServerTime;
        private int quotaOverviewDays = 7;
        private DateTime quotaLastFetchUtc = DateTime.MinValue;

        private Dictionary<string, Dictionary<string, object>> quotaPoolsByKey = new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal);
        private Dictionary<string, Dictionary<string, object>> quotaInstancesByMemberKey = new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal);
        private List<Dictionary<string, object>> quotaPoolsList = new List<Dictionary<string, object>>();
        private List<Dictionary<string, object>> quotaInstancesList = new List<Dictionary<string, object>>();
        private List<Dictionary<string, object>> quotaActiveAlerts = new List<Dictionary<string, object>>();
        private Dictionary<string, object> quotaDailyUsage;

        private Button quotaSidebarButton;
        private Button quotaHeaderButton;
        private Border quotaAlertBanner;
        private TextBlock quotaAlertBannerText;
        private Button quotaAlertAckButton;
        private string quotaBannerAlertId = "";

        private Grid quotaOverviewHost;
        private TextBlock quotaOverviewUpdatedText;
        private Button quotaRefreshNowButton;
        private Border quotaActionFeedbackBanner;
        private TextBlock quotaActionFeedbackText;
        private CheckBox quotaCloudToggleBox;
        private Button quotaDays7Button;
        private Button quotaDays30Button;
        private StackPanel quotaOverviewAlertsSection;
        private StackPanel quotaOverviewAlertsList;
        private StackPanel quotaOverviewPoolsList;
        private StackPanel quotaOverviewUnboundSection;
        private StackPanel quotaOverviewUnboundList;
        private TextBlock quotaDailySummaryText;
        private StackPanel quotaOverviewDailyList;

        // ==================================================================
        // 可空 JSON 与格式化辅助（严禁把 null remaining_pct 当成 100 或 0）
        // ==================================================================

        private static double? QuotaJsonNullableDouble(Dictionary<string, object> d, string key)
        {
            if (d == null) return null;
            object v;
            if (!d.TryGetValue(key, out v) || v == null) return null;
            try
            {
                return Convert.ToDouble(v, CultureInfo.InvariantCulture);
            }
            catch
            {
                return null;
            }
        }

        private static long QuotaJsonLong(Dictionary<string, object> d, string key, long defVal)
        {
            if (d == null) return defVal;
            object v;
            if (!d.TryGetValue(key, out v) || v == null) return defVal;
            try
            {
                return Convert.ToInt64(v, CultureInfo.InvariantCulture);
            }
            catch
            {
                return defVal;
            }
        }

        private static Dictionary<string, object> QuotaJsonDict(Dictionary<string, object> d, string key)
        {
            if (d == null) return null;
            object v;
            if (!d.TryGetValue(key, out v) || v == null) return null;
            return v as Dictionary<string, object>;
        }

        private static string FormatQuotaCountdown(double? seconds)
        {
            if (!seconds.HasValue) return G.QuotaPlaceholder;
            double s = seconds.Value;
            if (s < 0) s = 0;
            if (s <= 60) return "<1m";
            long totalMin = (long)Math.Ceiling(s / 60.0);
            if (totalMin < 60) return totalMin.ToString(CultureInfo.InvariantCulture) + "m";
            long totalHrs = totalMin / 60;
            long remMin = totalMin % 60;
            if (totalHrs < 24) return totalHrs.ToString(CultureInfo.InvariantCulture) + "h " + remMin.ToString(CultureInfo.InvariantCulture) + "m";
            long days = totalHrs / 24;
            long remHrs = totalHrs % 24;
            return days.ToString(CultureInfo.InvariantCulture) + "d " + remHrs.ToString(CultureInfo.InvariantCulture) + "h";
        }

        private static string FormatQuotaTokens(long tokens)
        {
            if (tokens < 0) tokens = 0;
            if (tokens < 1000) return tokens.ToString(CultureInfo.InvariantCulture);
            if (tokens < 1000000) return (tokens / 1000.0).ToString("0.0", CultureInfo.InvariantCulture) + "K";
            return (tokens / 1000000.0).ToString("0.00", CultureInfo.InvariantCulture) + "M";
        }

        private static string QuotaIdentityBasisLabel(string basis)
        {
            if (basis == "account_id") return UiStr("quota.basis_account_id", "账号确认");
            if (basis == "email_hash") return UiStr("quota.basis_email_hash", "邮箱指纹确认");
            if (basis == "manual_merged") return UiStr("quota.basis_manual_merged", "手动合并");
            if (basis == "device_local") return UiStr("quota.basis_device_local", "本机聚合");
            return UiStr("quota.basis_home_assumed", "同目录推测");
        }

        private static string QuotaCollectStatusLabel(string status)
        {
            if (status == "not_logged_in") return Q.NotLoggedIn;
            if (status == "ls_not_running") return Q.LsNotRunning;
            if (status == "ok") return Q.NormalOk;
            if (status == "consumption_only") return Q.ConsumptionOnly;
            if (status == "pending_observation") return Q.Pending;
            if (status == "unsupported") return UiStr("quota.status_unsupported", "不支持");
            if (status == "error") return UiStr("quota.status_error", "采集异常");
            if (string.IsNullOrEmpty(status)) return Q.Unknown;
            return status;
        }

        private static string QuotaShortPath(string fullPath)
        {
            if (string.IsNullOrEmpty(fullPath)) return G.QuotaPlaceholder;
            if (fullPath.Length <= 48) return fullPath;
            return "…" + fullPath.Substring(fullPath.Length - 45);
        }

        private static Border QuotaMakePill(string text, string bgHex, string fgHex, string borderHex, FontWeight weight, double fontSize)
        {
            var pill = new Border
            {
                Background = GcBrush(bgHex),
                BorderBrush = string.IsNullOrEmpty(borderHex) ? Brushes.Transparent : GcBrush(borderHex),
                BorderThickness = string.IsNullOrEmpty(borderHex) ? new Thickness(0) : new Thickness(1),
                CornerRadius = GcCorners(8),
                Padding = new Thickness(7, 1, 7, 1),
                VerticalAlignment = VerticalAlignment.Center
            };
            pill.Child = GcInlineText(text, fontSize, GcBrush(fgHex), weight);
            return pill;
        }

        // ==================================================================
        // 挂载钩子（由 CollaborationView.GroupChat.cs 中性调用）
        // ==================================================================

        private void MountQuotaSidebarEntry(StackPanel leftTop)
        {
            if (leftTop == null) return;
            quotaSidebarButton = GcFlatButton(Q.SidebarTitle, 0, GcBrush("#F3F4F6"), GcBrush("#374151"), GcBrush("#E5E7EB"));
            quotaSidebarButton.Height = 30;
            quotaSidebarButton.Margin = new Thickness(0, 6, 0, 0);
            quotaSidebarButton.HorizontalAlignment = HorizontalAlignment.Stretch;
            quotaSidebarButton.FontSize = 12;
            quotaSidebarButton.FontWeight = FontWeights.SemiBold;
            quotaSidebarButton.Click += delegate(object s, RoutedEventArgs e)
            {
                SetQuotaOverviewVisible(!quotaOverviewVisible);
            };
            RegisterGroupChatName("quotaSidebarButton", quotaSidebarButton);
            leftTop.Children.Add(quotaSidebarButton);
        }

        private void MountQuotaHeaderButton(StackPanel rightHeaderBtns)
        {
            if (rightHeaderBtns == null) return;
            quotaHeaderButton = GcFlatButton(Q.HeaderButton, 0, GcBrush("#F3F4F6"), GcBrush("#374151"), GcBrush("#E5E7EB"));
            quotaHeaderButton.Margin = new Thickness(0, 0, 6, 0);
            quotaHeaderButton.Click += delegate(object s, RoutedEventArgs e)
            {
                SetQuotaOverviewVisible(true);
            };
            RegisterGroupChatName("quotaHeaderButton", quotaHeaderButton);
            rightHeaderBtns.Children.Add(quotaHeaderButton);
        }

        private void MountQuotaAlertBanner(StackPanel topBannersStack)
        {
            if (topBannersStack == null) return;
            quotaAlertBanner = new Border
            {
                Background = GcBrush("#FFF7ED"),
                BorderBrush = GcBrush("#FDBA74"),
                BorderThickness = new Thickness(0, 0, 0, 1),
                Padding = new Thickness(14, 7, 14, 7),
                Visibility = Visibility.Collapsed
            };
            RegisterGroupChatName("quotaAlertBanner", quotaAlertBanner);

            var grid = new Grid();
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            quotaAlertBannerText = GcText("", 12, GcBrush("#9A3412"), FontWeights.SemiBold);
            quotaAlertBannerText.VerticalAlignment = VerticalAlignment.Center;
            grid.Children.Add(quotaAlertBannerText);

            var btnRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(10, 0, 0, 0) };
            var viewBtn = GcFlatButton(Q.ViewQuota, 0, Brushes.White, GcBrush("#9A3412"), GcBrush("#FDBA74"));
            viewBtn.Margin = new Thickness(0, 0, 6, 0);
            viewBtn.MinHeight = 24;
            viewBtn.Padding = new Thickness(8, 2, 8, 2);
            viewBtn.FontSize = 11.5;
            viewBtn.Click += delegate(object s, RoutedEventArgs e)
            {
                SetQuotaOverviewVisible(true);
            };
            btnRow.Children.Add(viewBtn);

            quotaAlertAckButton = GcFlatButton(Q.AckAlert, 0, GcBrush("#EA580C"), Brushes.White, GcBrush("#EA580C"));
            quotaAlertAckButton.MinHeight = 24;
            quotaAlertAckButton.Padding = new Thickness(10, 2, 10, 2);
            quotaAlertAckButton.FontSize = 11.5;
            quotaAlertAckButton.Click += delegate(object s, RoutedEventArgs e)
            {
                if (!string.IsNullOrEmpty(quotaBannerAlertId))
                {
                    InvokeQuotaAction("ack_alert", new Dictionary<string, object> { { "alert_id", quotaBannerAlertId } });
                }
            };
            RegisterGroupChatName("quotaAlertAckButton", quotaAlertAckButton);
            btnRow.Children.Add(quotaAlertAckButton);

            grid.Children.Add(btnRow);
            Grid.SetColumn(btnRow, 1);
            quotaAlertBanner.Child = grid;
            topBannersStack.Children.Add(quotaAlertBanner);
        }

        private void MountQuotaOverviewHost(Grid rightHost)
        {
            if (rightHost == null) return;
            quotaOverviewHost = new Grid
            {
                Visibility = Visibility.Collapsed
            };
            quotaOverviewHost.SetResourceReference(Panel.BackgroundProperty, "Canvas");
            quotaOverviewHost.RowDefinitions.Add(new RowDefinition { Height = new GridLength(60, GridUnitType.Pixel) });
            quotaOverviewHost.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            RegisterGroupChatName("quotaOverviewHost", quotaOverviewHost);

            // 顶部标题栏。
            var header = new Border
            {
                BorderThickness = new Thickness(0, 0, 0, 1),
                Padding = new Thickness(18, 10, 16, 10)
            };
            header.SetResourceReference(Border.BackgroundProperty, "CardBg");
            header.SetResourceReference(Border.BorderBrushProperty, "Line");
            Grid.SetRow(header, 0);
            var hGrid = new Grid();
            hGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            hGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var titleStack = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            var overviewTitle = GcInlineText(Q.SidebarTitle, 16, GcBrush("#111827"), FontWeights.Bold);
            overviewTitle.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            titleStack.Children.Add(overviewTitle);
            quotaOverviewUpdatedText = GcInlineText(UiStr("quota.waiting_first_load", "等待首次加载"), 11, GcBrush("#6B7280"), FontWeights.Normal);
            quotaOverviewUpdatedText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            quotaOverviewUpdatedText.Margin = new Thickness(0, 2, 0, 0);
            titleStack.Children.Add(quotaOverviewUpdatedText);
            hGrid.Children.Add(titleStack);

            var hBtns = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            quotaRefreshNowButton = new Button
            {
                Content = Q.RefreshNow,
                FontSize = 12,
                MinHeight = 30,
                Padding = new Thickness(14, 4, 14, 4),
                Margin = new Thickness(0, 0, 8, 0)
            };
            SetDynamicStyle(quotaRefreshNowButton, "DsPrimaryButton");
            quotaRefreshNowButton.Click += delegate(object s, RoutedEventArgs e)
            {
                InvokeQuotaAction("collect_now", new Dictionary<string, object>());
            };
            RegisterGroupChatName("quotaRefreshNowButton", quotaRefreshNowButton);
            hBtns.Children.Add(quotaRefreshNowButton);

            var backBtn = new Button
            {
                Content = Q.BackToChat,
                FontSize = 12,
                MinHeight = 30,
                Padding = new Thickness(12, 4, 12, 4)
            };
            SetDynamicStyle(backBtn, "DsButtonBase");
            backBtn.Click += delegate(object s, RoutedEventArgs e)
            {
                SetQuotaOverviewVisible(false);
            };
            RegisterGroupChatName("quotaBackToChatButton", backBtn);
            hBtns.Children.Add(backBtn);

            hGrid.Children.Add(hBtns);
            Grid.SetColumn(hBtns, 1);
            header.Child = hGrid;
            quotaOverviewHost.Children.Add(header);

            // 主滚动内容区。
            var scroll = new ScrollViewer
            {
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
                Focusable = false,
                FocusVisualStyle = null,
                Background = Brushes.Transparent
            };
            Grid.SetRow(scroll, 1);

            var body = new StackPanel { Margin = new Thickness(16, 14, 16, 20) };

            quotaActionFeedbackBanner = new Border
            {
                Background = GcBrush("#EEF2FF"),
                BorderBrush = GcBrush("#C7D2FE"),
                BorderThickness = new Thickness(1),
                CornerRadius = GcCorners(8),
                Padding = new Thickness(12, 7, 12, 7),
                Margin = new Thickness(0, 0, 0, 12),
                Visibility = Visibility.Collapsed
            };
            quotaActionFeedbackText = GcText("", 12, GcBrush("#3730A3"), FontWeights.Normal);
            quotaActionFeedbackBanner.Child = quotaActionFeedbackText;
            body.Children.Add(quotaActionFeedbackBanner);

            // 卡片 1：采集开关与说明。
            var cloudCard = BuildQuotaSectionCard(Q.CloudSectionTitle);
            var cloudContent = cloudCard.Child as StackPanel;
            quotaCloudToggleBox = new CheckBox
            {
                Content = Q.CloudToggleLabel,
                IsChecked = false,
                FontSize = 12.5,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(0, 2, 0, 6)
            };
            SetDynamicStyle(quotaCloudToggleBox, "DsToggleSwitch");
            quotaCloudToggleBox.Checked += delegate(object s, RoutedEventArgs e)
            {
                if (quotaSuppressEvents) return;
                InvokeQuotaAction("toggle_cloud_api", new Dictionary<string, object> { { "enabled", true } });
            };
            quotaCloudToggleBox.Unchecked += delegate(object s, RoutedEventArgs e)
            {
                if (quotaSuppressEvents) return;
                InvokeQuotaAction("toggle_cloud_api", new Dictionary<string, object> { { "enabled", false } });
            };
            RegisterGroupChatName("quotaCloudToggleBox", quotaCloudToggleBox);
            cloudContent.Children.Add(quotaCloudToggleBox);
            cloudContent.Children.Add(GcText(Q.CloudNote, 11.5, GcBrush("#6B7280"), FontWeights.Normal));
            body.Children.Add(cloudCard);

            // 卡片 2：未确认告警。
            var alertsCard = BuildQuotaSectionCard(Q.AlertsSectionTitle);
            quotaOverviewAlertsSection = alertsCard.Child as StackPanel;
            quotaOverviewAlertsList = new StackPanel();
            quotaOverviewAlertsSection.Children.Add(quotaOverviewAlertsList);
            alertsCard.Visibility = Visibility.Collapsed;
            quotaOverviewAlertsSection.Tag = alertsCard;
            body.Children.Add(alertsCard);

            // 卡片 3：账户池列表。
            var poolsCard = BuildQuotaSectionCard(Q.PoolsSectionTitle);
            var poolsContent = poolsCard.Child as StackPanel;
            quotaOverviewPoolsList = new StackPanel();
            poolsContent.Children.Add(quotaOverviewPoolsList);
            RegisterGroupChatName("quotaOverviewPoolsList", quotaOverviewPoolsList);
            body.Children.Add(poolsCard);

            // 卡片 4：未登录 / 未归池实例。
            var unboundCard = BuildQuotaSectionCard(Q.UnboundSectionTitle);
            quotaOverviewUnboundSection = unboundCard.Child as StackPanel;
            quotaOverviewUnboundList = new StackPanel();
            quotaOverviewUnboundSection.Children.Add(quotaOverviewUnboundList);
            unboundCard.Visibility = Visibility.Collapsed;
            quotaOverviewUnboundSection.Tag = unboundCard;
            body.Children.Add(unboundCard);

            // 卡片 5：每日消耗历史。
            var dailyCard = new Border
            {
                BorderThickness = new Thickness(1),
                CornerRadius = GcCorners(10),
                Padding = new Thickness(14, 12, 14, 12),
                Margin = new Thickness(0, 0, 0, 12)
            };
            dailyCard.SetResourceReference(Border.BackgroundProperty, "CardBg");
            dailyCard.SetResourceReference(Border.BorderBrushProperty, "Line");
            var dailyStack = new StackPanel();
            var dailyHead = new Grid { Margin = new Thickness(0, 0, 0, 8) };
            dailyHead.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            dailyHead.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var dailyTitle = GcInlineText(Q.DailySectionTitle, 13.5, GcBrush("#111827"), FontWeights.Bold);
            dailyTitle.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            dailyTitle.VerticalAlignment = VerticalAlignment.Center;
            dailyHead.Children.Add(dailyTitle);

            var daysBtns = new StackPanel { Orientation = Orientation.Horizontal };
            quotaDays7Button = new Button
            {
                Content = Q.Days7,
                MinHeight = 24,
                Padding = new Thickness(10, 2, 10, 2),
                FontSize = 11,
                Margin = new Thickness(0, 0, 6, 0)
            };
            SetDynamicStyle(quotaDays7Button, "DsPrimaryButton");
            quotaDays7Button.Click += delegate(object s, RoutedEventArgs e)
            {
                quotaOverviewDays = 7;
                UpdateQuotaDaysButtonStyles();
                RefreshQuotaOverview(true);
            };
            daysBtns.Children.Add(quotaDays7Button);

            quotaDays30Button = new Button
            {
                Content = Q.Days30,
                MinHeight = 24,
                Padding = new Thickness(10, 2, 10, 2),
                FontSize = 11
            };
            SetDynamicStyle(quotaDays30Button, "DsGhostButton");
            quotaDays30Button.Click += delegate(object s, RoutedEventArgs e)
            {
                quotaOverviewDays = 30;
                UpdateQuotaDaysButtonStyles();
                RefreshQuotaOverview(true);
            };
            daysBtns.Children.Add(quotaDays30Button);
            dailyHead.Children.Add(daysBtns);
            Grid.SetColumn(daysBtns, 1);
            dailyStack.Children.Add(dailyHead);

            quotaDailySummaryText = GcText("", 11.5, GcBrush("#4B5563"), FontWeights.SemiBold);
            quotaDailySummaryText.Margin = new Thickness(0, 0, 0, 8);
            dailyStack.Children.Add(quotaDailySummaryText);

            quotaOverviewDailyList = new StackPanel();
            RegisterGroupChatName("quotaOverviewDailyList", quotaOverviewDailyList);
            dailyStack.Children.Add(quotaOverviewDailyList);
            dailyCard.Child = dailyStack;
            body.Children.Add(dailyCard);
            MountQuotaGovernancePanel(body);

            scroll.Content = body;
            quotaOverviewHost.Children.Add(scroll);
            rightHost.Children.Add(quotaOverviewHost);
        }

        private static Border BuildQuotaSectionCard(string title)
        {
            var card = new Border
            {
                BorderThickness = new Thickness(1),
                CornerRadius = GcCorners(10),
                Padding = new Thickness(14, 12, 14, 12),
                Margin = new Thickness(0, 0, 0, 12)
            };
            card.SetResourceReference(Border.BackgroundProperty, "CardBg");
            card.SetResourceReference(Border.BorderBrushProperty, "Line");
            var stack = new StackPanel();
            var tb = GcInlineText(title, 13.5, GcBrush("#111827"), FontWeights.Bold);
            tb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            tb.Margin = new Thickness(0, 0, 0, 8);
            stack.Children.Add(tb);
            card.Child = stack;
            return card;
        }

        private void UpdateQuotaDaysButtonStyles()
        {
            if (quotaDays7Button != null)
                SetDynamicStyle(quotaDays7Button, quotaOverviewDays <= 7 ? "DsPrimaryButton" : "DsGhostButton");
            if (quotaDays30Button != null)
                SetDynamicStyle(quotaDays30Button, quotaOverviewDays > 7 ? "DsPrimaryButton" : "DsGhostButton");
        }

        private void EnsureQuotaCollections()
        {
            if (quotaPoolsByKey == null) quotaPoolsByKey = new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal);
            if (quotaInstancesByMemberKey == null) quotaInstancesByMemberKey = new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal);
            if (quotaPoolsList == null) quotaPoolsList = new List<Dictionary<string, object>>();
            if (quotaInstancesList == null) quotaInstancesList = new List<Dictionary<string, object>>();
            if (quotaActiveAlerts == null) quotaActiveAlerts = new List<Dictionary<string, object>>();
            if (quotaOverviewDays <= 0) quotaOverviewDays = 7;
        }

        private void InitializeQuotaPanel()
        {
            if (quotaPanelInitialized) return;
            EnsureQuotaCollections();
            quotaPanelInitialized = true;
            // 不在启动瞬间与 room/list、room/members 争抢 .NET 默认双连接槽；
            // 由 2 秒定时器首次 Tick（或用户点击「额度总览」）自动拉取。
        }

        private void OnGroupChatTimerQuotaTick()
        {
            if (!quotaPanelInitialized) return;
            if ((DateTime.UtcNow - quotaLastFetchUtc).TotalSeconds >= QuotaRefreshIntervalSeconds)
            {
                RefreshQuotaOverview(false);
            }
        }

        private void SetQuotaOverviewVisible(bool visible)
        {
            quotaOverviewVisible = visible;
            if (quotaOverviewHost != null)
            {
                quotaOverviewHost.Visibility = visible ? Visibility.Visible : Visibility.Collapsed;
            }
            if (quotaSidebarButton != null)
            {
                quotaSidebarButton.Background = visible ? GcBrush("#EEF2FF") : GcBrush("#F3F4F6");
                quotaSidebarButton.Foreground = visible ? GcBrush("#4338CA") : GcBrush("#374151");
                quotaSidebarButton.BorderBrush = visible ? GcBrush("#C7D2FE") : GcBrush("#E5E7EB");
            }
            if (visible)
            {
                RenderQuotaOverview();
                RefreshQuotaOverview(true);
            }
            SyncUnifiedGroupChatHeaderState();
        }

        // ==================================================================
        // HTTP 数据拉取与治理动作
        // ==================================================================

        private void RefreshQuotaOverview(bool force)
        {
            // O04: coalesce force refreshes instead of dropping them when a fetch is in flight.
            if (quotaFetchInProgress)
            {
                if (force) quotaPendingForceRefresh = true;
                return;
            }
            if (!force && (DateTime.UtcNow - quotaLastFetchUtc).TotalSeconds < QuotaRefreshIntervalSeconds) return;

            quotaFetchInProgress = true;
            quotaLastFetchUtc = DateTime.UtcNow;
            EnsureQuotaCollections();
            int days = quotaOverviewDays > 0 ? quotaOverviewDays : 7;
            long mySeq = ++quotaFetchSeq;

            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = false;
                try
                {
                    ok = PostGroupChatRoute(QuotaOverviewRoute, new Dictionary<string, object> { { "days", days } }, out resp);
                }
                catch { }

                Action applyUi = delegate
                {
                    quotaFetchInProgress = false;
                    if (mySeq == quotaFetchSeq)
                    {
                        if (ok && resp != null)
                        {
                            quotaHubOffline = false;
                            ShowQuotaActionFeedback("", false);
                            ApplyQuotaOverviewPayload(resp);
                        }
                        else if (!ok)
                        {
                            quotaHubOffline = true;
                            if (quotaOverviewUpdatedText != null)
                                quotaOverviewUpdatedText.Text = UiStr("quota.hub_not_running", "MCP 服务未运行");
                            if (quotaOverviewVisible)
                                RenderQuotaOverview();
                        }
                    }
                    if (quotaPendingForceRefresh)
                    {
                        quotaPendingForceRefresh = false;
                        RefreshQuotaOverview(true);
                    }
                };
                if (window != null)
                {
                    try { window.Dispatcher.BeginInvoke(applyUi); }
                    catch { quotaFetchInProgress = false; quotaPendingForceRefresh = false; }
                }
                else
                {
                    quotaFetchInProgress = false;
                    quotaPendingForceRefresh = false;
                }
            });
        }

        private void ApplyQuotaOverviewPayload(Dictionary<string, object> resp)
        {
            if (resp == null) return;

            quotaHasLoadedOnce = true;
            quotaServerTime = GroupChatJsonNum(resp, "server_time", 0);

            var pools = GroupChatJsonDictList(resp, "pools");
            var instances = GroupChatJsonDictList(resp, "instances");
            var activeAlerts = GroupChatJsonDictList(resp, "active_alerts");
            var daily = QuotaJsonDict(resp, "daily_usage");
            var settings = QuotaJsonDict(resp, "settings");

            quotaPoolsList = pools;
            quotaInstancesList = instances;
            quotaActiveAlerts = activeAlerts;
            quotaDailyUsage = daily;
            quotaCloudApiEnabled = settings != null && GroupChatJsonBool(settings, "cloud_api_enabled", false);

            var newPoolsMap = new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal);
            foreach (var p in pools)
            {
                string pk = GroupChatJsonStr(p, "pool_key", "");
                if (!string.IsNullOrEmpty(pk)) newPoolsMap[pk] = p;
            }
            quotaPoolsByKey = newPoolsMap;

            var newInstMap = new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal);
            foreach (var inst in instances)
            {
                string mk = GroupChatJsonStr(inst, "member_key", "");
                if (!string.IsNullOrEmpty(mk)) newInstMap[mk] = inst;
            }
            quotaInstancesByMemberKey = newInstMap;

            if (quotaOverviewUpdatedText != null)
            {
                quotaOverviewUpdatedText.Text = UiFmt("quota.updated_fmt", "上次刷新：{0} · 账户池 {1} · 实例 {2}",
                    DateTime.Now.ToString("HH:mm:ss", CultureInfo.InvariantCulture),
                    GetVisibleQuotaPools().Count,
                    instances.Count);
            }

            UpdateQuotaEntryBadges();
            UpdateQuotaAlertBanner();
            RefreshQuotaCapsulesInHeader();
            if (quotaOverviewVisible) RenderQuotaOverview();
        }

        private void InvokeQuotaAction(string action, Dictionary<string, object> extraParams)
        {
            var body = new Dictionary<string, object> { { "action", action } };
            if (extraParams != null)
            {
                foreach (var kv in extraParams) body[kv.Key] = kv.Value;
            }

            if (action == "collect_now" && quotaRefreshNowButton != null)
            {
                quotaRefreshNowButton.IsEnabled = false;
                quotaRefreshNowButton.Content = Q.Refreshing;
            }

            Task.Run(delegate
            {
                Dictionary<string, object> resp = null;
                bool ok = false;
                try
                {
                    ok = PostGroupChatRoute(QuotaActionRoute, body, out resp);
                }
                catch { }

                Action finishUi = delegate
                {
                    if (action == "collect_now" && quotaRefreshNowButton != null)
                    {
                        quotaRefreshNowButton.IsEnabled = true;
                        quotaRefreshNowButton.Content = Q.RefreshNow;
                    }

                    if (!ok)
                    {
                        string fallbackErr = resp == null
                            ? UiStr("quota.hub_offline_action", "MCP 服务未运行，请先在「连接」页启动服务后再操作。")
                            : UiStr("quota.action_failed", "额度操作失败。");
                        ShowQuotaActionFeedback(RespGroupChatError(resp, fallbackErr), true);
                        if (action == "toggle_cloud_api") SyncQuotaCloudToggleFromCache();
                        return;
                    }

                    if (action == "collect_now")
                    {
                        if (resp != null && GroupChatJsonBool(resp, "throttled", false))
                        {
                            long retryMs = QuotaJsonLong(resp, "retry_after_ms", 0);
                            long retrySec = (long)Math.Ceiling(retryMs / 1000.0);
                            ShowQuotaActionFeedback(UiFmt("quota.throttled_fmt", "刷新过于频繁，请在 {0} 秒后再试。", retrySec), false);
                        }
                        else
                        {
                            long cnt = resp != null ? QuotaJsonLong(resp, "collected", 0) : 0;
                            ShowQuotaActionFeedback(UiFmt("quota.collected_fmt", "已完成本地额度采集（共 {0} 个实例）。", cnt), false);
                        }
                    }
                    else if (action == "toggle_cloud_api")
                    {
                        bool enabled = resp != null && GroupChatJsonBool(resp, "cloud_api_enabled", false);
                        quotaCloudApiEnabled = enabled;
                        ShowQuotaActionFeedback(enabled
                            ? UiStr("quota.cloud_enabled_msg", "已开启 Claude / Antigravity 云端额度查询。")
                            : UiStr("quota.cloud_disabled_msg", "已关闭云端额度查询（仅离线本地采集）。"), false);
                    }
                    else if (action == "ack_alert")
                    {
                        ShowQuotaActionFeedback(UiStr("quota.ack_ok", "已确认该条额度告警。"), false);
                    }
                    else if (action == "manual_unblock")
                    {
                        ShowQuotaActionFeedback(UiStr("quota.unblock_ok", "已临时恢复该账户池派活 30 分钟；若再次收到 429 将重新熔断。"), false);
                    }
                    else if (action == "manual_disable")
                    {
                        bool dis = resp != null && GroupChatJsonBool(resp, "manual_disabled", false);
                        ShowQuotaActionFeedback(dis
                            ? UiStr("quota.disabled_ok", "已禁用该账户池派活。")
                            : UiStr("quota.enabled_ok", "已恢复该账户池派活。"), false);
                    }

                    RefreshQuotaOverview(true);
                };

                if (window != null)
                {
                    try { window.Dispatcher.BeginInvoke(finishUi); } catch { }
                }
            });
        }

        private void ShowQuotaActionFeedback(string message, bool isError)
        {
            if (quotaActionFeedbackBanner == null || quotaActionFeedbackText == null) return;
            if (string.IsNullOrEmpty(message))
            {
                quotaActionFeedbackBanner.Visibility = Visibility.Collapsed;
                return;
            }
            quotaActionFeedbackBanner.Background = isError ? GcBrush("#FEF2F2") : GcBrush("#EEF2FF");
            quotaActionFeedbackBanner.BorderBrush = isError ? GcBrush("#FCA5A5") : GcBrush("#C7D2FE");
            quotaActionFeedbackText.Foreground = isError ? GcBrush("#B91C1C") : GcBrush("#3730A3");
            quotaActionFeedbackText.Text = message;
            quotaActionFeedbackBanner.Visibility = Visibility.Visible;
        }

        private void SyncQuotaCloudToggleFromCache()
        {
            if (quotaCloudToggleBox == null) return;
            quotaSuppressEvents = true;
            try { quotaCloudToggleBox.IsChecked = quotaCloudApiEnabled; }
            finally { quotaSuppressEvents = false; }
        }

        private void UpdateQuotaEntryBadges()
        {
            int n = quotaActiveAlerts != null ? quotaActiveAlerts.Count : 0;
            bool hasCritical = false;
            if (quotaActiveAlerts != null)
            {
                foreach (var a in quotaActiveAlerts)
                {
                    string lvl = GroupChatJsonStr(a, "level", "");
                    if (lvl == "10" || lvl == "exhausted") hasCritical = true;
                }
            }

            if (quotaSidebarButton != null)
            {
                quotaSidebarButton.Content = n > 0
                    ? Q.SidebarTitle + " (" + n.ToString(CultureInfo.InvariantCulture) + ")"
                    : Q.SidebarTitle;
                if (!quotaOverviewVisible)
                {
                    quotaSidebarButton.Foreground = n > 0
                        ? GcBrush(hasCritical ? "#C2410C" : "#B45309")
                        : GcBrush("#374151");
                }
            }
            if (quotaHeaderButton != null)
            {
                quotaHeaderButton.Content = n > 0
                    ? Q.HeaderButton + " (" + n.ToString(CultureInfo.InvariantCulture) + ")"
                    : Q.HeaderButton;
                quotaHeaderButton.Background = n > 0
                    ? GcBrush(hasCritical ? "#FFEDD5" : "#FEF3C7")
                    : GcBrush("#F3F4F6");
                quotaHeaderButton.Foreground = n > 0
                    ? GcBrush(hasCritical ? "#C2410C" : "#B45309")
                    : GcBrush("#374151");
                quotaHeaderButton.BorderBrush = n > 0
                    ? GcBrush(hasCritical ? "#F97316" : "#F59E0B")
                    : GcBrush("#E5E7EB");
            }
        }

        private void UpdateQuotaAlertBanner()
        {
            if (quotaAlertBanner == null || quotaAlertBannerText == null) return;
            if (quotaActiveAlerts == null || quotaActiveAlerts.Count == 0)
            {
                quotaBannerAlertId = "";
                quotaAlertBanner.Visibility = Visibility.Collapsed;
                return;
            }

            // 优先展示最严重的一条未确认告警（已耗尽 > 10% > 20%）。
            Dictionary<string, object> chosen = quotaActiveAlerts[0];
            int bestRank = QuotaAlertRank(GroupChatJsonStr(chosen, "level", ""));
            foreach (var a in quotaActiveAlerts)
            {
                int r = QuotaAlertRank(GroupChatJsonStr(a, "level", ""));
                if (r > bestRank)
                {
                    bestRank = r;
                    chosen = a;
                }
            }

            quotaBannerAlertId = GroupChatJsonStr(chosen, "alert_id", "");
            string level = GroupChatJsonStr(chosen, "level", "");
            string pk = GroupChatJsonStr(chosen, "pool_key", "");
            string winKey = GroupChatJsonStr(chosen, "window_key", "");
            bool isEst = GroupChatJsonBool(chosen, "is_estimated", false);
            double? pct = QuotaJsonNullableDouble(chosen, "remaining_pct");
            string poolName = ResolveQuotaPoolDisplayName(pk);
            string levelText = level == "exhausted" ? Q.Exhausted : (level == "10" ? Q.Critical10 : Q.Low20);
            string pctText = pct.HasValue ? (Math.Round(Math.Max(0.0, Math.Min(100.0, pct.Value))).ToString("0", CultureInfo.InvariantCulture) + "%") : G.QuotaPlaceholder;
            string estSuffix = isEst ? " (" + Q.Estimated + ")" : "";

            string msg = UiFmt("quota.alert_banner_fmt", "额度告警 · {0} [{1}] {2}，剩余 {3}{4}", poolName, winKey, levelText, pctText, estSuffix);
            if (quotaActiveAlerts.Count > 1)
            {
                msg += UiFmt("quota.alert_more_fmt", "（共 {0} 条未确认）", quotaActiveAlerts.Count);
            }

            bool severe = level == "exhausted" || level == "10";
            quotaAlertBanner.Background = GcBrush(severe ? "#FEF2F2" : "#FFF7ED");
            quotaAlertBanner.BorderBrush = GcBrush(severe ? "#FCA5A5" : "#FDBA74");
            quotaAlertBannerText.Foreground = GcBrush(severe ? "#B91C1C" : "#9A3412");
            quotaAlertBannerText.Text = msg;
            quotaAlertBanner.Visibility = Visibility.Visible;
        }

        private static int QuotaAlertRank(string level)
        {
            if (level == "exhausted") return 3;
            if (level == "10") return 2;
            if (level == "20") return 1;
            return 0;
        }

        private string ResolveQuotaPoolDisplayName(string poolKey)
        {
            Dictionary<string, object> p;
            if (!string.IsNullOrEmpty(poolKey) && quotaPoolsByKey != null && quotaPoolsByKey.TryGetValue(poolKey, out p) && p != null)
            {
                string label = GroupChatJsonStr(p, "label", "");
                if (!string.IsNullOrEmpty(label)) return label;
                string ps = GroupChatJsonStr(p, "pool_short", "");
                if (!string.IsNullOrEmpty(ps)) return ps;
            }
            if (!string.IsNullOrEmpty(poolKey) && poolKey.Length > 8) return poolKey.Substring(poolKey.Length - 8);
            return poolKey ?? "";
        }

        private void RefreshQuotaCapsulesInHeader()
        {
            if (roomHeaderMembersPanel == null || roomCurrentMembers == null || roomCurrentMembers.Count == 0) return;
            RenderGroupChatHeaderMembers();
        }

        private bool TryGetMemberQuotaRingInfo(
            string memberKey,
            bool isRemote,
            out double? pct,
            out string badgeText,
            out string ringColorHex,
            out string tipDetail)
        {
            pct = null;
            badgeText = isRemote ? UiStr("webmcp.inst.quota_unknown", "未知") : G.QuotaPlaceholder;
            ringColorHex = "#CBD5E1";
            tipDetail = isRemote ? Q.RemoteTip : G.QuotaPlaceholderTip;
            if (isRemote || string.IsNullOrEmpty(memberKey))
                return false;

            string bgHex;
            string fgHex;
            string borderHex;
            bool bold;
            bool matched = ResolveMemberQuotaDisplay(memberKey, out badgeText, out bgHex, out fgHex, out borderHex, out bold, out tipDetail);
            if (!matched)
                return false;

            Dictionary<string, object> inst;
            if (quotaInstancesByMemberKey != null && quotaInstancesByMemberKey.TryGetValue(memberKey, out inst) && inst != null)
            {
                string cs = GroupChatJsonStr(inst, "collect_status", "");
                if (cs != "not_logged_in" && cs != "ls_not_running" && cs != "unavailable")
                {
                    double? wp = QuotaJsonNullableDouble(inst, "remaining_pct_worst");
                    if (!wp.HasValue)
                    {
                        string pk = GroupChatJsonStr(inst, "pool_key", "");
                        Dictionary<string, object> pool;
                        if (!string.IsNullOrEmpty(pk) && quotaPoolsByKey != null && quotaPoolsByKey.TryGetValue(pk, out pool) && pool != null)
                            wp = QuotaJsonNullableDouble(pool, "remaining_pct_worst");
                    }
                    if (wp.HasValue)
                    {
                        double clamped = Math.Max(0.0, Math.Min(100.0, wp.Value));
                        pct = clamped;
                        if (clamped >= 40.0) ringColorHex = "#16A34A";
                        else if (clamped >= 15.0) ringColorHex = "#D97706";
                        else ringColorHex = "#DC2626";
                    }
                }
            }
            return true;
        }

        // ==================================================================
        // 群聊头部成员额度胶囊着色与硬口径判定
        // ==================================================================

        private void ApplyQuotaToMemberCapsule(Border capsuleOuter, TextBlock quotaTb, string memberKey, string memberKind, bool isRemote, string alias, string transport)
        {
            if (capsuleOuter == null || quotaTb == null) return;

            if (isRemote)
            {
                quotaTb.Text = G.QuotaPlaceholder;
                quotaTb.ToolTip = Q.RemoteTip;
                return;
            }

            string badgeText;
            string bgHex;
            string fgHex;
            string borderHex;
            bool bold;
            string tipDetail;

            bool matched = ResolveMemberQuotaDisplay(memberKey, out badgeText, out bgHex, out fgHex, out borderHex, out bold, out tipDetail);
            if (!matched) return;

            string baseTip = alias + " (" + UiStr("gc.kind_local_instance", "本地实例/成员") + ")  "
                + UiStr("gc.transport_label", "传输") + ": "
                + (string.IsNullOrEmpty(transport) ? UiStr("gc.unreported", "未上报") : transport);
            string fullTip = baseTip + "\n" + tipDetail;

            quotaTb.Text = badgeText;
            quotaTb.Foreground = GcBrush(fgHex);
            quotaTb.FontWeight = bold ? FontWeights.Bold : FontWeights.SemiBold;
            quotaTb.Margin = new Thickness(0);
            quotaTb.ToolTip = fullTip;
            capsuleOuter.ToolTip = fullTip;

            // 告警/耗尽态突出边框颜色。
            if (borderHex == "#F97316" || borderHex == "#F59E0B" || borderHex == "#FCA5A5")
            {
                capsuleOuter.BorderBrush = GcBrush(borderHex);
                capsuleOuter.BorderThickness = new Thickness(1);
            }

            // 给额度文本包一个紧凑色块胶囊，点击可直接跳「额度总览」。
            var row = capsuleOuter.Child as StackPanel;
            if (row != null)
            {
                int idx = row.Children.IndexOf(quotaTb);
                if (idx >= 0)
                {
                    row.Children.RemoveAt(idx);
                    var pill = new Border
                    {
                        Background = GcBrush(bgHex),
                        BorderBrush = GcBrush(borderHex),
                        BorderThickness = new Thickness(1),
                        CornerRadius = GcCorners(9),
                        Padding = new Thickness(6, 1, 6, 1),
                        Margin = new Thickness(6, 0, 0, 0),
                        VerticalAlignment = VerticalAlignment.Center,
                        Cursor = Cursors.Hand,
                        ToolTip = fullTip
                    };
                    pill.Child = quotaTb;
                    pill.MouseLeftButtonUp += delegate(object s, MouseButtonEventArgs e)
                    {
                        e.Handled = true;
                        SetQuotaOverviewVisible(true);
                    };
                    row.Children.Insert(idx, pill);
                }
            }
        }

        private bool ResolveMemberQuotaDisplay(
            string memberKey,
            out string badgeText,
            out string bgHex,
            out string fgHex,
            out string borderHex,
            out bool bold,
            out string tipDetail)
        {
            badgeText = G.QuotaPlaceholder;
            bgHex = "#F3F4F6";
            fgHex = "#6B7280";
            borderHex = "#E5E7EB";
            bold = false;
            tipDetail = "";

            Dictionary<string, object> inst;
            if (string.IsNullOrEmpty(memberKey) || quotaInstancesByMemberKey == null || !quotaInstancesByMemberKey.TryGetValue(memberKey, out inst) || inst == null)
            {
                return false;
            }

            string collectStatus = GroupChatJsonStr(inst, "collect_status", "");
            string capability = GroupChatJsonStr(inst, "capability", "");
            string collectMsg = GroupChatJsonStr(inst, "collect_message", "");
            string poolKey = GroupChatJsonStr(inst, "pool_key", "");

            Dictionary<string, object> pool = null;
            if (!string.IsNullOrEmpty(poolKey) && quotaPoolsByKey != null)
            {
                quotaPoolsByKey.TryGetValue(poolKey, out pool);
            }

            // 规则 A：未登录绝不显示 100%。
            if (collectStatus == "not_logged_in" || capability == "not_logged_in")
            {
                badgeText = Q.NotLoggedIn;
                bgHex = "#F3F4F6";
                fgHex = "#6B7280";
                borderHex = "#D1D5DB";
                bold = false;
                tipDetail = UiStr("quota.tip_not_logged_in", "额度状态：未登录（无法读取剩余额度，绝不按 100% 估算）");
                if (!string.IsNullOrEmpty(collectMsg)) tipDetail += "\n" + collectMsg;
                return true;
            }

            // 规则 B：AG Language Server 未运行绝不算耗尽。
            if (collectStatus == "ls_not_running")
            {
                badgeText = Q.LsNotRunning;
                bgHex = "#F1F5F9";
                fgHex = "#64748B";
                borderHex = "#CBD5E1";
                bold = false;
                tipDetail = UiStr("quota.tip_ls_not_running", "额度状态：Antigravity LS 未运行（不算额度耗尽）");
                if (!string.IsNullOrEmpty(collectMsg)) tipDetail += "\n" + collectMsg;
                return true;
            }

            string poolTip = pool != null ? BuildQuotaPoolTooltip(pool) : (UiStr("quota.tip_collect_status_prefix", "采集状态：") + QuotaCollectStatusLabel(collectStatus));

            // 规则 C：手动禁用。
            if (pool != null && GroupChatJsonBool(pool, "manual_disabled", false))
            {
                badgeText = Q.Disabled;
                bgHex = "#E5E7EB";
                fgHex = "#4B5563";
                borderHex = "#D1D5DB";
                bold = true;
                tipDetail = UiStr("quota.tip_disabled_line", "额度状态：已手动禁用派活") + "\n" + poolTip;
                return true;
            }

            // 规则 D：硬耗尽 / 熔断冷却中（尊重 manual_override_until）。
            if (pool != null)
            {
                string qstate = GroupChatJsonStr(pool, "quota_state", "");
                double? overrideUntil = QuotaJsonNullableDouble(pool, "manual_override_until");
                bool overrideActive = overrideUntil.HasValue && quotaServerTime > 0 && overrideUntil.Value > quotaServerTime;
                bool isExhausted = (qstate == "exhausted" || qstate == "circuit_open")
                    || (GroupChatJsonBool(pool, "exhausted", false) && !overrideActive);
                if (isExhausted)
                {
                    badgeText = Q.Exhausted;
                    bgHex = "#FEE2E2";
                    fgHex = "#B91C1C";
                    borderHex = "#FCA5A5";
                    bold = true;
                    tipDetail = UiStr("quota.tip_state_prefix", "额度状态：") + (qstate == "circuit_open" ? Q.CircuitOpen : Q.Exhausted) + "\n" + poolTip;
                    return true;
                }
            }

            // 规则 E：权威非估算 remaining_pct_worst。
            if (pool != null)
            {
                double? authPct = QuotaJsonNullableDouble(pool, "remaining_pct_worst");
                if (authPct.HasValue)
                {
                    double clamped = Math.Max(0.0, Math.Min(100.0, authPct.Value));
                    badgeText = Math.Round(clamped).ToString("0", CultureInfo.InvariantCulture) + "%";
                    if (clamped <= 10.0)
                    {
                        bgHex = "#FFEDD5";
                        fgHex = "#C2410C";
                        borderHex = "#F97316";
                        bold = true;
                    }
                    else if (clamped <= 20.0)
                    {
                        bgHex = "#FEF3C7";
                        fgHex = "#B45309";
                        borderHex = "#F59E0B";
                        bold = true;
                    }
                    else
                    {
                        bgHex = "#DCFCE7";
                        fgHex = "#15803D";
                        borderHex = "#86EFAC";
                        bold = false;
                    }
                    tipDetail = poolTip;
                    return true;
                }

                // 规则 F：仅存在估算窗口时，强制带「估算」标签，即使 0% 也不标「已耗尽」。
                var windows = GroupChatJsonDictList(pool, "windows");
                double? estWorst = null;
                foreach (var w in windows)
                {
                    if (!GroupChatJsonBool(w, "is_estimated", false)) continue;
                    if (GroupChatJsonBool(w, "stale", false)) continue;
                    double? wp = QuotaJsonNullableDouble(w, "remaining_pct");
                    if (!wp.HasValue) continue;
                    if (!estWorst.HasValue || wp.Value < estWorst.Value) estWorst = wp.Value;
                }
                if (estWorst.HasValue)
                {
                    double clampedEst = Math.Max(0.0, Math.Min(100.0, estWorst.Value));
                    badgeText = "~" + Math.Round(clampedEst).ToString("0", CultureInfo.InvariantCulture) + "% " + Q.Estimated;
                    bgHex = "#FEF9C3";
                    fgHex = "#854D0E";
                    borderHex = "#FDE047";
                    bold = false;
                    tipDetail = UiStr("quota.tip_estimated_line", "数据为本地预算估算，不触发自动硬熔断") + "\n" + poolTip;
                    return true;
                }
            }

            // 规则 G：仅消耗统计（无法直读剩余额度）。
            if (capability == "consumption_only")
            {
                badgeText = Q.ConsumptionOnly;
                bgHex = "#F3F4F6";
                fgHex = "#6B7280";
                borderHex = "#E5E7EB";
                bold = false;
                tipDetail = UiStr("quota.tip_consumption_only_line", "仅可统计本地消耗量，无法读取官方剩余额度。") + "\n" + poolTip;
                return true;
            }

            // 规则 H：无可读数据回退占位。
            return false;
        }

        private string BuildQuotaPoolTooltip(Dictionary<string, object> pool)
        {
            string label = GroupChatJsonStr(pool, "label", GroupChatJsonStr(pool, "pool_short", ""));
            var lines = new List<string>();
            lines.Add(UiFmt("quota.tip_pool_fmt", "账户池：{0}（{1}）", label, QuotaIdentityBasisLabel(GroupChatJsonStr(pool, "identity_basis", ""))));

            var windows = GroupChatJsonDictList(pool, "windows");
            if (windows.Count == 0)
            {
                lines.Add(UiStr("quota.tip_no_windows", "窗口：暂无可读窗口读数"));
            }
            else
            {
                foreach (var w in windows)
                {
                    string wk = GroupChatJsonStr(w, "window_key", "");
                    bool isEst = GroupChatJsonBool(w, "is_estimated", false);
                    bool stale = GroupChatJsonBool(w, "stale", false);
                    double? pct = QuotaJsonNullableDouble(w, "remaining_pct");
                    double? cd = QuotaJsonNullableDouble(w, "countdown_s");
                    string pctStr = pct.HasValue
                        ? (Math.Round(Math.Max(0.0, Math.Min(100.0, pct.Value))).ToString("0", CultureInfo.InvariantCulture) + "%")
                        : Q.Unknown;
                    string tag = isEst ? Q.Estimated : Q.Direct;
                    string line = UiFmt("quota.tip_window_fmt", "{0}：剩余 {1} [{2}]", wk, pctStr, tag + (stale ? "·" + Q.StaleTag : ""));
                    if (cd.HasValue) line += UiFmt("quota.tip_resets_in_fmt", "，预计 {0} 后重置", FormatQuotaCountdown(cd));
                    lines.Add(line);
                }
            }
            return string.Join("\n", lines.ToArray());
        }

        // ==================================================================
        // 额度总览页渲染
        // ==================================================================

        private void RenderQuotaOverview()
        {
            if (quotaOverviewPoolsList == null || quotaOverviewDailyList == null) return;
            SyncQuotaCloudToggleFromCache();
            UpdateQuotaDaysButtonStyles();
            RenderQuotaOverviewAlerts();
            RenderQuotaOverviewPools();
            RenderQuotaOverviewUnbound();
            RenderQuotaOverviewDaily();
        }

        private void RenderQuotaOverviewAlerts()
        {
            if (quotaOverviewAlertsSection == null || quotaOverviewAlertsList == null) return;
            var card = quotaOverviewAlertsSection.Tag as Border;
            quotaOverviewAlertsList.Children.Clear();
            if (quotaActiveAlerts == null || quotaActiveAlerts.Count == 0)
            {
                if (card != null) card.Visibility = Visibility.Collapsed;
                return;
            }
            if (card != null) card.Visibility = Visibility.Visible;

            foreach (var a in quotaActiveAlerts)
            {
                string aid = GroupChatJsonStr(a, "alert_id", "");
                string pk = GroupChatJsonStr(a, "pool_key", "");
                string wk = GroupChatJsonStr(a, "window_key", "");
                string level = GroupChatJsonStr(a, "level", "");
                bool isEst = GroupChatJsonBool(a, "is_estimated", false);
                double? pct = QuotaJsonNullableDouble(a, "remaining_pct");
                double? resetsAt = QuotaJsonNullableDouble(a, "resets_at");
                double? cd = (resetsAt.HasValue && quotaServerTime > 0) ? (double?)(resetsAt.Value - quotaServerTime) : null;

                bool severe = level == "10" || level == "exhausted";
                var rowBorder = new Border
                {
                    Background = GcBrush(severe ? "#FEF2F2" : "#FFF7ED"),
                    BorderBrush = GcBrush(severe ? "#FCA5A5" : "#FDBA74"),
                    BorderThickness = new Thickness(1),
                    CornerRadius = GcCorners(8),
                    Padding = new Thickness(10, 7, 10, 7),
                    Margin = new Thickness(0, 0, 0, 6)
                };
                var grid = new Grid();
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                var info = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                string lvlText = level == "exhausted" ? Q.Exhausted : (level == "10" ? Q.Critical10 : Q.Low20);
                info.Children.Add(QuotaMakePill(lvlText, severe ? "#FEE2E2" : "#FEF3C7", severe ? "#B91C1C" : "#B45309", severe ? "#FCA5A5" : "#F59E0B", FontWeights.Bold, 10.5));
                string desc = UiFmt("quota.alert_row_fmt", " {0} · {1} · 剩余 {2}",
                    ResolveQuotaPoolDisplayName(pk),
                    wk,
                    pct.HasValue ? Math.Round(pct.Value).ToString("0", CultureInfo.InvariantCulture) + "%" : G.QuotaPlaceholder);
                if (isEst) desc += " (" + Q.Estimated + ")";
                if (cd.HasValue) desc += " · " + UiFmt("quota.resets_suffix_fmt", "{0} 后重置", FormatQuotaCountdown(cd));
                var descTb = GcText(desc, 12, GcBrush("#1F2937"), FontWeights.Normal);
                descTb.Margin = new Thickness(6, 0, 0, 0);
                descTb.VerticalAlignment = VerticalAlignment.Center;
                info.Children.Add(descTb);
                grid.Children.Add(info);

                var ackBtn = GcFlatButton(Q.AckAlert, 0, Brushes.White, GcBrush(severe ? "#B91C1C" : "#9A3412"), GcBrush(severe ? "#FCA5A5" : "#FDBA74"));
                ackBtn.MinHeight = 24;
                ackBtn.Padding = new Thickness(8, 2, 8, 2);
                ackBtn.FontSize = 11;
                string capturedAid = aid;
                ackBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    InvokeQuotaAction("ack_alert", new Dictionary<string, object> { { "alert_id", capturedAid } });
                };
                grid.Children.Add(ackBtn);
                Grid.SetColumn(ackBtn, 1);

                rowBorder.Child = grid;
                quotaOverviewAlertsList.Children.Add(rowBorder);
            }
        }

        private List<Dictionary<string, object>> GetVisibleQuotaPools()
        {
            var result = new List<Dictionary<string, object>>();
            if (quotaPoolsList == null || quotaPoolsList.Count == 0) return result;
            bool hasInstances = quotaInstancesList != null && quotaInstancesList.Count > 0;
            if (!hasInstances) return new List<Dictionary<string, object>>(quotaPoolsList);

            var boundPoolKeys = new HashSet<string>(StringComparer.Ordinal);
            foreach (var inst in quotaInstancesList)
            {
                string ipk = GroupChatJsonStr(inst, "pool_key", "");
                if (!string.IsNullOrEmpty(ipk)) boundPoolKeys.Add(ipk);
            }

            foreach (var pool in quotaPoolsList)
            {
                string pk = GroupChatJsonStr(pool, "pool_key", "");
                bool isBound = !string.IsNullOrEmpty(pk) && boundPoolKeys.Contains(pk);
                var wins = GroupChatJsonDictList(pool, "windows");
                long tokToday = JsonLong(pool, "today_tokens");
                long callsToday = JsonLong(pool, "today_calls");
                bool manualDisabled = GroupChatJsonBool(pool, "manual_disabled", false);
                if (isBound || wins.Count > 0 || tokToday > 0 || callsToday > 0 || manualDisabled)
                {
                    result.Add(pool);
                }
            }
            return result.Count > 0 ? result : new List<Dictionary<string, object>>(quotaPoolsList);
        }

        private void RenderQuotaOverviewPools()
        {
            quotaOverviewPoolsList.Children.Clear();
            if (quotaPoolsList == null || quotaPoolsList.Count == 0)
            {
                if (quotaHubOffline && !quotaHasLoadedOnce)
                {
                    var offlineRow = new StackPanel { Orientation = Orientation.Vertical };
                    var offlineMsg = GcText(UiStr("quota.hub_offline_hint", "MCP 服务未运行，暂无法读取实时额度；请先在「连接」页启动服务后再刷新。"), 12, GcBrush("#6B7280"), FontWeights.Normal);
                    offlineMsg.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                    offlineMsg.Margin = new Thickness(0, 0, 0, 8);
                    offlineRow.Children.Add(offlineMsg);
                    var goHomeBtn = new Button
                    {
                        Content = UiStr("quota.go_connection", "前往连接页"),
                        FontSize = 12,
                        MinHeight = 28,
                        Padding = new Thickness(12, 3, 12, 3),
                        HorizontalAlignment = HorizontalAlignment.Left
                    };
                    SetDynamicStyle(goHomeBtn, "DsButtonBase");
                    goHomeBtn.Click += delegate { NavigateUnifiedRoute("Home", null); };
                    offlineRow.Children.Add(goHomeBtn);
                    quotaOverviewPoolsList.Children.Add(offlineRow);
                    return;
                }
                quotaOverviewPoolsList.Children.Add(GcText(quotaHasLoadedOnce ? Q.PoolsEmpty : UiStr("quota.loading_data", "正在加载额度数据…"), 12, GcBrush("#6B7280"), FontWeights.Normal));
                return;
            }

            foreach (var pool in GetVisibleQuotaPools())
            {
                quotaOverviewPoolsList.Children.Add(BuildQuotaPoolCard(pool));
            }
        }

        private Border BuildQuotaPoolCard(Dictionary<string, object> pool)
        {
            string pk = GroupChatJsonStr(pool, "pool_key", "");
            string label = GroupChatJsonStr(pool, "label", GroupChatJsonStr(pool, "pool_short", pk));
            string kind = GroupChatJsonStr(pool, "kind", "");
            string basis = GroupChatJsonStr(pool, "identity_basis", "");
            string qstate = GroupChatJsonStr(pool, "quota_state", "unknown");
            bool manualDisabled = GroupChatJsonBool(pool, "manual_disabled", false);
            double? overrideUntil = QuotaJsonNullableDouble(pool, "manual_override_until");
            bool overrideActive = overrideUntil.HasValue && quotaServerTime > 0 && overrideUntil.Value > quotaServerTime;
            bool isExhausted = (qstate == "exhausted" || qstate == "circuit_open")
                || (GroupChatJsonBool(pool, "exhausted", false) && !overrideActive);
            string exhReason = GroupChatJsonStr(pool, "exhausted_reason", "");

            var boundInstances = new List<Dictionary<string, object>>();
            foreach (var inst in quotaInstancesList)
            {
                if (string.Equals(GroupChatJsonStr(inst, "pool_key", ""), pk, StringComparison.Ordinal))
                {
                    boundInstances.Add(inst);
                }
            }
            bool allNotLoggedIn = boundInstances.Count > 0;
            foreach (var bi in boundInstances)
            {
                if (GroupChatJsonStr(bi, "collect_status", "") != "not_logged_in" && GroupChatJsonStr(bi, "capability", "") != "not_logged_in")
                {
                    allNotLoggedIn = false;
                    break;
                }
            }

            var card = new Border
            {
                Background = GcBrush("#FAFBFC"),
                BorderBrush = GcBrush(isExhausted ? "#FCA5A5" : (qstate == "critical_10" ? "#F97316" : (qstate == "low_20" ? "#F59E0B" : "#E5E7EB"))),
                BorderThickness = new Thickness(1),
                CornerRadius = GcCorners(8),
                Padding = new Thickness(12, 10, 12, 10),
                Margin = new Thickness(0, 0, 0, 8)
            };
            var stack = new StackPanel();

            // 头部行：名称 + kind + 归池依据 + 状态胶囊 + 操作按钮。
            var head = new Grid { Margin = new Thickness(0, 0, 0, 6) };
            head.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            head.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var leftInfo = new WrapPanel { VerticalAlignment = VerticalAlignment.Center };
            var lblTb = GcInlineText(label, 13, GcBrush("#111827"), FontWeights.Bold);
            lblTb.Margin = new Thickness(0, 0, 8, 0);
            leftInfo.Children.Add(lblTb);

            var kindPill = QuotaMakePill(string.IsNullOrEmpty(kind) ? "unknown" : kind, "#EEF2FF", "#4338CA", "#C7D2FE", FontWeights.SemiBold, 10.5);
            kindPill.Margin = new Thickness(0, 0, 6, 0);
            leftInfo.Children.Add(kindPill);

            var basisPill = QuotaMakePill(QuotaIdentityBasisLabel(basis), "#F3F4F6", "#4B5563", "#E5E7EB", FontWeights.Normal, 10.5);
            basisPill.Margin = new Thickness(0, 0, 6, 0);
            leftInfo.Children.Add(basisPill);

            string stText = Q.Unknown;
            string stBg = "#F3F4F6";
            string stFg = "#6B7280";
            string stBd = "#E5E7EB";
            if (manualDisabled) { stText = Q.Disabled; stBg = "#E5E7EB"; stFg = "#4B5563"; stBd = "#D1D5DB"; }
            else if (qstate == "circuit_open") { stText = Q.CircuitOpen; stBg = "#FEE2E2"; stFg = "#B91C1C"; stBd = "#FCA5A5"; }
            else if (isExhausted) { stText = Q.Exhausted; stBg = "#FEE2E2"; stFg = "#B91C1C"; stBd = "#FCA5A5"; }
            else if (qstate == "critical_10") { stText = Q.Critical10; stBg = "#FFEDD5"; stFg = "#C2410C"; stBd = "#F97316"; }
            else if (qstate == "low_20") { stText = Q.Low20; stBg = "#FEF3C7"; stFg = "#B45309"; stBd = "#F59E0B"; }
            else if (qstate == "ok") { stText = Q.NormalOk; stBg = "#DCFCE7"; stFg = "#15803D"; stBd = "#86EFAC"; }
            else if (allNotLoggedIn) { stText = Q.NotLoggedIn; stBg = "#F3F4F6"; stFg = "#6B7280"; stBd = "#D1D5DB"; }
            leftInfo.Children.Add(QuotaMakePill(stText, stBg, stFg, stBd, FontWeights.SemiBold, 10.5));
            head.Children.Add(leftInfo);

            var actionRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            string capturedPk = pk;
            if (isExhausted || qstate == "circuit_open")
            {
                var unblockBtn = GcFlatButton(Q.Unblock30m, 0, Brushes.White, GcBrush("#B45309"), GcBrush("#F59E0B"));
                unblockBtn.MinHeight = 24;
                unblockBtn.Padding = new Thickness(8, 2, 8, 2);
                unblockBtn.FontSize = 11;
                unblockBtn.Margin = new Thickness(0, 0, 6, 0);
                unblockBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    InvokeQuotaAction("manual_unblock", new Dictionary<string, object> { { "pool_key", capturedPk }, { "minutes", 30 } });
                };
                actionRow.Children.Add(unblockBtn);
            }
            bool targetDisable = !manualDisabled;
            var disBtn = GcFlatButton(manualDisabled ? Q.EnableDispatch : Q.DisableDispatch, 0, Brushes.White, GcBrush("#374151"), GcBrush("#D1D5DB"));
            disBtn.MinHeight = 24;
            disBtn.Padding = new Thickness(8, 2, 8, 2);
            disBtn.FontSize = 11;
            disBtn.Click += delegate(object s, RoutedEventArgs e)
            {
                InvokeQuotaAction("manual_disable", new Dictionary<string, object> { { "pool_key", capturedPk }, { "enabled", targetDisable } });
            };
            actionRow.Children.Add(disBtn);
            head.Children.Add(actionRow);
            Grid.SetColumn(actionRow, 1);
            stack.Children.Add(head);
            AppendDualWindowBreakdown(stack, pool);

            if (!string.IsNullOrEmpty(exhReason) && isExhausted)
            {
                var reasonTb = GcText(UiStr("quota.unavail_reason_prefix", "不可用原因：") + exhReason, 11, GcBrush("#B91C1C"), FontWeights.Normal);
                reasonTb.Margin = new Thickness(0, 0, 0, 4);
                stack.Children.Add(reasonTb);
            }

            // 窗口列表。
            var windows = GroupChatJsonDictList(pool, "windows");
            if (windows.Count == 0)
            {
                stack.Children.Add(GcText(allNotLoggedIn
                    ? UiStr("quota.windows_not_logged_in", "窗口读数：未登录")
                    : UiStr("quota.windows_none", "窗口读数：暂无"), 11.5, GcBrush("#6B7280"), FontWeights.Normal));
            }
            else
            {
                foreach (var w in windows)
                {
                    stack.Children.Add(BuildQuotaWindowRow(w, allNotLoggedIn));
                }
            }

            // 绑定实例列表。
            if (boundInstances.Count > 0)
            {
                var instHeader = GcText(UiFmt("quota.bound_instances_fmt", "绑定实例（{0}）：", boundInstances.Count), 11, GcBrush("#6B7280"), FontWeights.SemiBold);
                instHeader.Margin = new Thickness(0, 6, 0, 3);
                stack.Children.Add(instHeader);

                foreach (var bi in boundInstances)
                {
                    stack.Children.Add(BuildQuotaInstanceMiniRow(bi));
                }
            }

            card.Child = stack;
            return card;
        }

        private static string FormatQuotaWindowDisplayName(Dictionary<string, object> w)
        {
            string wk = GroupChatJsonStr(w, "window_key", "");
            string low = wk.ToLowerInvariant();
            string group = "";
            object metaObj;
            if (w != null && w.TryGetValue("meta", out metaObj))
            {
                var meta = metaObj as Dictionary<string, object>;
                if (meta != null)
                    group = GroupChatJsonStr(meta, "group", "").ToLowerInvariant();
            }

            string win5h = UiStr("quota.win_5h_full", "5 小时窗口");
            string winWeek = UiStr("quota.win_weekly_full", "周窗口");
            bool is5h = low.IndexOf("5h", StringComparison.Ordinal) >= 0 || low.IndexOf("five_hour", StringComparison.Ordinal) >= 0 || low.IndexOf("primary", StringComparison.Ordinal) >= 0;
            bool isWeek = low.IndexOf("week", StringComparison.Ordinal) >= 0 || low.IndexOf("7d", StringComparison.Ordinal) >= 0 || low.IndexOf("secondary", StringComparison.Ordinal) >= 0;

            if (low.StartsWith("3p-", StringComparison.Ordinal) || low.StartsWith("3p:", StringComparison.Ordinal) ||
                group.IndexOf("claude", StringComparison.Ordinal) >= 0 || group.IndexOf("gpt", StringComparison.Ordinal) >= 0)
            {
                if (is5h) return "Claude / GPT · " + win5h;
                if (isWeek) return "Claude / GPT · " + winWeek;
            }
            if (low.StartsWith("gemini-", StringComparison.Ordinal) || low.StartsWith("gemini:", StringComparison.Ordinal) ||
                group.IndexOf("gemini", StringComparison.Ordinal) >= 0)
            {
                if (is5h) return "Gemini · " + win5h;
                if (isWeek) return "Gemini · " + winWeek;
            }
            if (low.StartsWith("codex:", StringComparison.Ordinal))
            {
                if (is5h) return "Codex · " + win5h;
                if (isWeek) return "Codex · " + winWeek;
            }
            return wk;
        }

        private static UIElement BuildQuotaWindowRow(Dictionary<string, object> w, bool allNotLoggedIn)
        {
            string wk = GroupChatJsonStr(w, "window_key", "");
            string displayWk = FormatQuotaWindowDisplayName(w);
            double? pct = QuotaJsonNullableDouble(w, "remaining_pct");
            bool isEst = GroupChatJsonBool(w, "is_estimated", false);
            bool stale = GroupChatJsonBool(w, "stale", false);
            double? cd = QuotaJsonNullableDouble(w, "countdown_s");
            string src = GroupChatJsonStr(w, "source", "");

            var row = new Grid { Margin = new Thickness(0, 3, 0, 3) };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(190, GridUnitType.Pixel) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var nameTb = GcInlineText(displayWk, 11.5, GcBrush("#374151"), FontWeights.SemiBold);
            nameTb.VerticalAlignment = VerticalAlignment.Center;
            nameTb.TextTrimming = TextTrimming.CharacterEllipsis;
            nameTb.ToolTip = wk + " (" + src + ")";
            row.Children.Add(nameTb);

            // 进度条。
            var barHost = new Border
            {
                Height = 8,
                Background = GcBrush("#E5E7EB"),
                CornerRadius = GcCorners(4),
                Margin = new Thickness(8, 0, 10, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            if (pct.HasValue)
            {
                double clamped = Math.Max(0.0, Math.Min(100.0, pct.Value));
                string fillHex = isEst ? "#EAB308" : (clamped <= 10.0 ? "#EA580C" : (clamped <= 20.0 ? "#F59E0B" : "#22C55E"));
                var barGrid = new Grid();
                barGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(clamped, GridUnitType.Star) });
                barGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(Math.Max(0.0001, 100.0 - clamped), GridUnitType.Star) });
                var fill = new Border { Background = GcBrush(fillHex), CornerRadius = GcCorners(4) };
                barGrid.Children.Add(fill);
                barHost.Child = barGrid;
            }
            row.Children.Add(barHost);
            Grid.SetColumn(barHost, 1);

            // 右侧数值 + 来源 + 重置倒计时。
            var rightStack = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            string valText;
            string valFg = "#374151";
            if (!pct.HasValue)
            {
                valText = allNotLoggedIn ? Q.NotLoggedIn : Q.Unknown;
                valFg = "#6B7280";
            }
            else if (isEst)
            {
                valText = "~" + Math.Round(Math.Max(0.0, Math.Min(100.0, pct.Value))).ToString("0", CultureInfo.InvariantCulture) + "% " + Q.Estimated;
                valFg = "#854D0E";
            }
            else
            {
                double clamped = Math.Max(0.0, Math.Min(100.0, pct.Value));
                valText = Math.Round(clamped).ToString("0", CultureInfo.InvariantCulture) + "%";
                valFg = clamped <= 10.0 ? "#C2410C" : (clamped <= 20.0 ? "#B45309" : "#15803D");
            }
            var valTb = GcInlineText(valText, 11.5, GcBrush(valFg), FontWeights.Bold);
            valTb.Margin = new Thickness(0, 0, 6, 0);
            rightStack.Children.Add(valTb);

            var tagPill = QuotaMakePill(isEst ? Q.Estimated : Q.Direct, isEst ? "#FEF9C3" : "#ECFDF5", isEst ? "#854D0E" : "#047857", "", FontWeights.Normal, 9.5);
            tagPill.Margin = new Thickness(0, 0, 6, 0);
            rightStack.Children.Add(tagPill);

            if (stale)
            {
                var stalePill = QuotaMakePill(Q.StaleTag, "#F3F4F6", "#6B7280", "", FontWeights.Normal, 9.5);
                stalePill.Margin = new Thickness(0, 0, 6, 0);
                rightStack.Children.Add(stalePill);
            }

            if (cd.HasValue)
            {
                var cdTb = GcInlineText(UiFmt("quota.resets_suffix_fmt", "{0} 后重置", FormatQuotaCountdown(cd)), 10.5, GcBrush("#6B7280"), FontWeights.Normal);
                cdTb.VerticalAlignment = VerticalAlignment.Center;
                rightStack.Children.Add(cdTb);
            }

            row.Children.Add(rightStack);
            Grid.SetColumn(rightStack, 2);
            return row;
        }

        private static UIElement BuildQuotaInstanceMiniRow(Dictionary<string, object> inst)
        {
            string mk = GroupChatJsonStr(inst, "member_key", "");
            string cs = GroupChatJsonStr(inst, "collect_status", "");
            string home = GroupChatJsonStr(inst, "home_path_resolved", "");
            string msg = GroupChatJsonStr(inst, "collect_message", "");

            var wrap = new WrapPanel { Margin = new Thickness(0, 2, 0, 2), VerticalAlignment = VerticalAlignment.Center };
            var mkTb = GcInlineText(mk, 11, GcBrush("#374151"), FontWeights.Normal);
            mkTb.Margin = new Thickness(0, 0, 6, 0);
            wrap.Children.Add(mkTb);

            bool isWarn = cs == "not_logged_in" || cs == "ls_not_running" || cs == "error";
            var stPill = QuotaMakePill(QuotaCollectStatusLabel(cs), isWarn ? "#F1F5F9" : "#DCFCE7", isWarn ? "#475569" : "#15803D", "", FontWeights.Normal, 9.5);
            stPill.Margin = new Thickness(0, 0, 6, 0);
            wrap.Children.Add(stPill);

            if (!string.IsNullOrEmpty(home))
            {
                var pathTb = GcInlineText(QuotaShortPath(home), 10.5, GcBrush("#9CA3AF"), FontWeights.Normal);
                pathTb.ToolTip = home;
                pathTb.Margin = new Thickness(0, 0, 6, 0);
                wrap.Children.Add(pathTb);
            }
            if (!string.IsNullOrEmpty(msg))
            {
                wrap.Children.Add(GcInlineText("· " + msg, 10.5, GcBrush("#6B7280"), FontWeights.Normal));
            }
            return wrap;
        }

        private void RenderQuotaOverviewUnbound()
        {
            if (quotaOverviewUnboundSection == null || quotaOverviewUnboundList == null) return;
            var card = quotaOverviewUnboundSection.Tag as Border;
            quotaOverviewUnboundList.Children.Clear();

            var unbound = new List<Dictionary<string, object>>();
            if (quotaInstancesList != null)
            {
                foreach (var inst in quotaInstancesList)
                {
                    string pk = GroupChatJsonStr(inst, "pool_key", "");
                    if (string.IsNullOrEmpty(pk) || !quotaPoolsByKey.ContainsKey(pk))
                    {
                        unbound.Add(inst);
                    }
                }
            }

            if (unbound.Count == 0)
            {
                if (card != null) card.Visibility = Visibility.Collapsed;
                return;
            }
            if (card != null) card.Visibility = Visibility.Visible;

            foreach (var inst in unbound)
            {
                var row = new Border
                {
                    Background = GcBrush("#F9FAFB"),
                    BorderBrush = GcBrush("#E5E7EB"),
                    BorderThickness = new Thickness(1),
                    CornerRadius = GcCorners(6),
                    Padding = new Thickness(10, 6, 10, 6),
                    Margin = new Thickness(0, 0, 0, 4)
                };
                row.Child = BuildQuotaInstanceMiniRow(inst);
                quotaOverviewUnboundList.Children.Add(row);
            }
        }

        private void RenderQuotaOverviewDaily()
        {
            quotaOverviewDailyList.Children.Clear();
            if (quotaDailyUsage == null)
            {
                quotaDailySummaryText.Text = UiFmt("quota.daily_zero_fmt", "合计 Token：0 · 费用：{0}", G.QuotaPlaceholder);
                quotaOverviewDailyList.Children.Add(GcText(Q.DailyEmpty, 12, GcBrush("#6B7280"), FontWeights.Normal));
                return;
            }

            long grandTokens = QuotaJsonLong(quotaDailyUsage, "total_tokens", 0);
            double? grandCost = QuotaJsonNullableDouble(quotaDailyUsage, "cost_usd");
            string costText = grandCost.HasValue ? ("\u0024" + grandCost.Value.ToString("0.0000", CultureInfo.InvariantCulture)) : G.QuotaPlaceholder;
            quotaDailySummaryText.Text = UiFmt("quota.daily_summary_fmt", "近 {0} 天合计 Token：{1}（{2}） · 费用：{3}",
                quotaOverviewDays,
                FormatQuotaTokens(grandTokens),
                grandTokens.ToString("N0", CultureInfo.InvariantCulture),
                costText);

            var byDay = GroupChatJsonDictList(quotaDailyUsage, "by_day");
            if (byDay.Count > 0)
            {
                var dayWrap = new WrapPanel { Margin = new Thickness(0, 0, 0, 8) };
                foreach (var d in byDay)
                {
                    string day = GroupChatJsonStr(d, "day", "");
                    long dtok = QuotaJsonLong(d, "total_tokens", 0);
                    double? dcost = QuotaJsonNullableDouble(d, "cost_usd");
                    string txt = day + "：" + FormatQuotaTokens(dtok) + (dcost.HasValue ? (" (\u0024" + dcost.Value.ToString("0.0000", CultureInfo.InvariantCulture) + ")") : "");
                    var p = QuotaMakePill(txt, "#F3F4F6", "#374151", "#E5E7EB", FontWeights.Normal, 10.5);
                    p.Margin = new Thickness(0, 0, 6, 4);
                    dayWrap.Children.Add(p);
                }
                quotaOverviewDailyList.Children.Add(dayWrap);
            }

            var rows = GroupChatJsonDictList(quotaDailyUsage, "rows");
            if (rows.Count == 0)
            {
                quotaOverviewDailyList.Children.Add(GcText(Q.DailyEmpty, 12, GcBrush("#6B7280"), FontWeights.Normal));
                return;
            }

            // 表头。
            var hdr = BuildQuotaDailyGridRow(
                UiStr("quota.col_date", "日期"),
                UiStr("quota.col_source_kind", "来源 / 类型"),
                UiStr("quota.col_model", "模型"),
                UiStr("quota.col_granularity", "粒度"),
                "Token",
                UiStr("quota.col_cost", "费用"),
                true);
            hdr.Background = GcBrush("#F3F4F6");
            quotaOverviewDailyList.Children.Add(hdr);

            int maxRows = Math.Min(rows.Count, 120);
            for (int i = 0; i < maxRows; i++)
            {
                var r = rows[i];
                string day = GroupChatJsonStr(r, "day", "");
                string srcKind = GroupChatJsonStr(r, "source", "") + " / " + GroupChatJsonStr(r, "kind", "");
                string model = GroupChatJsonStr(r, "model", "__all__");
                if (model == "__all__") model = UiStr("quota.model_all", "汇总");
                string gran = GroupChatJsonStr(r, "granularity", "config_home") == "workspace_device_aggregate"
                    ? UiStr("quota.gran_device_agg", "本机多实例聚合")
                    : UiStr("quota.gran_single_dir", "单目录");
                long tok = QuotaJsonLong(r, "total_tokens", 0);
                double? cUsd = QuotaJsonNullableDouble(r, "cost_usd");
                string cTxt = cUsd.HasValue ? ("\u0024" + cUsd.Value.ToString("0.0000", CultureInfo.InvariantCulture)) : G.QuotaPlaceholder;
                var line = BuildQuotaDailyGridRow(day, srcKind, model, gran, FormatQuotaTokens(tok), cTxt, false);
                quotaOverviewDailyList.Children.Add(line);
            }
        }

        private static Border BuildQuotaDailyGridRow(string day, string srcKind, string model, string gran, string tok, string cost, bool isHeader)
        {
            var bd = new Border
            {
                BorderBrush = GcBrush("#F3F4F6"),
                BorderThickness = new Thickness(0, 0, 0, 1),
                Padding = new Thickness(6, 5, 6, 5)
            };
            var g = new Grid();
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(90, GridUnitType.Pixel) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(145, GridUnitType.Pixel) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(105, GridUnitType.Pixel) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(76, GridUnitType.Pixel) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(76, GridUnitType.Pixel) });

            FontWeight fw = isHeader ? FontWeights.Bold : FontWeights.Normal;
            Brush fg = isHeader ? GcBrush("#374151") : GcBrush("#4B5563");

            string[] vals = new string[] { day, srcKind, model, gran, tok, cost };
            for (int i = 0; i < vals.Length; i++)
            {
                var tb = GcInlineText(vals[i], isHeader ? 11 : 11, fg, fw);
                tb.TextTrimming = TextTrimming.CharacterEllipsis;
                if (i >= 4) tb.HorizontalAlignment = HorizontalAlignment.Right;
                tb.ToolTip = vals[i];
                g.Children.Add(tb);
                Grid.SetColumn(tb, i);
            }
            bd.Child = g;
            return bd;
        }
    }
}
