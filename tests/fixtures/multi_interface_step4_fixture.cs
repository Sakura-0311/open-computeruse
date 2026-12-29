using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Web.Script.Serialization;
using Map = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    internal static partial class MultiInterfaceProfilesFixture
    {
        private static bool SamePath(string a, string b)
        {
            if (string.IsNullOrEmpty(a) || string.IsNullOrEmpty(b)) return false;
            return string.Equals(Full(a), Full(b), StringComparison.OrdinalIgnoreCase);
        }

        private static string ExtractTomlEnvValue(string envBody, string key)
        {
            string[] lines = (envBody ?? "").Replace("\r\n", "\n").Split('\n');
            foreach (string raw in lines)
            {
                string line = raw.Trim();
                if (!line.StartsWith(key + " = ", StringComparison.Ordinal)) continue;
                string v = line.Substring((key + " = ").Length).Trim();
                if (v.Length >= 2 && v[0] == '"' && v[v.Length - 1] == '"')
                    return v.Substring(1, v.Length - 2).Replace("\\\\", "\\");
            }
            return null;
        }

        private static void WriteS4Stub(string path)
        {
            const string py = @"
import hashlib
import json
import os
import sys

expected_kind = sys.argv[1]
expected_fp = sys.argv[2]
expected_cred_sha = sys.argv[3]
expected_db = os.path.normcase(os.path.abspath(sys.argv[4]))
cred = os.environ.get('OCU_INSTANCE_CREDENTIAL', '')
ok_env = (
    os.environ.get('OCU_AGENT_KIND') == expected_kind
    and os.environ.get('OCU_INSTANCE_PROFILE') == expected_fp
    and len(cred) == 64
    and hashlib.sha256(cred.encode('utf-8')).hexdigest() == expected_cred_sha
    and os.path.normcase(os.path.abspath(os.environ.get('GEMINI_MCP_COORDINATION_DB', ''))) == expected_db
)
if not ok_env:
    sys.stderr.write('bad-env-injection\n')
    sys.exit(3)

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get('id')
    method = msg.get('method')
    if mid is None:
        continue
    if method == 'initialize':
        resp = {'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': '2025-03-26', 'capabilities': {}, 'serverInfo': {'name': 's4-stdio-stub', 'version': '1.0'}}}
    elif method == 'tools/list':
        resp = {'jsonrpc': '2.0', 'id': mid, 'result': {'tools': [{'name': 'get_status'}]}}
    elif method == 'tools/call':
        resp = {'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': json.dumps({'ok': True, 'kind': os.environ.get('OCU_AGENT_KIND')})}], 'isError': False}}
    else:
        resp = {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': 'nf'}}
    sys.stdout.write(json.dumps(resp) + '\n')
    sys.stdout.flush()
";
            WriteFile(path, py);
        }

        private static List<LocalAgentDescriptor> DetectBoundKind(
            LocalAgentKind kind, string root, string pathEnv, IEnumerable<string> envHomes, IEnumerable<string> ocuHomes)
        {
            AgentRegistrySpec spec = AgentRegistry.Find(kind);
            return LocalAgentConnector.DetectRegistryKindAgents(
                spec, Path.Combine(root, "s4-userhome"), Path.Combine(root, "s4-local"), Path.Combine(root, "s4-roaming"),
                pathEnv, Path.Combine(root, "s4-dsh"), null, null, envHomes, ocuHomes, null, true);
        }

        private static void RunHttpProbeChild(string root, string isolationRoot, string parentToken, string httpUrl)
        {
            try
            {
                var found = DetectBoundKind(LocalAgentKind.Codex, root, "", new[] { isolationRoot }, null);
                LocalAgentDescriptor target = found.Find(delegate(LocalAgentDescriptor d)
                {
                    return SamePath(d.ProfileHome, isolationRoot);
                });
                Check(target != null && target.IsProfileBound, "HTTP probe target bound instance not found");
                string backups = Path.Combine(root, "http-probe-backups");
                var enabled = LocalAgentConnector.EnableAgent(target, LocalAgentTransport.LocalHttp, null, parentToken, httpUrl, backups);
                Check(enabled.Ok, "HTTP probe EnableAgent failed: " + enabled.Message);
                string parentHash = LocalAgentConnector.InstanceHttpToken(target, parentToken);
                var result = LocalAgentConnector.TestConnectionAsync(
                    target, LocalAgentTransport.LocalHttp, parentToken, httpUrl, CancellationToken.None).Result;
                Console.WriteLine("HTTP_PROBE_DERIVED=" + parentHash);
                Console.WriteLine("HTTP_PROBE_CONTAINS_PARENT=" + File.ReadAllText(target.ConfigPath).Contains(parentToken));
                if (!result.Ok)
                {
                    Console.Error.WriteLine("HTTP probe failed: " + result.Category + " " + result.Message);
                    Environment.Exit(2);
                }
                Console.WriteLine("HTTP_PROBE_OK");
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine(ex.ToString());
                Environment.Exit(3);
            }
        }

        private static void RunStep4Checks(string root, Dictionary<string, object> summary)
        {
            string uvx = Assembly.GetExecutingAssembly().Location;
            string backups = Path.Combine(AppPaths.GetUserDataDir(), "s4-backups");
            Directory.CreateDirectory(backups);
            const string httpUrl = "http://127.0.0.1:39991/mcp";

            // 1. Codex 默认实例 + CODEX_HOME 第二实例 Stdio TOML .env / 凭据幂等 / 前缀不误伤 / 逐字还原
            string defaultHome = Path.Combine(root, "s4-codex-def-user");
            string defaultCodexHome = Path.Combine(defaultHome, ".codex");
            WriteFile(Path.Combine(defaultCodexHome, "config.toml"), "model = \"gpt-5\"\n");

            string codexHomeA = Path.Combine(root, "s4-codex-a");
            string codexHomeB = Path.Combine(root, "s4-codex-b");
            string cfgA = Path.Combine(codexHomeA, "config.toml");
            string cfgB = Path.Combine(codexHomeB, "config.toml");
            string origA = "# user comment A\nmodel = \"gpt-5\"\n\n[mcp_servers.open-computeruse-2]\ncommand = \"keep-similar\"\nargs = [\"x\"]\n";
            string origB = "# user comment B\nmodel = \"gpt-5-codex\"\n\n[mcp_servers.other]\ncommand = \"other\"\n";
            WriteFile(cfgA, origA);
            WriteFile(cfgB, origB);

            var codexSpec = AgentRegistry.Find(LocalAgentKind.Codex);
            var withDefault = LocalAgentConnector.DetectRegistryKindAgents(
                codexSpec, defaultHome, Path.Combine(root, "l"), Path.Combine(root, "r"), "", null, null, null,
                new[] { codexHomeA, codexHomeB }, null, null, true);
            Check(withDefault.Count == 3, "Codex default + two CODEX_HOME instances expected 3, got " + withDefault.Count);
            LocalAgentDescriptor defCodex = withDefault.Find(delegate(LocalAgentDescriptor d) { return d.IsDefaultInstance; });
            Check(defCodex != null && defCodex.Id == "codex" && SamePath(defCodex.ConfigPath, Path.Combine(defaultCodexHome, "config.toml")),
                "Default Codex id/config path");

            var codexList = DetectBoundKind(LocalAgentKind.Codex, root, "", new[] { codexHomeA, codexHomeB }, null);
            LocalAgentDescriptor cxA = codexList.Find(delegate(LocalAgentDescriptor d) { return SamePath(d.ConfigPath, cfgA); });
            LocalAgentDescriptor cxB = codexList.Find(delegate(LocalAgentDescriptor d) { return SamePath(d.ConfigPath, cfgB); });
            Check(cxA != null && cxB != null && !cxA.IsDefaultInstance && !cxB.IsDefaultInstance &&
                cxA.Id != cxB.Id && cxA.Id.StartsWith("codex-", StringComparison.Ordinal) && cxA.ProfileFingerprint != cxB.ProfileFingerprint,
                "Two CODEX_HOME instances must be distinct non-default bound profiles");

            Check(LocalAgentConnector.EnableAgent(cxA, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok, "Codex A stdio enable");
            string textA = File.ReadAllText(cfgA);
            string envBody;
            Check(LocalAgentConnector.TryExtractTomlSubSection(textA, "open-computeruse", "env", out envBody) &&
                envBody.Contains("OCU_AGENT_KIND") && envBody.Contains("OCU_INSTANCE_CREDENTIAL"), "Codex A .env subtable missing");
            Check(textA.Contains("[mcp_servers.open-computeruse-2]") && textA.Contains("keep-similar") && textA.Contains("# user comment A"),
                "Similar prefix server or user comment lost");
            LocalAgentTransport detectedTr;
            Check(LocalAgentConnector.InspectTomlEntry(textA, "open-computeruse", out detectedTr) && detectedTr == LocalAgentTransport.Stdio,
                "InspectTomlEntry should find main table with .env subtable present");

            InstanceEnvRecord envRecA = LocalAgentConnector.ReadProfileEnvironment(cxA, textA);
            Check(envRecA != null && envRecA.KindSlug == "codex" && envRecA.Profile == cxA.ProfileFingerprint &&
                envRecA.Credential == ExtractTomlEnvValue(envBody, "OCU_INSTANCE_CREDENTIAL") && envRecA.Credential.Length == 64,
                "ReadProfileEnvironment TOML .env dispatch");
            string fpBeforeSecond = LocalAgentConnector.ComputeConfigFingerprintForTransport(cxA, textA, LocalAgentTransport.Stdio, null);
            Check(!string.IsNullOrEmpty(fpBeforeSecond), "Fingerprint for TOML bound stdio non-empty");

            Check(LocalAgentConnector.EnableAgent(cxA, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok, "Codex A second stdio enable");
            string textAAgain = File.ReadAllText(cfgA);
            Check(textAAgain == textA, "Idempotent Codex stdio re-enable must reuse credential and leave file byte-identical");
            Check(LocalAgentConnector.ComputeConfigFingerprintForTransport(cxA, textAAgain, LocalAgentTransport.Stdio, null) == fpBeforeSecond,
                "Fingerprint stable across idempotent re-enable");

            Check(LocalAgentConnector.EnableAgent(cxB, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok, "Codex B stdio enable");
            InstanceEnvRecord envRecB = LocalAgentConnector.ReadProfileEnvironment(cxB, File.ReadAllText(cfgB));
            Check(envRecB != null && envRecB.Credential != envRecA.Credential && envRecB.Profile != envRecA.Profile,
                "Distinct Codex instances must hold distinct stdio credentials");
            Check(File.ReadAllText(cfgA) == textAAgain, "Enabling Codex B must not modify Codex A config");

            string wrongKind = textA.Replace("OCU_AGENT_KIND = \"codex\"", "OCU_AGENT_KIND = \"cursor\"");
            Check(LocalAgentConnector.ReadProfileEnvironment(cxA, wrongKind) == null, "Wrong OCU_AGENT_KIND must fail ReadProfileEnvironment");
            Check(LocalAgentConnector.ReadProfileEnvironment(cxA, "{ broken toml [[[") == null, "Broken TOML must return null not throw");

            // 真实 stdio 子进程探活（端到端验证 ProbeStdio 注入 profileEnv 环境）
            string pythonExe = Environment.GetEnvironmentVariable("S4_PYTHON_EXE");
            Check(!string.IsNullOrEmpty(pythonExe) && File.Exists(pythonExe), "S4_PYTHON_EXE provided for stdio probe");
            string stubPath = Path.Combine(root, "s4_mcp_stub.py");
            WriteS4Stub(stubPath);
            string coordDb = (string)envRecA.ToProbeEnvironment()["GEMINI_MCP_COORDINATION_DB"];
            string credSha = Sha256Utf8(envRecA.Credential);
            var probeEnv = LocalAgentConnector.BuildOrReuseInstanceEnvironment(cxA, textA);
            string probeToml = LocalAgentConnector.UpsertTomlStdioSection("model = \"gpt-5\"\n", "open-computeruse",
                pythonExe, new[] { stubPath, "codex", cxA.ProfileFingerprint, credSha, coordDb }, probeEnv);
            WriteFile(cfgA, probeToml);
            var stdioProbeOk = LocalAgentConnector.TestConnectionAsync(
                cxA, LocalAgentTransport.Stdio, null, null, CancellationToken.None).Result;
            Check(stdioProbeOk.Ok, "Bound Codex stdio probe with injected instance env failed: " + stdioProbeOk.Message);

            var badEnv = new Map();
            foreach (var pair in probeEnv) badEnv[pair.Key] = pair.Value;
            badEnv["OCU_INSTANCE_CREDENTIAL"] = new string('b', 64);
            WriteFile(cfgA, LocalAgentConnector.UpsertTomlStdioSection("model = \"gpt-5\"\n", "open-computeruse",
                pythonExe, new[] { stubPath, "codex", cxA.ProfileFingerprint, credSha, coordDb }, badEnv));
            var stdioProbeBad = LocalAgentConnector.TestConnectionAsync(
                cxA, LocalAgentTransport.Stdio, null, null, CancellationToken.None).Result;
            Check(!stdioProbeBad.Ok, "Probe must fail when config stdio credential differs from child expectation");
            WriteFile(cfgA, textA);

            Check(LocalAgentConnector.DisableAgent(cxA, backups).Ok && File.ReadAllText(cfgA) == origA,
                "Codex A disable must restore verbatim original TOML including similar-prefix server");
            Check(LocalAgentConnector.DisableAgent(cxB, backups).Ok && File.ReadAllText(cfgB) == origB,
                "Codex B disable must restore verbatim original TOML");

            // TOML 前缀误伤与引号/字面量键边界 + TomlString 控制字符拒绝
            const string similarOnly = "[mcp_servers.open-computeruse-2]\ncommand = \"x\"\n[mcp_servers.open-computeruse2]\ncommand = \"y\"\n";
            Check(!LocalAgentConnector.InspectTomlEntry(similarOnly, "open-computeruse", out detectedTr) &&
                LocalAgentConnector.RemoveTomlSection(similarOnly, "open-computeruse") == similarOnly,
                "Similar-prefix tables must never match main target or be removed");
            const string quotedToml = "[mcp_servers.\"open-computeruse\"]\ncommand = \"x\"\n[mcp_servers.\"open-computeruse\".env]\nOCU_AGENT_KIND = \"codex\"\n[mcp_servers.'open-computeruse'.extra]\nK = \"v\"\n";
            string qEnvBody;
            Check(LocalAgentConnector.InspectTomlEntry(quotedToml, "open-computeruse", out detectedTr) &&
                LocalAgentConnector.TryExtractTomlSubSection(quotedToml, "open-computeruse", "env", out qEnvBody) &&
                qEnvBody.Contains("OCU_AGENT_KIND") && LocalAgentConnector.RemoveTomlSection(quotedToml, "open-computeruse").Trim().Length == 0,
                "Quoted main/subtable headers and single-quote literal headers must be matched and cleaned");
            bool controlThrew = false;
            try { LocalAgentConnector.UpsertTomlStdioSection("", "open-computeruse", "bad\ncmd", new[] { "a" }); }
            catch (ArgumentException) { controlThrew = true; }
            Check(controlThrew, "TomlString must reject control characters \\r \\n \\0");

            // 2. JSON OpenCode environment 分发 + JSON env 分发 + 统一 ReadProfileEnvironment
            string openBin = Path.Combine(root, "s4-opencode-bin");
            WriteFile(Path.Combine(openBin, "opencode.cmd"), "@echo 1.18.34\r\n");
            string openRoot = Path.Combine(root, "s4-opencode-home");
            string openCfg = Path.Combine(openRoot, "opencode.json");
            WriteFile(openCfg, "{\"mcp\":{}}\n");
            var openFound = DetectBoundKind(LocalAgentKind.OpenCode, root, openBin, null, new[] { openRoot });
            LocalAgentDescriptor oc = openFound.Find(delegate(LocalAgentDescriptor d) { return SamePath(d.ConfigPath, openCfg); });
            Check(oc != null && !string.IsNullOrEmpty(oc.CliPath), "OpenCode instance with fake CLI discovered for dispatch test");
            var ocEnable = LocalAgentConnector.EnableAgent(oc, LocalAgentTransport.Stdio, uvx, null, null, backups);
            Check(ocEnable.Ok, "OpenCode stdio enable failed: " + ocEnable.Message);
            string openRaw = File.ReadAllText(openCfg);
            Check(openRaw.Contains("\"environment\"") && openRaw.Contains("OCU_INSTANCE_CREDENTIAL"), "OpenCode writer must emit environment block");
            InstanceEnvRecord ocReal = LocalAgentConnector.ReadProfileEnvironment(oc, openRaw);
            Check(ocReal != null && ocReal.KindSlug == "opencode", "OpenCode ReadProfileEnvironment dispatch");
            var rootObj = new JavaScriptSerializer().DeserializeObject(openRaw) as Map;
            Map entryObj = null;
            foreach (var kv in rootObj)
            {
                var childMap = kv.Value as Map;
                if (childMap == null) continue;
                object foundEntry;
                if (childMap.TryGetValue("open-computeruse", out foundEntry)) { entryObj = foundEntry as Map; break; }
                foreach (var inner in childMap)
                {
                    var innerMap = inner.Value as Map;
                    if (innerMap != null && innerMap.TryGetValue("open-computeruse", out foundEntry))
                    {
                        entryObj = foundEntry as Map;
                        break;
                    }
                }
                if (entryObj != null) break;
            }
            Check(entryObj != null && entryObj.ContainsKey("environment"), "OpenCode entry located for decoy test");
            entryObj["env"] = new Map { { "OCU_INSTANCE_CREDENTIAL", new string('c', 64) } };
            string decoyJson = new JavaScriptSerializer().Serialize(rootObj);
            InstanceEnvRecord ocRec = LocalAgentConnector.ReadProfileEnvironment(oc, decoyJson);
            Check(ocRec != null && ocRec.KindSlug == "opencode" && ocRec.Credential == ocReal.Credential && ocRec.Credential != new string('c', 64),
                "OpenCode ReadProfileEnvironment must read environment key, not env decoy");

            string curRoot = Path.Combine(root, "s4-cursor-home");
            string curCfg = Path.Combine(curRoot, @".cursor\mcp.json");
            WriteFile(curCfg, "{\"mcpServers\":{}}\n");
            var curFound = DetectBoundKind(LocalAgentKind.Cursor, root, "", null, new[] { curRoot });
            LocalAgentDescriptor cur = curFound.Find(delegate(LocalAgentDescriptor d) { return SamePath(d.ConfigPath, curCfg); });
            Check(cur != null && LocalAgentConnector.EnableAgent(cur, LocalAgentTransport.Stdio, uvx, null, null, backups).Ok, "Cursor stdio enable");
            string curText = File.ReadAllText(curCfg);
            InstanceEnvRecord curRec = LocalAgentConnector.ReadProfileEnvironment(cur, curText);
            Check(curRec != null && curRec.KindSlug == "cursor" && LocalAgentConnector.BuildOrReuseInstanceEnvironment(cur, curText)["OCU_INSTANCE_CREDENTIAL"].Equals(curRec.Credential),
                "Cursor JSON env dispatch and credential reuse");
            Check(LocalAgentConnector.ReadProfileEnvironment(cur, "{ broken json") == null, "Broken JSON returns null for ReadProfileEnvironment");

            // Continue requestOptions.headers HTTP 读取 + 指纹计算
            string contRoot = Path.Combine(root, "s4-continue-home");
            string contCfg = Path.Combine(contRoot, @"mcpServers\open-computeruse.yaml");
            WriteFile(contCfg, "");
            var contFound = DetectBoundKind(LocalAgentKind.Continue, root, "", null, new[] { contRoot });
            LocalAgentDescriptor cont = contFound.Find(delegate(LocalAgentDescriptor d) { return SamePath(d.ConfigPath, contCfg); });
            Check(cont != null, "Continue instance found");
            var contHttp = LocalAgentConnector.EnableAgent(cont, LocalAgentTransport.LocalHttp, null, "gcu-fal.cont-parent", httpUrl, backups);
            Check(contHttp.Ok, "Continue HTTP enable failed: " + contHttp.Message);
            string contUrl, contTok;
            Check(LocalAgentConnector.TryReadConfiguredHttpEntry(cont, File.ReadAllText(contCfg), out contUrl, out contTok) &&
                contTok == LocalAgentConnector.InstanceHttpToken(cont, "gcu-fal.cont-parent") && contTok.StartsWith("gcu-fal.in1.continue.", StringComparison.Ordinal) &&
                !File.ReadAllText(contCfg).Contains("gcu-fal.cont-parent\"") && !string.IsNullOrEmpty(
                    LocalAgentConnector.ComputeConfigFingerprintForTransport(cont, File.ReadAllText(contCfg), LocalAgentTransport.LocalHttp, httpUrl)),
                "Continue requestOptions.headers HTTP entry readback and fingerprint");
            Check(LocalAgentConnector.DisableAgent(cont, backups).Ok, "Continue disable");

            // 3. Safe Mode 拒绝写 in1 HTTP token（不写文件、不产生备份）
            string smCfg = Path.Combine(root, "s4-safe-mode-codex", "config.toml");
            WriteFile(smCfg, origB);
            var smCodex = DetectBoundKind(LocalAgentKind.Codex, root, "", new[] { Path.GetDirectoryName(smCfg) }, null)[0];
            string beforeSm = File.ReadAllText(smCfg);
            var smResult = LocalAgentConnector.EnableAgent(smCodex, LocalAgentTransport.LocalHttp, null, "plain-safe-mode-token", httpUrl, backups);
            Check(!smResult.Ok && smResult.BackupPath == null && File.ReadAllText(smCfg) == beforeSm &&
                smResult.Message.Contains("Safe Mode") && !smResult.Message.Contains("我们"),
                "Safe Mode must refuse in1 HTTP without touching config or creating backup");

            // 4. 轮换/吊销逐实例失败隔离 + 跳过 unbound
            string rotDirA = Path.Combine(root, "s4-rot-a");
            string rotDirB = Path.Combine(root, "s4-rot-b");
            string rotCfgA = Path.Combine(rotDirA, "config.toml");
            string rotCfgB = Path.Combine(rotDirB, "config.toml");
            WriteFile(rotCfgA, "model = \"a\"\n");
            WriteFile(rotCfgB, "model = \"b\"\n");
            var rotFound = DetectBoundKind(LocalAgentKind.Codex, root, "", new[] { rotDirA, rotDirB }, null);
            LocalAgentDescriptor rotA = rotFound.Find(delegate(LocalAgentDescriptor d) { return SamePath(d.ConfigPath, rotCfgA); });
            LocalAgentDescriptor rotB = rotFound.Find(delegate(LocalAgentDescriptor d) { return SamePath(d.ConfigPath, rotCfgB); });
            Check(LocalAgentConnector.EnableAgent(rotA, LocalAgentTransport.LocalHttp, null, "gcu-fal.rot-1", httpUrl, backups).Ok &&
                LocalAgentConnector.EnableAgent(rotB, LocalAgentTransport.LocalHttp, null, "gcu-fal.rot-1", httpUrl, backups).Ok, "Initial HTTP enable for rotation pair");
            LocalAgentDescriptor unbound = new LocalAgentDescriptor
            {
                Kind = LocalAgentKind.Codex, Id = "codex-unbound", DisplayName = "unbound",
                ConfigPath = Path.Combine(root, "nowhere.toml"), IsToml = true,
                State = LocalAgentConfigState.ConfiguredUnverified, DetectedTransport = LocalAgentTransport.LocalHttp
            };

            using (File.Open(rotCfgB, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                List<string> syncMsgs = LocalAgentConnector.SyncHttpAgentsAfterRotation(
                    new List<LocalAgentDescriptor> { rotA, rotB, unbound }, "gcu-fal.rot-2", httpUrl, backups);
                Check(syncMsgs.Count == 2 && syncMsgs.Contains("agent.sync_ok") && syncMsgs.Contains("agent.sync_fail"),
                    "Rotation must isolate locked failure, skip unbound and return per-attempted results: " + string.Join(",", syncMsgs.ToArray()));
            }
            string afterSyncA = File.ReadAllText(rotCfgA), afterSyncB = File.ReadAllText(rotCfgB);
            Check(afterSyncA.Contains(LocalAgentConnector.InstanceHttpToken(rotA, "gcu-fal.rot-2")) &&
                afterSyncB.Contains(LocalAgentConnector.InstanceHttpToken(rotB, "gcu-fal.rot-1")) &&
                !afterSyncB.Contains(LocalAgentConnector.InstanceHttpToken(rotB, "gcu-fal.rot-2")),
                "Instance A rotated to parent 2 while locked instance B kept parent 1");

            using (File.Open(rotCfgB, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                List<string> cleanMsgs = LocalAgentConnector.CleanupHttpAgentsAfterRevocation(
                    new List<LocalAgentDescriptor> { rotA, rotB }, backups);
                Check(cleanMsgs.Count == 2 && cleanMsgs.Contains("agent.cleanup_ok") && cleanMsgs.Contains("agent.cleanup_fail") &&
                    !File.ReadAllText(rotCfgA).Contains("open-computeruse") && File.ReadAllText(rotCfgB).Contains("open-computeruse"),
                    "Revocation cleanup must isolate locked failure and still clean unlocked peer");
            }
            Check(LocalAgentConnector.CleanupHttpAgentsAfterRevocation(new List<LocalAgentDescriptor> { rotB }, backups).Count == 1 &&
                !File.ReadAllText(rotCfgB).Contains("open-computeruse"), "After unlock B cleanup succeeds");

            // 5. Claude Code：CLAUDE_CONFIG_DIR 注入、两次同一 .secret、不碰 .claude.json、参数不含密钥、禁用清理 secret file
            string ccRoot = Path.Combine(root, "s4-cc-home-iso");
            string ccJson = Path.Combine(ccRoot, ".claude.json");
            const string sentinel = "{\"userID\":\"s4-sentinel-keep\"}\n";
            WriteFile(ccJson, sentinel);
            string claudeBin = Path.Combine(root, "s4-claude-bin");
            string claudeLog = Path.Combine(root, "s4-claude-cli.log");
            string fakeClaude = Path.Combine(claudeBin, "claude.cmd");
            WriteFile(fakeClaude, "@echo off\r\necho CLAUDE_CONFIG_DIR=[%CLAUDE_CONFIG_DIR%] ARGS=%*>>\"" + claudeLog + "\"\r\nexit /b 0\r\n");

            var ccFound = DetectBoundKind(LocalAgentKind.ClaudeCode, root, claudeBin, null, new[] { ccRoot });
            LocalAgentDescriptor cc = ccFound.Find(delegate(LocalAgentDescriptor d) { return SamePath(d.ConfigPath, ccJson); });
            Check(cc != null && cc.IsProfileBound && cc.UsesClaudeCli && SamePath(cc.CliPath, fakeClaude), "Bound Claude Code with fake CLI found");

            var ccOn1 = LocalAgentConnector.EnableAgent(cc, LocalAgentTransport.Stdio, uvx, null, null, backups);
            Check(ccOn1.Ok, "Claude Code stdio enable 1: " + ccOn1.Message);
            var ccOn2 = LocalAgentConnector.EnableAgent(cc, LocalAgentTransport.Stdio, uvx, null, null, backups);
            Check(ccOn2.Ok, "Claude Code stdio enable 2: " + ccOn2.Message);

            string ccSecretPath = LocalAgentConnector.InstanceSecretFilePath("claude-code", cc.ProfileFingerprint);
            string secretFileBytesB64 = Convert.ToBase64String(File.ReadAllBytes(ccSecretPath));
            string ccLog = File.ReadAllText(claudeLog);
            string[] logLines = ccLog.Split(new[] { "\r\n", "\n" }, StringSplitOptions.RemoveEmptyEntries);
            Check(logLines.Length == 2, "Expected two claude mcp add invocations, got " + logLines.Length);
            string needle = "--instance-secret-file " + ccSecretPath;
            Check(logLines[0].Contains(needle) && logLines[1].Contains(needle) &&
                logLines[0].Contains("CLAUDE_CONFIG_DIR=[" + ccRoot + "]") && logLines[1].Contains("CLAUDE_CONFIG_DIR=[" + ccRoot + "]"),
                "Claude add must carry --instance-secret-file and instance CLAUDE_CONFIG_DIR: " + ccLog);
            InstanceEnvRecord ccSimRec = null;
            var simArgs = new List<string> { "-u", "-m", "open_computeruse", "--stdio", "--no-bridge", "--instance-secret-file", ccSecretPath };
            var simDict = new Dictionary<string, object>
            {
                {
                    "mcpServers", new Dictionary<string, object>
                    {
                        { "open-computeruse", new Dictionary<string, object> { { "command", pythonExe }, { "args", simArgs } } }
                    }
                }
            };
            string simJson = new JavaScriptSerializer().Serialize(simDict);
            ccSimRec = LocalAgentConnector.ReadProfileEnvironment(cc, simJson);
            Check(ccSimRec != null && ccSimRec.KindSlug == "claude-code" && ccSimRec.Profile == cc.ProfileFingerprint &&
                SamePath(ccSimRec.SecretFilePath, ccSecretPath) && !ccLog.Contains(ccSimRec.Credential),
                "SecretFile ReadProfileEnvironment dispatch and no credential leaked to CLI log");
            Check(!ccLog.Contains(ccSimRec.Credential), "Claude argv must never contain raw secret credential");
            Check(secretFileBytesB64 == Convert.ToBase64String(File.ReadAllBytes(ccSecretPath)) &&
                File.ReadAllText(ccJson) == sentinel, "Same .secret reused and ~/.claude.json untouched");

            var badArgs = new List<string> { "-u", "-m", "open_computeruse", "--stdio", "--no-bridge", "--instance-secret-file", Path.Combine(root, "missing.secret") };
            var badDict = new Dictionary<string, object>
            {
                {
                    "mcpServers", new Dictionary<string, object>
                    {
                        { "open-computeruse", new Dictionary<string, object> { { "command", pythonExe }, { "args", badArgs } } }
                    }
                }
            };
            string nonexistentSecretJson = new JavaScriptSerializer().Serialize(badDict);
            Check(LocalAgentConnector.ReadProfileEnvironment(cc, nonexistentSecretJson) == null,
                "Missing secret file must fail ReadProfileEnvironment validation");
            string in1Sample = "gcu-fal.in1.codex." + ccSimRec.Credential + ".0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
            Check(LocalAgentConnector.SanitizeLogText("token=" + in1Sample).IndexOf(in1Sample, StringComparison.Ordinal) < 0 &&
                LocalAgentConnector.SanitizeLogText("token=" + in1Sample).IndexOf(ccSimRec.Credential, StringComparison.Ordinal) < 0,
                "SanitizeLogText must strip in1 tokens");

            var ccHttp = LocalAgentConnector.EnableAgent(cc, LocalAgentTransport.LocalHttp, null, "gcu-fal.TOKEN_ONE_123456", httpUrl, backups);
            Check(!ccHttp.Ok && !File.ReadAllText(claudeLog).Contains("gcu-fal.TOKEN_ONE_123456") && File.ReadAllText(ccJson) == sentinel,
                "Claude HTTP must refuse without token argv leak or direct .claude.json edit");

            var ccOff = LocalAgentConnector.DisableAgent(cc, backups);
            Check(ccOff.Ok && !File.Exists(ccSecretPath) && File.ReadAllText(ccJson) == sentinel &&
                File.ReadAllText(claudeLog).Contains("mcp remove --scope user open-computeruse"),
                "Claude disable removes registration, cleans secret file and keeps .claude.json sentinel");

            summary["s4_stdin_probe_env_kind"] = "codex";
            summary["s4_codex_fp"] = cxA.ProfileFingerprint;
            summary["s4_in1_parent"] = "gcu-fal.s4-http-parent";
        }
    }
}
