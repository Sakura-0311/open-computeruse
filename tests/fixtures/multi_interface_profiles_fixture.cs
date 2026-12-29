using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    internal static class I18n
    {
        public static string T(string key)
        {
            return key == "agent.antigravity" ? "反重力" : key;
        }

        public static string F(string key, params object[] args)
        {
            return string.Format(T(key), args);
        }
    }

    internal static partial class MultiInterfaceProfilesFixture
    {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool CreateHardLinkW(string lpFileName, string lpExistingFileName, IntPtr lpSecurityAttributes);

        private static void Check(bool condition, string message)
        {
            if (!condition) throw new Exception("CHECK FAILED: " + message);
        }

        private static string Full(string path)
        {
            return Path.GetFullPath(path).TrimEnd('\\');
        }

        private static string Sha256Utf8(string text)
        {
            using (var sha = SHA256.Create())
                return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(text))).Replace("-", "").ToLowerInvariant();
        }

        private static string ExpectedIn1Fingerprint(string kindSlug, string isolationRoot)
        {
            return Sha256Utf8("ocu/instance/v1/" + kindSlug + "/" + Full(isolationRoot).ToUpperInvariant());
        }

        private static string ExpectedIn1Http(string parent, string kindSlug, string fp)
        {
            using (var mac = new HMACSHA256(Encoding.UTF8.GetBytes(parent)))
            {
                byte[] hash = mac.ComputeHash(Encoding.UTF8.GetBytes("ocu/instance/v1/" + kindSlug + "/" + fp));
                return "gcu-fal.in1." + kindSlug + "." + fp + "." +
                    BitConverter.ToString(hash).Replace("-", "").ToLowerInvariant();
            }
        }

        private static void WriteFile(string path, string content)
        {
            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(path, content, new UTF8Encoding(false));
        }

        private static List<LocalAgentDescriptor> DetectKind(AgentRegistrySpec spec, string home, string root,
            IEnumerable<string> processLines, IEnumerable<string> envHomes, IEnumerable<string> ocuHomes)
        {
            return LocalAgentConnector.DetectRegistryKindAgents(spec, home, Path.Combine(root, "local"), Path.Combine(root, "roaming"),
                "", null, null, processLines, envHomes, ocuHomes, null, true);
        }

        private static LocalAgentOpResult TryEnable(LocalAgentDescriptor d, LocalAgentTransport t, string token, string url)
        {
            string backup = Path.Combine(AppPaths.GetUserDataDir(), "fixture-backups");
            Directory.CreateDirectory(backup);
            return LocalAgentConnector.EnableAgent(d, t, System.Reflection.Assembly.GetExecutingAssembly().Location, token, url, backup);
        }

        private static void CheckRegistryTable()
        {
            Check(AgentRegistry.All.Count == 20, "Registry must have 20 specs");
            foreach (LocalAgentKind kind in Enum.GetValues(typeof(LocalAgentKind)))
            {
                var spec = AgentRegistry.Find(kind);
                Check(spec != null && spec.Kind == kind, "Missing spec for " + kind);
                Check(!string.IsNullOrEmpty(spec.KindSlug), "Empty slug for " + kind);
            }
            Check(AgentRegistry.IsSupportedInstanceSlug("codex"), "codex supported");
            Check(AgentRegistry.IsSupportedInstanceSlug("roo-code"), "roo-code supported");
            Check(!AgentRegistry.IsSupportedInstanceSlug("dsh"), "dsh not an instance slug");
            Check(!AgentRegistry.IsSupportedInstanceSlug("bogus"), "bogus slug rejected");
            Check(!AgentRegistry.IsSupportedInstanceSlug(null), "null slug rejected");

            var trae = AgentRegistry.Find(LocalAgentKind.Trae);
            var traeCn = AgentRegistry.Find(LocalAgentKind.TraeCN);
            Check(trae.ProcessNames.Length == 1 && trae.ProcessNames[0] == "Trae", "Trae process names exact");
            Check(traeCn.ProcessNames.Length == 1 && traeCn.ProcessNames[0] == "Trae CN", "Trae CN process names exact");
            Check(trae.StdioEnvKey == "env" && traeCn.StdioEnvKey == "env", "Trae env key");

            var codex = AgentRegistry.Find(LocalAgentKind.Codex);
            Check(codex.StdioEnvKey == null, "Codex TOML uses .env subtable (StdioEnvKey null)");
            Check(LocalAgentConnector.GetAgentRegistrySpec(LocalAgentKind.OpenCode).StdioEnvKey == "environment", "OpenCode StdioEnvKey environment");
            Check(LocalAgentConnector.GetAgentRegistrySpec(LocalAgentKind.ClaudeCode).StdioBinding == StdioBindingTransport.PrivateSecretFile, "ClaudeCode uses PrivateSecretFile");
        }

        private static void CheckProcessBucketing()
        {
            var rows = new List<KeyValuePair<string, string>>
            {
                new KeyValuePair<string, string>("Trae.exe", "\"C:\\Tools\\Trae.exe\" --user-data-dir \"C:\\fake-a\""),
                new KeyValuePair<string, string>("Trae CN.exe", "\"C:\\Tools\\Trae CN.exe\" --user-data-dir \"C:\\fake-b\""),
                new KeyValuePair<string, string>("Other.exe", "\"Other.exe\" --user-data-dir \"C:\\fake-c\"")
            };
            var bTrae = LocalAgentConnector.BucketProcessRowsByImageName(rows, new[] { "Trae" });
            Check(bTrae["Trae"].Count == 1 && bTrae["Trae"][0].Contains("fake-a"), "Trae bucket isolation");
            var bCn = LocalAgentConnector.BucketProcessRowsByImageName(rows, new[] { "Trae CN" });
            Check(bCn["Trae CN"].Count == 1 && bCn["Trae CN"][0].Contains("fake-b"), "Trae CN bucket isolation");
            Check(LocalAgentConnector.ExtractUserDataDirArgument("\"Cursor.exe\" --type=renderer --user-data-dir \"C:\\fake\"") == null, "--type= helper ignored");
            Check(LocalAgentConnector.ExtractUserDataDirArgument("\"Cursor.exe\" --type renderer") == null, "--type flag helper ignored");
            Check(LocalAgentConnector.ExtractUserDataDirArgument("\"Cursor.exe\"") == "", "bare process returns empty data dir");
        }

        private static LocalAgentDescriptor CheckCodexMultiHome(string root, out LocalAgentDescriptor second)
        {
            string home = Path.Combine(root, "codex-main-home");
            string defaultCodexDir = Path.Combine(home, ".codex");
            WriteFile(Path.Combine(defaultCodexDir, "config.toml"), "model = \"default\"\n");
            second = null;
            string secondHome = Path.Combine(root, "codex-secondary-home");
            WriteFile(Path.Combine(secondHome, "config.toml"), "model = \"second\"\n");
            string thirdHome = Path.Combine(root, "codex-third-home");
            WriteFile(Path.Combine(thirdHome, "config.toml"), "model = \"third\"\n");

            var spec = AgentRegistry.Find(LocalAgentKind.Codex);
            var list = DetectKind(spec, home, root, new string[0], new[] { defaultCodexDir, secondHome }, new string[0]);
            Check(list.Count == 2, "Two Codex homes discovered, got " + list.Count);
            var def = list.Find(delegate(LocalAgentDescriptor d) { return d.IsDefaultInstance; });
            second = list.Find(delegate(LocalAgentDescriptor d) { return !d.IsDefaultInstance; });
            Check(def != null && second != null, "One default and one secondary Codex");
            Check(def.Id == "codex" && def.IsProfileBound, "Default Codex short Id and bound");
            Check(Full(def.ConfigPath) == Full(Path.Combine(defaultCodexDir, "config.toml")), "Default Codex config path");
            Check(def.ProfileFingerprint == ExpectedIn1Fingerprint("codex", defaultCodexDir), "Default Codex fingerprint formula");

            string expectedSecondFp = ExpectedIn1Fingerprint("codex", secondHome);
            Check(second.Id == "codex-" + expectedSecondFp, "Secondary Codex Id slug-fp");
            Check(second.ProfileFingerprint == expectedSecondFp && second.ProfileFingerprint != def.ProfileFingerprint, "Secondary Codex distinct fp");
            Check(Full(second.ProfileHome) == Full(secondHome) && Full(second.ConfigPath) == Full(Path.Combine(secondHome, "config.toml")), "Secondary Codex paths");
            Check(!second.State.Equals(LocalAgentConfigState.ConfigError), "Secondary Codex ProfileGuard passed");

            // Inherit an isolated CODEX_HOME through parameterless discovery of Codex only.
            Environment.SetEnvironmentVariable("CODEX_HOME", secondHome);
            try
            {
                var live = LocalAgentConnector.DetectInstalledAgents();
                bool foundSecond = live.Exists(delegate(LocalAgentDescriptor d) { return d.Kind == LocalAgentKind.Codex && d.Id == "codex-" + expectedSecondFp; });
                Check(foundSecond, "Parameterless DetectInstalledAgents picks up CODEX_HOME");
            }
            finally
            {
                Environment.SetEnvironmentVariable("CODEX_HOME", null);
            }

            // Bare CLI process ambiguity rule: 2 bare processes + 2 candidate roots => ProcessStateKnown = false.
            var ambiguous = DetectKind(spec, home, root, new[] { "codex.exe", "codex.exe" }, new[] { defaultCodexDir, secondHome }, new string[0]);
            Check(ambiguous.Count == 2 && ambiguous.TrueForAll(delegate(LocalAgentDescriptor d) { return !d.ProcessStateKnown; }), "Bare CLI multi-root marks ProcessStateKnown=false");
            return def;
        }

        private static void CheckTraeAndCursorConflicts(string root)
        {
            string traeData = Path.Combine(root, "trae-user-data-1");
            string traeCnData = Path.Combine(root, "trae-cn-user-data-1");
            string ignoredHelperData = Path.Combine(root, "ignored-helper-data");
            Directory.CreateDirectory(traeData);
            Directory.CreateDirectory(traeCnData);
            Directory.CreateDirectory(ignoredHelperData);

            string home = Path.Combine(root, "tr-home");
            Directory.CreateDirectory(home);
            var traeSpec = AgentRegistry.Find(LocalAgentKind.Trae);
            var cnSpec = AgentRegistry.Find(LocalAgentKind.TraeCN);

            var traeList = DetectKind(traeSpec, home, root, new[]
            {
                "\"Trae.exe\" --user-data-dir \"" + traeData + "\"",
                "\"Trae.exe\" --type=gpu-process --user-data-dir \"" + ignoredHelperData + "\""
            }, new string[0], new string[0]);
            Check(traeList.Count == 1, "Exactly one Trae instance from non-helper row");
            Check(Full(traeList[0].ProfileHome) == Full(traeData) && traeList[0].IsRunning, "Trae IsolationRoot is --user-data-dir and running");
            Check(traeList[0].Id.IndexOf("trae-cn", StringComparison.Ordinal) != 0, "Trae Id never looks like trae-cn");
            Check(Full(traeList[0].ConfigPath) == Full(Path.Combine(traeData, "User\\mcp.json")), "Trae ConfigPath under data/User/mcp.json");

            var cnList = DetectKind(cnSpec, home, root, new[]
            {
                "\"Trae CN.exe\" --user-data-dir \"" + traeCnData + "\""
            }, new string[0], new string[0]);
            Check(cnList.Count == 1 && cnList[0].Id.StartsWith("trae-cn-", StringComparison.Ordinal), "Trae CN distinct slug");
            Check(Full(cnList[0].ProfileHome) == Full(traeCnData) && cnList[0].IsRunning, "Trae CN root matches its own bucket only");

            // Cursor two distinct --user-data-dir mapping to same home/.cursor => both unbound read-only.
            string acct = Path.Combine(root, "cursor-acct");
            string curHome = Path.Combine(acct, "home");
            string u1 = Path.Combine(acct, "userdata1");
            string u2 = Path.Combine(acct, "userdata2");
            WriteFile(Path.Combine(curHome, ".cursor\\mcp.json"), "{\"mcpServers\":{}}\n");
            Directory.CreateDirectory(u1);
            Directory.CreateDirectory(u2);
            var curSpec = AgentRegistry.Find(LocalAgentKind.Cursor);

            var singleLine = DetectKind(curSpec, Path.Combine(root, "other-home"), root,
                new[] { "\"Cursor.exe\" --user-data-dir \"" + u1 + "\"" }, new string[0], new string[0]);
            Check(singleLine.Count == 1 && singleLine[0].IsProfileBound && Full(singleLine[0].ProfileHome) == Full(curHome),
                "Unique reverse mapping of Cursor --user-data-dir binds home");

            var conflictList = DetectKind(curSpec, Path.Combine(root, "other-home"), root, new[]
            {
                "\"Cursor.exe\" --user-data-dir \"" + u1 + "\"",
                "\"Cursor.exe\" --user-data-dir \"" + u2 + "\""
            }, new string[0], new string[0]);
            Check(conflictList.TrueForAll(delegate(LocalAgentDescriptor d) { return !d.IsProfileBound; }), "Conflicting Cursor rows never guess a bound root");
            Check(conflictList.TrueForAll(delegate(LocalAgentDescriptor d) { return d.State == LocalAgentConfigState.ConfigError; }), "Unbound Cursor state is ConfigError");
            string beforeCurConfig = File.ReadAllText(Path.Combine(curHome, ".cursor\\mcp.json"));
            foreach (var u in conflictList)
            {
                Check(!TryEnable(u, LocalAgentTransport.Stdio, null, null).Ok, "Unbound Cursor EnableAgent refused");
                var dis = LocalAgentConnector.DisableAgent(u, Path.Combine(root, "backups"));
                Check(!dis.Ok, "Unbound Cursor DisableAgent refused");
            }
            Check(File.ReadAllText(Path.Combine(curHome, ".cursor\\mcp.json")) == beforeCurConfig, "Unbound conflict left cursor config untouched");

            // One --user-data-dir matching two candidate homes => unbound.
            string uAmb = Path.Combine(root, "amb-data");
            string parentOfAmb = Path.Combine(root, "amb-parent");
            WriteFile(Path.Combine(uAmb, ".cursor\\mcp.json"), "{\"mcpServers\":{}}\n");
            // Force parent match by placing uAmb under a home-containing folder layout.
            string acct2 = Path.Combine(root, "cursor-amb-acct");
            string ambHome = Path.Combine(acct2, "home");
            string ambData = Path.Combine(acct2, "userdata");
            WriteFile(Path.Combine(ambHome, ".cursor\\mcp.json"), "{\"mcpServers\":{}}\n");
            WriteFile(Path.Combine(ambData, ".cursor\\mcp.json"), "{\"mcpServers\":{}}\n");
            var ambDataMatches = DetectKind(curSpec, Path.Combine(root, "other-home2"), root,
                new[] { "\"Cursor.exe\" --user-data-dir \"" + ambData + "\"" }, new string[0], new string[0]);
            Check(ambDataMatches.TrueForAll(delegate(LocalAgentDescriptor d) { return !d.IsProfileBound; }), "One data dir mapping to 2 homes goes unbound");
        }

        private static void CheckGuardDepthLinksAndJunction(string root)
        {
            string home = Path.Combine(root, "guard-home");
            WriteFile(Path.Combine(home, ".codex\\config.toml"), "model = \"x\"\n");
            WriteFile(Path.Combine(home, ".cursor\\mcp.json"), "{\"mcpServers\":{}}\n");
            string wConfig = Path.Combine(home, @".codeium\windsurf\mcp_config.json");
            WriteFile(wConfig, "{\"mcpServers\":{}}\n");

            var codexList = DetectKind(AgentRegistry.Find(LocalAgentKind.Codex), home, root, new string[0], new string[0], new string[0]);
            Check(codexList.Count == 1 && codexList[0].State != LocalAgentConfigState.ConfigError, "0-level Codex ProfileGuard OK");

            var curList = DetectKind(AgentRegistry.Find(LocalAgentKind.Cursor), home, root, new string[0], new string[0], new string[0]);
            Check(curList.Count == 1 && curList[0].Id == "cursor" && curList[0].State != LocalAgentConfigState.ConfigError, "1-level Cursor ProfileGuard OK");

            var wList = DetectKind(AgentRegistry.Find(LocalAgentKind.Windsurf), home, root, new string[0], new string[0], new string[0]);
            Check(wList.Count == 1 && wList[0].Id == "windsurf" && wList[0].State != LocalAgentConfigState.ConfigError, "2-level Windsurf ProfileGuard OK");
            var wd = wList[0];

            // Hardlink at original path: Links != 1 must be rejected by Pin, EnableAgent must not write.
            string externalTarget = Path.Combine(root, "external-hardlink-target.json");
            WriteFile(externalTarget, "{\"mcpServers\":{},\"external\":true}\n");
            File.Delete(wConfig);
            Check(CreateHardLinkW(wConfig, externalTarget, IntPtr.Zero), "CreateHardLinkW succeeded");
            LocalAgentConnector.RefreshAgentConfigState(wd);
            Check(wd.State == LocalAgentConfigState.ConfigError, "Hard-linked config flagged ConfigError");
            string extBefore = File.ReadAllText(externalTarget);
            Check(!TryEnable(wd, LocalAgentTransport.Stdio, null, null).Ok, "EnableAgent on hard-linked config refused");
            Check(File.ReadAllText(externalTarget) == extBefore, "External hardlink target not modified");
            int backupsBefore = Directory.Exists(LocalAgentConnector.DefaultBackupDir())
                ? Directory.GetFiles(LocalAgentConnector.DefaultBackupDir()).Length : 0;
            Check(backupsBefore == 0, "Hardlink refusal must not create new backup files");
            File.Delete(wConfig);
            WriteFile(wConfig, "{\"mcpServers\":{}}\n");
            LocalAgentConnector.RefreshAgentConfigState(wd);
            Check(wd.State != LocalAgentConfigState.ConfigError, "Guard recovers after hardlink removed");

            // Tamper Id and ConfigPath on bound instance -> refused.
            string origId = wd.Id;
            wd.Id = "windsurf-not-matching";
            Check(!TryEnable(wd, LocalAgentTransport.Stdio, null, null).Ok, "Tampered Id refused");
            wd.Id = origId;
            string origPath = wd.ConfigPath;
            wd.ConfigPath = Path.Combine(home, @".codeium\windsurf\other.json");
            Check(!TryEnable(wd, LocalAgentTransport.Stdio, null, null).Ok, "Tampered ConfigPath refused");
            Check(!File.Exists(wd.ConfigPath), "Tampered ConfigPath not created");
            wd.ConfigPath = origPath;

            // Junction on .cursor directory -> ProfileGuard rejects reparse point and leaves target untouched.
            string jHome = Path.Combine(root, "junction-cursor-home");
            string outsideDir = Path.Combine(root, "outside-junction-target");
            string outsideCfg = Path.Combine(outsideDir, "mcp.json");
            WriteFile(outsideCfg, "{\"mcpServers\":{},\"outside\":42}\n");
            Directory.CreateDirectory(jHome);
            string linkPath = Path.Combine(jHome, ".cursor");
            var psi = new ProcessStartInfo("cmd.exe", "/c mklink /J \"" + linkPath + "\" \"" + outsideDir + "\"")
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true
            };
            using (var proc = Process.Start(psi))
            {
                proc.StandardOutput.ReadToEnd();
                proc.StandardError.ReadToEnd();
                proc.WaitForExit(10000);
                Check(proc.ExitCode == 0, "mklink /J succeeded with code " + proc.ExitCode);
            }
            try
            {
                var jList = DetectKind(AgentRegistry.Find(LocalAgentKind.Cursor), jHome, root, new string[0], new string[0], new string[0]);
                Check(jList.Count == 1 && jList[0].State == LocalAgentConfigState.ConfigError, "Junction .cursor flagged ConfigError by ProfileGuard");
                Check(!TryEnable(jList[0], LocalAgentTransport.Stdio, null, null).Ok, "EnableAgent into Junction refused");
                Check(File.ReadAllText(outsideCfg) == "{\"mcpServers\":{},\"outside\":42}\n", "Junction target file untouched");
            }
            finally
            {
                using (var proc = Process.Start(new ProcessStartInfo("cmd.exe", "/c rmdir \"" + linkPath + "\"") { UseShellExecute = false, CreateNoWindow = true }))
                    proc.WaitForExit(10000);
            }
        }

        private static void CheckManualRegisterRenameAndStore(string root)
        {
            string home = Path.Combine(root, "manual-home");
            Directory.CreateDirectory(home);
            string manualDir = Path.Combine(root, "manual-cursor-folder");
            WriteFile(Path.Combine(manualDir, ".cursor", "mcp.json"), "{\"mcpServers\":{}}\n");
            WriteFile(Path.Combine(manualDir, "user-data.txt"), "keep-me\n");
            var m = LocalAgentConnector.RegisterManualInstance(LocalAgentKind.Cursor, manualDir, "办公 Cursor",
                home, Path.Combine(root, "roaming"), Path.Combine(root, "local"));
            Check(m.IsProfileBound && m.AgentProfile != null, "Manual instance bound");
            Check(!m.IsDefaultInstance && m.Id == "cursor-" + m.ProfileFingerprint, "Manual non-default Id slug-fp");
            Check(m.DisplayName == "办公 Cursor", "Manual alias applied");

            string storeFile = Path.Combine(AppPaths.GetUserDataDir(), "agent-profiles", "cursor", m.ProfileFingerprint + ".json");
            Check(File.Exists(storeFile), "Metadata JSON persisted at canonical path");

            var scan = LocalAgentConnector.DetectInstalledAgents(home, Path.Combine(root, "local"), Path.Combine(root, "roaming"), "");
            var found = scan.Find(delegate(LocalAgentDescriptor d) { return d.Kind == LocalAgentKind.Cursor && d.Id == m.Id; });
            Check(found != null && found.DisplayName == "办公 Cursor" && found.ProfileFingerprint == m.ProfileFingerprint, "Manual instance rediscovered from store with alias");

            var rn = LocalAgentConnector.RenameAgentInstance(m, "研发二部 Cursor");
            Check(rn.Ok && m.DisplayName == "研发二部 Cursor", "Rename persisted ok");
            string jsonAfter = File.ReadAllText(storeFile, Encoding.UTF8);
            Check(jsonAfter.Contains("研发二部 Cursor"), "Store JSON contains new alias");

            var bad = LocalAgentConnector.RenameAgentInstance(m, "bad\nname");
            Check(!bad.Ok, "Newline alias rejected");
            Check(File.ReadAllText(storeFile, Encoding.UTF8).Contains("研发二部 Cursor"), "Failed rename did not alter store");

            var reset = LocalAgentConnector.RenameAgentInstance(m, "");
            Check(reset.Ok && m.DisplayName == m.AgentProfile.DefaultName, "Clearing alias restores default label");

            Check(LocalAgentConnector.RemoveInstanceRecord(m), "RemoveInstanceRecord deleted record");
            Check(!File.Exists(storeFile), "Record file gone");
            var scan2 = LocalAgentConnector.DetectInstalledAgents(home, Path.Combine(root, "local"), Path.Combine(root, "roaming"), "");
            Check(!scan2.Exists(delegate(LocalAgentDescriptor d) { return d.Id == m.Id; }), "Removed manual record no longer scanned");
            Check(Directory.Exists(manualDir)
                && File.Exists(Path.Combine(manualDir, ".cursor", "mcp.json"))
                && File.ReadAllText(Path.Combine(manualDir, "user-data.txt")) == "keep-me\n",
                "RemoveInstanceRecord must keep user data directory and user files");

            // Invalid manual paths rejected.
            bool threw = false;
            try { LocalAgentConnector.RegisterManualInstance(LocalAgentKind.Cursor, Path.Combine(root, "nonexistent-dir"), null); }
            catch (Exception) { threw = true; }
            Check(threw, "Nonexistent manual path rejected");
        }

        private static Dictionary<string, object> CheckCredentialsAndSecretFile(string root)
        {
            string home = Path.Combine(root, "cred-home");
            string secondHome = Path.Combine(root, "cred-codex-2");
            WriteFile(Path.Combine(secondHome, "config.toml"), "model = \"s2\"\n");
            var list = DetectKind(AgentRegistry.Find(LocalAgentKind.Codex), home, root, new string[0], new[] { secondHome }, new string[0]);
            Check(list.Count == 1, "One codex candidate for credential test");
            var cd = list[0];
            string fp = cd.ProfileFingerprint;

            var env1 = LocalAgentConnector.BuildOrReuseInstanceEnvironment(cd, "model = \"s2\"\n");
            string cred1 = env1["OCU_INSTANCE_CREDENTIAL"] as string;
            Check((string)env1["OCU_AGENT_KIND"] == "codex" && (string)env1["OCU_INSTANCE_PROFILE"] == fp, "Env block kind/profile");
            Check(cred1 != null && cred1.Length == 64, "Env credential 64 hex");
            Check(env1.ContainsKey("GEMINI_MCP_STATE_DIR") && env1.ContainsKey("GEMINI_MCP_COORDINATION_DB"), "Env block state dir & db");

            string tomlWithEnv = "model = \"s2\"\n\n[mcp_servers.open-computeruse]\ncommand = \"uvx\"\nargs = [\"--stdio\"]\n\n[mcp_servers.open-computeruse.env]\n" +
                "OCU_AGENT_KIND = \"codex\"\nOCU_INSTANCE_PROFILE = \"" + fp + "\"\nOCU_INSTANCE_CREDENTIAL = \"" + cred1 + "\"\n" +
                "GEMINI_MCP_COORDINATION_DB = \"" + env1["GEMINI_MCP_COORDINATION_DB"].ToString().Replace("\\", "\\\\") + "\"\n";
            var env2 = LocalAgentConnector.BuildOrReuseInstanceEnvironment(cd, tomlWithEnv);
            Check((string)env2["OCU_INSTANCE_CREDENTIAL"] == cred1, "Repeat stdio enable reuses existing in1 credential");

            string wrongKindToml = tomlWithEnv.Replace("OCU_AGENT_KIND = \"codex\"", "OCU_AGENT_KIND = \"cursor\"");
            var env3 = LocalAgentConnector.BuildOrReuseInstanceEnvironment(cd, wrongKindToml);
            Check((string)env3["OCU_INSTANCE_CREDENTIAL"] != cred1, "Mismatched kind does not reuse credential");

            // HTTP token derivation + Safe Mode refusal.
            string derivedHttp, err;
            bool okHttp = LocalAgentConnector.TryGetInstanceHttpToken(cd, "gcu-fal.master-token", out derivedHttp, out err);
            string expectedHttp = ExpectedIn1Http("gcu-fal.master-token", "codex", fp);
            Check(okHttp && derivedHttp == expectedHttp, "Derived in1 HTTP token formula exact");

            string safeDerived = null, safeErr = null;
            bool okSafe = LocalAgentConnector.TryGetInstanceHttpToken(cd, "safe-mode-master", out safeDerived, out safeErr);
            Check(!okSafe && string.IsNullOrEmpty(safeDerived) && !string.IsNullOrEmpty(safeErr), "Safe Mode non-gcu-fal. refused for in1 HTTP");
            bool okThrown = false;
            try { LocalAgentConnector.InstanceHttpToken(cd, "safe-mode-master"); }
            catch (InvalidOperationException) { okThrown = true; }
            Check(okThrown, "InstanceHttpToken throws on Safe Mode");

            // RemoveInheritedCredentials strips instance keys and preserves GEMINI_MCP_STATE_DIR.
            var psi = new ProcessStartInfo("cmd.exe", "/c echo ok");
            psi.EnvironmentVariables["OCU_AGENT_KIND"] = "codex";
            psi.EnvironmentVariables["OCU_INSTANCE_PROFILE"] = fp;
            psi.EnvironmentVariables["OCU_INSTANCE_CREDENTIAL"] = cred1;
            psi.EnvironmentVariables["OCU_AG_CREDENTIAL"] = "x";
            psi.EnvironmentVariables["GEMINI_MCP_STATE_DIR"] = root;
            LocalAgentConnector.RemoveInheritedCredentials(psi);
            Check(!psi.EnvironmentVariables.ContainsKey("OCU_AGENT_KIND") &&
                  !psi.EnvironmentVariables.ContainsKey("OCU_INSTANCE_PROFILE") &&
                  !psi.EnvironmentVariables.ContainsKey("OCU_INSTANCE_CREDENTIAL") &&
                  !psi.EnvironmentVariables.ContainsKey("OCU_AG_CREDENTIAL"), "Inherited instance credentials stripped");
            Check(psi.EnvironmentVariables["GEMINI_MCP_STATE_DIR"] == root, "GEMINI_MCP_STATE_DIR preserved");

            // Claude Code secret-file lifecycle.
            string ccDir = Path.Combine(root, "claude-cc-profile");
            Directory.CreateDirectory(ccDir);
            WriteFile(Path.Combine(ccDir, ".claude.json"), "{\"mcpServers\":{}}\n");
            var cc = LocalAgentConnector.RegisterManualInstance(LocalAgentKind.ClaudeCode, ccDir, "CC 多开 A",
                home, Path.Combine(root, "roaming"), Path.Combine(root, "local"));
            string secretPath = LocalAgentConnector.WriteInstanceSecretFile(cc, true);
            Check(File.Exists(secretPath), "Secret file written");
            string secretContent1 = File.ReadAllText(secretPath, Encoding.UTF8);

            InstanceEnvRecord rec;
            Check(LocalAgentConnector.TryReadInstanceSecretFile(secretPath, "claude-code", cc.ProfileFingerprint, out rec), "Secret file read back ok");
            Check(rec.Credential.Length == 64 && rec.Profile == cc.ProfileFingerprint && rec.KindSlug == "claude-code", "Secret record fields");

            LocalAgentConnector.WriteInstanceSecretFile(cc, true);
            Check(File.ReadAllText(secretPath, Encoding.UTF8) == secretContent1, "Secret file reuse idempotent (byte-identical)");

            LocalAgentConnector.WriteInstanceSecretFile(cc, false);
            InstanceEnvRecord recNew;
            Check(LocalAgentConnector.TryReadInstanceSecretFile(secretPath, "claude-code", cc.ProfileFingerprint, out recNew) &&
                  recNew.Credential != rec.Credential, "Force-new secret file rotates credential");

            InstanceEnvRecord dummy;
            Check(!LocalAgentConnector.TryReadInstanceSecretFile(secretPath, "claude-code", new string('0', 64), out dummy), "Wrong expected profile rejected");
            string outsideCopy = Path.Combine(root, "outside-secret-copy.secret");
            File.Copy(secretPath, outsideCopy, true);
            Check(!LocalAgentConnector.TryReadInstanceSecretFile(outsideCopy, "claude-code", cc.ProfileFingerprint, out dummy), "Secret outside agent-secrets rejected");

            // Hardlink attack on secret file (canonical path now has st_nlink == 2).
            string aliasLink = Path.Combine(Path.GetDirectoryName(secretPath), "link-" + cc.ProfileFingerprint + ".secret");
            Check(CreateHardLinkW(aliasLink, secretPath, IntPtr.Zero), "Hardlink to secret created");
            Check(!LocalAgentConnector.TryReadInstanceSecretFile(secretPath, "claude-code", cc.ProfileFingerprint, out dummy), "Hardlinked secret rejected (nlink != 1)");
            File.Delete(aliasLink);
            Check(LocalAgentConnector.TryReadInstanceSecretFile(secretPath, "claude-code", cc.ProfileFingerprint, out dummy), "Secret valid again after removing extra link");

            var summary = new Dictionary<string, object>
            {
                { "codex_fp", fp },
                { "in1_http_derived", derivedHttp },
                { "in1_http_expected", expectedHttp },
                { "cc_secret_path", secretPath },
                { "cc_profile", cc.ProfileFingerprint },
                { "cc_credential", recNew.Credential },
                { "cc_state_dir", recNew.StateDir },
                { "cc_db", recNew.CoordinationDb },
                { "state_dir", AppPaths.GetUserDataDir() },
                { "cc_store_file", Path.Combine(AppPaths.GetUserDataDir(), "agent-profiles", "claude-code", cc.ProfileFingerprint + ".json") }
            };
            return summary;
        }

        private static void CheckAntigravityCompatibility(string root)
        {
            string agHome = Path.Combine(root, "ag-home");
            WriteFile(Path.Combine(agHome, @".gemini\config\mcp_config.json"), "{\"mcpServers\":{}}\n");
            var agents = LocalAgentConnector.DetectAntigravityProfiles(agHome, Path.Combine(root, "local"), Path.Combine(root, "roaming"),
                new string[0], new string[0], new string[0], Path.Combine(root, "ag-only-store"), true);
            Check(agents.Count == 1 && agents[0].IsProfileBound && agents[0].Id == "antigravity-" + agents[0].ProfileFingerprint, "AG default discovered");
            var env1 = LocalAgentConnector.BuildOrReuseInstanceEnvironment(agents[0], "");
            var env2 = LocalAgentConnector.BuildOrReuseInstanceEnvironment(agents[0], "");
            Check(env1["OCU_AG_CREDENTIAL"] != env2["OCU_AG_CREDENTIAL"], "AG Stdio re-enable mints fresh OCU_AG_CREDENTIAL (v4.4.0)");
            Check((string)env1["OCU_AG_PROFILE"] == agents[0].ProfileFingerprint, "AG OCU_AG_PROFILE set");

            string agTok, agErr;
            Check(LocalAgentConnector.TryGetInstanceHttpToken(agents[0], "test-master-local", out agTok, out agErr) &&
                  agTok.StartsWith("gcu-fal.ag1.", StringComparison.Ordinal), "AG HTTP token still uses ag1 derivation");
        }

        private static int CheckManualMarkerRejections(string root)
        {
            string home = Path.Combine(root, "mm-home");
            string roaming = Path.Combine(root, "mm-roaming");
            string local = Path.Combine(root, "mm-local");
            string wantMsg = I18n.T("mi.manual_no_marker");
            var cases = new[]
            {
                new { Kind = LocalAgentKind.Cursor, Dir = Path.Combine(root, "mm-cursor-empty"), Seed = "", Slug = "cursor" },
                new { Kind = LocalAgentKind.Cursor, Dir = Path.Combine(root, "mm-cursor-nonmarker"), Seed = "notes.txt", Slug = "cursor" },
                new { Kind = LocalAgentKind.Codex, Dir = Path.Combine(root, "mm-codex-nonmarker"), Seed = "readme.md", Slug = "codex" },
                new { Kind = LocalAgentKind.ClaudeCode, Dir = Path.Combine(root, "mm-claude-empty"), Seed = "", Slug = "claude-code" },
                new { Kind = LocalAgentKind.ClaudeCode, Dir = Path.Combine(root, "mm-claude-nonmarker"), Seed = "plain.json", Slug = "claude-code" },
                new { Kind = LocalAgentKind.OpenCode, Dir = Path.Combine(root, "mm-opencode-nonmarker"), Seed = "other.json", Slug = "opencode" },
            };
            int passed = 0;
            foreach (var c in cases)
            {
                Directory.CreateDirectory(c.Dir);
                if (!string.IsNullOrEmpty(c.Seed))
                    WriteFile(Path.Combine(c.Dir, c.Seed), "user file that is not a marker\n");
                string storeDir = LocalAgentConnector.GenericProfileStoreDir(c.Slug);
                int beforeCount = Directory.Exists(storeDir) ? Directory.GetFiles(storeDir, "*.json").Length : 0;

                bool rejected = false;
                string caughtMsg = "";
                try
                {
                    LocalAgentConnector.RegisterManualInstance(c.Kind, c.Dir, "不应登记", home, roaming, local);
                }
                catch (InvalidDataException ex)
                {
                    rejected = true;
                    caughtMsg = ex.Message;
                }
                Check(rejected, "Empty/non-marker directory must be rejected: " + c.Dir);
                Check(caughtMsg == wantMsg, "Rejection message must be mi.manual_no_marker: " + caughtMsg);

                int afterCount = Directory.Exists(storeDir) ? Directory.GetFiles(storeDir, "*.json").Length : 0;
                Check(afterCount == beforeCount, "Rejected registration must not write profile metadata file");
                Check(Directory.GetFiles(c.Dir, "*", SearchOption.AllDirectories).Length == (string.IsNullOrEmpty(c.Seed) ? 0 : 1),
                    "Rejected registration must not modify user folder contents");
                passed++;
            }

            string authDir = Path.Combine(root, "mm-codex-auth-marker");
            WriteFile(Path.Combine(authDir, "auth.json"), "{\"token\":\"x\"}\n");
            var okP = LocalAgentConnector.RegisterManualInstance(LocalAgentKind.Codex, authDir, "有特征目录", home, roaming, local);
            Check(okP != null && File.Exists(Path.Combine(LocalAgentConnector.GenericProfileStoreDir("codex"), okP.ProfileFingerprint + ".json")),
                "Directory with valid auth.json marker must still register");
            Check(LocalAgentConnector.RemoveInstanceRecord(okP) && Directory.Exists(authDir)
                && File.Exists(Path.Combine(authDir, "auth.json")),
                "Cleanup of positive-control registration keeps folder and marker");

            string missingDir = Path.Combine(root, "mm-does-not-exist");
            bool missingRejected = false;
            try { LocalAgentConnector.RegisterManualInstance(LocalAgentKind.Cursor, missingDir, null, home, roaming, local); }
            catch (InvalidDataException) { missingRejected = true; }
            Check(missingRejected, "Nonexistent directory must still throw InvalidDataException");

            return passed;
        }

        private static bool CheckSingleDefaultInstanceSafeModeHttp(string root)
        {
            string url = "http://127.0.0.1:39999/mcp";

            string homeA = Path.Combine(root, "sm-single-codex", "home");
            string localA = Path.Combine(root, "sm-single-codex", "local");
            string roamA = Path.Combine(root, "sm-single-codex", "roaming");
            var specA = AgentRegistry.Find(LocalAgentKind.Codex);
            string defaultRootA = LocalAgentConnector.DefaultInstanceIsolationRoot(specA, homeA, localA, roamA, null, null);
            string cfgA = Path.Combine(defaultRootA, "config.toml");
            WriteFile(cfgA, "model = \"gpt-5\"\n[mcp_servers.keep]\ncommand = \"keep.exe\"\n");
            byte[] bytesA = File.ReadAllBytes(cfgA);

            var descA = LocalAgentConnector.RegisterManualInstance(LocalAgentKind.Codex, defaultRootA, null, homeA, roamA, localA);
            descA.ConfigPath = LocalAgentConnector.InstanceConfigPathForRoot(specA, descA.ProfileHome);
            Check(descA.IsDefaultInstance && descA.IsProfileBound && descA.AgentProfile != null && descA.AgentProfile.IsDefaultInstance,
                "Case A descriptor must be single default bound Codex instance");

            string derivedA, errA;
            Check(!LocalAgentConnector.TryGetInstanceHttpToken(descA, "plain-safe-mode-token", out derivedA, out errA)
                && string.IsNullOrEmpty(derivedA)
                && !string.IsNullOrEmpty(errA) && errA.Contains("Safe Mode") && errA.Contains("Stdio") && errA.Contains("Full Access"),
                "Single default bound instance TryGetInstanceHttpToken must refuse Safe Mode token and guide Stdio/Full Access");

            string backupsA = Path.Combine(root, "sm-single-codex", "backups");
            var resA1 = LocalAgentConnector.EnableAgent(descA, LocalAgentTransport.LocalHttp, null, "plain-safe-mode-token", url, backupsA);
            Check(!resA1.Ok && resA1.BackupPath == null && resA1.Message.Contains("Safe Mode")
                && resA1.Message.Contains("Stdio") && resA1.Message.Contains("Full Access"),
                "Single default bound instance EnableAgent HTTP must refuse Safe Mode token with guidance");
            Check(Convert.ToBase64String(File.ReadAllBytes(cfgA)) == Convert.ToBase64String(bytesA)
                && !File.ReadAllText(cfgA).Contains("open-computeruse"),
                "Safe Mode refusal must leave default Codex config byte-identical and without HTTP entry");
            Check(!Directory.Exists(backupsA) || Directory.GetFiles(backupsA, "*", SearchOption.AllDirectories).Length == 0,
                "Safe Mode refusal must create zero backup files");

            var resA2 = LocalAgentConnector.EnableAgent(descA, LocalAgentTransport.LocalHttp, null, "legacy-shared-parent-token", url, backupsA);
            Check(!resA2.Ok && resA2.BackupPath == null && Convert.ToBase64String(File.ReadAllBytes(cfgA)) == Convert.ToBase64String(bytesA),
                "Single default instance Safe Mode refusal also applies to legacy shared tokens");

            string homeB = Path.Combine(root, "sm-single-cursor", "home");
            string localB = Path.Combine(root, "sm-single-cursor", "local");
            string roamB = Path.Combine(root, "sm-single-cursor", "roaming");
            var specB = AgentRegistry.Find(LocalAgentKind.Cursor);
            string defaultRootB = LocalAgentConnector.DefaultInstanceIsolationRoot(specB, homeB, localB, roamB, null, null);
            Check(string.Equals(defaultRootB, homeB, StringComparison.OrdinalIgnoreCase), "Cursor default isolation root equals home");
            string cfgB = Path.Combine(homeB, ".cursor", "mcp.json");
            WriteFile(cfgB, "{\"mcpServers\":{\"keep\":{\"command\":\"keep\"}}}\n");
            byte[] bytesB = File.ReadAllBytes(cfgB);

            var descB = LocalAgentConnector.RegisterManualInstance(LocalAgentKind.Cursor, homeB, null, homeB, roamB, localB);
            descB.ConfigPath = LocalAgentConnector.InstanceConfigPathForRoot(specB, descB.ProfileHome);
            Check(descB.IsDefaultInstance && descB.IsProfileBound, "Case B descriptor must be default bound Cursor instance");
            string derivedB, errB;
            Check(!LocalAgentConnector.TryGetInstanceHttpToken(descB, "plain-safe-mode-token", out derivedB, out errB)
                && string.IsNullOrEmpty(derivedB) && !string.IsNullOrEmpty(errB) && errB.Contains("Safe Mode"),
                "Cursor single default instance TryGetInstanceHttpToken refuses Safe Mode");
            string backupsB = Path.Combine(root, "sm-single-cursor", "backups");
            var resB = LocalAgentConnector.EnableAgent(descB, LocalAgentTransport.LocalHttp, null, "plain-safe-mode-token", url, backupsB);
            Check(!resB.Ok && resB.BackupPath == null
                && Convert.ToBase64String(File.ReadAllBytes(cfgB)) == Convert.ToBase64String(bytesB)
                && (!Directory.Exists(backupsB) || Directory.GetFiles(backupsB, "*", SearchOption.AllDirectories).Length == 0),
                "Cursor single default instance Safe Mode refusal leaves JSON config and backups untouched");

            return true;
        }

        public static void Main(string[] args)
        {
            try
            {
                if (args.Length >= 4 && args[0] == "http-probe")
                {
                    string probeRoot = Path.GetFullPath(args[1]);
                    Environment.SetEnvironmentVariable("GEMINI_MCP_STATE_DIR", Path.Combine(probeRoot, "metadata"));
                    RunHttpProbeChild(probeRoot, Path.GetFullPath(args[2]), args[3], args.Length > 4 ? args[4] : "http://127.0.0.1:39992/mcp");
                    return;
                }
                string root = Path.GetFullPath(args[0]);
                Directory.CreateDirectory(root);
                Environment.SetEnvironmentVariable("GEMINI_MCP_STATE_DIR", Path.Combine(root, "metadata"));
                CheckRegistryTable();
                CheckProcessBucketing();
                LocalAgentDescriptor unused;
                CheckCodexMultiHome(root, out unused);
                CheckTraeAndCursorConflicts(root);
                CheckGuardDepthLinksAndJunction(root);
                CheckManualRegisterRenameAndStore(root);
                var summary = CheckCredentialsAndSecretFile(root);
                CheckAntigravityCompatibility(root);
                RunStep4Checks(root, summary);
                summary["manual_marker_negative_cases"] = CheckManualMarkerRejections(root);
                summary["single_safe_mode_refused"] = CheckSingleDefaultInstanceSafeModeHttp(root);
                Console.WriteLine("RESULT " + new JavaScriptSerializer().Serialize(summary));
                Console.WriteLine("OK all");
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine(ex.ToString());
                Environment.Exit(1);
            }
        }
    }
}
