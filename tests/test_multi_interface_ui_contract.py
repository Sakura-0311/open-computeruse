"""Step 6 UI contract tests: multi-instance console UI, preset selection preservation, locales, and WPF build."""
import json
import os
import re
import subprocess
import unittest
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
LOCALE_DIR = ROOT / "desktop" / "locales"
LOCALES = [
    "de-DE", "en-US", "fr-FR", "it-IT", "ja-JP", "ko-KR", "ru-RU", "zh-CN", "zh-TW",
]

EXPECTED_MI_KEYS = {
    "mi.add_instance_alias", "mi.add_instance_browse", "mi.add_instance_confirm_ok", "mi.add_instance_dir",
    "mi.add_instance_hint", "mi.add_instance_invalid_path", "mi.add_instance_kind", "mi.add_instance_ok",
    "mi.add_instance_path", "mi.add_instance_title", "mi.all_types", "mi.bind_dir", "mi.bind_dir_ok",
    "mi.clear_subset_button", "mi.clear_subset_confirm", "mi.clear_subset_title", "mi.clear_subset_need_selection", "mi.dialog_cancel",
    "mi.group_header_fmt", "mi.isolation_root_fmt", "mi.only_filtered", "mi.preset_global_toggle_note",
    "mi.preset_scope_filtered_fmt", "mi.preset_scope_global_fmt", "mi.prune_stale_confirm",
    "mi.prune_stale_has_inflight", "mi.prune_stale_node", "mi.prune_stale_ok", "mi.prune_stale_title",
    "mi.reset_cred", "mi.reset_cred_confirm", "mi.reset_cred_http_hint", "mi.reset_cred_idle", "mi.reset_cred_ok",
    "mi.safe_mode_http_body", "mi.safe_mode_http_title", "mi.select_in_scope", "mi.stale_badge",
    "mi.subset_too_small", "mi.type_filter_label",
    "mi.remove_record", "mi.remove_record_confirm", "mi.remove_record_configured_hint",
    "mi.remove_record_ok", "mi.remove_record_failed", "mi.manual_no_marker",
}


@pytest.fixture(scope="module")
def mi_desktop_exe(tmp_path_factory):
    """Compile WPF desktop into an isolated temp dir named opencomputeruse.exe (never repo root)."""
    folder = tmp_path_factory.mktemp("mi_ui_desktop")
    out = folder / "opencomputeruse.exe"
    comp = subprocess.run(
        [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(ROOT / "desktop" / "build.ps1"),
            "-OutputPath", str(out),
        ],
        cwd=str(ROOT), capture_output=True, text=True, errors="replace", timeout=240,
    )
    assert comp.returncode == 0, comp.stdout[-4000:] + "\n" + comp.stderr[-2000:]
    assert out.is_file() and out.stat().st_size > 100000
    return out


