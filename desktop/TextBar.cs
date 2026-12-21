using System;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    internal sealed class TextBar : Window
    {
        [DllImport("user32.dll")] private static extern bool SetWindowDisplayAffinity(IntPtr hwnd, uint affinity);
        [DllImport("user32.dll")] private static extern bool GetWindowDisplayAffinity(IntPtr hwnd, out uint affinity);
        [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
        [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y, int w, int h, uint flags);
        [DllImport("user32.dll")] private static extern uint GetDpiForWindow(IntPtr hwnd);
        [DllImport("user32.dll")] private static extern bool RegisterHotKey(IntPtr hwnd, int id, uint modifiers, uint vk);
        [DllImport("user32.dll")] private static extern bool UnregisterHotKey(IntPtr hwnd, int id);
        private const int VoiceHotkeyId = 0x564F;
        private const int WM_HOTKEY = 0x0312;

        internal event Action OpenSidekickSettingsRequested;
        private SidekickSettings sidekickSettings;
        private readonly Border inlineApprovalPanel = new Border
        {
            CornerRadius = new CornerRadius(8),
            BorderThickness = new Thickness(1.5),
            BorderBrush = ColorOf("#D9822B"),
            Background = ColorOf("#FFF6EB"),
            Padding = new Thickness(10, 8, 10, 8),
            Margin = new Thickness(0, 8, 0, 0),
            Visibility = Visibility.Collapsed
        };
        private readonly TextBlock inlineApprovalText = new TextBlock
        {
            TextWrapping = TextWrapping.Wrap,
            FontSize = 12.5,
            FontWeight = FontWeights.SemiBold,
            Foreground = ColorOf("#7A400D"),
            Margin = new Thickness(0, 0, 0, 6)
        };
        private readonly Button inlineApproveBtn = Button("inline_approve");
        private readonly Button inlineDenyBtn = Button("inline_deny");
        private string activeApprovalId = "";
        private TextPlanner activeApprovalSession;
        private bool forceClosing;

        private readonly TextBox instruction = new TextBox { MaxLength = 1200, MinWidth = 180 };
        private readonly TextBlock state = Label("");
        private readonly Border statusPanel = new Border { CornerRadius = new CornerRadius(8),
            BorderThickness = new Thickness(3, 0, 0, 0), Padding = new Thickness(9, 7, 9, 7),
            Margin = new Thickness(0, 9, 0, 0) };
        private readonly Button start = Button("run");
        private readonly Button resumeBtn = Button("resume");
        private readonly Button pause = Button("pause");
        private readonly Button stop = Button("stop");
        private readonly Button settings = Button("settings");
        private readonly Button templatesBtn = Button("templates");
        private readonly Button pinSubtitle = Button("subtitle_pin");
        private readonly Button micBtn = Button("mic");
        private readonly WaveformMeter waveform = new WaveformMeter();
        private VoiceSettings voiceSettings;
        private WaveRecorder recorder;
        private bool voiceBusy;
        private bool hotkeyRegistered;
        private readonly ComboBox voiceRoute = new ComboBox();
        private readonly ComboBox voiceLocalModel = new ComboBox();
        private readonly TextBlock voiceModelStatus = Label("");
        private readonly Button voiceDownloadBtn = Button("voice_download");
        private readonly TextBox voiceCloudEndpoint = new TextBox { MaxLength = 400 };
        private readonly TextBox voiceCloudModel = new TextBox { MaxLength = 120 };
        private readonly PasswordBox voiceCloudKey = new PasswordBox { MaxLength = 1024 };
        private readonly CheckBox voiceHotkeyCheck = new CheckBox { Margin = new Thickness(0, 4, 0, 4) };
        private readonly TextBlock voiceDisclosure = Label("");
        private readonly StackPanel voiceLocalPanel = new StackPanel();
        private readonly StackPanel voiceCloudPanel = new StackPanel();
        private readonly StackPanel main = new StackPanel();
        private readonly WrapPanel clarifyPanel = new WrapPanel { Margin = new Thickness(0, 6, 0, 0), Visibility = Visibility.Collapsed };
        private readonly ConversationContext conversation = new ConversationContext();
        private readonly System.Collections.Generic.List<Json> stepHistory = new System.Collections.Generic.List<Json>();
        private string pendingGoal = "";
        private long targetHwnd;
        private int currentStepIndex;
        private int currentTotalSteps;
        private bool taskPaused;
        private bool taskCompleted;
        private string activeReplayTaskId = "";
        private int replayStepSeq;
        private string lastZoomShot = "";
        private CancellationTokenSource qaCancel;
        private string lastApprovalSignature = "";
        private Json lastView;
        private readonly StackPanel config = new StackPanel();
        private readonly StackPanel detailSection = new StackPanel { Margin = new Thickness(0, 8, 0, 0), Visibility = Visibility.Collapsed };
        private readonly Button detailToggle = Button("detail_expand");
        private readonly Button detailCopy = Button("detail_copy");
        private readonly StackPanel detailBody = new StackPanel { Visibility = Visibility.Collapsed, Margin = new Thickness(0, 5, 0, 0) };
        private readonly TextBox detailText = new TextBox
        {
            IsReadOnly = true, TextWrapping = TextWrapping.Wrap, AcceptsReturn = true,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto, MaxHeight = 160,
            FontSize = 12.5, Padding = new Thickness(8, 6, 8, 6),
            Background = ColorOf("#F3F7F4"), BorderBrush = ColorOf("#C9DAD0"), BorderThickness = new Thickness(1)
        };
        private readonly CheckBox subtitleEnabledCheck = new CheckBox { Margin = new Thickness(0, 8, 0, 4) };
        private readonly CheckBox subtitlePinCheck = new CheckBox { Margin = new Thickness(0, 2, 0, 4) };
        private readonly Slider subtitleFontSlider = new Slider { Minimum = 18, Maximum = 36, TickFrequency = 2, IsSnapToTickEnabled = true, Margin = new Thickness(0, 2, 0, 6) };
        private readonly Slider subtitleOpacitySlider = new Slider { Minimum = 0.45, Maximum = 0.98, TickFrequency = 0.05, Margin = new Thickness(0, 2, 0, 6) };
        private readonly TextBlock subtitleFontValue = Label("");
        private readonly TextBlock subtitleOpacityValue = Label("");
        private SubtitleSettings subtitleSettings;
        private SubtitleOverlay subtitle;
        private GuideOverlay guideOverlay;
        private readonly CheckBox guideConfirmCheck = new CheckBox { IsChecked = true, Margin = new Thickness(0, 4, 0, 4) };
        private readonly StackPanel guideConfirmPanel = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 6, 0, 0), Visibility = Visibility.Collapsed };
        private readonly Button confirmGuideBtn = Button("guide_confirm");
        private readonly Button cancelGuideBtn = Button("guide_cancel");
        private TaskCompletionSource<bool> guideDecision;
        private bool detailExpanded;
        private readonly ComboBox provider = new ComboBox();
        private readonly TextBox endpoint = new TextBox { MaxLength = 400 };
        private readonly TextBox model = new TextBox { MaxLength = 120 };
        private readonly PasswordBox password = new PasswordBox { MaxLength = 1024 };
        private readonly CheckBox pixels = new CheckBox { Content = T("pixels") };
        internal string RuntimeRoot { get; set; }
        private readonly System.Windows.Threading.DispatcherTimer inbox = new System.Windows.Threading.DispatcherTimer();
        private readonly TextBlock modelLabel = Label(T("model"));
        private bool checking;
        private string incoming;
        private string proposal;
        private readonly TextBlock destination = Label("");
        private PlannerSettings saved;
        private TextPlanner session;
        private CancellationTokenSource cancel;
        private Task<Json> stopping;
        private string lastState;
        private bool closing;

        private static string T(string key) { return I18n.T("bar." + key); }
        private static Brush ColorOf(string hex) { return (Brush)new BrushConverter().ConvertFromString(hex); }
        private static TextBlock Label(string text)
        {
            return new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap, FontSize = 13,
                Foreground = ColorOf("#334E45"), VerticalAlignment = VerticalAlignment.Center };
        }
        private static Button Button(string key)
        {
            return new Button { Content = T(key), Padding = new Thickness(11, 6, 11, 6),
                MinHeight = 32, Margin = new Thickness(5, 0, 0, 0), Cursor = Cursors.Hand,
                BorderThickness = new Thickness(0), Background = ColorOf("#E4EDE8"), Foreground = ColorOf("#1A4838") };
        }
        private static StackPanel Row(params UIElement[] children)
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal };
            foreach (var child in children) row.Children.Add(child);
            return row;
        }

        internal TextBar()
        {
            Title = "Open Computer Use · " + T("title");
            Topmost = true;
            WindowStyle = WindowStyle.None;
            ResizeMode = ResizeMode.NoResize;
            SizeToContent = SizeToContent.Height;
            Width = 562;
            FontFamily = new FontFamily("Segoe UI, Microsoft YaHei UI");
            Background = ColorOf("#FBFCF9");
            var panel = new StackPanel { Margin = new Thickness(14, 10, 14, 12) };
            Content = new Border { Child = panel, BorderBrush = ColorOf("#C9DAD0"), BorderThickness = new Thickness(1) };
            var header = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 10) };
            var close = Button("close");
            close.Content = "×";
            close.ToolTip = T("close");
            close.FontSize = 16;
            close.Click += delegate { Close(); };
            var tools = Row(templatesBtn, pinSubtitle, settings, close);
            templatesBtn.Click += delegate { ShowTemplatesMenu(); };
            DockPanel.SetDock(tools, Dock.Right);
            header.Children.Add(tools);
            var grip = Label("⠿   " + Title);
            grip.FontWeight = FontWeights.SemiBold;
            grip.Cursor = Cursors.SizeAll;
            grip.MouseLeftButtonDown += delegate { DragMove(); };
            header.Children.Add(grip);
            panel.Children.Add(header);
            panel.Children.Add(main);
            panel.Children.Add(config);
            var input = new DockPanel();
            resumeBtn.Visibility = Visibility.Collapsed;
            resumeBtn.Background = ColorOf("#195A45");
            resumeBtn.Foreground = Brushes.White;
            var buttons = Row(micBtn, waveform, start, resumeBtn, pause, stop);
            micBtn.Background = ColorOf("#E4EDE8");
            micBtn.Foreground = ColorOf("#1A4838");
            micBtn.ToolTip = T("mic_hint");
            DockPanel.SetDock(buttons, Dock.Right);
            input.Children.Add(buttons);
            instruction.FontSize = 14;
            instruction.Padding = new Thickness(7, 6, 7, 6);
            instruction.VerticalContentAlignment = VerticalAlignment.Center;
            instruction.ToolTip = T("title");
            input.Children.Add(instruction);
            main.Children.Add(input);
            main.Children.Add(clarifyPanel);
            confirmGuideBtn.Background = ColorOf("#195A45");
            confirmGuideBtn.Foreground = Brushes.White;
            confirmGuideBtn.Margin = new Thickness(0, 0, 6, 0);
            confirmGuideBtn.Click += delegate { ResolveGuide(true); };
            cancelGuideBtn.Background = ColorOf("#FBE7DD");
            cancelGuideBtn.Foreground = ColorOf("#902E19");
            cancelGuideBtn.Click += delegate { ResolveGuide(false); };
            guideConfirmPanel.Children.Add(confirmGuideBtn);
            guideConfirmPanel.Children.Add(cancelGuideBtn);
            main.Children.Add(guideConfirmPanel);
            inlineApproveBtn.Background = ColorOf("#C06818");
            inlineApproveBtn.Foreground = Brushes.White;
            inlineApproveBtn.Margin = new Thickness(0, 0, 6, 0);
            inlineApproveBtn.Click += delegate { SendInlineDecision("once"); };
            inlineDenyBtn.Background = ColorOf("#FBE7DD");
            inlineDenyBtn.Foreground = ColorOf("#902E19");
            inlineDenyBtn.Click += delegate { SendInlineDecision("deny"); };
            var inlineStack = new StackPanel();
            inlineStack.Children.Add(inlineApprovalText);
            inlineStack.Children.Add(Row(inlineApproveBtn, inlineDenyBtn));
            inlineApprovalPanel.Child = inlineStack;
            main.Children.Add(inlineApprovalPanel);
            statusPanel.Child = state;
            panel.Children.Add(statusPanel);
            BuildDetailSection();
            panel.Children.Add(detailSection);
            state.Margin = new Thickness(0);
            start.Background = ColorOf("#195A45");
            start.Foreground = Brushes.White;
            stop.Background = ColorOf("#FBE7DD");
            stop.Foreground = ColorOf("#902E19");
            sidekickSettings = SidekickSettings.Read();
            subtitleSettings = SubtitleSettings.Read();
            subtitle = new SubtitleOverlay(subtitleSettings);
            guideOverlay = new GuideOverlay();
            guideOverlay.SetAccentColor(sidekickSettings.GuideColor);
            guideConfirmCheck.IsChecked = !sidekickSettings.GuideAutoExecuteLowRisk;
            subtitle.DetailAvailable += delegate(string fullText) {
                Dispatcher.BeginInvoke(new Action(delegate { SetDetail(fullText, false); }));
            };
            UpdatePinButton();
            pinSubtitle.Click += delegate {
                subtitleSettings.Pinned = !subtitleSettings.Pinned;
                try { subtitleSettings.Save(); } catch { }
                subtitle.ApplySettings(subtitleSettings);
                UpdatePinButton();
            };
            voiceSettings = VoiceSettings.Read();
            recorder = new WaveRecorder();
            recorder.LevelChanged += delegate(double lvl) {
                Dispatcher.BeginInvoke(new Action(delegate { waveform.Push(lvl); }));
            };
            micBtn.PreviewMouseLeftButtonDown += delegate(object sender, MouseButtonEventArgs args) {
                args.Handled = true;
                StartVoiceCapture();
            };
            micBtn.PreviewMouseLeftButtonUp += delegate(object sender, MouseButtonEventArgs args) {
                args.Handled = true;
                StopVoiceCaptureAndTranscribe();
            };
            micBtn.MouseLeave += delegate {
                if (recorder != null && recorder.IsRecording) StopVoiceCaptureAndTranscribe();
            };
            settings.Click += delegate {
                var handler = OpenSidekickSettingsRequested;
                if (handler != null) handler();
                else Configure();
            };
            start.Click += delegate { Begin(false); };
            resumeBtn.Click += delegate { Begin(true); };
            instruction.KeyDown += delegate(object sender, KeyEventArgs args) {
                if (args.Key == Key.Enter) { args.Handled = true; HandleEnterInput(); }
            };
            pause.Click += delegate { Interrupt("pause"); };
            stop.Click += delegate {
                if (cancel != null) Interrupt("stop");
                else if (taskPaused) ResetPausedTask();
                else Dismiss();
            };
            BuildSettings();
            try { saved = PlannerSettings.Read(); }
            catch { saved = new PlannerSettings(); }
            ShowMain();
            inbox.Interval = TimeSpan.FromSeconds(1);
            inbox.Tick += delegate { CheckInbox(); };
            inbox.Start();
            Closed += delegate {
                inbox.Stop();
                UnregisterVoiceHotkey();
                if (recorder != null) { recorder.Dispose(); recorder = null; }
                if (guideOverlay != null) { guideOverlay.ClearGuide(); guideOverlay.Close(); guideOverlay = null; }
                if (subtitle != null) { subtitle.Close(); subtitle = null; }
            };
            SourceInitialized += delegate {
                var handle = new WindowInteropHelper(this).Handle;
                var src = HwndSource.FromHwnd(handle);
                if (src != null) src.AddHook(WndProc);
                if (!SetWindowDisplayAffinity(handle, 0x11) || !Excluded()) {
                    start.IsEnabled = false;
                    SetStatus("excluded");
                }
                RegisterVoiceHotkey();
                Place(handle);
            };
            Closing += delegate(object sender, System.ComponentModel.CancelEventArgs args) {
                if (cancel != null && !forceClosing) {
                    args.Cancel = true;
                    closing = true;
                    Interrupt("stop");
                }
            };
        }

        private bool Excluded()
        {
            uint value;
            return GetWindowDisplayAffinity(new WindowInteropHelper(this).Handle, out value) && value == 0x11;
        }

        private void Place(IntPtr handle)
        {
            var area = System.Windows.Forms.Screen.FromPoint(System.Windows.Forms.Cursor.Position).WorkingArea;
            // Win32 monitor bounds already include the signed virtual desktop offset.
            SetWindowPos(handle, IntPtr.Zero, area.Left + 12, area.Top + 12, 0, 0, 0x15);
            var width = (int)Math.Ceiling(Width * GetDpiForWindow(handle) / 96.0);
            SetWindowPos(handle, IntPtr.Zero, area.Left + Math.Max(0, (area.Width - width) / 2),
                         area.Top + 12, 0, 0, 0x15);
        }

        private void Field(string title, Control field)
        {
            config.Children.Add(Label(title));
            field.Margin = new Thickness(0, 3, 0, 9);
            field.Padding = new Thickness(7, 5, 7, 5);
            config.Children.Add(field);
        }

        private void BuildDetailSection()
        {
            var bar = new DockPanel { LastChildFill = false };
            detailToggle.Margin = new Thickness(0);
            detailToggle.Padding = new Thickness(10, 4, 10, 4);
            detailToggle.MinHeight = 26;
            detailToggle.FontSize = 12;
            detailCopy.Padding = new Thickness(10, 4, 10, 4);
            detailCopy.MinHeight = 26;
            detailCopy.FontSize = 12;
            detailCopy.Click += delegate {
                try {
                    if (!string.IsNullOrEmpty(detailText.Text))
                        Clipboard.SetText(detailText.Text);
                } catch { }
            };
            detailToggle.Click += delegate {
                detailExpanded = !detailExpanded;
                detailBody.Visibility = detailExpanded ? Visibility.Visible : Visibility.Collapsed;
                detailToggle.Content = T(detailExpanded ? "detail_collapse" : "detail_expand");
            };
            DockPanel.SetDock(detailToggle, Dock.Left);
            DockPanel.SetDock(detailCopy, Dock.Right);
            bar.Children.Add(detailToggle);
            bar.Children.Add(detailCopy);
            detailBody.Children.Add(detailText);
            detailSection.Children.Add(bar);
            detailSection.Children.Add(detailBody);
        }

        internal void SetDetail(string text, bool autoExpand)
        {
            if (string.IsNullOrWhiteSpace(text))
            {
                detailText.Text = "";
                detailSection.Visibility = Visibility.Collapsed;
                return;
            }
            detailText.Text = text.Trim();
            detailSection.Visibility = Visibility.Visible;
            if (autoExpand) detailExpanded = true;
            detailBody.Visibility = detailExpanded ? Visibility.Visible : Visibility.Collapsed;
            detailToggle.Content = T(detailExpanded ? "detail_collapse" : "detail_expand");
        }

        private void UpdatePinButton()
        {
            pinSubtitle.Content = subtitleSettings.Pinned ? T("subtitle_pinned") : T("subtitle_pin");
            pinSubtitle.Background = subtitleSettings.Pinned ? ColorOf("#DCEEE5") : ColorOf("#E4EDE8");
        }

        private void BuildSubtitleSettingsUI()
        {
            var header = Label(T("subtitle_title"));
            header.FontWeight = FontWeights.SemiBold;
            header.Margin = new Thickness(0, 10, 0, 2);
            config.Children.Add(header);
            subtitleEnabledCheck.Content = T("subtitle_enable");
            subtitlePinCheck.Content = T("subtitle_pin_option");
            config.Children.Add(subtitleEnabledCheck);
            config.Children.Add(subtitlePinCheck);
            var fontRow = new DockPanel();
            DockPanel.SetDock(subtitleFontValue, Dock.Right);
            fontRow.Children.Add(subtitleFontValue);
            fontRow.Children.Add(Label(T("subtitle_font_size")));
            config.Children.Add(fontRow);
            config.Children.Add(subtitleFontSlider);
            var opacityRow = new DockPanel();
            DockPanel.SetDock(subtitleOpacityValue, Dock.Right);
            opacityRow.Children.Add(subtitleOpacityValue);
            opacityRow.Children.Add(Label(T("subtitle_opacity")));
            config.Children.Add(opacityRow);
            config.Children.Add(subtitleOpacitySlider);
            subtitleFontSlider.ValueChanged += delegate {
                subtitleFontValue.Text = ((int)Math.Round(subtitleFontSlider.Value)) + "px";
            };
            subtitleOpacitySlider.ValueChanged += delegate {
                subtitleOpacityValue.Text = ((int)Math.Round(subtitleOpacitySlider.Value * 100.0)) + "%";
            };
        }

        private void BuildSettings()
        {
            provider.ItemsSource = new[] { "—", "OpenAI", "DeepSeek", "Alibaba Cloud · 百炼", "OpenAI compatible", T("agent") };
            provider.SelectionChanged += delegate {
                if (provider.SelectedIndex < 0) return;
                password.Clear();
                bool local = provider.SelectedIndex == 5;
                endpoint.IsEnabled = password.IsEnabled = !local;
                modelLabel.Text = T(local ? "code" : "model");
                model.Clear();
                pixels.IsChecked = false;
                endpoint.Text = new[] { "", "https://api.openai.com/v1/chat/completions",
                    "https://api.deepseek.com/chat/completions",
                    "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions",
                    "", "" }[provider.SelectedIndex];
                Disclosure();
            };
            endpoint.TextChanged += delegate { password.Clear(); Disclosure(); };
            pixels.Checked += delegate { Disclosure(); };
            pixels.Unchecked += delegate { Disclosure(); };
            Field(T("provider"), provider);
            Field("URL · /chat/completions", endpoint);
            config.Children.Add(modelLabel);
            model.Margin = new Thickness(0, 3, 0, 9);
            model.Padding = new Thickness(7, 5, 7, 5);
            model.TextChanged += delegate { Disclosure(); };
            config.Children.Add(model);
            Field("API key · DPAPI", password);
            config.Children.Add(pixels);
            guideConfirmCheck.Content = T("guide_toggle");
            config.Children.Add(guideConfirmCheck);
            BuildVoiceSettingsUI();
            BuildSubtitleSettingsUI();
            var grants = Button("remember");
            grants.HorizontalAlignment = HorizontalAlignment.Left;
            grants.Margin = new Thickness(0, 7, 0, 0);
            grants.Click += delegate { new GrantsWindow(this, RuntimeRoot).ShowDialog(); };
            config.Children.Add(grants);
            destination.Margin = new Thickness(0, 10, 0, 12);
            config.Children.Add(destination);
            var save = Button("save");
            var back = Button("back");
            var remove = Button("remove");
            save.Click += delegate {
                var next = new PlannerSettings { Provider = provider.SelectedIndex, Endpoint = endpoint.Text.Trim(),
                    Model = model.Text.Trim(), Key = password.Password.Trim(), Pixels = pixels.IsChecked == true };
                if (next.Provider == saved.Provider && next.Endpoint == saved.Endpoint && next.Key.Length == 0)
                    next.Key = saved.Key;
                try {
                    bool same = next.Provider == saved.Provider && next.Endpoint == saved.Endpoint
                        && next.Model == saved.Model && next.Pixels == saved.Pixels && next.Key == saved.Key;
                    if (same) next.PlannerId = saved.PlannerId;
                    if (!next.Valid()) { SetStatus("invalid"); return; }
                    next.Save();
                    saved = next;
                    subtitleSettings.Enabled = subtitleEnabledCheck.IsChecked == true;
                    subtitleSettings.Pinned = subtitlePinCheck.IsChecked == true;
                    subtitleSettings.FontSize = Math.Round(subtitleFontSlider.Value);
                    subtitleSettings.Opacity = subtitleOpacitySlider.Value;
                    subtitleSettings.Save();
                    if (subtitle != null) subtitle.ApplySettings(subtitleSettings);
                    UpdatePinButton();
                    SaveVoiceSettingsFromUI();
                    ShowMain();
                } catch { SetStatus("invalid"); }
            };
            remove.Click += delegate {
                try { PlannerSettings.Clear(); saved = new PlannerSettings(); ShowMain(); }
                catch { SetStatus("invalid"); }
            };
            back.Click += delegate { ShowMain(); };
            config.Children.Add(Row(save, back, remove));
        }

        private void Disclosure()
        {
            string target = provider.SelectedIndex == 5 ? T("agent") + " " + model.Text : endpoint.Text.Trim();
            destination.Text = I18n.F(pixels.IsChecked == true ? "bar.shareImage" : "bar.shareText", target);
            if (provider.SelectedIndex == 5) destination.Text += " " + T("agentNotice");
            SetStatus("configure", T(provider.SelectedIndex == 5 ? "agentHint" : "keyHint"));
        }

        private void Configure()
        {
            main.Visibility = Visibility.Collapsed;
            config.Visibility = Visibility.Visible;
            settings.IsEnabled = false;
            provider.SelectedIndex = saved.Provider;
            endpoint.Text = saved.Endpoint ?? "";
            password.Clear();
            model.Text = saved.Model ?? "";
            pixels.IsChecked = saved.Pixels;
            subtitleEnabledCheck.IsChecked = subtitleSettings.Enabled;
            subtitlePinCheck.IsChecked = subtitleSettings.Pinned;
            subtitleFontSlider.Value = subtitleSettings.FontSize;
            subtitleOpacitySlider.Value = subtitleSettings.Opacity;
            subtitleFontValue.Text = ((int)Math.Round(subtitleSettings.FontSize)) + "px";
            subtitleOpacityValue.Text = ((int)Math.Round(subtitleSettings.Opacity * 100.0)) + "%";
            LoadVoiceSettingsToUI();
            Disclosure();
            Place(new WindowInteropHelper(this).Handle);
        }

        private void SetStatus(string phase, string text = null)
        {
            string background = "#EDF4EF", stroke = "#56866D", foreground = "#244C3A";
            if (phase == "waiting" || phase == "paused" || phase == "pick" || phase == "request"
                || phase == "configure" || phase == "stale" || phase == "busy") {
                background = "#FFF3D9"; stroke = "#C38D38"; foreground = "#694812";
            } else if (phase == "observing" || phase == "planning" || phase == "executing" || phase == "feedback"
                       || phase == "listening" || phase == "transcribing") {
                background = "#E8F1F8"; stroke = "#5488B0"; foreground = "#244F71";
            } else if (phase == "unknown" || phase == "rejected" || phase == "failed" || phase == "offline"
                       || phase == "invalid" || phase == "excluded" || phase == "disconnected"
                       || phase == "unpaired" || phase == "stopped") {
                background = "#FCEDE7"; stroke = "#C36B54"; foreground = "#782F24";
            }
            statusPanel.Background = SystemParameters.HighContrast ? SystemColors.WindowBrush : ColorOf(background);
            statusPanel.BorderBrush = SystemParameters.HighContrast ? SystemColors.WindowTextBrush : ColorOf(stroke);
            state.Foreground = SystemParameters.HighContrast ? SystemColors.WindowTextBrush : ColorOf(foreground);
            state.Text = text ?? T(phase);
        }

        private void ShowMain()
        {
            password.Clear();
            config.Visibility = Visibility.Collapsed;
            main.Visibility = Visibility.Visible;
            settings.IsEnabled = true;
            pause.IsEnabled = stop.IsEnabled = false;
            if (incoming != null) instruction.Clear();
            incoming = null;
            SetStatus(saved.Valid() ? "idle" : "configure", saved.Valid() ? T("idle") + " · " +
                (saved.IsAgent ? T("agent") + " " + saved.Model : new Uri(saved.Endpoint).Host) : T("configure"));
        }

        private async void CheckInbox()
        {
            if (checking || !saved.IsAgent || !IsVisible || cancel != null || config.IsVisible
                || incoming != null || instruction.Text.Length != 0) return;
            var profile = saved;
            checking = true;
            try {
                int port;
                string bearer;
                if (!DesktopView.TryReadHubEndpoint(out port, out bearer)) return;
                var client = new TextPlanner(port, bearer);
                var reply = await client.Call("inbox", CancellationToken.None, new Json { { "code", profile.Model } });
                if (profile != saved || cancel != null || config.IsVisible || instruction.Text.Length != 0) return;
                if ((string)reply["state"] == "unpaired") { SetStatus("unpaired"); return; }
                if ((string)reply["state"] != "request") return;
                incoming = (string)reply["instruction"];
                instruction.Text = incoming;
                SetStatus("request", T("request") + " " + incoming);
                stop.IsEnabled = true;
            } catch { SetStatus("offline"); }
            finally { checking = false; }
        }

        private async void Dismiss()
        {
            instruction.Clear();
            stop.IsEnabled = false;
            SetStatus("stopped");
            if (incoming == null) return;
            try {
                int port;
                string bearer;
                if (DesktopView.TryReadHubEndpoint(out port, out bearer))
                    await new TextPlanner(port, bearer).Call("decline", CancellationToken.None,
                        new Json { { "code", saved.Model } });
            } catch { SetStatus("offline"); }
            finally { incoming = null; }
        }

        private IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == WM_HOTKEY && wParam.ToInt32() == VoiceHotkeyId)
            {
                handled = true;
                if (recorder != null && recorder.IsRecording) StopVoiceCaptureAndTranscribe();
                else StartVoiceCapture();
            }
            return IntPtr.Zero;
        }

        internal void ApplySidekickSettings(SidekickSettings nextSidekick, PlannerSettings nextPlanner, VoiceSettings nextVoice, SubtitleSettings nextSubtitle)
        {
            if (nextSidekick != null)
            {
                sidekickSettings = nextSidekick.Clone();
                guideConfirmCheck.IsChecked = !sidekickSettings.GuideAutoExecuteLowRisk;
                if (guideOverlay != null)
                {
                    guideOverlay.SetAccentColor(sidekickSettings.GuideColor);
                    if (!sidekickSettings.GuideEnabled) guideOverlay.ClearGuide();
                }
            }
            if (nextPlanner != null) saved = nextPlanner;
            if (nextVoice != null)
            {
                voiceSettings = nextVoice;
                RegisterVoiceHotkey();
            }
            if (nextSubtitle != null)
            {
                subtitleSettings = nextSubtitle;
                if (subtitle != null) subtitle.ApplySettings(subtitleSettings);
                UpdatePinButton();
            }
            if (config.Visibility != Visibility.Visible && cancel == null)
                ShowMain();
        }

        internal void RunTemplate(TaskTemplate tpl)
        {
            string errKey;
            if (!SidekickTemplateStore.ValidateTemplate(tpl, out errKey))
            {
                SetStatus("rejected", I18n.T("sidekick." + errKey));
                return;
            }
            if (cancel != null) return;
            instruction.Text = tpl.Prompt;
            Begin(false);
        }

        private void ShowTemplatesMenu()
        {
            var menu = new ContextMenu();
            var items = SidekickTemplateStore.LoadAll(I18n.CurrentLocale);
            for (int i = 0; i < items.Count; i++)
            {
                TaskTemplate tpl = items[i];
                var mi = new MenuItem { Header = tpl.Name };
                mi.Click += delegate { RunTemplate(tpl); };
                menu.Items.Add(mi);
            }
            menu.PlacementTarget = templatesBtn;
            menu.IsOpen = true;
        }

        internal void PreviewSubtitle(string text)
        {
            if (subtitle != null) subtitle.ShowPreview(text);
        }

        internal void ForceStopAllAndClose()
        {
            forceClosing = true;
            try { UnregisterVoiceHotkey(); } catch { }
            try { if (recorder != null && recorder.IsRecording) recorder.StopAndBuildWav(); } catch { }
            try { if (cancel != null) Interrupt("stop"); } catch { }
            try { HideInlineApproval(); } catch { }
            try { if (guideOverlay != null) { guideOverlay.ClearGuide(); guideOverlay.Hide(); } } catch { }
            try { if (subtitle != null) { subtitle.Close(); subtitle = null; } } catch { }
            Close();
        }

        private void HideInlineApproval()
        {
            activeApprovalId = "";
            activeApprovalSession = null;
            inlineApprovalPanel.Visibility = Visibility.Collapsed;
        }

        private async void SendInlineDecision(string decision)
        {
            string aid = activeApprovalId;
            TextPlanner sess = activeApprovalSession;
            inlineApprovalPanel.Visibility = Visibility.Collapsed;
            activeApprovalId = "";
            if (string.IsNullOrEmpty(aid) || sess == null) return;
            try
            {
                await sess.Call("confirm_decision", CancellationToken.None, new Json
                {
                    { "approval_id", aid },
                    { "decision", decision }
                });
            }
            catch { }
        }

        internal bool HotkeyRegistered { get { return hotkeyRegistered; } }

        private void RegisterVoiceHotkey()
        {
            UnregisterVoiceHotkey();
            if (voiceSettings == null || !voiceSettings.HotkeyEnabled || !voiceSettings.Valid()) return;
            var hwnd = new WindowInteropHelper(this).Handle;
            if (hwnd == IntPtr.Zero) return;
            uint mods = voiceSettings.HotkeyModifiers;
            uint vk = voiceSettings.HotkeyVk;
            if (vk == 0)
            {
                mods = VoiceHotkeyHelper.MOD_CONTROL | VoiceHotkeyHelper.MOD_SHIFT;
                vk = 0x20;
            }
            hotkeyRegistered = RegisterHotKey(hwnd, VoiceHotkeyId, mods, vk);
        }

        private void UnregisterVoiceHotkey()
        {
            if (!hotkeyRegistered) return;
            var hwnd = new WindowInteropHelper(this).Handle;
            if (hwnd != IntPtr.Zero) UnregisterHotKey(hwnd, VoiceHotkeyId);
            hotkeyRegistered = false;
        }

        private void BuildVoiceSettingsUI()
        {
            var header = Label(T("voice_title"));
            header.FontWeight = FontWeights.SemiBold;
            header.Margin = new Thickness(0, 10, 0, 2);
            config.Children.Add(header);
            voiceRoute.ItemsSource = new[] { T("voice_route_none"), T("voice_route_local"), T("voice_route_cloud") };
            voiceRoute.Margin = new Thickness(0, 3, 0, 6);
            voiceRoute.Padding = new Thickness(7, 5, 7, 5);
            voiceRoute.SelectionChanged += delegate { UpdateVoiceRoutePanels(); };
            config.Children.Add(voiceRoute);

            voiceLocalModel.ItemsSource = new[] { "tiny", "base", "small" };
            voiceLocalModel.Margin = new Thickness(0, 3, 0, 4);
            voiceLocalModel.SelectionChanged += delegate { RefreshLocalVoiceStatus(); };
            voiceLocalPanel.Children.Add(Label(T("voice_local_model")));
            voiceLocalPanel.Children.Add(voiceLocalModel);
            var statusRow = new DockPanel { Margin = new Thickness(0, 2, 0, 4) };
            voiceDownloadBtn.Margin = new Thickness(6, 0, 0, 0);
            voiceDownloadBtn.Click += async delegate {
                int port;
                string bearer;
                if (!DesktopView.TryReadHubEndpoint(out port, out bearer)) { voiceModelStatus.Text = T("offline"); return; }
                string m = Convert.ToString(voiceLocalModel.SelectedItem ?? "tiny");
                voiceDownloadBtn.IsEnabled = false;
                voiceModelStatus.Text = T("voice_downloading");
                try {
                    var res = await VoiceTranscriber.DownloadLocalModel(port, bearer, m, CancellationToken.None);
                    bool ok = res != null && res.ContainsKey("ok") && (bool)res["ok"];
                    voiceModelStatus.Text = ok ? T("voice_model_ready") : T("voice_download_failed");
                } catch { voiceModelStatus.Text = T("voice_download_failed"); }
                finally { voiceDownloadBtn.IsEnabled = true; }
            };
            DockPanel.SetDock(voiceDownloadBtn, Dock.Right);
            statusRow.Children.Add(voiceDownloadBtn);
            statusRow.Children.Add(voiceModelStatus);
            voiceLocalPanel.Children.Add(statusRow);
            config.Children.Add(voiceLocalPanel);

            voiceCloudPanel.Children.Add(Label("STT URL · /audio/transcriptions"));
            voiceCloudEndpoint.Margin = new Thickness(0, 2, 0, 6);
            voiceCloudEndpoint.Padding = new Thickness(7, 4, 7, 4);
            voiceCloudEndpoint.TextChanged += delegate { UpdateVoiceDisclosure(); };
            voiceCloudPanel.Children.Add(voiceCloudEndpoint);
            voiceCloudPanel.Children.Add(Label(T("model")));
            voiceCloudModel.Margin = new Thickness(0, 2, 0, 6);
            voiceCloudModel.Padding = new Thickness(7, 4, 7, 4);
            voiceCloudPanel.Children.Add(voiceCloudModel);
            voiceCloudPanel.Children.Add(Label("STT API key · DPAPI"));
            voiceCloudKey.Margin = new Thickness(0, 2, 0, 6);
            voiceCloudKey.Padding = new Thickness(7, 4, 7, 4);
            voiceCloudPanel.Children.Add(voiceCloudKey);
            config.Children.Add(voiceCloudPanel);

            voiceHotkeyCheck.Content = T("voice_hotkey");
            config.Children.Add(voiceHotkeyCheck);
            voiceDisclosure.Margin = new Thickness(0, 2, 0, 6);
            voiceDisclosure.FontSize = 12;
            config.Children.Add(voiceDisclosure);
        }

        private void LoadVoiceSettingsToUI()
        {
            voiceRoute.SelectedIndex = voiceSettings.Configured ? voiceSettings.Route : 1;
            voiceLocalModel.SelectedItem = string.IsNullOrEmpty(voiceSettings.LocalModel) ? "tiny" : voiceSettings.LocalModel;
            voiceCloudEndpoint.Text = voiceSettings.CloudEndpoint ?? "https://api.openai.com/v1/audio/transcriptions";
            voiceCloudModel.Text = voiceSettings.CloudModel ?? "whisper-1";
            voiceCloudKey.Clear();
            voiceHotkeyCheck.IsChecked = voiceSettings.HotkeyEnabled;
            UpdateVoiceRoutePanels();
        }

        private void UpdateVoiceRoutePanels()
        {
            int idx = voiceRoute.SelectedIndex;
            voiceLocalPanel.Visibility = idx == 1 ? Visibility.Visible : Visibility.Collapsed;
            voiceCloudPanel.Visibility = idx == 2 ? Visibility.Visible : Visibility.Collapsed;
            UpdateVoiceDisclosure();
            if (idx == 1) RefreshLocalVoiceStatus();
        }

        private void UpdateVoiceDisclosure()
        {
            int idx = voiceRoute.SelectedIndex;
            if (idx == 1) voiceDisclosure.Text = T("voice_privacy_local");
            else if (idx == 2)
            {
                Uri uri;
                string host = Uri.TryCreate(voiceCloudEndpoint.Text.Trim(), UriKind.Absolute, out uri) ? uri.Host : voiceCloudEndpoint.Text.Trim();
                voiceDisclosure.Text = I18n.F("bar.voice_privacy_cloud", host);
            }
            else voiceDisclosure.Text = T("voice_unconfigured");
        }

        private async void RefreshLocalVoiceStatus()
        {
            int port;
            string bearer;
            if (!DesktopView.TryReadHubEndpoint(out port, out bearer)) { voiceModelStatus.Text = T("offline"); return; }
            string m = Convert.ToString(voiceLocalModel.SelectedItem ?? "tiny");
            try {
                var st = await VoiceTranscriber.LocalStatus(port, bearer, m, CancellationToken.None);
                bool ready = st != null && st.ContainsKey("model_ready") && (bool)st["model_ready"];
                voiceModelStatus.Text = ready ? T("voice_model_ready") : T("voice_model_missing");
            } catch { voiceModelStatus.Text = T("voice_model_missing"); }
        }

        private void SaveVoiceSettingsFromUI()
        {
            int idx = voiceRoute.SelectedIndex;
            if (idx <= 0)
            {
                voiceSettings = new VoiceSettings();
                try { VoiceSettings.Clear(); } catch { }
                UnregisterVoiceHotkey();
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
                HotkeyEnabled = voiceHotkeyCheck.IsChecked == true
            };
            if (next.Route == 2 && next.CloudEndpoint == voiceSettings.CloudEndpoint && next.CloudKey.Length == 0)
                next.CloudKey = voiceSettings.CloudKey;
            if (next.Valid())
            {
                try { next.Save(); voiceSettings = next; } catch { }
            }
            RegisterVoiceHotkey();
        }

        private void StartVoiceCapture()
        {
            if (voiceBusy || recorder == null || recorder.IsRecording) return;
            if (voiceSettings == null || !voiceSettings.Valid())
            {
                SetStatus("configure", T("voice_unconfigured"));
                if (subtitle != null) subtitle.ShowMessage(T("voice_unconfigured"), "", false);
                return;
            }
            if (!recorder.Start())
            {
                SetStatus("failed", T("voice_mic_error"));
                return;
            }
            waveform.Reset();
            waveform.Visibility = Visibility.Visible;
            micBtn.Background = ColorOf("#FBE7DD");
            micBtn.Foreground = ColorOf("#902E19");
            SetStatus("listening", StepPrefix() + T("listening"));
            if (subtitle != null && cancel == null) subtitle.ShowMessage("正在聆听…", "", true);
        }

        private async void StopVoiceCaptureAndTranscribe()
        {
            if (recorder == null || !recorder.IsRecording) return;
            byte[] wav = recorder.StopAndBuildWav();
            waveform.Visibility = Visibility.Collapsed;
            micBtn.Background = ColorOf("#E4EDE8");
            micBtn.Foreground = ColorOf("#1A4838");
            if (wav == null || wav.Length < 44) return;
            voiceBusy = true;
            SetStatus("transcribing", StepPrefix() + T("transcribing"));
            try
            {
                string sttLang = VoiceTranscriber.ResolveLanguage(voiceSettings, I18n.CurrentLocale);
                var res = await VoiceTranscriber.Transcribe(voiceSettings, wav, CancellationToken.None, sttLang);
                bool ok = res != null && res.ContainsKey("ok") && (bool)res["ok"];
                if (!ok)
                {
                    string err = (res != null && res.ContainsKey("error")) ? Convert.ToString(res["error"]) : "failed";
                    string msg = err == "model_not_downloaded" ? T("voice_model_missing") : T("voice_stt_failed");
                    SetStatus("failed", msg);
                    if (subtitle != null && cancel == null) subtitle.ShowMessage(msg, "", false);
                    return;
                }
                string text = (res.ContainsKey("text") ? Convert.ToString(res["text"]) : "").Trim();
                if (text.Length == 0)
                {
                    SetStatus(cancel != null ? "executing" : "idle", T("voice_empty"));
                    return;
                }
                // Highest priority when enabled: voice "停" stops immediately in any state.
                if ((voiceSettings == null || voiceSettings.VoiceStopEnabled) && SubtitleSanitizer.IsStopPhrase(text))
                {
                    instruction.Clear();
                    if (cancel != null) Interrupt("stop");
                    else if (taskPaused) ResetPausedTask();
                    else if (subtitle != null) subtitle.ShowStopped();
                    SetStatus("stopped", T("stopped"));
                    return;
                }
                if (cancel != null)
                {
                    // Mid-task voice question: answer via subtitle without stopping the task.
                    AnswerMidTaskQuestion(text);
                    return;
                }
                // Echo recognized text first so the user can edit or cancel before executing.
                instruction.Text = text;
                instruction.Focus();
                instruction.CaretIndex = text.Length;
                SetStatus("idle", T("voice_echo"));
                if (subtitle != null) subtitle.ShowMessage("我听到：「" + text + "」，可修改后执行", "", false);
            }
            catch
            {
                SetStatus("failed", T("voice_stt_failed"));
            }
            finally
            {
                voiceBusy = false;
            }
        }

        private void ClearClarify()
        {
            clarifyPanel.Children.Clear();
            clarifyPanel.Visibility = Visibility.Collapsed;
        }

        private void ShowClarifyOptions(System.Collections.Generic.List<string> options)
        {
            clarifyPanel.Children.Clear();
            if (options == null || options.Count == 0)
            {
                clarifyPanel.Visibility = Visibility.Collapsed;
                return;
            }
            for (int i = 0; i < options.Count; i++)
            {
                string opt = options[i];
                var btn = new Button
                {
                    Content = opt,
                    Padding = new Thickness(10, 5, 10, 5),
                    Margin = new Thickness(0, 0, 6, 4),
                    MinHeight = 28,
                    Cursor = Cursors.Hand,
                    BorderThickness = new Thickness(1),
                    BorderBrush = ColorOf("#B7CFC2"),
                    Background = ColorOf("#F1F7F4"),
                    Foreground = ColorOf("#1A4838")
                };
                btn.Click += delegate
                {
                    ClearClarify();
                    conversation.Add("user", opt);
                    if (string.IsNullOrWhiteSpace(pendingGoal))
                        instruction.Text = opt;
                    else
                        pendingGoal = pendingGoal + "\n用户补充选择：" + opt;
                    Begin(true);
                };
                clarifyPanel.Children.Add(btn);
            }
            clarifyPanel.Visibility = Visibility.Visible;
        }

        private void ResetPausedTask()
        {
            taskPaused = false;
            pendingGoal = "";
            targetHwnd = 0;
            currentStepIndex = 0;
            currentTotalSteps = 0;
            stepHistory.Clear();
            ClearClarify();
            resumeBtn.Visibility = Visibility.Collapsed;
            stop.IsEnabled = false;
            instruction.Clear();
            SetStatus("stopped");
            if (subtitle != null) subtitle.ShowStopped();
        }

        private void HandleEnterInput()
        {
            string text = (instruction.Text ?? "").Trim();
            if (text.Length == 0) return;
            // Highest priority: "停" stops immediately in any state.
            if (SubtitleSanitizer.IsStopPhrase(text))
            {
                instruction.Clear();
                if (cancel != null) Interrupt("stop");
                else if (taskPaused) ResetPausedTask();
                else if (subtitle != null) subtitle.ShowStopped();
                return;
            }
            if (cancel != null)
            {
                // Mid-task question: answer through subtitle without interrupting the task.
                instruction.Clear();
                AnswerMidTaskQuestion(text);
                return;
            }
            Begin(false);
        }

        private async void AnswerMidTaskQuestion(string question)
        {
            if (string.IsNullOrWhiteSpace(question) || !saved.Valid() || saved.IsAgent) return;
            if (qaCancel != null) { try { qaCancel.Cancel(); qaCancel.Dispose(); } catch { } }
            qaCancel = new CancellationTokenSource();
            var token = qaCancel.Token;
            conversation.Add("user", question);
            if (subtitle != null) subtitle.BeginStream("");
            try
            {
                int port;
                string bearer;
                Json peekView = lastView;
                if (DesktopView.TryReadHubEndpoint(out port, out bearer))
                {
                    var peekClient = new TextPlanner(port, bearer);
                    var peekFields = new Json { { "pixels", saved.Pixels } };
                    if (targetHwnd != 0) peekFields["hwnd"] = targetHwnd;
                    var reply = await peekClient.Call("peek", token, peekFields);
                    if (reply != null && reply.ContainsKey("state") && (string)reply["state"] == "peeked" && reply.ContainsKey("view"))
                    {
                        peekView = reply["view"] as Json;
                        lastView = peekView;
                    }
                }
                string full = await TextPlanner.AnswerStream(saved, question, peekView, conversation, delegate(string acc)
                {
                    Dispatcher.BeginInvoke(new Action(delegate
                    {
                        if (subtitle != null) subtitle.UpdateStream(acc);
                        if (acc.Length > 72) SetDetail(acc, true);
                    }));
                }, token);
                if (!token.IsCancellationRequested && !string.IsNullOrWhiteSpace(full))
                {
                    conversation.Add("assistant", full);
                    string detailOut;
                    SubtitleSanitizer.SplitConclusionAndDetail(full, out detailOut, 72);
                    if (detailOut != null) SetDetail(detailOut, true);
                    if (subtitle != null) subtitle.FinishStream(full);
                }
            }
            catch (OperationCanceledException) { }
            catch
            {
                if (!token.IsCancellationRequested && subtitle != null)
                    subtitle.FinishStream("暂时没法回答这个问题，当前任务不受影响。");
            }
        }

        private string StepBadge()
        {
            if (currentStepIndex > 0 && currentTotalSteps >= currentStepIndex)
                return string.Format("{0}/{1}", currentStepIndex, currentTotalSteps);
            if (currentStepIndex > 0)
                return currentStepIndex.ToString();
            return "";
        }

        private string StepPrefix()
        {
            if (currentStepIndex > 0 && currentTotalSteps >= currentStepIndex)
                return I18n.F("bar.step_progress", currentStepIndex, currentTotalSteps) + " · ";
            return "";
        }

        private void Interrupt(string op)
        {
            if (cancel == null || stopping != null) return;
            lastState = op == "pause" ? "paused" : "stopped";
            if (op == "stop")
            {
                taskPaused = false;
                pendingGoal = "";
                ClearClarify();
                ResolveGuide(false);
                HideInlineApproval();
                if (guideOverlay != null) guideOverlay.ClearGuide();
                instruction.Clear();
                if (qaCancel != null) { try { qaCancel.Cancel(); } catch { } }
                if (subtitle != null) subtitle.ShowStopped();
            }
            else if (op == "pause")
            {
                ResolveGuide(false);
                if (guideOverlay != null) guideOverlay.ClearGuide();
                if (subtitle != null) subtitle.ShowMessage("你接管了，我停下", StepBadge(), false);
            }
            stopping = session == null ? Task.FromResult(new Json()) : session.Call(op, CancellationToken.None);
            cancel.Cancel();
        }

        private async Task<long> PickTarget(CancellationToken token)
        {
            SetStatus("pick");
            var self = (uint)System.Diagnostics.Process.GetCurrentProcess().Id;
            for (int i = 0; i < 150; i++) {
                await Task.Delay(100, token);
                IntPtr target = GetForegroundWindow();
                uint pid;
                if (target != IntPtr.Zero && GetWindowThreadProcessId(target, out pid) != 0 && pid != self) {
                    await Task.Delay(350, token);
                    if (target == GetForegroundWindow()) return target.ToInt64();
                }
            }
            throw new TimeoutException();
        }

        private async Task Poll(TextPlanner client, CancellationToken token)
        {
            try {
                while (!token.IsCancellationRequested) {
                    await Task.Delay(300, token);
                    var report = await client.Call("status", token);
                    token.ThrowIfCancellationRequested();
                    string code = (string)report["state"];
                    if (report.ContainsKey("candidate")) proposal = (string)report["candidate"];
                    if (code == "finished" || code == "expired") continue;
                    if (code == "paused" || code == "stale" || code == "disconnected" || code == "stopped") {
                        Interrupt(code == "stopped" ? "stop" : "pause");
                        lastState = code;
                        return;
                    }
                    if (code == "waiting" && report.ContainsKey("approval_prompt"))
                    {
                        var prompt = report["approval_prompt"] as Json;
                        if (prompt != null)
                        {
                            string act = prompt.ContainsKey("action") ? Convert.ToString(prompt["action"]) : "";
                            string tgt = prompt.ContainsKey("target") ? Convert.ToString(prompt["target"]) : "";
                            string aid = prompt.ContainsKey("approval_id") ? Convert.ToString(prompt["approval_id"]) : "";
                            string mode = prompt.ContainsKey("mode") ? Convert.ToString(prompt["mode"]) : "dialog";
                            string sig = act + "|" + tgt + "|" + currentStepIndex + "|" + aid;
                            if (sig != lastApprovalSignature)
                            {
                                lastApprovalSignature = sig;
                                string caption = SubtitleSanitizer.FormatHighRisk(act, tgt, currentStepIndex, currentTotalSteps);
                                if (subtitle != null)
                                    subtitle.ShowMessage(caption, StepBadge(), true);
                                if (mode == "subtitle_bar" && aid.Length > 0)
                                {
                                    activeApprovalId = aid;
                                    activeApprovalSession = client;
                                    inlineApprovalText.Text = caption;
                                    inlineApprovalPanel.Visibility = Visibility.Visible;
                                }
                            }
                        }
                    }
                    else
                    {
                        lastApprovalSignature = "";
                        if (inlineApprovalPanel.Visibility == Visibility.Visible)
                            HideInlineApproval();
                    }
                    SetStatus(code, StepPrefix() + T(code));
                }
            } catch {
                if (!token.IsCancellationRequested) { Interrupt("pause"); lastState = "unknown"; }
            }
        }

        private async void Begin(bool resuming)
        {
            if (cancel != null) return;
            string goal = resuming ? pendingGoal : (instruction.Text ?? "").Trim();
            if (String.IsNullOrWhiteSpace(goal)) return;
            if (!saved.Valid()) { SetStatus("configure"); return; }
            if (!Excluded()) { SetStatus("excluded"); return; }
            if (subtitle != null && subtitleSettings.Enabled && !subtitle.IsCaptureExcluded())
            {
                subtitle.ShowMessage("", "", false);
            }
            ClearClarify();
            if (!resuming)
            {
                pendingGoal = goal;
                stepHistory.Clear();
                currentStepIndex = 0;
                currentTotalSteps = 0;
                targetHwnd = 0;
                conversation.Add("user", goal);
                if (sidekickSettings == null || sidekickSettings.ReplayEnabled)
                {
                    try { SidekickReplayStore.PruneExpired(sidekickSettings != null ? sidekickSettings.LogRetentionDays : 14); } catch { }
                    activeReplayTaskId = SidekickReplayStore.NewTaskId();
                    replayStepSeq = 0;
                    SidekickReplayStore.StartTask(activeReplayTaskId, goal);
                }
                else
                {
                    activeReplayTaskId = "";
                }
            }
            taskPaused = false;
            taskCompleted = false;
            resumeBtn.Visibility = Visibility.Collapsed;
            start.IsEnabled = settings.IsEnabled = false;
            instruction.IsEnabled = true;
            if (!resuming) instruction.Clear();
            pause.IsEnabled = stop.IsEnabled = true;
            polling = null;
            proposal = null;
            incoming = null;
            lastApprovalSignature = "";
            cancel = new CancellationTokenSource();
            lastState = "rejected";
            detail = "";
            await RunMultiStep(goal, resuming, cancel.Token);
            await Finish();
        }

        private Task polling;
        private string detail;
        private string customResultText;

        private void ResolveGuide(bool approved)
        {
            var pending = guideDecision;
            guideDecision = null;
            guideConfirmPanel.Visibility = Visibility.Collapsed;
            if (guideOverlay != null) guideOverlay.ClearGuide();
            if (pending != null) pending.TrySetResult(approved);
        }

        private static int[] FindControlPhysicalRect(Json view, string candidateJson)
        {
            if (view == null || !view.ContainsKey("controls") || string.IsNullOrWhiteSpace(candidateJson)) return null;
            try
            {
                var parsed = new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<Json>(candidateJson);
                if (parsed == null || !parsed.ContainsKey("element_ref")) return null;
                string targetRef = Convert.ToString(parsed["element_ref"]);
                var list = view["controls"] as System.Collections.IList;
                if (list == null) return null;
                for (int i = 0; i < list.Count; i++)
                {
                    var item = list[i] as Json;
                    if (item == null || !item.ContainsKey("element_ref")) continue;
                    if (Convert.ToString(item["element_ref"]) != targetRef) continue;
                    if (!item.ContainsKey("rect")) return null;
                    var rList = item["rect"] as System.Collections.IList;
                    if (rList == null || rList.Count != 4) return null;
                    return new int[] {
                        Convert.ToInt32(rList[0]), Convert.ToInt32(rList[1]),
                        Convert.ToInt32(rList[2]), Convert.ToInt32(rList[3])
                    };
                }
            }
            catch { }
            return null;
        }

        private static int[] ExtractWindowRect(Json view)
        {
            if (view == null || !view.ContainsKey("rect")) return null;
            var rList = view["rect"] as System.Collections.IList;
            if (rList == null || rList.Count != 4) return null;
            try
            {
                return new int[] {
                    Convert.ToInt32(rList[0]), Convert.ToInt32(rList[1]),
                    Convert.ToInt32(rList[2]), Convert.ToInt32(rList[3])
                };
            }
            catch { return null; }
        }

        // Returns "confirm", "cancel", or "stale".
        private async Task<string> WaitForGuideConfirmation(Json view, PlanTurnResult turn, string speak, CancellationToken token)
        {
            if (guideOverlay == null) return "confirm";
            int[] winRect = ExtractWindowRect(view);
            int[] elemRect = FindControlPhysicalRect(view, turn.CandidateJson);
            string label = !string.IsNullOrWhiteSpace(turn.GuideLabel)
                ? (StepBadge().Length > 0 ? StepBadge() + " · " + turn.GuideLabel : turn.GuideLabel)
                : StepPrefix().TrimEnd(' ', '·');
            bool shown = guideOverlay.ShowGuide(
                new IntPtr(targetHwnd), winRect, elemRect, turn.GuideBox, turn.GuideArrowFrom, label, false);
            if (!shown) return "confirm";

            guideDecision = new TaskCompletionSource<bool>();
            guideConfirmPanel.Visibility = Visibility.Visible;
            SetStatus("waiting", StepPrefix() + T("guide_waiting"));
            if (subtitle != null) subtitle.ShowMessage(speak, StepBadge(), true);

            while (!guideDecision.Task.IsCompleted)
            {
                token.ThrowIfCancellationRequested();
                if (guideOverlay.IsTargetMoved() || GetForegroundWindow().ToInt64() != targetHwnd)
                {
                    ResolveGuide(false);
                    if (subtitle != null) subtitle.ShowMessage("画面已变化，标注已失效，重新观察", StepBadge(), false);
                    return "stale";
                }
                await Task.Delay(150, token);
            }
            return guideDecision.Task.Result ? "confirm" : "cancel";
        }

        private bool ShouldConfirmWithGuide(Json view, PlanTurnResult turn)
        {
            if (sidekickSettings != null && !sidekickSettings.GuideEnabled) return false;
            if (sidekickSettings != null && sidekickSettings.GuideAutoExecuteLowRisk) return false;
            if (guideConfirmCheck.IsChecked != true) return false;
            return turn.GuideBox != null || FindControlPhysicalRect(view, turn.CandidateJson) != null;
        }

        private async Task MaybePreviewGuideBriefly(Json view, PlanTurnResult turn, string speak, CancellationToken token)
        {
            if (guideOverlay == null || sidekickSettings == null || !sidekickSettings.GuideEnabled) return;
            if (!sidekickSettings.GuideAutoExecuteLowRisk) return;
            int[] winRect = ExtractWindowRect(view);
            int[] elemRect = FindControlPhysicalRect(view, turn.CandidateJson);
            if (elemRect == null && turn.GuideBox == null) return;
            string label = !string.IsNullOrWhiteSpace(turn.GuideLabel)
                ? (StepBadge().Length > 0 ? StepBadge() + " · " + turn.GuideLabel : turn.GuideLabel)
                : StepPrefix().TrimEnd(' ', '·');
            guideOverlay.SetAccentColor(sidekickSettings.GuideColor);
            if (guideOverlay.ShowGuide(new IntPtr(targetHwnd), winRect, elemRect, turn.GuideBox, turn.GuideArrowFrom, label, false))
            {
                if (subtitle != null) subtitle.ShowMessage(speak, StepBadge(), false);
                try { await Task.Delay(260, token); }
                finally { guideOverlay.ClearGuide(); }
            }
        }

        private static bool CandidateRefExists(Json view, string candidateJson)
        {
            if (string.IsNullOrWhiteSpace(candidateJson)) return false;
            try
            {
                var parsed = new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<Json>(candidateJson);
                if (parsed == null || !parsed.ContainsKey("element_ref")) return true;
                string targetRef = Convert.ToString(parsed["element_ref"]);
                if (view == null || !view.ContainsKey("controls")) return false;
                var list = view["controls"] as System.Collections.IList;
                if (list == null) return false;
                for (int i = 0; i < list.Count; i++)
                {
                    var item = list[i] as Json;
                    if (item != null && item.ContainsKey("element_ref") && Convert.ToString(item["element_ref"]) == targetRef)
                        return true;
                }
                return false;
            }
            catch { return true; }
        }

        private async Task<PlanTurnResult> TryZoomRelocate(
            Json snapshot, string goal, string targetHint, int[] searchRegion, CancellationToken token)
        {
            if (sidekickSettings != null && !sidekickSettings.RelocateOnFail) return null;
            if (saved.IsAgent) return null;
            if (subtitle != null) subtitle.ShowMessage("没找到目标，正在放大局部区域重新定位…", StepBadge(), false);
            var region = (searchRegion != null && searchRegion.Length == 4)
                ? searchRegion
                : new int[] { 200, 200, 800, 800 };
            lastZoomShot = "";
            var zoomReply = await session.Call("zoom_observe", token, new Json { { "region", region } });
            if (zoomReply == null || (string)zoomReply["state"] != "planning") return null;
            lastZoomShot = zoomReply.ContainsKey("replay_zoom_screenshot") ? Convert.ToString(zoomReply["replay_zoom_screenshot"]) : "";
            snapshot["snapshot"] = zoomReply["snapshot"];
            snapshot["view"] = zoomReply["view"];
            var zoomView = zoomReply["view"] as Json;
            var roiArr = region;
            if (zoomReply.ContainsKey("zoom_region") && zoomReply["zoom_region"] is System.Collections.IList)
            {
                var rl = (System.Collections.IList)zoomReply["zoom_region"];
                if (rl.Count == 4)
                    roiArr = new int[] { Convert.ToInt32(rl[0]), Convert.ToInt32(rl[1]), Convert.ToInt32(rl[2]), Convert.ToInt32(rl[3]) };
            }
            return await TextPlanner.RelocateInZoom(saved, goal, targetHint, zoomView, roiArr, token);
        }

        private async Task RunMultiStep(string goal, bool resuming, CancellationToken token)
        {
            customResultText = null;
            try
            {
                int port;
                string bearer;
                if (!DesktopView.TryReadHubEndpoint(out port, out bearer)) { lastState = "offline"; return; }
                if (!resuming || targetHwnd == 0)
                {
                    targetHwnd = await PickTarget(token);
                }
                token.ThrowIfCancellationRequested();
                if (subtitle != null)
                {
                    subtitle.AttachTargetWindow(new IntPtr(targetHwnd));
                    subtitle.ShowMessage(resuming ? "我重新看看这个窗口，继续刚才的任务" : "我先看看这个窗口里有什么", StepBadge(), false);
                }

                int maxSteps = (sidekickSettings != null && sidekickSettings.MaxSteps >= 1) ? sidekickSettings.MaxSteps : 12;
                for (int iteration = 0; iteration < maxSteps; iteration++)
                {
                    token.ThrowIfCancellationRequested();
                    session = new TextPlanner(port, bearer);
                    polling = Poll(session, token);
                    SetStatus("observing", StepPrefix() + T("observing"));
                    var fields = new Json
                    {
                        { "hwnd", targetHwnd },
                        { "pixels", saved.Pixels },
                        { "planner_id", saved.PlannerId },
                        { "takeover_pause", sidekickSettings == null || sidekickSettings.HumanTakeoverPause },
                        { "confirm_mode", sidekickSettings != null ? sidekickSettings.HighRiskConfirmMode : "dialog" }
                    };
                    if (!string.IsNullOrEmpty(activeReplayTaskId))
                    {
                        fields["replay_task_id"] = activeReplayTaskId;
                        fields["replay_step_index"] = replayStepSeq + 1;
                    }
                    if (saved.IsAgent)
                    {
                        fields["code"] = saved.Model;
                        fields["instruction"] = goal;
                    }
                    var snapshot = await session.Call("observe", token, fields);
                    token.ThrowIfCancellationRequested();
                    if ((string)snapshot["state"] != "planning") { lastState = (string)snapshot["state"]; return; }
                    if (!Excluded() || GetForegroundWindow().ToInt64() != targetHwnd) { lastState = "stale"; return; }
                    var view = snapshot["view"] as Json;
                    lastView = view;

                    SetStatus("planning", StepPrefix() + T("planning"));
                    PlanTurnResult turn;
                    if (saved.IsAgent)
                    {
                        proposal = null;
                        while (proposal == null) await Task.Delay(50, token);
                        turn = TextPlanner.ParseTurnResult(proposal);
                    }
                    else
                    {
                        turn = await TextPlanner.PlanNextStep(saved, goal, view, stepHistory, conversation, token);
                    }
                    token.ThrowIfCancellationRequested();

                    if (turn.StepIndex > 0) currentStepIndex = turn.StepIndex;
                    else currentStepIndex = stepHistory.Count + 1;
                    if (turn.TotalSteps > 0) currentTotalSteps = Math.Max(currentTotalSteps, turn.TotalSteps);

                    if (turn.Mode == "answer")
                    {
                        // Pure Q&A: zero desktop actions.
                        await CloseActiveStep();
                        string fullAnswer = !string.IsNullOrWhiteSpace(turn.Detail) ? turn.Detail : turn.Speech;
                        conversation.Add("assistant", fullAnswer);
                        string detailOut;
                        string line = SubtitleSanitizer.SplitConclusionAndDetail(fullAnswer, out detailOut, 72);
                        if (subtitle != null) subtitle.ShowMessage(fullAnswer, "", false);
                        if (detailOut != null) SetDetail(detailOut, true);
                        else if (!string.IsNullOrWhiteSpace(turn.Detail)) SetDetail(turn.Detail, false);
                        lastState = "answered";
                        customResultText = line;
                        taskCompleted = true;
                        return;
                    }

                    if (turn.Mode == "clarify")
                    {
                        await CloseActiveStep();
                        conversation.Add("assistant", turn.Speech);
                        if (subtitle != null) subtitle.ShowMessage(turn.Speech, StepBadge(), true);
                        ShowClarifyOptions(turn.Options);
                        lastState = "clarify";
                        customResultText = turn.Speech;
                        taskPaused = true;
                        return;
                    }

                    if (turn.Mode == "done")
                    {
                        await CloseActiveStep();
                        conversation.Add("assistant", turn.Speech);
                        string evidenceText = BuildEvidenceReport(turn.Evidence);
                        if (!string.IsNullOrWhiteSpace(evidenceText)) SetDetail(evidenceText, true);
                        if (subtitle != null) subtitle.ShowMessage(string.IsNullOrWhiteSpace(turn.Speech) ? "任务已完成" : turn.Speech, StepBadge(), false);
                        lastState = "done";
                        customResultText = (string.IsNullOrWhiteSpace(turn.Speech) ? T("done") : turn.Speech) + detail;
                        taskCompleted = true;
                        return;
                    }

                    bool rescuedThisStep = false;
                    if ((turn.Mode == "locate_failed" || (turn.Mode == "step" && !CandidateRefExists(view, turn.CandidateJson)))
                        && sidekickSettings != null && sidekickSettings.RelocateOnFail && !saved.IsAgent)
                    {
                        string hint = string.IsNullOrWhiteSpace(turn.TargetHint) ? "目标控件" : turn.TargetHint;
                        var relocated = await TryZoomRelocate(snapshot, goal, hint, turn.SearchRegion, token);
                        if (relocated != null && relocated.Mode == "step" && !string.IsNullOrWhiteSpace(relocated.CandidateJson))
                        {
                            turn = relocated;
                            view = snapshot["view"] as Json;
                            lastView = view;
                            rescuedThisStep = true;
                            if (subtitle != null) subtitle.ShowMessage("放大后已重新找到目标", StepBadge(), false);
                        }
                        else
                        {
                            await CloseActiveStep();
                            string notFoundMsg = "放大后还是没找到「" + SubtitleSanitizer.Sanitize(hint, 28) + "」，我先停下来等你指引";
                            if (!string.IsNullOrEmpty(activeReplayTaskId))
                            {
                                replayStepSeq++;
                                SidekickReplayStore.AppendStep(activeReplayTaskId, new ReplayStepEntry
                                {
                                    Step = replayStepSeq,
                                    Subtitle = notFoundMsg,
                                    Action = "",
                                    Status = "定位失败",
                                    Evidence = "放大重定位后仍未找到，未执行点击",
                                    Screenshot = lastZoomShot,
                                    Rescued = true
                                });
                            }
                            if (subtitle != null) subtitle.ShowMessage(notFoundMsg, StepBadge(), true);
                            lastState = "paused";
                            customResultText = notFoundMsg;
                            taskPaused = true;
                            return;
                        }
                    }

                    if (turn.Mode != "step" || string.IsNullOrWhiteSpace(turn.CandidateJson))
                    {
                        await CloseActiveStep();
                        string msg = string.IsNullOrWhiteSpace(turn.Speech) ? "这一步不太确定，我先停下来等你看看" : turn.Speech;
                        if (subtitle != null) subtitle.ShowMessage(msg, StepBadge(), false);
                        lastState = "uncertain";
                        customResultText = msg;
                        taskPaused = true;
                        return;
                    }

                    string speak = string.IsNullOrWhiteSpace(turn.Speech)
                        ? I18n.F("bar.step_progress", currentStepIndex, Math.Max(currentStepIndex, currentTotalSteps)) + "：准备执行"
                        : turn.Speech;
                    if (ShouldConfirmWithGuide(view, turn))
                    {
                        string decision = await WaitForGuideConfirmation(view, turn, speak, token);
                        if (decision == "stale")
                        {
                            await CloseActiveStep();
                            continue;
                        }
                        if (decision != "confirm")
                        {
                            await CloseActiveStep();
                            lastState = "stopped";
                            if (subtitle != null) subtitle.ShowStopped();
                            return;
                        }
                    }
                    else
                    {
                        await MaybePreviewGuideBriefly(view, turn, speak, token);
                        if (subtitle != null) subtitle.ShowMessage(speak, StepBadge(), false);
                    }

                    lastState = "unknown";
                    SetStatus("executing", StepPrefix() + T("executing"));
                    var result = await session.Call("execute", token, new Json {
                        { "snapshot", snapshot["snapshot"] }, { "candidate", turn.CandidateJson }
                    });
                    token.ThrowIfCancellationRequested();
                    string execState = (string)result["state"];
                    if (execState == "locate_failed" && !rescuedThisStep && sidekickSettings != null && sidekickSettings.RelocateOnFail && !saved.IsAgent)
                    {
                        var relocated = await TryZoomRelocate(snapshot, goal, turn.TargetHint, turn.SearchRegion, token);
                        if (relocated != null && relocated.Mode == "step" && !string.IsNullOrWhiteSpace(relocated.CandidateJson))
                        {
                            rescuedThisStep = true;
                            result = await session.Call("execute", token, new Json {
                                { "snapshot", snapshot["snapshot"] }, { "candidate", relocated.CandidateJson }
                            });
                            token.ThrowIfCancellationRequested();
                            execState = (string)result["state"];
                        }
                        else
                        {
                            await CloseActiveStep();
                            string notFoundMsg = "放大后还是没找到目标，我先停下来等你指引";
                            if (!string.IsNullOrEmpty(activeReplayTaskId))
                            {
                                replayStepSeq++;
                                SidekickReplayStore.AppendStep(activeReplayTaskId, new ReplayStepEntry
                                {
                                    Step = replayStepSeq,
                                    Subtitle = notFoundMsg,
                                    Action = "",
                                    Status = "定位失败",
                                    Evidence = "放大重定位后仍未找到，未执行点击",
                                    Screenshot = lastZoomShot,
                                    Rescued = true
                                });
                            }
                            if (subtitle != null) subtitle.ShowMessage(notFoundMsg, StepBadge(), true);
                            lastState = "paused";
                            customResultText = notFoundMsg;
                            taskPaused = true;
                            return;
                        }
                    }
                    await CloseActiveStep();

                    if (execState == "observed")
                    {
                        var ms = result.ContainsKey("ms") ? result["ms"] as Json : null;
                        if (ms != null)
                            detail = I18n.F("bar.times", ms["observe"], ms["plan"], ms["execute"], ms["feedback"]);
                        bool uncertain = result.ContainsKey("uncertain") && result["uncertain"] is bool && (bool)result["uncertain"];
                        bool changed = result.ContainsKey("changed") && result["changed"] is bool && (bool)result["changed"];
                        var ev = result.ContainsKey("evidence") ? result["evidence"] as Json : null;
                        string evSummary = (ev != null && ev.ContainsKey("summary")) ? Convert.ToString(ev["summary"]) : (changed ? "画面有变化" : "未检测到变化");
                        var record = new Json
                        {
                            { "step", currentStepIndex },
                            { "speech", speak },
                            { "candidate", turn.CandidateJson },
                            { "changed", changed },
                            { "uncertain", uncertain },
                            { "rescued", rescuedThisStep },
                            { "status", uncertain ? "待确认" : "已完成" },
                            { "evidence", evSummary }
                        };
                        stepHistory.Add(record);
                        if (!string.IsNullOrEmpty(activeReplayTaskId))
                        {
                            replayStepSeq++;
                            string shotName = result.ContainsKey("replay_screenshot") ? Convert.ToString(result["replay_screenshot"]) : "";
                            SidekickReplayStore.AppendStep(activeReplayTaskId, new ReplayStepEntry
                            {
                                Step = replayStepSeq,
                                Subtitle = speak,
                                Action = turn.CandidateJson,
                                Status = uncertain ? "待确认" : "已完成",
                                Evidence = evSummary,
                                Screenshot = shotName,
                                Rescued = rescuedThisStep
                            });
                        }
                        if (uncertain)
                        {
                            if (subtitle != null) subtitle.ShowMessage("这一步结果不太确定，我重新看看窗口", StepBadge(), false);
                            SetStatus("feedback", StepPrefix() + T("step_uncertain"));
                        }
                        if (saved.IsAgent || (turn.TotalSteps <= 1 && iteration == 0 && !saved.Pixels && stepHistory.Count == 1))
                        {
                            lastState = changed ? "changed" : "unchanged";
                            SetDetail(BuildEvidenceReport(null), false);
                            taskCompleted = true;
                            return;
                        }
                        continue;
                    }
                    else if (execState == "paused" || execState == "stopped" || execState == "stale")
                    {
                        lastState = execState;
                        if (execState == "paused")
                        {
                            taskPaused = true;
                            if (subtitle != null) subtitle.ShowMessage("你接管了，我停下", StepBadge(), false);
                        }
                        else if (execState == "stale")
                        {
                            if (subtitle != null) subtitle.ShowMessage("画面变了，我重新看看", StepBadge(), false);
                            continue;
                        }
                        return;
                    }
                    else
                    {
                        lastState = (result.ContainsKey("unknown") && (bool)result["unknown"]) ? "unknown" : execState;
                        return;
                    }
                }
                lastState = "uncertain";
                customResultText = "已达到最大步数上限，请核对当前窗口。";
                SetDetail(BuildEvidenceReport(null), true);
            }
            catch (TimeoutException) { lastState = "idle"; }
            catch (OperationCanceledException) { }
            catch (Exception) { if (!token.IsCancellationRequested && lastState != "unknown") lastState = "failed"; }
        }

        private async Task CloseActiveStep()
        {
            var activeSession = session;
            var activePoll = polling;
            session = null;
            polling = null;
            if (activeSession != null)
            {
                try { await activeSession.Call("stop", CancellationToken.None); } catch { }
            }
            if (activePoll != null)
            {
                try { await activePoll; } catch { }
            }
        }

        private string BuildEvidenceReport(System.Collections.Generic.List<string> extraEvidence)
        {
            var sb = new System.Text.StringBuilder();
            if (stepHistory.Count > 0)
            {
                sb.AppendLine("步骤记录与后观察依据：");
                for (int i = 0; i < stepHistory.Count; i++)
                {
                    var r = stepHistory[i];
                    sb.AppendFormat("{0}. [{1}] {2} — {3}", r["step"], r["status"], r["speech"], r["evidence"]);
                    sb.AppendLine();
                }
            }
            if (extraEvidence != null && extraEvidence.Count > 0)
            {
                sb.AppendLine("完成依据：");
                for (int i = 0; i < extraEvidence.Count; i++)
                {
                    sb.Append("- ").AppendLine(extraEvidence[i]);
                }
            }
            return sb.ToString().Trim();
        }

        private async Task Finish()
        {
            cancel.Cancel();
            if (polling != null) await polling;
            try {
                if (session != null) {
                    var ack = await (stopping ?? session.Call("stop", CancellationToken.None));
                    if (ack.ContainsKey("unknown") && (bool)ack["unknown"]) detail = " · " + T("unknown");
                }
            } catch { lastState = "unknown"; }
            cancel.Dispose();
            cancel = null;
            session = null;
            stopping = null;
            start.IsEnabled = settings.IsEnabled = instruction.IsEnabled = true;
            pause.IsEnabled = false;
            if (lastState == "paused") taskPaused = true;
            resumeBtn.Visibility = (taskPaused && !string.IsNullOrWhiteSpace(pendingGoal)) ? Visibility.Visible : Visibility.Collapsed;
            stop.IsEnabled = lastState == "paused" || taskPaused;
            if (taskCompleted && saved.IsAgent) instruction.Clear();
            if (taskCompleted)
            {
                pendingGoal = "";
                taskPaused = false;
            }
            if (!string.IsNullOrEmpty(activeReplayTaskId) && !taskPaused)
            {
                SidekickReplayStore.FinishTask(activeReplayTaskId, lastState ?? "finished");
                activeReplayTaskId = "";
            }
            string statusText = customResultText ?? (StepPrefix() + T(lastState) + detail);
            SetStatus(lastState, statusText);
            if (closing) Close();
        }
    }
}
