"""Tests for LocalAgentConnector.cs (stdio-only, absolute uvx, Claude CLI), UpdateManager .git guard, and serve_stdio full-access fallback."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from gemini_computer_use import __main__ as main_mod

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

TEST_HARNESS_CS = r"""
using System;
using System.IO;
using System.Collections.Generic;
using GeminiMcpDesktop;

namespace GeminiMcpDesktop {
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
        string bakDir = Path.Combine(tmp, "backups");

        // Create a dummy executable file to represent an installed uvx absolute path.
        string binDir = Path.Combine(tmp, "bin");
        Directory.CreateDirectory(binDir);
        string fakeUvx = Path.Combine(binDir, "uvx.exe");
        File.WriteAllText(fakeUvx, "stub");

        // 1. Undetected agents => empty list (even if stale ~/.claude.json exists without claude CLI)
        string emptyHome = Path.Combine(tmp, "empty-home");
        Directory.CreateDirectory(emptyHome);
        File.WriteAllText(Path.Combine(emptyHome, ".claude.json"), "{}\n");
        var none = LocalAgentConnector.DetectInstalledAgents(emptyHome, emptyHome, emptyHome, "");
        Assert(none.Count == 0, "Expected 0 agents when no CLI/app installed, got " + none.Count);

        // 2. Missing uvx => ResolveUvxAbsolutePath returns null & EnableAgent refuses without touching file
        Assert(LocalAgentConnector.ResolveUvxAbsolutePath("", emptyHome, emptyHome) == null, "Expected null uvx when missing");
        Assert(string.Equals(LocalAgentConnector.ResolveUvxAbsolutePath(binDir, emptyHome, emptyHome), fakeUvx, StringComparison.OrdinalIgnoreCase),
            "Expected absolute uvx path from PATH");

        // 3. Codex: missing uvx refuses write; valid absolute uvx writes absolute path + --no-bridge; disable restores byte-for-byte
        string codexHome = Path.Combine(tmp, "codex-home");
        Directory.CreateDirectory(Path.Combine(codexHome, ".codex"));
        string codexPath = Path.Combine(codexHome, ".codex", "config.toml");
        string origToml = "# user comment\nmodel = \"gpt-5\"\n\n[mcp_servers.existing]\ncommand = \"node\"\nargs = [\"a.js\"]\n";
        File.WriteAllText(codexPath, origToml);
        var detected = LocalAgentConnector.DetectInstalledAgents(codexHome, codexHome, codexHome, "");
        Assert(detected.Count == 1 && detected[0].Id == "codex", "Expected only codex");

        var rMissing = LocalAgentConnector.EnableAgent(detected[0], (string)null, bakDir);
        Assert(!rMissing.Ok && rMissing.Message.Contains("uvx"), "Expected missing uvx error");
        Assert(File.ReadAllText(codexPath) == origToml, "File must not change when uvx is missing");

        var rOn = LocalAgentConnector.EnableAgent(detected[0], fakeUvx, bakDir);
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

        // 4. Antigravity JSON merge preserves key order, writes absolute uvx, removes only open-computeruse, rejects broken JSON
        string agHome = Path.Combine(tmp, "ag-home");
        string agCfgDir = Path.Combine(agHome, ".gemini", "config");
        Directory.CreateDirectory(agCfgDir);
        string agCfgPath = Path.Combine(agCfgDir, "mcp_config.json");
        string origJson = "{\n  \"customTop\": 42,\n  \"mcpServers\": {\n    \"zeta\": {\n      \"command\": \"z\"\n    },\n    \"alpha\": {\n      \"command\": \"a\"\n    }\n  }\n}\n";
        File.WriteAllText(agCfgPath, origJson);
        var agAgents = LocalAgentConnector.DetectInstalledAgents(agHome, agHome, agHome, "");
        Assert(agAgents.Count == 1 && agAgents[0].Id == "antigravity", "Expected antigravity");
        var agOn = LocalAgentConnector.EnableAgent(agAgents[0], fakeUvx, bakDir);
        Assert(agOn.Ok, "AG enable failed: " + agOn.Message);
        string agAfterOn = File.ReadAllText(agCfgPath);
        Assert(agAfterOn.IndexOf("\"zeta\"") < agAfterOn.IndexOf("\"alpha\""), "Existing key order changed!");
        Assert(agAfterOn.Contains("\"customTop\": 42"), "Top-level key lost!");
        Assert(agAfterOn.Contains(fakeUvx.Replace("\\", "\\\\")), "Absolute uvx path not written in JSON");
        Assert(agAfterOn.Contains("\"--no-bridge\""), "--no-bridge missing in JSON");

