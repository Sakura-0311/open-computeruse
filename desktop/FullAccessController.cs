using System;
using System.Diagnostics;
using System.IO;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    public enum FullAccessMode
    {
        Idle, Launching, Running, Stopping, Faulted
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

        private readonly Dispatcher dispatcher;
        private readonly string root;
        private readonly McpEndpointSettings endpoint;
        private readonly DispatcherTimer poll;
        private readonly object tunnelSync = new object();
        private Process current;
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
        private readonly Random tunnelJitter = new Random();
        private bool? portListeningCached;
        private long lastPortProbeTicks;
        private long portObservationTicks;
        private readonly LatestReadRefresh<bool?> portProbe;
        private readonly DispatcherTimer idlePortPoll;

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
                McpEndpointSettings loadedEndpoint;
                return !restartBlocked && endpoint != null && root != null && !RuntimeController.HasPendingRecovery(root) && McpEndpoint.TryLoad(root, out loadedEndpoint) &&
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

        internal void InvalidatePortObservation()
        {
            dispatcher.VerifyAccess();
            portProbe.Invalidate();
            lastPortProbeTicks = 0;
            portObservationTicks = 0;
            portListeningCached = null;
        }

        private void RefreshPortListeningAsync()
        {
            dispatcher.VerifyAccess();
            if (disposed || endpoint == null || (stopRequested && current != null) || Mode == FullAccessMode.Stopping)
                return;
            bool stale = portListeningCached.HasValue && !PortStatusKnown;
            if (stale) portListeningCached = null;
            long now = Stopwatch.GetTimestamp();
            if (now - lastPortProbeTicks < Stopwatch.Frequency * 8 / 10)
            { if (stale) NotifyChanged(); return; }
            lastPortProbeTicks = now;
            var owner = current;
            var expectedMode = Mode;
            portProbe.Refresh(ProbePortListening,
                result => ApplyPortObservation(owner, expectedMode, result),
                () => ApplyPortObservation(owner, expectedMode, null));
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
            portListeningCached = listening;
            portObservationTicks = portProbe.LastObservation;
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
            if (previous != listening) NotifyChanged();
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
            InvalidatePortObservation();
            portListeningCached = listening;
            portObservationTicks = observation;
            lastPortProbeTicks = listening.HasValue ? Stopwatch.GetTimestamp() : 0;
            var reason = listening == true ? "port-busy" : "port-unknown";
            if (Mode == FullAccessMode.Faulted && Reason == reason) NotifyChanged();
            else SetState(FullAccessMode.Faulted, reason);
        }

        internal void Start()
        {
            dispatcher.VerifyAccess();
            if (disposed || current != null)
                return;

            InvalidatePortObservation();
            if (restartBlocked)
            {
                SetState(FullAccessMode.Faulted, "emergency-restart-blocked");
                return;
            }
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
            var launchObservation = Stopwatch.GetTimestamp();
            var launchPort = ProbePortListening();
            if (launchPort != false)
            {
                PublishRejectedLaunchProbe(launchPort, launchObservation);
                return;
            }

            var start = new ProcessStartInfo
            {
                FileName = ShimPath,
                Arguments = FullAccessShim.Argument + " \"" +
                    Path.Combine(root, ".venv", "Scripts", "python.exe") + "\" -m open_computeruse serve --access-mode full",
                WorkingDirectory = root,
                // The shim allocates the visible console the backend requires and re-enables
                // CTRL+C inside it; a piped or hidden console would fail the backend's gates.
                UseShellExecute = true,
                WindowStyle = ProcessWindowStyle.Normal,
            };

            try
            {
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
                if (!(error is System.ComponentModel.Win32Exception) && !(error is InvalidOperationException))
                    throw;
                current = null;
                SetState(FullAccessMode.Faulted, "start-failed");
                return;
            }

            if (current == null)
            {
                SetState(FullAccessMode.Faulted, "start-failed");
                return;
            }

            stopRequested = false;
            stopTask = null;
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
                InvalidatePortObservation();
                poll.Stop();
                if (exitCleanupPending)
                    return;
                exitCleanupPending = true;
                var requested = stopRequested;
                var listened = everListened;
                var reason = restartBlocked ? "emergency-restart-blocked" : requested ? "" : code == 23 ? "emergency-hotkey-unavailable" : code == 24 ? "update-recovery" : listened ? "exited" : code == 2 ? "gates" : "exited";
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
            try
            {
                using (var client = new TcpClient())
                {
                    var connect = client.ConnectAsync(endpoint.BindHost, endpoint.BindPort);
                    if (!connect.Wait(ProbeTimeoutMilliseconds))
                        return null;
                    return client.Connected;
                }
            }
            catch (AggregateException error)
            {
                var socket = error.GetBaseException() as SocketException;
                return socket != null && socket.SocketErrorCode == SocketError.ConnectionRefused ? (bool?)false : null;
            }
            catch (SocketException error) { return error.SocketErrorCode == SocketError.ConnectionRefused ? (bool?)false : null; }
            catch (ObjectDisposedException) { return null; }
        }

        private void StartTunnelSupervisor()
        {
            if (CustomDomainSettings.IsCustomDomainEnabled())
                return;
            if (endpoint == null || tunnelSupervisor != null || disposed || stopRequested)
                return;
            tunnelSupervisorAttempted = true;
            tunnelRestartPending = false;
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

        private void RequestStop(Process process)
        {
            var pid = 0;
            try { pid = process.Id; }
            catch (InvalidOperationException) { stopUnconfirmed = true; return; }

            // Ctrl+C lets the backend unwind its own shutdown path (hotkey release and
            // worker teardown) instead of being terminated mid-flight.
            try
            {
                SetConsoleCtrlHandler(IntPtr.Zero, true);
                FreeConsole();
                if (AttachConsole((uint)pid))
                {
                    GenerateConsoleCtrlEvent(0, 0);
                    FreeConsole();
                }
                SetConsoleCtrlHandler(IntPtr.Zero, false);
            }
            catch (DllNotFoundException) { }
            catch (EntryPointNotFoundException) { }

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
            portProbe.Dispose();
            idlePortPoll.Stop();
            idlePortPoll.Tick -= ObserveIdlePort;
            poll.Stop();
            poll.Tick -= Sample;
            if (current != null && !stopRequested)
                Task.Run(() => RequestStop(current));
            Task.Run(new Action(StopTunnelSupervisor));
        }

        [DllImport("kernel32.dll")]
        private static extern bool AttachConsole(uint processId);

        [DllImport("kernel32.dll")]
        private static extern bool FreeConsole();

        [DllImport("kernel32.dll")]
        private static extern bool GenerateConsoleCtrlEvent(uint controlEvent, uint processGroupId);

        [DllImport("kernel32.dll")]
        private static extern bool SetConsoleCtrlHandler(IntPtr handler, bool add);
    }
}
