using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
using OpenComputerUseDesktop;
using Map = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    internal static class I18n
    {
        internal static string T(string key) { return key == "agent.antigravity" ? "反重力" : key; }
        internal static string F(string key, params object[] args) { return key + " " + string.Join(",", args); }
    }
}

internal static class AntigravityFixture
{
    private static void Check(bool ok, string label)
    {
        if (!ok) throw new Exception(label);
    }

    private static Map Entry(LocalAgentDescriptor agent)
    {
        var root = new JavaScriptSerializer().Deserialize<Map>(File.ReadAllText(agent.ConfigPath));
        return (Map)((Map)root["mcpServers"])["open-computeruse"];
    }

    private static void Main(string[] args)
    {
        string root = args[0], mode = args[1];
        string group = Path.Combine(root, "Sandbox Accounts"), empty = Path.Combine(root, "default");
        string store = Path.Combine(AppPaths.GetUserDataDir(), "antigravity-profiles");
        string backups = Path.Combine(root, "backups");
        string uvx = Path.Combine(root, "uvx.exe");
        File.WriteAllText(uvx, "fixture only");
        Directory.CreateDirectory(empty);
        string[] homes = Enumerable.Range(1, 3).Select(i => Path.Combine(group, "acc" + i, "home")).ToArray();
        string[] data = homes.Select(h => Path.Combine(Path.GetDirectoryName(h), "User Data")).ToArray();
        string[] commands = {
            "Antigravity.exe --user-data-dir=\"" + data[0] + "\"",
            "Antigravity.exe --user-data-dir \"" + data[1] + "\"",
            "Antigravity.exe --user-data-dir=\"" + data[0].ToUpperInvariant() + "\"",
            "Antigravity.exe --type=renderer --user-data-dir=\"" + data[2] + "\""
        };
        Func<IEnumerable<string>, IEnumerable<string>, List<LocalAgentDescriptor>> scan =
            (cmd, roots) => LocalAgentConnector.DetectAntigravityProfiles(empty, empty, empty, cmd, null, roots, store);
        var agents = scan(commands, null);
        Check(agents.Count == 3, "expected two running profiles and an offline sibling");
        var a = agents[0]; var b = agents[1]; var c = agents[2];
        if (mode == "discover")
        {
            Check(a.IsRunning && b.IsRunning && !c.IsRunning, "Electron helpers must not mark an instance running");
            Check(a.UserDataDir == data[0] && b.UserDataDir == data[1], "separate and inline flags");
            Check(agents.Select(x => x.Id).Distinct().Count() == 3, "instance ids");
            Check(a.ProfileFingerprint == LocalAgentConnector.ProfileHash(homes[0].ToUpperInvariant() + @"\.\"),
                "normalized identity");
            Check(agents.All(x => x.IsProfileBound && x.DisplayName.StartsWith("反重力 acc")), "default names");
            Check(LocalAgentConnector.RenameAntigravityProfile(a, "Review").Ok && a.DisplayName == "Review", "rename");
            Check(!LocalAgentConnector.RenameAntigravityProfile(a, "Bad\nLabel").Ok, "reject controls");
            var offline = scan(null, null);
            Check(offline.Count == 3 && offline.All(x => !x.IsRunning), "remember offline profiles across rescans");
            Check(offline[0].DisplayName == "Review" && offline[0].ProfileFingerprint == a.ProfileFingerprint &&
                offline[1].DisplayName == "反重力 acc2", "independent alias");
            Check(LocalAgentConnector.RenameAntigravityProfile(offline[0], "").Ok &&
                scan(null, null)[0].DisplayName == "反重力 acc1", "clear alias");
            var explicitOnly = LocalAgentConnector.DetectAntigravityProfiles(empty, empty, empty, null, null, new[] {group}, null);
            Check(explicitOnly.Count == 3 && explicitOnly.All(x => !x.IsRunning), "offline discovery before any process");
            var all = scan(commands.Concat(new[] {"Antigravity.exe --user-data-dir=\"" + data[2] + "\""}), null);
            Check(all.Count == 3 && all.All(x => x.IsRunning), "three distinct live instances");
            var defaultAgent = LocalAgentConnector.DetectAntigravityProfiles(homes[0], empty, empty,
                new[] {"Antigravity.exe"}, null, null, null).Single();
            Check(defaultAgent.IsRunning && defaultAgent.ProfileFingerprint == a.ProfileFingerprint, "default home");
        }
        else if (mode == "guard")
        {
            int backupsBefore = Directory.Exists(backups) ? Directory.GetFiles(backups).Length : 0;
            string config = a.ConfigPath;
            a.ConfigPath = b.ConfigPath;
            Check(!LocalAgentConnector.EnableAgent(a, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok &&
                !LocalAgentConnector.DisableAgent(a, backups).Ok, "wrong selected path accepted");
            a.ConfigPath = config;
            a.Id = b.Id;
            Check(!LocalAgentConnector.EnableAgent(a, LocalAgentTransport.LocalHttp, null, "dummy", null, backups).Ok,
                "wrong fingerprint accepted");
            var unbound = scan(new[] {"Antigravity.exe --user-data-dir=\"" + Path.Combine(root, "unknown") + "\""}, null)
                .Single(x => !x.IsProfileBound);
            Check(!LocalAgentConnector.EnableAgent(unbound, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok,
                "unverified profile write");
            var ambiguous = scan(commands.Concat(new[] {"Antigravity.exe --user-data-dir=\"" +
                Path.Combine(group, "acc1", "other-data") + "\""}), null);
            Check(ambiguous.Count(x => !x.IsProfileBound) == 2 && !ambiguous.Any(x => x.ProfileHome == homes[0]),
                "two data directories must not share a writable home");
            Check(!LocalAgentConnector.EnableAgent(c, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok,
                "hard-linked target accepted");
            Check(!Directory.Exists(backups) || Directory.GetFiles(backups).Length == backupsBefore, "rejected selection created backups");
        }
        else if (mode == "configure")
        {
            string url = args[2], token = "test-master-local";
            string originalA = File.ReadAllText(a.ConfigPath), originalB = File.ReadAllText(b.ConfigPath);
            string originalC = File.ReadAllText(c.ConfigPath);
            var stdio = LocalAgentConnector.EnableAgent(a, LocalAgentTransport.Stdio, uvx, null, null, backups);
            Check(stdio.Ok && File.ReadAllText(stdio.BackupPath) == originalA, "stdio backup " + stdio.Message);
            var env = (Map)Entry(a)["env"];
            string credential = (string)env["OCU_AG_CREDENTIAL"];
            Check((string)env["OCU_AG_PROFILE"] == a.ProfileFingerprint && credential.Length == 64 &&
                (string)env["GEMINI_MCP_COORDINATION_DB"] == Path.Combine(AppPaths.GetUserDataDir(), "coordination.db"),
                "stdio profile environment");
            Check(!LocalAgentConnector.SanitizeLogText("OCU_AG_CREDENTIAL=" + credential).Contains(credential),
                "stdio credential in logs");
            Check(LocalAgentConnector.RenameAntigravityProfile(a, "My instance").Ok &&
                (string)((Map)Entry(a)["env"])["OCU_AG_CREDENTIAL"] == credential, "rename changed credentials");
            Check(LocalAgentConnector.EnableAgent(a, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok &&
                (string)((Map)Entry(a)["env"])["OCU_AG_CREDENTIAL"] != credential, "re-enable reused old credential");
            Check(File.ReadAllText(b.ConfigPath) == originalB && File.ReadAllText(c.ConfigPath) == originalC, "stdio cross-write");
            var http = LocalAgentConnector.EnableAgent(b, LocalAgentTransport.LocalHttp, null, token, url, backups);
            Check(http.Ok && File.ReadAllText(http.BackupPath) == originalB, "HTTP backup " + http.Message);
            Check(File.GetAccessControl(a.ConfigPath).AreAccessRulesProtected &&
                File.GetAccessControl(b.ConfigPath).AreAccessRulesProtected, "profile ACL");
            Check(!File.ReadAllText(b.ConfigPath).Contains(token), "wrote master token");
            Check(LocalAgentConnector.TestConnectionAsync(b, LocalAgentTransport.LocalHttp, token, url).Result.Ok, "HMAC probe");
            var fresh = scan(null, null);
            Check(!fresh[0].VerifiedConnected && fresh[1].VerifiedConnected && !fresh[2].VerifiedConnected, "probe cache isolation");
            string beforeRotate = File.ReadAllText(b.ConfigPath);
            Check(LocalAgentConnector.SyncHttpAgentsAfterRotation(agents, "new-master", url, backups).Count == 1 &&
                File.ReadAllText(b.ConfigPath) != beforeRotate && !File.ReadAllText(b.ConfigPath).Contains("new-master"),
                "HTTP rotation isolation");
            Check(LocalAgentConnector.CleanupHttpAgentsAfterRevocation(agents, backups).Count == 1 &&
                File.ReadAllText(a.ConfigPath).Contains("OCU_AG_CREDENTIAL") &&
                !File.ReadAllText(b.ConfigPath).Contains("open-computeruse") &&
                File.ReadAllText(c.ConfigPath) == originalC, "revocation cross-write");
        }
        else throw new Exception("unexpected mode");
        Console.WriteLine("OK " + mode);
    }
}
