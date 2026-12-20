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

namespace GeminiMcpDesktop
{
    internal enum LocalAgentKind
    {
        Antigravity,
        Codex,
        ClaudeCode,
        Cursor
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

    /// <summary>
    /// Detects locally installed AI Agents (Antigravity, Codex, Claude Code, Cursor),
    /// configures open-computeruse via isolated safe-mode stdio (absolute uvx path) OR
    /// local HTTP (127.0.0.1:8001/mcp + DPAPI local_http long-lived token with tightened ACL),
    /// manages Claude Code strictly through `claude mcp add/remove --scope user`,
    /// backs up and validates JSON/TOML edits with automatic rollback, syncs/cleans HTTP agents
    /// on token rotate/revoke, and probes a real MCP tool call for both transports.
    /// </summary>
    internal static class LocalAgentConnector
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
            return DetectInstalledAgents(home, localAppData, appData, Environment.GetEnvironmentVariable("PATH"));
        }

        internal static List<LocalAgentDescriptor> DetectInstalledAgents(
            string home, string localAppData, string appData, string pathEnv)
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
            if (string.IsNullOrEmpty(desc.ConfigPath) || !File.Exists(desc.ConfigPath))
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
                bool hasEntry = desc.IsToml
                    ? InspectTomlEntry(content, ServerKey, out transport)
                    : InspectJsonEntry(content, ServerKey, out transport);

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
            if (desc == null)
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
                var argsSb = new StringBuilder();
                for (int i = 0; i < StdioArgs.Length; i++)
                {
                    if (i > 0) argsSb.Append(",\n");
                    argsSb.Append("        ").Append(JsonEscapeString(StdioArgs[i]));
                }
                string entryJson = "{\n      \"command\": " + JsonEscapeString(uvxAbsolutePath) +
                    ",\n      \"args\": [\n" + argsSb.ToString() + "\n      ]\n    }";
                return UpsertJsonMcpEntry(original, ServerKey, entryJson);
            }, true);
        }

        private static LocalAgentOpResult EnableAgentHttp(
            LocalAgentDescriptor desc, string localHttpToken, string httpUrl, string backupDir)
        {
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

                string authHeader = "Bearer " + localHttpToken;
                string entryJson;
                if (desc.Kind == LocalAgentKind.Antigravity)
                {
                    entryJson = "{\n      \"serverUrl\": " + JsonEscapeString(httpUrl) +
                        ",\n      \"headers\": {\n        \"Authorization\": " + JsonEscapeString(authHeader) + "\n      }\n    }";
                }
                else if (desc.Kind == LocalAgentKind.ClaudeCode)
                {
                    entryJson = "{\n      \"type\": \"http\",\n      \"url\": " + JsonEscapeString(httpUrl) +
                        ",\n      \"headers\": {\n        \"Authorization\": " + JsonEscapeString(authHeader) + "\n      }\n    }";
                }
                else
                {
                    entryJson = "{\n      \"url\": " + JsonEscapeString(httpUrl) +
                        ",\n      \"headers\": {\n        \"Authorization\": " + JsonEscapeString(authHeader) + "\n      }\n    }";
                }
                return UpsertJsonMcpEntry(original, ServerKey, entryJson);
            }, true);
        }

        internal static LocalAgentOpResult DisableAgent(LocalAgentDescriptor desc, string backupDir)
        {
            if (desc == null)
                return new LocalAgentOpResult { Ok = false, Message = "无效的 Agent 配置项。" };

            if (desc.UsesClaudeCli)
                return RunClaudeCliRemove(desc);

            if (string.IsNullOrEmpty(desc.ConfigPath) || !File.Exists(desc.ConfigPath))
                return new LocalAgentOpResult { Ok = true, Message = "配置文件不存在，已视为未连接。" };

            return UpdateConfigFileAtomic(desc, backupDir, false, delegate(string original)
            {
                if (desc.IsToml)
                    return RemoveTomlSection(original, ServerKey);
                return RemoveJsonMcpEntry(original, ServerKey);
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

        internal static void TightenFileAclToCurrentUser(string path)
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path))
                return;
            try
            {
                var identity = WindowsIdentity.GetCurrent();
                if (identity == null || identity.User == null)
                    return;
                var sec = File.GetAccessControl(path);
                sec.SetAccessRuleProtection(true, false);
                var existing = sec.GetAccessRules(true, true, typeof(SecurityIdentifier));
                foreach (FileSystemAccessRule rule in existing)
                    sec.RemoveAccessRule(rule);
                sec.AddAccessRule(new FileSystemAccessRule(
                    identity.User, FileSystemRights.FullControl, AccessControlType.Allow));
                File.SetAccessControl(path, sec);
            }
            catch (Exception) { }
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
            if (string.IsNullOrEmpty(desc.CliPath) || !File.Exists(desc.CliPath))
                return new LocalAgentOpResult { Ok = false, Message = "未找到 Claude Code CLI（claude）；不会直接修改 ~/.claude.json。" };
            // Remove existing entry first so re-syncing after token rotation is idempotent.
            InvokeCliCommand(desc.CliPath, new string[] { "mcp", "remove", "--scope", "user", ServerKey }, "claude mcp remove");
            return InvokeCliCommand(desc.CliPath, new string[]
            {
                "mcp", "add", "--transport", "http", "--scope", "user", ServerKey, httpUrl,
                "--header", "Authorization: Bearer " + localToken
            }, "claude mcp add --transport http");
        }

        private static LocalAgentOpResult RunClaudeCliRemove(LocalAgentDescriptor desc)
        {
            if (string.IsNullOrEmpty(desc.CliPath) || !File.Exists(desc.CliPath))
                return new LocalAgentOpResult { Ok = false, Message = "未找到 Claude Code CLI（claude）；不会直接修改 ~/.claude.json。" };
            return InvokeCliCommand(desc.CliPath, new string[] { "mcp", "remove", "--scope", "user", ServerKey }, "claude mcp remove");
        }

        private static LocalAgentOpResult InvokeCliCommand(string exePath, string[] args, string label)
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
                using (var proc = Process.Start(psi))
                {
                    if (proc == null)
                        return new LocalAgentOpResult { Ok = false, Message = "无法启动 " + label + "。" };
                    string stdout = proc.StandardOutput.ReadToEnd();
                    string stderr = proc.StandardError.ReadToEnd();
                    if (!proc.WaitForExit(20000))
                    {
                        try { proc.Kill(); } catch (Exception) { }
                        return new LocalAgentOpResult { Ok = false, Message = label + " 执行超时（20 秒）。" };
                    }
                    if (proc.ExitCode != 0)
                    {
                        string detail = LastNonEmptyLine(stderr);
                        if (string.IsNullOrEmpty(detail)) detail = LastNonEmptyLine(stdout);
                        return new LocalAgentOpResult { Ok = false, Message = label + " 执行失败（退出码 " + proc.ExitCode + "）：" + detail };
                    }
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
            if (arg.IndexOf(' ') < 0 && arg.IndexOf('\t') < 0 && arg.IndexOf('"') < 0)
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

            try
            {
                if (existedBefore)
                {
                    originalBytes = File.ReadAllBytes(targetPath);
                    hadUtf8Bom = originalBytes.Length >= 3 &&
                        originalBytes[0] == 0xEF && originalBytes[1] == 0xBB && originalBytes[2] == 0xBF;
                    originalText = Encoding.UTF8.GetString(originalBytes, hadUtf8Bom ? 3 : 0, originalBytes.Length - (hadUtf8Bom ? 3 : 0));

                    string actualBackupDir = string.IsNullOrEmpty(backupDir) ? DefaultBackupDir() : backupDir;
                    Directory.CreateDirectory(actualBackupDir);
                    string stamp = DateTime.Now.ToString("yyyyMMddHHmmssfff");
                    backupPath = Path.Combine(actualBackupDir, desc.Id + "-" + stamp + ".bak");
                    File.WriteAllBytes(backupPath, originalBytes);
                }

                var beforeKeys = new HashSet<string>(StringComparer.Ordinal);
                if (!desc.IsToml && !string.IsNullOrWhiteSpace(originalText))
                {
                    var parsedBefore = ParseJsonObject(originalText);
                    if (parsedBefore.ContainsKey("mcpServers") && parsedBefore["mcpServers"] is Dictionary<string, object>)
                    {
                        foreach (string k in ((Dictionary<string, object>)parsedBefore["mcpServers"]).Keys)
                        {
                            if (!string.Equals(k, ServerKey, StringComparison.Ordinal))
                                beforeKeys.Add(k);
                        }
                    }
                }

                string updated = transform(originalText);
                LocalAgentTransport dummyTransport;
                bool presentAfter = desc.IsToml
                    ? InspectTomlEntry(updated, ServerKey, out dummyTransport)
                    : InspectJsonEntry(updated, ServerKey, out dummyTransport);

                if (presentAfter != expectPresentAfter)
                    throw new InvalidOperationException("写入校验未通过：配置条目状态不符合预期，已中止并保留原文件。");

                if (!desc.IsToml)
                {
                    var parsedAfter = ParseJsonObject(updated);
                    if (beforeKeys.Count > 0)
                    {
                        if (!parsedAfter.ContainsKey("mcpServers") || !(parsedAfter["mcpServers"] is Dictionary<string, object>))
                            throw new InvalidOperationException("写入校验未通过：原 mcpServers 节点丢失，已回滚。");
                        var afterDict = (Dictionary<string, object>)parsedAfter["mcpServers"];
                        foreach (string k in beforeKeys)
                        {
                            if (!afterDict.ContainsKey(k))
                                throw new InvalidOperationException("写入校验未通过：原有条目 '" + k + "' 丢失，已回滚。");
                        }
                    }
                }

                string parent = Path.GetDirectoryName(targetPath);
                if (!string.IsNullOrEmpty(parent))
                    Directory.CreateDirectory(parent);

                var enc = hadUtf8Bom ? new UTF8Encoding(true) : Utf8NoBom;
                byte[] updatedBytes = enc.GetBytes(updated);
                string tmpPath = targetPath + ".gcu-tmp-" + Guid.NewGuid().ToString("N").Substring(0, 8);
                try
                {
                    File.WriteAllBytes(tmpPath, updatedBytes);
                    if (File.Exists(targetPath)) File.Replace(tmpPath, targetPath, null);
                    else File.Move(tmpPath, targetPath);
                }
                finally
                {
                    if (File.Exists(tmpPath)) { try { File.Delete(tmpPath); } catch (Exception) { } }
                }

                if (tightenAcl)
                    TightenFileAclToCurrentUser(targetPath);

                return new LocalAgentOpResult { Ok = true, Message = "", BackupPath = backupPath };
            }
            catch (Exception ex)
            {
                try
                {
                    if (existedBefore && originalBytes != null)
                        File.WriteAllBytes(targetPath, originalBytes);
                }
                catch (Exception) { }
                return new LocalAgentOpResult { Ok = false, Message = ex.Message, BackupPath = backupPath };
            }
        }

        // ---------------- Real MCP connection probes (stdio & local HTTP) ----------------

        internal static Task<LocalAgentOpResult> TestConnectionAsync(
            LocalAgentDescriptor desc, LocalAgentTransport transport, string localHttpToken, string httpUrl)
        {
            return Task.Run(delegate
            {
                if (transport == LocalAgentTransport.LocalHttp)
                    return ProbeHttp(string.IsNullOrEmpty(httpUrl) ? DefaultHttpUrl : httpUrl.Trim(), localHttpToken);
                string uvxPath = ResolveUvxAbsolutePath();
                if (string.IsNullOrEmpty(uvxPath))
                    return new LocalAgentOpResult { Ok = false, Message = "未在本机找到 uvx，请先安装 uv / uvx 后再测试连接。" };
                return ProbeStdio(uvxPath, StdioArgs);
            });
        }

        internal static LocalAgentOpResult ProbeHttp(string url, string bearerToken)
        {
            if (string.IsNullOrEmpty(bearerToken))
                return new LocalAgentOpResult { Ok = false, Message = "本地作用域长期令牌不存在或已撤销，无法验证 HTTP 连接。" };
            try
            {
                string initBody = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"ocu-console-probe\",\"version\":\"3.3.0\"}}}";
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
                    if (code == 200 && callResp.IndexOf("\"result\"", StringComparison.Ordinal) >= 0 && callResp.IndexOf("\"isError\":true", StringComparison.OrdinalIgnoreCase) < 0)
                        return new LocalAgentOpResult { Ok = true, Message = "已通过本地 HTTP 真实调用 " + toolName + " 工具并验证连通。" };
                    return new LocalAgentOpResult { Ok = false, Message = "HTTP tools/list 可用，但调用 " + toolName + " 失败（HTTP " + code + "）。" };
                }
                return new LocalAgentOpResult { Ok = true, Message = "已通过本地 HTTP 握手并读取工具列表。" };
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
                proc = Process.Start(psi);
                if (proc == null)
                    return new LocalAgentOpResult { Ok = false, Message = "无法启动命令：" + command };

                var stderrBuf = new StringBuilder();
                proc.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
                {
                    if (!string.IsNullOrEmpty(e.Data) && stderrBuf.Length < 1000) stderrBuf.AppendLine(e.Data);
                };
                proc.BeginErrorReadLine();

                proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"ocu-console-probe\",\"version\":\"3.3.0\"}}}");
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
                    if (callLine != null && callLine.IndexOf("\"result\"", StringComparison.Ordinal) >= 0 && callLine.IndexOf("\"isError\":true", StringComparison.OrdinalIgnoreCase) < 0)
                        return new LocalAgentOpResult { Ok = true, Message = "已通过独立安全 stdio 实例真实调用 " + toolName + " 工具并验证连通。" };
                    string errMsg = ExtractJsonRpcErrorMessage(callLine);
                    return new LocalAgentOpResult { Ok = false, Message = "工具列表可用，但调用 " + toolName + " 失败" + (string.IsNullOrEmpty(errMsg) ? "。" : "：" + errMsg) };
                }
                return new LocalAgentOpResult { Ok = true, Message = "已通过独立安全 stdio 实例握手并读取工具列表。" };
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

        internal static bool InspectJsonEntry(string json, string key, out LocalAgentTransport transport)
        {
            transport = LocalAgentTransport.Stdio;
            if (string.IsNullOrWhiteSpace(json)) return false;
            var root = ParseJsonObject(json);
            if (!root.ContainsKey("mcpServers") || !(root["mcpServers"] is Dictionary<string, object>)) return false;
            var servers = (Dictionary<string, object>)root["mcpServers"];
            if (!servers.ContainsKey(key)) return false;
            var entry = servers[key] as Dictionary<string, object>;
            if (entry != null && (entry.ContainsKey("url") || entry.ContainsKey("serverUrl")))
                transport = LocalAgentTransport.LocalHttp;
            return true;
        }

        internal static string UpsertJsonMcpEntry(string json, string key, string entryJson)
        {
            if (string.IsNullOrWhiteSpace(json))
                return "{\n  \"mcpServers\": {\n    " + JsonEscapeString(key) + ": " + entryJson + "\n  }\n}\n";
            ParseJsonObject(json);
            string nl = json.Contains("\r\n") ? "\r\n" : "\n";
            string normalizedEntry = entryJson.Replace("\r\n", "\n").Replace("\n", nl);
            int objStart = json.IndexOf('{');
            int objEnd = FindMatchingBrace(json, objStart);
            if (objStart < 0 || objEnd < 0) throw new InvalidDataException("配置文件缺少顶层 JSON 对象括号。");

            int serversValStart, serversValEnd;
            if (TryFindObjectMemberValueSpan(json, objStart, objEnd, "mcpServers", out serversValStart, out serversValEnd))
            {
                if (json[serversValStart] != '{') throw new InvalidDataException("mcpServers 节点不是 JSON 对象，已中止写入。");
                int serversObjEnd = serversValEnd - 1;
                int existingValStart, existingValEnd, existingKeyStart, existingCommaEnd;
                if (TryFindObjectMemberSpan(json, serversValStart, serversObjEnd, key, out existingKeyStart, out existingValStart, out existingValEnd, out existingCommaEnd))
                    return json.Substring(0, existingValStart) + normalizedEntry + json.Substring(existingValEnd);
                string inner = json.Substring(serversValStart + 1, serversObjEnd - serversValStart - 1);
                if (string.IsNullOrWhiteSpace(inner))
                    return json.Substring(0, serversValStart + 1) + nl + "    " + JsonEscapeString(key) + ": " + normalizedEntry + nl + "  " + json.Substring(serversObjEnd);
                int lastNonWs = serversObjEnd - 1;
                while (lastNonWs > serversValStart && char.IsWhiteSpace(json[lastNonWs])) lastNonWs--;
                string suffix = json[lastNonWs] == ',' ? "" : ",";
                return json.Substring(0, lastNonWs + 1) + suffix + nl + "    " + JsonEscapeString(key) + ": " + normalizedEntry + nl + "  " + json.Substring(serversObjEnd);
            }
            string topInner = json.Substring(objStart + 1, objEnd - objStart - 1);
            if (string.IsNullOrWhiteSpace(topInner))
                return ("{\n  \"mcpServers\": {\n    " + JsonEscapeString(key) + ": " + normalizedEntry.Replace(nl, "\n") + "\n  }\n}\n").Replace("\n", nl);
            int topLastNonWs = objEnd - 1;
            while (topLastNonWs > objStart && char.IsWhiteSpace(json[topLastNonWs])) topLastNonWs--;
            string topComma = json[topLastNonWs] == ',' ? "" : ",";
            return json.Substring(0, topLastNonWs + 1) + topComma + nl + "  \"mcpServers\": {" + nl + "    " + JsonEscapeString(key) + ": " + normalizedEntry + nl + "  }" + nl + json.Substring(objEnd);
        }

        internal static string RemoveJsonMcpEntry(string json, string key)
        {
            if (string.IsNullOrWhiteSpace(json)) return json;
            ParseJsonObject(json);
            int objStart = json.IndexOf('{');
            int objEnd = FindMatchingBrace(json, objStart);
            if (objStart < 0 || objEnd < 0) return json;
            int serversValStart, serversValEnd;
            if (!TryFindObjectMemberValueSpan(json, objStart, objEnd, "mcpServers", out serversValStart, out serversValEnd)) return json;
            if (json[serversValStart] != '{') return json;
            int serversObjEnd = serversValEnd - 1;
            int keyStart, valStart, valEnd, memberEnd;
            if (!TryFindObjectMemberSpan(json, serversValStart, serversObjEnd, key, out keyStart, out valStart, out valEnd, out memberEnd)) return json;
            int removeStart = keyStart;
            int removeEnd = memberEnd;
            bool hadTrailingComma = memberEnd > valEnd && json.Substring(valEnd, memberEnd - valEnd).Contains(",");
            if (!hadTrailingComma)
            {
                int scan = keyStart - 1;
                while (scan > serversValStart && char.IsWhiteSpace(json[scan])) scan--;
                if (scan > serversValStart && json[scan] == ',') removeStart = scan;
            }
            else
            {
                int scan = keyStart - 1;
                while (scan > serversValStart && (json[scan] == ' ' || json[scan] == '\t')) scan--;
                if (scan > serversValStart && (json[scan] == '\n' || json[scan] == '\r')) removeStart = scan + 1;
                while (removeEnd < serversObjEnd && (json[removeEnd] == ' ' || json[removeEnd] == '\t')) removeEnd++;
                if (removeEnd < serversObjEnd && json[removeEnd] == '\r') removeEnd++;
                if (removeEnd < serversObjEnd && json[removeEnd] == '\n') removeEnd++;
            }
            string result = json.Substring(0, removeStart) + json.Substring(removeEnd);
            ParseJsonObject(result);
            return result;
        }

        private static bool TryFindObjectMemberValueSpan(string json, int objStart, int objEnd, string targetKey, out int valStart, out int valEnd)
        {
            int keyStart, memberEnd;
            return TryFindObjectMemberSpan(json, objStart, objEnd, targetKey, out keyStart, out valStart, out valEnd, out memberEnd);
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
                    keyStart = ks; valStart = vs; valEnd = ve; memberEnd = me;
                    return true;
                }
                i = me;
            }
            return false;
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
