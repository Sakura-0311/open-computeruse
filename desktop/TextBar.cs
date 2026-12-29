using System;
using System.IO;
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
        [DllImport("user32.dll")] private static extern bool ShowWindow(IntPtr hwnd, int command);
        [DllImport("user32.dll")] private static extern bool ShowWindowAsync(IntPtr hwnd, int command);
        [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);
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
        private readonly VoicePressGate voicePress=new VoicePressGate();
        private IInputElement voicePressOwner;
        private bool voiceQuestionPending;
        private object voiceQuestionTask;
        // Stable across authorized steps and pause/resume, but never shared by distinct goals.
        private object currentTaskIdentity;
        private string checkpointKey, checkpointGoal, imageRevision;
        private static bool HasPrivateText(string goal)
        {
            return System.Text.RegularExpressions.Regex.IsMatch(goal??"",
                @"密码|口令|验证码|密钥|password|passphrase|api[ _-]?key|access[ _-]?token|bearer\s+\S+|sk-[a-z0-9_-]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY",
                System.Text.RegularExpressions.RegexOptions.IgnoreCase);
        }
        private string CheckpointPath(string key)
        {
            return Path.Combine(AppPaths.GetUserDataDir(), "sidekick-checkpoints", key+".bin");
        }
        private void CheckpointFields(Json fields)
        {
            if(String.IsNullOrEmpty(checkpointKey))return;
            fields["checkpoint"]=checkpointKey;
            fields["goal_class"]=checkpointGoal;
        }
        private void ShowInterrupted()
        {
            if(previewOnly || !MasterAllowsWork())return;
            try {
                var folder=Path.GetDirectoryName(CheckpointPath("list"));
                if(!Directory.Exists(folder))return;
                foreach(var path in Directory.GetFiles(folder,"*.bin")){
                    if(File.GetLastWriteTimeUtc(path)<DateTime.UtcNow.AddDays(-7)){ File.Delete(path);continue; }
                    if(new FileInfo(path).Length>8192)continue;
                    var data=System.Security.Cryptography.ProtectedData.Unprotect(File.ReadAllBytes(path),null,System.Security.Cryptography.DataProtectionScope.CurrentUser);
                    var json=new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<Json>(System.Text.Encoding.UTF8.GetString(data));
                    string state=Convert.ToString(json["state"]);
                    string caption=I18n.F("v46.recovery",I18n.T("v46."+Convert.ToString(json["goal"])),json["sent"],json["step"],
                        I18n.T(state=="verified"?"v46.verified":"v46.unknown"));
                    var card=new StackPanel();
                    var title=Label(caption); title.TextWrapping=TextWrapping.Wrap;
                    var dismiss=new Button{Content=I18n.T("v46.clear")};
                    var check=new Button{Content=I18n.T("v46.inspect")};
                    dismiss.Click+=delegate {try{File.Delete(path);main.Children.Remove(card);}catch(IOException){}};
                    check.Click+=delegate {capsule.SetExpanded(true);instruction.Focus(); SetStatus("idle",I18n.T("v46.review"));};
                    card.Children.Add(title);card.Children.Add(Row(check,dismiss));main.Children.Insert(0,card);
                    capsule.SetCaption(caption,false);capsule.SetExpanded(true);
                }
            } catch(Exception){SetStatus("idle",I18n.T("v46.unknown"));}
        }
        private int questionDraftRevision;
        private TextPlanner questionObservedSession;
        private TargetWindowChoice questionObservedPin;
        private readonly StackPanel voiceQuestionPanel = new StackPanel { Visibility = Visibility.Collapsed };
        private readonly TextBlock voiceQuestionHint = Label("");
        private readonly Button voiceQuestionDiscard = Button("voice_discard_question");
        private readonly Button voiceQuestionSubmit=Button("voice_submit_question");
        private CancellationTokenSource voiceOperation;
        private VoiceRoutePlan pinnedVoiceRoute;
        private VoiceCaptureIntent pinnedVoiceIntent;
        private int voiceEpoch;
        private bool voiceProbeInFlight;
        private long nextVoiceProbe;
        private readonly System.Windows.Threading.DispatcherTimer voiceRouteWatch=new System.Windows.Threading.DispatcherTimer();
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
        private TargetWindowChoice selectedTarget;
        private TargetWindowChoice draftForeground,selectionForeground,recentTarget;
        private long draftForegroundTick,recentTargetTick;
        private IntPtr selectionStartForeground;
        private bool allowAutomaticTarget;

        private void RememberForegroundForDraft()
        {
            // Called before the capsule can activate, including the voice hotkey.
            // Never overwrite a fresh real target with our own edit window.
            if(cancel!=null||closing||previewOnly||GetForegroundWindow()==capsuleHwnd)return;
            draftForeground=TargetWindowPicker.CaptureForeground();
            draftForegroundTick=TargetWindowPicker.CaptureTimestamp();
        }

        private int currentStepIndex;
        private int currentTotalSteps;
        private bool taskPaused;
        private bool taskCompleted, pickTimedOut;
        private string activeReplayTaskId = "";
        private int replayStepSeq;
        private string lastZoomShot = "";
        private SidekickAttemptTiming attemptTiming;

        private string staleCause;

        private void CaptureAttemptTiming(Json reply)
        {
            if (reply != null && reply.ContainsKey("stale_cause")) staleCause = reply["stale_cause"] as string;
            if (attemptTiming != null && reply != null && reply.ContainsKey("ms"))
                attemptTiming.Backend(reply["ms"] as Json);
        }

        private void AddAttemptTiming(string key, double elapsed)
        {
            if (attemptTiming != null) attemptTiming.Add(key, elapsed);
        }

        private System.Collections.Generic.Dictionary<string, double> AttemptTimingSnapshot()
        {
            return attemptTiming == null ? new System.Collections.Generic.Dictionary<string, double>() : attemptTiming.Snapshot();
        }

        private void FlushAttemptTiming(string outcome)
        {
            if (attemptTiming == null) return;
            var frame = attemptTiming;
            attemptTiming = null;
            if (!string.IsNullOrEmpty(activeReplayTaskId))
                SidekickReplayStore.AppendAttemptTiming(activeReplayTaskId, outcome, frame.Snapshot(), staleCause);
        }
        private CancellationTokenSource qaCancel;
        private string lastApprovalSignature = "";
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
        private CapsuleSubtitle subtitle;
        private CapsuleSurface capsule;
        private bool draggingCapsule, placementReady;
        private readonly bool previewOnly;
        private System.Drawing.Point capsuleDragStart;
        private MonitorPlacement.RECT capsuleDragBounds;
        private int captionGeneration;
        private int clarifyGeneration;
        private int captureFailure;
        private bool captureRestoring, everDisplayed;
        private int captureRestoreAttempts;
        private readonly System.Windows.Threading.DispatcherTimer captureRestoreRetry = new System.Windows.Threading.DispatcherTimer();
        private readonly CapsuleCapturePolicy capturePolicy = new CapsuleCapturePolicy();
        private IntPtr capsuleHwnd;
        private readonly System.Windows.Threading.DispatcherTimer captureWatch = new System.Windows.Threading.DispatcherTimer();
        private GuideOverlay guideOverlay;
        private readonly StackPanel guideConfirmPanel = new StackPanel { Margin = new Thickness(0, 6, 0, 0), Visibility = Visibility.Collapsed };
        private readonly TextBlock guideActionText = new TextBlock { TextWrapping = TextWrapping.Wrap, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 6) };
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
        private readonly TextBlock secretLabel = Label(I18n.T("model_connection.key"));
        private PlannerSettings plannerEditOriginal;
        private bool checking;
        private string incoming;
        private string incomingRequestId;
        private string incomingPairingCode;
        private int incomingDraftRevision;
        private string proposal;
        private readonly TextBlock destination = Label("");
        private PlannerSettings saved;
        private TextPlanner session;
        private readonly AcpAgentClient.StandbySlot standby = new AcpAgentClient.StandbySlot();

        private void WarmStandby()
        {
            if (previewOnly || closing || !IsVisible || cancel != null || session != null ||
                unconfirmedStop != null || !Excluded() || sidekickSettings == null || !sidekickSettings.Enabled) return;
            string failure;
            standby.Warm(PlannerSettings.ResolveEffective(out failure));
        }
        private TextPlanner unconfirmedStop;
        private bool actionUnknownBeforeStopFailure;
        private bool stopRetryInFlight;
        private bool stopRequired;
        private CancellationTokenSource stepPollCancel;
        private TaskCompletionSource<bool> runCompletion;
        internal event Action StopStateChanged;
        internal bool StopUnconfirmed { get { return unconfirmedStop != null; } }
        internal bool StopPending { get { return unconfirmedStop != null || closing || stopping != null; } }
        internal bool CaptureFailed { get { return Volatile.Read(ref captureFailure) != 0; } }
        private void NotifyStopState() { if (StopStateChanged != null) StopStateChanged(); }
        private void MarkStopUnconfirmed(TextPlanner original)
        {
            if(original == null) return;
            actionUnknownBeforeStopFailure |= lastState == "unknown";
            unconfirmedStop = original;
            lastState = "unknown";
            customResultText = null;
            taskPaused = false;
            pendingGoal = "";
            NotifyStopState();
            SetStatus("unknown");
        }
        private bool decliningIncoming;
        private CancellationTokenSource cancel;
        private readonly SidekickRetirement retirement = new SidekickRetirement();
        private SidekickObserveAdmission observeAdmission;
        private Task<Json> stopping { get { return retirement.Current; } }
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

        internal TextBar():this(false) { }
        internal TextBar(bool preview)
        {
            previewOnly=preview;
            Title = "opencomputeruse · " + T("title");
            Topmost = true;
            WindowStyle = WindowStyle.None;
            ResizeMode = ResizeMode.NoResize;
            SizeToContent = SizeToContent.Height;
            Width = 478;
            UseLayoutRounding=true;
            SnapsToDevicePixels=true;
            TextOptions.SetTextFormattingMode(this,TextFormattingMode.Display);
            TextOptions.SetTextRenderingMode(this,TextRenderingMode.Grayscale);
            AllowsTransparency = true;
            ShowInTaskbar = false;
            ShowActivated = false;
            FontFamily = new FontFamily("Segoe UI, Microsoft YaHei UI");
            Background = Brushes.Transparent;
            capsule = new CapsuleSurface();
            capsule.RenderAllowed=Excluded;
            capsule.ExpandedChanged+=delegate(bool expanded) {
                Width=expanded?680:478;
                Dispatcher.BeginInvoke(new Action(delegate {if(placementReady&&!draggingCapsule)ClampCapsule();}),System.Windows.Threading.DispatcherPriority.Loaded);
            };
            Content = capsule.Root;
            var panel = new StackPanel { Margin = new Thickness(12, 9, 12, 12) };
            var scroller = new ScrollViewer { Content = panel, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled, MaxHeight = 440 };
            capsule.Body.Children.Add(new Border { Child = scroller, Background = ColorOf("#F5F7FA"), CornerRadius = new CornerRadius(15) });
            var history = new ScrollViewer { Content = capsule.History, MaxHeight = 95, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
            capsule.Body.Children.Add(new TextBlock {Text=I18n.T("capsule.history"),Foreground=ColorOf("#9BACBF"),Margin=new Thickness(8,5,8,0),FontSize=11});
            capsule.Body.Children.Add(history);
            capsule.Expand.Click += delegate { capsule.SetExpanded(!capsule.Expanded); };
            capsule.Close.Click += delegate { Close(); };
            capsule.Pause.Click += delegate { if(cancel!=null) Interrupt("pause"); };
            capsule.Stop.Click += async delegate { await StopFromUi(); };
            BindPushToTalk(capsule.Mic);
            capsule.Grip.MouseLeftButtonDown += BeginCapsuleDrag;
            capsule.Grip.MouseMove += MoveCapsuleDrag;
            capsule.Grip.MouseLeftButtonUp += EndCapsuleDrag;
            capsule.Grip.LostMouseCapture += delegate { if(draggingCapsule)FinishCapsuleDrag(); };
            SizeChanged += delegate {if(placementReady&&!draggingCapsule)ClampCapsule();};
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
            grip.MouseLeftButtonDown += BeginCapsuleDrag;
            grip.MouseMove += MoveCapsuleDrag;
            grip.MouseLeftButtonUp += EndCapsuleDrag;
            grip.LostMouseCapture += delegate { if(draggingCapsule)FinishCapsuleDrag(); };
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
            Loaded += delegate { WarmHub(); ShowInterrupted(); };
            instruction.TextChanged += delegate { questionDraftRevision++; RefreshQuestionDraft(); WarmHub(); WarmStandby(); };
            var questionButtons = Row(voiceQuestionSubmit, voiceQuestionDiscard);
            questionButtons.HorizontalAlignment = HorizontalAlignment.Right;
            questionButtons.Margin = new Thickness(0, 5, 0, 5);
            voiceQuestionSubmit.Click+=delegate { if (voiceQuestionPending) HandleEnterInput(); };
            voiceQuestionDiscard.Click += delegate { ClearQuestionDraft(); };
            voiceQuestionPanel.Children.Add(voiceQuestionHint);
            voiceQuestionPanel.Children.Add(questionButtons);
            main.Children.Add(voiceQuestionPanel);
            main.Children.Add(clarifyPanel);
            confirmGuideBtn.Focusable = cancelGuideBtn.Focusable = false;
            confirmGuideBtn.Background = ColorOf("#195A45");
            confirmGuideBtn.Foreground = Brushes.White;
            confirmGuideBtn.Margin = new Thickness(0, 0, 6, 0);
            confirmGuideBtn.Click += delegate { ResolveGuide(true); };
            cancelGuideBtn.Background = ColorOf("#FBE7DD");
            cancelGuideBtn.Foreground = ColorOf("#902E19");
            cancelGuideBtn.Click += delegate { ResolveGuide(false); };
            guideConfirmPanel.Children.Add(guideActionText);
            // Keep the decision near the action buttons, on a separate row so
            // a second click on Start can never be a confirmation.
            foreach (var button in new[] { confirmGuideBtn, cancelGuideBtn })
            {
                button.MinWidth = 104;
                button.MinHeight = 40;
            }
            var guideButtons = Row(confirmGuideBtn, cancelGuideBtn);
            guideButtons.HorizontalAlignment = HorizontalAlignment.Right;
            guideConfirmPanel.Children.Add(guideButtons);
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
            sidekickSettings = previewOnly?new SidekickSettings():SidekickSettings.Read();
            subtitleSettings = SubtitleSettings.Read();
            subtitle = new CapsuleSubtitle(capsule, subtitleSettings, Excluded);
            guideOverlay = new GuideOverlay();
            guideOverlay.SetAccentColor(sidekickSettings.GuideColor);
            subtitle.DetailAvailable += delegate(string fullText) { SetDetail(fullText, false); };
            UpdatePinButton();
            pinSubtitle.Click += delegate {
                subtitleSettings.Pinned = !subtitleSettings.Pinned;
                try { subtitleSettings.Save(); } catch { }
                subtitle.ApplySettings(subtitleSettings);
                UpdatePinButton();
            };
            voiceSettings = previewOnly?new VoiceSettings():VoiceSettings.Read();
            recorder = new WaveRecorder();
            recorder.LevelChanged += delegate(double lvl) {
                Dispatcher.BeginInvoke(new Action(delegate { if(recorder!=null&&recorder.IsRecording&&Excluded()){waveform.Push(lvl);capsule.Wave.Push(lvl);} }));
            };
            BindPushToTalk(micBtn);
            settings.Click += delegate {
                var handler = OpenSidekickSettingsRequested;
                if (handler != null) handler();
                else Configure();
            };
            start.Click += delegate {
                if (SubtitleSanitizer.IsStopPhrase((instruction.Text ?? "").Trim())) HandleEnterInput();
                else Begin(false);
            };
            resumeBtn.Click += delegate { Begin(true); };
            instruction.KeyDown += delegate(object sender, KeyEventArgs args) {
                if (args.Key == Key.Enter) { args.Handled = true; HandleEnterInput(); }
            };
            pause.Click += delegate { Interrupt("pause"); };
            stop.Click += async delegate { await StopFromUi(); };
            BuildSettings();
            try { saved = previewOnly?new PlannerSettings():PlannerSettings.Read(); }
            catch { saved = new PlannerSettings(); }
            ShowMain();
            inbox.Interval = TimeSpan.FromSeconds(1);
            inbox.Tick += delegate { CheckInbox(); };
            voiceRouteWatch.Interval=TimeSpan.FromMilliseconds(200);
            voiceRouteWatch.Tick+=async delegate {
                if(voiceOperation==null){voiceRouteWatch.Stop();return;}
                string failure;var current=VoiceRoutePlan.Resolve(VoiceSettings.Read(),out failure);
                if(!Excluded()||!VoiceRoutePlan.Same(pinnedVoiceRoute,current)){CancelVoiceCapture();if(Excluded())SetStatus("configure",T("voice_route_changed"));return;}
                // The local authorization veto remains synchronous (200 ms). Host
                // capability/route liveness is checked separately while recording.
                // ASR delivery also revalidates live status and authorization itself.
                if(current.Route!=4||recorder==null||!recorder.IsRecording||voiceProbeInFlight||System.Diagnostics.Stopwatch.GetTimestamp()<nextVoiceProbe)return;
                voiceProbeInFlight=true;var active=voiceOperation;int epoch=voiceEpoch;
                nextVoiceProbe=System.Diagnostics.Stopwatch.GetTimestamp()+2*System.Diagnostics.Stopwatch.Frequency;
                try{await VoiceRoutePlan.ProbeCapture(current,active.Token);}
                catch
                {
                    if(ReferenceEquals(voiceOperation,active)&&epoch==voiceEpoch&&recorder!=null&&recorder.IsRecording)
                    {CancelVoiceCapture();if(Excluded())SetStatus("configure",T("voice_route_changed"));}
                }
                finally{voiceProbeInFlight=false;}
            };
            if(!previewOnly) { PlannerSettings.Changed += OnPlannerConfigurationChanged; inbox.Start(); }
            else {capsule.Mic.IsEnabled=false;capsule.Pause.IsEnabled=false;capsule.Stop.IsEnabled=false;capsule.Expand.IsEnabled=false;}
            Closed += delegate {
                standby.Dispose();
                if (taskPaused) FinishReplay(lastState == "unknown" ? "unknown" : "stopped");
                CancelVoiceCapture();
                if (voiceQuestionPending) ClearQuestionDraft();
                if (!previewOnly) PlannerSettings.Changed -= OnPlannerConfigurationChanged;
                captureWatch.Stop();
                captureRestoreRetry.Stop();
                capsuleHwnd=IntPtr.Zero;
                inbox.Stop();
                UnregisterVoiceHotkey();
                StopListener();
                if (recorder != null) { recorder.Dispose(); recorder = null; }
                if (guideOverlay != null) { guideOverlay.ClearGuide(); guideOverlay.Close(); guideOverlay = null; }
                if (subtitle != null) { subtitle.Close(); subtitle = null; }
            };
            SourceInitialized += delegate {
                var handle = new WindowInteropHelper(this).Handle;
                capsuleHwnd=handle;
                // Capture-visible by default, including idle input and target selection.
                // Subscribe to window hooks only after verifying the initial affinity.
                if (!ApplyCapturePolicy(false)) return;
                var src = HwndSource.FromHwnd(handle);
                if (src != null) src.AddHook(WndProc);
                RegisterVoiceHotkey();
                Place(handle);
                ShowMain();
                captureWatch.Interval=TimeSpan.FromMilliseconds(50);
                captureWatch.Tick+=delegate {if(!Excluded())captureWatch.Stop();};
                captureWatch.Start();
                captureRestoreRetry.Interval=TimeSpan.FromMilliseconds(350);
                captureRestoreRetry.Tick+=delegate {
                    captureRestoreRetry.Stop();
                    if(IsVisible && !captureRestoring && !closing && cancel==null && session==null && unconfirmedStop==null && config.Visibility!=Visibility.Visible)RestoreOrdinaryCapture();
                };
            };
            IsVisibleChanged+=delegate {
                if(!IsVisible) { standby.Dispose(); return; }
                Dispatcher.BeginInvoke(new Action(WarmStandby));
                everDisplayed=true;
                if(capsuleHwnd!=IntPtr.Zero&&!Excluded())FailCapture(capsuleHwnd);
                else if(!captureRestoring && !closing && cancel==null && session==null && unconfirmedStop==null && config.Visibility!=Visibility.Visible)
                    Dispatcher.BeginInvoke(new Action(delegate{if(IsVisible)RestoreOrdinaryCapture();}));
            };
            Activated+=delegate {if(!Excluded())FailCapture(capsuleHwnd);};
            Deactivated+=delegate {if(draggingCapsule){FinishCapsuleDrag();Mouse.Capture(null);}};
            Closing += delegate(object sender, System.ComponentModel.CancelEventArgs args) {
                standby.Dispose();
                if(unconfirmedStop!=null){args.Cancel=true;if(!CaptureFailed)capsule.SetExpanded(true);SetStatus("unknown");return;}
                if (cancel != null) {
                    args.Cancel = true;
                    closing = true;
                    Interrupt("stop");
                }
            };
        }

        private uint? ReadCaptureAffinity()
        {
            uint value;
            return capsuleHwnd!=IntPtr.Zero && GetWindowDisplayAffinity(capsuleHwnd,out value) ? (uint?)value : null;
        }

        // Legacy guard name: validate the *expected* capture mode, not always 0x11.
        private bool Excluded()
        {
            if(Volatile.Read(ref captureFailure)!=0 || capsuleHwnd==IntPtr.Zero)return false;
            if(capturePolicy.Validate(ReadCaptureAffinity))return true;
            FailCapture(capsuleHwnd);
            return false;
        }

        private bool ApplyCapturePolicy(bool protect)
        {
            Dispatcher.VerifyAccess();
            if(CaptureFailed || capsuleHwnd==IntPtr.Zero)return false;
            if(capturePolicy.Apply(protect,ReadCaptureAffinity,value=>SetWindowDisplayAffinity(capsuleHwnd,value)))
            {
                captureRestoreRetry.Stop();captureRestoreAttempts=0;
                return true;
            }
            FailCapture(capsuleHwnd);
            return false;
        }

        private bool RestoreOrdinaryCapture()
        {
            // Never reopen capture while a task, its actual backend guard, or a
            // credential editor is still present. Unknown retirement stays protected.
            if(captureRestoring || closing || cancel!=null || session!=null || unconfirmedStop!=null || config.Visibility==Visibility.Visible)return false;
            if(!Excluded())return false;
            if(ReadCaptureAffinity()==CapsuleCapturePolicy.Visible){captureRestoreRetry.Stop();captureRestoreAttempts=0;return true;}
            captureRestoring=true;
            bool visible=IsVisible;
            try
            {
                // Hide the old composed frame first. Clear sensitive content
                // while protection remains active. A previously displayed HWND
                // is made visible only under that protection, then waits for a
                // new WPF frame and DWM flush before switching to WDA_NONE.
                if(visible)Hide();
                HideInlineApproval();
                inlineApprovalText.Text="";
                guideActionText.Text="";
                if(subtitle!=null)subtitle.RetirePrivateCaption();
                UpdateLayout();
                if(visible)
                {
                    if(closing || CaptureFailed)return false;
                    Show();
                    if(!ProtectedRenderBarrier.Wait(this))
                    {
                        // Retry at most twice while safely retired. Never unprotect
                        // an unverified frame; after exhaustion tell the local user.
                        if(!closing && !CaptureFailed && cancel==null && session==null && unconfirmedStop==null && config.Visibility!=Visibility.Visible && IsVisible)
                        {
                            if(captureRestoreAttempts<2){captureRestoreAttempts++;captureRestoreRetry.Stop();captureRestoreRetry.Start();}
                            else {state.Text=T("capture_restore_protected");if(capsule!=null)capsule.SetCaption(state.Text,false);}
                        }
                        return false;
                    }
                }
                else if(everDisplayed)return false; // retry when shown under protection
                // A modal/dispatcher callback could have changed the state while
                // the protected surface was rendering. Never expose a new task.
                if(closing || cancel!=null || session!=null || unconfirmedStop!=null || config.Visibility==Visibility.Visible || CaptureFailed)return false;
                return ApplyCapturePolicy(false);
            }
            finally{captureRestoring=false;}
        }

        private void FailCapture(IntPtr hwnd)
        {
            if(hwnd==IntPtr.Zero)return;
            // Hide synchronously on the owning UI thread before any subsequent
            // paint; cross-thread callers request Win32 hide and queue cleanup.
            // Latch before invoking UI cleanup to prevent recursion via Excluded.
            bool first=Interlocked.Exchange(ref captureFailure,1)==0;
            if(Dispatcher.CheckAccess())ShowWindow(hwnd,0);else ShowWindowAsync(hwnd,0);
            if(!first)return;
            Dispatcher.BeginInvoke(new Action(ClearCaptureFailure),System.Windows.Threading.DispatcherPriority.Send);
        }

        private void ClearCaptureFailure()
        {
            captureWatch.Stop();captureRestoreRetry.Stop();inbox.Stop();captionGeneration++;CancelVoiceCapture();
            if (voiceQuestionPending) ClearQuestionDraft();
            try { Hide(); } catch {}
            // Cancel a genuine outstanding one-shot if one exists, never approve
            // it on loss of capture protection. The normal stop path revokes it.
            var pending=activeApprovalSession;var aid=activeApprovalId;
            HideInlineApproval();
            inlineApprovalText.Text="";
            if(pending!=null&&!String.IsNullOrEmpty(aid)&&pending==session)
            {
                try{var ignored=pending.Call("confirm_decision",CancellationToken.None,new Json{{"approval_id",aid},{"decision","deny"}});}catch{}
            }
            try{if(recorder!=null&&recorder.IsRecording)recorder.StopAndBuildWav();}catch{}
            try{if(qaCancel!=null)qaCancel.Cancel();}catch{}
            try{if(cancel!=null)Interrupt("stop");}catch{}
            try{ResolveGuide(false);}catch{}
            try{if(guideOverlay!=null){guideOverlay.ClearGuide();guideOverlay.Hide();}}catch{}
            instruction.Clear();password.Clear();voiceCloudKey.Clear();
            state.Text="";detailText.Clear();detailSection.Visibility=Visibility.Collapsed;
            destination.Text="";voiceModelStatus.Text="";voiceDisclosure.Text="";
            endpoint.Clear();model.Clear();voiceCloudEndpoint.Clear();voiceCloudModel.Clear();
            pendingGoal="";DiscardIncomingRequest();proposal=null;stepHistory.Clear();conversation.Clear();
            ClearClarify();
            if(subtitle!=null){subtitle.Close();subtitle=null;}
            if(capsule!=null)capsule.ClearSensitive();
            start.IsEnabled=false;resumeBtn.IsEnabled=false;micBtn.IsEnabled=false;
            // Capture failure must hide the sensitive surface, but retaining the
            // original task is mandatory until revocation is acknowledged.
            closing = true;
            NotifyStopState();
            if(cancel==null && unconfirmedStop==null) { try{Close();}catch{} }
            else if(cancel==null) { var ignored = StopFromUi(); }
        }

        private void Place(IntPtr handle)
        {
            if(handle==IntPtr.Zero)return;
            if(placementReady){ClampCapsule();return;}
            var savedPosition=CapsulePlacement.Read();
            var screen=System.Windows.Forms.Screen.FromPoint(System.Windows.Forms.Cursor.Position);
            if(savedPosition!=null)
                foreach(var candidate in System.Windows.Forms.Screen.AllScreens)
                    if(candidate.DeviceName==savedPosition.Screen){screen=candidate;break;}
            var area=screen.WorkingArea;
            SetWindowPos(handle,IntPtr.Zero,area.Left+12,area.Top+12,0,0,0x15);
            double scale=Math.Max(96,GetDpiForWindow(handle))/96.0;
            int width=(int)Math.Ceiling(Width*scale),height=(int)Math.Ceiling(Math.Max(70,ActualHeight)*scale);
            int x=area.Left+(int)Math.Round(Math.Max(0,area.Width-width)*(savedPosition!=null&&screen.DeviceName==savedPosition.Screen?savedPosition.X:.5));
            int y=area.Top+(savedPosition!=null&&screen.DeviceName==savedPosition.Screen?(int)Math.Round(Math.Max(0,area.Height-height)*savedPosition.Y):12);
            SetWindowPos(handle,IntPtr.Zero,x,y,0,0,0x15);placementReady=true;
        }

        private void ClampCapsule()
        {
            var hwnd=new WindowInteropHelper(this).Handle;MonitorPlacement.RECT rect;
            if(hwnd==IntPtr.Zero||!MonitorPlacement.GetWindowRect(hwnd,out rect))return;
            var area=System.Windows.Forms.Screen.FromRectangle(new System.Drawing.Rectangle(rect.Left,rect.Top,rect.Right-rect.Left,rect.Bottom-rect.Top)).WorkingArea;
            int x=Math.Max(area.Left,Math.Min(rect.Left,area.Right-(rect.Right-rect.Left)));
            int y=Math.Max(area.Top,Math.Min(rect.Top,area.Bottom-(rect.Bottom-rect.Top)));
            if(x!=rect.Left||y!=rect.Top)SetWindowPos(hwnd,IntPtr.Zero,x,y,0,0,0x15);
        }

        private void BeginCapsuleDrag(object sender,MouseButtonEventArgs e)
        {
            var hwnd=new WindowInteropHelper(this).Handle;
            if(!MonitorPlacement.GetWindowRect(hwnd,out capsuleDragBounds))return;
            capsuleDragStart=System.Windows.Forms.Cursor.Position;draggingCapsule=Mouse.Capture((IInputElement)sender);e.Handled=draggingCapsule;
        }
        private void MoveCapsuleDrag(object sender,MouseEventArgs e)
        {
            if(!draggingCapsule||e.LeftButton!=MouseButtonState.Pressed)return;
            var cursor=System.Windows.Forms.Cursor.Position;
            SetWindowPos(new WindowInteropHelper(this).Handle,IntPtr.Zero,capsuleDragBounds.Left+cursor.X-capsuleDragStart.X,capsuleDragBounds.Top+cursor.Y-capsuleDragStart.Y,0,0,0x15);
        }
        private void EndCapsuleDrag(object sender,MouseButtonEventArgs e)
        {
            if(!draggingCapsule)return;FinishCapsuleDrag();Mouse.Capture(null);e.Handled=true;
        }
        private void FinishCapsuleDrag()
        {
            draggingCapsule=false;ClampCapsule();MonitorPlacement.RECT rect;
            if(!MonitorPlacement.GetWindowRect(new WindowInteropHelper(this).Handle,out rect))return;
            var screen=System.Windows.Forms.Screen.FromRectangle(new System.Drawing.Rectangle(rect.Left,rect.Top,rect.Right-rect.Left,rect.Bottom-rect.Top));
            var area=screen.WorkingArea;
            new CapsulePlacement{Screen=screen.DeviceName,X=Math.Max(0,Math.Min(1,(rect.Left-area.Left)/(double)Math.Max(1,area.Width-(rect.Right-rect.Left)))),Y=Math.Max(0,Math.Min(1,(rect.Top-area.Top)/(double)Math.Max(1,area.Height-(rect.Bottom-rect.Top))))}.Save();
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
            if(!Excluded())return;
            detailText.Text = CapsuleText.Safe(text, 2000);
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
            provider.ItemsSource = new[] { "—", "OpenAI", "DeepSeek", I18n.T("provider.bailian"), "OpenAI compatible", T("agent") };
            provider.SelectionChanged += delegate {
                if (provider.SelectedIndex < 0) return;
                password.Clear();
                bool local = provider.SelectedIndex == 5;
                bool pinned = provider.SelectedIndex == 0 && plannerEditOriginal != null && (plannerEditOriginal.IsAcp || plannerEditOriginal.IsDsh || plannerEditOriginal.IsNativeCodex);
                endpoint.IsEnabled = !local && !pinned; password.IsEnabled = !pinned; model.IsEnabled = !local && !pinned; pixels.IsEnabled = !pinned;
                modelLabel.Text = T("model"); secretLabel.Text = local ? T("code") : I18n.T("model_connection.key");
                model.Clear();
                pixels.IsChecked = !pinned && (SidekickSettings.Read().ImageAllowed ?? true);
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
            config.Children.Add(secretLabel); password.Margin = new Thickness(0, 3, 0, 9); password.Padding = new Thickness(7, 5, 7, 5); config.Children.Add(password);
            config.Children.Add(pixels);
            BuildVoiceSettingsUI();
            BuildSubtitleSettingsUI();
            var grants = Button("remember");
            grants.HorizontalAlignment = HorizontalAlignment.Left;
            grants.Margin = new Thickness(0, 7, 0, 0);
            grants.Click += delegate { new GrantsWindow(this, RuntimeRoot).ShowDialog(); };
            config.Children.Add(grants);
            destination.Margin = new Thickness(0, 10, 0, 12);
            config.Children.Add(destination);
            config.Children.Add(Label(I18n.T("model_connection.lock_hint")));
            var save = Button("save"); save.Content = I18n.T("model_connection.lock");
            var back = Button("back");
            var remove = Button("remove"); remove.Content = I18n.T("model_connection.unlock");
            save.Click += delegate {
                string failure; var current = PlannerSettings.ResolveEffective(out failure);
                var previous = PlannerSettings.SameRoute(plannerEditOriginal, current) ? current : null;
                var next = provider.SelectedIndex == 0 && previous != null && (previous.IsAcp || previous.IsDsh || previous.IsNativeCodex) ? previous : PlannerSettings.FromEditor(provider.SelectedIndex, endpoint.Text.Trim(), model.Text.Trim(), password.Password.Trim(), pixels.IsChecked == true, previous);
                try {
                    if (!next.Valid()) { SetStatus("invalid"); return; }
                    next.SaveLocked();
                    sidekickSettings=SidekickPage.ConfirmDestination(next,pixels.IsChecked==true);
                    saved = next;
                    subtitleSettings.Enabled = subtitleEnabledCheck.IsChecked == true;
                    subtitleSettings.Pinned = subtitlePinCheck.IsChecked == true;
                    subtitleSettings.FontSize = Math.Round(subtitleFontSlider.Value);
                    subtitleSettings.Opacity = subtitleOpacitySlider.Value;
                    subtitleSettings.Save();
                    if (subtitle != null) subtitle.ApplySettings(subtitleSettings);
                    UpdatePinButton();
                    if(!SaveVoiceSettingsFromUI())return;
                    ShowMain();
                } catch { SetStatus("invalid"); }
            };
            remove.Click += delegate {
                try { PlannerSettings.ClearLocked(); string reason; saved = PlannerSettings.ResolveEffective(out reason) ?? new PlannerSettings(); ShowMain(); }
                catch { SetStatus("invalid"); }
            };
            back.Click += delegate { ShowMain(); };
            config.Children.Add(Row(save, back, remove));
        }

        private void Disclosure()
        {
            string target = provider.SelectedIndex == 5 ? T("agent") : provider.SelectedIndex == 0 && plannerEditOriginal != null && plannerEditOriginal.IsAcp ? plannerEditOriginal.DisplayModel : endpoint.Text.Trim();
            destination.Text = I18n.F(pixels.IsChecked == true ? "bar.shareImage" : "bar.shareText", target);
            if (provider.SelectedIndex == 5) destination.Text += " " + T("agentNotice");
            SetStatus("configure", T(provider.SelectedIndex == 5 ? "agentHint" : "keyHint"));
        }

        private void Configure()
        {
            // Protect the credential/endpoint editor before revealing any fields.
            if(captureRestoring || !Excluded() || !ApplyCapturePolicy(true))return;
            capsule.SetExpanded(true);
            main.Visibility = Visibility.Collapsed;
            config.Visibility = Visibility.Visible;
            settings.IsEnabled = false;
            PlannerSettings edit; try { edit = PlannerSettings.ReadLocked(); } catch { edit = new PlannerSettings(); }
            if (!edit.Valid()) { string reason; edit = PlannerSettings.ResolveEffective(out reason) ?? new PlannerSettings(); }
            plannerEditOriginal = edit;
            provider.ItemsSource = new[] { edit.IsAcp || edit.IsDsh || edit.IsNativeCodex ? edit.DisplayModel : "—", "OpenAI", "DeepSeek", I18n.T("provider.bailian"), "OpenAI compatible", T("agent") };
            provider.SelectedIndex = edit.IsNativeCodex || edit.IsDsh || edit.IsAcp ? 0 : edit.Provider;
            endpoint.Text = edit.Endpoint ?? "";
            password.Clear();
            model.Text = edit.IsAgent || edit.IsNativeCodex || edit.IsDsh || edit.IsAcp ? "" : edit.Model ?? "";
            bool pinnedNative = edit.IsAcp || edit.IsDsh || edit.IsNativeCodex;
            endpoint.IsEnabled = model.IsEnabled = !edit.IsAgent && !pinnedNative; password.IsEnabled = !pinnedNative; pixels.IsEnabled = !pinnedNative;
            secretLabel.Text = edit.IsAgent ? T("code") : I18n.T("model_connection.key");
            pixels.IsChecked = SidekickSettings.Read().ImageAllowed ?? true;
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
            if(!Excluded())return;
            if(unconfirmedStop!=null){phase="unknown";text=I18n.T("capsule.stop_unconfirmed");}
            else if(cancel!=null && cancel.IsCancellationRequested){phase="stopping";text=I18n.T("state.stopping");}
            else if(phase=="unknown")text=T("unknown");
            string background = "#EDF4EF", stroke = "#56866D", foreground = "#244C3A";
            if (phase == "waiting" || phase == "paused" || phase == "stopping" || phase == "pick" || phase == "request"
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
            state.Text = CapsuleText.Safe(text ?? T(phase), 500);
            if(capsule!=null)
            {
                var label=saved==null||!saved.Valid()?"":CapsuleText.Safe(saved.DisplayModel,70);
                capsule.SetPhase(phase,StepBadge(),label,CanPauseTask(),CanStopWork(),state.Text);
                RefreshCapsuleControls();
                if(phase=="pick") capsule.SetCaption(T("pick_caption"),false);
                else if(phase=="stopping") capsule.SetCaption(state.Text,false);
                else if(phase=="unknown"||phase=="rejected"||phase=="unpaired"||phase=="stopped") capsule.SetCaption(state.Text,true);
                if(!previewOnly&&Excluded()&&(phase=="failed"||phase=="offline"||phase=="disconnected"||phase=="excluded"||phase=="configure"))
                    capsule.SetCaption(CapsuleText.Safe(text??T(phase),140),false);
                if(previewOnly){capsule.Mic.IsEnabled=false;capsule.Stop.IsEnabled=false;capsule.Pause.IsEnabled=false;}
            }
        }

        private bool CanPauseTask(){return !previewOnly&&cancel!=null&&stopping==null&&!cancel.IsCancellationRequested;}
        private bool CanStopWork()
        {
            if(previewOnly)return false;
            if(unconfirmedStop!=null)return !stopRetryInFlight;
            bool upgradePause = cancel != null && session != null && retirement.CanUpgrade && !closing && !stopRequired;
            return CanPauseTask()||upgradePause||taskPaused||voiceOperation!=null||(incoming!=null&&!decliningIncoming);
        }
        private void RefreshCapsuleControls()
        {
            if(capsule==null||!Excluded())return;
            RefreshQuestionDraft();
            pause.IsEnabled=capsule.Pause.IsEnabled=CanPauseTask();
            stop.IsEnabled=capsule.Stop.IsEnabled=CanStopWork();
            if(closing||unconfirmedStop!=null){start.IsEnabled=false;resumeBtn.IsEnabled=false;micBtn.IsEnabled=false;capsule.Mic.IsEnabled=false;}
        }

        private void ShowMain()
        {
            password.Clear(); voiceCloudKey.Clear(); plannerEditOriginal = null;
            config.Visibility = Visibility.Collapsed;
            main.Visibility = Visibility.Visible;
            if(capsuleHwnd!=IntPtr.Zero && !closing && cancel==null && session==null && unconfirmedStop==null)
            {
                RestoreOrdinaryCapture();
                if(CaptureFailed)return;
            }
            settings.IsEnabled = true;
            pause.IsEnabled = stop.IsEnabled = false;
            DiscardIncomingRequest();
            if (previewOnly) { SetStatus("idle"); return; }
            RefreshPlannerWhenIdle();
            WarmStandby();
            string failure; var current = PlannerSettings.ResolveEffective(out failure);
            SetStatus(current != null ? "idle" : "configure", current != null ? I18n.F("model_connection.current", current.DisplayModel, I18n.T("model_connection.source_" + current.ResolvedSource)) : I18n.T(failure));
        }

        private void DiscardIncomingRequest()
        {
            if (incoming != null && incomingDraftRevision == questionDraftRevision && String.Equals(instruction.Text, incoming, StringComparison.Ordinal)) instruction.Clear();
            incoming = null;
            incomingRequestId = null;
            incomingPairingCode = null;
        }

        // `saved` is the pinned effective route for a running or paused task.
        private void RefreshPlannerWhenIdle()
        {
            if (cancel != null || taskPaused || unconfirmedStop!=null) return;
            string failure; var current = PlannerSettings.ResolveEffective(out failure);
            if (!PlannerSettings.SameRoute(saved, current))
            {
                if (saved != null && saved.Valid())
                {
                    conversation.Clear(); DiscardIncomingRequest();
                }
                saved = current ?? new PlannerSettings();
            }
        }
        private void OnPlannerConfigurationChanged()
        {
            if (!Dispatcher.CheckAccess()) { Dispatcher.BeginInvoke(new Action(OnPlannerConfigurationChanged)); return; }
            if (previewOnly || closing || capsuleHwnd == IntPtr.Zero || !Excluded()) return;
            string failure; var current = PlannerSettings.ResolveEffective(out failure);
            if (PlannerSettings.SameRoute(saved, current)) return;
            standby.Dispose();
            CancelVoiceCapture();
            RegisterVoiceHotkey();
            if (qaCancel != null) { try { qaCancel.Cancel(); } catch { } }
            if (cancel != null)
            {
                customResultText = I18n.T("model_connection.route_changed");
                Interrupt("stop", true); // revoke active work; never switch suppliers with old observation data
                conversation.Clear();
                return;
            }
            if (taskPaused) ResetPausedTask(true);
            RefreshPlannerWhenIdle();
            if (!config.IsVisible) ShowMain();
        }
        private void EnsurePinnedPlanner(CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            if (!Excluded()) throw new OperationCanceledException();
            string failure; var current = PlannerSettings.ResolveEffective(out failure);
            if(imageRevision!=null){
                var p=SidekickSettings.Read();
                if(p.ImageAllowed!=true || p.ImageRevision!=imageRevision || p.ImageRoute!=saved.PlannerId)
                    throw new OperationCanceledException();
            }
            if (!PlannerSettings.SameRoute(saved, current))
                throw new PlannerConnectionException(failure ?? "model_connection.route_changed");
        }

        private bool MasterAllowsWork()
        {
            return !previewOnly && !closing && sidekickSettings != null && sidekickSettings.Enabled && !captureRestoring;
        }

        private bool CanDisplayIncomingRequest()
        {
            return MasterAllowsWork() && Excluded() && unconfirmedStop==null && saved.IsAgent && IsVisible &&
                cancel == null && !taskPaused && !config.IsVisible && incoming == null && !voiceQuestionPending && instruction.Text.Length == 0;
        }

        private async void CheckInbox()
        {
            if (!MasterAllowsWork() || !Excluded() || unconfirmedStop!=null) return;
            if (cancel == null && !taskPaused && !config.IsVisible && !checking)
            {
                var before = saved;
                RefreshPlannerWhenIdle();
                if (!ReferenceEquals(before, saved) && ((before != null && before.Valid()) || (saved != null && saved.Valid()))) ShowMain();
            }
            if (checking || !CanDisplayIncomingRequest()) return;
            var profile = saved;
            checking = true;
            try {
                var hub = await ProbeHub();
                if (hub == null || !CanDisplayIncomingRequest() || profile != saved) return;
                var client = new TextPlanner(hub.Port, hub.Bearer);
                var reply = await client.Call("inbox", CancellationToken.None, new Json { { "code", profile.Model } });
                string routeFailure; var effective = PlannerSettings.ResolveEffective(out routeFailure);
                if (!CanDisplayIncomingRequest() || !PlannerSettings.SameRoute(profile, effective) || profile != saved) return;
                if ((string)reply["state"] == "unpaired") { SetStatus("unpaired"); return; }
                if ((string)reply["state"] != "request") return;
                object rawId;
                var requestId = reply.TryGetValue("request_id", out rawId) ? rawId as string : null;
                if (String.IsNullOrEmpty(requestId)) { SetStatus("unpaired"); return; }
                incoming = (string)reply["instruction"];
                incomingRequestId = requestId;
                incomingPairingCode = profile.Model;
                instruction.Text = incoming;
                incomingDraftRevision = questionDraftRevision;
                SetStatus("request", T("request") + " " + incoming);
                stop.IsEnabled = true;
            } catch { SetStatus("offline"); }
            finally { checking = false; }
        }

        // Retry only the stop on the exact original task/session; never retry its action.
        private async Task StopFromUi()
        {
            StopListener();
            if(stopRetryInFlight||decliningIncoming)return;
            if(cancel!=null && unconfirmedStop!=null)return; // Finish owns the session until its cleanup settles.
            CancelVoiceCapture();
            if (voiceQuestionPending) ClearQuestionDraft();
            if(unconfirmedStop!=null)
            {
                stopRetryInFlight=true;SetStatus("unknown");
                string confirmedStatus = null;
                try
                {
                    var ack=await unconfirmedStop.Call("stop",CancellationToken.None);
                    if(!SidekickStopReceipt.Valid(ack,false)) throw new InvalidDataException();
                    confirmedStatus = SidekickStopReceipt.ConfirmedRetryStatus(ack, actionUnknownBeforeStopFailure);
                    if (confirmedStatus == null) throw new InvalidDataException();
                    lastState = confirmedStatus;
                    unconfirmedStop=null;
                    actionUnknownBeforeStopFailure=false;
                    stop.IsEnabled=false;
                }
                catch { }
                finally
                {
                    stopRetryInFlight=false;
                    NotifyStopState();
                    if(unconfirmedStop==null && closing && cancel==null) Close();
                    else {
                        if(unconfirmedStop==null)
                        {
                            RestoreOrdinaryCapture();
                            if(Excluded())start.IsEnabled=resumeBtn.IsEnabled=micBtn.IsEnabled=capsule.Mic.IsEnabled=!previewOnly;
                        }
                        SetStatus(confirmedStatus ?? "unknown");
                        if (subtitle != null)
                        {
                            if (confirmedStatus == "stopped") subtitle.ShowStopped();
                            else if (confirmedStatus == "unknown") subtitle.ShowMessage(T("unknown"), StepBadge(), false);
                            else subtitle.ShowMessage(I18n.T("capsule.stop_unconfirmed"), StepBadge(), true);
                        }
                    }
                }
                return;
            }
            if(cancel!=null)Interrupt("stop");
            else if(taskPaused)ResetPausedTask();
            else if(incoming!=null)await Dismiss();
            else {captionGeneration++;SetStatus("stopped");if(subtitle!=null)subtitle.ShowStopped();}
        }

        private async Task Dismiss()
        {
            if(incoming==null||decliningIncoming)return;
            var requestId = incomingRequestId;
            var code = incomingPairingCode;
            if (String.IsNullOrEmpty(requestId) || String.IsNullOrEmpty(code)) { SetStatus("unpaired"); return; }
            int draftRevision = questionDraftRevision;
            decliningIncoming=true;
            SetStatus("stopping", I18n.T("state.stopping"));
            try {
                int port;
                string bearer;
                if (!DesktopView.TryReadHubEndpoint(out port, out bearer))
                {
                    ShowDeclineFailure(requestId, code, draftRevision);
                    return;
                }
                var ack = await new TextPlanner(port, bearer).Call("decline", CancellationToken.None,
                    new Json { { "code", code }, { "request_id", requestId } });
                if (closing || incomingRequestId != requestId || incomingPairingCode != code) return;
                object rawState, rawId;
                var result = ack != null && ack.TryGetValue("state", out rawState) ? rawState as string : null;
                if (result == "declined" && ack.TryGetValue("request_id", out rawId) && (rawId as string) == requestId)
                {
                    DiscardIncomingRequest();
                    captionGeneration++;
                    SetStatus("stopped");
                    if (subtitle != null) subtitle.ShowStopped();
                }
                else if (result == "stale" || result == "unpaired")
                {
                    DiscardIncomingRequest();
                    if (result == "stale") SetStatus("stale", T("request_expired"));
                    else SetStatus("unpaired");
                }
                else ShowDeclineFailure(requestId, code, draftRevision);
            } catch { ShowDeclineFailure(requestId, code, draftRevision); }
            finally { decliningIncoming=false;RefreshCapsuleControls(); }
        }

        private void ShowDeclineFailure(string requestId, string code, int draftRevision)
        {
            if (closing || incoming == null || incomingRequestId != requestId || incomingPairingCode != code) return;
            // A typed stop cleared the command, not the pending request. Restore
            // its visible text only if the user has not edited a different draft.
            if (!voiceQuestionPending && questionDraftRevision == draftRevision && instruction.Text.Length == 0)
            {
                instruction.Text = incoming;
                incomingDraftRevision = questionDraftRevision;
            }
            SetStatus("offline");
        }

        private IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if((msg==0x0021||msg==0x0084||msg==WM_HOTKEY)&&capsuleHwnd!=IntPtr.Zero&&!Excluded())
            {
                handled=true;return new IntPtr(msg==0x0084?-1:msg==0x0021?4:0);
            }
            if(msg==0x0021&&cancel==null)RememberForegroundForDraft();
            if(msg==0x0021 && (capsule==null||!capsule.Expanded||cancel!=null))
            {
                // Only an explicit click into the recognized editable draft may
                // activate input. The ordinary capsule and controls stay non-activating.
                if(voiceQuestionPending&&capsule!=null&&capsule.Expanded&&instruction.IsVisible)
                {
                    try{var pos=System.Windows.Forms.Cursor.Position;var p=instruction.PointFromScreen(new Point(pos.X,pos.Y));
                        if(p.X>=0&&p.Y>=0&&p.X<instruction.ActualWidth&&p.Y<instruction.ActualHeight){handled=true;return new IntPtr(1);}
                    }catch{}
                }
                handled=true;return new IntPtr(3);
            } // MA_NOACTIVATE
            if(msg==0x0084 && capsule!=null&&!draggingCapsule)
            {
                try{
                    long packed=lParam.ToInt64();
                    var point=capsule.Root.PointFromScreen(new Point(unchecked((short)(packed&0xFFFF)),unchecked((short)((packed>>16)&0xFFFF))));
                    double w=capsule.Root.ActualWidth,h=capsule.Root.ActualHeight,r=Math.Min(capsule.Root.CornerRadius.TopLeft,Math.Min(w,h)/2);
                    double dx=Math.Max(0,Math.Max(r-point.X,point.X-(w-r))),dy=Math.Max(0,Math.Max(r-point.Y,point.Y-(h-r)));
                    if(point.X<0||point.Y<0||point.X>w||point.Y>h||dx*dx+dy*dy>r*r){handled=true;return new IntPtr(-1);} // HTTRANSPARENT
                }catch{}
            }
            if (msg == 0x02E0) // WM_DPICHANGED
            {
                if (lParam != IntPtr.Zero)
                {
                    try
                    {
                        var suggested = (MonitorPlacement.RECT)Marshal.PtrToStructure(lParam, typeof(MonitorPlacement.RECT));
                        SetWindowPos(hwnd, IntPtr.Zero, suggested.Left, suggested.Top,
                            Math.Max(1, suggested.Right - suggested.Left),
                            Math.Max(1, suggested.Bottom - suggested.Top),
                            0x0014); // SWP_NOZORDER | SWP_NOACTIVATE
                        ClampCapsule();
                    }
                    catch { }
                }
                handled = true;
                return IntPtr.Zero;
            }
            if (msg == WM_HOTKEY && wParam.ToInt32() == VoiceHotkeyId)
            {
                handled = true;
                if (recorder != null && recorder.IsRecording) StopVoiceCaptureAndTranscribe();
                else if(voiceOperation!=null)CancelVoiceCapture();
                else {RememberForegroundForDraft();StartVoiceCapture();}
            }
            return IntPtr.Zero;
        }

        internal void ApplyLanguage()
        {
            try
            {
                if (capsule != null) capsule.ApplyLanguage();
                start.Content = T("run");
                resumeBtn.Content = T("resume");
                pause.Content = T("pause");
                stop.Content = T("stop");
                settings.Content = T("settings");
                templatesBtn.Content = T("templates");
                micBtn.Content = T("mic");
                voiceQuestionDiscard.Content = T("voice_discard_question");
                voiceQuestionSubmit.Content = T("voice_submit_question");
                UpdatePinButton();
                int idx = provider.SelectedIndex;
                string first = (plannerEditOriginal != null && (plannerEditOriginal.IsAcp || plannerEditOriginal.IsDsh || plannerEditOriginal.IsNativeCodex))
                    ? plannerEditOriginal.DisplayModel : "—";
                provider.ItemsSource = new[] { first, "OpenAI", "DeepSeek", I18n.T("provider.bailian"), "OpenAI compatible", T("agent") };
                if (idx >= 0 && idx < 6) provider.SelectedIndex = idx;
                modelLabel.Text = T("model");
                secretLabel.Text = (idx == 5) ? T("code") : I18n.T("model_connection.key");
                RefreshQuestionDraft();
                RefreshCapsuleControls();
            }
            catch { }
        }

        internal void ApplySidekickSettings(SidekickSettings nextSidekick, PlannerSettings nextPlanner, VoiceSettings nextVoice, SubtitleSettings nextSubtitle)
        {
            if(capsuleHwnd!=IntPtr.Zero&&!Excluded())return;
            if (nextSidekick != null)
            {
                if (cancel != null && sidekickSettings != null &&
                    (nextSidekick.DirectRevision != sidekickSettings.DirectRevision ||
                     nextSidekick.DirectControl != sidekickSettings.DirectControl))
                    Interrupt("stop");
                if(!nextSidekick.Enabled || !nextSidekick.TaskMicrophone){
                    if(taskSpeech!=null && cancel!=null)Interrupt("pause");
                    StopListener();
                }
                if(!nextSidekick.StreamVoice && draftSpeech!=null)CancelVoiceCapture();
                sidekickSettings = nextSidekick.Clone();
                if (!sidekickSettings.Enabled) standby.Dispose();
                if(!sidekickSettings.Enabled)
                {
                    CancelVoiceCapture();
                    if (voiceQuestionPending) ClearQuestionDraft();
                }
                if (guideOverlay != null)
                {
                    guideOverlay.SetAccentColor(sidekickSettings.GuideColor);
                    if (!sidekickSettings.GuideEnabled) guideOverlay.ClearGuide();
                }
            }
            if (nextPlanner != null) OnPlannerConfigurationChanged();
            if (nextVoice != null)
            {
                CancelVoiceCapture();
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
            if (!MasterAllowsWork()) return;
            // A template is a separate local action, not a decision on the
            // displayed agent request. Let the user accept or decline it first.
            if (incoming != null)
            {
                SetStatus("request", T("request"));
                return;
            }
            string errKey;
            if (!SidekickTemplateStore.ValidateTemplate(tpl, out errKey))
            {
                SetStatus("rejected", I18n.T("sidekick." + errKey));
                return;
            }
            if (cancel != null || closing || unconfirmedStop != null) return;
            if (voiceQuestionPending) { RefreshQuestionDraft(); return; }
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

        internal async Task<bool> ForceStopAllAndClose()
        {
            closing = true;
            NotifyStopState();
            CancelVoiceCapture();captionGeneration++;
            if (voiceQuestionPending) ClearQuestionDraft();
            try { UnregisterVoiceHotkey(); } catch { }
            try { if (recorder != null && recorder.IsRecording) recorder.StopAndBuildWav(); } catch { }
            try { if (qaCancel != null) qaCancel.Cancel(); } catch { }
            try { HideInlineApproval(); } catch { }
            try { if (guideOverlay != null) { guideOverlay.ClearGuide(); guideOverlay.Hide(); } } catch { }
            try { if (subtitle != null) { subtitle.Close(); subtitle = null; } } catch { }
            if (cancel != null)
            {
                Interrupt("stop");
                var completion = runCompletion;
                if(completion != null) await completion.Task;
                return cancel == null && unconfirmedStop == null;
            }
            if (unconfirmedStop != null)
            {
                await StopFromUi();
                return unconfirmedStop == null && !stopRetryInFlight;
            }
            Close();
            return true;
        }

        private void HideInlineApproval()
        {
            activeApprovalId = "";
            activeApprovalSession = null;
            inlineApprovalPanel.Visibility = Visibility.Collapsed;
            inlineApprovalText.Text = "";
        }

        private async void SendInlineDecision(string decision)
        {
            string aid = activeApprovalId;
            TextPlanner sess = activeApprovalSession;
            inlineApprovalPanel.Visibility = Visibility.Collapsed;
            activeApprovalId = "";
            activeApprovalSession = null;
            if (string.IsNullOrEmpty(aid) || sess == null || sess != session || cancel == null || cancel.IsCancellationRequested || !Excluded() || (decision != "once" && decision != "deny")) return;
            try
            {
                var decisionToken = cancel.Token;
                EnsurePinnedPlanner(decisionToken);
                await sess.Call("confirm_decision", decisionToken, new Json
                {
                    { "approval_id", aid },
                    { "decision", decision }
                });
                EnsurePinnedPlanner(decisionToken);
            }
            catch { }
        }

        internal bool HotkeyRegistered { get { return hotkeyRegistered; } }

        private void RegisterVoiceHotkey()
        {
            UnregisterVoiceHotkey();
            string voiceError;
            if (previewOnly || voiceSettings == null || !voiceSettings.HotkeyEnabled || VoiceRoutePlan.Resolve(voiceSettings,out voiceError)==null) return;
            var hwnd = new WindowInteropHelper(this).Handle;
            if (hwnd == IntPtr.Zero) return;
            uint mods = voiceSettings.HotkeyModifiers;
            uint vk = voiceSettings.HotkeyVk;
            // Do not trust persisted values or external runtime settings.
            // Never acquire either emergency-stop chord.
            if (!VoiceHotkeyHelper.IsAllowed(mods, vk)) return;
            hotkeyRegistered = RegisterHotKey(hwnd, VoiceHotkeyId, mods | VoiceHotkeyHelper.MOD_NOREPEAT, vk);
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
            voiceRoute.ItemsSource = new[] { T("voice_route_none"), T("voice_route_provider"), T("voice_route_cloud"), T("voice_route_local") };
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
            voiceRoute.SelectedIndex = voiceSettings.Configured ? VoiceRoutePlan.ToIndex(voiceSettings.Route) : 0;
            voiceLocalModel.SelectedItem = string.IsNullOrEmpty(voiceSettings.LocalModel) ? "tiny" : voiceSettings.LocalModel;
            voiceCloudEndpoint.Text = voiceSettings.CloudEndpoint ?? "https://api.openai.com/v1/audio/transcriptions";
            voiceCloudModel.Text = voiceSettings.CloudModel ?? "gpt-transcribe";
            voiceCloudKey.Clear();
            voiceHotkeyCheck.IsChecked = voiceSettings.HotkeyEnabled;
            UpdateVoiceRoutePanels();
        }

        private void UpdateVoiceRoutePanels()
        {
            int idx = VoiceRoutePlan.FromIndex(voiceRoute.SelectedIndex);
            voiceLocalPanel.Visibility = idx == 1 ? Visibility.Visible : Visibility.Collapsed;
            voiceCloudPanel.Visibility = idx == 2 ? Visibility.Visible : Visibility.Collapsed;
            UpdateVoiceDisclosure();
            if (idx == 1) RefreshLocalVoiceStatus();
        }

        private void UpdateVoiceDisclosure()
        {
            int idx = VoiceRoutePlan.FromIndex(voiceRoute.SelectedIndex);
            if (idx == 1) voiceDisclosure.Text = T("voice_privacy_local");
            else if (idx == 2)
            {
                Uri uri;
                string host = Uri.TryCreate(voiceCloudEndpoint.Text.Trim(), UriKind.Absolute, out uri) ? uri.Host : voiceCloudEndpoint.Text.Trim();
                voiceDisclosure.Text = I18n.F("bar.voice_privacy_cloud", host);
            }
            else if(idx==3)
            {
                string reason;var plan=VoiceRoutePlan.CurrentCandidate(new VoiceSettings{Configured=true,Route=3},out reason);
                voiceDisclosure.Text=plan==null?T("voice_provider_unsupported"):I18n.F("bar.voice_provider_disclosure",plan.ProviderLabel,plan.Endpoint);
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

        private bool SaveVoiceSettingsFromUI()
        {
            int idx=VoiceRoutePlan.FromIndex(voiceRoute.SelectedIndex);
            var previousVoice=voiceSettings??new VoiceSettings();
            CancelVoiceCapture();UnregisterVoiceHotkey();
            VoiceSettings.SuspendRuntime();
            voiceSettings=previousVoice.DisabledForSession();
            if(idx<=0)
            {
                bool persisted = VoiceSettings.TrySaveOff(previousVoice, voiceHotkeyCheck.IsChecked == true,
                    previousVoice.VoiceStopEnabled, previousVoice.LanguageMode, out voiceSettings);
                voiceCloudKey.Clear();
                if (!persisted) SetStatus("failed",T("voice_save_not_revoked"));
                return persisted;
            }
            var next=new VoiceSettings
            {
                Configured=true,Route=idx,
                LocalModel=Convert.ToString(voiceLocalModel.SelectedItem??"tiny"),
                CloudEndpoint=voiceCloudEndpoint.Text.Trim(),CloudModel=voiceCloudModel.Text.Trim(),
                CloudKey=voiceCloudKey.Password.Trim(),HotkeyEnabled=voiceHotkeyCheck.IsChecked==true,
                HotkeyModifiers=previousVoice.HotkeyModifiers,HotkeyVk=previousVoice.HotkeyVk,
                HotkeyLabel=previousVoice.HotkeyLabel,VoiceStopEnabled=previousVoice.VoiceStopEnabled,
                LanguageMode=previousVoice.LanguageMode
            };
            if(next.Route==2&&next.CloudEndpoint==previousVoice.CloudEndpoint&&next.CloudKey.Length==0)
                next.CloudKey=previousVoice.CloudKey;
            if(next.Route!=2)next.CloudKey="";
            string reason;var plan=VoiceRoutePlan.CurrentCandidate(next,out reason);
            if(plan!=null&&next.Route!=1)
            {
                if(previousVoice.AudioConsent==plan.Fingerprint)next.AudioConsent=plan.Fingerprint;
                else if(MessageBox.Show(I18n.F("bar.voice_consent_prompt",plan.Endpoint,plan.ProviderLabel+(String.IsNullOrEmpty(plan.Model)?"":" / "+plan.Model)),
                    T("voice_consent_button"),MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)==MessageBoxResult.Yes)
                    next.AudioConsent=plan.Fingerprint;
            }
            bool valid=next.Valid();
            VoiceSettings active;
            if(!VoiceSettings.TryPersistRuntime(next,v=>{if(valid)v.Save();else v.SaveDraft();},out active))
            {
                voiceSettings=active;UnregisterVoiceHotkey();SetStatus("failed",T("voice_save_not_revoked"));return false;
            }
            voiceSettings=active;
            if(!valid){SetStatus("configure",T("voice_unconfigured"));return false;}
            RegisterVoiceHotkey();
            return true;
        }

        private void BindPushToTalk(Button button)
        {
            button.PreviewMouseLeftButtonDown+=delegate(object sender,MouseButtonEventArgs e){
                e.Handled=true;
                if(recorder==null||recorder.IsRecording||voiceBusy||!Excluded()||!voicePress.Begin())return;
                voicePressOwner=button;
                if(!Mouse.Capture(button)){voicePress.Cancel();voicePressOwner=null;return;}
                StartVoiceCapture();
                if(!recorder.IsRecording&&voiceOperation==null){voicePress.Cancel();voicePressOwner=null;Mouse.Capture(null);}
            };
            button.PreviewMouseLeftButtonUp+=delegate(object sender,MouseButtonEventArgs e){
                e.Handled=true;
                if(!ReferenceEquals(voicePressOwner,button)||Mouse.Captured!=button||!voicePress.Release())return;
                // Explicit release is recorded before capture is released. A
                // system capture loss never calls the transcript transport.
                voicePressOwner=null;
                try{if(recorder!=null&&recorder.IsRecording)StopVoiceCaptureAndTranscribe();else CancelVoiceCapture();}
                finally{if(Mouse.Captured==button)Mouse.Capture(null);}
            };
            button.LostMouseCapture+=delegate {
                if(ReferenceEquals(voicePressOwner,button)&&voicePress.Cancel()){
                    voicePressOwner=null;CancelVoiceCapture();
                    if(Excluded())SetStatus(cancel!=null?"executing":"idle",T("voice_capture_cancelled"));
                }
            };
        }

        private LocalSpeech taskSpeech, draftSpeech;
        private WaveRecorder stopRecorder;
        private string priorText="", warmedText="";
        private long priorAt;
        private CancellationTokenSource speculative;
        private void StopListener()
        {
            var listener=taskSpeech;taskSpeech=null;
            if(stopRecorder!=null){stopRecorder.Dispose();stopRecorder=null;}
            if(listener!=null)listener.Dispose();
        }
        private void OnStopWord(LocalSpeech source)
        {
            Dispatcher.BeginInvoke(System.Windows.Threading.DispatcherPriority.Send,new Action(delegate{
                if(source!=taskSpeech && source!=draftSpeech)return;
                CancelVoiceCapture();
                if(cancel!=null)Interrupt("stop");else {var ignored=StopFromUi();}
            }));
        }
        private async Task<bool> StartListener(int port,string bearer,CancellationToken token)
        {
            if(taskSpeech!=null)return true;
            var policy=SidekickSettings.Read();
            if(!policy.TaskMicrophone)return true;
            var listener=new LocalSpeech(port,bearer);
            try{
                listener.Stop+=delegate{OnStopWord(listener);};
                listener.Failed+=delegate{Dispatcher.BeginInvoke(new Action(delegate{
                    if(taskSpeech!=listener)return;
                    StopListener();if(cancel!=null)Interrupt("pause");
                    SetStatus("paused",I18n.T("v46.micfailed"));
                }));};
                await listener.Open(false,token);
                token.ThrowIfCancellationRequested();
                if(!SidekickSettings.Read().TaskMicrophone || closing)throw new OperationCanceledException();
                taskSpeech=listener;
                stopRecorder=new WaveRecorder{StopOnly=true,Frame=listener.Push};
                if(!stopRecorder.Start())throw new IOException();
                return true;
            }catch(Exception){
                listener.Dispose(); StopListener();token.ThrowIfCancellationRequested();
                return false;
            }
        }
        private void OnPartial(LocalSpeech source,string text)
        {
            Dispatcher.BeginInvoke(new Action(delegate{
                if(draftSpeech!=source || !Excluded() || closing || String.IsNullOrWhiteSpace(text))return;
                if(SubtitleSanitizer.IsStopPhrase(text)){OnStopWord(source);return;}
                if(HasPrivateText(text))return;
                if(subtitle!=null)subtitle.ShowMessage(CapsuleText.Safe(text,160),"",false);
                capsule.SetCaption(CapsuleText.Safe(text,100),false);
                long now=System.Diagnostics.Stopwatch.GetTimestamp();
                if(!text.StartsWith(priorText,StringComparison.Ordinal)){
                    if(speculative!=null)speculative.Cancel();
                    warmedText="";priorText="";
                }
                if(priorText.Length>=2 && priorText!=warmedText &&
                   (now-priorAt)*1000/System.Diagnostics.Stopwatch.Frequency>=160 && cancel==null){
                    warmedText=priorText;
                    if(speculative!=null)speculative.Cancel();
                    speculative=new CancellationTokenSource();
                    var token=speculative.Token;
                    var prefix=warmedText;
                    var fg=draftForeground;
                    WarmHub();
                    Task.Run(delegate {try {TargetWindowPicker.ProposeAutomatic(prefix,fg,null,token);}catch{}},token);
                }
                if(text!=priorText){priorAt=now;priorText=text;}
            }));
        }

        private async void StartVoiceCapture()
        {
            if (previewOnly || closing || captureRestoring || unconfirmedStop!=null || voiceBusy || voiceOperation!=null || recorder == null || recorder.IsRecording || !Excluded() || sidekickSettings==null||!sidekickSettings.Enabled) return;
            // Reject paused-state capture before touching the mic or ASR so users
            // never record a question into a draft that cannot be submitted.
            if (taskPaused && cancel == null)
            {
                string pausedHint = T("voice_question_paused_hint");
                SetStatus("paused", pausedHint);
                if (subtitle != null) subtitle.ShowMessage(pausedHint, "", false);
                return;
            }
            // Capture the user's intent at mic press, before DSH readiness or ASR
            // can outlive the task the user was asking about.
            var intent = new VoiceCaptureIntent(cancel != null || taskPaused, questionDraftRevision,
                instruction.Text.Length != 0 || voiceQuestionPending, currentTaskIdentity);
            string error,persistedError;
            var route=VoiceRoutePlan.Resolve(voiceSettings,out error);
            var persisted=VoiceRoutePlan.Resolve(VoiceSettings.Read(),out persistedError);
            if(route!=null&&!VoiceRoutePlan.Same(route,persisted)){route=null;error=persistedError??"voice_consent";}
            if(route==null)
            {
                var message=VoiceFailure(error);
                SetStatus("configure",message);
                if(subtitle!=null)subtitle.ShowMessage(message,"",false);
                return;
            }
            if(route.Route==4)
            {
                // Do not touch the microphone until a fresh authenticated readiness
                // check succeeds. Releasing PTT / stop / settings changes cancel it.
                var pending=new CancellationTokenSource();
                voiceOperation=pending;pinnedVoiceRoute=route;int epoch=++voiceEpoch;voiceBusy=true;
                SetStatus("waiting",I18n.T("dsh.asr_hint"));
                bool accepted=false;
                try
                {
                    await VoiceRoutePlan.ProbeCapture(route,pending.Token);
                    accepted=!pending.IsCancellationRequested&&epoch==voiceEpoch&&ReferenceEquals(voiceOperation,pending)&&!closing&&Excluded()&&sidekickSettings!=null&&sidekickSettings.Enabled;
                    string routeError;
                    accepted=accepted&&VoiceRoutePlan.Same(route,VoiceRoutePlan.Resolve(VoiceSettings.Read(),out routeError));
                }
                catch(OperationCanceledException){}
                catch(PlannerConnectionException ex){if(!pending.IsCancellationRequested&&epoch==voiceEpoch&&!closing&&Excluded())SetStatus("configure",VoiceFailure(ex.ErrorKey));}
                catch{if(!pending.IsCancellationRequested&&epoch==voiceEpoch&&!closing&&Excluded())SetStatus("failed",T("voice_stt_failed"));}
                finally
                {
                    voiceBusy=false;
                    if(ReferenceEquals(voiceOperation,pending)){voiceOperation=null;pinnedVoiceRoute=null;}
                    RefreshCapsuleControls();
                    pending.Dispose();
                }
                if(!accepted){if(voicePressOwner!=null)CancelVoiceCapture();return;}
            }
            var micPolicy=SidekickSettings.Read();
            if(!micPolicy.MicrophoneAsked){
                var answer=MessageBox.Show(I18n.T("v46.micnotice"),I18n.T("v46.mic"),MessageBoxButton.YesNoCancel,
                    MessageBoxImage.Question,MessageBoxResult.No);
                if(answer!=MessageBoxResult.Cancel){
                    micPolicy.TaskMicrophone=answer==MessageBoxResult.Yes;
                    micPolicy.MicrophoneAsked=true;
                    try{micPolicy.Save();}catch{SetStatus("failed",T("voice_stt_failed"));}
                }
                CancelVoiceCapture();return;
            }
            if(route.Route==1 && micPolicy.StreamVoice){
                int localPort;string localBearer;
                if(!DesktopView.TryReadHubEndpoint(out localPort,out localBearer)){CancelVoiceCapture();SetStatus("offline");return;}
                var stream=new LocalSpeech(localPort,localBearer);
                stream.Partial+=text=>OnPartial(stream,text);
                stream.Stop+=delegate{OnStopWord(stream);};
                var pending=new CancellationTokenSource();
                voiceOperation=pending;voiceBusy=true;
                int generation=++voiceEpoch;
                try{
                    await stream.Open(true,pending.Token);
                    pending.Token.ThrowIfCancellationRequested();
                    if(generation!=voiceEpoch||closing||!Excluded()||!SidekickSettings.Read().StreamVoice)
                        throw new OperationCanceledException();
                    draftSpeech=stream;priorText=warmedText="";
                    recorder.Frame=stream.Push;
                }catch(Exception){
                    stream.Dispose();CancelVoiceCapture();SetStatus("failed",I18n.T("v46.pack"));return;
                }finally{if(voiceOperation==pending)voiceOperation=null;pending.Dispose();voiceBusy=false;}
            }
            if (!recorder.Start())
            {
                if(voicePressOwner!=null)CancelVoiceCapture();
                SetStatus("failed", T("voice_mic_error"));
                return;
            }
            pinnedVoiceRoute=route;
            pinnedVoiceIntent=intent;
            voiceOperation=new CancellationTokenSource();voiceEpoch++;nextVoiceProbe=System.Diagnostics.Stopwatch.GetTimestamp()+2*System.Diagnostics.Stopwatch.Frequency;voiceRouteWatch.Start();
            waveform.Reset();
            capsule.Wave.Reset();
            waveform.Visibility = Visibility.Visible;
            micBtn.Background = ColorOf("#FBE7DD");
            micBtn.Foreground = ColorOf("#902E19");
            SetStatus("listening", StepPrefix() + T("listening"));
            if(subtitle!=null&&cancel==null)subtitle.ShowMessage(T("listening")+" · "+route.ProviderLabel,"",true);
        }

        private async void StopVoiceCaptureAndTranscribe()
        {
            if (recorder == null || !recorder.IsRecording) return;
            byte[] wav = recorder.StopAndBuildWav();
            var stream=draftSpeech;
            recorder.Frame=null;
            if(speculative!=null)speculative.Cancel();
            waveform.Visibility = Visibility.Collapsed;
            capsule.Wave.Reset();
            micBtn.Background = ColorOf("#E4EDE8");
            micBtn.Foreground = ColorOf("#1A4838");
            if(wav==null||wav.Length<=44)
            {
                CancelVoiceCapture();
                if(recorder!=null&&recorder.TooLong)SetStatus("failed",T("voice_audio_too_long"));
                else if(recorder!=null&&recorder.CaptureFailed)SetStatus("failed",T("voice_capture_failed"));
                return;
            }
            string speechGateReason;
            if (stream==null && !WaveRecorder.HasSufficientSpeech(wav, out speechGateReason))
            {
                Array.Clear(wav, 0, wav.Length);
                CancelVoiceCapture();
                SetStatus(cancel != null ? "executing" : "idle", T("voice_too_short_or_silent"));
                if (subtitle != null && cancel == null) subtitle.ShowMessage(T("voice_too_short_or_silent"), "", false);
                return;
            }
            var operation=voiceOperation;var route=pinnedVoiceRoute;var intent=pinnedVoiceIntent;
            if(operation==null||operation.IsCancellationRequested||route==null||intent==null){Array.Clear(wav,0,wav.Length);return;}
            int epoch=voiceEpoch;
            voiceBusy = true;
            int captureGeneration=captionGeneration;
            SetStatus("transcribing", StepPrefix() + T("transcribing"));
            try
            {
                string routeError;var current=VoiceRoutePlan.Resolve(VoiceSettings.Read(),out routeError);
                if(!VoiceRoutePlan.Same(route,current)||operation.IsCancellationRequested||!Excluded())return;
                string sttLang = VoiceTranscriber.ResolveLanguage(voiceSettings, I18n.CurrentLocale);
                var res = stream==null ? await VoiceTranscriber.Transcribe(route, wav, operation.Token, sttLang) : await stream.Finish();
                current=VoiceRoutePlan.Resolve(VoiceSettings.Read(),out routeError);
                if (!VoiceCaptureIntent.CanPublish(operation.IsCancellationRequested, epoch, voiceEpoch,
                    captureGeneration, captionGeneration, closing, Excluded(), VoiceRoutePlan.Same(route, current))) return;
                bool ok = res != null && res.ContainsKey("ok") && (bool)res["ok"];
                if (!ok)
                {
                    string err = (res != null && res.ContainsKey("error")) ? Convert.ToString(res["error"]) : "failed";
                    string msg=VoiceFailure(err);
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
                // Always highest priority: voice "停" stops immediately in any state.
                if (SubtitleSanitizer.IsStopPhrase(text))
                {
                    if (incoming == null) instruction.Clear();
                    // Interrupt owns the pinned stop receipt; never report stopped while it is pending.
                    if (cancel != null) Interrupt("stop");
                    else await StopFromUi();
                    return;
                }
                // A remote ASR transcript is not an instruction to send to
                // the planner. Echo first; explicit Enter/submit is required.
                // If an unrelated task started during idle capture, don't inject
                // a goal into it or implicitly convert that goal into a question.
                var target = intent.Target(cancel != null || taskPaused);
                if (target == VoiceTranscriptTarget.Discard) return;
                if (intent.ProtectsDraft(questionDraftRevision, voiceQuestionPending))
                {
                    capsule.SetExpanded(true);
                    RefreshQuestionDraft();
                    SetStatus(taskPaused ? "paused" : cancel != null ? "executing" : "idle", T("voice_draft_preserved"));
                    return;
                }
                if (target == VoiceTranscriptTarget.QuestionDraft)
                {
                    voiceQuestionPending=true;
                    voiceQuestionTask=intent.QuestionTask;
                    instruction.Text=text;
                    capsule.SetExpanded(true);
                    string hint = QuestionBlockReason() ?? "voice_question_ready";
                    SetStatus(taskPaused ? "paused" : cancel != null ? "executing" : "stale", T(hint));
                    if(subtitle!=null)subtitle.ShowMessage(T(hint),"",false);
                    return;
                }
                instruction.Text=text;
                capsule.SetExpanded(true);
                instruction.Focus();
                instruction.CaretIndex = text.Length;
                SetStatus("idle", T("voice_echo"));
                if (subtitle != null) subtitle.ShowMessage(T("voice_echo"), "", false);
            }
            catch(OperationCanceledException) {}
            catch
            {
                if(!operation.IsCancellationRequested&&epoch==voiceEpoch&&!closing&&Excluded())SetStatus("failed", T("voice_stt_failed"));
            }
            finally
            {
                Array.Clear(wav,0,wav.Length);
                voiceBusy=false;voiceRouteWatch.Stop();
                if(ReferenceEquals(voiceOperation,operation)){voiceOperation=null;pinnedVoiceRoute=null;pinnedVoiceIntent=null;}
                if(stream!=null){if(ReferenceEquals(draftSpeech,stream))draftSpeech=null;stream.Dispose();}
                operation.Dispose();
                RefreshCapsuleControls();
            }
        }

        private static string VoiceFailure(string code)
        {
            if(code!=null&&code.StartsWith("dsh.",StringComparison.Ordinal))return I18n.T(code);
            if(code=="model_not_downloaded")return T("voice_model_missing");
            if(code=="provider_unsupported")return T("voice_provider_unsupported");
            if(code=="voice_consent")return T("voice_consent_missing");
            if(code=="voice_save_not_revoked")return T("voice_save_not_revoked");
            if(code=="audio_too_long")return T("voice_audio_too_long");
            if(code=="not_configured")return T("voice_unconfigured");
            return T("voice_stt_failed");
        }
        private void CancelVoiceCapture()
        {
            voiceEpoch++;voiceRouteWatch.Stop();
            var owner=voicePressOwner;voicePressOwner=null;voicePress.Cancel();
            if(owner!=null&&Mouse.Captured==owner)Mouse.Capture(null);
            // Recording cancellation must not discard an already published, editable question draft.
            var operation=voiceOperation;voiceOperation=null;pinnedVoiceRoute=null;pinnedVoiceIntent=null;
            if(operation!=null){try{operation.Cancel();}catch{}if(!voiceBusy)operation.Dispose();}
            if(recorder!=null&&recorder.IsRecording){try{var discarded=recorder.StopAndBuildWav();Array.Clear(discarded,0,discarded.Length);}catch{}}
            if(recorder!=null)recorder.Frame=null;
            if(draftSpeech!=null){draftSpeech.Dispose();draftSpeech=null;}
            if(speculative!=null)speculative.Cancel();
            waveform.Visibility=Visibility.Collapsed;waveform.Reset();if(capsule!=null)capsule.Wave.Reset();
            micBtn.Background=ColorOf("#E4EDE8");micBtn.Foreground=ColorOf("#1A4838");
        }

        private void ClearClarify()
        {
            clarifyGeneration++;
            clarifyPanel.Children.Clear();
            clarifyPanel.Visibility = Visibility.Collapsed;
        }

        private void ShowClarifyOptions(System.Collections.Generic.List<string> options)
        {
            ClearClarify();
            if(!Excluded())return;
            int current=clarifyGeneration;
            if (options == null || options.Count == 0)
            {
                clarifyPanel.Visibility = Visibility.Collapsed;
                return;
            }
            for (int i = 0; i < options.Count; i++)
            {
                string opt;
                if(!CapsuleText.TryClarificationOption(options[i],out opt))continue;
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
                    if(current!=clarifyGeneration||!Excluded()||!taskPaused||cancel!=null)return;
                    ClearClarify();
                    conversation.Add("user", opt);
                    if (string.IsNullOrWhiteSpace(pendingGoal))
                        instruction.Text = opt;
                    else
                        pendingGoal = pendingGoal + "\n" + I18n.F("bar.user_choice",opt);
                    Begin(true);
                };
                clarifyPanel.Children.Add(btn);
            }
            if(clarifyPanel.Children.Count>0)
            {
                clarifyPanel.Visibility=Visibility.Visible;
                capsule.SetExpanded(true);
            }
            else if(subtitle!=null)subtitle.ShowMessage(I18n.T("capsule.clarify_manual"),StepBadge(),true);
        }

        private void FinishReplay(string status)
        {
            if (string.IsNullOrEmpty(activeReplayTaskId)) return;
            SidekickReplayStore.FinishTask(activeReplayTaskId, status);
            activeReplayTaskId = "";
        }

        private void ResetPausedTask(bool keepQuestionDraft = false)
        {
            StopListener();
            FinishReplay(lastState == "unknown" ? "unknown" : "stopped");
            currentTaskIdentity = null;
            CancelVoiceCapture();
            if (voiceQuestionPending && !keepQuestionDraft) ClearQuestionDraft();
            taskPaused = false;
            pendingGoal = "";
            targetHwnd = 0;
            selectedTarget = null;
            currentStepIndex = 0;
            currentTotalSteps = 0;
            stepHistory.Clear();
            ClearClarify();
            resumeBtn.Visibility = Visibility.Collapsed;
            stop.IsEnabled = false;
            if (!keepQuestionDraft || !voiceQuestionPending) instruction.Clear();
            SetStatus("stopped");
            if (subtitle != null) subtitle.ShowStopped();
        }

        private async void HandleEnterInput()
        {
            if(!Excluded())return;
            if(closing||unconfirmedStop!=null){SetStatus("unknown");return;}
            string text = (instruction.Text ?? "").Trim();
            if (text.Length == 0) return;
            // Highest priority: "停" stops immediately in any state.
            if (SubtitleSanitizer.IsStopPhrase(text))
            {
                instruction.Clear();
                await StopFromUi();
                return;
            }
            if (cancel != null || voiceQuestionPending)
            {
                // Explicit Enter/submit only. A blocked question stays a question,
                // never a new executable goal or an implicitly resumed task.
                AnswerMidTaskQuestion(text);
                return;
            }
            Begin(false);
        }

        private string QuestionBlockReason()
        {
            if (voiceQuestionPending && !VoiceCaptureIntent.IsSameQuestionTask(voiceQuestionTask, currentTaskIdentity))
                return "voice_question_task_ended";
            if (saved != null && saved.IsAgent) return "voice_question_local_agent";
            if (cancel == null || cancel.IsCancellationRequested || closing || unconfirmedStop != null ||
                session == null || !ReferenceEquals(session, questionObservedSession) || questionObservedPin==null || targetHwnd == 0)
                return "voice_question_needs_observation";
            return null;
        }

        private void RefreshQuestionDraft()
        {
            voiceQuestionPanel.Visibility = voiceQuestionPending ? Visibility.Visible : Visibility.Collapsed;
            if (!voiceQuestionPending) return;
            string reason = QuestionBlockReason();
            voiceQuestionHint.Text = T(reason ?? "voice_question_ready");
            voiceQuestionSubmit.IsEnabled = reason == null && qaCancel == null && !String.IsNullOrWhiteSpace(instruction.Text);
        }

        private void ClearQuestionDraft()
        {
            voiceQuestionPending = false;
            voiceQuestionTask = null;
            instruction.Clear();
            RefreshQuestionDraft();
        }

        private async void AnswerMidTaskQuestion(string question)
        {
            if(!MasterAllowsWork() || !Excluded())return;
            if (String.IsNullOrWhiteSpace(question)) return;
            string blocked = QuestionBlockReason();
            if (blocked != null) { SetStatus(taskPaused ? "paused" : "stale", T(blocked)); return; }
            if (qaCancel != null) return;
            if (!saved.Valid()) { SetStatus("configure", T("qa_unavailable")); return; }
            string initialFailure; if (!PlannerSettings.SameRoute(saved, PlannerSettings.ResolveEffective(out initialFailure))) { SetStatus("configure", I18n.T(initialFailure ?? "model_connection.route_changed")); return; }
            var peekClient = session;
            var peekPin = questionObservedPin;
            int submittedRevision = questionDraftRevision;
            qaCancel = CancellationTokenSource.CreateLinkedTokenSource(cancel.Token);
            RefreshQuestionDraft();
            var token = qaCancel.Token;
            var qaProfile = saved; var qaOwner = cancel; var qaGeneration = qaCancel;
            int displayGeneration=++captionGeneration;
            if (subtitle != null) subtitle.BeginStream(qaGeneration);
            try
            {
                // Never substitute the foreground window or a cached observation.
                // Q&A may read only the live, authorized step; after pause/stop or a
                // revoked/stale lease the user has to select and observe again.
                EnsurePinnedPlanner(token);
                var reply = await peekClient.Call("peek", token, new Json { { "hwnd", targetHwnd }, { "pixels", false } });
                EnsurePinnedPlanner(token);
                if (!ReferenceEquals(peekClient, session) || !ReferenceEquals(peekClient, questionObservedSession) || !ReferenceEquals(qaOwner, cancel) ||
                    !ReferenceEquals(qaGeneration, qaCancel) || !PlannerSettings.SameRoute(qaProfile, saved) || reply == null || !reply.ContainsKey("state") ||
                    (string)reply["state"] != "peeked" || !reply.ContainsKey("view") || !(reply["view"] is Json))
                {
                    if (!token.IsCancellationRequested && displayGeneration == captionGeneration)
                    {
                        SetStatus("stale", T("voice_question_needs_observation"));
                        if (subtitle != null) subtitle.FinishStream(qaGeneration, T("voice_question_needs_observation"));
                    }
                    return;
                }
                Json peekView = (Json)reply["view"];
                EnsurePinnedPlanner(token);
                if(!ReferenceEquals(peekPin,questionObservedPin) || !ViewMatchesPin(peekView,peekPin))
                {
                    SetStatus("stale",T("voice_question_needs_observation"));
                    if(subtitle!=null)subtitle.FinishStream(qaGeneration,T("voice_question_needs_observation"));
                    return;
                }
                string full = await TextPlanner.AnswerStream(qaProfile, question, peekView, conversation, delegate(string acc)
                {
                    Dispatcher.BeginInvoke(new Action(delegate
                    {
                        string callbackFailure;
                        if (token.IsCancellationRequested || displayGeneration != captionGeneration || closing || !Excluded() || !ReferenceEquals(peekClient, questionObservedSession) || !ReferenceEquals(qaOwner, cancel) || !ReferenceEquals(qaGeneration, qaCancel) || !PlannerSettings.SameRoute(qaProfile, PlannerSettings.ResolveEffective(out callbackFailure)) || !PlannerSettings.SameRoute(qaProfile, saved)) return;
                        if (subtitle != null) subtitle.UpdateStream(qaGeneration, acc);
                    }));
                }, token, I18n.CurrentLocale);
                EnsurePinnedPlanner(token);
                if (!token.IsCancellationRequested && displayGeneration == captionGeneration && !closing && Excluded() && ReferenceEquals(qaOwner, cancel) && ReferenceEquals(qaGeneration, qaCancel) && PlannerSettings.SameRoute(qaProfile, saved) && ReferenceEquals(peekClient, questionObservedSession))
                {
                    if (String.IsNullOrWhiteSpace(full))
                    {
                        SetStatus("stale", T("qa_unavailable"));
                        if (subtitle != null) subtitle.FinishStream(qaGeneration, T("qa_unavailable"));
                        return;
                    }
                    if (questionDraftRevision == submittedRevision) ClearQuestionDraft();
                    conversation.Add("user", question);
                    conversation.Add("assistant", full);
                    string detailOut;
                    SubtitleSanitizer.SplitConclusionAndDetail(full, out detailOut, 72);
                    if (detailOut != null) SetDetail(detailOut, true);
                    if (subtitle != null) subtitle.FinishStream(qaGeneration, full);
                }
            }
            catch (OperationCanceledException) { }
            catch (PlannerConnectionException ex)
            {
                if (!token.IsCancellationRequested && displayGeneration == captionGeneration && !closing && Excluded())
                {
                    string error = ex.Format(I18n.T(ex.ErrorKey));
                    SetStatus("configure", error);
                    if (subtitle != null) subtitle.FinishStream(qaGeneration, error);
                }
            }
            catch
            {
                if (!token.IsCancellationRequested && displayGeneration==captionGeneration && !closing && Excluded())
                {
                    SetStatus("stale", T("qa_unavailable"));
                    if (subtitle != null) subtitle.FinishStream(qaGeneration, T("qa_unavailable"));
                }
            }
            finally
            {
                if (subtitle != null) subtitle.CancelStream(qaGeneration);
                if (ReferenceEquals(qaGeneration, qaCancel)) qaCancel = null;
                qaGeneration.Dispose();
                RefreshQuestionDraft();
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

        private void Interrupt(string op, bool keepQuestionDraft = false)
        {
            if(op=="stop" && sidekickSettings!=null && sidekickSettings.DesktopDuration=="session"){
                sidekickSettings.SetDirectControl(false);
                Task.Run(delegate {try{SidekickSettings.EndTemporaryDesktop();}catch(IOException){}});
            }
            CancelVoiceCapture();captionGeneration++;
            if (voiceQuestionPending && !keepQuestionDraft && op != "pause") ClearQuestionDraft();
            if (subtitle != null) subtitle.CancelPending();
            if (cancel == null) return;
            if (stopRequired) op = "stop"; // a later pause cannot downgrade a Stop
            if (lastState != "unknown") lastState = op == "pause" ? "paused" : "stopped";
            if (op == "stop")
            {
                stopRequired = true;
                currentTaskIdentity = null;
                taskPaused = false;
                pendingGoal = "";
                ClearClarify();
                ResolveGuide(false);
                HideInlineApproval();
                if (guideOverlay != null) guideOverlay.ClearGuide();
                if (!keepQuestionDraft || !voiceQuestionPending) instruction.Clear();
                if (qaCancel != null) { try { qaCancel.Cancel(); } catch { } }
                if (subtitle != null) subtitle.ShowMessage(I18n.T("state.stopping"), StepBadge(), true);
            }
            else if (op == "pause")
            {
                HideInlineApproval();
                ResolveGuide(false);
                if (guideOverlay != null) guideOverlay.ClearGuide();
                if (subtitle != null) subtitle.ShowMessage(I18n.T("state.stopping"), StepBadge(), true);
            }
            if(stepPollCancel!=null) stepPollCancel.Cancel();
            // Reuse same-operation requests; Stop upgrades an in-flight pause.
            if (session != null) retirement.Request(op, observeAdmission.Retire);
            cancel.Cancel();
            SetStatus("stopping", I18n.T("state.stopping"));
            NotifyStopState();
            RefreshCapsuleControls();
        }

        private sealed class HubEndpoint
        {
            internal int Port;
            internal string Bearer;
            internal readonly System.Diagnostics.Stopwatch Age = System.Diagnostics.Stopwatch.StartNew();
        }

        // UI thread owns the task. Only successful probes have a TTL.
        private Task<HubEndpoint> hubProbe;
        private Task<HubEndpoint> ProbeHub()
        {
            if (hubProbe != null && (!hubProbe.IsCompleted ||
                (hubProbe.Status == TaskStatus.RanToCompletion && hubProbe.Result != null &&
                 hubProbe.Result.Age.ElapsedMilliseconds < 500))) return hubProbe;
            hubProbe = Task.Run<HubEndpoint>(delegate {
                var endpoint = new HubEndpoint();
                try
                {
                    if (DesktopView.TryReadHubEndpoint(out endpoint.Port, out endpoint.Bearer)) return endpoint;
                }
                catch (System.IO.IOException) { }
                catch (UnauthorizedAccessException) { }
                catch (ArgumentException) { }
                catch (InvalidOperationException) { }
                return null;
            });
            return hubProbe;
        }

        private void WarmHub()
        {
            if (!previewOnly && !closing) ProbeHub();
        }

        private void ProgressCaption(string key, CancellationToken token)
        {
            if (token.IsCancellationRequested || stopRequired || closing || taskPaused || unconfirmedStop != null ||
                guideConfirmPanel.IsVisible || activeApprovalSession != null ||
                lastApprovalSignature.Length != 0 || inlineApproveBtn.IsVisible || !Excluded() || subtitle == null) return;
            subtitle.ShowMessage(T(key), StepBadge(), false);
        }
        private bool launchSent;
        private string openOnlyName;
        private TextPlanner appLauncher;

        private async Task<long> OpenRequestedApp(string name,bool only,CancellationToken token)
        {
            var selected=await TargetWindowPicker.OpenApplication(name,null,only,selectionStartForeground,token);
            if(selected==null)
            {
                EnsurePinnedPlanner(token);
                var fields=new Json {{"name",name}};
                CheckpointFields(fields);
                if(!ShouldConfirmWithGuide())fields["direct_revision"]=sidekickSettings.DirectRevision;
                var client=appLauncher;
                var admission=SidekickObserveAdmission.Start(token,
                    ct=>client.Call("prepare_app",ct,fields),(op,ct)=>client.Call(op,ct));
                observeAdmission=admission;
                session=client;
                var ready=await admission.Observation;
                token.ThrowIfCancellationRequested();
                if(!Equals(ready["state"],"ready"))throw new TargetWindowSelectionException("pick_blocked");
                stepPollCancel=CancellationTokenSource.CreateLinkedTokenSource(token);
                polling=Poll(client,stepPollCancel.Token);
                launchSent=true;
                var launch=await client.Call("launch_app",token);
                await CloseActiveStep();
                token.ThrowIfCancellationRequested();
                var state=launch["state"] as string;
                if(state!="launched")
                {
                    switch(state)
                    {
                        case "pick_scan_timeout":case "pick_ambiguous":case "pick_launch_failed":
                        case "pick_blocked":case "pick_not_found":case "pick_stale":case "unknown":
                            throw new TargetWindowSelectionException(state);
                        default: throw new TargetWindowSelectionException("pick_blocked");
                    }
                }
                selected=await TargetWindowPicker.OpenApplication(name,(string)launch["image"],only,selectionStartForeground,token);
                if(selected!=null && checkpointKey!=null)File.Delete(CheckpointPath(checkpointKey));
            }
            selectedTarget=selected;
            if(only)openOnlyName=name;
            return selected.Hwnd.ToInt64();
        }

        private async Task<long> PickTarget(CancellationToken token)
        {
            if(subtitle!=null)subtitle.CancelPending(); // prior fade/stream cannot clear the pick prompt
            try
            {
                if(allowAutomaticTarget)
                {
                    var recent=TargetWindowPicker.Fresh(recentTargetTick)?recentTarget:null;
                    bool only;
                    string app=TargetAutoSelection.OpenRequest(pendingGoal,out only);
                    if(app!=null && !saved.IsAgent)
                        return await OpenRequestedApp(app,only,token);
                    var proposed=await Task.Run(()=>TargetWindowPicker.ProposeAutomatic(pendingGoal,selectionForeground,recent,token),token);
                    if(proposed!=null)
                    {
                        // No confirmation click is required, but the user sees
                        // the chosen identity and may change or cancel BEFORE
                        // activation, observation or any planner request.
                        var choice=new TaskCompletionSource<string>();
                        var panel=new StackPanel{Margin=new Thickness(0,3,0,6)};
                        string notice=I18n.F("bar.auto_target",CapsuleText.Safe(proposed.Title,120));
                        var caption=Label(notice);caption.TextWrapping=TextWrapping.Wrap;
                        var change=Button("auto_target_change");
                        var dismiss=Button("pick_cancel");
                        var use=Button("use_now");
                        use.Focusable=change.Focusable=dismiss.Focusable=false;
                        use.Click+=delegate {choice.TrySetResult("use");};
                        change.Click+=delegate {choice.TrySetResult("change");};
                        dismiss.Click+=delegate {choice.TrySetResult("cancel");};
                        panel.Children.Add(caption);panel.Children.Add(Row(use,change,dismiss));
                        main.Children.Insert(0,panel);
                        SetStatus("pick",notice);
                        capsule.SetCaption(notice,false);capsule.SetExpanded(true);
                        try
                        {
                            await Task.WhenAny(choice.Task,Task.Delay(TargetWindowPicker.AutomaticPreviewMilliseconds,token));
                            token.ThrowIfCancellationRequested();
                            if(choice.Task.IsCompleted && choice.Task.Result!="use")
                            {
                                if(choice.Task.Result=="cancel")throw new TargetWindowSelectionException("pick_cancelled");
                                // Explicit change goes through the existing
                                // confirmed picker instead of auto activation.
                            }
                            else
                            {
                                // Recheck uniqueness and identity after the
                                // grace period; a new candidate is not consent.
                                var refreshed=await Task.Run(()=>TargetWindowPicker.ProposeAutomatic(pendingGoal,selectionForeground,recent,token),token);
                                if(!proposed.Same(refreshed,true))throw new TargetWindowSelectionException("pick_stale");
                                selectedTarget=await TargetWindowPicker.ActivateAutomatic(proposed,selectionStartForeground,token);
                                return selectedTarget.Hwnd.ToInt64();
                            }
                        }
                        finally
                        {
                            main.Children.Remove(panel);
                            capsule.SetExpanded(false);
                        }
                    }
                    else
                    {
                        long modelPicked = await TryModelPickTarget(token);
                        if (modelPicked != 0) return modelPicked;
                    }
                }
                SetStatus("pick");
                selectedTarget=await TargetWindowPicker.Select(this,token);
                return selectedTarget.Hwnd.ToInt64();
            }
            finally { if(capsule!=null)capsule.ClearCaption(); }
        }

        private static string PauseCaption(Json report)
        {
            object value;
            string cause = report != null && report.TryGetValue("pause_cause", out value) ? value as string : null;
            return I18n.T(cause == "mouse_motion" || cause == "mouse_button" || cause == "keyboard" || cause == "escape"
                ? "bar.takeover_paused" : "bar.paused");
        }

        private async Task Poll(TextPlanner client, CancellationToken token)
        {
            try {
                while (!token.IsCancellationRequested) {
                    await Task.Delay(50, token);
                    EnsurePinnedPlanner(token);
                    var report = await client.Call("status", token);
                    EnsurePinnedPlanner(token);
                    if (!Excluded()) return;
                    string code = (string)report["state"];
                    if (report.ContainsKey("candidate")) proposal = (string)report["candidate"];
                    if (code == "finished" || code == "expired") { HideInlineApproval(); lastApprovalSignature=""; continue; }
                    if (code == "stale" && !saved.IsAgent) {
                        CaptureAttemptTiming(report);
                        return;
                    }
                    if (code == "paused" || code == "stale" || code == "disconnected" || code == "stopped") {
                        if (code == "paused") customResultText = PauseCaption(report);
                        Interrupt(code == "stopped" ? "stop" : "pause");
                        if (!stopRequired && lastState != "unknown") lastState = code;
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
                                HideInlineApproval();
                                lastApprovalSignature = sig;
                                string risk=prompt.ContainsKey("risk")?Convert.ToString(prompt["risk"]):"";
                                string caption = I18n.F("capsule.approval_notice", CapsuleText.Safe(risk,12), CapsuleText.Safe(act,36), CapsuleText.Safe(tgt,36));
                                if (subtitle != null)
                                    subtitle.ShowTrustedApproval(caption, StepBadge());
                                if (mode == "subtitle_bar" && (risk == "L1" || risk == "L2") && aid.Length > 0 && Excluded())
                                {
                                    activeApprovalId = aid;
                                    activeApprovalSession = client;
                                    inlineApprovalText.Text = caption;
                                    inlineApprovalPanel.Visibility = Visibility.Visible;
                                    capsule.SetExpanded(true);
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
                    if (recorder != null && recorder.IsRecording)
                    {
                        // Native or inline approvals must still be visible, but
                        // routine polling cannot overwrite the live listening UI.
                        continue;
                    }
                    // A heartbeat must not replace the physical decision panel's
                    // instruction or reflow it while the cursor approaches.
                    if (guideDecision != null && guideConfirmPanel.IsVisible &&
                        (code == "waiting" || code == "planning") && !report.ContainsKey("approval_prompt"))
                        continue;
                    object index;
                    if (code == "executing" && batchCandidates != null && client == session &&
                        report.TryGetValue("batch_index", out index) && index is int &&
                        (int)index > highlightedIndex && (int)index < batchCandidates.Count)
                    {
                        highlightedIndex = (int)index;
                        await PreviewGuide(batchView, batchCandidates[highlightedIndex], token);
                    }
                    if (code == "feedback") ProgressCaption("checking", token);
                    SetStatus(code, StepPrefix() + T(code));
                }
            } catch (PlannerConnectionException ex) { if (!token.IsCancellationRequested) { customResultText = ex.Format(I18n.T(ex.ErrorKey)); Interrupt("stop"); } }
            catch {
                if (!token.IsCancellationRequested) { Interrupt("pause"); lastState = "unknown"; }
            }
        }

        private Button ModelPickButton(string text, string tag, TaskCompletionSource<string> tcs)
        {
            var b = Button("pick_cancel");
            b.Content = text;
            b.Focusable = false;
            b.MaxWidth = 430;
            b.Margin = new Thickness(0, 4, 6, 0);
            b.Click += delegate { tcs.TrySetResult(tag); };
            return b;
        }

        // Inline non-modal prompt inside the floating bar. Returns selected tag,
        // or null on timeout. Cancellation via token throws immediately.
        private async Task<string> ShowModelPickPrompt(string text, System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string, string>> buttons, int timeoutMs, CancellationToken token)
        {
            var tcs = new TaskCompletionSource<string>();
            var panel = new StackPanel { Margin = new Thickness(0, 3, 0, 6) };
            var caption = Label(CapsuleText.Safe(text, 240));
            caption.TextWrapping = TextWrapping.Wrap;
            panel.Children.Add(caption);
            var wrap = new WrapPanel { Margin = new Thickness(0, 4, 0, 0) };
            foreach (var pair in buttons)
                wrap.Children.Add(ModelPickButton(CapsuleText.Safe(pair.Key, 90), pair.Value, tcs));
            panel.Children.Add(wrap);
            main.Children.Insert(0, panel);
            capsule.SetExpanded(true);
            try
            {
                var delayTask = Task.Delay(timeoutMs, token);
                var finished = await Task.WhenAny(tcs.Task, delayTask);
                token.ThrowIfCancellationRequested();
                if (finished == tcs.Task) return tcs.Task.Result;
                return null;
            }
            finally
            {
                main.Children.Remove(panel);
                capsule.SetExpanded(false);
            }
        }

        private System.Collections.Generic.List<int> DefaultModelClarifyIndices(System.Collections.Generic.List<TargetWindowChoice> candidates, int foregroundIndex)
        {
            var list = new System.Collections.Generic.List<int>();
            if (foregroundIndex >= 0) list.Add(foregroundIndex);
            for (int i = 0; i < candidates.Count && list.Count < 3; i++) if (!list.Contains(i)) list.Add(i);
            return list;
        }

        // Model-proposed non-sensitive windows auto-activate after a brief preview
        // unless foreground changed; sensitive windows or foreground changes ask
        // for one inline confirm click (never a modal window list).
        private async Task<long> ActivateModelChosenWithUi(TargetWindowChoice chosen, IntPtr before, CancellationToken token)
        {
            if (!TargetAutoSelection.IsSelectable(chosen)) return 0;
            if (TargetAutoSelection.IsAutomatic(chosen))
            {
                var autoBtns = new System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string, string>>
                {
                    new System.Collections.Generic.KeyValuePair<string, string>(T("auto_target_change"), "change"),
                    new System.Collections.Generic.KeyValuePair<string, string>(T("pick_cancel"), "cancel")
                };
                string previewText = I18n.F("bar.auto_target", CapsuleText.Safe(chosen.Title, 120));
                SetStatus("planning", previewText);
                string autoAnswer = await ShowModelPickPrompt(previewText, autoBtns, TargetWindowPicker.AutomaticPreviewMilliseconds, token);
                if (autoAnswer == "cancel") throw new TargetWindowSelectionException("pick_cancelled");
                if (autoAnswer == "change") return 0;
                token.ThrowIfCancellationRequested();
                if (autoAnswer == null)
                {
                    try
                    {
                        selectedTarget = await TargetWindowPicker.ActivateAutomatic(chosen, before, token);
                        return selectedTarget.Hwnd.ToInt64();
                    }
                    catch (TargetWindowSelectionException)
                    {
                        token.ThrowIfCancellationRequested();
                        // Foreground changed during model thinking; do not steal focus.
                    }
                }
            }

            bool sensitive = !TargetAutoSelection.IsAutomatic(chosen);
            string promptText = sensitive
                ? I18n.F("bar.model_pick_sensitive_confirm", CapsuleText.Safe(chosen.Title, 110))
                : I18n.F("bar.model_pick_confirm_switch", CapsuleText.Safe(chosen.Title, 110));
            var confirmBtns = new System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string, string>>
            {
                new System.Collections.Generic.KeyValuePair<string, string>(T("model_pick_confirm_btn"), "confirm"),
                new System.Collections.Generic.KeyValuePair<string, string>(T("auto_target_change"), "change"),
                new System.Collections.Generic.KeyValuePair<string, string>(T("pick_cancel"), "cancel")
            };
            SetStatus("pick", promptText);
            string ans = await ShowModelPickPrompt(promptText, confirmBtns, 20000, token);
            token.ThrowIfCancellationRequested();
            if (ans == null) throw new TargetWindowSelectionException("pick_timeout");
            if (ans == "cancel") throw new TargetWindowSelectionException("pick_cancelled");
            if (ans != "confirm") return 0;
            selectedTarget = await TargetWindowPicker.ActivateUserPicked(chosen, token);
            return selectedTarget.Hwnd.ToInt64();
        }

        // Model-driven target selection before any observation: only window labels
        // (app, title, screen position) are sent to the planner, never screen content.
        private async Task<long> TryModelPickTarget(CancellationToken token)
        {
            // Keep other window titles local. An ambiguous Antigravity task
            // goes to the existing on-device picker before any ACP request.
            if (saved.IsAcp && saved.AcpKind == "antigravity") return 0;
            System.Collections.Generic.List<TargetWindowChoice> candidates;
            try { candidates = TargetWindowPicker.EnumerateCandidates(token); }
            catch (OperationCanceledException) { throw; }
            catch { return 0; }
            if (candidates.Count == 0) return 0;

            var modelItems = new System.Collections.Generic.List<Json>();
            int foregroundIndex = -1;
            for (int i = 0; i < candidates.Count; i++)
            {
                var c = candidates[i];
                bool fg = c.Hwnd == selectionStartForeground;
                if (fg) foregroundIndex = i;
                modelItems.Add(new Json
                {
                    { "index", i },
                    { "app", CapsuleText.Safe(c.ProcessName ?? "", 60) },
                    { "title", CapsuleText.Safe(c.Title ?? "", 120) },
                    { "position", new[] { c.ScreenX, c.ScreenY } },
                    { "is_foreground", fg }
                });
            }

            TextPlanner.TargetRouteDecision decision;
            using (var routeCts = CancellationTokenSource.CreateLinkedTokenSource(token))
            {
                routeCts.CancelAfter(45000);
                string thinking = T("model_pick_thinking");
                SetStatus("planning", thinking);
                if (subtitle != null) subtitle.ShowMessage(thinking, "", false);
                try
                {
                    decision = await TextPlanner.ChooseTargetWindow(saved, pendingGoal, modelItems, foregroundIndex, routeCts.Token, I18n.CurrentLocale);
                }
                catch (OperationCanceledException)
                {
                    token.ThrowIfCancellationRequested();
                    return 0;
                }
                catch { return 0; }
            }
            if (decision == null) return 0;
            token.ThrowIfCancellationRequested();

            if (decision.Kind == "select")
            {
                int idx = decision.WindowIndex;
                if (idx < 0 || idx >= candidates.Count) return 0;
                var chosen = candidates[idx];
                // Never auto-select a window the user explicitly told the assistant not to use.
                if (TargetAutoSelection.IsNegatedTarget(pendingGoal, chosen)) return 0;
                return await ActivateModelChosenWithUi(chosen, selectionStartForeground, token);
            }

            var indices = decision.OptionIndices.Count >= 2 ? decision.OptionIndices : DefaultModelClarifyIndices(candidates, foregroundIndex);
            var opts = new System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string, string>>();
            foreach (int ci in indices)
            {
                if (ci < 0 || ci >= candidates.Count) continue;
                var c = candidates[ci];
                string label = CapsuleText.Safe(c.ProcessName, 24) + " · " + CapsuleText.Safe(c.Title, 50) + " [" + c.ScreenX + "," + c.ScreenY + "]";
                opts.Add(new System.Collections.Generic.KeyValuePair<string, string>(label, ci.ToString()));
            }
            if (opts.Count == 0) return 0;
            opts.Add(new System.Collections.Generic.KeyValuePair<string, string>(T("pick_cancel"), "cancel"));
            SetStatus("pick", decision.Question);
            string answer = await ShowModelPickPrompt(decision.Question, opts, 20000, token);
            if (answer == null) throw new TargetWindowSelectionException("pick_timeout");
            if (answer == "cancel") throw new TargetWindowSelectionException("pick_cancelled");
            int chosenIdx = int.Parse(answer);
            if (chosenIdx < 0 || chosenIdx >= candidates.Count) return 0;
            token.ThrowIfCancellationRequested();
            selectedTarget = await TargetWindowPicker.ActivateUserPicked(candidates[chosenIdx], token);
            return selectedTarget.Hwnd.ToInt64();
        }

        private async void Begin(bool resuming)
        {
            if (!MasterAllowsWork() || cancel != null || unconfirmedStop!=null || decliningIncoming) return;
            if (!resuming && voiceQuestionPending) { RefreshQuestionDraft(); return; }
            string entered = instruction.Text ?? "";
            bool editedIncoming = incoming != null && questionDraftRevision != incomingDraftRevision;
            string goal = resuming ? pendingGoal : entered.Trim();
            if (String.IsNullOrWhiteSpace(goal)) return;
            if(HasPrivateText(goal)){ SetStatus("invalid",I18n.T("v46.sensitive"));return; }
            string plannerFailure; var currentPlanner = PlannerSettings.ResolveEffective(out plannerFailure);
            if (currentPlanner == null) { SetStatus("configure", I18n.T(plannerFailure)); return; }
            if (resuming && !PlannerSettings.SameRoute(saved, currentPlanner)) { ResetPausedTask(true); SetStatus("configure", I18n.T("model_connection.route_changed")); return; }
            if (!resuming) { if (!PlannerSettings.SameRoute(saved, currentPlanner)) { conversation.Clear(); if (incoming != null) { DiscardIncomingRequest(); SetStatus("configure", I18n.T("model_connection.route_changed")); return; } } saved = currentPlanner; }
            if (!saved.Valid()) { SetStatus("configure", I18n.T("model_connection.invalid")); return; }
            if (!Excluded()) { SetStatus("excluded"); return; }
            if (subtitle != null && subtitleSettings.Enabled && !subtitle.IsCaptureExcluded())
            {
                subtitle.ShowMessage("", "", false);
            }
            if(!resuming)
            {
                // Incoming requests require the existing explicit picker. The
                // automatic path is only for a locally submitted instruction.
                allowAutomaticTarget=incoming==null;
                selectionStartForeground=GetForegroundWindow();
                selectionForeground=selectionStartForeground==capsuleHwnd?
                    (TargetWindowPicker.Fresh(draftForegroundTick)?draftForeground:null):
                    TargetWindowPicker.CaptureForeground();
                draftForeground=null;draftForegroundTick=0;
            }
            capsule.SetExpanded(false);
            ClearClarify();
            if (!resuming)
            {
                if (taskPaused) ResetPausedTask();
                var imagePolicy = allowAutomaticTarget ? SidekickPage.ConfirmDestination(saved,null) : null;
                imageRevision = imagePolicy!=null && imagePolicy.ImageAllowed==true && SidekickPage.ReceivesImages(saved)
                    && imagePolicy.ImageRoute==saved.PlannerId ? imagePolicy.ImageRevision : null;
                currentTaskIdentity = new object();
                checkpointKey=Guid.NewGuid().ToString("N");
                checkpointGoal=System.Text.RegularExpressions.Regex.IsMatch(goal,"打开|启动|open|launch",System.Text.RegularExpressions.RegexOptions.IgnoreCase)?"open":
                    goal.Contains("输入")?"input":goal.Contains("滚动")?"scroll":goal.Contains("点")?"click":"task";
                pendingGoal = goal;
                stepHistory.Clear();
                currentStepIndex = 0;
                currentTotalSteps = 0;
                targetHwnd = 0;
                selectedTarget = null;
                if (sidekickSettings == null || sidekickSettings.ReplayEnabled)
                {
                    SidekickReplayStore.SchedulePrune(sidekickSettings != null ? sidekickSettings.LogRetentionDays : 14);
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
            pickTimedOut = false;
            resumeBtn.Visibility = Visibility.Collapsed;
            start.IsEnabled = settings.IsEnabled = false;
            instruction.IsEnabled = true;
            if (!resuming) instruction.Clear();
            int clearedDraftRevision=questionDraftRevision;
            pause.IsEnabled = stop.IsEnabled = true;
            polling = null;
            proposal = null;
            string presentedRequestId = !resuming && saved.IsAgent && saved.Model == incomingPairingCode ? incomingRequestId : null;
            DiscardIncomingRequest();
            var incomingSubmission = presentedRequestId == null ? null :
                new SidekickIncomingSubmission(editedIncoming ? entered : null, questionDraftRevision);
            lastApprovalSignature = "";
            cancel = new CancellationTokenSource();
            stopRequired = false;
            lastState = "rejected";
            detail = "";
            var completion = new TaskCompletionSource<bool>();
            runCompletion = completion;
            try {
                ProgressCaption("received", cancel.Token);
                await RunMultiStep(goal, resuming, cancel.Token, presentedRequestId, incomingSubmission);
                await Finish(incomingSubmission);
                if (pickTimedOut && !closing && !stopRequired && unconfirmedStop==null && !CaptureFailed)
                {
                    // Selection timed out before Observe: no action was sent.
                    // Preserve the user's text, not an unedited inbox request (which
                    // remains for the original inbox owner). Never overwrite a new draft.
                    if (!resuming && presentedRequestId==null && questionDraftRevision==clearedDraftRevision &&
                        String.IsNullOrEmpty(instruction.Text) && !voiceQuestionPending) instruction.Text=entered;
                    capsule.SetExpanded(true);
                }
            } finally {
                runCompletion = null;
                completion.TrySetResult(true);
            }
        }

        private Task polling;
        private string detail;
        private string customResultText;
        private string currentGuideNonce;

        private void ResolveGuide(bool approved)
        {
            // Keep the layout pinned until the backend consumes the physical
            // click receipt. The waiting routine owns its teardown.
            var pending = guideDecision;
            if (pending != null) pending.TrySetResult(approved);
        }

        private static bool GuideViewportContains(Button button)
        {
            if (button.ActualWidth <= 0 || button.ActualHeight <= 0) return false;
            // The whole button, not its clipped WPF layout rectangle, must be
            // inside every scrolling/clipping ancestor. Scroll cannot silently
            // move a different control beneath an already admitted rectangle.
            try
            {
                var bounds = new Rect(0, 0, button.ActualWidth, button.ActualHeight);
                for (DependencyObject parent = VisualTreeHelper.GetParent(button); parent != null;
                    parent = VisualTreeHelper.GetParent(parent))
                {
                    var ancestor = parent as Visual;
                    if (ancestor == null) return false;
                    var relative = button.TransformToAncestor(ancestor).TransformBounds(bounds);
                    var element = parent as FrameworkElement;
                    if (element != null && (element is ScrollContentPresenter || element.ClipToBounds || element is Window)
                        && !new Rect(new Point(), element.RenderSize).Contains(relative)) return false;
                    var clip = VisualTreeHelper.GetClip(ancestor);
                    if (clip != null && !clip.FillContains(new RectangleGeometry(relative))) return false;
                }
                return true;
            }
            catch (InvalidOperationException) { return false; }
        }

        private static int[] GuideButtonBounds(Button button)
        {
            if (!button.IsVisible || !GuideViewportContains(button)) return null;
            try
            {
                var a = button.PointToScreen(new Point(0, 0));
                var b = button.PointToScreen(new Point(button.ActualWidth, button.ActualHeight));
                var pixels = new int[] { (int)Math.Ceiling(a.X), (int)Math.Ceiling(a.Y),
                    (int)Math.Floor(b.X), (int)Math.Floor(b.Y) };
                return pixels[2] > pixels[0] && pixels[3] > pixels[1] ? pixels : null;
            }
            catch (InvalidOperationException) { return null; }
        }

        private static bool SameGuideBounds(int[] before, int[] after)
        {
            if (before == null || after == null) return false;
            for (int i = 0; i < 4; i++) if (before[i] != after[i]) return false;
            return true;
        }

        private static string GuideActionSummary(GuideCandidate action)
        {
            return action.SummaryArg == null ? T(action.SummaryKey) : I18n.F("bar." + action.SummaryKey, action.SummaryArg);
        }

        // Returns "confirm", "cancel", "stale", or "unavailable". The absence of a
        // usable overlay is never confirmation. The actual authorization gate is separate.
        private async Task<string> WaitForGuideConfirmation(Json view, object snapshot, PlanTurnResult turn, string speak, CancellationToken token)
        {
            if (session == null) return "unavailable";
            var action = GuideCandidate.Derive(view, turn.CandidateJson);
            if (action == null) return "unavailable";
            string summary = GuideActionSummary(action);
            var pinnedTarget = new IntPtr(targetHwnd);
            MonitorPlacement.RECT initialRect;
            if (!MonitorPlacement.GetWindowRect(pinnedTarget, out initialRect)
                || !GuideCandidate.Contains(new[] { initialRect.Left, initialRect.Top, initialRect.Right, initialRect.Bottom }, action.Viewport))
                return "unavailable";

            // The annotation is optional; the physical confirmation panel and
            // target freshness checks are not.
            bool drawGuide = sidekickSettings == null || sidekickSettings.GuideEnabled;
            if (drawGuide)
            {
                if (guideOverlay == null) return "unavailable";
                if (!guideOverlay.ShowCandidate(pinnedTarget, action, summary))
                {
                    guideOverlay.ClearGuide();
                    return "unavailable";
                }
            }
            int[] yes = null, no = null;
            Func<bool> targetIsFresh = delegate
            {
                MonitorPlacement.RECT currentRect;
                return targetHwnd == pinnedTarget.ToInt64() && GetForegroundWindow() == pinnedTarget
                    && MonitorPlacement.GetWindowRect(pinnedTarget, out currentRect)
                    && currentRect.Left == initialRect.Left && currentRect.Top == initialRect.Top
                    && currentRect.Right == initialRect.Right && currentRect.Bottom == initialRect.Bottom
                    && (!drawGuide || (guideOverlay != null && !guideOverlay.IsTargetMoved()))
                    && SameGuideBounds(yes, GuideButtonBounds(confirmGuideBtn))
                    && SameGuideBounds(no, GuideButtonBounds(cancelGuideBtn));
            };

            var guideSession = session;
            string nonce = null;
            bool confirmed = false;
            var pendingGuide = new TaskCompletionSource<bool>();
            guideDecision = pendingGuide;
            Func<Task<string>> wait = async delegate
            {
                confirmGuideBtn.IsEnabled = cancelGuideBtn.IsEnabled = false;
                guideActionText.Text = summary;
                guideConfirmPanel.Visibility = Visibility.Visible;
                capsule.SetExpanded(true);
                SetStatus("waiting", StepPrefix() + T("guide_waiting"));
                if (subtitle != null) subtitle.ShowPrivateMessage(summary, StepBadge());
                // Expand, scroll the buttons into view and finish the queued
                // placement/layout work before submitting physical rectangles.
                guideConfirmPanel.BringIntoView();
                await Dispatcher.InvokeAsync(new Action(delegate { UpdateLayout(); ClampCapsule(); UpdateLayout(); }),
                    System.Windows.Threading.DispatcherPriority.Loaded);
                EnsurePinnedPlanner(token);
                yes = GuideButtonBounds(confirmGuideBtn);
                no = GuideButtonBounds(cancelGuideBtn);
                if (yes == null || no == null || !Excluded()) return "unavailable";
                if (!targetIsFresh()) return "stale";
                Json begin;
                using (var deadline = CancellationTokenSource.CreateLinkedTokenSource(token))
                {
                    deadline.CancelAfter(TimeSpan.FromSeconds(5));
                    begin = await guideSession.Call("guide_begin", deadline.Token, new Json {
                        { "snapshot", snapshot }, { "candidate", turn.CandidateJson },
                        { "buttons", new Json { { "confirm", yes }, { "cancel", no } } }
                    });
                }
                CaptureAttemptTiming(begin);
                if (Convert.ToString(begin["state"]) != "guide_waiting" || !begin.ContainsKey("guide_nonce"))
                    return staleCause != null || Convert.ToString(begin["state"]) == "stale" ? "stale" : "unavailable";
                nonce = Convert.ToString(begin["guide_nonce"]);
                EnsurePinnedPlanner(token);
                if (!targetIsFresh()) return "stale";
                confirmGuideBtn.IsEnabled = cancelGuideBtn.IsEnabled = true;
                while (!pendingGuide.Task.IsCompleted)
                {
                    EnsurePinnedPlanner(token);
                    if (staleCause != null || !targetIsFresh())
                    {
                        if (subtitle != null) subtitle.ShowMessage(I18n.T("bar.guide_stale"), StepBadge(), false);
                        return "stale";
                    }
                    await Task.WhenAny(pendingGuide.Task, Task.Delay(150, token));
                }
                EnsurePinnedPlanner(token);
                if (!targetIsFresh()) return "stale";
                Json reply;
                using (var deadline = CancellationTokenSource.CreateLinkedTokenSource(token))
                {
                    deadline.CancelAfter(TimeSpan.FromSeconds(5));
                    reply = await guideSession.Call("guide_decision", deadline.Token, new Json {
                        { "guide_nonce", nonce }, { "decision", pendingGuide.Task.Result ? "confirm" : "cancel" }
                    });
                }
                EnsurePinnedPlanner(token);
                if (!pendingGuide.Task.Result)
                    return Convert.ToString(reply["state"]) == "guide_ended" ? "cancel" : "unavailable";
                CaptureAttemptTiming(reply);
                if (Convert.ToString(reply["state"]) == "stale" || staleCause != null) return "stale";
                if (Convert.ToString(reply["state"]) != "guide_confirmed") return "unavailable";
                confirmed = true;
                if (!targetIsFresh()) return "stale";
                currentGuideNonce = nonce;
                return "confirm";
            };
            string result = "unavailable";
            Exception failure = null;
            // C# 5 does not allow awaiting in a catch/finally. Capture the
            // outcome first, then revoke the unconfirmed gate before returning.
            try { result = await wait(); }
            catch (Exception ex) { failure = ex; }
            if (guideDecision == pendingGuide) guideDecision = null;
            // Hide the controls immediately. Stop already owns retirement, so an
            // interrupted Guide must not wait for a separate end request.
            guideConfirmPanel.Visibility = Visibility.Collapsed;
            guideActionText.Text = "";
            confirmGuideBtn.IsEnabled = cancelGuideBtn.IsEnabled = false;
            if (guideOverlay != null) guideOverlay.ClearGuide();
            if (!confirmed && nonce != null && !token.IsCancellationRequested)
            {
                using (var deadline = CancellationTokenSource.CreateLinkedTokenSource(token))
                {
                    deadline.CancelAfter(TimeSpan.FromSeconds(2));
                    try
                    {
                        await guideSession.Call("guide_decision", deadline.Token,
                            new Json { { "guide_nonce", nonce }, { "decision", "end" } });
                    }
                    catch (Exception ex) { if (failure == null) failure = ex; }
                }
            }
            // Only CloseActiveStep/Finish with a valid retirement receipt permits
            // further observations. A timeout here never means the gate retired.
            if (failure != null) System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(failure).Throw();
            return result;
        }

        private bool ShouldConfirmWithGuide()
        {
            if (allowAutomaticTarget && !saved.IsAgent && sidekickSettings != null && sidekickSettings.DirectControl) return false;
            // The persisted control-console policy is the only source of truth.
            return true;
        }

        // Both initial and relocated candidates must cross this same barrier.
        // A missing Guide is a recoverable pause, not permission to execute.
        private async Task<string> ConfirmCandidate(Json view, object snapshot, PlanTurnResult turn, string speak, CancellationToken token)
        {
            currentGuideNonce = null;
            if (ShouldConfirmWithGuide())
            {
                var decision = await WaitForGuideConfirmation(view, snapshot, turn, speak, token);
                EnsurePinnedPlanner(token);
                if (decision == "confirm") return decision;
                await CloseActiveStep();
                EnsurePinnedPlanner(token);
                if (decision == "unavailable")
                {
                    lastState = "paused";
                    taskPaused = true;
                    customResultText = T("guide_unavailable");
                    capsule.SetExpanded(true);
                    if (subtitle != null) subtitle.ShowMessage(customResultText, StepBadge(), true);
                }
                else if (decision != "stale")
                {
                    lastState = "stopped";
                    if (subtitle != null) subtitle.ShowStopped();
                }
                return decision;
            }
            EnsurePinnedPlanner(token);
            if (subtitle != null)
            {
                var action = GuideCandidate.Derive(view, turn.CandidateJson);
                // Even with Guide preview disabled, keep candidate text out of subtitles.
                if(action==null)subtitle.ShowMessage(T("executing"),StepBadge(),false);
                else subtitle.ShowPrivateMessage(GuideActionSummary(action),StepBadge(),false);
            }
            return "confirm";
        }

        private Json batchView;
        private System.Collections.Generic.List<string> batchCandidates;
        private int highlightedIndex;

        private async Task<Json> ExecuteTurn(Json view, object snapshot, PlanTurnResult turn, bool batch, CancellationToken token)
        {
            Json result = null;
            try
            {
                if (!ShouldConfirmWithGuide())
                {
                    if (batch)
                    {
                        batchView = view;
                        batchCandidates = turn.ActionsJson;
                        highlightedIndex = 0;
                    }
                    await PreviewGuide(view, batch ? turn.ActionsJson[0] : turn.CandidateJson, token);
                }
                EnsurePinnedPlanner(token);
                var fields = new Json { { "snapshot", snapshot }, { "guide_nonce", currentGuideNonce } };
                if (batch) fields["candidates"] = turn.ActionsJson;
                else fields["candidate"] = turn.CandidateJson;
                result = await session.Call(batch ? "execute_batch" : "execute", token, fields);
                return result;
            }
            finally
            {
                batchView = null;
                batchCandidates = null;
                if (guideOverlay != null)
                {
                    object state;
                    if (token.IsCancellationRequested || result == null || !result.TryGetValue("state", out state)
                        || Equals(state, "stopped") || Equals(state, "paused")) guideOverlay.ClearGuide();
                    else guideOverlay.FadeGuide();
                }
            }
        }

        private async Task PreviewGuide(Json view, string candidate, CancellationToken token)
        {
            if (guideOverlay == null || sidekickSettings == null || !sidekickSettings.GuideEnabled) return;
            if (!sidekickSettings.DirectControl) return;
            var action = GuideCandidate.Derive(view, candidate);
            if (action == null) { guideOverlay.ClearGuide(); return; }
            string summary = GuideActionSummary(action);
            guideOverlay.SetAccentColor(sidekickSettings.GuideColor);
            if (guideOverlay.ShowCandidate(new IntPtr(targetHwnd), action, summary))
            {
                if (subtitle != null) subtitle.ShowPrivateMessage(summary, StepBadge(), false);
                await Task.Delay(16, token);
            }
            else guideOverlay.ClearGuide();
        }

        private static bool SemanticCandidate(string candidateJson)
        {
            try
            {
                var parsed = new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<Json>(candidateJson);
                return parsed != null && parsed.ContainsKey("invoke_element_ref");
            }
            catch { return false; }
        }

        private static bool CandidateRefExists(Json view, string candidateJson)
        {
            if (string.IsNullOrWhiteSpace(candidateJson)) return false;
            try
            {
                var parsed = new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<Json>(candidateJson);
                if (parsed == null) return false;
                bool semantic = parsed.ContainsKey("invoke_element_ref");
                if (!semantic && !parsed.ContainsKey("element_ref")) return true;
                string targetRef = Convert.ToString(parsed[semantic ? "invoke_element_ref" : "element_ref"]);
                if (view == null || !view.ContainsKey("controls")) return false;
                var list = view["controls"] as System.Collections.IList;
                if (list == null) return false;
                for (int i = 0; i < list.Count; i++)
                {
                    var item = list[i] as Json;
                    if (item != null && item.ContainsKey("element_ref") && Convert.ToString(item["element_ref"]) == targetRef)
                        return !semantic || (item.ContainsKey("role") && Equals(item["role"], "Button"));
                }
                return false;
            }
            catch { return true; }
        }

        private static bool ViewMatchesPin(Json view,TargetWindowChoice pin)
        {
            object title;
            return pin!=null && view!=null && view.TryGetValue("title",out title) && title is string &&
                Equals((string)title,pin.Title) && TargetWindowPicker.IsCurrent(pin,true);
        }

        private async Task<PlanTurnResult> TryZoomRelocate(
            Json snapshot, string goal, string targetHint, int[] searchRegion, TargetWindowChoice targetPin, CancellationToken token)
        {
            if (sidekickSettings != null && !sidekickSettings.RelocateOnFail) return null;
            if (saved.IsAgent) return null;
            var relocationClock = System.Diagnostics.Stopwatch.StartNew();
            try
            {
            if (subtitle != null) subtitle.ShowMessage(I18n.T("bar.zoom_search"), StepBadge(), false);
            var region = (searchRegion != null && searchRegion.Length == 4)
                ? searchRegion
                : new int[] { 200, 200, 800, 800 };
            lastZoomShot = "";
            EnsurePinnedPlanner(token);
            if(!TargetWindowPicker.IsCurrent(targetPin,true)){staleCause="window_changed";lastState="stale";throw new OperationCanceledException();}
            EnsurePinnedPlanner(token);
            var zoomReply = await session.Call("zoom_observe", token, new Json { { "region", region } });
            CaptureAttemptTiming(zoomReply);
            EnsurePinnedPlanner(token);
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
            EnsurePinnedPlanner(token);
            if(!ViewMatchesPin(zoomView,targetPin)){staleCause="window_changed";lastState="stale";throw new OperationCanceledException();}
            var requestClock = System.Diagnostics.Stopwatch.StartNew();
            PlanTurnResult relocated;
            try { relocated = await TextPlanner.RelocateInZoom(saved, goal, targetHint, zoomView, roiArr, token, I18n.CurrentLocale); }
            finally { AddAttemptTiming("relocation_planner_request_ms", requestClock.Elapsed.TotalMilliseconds); }
            EnsurePinnedPlanner(token);
            return relocated;
            }
            finally { AddAttemptTiming("relocation_total_wall_ms", relocationClock.Elapsed.TotalMilliseconds); }
        }

        private void RejectUnsentSelection(bool resuming,SidekickIncomingSubmission incomingSubmission,string reason)
        {
            // Never re-fill a goal which may already have launched a process.
            pickTimedOut=!launchSent;
            if(launchSent && reason=="pick_stale")reason="unknown";
            lastState=resuming ? "paused" : "failed";
            taskPaused=resuming;
            customResultText=T(reason);
            if(incomingSubmission!=null)incomingSubmission.RecordPreSendSelectionTimeout();
        }

        private async Task<bool> ReobserveStale(CancellationToken token)
        {
            lastState = "stale";
            await CloseActiveStep();
            if (GetForegroundWindow() == capsuleHwnd && Excluded() &&
                (staleCause == "foreground_changed" || staleCause == "guide_target_moved" || staleCause == "window_changed")) {
                staleCause = "capsule_focus";
                for (int i=0; i<6 && GetForegroundWindow()==capsuleHwnd; ++i)
                    await Task.Delay(25,token);
            }
            EnsurePinnedPlanner(token);
            bool current = TargetWindowPicker.IsCurrent(selectedTarget,false);
            if (!current && staleCause != "capsule_focus") staleCause = "foreground_changed";
            FlushAttemptTiming("stale");
            return current && !saved.IsAgent && (staleCause == "focus_changed" || staleCause == "geometry_changed"
                || staleCause == "window_changed" || staleCause == "deadline_expired" || staleCause == "guide_target_moved"
                || staleCause == "capsule_focus" || staleCause == "control_changed" || staleCause == "stale_observation");
        }
        private async Task RunMultiStep(string goal, bool resuming, CancellationToken token, string presentedRequestId, SidekickIncomingSubmission incomingSubmission)
        {
            customResultText = null;
            AcpAgentClient.TaskSession prepared = null;
            bool singlesOnly = false;
            // Cover selection and gaps between per-step native guards as well.
            var escapeWatch = new System.Windows.Threading.DispatcherTimer(System.Windows.Threading.DispatcherPriority.Input);
            escapeWatch.Interval = TimeSpan.FromMilliseconds(25);
            escapeWatch.Tick += delegate {
                if (!token.IsCancellationRequested && (GetAsyncKeyState(0x1B) & 0x8000) != 0)
                    Interrupt("stop");
            };
            escapeWatch.Start();
            try
            {
                var pendingHub = ProbeHub();
                if (saved.IsAcp && saved.AcpKind == "antigravity" && !saved.Pixels)
                    prepared = standby.Take(saved, token);
                else standby.Dispose();
                var hub = await pendingHub;
                token.ThrowIfCancellationRequested();
                if (hub == null)
                {
                    lastState = "offline"; // No observe was sent.
                    if (incomingSubmission != null) incomingSubmission.RecordPreSendOffline();
                    return;
                }
                int port = hub.Port;
                string bearer = hub.Bearer;
                if(!await StartListener(port,bearer,token)){lastState="paused";customResultText=I18n.T("v46.micfailed");return;}
                ProgressCaption("locating", token);
                // Negotiate support before starting the 15-second picker; older
                // runtimes cannot ignore a pin and silently admit an observe.
                try
                {
                    using(var protocolDeadline=CancellationTokenSource.CreateLinkedTokenSource(token))
                    {
                        protocolDeadline.CancelAfter(2000);
                        var protocol=await new TextPlanner(port,bearer).Call("pinned_target_protocol",protocolDeadline.Token);
                        if(protocol==null || !protocol.ContainsKey("state") || !Equals(protocol["state"],"ready") || !protocol.ContainsKey("version") || !Equals(protocol["version"],2))
                        {RejectUnsentSelection(resuming,incomingSubmission,"pick_protocol");return;}
                    }
                }
                catch(OperationCanceledException){if(token.IsCancellationRequested)throw;RejectUnsentSelection(resuming,incomingSubmission,"pick_protocol");return;}
                catch{RejectUnsentSelection(resuming,incomingSubmission,"pick_protocol");return;}
                launchSent=false;
                openOnlyName=null;
                appLauncher=new TextPlanner(port,bearer);
                if (!resuming || targetHwnd == 0)
                {
                    try { targetHwnd = await PickTarget(token); }
                    catch(TargetWindowSelectionException ex)
                    {
                        RejectUnsentSelection(resuming,incomingSubmission,ex.MessageKey);
                        return;
                    }
                }
                else
                {
                    try { await TargetWindowPicker.Resume(selectedTarget,token); }
                    catch(TargetWindowSelectionException ex) { RejectUnsentSelection(true,incomingSubmission,ex.MessageKey);return; }
                }
                token.ThrowIfCancellationRequested();
                if(selectedTarget==null || selectedTarget.Hwnd.ToInt64()!=targetHwnd || !TargetWindowPicker.IsCurrent(selectedTarget,!resuming))
                {
                    RejectUnsentSelection(resuming,incomingSubmission,"pick_stale");
                    return;
                }
                if(openOnlyName!=null)
                {
                    taskCompleted=true;
                    lastState="done";
                    customResultText=I18n.F("bar.opened",CapsuleText.Safe(openOnlyName,80));
                    if(subtitle!=null)subtitle.ShowMessage(customResultText,StepBadge(),false);
                    return;
                }
                // The chosen target can now be observed. Keep the capsule out of
                // model capture and preserve the backend's real 0x11 HWND guard
                // until the exact observation/session retires. Picking stays visible.
                if (!ApplyCapturePolicy(true)) { lastState = "excluded"; return; }
                token.ThrowIfCancellationRequested();
                if (subtitle != null)
                {
                    subtitle.AttachTargetWindow(new IntPtr(targetHwnd));
                    subtitle.ShowMessage(resuming ? I18n.T("bar.resume_observe") : I18n.T("bar.initial_observe"), StepBadge(), false);
                }

                int maxSteps = (sidekickSettings != null && sidekickSettings.MaxSteps >= 1) ? sidekickSettings.MaxSteps : 12;
                int retries = 0;
                for (int iteration = 0; iteration < maxSteps + retries; iteration++)
                {
                    token.ThrowIfCancellationRequested();
                    EnsurePinnedPlanner(token);
                    var pinnedSession = new TextPlanner(port, bearer);
                    FlushAttemptTiming(lastState ?? "unknown");
                    attemptTiming = new SidekickAttemptTiming();
                    staleCause = null;
                    SetStatus("observing", StepPrefix() + T("observing"));
                    var fields = new Json
                    {
                        { "hwnd", targetHwnd },
                        { "capsule_hwnd", capsuleHwnd.ToInt64() },
                        { "pixels", imageRevision!=null },
                        { "planner_id", saved.PlannerId },
                        { "takeover_pause", ShouldConfirmWithGuide() || sidekickSettings.HumanTakeoverPause },
                        { "confirm_mode", sidekickSettings != null ? sidekickSettings.HighRiskConfirmMode : "dialog" },
                        { "guide_required", ShouldConfirmWithGuide() }
                    };
                    CheckpointFields(fields);
                    if(imageRevision!=null)fields["image_revision"]=imageRevision;
                    if (!ShouldConfirmWithGuide()) {
                        fields["direct_revision"] = sidekickSettings.DirectRevision;
                        if(sidekickSettings.WholeDesktop)fields["desktop_session_id"]=SidekickSettings.Session;
                    }
                    if (!string.IsNullOrEmpty(activeReplayTaskId))
                    {
                        fields["replay_task_id"] = activeReplayTaskId;
                        fields["replay_step_index"] = replayStepSeq + 1;
                    }
                    if (saved.IsAgent)
                    {
                        fields["code"] = saved.Model;
                        fields["instruction"] = goal;
                        if (iteration == 0 && presentedRequestId != null)
                            fields["request_id"] = presentedRequestId;
                    }
                    EnsurePinnedPlanner(token);
                    var targetPin=TargetWindowPicker.ObservationPin(selectedTarget,iteration==0 && !resuming);
                    if(targetPin==null)
                    {
                        if(iteration==0)RejectUnsentSelection(resuming,incomingSubmission,"pick_stale");
                        else { staleCause="foreground_changed"; lastState="stale"; }
                        return;
                    }
                    fields["target_identity"]=targetPin.ToProtocolFields();
                    // Do not yield between the final cancellation check, first
                    // send and publishing the frame to the stop handlers.
                    var admission = SidekickObserveAdmission.Start(token,
                        observeToken => pinnedSession.Call("observe_pinned", observeToken, fields),
                        (request, retireToken) => pinnedSession.Call(request, retireToken));
                    observeAdmission = admission;
                    session = pinnedSession;
                    stepPollCancel = CancellationTokenSource.CreateLinkedTokenSource(token);
                    polling = Poll(pinnedSession, stepPollCancel.Token);
                    var snapshot = await admission.Observation;
                    CaptureAttemptTiming(snapshot);
                    string observeState = (string)snapshot["state"];
                    if (iteration == 0 && incomingSubmission != null)
                    {
                        object rawUnknown, rawExpired;
                        bool unknown = snapshot.TryGetValue("unknown", out rawUnknown) && !Equals(rawUnknown, false);
                        bool expired = snapshot.TryGetValue("request_expired", out rawExpired) && Equals(rawExpired, true);
                        incomingSubmission.RecordFirstObserveReply(observeState, unknown, expired);
                    }
                    EnsurePinnedPlanner(token);
                    if (observeState != "planning")
                    {
                        lastState = observeState;
                        if (observeState == "stale" && !snapshot.ContainsKey("request_expired") &&
                            (!snapshot.ContainsKey("unknown") || Equals(snapshot["unknown"],false)) &&
                            retries < 2 && await ReobserveStale(token)) { retries++; continue; }
                        if (observeState == "paused") customResultText = PauseCaption(snapshot);
                        return;
                    }
                    if(!snapshot.ContainsKey("target_identity_verified") || !Equals(snapshot["target_identity_verified"],true)) {lastState="invalid";customResultText=T("pick_protocol");return;}
                    var view = snapshot["view"] as Json;
                    if (!Excluded()) { lastState="excluded"; return; }
                    if (!ViewMatchesPin(view,targetPin)) {
                        staleCause = "window_changed";
                        if (retries < 2 && await ReobserveStale(token)) { retries++; continue; }
                        return;
                    }
                    if (singlesOnly || maxSteps + retries - iteration < 2) view["batch_allowed"] = false;
                    questionObservedSession = pinnedSession; questionObservedPin=targetPin;
                    // A recent target is a local identity hint, not a lease.
                    // Only remember an actually admitted observation, and each
                    // new task still goes through the authorization gate.
                    if(allowAutomaticTarget){recentTarget=targetPin;recentTargetTick=TargetWindowPicker.CaptureTimestamp();}
                    SetStatus("planning", StepPrefix() + T("planning"));
                    EnsurePinnedPlanner(token);
                    // The authorized frame may have become stale during the IPC/UI
                    // handoff. Recheck the actual full selected identity before
                    // giving any observation or its instruction to a model.
                    if(!ViewMatchesPin(view,targetPin) || staleCause != null){
                        staleCause = staleCause ?? "window_changed";
                        if (retries < 2 && await ReobserveStale(token)) { retries++; continue; }
                        return;
                    }
                    if(!resuming && iteration==0 && view!=null)conversation.Add("user",goal);
                    PlanTurnResult turn;
                    var plannerClock = System.Diagnostics.Stopwatch.StartNew();
                    bool pairedPlanner = saved.IsAgent;
                    double plannerRequestMs = -1;
                    try
                    {
                    if (saved.IsAgent)
                    {
                        proposal = null;
                        while (proposal == null) { EnsurePinnedPlanner(token); await Task.Delay(50, token); }
                        EnsurePinnedPlanner(token);
                        turn = TextPlanner.ParseTurnResult(proposal);
                    }
                    else
                    {
                        long firstChunkMs = -1, firstActionMs = -1;
                        var first=new TextPlanner.FirstAction();
                        var sentClock=new System.Diagnostics.Stopwatch();
                        Task<Json> preflight=null;
                        turn = await TextPlanner.PlanPreparedStep(saved, goal, view, stepHistory, conversation, token, I18n.CurrentLocale, prepared,
                            delegate { Interlocked.CompareExchange(ref firstChunkMs, plannerClock.ElapsedMilliseconds, -1); },
                            delegate(string raw) { first.Feed(raw,delegate(string candidate){
                                if(!sentClock.IsRunning || !CandidateRefExists(view,candidate))return;
                                firstActionMs=sentClock.ElapsedMilliseconds;
                                preflight=pinnedSession.Call("preflight",token,new Json{{"snapshot",snapshot["snapshot"]},{"candidate",candidate}});
                            }); },delegate {sentClock.Restart();});
                        if(preflight!=null){
                            var checkedAction=await preflight;
                            if(!Equals(checkedAction["state"],"checked") || turn.Mode!="step" || first.Candidate!=turn.CandidateJson)
                                throw new InvalidDataException("Action envelope changed.");
                            AddAttemptTiming("prompt_send_to_first_action_ms",firstActionMs);
                        }
                        if (firstChunkMs >= 0) AddAttemptTiming("planner_first_chunk_ms", firstChunkMs);
                    }
                    }
                    finally
                    {
                        // The elapsed route round trip may fail or cancel; it never implies a completed model reply.
                        plannerRequestMs = plannerClock.Elapsed.TotalMilliseconds;
                        AddAttemptTiming(pairedPlanner ? "paired_planner_wait_ms" : "planner_request_ms", plannerRequestMs);
                    }
                    questionObservedSession = null; questionObservedPin=null;
                    RefreshQuestionDraft();
                    token.ThrowIfCancellationRequested();
                    EnsurePinnedPlanner(token);

                    if (staleCause != null) {
                        if (retries < 2 && await ReobserveStale(token)) { retries++; continue; }
                        return;
                    }
                    if (turn.StepIndex > 0) currentStepIndex = turn.StepIndex;
                    else currentStepIndex = stepHistory.Count + 1;
                    if (turn.TotalSteps > 0) currentTotalSteps = Math.Max(currentTotalSteps, turn.TotalSteps);

                    if (turn.Mode == "answer")
                    {
                        // Pure Q&A: zero desktop actions.
                        await CloseActiveStep();
                        EnsurePinnedPlanner(token);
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
                        EnsurePinnedPlanner(token);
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
                        EnsurePinnedPlanner(token);
                        conversation.Add("assistant", turn.Speech);
                        string evidenceText = BuildEvidenceReport(turn.Evidence);
                        if (!string.IsNullOrWhiteSpace(evidenceText)) SetDetail(evidenceText, true);
                        if (subtitle != null) subtitle.ShowMessage(string.IsNullOrWhiteSpace(turn.Speech) ? T("done") : turn.Speech, StepBadge(), false);
                        lastState = "done";
                        customResultText = (string.IsNullOrWhiteSpace(turn.Speech) ? T("done") : turn.Speech) + detail;
                        taskCompleted = true;
                        return;
                    }

                    bool rescuedThisStep = false;
                    if (turn.Mode == "step" && SemanticCandidate(turn.CandidateJson) && !CandidateRefExists(view, turn.CandidateJson))
                    {
                        await CloseActiveStep();
                        lastState = "semantic_unsupported";
                        customResultText = I18n.T("bar.semantic_unsupported");
                        return;
                    }
                    if ((turn.Mode == "locate_failed" || (turn.Mode == "step" && !CandidateRefExists(view, turn.CandidateJson)))
                        && sidekickSettings != null && sidekickSettings.RelocateOnFail && !saved.IsAgent)
                    {
                        string hint = string.IsNullOrWhiteSpace(turn.TargetHint) ? I18n.T("bar.target_control") : turn.TargetHint;
                        var relocated = await TryZoomRelocate(snapshot, goal, hint, turn.SearchRegion, targetPin, token);
                        EnsurePinnedPlanner(token);
                        if (relocated != null && relocated.Mode == "step" && !string.IsNullOrWhiteSpace(relocated.CandidateJson))
                        {
                            turn = relocated;
                            view = snapshot["view"] as Json;
                            rescuedThisStep = true;
                            if (subtitle != null) subtitle.ShowMessage(I18n.T("bar.zoom_found"), StepBadge(), false);
                        }
                        else
                        {
                            await CloseActiveStep();
                        EnsurePinnedPlanner(token);
                            string notFoundMsg = I18n.F("bar.zoom_missing_named", SubtitleSanitizer.Sanitize(hint, 28));
                            if (!string.IsNullOrEmpty(activeReplayTaskId))
                            {
                                replayStepSeq++;
                                SidekickReplayStore.AppendStep(activeReplayTaskId, new ReplayStepEntry
                                {
                                    Step = replayStepSeq,
                                    Subtitle = notFoundMsg,
                                    Action = "",
                                    Status = "locate_failed",
                                    Evidence = I18n.T("bar.zoom_no_click"),
                                    Screenshot = lastZoomShot,
                                    Rescued = true,
                                    TimingMs = AttemptTimingSnapshot()
                                });
                            }
                            FlushAttemptTiming("locate_failed");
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
                        EnsurePinnedPlanner(token);
                        string msg = string.IsNullOrWhiteSpace(turn.Speech) ? T("uncertain") : turn.Speech;
                        if (subtitle != null) subtitle.ShowMessage(msg, StepBadge(), false);
                        lastState = "uncertain";
                        customResultText = msg;
                        taskPaused = true;
                        return;
                    }

                    string speak = string.IsNullOrWhiteSpace(turn.Speech)
                        ? I18n.F("bar.step_progress", currentStepIndex, Math.Max(currentStepIndex, currentTotalSteps))
                        : turn.Speech;
                    var guideDecision = await ConfirmCandidate(view, snapshot["snapshot"], turn, speak, token);
                    EnsurePinnedPlanner(token);
                    if (guideDecision == "stale") {
                        staleCause = staleCause ?? "guide_target_moved";
                        if (retries < 2 && await ReobserveStale(token)) { retries++; continue; }
                        return;
                    }
                    if (guideDecision != "confirm") return;

                    lastState = "unknown";
                    SetStatus("executing", StepPrefix() + T("executing"));
                    ProgressCaption("acting", token);
                    EnsurePinnedPlanner(token);
                    bool batch = !ShouldConfirmWithGuide() && currentGuideNonce == null && turn.ActionsJson.Count > 1
                        && turn.ActionsJson.Count <= maxSteps + retries - iteration
                        && view.ContainsKey("batch_allowed") && Equals(view["batch_allowed"], true);
                    var result = await ExecuteTurn(view, snapshot["snapshot"], turn, batch, token);
                    CaptureAttemptTiming(result);
                    EnsurePinnedPlanner(token);
                    if (result.ContainsKey("unknown") && (!(result["unknown"] is bool) || (bool)result["unknown"])) return;
                    string execState = (string)result["state"];
                    // A semantic action is never eligible for physical/zoom retry,
                    // even if a stale or incompatible service returns locate_failed.
                    if (SemanticCandidate(turn.CandidateJson) && execState == "locate_failed")
                    {
                        await CloseActiveStep();
                        lastState = "semantic_uncertain";
                        customResultText = I18n.T("bar.semantic_uncertain");
                        return;
                    }
                    if (execState == "locate_failed" && !rescuedThisStep && sidekickSettings != null && sidekickSettings.RelocateOnFail && !saved.IsAgent)
                    {
                        var relocated = await TryZoomRelocate(snapshot, goal, turn.TargetHint, turn.SearchRegion, targetPin, token);
                        EnsurePinnedPlanner(token);
                        if (relocated != null && relocated.Mode == "step" && !string.IsNullOrWhiteSpace(relocated.CandidateJson))
                        {
                            rescuedThisStep = true;
                            var relocatedView = snapshot["view"] as Json;
                            string relocatedSpeak = string.IsNullOrWhiteSpace(relocated.Speech) ? speak : relocated.Speech;
                            var relocatedDecision = await ConfirmCandidate(relocatedView, snapshot["snapshot"], relocated, relocatedSpeak, token);
                            EnsurePinnedPlanner(token);
                            if (relocatedDecision == "stale") {
                                staleCause = staleCause ?? "guide_target_moved";
                                if (retries < 2 && await ReobserveStale(token)) { retries++; continue; }
                                return;
                            }
                            if (relocatedDecision != "confirm") return;
                            turn = relocated;
                            view = relocatedView;
                            lastState = "unknown";
                            SetStatus("executing", StepPrefix() + T("executing"));
                            ProgressCaption("acting", token);
                            EnsurePinnedPlanner(token);
                            batch = false;
                            result = await ExecuteTurn(view, snapshot["snapshot"], relocated, false, token);
                            CaptureAttemptTiming(result);
                            EnsurePinnedPlanner(token);
                            if (result.ContainsKey("unknown") && (!(result["unknown"] is bool) || (bool)result["unknown"])) return;
                            execState = (string)result["state"];
                        }
                        else
                        {
                            await CloseActiveStep();
                        EnsurePinnedPlanner(token);
                            string notFoundMsg = I18n.T("bar.zoom_missing");
                            if (!string.IsNullOrEmpty(activeReplayTaskId))
                            {
                                replayStepSeq++;
                                SidekickReplayStore.AppendStep(activeReplayTaskId, new ReplayStepEntry
                                {
                                    Step = replayStepSeq,
                                    Subtitle = notFoundMsg,
                                    Action = "",
                                    Status = "locate_failed",
                                    Evidence = I18n.T("bar.zoom_no_click"),
                                    Screenshot = lastZoomShot,
                                    Rescued = true,
                                    TimingMs = AttemptTimingSnapshot()
                                });
                            }
                            FlushAttemptTiming("locate_failed");
                            if (subtitle != null) subtitle.ShowMessage(notFoundMsg, StepBadge(), true);
                            lastState = "paused";
                            customResultText = notFoundMsg;
                            taskPaused = true;
                            return;
                        }
                    }
                    if (batch && execState == "stale" && result.ContainsKey("executed_count"))
                    {
                        singlesOnly = true;
                        int sent = (int)result["executed_count"];
                        stepHistory.Add(new Json {
                            {"step", currentStepIndex}, {"speech", speak}, {"status", "uncertain"},
                            {"candidate", "[" + String.Join(",", turn.ActionsJson.GetRange(0, sent)) + "]"},
                            {"executed_count", sent}, {"truncated_reason", result["truncated_reason"]},
                            {"uncertain", true}, {"evidence", T("guide_stale")}
                        });
                    }
                    if (execState == "observed" || execState == "semantic_uncertain") ProgressCaption("checking", token);
                    await CloseActiveStep();
                        EnsurePinnedPlanner(token);

                    if (!batch && SemanticCandidate(turn.CandidateJson) &&
                        (execState == "semantic_uncertain" ||
                         (execState == "observed" && !GuideCandidate.SemanticFeedbackVerified(result))))
                    {
                        lastState = "semantic_uncertain";
                        customResultText = I18n.T("bar.semantic_uncertain");
                        var currentEvidence = result.ContainsKey("evidence") ? result["evidence"] as Json : null;
                        bool currentChanged = result.ContainsKey("changed") && Equals(result["changed"], true);
                        // Record the current attempt as uncertain, never as a completed step.
                        // No replay success count or new planner turn is started.
                        stepHistory.Add(new Json {
                            {"step", currentStepIndex}, {"speech", speak}, {"status", "uncertain"},
                            {"candidate", turn.CandidateJson},
                            {"uncertain", true}, {"changed", currentChanged},
                            {"evidence", FormatStepEvidence(currentEvidence, currentChanged)}
                        });
                        SetDetail(BuildEvidenceReport(null), true);
                        return; // No next model turn and no physical fallback.
                    }
                    if (execState == "observed")
                    {
                        var ms = result.ContainsKey("ms") ? result["ms"] as Json : null;
                        // Preserve legacy server ms.plan as a gap (it included Guide waiting).
                        // The visible planning time and replay request time are now actual route round-trip.
                        if (ms != null)
                            detail = I18n.F("bar.times", ms["observe"], Math.Round(plannerRequestMs), ms["execute"], ms["feedback"]);
                        bool uncertain = result.ContainsKey("uncertain") && result["uncertain"] is bool && (bool)result["uncertain"];
                        bool changed = result.ContainsKey("changed") && result["changed"] is bool && (bool)result["changed"];
                        var ev = result.ContainsKey("evidence") ? result["evidence"] as Json : null;
                        string evSummary = FormatStepEvidence(ev,changed);
                        var record = new Json
                        {
                            { "step", currentStepIndex },
                            { "speech", speak },
                            { "candidate", turn.CandidateJson },
                            { "changed", changed },
                            { "uncertain", uncertain },
                            { "rescued", rescuedThisStep },
                            { "status", uncertain ? "uncertain" : "completed" },
                            { "evidence", evSummary }
                        };
                        if (batch)
                        {
                            int count = (int)result["executed_count"];
                            record["executed_count"] = count;
                            iteration += Math.Max(0, count - 1);
                            record["truncated_reason"] = result["truncated_reason"];
                            record["candidate"] = "[" + String.Join(",", turn.ActionsJson.GetRange(0, count)) + "]";
                            if (count != turn.ActionsJson.Count || result["truncated_reason"] != null || uncertain || !changed)
                                singlesOnly = true;
                        }
                        stepHistory.Add(record);
                        if (!string.IsNullOrEmpty(activeReplayTaskId))
                        {
                            replayStepSeq++;
                            string shotName = result.ContainsKey("replay_screenshot") ? Convert.ToString(result["replay_screenshot"]) : "";
                            SidekickReplayStore.AppendStep(activeReplayTaskId, new ReplayStepEntry
                            {
                                Step = replayStepSeq,
                                Subtitle = speak,
                                Action = (string)record["candidate"],
                                Status = uncertain ? "uncertain" : "completed",
                                Evidence = evSummary,
                                Screenshot = shotName,
                                Rescued = rescuedThisStep,
                                TimingMs = AttemptTimingSnapshot()
                            });
                        }
                        FlushAttemptTiming(uncertain ? "uncertain" : "observed");
                        if (uncertain)
                        {
                            if (subtitle != null) subtitle.ShowMessage(I18n.T("bar.step_uncertain"), StepBadge(), false);
                            SetStatus("feedback", StepPrefix() + T("step_uncertain"));
                        }
                        // A changed control alone does not prove that a multi-action goal is complete.
                        if (uncertain || (batch && singlesOnly))
                        {
                            lastState = "unknown";
                            SetDetail(BuildEvidenceReport(null), false);
                            return;
                        }
                        if (turn.ActionsJson.Count <= 1 && (saved.IsAgent || (turn.TotalSteps <= 1 && iteration == 0 && !saved.Pixels && stepHistory.Count == 1)))
                        {
                            lastState = changed ? "changed" : "unchanged";
                            SetDetail(BuildEvidenceReport(null), false);
                            taskCompleted = true;
                            return;
                        }
                        continue;
                    }
                    else if (execState == "semantic_unsupported")
                    {
                        lastState = execState;
                        customResultText = I18n.T("bar.semantic_unsupported");
                        return;
                    }
                    else if (execState == "paused" || execState == "stopped" || execState == "stale")
                    {
                        lastState = execState;
                        if (execState == "paused")
                        {
                            taskPaused = true;
                            customResultText = PauseCaption(result);
                            if (subtitle != null) subtitle.ShowMessage(customResultText, StepBadge(), false);
                        }
                        else if (execState == "stale")
                        {
                            if (subtitle != null) subtitle.ShowMessage(I18n.T("bar.guide_stale"), StepBadge(), false);
                            if (batch || SemanticCandidate(turn.CandidateJson) || !result.ContainsKey("unknown") || !Equals(result["unknown"], false))
                            { FlushAttemptTiming("stale"); return; }
                            if (retries < 2 && await ReobserveStale(token)) { retries++; continue; }
                            return;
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
                customResultText = I18n.T("bar.step_limit");
                SetDetail(BuildEvidenceReport(null), true);
            }
            catch (PlannerConnectionException ex) { if (lastState != "unknown") lastState = "failed"; customResultText = ex.Format(I18n.T(ex.ErrorKey)); }
            catch (TimeoutException) { if(!token.IsCancellationRequested && lastState!="unknown")lastState="failed"; }
            catch (OperationCanceledException) { }
            catch (Exception) { if (!token.IsCancellationRequested && lastState != "unknown") lastState = "failed"; }
            finally { appLauncher=null; escapeWatch.Stop(); if (prepared != null) prepared.Dispose(); }
        }

        private async Task CloseActiveStep()
        {
            questionObservedSession = null; questionObservedPin=null;
            RefreshQuestionDraft();
            var activeSession = session;
            if(activeSession == null) return;
            if(stepPollCancel != null) stepPollCancel.Cancel();
            if(polling != null) await polling;
            var retirementClock = System.Diagnostics.Stopwatch.StartNew();
            try
            {
                var ack = await retirement.Wait(() => true, observeAdmission.Retire);
                CaptureAttemptTiming(ack);
                if(!SidekickStopReceipt.Valid(ack,false)) throw new InvalidDataException();
                AddAttemptTiming("retirement_ack_wall_ms", retirementClock.Elapsed.TotalMilliseconds);
                session = null; // only after acknowledged retirement
                observeAdmission = null;
                if(ack.ContainsKey("unknown") && (bool)ack["unknown"])
                {
                    lastState = "unknown";
                    throw new OperationCanceledException();
                }
            }
            catch (Exception)
            {
                if(session != null) MarkStopUnconfirmed(activeSession);
                throw new OperationCanceledException();
            }
            finally
            {
                AddAttemptTiming("retirement_attempt_wall_ms", retirementClock.Elapsed.TotalMilliseconds);
                retirement.Reset();
                polling = null;
                if(stepPollCancel!=null){stepPollCancel.Dispose();stepPollCancel=null;}
            }
        }

        private static string FormatStepEvidence(Json evidence,bool changed)
        {
            var parts = new System.Collections.Generic.List<string>();
            if(changed) parts.Add(I18n.T("bar.evidence_image_changed"));
            if(evidence!=null)
            {
                if(evidence.ContainsKey("title_changed") && evidence["title_changed"] is bool && (bool)evidence["title_changed"])
                    parts.Add(I18n.F("bar.evidence_title", CapsuleText.Safe(evidence.ContainsKey("title_after")?Convert.ToString(evidence["title_after"]):"",40)));
                if(evidence.ContainsKey("focus_changed") && evidence["focus_changed"] is bool && (bool)evidence["focus_changed"])
                    parts.Add(I18n.T("bar.evidence_focus"));
                foreach(var name in new[]{"controls_added","controls_removed"})
                {
                    if(!evidence.ContainsKey(name) || !(evidence[name] is System.Collections.IEnumerable) || evidence[name] is string) continue;
                    var controls = new System.Collections.Generic.List<string>();
                    foreach(var item in (System.Collections.IEnumerable)evidence[name])
                    {
                        if(controls.Count>=3)break;
                        if(item is string)controls.Add(CapsuleText.Safe((string)item,40));
                    }
                    if(controls.Count!=0)parts.Add(I18n.F(name=="controls_added"?"bar.evidence_added":"bar.evidence_removed",String.Join(", ",controls)));
                }
            }
            return parts.Count==0?I18n.T("bar.evidence_no_change"):String.Join("; ",parts);
        }

        private string BuildEvidenceReport(System.Collections.Generic.List<string> extraEvidence)
        {
            var sb = new System.Text.StringBuilder();
            if (stepHistory.Count > 0)
            {
                sb.AppendLine(I18n.T("bar.evidence_steps"));
                for (int i = 0; i < stepHistory.Count; i++)
                {
                    var r = stepHistory[i];
                    sb.AppendFormat("{0}. [{1}] {2} — {3}", r["step"], SidekickReplayStore.DisplayStepStatus(Convert.ToString(r["status"])), r["speech"], r["evidence"]);
                    sb.AppendLine();
                }
            }
            if (extraEvidence != null && extraEvidence.Count > 0)
            {
                sb.AppendLine(I18n.T("bar.evidence_completion"));
                for (int i = 0; i < extraEvidence.Count; i++)
                {
                    sb.Append("- ").AppendLine(extraEvidence[i]);
                }
            }
            return sb.ToString().Trim();
        }

        private async Task Finish(SidekickIncomingSubmission incomingSubmission)
        {
            questionObservedSession = null; questionObservedPin=null;
            cancel.Cancel();
            if (qaCancel != null)
            {
                if (subtitle != null) subtitle.CancelStream(qaCancel);
                try { qaCancel.Cancel(); } catch { }
            }
            if(stepPollCancel!=null)stepPollCancel.Cancel();
            if (polling != null) await polling;
            if(stepPollCancel!=null){stepPollCancel.Dispose();stepPollCancel=null;}
            try {
                if (session != null && unconfirmedStop == null) {
                    var retirementClock = System.Diagnostics.Stopwatch.StartNew();
                    bool detachedRetirement = attemptTiming == null;
                    double acknowledgedMs = -1;
                    bool uncertainRetirement = true;
                    try
                    {
                        var ack = await retirement.Wait(() => closing || stopRequired, observeAdmission.Retire);
                        if (!detachedRetirement) CaptureAttemptTiming(ack);
                        if (!SidekickStopReceipt.Valid(ack,retirement.Operation == "pause" && !closing && !stopRequired))
                            throw new InvalidDataException();
                        acknowledgedMs = retirementClock.Elapsed.TotalMilliseconds;
                        AddAttemptTiming("retirement_ack_wall_ms", acknowledgedMs);
                        // A stop acknowledgement does not prove the dispatched action's outcome.
                        uncertainRetirement = ack.ContainsKey("unknown") && (bool)ack["unknown"];
                        if (ack.ContainsKey("unknown") && (bool)ack["unknown"]) lastState="unknown";
                        session = null;
                    }
                    finally
                    {
                        double attemptMs = retirementClock.Elapsed.TotalMilliseconds;
                        if (detachedRetirement)
                            SidekickReplayStore.AppendDetachedRetirement(activeReplayTaskId, replayStepSeq, attemptMs, acknowledgedMs, uncertainRetirement);
                        else AddAttemptTiming("retirement_attempt_wall_ms", attemptMs);
                    }
                }
            } catch { MarkStopUnconfirmed(session); }
            cancel.Dispose();
            cancel = null;
            // The original instance is retained in unconfirmedStop on failure.
            if(unconfirmedStop != null && ReferenceEquals(session,unconfirmedStop)) session = null;
            observeAdmission = null;
            retirement.Reset();
            polling = null;
            start.IsEnabled = settings.IsEnabled = instruction.IsEnabled = true;
            pause.IsEnabled = false;
            if (lastState == "paused") taskPaused = true;
            else if(lastState=="unknown"){taskPaused=false;pendingGoal="";}
            resumeBtn.Visibility = (taskPaused && !string.IsNullOrWhiteSpace(pendingGoal)) ? Visibility.Visible : Visibility.Collapsed;
            stop.IsEnabled = lastState == "paused" || taskPaused;
            // Begin already clears the submitted goal before awaiting work. The input now belongs to the next draft.
            if (taskCompleted)
            {
                if(checkpointKey!=null && unconfirmedStop==null)
                    try { File.Delete(CheckpointPath(checkpointKey)); } catch(IOException){}
                checkpointKey=null;
                imageRevision=null;
                pendingGoal = "";
                taskPaused = false;
            }
            FlushAttemptTiming(unconfirmedStop != null ? "unknown" : lastState);
            if (!taskPaused)
            {
                currentTaskIdentity = null;
                FinishReplay(lastState ?? "finished");
                StopListener();
            }
            if (incomingSubmission != null && unconfirmedStop == null && !closing && !stopRequired)
            {
                var restoredDraft = incomingSubmission.DraftToRestore(lastState, questionDraftRevision,
                    instruction.Text, voiceQuestionPending);
                if (restoredDraft != null) instruction.Text = restoredDraft;
                if (incomingSubmission.WasRejectedAsExpired(lastState))
                    customResultText = T("request_expired");
            }
            // All polling has stopped and a valid retirement receipt (or no
            // admission) is known. Never expose a pending approval or its caption.
            if (!closing && unconfirmedStop==null) { RestoreOrdinaryCapture(); WarmStandby(); }
            string statusText = customResultText ?? (StepPrefix() + T(lastState) + detail);
            SetStatus(lastState, statusText);
            if(subtitle!=null)
            {
                if(unconfirmedStop!=null) subtitle.ShowMessage(I18n.T("capsule.stop_unconfirmed"), StepBadge(), true);
                else if(lastState=="stopped") subtitle.ShowStopped();
                else if(lastState=="paused" || pickTimedOut) subtitle.ShowMessage(customResultText ?? I18n.T("bar.paused"), StepBadge(), false);
            }
            NotifyStopState();
            if (closing && unconfirmedStop==null) Close();
        }
    }
}
