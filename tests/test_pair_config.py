"""Offline fixture: client configuration syntax and isolated, non-network DSH consent."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
CSC = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


class PairConfigTests(unittest.TestCase):
    def test_selection_drives_copy_and_controls_help(self):
        ui = (DESKTOP / "LocalModelConnectionWindow.cs").read_text(encoding="utf-8")
        self.assertIn("pairTarget.SelectedIndex = -1", ui)
        self.assertIn("pairTarget.SelectedItem as string", ui)
        self.assertIn("pairChoices.TryGetValue(name, out agent)", ui)
        self.assertIn("Clipboard.SetText(chosen.HasValue ? LocalAgentConnector.PairSnippet(chosen.Value, python) : LocalAgentConnector.GenericPairSnippet(python))", ui)
        self.assertIn("copySetup.IsEnabled = pair && setupAvailable && pairTarget.SelectedIndex >= 0", ui)
        copy = ui.split("copySetup.Click +=", 1)[1].split("panel.Children.Add(copySetup)", 1)[0]
        self.assertLess(copy.index("if (!setupAvailable || pairTarget.SelectedIndex < 0) return;"), copy.index("Clipboard.SetText"))
        self.assertNotIn("File.Write", copy)
        self.assertEqual(ui.count("Clipboard.SetText"), 1)
        self.assertLess(ui.index("var verified=await ReadDshStatus()"), ui.index("PlannerSettings.SaveDshLocal(original, verified"))
        for locale in (DESKTOP / "locales").glob("*.json"):
            data = json.loads(locale.read_text(encoding="utf-8-sig"))
            for key in ("model_connection.pair_setup_manual", "model_connection.pair_setup_continue", "dsh.route_rebound"):
                self.assertTrue(data.get(key), f"{key}: {locale.name}")

    def _build_fixture(self, folder):
        exe = folder / "PairConfigFixture.exe"
        fw = CSC.parent
        libs = [fw / "WPF" / k for k in ("PresentationCore.dll", "PresentationFramework.dll", "WindowsBase.dll")]
        libs += [fw / k for k in ("System.Xaml.dll", "System.Net.Http.dll", "System.Web.Extensions.dll",
                                  "System.Security.dll", "System.Drawing.dll", "System.Windows.Forms.dll",
                                  "System.IO.Compression.dll", "System.IO.Compression.FileSystem.dll")]
        build = subprocess.run([str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
            "/codepage:65001", "/utf8output", "/main:OpenComputerUseDesktop.PairConfigFixture", f"/out:{exe}",
            *[f"/reference:{lib}" for lib in libs], str(ROOT / "tests/fixtures/pair_config_fixture.cs"),
            *map(str, DESKTOP.glob("*.cs"))], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
        self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
        return exe

    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows C# fixture")
    def test_real_generators(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            exe = self._build_fixture(folder)
            code = subprocess.run([str(exe)], cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(code.returncode, 0, code.stderr)
            snippets = json.loads(code.stdout)
            expected_targets = {"Codex", "VSCode", "Zed", "Continue", "Cursor", "Cline", "RooCode", "GeminiCli", "Windsurf", "Generic"}
            self.assertEqual(set(snippets), expected_targets)
            for target, snippet in snippets.items():
                if target == "Generic":
                    entry = json.loads(snippet)
                    self.assertEqual(set(entry), {"name", "command", "args"})
                    self.assertEqual(entry.pop("name"), "ocu-text-agent")
                elif target == "Codex":
                    entry = tomllib.loads(snippet)["mcp_servers"]["ocu-text-agent"]
                elif target == "Continue":
                    label, item = snippet.strip().split("\n  - ")
                    self.assertTrue(label.endswith("schema: v1\nmcpServers:"))
                    entry = json.loads(item)
                    self.assertEqual(entry.pop("name"), "ocu-text-agent")
                else:
                    roots = {"VSCode": "servers", "Zed": "context_servers"}
                    top = json.loads(snippet)
                    expected_root = roots.get(target, "mcpServers")
                    self.assertEqual(list(top), [expected_root])
                    entry = top[expected_root]["ocu-text-agent"]
                self.assertEqual(entry["command"], 'C:\\pair fixture\\Oé\\"quoted"\\python.exe')
                self.assertEqual(entry["args"], ["-m", "open_computeruse.text_agent"])
                self.assertEqual(entry.get("type"), "stdio" if target in {"VSCode", "Continue", "RooCode"} else None)

    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows C# fixture")
    def test_isolated_consent_binding(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            exe = self._build_fixture(folder)
            state = folder / "state"
            state.mkdir()
            (state / "synthetic-only").touch()
            consent = subprocess.run([str(exe), "dsh"], cwd=folder, env=dict(os.environ, GEMINI_MCP_STATE_DIR=str(state)),
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(consent.returncode, 0, consent.stderr)
