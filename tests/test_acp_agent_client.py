"""Real ACP native transport against a disposable synthetic child; no vendor access."""
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

class AcpAgentClientTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows C# native ACP fixture")
    def test_native_protocol_and_process_tree(self):
        with TemporaryDirectory(prefix="ocu-acp-test-") as tmp:
            folder = Path(tmp)
            exe = folder / "AcpFixture.exe"
            compile_result = subprocess.run([str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5", "/codepage:65001", "/reference:System.Web.Extensions.dll", f"/out:{exe}", str(ROOT / "desktop" / "AcpAgentClient.cs"), str(ROOT / "tests/fixtures/acp_settings.cs"), str(ROOT / "tests" / "fixtures" / "acp_agent_fixture.cs")], capture_output=True, text=True, timeout=40)
            self.assertEqual(compile_result.returncode, 0, compile_result.stdout + compile_result.stderr)
            for mode in ("good", "tool", "fs", "activity", "wrong", "wrongmetadata", "duplicate", "invalidjson", "late", "large", "stderr", "stall", "tree", "cline", "cursor-agent", "probe-before", "probe-after", "probe-both", "probe-wrongbefore", "probe-wrongafter", "probe-toolbefore", "probe-toolafter", "probe-malformed", "probe-textafter", "plan-before"):
                shutil.copyfile(exe, folder / (mode + ".exe"))
            for scenario in ("grok-valid", "grok-missing", "grok-duplicate"):
                directory = folder / scenario
                directory.mkdir()
                shutil.copyfile(exe, directory / "grok.exe")
            result = subprocess.run([str(exe)], cwd=folder, capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for name in ("native protocol", "fixed Cline Cursor and advertised Grok cached auth", "exact-session creation and probe advisory only", "rejected tool", "rejected fs", "rejected activity", "rejected wrong", "rejected wrongmetadata", "rejected duplicate", "rejected invalidjson", "rejected late", "rejected large", "rejected stderr", "cancellation and revocation", "descendant retired"):
                self.assertIn("PASS " + name, result.stdout)

    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows C# native ACP fixture")
    def test_node_runtime_and_entrypoint_dual_pin(self):
        node = shutil.which("node.exe")
        if not node:
            self.skipTest("No direct native Node runtime")
        with TemporaryDirectory(prefix="ocu-acp-node-test-") as tmp:
            folder = Path(tmp)
            exe = folder / "AcpFixture.exe"
            compile_result = subprocess.run([str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5", "/codepage:65001", "/reference:System.Web.Extensions.dll", f"/out:{exe}", str(ROOT / "desktop" / "AcpAgentClient.cs"), str(ROOT / "tests/fixtures/acp_settings.cs"), str(ROOT / "tests" / "fixtures" / "acp_agent_fixture.cs")], capture_output=True, text=True, timeout=40)
            self.assertEqual(compile_result.returncode, 0, compile_result.stdout + compile_result.stderr)
            script = folder / "synthetic agent.js"
            shutil.copyfile(ROOT / "tests" / "fixtures" / "acp_node_fixture.js", script)
            script.with_suffix(".cmd").write_text("@exit /b 1", encoding="ascii")
            result = subprocess.run([str(exe), "--node-test", node, str(script)], cwd=folder, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            if "SKIP native Node unavailable" in result.stdout:
                self.skipTest("Node path not a pinned direct native executable")
            self.assertIn("PASS dual-pinned Node fixture and fixed args", result.stdout)

if __name__ == "__main__":
    unittest.main()
