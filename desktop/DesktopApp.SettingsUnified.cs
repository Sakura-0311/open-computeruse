using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private Grid unifiedSettingsOverviewGrid;
        private Dictionary<string, Button> settingsModeButtons = new Dictionary<string, Button>(StringComparer.Ordinal);
        private Dictionary<string, Border> settingsSkinCards = new Dictionary<string, Border>(StringComparer.Ordinal);
        private TextBlock settingsSkinNoticeText;
        private ComboBox settingsLangCombo;
        private bool settingsSyncingLang;
        private TextBlock settingsStopKeyText;
        private TextBlock settingsStopConflictText;
        private CheckBox settingsPluginFullToggle;
        private bool settingsSyncingPluginFull;
        private CheckBox settingsWebMcpToggle;
        private bool settingsSyncingWebMcp;
        private CheckBox settingsWebWakeToggle;
        private bool settingsSyncingWebWake;
        private TextBlock settingsWhitelistSummaryText;
        private TextBlock settingsAuditPreviewText;
        private TextBlock settingsVersionText;
        private Button settingsCheckUpdateBtn;
        private CheckBox settingsAutoUpdateToggle;
        private bool settingsSyncingAutoUpdate;
        private bool settingsAuditFetchBusy;

        private void BuildUnifiedSettingsOverview()
        {
            if (unifiedSettingsOverviewGrid != null) return;
            if (settingsModeButtons == null) settingsModeButtons = new Dictionary<string, Button>(StringComparer.Ordinal);
            if (settingsSkinCards == null) settingsSkinCards = new Dictionary<string, Border>(StringComparer.Ordinal);
            var settingsPages = Find<Grid>("SettingsPages");
            if (settingsPages == null) return;

            unifiedSettingsOverviewGrid = new Grid
            {
                Visibility = Visibility.Collapsed,
                Margin = new Thickness(0, 0, 0, 12)
            };
            unifiedSettingsOverviewGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            unifiedSettingsOverviewGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(16, GridUnitType.Pixel) });
            unifiedSettingsOverviewGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            unifiedSettingsOverviewGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            unifiedSettingsOverviewGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(16, GridUnitType.Pixel) });
            unifiedSettingsOverviewGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            RegisterUnifiedName("UnifiedSettingsOverviewGrid", unifiedSettingsOverviewGrid);

            var c1 = BuildSettingsAppearanceCard();
            Grid.SetRow(c1, 0); Grid.SetColumn(c1, 0);
            unifiedSettingsOverviewGrid.Children.Add(c1);

            var c2 = BuildSettingsLangAndHotkeyCard();
            Grid.SetRow(c2, 0); Grid.SetColumn(c2, 2);
            unifiedSettingsOverviewGrid.Children.Add(c2);

            var c3 = BuildSettingsPluginAndWhitelistCard();
            Grid.SetRow(c3, 2); Grid.SetColumn(c3, 0);
            unifiedSettingsOverviewGrid.Children.Add(c3);

            var c4 = BuildSettingsAuditAndUpdateCard();
            Grid.SetRow(c4, 2); Grid.SetColumn(c4, 2);
            unifiedSettingsOverviewGrid.Children.Add(c4);

            settingsPages.Children.Add(unifiedSettingsOverviewGrid);

            // Apply persisted auto-check preference to updateCheckTimer on startup.
            ApplyPersistedAutoUpdatePreference();
            RefreshUnifiedSettingsOverview();
        }

        private Border BuildSettingsAppearanceCard()
        {
            var card = NewDsCard(new Thickness(20, 18, 20, 18));
            var stack = new StackPanel();

            var title = new TextBlock { Text = UiStr("settings_ui.appearance_title", "外观与皮肤主题"), FontSize = 15, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 12) };
            title.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            stack.Children.Add(title);

            var modeLbl = new TextBlock { Text = UiStr("settings_ui.color_mode", "深浅色"), FontSize = 12, Margin = new Thickness(0, 0, 0, 6) };
            modeLbl.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            stack.Children.Add(modeLbl);

            var modeTrack = new Border { CornerRadius = new CornerRadius(10), Padding = new Thickness(3), Margin = new Thickness(0, 0, 0, 14) };
            modeTrack.SetResourceReference(Border.BackgroundProperty, "ModeTrack");
            var modeGrid = new Grid();
            modeGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            modeGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            modeGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            string[][] modes = new string[][] {
                new string[] { "light", UiStr("theme.light", "浅色") },
                new string[] { "dark", UiStr("theme.dark", "深色") },
                new string[] { "system", UiStr("theme.system", "跟随系统") }
            };
            for (int i = 0; i < modes.Length; i++)
            {
                string mKey = modes[i][0];
                var btn = new Button { Content = modes[i][1], FontSize = 12, MinHeight = 30, Padding = new Thickness(8, 3, 8, 3), Margin = new Thickness(i == 0 ? 0 : 3, 0, 0, 0) };
                string capMode = mKey;
                btn.Click += delegate
                {
                    if (DesktopTheme.SavePreference(capMode))
                    {
                        DesktopTheme.Select(capMode);
                        var ts = Find<ComboBox>("ThemeSelector");
                        if (ts != null) ts.SelectedValue = capMode;
                        RefreshUnifiedSettingsOverview();
                    }
                };
                settingsModeButtons[mKey] = btn;
                RegisterUnifiedName("SettingsModeBtn_" + mKey, btn);
                Grid.SetColumn(btn, i);
                modeGrid.Children.Add(btn);
            }
            modeTrack.Child = modeGrid;
            stack.Children.Add(modeTrack);

            var skinHeader = new DockPanel { Margin = new Thickness(0, 0, 0, 8) };
            var importBtn = new Button
            {
                Content = UiStr("settings_ui.import_skin", "导入皮肤"),
                FontSize = 11.5,
                MinHeight = 26,
                Padding = new Thickness(10, 2, 10, 2)
            };
            SetDynamicStyle(importBtn, "DsButtonBase");
            importBtn.Click += delegate
            {
                SkinImportResult res = SkinRegistry.TryImportSkinPackage("");
                if (settingsSkinNoticeText != null)
                {
                    settingsSkinNoticeText.Text = res.Supported
                        ? UiStr("settings_ui.import_skin_ok", "皮肤导入完成。")
                        : UiStr("settings_ui.import_skin_reserved", "自定义皮肤插件接口已预留，当前版本暂未开放文件导入。");
                    settingsSkinNoticeText.Visibility = Visibility.Visible;
                }
            };
            RegisterUnifiedName("SettingsImportSkinButton", importBtn);
            DockPanel.SetDock(importBtn, Dock.Right);
            skinHeader.Children.Add(importBtn);

            var skinLbl = new TextBlock { Text = UiStr("settings_ui.skin_theme", "皮肤主题"), FontSize = 12, VerticalAlignment = VerticalAlignment.Center };
            skinLbl.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            skinHeader.Children.Add(skinLbl);
            stack.Children.Add(skinHeader);

            var skinGrid = new System.Windows.Controls.Primitives.UniformGrid { Columns = 4 };
            var allSkins = SkinRegistry.GetAll();
            for (int i = 0; i < allSkins.Count; i++)
            {
                ISkinDefinition sk = allSkins[i];
                var skCard = BuildSkinSwatchCard(sk);
                settingsSkinCards[sk.Id] = skCard;
                RegisterUnifiedName("SettingsSkinCard_" + sk.Id, skCard);
                skinGrid.Children.Add(skCard);
            }
            stack.Children.Add(skinGrid);

            settingsSkinNoticeText = new TextBlock
            {
                Text = "",
                FontSize = 11.5,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 8, 0, 0),
                Visibility = Visibility.Collapsed
            };
            settingsSkinNoticeText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            stack.Children.Add(settingsSkinNoticeText);

            card.Child = stack;
            return card;
        }

        private Border BuildSkinSwatchCard(ISkinDefinition sk)
        {
            var outer = new Border
            {
                CornerRadius = new CornerRadius(10),
                BorderThickness = new Thickness(1.5),
                Padding = new Thickness(6, 6, 6, 6),
                Margin = new Thickness(0, 0, 6, 0),
                Cursor = System.Windows.Input.Cursors.Hand
            };
            outer.SetResourceReference(Border.BackgroundProperty, "CardBg");
            outer.SetResourceReference(Border.BorderBrushProperty, "Line");

            var sp = new StackPanel();
            var topBar = new Border
            {
                Height = 22,
                CornerRadius = new CornerRadius(5),
                Background = UiTokens.Raw(sk.PreviewPrimaryHex),
                Margin = new Thickness(0, 0, 0, 4)
            };
            var subRow = new Grid { Margin = new Thickness(0, 0, 0, 6) };
            subRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            subRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(4) });
            subRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            var sw1 = new Border { Height = 12, CornerRadius = new CornerRadius(3), Background = UiTokens.Raw(sk.PreviewSecondaryHex) };
            var sw2 = new Border { Height = 12, CornerRadius = new CornerRadius(3), Background = UiTokens.Raw(sk.PreviewSoftHex) };
            Grid.SetColumn(sw1, 0); Grid.SetColumn(sw2, 2);
            subRow.Children.Add(sw1); subRow.Children.Add(sw2);

            var nameTb = new TextBlock
            {
                Text = UiStr(sk.DisplayNameKey, sk.FallbackDisplayName),
                FontSize = 11.5,
                FontWeight = FontWeights.SemiBold,
                HorizontalAlignment = HorizontalAlignment.Center,
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            nameTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");

            sp.Children.Add(topBar);
            sp.Children.Add(subRow);
            sp.Children.Add(nameTb);
            outer.Child = sp;

            string capId = sk.Id;
            outer.MouseLeftButtonUp += delegate
            {
                DesktopTheme.SaveSkinPreference(capId);
                DesktopTheme.SelectSkin(capId);
                RefreshUnifiedSettingsOverview();
            };
            return outer;
        }

        private Border BuildSettingsLangAndHotkeyCard()
        {
            var card = NewDsCard(new Thickness(20, 18, 20, 18));
            var stack = new StackPanel();

            var title = new TextBlock { Text = UiStr("settings_ui.lang_hotkey_title", "语言与急停键"), FontSize = 15, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 12) };
            title.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            stack.Children.Add(title);

            var langLbl = new TextBlock { Text = UiStr("settings_ui.language_label", "界面语言"), FontSize = 12, Margin = new Thickness(0, 0, 0, 6) };
            langLbl.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            stack.Children.Add(langLbl);

            settingsLangCombo = new ComboBox { MinHeight = 32, Margin = new Thickness(0, 0, 0, 6) };
            settingsLangCombo.DisplayMemberPath = "NativeName";
            settingsLangCombo.SelectedValuePath = "Code";
            settingsLangCombo.SelectionChanged += delegate
            {
                if (settingsSyncingLang) return;
                var mainLang = Find<ComboBox>("LanguageSelector");
                if (mainLang != null && settingsLangCombo.SelectedValue != null)
                    mainLang.SelectedValue = settingsLangCombo.SelectedValue;
            };
            stack.Children.Add(settingsLangCombo);

            var langTags = new TextBlock
            {
                Text = "简中 · 繁中 · EN · 日本語 · 한국어 · DE · FR · IT · RU",
                FontSize = 11,
                Margin = new Thickness(0, 0, 0, 14)
            };
            langTags.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            stack.Children.Add(langTags);

            var hkLbl = new TextBlock { Text = UiStr("settings_ui.stop_hotkey_label", "急停键改键"), FontSize = 12, Margin = new Thickness(0, 0, 0, 6) };
            hkLbl.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            stack.Children.Add(hkLbl);

            var hkDock = new DockPanel { Margin = new Thickness(0, 0, 0, 10) };
            var hkBtns = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            var editHkBtn = new Button { Content = UiStr("settings_ui.change_key", "改键"), FontSize = 12, MinHeight = 30, Padding = new Thickness(12, 3, 12, 3), Margin = new Thickness(0, 0, 6, 0) };
            SetDynamicStyle(editHkBtn, "DsButtonBase");
            editHkBtn.Click += delegate
            {
                OpenStopHotkeyDialog();
                UpdateUnifiedBottomHintText();
                RefreshUnifiedSettingsOverview();
            };

            var resetHkBtn = new Button { Content = UiStr("settings_ui.reset_key", "重置"), FontSize = 12, MinHeight = 30, Padding = new Thickness(10, 3, 10, 3) };
            SetDynamicStyle(resetHkBtn, "DsGhostButton");
            resetHkBtn.Click += delegate
            {
                if (stopHotkeyResetBtn != null)
                    stopHotkeyResetBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                else
                {
                    string resetMsg;
                    if (ResetStopHotkeyCore(out resetMsg))
                        NotifyStopHotkeyConfigSaved("Esc");
                }
                UpdateUnifiedBottomHintText();
                RefreshUnifiedSettingsOverview();
            };
            hkBtns.Children.Add(editHkBtn);
            hkBtns.Children.Add(resetHkBtn);
            DockPanel.SetDock(hkBtns, Dock.Right);
            hkDock.Children.Add(hkBtns);

            var keyRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            settingsStopKeyText = new TextBlock { Text = "Esc", FontSize = 13, FontWeight = FontWeights.SemiBold, FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New") };
            settingsStopKeyText.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            var keyCap = new Border { CornerRadius = new CornerRadius(7), BorderThickness = new Thickness(1), Padding = new Thickness(10, 4, 10, 4), Margin = new Thickness(0, 0, 8, 0), Child = settingsStopKeyText };
            keyCap.SetResourceReference(Border.BackgroundProperty, "Inset");
            keyCap.SetResourceReference(Border.BorderBrushProperty, "LineStrong");
            var defLbl = new TextBlock { Text = UiStr("settings_ui.default_esc", "默认 Esc"), FontSize = 12, VerticalAlignment = VerticalAlignment.Center };
            defLbl.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            keyRow.Children.Add(keyCap);
            keyRow.Children.Add(defLbl);
            hkDock.Children.Add(keyRow);
            stack.Children.Add(hkDock);

            settingsStopConflictText = new TextBlock
            {
                Text = UiStr("settings_ui.conflict_hint_default", "所选快捷键若被系统占用将自动提示，当前无冲突"),
                FontSize = 11.5,
                TextWrapping = TextWrapping.Wrap
            };
            settingsStopConflictText.SetResourceReference(TextBlock.ForegroundProperty, "StatusWarnInk");
            var conflictBox = new Border { CornerRadius = new CornerRadius(8), BorderThickness = new Thickness(1), Padding = new Thickness(10, 7, 10, 7), Child = settingsStopConflictText };
            conflictBox.SetResourceReference(Border.BackgroundProperty, "StatusWarnBg");
            conflictBox.SetResourceReference(Border.BorderBrushProperty, "StatusWarnBorder");
            stack.Children.Add(conflictBox);

            card.Child = stack;
            return card;
        }

        private Border BuildSettingsPluginAndWhitelistCard()
        {
            var card = NewDsCard(new Thickness(20, 18, 20, 18));
            var stack = new StackPanel();

            var title = new TextBlock { Text = UiStr("settings_ui.plugin_whitelist_title", "插件与白名单"), FontSize = 15, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 14) };
            title.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            stack.Children.Add(title);

            // Plugin Full Mode toggle row
            var pDock = new DockPanel { Margin = new Thickness(0, 0, 0, 14) };
            settingsPluginFullToggle = new CheckBox { VerticalAlignment = VerticalAlignment.Center, Content = null };
            SetDynamicStyle(settingsPluginFullToggle, "DsToggleSwitch");
            settingsPluginFullToggle.Click += delegate
            {
                if (settingsSyncingPluginFull) return;
                HandleUnifiedPluginFullToggle(settingsPluginFullToggle.IsChecked == true);
            };
            DockPanel.SetDock(settingsPluginFullToggle, Dock.Right);
            pDock.Children.Add(settingsPluginFullToggle);

            var pLeft = new StackPanel();
            var pRow = new StackPanel { Orientation = Orientation.Horizontal };
            var pTitle = new TextBlock { Text = UiStr("settings_ui.plugin_full_mode", "插件完全模式"), FontSize = 13, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center };
            pTitle.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            TextBlock riskTb;
            var riskPill = NewPillBadge(UiStr("settings_ui.high_privilege", "高权限"), out riskTb);
            SetBadgeTone(riskPill, riskTb, "StatusDangerBg", "StatusDangerBorder", "StatusDangerInk");
            pRow.Children.Add(pTitle);
            pRow.Children.Add(riskPill);
            var pDesc = new TextBlock { Text = UiStr("settings_ui.plugin_full_desc", "完全访问模式下允许浏览器插件 · 需本地确认"), FontSize = 11.5, Margin = new Thickness(0, 3, 0, 0) };
            pDesc.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            pLeft.Children.Add(pRow);
            pLeft.Children.Add(pDesc);
            pDock.Children.Add(pLeft);
            stack.Children.Add(pDock);

            var sep = new Border { Height = 1, Margin = new Thickness(0, 0, 0, 14) };
            sep.SetResourceReference(Border.BackgroundProperty, "Line");
            stack.Children.Add(sep);

            // Whitelist manager row
            var wDock = new DockPanel();
            var manageWlBtn = new Button
            {
                Content = UiStr("settings_ui.manage_whitelist", "管理白名单 >"),
                FontSize = 12,
                MinHeight = 32,
                Padding = new Thickness(12, 4, 12, 4),
                VerticalAlignment = VerticalAlignment.Center
            };
            SetDynamicStyle(manageWlBtn, "DsButtonBase");
            manageWlBtn.Click += delegate { OpenUnifiedWhitelistManagerDialog(); };
            RegisterUnifiedName("SettingsManageWhitelistButton", manageWlBtn);
            DockPanel.SetDock(manageWlBtn, Dock.Right);
            wDock.Children.Add(manageWlBtn);

            var wLeft = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            var wTitle = new TextBlock { Text = UiStr("settings_ui.whitelist_title", "应用与站点白名单"), FontSize = 13, FontWeight = FontWeights.SemiBold };
            wTitle.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            settingsWhitelistSummaryText = new TextBlock { Text = UiFmt("settings_ui.whitelist_summary_fmt", "已信任 {0} 个应用与 {1} 个 HTTPS 域名", 0, 0), FontSize = 11.5, Margin = new Thickness(0, 3, 0, 0) };
            settingsWhitelistSummaryText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            wLeft.Children.Add(wTitle);
            wLeft.Children.Add(settingsWhitelistSummaryText);
            wDock.Children.Add(wLeft);
            stack.Children.Add(wDock);

            var webSep = new Border { Height = 1, Margin = new Thickness(0, 14, 0, 14) };
            webSep.SetResourceReference(Border.BackgroundProperty, "Line");
            stack.Children.Add(webSep);

            // Web AI MCP group chat experimental toggle (拍板 3.B)
            var wmDock = new DockPanel();
            settingsWebMcpToggle = new CheckBox { VerticalAlignment = VerticalAlignment.Center, Content = null };
            SetDynamicStyle(settingsWebMcpToggle, "DsToggleSwitch");
            settingsWebMcpToggle.Click += delegate
            {
                if (settingsSyncingWebMcp) return;
                HandleUnifiedWebMcpToggle(settingsWebMcpToggle.IsChecked == true);
            };
            RegisterUnifiedName("SettingsWebMcpToggle", settingsWebMcpToggle);
            DockPanel.SetDock(settingsWebMcpToggle, Dock.Right);
            wmDock.Children.Add(settingsWebMcpToggle);

            var wmLeft = new StackPanel();
            var wmTitle = new TextBlock { Text = UiStr("webmcp.settings.title", "网页 AI 接入群聊（实验）"), FontSize = 13, FontWeight = FontWeights.SemiBold };
            wmTitle.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            var wmSub = new TextBlock { Text = UiStr("webmcp.settings.toggle", "允许批准新的网页成员加入群聊"), FontSize = 11.5, Margin = new Thickness(0, 2, 0, 0) };
            wmSub.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            var wmDesc = new TextBlock
            {
                Text = UiStr("webmcp.settings.desc", "默认关闭。开启后，我可以把 Gemini 网页版、Claude 网页版和 Muse 批准为仅群聊成员。我只向它们开放 5 个群聊工具，不开放电脑操控、Sidekick 和本地文件分享。关闭此开关后，我不再批准新的网页成员接入，已经接入且未被撤销的网页成员可以继续使用，我可以在实例页逐个撤销它们。额度读不到时，我一律显示为未知。"),
                FontSize = 11,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 3, 12, 0)
            };
            wmDesc.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            wmLeft.Children.Add(wmTitle);
            wmLeft.Children.Add(wmSub);
            wmLeft.Children.Add(wmDesc);
            wmDock.Children.Add(wmLeft);
            stack.Children.Add(wmDock);

            var wakeSep = new Border { Height = 1, Margin = new Thickness(0, 14, 0, 14) };
            wakeSep.SetResourceReference(Border.BackgroundProperty, "Line");
            stack.Children.Add(wakeSep);

            // Web AI lightweight tab wake toggle (v4.6.3, default ON)
            var wkDock = new DockPanel();
            settingsWebWakeToggle = new CheckBox { VerticalAlignment = VerticalAlignment.Center, Content = null, IsChecked = true };
            SetDynamicStyle(settingsWebWakeToggle, "DsToggleSwitch");
            settingsWebWakeToggle.Click += delegate
            {
                if (settingsSyncingWebWake) return;
                HandleUnifiedWebWakeToggle(settingsWebWakeToggle.IsChecked == true);
            };
            RegisterUnifiedName("SettingsWebWakeToggle", settingsWebWakeToggle);
            DockPanel.SetDock(settingsWebWakeToggle, Dock.Right);
            wkDock.Children.Add(settingsWebWakeToggle);

            var wkLeft = new StackPanel();
            var wkTitle = new TextBlock { Text = UiStr("webmcp.wake.title", "网页成员轻量唤醒"), FontSize = 13, FontWeight = FontWeights.SemiBold };
            wkTitle.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            var wkSub = new TextBlock { Text = UiStr("webmcp.wake.toggle", "被拉入、被 @ 或收到定向消息时自动唤醒"), FontSize = 11.5, Margin = new Thickness(0, 2, 0, 0) };
            wkSub.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            var wkDesc = new TextBlock
            {
                Text = UiStr("webmcp.wake.desc", "默认开启。当 Gemini 或 Claude 网页版被拉入房间、被 @ 或收到定向消息时，我会在后台定位对应标签并在输入框空闲时发送「同步群聊」；找不到标签或你正在输入时我会静默跳过，消息留在离线队列不丢，不抢焦点。普通广播不会唤醒网页成员。"),
                FontSize = 11,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 3, 12, 0)
            };
            wkDesc.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            wkLeft.Children.Add(wkTitle);
            wkLeft.Children.Add(wkSub);
            wkLeft.Children.Add(wkDesc);
            wkDock.Children.Add(wkLeft);
            stack.Children.Add(wkDock);

            card.Child = stack;
            return card;
        }

        private Border BuildSettingsAuditAndUpdateCard()
        {
            var card = NewDsCard(new Thickness(20, 18, 20, 18));
            var stack = new StackPanel();

            var title = new TextBlock { Text = UiStr("settings_ui.audit_security_title", "审计日志与安全"), FontSize = 15, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 12) };
            title.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            stack.Children.Add(title);

            var auditHdr = new DockPanel { Margin = new Thickness(0, 0, 0, 8) };
            var viewLogsBtn = new Button
            {
                Content = UiStr("settings_ui.view_logs", "查看日志 >"),
                FontSize = 12,
                MinHeight = 30,
                Padding = new Thickness(12, 3, 12, 3),
                VerticalAlignment = VerticalAlignment.Center
            };
            SetDynamicStyle(viewLogsBtn, "DsButtonBase");
            viewLogsBtn.Click += delegate { OpenUnifiedLogCenterDialog(); };
            RegisterUnifiedName("SettingsViewLogsButton", viewLogsBtn);
            DockPanel.SetDock(viewLogsBtn, Dock.Right);
            auditHdr.Children.Add(viewLogsBtn);

            var aLeft = new StackPanel();
            var aTitle = new TextBlock { Text = UiStr("settings_ui.audit_log_label", "审计日志"), FontSize = 13, FontWeight = FontWeights.SemiBold };
            aTitle.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            var aSub = new TextBlock { Text = UiStr("settings_ui.audit_log_desc", "记录 MCP 操控、作用域授权与委派事件"), FontSize = 11.5, Margin = new Thickness(0, 2, 0, 0) };
            aSub.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            aLeft.Children.Add(aTitle);
            aLeft.Children.Add(aSub);
            auditHdr.Children.Add(aLeft);
            stack.Children.Add(auditHdr);

            settingsAuditPreviewText = new TextBlock
            {
                Text = UiStr("settings_ui.audit_empty", "暂无最近审计事件"),
                FontSize = 11.5,
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            settingsAuditPreviewText.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            var previewBox = new Border { CornerRadius = new CornerRadius(9), BorderThickness = new Thickness(1), Padding = new Thickness(10, 7, 10, 7), Margin = new Thickness(0, 0, 0, 12), Child = settingsAuditPreviewText };
            previewBox.SetResourceReference(Border.BackgroundProperty, "Inset");
            previewBox.SetResourceReference(Border.BorderBrushProperty, "Line");
            stack.Children.Add(previewBox);

            // Auto-check update toggle row
            var autoRow = new DockPanel { Margin = new Thickness(0, 0, 0, 10) };
            settingsAutoUpdateToggle = new CheckBox { VerticalAlignment = VerticalAlignment.Center, Content = null };
            SetDynamicStyle(settingsAutoUpdateToggle, "DsToggleSwitch");
            settingsAutoUpdateToggle.Click += delegate
            {
                if (settingsSyncingAutoUpdate) return;
                bool enabled = settingsAutoUpdateToggle.IsChecked == true;
                SaveAutoUpdatePreference(enabled);
                ApplyAutoUpdateTimerState(enabled);
            };
            RegisterUnifiedName("SettingsAutoUpdateToggle", settingsAutoUpdateToggle);
            DockPanel.SetDock(settingsAutoUpdateToggle, Dock.Right);
            autoRow.Children.Add(settingsAutoUpdateToggle);

            var autoLbl = new TextBlock { Text = UiStr("settings_ui.auto_check_update", "启动时与定时自动检查更新"), FontSize = 12, VerticalAlignment = VerticalAlignment.Center };
            autoLbl.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            autoRow.Children.Add(autoLbl);
            stack.Children.Add(autoRow);

            // Bottom row: Export logs + Version + Check Update button
            var bottomDock = new DockPanel();
            var rightVer = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            string ver = Assembly.GetExecutingAssembly().GetName().Version.ToString(3);
            settingsVersionText = new TextBlock
            {
                Text = UiStr("settings_ui.version_prefix", "版本 v") + ver,
                FontSize = 11.5,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 8, 0)
            };
            settingsVersionText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            settingsCheckUpdateBtn = new Button
            {
                Content = UiStr("settings_ui.check_update", "检查更新"),
                FontSize = 11.5,
                MinHeight = 28,
                Padding = new Thickness(10, 2, 10, 2)
            };
            SetDynamicStyle(settingsCheckUpdateBtn, "DsSoftButton");
            settingsCheckUpdateBtn.Click += delegate
            {
                if (updateButton != null)
                    updateButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            };
            RegisterUnifiedName("SettingsCheckUpdateButton", settingsCheckUpdateBtn);
            rightVer.Children.Add(settingsVersionText);
            rightVer.Children.Add(settingsCheckUpdateBtn);
            DockPanel.SetDock(rightVer, Dock.Right);
            bottomDock.Children.Add(rightVer);

            var exportBtn = new Button
            {
                Content = UiStr("settings_ui.export_logs", "导出日志"),
                FontSize = 12,
                MinHeight = 28,
                Padding = new Thickness(8, 2, 8, 2)
            };
            SetDynamicStyle(exportBtn, "DsGhostButton");
            exportBtn.Click += delegate { ExportUnifiedLogsToFile(); };
            bottomDock.Children.Add(exportBtn);
            stack.Children.Add(bottomDock);

            card.Child = stack;
            return card;
        }

        private void RefreshUnifiedSettingsOverview()
        {
            if (unifiedSettingsOverviewGrid == null) return;

            // Mode buttons
            foreach (var kv in settingsModeButtons)
                SetDynamicStyle(kv.Value, kv.Key == DesktopTheme.Preference ? "DsPrimaryButton" : "DsGhostButton");

            // Skin cards highlight
            foreach (var kv in settingsSkinCards)
            {
                bool active = string.Equals(kv.Key, DesktopTheme.SkinId, StringComparison.Ordinal);
                kv.Value.SetResourceReference(Border.BorderBrushProperty, active ? "Accent" : "Line");
                kv.Value.BorderThickness = active ? new Thickness(2.2) : new Thickness(1.2);
            }

            // Language combo sync
            var mainLang = Find<ComboBox>("LanguageSelector");
            if (settingsLangCombo != null && mainLang != null)
            {
                settingsSyncingLang = true;
                try
                {
                    if (settingsLangCombo.ItemsSource != mainLang.ItemsSource)
                        settingsLangCombo.ItemsSource = mainLang.ItemsSource;
                    settingsLangCombo.SelectedValue = mainLang.SelectedValue;
                }
                finally { settingsSyncingLang = false; }
            }

            // Stop hotkey
            if (settingsStopKeyText != null)
                settingsStopKeyText.Text = ReadSavedStopHotkeyLabel();

            // Plugin Full Mode toggle
            if (settingsPluginFullToggle != null)
            {
                if (runtime != null && tabSiteDraft != null && !updatingTabStatusUi && tabChecks == null && !tabBusy && !tabAutoReadRequested)
                {
                    tabAutoReadRequested = true;
                    try { LoadTabs("read"); } catch { }
                }
                settingsSyncingPluginFull = true;
                try
                {
                    settingsPluginFullToggle.IsChecked = TabFlag(tabChecks, "full_access_enabled");
                    settingsPluginFullToggle.IsEnabled = CanToggleUnifiedPluginFullAccess();
                    settingsPluginFullToggle.ToolTip = FullAccess
                        ? null
                        : UiStr("conn.plugin_full_need_full_mode", "请先切换至完全访问模式后再开启");
                }
                finally { settingsSyncingPluginFull = false; }
            }

            // Whitelist count summary
            if (settingsWhitelistSummaryText != null)
            {
                int apps = CountTrustedApplications();
                int domains = CountConfiguredTabDomains();
                settingsWhitelistSummaryText.Text = string.Format(
                    CultureInfo.InvariantCulture,
                    UiStr("settings_ui.whitelist_summary_fmt", "已信任 {0} 个应用与 {1} 个 HTTPS 域名"),
                    apps, domains);
            }

            // Auto-update toggle sync
            if (settingsAutoUpdateToggle != null)
            {
                settingsSyncingAutoUpdate = true;
                try { settingsAutoUpdateToggle.IsChecked = ReadAutoUpdatePreference(); }
                finally { settingsSyncingAutoUpdate = false; }
            }

            RefreshWebMcpSettingsAsync();
            RefreshAuditPreviewAsync();
        }

        private void RefreshWebMcpSettingsAsync()
        {
            Task.Run(delegate
            {
                int st;
                string err;
                var resp = WebMcpAdminRequest("GET", "settings", null, out st, out err);
                bool enabled = resp != null && JsonBool(resp, "web_mcp_members_enabled");
                bool wakeEnabled = true;
                if (resp != null && resp.ContainsKey("web_member_wake_enabled"))
                    wakeEnabled = JsonBool(resp, "web_member_wake_enabled");
                else
                    wakeEnabled = ReadLocalWebWakeSettingFallback();
                bool ok = resp != null && st == 200;
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    if (ok)
                    {
                        cachedWebMcpEnabled = enabled;
                        cachedWebWakeEnabled = wakeEnabled;
                    }
                    else
                    {
                        cachedWebWakeEnabled = wakeEnabled;
                    }
                    if (settingsWebMcpToggle != null)
                    {
                        settingsSyncingWebMcp = true;
                        try
                        {
                            settingsWebMcpToggle.IsChecked = cachedWebMcpEnabled;
                            settingsWebMcpToggle.IsEnabled = ok;
                        }
                        finally { settingsSyncingWebMcp = false; }
                    }
                    if (settingsWebWakeToggle != null)
                    {
                        settingsSyncingWebWake = true;
                        try
                        {
                            settingsWebWakeToggle.IsChecked = cachedWebWakeEnabled;
                            settingsWebWakeToggle.IsEnabled = true;
                        }
                        finally { settingsSyncingWebWake = false; }
                    }
                    RefreshConnectionWebMcpGuideUi();
                }));
            });
        }

        private static string LocalWebMcpSettingsFilePath()
        {
            return System.IO.Path.Combine(AppPaths.GetUserDataDir(), "web-mcp-settings.json");
        }

        private static bool ReadLocalWebWakeSettingFallback()
        {
            try
            {
                string path = LocalWebMcpSettingsFilePath();
                if (!File.Exists(path)) return true;
                var dict = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(path, Encoding.UTF8)) as Dictionary<string, object>;
                if (dict != null && dict.ContainsKey("web_member_wake_enabled") && dict["web_member_wake_enabled"] is bool)
                    return (bool)dict["web_member_wake_enabled"];
            }
            catch { }
            return true;
        }

        private static void SaveLocalWebWakeSettingFallback(bool enabled)
        {
            try
            {
                string path = LocalWebMcpSettingsFilePath();
                string dir = System.IO.Path.GetDirectoryName(path);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                var dict = new Dictionary<string, object>();
                if (File.Exists(path))
                {
                    var existing = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(path, Encoding.UTF8)) as Dictionary<string, object>;
                    if (existing != null) dict = existing;
                }
                dict["web_member_wake_enabled"] = enabled;
                if (!dict.ContainsKey("web_mcp_members_enabled")) dict["web_mcp_members_enabled"] = false;
                dict["updated_at"] = (DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds;
                string tmp = path + "." + System.Diagnostics.Process.GetCurrentProcess().Id + ".tmp";
                File.WriteAllText(tmp, new JavaScriptSerializer().Serialize(dict), new UTF8Encoding(false));
                if (File.Exists(path)) File.Delete(path);
                File.Move(tmp, path);
            }
            catch { }
        }

        private void HandleUnifiedWebWakeToggle(bool targetEnabled)
        {
            if (settingsWebWakeToggle != null) settingsWebWakeToggle.IsEnabled = false;
            Task.Run(delegate
            {
                int st;
                string err;
                var body = new Dictionary<string, object> { { "web_member_wake_enabled", targetEnabled } };
                var resp = WebMcpAdminRequest("POST", "settings", body, out st, out err);
                bool ok = resp != null && st == 200 && JsonBool(resp, "ok");
                bool finalVal = ok ? JsonBool(resp, "web_member_wake_enabled") : targetEnabled;
                if (!ok) SaveLocalWebWakeSettingFallback(targetEnabled);
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    cachedWebWakeEnabled = finalVal;
                    if (settingsWebWakeToggle != null)
                    {
                        settingsSyncingWebWake = true;
                        try
                        {
                            settingsWebWakeToggle.IsChecked = finalVal;
                            settingsWebWakeToggle.IsEnabled = true;
                        }
                        finally { settingsSyncingWebWake = false; }
                    }
                }));
            });
        }

        private void HandleUnifiedWebMcpToggle(bool targetEnabled)
        {
            if (settingsWebMcpToggle != null) settingsWebMcpToggle.IsEnabled = false;
            Task.Run(delegate
            {
                int st;
                string err;
                var body = new Dictionary<string, object> { { "web_mcp_members_enabled", targetEnabled } };
                var resp = WebMcpAdminRequest("POST", "settings", body, out st, out err);
                bool ok = resp != null && st == 200 && JsonBool(resp, "ok");
                bool finalVal = ok ? JsonBool(resp, "web_mcp_members_enabled") : cachedWebMcpEnabled;
                if (window == null) return;
                window.Dispatcher.BeginInvoke(new Action(delegate
                {
                    cachedWebMcpEnabled = finalVal;
                    if (settingsWebMcpToggle != null)
                    {
                        settingsSyncingWebMcp = true;
                        try
                        {
                            settingsWebMcpToggle.IsChecked = finalVal;
                            settingsWebMcpToggle.IsEnabled = true;
                        }
                        finally { settingsSyncingWebMcp = false; }
                    }
                    if (!ok && !string.IsNullOrEmpty(err))
                    {
                        MessageBox.Show(window, err, UiStr("webmcp.settings.title", "网页 AI 接入群聊（实验）"), MessageBoxButton.OK, MessageBoxImage.Warning);
                    }
                    RefreshConnectionWebMcpGuideUi();
                }));
            });
        }

        private int CountTrustedApplications()
        {
            try
            {
                string root = runtime != null ? runtime.Root : null;
                if (string.IsNullOrEmpty(root)) return 0;
                string path = System.IO.Path.Combine(root, ".state", "desktop-applications.json");
                if (!File.Exists(path)) return 0;
                var dict = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(path, Encoding.UTF8)) as Dictionary<string, object>;
                if (dict != null && dict.ContainsKey("apps"))
                {
                    var arr = dict["apps"] as object[];
                    if (arr != null) return arr.Length;
                }
            }
            catch { }
            return 0;
        }

        private static string AutoUpdatePreferencePath()
        {
            return System.IO.Path.Combine(AppPaths.GetUserDataDir(), "ui-update-autocheck.txt");
        }

        private static bool ReadAutoUpdatePreference()
        {
            try
            {
                string path = AutoUpdatePreferencePath();
                if (!File.Exists(path)) return true;
                string raw = File.ReadAllText(path, new UTF8Encoding(false)).Trim().ToLowerInvariant();
                return raw != "0" && raw != "false" && raw != "off";
            }
            catch { return true; }
        }

        private static bool SaveAutoUpdatePreference(bool enabled)
        {
            try
            {
                string target = AutoUpdatePreferencePath();
                Directory.CreateDirectory(System.IO.Path.GetDirectoryName(target));
                string tmp = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    File.WriteAllText(tmp, enabled ? "1" : "0", new UTF8Encoding(false));
                    if (File.Exists(target)) File.Replace(tmp, target, null);
                    else File.Move(tmp, target);
                }
                finally { if (File.Exists(tmp)) File.Delete(tmp); }
                return true;
            }
            catch { return false; }
        }

        private void ApplyPersistedAutoUpdatePreference()
        {
            ApplyAutoUpdateTimerState(ReadAutoUpdatePreference());
        }

        private void ApplyAutoUpdateTimerState(bool enabled)
        {
            if (updateCheckTimer == null) return;
            try
            {
                if (enabled)
                {
                    if (!updateCheckTimer.IsEnabled) updateCheckTimer.Start();
                }
                else
                {
                    if (updateCheckTimer.IsEnabled) updateCheckTimer.Stop();
                }
            }
            catch { }
        }

        private void RefreshAuditPreviewAsync()
        {
            if (closing || settingsAuditFetchBusy) return;
            settingsAuditFetchBusy = true;
            Task.Run(delegate
            {
                Dictionary<string, object> data = null;
                try { data = OAuthClientsAdminRequest("GET", "/_hub/admin/audit-log?limit=5", null); }
                catch { }
                try
                {
                    window.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                    {
                        settingsAuditFetchBusy = false;
                        if (closing || settingsAuditPreviewText == null) return;
                        if (data == null || !JsonBool(data, "ok")) return;
                        object arrObj;
                        var events = data.TryGetValue("events", out arrObj) ? arrObj as object[] : null;
                        if (events == null || events.Length == 0)
                        {
                            settingsAuditPreviewText.Text = UiStr("settings_ui.audit_empty", "暂无最近审计事件");
                            return;
                        }
                        var latest = events[0] as Dictionary<string, object>;
                        if (latest != null)
                        {
                            string tool = JsonString(latest, "tool") ?? "";
                            string res = JsonString(latest, "result") ?? "";
                            string detail = JsonString(latest, "detail") ?? "";
                            settingsAuditPreviewText.Text = "• " + tool + " · " + res + (string.IsNullOrEmpty(detail) ? "" : (" (" + detail + ")"));
                        }
                    }));
                }
                catch { settingsAuditFetchBusy = false; }
            });
        }

        private void OpenUnifiedWhitelistManagerDialog()
        {
            var dlg = new Window
            {
                Owner = window,
                Title = UiStr("settings_ui.whitelist_title", "应用与站点白名单"),
                Width = 480,
                Height = 250,
                WindowStartupLocation = WindowStartupLocation.CenterOwner
            };
            var root = new StackPanel { Margin = new Thickness(18, 10, 18, 18) };
            var info = new TextBlock
            {
                Text = string.Format(
                    CultureInfo.InvariantCulture,
                    UiStr("settings_ui.whitelist_summary_fmt", "已信任 {0} 个应用与 {1} 个 HTTPS 域名"),
                    CountTrustedApplications(),
                    CountConfiguredTabDomains()),
                FontSize = 13,
                Margin = new Thickness(0, 0, 0, 14)
            };
            info.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
            root.Children.Add(info);

            var appBtn = DesignSystem.ActionButton(UiStr("settings_ui.open_app_whitelist", "管理信任应用白名单"), true);
            appBtn.Click += delegate
            {
                if (runtime != null && runtime.Root != null)
                {
                    var style = window.TryFindResource("SecondaryButton") as Style;
                    new ApplicationSettingsWindow(window, runtime.Root, style).ShowDialog();
                    RefreshUnifiedSettingsOverview();
                }
                else
                {
                    MessageBox.Show(window, UiStr("scope.no_env", "尚未检测到本地项目目录。"), dlg.Title, MessageBoxButton.OK, MessageBoxImage.Information);
                }
            };
            var siteBtn = DesignSystem.ActionButton(UiStr("settings_ui.open_site_whitelist", "前往管理浏览器站点白名单"));
            siteBtn.Click += delegate
            {
                dlg.Close();
                NavigateUnifiedRoute("Plugin", "Tabs");
            };
            var row = new WrapPanel();
            row.Children.Add(appBtn);
            row.Children.Add(siteBtn);
            root.Children.Add(row);

            dlg.Content = root;
            DialogTheme.Apply(dlg, window, dlg.Title);
            dlg.ShowDialog();
        }

        private string ResolveUnifiedLogPath(string category)
        {
            string stateDir = AppPaths.GetUserDataDir();
            string projectRoot = (runtime != null && !string.IsNullOrEmpty(runtime.Root))
                ? runtime.Root
                : AppPaths.FindProjectRoot(AppDomain.CurrentDomain.BaseDirectory, null, null);

            if (category == "install")
            {
                if (!string.IsNullOrEmpty(projectRoot))
                {
                    string primary = System.IO.Path.Combine(projectRoot, ".state", "install.log");
                    if (File.Exists(primary)) return primary;
                    string fallback = System.IO.Path.Combine(stateDir, "install.log");
                    return File.Exists(fallback) ? fallback : primary;
                }
                return System.IO.Path.Combine(stateDir, "install.log");
            }
            if (category == "tunnel")
            {
                if (!string.IsNullOrEmpty(projectRoot))
                {
                    string primary = System.IO.Path.Combine(projectRoot, ".state", "ssh-v2", "tunnel.log");
                    if (File.Exists(primary)) return primary;
                    string alt1 = System.IO.Path.Combine(stateDir, "ssh-v2", "tunnel.log");
                    if (File.Exists(alt1)) return alt1;
                    string alt2 = System.IO.Path.Combine(stateDir, "tunnel.log");
                    return File.Exists(alt2) ? alt2 : primary;
                }
                string sAlt = System.IO.Path.Combine(stateDir, "ssh-v2", "tunnel.log");
                return File.Exists(sAlt) ? sAlt : System.IO.Path.Combine(stateDir, "tunnel.log");
            }
            if (category == "agent")
            {
                string primary = LocalAgentConnector.GetTestLogPath();
                if (File.Exists(primary)) return primary;
                string fallback = System.IO.Path.Combine(stateDir, "local-agent-test.log");
                return File.Exists(fallback) ? fallback : primary;
            }
            return null;
        }

        private string CollectUnifiedLogText(string category)
        {
            var sb = new StringBuilder();
            if (category == "audit")
            {
                try
                {
                    var data = OAuthClientsAdminRequest("GET", "/_hub/admin/audit-log?limit=50", null);
                    object arrObj;
                    var events = data != null && data.TryGetValue("events", out arrObj) ? arrObj as object[] : null;
                    if (events != null && events.Length > 0)
                    {
                        foreach (var o in events)
                        {
                            var ev = o as Dictionary<string, object>;
                            if (ev == null) continue;
                            sb.AppendLine(string.Format(CultureInfo.InvariantCulture, "[{0}] {1} ({2}) -> {3} {4}",
                                JsonString(ev, "ts") ?? "", JsonString(ev, "tool") ?? "", JsonString(ev, "risk") ?? "",
                                JsonString(ev, "result") ?? "", JsonString(ev, "detail") ?? ""));
                        }
                        return sb.ToString();
                    }
                }
                catch { }
                return UiStr("logs.audit_empty", "暂无审计日志记录（或本地服务未运行）。");
            }

            string candidate = ResolveUnifiedLogPath(category);

            if (!string.IsNullOrEmpty(candidate) && File.Exists(candidate))
            {
                try
                {
                    using (var fs = new FileStream(candidate, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                    using (var sr = new StreamReader(fs, Encoding.UTF8, true))
                    {
                        string raw = sr.ReadToEnd();
                        return raw.Length > 60000 ? raw.Substring(raw.Length - 60000) : raw;
                    }
                }
                catch { }
            }
            return UiStr("logs.file_empty", "当前类别暂无日志文件。");
        }

        private void OpenUnifiedLogCenterDialog()
        {
            var dlg = new Window
            {
                Owner = window,
                Title = UiStr("logs.center_title", "统一日志中心"),
                Width = 720,
                Height = 500,
                WindowStartupLocation = WindowStartupLocation.CenterOwner
            };
            var root = new DockPanel { Margin = new Thickness(18, 10, 18, 18) };

            string currentCat = "audit";
            var logBox = new TextBox
            {
                IsReadOnly = true,
                AcceptsReturn = true,
                TextWrapping = TextWrapping.Wrap,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New"),
                FontSize = 12
            };

            Action<string> loadCat = delegate(string cat)
            {
                currentCat = cat;
                logBox.Text = UiStr("common.loading", "正在加载…");
                Task.Run(delegate
                {
                    string txt = CollectUnifiedLogText(cat);
                    try
                    {
                        dlg.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                        {
                            logBox.Text = txt;
                        }));
                    }
                    catch { }
                });
            };

            var topBar = new DockPanel { Margin = new Thickness(0, 0, 0, 10) };
            var rightTools = new StackPanel { Orientation = Orientation.Horizontal };
            var refreshBtn = DesignSystem.ActionButton(UiStr("inst.refresh", "刷新"));
            refreshBtn.Click += delegate { loadCat(currentCat); };
            var exportBtn = DesignSystem.ActionButton(UiStr("settings_ui.export_logs", "导出日志"), true);
            exportBtn.Click += delegate { ExportUnifiedLogsToFile(); };
            rightTools.Children.Add(refreshBtn);
            rightTools.Children.Add(exportBtn);
            DockPanel.SetDock(rightTools, Dock.Right);
            topBar.Children.Add(rightTools);

            var tabs = new WrapPanel { VerticalAlignment = VerticalAlignment.Center };
            string[][] cats = new string[][] {
                new string[] { "audit", UiStr("logs.tab_audit", "审计日志") },
                new string[] { "install", UiStr("logs.tab_install", "安装日志") },
                new string[] { "tunnel", UiStr("logs.tab_tunnel", "隧道日志") },
                new string[] { "agent", UiStr("logs.tab_agent", "Agent 日志") }
            };
            for (int i = 0; i < cats.Length; i++)
            {
                string ck = cats[i][0];
                var b = new Button { Content = cats[i][1], FontSize = 12, MinHeight = 30, Padding = new Thickness(11, 3, 11, 3), Margin = new Thickness(0, 0, 6, 0) };
                SetDynamicStyle(b, "DsButtonBase");
                string capCk = ck;
                b.Click += delegate { loadCat(capCk); };
                tabs.Children.Add(b);
            }
            topBar.Children.Add(tabs);
            DockPanel.SetDock(topBar, Dock.Top);
            root.Children.Add(topBar);
            root.Children.Add(logBox);

            dlg.Content = root;
            DialogTheme.Apply(dlg, window, dlg.Title);
            loadCat("audit");
            dlg.ShowDialog();
        }

        private void ExportUnifiedLogsToFile()
        {
            var picker = new Microsoft.Win32.SaveFileDialog
            {
                Title = UiStr("settings_ui.export_logs", "导出日志"),
                Filter = "Log (*.txt)|*.txt",
                FileName = "ocu-logs-" + DateTime.Now.ToString("yyyyMMdd-HHmmss", CultureInfo.InvariantCulture) + ".txt"
            };
            if (picker.ShowDialog(window) != true) return;
            try
            {
                var sb = new StringBuilder();
                foreach (string cat in new string[] { "audit", "install", "tunnel", "agent" })
                {
                    sb.AppendLine("===== " + cat.ToUpperInvariant() + " =====");
                    sb.AppendLine(CollectUnifiedLogText(cat));
                    sb.AppendLine();
                }
                File.WriteAllText(picker.FileName, sb.ToString(), new UTF8Encoding(false));
            }
            catch { }
        }
    }
}
