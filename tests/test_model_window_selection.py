"""Model-driven target window selection: route JSON guardrails, negation veto, wiring and locales."""
import json
import os
from pathlib import Path
import subprocess

import pytest
from fixture_cleanup import RetiringTemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
LOCALES = DESKTOP / "locales"


def _csc():
    framework = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319"
    csc = framework / "csc.exe"
    if os.name != "nt" or not csc.is_file():
        pytest.skip("Windows C# compiler unavailable")
    return csc


def _run_cs(sources, refs, harness, timeout=60):
    csc = _csc()
    framework = csc.parent
    with RetiringTemporaryDirectory() as tmp:
        tmp = Path(tmp)
        code = tmp / "Fixture.cs"
        exe = tmp / "Fixture.exe"
        code.write_text(harness, encoding="utf-8")
        cmd = [
            str(csc), "/nologo", "/target:exe", "/platform:x64", "/langversion:5", "/codepage:65001",
            f"/out:{exe}",
            f"/reference:{framework / 'System.Net.Http.dll'}",
            f"/reference:{framework / 'System.Security.dll'}",
            f"/reference:{framework / 'System.Web.Extensions.dll'}",
            *[f"/reference:{r}" for r in refs],
            str(code), *[str(s) for s in sources],
        ]
        build = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        assert build.returncode == 0, build.stdout + build.stderr
        env = dict(os.environ, GEMINI_MCP_STATE_DIR=str(tmp))
        run = subprocess.run([str(exe)], cwd=str(tmp), env=env, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=timeout)
        assert run.returncode == 0, run.stdout + run.stderr
        return run.stdout


def test_parse_target_route_fixture():
    harness = r'''
using System;
using OpenComputerUseDesktop;
namespace OpenComputerUseDesktop { internal static class I18n { internal static string T(string key) { return key; } internal static string F(string key, params object[] args) { return key; } } internal static class DesktopView { internal static bool TryReadHubEndpoint(out int port, out string bearer) { port=0; bearer=""; return false; } } }

class Fixture
{
    static int rejected = 0;
    static int accepted = 0;

    static void Accept(string raw, int count, string kind, int index)
    {
        var d = TextPlanner.ParseTargetRoute(raw, count);
        if (d == null || d.Kind != kind) throw new Exception("Kind mismatch for: " + raw);
        if (kind == "select" && d.WindowIndex != index) throw new Exception("Index mismatch for: " + raw);
        accepted++;
    }

    static void Reject(string raw, int count)
    {
        bool threw = false;
        try { TextPlanner.ParseTargetRoute(raw, count); }
        catch { threw = true; }
        if (!threw) throw new Exception("Expected rejection for: " + raw);
        rejected++;
    }

    static int Main()
    {
        Accept("{\"action\":\"select\",\"window_index\":2}", 4, "select", 2);
        Accept("{\"action\":\"select\",\"window_index\":\"0\"}", 4, "select", 0);
        Accept("{\"result\":\"{\\\"action\\\":\\\"select\\\",\\\"window_index\\\":3}\"}", 4, "select", 3);
        var c = TextPlanner.ParseTargetRoute("{\"action\":\"clarify\",\"speech\":\"Which folder?\",\"candidate_indices\":[3,1,3]}", 4);
        if (c.Kind != "clarify" || c.Question != "Which folder?" || c.OptionIndices.Count != 2 || c.OptionIndices[0] != 3 || c.OptionIndices[1] != 1)
            throw new Exception("clarify parse mismatch");

        // Out-of-range, negative, fractional, boolean, or non-index values must fail.
        Reject("{\"action\":\"select\",\"window_index\":4}", 4);
        Reject("{\"action\":\"select\",\"window_index\":-1}", 4);
        Reject("{\"action\":\"select\",\"window_index\":1.5}", 4);
        Reject("{\"action\":\"select\",\"window_index\":true}", 4);
        Reject("{\"action\":\"select\",\"window_index\":999999999999999}", 4);
        Reject("{\"action\":\"select\",\"window_index\":1}", 0);

        // Extra action/protocol keys or smuggled fields are never accepted.
        Reject("{\"action\":\"select\",\"window_index\":1,\"mode\":\"step\"}", 4);
        Reject("{\"action\":\"select\",\"window_index\":1,\"candidate\":{\"x\":1}}", 4);
        Reject("{\"action\":\"click\",\"window_index\":1}", 4);
        Reject("{\"action\":\"select\",\"window_index\":1,\"window_index\":2}", 4);

        // Clarify strict key set, non-empty speech, in-range candidate indices.
        Reject("{\"action\":\"clarify\",\"speech\":\"Pick one\",\"mode\":\"answer\"}", 4);
        Reject("{\"action\":\"clarify\",\"speech\":\"   \",\"candidate_indices\":[0,1]}", 4);
        Reject("{\"action\":\"clarify\",\"speech\":\"Pick\",\"candidate_indices\":[0,9]}", 4);
        Reject("{\"action\":\"clarify\",\"speech\":\"Pick\",\"candidate_indices\":\"0,1\"}", 4);

        // Oversized payloads rejected before deserialization.
        Reject("{\"action\":\"select\",\"window_index\":0,\"pad\":\"" + new string('a', 20000) + "\"}", 4);

        Console.WriteLine("ROUTE_FIXTURE_OK accepted=" + accepted + " rejected=" + rejected);
        return 0;
    }
}
'''
    sources = [
        DESKTOP / name for name in (
            "AppPaths.cs", "TextPlanner.cs", "AcpAgentClient.cs",
            "CandidateUnicode.cs", "DshHostClient.cs",
        )
    ]
    out = _run_cs(sources, [], harness)
    assert "ROUTE_FIXTURE_OK" in out
    assert "rejected=15" in out


