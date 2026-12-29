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
        private readonly VoiceModelStatusView voiceModelView = new VoiceModelStatusView();
        private string downloadingVoiceModel;
        private bool voicePollPending;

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
        private CancellationTokenSource plannerTestCancellation;
        private TextBlock plannerCurrent;
        private Button plannerLocalBtn;
        private Button plannerUnlockBtn, plannerLockBtn;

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
        private StackPanel voiceProviderPanel;
        private Button voiceProviderSaveBtn;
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
        private TextBlock voiceStopNotice;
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
        private TextBlock subtitlePositionHint;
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
        private CheckBox directControlToggle;
        private ComboBox desktopScope;
        private CheckBox taskMicrophone, streamVoice;
        internal static bool ReceivesImages(PlannerSettings route)
        {
            if(route==null || !route.Valid() || route.IsAgent || route.IsNativeCodex || route.IsAcp || route.IsDsh ||
               String.IsNullOrEmpty(route.PlannerId))return false;
            Uri uri=route.RequestUri();
            if(PlannerSettings.IsLoopback(uri))return true;
            return uri.Scheme=="https" && uri.IsDefaultPort && (uri.Host=="api.openai.com" ||
                uri.Host=="generativelanguage.googleapis.com" || uri.Host=="dashscope.aliyuncs.com" ||
                uri.Host=="api.mistral.ai" || uri.Host=="api.x.ai");
        }

        internal static SidekickSettings ConfirmDestination(PlannerSettings route, bool? requested)
        {
            var policy=SidekickSettings.Read();
            bool eligible=ReceivesImages(route);
            if(requested==null && policy.ImageAllowed.HasValue &&
               (policy.ImageAllowed!=true || policy.ImageRoute==(eligible?route.PlannerId:null)))return policy;
            bool allow=requested!=false;
            if(allow) {
                string target=eligible ? route.Model+" · "+route.RequestUri().Host : I18n.T("v46.noimage");
                var answer=MessageBox.Show(I18n.F("v46.notice",target),I18n.T("bar.pixels"),
                    MessageBoxButton.YesNoCancel,MessageBoxImage.Information,
                    eligible && route.Pixels==false && requested==null?MessageBoxResult.No:MessageBoxResult.Yes);
                if(answer==MessageBoxResult.Cancel)return policy;
                allow=answer==MessageBoxResult.Yes;
            }
            policy=SidekickSettings.Read();
            policy.ImageRoute=eligible?route.PlannerId:null;
            policy.ImageAllowed=allow;
            policy.ImageRevision=Guid.NewGuid().ToString("N");
            policy.Save();
            return policy;
        }
        internal void FirstDisclosure()
        {
            try {
                string error;
                var route=PlannerSettings.ResolveEffective(out error);
                sidekickSettings=ConfirmDestination(route,null);
                LoadPlannerToUi(); UpdatePlannerDisclosure();
            } catch(Exception){ ShowFeedback(T("save_failed"),true); }
        }

        internal void SecurityReset()
        {
            try { SidekickSettings.EndTemporaryDesktop(); }
            finally {
                sidekickSettings=SidekickSettings.Read();
                LoadSidekickToUi();
                NotifyAll();
            }
        }
        private TextBlock guidePolicyHint;
        private Button trustedSidekickBtn;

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
        internal Func<string> SidekickEnableBlockReason;
        internal event Action OpenBarRequested;
        internal event Action LocalModelConnectionRequested;
        internal event Action TrustedSidekickRequested;
        internal event Action<TaskTemplate> RunTemplateRequested;
        internal event Func<bool> IsBarOpenQuery;
        private TemplatesSectionView templatesView;
        private ReplaySectionView replayView;

        private static string T(string key) { return I18n.T("sidekick." + key); }

        internal SidekickPage(SidekickSettings initialSidekick)
        {
            sidekickSettings = (initialSidekick ?? new SidekickSettings()).Clone();
            try { plannerSettings = PlannerSettings.Read(); } catch { plannerSettings = new PlannerSettings(); }
            voiceSettings = VoiceSettings.Read();
            subtitleSettings = SubtitleSettings.Read();

            downloadPollTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(600) };
            downloadPollTimer.Tick += delegate { PollDownloadProgress(); };

            Content = rootStack;
            // Populate localized option lists before assigning stored selections.
            // Initializing controls must not fire any persistence handlers.
            loading = true;
            try
            {
                BuildUi();
                ApplyLanguage();
                LoadAllToUi();
            }
            finally { loading = false; }

            PreviewKeyDown += OnCapturePreviewKeyDown;
            Loaded += delegate { PlannerSettings.Changed -= RefreshPlannerSummary; PlannerSettings.Changed += RefreshPlannerSummary; UpdatePlannerDisclosure(); RefreshVoiceLocalStatus(); };
            Unloaded += delegate { PlannerSettings.Changed -= RefreshPlannerSummary; ResetPlannerTestStatus(); voiceModelView.Select(null); downloadPollTimer.Stop(); };
        }

        private Border MakeCard(UIElement child)
        {
            return new Border
            {
                CornerRadius = UiTokens.CardRadius,
                Padding = UiTokens.CardPadding,
                Margin = new Thickness(0, 0, 0, 16),
                BorderBrush = UiTokens.Get("Line", "#E9E9E3"),
                BorderThickness = new Thickness(1),
                Background = UiTokens.Get("Paper", "#FFFFFF"),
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
                Foreground = UiTokens.Get("Ink", "#181816"),
                TextWrapping = TextWrapping.Wrap
            };
        }

        private TextBlock MakeLabel(string text)
        {
            return new TextBlock
            {
                Text = text,
                FontSize = 12.5,
                Foreground = UiTokens.Get("Muted", "#656560"),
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
                Background = primary ? UiTokens.Get("Accent", "#181816") : UiTokens.Get("Paper", "#FFFFFF"),
                BorderBrush = primary ? UiTokens.Get("Accent", "#181816") : UiTokens.Get("Line", "#E9E9E3"),
                Foreground = primary ? UiTokens.Get("AccentInk", "#FFFFFF") : UiTokens.Get("Ink", "#181816"),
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
                    Foreground = UiTokens.Get("Ink", "#181816"),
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
                Foreground = UiTokens.Get("Muted", "#656560")
            };
            return new Border
            {
                CornerRadius = new CornerRadius(10),
                Padding = new Thickness(10, 5, 10, 5),
                Margin = new Thickness(0, 0, 8, 6),
                Background = UiTokens.Get("Inset", "#F7F7F5"),
                BorderBrush = UiTokens.Get("Line", "#E9E9E3"),
                BorderThickness = new Thickness(1),
                Child = textBlock
            };
        }

        private void StyleSegment(Button btn, bool active)
        {
            btn.Background = active ? UiTokens.Get("Accent", "#181816") : UiTokens.Get("Inset", "#F7F7F5");
            btn.BorderBrush = active ? UiTokens.Get("Accent", "#181816") : UiTokens.Get("Line", "#E9E9E3");
            btn.Foreground = active ? UiTokens.Get("AccentInk", "#FFFFFF") : UiTokens.Get("Ink", "#181816");
        }

        private void BuildUi()
        {
            // 1. Master switch card
            var masterBody = new StackPanel();
            var masterTop = new DockPanel { LastChildFill = true };
            openBarBtn = MakeButton("", false);
            openBarBtn.Margin = new Thickness(8, 0, 0, 0);
            openBarBtn.Click += delegate { if (sidekickSettings.Enabled && OpenBarRequested != null) OpenBarRequested(); };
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
                Background = UiTokens.Get("Inset", "#F7F7F5"),
                BorderBrush = UiTokens.Get("Line", "#E9E9E3"),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(14, 10, 14, 10),
                Margin = new Thickness(0, 12, 0, 10)
            };
            masterToggle = MakeSwitch("");
            masterToggleLabel = masterToggle.Content as TextBlock;
            if (masterToggleLabel != null) masterToggleLabel.FontWeight = FontWeights.SemiBold;
            masterToggle.Click += delegate {
                if (loading) return;
                var next = sidekickSettings.Clone();
                next.Enabled = masterToggle.IsChecked == true;
                string blocked = next.Enabled && SidekickEnableBlockReason != null ? SidekickEnableBlockReason() : null;
                if (blocked != null)
                {
                    masterToggle.IsChecked = sidekickSettings.Enabled;
                    ShowFeedback(blocked, true);
                    return;
                }
                try { next.Save(); }
                catch { masterToggle.IsChecked = sidekickSettings.Enabled; ShowFeedback(T("save_failed"), true); UpdateSuiteSummary(); return; }
                sidekickSettings = next;
                UpdateGuidePolicyButtons();
                ShowFeedback("", false);
                NotifyAll();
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
            plannerCurrent = MakeLabel(""); plannerCurrent.Margin = new Thickness(0, 4, 0, 6); plannerBody.Children.Add(plannerCurrent);
            var plannerSources = new WrapPanel();
            plannerLocalBtn = MakeButton("", false); plannerUnlockBtn = MakeButton("", false); plannerLockBtn = MakeButton("", false);
            plannerLockBtn.Click += delegate { try { string failure; var active = PlannerSettings.ResolveEffective(out failure); if(active == null) { ShowFeedback(I18n.T(failure), true); return; } active.SaveLocked(); UpdatePlannerDisclosure(); NotifyAll(); } catch { ShowFeedback(I18n.T("model_connection.invalid_saved"), true); } };
            plannerLocalBtn.Click += delegate { if (LocalModelConnectionRequested != null) LocalModelConnectionRequested(); else new LocalModelConnectionWindow(Window.GetWindow(this)).ShowDialog(); UpdatePlannerDisclosure(); };
            plannerUnlockBtn.Click += delegate { try { PlannerSettings.ClearLocked(); UpdatePlannerDisclosure(); NotifyAll(); } catch { ShowFeedback(I18n.T("model_connection.invalid_saved"), true); } };
            plannerSources.Children.Add(plannerLocalBtn); plannerSources.Children.Add(plannerLockBtn); plannerSources.Children.Add(plannerUnlockBtn); plannerBody.Children.Add(plannerSources);
            plannerProviderLabel = MakeLabel("");
            plannerProviderLabel.Margin = new Thickness(0, 10, 0, 3);
            plannerProvider = new ComboBox { MinHeight = 32, Padding = new Thickness(8, 4, 8, 4) };
            plannerProvider.SelectionChanged += delegate {
                if (loading || plannerProvider.SelectedIndex < 0) return;
                plannerKey.Clear();
                bool local = plannerProvider.SelectedIndex == 5;
                bool follow = plannerProvider.SelectedIndex == 0;
                plannerEndpoint.IsEnabled = !local && !follow; plannerKey.IsEnabled = !follow;
                plannerModel.IsEnabled = !local && !follow; plannerPixels.IsEnabled = !follow;
                plannerModelLabel.Text = I18n.T("bar.model"); plannerKeyLabel.Text = I18n.T(local ? "bar.code" : "model_connection.key");
                if (local) plannerModel.Clear();
                plannerEndpoint.Text = new string[]
                {
                    "",
                    "https://api.openai.com/v1/chat/completions",
                    "https://api.deepseek.com/chat/completions",
                    "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions",
                    "",
                    ""
                }[plannerProvider.SelectedIndex];
                PlannerEditorChanged();
            };
            plannerBody.Children.Add(plannerProviderLabel);
            plannerBody.Children.Add(plannerProvider);

            plannerEndpointLabel = MakeLabel("URL · /chat/completions");
            plannerEndpointLabel.Margin = new Thickness(0, 8, 0, 3);
            plannerEndpoint = new TextBox { MaxLength = 400, MinHeight = 32, Padding = new Thickness(8, 5, 8, 5) };
            plannerEndpoint.TextChanged += delegate { if (!loading) { plannerKey.Clear(); PlannerEditorChanged(); } };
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
            plannerModel.TextChanged += delegate { if (!loading) PlannerEditorChanged(); };
            leftCol.Children.Add(plannerModelLabel);
            leftCol.Children.Add(plannerModel);
            Grid.SetColumn(leftCol, 0);
            modelKeyGrid.Children.Add(leftCol);

            var rightCol = new StackPanel();
            plannerKeyLabel = MakeLabel("API Key (DPAPI)");
            plannerKeyLabel.Margin = new Thickness(0, 0, 0, 3);
            plannerKey = new PasswordBox { MaxLength = 1024, MinHeight = 32, Padding = new Thickness(8, 5, 8, 5) };
            plannerKey.PasswordChanged += delegate { if (!loading) PlannerEditorChanged(); };
            rightCol.Children.Add(plannerKeyLabel);
            rightCol.Children.Add(plannerKey);
            Grid.SetColumn(rightCol, 2);
            modelKeyGrid.Children.Add(rightCol);
            plannerBody.Children.Add(modelKeyGrid);

            plannerPixels = MakeSwitch("");
            plannerPixels.Margin = new Thickness(0, 8, 0, 4);
            plannerPixels.Click += delegate {
                if(loading)return;
                try{
                    string error; var active=PlannerSettings.ResolveEffective(out error);
                    if(plannerPixels.IsChecked!=true || ReceivesImages(active)){
                        sidekickSettings=ConfirmDestination(active,plannerPixels.IsChecked==true);
                        plannerPixels.IsChecked=sidekickSettings.ImageAllowed==true;
                        NotifyAll();
                    }
                } catch(Exception){plannerPixels.IsChecked=false;ShowFeedback(T("save_failed"),true);}
                PlannerEditorChanged();
            };
            plannerBody.Children.Add(plannerPixels);

            plannerDisclosure = MakeLabel("");
            plannerDisclosure.FontSize = 12;
            plannerDisclosure.Foreground = UiTokens.Get("Muted", "#656560");
            plannerDisclosure.Margin = new Thickness(0, 2, 0, 8);
            plannerBody.Children.Add(plannerDisclosure);

            var plannerBtns = new WrapPanel();
            plannerSaveBtn = MakeButton("", true);
            plannerSaveBtn.Click += delegate { SavePlannerFromUi(); };
            plannerTestBtn = MakeButton("", false);
            plannerTestBtn.Click += delegate { TestPlannerConnection(); };
            plannerClearBtn = MakeButton("", false);
            plannerClearBtn.Click += delegate {
                try { PlannerSettings.Clear(); plannerSettings = new PlannerSettings(); LoadPlannerToUi(); UpdatePlannerDisclosure(); ShowFeedback(T("planner_cleared"), false); NotifyAll(); }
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
            var installVoice=MakeButton(I18n.T("v46.install"),false);
            installVoice.Click+=async delegate{
                int port;string bearer;
                if(!DesktopView.TryReadHubEndpoint(out port,out bearer)){ShowFeedback(I18n.T("bar.offline"),true);return;}
                installVoice.IsEnabled=false;
                try{
                    var result=await VoiceTranscriber.StreamCall(port,bearer,new{op="install"},CancellationToken.None);
                    bool success=Equals(result["ok"],true);
                    ShowFeedback(success?T("saved_ok"):I18n.T("v46.pack"),!success);
                }catch{ShowFeedback(I18n.T("v46.pack"),true);}
                finally{installVoice.IsEnabled=true;}
            };
            voiceBody.Children.Add(installVoice);
            streamVoice=MakeSwitch(I18n.T("v46.stream"));
            taskMicrophone=MakeSwitch(I18n.T("v46.mic"));
            streamVoice.Click+=delegate{if(!loading)SaveAndNotifySidekick(x=>x.StreamVoice=streamVoice.IsChecked==true);};
            taskMicrophone.Click+=delegate{
                if(loading)return;
                bool enabled=taskMicrophone.IsChecked==true;
                if(enabled && MessageBox.Show(I18n.T("v46.micnotice"),I18n.T("v46.mic"),MessageBoxButton.YesNo,
                    MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes){LoadSidekickToUi();return;}
                SaveAndNotifySidekick(x=>{x.MicrophoneAsked=true;x.TaskMicrophone=enabled;});
            };
            voiceBody.Children.Add(streamVoice);
            voiceBody.Children.Add(taskMicrophone);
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
            voiceProviderPanel=new StackPanel{Margin=new Thickness(0,8,0,0)};
            voiceProviderSaveBtn=MakeButton("",false);
            voiceProviderSaveBtn.Click+=async delegate{
                if(VoiceRoutePlan.FromIndex(voiceRoute.SelectedIndex)!=4){SaveVoiceFromUi(true);return;}
                voiceProviderSaveBtn.IsEnabled=false;
                try{var status=await DshHostClient.ProbeStatus(CancellationToken.None);if(VoiceRoutePlan.FromIndex(voiceRoute.SelectedIndex)!=4)return;
                    if(!status.Asr||!status.AsrReady){ShowFeedback(I18n.T("dsh.asr_unavailable"),true);return;}SaveVoiceFromUi(true);}
                catch(PlannerConnectionException ex){ShowFeedback(I18n.T(ex.ErrorKey),true);}
                finally{UpdateVoiceDisclosure();}
            };
            voiceProviderPanel.Children.Add(voiceProviderSaveBtn);
            voiceBody.Children.Add(voiceProviderPanel);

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

            voiceStopNotice = MakeLabel("");
            voiceBody.Children.Add(voiceStopNotice);

            voiceLangLabel = MakeLabel("");
            voiceLangLabel.Margin = new Thickness(0, 6, 0, 3);
            voiceLangCombo = new ComboBox { MinHeight = 32, Padding = new Thickness(8, 4, 8, 4) };
            voiceLangCombo.SelectionChanged += delegate { if (!loading) SaveVoiceFromUi(false); };
            voiceBody.Children.Add(voiceLangLabel);
            voiceBody.Children.Add(voiceLangCombo);

            voiceDisclosure = MakeLabel("");
            voiceDisclosure.FontSize = 12;
            voiceDisclosure.Foreground = UiTokens.Get("Muted", "#656560");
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

            // Subtitles are now integrated into the draggable capsule. Preserve the
            // old Position setting for backward compatibility; never reposition the
            // capsule or pretend the legacy top/bottom toggle is still effective.
            subtitlePositionHint = MakeLabel("");
            subtitlePositionHint.TextWrapping = TextWrapping.Wrap;
            subtitlePositionHint.Margin = new Thickness(0, 2, 0, 6);
            subBody.Children.Add(subtitlePositionHint);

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
            guideEnableToggle.Click += delegate { if (!loading) { SaveAndNotifySidekick(next => next.GuideEnabled = guideEnableToggle.IsChecked == true); UpdateSuiteSummary(); } };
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
                    Background = UiTokens.Raw(hex),
                    BorderThickness = new Thickness(2),
                    BorderBrush = UiTokens.Get("Line", "#E9E9E3"),
                    ToolTip = hex
                };
                swBtn.Click += delegate(object s, RoutedEventArgs e)
                {
                    string picked = Convert.ToString(((Button)s).Tag);
                    SaveAndNotifySidekick(next => next.GuideColor = picked);
                };
                guideColorSwatches.Add(swBtn);
                colorRow.Children.Add(swBtn);
            }
            guideBody.Children.Add(colorRow);

            directControlToggle = MakeSwitch("");
            directControlToggle.Click += delegate {
                if (loading) return;
                bool enabled = directControlToggle.IsChecked == true;
                SaveAndNotifySidekick(next => next.SetDirectControl(enabled));
            };
            guideBody.Children.Add(directControlToggle);
            desktopScope = new ComboBox { Margin = new Thickness(0,4,0,6) };
            foreach(var key in new[]{"target","session","always"}) desktopScope.Items.Add(I18n.T("v46."+key));
            desktopScope.DropDownClosed += delegate {
                if(loading || !sidekickSettings.Enabled || desktopScope.SelectedIndex<0)return;
                int index=desktopScope.SelectedIndex;
                if(index==(sidekickSettings.WholeDesktop?(sidekickSettings.DesktopDuration=="always"?2:1):0))return;
                if(index!=0 && MessageBox.Show(I18n.T("v46.fullrisk")+"\n"+desktopScope.SelectedItem,
                    I18n.T("v46.full"),MessageBoxButton.OKCancel,MessageBoxImage.Warning,MessageBoxResult.Cancel)!=MessageBoxResult.OK)
                    {LoadSidekickToUi();return;}
                SaveAndNotifySidekick(next=>{if(index==0)next.SetDirectControl(true);else next.SetDesktop(index==2?"always":"session");});
            };
            guideBody.Children.Add(desktopScope);
            guidePolicyHint = MakeLabel("");
            guidePolicyHint.FontSize = 12;
            guidePolicyHint.Foreground = UiTokens.Get("Muted", "#656560");
            guidePolicyHint.Margin = new Thickness(0, 4, 0, 0);
            guideBody.Children.Add(guidePolicyHint);
            trustedSidekickBtn = MakeButton("", false);
            trustedSidekickBtn.Margin = new Thickness(0, 8, 0, 0);
            trustedSidekickBtn.Click += delegate { var handler = TrustedSidekickRequested; if (handler != null) handler(); };
            guideBody.Children.Add(trustedSidekickBtn);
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
                if (!loading) { SaveAndNotifySidekick(next => next.MaxSteps = v); }
            };
            safetyBody.Children.Add(maxStepsSlider);

            takeoverPauseToggle = MakeSwitch("");
            takeoverPauseToggle.Click += delegate { if (!loading) { SaveAndNotifySidekick(next => next.HumanTakeoverPause = takeoverPauseToggle.IsChecked == true); } };
            safetyBody.Children.Add(takeoverPauseToggle);

            confirmModeLabel = MakeLabel("");
            confirmModeLabel.Margin = new Thickness(0, 8, 0, 4);
            safetyBody.Children.Add(confirmModeLabel);
            var cmRow = new WrapPanel();
            confirmDialogBtn = MakeButton("", false);
            confirmSubtitleBtn = MakeButton("", false);
            confirmDialogBtn.Click += delegate {
                SaveAndNotifySidekick(next => next.HighRiskConfirmMode = "dialog");
            };
            confirmSubtitleBtn.Click += delegate {
                SaveAndNotifySidekick(next => next.HighRiskConfirmMode = "subtitle_bar");
            };
            cmRow.Children.Add(confirmDialogBtn);
            cmRow.Children.Add(confirmSubtitleBtn);
            safetyBody.Children.Add(cmRow);
            confirmModeHint = MakeLabel("");
            confirmModeHint.FontSize = 12;
            confirmModeHint.Foreground = UiTokens.Get("Muted", "#656560");
            confirmModeHint.Margin = new Thickness(0, 4, 0, 0);
            safetyBody.Children.Add(confirmModeHint);
            rootStack.Children.Add(MakeCard(safetyBody));

            // 7. Records card
            var recBody = new StackPanel();
            recordsTitle = MakeTitle("");
            recBody.Children.Add(recordsTitle);
            replayEnableToggle = MakeSwitch("");
            replayEnableToggle.Margin = new Thickness(0, 8, 0, 6);
            replayEnableToggle.Click += delegate { if (!loading) { SaveAndNotifySidekick(next => next.ReplayEnabled = replayEnableToggle.IsChecked == true); } };
            recBody.Children.Add(replayEnableToggle);

            var retRow = new WrapPanel { Margin = new Thickness(0, 2, 0, 8) };
            retentionLabel = MakeLabel("");
            retentionLabel.Margin = new Thickness(0, 0, 10, 0);
            retentionCombo = new ComboBox { MinWidth = 100, MinHeight = 32, Padding = new Thickness(8, 4, 8, 4) };
            retentionCombo.SelectionChanged += delegate {
                if (loading || retentionCombo.SelectedIndex < 0) return;
                if (!SaveAndNotifySidekick(next => next.LogRetentionDays = retentionChoices[retentionCombo.SelectedIndex])) return;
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
                if (sidekickSettings.Enabled && RunTemplateRequested != null) RunTemplateRequested(tpl);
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
            if (!VoiceHotkeyHelper.IsAllowed(mods, vk))
            {
                ShowFeedback(T("voice_hotkey_invalid"), true);
                return;
            }
            string lbl = VoiceHotkeyHelper.Format(mods, vk);
            voiceSettings.HotkeyModifiers = mods;
            voiceSettings.HotkeyVk = vk;
            voiceSettings.HotkeyLabel = lbl;
            SetHotkeySelection(lbl);
            SaveVoiceFromUi(false);
            ShowFeedback(I18n.F("sidekick.voice_hotkey_set", lbl), false);
        }

        private void SetHotkeySelection(string label)
        {
            // Display custom captured shortcuts too, without firing a second save.
            bool prev = loading;
            loading = true;
            try
            {
                var choices = new List<string>(VoiceHotkeyHelper.Presets);
                if (!choices.Contains(label)) choices.Add(label);
                voiceHotkeyPreset.ItemsSource = choices;
                voiceHotkeyPreset.SelectedItem = label;
            }
            finally { loading = prev; }
        }

        private void LoadAllToUi()
        {
            bool prev = loading;
            loading = true;
            try
            {
                masterToggle.IsChecked = sidekickSettings.Enabled;
                LoadPlannerToUi();
                voiceRoute.SelectedIndex = voiceSettings.Configured ? VoiceRoutePlan.ToIndex(voiceSettings.Route) : 0;
                voiceLocalModel.SelectedItem = string.IsNullOrEmpty(voiceSettings.LocalModel) ? "tiny" : voiceSettings.LocalModel;
                voiceCloudEndpoint.Text = voiceSettings.CloudEndpoint ?? "https://api.openai.com/v1/audio/transcriptions";
                voiceCloudModel.Text = voiceSettings.CloudModel ?? "gpt-transcribe";
                voiceCloudKey.Clear();
                voiceSettings.NormalizeHotkey();
                voiceHotkeyToggle.IsChecked = voiceSettings.HotkeyEnabled;
                SetHotkeySelection(voiceSettings.HotkeyLabel);
                int langIdx = Array.IndexOf(voiceLangCodes, voiceSettings.LanguageMode ?? "follow_ui");
                voiceLangCombo.SelectedIndex = langIdx >= 0 ? langIdx : 0;

                LoadSubtitleToUi();
                LoadSidekickToUi();
            }
            finally
            {
                loading = prev;
            }
            UpdateVoiceRoutePanels();
            UpdatePlannerDisclosure();
            UpdateSuiteSummary();
        }

        private void LoadSubtitleToUi()
        {
            bool prev = loading;
            loading = true;
            try
            {
                subtitleEnableToggle.IsChecked = subtitleSettings.Enabled;
                subtitleFontSlider.Value = subtitleSettings.FontSize;
                subtitleOpacitySlider.Value = subtitleSettings.Opacity;
                subtitlePinnedToggle.IsChecked = subtitleSettings.Pinned;
                subtitleFadeSlider.Value = subtitleSettings.AutoFadeSeconds;
                subtitleStreamToggle.IsChecked = subtitleSettings.StreamingEnabled;
            }
            finally { loading = prev; }
        }

        private void LoadSidekickToUi()
        {
            bool prev = loading;
            loading = true;
            try
            {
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
            finally { loading = prev; }
        }

        private void LoadPlannerToUi()
        {
            bool prev = loading;
            loading = true;
            try
            {
                plannerProvider.SelectedIndex = plannerSettings.Provider;
                plannerEndpoint.Text = plannerSettings.Endpoint ?? "";
                plannerModel.Text = plannerSettings.IsAgent ? "" : plannerSettings.Model ?? "";
                plannerKey.Clear();
                plannerPixels.IsChecked = sidekickSettings.ImageAllowed ?? plannerSettings.Pixels;
                bool local = plannerSettings.Provider == 5;
                bool follow = plannerSettings.Provider == 0;
                plannerEndpoint.IsEnabled = !local && !follow; plannerKey.IsEnabled = !follow;
                plannerModel.IsEnabled = !local && !follow; plannerPixels.IsEnabled = !follow;
                plannerKeyLabel.Text = I18n.T(local ? "bar.code" : "model_connection.key");
            }
            finally { loading = prev; }
            ResetPlannerTestStatus();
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
                plannerLocalBtn.Content = I18n.T("model_connection.title");
                plannerUnlockBtn.Content = I18n.T("model_connection.unlock");
                plannerLockBtn.Content = I18n.T("model_connection.lock_current");
                plannerProviderLabel.Text = I18n.T("bar.provider");
                int pIdx = plannerProvider.SelectedIndex;
                plannerProvider.ItemsSource = new string[] { I18n.T("model_connection.follow"), "OpenAI", "DeepSeek", "Alibaba Cloud", I18n.T("model_connection.custom"), I18n.T("bar.agent") };
                plannerProvider.SelectedIndex = pIdx >= 0 ? pIdx : plannerSettings.Provider;
                plannerModelLabel.Text = I18n.T("bar.model");
                plannerKeyLabel.Text = I18n.T(plannerProvider.SelectedIndex == 5 ? "bar.code" : "model_connection.key");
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
                    I18n.T("bar.voice_route_provider"),
                    I18n.T("bar.voice_route_cloud"),
                    I18n.T("bar.voice_route_local"),
                    I18n.T("dsh.asr_route")
                };
                voiceRoute.SelectedIndex = vrIdx >= 0 ? vrIdx : (voiceSettings.Configured ? VoiceRoutePlan.ToIndex(voiceSettings.Route) : 0);
                voiceLocalModelLabel.Text = I18n.T("bar.voice_local_model");
                voiceDownloadBtn.Content = I18n.T("bar.voice_download");
                voiceCloudModelLabel.Text = I18n.T("bar.model");
                if (voiceCloudSaveBtn != null) voiceCloudSaveBtn.Content = I18n.T("bar.voice_consent_button");
                if (voiceProviderSaveBtn != null) voiceProviderSaveBtn.Content = I18n.T("bar.voice_consent_button");
                SetSwitchText(voiceHotkeyToggle, T("voice_hotkey_enable"));
                voiceHotkeyLabel.Text = T("voice_hotkey_label");
                voiceHotkeyCaptureBtn.Content = capturingHotkey ? T("voice_hotkey_listening") : T("voice_hotkey_capture");
                voiceStopNotice.Text = T("voice_stop_enable");
                voiceLangLabel.Text = T("voice_lang_label");
                int lIdx = voiceLangCombo.SelectedIndex;
                voiceLangCombo.ItemsSource = new string[]
                {
                    T("voice_lang_follow_ui"), T("voice_lang_auto"),
                    "简体中文 (zh-CN)", "繁體中文 (zh-TW)", "English (en-US)",
                    "日本語 (ja-JP)", "한국어 (ko-KR)", "Français (fr-FR)",
                    "Deutsch (de-DE)", "Español (es)", "Italiano (it-IT)", "Русский (ru-RU)"
                };
                int storedLang = Array.IndexOf(voiceLangCodes, voiceSettings.LanguageMode ?? "follow_ui");
                voiceLangCombo.SelectedIndex = lIdx >= 0 ? lIdx : Math.Max(0, storedLang);

                subtitleTitle.Text = T("subtitle_title");
                SetSwitchText(subtitleEnableToggle, I18n.T("bar.subtitle_enable"));
                subtitleFontLabel.Text = I18n.T("bar.subtitle_font_size");
                subtitleOpacityLabel.Text = I18n.T("bar.subtitle_opacity");
                subtitlePositionHint.Text = T("subtitle_follows_capsule");
                SetSwitchText(subtitlePinnedToggle, I18n.T("bar.subtitle_pin_option"));
                subtitleFadeLabel.Text = T("subtitle_fade_seconds");
                SetSwitchText(subtitleStreamToggle, T("subtitle_streaming"));
                subtitlePreviewBtn.Content = T("subtitle_preview_btn");

                guideTitle.Text = T("guide_title");
                SetSwitchText(guideEnableToggle, T("guide_enable"));
                guideColorLabel.Text = T("guide_color");
                SetSwitchText(directControlToggle, T("guide_policy_auto"));
                guidePolicyHint.Text = T("guide_policy_hint") + "\n" + T("guide_trusted_sidekick_hint");
                trustedSidekickBtn.Content = I18n.T("grants.trusted_sidekick");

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
                int storedRetention = Array.IndexOf(retentionChoices, sidekickSettings.LogRetentionDays);
                retentionCombo.SelectedIndex = rIdx >= 0 ? rIdx : (storedRetention >= 0 ? storedRetention : 3);
                openLogsBtn.Content = T("open_logs");
                if (templatesView != null) templatesView.ApplyLanguage();
                if (replayView != null) replayView.ApplyLanguage();
            }
            finally
            {
                loading = prev;
            }
            ResetPlannerTestStatus();
            UpdatePlannerDisclosure();
            UpdateVoiceRoutePanels();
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
            openBarBtn.IsEnabled = enabled;
            subtitlePreviewBtn.IsEnabled = enabled;
            if (templatesView != null) templatesView.SetRunEnabled(enabled);
            bool barOpen = IsBarOpenQuery != null && IsBarOpenQuery();
            suiteBarStatus.Text = T("suite_bar") + " · " + T(enabled && barOpen ? "state_on" : "state_off");
            suiteSubtitleStatus.Text = T("suite_subtitle") + " · " + T(enabled && subtitleSettings.Enabled ? "state_on" : "state_off");
            string voiceError;var voicePlan=VoiceRoutePlan.Resolve(voiceSettings,out voiceError);
            suiteVoiceStatus.Text = T("suite_voice") + " · " + T(enabled && voicePlan!=null ? "state_on" : "state_off");
            suiteGuideStatus.Text = T("suite_guide") + " · " + T(enabled && sidekickSettings.GuideEnabled ? "state_on" : "state_off");
        }

        private void ShowFeedback(string text, bool isError)
        {
            feedbackBanner.Text = text ?? "";
            feedbackBanner.Foreground = isError ? UiTokens.Get("SemanticFg_Error", "#181816") : UiTokens.Get("SemanticFg_Ok", "#181816");
            feedbackBanner.Visibility = string.IsNullOrEmpty(text) ? Visibility.Collapsed : Visibility.Visible;
        }

        private void RefreshPlannerSummary()
        {
            if (!Dispatcher.CheckAccess()) { Dispatcher.BeginInvoke(new Action(RefreshPlannerSummary)); return; }
            ResetPlannerTestStatus();
            UpdatePlannerDisclosure();
            UpdateVoiceDisclosure();
            UpdateSuiteSummary();
        }

        private void UpdatePlannerDisclosure()
        {
            string failure;
            var active = PlannerSettings.ResolveEffective(out failure);
            plannerCurrent.Text = active == null ? I18n.T(failure) : I18n.F("model_connection.current", active.DisplayModel, I18n.T("model_connection.source_" + active.ResolvedSource));
            plannerUnlockBtn.IsEnabled = PlannerSettings.HasLock;
            plannerLockBtn.IsEnabled = active != null && !PlannerSettings.HasLock;
            if (plannerProvider.SelectedIndex == 0)
            {
                plannerDisclosure.Text = I18n.T("model_connection.follow_hint");
                return;
            }
            string target = plannerProvider.SelectedIndex == 5 ? I18n.T("bar.agent") : plannerEndpoint.Text.Trim();
            plannerDisclosure.Text = I18n.F(plannerPixels.IsChecked == true ? "bar.shareImage" : "bar.shareText", target);
            if (plannerProvider.SelectedIndex != 5 && plannerSettings.Valid()
                && plannerProvider.SelectedIndex == plannerSettings.Provider
                && plannerEndpoint.Text.Trim() == plannerSettings.Endpoint)
                plannerDisclosure.Text += " " + I18n.T("bar.keyHint");
        }

        private PlannerSettings BuildPlannerFromUi()
        {
            PlannerSettings previous = null;
            try { var current = PlannerSettings.Read(); if (PlannerSettings.SameRoute(plannerSettings, current)) previous = current; } catch { }
            return PlannerSettings.FromEditor(plannerProvider.SelectedIndex, plannerEndpoint.Text.Trim(), plannerModel.Text.Trim(),
                plannerKey.Password.Trim(), plannerPixels.IsChecked == true, previous);
        }

        private void SavePlannerFromUi()
        {
            var next = BuildPlannerFromUi();
            try
            {
                if (next.Provider == 0) { PlannerSettings.Clear(); plannerSettings = new PlannerSettings(); LoadPlannerToUi(); UpdatePlannerDisclosure(); ShowFeedback(T("saved_ok"), false); NotifyAll(); return; }
                if (!next.Valid()) { ShowFeedback(I18n.T("bar.invalid"), true); return; }
                next.Save();
                sidekickSettings=ConfirmDestination(next,plannerPixels.IsChecked==true);
                plannerSettings = next;
                LoadPlannerToUi();
                UpdatePlannerDisclosure();
                ShowFeedback(T("saved_ok"), false);
                NotifyAll();
            }
            catch
            {
                ShowFeedback(I18n.T("bar.invalid"), true);
            }
        }

        // Compare the editable, masked draft with the saved default editor.
        // A typed credential is always a draft, even if it happens to equal the
        // stored credential. A lock may override the default: testing must name
        // the actual effective route, never claim to have tested the draft.
        internal static bool PlannerDraftMatches(PlannerSettings saved, int provider, string endpoint, string model, bool pixels, bool typedSecret)
        {
            return saved != null && !typedSecret && provider == saved.Provider &&
                String.Equals((endpoint ?? "").Trim(), saved.Endpoint ?? "", StringComparison.Ordinal) &&
                String.Equals((model ?? "").Trim(), saved.IsAgent ? "" : saved.Model ?? "", StringComparison.Ordinal) &&
                pixels == saved.Pixels;
        }

        private bool HasUnsavedPlannerDraft()
        {
            return !PlannerDraftMatches(plannerSettings, plannerProvider.SelectedIndex, plannerEndpoint.Text,
                plannerModel.Text, plannerPixels.IsChecked == true, plannerKey.Password.Length != 0);
        }

        private void ResetPlannerTestStatus()
        {
            if (plannerTestCancellation != null)
            {
                var pending = plannerTestCancellation;
                plannerTestCancellation = null;
                pending.Cancel();
            }
            if (plannerTestBtn == null || plannerTestResult == null) return;
            plannerTestBtn.IsEnabled = true;
            plannerTestResult.Visibility = Visibility.Collapsed;
            plannerTestResult.Text = "";
            if (HasUnsavedPlannerDraft()) ShowPlannerDraftHint();
        }

        private void PlannerEditorChanged()
        {
            ResetPlannerTestStatus();
            UpdatePlannerDisclosure();
        }

        private void ShowPlannerDraftHint()
        {
            plannerTestResult.Visibility = Visibility.Visible;
            plannerTestResult.Foreground = UiTokens.Get("SemanticFg_Error", "#181816");
            plannerTestResult.Text = T("planner_test_save_first");
        }

        private static string PlannerTestRoute(PlannerSettings candidate)
        {
            if (candidate == null) return "";
            string model = candidate.DisplayModel;
            if (!candidate.IsAgent && !candidate.IsNativeCodex && !candidate.IsDsh && !candidate.IsAcp)
                model += " (" + candidate.Endpoint + ")";
            return I18n.F("model_connection.current", model, I18n.T("model_connection.source_" + candidate.ResolvedSource));
        }

        private async void TestPlannerConnection()
        {
            if (HasUnsavedPlannerDraft()) { ShowPlannerDraftHint(); return; }
            if (plannerTestCancellation != null) return;
            string failure;
            var candidate = PlannerSettings.ResolveEffective(out failure);
            plannerTestResult.Visibility = Visibility.Visible;
            if (candidate == null)
            {
                plannerTestResult.Foreground = UiTokens.Get("SemanticFg_Error", "#181816");
                plannerTestResult.Text = I18n.T(failure ?? "model_connection.connection_failed");
                return;
            }
            var request = new CancellationTokenSource();
            plannerTestCancellation = request;
            plannerTestBtn.IsEnabled = false;
            string testedRoute = PlannerTestRoute(candidate);
            plannerTestResult.Foreground = UiTokens.Get("SemanticFg_Progress", "#181816");
            plannerTestResult.Text = testedRoute + Environment.NewLine + T("planner_testing");
            try
            {
                var res = await TextPlanner.TestConnection(candidate, request.Token);
                if (!ReferenceEquals(plannerTestCancellation, request) || request.IsCancellationRequested || HasUnsavedPlannerDraft()) return;
                string currentFailure;
                var current = PlannerSettings.ResolveEffective(out currentFailure);
                if (!PlannerSettings.SameRoute(candidate, current) || candidate.ResolvedSource != current.ResolvedSource)
                {
                    ResetPlannerTestStatus();
                    return;
                }
                plannerTestResult.Foreground = res.Ok ? UiTokens.Get("SemanticFg_Ok", "#181816") : UiTokens.Get("SemanticFg_Error", "#181816");
                plannerTestResult.Text = testedRoute + Environment.NewLine + I18n.T(res.MessageKey ?? "model_connection.connection_failed");
            }
            catch
            {
                if (!ReferenceEquals(plannerTestCancellation, request) || request.IsCancellationRequested || HasUnsavedPlannerDraft()) return;
                string currentFailure;
                var current = PlannerSettings.ResolveEffective(out currentFailure);
                if (!PlannerSettings.SameRoute(candidate, current) || candidate.ResolvedSource != current.ResolvedSource)
                {
                    ResetPlannerTestStatus();
                    return;
                }
                plannerTestResult.Foreground = UiTokens.Get("SemanticFg_Error", "#181816");
                plannerTestResult.Text = testedRoute + Environment.NewLine + I18n.T("bar.failed");
            }
            finally
            {
                if (ReferenceEquals(plannerTestCancellation, request))
                {
                    plannerTestCancellation = null;
                    plannerTestBtn.IsEnabled = true;
                }
                request.Dispose();
            }
        }

        private void UpdateVoiceRoutePanels()
        {
            int idx = VoiceRoutePlan.FromIndex(voiceRoute.SelectedIndex);
            voiceLocalPanel.Visibility = idx == 1 ? Visibility.Visible : Visibility.Collapsed;
            voiceCloudPanel.Visibility = idx == 2 ? Visibility.Visible : Visibility.Collapsed;
            voiceProviderPanel.Visibility = idx == 3 || idx == 4 ? Visibility.Visible : Visibility.Collapsed;
            UpdateVoiceDisclosure();
            RefreshVoiceLocalStatus();
        }

        private void UpdateVoiceDisclosure()
        {
            int idx = VoiceRoutePlan.FromIndex(voiceRoute.SelectedIndex);
            voiceLangCombo.IsEnabled = idx != 4;
            voiceLangLabel.Text = idx == 4 ? I18n.T("dsh.asr_auto_only") : T("voice_lang_label");
            voiceLangCombo.Visibility = idx == 4 ? Visibility.Collapsed : Visibility.Visible;
            if (idx == 1) voiceDisclosure.Text = I18n.T("bar.voice_privacy_local");
            else if (idx == 2)
            {
                Uri uri;
                string host = Uri.TryCreate(voiceCloudEndpoint.Text.Trim(), UriKind.Absolute, out uri) ? uri.Host : voiceCloudEndpoint.Text.Trim();
                voiceDisclosure.Text = I18n.F("bar.voice_privacy_cloud", host)+" · "+I18n.T(String.IsNullOrEmpty(voiceSettings.AudioConsent)?"bar.voice_consent_missing":"bar.voice_consent_ready");
            }
            else if(idx==3)
            {
                string error;var candidate=VoiceRoutePlan.CurrentCandidate(new VoiceSettings{Configured=true,Route=3},out error);
                voiceProviderSaveBtn.Content=I18n.T("bar.voice_consent_button");
                voiceProviderSaveBtn.IsEnabled=candidate!=null;
                voiceDisclosure.Text=candidate==null?I18n.T("bar.voice_provider_unsupported"):
                    I18n.F("bar.voice_provider_disclosure",candidate.ProviderLabel,candidate.Endpoint)+
                    " · "+I18n.T(voiceSettings.AudioConsent==candidate.Fingerprint?"bar.voice_consent_ready":"bar.voice_consent_missing");
            }
            else if(idx==4)
            {
                string err;var candidate=VoiceRoutePlan.CurrentCandidate(new VoiceSettings{Configured=true,Route=4},out err);
                voiceProviderSaveBtn.Content=I18n.T("dsh.asr_check_consent");
                voiceProviderSaveBtn.IsEnabled=true;
                voiceDisclosure.Text=I18n.T("dsh.asr_hint")+" · "+I18n.T(candidate==null?"dsh.asr_unavailable":voiceSettings.AudioConsent==candidate.Fingerprint?"bar.voice_consent_ready":"bar.voice_consent_missing");
            }
            else voiceDisclosure.Text = I18n.T("bar.voice_unconfigured");
        }

        private string SelectedVoiceLocalModel()
        {
            return VoiceRoutePlan.FromIndex(voiceRoute.SelectedIndex) == 1
                ? Convert.ToString(voiceLocalModel.SelectedItem ?? "tiny") : null;
        }

        private async void RefreshVoiceLocalStatus()
        {
            string model = IsLoaded ? SelectedVoiceLocalModel() : null;
            long view = voiceModelView.Select(model);
            downloadPollTimer.Stop();
            voiceModelStatus.Text = "";
            voiceDownloadBar.Visibility = Visibility.Collapsed;
            if (model == null) return;

            if (model == downloadingVoiceModel)
            {
                voiceDownloadBar.Visibility = Visibility.Visible;
                voiceDownloadBar.Value = activeDownloadPct;
                voiceModelStatus.Text = I18n.F("sidekick.voice_downloading_pct", activeDownloadPct);
                downloadPollTimer.Start();
                return;
            }

            int port;
            string bearer;
            if (!DesktopView.TryReadHubEndpoint(out port, out bearer))
            {
                voiceModelStatus.Text = I18n.T("bar.offline");
                return;
            }
            bool ready = false;
            try
            {
                var st = await VoiceTranscriber.LocalStatus(port, bearer, model, CancellationToken.None);
                ready = st != null && st.ContainsKey("model_ready") && (bool)st["model_ready"];
            }
            catch { }
            if (voiceModelView.IsCurrent(view, model))
                voiceModelStatus.Text = I18n.T(ready ? "bar.voice_model_ready" : "bar.voice_model_missing");
        }

        private async void PollDownloadProgress()
        {
            if (voicePollPending) return;
            string model = downloadingVoiceModel;
            long view = voiceModelView.Generation;
            if (model == null || !voiceModelView.IsCurrent(view, model)) return;
            int port;
            string bearer;
            if (!DesktopView.TryReadHubEndpoint(out port, out bearer)) return;

            voicePollPending = true;
            try
            {
                var st = await VoiceTranscriber.LocalStatus(port, bearer, model, CancellationToken.None);
                if (!voiceModelView.IsCurrent(view, model)) return;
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
            finally { voicePollPending = false; }
        }

        private async void StartVoiceDownload()
        {
            string model = SelectedVoiceLocalModel();
            if (model == null || downloadingVoiceModel != null) return;
            int port;
            string bearer;
            if (!DesktopView.TryReadHubEndpoint(out port, out bearer))
            {
                voiceModelView.Select(model); // Supersede any earlier readiness request.
                voiceModelStatus.Text = I18n.T("bar.offline");
                return;
            }
            downloadingVoiceModel = model;
            voiceLocalModel.IsEnabled = false;
            voiceDownloadBtn.IsEnabled = false;
            activeDownloadPct = 0;
            RefreshVoiceLocalStatus();
            long view = voiceModelView.Generation;
            bool ok = false;
            try
            {
                var res = await VoiceTranscriber.DownloadLocalModel(port, bearer, model, CancellationToken.None);
                ok = res != null && res.ContainsKey("ok") && (bool)res["ok"];
            }
            catch { }
            finally
            {
                downloadingVoiceModel = null;
                voiceLocalModel.IsEnabled = true;
                voiceDownloadBtn.IsEnabled = true;
                downloadPollTimer.Stop();
            }
            if (!ok && voiceModelView.IsCurrent(view, model))
            {
                voiceModelView.Select(model); // Ignore a progress poll still in flight.
                voiceDownloadBar.Visibility = Visibility.Collapsed;
                voiceModelStatus.Text = I18n.T("bar.voice_download_failed");
            }
            else if (IsLoaded)
                RefreshVoiceLocalStatus(); // Re-read readiness for the current route/model, not the completed download.
        }

        private void SaveVoiceFromUi(bool notifyCloudSave)
        {
            int idx=VoiceRoutePlan.FromIndex(voiceRoute.SelectedIndex);
            string langMode=(voiceLangCombo.SelectedIndex>=0&&voiceLangCombo.SelectedIndex<voiceLangCodes.Length)
                ?voiceLangCodes[voiceLangCombo.SelectedIndex]:"follow_ui";
            var previousVoice=voiceSettings??new VoiceSettings();
            // Publish revocation before any consent dialog or disk write. On a
            // write failure the old disk file may still exist, but the current
            // TextBar must not use that old consent or hotkey.
            VoiceSettings.SuspendRuntime();
            voiceSettings=previousVoice.DisabledForSession();
            NotifyAll();UpdateSuiteSummary();
            if(idx<=0)
            {
                bool persisted = VoiceSettings.TrySaveOff(previousVoice, voiceHotkeyToggle.IsChecked == true,
                    true, langMode, out voiceSettings);
                voiceCloudKey.Clear();
                if (!persisted) ShowFeedback(I18n.T("bar.voice_save_not_revoked"), true);
                UpdateVoiceDisclosure();NotifyAll();UpdateSuiteSummary();return;
            }
            var next=new VoiceSettings
            {
                Configured=true,Route=idx,
                LocalModel=Convert.ToString(voiceLocalModel.SelectedItem??"tiny"),
                CloudEndpoint=voiceCloudEndpoint.Text.Trim(),CloudModel=voiceCloudModel.Text.Trim(),
                CloudKey=voiceCloudKey.Password.Trim(),HotkeyEnabled=voiceHotkeyToggle.IsChecked==true,
                HotkeyModifiers=previousVoice.HotkeyModifiers,HotkeyVk=previousVoice.HotkeyVk,
                HotkeyLabel=previousVoice.HotkeyLabel,VoiceStopEnabled=true,
                LanguageMode=langMode
            };
            if(next.Route==2&&next.CloudEndpoint==previousVoice.CloudEndpoint&&next.CloudKey.Length==0)next.CloudKey=previousVoice.CloudKey;
            if(next.Route!=2)next.CloudKey="";
            string reason;var plan=VoiceRoutePlan.CurrentCandidate(next,out reason);
            if(plan!=null&&next.Route!=1)
            {
                if(previousVoice.AudioConsent==plan.Fingerprint)next.AudioConsent=plan.Fingerprint;
                else if(notifyCloudSave&&MessageBox.Show(next.Route==4?I18n.T("dsh.asr_consent"):I18n.F("bar.voice_consent_prompt",plan.Endpoint,plan.ProviderLabel+(String.IsNullOrEmpty(plan.Model)?"":" / "+plan.Model)),
                    I18n.T("bar.voice_consent_button"),MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)==MessageBoxResult.Yes)
                    next.AudioConsent=plan.Fingerprint;
            }
            bool valid=next.Valid();
            VoiceSettings active;
            bool saved=VoiceSettings.TryPersistRuntime(next,v=>{if(valid)v.Save();else v.SaveDraft();},out active);
            voiceSettings=active;
            if(!saved)
            {
                // Do not mask this warning on automatic route edits: old disk
                // state could still be present next restart.
                ShowFeedback(I18n.T("bar.voice_save_not_revoked"),true);
            }
            else if(notifyCloudSave)
            {
                var ready=valid&&(next.Route==1||!String.IsNullOrEmpty(next.AudioConsent));
                ShowFeedback(I18n.T(ready?"bar.voice_consent_ready":valid?"bar.voice_consent_missing":"bar.voice_unconfigured"),!ready);
            }
            if(saved)voiceCloudKey.Clear();
            UpdateVoiceDisclosure();NotifyAll();UpdateSuiteSummary();
        }

        private void SaveAndPreviewSubtitle()
        {
            var next = new SubtitleSettings
            {
                Enabled = subtitleEnableToggle.IsChecked == true,
                FontSize = Math.Round(subtitleFontSlider.Value),
                Opacity = subtitleOpacitySlider.Value,
                Pinned = subtitlePinnedToggle.IsChecked == true,
                AutoFadeSeconds = subtitleFadeSlider.Value,
                StreamingEnabled = subtitleStreamToggle.IsChecked == true,
                Position = subtitleSettings.Position
            };
            try { next.Save(); }
            catch
            {
                LoadSubtitleToUi();
                ShowFeedback(T("save_failed"), true);
                return;
            }
            subtitleSettings = next;
            NotifyAll();
            UpdateSuiteSummary();
            TriggerSubtitlePreview();
        }

        private void TriggerSubtitlePreview()
        {
            if (sidekickSettings.Enabled && SubtitlePreviewRequested != null)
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
                btn.BorderBrush = active ? UiTokens.Get("Accent", "#181816") : UiTokens.Get("Line", "#E9E9E3");
                btn.BorderThickness = new Thickness(active ? 3 : 1);
            }
        }

        private void UpdateGuidePolicyButtons()
        {
            directControlToggle.IsChecked = sidekickSettings.DirectControl;
            directControlToggle.IsEnabled = sidekickSettings.Enabled;
            desktopScope.IsEnabled = sidekickSettings.Enabled;
            desktopScope.SelectedIndex = sidekickSettings.WholeDesktop?(sidekickSettings.DesktopDuration=="always"?2:1):0;
            if(taskMicrophone!=null)taskMicrophone.IsChecked=sidekickSettings.TaskMicrophone;
            if(streamVoice!=null)streamVoice.IsChecked=sidekickSettings.StreamVoice;
        }

        private void UpdateConfirmModeButtons()
        {
            bool inline = sidekickSettings.HighRiskConfirmMode == "subtitle_bar";
            StyleSegment(confirmDialogBtn, !inline);
            StyleSegment(confirmSubtitleBtn, inline);
        }

        private bool SaveAndNotifySidekick(Action<SidekickSettings> edit)
        {
            var next = sidekickSettings.Clone();
            edit(next);
            try { next.Save(); }
            catch
            {
                LoadSidekickToUi();
                ShowFeedback(T("save_failed"), true);
                return false;
            }
            sidekickSettings = next;
            LoadSidekickToUi();
            NotifyAll();
            return true;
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
