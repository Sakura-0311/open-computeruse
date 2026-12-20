using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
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
        public bool IsToml;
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
    /// merges/removes ONLY the open-computeruse MCP entry without disturbing user config,
    /// backs up before every write, rolls back on failure, and performs real MCP tool probes.
    /// </summary>
    internal static class LocalAgentConnector
    {
        internal const string ServerKey = "open-computeruse";
        internal const string DefaultHttpUrl = "http://127.0.0.1:8001/mcp";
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
            return DetectInstalledAgents(home, localAppData, Environment.GetEnvironmentVariable("PATH"));
        }

        internal static List<LocalAgentDescriptor> DetectInstalledAgents(string home, string localAppData, string pathEnv)
        {
            var result = new List<LocalAgentDescriptor>();
            if (string.IsNullOrEmpty(home))
                return result;

            // Antigravity: uses ~/.gemini/config/mcp_config.json
            string agConfig = Path.Combine(home, ".gemini", "config", "mcp_config.json");
            string agDir = Path.Combine(home, ".gemini", "antigravity");
            string agApp = string.IsNullOrEmpty(localAppData) ? "" : Path.Combine(localAppData, "Programs", "Antigravity");
            if (File.Exists(agConfig) || Directory.Exists(agDir) || (!string.IsNullOrEmpty(agApp) && Directory.Exists(agApp)))
            {
                result.Add(InspectAgent(LocalAgentKind.Antigravity, "antigravity", "Antigravity", agConfig, false));
            }

            // Codex: uses ~/.codex/config.toml
            string codexConfig = Path.Combine(home, ".codex", "config.toml");
            string codexDir = Path.Combine(home, ".codex");
            if (File.Exists(codexConfig) || Directory.Exists(codexDir) || CommandExistsOnPath("codex", pathEnv))
            {
                result.Add(InspectAgent(LocalAgentKind.Codex, "codex", "Codex", codexConfig, true));
            }

            // Claude Code: uses ~/.claude.json
            string claudeConfig = Path.Combine(home, ".claude.json");
            string claudeDir = Path.Combine(home, ".claude");
            if (File.Exists(claudeConfig) || Directory.Exists(claudeDir) || CommandExistsOnPath("claude", pathEnv))
            {
                result.Add(InspectAgent(LocalAgentKind.ClaudeCode, "claude-code", "Claude Code", claudeConfig, false));
            }

            // Cursor: uses ~/.cursor/mcp.json
            string cursorConfig = Path.Combine(home, ".cursor", "mcp.json");
            string cursorDir = Path.Combine(home, ".cursor");
            string cursorApp = string.IsNullOrEmpty(localAppData) ? "" : Path.Combine(localAppData, "Programs", "cursor");
            if (File.Exists(cursorConfig) || Directory.Exists(cursorDir) || (!string.IsNullOrEmpty(cursorApp) && Directory.Exists(cursorApp)))
            {
                result.Add(InspectAgent(LocalAgentKind.Cursor, "cursor", "Cursor", cursorConfig, false));
            }

            return result;
        }

        internal static LocalAgentDescriptor InspectAgent(
            LocalAgentKind kind, string id, string displayName, string configPath, bool isToml)
        {
            var desc = new LocalAgentDescriptor
            {
                Kind = kind,
                Id = id,
                DisplayName = displayName,
                ConfigPath = configPath,
                IsToml = isToml,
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
            if (!File.Exists(desc.ConfigPath))
            {
                desc.State = LocalAgentConfigState.NotConfigured;
                desc.VerifiedConnected = false;
                desc.Detail = "";
                return;
            }
            try
            {
                string content = File.ReadAllText(desc.ConfigPath, Encoding.UTF8);
                bool hasEntry;
                LocalAgentTransport transport;
                if (desc.IsToml)
                    hasEntry = InspectTomlEntry(content, ServerKey, out transport);
                else
                    hasEntry = InspectJsonEntry(content, ServerKey, out transport);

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

        internal static string ResolveUvxCommand()
        {
            string onPath = FindCommandPath("uvx", Environment.GetEnvironmentVariable("PATH"));
            if (!string.IsNullOrEmpty(onPath))
                return "uvx";
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrEmpty(home))
            {
                string localBin = Path.Combine(home, ".local", "bin", "uvx.exe");
                if (File.Exists(localBin))
                    return localBin;
            }
            return "uvx";
        }

        internal static LocalAgentOpResult EnableAgent(
            LocalAgentDescriptor desc,
            LocalAgentTransport transport,
            string httpUrl,
            string backupDir)
        {
            if (desc == null)
                return new LocalAgentOpResult { Ok = false, Message = "无效的 Agent 配置项。" };

            string resolvedUrl = string.IsNullOrEmpty(httpUrl) ? DefaultHttpUrl : httpUrl.Trim();
            string uvxCmd = ResolveUvxCommand();
            string[] stdioArgs = new string[] { "--from", "open-computeruse", "open-computeruse", "--stdio" };

            return UpdateConfigFileAtomic(desc, backupDir, delegate(string original)
            {
                if (desc.IsToml)
                {
                    if (transport == LocalAgentTransport.LocalHttp)
                        return UpsertTomlHttpSection(original, ServerKey, resolvedUrl);
                    return UpsertTomlStdioSection(original, ServerKey, uvxCmd, stdioArgs);
                }
                string entryJson;
                if (transport == LocalAgentTransport.LocalHttp)
                {
                    if (desc.Kind == LocalAgentKind.ClaudeCode)
                        entryJson = "{\n      \"type\": \"http\",\n      \"url\": " + JsonEscapeString(resolvedUrl) + "\n    }";
                    else if (desc.Kind == LocalAgentKind.Antigravity)
                        entryJson = "{\n      \"serverUrl\": " + JsonEscapeString(resolvedUrl) + "\n    }";
                    else
                        entryJson = "{\n      \"url\": " + JsonEscapeString(resolvedUrl) + "\n    }";
                }
                else
                {
                    entryJson = "{\n      \"command\": " + JsonEscapeString(uvxCmd) +
                        ",\n      \"args\": [\n        \"--from\",\n        \"open-computeruse\",\n        \"open-computeruse\",\n        \"--stdio\"\n      ]\n    }";
                }
                return UpsertJsonMcpEntry(original, ServerKey, entryJson);
            }, true);
        }

        internal static LocalAgentOpResult DisableAgent(LocalAgentDescriptor desc, string backupDir)
        {
            if (desc == null)
                return new LocalAgentOpResult { Ok = false, Message = "无效的 Agent 配置项。" };

            if (!File.Exists(desc.ConfigPath))
                return new LocalAgentOpResult { Ok = true, Message = "配置文件不存在，已视为未连接。" };

            return UpdateConfigFileAtomic(desc, backupDir, delegate(string original)
            {
                if (desc.IsToml)
                    return RemoveTomlSection(original, ServerKey);
                return RemoveJsonMcpEntry(original, ServerKey);
            }, false);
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
                bool presentAfter;
                LocalAgentTransport dummyTransport;
                if (desc.IsToml)
                    presentAfter = InspectTomlEntry(updated, ServerKey, out dummyTransport);
                else
                    presentAfter = InspectJsonEntry(updated, ServerKey, out dummyTransport);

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
                // Roll back original bytes if file was partially replaced or corrupted.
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

        // ---------------- Real MCP connection probe ----------------

        internal static Task<LocalAgentOpResult> TestConnectionAsync(
            LocalAgentDescriptor desc,
            LocalAgentTransport transport,
            string httpUrl)
        {
            return Task.Run(delegate
            {
                if (transport == LocalAgentTransport.LocalHttp)
                    return ProbeHttp(string.IsNullOrEmpty(httpUrl) ? DefaultHttpUrl : httpUrl.Trim());
                return ProbeStdio(ResolveUvxCommand(), new string[] { "--from", "open-computeruse", "open-computeruse", "--stdio" });
            });
        }

        private static LocalAgentOpResult ProbeHttp(string url)
        {
            try
            {
                string initBody = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"ocu-console-probe\",\"version\":\"3.2.0\"}}}";
                string sessionId;
                int statusCode;
                string respBody = PostJsonRpc(url, initBody, null, out statusCode, out sessionId);
                if (statusCode == 401 || statusCode == 403)
                {
                    return new LocalAgentOpResult
                    {
                        Ok = false,
                        Message = "本地 HTTP 服务在线（HTTP " + statusCode + "），需要完成一次性凭据 / OAuth 授权后才能调用工具。"
                    };
                }
                if (statusCode < 200 || statusCode >= 300)
                {
                    return new LocalAgentOpResult
                    {
                        Ok = false,
                        Message = "HTTP 服务返回异常状态码：" + statusCode
                    };
                }
                string listBody = "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\",\"params\":{}}";
                string listResp = PostJsonRpc(url, listBody, sessionId, out statusCode, out sessionId);
                if (statusCode == 200 && listResp.IndexOf("\"result\"", StringComparison.Ordinal) >= 0)
                {
                    return new LocalAgentOpResult { Ok = true, Message = "HTTP 工具列表探测成功。" };
                }
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = "HTTP initialize 成功，但 tools/list 返回异常（HTTP " + statusCode + "）。"
                };
            }
            catch (WebException ex)
            {
                var httpResp = ex.Response as HttpWebResponse;
                if (httpResp != null)
                {
                    int code = (int)httpResp.StatusCode;
                    httpResp.Close();
                    if (code == 401 || code == 403)
                    {
                        return new LocalAgentOpResult
                        {
                            Ok = false,
                            Message = "本地 HTTP 服务在线（HTTP " + code + "），需要一次性凭据或 OAuth 授权后才能调用工具。"
                        };
                    }
                    return new LocalAgentOpResult { Ok = false, Message = "HTTP 请求失败（HTTP " + code + "）。" };
                }
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = "无法连接 " + url + "：" + ex.Message + "。请确认本地服务已启动。"
                };
            }
            catch (Exception ex)
            {
                return new LocalAgentOpResult { Ok = false, Message = "HTTP 探测失败：" + ex.Message };
            }
        }

        private static string PostJsonRpc(string url, string body, string sessionId, out int statusCode, out string outSessionId)
        {
            var req = (HttpWebRequest)WebRequest.Create(url);
            req.Method = "POST";
            req.ContentType = "application/json";
            req.Accept = "application/json, text/event-stream";
            req.Timeout = 8000;
            req.ReadWriteTimeout = 8000;
            if (!string.IsNullOrEmpty(sessionId))
                req.Headers["Mcp-Session-Id"] = sessionId;

            byte[] data = Utf8NoBom.GetBytes(body);
            req.ContentLength = data.Length;
            using (var stream = req.GetRequestStream())
                stream.Write(data, 0, data.Length);

            using (var resp = (HttpWebResponse)req.GetResponse())
            using (var reader = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
            {
                statusCode = (int)resp.StatusCode;
                outSessionId = resp.Headers["Mcp-Session-Id"] ?? sessionId;
                return reader.ReadToEnd();
            }
        }

        internal static LocalAgentOpResult ProbeStdio(string command, string[] args)
        {
            var cmdArgs = new StringBuilder();
            for (int i = 0; i < args.Length; i++)
            {
                if (i > 0) cmdArgs.Append(' ');
                if (args[i].IndexOf(' ') >= 0)
                    cmdArgs.Append('"').Append(args[i].Replace("\"", "\\\"")).Append('"');
                else
                    cmdArgs.Append(args[i]);
            }

            Process proc = null;
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = command,
                    Arguments = cmdArgs.ToString(),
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
                        {
                            if (rpcErr.IndexOf("401", StringComparison.Ordinal) >= 0)
                                return new LocalAgentOpResult
                                {
                                    Ok = false,
                                    Message = "stdio 已连上本地后端，但被鉴权拒绝（" + rpcErr + "）。若当前运行着完全访问实例，请确认本地 Hub 凭据或先切回安全日常再试。"
                                };
                            return new LocalAgentOpResult { Ok = false, Message = "stdio 返回错误：" + rpcErr };
                        }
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

                // Prefer calling a real read-only tool (`get_status`) if advertised.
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
                        return new LocalAgentOpResult { Ok = true, Message = "已真实调用 " + toolName + " 工具并验证连通。" };
                    }
                    return new LocalAgentOpResult { Ok = false, Message = "工具列表可用，但调用 " + toolName + " 失败。" };
                }

                return new LocalAgentOpResult { Ok = true, Message = "已通过 stdio 握手并读取到工具列表。" };
            }
            catch (System.ComponentModel.Win32Exception)
            {
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = "未找到命令 '" + command + "'，请先安装 uv/uvx 后再试。"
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

        internal static bool InspectJsonEntry(string json, string key, out LocalAgentTransport transport)
        {
            transport = LocalAgentTransport.Stdio;
            if (string.IsNullOrWhiteSpace(json))
                return false;
            var root = ParseJsonObject(json);
            if (!root.ContainsKey("mcpServers") || !(root["mcpServers"] is Dictionary<string, object>))
                return false;
            var servers = (Dictionary<string, object>)root["mcpServers"];
            if (!servers.ContainsKey(key))
                return false;
            var entry = servers[key] as Dictionary<string, object>;
            if (entry != null && (entry.ContainsKey("url") || entry.ContainsKey("serverUrl")))
                transport = LocalAgentTransport.LocalHttp;
            else
                transport = LocalAgentTransport.Stdio;
            return true;
        }

        internal static string UpsertJsonMcpEntry(string json, string key, string entryJson)
        {
            if (string.IsNullOrWhiteSpace(json))
                return "{\n  \"mcpServers\": {\n    " + JsonEscapeString(key) + ": " + entryJson + "\n  }\n}\n";

            // Validate original JSON first so we refuse to corrupt broken files.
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

                // Insert new key before closing '}' of mcpServers, preserving existing key order verbatim.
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

            // No mcpServers key yet: append inside top-level object preserving all existing keys.
            string topInner = json.Substring(objStart + 1, objEnd - objStart - 1);
            if (string.IsNullOrWhiteSpace(topInner))
            {
                return "{\n  \"mcpServers\": {\n    " + normalizedEntry.Replace(nl, "\n") + "\n  }\n}\n".Replace("\n", nl);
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

            // Check if there was a trailing comma included in memberEnd.
            bool hadTrailingComma = memberEnd > valEnd && json.Substring(valEnd, memberEnd - valEnd).Contains(",");
            if (!hadTrailingComma)
            {
                // Last member: also remove the preceding comma if one exists.
                int scan = keyStart - 1;
                while (scan > serversValStart && char.IsWhiteSpace(json[scan]))
                    scan--;
                if (scan > serversValStart && json[scan] == ',')
                    removeStart = scan;
            }
            else
            {
                // Eat whitespace/newline immediately before key on the same indented line.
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

        internal static bool InspectTomlEntry(string toml, string serverKey, out LocalAgentTransport transport)
        {
            transport = LocalAgentTransport.Stdio;
            if (string.IsNullOrWhiteSpace(toml))
                return false;
            string[] lines = toml.Replace("\r\n", "\n").Split('\n');
            bool inSection = false;
            for (int i = 0; i < lines.Length; i++)
            {
                string line = lines[i];
                if (TomlHeaderRe.IsMatch(line))
                {
                    if (IsTargetTomlHeader(line, serverKey))
                    {
                        inSection = true;
                        continue;
                    }
                    if (inSection)
                        return true;
                }
                else if (inSection)
                {
                    if (Regex.IsMatch(line, @"^\s*url\s*="))
                        transport = LocalAgentTransport.LocalHttp;
                }
            }
            return inSection;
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

        internal static string UpsertTomlHttpSection(string toml, string serverKey, string url)
        {
            string section = "[mcp_servers." + serverKey + "]\n" +
                "url = " + TomlString(url) + "\n";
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
                        // Drop one preceding blank separator line if present.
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
            return !string.IsNullOrEmpty(FindCommandPath(name, pathEnv));
        }

        private static string FindCommandPath(string name, string pathEnv)
        {
            if (string.IsNullOrEmpty(pathEnv))
                return null;
            string[] exts = new string[] { "", ".exe", ".cmd", ".bat", ".ps1" };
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
