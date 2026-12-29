using System;
using System.Collections.Generic;
using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private Border quotaGovernanceCard;

        private static bool ShouldReplaceDualWindowCandidate(Dictionary<string, object> existing, Dictionary<string, object> candidate)
        {
            if (candidate == null) return false;
            if (existing == null) return true;

            bool exStale = GroupChatJsonBool(existing, "stale", false);
            bool caStale = GroupChatJsonBool(candidate, "stale", false);
            if (exStale != caStale) return !caStale;

            bool exEst = GroupChatJsonBool(existing, "is_estimated", false);
            bool caEst = GroupChatJsonBool(candidate, "is_estimated", false);
            if (exEst != caEst) return !caEst;

            double? exPct = QuotaJsonNullableDouble(existing, "remaining_pct");
            double? caPct = QuotaJsonNullableDouble(candidate, "remaining_pct");
            if (caPct.HasValue && (!exPct.HasValue || caPct.Value < exPct.Value))
                return true;
            return false;
        }

        private static void ExtractDualWindows(Dictionary<string, object> pool, out Dictionary<string, object> win5h, out Dictionary<string, object> winWeekly)
        {
            win5h = null;
            winWeekly = null;
            if (pool == null) return;
            var windows = GroupChatJsonDictList(pool, "windows");
            for (int i = 0; i < windows.Count; i++)
            {
                var w = windows[i];
                if (w == null) continue;
                string wk = GroupChatJsonStr(w, "window_key", "").ToLowerInvariant();
                if (wk.IndexOf("week", StringComparison.Ordinal) >= 0 ||
                    wk.IndexOf("7d", StringComparison.Ordinal) >= 0 ||
                    wk.IndexOf("secondary", StringComparison.Ordinal) >= 0)
                {
                    if (ShouldReplaceDualWindowCandidate(winWeekly, w))
                        winWeekly = w;
                }
                else if (wk.IndexOf("5h", StringComparison.Ordinal) >= 0 ||
                         wk.IndexOf("five_hour", StringComparison.Ordinal) >= 0 ||
                         wk.IndexOf("primary", StringComparison.Ordinal) >= 0 ||
                         wk.IndexOf("session", StringComparison.Ordinal) >= 0)
                {
                    if (ShouldReplaceDualWindowCandidate(win5h, w))
                        win5h = w;
                }
                else if (ShouldReplaceDualWindowCandidate(win5h, w))
                {
                    win5h = w;
                }
            }
        }

        private void AppendDualWindowBreakdown(StackPanel poolCardStack, Dictionary<string, object> pool)
        {
            if (poolCardStack == null || pool == null) return;
            Dictionary<string, object> win5h, winWeekly;
            ExtractDualWindows(pool, out win5h, out winWeekly);

            var box = new Border
            {
                CornerRadius = new CornerRadius(10),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(12, 8, 12, 8),
                Margin = new Thickness(0, 6, 0, 6)
            };
            box.SetResourceReference(Border.BackgroundProperty, "Inset");
            box.SetResourceReference(Border.BorderBrushProperty, "Line");

            if (win5h == null && winWeekly == null)
            {
                long tokToday = JsonLong(pool, "today_tokens");
                long callsToday = JsonLong(pool, "today_calls");
                var consTb = new TextBlock
                {
                    Text = string.Format(
                        CultureInfo.InvariantCulture,
                        UiStr("quota.consumption_summary", "无窗口上限 · 今日消耗 {0} tokens（{1} 次调用）"),
                        tokToday, callsToday),
                    FontSize = 11.5
                };
                consTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                box.Child = consTb;
                poolCardStack.Children.Add(box);
                return;
            }

            var grid = new Grid();
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(14, GridUnitType.Pixel) });
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            var col5h = BuildDualWindowBarColumn(UiStr("quota.win_5h_full", "5 小时窗口"), win5h);
            Grid.SetColumn(col5h, 0);
            grid.Children.Add(col5h);

            var colWeek = BuildDualWindowBarColumn(UiStr("quota.win_weekly_full", "周窗口"), winWeekly);
            Grid.SetColumn(colWeek, 2);
            grid.Children.Add(colWeek);

            box.Child = grid;
            poolCardStack.Children.Add(box);
        }

        private StackPanel BuildDualWindowBarColumn(string title, Dictionary<string, object> win)
        {
            var col = new StackPanel();
            var top = new DockPanel { Margin = new Thickness(0, 0, 0, 4) };

            double? pct = win != null ? QuotaJsonNullableDouble(win, "remaining_pct") : null;
            bool isEst = win != null && GroupChatJsonBool(win, "is_estimated", false);
            double? cd = win != null ? QuotaJsonNullableDouble(win, "countdown_s") : null;

            string pctLabel = "--";
            string barColorKey = "Faint";
            double frac = 0.0;
            if (pct.HasValue)
            {
                double clamped = Math.Max(0.0, Math.Min(100.0, pct.Value));
                frac = clamped / 100.0;
                pctLabel = (isEst ? "~" : "") + Math.Round(clamped).ToString("0", CultureInfo.InvariantCulture) + "%";
                if (isEst) pctLabel += " " + UiStr("quota.estimated_tag", "估算");
                barColorKey = clamped <= 10.0 ? "StatusDanger" : (clamped <= 20.0 ? "StatusWarn" : "StatusOk");
            }

            var pctTb = new TextBlock { Text = pctLabel, FontSize = 12, FontWeight = FontWeights.Bold };
            pctTb.SetResourceReference(TextBlock.ForegroundProperty, pct.HasValue ? barColorKey : "Muted");
            DockPanel.SetDock(pctTb, Dock.Right);
            top.Children.Add(pctTb);

            var titleTb = new TextBlock { Text = title, FontSize = 11.5, FontWeight = FontWeights.SemiBold };
            titleTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            top.Children.Add(titleTb);
            col.Children.Add(top);

            // Progress bar
            var track = new Grid { Height = 6, Margin = new Thickness(0, 0, 0, 4) };
            var trackBg = new Border { CornerRadius = new CornerRadius(3) };
            trackBg.SetResourceReference(Border.BackgroundProperty, "Line");
            track.Children.Add(trackBg);
            if (pct.HasValue)
            {
                var fillGrid = new Grid();
                fillGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(Math.Max(0.01, frac), GridUnitType.Star) });
                fillGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(Math.Max(0.0, 1.0 - frac), GridUnitType.Star) });
                var fillBar = new Border { CornerRadius = new CornerRadius(3) };
                fillBar.SetResourceReference(Border.BackgroundProperty, barColorKey);
                Grid.SetColumn(fillBar, 0);
                fillGrid.Children.Add(fillBar);
                track.Children.Add(fillGrid);
            }
            col.Children.Add(track);

            string cdText = (cd.HasValue && cd.Value > 0)
                ? (UiStr("quota.reset_countdown_prefix", "重置倒计时 ") + FormatQuotaCountdown(cd))
                : UiStr("quota.reset_unknown", "暂无重置倒计时");
            var cdTb = new TextBlock { Text = cdText, FontSize = 10.5 };
            cdTb.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            col.Children.Add(cdTb);
            return col;
        }

        private void MountQuotaGovernancePanel(StackPanel overviewBody)
        {
            if (overviewBody == null || quotaGovernanceCard != null) return;

            quotaGovernanceCard = NewDsCard(new Thickness(14, 12, 14, 12));
            quotaGovernanceCard.Margin = new Thickness(0, 12, 0, 0);
            RegisterUnifiedName("QuotaGovernanceCard", quotaGovernanceCard);

            var stack = new StackPanel();
            var title = new TextBlock
            {
                Text = UiStr("quota.gov_title", "池治理操作"),
                FontSize = 13.5,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(0, 0, 0, 8)
            };
            title.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            stack.Children.Add(title);

            var btnRow = new WrapPanel { Orientation = Orientation.Horizontal };
            var mergeBtn = MakeQuotaGovButton(UiStr("quota.gov_merge", "合并池"), "QuotaMergePoolButton");
            mergeBtn.Click += delegate { OpenQuotaMergePoolsDialog(); };

            var splitBtn = MakeQuotaGovButton(UiStr("quota.gov_split", "拆分池"), "QuotaSplitPoolButton");
            splitBtn.Click += delegate { OpenQuotaSplitPoolDialog(); };

            var budgetBtn = MakeQuotaGovButton(UiStr("quota.gov_budget", "预算设置"), "QuotaBudgetButton");
            budgetBtn.Click += delegate { OpenQuotaBudgetDialog(); };

            var assignBtn = MakeQuotaGovButton(UiStr("quota.gov_assign", "指定池"), "QuotaAssignPoolButton");
            assignBtn.Click += delegate { OpenQuotaAssignPoolDialog(); };

            btnRow.Children.Add(mergeBtn);
            btnRow.Children.Add(splitBtn);
            btnRow.Children.Add(budgetBtn);
            btnRow.Children.Add(assignBtn);
            stack.Children.Add(btnRow);

            quotaGovernanceCard.Child = stack;
            overviewBody.Children.Add(quotaGovernanceCard);
        }

        private Button MakeQuotaGovButton(string label, string name)
        {
            var btn = new Button
            {
                Content = label,
                FontSize = 12,
                MinHeight = 30,
                Padding = new Thickness(12, 4, 12, 4),
                Margin = new Thickness(0, 0, 8, 6)
            };
            SetDynamicStyle(btn, "DsButtonBase");
            RegisterUnifiedName(name, btn);
            return btn;
        }

        private void OpenQuotaMergePoolsDialog()
        {
            if (quotaPoolsList == null || quotaPoolsList.Count < 2)
            {
                MessageBox.Show(window, UiStr("quota.gov_need_two_pools", "至少需要 2 个账户池才能执行合并。"), UiStr("quota.gov_merge", "合并池"), MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            var dlg = new Window { Owner = window, Title = UiStr("quota.gov_merge", "合并池"), Width = 440, Height = 260, WindowStartupLocation = WindowStartupLocation.CenterOwner };
            var root = new StackPanel { Margin = new Thickness(18, 10, 18, 18) };
            var targetCombo = new ComboBox();
            var sourceCombo = new ComboBox();
            foreach (var p in quotaPoolsList)
            {
                string pk = GroupChatJsonStr(p, "pool_key", "");
                string lbl = GroupChatJsonStr(p, "label", pk);
                targetCombo.Items.Add(new ComboBoxItem { Tag = pk, Content = lbl });
                sourceCombo.Items.Add(new ComboBoxItem { Tag = pk, Content = lbl });
            }
            targetCombo.SelectedIndex = 0;
            sourceCombo.SelectedIndex = 1;
            DesignSystem.FormField(root, UiStr("quota.gov_target_pool", "保留目标池："), targetCombo);
            DesignSystem.FormField(root, UiStr("quota.gov_source_pool", "并入来源池："), sourceCombo);
            var btns = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            var cancel = DesignSystem.ActionButton(UiStr("common.cancel", "取消")); cancel.IsCancel = true;
            var ok = DesignSystem.ActionButton(UiStr("common.confirm", "确认合并"), true);
            ok.Click += delegate
            {
                var tItem = targetCombo.SelectedItem as ComboBoxItem;
                var sItem = sourceCombo.SelectedItem as ComboBoxItem;
                string pk = tItem != null ? Convert.ToString(tItem.Tag) : "";
                string other = sItem != null ? Convert.ToString(sItem.Tag) : "";
                if (!string.IsNullOrEmpty(pk) && !string.IsNullOrEmpty(other) && pk != other)
                    InvokeQuotaAction("merge_pools", new Dictionary<string, object> { { "pool_key", pk }, { "other_pool_key", other } });
                dlg.Close();
            };
            btns.Children.Add(cancel); btns.Children.Add(ok);
            root.Children.Add(btns);
            dlg.Content = root;
            DialogTheme.Apply(dlg, window, dlg.Title);
            dlg.ShowDialog();
        }

        private void OpenQuotaSplitPoolDialog()
        {
            if (quotaPoolsList == null || quotaPoolsList.Count == 0) return;
            var dlg = new Window { Owner = window, Title = UiStr("quota.gov_split", "拆分池"), Width = 420, Height = 210, WindowStartupLocation = WindowStartupLocation.CenterOwner };
            var root = new StackPanel { Margin = new Thickness(18, 10, 18, 18) };
            var combo = new ComboBox();
            foreach (var p in quotaPoolsList)
            {
                string pk = GroupChatJsonStr(p, "pool_key", "");
                combo.Items.Add(new ComboBoxItem { Tag = pk, Content = GroupChatJsonStr(p, "label", pk) });
            }
            combo.SelectedIndex = 0;
            DesignSystem.FormField(root, UiStr("quota.gov_split_pick", "选择要恢复独立归池的账户池："), combo);
            var btns = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            var cancel = DesignSystem.ActionButton(UiStr("common.cancel", "取消")); cancel.IsCancel = true;
            var ok = DesignSystem.ActionButton(UiStr("common.confirm", "确认拆分"), true);
            ok.Click += delegate
            {
                var item = combo.SelectedItem as ComboBoxItem;
                string pk = item != null ? Convert.ToString(item.Tag) : "";
                if (!string.IsNullOrEmpty(pk))
                    InvokeQuotaAction("unmerge_pools", new Dictionary<string, object> { { "pool_key", pk } });
                dlg.Close();
            };
            btns.Children.Add(cancel); btns.Children.Add(ok);
            root.Children.Add(btns);
            dlg.Content = root;
            DialogTheme.Apply(dlg, window, dlg.Title);
            dlg.ShowDialog();
        }

        private void OpenQuotaBudgetDialog()
        {
            if (quotaPoolsList == null || quotaPoolsList.Count == 0) return;
            var dlg = new Window { Owner = window, Title = UiStr("quota.gov_budget", "预算设置"), Width = 440, Height = 260, WindowStartupLocation = WindowStartupLocation.CenterOwner };
            var root = new StackPanel { Margin = new Thickness(18, 10, 18, 18) };
            var combo = new ComboBox();
            foreach (var p in quotaPoolsList)
            {
                string pk = GroupChatJsonStr(p, "pool_key", "");
                combo.Items.Add(new ComboBoxItem { Tag = pk, Content = GroupChatJsonStr(p, "label", pk) });
            }
            combo.SelectedIndex = 0;
            var budgetBox = new TextBox { Text = "500000" };
            DesignSystem.FormField(root, UiStr("quota.gov_budget_pool", "目标账户池："), combo);
            DesignSystem.FormField(root, UiStr("quota.gov_budget_tokens", "5 小时 Token 估算预算（0 表示清除）："), budgetBox);
            var btns = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            var cancel = DesignSystem.ActionButton(UiStr("common.cancel", "取消")); cancel.IsCancel = true;
            var ok = DesignSystem.ActionButton(UiStr("common.save", "保存"), true);
            ok.Click += delegate
            {
                var item = combo.SelectedItem as ComboBoxItem;
                string pk = item != null ? Convert.ToString(item.Tag) : "";
                long tokens;
                if (!string.IsNullOrEmpty(pk) && long.TryParse((budgetBox.Text ?? "").Trim(), out tokens) && tokens >= 0)
                    InvokeQuotaAction("set_pool_budget", new Dictionary<string, object> { { "pool_key", pk }, { "tokens_budget", tokens } });
                dlg.Close();
            };
            btns.Children.Add(cancel); btns.Children.Add(ok);
            root.Children.Add(btns);
            dlg.Content = root;
            DialogTheme.Apply(dlg, window, dlg.Title);
            dlg.ShowDialog();
        }

        private void OpenQuotaAssignPoolDialog()
        {
            if (quotaInstancesList == null || quotaInstancesList.Count == 0) return;
            var dlg = new Window { Owner = window, Title = UiStr("quota.gov_assign", "指定池"), Width = 440, Height = 260, WindowStartupLocation = WindowStartupLocation.CenterOwner };
            var root = new StackPanel { Margin = new Thickness(18, 10, 18, 18) };
            var combo = new ComboBox();
            foreach (var inst in quotaInstancesList)
            {
                string mk = GroupChatJsonStr(inst, "member_key", "");
                string alias = GroupChatJsonStr(inst, "alias", mk);
                combo.Items.Add(new ComboBoxItem { Tag = mk, Content = alias + " (" + mk + ")" });
            }
            combo.SelectedIndex = 0;
            var noteBox = new TextBox { Text = "team-pool-1" };
            DesignSystem.FormField(root, UiStr("quota.gov_assign_member", "选择实例："), combo);
            DesignSystem.FormField(root, UiStr("quota.gov_assign_group", "手动池分组标识（留空恢复自动归池）："), noteBox);
            var btns = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            var cancel = DesignSystem.ActionButton(UiStr("common.cancel", "取消")); cancel.IsCancel = true;
            var ok = DesignSystem.ActionButton(UiStr("common.save", "保存"), true);
            ok.Click += delegate
            {
                var item = combo.SelectedItem as ComboBoxItem;
                string mk = item != null ? Convert.ToString(item.Tag) : "";
                if (!string.IsNullOrEmpty(mk))
                    InvokeQuotaAction("set_manual_pool", new Dictionary<string, object> { { "member_key", mk }, { "manual_pool_key", (noteBox.Text ?? "").Trim() } });
                dlg.Close();
            };
            btns.Children.Add(cancel); btns.Children.Add(ok);
            root.Children.Add(btns);
            dlg.Content = root;
            DialogTheme.Apply(dlg, window, dlg.Title);
            dlg.ShowDialog();
        }
    }
}
