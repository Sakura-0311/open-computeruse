"""End-to-end tests for LocalAgentConnector test-connection state machine.

Covers: immediate result structure, five failure categories (uvx missing / process start /
handshake timeout / protocol mismatch / instance-port conflict), 15s timeout ceiling and
process-tree cleanup, persistence across simulated console restarts with config-fingerprint
invalidation, log redaction, and all 9 locale dictionaries (placeholders and no plural self-reference).
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"


FAKE_UVX_CS = r"""
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading;

internal static class FakeUvx
{
    private static int Main(string[] args)
    {
        Console.OutputEncoding = new System.Text.UTF8Encoding(false);
        if (args.Length >= 1 && args[0] == "--sleeper")
        {
            Thread.Sleep(120000);
            return 0;
        }

        string dir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
        string mode = File.ReadAllText(Path.Combine(dir, "mode.txt")).Trim();

        if (mode == "hang")
        {
            string self = Assembly.GetExecutingAssembly().Location;
            var psi = new ProcessStartInfo(self, "--sleeper")
            {
                UseShellExecute = false,
                CreateNoWindow = true
            };
            var child = Process.Start(psi);
            string pidFile = null;
            for (int i = 0; i < args.Length - 1; i++)
            {
                if (args[i] == "--pidfile") pidFile = args[i + 1];
            }
            if (!string.IsNullOrEmpty(pidFile))
                File.WriteAllText(pidFile, Process.GetCurrentProcess().Id + "," + child.Id);
            Console.Error.WriteLine("Downloading opencv-python-headless (45.6MiB)");
            Console.Error.Flush();
            Thread.Sleep(120000);
            return 0;
        }

        if (mode == "hotkey")
        {
            Console.Error.WriteLine("Emergency stop Esc is unavailable. MCP was not started. Close the conflicting process and retry.");
            Console.Error.Flush();
            return 23;
        }

        if (mode == "portconflict")
        {
            Console.Error.WriteLine("OSError: [WinError 10048] Only one usage of each socket address is normally permitted 127.0.0.1:8001");
            Console.Error.Flush();
            return 1;
        }

        if (mode == "earlyexit")
        {
            Console.Error.WriteLine("Traceback: RuntimeError: Python runtime missing or broken");
            Console.Error.Flush();
            return 7;
        }

        if (mode == "nonjson")
        {
            for (int i = 1; i <= 6; i++)
                Console.Out.WriteLine("not a json rpc banner line " + i);
            Console.Out.Flush();
            Thread.Sleep(10000);
            return 0;
        }

        string input;
        while ((input = Console.In.ReadLine()) != null)
        {
            if (input.IndexOf("\"initialize\"", StringComparison.Ordinal) >= 0)
            {
                if (mode == "rpcerror")
                    Console.Out.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":1,\"error\":{\"code\":-32601,\"message\":\"Method not found\"}}");
                else
                    Console.Out.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{\"protocolVersion\":\"2025-03-26\",\"serverInfo\":{\"name\":\"fake-ocu\",\"version\":\"4.0.0\"}}}");
            }
            else if (input.IndexOf("\"tools/list\"", StringComparison.Ordinal) >= 0)
            {
                if (mode == "notool")
                    Console.Out.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":2,\"result\":{\"tools\":[{\"name\":\"other_tool\"}]}}");
                else
                    Console.Out.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":2,\"result\":{\"tools\":[{\"name\":\"get_status\"}]}}");
            }
            else if (input.IndexOf("\"tools/call\"", StringComparison.Ordinal) >= 0)
            {
                Console.Out.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":3,\"result\":{\"content\":[{\"type\":\"text\",\"text\":\"{\\\"ok\\\":true}\"}],\"isError\":false}}");
            }
            Console.Out.Flush();
        }
        return 0;
    }
}
"""


HARNESS_CS = r"""
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop
{
    internal static class TestConnectionHarness
    {
        private static void Assert(bool cond, string msg)
        {
            if (!cond) throw new Exception("ASSERT FAILED: " + msg);
        }

        private static string JsonEsc(string s)
        {
            return s.Replace("\\", "\\\\").Replace("\"", "\\\"");
        }

        private static void WriteJsonConfig(string path, string command, string[] args)
        {
            var sb = new StringBuilder();
            sb.Append("{\"mcpServers\":{\"open-computeruse\":{\"command\":\"" + JsonEsc(command) + "\",\"args\":[");
            for (int i = 0; i < args.Length; i++)
            {
                if (i > 0) sb.Append(",");
                sb.Append("\"" + JsonEsc(args[i]) + "\"");
            }
            sb.Append("]}}}");
            File.WriteAllText(path, sb.ToString(), new UTF8Encoding(false));
        }

        private static void WriteTomlConfig(string path, string command, string[] args)
        {
            var sb = new StringBuilder();
            sb.Append("[mcp_servers.open-computeruse]\r\ncommand = \"" + JsonEsc(command) + "\"\r\nargs = [");
            for (int i = 0; i < args.Length; i++)
            {
                if (i > 0) sb.Append(", ");
                sb.Append("\"" + JsonEsc(args[i]) + "\"");
            }
            sb.Append("]\r\n");
            File.WriteAllText(path, sb.ToString(), new UTF8Encoding(false));
        }

        private static LocalAgentDescriptor MakeDesc(string root, string name, string exe, string[] args, bool isToml, bool configInOtherFile)
        {
            string dir = Path.Combine(root, "cfg-" + name);
            Directory.CreateDirectory(dir);
            string cfgPath = Path.Combine(dir, isToml ? "config.toml" : "mcp_config.json");
            if (isToml) WriteTomlConfig(cfgPath, exe, args);
            else WriteJsonConfig(cfgPath, exe, args);
            var kind = isToml ? LocalAgentKind.Codex : LocalAgentKind.Antigravity;
            string id = isToml ? "codex" : "antigravity";
            string label = isToml ? "Codex" : "Antigravity";
            var desc = LocalAgentConnector.InspectAgent(kind, id, label, cfgPath, cfgPath, null, isToml, false);
            return desc;
        }

        private static LocalAgentOpResult RunTest(LocalAgentDescriptor desc)
        {
            return LocalAgentConnector.TestConnectionAsync(desc, LocalAgentTransport.Stdio, null, null).GetAwaiter().GetResult();
        }

        private static bool IsPidAlive(int pid)
        {
            try
            {
                using (var p = Process.GetProcessById(pid))
                    return !p.HasExited;
            }
            catch (Exception) { return false; }
        }

        private static void VerifyFailureShape(LocalAgentOpResult r, LocalAgentTestCategory expected, string tag)
        {
            Assert(!r.Ok, tag + " expected failure");
            Assert(r.Category == expected, tag + " category expected " + expected + " got " + r.Category + " msg=" + r.Message);
            Assert(!string.IsNullOrWhiteSpace(r.Message), tag + " empty message");
            Assert(!r.Message.StartsWith("agent.", StringComparison.Ordinal), tag + " raw locale key leaked: " + r.Message);
            Assert(r.Message.IndexOf("{0}", StringComparison.Ordinal) < 0, tag + " unfilled placeholder: " + r.Message);
            Assert(r.Message.Length >= 12, tag + " message is not human-readable enough: " + r.Message);
            string catLabel = LocalAgentConnector.CategoryLabel(r.Category);
            Assert(!string.IsNullOrWhiteSpace(catLabel) && !catLabel.StartsWith("agent.", StringComparison.Ordinal),
                tag + " category label invalid: " + catLabel);
            Console.WriteLine("PASS " + tag + " [" + catLabel + "] (" + r.ElapsedMs + "ms): " + r.Message.Substring(0, Math.Min(110, r.Message.Length)));
        }

        public static void Main(string[] args)
        {
            string root = args[0];
            string bins = args[1];

            // Ensure state dir is isolated (set by Python harness via GEMINI_MCP_STATE_DIR).
            string userData = AppPaths.GetUserDataDir();
            Assert(Path.GetFullPath(userData).StartsWith(Path.GetFullPath(root), StringComparison.OrdinalIgnoreCase),
                "AppPaths.GetUserDataDir must be isolated inside test root, got " + userData);

            // 1. 9-locale verification: every new key present, placeholders formatted, no plural self-reference.
            string[] locales = new string[] { "zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU" };
            var banRegex = new Regex("(我们|我們|\\bwe\\b|\\bour\\b|\\bnous\\b|\\bwir\\b|\\buns\\b|\\bnoi\\b|\\bмы\\b)", RegexOptions.IgnoreCase);
            string[] mustKeys = new string[]
            {
                "agent.state_verified", "agent.test_log_button", "agent.test_log_open_failed",
                "agent.test_running_row", "agent.verified_row", "agent.test_fail_row",
                "agent.fail_cat_uvx", "agent.fail_cat_start", "agent.fail_cat_timeout", "agent.fail_cat_protocol", "agent.fail_cat_conflict",
                "agent.fail_uvx_not_found", "agent.fail_uvx_path_invalid", "agent.fail_config_entry",
                "agent.fail_process_start", "agent.fail_process_exit", "agent.fail_handshake_timeout_uv",
                "agent.warmup_preparing", "agent.warmup_ready", "agent.warmup_wait", "agent.warmup_failed",
                "agent.warmup_cancelled", "agent.warmup_error_timeout", "agent.warmup_error_exit", "agent.warmup_error_generic",
                "agent.fail_handshake_timeout", "agent.fail_tools_timeout", "agent.fail_tools_check",
                "agent.fail_protocol_rpc_error", "agent.fail_protocol_not_json", "agent.fail_protocol_http_status",
                "agent.fail_http_auth", "agent.fail_http_timeout", "agent.fail_conflict_hotkey",
                "agent.fail_conflict_port", "agent.fail_conflict_port_detail", "agent.fail_no_stderr_hint",
                "agent.fail_waiting_silently", "agent.fail_unexpected", "agent.test_ok_msg"
            };
            foreach (string loc in locales)
            {
                I18n.SetLocale(loc, false);
                foreach (string k in mustKeys)
                {
                    string v = I18n.T(k);
                    Assert(!string.IsNullOrWhiteSpace(v) && v != k, loc + " missing key " + k);
                    Assert(!banRegex.IsMatch(v), loc + " banned plural self-reference in " + k + ": " + v);
                }
                string verifiedRow = I18n.F("agent.verified_row", "2.4", "open-computeruse", "4.0.0");
                Assert(verifiedRow.Contains("2.4") && verifiedRow.Contains("4.0.0") && !verifiedRow.Contains("{"), loc + " verified_row format bad: " + verifiedRow);
                string procExit = I18n.F("agent.fail_process_exit", "23", "sample");
                Assert(procExit.Contains("23") && procExit.Contains("sample") && !procExit.Contains("{1}"), loc + " fail_process_exit format bad: " + procExit);
                var cats = new LocalAgentTestCategory[] {
                    LocalAgentTestCategory.UvxMissing, LocalAgentTestCategory.ProcessStartFailed,
                    LocalAgentTestCategory.HandshakeTimeout, LocalAgentTestCategory.ProtocolMismatch,
                    LocalAgentTestCategory.InstanceConflict };
                foreach (var c in cats) Assert(!LocalAgentConnector.CategoryLabel(c).StartsWith("agent."), loc + " category label key leak");
            }
            Console.WriteLine("PASS 9 locales: 32 keys, placeholders, category labels, no plural self-reference");
            I18n.SetLocale("zh-CN", false);

            // 2. Start 14s timeout hang scenario in background while running fast scenarios.
            string pidFile = Path.Combine(root, "hang_pids.txt");
            var hangDesc = MakeDesc(root, "hang", Path.Combine(bins, "hang", "uvx.exe"), new string[] { "--pidfile", pidFile }, false, false);
            var hangSw = Stopwatch.StartNew();
            Task<LocalAgentOpResult> hangTask = Task.Run(() => LocalAgentConnector.TestConnectionAsync(hangDesc, LocalAgentTransport.Stdio, null, null).GetAwaiter().GetResult());

            // 3. Success + persistence + restart reload + fingerprint invalidation for Antigravity (JSON) and Codex (TOML).
            foreach (bool isToml in new bool[] { false, true })
            {
                string tag = isToml ? "Codex-TOML" : "Antigravity-JSON";
                string exe = Path.Combine(bins, "happy", "uvx.exe");
                var desc = MakeDesc(root, "ok-" + isToml, exe, LocalAgentConnector.StdioArgs, isToml, false);
                LocalAgentConnector.ClearPersistedVerification(desc.Id);
                LocalAgentConnector.RefreshAgentConfigState(desc);
                Assert(!desc.VerifiedConnected, tag + " should start unverified");
                var ok = RunTest(desc);
                Assert(ok.Ok && ok.Category == LocalAgentTestCategory.None, tag + " expected success got: " + ok.Category + " " + ok.Message);
                Assert(ok.ServerName == "fake-ocu" && ok.ServerVersion == "4.0.0", tag + " server info mismatch: " + ok.ServerName + " " + ok.ServerVersion);
                Assert(ok.ElapsedMs >= 0 && ok.ElapsedMs < LocalAgentConnector.DefaultTestTimeoutMs, tag + " elapsed out of range: " + ok.ElapsedMs);
                Assert(desc.VerifiedConnected && desc.VerifiedElapsedMs >= 0, tag + " descriptor not marked verified");

                // Simulate console restart by constructing a brand-new descriptor from disk.
                var restarted = MakeDesc(root, "ok-" + isToml, exe, LocalAgentConnector.StdioArgs, isToml, false);
                Assert(restarted.VerifiedConnected, tag + " persisted verification lost on reload");
                Assert(restarted.State == LocalAgentConfigState.Connected, tag + " persisted state expected Connected got " + restarted.State);
                Assert(restarted.VerifiedServerName == "fake-ocu" && restarted.VerifiedServerVersion == "4.0.0", tag + " persisted instance info missing");
                Assert(restarted.VerifiedElapsedMs == desc.VerifiedElapsedMs, tag + " persisted elapsed mismatch");

                // Fingerprint invalidation when config args change.
                var changedArgs = new List<string>(LocalAgentConnector.StdioArgs);
                changedArgs.Add("--extra-ignored-arg");
                string[] arr = changedArgs.ToArray();
                if (isToml) WriteTomlConfig(restarted.ConfigPath, exe, arr);
                else WriteJsonConfig(restarted.ConfigPath, exe, arr);
                LocalAgentConnector.RefreshAgentConfigState(restarted);
                Assert(!restarted.VerifiedConnected && restarted.State == LocalAgentConfigState.ConfiguredUnverified,
                    tag + " fingerprint change did not invalidate verification");
                Console.WriteLine("PASS " + tag + " success, persistence across restart, fingerprint invalidation");

                // ClearPersistedVerification also works.
                LocalAgentConnector.ClearPersistedVerification(desc.Id);
                LocalAgentConnector.RefreshAgentConfigState(restarted);
                Assert(!restarted.VerifiedConnected, tag + " ClearPersistedVerification failed");
            }

            // 4. uvx missing / path invalid (user edits config to broken path).
            var badPathExe = Path.Combine(root, "no-such-dir-xyz", "uvx.exe");
            var uvxMissingDesc = MakeDesc(root, "bad-uvx", badPathExe, LocalAgentConnector.StdioArgs, false, false);
            var rUvx = RunTest(uvxMissingDesc);
            VerifyFailureShape(rUvx, LocalAgentTestCategory.UvxMissing, "UvxMissing");
            Assert(rUvx.ElapsedMs < 3000, "UvxMissing should fail fast, got " + rUvx.ElapsedMs);
            Assert(rUvx.Message.Contains("uvx"), "UvxMissing message should mention uvx");

            // 5. Process start failure: child exits immediately with code 7 and stderr.
            var earlyDesc = MakeDesc(root, "early", Path.Combine(bins, "earlyexit", "uvx.exe"), LocalAgentConnector.StdioArgs, false, false);
            var rStart = RunTest(earlyDesc);
            VerifyFailureShape(rStart, LocalAgentTestCategory.ProcessStartFailed, "ProcessStartFailed");
            Assert(rStart.Message.Contains("7") && rStart.Message.Contains("Python runtime"), "ProcessStartFailed should include exit code and stderr reason: " + rStart.Message);

            // 6. Instance/port conflicts: hotkey conflict (exit 23) and port/lock conflict (WinError 10048).
            var hotkeyDesc = MakeDesc(root, "hotkey", Path.Combine(bins, "hotkey", "uvx.exe"), LocalAgentConnector.StdioArgs, true, false);
            var rHotkey = RunTest(hotkeyDesc);
            VerifyFailureShape(rHotkey, LocalAgentTestCategory.InstanceConflict, "InstanceConflict-Hotkey");
            Assert(rHotkey.Message.Contains("Esc"), "Hotkey conflict message must mention Esc: " + rHotkey.Message);

            var portDesc = MakeDesc(root, "port", Path.Combine(bins, "portconflict", "uvx.exe"), LocalAgentConnector.StdioArgs, false, false);
            var rPort = RunTest(portDesc);
            VerifyFailureShape(rPort, LocalAgentTestCategory.InstanceConflict, "InstanceConflict-Port");
            Assert(rPort.Message.Contains("8001"), "Port conflict message must mention 8001: " + rPort.Message);

            // 7. Protocol mismatch: non-JSON banner, JSON-RPC error, missing get_status tool.
            var nonJsonDesc = MakeDesc(root, "nonjson", Path.Combine(bins, "nonjson", "uvx.exe"), LocalAgentConnector.StdioArgs, false, false);
            var rNonJson = RunTest(nonJsonDesc);
            VerifyFailureShape(rNonJson, LocalAgentTestCategory.ProtocolMismatch, "ProtocolMismatch-NonJson");
            Assert(rNonJson.ElapsedMs < 5000, "NonJson should be detected fast");

            var rpcErrDesc = MakeDesc(root, "rpcerr", Path.Combine(bins, "rpcerror", "uvx.exe"), LocalAgentConnector.StdioArgs, false, false);
            var rRpcErr = RunTest(rpcErrDesc);
            VerifyFailureShape(rRpcErr, LocalAgentTestCategory.ProtocolMismatch, "ProtocolMismatch-RpcError");
            Assert(rRpcErr.Message.Contains("Method not found"), "RpcError message should surface server message: " + rRpcErr.Message);

            var noToolDesc = MakeDesc(root, "notool", Path.Combine(bins, "notool", "uvx.exe"), LocalAgentConnector.StdioArgs, false, false);
            var rNoTool = RunTest(noToolDesc);
            VerifyFailureShape(rNoTool, LocalAgentTestCategory.ProtocolMismatch, "ProtocolMismatch-MissingTool");
            Assert(rNoTool.ElapsedMs < 5000, "Missing tool must not hang until 15s timeout");

            // 8. External cancellation (e.g. UI hard-timeout guard) terminates promptly.
            var cancelDesc = MakeDesc(root, "cancel", Path.Combine(bins, "hang", "uvx.exe"), new string[] { "--pidfile", Path.Combine(root, "cancel_pids.txt") }, false, false);
            var cts = new CancellationTokenSource();
            var cancelSw = Stopwatch.StartNew();
            var cancelTask = LocalAgentConnector.TestConnectionAsync(cancelDesc, LocalAgentTransport.Stdio, null, null, cts.Token);
            Thread.Sleep(1200);
            cts.Cancel();
            bool cancelDone = cancelTask.Wait(5000);
            cancelSw.Stop();
            Assert(cancelDone, "Cancellation did not complete within 5s");
            Assert(cancelTask.Result.Category == LocalAgentTestCategory.HandshakeTimeout, "Cancelled probe category: " + cancelTask.Result.Category);
            Assert(cancelSw.ElapsedMilliseconds < 5000, "Cancellation took too long: " + cancelSw.ElapsedMilliseconds);

            // 9. English locale human-readable failure sample.
            I18n.SetLocale("en-US", false);
            var rEn = RunTest(uvxMissingDesc);
            VerifyFailureShape(rEn, LocalAgentTestCategory.UvxMissing, "UvxMissing-en-US");
            Assert(rEn.Message.IndexOf("Next step", StringComparison.OrdinalIgnoreCase) >= 0, "English failure must give next step: " + rEn.Message);
            I18n.SetLocale("zh-CN", false);

            // 10. Await hang timeout result and check 15s ceiling + process tree cleanup.
            bool hangFinished = hangTask.Wait(17000);
            Assert(hangFinished, "Hang probe did not finish within 17s");
            var rHang = hangTask.Result;
            hangSw.Stop();
            VerifyFailureShape(rHang, LocalAgentTestCategory.HandshakeTimeout, "HandshakeTimeout-15s");
            Assert(rHang.ElapsedMs < 15000, "Hang probe exceeded 15s ceiling: " + rHang.ElapsedMs);
            Assert(hangSw.ElapsedMilliseconds < 15500, "Hang probe wall clock exceeded 15.5s: " + hangSw.ElapsedMilliseconds);
            Assert(rHang.Message.Contains("opencv-python-headless"), "Timeout should report uv download progress line: " + rHang.Message);

            Assert(File.Exists(pidFile), "Hang fake uvx did not record PIDs (configured args not passed?)");
            string[] pids = File.ReadAllText(pidFile).Trim().Split(',');
            int parentPid = int.Parse(pids[0]);
            int childPid = int.Parse(pids[1]);
            for (int attempt = 0; attempt < 30 && (IsPidAlive(parentPid) || IsPidAlive(childPid)); attempt++)
                Thread.Sleep(100);
            Assert(!IsPidAlive(parentPid) && !IsPidAlive(childPid),
                "Orphan process tree survived timeout cleanup: parentAlive=" + IsPidAlive(parentPid) + " childAlive=" + IsPidAlive(childPid));
            Console.WriteLine("PASS HandshakeTimeout < 15s and process tree (parent+child) cleaned without orphans");

            // 11. Log file written and Bearer tokens redacted.
            LocalAgentConnector.LogAgentTest("selftest", "redaction-check", "Authorization: Bearer secret-token-987654321 header");
            string logPath = LocalAgentConnector.GetTestLogPath();
            Assert(File.Exists(logPath), "Test log file missing: " + logPath);
            Assert(Path.GetFullPath(logPath).StartsWith(Path.GetFullPath(root), StringComparison.OrdinalIgnoreCase), "Log path not isolated: " + logPath);
            string logText = File.ReadAllText(logPath, Encoding.UTF8);
            Assert(!logText.Contains("secret-token-987654321"), "Bearer token leaked into log file!");
            Assert(logText.Contains("test-begin") && logText.Contains("test-failure") && logText.Contains("test-success"), "Log missing lifecycle stages");

            Console.WriteLine("ALL TEST-CONNECTION HARNESS CHECKS PASSED");
        }
    }
}
"""


class LocalAgentTestConnectionTests(unittest.TestCase):
    def test_categories_timeout_persistence_i18n_and_logging(self):
        self.assertTrue(CSC_PATH.is_file(), f"csc.exe not found at {CSC_PATH}")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "src"
            src_dir.mkdir()
            fake_cs = src_dir / "FakeUvx.cs"
            fake_cs.write_text(FAKE_UVX_CS, encoding="utf-8")
            fake_base = src_dir / "FakeUvx.bin"
            fw_dir = CSC_PATH.parent
            build_fake = subprocess.run(
                [
                    str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                    "/codepage:65001", "/utf8output", f"/out:{fake_base}", str(fake_cs),
                ],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(build_fake.returncode, 0, msg=build_fake.stdout + "\n" + build_fake.stderr)

            bins = root / "bins"
            modes = ["happy", "hang", "hotkey", "portconflict", "earlyexit", "nonjson", "rpcerror", "notool"]
            for mode in modes:
                mdir = bins / mode
                mdir.mkdir(parents=True)
                shutil.copy2(fake_base, mdir / "uvx.exe")
                (mdir / "mode.txt").write_text(mode, encoding="ascii")

            harness_cs = src_dir / "TestConnectionHarness.cs"
            harness_exe = root / "TestConnectionHarness.exe"
            harness_cs.write_text(HARNESS_CS, encoding="utf-8")

            cmd = [
                str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                "/codepage:65001", "/utf8output", f"/out:{harness_exe}",
                f"/reference:{fw_dir / 'System.Web.Extensions.dll'}",
                *[
                    f"/resource:{p},OpenComputerUseDesktop.locales.{p.name}"
                    for p in sorted((REPO_ROOT / "desktop" / "locales").glob("*.json"))
                ],
                str(REPO_ROOT / "desktop" / "AppPaths.cs"),
                str(REPO_ROOT / "desktop" / "I18n.cs"),
                *map(str, (REPO_ROOT / "desktop").glob("LocalAgentConnector*.cs")),
                str(harness_cs),
            ]
            compile_res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            self.assertEqual(compile_res.returncode, 0, msg=compile_res.stdout + "\n" + compile_res.stderr)

            # Inherit full Machine+User PATH so taskkill/git/etc. resolve cleanly on Windows.
            machine_path = os.environ.get("SystemRoot", r"C:\Windows") + r"\System32"
            env = dict(os.environ)
            env["PATH"] = env.get("PATH", "") + os.pathsep + machine_path
            env["GEMINI_MCP_STATE_DIR"] = str(root / "appdata-state")
            # Isolate project-root detection: no local .venv under tmp, so stdio falls back to uvx.
            env["OCU_LOCAL_STDIO_ROOT"] = str(root)
            env.pop("PYTHONPATH", None)

            run_res = subprocess.run(
                [str(harness_exe), str(root), str(bins)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
            )
            self.assertEqual(run_res.returncode, 0, msg=run_res.stdout + "\n" + run_res.stderr)
            self.assertIn("ALL TEST-CONNECTION HARNESS CHECKS PASSED", run_res.stdout)
            # Print concise progress lines for CI visibility.
            for line in run_res.stdout.splitlines():
                if line.startswith("PASS ") or line.startswith("ALL "):
                    print(line)


if __name__ == "__main__":
    unittest.main()
