"""Pure local auto-selection policy and pre-observation wiring regressions."""
from pathlib import Path
import json
import ast
import re
import os
import subprocess
from fixture_cleanup import RetiringTemporaryDirectory
import pytest

ROOT=Path(__file__).resolve().parents[1]
DESKTOP=ROOT/"desktop"

def test_local_target_policy_fixture():
    framework=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"Microsoft.NET/Framework64/v4.0.30319"
    csc=framework/"csc.exe"
    if os.name!="nt" or not csc.is_file():
        pytest.skip("Windows C# compiler unavailable")
    with RetiringTemporaryDirectory() as tmp:
        exe=Path(tmp)/"auto-target.exe"
        references=[framework/"WPF"/x for x in ("WindowsBase.dll","PresentationCore.dll","PresentationFramework.dll")]
        run=subprocess.run([str(csc),"/nologo","/target:exe","/langversion:5","/codepage:65001",
            f"/out:{exe}",*(f"/reference:{x}" for x in references),f"/reference:{framework/'System.Xaml.dll'}",
            str(DESKTOP/"TargetWindowPicker.cs"),str(DESKTOP/"TargetAutoSelection.cs"),
            str(ROOT/"tests/fixtures/target_auto_choice_fixture.cs")],capture_output=True,text=True,timeout=20)
        assert run.returncode==0,run.stdout+run.stderr
        run=subprocess.run([str(exe)],capture_output=True,text=True,timeout=20)
        assert run.returncode==0,run.stdout+run.stderr
        assert "PASS 240 local target cases" in run.stdout

def test_auto_selection_before_any_observe_and_with_manual_override():
    bar=(DESKTOP/"TextBar.cs").read_text(encoding="utf-8")
    picker=(DESKTOP/"TargetWindowPicker.cs").read_text(encoding="utf-8")
    pick=bar.split("private async Task<long> PickTarget(",1)[1].split("private async Task Poll(",1)[0]
    begin=bar.split("private async void Begin(",1)[1].split("private Task polling;",1)[0]
    run=bar.split("private async Task RunMultiStep(",1)[1].split("private async Task CloseActiveStep()",1)[0]
    assert "allowAutomaticTarget=incoming==null" in begin
    assert begin.index("selectionStartForeground=GetForegroundWindow()")<begin.index("capsule.SetExpanded(false)")
    assert "msg==0x0021&&cancel==null)RememberForegroundForDraft()" in bar
    assert "choice.TrySetResult(true)" in pick and "choice.TrySetResult(false)" in pick
    assert pick.index("Task.WhenAny(choice.Task,Task.Delay")<pick.index("ActivateAutomatic")<pick.index("TargetWindowPicker.Select(this,token)")
    assert "proposed.Same(refreshed,true)" in pick and "token.ThrowIfCancellationRequested()" in pick
    assert "actual!=before&&actual!=selected.Hwnd" in picker and "selected.Same(current,true)" in picker
    assert "return complete?TargetAutoSelection.Choose(" in picker
    assert run.index("await PickTarget(token)")<run.index("TargetWindowPicker.IsCurrent(selectedTarget")<run.index("ApplyCapturePolicy(true)")<run.index('pinnedSession.Call("observe_pinned"')
    assert run.index('observeState != "planning"')<run.index("recentTarget=targetPin")
    for file in (DESKTOP/"locales").glob("*.json"):
        lang=json.loads(file.read_bytes())
        assert "{0}" in lang["bar.auto_target"] and lang["bar.auto_target_change"]

def test_target_secret_context_has_semantic_policy_and_risk_parity():
    # Read the actual Python pattern definitions without importing a backend.
    # Any future scope term must be reflected in C# before the release gate.
    def assigned(file,name):
        tree=ast.parse((ROOT/"src/open_computeruse"/file).read_text(encoding="utf-8"))
        return next(node.value for node in tree.body if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id==name for t in node.targets))
    desktop=(DESKTOP/"TargetAutoSelection.cs").read_text(encoding="utf-8")
    expected=[ast.literal_eval(assigned("semantic_policy.py",name).args[0]) for name in ("_SENSITIVE_CONTEXT","_TRUSTED_PRIVATE_CONTEXT")]
    for name in ("_DELETE_VERB","_REMOVE_DATA","_CLEAR_DATA","_TRASH_ACTIONS_EN","_DELETE_CONTEXT_ZH","_DELETE_LOCALIZED","_SENSITIVE_WEB_ACTION","_SEND_ACTION"):
        expected.append(ast.literal_eval(assigned("risk.py",name).args[0]))
    expected.append("|".join(re.escape(x) for x in ast.literal_eval(assigned("risk.py","_DELETE_WORDS_ZH"))))
    expected.append("^(?:"+"|".join(re.escape(x) for x in sorted(ast.literal_eval(assigned("risk.py","_DELETE_LABELS_ZH"))))+")$")
    for pattern in expected:
        assert '@"'+pattern.replace('"','""')+'"' in desktop
    # Semantic policy speaks in executable filenames, while ProcessName is
    # extensionless. Verify exact stem parity (not merely a few examples).
    expected_processes={name[:-4] for name in ast.literal_eval(assigned("semantic_policy.py","_TRUSTED_PRIVATE_PROCESSES"))}
    block=desktop.split("TrustedPrivateProcesses=new HashSet<string>",1)[1].split("};",1)[0]
    assert set(re.findall(r'"([^"]+)"',block))==expected_processes
    assert "TrustedPrivateProcesses.Contains(process)" in desktop
    assert "IsSensitive(item.Title,true)||IsSensitive(item.ProcessName,true)" in desktop
    assert "IsSensitive(goal)" in desktop
