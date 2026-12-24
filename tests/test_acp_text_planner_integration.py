"""Synthetic end-to-end ACP planner integration (no vendor, desktop or network)."""
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"


class AcpTextPlannerIntegration(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows native DPAPI and ACP")
    def test_persisted_planner_to_synthetic_child(self):
        with TemporaryDirectory(prefix="ocu-acp-integration-") as tmp:
            folder = Path(tmp)
            state = folder / "state"
            state.mkdir()
            (state / "synthetic.marker").write_text("test", encoding="ascii")
            exe = folder / "AcpTextPlannerFixture.exe"
            sources = ["AppPaths.cs", "TextPlanner.cs", "AcpAgentClient.cs", "CandidateUnicode.cs", "DshHostClient.cs", "AgentPlannerCapability.cs"]
            cmd = [str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5", "/codepage:65001", f"/out:{exe}",
                   *[f"/reference:{CSC.parent / a}" for a in ("System.Net.Http.dll", "System.Security.dll", "System.Web.Extensions.dll")],
                   str(ROOT / "tests/fixtures/acp_text_planner_integration.cs"), *[str(ROOT / "desktop" / s) for s in sources]]
            build = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            for mode in ("valid", "extra", "invalid", "tool", "turn", "turnbad", "answer", "stall"):
                shutil.copyfile(exe, folder / (mode + ".exe"))
            run = subprocess.run([str(exe)], cwd=folder, env=dict(os.environ, GEMINI_MCP_STATE_DIR=str(state)), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            for label in ("persisted selection and lock", "rejected extra", "rejected invalid", "rejected tool", "strict turn", "rejected turnbad", "answer", "rejected revoked in flight"):
                self.assertIn("PASS " + label, run.stdout)
