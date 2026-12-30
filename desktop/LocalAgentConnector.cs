using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Map = System.Collections.Generic.Dictionary<string, object>;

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

    internal enum LocalAgentTestCategory
    {
        None,
        UvxMissing,
        ProcessStartFailed,
        HandshakeTimeout,
        ProtocolMismatch,
        InstanceConflict
    }

    internal sealed class LocalAgentDescriptor
    {
        internal LocalAgentDescriptor() { }
        internal LocalAgentDescriptor(AntigravityProfile profile) { Profile = profile; }
        internal LocalAgentDescriptor(AgentInstanceProfile instanceProfile) { AgentProfile = instanceProfile; }
        internal readonly AntigravityProfile Profile;
        internal AgentInstanceProfile AgentProfile;
        public string ProfileFingerprint { get { return AgentProfile != null ? AgentProfile.Fingerprint : (Profile == null ? null : Profile.Fingerprint); } }
        public string ProfileHome { get { return AgentProfile != null ? AgentProfile.IsolationRoot : (Profile == null ? null : Profile.Home); } }
        public string UserDataDir { get { return AgentProfile != null ? AgentProfile.UserDataDir : (Profile == null ? null : Profile.UserDataDir); } }
        public bool IsRunning { get { return AgentProfile != null ? AgentProfile.Running : (Profile != null && Profile.Running); } }
        public bool ProcessStateKnown { get { return IsRunning || (AgentProfile != null && AgentProfile.ProcessStateKnown) || (Profile != null && Profile.ProcessStateKnown); } }
        public bool IsProfileBound { get { return AgentProfile != null ? AgentProfile.IsolationRoot != null : (Profile != null && Profile.Home != null); } }
        public bool IsDefaultInstance { get { return AgentProfile != null && AgentProfile.IsDefaultInstance; } }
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
        public long VerifiedElapsedMs;
        public string VerifiedServerName;
        public string VerifiedServerVersion;
        public string VerifiedAtUtc;
        public string ConfigFingerprint;
    }

    internal sealed class LocalAgentOpResult
    {
        public bool Ok;
        public string Message;
        public string BackupPath;
        public LocalAgentTestCategory Category;
        public long ElapsedMs;
        public string ServerName;
        public string ServerVersion;
        public string ConfigFingerprint;
    }

    internal static partial class LocalAgentConnector
    {
        internal const string ServerKey = "open-computeruse";
        internal const string DefaultHttpUrl = "http://127.0.0.1:8001/mcp";
        internal static readonly string[] StdioArgs = new string[]
        {
            "--from", "open-computeruse", "open-computeruse", "--stdio", "--no-bridge"
        };
        // 本地源码/安装环境下复用仓库 .venv 解释器以模块方式启动；
        // 避免 uvx 从远程索引解析到发版前残留的旧 wheel，旧版急停热键冲突导致握手静默退出。
        internal static readonly string[] LocalStdioArgs = new string[]
        {
            "-u", "-m", "open_computeruse", "--stdio", "--no-bridge"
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
            bool agProcessStateKnown;
            var commands = AntigravityCommandLines(out agProcessStateKnown);
            var registryProcesses = CollectRegistryProcessSnapshot();
            bool processStateKnown = agProcessStateKnown && registryProcesses.ProcessStateKnown;
            var result = new List<LocalAgentDescriptor>();
            result.AddRange(DetectAntigravityProfiles(home, localAppData, appData, commands,
                ProfilePaths("OCU_ANTIGRAVITY_HOMES"), ProfilePaths("OCU_ANTIGRAVITY_ROOTS"),
                Path.Combine(AppPaths.GetUserDataDir(), "antigravity-profiles"), agProcessStateKnown));
            result.AddRange(DetectRegistryAgents(home, localAppData, appData, Environment.GetEnvironmentVariable("PATH"),
                Environment.GetEnvironmentVariable("DSH_HOME"), Environment.GetEnvironmentVariable("KIMI_CODE_HOME"),
                null, null, processStateKnown, registryProcesses, true));
            ReconcileAndPersistInstanceBindings(result);
            return result;
        }

        internal static List<LocalAgentDescriptor> DetectInstalledAgents(
            string home, string localAppData, string appData, string pathEnv, string dshHome = null, string kimiHome = null,
            IEnumerable<string> antigravityCommands = null, IEnumerable<string> profileHomes = null,
            IEnumerable<string> profileRoots = null, string profileStore = null, bool processStateKnown = true)
        {
            var result = new List<LocalAgentDescriptor>();
            if (string.IsNullOrEmpty(home))
                return result;

            result.AddRange(DetectAntigravityProfiles(home, localAppData, appData, antigravityCommands,
                profileHomes, profileRoots, profileStore, processStateKnown));
            result.AddRange(DetectRegistryAgents(home, localAppData, appData, pathEnv, dshHome, kimiHome,
                null, null, processStateKnown, null, false));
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
            if ((desc.Profile != null || desc.AgentProfile != null) && !desc.IsProfileBound)
            {
                desc.State = LocalAgentConfigState.ConfigError;
                desc.Detail = I18n.T("agent.profile_mismatch");
                desc.VerifiedConnected = false;
                return;
            }
            if (desc.Kind == LocalAgentKind.Dsh || string.IsNullOrEmpty(desc.ConfigPath) || !File.Exists(desc.ConfigPath))
            {
                desc.State = LocalAgentConfigState.NotConfigured;
                desc.VerifiedConnected = false;
                desc.Detail = "";
                return;
            }
            try
            {
                string content;
                using (var guard = desc.IsProfileBound ? new ProfileGuard(desc, desc.ConfigPath, false) : null)
                    content = File.ReadAllText(desc.ConfigPath, Encoding.UTF8);
                LocalAgentTransport transport;
                bool hasEntry = InspectConfig(desc, content, out transport);

                if (hasEntry)
                {
                    desc.DetectedTransport = transport;
                    desc.State = LocalAgentConfigState.ConfiguredUnverified;
                    ApplyPersistedVerification(desc, content, transport);
                }
                else
                {
                    desc.VerifiedConnected = false;
                    desc.ConfigFingerprint = "";
                    desc.State = LocalAgentConfigState.NotConfigured;
                    desc.Detail = "";
                }
            }
            catch (Exception ex)
            {
                desc.VerifiedConnected = false;
                desc.ConfigFingerprint = "";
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

        // Locate the repository .venv interpreter bundled with this checkout. Returns null
        // when running from a packaged install without a local source tree (uvx fallback).
        internal static string ResolveLocalStdioPython()
        {
            return ResolveLocalStdioPython(AppDomain.CurrentDomain.BaseDirectory,
                Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments));
        }

        internal static string ResolveLocalStdioPython(string baseDirectory, string documents)
        {
            string overrideRoot = Environment.GetEnvironmentVariable("OCU_LOCAL_STDIO_ROOT");
            string root;
            if (!string.IsNullOrWhiteSpace(overrideRoot))
                root = overrideRoot;
            else
                root = AppPaths.FindProjectRoot(baseDirectory, documents, "open-computeruse");
            if (string.IsNullOrEmpty(root)) return null;
            string py = Path.Combine(root, ".venv", "Scripts", "python.exe");
            string main = Path.Combine(root, "src", "open_computeruse", "__main__.py");
            if (File.Exists(py) && File.Exists(main))
            {
                try { return Path.GetFullPath(py); } catch (Exception) { return py; }
            }
            return null;
        }

        // Choose the stdio launcher: local .venv module launch when the checkout is present,
        // otherwise the uvx absolute path recorded for packaged installs.
        internal static void ResolveStdioLaunch(string uvxAbsolutePath, out string command, out string[] args)
        {
            string localPython = ResolveLocalStdioPython();
            if (!string.IsNullOrEmpty(localPython))
            {
                command = localPython;
                args = LocalStdioArgs;
                return;
            }
            command = uvxAbsolutePath;
            args = StdioArgs;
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
                return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.err_invalid_entry") };

            try { VerifyProfilePath(desc, desc.ConfigPath); }
            catch (Exception ex) { return new LocalAgentOpResult { Ok = false, Message = ex.Message }; }
            if (transport == LocalAgentTransport.LocalHttp)
                return EnableAgentHttp(desc, localHttpToken,
                    string.IsNullOrEmpty(httpUrl) ? DefaultHttpUrl : httpUrl.Trim(), backupDir);

            string stdioCommand;
            string[] stdioArgs;
            ResolveStdioLaunch(uvxAbsolutePath, out stdioCommand, out stdioArgs);
            if (string.IsNullOrEmpty(stdioCommand) || !Path.IsPathRooted(stdioCommand) || !File.Exists(stdioCommand))
            {
                return new LocalAgentOpResult
                {
                    Ok = false,
                    Message = I18n.T("agent.err_uvx_missing_no_change")
                };
            }

            AgentRegistrySpec spec = GetAgentRegistrySpec(desc.Kind);
            if (desc.Kind == LocalAgentKind.ClaudeCode || desc.UsesClaudeCli)
            {
                if (desc.Kind == LocalAgentKind.ClaudeCode && desc.IsProfileBound && spec != null &&
                    spec.StdioBinding == StdioBindingTransport.PrivateSecretFile)
                {
                    string secretPath;
                    try { secretPath = WriteInstanceSecretFile(desc, true); }
                    catch (Exception ex) { return new LocalAgentOpResult { Ok = false, Message = ex.Message }; }
                    var combined = new List<string>(stdioArgs ?? StdioArgs);
                    combined.Add("--instance-secret-file");
                    combined.Add(secretPath);
                    stdioArgs = combined.ToArray();
                }
                return RunClaudeCliAddStdio(desc, stdioCommand, stdioArgs);
            }

            return UpdateConfigFileAtomic(desc, backupDir, false, delegate(string original)
            {
                if (desc.IsToml)
                {
                    Map env = desc.IsProfileBound ? BuildOrReuseInstanceEnvironment(desc, original) : null;
                    return UpsertTomlStdioSection(original, ServerKey, stdioCommand, stdioArgs, env);
                }
                return EditServer(desc, original, stdioCommand, null, null, stdioArgs);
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
                    Message = I18n.T("agent.err_http_token_missing")
                };
            }

            string effectiveToken = localHttpToken;
            if (desc.IsProfileBound && desc.Kind != LocalAgentKind.Antigravity)
            {
                string derived, tokenError;
                if (!TryGetInstanceHttpToken(desc, localHttpToken, out derived, out tokenError) || string.IsNullOrEmpty(derived))
                    return new LocalAgentOpResult { Ok = false, Message = string.IsNullOrEmpty(tokenError) ? I18n.T("agent.err_http_token_missing") : tokenError };
                effectiveToken = derived;
            }
            else if (desc.IsProfileBound)
            {
                effectiveToken = AntigravityHttpToken(desc, localHttpToken);
            }

            if (desc.Kind == LocalAgentKind.ClaudeCode || desc.UsesClaudeCli)
                return RunClaudeCliAddHttp(desc, httpUrl, effectiveToken);

            return UpdateConfigFileAtomic(desc, backupDir, true, delegate(string original)
            {
                if (desc.IsToml)
                    return UpsertTomlHttpSection(original, ServerKey, httpUrl, effectiveToken);

                return EditServer(desc, original, null, httpUrl, effectiveToken);
            }, true);
        }

        internal static LocalAgentOpResult DisableAgent(LocalAgentDescriptor desc, string backupDir)
        {
            if (desc == null || desc.Kind == LocalAgentKind.Dsh)
                return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.err_invalid_entry") };

            try { VerifyProfilePath(desc, desc.ConfigPath); }
            catch (Exception ex) { return new LocalAgentOpResult { Ok = false, Message = ex.Message }; }
            if (desc.Kind == LocalAgentKind.ClaudeCode || desc.UsesClaudeCli)
            {
                LocalAgentOpResult removed = RunClaudeCliRemove(desc);
                if (removed.Ok && desc.Kind == LocalAgentKind.ClaudeCode && desc.IsProfileBound)
                    DeleteInstanceSecretFile("claude-code", desc.ProfileFingerprint);
                return removed;
            }

            if (string.IsNullOrEmpty(desc.ConfigPath) || !File.Exists(desc.ConfigPath))
                return new LocalAgentOpResult { Ok = true, Message = I18n.T("agent.err_config_missing_disconnected") };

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
                if (ag == null || ag.Kind == LocalAgentKind.Dsh || ((ag.AgentProfile != null || ag.Profile != null) && !ag.IsProfileBound))
                    continue;
                try
                {
                    RefreshAgentConfigState(ag);
                    if ((ag.State == LocalAgentConfigState.ConfiguredUnverified || ag.State == LocalAgentConfigState.Connected) &&
                        ag.DetectedTransport == LocalAgentTransport.LocalHttp)
                    {
                        var r = EnableAgent(ag, LocalAgentTransport.LocalHttp, null, newLocalToken, httpUrl, backupDir);
                        ag.VerifiedConnected = false;
                        if (r.Ok) ClearPersistedVerification(ag.Id);
                        RefreshAgentConfigState(ag);
                        results.Add(r.Ok ? I18n.F("agent.sync_ok", ag.DisplayName) : I18n.F("agent.sync_fail", ag.DisplayName, r.Message));
                    }
                }
                catch (Exception ex)
                {
                    ag.State = LocalAgentConfigState.ConfigError;
                    ag.VerifiedConnected = false;
                    results.Add(I18n.F("agent.sync_fail", ag.DisplayName, ex.Message));
                }
            }
            return results;
        }

        internal static List<string> SyncHttpAgentsAfterRotation(string newLocalToken, string httpUrl, string backupDir)
        {
            return SyncHttpAgentsAfterRotation(DetectInstalledAgents(), newLocalToken, httpUrl, backupDir);
        }

        internal static List<string> CleanupHttpAgentsAfterRevocation(
            List<LocalAgentDescriptor> agents, string backupDir)
        {
            var results = new List<string>();
            if (agents == null)
                return results;
            foreach (var ag in agents)
            {
                if (ag == null || ag.Kind == LocalAgentKind.Dsh || ((ag.AgentProfile != null || ag.Profile != null) && !ag.IsProfileBound))
                    continue;
                try
                {
                    RefreshAgentConfigState(ag);
                    if ((ag.State == LocalAgentConfigState.ConfiguredUnverified || ag.State == LocalAgentConfigState.Connected) &&
                        ag.DetectedTransport == LocalAgentTransport.LocalHttp)
                    {
                        var r = DisableAgent(ag, backupDir);
                        ag.VerifiedConnected = false;
                        if (r.Ok) ClearPersistedVerification(ag.Id);
                        RefreshAgentConfigState(ag);
                        results.Add(r.Ok ? I18n.F("agent.cleanup_ok", ag.DisplayName) : I18n.F("agent.cleanup_fail", ag.DisplayName, r.Message));
                    }
                }
                catch (Exception ex)
                {
                    ag.State = LocalAgentConfigState.ConfigError;
                    ag.VerifiedConnected = false;
                    results.Add(I18n.F("agent.cleanup_fail", ag.DisplayName, ex.Message));
                }
            }
            return results;
        }

        internal static List<string> CleanupHttpAgentsAfterRevocation(string backupDir)
        {
            return CleanupHttpAgentsAfterRevocation(DetectInstalledAgents(), backupDir);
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

        private static LocalAgentOpResult RunClaudeCliAddStdio(LocalAgentDescriptor desc, string stdioCommand, string[] stdioArgs)
        {
            if (string.IsNullOrEmpty(desc.CliPath) || !File.Exists(desc.CliPath))
                return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.err_claude_cli_missing") };
            var args = new List<string> { "mcp", "add", "--scope", "user", ServerKey, "--", stdioCommand };
            args.AddRange(stdioArgs ?? StdioArgs);
            return InvokeCliCommand(desc.CliPath, args.ToArray(), "claude mcp add", null, null, ClaudeCliEnvironment(desc));
        }

        private static LocalAgentOpResult RunClaudeCliAddHttp(LocalAgentDescriptor desc, string httpUrl, string localToken)
        {
            // Do not put bearer tokens in process arguments or remove an existing entry before a safe replacement.
            return new LocalAgentOpResult { Ok = false, Message = I18n.T("local_agent.claude_http_manual") };
        }

        private static LocalAgentOpResult RunClaudeCliRemove(LocalAgentDescriptor desc)
        {
            if (string.IsNullOrEmpty(desc.CliPath) || !File.Exists(desc.CliPath))
                return new LocalAgentOpResult { Ok = false, Message = I18n.T("agent.err_claude_cli_missing") };
            return InvokeCliCommand(desc.CliPath, new string[] { "mcp", "remove", "--scope", "user", ServerKey }, "claude mcp remove", null, null, ClaudeCliEnvironment(desc));
        }

        private static IDictionary<string, string> ClaudeCliEnvironment(LocalAgentDescriptor desc)
        {
            if (desc == null || !desc.IsProfileBound || string.IsNullOrEmpty(desc.ProfileHome)) return null;
            // Optimization-5: the default Claude instance uses the real default home; per plan §6.1
            // we must not override CLAUDE_CONFIG_DIR for it (only non-default instances are redirected).
            if (desc.IsDefaultInstance) return null;
            return new Dictionary<string, string> { { "CLAUDE_CONFIG_DIR", desc.ProfileHome } };
        }

        internal static void RemoveInheritedCredentials(ProcessStartInfo info)
        {
            var keys = new List<string>();
            foreach (string key in info.EnvironmentVariables.Keys)
            {
                string upper = key.ToUpperInvariant();
                if (upper.EndsWith("_API_KEY") || upper.EndsWith("_API_TOKEN") ||
                    upper == "ANTHROPIC_AUTH_TOKEN" || upper == "OPENAI_ACCESS_TOKEN" ||
                    upper == "GEMINI_MCP_LOCAL_TOKEN" || upper == "GEMINI_MCP_TOKEN" || upper == "OCU_TOKEN" ||
                    upper == "OCU_AG_CREDENTIAL" || upper == "OCU_AG_PROFILE" || upper == "GEMINI_MCP_COORDINATION_DB" ||
                    upper == "OCU_AGENT_KIND" || upper == "OCU_INSTANCE_PROFILE" || upper == "OCU_INSTANCE_CREDENTIAL" ||
                    upper == "GOOGLE_APPLICATION_CREDENTIALS" ||
                    upper == "AWS_SECRET_ACCESS_KEY" || upper == "AWS_ACCESS_KEY_ID" || upper == "AWS_SESSION_TOKEN")
                    keys.Add(key);
            }
            foreach (string key in keys) info.EnvironmentVariables.Remove(key);
        }

        private static LocalAgentOpResult InvokeCliCommand(string exePath, string[] args, string label,
            string staging = null, Action<string> capture = null, IDictionary<string, string> extraEnv = null)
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
                    psi.EnvironmentVariables["QODER_HOME"] = Path.Combine(staging, (label != null && label.IndexOf("CN", StringComparison.OrdinalIgnoreCase) >= 0) ? ".qoder-cn" : ".qoder");
                    psi.EnvironmentVariables["CODEBUDDY_CONFIG_DIR"] = Path.Combine(staging, ".codebuddy");
                    psi.EnvironmentVariables["CLAUDE_CONFIG_DIR"] = staging;
                    psi.EnvironmentVariables["CODEX_HOME"] = Path.Combine(staging, ".codex");
                    foreach (string key in new[] { "OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG_DIR" })
                        psi.EnvironmentVariables.Remove(key);
                }
                if (extraEnv != null)
                    foreach (var pair in extraEnv)
                        psi.EnvironmentVariables[pair.Key] = pair.Value;
                RemoveInheritedCredentials(psi);
                using (var proc = Process.Start(psi))
                {
                    if (proc == null)
                        return new LocalAgentOpResult { Ok = false, Message = I18n.F("agent.err_cli_start", label) };
                    var stdout = proc.StandardOutput.ReadToEndAsync();
                    proc.BeginErrorReadLine();
                    if (!proc.WaitForExit(20000))
                    {
                        try { proc.Kill(); } catch (Exception) { }
                        return new LocalAgentOpResult { Ok = false, Message = I18n.F("agent.err_cli_timeout", label) };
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
                return new LocalAgentOpResult { Ok = false, Message = I18n.F("agent.err_cli_failed", label, ex.Message) };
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
            bool existedBefore = false;
            ProfileGuard guard = null;
            byte[] originalBytes = null;
            string originalText = "";
            string backupPath = null;
            bool hadUtf8Bom = false;
            bool replaced = false;
            FileSecurity originalAcl = null;

            try
            {
                guard = new ProfileGuard(desc, targetPath, expectPresentAfter);
                existedBefore = File.Exists(targetPath);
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
                    throw new InvalidOperationException(I18n.T("agent.err_config_verify_failed"));
                // Profile stdio entries contain a private per-instance credential as well.
                bool privateConfig = tightenAcl || (desc.IsProfileBound && expectPresentAfter);
                if (originalText == updated && !tightenAcl)
                    return new LocalAgentOpResult { Ok = true, Message = "", BackupPath = backupPath };

                string parent = Path.GetDirectoryName(targetPath);
                guard.Check();
                if (!string.IsNullOrEmpty(parent))
                    Directory.CreateDirectory(parent);

                string tmpPath = targetPath + ".gcu-tmp-" + Guid.NewGuid().ToString("N");
                try
                {
                    byte[] preamble = new UTF8Encoding(hadUtf8Bom).GetPreamble();
                    byte[] bodyBytes = Utf8NoBom.GetBytes(updated);
                    byte[] fullBytes = new byte[preamble.Length + bodyBytes.Length];
                    if (preamble.Length > 0) Buffer.BlockCopy(preamble, 0, fullBytes, 0, preamble.Length);
                    if (bodyBytes.Length > 0) Buffer.BlockCopy(bodyBytes, 0, fullBytes, preamble.Length, bodyBytes.Length);
                    WritePrivateFile(tmpPath, fullBytes);
                    guard.Check();
                    if (existedBefore)
                    {
                        if (!System.Linq.Enumerable.SequenceEqual(originalBytes, File.ReadAllBytes(targetPath)))
                            throw new IOException(I18n.T("agent.config_changed"));
                        if (desc.Kind == LocalAgentKind.Continue && !expectPresentAfter)
                        {
                            DeleteFileWithRetry(targetPath);
                            return new LocalAgentOpResult { Ok = true, Message = "", BackupPath = backupPath };
                        }
                        // File.Replace inherits the destination ACL. Restrict it before any token lands.
                        if (privateConfig)
                        {
                            originalAcl = File.GetAccessControl(targetPath);
                            TightenFileAclToCurrentUser(targetPath);
                        }
                        ReplaceFileAtomicWithRetry(tmpPath, targetPath, delegate { guard.Check(); });
                    }
                    else File.Move(tmpPath, targetPath);
                    replaced = true;
                    guard.Check();
                    if (File.ReadAllText(targetPath, Encoding.UTF8) != updated)
                        throw new IOException(I18n.T("agent.config_changed"));
                }
                finally
                {
                    if (File.Exists(tmpPath))
                    {
                        try { DeleteFileWithRetry(tmpPath); } catch { }
                    }
                }
                return new LocalAgentOpResult { Ok = true, Message = "", BackupPath = backupPath };
            }
            catch (Exception ex)
            {
                try
                {
                    if (replaced || originalAcl != null) guard.Check();
                    if (replaced && existedBefore)
                    {
                        string rollback = targetPath + ".restore-" + Guid.NewGuid().ToString("N");
                        try
                        {
                            WritePrivateFile(rollback, originalBytes);
                            ReplaceFileAtomicWithRetry(rollback, targetPath, delegate { guard.Check(); });
                        }
                        finally
                        {
                            if (File.Exists(rollback))
                            {
                                try { DeleteFileWithRetry(rollback); } catch { }
                            }
                        }
                    }
                    else if (replaced) DeleteFileWithRetry(targetPath);
                    if (originalAcl != null) File.SetAccessControl(targetPath, originalAcl);
                }
                catch (Exception rollbackError)
                {
                    return new LocalAgentOpResult { Ok = false, Message = ex.Message + " / " + rollbackError.Message + " " + backupPath, BackupPath = backupPath };
                }
                return new LocalAgentOpResult { Ok = false, Message = ex.Message, BackupPath = backupPath };
            }
            finally { if (guard != null) guard.Dispose(); }
        }

        private static bool IsTransientReplaceLockException(Exception ex)
        {
            if (!(ex is IOException) && !(ex is UnauthorizedAccessException)) return false;
            int hr = System.Runtime.InteropServices.Marshal.GetHRForException(ex);
            int code = hr & 0xFFFF;
            // Win32: 5=ACCESS_DENIED, 32=SHARING_VIOLATION, 33=LOCK_VIOLATION,
            // 1175=UNABLE_TO_REMOVE_REPLACED, 1176=UNABLE_TO_MOVE_REPLACEMENT, 1177=UNABLE_TO_MOVE_REPLACEMENT_2.
            return code == 5 || code == 32 || code == 33 || code == 1175 || code == 1176 || code == 1177;
        }

        internal static void ReplaceFileAtomicWithRetry(string sourcePath, string destinationPath, Action preCheck)
        {
            int[] delaysMs = new int[] { 15, 30, 50, 80, 120, 180, 250 };
            for (int attempt = 0; ; attempt++)
            {
                if (preCheck != null) preCheck();
                try
                {
                    File.Replace(sourcePath, destinationPath, null);
                    return;
                }
                catch (Exception ex)
                {
                    if (attempt >= delaysMs.Length || !IsTransientReplaceLockException(ex))
                        throw;
                    Thread.Sleep(delaysMs[attempt]);
                }
            }
        }

        internal static void DeleteFileWithRetry(string path)
        {
            int[] delaysMs = new int[] { 15, 30, 60, 100, 150 };
            for (int attempt = 0; ; attempt++)
            {
                try
                {
                    File.Delete(path);
                    return;
                }
                catch (Exception ex)
                {
                    if (attempt >= delaysMs.Length || !IsTransientReplaceLockException(ex))
                        throw;
                    Thread.Sleep(delaysMs[attempt]);
                }
            }
        }

        // ---------------- Real MCP connection probes (stdio & local HTTP) ----------------

        internal static Task<LocalAgentOpResult> TestConnectionAsync(
            LocalAgentDescriptor desc, LocalAgentTransport transport, string localHttpToken, string httpUrl)
        {
            return TestConnectionAsync(desc, transport, localHttpToken, httpUrl, CancellationToken.None);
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
            return ProbeHttp(url, bearerToken, null, ProbeBudgetMs, CancellationToken.None);
        }

        internal static LocalAgentOpResult ProbeHttp(string url, string bearerToken, string agentId, long budgetMs, CancellationToken cancellationToken)
        {
            var result = new LocalAgentOpResult { Category = LocalAgentTestCategory.None };
            var sw = Stopwatch.StartNew();
            try
            {
                if (string.IsNullOrEmpty(bearerToken))
                    return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.T("agent.http_token_missing"), sw);

                string initBody = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"ocu-console-probe\",\"version\":\"4.6.3\"}}}";
                int code;
                string sessionId;
                string initResp = PostJsonRpc(url, initBody, bearerToken, null, out code, out sessionId, RemainingBudgetMs(sw, budgetMs, cancellationToken), cancellationToken);
                string serverName = "open-computeruse", serverVersion = "", protocolVersion = "", rpcError = null, sample = "";
                if (code == 401 || code == 403)
                    return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_http_auth", code), sw);
                if (code < 200 || code >= 300 || !TryParseInitializeResult(initResp, 1, out serverName, out serverVersion, out protocolVersion, out rpcError, out sample))
                {
                    if (!string.IsNullOrEmpty(rpcError))
                        return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_protocol_rpc_error", rpcError), sw);
                    if (!string.IsNullOrEmpty(sample) && code >= 200 && code < 300)
                        return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_protocol_not_json", ShortenText(sample, 100)), sw);
                    return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_protocol_http_status", code), sw);
                }
                result.ServerName = serverName;
                result.ServerVersion = serverVersion;
                LogAgentTest(agentId, "http-init-ok", "protocol=" + protocolVersion + " server=" + FormatServerDisplay(serverName, serverVersion));

                try
                {
                    PostJsonRpc(url, "{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}", bearerToken, sessionId, out code, out sessionId, RemainingBudgetMs(sw, budgetMs, cancellationToken), cancellationToken);
                }
                catch (Exception) { /* notifications are fire-and-forget; 202/4xx on notification must not abort */ }

                string listResp = PostJsonRpc(url, "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\",\"params\":{}}", bearerToken, sessionId, out code, out sessionId, RemainingBudgetMs(sw, budgetMs, cancellationToken), cancellationToken);
                if (code < 200 || code >= 300 || !IsToolsListWithGetStatus(listResp))
                    return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_tools_check", I18n.T("agent.no_status").TrimEnd('\u3002', '.', ' ')), sw);

                string callResp = PostJsonRpc(url, "{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"get_status\",\"arguments\":{}}}", bearerToken, sessionId, out code, out sessionId, RemainingBudgetMs(sw, budgetMs, cancellationToken), cancellationToken);
                if (code == 200 && ValidStatusReply(callResp))
                {
                    result.Ok = true;
                    result.Category = LocalAgentTestCategory.None;
                    result.ElapsedMs = sw.ElapsedMilliseconds;
                    result.Message = I18n.F("agent.test_ok_msg", FormatServerDisplay(result.ServerName, result.ServerVersion), "get_status");
                    LogAgentTest(agentId, "http-ok", "elapsed_ms=" + result.ElapsedMs);
                    return result;
                }
                string callErr = ExtractJsonRpcErrorMessage(callResp);
                return MakeFailure(LocalAgentTestCategory.ProtocolMismatch,
                    I18n.F("agent.fail_tools_check", string.IsNullOrEmpty(callErr) ? ("HTTP " + code) : callErr), sw);
            }
            catch (WebException ex)
            {
                var resp = ex.Response as HttpWebResponse;
                if (resp != null)
                {
                    int c = (int)resp.StatusCode;
                    resp.Close();
                    LogAgentTest(agentId, "http-web-exception", "status=" + c);
                    if (c == 401 || c == 403)
                        return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_http_auth", c), sw);
                    return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_protocol_http_status", c), sw);
                }
                LogAgentTest(agentId, "http-connect-fail", SanitizeLogText(ex.Message));
                if (ex.Status == WebExceptionStatus.Timeout)
                    return MakeFailure(LocalAgentTestCategory.HandshakeTimeout, I18n.F("agent.fail_http_timeout", url), sw);
                return MakeFailure(LocalAgentTestCategory.InstanceConflict, I18n.F("agent.fail_conflict_port", url), sw);
            }
            catch (OperationCanceledException)
            {
                return MakeFailure(LocalAgentTestCategory.HandshakeTimeout, I18n.F("agent.fail_http_timeout", url), sw);
            }
            catch (Exception ex)
            {
                LogAgentTest(agentId, "http-exception", ex.GetType().Name + ": " + SanitizeLogText(ex.Message));
                return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_unexpected", ex.Message), sw);
            }
        }

        private static string PostJsonRpc(string url, string body, string bearerToken, string sessionId, out int statusCode, out string outSessionId)
        {
            return PostJsonRpc(url, body, bearerToken, sessionId, out statusCode, out outSessionId, 8000);
        }

        private static string PostJsonRpc(string url, string body, string bearerToken, string sessionId, out int statusCode, out string outSessionId, int timeoutMs)
        {
            return PostJsonRpc(url, body, bearerToken, sessionId, out statusCode, out outSessionId, timeoutMs, CancellationToken.None);
        }

        private static string PostJsonRpc(string url, string body, string bearerToken, string sessionId, out int statusCode, out string outSessionId, int timeoutMs, CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();
            var req = (HttpWebRequest)WebRequest.Create(url);
            req.Method = "POST";
            req.AllowAutoRedirect = false;
            req.ContentType = "application/json";
            req.Accept = "application/json, text/event-stream";
            req.Headers["Authorization"] = "Bearer " + bearerToken;
            req.Timeout = Math.Max(300, timeoutMs);
            req.ReadWriteTimeout = Math.Max(300, timeoutMs);
            if (!string.IsNullOrEmpty(sessionId))
                req.Headers["Mcp-Session-Id"] = sessionId;
            byte[] data = Utf8NoBom.GetBytes(body);
            req.ContentLength = data.Length;
            using (cancellationToken.Register(delegate { try { req.Abort(); } catch (Exception) { } }))
            {
                try
                {
                    using (var s = req.GetRequestStream()) s.Write(data, 0, data.Length);
                    using (var resp = (HttpWebResponse)req.GetResponse())
                    using (var r = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                    {
                        statusCode = (int)resp.StatusCode;
                        outSessionId = resp.Headers["Mcp-Session-Id"] ?? sessionId;
                        return r.ReadToEnd();
                    }
                }
                catch (WebException)
                {
                    if (cancellationToken.IsCancellationRequested)
                        throw new OperationCanceledException(cancellationToken);
                    throw;
                }
            }
        }

        private static readonly object StdioInputEncodingLock = new object();

        private static void EnsureBomlessConsoleInputEncoding()
        {
            // .NET Framework Process creates its stdin StreamWriter with Console.InputEncoding and writes
            // that encoding's preamble into the child pipe during Process.Start(), even if we never call
            // Write on StandardInput. When Console.InputEncoding is BOM-emitting UTF-8, the 3-byte EF BB BF
            // preamble corrupts the first NDJSON line (MCP initialize) and stdio servers silently drop it.
            // Configure BOM-less UTF-8 before starting the child process so the preamble length is zero.
            lock (StdioInputEncodingLock)
            {
                try
                {
                    Encoding cur = Console.InputEncoding;
                    if (cur == null || cur.GetPreamble().Length > 0)
                        Console.InputEncoding = new UTF8Encoding(false);
                }
                catch (Exception ex)
                {
                    LogAgentTest(null, "stdin-encoding-warn", SanitizeLogText(ex.Message));
                }
            }
        }

        internal static LocalAgentOpResult ProbeStdio(string command, string[] args)
        {
            return ProbeStdio(command, args, null, ProbeBudgetMs, CancellationToken.None);
        }

        internal static LocalAgentOpResult ProbeStdio(string command, string[] args, string agentId, long budgetMs,
            CancellationToken cancellationToken, Dictionary<string, object> profileEnvironment = null)
        {
            var result = new LocalAgentOpResult { Category = LocalAgentTestCategory.None };
            var sw = Stopwatch.StartNew();
            if (string.IsNullOrWhiteSpace(command))
                return MakeFailure(LocalAgentTestCategory.UvxMissing, I18n.T("agent.fail_uvx_not_found"), sw);
            if (!File.Exists(command))
                return MakeFailure(LocalAgentTestCategory.UvxMissing, I18n.F("agent.fail_uvx_path_invalid", command), sw);
            string[] effectiveArgs = (args != null && args.Length > 0) ? args : StdioArgs;

            string homeDir = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            var psi = new ProcessStartInfo
            {
                FileName = command,
                Arguments = JoinArgs(effectiveArgs),
                WorkingDirectory = Directory.Exists(homeDir) ? homeDir : Path.GetDirectoryName(command),
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = new UTF8Encoding(false),
                StandardErrorEncoding = Encoding.UTF8
            };
            RemoveInheritedCredentials(psi);
            try
            {
                psi.EnvironmentVariables.Remove("PYTHONPATH");
                psi.EnvironmentVariables.Remove("PYTHONHOME");
                psi.EnvironmentVariables.Remove("PYTHONSTARTUP");
            }
            catch (Exception) { }
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            if (profileEnvironment != null)
                foreach (var pair in profileEnvironment) psi.EnvironmentVariables[pair.Key] = (string)pair.Value;
            ApplyLocalAgentUvProbeEnvironment(psi, command, effectiveArgs, agentId);

            var stderrLines = new List<string>();
            var stderrLock = new object();
            Process proc = null;
            try
            {
                proc = new Process { StartInfo = psi, EnableRaisingEvents = true };
                proc.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
                {
                    if (string.IsNullOrEmpty(e.Data)) return;
                    string clean = SanitizeLogText(e.Data);
                    lock (stderrLock)
                    {
                        if (stderrLines.Count < 600) stderrLines.Add(clean);
                    }
                };

                try
                {
                    EnsureBomlessConsoleInputEncoding();
                    if (!proc.Start() || proc == null)
                        return MakeFailure(LocalAgentTestCategory.ProcessStartFailed, I18n.F("agent.fail_process_start", command, I18n.T("agent.state_error")), sw);
                }
                catch (Exception startEx)
                {
                    LogAgentTest(agentId, "stdio-start-fail", startEx.GetType().Name + ": " + SanitizeLogText(startEx.Message));
                    return MakeFailure(LocalAgentTestCategory.ProcessStartFailed, I18n.F("agent.fail_process_start", command, startEx.Message), sw);
                }

                proc.BeginErrorReadLine();
                LogAgentTest(agentId, "stdio-started", "pid=" + proc.Id + " command=" + command + " args=" + SanitizeLogText(psi.Arguments));

                string initBody = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"ocu-console-probe\",\"version\":\"4.6.3\"}}}";
                try { proc.StandardInput.WriteLine(initBody); proc.StandardInput.Flush(); }
                catch (Exception writeEx)
                {
                    return ClassifyStdioExitOrIo(proc, stderrLines, stderrLock, agentId, sw,
                        LocalAgentTestCategory.ProcessStartFailed, I18n.F("agent.fail_unexpected", writeEx.Message));
                }

                Task<string> pendingRead = null;
                bool timedOut = false;
                string initLine = null;
                string lastSample = "";
                string serverName, serverVersion, protocolVersion, rpcError, parseSample;
                int nonMatching = 0;
                bool initOk = false;
                while (true)
                {
                    int rem = RemainingBudgetMs(sw, budgetMs, cancellationToken);
                    if (rem <= 0) { timedOut = true; break; }
                    initLine = ReadStdioLineWithDeadline(proc.StandardOutput, ref pendingRead, rem, cancellationToken, out timedOut);
                    if (initLine == null)
                    {
                        if (!timedOut) { try { proc.WaitForExit(300); } catch (Exception) { } }
                        break;
                    }
                    string trimmed = initLine.Trim();
                    if (trimmed.Length == 0) continue;
                    if (trimmed.StartsWith("{", StringComparison.Ordinal))
                    {
                        if (TryParseInitializeResult(trimmed, 1, out serverName, out serverVersion, out protocolVersion, out rpcError, out parseSample))
                        {
                            result.ServerName = serverName;
                            result.ServerVersion = serverVersion;
                            initOk = true;
                            LogAgentTest(agentId, "stdio-init-ok", "protocol=" + protocolVersion + " server=" + FormatServerDisplay(serverName, serverVersion));
                            break;
                        }
                        if (!string.IsNullOrEmpty(rpcError))
                            return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_protocol_rpc_error", rpcError), sw);
                        if (!string.IsNullOrEmpty(parseSample))
                            lastSample = parseSample;
                        nonMatching++;
                        if (nonMatching >= 5 && RemainingBudgetMs(sw, budgetMs, cancellationToken) > 500)
                            return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_protocol_not_json", ShortenText(lastSample, 100)), sw);
                    }
                    else
                    {
                        lastSample = trimmed;
                        nonMatching++;
                        if (nonMatching >= 5)
                            return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_protocol_not_json", ShortenText(lastSample, 100)), sw);
                    }
                }

                if (!initOk)
                {
                    string tail, rawTail;
                    lock (stderrLock) { rawTail = StderrTail(stderrLines, 8, 1200); tail = ShortenText(StderrTail(stderrLines, 3, 240), 180); }
                    if (IsHotkeyConflictStderr(rawTail)) return MakeFailure(LocalAgentTestCategory.InstanceConflict, I18n.T("agent.fail_conflict_hotkey"), sw);
                    if (IsPortOrLockConflictStderr(rawTail)) return MakeFailure(LocalAgentTestCategory.InstanceConflict, I18n.F("agent.fail_conflict_port_detail", ShortenText(tail, 160)), sw);
                    if (!timedOut || proc.HasExited)
                    {
                        int exitCode = -1;
                        try { if (proc.HasExited) exitCode = proc.ExitCode; } catch (Exception) { }
                        string reason = string.IsNullOrEmpty(tail) ? I18n.T("agent.fail_no_stderr_hint") : tail;
                        return MakeFailure(LocalAgentTestCategory.ProcessStartFailed, I18n.F("agent.fail_process_exit", (exitCode >= 0 ? exitCode.ToString() : "-"), reason), sw);
                    }
                    string activity = ShortenText(LastNonEmptyLine(rawTail), 120);
                    if (string.IsNullOrEmpty(activity)) activity = lastSample.Length > 120 ? lastSample.Substring(0, 120) : lastSample;
                    if (LooksLikeUvPreparing(rawTail))
                        return MakeFailure(LocalAgentTestCategory.HandshakeTimeout, I18n.F("agent.fail_handshake_timeout_uv", string.IsNullOrEmpty(activity) ? "-" : activity), sw);
                    return MakeFailure(LocalAgentTestCategory.HandshakeTimeout, I18n.F("agent.fail_handshake_timeout", string.IsNullOrEmpty(activity) ? I18n.T("agent.fail_waiting_silently") : activity), sw);
                }

                proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}");
                proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\",\"params\":{}}");
                proc.StandardInput.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"get_status\",\"arguments\":{}}}");
                proc.StandardInput.Flush();

                bool toolsOk = false, statusOk = false;
                string listErrorSample = "";
                while (!(toolsOk && statusOk))
                {
                    if (!string.IsNullOrEmpty(listErrorSample))
                        return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_tools_check", listErrorSample.TrimEnd('\u3002', '.', ' ')), sw);
                    int rem = RemainingBudgetMs(sw, budgetMs, cancellationToken);
                    if (rem <= 0)
                    {
                        LogAgentTest(agentId, "stdio-tools-timeout", "tools_ok=" + toolsOk + " status_ok=" + statusOk);
                        return MakeFailure(LocalAgentTestCategory.HandshakeTimeout, I18n.F("agent.fail_tools_timeout", DefaultTestTimeoutSeconds), sw);
                    }
                    string line = ReadStdioLineWithDeadline(proc.StandardOutput, ref pendingRead, rem, cancellationToken, out timedOut);
                    if (line == null)
                    {
                        if (!timedOut)
                        {
                            try { proc.WaitForExit(300); } catch (Exception) { }
                            string tail, rawTail;
                            lock (stderrLock) { rawTail = StderrTail(stderrLines, 8, 1200); tail = ShortenText(StderrTail(stderrLines, 3, 240), 180); }
                            if (IsHotkeyConflictStderr(rawTail)) return MakeFailure(LocalAgentTestCategory.InstanceConflict, I18n.T("agent.fail_conflict_hotkey"), sw);
                            int exitCode = -1;
                            try { if (proc.HasExited) exitCode = proc.ExitCode; } catch (Exception) { }
                            return MakeFailure(LocalAgentTestCategory.ProcessStartFailed, I18n.F("agent.fail_process_exit", (exitCode >= 0 ? exitCode.ToString() : "-"), string.IsNullOrEmpty(tail) ? I18n.T("agent.fail_no_stderr_hint") : tail), sw);
                        }
                        LogAgentTest(agentId, "stdio-tools-timeout", "tools_ok=" + toolsOk + " status_ok=" + statusOk);
                        return MakeFailure(LocalAgentTestCategory.HandshakeTimeout, I18n.F("agent.fail_tools_timeout", DefaultTestTimeoutSeconds), sw);
                    }
                    string t = line.Trim();
                    if (t.Length == 0) continue;
                    bool isId2 = false;
                    if (t.StartsWith("{", StringComparison.Ordinal))
                    {
                        try
                        {
                            var rpcObj = ParseJsonObject(t);
                            object idVal;
                            if (rpcObj != null && rpcObj.TryGetValue("id", out idVal) && idVal != null)
                                isId2 = string.Equals(idVal.ToString(), "2", StringComparison.Ordinal);
                        }
                        catch (Exception) { }
                    }
                    if (isId2)
                    {
                        if (IsToolsListWithGetStatus(t)) toolsOk = true;
                        else
                        {
                            string errMsg = ExtractJsonRpcErrorMessage(t);
                            listErrorSample = string.IsNullOrEmpty(errMsg) ? I18n.T("agent.no_status") : errMsg;
                        }
                    }
                    else if (t.IndexOf("\"id\":3", StringComparison.Ordinal) >= 0 || t.IndexOf("\"id\": 3", StringComparison.Ordinal) >= 0 ||
                             t.IndexOf("\"id\":\"3\"", StringComparison.Ordinal) >= 0)
                    {
                        if (ValidStatusReply(t)) statusOk = true;
                        else
                        {
                            string errMsg = ExtractJsonRpcErrorMessage(t);
                            listErrorSample = string.IsNullOrEmpty(errMsg) ? "get_status isError" : errMsg;
                            return MakeFailure(LocalAgentTestCategory.ProtocolMismatch, I18n.F("agent.fail_tools_check", listErrorSample.TrimEnd('\u3002', '.', ' ')), sw);
                        }
                    }
                }

                result.Ok = true;
                result.Category = LocalAgentTestCategory.None;
                result.ElapsedMs = sw.ElapsedMilliseconds;
                result.Message = I18n.F("agent.test_ok_msg", FormatServerDisplay(result.ServerName, result.ServerVersion), "get_status");
                LogAgentTest(agentId, "stdio-ok", "elapsed_ms=" + result.ElapsedMs);
                return result;
            }
            catch (Exception ex)
            {
                LogAgentTest(agentId, "stdio-exception", ex.GetType().Name + ": " + SanitizeLogText(ex.Message));
                return MakeFailure(LocalAgentTestCategory.ProcessStartFailed, I18n.F("agent.fail_unexpected", ex.Message), sw);
            }
            finally
            {
                KillProcessTree(proc, agentId);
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
            if (obj == null) throw new InvalidDataException(I18n.T("agent.err_invalid_json_object"));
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
                    if (keyStart >= 0) throw new InvalidDataException(I18n.F("agent.err_duplicate_json_key", targetKey));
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
            throw new InvalidDataException(I18n.T("agent.err_unclosed_json_string"));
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
            if (c == '{' || c == '[') { int close = FindMatchingBrace(s, start); if (close < 0) throw new InvalidDataException(I18n.T("agent.err_unmatched_json_brace")); return close + 1; }
            if (c == '"') { int next; ReadJsonString(s, start, end, out next); return next; }
            int i = start;
            while (i < end && s[i] != ',' && s[i] != '}' && s[i] != ']' && !char.IsWhiteSpace(s[i])) i++;
            return i;
        }

        private static string JsonEscapeString(string value) { return new JavaScriptSerializer().Serialize(value ?? ""); }

        // ---------------- Surgical TOML editor ----------------

        private static readonly Regex TomlHeaderRe = new Regex(@"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$", RegexOptions.Compiled);

        private static bool IsTargetTomlMainHeader(string line, string serverKey)
        {
            var m = TomlHeaderRe.Match(line);
            if (!m.Success || string.IsNullOrEmpty(serverKey)) return false;
            string inner = m.Groups[1].Value.Trim();
            return string.Equals(inner, "mcp_servers." + serverKey, StringComparison.Ordinal) ||
                   string.Equals(inner, "mcp_servers.\"" + serverKey + "\"", StringComparison.Ordinal) ||
                   string.Equals(inner, "mcp_servers.'" + serverKey + "'", StringComparison.Ordinal);
        }

        private static string[] TargetTomlSubPrefixes(string serverKey)
        {
            return new[]
            {
                "mcp_servers." + serverKey + ".",
                "mcp_servers.\"" + serverKey + "\".",
                "mcp_servers.'" + serverKey + "'."
            };
        }

        private static bool IsTargetTomlSubHeader(string line, string serverKey)
        {
            var m = TomlHeaderRe.Match(line);
            if (!m.Success || string.IsNullOrEmpty(serverKey)) return false;
            string inner = m.Groups[1].Value.Trim();
            foreach (string prefix in TargetTomlSubPrefixes(serverKey))
                if (inner.StartsWith(prefix, StringComparison.Ordinal) && inner.Length > prefix.Length)
                    return true;
            return false;
        }

        private static bool IsTargetTomlSubTableHeader(string line, string serverKey, string subName)
        {
            var m = TomlHeaderRe.Match(line);
            if (!m.Success || string.IsNullOrEmpty(serverKey) || string.IsNullOrEmpty(subName)) return false;
            string inner = m.Groups[1].Value.Trim();
            foreach (string prefix in TargetTomlSubPrefixes(serverKey))
            {
                if (string.Equals(inner, prefix + subName, StringComparison.Ordinal) ||
                    string.Equals(inner, prefix + "\"" + subName + "\"", StringComparison.Ordinal) ||
                    string.Equals(inner, prefix + "'" + subName + "'", StringComparison.Ordinal))
                    return true;
            }
            return false;
        }

        private static bool IsTargetTomlHeader(string line, string serverKey)
        {
            return IsTargetTomlMainHeader(line, serverKey);
        }

        internal static bool InspectTomlEntry(string toml, string serverKey, out LocalAgentTransport transport)
        {
            transport = LocalAgentTransport.Stdio;
            if (string.IsNullOrWhiteSpace(toml)) return false;
            string[] lines = toml.Replace("\r\n", "\n").Split('\n');
            bool found = false, inMain = false;
            for (int i = 0; i < lines.Length; i++)
            {
                if (TomlHeaderRe.IsMatch(lines[i]))
                {
                    if (IsTargetTomlMainHeader(lines[i], serverKey)) { found = true; inMain = true; continue; }
                    if (IsTargetTomlSubHeader(lines[i], serverKey)) { inMain = false; continue; }
                    if (found) break;
                    inMain = false;
                    continue;
                }
                if (inMain && Regex.IsMatch(lines[i], @"^\s*url\s*="))
                    transport = LocalAgentTransport.LocalHttp;
            }
            return found;
        }

        internal static string UpsertTomlStdioSection(string toml, string serverKey, string command, string[] args)
        {
            return UpsertTomlStdioSection(toml, serverKey, command, args, null);
        }

        internal static string UpsertTomlStdioSection(string toml, string serverKey, string command, string[] args, Map env)
        {
            var argsSb = new StringBuilder("[");
            for (int i = 0; i < args.Length; i++) { if (i > 0) argsSb.Append(", "); argsSb.Append(TomlString(args[i])); }
            argsSb.Append("]");
            string section = "[mcp_servers." + serverKey + "]\ncommand = " + TomlString(command) + "\nargs = " + argsSb.ToString() + "\n";
            if (env != null && env.Count > 0)
            {
                section += "[mcp_servers." + serverKey + ".env]\n";
                var keys = new List<string>();
                foreach (string k in env.Keys) keys.Add(k);
                keys.Sort(StringComparer.Ordinal);
                foreach (string k in keys)
                    section += k + " = " + TomlString(env[k] as string ?? "") + "\n";
            }
            return ReplaceOrAppendTomlSection(toml, serverKey, section);
        }

        internal static string UpsertTomlHttpSection(string toml, string serverKey, string url, string localToken)
        {
            string section = "[mcp_servers." + serverKey + "]\nurl = " + TomlString(url) +
                "\nhttp_headers = { Authorization = " + TomlString("Bearer " + localToken) + " }\n";
            return ReplaceOrAppendTomlSection(toml, serverKey, section);
        }

        internal static bool TryExtractTomlSubSection(string toml, string serverKey, string subName, out string sectionBody)
        {
            sectionBody = null;
            if (string.IsNullOrWhiteSpace(toml)) return false;
            string[] lines = toml.Replace("\r\n", "\n").Split('\n');
            bool inSub = false;
            var sb = new StringBuilder();
            for (int i = 0; i < lines.Length; i++)
            {
                string line = lines[i];
                if (TomlHeaderRe.IsMatch(line))
                {
                    if (IsTargetTomlSubTableHeader(line, serverKey, subName)) { inSub = true; continue; }
                    if (inSub) break;
                    continue;
                }
                if (inSub) sb.AppendLine(line);
            }
            if (!inSub) return false;
            sectionBody = sb.ToString();
            return true;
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
                    if (IsTargetTomlMainHeader(lines[i], serverKey) || IsTargetTomlSubHeader(lines[i], serverKey))
                    {
                        if (!skipping && kept.Count > 0 && kept[kept.Count - 1].Trim().Length == 0) kept.RemoveAt(kept.Count - 1);
                        skipping = true;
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
            string text = value ?? "";
            if (text.IndexOf('\r') >= 0 || text.IndexOf('\n') >= 0 || text.IndexOf('\0') >= 0)
                throw new ArgumentException("Invalid control character in TOML string.", "value");
            return "\"" + text.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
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
