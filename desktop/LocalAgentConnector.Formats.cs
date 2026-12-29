using System;
using System.Collections.Generic;
using System.IO;
using System.Web.Script.Serialization;
using Map = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    internal static partial class LocalAgentConnector
    {
        private static void DetectAdditionalAgents(List<LocalAgentDescriptor> agents, string home, string local,
            string roaming, string path, string dshHome, string kimiHome)
        {
            local = local ?? "";
            roaming = roaming ?? "";
            string programs = Path.Combine(local, "Programs");
            string code = Path.Combine(roaming ?? "", @"Code\User");
            string storage = Path.Combine(code, "globalStorage");
            string oc = Path.Combine(home, @".config\opencode\opencode.json");
            if (!File.Exists(oc) && File.Exists(oc + "c")) oc += "c";
            string opencode = Cli("opencode", path);
            string bundled = Path.Combine(programs, @"@opencode-aidesktop\resources\opencode-cli.exe");
            if (opencode == null && File.Exists(bundled)) opencode = bundled;
            Detect(agents, LocalAgentKind.OpenCode, "opencode", "OpenCode", oc, opencode,
                Path.GetDirectoryName(oc), Path.Combine(programs, "@opencode-aidesktop"));
            Detect(agents, LocalAgentKind.TraeCN, "trae-cn", "Trae CN", Path.Combine(roaming, @"Trae CN\User\mcp.json"),
                Cli("trae-cn", path), Path.Combine(home, ".trae-cn"), Path.Combine(programs, "Trae CN"), Path.Combine(roaming, "Trae CN"));
            Detect(agents, LocalAgentKind.Trae, "trae", "Trae", Path.Combine(roaming, @"Trae\User\mcp.json"),
                Cli("trae", path), Path.Combine(home, ".trae"), Path.Combine(programs, "Trae"), Path.Combine(roaming, "Trae"));
            Detect(agents, LocalAgentKind.QoderCN, "qoder-cn", "Qoder CN", Path.Combine(home, @".qoder-cn\settings.json"),
                Cli("qoderclicn", path) ?? Cli("qodercn", path) ?? Cli("qoder-cn", path),
                Path.Combine(home, ".qoder-cn"), Path.Combine(local, "Qoder CN"), Path.Combine(programs, "Qoder CN"));
            Detect(agents, LocalAgentKind.Qoder, "qoder", "Qoder", Path.Combine(home, @".qoder\settings.json"),
                Cli("qoder", path) ?? Cli("qodercli", path), Path.Combine(home, ".qoder"), Path.Combine(local, "Qoder"), Path.Combine(programs, "Qoder"));
            Detect(agents, LocalAgentKind.WorkBuddy, "workbuddy", "WorkBuddy", Path.Combine(home, @".workbuddy\mcp.json"),
                Cli("workbuddy", path), Path.Combine(home, ".workbuddy"), Path.Combine(roaming, "WorkBuddy"), Path.Combine(programs, "WorkBuddy"));
            Detect(agents, LocalAgentKind.CodeBuddy, "codebuddy", "CodeBuddy", Path.Combine(home, @".codebuddy\mcp.json"),
                Cli("codebuddy", path), Path.Combine(home, ".codebuddy"), Path.Combine(programs, "CodeBuddy"), Path.Combine(roaming, "CodeBuddy"));
            Detect(agents, LocalAgentKind.Windsurf, "windsurf", "Windsurf", Path.Combine(home, @".codeium\windsurf\mcp_config.json"),
                Cli("windsurf", path), Path.Combine(home, @".codeium\windsurf"), Path.Combine(programs, "Windsurf"), Path.Combine(roaming, "Windsurf"));
            Detect(agents, LocalAgentKind.VSCode, "vscode", "VS Code (Copilot Agent)", Path.Combine(code, "mcp.json"),
                Cli("code", path) ?? Cli("code", Path.Combine(programs, @"Microsoft VS Code\bin")),
                code, Path.Combine(programs, "Microsoft VS Code"));
            string cline = Path.Combine(storage, "saoudrizwan.claude-dev");
            string roo = Path.Combine(storage, "rooveterinaryinc.roo-cline");
            Detect(agents, LocalAgentKind.Cline, "cline", "Cline", Path.Combine(cline, @"settings\cline_mcp_settings.json"), null, cline);
            Detect(agents, LocalAgentKind.RooCode, "roo-code", "Roo Code", Path.Combine(roo, @"settings\mcp_settings.json"), null, roo);
            Detect(agents, LocalAgentKind.Continue, "continue", "Continue", Path.Combine(home, @".continue\mcpServers\open-computeruse.yaml"),
                Cli("continue", path), Path.Combine(home, ".continue"), Path.Combine(storage, "continue.continue"));
            Detect(agents, LocalAgentKind.Zed, "zed", "Zed", Path.Combine(roaming, @"Zed\settings.json"),
                Cli("zed", path), Path.Combine(roaming, "Zed"), Path.Combine(programs, "Zed"));
            string kimi = string.IsNullOrWhiteSpace(kimiHome) ? Path.Combine(home, ".kimi-code") : kimiHome;
            Detect(agents, LocalAgentKind.KimiCode, "kimi-code", "Kimi Code", Path.Combine(kimi, "mcp.json"),
                Cli("kimi-code", path) ?? Cli("kimi", path), kimi);
            // Antigravity also creates .gemini. Its files alone say nothing about Gemini CLI.
            Detect(agents, LocalAgentKind.GeminiCli, "gemini-cli", "Gemini CLI", Path.Combine(home, @".gemini\settings.json"),
                Cli("gemini", path), Path.Combine(home, @".gemini\extensions"), Path.Combine(roaming, @"npm\node_modules\@google\gemini-cli"));
            string dsh = string.IsNullOrWhiteSpace(dshHome) ? Path.Combine(home, ".dsh") : dshHome;
            Detect(agents, LocalAgentKind.Dsh, "dsh", "DeepSeek Harness", Path.Combine(dsh, @"profiles\desktop\cordis.patch.yml"),
                Cli("dsh", path), dsh);
        }

        private static string Cli(string name, string path)
        {
            return FindCommandPath(name, path, new[] { ".exe", ".cmd", ".bat", ".ps1" });
        }

        private static void Detect(List<LocalAgentDescriptor> agents, LocalAgentKind kind, string id,
            string name, string config, string cli, params string[] folders)
        {
            if (cli != null || File.Exists(config) || Array.Exists(folders, Directory.Exists))
                agents.Add(InspectAgent(kind, id, name, config, config, cli, false, false));
        }

        private static string[] ServerPath(LocalAgentDescriptor agent, Map root, bool writing)
        {
            switch (agent.Kind)
            {
                case LocalAgentKind.VSCode: return new[] { "servers" };
                case LocalAgentKind.Zed: return new[] { "context_servers" };
                case LocalAgentKind.OpenCode:
                    var mcp = Child(root, "mcp");
                    if (mcp != null && mcp.Count > 0)
                    {
                        // A v1 server can itself be named "servers".
                        var servers = Child(mcp, "servers");
                        if (servers != null && !(servers.ContainsKey("type") && servers["type"] is string))
                        {
                            if (mcp.ContainsKey(ServerKey) || HasDirectServers(mcp)) throw new InvalidDataException(I18n.T("agent.opencode_unknown"));
                            return new[] { "mcp", "servers" };
                        }
                        if (HasDirectServers(mcp)) return new[] { "mcp" };
                    }
                    if (!writing) return new[] { "mcp" };
                    int version = OpenCodeVersion(agent.CliPath);
                    if (version == 2) return new[] { "mcp", "servers" };
                    if (version == 1) return new[] { "mcp" };
                    throw new InvalidDataException(I18n.T("agent.opencode_unknown"));
                default: return new[] { "mcpServers" };
            }
        }

        private static bool HasDirectServers(Map mcp)
        {
            foreach (var value in mcp.Values)
            {
                var server = value as Map;
                if (server != null && (server.ContainsKey("type") && server["type"] is string ||
                    server.ContainsKey("command") && !(server["command"] is Map) ||
                    server.ContainsKey("url") && server["url"] is string ||
                    server.ContainsKey("enabled") && server["enabled"] is bool)) return true;
            }
            return false;
        }

        private static Map Child(Map parent, string key)
        {
            object value;
            if (parent == null || !parent.TryGetValue(key, out value)) return null;
            if (!(value is Map)) throw new InvalidDataException(key + " must be an object.");
            return (Map)value;
        }

        private static Map Entry(LocalAgentKind kind, string command, string url, string token, string[] stdioArgs = null)
        {
            var entry = new Map();
            if (command != null)
            {
                if (kind == LocalAgentKind.OpenCode)
                {
                    entry["type"] = "local";
                    var argv = new List<string> { command };
                    argv.AddRange(stdioArgs ?? StdioArgs);
                    entry["command"] = argv;
                }
                else
                {
                    if (kind == LocalAgentKind.VSCode || kind == LocalAgentKind.Continue || kind == LocalAgentKind.RooCode)
                        entry["type"] = "stdio";
                    entry["command"] = command;
                    entry["args"] = stdioArgs ?? StdioArgs;
                }
                return entry;
            }

            switch (kind)
            {
                case LocalAgentKind.OpenCode: entry["type"] = "remote"; entry["oauth"] = false; break;
                case LocalAgentKind.Cline: entry["type"] = "streamableHttp"; break;
                case LocalAgentKind.RooCode:
                case LocalAgentKind.Continue: entry["type"] = "streamable-http"; break;
                case LocalAgentKind.VSCode:
                case LocalAgentKind.CodeBuddy:
                case LocalAgentKind.WorkBuddy:
                case LocalAgentKind.QoderCN:
                case LocalAgentKind.Qoder: entry["type"] = "http"; break;
            }
            string field = kind == LocalAgentKind.Antigravity || kind == LocalAgentKind.Windsurf ? "serverUrl"
                : kind == LocalAgentKind.GeminiCli ? "httpUrl" : "url";
            entry[field] = url;
            var options = entry;
            if (kind == LocalAgentKind.Continue) entry["requestOptions"] = options = new Map();
            options["headers"] = new Map { { "Authorization", "Bearer " + token } };
            return entry;
        }

        // Keep Continue's other blocks and config.yaml untouched. JSON is valid YAML flow syntax.
        private const string ContinueHeader = "name: Open Computer Use\nversion: 1.0.0\nschema: v1\nmcpServers:\n  - ";
        private const string PairServerKey = "ocu-text-agent";

        internal static bool SupportsPairSnippet(LocalAgentKind kind)
        {
            switch (kind)
            {
                case LocalAgentKind.Codex:
                case LocalAgentKind.VSCode:
                case LocalAgentKind.Zed:
                case LocalAgentKind.Continue:
                case LocalAgentKind.Cursor:
                case LocalAgentKind.Cline:
                case LocalAgentKind.RooCode:
                case LocalAgentKind.GeminiCli:
                case LocalAgentKind.Windsurf:
                    return true;
                default:
                    return false;
            }
        }

        // Construct standalone configuration only; do not inspect or write any Agent files.
        internal static string PairSnippet(LocalAgentKind kind, string python)
        {
            if (!SupportsPairSnippet(kind) || String.IsNullOrWhiteSpace(python) ||
                python.IndexOfAny(new[] {'\r','\n','\0'}) >= 0) throw new ArgumentException();
            var args = new[] { "-m", "open_computeruse.text_agent" };
            if (kind == LocalAgentKind.Codex)
                return UpsertTomlStdioSection("", PairServerKey, python, args);
            var entry = Entry(kind, python, null, null, args);
            var serializer = new JavaScriptSerializer();
            if (kind == LocalAgentKind.Continue)
            {
                entry.Add("name", PairServerKey);
                return ContinueHeader + serializer.Serialize(entry) + "\n";
            }
            var path = ServerPath(new LocalAgentDescriptor { Kind = kind }, new Map(), false);
            return serializer.Serialize(new Map { { path[0], new Map { { PairServerKey, entry } } } });
        }

        // Generic standalone stdio parameters for MCP hosts whose config shape is unknown.
        internal static string GenericPairSnippet(string python)
        {
            if (String.IsNullOrWhiteSpace(python) || python.IndexOfAny(new[] {'\r','\n','\0'}) >= 0) throw new ArgumentException();
            return new JavaScriptSerializer().Serialize(new Map { { "name", PairServerKey }, { "command", python }, { "args", new[] { "-m", "open_computeruse.text_agent" } } });
        }
        private static Map ReadServer(LocalAgentDescriptor agent, string content)
        {
            if (string.IsNullOrWhiteSpace(content)) return null;
            if (agent.Kind == LocalAgentKind.Continue)
            {
                string block = content.Replace("\r\n", "\n");
                if (!block.StartsWith(ContinueHeader, StringComparison.Ordinal)) throw new InvalidDataException(I18n.T("agent.block_conflict"));
                var item = ParseJsonObject(block.Substring(ContinueHeader.Length));
                if (!item.ContainsKey("name") || !ServerKey.Equals(item["name"]))
                    throw new InvalidDataException(I18n.T("agent.block_conflict"));
                return item;
            }
            var node = ParseJsonObject(JsonSyntax(content));
            foreach (string key in ServerPath(agent, node, false)) node = Child(node, key);
            return Child(node, ServerKey);
        }

        private static bool InspectConfig(LocalAgentDescriptor agent, string text, out LocalAgentTransport transport)
        {
            if (agent.IsToml) return InspectTomlEntry(text, ServerKey, out transport);
            var entry = ReadServer(agent, text);
            transport = entry != null && (entry.ContainsKey("url") || entry.ContainsKey("serverUrl") || entry.ContainsKey("httpUrl"))
                ? LocalAgentTransport.LocalHttp : LocalAgentTransport.Stdio;
            return entry != null;
        }

        private static string EditServer(LocalAgentDescriptor agent, string original, string command, string url, string token, string[] stdioArgs = null)
        {
            bool remove = command == null && url == null;
            var entry = remove ? null : Entry(agent.Kind, command, url, token, stdioArgs);
            if (agent.IsProfileBound && command != null)
            {
                AgentRegistrySpec spec = GetAgentRegistrySpec(agent.Kind);
                if (spec == null || spec.StdioBinding == StdioBindingTransport.ConfigEnvBlock)
                {
                    string envKey = spec != null && !string.IsNullOrEmpty(spec.StdioEnvKey) ? spec.StdioEnvKey : "env";
                    entry[envKey] = BuildOrReuseInstanceEnvironment(agent, original);
                }
            }
            if (agent.Kind == LocalAgentKind.Continue)
            {
                ReadServer(agent, original);
                if (remove) return "";
                entry.Add("name", ServerKey);
                return ContinueHeader + new JavaScriptSerializer().Serialize(entry) + "\n";
            }
            if (string.IsNullOrWhiteSpace(original)) original = "{}\n";
            var root = ParseJsonObject(JsonSyntax(original));
            var path = ServerPath(agent, root, !remove);
            if (remove && ReadServer(agent, original) == null) return original;
            ApplyCli(agent, path, command, url, entry, stdioArgs);
            return EditMember(original, path, 0, remove ? null : new JavaScriptSerializer().Serialize(entry));
        }


        // Mask comments and trailing commas without moving any of the source offsets.
        private static string JsonSyntax(string text)
        {
            char[] chars = text.ToCharArray();
            int previous = -1;
            for (int i = 0; i < text.Length; i++)
            {
                if (char.IsWhiteSpace(text[i])) continue;
                if (text[i] == '"')
                {
                    int end;
                    ReadJsonString(text, i, text.Length, out end);
                    i = end - 1;
                }
                else if (text[i] == '/' && i + 1 < text.Length && (text[i + 1] == '/' || text[i + 1] == '*'))
                {
                    bool line = text[i + 1] == '/';
                    int end = line ? text.IndexOf('\n', i + 2) : text.IndexOf("*/", i + 2, StringComparison.Ordinal);
                    if (!line && end < 0) throw new InvalidDataException("Unclosed JSON comment.");
                    end = end < 0 ? text.Length : line ? end : end + 2;
                    while (i < end) chars[i++] = ' ';
                    i--;
                    continue;
                }
                if ((text[i] == '}' || text[i] == ']') && previous >= 0 && text[previous] == ',')
                    chars[previous] = ' ';
                previous = i;
            }
            return new string(chars);
        }

        private static string EditMember(string text, string[] path, int level, string entry)
        {
            string syntax = JsonSyntax(text);
            int start = syntax.IndexOf('{'), end = FindMatchingBrace(syntax, start);
            if (end < 0) throw new InvalidDataException("Expected a JSON object.");
            bool leaf = level == path.Length;
            string key = leaf ? ServerKey : path[level];
            int keyStart, value, after, memberEnd;
            if (TryFindObjectMemberSpan(syntax, start, end, key, out keyStart, out value, out after, out memberEnd))
            {
                if (!leaf)
                {
                    if (syntax[value] != '{') throw new InvalidDataException(key + " must be an object.");
                    string child = EditMember(text.Substring(value, after - value), path, level + 1, entry);
                    return text.Substring(0, value) + child + text.Substring(after);
                }
                if (entry != null) return text.Substring(0, value) + entry + text.Substring(after);
                int comma = after;
                while (comma < end && char.IsWhiteSpace(syntax[comma]) && text[comma] != ',') comma++;
                if (comma < end && syntax[comma] == ',')
                    return text.Remove(comma, 1).Remove(keyStart, after - keyStart);
                int prev = keyStart - 1;
                while (prev > start && char.IsWhiteSpace(syntax[prev])) prev--;
                if (prev == start && comma < end && text[comma] == ',') text = text.Remove(comma, 1);
                int cut = prev + 1;
                if (!string.IsNullOrWhiteSpace(text.Substring(cut, keyStart - cut))) cut = keyStart;
                string result = text.Remove(cut, after - cut);
                return syntax[prev] == ',' ? result.Remove(prev, 1) : result;
            }
            if (entry == null) return text;
            if (!leaf) entry = EditMember("{}", path, level + 1, entry);
            int pos = end - 1;
            while (pos > start && char.IsWhiteSpace(syntax[pos])) pos--;
            string nl = text.Contains("\r\n") ? "\r\n" : "\n";
            string indent = new string(' ', level * 2);
            return text.Insert(pos + 1, (pos > start ? "," : "") + nl + indent + "  " + JsonEscapeString(key) +
                ": " + entry + (pos == start ? nl + indent : ""));
        }
    }
}
