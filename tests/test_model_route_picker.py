"""Offline WPF and source-contract checks for the model connection route cards."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319"
CSC = FRAMEWORK / "csc.exe"


class ModelRoutePickerTests(unittest.TestCase):
    def test_form_preserves_route_order_and_selection_only_changes_draft(self):
        form = (ROOT / "desktop/LocalModelConnectionWindow.cs").read_text(encoding="utf-8")
        choices = re.search(r"provider\.ItemsSource\s*=\s*new\[\]\s*\{([^}]+)\}", form)
        self.assertIsNotNone(choices)
        self.assertEqual(
            [item.strip() for item in choices[1].split(",")],
            [
                'T("paired_agent")',
                'T("api_fallback") + " · OpenAI"',
                'T("api_fallback") + " · DeepSeek"',
                'T("api_fallback") + " · Alibaba Cloud"',
                'T("api_fallback") + " · " + T("custom")',
                'T("codex_route")',
                'I18n.T("dsh.route")',
                'T("acp_route")',
            ],
        )
        selection = form.split("provider.SelectionChanged +=", 1)[1].split(
            "pairTarget.SelectionChanged +=", 1
        )[0]
        compact = re.sub(r"\s", "", selection)
        # Keep the original route/probe ordering, but allow the discovery
        # lifecycle and draft-preservation work required by the new ACP UI.
        ordered = (
            "delegate{if(loading)return;",
            "InvalidateModelProbe();",
            "if(dshProbe!=null)dshProbe.Cancel();",
            "CancelAcpDiscovery();",
            "if(previousRoute==7)RememberAcpDraft();",
            "loading=true;try{LoadSelectedRoute();}finally{loading=false;}",
            "previousRoute=provider.SelectedIndex;",
            "UpdateRouteUi();",
            "if(provider.SelectedIndex==7&&!AcpHasPath())StartAcpDiscovery();",
        )
        offsets = [compact.index(fragment) for fragment in ordered]
        self.assertEqual(offsets, sorted(offsets))
        # Deliberate call allowlist: any added operation must be reviewed
        # before a route selection is allowed to invoke it.
        calls = re.findall(r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\(", compact)
        self.assertEqual(
            [call for call in calls if call != "if"],
            ["InvalidateModelProbe", "dshProbe.Cancel", "CancelAcpDiscovery",
             "RememberAcpDraft", "LoadSelectedRoute", "UpdateRouteUi",
             "AcpHasPath", "StartAcpDiscovery"],
        )
        self.assertEqual(
            re.findall(r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)=(?!=)", compact),
            ["loading", "loading", "previousRoute"],
        )
        self.assertNotRegex(selection, r"\b(?:SaveLocal\w*|SaveDshLocal|SaveAcpLocal|ClearLocal\w*|Enable|Disable|MessageBox|Clipboard|Process|StartInfo|TestConnection|Fingerprint\w*)\b")
        load = form.split("private void LoadSelectedRoute()", 1)[1].split(
            "private void LoadOriginal()", 1
        )[0]
        update = form.split("private void UpdateRouteUi()", 1)[1].split(
            "private bool NeedsPairTarget()", 1
        )[0]
        for draft_only in (load, update):
            self.assertNotRegex(draft_only, r"\b(?:SaveLocal\w*|SaveDshLocal|SaveAcpLocal|ClearLocal\w*|Enable|Disable|MessageBox|Clipboard)\b")
        save = form.split("save.Click +=", 1)[1].split("test.Click +=", 1)[0]
        self.assertIn("MessageBoxResult.No", save)
        dsh = save.split("if(provider.SelectedIndex==6)", 1)[1]
        confirm = dsh.index("MessageBox.Show")
        recheck = dsh.index("var verified=await ReadDshStatus()")
        bind = dsh.index("PlannerSettings.SaveDshLocal(original, verified")
        self.assertLess(confirm, recheck)
        self.assertLess(recheck, bind)
        acp = save.split("if (provider.SelectedIndex == 7)", 1)[1].split("if(provider.SelectedIndex==6)", 1)[0]
        self.assertLess(acp.index("AcpAgentClient.ValidRoute"), acp.index("MessageBox.Show"))
        self.assertLess(acp.index("MessageBox.Show"), acp.index("PlannerSettings.SaveAcpLocal"))
        self.assertIn("!= MessageBoxResult.Yes) return", acp)
        planner = (ROOT / "desktop/TextPlanner.cs").read_text(encoding="utf-8")
        commit = planner.split("private void SaveFileCore", 1)[1].split("internal static void NotifyChanged", 1)[0]
        self.assertLess(commit.index("FullAcpValid()"), commit.index("File.WriteAllBytes"))

    @unittest.skipUnless(os.name == "nt" and CSC.is_file(), "Requires Windows .NET Framework WPF")
    def test_cards_layout_selection_and_localized_labels_headless(self):
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / "ModelRoutePickerFixture.exe"
            assemblies = [
                *(FRAMEWORK / "WPF" / dll for dll in (
                    "WindowsBase.dll", "PresentationCore.dll", "PresentationFramework.dll",
                    "UIAutomationTypes.dll", "UIAutomationProvider.dll",
                )),
                FRAMEWORK / "System.Xaml.dll",
                FRAMEWORK / "System.Web.Extensions.dll",
            ]
            compile_result = subprocess.run(
                [
                    str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                    "/codepage:65001", "/utf8output", f"/out:{exe}",
                    *(f"/reference:{assembly}" for assembly in assemblies),
                    str(ROOT / "tests/fixtures/ModelRoutePickerFixture.cs"),
                    str(ROOT / "desktop/ModelRoutePicker.cs"),
                ],
                capture_output=True, encoding="utf-8", errors="replace", timeout=30,
            )
            self.assertEqual(
                compile_result.returncode, 0, compile_result.stdout + compile_result.stderr
            )
            result = subprocess.run(
                [str(exe), str(ROOT / "desktop/locales")],
                capture_output=True, encoding="utf-8", errors="replace", timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("assertions across nine locales", result.stdout)
