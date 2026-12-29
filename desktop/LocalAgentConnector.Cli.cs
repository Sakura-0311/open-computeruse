using System;
using System.Collections.Generic;
using System.IO;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Map = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    internal static partial class LocalAgentConnector
    {
        private static int OpenCodeVersion(string cli)
        {
            if (string.IsNullOrEmpty(cli)) return 0;
            int major = 0;
            InvokeCliCommand(cli, new[] { "--version" }, "opencode --version", null, delegate(string output)
            {
                var match = Regex.Match(output.Trim(), @"^(?:opencode\s+)?v?(\d+)\.\d+\.", RegexOptions.IgnoreCase);
                if (match.Success) int.TryParse(match.Groups[1].Value, out major);
            });
            return major;
        }

        // Let the CLI build the entry in a clean profile. Only our entry goes through
        // the shared editor, so the CLI cannot reformat the user's other settings.
        private static void ApplyCli(LocalAgentDescriptor agent, string[] path,
            string command, string url, Map entry, string[] stdioArgs = null)
        {
            if (string.IsNullOrEmpty(agent.CliPath)) return;
            bool remove = entry == null;
            string config;
            string stage = Path.Combine(Path.GetTempPath(), "ocu-mcp-" + Guid.NewGuid().ToString("N"));
            var args = new List<string> { "mcp", remove ? "remove" : "add" };
            const string placeholder = "OCU_LOCAL_TOKEN";
            switch (agent.Kind)
            {
                case LocalAgentKind.OpenCode:
                    // Only v2 supports --global. Neither version has mcp remove.
                    if (remove || path.Length != 2 || OpenCodeVersion(agent.CliPath) != 2) return;
                    config = @".config\opencode\opencode.json";
                    args.AddRange(new[] { ServerKey, "--global" });
                    if (command != null) args.AddRange(new[] { "--", command });
                    else args.AddRange(new[] { "--url", url, "--header", "Authorization=Bearer " + placeholder });
                    break;
                case LocalAgentKind.VSCode:
                    if (remove) return;
                    config = @"User\mcp.json";
                    var spec = Entry(agent.Kind, command, url, placeholder, stdioArgs);
                    spec["name"] = ServerKey;
                    args.Clear();
                    args.AddRange(new[] { "--user-data-dir", stage, "--add-mcp", new JavaScriptSerializer().Serialize(spec) });
                    break;
                case LocalAgentKind.GeminiCli:
                    config = @".gemini\settings.json";
                    args.AddRange(new[] { "--scope", "user" });
                    if (remove) args.Add(ServerKey);
                    else if (command != null) args.AddRange(new[] { ServerKey, command, "--" });
                    else args.AddRange(new[] { "--transport", "http", "--header", "Authorization: Bearer " + placeholder, ServerKey, url });
                    break;
                case LocalAgentKind.QoderCN:
                case LocalAgentKind.Qoder:
                case LocalAgentKind.CodeBuddy:
                    bool qoderCn = agent.Kind == LocalAgentKind.QoderCN;
                    bool qoder = agent.Kind == LocalAgentKind.Qoder || qoderCn;
                    config = qoderCn ? @".qoder-cn\settings.json" : (qoder ? @".qoder\settings.json" : @".codebuddy\mcp.json");
                    args.AddRange(new[] { "-s", "user" });
                    if (remove) args.Add(ServerKey);
                    else if (command != null) args.AddRange(new[] { ServerKey, "--", command });
                    else if (qoder) args.AddRange(new[] { "-t", "http", ServerKey, url });
                    else args.AddRange(new[] { "--transport", "http", "--header", "Authorization: Bearer " + placeholder, ServerKey, url });
                    break;
                default: return;
            }
            if (command != null && agent.Kind != LocalAgentKind.VSCode) args.AddRange(stdioArgs ?? StdioArgs);
            string file = Path.Combine(stage, config);
            Directory.CreateDirectory(Path.GetDirectoryName(file));
            try
            {
                // Older CodeBuddy clients select the existing mcp.json instead of .mcp.json.
                if (remove || agent.Kind == LocalAgentKind.CodeBuddy)
                    File.WriteAllText(file, remove ? "{\"mcpServers\":{\"open-computeruse\":{\"command\":\"uvx\"}}}" : "{}", Utf8NoBom);
                var result = InvokeCliCommand(agent.CliPath, args.ToArray(), agent.Id + " mcp", stage);
                if (!result.Ok) throw new IOException(result.Message);
                var generated = File.Exists(file) ? ReadServer(agent, File.ReadAllText(file)) : null;
                if (remove && generated == null) return;
                if (remove || generated == null) throw new InvalidDataException(I18n.T("agent.config_changed"));
                var serializer = new JavaScriptSerializer();
                foreach (var pair in entry)
                {
                    if (pair.Key == "headers" || pair.Key == "oauth" || pair.Key == "env" || pair.Key == "environment") continue;
                    if (!generated.ContainsKey(pair.Key) || serializer.Serialize(generated[pair.Key]) != serializer.Serialize(pair.Value))
                        throw new InvalidDataException(agent.Id + " mcp: " + pair.Key);
                }
                foreach (var field in generated)
                    if (entry.ContainsKey(field.Key) && field.Key != "headers" && field.Key != "oauth" && field.Key != "env" && field.Key != "environment")
                        entry[field.Key] = field.Value;
            }
            finally
            {
                if (Directory.Exists(stage)) Directory.Delete(stage, true);
            }
        }
    }
}
