"""Verification tests for --stdio MCP handshake and MCP Registry/CI manifests."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest

from open_computeruse import VERSION


REPO_ROOT = Path(__file__).resolve().parents[1]


class StdioAndRegistryTests(unittest.TestCase):
    def test_stdio_initialize_tools_list_and_get_status_handshake(self):
        if os.name == "nt":
            import ctypes
            user32_probe = ctypes.WinDLL("user32", use_last_error=True)
            if not user32_probe.RegisterHotKey(None, 0x778, 0x4000, 0x1B):
                self.skipTest(
                    "Global Esc hotkey is currently held by another live process on this host "
                    "(e.g., running OCU session); skipped to avoid disturbing host state"
                )
            user32_probe.UnregisterHotKey(None, 0x778)
        with TemporaryDirectory() as tmp:
            env = {
                **os.environ,
                "PYTHONPATH": str(REPO_ROOT / "src"),
                "GEMINI_MCP_DISABLE_UPDATE_CHECK": "1",
                "GEMINI_MCP_NO_HUB_BRIDGE": "1",
                "GEMINI_MCP_TOOL_PROFILE": "full",
                "PYTHONUTF8": "1",
            }
            proc = subprocess.Popen(
                [sys.executable, "-m", "open_computeruse", "--stdio"],
                cwd=tmp,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            try:
                assert proc.stdin is not None and proc.stdout is not None

                def send_msg(obj: dict) -> None:
                    line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
                    proc.stdin.write(line)
                    proc.stdin.flush()

                def read_msg() -> dict:
                    raw = proc.stdout.readline()
                    if not raw:
                        err_text = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
                        self.fail(f"Empty stdout from --stdio server; stderr={err_text}")
                    return json.loads(raw.decode("utf-8"))

                # 1. initialize
                send_msg({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "stdio-test-client", "version": "1.0"},
                    },
                })
                init_resp = read_msg()
                self.assertEqual(init_resp["id"], 1)
                self.assertIn("result", init_resp)
                self.assertEqual(init_resp["result"]["serverInfo"]["name"], "open-computeruse")
                self.assertEqual(init_resp["result"]["serverInfo"]["version"], VERSION)

                # 2. initialized notification
                send_msg({"jsonrpc": "2.0", "method": "notifications/initialized"})

                # 3. tools/list
                send_msg({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                tools_resp = read_msg()
                self.assertEqual(tools_resp["id"], 2)
                tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
                self.assertTrue({"get_status", "observe_window", "click", "end_desktop_session"} <= tool_names)

                # 4. get_status over stdio (verifies no transport-header crash & update fields present)
                send_msg({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "get_status", "arguments": {}},
                })
                status_resp = read_msg()
                self.assertEqual(status_resp["id"], 3)
                self.assertFalse(status_resp["result"].get("isError", False))
                payload = json.loads(status_resp["result"]["content"][0]["text"])
                self.assertEqual(payload["version"], VERSION)
                self.assertIn("latest_version", payload)
                self.assertIn("update_available", payload)
                self.assertIn("release_url", payload)
            finally:
                if proc.stdin:
                    proc.stdin.close()
                proc.wait(timeout=8)
                if proc.stderr:
                    proc.stderr.close()

    def test_registry_manifests_and_github_workflow_validity(self):
        pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        version = pyproject["project"]["version"]
        self.assertEqual(pyproject["project"]["name"], "open-computeruse")
        self.assertEqual(
            pyproject["project"]["scripts"]["open-computeruse"],
            "open_computeruse.__main__:main",
        )

        # server.json
        server_json = json.loads((REPO_ROOT / "server.json").read_text(encoding="utf-8"))
        self.assertIn("modelcontextprotocol.io/schemas/", server_json["$schema"])
        self.assertEqual(server_json["name"], "io.github.Sakura-0311/open-computeruse")
        self.assertEqual(server_json["version"], version)
        pkg = server_json["packages"][0]
        self.assertEqual(pkg["registryType"], "pypi")
        self.assertEqual(pkg["identifier"], "open-computeruse")
        self.assertEqual(pkg["version"], version)
        self.assertEqual(pkg["runtimeHint"], "uvx")
        self.assertEqual(pkg["transport"]["type"], "stdio")
        # The remote entry was a loopback URL, which the Official MCP Registry
        # rejects (invalid-remote-url); the package entry is the published surface.
        self.assertNotIn("remotes", server_json)

        # README ownership marker for Official MCP Registry PyPI verification
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"<!-- mcp-name: {server_json['name']} -->", readme)

        # glama.json
        glama = json.loads((REPO_ROOT / "glama.json").read_text(encoding="utf-8"))
        self.assertEqual(glama["maintainers"], ["Sakura-0311"])

        # llms.txt
        llms = (REPO_ROOT / "llms.txt").read_text(encoding="utf-8")
        self.assertIn("uvx open-computeruse --stdio", llms)
        self.assertIn("OpenComputerUse", llms)

        # smithery.yaml & .github/workflows/release.yml YAML validation
        import yaml

        smithery = yaml.safe_load((REPO_ROOT / "smithery.yaml").read_text(encoding="utf-8"))
        self.assertEqual(smithery["startCommand"]["type"], "stdio")
        self.assertIn("uvx", smithery["startCommand"]["commandFunction"])

        workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
        # Note: PyYAML parses unquoted `on:` as boolean True
        on_cfg = workflow.get("on") or workflow.get(True)
        self.assertEqual(on_cfg["push"]["tags"], ["v*"])
        jobs = workflow["jobs"]
        self.assertTrue({
            "build-windows-and-wheel",
            "publish-github-release",
            "publish-pypi",
            "publish-mcp-registry",
        } <= set(jobs.keys()))
        pypi_job = jobs["publish-pypi"]
        self.assertEqual(pypi_job["environment"], "pypi")
        self.assertEqual(pypi_job["permissions"]["id-token"], "write")
        publish_step = next(s for s in pypi_job["steps"] if "pypa/gh-action-pypi-publish" in s.get("uses", ""))
        self.assertNotIn("password", publish_step.get("with", {}))
        registry_job = jobs["publish-mcp-registry"]
        self.assertEqual(registry_job["needs"], ["publish-github-release", "publish-pypi"])
        self.assertEqual(registry_job["permissions"]["id-token"], "write")

        # Both updater entry points now consume the same embedded/packaged
        # transactional worker instead of duplicating its source in C# strings.
        update_cs = (REPO_ROOT / "desktop" / "UpdateManager.cs").read_text(encoding="utf-8")
        desktop_build = (REPO_ROOT / "desktop" / "build.ps1").read_text(encoding="utf-8")
        python_update = (REPO_ROOT / "src" / "open_computeruse" / "updater.py").read_text(encoding="utf-8")
        worker = (REPO_ROOT / "src" / "open_computeruse" / "update-worker.ps1").read_text(encoding="utf-8")
        self.assertIn('GetManifestResourceStream("OpenComputerUseDesktop.update-worker.ps1")', update_cs)
        self.assertIn("src/open_computeruse/update-worker.ps1", desktop_build)
        self.assertIn("OpenComputerUseDesktop.update-worker.ps1", desktop_build)
        self.assertIn('with_name("update-worker.ps1")', python_update)
        self.assertIn("Get-InstallExeProcs", worker)
        self.assertIn("Copy-WithRetry", worker)
        self.assertIn("Save-Journal", worker)
        self.assertIn("Restore-Journal", worker)
        self.assertIn("Updated checksum mismatch", worker)


if __name__ == "__main__":
    unittest.main()
