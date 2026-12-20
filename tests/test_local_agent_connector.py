"""Tests for desktop/LocalAgentConnector.cs and UpdateManager.IsGitWorkingTree compiled directly with csc.exe."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

TEST_HARNESS_CS = r"""
using System;
using System.IO;
using System.Collections.Generic;
using System.Threading.Tasks;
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

        // 1. Undetected agents => empty list
        string emptyHome = Path.Combine(tmp, "empty-home");
        Directory.CreateDirectory(emptyHome);
        var none = LocalAgentConnector.DetectInstalledAgents(emptyHome, emptyHome, "");
        Assert(none.Count == 0, "Expected 0 agents for empty home, got " + none.Count);

        // 2. Only Codex present => returns only Codex, never Cursor
        string codexHome = Path.Combine(tmp, "codex-home");
        Directory.CreateDirectory(Path.Combine(codexHome, ".codex"));
        var codexPath = Path.Combine(codexHome, ".codex", "config.toml");
        string origToml = "# user comment\nmodel = \"gpt-5\"\n\n[mcp_servers.existing]\ncommand = \"node\"\nargs = [\"a.js\"]\n";
        File.WriteAllText(codexPath, origToml);
        var detected = LocalAgentConnector.DetectInstalledAgents(codexHome, codexHome, "");
        Assert(detected.Count == 1 && detected[0].Id == "codex", "Expected only codex");
        Assert(detected[0].State == LocalAgentConfigState.NotConfigured, "Expected NotConfigured initially");

        // 3. Codex enable stdio -> preserves comment & existing server + creates backup
        var rOn = LocalAgentConnector.EnableAgent(detected[0], LocalAgentTransport.Stdio, null, bakDir);
        Assert(rOn.Ok, "Codex enable failed: " + rOn.Message);
        Assert(!string.IsNullOrEmpty(rOn.BackupPath) && File.Exists(rOn.BackupPath), "Backup missing for Codex");
        string afterTomlOn = File.ReadAllText(codexPath);
        Assert(afterTomlOn.Contains("# user comment"), "Comment lost");
        Assert(afterTomlOn.Contains("[mcp_servers.existing]"), "Existing server lost");
        Assert(afterTomlOn.Contains("[mcp_servers.open-computeruse]"), "New server missing");
        LocalAgentConnector.RefreshAgentConfigState(detected[0]);
        Assert(detected[0].State == LocalAgentConfigState.ConfiguredUnverified, "Should be ConfiguredUnverified before probe");

        // 4. Codex disable -> removes ONLY open-computeruse
        var rOff = LocalAgentConnector.DisableAgent(detected[0], bakDir);
        Assert(rOff.Ok, "Codex disable failed: " + rOff.Message);
        string afterTomlOff = File.ReadAllText(codexPath);
        Assert(afterTomlOff.Contains("[mcp_servers.existing]"), "Existing server lost on disable");
        Assert(!afterTomlOff.Contains("open-computeruse"), "open-computeruse still present after disable");

        // 5. JSON merge preserves key order & unrelated servers (Antigravity)
        string agHome = Path.Combine(tmp, "ag-home");
        string agCfgDir = Path.Combine(agHome, ".gemini", "config");
        Directory.CreateDirectory(agCfgDir);
        string agCfgPath = Path.Combine(agCfgDir, "mcp_config.json");
        string origJson = "{\n  \"customTop\": 42,\n  \"mcpServers\": {\n    \"zeta\": {\n      \"command\": \"z\"\n    },\n    \"alpha\": {\n      \"command\": \"a\"\n    }\n  }\n}\n";
        File.WriteAllText(agCfgPath, origJson);
        var agAgents = LocalAgentConnector.DetectInstalledAgents(agHome, agHome, "");
        Assert(agAgents.Count == 1 && agAgents[0].Id == "antigravity", "Expected antigravity");
        var agOn = LocalAgentConnector.EnableAgent(agAgents[0], LocalAgentTransport.Stdio, null, bakDir);
        Assert(agOn.Ok, "AG enable failed: " + agOn.Message);
        string agAfterOn = File.ReadAllText(agCfgPath);
        Assert(agAfterOn.IndexOf("\"zeta\"") < agAfterOn.IndexOf("\"alpha\""), "Existing key order changed!");
        Assert(agAfterOn.Contains("\"customTop\": 42"), "Top-level key lost!");
        Assert(agAfterOn.Contains("\"open-computeruse\""), "New entry missing");

        // 6. HTTP mode stores NO plaintext credentials
        var agHttp = LocalAgentConnector.EnableAgent(agAgents[0], LocalAgentTransport.LocalHttp, "http://127.0.0.1:8001/mcp", bakDir);
        Assert(agHttp.Ok, "AG HTTP enable failed: " + agHttp.Message);
        string agHttpText = File.ReadAllText(agCfgPath);
        Assert(!agHttpText.ToLowerInvariant().Contains("bearer"), "Plaintext bearer leaked!");
        Assert(!agHttpText.ToLowerInvariant().Contains("token"), "Plaintext token leaked!");
        Assert(agHttpText.Contains("http://127.0.0.1:8001/mcp"), "HTTP URL missing");

        // 7. JSON disable removes ONLY open-computeruse
        var agOff = LocalAgentConnector.DisableAgent(agAgents[0], bakDir);
        Assert(agOff.Ok, "AG disable failed: " + agOff.Message);
        string agAfterOff = File.ReadAllText(agCfgPath);
        Assert(agAfterOff.Contains("\"zeta\"") && agAfterOff.Contains("\"alpha\"") && !agAfterOff.Contains("open-computeruse"), "AG disable mismatch: " + agAfterOff);

        // 8. Broken JSON refuses write & keeps original bytes untouched
        string brokenJson = "{ broken json ::: ";
        File.WriteAllText(agCfgPath, brokenJson);
        var agBroken = LocalAgentConnector.EnableAgent(agAgents[0], LocalAgentTransport.Stdio, null, bakDir);
        Assert(!agBroken.Ok, "Broken JSON should fail");
        Assert(File.ReadAllText(agCfgPath) == brokenJson, "Broken JSON was mutated!");

        // 9. UpdateManager.IsGitWorkingTree checks directory, worktree file, and normal dir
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


if __name__ == "__main__":
    unittest.main()