def read_cs(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def extract_method(text: str, signature: str, next_signature: str) -> str:
    assert signature in text, f"missing signature: {signature}"
    tail = text.split(signature, 1)[1]
    end = tail.find(next_signature)
    assert end > 0, f"missing next signature: {next_signature}"
    return tail[:end]


RUNTIME_HARNESS = r'''
using System;
using System.Collections.Generic;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;

class MultiInterfaceUiFixture {
    static void Check(bool ok, string msg) { if (!ok) throw new Exception("CHECK FAILED: " + msg); }

    static Dictionary<string, object> Node(string fp, string name, string ct, string transport, bool stale) {
        return new Dictionary<string, object> {
            { "fingerprint", fp }, { "display_name", name }, { "client_type", ct },
            { "transport_kind", transport }, { "is_stale", stale }, { "status", stale ? "offline" : "idle" }
        };
    }

    static List<ComboBox> PresetCombos(WrapPanel panel) {
        var list = new List<ComboBox>();
        foreach (var c in panel.Children) {
            var cb = c as ComboBox;
            if (cb != null) list.Add(cb);
        }
        return list;
    }

    static Button FindPruneButton(Grid grid, string pruneLabel) {
        foreach (UIElement el in grid.Children) {
            var sp = el as StackPanel;
            if (sp == null) continue;
            foreach (var child in sp.Children) {
                var b = child as Button;
                if (b != null && Convert.ToString(b.Content) == pruneLabel) return b;
            }
        }
        return null;
    }

    static Button FindButtonByContent(object rootObj, string content) {
        var root = rootObj as DependencyObject;
        if (root == null) return null;
        var b = root as Button;
        if (b != null && Convert.ToString(b.Content) == content) return b;
        var p = root as Panel;
        if (p != null) {
            foreach (var child in p.Children) {
                var found = FindButtonByContent(child, content);
                if (found != null) return found;
            }
        }
        return null;
    }

    static bool HasRemoveButton(Assembly asm, Type viewType, object view, BindingFlags flags, bool running, bool isDefault, bool bound, out string autoName) {
        autoName = "";
        var kindEnumType = asm.GetType("OpenComputerUseDesktop.LocalAgentKind");
        var stateEnumType = asm.GetType("OpenComputerUseDesktop.LocalAgentConfigState");
        var profType = asm.GetType("OpenComputerUseDesktop.AgentInstanceProfile");
        var descType = asm.GetType("OpenComputerUseDesktop.LocalAgentDescriptor");
        var prof = Activator.CreateInstance(profType, true);
        profType.GetField("Kind").SetValue(prof, Enum.Parse(kindEnumType, "Cursor"));
        profType.GetField("KindSlug").SetValue(prof, "cursor");
        profType.GetField("IsolationRoot").SetValue(prof, bound ? @"C:\fixture-isolated\cursor-prof-1" : null);
        profType.GetField("Fingerprint").SetValue(prof, new string('b', 64));
        profType.GetField("DefaultName").SetValue(prof, "Cursor 二号");
        profType.GetField("Running").SetValue(prof, running);
        profType.GetField("ProcessStateKnown").SetValue(prof, true);
        profType.GetField("IsDefaultInstance").SetValue(prof, isDefault);

        var desc = Activator.CreateInstance(descType, true);
        var iFlags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
        descType.GetField("Kind", iFlags).SetValue(desc, Enum.Parse(kindEnumType, "Cursor"));
        descType.GetField("Id", iFlags).SetValue(desc, "cursor-second");
        descType.GetField("DisplayName", iFlags).SetValue(desc, "Cursor 二号");
        descType.GetField("ConfigPath", iFlags).SetValue(desc, @"C:\fixture-isolated\cursor-prof-1\.cursor\mcp.json");
        descType.GetField("State", iFlags).SetValue(desc, Enum.Parse(stateEnumType, "NotConfigured"));
        descType.GetField("AgentProfile", iFlags).SetValue(desc, prof);

        var sp = new StackPanel();
        viewType.GetMethod("AddMultiInterfaceInstanceDetails", flags).Invoke(view, new object[] { sp, desc, true });
        string removeText = Convert.ToString(asm.GetType("OpenComputerUseDesktop.I18n")
            .GetMethod("T", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic)
            .Invoke(null, new object[] { "mi.remove_record" }));
        Check(removeText != "mi.remove_record" && !string.IsNullOrEmpty(removeText), "Embedded locale missing mi.remove_record");
        var btn = FindButtonByContent(sp, removeText);
        if (btn != null) autoName = System.Windows.Automation.AutomationProperties.GetName(btn) ?? "";
        return btn != null;
    }

    [STAThread]
    static int Main(string[] args) {
        try {
            var asm = Assembly.LoadFrom(args[0]);
            var app = Application.Current ?? new Application();
            var desktopAppType = asm.GetType("OpenComputerUseDesktop.DesktopApp");
            var loadWindow = desktopAppType.GetMethod("LoadWindow", BindingFlags.Static | BindingFlags.NonPublic);
            var win = (Window)loadWindow.Invoke(null, null);

            Check(win.FindName("MatrixTypeFilterCombo") is ComboBox, "MatrixTypeFilterCombo missing in XAML");
            Check(win.FindName("MatrixOnlyFilteredToggle") is CheckBox, "MatrixOnlyFilteredToggle missing in XAML");
            Check(win.FindName("MatrixClearSubsetButton") is Button, "MatrixClearSubsetButton missing in XAML");
            Check(win.FindName("MatrixInstanceFilterBar") is WrapPanel, "MatrixInstanceFilterBar missing in XAML");
            Check(win.FindName("LocalAgentAddInstanceButton") is Button, "LocalAgentAddInstanceButton missing in XAML");
            Check(win.FindName("LocalAgentAddInstanceLabel") is TextBlock, "LocalAgentAddInstanceLabel missing in XAML");
            Check(win.FindName("MatrixPresets") is WrapPanel, "MatrixPresets companion container missing");

            var viewType = asm.GetType("OpenComputerUseDesktop.DesktopView");
            var view = System.Runtime.Serialization.FormatterServices.GetUninitializedObject(viewType);
            var flags = BindingFlags.Instance | BindingFlags.NonPublic;
            viewType.GetField("window", flags).SetValue(view, win);
            viewType.GetField("collabMatrixCombos", flags).SetValue(view, new List<ComboBox>());
            viewType.GetField("collabViewReady", flags).SetValue(view, true);

            var renderMatrix = viewType.GetMethod("RenderCollabMatrix", flags);
            var presetPanel = (WrapPanel)win.FindName("MatrixPresets");
            var combosField = viewType.GetField("collabMatrixCombos", flags);
            var mainFpField = viewType.GetField("selectedMainFp", flags);
            var peerFpField = viewType.GetField("selectedPeerFp", flags);
            var sigField = viewType.GetField("lastCollabMatrixSig", flags);
            var lastSnapField = viewType.GetField("lastInteropSnapshot", flags);

            const string fpCodex1 = "fp_codex_0001";
            const string fpCodex2 = "fp_codex_0002";
            const string fpCursor = "fp_cursor_001";

            Func<long, string, bool, bool, Dictionary<string, object>> makeSnap = (rev, edgeLevel, secondStale, inflight) =>
                new Dictionary<string, object> {
                    { "delegate_tier_enabled", true },
                    { "matrix_revision", rev },
                    { "shared_bearer_single_client", false },
                    { "nodes", new object[] {
                        Node(fpCodex1, "Codex Default", "codex", "local_http", false),
                        Node(fpCodex2, "Codex Second", "codex", "stdio", secondStale),
                        Node(fpCursor, "Cursor Main", "cursor", "local_http", false),
                    } },
                    { "matrix", new object[] {
                        new Dictionary<string, object> { { "commander_fp", fpCodex1 }, { "target_fp", fpCodex2 }, { "level", edgeLevel } },
                    } },
                    { "messages", new object[] {
                        new Dictionary<string, object> {
                            { "id", "m1" }, { "from_fp", fpCursor }, { "to_fp", fpCodex2 },
                            { "delivery_status", inflight ? "queued" : "replied" }
                        }
                    } },
                };

            var snap1 = makeSnap(1L, "off", false, false);
            lastSnapField.SetValue(view, snap1);
            renderMatrix.Invoke(view, new object[] { snap1 });

            // 1. Bug #15 / P0 #15: preset first/second and MatrixTypeFilterCombo all protected by collabMatrixCombos.
            var regCombos = (List<ComboBox>)combosField.GetValue(view);
            var p1 = PresetCombos(presetPanel);
            Check(p1.Count == 2, "Expected exactly 2 preset target ComboBoxes");
            Check(regCombos.Contains(p1[0]) && regCombos.Contains(p1[1]), "first/second must be in collabMatrixCombos");
            var typeCombo = (ComboBox)win.FindName("MatrixTypeFilterCombo");
            Check(regCombos.Contains(typeCombo), "MatrixTypeFilterCombo must be in collabMatrixCombos");
            Check(typeCombo.Items.Count == 3, "Type filter must list All + codex + cursor");

            // 2. Selecting main/peer updates selectedMainFp/selectedPeerFp and survives rebuild BY fingerprint.
            p1[0].SelectedIndex = 1;
            p1[1].SelectedIndex = 2;
            string chosenMain = (string)mainFpField.GetValue(view);
            string chosenPeer = (string)peerFpField.GetValue(view);
            Check(chosenMain == fpCodex2 && chosenPeer == fpCursor, "Selected fp fields not updated from combo selection");

            var snap2 = makeSnap(2L, "message", false, false);
            renderMatrix.Invoke(view, new object[] { snap2 });
            var p2 = PresetCombos(presetPanel);
            Check(!object.ReferenceEquals(p1[0], p2[0]), "RenderPresets should rebuild new controls");
            Check((string)mainFpField.GetValue(view) == fpCodex2, "selectedMainFp drifted after rebuild");
            Check((string)peerFpField.GetValue(view) == fpCursor, "selectedPeerFp drifted after rebuild");
            var selectedFirstItem = p2[0].SelectedItem as ComboBoxItem;
            var selectedSecondItem = p2[1].SelectedItem as ComboBoxItem;
            Check(selectedFirstItem != null && (string)selectedFirstItem.Tag == fpCodex2, "first did not restore selection by fp");
            Check(selectedSecondItem != null && (string)selectedSecondItem.Tag == fpCursor, "second did not restore selection by fp");

            string labelText = Convert.ToString(selectedFirstItem.Content);
            Check(labelText.Contains("Codex Second") && labelText.Contains("Codex") && labelText.Contains("Stdio") && labelText.EndsWith("dex_0002"),
                "Preset label missing unambiguous identity fields: " + labelText);

            // 3. Dropdown freeze protection: while dropdown-open flag set, changed snapshot defers rebuild.
            var openFlag = viewType.GetField("MatrixDropDownOpenForTest", flags);
            openFlag.SetValue(view, true);
            var snap3 = makeSnap(3L, "delegate", false, false);
            renderMatrix.Invoke(view, new object[] { snap3 });
            Check((bool)viewType.GetField("collabMatrixDeferred", flags).GetValue(view), "Open dropdown did not defer matrix rebuild");
            openFlag.SetValue(view, false);
            viewType.GetMethod("FlushDeferredCollabMatrix", flags).Invoke(view, null);
            Check((string)peerFpField.GetValue(view) == fpCursor, "Flush after dropdown close lost selectedPeerFp");

            // 4. Type filter narrows preset dropdown visible items to matching client_type.
            int cursorIdx = -1;
            for (int i = 0; i < typeCombo.Items.Count; i++) {
                var it = typeCombo.Items[i] as ComboBoxItem;
                if (it != null && (string)it.Tag == "cursor") cursorIdx = i;
            }
            Check(cursorIdx > 0, "cursor filter item missing");
            typeCombo.SelectedIndex = cursorIdx;
            var pFiltered = PresetCombos(presetPanel);
            Check(pFiltered[0].Items.Count == 1, "Type filter cursor should narrow first dropdown to 1 item");
            Check((string)((ComboBoxItem)pFiltered[0].Items[0]).Tag == fpCursor, "Filtered item must be cursor fp");

            typeCombo.SelectedIndex = 0;
            Check(PresetCombos(presetPanel)[0].Items.Count == 3, "All types filter should restore all 3 nodes");

            // 5. Stale node prune button disabled with in-flight messages, enabled when drained.
            var snapBusy = makeSnap(4L, "off", true, true);
            lastSnapField.SetValue(view, snapBusy);
            sigField.SetValue(view, null);
            renderMatrix.Invoke(view, new object[] { snapBusy });
            var matrixGrid = (Grid)win.FindName("CollabMatrixGrid");
            string pruneLabel = (string)asm.GetType("OpenComputerUseDesktop.I18n")
                .GetMethod("T", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic)
                .Invoke(null, new object[] { "mi.prune_stale_node" });
            Button pruneBtnBusy = FindPruneButton(matrixGrid, pruneLabel);
            Check(pruneBtnBusy != null, "Stale node row should show prune button");
            Check(!pruneBtnBusy.IsEnabled, "Prune button must be disabled while node has in-flight messages");

            var snapReady = makeSnap(5L, "off", true, false);
            lastSnapField.SetValue(view, snapReady);
            sigField.SetValue(view, null);
            renderMatrix.Invoke(view, new object[] { snapReady });
            Button pruneBtnReady = FindPruneButton(matrixGrid, pruneLabel);
            Check(pruneBtnReady != null && pruneBtnReady.IsEnabled, "Prune button must be enabled once stale node has no in-flight messages");

            // 6. Remove record button visibility contract (bound + non-default + offline only; embedded locale).
            string autoName;
            Check(HasRemoveButton(asm, viewType, view, flags, false, false, true, out autoName),
                "Offline non-default bound instance must show Remove record button");
            Check(autoName.Contains("Cursor 二号"), "Remove button AutomationProperties.Name includes instance label: " + autoName);
            Check(!HasRemoveButton(asm, viewType, view, flags, false, true, true, out autoName),
                "Default instance must NOT show Remove record button");
            Check(!HasRemoveButton(asm, viewType, view, flags, true, false, true, out autoName),
                "Running instance must NOT show Remove record button");
            Check(!HasRemoveButton(asm, viewType, view, flags, false, false, false, out autoName),
                "Unbound instance must NOT show Remove record button");

            // 7. AG node transport badges reflect serialized transport_kind (Stdio vs HTTP).
            var tFlags = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
            var badgeMethod = viewType.GetMethod("TransportBadge", tFlags);
            Check(badgeMethod != null, "TransportBadge method missing");
            var agStdioNode = Node("fp_ag_1", "反重力 甲", "antigravity", "stdio", false);
            var agHttpNode = Node("fp_ag_2", "反重力 甲", "antigravity", "local_http", false);
            Check(Convert.ToString(badgeMethod.Invoke(null, new object[] { agStdioNode })) == "Stdio",
                "AG stdio node badge must read Stdio");
            Check(Convert.ToString(badgeMethod.Invoke(null, new object[] { agHttpNode })) == "HTTP",
                "AG local_http node badge must read HTTP");

            Console.WriteLine("PASS MultiInterface UI runtime checks (freeze protection, Bug #15 fp restore, type filter, stale prune, remove record, ag badges)");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine(ex.ToString());
            return 1;
        }
    }
}
'''


class MultiInterfaceUiContractTests(unittest.TestCase):
    def test_02_nine_locale_files_have_identical_complete_mi_keys(self):
        en = json.loads((LOCALE_DIR / "en-US.json").read_text(encoding="utf-8"))
        for loc in LOCALES:
            raw = (LOCALE_DIR / f"{loc}.json").read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{loc} must not have BOM")
            data = json.loads(raw.decode("utf-8"))
            self.assertEqual(set(data), set(en), f"{loc} key set differs from en-US")
            for key in EXPECTED_MI_KEYS:
                self.assertIn(key, data, f"{loc} missing {key}")
                self.assertTrue(data[key] and data[key] != key, f"{loc} empty value for {key}")
                self.assertNotIn("我们", data[key])
                ph_expected = sorted(re.findall(r"\{\d+\}", en[key]))
                ph_actual = sorted(re.findall(r"\{\d+\}", data[key]))
                self.assertEqual(ph_actual, ph_expected, f"{loc} placeholder mismatch for {key}")

    def test_03_render_local_agent_rows_is_generic_and_preserves_no_we_copy(self):
        app = read_cs("desktop/DesktopApp.cs")
        mi = read_cs("desktop/DesktopApp.MultiInterface.cs")
        profiles = read_cs("desktop/LocalAgentConnector.Profiles.cs")
        xaml = read_cs("desktop/View.xaml")

        render = extract_method(app, "private void RenderLocalAgentRows()", "private void HandleAgentToggle")
        self.assertNotIn("agentRef.Kind == LocalAgentKind.Antigravity", render)
        self.assertIn("bool isInstanceAware = agentRef.AgentProfile != null || agentRef.Profile != null;", render)
        self.assertIn("AddMultiInterfaceGroupHeader(localAgentRows", render)
        self.assertIn("AddMultiInterfaceInstanceDetails(details, agentRef, isInstanceAware);", render)
        self.assertIn("ApplyMultiInterfaceAgentLabels();", render)
        self.assertNotIn("我们", app + mi)
        self.assertIn("LocalAgentAddInstanceButton", xaml)
        self.assertIn("RenameAgentInstance(agent, name.Text)", app)

        self.assertIn("RegisterManualInstance", mi)
        self.assertIn("spec.SupportsManualAdd", mi)
        self.assertIn("AgentRegistry.IsSupportedInstanceSlug(spec.KindSlug)", mi)
        self.assertIn("LocalAgentKind.Dsh", mi)
        self.assertIn("BindAntigravityInstanceDirectory", mi)
        self.assertIn("DeleteInstanceSecretFile", mi)
        self.assertIn("internal static bool BindAntigravityInstanceDirectory", profiles)
        self.assertIn("LocalAgentConnector.DisableAgent(agent, backupDir)", mi)
        self.assertIn("LocalAgentConnector.ClearPersistedVerification(agent.Id)", mi)
        self.assertIn("LocalAgentConnector.EnableAgent(agent, LocalAgentTransport.Stdio", mi)

    def test_04_token_rotation_revocation_and_safe_mode_guidance_contracts(self):
        app = read_cs("desktop/DesktopApp.cs")
        rot = extract_method(app, "private void HandleTokenRotate", "private void HandleTokenRevoke")
        self.assertIn("ClearPersistedVerification(ag.Id)", rot)
        self.assertIn("SyncHttpAgentsAfterRotation(\n                            newTok,", rot)
        self.assertNotIn("ex.Message", rot)

        rev_tail = app.split("private void HandleTokenRevoke", 1)[1]
        rev_end = re.search(r"\n        private (?:async )?(?:void|string|bool|Task)", rev_tail)
        rev = rev_tail[:rev_end.start()] if rev_end else rev_tail
        self.assertIn("ClearPersistedVerification(ag.Id)", rev)
        self.assertIn("CleanupHttpAgentsAfterRevocation(\n                    LocalAgentConnector.DefaultBackupDir())", rev)
        self.assertNotIn("ex.Message", rev)

        toggle = extract_method(app, "private void HandleAgentToggle", "private async void HandleAgentTestConnection")
        self.assertNotIn("EnsureAndLoadStatus", toggle)
        self.assertIn("ReadAgentHttpToken(true)", toggle)
        self.assertLess(toggle.index("ReadAgentHttpToken(false)"), toggle.index("LocalAgentConnector.EnableAgent"))
        self.assertIn('localToken.StartsWith("gcu-fal.", StringComparison.Ordinal)', toggle)
        self.assertIn('"mi.safe_mode_http_body"', toggle)
        safe_pos = toggle.index('"mi.safe_mode_http_body"')
        enable_pos = toggle.index("LocalAgentConnector.EnableAgent")
        self.assertLess(safe_pos, enable_pos)
        self.assertIn("return;", toggle[safe_pos:enable_pos])

    def test_05_presets_cas_selected_nodes_and_companion_hooks_preserved(self):
        collab = read_cs("desktop/CollaborationView.cs")
        mi = read_cs("desktop/CollaborationView.MultiInterface.cs")
        side = read_cs("desktop/CollaborationSidebar.cs")
        xaml = read_cs("desktop/View.xaml")
        server = read_cs("src/open_computeruse/server.py")

        presets = extract_method(collab, "private void RenderPresets(", "private void HandleCollabMatrixChange")
        self.assertIn("PopulatePresetNodes(snapshot, nodes, names, visibleFps, first, second);", presets)
        self.assertIn("GetEffectivePresetScope(nodes, out onlyFiltered)", presets)
        self.assertIn('presetBody["selected_nodes"]=SortedStringArray(scopeFps);', presets)
        self.assertIn('{"revision",revision},{"preset",action},{"nodes",sorted}', presets)
        self.assertIn("if(onlyFiltered)", presets)
        self.assertIn('new[]{enabled?"lock":"unlock","message","delegate","out","star","pair"}', presets)
        self.assertIn('I18n.T("v46."+op)', collab)

        self.assertIn("RegisterPresetComboForFreeze(collabMatrixCombos, first);", mi)
        self.assertIn("RegisterPresetComboForFreeze(collabMatrixCombos, second);", mi)
        self.assertIn("RegisterPresetComboForFreeze(collabMatrixCombos, typeCombo);", mi)
        self.assertIn("RestoreComboByTag(first, selectedMainFp);", mi)
        self.assertIn("RestoreComboByTag(second, selectedPeerFp);", mi)
        self.assertIn("FormatCollabNodeLabel", mi)
        is_any = extract_method(collab, "private bool IsAnyCollabMatrixDropDownOpen()", "private void FlushDeferredCollabMatrix()")
        self.assertIn("collabMatrixCombos", is_any)

        self.assertIn('"/_hub/admin/interop/node/prune"', mi)
        self.assertIn('"/_hub/admin/interop/matrix/preset"', mi)
        self.assertIn('{ "preset", "clear_subset" }', mi)
        self.assertIn('{ "revision", JsonLong(lastInteropSnapshot, "matrix_revision") }', mi)
        self.assertIn('{ "nodes", SortedStringArray(allFps) }', mi)
        self.assertIn('{ "selected_nodes", SortedStringArray(scope) }', mi)
        self.assertIn("HasInflightMessagesForNode", mi)

        self.assertIn('<WrapPanel x:Name="MatrixPresets" Margin="0,0,0,10"/>', xaml)
        self.assertIn("RenderPresets(interop);", collab)
        self.assertIn('{ "revision", JsonLong(lastInteropSnapshot, "matrix_revision") }', collab)
        self.assertIn('JsonBool(interop, "delegate_tier_enabled")', collab)
        self.assertIn('JsonBool(interop, "shared_bearer_single_client")', collab)
        self.assertIn("shared_bearer_single_client", server)
        self.assertIn('"node/prune"', server)
        self.assertIn("SecurityReset", read_cs("desktop/DesktopApp.cs"))

        self.assertIn("TypeAndTransportText(n)", collab)
        self.assertIn("TypeAndTransportText(rowNode)", collab)
        self.assertIn("CreateStalePruneButton(interop, rowNode, rowFp)", collab)
        self.assertIn("TransportLabel(n)", side)
        self.assertIn("rowHost.ToolTip", side)
        self.assertIn('JsonBool(n, "is_stale")', side)

    def test_06_safe_mode_single_instance_copy_and_frontend_gate(self):
        expected_phrases = {
            "zh-CN": ("不会为", "写入", "HTTP 配置", "完全访问", "Stdio", "401"),
            "zh-TW": ("不會為", "寫入", "HTTP 設定", "完全存取", "Stdio", "401"),
            "en-US": ("does not write", "HTTP configuration", "Full Access", "Stdio", "401"),
            "de-DE": ("keine lokale HTTP-Konfiguration", "Vollzugriff", "Stdio", "401"),
            "fr-FR": ("n’écrit pas", "configuration HTTP locale", "accès complet", "Stdio", "401"),
            "it-IT": ("non scrive", "configurazione HTTP locale", "Accesso completo", "Stdio", "401"),
            "ja-JP": ("書き込みません", "HTTP 設定", "完全アクセス", "Stdio", "401"),
            "ko-KR": ("쓰지 않으며", "로컬 HTTP 구성", "완전 액세스", "Stdio", "401"),
            "ru-RU": ("не записывает", "HTTP", "Полный доступ", "Stdio", "401"),
        }
        forbidden_titles = {
            "zh-CN": ("多实例",), "zh-TW": ("多實例",), "en-US": ("multi-instance", "multi instance"),
            "de-DE": ("mehrinstanz",), "fr-FR": ("multi-instance",), "it-IT": ("multi-istanza",),
            "ja-JP": ("複数インスタンス",), "ko-KR": ("다중 인스턴스",), "ru-RU": ("нескольких экземпляр",),
        }
        touched_or_new = [
            "mi.safe_mode_http_title", "mi.safe_mode_http_body", "mi.add_instance_hint",
            "mi.remove_record", "mi.remove_record_confirm", "mi.remove_record_configured_hint",
            "mi.remove_record_ok", "mi.remove_record_failed", "mi.manual_no_marker",
        ]
        pronoun_re = re.compile(r"\b(?:we|our|us|nous|wir|uns|noi|мы)\b|我们|我們|私たち|우리", re.IGNORECASE)
        for loc in LOCALES:
            data = json.loads((LOCALE_DIR / f"{loc}.json").read_text(encoding="utf-8"))
            body = data["mi.safe_mode_http_body"]
            title = data["mi.safe_mode_http_title"]
            for phrase in expected_phrases[loc]:
                self.assertIn(phrase, body, f"{loc} mi.safe_mode_http_body missing {phrase!r}: {body}")
            low_title = title.lower()
            for bad in forbidden_titles[loc]:
                self.assertNotIn(bad, low_title, f"{loc} title must apply to single instances too: {title}")
            for key in touched_or_new:
                self.assertIsNone(pronoun_re.search(data[key]), f"{loc} {key} has plural pronoun: {data[key]}")

        app = read_cs("desktop/DesktopApp.cs")
        toggle = extract_method(app, "private void HandleAgentToggle", "private async void HandleAgentTestConnection")
        self.assertIn("agent.IsProfileBound && safeModeHttp", toggle)
        self.assertIn('I18n.T("mi.safe_mode_http_title")', toggle)
        self.assertIn('I18n.F("mi.safe_mode_http_body", agent.DisplayLabel)', toggle)
        safe_pos = toggle.index('"mi.safe_mode_http_body"')
        enable_pos = toggle.index("LocalAgentConnector.EnableAgent")
        self.assertLess(safe_pos, enable_pos)
        self.assertIn("return;", toggle[safe_pos:enable_pos])

        profiles = read_cs("desktop/LocalAgentConnector.Profiles.cs")
        derive = extract_method(profiles, "internal static bool TryGetInstanceHttpToken(", "internal static string InstanceHttpToken(")
        self.assertIn("SafeModeIn1HttpError", derive)
        self.assertIn('!token.StartsWith("gcu-fal.", StringComparison.Ordinal)', derive)

    def test_07_remove_record_ui_and_manual_marker_source_contracts(self):
        mi = read_cs("desktop/DesktopApp.MultiInterface.cs")
        profiles = read_cs("desktop/LocalAgentConnector.Profiles.cs")

        details = extract_method(mi, "private void AddMultiInterfaceInstanceDetails(", "private void HandleBindInstanceDirectory")
        self.assertIn("!agent.IsDefaultInstance && !agent.IsRunning", details)
        self.assertIn('Content = I18n.T("mi.remove_record")', details)
        self.assertIn("removeBtn.Click += delegate { HandleRemoveInstanceRecord(agent); };", details)

        handler = extract_method(mi, "private void HandleRemoveInstanceRecord(LocalAgentDescriptor agent)", "private void ShowAddInstanceDirectoryDialog()")
        self.assertIn("agent.IsDefaultInstance", handler)
        self.assertIn('"mi.remove_record_configured_hint"', handler)
        self.assertIn("LocalAgentConfigState.ConfiguredUnverified", handler)
        self.assertIn('"mi.remove_record_confirm"', handler)
        self.assertIn("MessageBoxButton.OKCancel", handler)
        self.assertIn("MessageBoxResult.Cancel", handler)
        self.assertIn("LocalAgentConnector.RemoveInstanceRecord(agent)", handler)
        self.assertIn('"mi.remove_record_ok"', handler)
        self.assertIn('"mi.remove_record_failed"', handler)
        self.assertLess(handler.index("if (confirm != MessageBoxResult.OK) return;"), handler.index("LocalAgentConnector.RemoveInstanceRecord(agent)"))
        for forbidden in ("Directory.Delete", "File.Delete", "DeleteInstanceSecretFile", "DisableAgent", "agent.ConfigPath"):
            self.assertNotIn(forbidden, handler)

        remove_backend = extract_method(profiles, "internal static bool RemoveInstanceRecord(string kindSlug, string fingerprint)", "private const string SafeModeIn1HttpError")
        self.assertIn('Path.Combine(dir, fingerprint + ".json")', remove_backend)
        self.assertIn("File.Delete(file)", remove_backend)
        self.assertNotIn("Directory.Delete", remove_backend)

        manual = extract_method(profiles, "internal static LocalAgentDescriptor RegisterManualInstance(", "internal static bool RemoveInstanceRecord(LocalAgentDescriptor desc)")
        self.assertIn("HasInstanceMarker(spec, isolationRoot)", manual)
        self.assertIn('throw new InvalidDataException(I18n.T("mi.manual_no_marker"))', manual)
        self.assertLess(manual.index("HasInstanceMarker(spec, isolationRoot)"), manual.index("SaveInstanceProfile("))

    def test_08_ag_serialize_node_transport_summary_contract(self):
        server = read_cs("src/open_computeruse/server.py")
        interop = read_cs("src/open_computeruse/interop.py")
        self.assertIn('instance_identity.instance_stdio_scope("antigravity", profile)', server)
        ser = extract_method(interop, "def _serialize_node(", "def _serialize_message(")
        self.assertIn('parsed_scope[0] == "antigravity"', ser)
        self.assertIn('scope_out = "antigravity"', ser)
        self.assertIn('transport_kind = "stdio"', ser)

    def test_09_round2_optimization_source_contracts(self):
        mi = read_cs("desktop/CollaborationView.MultiInterface.cs")
        registry = read_cs("desktop/LocalAgentConnector.Registry.cs")
        connector = read_cs("desktop/LocalAgentConnector.cs")
        profiles = read_cs("desktop/LocalAgentConnector.Profiles.cs")

        # Opt-1: TypeBadge must accept backend underscore client_type variants.
        for variant in ('case "trae_cn":', 'case "qoder_cn":', 'case "kimi_code":', 'case "roo_code":'):
            self.assertIn(variant, mi)

        # Opt-2: SingleDefaultOnly (Dsh) keeps only the default-root candidate, no unbound.
        self.assertIn("if (spec.InstanceMode == MultiInstanceMode.SingleDefaultOnly)", registry)
        self.assertIn("ordered.RemoveAll", registry)

        # Opt-5: default Claude instance must not override CLAUDE_CONFIG_DIR.
        claude_env = extract_method(connector, "private static IDictionary<string, string> ClaudeCliEnvironment(", "internal static void RemoveInheritedCredentials(")
        self.assertIn("if (desc.IsDefaultInstance) return null;", claude_env)

        # Opt-6: clear-subset button disabled until a real local scope is selected.
        self.assertIn("private void RefreshClearSubsetButton()", mi)
        self.assertIn("clearBtn.IsEnabled = enabled;", mi)
        self.assertIn('"mi.clear_subset_need_selection"', mi)

        # Opt-7: removing a record cleans its private secret file (backend, not the UI handler).
        remove_backend = extract_method(profiles, "internal static bool RemoveInstanceRecord(string kindSlug, string fingerprint)", "private const string SafeModeIn1HttpError")
        self.assertIn("DeleteInstanceSecretFile(kindSlug, fingerprint)", remove_backend)

        # Opt-8: secret failure reason is per-thread (no cross-thread clobber).
        self.assertIn("[ThreadStatic]", profiles)
        self.assertIn("private static string lastSecretFailure;", profiles)


def test_wpf_desktop_builds_cleanly(mi_desktop_exe):
    assert (ROOT / "desktop" / "DesktopApp.MultiInterface.cs").is_file()
    assert (ROOT / "desktop" / "CollaborationView.MultiInterface.cs").is_file()
    assert mi_desktop_exe.is_file() and mi_desktop_exe.name == "opencomputeruse.exe"
    assert mi_desktop_exe.resolve() != (ROOT / "opencomputeruse.exe").resolve()


@unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows WPF required")
def test_runtime_wpf_selection_freeze_filter_and_stale_prune(mi_desktop_exe):
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        cs = folder / "MultiInterfaceUiFixture.cs"
        fixture_exe = folder / "MultiInterfaceUiFixture.exe"
        cs.write_text(RUNTIME_HARNESS, encoding="utf-8")
        wpf = CSC.parent / "WPF"
        comp = subprocess.run(
            [
                str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
                f"/out:{fixture_exe}",
                f"/reference:{wpf / 'WindowsBase.dll'}",
                f"/reference:{wpf / 'PresentationCore.dll'}",
                f"/reference:{wpf / 'PresentationFramework.dll'}",
                "/reference:System.Xaml.dll",
                str(cs),
            ],
            capture_output=True, text=True, errors="replace", timeout=30,
        )
        assert comp.returncode == 0, comp.stdout + comp.stderr
        env = {
            **os.environ,
            "GEMINI_MCP_STATE_DIR": str(folder / "state"),
            "LOCALAPPDATA": str(folder / "local"),
            "OCU_STOP_BROADCAST_FILE": str(folder / "esc-stop-broadcast.json"),
        }
        run = subprocess.run(
            [str(fixture_exe), str(mi_desktop_exe)],
            capture_output=True, text=True, errors="replace", timeout=40, env=env,
        )
        assert run.returncode == 0, run.stdout + "\n" + run.stderr
        assert "PASS MultiInterface UI runtime checks" in run.stdout


if __name__ == "__main__":
    unittest.main()
