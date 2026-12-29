using System;
using System.Collections.Generic;
using System.IO;
using OpenComputerUseDesktop;

internal static class LocalAgentMatrix
{
    private static void Check(bool condition, string detail)
    {
        if (!condition) throw new Exception(detail);
    }

    public static void Run(string tmp, string uvx, string url, string backups)
    {
        string home = Path.Combine(tmp, "matrix");
        string local = Path.Combine(home, "Local");
        string roaming = Path.Combine(home, "Roaming");
        string storage = @"Roaming\Code\User\globalStorage\";
        var configs = new Dictionary<string, string> {
            {"opencode", @".config\opencode\opencode.json"},
            {"trae-cn", @"Roaming\Trae CN\User\mcp.json"},
            {"trae", @"Roaming\Trae\User\mcp.json"},
            {"qoder-cn", @".qoder-cn\settings.json"},
            {"qoder", @".qoder\settings.json"},
            {"workbuddy", @".workbuddy\mcp.json"},
            {"codebuddy", @".codebuddy\mcp.json"},
            {"windsurf", @".codeium\windsurf\mcp_config.json"},
            {"vscode", @"Roaming\Code\User\mcp.json"},
            {"cline", storage + @"saoudrizwan.claude-dev\settings\cline_mcp_settings.json"},
            {"roo-code", storage + @"rooveterinaryinc.roo-cline\settings\mcp_settings.json"},
            {"continue", @".continue\mcpServers\open-computeruse.yaml"},
            {"zed", @"Roaming\Zed\settings.json"},
            {"kimi-code", @".kimi-code\mcp.json"},
            {"gemini-cli", @".gemini\settings.json"},
            {"dsh", @"custom\profiles\desktop\cordis.patch.yml"}
        };
        string dsh = Path.Combine(home, "custom");
        Func<List<LocalAgentDescriptor>> scan = delegate {
            return LocalAgentConnector.DetectInstalledAgents(home, local, roaming, "", dsh);
        };
        foreach (var pair in configs)
        {
            Check(!scan().Exists(x => x.Id == pair.Key), pair.Key + " detected too early");
            string file = Path.Combine(home, pair.Value);
            Directory.CreateDirectory(Path.GetDirectoryName(file));
            if (pair.Key == "gemini-cli") File.WriteAllText(file, "{}");
            var agent = scan().Find(x => x.Id == pair.Key);
            Check(agent != null && agent.ConfigPath == file, pair.Key + " path");
            Check(!agent.DisplayLabel.Contains("agent.experimental"),
                "No agent should carry the experimental label: " + pair.Key);
            if (pair.Key == "dsh")
            {
                const string patch = "- name: '@deepseek-ai/dsh-mcp-manager/server'\n";
                File.WriteAllText(file, patch);
                Check(!LocalAgentConnector.EnableAgent(agent, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok &&
                      !LocalAgentConnector.EnableAgent(agent, LocalAgentTransport.LocalHttp, null, "test", url, backups).Ok &&
                      !LocalAgentConnector.DisableAgent(agent, backups).Ok && File.ReadAllText(file) == patch, "dsh must be read-only");
                continue;
            }
            if (pair.Key == "opencode")
            {
                Check(!LocalAgentConnector.EnableAgent(agent, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok &&
                    !File.Exists(file), "Do not guess OpenCode version");
                Exercise(agent, uvx, url, backups, "mcp.servers");
            }
            else
            {
                Check(LocalAgentConnector.EnableAgent(agent, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok, pair.Key + " create");
                Check(LocalAgentConnector.DisableAgent(agent, backups).Ok, pair.Key + " remove");
            }
            Exercise(agent, uvx, url, backups, pair.Key == "opencode" ? "mcp" : pair.Key == "vscode" ? "servers" :
                pair.Key == "zed" ? "context_servers" : "mcpServers");
        }
        var vs = scan().Find(x => x.Id == "vscode");
        File.WriteAllText(vs.ConfigPath, "{\"servers\":{\"open-computeruse\":{\"url\":\"http://localhost/\"}, /* keep */ \"other\":{}}}");
        Check(LocalAgentConnector.DisableAgent(vs, backups).Ok && File.ReadAllText(vs.ConfigPath).Contains("/* keep */"), "first member");
        string beforeRemote = File.ReadAllText(vs.ConfigPath);
        Check(!LocalAgentConnector.EnableAgent(vs, LocalAgentTransport.LocalHttp, null, "gcu-fal.remote-counterexample", "https://example.org/mcp", backups).Ok &&
            File.ReadAllText(vs.ConfigPath) == beforeRemote,
            "valid full-access token must still be refused for a remote URL (loopback guard), config untouched");
        var oc = scan().Find(x => x.Id == "opencode");
        string bin = Path.Combine(home, "bin");
        Directory.CreateDirectory(bin);
        File.Delete(oc.ConfigPath);
        oc.CliPath = Path.Combine(bin, "opencode.cmd");
        File.WriteAllText(oc.CliPath, "@echo 1.18.34\r\n");
        Check(LocalAgentConnector.EnableAgent(oc, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok &&
            !File.ReadAllText(oc.ConfigPath).Contains("\"servers\""), "v1 CLI");
        File.WriteAllText(Path.Combine(bin, "gemini.cmd"), "@exit /b 1\r\n");
        var gemini = LocalAgentConnector.DetectInstalledAgents(home, local, roaming, bin).Find(x => x.Id == "gemini-cli");
        var before = File.ReadAllText(gemini.ConfigPath);
        Check(!LocalAgentConnector.EnableAgent(gemini, LocalAgentTransport.LocalHttp, null, "gcu-fal.new", url, backups).Ok &&
            File.ReadAllText(gemini.ConfigPath) == before, "CLI failure must leave config intact");
        File.WriteAllText(gemini.CliPath,
            "@echo off\r\nif not \"%~3 %~4\"==\"--scope user\" exit /b 2\r\n" +
            "if \"%~2\"==\"remove\" (echo {}> .gemini\\settings.json) else (" +
            "echo {\"mcpServers\":{\"open-computeruse\":{\"httpUrl\":\"" + url + "\"}}}> .gemini\\settings.json)\r\n");
        var added = LocalAgentConnector.EnableAgent(gemini, LocalAgentTransport.LocalHttp, null, "gcu-fal.new", url, backups);
        Check(added.Ok && File.ReadAllText(gemini.ConfigPath).Contains("Bearer " + LocalAgentConnector.InstanceHttpToken(gemini, "gcu-fal.new")) &&
            File.ReadAllText(gemini.ConfigPath).Contains("alpha"), "CLI merge " + added.Message);
        Check(LocalAgentConnector.DisableAgent(gemini, backups).Ok &&
            File.ReadAllText(gemini.ConfigPath).Contains("zeta"), "CLI removal");
        var locked = File.ReadAllBytes(vs.ConfigPath);
        using (File.Open(vs.ConfigPath, FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            var failed = LocalAgentConnector.EnableAgent(vs, LocalAgentTransport.LocalHttp, null, "gcu-fal.locked-test-token", url, backups);
            Check(!failed.Ok && File.Exists(failed.BackupPath), "locked target must not be replaced");
        }
        Check(System.Linq.Enumerable.SequenceEqual(locked, File.ReadAllBytes(vs.ConfigPath)), "locked target changed");
        Check(!LocalAgentConnector.ValidStatusReply("{\"id\":3,\"result\":{\"isError\": true,\"content\":[]}}") &&
            !LocalAgentConnector.ValidStatusReply("{\"id\":30,\"result\":{\"content\":[]}}"), "false connection");
        Check(LocalAgentConnector.ValidStatusReply("event: message\ndata: {\"id\":3,\"result\":{\"content\":[],\"isError\": false}}\n"), "SSE");
    }

    private static void Exercise(LocalAgentDescriptor agent, string uvx, string url, string backups, string group)
    {
        string id = agent.Id;
        string file = agent.ConfigPath;
        string other = "{\"zeta\":{\"type\":\"local\"},\"alpha\":{\"type\":\"local\"}}";
        bool yaml = id == "continue";
        string sibling = Path.Combine(Path.GetDirectoryName(file), "other.yaml");
        string original = group == "mcp.servers" ? "{\"mcp\":{\"servers\":" + other + "}}" :
            "{\"keep\":42,\"" + group + "\":" + other + "}";
        if (id == "zed" || id == "vscode") original = "// settings\r\n" + original.TrimEnd('}') + "},}, /* keep */ }";
        if (yaml) File.WriteAllText(sibling, "name: other\n");
        else File.WriteAllText(file, original, new System.Text.UTF8Encoding(true));
        var result = LocalAgentConnector.EnableAgent(agent, LocalAgentTransport.Stdio, uvx, null, null, backups);
        Check(result.Ok, id + " " + result.Message);
        string text = File.ReadAllText(file);
        Check(text.Contains("--no-bridge") && text.Contains(uvx.Replace("\\", "\\\\")), id + " stdio");
        if (!yaml)
        {
            Check(File.ReadAllText(result.BackupPath) == original && File.GetAccessControl(result.BackupPath).AreAccessRulesProtected, id + " backup");
            Check(text.IndexOf("zeta") < text.IndexOf("alpha") && text.Contains(other.Substring(1, other.Length-2)), id + " order");
            Check(File.ReadAllBytes(file)[0] == 0xef, id + " BOM");
        }
        if (id == "vscode") Check(text.Contains("\"type\":\"stdio\"") && !text.Contains("mcpServers"), id);
        if (id == "opencode") Check(text.Contains("\"command\":[") && text.Contains("\"servers\"") == group.EndsWith("servers"), group);
        Check(LocalAgentConnector.DisableAgent(agent, backups).Ok, id + " disable");
        if (yaml) Check(!File.Exists(file) && File.Exists(sibling), id);
        else Check(!File.ReadAllText(file).Contains("open-computeruse") && File.ReadAllText(file).Contains("alpha"), id + " neighbors");

        var agents = new List<LocalAgentDescriptor> { agent };
        string parentFirst = "gcu-fal.first-token";
        string parentSecond = "gcu-fal.second-token";
        result = LocalAgentConnector.EnableAgent(agent, LocalAgentTransport.LocalHttp, null, parentFirst, url, backups);
        Check(result.Ok && File.GetAccessControl(file).AreAccessRulesProtected, id + " HTTP " + result.Message);
        text = File.ReadAllText(file);
        string field = id == "gemini-cli" ? "httpUrl" : id == "windsurf" ? "serverUrl" : "url";
        string derivedFirst = LocalAgentConnector.InstanceHttpToken(agent, parentFirst);
        Check(derivedFirst.StartsWith("gcu-fal.in1.") && text.Contains("\"" + field + "\"") && text.Contains(url) &&
            text.Contains("Bearer " + derivedFirst) && !text.Contains("first-token"), id + " header");
        if (id == "cline") Check(text.Contains("streamableHttp"), id);
        if (id == "roo-code" || yaml) Check(text.Contains("streamable-http"), id);
        if (yaml) Check(text.Contains("requestOptions") && text.Contains("schema: v1"), id);
        string derivedSecond = LocalAgentConnector.InstanceHttpToken(agent, parentSecond);
        Check(LocalAgentConnector.SyncHttpAgentsAfterRotation(agents, parentSecond, url, backups).Count == 1 &&
            File.ReadAllText(file).Contains("Bearer " + derivedSecond) && !File.ReadAllText(file).Contains(derivedFirst) &&
            !File.ReadAllText(file).Contains("second-token"), id + " rotate");
        Check(!LocalAgentConnector.TestConnectionAsync(agent, LocalAgentTransport.LocalHttp, "gcu-fal.TOKEN_TWO_654321", url).Result.Ok,
            id + " stale token accepted");
        result = LocalAgentConnector.EnableAgent(agent, LocalAgentTransport.LocalHttp, null, "gcu-fal.TOKEN_TWO_654321", url, backups);
        Check(result.Ok && LocalAgentConnector.TestConnectionAsync(agent, LocalAgentTransport.LocalHttp, "gcu-fal.TOKEN_TWO_654321", url).Result.Ok,
            id + " HTTP get_status");
        Check(LocalAgentConnector.CleanupHttpAgentsAfterRevocation(agents, backups).Count == 1, id + " revoke");
        if (yaml)
        {
            Check(!File.Exists(file) && File.ReadAllText(sibling) == "name: other\n", id + " sibling");
            File.WriteAllText(file, "name: user\n");
            Check(!LocalAgentConnector.EnableAgent(agent, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok &&
                File.ReadAllText(file) == "name: user\n", "YAML conflict");
        }
        else
        {
            text = File.ReadAllText(file);
            Check(!text.Contains("open-computeruse") && text.Contains("alpha") && text.Contains("zeta"), id + " cleanup");
            if (id == "zed" || id == "vscode") Check(text.Contains("// settings") && text.Contains("/* keep */"), id + " comments");
        }
    }
}