def test_negated_target_fixture():
    harness = r'''
using System;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop
{
    internal static class I18n { internal static string T(string key) { return key; } internal static string F(string key, params object[] args) { return key; } }
    internal static class CapsuleText
    {
        internal static string Safe(string value, int max = 2000, bool trustedApproval = false)
        { return value.Contains("@") ? "redacted" : value; }
    }
}

class NegFixture
{
    static void Expect(bool expected, string goal, TargetWindowChoice item)
    {
        bool actual = TargetAutoSelection.IsNegatedTarget(goal, item);
        if (actual != expected) throw new Exception("IsNegatedTarget mismatch: goal=" + goal + " got=" + actual);
    }
    static int Main()
    {
        var np = new TargetWindowChoice { ProcessName = "notepad", Title = "notes.txt - Notepad" };
        var alpha = new TargetWindowChoice { ProcessName = "explorer", Title = "ocu-multi-alpha - 文件资源管理器" };
        Expect(true, "去窗口里看文件，不要用 notepad", np);
        Expect(true, "查看文件，别用 notepad 窗口", np);
        Expect(true, "do not use notepad, check files", np);
        Expect(true, "avoid notepad when reading files", np);
        Expect(true, "anything", null);
        Expect(false, "去 Notepad 窗口看看红烧肉要几分钟", np);
        Expect(false, "看看 ocu-multi-alpha 里有什么文件，不要用别的", alpha);
        Console.WriteLine("NEGATION_FIXTURE_OK");
        return 0;
    }
}
'''
    framework = _csc().parent
    refs = [framework / "WPF" / x for x in ("WindowsBase.dll", "PresentationCore.dll", "PresentationFramework.dll")] + [framework / "System.Xaml.dll"]
    sources = [DESKTOP / "TargetWindowPicker.cs", DESKTOP / "TargetAutoSelection.cs"]
    out = _run_cs(sources, refs, harness)
    assert "NEGATION_FIXTURE_OK" in out


def test_model_pick_wiring_and_locales():
    bar = (DESKTOP / "TextBar.cs").read_text(encoding="utf-8-sig")
    pick = bar.split("private async Task<long> PickTarget(", 1)[1].split("private async Task Poll(", 1)[0]
    # Local high-confidence choice stays first; model-assisted selection runs only when local returns null.
    assert pick.index("ActivateAutomatic(proposed") < pick.index("TryModelPickTarget(token)") < pick.index("TargetWindowPicker.Select(")
    else_block = pick.split("if(proposed!=null)", 1)[1]
    assert "TryModelPickTarget(token)" in else_block

    # The model-selection helper itself must never open the modal window list.
    s1 = bar.index("private async Task<long> ActivateModelChosenWithUi(")
    s2 = bar.index("private async void Begin(", s1)
    model_pick = bar[s1:s2]
    assert "TargetWindowPicker.Select(" not in model_pick
    assert "IsNegatedTarget" in model_pick
    assert "IsAutomatic" in model_pick  # sensitive targets go through explicit confirmation instead of silent activation

    planner = (DESKTOP / "TextPlanner.cs").read_text(encoding="utf-8-sig")
    assert "ChooseTargetWindow(" in planner

    required = {
        "bar.model_pick_thinking",
        "bar.model_pick_confirm_switch",
        "bar.model_pick_sensitive_confirm",
        "bar.model_pick_confirm_btn",
    }
    key_sets = []
    placeholder_owner = {}
    for path in sorted(LOCALES.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        assert required.issubset(data.keys()), f"missing keys in {path.name}"
        for k in required:
            val = data[k]
            assert isinstance(val, str) and val.strip(), f"empty {k} in {path.name}"
            assert not any(w in val for w in ("我们", "咱们")), f"forbidden wording in {path.name}:{k}"
        for k in ("bar.model_pick_confirm_switch", "bar.model_pick_sensitive_confirm"):
            assert "{0}" in data[k], f"missing placeholder {k} in {path.name}"
        key_sets.append(set(data.keys()))
    assert len(key_sets) == 9
    for ks in key_sets[1:]:
        assert ks == key_sets[0], "locale key sets diverged"
