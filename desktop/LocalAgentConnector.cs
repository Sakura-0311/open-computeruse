using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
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
    /// configures open-computeruse over isolated safe-mode stdio using the absolute uvx path,
    /// manages Claude Code strictly through `claude mcp add/remove --scope user`,
    /// backs up and validates JSON/TOML edits with automatic rollback, and probes a real MCP tool.
    /// </summary>
    internal static class LocalAgentConnector
    {
        internal const string ServerKey = "open-computeruse";
        internal static readonly string[] StdioArgs = new string[]
        {
            "--from", "open-computeruse", "open-computeruse", "--stdio", "--no-bridge"
        };
        private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(false);

        internal static string DefaultBackupDir()
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (string.IsNullOrEmpty(localAppData))
                localAppData = Path.GetTempPath();
            return Path.Combine(localAppData, "GeminiComputerUseMCP", "agent-backups");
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

            // Antigravity: ~/.gemini/config/mcp_config.json
            string agConfig = Path.Combine(home, ".gemini", "config", "mcp_config.json");
            string agDir = Path.Combine(home, ".gemini", "antigravity");
            string agApp = string.IsNullOrEmpty(localAppData) ? "" : Path.Combine(localAppData, "Programs", "Antigravity");
            if (File.Exists(agConfig) || Directory.Exists(agDir) || (!string.IsNullOrEmpty(agApp) && Directory.Exists(agApp)))
            {
                result.Add(InspectAgent(LocalAgentKind.Antigravity, "antigravity", "Antigravity", agConfig, agConfig, null, false, false));
            }

            // Codex: ~/.codex/config.toml
            string codexConfig = Path.Combine(home, ".codex", "config.toml");
            string codexDir = Path.Combine(home, ".codex");
            if (File.Exists(codexConfig) || Directory.Exists(codexDir) || CommandExistsOnPath("codex", pathEnv))
            {
                result.Add(InspectAgent(LocalAgentKind.Codex, "codex", "Codex", codexConfig, codexConfig, null, true, false));
            }

            // Claude Code: strictly managed via `claude mcp add/remove --scope user` (never edit ~/.claude.json directly)
            string claudeCli = FindClaudeCliPath(home, appData, pathEnv);
            if (!string.IsNullOrEmpty(claudeCli))
            {
                string claudeConfig = Path.Combine(home, ".claude.json");
                result.Add(InspectAgent(
                    LocalAgentKind.ClaudeCode,
                    "claude-code",
                    "Claude Code",
                    claudeConfig,
                    "claude mcp (--scope user)",
                    claudeCli,
                    false,
                    true));
            }

            // Cursor: ~/.cursor/mcp.json
            string cursorConfig = Path.Combine(home, ".cursor", "mcp.json");
            string cursorDir = Path.Combine(home, ".cursor");
            string cursorApp = string.IsNullOrEmpty(localAppData) ? "" : Path.Combine(localAppData, "Programs", "cursor");
            if (File.Exists(cursorConfig) || Directory.Exists(cursorDir) || (!string.IsNullOrEmpty(cursorApp) && Directory.Exists(cursorApp)))
            {
                result.Add(InspectAgent(LocalAgentKind.Cursor, "cursor", "Cursor", cursorConfig, cursorConfig, null, false, false));
            }

            return result;
        }

        internal static LocalAgentDescriptor InspectAgent(
            LocalAgentKind kind,
            string id,
            string displayName,
            string configPath,
            string targetDescription,
            string cliPath,
            bool isToml,
            bool usesClaudeCli)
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
                bool hasEntry = desc.IsToml
                    ? InspectTomlEntry(content, ServerKey)
                    : InspectJsonEntry(content, ServerKey);

                if (hasEntry)
                {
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
            {
                candidates.Add(Path.Combine(localAppData, "Programs", "uv", "uvx.exe"));
            }
            for (int i = 0; i < candidates.Count; i++)
            {
                try
                {
                    if (File.Exists(candidates[i]))
                        return Path.GetFullPath(candidates[i]);
                }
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
                try
                {
                    if (File.Exists(candidates[i]))
                        return Path.GetFullPath(candidates[i]);
                }
                catch (Exception) { }
            }
            return null;
        }

        internal static LocalAgentOpResult EnableAgent(LocalAgentDescriptor desc, string backupDir)
        {
            return EnableAgent(desc, ResolveUvxAbsolutePath(), backupDir);
        }

        internal static LocalAgentOpResult EnableAgent(LocalAgentDescriptor desc, string uvxAbsolutePath, string backupDir)
        {
            if (desc == null)
                return new LocalAgentOpResult { Ok = false, Message = "无效的 Agent 配置项。" };

            if (string.IsNullOrEmpty(uvxAbsolutePath) || !Path.IsPathRooted(uvxAbsolutePath) || !File.Exists(uvxAbsolutePath))
            {
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = "未在本机找到 uvx，请先安装 uv / uvx（例如运行 winget install astral-sh.uv）后再开启连接；本次未修改任何配置文件。"
                };
            }

            if (desc.UsesClaudeCli)
                return RunClaudeCliAdd(desc, uvxAbsolutePath);

            return UpdateConfigFileAtomic(desc, backupDir, delegate(string original)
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

        internal static LocalAgentOpResult DisableAgent(LocalAgentDescriptor desc, string backupDir)
        {
            if (desc == null)
                return new LocalAgentOpResult { Ok = false, Message = "无效的 Agent 配置项。" };

            if (desc.UsesClaudeCli)
                return RunClaudeCliRemove(desc);

            if (string.IsNullOrEmpty(desc.ConfigPath) || !File.Exists(desc.ConfigPath))
                return new LocalAgentOpResult { Ok = true, Message = "配置文件不存在，已视为未连接。" };

            return UpdateConfigFileAtomic(desc, backupDir, delegate(string original)
            {
                if (desc.IsToml)
                    return RemoveTomlSection(original, ServerKey);
                return RemoveJsonMcpEntry(original, ServerKey);
            }, false);
        }

        private static LocalAgentOpResult RunClaudeCliAdd(LocalAgentDescriptor desc, string uvxAbsolutePath)
        {
            if (string.IsNullOrEmpty(desc.CliPath) || !File.Exists(desc.CliPath))
            {
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = "未找到 Claude Code CLI（claude），无法执行 claude mcp add；不会直接修改 ~/.claude.json。"
                };
            }
            var args = new List<string> { "mcp", "add", "--scope", "user", ServerKey, "--", uvxAbsolutePath };
            args.AddRange(StdioArgs);
            return InvokeCliCommand(desc.CliPath, args.ToArray(), "claude mcp add");
        }

        private static LocalAgentOpResult RunClaudeCliRemove(LocalAgentDescriptor desc)
        {
            if (string.IsNullOrEmpty(desc.CliPath) || !File.Exists(desc.CliPath))
            {
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = "未找到 Claude Code CLI（claude），无法执行 claude mcp remove；不会直接修改 ~/.claude.json。"
                };
            }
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
                        if (string.IsNullOrEmpty(detail))
                            detail = LastNonEmptyLine(stdout);
                        return new LocalAgentOpResult
                        {
                            Ok = false,
                            Message = label + " 执行失败（退出码 " + proc.ExitCode + "）：" + detail
                        };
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
            LocalAgentDescriptor desc,
            string backupDir,
            Func<string, string> transform,
            bool expectPresentAfter)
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

                // Snapshot existing entry names to guarantee zero unrelated deletions.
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

                // Validate updated content before replacing target file.
                bool presentAfter = desc.IsToml
                    ? InspectTomlEntry(updated, ServerKey)
                    : InspectJsonEntry(updated, ServerKey);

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
                    if (File.Exists(targetPath))
                        File.Replace(tmpPath, targetPath, null);
                    else
                        File.Move(tmpPath, targetPath);
                }
                finally
                {
                    if (File.Exists(tmpPath))
                    {
                        try { File.Delete(tmpPath); } catch (Exception) { }
                    }
                }

                return new LocalAgentOpResult
                {
                    Ok = true,
                    Message = "",
                    BackupPath = backupPath
                };
            }
            catch (Exception ex)
            {
                try
                {
                    if (existedBefore && originalBytes != null)
                        File.WriteAllBytes(targetPath, originalBytes);
                }
                catch (Exception) { }

                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = ex.Message,
                    BackupPath = backupPath
                };
            }
        }

        // ---------------- Real MCP stdio connection probe ----------------

        internal static Task<LocalAgentOpResult> TestConnectionAsync(LocalAgentDescriptor desc)
        {
            return Task.Run(delegate
            {
                string uvxPath = ResolveUvxAbsolutePath();
                if (string.IsNullOrEmpty(uvxPath))
                {
                    return new LocalAgentOpResult
                    {
                        Ok = false,
                        Message = "未在本机找到 uvx，请先安装 uv / uvx 后再测试连接。"
                    };
                }
                return ProbeStdio(uvxPath, StdioArgs);
            });
        }

        internal static LocalAgentOpResult ProbeStdio(string command, string[] args)
        {
            if (string.IsNullOrEmpty(command))
            {
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = "未在本机找到 uvx，请先安装 uv / uvx 后再试。"
                };
            }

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
                    if (!string.IsNullOrEmpty(e.Data) && stderrBuf.Length < 1000)
                        stderrBuf.AppendLine(e.Data);
                };
                proc.BeginErrorReadLine();

                string initMsg = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"ocu-console-probe\",\"version\":\"3.2.0\"}}}";
                proc.StandardInput.WriteLine(initMsg);
                proc.StandardInput.Flush();

                string initLine = ReadLineWithTimeout(proc.StandardOutput, 30000);
                if (initLine == null || initLine.IndexOf("\"result\"", StringComparison.Ordinal) < 0)
                {
                    if (!string.IsNullOrEmpty(initLine) && initLine.IndexOf("\"error\"", StringComparison.Ordinal) >= 0)
                    {
                        var rpcErr = ExtractJsonRpcErrorMessage(initLine);
                        if (!string.IsNullOrEmpty(rpcErr))
                            return new LocalAgentOpResult { Ok = false, Message = "stdio 返回错误：" + rpcErr };
                    }
                    string err = stderrBuf.ToString().Trim();
                    string detail = string.IsNullOrEmpty(err)
                        ? "未在 30 秒内收到 initialize 响应。"
                        : LastNonEmptyLine(err);
                    return new LocalAgentOpResult { Ok = false, Message = "stdio 握手失败：" + detail };
                }

                proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}");
                proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\",\"params\":{}}");
                proc.StandardInput.Flush();

                string toolsLine = ReadLineForIdWithTimeout(proc.StandardOutput, 2, 15000);
                if (toolsLine == null || toolsLine.IndexOf("\"result\"", StringComparison.Ordinal) < 0)
                {
                    return new LocalAgentOpResult { Ok = false, Message = "stdio 握手成功，但工具列表调用失败或超时。" };
                }

                // Call a real read-only tool (`get_status`) to verify end-to-end execution.
                string toolName = toolsLine.IndexOf("\"get_status\"", StringComparison.Ordinal) >= 0
                    ? "get_status"
                    : (toolsLine.IndexOf("\"status\"", StringComparison.Ordinal) >= 0 ? "status" : null);
                if (!string.IsNullOrEmpty(toolName))
                {
                    proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"" + toolName + "\",\"arguments\":{}}}");
                    proc.StandardInput.Flush();
                    string callLine = ReadLineForIdWithTimeout(proc.StandardOutput, 3, 15000);
                    if (callLine != null && callLine.IndexOf("\"result\"", StringComparison.Ordinal) >= 0 &&
                        callLine.IndexOf("\"isError\":true", StringComparison.OrdinalIgnoreCase) < 0)
                    {
                        return new LocalAgentOpResult { Ok = true, Message = "已通过独立安全 stdio 实例真实调用 " + toolName + " 工具并验证连通。" };
                    }
                    string errMsg = ExtractJsonRpcErrorMessage(callLine);
                    return new LocalAgentOpResult
                    {
                        Ok = false,
                        Message = "工具列表可用，但调用 " + toolName + " 失败" + (string.IsNullOrEmpty(errMsg) ? "。" : "：" + errMsg)
                    };
                }

                return new LocalAgentOpResult { Ok = true, Message = "已通过独立安全 stdio 实例握手并读取工具列表。" };
            }
            catch (System.ComponentModel.Win32Exception)
            {
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = "未找到命令 '" + command + "'，请先安装 uv / uvx 后再试。"
                };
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
            if (string.IsNullOrEmpty(jsonLine))
                return null;
            try
            {
                var serializer = new JavaScriptSerializer();
                var dict = serializer.Deserialize<Dictionary<string, object>>(jsonLine);
                if (dict != null && dict.ContainsKey("error") && dict["error"] is Dictionary<string, object>)
                {
                    var errObj = (Dictionary<string, object>)dict["error"];
                    if (errObj.ContainsKey("message") && errObj["message"] != null)
                        return errObj["message"].ToString();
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
                if (t.Length > 0)
                    return t;
            }
            return "";
        }

        private static string ReadLineWithTimeout(StreamReader reader, int timeoutMs)
        {
            var task = reader.ReadLineAsync();
            if (!task.Wait(timeoutMs))
                return null;
            return task.Result;
        }

        private static string ReadLineForIdWithTimeout(StreamReader reader, int expectedId, int timeoutMs)
        {
            string idNeedle = "\"id\":" + expectedId;
            string idNeedleSpaced = "\"id\": " + expectedId;
            var sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < timeoutMs)
            {
                int remaining = Math.Max(100, timeoutMs - (int)sw.ElapsedMilliseconds);
                string line = ReadLineWithTimeout(reader, remaining);
                if (line == null)
                    return null;
                if (line.IndexOf(idNeedle, StringComparison.Ordinal) >= 0 ||
                    line.IndexOf(idNeedleSpaced, StringComparison.Ordinal) >= 0)
                    return line;
            }
            return null;
        }

        // ---------------- Surgical JSON editor (preserves existing keys & formatting) ----------------

        private static Dictionary<string, object> ParseJsonObject(string json)
        {
            var serializer = new JavaScriptSerializer();
            var obj = serializer.Deserialize<Dictionary<string, object>>(json);
            if (obj == null)
                throw new InvalidDataException("配置文件不是有效的 JSON 对象。");
            return obj;
        }

        internal static bool InspectJsonEntry(string json, string key)
        {
            if (string.IsNullOrWhiteSpace(json))
                return false;
            var root = ParseJsonObject(json);
            if (!root.ContainsKey("mcpServers") || !(root["mcpServers"] is Dictionary<string, object>))
                return false;
            var servers = (Dictionary<string, object>)root["mcpServers"];
            return servers.ContainsKey(key);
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
            if (objStart < 0 || objEnd < 0)
                throw new InvalidDataException("配置文件缺少顶层 JSON 对象括号。");

            int serversValStart, serversValEnd;
            if (TryFindObjectMemberValueSpan(json, objStart, objEnd, "mcpServers", out serversValStart, out serversValEnd))
            {
                if (json[serversValStart] != '{')
                    throw new InvalidDataException("mcpServers 节点不是 JSON 对象，已中止写入。");
                int serversObjEnd = serversValEnd - 1;

                int existingValStart, existingValEnd, existingKeyStart, existingCommaEnd;
                if (TryFindObjectMemberSpan(json, serversValStart, serversObjEnd, key,
                    out existingKeyStart, out existingValStart, out existingValEnd, out existingCommaEnd))
                {
                    return json.Substring(0, existingValStart) + normalizedEntry + json.Substring(existingValEnd);
                }

                string inner = json.Substring(serversValStart + 1, serversObjEnd - serversValStart - 1);
                bool hasMembers = !string.IsNullOrWhiteSpace(inner);
                string insertBlock;
                if (!hasMembers)
                {
                    insertBlock = nl + "    " + JsonEscapeString(key) + ": " + normalizedEntry + nl + "  ";
                    return json.Substring(0, serversValStart + 1) + insertBlock + json.Substring(serversObjEnd);
                }
                int lastNonWs = serversObjEnd - 1;
                while (lastNonWs > serversValStart && char.IsWhiteSpace(json[lastNonWs]))
                    lastNonWs--;
                string suffix = json[lastNonWs] == ',' ? "" : ",";
                insertBlock = suffix + nl + "    " + JsonEscapeString(key) + ": " + normalizedEntry + nl + "  ";
                return json.Substring(0, lastNonWs + 1) + insertBlock + json.Substring(serversObjEnd);
            }

            string topInner = json.Substring(objStart + 1, objEnd - objStart - 1);
            if (string.IsNullOrWhiteSpace(topInner))
            {
                return ("{\n  \"mcpServers\": {\n    " + JsonEscapeString(key) + ": " + normalizedEntry.Replace(nl, "\n") + "\n  }\n}\n").Replace("\n", nl);
            }
            int topLastNonWs = objEnd - 1;
            while (topLastNonWs > objStart && char.IsWhiteSpace(json[topLastNonWs]))
                topLastNonWs--;
            string topComma = json[topLastNonWs] == ',' ? "" : ",";
            string addition = topComma + nl + "  \"mcpServers\": {" + nl +
                "    " + JsonEscapeString(key) + ": " + normalizedEntry + nl +
                "  }" + nl;
            return json.Substring(0, topLastNonWs + 1) + addition + json.Substring(objEnd);
        }

        internal static string RemoveJsonMcpEntry(string json, string key)
        {
            if (string.IsNullOrWhiteSpace(json))
                return json;
            ParseJsonObject(json);

            int objStart = json.IndexOf('{');
            int objEnd = FindMatchingBrace(json, objStart);
            if (objStart < 0 || objEnd < 0)
                return json;

            int serversValStart, serversValEnd;
            if (!TryFindObjectMemberValueSpan(json, objStart, objEnd, "mcpServers", out serversValStart, out serversValEnd))
                return json;
            if (json[serversValStart] != '{')
                return json;
            int serversObjEnd = serversValEnd - 1;

            int keyStart, valStart, valEnd, memberEnd;
            if (!TryFindObjectMemberSpan(json, serversValStart, serversObjEnd, key,
                out keyStart, out valStart, out valEnd, out memberEnd))
                return json;

            int removeStart = keyStart;
            int removeEnd = memberEnd;

            bool hadTrailingComma = memberEnd > valEnd && json.Substring(valEnd, memberEnd - valEnd).Contains(",");
            if (!hadTrailingComma)
            {
                int scan = keyStart - 1;
                while (scan > serversValStart && char.IsWhiteSpace(json[scan]))
                    scan--;
                if (scan > serversValStart && json[scan] == ',')
                    removeStart = scan;
            }
            else
            {
                int scan = keyStart - 1;
                while (scan > serversValStart && (json[scan] == ' ' || json[scan] == '\t'))
                    scan--;
                if (scan > serversValStart && (json[scan] == '\n' || json[scan] == '\r'))
                    removeStart = scan + 1;
                while (removeEnd < serversObjEnd && (json[removeEnd] == ' ' || json[removeEnd] == '\t'))
                    removeEnd++;
                if (removeEnd < serversObjEnd && json[removeEnd] == '\r') removeEnd++;
                if (removeEnd < serversObjEnd && json[removeEnd] == '\n') removeEnd++;
            }

            string result = json.Substring(0, removeStart) + json.Substring(removeEnd);
            ParseJsonObject(result);
            return result;
        }

        private static bool TryFindObjectMemberValueSpan(
            string json, int objStart, int objEnd, string targetKey, out int valStart, out int valEnd)
        {
            int keyStart, memberEnd;
            return TryFindObjectMemberSpan(json, objStart, objEnd, targetKey, out keyStart, out valStart, out valEnd, out memberEnd);
        }

        private static bool TryFindObjectMemberSpan(
            string json, int objStart, int objEnd, string targetKey,
            out int keyStart, out int valStart, out int valEnd, out int memberEnd)
        {
            keyStart = -1;
            valStart = -1;
            valEnd = -1;
            memberEnd = -1;

            int i = objStart + 1;
            while (i < objEnd)
            {
                i = SkipWs(json, i, objEnd);
                if (i >= objEnd) break;
                if (json[i] == ',') { i++; continue; }
                if (json[i] != '"') break;

                int ks = i;
                int ke;
                string k = ReadJsonString(json, i, objEnd, out ke);
                i = SkipWs(json, ke, objEnd);
                if (i >= objEnd || json[i] != ':') break;
                i = SkipWs(json, i + 1, objEnd);
                int vs = i;
                int ve = SkipJsonValue(json, i, objEnd);
                int me = SkipWs(json, ve, objEnd);
                if (me < objEnd && json[me] == ',')
                    me++;

                if (string.Equals(k, targetKey, StringComparison.Ordinal))
                {
                    keyStart = ks;
                    valStart = vs;
                    valEnd = ve;
                    memberEnd = me;
                    return true;
                }
                i = me;
            }
            return false;
        }

        private static int SkipWs(string s, int i, int end)
        {
            while (i < end && char.IsWhiteSpace(s[i])) i++;
            return i;
        }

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
                else if (c == '"')
                {
                    nextIndex = i;
                    return sb.ToString();
                }
                else
                {
                    sb.Append(c);
                }
            }
            throw new InvalidDataException("JSON 字符串未闭合。");
        }

        private static int FindMatchingBrace(string s, int openPos)
        {
            if (openPos < 0 || openPos >= s.Length) return -1;
            char open = s[openPos];
            char close = open == '{' ? '}' : ']';
            int depth = 0;
            bool inStr = false;
            for (int i = openPos; i < s.Length; i++)
            {
                char c = s[i];
                if (inStr)
                {
                    if (c == '\\') { i++; continue; }
                    if (c == '"') inStr = false;
                }
                else
                {
                    if (c == '"') inStr = true;
                    else if (c == open) depth++;
                    else if (c == close)
                    {
                        depth--;
                        if (depth == 0) return i;
                    }
                }
            }
            return -1;
        }

        private static int SkipJsonValue(string s, int start, int end)
        {
            if (start >= end) return start;
            char c = s[start];
            if (c == '{' || c == '[')
            {
                int close = FindMatchingBrace(s, start);
                if (close < 0) throw new InvalidDataException("JSON 括号不匹配。");
                return close + 1;
            }
            if (c == '"')
            {
                int next;
                ReadJsonString(s, start, end, out next);
                return next;
            }
            int i = start;
            while (i < end && s[i] != ',' && s[i] != '}' && s[i] != ']' && !char.IsWhiteSpace(s[i]))
                i++;
            return i;
        }

        private static string JsonEscapeString(string value)
        {
            return new JavaScriptSerializer().Serialize(value ?? "");
        }

        // ---------------- Surgical TOML section editor (for Codex config.toml) ----------------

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

        internal static bool InspectTomlEntry(string toml, string serverKey)
        {
            if (string.IsNullOrWhiteSpace(toml))
                return false;
            string[] lines = toml.Replace("\r\n", "\n").Split('\n');
            for (int i = 0; i < lines.Length; i++)
            {
                if (IsTargetTomlHeader(lines[i], serverKey))
                    return true;
            }
            return false;
        }

        internal static string UpsertTomlStdioSection(string toml, string serverKey, string command, string[] args)
        {
            var argsSb = new StringBuilder("[");
            for (int i = 0; i < args.Length; i++)
            {
                if (i > 0) argsSb.Append(", ");
                argsSb.Append(TomlString(args[i]));
            }
            argsSb.Append("]");

            string section = "[mcp_servers." + serverKey + "]\n" +
                "command = " + TomlString(command) + "\n" +
                "args = " + argsSb.ToString() + "\n";
            return ReplaceOrAppendTomlSection(toml, serverKey, section);
        }

        internal static string RemoveTomlSection(string toml, string serverKey)
        {
            if (string.IsNullOrEmpty(toml))
                return toml;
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
                        if (kept.Count > 0 && kept[kept.Count - 1].Trim().Length == 0)
                            kept.RemoveAt(kept.Count - 1);
                        continue;
                    }
                    skipping = false;
                }
                if (!skipping)
                    kept.Add(lines[i]);
            }
            string joined = string.Join(nl, kept.ToArray());
            if (hadTrailingNewline && !joined.EndsWith("\n", StringComparison.Ordinal) && joined.Length > 0)
                joined += nl;
            return joined;
        }

        private static string ReplaceOrAppendTomlSection(string toml, string serverKey, string newSectionLf)
        {
            string nl = (!string.IsNullOrEmpty(toml) && toml.Contains("\r\n")) ? "\r\n" : "\n";
            string baseText = RemoveTomlSection(toml ?? "", serverKey);
            if (!string.IsNullOrEmpty(baseText))
            {
                if (!baseText.EndsWith(nl, StringComparison.Ordinal))
                    baseText += nl;
                if (!baseText.EndsWith(nl + nl, StringComparison.Ordinal))
                    baseText += nl;
            }
            return baseText + newSectionLf.Replace("\n", nl);
        }

        private static string TomlString(string value)
        {
            string s = value ?? "";
            s = s.Replace("\\", "\\\\").Replace("\"", "\\\"");
            return "\"" + s + "\"";
        }

        private static bool CommandExistsOnPath(string name, string pathEnv)
        {
            return !string.IsNullOrEmpty(FindCommandPath(name, pathEnv, new string[] { "", ".exe", ".cmd", ".bat", ".ps1" }));
        }

        private static string FindCommandPath(string name, string pathEnv, string[] exts)
        {
            if (string.IsNullOrEmpty(pathEnv))
                return null;
            string[] dirs = pathEnv.Split(new char[] { ';' }, StringSplitOptions.RemoveEmptyEntries);
            for (int i = 0; i < dirs.Length; i++)
            {
                string dir = dirs[i].Trim();
                if (dir.Length == 0) continue;
                for (int j = 0; j < exts.Length; j++)
                {
                    try
                    {
                        string candidate = Path.Combine(dir, name + exts[j]);
                        if (File.Exists(candidate))
                            return candidate;
                    }
                    catch (Exception) { }
                }
            }
            return null;
        }
    }
}
