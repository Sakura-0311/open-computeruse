"""Tests for LocalAgentConnector.cs (stdio + local HTTP, absolute uvx, Claude CLI, ACL tightening, rotate sync, revoke cleanup, real ProbeHttp), UpdateManager .git guard, and serve_stdio full-access fallback."""

from __future__ import annotations

import hashlib
import hmac
import http.server
import json
import os
from pathlib import Path
import re
import socketserver
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import MagicMock, patch

from open_computeruse import __main__ as main_mod

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

TEST_HARNESS_CS = r"""
using System;
using System.IO;
using System.Collections.Generic;
using System.Security.AccessControl;
using System.Security.Principal;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop {
    internal enum ControlActivity { Idle, Busy }
    internal static class I18n {
        public static string CurrentLocale = "zh-CN";
        public static string NormalizeSupportedLocale(string s) { return s; }
        public static string T(string k) { return k; }
        public static string F(string k, params object[] a) { return k + ":" + string.Join(",", a); }
    }
}

class Harness {
    static void Assert(bool cond, string msg) {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static int Main(string[] args) {
        try {
            return RunAll(args);
        } catch (Exception ex) {
            Console.Error.WriteLine("ERR: " + ex.Message);
            return 2;
        }
    }

    static int RunAll(string[] args) {
        string tmp = args[0];
        string httpUrl = args.Length > 1 ? args[1] : "";
        string bakDir = Path.Combine(tmp, "backups");

        string binDir = Path.Combine(tmp, "bin");
        Directory.CreateDirectory(binDir);
        string fakeUvx = Path.Combine(binDir, "uvx.exe");
        File.WriteAllText(fakeUvx, "stub");

        LocalAgentMatrix.Run(tmp, fakeUvx, httpUrl, bakDir);

        // 1. Undetected agents => empty list
        string emptyHome = Path.Combine(tmp, "empty-home");
        Directory.CreateDirectory(emptyHome);
        File.WriteAllText(Path.Combine(emptyHome, ".claude.json"), "{}\n");
        var none = LocalAgentConnector.DetectInstalledAgents(emptyHome, emptyHome, emptyHome, "");
        Assert(none.Count == 0, "Expected 0 agents when no CLI/app installed, got " + none.Count);

        // 2. Missing uvx => ResolveUvxAbsolutePath returns null
        Assert(LocalAgentConnector.ResolveUvxAbsolutePath("", emptyHome, emptyHome) == null, "Expected null uvx when missing");
        Assert(string.Equals(LocalAgentConnector.ResolveUvxAbsolutePath(binDir, emptyHome, emptyHome), fakeUvx, StringComparison.OrdinalIgnoreCase),
            "Expected absolute uvx path from PATH");

        // 3. Codex stdio: missing uvx refuses write; valid absolute uvx writes absolute path + --no-bridge; disable restores verbatim
        string codexHome = Path.Combine(tmp, "codex-home");
        Directory.CreateDirectory(Path.Combine(codexHome, ".codex"));
        string codexPath = Path.Combine(codexHome, ".codex", "config.toml");
        string origToml = "# user comment\nmodel = \"gpt-5\"\n\n[mcp_servers.existing]\ncommand = \"node\"\nargs = [\"a.js\"]\n";
        File.WriteAllText(codexPath, origToml);
        var detected = LocalAgentConnector.DetectInstalledAgents(codexHome, codexHome, codexHome, "");
        Assert(detected.Count == 1 && detected[0].Id == "codex", "Expected only codex");

        var rMissing = LocalAgentConnector.EnableAgent(detected[0], LocalAgentTransport.Stdio, null, null, null, bakDir);
        Assert(!rMissing.Ok && rMissing.Message.Contains("uvx"), "Expected missing uvx error");
        Assert(File.ReadAllText(codexPath) == origToml, "File must not change when uvx is missing");

        var rOn = LocalAgentConnector.EnableAgent(detected[0], LocalAgentTransport.Stdio, fakeUvx, null, null, bakDir);
        Assert(rOn.Ok, "Codex enable failed: " + rOn.Message);
        Assert(!string.IsNullOrEmpty(rOn.BackupPath) && File.Exists(rOn.BackupPath), "Backup missing for Codex");
        string afterTomlOn = File.ReadAllText(codexPath);
        Assert(afterTomlOn.Contains("# user comment"), "Comment lost");
        Assert(afterTomlOn.Contains("[mcp_servers.existing]"), "Existing server lost");
        Assert(afterTomlOn.Contains("[mcp_servers.open-computeruse]"), "New server missing");
        Assert(afterTomlOn.Contains(fakeUvx.Replace("\\", "\\\\")), "Absolute uvx path not written in TOML: " + afterTomlOn);
        Assert(afterTomlOn.Contains("\"--no-bridge\""), "--no-bridge missing in TOML");

        var rOff = LocalAgentConnector.DisableAgent(detected[0], bakDir);
        Assert(rOff.Ok, "Codex disable failed: " + rOff.Message);
        Assert(File.ReadAllText(codexPath) == origToml, "Codex TOML not restored verbatim after disable");

        // 3b. Codex HTTP: writes local_http token, tightens NTFS ACL to current user, syncs after rotation, cleans up after revocation
        string tok1 = "gcu-fal.TOKEN_ONE_123456";
        string tok2 = "gcu-fal.TOKEN_TWO_654321";
        var rHttpEmpty = LocalAgentConnector.EnableAgent(detected[0], LocalAgentTransport.LocalHttp, null, "", httpUrl, bakDir);
        Assert(!rHttpEmpty.Ok, "Empty HTTP token must be refused");

        var rHttpSafeMode = LocalAgentConnector.EnableAgent(detected[0], LocalAgentTransport.LocalHttp, null, "safe-mode-plain-token", httpUrl, bakDir);
        Assert(!rHttpSafeMode.Ok && File.ReadAllText(codexPath) == origToml, "Safe Mode non-gcu-fal HTTP token must be refused without touching config");

        var rHttpOn = LocalAgentConnector.EnableAgent(detected[0], LocalAgentTransport.LocalHttp, null, tok1, httpUrl, bakDir);
        Assert(rHttpOn.Ok, "Codex HTTP enable failed: " + rHttpOn.Message);
        string codexHttpText = File.ReadAllText(codexPath);
        Assert(codexHttpText.Contains("url = \"" + httpUrl + "\""), "Codex HTTP url missing: " + codexHttpText);
        string expectedHttp1 = LocalAgentConnector.InstanceHttpToken(detected[0], tok1);
        Assert(expectedHttp1.StartsWith("gcu-fal.in1.codex." + detected[0].ProfileFingerprint + ".") &&
            codexHttpText.Contains("Bearer " + expectedHttp1) && !codexHttpText.Contains(tok1), "Codex HTTP derived token missing or parent leaked: " + codexHttpText);
        LocalAgentConnector.RefreshAgentConfigState(detected[0]);
        Assert(detected[0].DetectedTransport == LocalAgentTransport.LocalHttp, "Expected detected transport LocalHttp");

        var acl = File.GetAccessControl(codexPath);
        Assert(acl.AreAccessRulesProtected, "NTFS ACL inheritance must be disabled after HTTP token write");
        var rules = acl.GetAccessRules(true, false, typeof(SecurityIdentifier));
        var currentSid = WindowsIdentity.GetCurrent().User;
        Assert(rules.Count == 1 && ((FileSystemAccessRule)rules[0]).IdentityReference.Equals(currentSid),
            "Expected only current user in NTFS ACL after HTTP write, count=" + rules.Count);

        string expectedHttp2 = LocalAgentConnector.InstanceHttpToken(detected[0], tok2);
        Assert(!string.Equals(expectedHttp1, expectedHttp2, StringComparison.Ordinal), "Distinct parents must derive distinct HTTP tokens");
        var syncRes = LocalAgentConnector.SyncHttpAgentsAfterRotation(detected, tok2, httpUrl, bakDir);
        string codexAfterSync = File.ReadAllText(codexPath);
        Assert(syncRes.Count == 1 && codexAfterSync.Contains("Bearer " + expectedHttp2) && !codexAfterSync.Contains(expectedHttp1) &&
            !codexAfterSync.Contains(tok2) && !codexAfterSync.Contains(tok1),
            "Rotate sync did not replace old derived token with new derived token");

        var cleanRes = LocalAgentConnector.CleanupHttpAgentsAfterRevocation(detected, bakDir);
        Assert(cleanRes.Count == 1 && !File.ReadAllText(codexPath).Contains("open-computeruse"),
            "Revoke cleanup did not remove HTTP entry");
        Assert(File.ReadAllText(codexPath) == origToml, "Codex TOML not restored after HTTP revoke cleanup");

        // 4. Antigravity JSON merge (stdio + HTTP) preserves key order, rejects broken JSON
        string agHome = Path.Combine(tmp, "ag-home");
        string agCfgDir = Path.Combine(agHome, ".gemini", "config");
        Directory.CreateDirectory(agCfgDir);
        string agCfgPath = Path.Combine(agCfgDir, "mcp_config.json");
        string origJson = "{\n  \"customTop\": 42,\n  \"mcpServers\": {\n    \"zeta\": {\n      \"command\": \"z\"\n    },\n    \"alpha\": {\n      \"command\": \"a\"\n    }\n  }\n}\n";
        File.WriteAllText(agCfgPath, origJson);
        var agAgents = LocalAgentConnector.DetectInstalledAgents(agHome, agHome, agHome, "");
        Assert(agAgents.Count == 1 && agAgents[0].IsProfileBound &&
            agAgents[0].Id == "antigravity-" + LocalAgentConnector.ProfileHash(agHome), "Expected bound antigravity");
        var agOn = LocalAgentConnector.EnableAgent(agAgents[0], LocalAgentTransport.Stdio, fakeUvx, null, null, bakDir);
        Assert(agOn.Ok, "AG enable failed: " + agOn.Message);
        string agAfterOn = File.ReadAllText(agCfgPath);
        Assert(agAfterOn.IndexOf("\"zeta\"") < agAfterOn.IndexOf("\"alpha\""), "Existing key order changed!");
        Assert(agAfterOn.Contains("\"customTop\": 42"), "Top-level key lost!");
        Assert(agAfterOn.Contains(fakeUvx.Replace("\\", "\\\\")), "Absolute uvx path not written in JSON");
        Assert(agAfterOn.Contains("\"--no-bridge\""), "--no-bridge missing in JSON");

        var agHttpOn = LocalAgentConnector.EnableAgent(agAgents[0], LocalAgentTransport.LocalHttp, null, tok1, httpUrl, bakDir);
        Assert(agHttpOn.Ok, "AG HTTP enable failed: " + agHttpOn.Message);
        string agHttpText = File.ReadAllText(agCfgPath);
        Assert(agHttpText.Contains("\"serverUrl\"") && !agHttpText.Contains(tok1) &&
            agHttpText.Contains("Bearer gcu-fal.ag1." + agAgents[0].ProfileFingerprint + "."), "AG HTTP binding missing");
        LocalAgentConnector.RefreshAgentConfigState(agAgents[0]);
        Assert(agAgents[0].DetectedTransport == LocalAgentTransport.LocalHttp, "Expected AG detected transport LocalHttp");

        var agOff = LocalAgentConnector.DisableAgent(agAgents[0], bakDir);
        Assert(agOff.Ok, "AG disable failed: " + agOff.Message);
        string agAfterOff = File.ReadAllText(agCfgPath);
        Assert(agAfterOff.Contains("\"zeta\"") && agAfterOff.Contains("\"alpha\"") && !agAfterOff.Contains("open-computeruse"), "AG disable mismatch");

        string brokenJson = "{ broken json ::: ";
        File.WriteAllText(agCfgPath, brokenJson);
        var agBroken = LocalAgentConnector.EnableAgent(agAgents[0], LocalAgentTransport.Stdio, fakeUvx, null, null, bakDir);
        Assert(!agBroken.Ok, "Broken JSON should fail");
        Assert(File.ReadAllText(agCfgPath) == brokenJson, "Broken JSON was mutated!");

        // 5. Claude Code uses `claude mcp add` (stdio only) / `claude mcp remove` and never edits ~/.claude.json directly
        string claudeHome = Path.Combine(tmp, "claude-home");
        Directory.CreateDirectory(claudeHome);
        string claudeJsonPath = Path.Combine(claudeHome, ".claude.json");
        string sentinelClaudeJson = "{\"userID\":\"keep-me\"}\n";
        File.WriteAllText(claudeJsonPath, sentinelClaudeJson);
        string claudeLog = Path.Combine(tmp, "claude-cli.log");
        string fakeClaudeCmd = Path.Combine(binDir, "claude.cmd");
        File.WriteAllText(fakeClaudeCmd, "@echo off\r\necho %*>>\"" + claudeLog + "\"\r\nexit /b 0\r\n");

        var claudeAgents = LocalAgentConnector.DetectInstalledAgents(claudeHome, claudeHome, claudeHome, binDir);
        Assert(claudeAgents.Count == 1 && claudeAgents[0].Id == "claude-code" && claudeAgents[0].UsesClaudeCli, "Expected claude-code CLI descriptor");
        var clOn = LocalAgentConnector.EnableAgent(claudeAgents[0], LocalAgentTransport.Stdio, fakeUvx, null, null, bakDir);
        Assert(clOn.Ok, "Claude stdio enable failed: " + clOn.Message);
        var clHttp = LocalAgentConnector.EnableAgent(claudeAgents[0], LocalAgentTransport.LocalHttp, null, tok1, httpUrl, bakDir);
        Assert(!clHttp.Ok, "Claude HTTP must refuse plaintext bearer command-line arguments");
        string beforeRemove = File.ReadAllText(claudeLog);
        Assert(!beforeRemove.Contains(tok1), "Unsafe Claude HTTP path leaked token");
        var clOff = LocalAgentConnector.DisableAgent(claudeAgents[0], bakDir);
        Assert(clOff.Ok, "Claude disable failed: " + clOff.Message);
        Assert(File.ReadAllText(claudeJsonPath) == sentinelClaudeJson, "~/.claude.json must NOT be modified directly!");
        string logText = File.ReadAllText(claudeLog);
        Assert(logText.Contains("mcp add --scope user open-computeruse -- " + fakeUvx + " --from open-computeruse open-computeruse --stdio --no-bridge"),
            "Unexpected claude add args: " + logText);
        Assert(!logText.Contains("mcp add --transport http") && !logText.Contains(tok1),
            "Claude must never receive bearer credentials in argv");
        Assert(logText.Contains("mcp remove --scope user open-computeruse"),
            "Unexpected claude remove args: " + logText);

        // 6. Real HTTP probe against local mock MCP endpoint (valid token succeeds, bad token fails 401)
        if (!string.IsNullOrEmpty(httpUrl)) {
            var pOk = LocalAgentConnector.ProbeHttp(httpUrl, tok2);
            Assert(pOk.Ok && pOk.Message.Contains("get_status"), "Expected ProbeHttp to call get_status and succeed: " + pOk.Message);
            Assert(!LocalAgentConnector.ProbeHttp(httpUrl + "/missing", tok2).Ok, "Missing tool was accepted");
            Assert(!LocalAgentConnector.ProbeHttp(httpUrl + "/tool-error", tok2).Ok, "Failed call was accepted");
            var pBad = LocalAgentConnector.ProbeHttp(httpUrl, "gcu-fal.WRONG");
            Assert(!pBad.Ok && pBad.Message.Contains("401"), "Expected ProbeHttp to fail with 401 on wrong token: " + pBad.Message);
        }

        // 7. UpdateManager.IsGitWorkingTree checks directory, worktree file, and normal dir
        string normDir = Path.Combine(tmp, "norm-dir");
        Directory.CreateDirectory(normDir);
        Assert(!UpdateManager.IsGitWorkingTree(normDir), "Normal dir falsely flagged as git");
        string gitDir = Path.Combine(tmp, "git-dir");
        Directory.CreateDirectory(Path.Combine(gitDir, ".git"));
        Assert(UpdateManager.IsGitWorkingTree(gitDir), "Git dir not detected");
        string wtDir = Path.Combine(tmp, "wt-dir");
        Directory.CreateDirectory(wtDir);
        File.WriteAllText(Path.Combine(wtDir, ".git"), "gitdir: ../.git/worktrees/x\n");
        Assert(UpdateManager.IsGitWorkingTree(wtDir), "Git worktree marker not detected");

        Console.WriteLine("ALL_CSHARP_TESTS_OK");
        return 0;
    }
}
"""


