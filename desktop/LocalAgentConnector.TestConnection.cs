using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Map = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    internal static partial class LocalAgentConnector
    {
        // Overall timeout budget: probe stops at 12.5s so process-tree cleanup and bookkeeping finish well inside 15s.
        internal const int DefaultTestTimeoutSeconds = 15;
        internal const int DefaultTestTimeoutMs = DefaultTestTimeoutSeconds * 1000;
        internal const int ProbeBudgetMs = 12500;
        internal const int UiHardTimeoutMs = 14500;

        private const string VerificationStoreFileName = "local-agent-verification.json";
        private static readonly object TestLogLock = new object();
        private static readonly object VerificationLock = new object();
        private static readonly HashSet<string> SecuredLogPaths = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private static readonly Regex BearerTokenRegex = new Regex(@"Bearer\s+[A-Za-z0-9._~+/=\-]+", RegexOptions.IgnoreCase | RegexOptions.Compiled);
        private static readonly Regex JsonSecretRegex = new Regex("(\"(?:token|local_token|authorization|api_key)\"\\s*:\\s*\")[^\"]*\"", RegexOptions.IgnoreCase | RegexOptions.Compiled);

        internal static Task<LocalAgentOpResult> TestConnectionAsync(
            LocalAgentDescriptor desc, LocalAgentTransport transport, string localHttpToken, string httpUrl, CancellationToken cancellationToken)
        {
            // Never pass cancellationToken to Task.Run: the worker body must run its own cleanup and return a result.
            return Task.Run(delegate { return RunConnectionProbe(desc, transport, localHttpToken, httpUrl, cancellationToken); });
        }

        internal static string CategoryLocaleKey(LocalAgentTestCategory category)
        {
            switch (category)
            {
                case LocalAgentTestCategory.UvxMissing: return "agent.fail_cat_uvx";
                case LocalAgentTestCategory.ProcessStartFailed: return "agent.fail_cat_start";
                case LocalAgentTestCategory.HandshakeTimeout: return "agent.fail_cat_timeout";
                case LocalAgentTestCategory.ProtocolMismatch: return "agent.fail_cat_protocol";
                case LocalAgentTestCategory.InstanceConflict: return "agent.fail_cat_conflict";
                default: return "agent.fail_cat_protocol";
            }
        }

        internal static string CategoryLabel(LocalAgentTestCategory category)
        {
            return I18n.T(CategoryLocaleKey(category));
        }

        private static LocalAgentOpResult RunConnectionProbe(
            LocalAgentDescriptor desc, LocalAgentTransport transport, string localHttpToken, string httpUrl, CancellationToken cancellationToken)
        {
            var outerSw = Stopwatch.StartNew();
            string agentId = desc != null ? desc.Id : null;
            string configPath = desc != null ? desc.ConfigPath : "";
            LogAgentTest(agentId, "test-begin", "transport=" + transport + " config=" + configPath);

            try
            {
                if (desc == null || desc.Kind == LocalAgentKind.Dsh || string.IsNullOrEmpty(desc.ConfigPath) || !File.Exists(desc.ConfigPath))
                    return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_config_entry", string.IsNullOrEmpty(configPath) ? "-" : configPath), outerSw);

                string content;
                using (var guard = desc.IsProfileBound ? new ProfileGuard(desc, desc.ConfigPath, false) : null)
                    content = File.ReadAllText(desc.ConfigPath, Encoding.UTF8);
                LocalAgentTransport recorded;
                bool hasEntry;
                try { hasEntry = InspectConfig(desc, content, out recorded); }
                catch (Exception)
                {
                    return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_config_entry", desc.ConfigPath), outerSw);
                }
                if (!hasEntry || recorded != transport)
                    return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_config_entry", desc.ConfigPath), outerSw);

                bool http = transport == LocalAgentTransport.LocalHttp;
                string url = string.IsNullOrEmpty(httpUrl) ? DefaultHttpUrl : httpUrl.Trim();
                LocalAgentOpResult result;

                if (http)
                {
                    string derivedToken, tokenError;
                    if (!TryGetInstanceHttpToken(desc, localHttpToken, out derivedToken, out tokenError))
                        return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, string.IsNullOrEmpty(tokenError) ? I18n.T("agent.http_token_missing") : tokenError, outerSw);
                    localHttpToken = derivedToken;
                    if (desc.IsToml)
                    {
                        string cfgUrl, cfgToken;
                        if (!TryReadTomlHttpEntry(content, out cfgUrl, out cfgToken) ||
                            !string.Equals(cfgUrl, url, StringComparison.OrdinalIgnoreCase) ||
                            !string.Equals(cfgToken, localHttpToken, StringComparison.Ordinal))
                            return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_config_entry", desc.ConfigPath), outerSw);
                    }
                    else if (!MatchesEntry(desc, content, null, url, localHttpToken))
                        return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_config_entry", desc.ConfigPath), outerSw);
                    if (string.IsNullOrEmpty(localHttpToken))
                        return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.T("agent.http_token_missing"), outerSw);

                    const long KillCleanupReserveMs = 3000;
                    long budget = Math.Max(1500, ProbeBudgetMs - KillCleanupReserveMs - outerSw.ElapsedMilliseconds);
                    result = ProbeHttp(url, localHttpToken, desc.Id, budget, cancellationToken);
                }
                else
                {
                    string configuredCommand;
                    string[] configuredArgs;
                    TryReadConfiguredStdio(desc, content, out configuredCommand, out configuredArgs);

                    Dictionary<string, object> jsonEntry = null;
                    if (!desc.IsToml)
                    {
                        try { jsonEntry = ReadServer(desc, content); } catch (Exception) { }
                        if (jsonEntry != null && IsEntryDisabled(jsonEntry))
                            return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_config_entry", desc.ConfigPath), outerSw);
                    }

                    // Strictly read-only probe: always test the actual configured command/args
                    // from disk and never silently rewrite external IDE configuration files.
                    string probeCommand = configuredCommand;
                    string[] probeArgs = (configuredArgs != null && configuredArgs.Length > 0) ? configuredArgs : StdioArgs;

                    string exePath = ResolveConfiguredExecutablePath(probeCommand, Path.GetDirectoryName(desc.ConfigPath));
                    if (string.IsNullOrWhiteSpace(probeCommand))
                    {
                        if (string.IsNullOrEmpty(exePath)) exePath = ResolveUvxAbsolutePath();
                        if (string.IsNullOrEmpty(exePath))
                            return MakeFailure(LocalAgentTestCategory.UvxMissing, I18n.T("agent.fail_uvx_not_found"), outerSw);
                        probeArgs = StdioArgs;
                    }
                    if (string.IsNullOrEmpty(exePath))
                    {
                        LogAgentTest(agentId, "uvx-path-invalid", "configured_command=" + (configuredCommand ?? "<null>"));
                        return MakeFailure(LocalAgentTestCategory.UvxMissing, I18n.F("agent.fail_uvx_path_invalid", configuredCommand ?? ""), outerSw);
                    }

                    LogAgentTest(agentId, "stdio-precheck-ok", "resolved_command=" + exePath);
                    long budget = Math.Max(1500, ProbeBudgetMs - outerSw.ElapsedMilliseconds);
                    InstanceEnvRecord profileRecord = ReadProfileEnvironment(desc, content);
                    if (desc.IsProfileBound && profileRecord == null)
                        return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.T("agent.profile_mismatch"), outerSw);
                    Dictionary<string, object> profileEnv = profileRecord != null ? BuildProbeEnvironmentMap(profileRecord) : null;
                    result = ProbeStdio(exePath, probeArgs, desc.Id, budget, cancellationToken, profileEnv);
                }

                result.ElapsedMs = outerSw.ElapsedMilliseconds;
                if (cancellationToken.IsCancellationRequested)
                {
                    result.Ok = false;
                    result.Category = LocalAgentTestCategory.HandshakeTimeout;
                    result.Message = I18n.F("agent.fail_tools_timeout", DefaultTestTimeoutSeconds);
                    LogAgentTest(agentId, "cancelled-before-persist", "discarded result");
                    return result;
                }
                string afterContent = null;
                try
                {
                    using (var guard = desc.IsProfileBound ? new ProfileGuard(desc, desc.ConfigPath, false) : null)
                        afterContent = File.ReadAllText(desc.ConfigPath, Encoding.UTF8);
                }
                catch (Exception) { }
                if (!string.Equals(afterContent, content, StringComparison.Ordinal))
                {
                    result.Ok = false;
                    result.Category = LocalAgentTestCategory.ProtocolMismatch;
                    result.Message = I18n.F("agent.fail_config_entry", desc.ConfigPath);
                    LogAgentTest(agentId, "config-changed-during-test", "discarded result");
                    return result;
                }

                if (result.Ok)
                {
                    string fp = ComputeConfigFingerprintForTransport(desc, content, transport, url);
                    result.ConfigFingerprint = fp;
                    if (!string.IsNullOrEmpty(fp))
                    {
                        PersistVerificationRecord(desc.Id, transport, fp, result.ElapsedMs, result.ServerName, result.ServerVersion);
                        desc.VerifiedConnected = true;
                        desc.VerifiedElapsedMs = result.ElapsedMs;
                        desc.VerifiedServerName = result.ServerName;
                        desc.VerifiedServerVersion = result.ServerVersion;
                        desc.VerifiedAtUtc = DateTime.UtcNow.ToString("o");
                        desc.ConfigFingerprint = fp;
                    }
                    LogAgentTest(agentId, "test-success", "elapsed_ms=" + result.ElapsedMs + " server=" + FormatServerDisplay(result.ServerName, result.ServerVersion));
                }
                else
                {
                    LogAgentTest(agentId, "test-failure", "category=" + result.Category + " detail=" + SanitizeLogText(result.Message));
                }
                return result;
            }
            catch (Exception ex)
            {
                LogAgentTest(agentId, "test-exception", ex.GetType().Name + ": " + SanitizeLogText(ex.Message));
                return MakeFailure(LocalAgentTestCategory.ProcessStartFailed, I18n.F("agent.fail_unexpected", ex.Message), outerSw);
            }
        }

        private static LocalAgentOpResult MakeFailure(LocalAgentTestCategory category, string message, Stopwatch sw)
        {
            return new LocalAgentOpResult
            {
                Ok = false,
                Category = category,
                Message = message,
                ElapsedMs = sw != null ? sw.ElapsedMilliseconds : 0
            };
        }

        private static int RemainingBudgetMs(Stopwatch sw, long budgetMs, CancellationToken cancellationToken)
        {
            if (cancellationToken.IsCancellationRequested) return 0;
            long rem = budgetMs - sw.ElapsedMilliseconds;
            if (rem <= 0) return 0;
            if (rem > budgetMs) rem = budgetMs;
            return (int)Math.Min(rem, 60000);
        }

        private static bool IsEntryDisabled(Dictionary<string, object> entry)
        {
            if (entry == null) return true;
            if (entry.ContainsKey("disabled") && entry["disabled"] is bool && (bool)entry["disabled"]) return true;
            if (entry.ContainsKey("enabled") && entry["enabled"] is bool && !(bool)entry["enabled"]) return true;
            return false;
        }

        private static bool TryParseInitializeResult(
            string text, int expectedId,
            out string serverName, out string serverVersion, out string protocolVersion,
            out string rpcError, out string sample)
        {
            serverName = "open-computeruse";
            serverVersion = "";
            protocolVersion = "";
            rpcError = null;
            sample = "";

            string json = ExtractJsonPayload(text);
            if (string.IsNullOrEmpty(json)) { sample = text; return false; }

            Dictionary<string, object> rpc;
            try { rpc = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json); }
            catch (Exception) { sample = text; return false; }
            if (rpc == null) { sample = text; return false; }

            if (rpc.ContainsKey("error") && rpc["error"] != null)
            {
                var errObj = rpc["error"] as Dictionary<string, object>;
                if (errObj != null)
                {
                    string msg = errObj.ContainsKey("message") && errObj["message"] != null ? errObj["message"].ToString() : "MCP error";
                    if (errObj.ContainsKey("code") && errObj["code"] != null)
                        msg += " (" + errObj["code"] + ")";
                    rpcError = ShortenText(msg, 200);
                }
                else rpcError = ShortenText(rpc["error"].ToString(), 200);
                return false;
            }

            if (!rpc.ContainsKey("id") || !MatchesNumericId(rpc["id"], expectedId)) { sample = text; return false; }

            var result = rpc.ContainsKey("result") ? rpc["result"] as Dictionary<string, object> : null;
            if (result == null) { sample = text; return false; }
            object pv;
            if (!result.TryGetValue("protocolVersion", out pv) || pv == null || string.IsNullOrWhiteSpace(pv.ToString()))
            {
                sample = text;
                return false;
            }
            protocolVersion = pv.ToString();
            var info = result.ContainsKey("serverInfo") ? result["serverInfo"] as Dictionary<string, object> : null;
            if (info != null)
            {
                object n, v;
                if (info.TryGetValue("name", out n) && n != null && n.ToString().Trim().Length > 0) serverName = n.ToString().Trim();
                if (info.TryGetValue("version", out v) && v != null) serverVersion = v.ToString().Trim();
            }
            return true;
        }

        private static string ExtractJsonPayload(string text)
        {
            if (string.IsNullOrWhiteSpace(text)) return null;
            string trimmed = text.Trim();
            if (trimmed.StartsWith("{", StringComparison.Ordinal)) return trimmed;
            string[] lines = text.Replace("\r\n", "\n").Split('\n');
            for (int i = lines.Length - 1; i >= 0; i--)
            {
                string line = lines[i].Trim();
                if (line.StartsWith("data:", StringComparison.Ordinal))
                {
                    string payload = line.Substring(5).Trim();
                    if (payload.StartsWith("{", StringComparison.Ordinal)) return payload;
                }
            }
            return null;
        }

        private static bool MatchesNumericId(object value, int expectedId)
        {
            if (value == null) return false;
            if (value is int) return (int)value == expectedId;
            if (value is long) return (long)value == expectedId;
            if (value is decimal) return (decimal)value == expectedId;
            if (value is double) return Math.Abs((double)value - expectedId) < 0.0001;
            int parsed;
            if (int.TryParse(value.ToString(), out parsed)) return parsed == expectedId;
            return false;
        }

        private static bool IsToolsListWithGetStatus(string text)
        {
            string json = ExtractJsonPayload(text);
            if (string.IsNullOrEmpty(json)) return false;
            try
            {
                var rpc = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json);
                if (rpc == null || !rpc.ContainsKey("result")) return false;
                var result = rpc["result"] as Dictionary<string, object>;
                if (result == null || !result.ContainsKey("tools")) return false;
                var tools = result["tools"] as IEnumerable;
                if (tools == null) return false;
                foreach (object item in tools)
                {
                    var dict = item as Dictionary<string, object>;
                    if (dict != null && dict.ContainsKey("name") && dict["name"] != null &&
                        string.Equals(dict["name"].ToString(), "get_status", StringComparison.Ordinal))
                        return true;
                }
                return false;
            }
            catch (Exception) { return false; }
        }

        private static string FormatServerDisplay(string serverName, string serverVersion)
        {
            string name = string.IsNullOrWhiteSpace(serverName) ? "open-computeruse" : serverName.Trim();
            string ver = (serverVersion ?? "").Trim();
            return string.IsNullOrEmpty(ver) ? name : name + " " + ver;
        }

        private static string ShortenText(string text, int maxLen)
        {
            if (string.IsNullOrEmpty(text)) return "";
            string single = Regex.Replace(text, @"\s+", " ").Trim();
            if (single.Length <= maxLen) return single;
            return single.Substring(0, Math.Max(0, maxLen - 1)) + "…";
        }

        internal static string SanitizeLogText(string text)
        {
            if (string.IsNullOrEmpty(text)) return "";
            string cleaned = BearerTokenRegex.Replace(text, "Bearer <redacted>");
            cleaned = JsonSecretRegex.Replace(cleaned, "$1<redacted>\"");
            cleaned = Regex.Replace(cleaned, @"(?:OCU_AG_CREDENTIAL|OCU_INSTANCE_CREDENTIAL)(\s*[=:]\s*)[0-9a-fA-F]{64}", "$1<redacted>");
            cleaned = Regex.Replace(cleaned, @"gcu-fal\.(?:in1|ag1)\.[A-Za-z0-9._\-]+", "<redacted>");
            cleaned = Regex.Replace(cleaned, @"(?:gcu-fal\.ag1\.)?[a-fA-F0-9]{64}(?:\.[a-fA-F0-9]{64})?", "<redacted>");
            return ShortenText(cleaned, 1200);
        }

        private static string StderrTail(List<string> lines, int maxCount, int maxChars)
        {
            if (lines == null || lines.Count == 0) return "";
            var chosen = new List<string>();
            int total = 0;
            for (int i = lines.Count - 1; i >= 0 && chosen.Count < maxCount; i--)
            {
                string s = lines[i];
                if (string.IsNullOrWhiteSpace(s)) continue;
                if (total + s.Length > maxChars && chosen.Count > 0) break;
                chosen.Insert(0, s.Trim());
                total += s.Length + 1;
            }
            return string.Join(" | ", chosen.ToArray());
        }

        private static bool IsHotkeyConflictStderr(string stderr)
        {
            if (string.IsNullOrEmpty(stderr)) return false;
            string s = stderr.ToLowerInvariant();
            return (s.Contains("emergency stop") && s.Contains("unavailable")) ||
                   s.Contains("ctrl+alt+f11") ||
                   s.Contains("registerhotkey") ||
                   s.Contains("mcp was not started");
        }

        private static bool IsPortOrLockConflictStderr(string stderr)
        {
            if (string.IsNullOrEmpty(stderr)) return false;
            string s = stderr.ToLowerInvariant();
            return s.Contains("address already in use") ||
                   s.Contains("only one usage of each socket address") ||
                   s.Contains("winerror 10048") ||
                   s.Contains("errno 10048") ||
                   s.Contains("database is locked") ||
                   s.Contains("another instance") ||
                   s.Contains("instance already running");
        }

        private static bool LooksLikeUvPreparing(string stderr)
        {
            if (string.IsNullOrEmpty(stderr)) return false;
            string s = stderr.ToLowerInvariant();
            return s.Contains("downloading") || s.Contains("resolved ") || s.Contains("installing") ||
                   s.Contains("building ") || s.Contains("downloaded ") || s.Contains("preparing") ||
                   s.Contains("sending fresh") || s.Contains("resolved packages");
        }

        private static string ReadStdioLineWithDeadline(
            StreamReader reader, ref Task<string> pendingRead, int remainingMs, CancellationToken cancellationToken, out bool timedOut)
        {
            timedOut = false;
            if (remainingMs <= 0 || cancellationToken.IsCancellationRequested) { timedOut = true; return null; }
            if (pendingRead == null) pendingRead = reader.ReadLineAsync();
            Task<string> lineTask = pendingRead;
            Task completed;
            try
            {
                completed = Task.WhenAny(lineTask, Task.Delay(remainingMs, cancellationToken)).Result;
            }
            catch (Exception)
            {
                timedOut = true;
                return null;
            }
            if (!object.ReferenceEquals(completed, lineTask))
            {
                timedOut = true;
                return null;
            }
            pendingRead = null;
            try { return lineTask.Result; }
            catch (Exception) { return null; }
        }

        private static LocalAgentOpResult ClassifyStdioExitOrIo(
            Process proc, List<string> stderrLines, object stderrLock, string agentId, Stopwatch sw,
            LocalAgentTestCategory fallbackCategory, string fallbackMessage)
        {
            string rawTail = "";
            lock (stderrLock) { rawTail = StderrTail(stderrLines, 8, 1200); }
            if (IsHotkeyConflictStderr(rawTail))
                return MakeFailure(LocalAgentTestCategory.InstanceConflict, I18n.T("agent.fail_conflict_hotkey"), sw);
            if (IsPortOrLockConflictStderr(rawTail))
                return MakeFailure(LocalAgentTestCategory.InstanceConflict, I18n.F("agent.fail_conflict_port_detail", ShortenText(rawTail, 160)), sw);
            try { if (proc != null) proc.WaitForExit(300); } catch (Exception) { }
            int exitCode = -1;
            try { if (proc != null && proc.HasExited) exitCode = proc.ExitCode; } catch (Exception) { }
            if (exitCode == 23)
                return MakeFailure(LocalAgentTestCategory.InstanceConflict, I18n.T("agent.fail_conflict_hotkey"), sw);
            string tail;
            lock (stderrLock) { tail = ShortenText(StderrTail(stderrLines, 3, 240), 180); }
            if (!string.IsNullOrEmpty(tail))
                return MakeFailure(LocalAgentTestCategory.ProcessStartFailed, I18n.F("agent.fail_process_exit", exitCode, tail), sw);
            return MakeFailure(fallbackCategory, fallbackMessage, sw);
        }

        internal static void KillProcessTree(Process proc, string agentId)
        {
            if (proc == null) return;
            int pid = 0;
            try { pid = proc.Id; } catch (Exception) { }
            var sw = Stopwatch.StartNew();
            try { if (!proc.HasExited) proc.StandardInput.Close(); }
            catch (Exception) { }
            bool exited = false;
            try { exited = proc.WaitForExit(400); } catch (Exception) { }

            if (!exited && pid > 0)
            {
                string taskkill = Path.Combine(Environment.SystemDirectory, "taskkill.exe");
                try
                {
                    if (File.Exists(taskkill))
                    {
                        using (var tk = new Process())
                        {
                            tk.StartInfo = new ProcessStartInfo
                            {
                                FileName = taskkill,
                                Arguments = "/PID " + pid + " /T /F",
                                UseShellExecute = false,
                                CreateNoWindow = true,
                                RedirectStandardOutput = false,
                                RedirectStandardError = false
                            };
                            tk.Start();
                            tk.WaitForExit(2000);
                        }
                    }
                }
                catch (Exception) { }
            }

            try { if (!proc.HasExited) proc.Kill(); } catch (Exception) { }
            try { proc.WaitForExit(500); } catch (Exception) { }
            try { proc.CancelErrorRead(); } catch (Exception) { }
            try { proc.Dispose(); } catch (Exception) { }
            LogAgentTest(agentId, "cleanup-done", "pid=" + pid + " kill_cleanup_ms=" + sw.ElapsedMilliseconds);
        }

        // ---------------- uv mirror and dependency slimming configuration ----------------

        internal const string UvPrimaryMirrorIndexUrl = "https://mirrors.ustc.edu.cn/pypi/simple";
        internal const string UvSecondaryMirrorIndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple";
        internal const string UvOfficialPypiIndexUrl = "https://pypi.org/simple";
        internal const string UvOverridesFileName = "local-agent-uv-overrides.txt";
        internal const string UvIndexStateFileName = "local-agent-uv-index.txt";
        internal const string UvOpenCvOverrideLine = "opencv-python; python_version < \"0\"";
        private static readonly UTF8Encoding UvUtf8NoBom = new UTF8Encoding(false);

        internal static string GetLocalAgentUvOverridesPath()
        {
            return Path.Combine(AppPaths.GetUserDataDir(), UvOverridesFileName);
        }

        internal static string GetLocalAgentUvIndexStatePath()
        {
            return Path.Combine(AppPaths.GetUserDataDir(), UvIndexStateFileName);
        }

        internal static string EnsureLocalAgentUvOverridesFile()
        {
            try
            {
                string path = GetLocalAgentUvOverridesPath();
                string content = UvOpenCvOverrideLine + "\n";
                string existing = File.Exists(path) ? File.ReadAllText(path, Encoding.UTF8) : null;
                if (!string.Equals(existing, content, StringComparison.Ordinal))
                {
                    string dir = Path.GetDirectoryName(path);
                    if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                    WriteUvConfigTextBestEffort(path, content);
                }
                return File.Exists(path) ? path : null;
            }
            catch (Exception) { return null; }
        }

        private static void WriteUvConfigTextBestEffort(string path, string content)
        {
            string tmp = path + ".tmp-" + Guid.NewGuid().ToString("N");
            try
            {
                File.WriteAllText(tmp, content, UvUtf8NoBom);
                if (File.Exists(path))
                {
                    try { File.Replace(tmp, path, null); }
                    catch (Exception) { File.Copy(tmp, path, true); }
                }
                else File.Move(tmp, path);
            }
            finally
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch (Exception) { }
            }
        }

        private static bool IsValidUvIndexUrl(string value)
        {
            if (string.IsNullOrWhiteSpace(value)) return false;
            Uri uri;
            if (!Uri.TryCreate(value.Trim(), UriKind.Absolute, out uri)) return false;
            return uri.Scheme == Uri.UriSchemeHttps || uri.Scheme == Uri.UriSchemeHttp;
        }

        internal static string ReadRecordedLocalAgentUvIndex()
        {
            try
            {
                string path = GetLocalAgentUvIndexStatePath();
                if (!File.Exists(path)) return null;
                string[] lines = File.ReadAllLines(path, Encoding.UTF8);
                foreach (string raw in lines)
                {
                    string candidate = (raw ?? "").Trim();
                    if (candidate.Length == 0 || candidate.StartsWith("#", StringComparison.Ordinal)) continue;
                    return IsValidUvIndexUrl(candidate) ? candidate : null;
                }
            }
            catch (Exception) { }
            return null;
        }

        internal static void WriteRecordedLocalAgentUvIndex(string indexUrl)
        {
            if (!IsValidUvIndexUrl(indexUrl)) return;
            try
            {
                string path = GetLocalAgentUvIndexStatePath();
                string dir = Path.GetDirectoryName(path);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                WriteUvConfigTextBestEffort(path, indexUrl.Trim() + "\n");
            }
            catch (Exception) { }
        }

        internal static List<string> GetLocalAgentUvIndexCandidates()
        {
            var result = new List<string>();
            string overrideCandidates = Environment.GetEnvironmentVariable("OCU_UV_WARMUP_INDEX_CANDIDATES");
            if (!string.IsNullOrWhiteSpace(overrideCandidates))
            {
                foreach (string part in overrideCandidates.Split(new char[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    string u = part.Trim();
                    if (IsValidUvIndexUrl(u) && !result.Contains(u)) result.Add(u);
                }
                if (result.Count > 0) return result;
            }

            var preferred = new List<string>();
            string envDefault = Environment.GetEnvironmentVariable("UV_DEFAULT_INDEX");
            string envLegacy = Environment.GetEnvironmentVariable("UV_INDEX_URL");
            if (!string.IsNullOrWhiteSpace(envDefault)) preferred.Add(envDefault.Trim());
            else if (!string.IsNullOrWhiteSpace(envLegacy)) preferred.Add(envLegacy.Trim());
            preferred.Add(UvPrimaryMirrorIndexUrl);
            preferred.Add(UvSecondaryMirrorIndexUrl);
            preferred.Add(UvOfficialPypiIndexUrl);

            foreach (string u in preferred)
            {
                if (IsValidUvIndexUrl(u) && !result.Contains(u)) result.Add(u);
            }
            return result;
        }

        internal static void ApplyLocalAgentUvProbeEnvironment(ProcessStartInfo psi, string command, string[] args, string agentId)
        {
            if (psi == null) return;
            bool looksLikeUvx = string.Equals(Path.GetFileNameWithoutExtension(command ?? ""), "uvx", StringComparison.OrdinalIgnoreCase)
                || (args != null && Array.IndexOf(args, "--from") >= 0);
            if (!looksLikeUvx) return;

            bool argsHaveIndex = false;
            bool argsHaveOverrides = false;
            foreach (string a in args ?? new string[0])
            {
                if (string.IsNullOrEmpty(a)) continue;
                if (string.Equals(a, "--default-index", StringComparison.Ordinal) ||
                    string.Equals(a, "--index-url", StringComparison.Ordinal) ||
                    string.Equals(a, "-i", StringComparison.Ordinal) ||
                    a.StartsWith("--default-index=", StringComparison.Ordinal) ||
                    a.StartsWith("--index-url=", StringComparison.Ordinal))
                    argsHaveIndex = true;
                if (string.Equals(a, "--overrides", StringComparison.Ordinal) ||
                    a.StartsWith("--overrides=", StringComparison.Ordinal))
                    argsHaveOverrides = true;
            }

            string appliedIndex = null;
            if (!argsHaveIndex)
            {
                string recorded = ReadRecordedLocalAgentUvIndex();
                if (!string.IsNullOrEmpty(recorded))
                {
                    psi.EnvironmentVariables["UV_DEFAULT_INDEX"] = recorded;
                    psi.EnvironmentVariables.Remove("UV_INDEX_URL");
                    appliedIndex = recorded;
                }
            }

            string overridePath = null;
            if (!argsHaveOverrides)
            {
                overridePath = EnsureLocalAgentUvOverridesFile();
                if (!string.IsNullOrEmpty(overridePath))
                    psi.EnvironmentVariables["UV_OVERRIDE"] = overridePath;
            }
            if (!psi.EnvironmentVariables.ContainsKey("UV_CONCURRENT_DOWNLOADS") ||
                string.IsNullOrWhiteSpace(psi.EnvironmentVariables["UV_CONCURRENT_DOWNLOADS"]))
                psi.EnvironmentVariables["UV_CONCURRENT_DOWNLOADS"] = "50";
            LogAgentTest("uv", "probe-env", "agent=" + (agentId ?? "-") + " index=" + (appliedIndex ?? "<default-or-cli>") +
                " overrides=" + (string.IsNullOrEmpty(overridePath) ? "off" : "slim-cv2"));
        }

        // ---------------- Config entry command/args readers ----------------

        internal static bool TryReadConfiguredStdio(LocalAgentDescriptor desc, string content, out string command, out string[] args)
        {
            command = null;
            args = null;
            if (desc == null || string.IsNullOrEmpty(content)) return false;

            if (desc.IsToml)
            {
                string section;
                if (!TryExtractTomlSection(content, ServerKey, out section)) return false;
                string rawCommand, rawArgs;
                if (TryGetTomlValue(section, "command", out rawCommand)) command = ParseTomlScalarString(rawCommand);
                if (TryGetTomlValue(section, "args", out rawArgs)) args = ParseTomlStringArray(rawArgs);
                return !string.IsNullOrWhiteSpace(command);
            }

            Dictionary<string, object> entry = null;
            try { entry = ReadServer(desc, content); } catch (Exception) { return false; }
            if (entry == null) return false;
            object cmdObj;
            if (entry.TryGetValue("command", out cmdObj) && cmdObj != null)
            {
                string scalar = cmdObj as string;
                if (scalar != null) command = scalar;
                else
                {
                    var cmdList = new List<string>();
                    foreach (object item in (cmdObj as IEnumerable) ?? new object[0])
                        if (item != null) cmdList.Add(item.ToString());
                    if (cmdList.Count > 0)
                    {
                        command = cmdList[0];
                        if (cmdList.Count > 1) args = cmdList.GetRange(1, cmdList.Count - 1).ToArray();
                    }
                }
            }
            object argsObj;
            if (args == null && entry.TryGetValue("args", out argsObj) && argsObj != null)
            {
                var list = new List<string>();
                foreach (object item in (argsObj as IEnumerable) ?? new object[0])
                    list.Add(item != null ? item.ToString() : "");
                args = list.ToArray();
            }
            return !string.IsNullOrWhiteSpace(command);
        }

        private static bool SameLaunch(string command, string[] args, string otherCommand, string[] otherArgs)
        {
            if (!string.Equals(NormalizeLaunchPath(command), NormalizeLaunchPath(otherCommand), StringComparison.OrdinalIgnoreCase))
                return false;
            var a = args ?? new string[0];
            var b = otherArgs ?? new string[0];
            if (a.Length != b.Length) return false;
            for (int i = 0; i < a.Length; i++)
                if (!string.Equals(a[i], b[i], StringComparison.Ordinal)) return false;
            return true;
        }

        private static string NormalizeLaunchPath(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return "";
            string c = path.Trim();
            if (c.Length >= 2 && c[0] == '"' && c[c.Length - 1] == '"') c = c.Substring(1, c.Length - 2);
            try { return Path.GetFullPath(c); } catch (Exception) { return c; }
        }

        private static string ResolveConfiguredExecutablePath(string command, string configDir)
        {
            if (string.IsNullOrWhiteSpace(command)) return null;
            string c = command.Trim();
            if (c.Length >= 2 && c[0] == '"' && c[c.Length - 1] == '"') c = c.Substring(1, c.Length - 2);

            try
            {
                if (Path.IsPathRooted(c))
                    return File.Exists(c) ? Path.GetFullPath(c) : null;

                if (c.IndexOf('\\') >= 0 || c.IndexOf('/') >= 0)
                {
                    try { if (File.Exists(c)) return Path.GetFullPath(c); } catch (Exception) { }
                    if (!string.IsNullOrEmpty(configDir))
                    {
                        string combined = Path.Combine(configDir, c);
                        if (File.Exists(combined)) return Path.GetFullPath(combined);
                    }
                    return null;
                }

                string onPath = FindCommandPath(c, Environment.GetEnvironmentVariable("PATH"), new string[] { "", ".exe", ".cmd", ".bat" });
                if (!string.IsNullOrEmpty(onPath)) return Path.GetFullPath(onPath);
                if (string.Equals(c, "uvx", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(c, "uvx.exe", StringComparison.OrdinalIgnoreCase))
                    return ResolveUvxAbsolutePath();
            }
            catch (Exception) { return null; }
            return null;
        }

        private static bool TryExtractTomlSection(string toml, string serverKey, out string sectionBody)
        {
            sectionBody = null;
            if (string.IsNullOrWhiteSpace(toml)) return false;
            string[] lines = toml.Replace("\r\n", "\n").Split('\n');
            bool inSection = false;
            var sb = new StringBuilder();
            for (int i = 0; i < lines.Length; i++)
            {
                string line = lines[i];
                if (TomlHeaderRe.IsMatch(line))
                {
                    if (IsTargetTomlHeader(line, serverKey)) { inSection = true; continue; }
                    if (inSection) break;
                    continue;
                }
                if (inSection) sb.AppendLine(line);
            }
            if (!inSection) return false;
            sectionBody = sb.ToString();
            return true;
        }

        private static bool TryGetTomlValue(string sectionBody, string key, out string rawValue)
        {
            rawValue = null;
            if (string.IsNullOrEmpty(sectionBody)) return false;
            int i = 0;
            int n = sectionBody.Length;
            while (i < n)
            {
                // Skip whitespace and comments at line start
                while (i < n && (sectionBody[i] == ' ' || sectionBody[i] == '\t' || sectionBody[i] == '\r')) i++;
                if (i >= n) break;
                if (sectionBody[i] == '#') { while (i < n && sectionBody[i] != '\n') i++; continue; }
                if (sectionBody[i] == '\n') { i++; continue; }

                int keyStart = i;
                string currentKey = null;
                if (sectionBody[i] == '"' || sectionBody[i] == '\'')
                {
                    int next;
                    currentKey = ReadTomlStringAt(sectionBody, i, out next);
                    i = next;
                }
                else
                {
                    while (i < n && (char.IsLetterOrDigit(sectionBody[i]) || sectionBody[i] == '_' || sectionBody[i] == '-')) i++;
                    currentKey = sectionBody.Substring(keyStart, i - keyStart);
                }
                i = SkipWs(sectionBody, i, n);
                if (i >= n || sectionBody[i] != '=') { while (i < n && sectionBody[i] != '\n') i++; continue; }
                i = SkipWs(sectionBody, i + 1, n);
                int valStart = i;
                int depth = 0;
                bool inBasic = false, inLiteral = false, esc = false, comment = false;
                while (i < n)
                {
                    char ch = sectionBody[i];
                    if (comment) { if (ch == '\n') comment = false; i++; continue; }
                    if (inBasic)
                    {
                        if (esc) { esc = false; i++; continue; }
                        if (ch == '\\') { esc = true; i++; continue; }
                        if (ch == '"') inBasic = false;
                        i++; continue;
                    }
                    if (inLiteral)
                    {
                        if (ch == '\'') inLiteral = false;
                        i++; continue;
                    }
                    if (ch == '"') { inBasic = true; i++; continue; }
                    if (ch == '\'') { inLiteral = true; i++; continue; }
                    if (ch == '#') { comment = true; i++; continue; }
                    if (ch == '[' || ch == '{') { depth++; i++; continue; }
                    if (ch == ']' || ch == '}') { depth--; i++; continue; }
                    if (ch == '\n' && depth <= 0) break;
                    i++;
                }
                int valEnd = i;
                while (valEnd > valStart && char.IsWhiteSpace(sectionBody[valEnd - 1])) valEnd--;
                if (string.Equals(currentKey, key, StringComparison.Ordinal))
                {
                    rawValue = sectionBody.Substring(valStart, valEnd - valStart);
                    return true;
                }
                while (i < n && sectionBody[i] != '\n') i++;
            }
            return false;
        }

        private static string ReadTomlStringAt(string s, int start, out int nextIndex)
        {
            nextIndex = start + 1;
            if (start >= s.Length) return "";
            if (s[start] == '\'')
            {
                int end = s.IndexOf('\'', start + 1);
                if (end < 0) end = s.Length;
                nextIndex = Math.Min(s.Length, end + 1);
                return s.Substring(start + 1, end - start - 1);
            }
            var sb = new StringBuilder();
            int i = start + 1;
            while (i < s.Length)
            {
                char ch = s[i++];
                if (ch == '"') { nextIndex = i; return sb.ToString(); }
                if (ch == '\\' && i < s.Length)
                {
                    char e = s[i++];
                    if (e == 'n') sb.Append('\n');
                    else if (e == 'r') sb.Append('\r');
                    else if (e == 't') sb.Append('\t');
                    else if (e == 'b') sb.Append('\b');
                    else if (e == 'f') sb.Append('\f');
                    else if (e == 'u' && i + 4 <= s.Length) { sb.Append((char)Convert.ToInt32(s.Substring(i, 4), 16)); i += 4; }
                    else sb.Append(e);
                }
                else sb.Append(ch);
            }
            nextIndex = i;
            return sb.ToString();
        }

        private static string ParseTomlScalarString(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return null;
            string t = raw.Trim();
            if (t[0] == '"' || t[0] == '\'')
            {
                int next;
                return ReadTomlStringAt(t, 0, out next);
            }
            int hash = t.IndexOf('#');
            if (hash >= 0) t = t.Substring(0, hash);
            return t.Trim();
        }

        private static string[] ParseTomlStringArray(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return null;
            string t = raw.Trim();
            if (!t.StartsWith("[", StringComparison.Ordinal)) return null;
            var list = new List<string>();
            int i = 1;
            while (i < t.Length)
            {
                char ch = t[i];
                if (char.IsWhiteSpace(ch) || ch == ',') { i++; continue; }
                if (ch == ']') break;
                if (ch == '#') { while (i < t.Length && t[i] != '\n') i++; continue; }
                if (ch == '"' || ch == '\'')
                {
                    int next;
                    string val = ReadTomlStringAt(t, i, out next);
                    list.Add(val);
                    i = next;
                    continue;
                }
                int start = i;
                while (i < t.Length && t[i] != ',' && t[i] != ']') i++;
                string bare = t.Substring(start, i - start).Trim();
                if (bare.Length > 0) list.Add(bare);
            }
            return list.ToArray();
        }

        // ---------------- Verification persistence ----------------

        private static string GetVerificationStorePath()
        {
            return Path.Combine(AppPaths.GetUserDataDir(), VerificationStoreFileName);
        }

        private static bool TryReadTomlHttpEntry(string toml, out string url, out string token)
        {
            url = null;
            token = null;
            string section;
            if (!TryExtractTomlSection(toml, ServerKey, out section)) return false;
            string rawUrl;
            if (TryGetTomlValue(section, "url", out rawUrl))
                url = ParseTomlScalarString(rawUrl);
            string rawHeaders;
            if (TryGetTomlValue(section, "http_headers", out rawHeaders) && !string.IsNullOrEmpty(rawHeaders))
            {
                var m = Regex.Match(rawHeaders, "(?i)[\"']?Authorization[\"']?\\s*=\\s*[\"']Bearer\\s+([^\"']+)[\"']");
                if (m.Success) token = m.Groups[1].Value;
            }
            if (string.IsNullOrEmpty(token))
            {
                string rawAuth;
                if (TryGetTomlValue(section, "bearer_token", out rawAuth))
                    token = ParseTomlScalarString(rawAuth);
            }
            return !string.IsNullOrEmpty(url);
        }

        private static string Sha256Hex(string input)
        {
            using (var sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(Encoding.UTF8.GetBytes(input ?? ""));
                var sb = new StringBuilder(hash.Length * 2);
                for (int i = 0; i < hash.Length; i++) sb.Append(hash[i].ToString("x2"));
                return sb.ToString();
            }
        }

        internal static bool TryReadConfiguredHttpEntry(LocalAgentDescriptor desc, string content, out string actualUrl, out string actualToken)
        {
            actualUrl = null;
            actualToken = null;
            if (desc != null && desc.IsToml)
                return TryReadTomlHttpEntry(content, out actualUrl, out actualToken);
            try
            {
                var entry = ReadServer(desc, content);
                if (entry == null) return false;
                foreach (string k in new[] { "url", "serverUrl", "httpUrl" })
                {
                    object v;
                    if (entry.TryGetValue(k, out v) && v is string && !string.IsNullOrWhiteSpace((string)v))
                    {
                        actualUrl = ((string)v).Trim();
                        break;
                    }
                }
                object headersObj;
                if (entry.TryGetValue("headers", out headersObj) && TryExtractBearerToken(headersObj, out actualToken)) { }
                object requestOptionsObj;
                if (actualToken == null && entry.TryGetValue("requestOptions", out requestOptionsObj) && requestOptionsObj is Dictionary<string, object>)
                {
                    var requestOptions = (Dictionary<string, object>)requestOptionsObj;
                    object nestedHeaders;
                    if (requestOptions.TryGetValue("headers", out nestedHeaders))
                        TryExtractBearerToken(nestedHeaders, out actualToken);
                }
                return !string.IsNullOrEmpty(actualUrl);
            }
            catch (Exception) { return false; }
        }

        private static bool TryExtractBearerToken(object headersObj, out string token)
        {
            token = null;
            var headers = headersObj as Dictionary<string, object>;
            if (headers == null) return false;
            foreach (var kv in headers)
            {
                if (string.Equals(kv.Key, "Authorization", StringComparison.OrdinalIgnoreCase) && kv.Value is string)
                {
                    string auth = ((string)kv.Value).Trim();
                    token = auth.StartsWith("Bearer ", StringComparison.OrdinalIgnoreCase) ? auth.Substring(7).Trim() : auth;
                    return !string.IsNullOrEmpty(token);
                }
            }
            return false;
        }

        internal static string ComputeConfigFingerprintForTransport(LocalAgentDescriptor desc, string content, LocalAgentTransport transport, string url)
        {
            string raw;
            if (transport == LocalAgentTransport.LocalHttp)
            {
                string actualUrl, actualToken;
                if (TryReadConfiguredHttpEntry(desc, content, out actualUrl, out actualToken))
                    raw = "http\n" + (actualUrl ?? "") + "\n" + Sha256Hex(actualToken ?? "");
                else
                    raw = "http\n" + (url ?? "") + "\n" + Sha256Hex(content ?? "");
            }
            else
            {
                string command;
                string[] args;
                if (TryReadConfiguredStdio(desc, content, out command, out args))
                    raw = "stdio\n" + (command ?? "") + "\n" + string.Join("\u001f", args ?? new string[0]);
                else
                    raw = "stdio\n" + content;
                if (desc.IsProfileBound)
                {
                    InstanceEnvRecord env = ReadProfileEnvironment(desc, content);
                    if (env != null)
                        raw += "\n" + (env.KindSlug ?? "") + "\n" + (env.Profile ?? "") + "\n" + Sha256Hex(env.Credential ?? "") +
                            "\n" + (env.CoordinationDb ?? "");
                }
            }
            return Sha256Hex(raw);
        }

        internal static InstanceEnvRecord ReadProfileEnvironment(LocalAgentDescriptor desc, string rawContent)
        {
            if (desc == null || !desc.IsProfileBound || string.IsNullOrEmpty(rawContent) || !IsHex64(desc.ProfileFingerprint))
                return null;
            AgentRegistrySpec spec = GetAgentRegistrySpec(desc.Kind);
            if (spec != null && spec.StdioBinding == StdioBindingTransport.PrivateSecretFile)
            {
                string configuredCommand;
                string[] cliArgs;
                if (!TryReadConfiguredStdio(desc, rawContent, out configuredCommand, out cliArgs) || cliArgs == null) return null;
                string secretPath = null;
                for (int i = 0; i < cliArgs.Length; i++)
                {
                    string a = cliArgs[i];
                    if (string.Equals(a, "--instance-secret-file", StringComparison.Ordinal))
                    {
                        if (i + 1 < cliArgs.Length) secretPath = cliArgs[i + 1];
                        break;
                    }
                    if (a != null && a.StartsWith("--instance-secret-file=", StringComparison.Ordinal))
                    {
                        secretPath = a.Substring("--instance-secret-file=".Length);
                        break;
                    }
                }
                if (string.IsNullOrEmpty(secretPath) || !Path.IsPathRooted(secretPath)) return null;
                InstanceEnvRecord secretRecord;
                if (!TryReadInstanceSecretFile(secretPath, "claude-code", desc.ProfileFingerprint, out secretRecord) || secretRecord == null)
                    return null;
                try
                {
                    if (!string.Equals(Path.GetFullPath(secretRecord.CoordinationDb), Path.GetFullPath(ProfileCoordinationDb()), StringComparison.OrdinalIgnoreCase))
                        return null;
                }
                catch (Exception) { return null; }
                return secretRecord;
            }

            Map envMap = null;
            try
            {
                if (desc.IsToml)
                {
                    string envBody;
                    if (!TryExtractTomlSubSection(rawContent, ServerKey, "env", out envBody)) return null;
                    envMap = new Map();
                    FillTomlEnvValue(envBody, "OCU_AG_PROFILE", envMap);
                    FillTomlEnvValue(envBody, "OCU_AG_CREDENTIAL", envMap);
                    FillTomlEnvValue(envBody, "OCU_AGENT_KIND", envMap);
                    FillTomlEnvValue(envBody, "OCU_INSTANCE_PROFILE", envMap);
                    FillTomlEnvValue(envBody, "OCU_INSTANCE_CREDENTIAL", envMap);
                    FillTomlEnvValue(envBody, "GEMINI_MCP_COORDINATION_DB", envMap);
                    FillTomlEnvValue(envBody, "GEMINI_MCP_STATE_DIR", envMap);
                }
                else
                {
                    Map entry = ReadServer(desc, rawContent);
                    if (entry == null) return null;
                    string envKey = spec != null && !string.IsNullOrEmpty(spec.StdioEnvKey) ? spec.StdioEnvKey : "env";
                    object block;
                    if (!entry.TryGetValue(envKey, out block) || !(block is Dictionary<string, object>)) return null;
                    envMap = (Map)block;
                }
            }
            catch (Exception) { return null; }
            return BuildInstanceEnvRecordFromMap(desc, spec, envMap);
        }

        private static void FillTomlEnvValue(string envBody, string key, Map target)
        {
            string raw;
            if (TryGetTomlValue(envBody, key, out raw))
            {
                string value = ParseTomlScalarString(raw);
                if (value != null) target[key] = value;
            }
        }

        private static InstanceEnvRecord BuildInstanceEnvRecordFromMap(LocalAgentDescriptor desc, AgentRegistrySpec spec, Map envMap)
        {
            if (envMap == null || desc == null || !IsHex64(desc.ProfileFingerprint)) return null;
            string kindSlug = spec != null ? spec.KindSlug : (desc.Kind == LocalAgentKind.Antigravity ? "antigravity" : null);
            if (string.IsNullOrEmpty(kindSlug)) return null;
            object dbObj, stateObj, fpObj, credObj, kindObj;
            if (!envMap.TryGetValue("GEMINI_MCP_COORDINATION_DB", out dbObj) || !(dbObj is string) || string.IsNullOrWhiteSpace((string)dbObj))
                return null;
            string fullDb, expectedDb;
            try
            {
                fullDb = Path.GetFullPath((string)dbObj);
                expectedDb = Path.GetFullPath(ProfileCoordinationDb());
            }
            catch (Exception) { return null; }
            if (!string.Equals(fullDb, expectedDb, StringComparison.OrdinalIgnoreCase)) return null;

            string stateDir = Path.GetFullPath(AppPaths.GetUserDataDir());
            if (envMap.TryGetValue("GEMINI_MCP_STATE_DIR", out stateObj) && stateObj is string && !string.IsNullOrWhiteSpace((string)stateObj))
            {
                try { stateDir = Path.GetFullPath((string)stateObj); } catch (Exception) { }
            }

            if (kindSlug == "antigravity")
            {
                envMap.TryGetValue("OCU_AG_PROFILE", out fpObj);
                envMap.TryGetValue("OCU_AG_CREDENTIAL", out credObj);
                string agProfile = fpObj as string, agCred = credObj as string;
                if (!string.Equals(agProfile, desc.ProfileFingerprint, StringComparison.Ordinal) || !IsHex64(agCred)) return null;
                return new InstanceEnvRecord { KindSlug = "antigravity", Profile = agProfile, Credential = agCred, CoordinationDb = fullDb, StateDir = stateDir, SecretFilePath = null };
            }

            if (!AgentRegistry.IsSupportedInstanceSlug(kindSlug)) return null;
            envMap.TryGetValue("OCU_AGENT_KIND", out kindObj);
            envMap.TryGetValue("OCU_INSTANCE_PROFILE", out fpObj);
            envMap.TryGetValue("OCU_INSTANCE_CREDENTIAL", out credObj);
            string inKind = kindObj as string, inProfile = fpObj as string, inCred = credObj as string;
            if (!string.Equals(inKind, kindSlug, StringComparison.Ordinal) ||
                !string.Equals(inProfile, desc.ProfileFingerprint, StringComparison.Ordinal) || !IsHex64(inCred))
                return null;
            return new InstanceEnvRecord { KindSlug = kindSlug, Profile = inProfile, Credential = inCred, CoordinationDb = fullDb, StateDir = stateDir, SecretFilePath = null };
        }

        private static Dictionary<string, object> BuildProbeEnvironmentMap(InstanceEnvRecord record)
        {
            var map = new Map(StringComparer.OrdinalIgnoreCase);
            if (record == null) return map;
            foreach (var pair in record.ToProbeEnvironment())
                map[pair.Key] = pair.Value;
            return map;
        }

        private static Dictionary<string, Dictionary<string, object>> LoadVerificationRecords()
        {
            var result = new Dictionary<string, Dictionary<string, object>>(StringComparer.OrdinalIgnoreCase);
            string path = GetVerificationStorePath();
            try
            {
                if (!File.Exists(path)) return result;
                string json = File.ReadAllText(path, Encoding.UTF8);
                var root = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json);
                if (root == null) return result;
                foreach (var pair in root)
                {
                    var rec = pair.Value as Dictionary<string, object>;
                    if (rec != null) result[pair.Key] = rec;
                }
            }
            catch (Exception) { }
            return result;
        }

        private static void SaveVerificationRecords(Dictionary<string, Dictionary<string, object>> records)
        {
            string path = GetVerificationStorePath();
            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            string tmp = path + ".tmp-" + Guid.NewGuid().ToString("N") + ".json";
            try
            {
                string json = new JavaScriptSerializer().Serialize(records);
                File.WriteAllBytes(tmp, new UTF8Encoding(false).GetBytes(json));
                TightenFileAclToCurrentUser(tmp);
                if (File.Exists(path))
                {
                    string backup = path + ".bak-verify";
                    try { File.Replace(tmp, path, backup); try { if (File.Exists(backup)) File.Delete(backup); } catch (Exception) { } }
                    catch (Exception) { File.Copy(tmp, path, true); }
                }
                else File.Move(tmp, path);
            }
            finally
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch (Exception) { }
            }
        }

        private static void PersistVerificationRecord(string agentId, LocalAgentTransport transport, string fingerprint, long elapsedMs, string serverName, string serverVersion)
        {
            if (string.IsNullOrEmpty(agentId) || string.IsNullOrEmpty(fingerprint)) return;
            lock (VerificationLock)
            {
                try
                {
                    var records = LoadVerificationRecords();
                    records[agentId] = new Dictionary<string, object>
                    {
                        { "fingerprint", fingerprint },
                        { "transport", transport.ToString() },
                        { "elapsed_ms", elapsedMs },
                        { "server_name", serverName ?? "open-computeruse" },
                        { "server_version", serverVersion ?? "" },
                        { "verified_at_utc", DateTime.UtcNow.ToString("o") }
                    };
                    SaveVerificationRecords(records);
                }
                catch (Exception ex)
                {
                    LogAgentTest(agentId, "persist-failed", SanitizeLogText(ex.Message));
                }
            }
        }

        internal static void ClearPersistedVerification(string agentId)
        {
            if (string.IsNullOrEmpty(agentId)) return;
            lock (VerificationLock)
            {
                try
                {
                    var records = LoadVerificationRecords();
                    if (records.ContainsKey(agentId))
                    {
                        records.Remove(agentId);
                        SaveVerificationRecords(records);
                    }
                }
                catch (Exception) { }
            }
        }

        private static Dictionary<string, object> FindVerificationRecordWithLegacyFallback(LocalAgentDescriptor desc, out string matchedKey)
        {
            matchedKey = null;
            if (desc == null || string.IsNullOrEmpty(desc.Id)) return null;
            var records = LoadVerificationRecords();
            Dictionary<string, object> rec;
            if (records.TryGetValue(desc.Id, out rec) && rec != null)
            {
                matchedKey = desc.Id;
                return rec;
            }
            if (desc.IsDefaultInstance || desc.Kind == LocalAgentKind.Antigravity)
            {
                AgentRegistrySpec spec = GetAgentRegistrySpec(desc.Kind);
                string legacyKey = spec != null ? spec.KindSlug : (desc.Kind == LocalAgentKind.Antigravity ? "antigravity" : null);
                if (!string.IsNullOrEmpty(legacyKey) &&
                    !string.Equals(legacyKey, desc.Id, StringComparison.OrdinalIgnoreCase) &&
                    records.TryGetValue(legacyKey, out rec) && rec != null)
                {
                    matchedKey = legacyKey;
                    return rec;
                }
            }
            return null;
        }

        private static void ApplyPersistedVerification(LocalAgentDescriptor desc, string content, LocalAgentTransport transport)
        {
            if (desc == null) return;
            desc.VerifiedConnected = false;
            if (string.IsNullOrEmpty(desc.Id)) return;
            string url = DefaultHttpUrl;
            string fp = ComputeConfigFingerprintForTransport(desc, content, transport, url);
            desc.ConfigFingerprint = fp;
            if (string.IsNullOrEmpty(fp)) return;

            Dictionary<string, object> rec;
            string matchedKey;
            lock (VerificationLock) { rec = FindVerificationRecordWithLegacyFallback(desc, out matchedKey); }
            if (rec == null) return;
            object fpObj, trObj;
            if (rec.TryGetValue("transport", out trObj) && trObj != null && !string.Equals(trObj.ToString(), transport.ToString(), StringComparison.Ordinal)) return;

            long elapsedMs = ReadLongField(rec, "elapsed_ms");
            string serverName = rec.ContainsKey("server_name") && rec["server_name"] != null ? rec["server_name"].ToString() : "open-computeruse";
            string serverVersion = rec.ContainsKey("server_version") && rec["server_version"] != null ? rec["server_version"].ToString() : "";
            string verifiedAt = rec.ContainsKey("verified_at_utc") && rec["verified_at_utc"] != null ? rec["verified_at_utc"].ToString() : "";

            bool fpMatches = rec.TryGetValue("fingerprint", out fpObj) && fpObj != null && string.Equals(fpObj.ToString(), fp, StringComparison.Ordinal);
            if (!fpMatches)
            {
                // Preserve prior verification metadata while keeping ConfiguredUnverified so the user can re-probe in one click.
                desc.VerifiedServerName = serverName;
                desc.VerifiedServerVersion = serverVersion;
                desc.VerifiedAtUtc = verifiedAt;
                return;
            }

            desc.VerifiedConnected = true;
            desc.State = LocalAgentConfigState.Connected;
            desc.VerifiedElapsedMs = elapsedMs;
            desc.VerifiedServerName = serverName;
            desc.VerifiedServerVersion = serverVersion;
            desc.VerifiedAtUtc = verifiedAt;
            if (!string.IsNullOrEmpty(matchedKey) && !string.Equals(matchedKey, desc.Id, StringComparison.OrdinalIgnoreCase))
            {
                PersistVerificationRecord(desc.Id, transport, fp, elapsedMs, serverName, serverVersion);
            }
        }

        private static Dictionary<string, object> GetRecordSafe(string agentId)
        {
            var records = LoadVerificationRecords();
            Dictionary<string, object> rec;
            return records.TryGetValue(agentId, out rec) ? rec : null;
        }

        private static long ReadLongField(Dictionary<string, object> rec, string key)
        {
            object val;
            if (!rec.TryGetValue(key, out val) || val == null) return 0;
            long parsed;
            return long.TryParse(val.ToString(), out parsed) ? parsed : 0;
        }

        // ---------------- Test logging and log viewer ----------------

        internal static string GetTestLogPath()
        {
            return Path.Combine(Path.Combine(AppPaths.GetUserDataDir(), "logs"), "local-agent-test.log");
        }

        internal static void LogAgentTest(string agentId, string stage, string detail)
        {
            try
            {
                string path = GetTestLogPath();
                string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") +
                    " [" + (agentId ?? "-") + "] [" + (stage ?? "-") + "] " + SanitizeLogText(detail) + Environment.NewLine;
                lock (TestLogLock)
                {
                    string dir = Path.GetDirectoryName(path);
                    if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir)) Directory.CreateDirectory(dir);
                    try
                    {
                        var fi = new FileInfo(path);
                        if (fi.Exists && fi.Length > 2 * 1024 * 1024)
                        {
                            string prev = Path.Combine(dir, "local-agent-test.prev.log");
                            if (File.Exists(prev)) File.Delete(prev);
                            File.Move(path, prev);
                        }
                    }
                    catch (Exception) { }

                    File.AppendAllText(path, line, new UTF8Encoding(false));
                    bool alreadySecured;
                    lock (SecuredLogPaths) { alreadySecured = SecuredLogPaths.Contains(path); }
                    if (!alreadySecured)
                    {
                        try { TightenFileAclToCurrentUser(path); } catch (Exception) { }
                        lock (SecuredLogPaths) { SecuredLogPaths.Add(path); }
                    }
                }
            }
            catch (Exception) { /* logging must never break a connection test */ }
        }

        internal static bool OpenTestLog(out string error)
        {
            error = "";
            string path = GetTestLogPath();
            try
            {
                if (!File.Exists(path)) LogAgentTest(null, "log-init", "Created empty test log on demand.");
                string notepad = Path.Combine(Environment.SystemDirectory, "notepad.exe");
                if (File.Exists(notepad))
                {
                    Process.Start(new ProcessStartInfo { FileName = notepad, Arguments = "\"" + path + "\"", UseShellExecute = true });
                    return true;
                }
            }
            catch (Exception ex)
            {
                error = ex.Message;
                try
                {
                    Process.Start(new ProcessStartInfo { FileName = "explorer.exe", Arguments = "/select,\"" + path + "\"", UseShellExecute = true });
                    return true;
                }
                catch (Exception ex2) { error = ex.Message + "; " + ex2.Message; }
            }
            return false;
        }
    }
}
