using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.Diagnostics;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using WinForms = System.Windows.Forms;
using Drawing = System.Drawing;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Imaging;
using System.Windows.Shapes;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    internal static class DesktopApp
    {
        [STAThread]
        public static int Main(string[] args)
        {
            if (args.Length > 0 && args[0] == FullAccessShim.Argument)
                return FullAccessShim.Run(args);
            if (args.Length > 0 && args[0] == TemplateMatcher.FindCommand)
                return TemplateMatcher.RunCli(args);
            if (args.Length > 0 && args[0] == TemplateMatcher.WorkerCommand)
                return TemplateMatcher.RunWorker();

            AppContext.SetSwitch("Switch.System.Windows.DoNotScaleForDpiChanges", false);
            bool createdNew;
            Mutex instanceMutex = null;
            EventWaitHandle showWindowEvent = null;
            try
            {
                instanceMutex = new Mutex(true, @"Local\OpenComputerUse_Gui", out createdNew);
                showWindowEvent = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\OpenComputerUse_ShowWindow");
                if (!createdNew)
                {
                    try { showWindowEvent.Set(); }
                    catch { }
                    return 0;
                }

                LegacyShortcuts.Upgrade(AppDomain.CurrentDomain.BaseDirectory);
                var application = new Application();
                application.ShutdownMode = ShutdownMode.OnMainWindowClose;
                DesktopTheme.Start(application);
                var window = LoadWindow();
                FitWorkArea(window);
                var view = new DesktopView(window, showWindowEvent);
                if (args.Length == 1 && args[0] == "--sidekick-local")
                    window.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, new Action(view.StartLocalSidekick));
                application.SessionEnding += delegate { view.HandleSessionEnding(); };
                application.MainWindow = window;
                application.Run(window);
                SidekickReplayStore.Flush();
                GC.KeepAlive(view);
                return 0;
            }
            catch (Exception error)
            {
                System.Diagnostics.Debug.WriteLine(error.GetType().Name);
                MessageBox.Show(I18n.T("app.load_error_body"), I18n.T("app.load_error_title"),
                    MessageBoxButton.OK, MessageBoxImage.Error);
                return 1;
            }
            finally
            {
                if (showWindowEvent != null)
                {
                    try { showWindowEvent.Dispose(); }
                    catch { }
                }
                if (instanceMutex != null)
                {
                    try { instanceMutex.ReleaseMutex(); }
                    catch { }
                    try { instanceMutex.Dispose(); }
                    catch { }
                }
            }
        }

        private static Window LoadWindow()
        {
            var code = Assembly.GetExecutingAssembly();
            Window window;
            using (var stream = code.GetManifestResourceStream("OpenComputerUseDesktop.View.xaml"))
                window = (Window)XamlReader.Load(stream);
            DesignSystem.Apply(window);
            using (var icon = code.GetManifestResourceStream("OpenComputerUseDesktop.App.ico"))
            {
                if (icon != null)
                    window.Icon = BitmapFrame.Create(icon, BitmapCreateOptions.None, BitmapCacheOption.OnLoad);
            }
            return window;
        }

        private static void FitWorkArea(Window window)
        {
            var available = MonitorPlacement.HostWorkArea(window);
            var width = Math.Max(1, available.Width - 20);
            var height = Math.Max(1, available.Height - 20);
            window.MinWidth = Math.Min(window.MinWidth, width);
            window.MinHeight = Math.Min(window.MinHeight, height);
            window.Width = Math.Min(window.Width, width);
            window.Height = Math.Min(window.Height, height);
        }
    }

    /// <summary>A brush the console can cross-fade when the mode changes.</summary>
    internal sealed class Tone
    {
        private readonly Color from;
        internal readonly SolidColorBrush Brush;

        internal Tone(string hexadecimal)
        {
            from = (Color)ColorConverter.ConvertFromString(hexadecimal);
            Brush = new SolidColorBrush(from);
        }

        internal void To(string hexadecimal, bool animate)
        {
            var target = (Color)ColorConverter.ConvertFromString(hexadecimal);
            if (Brush.Color == target)
                return;
            if (!animate || !SystemParameters.ClientAreaAnimation)
            {
                Brush.BeginAnimation(SolidColorBrush.ColorProperty, null);
                Brush.Color = target;
                return;
            }
            Brush.BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(target, ModeTransition.Duration)
            {
                EasingFunction = ModeTransition.Ease
            });
        }
    }

    internal static class ModeTransition
    {
        internal static readonly Duration Duration = new Duration(TimeSpan.FromMilliseconds(240));
        internal static readonly IEasingFunction Ease = new CubicEase { EasingMode = EasingMode.EaseOut };
    }

    internal sealed partial class DesktopView
    {
        private static string AddressNotice { get { return I18n.T("address.notice"); } }
        private const string CopyShape = "M 4,1 H 11 V 9 H 4 Z M 2,4 H 1 V 12 H 8 V 11";
        private const string CheckShape = "M 1,6 L 4.5,9.5 L 11,2.5";
        private const string PlayShape = "M 2,1 L 12,7 L 2,13 Z";
        private const string StopShape = "M 2,2 H 12 V 12 H 2 Z";

        private static Brush Muted { get { return DesktopTheme.Brush("Muted"); } }
        private static Brush OnlineInk { get { return SemanticFg(SemanticTone.Ok); } }
        private static Brush PendingInk { get { return SemanticFg(SemanticTone.Progress); } }
        private static Brush ErrorInk { get { return SemanticFg(SemanticTone.Error); } }
        private static Brush AmberInk { get { return SemanticFg(SemanticTone.Warn); } }

        private readonly Window window;
        private readonly RuntimeController runtime;
        private readonly FullAccessController fullAccess;
        private readonly FullAccessTunnelMonitor fullAccessTunnelMonitor;
        private readonly UpdateManager updateManager;
        private readonly DispatcherTimer feedbackTimer;
        private readonly DispatcherTimer connectorTimer;
        private readonly DispatcherTimer fullAccessTunnelTimer;
        private readonly DispatcherTimer updateCheckTimer;
        private readonly Button action;
        private readonly Button control;
        private readonly Button installButton;
        private readonly TextBlock installLabel;
        private readonly Button installLogButton;
        private readonly TextBlock installLogLabel;
        private bool installInProgress;
        private readonly Button reveal;
        private readonly Button copy;
        private readonly Button authorization;
        private readonly Button updateButton;
        private readonly TextBlock updateLabel;
        private readonly ComboBox languageSelector;
        private LanguagePreferenceFeedback languagePreferenceFeedback;
        private volatile bool languageUiClosed;
        private readonly Button safeModeButton;
        private readonly Button fullModeButton;
        private readonly TextBlock heroState;
        private readonly TextBlock description;
        private readonly TextBlock controlStatus;
        private readonly TextBlock connectorStatus;
        private readonly TextBlock coordinationTitle;
        private readonly TextBlock coordinationSummary;
        private readonly TextBlock coordinationDetails;
        private readonly Border swarmStateBadge;
        private readonly Ellipse swarmStateDot;
        private readonly TextBlock swarmStateBadgeText;
        private readonly TextBlock swarmKpiOnlineValue;
        private readonly TextBlock swarmKpiLocksValue;
        private readonly TextBlock swarmKpiTasksValue;
        private readonly TextBlock swarmKpiDispatchValue;
        private readonly Border swarmProgressFill;
        private readonly TextBlock swarmProgressSummary;
        private readonly StackPanel swarmAgentRows;
        private readonly Border addressEntryBadge;
        private readonly Ellipse addressEntryDot;
        private readonly TextBlock addressEntryText;
        private readonly Border authorizationProgressCard;
        private readonly Border requestCard;
        private readonly TextBlock advancedTitle;
        private readonly StackPanel localAgentRows;
        private readonly TextBlock localAgentEmptyText;
        private readonly TextBlock localAgentFeedback;
        private readonly Button localAgentRefreshButton;
        private TextBar textBar;
        private SidekickSettings sidekickSettings;
        private SidekickPage sidekickPage;
        private TextBar previewSubtitle;
        private bool showingSidekickPage;
        private readonly Button agentTransportStdioButton;
        private readonly Button agentTransportHttpButton;
        private LocalAgentTransport selectedAgentTransport = LocalAgentTransport.Stdio;
        private readonly Border fullAccessTokensCard;
        private readonly Button tokensRefreshButton;
        private readonly CheckBox remoteAccessSwitchToggle;
        private readonly ComboBox remoteAccessHoursCombo;
        private readonly TextBlock remoteAccessStatusText;
        private readonly Border localTokenBadge;
        private readonly Ellipse localTokenDot;
        private readonly TextBlock localTokenBadgeText;
        private readonly TextBlock localTokenPreview;
        private readonly TextBlock localTokenAudit;
        private readonly Button localTokenCopyButton;
        private readonly Button localTokenRotateButton;
        private readonly Button localTokenRevokeButton;
        private readonly Border tunnelTokenBadge;
        private readonly Ellipse tunnelTokenDot;
        private readonly TextBlock tunnelTokenBadgeText;
        private readonly TextBlock tunnelTokenPreview;
        private readonly TextBlock tunnelTokenAudit;
        private readonly Button tunnelTokenCopyButton;
        private readonly Button tunnelTokenRotateButton;
        private readonly Button tunnelTokenRevokeButton;
        private readonly TextBlock tokensFeedback;
        private readonly TextBlock remoteFeedback;
        private bool suppressRemoteSwitchEvents;
        private List<LocalAgentDescriptor> detectedAgents = new List<LocalAgentDescriptor>();
        private readonly Dictionary<string, bool> agentTestingIds = new Dictionary<string, bool>(StringComparer.Ordinal);
        private readonly Dictionary<string, LocalAgentOpResult> agentTestOutcomes = new Dictionary<string, LocalAgentOpResult>(StringComparer.OrdinalIgnoreCase);
        private bool suppressAgentToggleEvents;
        private readonly TextBlock authorizationProgressTitle;
        private readonly TextBlock authorizationProgressStage;
        private readonly TextBlock authorizationProgressDetail;
        private readonly Border oauthBarCard;
        private readonly TextBlock oauthBarTitle;
        private readonly TextBlock oauthBarState;
        private readonly TextBlock oauthBarSource;
        private readonly TextBlock oauthBarCode;
        private readonly StackPanel oauthBarCodeRow;
        private readonly TextBlock oauthBarCountdown;
        private readonly TextBlock oauthBarFeedback;
        private readonly Button oauthBarApproveButton;
        private readonly Button oauthBarDenyButton;
        private readonly Button oauthBarCopyButton;
        private readonly TextBlock oauthBarApproveLabel;
        private readonly TextBlock oauthBarDenyLabel;
        private readonly TextBlock oauthBarCopyLabel;
        private readonly DispatcherTimer oauthBarRevertTimer;
        private string oauthBarCodeValue;
        private string oauthBarRequestId;
        private string oauthBarNonce;
        private long oauthBarExpiresAt;
        private OAuthPendingSnapshot oauthBarPendingSnapshot;
        private bool oauthBarFlashShown;
        private bool oauthBarIdle;
        private readonly Button pauseResumeSwarmButton;
        private readonly TextBlock pauseResumeSwarmLabel;
        private readonly Button releaseAllLocksButton;
        private readonly Button cancelAllDispatchesButton;
        private bool swarmPaused;
        private readonly DispatcherTimer coordinationTimer;
        private LatestReadRefresh<FullAccessTokensSnapshot> tokenStatusRefresh;
        private long tokenStatusLastApplied;
        private bool tokenStatusKnown;
        private bool tokenStatusUnissued;
        private bool tokenStatusMode;
        private string tokenRemoteGeneration;
        private bool tokenRemoteAllowed;
        private bool tokenRecoveryRequired;
        private readonly DispatcherTimer oauthCountdownTimer;
        private readonly TextBlock tailscaleTitle;
        private readonly TextBlock tailscaleStatus;
        private readonly Button tailscaleToggleButton;
        private readonly TextBlock tailscaleToggleLabel;
        private readonly Grid tailscaleAddressRow;
        private readonly TextBox tailscaleUrlText;
        private readonly Button tailscaleCopyButton;
        private readonly TextBlock tailscaleCopyLabel;
        private bool tailscaleExtensionActive;
        private bool extensionStopUnconfirmed;
        private bool tailscaleActionInProgress;
        private string tailscaleErrorOverride;
        private readonly Button entryModeStandardButton;
        private readonly Button entryModeCustomDomainButton;
        private readonly Button entryModeTailscaleButton;
        private readonly Border customDomainPanel;
        private readonly TextBox customDomainUrlBox;
        private readonly Button customDomainSaveButton;
        private readonly Button customDomainTestButton;
        private readonly Button customDomainLogButton;
        private readonly TextBlock customDomainStatusText;
        private readonly TextBlock customDomainHintText;
        private readonly DispatcherTimer customDomainTimer;
        private CustomDomainConfig customDomainConfig;
        private CustomDomainProbeResult customDomainProbe;
        private bool customDomainPanelRequested;
        private int customDomainProbeInProgress;
        private WinForms.NotifyIcon trayIcon;
        private WinForms.ContextMenuStrip trayMenu;
        private WinForms.ToolStripMenuItem trayOpenItem;
        private WinForms.ToolStripMenuItem trayExitItem;
        private Drawing.Icon trayDrawingIcon;
        private bool explicitExitRequested;
        private bool trayBalloonShown;
        private readonly EventWaitHandle showWindowEvent;
        private volatile bool wakeupListenerStopping;
        private readonly TextBlock addressFeedback;
        private readonly TextBox address;
        private readonly CheckBox scopeOnly;
        private readonly CheckBox persistFullTokensToggle;
        private readonly WrapPanel scopeChecks;
        private readonly TextBlock scopeStatus;
        private bool scopeStatusReplaced;
        private readonly Dictionary<string, ToggleButton> scopeOptions = new Dictionary<string, ToggleButton>();
        private readonly Border modeSwitchHost;
        private readonly TranslateTransform modeThumbTransform;
        private readonly Tone dotTone = new Tone(DesktopTheme.Brush("Faint").Color.ToString());
        private readonly Ellipse statusDot;
        private readonly Path statusCheck;
        private readonly Storyboard statusBreathing;
        private readonly ScaleTransform statusScale = new ScaleTransform(1, 1);
        private readonly ScaleTransform copyScale = new ScaleTransform(1, 1);
        private bool statusBreathingActive;
        private ConnectionPhase statusPhase = ConnectionPhase.Idle;

        private AuthorizationSettingsWindow authorizationDialog;
        private ConsoleModeStore modeStore;
        private string mode = ConsoleModeStore.SafeMode;
        private string modeBeforeFullAccess = ConsoleModeStore.SafeMode;
        private bool restoreAfterFullAccess;
        private bool loadingScopes;
        private LauncherMode? lastMode;
        private FullAccessMode? lastFullMode;
        private bool lastFull;
        private bool revealed;
        private bool? arrangedWide;
        private bool closing;
        private bool closeApproved;
        private FullAccessTunnelState fullAccessTunnelStatus = FullAccessTunnelState.Unconfigured;
        private string fullAccessPublicAddress;
        private int fullAccessProbeInProgress;
        private bool updateInProgress;
        private bool updatingLanguageSelection;
        private int coordinationProbeInProgress;
        private string coordinationFeedbackOverride;
        private DateTime coordinationFeedbackUntil;
        private OAuthConsentWindow oauthPopup;
        private string oauthDismissedRequestId;
        private OAuthProgressSnapshot lastOAuthProgress;
        private bool sleepPreventionActive;

        internal DesktopView(Window window, EventWaitHandle showWindowEvent)
        {
            this.window = window;
            this.showWindowEvent = showWindowEvent;
            runtime = new RuntimeController(window.Dispatcher);
            fullAccess = new FullAccessController(window.Dispatcher, runtime.Root);
            fullAccessTunnelMonitor = new FullAccessTunnelMonitor();
            updateManager = new UpdateManager(runtime.Root);
            action = Find<Button>("ActionButton");
            control = Find<Button>("ControlButton");
            installButton = Find<Button>("InstallButton");
            installLabel = Find<TextBlock>("InstallLabel");
            installLogButton = Find<Button>("InstallLogButton");
            installLogLabel = Find<TextBlock>("InstallLogLabel");
            reveal = Find<Button>("RevealButton");
            copy = Find<Button>("CopyButton");
            authorization = Find<Button>("AuthorizationButton");
            updateButton = Find<Button>("UpdateButton");
            updateLabel = Find<TextBlock>("UpdateLabel");
            languageSelector = Find<ComboBox>("LanguageSelector");
            safeModeButton = Find<Button>("SafeModeButton");
            fullModeButton = Find<Button>("FullModeButton");
            modeSwitchHost = Find<Border>("ModeSwitchHost");
            modeThumbTransform = Find<TranslateTransform>("ModeThumbTransform");
            heroState = Find<TextBlock>("HeroState");
            description = Find<TextBlock>("HeroDescription");
            controlStatus = Find<TextBlock>("ControlStatus");
            connectorStatus = Find<TextBlock>("ConnectorStatus");
            coordinationTitle = Find<TextBlock>("CoordinationTitle");
            coordinationSummary = Find<TextBlock>("CoordinationSummary");
            coordinationDetails = Find<TextBlock>("CoordinationDetails");
            swarmStateBadge = Find<Border>("SwarmStateBadge");
            swarmStateDot = Find<Ellipse>("SwarmStateDot");
            swarmStateBadgeText = Find<TextBlock>("SwarmStateBadgeText");
            swarmKpiOnlineValue = Find<TextBlock>("SwarmKpiOnlineValue");
            swarmKpiLocksValue = Find<TextBlock>("SwarmKpiLocksValue");
            swarmKpiTasksValue = Find<TextBlock>("SwarmKpiTasksValue");
            swarmKpiDispatchValue = Find<TextBlock>("SwarmKpiDispatchValue");
            swarmProgressFill = Find<Border>("SwarmProgressFill");
            swarmProgressSummary = Find<TextBlock>("SwarmProgressSummary");
            swarmAgentRows = Find<StackPanel>("SwarmAgentRows");
            addressEntryBadge = Find<Border>("AddressEntryBadge");
            addressEntryDot = Find<Ellipse>("AddressEntryDot");
            addressEntryText = Find<TextBlock>("AddressEntryText");
            authorizationProgressCard = Find<Border>("AuthorizationProgressCard");
            requestCard = Find<Border>("RequestCard");
            advancedTitle = Find<TextBlock>("AdvancedTitle");
            localAgentRows = Find<StackPanel>("LocalAgentRows");
            localAgentEmptyText = Find<TextBlock>("LocalAgentEmptyText");
            localAgentFeedback = Find<TextBlock>("LocalAgentFeedback");
            localAgentRefreshButton = Find<Button>("LocalAgentRefreshButton");
            agentTransportStdioButton = Find<Button>("AgentTransportStdioButton");
            agentTransportHttpButton = Find<Button>("AgentTransportHttpButton");
            fullAccessTokensCard = Find<Border>("FullAccessTokensCard");
            tokensRefreshButton = Find<Button>("TokensRefreshButton");
            remoteAccessSwitchToggle = Find<CheckBox>("RemoteAccessSwitchToggle");
            remoteAccessHoursCombo = Find<ComboBox>("RemoteAccessHoursCombo");
            remoteAccessStatusText = Find<TextBlock>("RemoteAccessStatusText");
            localTokenBadge = Find<Border>("LocalTokenBadge");
            localTokenDot = Find<Ellipse>("LocalTokenDot");
            localTokenBadgeText = Find<TextBlock>("LocalTokenBadgeText");
            localTokenPreview = Find<TextBlock>("LocalTokenPreview");
            localTokenAudit = Find<TextBlock>("LocalTokenAudit");
            localTokenCopyButton = Find<Button>("LocalTokenCopyButton");
            localTokenRotateButton = Find<Button>("LocalTokenRotateButton");
            localTokenRevokeButton = Find<Button>("LocalTokenRevokeButton");
            tunnelTokenBadge = Find<Border>("TunnelTokenBadge");
            tunnelTokenDot = Find<Ellipse>("TunnelTokenDot");
            tunnelTokenBadgeText = Find<TextBlock>("TunnelTokenBadgeText");
            tunnelTokenPreview = Find<TextBlock>("TunnelTokenPreview");
            tunnelTokenAudit = Find<TextBlock>("TunnelTokenAudit");
            tunnelTokenCopyButton = Find<Button>("TunnelTokenCopyButton");
            tunnelTokenRotateButton = Find<Button>("TunnelTokenRotateButton");
            tunnelTokenRevokeButton = Find<Button>("TunnelTokenRevokeButton");
            tokensFeedback = Find<TextBlock>("TokensFeedback");
            remoteFeedback = Find<TextBlock>("RemoteFeedback");
            authorizationProgressTitle = Find<TextBlock>("AuthorizationProgressTitle");
            authorizationProgressStage = Find<TextBlock>("AuthorizationProgressStage");
            authorizationProgressDetail = Find<TextBlock>("AuthorizationProgressDetail");
            oauthBarCard = Find<Border>("OAuthBarCard");
            oauthBarTitle = Find<TextBlock>("OAuthBarTitle");
            oauthBarState = Find<TextBlock>("OAuthBarState");
            oauthBarSource = Find<TextBlock>("OAuthBarSource");
            oauthBarCode = Find<TextBlock>("OAuthBarCode");
            oauthBarCodeRow = Find<StackPanel>("OAuthBarCodeRow");
            oauthBarCountdown = Find<TextBlock>("OAuthBarCountdown");
            oauthBarFeedback = Find<TextBlock>("OAuthBarFeedback");
            oauthBarApproveButton = Find<Button>("OAuthBarApproveButton");
            oauthBarDenyButton = Find<Button>("OAuthBarDenyButton");
            oauthBarCopyButton = Find<Button>("OAuthBarCopyButton");
            oauthBarApproveLabel = Find<TextBlock>("OAuthBarApproveLabel");
            oauthBarDenyLabel = Find<TextBlock>("OAuthBarDenyLabel");
            oauthBarCopyLabel = Find<TextBlock>("OAuthBarCopyLabel");
            pauseResumeSwarmButton = Find<Button>("PauseResumeSwarmButton");
            pauseResumeSwarmLabel = Find<TextBlock>("PauseResumeSwarmLabel");
            releaseAllLocksButton = Find<Button>("ReleaseAllLocksButton");
            cancelAllDispatchesButton = Find<Button>("CancelAllDispatchesButton");
            tailscaleTitle = Find<TextBlock>("TailscaleTitle");
            tailscaleStatus = Find<TextBlock>("TailscaleStatus");
            tailscaleToggleButton = Find<Button>("TailscaleToggleButton");
            tailscaleToggleLabel = Find<TextBlock>("TailscaleToggleLabel");
            tailscaleAddressRow = Find<Grid>("TailscaleAddressRow");
            tailscaleUrlText = Find<TextBox>("TailscaleUrlText");
            tailscaleCopyButton = Find<Button>("TailscaleCopyButton");
            tailscaleCopyLabel = Find<TextBlock>("TailscaleCopyLabel");
            entryModeStandardButton = Find<Button>("EntryModeStandardButton");
            entryModeCustomDomainButton = Find<Button>("EntryModeCustomDomainButton");
            entryModeTailscaleButton = Find<Button>("EntryModeTailscaleButton");
            customDomainPanel = Find<Border>("CustomDomainPanel");
            customDomainUrlBox = Find<TextBox>("CustomDomainUrlBox");
            customDomainSaveButton = Find<Button>("CustomDomainSaveButton");
            customDomainTestButton = Find<Button>("CustomDomainTestButton");
            customDomainLogButton = Find<Button>("CustomDomainLogButton");
            customDomainStatusText = Find<TextBlock>("CustomDomainStatusText");
            customDomainHintText = Find<TextBlock>("CustomDomainHintText");
            customDomainTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(15) };
            customDomainTimer.Tick += delegate { ProbeCustomDomainAsync(false); };
            customDomainConfig = CustomDomainSettings.MigrateFromLegacyEnv(runtime.Root);
            customDomainPanelRequested = customDomainConfig.enabled;
            if (customDomainConfig.enabled)
                runtime.Recheck();
            customDomainUrlBox.Text = customDomainConfig.url ?? "";
            entryModeStandardButton.Click += delegate { SelectPublicEntryMode("standard"); };
            entryModeCustomDomainButton.Click += delegate { SelectPublicEntryMode("custom_domain"); };
            entryModeTailscaleButton.Click += delegate { SelectPublicEntryMode("tailscale_funnel"); };
            customDomainSaveButton.Click += delegate { SaveCustomDomain(); };
            customDomainTestButton.Click += delegate { ProbeCustomDomainAsync(true); };
            customDomainLogButton.Click += delegate {
                if (!TunnelRecoverySettings.OpenLog(runtime.Root)) ShowAddressError(I18n.T("tunnel.log_missing"));
            };
            var autoFallback = Find<CheckBox>("TunnelAutoFallbackToggle");
            autoFallback.IsChecked = TunnelRecoverySettings.AutoFallback;
            autoFallback.Click += delegate {
                try { TunnelRecoverySettings.Save(autoFallback.IsChecked == true); }
                catch { autoFallback.IsChecked = TunnelRecoverySettings.AutoFallback; ShowAddressError(I18n.T("tunnel.setting_error")); }
            };
            Find<Button>("TunnelLogButton").Click += delegate {
                if (!TunnelRecoverySettings.OpenLog(runtime.Root)) ShowAddressError(I18n.T("tunnel.log_missing"));
            };
            Find<Button>("TunnelFixAclButton").Click += delegate {
                string cmd;
                if (TunnelRecoverySettings.TryRepairIdentityAcl(runtime.Root, out cmd))
                {
                    Find<Button>("TunnelFixAclButton").Visibility = Visibility.Collapsed;
                    ShowAddressError(I18n.T("tunnel.fix_acl_ok"));
                }
                else
                {
                    try { Clipboard.SetText(cmd); } catch { }
                    ShowAddressError(I18n.F("tunnel.fix_acl_copied", cmd));
                }
            };
            var pinnedControlAction = Find<Button>("PinnedControlActionButton");
            if (pinnedControlAction != null)
            {
                pinnedControlAction.Click += delegate { NavigateSettings("Connection"); };
            }
            addressFeedback = Find<TextBlock>("AddressFeedback");
            address = Find<TextBox>("AddressText");
            scopeOnly = Find<CheckBox>("ScopeOnlyToggle");
            persistFullTokensToggle = Find<CheckBox>("PersistFullTokensToggle");
            scopeChecks = Find<WrapPanel>("ApprovalScopeChecks");
            scopeStatus = Find<TextBlock>("ApprovalScopeStatus");

            statusDot = Find<Ellipse>("StatusDot");
            statusDot.Fill = dotTone.Brush;
            statusCheck = Find<Path>("StatusCheck");
            statusCheck.Opacity = 0;
            statusDot.RenderTransform = statusScale;
            statusDot.RenderTransformOrigin = new Point(0.5, 0.5);
            statusBreathing = ConnectionStoryboard(statusDot, statusScale, Find<Ellipse>("RouteScanPulse"));
            DesktopTheme.Changed += RefreshTheme;
            window.Closed += delegate { DesktopTheme.Changed -= RefreshTheme; };

            copy.RenderTransform = copyScale;
            copy.RenderTransformOrigin = new Point(0.5, 0.5);

            feedbackTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2.4) };
            feedbackTimer.Tick += delegate { ResetCopyFeedback(); };
            connectorTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
            connectorTimer.Tick += delegate { UpdateConnectorStatus(); };
            coordinationTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
            coordinationTimer.Tick += delegate
            {
                RefreshCoordinationStatusAsync();
                UpdateTabStatus();
                RefreshEgoBackend(false);
                if (FullAccess) RefreshFullAccessTokensUi(false);
            };
            oauthCountdownTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(1) };
            oauthCountdownTimer.Tick += delegate { TickOAuthConsentWindow(); TickOAuthBar(NowEpoch()); };
            fullAccessTunnelTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(30) };
            fullAccessTunnelTimer.Tick += ProbeFullAccessTunnel;
            updateCheckTimer = new DispatcherTimer { Interval = TimeSpan.FromHours(24) };
            updateCheckTimer.Tick += delegate { updateManager.CheckSilentAsync(); };

            InitializeLanguageSelector();
            InitializeApprovalScopes();
            InitializeTabs();
            InitializeEgoBackend();
            LoadMode();
            LoadPersistFullTokensSetting();
            ApplyMode(animate: false);
            RefreshLocalAgents(true);

            Find<Button>("DoubaoCopyButton").Click += delegate { CopyDoubaoConnection(); };
            sidekickSettings = SidekickSettings.Read();
            sidekickPage = new SidekickPage(sidekickSettings);
            if(!FullAccess)window.ContentRendered += delegate { sidekickPage.FirstDisclosure(); };
            Microsoft.Win32.SessionSwitchEventHandler onSession = delegate(object sender, Microsoft.Win32.SessionSwitchEventArgs e) {
                if(e.Reason==Microsoft.Win32.SessionSwitchReason.SessionLock ||
                   e.Reason==Microsoft.Win32.SessionSwitchReason.ConsoleDisconnect ||
                   e.Reason==Microsoft.Win32.SessionSwitchReason.RemoteDisconnect)
                    window.Dispatcher.BeginInvoke(new Action(delegate {
                        if(sidekickSettings.DesktopDuration=="session") sidekickPage.SecurityReset();
                    }));
            };
            Microsoft.Win32.SystemEvents.SessionSwitch += onSession;
            window.Closed += delegate { Microsoft.Win32.SystemEvents.SessionSwitch -= onSession;
                try {SidekickSettings.EndTemporaryDesktop();}catch(System.IO.IOException){} };
            sidekickPage.LocalModelConnectionRequested += delegate { OpenLocalModelConnectionSettings(); };
            sidekickPage.TrustedSidekickRequested += delegate {
                if (runtime.Root != null) new GrantsWindow(window, runtime.Root).ShowDialog();
                else MessageBox.Show(window, I18n.T("scope.no_env"), I18n.T("bar.remember"), MessageBoxButton.OK, MessageBoxImage.Information);
            };
            sidekickPage.IsBarOpenQuery += delegate { return textBar != null; };
            sidekickPage.OpenBarRequested += delegate { OpenSidekickBar(); };
            sidekickPage.RunTemplateRequested += delegate(TaskTemplate tpl) {
                if (!sidekickSettings.Enabled || (textBar != null && textBar.StopPending)) return;
                OpenSidekickBar();
                UpdateSidekickStatusPill();
                if (textBar != null) textBar.RunTemplate(tpl);
            };
            sidekickPage.SidekickEnableBlockReason = SidekickEnableBlockReason;
            sidekickPage.SubtitlePreviewRequested += delegate(string sample) { ShowSubtitlePreview(sample); };
            sidekickPage.SettingsChanged += delegate(SidekickSettings sk, PlannerSettings pl, VoiceSettings vo, SubtitleSettings sub)
            {
                bool wasEnabled = sidekickSettings.Enabled;
                sidekickSettings = sk.Clone();
                UpdateSidekickStatusPill();
                if (!sidekickSettings.Enabled)
                {
                    StopAllSidekickComponents();
                }
                else
                {
                    if (!wasEnabled && textBar == null) OpenSidekickBar();
                    if (textBar != null) textBar.ApplySidekickSettings(sidekickSettings, pl, vo, sub);
                    if (previewSubtitle != null) previewSubtitle.ApplySidekickSettings(null, null, null, sub);
                }
                sidekickPage.UpdateSuiteSummary();
            };
            Find<ContentControl>("SidekickPageHost").Content = sidekickPage;
            DesignSystem.NormalizeForm(sidekickPage);
            InitializeSettingsNavigation();
            InitializeOAuthClientsUi();
            InitializeCollaborationView();
            var portRetryBtn = Find<Button>("PortRetryProbeButton");
            if (portRetryBtn != null)
                portRetryBtn.Click += delegate { fullAccess.RetryPortProbe(); UpdateView(); };
            var portForceBtn = Find<Button>("PortForceStartButton");
            if (portForceBtn != null)
                portForceBtn.Click += delegate { if (!updateInProgress && fullAccess.CanStartEnvironment) fullAccess.Start(true); };
            var portInspectBtn = Find<Button>("PortInspectProcessButton");
            if (portInspectBtn != null)
                portInspectBtn.Click += delegate { ShowPortProcessDialog(); };
            Find<Border>("BarSidekickPill").MouseLeftButtonUp += delegate {
                SwitchPage(true);
                if(textBar != null && textBar.StopPending) StopAllSidekickComponents();
            };
            Find<Button>("TextBarButton").Click += delegate {
                SwitchPage(true);
                // The old entry navigates to settings; only an explicit master toggle enables Sidekick.
                if (!sidekickSettings.Enabled) return;
                OpenSidekickBar();
                UpdateSidekickStatusPill();
            };
            UpdateSidekickStatusPill();
            if (sidekickSettings.Enabled)
                window.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, new Action(OpenSidekickBar));
            localAgentRefreshButton.Click += delegate
            {
                if (LocalAgentWarmup.State == LocalAgentWarmupState.Failed) LocalAgentWarmup.Start(true);
                RefreshLocalAgents(true);
            };
            Find<Button>("LocalAgentOpenLogButton").Click += delegate
            {
                string logError;
                if (!LocalAgentConnector.OpenTestLog(out logError))
                    ShowLocalAgentFeedback(I18n.F("agent.test_log_open_failed", logError), SemanticTone.Error);
            };
            agentTransportStdioButton.Click += delegate { SetAgentTransport(LocalAgentTransport.Stdio); };
            agentTransportHttpButton.Click += delegate { SetAgentTransport(LocalAgentTransport.LocalHttp); };
            LocalAgentWarmup.Changed += HandleLocalAgentWarmupChanged;
            UpdateLocalAgentWarmupUi();
            LocalAgentWarmup.Start();
            tokensRefreshButton.Click += delegate { RefreshFullAccessTokensUi(true); };
            remoteAccessSwitchToggle.Click += delegate { HandleRemoteSwitchToggle(remoteAccessSwitchToggle.IsChecked == true); };
            Find<Button>("RemoteAccessExplicitClose").Click += delegate { HandleRemoteSwitchToggle(false, true); };
            remoteAccessHoursCombo.SelectionChanged += delegate { if (!suppressRemoteSwitchEvents) HandleRemoteSwitchToggle(remoteAccessSwitchToggle.IsChecked == true); };
            localTokenCopyButton.Click += delegate { HandleTokenCopy("local_http"); };
            localTokenRotateButton.Click += delegate { HandleTokenRotate("local_http"); };
            localTokenRevokeButton.Click += delegate { HandleTokenRevoke("local_http"); };
            tunnelTokenCopyButton.Click += delegate { HandleTokenCopy("public_tunnel"); };
            tunnelTokenRotateButton.Click += delegate { HandleTokenRotate("public_tunnel"); };
            tunnelTokenRevokeButton.Click += delegate { HandleTokenRevoke("public_tunnel"); };

            action.Click += ToggleConnection;
            control.Click += ToggleControl;
            installButton.Click += InstallEnvironment;
            installLogButton.Click += OpenInstallLog;
            reveal.Click += ToggleAddress;
            copy.Click += CopyAddress;
            authorization.Click += ShowAuthorizationSettings;
            updateButton.Click += HandleUpdateClick;
            var aboutContactBtn = Find<Button>("AboutContactEmailButton");
            if (aboutContactBtn != null)
            {
                aboutContactBtn.Click += delegate
                {
                    try
                    {
                        Process.Start(new ProcessStartInfo("mailto:yuluo4106@gmail.com") { UseShellExecute = true });
                    }
                    catch
                    {
                        try { Clipboard.SetText("yuluo4106@gmail.com"); } catch { }
                    }
                };
            }
            var aboutContactCopyBtn = Find<Button>("AboutContactCopyButton");
            if (aboutContactCopyBtn != null)
            {
                aboutContactCopyBtn.Click += delegate
                {
                    CopyTextWithFlash("yuluo4106@gmail.com", aboutContactCopyBtn, I18n.T("conn.copy"));
                };
            }
            pauseResumeSwarmButton.Click += ToggleSwarmPause;
            releaseAllLocksButton.Click += ReleaseAllHubLocks;
            cancelAllDispatchesButton.Click += CancelAllHubDispatches;
            tailscaleToggleButton.Click += ToggleTailscaleExtension;
            tailscaleCopyButton.Click += CopyTailscaleUrl;
            oauthBarApproveButton.Click += OnOAuthBarApprove;
            oauthBarDenyButton.Click += OnOAuthBarDeny;
            oauthBarCopyButton.Click += OnOAuthBarCopy;
            oauthBarCode.MouseLeftButtonUp += delegate { OnOAuthBarCopy(null, null); };
            oauthBarRevertTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(4.5) };
            oauthBarRevertTimer.Tick += delegate { HideOAuthBar(); };
            // The authorization-code panel stays on the home page and shows an idle state.
            HideOAuthBar();
            updateManager.Updated += delegate
            {
                if (!window.Dispatcher.HasShutdownStarted && !window.Dispatcher.HasShutdownFinished)
                    window.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(RefreshUpdateButton));
            };
            safeModeButton.Click += delegate { SelectMode(ConsoleModeStore.SafeMode); };
            fullModeButton.Click += delegate { SelectMode(ConsoleModeStore.FullAccessMode); };
            modeSwitchHost.SizeChanged += delegate { AnimateThumb(FullAccess, animate: false); };
            address.AddHandler(CommandManager.PreviewExecutedEvent,
                new ExecutedRoutedEventHandler(CopyRevealedAddress));
            Find<Button>("MinimizeButton").Click += delegate { SystemCommands.MinimizeWindow(window); };
            Find<Button>("MaximizeButton").Click += delegate
            {
                if (window.WindowState == WindowState.Maximized)
                    SystemCommands.RestoreWindow(window);
                else
                    SystemCommands.MaximizeWindow(window);
            };
            Find<Button>("CloseButton").Click += delegate { window.Close(); };
            window.StateChanged += delegate { UpdateMaximizeIcon(); };
            window.SourceInitialized += delegate { UseSystemCorners(); };
            window.Deactivated += delegate { if (revealed) HideAddress(); };
            window.PreviewKeyDown += OnKeyDown;
            window.Closing += OnClosing;
            window.Closed += delegate
            {
                languageUiClosed = true;
                // OnClosing has already confirmed the companion is retired.
                if(previewSubtitle!=null){try{previewSubtitle.Close();}catch{} previewSubtitle=null;}
                wakeupListenerStopping = true;
                if (this.showWindowEvent != null)
                {
                    try { this.showWindowEvent.Set(); }
                    catch { }
                }
                DisposeTrayIcon();
                LocalAgentWarmup.Changed -= HandleLocalAgentWarmupChanged;
                LocalAgentWarmup.Stop();
                I18n.Changed -= OnLanguageChanged;
                Microsoft.Win32.SystemEvents.PowerModeChanged -= OnPowerModeChanged;
                feedbackTimer.Stop();
                connectorTimer.Stop();
                coordinationTimer.Stop();
                if (tokenStatusRefresh != null) tokenStatusRefresh.Dispose();
                Interlocked.Increment(ref egoMutationEpoch);
                if (egoStatusRefresh != null) egoStatusRefresh.Dispose();
                oauthCountdownTimer.Stop();
                oauthBarRevertTimer.Stop();
                CloseOAuthConsentWindow();
                CloseCollaborationSidebar();
                fullAccessTunnelTimer.Stop();
                customDomainTimer.Stop();
                updateCheckTimer.Stop();
                fullAccess.Dispose();
                runtime.Dispose();
                if (sleepPreventionActive)
                {
                    sleepPreventionActive = false;
                    SetThreadExecutionState(EsContinuous);
                }
            };
            window.SizeChanged += delegate { FitLayout(); };
            runtime.Changed += delegate {
                if (revealed && !FullAccess && runtime.Reason == "fallback-online" && address.Text != runtime.FallbackUrl) HideAddress();
                if (revealed && !FullAccess && runtime.Reason != "fallback-online" && address.Text.IndexOf(".ts.net/mcp", StringComparison.OrdinalIgnoreCase) >= 0) HideAddress();
                UpdateView();
            };
            fullAccess.Changed += delegate {
                if (revealed && FullAccess && fullAccess.TunnelPhase == "fallback-online" && address.Text != fullAccess.TunnelPublicUrl) HideAddress();
                if (revealed && FullAccess && fullAccess.TunnelPhase != "fallback-online" && address.Text.IndexOf(".ts.net/mcp", StringComparison.OrdinalIgnoreCase) >= 0) HideAddress();
                UpdateView();
            };
            fullAccess.TunnelOnline += delegate
            {
                if (fullAccessTunnelStatus != FullAccessTunnelState.Connected)
                    fullAccessTunnelStatus = FullAccessTunnelState.Checking;
                ProbeFullAccessTunnel(this, EventArgs.Empty);
            };

            ApplyLanguage();
            InitializeTrayIcon();
            StartWakeupListener();
            UpdateView();
            connectorTimer.Start();
            coordinationTimer.Start();
            RefreshCoordinationStatusAsync();
            RefreshAuthorizationLabel();
            RefreshUpdateButton();
            updateCheckTimer.Start();
            updateManager.CheckSilentAsync();
            FitLayout();
            if (!string.IsNullOrEmpty(AppPaths.LastMigrationWarning))
            {
                window.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, new Action(delegate
                {
                    MessageBox.Show(window, AppPaths.LastMigrationWarning, I18n.T("migration.warning_title"), MessageBoxButton.OK, MessageBoxImage.Warning);
                }));
            }
        }

        internal static void SetPrivateClipboardText(string value)
        {
            var data = new System.Windows.DataObject();
            data.SetData(System.Windows.DataFormats.UnicodeText, value, false);
            data.SetData("CanIncludeInClipboardHistory", new System.IO.MemoryStream(new byte[4]), false);
            data.SetData("CanUploadClipboardDataToCloud", new System.IO.MemoryStream(new byte[4]), false);
            System.Windows.Clipboard.SetDataObject(data, true);
        }

        private void InitializeLanguageSelector()
        {
            if (languageSelector == null)
                return;
            languageSelector.ItemsSource = I18n.SupportedLocales;
            TranslateTabs();
            SelectLanguageInDropdown(I18n.CurrentLocale);
            languagePreferenceFeedback = new LanguagePreferenceFeedback(window, languageSelector);
            languageSelector.SelectionChanged += OnLanguageSelectionChanged;
            I18n.Changed += OnLanguageChanged;
            Microsoft.Win32.SystemEvents.PowerModeChanged += OnPowerModeChanged;
            var openRemoteBtn = Find<Button>("OpenRemoteConfigButton");
            if (openRemoteBtn != null)
                openRemoteBtn.Click += delegate { NavigateSettings("Remote"); };
        }

        private void SelectLanguageInDropdown(string locale)
        {
            if (languageSelector == null)
                return;
            updatingLanguageSelection = true;
            try
            {
                for (var i = 0; i < I18n.SupportedLocales.Length; i++)
                {
                    if (string.Equals(I18n.SupportedLocales[i].Code, locale, StringComparison.OrdinalIgnoreCase))
                    {
                        languageSelector.SelectedItem = I18n.SupportedLocales[i];
                        languageSelector.SelectedIndex = i;
                        return;
                    }
                }
            }
            finally
            {
                updatingLanguageSelection = false;
            }
        }

        private void OnLanguageSelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            if (updatingLanguageSelection || languageSelector == null)
                return;
            var selected = languageSelector.SelectedItem as LocaleOption;
            if (selected != null && languagePreferenceFeedback != null)
                languagePreferenceFeedback.ChangeLocale(selected.Code);
        }

        private void OnLanguageChanged(object sender, EventArgs e)
        {
            if (languageUiClosed || window.Dispatcher.HasShutdownStarted || window.Dispatcher.HasShutdownFinished)
                return;
            window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
            {
                if (languageUiClosed || window.Dispatcher.HasShutdownStarted || window.Dispatcher.HasShutdownFinished) return;
                SelectLanguageInDropdown(I18n.CurrentLocale);
                ApplyLanguage();
                TranslateTabs();
                TranslateEgoBackend();
                if (oauthPopup != null)
                    oauthPopup.Retranslate();
                if (textBar != null)
                    textBar.ApplyLanguage();
                ApplyMode(animate: false);
                UpdateView();
                UpdateConnectorStatus();
                RefreshCoordinationStatusAsync();
                RefreshAuthorizationLabel();
                RefreshUpdateButton();
                FitLayout();
                window.Dispatcher.BeginInvoke(DispatcherPriority.Loaded, new Action(delegate
                {
                    if (languageUiClosed || window.Dispatcher.HasShutdownStarted || window.Dispatcher.HasShutdownFinished) return;
                    AnimateThumb(FullAccess, animate: false);
                }));
            }));
        }

        private void ApplyLanguage()
        {
            SelectLanguageInDropdown(I18n.CurrentLocale);
            window.Title = I18n.T("app.window_title");
            Find<TextBlock>("HeaderSubtitle").Text = I18n.T("app.subtitle");
            Find<TextBlock>("FullAccessNoticeTitle").Text = I18n.T("mode.banner_title");
            Find<TextBlock>("FullAccessNoticeText").Text = I18n.T("mode.banner_body");
            Find<TextBlock>("PersistFullTokensLabel").Text = I18n.T("full.persist_tokens");
            AutomationProperties.SetName(persistFullTokensToggle, I18n.T("full.persist_tokens"));
            Find<TextBlock>("AddressTitle").Text = I18n.T("address.title");
            AutomationProperties.SetName(address, I18n.T("address.box_name"));
            Find<TextBlock>("PublicEntryModeLabel").Text = I18n.T("cd.mode_label");
            Find<TextBlock>("EntryModeStandardLabel").Text = I18n.T("cd.mode_standard");
            Find<TextBlock>("EntryModeCustomDomainLabel").Text = I18n.T("cd.mode_custom");
            Find<TextBlock>("EntryModeTailscaleLabel").Text = I18n.T("cd.mode_tailscale");
            Find<TextBlock>("CustomDomainSaveLabel").Text = I18n.T("cd.btn_save");
            Find<TextBlock>("CustomDomainTestLabel").Text = I18n.T("cd.btn_test");
            Find<TextBlock>("CustomDomainLogLabel").Text = I18n.T("tunnel.view_log");
            customDomainHintText.Text = I18n.T("cd.hint");
            AutomationProperties.SetName(customDomainUrlBox, I18n.T("cd.url_box_name"));
            RefreshCustomDomainUi();
            Find<TextBlock>("ConnectorTitle").Text = I18n.T("connector.title");
            Find<TextBlock>("BarModeLabel").Text = I18n.T("bar.mode");
            Find<TextBlock>("BarLocalLabel").Text = I18n.T("tile.local_label");
            Find<TextBlock>("BarTunnelLabel").Text = I18n.T("tile.tunnel_label");
            Find<TextBlock>("BarEntryLabel").Text = I18n.T("bar.entry");
            Find<TextBlock>("BarSidekickLabel").Text = I18n.T("sidekick.nav_tab");
            Find<TextBlock>("TextBarLabel").Text = I18n.T("sidekick.open_bar");
            var openRemoteLbl = Find<TextBlock>("OpenRemoteConfigLabel");
            if (openRemoteLbl != null) openRemoteLbl.Text = I18n.T("action.open_remote_config");
            var openRemoteBtnA = Find<Button>("OpenRemoteConfigButton");
            if (openRemoteBtnA != null) AutomationProperties.SetName(openRemoteBtnA, I18n.T("action.open_remote_config"));
            var advTitle = Find<TextBlock>("AdvancedTitle");
            if (advTitle != null) advTitle.Text = I18n.T("advanced.title");
            UpdateSidekickStatusPill();
            if (sidekickPage != null) sidekickPage.ApplyLanguage();
            TranslateSettingsNavigation();
            TranslateOAuthClientsUi();
            TranslateCollaborationView();
            var portRetryLbl = Find<TextBlock>("PortRetryProbeLabel");
            if (portRetryLbl != null) portRetryLbl.Text = I18n.T("port.btn_retry");
            var portForceLbl = Find<TextBlock>("PortForceStartLabel");
            if (portForceLbl != null) portForceLbl.Text = I18n.T("port.btn_start_direct");
            var portInspectLbl = Find<TextBlock>("PortInspectProcessLabel");
            if (portInspectLbl != null) portInspectLbl.Text = I18n.T("port.btn_inspect_process");
            Find<TextBlock>("LocalAgentTitle").Text = I18n.T("agent.title");
            Find<Expander>("AgentConnectionDetails").Header = I18n.T("agent.connection_details");
            Find<TextBlock>("LocalAgentHint").Text = I18n.T("agent.hint");
            Find<TextBlock>("LocalAgentRefreshLabel").Text = I18n.T("agent.refresh");
            Find<TextBlock>("LocalAgentOpenLogLabel").Text = I18n.T("agent.test_log_button");
            Find<TextBlock>("AgentTransportStdioLabel").Text = I18n.T("agent.transport_stdio");
            Find<TextBlock>("AgentTransportHttpLabel").Text = I18n.T("agent.transport_http");
            UpdateAgentTransportUi();
            UpdateLocalAgentWarmupUi();
            Find<TextBlock>("DoubaoCopyLabel").Text = I18n.T("agent.doubao_copy");
            Find<TextBlock>("DoubaoHint").Text = I18n.T("agent.doubao_hint");
            localAgentEmptyText.Text = I18n.T("agent.empty");
            Find<TextBlock>("TokensCardTitle").Text = I18n.T("tokens.title");
            Find<TextBlock>("TokensCardHint").Text = I18n.T("tokens.hint");
            Find<TextBlock>("TokensRefreshLabel").Text = I18n.T("agent.refresh");
            Find<TextBlock>("RemoteAccessSwitchLabel").Text = I18n.T("tokens.remote_switch_label");
            Find<TextBlock>("RemoteAutoCloseLabel").Text = I18n.T("tokens.auto_close_label");
            Find<Button>("RemoteAccessExplicitClose").Content = I18n.T("tokens.explicit_close");
            AutomationProperties.SetName(remoteAccessSwitchToggle, I18n.T("tokens.remote_switch_label"));
            AutomationProperties.SetName(remoteAccessHoursCombo, I18n.T("tokens.auto_close_label"));
            foreach (var item in remoteAccessHoursCombo.Items)
            {
                var option = item as ComboBoxItem;
                if (option != null && option.Tag != null)
                    option.Content = I18n.T("tokens.hours_" + option.Tag.ToString());
            }
            Find<TextBlock>("LocalTokenTitle").Text = I18n.T("tokens.local_title");
            Find<TextBlock>("TunnelTokenTitle").Text = I18n.T("tokens.tunnel_title");
            Find<TextBlock>("LocalTokenCopyLabel").Text = I18n.T("tokens.copy");
            Find<TextBlock>("LocalTokenRotateLabel").Text = I18n.T("tokens.rotate");
            Find<TextBlock>("LocalTokenRevokeLabel").Text = I18n.T("tokens.revoke");
            Find<TextBlock>("TunnelTokenCopyLabel").Text = I18n.T("tokens.copy");
            Find<TextBlock>("TunnelTokenRotateLabel").Text = I18n.T("tokens.rotate");
            Find<TextBlock>("TunnelTokenRevokeLabel").Text = I18n.T("tokens.revoke");
            Find<TextBlock>("LegacyCredsNoticeText").Text = I18n.T("tokens.legacy_notice");
            RefreshFullAccessTokensUi(false);
            Find<TextBlock>("SwarmKpiOnlineLabel").Text = I18n.T("coord.kpi_online");
            Find<TextBlock>("SwarmKpiLocksLabel").Text = I18n.T("coord.kpi_locks");
            Find<TextBlock>("SwarmKpiTasksLabel").Text = I18n.T("coord.kpi_tasks");
            Find<TextBlock>("SwarmKpiDispatchLabel").Text = I18n.T("coord.kpi_dispatches");
            advancedTitle.Text = I18n.T("advanced.title");
            RenderLocalAgentRows();
            coordinationTitle.Text = I18n.T("coord.title");
            authorizationProgressTitle.Text = I18n.T("oauth.card.title");
            RenderOAuthProgress(lastOAuthProgress);
            oauthBarApproveLabel.Text = I18n.T("oauth.bar.open_popup");
            oauthBarDenyLabel.Text = I18n.T("oauth.bar.deny");
            oauthBarCopyLabel.Text = I18n.T("oauth.bar.copy");
            // The idle panel is only re-rendered by backend snapshots, which never arrive offline.
            if (oauthBarIdle)
            {
                oauthBarTitle.Text = I18n.T("oauth.bar.title");
                oauthBarSource.Text = I18n.T("oauth.card.empty");
            }
            AutomationProperties.SetName(oauthBarApproveButton, I18n.T("oauth.bar.open_popup"));
            AutomationProperties.SetName(oauthBarDenyButton, I18n.T("oauth.bar.deny"));
            AutomationProperties.SetName(oauthBarCopyButton, I18n.T("oauth.bar.copy"));
            pauseResumeSwarmLabel.Text = swarmPaused ? I18n.T("coord.resume_swarm") : I18n.T("coord.pause_swarm");
            AutomationProperties.SetName(pauseResumeSwarmButton, I18n.T("coord.pause_swarm_name"));
            Find<TextBlock>("ReleaseAllLocksLabel").Text = I18n.T("coord.release_locks");
            AutomationProperties.SetName(releaseAllLocksButton, I18n.T("coord.release_locks_name"));
            Find<TextBlock>("CancelAllDispatchesLabel").Text = I18n.T("coord.cancel_dispatches");
            AutomationProperties.SetName(cancelAllDispatchesButton, I18n.T("coord.cancel_dispatches_name"));
            tailscaleTitle.Text = I18n.T("ts.title");
            Find<CheckBox>("TunnelAutoFallbackToggle").Content = I18n.T("tunnel.auto_fallback");
            Find<TextBlock>("TunnelFallbackHint").Text = I18n.T("tunnel.fallback_hint");
            Find<Button>("TunnelLogButton").Content = I18n.T("tunnel.view_log");
            Find<Button>("TunnelFixAclButton").Content = I18n.T("tunnel.fix_acl_btn");
            AutomationProperties.SetName(tailscaleToggleButton, I18n.T("ts.toggle_name"));
            AutomationProperties.SetName(tailscaleCopyButton, I18n.T("ts.copy_name"));
            if (!tailscaleExtensionActive && string.IsNullOrEmpty(tailscaleErrorOverride))
                tailscaleStatus.Text = I18n.T("ts.status_inactive");
            tailscaleToggleLabel.Text = tailscaleExtensionActive ? I18n.T("ts.btn_stop") : I18n.T("ts.btn_start");
            tailscaleCopyLabel.Text = I18n.T("address.copy");
            UpdateTrayTexts();
            Find<TextBlock>("ModeTitle").Text = I18n.T("mode.section_title");
            Find<TextBlock>("SafeModeLabel").Text = I18n.T("mode.safe");
            AutomationProperties.SetName(safeModeButton, I18n.T("mode.safe_name"));
            Find<TextBlock>("FullModeLabel").Text = I18n.T("mode.full");
            AutomationProperties.SetName(fullModeButton, I18n.T("mode.full_name"));
            Find<TextBlock>("ScopeTitle").Text = I18n.T("scope.title");
            Find<TextBlock>("SilentPromptLabel").Text = I18n.T("scope.silent_prompts");
            AutomationProperties.SetName(scopeOnly, I18n.T("scope.silent_prompts"));
            Find<TextBlock>("AuthorizationLabel").Text = I18n.T("auth.btn.label");
            AutomationProperties.SetName(authorization, I18n.T("auth.btn.name"));
            AutomationProperties.SetName(updateButton, I18n.T("update.name"));
            var aboutEmailLbl = Find<TextBlock>("AboutContactEmailLabel");
            if (aboutEmailLbl != null) aboutEmailLbl.Text = I18n.T("about.contact_email_label");
            var aboutCopyLbl = Find<TextBlock>("AboutContactCopyLabel");
            if (aboutCopyLbl != null) aboutCopyLbl.Text = I18n.T("conn.copy");
            if (languageSelector != null)
            {
                if (languagePreferenceFeedback != null)
                    languagePreferenceFeedback.RefreshLabels();
                else
                    languageSelector.ToolTip = I18n.T("app.lang_tooltip");
                AutomationProperties.SetName(languageSelector, I18n.T("app.lang_name"));
            }
            var minimize = Find<Button>("MinimizeButton");
            minimize.ToolTip = I18n.T("app.minimize");
            AutomationProperties.SetName(minimize, I18n.T("app.minimize"));
            var close = Find<Button>("CloseButton");
            close.ToolTip = I18n.T("app.close_window");
            AutomationProperties.SetName(close, I18n.T("app.close_window"));
            UpdateMaximizeIcon();

            Find<TextBlock>("RevealLabel").Text = revealed ? I18n.T("address.hide") : I18n.T("address.reveal");
            AutomationProperties.SetName(reveal, revealed ? I18n.T("address.hide_name") : I18n.T("address.reveal_name"));
            AutomationProperties.SetName(copy, I18n.T("address.copy_name"));
            if (!feedbackTimer.IsEnabled)
                Find<TextBlock>("CopyLabel").Text = I18n.T("address.copy");

            foreach (var scope in ApprovalScopeSettingsStore.Scopes)
            {
                ToggleButton chip;
                if (scopeOptions.TryGetValue(scope.Key, out chip))
                {
                    chip.Content = scope.Value;
                    AutomationProperties.SetName(chip, scope.Value);
                }
            }
            if (!FullAccess)
            {
                scopeStatus.Foreground = Muted;
                scopeStatus.Text = runtime.Root == null ? I18n.T("scope.no_env") : I18n.T("scope.save_hint");
            }
        }

        private T Find<T>(string name) where T : class
        {
            return (T)window.FindName(name);
        }

        private bool FullAccess
        {
            get { return mode == ConsoleModeStore.FullAccessMode; }
        }

        private bool AnythingRunning
        {
            get
            {
                return runtime.Mode != LauncherMode.Idle && runtime.Mode != LauncherMode.Faulted ||
                    fullAccess.IsRunning || (FullAccess && fullAccess.IsPortListening && !fullAccess.PortHalfDead);
            }
        }

        private void LoadMode()
        {
            if (runtime.Root == null)
                return;
            modeStore = new ConsoleModeStore(runtime.Root);
            try
            {
                mode = modeStore.Read();
            }
            catch (Exception error)
            {
                if (!ConsoleModeStore.IsSettingsError(error))
                    throw;
                mode = ConsoleModeStore.SafeMode;
            }
        }

        private void LoadPersistFullTokensSetting()
        {
            var enabled = false;
            if (runtime.Root != null)
            {
                try
                {
                    enabled = new ConsoleSettingsStore(runtime.Root).ReadPersistFullTokens();
                }
                catch (Exception error)
                {
                    if (!ConsoleModeStore.IsSettingsError(error))
                        throw;
                }
            }
            fullAccess.PersistFullTokens = enabled;
            persistFullTokensToggle.IsChecked = enabled;
            persistFullTokensToggle.Checked += PersistFullTokensChanged;
            persistFullTokensToggle.Unchecked += PersistFullTokensChanged;
        }

        private void PersistFullTokensChanged(object sender, RoutedEventArgs e)
        {
            var enabled = persistFullTokensToggle.IsChecked == true;
            fullAccess.PersistFullTokens = enabled;
            if (runtime.Root == null)
                return;
            try
            {
                new ConsoleSettingsStore(runtime.Root).SavePersistFullTokens(enabled);
            }
            catch (Exception error)
            {
                if (!ConsoleModeStore.IsSettingsError(error))
                    throw;
                // The in-memory choice still applies to the next launch;
                // only remembering it across console restarts failed.
            }
        }

        private void SelectMode(string target)
        {
            if (target == mode || closing)
                return;
            if (tabBusy || egoMutationPending != 0 || egoDisableFailed || updateInProgress)
            {
                Find<TextBlock>("ModeStatus").Text = I18n.T("tabs.wait_settings");
                Find<TextBlock>("ModeStatus").Foreground = AmberInk;
                return;
            }
            if (FullAccess && fullAccess.PortStatusApplicable && !fullAccess.PortStatusKnown &&
                !fullAccess.PortProbeTimedOut && !fullAccess.PortHalfDead && !fullAccess.IsRunning)
            {
                Find<TextBlock>("ModeStatus").Text = I18n.T("state.checking");
                Find<TextBlock>("ModeStatus").Foreground = AmberInk;
                return;
            }
            if (AnythingRunning)
            {
                Find<TextBlock>("ModeStatus").Text = I18n.T("mode.status_stop_first");
                Find<TextBlock>("ModeStatus").Foreground = AmberInk;
                return;
            }
            if (modeStore != null)
            {
                try
                {
                    modeStore.Save(target);
                }
                catch (Exception error)
                {
                    if (!ConsoleModeStore.IsSettingsError(error))
                        throw;
                    Find<TextBlock>("ModeStatus").Text = I18n.T("mode.status_save_failed");
                    Find<TextBlock>("ModeStatus").Foreground = ErrorInk;
                    return;
                }
            }
            if (tokenStatusRefresh != null) tokenStatusRefresh.Invalidate();
            Interlocked.Increment(ref egoMutationEpoch);
            if (egoStatusRefresh != null) egoStatusRefresh.Invalidate();
            tokenStatusKnown = false;
            egoStatusKnown = false;
            RenderUnknownTokens();
            RenderUnknownEgo();
            fullAccess.InvalidatePortObservation();
            if (target == ConsoleModeStore.FullAccessMode)
                modeBeforeFullAccess = mode;
            restoreAfterFullAccess = false;
            mode = target;
            ApplyMode(animate: true);
            UpdateView();
            Notify(Find<TextBlock>("ModeStatus"));
        }

        private void ApplyMode(bool animate)
        {
            var full = FullAccess;
            fullAccess.SetPortObservationEnabled(full);
            if (tabMode != full) LoadTabs("read");
            RefreshEgoBackend(false);
            Find<Ellipse>("HeaderModeDot").Fill = SemanticDotBrush(full ? SemanticTone.Warn : SemanticTone.Ok);

            Find<TextBlock>("HeaderModeText").Text = full ? I18n.T("mode.full") : I18n.T("mode.safe");
            SyncSettingsModeBadge();
            Find<TextBlock>("HeaderModeText").Foreground = DesktopTheme.Brush(full ? "HeroModeFgWarn" : "HeroModeFgSafe");
            Find<TextBlock>("HeroModeText").Text = full ? I18n.T("mode.full_dev") : I18n.T("mode.safe");
            Find<TextBlock>("HeroModeText").Foreground = DesktopTheme.Brush(full ? "HeroModeFgWarn" : "HeroModeFgSafe");
            Find<TextBlock>("HeroTitle").Text = full ? I18n.T("hero.title_full") : I18n.T("hero.title_safe");
            Find<Border>("FullAccessNotice").Visibility = full ? Visibility.Visible : Visibility.Collapsed;
            if (fullAccessTokensCard != null)
            {
                fullAccessTokensCard.Visibility = full ? Visibility.Visible : Visibility.Collapsed;
                if (full) RefreshFullAccessTokensUi(true);
            }
            Find<TextBlock>("SafeModeLabel").Foreground = full ? Muted : DesktopTheme.Brush("ThumbInkActive");
            Find<TextBlock>("FullModeLabel").Foreground = full ? DesktopTheme.Brush("ThumbInkWarn") : Muted;
            Find<TextBlock>("SafeModeLabel").FontWeight = full ? FontWeights.Normal : FontWeights.SemiBold;
            Find<TextBlock>("FullModeLabel").FontWeight = full ? FontWeights.SemiBold : FontWeights.Normal;
            Find<TextBlock>("ModeDescription").Text = full
                ? I18n.T("mode.desc_full")
                : I18n.T("mode.desc_safe");
            Find<TextBlock>("LocalLabel").Text = I18n.T("tile.local_label");
            Find<TextBlock>("LocalAddress").Text = fullAccess.LocalAddress;
            Find<TextBlock>("TunnelLabel").Text = I18n.T("tile.tunnel_label");
            Find<TextBlock>("TunnelAddress").Text = fullAccess.TunnelDisplay;
            Find<TextBlock>("AddressHint").Text = full
                ? I18n.T("address.hint_full")
                : I18n.T("address.hint_safe");
            Find<TextBlock>("AddressMask").Text = I18n.T("address.mask_hidden");

            fullAccessTunnelTimer.Stop();
            fullAccessTunnelStatus = runtime.HasUrl
                ? FullAccessTunnelState.Disconnected : FullAccessTunnelState.Unconfigured;
            fullAccessPublicAddress = null;

            AnimateThumb(full, animate);
            lastFull = full;
        }

        private void AnimateThumb(bool full, bool animate)
        {
            var travel = Math.Max(0, (modeSwitchHost.ActualWidth - 6) / 2);
            var target = full ? travel : 0;
            if (!animate || !SystemParameters.ClientAreaAnimation)
            {
                modeThumbTransform.BeginAnimation(TranslateTransform.XProperty, null);
                modeThumbTransform.X = target;
                return;
            }
            modeThumbTransform.BeginAnimation(TranslateTransform.XProperty,
                new DoubleAnimation(target, new Duration(TimeSpan.FromMilliseconds(260)))
                {
                    EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
                });
        }

        private void FitLayout()
        {
            var width = window.ActualWidth > 0 ? window.ActualWidth : window.Width;
            var compact = width < 760;
            var pageMargin = compact ? 14 : 20;
            var page = Find<Grid>("Page");
            page.Margin = new Thickness(pageMargin, 16, pageMargin, 28);
            page.Width = Math.Min(960, Math.Max(260, width - pageMargin * 2 - 24));
            Find<Grid>("Header").Margin = compact ? new Thickness(14, 6, 10, 2) : new Thickness(20, 12, 12, 4);
            Find<Border>("StatusBarStrip").Padding = compact ? new Thickness(14, 10, 14, 0) : new Thickness(20, 16, 20, 0);
            ArrangeSettingsStatusBar(compact);
            ArrangeLegacyHeaderLinks(width);
            ArrangePolishedConnectionCard(compact);
            var iconOnly = width < 560;
            authorization.Width = iconOnly ? 36 : double.NaN;
            Find<TextBlock>("AuthorizationLabel").Visibility = iconOnly ? Visibility.Collapsed : Visibility.Visible;
            Find<Border>("HeaderModeChip").Visibility = Visibility.Collapsed;

            var heroContent = Find<StackPanel>("HeroContent");
            heroContent.MaxWidth = Math.Max(260, page.Width - 48);
            Find<TextBlock>("HeroTitle").FontSize = compact ? 15 : 16;
            Find<TextBlock>("HeroState").FontSize = compact ? 26 : 34;

            ArrangeBody(false);

            modeSwitchHost.Width = double.NaN;
            modeSwitchHost.UpdateLayout();
            AnimateThumb(FullAccess, animate: false);

            var singleColumn = page.Width < 560;
            ArrangeHealthCards(Find<Grid>("Health"), Find<Border>("LocalTile"), Find<Border>("TunnelTile"), singleColumn);
        }

        internal static void ArrangeHealthCards(Grid health, Border local, Border tunnel, bool singleColumn)
        {
            Grid.SetColumn(local, 0);
            Grid.SetColumn(tunnel, singleColumn ? 0 : 1);
            Grid.SetRow(tunnel, singleColumn ? 1 : 0);
            Grid.SetRow(local, 0);
            // Each narrow, stacked card spans the full grid. Restore the
            // original two-column layout on resizing up.
            Grid.SetColumnSpan(local, singleColumn ? 2 : 1);
            Grid.SetColumnSpan(tunnel, singleColumn ? 2 : 1);
            health.RowDefinitions.Clear();
            health.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            if (singleColumn)
                health.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            local.Margin = singleColumn ? new Thickness(0) : new Thickness(0, 0, 6, 0);
            tunnel.Margin = singleColumn ? new Thickness(0, 8, 0, 0) : new Thickness(6, 0, 0, 0);
        }

        private void ArrangeBody(bool twoColumn)
        {
            // Keep single-column priority order declared in View.xaml so Advanced cards stay inside the Expander.
            arrangedWide = false;
        }

        // With no remote destination, the Sidekick bar can use the built-in
        // loopback backend. Only an explicit launch or Start button starts it.
        private bool LocalSidekickAvailable
        {
            get { return !FullAccess && ((sidekickSettings != null && sidekickSettings.Enabled) || runtime.LocalReady) &&
                         runtime.HasLocalEnv && !runtime.CanStartEnvironment; }
        }

        internal void StartLocalSidekick()
        {
            if (closing || updateInProgress || AnythingRunning || !LocalSidekickAvailable ||
                runtime.MissingReason() != "missing-public") return;
            if (UpdateApprovalSettings(save: false)) runtime.StartLocalOnly();
        }

        private async void ToggleConnection(object sender, RoutedEventArgs e)
        {
            if (FullAccess)
            {
                if (fullAccess.Mode == FullAccessMode.Idle || fullAccess.Mode == FullAccessMode.Faulted)
                {
                    if (!updateInProgress) fullAccess.Start(fullAccess.PortProbeTimedOut);
                }
                else if (fullAccess.Mode != FullAccessMode.Stopping)
                {
                    await fullAccess.StopAsync();
                    if (!closing && FullAccess && fullAccess.OwnedStopConfirmed && fullAccess.Mode == FullAccessMode.Idle)
                    {
                        restoreAfterFullAccess = true;
                        UpdateView();
                    }
                }
                return;
            }

            if (runtime.Mode == LauncherMode.Idle || runtime.Mode == LauncherMode.Faulted)
            {
                if (updateInProgress) return;
                if (LocalSidekickAvailable)
                {
                    if (UpdateApprovalSettings(save: true)) runtime.StartLocalOnly();
                    return;
                }
                if (!runtime.HasSshConfig && RuntimeController.IsExtensionModeEnabled())
                {
                    if (UpdateApprovalSettings(save: true))
                        ToggleTailscaleExtension(sender, e);
                    return;
                }
                if (runtime.CanStartEnvironment && UpdateApprovalSettings(save: true))
                    runtime.Start();
            }
            else if (runtime.Mode != LauncherMode.Stopping)
            {
                if (tailscaleExtensionActive)
                {
                    await Task.Run(delegate
                    {
                        try
                        {
                            Dictionary<string, object> ignored;
                            int ignoredStatus;
                            TryCallTunnelExtensionEndpoint("/_hub/admin/tunnel-extension/stop?keep_config=1", "POST", out ignoredStatus, out ignored);
                        }
                        catch { }
                    });
                }
                await runtime.StopAsync();
            }
        }

        private void InitializeApprovalScopes()
        {
            foreach (var scope in ApprovalScopeSettingsStore.Scopes)
            {
                var chip = new ToggleButton
                {
                    Content = scope.Value,
                    Style = (Style)window.FindResource("ScopeChip"),
                };
                AutomationProperties.SetName(chip, scope.Value);
                scopeOptions.Add(scope.Key, chip);
                scopeChecks.Children.Add(chip);
                chip.Checked += ApprovalSelectionChanged;
                chip.Unchecked += ApprovalSelectionChanged;
            }
            scopeOnly.Checked += ApprovalSelectionChanged;
            scopeOnly.Unchecked += ApprovalSelectionChanged;
            if (runtime.Root != null)
                UpdateApprovalSettings(save: false);
            else
                scopeStatus.Text = I18n.T("scope.no_env");
        }

        private void ApprovalSelectionChanged(object sender, RoutedEventArgs e)
        {
            scopeChecks.IsEnabled = scopeOnly.IsChecked == true;
            if (loadingScopes)
                return;
            UpdateApprovalSettings(save: true);
        }

        private bool UpdateApprovalSettings(bool save)
        {
            try
            {
                var store = new ApprovalScopeSettingsStore(runtime.Root);
                var selected = new Dictionary<string, bool>();
                foreach (var option in scopeOptions)
                    selected.Add(option.Key, option.Value.IsChecked == true);
                var preference = save ? store.Save(scopeOnly.IsChecked == true, selected) : store.Read();
                var scopes = (Dictionary<string, object>)preference["approval_scopes"];
                foreach (var option in scopeOptions)
                {
                    if (!scopes.ContainsKey(option.Key))
                        throw new System.IO.InvalidDataException();
                }
                loadingScopes = true;
                scopeOnly.IsChecked = Equals(preference["approval_mode"], "scope_only");
                foreach (var option in scopeOptions)
                    option.Value.IsChecked = Equals(scopes[option.Key], true);
                scopeChecks.IsEnabled = scopeOnly.IsChecked == true;
                scopeStatus.Foreground = Muted;
                scopeStatus.Text = I18n.T("scope.save_hint");
                return true;
            }
            catch (Exception error)
            {
                if (!ApprovalScopeSettingsStore.IsSettingsError(error))
                    throw;
                scopeStatus.Foreground = ErrorInk;
                scopeStatus.Text = save ? I18n.T("scope.save_failed") : I18n.T("scope.load_failed");
                Notify(scopeStatus);
                return false;
            }
            finally
            {
                loadingScopes = false;
            }
        }

        private void ToggleControl(object sender, RoutedEventArgs e)
        {
            if (closing || FullAccess) return;
            if (!runtime.ToggleControl())
            {
                SetControlStatus(I18n.T("control.send_failed"));
            }
        }

        private void ToggleAddress(object sender, RoutedEventArgs e)
        {
            if (revealed)
            {
                HideAddress();
                return;
            }

            try
            {
                if (FullAccess)
                {
                    if (fullAccessTunnelStatus != FullAccessTunnelState.Connected ||
                        String.IsNullOrEmpty(fullAccessPublicAddress))
                        throw new InvalidOperationException(I18n.T("address.no_full_entry"));
                    address.Text = fullAccessPublicAddress;
                }
                else
                {
                    address.Text = runtime.ReadPublicUrl();
                }
                revealed = true;
                address.Visibility = Visibility.Visible;
                Find<TextBlock>("AddressMask").Visibility = Visibility.Collapsed;
                Find<TextBlock>("RevealLabel").Text = I18n.T("address.hide");
                AutomationProperties.SetName(reveal, I18n.T("address.hide_name"));
                FitLayout();
                address.Focus();
            }
            catch (InvalidOperationException error)
            {
                ShowAddressError(error.Message);
            }
        }

        private void ShowAuthorizationSettings(object sender, RoutedEventArgs e)
        {
            if (runtime.Root == null)
                return;
            if (authorizationDialog != null)
            {
                authorizationDialog.Activate();
                return;
            }
            authorizationDialog = new AuthorizationSettingsWindow(window, runtime.Root);
            try
            {
                authorizationDialog.ShowDialog();
            }
            finally
            {
                authorizationDialog = null;
                RefreshAuthorizationLabel();
                authorization.Focus();
            }
        }

        private void RefreshAuthorizationLabel()
        {
            authorization.IsEnabled = runtime.Root != null;
            Find<Button>("RememberedGrantsButton").IsEnabled = runtime.Root != null;
            if (runtime.Root == null)
                return;
            try
            {
                var preference = new AuthorizationPreferencesStore(runtime.Root).Read();
                authorization.ToolTip = preference.Mode == "session"
                    ? I18n.T("auth.btn.tooltip_session")
                    : I18n.F("auth.btn.tooltip_minutes", preference.Minutes);
            }
            catch (Exception error)
            {
                if (!AuthorizationPreferencesStore.IsPreferenceError(error))
                    throw;
                authorization.ToolTip = I18n.T("auth.btn.tooltip");
            }
        }

        private void HideAddress()
        {
            var hadFocus = address.IsKeyboardFocusWithin;
            revealed = false;
            address.Clear();
            address.Visibility = Visibility.Collapsed;
            Find<TextBlock>("AddressMask").Visibility = Visibility.Visible;
            Find<TextBlock>("RevealLabel").Text = I18n.T("address.reveal");
            AutomationProperties.SetName(reveal, I18n.T("address.reveal_name"));
            FitLayout();
            if (hadFocus && window.IsActive)
                reveal.Focus();
        }

        private void CopyAddress(object sender, RoutedEventArgs e)
        {
            try
            {
                if (FullAccess)
                {
                    if (fullAccessTunnelStatus != FullAccessTunnelState.Connected ||
                        String.IsNullOrEmpty(fullAccessPublicAddress))
                        throw new InvalidOperationException(I18n.T("address.no_full_entry"));
                    CopyAddressText(fullAccessPublicAddress);
                }
                else
                {
                    runtime.CopyPublicUrl();
                }
                Find<TextBlock>("CopyLabel").Text = I18n.T("address.copied");
                Find<Path>("CopyIcon").Data = Geometry.Parse(CheckShape);
                addressFeedback.Text = FullAccess
                    ? I18n.T("address.copied_full")
                    : I18n.T("address.copied_safe");
                addressFeedback.Foreground = OnlineInk;
                Notify(addressFeedback);
                feedbackTimer.Stop();
                feedbackTimer.Start();
                PulseCopy();
            }
            catch (InvalidOperationException error)
            {
                ShowAddressError(error.Message);
            }
        }

        private void PulseCopy()
        {
            if (!SystemParameters.ClientAreaAnimation)
                return;
            var pop = new DoubleAnimation(0.93, 1.0, new Duration(TimeSpan.FromMilliseconds(220)))
            {
                EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
            };
            copyScale.BeginAnimation(ScaleTransform.ScaleXProperty, pop);
            copyScale.BeginAnimation(ScaleTransform.ScaleYProperty, pop);
        }

        private void CopyRevealedAddress(object sender, ExecutedRoutedEventArgs e)
        {
            if (e.Command != ApplicationCommands.Copy)
                return;
            e.Handled = true;
            CopyAddress(sender, e);
        }

        private void ResetCopyFeedback()
        {
            feedbackTimer.Stop();
            Find<TextBlock>("CopyLabel").Text = I18n.T("address.copy");
            Find<Path>("CopyIcon").Data = Geometry.Parse(CopyShape);
            addressFeedback.Text = FullAccess
                ? I18n.T("address.full_separate_entry")
                : runtime.HasUrl ? AddressNotice : I18n.T("address.need_public_config");
            addressFeedback.Foreground = Muted;
        }

        private void ShowAddressError(string message)
        {
            ResetCopyFeedback();
            addressFeedback.Text = message;
            addressFeedback.Foreground = ErrorInk;
            Notify(addressFeedback);
        }

        [DllImport("kernel32.dll")]
        private static extern uint SetThreadExecutionState(uint esFlags);

        private const uint EsContinuous = 0x80000000;
        private const uint EsSystemRequired = 0x00000001;

        // While a backend is running the PC must not sleep out from under
        // it: sleep kills the tunnel and the client shows disconnected.
        // Released as soon as nothing is running or the console closes.
        private void UpdateSleepPrevention()
        {
            var desired = AnythingRunning && !closing;
            if (desired == sleepPreventionActive)
                return;
            sleepPreventionActive = desired;
            SetThreadExecutionState(desired ? EsContinuous | EsSystemRequired : EsContinuous);
        }

        private void UpdateView()
        {
            UpdateSleepPrevention();
            var full = FullAccess;
            if (full != lastFull)
                ApplyMode(animate: false);

            if (full)
                UpdateFullAccessView();
            else
                UpdateSafeView();

            UpdateModeControls();
            UpdateAddressControls();
            RestoreModeAfterFullAccessStop();
        }

        private void RestoreModeAfterFullAccessStop()
        {
            if (!restoreAfterFullAccess) return;
            if (closing || !FullAccess || fullAccess.Mode != FullAccessMode.Idle || !fullAccess.OwnedStopConfirmed)
            {
                restoreAfterFullAccess = false;
                return;
            }
            // StopAsync invalidates the old listener sample. The next port
            // observation calls UpdateView again. Keep the diagnostics visible
            // until the endpoint is confirmed free and settings are quiescent.
            if (fullAccess.PortStatusApplicable && (!fullAccess.PortStatusKnown ||
                fullAccess.PortProbeState != PortProbeKind.Free)) return;
            if (tabBusy || egoMutationPending != 0 || egoDisableFailed || updateInProgress) return;
            restoreAfterFullAccess = false;
            SelectMode(modeBeforeFullAccess);
        }

        private void SyncHeroActionButton(bool isFull, bool isRunning, bool isStopping, bool isExternalOccupied, bool observingExternal, bool canStart)
        {
            Find<TextBlock>("HeroTitle").Text = isFull ? I18n.T("hero.title_full") : I18n.T("hero.title_safe");
            bool idle = !isRunning && !isStopping && !isExternalOccupied;
            string actionLabel;
            if (isStopping)
                actionLabel = I18n.T(isFull ? "action.stopping_full" : "action.stopping");
            else if (isExternalOccupied)
                actionLabel = I18n.T("state.port_occupied");
            else if (idle)
                actionLabel = I18n.T(isFull ? "action.start_full" : "action.start_mcp");
            else if (isFull)
                actionLabel = I18n.T("action.stop_full");
            else
                actionLabel = observingExternal ? I18n.T("action.stop_monitor") : I18n.T("action.stop_mcp");

            Find<TextBlock>("ActionLabel").Text = actionLabel;
            AutomationProperties.SetName(action, actionLabel);
            Find<Path>("ActionIcon").Data = Geometry.Parse(idle ? PlayShape : StopShape);
            action.SetResourceReference(Control.BackgroundProperty, idle ? (isFull ? "HeroCtaFullIdleBg" : "HeroCtaIdleBg") : "HeroCtaStopBg");
            action.SetResourceReference(Control.ForegroundProperty, idle ? "HeroCtaIdleInk" : "HeroCtaStopInk");
            action.IsEnabled = !closing && !isExternalOccupied && !isStopping && (!idle || canStart);
        }

        private void UpdateSafeView()
        {
            runtime.Recheck();
            var state = runtime.Mode;
            bool localSidekick = LocalSidekickAvailable;
            if (localSidekick && state == LauncherMode.Faulted && runtime.Reason == "missing-public")
                state = LauncherMode.Idle;
            var externalOccupied = state == LauncherMode.Idle && runtime.LocalReady;
            string stateText;
            string detail;
            string tunnelText;
            switch (state)
            {
                case LauncherMode.Starting:
                    stateText = I18n.T("state.starting"); detail = I18n.T("detail.safe_starting"); tunnelText = I18n.T("state.disconnected");
                    break;
                case LauncherMode.Connecting:
                    stateText = I18n.T("state.connecting"); detail = I18n.T("detail.safe_connecting"); tunnelText = I18n.T("state.connecting_short");
                    break;
                case LauncherMode.Online:
                    stateText = I18n.T("state.connected"); detail = runtime.Reason == "fallback-online" ? I18n.T("tunnel.switched") : I18n.T("detail.safe_connected"); tunnelText = runtime.Reason == "fallback-online" ? "Funnel" : I18n.T("state.connected");
                    break;
                case LauncherMode.Reconnecting:
                    if (runtime.Reason == "gateway-check")
                    {
                        stateText = runtime.ReconnectAttempt > 0
                            ? I18n.F("state.reconnecting_attempt", runtime.ReconnectAttempt)
                            : I18n.T("state.revalidating");
                        detail = I18n.T("detail.safe_revalidating");
                        tunnelText = runtime.ReconnectAttempt > 0
                            ? I18n.F("state.reconnecting_attempt", runtime.ReconnectAttempt)
                            : I18n.T("state.revalidating_short");
                    }
                    else
                    {
                        stateText = runtime.ReconnectAttempt > 0
                            ? I18n.F("state.reconnecting_attempt", runtime.ReconnectAttempt)
                            : I18n.T("state.reconnecting");
                        detail = runtime.Reason == "remote-port-busy"
                            ? I18n.T("explain.safe_remote_port_busy")
                            : (TunnelRecoverySettings.Diagnostic(runtime.Reason) ?? I18n.T("detail.safe_reconnecting")) + TunnelRecoverySettings.ProxyHint(runtime.Reason, runtime.ProxyConfigured);
                        tunnelText = runtime.ReconnectAttempt > 0
                            ? I18n.F("state.reconnecting_attempt", runtime.ReconnectAttempt)
                            : I18n.T("state.reconnecting_short");
                    }
                    break;
                case LauncherMode.TunnelFailed:
                    stateText = I18n.T("state.failed"); detail = (TunnelRecoverySettings.Diagnostic(runtime.Reason) ?? Explain(runtime.Reason)) + TunnelRecoverySettings.ProxyHint(runtime.Reason, runtime.ProxyConfigured) + TunnelRecoverySettings.BackupHint(runtime.FallbackFailureReason) + " " + I18n.T("tunnel.wait_recovery"); tunnelText = I18n.T("state.disconnected");
                    break;
                case LauncherMode.Stopping:
                    stateText = I18n.T("state.stopping"); detail = I18n.T("detail.safe_stopping"); tunnelText = I18n.T("state.disconnecting");
                    break;
                case LauncherMode.Faulted:
                    stateText = I18n.T("state.failed"); detail = Explain(runtime.Reason); tunnelText = I18n.T("state.disconnected");
                    break;
                default:
                    if (externalOccupied)
                    {
                        stateText = I18n.T("state.port_occupied");
                        detail = I18n.F("detail.full_port_occupied", fullAccess.LocalAddress);
                        tunnelText = I18n.T("state.disconnected");
                    }
                    else
                    {
                        stateText = I18n.T("state.not_running");
                        detail = runtime.CanStart ? I18n.T("detail.safe_idle") : Explain(runtime.MissingReason());
                        tunnelText = I18n.T("state.disconnected");
                    }
                    break;
            }

            if (runtime.ObservingExternal)
            {
                if (state == LauncherMode.Online)
                    detail = I18n.T("detail.safe_external_ready");
                else if (state == LauncherMode.Stopping)
                    detail = I18n.T("detail.safe_external_stopping");
            }

            var local = Find<TextBlock>("LocalState");
            local.Text = runtime.LocalReady ? I18n.T("state.running") : state == LauncherMode.Starting ? I18n.T("state.starting_short") : I18n.T("state.not_running");
            local.Foreground = runtime.LocalReady ? OnlineInk : state == LauncherMode.Starting ? PendingInk : Muted;
            var tunnel = Find<TextBlock>("TunnelState");
            var heroPhase = SafePhase(state);
            if (localSidekick && (state == LauncherMode.Online || state == LauncherMode.Idle))
            {
                bool online = state == LauncherMode.Online;
                detail = I18n.T(online ? "detail.sidekick_local_ready" : "detail.sidekick_local_idle");
                tunnel.Text = I18n.T("state.disconnected");
                tunnel.Foreground = Muted;
                string entry = I18n.T("cd.short_remote_disabled");
                UpdateTopStatusBar(false, local.Text, online ? SemanticTone.Ok : SemanticTone.Neutral,
                                   tunnel.Text, SemanticTone.Neutral, entry, SemanticTone.Neutral);
                UpdateEntryBadge(entry, SemanticTone.Neutral);
            }
            else if (CustomDomainActive)
            {
                if (runtime.LocalReady)
                {
                    if (!customDomainTimer.IsEnabled)
                    {
                        customDomainTimer.Start();
                        ProbeCustomDomainAsync(false);
                    }
                }
                else if (customDomainTimer.IsEnabled)
                {
                    customDomainTimer.Stop();
                    customDomainProbe = null;
                }
                SemanticTone cdTunnelTone;
                string cdEntryText;
                SemanticTone cdEntryTone;
                string cdHeroDetail;
                EvaluateCustomDomainLights(runtime.LocalReady, out tunnelText, out cdTunnelTone, out cdEntryText, out cdEntryTone, out cdHeroDetail);
                if (runtime.LocalReady)
                {
                    if (!String.IsNullOrEmpty(cdHeroDetail))
                        detail = cdHeroDetail;
                    if (customDomainProbe != null && customDomainProbe.Ok && customDomainProbe.EntryVerified)
                    {
                        stateText = I18n.T("state.connected");
                        heroPhase = ConnectionPhase.Connected;
                    }
                    else if (customDomainProbe == null)
                    {
                        stateText = I18n.T("state.checking");
                        heroPhase = ConnectionPhase.Connecting;
                    }
                    else
                    {
                        stateText = customDomainProbe.Category == "remote-disabled" ? I18n.T("cd.short_remote_disabled") : I18n.T("cd.entry_failed");
                        heroPhase = ConnectionPhase.Failed;
                    }
                }
                tunnel.Text = tunnelText;
                tunnel.Foreground = cdTunnelTone == SemanticTone.Ok ? OnlineInk :
                    cdTunnelTone == SemanticTone.Progress ? PendingInk :
                    cdTunnelTone == SemanticTone.Error ? ErrorInk : Muted;
                Find<TextBlock>("TunnelAddress").Text = customDomainConfig.url;
                UpdateTopStatusBar(
                    false,
                    local.Text,
                    runtime.LocalReady ? SemanticTone.Ok : (state == LauncherMode.Starting ? SemanticTone.Progress : SemanticTone.Neutral),
                    tunnelText,
                    cdTunnelTone,
                    cdEntryText,
                    cdEntryTone);
                UpdateEntryBadge(cdEntryText, cdEntryTone);
            }
            else
            {
                if (customDomainTimer.IsEnabled)
                    customDomainTimer.Stop();
                tunnel.Text = tunnelText;
                tunnel.Foreground = state == LauncherMode.Online ? OnlineInk :
                    state == LauncherMode.Connecting || state == LauncherMode.Reconnecting ? PendingInk : Muted;
                UpdateTopStatusBar(
                    false,
                    local.Text,
                    runtime.LocalReady ? SemanticTone.Ok : (state == LauncherMode.Starting ? SemanticTone.Progress : SemanticTone.Neutral),
                    tunnelText,
                    state == LauncherMode.Online ? SemanticTone.Ok : (state == LauncherMode.Connecting || state == LauncherMode.Reconnecting ? SemanticTone.Progress : SemanticTone.Neutral),
                    state == LauncherMode.Online ? I18n.T("bar.entry_verified") : I18n.T("bar.entry_unverified"),
                    state == LauncherMode.Online ? SemanticTone.Ok : SemanticTone.Neutral);
                UpdateEntryBadge(
                    state == LauncherMode.Online ? I18n.T("bar.entry_verified") : I18n.T("bar.entry_unverified"),
                    state == LauncherMode.Online ? SemanticTone.Ok : SemanticTone.Neutral);
            }
            heroState.Text = stateText;
            description.Text = detail;
            ApplyHeroStatus(heroPhase);

            bool safeRunning = state == LauncherMode.Starting || state == LauncherMode.Connecting ||
                state == LauncherMode.Online || state == LauncherMode.Reconnecting || state == LauncherMode.TunnelFailed;
            SyncHeroActionButton(false, safeRunning, state == LauncherMode.Stopping, externalOccupied, runtime.ObservingExternal, localSidekick || runtime.CanStartEnvironment);

            var idle = !safeRunning && state != LauncherMode.Stopping && !externalOccupied;
            var openRemoteBtn = Find<Button>("OpenRemoteConfigButton");
            var missingReason = runtime.CanStart ? "" : runtime.MissingReason();
            var needRemoteSetup = idle && !localSidekick && !runtime.CanStart && (missingReason == "missing-public" || missingReason == "missing-config");
            if (openRemoteBtn != null)
                openRemoteBtn.Visibility = needRemoteSetup ? Visibility.Visible : Visibility.Collapsed;
            if (needRemoteSetup)
            {
                stateText = I18n.T("state.setup_needed");
                detail = I18n.T("explain.safe_missing_public_remote");
                heroState.Text = stateText;
                description.Text = detail;
                ApplyHeroStatus(ConnectionPhase.Idle);
            }
            var showInstall = idle && !runtime.CanStart && runtime.MissingReason() == "missing-env";
            installButton.Visibility = showInstall ? Visibility.Visible : Visibility.Collapsed;
            installButton.IsEnabled = !closing && !installInProgress;
            installLabel.Text = I18n.T(installInProgress ? "action.installing_env" : "action.install_env");
            AutomationProperties.SetName(installButton, installLabel.Text);
            var installLogPath = runtime.Root == null ? null : System.IO.Path.Combine(runtime.Root, ".state", "install.log");
            var showInstallLog = idle && installLogPath != null && System.IO.File.Exists(installLogPath);
            installLogButton.Visibility = showInstallLog ? Visibility.Visible : Visibility.Collapsed;
            installLogLabel.Text = I18n.T("action.view_install_log");
            AutomationProperties.SetName(installLogButton, installLogLabel.Text);

            var diagBar = Find<WrapPanel>("PortDiagnosticBar");
            if (diagBar != null) diagBar.Visibility = Visibility.Collapsed;
            UpdateControlActivity();

            if (lastMode != state)
            {
                Notify(heroState);
                UpdateConnectorStatus();
            }
            lastMode = state;
        }

        private FullAccessTunnelState EffectiveFullAccessTunnelState()
        {
            if (fullAccess.Mode == FullAccessMode.Running &&
                (fullAccess.TunnelPhase == "reconnecting" || fullAccess.TunnelPhase == "reclaiming"))
                return FullAccessTunnelState.Reconnecting;
            if (fullAccess.TunnelPhase == "failed-waiting" || fullAccess.TunnelPhase == "error")
                return FullAccessTunnelState.Disconnected;
            if (fullAccess.TunnelPhase == "fallback-online" || fullAccess.TunnelPhase == "online")
                return fullAccessTunnelStatus;
            if (fullAccessTunnelStatus == FullAccessTunnelState.Connected)
                return FullAccessTunnelState.Connected;
            return fullAccessTunnelStatus;
        }

        private int EffectiveFullAccessReconnectAttempt()
        {
            return Math.Max(1, fullAccess.TunnelReconnectAttempt);
        }

        private void UpdateFullAccessView()
        {
            installButton.Visibility = Visibility.Collapsed;
            installLogButton.Visibility = Visibility.Collapsed;
            var state = fullAccess.Mode;
            var portTimedOut = fullAccess.PortStatusApplicable && fullAccess.PortProbeTimedOut && !fullAccess.IsRunning;
            var portHalfDead = fullAccess.PortStatusApplicable && fullAccess.PortHalfDead && (state == FullAccessMode.Idle || state == FullAccessMode.Faulted);
            var externalListener = (state == FullAccessMode.Idle || state == FullAccessMode.Faulted) && !portHalfDead && fullAccess.IsPortListening;
            var portUnknown = fullAccess.PortStatusApplicable && (state == FullAccessMode.Idle || state == FullAccessMode.Faulted || state == FullAccessMode.Running) && !fullAccess.PortStatusKnown && !portTimedOut && !portHalfDead;
            bool localReady = (state == FullAccessMode.Running || externalListener) && fullAccess.PortStatusKnown && fullAccess.IsPortListening && !portHalfDead;
            if (state == FullAccessMode.Running)
            {
                if (!fullAccessTunnelTimer.IsEnabled)
                {
                    fullAccessTunnelStatus = FullAccessTunnelState.Checking;
                    fullAccessTunnelTimer.Start();
                    ProbeFullAccessTunnel(this, EventArgs.Empty);
                }
            }
            else if (fullAccessTunnelTimer.IsEnabled)
            {
                fullAccessTunnelTimer.Stop();
                customDomainTimer.Stop();
                fullAccessTunnelStatus = runtime.HasUrl
                    ? FullAccessTunnelState.Disconnected : FullAccessTunnelState.Unconfigured;
                fullAccessPublicAddress = null;
            }
            if (state == FullAccessMode.Running) SyncFullSupervisorAddress();
            var effectiveTunnel = EffectiveFullAccessTunnelState();
            var attempt = EffectiveFullAccessReconnectAttempt();
            string stateText;
            string detail;
            switch (state)
            {
                case FullAccessMode.Launching:
                    stateText = I18n.T("state.waiting_confirm"); detail = I18n.T("detail.full_confirm");
                    break;
                case FullAccessMode.Running:
                    stateText = I18n.T(portUnknown ? "state.checking" : localReady ? "state.full_running" : "state.not_running");
                    detail = effectiveTunnel == FullAccessTunnelState.Connected
                        ? I18n.F("detail.full_running_connected", fullAccess.LocalAddress)
                        : effectiveTunnel == FullAccessTunnelState.Reconnecting
                            ? (fullAccess.TunnelPhase == "reclaiming"
                                ? I18n.F("detail.full_running_reclaiming", attempt)
                                : fullAccess.TunnelReason == "remote-port-busy"
                                    ? I18n.F("detail.full_running_remote_port_busy", attempt)
                                    : I18n.F("detail.full_running_reconnecting", attempt))
                        : effectiveTunnel == FullAccessTunnelState.Checking
                            ? I18n.F("detail.full_running_checking", fullAccess.LocalAddress)
                            : effectiveTunnel == FullAccessTunnelState.Unconfigured
                                ? I18n.T("detail.full_running_unconfigured")
                                : I18n.T("detail.full_running_disconnected");
                    if (fullAccess.TunnelPhase == "fallback-online")
                        detail = I18n.T("tunnel.switched");
                    else if (fullAccess.TunnelPhase == "failed-waiting")
                        detail = (TunnelRecoverySettings.Diagnostic(fullAccess.TunnelReason) ?? Explain(fullAccess.TunnelReason)) + TunnelRecoverySettings.ProxyHint(fullAccess.TunnelReason, fullAccess.ProxyConfigured) + TunnelRecoverySettings.BackupHint(fullAccess.FallbackFailureReason) + " " + I18n.T("tunnel.wait_recovery");
                    else if (effectiveTunnel == FullAccessTunnelState.Reconnecting && TunnelRecoverySettings.Diagnostic(fullAccess.TunnelReason) != null)
                        detail = TunnelRecoverySettings.Diagnostic(fullAccess.TunnelReason) + TunnelRecoverySettings.ProxyHint(fullAccess.TunnelReason, fullAccess.ProxyConfigured);
                    if (!localReady)
                    {
                        detail = I18n.T(portUnknown ? "state.checking" : "state.not_running");
                    }
                    break;
                case FullAccessMode.Stopping:
                    stateText = I18n.T("state.ending"); detail = I18n.T("detail.full_stopping");
                    break;
                case FullAccessMode.Faulted:
                    stateText = I18n.T("state.start_failed"); detail = ExplainFull(fullAccess.Reason);
                    break;
                default:
                    if (portHalfDead)
                    {
                        stateText = I18n.T("state.port_half_dead");
                        string ownerInfo = fullAccess.PortOwnerSummary;
                        detail = string.IsNullOrEmpty(ownerInfo)
                            ? I18n.F("detail.full_port_half_dead_unknown", fullAccess.LocalAddress)
                            : I18n.F("detail.full_port_half_dead", fullAccess.LocalAddress, ownerInfo);
                    }
                    else if (externalListener)
                    {
                        stateText = I18n.T("state.port_occupied");
                        string ownerInfo = fullAccess.PortOwnerSummary;
                        detail = string.IsNullOrEmpty(ownerInfo)
                            ? I18n.F("detail.full_port_occupied", fullAccess.LocalAddress)
                            : I18n.F("detail.full_port_occupied_owner", fullAccess.LocalAddress, ownerInfo);
                    }
                    else if (portTimedOut)
                    {
                        stateText = I18n.T("state.not_running");
                        detail = I18n.F("detail.full_port_timeout", fullAccess.LocalAddress);
                    }
                    else
                    {
                        stateText = I18n.T(portUnknown ? "state.checking" : "state.not_running");
                        detail = portUnknown ? I18n.T("state.checking") : fullAccess.CanStart
                            ? I18n.T("detail.full_idle")
                            : I18n.T("detail.full_no_env");
                    }
                    break;
            }

            var local = Find<TextBlock>("LocalState");
            local.Text = localReady ? I18n.T("state.running") : state == FullAccessMode.Launching ? I18n.T("state.starting_short") : portHalfDead ? I18n.T("state.port_half_dead") : I18n.T("state.not_running");
            local.Foreground = localReady ? OnlineInk : state == FullAccessMode.Launching ? PendingInk : portHalfDead ? ErrorInk : Muted;
            var faLocalTone = localReady ? SemanticTone.Ok : (state == FullAccessMode.Launching ? SemanticTone.Progress : portHalfDead ? SemanticTone.Error : SemanticTone.Neutral);
            var faHeroPhase = portHalfDead ? ConnectionPhase.Failed : FullPhase(state, localReady, portUnknown);
            if (CustomDomainActive)
            {
                bool faReady = localReady;
                if (faReady)
                {
                    if (!customDomainTimer.IsEnabled)
                    {
                        customDomainTimer.Start();
                        ProbeCustomDomainAsync(false);
                    }
                }
                else if (customDomainTimer.IsEnabled)
                {
                    customDomainTimer.Stop();
                    customDomainProbe = null;
                }
                string cdTunnelText;
                SemanticTone cdTunnelTone;
                string cdEntryText;
                SemanticTone cdEntryTone;
                string cdHeroDetail;
                EvaluateCustomDomainLights(faReady, out cdTunnelText, out cdTunnelTone, out cdEntryText, out cdEntryTone, out cdHeroDetail);
                if (faReady)
                {
                    if (!String.IsNullOrEmpty(cdHeroDetail))
                        detail = cdHeroDetail;
                    if (customDomainProbe != null && customDomainProbe.Ok && customDomainProbe.EntryVerified)
                        faHeroPhase = ConnectionPhase.Connected;
                    else if (customDomainProbe == null)
                        faHeroPhase = ConnectionPhase.Connecting;
                    else
                        faHeroPhase = ConnectionPhase.Failed;
                }
                var tunnelBlk = Find<TextBlock>("TunnelState");
                tunnelBlk.Text = cdTunnelText;
                tunnelBlk.Foreground = cdTunnelTone == SemanticTone.Ok ? OnlineInk :
                    cdTunnelTone == SemanticTone.Progress ? PendingInk :
                    cdTunnelTone == SemanticTone.Error ? ErrorInk : Muted;
                Find<TextBlock>("TunnelAddress").Text = customDomainConfig.url;
                Find<TextBlock>("AddressMask").Text = (customDomainProbe != null && customDomainProbe.Ok && customDomainProbe.EntryVerified)
                    ? "https://••••••••••••/mcp"
                    : I18n.T("cd.mask_checking");
                fullAccessPublicAddress = (customDomainProbe != null && customDomainProbe.Ok && customDomainProbe.EntryVerified) ? customDomainConfig.url : null;
                fullAccessTunnelStatus = (customDomainProbe != null && customDomainProbe.Ok && customDomainProbe.EntryVerified)
                    ? FullAccessTunnelState.Connected
                    : (faReady && customDomainProbe == null ? FullAccessTunnelState.Checking : FullAccessTunnelState.Disconnected);
                UpdateTopStatusBar(true, local.Text, faLocalTone, cdTunnelText, cdTunnelTone, cdEntryText, cdEntryTone);
                UpdateEntryBadge(cdEntryText, cdEntryTone);
            }
            else
            {
                UpdateFullAccessTunnelView();
                var faTunnelText = Find<TextBlock>("TunnelState").Text;
                var faTunnelTone = effectiveTunnel == FullAccessTunnelState.Connected ? SemanticTone.Ok :
                    (effectiveTunnel == FullAccessTunnelState.Reconnecting || effectiveTunnel == FullAccessTunnelState.Checking) ? SemanticTone.Progress :
                    effectiveTunnel == FullAccessTunnelState.Unconfigured ? SemanticTone.Neutral : SemanticTone.Warn;
                var faEntryText = effectiveTunnel == FullAccessTunnelState.Connected ? I18n.T("bar.entry_verified") :
                    effectiveTunnel == FullAccessTunnelState.Reconnecting ? I18n.T("bar.entry_reconnecting") :
                    effectiveTunnel == FullAccessTunnelState.Checking ? I18n.T("bar.entry_checking") :
                    I18n.T("bar.entry_unverified");
                var faEntryTone = effectiveTunnel == FullAccessTunnelState.Connected ? SemanticTone.Ok :
                    (effectiveTunnel == FullAccessTunnelState.Reconnecting || effectiveTunnel == FullAccessTunnelState.Checking) ? SemanticTone.Progress :
                    SemanticTone.Neutral;
                UpdateTopStatusBar(true, local.Text, faLocalTone, faTunnelText, faTunnelTone, faEntryText, faEntryTone);
                UpdateEntryBadge(faEntryText, faEntryTone);
            }
            heroState.Text = stateText;
            description.Text = detail;
            ApplyHeroStatus(faHeroPhase);

            bool fullRunning = state == FullAccessMode.Launching || state == FullAccessMode.Running;
            SyncHeroActionButton(true, fullRunning, state == FullAccessMode.Stopping, externalListener || portHalfDead, false, fullAccess.CanStartEnvironment && !portUnknown);

            var diagBar = Find<WrapPanel>("PortDiagnosticBar");
            if (diagBar != null)
            {
                bool showDiag = !fullRunning && (portTimedOut || portHalfDead || externalListener);
                diagBar.Visibility = showDiag ? Visibility.Visible : Visibility.Collapsed;
                var forceBtn = Find<Button>("PortForceStartButton");
                if (forceBtn != null)
                {
                    forceBtn.Visibility = portTimedOut ? Visibility.Visible : Visibility.Collapsed;
                    forceBtn.IsEnabled = !closing && !updateInProgress && fullAccess.CanStartEnvironment;
                }
            }

            control.Visibility = Visibility.Collapsed;
            controlStatus.Visibility = Visibility.Collapsed;
            control.IsEnabled = false;
            SetControlLabel(I18n.T("control.pause"));
            SetControlStatus(I18n.T(state == FullAccessMode.Running ? "control.full_running_unavailable" : "control.full_unavailable"));
            connectorStatus.Text = I18n.T("connector.full_shared");
            UpdateRequestCardVisibility(connectorStatus.Text);

            if (lastFullMode != state)
            {
                Notify(heroState);
            }
            lastFullMode = state;
        }

        private void UpdateModeControls()
        {
            var running = AnythingRunning;
            var portChecking = FullAccess && fullAccess.PortStatusApplicable && !fullAccess.PortStatusKnown && !fullAccess.PortProbeTimedOut && !fullAccess.PortHalfDead && !fullAccess.IsRunning;
            var locked = running || closing || portChecking || egoMutationPending != 0 || egoDisableFailed || updateInProgress;
            safeModeButton.IsEnabled = !locked;
            fullModeButton.IsEnabled = !locked;
            var tip = locked ? I18n.T("mode.tip_locked") : I18n.T("mode.tip_ready");
            safeModeButton.ToolTip = tip;
            fullModeButton.ToolTip = tip;
            AutomationProperties.SetHelpText(safeModeButton, tip);
            AutomationProperties.SetHelpText(fullModeButton, tip);

            var status = Find<TextBlock>("ModeStatus");
            status.Foreground = Muted;
            if (portChecking)
                status.Text = I18n.T("state.checking");
            else if (running)
                status.Text = I18n.T("mode.status_locked");
            else if (FullAccess)
                status.Text = I18n.F("mode.status_full_shared", fullAccess.LocalAddress, fullAccess.TunnelDisplay);
            else
                status.Text = I18n.F("mode.status_safe_shared", fullAccess.LocalAddress);

            scopeOnly.IsEnabled = !FullAccess && !running && runtime.Root != null && !closing;
            scopeChecks.IsEnabled = scopeOnly.IsEnabled && scopeOnly.IsChecked == true;
            scopeOnly.Visibility = FullAccess ? Visibility.Collapsed : Visibility.Visible;
            scopeChecks.Visibility = FullAccess ? Visibility.Collapsed : Visibility.Visible;
            if (FullAccess)
            {
                scopeStatus.Foreground = Muted;
                scopeStatus.Text = I18n.T("scope.full_access_note");
                scopeStatusReplaced = true;
            }
            else if (scopeStatusReplaced)
            {
                scopeStatusReplaced = false;
                if (runtime.Root != null && scopeOptions.Count > 0)
                    UpdateApprovalSettings(save: false);
                else
                    scopeStatus.Text = I18n.T("scope.no_env");
            }
        }

        private void UpdateAddressControls()
        {
            var available = CustomDomainActive
                ? (customDomainProbe != null && customDomainProbe.Ok && customDomainProbe.EntryVerified) &&
                  (FullAccess ? !String.IsNullOrEmpty(fullAccessPublicAddress) : runtime.LocalReady)
                : (FullAccess
                    ? fullAccessTunnelStatus == FullAccessTunnelState.Connected && !String.IsNullOrEmpty(fullAccessPublicAddress)
                    : (runtime.HasUrl || !String.IsNullOrEmpty(runtime.FallbackUrl)) && runtime.Mode != LauncherMode.TunnelFailed && runtime.Reason != "fallback-trying");
            reveal.IsEnabled = available;
            copy.IsEnabled = available;
            if (revealed && !available)
                HideAddress();
            if (!feedbackTimer.IsEnabled)
            {
                if (CustomDomainActive && customDomainProbe != null)
                {
                    addressFeedback.Text = customDomainProbe.Reason;
                    addressFeedback.Foreground = customDomainProbe.Ok ? OnlineInk :
                        (customDomainProbe.Category == "remote-disabled" ? AmberInk : ErrorInk);
                }
                else if (FullAccess)
                {
                    var effectiveTunnel = EffectiveFullAccessTunnelState();
                    addressFeedback.Text = effectiveTunnel == FullAccessTunnelState.Connected
                        ? I18n.T("address.full_feedback_connected")
                        : effectiveTunnel == FullAccessTunnelState.Reconnecting
                            ? I18n.F("address.full_feedback_reconnecting", EffectiveFullAccessReconnectAttempt())
                        : effectiveTunnel == FullAccessTunnelState.Checking
                            ? I18n.T("address.full_feedback_checking")
                            : effectiveTunnel == FullAccessTunnelState.Unconfigured
                                ? I18n.T("address.full_feedback_unconfigured")
                                : I18n.T("address.full_feedback_disconnected");
                    addressFeedback.Foreground = Muted;
                }
                else
                {
                    addressFeedback.Text = runtime.Reason == "fallback-online" ? I18n.T("tunnel.switched") : runtime.HasUrl ? AddressNotice : I18n.T("address.need_public_config");
                    addressFeedback.Foreground = Muted;
                }
            }
        }

        private bool SyncFullSupervisorAddress()
        {
            if (fullAccess.TunnelPhase == "fallback-online")
            {
                fullAccessPublicAddress = fullAccess.TunnelPublicUrl;
                fullAccessTunnelStatus = FullAccessTunnelState.Connected;
                return true;
            }
            if (fullAccess.TunnelPhase == "online")
            {
                try { fullAccessPublicAddress = runtime.ReadPublicUrl(); fullAccessTunnelStatus = FullAccessTunnelState.Connected; }
                catch (InvalidOperationException) { fullAccessPublicAddress = null; fullAccessTunnelStatus = FullAccessTunnelState.Unconfigured; }
                return true;
            }
            if (!String.IsNullOrEmpty(fullAccess.TunnelPhase))
            {
                fullAccessPublicAddress = null;
                fullAccessTunnelStatus = fullAccess.TunnelPhase == "failed-waiting" || fullAccess.TunnelPhase == "error"
                    ? FullAccessTunnelState.Disconnected : FullAccessTunnelState.Checking;
                if (revealed && FullAccess) HideAddress();
                return true;
            }
            return false;
        }

        private void ProbeFullAccessTunnel(object sender, EventArgs e)
        {
            if (CustomDomainActive) { ProbeCustomDomainAsync(false); return; }
            if (FullAccess && SyncFullSupervisorAddress()) { UpdateAddressControls(); return; }
            if (!FullAccess || closing || Interlocked.CompareExchange(ref fullAccessProbeInProgress, 1, 0) != 0)
                return;

            Task.Run(() =>
            {
                try { return fullAccessTunnelMonitor.Probe(runtime.ReadPublicUrl()); }
                catch (InvalidOperationException)
                {
                    return new FullAccessTunnelProbeResult(FullAccessTunnelState.Unconfigured, null);
                }
            }).ContinueWith(task =>
            {
                var result = task.Status == TaskStatus.RanToCompletion
                    ? task.Result
                    : new FullAccessTunnelProbeResult(FullAccessTunnelState.Disconnected, null);

                if (window.Dispatcher.HasShutdownStarted || window.Dispatcher.HasShutdownFinished)
                {
                    Interlocked.Exchange(ref fullAccessProbeInProgress, 0);
                    return;
                }

                window.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                {
                    Interlocked.Exchange(ref fullAccessProbeInProgress, 0);
                    if (closing || !FullAccess)
                        return;

                    if (SyncFullSupervisorAddress()) { UpdateAddressControls(); return; }
                    fullAccessTunnelStatus = result.State;
                    fullAccessPublicAddress = result.Address;
                    if (revealed && fullAccessTunnelStatus != FullAccessTunnelState.Connected)
                        HideAddress();
                    UpdateFullAccessView();
                    UpdateAddressControls();
                }));
            });
        }

        private void UpdateFullAccessTunnelView()
        {
            var tunnel = Find<TextBlock>("TunnelState");
            var tunnelAddress = Find<TextBlock>("TunnelAddress");
            var mask = Find<TextBlock>("AddressMask");
            var hint = Find<TextBlock>("AddressHint");
            var effectiveTunnel = EffectiveFullAccessTunnelState();
            var attempt = EffectiveFullAccessReconnectAttempt();

            switch (effectiveTunnel)
            {
                case FullAccessTunnelState.Connected:
                    tunnel.Text = I18n.T("state.connected");
                    tunnel.Foreground = OnlineInk;
                    tunnelAddress.Text = fullAccess.TunnelPhase == "fallback-online" ? "Tailscale Funnel" : I18n.T("tile.tunnel_shared_https");
                    mask.Text = "https://••••••••••••/mcp";
                    hint.Text = I18n.T("address.hint_full_connected");
                    break;
                case FullAccessTunnelState.Reconnecting:
                    tunnel.Text = I18n.F("state.reconnecting_attempt", attempt);
                    tunnel.Foreground = PendingInk;
                    tunnelAddress.Text = I18n.T("tile.tunnel_shared_https");
                    mask.Text = I18n.F("address.mask_full_reconnecting", attempt);
                    hint.Text = I18n.T("address.hint_full_reconnecting");
                    break;
                case FullAccessTunnelState.Checking:
                    tunnel.Text = I18n.T("state.checking");
                    tunnel.Foreground = PendingInk;
                    tunnelAddress.Text = I18n.T("tile.tunnel_shared_https");
                    mask.Text = I18n.T("address.mask_full_checking");
                    hint.Text = I18n.T("address.hint_full_checking");
                    break;
                case FullAccessTunnelState.Unconfigured:
                    tunnel.Text = I18n.T("state.unconfigured");
                    tunnel.Foreground = Muted;
                    tunnelAddress.Text = I18n.T("state.unconfigured");
                    mask.Text = I18n.T("address.mask_full_unconfigured");
                    hint.Text = I18n.T("address.hint_full_unconfigured");
                    break;
                default:
                    tunnel.Text = I18n.T("state.disconnected");
                    tunnel.Foreground = Muted;
                    tunnelAddress.Text = I18n.T("tile.tunnel_shared_https");
                    mask.Text = I18n.T("address.mask_full_disconnected");
                    hint.Text = I18n.T("address.hint_full_disconnected");
                    break;
            }
        }

        private static void CopyAddressText(string value)
        {
            try
            {
                using (var privacyMarker = new System.IO.MemoryStream(new byte[] { 1 }))
                {
                    var data = new DataObject();
                    data.SetData(DataFormats.UnicodeText, value, false);
                    data.SetData("ExcludeClipboardContentFromMonitorProcessing", privacyMarker, false);
                    Clipboard.SetDataObject(data, true);
                }
            }
            catch (ExternalException error)
            {
                throw new InvalidOperationException(I18n.T("address.clipboard_error"), error);
            }
        }

        private void UpdateConnectorStatus()
        {
            if (FullAccess)
                return;
            var text = runtime.ReadConnectorStatus();
            if (connectorStatus.Text != text)
                connectorStatus.Text = text;
            UpdateRequestCardVisibility(text);
        }

        private void UpdateControlActivity()
        {
            var visible = runtime.LocalReady && runtime.Mode != LauncherMode.Stopping;
            control.Visibility = visible ? Visibility.Visible : Visibility.Collapsed;
            controlStatus.Visibility = control.Visibility;
            control.IsEnabled = !closing && runtime.CanToggleControl;
            var label = I18n.T("control.pause");
            var text = I18n.T(visible ? "control.connecting" : "control.unavailable");
            var showAction = false;
            if (visible && runtime.ObservingExternal)
            {
                text = I18n.T("control.external_readonly");
                showAction = true;
            }
            else if (visible && runtime.Activity == ControlActivity.Unavailable && runtime.ControlConnectTimedOut)
            {
                text = I18n.T("control.connect_timeout");
                showAction = true;
            }
            else
            {
                switch (visible ? runtime.Activity : ControlActivity.Unavailable)
                {
                    case ControlActivity.Active:
                        text = I18n.T("control.active");
                        break;
                    case ControlActivity.Idle:
                        text = I18n.T("control.idle");
                        break;
                    case ControlActivity.Pausing:
                        label = I18n.T("control.pausing");
                        text = I18n.T("control.pausing_detail");
                        break;
                    case ControlActivity.Paused:
                        label = I18n.T("control.resume");
                        text = I18n.T("control.paused_detail");
                        break;
                    case ControlActivity.Emergency:
                        text = I18n.T("control.emergency_stop");
                        break;
                }
                if (visible && !string.IsNullOrEmpty(runtime.ControlTarget))
                    text += I18n.F("control.target_suffix", runtime.ControlTarget);
            }
            var actionButton = Find<Button>("PinnedControlActionButton");
            if (actionButton != null)
            {
                actionButton.Content = I18n.T("control.action_open_connection");
                actionButton.Visibility = showAction ? Visibility.Visible : Visibility.Collapsed;
            }
            SetControlLabel(label);
            SetControlStatus(text);
        }

        private void SetControlLabel(string label)
        {
            Find<TextBlock>("ControlLabel").Text = label;
            AutomationProperties.SetName(control, label);
        }

        private void SetControlStatus(string text)
        {
            if (controlStatus.Text == text) return;
            controlStatus.Text = text;
            var fixAclBtn = Find<Button>("TunnelFixAclButton");
            if (fixAclBtn != null)
            {
                var showAclFix = runtime.Reason == "identity-acl-failed" || fullAccess.TunnelReason == "identity-acl-failed";
                fixAclBtn.Visibility = showAclFix ? Visibility.Visible : Visibility.Collapsed;
            }
            var advCtrlCard = Find<Border>("AdvancedControlCard");
            if (advCtrlCard != null)
            {
                advCtrlCard.Visibility = (control.Visibility == Visibility.Visible || controlStatus.Visibility == Visibility.Visible)
                    ? Visibility.Visible : Visibility.Collapsed;
            }
            // The pinned status is visible on every route, while the original
            // Advanced status remains the authoritative binding source.
            Notify(Find<TextBlock>("PinnedControlStatus"));
        }

        private void OnPowerModeChanged(object sender, Microsoft.Win32.PowerModeChangedEventArgs e)
        {
            if (e.Mode != Microsoft.Win32.PowerModes.Resume || closing)
                return;
            window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
            {
                if (closing) return;
                runtime.Recheck();
                if (CustomDomainActive) ProbeCustomDomainAsync(false);
                if (FullAccess && fullAccess.Mode == FullAccessMode.Running) ProbeFullAccessTunnel(this, EventArgs.Empty);
                RefreshCoordinationStatusAsync();
                UpdateTabStatus();
            }));
        }

        private string Explain(string reason)
        {
            var tunnelDiagnostic = TunnelRecoverySettings.Diagnostic(reason);
            if (tunnelDiagnostic != null) return tunnelDiagnostic;
            switch (reason)
            {
                case "missing-root": return I18n.T("explain.safe_missing_root");
                case "update-recovery": return I18n.T("explain.update_recovery");
                case "missing-env": return I18n.T("explain.safe_missing_env");
                case "missing-public": return I18n.T("explain.safe_missing_public");
                case "missing-config": return I18n.T("explain.safe_missing_config");
                case "port-busy": return I18n.F("explain.safe_port_busy", fullAccess.LocalAddress);
                case "already-running": return I18n.T("explain.safe_already_running");
                case "backend-exited": return I18n.T("explain.safe_backend_exited");
                case "emergency-hotkey-unavailable": return I18n.T("explain.safe_emergency_hotkey");
                case "ssh-failed": return I18n.T("explain.safe_ssh_failed");
                case "gateway-check": return I18n.T("explain.safe_gateway_check");
                case "tunnel-blocked": return I18n.T("explain.safe_tunnel_blocked");
                case "remote-port-busy": return I18n.T("explain.safe_remote_port_busy");
                case "backend-timeout": return I18n.F("explain.safe_backend_timeout", fullAccess.LocalAddress);
                case "job-failed": return I18n.T("explain.safe_job_failed");
                case "shutdown-timeout": return I18n.T("explain.safe_shutdown_timeout");
                case "emergency-restart-blocked": return I18n.T("explain.emergency_restart_blocked");
                default: return I18n.T("explain.safe_default");
            }
        }

        private string ExplainFull(string reason)
        {
            switch (reason)
            {
                case "update-recovery": return I18n.T("explain.update_recovery");
                case "missing-config": return I18n.T("explain.full_missing_config");
                case "elevated": return I18n.T("explain.full_elevated");
                case "port-busy": return I18n.F("explain.full_port_busy", fullAccess.LocalAddress);
                case "port-half-dead":
                    return string.IsNullOrEmpty(fullAccess.PortOwnerSummary)
                        ? I18n.F("detail.full_port_half_dead_unknown", fullAccess.LocalAddress)
                        : I18n.F("detail.full_port_half_dead", fullAccess.LocalAddress, fullAccess.PortOwnerSummary);
                case "port-unknown": return I18n.F("detail.full_port_timeout", fullAccess.LocalAddress);
                case "start-failed": return I18n.T("explain.full_start_failed");
                case "console-host": return I18n.T("explain.full_console_host");
                case "cancelled": return I18n.T("explain.full_cancelled");
                case "startup-error": return I18n.T("explain.full_startup_error");
                case "gates": return I18n.T("explain.full_gates");
                case "emergency-hotkey-unavailable": return I18n.T("explain.full_emergency_hotkey");
                case "exited": return I18n.T("explain.full_exited");
                case "emergency-restart-blocked": return I18n.T("explain.emergency_restart_blocked");
                default: return I18n.T("explain.full_default");
            }
        }

        // One-click first-run environment install: runs the package's own
        // install.ps1 in a visible window so the user sees download progress
        // and any error, then re-evaluates the start prerequisites.
        private void InstallEnvironment(object sender, RoutedEventArgs e)
        {
            if (installInProgress || closing || runtime.Root == null)
                return;
            if (!IsUvAvailable())
            {
                description.Text = I18n.T("explain.safe_missing_uv");
                if (!ShowMissingUvDialog())
                    return;
            }
            installInProgress = true;
            UpdateView();
            var root = runtime.Root;
            Task.Run(delegate
            {
                var exitCode = -1;
                try
                {
                    var start = new System.Diagnostics.ProcessStartInfo
                    {
                        FileName = "powershell.exe",
                        Arguments = "-ExecutionPolicy Bypass -File \"" +
                            System.IO.Path.Combine(root, "install.ps1") + "\"",
                        WorkingDirectory = root,
                        UseShellExecute = true,
                    };
                    using (var process = System.Diagnostics.Process.Start(start))
                    {
                        process.WaitForExit();
                        exitCode = process.ExitCode;
                    }
                }
                catch
                {
                    exitCode = -1;
                }
                window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
                {
                    installInProgress = false;
                    runtime.Recheck();
                    UpdateView();
                    if (exitCode == 0 && runtime.HasLocalEnv) LoadTabs("setup");
                    if (exitCode != 0 || !runtime.HasLocalEnv)
                        description.Text = I18n.T("explain.safe_install_failed");
                }));
            });
        }

        private void OpenInstallLog(object sender, RoutedEventArgs e)
        {
            if (runtime.Root == null) return;
            var logPath = System.IO.Path.Combine(runtime.Root, ".state", "install.log");
            if (!System.IO.File.Exists(logPath))
            {
                description.Text = I18n.T("explain.install_log_missing");
                return;
            }
            try
            {
                System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(logPath) { UseShellExecute = true });
            }
            catch
            {
                description.Text = I18n.T("explain.install_log_missing");
            }
        }

        private bool ShowMissingUvDialog()
        {
            const string cmd = "winget install astral-sh.uv";
            bool found = false;
            var dlg = new Window
            {
                Owner = window,
                Title = I18n.T("uv_guide.title"),
                Width = 520,
                Height = 290,
                WindowStartupLocation = WindowStartupLocation.CenterOwner,
                ResizeMode = ResizeMode.NoResize
            };
            DesignSystem.Apply(dlg);
            var root = new StackPanel { Margin = new Thickness(20) };
            root.Children.Add(new TextBlock
            {
                Text = I18n.T("uv_guide.title"),
                FontSize = 14,
                FontWeight = FontWeights.SemiBold,
                Foreground = window.TryFindResource("Ink") as Brush ?? Brushes.White,
                TextWrapping = TextWrapping.Wrap
            });
            root.Children.Add(new TextBlock
            {
                Text = I18n.T("uv_guide.body"),
                FontSize = 12,
                Foreground = Muted,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 10, 0, 10)
            });
            var cmdBox = new TextBox
            {
                Text = cmd,
                IsReadOnly = true,
                FontFamily = window.TryFindResource("MonoFamily") as FontFamily,
                MinHeight = 30
            };
            root.Children.Add(cmdBox);
            var statusNote = new TextBlock
            {
                Text = "",
                FontSize = 12,
                Foreground = Muted,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 8, 0, 0),
                MinHeight = 18
            };
            root.Children.Add(statusNote);
            var btns = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right,
                Margin = new Thickness(0, 12, 0, 0)
            };
            var copyBtn = new Button
            {
                Content = I18n.T("uv_guide.copy_cmd"),
                Style = window.TryFindResource("SecondaryButton") as Style,
                Margin = new Thickness(0, 0, 8, 0),
                Padding = new Thickness(12, 4, 12, 4)
            };
            copyBtn.Click += delegate
            {
                try
                {
                    SetPrivateClipboardText(cmd);
                    copyBtn.Content = I18n.T("uv_guide.copied");
                    statusNote.Text = I18n.T("uv_guide.copied");
                }
                catch { }
            };
            var recheckBtn = new Button
            {
                Content = I18n.T("uv_guide.recheck"),
                Style = window.TryFindResource("PrimaryButton") as Style,
                Margin = new Thickness(0, 0, 8, 0),
                Padding = new Thickness(14, 4, 14, 4)
            };
            recheckBtn.Click += delegate
            {
                if (IsUvAvailable())
                {
                    found = true;
                    dlg.Close();
                }
                else
                {
                    statusNote.Text = I18n.T("uv_guide.still_missing");
                }
            };
            var closeBtn = new Button
            {
                Content = I18n.T("common.close"),
                Style = window.TryFindResource("SecondaryButton") as Style,
                Padding = new Thickness(12, 4, 12, 4)
            };
            closeBtn.Click += delegate { dlg.Close(); };
            btns.Children.Add(copyBtn);
            btns.Children.Add(recheckBtn);
            btns.Children.Add(closeBtn);
            root.Children.Add(btns);
            dlg.Content = root;
            dlg.ShowDialog();
            return found;
        }

        private static string ReadRegistryPath(bool machine)
        {
            try
            {
                var root = machine ? Microsoft.Win32.Registry.LocalMachine : Microsoft.Win32.Registry.CurrentUser;
                var subKey = machine
                    ? @"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
                    : @"Environment";
                using (var key = root.OpenSubKey(subKey, false))
                {
                    if (key == null) return "";
                    var val = key.GetValue("Path", "", Microsoft.Win32.RegistryValueOptions.DoNotExpandEnvironmentNames) as string;
                    return string.IsNullOrEmpty(val) ? "" : Environment.ExpandEnvironmentVariables(val);
                }
            }
            catch
            {
                return "";
            }
        }

        private static bool IsUvAvailableIn(
            string userProfile,
            string localAppData,
            string processPath,
            string userPath,
            string machinePath)
        {
            try
            {
                var directCandidates = new List<string>();
                if (!string.IsNullOrWhiteSpace(userProfile))
                {
                    directCandidates.Add(System.IO.Path.Combine(userProfile.Trim(), ".local", "bin", "uv.exe"));
                    directCandidates.Add(System.IO.Path.Combine(userProfile.Trim(), ".cargo", "bin", "uv.exe"));
                }
                if (!string.IsNullOrWhiteSpace(localAppData))
                {
                    directCandidates.Add(System.IO.Path.Combine(localAppData.Trim(), "Microsoft", "WinGet", "Links", "uv.exe"));
                }
                foreach (var candidate in directCandidates)
                {
                    if (System.IO.File.Exists(candidate))
                        return true;
                }
                foreach (var pathValue in new[] { processPath, userPath, machinePath })
                {
                    if (string.IsNullOrWhiteSpace(pathValue))
                        continue;
                    var expanded = Environment.ExpandEnvironmentVariables(pathValue);
                    foreach (var rawDir in expanded.Split(';'))
                    {
                        var dir = rawDir.Trim().Trim('"');
                        if (string.IsNullOrWhiteSpace(dir))
                            continue;
                        try
                        {
                            if (System.IO.File.Exists(System.IO.Path.Combine(dir, "uv.exe")))
                                return true;
                        }
                        catch
                        {
                        }
                    }
                }
            }
            catch
            {
            }
            return false;
        }

        private static bool IsUvAvailable()
        {
            return IsUvAvailableIn(
                Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                Environment.GetEnvironmentVariable("PATH") ?? "",
                ReadRegistryPath(false),
                ReadRegistryPath(true));
        }

        private void RefreshUpdateButton()
        {
            var snap = updateManager.Snapshot;
            if (updateInProgress)
            {
                updateLabel.Text = I18n.T("update.updating");
                updateButton.IsEnabled = false;
                return;
            }
            updateButton.IsEnabled = !closing && egoMutationPending == 0 && !egoDisableFailed;
            if (snap.UpdateAvailable && !string.IsNullOrEmpty(snap.LatestVersion))
            {
                updateLabel.Text = I18n.F("update.available_label", snap.LatestVersion);
                updateButton.Background = DesktopTheme.Brush("Accent");
                updateButton.Foreground = DesktopTheme.Brush("AccentInk");
                updateButton.BorderBrush = DesktopTheme.Brush("HeroCtaLine");
                updateButton.ToolTip = I18n.F("update.available_tooltip", snap.LatestVersion, snap.CurrentVersion);
            }
            else
            {
                updateLabel.Text = I18n.T("update.check");
                updateButton.Background = DesktopTheme.Brush("UpdateSoftBg");
                updateButton.Foreground = DesktopTheme.Brush("Ink");
                updateButton.BorderBrush = DesktopTheme.Brush("LineStrong");
                updateButton.ToolTip = I18n.F("update.current_tooltip", snap.CurrentVersion);
            }
        }

        private async void HandleUpdateClick(object sender, RoutedEventArgs e)
        {
            if (updateInProgress || closing || egoMutationPending != 0 || egoDisableFailed)
                return;
            updateInProgress = true;
            UpdateModeControls();
            Find<ComboBoxItem>("EgoExternalOption").IsEnabled = false;
            bool handedToWorker = false;
            try
            {
                await RunUpdateClickAsync(delegate { handedToWorker = true; });
            }
            catch (Exception ex)
            {
                // A launched worker owns staging and is waiting for this
                // console to exit. Do not prepare a second update in parallel.
                string key = handedToWorker ? "update.worker_waiting_exit" : "update.prepare_failed";
                MessageBox.Show(window, I18n.F(key, ex.Message), I18n.T("update.error_title"),
                    MessageBoxButton.OK, MessageBoxImage.Warning);
            }
            finally
            {
                if (!handedToWorker)
                {
                    updateInProgress = false;
                    UpdateModeControls();
                    RefreshEgoBackend(true);
                    RefreshUpdateButton();
                }
            }
        }

        private string GetUpdateBlockReason(bool requireClosedSidekick)
        {
            if (egoDisableFailed) return I18n.T("ego.failed");
            if (egoMutationPending != 0) return I18n.T("state.checking");
            bool safeActive = runtime.Mode != LauncherMode.Idle && runtime.Mode != LauncherMode.Faulted;
            string reason;
            if (!UpdateManager.CanTriggerUpdate(runtime.Activity, safeActive, out reason)) return reason;
            // Safe and full modes share the loopback port. Trust idle only
            // from the console's own safe launcher, never an observed service.
            bool ownedIdleSafeBackend = runtime.CanToggleControl && runtime.Activity == ControlActivity.Idle;
            if (!fullAccess.HasStoppedForUpdate(ownedIdleSafeBackend)) return I18n.T("update.full_access_stop_required");
            if (requireClosedSidekick && textBar != null) return I18n.T("update.busy_idle");
            return null;
        }

        private async Task RunUpdateClickAsync(Action workerStarted)
        {
            updateLabel.Text = I18n.T("update.checking");
            updateButton.IsEnabled = false;
            UpdateStatusSnapshot snap = null;
            UpdateCheckException checkErr = null;
            try { snap = await updateManager.CheckManuallyAsync(); }
            catch (UpdateCheckException uce)
            {
                checkErr = uce;
            }
            catch (Exception ex)
            {
                checkErr = new UpdateCheckException(UpdateCheckErrorKind.Unknown, ex.Message, ex);
            }
            if (checkErr != null)
            {
                string errKey = "update.check_failed";
                switch (checkErr.Kind)
                {
                    case UpdateCheckErrorKind.RateLimited: errKey = "update.err_rate_limit"; break;
                    case UpdateCheckErrorKind.Timeout: errKey = "update.err_timeout"; break;
                    case UpdateCheckErrorKind.NetworkUnreachable: errKey = "update.err_network"; break;
                    case UpdateCheckErrorKind.ProxyError: errKey = "update.err_proxy"; break;
                    case UpdateCheckErrorKind.ValidationFailed: errKey = "update.err_validation"; break;
                }
                string releasesUrl = updateManager.DefaultReleasesPageUrl();
                string message = I18n.T(errKey) + "\n\n" + I18n.F("update.open_release_prompt", releasesUrl);
                var openChoice = MessageBox.Show(window, message, I18n.T("update.error_title"),
                    MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No);
                if (openChoice == MessageBoxResult.Yes)
                {
                    try { Process.Start(new ProcessStartInfo(releasesUrl) { UseShellExecute = true }); }
                    catch (Exception) { }
                }
                return;
            }
            if (snap == null)
            {
                MessageBox.Show(window, I18n.T("update.check_disabled"), I18n.T("update.title"),
                    MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            if (!snap.UpdateAvailable)
            {
                MessageBox.Show(window, I18n.F("update.already_latest", snap.CurrentVersion), I18n.T("update.title"),
                    MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            if (!updateManager.HasVerifiedUpdateAssets(snap))
            {
                MessageBox.Show(window, I18n.T("update.assets_unavailable"), I18n.T("update.error_title"),
                    MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }

            string blockReason = GetUpdateBlockReason(false);
            if (blockReason != null)
            {
                MessageBox.Show(window, blockReason, I18n.T("update.wait_title"),
                    MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }

            var allowGitOverwrite = false;
            if (UpdateManager.IsGitWorkingTree(runtime.Root))
            {
                var gitWarn = MessageBox.Show(
                    window,
                    I18n.F("update.git_repo_warn_body", runtime.Root),
                    I18n.T("update.git_repo_warn_title"),
                    MessageBoxButton.YesNo,
                    MessageBoxImage.Warning,
                    MessageBoxResult.No);
                if (gitWarn != MessageBoxResult.Yes)
                    return;
                var gitForce = MessageBox.Show(
                    window,
                    I18n.F("update.git_repo_force_body", runtime.Root),
                    I18n.T("update.git_repo_force_title"),
                    MessageBoxButton.YesNo,
                    MessageBoxImage.Warning,
                    MessageBoxResult.No);
                if (gitForce != MessageBoxResult.Yes)
                    return;
                allowGitOverwrite = true;
            }

            var confirmResult = MessageBox.Show(
                window,
                I18n.F("update.confirm_body", snap.LatestVersion, snap.CurrentVersion) + "\n\n" + snap.ZipName,
                I18n.T("update.confirm_title"),
                MessageBoxButton.YesNo,
                MessageBoxImage.Question);
            if (confirmResult != MessageBoxResult.Yes)
                return;

            RefreshUpdateButton();
            string err = await updateManager.StageAndLaunchUpdateAsync(
                snap,
                StopSidekickAsync,
                GetUpdateBlockReason,
                async delegate
                {
                    if (runtime.Mode != LauncherMode.Idle && runtime.Mode != LauncherMode.Faulted)
                        await runtime.StopAsync();
                    // Do not stop the full backend for an update. It has no
                    // trusted idle signal, so only the user may stop it first.
                },
                delegate
                {
                    workerStarted();
                    explicitExitRequested = true;
                    closeApproved = true;
                    window.Close();
                },
                allowGitOverwrite);

            if (!string.IsNullOrEmpty(err))
            {
                MessageBox.Show(window, err, I18n.T("update.error_title"), MessageBoxButton.OK, MessageBoxImage.Warning);
            }
        }

        private static void Notify(UIElement element)
        {
            var peer = UIElementAutomationPeer.FromElement(element);
            if (peer != null)
                peer.RaiseAutomationEvent(AutomationEvents.LiveRegionChanged);
        }

        private void OnKeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Escape && revealed)
            {
                HideAddress();
                e.Handled = true;
                return;
            }
            if (TryNavigateTabShortcut(e)) e.Handled = true;
        }

        private void InitializeTrayIcon()
        {
            try
            {
                var exeLoc = Assembly.GetExecutingAssembly().Location;
                if (!string.IsNullOrEmpty(exeLoc) && System.IO.File.Exists(exeLoc))
                    trayDrawingIcon = Drawing.Icon.ExtractAssociatedIcon(exeLoc);
            }
            catch { }
            if (trayDrawingIcon == null)
            {
                try
                {
                    using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("OpenComputerUseDesktop.App.ico"))
                    {
                        if (stream != null)
                            trayDrawingIcon = new Drawing.Icon(stream);
                    }
                }
                catch { }
            }

            trayOpenItem = new WinForms.ToolStripMenuItem();
            trayOpenItem.Click += delegate
            {
                window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(RestoreFromTray));
            };
            trayExitItem = new WinForms.ToolStripMenuItem();
            trayExitItem.Click += delegate
            {
                window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(RequestExplicitExit));
            };

            trayMenu = new WinForms.ContextMenuStrip();
            trayMenu.ShowImageMargin = false;
            trayMenu.Padding = new WinForms.Padding(5);
            trayOpenItem.Padding = trayExitItem.Padding = new WinForms.Padding(10, 7, 10, 7);
            trayMenu.Renderer = new WinForms.ToolStripProfessionalRenderer(new TrayColorTable());
            RefreshTrayTheme();
            trayMenu.Items.Add(trayOpenItem);
            trayMenu.Items.Add(new WinForms.ToolStripSeparator());
            trayMenu.Items.Add(trayExitItem);

            trayIcon = new WinForms.NotifyIcon
            {
                Icon = trayDrawingIcon,
                ContextMenuStrip = trayMenu,
                Visible = true,
            };
            trayIcon.MouseDoubleClick += delegate(object s, WinForms.MouseEventArgs args)
            {
                if (args.Button == WinForms.MouseButtons.Left)
                    window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(RestoreFromTray));
            };
            UpdateTrayTexts();
        }

        private void RefreshTrayTheme()
        {
            if (trayMenu == null || trayMenu.IsDisposed) return;
            trayMenu.BackColor = TrayColorTable.Token("Paper");
            trayMenu.ForeColor = TrayColorTable.Token("Ink");
            trayOpenItem.ForeColor = trayExitItem.ForeColor = trayMenu.ForeColor;
            trayMenu.Invalidate();
        }

        private void RefreshTheme()
        {
            // Repaint existing state without polling, resetting a tunnel or replaying a completion.
            dotTone.To(SemanticDotHex(PhaseTone(statusPhase)), false);
            RefreshTrayTheme();
        }

        private void UpdateTrayTexts()
        {
            if (trayOpenItem != null)
                trayOpenItem.Text = I18n.T("tray.open");
            if (trayExitItem != null)
                trayExitItem.Text = I18n.T("tray.exit");
            if (trayIcon != null)
            {
                var tip = I18n.T("tray.tooltip");
                if (string.IsNullOrEmpty(tip))
                    tip = "opencomputeruse";
                if (tip.Length > 63)
                    tip = tip.Substring(0, 63);
                trayIcon.Text = tip;
            }
        }

        partial void CloseCollaborationSidebar();

        private void ShowPortProcessDialog()
        {
            var dlg = new Window
            {
                Owner = window,
                Title = I18n.T("port.dialog_title"),
                Width = 520,
                Height = 290,
                WindowStartupLocation = WindowStartupLocation.CenterOwner,
                ResizeMode = ResizeMode.NoResize
            };
            DesignSystem.Apply(dlg);
            var root = new StackPanel { Margin = new Thickness(20) };
            string stateDesc;
            if (fullAccess.PortHalfDead) stateDesc = I18n.T("state.port_half_dead");
            else if (fullAccess.PortProbeTimedOut) stateDesc = I18n.T("port.state_timeout");
            else if (fullAccess.IsPortListening) stateDesc = I18n.T("state.port_occupied");
            else stateDesc = I18n.T("state.not_running");

            root.Children.Add(new TextBlock
            {
                Text = I18n.F("port.dialog_header", fullAccess.LocalAddress, stateDesc),
                FontSize = 14,
                FontWeight = FontWeights.SemiBold,
                Foreground = window.TryFindResource("Ink") as Brush ?? Brushes.White,
                TextWrapping = TextWrapping.Wrap
            });
            string ownerLine = fullAccess.PortOwnerPid > 0
                ? I18n.F("port.dialog_owner", fullAccess.PortOwnerSummary, string.IsNullOrEmpty(fullAccess.PortOwnerPath) ? "—" : fullAccess.PortOwnerPath)
                : I18n.T("port.dialog_no_owner");
            root.Children.Add(new TextBlock
            {
                Text = ownerLine,
                FontSize = 12,
                Foreground = Muted,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 10, 0, 10)
            });
            string cmd = string.Format("netstat -ano | findstr :{0}", fullAccess.Port);
            var cmdBox = new TextBox { Text = cmd, IsReadOnly = true, FontFamily = window.TryFindResource("MonoFamily") as FontFamily, MinHeight = 30 };
            root.Children.Add(cmdBox);
            var btns = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 14, 0, 0) };
            var copyBtn = new Button { Content = I18n.T("address.copy"), Style = window.TryFindResource("SecondaryButton") as Style, Margin = new Thickness(0, 0, 8, 0), Padding = new Thickness(12, 4, 12, 4) };
            copyBtn.Click += delegate { try { SetPrivateClipboardText(cmd); } catch { } };
            var closeBtn = new Button { Content = I18n.T("common.close"), Style = window.TryFindResource("PrimaryButton") as Style, Padding = new Thickness(14, 4, 14, 4) };
            closeBtn.Click += delegate { dlg.Close(); };
            btns.Children.Add(copyBtn);
            btns.Children.Add(closeBtn);
            root.Children.Add(btns);
            dlg.Content = root;
            dlg.ShowDialog();
        }

        private void DisposeTrayIcon()
        {
            if (trayIcon != null)
            {
                try { trayIcon.Visible = false; }
                catch { }
                try { trayIcon.Dispose(); }
                catch { }
                trayIcon = null;
            }
            if (trayMenu != null)
            {
                try { trayMenu.Dispose(); }
                catch { }
                trayMenu = null;
            }
            if (trayDrawingIcon != null)
            {
                try { trayDrawingIcon.Dispose(); }
                catch { }
                trayDrawingIcon = null;
            }
        }

        private void StartWakeupListener()
        {
            if (showWindowEvent == null)
                return;
            var thread = new Thread(delegate()
            {
                while (!wakeupListenerStopping)
                {
                    try
                    {
                        if (!showWindowEvent.WaitOne())
                            continue;
                    }
                    catch
                    {
                        break;
                    }
                    if (wakeupListenerStopping)
                        break;
                    if (!window.Dispatcher.HasShutdownStarted && !window.Dispatcher.HasShutdownFinished)
                        window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(RestoreFromTray));
                }
            });
            thread.IsBackground = true;
            thread.Start();
        }

        private void HideToTray()
        {
            window.ShowInTaskbar = false;
            window.Hide();
            if (!trayBalloonShown && trayIcon != null)
            {
                trayBalloonShown = true;
                try
                {
                    trayIcon.ShowBalloonTip(3000, I18n.T("tray.balloon_title"), I18n.T("tray.balloon_body"), WinForms.ToolTipIcon.Info);
                }
                catch { }
            }
        }

        internal void RestoreFromTray()
        {
            if (closing || explicitExitRequested)
                return;
            window.ShowInTaskbar = true;
            if (!window.IsVisible)
                window.Show();
            if (window.WindowState == WindowState.Minimized)
                window.WindowState = WindowState.Normal;
            window.Activate();
            bool wasTopmost = window.Topmost;
            window.Topmost = true;
            window.Topmost = wasTopmost;
            window.Focus();
        }

        private void RequestExplicitExit()
        {
            explicitExitRequested = true;
            window.ShowInTaskbar = true;
            window.Close();
        }

        internal void HandleSessionEnding()
        {
            explicitExitRequested = true;
            closeApproved = true;
            Interlocked.Increment(ref egoMutationEpoch);
            // OS session termination can forcibly end this process. Initiate
            // cancellation first; no claim of a confirmed stop is made here.
            if(textBar != null) StopAllSidekickComponents();
            DisposeTrayIcon();
            if (tailscaleExtensionActive)
            {
                try
                {
                    Dictionary<string, object> ignored;
                    int ignoredStatus;
                    TryCallTunnelExtensionEndpoint("/_hub/admin/tunnel-extension/stop?keep_config=1", "POST", out ignoredStatus, out ignored);
                }
                catch { }
            }
            try { CloseCollaborationSidebar(); }
            catch { }
            try { fullAccess.Dispose(); }
            catch { }
            try { runtime.Dispose(); }
            catch { }
            try { window.Close(); }
            catch { }
        }

        private bool closingSidekickForExit;
        private async void OnClosing(object sender, CancelEventArgs e)
        {
            if (!explicitExitRequested && !closeApproved)
            {
                e.Cancel = true;
                HideToTray();
                return;
            }
            if (statusBreathingActive)
            {
                statusBreathing.Stop(statusDot);
                statusBreathingActive = false;
            }
            // The exit was accepted, not a hide-to-tray action. Stop any old
            // enable intent now, before asynchronous shutdown can yield.
            Interlocked.Increment(ref egoMutationEpoch);
            if (egoExitWaiting) { e.Cancel = true; return; }
            if (egoMutationPending != 0 || egoDisableFailed)
            {
                e.Cancel = true;
                egoExitWaiting = true;
                try
                {
                    // Dispatcher continues pumping while a pending durable disable
                    // completes; an acknowledged close never silently drops it.
                    if (!await EgoBackendPreference.WaitForExitAsync(() => egoMutationPending, () => egoDisableFailed))
                    {
                        window.Show();
                        // Only an explicit acknowledgement may abandon an
                        // unconfirmed disable; default is cancel exit and retry.
                        var answer = MessageBox.Show(window, I18n.T("ego.exit_disable_failed"), I18n.T("ego.external"),
                            MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No);
                        if (answer != MessageBoxResult.Yes)
                        {
                            explicitExitRequested = false;
                            closeApproved = false;
                            RefreshEgoBackend(true);
                            return;
                        }
                        egoDisableFailed = false;
                        egoFailedDisablePath = null;
                    }
                    window.Dispatcher.BeginInvoke(new Action(window.Close));
                }
                finally { egoExitWaiting = false; }
                return;
            }
            if (textBar != null)
            {
                e.Cancel = true;
                if (closingSidekickForExit) return;
                closingSidekickForExit = true;
                bool retired = false;
                try { retired = await StopSidekickAsync(); }
                catch (Exception) { retired = false; }
                finally { closingSidekickForExit = false; }
                if (retired) window.Dispatcher.BeginInvoke(new Action(window.Close));
                else
                {
                    // A failed retirement cancels the exit, not the normal
                    // close-to-tray behavior of later title-bar closes.
                    explicitExitRequested = false;
                    closeApproved = false;
                    window.Show();
                    MessageBox.Show(window, I18n.T("capsule.stop_unconfirmed"), I18n.T("sidekick.master_switch"),
                        MessageBoxButton.OK, MessageBoxImage.Warning);
                }
                return;
            }
            if (closeApproved || (runtime.OwnedStopConfirmed && fullAccess.OwnedStopConfirmed && !tailscaleExtensionActive && !extensionStopUnconfirmed))
            {
                CloseCollaborationSidebar();
                DisposeTrayIcon();
                return;
            }
            e.Cancel = true;
            if (closing)
                return;
            closing = true;
            UpdateView();
            bool confirmed = false;
            try
            {
                if (tailscaleExtensionActive || extensionStopUnconfirmed)
                {
                    extensionStopUnconfirmed = true;
                    bool stopped = await Task.Run(delegate
                    {
                        try
                        {
                            Dictionary<string, object> payload;
                            int status;
                            if (!TryCallTunnelExtensionEndpoint("/_hub/admin/tunnel-extension/stop?keep_config=1", "POST", out status, out payload) || payload == null)
                                return false;
                            object ok, extension, active;
                            var details = payload.TryGetValue("tunnel_extension", out extension) ? extension as Dictionary<string, object> : null;
                            return payload.TryGetValue("ok", out ok) && Equals(ok, true) && details != null &&
                                details.TryGetValue("active", out active) && Equals(active, false);
                        }
                        catch (Exception) { return false; }
                    });
                    extensionStopUnconfirmed = !stopped;
                }
                // Await each owned controller's stop, including pending cleanup.
                // Serialize signals; a timeout must never silently approve exit.
                var safeStop = runtime.StopAsync();
                if (await Task.WhenAny(safeStop, Task.Delay(25000)) == safeStop)
                {
                    await safeStop;
                    var fullStop = fullAccess.StopAsync();
                    if (await Task.WhenAny(fullStop, Task.Delay(45000)) == fullStop)
                    {
                        await fullStop;
                        confirmed = runtime.OwnedStopConfirmed && fullAccess.OwnedStopConfirmed && !extensionStopUnconfirmed;
                    }
                }
            }
            catch (Exception) { confirmed = false; }

            if (!confirmed)
            {
                closing = false;
                explicitExitRequested = false;
                closeApproved = false;
                window.Show();
                UpdateView();
                MessageBox.Show(window, I18n.T("explain.controller_stop_unconfirmed"), I18n.T("tray.exit"),
                    MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
            closeApproved = true;
            window.Close();
        }

        private sealed class SwarmAgentRowInfo
        {
            public string AgentId;
            public string State;
            public string TaskTitle;
            public int TaskProgress;
            public string LocksText;
        }

        private sealed class CoordinationSnapshot
        {
            public int OnlineCount;
            public int LockCount;
            public int ActiveTasks;
            public int RunningDispatches;
            public bool EmergencyStopped;
            public bool SwarmPaused;
            public int TaskPending;
            public int TaskInProgress;
            public int TaskDone;
            public int TaskFailed;
            public int OverallProgress;
            public string AgentsSummary;
            public string LocksSummary;
            public List<SwarmAgentRowInfo> Agents = new List<SwarmAgentRowInfo>();
            public bool TunnelExtensionActive;
            public bool TunnelExtensionFallbackOwned;
            public string TunnelExtensionMcpUrl;
            public OAuthProgressSnapshot OAuthProgress;
            public OAuthPendingSnapshot OAuthPending;
            public Dictionary<string, object> InteropRaw;
            public string EmergencyKey;
            public string EmergencyKeyConfigured;
        }

        private sealed class OAuthProgressSnapshot
        {
            public string Stage;
            public string ClientName;
            public string Detail;
            public long UpdatedAt;
            public long ExpiresAt;
            public bool Expired;
        }

        private sealed class OAuthPendingSnapshot
        {
            public string ReqId;
            public string ClientName;
            public string Nonce;
            public string ClientId;
            public string RedirectUri;
            public string Issuer;
            public string Resource;
            public string Source;
            public string AccessMode;
            public bool Approved;
            public long ExpiresAt;
        }

        private static string GetHubRuntimePath()
        {
            var overridePath = Environment.GetEnvironmentVariable("GEMINI_MCP_HUB_RUNTIME_PATH");
            if (!string.IsNullOrEmpty(overridePath) && !string.IsNullOrEmpty(overridePath.Trim()))
                return overridePath.Trim();
            return System.IO.Path.Combine(AppPaths.GetUserDataDir(), "hub-runtime.json");
        }

        private static readonly object hubEndpointProbeLock = new object();
        private static int hubEndpointProbePort;
        private static string hubEndpointProbeToken;
        private static DateTime hubEndpointProbeValidUntilUtc;

        internal static bool TryReadHubEndpoint(out int port, out string token)
        {
            port = 0;
            token = null;
            var path = GetHubRuntimePath();
            if (!System.IO.File.Exists(path))
                return false;
            var raw = System.IO.File.ReadAllText(path, Encoding.UTF8);
            var serializer = new JavaScriptSerializer();
            var data = serializer.DeserializeObject(raw) as Dictionary<string, object>;
            if (data == null)
                return false;
            object portObj;
            object tokenObj;
            if (!data.TryGetValue("port", out portObj) || !data.TryGetValue("local_token", out tokenObj))
                return false;
            int parsedPort;
            if (portObj == null || !int.TryParse(Convert.ToString(portObj), out parsedPort) || parsedPort <= 0 || parsedPort > 65535)
                return false;
            token = tokenObj as string;
            if (string.IsNullOrEmpty(token))
                return false;
            // hub-runtime.json can be left behind by an emergency or killed backend. Never treat
            // a stale file as a running hub: verify the loopback listener is actually reachable.
            if (!IsLoopbackHubReachable(parsedPort, token))
                return false;
            port = parsedPort;
            return true;
        }

        private static bool IsLoopbackHubReachable(int hubPort, string hubToken)
        {
            lock (hubEndpointProbeLock)
            {
                if (hubEndpointProbePort == hubPort && hubEndpointProbeToken == hubToken &&
                    DateTime.UtcNow < hubEndpointProbeValidUntilUtc)
                    return true;
            }
            bool reachable = false;
            System.Net.Sockets.TcpClient client = null;
            try
            {
                client = new System.Net.Sockets.TcpClient();
                IAsyncResult ar = client.BeginConnect("127.0.0.1", hubPort, null, null);
                if (ar.AsyncWaitHandle.WaitOne(300))
                {
                    client.EndConnect(ar);
                    reachable = client.Connected;
                }
            }
            catch
            {
                reachable = false;
            }
            finally
            {
                if (client != null) { try { client.Close(); } catch { } }
            }
            if (reachable)
            {
                lock (hubEndpointProbeLock)
                {
                    hubEndpointProbePort = hubPort;
                    hubEndpointProbeToken = hubToken;
                    hubEndpointProbeValidUntilUtc = DateTime.UtcNow.AddMilliseconds(500);
                }
            }
            return reachable;
        }

        private static CoordinationSnapshot ParseCoordinationPayload(string jsonText)
        {
            var serializer = new JavaScriptSerializer();
            var root = serializer.DeserializeObject(jsonText) as Dictionary<string, object>;
            if (root == null)
                return null;
            object coordObj;
            if (!root.TryGetValue("coordination", out coordObj))
                return null;
            var coord = coordObj as Dictionary<string, object>;
            if (coord == null)
                return null;

            var snap = new CoordinationSnapshot();
            object val;
            if (coord.TryGetValue("online_count", out val) && val != null)
                snap.OnlineCount = Convert.ToInt32(val);
            if (coord.TryGetValue("lock_count", out val) && val != null)
                snap.LockCount = Convert.ToInt32(val);
            if (coord.TryGetValue("active_tasks", out val) && val != null)
                snap.ActiveTasks = Convert.ToInt32(val);
            if (coord.TryGetValue("running_dispatches", out val) && val != null)
                snap.RunningDispatches = Convert.ToInt32(val);
            if (coord.TryGetValue("emergency_stopped", out val) && val is bool)
                snap.EmergencyStopped = (bool)val;
            if (coord.TryGetValue("swarm_paused", out val) && val is bool)
                snap.SwarmPaused = (bool)val;
            if (coord.TryGetValue("overall_progress", out val) && val != null)
                snap.OverallProgress = Convert.ToInt32(val);
            if (coord.TryGetValue("task_counts", out val))
            {
                var tc = val as Dictionary<string, object>;
                if (tc != null)
                {
                    object tv;
                    if (tc.TryGetValue("pending", out tv) && tv != null)
                        snap.TaskPending = Convert.ToInt32(tv);
                    if (tc.TryGetValue("in_progress", out tv) && tv != null)
                        snap.TaskInProgress = Convert.ToInt32(tv);
                    if (tc.TryGetValue("done", out tv) && tv != null)
                        snap.TaskDone = Convert.ToInt32(tv);
                    if (tc.TryGetValue("failed", out tv) && tv != null)
                        snap.TaskFailed = Convert.ToInt32(tv);
                }
            }

            var agentNames = new List<string>();
            if (coord.TryGetValue("online_agents", out val))
            {
                var arr = val as object[];
                if (arr != null)
                {
                    foreach (var item in arr)
                    {
                        var agent = item as Dictionary<string, object>;
                        if (agent == null)
                            continue;
                        var aidStr = JsonString(agent, "agent_id");
                        if (string.IsNullOrEmpty(aidStr))
                            continue;
                        var stateStr = JsonString(agent, "state");
                        var stateLabel = stateStr == "paused"
                            ? I18n.T("coord.agent_state_paused")
                            : stateStr == "busy"
                                ? I18n.T("coord.agent_state_busy")
                                : I18n.T("coord.agent_state_idle");
                        var taskTitle = JsonString(agent, "current_task_title");
                        var taskProgress = (int)JsonLong(agent, "current_task_progress");
                        var extras = new List<string>();
                        if (!string.IsNullOrEmpty(stateStr))
                            extras.Add(stateLabel);
                        if (!string.IsNullOrEmpty(taskTitle))
                            extras.Add(taskTitle + " " + taskProgress.ToString(CultureInfo.InvariantCulture) + "%");
                        var lockJoined = "";
                        object locksObj;
                        if (agent.TryGetValue("held_locks", out locksObj))
                        {
                            var lockArr = locksObj as object[];
                            if (lockArr != null && lockArr.Length > 0)
                            {
                                var heldList = new List<string>();
                                foreach (var l in lockArr)
                                {
                                    var ls = l as string;
                                    if (!string.IsNullOrEmpty(ls))
                                        heldList.Add(ls);
                                }
                                if (heldList.Count > 0)
                                {
                                    lockJoined = string.Join(", ", heldList.ToArray());
                                    extras.Add(string.Join(",", heldList.ToArray()));
                                }
                            }
                        }
                        snap.Agents.Add(new SwarmAgentRowInfo
                        {
                            AgentId = aidStr,
                            State = stateStr ?? "",
                            TaskTitle = taskTitle ?? "",
                            TaskProgress = taskProgress,
                            LocksText = lockJoined
                        });
                        if (extras.Count > 0)
                            agentNames.Add(string.Format("{0} [{1}]", aidStr, string.Join(" · ", extras.ToArray())));
                        else
                        {
                            var ctypeStr = JsonString(agent, "client_type");
                            agentNames.Add(string.IsNullOrEmpty(ctypeStr) ? aidStr : string.Format("{0} ({1})", aidStr, ctypeStr));
                        }
                    }
                }
            }
            snap.AgentsSummary = string.Join("\n", agentNames.ToArray());

            var lockLabels = new List<string>();
            if (coord.TryGetValue("active_locks", out val))
            {
                var arr = val as object[];
                if (arr != null)
                {
                    foreach (var item in arr)
                    {
                        var lockDict = item as Dictionary<string, object>;
                        if (lockDict == null)
                            continue;
                        object res;
                        object holder;
                        lockDict.TryGetValue("resource", out res);
                        lockDict.TryGetValue("holder_agent_id", out holder);
                        var resStr = res as string;
                        if (string.IsNullOrEmpty(resStr))
                            continue;
                        var holderStr = holder as string;
                        lockLabels.Add(string.IsNullOrEmpty(holderStr) ? resStr : string.Format("{0} -> {1}", resStr, holderStr));
                    }
                }
            }
            snap.LocksSummary = string.Join(", ", lockLabels.ToArray());
            object extObj;
            if (root.TryGetValue("tunnel_extension", out extObj))
            {
                var ext = extObj as Dictionary<string, object>;
                if (ext != null)
                {
                    object activeObj;
                    object mcpUrlObj;
                    if (ext.TryGetValue("active", out activeObj) && activeObj is bool)
                        snap.TunnelExtensionActive = (bool)activeObj;
                    if (ext.TryGetValue("mcp_url", out mcpUrlObj))
                        snap.TunnelExtensionMcpUrl = mcpUrlObj as string;
                    object fallbackObj;
                    if (ext.TryGetValue("fallback_owned", out fallbackObj) && fallbackObj is bool)
                        snap.TunnelExtensionFallbackOwned = (bool)fallbackObj;
                }
            }
            ParseOAuthProgressPayload(root, snap);
            object interopObj;
            if (root.TryGetValue("interop", out interopObj))
                snap.InteropRaw = interopObj as Dictionary<string, object>;
            object ekObj;
            if (root.TryGetValue("emergency_key", out ekObj))
                snap.EmergencyKey = ekObj as string;
            object ekCfgObj;
            if (root.TryGetValue("emergency_key_configured", out ekCfgObj))
                snap.EmergencyKeyConfigured = ekCfgObj as string;
            return snap;
        }

        private CoordinationSnapshot FetchCoordinationSnapshot(string root)
        {
            int port;
            string token;
            if (!TryReadHubEndpoint(out port, out token))
                return null;
            var request = (HttpWebRequest)WebRequest.Create(string.Format("http://127.0.0.1:{0}/_hub/admin/status", port));
            request.Method = "GET";
            request.Proxy = null;
            request.Timeout = 1500;
            request.ReadWriteTimeout = 1500;
            request.Headers["Authorization"] = "Bearer " + token;
            request.Accept = "application/json";
            using (var response = (HttpWebResponse)request.GetResponse())
            {
                if ((int)response.StatusCode != 200)
                    return null;
                using (var stream = response.GetResponseStream())
                {
                    if (stream == null)
                        return null;
                    using (var reader = new System.IO.StreamReader(stream, Encoding.UTF8))
                    {
                        var snapshot = ParseCoordinationPayload(reader.ReadToEnd());
                        if (snapshot != null)
                            snapshot.OAuthPending = ReadOAuthPending(root);
                        return snapshot;
                    }
                }
            }
        }

        private void RefreshCoordinationStatusAsync()
        {
            if (Interlocked.CompareExchange(ref coordinationProbeInProgress, 1, 0) != 0)
                return;
            Task.Run(delegate
            {
                CoordinationSnapshot snapshot = null;
                try
                {
                    snapshot = FetchCoordinationSnapshot(runtime.Root);
                }
                catch
                {
                    snapshot = null;
                }
                if (window.Dispatcher.HasShutdownStarted || window.Dispatcher.HasShutdownFinished)
                {
                    Interlocked.Exchange(ref coordinationProbeInProgress, 0);
                    return;
                }
                window.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                {
                    try
                    {
                        ApplyCoordinationSnapshot(snapshot);
                    }
                    finally
                    {
                        Interlocked.Exchange(ref coordinationProbeInProgress, 0);
                    }
                }));
            });
        }

        private void ApplyCoordinationSnapshot(CoordinationSnapshot snapshot)
        {
            if (snapshot == null)
            {
                coordinationSummary.Text = I18n.T("coord.summary_offline");
                coordinationSummary.Foreground = Muted;
                coordinationDetails.Text = I18n.T("coord.agents_none");
                swarmKpiOnlineValue.Text = "0";
                swarmKpiLocksValue.Text = "0";
                swarmKpiTasksValue.Text = "0";
                swarmKpiDispatchValue.Text = "0";
                ApplySemanticPill(swarmStateBadge, swarmStateDot, swarmStateBadgeText, I18n.T("coord.badge_offline"), SemanticTone.Neutral);
                swarmProgressFill.Width = 0;
                swarmProgressSummary.Text = "0%";
                swarmAgentRows.Children.Clear();
                pauseResumeSwarmButton.IsEnabled = false;
                releaseAllLocksButton.IsEnabled = false;
                cancelAllDispatchesButton.IsEnabled = false;
                tailscaleToggleButton.IsEnabled = !tailscaleActionInProgress && (FullAccess ? fullAccess.IsRunning : runtime.HasLocalEnv);
                tailscaleExtensionActive = false;
                tailscaleAddressRow.Visibility = Visibility.Collapsed;
                if (!tailscaleActionInProgress && string.IsNullOrEmpty(tailscaleErrorOverride))
                {
                    tailscaleStatus.Text = (!FullAccess && runtime.HasLocalEnv && !runtime.HasSshConfig)
                        ? I18n.T("ts.status_inactive")
                        : I18n.T("ts.status_offline");
                    tailscaleStatus.Foreground = Muted;
                }
                tailscaleToggleLabel.Text = I18n.T("ts.btn_start");
                HideOAuthBar();
                CloseOAuthConsentWindow();
                ApplyInteropSnapshot(null);
                ApplyBackendEmergencyKeyStatus(null, null);
                return;
            }
            ApplyBackendEmergencyKeyStatus(snapshot.EmergencyKey, snapshot.EmergencyKeyConfigured);
            swarmKpiOnlineValue.Text = snapshot.OnlineCount.ToString(CultureInfo.InvariantCulture);
            swarmKpiLocksValue.Text = snapshot.LockCount.ToString(CultureInfo.InvariantCulture);
            swarmKpiTasksValue.Text = snapshot.ActiveTasks.ToString(CultureInfo.InvariantCulture);
            swarmKpiDispatchValue.Text = snapshot.RunningDispatches.ToString(CultureInfo.InvariantCulture);
            if(snapshot.EmergencyStopped && sidekickPage!=null && sidekickSettings.DesktopDuration=="session")sidekickPage.SecurityReset();
            if (snapshot.EmergencyStopped)
                ApplySemanticPill(swarmStateBadge, swarmStateDot, swarmStateBadgeText, I18n.T("coord.badge_emergency"), SemanticTone.Error);
            else if (snapshot.SwarmPaused)
                ApplySemanticPill(swarmStateBadge, swarmStateDot, swarmStateBadgeText, I18n.T("coord.badge_paused"), SemanticTone.Warn);
            else if (snapshot.OnlineCount > 0 || snapshot.LockCount > 0 || snapshot.RunningDispatches > 0)
                ApplySemanticPill(swarmStateBadge, swarmStateDot, swarmStateBadgeText, I18n.T("coord.badge_running"), SemanticTone.Ok);
            else
                ApplySemanticPill(swarmStateBadge, swarmStateDot, swarmStateBadgeText, I18n.T("coord.badge_idle"), SemanticTone.Neutral);

            var pct = Math.Max(0, Math.Min(100, snapshot.OverallProgress));
            var barParent = swarmProgressFill.Parent as FrameworkElement;
            var barWidth = barParent != null && barParent.ActualWidth > 0 ? barParent.ActualWidth : 300;
            swarmProgressFill.Width = Math.Round(barWidth * pct / 100.0);
            swarmProgressFill.Background = snapshot.TaskFailed > 0 ? AmberInk : OnlineInk;
            var totalTasks = snapshot.TaskPending + snapshot.TaskInProgress + snapshot.TaskDone + snapshot.TaskFailed;
            swarmProgressSummary.Text = totalTasks > 0
                ? I18n.F("coord.tasks_progress", snapshot.TaskPending, snapshot.TaskInProgress, snapshot.TaskDone, snapshot.TaskFailed, pct)
                : pct.ToString(CultureInfo.InvariantCulture) + "%";
            RenderSwarmAgentRows(snapshot.Agents);
            swarmPaused = snapshot.SwarmPaused;
            pauseResumeSwarmLabel.Text = swarmPaused ? I18n.T("coord.resume_swarm") : I18n.T("coord.pause_swarm");
            pauseResumeSwarmButton.IsEnabled = !snapshot.EmergencyStopped;
            if (DateTime.UtcNow < coordinationFeedbackUntil && !string.IsNullOrEmpty(coordinationFeedbackOverride))
            {
                coordinationSummary.Text = coordinationFeedbackOverride;
                coordinationSummary.Foreground = OnlineInk;
            }
            else if (snapshot.EmergencyStopped)
            {
                coordinationSummary.Text = I18n.F("coord.summary_emergency", snapshot.OnlineCount, snapshot.ActiveTasks);
                coordinationSummary.Foreground = ErrorInk;
            }
            else if (snapshot.SwarmPaused)
            {
                coordinationSummary.Text = I18n.F(
                    "coord.summary_paused",
                    snapshot.OnlineCount,
                    snapshot.LockCount,
                    snapshot.ActiveTasks,
                    snapshot.RunningDispatches);
                coordinationSummary.Foreground = AmberInk;
            }
            else
            {
                coordinationSummary.Text = I18n.F(
                    "coord.summary_active",
                    snapshot.OnlineCount,
                    snapshot.LockCount,
                    snapshot.ActiveTasks,
                    snapshot.RunningDispatches);
                coordinationSummary.Foreground = (snapshot.LockCount > 0 || snapshot.RunningDispatches > 0 || snapshot.OnlineCount > 0)
                    ? OnlineInk
                    : Muted;
            }
            var detailLines = new List<string>();
            if (snapshot.Agents.Count == 0)
                detailLines.Add(I18n.T("coord.agents_none"));
            var locksPart = string.IsNullOrEmpty(snapshot.LocksSummary)
                ? I18n.T("coord.locks_none")
                : I18n.F("coord.locks_list", snapshot.LocksSummary);
            detailLines.Add(locksPart);
            coordinationDetails.Text = string.Join("\n", detailLines.ToArray());
            releaseAllLocksButton.IsEnabled = snapshot.LockCount > 0;
            cancelAllDispatchesButton.IsEnabled = snapshot.RunningDispatches > 0;
            ApplyInteropSnapshot(snapshot.InteropRaw);
            if (snapshot.TunnelExtensionFallbackOwned &&
                (FullAccess ? fullAccess.TunnelPhase != "fallback-online" : runtime.Reason != "fallback-online"))
            {
                ApplyTailscaleState(snapshot.TunnelExtensionActive, null);
                tailscaleStatus.Text = I18n.T("tunnel.trying");
            }
            else ApplyTailscaleState(snapshot.TunnelExtensionActive, snapshot.TunnelExtensionMcpUrl);
            ApplyOAuthSnapshot(snapshot);
        }

        private void ApplyOAuthSnapshot(CoordinationSnapshot snapshot)
        {
            if (snapshot == null)
                return;
            RenderOAuthProgress(snapshot.OAuthProgress);
            SyncOAuthConsentWindow(snapshot);
            RenderOAuthBar(snapshot);
        }

        /// <summary>
        /// Turns the backend's machine stage into one plain sentence plus the
        /// client/detail/update stamp, so a "linking failed" report can be traced to its step.
        /// </summary>
        private void RenderOAuthProgress(OAuthProgressSnapshot progress)
        {
            lastOAuthProgress = progress;
            if (authorizationProgressTitle == null)
                return;
            if (progress == null)
            {
                authorizationProgressStage.Text = I18n.T("oauth.card.empty");
                authorizationProgressStage.Foreground = Muted;
                authorizationProgressDetail.Text = "";
                if (authorizationProgressCard != null)
                    authorizationProgressCard.Visibility = Visibility.Collapsed;
                return;
            }
            if (authorizationProgressCard != null)
                authorizationProgressCard.Visibility = Visibility.Visible;

            var stage = progress.Stage;
            Brush ink;
            string line;
            if (string.Equals(stage, "authorize_rejected", StringComparison.Ordinal))
            {
                ink = ErrorInk;
                line = I18n.F("oauth.card.stage_authorize_rejected",
                    string.IsNullOrEmpty(progress.Detail) ? "-" : progress.Detail);
            }
            else if (string.Equals(stage, "consent_pending", StringComparison.Ordinal))
            {
                if (progress.Expired)
                {
                    ink = ErrorInk;
                    line = I18n.T("oauth.card.stage_consent_expired");
                }
                else
                {
                    ink = PendingInk;
                    line = I18n.T("oauth.card.stage_consent_pending");
                }
            }
            else if (string.Equals(stage, "code_rejected", StringComparison.Ordinal))
            {
                ink = ErrorInk;
                line = I18n.T("oauth.card.stage_code_rejected");
            }
            else if (string.Equals(stage, "denied", StringComparison.Ordinal))
            {
                ink = ErrorInk;
                line = I18n.T("oauth.card.stage_denied");
            }
            else if (string.Equals(stage, "code_accepted", StringComparison.Ordinal))
            {
                ink = PendingInk;
                line = I18n.T("oauth.card.stage_code_accepted");
            }
            else if (string.Equals(stage, "token_exchanged", StringComparison.Ordinal))
            {
                ink = OnlineInk;
                line = I18n.T("oauth.card.stage_token_exchanged");
            }
            else
            {
                ink = Muted;
                line = I18n.F("oauth.card.stage_unknown", stage);
            }

            authorizationProgressStage.Text = line;
            authorizationProgressStage.Foreground = ink;
            authorizationProgressDetail.Text = ComposeOAuthDetail(progress);
        }

        private static string ComposeOAuthDetail(OAuthProgressSnapshot progress)
        {
            var parts = new List<string>();
            if (!string.IsNullOrEmpty(progress.ClientName))
                parts.Add(I18n.F("oauth.card.client", progress.ClientName));
            parts.Add(I18n.F("oauth.card.updated", FormatOAuthClock(progress.UpdatedAt)));
            if (!string.IsNullOrEmpty(progress.Detail))
                parts.Add(I18n.F("oauth.card.detail", progress.Detail));
            return string.Join(" · ", parts.ToArray());
        }

        private static string FormatOAuthClock(long epochSeconds)
        {
            if (epochSeconds <= 0)
                return "--:--:--";
            var stamp = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)
                .AddSeconds(epochSeconds).ToLocalTime();
            return stamp.ToString("HH:mm:ss", CultureInfo.InvariantCulture);
        }

        /// <summary>
        /// Drives the code popup from the same admin-status poll the console already runs.
        /// The local admin endpoint supplies the exact pending request without a code;
        /// only an explicit local decision releases a code. Terminal status closes it.
        /// </summary>
        private void SyncOAuthConsentWindow(CoordinationSnapshot snapshot)
        {
            var progress = snapshot.OAuthProgress;
            var pending = snapshot.OAuthPending;
            var stage = progress == null ? null : progress.Stage;
            var now = NowEpoch();

            // The exact current server request takes priority over a status update
            // from another client. Never replace or approve it based on status alone.
            if (pending != null)
            {
                if (oauthPopup == null && string.Equals(oauthDismissedRequestId, pending.ReqId, StringComparison.Ordinal))
                    return;
                EnsureOAuthConsentWindow();
                oauthPopup.ApplyConsent(pending.ReqId, pending.ClientName, pending.Nonce,
                    pending.ClientId, pending.RedirectUri, pending.Issuer, pending.Resource,
                    pending.Source, pending.AccessMode, pending.Approved, pending.ExpiresAt, now,
                    cachedWebMcpEnabled, GetActivePreferredWebPlatform());
                return;
            }
            if (string.Equals(stage, "token_exchanged", StringComparison.Ordinal) ||
                string.Equals(stage, "denied", StringComparison.Ordinal))
            {
                if (oauthPopup != null && !oauthPopup.IsTerminal)
                    oauthPopup.ApplyTerminal(string.Equals(stage, "token_exchanged", StringComparison.Ordinal));
                return;
            }
            if (string.Equals(stage, "code_accepted", StringComparison.Ordinal))
            {
                if (oauthPopup != null && !oauthPopup.IsTerminal)
                    oauthPopup.ApplyAccepted();
                return;
            }
            if (oauthPopup != null && !oauthPopup.IsTerminal)
                oauthPopup.ApplyTerminal(false);
        }

        // ===================== 首页授权码状态条 =====================

        private void RenderOAuthBar(CoordinationSnapshot snapshot)
        {
            if (oauthBarCard == null)
                return;
            var pending = snapshot == null ? null : snapshot.OAuthPending;
            var progress = snapshot == null ? null : snapshot.OAuthProgress;

            if (pending == null)
            {
                // Show durable backend authorization progress instead of auto-reverting to
                // "no authorization record" after a few seconds. Local success does not
                // depend on forcing another token exchange on an already-linked client.
                oauthBarRevertTimer.Stop();
                if (progress == null)
                {
                    HideOAuthBar();
                    return;
                }
                string stage = progress.Stage ?? "";
                string statusText;
                Brush statusBrush;
                if (string.Equals(stage, "token_exchanged", StringComparison.Ordinal))
                {
                    statusText = I18n.T("oauth.card.stage_token_exchanged");
                    statusBrush = OnlineInk;
                }
                else if (string.Equals(stage, "code_accepted", StringComparison.Ordinal))
                {
                    statusText = I18n.T("oauth.card.stage_code_accepted");
                    statusBrush = PendingInk;
                }
                else if (string.Equals(stage, "consent_pending", StringComparison.Ordinal))
                {
                    statusText = progress.Expired
                        ? I18n.T("oauth.card.stage_consent_expired")
                        : I18n.T("oauth.card.stage_consent_pending");
                    statusBrush = progress.Expired ? ErrorInk : PendingInk;
                }
                else if (string.Equals(stage, "denied", StringComparison.Ordinal))
                {
                    statusText = I18n.T("oauth.card.stage_denied");
                    statusBrush = ErrorInk;
                }
                else if (string.Equals(stage, "code_rejected", StringComparison.Ordinal))
                {
                    statusText = I18n.T("oauth.card.stage_code_rejected");
                    statusBrush = ErrorInk;
                }
                else if (string.Equals(stage, "authorize_rejected", StringComparison.Ordinal))
                {
                    statusText = I18n.F("oauth.card.stage_authorize_rejected",
                        string.IsNullOrEmpty(progress.Detail) ? "-" : progress.Detail);
                    statusBrush = ErrorInk;
                }
                else
                {
                    statusText = I18n.F("oauth.card.stage_unknown", stage);
                    statusBrush = Muted;
                }
                ShowOAuthBarStatusText(statusText, statusBrush, ComposeOAuthDetail(progress));
                return;
            }

            oauthBarRevertTimer.Stop();
            var previousReqId = oauthBarRequestId;
            var reqChanged = !string.Equals(previousReqId, pending.ReqId, StringComparison.Ordinal);
            if (reqChanged)
            {
                oauthBarCodeValue = null;
                oauthBarFlashShown = false;
            }
            oauthBarRequestId = pending.ReqId;
            oauthBarNonce = pending.Nonce;
            oauthBarExpiresAt = pending.ExpiresAt;
            oauthBarPendingSnapshot = pending;

            var rawClientName = string.IsNullOrWhiteSpace(pending.ClientName)
                ? I18n.T("oauth.bar.anon_client") : pending.ClientName;
            var clientName = OAuthConsentWindow.DisplayField(rawClientName);
            var source = OAuthConsentWindow.DisplayField(string.IsNullOrWhiteSpace(pending.Source) ? "" : pending.Source);
            var accessModeLabel = string.Equals(pending.AccessMode, "full", StringComparison.OrdinalIgnoreCase)
                ? I18n.T("mode.full") : I18n.T("mode.safe");
            string redirectHost = "";
            Uri redirectParsed;
            if (!string.IsNullOrWhiteSpace(pending.RedirectUri) &&
                Uri.TryCreate(pending.RedirectUri, UriKind.Absolute, out redirectParsed))
                redirectHost = OAuthConsentWindow.DisplayField(redirectParsed.Host);
            else if (!string.IsNullOrWhiteSpace(pending.RedirectUri))
                redirectHost = OAuthConsentWindow.DisplayField(pending.RedirectUri);

            var detailParts = new List<string>();
            detailParts.Add(string.IsNullOrEmpty(source) ? clientName : clientName + " · " + source);
            detailParts.Add(accessModeLabel);
            if (!string.IsNullOrEmpty(redirectHost))
                detailParts.Add(redirectHost);
            if (progress != null && progress.UpdatedAt > 0)
                detailParts.Add(I18n.F("oauth.bar.request_time", FormatOAuthClock(progress.UpdatedAt)));
            var detail = I18n.F("oauth.bar.source", string.Join(" · ", detailParts.ToArray()));

            if (pending.Approved)
            {
                oauthBarIdle = false;
                oauthBarTitle.Text = I18n.T("oauth.bar.pending_title");
                oauthBarSource.Text = detail;
                oauthBarState.Text = I18n.T("oauth.bar.already_approved");
                oauthBarState.Foreground = PendingInk;
                oauthBarState.Visibility = Visibility.Visible;
                oauthBarCode.Text = "";
                oauthBarCodeRow.Visibility = Visibility.Collapsed;
                oauthBarApproveButton.Visibility = Visibility.Visible;
                oauthBarDenyButton.Visibility = Visibility.Visible;
                oauthBarCopyButton.Visibility = Visibility.Collapsed;
                oauthBarFeedback.Visibility = Visibility.Collapsed;
                oauthBarCard.Visibility = Visibility.Visible;
                if (oauthCountdownTimer != null && !oauthCountdownTimer.IsEnabled)
                    oauthCountdownTimer.Start();
                TickOAuthBar(NowEpoch());
                return;
            }

            ShowOAuthBarPending(detail);
            if (oauthCountdownTimer != null && !oauthCountdownTimer.IsEnabled)
                oauthCountdownTimer.Start();
            TickOAuthBar(NowEpoch());
            FlashTaskbarForOAuth();
        }

        private void ShowOAuthBarPending(string detail)
        {
            oauthBarIdle = false;
            oauthBarTitle.Text = I18n.T("oauth.bar.pending_title");
            oauthBarSource.Text = detail;
            oauthBarState.Text = I18n.T("oauth.bar.pending_state");
            oauthBarState.Foreground = PendingInk;
            oauthBarState.Visibility = Visibility.Visible;
            // Plan A (capture protection): never render the 6-digit verification code on the main window.
            oauthBarCodeValue = null;
            oauthBarCode.Text = "";
            oauthBarCodeRow.Visibility = Visibility.Collapsed;
            oauthBarApproveButton.Visibility = Visibility.Visible;
            oauthBarDenyButton.Visibility = Visibility.Visible;
            oauthBarCopyButton.Visibility = Visibility.Collapsed;
            oauthBarFeedback.Visibility = Visibility.Collapsed;
            oauthBarCard.Visibility = Visibility.Visible;
        }

        private void ShowOAuthBarTerminal(string key, Brush brush)
        {
            ShowOAuthBarStatusText(I18n.T(key), brush, "");
        }

        private void ShowOAuthBarStatusText(string statusText, Brush brush, string detailText)
        {
            oauthBarIdle = false;
            oauthBarCodeValue = null;
            oauthBarRequestId = null;
            oauthBarNonce = null;
            oauthBarExpiresAt = 0;
            oauthBarPendingSnapshot = null;
            oauthBarCode.Text = "";
            oauthBarCountdown.Text = "";
            oauthBarTitle.Text = string.IsNullOrEmpty(detailText)
                ? I18n.T("oauth.bar.title") : I18n.T("oauth.card.title");
            oauthBarSource.Text = detailText ?? "";
            oauthBarState.Text = statusText;
            oauthBarState.Foreground = brush;
            oauthBarState.Visibility = Visibility.Visible;
            oauthBarCodeRow.Visibility = Visibility.Collapsed;
            oauthBarApproveButton.Visibility = Visibility.Collapsed;
            oauthBarDenyButton.Visibility = Visibility.Collapsed;
            oauthBarCopyButton.Visibility = Visibility.Collapsed;
            oauthBarFeedback.Visibility = Visibility.Collapsed;
            oauthBarCard.Visibility = Visibility.Visible;
        }

        private void HideOAuthBar()
        {
            oauthBarRevertTimer.Stop();
            oauthBarCodeValue = null;
            oauthBarRequestId = null;
            oauthBarNonce = null;
            oauthBarExpiresAt = 0;
            oauthBarPendingSnapshot = null;
            oauthBarFlashShown = false;
            if (oauthBarCard == null)
                return;
            oauthBarCode.Text = "";
            oauthBarCountdown.Text = "";
            oauthBarSource.Text = "";
            oauthBarCodeRow.Visibility = Visibility.Collapsed;
            oauthBarCopyButton.Visibility = Visibility.Collapsed;
            oauthBarApproveButton.Visibility = Visibility.Collapsed;
            oauthBarDenyButton.Visibility = Visibility.Collapsed;
            oauthBarFeedback.Visibility = Visibility.Collapsed;
            oauthBarState.Visibility = Visibility.Collapsed;
            oauthBarTitle.Text = I18n.T("oauth.bar.title");
            oauthBarSource.Text = I18n.T("oauth.card.empty");
            oauthBarCard.Visibility = Visibility.Visible;
            oauthBarIdle = true;
        }

        private void TickOAuthBar(long now)
        {
            if (oauthBarCard == null || oauthBarCard.Visibility != Visibility.Visible)
                return;
            if (string.IsNullOrEmpty(oauthBarRequestId) || oauthBarExpiresAt <= 0)
            {
                oauthBarCountdown.Text = "";
                return;
            }
            var remaining = oauthBarExpiresAt - now;
            if (remaining <= 0)
            {
                oauthBarCodeValue = null;
                ShowOAuthBarTerminal("oauth.bar.expired", ErrorInk);
                oauthBarRevertTimer.Stop();
                oauthBarRevertTimer.Start();
                return;
            }
            oauthBarState.Text = (oauthBarPendingSnapshot != null && oauthBarPendingSnapshot.Approved
                ? I18n.T("oauth.bar.already_approved")
                : I18n.T("oauth.bar.pending_state"))
                + " · " + I18n.F("oauth.bar.countdown", remaining);
            oauthBarState.Visibility = Visibility.Visible;
        }

        private void OnOAuthBarApprove(object sender, RoutedEventArgs e)
        {
            var pending = oauthBarPendingSnapshot;
            if (pending == null || string.IsNullOrEmpty(pending.ReqId))
                return;
            if (string.Equals(oauthDismissedRequestId, pending.ReqId, StringComparison.Ordinal))
                oauthDismissedRequestId = null;
            EnsureOAuthConsentWindow();
            oauthPopup.ApplyConsent(pending.ReqId, pending.ClientName, pending.Nonce,
                pending.ClientId, pending.RedirectUri, pending.Issuer, pending.Resource,
                pending.Source, pending.AccessMode, pending.Approved, pending.ExpiresAt, NowEpoch(),
                cachedWebMcpEnabled, GetActivePreferredWebPlatform());
            oauthPopup.BringToFrontForUser();
        }

        private void OnOAuthBarDeny(object sender, RoutedEventArgs e)
        {
            if (string.IsNullOrEmpty(oauthBarRequestId))
                return;
            string unused;
            if (ResolveOAuthConsent(oauthBarRequestId, oauthBarNonce, "deny", out unused))
            {
                oauthBarCodeValue = null;
                ShowOAuthBarTerminal("oauth.bar.denied", ErrorInk);
                oauthBarRevertTimer.Stop();
                oauthBarRevertTimer.Start();
            }
            else
            {
                ShowOAuthBarFeedback("oauth.bar.approve_failed", ErrorInk);
            }
        }

        private void OnOAuthBarCopy(object sender, RoutedEventArgs e)
        {
            if (string.IsNullOrEmpty(oauthBarCodeValue))
                return;
            try
            {
                SetPrivateClipboardText(oauthBarCodeValue);
            }
            catch (System.Runtime.InteropServices.COMException)
            {
                return;
            }
            ShowOAuthBarFeedback("oauth.bar.copied", OnlineInk);
        }

        private void ShowOAuthBarFeedback(string key, Brush brush)
        {
            oauthBarFeedback.Text = I18n.T(key);
            oauthBarFeedback.Foreground = brush;
            oauthBarFeedback.Visibility = Visibility.Visible;
            Notify(oauthBarFeedback);
        }

        private void FlashTaskbarForOAuth()
        {
            if (oauthBarFlashShown || window == null)
                return;
            oauthBarFlashShown = true;
            if (window.WindowState == WindowState.Minimized || !window.IsActive)
            {
                var hwnd = new WindowInteropHelper(window).Handle;
                if (hwnd != IntPtr.Zero)
                {
                    var info = new FLASHWINFO
                    {
                        cbSize = (uint)Marshal.SizeOf(typeof(FLASHWINFO)),
                        hwnd = hwnd,
                        dwFlags = FLASHW_ALL | FLASHW_TIMERNOFG,
                        uCount = 3,
                        dwTimeout = 0
                    };
                    FlashWindowEx(ref info);
                }
            }
        }

        [DllImport("user32.dll")]
        private static extern bool FlashWindowEx(ref FLASHWINFO pwfi);

        [StructLayout(LayoutKind.Sequential)]
        private struct FLASHWINFO
        {
            public uint cbSize;
            public IntPtr hwnd;
            public uint dwFlags;
            public uint uCount;
            public uint dwTimeout;
        }

        private const uint FLASHW_ALL = 3;
        private const uint FLASHW_TIMERNOFG = 12;

        private void EnsureOAuthConsentWindow()
        {
            if (oauthPopup != null)
                return;
            var popup = new OAuthConsentWindow(window);
            popup.Closed += delegate
            {
                if (oauthPopup != popup)
                    return;
                var requestId = popup.RequestId;
                if (!string.IsNullOrEmpty(requestId))
                    oauthDismissedRequestId = requestId;
                oauthPopup = null;
                if (string.IsNullOrEmpty(oauthBarRequestId))
                    oauthCountdownTimer.Stop();
            };
            oauthPopup = popup;
            popup.ShowWithoutActivation();
            oauthCountdownTimer.Start();
        }

        private void TickOAuthConsentWindow()
        {
            if (oauthPopup == null)
            {
                if (string.IsNullOrEmpty(oauthBarRequestId))
                    oauthCountdownTimer.Stop();
                return;
            }
            oauthPopup.Tick(NowEpoch());
        }

        private void CloseOAuthConsentWindow()
        {
            oauthCountdownTimer.Stop();
            var popup = oauthPopup;
            oauthPopup = null;
            oauthDismissedRequestId = null;
            if (popup == null)
                return;
            try
            {
                popup.Close();
            }
            catch (InvalidOperationException)
            {
            }
        }

        private static long NowEpoch()
        {
            return (long)(DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
        }

        private static void ParseOAuthProgressPayload(Dictionary<string, object> root, CoordinationSnapshot snap)
        {
            object authObj;
            if (!root.TryGetValue("oauth_authorization", out authObj))
                return;
            var record = authObj as Dictionary<string, object>;
            if (record == null)
                return;
            var stage = JsonString(record, "stage");
            if (string.IsNullOrEmpty(stage))
                return;
            var progress = new OAuthProgressSnapshot();
            progress.Stage = stage;
            progress.ClientName = JsonString(record, "client_name");
            progress.Detail = JsonString(record, "detail");
            progress.UpdatedAt = JsonLong(record, "updated_at");
            progress.ExpiresAt = JsonLong(record, "expires_at");
            progress.Expired = JsonBool(record, "expired");
            snap.OAuthProgress = progress;
        }

        /// <summary>
        /// Reads the code the backend parked for the local UI. Values stay in memory only:
        /// nothing here writes the code back to disk, to a log, to the audit trail or to the network.
        /// </summary>
        private static Dictionary<string, object> OAuthConsentRequest(string method, Dictionary<string, object> command)
        {
            try
            {
                int port;
                string token;
                if (!TryReadHubEndpoint(out port, out token) || port > 65535) return null;
                var request = (HttpWebRequest)WebRequest.Create(string.Format(CultureInfo.InvariantCulture,
                    "http://127.0.0.1:{0}/_hub/admin/oauth-consent", port));
                request.Method = method;
                request.Proxy = null;
                request.AllowAutoRedirect = false;
                request.Timeout = 1500;
                request.ReadWriteTimeout = 1500;
                request.Headers["Authorization"] = "Bearer " + token;
                request.Accept = "application/json";
                if (command != null)
                {
                    var payload = Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(command));
                    request.ContentType = "application/json";
                    request.ContentLength = payload.Length;
                    using (var stream = request.GetRequestStream()) stream.Write(payload, 0, payload.Length);
                }
                using (var response = (HttpWebResponse)request.GetResponse())
                {
                    if (response.StatusCode != HttpStatusCode.OK || response.ContentLength > 32768) return null;
                    using (var stream = response.GetResponseStream())
                    using (var reader = new System.IO.StreamReader(stream, Encoding.UTF8))
                    {
                        char[] chars = new char[32769];
                        int count = reader.ReadBlock(chars, 0, chars.Length);
                        if (count >= chars.Length) return null;
                        return new JavaScriptSerializer().DeserializeObject(new string(chars, 0, count)) as Dictionary<string, object>;
                    }
                }
            }
            catch (WebException wex)
            {
                try
                {
                    var errResp = wex.Response as HttpWebResponse;
                    if (errResp != null && errResp.ContentLength <= 32768)
                    {
                        using (var stream = errResp.GetResponseStream())
                        using (var reader = new System.IO.StreamReader(stream, Encoding.UTF8))
                        {
                            char[] chars = new char[32769];
                            int count = reader.ReadBlock(chars, 0, chars.Length);
                            if (count > 0 && count < chars.Length)
                                return new JavaScriptSerializer().DeserializeObject(new string(chars, 0, count)) as Dictionary<string, object>;
                        }
                    }
                }
                catch { }
                try { System.Diagnostics.Debug.WriteLine("UI request failed: " + wex.GetType().Name); } catch { }
                return null;
            }
            catch (Exception ex) { try { System.Diagnostics.Debug.WriteLine("UI request failed: " + ex.GetType().Name); } catch { } return null; }
        }

        internal static Dictionary<string, object> WebMcpAdminRequest(string method, string subPath, Dictionary<string, object> command, out int statusCode, out string errorMsg)
        {
            statusCode = 0;
            errorMsg = null;
            try
            {
                int port;
                string token;
                if (!TryReadHubEndpoint(out port, out token) || port > 65535)
                {
                    errorMsg = "hub_endpoint_unavailable";
                    return null;
                }
                var request = (HttpWebRequest)WebRequest.Create(string.Format(CultureInfo.InvariantCulture,
                    "http://127.0.0.1:{0}/_hub/admin/web-mcp/{1}", port, subPath.TrimStart('/')));
                request.Method = method;
                request.Proxy = null;
                request.AllowAutoRedirect = false;
                request.Timeout = 4000;
                request.ReadWriteTimeout = 4000;
                request.Headers["Authorization"] = "Bearer " + token;
                request.Accept = "application/json";
                if (command != null)
                {
                    var payload = Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(command));
                    request.ContentType = "application/json";
                    request.ContentLength = payload.Length;
                    using (var stream = request.GetRequestStream()) stream.Write(payload, 0, payload.Length);
                }
                using (var response = (HttpWebResponse)request.GetResponse())
                {
                    statusCode = (int)response.StatusCode;
                    using (var stream = response.GetResponseStream())
                    using (var reader = new System.IO.StreamReader(stream, Encoding.UTF8))
                    {
                        string text = reader.ReadToEnd();
                        if (string.IsNullOrEmpty(text)) return null;
                        return new JavaScriptSerializer().DeserializeObject(text) as Dictionary<string, object>;
                    }
                }
            }
            catch (WebException wex)
            {
                try
                {
                    var errResp = wex.Response as HttpWebResponse;
                    if (errResp != null)
                    {
                        statusCode = (int)errResp.StatusCode;
                        using (var stream = errResp.GetResponseStream())
                        using (var reader = new System.IO.StreamReader(stream, Encoding.UTF8))
                        {
                            string text = reader.ReadToEnd();
                            var d = new JavaScriptSerializer().DeserializeObject(text) as Dictionary<string, object>;
                            if (d != null)
                            {
                                errorMsg = JsonString(d, "message");
                                if (string.IsNullOrEmpty(errorMsg)) errorMsg = JsonString(d, "error");
                                return d;
                            }
                        }
                    }
                }
                catch { }
                if (string.IsNullOrEmpty(errorMsg)) errorMsg = wex.Message;
                return null;
            }
            catch (Exception ex)
            {
                errorMsg = ex.GetType().Name;
                return null;
            }
        }

        internal static bool ResolveOAuthConsent(string reqId, string nonce, string action, out string code)
        {
            string unusedErr;
            return ResolveOAuthConsent(reqId, nonce, action, false, null, null, out code, out unusedErr);
        }

        internal static bool ResolveOAuthConsent(string reqId, string nonce, string action,
            bool asRoomMember, string platform, string alias, out string code, out string errorMsg)
        {
            code = null;
            errorMsg = null;
            if (string.IsNullOrEmpty(reqId) || string.IsNullOrEmpty(nonce) || (action != "approve" && action != "deny")) return false;
            var body = new Dictionary<string, object> {
                {"req_id", reqId}, {"nonce", nonce}, {"action", action} };
            if (action == "approve")
            {
                body["as_room_member"] = asRoomMember;
                if (asRoomMember)
                {
                    if (!string.IsNullOrEmpty(platform)) body["platform"] = platform;
                    if (!string.IsNullOrEmpty(alias)) body["alias"] = alias;
                }
            }
            var data = OAuthConsentRequest("POST", body);
            if (data == null || !JsonBool(data, "ok"))
            {
                if (data != null)
                {
                    errorMsg = JsonString(data, "message");
                    if (string.IsNullOrEmpty(errorMsg)) errorMsg = JsonString(data, "error");
                }
                return false;
            }
            if (action == "deny") return true;
            code = JsonString(data, "local_code");
            if (code.Length != 6) return false;
            foreach (char digit in code) if (digit < '0' || digit > '9') return false;
            return true;
        }

        private static OAuthPendingSnapshot ReadOAuthPending(string root)
        {
            var result = OAuthConsentRequest("GET", null);
            object obj;
            if (result == null || !result.TryGetValue("pending", out obj)) return null;
            var data = obj as Dictionary<string, object>;
            if (data == null) return null;
            var pending = new OAuthPendingSnapshot {
                ReqId = JsonString(data, "req_id"), Nonce = JsonString(data, "nonce"),
                ClientName = JsonString(data, "client_name"), ClientId = JsonString(data, "client_id"),
                RedirectUri = JsonString(data, "redirect_uri"), Issuer = JsonString(data, "issuer"),
                Resource = JsonString(data, "resource"), Source = JsonString(data, "source"),
                AccessMode = JsonString(data, "access_mode"), Approved = JsonBool(data, "approved"),
                ExpiresAt = JsonLong(data, "expires_at")
            };
            if (pending.ReqId.Length != 32 || pending.Nonce.Length != 43 || pending.ExpiresAt <= NowEpoch()) return null;
            return pending;
        }

        private static string JsonString(Dictionary<string, object> data, string key)
        {
            object value;
            if (!data.TryGetValue(key, out value) || value == null)
                return "";
            return Convert.ToString(value, CultureInfo.InvariantCulture) ?? "";
        }

        private static long JsonLong(Dictionary<string, object> data, string key)
        {
            object value;
            if (!data.TryGetValue(key, out value) || value == null)
                return 0;
            if (value is long) return (long)value;
            if (value is int) return (int)value;
            if (value is short) return (short)value;
            if (value is double)
            {
                double dv = (double)value;
                if (!double.IsNaN(dv) && !double.IsInfinity(dv) && dv >= long.MinValue && dv <= long.MaxValue)
                    return (long)dv;
                return 0;
            }
            if (value is float)
            {
                float fv = (float)value;
                if (!float.IsNaN(fv) && !float.IsInfinity(fv) && fv >= long.MinValue && fv <= long.MaxValue)
                    return (long)fv;
                return 0;
            }
            if (value is decimal)
            {
                decimal mv = (decimal)value;
                if (mv >= long.MinValue && mv <= long.MaxValue)
                    return (long)mv;
                return 0;
            }
            long parsed;
            var text = Convert.ToString(value, CultureInfo.InvariantCulture);
            if (text != null &&
                long.TryParse(text, NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed))
                return parsed;
            double numeric;
            if (text != null &&
                double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out numeric) &&
                !double.IsNaN(numeric) && !double.IsInfinity(numeric) &&
                numeric >= long.MinValue && numeric <= long.MaxValue)
                return (long)numeric;
            return 0;
        }

        private static bool JsonBool(Dictionary<string, object> data, string key)
        {
            object value;
            if (!data.TryGetValue(key, out value))
                return false;
            if (value is bool)
                return (bool)value;
            return string.Equals(Convert.ToString(value, CultureInfo.InvariantCulture), "true",
                StringComparison.OrdinalIgnoreCase);
        }

        private void ApplyTailscaleState(bool active, string mcpUrl)
        {
            tailscaleExtensionActive = active;
            tailscaleToggleButton.IsEnabled = !tailscaleActionInProgress;
            tailscaleToggleLabel.Text = active ? I18n.T("ts.btn_stop") : I18n.T("ts.btn_start");
            if (active && !string.IsNullOrEmpty(mcpUrl))
            {
                tailscaleErrorOverride = null;
                tailscaleStatus.Text = I18n.T("ts.status_active");
                tailscaleStatus.Foreground = SemanticFg(SemanticTone.Ok);
                tailscaleUrlText.Text = mcpUrl;
                tailscaleAddressRow.Visibility = Visibility.Visible;
            }
            else
            {
                tailscaleAddressRow.Visibility = Visibility.Collapsed;
                if (!string.IsNullOrEmpty(tailscaleErrorOverride))
                {
                    tailscaleStatus.Text = tailscaleErrorOverride;
                    tailscaleStatus.Foreground = SemanticFg(SemanticTone.Error);
                }
                else
                {
                    tailscaleStatus.Text = I18n.T("ts.status_inactive");
                    tailscaleStatus.Foreground = Muted;
                }
            }
            RefreshCustomDomainUi();
        }

        private static bool TryCallTunnelExtensionEndpoint(
            string routePath, string method, out int statusCode, out Dictionary<string, object> payload)
        {
            statusCode = 0;
            payload = null;
            int port;
            string token;
            if (!TryReadHubEndpoint(out port, out token))
                return false;
            var request = (HttpWebRequest)WebRequest.Create(string.Format("http://127.0.0.1:{0}{1}", port, routePath));
            request.Method = method;
            request.Timeout = 8000;
            request.ReadWriteTimeout = 8000;
            if (method == "POST")
                request.ContentLength = 0;
            request.Headers["Authorization"] = "Bearer " + token;
            request.Accept = "application/json";
            try
            {
                using (var response = (HttpWebResponse)request.GetResponse())
                {
                    statusCode = (int)response.StatusCode;
                    using (var stream = response.GetResponseStream())
                    {
                        if (stream != null)
                        {
                            using (var reader = new System.IO.StreamReader(stream, Encoding.UTF8))
                                payload = new JavaScriptSerializer().DeserializeObject(reader.ReadToEnd()) as Dictionary<string, object>;
                        }
                    }
                    return statusCode >= 200 && statusCode < 300;
                }
            }
            catch (WebException ex)
            {
                var errResp = ex.Response as HttpWebResponse;
                if (errResp != null)
                {
                    statusCode = (int)errResp.StatusCode;
                    try
                    {
                        using (var stream = errResp.GetResponseStream())
                        {
                            if (stream != null)
                            {
                                using (var reader = new System.IO.StreamReader(stream, Encoding.UTF8))
                                    payload = new JavaScriptSerializer().DeserializeObject(reader.ReadToEnd()) as Dictionary<string, object>;
                            }
                        }
                    }
                    catch { }
                    finally { errResp.Dispose(); }
                }
                return false;
            }
        }

        private async void ToggleTailscaleExtension(object sender, RoutedEventArgs e)
        {
            if (tailscaleActionInProgress)
                return;
            tailscaleActionInProgress = true;
            var stopping = tailscaleExtensionActive;
            if (stopping && !FullAccess)
            {
                int alivePort; string aliveToken;
                if (!TryReadHubEndpoint(out alivePort, out aliveToken))
                {
                    // Local backend already exited (e.g. after emergency stop). Treat this action as
                    // recovery/start instead of stopping an extension whose backend is gone.
                    ApplyTailscaleState(false, null);
                    stopping = false;
                }
            }
            var startedLocalBackend = false;
            if (stopping && (FullAccess ? fullAccess.TunnelPhase == "fallback-online" : runtime.Reason == "fallback-online"))
            {
                try
                {
                    TunnelRecoverySettings.Save(false);
                    Find<CheckBox>("TunnelAutoFallbackToggle").IsChecked = false;
                }
                catch { ShowAddressError(I18n.T("tunnel.setting_error")); tailscaleActionInProgress = false; return; }
            }
            tailscaleToggleButton.IsEnabled = false;
            tailscaleErrorOverride = null;
            tailscaleStatus.Text = stopping ? I18n.T("ts.status_stopping") : I18n.T("ts.status_checking");
            tailscaleStatus.Foreground = Muted;

            try
            {
                int probePort;
                string probeToken;
                if (!stopping && !FullAccess && !TryReadHubEndpoint(out probePort, out probeToken) && runtime.HasLocalEnv)
                {
                    if (runtime.Mode == LauncherMode.Idle || runtime.Mode == LauncherMode.Faulted)
                    {
                        UpdateApprovalSettings(save: true);
                        runtime.StartLocalOnly();
                        startedLocalBackend = true;
                    }
                    var ready = await Task.Run(delegate
                    {
                        for (int i = 0; i < 48; i++)
                        {
                            int p;
                            string t;
                            if (TryReadHubEndpoint(out p, out t))
                                return true;
                            Thread.Sleep(250);
                        }
                        return false;
                    });
                    if (!ready)
                    {
                        tailscaleErrorOverride = I18n.T("ts.err_generic");
                        ApplyTailscaleState(false, null);
                        if (startedLocalBackend)
                            await runtime.StopAsync();
                        return;
                    }
                }

                var result = await Task.Run(delegate
                {
                    int statusCode;
                    Dictionary<string, object> payload;
                    var routePath = stopping ? "/_hub/admin/tunnel-extension/stop" : "/_hub/admin/tunnel-extension/start";
                    var ok = TryCallTunnelExtensionEndpoint(routePath, "POST", out statusCode, out payload);
                    return new object[] { ok, payload };
                });

                var callOk = (bool)result[0];
                var callPayload = result[1] as Dictionary<string, object>;
                if (!callOk)
                {
                    var errCode = callPayload != null && callPayload.ContainsKey("error") ? callPayload["error"] as string : null;
                    if (errCode == "TAILSCALE_NOT_INSTALLED")
                        tailscaleErrorOverride = I18n.T("ts.err_not_installed");
                    else if (errCode == "TAILSCALE_NOT_LOGGED_IN")
                        tailscaleErrorOverride = I18n.T("ts.err_not_logged_in");
                    else if (errCode == "TAILSCALE_FUNNEL_DISABLED")
                        tailscaleErrorOverride = I18n.T("ts.err_funnel_disabled");
                    else
                        tailscaleErrorOverride = I18n.T("ts.err_generic");
                    ApplyTailscaleState(false, null);
                    if (startedLocalBackend)
                        await runtime.StopAsync();
                }
                else
                {
                    var active = false;
                    string mcpUrl = null;
                    if (callPayload != null && callPayload.ContainsKey("tunnel_extension"))
                    {
                        var ext = callPayload["tunnel_extension"] as Dictionary<string, object>;
                        if (ext != null)
                        {
                            object aObj, uObj;
                            if (ext.TryGetValue("active", out aObj) && aObj is bool)
                                active = (bool)aObj;
                            if (ext.TryGetValue("mcp_url", out uObj))
                                mcpUrl = uObj as string;
                        }
                    }
                    ApplyTailscaleState(active, mcpUrl);
                }
                RefreshCoordinationStatusAsync();
            }
            finally
            {
                tailscaleActionInProgress = false;
                if (!closing)
                    tailscaleToggleButton.IsEnabled = FullAccess ? fullAccess.IsRunning : (tailscaleExtensionActive || runtime.HasLocalEnv);
            }
        }

        private void CopyTailscaleUrl(object sender, RoutedEventArgs e)
        {
            if (string.IsNullOrEmpty(tailscaleUrlText.Text))
                return;
            try
            {
                Clipboard.SetText(tailscaleUrlText.Text);
                tailscaleCopyLabel.Text = I18n.T("ts.copied");
                Task.Delay(1500).ContinueWith(delegate
                {
                    if (!window.Dispatcher.HasShutdownStarted && !window.Dispatcher.HasShutdownFinished)
                        window.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                        {
                            tailscaleCopyLabel.Text = I18n.T("address.copy");
                        }));
                });
            }
            catch { }
        }

        private static bool TryPostHubAdminCommand(
            string routePath, string countField, out int count, out CoordinationSnapshot updatedSnap)
        {
            count = 0;
            updatedSnap = null;
            int port;
            string token;
            if (!TryReadHubEndpoint(out port, out token))
                return false;
            var request = (HttpWebRequest)WebRequest.Create(string.Format("http://127.0.0.1:{0}{1}", port, routePath));
            request.Method = "POST";
            request.Timeout = 2000;
            request.ReadWriteTimeout = 2000;
            request.ContentLength = 0;
            request.Headers["Authorization"] = "Bearer " + token;
            request.Accept = "application/json";
            using (var response = (HttpWebResponse)request.GetResponse())
            {
                if ((int)response.StatusCode != 200)
                    return false;
                using (var stream = response.GetResponseStream())
                {
                    if (stream == null)
                        return false;
                    using (var reader = new System.IO.StreamReader(stream, Encoding.UTF8))
                    {
                        var body = reader.ReadToEnd();
                        var serializer = new JavaScriptSerializer();
                        var dict = serializer.DeserializeObject(body) as Dictionary<string, object>;
                        if (dict != null)
                        {
                            object countObj;
                            if (dict.TryGetValue(countField, out countObj) && countObj != null)
                                count = Convert.ToInt32(countObj);
                        }
                        updatedSnap = ParseCoordinationPayload(body);
                        return true;
                    }
                }
            }
        }

        private void TriggerHubAdminAction(
            Button button, string routePath, string countField, string okKey, string failKey)
        {
            button.IsEnabled = false;
            Task.Run(delegate
            {
                bool ok = false;
                int count = 0;
                CoordinationSnapshot updatedSnap = null;
                try
                {
                    ok = TryPostHubAdminCommand(routePath, countField, out count, out updatedSnap);
                }
                catch
                {
                    ok = false;
                }
                if (window.Dispatcher.HasShutdownStarted || window.Dispatcher.HasShutdownFinished)
                    return;
                window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
                {
                    if (ok)
                    {
                        coordinationFeedbackOverride = I18n.F(okKey, count);
                        coordinationFeedbackUntil = DateTime.UtcNow.AddSeconds(3);
                        ApplyCoordinationSnapshot(updatedSnap);
                    }
                    else
                    {
                        coordinationSummary.Text = I18n.T(failKey);
                        coordinationSummary.Foreground = SemanticFg(SemanticTone.Error);
                        RefreshCoordinationStatusAsync();
                    }
                }));
            });
        }

        private void ToggleSwarmPause(object sender, RoutedEventArgs e)
        {
            var nextPause = !swarmPaused;
            TriggerHubAdminAction(
                pauseResumeSwarmButton,
                nextPause ? "/_hub/admin/swarm/pause" : "/_hub/admin/swarm/resume",
                "swarm_paused",
                nextPause ? "coord.paused_ok" : "coord.resumed_ok",
                "coord.pause_failed");
        }

        private void ReleaseAllHubLocks(object sender, RoutedEventArgs e)
        {
            TriggerHubAdminAction(
                releaseAllLocksButton,
                "/_hub/admin/release-all-locks",
                "released",
                "coord.released_ok",
                "coord.release_failed");
        }

        private void CancelAllHubDispatches(object sender, RoutedEventArgs e)
        {
            TriggerHubAdminAction(
                cancelAllDispatchesButton,
                "/_hub/admin/cancel-all-dispatches",
                "canceled",
                "coord.canceled_dispatches_ok",
                "coord.cancel_dispatches_failed");
        }

        private void UpdateMaximizeIcon()
        {
            var restore = window.WindowState == WindowState.Maximized;
            Find<Path>("MaximizeIcon").Data = Geometry.Parse(restore ? "M 2,3 H 9 V 10 H 2 Z M 4,2 V 1 H 11 V 8 H 10" : "M 1,1 H 11 V 10 H 1 Z");
            var button = Find<Button>("MaximizeButton");
            button.ToolTip = restore ? I18n.T("app.restore") : I18n.T("app.maximize");
            AutomationProperties.SetName(button, restore ? I18n.T("app.restore_name") : I18n.T("app.maximize"));
        }

        private enum ConnectionPhase
        {
            Idle,
            Connecting,
            Connected,
            Failed
        }

        private enum SemanticTone
        {
            Neutral,
            Ok,
            Progress,
            Warn,
            Error
        }

        private static Brush TokenBrush(string key, Brush fallback)
        {
            try
            {
                var app = Application.Current;
                if (app != null)
                {
                    foreach (Window w in app.Windows)
                    {
                        var b = w.TryFindResource(key) as Brush;
                        if (b != null) return b;
                    }
                }
            }
            catch { }
            return fallback;
        }

        private static Brush SemanticFg(SemanticTone tone)
        {
            return DesktopTheme.Brush("SemanticFg_" + tone);
        }

        private static Brush SemanticDotBrush(SemanticTone tone)
        {
            return DesktopTheme.Brush("SemanticDot_" + tone);
        }

        private static Brush SemanticBg(SemanticTone tone)
        {
            return DesktopTheme.Brush("SemanticBg_" + tone);
        }

        private static Brush SemanticBorder(SemanticTone tone)
        {
            return DesktopTheme.Brush("SemanticBorder_" + tone);
        }

        private static string SemanticDotHex(SemanticTone tone)
        {
            return DesktopTheme.Brush("SemanticDotHero_" + tone).Color.ToString();
        }

        private void ApplyHeroStatus(ConnectionPhase phase)
        {
            var tone = PhaseTone(phase);
            dotTone.To(SemanticDotHex(tone), !ReducedMotionEnabled());
            heroState.Foreground = DesktopTheme.Brush("HeroFg_" + tone);
            ApplyConnectionMotion(phase);
        }

        private static SemanticTone PhaseTone(ConnectionPhase phase)
        {
            switch (phase)
            {
                case ConnectionPhase.Connected: return SemanticTone.Ok;
                case ConnectionPhase.Connecting: return SemanticTone.Progress;
                case ConnectionPhase.Failed: return SemanticTone.Error;
                default: return SemanticTone.Neutral;
            }
        }

        private static ConnectionPhase SafePhase(LauncherMode state)
        {
            switch (state)
            {
                case LauncherMode.Starting:
                case LauncherMode.Connecting:
                case LauncherMode.Reconnecting:
                    return ConnectionPhase.Connecting;
                case LauncherMode.Online:
                    return ConnectionPhase.Connected;
                case LauncherMode.TunnelFailed:
                case LauncherMode.Faulted:
                    return ConnectionPhase.Failed;
                default:
                    return ConnectionPhase.Idle;
            }
        }

        private static ConnectionPhase FullPhase(FullAccessMode state, bool localReady, bool portUnknown)
        {
            switch (state)
            {
                case FullAccessMode.Launching:
                    return ConnectionPhase.Connecting;
                case FullAccessMode.Running:
                    return localReady ? ConnectionPhase.Connected : ConnectionPhase.Connecting;
                case FullAccessMode.Faulted:
                    return ConnectionPhase.Failed;
                default:
                    // A probe in flight still counts as work in progress.
                    return portUnknown ? ConnectionPhase.Connecting : ConnectionPhase.Idle;
            }
        }

        private static Storyboard ConnectionStoryboard(Ellipse indicator, ScaleTransform scale, Ellipse pulse)
        {
            var storyboard = new Storyboard();
            Action<DependencyObject, DependencyProperty, double> breathe = (target, property, to) =>
            {
                var animation = new DoubleAnimation(1, to, new Duration(TimeSpan.FromMilliseconds(240)))
                {
                    AutoReverse = true, RepeatBehavior = RepeatBehavior.Forever,
                    EasingFunction = new SineEase { EasingMode = EasingMode.EaseInOut }
                };
                Storyboard.SetTarget(animation, target);
                Storyboard.SetTargetProperty(animation, new PropertyPath(property));
                storyboard.Children.Add(animation);
            };
            breathe(indicator, UIElement.OpacityProperty, 0.35);
            breathe(scale, ScaleTransform.ScaleXProperty, 0.78);
            breathe(scale, ScaleTransform.ScaleYProperty, 0.78);
            if (pulse != null)
            {
                var travel = new DoubleAnimation(71, 267, new Duration(TimeSpan.FromMilliseconds(1500)))
                {
                    RepeatBehavior = RepeatBehavior.Forever
                };
                Storyboard.SetTarget(travel, pulse);
                Storyboard.SetTargetProperty(travel, new PropertyPath(Canvas.LeftProperty));
                storyboard.Children.Add(travel);
            }
            return storyboard;
        }

        // Status feedback, not decoration: the indicator breathes while connecting,
        // turns green with one completion beat once connected and rests on failure.
        private void ApplyConnectionMotion(ConnectionPhase phase)
        {
            var wasConnected = statusPhase == ConnectionPhase.Connected;
            var reduced = ReducedMotionEnabled();
            if (phase == ConnectionPhase.Connecting && !reduced)
            {
                SetStatusCheckVisible(false);
                if (!statusBreathingActive)
                {
                    statusDot.BeginAnimation(UIElement.OpacityProperty, null);
                    statusDot.Opacity = 1;
                    statusScale.BeginAnimation(ScaleTransform.ScaleXProperty, null);
                    statusScale.BeginAnimation(ScaleTransform.ScaleYProperty, null);
                    statusScale.ScaleX = 1;
                    statusScale.ScaleY = 1;
                    var sp = Find<Ellipse>("RouteScanPulse");
                    if (sp != null) { sp.BeginAnimation(Canvas.LeftProperty, null); sp.Opacity = 1; }
                    statusBreathing.Begin(statusDot, true);
                    statusBreathingActive = true;
                }
            }
            else
            {
                if (statusBreathingActive)
                {
                    statusBreathing.Stop(statusDot);
                    statusBreathingActive = false;
                }
                var spStop = Find<Ellipse>("RouteScanPulse");
                if (spStop != null) { spStop.Opacity = 0; spStop.BeginAnimation(Canvas.LeftProperty, null); }
                statusDot.BeginAnimation(UIElement.OpacityProperty, null);
                statusDot.Opacity = 1;
                statusScale.BeginAnimation(ScaleTransform.ScaleXProperty, null);
                statusScale.BeginAnimation(ScaleTransform.ScaleYProperty, null);
                statusScale.ScaleX = 1;
                statusScale.ScaleY = 1;
                if (phase == ConnectionPhase.Connected)
                {
                    SetStatusCheckVisible(true, animate: !wasConnected && !reduced);
                    if (!wasConnected && !reduced)
                        PlayConnectedFeedback();
                }
                else
                {
                    SetStatusCheckVisible(false);
                }
            }
            statusPhase = phase;
        }

        private void SetStatusCheckVisible(bool visible, bool animate = false)
        {
            if (statusCheck == null)
                return;
            statusCheck.BeginAnimation(UIElement.OpacityProperty, null);
            if (!visible)
            {
                statusCheck.Opacity = 0;
                return;
            }
            if (animate)
            {
                var fade = new DoubleAnimation(0, 1, new Duration(TimeSpan.FromMilliseconds(180)))
                {
                    EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
                };
                statusCheck.BeginAnimation(UIElement.OpacityProperty, fade);
            }
            else
            {
                statusCheck.Opacity = 1;
            }
        }

        // One completion beat when the connection turns green: a short scale pop.
        private void PlayConnectedFeedback()
        {
            var pop = new DoubleAnimationUsingKeyFrames();
            pop.KeyFrames.Add(new LinearDoubleKeyFrame(1.0, KeyTime.FromPercent(0)));
            pop.KeyFrames.Add(new EasingDoubleKeyFrame(1.28, KeyTime.FromPercent(0.45)) { EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut } });
            pop.KeyFrames.Add(new EasingDoubleKeyFrame(1.0, KeyTime.FromPercent(1.0)) { EasingFunction = new CubicEase { EasingMode = EasingMode.EaseInOut } });
            pop.Duration = new Duration(TimeSpan.FromMilliseconds(280));
            statusScale.BeginAnimation(ScaleTransform.ScaleXProperty, pop);
            statusScale.BeginAnimation(ScaleTransform.ScaleYProperty, pop);
        }

        // Reduced motion: no looping pulse and no completion beat, only colour changes.
        private static bool ReducedMotionEnabled()
        {
            if (!SystemParameters.ClientAreaAnimation)
                return true;
            var raw = Environment.GetEnvironmentVariable("OCU_REDUCED_MOTION");
            return !String.IsNullOrEmpty(raw) && raw.Trim() != "0";
        }

        private void ApplySemanticPill(Border pill, Ellipse dot, TextBlock textBlock, string text, SemanticTone tone)
        {
            if (pill != null)
            {
                bool statusCard = pill.Name.StartsWith("Bar", StringComparison.Ordinal);
                pill.Background = statusCard ? DesktopTheme.Brush("Paper") : SemanticBg(tone);
                pill.BorderBrush = statusCard ? DesktopTheme.Brush("Line") : SemanticBorder(tone);
            }
            if (dot != null)
            {
                dot.Fill = dot.Name == "BarSidekickDot" && tone == SemanticTone.Ok
                    ? DesktopTheme.Brush("StatusGold") : SemanticDotBrush(tone);
                DesignSystem.UpdateDotBreathing(dot, tone == SemanticTone.Ok || tone == SemanticTone.Progress);
            }
            if (textBlock != null)
            {
                textBlock.Text = text ?? "";
                textBlock.Foreground = SemanticFg(tone);
            }
        }

        private void SwitchPage(bool sidekick)
        {
            NavigateSettings(sidekick ? "Sidekick" : "Home");
        }

        private async void OpenSidekickBar()
        {
            if(updateInProgress || closingSidekickForExit || closing) return;
            if(textBar != null && textBar.StopPending)
            {
                // Opening while retirement is pending is a Stop retry, never
                // an implicit replacement of the original task/session.
                await StopSidekickAsync();
                return;
            }
            if (sidekickSettings == null || !sidekickSettings.Enabled) return;
            if (textBar == null)
            {
                textBar = new TextBar { RuntimeRoot = runtime.Root };
                textBar.OpenSidekickSettingsRequested += delegate {
                    window.Show();
                    if (window.WindowState == WindowState.Minimized) window.WindowState = WindowState.Normal;
                    window.Activate();
                    SwitchPage(true);
                };
                var ownedBar = textBar;
                textBar.StopStateChanged += UpdateSidekickStatusPill;
                textBar.Closed += delegate {
                    ownedBar.StopStateChanged -= UpdateSidekickStatusPill;
                    if (ReferenceEquals(textBar,ownedBar)) textBar = null;
                    UpdateSidekickStatusPill();
                    if (sidekickPage != null) sidekickPage.UpdateSuiteSummary();
                };
                textBar.Show();
            }
            else if (!textBar.IsVisible)
            {
                textBar.Show();
            }
            UpdateSidekickStatusPill();
            if (sidekickPage != null) sidekickPage.UpdateSuiteSummary();
        }

        private string SidekickEnableBlockReason()
        {
            if (textBar != null && textBar.StopUnconfirmed) return I18n.T("capsule.stop_unconfirmed");
            if (sidekickRetirement != null || (textBar != null && textBar.StopPending)) return I18n.T("state.stopping");
            return null;
        }

        private Task<bool> sidekickRetirement;
        private async void StopAllSidekickComponents()
        {
            await StopSidekickAsync();
        }

        private async Task<bool> StopSidekickAsync()
        {
            if(sidekickRetirement != null) { try { return await sidekickRetirement; } catch { return false; } }
            var bar = textBar;
            if (previewSubtitle != null)
            {
                try { previewSubtitle.Close(); } catch { }
                previewSubtitle = null;
            }
            if(bar == null) return true;
            var retirement = bar.ForceStopAllAndClose();
            sidekickRetirement = retirement;
            try { return await retirement; }
            catch { return false; }
            finally { sidekickRetirement = null; UpdateSidekickStatusPill(); }
        }

        private void ShowSubtitlePreview(string sample)
        {
            if (sidekickSettings == null || !sidekickSettings.Enabled) return;
            var sub = SubtitleSettings.Read();
            if (textBar != null)
            {
                textBar.ApplySidekickSettings(null, null, null, sub);
                textBar.PreviewSubtitle(sample);
                return;
            }
            if (previewSubtitle == null)
            {
                previewSubtitle = new TextBar(true);
                previewSubtitle.Closed += delegate { previewSubtitle = null; };
                previewSubtitle.Show();
            }
            previewSubtitle.ApplySidekickSettings(null, null, null, sub);
            previewSubtitle.PreviewSubtitle(sample);
        }

        private void UpdateSidekickStatusPill()
        {
            bool on = sidekickSettings != null && sidekickSettings.Enabled;
            bool pending = textBar != null && textBar.StopPending;
            bool uncertain = textBar != null && textBar.StopUnconfirmed;
            Find<TextBlock>("TextBarLabel").Text = I18n.T("sidekick.open_bar");
            SyncMainSidekickToggle();
            Find<TextBlock>("MainSidekickFeedback").Text = uncertain ? I18n.T("capsule.stop_unconfirmed") : pending ? I18n.T("state.stopping") : "";
            ApplySemanticPill(
                Find<Border>("BarSidekickPill"),
                Find<Ellipse>("BarSidekickDot"),
                Find<TextBlock>("BarSidekickValue"),
                I18n.T(uncertain ? "capsule.unknown" : pending ? "state.stopping" : on ? "sidekick.state_on" : "sidekick.state_off"),
                uncertain || pending ? SemanticTone.Warn : on ? SemanticTone.Ok : SemanticTone.Neutral);
        }

        private bool CustomDomainActive
        {
            get { return customDomainConfig != null && customDomainConfig.enabled && !String.IsNullOrEmpty(customDomainConfig.url); }
        }

        private void EvaluateCustomDomainLights(
            bool localRunning,
            out string tunnelText,
            out SemanticTone tunnelTone,
            out string entryText,
            out SemanticTone entryTone,
            out string detailText)
        {
            if (!localRunning)
            {
                tunnelText = I18n.T("state.disconnected");
                tunnelTone = SemanticTone.Neutral;
                entryText = I18n.T("bar.entry_unverified");
                entryTone = SemanticTone.Neutral;
                detailText = "";
                return;
            }
            if (customDomainProbe == null)
            {
                tunnelText = I18n.T("state.checking");
                tunnelTone = SemanticTone.Progress;
                entryText = I18n.T("bar.entry_checking");
                entryTone = SemanticTone.Progress;
                detailText = I18n.T("cd.status_checking");
                return;
            }
            if (customDomainProbe.Ok && customDomainProbe.EntryVerified)
            {
                tunnelText = I18n.T("cd.mode_short");
                tunnelTone = SemanticTone.Ok;
                entryText = I18n.T("bar.entry_verified");
                entryTone = SemanticTone.Ok;
                detailText = customDomainProbe.Reason;
                return;
            }
            if (customDomainProbe.Category == "remote-disabled")
            {
                tunnelText = I18n.T("cd.mode_short");
                tunnelTone = SemanticTone.Ok;
                entryText = I18n.T("cd.short_remote_disabled");
                entryTone = SemanticTone.Warn;
                detailText = customDomainProbe.Reason;
                return;
            }
            tunnelText = CustomDomainSettings.ShortCategoryLabel(customDomainProbe.Category);
            tunnelTone = SemanticTone.Error;
            entryText = I18n.T("cd.entry_failed");
            entryTone = SemanticTone.Error;
            detailText = customDomainProbe.Reason;
        }

        private void RefreshCustomDomainUi()
        {
            bool showCustom = customDomainPanelRequested || CustomDomainActive;
            customDomainPanel.Visibility = showCustom ? Visibility.Visible : Visibility.Collapsed;
            var activeMode = showCustom ? "custom_domain" : (tailscaleExtensionActive ? "tailscale_funnel" : "standard");
            ApplyEntryModeButtonStyle(entryModeStandardButton, activeMode == "standard");
            ApplyEntryModeButtonStyle(entryModeCustomDomainButton, activeMode == "custom_domain");
            ApplyEntryModeButtonStyle(entryModeTailscaleButton, activeMode == "tailscale_funnel");
            if (customDomainProbe != null)
            {
                customDomainStatusText.Text = customDomainProbe.Reason;
                customDomainStatusText.Foreground = customDomainProbe.Ok ? OnlineInk :
                    (customDomainProbe.Category == "remote-disabled" ? AmberInk : ErrorInk);
            }
            else if (customDomainConfig != null && customDomainConfig.migrated_from_env && !String.IsNullOrEmpty(customDomainConfig.migrated_source))
            {
                customDomainStatusText.Text = I18n.F("cd.migrated_notice", customDomainConfig.migrated_source);
                customDomainStatusText.Foreground = OnlineInk;
            }
            else if (CustomDomainActive)
            {
                customDomainStatusText.Text = I18n.F("cd.saved_ready", customDomainConfig.url);
                customDomainStatusText.Foreground = Muted;
            }
            else
            {
                customDomainStatusText.Text = I18n.T("cd.empty_hint");
                customDomainStatusText.Foreground = Muted;
            }
        }

        private void ApplyEntryModeButtonStyle(Button button, bool active)
        {
            if (button == null) return;
            button.Background = DesktopTheme.Brush(active ? "SegActiveBg" : "SegBg");
            button.BorderBrush = DesktopTheme.Brush(active ? "SegActiveLine" : "SegLine");
            button.Foreground = DesktopTheme.Brush(active ? "AccentInk" : "Ink");
        }

        private void SelectPublicEntryMode(string targetMode)
        {
            if (targetMode == "custom_domain")
            {
                customDomainPanelRequested = true;
                if (!String.IsNullOrEmpty(customDomainConfig.url) && !customDomainConfig.enabled)
                {
                    try
                    {
                        customDomainConfig = CustomDomainSettings.Save(new CustomDomainConfig
                        {
                            enabled = true,
                            url = customDomainConfig.url,
                            migrated_from_env = customDomainConfig.migrated_from_env,
                            migrated_source = customDomainConfig.migrated_source
                        });
                        runtime.Recheck();
                        SyncCustomDomainWithHubAsync(true, customDomainConfig.url);
                        ProbeCustomDomainAsync(true);
                    }
                    catch { }
                }
                RefreshCustomDomainUi();
                UpdateSafeOrFullView();
                FitLayout();
                return;
            }

            customDomainPanelRequested = false;
            customDomainProbe = null;
            if (customDomainTimer.IsEnabled)
                customDomainTimer.Stop();
            if (customDomainConfig != null && customDomainConfig.enabled)
            {
                try
                {
                    customDomainConfig = CustomDomainSettings.Save(new CustomDomainConfig
                    {
                        enabled = false,
                        url = customDomainConfig.url ?? "",
                        migrated_from_env = false,
                        migrated_source = ""
                    });
                    runtime.Recheck();
                    SyncCustomDomainWithHubAsync(false, "");
                }
                catch { }
            }
            RefreshCustomDomainUi();
            UpdateSafeOrFullView();
            if ((targetMode == "tailscale_funnel" && !tailscaleExtensionActive) ||
                (targetMode == "standard" && tailscaleExtensionActive))
                ToggleTailscaleExtension(this, new RoutedEventArgs());
            FitLayout();
        }

        private void SaveCustomDomain()
        {
            string normalized;
            string hostHeader;
            string err;
            if (!CustomDomainSettings.TryNormalizeUrl(customDomainUrlBox.Text, out normalized, out hostHeader, out err))
            {
                customDomainStatusText.Text = err;
                customDomainStatusText.Foreground = ErrorInk;
                return;
            }
            try
            {
                customDomainConfig = CustomDomainSettings.Save(new CustomDomainConfig
                {
                    enabled = true,
                    url = normalized,
                    migrated_from_env = false,
                    migrated_source = ""
                });
                customDomainUrlBox.Text = normalized;
                customDomainPanelRequested = true;
                customDomainProbe = null;
                CustomDomainSettings.AppendTunnelLog(runtime.Root, "已保存并启用自有域名入口：" + normalized);
                runtime.Recheck();
                SyncCustomDomainWithHubAsync(true, normalized);
                RefreshCustomDomainUi();
                UpdateSafeOrFullView();
                UpdateAddressControls();
                ProbeCustomDomainAsync(true);
            }
            catch (Exception ex)
            {
                customDomainStatusText.Text = ex.Message;
                customDomainStatusText.Foreground = ErrorInk;
            }
        }

        private void SyncCustomDomainWithHubAsync(bool enabled, string url)
        {
            Task.Run(delegate
            {
                try
                {
                    int port;
                    string token;
                    if (!TryReadHubEndpoint(out port, out token))
                        return;
                    var path = enabled ? "/_hub/admin/custom-domain/configure" : "/_hub/admin/custom-domain/disable";
                    var req = (HttpWebRequest)WebRequest.Create(string.Format("http://127.0.0.1:{0}{1}", port, path));
                    req.Method = "POST";
                    req.Timeout = 4000;
                    req.ReadWriteTimeout = 4000;
                    req.Headers["Authorization"] = "Bearer " + token;
                    req.ContentType = "application/json";
                    var bodyBytes = enabled
                        ? Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(new Dictionary<string, object> { { "url", url }, { "enabled", true } }))
                        : Encoding.UTF8.GetBytes("{}");
                    req.ContentLength = bodyBytes.Length;
                    using (var s = req.GetRequestStream()) s.Write(bodyBytes, 0, bodyBytes.Length);
                    using (var resp = (HttpWebResponse)req.GetResponse()) { }
                }
                catch { }
            });
        }

        private void ProbeCustomDomainAsync(bool manual)
        {
            var targetUrl = manual ? (customDomainUrlBox.Text ?? "").Trim() : (customDomainConfig != null ? customDomainConfig.url : "");
            if (String.IsNullOrEmpty(targetUrl))
                return;
            if (Interlocked.CompareExchange(ref customDomainProbeInProgress, 1, 0) != 0)
                return;
            if (manual)
            {
                customDomainStatusText.Text = I18n.T("cd.status_checking");
                customDomainStatusText.Foreground = PendingInk;
                customDomainTestButton.IsEnabled = false;
            }
            var rootSnapshot = runtime.Root;
            Task.Run(() => CustomDomainSettings.Probe(targetUrl, rootSnapshot)).ContinueWith(task =>
            {
                var result = task.Status == TaskStatus.RanToCompletion
                    ? task.Result
                    : new CustomDomainProbeResult
                    {
                        Ok = false,
                        TunnelConnected = false,
                        EntryVerified = false,
                        Category = "backend-unresponsive",
                        Reason = CustomDomainSettings.Diagnostic("backend-unresponsive"),
                        McpUrl = targetUrl
                    };
                if (window.Dispatcher.HasShutdownStarted || window.Dispatcher.HasShutdownFinished)
                {
                    Interlocked.Exchange(ref customDomainProbeInProgress, 0);
                    return;
                }
                window.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                {
                    Interlocked.Exchange(ref customDomainProbeInProgress, 0);
                    customDomainTestButton.IsEnabled = true;
                    if (closing) return;
                    ApplyCustomDomainProbeResult(result);
                }));
            });
        }

        internal void ApplyCustomDomainProbeResult(CustomDomainProbeResult result)
        {
            customDomainProbe = result;
            RefreshCustomDomainUi();
            UpdateSafeOrFullView();
            UpdateAddressControls();
        }

        private void UpdateSafeOrFullView()
        {
            if (FullAccess) UpdateFullAccessView();
            else UpdateSafeView();
        }

        private void UpdateTopStatusBar(
            bool isFullMode,
            string localText, SemanticTone localTone,
            string tunnelText, SemanticTone tunnelTone,
            string entryText, SemanticTone entryTone)
        {
            ApplySemanticPill(
                Find<Border>("BarModePill"),
                Find<Ellipse>("BarModeDot"),
                Find<TextBlock>("BarModeValue"),
                isFullMode ? I18n.T("mode.full") : I18n.T("mode.safe"),
                isFullMode ? SemanticTone.Warn : SemanticTone.Ok);
            ApplySemanticPill(Find<Border>("BarLocalPill"), Find<Ellipse>("BarLocalDot"), Find<TextBlock>("BarLocalValue"), localText, localTone);
            ApplySemanticPill(Find<Border>("BarTunnelPill"), Find<Ellipse>("BarTunnelDot"), Find<TextBlock>("BarTunnelValue"), tunnelText, tunnelTone);
            ApplySemanticPill(Find<Border>("BarEntryPill"), Find<Ellipse>("BarEntryDot"), Find<TextBlock>("BarEntryValue"), entryText, entryTone);
            Find<Ellipse>("RouteLocalNode").Fill = DesktopTheme.Brush(localTone == SemanticTone.Ok ? "VerifiedSurface" : "Paper");
            Find<Ellipse>("RouteTunnelNode").Fill = DesktopTheme.Brush(tunnelTone == SemanticTone.Ok ? "VerifiedSurface" : "Paper");
            Find<Ellipse>("RouteEntryNode").Fill = DesktopTheme.Brush(entryTone == SemanticTone.Ok ? "VerifiedSurface" : "Paper");
        }

        private void UpdateEntryBadge(string text, SemanticTone tone)
        {
            ApplySemanticPill(addressEntryBadge, addressEntryDot, addressEntryText, text, tone);
            if (tone == SemanticTone.Ok)
                addressEntryBadge.Background = DesktopTheme.Brush("VerifiedSurface");
        }

        private void UpdateRequestCardVisibility(string text)
        {
            if (requestCard == null)
                return;
            var trimmed = (text ?? "").Trim();
            var isEmpty = trimmed.Length == 0 ||
                          trimmed == I18n.T("connector.full_shared") ||
                          trimmed == I18n.T("connector.none") ||
                          trimmed == I18n.T("connector.start_hint");
            requestCard.Visibility = isEmpty ? Visibility.Collapsed : Visibility.Visible;
        }

        private void RenderSwarmAgentRows(List<SwarmAgentRowInfo> agents)
        {
            if (swarmAgentRows == null)
                return;
            swarmAgentRows.Children.Clear();
            var empty = Find<Border>("SwarmEmptyState");
            if (empty != null) empty.Visibility = agents == null || agents.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
            if (agents == null || agents.Count == 0)
                return;

            // Header row for alignment
            var header = new Grid { Margin = new Thickness(6, 0, 6, 4) };
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.4, GridUnitType.Star) });
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(76) });
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.6, GridUnitType.Star) });
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(56) });
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.1, GridUnitType.Star) });
            string[] cols = new string[] {
                I18n.T("coord.col_agent"),
                I18n.T("coord.col_state"),
                I18n.T("coord.col_task"),
                I18n.T("coord.col_progress"),
                I18n.T("coord.col_locks")
            };
            for (int c = 0; c < cols.Length; c++)
            {
                var h = new TextBlock
                {
                    Text = cols[c],
                    FontSize = 12,
                    FontWeight = FontWeights.SemiBold,
                    Foreground = Muted
                };
                Grid.SetColumn(h, c);
                header.Children.Add(h);
            }
            swarmAgentRows.Children.Add(header);

            foreach (var ag in agents)
            {
                var rowBorder = new Border
                {
                    Background = Brushes.Transparent,
                    BorderBrush = TokenBrush("LineToken", Paint.Brush("#E4E4E7")),
                    BorderThickness = new Thickness(0, 0, 0, 1),
                    Padding = new Thickness(0, 8, 0, 8)
                };
                var grid = new Grid();
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.4, GridUnitType.Star) });
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(76) });
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.6, GridUnitType.Star) });
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(56) });
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.1, GridUnitType.Star) });

                var idTb = new TextBlock { Text = ag.AgentId, FontSize = 12, FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New"), Foreground = TokenBrush("TextInkToken", Paint.Brush("#18181B")), TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 6, 0) };
                var stLabel = ag.State == "paused" ? I18n.T("coord.agent_state_paused") : ag.State == "busy" ? I18n.T("coord.agent_state_busy") : I18n.T("coord.agent_state_idle");
                var stTone = ag.State == "paused" ? SemanticTone.Warn : ag.State == "busy" ? SemanticTone.Progress : SemanticTone.Ok;
                var stDot = new Ellipse { Width = 6, Height = 6, Margin = new Thickness(0, 0, 6, 0), VerticalAlignment = VerticalAlignment.Center, Fill = SemanticDotBrush(stTone) };
                var stTb = new TextBlock { Text = stLabel, FontSize = 12, Foreground = SemanticFg(stTone), VerticalAlignment = VerticalAlignment.Center };
                var stHost = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                stHost.Children.Add(stDot);
                stHost.Children.Add(stTb);
                var taskTb = new TextBlock { Text = string.IsNullOrEmpty(ag.TaskTitle) ? "-" : ag.TaskTitle, FontSize = 13, Foreground = Muted, TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 6, 0) };
                var progTb = new TextBlock { Text = string.IsNullOrEmpty(ag.TaskTitle) ? "-" : ag.TaskProgress.ToString(CultureInfo.InvariantCulture) + "%", FontSize = 12, FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New"), Foreground = Muted, VerticalAlignment = VerticalAlignment.Center };
                var lockTb = new TextBlock { Text = string.IsNullOrEmpty(ag.LocksText) ? "-" : ag.LocksText, FontSize = 12, FontFamily = new FontFamily("Cascadia Mono, Consolas, Courier New"), Foreground = Muted, TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center };
                Grid.SetColumn(idTb, 0);
                Grid.SetColumn(stHost, 1);
                Grid.SetColumn(taskTb, 2);
                Grid.SetColumn(progTb, 3);
                Grid.SetColumn(lockTb, 4);
                grid.Children.Add(idTb);
                grid.Children.Add(stHost);
                grid.Children.Add(taskTb);
                grid.Children.Add(progTb);
                grid.Children.Add(lockTb);
                rowBorder.Child = grid;
                swarmAgentRows.Children.Add(rowBorder);
            }
        }

        // ---------------- Full Access Long-Lived Tokens & Remote Switch ----------------

        private double SelectedAutoCloseHours()
        {
            if (remoteAccessHoursCombo != null && remoteAccessHoursCombo.SelectedItem is ComboBoxItem)
            {
                var item = (ComboBoxItem)remoteAccessHoursCombo.SelectedItem;
                double h;
                if (item.Tag != null && double.TryParse(item.Tag.ToString(), out h) && h >= 0)
                    return h;
            }
            return 8.0;
        }

        private void RefreshFullAccessTokensUi(bool ensure)
        {
            if (fullAccessTokensCard == null || closing) return;
            if (tokenStatusRefresh == null)
                tokenStatusRefresh = new LatestReadRefresh<FullAccessTokensSnapshot>(work =>
                    window.Dispatcher.BeginInvoke(DispatcherPriority.Background, work), TimeSpan.FromSeconds(5));
            if (tokenStatusMode != FullAccess)
            {
                tokenStatusMode = FullAccess;
                tokenStatusRefresh.Invalidate();
                tokenStatusKnown = false;
                tokenStatusUnissued = false;
            }
            if (!FullAccess) return;
            if (ensure)
            {
                // Explicit, potentially mutating ensure stays on the original path.
                tokenStatusRefresh.Invalidate();
                try { var observed = Stopwatch.GetTimestamp(); ApplyTokensSnapshot(FullAccessTokenClient.EnsureAndLoadStatus(true), observed); }
                catch (Exception) { RenderUnknownTokens(); RefreshFullAccessTokensUi(false); }
                return;
            }
            if (!TokenStatusFresh() && !(tokenStatusUnissued && Stopwatch.GetTimestamp() - tokenStatusLastApplied <= 5 * Stopwatch.Frequency))
                RenderUnknownTokens();
            tokenStatusRefresh.Refresh(() => FullAccessTokenClient.EnsureAndLoadStatus(false),
                snapshot => { if (FullAccess && !closing) ApplyTokensSnapshot(snapshot, tokenStatusRefresh.LastObservation); },
                () => { if (FullAccess && !closing) RenderUnknownTokens(); });
        }

        private bool oauthClientsBusy;

        partial void OnAuthorizationRouteEntered()
        {
            RefreshOAuthClientsUi();
        }

        private void InitializeOAuthClientsUi()
        {
            var refreshBtn = Find<Button>("OAuthClientsRefreshButton");
            if (refreshBtn != null)
                refreshBtn.Click += delegate { RefreshOAuthClientsUi(); };
            TranslateOAuthClientsUi();
        }

        private void TranslateOAuthClientsUi()
        {
            var title = Find<TextBlock>("OAuthClientsTitle");
            if (title != null) title.Text = I18n.T("oauth_clients.title");
            var hint = Find<TextBlock>("OAuthClientsHint");
            if (hint != null) hint.Text = I18n.T("oauth_clients.hint");
            var refresh = Find<TextBlock>("OAuthClientsRefreshLabel");
            if (refresh != null) refresh.Text = I18n.T("oauth_clients.refresh");
            var empty = Find<TextBlock>("OAuthClientsEmpty");
            if (empty != null) empty.Text = I18n.T("oauth_clients.empty");
        }

        private void ShowOAuthClientsFeedback(string message, SemanticTone tone)
        {
            var tb = Find<TextBlock>("OAuthClientsFeedback");
            if (tb == null) return;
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

        private static Dictionary<string, object> OAuthClientsAdminRequest(string method, string routePath, Dictionary<string, object> body)
        {
            int port;
            string token;
            if (!TryReadHubEndpoint(out port, out token) || port > 65535) return null;
            var request = (HttpWebRequest)WebRequest.Create(string.Format(CultureInfo.InvariantCulture,
                "http://127.0.0.1:{0}{1}", port, routePath));
            request.Method = method;
            request.Proxy = null;
            request.AllowAutoRedirect = false;
            request.Timeout = 2500;
            request.ReadWriteTimeout = 2500;
            request.Headers["Authorization"] = "Bearer " + token;
            request.Accept = "application/json";
            if (body != null)
            {
                var payload = Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(body));
                request.ContentType = "application/json; charset=utf-8";
                request.ContentLength = payload.Length;
                using (var stream = request.GetRequestStream()) stream.Write(payload, 0, payload.Length);
            }
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var stream = response.GetResponseStream())
            {
                if (stream == null) return null;
                using (var reader = new System.IO.StreamReader(stream, Encoding.UTF8))
                    return new JavaScriptSerializer().DeserializeObject(reader.ReadToEnd()) as Dictionary<string, object>;
            }
        }

        private async void RefreshOAuthClientsUi()
        {
            if (closing || oauthClientsBusy) return;
            oauthClientsBusy = true;
            var rowsPanel = Find<StackPanel>("OAuthClientsRows");
            var emptyText = Find<TextBlock>("OAuthClientsEmpty");
            try
            {
                var data = await Task.Run(delegate
                {
                    try { return OAuthClientsAdminRequest("GET", "/_hub/admin/oauth/clients", null); }
                    catch { return null; }
                });
                if (closing || rowsPanel == null || emptyText == null) return;
                if (data == null || !JsonBool(data, "ok"))
                {
                    rowsPanel.Children.Clear();
                    emptyText.Text = I18n.T("oauth_clients.unavailable");
                    emptyText.Visibility = Visibility.Visible;
                    return;
                }
                RenderOAuthClients(data);
            }
            finally { oauthClientsBusy = false; }
        }

        private void RenderOAuthClients(Dictionary<string, object> data)
        {
            var rowsPanel = Find<StackPanel>("OAuthClientsRows");
            var emptyText = Find<TextBlock>("OAuthClientsEmpty");
            if (rowsPanel == null || emptyText == null) return;
            rowsPanel.Children.Clear();
            object arrObj;
            var items = data != null && data.TryGetValue("clients", out arrObj) ? arrObj as object[] : null;
            if (items == null || items.Length == 0)
            {
                emptyText.Text = I18n.T("oauth_clients.empty");
                emptyText.Visibility = Visibility.Visible;
                return;
            }
            emptyText.Visibility = Visibility.Collapsed;
            foreach (var obj in items)
            {
                var item = obj as Dictionary<string, object>;
                if (item == null) continue;
                string cid = JsonString(item, "client_id") ?? "";
                string cname = JsonString(item, "client_name") ?? cid;
                bool active = JsonBool(item, "has_active_session");
                long atCount = JsonLong(item, "active_access_tokens");
                long rtCount = JsonLong(item, "active_refresh_tokens");
                long ts = JsonLong(item, "last_used_at");
                if (ts <= 0) ts = JsonLong(item, "authorized_at");
                if (ts <= 0) ts = JsonLong(item, "registered_at");
                string shortId = cid.Length > 28 ? cid.Substring(0, 14) + "…" + cid.Substring(cid.Length - 10) : cid;
                string timeText = ts > 0
                    ? DateTimeOffset.FromUnixTimeSeconds(ts).ToLocalTime().ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture)
                    : "—";

                var row = new Border
                {
                    Style = window.TryFindResource("TableRow") as Style,
                    Margin = new Thickness(0, 0, 0, 6)
                };
                var grid = new Grid();
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                var info = new StackPanel { Margin = new Thickness(0, 0, 10, 0) };
                var titleRow = new WrapPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                titleRow.Children.Add(new TextBlock
                {
                    Text = cname,
                    FontSize = 13,
                    FontWeight = FontWeights.SemiBold,
                    Foreground = window.TryFindResource("Ink") as Brush ?? Brushes.White,
                    TextWrapping = TextWrapping.Wrap
                });
                titleRow.Children.Add(new TextBlock
                {
                    Text = I18n.T(active ? "oauth_clients.state_active" : "oauth_clients.state_pending"),
                    FontSize = 11,
                    Margin = new Thickness(8, 0, 0, 0),
                    Foreground = SemanticFg(active ? SemanticTone.Ok : SemanticTone.Neutral),
                    VerticalAlignment = VerticalAlignment.Center
                });
                info.Children.Add(titleRow);
                info.Children.Add(new TextBlock
                {
                    Text = shortId,
                    FontFamily = window.TryFindResource("MonoFamily") as FontFamily ?? new FontFamily("Consolas"),
                    FontSize = 11,
                    Foreground = Muted,
                    Margin = new Thickness(0, 2, 0, 0)
                });
                info.Children.Add(new TextBlock
                {
                    Text = I18n.F("oauth_clients.meta_fmt", (atCount + rtCount).ToString(CultureInfo.InvariantCulture), timeText),
                    FontSize = 11,
                    Foreground = Muted,
                    Margin = new Thickness(0, 2, 0, 0),
                    TextWrapping = TextWrapping.Wrap
                });
                Grid.SetColumn(info, 0);
                grid.Children.Add(info);

                var revokeBtn = new Button
                {
                    Style = window.TryFindResource("DangerButton") as Style,
                    VerticalAlignment = VerticalAlignment.Center,
                    MinHeight = 30,
                    Padding = new Thickness(12, 3, 12, 3),
                    Content = I18n.T("oauth_clients.revoke")
                };
                string capId = cid;
                string capName = cname;
                revokeBtn.Click += delegate { HandleOAuthClientRevoke(capId, capName); };
                Grid.SetColumn(revokeBtn, 1);
                grid.Children.Add(revokeBtn);

                row.Child = grid;
                rowsPanel.Children.Add(row);
            }
        }

        private async void HandleOAuthClientRevoke(string clientId, string clientName)
        {
            if (closing || string.IsNullOrEmpty(clientId)) return;
            var ans = MessageBox.Show(
                window,
                I18n.F("oauth_clients.revoke_confirm_body", clientName),
                I18n.T("oauth_clients.revoke_confirm_title"),
                MessageBoxButton.YesNo,
                MessageBoxImage.Warning,
                MessageBoxResult.No);
            if (ans != MessageBoxResult.Yes || closing) return;
            var res = await Task.Run(delegate
            {
                try
                {
                    return OAuthClientsAdminRequest("POST", "/_hub/admin/oauth/clients/revoke",
                        new Dictionary<string, object> { { "client_id", clientId } });
                }
                catch { return null; }
            });
            if (closing) return;
            if (res != null && JsonBool(res, "ok"))
                ShowOAuthClientsFeedback(I18n.F("oauth_clients.revoked_ok", clientName), SemanticTone.Ok);
            else
                ShowOAuthClientsFeedback(I18n.T("oauth_clients.revoke_failed"), SemanticTone.Error);
            RefreshOAuthClientsUi();
        }

        private bool TokenStatusFresh()
        {
            return tokenStatusKnown && Stopwatch.GetTimestamp() - tokenStatusLastApplied <= 5 * Stopwatch.Frequency;
        }

        private void RenderUnknownTokens(bool allowRevoke = true)
        {
            tokenStatusKnown = false;
            tokenStatusUnissued = false;
            suppressRemoteSwitchEvents = true;
            try
            {
                remoteAccessSwitchToggle.IsChecked = null;
                remoteAccessSwitchToggle.IsEnabled = false;
                remoteAccessHoursCombo.IsEnabled = false;
                SetTokenActionButtons(false, false, false, false, allowRevoke);
                remoteAccessStatusText.Text = I18n.T(tokenRecoveryRequired ? "tokens.storage_recovery_required" : "tokens.status_unknown");
                remoteAccessStatusText.Foreground = SemanticFg(SemanticTone.Warn);
                ApplySemanticPill(localTokenBadge, localTokenDot, localTokenBadgeText, I18n.T("tokens.status_unknown"), SemanticTone.Warn);
                ApplySemanticPill(tunnelTokenBadge, tunnelTokenDot, tunnelTokenBadgeText, I18n.T("tokens.status_unknown"), SemanticTone.Warn);
                localTokenPreview.Text = tunnelTokenPreview.Text = "—";
                localTokenAudit.Text = tunnelTokenAudit.Text = "—";
            }
            finally { suppressRemoteSwitchEvents = false; }
        }

        private void SetTokenActionButtons(bool known, bool localActive, bool tunnelActive, bool allowRotate, bool allowRevoke)
        {
            localTokenCopyButton.IsEnabled = known && localActive;
            tunnelTokenCopyButton.IsEnabled = known && tunnelActive;
            localTokenRotateButton.IsEnabled = tunnelTokenRotateButton.IsEnabled = known && allowRotate;
            localTokenRevokeButton.IsEnabled = allowRevoke && (!known || localActive);
            tunnelTokenRevokeButton.IsEnabled = allowRevoke && (!known || tunnelActive);
        }

        private void ApplyTokensSnapshot(FullAccessTokensSnapshot snap, long observed)
        {
            if (snap != null && snap.CredentialRecoveryRequired)
            { tokenRecoveryRequired = true; RenderUnknownTokens(); return; }
            if (snap == null || Stopwatch.GetTimestamp() - observed > 5 * Stopwatch.Frequency) { RenderUnknownTokens(); return; }
            if (snap.CredentialsUnissued)
            {
                tokenRecoveryRequired = false;
                RenderUnknownTokens(false);
                tokenStatusUnissued = true;
                tokenStatusLastApplied = observed;
                remoteAccessStatusText.Text = I18n.T("tokens.storage_unissued");
                ApplySemanticPill(localTokenBadge, localTokenDot, localTokenBadgeText, I18n.T("tokens.storage_unissued"), SemanticTone.Neutral);
                ApplySemanticPill(tunnelTokenBadge, tunnelTokenDot, tunnelTokenBadgeText, I18n.T("tokens.storage_unissued"), SemanticTone.Neutral);
                return;
            }
            tokenStatusKnown = false;
            tokenStatusUnissued = false;
            suppressRemoteSwitchEvents = true;
            try
            {
                remoteAccessSwitchToggle.IsChecked = snap.RemoteEnabled && snap.RemoteAllowed;
                remoteAccessSwitchToggle.IsEnabled = true;
                remoteAccessHoursCombo.IsEnabled = true;
                foreach (var entry in remoteAccessHoursCombo.Items)
                {
                    var option = entry as ComboBoxItem;
                    double value;
                    if (option != null && option.Tag != null && double.TryParse(option.Tag.ToString(), out value) && value == snap.AutoCloseHours)
                    { remoteAccessHoursCombo.SelectedItem = option; break; }
                }
                if (snap.RemoteEnabled && snap.RemoteAllowed && snap.RemotePermanent)
                {
                    remoteAccessStatusText.Text = I18n.T("tokens.remote_permanent_status");
                    remoteAccessStatusText.Foreground = SemanticFg(SemanticTone.Warn);
                }
                else if (snap.RemoteEnabled && snap.RemoteAllowed)
                {
                    int mins = Math.Max(1, snap.RemoteRemainingSeconds / 60);
                    int hrs = mins / 60;
                    int remM = mins % 60;
                    string leftText = hrs > 0 ? (hrs + "h " + remM + "m") : (mins + "m");
                    remoteAccessStatusText.Text = I18n.F("tokens.remote_on_status", leftText);
                    remoteAccessStatusText.Foreground = SemanticFg(SemanticTone.Ok);
                }
                else if (string.Equals(snap.RemoteReason, "remote_access_expired", StringComparison.Ordinal))
                {
                    remoteAccessStatusText.Text = I18n.T("tokens.remote_expired_status");
                    remoteAccessStatusText.Foreground = SemanticFg(SemanticTone.Warn);
                }
                else
                {
                    remoteAccessStatusText.Text = I18n.T("tokens.remote_off_status");
                    remoteAccessStatusText.Foreground = Muted;
                }
                RenderScopedTokenRow(snap.LocalHttp, localTokenBadge, localTokenDot, localTokenBadgeText, localTokenPreview, localTokenAudit);
                RenderScopedTokenRow(snap.PublicTunnel, tunnelTokenBadge, tunnelTokenDot, tunnelTokenBadgeText, tunnelTokenPreview, tunnelTokenAudit);
                tokenRecoveryRequired = false;
                SetTokenActionButtons(true, snap.LocalHttp.Active, snap.PublicTunnel.Active, true, true);
                tokenRemoteGeneration = snap.RemoteGeneration;
                tokenRemoteAllowed = snap.RemoteAllowed;
                tokenStatusLastApplied = observed; tokenStatusKnown = true;
            }
            finally
            {
                suppressRemoteSwitchEvents = false;
            }
        }

        private void RenderScopedTokenRow(ScopedTokenInfo info, Border badge, Ellipse dot, TextBlock badgeText, TextBlock preview, TextBlock audit)
        {
            if (info != null && info.Active)
            {
                ApplySemanticPill(badge, dot, badgeText, I18n.T("tokens.state_active"), SemanticTone.Ok);
                preview.Text = string.IsNullOrEmpty(info.Preview) ? "••••" : info.Preview;
            }
            else
            {
                ApplySemanticPill(badge, dot, badgeText, I18n.T("tokens.state_revoked"), SemanticTone.Error);
                preview.Text = "—";
            }
            if (info != null && info.LastUsedAt.HasValue)
            {
                var dt = DateTimeOffset.FromUnixTimeSeconds((long)info.LastUsedAt.Value).ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss");
                string src = string.IsNullOrEmpty(info.LastSource) ? "-" : info.LastSource;
                string tool = string.IsNullOrEmpty(info.LastTool) ? "-" : info.LastTool;
                audit.Text = I18n.F("tokens.audit_used", dt, src, tool);
            }
            else
            {
                audit.Text = I18n.T("tokens.audit_unused");
            }
        }

        private void HandleRemoteSwitchToggle(bool enable, bool explicitClose = false)
        {
            if (closing || !FullAccess || suppressRemoteSwitchEvents)
                return;
            if (!TokenStatusFresh() && !explicitClose)
            {
                // An ambiguous/stale switch cannot mutate either direction; explicit close remains available.
                RenderUnknownTokens();
                RefreshFullAccessTokensUi(false);
                ShowRemoteFeedback(I18n.T("settings.reconfirm"), SemanticTone.Warn);
                return;
            }
            double hours = SelectedAutoCloseHours();
            var generation = tokenStatusRefresh.Generation;
            var remoteGeneration = tokenRemoteGeneration;
            var remoteAllowed = tokenRemoteAllowed;
            if (enable)
            {
                var ans = MessageBox.Show(
                    window,
                    hours == 0 ? I18n.T("tokens.confirm_permanent") : I18n.F("tokens.confirm_remote_on", hours.ToString("0.#")),
                    I18n.T("tokens.confirm_remote_title"),
                    MessageBoxButton.YesNo,
                    MessageBoxImage.Warning,
                    MessageBoxResult.No);
                if (ans != MessageBoxResult.Yes)
                {
                    RenderUnknownTokens();
                    RefreshFullAccessTokensUi(false);
                    return;
                }
            }
            try
            {
                if (closing || !FullAccess || tokenStatusRefresh.Generation != generation ||
                    (enable && (!TokenStatusFresh() || remoteAllowed != tokenRemoteAllowed || !String.Equals(remoteGeneration, tokenRemoteGeneration, StringComparison.Ordinal))))
                {
                    RenderUnknownTokens(); RefreshFullAccessTokensUi(false); ShowRemoteFeedback(I18n.T("settings.reconfirm"), SemanticTone.Warn); return;
                }
                if (tokenStatusRefresh != null) tokenStatusRefresh.Invalidate();
                var observed = Stopwatch.GetTimestamp();
                var snap = FullAccessTokenClient.SetRemoteSwitchCas(enable, hours, enable && hours == 0, remoteGeneration, remoteAllowed);
                ApplyTokensSnapshot(snap, observed);
                if (snap == null || snap.CredentialRecoveryRequired || snap.CredentialsUnissued ||
                    snap.RemoteEnabled != enable || snap.RemoteAllowed != enable ||
                    (enable && (snap.RemotePermanent != (hours == 0) || snap.AutoCloseHours != hours)))
                {
                    RefreshFullAccessTokensUi(false);
                    ShowRemoteFeedback(I18n.T("connector.tool_unknown"), SemanticTone.Warn);
                    return;
                }
                ShowRemoteFeedback(enable ? (hours == 0 ? I18n.T("tokens.remote_permanent_status") : I18n.F("tokens.remote_enabled_msg", hours.ToString("0.#"))) : I18n.T("tokens.remote_disabled_msg"),
                    enable ? (hours == 0 ? SemanticTone.Warn : SemanticTone.Ok) : SemanticTone.Neutral);
            }
            catch (FullAccessTokenClient.RemoteSwitchConflictException)
            {
                RenderUnknownTokens(); RefreshFullAccessTokensUi(false);
                ShowRemoteFeedback(I18n.T("settings.reconfirm"), SemanticTone.Warn);
            }
            catch (Exception)
            {
                RenderUnknownTokens();
                RefreshFullAccessTokensUi(false);
                ShowRemoteFeedback(I18n.T("connector.tool_unknown"), SemanticTone.Error);
            }
        }

        private void HandleTokenCopy(string scope)
        {
            if (closing || !FullAccess || !TokenStatusFresh()) return;
            string tok = FullAccessTokenClient.GetActiveToken(scope);
            if (string.IsNullOrEmpty(tok))
            {
                RenderUnknownTokens();
                RefreshFullAccessTokensUi(false);
                ShowTokensFeedback(I18n.T("tokens.status_unknown"), SemanticTone.Error);
                return;
            }
            try
            {
                SetPrivateClipboardText(tok);
                ShowTokensFeedback(I18n.T("tokens.copied"), SemanticTone.Ok);
            }
            catch (Exception ex)
            {
                ShowTokensFeedback(ex.Message, SemanticTone.Error);
            }
        }

        private void HandleTokenRotate(string scope)
        {
            if (closing || !FullAccess || !TokenStatusFresh()) return;
            var generation = tokenStatusRefresh.Generation;
            string label = scope == "local_http" ? I18n.T("tokens.local_title") : I18n.T("tokens.tunnel_title");
            var ans = MessageBox.Show(
                window,
                I18n.F("tokens.confirm_rotate", label),
                I18n.T("tokens.rotate"),
                MessageBoxButton.YesNo,
                MessageBoxImage.Question,
                MessageBoxResult.No);
            if (ans != MessageBoxResult.Yes || closing || !FullAccess) return;
            if (tokenStatusRefresh.Generation != generation || !TokenStatusFresh())
            {
                ShowTokensFeedback(I18n.T("settings.reconfirm"), SemanticTone.Warn);
                RefreshFullAccessTokensUi(false);
                return;
            }

            FullAccessTokensSnapshot rotationSnapshot;
            double requested = (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
            string confirmedToken;
            try
            {
                if (tokenStatusRefresh != null) tokenStatusRefresh.Invalidate();
                var observed = Stopwatch.GetTimestamp();
                rotationSnapshot = FullAccessTokenClient.Rotate(scope);
                confirmedToken = FullAccessTokenClient.ReadConfirmedRotationToken(rotationSnapshot, scope, requested);
                if (String.IsNullOrEmpty(confirmedToken))
                {
                    RenderUnknownTokens();
                    RefreshFullAccessTokensUi(false);
                    ShowTokensFeedback(I18n.T("connector.tool_unknown"), SemanticTone.Warn);
                    return;
                }
                ApplyTokensSnapshot(rotationSnapshot, observed);
            }
            catch (Exception)
            {
                // A sent request may have completed despite a timeout. Refresh only; never retry it.
                RenderUnknownTokens();
                RefreshFullAccessTokensUi(false);
                ShowTokensFeedback(I18n.T("connector.tool_unknown"), SemanticTone.Error);
                return;
            }
            ShowTokensFeedback(I18n.F("tokens.rotated_msg", label), SemanticTone.Ok);

            if (scope == "local_http")
            {
                RefreshLocalAgents(true);
                var httpAgents = new List<LocalAgentDescriptor>();
                foreach (var ag in detectedAgents)
                {
                    LocalAgentConnector.RefreshAgentConfigState(ag);
                    if ((ag.State == LocalAgentConfigState.ConfiguredUnverified || ag.State == LocalAgentConfigState.Connected) &&
                        ag.DetectedTransport == LocalAgentTransport.LocalHttp)
                    {
                        httpAgents.Add(ag);
                    }
                }
                if (httpAgents.Count > 0)
                {
                    var names = new List<string>();
                    foreach (var ag in httpAgents) names.Add(ag.DisplayLabel);
                    var syncAns = MessageBox.Show(
                        window,
                        I18n.F("agent.sync_prompt_body", string.Join("、", names.ToArray())),
                        I18n.T("agent.sync_prompt_title"),
                        MessageBoxButton.YesNo,
                        MessageBoxImage.Question,
                        MessageBoxResult.Yes);
                    if (syncAns == MessageBoxResult.Yes)
                    {
                        string newTok = FullAccessTokenClient.ReadConfirmedRotationToken(rotationSnapshot, scope, requested);
                        if (string.IsNullOrEmpty(newTok) || !String.Equals(confirmedToken, newTok, StringComparison.Ordinal))
                        {
                            ShowLocalAgentFeedback(I18n.T("tokens.status_unknown"), SemanticTone.Warn);
                            return;
                        }
                        foreach (var ag in httpAgents) LocalAgentConnector.ClearPersistedVerification(ag.Id);
                        var results = LocalAgentConnector.SyncHttpAgentsAfterRotation(
                            newTok, LocalAgentConnector.DefaultHttpUrl, LocalAgentConnector.DefaultBackupDir());
                        RenderLocalAgentRows();
                        ShowLocalAgentFeedback(I18n.F("agent.sync_done", string.Join("；", results.ToArray())), SemanticTone.Ok);
                    }
                }
            }
        }

        private void HandleTokenRevoke(string scope)
        {
            if (closing || !FullAccess || (scope != "local_http" && scope != "public_tunnel")) return;
            var revokeButton = scope == "local_http" ? localTokenRevokeButton : tunnelTokenRevokeButton;
            if (!revokeButton.IsEnabled) return;
            var generation = tokenStatusRefresh.Generation;
            string label = scope == "local_http" ? I18n.T("tokens.local_title") : I18n.T("tokens.tunnel_title");
            var ans = MessageBox.Show(
                window,
                I18n.F("tokens.confirm_revoke", label),
                I18n.T("tokens.revoke"),
                MessageBoxButton.YesNo,
                MessageBoxImage.Warning,
                MessageBoxResult.No);
            if (ans != MessageBoxResult.Yes || closing || !FullAccess || tokenStatusRefresh.Generation != generation)
                return;

            try
            {
                if (tokenStatusRefresh != null) tokenStatusRefresh.Invalidate();
                var observed = Stopwatch.GetTimestamp();
                double requested = (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
                var snap = FullAccessTokenClient.Revoke(scope);
                ApplyTokensSnapshot(snap, observed);
                if (!FullAccessTokenClient.RevocationConfirmed(snap, scope, requested))
                {
                    // A recovery snapshot intentionally hides scopes. Never
                    // claim revocation or run agent cleanup without proof.
                    RefreshFullAccessTokensUi(false);
                    ShowTokensFeedback(I18n.T("tokens.revoke_unconfirmed"), SemanticTone.Warn);
                    return;
                }
            }
            catch (Exception)
            {
                RenderUnknownTokens();
                RefreshFullAccessTokensUi(false);
                ShowTokensFeedback(I18n.T("connector.tool_unknown"), SemanticTone.Error);
                return;
            }
            ShowTokensFeedback(I18n.F("tokens.revoked_msg", label), SemanticTone.Warn);

            if (scope == "local_http")
            {
                RefreshLocalAgents(true);
                foreach (var ag in detectedAgents) LocalAgentConnector.ClearPersistedVerification(ag.Id);
                var results = LocalAgentConnector.CleanupHttpAgentsAfterRevocation(
                    LocalAgentConnector.DefaultBackupDir());
                RenderLocalAgentRows();
                if (results.Count > 0)
                    ShowLocalAgentFeedback(I18n.F("agent.revoke_cleaned", string.Join("；", results.ToArray())), SemanticTone.Warn);
            }
        }

        private void ShowRemoteFeedback(string message, SemanticTone tone)
        {
            if (remoteFeedback == null) return;
            remoteFeedback.Text = message ?? "";
            remoteFeedback.Foreground = SemanticFg(tone);
            remoteFeedback.Visibility = string.IsNullOrEmpty(message) ? Visibility.Collapsed : Visibility.Visible;
            Notify(remoteFeedback);
        }

        private void ShowTokensFeedback(string message, SemanticTone tone)
        {
            if (tokensFeedback == null) return;
            tokensFeedback.Text = message ?? "";
            tokensFeedback.Foreground = SemanticFg(tone);
            tokensFeedback.Visibility = string.IsNullOrEmpty(message) ? Visibility.Collapsed : Visibility.Visible;
            Notify(tokensFeedback);
        }

        // ---------------- Local Agent Connection Card ----------------

        private void SetAgentTransport(LocalAgentTransport transport)
        {
            selectedAgentTransport = transport;
            UpdateAgentTransportUi();
            RenderLocalAgentRows();
        }

        private void UpdateAgentTransportUi()
        {
            bool isHttp = selectedAgentTransport == LocalAgentTransport.LocalHttp;
            foreach (var button in new[] { agentTransportStdioButton, agentTransportHttpButton })
            {
                if (button == null) continue;
                bool selected = (button == agentTransportHttpButton) == isHttp;
                button.SetResourceReference(Control.BackgroundProperty, selected ? "Accent" : "Inset");
                button.SetResourceReference(Control.ForegroundProperty, selected ? "AccentInk" : "Muted");
                button.SetResourceReference(Control.BorderBrushProperty, selected ? "Accent" : "Inset");
            }
            var noteTb = Find<TextBlock>("LocalAgentTransportNote");
            if (noteTb != null)
                noteTb.Text = isHttp ? I18n.T("agent.note_http") : I18n.T("agent.note_stdio");
        }

        private string ReadAgentHttpToken(bool ensure)
        {
            try
            {
                if (ensure) FullAccessTokenClient.EnsureAndLoadStatus();
                var token = FullAccessTokenClient.GetActiveToken("local_http");
                if (string.IsNullOrEmpty(token))
                    ShowAgentHttpTokenUnavailable();
                return token;
            }
            catch (Exception)
            {
                // Never let malformed credentials escape the Dispatcher event.
                // Never disclose raw exception details or retry a write.
                ShowAgentHttpTokenUnavailable();
                return null;
            }
        }

        private void ShowAgentHttpTokenUnavailable()
        {
            var key = "tokens.status_unknown";
            try
            {
                var snapshot = FullAccessTokenClient.EnsureAndLoadStatus(false);
                if (snapshot.CredentialRecoveryRequired) key = "tokens.storage_recovery_required";
                else if (snapshot.CredentialsUnissued) key = "tokens.storage_unissued";
                else if (!snapshot.LocalHttp.Active) key = "agent.http_token_missing";
            }
            catch (Exception) { }
            ShowLocalAgentFeedback(I18n.T(key), SemanticTone.Error);
            if (FullAccess && !closing)
            {
                if (tokenStatusRefresh != null) tokenStatusRefresh.Invalidate();
                RenderUnknownTokens();
                RefreshFullAccessTokensUi(false);
            }
        }

        private void CopyDoubaoConnection()
        {
            try
            {
                string token = ReadAgentHttpToken(true);
                if (string.IsNullOrEmpty(token))
                {
                    return;
                }
                SetPrivateClipboardText(LocalAgentConnector.DefaultHttpUrl + "\r\nAuthorization: Bearer " + token);
                ShowLocalAgentFeedback(I18n.T("agent.doubao_copied"), SemanticTone.Ok);
            }
            catch (Exception) { ShowLocalAgentFeedback(I18n.T("tokens.status_unknown"), SemanticTone.Error); }
        }

        private void HandleLocalAgentWarmupChanged()
        {
            if (closing || window.Dispatcher.HasShutdownStarted || window.Dispatcher.HasShutdownFinished) return;
            if (!window.Dispatcher.CheckAccess())
            {
                window.Dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(UpdateLocalAgentWarmupUi));
                return;
            }
            UpdateLocalAgentWarmupUi();
        }

        private void UpdateLocalAgentWarmupUi()
        {
            if (window == null || localAgentFeedback == null) return;
            var status = Find<TextBlock>("LocalAgentWarmupStatus");
            if (status == null) return;
            LocalAgentWarmupState current = LocalAgentWarmup.State;
            if (current == LocalAgentWarmupState.Preparing)
            {
                status.Text = I18n.T("agent.warmup_preparing");
                status.Foreground = Muted;
                status.Visibility = Visibility.Visible;
            }
            else if (current == LocalAgentWarmupState.Failed)
            {
                status.Text = I18n.F("agent.warmup_failed", LocalAgentWarmup.Detail);
                status.Foreground = ErrorInk;
                status.Visibility = Visibility.Visible;
            }
            else
            {
                status.Visibility = Visibility.Collapsed;
                status.Text = "";
                if (current == LocalAgentWarmupState.Ready &&
                    string.Equals(localAgentFeedback.Text, I18n.T("agent.warmup_wait"), StringComparison.Ordinal))
                {
                    ShowLocalAgentFeedback(I18n.T("agent.warmup_ready"), SemanticTone.Ok);
                }
            }
        }

        private void RefreshLocalAgents(bool rescan)
        {
            if (rescan) detectedAgents = LocalAgentConnector.DetectInstalledAgents();
            RenderLocalAgentRows();
        }

        private readonly HashSet<string> expandedAgentRows = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        private void AddProfileEditor(StackPanel details, LocalAgentDescriptor agent)
        {
            if (!agent.IsProfileBound)
            {
                details.Children.Add(new TextBlock { Text = I18n.T("agent.profile_mismatch"),
                    TextWrapping = TextWrapping.Wrap, Foreground = Muted });
                return;
            }
            var editor = new Grid { Margin = new Thickness(0, 12, 0, 8) };
            editor.ColumnDefinitions.Add(new ColumnDefinition());
            editor.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var name = new TextBox { Text = agent.DisplayLabel, MaxLength = 64, MinHeight = 32,
                Padding = new Thickness(10, 5, 10, 5), VerticalContentAlignment = VerticalAlignment.Center };
            name.SetResourceReference(Control.ForegroundProperty, "Ink");
            name.SetResourceReference(Control.BackgroundProperty, "Inset");
            name.SetResourceReference(Control.BorderBrushProperty, "LineStrong");
            AutomationProperties.SetName(name, I18n.T("agent.rename"));
            var save = new Button { Style = (Style)window.FindResource("SmallActionButton"),
                Content = I18n.T("agent.rename"), Margin = new Thickness(8, 0, 0, 0) };
            save.Click += delegate
            {
                if (closing || !detectedAgents.Contains(agent)) return;
                var result = LocalAgentConnector.RenameAgentInstance(agent, name.Text);
                if (!result.Ok) { ShowLocalAgentFeedback(result.Message, SemanticTone.Error); return; }
                try { LocalAgentConnector.SaveInstanceBindingSnapshot(detectedAgents); } catch { }
                ShowLocalAgentFeedback(I18n.F("agent.renamed", agent.DisplayLabel), SemanticTone.Ok);
                RenderLocalAgentRows();
                if (unifiedInstancesMounted) RenderUnifiedInstancesPage(true);
            };
            Grid.SetColumn(save, 1);
            editor.Children.Add(name);
            editor.Children.Add(save);
            details.Children.Add(editor);
        }

        private void RenderLocalAgentRows()
        {
            if (localAgentRows == null)
                return;
            suppressAgentToggleEvents = true;
            try
            {
                localAgentRows.Children.Clear();
                if (detectedAgents == null || detectedAgents.Count == 0)
                {
                    localAgentEmptyText.Visibility = Visibility.Visible;
                    return;
                }
                localAgentEmptyText.Visibility = Visibility.Collapsed;
                var miSeenKinds = new HashSet<LocalAgentKind>();
                ApplyMultiInterfaceAgentLabels();

                foreach (var ag in detectedAgents)
                {
                    var agentRef = ag;
                    AddMultiInterfaceGroupHeader(localAgentRows, detectedAgents, agentRef.Kind, miSeenKinds);
                    var rowBorder = new Border { BorderThickness = new Thickness(0, 1, 0, 0) };
                    rowBorder.SetResourceReference(Border.BorderBrushProperty, "Line");
                    rowBorder.SetResourceReference(Border.PaddingProperty, "CompactCardPadding");
                    var grid = new Grid();
                    grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                    grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                    grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                    grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
                    grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
                    var nameTb = new TextBlock { Text = agentRef.DisplayLabel, FontSize = 14,
                        TextWrapping = TextWrapping.Wrap, FontWeight = FontWeights.SemiBold };
                    nameTb.SetResourceReference(TextBlock.ForegroundProperty, "Ink");
                    var heading = new StackPanel();
                    heading.Children.Add(nameTb);
                    bool isInstanceAware = agentRef.AgentProfile != null || agentRef.Profile != null;
                    if (isInstanceAware)
                    {
                        var running = new TextBlock { Text = I18n.T(!agentRef.ProcessStateKnown ? "mac.status.unknown" : agentRef.IsRunning ? "agent.running" : "agent.not_running"),
                            Margin = new Thickness(0, 3, 0, 0), FontSize = 12 };
                        running.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                        heading.Children.Add(running);
                    }
                    var details = new StackPanel { Margin = new Thickness(24, 8, 0, 4) };
                    var disclosure = new Expander { Header = heading, IsExpanded = expandedAgentRows.Contains(agentRef.Id),
                        VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 10, 0) };
                    AutomationProperties.SetName(disclosure, agentRef.DisplayLabel + " " + I18n.T("agent.connection_details"));
                    // Keep long paths out of the narrow header column.
                    details.Visibility = disclosure.IsExpanded ? Visibility.Visible : Visibility.Collapsed;
                    disclosure.Expanded += delegate { expandedAgentRows.Add(agentRef.Id); details.Visibility = Visibility.Visible; };
                    disclosure.Collapsed += delegate { expandedAgentRows.Remove(agentRef.Id); details.Visibility = Visibility.Collapsed; };
                    Grid.SetRow(details, 1);
                    Grid.SetColumnSpan(details, 3);
                    grid.Children.Add(disclosure);
                    grid.Children.Add(details);
                    var pathTb = new TextBlock
                    {
                        Text = agentRef.TargetDescription + ((agentRef.State == LocalAgentConfigState.Connected || agentRef.State == LocalAgentConfigState.ConfiguredUnverified)
                            ? (" · " + (agentRef.DetectedTransport == LocalAgentTransport.LocalHttp ? I18n.T("agent.transport_http") : I18n.T("agent.transport_stdio")))
                            : ""),
                        FontSize = 12,
                        Foreground = Muted,
                        TextWrapping = TextWrapping.Wrap
                    };
                    details.Children.Add(pathTb);
                    AddMultiInterfaceInstanceDetails(details, agentRef, isInstanceAware);
                    if (isInstanceAware) AddProfileEditor(details, agentRef);
                    if (agentRef.Kind == LocalAgentKind.WorkBuddy && (agentRef.State == LocalAgentConfigState.ConfiguredUnverified ||
                        agentRef.State == LocalAgentConfigState.Connected))
                        details.Children.Add(new TextBlock { Text = I18n.T("agent.workbuddy_trust"), FontSize = 12,
                            Foreground = Muted, TextWrapping = TextWrapping.Wrap });

                    bool testing = agentTestingIds.ContainsKey(agentRef.Id) && agentTestingIds[agentRef.Id];
                    LocalAgentOpResult lastOutcome = null;
                    bool hasOutcome = agentTestOutcomes.TryGetValue(agentRef.Id, out lastOutcome) && lastOutcome != null;
                    if (agentRef.Kind != LocalAgentKind.Dsh && (testing || agentRef.VerifiedConnected || (hasOutcome && !lastOutcome.Ok)))
                    {
                        string infoText;
                        Brush infoBrush;
                        if (testing)
                        {
                            infoText = I18n.F("agent.test_running_row", LocalAgentConnector.DefaultTestTimeoutSeconds);
                            infoBrush = SemanticFg(SemanticTone.Progress);
                        }
                        else if (agentRef.VerifiedConnected)
                        {
                            infoText = FormatVerifiedRowText(agentRef);
                            infoBrush = SemanticFg(SemanticTone.Ok);
                        }
                        else
                        {
                            infoText = I18n.F("agent.test_fail_row", LocalAgentConnector.CategoryLabel(lastOutcome.Category), lastOutcome.Message);
                            infoBrush = SemanticFg(SemanticTone.Error);
                        }
                        details.Children.Add(new TextBlock
                        {
                            Text = infoText,
                            FontSize = 12,
                            Foreground = infoBrush,
                            TextWrapping = TextWrapping.Wrap,
                            Margin = new Thickness(0, 4, 4, 0)
                        });
                    }

                    if (agentRef.Kind == LocalAgentKind.Dsh)
                    {
                        var open = new Button { Content = I18n.T("agent.open_config"),
                            Style = (Style)window.FindResource("SmallActionButton"),
                            IsEnabled = System.IO.File.Exists(agentRef.ConfigPath) };
                        open.Click += delegate
                        {
                            try
                            {
                                System.Diagnostics.Process.Start(System.IO.Path.Combine(Environment.SystemDirectory, "notepad.exe"),
                                    "\"" + agentRef.ConfigPath + "\"");
                            }
                            catch (Exception ex) { ShowLocalAgentFeedback(ex.Message, SemanticTone.Error); }
                        };
                        open.HorizontalAlignment = HorizontalAlignment.Left;
                        details.Children.Add(open);
                        var readOnly = new TextBlock { Text = I18n.T("agent.read_only"), Foreground = Muted,
                            VerticalAlignment = VerticalAlignment.Center };
                        Grid.SetColumn(readOnly, 1);
                        grid.Children.Add(readOnly);
                        rowBorder.Child = grid;
                        localAgentRows.Children.Add(rowBorder);
                        continue;
                    }

                    string statusText;
                    SemanticTone statusTone;
                    switch (agentRef.State)
                    {
                        case LocalAgentConfigState.Connected:
                            statusText = I18n.T("agent.state_verified");
                            statusTone = SemanticTone.Ok;
                            break;
                        case LocalAgentConfigState.ConfiguredUnverified:
                            statusText = I18n.T("agent.state_configured");
                            statusTone = SemanticTone.Progress;
                            break;
                        case LocalAgentConfigState.ConfigError:
                            statusText = I18n.T("agent.state_error");
                            statusTone = SemanticTone.Error;
                            break;
                        default:
                            statusText = I18n.T("agent.state_disconnected");
                            statusTone = SemanticTone.Neutral;
                            break;
                    }
                    if (testing)
                    {
                        statusText = I18n.T("agent.testing");
                        statusTone = SemanticTone.Progress;
                    }
                    bool canConfigure = !isInstanceAware || agentRef.IsProfileBound;
                    if (!canConfigure)
                    {
                        statusText = I18n.T("agent.read_only");
                        statusTone = SemanticTone.Warn;
                    }
                    var badge = new Border
                    {
                        Margin = new Thickness(0, 0, 10, 0),
                        VerticalAlignment = VerticalAlignment.Center,
                        BorderThickness = new Thickness(0)
                    };
                    var badgeDot = new Ellipse { Width = 6, Height = 6, Margin = new Thickness(0, 0, 6, 0), VerticalAlignment = VerticalAlignment.Center };
                    var badgeTb = new TextBlock { FontSize = 13, VerticalAlignment = VerticalAlignment.Center };
                    var badgeRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                    badgeRow.Children.Add(badgeDot);
                    badgeRow.Children.Add(badgeTb);
                    ApplySemanticPill(badge, badgeDot, badgeTb, statusText, statusTone);
                    badge.Child = badgeRow;
                    AutomationProperties.SetName(badge, agentRef.DisplayLabel + " " + statusText);
                    var testBtn = new Button
                    {
                        Style = (Style)window.FindResource("SmallActionButton"),
                        Margin = new Thickness(0, 0, 10, 0),
                        IsEnabled = canConfigure && !testing && !closing && (agentRef.State == LocalAgentConfigState.Connected || agentRef.State == LocalAgentConfigState.ConfiguredUnverified),
                        Content = new TextBlock
                        {
                            Text = testing ? I18n.T("agent.testing") : I18n.T("agent.test_btn"),
                            FontSize = 12
                        }
                    };
                    testBtn.Click += delegate { HandleAgentTestConnection(agentRef); };

                    var toggle = new CheckBox
                    {
                        Style = (Style)window.FindResource("SwitchToggle"),
                        VerticalAlignment = VerticalAlignment.Center,
                        IsChecked = agentRef.State == LocalAgentConfigState.Connected || agentRef.State == LocalAgentConfigState.ConfiguredUnverified,
                        IsEnabled = canConfigure && !testing && !closing
                    };
                    AutomationProperties.SetName(toggle, agentRef.DisplayLabel);
                    toggle.Click += delegate { HandleAgentToggle(agentRef, toggle.IsChecked == true); };

                    Grid.SetColumn(badge, 1);
                    Grid.SetColumn(toggle, 2);
                    testBtn.HorizontalAlignment = HorizontalAlignment.Left;
                    testBtn.Margin = new Thickness(0, 10, 0, 0);
                    details.Children.Add(testBtn);
                    grid.Children.Add(badge);
                    grid.Children.Add(toggle);
                    rowBorder.Child = grid;
                    localAgentRows.Children.Add(rowBorder);
                }
            }
            finally
            {
                suppressAgentToggleEvents = false;
            }
        }

        private void HandleAgentToggle(LocalAgentDescriptor agent, bool enable)
        {
            if (suppressAgentToggleEvents || agent == null)
                return;

            LocalAgentTransport transport = selectedAgentTransport;
            string uvxPath = null;
            string localToken = null;
            string httpUrl = LocalAgentConnector.DefaultHttpUrl;
            string confirmMsg;

            if (enable)
            {
                if (transport == LocalAgentTransport.LocalHttp)
                {
                    localToken = ReadAgentHttpToken(true);
                    if (string.IsNullOrEmpty(localToken))
                    {
                        RenderLocalAgentRows();
                        return;
                    }
                    bool safeModeHttp = !FullAccess || !localToken.StartsWith("gcu-fal.", StringComparison.Ordinal);
                    if (agent.IsProfileBound && safeModeHttp)
                    {
                        MessageBox.Show(window, I18n.F("mi.safe_mode_http_body", agent.DisplayLabel),
                            I18n.T("mi.safe_mode_http_title"), MessageBoxButton.OK, MessageBoxImage.Information);
                        RenderLocalAgentRows();
                        return;
                    }
                    confirmMsg = I18n.F(agent.IsProfileBound ? "agent.confirm_profile_http" : "agent.confirm_enable_http_body",
                        agent.DisplayLabel, agent.TargetDescription, httpUrl);
                }
                else
                {
                    uvxPath = LocalAgentConnector.ResolveUvxAbsolutePath();
                    string resolvedCmd;
                    string[] resolvedArgs;
                    LocalAgentConnector.ResolveStdioLaunch(uvxPath, out resolvedCmd, out resolvedArgs);
                    if (string.IsNullOrEmpty(resolvedCmd) || !System.IO.Path.IsPathRooted(resolvedCmd) || !System.IO.File.Exists(resolvedCmd))
                    {
                        ShowLocalAgentFeedback(I18n.T("agent.uvx_missing"), SemanticTone.Error);
                        RenderLocalAgentRows();
                        return;
                    }
                    confirmMsg = I18n.F("agent.confirm_enable_body", agent.DisplayLabel, agent.TargetDescription, resolvedCmd);
                }
            }
            else
            {
                confirmMsg = I18n.F("agent.confirm_disable_body", agent.DisplayLabel, agent.TargetDescription);
            }

            var ans = MessageBox.Show(
                window,
                confirmMsg,
                I18n.T("agent.confirm_title"),
                MessageBoxButton.YesNo,
                MessageBoxImage.Question,
                MessageBoxResult.No);
            if (ans != MessageBoxResult.Yes)
            {
                RenderLocalAgentRows();
                return;
            }

            // Recheck after the nested confirmation loop: a simultaneous
            // revoke, rotation or recovery veto invalidates the captured token.
            if (enable && transport == LocalAgentTransport.LocalHttp &&
                !String.Equals(localToken, ReadAgentHttpToken(false), StringComparison.Ordinal))
            {
                ShowLocalAgentFeedback(I18n.T("tokens.status_unknown"), SemanticTone.Warn);
                RenderLocalAgentRows();
                return;
            }

            LocalAgentOpResult op = enable
                ? LocalAgentConnector.EnableAgent(agent, transport, uvxPath, localToken, httpUrl, LocalAgentConnector.DefaultBackupDir())
                : LocalAgentConnector.DisableAgent(agent, LocalAgentConnector.DefaultBackupDir());

            if (!op.Ok)
            {
                ShowLocalAgentFeedback(I18n.F("agent.write_failed", agent.DisplayLabel, op.Message), SemanticTone.Error);
                LocalAgentConnector.RefreshAgentConfigState(agent);
                RenderLocalAgentRows();
                return;
            }

            agent.VerifiedConnected = false;
            agentTestOutcomes.Remove(agent.Id);
            LocalAgentConnector.ClearPersistedVerification(agent.Id);
            LocalAgentConnector.RefreshAgentConfigState(agent);
            try { LocalAgentConnector.SaveInstanceBindingSnapshot(detectedAgents); } catch { }
            RenderLocalAgentRows();
            if (unifiedInstancesMounted) RenderUnifiedInstancesPage(true);
            ShowLocalAgentFeedback(
                enable
                    ? I18n.F("agent.enabled_restart_hint", agent.DisplayLabel)
                    : I18n.F("agent.disabled_restart_hint", agent.DisplayLabel),
                SemanticTone.Ok);
        }

        private static string FormatVerifiedRowText(LocalAgentDescriptor agent)
        {
            double seconds = agent.VerifiedElapsedMs > 0 ? agent.VerifiedElapsedMs / 1000.0 : 0;
            string name = string.IsNullOrEmpty(agent.VerifiedServerName) ? "open-computeruse" : agent.VerifiedServerName;
            string version = agent.VerifiedServerVersion ?? "";
            return I18n.F("agent.verified_row", seconds.ToString("0.0", CultureInfo.InvariantCulture), name, version).TrimEnd();
        }

        private async void HandleAgentTestConnection(LocalAgentDescriptor agent)
        {
            if (agent == null || closing)
                return;
            LocalAgentTransport requestedTransport = (agent.State == LocalAgentConfigState.ConfiguredUnverified || agent.State == LocalAgentConfigState.Connected)
                ? agent.DetectedTransport
                : selectedAgentTransport;
            if (requestedTransport == LocalAgentTransport.Stdio && LocalAgentWarmup.State == LocalAgentWarmupState.Preparing)
            {
                // Do not block a local .venv stdio test behind an unrelated uvx cache warmup.
                bool configuredUsesUvx = true;
                try
                {
                    if (!string.IsNullOrEmpty(agent.ConfigPath) && System.IO.File.Exists(agent.ConfigPath))
                    {
                        string cfgText = System.IO.File.ReadAllText(agent.ConfigPath, Encoding.UTF8);
                        string cfgCmd;
                        string[] cfgArgs;
                        if (LocalAgentConnector.TryReadConfiguredStdio(agent, cfgText, out cfgCmd, out cfgArgs) &&
                            !string.IsNullOrEmpty(cfgCmd) &&
                            cfgCmd.IndexOf("uvx", StringComparison.OrdinalIgnoreCase) < 0)
                            configuredUsesUvx = false;
                    }
                }
                catch (Exception) { }
                if (configuredUsesUvx)
                {
                    // Keep the button clickable, but do not spend the 15-second MCP budget on a cold uv download.
                    ShowLocalAgentFeedback(I18n.T("agent.warmup_wait"), SemanticTone.Progress);
                    return;
                }
            }
            if (agentTestingIds.ContainsKey(agent.Id) && agentTestingIds[agent.Id])
                return;

            agentTestingIds[agent.Id] = true;
            agentTestOutcomes.Remove(agent.Id);
            try { RenderLocalAgentRows(); }
            catch (Exception renderEx) { LocalAgentConnector.LogAgentTest(agent.Id, "ui-render-error", renderEx.Message); }
            try { if (unifiedInstancesMounted) RenderUnifiedInstancesPage(true); } catch { }
            ShowLocalAgentFeedback(I18n.F("agent.testing_detail", agent.DisplayLabel), SemanticTone.Progress);

            var sw = System.Diagnostics.Stopwatch.StartNew();
            var cts = new CancellationTokenSource();
            try
            {
                LocalAgentTransport probeTransport = (agent.State == LocalAgentConfigState.ConfiguredUnverified || agent.State == LocalAgentConfigState.Connected)
                    ? agent.DetectedTransport
                    : selectedAgentTransport;
                string localToken = probeTransport == LocalAgentTransport.LocalHttp
                    ? ReadAgentHttpToken(false)
                    : null;

                LocalAgentOpResult result = null;
                var probeTask = LocalAgentConnector.TestConnectionAsync(agent, probeTransport, localToken, LocalAgentConnector.DefaultHttpUrl, cts.Token);
                Task finished = await Task.WhenAny(probeTask, Task.Delay(LocalAgentConnector.UiHardTimeoutMs));
                if (finished == probeTask)
                {
                    try { result = await probeTask; }
                    catch (Exception taskEx)
                    {
                        LocalAgentConnector.LogAgentTest(agent.Id, "probe-task-exception", taskEx.Message);
                        result = null;
                    }
                }
                else
                {
                    cts.Cancel();
                    LocalAgentConnector.LogAgentTest(agent.Id, "ui-hard-timeout", "guard_ms=" + LocalAgentConnector.UiHardTimeoutMs);
                    int graceMs = Math.Max(0, LocalAgentConnector.DefaultTestTimeoutMs - LocalAgentConnector.UiHardTimeoutMs - 50);
                    if (graceMs > 0)
                    {
                        Task graceDone = await Task.WhenAny(probeTask, Task.Delay(graceMs));
                        if (graceDone == probeTask)
                        {
                            try { result = await probeTask; }
                            catch (Exception graceEx)
                            {
                                LocalAgentConnector.LogAgentTest(agent.Id, "probe-task-exception", graceEx.Message);
                                result = null;
                            }
                        }
                    }
                    if (result == null)
                        LocalAgentConnector.LogAgentTest(agent.Id, "ui-hard-timeout-unresolved", "guard_ms=" + LocalAgentConnector.UiHardTimeoutMs);
                }

                const int MinIndicatorMs = 450;
                long elapsedSoFar = sw.ElapsedMilliseconds;
                if (elapsedSoFar < MinIndicatorMs)
                    await Task.Delay((int)(MinIndicatorMs - elapsedSoFar));

                if (result == null)
                {
                    result = new LocalAgentOpResult
                    {
                        Ok = false,
                        Category = LocalAgentTestCategory.HandshakeTimeout,
                        Message = I18n.F("agent.fail_tools_timeout", LocalAgentConnector.DefaultTestTimeoutSeconds)
                    };
                }

                if (result.Ok && !cts.IsCancellationRequested)
                {
                    agent.VerifiedConnected = true;
                    agent.State = LocalAgentConfigState.Connected;
                    if (result.ElapsedMs <= 0) result.ElapsedMs = sw.ElapsedMilliseconds;
                    agent.VerifiedElapsedMs = result.ElapsedMs;
                    agent.VerifiedServerName = string.IsNullOrEmpty(result.ServerName) ? "open-computeruse" : result.ServerName;
                    agent.VerifiedServerVersion = result.ServerVersion ?? "";
                    agent.VerifiedAtUtc = DateTime.UtcNow.ToString("o");
                    agentTestOutcomes[agent.Id] = result;
                    ShowLocalAgentFeedback(I18n.F("agent.test_ok", agent.DisplayLabel, result.Message), SemanticTone.Ok);
                }
                else
                {
                    agent.VerifiedConnected = false;
                    agentTestOutcomes[agent.Id] = result;
                    LocalAgentConnector.ClearPersistedVerification(agent.Id);
                    string failRow = I18n.F("agent.test_fail_row", LocalAgentConnector.CategoryLabel(result.Category), result.Message);
                    ShowLocalAgentFeedback(I18n.F("agent.test_fail", agent.DisplayLabel, failRow), SemanticTone.Error);
                }
            }
            catch (Exception ex)
            {
                LocalAgentConnector.LogAgentTest(agent.Id, "ui-test-exception", ex.GetType().Name + ": " + ex.Message);
                agent.VerifiedConnected = false;
                var failResult = new LocalAgentOpResult
                {
                    Ok = false,
                    Category = LocalAgentTestCategory.ProcessStartFailed,
                    Message = I18n.F("agent.fail_unexpected", ex.Message)
                };
                agentTestOutcomes[agent.Id] = failResult;
                try { LocalAgentConnector.ClearPersistedVerification(agent.Id); } catch (Exception) { }
                ShowLocalAgentFeedback(I18n.F("agent.test_fail", agent.DisplayLabel,
                    I18n.F("agent.test_fail_row", LocalAgentConnector.CategoryLabel(failResult.Category), failResult.Message)), SemanticTone.Error);
            }
            finally
            {
                cts.Dispose();
                agentTestingIds[agent.Id] = false;
                try { LocalAgentConnector.RefreshAgentConfigState(agent); } catch (Exception) { }
                try { LocalAgentConnector.SaveInstanceBindingSnapshot(detectedAgents); } catch { }
                try { RenderLocalAgentRows(); }
                catch (Exception renderEx) { LocalAgentConnector.LogAgentTest(agent.Id, "ui-render-error", renderEx.Message); }
                try { if (unifiedInstancesMounted) RenderUnifiedInstancesPage(true); } catch { }
            }
        }

        private void ShowLocalAgentFeedback(string message, SemanticTone tone)
        {
            if (unifiedInstancesMounted)
                ShowUnifiedInstancesPresetStatus(message, tone == SemanticTone.Error);
            if (localAgentFeedback == null)
                return;
            localAgentFeedback.Text = message ?? "";
            localAgentFeedback.Foreground = SemanticFg(tone);
            localAgentFeedback.Visibility = string.IsNullOrEmpty(message) ? Visibility.Collapsed : Visibility.Visible;
            Notify(localAgentFeedback);
        }

        private void UseSystemCorners()
        {
            const int windowCornerPreference = 33;
            var rounded = 2;
            try { DwmSetWindowAttribute(new WindowInteropHelper(window).Handle, windowCornerPreference, ref rounded, sizeof(int)); }
            catch (DllNotFoundException) { }
            catch (EntryPointNotFoundException) { }
        }

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr handle, int attribute, ref int value, int size);
    }

    internal static class Paint
    {
        internal static SolidColorBrush Brush(string hexadecimal)
        {
            var color = (Color)ColorConverter.ConvertFromString(hexadecimal);
            var brush = new SolidColorBrush(color);
            brush.Freeze();
            return brush;
        }
    }

    internal sealed class TrayColorTable : WinForms.ProfessionalColorTable
    {
        internal static Drawing.Color Token(string key)
        {
            var color = DesktopTheme.Brush(key).Color;
            return Drawing.Color.FromArgb(color.A, color.R, color.G, color.B);
        }

        public override System.Drawing.Color ToolStripDropDownBackground { get { return Token("Paper"); } }
        public override System.Drawing.Color MenuBorder { get { return Token("Line"); } }
        public override System.Drawing.Color MenuItemBorder { get { return Token("LineStrong"); } }
        public override System.Drawing.Color MenuItemSelected { get { return Token("Hover"); } }
        public override System.Drawing.Color MenuItemSelectedGradientBegin { get { return Token("Hover"); } }
        public override System.Drawing.Color MenuItemSelectedGradientEnd { get { return Token("Hover"); } }
        public override System.Drawing.Color MenuItemPressedGradientBegin { get { return Token("Pressed"); } }
        public override System.Drawing.Color MenuItemPressedGradientMiddle { get { return Token("Pressed"); } }
        public override System.Drawing.Color MenuItemPressedGradientEnd { get { return Token("Pressed"); } }
        public override System.Drawing.Color ImageMarginGradientBegin { get { return Token("Paper"); } }
        public override System.Drawing.Color ImageMarginGradientMiddle { get { return Token("Paper"); } }
        public override System.Drawing.Color ImageMarginGradientEnd { get { return Token("Paper"); } }
        public override System.Drawing.Color SeparatorDark { get { return Token("Line"); } }
        public override System.Drawing.Color SeparatorLight { get { return Token("Paper"); } }
    }
}