def _start_mock_mcp_server(expected_token: str):
    in1_pattern = re.compile(r"\Agcu-fal\.in1\.([a-z0-9-]+)\.([0-9a-f]{64})\.([0-9a-f]{64})\Z")

    def _is_expected_auth(auth: str) -> bool:
        if auth == f"Bearer {expected_token}":
            return True
        if not auth.startswith("Bearer "):
            return False
        match = in1_pattern.match(auth[7:])
        if not match:
            return False
        kind, profile, signature = match.groups()
        expected_sig = hmac.new(
            expected_token.encode("utf-8"),
            f"ocu/instance/v1/{kind}/{profile}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(signature, expected_sig)

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            auth = self.headers.get("Authorization", "")
            if not _is_expected_auth(auth):
                body = b'{"error":"unauthorized"}'
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            msg = json.loads(raw)
            method = msg.get("method", "")
            if method == "initialize":
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "result": {"protocolVersion": "2025-03-26", "capabilities": {}}}
            elif method == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return
            elif method == "tools/list":
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "result": {"tools": [] if self.path.endswith("/missing") else [{"name": "get_status"}]}}
            elif method == "tools/call":
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "result": {"content": [{"type": "text", "text": "ok"}], "isError": self.path.endswith("/tool-error") or msg["params"]["name"] != "get_status"}}
            else:
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32601, "message": "not found"}}
            data = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Mcp-Session-Id", "sess-test-1")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}/mcp"


