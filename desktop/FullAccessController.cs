using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    public enum FullAccessMode
    {
        Idle, Launching, Running, Stopping, Faulted
    }

    public enum PortProbeKind
    {
        Pending,
        Free,
        OcuHealthy,
        PortOccupied,
        HalfDeadListener,
        TimedOut
    }

    internal sealed class PortProbeResult
    {
        internal PortProbeKind Kind;
        internal bool? Listening;
        internal bool OsListenerPresent;
        internal int OwnerPid;
        internal string OwnerProcessName;
        internal string OwnerPath;
        internal int ElapsedMs;

        internal string FormatOwnerSummary()
        {
            if (OwnerPid <= 0) return "";
            if (!string.IsNullOrEmpty(OwnerProcessName))
                return string.Format("{0} (PID {1})", OwnerProcessName, OwnerPid);
            return string.Format("PID {0}", OwnerPid);
        }
    }

    /// <summary>
    /// Starts the backend's own full-access entry point in a visible Windows Console Host
    /// window so every gate the backend enforces stays in force: interactive TTY, unelevated
    /// operator, visible console window, local confirmation, credential dialog and hotkey.
    /// The console never bypasses or reimplements those gates. One documented exception:
    /// when the machine owner sets GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS=1, an elevated
    /// console is allowed through and the backend re-checks the same opt-in itself.
    /// </summary>
    internal sealed class FullAccessController : IDisposable
    {
        private const int StopTimeoutMilliseconds = 12000;
        private const int ProbeTimeoutMilliseconds = 350;
        private const int HttpLivenessTimeoutMilliseconds = 500;
        private const int ProbeTotalTimeoutMilliseconds = 1800;

        private readonly Dispatcher dispatcher;
        private readonly string root;
        private readonly McpEndpointSettings endpoint;
        private readonly DispatcherTimer poll;
        private readonly object tunnelSync = new object();
        private Process current;
        private EventWaitHandle stopSignal;
        private Process tunnelSupervisor;
        private Process tunnelStopOwner;
        private bool tunnelExitUnconfirmed;
        private bool disposed;
        private bool stopRequested;
        private bool everListened;
        private bool exitCleanupPending;
        private Task exitCleanupTask = Task.FromResult<object>(null);
        private Task stopTask;
        private bool restartBlocked;
        private volatile bool stopUnconfirmed;
        private bool tunnelSupervisorAttempted;
        private bool tunnelRestartPending;
        private int tunnelRestartGeneration;
        private int tunnelCrashCount;
        private int startGeneration;
        private readonly Random tunnelJitter = new Random();
        private bool? portListeningCached;
        private long lastPortProbeTicks;
        private long portObservationTicks;
        private long probePendingStartedTicks;
        private PortProbeResult lastPortProbeResult;
        private PortProbeKind lastPublishedProbeKind = PortProbeKind.Pending;
        private int lastPublishedOwnerPid;
        private bool portProbeTimedOut;
        private readonly LatestReadRefresh<bool?> portProbe;
        private readonly DispatcherTimer idlePortPoll;
        internal Func<string, int, PortProbeResult> ProbeOverrideForTest;

        internal FullAccessController(Dispatcher dispatcher, string root)
        {
            this.dispatcher = dispatcher;
            this.root = root;
            McpEndpointSettings loadedEndpoint;
            endpoint = McpEndpoint.TryLoad(root, out loadedEndpoint) ? loadedEndpoint : null;
            TunnelPhase = "";
            TunnelReason = "";
            TunnelPublicUrl = null;
            FallbackFailureReason = null;
            ProxyConfigured = false;
            poll = new DispatcherTimer(DispatcherPriority.Background) { Interval = TimeSpan.FromMilliseconds(900) };
            poll.Tick += Sample;
            portProbe = new LatestReadRefresh<bool?>(work =>
                dispatcher.BeginInvoke(DispatcherPriority.Background, work), TimeSpan.FromSeconds(2));
            idlePortPoll = new DispatcherTimer(DispatcherPriority.Background) { Interval = TimeSpan.FromMilliseconds(900) };
            idlePortPoll.Tick += ObserveIdlePort;
        }

        internal FullAccessMode Mode { get; private set; }
        internal string Reason { get; private set; }
        internal string TunnelPhase { get; private set; }
        internal string TunnelReason { get; private set; }
        internal string TunnelPublicUrl { get; private set; }
        internal string FallbackFailureReason { get; private set; }
        internal bool ProxyConfigured { get; private set; }
        internal int TunnelReconnectAttempt { get; private set; }
        internal bool IsElevated { get; private set; }
        // User opt-in: persist Full Access OAuth refresh tokens across
        // backend restarts. Passed to the backend at launch; takes effect
        // on the next start.
        internal bool PersistFullTokens { get; set; }
        internal event EventHandler Changed;
        internal event EventHandler TunnelOnline;

        internal bool CanStart
        {
            get
            {
                return !restartBlocked && CanStartEnvironment;
            }
        }

        // Environment readiness for manual recovery entry only (not watchdog auto-restart).
        internal bool CanStartEnvironment
        {
            get
            {
                McpEndpointSettings loadedEndpoint;
                return endpoint != null && root != null && !RuntimeController.HasPendingRecovery(root) && McpEndpoint.TryLoad(root, out loadedEndpoint) &&
                    File.Exists(Path.Combine(root, ".venv", "Scripts", "python.exe")) &&
                    File.Exists(Path.Combine(root, "src", "open_computeruse", "__main__.py")) &&
                    File.Exists(ShimPath);
            }
        }
        internal int Port { get { return endpoint == null ? 0 : endpoint.BindPort; } }
        internal int TunnelPort { get { return endpoint == null ? 0 : endpoint.TunnelPort; } }
        internal string LocalAddress
        {
            get { return endpoint == null ? I18n.T("state.unconfigured") : endpoint.BindHost + ":" + Port.ToString(System.Globalization.CultureInfo.InvariantCulture); }
        }
        internal string TunnelDisplay
        {
            get
            {
                if (CustomDomainSettings.IsCustomDomainEnabled())
                    return I18n.T("cd.mode_short");
                return endpoint == null ? I18n.T("state.unconfigured") : I18n.F("tile.tunnel_ssh_fmt", TunnelPort.ToString(System.Globalization.CultureInfo.InvariantCulture));
            }
        }

        private static string ShimPath
        {
            get
            {
                var code = System.Reflection.Assembly.GetEntryAssembly();
                return code == null ? null : code.Location;
            }
        }

        internal bool IsRunning
        {
            get { return Mode == FullAccessMode.Launching || Mode == FullAccessMode.Running || Mode == FullAccessMode.Stopping; }
        }

        internal bool OwnedStopConfirmed
        {
            get { return current == null && !exitCleanupPending && (stopTask == null || stopTask.Status == TaskStatus.RanToCompletion) && !restartBlocked && !stopUnconfirmed; }
        }

        // The full backend has no trusted task-idle signal. A live owned
        // launcher or an external listener must therefore block installation.
        // Check the OS listener table fresh; the async UI cache can be stale.
        internal bool HasStoppedForUpdate(bool ownedIdleSafeBackend)
        {
            dispatcher.VerifyAccess();
            if (endpoint == null) return false;
            return UpdateHandoff.FullAccessStopped(IsRunning || current != null || exitCleanupPending,
                ownedIdleSafeBackend, delegate
                {
                    foreach (var listener in IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners())
                        if (listener.Port == endpoint.BindPort) return true;
                    return false;
                });
        }

        internal bool IsPortListening
        {
            get
            {
                dispatcher.VerifyAccess();
                if (Stopwatch.GetTimestamp() - lastPortProbeTicks >= Stopwatch.Frequency * 8 / 10)
                    RefreshPortListeningAsync();
                return PortStatusKnown && portListeningCached == true;
            }
        }

        internal bool PortStatusApplicable { get { return endpoint != null; } }

        internal void SetPortObservationEnabled(bool enabled)
        {
            dispatcher.VerifyAccess();
            if (disposed) return;
            if (enabled && endpoint != null)
            {
                if (!idlePortPoll.IsEnabled) { idlePortPoll.Start(); ObserveIdlePort(this, EventArgs.Empty); }
            }
            else idlePortPoll.Stop();
        }

        private void ObserveIdlePort(object sender, EventArgs args)
        {
            if (current == null && (Mode == FullAccessMode.Idle || Mode == FullAccessMode.Faulted))
                RefreshPortListeningAsync();
        }

        internal bool PortStatusKnown
        {
            get { return portListeningCached.HasValue &&
                Stopwatch.GetTimestamp() - portObservationTicks <= 2 * Stopwatch.Frequency; }
        }

        internal PortProbeKind PortProbeState
        {
            get
            {
                if (portProbeTimedOut) return PortProbeKind.TimedOut;
                if (lastPortProbeResult != null && Stopwatch.GetTimestamp() - portObservationTicks <= 3 * Stopwatch.Frequency)
                    return lastPortProbeResult.Kind;
                if (portListeningCached == false && PortStatusKnown) return PortProbeKind.Free;
                if (portListeningCached == true && PortStatusKnown) return PortProbeKind.PortOccupied;
                return PortProbeKind.Pending;
            }
        }

        internal bool PortProbeTimedOut { get { return portProbeTimedOut; } }

        internal bool PortHalfDead
        {
            get { return PortProbeState == PortProbeKind.HalfDeadListener; }
        }

        internal int PortOwnerPid { get { return lastPortProbeResult != null ? lastPortProbeResult.OwnerPid : 0; } }
        internal string PortOwnerName { get { return lastPortProbeResult != null ? (lastPortProbeResult.OwnerProcessName ?? "") : ""; } }
        internal string PortOwnerPath { get { return lastPortProbeResult != null ? (lastPortProbeResult.OwnerPath ?? "") : ""; } }
        internal string PortOwnerSummary { get { return lastPortProbeResult != null ? lastPortProbeResult.FormatOwnerSummary() : ""; } }
        internal bool PortOsListenerPresent { get { return lastPortProbeResult != null && lastPortProbeResult.OsListenerPresent; } }

        internal void InvalidatePortObservation()
        {
            dispatcher.VerifyAccess();
            portProbe.Invalidate();
            lastPortProbeTicks = 0;
            portObservationTicks = 0;
            portListeningCached = null;
            lastPortProbeResult = null;
            lastPublishedProbeKind = PortProbeKind.Pending;
            lastPublishedOwnerPid = 0;
            portProbeTimedOut = false;
            probePendingStartedTicks = 0;
        }

        internal void RetryPortProbe()
        {
            dispatcher.VerifyAccess();
            InvalidatePortObservation();
            probePendingStartedTicks = Stopwatch.GetTimestamp();
            RefreshPortListeningAsync();
            NotifyChanged();
        }

        private void RefreshPortListeningAsync()
        {
            dispatcher.VerifyAccess();
            if (disposed || endpoint == null || (stopRequested && current != null) || Mode == FullAccessMode.Stopping)
                return;
            long now = Stopwatch.GetTimestamp();
            if (probePendingStartedTicks == 0)
                probePendingStartedTicks = now;
            bool stale = portListeningCached.HasValue && !PortStatusKnown;
            if (stale) portListeningCached = null;
            if (!portListeningCached.HasValue && !portProbeTimedOut &&
                (now - probePendingStartedTicks) >= (long)(ProbeTotalTimeoutMilliseconds * (Stopwatch.Frequency / 1000.0)))
            {
                portProbeTimedOut = true;
                if (lastPortProbeResult == null || lastPortProbeResult.Kind == PortProbeKind.Pending)
                {
                    lastPortProbeResult = new PortProbeResult
                    {
                        Kind = PortProbeKind.TimedOut,
                        Listening = null,
                        ElapsedMs = ProbeTotalTimeoutMilliseconds
                    };
                }
                NotifyChanged();
            }
            if (now - lastPortProbeTicks < Stopwatch.Frequency * 8 / 10)
            { if (stale) NotifyChanged(); return; }
            lastPortProbeTicks = now;
            var owner = current;
            var expectedMode = Mode;
            PortProbeResult capturedDetail = null;
            portProbe.Refresh(
                delegate
                {
                    var detail = ProbePortDetailed(endpoint.BindHost, endpoint.BindPort);
                    capturedDetail = detail;
                    return detail.Listening;
                },
                result =>
                {
                    if (capturedDetail != null)
                        lastPortProbeResult = capturedDetail;
                    ApplyPortObservation(owner, expectedMode, result);
                },
                () =>
                {
                    if (capturedDetail != null)
                        lastPortProbeResult = capturedDetail;
                    ApplyPortObservation(owner, expectedMode, null);
                });
            if (stale) NotifyChanged();
        }

        private void ApplyPortObservation(Process owner, FullAccessMode expectedMode, bool? listening)
        {
            dispatcher.VerifyAccess();
            if (!AcceptPortObservation(current, owner, Mode, expectedMode, disposed, stopRequested)) return;
            if (owner != null)
            {
                bool exited;
                try { exited = owner.HasExited; }
                catch (InvalidOperationException) { exited = true; }
                if (exited) { Sample(); return; }
            }
            bool? previous = portListeningCached;
            bool prevTimedOut = portProbeTimedOut;
            PortProbeKind prevKind = lastPublishedProbeKind;
            int prevOwnerPid = lastPublishedOwnerPid;
            portListeningCached = listening;
            portObservationTicks = portProbe.LastObservation;
            if (listening.HasValue)
            {
                portProbeTimedOut = false;
                probePendingStartedTicks = 0;
            }
            else if (lastPortProbeResult != null && lastPortProbeResult.Kind == PortProbeKind.TimedOut)
            {
                portProbeTimedOut = true;
            }
            else if (probePendingStartedTicks > 0 &&
                (Stopwatch.GetTimestamp() - probePendingStartedTicks) >= (long)(ProbeTotalTimeoutMilliseconds * (Stopwatch.Frequency / 1000.0)))
            {
                portProbeTimedOut = true;
            }
            PortProbeKind currentKind = lastPortProbeResult != null ? lastPortProbeResult.Kind : PortProbeState;
            int currentOwnerPid = PortOwnerPid;
            lastPublishedProbeKind = currentKind;
            lastPublishedOwnerPid = currentOwnerPid;
            // If a prior launch failed strictly due to port state and a fresh retry now
            // confirms the port is free, settle back to Idle instead of sticking on Faulted.
            bool recoveredFromPortFault = false;
            if (owner == null && Mode == FullAccessMode.Faulted && listening == false &&
                (Reason == "port-busy" || Reason == "port-half-dead" || Reason == "port-unknown"))
            {
                SetState(FullAccessMode.Idle, "");
                recoveredFromPortFault = true;
            }
            // This is the original local-listener launch signal, not proof of
            // authentication, ownership of the listener, or public readiness.
            // Existing backend/auth and supervisor gates remain unchanged.
            if (owner != null && listening == true)
            {
                everListened = true;
                if (!tunnelSupervisorAttempted && !tunnelRestartPending)
                    StartTunnelSupervisor();
                if (Mode != FullAccessMode.Running && !stopRequested)
                    SetState(FullAccessMode.Running, "");
            }
            if (!recoveredFromPortFault &&
                (previous != listening || prevTimedOut != portProbeTimedOut ||
                 prevKind != currentKind || prevOwnerPid != currentOwnerPid))
                NotifyChanged();
        }

        internal static bool AcceptPortObservation(object currentOwner, object observedOwner,
            FullAccessMode mode, FullAccessMode observedMode, bool closed, bool stopping)
        {
            return !closed && !(stopping && currentOwner != null) &&
                ReferenceEquals(currentOwner, observedOwner) && mode == observedMode &&
                mode != FullAccessMode.Stopping;
        }

        private static bool Elevated()
        {
            try
            {
                using (var identity = WindowsIdentity.GetCurrent())
                    return new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator);
            }
            catch (Exception)
            {
                return false;
            }
        }

        private static bool ElevatedOptIn()
        {
            var flag = Environment.GetEnvironmentVariable("GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS");
            if (flag == null)
                return false;
            flag = flag.Trim().ToLowerInvariant();
            return flag == "1" || flag == "true" || flag == "yes";
        }

        private void PublishRejectedLaunchProbe(bool? listening, long observation)
        {
            dispatcher.VerifyAccess();
            var prevDetail = lastPortProbeResult;
            InvalidatePortObservation();
            portListeningCached = listening;
            portObservationTicks = observation;
            lastPortProbeTicks = listening.HasValue ? Stopwatch.GetTimestamp() : 0;
            lastPortProbeResult = prevDetail;
            string reason;
            if (prevDetail != null && prevDetail.Kind == PortProbeKind.HalfDeadListener)
                reason = "port-half-dead";
            else if (listening == true)
                reason = "port-busy";
            else
            {
                portProbeTimedOut = true;
                reason = "port-unknown";
            }
            if (Mode == FullAccessMode.Faulted && Reason == reason) NotifyChanged();
            else SetState(FullAccessMode.Faulted, reason);
        }

        internal void Start()
        {
            Start(false);
        }

        internal void Start(bool bypassTimedOutProbe)
        {
            dispatcher.VerifyAccess();
            if (disposed || current != null || exitCleanupPending || (stopTask != null && !stopTask.IsCompleted))
                return;

            InvalidatePortObservation();
            // Explicit user start is the recovery entry from emergency block.
            restartBlocked = false;
            if (!CanStart)
            {
                SetState(FullAccessMode.Faulted, RuntimeController.HasPendingRecovery(root) ? "update-recovery" : "missing-config");
                return;
            }
            IsElevated = Elevated();
            if (IsElevated && !ElevatedOptIn())
            {
                SetState(FullAccessMode.Faulted, "elevated");
                return;
            }
            // A stop during this launch's initial port check must cancel this
            // generation, even after a previous session finished normally.
            stopTask = null;
            stopRequested = false;
            int gen = ++startGeneration;
            string probeHost = endpoint.BindHost;
            int probePort = endpoint.BindPort;
            var launchObservation = Stopwatch.GetTimestamp();
            SetState(FullAccessMode.Launching, "");
            Task.Run((Action)delegate
            {
                PortProbeResult detail;
                try
                {
                    var overrideFn = ProbeOverrideForTest;
                    detail = overrideFn != null
                        ? overrideFn(probeHost, probePort)
                        : ProbePortDetailed(probeHost, probePort);
                }
                catch
                {
                    detail = new PortProbeResult { Kind = PortProbeKind.TimedOut, Listening = null, ElapsedMs = ProbeTimeoutMilliseconds };
                }
                if (disposed || dispatcher.HasShutdownStarted || dispatcher.HasShutdownFinished)
                    return;
                dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
                {
                    if (disposed || gen != startGeneration || current != null || Mode != FullAccessMode.Launching)
                        return;
                    lastPortProbeResult = detail;
                    var launchPort = detail != null ? detail.Listening : null;
                    if (launchPort != false)
                    {
                        bool allowBypass = bypassTimedOutProbe && detail != null && detail.Kind == PortProbeKind.TimedOut;
                        if (!allowBypass)
                        {
                            PublishRejectedLaunchProbe(launchPort, launchObservation);
                            return;
                        }
                    }
                    LaunchProcessAfterProbe(gen);
                }));
            });
        }

        private void LaunchProcessAfterProbe(int gen)
        {
            if (disposed || gen != startGeneration || current != null)
                return;
            var stopId = Guid.NewGuid().ToString("N");
            var start = new ProcessStartInfo
            {
                FileName = ShimPath,
                Arguments = FullAccessShim.Argument + " " + FullAccessShim.StopArgument + stopId + " \"" +
                    Path.Combine(root, ".venv", "Scripts", "python.exe") + "\" -m open_computeruse serve --access-mode full",
                WorkingDirectory = root,
                // The shim allocates the visible console the backend requires and re-enables
                // CTRL+C inside it; a piped or hidden console would fail the backend's gates.
                UseShellExecute = true,
                WindowStyle = ProcessWindowStyle.Normal,
            };

            try
            {
                bool created;
                stopSignal = new EventWaitHandle(false, EventResetMode.ManualReset,
                    FullAccessShim.StopEventPrefix + stopId, out created);
                if (!created) throw new InvalidOperationException();
                // The backend runs as a module from the checkout's src directory, which only
                // the production launcher puts on PYTHONPATH. Shell execution cannot carry a
                // per-child environment, so the console supplies it for this launch alone.
                var previousPythonPath = Environment.GetEnvironmentVariable("PYTHONPATH");
                var previousPersist = Environment.GetEnvironmentVariable("GEMINI_MCP_PERSIST_FULL_TOKENS");
                Environment.SetEnvironmentVariable("PYTHONPATH", Path.Combine(root, "src"));
                Environment.SetEnvironmentVariable(
                    "GEMINI_MCP_PERSIST_FULL_TOKENS", PersistFullTokens ? "1" : "0");
                try
                {
                    current = Process.Start(start);
                }
                finally
                {
                    Environment.SetEnvironmentVariable("PYTHONPATH", previousPythonPath);
                    Environment.SetEnvironmentVariable("GEMINI_MCP_PERSIST_FULL_TOKENS", previousPersist);
                }
            }
            catch (Exception error)
            {
                if (!(error is System.ComponentModel.Win32Exception) && !(error is InvalidOperationException) &&
                    !(error is UnauthorizedAccessException) && !(error is IOException) &&
                    !(error is WaitHandleCannotBeOpenedException))
                    throw;
                current = null;
                SetState(FullAccessMode.Faulted, "start-failed");
                return;
            }
            finally
            {
                if (current == null) ReleaseStopSignal();
            }

            if (current == null)
            {
                SetState(FullAccessMode.Faulted, "start-failed");
                return;
            }

            stopUnconfirmed = false;
            everListened = false;
            tunnelSupervisorAttempted = false;
            tunnelRestartPending = false;
            tunnelRestartGeneration++;
            tunnelCrashCount = 0;
            TunnelPhase = "";
            TunnelReason = "";
            TunnelPublicUrl = null;
            FallbackFailureReason = null;
            ProxyConfigured = false;
            TunnelReconnectAttempt = 0;
            SetState(FullAccessMode.Launching, "");
            poll.Start();
        }

        private void Sample(object sender, EventArgs e)
        {
            Sample();
        }

        private void Sample()
        {
            if (current == null)
            {
                poll.Stop();
                return;
            }

            bool exited;
            try { exited = current.HasExited; }
            catch (InvalidOperationException) { exited = true; }

            if (exited)
            {
                var code = SafeExitCode();
                if (code == 25 || code == 26 || stopUnconfirmed || (stopRequested && code != 0))
                    restartBlocked = true;
                current = null;
                ReleaseStopSignal();
                InvalidatePortObservation();
                poll.Stop();
                if (exitCleanupPending)
                    return;
                exitCleanupPending = true;
                var requested = stopRequested;
                var listened = everListened;
                var reason = ClassifyExitReason(code, restartBlocked, requested, listened);
                tunnelRestartPending = false;
                tunnelRestartGeneration++;
                TunnelPhase = "";
                TunnelReason = "";
                TunnelReconnectAttempt = 0;
                var completion = new TaskCompletionSource<object>();
                exitCleanupTask = completion.Task;
                SetState(FullAccessMode.Stopping, "");
                Task.Run((Action)delegate
                {
                    try { StopTunnelSupervisor(); }
                    catch (Exception) { stopUnconfirmed = true; }
                    dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate
                    {
                        exitCleanupPending = false;
                        restartBlocked |= stopUnconfirmed;
                        SetState(requested && !restartBlocked ? FullAccessMode.Idle : FullAccessMode.Faulted,
                            restartBlocked ? "emergency-restart-blocked" : reason);
                        completion.TrySetResult(null);
                    }));
                });
                return;
            }

            RefreshPortListeningAsync();
        }

        internal static string ClassifyExitReason(int code, bool restartBlocked, bool requested, bool listened)
        {
            if (restartBlocked) return "emergency-restart-blocked";
            if (requested) return "";
            if (code == 23) return "emergency-hotkey-unavailable";
            if (code == 24) return "update-recovery";
            if (listened) return "exited";
            if (code == 27) return "console-host";
            if (code == 28) return "cancelled";
            if (code == 29) return "elevated";
            if (code == 30) return "port-busy";
            if (code == 31 || code == 2) return "startup-error";
            if (code == 3 || code == 4 || code == 5) return "start-failed";
            return "exited";
        }

        private int SafeExitCode()
        {
            try { return current.ExitCode; }
            catch (InvalidOperationException) { return -1; }
        }

        private bool PortInUse()
        {
            return ProbePortListening() == true;
        }

        private bool? ProbePortListening()
        {
            if (endpoint == null)
                return null;
            return ProbePortDetailed(endpoint.BindHost, endpoint.BindPort).Listening;
        }

        internal PortProbeResult ProbePortDetailed(string host, int port)
        {
            var overrideFn = ProbeOverrideForTest;
            if (overrideFn != null)
                return overrideFn(host, port);

            var sw = Stopwatch.StartNew();
            var result = new PortProbeResult { Kind = PortProbeKind.TimedOut, Listening = null };
            // On Windows, TCP connect to a closed loopback port takes ~2000ms to return RST (10061),
            // which previously caused the 350ms probe to time out forever and lock the UI on "Checking".
            // Checking the OS TCP listener table first resolves truly free loopback ports in <1ms.
            if (IsLoopbackHost(host))
            {
                FillTcpListenerOwner(host, port, result);
                if (!result.OsListenerPresent && !HasActiveTcpListener(port))
                {
                    result.Kind = PortProbeKind.Free;
                    result.Listening = false;
                    result.ElapsedMs = (int)sw.ElapsedMilliseconds;
                    return result;
                }
            }
            try
            {
                IPAddress parsedHost;
                AddressFamily family = (IPAddress.TryParse(host, out parsedHost) && parsedHost.AddressFamily == AddressFamily.InterNetworkV6)
                    ? AddressFamily.InterNetworkV6
                    : AddressFamily.InterNetwork;
                using (var client = new TcpClient(family))
                {
                    var connect = client.ConnectAsync(host, port);
                    if (!connect.Wait(ProbeTimeoutMilliseconds))
                    {
                        FillTcpListenerOwner(host, port, result);
                        result.Kind = PortProbeKind.TimedOut;
                        result.Listening = null;
                        result.ElapsedMs = (int)sw.ElapsedMilliseconds;
                        return result;
                    }
                    if (!client.Connected)
                    {
                        result.Kind = PortProbeKind.Free;
                        result.Listening = false;
                        result.ElapsedMs = (int)sw.ElapsedMilliseconds;
                        return result;
                    }

                    // Connected! Check HTTP liveness with strict status-line and OCU signature headers.
                    result.Listening = true;
                    result.OsListenerPresent = true;
                    FillTcpListenerOwner(host, port, result);
                    try
                    {
                        var stream = client.GetStream();
                        stream.ReadTimeout = HttpLivenessTimeoutMilliseconds;
                        stream.WriteTimeout = ProbeTimeoutMilliseconds;
                        string hostHeader = FormatHostForHeader(host);
                        var reqBytes = Encoding.ASCII.GetBytes(
                            string.Format("HEAD /mcp HTTP/1.1\r\nHost: {0}:{1}\r\nConnection: close\r\n\r\n", hostHeader, port));
                        stream.Write(reqBytes, 0, reqBytes.Length);
                        stream.Flush();
                        var buf = new byte[1024];
                        int total = 0;
                        while (total < buf.Length)
                        {
                            int read = stream.Read(buf, total, buf.Length - total);
                            if (read <= 0) break;
                            total += read;
                            string soFar = Encoding.ASCII.GetString(buf, 0, total);
                            if (soFar.IndexOf("\r\n\r\n", StringComparison.Ordinal) >= 0 || soFar.IndexOf("\n\n", StringComparison.Ordinal) >= 0)
                                break;
                        }
                        if (total <= 0)
                        {
                            result.Kind = PortProbeKind.HalfDeadListener;
                        }
                        else
                        {
                            string head = Encoding.ASCII.GetString(buf, 0, total);
                            result.Kind = IsOcuHealthResponse(head) ? PortProbeKind.OcuHealthy : PortProbeKind.PortOccupied;
                        }
                    }
                    catch (IOException)
                    {
                        result.Kind = PortProbeKind.HalfDeadListener;
                    }
                    catch (SocketException)
                    {
                        result.Kind = PortProbeKind.HalfDeadListener;
                    }
                    result.ElapsedMs = (int)sw.ElapsedMilliseconds;
                    return result;
                }
            }
            catch (AggregateException error)
            {
                var socket = error.GetBaseException() as SocketException;
                if (socket != null && socket.SocketErrorCode == SocketError.ConnectionRefused)
                {
                    result.Kind = PortProbeKind.Free;
                    result.Listening = false;
                }
                else
                {
                    FillTcpListenerOwner(host, port, result);
                    result.Kind = PortProbeKind.TimedOut;
                    result.Listening = null;
                }
                result.ElapsedMs = (int)sw.ElapsedMilliseconds;
                return result;
            }
            catch (SocketException error)
            {
                if (error.SocketErrorCode == SocketError.ConnectionRefused)
                {
                    result.Kind = PortProbeKind.Free;
                    result.Listening = false;
                }
                else
                {
                    FillTcpListenerOwner(host, port, result);
                    result.Kind = PortProbeKind.TimedOut;
                    result.Listening = null;
                }
                result.ElapsedMs = (int)sw.ElapsedMilliseconds;
                return result;
            }
            catch (ObjectDisposedException)
            {
                result.Kind = PortProbeKind.TimedOut;
                result.Listening = null;
                result.ElapsedMs = (int)sw.ElapsedMilliseconds;
                return result;
            }
        }

        private static readonly Regex HttpStatusLineRegex = new Regex(
            @"^HTTP/1\.[01]\s+(\d{3})(?:\s.*)?$",
            RegexOptions.Compiled | RegexOptions.CultureInvariant);

        private static string FormatHostForHeader(string host)
        {
            if (string.IsNullOrEmpty(host)) return "127.0.0.1";
            string h = host.Trim();
            if (h.StartsWith("[", StringComparison.Ordinal) && h.EndsWith("]", StringComparison.Ordinal))
                return h;
            if (h.IndexOf(':') >= 0)
                return "[" + h + "]";
            return h;
        }

        internal static bool IsOcuHealthResponse(string rawHttp)
        {
            if (string.IsNullOrEmpty(rawHttp)) return false;
            int headerEnd = rawHttp.IndexOf("\r\n\r\n", StringComparison.Ordinal);
            string headerBlock;
            if (headerEnd >= 0)
                headerBlock = rawHttp.Substring(0, headerEnd);
            else
            {
                int lfEnd = rawHttp.IndexOf("\n\n", StringComparison.Ordinal);
                headerBlock = lfEnd >= 0 ? rawHttp.Substring(0, lfEnd) : rawHttp;
            }
            string[] lines = headerBlock.Replace("\r\n", "\n").Split('\n');
            if (lines.Length == 0) return false;
            Match m = HttpStatusLineRegex.Match(lines[0]);
            if (!m.Success) return false;
            int statusCode;
            if (!int.TryParse(m.Groups[1].Value, out statusCode)) return false;
            if (statusCode != 200 && statusCode != 401 && statusCode != 405) return false;

            bool hasOcuHeader = false;
            string wwwAuth = null;
            for (int i = 1; i < lines.Length; i++)
            {
                string line = lines[i];
                int colon = line.IndexOf(':');
                if (colon <= 0) continue;
                string name = line.Substring(0, colon).Trim();
                string value = line.Substring(colon + 1).Trim();
                if (string.Equals(name, "X-OCU-Service", StringComparison.OrdinalIgnoreCase) &&
                    string.Equals(value, "open-computeruse", StringComparison.OrdinalIgnoreCase))
                {
                    hasOcuHeader = true;
                }
                else if (string.Equals(name, "WWW-Authenticate", StringComparison.OrdinalIgnoreCase))
                {
                    wwwAuth = value;
                }
            }
            if (hasOcuHeader) return true;
            if (statusCode == 401 && !string.IsNullOrEmpty(wwwAuth) &&
                wwwAuth.IndexOf("resource_metadata=", StringComparison.OrdinalIgnoreCase) >= 0 &&
                (wwwAuth.IndexOf("/.well-known/oauth-protected-resource", StringComparison.OrdinalIgnoreCase) >= 0 ||
                 wwwAuth.IndexOf("scope=\"mcp:tools\"", StringComparison.OrdinalIgnoreCase) >= 0))
            {
                return true;
            }
            return false;
        }

        internal static bool LocalAddressMatchesProbeHost(IPAddress boundAddr, string probeHost)
        {
            if (boundAddr == null) return false;
            if (boundAddr.IsIPv4MappedToIPv6)
                boundAddr = boundAddr.MapToIPv4();
            string h = (probeHost ?? "").Trim().Trim('[', ']');
            if (string.IsNullOrEmpty(h) || string.Equals(h, "localhost", StringComparison.OrdinalIgnoreCase))
            {
                return boundAddr.Equals(IPAddress.Loopback)
                    || boundAddr.Equals(IPAddress.Any)
                    || boundAddr.Equals(IPAddress.IPv6Loopback)
                    || boundAddr.Equals(IPAddress.IPv6Any);
            }
            IPAddress target;
            if (!IPAddress.TryParse(h, out target))
                return false;
            if (target.IsIPv4MappedToIPv6)
                target = target.MapToIPv4();
            if (target.AddressFamily == AddressFamily.InterNetwork)
            {
                if (boundAddr.Equals(target)) return true;
                return boundAddr.Equals(IPAddress.Any) || boundAddr.Equals(IPAddress.IPv6Any);
            }
            if (boundAddr.Equals(target)) return true;
            return boundAddr.Equals(IPAddress.IPv6Any);
        }

        private static bool IsLoopbackHost(string host)
        {
            if (string.IsNullOrEmpty(host)) return false;
            string h = host.Trim().Trim('[', ']');
            return h == "127.0.0.1" || string.Equals(h, "localhost", StringComparison.OrdinalIgnoreCase) || h == "::1";
        }

        private static bool HasActiveTcpListener(int port)
        {
            try
            {
                foreach (var listener in IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners())
                    if (listener.Port == port) return true;
                return false;
            }
            catch { return true; }
        }

        private static void FillTcpListenerOwner(string host, int port, PortProbeResult result)
        {
            int pid;
            if (!TryFindListeningPid(host, port, out pid) || pid <= 0)
                return;
            result.OsListenerPresent = true;
            result.OwnerPid = pid;
            try
            {
                using (var proc = Process.GetProcessById(pid))
                {
                    result.OwnerProcessName = proc.ProcessName;
                    try { result.OwnerPath = proc.MainModule != null ? proc.MainModule.FileName : ""; }
                    catch { result.OwnerPath = ""; }
                }
            }
            catch { }
        }

        internal static bool TryFindListeningPid(int port, out int pid)
        {
            return TryFindListeningPid("127.0.0.1", port, out pid);
        }

        internal static bool TryFindListeningPid(string host, int port, out int pid)
        {
            pid = 0;
            string cleanHost = (host ?? "").Trim().Trim('[', ']');
            IPAddress parsed;
            bool preferV6 = IPAddress.TryParse(cleanHost, out parsed) && parsed.AddressFamily == AddressFamily.InterNetworkV6;
            if (preferV6)
            {
                if (TryFindListeningPidV6(host, port, out pid)) return true;
                return TryFindListeningPidV4(host, port, out pid);
            }
            if (TryFindListeningPidV4(host, port, out pid)) return true;
            return TryFindListeningPidV6(host, port, out pid);
        }

        private static bool TryFindListeningPidV4(string host, int port, out int pid)
        {
            pid = 0;
            const int AF_INET = 2;
            const int TCP_TABLE_OWNER_PID_LISTENER = 3;
            int size = 0;
            GetExtendedTcpTable(IntPtr.Zero, ref size, true, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0);
            if (size <= 0) return false;
            IntPtr buffer = Marshal.AllocHGlobal(size);
            try
            {
                int ret = GetExtendedTcpTable(buffer, ref size, true, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0);
                if (ret != 0) return false;
                int count = Marshal.ReadInt32(buffer);
                IntPtr rowPtr = new IntPtr(buffer.ToInt64() + 4);
                int rowSize = Marshal.SizeOf(typeof(MIB_TCPROW_OWNER_PID));
                for (int i = 0; i < count; i++)
                {
                    var row = (MIB_TCPROW_OWNER_PID)Marshal.PtrToStructure(rowPtr, typeof(MIB_TCPROW_OWNER_PID));
                    int localPort = ((row.localPort & 0xFF) << 8) | ((row.localPort >> 8) & 0xFF);
                    if (localPort == port)
                    {
                        var addr = new IPAddress(BitConverter.GetBytes(row.localAddr));
                        if (LocalAddressMatchesProbeHost(addr, host))
                        {
                            pid = (int)row.owningPid;
                            return pid > 0;
                        }
                    }
                    rowPtr = new IntPtr(rowPtr.ToInt64() + rowSize);
                }
                return false;
            }
            catch { return false; }
            finally { Marshal.FreeHGlobal(buffer); }
        }

        private static bool TryFindListeningPidV6(string host, int port, out int pid)
        {
            pid = 0;
            const int AF_INET6 = 23;
            const int TCP_TABLE_OWNER_PID_LISTENER = 3;
            int size = 0;
            GetExtendedTcpTable(IntPtr.Zero, ref size, true, AF_INET6, TCP_TABLE_OWNER_PID_LISTENER, 0);
            if (size <= 0) return false;
            IntPtr buffer = Marshal.AllocHGlobal(size);
            try
            {
                int ret = GetExtendedTcpTable(buffer, ref size, true, AF_INET6, TCP_TABLE_OWNER_PID_LISTENER, 0);
                if (ret != 0) return false;
                int count = Marshal.ReadInt32(buffer);
                IntPtr rowPtr = new IntPtr(buffer.ToInt64() + 4);
                int rowSize = Marshal.SizeOf(typeof(MIB_TCP6ROW_OWNER_PID));
                for (int i = 0; i < count; i++)
                {
                    var row = (MIB_TCP6ROW_OWNER_PID)Marshal.PtrToStructure(rowPtr, typeof(MIB_TCP6ROW_OWNER_PID));
                    int localPort = (int)(((row.localPort & 0xFF) << 8) | ((row.localPort >> 8) & 0xFF));
                    if (localPort == port && row.localAddr != null && row.localAddr.Length == 16)
                    {
                        var addr = new IPAddress(row.localAddr);
                        if (LocalAddressMatchesProbeHost(addr, host))
                        {
                            pid = (int)row.owningPid;
                            return pid > 0;
                        }
                    }
                    rowPtr = new IntPtr(rowPtr.ToInt64() + rowSize);
                }
                return false;
            }
            catch { return false; }
            finally { Marshal.FreeHGlobal(buffer); }
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct MIB_TCPROW_OWNER_PID
        {
            public uint state;
            public uint localAddr;
            public int localPort;
            public uint remoteAddr;
            public int remotePort;
            public uint owningPid;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct MIB_TCP6ROW_OWNER_PID
        {
            [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)]
            public byte[] localAddr;
            public uint localScopeId;
            public uint localPort;
            [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)]
            public byte[] remoteAddr;
            public uint remoteScopeId;
            public uint remotePort;
            public uint state;
            public uint owningPid;
        }

        [DllImport("iphlpapi.dll", SetLastError = true)]
        private static extern int GetExtendedTcpTable(IntPtr pTcpTable, ref int pdwSize, bool bOrder, int ulAf, int tableClass, uint reserved);

        private void StartTunnelSupervisor()
        {
            if (CustomDomainSettings.IsCustomDomainEnabled())
                return;
            if (endpoint == null || tunnelSupervisor != null || disposed || stopRequested)
                return;
            tunnelSupervisorAttempted = true;
            tunnelRestartPending = false;
            // A local-only installation has no SSH gateway. Starting the
            // supervisor there creates a permanent retry loop and a false
            // unconfirmed shutdown. Keep partial configurations diagnosable.
            var sshState = Path.Combine(root, ".state", "ssh-v2");
            if (!File.Exists(Path.Combine(sshState, "gateway.json")) &&
                !File.Exists(Path.Combine(sshState, "public-url.dpapi")))
                return;
            var generation = ++tunnelRestartGeneration;
            var python = Path.Combine(root, ".venv", "Scripts", "python.exe");
            var start = new ProcessStartInfo
            {
                FileName = python,
                Arguments = "-u \"start-public.py\" --gui --tunnel-only --access-mode full",
                WorkingDirectory = root,
                CreateNoWindow = true,
                UseShellExecute = false,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
            };
            start.EnvironmentVariables["PYTHONUTF8"] = "1";
            var process = new Process { StartInfo = start, EnableRaisingEvents = true };
            process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs args)
            {
                HandleTunnelSupervisorLine(process, generation, args.Data);
            };
            process.ErrorDataReceived += delegate { };
            process.Exited += delegate
            {
                HandleTunnelSupervisorExit(process, generation);
            };
            try
            {
                if (!process.Start())
                {
                    process.Dispose();
                    ScheduleTunnelRestart(generation, "start-failed");
                    return;
                }
                lock (tunnelSync)
                {
                    tunnelExitUnconfirmed = false;
                    tunnelSupervisor = process;
                }
                UpdateTunnelState("starting", "", TunnelReconnectAttempt, false);
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
            }
            catch (Exception)
            {
                lock (tunnelSync)
                {
                    if (tunnelSupervisor == process)
                        tunnelSupervisor = null;
                }
                try
                {
                    if (!process.HasExited)
                    {
                        try { process.StandardInput.WriteLine("STOP"); process.StandardInput.Flush(); }
                        catch (IOException) { }
                        catch (InvalidOperationException) { }
                        if (!process.WaitForExit(3000))
                            KillTree(process.Id);
                    }
                }
                catch (InvalidOperationException) { }
                catch (System.ComponentModel.Win32Exception) { }
                finally { process.Dispose(); }
                ScheduleTunnelRestart(generation, "start-failed");
            }
        }

        private void HandleTunnelSupervisorLine(Process source, int generation, string line)
        {
            if (string.IsNullOrEmpty(line) || !line.StartsWith("MCP_GUI\t", StringComparison.Ordinal))
                return;
            var fields = line.Split('\t');
            if (fields.Length != 3 && fields.Length != 4)
                return;
            var phase = fields[1];
            var reason = fields[2];
            var attempt = 0;
            if (fields.Length == 4)
                int.TryParse(fields[3], System.Globalization.NumberStyles.Integer,
                    System.Globalization.CultureInfo.InvariantCulture, out attempt);

            if (disposed || dispatcher.HasShutdownStarted || dispatcher.HasShutdownFinished)
                return;
            dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
            {
                if (disposed || stopRequested || generation != tunnelRestartGeneration)
                    return;
                lock (tunnelSync)
                {
                    if (tunnelSupervisor != source)
                        return;
                }
                if (phase == "proxy-config")
                {
                    ProxyConfigured = reason == "proxy-configured";
                    return;
                }
                if (phase == "fallback-result")
                {
                    FallbackFailureReason = reason;
                    return;
                }
                if (phase == "starting")
                {
                    ProxyConfigured = false;
                    FallbackFailureReason = null;
                }
                if (phase == "fallback-online")
                {
                    string fallback;
                    if (!TunnelRecoverySettings.TryFallbackUrl(reason, out fallback)) return;
                    TunnelPublicUrl = fallback;
                    tunnelCrashCount = 0;
                    UpdateTunnelState("fallback-online", "", 0, true);
                }
                else if (phase == "failed-waiting")
                {
                    TunnelPublicUrl = null;
                    UpdateTunnelState("failed-waiting", reason, attempt, false);
                }
                else if (phase == "online")
                {
                    TunnelPublicUrl = null;
                    tunnelCrashCount = 0;
                    UpdateTunnelState("online", "", 0, true);
                }
                else if (phase == "reconnecting")
                {
                    TunnelPublicUrl = null;
                    var nextAttempt = attempt > 0 ? attempt : Math.Max(1, TunnelReconnectAttempt + 1);
                    UpdateTunnelState("reconnecting", reason, nextAttempt, false);
                }
                else if (phase == "reclaiming")
                {
                    TunnelPublicUrl = null;
                    var nextAttempt = attempt > 0 ? attempt : Math.Max(1, TunnelReconnectAttempt);
                    UpdateTunnelState("reclaiming", reason, nextAttempt, false);
                }
                else if (phase == "error")
                {
                    TunnelPublicUrl = null;
                    UpdateTunnelState("error", reason, TunnelReconnectAttempt, false);
                }
                else if (phase == "starting" || phase == "connecting" || phase == "local-ready" || phase == "external")
                {
                    UpdateTunnelState(phase, reason, TunnelReconnectAttempt, false);
                }
            }));
        }

        private void HandleTunnelSupervisorExit(Process source, int generation)
        {
            lock (tunnelSync)
            {
                // Once the stop worker takes ownership, it alone waits and disposes.
                if (tunnelStopOwner == source)
                    return;
                if (tunnelSupervisor == source)
                {
                    // The event callback may retire the process before the stop worker.
                    // Preserve the exit outcome until a new supervisor replaces it.
                    try { tunnelExitUnconfirmed = source.ExitCode != 0; }
                    catch (Exception) { tunnelExitUnconfirmed = true; }
                    tunnelSupervisor = null;
                }
            }
            try { source.Dispose(); }
            catch (Exception) { }
            ScheduleTunnelRestart(generation, "ssh-failed");
        }

        private void ScheduleTunnelRestart(int generation, string reason)
        {
            if (disposed || dispatcher.HasShutdownStarted || dispatcher.HasShutdownFinished)
                return;
            dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
            {
                if (disposed || stopRequested || generation != tunnelRestartGeneration || current == null)
                    return;
                bool backendExited;
                try { backendExited = current.HasExited; }
                catch (InvalidOperationException) { backendExited = true; }
                if (backendExited)
                    return;
                if (Mode != FullAccessMode.Running && Mode != FullAccessMode.Launching)
                    return;

                TunnelPublicUrl = null;
                if (tunnelCrashCount >= 8)
                {
                    UpdateTunnelState("failed-waiting", reason, 8, false);
                    return;
                }
                tunnelCrashCount++;
                var nextAttempt = Math.Min(8, Math.Max(TunnelReconnectAttempt + 1, tunnelCrashCount));
                var delaySeconds = Math.Min(30, 2 << Math.Min(4, tunnelCrashCount - 1)) * (0.75 + 0.5 * tunnelJitter.NextDouble());
                tunnelRestartPending = true;
                var scheduledGeneration = ++tunnelRestartGeneration;
                UpdateTunnelState("reconnecting", reason, nextAttempt, false);

                Task.Run(async delegate
                {
                    await Task.Delay(TimeSpan.FromSeconds(delaySeconds)).ConfigureAwait(false);
                    if (disposed || dispatcher.HasShutdownStarted || dispatcher.HasShutdownFinished)
                        return;
                    dispatcher.BeginInvoke(DispatcherPriority.Normal, new Action(delegate
                    {
                        if (disposed || stopRequested || !tunnelRestartPending ||
                            scheduledGeneration != tunnelRestartGeneration || current == null)
                            return;
                        tunnelRestartPending = false;
                        StartTunnelSupervisor();
                    }));
                });
            }));
        }

        private void UpdateTunnelState(string phase, string reason, int attempt, bool raiseOnline)
        {
            var changed = TunnelPhase != phase || TunnelReason != reason || TunnelReconnectAttempt != attempt;
            TunnelPhase = phase;
            if (phase != "fallback-online") TunnelPublicUrl = null;
            TunnelReason = reason;
            TunnelReconnectAttempt = attempt;
            if (changed)
                NotifyChanged();
            if (raiseOnline)
            {
                var online = TunnelOnline;
                if (!disposed && online != null)
                    online(this, EventArgs.Empty);
            }
        }

        private void StopTunnelSupervisor()
        {
            tunnelRestartPending = false;
            tunnelRestartGeneration++;
            Process process;
            lock (tunnelSync)
            {
                stopUnconfirmed |= tunnelExitUnconfirmed;
                process = tunnelSupervisor;
                tunnelSupervisor = null;
                if (process != null) tunnelStopOwner = process;
            }
            if (process == null)
                return;
            try
            {
                if (!process.HasExited)
                {
                    try
                    {
                        process.StandardInput.WriteLine("STOP");
                        process.StandardInput.Flush();
                    }
                    catch (IOException) { }
                    catch (InvalidOperationException) { }
                    try
                    {
                        if (!process.WaitForExit(StopTimeoutMilliseconds))
                        {
                            stopUnconfirmed = true;
                            KillTree(process.Id);
                        }
                        else if (process.ExitCode != 0)
                            stopUnconfirmed = true;
                    }
                    catch (InvalidOperationException) { stopUnconfirmed = true; }
                    catch (System.ComponentModel.Win32Exception) { stopUnconfirmed = true; }
                }
                else if (process.ExitCode != 0)
                    stopUnconfirmed = true;
            }
            catch (InvalidOperationException) { stopUnconfirmed = true; }
            finally
            {
                try { process.Dispose(); }
                catch (Exception) { }
                lock (tunnelSync)
                {
                    if (tunnelStopOwner == process) tunnelStopOwner = null;
                }
            }
        }

        internal Task StopAsync()
        {
            dispatcher.VerifyAccess();
            startGeneration++;
            var process = current;
            InvalidatePortObservation();
            if (stopTask != null) return stopTask;
            if (process == null)
            {
                if (exitCleanupPending) return exitCleanupTask;
                poll.Stop();
                if (restartBlocked)
                    SetState(FullAccessMode.Faulted, "emergency-restart-blocked");
                else if (Mode != FullAccessMode.Idle)
                    SetState(FullAccessMode.Idle, "");
                return Task.FromResult<object>(null);
            }

            stopRequested = true;
            tunnelRestartPending = false;
            tunnelRestartGeneration++;
            TunnelPhase = "";
            TunnelReason = "";
            TunnelPublicUrl = null;
            FallbackFailureReason = null;
            ProxyConfigured = false;
            TunnelReconnectAttempt = 0;
            SetState(FullAccessMode.Stopping, "");
            SignalOwnedShim();
            stopTask = StopOwnedProcessAsync(process);
            return stopTask;
        }

        private async Task StopOwnedProcessAsync(Process process)
        {
            await Task.Run(() => RequestStop(process));
            // A process signal is not confirmation of dispatcher-observed exit
            // and completion of the separately owned supervisor's cleanup.
            if (current == process) Sample();
            await exitCleanupTask;
        }

        // The dispatcher owns the per-launch event. Only the shim broadcasts
        // Ctrl+C, inside its own console, so the GUI cannot receive that signal.
        private void SignalOwnedShim()
        {
            try
            {
                if (stopSignal == null || !stopSignal.Set()) stopUnconfirmed = true;
            }
            catch (IOException) { stopUnconfirmed = true; }
            catch (ObjectDisposedException) { stopUnconfirmed = true; }
            catch (UnauthorizedAccessException) { stopUnconfirmed = true; }
        }

        private void ReleaseStopSignal()
        {
            if (stopSignal == null) return;
            stopSignal.Dispose();
            stopSignal = null;
        }

        private void RequestStop(Process process)
        {
            var pid = 0;
            try { pid = process.Id; }
            catch (InvalidOperationException) { stopUnconfirmed = true; return; }

            try
            {
                if (!process.WaitForExit(StopTimeoutMilliseconds))
                {
                    // Mark the outcome before attempting forced cleanup, so the
                    // polling thread cannot mistake the resulting exit for a clean stop.
                    stopUnconfirmed = true;
                    KillTree(pid);
                }
            }
            catch (InvalidOperationException) { stopUnconfirmed = true; }
            catch (System.ComponentModel.Win32Exception) { stopUnconfirmed = true; }
        }

        private static void KillTree(int pid)
        {
            try
            {
                using (var killer = Process.Start(new ProcessStartInfo("taskkill.exe", "/T /F /PID " + pid)
                {
                    CreateNoWindow = true,
                    UseShellExecute = false,
                }))
                {
                    if (killer != null)
                        killer.WaitForExit(6000);
                }
            }
            catch (System.ComponentModel.Win32Exception) { }
            catch (InvalidOperationException) { }
        }

        private void SetState(FullAccessMode mode, string reason)
        {
            if (Mode == mode && Reason == reason)
                return;
            Mode = mode;
            Reason = reason;
            NotifyChanged();
        }

        private void NotifyChanged()
        {
            var changed = Changed;
            if (!disposed && changed != null)
                changed(this, EventArgs.Empty);
        }

        public void Dispose()
        {
            dispatcher.VerifyAccess();
            if (disposed)
                return;
            disposed = true;
            startGeneration++;
            portProbe.Dispose();
            idlePortPoll.Stop();
            idlePortPoll.Tick -= ObserveIdlePort;
            poll.Stop();
            poll.Tick -= Sample;
            var process = current;
            if (process != null && !stopRequested)
            {
                SignalOwnedShim();
                Task.Run(() => RequestStop(process));
            }
            ReleaseStopSignal();
            Task.Run(new Action(StopTunnelSupervisor));
        }
    }
}