        var agOff = LocalAgentConnector.DisableAgent(agAgents[0], bakDir);
        Assert(agOff.Ok, "AG disable failed: " + agOff.Message);
        string agAfterOff = File.ReadAllText(agCfgPath);
        Assert(agAfterOff.Contains("\"zeta\"") && agAfterOff.Contains("\"alpha\"") && !agAfterOff.Contains("open-computeruse"), "AG disable mismatch");

        string brokenJson = "{ broken json ::: ";
        File.WriteAllText(agCfgPath, brokenJson);
        var agBroken = LocalAgentConnector.EnableAgent(agAgents[0], fakeUvx, bakDir);
        Assert(!agBroken.Ok, "Broken JSON should fail");
        Assert(File.ReadAllText(agCfgPath) == brokenJson, "Broken JSON was mutated!");

        // 5. Claude Code uses `claude mcp add --scope user` / `claude mcp remove --scope user` and never edits ~/.claude.json directly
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
        var clOn = LocalAgentConnector.EnableAgent(claudeAgents[0], fakeUvx, bakDir);
        Assert(clOn.Ok, "Claude enable failed: " + clOn.Message);
        var clOff = LocalAgentConnector.DisableAgent(claudeAgents[0], bakDir);
        Assert(clOff.Ok, "Claude disable failed: " + clOff.Message);
        Assert(File.ReadAllText(claudeJsonPath) == sentinelClaudeJson, "~/.claude.json must NOT be modified directly!");
        string logText = File.ReadAllText(claudeLog);
        Assert(logText.Contains("mcp add --scope user open-computeruse -- " + fakeUvx + " --from open-computeruse open-computeruse --stdio --no-bridge"),
            "Unexpected claude add args: " + logText);
        Assert(logText.Contains("mcp remove --scope user open-computeruse"),
            "Unexpected claude remove args: " + logText);

        // 6. UpdateManager.IsGitWorkingTree checks directory, worktree file, and normal dir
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


@unittest.skipUnless(sys.platform == "win32" and CSC_PATH.is_file(), "Requires Windows .NET Framework csc.exe")
class LocalAgentConnectorTests(unittest.TestCase):
    def test_csharp_connector_and_git_guard(self):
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
                f"/out:{harness_exe}",
                f"/reference:{fw_dir / 'System.Web.Extensions.dll'}",
                f"/reference:{fw_dir / 'System.IO.Compression.FileSystem.dll'}",
                str(REPO_ROOT / "desktop" / "LocalAgentConnector.cs"),
                str(REPO_ROOT / "desktop" / "UpdateManager.cs"),
                str(harness_cs),
            ]
            compile_res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            self.assertEqual(compile_res.returncode, 0, msg=compile_res.stdout + "\n" + compile_res.stderr)

            run_res = subprocess.run([str(harness_exe), str(tmp_path)], capture_output=True, text=True, timeout=30)
            self.assertEqual(run_res.returncode, 0, msg=run_res.stdout + "\n" + run_res.stderr)
            self.assertIn("ALL_CSHARP_TESTS_OK", run_res.stdout)


class ServeStdioFullAccessFallbackTests(unittest.TestCase):
    def test_serve_stdio_skips_bridge_when_full_access_hub_is_running(self):
        fake_server = MagicMock()
        fake_controls = MagicMock()
        fake_hotkey = MagicMock()
        fake_hotkey.start.return_value = False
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