@unittest.skipUnless(sys.platform == "win32" and CSC_PATH.is_file(), "Requires Windows .NET Framework csc.exe")
class LocalAgentConnectorTests(unittest.TestCase):
    def test_csharp_connector_and_git_guard(self):
        srv, url = _start_mock_mcp_server("gcu-fal.TOKEN_TWO_654321")
        try:
            with TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                harness_cs = tmp_path / "Harness.cs"
                harness_exe = tmp_path / "Harness.exe"
                harness_cs.write_text(TEST_HARNESS_CS, encoding="utf-8")

                fw_dir = CSC_PATH.parent
                cmd = [
                    str(CSC_PATH),
                    "/nologo",
                    "/target:exe",
                    "/platform:x64",
                    "/langversion:5",
                    "/codepage:65001",
                    "/utf8output",
                    f"/out:{harness_exe}",
                    f"/reference:{fw_dir / 'System.Web.Extensions.dll'}",
                    f"/reference:{fw_dir / 'System.IO.Compression.dll'}",
                    f"/reference:{fw_dir / 'System.IO.Compression.FileSystem.dll'}",
                    f"/resource:{REPO_ROOT / 'src/open_computeruse/update-worker.ps1'},OpenComputerUseDesktop.update-worker.ps1",
                    str(REPO_ROOT / "desktop" / "AppPaths.cs"),
                    *map(str, (REPO_ROOT / "desktop").glob("LocalAgentConnector*.cs")),
                    str(REPO_ROOT / "desktop" / "UpdateManager.cs"),
                    str(REPO_ROOT / "desktop" / "UpdateHandoff.cs"),
                    str(REPO_ROOT / "tests" / "LocalAgentMatrix.cs"),
                    str(harness_cs),
                ]
                compile_res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                self.assertEqual(compile_res.returncode, 0, msg=compile_res.stdout + "\n" + compile_res.stderr)

                harness_env = dict(os.environ, GEMINI_MCP_STATE_DIR=str(tmp_path / "appdata-state"))
                # Isolate project-root detection: no local .venv under tmp, so stdio falls back to uvx.
                harness_env["OCU_LOCAL_STDIO_ROOT"] = str(tmp_path)
                run_res = subprocess.run([str(harness_exe), str(tmp_path), url], env=harness_env, capture_output=True, text=True, timeout=30)
                self.assertEqual(run_res.returncode, 0, msg=run_res.stdout + "\n" + run_res.stderr)
                self.assertIn("ALL_CSHARP_TESTS_OK", run_res.stdout)
        finally:
            srv.shutdown()
            srv.server_close()


