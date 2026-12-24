"""Real-observed Codex 0.163.0 protocol regression for Plan (turn/start) path.

Facts captured from live Codex 0.163.0 on ChatGPT account:
- model/list default is gpt-6.1-terra; inheriting desktop config model can hit 400 model_not_found.
- Every real turn emits turn/moderationMetadata, item/agentMessage/delta, thread/tokenUsage/updated,
  account/rateLimits/updated; stream hiccups emit error with willRetry=true before succeeding.
- Failed turns emit turn/completed status="failed" with nested-JSON error.message.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")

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
namespace OpenComputerUseDesktop { internal static class DesktopView { internal static bool TryReadHubEndpoint(out int port,out string token) { port=0;token="";return false; } } }

class Program {
    static JavaScriptSerializer js = new JavaScriptSerializer { MaxJsonLength = 4194304 };
    static string scenario;
    static void Check(bool b, string m) { if (!b) throw new Exception("Check failed: " + m); }
    static Json J(Json j, string k) { return (Json)j[k]; }
    static string S(Json j, string k) { object v; return j.TryGetValue(k, out v) && v != null ? Convert.ToString(v) : null; }
    static void Emit(object o) { Console.WriteLine(js.Serialize(o)); Console.Out.Flush(); }
    static void Reply(Json req, object body) { Emit(new Json { { "jsonrpc","2.0" }, { "id", req["id"] }, { "result", body } }); }
    static int Fake(string scen) {
        scenario = scen;
        string line;
        while ((line = Console.ReadLine()) != null) {
            var req = js.Deserialize<Json>(line);
            string method = S(req, "method");
            if (method == "initialize") { Reply(req, new { userAgent = "fixture/0.163.0" }); }
            else if (method == "initialized") { }
            else if (method == "account/read") {
                if (scenario == "account-routing-retry" && !File.Exists("acc-retry.flag")) {
                    File.WriteAllText("acc-retry.flag", "1");
                    Emit(new Json { { "jsonrpc", "2.0" }, { "id", req["id"] }, { "error", new { code = -32603, message = "workspace routing discovery timed out" } } });
                    continue;
                }
                Reply(req, new { account = new { type = "chatgpt" } });
            }
            else if (method == "thread/start") {
                var p = J(req, "params");
                Check(S(p, "model") == "gpt-6.1-terra", "thread/start must pin official default model, got: " + S(p, "model"));
                Check(S(p, "modelProvider") == "openai" && S(p, "sandbox") == "read-only" && S(p, "approvalPolicy") == "never", "thread safety params");
                Reply(req, new { thread = new { id = "fixture-thread" }, model = "gpt-6.1-terra", modelProvider = "openai", approvalPolicy = "never", sandbox = new { type = "readOnly", networkAccess = false } });
            }
            else if (method == "turn/start") {
                Check(S(J(req, "params"), "threadId") == "fixture-thread", "turn threadId");
                if (scenario == "rpc-error") {
                    Emit(new Json { { "jsonrpc", "2.0" }, { "id", req["id"] }, { "error", new { code = -32600, message = "Invalid model specified: unsupported-model" } } });
                    continue;
                }
                Reply(req, new { turn = new { id = "fixture-turn" } });
                Emit(new { method = "turn/started", @params = new { threadId = "fixture-thread", turn = new { id = "fixture-turn", status = "inProgress", itemsView = "notLoaded", items = new object[0] } } });
                Emit(new { method = "turn/moderationMetadata", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", metadata = new { } } });
                string value = js.Serialize(new { result = "{\"mode\":\"answer\",\"speech\":\"ok\"}" });
                if (scenario == "good-real") {
                    Emit(new { method = "item/started", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", item = new { type = "reasoning", id = "r1" } } });
                    Emit(new { method = "error", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", willRetry = true, error = new { message = "Reconnecting... 2/5" } } });
                    Emit(new { method = "item/agentMessage/delta", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", delta = "{" } });
                    Emit(new { method = "item/agentMessage/delta", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", delta = "\"result\"" } });
                    Emit(new { method = "item/completed", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", item = new { type = "agentMessage", id = "m1", text = value } } });
                    Emit(new { method = "thread/tokenUsage/updated", @params = new { threadId = "fixture-thread", turnId = "fixture-turn" } });
                    Emit(new { method = "account/rateLimits/updated", @params = new { rateLimits = new { } } });
                    Emit(new { method = "turn/completed", @params = new { threadId = "fixture-thread", turn = new { id = "fixture-turn", status = "completed", itemsView = "summary", items = new object[] { new { type = "agentMessage", id = "m1", text = value } } } } });
                } else if (scenario == "model-missing") {
                    string nested = js.Serialize(new { type = "error", status = 400, error = new { type = "invalid_request_error", message = "The 'gpt-6.3-astra' model is not supported when using Codex with a ChatGPT account.", code = "model_not_found" } });
                    Emit(new { method = "turn/completed", @params = new { threadId = "fixture-thread", turn = new { id = "fixture-turn", status = "failed", itemsView = "notLoaded", items = new object[0], error = new { message = nested } } } });
                } else if (scenario == "fatal-notify") {
                    Emit(new { method = "error", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", willRetry = false, error = new { message = "Rate limit reached for requests" } } });
                } else if (scenario == "auth-error") {
                    Emit(new { method = "turn/completed", @params = new { threadId = "fixture-thread", turn = new { id = "fixture-turn", status = "failed", itemsView = "notLoaded", items = new object[0], error = new { message = "401 Unauthorized: token expired" } } } });
                } else if (scenario == "tool-still-denied") {
                    Emit(new { method = "item/started", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", item = new { type = "commandExecution", id = "c1" } } });
                } else if (scenario == "approval-still-denied") {
                    Emit(new Json { { "id", 777 }, { "method", "item/commandExecution/requestApproval" }, { "params", new { } } });
                } else if (scenario == "mcp-startup-ok" || scenario == "mcp-startup-invalid-status") {
                    Emit(new { method = "mcpServer/startupStatus/updated", @params = new { name = "bg-mcp", status = "starting" } });
                    if (scenario == "mcp-startup-invalid-status") {
                        Emit(new { method = "mcpServer/startupStatus/updated", @params = new { name = "bg-mcp", status = "exec_tool" } });
                        Thread.Sleep(2000);
                        return 0;
                    }
                    if (scenario == "mcp-startup-ok") {
                        Emit(new { method = "mcpServer/startupStatus/updated", @params = new { name = "bg-mcp", status = "ready" } });
                        string val = js.Serialize(new { result = "{\"mode\":\"answer\",\"speech\":\"mcp-ok\"}" });
                        Emit(new { method = "item/completed", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", item = new { type = "agentMessage", id = "m1", text = val } } });
                        Emit(new { method = "turn/completed", @params = new { threadId = "fixture-thread", turn = new { id = "fixture-turn", status = "completed", itemsView = "summary", items = new object[] { new { type = "agentMessage", id = "m1", text = val } } } } });
                    }
                } else if (scenario == "bare-inner-json" || scenario == "plain-prose-result") {
                    string val = scenario == "bare-inner-json"
                        ? "{\"mode\":\"answer\",\"speech\":\"bare-ok\"}"
                        : "{\"result\":\"Plain answer 2\"}";
                    Emit(new { method = "item/completed", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", item = new { type = "agentMessage", id = "m1", text = val } } });
                    Emit(new { method = "turn/completed", @params = new { threadId = "fixture-thread", turn = new { id = "fixture-turn", status = "completed", itemsView = "summary", items = new object[] { new { type = "agentMessage", id = "m1", text = val } } } } });
                } else if (scenario == "warning-metadata-fallback" || scenario == "warning-unknown-denied") {
                    string wmsg = scenario == "warning-metadata-fallback"
                        ? "Model metadata for `gpt-6.1-terra` not found. Defaulting to fallback metadata; this can degrade performance and cause issues."
                        : "Unrecognized policy override warning";
                    Emit(new { method = "warning", @params = new { threadId = "fixture-thread", message = wmsg } });
                    if (scenario == "warning-metadata-fallback") {
                        string val = js.Serialize(new { result = "{\"mode\":\"answer\",\"speech\":\"warn-ok\"}" });
                        Emit(new { method = "item/completed", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", item = new { type = "agentMessage", id = "m1", text = val } } });
                        Emit(new { method = "turn/completed", @params = new { threadId = "fixture-thread", turn = new { id = "fixture-turn", status = "completed", itemsView = "summary", items = new object[] { new { type = "agentMessage", id = "m1", text = val } } } } });
                    }
                } else if (scenario == "account-routing-retry") {
                    string val = js.Serialize(new { result = "{\"mode\":\"answer\",\"speech\":\"retry-ok\"}" });
                    Emit(new { method = "item/completed", @params = new { threadId = "fixture-thread", turnId = "fixture-turn", item = new { type = "agentMessage", id = "m1", text = val } } });
                    Emit(new { method = "turn/completed", @params = new { threadId = "fixture-thread", turn = new { id = "fixture-turn", status = "completed", itemsView = "summary", items = new object[] { new { type = "agentMessage", id = "m1", text = val } } } } });
                }
            }
            else throw new Exception("unexpected method: " + method);
        }
        return 0;
    }
    static Task<string> Run(string scen) {
        string dir = Path.Combine(Environment.CurrentDirectory, "run-" + scen);
        Directory.CreateDirectory(dir);
        return RunWithConsent(scen, dir);
    }
    static async Task<string> RunWithConsent(string scen, string dir) {
        string reason;
        string gen = CodexExperimental.Enable();
        var s = new PlannerSettings { Provider = 6, Model = "Codex", Endpoint = "", Key = "", Pixels = false, CodexGeneration = gen };
        s.SaveLocal();
        s = PlannerSettings.ResolveEffective(out reason);
        var p = new ProcessStartInfo(System.Reflection.Assembly.GetExecutingAssembly().Location, "fake " + scen) { WorkingDirectory = dir, UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true };
        try { return await CodexExperimental.RunProtocol(s, p, dir, "fixture instructions", "fixture prompt", CancellationToken.None, false); }
        finally { CodexExperimental.Disable(); }
    }
    static void ExpectError(string scen, string expectedKey, string mustContainInDetail, string mustNotContainInDetail) {
        try { Run(scen).GetAwaiter().GetResult(); throw new Exception(scen + " unexpectedly succeeded"); }
        catch (PlannerConnectionException ex) {
            Check(ex.ErrorKey == expectedKey, scen + " wrong key: " + ex.ErrorKey + " detail=" + ex.Detail);
            if (mustContainInDetail != null) Check(ex.Detail != null && ex.Detail.Contains(mustContainInDetail), scen + " detail missing '" + mustContainInDetail + "': " + ex.Detail);
            if (mustNotContainInDetail != null) Check(ex.Detail == null || !ex.Detail.Contains(mustNotContainInDetail), scen + " detail should be unwrapped, got: " + ex.Detail);
            string formatted = ex.Format("BASE");
            Check(formatted.StartsWith("BASE") && (ex.Detail == null || formatted.EndsWith(ex.Detail)), "Format contract");
        }
    }
    static int Main(string[] args) {
        try {
            if (args.Length > 0) return Fake(args[1]);
            string ok = Run("good-real").GetAwaiter().GetResult();
            Check(CodexExperimental.ValidateTurn(ok).Speech == "ok", "good-real ValidateTurn result");
            ExpectError("model-missing", "model_connection.codex_model_error", "model is not supported", "{\\");
            ExpectError("fatal-notify", "model_connection.codex_model_error", "Rate limit reached", null);
            ExpectError("auth-error", "model_connection.codex_login", "401", null);
            ExpectError("rpc-error", "model_connection.codex_model_error", "Invalid model specified", null);
            ExpectError("tool-still-denied", "model_connection.codex_protocol", "proto_item_type", null);
            ExpectError("approval-still-denied", "model_connection.codex_protocol", null, null);
            string mcpOk = Run("mcp-startup-ok").GetAwaiter().GetResult();
            Check(CodexExperimental.ValidateTurn(mcpOk).Speech == "mcp-ok", "mcp-startup-ok result");
            ExpectError("mcp-startup-invalid-status", "model_connection.codex_protocol", "proto_notify", null);
            Check(CodexExperimental.ValidateTurn(Run("bare-inner-json").GetAwaiter().GetResult()).Speech == "bare-ok", "bare-inner-json unwrap");
            Check(CodexExperimental.ValidateTurn(Run("plain-prose-result").GetAwaiter().GetResult()).Speech == "Plain answer 2", "plain-prose-result unwrap");
            Check(CodexExperimental.ValidateTurn(Run("account-routing-retry").GetAwaiter().GetResult()).Speech == "retry-ok", "account-routing-retry result");
            Check(CodexExperimental.ValidateTurn(Run("warning-metadata-fallback").GetAwaiter().GetResult()).Speech == "warn-ok", "warning-metadata-fallback result");
            ExpectError("warning-unknown-denied", "model_connection.codex_protocol", "proto_notify", null);
            Console.WriteLine("real Plan contract OK");
            return 0;
        } catch (Exception e) { Console.Error.WriteLine(e); return 1; }
    }
}
'''


@unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows C# harness")
class CodexRealPlanContractTests(unittest.TestCase):
    def test_real_observed_notifications_and_error_classification(self):
        with tempfile.TemporaryDirectory(prefix="ocu-plan-contract-") as tmp:
            path = Path(tmp)
            state = path / "state"
            state.mkdir()
            code = path / "Fixture.cs"
            code.write_text(HARNESS, encoding="utf-8")
            exe = path / "Fixture.exe"
            cmd = [
                str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5", "/codepage:65001",
                f"/out:{exe}",
                *[f"/reference:{CSC.parent / n}" for n in ("System.Net.Http.dll", "System.Security.dll", "System.Web.Extensions.dll")],
                str(code), str(ROOT / "desktop/AppPaths.cs"), str(ROOT / "desktop/TextPlanner.cs"),
                str(ROOT / "desktop/AcpAgentClient.cs"), str(ROOT / "desktop/CandidateUnicode.cs"), str(ROOT / "desktop/DshHostClient.cs"),
            ]
            build = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            import hashlib
            import winreg
            marker = "\\".join(("Software", "OpenComputerUse", "ExperimentalNativeCodex",
                               hashlib.sha256(str(state.resolve()).rstrip("\\/").upper().encode("utf-8")).hexdigest().upper()))
            env = dict(os.environ, GEMINI_MCP_STATE_DIR=str(state))
            try:
                run = subprocess.run([str(exe)], env=env, cwd=tmp, capture_output=True, text=True,
                                     encoding="utf-8", errors="replace", timeout=90)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertIn("real Plan contract OK", run.stdout)
            finally:
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, marker)
                except FileNotFoundError:
                    pass

    def test_locales_and_ui_surface_detail(self):
        required_keys = set()
        bad = []
        import re
        pat = re.compile(r"(我们|我們|\bwe\b|\bour\b|\bus\b)", re.I)
        names = ["zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU"]
        for name in names:
            d = json.loads((ROOT / "desktop" / "locales" / f"{name}.json").read_text(encoding="utf-8"))
            required_keys.add(frozenset(d.keys()))
            for k, v in d.items():
                if isinstance(v, str) and pat.search(v):
                    bad.append((name, k, v))
            self.assertTrue(d.get("model_connection.codex_model_error"), name)
            self.assertIn("gpt-6.1-terra", d.get("model_connection.codex_text_only", ""), name)
        self.assertEqual(len(required_keys), 1, "all 9 locale key sets must match")
        self.assertEqual(bad, [])
        win = (ROOT / "desktop" / "LocalModelConnectionWindow.cs").read_text(encoding="utf-8")
        self.assertIn('check.Message', win)
        bar = (ROOT / "desktop" / "TextBar.cs").read_text(encoding="utf-8")
        self.assertEqual(bar.count("ex.Format(I18n.T(ex.ErrorKey))"), 3)


if __name__ == "__main__":
    unittest.main()