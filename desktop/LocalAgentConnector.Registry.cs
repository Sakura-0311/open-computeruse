using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Management;

namespace OpenComputerUseDesktop
{
    internal enum MultiInstanceMode
    {
        SingleDefaultOnly,
        UserDataDirConfig,
        IsolatedHomeConfig
    }

    internal enum StdioBindingTransport
    {
        ConfigEnvBlock,
        PrivateSecretFile
    }

    internal sealed class AgentRegistrySpec
    {
        public LocalAgentKind Kind;
        public string KindSlug;
        public string BackendClientType;
        public string DefaultDisplayName;
        public MultiInstanceMode InstanceMode;
        public StdioBindingTransport StdioBinding;
        public string StdioEnvKey;
        public string[] ProcessNames;
        public string[] CliBinaryNames;
        public bool RequireCliToDetect;
        public string[] EnvHomeVars;
        public string OcuHomesEnvVar;
        public string OcuRootsEnvVar;
        public string ConfigRelativePath;
        public string[] MarkerRelativePaths;
        public string StandardUserDataSubPath;
        public bool SupportsRename;
        public bool SupportsManualAdd;
    }

    internal sealed class AgentRegistryProcessSnapshot
    {
        public Dictionary<string, List<string>> CommandsBySlug = new Dictionary<string, List<string>>(StringComparer.OrdinalIgnoreCase);
        public bool ProcessStateKnown = true;
        public bool WmiAttempted;
    }

    internal static class AgentRegistry
    {
        private static readonly HashSet<string> InstanceSlugSet = new HashSet<string>(StringComparer.Ordinal)
        {
            "antigravity", "codex", "claude-code", "cursor", "windsurf", "trae", "trae-cn",
            "qoder", "qoder-cn", "vscode", "opencode", "workbuddy", "codebuddy", "gemini-cli",
            "kimi-code", "continue", "zed", "cline", "roo-code"
        };

        private static readonly List<AgentRegistrySpec> Specs = BuildSpecs();
        private static readonly Dictionary<LocalAgentKind, AgentRegistrySpec> ByKind = IndexByKind(Specs);
        private static readonly Dictionary<string, AgentRegistrySpec> BySlug = IndexBySlug(Specs);

        internal static List<AgentRegistrySpec> All { get { return Specs; } }

        internal static bool IsSupportedInstanceSlug(string kindSlug)
        {
            return kindSlug != null && InstanceSlugSet.Contains(kindSlug);
        }

        internal static AgentRegistrySpec Find(LocalAgentKind kind)
        {
            AgentRegistrySpec spec;
            return ByKind.TryGetValue(kind, out spec) ? spec : null;
        }

        internal static AgentRegistrySpec FindBySlug(string slug)
        {
            AgentRegistrySpec spec;
            return slug != null && BySlug.TryGetValue(slug, out spec) ? spec : null;
        }

        private static Dictionary<LocalAgentKind, AgentRegistrySpec> IndexByKind(List<AgentRegistrySpec> list)
        {
            var map = new Dictionary<LocalAgentKind, AgentRegistrySpec>();
            foreach (var spec in list) map[spec.Kind] = spec;
            return map;
        }

        private static Dictionary<string, AgentRegistrySpec> IndexBySlug(List<AgentRegistrySpec> list)
        {
            var map = new Dictionary<string, AgentRegistrySpec>(StringComparer.Ordinal);
            foreach (var spec in list) map[spec.KindSlug] = spec;
            return map;
        }

        private static string[] Empty { get { return new string[0]; } }

        private static AgentRegistrySpec Spec(
            LocalAgentKind kind, string slug, string clientType, string name,
            MultiInstanceMode mode, StdioBindingTransport binding, string envKey,
            string[] processNames, string[] cliNames, string configRel, string[] markers,
            string[] envVars, string ocuHomes, string ocuRoots, string userDataSub,
            bool requireCli, bool rename, bool manual)
        {
            return new AgentRegistrySpec
            {
                Kind = kind,
                KindSlug = slug,
                BackendClientType = clientType,
                DefaultDisplayName = name,
                InstanceMode = mode,
                StdioBinding = binding,
                StdioEnvKey = envKey,
                ProcessNames = processNames ?? Empty,
                CliBinaryNames = cliNames ?? Empty,
                RequireCliToDetect = requireCli,
                EnvHomeVars = envVars ?? Empty,
                OcuHomesEnvVar = ocuHomes,
                OcuRootsEnvVar = ocuRoots,
                ConfigRelativePath = configRel,
                MarkerRelativePaths = markers ?? Empty,
                StandardUserDataSubPath = userDataSub,
                SupportsRename = rename,
                SupportsManualAdd = manual
            };
        }

