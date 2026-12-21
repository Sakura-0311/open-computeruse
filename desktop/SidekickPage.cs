using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    internal sealed class SidekickPage : UserControl
    {
        private readonly StackPanel rootStack = new StackPanel { Margin = new Thickness(0, 0, 0, 16) };
        internal readonly StackPanel ExtraSectionsHost = new StackPanel();
        private bool loading;
        private bool capturingHotkey;
        private DispatcherTimer downloadPollTimer;
        private int activeDownloadPct;

        private SidekickSettings sidekickSettings;
        private PlannerSettings plannerSettings;
        private VoiceSettings voiceSettings;
        private SubtitleSettings subtitleSettings;

        // Section 1: Master switch
        private TextBlock masterTitle;
        private TextBlock masterHint;
        private CheckBox masterToggle;
        private TextBlock masterToggleLabel;
        private TextBlock suiteBarStatus;
        private TextBlock suiteSubtitleStatus;
        private TextBlock suiteVoiceStatus;
        private TextBlock suiteGuideStatus;
        private Button openBarBtn;
        private TextBlock feedbackBanner;

        // Section 2: Planner
        private TextBlock plannerTitle;
        private TextBlock plannerProviderLabel;
        private ComboBox plannerProvider;
        private TextBlock plannerEndpointLabel;
        private TextBox plannerEndpoint;
        private TextBlock plannerModelLabel;
        private TextBox plannerModel;
        private TextBlock plannerKeyLabel;
        private PasswordBox plannerKey;
        private CheckBox plannerPixels;
        private TextBlock plannerDisclosure;
        private Button plannerTestBtn;
        private Button plannerSaveBtn;
        private Button plannerClearBtn;
        private TextBlock plannerTestResult;

        // Section 3: Voice
        private TextBlock voiceTitle;
        private TextBlock voiceRouteLabel;
        private ComboBox voiceRoute;
        private StackPanel voiceLocalPanel;
        private TextBlock voiceLocalModelLabel;
        private ComboBox voiceLocalModel;
        private TextBlock voiceModelStatus;
        private ProgressBar voiceDownloadBar;
        private Button voiceDownloadBtn;
        private StackPanel voiceCloudPanel;
        private TextBlock voiceCloudUrlLabel;
        private TextBox voiceCloudEndpoint;
        private TextBlock voiceCloudModelLabel;
        private TextBox voiceCloudModel;
        private TextBlock voiceCloudKeyLabel;
        private PasswordBox voiceCloudKey;
        private Button voiceCloudSaveBtn;
        private CheckBox voiceHotkeyToggle;
        private TextBlock voiceHotkeyLabel;
        private ComboBox voiceHotkeyPreset;
        private Button voiceHotkeyCaptureBtn;
        private CheckBox voiceStopToggle;
        private TextBlock voiceLangLabel;
        private ComboBox voiceLangCombo;
        private TextBlock voiceDisclosure;
        private readonly string[] voiceLangCodes = new string[]
        {
            "follow_ui", "auto", "zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "es", "it-IT", "ru-RU"
        };

        // Section 4: Subtitle
        private TextBlock subtitleTitle;
        private CheckBox subtitleEnableToggle;
        private TextBlock subtitleFontLabel;
        private TextBlock subtitleFontVal;
        private Slider subtitleFontSlider;
        private TextBlock subtitleOpacityLabel;
        private TextBlock subtitleOpacityVal;
        private Slider subtitleOpacitySlider;
        private TextBlock subtitlePosLabel;
        private Button subtitlePosTopBtn;
        private Button subtitlePosBottomBtn;
        private CheckBox subtitlePinnedToggle;
        private TextBlock subtitleFadeLabel;
        private TextBlock subtitleFadeVal;
        private Slider subtitleFadeSlider;
        private CheckBox subtitleStreamToggle;
        private Button subtitlePreviewBtn;

        // Section 5: Guide
        private TextBlock guideTitle;
        private CheckBox guideEnableToggle;
        private TextBlock guideColorLabel;
        private readonly List<Button> guideColorSwatches = new List<Button>();
        private TextBlock guidePolicyLabel;
        private Button guidePolicyConfirmBtn;
        private Button guidePolicyAutoBtn;
        private TextBlock guidePolicyHint;

        // Section 6: Multi-step & safety
        private TextBlock safetyTitle;
        private TextBlock maxStepsLabel;
        private TextBlock maxStepsVal;
        private Slider maxStepsSlider;
        private CheckBox takeoverPauseToggle;
        private TextBlock confirmModeLabel;
        private Button confirmDialogBtn;
        private Button confirmSubtitleBtn;
        private TextBlock confirmModeHint;

        // Section 7: Records
        private TextBlock recordsTitle;
        private CheckBox replayEnableToggle;
        private TextBlock retentionLabel;
        private ComboBox retentionCombo;
        private readonly int[] retentionChoices = new int[] { 1, 3, 7, 14, 30, 60, 90 };
        private Button openLogsBtn;

        internal event Action<SidekickSettings, PlannerSettings, VoiceSettings, SubtitleSettings> SettingsChanged;
        internal event Action<string> SubtitlePreviewRequested;
        internal event Action OpenBarRequested;
        internal event Action<TaskTemplate> RunTemplateRequested;
        internal event Func<bool> IsBarOpenQuery;
        private TemplatesSectionView templatesView;
        private ReplaySectionView replayView;

        private static string T(string key) { return I18n.T("sidekick." + key); }
        private static Brush BrushOf(string hex) { return (Brush)new BrushConverter().ConvertFromString(hex); }

        internal SidekickPage(SidekickSettings initialSidekick)
        {
            sidekickSettings = (initialSidekick ?? new SidekickSettings()).Clone();
            try { plannerSettings = PlannerSettings.Read(); } catch { plannerSettings = new PlannerSettings(); }
            voiceSettings = VoiceSettings.Read();
            subtitleSettings = SubtitleSettings.Read();

            downloadPollTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(600) };
            downloadPollTimer.Tick += delegate { PollDownloadProgress(); };

            Content = rootStack;
            BuildUi();
            LoadAllToUi();
            ApplyLanguage();

            PreviewKeyDown += OnCapturePreviewKeyDown;
            Unloaded += delegate { downloadPollTimer.Stop(); };
        }

        private Border MakeCard(UIElement child)
        {
            return new Border
            {
                CornerRadius = new CornerRadius(16),
                Padding = new Thickness(20, 16, 20, 16),
                Margin = new Thickness(0, 0, 0, 12),
                BorderBrush = BrushOf("#D8DDD0"),
                BorderThickness = new Thickness(1),
                Background = BrushOf("#FCFCF7"),
                Child = child
            };
        }

        private TextBlock MakeTitle(string text)
        {
            return new TextBlock
            {
                Text = text,
                FontSize = 16,
                FontWeight = FontWeights.SemiBold,
                Foreground = BrushOf("#182A23"),
                TextWrapping = TextWrapping.Wrap
            };
        }

        private TextBlock MakeLabel(string text)
        {
            return new TextBlock
            {
                Text = text,
                FontSize = 12.5,
                Foreground = BrushOf("#44574E"),
                TextWrapping = TextWrapping.Wrap,
                VerticalAlignment = VerticalAlignment.Center
            };
        }

        private Button MakeButton(string text, bool primary)
        {
            var btn = new Button
            {
                Content = text,
                Cursor = Cursors.Hand,
                MinHeight = 34,
                Padding = new Thickness(14, 6, 14, 6),
                FontSize = 12.5,
                FontWeight = FontWeights.SemiBold,
                BorderThickness = new Thickness(1),
                Background = BrushOf(primary ? "#E0F2A3" : "#EAEFE2"),
                BorderBrush = BrushOf(primary ? "#C6DC7B" : "#D6DDD0"),
                Foreground = BrushOf("#182C22"),
                Margin = new Thickness(0, 0, 8, 0)
            };
            return btn;
        }

        private CheckBox MakeSwitch(string text)
        {
            var style = Application.Current != null && Application.Current.MainWindow != null
                ? Application.Current.MainWindow.TryFindResource("SwitchToggle") as Style
                : null;
            var cb = new CheckBox
            {
                Cursor = Cursors.Hand,
                Margin = new Thickness(0, 4, 0, 4),
                Content = new TextBlock
                {
                    Text = text,
                    FontSize = 13,
                    Foreground = BrushOf("#182A23"),
                    TextWrapping = TextWrapping.Wrap
                }
            };
            if (style != null) cb.Style = style;
            return cb;
        }

        private void SetSwitchText(CheckBox cb, string text)
        {
            var tb = cb.Content as TextBlock;
            if (tb != null) tb.Text = text;
            else cb.Content = text;
        }

        private Border MakeStatusPill(out TextBlock textBlock)
        {
            textBlock = new TextBlock
            {
                Text = "",
                FontSize = 12,
                FontWeight = FontWeights.SemiBold,
                Foreground = BrushOf("#44574E")
            };
            return new Border
            {
                CornerRadius = new CornerRadius(10),
                Padding = new Thickness(10, 5, 10, 5),
                Margin = new Thickness(0, 0, 8, 6),
                Background = BrushOf("#EFF2EA"),
                BorderBrush = BrushOf("#DCE1D5"),
                BorderThickness = new Thickness(1),
                Child = textBlock
            };
        }

        private void StyleSegment(Button btn, bool active)
        {
            btn.Background = BrushOf(active ? "#E0F2A3" : "#F2F4EB");
            btn.BorderBrush = BrushOf(active ? "#AFCB5D" : "#D8DDD0");
            btn.Foreground = BrushOf("#182A23");
        }

        private void BuildUi()
        {
            // 1. Master switch card
            var masterBody = new StackPanel();
            var masterTop = new DockPanel { LastChildFill = true };
            openBarBtn = MakeButton("", false);
            openBarBtn.Margin = new Thickness(8, 0, 0, 0);
            openBarBtn.Click += delegate { if (OpenBarRequested != null) OpenBarRequested(); };
            DockPanel.SetDock(openBarBtn, Dock.Right);
            masterTop.Children.Add(openBarBtn);
            var masterHead = new StackPanel();
            masterTitle = MakeTitle("");
            masterHint = MakeLabel("");
            masterHint.Margin = new Thickness(0, 3, 0, 0);
            masterHead.Children.Add(masterTitle);
            masterHead.Children.Add(masterHint);
            masterTop.Children.Add(masterHead);
            masterBody.Children.Add(masterTop);

            var toggleRow = new Border
            {
                CornerRadius = new CornerRadius(11),
                Background = BrushOf("#F2F4EB"),
                BorderBrush = BrushOf("#D8DDD0"),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(14, 10, 14, 10),
                Margin = new Thickness(0, 12, 0, 10)
            };
            masterToggle = MakeSwitch("");
            masterToggleLabel = masterToggle.Content as TextBlock;
            if (masterToggleLabel != null) masterToggleLabel.FontWeight = FontWeights.SemiBold;
            masterToggle.Click += delegate {
                if (loading) return;
                sidekickSettings.Enabled = masterToggle.IsChecked == true;
                SaveAndNotifySidekick();
                UpdateSuiteSummary();
            };
            toggleRow.Child = masterToggle;
            masterBody.Children.Add(toggleRow);

            var pills = new WrapPanel();
            pills.Children.Add(MakeStatusPill(out suiteBarStatus));
            pills.Children.Add(MakeStatusPill(out suiteSubtitleStatus));
            pills.Children.Add(MakeStatusPill(out suiteVoiceStatus));
            pills.Children.Add(MakeStatusPill(out suiteGuideStatus));
            masterBody.Children.Add(pills);

            feedbackBanner = MakeLabel("");
            feedbackBanner.Margin = new Thickness(0, 4, 0, 0);
            feedbackBanner.Visibility = Visibility.Collapsed;
            masterBody.Children.Add(feedbackBanner);
            rootStack.Children.Add(MakeCard(masterBody));

            // 2. Planner card
            var plannerBody = new StackPanel();
            plannerTitle = MakeTitle("");
            plannerBody.Children.Add(plannerTitle);
            plannerProviderLabel = MakeLabel("");
            plannerProviderLabel.Margin = new Thickness(0, 10, 0, 3);
            plannerProvider = new ComboBox { MinHeight = 32, Padding = new Thickness(8, 4, 8, 4) };
            plannerProvider.SelectionChanged += delegate {
                if (loading || plannerProvider.SelectedIndex < 0) return;
                plannerKey.Clear();
                bool local = plannerProvider.SelectedIndex == 5;
                plannerEndpoint.IsEnabled = plannerKey.IsEnabled = !local;
                plannerEndpoint.Text = new string[]
                {
                    "",
                    "https://api.openai.com/v1/chat/completions",
                    "https://api.deepseek.com/chat/completions",
                    "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions",
                    "",
                    ""
                }[plannerProvider.SelectedIndex];
                UpdatePlannerDisclosure();
            };
            plannerBody.Children.Add(plannerProviderLabel);
            plannerBody.Children.Add(plannerProvider);

            plannerEndpointLabel = MakeLabel("URL · /chat/completions");
            plannerEndpointLabel.Margin = new Thickness(0, 8, 0, 3);
            plannerEndpoint = new TextBox { MaxLength = 400, MinHeight = 32, Padding = new Thickness(8, 5, 8, 5) };
            plannerEndpoint.TextChanged += delegate { if (!loading) { plannerKey.Clear(); UpdatePlannerDisclosure(); } };
            plannerBody.Children.Add(plannerEndpointLabel);
            plannerBody.Children.Add(plannerEndpoint);

            var modelKeyGrid = new Grid { Margin = new Thickness(0, 8, 0, 0) };
            modelKeyGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            modelKeyGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(12) });
            modelKeyGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            var leftCol = new StackPanel();
            plannerModelLabel = MakeLabel("");
            plannerModelLabel.Margin = new Thickness(0, 0, 0, 3);
            plannerModel = new TextBox { MaxLength = 120, MinHeight = 32, Padding = new Thickness(8, 5, 8, 5) };
            plannerModel.TextChanged += delegate { if (!loading) UpdatePlannerDisclosure(); };
            leftCol.Children.Add(plannerModelLabel);
            leftCol.Children.Add(plannerModel);
            Grid.SetColumn(leftCol, 0);
            modelKeyGrid.Children.Add(leftCol);

            var rightCol = new StackPanel();
            plannerKeyLabel = MakeLabel("API Key (DPAPI)");
            plannerKeyLabel.Margin = new Thickness(0, 0, 0, 3);
            plannerKey = new PasswordBox { MaxLength = 1024, MinHeight = 32, Padding = new Thickness(8, 5, 8, 5) };
            rightCol.Children.Add(plannerKeyLabel);
            rightCol.Children.Add(plannerKey);
            Grid.SetColumn(rightCol, 2);
            modelKeyGrid.Children.Add(rightCol);
            plannerBody.Children.Add(modelKeyGrid);

            plannerPixels = MakeSwitch("");
            plannerPixels.Margin = new Thickness(0, 8, 0, 4);
            plannerPixels.Click += delegate { if (!loading) UpdatePlannerDisclosure(); };
            plannerBody.Children.Add(plannerPixels);

            plannerDisclosure = MakeLabel("");
            plannerDisclosure.FontSize = 12;
            plannerDisclosure.Foreground = BrushOf("#5F7067");
            plannerDisclosure.Margin = new Thickness(0, 2, 0, 8);
            plannerBody.Children.Add(plannerDisclosure);

            var plannerBtns = new WrapPanel();
            plannerSaveBtn = MakeButton("", true);
            plannerSaveBtn.Click += delegate { SavePlannerFromUi(); };
            plannerTestBtn = MakeButton("", false);
            plannerTestBtn.Click += delegate { TestPlannerConnection(); };
            plannerClearBtn = MakeButton("", false);
            plannerClearBtn.Click += delegate {
                try { PlannerSettings.Clear(); plannerSettings = new PlannerSettings(); LoadPlannerToUi(); ShowFeedback(T("planner_cleared"), false); NotifyAll(); }
                catch { ShowFeedback(T("save_failed"), true); }
            };
            plannerBtns.Children.Add(plannerSaveBtn);
            plannerBtns.Children.Add(plannerTestBtn);
            plannerBtns.Children.Add(plannerClearBtn);
            plannerBody.Children.Add(plannerBtns);

            plannerTestResult = MakeLabel("");
            plannerTestResult.Margin = new Thickness(0, 8, 0, 0);
            plannerTestResult.Visibility = Visibility.Collapsed;
            plannerBody.Children.Add(plannerTestResult);
            rootStack.Children.Add(MakeCard(plannerBody));

            // 3. Voice card
            var voiceBody = new StackPanel();
            voiceTitle = MakeTitle("");
            voiceBody.Children.Add(voiceTitle);
            voiceRouteLabel = MakeLabel("");
            voiceRouteLabel.Margin = new Thickness(0, 10, 0, 3);
            voiceRoute = new ComboBox { MinHeight = 32, Padding = new Thickness(8, 4, 8, 4) };
            voiceRoute.SelectionChanged += delegate {
                if (loading) return;
                UpdateVoiceRoutePanels();
                SaveVoiceFromUi(false);
            };
            voiceBody.Children.Add(voiceRouteLabel);
            voiceBody.Children.Add(voiceRoute);

            voiceLocalPanel = new StackPanel { Margin = new Thickness(0, 8, 0, 0) };
            voiceLocalModelLabel = MakeLabel("");
            voiceLocalModelLabel.Margin = new Thickness(0, 0, 0, 3);
            voiceLocalModel = new ComboBox { MinHeight = 32, Padding = new Thickness(8, 4, 8, 4), ItemsSource = new string[] { "tiny", "base", "small" } };
            voiceLocalModel.SelectionChanged += delegate {
                if (loading) return;
                SaveVoiceFromUi(false);
                RefreshVoiceLocalStatus();
            };
            voiceLocalPanel.Children.Add(voiceLocalModelLabel);
            voiceLocalPanel.Children.Add(voiceLocalModel);
            var dlRow = new DockPanel { Margin = new Thickness(0, 6, 0, 4) };
            voiceDownloadBtn = MakeButton("", false);
            voiceDownloadBtn.Margin = new Thickness(8, 0, 0, 0);
            voiceDownloadBtn.Click += delegate { StartVoiceDownload(); };
            DockPanel.SetDock(voiceDownloadBtn, Dock.Right);
            dlRow.Children.Add(voiceDownloadBtn);
            voiceModelStatus = MakeLabel("");
            dlRow.Children.Add(voiceModelStatus);
            voiceLocalPanel.Children.Add(dlRow);
            voiceDownloadBar = new ProgressBar { Minimum = 0, Maximum = 100, Height = 8, Value = 0, Visibility = Visibility.Collapsed, Margin = new Thickness(0, 2, 0, 4) };
            voiceLocalPanel.Children.Add(voiceDownloadBar);
            voiceBody.Children.Add(voiceLocalPanel);

            voiceCloudPanel = new StackPanel { Margin = new Thickness(0, 8, 0, 0) };
            voiceCloudUrlLabel = MakeLabel("STT URL · /audio/transcriptions");
            voiceCloudEndpoint = new TextBox { MaxLength = 400, MinHeight = 32, Padding = new Thickness(8, 5, 8, 5), Margin = new Thickness(0, 2, 0, 6) };
            voiceCloudEndpoint.TextChanged += delegate { if (!loading) { UpdateVoiceDisclosure(); SaveVoiceFromUi(false); } };
            voiceCloudModelLabel = MakeLabel("");
            voiceCloudModel = new TextBox { MaxLength = 120, MinHeight = 32, Padding = new Thickness(8, 5, 8, 5), Margin = new Thickness(0, 2, 0, 6) };
            voiceCloudModel.TextChanged += delegate { if (!loading) SaveVoiceFromUi(false); };
            voiceCloudKeyLabel = MakeLabel("STT API Key (DPAPI)");
            voiceCloudKey = new PasswordBox { MaxLength = 1024, MinHeight = 32, Padding = new Thickness(8, 5, 8, 5), Margin = new Thickness(0, 2, 0, 6) };
            var cloudSaveBtn = MakeButton("", false);
            cloudSaveBtn.Tag = "voice_save_cloud";
            cloudSaveBtn.Click += delegate { SaveVoiceFromUi(true); };
            voiceCloudSaveBtn = cloudSaveBtn;
            voiceCloudPanel.Children.Add(voiceCloudUrlLabel);
            voiceCloudPanel.Children.Add(voiceCloudEndpoint);
            voiceCloudPanel.Children.Add(voiceCloudModelLabel);
            voiceCloudPanel.Children.Add(voiceCloudModel);
            voiceCloudPanel.Children.Add(voiceCloudKeyLabel);
            voiceCloudPanel.Children.Add(voiceCloudKey);
            voiceCloudPanel.Children.Add(cloudSaveBtn);
            voiceBody.Children.Add(voiceCloudPanel);

            voiceHotkeyToggle = MakeSwitch("");
            voiceHotkeyToggle.Margin = new Thickness(0, 8, 0, 4);
            voiceHotkeyToggle.Click += delegate { if (!loading) SaveVoiceFromUi(false); };
            voiceBody.Children.Add(voiceHotkeyToggle);

            var hkRow = new WrapPanel { Margin = new Thickness(0, 2, 0, 6) };
            voiceHotkeyLabel = MakeLabel("");
            voiceHotkeyLabel.Margin = new Thickness(0, 0, 8, 0);
            voiceHotkeyPreset = new ComboBox { MinWidth = 170, MinHeight = 32, Padding = new Thickness(8, 4, 8, 4), Margin = new Thickness(0, 0, 8, 0) };
            voiceHotkeyPreset.ItemsSource = VoiceHotkeyHelper.Presets;
            voiceHotkeyPreset.SelectionChanged += delegate {
                if (loading || voiceHotkeyPreset.SelectedItem == null) return;
                uint m, v;
                string lbl;
                if (VoiceHotkeyHelper.TryParse(voiceHotkeyPreset.SelectedItem.ToString(), out m, out v, out lbl))
                {
                    voiceSettings.HotkeyModifiers = m;
                    voiceSettings.HotkeyVk = v;
                    voiceSettings.HotkeyLabel = lbl;
                    SaveVoiceFromUi(false);
                }
            };
            voiceHotkeyCaptureBtn = MakeButton("", false);
            voiceHotkeyCaptureBtn.Click += delegate {
                capturingHotkey = !capturingHotkey;
                voiceHotkeyCaptureBtn.Content = capturingHotkey ? T("voice_hotkey_listening") : T("voice_hotkey_capture");
                if (capturingHotkey) Focus();
            };
            hkRow.Children.Add(voiceHotkeyLabel);
            hkRow.Children.Add(voiceHotkeyPreset);
            hkRow.Children.Add(voiceHotkeyCaptureBtn);
            voiceBody.Children.Add(hkRow);

            voiceStopToggle = MakeSwitch("");
            voiceStopToggle.Click += delegate { if (!loading) SaveVoiceFromUi(false); };
            voiceBody.Children.Add(voiceStopToggle);

            voiceLangLabel = MakeLabel("");
            voiceLangLabel.Margin = new Thickness(0, 6, 0, 3);
            voiceLangCombo = new ComboBox { MinHeight = 32, Padding = new Thickness(8, 4, 8, 4) };
            voiceLangCombo.SelectionChanged += delegate { if (!loading) SaveVoiceFromUi(false); };
            voiceBody.Children.Add(voiceLangLabel);
            voiceBody.Children.Add(voiceLangCombo);

            voiceDisclosure = MakeLabel("");
            voiceDisclosure.FontSize = 12;
            voiceDisclosure.Foreground = BrushOf("#5F7067");
            voiceDisclosure.Margin = new Thickness(0, 6, 0, 0);
            voiceBody.Children.Add(voiceDisclosure);
            rootStack.Children.Add(MakeCard(voiceBody));

            // 4. Subtitle card
            var subBody = new StackPanel();
            subtitleTitle = MakeTitle("");
            subBody.Children.Add(subtitleTitle);
            subtitleEnableToggle = MakeSwitch("");
            subtitleEnableToggle.Margin = new Thickness(0, 8, 0, 4);
            subtitleEnableToggle.Click += delegate { if (!loading) SaveAndPreviewSubtitle(); };
            subBody.Children.Add(subtitleEnableToggle);

            var fontRow = new DockPanel { Margin = new Thickness(0, 4, 0, 0) };
            subtitleFontVal = MakeLabel("26px");
            DockPanel.SetDock(subtitleFontVal, Dock.Right);
            fontRow.Children.Add(subtitleFontVal);
            subtitleFontLabel = MakeLabel("");
            fontRow.Children.Add(subtitleFontLabel);
            subBody.Children.Add(fontRow);
            subtitleFontSlider = new Slider { Minimum = 18, Maximum = 36, TickFrequency = 2, IsSnapToTickEnabled = true, Margin = new Thickness(0, 2, 0, 6) };
            subtitleFontSlider.ValueChanged += delegate {
                subtitleFontVal.Text = ((int)Math.Round(subtitleFontSlider.Value)) + "px";
                if (!loading) SaveAndPreviewSubtitle();
            };
            subBody.Children.Add(subtitleFontSlider);

            var opRow = new DockPanel();
            subtitleOpacityVal = MakeLabel("86%");
            DockPanel.SetDock(subtitleOpacityVal, Dock.Right);
            opRow.Children.Add(subtitleOpacityVal);
            subtitleOpacityLabel = MakeLabel("");
            opRow.Children.Add(subtitleOpacityLabel);
            subBody.Children.Add(opRow);
            subtitleOpacitySlider = new Slider { Minimum = 0.45, Maximum = 0.98, TickFrequency = 0.05, Margin = new Thickness(0, 2, 0, 6) };
            subtitleOpacitySlider.ValueChanged += delegate {
                subtitleOpacityVal.Text = ((int)Math.Round(subtitleOpacitySlider.Value * 100.0)) + "%";
                if (!loading) SaveAndPreviewSubtitle();
            };
            subBody.Children.Add(subtitleOpacitySlider);

            var posRow = new WrapPanel { Margin = new Thickness(0, 2, 0, 6) };
            subtitlePosLabel = MakeLabel("");
            subtitlePosLabel.Margin = new Thickness(0, 0, 10, 0);
            subtitlePosTopBtn = MakeButton("", false);
            subtitlePosBottomBtn = MakeButton("", false);
            subtitlePosTopBtn.Click += delegate {
                subtitleSettings.Position = "top";
                UpdateSubtitlePosButtons();
                SaveAndPreviewSubtitle();
            };
            subtitlePosBottomBtn.Click += delegate {
                subtitleSettings.Position = "bottom";
                UpdateSubtitlePosButtons();
                SaveAndPreviewSubtitle();
            };
            posRow.Children.Add(subtitlePosLabel);
            posRow.Children.Add(subtitlePosTopBtn);
            posRow.Children.Add(subtitlePosBottomBtn);
            subBody.Children.Add(posRow);

            subtitlePinnedToggle = MakeSwitch("");
            subtitlePinnedToggle.Click += delegate { if (!loading) SaveAndPreviewSubtitle(); };
            subBody.Children.Add(subtitlePinnedToggle);

            var fadeRow = new DockPanel { Margin = new Thickness(0, 4, 0, 0) };
            subtitleFadeVal = MakeLabel("4.5s");
            DockPanel.SetDock(subtitleFadeVal, Dock.Right);
            fadeRow.Children.Add(subtitleFadeVal);
            subtitleFadeLabel = MakeLabel("");
            fadeRow.Children.Add(subtitleFadeLabel);
            subBody.Children.Add(fadeRow);
            subtitleFadeSlider = new Slider { Minimum = 1.5, Maximum = 30.0, TickFrequency = 0.5, IsSnapToTickEnabled = true, Margin = new Thickness(0, 2, 0, 6) };
            subtitleFadeSlider.ValueChanged += delegate {
                subtitleFadeVal.Text = subtitleFadeSlider.Value.ToString("0.0") + "s";
                if (!loading) SaveAndPreviewSubtitle();
            };
            subBody.Children.Add(subtitleFadeSlider);

            subtitleStreamToggle = MakeSwitch("");
            subtitleStreamToggle.Click += delegate { if (!loading) SaveAndPreviewSubtitle(); };
            subBody.Children.Add(subtitleStreamToggle);

            subtitlePreviewBtn = MakeButton("", false);
            subtitlePreviewBtn.HorizontalAlignment = HorizontalAlignment.Left;
            subtitlePreviewBtn.Margin = new Thickness(0, 6, 0, 0);
            subtitlePreviewBtn.Click += delegate { TriggerSubtitlePreview(); };
            subBody.Children.Add(subtitlePreviewBtn);
            rootStack.Children.Add(MakeCard(subBody));

            // 5. Guide card
            var guideBody = new StackPanel();
            guideTitle = MakeTitle("");
            guideBody.Children.Add(guideTitle);
            guideEnableToggle = MakeSwitch("");
            guideEnableToggle.Margin = new Thickness(0, 8, 0, 6);
            guideEnableToggle.Click += delegate { if (!loading) { sidekickSettings.GuideEnabled = guideEnableToggle.IsChecked == true; SaveAndNotifySidekick(); UpdateSuiteSummary(); } };
            guideBody.Children.Add(guideEnableToggle);

            var colorRow = new WrapPanel { Margin = new Thickness(0, 2, 0, 8) };
            guideColorLabel = MakeLabel("");
            guideColorLabel.Margin = new Thickness(0, 0, 10, 0);
            colorRow.Children.Add(guideColorLabel);
            for (int i = 0; i < SidekickSettings.GuideColorPresets.Length; i++)
            {
                string hex = SidekickSettings.GuideColorPresets[i];
                var swBtn = new Button
                {
                    Width = 28,
                    Height = 28,
                    Margin = new Thickness(0, 0, 8, 0),
                    Cursor = Cursors.Hand,
                    Tag = hex,
                    Background = BrushOf(hex),
                    BorderThickness = new Thickness(2),
                    BorderBrush = BrushOf("#D8DDD0"),
                    ToolTip = hex
                };
                swBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    string picked = Convert.ToString(((Button)s).Tag);
                    sidekickSettings.GuideColor = picked;
                    UpdateGuideColorSwatches();
                    SaveAndNotifySidekick();
                };
                guideColorSwatches.Add(swBtn);
                colorRow.Children.Add(swBtn);
            }
            guideBody.Children.Add(colorRow);

            guidePolicyLabel = MakeLabel("");
            guidePolicyLabel.Margin = new Thickness(0, 0, 0, 4);
            guideBody.Children.Add(guidePolicyLabel);
            var gpRow = new WrapPanel();
            guidePolicyConfirmBtn = MakeButton("", false);
            guidePolicyAutoBtn = MakeButton("", false);
            guidePolicyConfirmBtn.Click += delegate {
                sidekickSettings.GuideAutoExecuteLowRisk = false;
                UpdateGuidePolicyButtons();
                SaveAndNotifySidekick();
            };
            guidePolicyAutoBtn.Click += delegate {
                sidekickSettings.GuideAutoExecuteLowRisk = true;
                UpdateGuidePolicyButtons();
                SaveAndNotifySidekick();
            };
            gpRow.Children.Add(guidePolicyConfirmBtn);
            gpRow.Children.Add(guidePolicyAutoBtn);
            guideBody.Children.Add(gpRow);
            guidePolicyHint = MakeLabel("");
            guidePolicyHint.FontSize = 12;
            guidePolicyHint.Foreground = BrushOf("#5F7067");
            guidePolicyHint.Margin = new Thickness(0, 4, 0, 0);
            guideBody.Children.Add(guidePolicyHint);
            rootStack.Children.Add(MakeCard(guideBody));

            // 6. Multi-step & safety card
            var safetyBody = new StackPanel();
            safetyTitle = MakeTitle("");
            safetyBody.Children.Add(safetyTitle);
            var stepRow = new DockPanel { Margin = new Thickness(0, 10, 0, 0) };
            maxStepsVal = MakeLabel("12");
            DockPanel.SetDock(maxStepsVal, Dock.Right);
            stepRow.Children.Add(maxStepsVal);
            maxStepsLabel = MakeLabel("");
            stepRow.Children.Add(maxStepsLabel);
            safetyBody.Children.Add(stepRow);
            maxStepsSlider = new Slider { Minimum = 1, Maximum = 30, TickFrequency = 1, IsSnapToTickEnabled = true, Margin = new Thickness(0, 2, 0, 8) };
            maxStepsSlider.ValueChanged += delegate {
                int v = (int)Math.Round(maxStepsSlider.Value);
                maxStepsVal.Text = v.ToString();
                if (!loading) { sidekickSettings.MaxSteps = v; SaveAndNotifySidekick(); }
            };
            safetyBody.Children.Add(maxStepsSlider);

            takeoverPauseToggle = MakeSwitch("");
            takeoverPauseToggle.Click += delegate { if (!loading) { sidekickSettings.HumanTakeoverPause = takeoverPauseToggle.IsChecked == true; SaveAndNotifySidekick(); } };
            safetyBody.Children.Add(takeoverPauseToggle);

            confirmModeLabel = MakeLabel("");
            confirmModeLabel.Margin = new Thickness(0, 8, 0, 4);
            safetyBody.Children.Add(confirmModeLabel);
            var cmRow = new WrapPanel();
            confirmDialogBtn = MakeButton("", false);
            confirmSubtitleBtn = MakeButton("", false);
            confirmDialogBtn.Click += delegate {
                sidekickSettings.HighRiskConfirmMode = "dialog";
                UpdateConfirmModeButtons();
                SaveAndNotifySidekick();
            };
            confirmSubtitleBtn.Click += delegate {
                sidekickSettings.HighRiskConfirmMode = "subtitle_bar";
                UpdateConfirmModeButtons();
                SaveAndNotifySidekick();
            };
            cmRow.Children.Add(confirmDialogBtn);
            cmRow.Children.Add(confirmSubtitleBtn);
            safetyBody.Children.Add(cmRow);
            confirmModeHint = MakeLabel("");
            confirmModeHint.FontSize = 12;
            confirmModeHint.Foreground = BrushOf("#5F7067");
            confirmModeHint.Margin = new Thickness(0, 4, 0, 0);
            safetyBody.Children.Add(confirmModeHint);
            rootStack.Children.Add(MakeCard(safetyBody));

            // 7. Records card
            var recBody = new StackPanel();
            recordsTitle = MakeTitle("");
            recBody.Children.Add(recordsTitle);
            replayEnableToggle = MakeSwitch("");
            replayEnableToggle.Margin = new Thickness(0, 8, 0, 6);
            replayEnableToggle.Click += delegate { if (!loading) { sidekickSettings.ReplayEnabled = replayEnableToggle.IsChecked == true; SaveAndNotifySidekick(); } };
            recBody.Children.Add(replayEnableToggle);

            var retRow = new WrapPanel { Margin = new Thickness(0, 2, 0, 8) };
            retentionLabel = MakeLabel("");
            retentionLabel.Margin = new Thickness(0, 0, 10, 0);
            retentionCombo = new ComboBox { MinWidth = 100, MinHeight = 32, Padding = new Thickness(8, 4, 8, 4) };
            retentionCombo.SelectionChanged += delegate {
                if (loading || retentionCombo.SelectedIndex < 0) return;
                sidekickSettings.LogRetentionDays = retentionChoices[retentionCombo.SelectedIndex];
                SaveAndNotifySidekick();
                try { SidekickReplayStore.PruneExpired(sidekickSettings.LogRetentionDays); } catch { }
                if (replayView != null) replayView.RefreshTasks();
            };
            retRow.Children.Add(retentionLabel);
            retRow.Children.Add(retentionCombo);
            openLogsBtn = MakeButton("", false);
            openLogsBtn.Margin = new Thickness(12, 0, 0, 0);
            openLogsBtn.Click += delegate { OpenLogDirectory(); };
            retRow.Children.Add(openLogsBtn);
            recBody.Children.Add(retRow);
            rootStack.Children.Add(MakeCard(recBody));

            templatesView = new TemplatesSectionView();
            templatesView.RunTemplateRequested += delegate(TaskTemplate tpl) {
                if (RunTemplateRequested != null) RunTemplateRequested(tpl);
            };
            ExtraSectionsHost.Children.Add(templatesView);
            replayView = new ReplaySectionView();
            ExtraSectionsHost.Children.Add(replayView);
            rootStack.Children.Add(ExtraSectionsHost);
        }

        private void OnCapturePreviewKeyDown(object sender, KeyEventArgs e)
        {
            if (!capturingHotkey) return;
            Key key = e.Key == Key.System ? e.SystemKey : e.Key;
            if (key == Key.LeftCtrl || key == Key.RightCtrl || key == Key.LeftShift || key == Key.RightShift
                || key == Key.LeftAlt || key == Key.RightAlt || key == Key.LWin || key == Key.RWin)
                return;
            e.Handled = true;
            capturingHotkey = false;
            voiceHotkeyCaptureBtn.Content = T("voice_hotkey_capture");
            uint mods = 0;
            if ((Keyboard.Modifiers & ModifierKeys.Control) != 0) mods |= VoiceHotkeyHelper.MOD_CONTROL;
            if ((Keyboard.Modifiers & ModifierKeys.Alt) != 0) mods |= VoiceHotkeyHelper.MOD_ALT;
            if ((Keyboard.Modifiers & ModifierKeys.Shift) != 0) mods |= VoiceHotkeyHelper.MOD_SHIFT;
            uint vk = (uint)KeyInterop.VirtualKeyFromKey(key);
            if (mods == 0 && !VoiceHotkeyHelper.IsFunctionKey(vk))
            {
                ShowFeedback(T("voice_hotkey_invalid"), true);
                return;
            }
            string lbl = VoiceHotkeyHelper.Format(mods, vk);
            voiceSettings.HotkeyModifiers = mods;
            voiceSettings.HotkeyVk = vk;
            voiceSettings.HotkeyLabel = lbl;
            voiceHotkeyPreset.SelectedItem = lbl;
            SaveVoiceFromUi(false);
            ShowFeedback(I18n.F("sidekick.voice_hotkey_set", lbl), false);
        }

        private void LoadAllToUi()
        {
            loading = true;
            try
            {
                masterToggle.IsChecked = sidekickSettings.Enabled;
                LoadPlannerToUi();
                voiceRoute.SelectedIndex = voiceSettings.Configured ? voiceSettings.Route : 0;
                voiceLocalModel.SelectedItem = string.IsNullOrEmpty(voiceSettings.LocalModel) ? "tiny" : voiceSettings.LocalModel;
                voiceCloudEndpoint.Text = voiceSettings.CloudEndpoint ?? "https://api.openai.com/v1/audio/transcriptions";
                voiceCloudModel.Text = voiceSettings.CloudModel ?? "whisper-1";
                voiceCloudKey.Clear();
                voiceHotkeyToggle.IsChecked = voiceSettings.HotkeyEnabled;
                string hkLabel = string.IsNullOrEmpty(voiceSettings.HotkeyLabel) ? "Ctrl+Shift+Space" : voiceSettings.HotkeyLabel;
                voiceHotkeyPreset.SelectedItem = hkLabel;
                voiceStopToggle.IsChecked = voiceSettings.VoiceStopEnabled;
                int langIdx = Array.IndexOf(voiceLangCodes, voiceSettings.LanguageMode ?? "follow_ui");
                voiceLangCombo.SelectedIndex = langIdx >= 0 ? langIdx : 0;

                subtitleEnableToggle.IsChecked = subtitleSettings.Enabled;
                subtitleFontSlider.Value = subtitleSettings.FontSize;
                subtitleOpacitySlider.Value = subtitleSettings.Opacity;
                subtitlePinnedToggle.IsChecked = subtitleSettings.Pinned;
                subtitleFadeSlider.Value = subtitleSettings.AutoFadeSeconds;
                subtitleStreamToggle.IsChecked = subtitleSettings.StreamingEnabled;
                UpdateSubtitlePosButtons();

                guideEnableToggle.IsChecked = sidekickSettings.GuideEnabled;
                UpdateGuideColorSwatches();
                UpdateGuidePolicyButtons();

                maxStepsSlider.Value = sidekickSettings.MaxSteps;
                maxStepsVal.Text = sidekickSettings.MaxSteps.ToString();
                takeoverPauseToggle.IsChecked = sidekickSettings.HumanTakeoverPause;
                UpdateConfirmModeButtons();

                replayEnableToggle.IsChecked = sidekickSettings.ReplayEnabled;
                int retIdx = Array.IndexOf(retentionChoices, sidekickSettings.LogRetentionDays);
                retentionCombo.SelectedIndex = retIdx >= 0 ? retIdx : 3;
            }
            finally
            {
                loading = false;
            }
            UpdateVoiceRoutePanels();
            UpdatePlannerDisclosure();
            UpdateSuiteSummary();
        }

        private void LoadPlannerToUi()
        {
            plannerProvider.SelectedIndex = plannerSettings.Provider;
            plannerEndpoint.Text = plannerSettings.Endpoint ?? "";
            plannerModel.Text = plannerSettings.Model ?? "";
            plannerKey.Clear();
            plannerPixels.IsChecked = plannerSettings.Pixels;
            bool local = plannerSettings.Provider == 5;
            plannerEndpoint.IsEnabled = plannerKey.IsEnabled = !local;
        }

        internal void ApplyLanguage()
        {
            bool prev = loading;
            loading = true;
            try
            {
                masterTitle.Text = T("master_title");
                masterHint.Text = T("master_hint");
                SetSwitchText(masterToggle, T("master_switch"));
                openBarBtn.Content = T("open_bar");

                plannerTitle.Text = T("planner_title");
                plannerProviderLabel.Text = I18n.T("bar.provider");
                int pIdx = plannerProvider.SelectedIndex;
                plannerProvider.ItemsSource = new string[] { "—", "OpenAI", "DeepSeek", "Alibaba Cloud · 百炼", "OpenAI compatible", I18n.T("bar.agent") };
                plannerProvider.SelectedIndex = pIdx >= 0 ? pIdx : plannerSettings.Provider;
                plannerModelLabel.Text = I18n.T(plannerProvider.SelectedIndex == 5 ? "bar.code" : "bar.model");
                SetSwitchText(plannerPixels, I18n.T("bar.pixels"));
                plannerSaveBtn.Content = I18n.T("bar.save");
                plannerTestBtn.Content = T("planner_test");
                plannerClearBtn.Content = I18n.T("bar.remove");

                voiceTitle.Text = T("voice_title");
                voiceRouteLabel.Text = T("voice_route_label");
                int vrIdx = voiceRoute.SelectedIndex;
                voiceRoute.ItemsSource = new string[]
                {
                    I18n.T("bar.voice_route_none"),
                    I18n.T("bar.voice_route_local"),
                    I18n.T("bar.voice_route_cloud")
                };
                voiceRoute.SelectedIndex = vrIdx >= 0 ? vrIdx : (voiceSettings.Configured ? voiceSettings.Route : 0);
                voiceLocalModelLabel.Text = I18n.T("bar.voice_local_model");
                voiceDownloadBtn.Content = I18n.T("bar.voice_download");
                voiceCloudModelLabel.Text = I18n.T("bar.model");
                if (voiceCloudSaveBtn != null) voiceCloudSaveBtn.Content = T("voice_save_cloud");
                SetSwitchText(voiceHotkeyToggle, T("voice_hotkey_enable"));
                voiceHotkeyLabel.Text = T("voice_hotkey_label");
                voiceHotkeyCaptureBtn.Content = capturingHotkey ? T("voice_hotkey_listening") : T("voice_hotkey_capture");
                SetSwitchText(voiceStopToggle, T("voice_stop_enable"));
                voiceLangLabel.Text = T("voice_lang_label");
                int lIdx = voiceLangCombo.SelectedIndex;
                voiceLangCombo.ItemsSource = new string[]
                {
                    T("voice_lang_follow_ui"), T("voice_lang_auto"),
                    "简体中文 (zh-CN)", "繁體中文 (zh-TW)", "English (en-US)",
                    "日本語 (ja-JP)", "한국어 (ko-KR)", "Français (fr-FR)",
                    "Deutsch (de-DE)", "Español (es)", "Italiano (it-IT)", "Русский (ru-RU)"
                };
                voiceLangCombo.SelectedIndex = lIdx >= 0 ? lIdx : 0;

                subtitleTitle.Text = T("subtitle_title");
                SetSwitchText(subtitleEnableToggle, I18n.T("bar.subtitle_enable"));
                subtitleFontLabel.Text = I18n.T("bar.subtitle_font_size");
                subtitleOpacityLabel.Text = I18n.T("bar.subtitle_opacity");
                subtitlePosLabel.Text = T("subtitle_position");
                subtitlePosTopBtn.Content = T("subtitle_pos_top");
                subtitlePosBottomBtn.Content = T("subtitle_pos_bottom");
                SetSwitchText(subtitlePinnedToggle, I18n.T("bar.subtitle_pin_option"));
                subtitleFadeLabel.Text = T("subtitle_fade_seconds");
                SetSwitchText(subtitleStreamToggle, T("subtitle_streaming"));
                subtitlePreviewBtn.Content = T("subtitle_preview_btn");

                guideTitle.Text = T("guide_title");
                SetSwitchText(guideEnableToggle, T("guide_enable"));
                guideColorLabel.Text = T("guide_color");
                guidePolicyLabel.Text = T("guide_policy");
                guidePolicyConfirmBtn.Content = T("guide_policy_confirm");
                guidePolicyAutoBtn.Content = T("guide_policy_auto");
                guidePolicyHint.Text = T("guide_policy_hint");

                safetyTitle.Text = T("safety_title");
                maxStepsLabel.Text = T("max_steps");
                SetSwitchText(takeoverPauseToggle, T("takeover_pause"));
                confirmModeLabel.Text = T("confirm_mode");
                confirmDialogBtn.Content = T("confirm_dialog");
                confirmSubtitleBtn.Content = T("confirm_subtitle_bar");
                confirmModeHint.Text = T("confirm_cannot_disable");

                recordsTitle.Text = T("records_title");
                SetSwitchText(replayEnableToggle, T("replay_enable"));
                retentionLabel.Text = T("retention_days");
                int rIdx = retentionCombo.SelectedIndex;
                var retItems = new string[retentionChoices.Length];
                for (int i = 0; i < retentionChoices.Length; i++)
                    retItems[i] = I18n.F("sidekick.days_fmt", retentionChoices[i]);
                retentionCombo.ItemsSource = retItems;
                retentionCombo.SelectedIndex = rIdx >= 0 ? rIdx : 3;
                openLogsBtn.Content = T("open_logs");
                if (templatesView != null) templatesView.ApplyLanguage();
                if (replayView != null) replayView.ApplyLanguage();
            }
            finally
            {
                loading = prev;
            }
            UpdatePlannerDisclosure();
            UpdateVoiceDisclosure();
            UpdateSuiteSummary();
        }

        internal void SyncExternalSettings(SidekickSettings sk, PlannerSettings pl, VoiceSettings vo, SubtitleSettings sub)
        {
            if (sk != null) sidekickSettings = sk.Clone();
            if (pl != null) plannerSettings = pl;
            if (vo != null) voiceSettings = vo;
            if (sub != null) subtitleSettings = sub;
            LoadAllToUi();
        }

        internal void UpdateSuiteSummary()
        {
            bool enabled = sidekickSettings.Enabled;
            bool barOpen = IsBarOpenQuery != null && IsBarOpenQuery();
            suiteBarStatus.Text = T("suite_bar") + " · " + T(enabled && barOpen ? "state_on" : "state_off");
            suiteSubtitleStatus.Text = T("suite_subtitle") + " · " + T(enabled && subtitleSettings.Enabled ? "state_on" : "state_off");
            suiteVoiceStatus.Text = T("suite_voice") + " · " + T(enabled && voiceSettings.Valid() ? "state_on" : "state_off");
            suiteGuideStatus.Text = T("suite_guide") + " · " + T(enabled && sidekickSettings.GuideEnabled ? "state_on" : "state_off");
        }

        private void ShowFeedback(string text, bool isError)
        {
            feedbackBanner.Text = text ?? "";
            feedbackBanner.Foreground = BrushOf(isError ? "#B33232" : "#1F6E47");
            feedbackBanner.Visibility = string.IsNullOrEmpty(text) ? Visibility.Collapsed : Visibility.Visible;
        }

        private void UpdatePlannerDisclosure()
        {
            string target = plannerProvider.SelectedIndex == 5 ? I18n.T("bar.agent") + " " + plannerModel.Text : plannerEndpoint.Text.Trim();
            plannerDisclosure.Text = I18n.F(plannerPixels.IsChecked == true ? "bar.shareImage" : "bar.shareText", target);
            if (plannerProvider.SelectedIndex != 5 && plannerSettings.Valid()
                && plannerProvider.SelectedIndex == plannerSettings.Provider
                && plannerEndpoint.Text.Trim() == plannerSettings.Endpoint)
            {
                plannerDisclosure.Text += " " + I18n.T("bar.keyHint");
            }
        }

        private PlannerSettings BuildPlannerFromUi()
        {
            var next = new PlannerSettings
            {
                Provider = plannerProvider.SelectedIndex,
                Endpoint = plannerEndpoint.Text.Trim(),
                Model = plannerModel.Text.Trim(),
                Key = plannerKey.Password.Trim(),
                Pixels = plannerPixels.IsChecked == true
            };
            if (next.Provider == plannerSettings.Provider && next.Endpoint == plannerSettings.Endpoint && next.Key.Length == 0)
                next.Key = plannerSettings.Key;
            bool same = next.Provider == plannerSettings.Provider && next.Endpoint == plannerSettings.Endpoint
                && next.Model == plannerSettings.Model && next.Pixels == plannerSettings.Pixels && next.Key == plannerSettings.Key;
            if (same) next.PlannerId = plannerSettings.PlannerId;
            return next;
        }

        private void SavePlannerFromUi()
        {
            var next = BuildPlannerFromUi();
            try
            {
                if (!next.Valid()) { ShowFeedback(I18n.T("bar.invalid"), true); return; }
                next.Save();
                plannerSettings = next;
                plannerKey.Clear();
                UpdatePlannerDisclosure();
                ShowFeedback(T("saved_ok"), false);
                NotifyAll();
            }
            catch
            {
                ShowFeedback(I18n.T("bar.invalid"), true);
            }
        }

        private async void TestPlannerConnection()
        {
            var candidate = BuildPlannerFromUi();
            plannerTestBtn.IsEnabled = false;
            plannerTestResult.Visibility = Visibility.Visible;
            plannerTestResult.Foreground = BrushOf("#1E5EA8");
            plannerTestResult.Text = T("planner_testing");
            try
            {
                var res = await TextPlanner.TestConnection(candidate, CancellationToken.None);
                plannerTestResult.Foreground = BrushOf(res.Ok ? "#1F6E47" : "#B33232");
                plannerTestResult.Text = res.Message;
            }
            catch
            {
                plannerTestResult.Foreground = BrushOf("#B33232");
                plannerTestResult.Text = I18n.T("bar.failed");
            }
            finally
            {
                plannerTestBtn.IsEnabled = true;
            }
        }

        private void UpdateVoiceRoutePanels()
        {
            int idx = voiceRoute.SelectedIndex;
            voiceLocalPanel.Visibility = idx == 1 ? Visibility.Visible : Visibility.Collapsed;
            voiceCloudPanel.Visibility = idx == 2 ? Visibility.Visible : Visibility.Collapsed;
            UpdateVoiceDisclosure();
            if (idx == 1) RefreshVoiceLocalStatus();
        }

        private void UpdateVoiceDisclosure()
        {
            int idx = voiceRoute.SelectedIndex;
            if (idx == 1) voiceDisclosure.Text = I18n.T("bar.voice_privacy_local");
            else if (idx == 2)
            {
                Uri uri;
                string host = Uri.TryCreate(voiceCloudEndpoint.Text.Trim(), UriKind.Absolute, out uri) ? uri.Host : voiceCloudEndpoint.Text.Trim();
                voiceDisclosure.Text = I18n.F("bar.voice_privacy_cloud", host);
            }
            else voiceDisclosure.Text = I18n.T("bar.voice_unconfigured");
        }

        private async void RefreshVoiceLocalStatus()
        {
            int port;
            string bearer;
            if (!DesktopView.TryReadHubEndpoint(out port, out bearer))
            {
                voiceModelStatus.Text = I18n.T("bar.offline");
                return;
            }
            string m = Convert.ToString(voiceLocalModel.SelectedItem ?? "tiny");
            try
            {
                var st = await VoiceTranscriber.LocalStatus(port, bearer, m, CancellationToken.None);
                bool ready = st != null && st.ContainsKey("model_ready") && (bool)st["model_ready"];
                voiceModelStatus.Text = I18n.T(ready ? "bar.voice_model_ready" : "bar.voice_model_missing");
                if (ready) voiceDownloadBar.Visibility = Visibility.Collapsed;
            }
            catch
            {
                voiceModelStatus.Text = I18n.T("bar.voice_model_missing");
            }
        }

        private async void PollDownloadProgress()
        {
            int port;
            string bearer;
            if (!DesktopView.TryReadHubEndpoint(out port, out bearer)) return;
            string m = Convert.ToString(voiceLocalModel.SelectedItem ?? "tiny");
            try
            {
                var st = await VoiceTranscriber.LocalStatus(port, bearer, m, CancellationToken.None);
                if (st != null && st.ContainsKey("download"))
                {
                    var dl = st["download"] as Dictionary<string, object>;
                    if (dl != null)
                    {
                        int pct = dl.ContainsKey("percent") ? Convert.ToInt32(dl["percent"]) : activeDownloadPct;
                        activeDownloadPct = pct;
                        voiceDownloadBar.Value = pct;
                        voiceModelStatus.Text = I18n.F("sidekick.voice_downloading_pct", pct);
                    }
                }
            }
            catch { }
        }

        private async void StartVoiceDownload()
        {
            int port;
            string bearer;
            if (!DesktopView.TryReadHubEndpoint(out port, out bearer))
            {
                voiceModelStatus.Text = I18n.T("bar.offline");
                return;
            }
            string m = Convert.ToString(voiceLocalModel.SelectedItem ?? "tiny");
            voiceDownloadBtn.IsEnabled = false;
            voiceDownloadBar.Visibility = Visibility.Visible;
            voiceDownloadBar.Value = 0;
            activeDownloadPct = 0;
            voiceModelStatus.Text = I18n.T("bar.voice_downloading");
            downloadPollTimer.Start();
            try
            {
                var res = await VoiceTranscriber.DownloadLocalModel(port, bearer, m, CancellationToken.None);
                bool ok = res != null && res.ContainsKey("ok") && (bool)res["ok"];
                voiceDownloadBar.Value = ok ? 100 : 0;
                voiceModelStatus.Text = I18n.T(ok ? "bar.voice_model_ready" : "bar.voice_download_failed");
            }
            catch
            {
                voiceModelStatus.Text = I18n.T("bar.voice_download_failed");
            }
            finally
            {
                downloadPollTimer.Stop();
                voiceDownloadBtn.IsEnabled = true;
            }
        }

        private void SaveVoiceFromUi(bool notifyCloudSave)
        {
            int idx = voiceRoute.SelectedIndex;
            string langMode = (voiceLangCombo.SelectedIndex >= 0 && voiceLangCombo.SelectedIndex < voiceLangCodes.Length)
                ? voiceLangCodes[voiceLangCombo.SelectedIndex] : "follow_ui";
            if (idx <= 0)
            {
                voiceSettings.Configured = false;
                voiceSettings.Route = 0;
                voiceSettings.HotkeyEnabled = voiceHotkeyToggle.IsChecked == true;
                voiceSettings.VoiceStopEnabled = voiceStopToggle.IsChecked == true;
                voiceSettings.LanguageMode = langMode;
                try { VoiceSettings.Clear(); } catch { }
                NotifyAll();
                UpdateSuiteSummary();
                return;
            }
            var next = new VoiceSettings
            {
                Configured = true,
                Route = idx,
                LocalModel = Convert.ToString(voiceLocalModel.SelectedItem ?? "tiny"),
                CloudEndpoint = voiceCloudEndpoint.Text.Trim(),
                CloudModel = voiceCloudModel.Text.Trim(),
                CloudKey = voiceCloudKey.Password.Trim(),
                HotkeyEnabled = voiceHotkeyToggle.IsChecked == true,
                HotkeyModifiers = voiceSettings.HotkeyModifiers,
                HotkeyVk = voiceSettings.HotkeyVk,
                HotkeyLabel = voiceSettings.HotkeyLabel,
                VoiceStopEnabled = voiceStopToggle.IsChecked == true,
                LanguageMode = langMode
            };
            if (next.Route == 2 && next.CloudEndpoint == voiceSettings.CloudEndpoint && next.CloudKey.Length == 0)
                next.CloudKey = voiceSettings.CloudKey;
            if (next.Valid())
            {
                try
                {
                    next.Save();
                    voiceSettings = next;
                    voiceCloudKey.Clear();
                    if (notifyCloudSave) ShowFeedback(T("saved_ok"), false);
                }
                catch { if (notifyCloudSave) ShowFeedback(T("save_failed"), true); }
            }
            else if (notifyCloudSave)
            {
                ShowFeedback(I18n.T("bar.voice_unconfigured"), true);
            }
            NotifyAll();
            UpdateSuiteSummary();
        }

        private void UpdateSubtitlePosButtons()
        {
            bool bottom = string.Equals(subtitleSettings.Position, "bottom", StringComparison.OrdinalIgnoreCase);
            StyleSegment(subtitlePosTopBtn, !bottom);
            StyleSegment(subtitlePosBottomBtn, bottom);
        }

        private void SaveAndPreviewSubtitle()
        {
            subtitleSettings.Enabled = subtitleEnableToggle.IsChecked == true;
            subtitleSettings.FontSize = Math.Round(subtitleFontSlider.Value);
            subtitleSettings.Opacity = subtitleOpacitySlider.Value;
            subtitleSettings.Pinned = subtitlePinnedToggle.IsChecked == true;
            subtitleSettings.AutoFadeSeconds = subtitleFadeSlider.Value;
            subtitleSettings.StreamingEnabled = subtitleStreamToggle.IsChecked == true;
            try { subtitleSettings.Save(); } catch { }
            NotifyAll();
            UpdateSuiteSummary();
            TriggerSubtitlePreview();
        }

        private void TriggerSubtitlePreview()
        {
            if (SubtitlePreviewRequested != null)
                SubtitlePreviewRequested(T("subtitle_preview_text"));
        }

        private void UpdateGuideColorSwatches()
        {
            string cur = SidekickSettings.NormalizeGuideColor(sidekickSettings.GuideColor);
            for (int i = 0; i < guideColorSwatches.Count; i++)
            {
                var btn = guideColorSwatches[i];
                string tag = Convert.ToString(btn.Tag);
                bool active = string.Equals(tag, cur, StringComparison.OrdinalIgnoreCase);
                btn.BorderBrush = BrushOf(active ? "#182A23" : "#D8DDD0");
                btn.BorderThickness = new Thickness(active ? 3 : 1);
            }
        }

        private void UpdateGuidePolicyButtons()
        {
            StyleSegment(guidePolicyConfirmBtn, !sidekickSettings.GuideAutoExecuteLowRisk);
            StyleSegment(guidePolicyAutoBtn, sidekickSettings.GuideAutoExecuteLowRisk);
        }

        private void UpdateConfirmModeButtons()
        {
            bool inline = sidekickSettings.HighRiskConfirmMode == "subtitle_bar";
            StyleSegment(confirmDialogBtn, !inline);
            StyleSegment(confirmSubtitleBtn, inline);
        }

        private void SaveAndNotifySidekick()
        {
            sidekickSettings.Clamp();
            try { sidekickSettings.Save(); } catch { ShowFeedback(T("save_failed"), true); return; }
            NotifyAll();
        }

        private void NotifyAll()
        {
            if (SettingsChanged != null)
                SettingsChanged(sidekickSettings.Clone(), plannerSettings, voiceSettings, subtitleSettings);
        }

        private void OpenLogDirectory()
        {
            try
            {
                string dir = SidekickSettings.GetReplayDir();
                Directory.CreateDirectory(dir);
                Process.Start("explorer.exe", dir);
            }
            catch { }
        }
    }
}
