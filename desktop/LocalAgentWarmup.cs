using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace OpenComputerUseDesktop
{
    internal enum LocalAgentWarmupState
    {
        NotStarted,
        Preparing,
        Ready,
        Failed
    }

    internal sealed class LocalAgentWarmupResult
    {
        public LocalAgentWarmupState State;
        public string Detail;
        public long ElapsedMs;
        public string CacheDirectory;
        public bool AlreadyWarm;
        public string IndexUrl;
    }

    /// <summary>
    /// Best-effort background uv cache preparation. The success marker lives in the
    /// actual uv cache directory, so clearing that cache also invalidates the marker.
    /// Warmup tries domestic mirrors with automatic fallback to official PyPI, applies
    /// the duplicate-OpenCV exclusion override, and records the working index so later
    /// connection probes reuse the exact same uv wheel-cache bucket.
    /// </summary>
    internal static class LocalAgentWarmup
    {
        internal const int DefaultWarmupTimeoutMs = 180000;
        internal const string WarmMarkerFileName = ".ocu-open-computeruse-warmup-v1";

        private static readonly object SyncRoot = new object();
        private static LocalAgentWarmupState state = LocalAgentWarmupState.NotStarted;
        private static string detail = "";
        private static CancellationTokenSource runCancellation;
        private static Process activeProcess;

        internal static event Action Changed;

        internal static LocalAgentWarmupState State
        {
            get { lock (SyncRoot) { return state; } }
        }

        internal static string Detail
        {
            get { lock (SyncRoot) { return detail ?? ""; } }
        }

        internal static void Start()
        {
            Start(false);
        }

        internal static void Start(bool retry)
        {
            CancellationTokenSource cancellation;
            lock (SyncRoot)
            {
                if (state == LocalAgentWarmupState.Preparing) return;
                if (state == LocalAgentWarmupState.Ready && !retry) return;
                if (runCancellation != null)
                {
                    try { runCancellation.Cancel(); } catch { }
                }
                runCancellation = new CancellationTokenSource();
                cancellation = runCancellation;
                state = LocalAgentWarmupState.Preparing;
                detail = "";
            }
            WriteLog("warmup-start", "retry=" + retry);
            RaiseChanged();
            Task.Run(delegate
            {
                LocalAgentWarmupResult result = null;
                try
                {
                    string uvx = LocalAgentConnector.ResolveUvxAbsolutePath();
                    result = WarmCache(uvx, null, DefaultWarmupTimeoutMs, cancellation.Token);
                }
                catch (Exception ex)
                {
                    result = Failed(I18n.F("agent.warmup_error_generic",
                        SafeLastLine(ex.GetType().Name + ": " + ex.Message, 600)), null, 0);
                }
                lock (SyncRoot)
                {
                    if (cancellation.IsCancellationRequested) return;
                    state = result.State;
                    detail = result.Detail ?? "";
                    if (runCancellation == cancellation) runCancellation = null;
                }
                WriteLog("warmup-finish",
                    "state=" + result.State + ", elapsedMs=" + result.ElapsedMs + ", detail=" + (result.Detail ?? ""));
                RaiseChanged();
            });
        }

        internal static void Stop()
        {
            Process process;
            lock (SyncRoot)
            {
                if (runCancellation != null)
                {
                    try { runCancellation.Cancel(); } catch { }
                }
                process = activeProcess;
                state = LocalAgentWarmupState.NotStarted;
                detail = "";
            }
            if (process != null) LocalAgentConnector.KillProcessTree(process, "warmup-stop");
        }

        /// <summary>
        /// Synchronous worker used by the background task and by deterministic tests.
        /// Never throws for expected uv/network/process failures; each candidate gets a
        /// fair bounded slice of the total budget so a hung mirror cannot starve fallback.
        /// </summary>
        internal static LocalAgentWarmupResult WarmCache(string uvxPath, string requestedCacheDirectory,
            int timeoutMs, CancellationToken cancellationToken)
        {
            var stopwatch = Stopwatch.StartNew();
            string cacheDirectory = null;
            try
            {
                if (string.IsNullOrWhiteSpace(uvxPath) || !File.Exists(uvxPath))
                    return Failed(I18n.T("agent.fail_uvx_not_found"), null, stopwatch.ElapsedMilliseconds);
                cacheDirectory = ResolveUvCacheDirectory(uvxPath, requestedCacheDirectory);
                string markerPath = WarmMarkerPath(cacheDirectory);
                if (File.Exists(markerPath))
                {
                    string recorded;
                    if (TryGetConsistentWarmIndex(markerPath, out recorded))
                    {
                        WriteLog("warmup-already-ready", "cacheDir=" + cacheDirectory + ", indexUrl=" + recorded);
                        var cached = Ready(cacheDirectory, stopwatch.ElapsedMilliseconds, true);
                        cached.IndexUrl = recorded;
                        return cached;
                    }
                    WriteLog("warmup-marker-stale", "marker lacks a matching recorded indexUrl; re-warming to align cache and index");
                }

                Directory.CreateDirectory(cacheDirectory);
                string overridesPath = LocalAgentConnector.EnsureLocalAgentUvOverridesFile();
                List<string> candidates = LocalAgentConnector.GetLocalAgentUvIndexCandidates();
                LocalAgentWarmupResult lastFailure = null;

                for (int i = 0; i < candidates.Count; i++)
                {
                    if (cancellationToken.IsCancellationRequested)
                        return Failed(I18n.T("agent.warmup_cancelled"), cacheDirectory, stopwatch.ElapsedMilliseconds);

                    long remainingMs = timeoutMs - stopwatch.ElapsedMilliseconds;
                    if (remainingMs <= 0) break;

                    int remainingCandidates = Math.Max(1, candidates.Count - i);
                    long shareMs = Math.Max(3000, remainingMs / remainingCandidates);
                    int attemptBudgetMs = (int)Math.Min(remainingMs, shareMs);
                    string indexUrl = candidates[i];

                    if (i > 0)
                        WriteLog("warmup-fallback", "attempt=" + (i + 1) + " of " + candidates.Count + ", nextIndex=" + indexUrl);

                    LocalAgentWarmupResult attempt = RunWarmupProcess(uvxPath, cacheDirectory, indexUrl, overridesPath,
                        attemptBudgetMs, stopwatch, cancellationToken);

                    if (attempt.State == LocalAgentWarmupState.Ready)
                    {
                        string markerContent =
                            "open-computeruse --help\r\n" +
                            "preparedAtUtc=" + DateTime.UtcNow.ToString("O") + "\r\n" +
                            "indexUrl=" + indexUrl + "\r\n";
                        try
                        {
                            File.WriteAllText(markerPath, markerContent, new UTF8Encoding(false));
                        }
                        catch (Exception markerError)
                        {
                            WriteLog("warmup-marker-warning", markerError.GetType().Name + ": " + markerError.Message);
                        }
                        LocalAgentConnector.WriteRecordedLocalAgentUvIndex(indexUrl);
                        var readyResult = Ready(cacheDirectory, stopwatch.ElapsedMilliseconds, false);
                        readyResult.IndexUrl = indexUrl;
                        WriteLog("warmup-ready",
                            "cacheDir=" + cacheDirectory + ", indexUrl=" + indexUrl +
                            ", elapsedMs=" + readyResult.ElapsedMs + ", attempts=" + (i + 1) +
                            ", pkgSummary=" + (attempt.Detail ?? ""));
                        return readyResult;
                    }

                    lastFailure = attempt;
                    if ((attempt.Detail ?? "").IndexOf("agent.warmup_cancelled", StringComparison.Ordinal) >= 0)
                        return attempt;
                }

                if (lastFailure != null) return lastFailure;
                return Failed(I18n.F("agent.warmup_error_generic", "timeout"), cacheDirectory, stopwatch.ElapsedMilliseconds);
            }
            catch (Exception ex)
            {
                WriteLog("warmup-failed", SafeLastLine(ex.GetType().Name + ": " + ex.Message, 1600));
                return Failed(I18n.F("agent.warmup_error_generic",
                    SafeLastLine(ex.GetType().Name + ": " + ex.Message, 600)), cacheDirectory, stopwatch.ElapsedMilliseconds);
            }
        }

        private static LocalAgentWarmupResult RunWarmupProcess(string uvxPath, string cacheDirectory,
            string indexUrl, string overridesPath, int attemptBudgetMs, Stopwatch totalWatch, CancellationToken cancellationToken)
        {
            long attemptStartTotalMs = totalWatch.ElapsedMilliseconds;
            long attemptDeadlineTotalMs = attemptStartTotalMs + Math.Max(250, attemptBudgetMs);
            var psi = new ProcessStartInfo
            {
                FileName = uvxPath,
                Arguments = "--from open-computeruse open-computeruse --help",
                WorkingDirectory = ResolveWorkingDirectory(uvxPath),
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            SanitizeProcessEnvironment(psi);
            psi.EnvironmentVariables["UV_DEFAULT_INDEX"] = indexUrl;
            psi.EnvironmentVariables.Remove("UV_INDEX_URL");
            psi.EnvironmentVariables.Remove("UV_EXCLUDE");
            if (!string.IsNullOrEmpty(overridesPath) && File.Exists(overridesPath))
                psi.EnvironmentVariables["UV_OVERRIDE"] = overridesPath;
            if (!psi.EnvironmentVariables.ContainsKey("UV_CONCURRENT_DOWNLOADS") ||
                string.IsNullOrWhiteSpace(psi.EnvironmentVariables["UV_CONCURRENT_DOWNLOADS"]))
                psi.EnvironmentVariables["UV_CONCURRENT_DOWNLOADS"] = "50";

            var stdout = new StringBuilder();
            var stderr = new StringBuilder();
            object outputGate = new object();
            var downloadStarts = new Dictionary<string, long>(StringComparer.OrdinalIgnoreCase);
            var packageTimings = new List<string>();
            string installedLine = "";
            bool timedOut = false;
            bool cancelled = false;

            using (var process = new Process { StartInfo = psi })
            {
                process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e)
                {
                    AppendBounded(stdout, e.Data, outputGate);
                };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
                {
                    if (e.Data == null) return;
                    long nowMs = totalWatch.ElapsedMilliseconds;
                    lock (outputGate)
                    {
                        AppendBounded(stderr, e.Data, outputGate);
                        string trimmed = e.Data.Trim();
                        if (trimmed.StartsWith("Downloading ", StringComparison.OrdinalIgnoreCase))
                        {
                            string rest = trimmed.Substring(12).Trim();
                            int spaceIdx = rest.IndexOf(' ');
                            string name = spaceIdx > 0 ? rest.Substring(0, spaceIdx) : rest;
                            string sizeText = spaceIdx > 0 ? rest.Substring(spaceIdx).Trim() : "";
                            if (name.Length > 0)
                            {
                                downloadStarts[name] = nowMs;
                                WriteLog("warmup-pkg-downloading",
                                    "indexUrl=" + indexUrl + ", package=" + name + ", size=" + sizeText + ", atMs=" + nowMs);
                            }
                        }
                        else if (trimmed.StartsWith("Downloaded ", StringComparison.OrdinalIgnoreCase))
                        {
                            string name = trimmed.Substring(10).Trim();
                            int sp = name.IndexOf(' ');
                            if (sp > 0) name = name.Substring(0, sp);
                            long startMs = 0;
                            long durMs = 0;
                            if (downloadStarts.TryGetValue(name, out startMs))
                            {
                                durMs = Math.Max(0, nowMs - startMs);
                                downloadStarts.Remove(name);
                            }
                            packageTimings.Add(name + ":" + durMs + "ms(@" + nowMs + "ms)");
                        }
                        else if (trimmed.IndexOf("Installed ", StringComparison.OrdinalIgnoreCase) >= 0 &&
                                 trimmed.IndexOf(" packages", StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            installedLine = trimmed;
                        }
                    }
                };

                try
                {
                    if (!process.Start())
                        return Failed(I18n.F("agent.warmup_error_exit", -1, I18n.F("agent.fail_process_start", "uvx", "Process.Start returned false")), cacheDirectory, totalWatch.ElapsedMilliseconds);
                    lock (SyncRoot) { activeProcess = process; }
                    try
                    {
                        process.BeginOutputReadLine();
                        process.BeginErrorReadLine();
                        WriteLog("warmup-started",
                            "pid=" + process.Id + ", indexUrl=" + indexUrl + ", cacheDir=" + cacheDirectory +
                            ", attemptTimeoutMs=" + attemptBudgetMs);
                        while (!process.WaitForExit(100))
                        {
                            if (cancellationToken.IsCancellationRequested) { cancelled = true; break; }
                            if (totalWatch.ElapsedMilliseconds >= attemptDeadlineTotalMs) { timedOut = true; break; }
                        }
                        if (timedOut || cancelled)
                        {
                            LocalAgentConnector.KillProcessTree(process, timedOut ? "warmup-timeout" : "warmup-cancelled");
                        }
                        else
                        {
                            try { process.WaitForExit(2000); } catch { }
                        }

                        string errorText;
                        string pkgText;
                        lock (outputGate)
                        {
                            errorText = stderr.ToString();
                            pkgText = string.Join("; ", packageTimings.ToArray()) + (installedLine.Length > 0 ? " | " + installedLine : "");
                        }
                        if (cancelled || cancellationToken.IsCancellationRequested)
                            return Failed(I18n.T("agent.warmup_cancelled"), cacheDirectory, totalWatch.ElapsedMilliseconds);
                        if (timedOut)
                        {
                            WriteLog("warmup-timeout",
                                "indexUrl=" + indexUrl + ", timeoutMs=" + attemptBudgetMs + ", stderr=" + SafeLastLine(errorText, 900));
                            return Failed(I18n.F("agent.warmup_error_timeout", Math.Max(1, attemptBudgetMs / 1000)), cacheDirectory, totalWatch.ElapsedMilliseconds);
                        }
                        if (process.ExitCode != 0)
                        {
                            string last = SafeLastLine(errorText, 500);
                            WriteLog("warmup-failed",
                                "indexUrl=" + indexUrl + ", exitCode=" + process.ExitCode + ", stderr=" + SafeLastLine(errorText, 1200));
                            return Failed(I18n.F("agent.warmup_error_exit", process.ExitCode, last), cacheDirectory, totalWatch.ElapsedMilliseconds);
                        }

                        WriteLog("warmup-packages-done",
                            "indexUrl=" + indexUrl + ", durationMs=" + (totalWatch.ElapsedMilliseconds - attemptStartTotalMs) +
                            ", timings=" + pkgText);
                        var ok = Ready(cacheDirectory, totalWatch.ElapsedMilliseconds - attemptStartTotalMs, false);
                        ok.Detail = pkgText;
                        ok.IndexUrl = indexUrl;
                        return ok;
                    }
                    finally
                    {
                        lock (SyncRoot) { if (activeProcess == process) activeProcess = null; }
                    }
                }
                catch (Exception startOrRunEx)
                {
                    try { if (!process.HasExited) LocalAgentConnector.KillProcessTree(process, "warmup-exception"); } catch { }
                    WriteLog("warmup-failed",
                        "indexUrl=" + indexUrl + ", " + SafeLastLine(startOrRunEx.GetType().Name + ": " + startOrRunEx.Message, 900));
                    return Failed(I18n.F("agent.warmup_error_exit", -1,
                        SafeLastLine(startOrRunEx.Message, 400)), cacheDirectory, totalWatch.ElapsedMilliseconds);
                }
            }
        }

        private static bool TryGetConsistentWarmIndex(string markerPath, out string recordedIndex)
        {
            recordedIndex = LocalAgentConnector.ReadRecordedLocalAgentUvIndex();
            try
            {
                if (string.IsNullOrWhiteSpace(recordedIndex) || !File.Exists(markerPath)) return false;
                string body = File.ReadAllText(markerPath, Encoding.UTF8);
                string markerIndex = null;
                foreach (string rawLine in body.Replace("\r\n", "\n").Split('\n'))
                {
                    string line = rawLine.Trim();
                    if (line.StartsWith("indexUrl=", StringComparison.Ordinal))
                    {
                        markerIndex = line.Substring("indexUrl=".Length).Trim();
                        break;
                    }
                }
                if (string.IsNullOrWhiteSpace(markerIndex)) return false;
                recordedIndex = recordedIndex.Trim();
                return string.Equals(markerIndex, recordedIndex, StringComparison.OrdinalIgnoreCase);
            }
            catch
            {
                return false;
            }
        }
        internal static string WarmMarkerPath(string cacheDirectory)
        {
            return Path.Combine(Path.GetFullPath(cacheDirectory), WarmMarkerFileName);
        }

        internal static string ResolveUvCacheDirectory(string uvxPath, string requestedCacheDirectory)
        {
            if (!string.IsNullOrWhiteSpace(requestedCacheDirectory))
                return Path.GetFullPath(requestedCacheDirectory.Trim());
            string fromEnvironment = Environment.GetEnvironmentVariable("UV_CACHE_DIR");
            if (!string.IsNullOrWhiteSpace(fromEnvironment))
                return Path.GetFullPath(fromEnvironment.Trim());
            string fallback = Path.Combine(AppPaths.DefaultLocalAppData(), "uv", "cache");
            try
            {
                string uvPath = Path.Combine(Path.GetDirectoryName(uvxPath) ?? "", "uv.exe");
                if (!File.Exists(uvPath)) return fallback;
                var psi = new ProcessStartInfo
                {
                    FileName = uvPath,
                    Arguments = "cache dir",
                    WorkingDirectory = ResolveWorkingDirectory(uvxPath),
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                SanitizeProcessEnvironment(psi);
                using (var process = Process.Start(psi))
                {
                    if (process == null) return fallback;
                    var stdoutTask = process.StandardOutput.ReadToEndAsync();
                    var stderrTask = process.StandardError.ReadToEndAsync();
                    if (!process.WaitForExit(4000))
                    {
                        LocalAgentConnector.KillProcessTree(process, "warmup-cache-dir-timeout");
                        return fallback;
                    }
                    string output = stdoutTask.Result;
                    string ignored = stderrTask.Result;
                    if (process.ExitCode != 0 || string.IsNullOrWhiteSpace(output)) return fallback;
                    string[] lines = output.Replace("\r\n", "\n").Split('\n');
                    foreach (string raw in lines)
                    {
                        string candidate = raw.Trim();
                        if (candidate.Length > 0 && Path.IsPathRooted(candidate))
                            return Path.GetFullPath(candidate);
                    }
                }
            }
            catch { }
            return fallback;
        }

        private static string ResolveWorkingDirectory(string uvxPath)
        {
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrWhiteSpace(home) && Directory.Exists(home)) return home;
            string parent = Path.GetDirectoryName(uvxPath);
            return !string.IsNullOrWhiteSpace(parent) && Directory.Exists(parent) ? parent : AppPaths.DefaultLocalAppData();
        }

        private static void AppendBounded(StringBuilder target, string value, object gate)
        {
            if (value == null) return;
            lock (gate)
            {
                if (target.Length < 65536) target.Append(value).Append('\n');
            }
        }

        private static void SanitizeProcessEnvironment(ProcessStartInfo psi)
        {
            LocalAgentConnector.RemoveInheritedCredentials(psi);
            try
            {
                psi.EnvironmentVariables.Remove("PYTHONPATH");
                psi.EnvironmentVariables.Remove("PYTHONHOME");
                psi.EnvironmentVariables.Remove("PYTHONSTARTUP");
            }
            catch { }
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        }

        private static string SafeLastLine(string text, int maxChars)
        {
            string clean = LocalAgentConnector.SanitizeLogText(text);
            string[] lines = (clean ?? "").Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
            string last = "";
            for (int i = lines.Length - 1; i >= 0; i--)
            {
                if (!string.IsNullOrWhiteSpace(lines[i])) { last = lines[i].Trim(); break; }
            }
            if (last.Length <= maxChars) return last;
            return last.Substring(0, Math.Max(0, maxChars - 1)) + "…";
        }

        private static void WriteLog(string stage, string detail)
        {
            LocalAgentConnector.LogAgentTest("warmup", stage, detail);
        }

        private static LocalAgentWarmupResult Ready(string cacheDirectory, long elapsedMs, bool alreadyWarm)
        {
            return new LocalAgentWarmupResult
            {
                State = LocalAgentWarmupState.Ready,
                Detail = "",
                CacheDirectory = cacheDirectory,
                ElapsedMs = elapsedMs,
                AlreadyWarm = alreadyWarm
            };
        }

        private static LocalAgentWarmupResult Failed(string message, string cacheDirectory, long elapsedMs)
        {
            return new LocalAgentWarmupResult
            {
                State = LocalAgentWarmupState.Failed,
                Detail = message ?? I18n.F("agent.warmup_error_generic", "unknown"),
                CacheDirectory = cacheDirectory,
                ElapsedMs = elapsedMs,
                AlreadyWarm = false
            };
        }

        private static void RaiseChanged()
        {
            var handler = Changed;
            if (handler == null) return;
            try { handler(); } catch { }
        }
    }
}
