"""Codex native probe regression: notifications, concurrency, zero model requests, config overrides.

Synthetic child processes only; never launches the real Codex binary or sends model requests.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

HARNESS = r'''
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using OpenComputerUseDesktop;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop { internal static class I18n { internal static string T(string k) { return k; } internal static string F(string k, params object[] a) { return k; } } internal static class DesktopView { internal static bool TryReadHubEndpoint(out int port, out string token) { port = 0; token = ""; return false; } } }

class ProbeFixture {
    static JavaScriptSerializer js = new JavaScriptSerializer();
    static readonly object emitLock = new object();
    static int accountReads = 0;
    static bool accountReplied = false;
    static void Check(bool b, string s) { if (!b) throw new Exception(s); }
    static Json J(object o) { return o as Json; }
    static string S(Json j, string k) { object v; return j != null && j.TryGetValue(k, out v) ? Convert.ToString(v) : ""; }
    static void Emit(object o) { lock (emitLock) { Console.WriteLine(js.Serialize(o)); Console.Out.Flush(); } }
    static void Reply(object id, object body) { Emit(new Json { { "id", id }, { "result", body } }); }

    static int Fake(string scenario) {
        string line;
        while ((line = Console.ReadLine()) != null) {
            var req = js.Deserialize<Json>(line);
            string method = S(req, "method");
            if (method == "initialize") {
                Reply(req["id"], new { });
                Emit(new { method = "remoteControl/status/changed", @params = new { status = scenario == "rc-enabled" ? "connected" : "disabled" } });
                Emit(new { method = "account/updated", @params = new { authMode = "chatgpt", planType = "plus" } });
            } else if (method == "initialized") {
            } else if (method == "account/read") {
                int idx = Interlocked.Increment(ref accountReads);
                if (scenario == "slow-account" && idx == 1) {
                    object slowId = req["id"];
                    var t = new Thread(() => { Thread.Sleep(20000); Reply(slowId, new { account = new { type = "chatgpt" } }); });
                    t.IsBackground = true;
                    t.Start();
                } else {
                    string type = (scenario == "api-account") ? "apiKey" : "chatgpt";
                    Reply(req["id"], new { account = new { type = type } });
                    accountReplied = true;
                }
            } else if (method == "thread/start") {
                var p = J(req["params"]);
                Check(S(p, "sandbox") == "read-only" && S(p, "approvalPolicy") == "never" && Object.Equals(p["ephemeral"], true), "thread sandbox");
                var cfg = J(p["config"]);
                Check(cfg != null && Object.Equals(cfg["features.shell_tool"], false), "shell feature off");
                Check(cfg != null && Object.Equals(cfg["mcp_servers.fixture_mcp.enabled"], false), "fixture MCP disabled in thread config");
                Reply(req["id"], new { thread = new { id = "t-probe" }, model = "fixture-model", modelProvider = "openai", approvalPolicy = "never", sandbox = new { type = "readOnly", networkAccess = false } });
                Emit(new { method = "thread/started", @params = new { thread = new { id = "t-probe" } } });
            } else if (method == "turn/start") {
                if (!accountReplied) { File.WriteAllText("turn-before-account", "yes"); throw new Exception("turn/start before account verified"); }
                Reply(req["id"], new { turn = new { id = "turn-1" } });
                Emit(new { method = "item/completed", @params = new { threadId = "t-probe", turnId = "turn-1", item = new { type = "agentMessage", text = "{\"result\":\"ok\"}" } } });
                var items = new object[] { new { type = "agentMessage", text = "{\"result\":\"ok\"}" } };
                Emit(new { method = "turn/completed", @params = new { threadId = "t-probe", turn = new { id = "turn-1", status = "completed", items = items, itemsView = "full" } } });
            }
        }
        return 0;
    }

    static TimeSpan RunProbe(PlannerSettings s, string scenario, bool shouldOk, string expectedKey, bool isPlan = false) {
        string cwd = Environment.CurrentDirectory;
        var psi = new ProcessStartInfo(System.Reflection.Assembly.GetExecutingAssembly().Location, "fake " + scenario) {
            WorkingDirectory = cwd, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        };
        var sw = Stopwatch.StartNew();
        try {
            string r = CodexExperimental.RunProtocol(s, psi, cwd, "instructions", "hi", CancellationToken.None, !isPlan).GetAwaiter().GetResult();
            Check(shouldOk, "run unexpectedly succeeded when expected failure " + expectedKey);
            if (!isPlan) Check(r == "", "probe returned non-empty");
        } catch (PlannerConnectionException e) {
            Check(!shouldOk, "run expected ok but got " + e.ErrorKey);
            Check(e.ErrorKey == expectedKey, "wrong error key: got " + e.ErrorKey + " expected " + expectedKey);
        } finally { sw.Stop(); }
        return sw.Elapsed;
    }

    static void Main(string[] args) {
        if (args.Length > 0) { Environment.Exit(Fake(args[1])); return; }
        string dir = Environment.CurrentDirectory;
        string codexHome = Path.Combine(dir, "fake-codex-home");
        Directory.CreateDirectory(codexHome);
        File.WriteAllText(Path.Combine(codexHome, "config.toml"),
            "[mcp_servers.fixture_mcp]\ncommand = \"node\"\n\n" +
            "[mcp_servers.\"open-computeruse\"]\ncommand = \"uvx\"\n\n" +
            "[plugins.\"browser@openai-bundled\"]\nenabled = true\n\n" +
            "[mcp_servers.bad name]\ncommand = \"x\"\n\n" +
            "[mcp_servers.evil] extra\n");
        Environment.SetEnvironmentVariable("CODEX_HOME", codexHome);

        var list = new List<string>();
        CodexExperimental.ParseToolOverrideLine("[mcp_servers.fixture_mcp]", "mcp_servers", list);
        CodexExperimental.ParseToolOverrideLine("[mcp_servers.\"open-computeruse\"]", "mcp_servers", list);
        CodexExperimental.ParseToolOverrideLine("[plugins.\"browser@openai-bundled\"]", "plugins", list);
        CodexExperimental.ParseToolOverrideLine("[mcp_servers.bad name]", "mcp_servers", list);
        CodexExperimental.ParseToolOverrideLine("[mcp_servers.evil] extra", "mcp_servers", list);
        CodexExperimental.ParseToolOverrideLine("[mcp_servers.\"a=b\"]", "mcp_servers", list);
        Check(list.Count == 3, "parser whitelist failed: count=" + list.Count);

        string generation = CodexExperimental.Enable();
        var s = new PlannerSettings { Provider = 6, Model = "Codex", Endpoint = "", Key = "", Pixels = false, CodexGeneration = generation };
        // Save route for Plan's non-probe Check(SameRoute(...)) requirement.
        s.SaveLocal();

        if (File.Exists("turn-before-account")) File.Delete("turn-before-account");
        var tNormal = RunProbe(s, "normal", true, "");
        Check(!File.Exists("turn-before-account"), "probe sent model turn");

        var tApi = RunProbe(s, "api-account", false, "model_connection.codex_login");
        Check(tApi.TotalSeconds < 5, "apiKey account rejection was too slow: " + tApi.TotalSeconds);

        RunProbe(s, "rc-enabled", false, "model_connection.codex_protocol");

        // Slow account query (20s backend stall): probe must still pass via read-only thread within 15s and never send turn.
        if (File.Exists("turn-before-account")) File.Delete("turn-before-account");
        var tSlow = RunProbe(s, "slow-account", true, "");
        Check(tSlow.TotalSeconds >= 10 && tSlow.TotalSeconds < 15, "slow account probe duration out of bounds: " + tSlow.TotalSeconds);

        // Real Plan path must still wait for slow account/read to return chatgpt before sending turn/start.
        RunProbe(s, "slow-account", true, "", true);
        Check(!File.Exists("turn-before-account"), "Plan sent model turn before verified account");

        CodexExperimental.Disable();
        Console.WriteLine("probe fix fixture OK");
    }
}
'''


class CodexProbeFixTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows C# harness")
    def test_probe_ordering_notifications_and_overrides(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            exe = path / "ProbeFixture.exe"
            code = path / "ProbeFixture.cs"
            state = path / "state"
            state.mkdir()
            code.write_text(HARNESS, encoding="utf-8")
            refs = [f"/reference:{CSC.parent / n}" for n in ("System.Net.Http.dll", "System.Security.dll", "System.Web.Extensions.dll")]
            cmd = [
                str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5", "/codepage:65001",
                f"/out:{exe}", *refs, str(code),
                str(ROOT / "desktop/AppPaths.cs"), str(ROOT / "desktop/TextPlanner.cs"),
                str(ROOT / "desktop/AcpAgentClient.cs"), str(ROOT / "desktop/CandidateUnicode.cs"),
                str(ROOT / "desktop/DshHostClient.cs"),
            ]
            built = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            env = dict(os.environ, GEMINI_MCP_STATE_DIR=str(state))
            import winreg
            marker = chr(92).join((
                "Software", "OpenComputerUse", "ExperimentalNativeCodex",
                hashlib.sha256(str(state.resolve()).rstrip(chr(92) + "/").upper().encode("utf-8")).hexdigest().upper(),
            ))
            try:
                result = subprocess.run([str(exe)], env=env, cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("probe fix fixture OK", result.stdout)
            finally:
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, marker)
                except FileNotFoundError:
                    pass

    def test_config_toml_and_hash_unchanged_constraints(self):
        code = (ROOT / "desktop/TextPlanner.cs").read_text(encoding="utf-8")
        native = code[code.index("internal static class CodexExperimental"):]
        overrides_part = native[native.index("private static List<string> ExternalToolOverrides()"):]
        overrides_part = overrides_part[:overrides_part.index("private static ProcessStartInfo StartInfo")]
        self.assertNotIn("File.Write", overrides_part)
        self.assertIn('case "remoteControl/status/changed":', native)
        self.assertIn('Str(Obj(m,"params"),"status") == "disabled"', native)
        self.assertIn('Str(Obj(m,"params"),"authMode") == "chatgpt"', native)
        self.assertIn('message.ContainsKey("method") && message.ContainsKey("id")', native)


if __name__ == "__main__":
    unittest.main()
