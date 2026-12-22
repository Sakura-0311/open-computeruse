using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    internal enum LocalAgentKind
    {
        Antigravity,
        Codex,
        ClaudeCode,
        Cursor,
        OpenCode, TraeCN, Trae, QoderCN, Qoder, WorkBuddy, CodeBuddy,
        Windsurf, VSCode, Cline, RooCode, Continue, Zed, KimiCode, GeminiCli, Dsh
    }

    internal enum LocalAgentTransport
    {
        Stdio,
        LocalHttp
    }

    internal enum LocalAgentConfigState
    {
        NotConfigured,
        ConfiguredUnverified,
        Connected,
        ConfigError
    }

    internal sealed class LocalAgentDescriptor
    {
        public LocalAgentKind Kind;
        public string Id;
        public string DisplayName;
        public string DisplayLabel
        {
            get { return DisplayName; }
        }
        public string ConfigPath;
        public string TargetDescription;
        public string CliPath;
        public bool IsToml;
        public bool UsesClaudeCli;
        public LocalAgentConfigState State;
        public LocalAgentTransport DetectedTransport;
        public string Detail;
        public bool VerifiedConnected;
    }

    internal sealed class LocalAgentOpResult
    {
        public bool Ok;
        public string Message;
        public string BackupPath;
    }

    internal static partial class LocalAgentConnector
    {
        internal const string ServerKey = "open-computeruse";
        internal const string DefaultHttpUrl = "http://127.0.0.1:8001/mcp";
        internal static readonly string[] StdioArgs = new string[]
        {
            "--from", "open-computeruse", "open-computeruse", "--stdio", "--no-bridge"
        };
        private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(false);

        internal static string DefaultBackupDir()
        {
            return Path.Combine(AppPaths.GetUserDataDir(), "agent-backups");
        }

        internal static List<LocalAgentDescriptor> DetectInstalledAgents()
        {
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string appData = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
            return DetectInstalledAgents(home, localAppData, appData, Environment.GetEnvironmentVariable("PATH"),
                Environment.GetEnvironmentVariable("DSH_HOME"), Environment.GetEnvironmentVariable("KIMI_CODE_HOME"));
        }

        internal static List<LocalAgentDescriptor> DetectInstalledAgents(
            string home, string localAppData, string appData, string pathEnv, string dshHome = null, string kimiHome = null)
        {
            var result = new List<LocalAgentDescriptor>();
            if (string.IsNullOrEmpty(home))
                return result;

            string agConfig = Path.Combine(home, ".gemini", "config", "mcp_config.json");
            string agDir = Path.Combine(home, ".gemini", "antigravity");
            string agApp = string.IsNullOrEmpty(localAppData) ? "" : Path.Combine(localAppData, "Programs", "Antigravity");
            if (File.Exists(agConfig) || Directory.Exists(agDir) || (!string.IsNullOrEmpty(agApp) && Directory.Exists(agApp)))
                result.Add(InspectAgent(LocalAgentKind.Antigravity, "antigravity", "Antigravity", agConfig, agConfig, null, false, false));

            string codexConfig = Path.Combine(home, ".codex", "config.toml");
            string codexDir = Path.Combine(home, ".codex");
            if (File.Exists(codexConfig) || Directory.Exists(codexDir) || CommandExistsOnPath("codex", pathEnv))
                result.Add(InspectAgent(LocalAgentKind.Codex, "codex", "Codex", codexConfig, codexConfig, null, true, false));

            string claudeCli = FindClaudeCliPath(home, appData, pathEnv);
            if (!string.IsNullOrEmpty(claudeCli))
            {
                string claudeConfig = Path.Combine(home, ".claude.json");
                result.Add(InspectAgent(
                    LocalAgentKind.ClaudeCode, "claude-code", "Claude Code",
                    claudeConfig, "claude mcp (--scope user)", claudeCli, false, true));
            }

            string cursorConfig = Path.Combine(home, ".cursor", "mcp.json");
            string cursorDir = Path.Combine(home, ".cursor");
            string cursorApp = string.IsNullOrEmpty(localAppData) ? "" : Path.Combine(localAppData, "Programs", "cursor");
            if (File.Exists(cursorConfig) || Directory.Exists(cursorDir) || (!string.IsNullOrEmpty(cursorApp) && Directory.Exists(cursorApp)))
                result.Add(InspectAgent(LocalAgentKind.Cursor, "cursor", "Cursor", cursorConfig, cursorConfig, null, false, false));

            DetectAdditionalAgents(result, home, localAppData, appData, pathEnv, dshHome, kimiHome);
            return result;
        }

        internal static LocalAgentDescriptor InspectAgent(
            LocalAgentKind kind, string id, string displayName, string configPath,
            string targetDescription, string cliPath, bool isToml, bool usesClaudeCli)
        {
            var desc = new LocalAgentDescriptor
            {
                Kind = kind,
                Id = id,
                DisplayName = displayName,
                ConfigPath = configPath,
                TargetDescription = string.IsNullOrEmpty(targetDescription) ? configPath : targetDescription,
                CliPath = cliPath,
                IsToml = isToml,
                UsesClaudeCli = usesClaudeCli,
                State = LocalAgentConfigState.NotConfigured,
                DetectedTransport = LocalAgentTransport.Stdio,
                Detail = ""
            };
            RefreshAgentConfigState(desc);
            return desc;
        }

        internal static void RefreshAgentConfigState(LocalAgentDescriptor desc)
        {
            if (desc == null)
                return;
            if (desc.Kind == LocalAgentKind.Dsh || string.IsNullOrEmpty(desc.ConfigPath) || !File.Exists(desc.ConfigPath))
            {
                desc.State = LocalAgentConfigState.NotConfigured;
                desc.VerifiedConnected = false;
                desc.Detail = "";
                return;
            }
            try
            {
                string content = File.ReadAllText(desc.ConfigPath, Encoding.UTF8);
                LocalAgentTransport transport;
                bool hasEntry = InspectConfig(desc, content, out transport);

                if (hasEntry)
                {
                    desc.DetectedTransport = transport;
                    desc.State = desc.VerifiedConnected
                        ? LocalAgentConfigState.Connected
                        : LocalAgentConfigState.ConfiguredUnverified;
                }
                else
                {
                    desc.VerifiedConnected = false;
                    desc.State = LocalAgentConfigState.NotConfigured;
                    desc.Detail = "";
                }
            }
            catch (Exception ex)
            {
                desc.VerifiedConnected = false;
                desc.State = LocalAgentConfigState.ConfigError;
                desc.Detail = ex.Message;
            }
        }

        internal static string ResolveUvxAbsolutePath()
        {
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return ResolveUvxAbsolutePath(Environment.GetEnvironmentVariable("PATH"), home, localAppData);
        }

        internal static string ResolveUvxAbsolutePath(string pathEnv, string home, string localAppData)
        {
            string onPath = FindCommandPath("uvx", pathEnv, new string[] { ".exe", ".cmd", ".bat", "" });
            if (!string.IsNullOrEmpty(onPath))
            {
                try { return Path.GetFullPath(onPath); } catch (Exception) { return onPath; }
            }
            var candidates = new List<string>();
            if (!string.IsNullOrEmpty(home))
            {
                candidates.Add(Path.Combine(home, ".local", "bin", "uvx.exe"));
                candidates.Add(Path.Combine(home, ".cargo", "bin", "uvx.exe"));
            }
            if (!string.IsNullOrEmpty(localAppData))
                candidates.Add(Path.Combine(localAppData, "Programs", "uv", "uvx.exe"));
            for (int i = 0; i < candidates.Count; i++)
            {
                try { if (File.Exists(candidates[i])) return Path.GetFullPath(candidates[i]); }
                catch (Exception) { }
            }
            return null;
        }

        internal static string FindClaudeCliPath(string home, string appData, string pathEnv)
        {
            string onPath = FindCommandPath("claude", pathEnv, new string[] { ".exe", ".cmd", ".bat", ".ps1", "" });
            if (!string.IsNullOrEmpty(onPath))
            {
                try { return Path.GetFullPath(onPath); } catch (Exception) { return onPath; }
            }
            var candidates = new List<string>();
            if (!string.IsNullOrEmpty(home))
                candidates.Add(Path.Combine(home, ".local", "bin", "claude.exe"));
            if (!string.IsNullOrEmpty(appData))
            {
                candidates.Add(Path.Combine(appData, "npm", "claude.cmd"));
                candidates.Add(Path.Combine(appData, "npm", "claude.ps1"));
            }
            for (int i = 0; i < candidates.Count; i++)
            {
                try { if (File.Exists(candidates[i])) return Path.GetFullPath(candidates[i]); }
                catch (Exception) { }
            }
            return null;
        }

        internal static LocalAgentOpResult EnableAgent(
            LocalAgentDescriptor desc, LocalAgentTransport transport,
            string uvxAbsolutePath, string localHttpToken, string httpUrl, string backupDir)
        {
            if (desc == null || desc.Kind == LocalAgentKind.Dsh)
                return new LocalAgentOpResult { Ok = false, Message = "无效的 Agent 配置项。" };

            if (transport == LocalAgentTransport.LocalHttp)
                return EnableAgentHttp(desc, localHttpToken, string.IsNullOrEmpty(httpUrl) ? DefaultHttpUrl : httpUrl.Trim(), backupDir);

            if (string.IsNullOrEmpty(uvxAbsolutePath) || !Path.IsPathRooted(uvxAbsolutePath) || !File.Exists(uvxAbsolutePath))
            {
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = "未在本机找到 uvx，请先安装 uv / uvx（例如运行 winget install astral-sh.uv）后再开启连接；本次未修改任何配置文件。"
                };
            }

            if (desc.UsesClaudeCli)
                return RunClaudeCliAddStdio(desc, uvxAbsolutePath);

            return UpdateConfigFileAtomic(desc, backupDir, false, delegate(string original)
            {
                if (desc.IsToml)
                    return UpsertTomlStdioSection(original, ServerKey, uvxAbsolutePath, StdioArgs);
                return EditServer(desc, original, uvxAbsolutePath, null, null);
            }, true);
        }

        private static LocalAgentOpResult EnableAgentHttp(
            LocalAgentDescriptor desc, string localHttpToken, string httpUrl, string backupDir)
        {
            Uri endpoint;
            if (!Uri.TryCreate(httpUrl, UriKind.Absolute, out endpoint) || endpoint.Scheme != "http" || !endpoint.IsLoopback)
                return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.config_changed") };
            if (string.IsNullOrEmpty(localHttpToken))
            {
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = "本地作用域长期令牌不存在或已被撤销，请先在「完全访问令牌」卡片中轮换生成后再开启 HTTP 连接。"
                };
            }
            if (desc.UsesClaudeCli)
                return RunClaudeCliAddHttp(desc, httpUrl, localHttpToken);

            return UpdateConfigFileAtomic(desc, backupDir, true, delegate(string original)
            {
                if (desc.IsToml)
                    return UpsertTomlHttpSection(original, ServerKey, httpUrl, localHttpToken);

                return EditServer(desc, original, null, httpUrl, localHttpToken);
            }, true);
        }

        internal static LocalAgentOpResult DisableAgent(LocalAgentDescriptor desc, string backupDir)
        {
            if (desc == null || desc.Kind == LocalAgentKind.Dsh)
                return new LocalAgentOpResult { Ok = false, Message = "无效的 Agent 配置项。" };

            if (desc.UsesClaudeCli)
                return RunClaudeCliRemove(desc);

            if (string.IsNullOrEmpty(desc.ConfigPath) || !File.Exists(desc.ConfigPath))
                return new LocalAgentOpResult { Ok = true, Message = "配置文件不存在，已视为未连接。" };

            return UpdateConfigFileAtomic(desc, backupDir, false, delegate(string original)
            {
                if (desc.IsToml)
                    return RemoveTomlSection(original, ServerKey);
                return EditServer(desc, original, null, null, null);
            }, false);
        }

        internal static List<string> SyncHttpAgentsAfterRotation(
            List<LocalAgentDescriptor> agents, string newLocalToken, string httpUrl, string backupDir)
        {
            var results = new List<string>();
            if (agents == null || string.IsNullOrEmpty(newLocalToken))
                return results;
            foreach (var ag in agents)
            {
                RefreshAgentConfigState(ag);
                if ((ag.State == LocalAgentConfigState.ConfiguredUnverified || ag.State == LocalAgentConfigState.Connected) &&
                    ag.DetectedTransport == LocalAgentTransport.LocalHttp)
                {
                    var r = EnableAgent(ag, LocalAgentTransport.LocalHttp, null, newLocalToken, httpUrl, backupDir);
                    ag.VerifiedConnected = false;
                    RefreshAgentConfigState(ag);
                    results.Add(r.Ok ? (ag.DisplayName + ": 已同步") : (ag.DisplayName + ": 失败 (" + r.Message + ")"));
                }
            }
            return results;
        }

        internal static List<string> CleanupHttpAgentsAfterRevocation(
            List<LocalAgentDescriptor> agents, string backupDir)
        {
            var results = new List<string>();
            if (agents == null)
                return results;
            foreach (var ag in agents)
            {
                RefreshAgentConfigState(ag);
                if ((ag.State == LocalAgentConfigState.ConfiguredUnverified || ag.State == LocalAgentConfigState.Connected) &&
                    ag.DetectedTransport == LocalAgentTransport.LocalHttp)
                {
                    var r = DisableAgent(ag, backupDir);
                    ag.VerifiedConnected = false;
                    RefreshAgentConfigState(ag);
                    results.Add(r.Ok ? (ag.DisplayName + ": 已移除失效 HTTP 配置") : (ag.DisplayName + ": 移除失败 (" + r.Message + ")"));
                }
            }
            return results;
        }

        private static void TightenFileAclToCurrentUser(string path)
        {
            using (var identity = WindowsIdentity.GetCurrent())
            {
                var sec = new FileSecurity();
                sec.SetAccessRuleProtection(true, false);
                sec.AddAccessRule(new FileSystemAccessRule(identity.User, FileSystemRights.FullControl, AccessControlType.Allow));
                File.SetAccessControl(path, sec);
            }
        }

        private static void WritePrivateFile(string path, byte[] bytes)
        {
            using (File.Create(path)) { }
            TightenFileAclToCurrentUser(path);
            File.WriteAllBytes(path, bytes);
        }

        private static LocalAgentOpResult RunClaudeCliAddStdio(LocalAgentDescriptor desc, string uvxAbsolutePath)
        {
            if (string.IsNullOrEmpty(desc.CliPath) || !File.Exists(desc.CliPath))
                return new LocalAgentOpResult { Ok = false, Message = "未找到 Claude Code CLI（claude）；不会直接修改 ~/.claude.json。" };
            var args = new List<string> { "mcp", "add", "--scope", "user", ServerKey, "--", uvxAbsolutePath };
            args.AddRange(StdioArgs);
            return InvokeCliCommand(desc.CliPath, args.ToArray(), "claude mcp add");
        }

        private static LocalAgentOpResult RunClaudeCliAddHttp(LocalAgentDescriptor desc, string httpUrl, string localToken)
        {
            // Do not put bearer tokens in process arguments or remove an existing entry before a safe replacement.
            return new LocalAgentOpResult { Ok = false, Message = I18n.T("local_agent.claude_http_manual") };
        }

        private static LocalAgentOpResult RunClaudeCliRemove(LocalAgentDescriptor desc)
        {
            if (string.IsNullOrEmpty(desc.CliPath) || !File.Exists(desc.CliPath))
                return new LocalAgentOpResult { Ok = false, Message = "未找到 Claude Code CLI（claude）；不会直接修改 ~/.claude.json。" };
            return InvokeCliCommand(desc.CliPath, new string[] { "mcp", "remove", "--scope", "user", ServerKey }, "claude mcp remove");
        }

        private static void RemoveInheritedCredentials(ProcessStartInfo info)
        {
            var keys = new List<string>();
            foreach (string key in info.EnvironmentVariables.Keys)
            {
                string upper = key.ToUpperInvariant();
                if (upper.EndsWith("_API_KEY") || upper.EndsWith("_API_TOKEN") ||
                    upper == "ANTHROPIC_AUTH_TOKEN" || upper == "OPENAI_ACCESS_TOKEN" ||
                    upper == "GEMINI_MCP_LOCAL_TOKEN" || upper == "GEMINI_MCP_TOKEN" || upper == "OCU_TOKEN" ||
                    upper == "GOOGLE_APPLICATION_CREDENTIALS" ||
                    upper == "AWS_SECRET_ACCESS_KEY" || upper == "AWS_ACCESS_KEY_ID" || upper == "AWS_SESSION_TOKEN")
                    keys.Add(key);
            }
            foreach (string key in keys) info.EnvironmentVariables.Remove(key);
        }

        private static LocalAgentOpResult InvokeCliCommand(string exePath, string[] args, string label,
            string staging = null, Action<string> capture = null)
        {
            try
            {
                string fileName = exePath;
                string argLine = JoinArgs(args);
                string ext = Path.GetExtension(exePath) ?? "";
                if (string.Equals(ext, ".cmd", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(ext, ".bat", StringComparison.OrdinalIgnoreCase))
                {
                    fileName = "cmd.exe";
                    argLine = "/d /s /c \"\"" + exePath + "\" " + argLine + "\"";
                }
                else if (string.Equals(ext, ".ps1", StringComparison.OrdinalIgnoreCase))
                {
                    fileName = "powershell.exe";
                    argLine = "-NoProfile -ExecutionPolicy Bypass -File " + QuoteArg(exePath) + " " + argLine;
                }

                var psi = new ProcessStartInfo
                {
                    FileName = fileName,
                    Arguments = argLine,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                if (staging != null)
                {
                    psi.WorkingDirectory = staging;
                    foreach (string key in new[] { "USERPROFILE", "HOME", "GEMINI_CLI_HOME" })
                        psi.EnvironmentVariables[key] = staging;
                    psi.EnvironmentVariables["APPDATA"] = Path.Combine(staging, "Roaming");
                    psi.EnvironmentVariables["LOCALAPPDATA"] = Path.Combine(staging, "Local");
                    psi.EnvironmentVariables["XDG_CONFIG_HOME"] = Path.Combine(staging, ".config");
                    psi.EnvironmentVariables["QODER_HOME"] = Path.Combine(staging, ".qoder");
                    psi.EnvironmentVariables["CODEBUDDY_CONFIG_DIR"] = Path.Combine(staging, ".codebuddy");
                    foreach (string key in new[] { "OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG_DIR" })
                        psi.EnvironmentVariables.Remove(key);
                }
                RemoveInheritedCredentials(psi);
                using (var proc = Process.Start(psi))
                {
                    if (proc == null)
                        return new LocalAgentOpResult { Ok = false, Message = "无法启动 " + label + "。" };
                    var stdout = proc.StandardOutput.ReadToEndAsync();
                    proc.BeginErrorReadLine();
                    if (!proc.WaitForExit(20000))
                    {
                        try { proc.Kill(); } catch (Exception) { }
                        return new LocalAgentOpResult { Ok = false, Message = label + " 执行超时（20 秒）。" };
                    }
                    if (proc.ExitCode != 0)
                    {
                        return new LocalAgentOpResult { Ok = false, Message = label + " (exit " + proc.ExitCode + ")" };
                    }
                    if (capture != null && stdout.Wait(1000)) capture(stdout.Result);
                    return new LocalAgentOpResult { Ok = true, Message = "" };
                }
            }
            catch (Exception ex)
            {
                return new LocalAgentOpResult { Ok = false, Message = label + " 调用失败：" + ex.Message };
            }
        }

        private static string QuoteArg(string arg)
        {
            if (string.IsNullOrEmpty(arg)) return "\"\"";
            if (arg.IndexOfAny(" \t\"&|<>^()".ToCharArray()) < 0)
                return arg;
            return "\"" + arg.Replace("\"", "\\\"") + "\"";
        }

        private static string JoinArgs(string[] args)
        {
            var sb = new StringBuilder();
            for (int i = 0; i < args.Length; i++)
            {
                if (i > 0) sb.Append(' ');
                sb.Append(QuoteArg(args[i]));
            }
            return sb.ToString();
        }

        private static LocalAgentOpResult UpdateConfigFileAtomic(
            LocalAgentDescriptor desc, string backupDir, bool tightenAcl,
            Func<string, string> transform, bool expectPresentAfter)
        {
            string targetPath = desc.ConfigPath;
            bool existedBefore = File.Exists(targetPath);
            byte[] originalBytes = null;
            string originalText = "";
            string backupPath = null;
            bool hadUtf8Bom = false;
            bool replaced = false;
            FileSecurity originalAcl = null;

            try
            {
                if (existedBefore)
                {
                    originalBytes = File.ReadAllBytes(targetPath);
                    hadUtf8Bom = originalBytes.Length >= 3 &&
                        originalBytes[0] == 0xEF && originalBytes[1] == 0xBB && originalBytes[2] == 0xBF;
                    originalText = new UTF8Encoding(false, true).GetString(originalBytes, hadUtf8Bom ? 3 : 0, originalBytes.Length - (hadUtf8Bom ? 3 : 0));

                    string actualBackupDir = string.IsNullOrEmpty(backupDir) ? DefaultBackupDir() : backupDir;
                    Directory.CreateDirectory(actualBackupDir);
                    string stamp = DateTime.Now.ToString("yyyyMMddHHmmssfff");
                    backupPath = Path.Combine(actualBackupDir, desc.Id + "-" + stamp + "-" + Guid.NewGuid().ToString("N") + ".bak");
                    WritePrivateFile(backupPath, originalBytes);
                }

                string updated = transform(originalText);
                LocalAgentTransport actual;
                if (InspectConfig(desc, updated, out actual) != expectPresentAfter ||
                    (expectPresentAfter && (actual == LocalAgentTransport.LocalHttp) != tightenAcl))
                    throw new InvalidOperationException("配置校验失败，原文件未修改。");
                if (originalText == updated && !tightenAcl)
                    return new LocalAgentOpResult { Ok = true, Message = "", BackupPath = backupPath };

                string parent = Path.GetDirectoryName(targetPath);
                if (!string.IsNullOrEmpty(parent))
                    Directory.CreateDirectory(parent);

                string tmpPath = targetPath + ".gcu-tmp-" + Guid.NewGuid().ToString("N");
                try
                {
                    WritePrivateFile(tmpPath, new UTF8Encoding(hadUtf8Bom).GetPreamble());
                    File.AppendAllText(tmpPath, updated, Utf8NoBom);
                    if (existedBefore)
                    {
                        if (!System.Linq.Enumerable.SequenceEqual(originalBytes, File.ReadAllBytes(targetPath)))
                            throw new IOException(I18n.T("agent.config_changed"));
                        if (desc.Kind == LocalAgentKind.Continue && !expectPresentAfter)
                        {
                            File.Delete(targetPath);
                            return new LocalAgentOpResult { Ok = true, Message = "", BackupPath = backupPath };
                        }
                        // File.Replace inherits the destination ACL. Restrict it before any token lands.
                        if (tightenAcl)
                        {
                            originalAcl = File.GetAccessControl(targetPath);
                            TightenFileAclToCurrentUser(targetPath);
                        }
                        File.Replace(tmpPath, targetPath, null);
                    }
                    else File.Move(tmpPath, targetPath);
                    replaced = true;
                    if (File.ReadAllText(targetPath, Encoding.UTF8) != updated)
                        throw new IOException(I18n.T("agent.config_changed"));
                }
                finally
                {
                    if (File.Exists(tmpPath)) File.Delete(tmpPath);
                }
                return new LocalAgentOpResult { Ok = true, Message = "", BackupPath = backupPath };
            }
            catch (Exception ex)
            {
                try
                {
                    if (replaced && existedBefore)
                    {
                        string rollback = targetPath + ".restore-" + Guid.NewGuid().ToString("N");
                        try
                        {
                            WritePrivateFile(rollback, originalBytes);
                            File.Replace(rollback, targetPath, null);
                        }
                        finally { if (File.Exists(rollback)) File.Delete(rollback); }
                    }
                    else if (replaced) File.Delete(targetPath);
                    if (originalAcl != null) File.SetAccessControl(targetPath, originalAcl);
                }
                catch (Exception rollbackError)
                {
                    return new LocalAgentOpResult { Ok = false, Message = ex.Message + " / " + rollbackError.Message + " " + backupPath, BackupPath = backupPath };
                }
                return new LocalAgentOpResult { Ok = false, Message = ex.Message, BackupPath = backupPath };
            }
        }

        // ---------------- Real MCP connection probes (stdio & local HTTP) ----------------

        internal static Task<LocalAgentOpResult> TestConnectionAsync(
            LocalAgentDescriptor desc, LocalAgentTransport transport, string localHttpToken, string httpUrl)
        {
            return Task.Run(delegate
            {
                string url = string.IsNullOrEmpty(httpUrl) ? DefaultHttpUrl : httpUrl.Trim();
                bool http = transport == LocalAgentTransport.LocalHttp;
                string uvxPath = http ? null : ResolveUvxAbsolutePath();
                if (desc == null || desc.Kind == LocalAgentKind.Dsh || !File.Exists(desc.ConfigPath))
                    return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.config_changed") };
                try
                {
                    string content = File.ReadAllText(desc.ConfigPath, Encoding.UTF8);
                    LocalAgentTransport recorded;
                    if (!InspectConfig(desc, content, out recorded) || recorded != transport ||
                        (!desc.IsToml && !MatchesEntry(desc, content, uvxPath, http ? url : null, localHttpToken)))
                        return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.config_changed") };
                    var result = http ? ProbeHttp(url, localHttpToken) : ProbeStdio(uvxPath, StdioArgs);
                    if (result.Ok && File.ReadAllText(desc.ConfigPath, Encoding.UTF8) != content)
                        return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.config_changed") };
                    return result;
                }
                catch (Exception) { return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.config_changed") }; }
            });
        }

        private static bool MatchesEntry(LocalAgentDescriptor desc, string content, string command, string url, string token)
        {
            var actual = ReadServer(desc, content);
            if (actual == null || (actual.ContainsKey("disabled") && true.Equals(actual["disabled"])) ||
                (actual.ContainsKey("enabled") && false.Equals(actual["enabled"]))) return false;
            var serializer = new JavaScriptSerializer();
            foreach (var pair in Entry(desc.Kind, command, url, token))
            {
                if (!actual.ContainsKey(pair.Key) || serializer.Serialize(actual[pair.Key]) != serializer.Serialize(pair.Value))
                    return false;
            }
            return true;
        }

        internal static bool ValidStatusReply(string response)
        {
            if (string.IsNullOrWhiteSpace(response)) return false;
            if (response.TrimStart().StartsWith("{")) return ValidStatusObject(response);
            foreach (string line in response.Split('\n'))
                if (line.StartsWith("data:", StringComparison.Ordinal) && ValidStatusObject(line.Substring(5))) return true;
            return false;
        }

        private static bool ValidStatusObject(string json)
        {
            try
            {
                var rpc = ParseJsonObject(json);
                if (rpc.ContainsKey("error") || !rpc.ContainsKey("id") || !object.Equals(rpc["id"], 3)) return false;
                var result = Child(rpc, "result");
                return result != null && result.ContainsKey("content") &&
                    (!result.ContainsKey("isError") || object.Equals(result["isError"], false));
            }
            catch (Exception) { return false; }
        }

        internal static LocalAgentOpResult ProbeHttp(string url, string bearerToken)
        {
            if (string.IsNullOrEmpty(bearerToken))
                return new LocalAgentOpResult { Ok = false, Message = "本地作用域长期令牌不存在或已撤销，无法验证 HTTP 连接。" };
            try
            {
                string initBody = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"ocu-console-probe\",\"version\":\"3.8.0\"}}}";
                int code;
                string sessionId;
                string initResp = PostJsonRpc(url, initBody, bearerToken, null, out code, out sessionId);
                if (code == 401 || code == 403)
                    return new LocalAgentOpResult { Ok = false, Message = "HTTP 鉴权被拒绝（HTTP " + code + "），请确认本地令牌未撤销且已同步最新配置。" };
                if (code < 200 || code >= 300 || initResp.IndexOf("\"result\"", StringComparison.Ordinal) < 0)
                    return new LocalAgentOpResult { Ok = false, Message = "HTTP initialize 失败（HTTP " + code + "）。" };

                PostJsonRpc(url, "{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}", bearerToken, sessionId, out code, out sessionId);
                string listResp = PostJsonRpc(url, "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\",\"params\":{}}", bearerToken, sessionId, out code, out sessionId);
                if (code != 200 || listResp.IndexOf("\"result\"", StringComparison.Ordinal) < 0)
                    return new LocalAgentOpResult { Ok = false, Message = "HTTP initialize 成功，但 tools/list 返回异常（HTTP " + code + "）。" };

                string toolName = listResp.IndexOf("\"get_status\"", StringComparison.Ordinal) >= 0 ? "get_status" : null;
                if (!string.IsNullOrEmpty(toolName))
                {
                    string callResp = PostJsonRpc(url, "{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"" + toolName + "\",\"arguments\":{}}}", bearerToken, sessionId, out code, out sessionId);
                    if (code == 200 && ValidStatusReply(callResp))
                        return new LocalAgentOpResult { Ok = true, Message = "已通过本地 HTTP 真实调用 " + toolName + " 工具并验证连通。" };
                    return new LocalAgentOpResult { Ok = false, Message = "HTTP tools/list 可用，但调用 " + toolName + " 失败（HTTP " + code + "）。" };
                }
                return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.no_status") };
            }
            catch (WebException ex)
            {
                var resp = ex.Response as HttpWebResponse;
                if (resp != null)
                {
                    int c = (int)resp.StatusCode;
                    resp.Close();
                    return new LocalAgentOpResult { Ok = false, Message = "HTTP 请求失败（HTTP " + c + "）。" };
                }
                return new LocalAgentOpResult { Ok = false, Message = "无法连接 " + url + "：" + ex.Message + "。请确认本地完全访问服务已启动。" };
            }
            catch (Exception ex)
            {
                return new LocalAgentOpResult { Ok = false, Message = "HTTP 探测失败：" + ex.Message };
            }
        }

        private static string PostJsonRpc(string url, string body, string bearerToken, string sessionId, out int statusCode, out string outSessionId)
        {
            var req = (HttpWebRequest)WebRequest.Create(url);
            req.Method = "POST";
            req.AllowAutoRedirect = false;
            req.ContentType = "application/json";
            req.Accept = "application/json, text/event-stream";
            req.Headers["Authorization"] = "Bearer " + bearerToken;
            req.Timeout = 8000;
            req.ReadWriteTimeout = 8000;
            if (!string.IsNullOrEmpty(sessionId))
                req.Headers["Mcp-Session-Id"] = sessionId;
            byte[] data = Utf8NoBom.GetBytes(body);
            req.ContentLength = data.Length;
            using (var s = req.GetRequestStream()) s.Write(data, 0, data.Length);
            using (var resp = (HttpWebResponse)req.GetResponse())
            using (var r = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
            {
                statusCode = (int)resp.StatusCode;
                outSessionId = resp.Headers["Mcp-Session-Id"] ?? sessionId;
                return r.ReadToEnd();
            }
        }

        internal static LocalAgentOpResult ProbeStdio(string command, string[] args)
        {
            if (string.IsNullOrEmpty(command))
                return new LocalAgentOpResult { Ok = false, Message = "未在本机找到 uvx，请先安装 uv / uvx 后再试。" };

            Process proc = null;
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = command,
                    Arguments = JoinArgs(args),
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardInput = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                RemoveInheritedCredentials(psi);
                proc = Process.Start(psi);
                if (proc == null)
                    return new LocalAgentOpResult { Ok = false, Message = "无法启动命令：" + command };

                var stderrBuf = new StringBuilder();
                proc.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
                {
                    if (!string.IsNullOrEmpty(e.Data) && stderrBuf.Length < 1000) stderrBuf.AppendLine(e.Data);
                };
                proc.BeginErrorReadLine();

                proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"ocu-console-probe\",\"version\":\"3.8.0\"}}}");
                proc.StandardInput.Flush();
                string initLine = ReadLineWithTimeout(proc.StandardOutput, 30000);
                if (initLine == null || initLine.IndexOf("\"result\"", StringComparison.Ordinal) < 0)
                {
                    var rpcErr = ExtractJsonRpcErrorMessage(initLine);
                    if (!string.IsNullOrEmpty(rpcErr))
                        return new LocalAgentOpResult { Ok = false, Message = "stdio 返回错误：" + rpcErr };
                    string err = LastNonEmptyLine(stderrBuf.ToString());
                    return new LocalAgentOpResult { Ok = false, Message = "stdio 握手失败：" + (string.IsNullOrEmpty(err) ? "未在 30 秒内收到 initialize 响应。" : err) };
                }

                proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}");
                proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\",\"params\":{}}");
                proc.StandardInput.Flush();
                string toolsLine = ReadLineForIdWithTimeout(proc.StandardOutput, 2, 15000);
                if (toolsLine == null || toolsLine.IndexOf("\"result\"", StringComparison.Ordinal) < 0)
                    return new LocalAgentOpResult { Ok = false, Message = "stdio 握手成功，但工具列表调用失败或超时。" };

                string toolName = toolsLine.IndexOf("\"get_status\"", StringComparison.Ordinal) >= 0 ? "get_status" : null;
                if (!string.IsNullOrEmpty(toolName))
                {
                    proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"" + toolName + "\",\"arguments\":{}}}");
                    proc.StandardInput.Flush();
                    string callLine = ReadLineForIdWithTimeout(proc.StandardOutput, 3, 15000);
                    if (ValidStatusReply(callLine))
                        return new LocalAgentOpResult { Ok = true, Message = "已通过独立安全 stdio 实例真实调用 " + toolName + " 工具并验证连通。" };
                    string errMsg = ExtractJsonRpcErrorMessage(callLine);
                    return new LocalAgentOpResult { Ok = false, Message = "工具列表可用，但调用 " + toolName + " 失败" + (string.IsNullOrEmpty(errMsg) ? "。" : "：" + errMsg) };
                }
                return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.no_status") };
            }
            catch (System.ComponentModel.Win32Exception)
            {
                return new LocalAgentOpResult { Ok = false, Message = "未找到命令 '" + command + "'，请先安装 uv / uvx 后再试。" };
            }
            catch (Exception ex)
            {
                return new LocalAgentOpResult { Ok = false, Message = "stdio 探测失败：" + ex.Message };
            }
            finally
            {
                if (proc != null)
                {
                    try { if (!proc.HasExited) proc.Kill(); } catch (Exception) { }
                    try { proc.Dispose(); } catch (Exception) { }
                }
            }
        }

        private static string ExtractJsonRpcErrorMessage(string jsonLine)
        {
            if (string.IsNullOrEmpty(jsonLine)) return null;
            try
            {
                var dict = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(jsonLine);
                if (dict != null && dict.ContainsKey("error") && dict["error"] is Dictionary<string, object>)
                {
                    var errObj = (Dictionary<string, object>)dict["error"];
                    if (errObj.ContainsKey("message") && errObj["message"] != null) return errObj["message"].ToString();
                }
            }
            catch (Exception) { }
            return null;
        }

        private static string LastNonEmptyLine(string text)
        {
            string[] lines = (text ?? "").Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
            for (int i = lines.Length - 1; i >= 0; i--)
            {
                string t = lines[i].Trim();
                if (t.Length > 0) return t;
            }
            return "";
        }

        private static string ReadLineWithTimeout(StreamReader reader, int timeoutMs)
        {
            var task = reader.ReadLineAsync();
            if (!task.Wait(timeoutMs)) return null;
            return task.Result;
        }

        private static string ReadLineForIdWithTimeout(StreamReader reader, int expectedId, int timeoutMs)
        {
            string idNeedle = "\"id\":" + expectedId;
            string idNeedleSpaced = "\"id\": " + expectedId;
            var sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < timeoutMs)
            {
                string line = ReadLineWithTimeout(reader, Math.Max(100, timeoutMs - (int)sw.ElapsedMilliseconds));
                if (line == null) return null;
                if (line.IndexOf(idNeedle, StringComparison.Ordinal) >= 0 || line.IndexOf(idNeedleSpaced, StringComparison.Ordinal) >= 0)
                    return line;
            }
            return null;
        }

        // ---------------- Surgical JSON editor ----------------

        private static Dictionary<string, object> ParseJsonObject(string json)
        {
            var obj = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json);
            if (obj == null) throw new InvalidDataException("配置文件不是有效的 JSON 对象。");
            return obj;
        }

        private static bool TryFindObjectMemberSpan(string json, int objStart, int objEnd, string targetKey, out int keyStart, out int valStart, out int valEnd, out int memberEnd)
        {
            keyStart = valStart = valEnd = memberEnd = -1;
            int i = objStart + 1;
            while (i < objEnd)
            {
                i = SkipWs(json, i, objEnd);
                if (i >= objEnd) break;
                if (json[i] == ',') { i++; continue; }
                if (json[i] != '"') break;
                int ks = i, ke;
                string k = ReadJsonString(json, i, objEnd, out ke);
                i = SkipWs(json, ke, objEnd);
                if (i >= objEnd || json[i] != ':') break;
                i = SkipWs(json, i + 1, objEnd);
                int vs = i, ve = SkipJsonValue(json, i, objEnd);
                int me = SkipWs(json, ve, objEnd);
                if (me < objEnd && json[me] == ',') me++;
                if (string.Equals(k, targetKey, StringComparison.Ordinal))
                {
                    if (keyStart >= 0) throw new InvalidDataException("配置中有重复的键：" + targetKey);
                    keyStart = ks; valStart = vs; valEnd = ve; memberEnd = me;
                }
                i = me;
            }
            return keyStart >= 0;
        }

        private static int SkipWs(string s, int i, int end) { while (i < end && char.IsWhiteSpace(s[i])) i++; return i; }

        private static string ReadJsonString(string s, int start, int end, out int nextIndex)
        {
            var sb = new StringBuilder();
            int i = start + 1;
            while (i < end)
            {
                char c = s[i++];
                if (c == '\\' && i < end)
                {
                    char esc = s[i++];
                    if (esc == '"' || esc == '\\' || esc == '/') sb.Append(esc);
                    else if (esc == 'u') { sb.Append((char)Convert.ToInt32(s.Substring(i, 4), 16)); i += 4; }
                    else if (esc == 'n') sb.Append('\n');
                    else if (esc == 'r') sb.Append('\r');
                    else if (esc == 't') sb.Append('\t');
                    else sb.Append(esc);
                }
                else if (c == '"') { nextIndex = i; return sb.ToString(); }
                else sb.Append(c);
            }
            throw new InvalidDataException("JSON 字符串未闭合。");
        }

        private static int FindMatchingBrace(string s, int openPos)
        {
            if (openPos < 0 || openPos >= s.Length) return -1;
            char open = s[openPos], close = open == '{' ? '}' : ']';
            int depth = 0; bool inStr = false;
            for (int i = openPos; i < s.Length; i++)
            {
                char c = s[i];
                if (inStr) { if (c == '\\') { i++; continue; } if (c == '"') inStr = false; }
                else { if (c == '"') inStr = true; else if (c == open) depth++; else if (c == close) { depth--; if (depth == 0) return i; } }
            }
            return -1;
        }

        private static int SkipJsonValue(string s, int start, int end)
        {
            if (start >= end) return start;
            char c = s[start];
            if (c == '{' || c == '[') { int close = FindMatchingBrace(s, start); if (close < 0) throw new InvalidDataException("JSON 括号不匹配。"); return close + 1; }
            if (c == '"') { int next; ReadJsonString(s, start, end, out next); return next; }
            int i = start;
            while (i < end && s[i] != ',' && s[i] != '}' && s[i] != ']' && !char.IsWhiteSpace(s[i])) i++;
            return i;
        }

        private static string JsonEscapeString(string value) { return new JavaScriptSerializer().Serialize(value ?? ""); }

        // ---------------- Surgical TOML editor ----------------

        private static readonly Regex TomlHeaderRe = new Regex(@"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$", RegexOptions.Compiled);

        private static bool IsTargetTomlHeader(string line, string serverKey)
        {
            var m = TomlHeaderRe.Match(line);
            if (!m.Success) return false;
            string inner = m.Groups[1].Value.Trim();
            return string.Equals(inner, "mcp_servers." + serverKey, StringComparison.Ordinal) ||
                   string.Equals(inner, "mcp_servers.\"" + serverKey + "\"", StringComparison.Ordinal) ||
                   string.Equals(inner, "mcp_servers.'" + serverKey + "'", StringComparison.Ordinal);
        }

        internal static bool InspectTomlEntry(string toml, string serverKey, out LocalAgentTransport transport)
        {
            transport = LocalAgentTransport.Stdio;
            if (string.IsNullOrWhiteSpace(toml)) return false;
            string[] lines = toml.Replace("\r\n", "\n").Split('\n');
            bool inSection = false;
            for (int i = 0; i < lines.Length; i++)
            {
                if (TomlHeaderRe.IsMatch(lines[i]))
                {
                    if (IsTargetTomlHeader(lines[i], serverKey)) { inSection = true; continue; }
                    if (inSection) return true;
                }
                else if (inSection && Regex.IsMatch(lines[i], @"^\s*url\s*="))
                {
                    transport = LocalAgentTransport.LocalHttp;
                }
            }
            return inSection;
        }

        internal static string UpsertTomlStdioSection(string toml, string serverKey, string command, string[] args)
        {
            var argsSb = new StringBuilder("[");
            for (int i = 0; i < args.Length; i++) { if (i > 0) argsSb.Append(", "); argsSb.Append(TomlString(args[i])); }
            argsSb.Append("]");
            string section = "[mcp_servers." + serverKey + "]\ncommand = " + TomlString(command) + "\nargs = " + argsSb.ToString() + "\n";
            return ReplaceOrAppendTomlSection(toml, serverKey, section);
        }

        internal static string UpsertTomlHttpSection(string toml, string serverKey, string url, string localToken)
        {
            string section = "[mcp_servers." + serverKey + "]\nurl = " + TomlString(url) +
                "\nhttp_headers = { Authorization = " + TomlString("Bearer " + localToken) + " }\n";
            return ReplaceOrAppendTomlSection(toml, serverKey, section);
        }

        internal static string RemoveTomlSection(string toml, string serverKey)
        {
            if (string.IsNullOrEmpty(toml)) return toml;
            string nl = toml.Contains("\r\n") ? "\r\n" : "\n";
            bool hadTrailingNewline = toml.EndsWith("\n", StringComparison.Ordinal);
            string[] lines = toml.Replace("\r\n", "\n").Split('\n');
            var kept = new List<string>();
            bool skipping = false;
            for (int i = 0; i < lines.Length; i++)
            {
                if (TomlHeaderRe.IsMatch(lines[i]))
                {
                    if (IsTargetTomlHeader(lines[i], serverKey))
                    {
                        skipping = true;
                        if (kept.Count > 0 && kept[kept.Count - 1].Trim().Length == 0) kept.RemoveAt(kept.Count - 1);
                        continue;
                    }
                    skipping = false;
                }
                if (!skipping) kept.Add(lines[i]);
            }
            string joined = string.Join(nl, kept.ToArray());
            if (hadTrailingNewline && !joined.EndsWith("\n", StringComparison.Ordinal) && joined.Length > 0) joined += nl;
            return joined;
        }

        private static string ReplaceOrAppendTomlSection(string toml, string serverKey, string newSectionLf)
        {
            string nl = (!string.IsNullOrEmpty(toml) && toml.Contains("\r\n")) ? "\r\n" : "\n";
            string baseText = RemoveTomlSection(toml ?? "", serverKey);
            if (!string.IsNullOrEmpty(baseText))
            {
                if (!baseText.EndsWith(nl, StringComparison.Ordinal)) baseText += nl;
                if (!baseText.EndsWith(nl + nl, StringComparison.Ordinal)) baseText += nl;
            }
            return baseText + newSectionLf.Replace("\n", nl);
        }

        private static string TomlString(string value)
        {
            return "\"" + (value ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
        }

        private static bool CommandExistsOnPath(string name, string pathEnv)
        {
            return !string.IsNullOrEmpty(FindCommandPath(name, pathEnv, new string[] { "", ".exe", ".cmd", ".bat", ".ps1" }));
        }

        private static string FindCommandPath(string name, string pathEnv, string[] exts)
        {
            if (string.IsNullOrEmpty(pathEnv)) return null;
            string[] dirs = pathEnv.Split(new char[] { ';' }, StringSplitOptions.RemoveEmptyEntries);
            for (int i = 0; i < dirs.Length; i++)
            {
                string dir = dirs[i].Trim();
                if (dir.Length == 0) continue;
                for (int j = 0; j < exts.Length; j++)
                {
                    try { string candidate = Path.Combine(dir, name + exts[j]); if (File.Exists(candidate)) return candidate; }
                    catch (Exception) { }
                }
            }
            return null;
        }
    }
}