class ServeStdioFullAccessFallbackTests(unittest.TestCase):
    def test_serve_stdio_skips_bridge_when_full_access_hub_is_running(self):
        fake_server = MagicMock()
        fake_controls = MagicMock()
        fake_hotkey = MagicMock()
        fake_hotkey.start.return_value = True
        with (
            patch.object(main_mod, "read_hub_runtime", return_value={"access_mode": "full", "port": 8001, "local_token": "tok"}),
            patch.object(main_mod, "probe_hub_daemon", return_value={"ok": True, "pid": 1234}),
            patch.object(main_mod, "ensure_hub_daemon") as mock_ensure,
            patch.object(main_mod, "run_stdio_bridge") as mock_bridge,
            patch.object(main_mod, "default_state_dir", return_value=Path(os.environ.get("TEMP", ".")) / "ocu-test-stdio-fallback"),
            patch.object(main_mod, "LocalState") as mock_state_cls,
            patch.object(main_mod, "initialize_policy"),
            patch.object(main_mod, "Controls", return_value=fake_controls),
            patch.object(main_mod, "StopHotkey", return_value=fake_hotkey),
            patch.object(main_mod, "create_stdio_server", return_value=fake_server) as mock_create,
        ):
            mock_state = MagicMock()
            mock_state.folder = Path(os.environ.get("TEMP", ".")) / "ocu-test-stdio-fallback"
            mock_state_cls.return_value = mock_state

            rc = main_mod.serve_stdio(no_bridge=False)

        self.assertEqual(rc, 0)
        mock_ensure.assert_not_called()
        mock_bridge.assert_not_called()
        mock_create.assert_called_once()
        fake_server.run.assert_called_once_with("stdio")


if __name__ == "__main__":
    unittest.main()
