using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    public enum LauncherMode
    {
        Idle, Starting, Connecting, Online, Reconnecting, TunnelFailed, Stopping, Faulted
    }

    public enum ControlActivity
    {
        Unavailable, Idle, Active, Pausing, Paused, Emergency
    }

    public sealed class RuntimeController : IDisposable
    {
        private const string StatusPrefix = "MCP_GUI\t";
        private const string ProjectName = "open-computeruse";
        private const int StopTimeoutMilliseconds = 15000;
        private static readonly Regex ControlTargetFormat = new Regex(@"\A[a-z0-9][a-z0-9._ -]{0,59}\.exe\z");
        private static readonly HashSet<string> Reasons = new HashSet<string>(StringComparer.Ordinal)
        {
            "missing-config", "missing-root", "missing-env", "missing-public", "update-recovery",
            "port-busy", "start-failed", "backend-exited", "emergency-hotkey-unavailable", "emergency-restart-blocked",
            "ssh-failed", "gateway-check", "already-running", "backend-timeout",
            "job-failed", "shutdown-timeout", "tunnel-blocked", "remote-port-busy",
            "reclaiming", "dns-failed", "connect-timeout", "tls-failed", "node-refused", "proxy-blocked",
            "identity-acl-failed", "ssh-security", "remote-disabled", "fallback-trying", "fallback-disabled", "resume", "proxy-configured", "proxy-none",
            "fallback-not-installed", "fallback-not-logged-in", "fallback-busy", "fallback-unavailable", "fallback-failed"
        };

        private sealed class Run
        {
            public readonly Process Process;
            public readonly object InputLock = new object();
            public readonly DateTimeOffset StartedUtc;
            public readonly TaskCompletionSource<object> Finished = new TaskCompletionSource<object>();
            public readonly bool LocalOnly;
            public bool StopRequested;
            public bool ReportedStopped;
            public bool EmergencyObserved;
            public volatile bool ForcedStop;
            public int StopSignalSent;
            public string FailureReason;

            public Run(Process process, DateTimeOffset startedUtc, bool localOnly = false)
            {
                Process = process;
                StartedUtc = startedUtc;
                LocalOnly = localOnly;
            }
        }

        // Backend watchdog: an unexpected backend exit restarts automatically
        // (safe-mode credentials are persisted, so clients stay linked), but
        // only within a small budget so a crash loop surfaces as Faulted
        // instead of spinning forever.
        private const int MaxWatchdogRestarts = 8;
        private readonly Random watchdogJitter = new Random();
        private static readonly TimeSpan WatchdogWindow = TimeSpan.FromMinutes(10);
        private static readonly TimeSpan ControlConnectTimeout = TimeSpan.FromSeconds(10);

        private readonly Dispatcher dispatcher;
        private readonly DispatcherTimer controlConnectTimer;
        private readonly List<DateTimeOffset> watchdogRestarts = new List<DateTimeOffset>();
        private Run current;
        private bool disposed;
        private bool restartPending;
        private bool restartBlocked;
        private int restartGeneration;

        public RuntimeController(Dispatcher dispatcher)
        {
            if (dispatcher == null)
                throw new ArgumentNullException("dispatcher");
            this.dispatcher = dispatcher;
            controlConnectTimer = new DispatcherTimer(ControlConnectTimeout, DispatcherPriority.Background, OnControlConnectTimeout, dispatcher);
            controlConnectTimer.Stop();
            Root = FindRoot();
            Mode = CanStart ? LauncherMode.Idle : LauncherMode.Faulted;
            Reason = CanStart ? "" : MissingReason();
        }

        public string Root { get; private set; }
        public LauncherMode Mode { get; private set; }
        public bool LocalReady { get; private set; }
        public bool ObservingExternal { get; private set; }
        public bool ControlConnectTimedOut { get; private set; }
        public ControlActivity Activity { get; private set; }
        public string ControlTarget { get; private set; }
        public string Reason { get; private set; }
        public int ReconnectAttempt { get; private set; }
        public string FallbackUrl { get; private set; }
        public string FallbackFailureReason { get; private set; }
        public bool ProxyConfigured { get; private set; }
        public event EventHandler Changed;

        internal bool OwnedStopConfirmed
        {
            get { return current == null && !restartPending && !restartBlocked; }
        }

        public bool CanToggleControl
        {
            get
            {
                return LocalReady && !ObservingExternal && current != null && !current.StopRequested &&
                    (Activity == ControlActivity.Idle || Activity == ControlActivity.Active ||
                     Activity == ControlActivity.Paused);
            }
        }

        public bool HasSshConfig
        {
            get
            {
                return Root != null &&
                    File.Exists(Path.Combine(Root, "start-public.py")) &&
                    File.Exists(StatePath("gateway.json")) &&
                    File.Exists(StatePath("known_hosts")) &&
                    File.Exists(StatePath("id_ed25519"));
            }
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct RecoveryFileInfo
        {
            public uint Attributes, CreationLow, CreationHigh, AccessLow, AccessHigh, WriteLow, WriteHigh;
            public uint VolumeSerial, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetFileInformationByHandle(Microsoft.Win32.SafeHandles.SafeFileHandle file, out RecoveryFileInfo info);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern uint GetFinalPathNameByHandle(Microsoft.Win32.SafeHandles.SafeFileHandle file, StringBuilder path, uint size, uint flags);

        private static bool IsSafeHandoffFile(string path)
        {
            if (path.StartsWith(@"\\", StringComparison.Ordinal)) return false;
            for (string current = path; !String.IsNullOrEmpty(current); current = Path.GetDirectoryName(current))
            {
                var attrs = File.GetAttributes(current);
                if ((attrs & FileAttributes.ReparsePoint) != 0 ||
                    ((attrs & FileAttributes.Directory) != 0) != !String.Equals(current, path, StringComparison.Ordinal))
                    return false;
            }
            return true;
        }

        private static bool IsHandoffHandle(FileStream file, string path)
        {
            RecoveryFileInfo info;
            if (!GetFileInformationByHandle(file.SafeFileHandle, out info) || info.Links != 1 ||
                (info.Attributes & (uint)(FileAttributes.Directory | FileAttributes.ReparsePoint)) != 0)
                return false;
            var final = new StringBuilder(32768);
            uint count = GetFinalPathNameByHandle(file.SafeFileHandle, final, (uint)final.Capacity, 0);
            if (count == 0 || count >= final.Capacity) return false;
            string actual = final.ToString();
            return actual.StartsWith(@"\\?\", StringComparison.Ordinal) &&
                String.Equals(Path.GetFullPath(actual.Substring(4)), path, StringComparison.OrdinalIgnoreCase);
        }

        internal static bool VerifyUpdateHandoff(string root, string verifiedPath, Func<string> desktopDirectory)
        {
            try
            {
                root = Path.GetFullPath(root);
                string installPrefix = root.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
                string canonical = Path.Combine(root, AppPaths.CanonicalExeName);
                verifiedPath = Path.GetFullPath(verifiedPath);
                if (!IsSafeHandoffFile(verifiedPath)) return false;
                string json;
                using (var file = File.Open(verifiedPath, FileMode.Open, FileAccess.Read, FileShare.Read))
                {
                    if (!IsHandoffHandle(file, verifiedPath) || file.Length > 8 * 1024 * 1024) return false;
                    using (var reader = new StreamReader(file, Encoding.UTF8)) json = reader.ReadToEnd();
                }
                var rows = new JavaScriptSerializer { MaxJsonLength = 8 * 1024 * 1024 }.DeserializeObject(json) as object[];
                if (rows == null || rows.Length == 0) return false;
                var targets = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                string desktopHash = null;
                foreach (object entry in rows)
                {
                    var row = entry as Dictionary<string, object>;
                    object rawRel, rawHash, attempted, desktop;
                    if (row == null || !row.TryGetValue("rel", out rawRel) || !(rawRel is string) ||
                        !row.TryGetValue("newHash", out rawHash) || !(rawHash is string) ||
                        !Regex.IsMatch((string)rawHash, "^[a-f0-9]{64}$") ||
                        !row.TryGetValue("attempted", out attempted) || !(attempted is bool) || !(bool)attempted) return false;
                    string rel = (string)rawRel;
                    string hash = (string)rawHash;
                    var pieces = rel.Split('\\', '/');
                    if (Path.IsPathRooted(rel) || pieces.Any(part => part.Length == 0 ||
                        part.EndsWith(".", StringComparison.Ordinal) || part.EndsWith(" ", StringComparison.Ordinal) ||
                        Regex.IsMatch(part, "[:<>\"|?*\\x00-\\x1f]|^(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\\.|$)")))
                        return false;
                    string target = Path.GetFullPath(Path.Combine(root, rel));
                    if (!target.StartsWith(installPrefix, StringComparison.OrdinalIgnoreCase)) return false;
                    if (row.TryGetValue("desktopEntry", out desktop))
                    {
                        object existed;
                        if (desktopHash != null || !(desktop is string) ||
                            !row.TryGetValue("existed", out existed) || !(existed is bool) || !(bool)existed ||
                            pieces.Length != 1 || !(String.Equals(rel, AppPaths.CanonicalExeName, StringComparison.OrdinalIgnoreCase) ||
                            String.Equals(rel, AppPaths.PreviousExeName, StringComparison.OrdinalIgnoreCase) ||
                            String.Equals(rel, AppPaths.LegacyExeName, StringComparison.OrdinalIgnoreCase)))
                            return false;
                        string folder = desktopDirectory();
                        if (String.IsNullOrWhiteSpace(folder)) return false;
                        target = Path.GetFullPath(Path.Combine(folder, rel));
                        if (!String.Equals((string)desktop, target, StringComparison.OrdinalIgnoreCase) ||
                            target.StartsWith(installPrefix, StringComparison.OrdinalIgnoreCase)) return false;
                        desktopHash = hash;
                    }
                    if (targets.ContainsKey(target) || !IsSafeHandoffFile(target)) return false;
                    targets.Add(target, hash);
                }
                string canonicalHash;
                if (desktopHash != null && (!targets.TryGetValue(canonical, out canonicalHash) ||
                    !String.Equals(canonicalHash, desktopHash, StringComparison.Ordinal))) return false;
                using (var sha = SHA256.Create())
                {
                    foreach (var target in targets)
                    {
                        using (var file = File.Open(target.Key, FileMode.Open, FileAccess.Read, FileShare.Read))
                        {
                            if (!IsHandoffHandle(file, target.Key)) return false;
                            string hash = BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
                            if (!String.Equals(hash, target.Value, StringComparison.Ordinal)) return false;
                        }
                    }
                }
                return true;
            }
            catch (Exception) { return false; }
        }



        internal static bool HasPendingRecovery(string root)
        {
            if (String.IsNullOrEmpty(root)) return false;
            var directory = Path.Combine(root, ".state", "update-recovery");
            for (string path = directory; !String.IsNullOrEmpty(path); path = Path.GetDirectoryName(path))
            {
                try { if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) return true; }
                catch (FileNotFoundException) { }
                catch (DirectoryNotFoundException) { }
                catch (Exception ex) { if (!ApprovalScopeSettingsStore.IsSettingsError(ex)) throw; return true; }
            }
            try { File.GetAttributes(Path.Combine(directory, "journal.json")); return true; }
            catch (FileNotFoundException) { }
            catch (DirectoryNotFoundException) { }
            catch (Exception ex) { if (!ApprovalScopeSettingsStore.IsSettingsError(ex)) throw; return true; }
            var lockPath = Path.Combine(root, ".state", "update-recovery.lock");
            try
            {
                var attrs = File.GetAttributes(lockPath);
                if ((attrs & (FileAttributes.ReparsePoint | FileAttributes.Directory)) != 0) return true;
                using (File.Open(lockPath, FileMode.Open, FileAccess.ReadWrite, FileShare.None)) { }
                return false;
            }
            catch (FileNotFoundException) { return false; }
            catch (DirectoryNotFoundException) { return false; }
            catch (Exception ex)
            {
                if (!ApprovalScopeSettingsStore.IsSettingsError(ex)) throw;
                var winError = ex.HResult & 0xffff;
                if (!(ex is IOException) || (winError != 32 && winError != 33)) return true;
                // The worker commits all new file hashes before retiring the
                // pending journal atomically. Only that handoff permits launch.
                var verifiedPath = Path.Combine(directory, "journal-verified.json");
                return !VerifyUpdateHandoff(root, verifiedPath, () => Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory));
            }
        }

        public bool RecoveryPending { get { return HasPendingRecovery(Root); } }

        public bool HasLocalEnv
        {
            get
            {
                McpEndpointSettings endpoint;
                return Root != null && !RecoveryPending && McpEndpoint.TryLoad(Root, out endpoint) &&
                    !File.Exists(Path.Combine(Root, ".state", "install-incomplete")) &&
                    File.Exists(Path.Combine(Root, ".venv", "Scripts", "python.exe")) &&
                    File.Exists(Path.Combine(Root, "src", "open_computeruse", "__main__.py"));
            }
        }

        public static bool IsExtensionModeEnabled()
        {
            try
            {
                var cfgPath = Path.Combine(AppPaths.GetUserDataDir(), "tunnel-extension.json");
                if (!File.Exists(cfgPath))
                    return false;
                var raw = File.ReadAllText(cfgPath, Encoding.UTF8);
                var dict = new JavaScriptSerializer().DeserializeObject(raw) as Dictionary<string, object>;
                if (dict == null)
                    return false;
                object modeObj;
                if (!dict.TryGetValue("mode", out modeObj) || !Equals(modeObj as string, "tailscale_funnel"))
                    return false;
                object tsObj;
                if (dict.TryGetValue("tailscale_funnel", out tsObj))
                {
                    var ts = tsObj as Dictionary<string, object>;
                    object enObj;
                    if (ts != null && ts.TryGetValue("enabled", out enObj) && enObj is bool)
                        return (bool)enObj;
                }
                return false;
            }
            catch
            {
                return false;
            }
        }

        public bool CanStart
        {
            get
            {
                return !restartBlocked && HasLocalEnv && (HasSshConfig || IsExtensionModeEnabled() || CustomDomainSettings.IsCustomDomainEnabled());
            }
        }

        // Which first-run prerequisite is missing, so the UI can say exactly
        // what to do next instead of one generic "config not found" message.
        public string MissingReason()
        {
            if (restartBlocked)
                return "emergency-restart-blocked";
            if (Root == null)
                return "missing-root";
            if (RecoveryPending)
                return "update-recovery";
            if (!HasLocalEnv)
                return "missing-env";
            return "missing-public";
        }

        // Re-evaluate first-run prerequisites after e.g. the one-click
        // environment install finishes, without restarting the console.
        public void Recheck()
        {
            dispatcher.VerifyAccess();
            if (disposed || current != null)
                return;
            if (Root == null)
                Root = FindRoot();
            if (Mode == LauncherMode.Idle || Mode == LauncherMode.Faulted)
                SetState(CanStart ? LauncherMode.Idle : LauncherMode.Faulted, false,
                    CanStart ? "" : MissingReason());
        }

        public bool HasUrl
        {
            get
            {
                if (CustomDomainSettings.IsCustomDomainEnabled())
                    return true;
                return Root != null && File.Exists(StatePath("gateway.json")) &&
                    File.Exists(StatePath("public-url.dpapi"));
            }
        }

        private static string FindRoot()
        {
            return AppPaths.FindProjectRoot(AppDomain.CurrentDomain.BaseDirectory,
                Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), ProjectName);
        }

        private string StatePath(string name)
        {
            return Path.Combine(Root, ".state", "ssh-v2", name);
        }

        public void Start()
        {
            dispatcher.VerifyAccess();
            ResetWatchdog();
            StartInternal(localOnly: false);
        }

        public void StartLocalOnly()
        {
            dispatcher.VerifyAccess();
            ResetWatchdog();
            StartInternal(localOnly: true);
        }

        private void ResetWatchdog()
        {
            watchdogRestarts.Clear();
            restartPending = false;
            restartGeneration++;
        }

        private void StartInternal(bool localOnly)
        {
            if (disposed || current != null)
                return;
            if (restartBlocked)
            {
                SetState(LauncherMode.Faulted, false, "emergency-restart-blocked");
                return;
            }
            if (Root == null)
                Root = FindRoot();
            if (!localOnly)
            {
                if (!CanStart)
                {
                    SetState(LauncherMode.Faulted, false, MissingReason());
                    return;
                }
                if (CustomDomainSettings.IsCustomDomainEnabled() || (!HasSshConfig && IsExtensionModeEnabled()))
                    localOnly = true;
            }
            else if (!HasLocalEnv)
            {
                SetState(LauncherMode.Faulted, false, MissingReason());
                return;
            }

            StartPythonProcess(
                localOnly ? "-u -m open_computeruse serve --stop-on-stdin" : "-u \"start-public.py\" --gui",
                localOnly);
        }

        private void StartPythonProcess(string arguments, bool localOnly)
        {
            var start = new ProcessStartInfo
            {
                FileName = Path.Combine(Root, ".venv", "Scripts", "python.exe"),
                Arguments = arguments,
                WorkingDirectory = Root,
                CreateNoWindow = true,
                UseShellExecute = false,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8
            };
            start.EnvironmentVariables["PYTHONUTF8"] = "1";
            var browserPath = Path.Combine(Root, ".state", "playwright");
            if (Directory.Exists(browserPath)) start.EnvironmentVariables["PLAYWRIGHT_BROWSERS_PATH"] = browserPath;

            var process = new Process();
            process.StartInfo = start;
            var startedUtc = DateTimeOffset.UtcNow;
            try
            {
                if (!process.Start())
                {
                    process.Dispose();
                    SetState(LauncherMode.Faulted, false, "start-failed");
                    return;
                }
            }
            catch (Win32Exception)
            {
                process.Dispose();
                SetState(LauncherMode.Faulted, false, "start-failed");
                return;
            }
            catch (InvalidOperationException)
            {
                process.Dispose();
                SetState(LauncherMode.Faulted, false, "start-failed");
                return;
            }

            // Drain diagnostics without surfacing raw child output in the desktop app.
            process.ErrorDataReceived += delegate { };
            process.BeginErrorReadLine();
            var run = new Run(process, startedUtc, localOnly);
            current = run;
            SetState(LauncherMode.Starting, false, "");
            Task.Run(() => Observe(run));
        }

        private void Observe(Run run)
        {
            var process = run.Process;
            var exitCode = -1;
            try
            {
                string line;
                while ((line = process.StandardOutput.ReadLine()) != null)
                {
                    if (run.LocalOnly && line.StartsWith("MCP_CONTROL\t", StringComparison.Ordinal))
                    {
                        var cfields = line.Split('\t');
                        if (cfields.Length >= 2)
                        {
                            var activity = cfields[1];
                            var target = cfields.Length >= 3 ? cfields[2] : "";
                            Post(() => AcceptStatus(run, "control-activity", activity));
                            Post(() => AcceptStatus(run, "control-target", target));
                        }
                        continue;
                    }
                    if (run.LocalOnly && line.IndexOf("http://127.0.0.1:", StringComparison.Ordinal) >= 0)
                    {
                        Post(() => AcceptStatus(run, "online", ""));
                        continue;
                    }
                    if (!line.StartsWith(StatusPrefix, StringComparison.Ordinal))
                        continue;
                    var fields = line.Split('\t');
                    if (fields.Length != 3 && fields.Length != 4)
                        continue;
                    var phase = fields[1];
                    var detail = phase == "control-activity" || phase == "control-target" || phase == "fallback-online" || Reasons.Contains(fields[2])
                        ? fields[2] : "";
                    var attempt = 0;
                    if (fields.Length == 4)
                        int.TryParse(fields[3], NumberStyles.Integer, CultureInfo.InvariantCulture, out attempt);
                    Post(() => AcceptStatus(run, phase, detail, attempt));
                }
                process.WaitForExit();
                exitCode = process.ExitCode;
            }
            catch (IOException)
            {
                RequestStop(run);
            }
            catch (InvalidOperationException)
            {
                RequestStop(run);
            }
            finally
            {
                var result = exitCode;
                if (!Post(() => AcceptExit(run, result)))
                {
                    process.Dispose();
                    run.Finished.TrySetResult(null);
                }
            }
        }

        private bool Post(Action action)
        {
            if (dispatcher.HasShutdownStarted || dispatcher.HasShutdownFinished)
                return false;
            dispatcher.BeginInvoke(DispatcherPriority.Normal, action);
            return true;
        }

        private void AcceptStatus(Run run, string phase, string reason, int attempt = 0)
        {
            if (current != run)
                return;
            if (phase == "error")
            {
                run.FailureReason = reason.Length == 0 ? "start-failed" : reason;
                return;
            }
            if (phase == "stopped")
            {
                run.ReportedStopped = true;
                return;
            }
            if (phase == "control-activity" && reason == "emergency")
                run.EmergencyObserved = true;
            if (disposed || run.StopRequested)
                return;

            switch (phase)
            {
                case "control-activity":
                    switch (reason)
                    {
                        case "idle": SetActivity(ControlActivity.Idle); break;
                        case "active": SetActivity(ControlActivity.Active); break;
                        case "pausing": SetActivity(ControlActivity.Pausing); break;
                        case "paused": SetActivity(ControlActivity.Paused); break;
                        case "emergency":
                            run.EmergencyObserved = true;
                            SetActivity(ControlActivity.Emergency);
                            break;
                    }
                    break;
                case "control-target":
                    var target = (Activity == ControlActivity.Active || Activity == ControlActivity.Pausing) &&
                        ControlTargetFormat.IsMatch(reason) ? reason : "";
                    if (ControlTarget != target)
                    {
                        ControlTarget = target;
                        NotifyChanged();
                    }
                    break;
                case "proxy-config":
                    ProxyConfigured = reason == "proxy-configured";
                    break;
                case "fallback-result":
                    FallbackFailureReason = reason;
                    break;
                case "starting":
                    ProxyConfigured = false;
                    FallbackFailureReason = null;
                    FallbackUrl = null;
                    ReconnectAttempt = 0;
                    SetState(LauncherMode.Starting, false, reason);
                    break;
                case "external":
                    ObservingExternal = true;
                    ControlConnectTimedOut = false;
                    controlConnectTimer.Stop();
                    SetState(LauncherMode.Connecting, true, "");
                    break;
                case "local-ready":
                case "connecting":
                    FallbackUrl = null;
                    SetState(LauncherMode.Connecting, true, reason);
                    break;
                case "fallback-online":
                    string fallback;
                    if (!TunnelRecoverySettings.TryFallbackUrl(reason, out fallback)) break;
                    FallbackUrl = fallback;
                    ReconnectAttempt = 0;
                    SetState(LauncherMode.Online, true, "fallback-online");
                    break;
                case "failed-waiting":
                    FallbackUrl = null;
                    ReconnectAttempt = attempt;
                    SetState(LauncherMode.TunnelFailed, true, reason);
                    break;
                case "online":
                    FallbackUrl = null;
                    ReconnectAttempt = 0;
                    SetState(LauncherMode.Online, true, "");
                    break;
                case "reclaiming":
                    if (attempt > 0)
                        ReconnectAttempt = attempt;
                    else if (ReconnectAttempt <= 0)
                        ReconnectAttempt = 1;
                    SetState(LauncherMode.Reconnecting, true, "reclaiming");
                    break;
                case "reconnecting":
                    FallbackUrl = null;
                    if (attempt > 0)
                        ReconnectAttempt = attempt;
                    else if (ReconnectAttempt <= 0)
                        ReconnectAttempt = 1;
                    SetState(LauncherMode.Reconnecting, true, reason);
                    break;
                case "stopping":
                    FallbackUrl = null;
                    ReconnectAttempt = 0;
                    SetState(LauncherMode.Stopping, LocalReady, "");
                    break;
            }
        }

        private void AcceptExit(Run run, int exitCode)
        {
            if (current == run)
            {
                // Local-only backend exits directly; public supervisor reports
                // the same structured reason. No watchdog restart on a hotkey conflict.
                if (exitCode == 23) run.FailureReason = "emergency-hotkey-unavailable";
                if (exitCode == 24) run.FailureReason = "update-recovery";
                if (exitCode == 25 || exitCode == 26 || run.EmergencyObserved || run.ForcedStop ||
                    run.FailureReason == "emergency-restart-blocked" ||
                    (run.StopRequested && (exitCode != 0 || (!run.LocalOnly && !run.ReportedStopped))))
                {
                    restartBlocked = true;
                    restartPending = false;
                    restartGeneration++;
                    run.FailureReason = "emergency-restart-blocked";
                }
                current = null;
                FallbackUrl = null;
                ObservingExternal = false;
                ControlConnectTimedOut = false;
                controlConnectTimer.Stop();
                Activity = ControlActivity.Unavailable;
                ControlTarget = "";
                if (!disposed)
                {
                    if (restartBlocked)
                        SetState(LauncherMode.Faulted, false, "emergency-restart-blocked");
                    else if (run.StopRequested || (run.ReportedStopped && exitCode == 0))
                    {
                        ReconnectAttempt = 0;
                        SetState(LauncherMode.Idle, false, "");
                    }
                    else if (TryScheduleWatchdogRestart(run))
                    {
                        // State set by the scheduler (Reconnecting).
                    }
                    else if (run.FailureReason != null)
                        SetState(LauncherMode.Faulted, false, run.FailureReason);
                    else
                        SetState(LauncherMode.Faulted, false, "backend-exited");
                }
            }
            run.Process.Dispose();
            run.Finished.TrySetResult(null);
        }

        // Returns true when an automatic restart was scheduled. Port-busy and
        // already-running mean another instance owns the backend; restarting
        // would only fight it, so those surface immediately.
        private bool TryScheduleWatchdogRestart(Run run)
        {
            if (restartBlocked || run.EmergencyObserved || run.FailureReason == "port-busy" || run.FailureReason == "already-running" ||
                run.FailureReason == "emergency-hotkey-unavailable" || run.FailureReason == "update-recovery")
                return false;
            var now = DateTimeOffset.UtcNow;
            watchdogRestarts.RemoveAll(at => now - at > WatchdogWindow);
            if (watchdogRestarts.Count >= MaxWatchdogRestarts)
                return false;
            var delaySeconds = Math.Min(30, 2 << watchdogRestarts.Count) * (0.75 + 0.5 * watchdogJitter.NextDouble());
            watchdogRestarts.Add(now);
            restartPending = true;
            var generation = ++restartGeneration;
            var localOnly = run.LocalOnly;
            SetState(LauncherMode.Reconnecting, false, "");
            Task.Run(async () =>
            {
                await Task.Delay(TimeSpan.FromSeconds(delaySeconds)).ConfigureAwait(false);
                Post(() =>
                {
                    if (disposed || !restartPending || generation != restartGeneration || current != null)
                        return;
                    restartPending = false;
                    StartInternal(localOnly);
                });
            });
            return true;
        }

        public Task StopAsync()
        {
            dispatcher.VerifyAccess();
            if (restartPending)
            {
                // User pressed stop during the watchdog delay: cancel the
                // pending restart instead of bringing the backend back.
                restartPending = false;
                restartGeneration++;
                SetState(LauncherMode.Idle, false, "");
                return Task.FromResult<object>(null);
            }
            var run = current;
            if (run == null)
                return Task.FromResult<object>(null);
            if (!run.StopRequested)
            {
                run.StopRequested = true;
                SetState(LauncherMode.Stopping, LocalReady, "");
                Task.Run(() => RequestStop(run));
            }
            return run.Finished.Task;
        }

        public bool ToggleControl()
        {
            dispatcher.VerifyAccess();
            var run = current;
            if (!CanToggleControl || run == null)
                return false;
            try
            {
                lock (run.InputLock)
                {
                    var input = run.Process.StandardInput;
                    input.WriteLine(Activity == ControlActivity.Paused ? "RESUME" : "PAUSE");
                    input.Flush();
                }
                return true;
            }
            catch (IOException) { return false; }
            catch (InvalidOperationException) { return false; }
        }

        private static void RequestStop(Run run)
        {
            if (Interlocked.Exchange(ref run.StopSignalSent, 1) != 0)
                return;
            var process = run.Process;
            try
            {
                lock (run.InputLock)
                {
                    var input = process.StandardInput;
                    try
                    {
                        input.WriteLine("STOP");
                    }
                    finally
                    {
                        input.Close();
                    }
                }
            }
            catch (IOException)
            {
                // The process may have already closed its end of the lifecycle pipe.
            }
            catch (InvalidOperationException)
            {
                // A concurrent normal exit may have already disposed this process.
            }

            try
            {
                if (!process.WaitForExit(StopTimeoutMilliseconds))
                {
                    run.ForcedStop = true;
                    process.Kill();
                }
            }
            catch (InvalidOperationException)
            {
                // A concurrent normal exit may have already disposed this process.
            }
            catch (Win32Exception)
            {
                // The child may have exited just before the owned process was signalled.
            }
        }

        private void OnControlConnectTimeout(object sender, EventArgs e)
        {
            controlConnectTimer.Stop();
            if (disposed || !LocalReady || ObservingExternal || Mode == LauncherMode.Stopping || Activity != ControlActivity.Unavailable)
                return;
            if (!ControlConnectTimedOut)
            {
                ControlConnectTimedOut = true;
                NotifyChanged();
            }
        }

        private void SyncControlConnectTimer()
        {
            var waitingForControl = !disposed && LocalReady && !ObservingExternal &&
                Mode != LauncherMode.Stopping && Activity == ControlActivity.Unavailable;
            if (waitingForControl)
            {
                if (!ControlConnectTimedOut && !controlConnectTimer.IsEnabled)
                    controlConnectTimer.Start();
            }
            else
            {
                if (controlConnectTimer.IsEnabled)
                    controlConnectTimer.Stop();
                ControlConnectTimedOut = false;
            }
        }

        private void SetState(LauncherMode mode, bool localReady, string reason)
        {
            if (Mode == mode && LocalReady == localReady && Reason == reason)
            {
                SyncControlConnectTimer();
                return;
            }
            Mode = mode;
            LocalReady = localReady;
            Reason = reason;
            SyncControlConnectTimer();
            NotifyChanged();
        }

        private void SetActivity(ControlActivity activity)
        {
            if (Activity == activity)
                return;
            Activity = activity;
            if (activity != ControlActivity.Active && activity != ControlActivity.Pausing)
                ControlTarget = "";
            SyncControlConnectTimer();
            NotifyChanged();
        }

        private void NotifyChanged()
        {
            var changed = Changed;
            if (!disposed && changed != null)
                changed(this, EventArgs.Empty);
        }

        public string ReadConnectorStatus()
        {
            if (!LocalReady || current == null)
                return I18n.T("connector.start_hint");
            try
            {
                var path = Path.Combine(Root, ".state", "connector-status.json");
                var data = ReadLimitedFile(path, 4096, FileShare.ReadWrite | FileShare.Delete);
                var serializer = new JavaScriptSerializer { MaxJsonLength = 4096, RecursionLimit = 8 };
                var values = serializer.Deserialize<Dictionary<string, object>>(Encoding.UTF8.GetString(data));
                return FormatConnectorStatus(values, current.StartedUtc);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            catch (FormatException) { }
            catch (ArgumentException) { }
            catch (InvalidOperationException) { }
            return I18n.T("connector.none");
        }

        internal static string FormatConnectorStatus(Dictionary<string, object> values, DateTimeOffset startedUtc)
        {
            object schema, timestamp, stage, reason, http, toolOutcome;
            DateTimeOffset time;
            if (values == null || !values.TryGetValue("schema_version", out schema) || !Equals(schema, 1) ||
                !values.TryGetValue("time", out timestamp) ||
                !DateTimeOffset.TryParse(timestamp as string, CultureInfo.InvariantCulture, DateTimeStyles.None, out time) ||
                time < startedUtc || time > DateTimeOffset.UtcNow.AddMinutes(1) ||
                !values.TryGetValue("stage", out stage))
                return I18n.T("connector.none");

            values.TryGetValue("reason", out reason);
            string message;
            switch (stage as string)
            {
                case "waiting": return I18n.T("connector.waiting");
                case "ingress": message = I18n.T("connector.ingress"); break;
                case "mcp_response":
                    values.TryGetValue("tool_outcome", out toolOutcome);
                    switch (toolOutcome as string)
                    {
                        case "success": message = I18n.T("connector.tool_success"); break;
                        case "denied": message = I18n.T("connector.tool_denied"); break;
                        case "failed": message = I18n.T("connector.tool_failed"); break;
                        case "not_executed": message = I18n.T("connector.tool_not_executed"); break;
                        case "unknown": message = I18n.T("connector.tool_unknown"); break;
                        default: message = I18n.T("connector.tool_default"); break;
                    }
                    break;
                case "disconnected": message = I18n.T("connector.resp_disconnected"); break;
                case "failed": message = I18n.T("connector.resp_failed"); break;
                case "rejected":
                    switch (reason as string)
                    {
                        case "mcp_session_unavailable": message = I18n.T("connector.req_session_unavailable"); break;
                        case "origin":
                        case "host": message = I18n.T("connector.req_host"); break;
                        case "bearer": message = I18n.T("connector.req_bearer"); break;
                        case "path": message = I18n.T("connector.req_path"); break;
                        default: message = I18n.T("connector.req_default"); break;
                    }
                    break;
                default: return I18n.T("connector.none");
            }
            var status = values.TryGetValue("http_status", out http) && http is int &&
                (int)http >= 100 && (int)http <= 599 ? " · HTTP " + ((int)http).ToString(CultureInfo.InvariantCulture) : "";
            return time.ToLocalTime().ToString("HH:mm:ss", CultureInfo.InvariantCulture) + " · " + message + status;
        }

        public string ReadPublicUrl()
        {
            if (CustomDomainSettings.IsCustomDomainEnabled())
                return CustomDomainSettings.Read().url;
            if (Mode == LauncherMode.Online && !String.IsNullOrEmpty(FallbackUrl)) return FallbackUrl;
            if (!HasUrl)
                throw new InvalidOperationException(I18n.T("address.url_unconfigured"));
            try
            {
                var origin = ReadOrigin();
                var encrypted = ReadLimitedFile(StatePath("public-url.dpapi"), 8192);
                var payload = ProtectedData.Unprotect(encrypted, null, DataProtectionScope.CurrentUser);
                try
                {
                    if (payload.Length > 2048 ||
                        Array.Exists(payload, octet => octet <= 32 || octet >= 127))
                        throw new FormatException();
                    var value = Encoding.ASCII.GetString(payload);
                    McpEndpointSettings endpoint;
                    if (!McpEndpoint.TryLoad(Root, out endpoint))
                        throw new FormatException();
                    Uri parsed;
                    if (!value.StartsWith(origin + "/", StringComparison.Ordinal) ||
                        value.IndexOfAny(new[] { '\\', '#', '?' }) >= 0 ||
                        !Uri.TryCreate(value, UriKind.Absolute, out parsed) ||
                        parsed.UserInfo.Length != 0 || parsed.AbsolutePath.Length <= 1 ||
                        !parsed.AbsolutePath.EndsWith(endpoint.Path, StringComparison.Ordinal))
                        throw new FormatException();
                    return value;
                }
                finally
                {
                    Array.Clear(payload, 0, payload.Length);
                }
            }
            catch (CryptographicException)
            {
                throw new InvalidOperationException(I18n.T("address.url_decrypt_user"));
            }
            catch (UnauthorizedAccessException)
            {
                throw new InvalidOperationException(I18n.T("address.url_unreadable_user"));
            }
            catch (IOException)
            {
                throw new InvalidOperationException(I18n.T("address.url_unreadable_retry"));
            }
            catch (FormatException)
            {
                throw new InvalidOperationException(I18n.T("address.url_invalid"));
            }
            catch (ArgumentException)
            {
                throw new InvalidOperationException(I18n.T("address.url_invalid"));
            }
            catch (InvalidOperationException)
            {
                throw new InvalidOperationException(I18n.T("address.url_invalid"));
            }
        }

        private string ReadOrigin()
        {
            var file = ReadLimitedFile(StatePath("gateway.json"), 16384);
            var json = Encoding.UTF8.GetString(file).TrimStart('\uFEFF');
            var parser = new JavaScriptSerializer { MaxJsonLength = 16384, RecursionLimit = 12 };
            var values = parser.Deserialize<Dictionary<string, object>>(json);
            object value;
            if (values == null || !values.TryGetValue("origin", out value))
                throw new FormatException();
            var origin = value as string;
            Uri parsed;
            if (String.IsNullOrEmpty(origin) ||
                !origin.StartsWith("https://", StringComparison.Ordinal) ||
                origin.IndexOfAny(new[] { '\\', '#', '?' }) >= 0 ||
                Array.Exists(origin.ToCharArray(), character => character <= 32 || character >= 127) ||
                !Uri.TryCreate(origin, UriKind.Absolute, out parsed) ||
                parsed.UserInfo.Length != 0 || parsed.AbsolutePath != "/")
                throw new FormatException();
            var exactOrigin = origin.TrimEnd('/');
            if (exactOrigin.Length == 0 || exactOrigin.IndexOf('/', "https://".Length) >= 0)
                throw new FormatException();
            return exactOrigin;
        }

        private static byte[] ReadLimitedFile(string path, int limit, FileShare sharing = FileShare.Read)
        {
            using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, sharing))
            {
                if (stream.Length <= 0 || stream.Length > limit)
                    throw new FormatException();
                var data = new byte[(int)stream.Length];
                var offset = 0;
                while (offset < data.Length)
                {
                    var count = stream.Read(data, offset, data.Length - offset);
                    if (count == 0)
                        throw new EndOfStreamException();
                    offset += count;
                }
                return data;
            }
        }

        public void CopyPublicUrl()
        {
            dispatcher.VerifyAccess();
            var value = ReadPublicUrl();
            try
            {
                using (var privacyMarker = new MemoryStream(new byte[] { 1 }))
                {
                    var data = new DataObject();
                    data.SetData(DataFormats.UnicodeText, value, false);
                    data.SetData("ExcludeClipboardContentFromMonitorProcessing", privacyMarker, false);
                    Clipboard.SetDataObject(data, true);
                }
            }
            catch (ExternalException)
            {
                throw new InvalidOperationException(I18n.T("address.clipboard_busy"));
            }
        }

        public void Dispose()
        {
            dispatcher.VerifyAccess();
            if (disposed)
                return;
            disposed = true;
            controlConnectTimer.Stop();
            restartPending = false;
            restartGeneration++;
            if (current != null && !current.StopRequested)
                StopAsync();
        }
    }
}