        private static List<AgentRegistrySpec> BuildSpecs()
        {
            var list = new List<AgentRegistrySpec>();
            list.Add(Spec(LocalAgentKind.Antigravity, "antigravity", "antigravity", "Antigravity",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "Antigravity" }, new string[0], @".gemini\config\mcp_config.json",
                new[] { @".gemini\antigravity", @".gemini\config\mcp_config.json" },
                new string[0], "OCU_ANTIGRAVITY_HOMES", "OCU_ANTIGRAVITY_ROOTS", @"Antigravity", false, true, true));
            list.Add(Spec(LocalAgentKind.Codex, "codex", "codex", "Codex",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, null,
                new[] { "codex" }, new[] { "codex" }, "config.toml",
                new[] { "config.toml", "auth.json", "sessions" },
                new[] { "CODEX_HOME" }, "OCU_CODEX_HOMES", "OCU_CODEX_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.ClaudeCode, "claude-code", "claude", "Claude Code",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.PrivateSecretFile, null,
                new[] { "claude" }, new[] { "claude" }, ".claude.json",
                new[] { ".claude.json", ".claude" },
                new[] { "CLAUDE_CONFIG_DIR" }, "OCU_CLAUDE_HOMES", "OCU_CLAUDE_ROOTS", null, true, true, true));
            list.Add(Spec(LocalAgentKind.Cursor, "cursor", "cursor", "Cursor",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "Cursor" }, new[] { "cursor" }, @".cursor\mcp.json",
                new[] { @".cursor\mcp.json", @".cursor\extensions", ".cursor" },
                new string[0], "OCU_CURSOR_HOMES", "OCU_CURSOR_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.Windsurf, "windsurf", "windsurf", "Windsurf",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "Windsurf" }, new[] { "windsurf" }, @".codeium\windsurf\mcp_config.json",
                new[] { @".codeium\windsurf\mcp_config.json", @".codeium\windsurf" },
                new string[0], "OCU_WINDSURF_HOMES", "OCU_WINDSURF_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.Trae, "trae", "trae", "Trae",
                MultiInstanceMode.UserDataDirConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "Trae" }, new[] { "trae" }, @"User\mcp.json",
                new[] { @"User\mcp.json", @"User\settings.json" },
                new string[0], "OCU_TRAE_HOMES", "OCU_TRAE_ROOTS", @"Trae", false, true, true));
            list.Add(Spec(LocalAgentKind.TraeCN, "trae-cn", "trae_cn", "Trae CN",
                MultiInstanceMode.UserDataDirConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "Trae CN" }, new[] { "trae-cn" }, @"User\mcp.json",
                new[] { @"User\mcp.json", @"User\settings.json" },
                new string[0], "OCU_TRAE_CN_HOMES", "OCU_TRAE_CN_ROOTS", @"Trae CN", false, true, true));
            list.Add(Spec(LocalAgentKind.Qoder, "qoder", "qoder", "Qoder",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "Qoder" }, new[] { "qoder", "qodercli" }, "settings.json",
                new[] { "settings.json" },
                new[] { "QODER_HOME" }, "OCU_QODER_HOMES", "OCU_QODER_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.QoderCN, "qoder-cn", "qoder_cn", "Qoder CN",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "Qoder CN" }, new[] { "qoderclicn", "qodercn", "qoder-cn" }, "settings.json",
                new[] { "settings.json" },
                new[] { "QODER_HOME" }, "OCU_QODER_CN_HOMES", "OCU_QODER_CN_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.VSCode, "vscode", "vscode", "VS Code (Copilot Agent)",
                MultiInstanceMode.UserDataDirConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "Code" }, new[] { "code" }, @"User\mcp.json",
                new[] { @"User\mcp.json", @"User\settings.json" },
                new string[0], "OCU_VSCODE_HOMES", "OCU_VSCODE_ROOTS", @"Code", false, true, true));
            list.Add(Spec(LocalAgentKind.OpenCode, "opencode", "opencode", "OpenCode",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "environment",
                new[] { "opencode" }, new[] { "opencode" }, "opencode.json",
                new[] { "opencode.json", "opencode.jsonc" },
                new[] { "OPENCODE_CONFIG_DIR" }, "OCU_OPENCODE_HOMES", "OCU_OPENCODE_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.WorkBuddy, "workbuddy", "workbuddy", "WorkBuddy",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "WorkBuddy" }, new[] { "workbuddy" }, "mcp.json",
                new[] { "mcp.json" },
                new string[0], "OCU_WORKBUDDY_HOMES", "OCU_WORKBUDDY_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.CodeBuddy, "codebuddy", "codebuddy", "CodeBuddy",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "CodeBuddy" }, new[] { "codebuddy" }, "mcp.json",
                new[] { "mcp.json" },
                new string[0], "OCU_CODEBUDDY_HOMES", "OCU_CODEBUDDY_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.GeminiCli, "gemini-cli", "gemini", "Gemini CLI",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "gemini" }, new[] { "gemini" }, "settings.json",
                new[] { "settings.json", "extensions" },
                new[] { "GEMINI_CLI_HOME" }, "OCU_GEMINI_HOMES", "OCU_GEMINI_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.KimiCode, "kimi-code", "kimi_code", "Kimi Code",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "kimi-code" }, new[] { "kimi-code", "kimi" }, "mcp.json",
                new[] { "mcp.json" },
                new[] { "KIMI_CODE_HOME" }, "OCU_KIMI_HOMES", "OCU_KIMI_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.Continue, "continue", "continue", "Continue",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new string[0], new[] { "continue" }, @"mcpServers\open-computeruse.yaml",
                new[] { @"mcpServers\open-computeruse.yaml", "config.json", "config.yaml", ".continuerc.json" },
                new[] { "CONTINUE_HOME" }, "OCU_CONTINUE_HOMES", "OCU_CONTINUE_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.Zed, "zed", "zed", "Zed",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new[] { "Zed" }, new[] { "zed" }, "settings.json",
                new[] { "settings.json" },
                new string[0], "OCU_ZED_HOMES", "OCU_ZED_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.Cline, "cline", "cline", "Cline",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new string[0], new string[0], @"settings\cline_mcp_settings.json",
                new[] { @"settings\cline_mcp_settings.json", "settings" },
                new string[0], "OCU_CLINE_HOMES", "OCU_CLINE_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.RooCode, "roo-code", "roo_code", "Roo Code",
                MultiInstanceMode.IsolatedHomeConfig, StdioBindingTransport.ConfigEnvBlock, "env",
                new string[0], new string[0], @"settings\mcp_settings.json",
                new[] { @"settings\mcp_settings.json", "settings" },
                new string[0], "OCU_ROO_HOMES", "OCU_ROO_ROOTS", null, false, true, true));
            list.Add(Spec(LocalAgentKind.Dsh, "dsh", "dsh", "DeepSeek Harness",
                MultiInstanceMode.SingleDefaultOnly, StdioBindingTransport.ConfigEnvBlock, null,
                new[] { "dsh" }, new[] { "dsh" }, @"profiles\desktop\cordis.patch.yml",
                new[] { @"profiles\desktop\cordis.patch.yml" },
                new[] { "DSH_HOME" }, null, null, null, false, false, false));
            return list;
        }
    }

    internal static partial class LocalAgentConnector
    {
        private sealed class RegistryCandidate
        {
            public string IsolationRoot;
            public string UserDataDir;
            public string Alias;
            public string SavedDisplayName;
            public bool Manual;
            public bool Live;
        }

        private sealed class UnboundCandidate
        {
            public string DataDir;
            public bool Live;
        }

        internal static AgentRegistrySpec GetAgentRegistrySpec(LocalAgentKind kind)
        {
            return AgentRegistry.Find(kind);
        }

        internal static AgentRegistrySpec GetAgentRegistrySpec(string kindSlug)
        {
            return AgentRegistry.FindBySlug(kindSlug);
        }

        internal static string ExtractUserDataDirArgument(string commandLine)
        {
            return AntigravityDataArgument(commandLine);
        }

        private static string NormalizeImageStem(string name)
        {
            if (string.IsNullOrWhiteSpace(name)) return "";
            string file = Path.GetFileName(name.Trim().Trim('"'));
            if (file.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)) file = file.Substring(0, file.Length - 4);
            return file;
        }

        internal static Dictionary<string, List<string>> BucketProcessRowsByImageName(
            IEnumerable<KeyValuePair<string, string>> rows, IEnumerable<string> processNames)
        {
            var buckets = new Dictionary<string, List<string>>(StringComparer.OrdinalIgnoreCase);
            var allowed = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string name in processNames ?? new string[0])
            {
                string stem = NormalizeImageStem(name);
                if (stem.Length == 0 || !allowed.Add(stem)) continue;
                buckets[stem] = new List<string>();
            }
            foreach (var pair in rows ?? new List<KeyValuePair<string, string>>())
            {
                string stem = NormalizeImageStem(pair.Key);
                if (!allowed.Contains(stem) || string.IsNullOrWhiteSpace(pair.Value)) continue;
                List<string> bucket;
                if (!buckets.TryGetValue(stem, out bucket))
                {
                    bucket = new List<string>();
                    buckets[stem] = bucket;
                }
                bucket.Add(pair.Value);
            }
            return buckets;
        }

        // Precheck live image names before issuing a single bucketed WMI query (Bug #11).
        internal static AgentRegistryProcessSnapshot CollectRegistryProcessSnapshot()
        {
            var snapshot = new AgentRegistryProcessSnapshot();
            var specs = new List<AgentRegistrySpec>();
            var stems = new List<string>();
            var seenStems = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var spec in AgentRegistry.All)
            {
                if (spec.ProcessNames.Length == 0) continue;
                specs.Add(spec);
                foreach (string p in spec.ProcessNames)
                {
                    string stem = NormalizeImageStem(p);
                    if (stem.Length > 0 && seenStems.Add(stem)) stems.Add(stem);
                }
            }

            var aliveStems = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string stem in stems)
            {
                try
                {
                    var processes = Process.GetProcessesByName(stem);
                    foreach (var process in processes) process.Dispose();
                    if (processes.Length > 0) aliveStems.Add(stem);
                }
                catch (Exception) { snapshot.ProcessStateKnown = false; }
            }
            if (aliveStems.Count == 0) return snapshot;

            foreach (var spec in specs)
            {
                bool anyAlive = false;
                foreach (string p in spec.ProcessNames)
                    if (aliveStems.Contains(NormalizeImageStem(p))) { anyAlive = true; break; }
                if (anyAlive) snapshot.CommandsBySlug[spec.KindSlug] = new List<string>();
            }
            if (snapshot.CommandsBySlug.Count == 0) return snapshot;

            var requestedNames = new List<string>();
            foreach (string stem in aliveStems) requestedNames.Add("'" + stem.Replace("'", "''") + ".exe'");

            snapshot.WmiAttempted = true;
            var rows = new List<KeyValuePair<string, string>>();
            try
            {
                int session;
                using (var current = Process.GetCurrentProcess()) session = current.SessionId;
                string query = "SELECT Name, CommandLine FROM Win32_Process WHERE SessionId=" + session +
                    " AND Name IN (" + string.Join(", ", requestedNames.ToArray()) + ")";
                using (var search = new ManagementObjectSearcher(query))
                {
                    search.Options.Timeout = TimeSpan.FromSeconds(2);
                    using (var results = search.Get())
                    {
                        foreach (ManagementBaseObject row in results)
                        {
                            using (row)
                            {
                                string imageName = row["Name"] as string;
                                string commandLine = row["CommandLine"] as string;
                                if (string.IsNullOrEmpty(imageName) || string.IsNullOrEmpty(commandLine))
                                {
                                    snapshot.ProcessStateKnown = false;
                                    continue;
                                }
                                rows.Add(new KeyValuePair<string, string>(imageName, commandLine));
                            }
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                snapshot.ProcessStateKnown = false;
                Trace.WriteLine("Registry process discovery: " + ex.GetType().Name);
                return snapshot;
            }

            foreach (var spec in specs)
            {
                List<string> existing;
                if (!snapshot.CommandsBySlug.TryGetValue(spec.KindSlug, out existing)) continue;
                var buckets = BucketProcessRowsByImageName(rows, spec.ProcessNames);
                foreach (var pair in buckets) existing.AddRange(pair.Value);
            }
            return snapshot;
        }

        internal static string DefaultInstanceIsolationRoot(AgentRegistrySpec spec, string home, string local, string roaming, string dshHome, string kimiHome)
        {
            switch (spec.Kind)
            {
                case LocalAgentKind.Codex: return NormalProfilePath(Path.Combine(home, ".codex"));
                case LocalAgentKind.ClaudeCode:
                case LocalAgentKind.Cursor:
                case LocalAgentKind.Windsurf: return NormalProfilePath(home);
                case LocalAgentKind.Trae: return NormalProfilePath(Path.Combine(roaming, "Trae"));
                case LocalAgentKind.TraeCN: return NormalProfilePath(Path.Combine(roaming, "Trae CN"));
                case LocalAgentKind.VSCode: return NormalProfilePath(Path.Combine(roaming, "Code"));
                case LocalAgentKind.Qoder: return NormalProfilePath(Path.Combine(home, ".qoder"));
                case LocalAgentKind.QoderCN: return NormalProfilePath(Path.Combine(home, ".qoder-cn"));
                case LocalAgentKind.OpenCode: return NormalProfilePath(Path.Combine(home, ".config", "opencode"));
                case LocalAgentKind.WorkBuddy: return NormalProfilePath(Path.Combine(home, ".workbuddy"));
                case LocalAgentKind.CodeBuddy: return NormalProfilePath(Path.Combine(home, ".codebuddy"));
                case LocalAgentKind.GeminiCli: return NormalProfilePath(Path.Combine(home, ".gemini"));
                case LocalAgentKind.KimiCode: return NormalProfilePath(string.IsNullOrWhiteSpace(kimiHome) ? Path.Combine(home, ".kimi-code") : kimiHome);
                case LocalAgentKind.Continue: return NormalProfilePath(Path.Combine(home, ".continue"));
                case LocalAgentKind.Zed: return NormalProfilePath(Path.Combine(roaming, "Zed"));
                case LocalAgentKind.Cline: return NormalProfilePath(Path.Combine(roaming, @"Code\User\globalStorage\saoudrizwan.claude-dev"));
                case LocalAgentKind.RooCode: return NormalProfilePath(Path.Combine(roaming, @"Code\User\globalStorage\rooveterinaryinc.roo-cline"));
                case LocalAgentKind.Dsh: return NormalProfilePath(string.IsNullOrWhiteSpace(dshHome) ? Path.Combine(home, ".dsh") : dshHome);
                default: return NormalProfilePath(home);
            }
        }

        internal static string InstanceConfigPathForRoot(AgentRegistrySpec spec, string isolationRoot)
        {
            if (spec == null || isolationRoot == null) return null;
            string config = Path.Combine(isolationRoot, spec.ConfigRelativePath);
            if (spec.Kind == LocalAgentKind.OpenCode && !File.Exists(config) && File.Exists(config + "c"))
                return config + "c";
            return config;
        }

        private static bool MarkerPathExists(string root, string relative)
        {
            if (string.IsNullOrEmpty(root) || string.IsNullOrEmpty(relative)) return false;
            string full = Path.Combine(root, relative);
            return File.Exists(full) || Directory.Exists(full);
        }

        internal static bool HasInstanceMarker(AgentRegistrySpec spec, string isolationRoot)
        {
            if (spec == null || isolationRoot == null) return false;
            foreach (string marker in spec.MarkerRelativePaths)
                if (MarkerPathExists(isolationRoot, marker)) return true;
            return false;
        }

        private static string SpecCliPath(AgentRegistrySpec spec, string home, string local, string roaming, string pathEnv)
        {
            string programs = string.IsNullOrEmpty(local) ? "" : Path.Combine(local, "Programs");
            if (spec.Kind == LocalAgentKind.ClaudeCode) return FindClaudeCliPath(home, roaming, pathEnv);
            foreach (string binary in spec.CliBinaryNames)
            {
                string found = Cli(binary, pathEnv);
                if (!string.IsNullOrEmpty(found)) return found;
            }
            if (spec.Kind == LocalAgentKind.VSCode && !string.IsNullOrEmpty(programs))
                return Cli("code", Path.Combine(programs, @"Microsoft VS Code\bin"));
            if (spec.Kind == LocalAgentKind.OpenCode && !string.IsNullOrEmpty(programs))
            {
                string bundled = Path.Combine(programs, @"@opencode-aidesktop\resources\opencode-cli.exe");
                if (File.Exists(bundled)) return bundled;
            }
            return null;
        }

        private static bool DefaultInstancePresent(AgentRegistrySpec spec, string defaultRoot, string cli, string home, string local, string roaming)
        {
            if (string.IsNullOrEmpty(defaultRoot)) return false;
            string config = InstanceConfigPathForRoot(spec, defaultRoot);
            if (!string.IsNullOrEmpty(config) && File.Exists(config)) return true;
            if (spec.Kind == LocalAgentKind.OpenCode && File.Exists(config + "c")) return true;
            if (!string.IsNullOrEmpty(cli)) return true;
            if (HasInstanceMarker(spec, defaultRoot)) return true;
            string configDir = !string.IsNullOrEmpty(config) ? Path.GetDirectoryName(config) : null;
            string normConfigDir = NormalProfilePath(configDir);
            string normHome = NormalProfilePath(home);
            if (spec.Kind != LocalAgentKind.GeminiCli && !string.IsNullOrEmpty(normConfigDir) &&
                !ProfileComparer.Equals(normConfigDir, normHome) && Directory.Exists(configDir)) return true;
            string programs = string.IsNullOrEmpty(local) ? "" : Path.Combine(local, "Programs");
            switch (spec.Kind)
            {
                case LocalAgentKind.Cursor: return Directory.Exists(Path.Combine(programs, "cursor"));
                case LocalAgentKind.Windsurf: return Directory.Exists(Path.Combine(programs, "Windsurf"));
                case LocalAgentKind.Trae: return Directory.Exists(Path.Combine(programs, "Trae")) || Directory.Exists(Path.Combine(home, ".trae"));
                case LocalAgentKind.TraeCN: return Directory.Exists(Path.Combine(programs, "Trae CN")) || Directory.Exists(Path.Combine(home, ".trae-cn"));
                case LocalAgentKind.VSCode: return Directory.Exists(Path.Combine(programs, "Microsoft VS Code"));
                case LocalAgentKind.OpenCode: return Directory.Exists(Path.Combine(programs, "@opencode-aidesktop"));
                case LocalAgentKind.WorkBuddy: return Directory.Exists(Path.Combine(programs, "WorkBuddy")) || Directory.Exists(Path.Combine(roaming, "WorkBuddy"));
                case LocalAgentKind.CodeBuddy: return Directory.Exists(Path.Combine(programs, "CodeBuddy")) || Directory.Exists(Path.Combine(roaming, "CodeBuddy"));
                case LocalAgentKind.Zed: return Directory.Exists(Path.Combine(programs, "Zed"));
                case LocalAgentKind.Continue: return Directory.Exists(Path.Combine(roaming, @"Code\User\globalStorage\continue.continue"));
                default: return false;
            }
        }

        private static string[] SubHomeFoldersFor(AgentRegistrySpec spec)
        {
            switch (spec.Kind)
            {
                case LocalAgentKind.Codex: return new[] { ".codex" };
                case LocalAgentKind.Qoder: return new[] { ".qoder" };
                case LocalAgentKind.QoderCN: return new[] { ".qoder-cn" };
                default: return new string[0];
            }
        }

        private static List<string> CandidateIsolationRootsFromData(AgentRegistrySpec spec, string data)
        {
            var candidates = new List<string>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string parent = Path.GetDirectoryName(data);
            var bases = new List<string>();
            foreach (string b in new[] { data, parent, Path.Combine(data, "home"), string.IsNullOrEmpty(parent) ? null : Path.Combine(parent, "home") })
            {
                string nb = NormalProfilePath(b);
                if (nb != null && SafeProfileFolder(nb) && seen.Add(nb)) bases.Add(nb);
            }
            foreach (string b in bases)
            {
                string direct = Path.Combine(b, spec.ConfigRelativePath);
                if (File.Exists(direct) || HasInstanceMarker(spec, b))
                {
                    string nb = NormalProfilePath(b);
                    if (nb != null && !candidates.Exists(delegate(string x) { return ProfileComparer.Equals(x, nb); }))
                        candidates.Add(nb);
                }
                foreach (string sub in SubHomeFoldersFor(spec))
                {
                    string child = NormalProfilePath(Path.Combine(b, sub));
                    if (child != null && SafeProfileFolder(child) && HasInstanceMarker(spec, child) &&
                        !candidates.Exists(delegate(string x) { return ProfileComparer.Equals(x, child); }))
                        candidates.Add(child);
                }
            }
            return candidates;
        }

        private static string ResolveExplicitHomeRoot(AgentRegistrySpec spec, string root)
        {
            string direct = Path.Combine(root, spec.ConfigRelativePath);
            if (File.Exists(direct) || HasInstanceMarker(spec, root)) return root;
            foreach (string sub in SubHomeFoldersFor(spec))
            {
                string child = Path.Combine(root, sub);
                if (HasInstanceMarker(spec, child)) return NormalProfilePath(child) ?? root;
            }
            return root;
        }

        private static string InstanceShortLabel(string isolationRoot)
        {
            if (string.IsNullOrEmpty(isolationRoot)) return "instance";
            string leaf = Path.GetFileName(isolationRoot);
            if (leaf != null && leaf.StartsWith(".", StringComparison.Ordinal))
            {
                string parent = Path.GetDirectoryName(isolationRoot);
                if (!string.IsNullOrEmpty(parent))
                {
                    string pl = Path.GetFileName(parent);
                    if (!string.IsNullOrEmpty(pl)) return pl;
                }
            }
            return string.IsNullOrEmpty(leaf) ? isolationRoot : leaf;
        }

        private static string InstanceDefaultDisplayName(AgentRegistrySpec spec, string isolationRoot, bool isDefault)
        {
            if (isDefault) return spec.DefaultDisplayName;
            return spec.DefaultDisplayName + " " + InstanceShortLabel(isolationRoot);
        }

        internal static List<LocalAgentDescriptor> DetectRegistryKindAgents(
            AgentRegistrySpec spec, string home, string local, string roaming, string pathEnv,
            string dshHome, string kimiHome, IEnumerable<string> processLines,
            IEnumerable<string> envHomes, IEnumerable<string> ocuHomes, IEnumerable<string> ocuRoots,
            bool processStateKnown)
        {
            var result = new List<LocalAgentDescriptor>();
            string cli = SpecCliPath(spec, home, local, roaming, pathEnv);
            if (spec.RequireCliToDetect && string.IsNullOrEmpty(cli)) return result;

            string defaultRoot = DefaultInstanceIsolationRoot(spec, home, local, roaming, dshHome, kimiHome);
            var candidates = new Dictionary<string, RegistryCandidate>(StringComparer.OrdinalIgnoreCase);
            var datasToRoots = new Dictionary<string, HashSet<string>>(StringComparer.OrdinalIgnoreCase);

            Action<string, string, bool, string, string, bool> addCandidate = delegate(string iso, string dataDir, bool live, string alias, string savedDisplay, bool manual)
            {
                string norm = NormalProfilePath(iso);
                if (norm == null || !SafeProfileFolder(norm)) return;
                RegistryCandidate c;
                if (!candidates.TryGetValue(norm, out c))
                {
                    c = new RegistryCandidate { IsolationRoot = norm };
                    candidates[norm] = c;
                }
                if (!string.IsNullOrEmpty(dataDir) && string.IsNullOrEmpty(c.UserDataDir)) c.UserDataDir = NormalProfilePath(dataDir);
                c.Live = c.Live || live;
                c.Manual = c.Manual || manual;
                if (!string.IsNullOrEmpty(alias)) c.Alias = alias;
                if (!string.IsNullOrEmpty(savedDisplay)) c.SavedDisplayName = savedDisplay;
            };

            if (defaultRoot != null && DefaultInstancePresent(spec, defaultRoot, cli, home, local, roaming))
                addCandidate(defaultRoot, null, false, null, null, false);

            foreach (string entry in envHomes ?? new string[0])
            {
                string r = NormalProfilePath(entry);
                if (r != null && SafeProfileFolder(r)) addCandidate(r, null, false, null, null, true);
            }
            foreach (string entry in ocuHomes ?? new string[0])
            {
                string r = NormalProfilePath(entry);
                if (r != null && SafeProfileFolder(r)) addCandidate(ResolveExplicitHomeRoot(spec, r), null, false, null, null, true);
            }
            foreach (string rootEntry in ocuRoots ?? new string[0])
            {
                string group = NormalProfilePath(rootEntry);
                if (group == null || !SafeProfileFolder(group)) continue;
                try
                {
                    foreach (string sub in Directory.EnumerateDirectories(group))
                    {
                        string leaf = Path.GetFileName(sub);
                        if (leaf != null && leaf.StartsWith(".", StringComparison.Ordinal)) continue;
                        if (!SafeProfileFolder(sub)) continue;
                        if (spec.InstanceMode == MultiInstanceMode.UserDataDirConfig)
                        {
                            if (HasInstanceMarker(spec, sub) || Directory.Exists(Path.Combine(sub, "User")))
                                addCandidate(sub, sub, false, null, null, true);
                        }
                        else
                        {
                            string resolved = ResolveExplicitHomeRoot(spec, sub);
                            if (HasInstanceMarker(spec, resolved) || File.Exists(Path.Combine(resolved, spec.ConfigRelativePath)))
                                addCandidate(resolved, null, false, null, null, true);
                        }
                    }
                }
                catch (UnauthorizedAccessException) { }
                catch (IOException) { }
            }

            // Persisted manual/renamed records anchored under AppPaths.GetUserDataDir() (Bug #6).
            if (spec.Kind != LocalAgentKind.Dsh && AgentRegistry.IsSupportedInstanceSlug(spec.KindSlug))
            {
                string store = GenericProfileStoreDir(spec.KindSlug);
                foreach (string file in ProfileRecordFiles(store))
                {
                    string iso, udd, alias, savedDisplay;
                    bool manual;
                    if (!ReadInstanceProfileRecord(file, spec.KindSlug, out iso, out udd, out alias, out savedDisplay, out manual)) continue;
                    if (!SafeProfileFolder(iso)) continue; // Offline deleted folder: skip without deleting backup (2.4).
                    addCandidate(iso, udd, false, alias, savedDisplay, manual);
                }
            }

            var unbound = new Dictionary<string, UnboundCandidate>(StringComparer.OrdinalIgnoreCase);
            var bareLines = new List<string>();
            foreach (string line in processLines ?? new string[0])
            {
                if (string.IsNullOrWhiteSpace(line)) continue;
                string data = ExtractUserDataDirArgument(line);
                if (data == null) continue; // --type helper or malformed --user-data-dir
                if (data.Length == 0) { bareLines.Add(line); continue; }

                HashSet<string> mappedSet;
                if (!datasToRoots.TryGetValue(data, out mappedSet))
                {
                    mappedSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    datasToRoots[data] = mappedSet;
                }
                if (spec.InstanceMode == MultiInstanceMode.UserDataDirConfig)
                {
                    string iso = NormalProfilePath(data);
                    if (iso == null || !SafeProfileFolder(iso))
                    {
                        unbound[data] = new UnboundCandidate { DataDir = data, Live = true };
                        continue;
                    }
                    mappedSet.Add(iso);
                    addCandidate(iso, data, true, null, null, false);
                }
                else
                {
                    var matches = CandidateIsolationRootsFromData(spec, data);
                    foreach (string m in matches) mappedSet.Add(m);
                    if (matches.Count == 1)
                        addCandidate(matches[0], data, true, null, null, false);
                    else
                        unbound[data] = new UnboundCandidate { DataDir = data, Live = true };
                }
            }

            // Resolve one-to-many and many-to-one conflicts fail-closed (2.4).
            var conflictRoots = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var pair in datasToRoots)
            {
                string data = pair.Key;
                if (pair.Value.Count != 1)
                {
                    conflictRoots.UnionWith(pair.Value);
                    unbound[data] = new UnboundCandidate { DataDir = data, Live = true };
                }
            }
            var rootToDatas = new Dictionary<string, HashSet<string>>(StringComparer.OrdinalIgnoreCase);
            foreach (var pair in datasToRoots)
            {
                foreach (string root in pair.Value)
                {
                    HashSet<string> set;
                    if (!rootToDatas.TryGetValue(root, out set)) rootToDatas[root] = set = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    set.Add(pair.Key);
                }
            }
            foreach (var pair in rootToDatas)
                if (pair.Value.Count > 1) conflictRoots.Add(pair.Key);
            foreach (string root in conflictRoots)
            {
                candidates.Remove(root);
                unbound[root] = new UnboundCandidate { DataDir = root, Live = true };
            }

            // Pure CLI multi-home honesty rule: multiple bare CLI processes + multiple registered roots => ProcessStateKnown = false.
            bool bareAmbiguous = bareLines.Count > 1 && candidates.Count > 1;
            bool kindProcessStateKnown = processStateKnown && !bareAmbiguous;

            var ordered = new List<RegistryCandidate>(candidates.Values);
            ordered.Sort(delegate(RegistryCandidate a, RegistryCandidate b) { return ProfileComparer.Compare(a.IsolationRoot, b.IsolationRoot); });

            // Optimization-2: SingleDefaultOnly kinds (Dsh) must never yield a second descriptor
            // with a duplicate default Id ("dsh"); keep only the default-root candidate.
            if (spec.InstanceMode == MultiInstanceMode.SingleDefaultOnly)
            {
                ordered.RemoveAll(delegate(RegistryCandidate c)
                {
                    return defaultRoot == null || !ProfileComparer.Equals(c.IsolationRoot, defaultRoot);
                });
            }

            foreach (var c in ordered)
            {
                bool isDefault = defaultRoot != null && ProfileComparer.Equals(c.IsolationRoot, defaultRoot);
                bool running = c.Live;
                if (bareLines.Count == 1 && candidates.Count == 1) running = true;
                else if (bareLines.Count == 1 && isDefault) running = true;
                string fingerprint = spec.Kind == LocalAgentKind.Dsh ? null : InstanceFingerprint(spec.KindSlug, c.IsolationRoot);
                string id = spec.Kind == LocalAgentKind.Dsh ? spec.KindSlug : (isDefault ? spec.KindSlug : spec.KindSlug + "-" + fingerprint);
                string defaultName = InstanceDefaultDisplayName(spec, c.IsolationRoot, isDefault);
                string display = string.IsNullOrEmpty(c.Alias) ? defaultName : c.Alias;
                string configPath = InstanceConfigPathForRoot(spec, c.IsolationRoot);

                LocalAgentDescriptor desc;
                if (spec.Kind == LocalAgentKind.Dsh)
                {
                    desc = new LocalAgentDescriptor
                    {
                        Kind = spec.Kind, Id = id, DisplayName = display, ConfigPath = configPath,
                        TargetDescription = configPath, CliPath = cli, IsToml = false, UsesClaudeCli = false,
                        State = LocalAgentConfigState.NotConfigured, DetectedTransport = LocalAgentTransport.Stdio, Detail = ""
                    };
                }
                else
                {
                    var profile = new AgentInstanceProfile
                    {
                        Kind = spec.Kind,
                        KindSlug = spec.KindSlug,
                        IsolationRoot = c.IsolationRoot,
                        UserDataDir = c.UserDataDir,
                        StoreDir = GenericProfileStoreDir(spec.KindSlug),
                        Fingerprint = fingerprint,
                        DefaultName = defaultName,
                        Running = running,
                        ProcessStateKnown = kindProcessStateKnown,
                        IsDefaultInstance = isDefault,
                        LegacyAntigravityV1 = false
                    };
                    desc = new LocalAgentDescriptor(profile)
                    {
                        Kind = spec.Kind, Id = id, DisplayName = display, ConfigPath = configPath,
                        TargetDescription = spec.Kind == LocalAgentKind.ClaudeCode ? "claude mcp (--scope user)" : configPath,
                        CliPath = cli,
                        IsToml = spec.Kind == LocalAgentKind.Codex,
                        UsesClaudeCli = spec.Kind == LocalAgentKind.ClaudeCode,
                        State = LocalAgentConfigState.NotConfigured,
                        DetectedTransport = LocalAgentTransport.Stdio,
                        Detail = ""
                    };
                }
                RefreshAgentConfigState(desc);
                result.Add(desc);
            }

            var sortedUnbound = spec.InstanceMode == MultiInstanceMode.SingleDefaultOnly
                ? new List<string>()
                : new List<string>(unbound.Keys);
            sortedUnbound.Sort(ProfileComparer);
            foreach (string key in sortedUnbound)
            {
                var u = unbound[key];
                string uHash = ProfileHash(u.DataDir);
                string defaultName = InstanceDefaultDisplayName(spec, u.DataDir, false);
                var profile = new AgentInstanceProfile
                {
                    Kind = spec.Kind,
                    KindSlug = spec.KindSlug,
                    IsolationRoot = null,
                    UserDataDir = u.DataDir,
                    StoreDir = GenericProfileStoreDir(spec.KindSlug),
                    Fingerprint = null,
                    DefaultName = defaultName,
                    Running = u.Live,
                    ProcessStateKnown = processStateKnown,
                    IsDefaultInstance = false,
                    LegacyAntigravityV1 = false
                };
                var desc = new LocalAgentDescriptor(profile)
                {
                    Kind = spec.Kind,
                    Id = spec.KindSlug + "-unbound-" + uHash,
                    DisplayName = defaultName,
                    ConfigPath = null,
                    TargetDescription = u.DataDir,
                    CliPath = cli,
                    IsToml = spec.Kind == LocalAgentKind.Codex,
                    UsesClaudeCli = spec.Kind == LocalAgentKind.ClaudeCode,
                    State = LocalAgentConfigState.ConfigError,
                    DetectedTransport = LocalAgentTransport.Stdio,
                    Detail = I18n.T("agent.profile_mismatch"),
                    VerifiedConnected = false
                };
                result.Add(desc);
            }
            return result;
        }

        internal static List<LocalAgentDescriptor> DetectRegistryAgents(
            string home, string local, string roaming, string pathEnv, string dshHome, string kimiHome,
            IEnumerable<string> explicitHomes, IEnumerable<string> explicitRoots,
            bool processStateKnown, AgentRegistryProcessSnapshot processSnapshot, bool readLiveEnv)
        {
            var result = new List<LocalAgentDescriptor>();
            var snapshot = processSnapshot;
            foreach (var spec in AgentRegistry.All)
            {
                if (spec.Kind == LocalAgentKind.Antigravity) continue; // AG discovery stays on DetectAntigravityProfiles for v4.4.0 fidelity.

                IEnumerable<string> processLines = null;
                if (snapshot != null)
                {
                    List<string> lines;
                    if (snapshot.CommandsBySlug.TryGetValue(spec.KindSlug, out lines)) processLines = lines;
                    if (!snapshot.ProcessStateKnown) processStateKnown = false;
                }

                var envHomes = new List<string>();
                var ocuHomes = new List<string>();
                var ocuRoots = new List<string>();
                if (readLiveEnv)
                {
                    foreach (string variable in spec.EnvHomeVars)
                    {
                        string value = Environment.GetEnvironmentVariable(variable);
                        if (!string.IsNullOrWhiteSpace(value)) envHomes.Add(value);
                    }
                    if (!string.IsNullOrEmpty(spec.OcuHomesEnvVar)) ocuHomes.AddRange(ProfilePaths(spec.OcuHomesEnvVar));
                    if (!string.IsNullOrEmpty(spec.OcuRootsEnvVar)) ocuRoots.AddRange(ProfilePaths(spec.OcuRootsEnvVar));
                }
                result.AddRange(DetectRegistryKindAgents(
                    spec, home, local, roaming, pathEnv, dshHome, kimiHome,
                    processLines, envHomes, ocuHomes, ocuRoots, processStateKnown));
            }
            return result;
        }
    }
}
