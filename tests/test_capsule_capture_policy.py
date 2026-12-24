"""Capture-visible idle and target selection with independently protected task lifetime."""
from pathlib import Path
import json
import os
import subprocess
import tempfile
import pytest

ROOT=Path(__file__).resolve().parents[1]
D=ROOT/"desktop"
BAR=(D/"TextBar.cs").read_text(encoding="utf-8")
SURFACE=(D/"CapsuleSurface.cs").read_text(encoding="utf-8")

def block(a,b): return BAR.split(a,1)[1].split(b,1)[0]

def test_native_policy_state_machine():
    csc=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if os.name!="nt" or not csc.is_file(): pytest.skip("requires Windows C# compiler")
    with tempfile.TemporaryDirectory() as tmp:
        exe=Path(tmp)/"policy.exe"
        proc=subprocess.run([str(csc),"/nologo","/target:exe","/langversion:5",f"/out:{exe}",str(D/"CapsuleCapturePolicy.cs"),str(ROOT/"tests/fixtures/capsule_capture_policy_fixture.cs")],capture_output=True,text=True)
        assert proc.returncode==0,proc.stdout+proc.stderr
        result=subprocess.run([str(exe)],capture_output=True,text=True)
        assert result.returncode==0,result.stdout+result.stderr
        assert "PASS 20" in result.stdout

def test_policy_transitions_follow_actual_observation_and_retirement():
    assert "if (!ApplyCapturePolicy(false)) return;" in BAR
    run=block("private async Task RunMultiStep(","private async Task CloseActiveStep()")
    assert run.index("await PickTarget(token)") < run.index("ApplyCapturePolicy(true)") < run.index('pinnedSession.Call("observe_pinned"')
    finish=BAR.split("private async Task Finish(",1)[1]
    assert finish.index("SidekickStopReceipt.Valid(ack,") < finish.index("RestoreOrdinaryCapture()")
    retry=block("private async Task StopFromUi()","private async Task Dismiss()")
    assert retry.index("SidekickStopReceipt.Valid(ack,false)") < retry.index("unconfirmedStop=null;") < retry.index("RestoreOrdinaryCapture()")
    restore=block("private bool RestoreOrdinaryCapture()","private void FailCapture(")
    for check in ("cancel!=null","session!=null","unconfirmedStop!=null","config.Visibility==Visibility.Visible"):
        assert check in restore
    assert restore.index("if(visible)Hide()") < restore.index("HideInlineApproval()") < restore.index("RetirePrivateCaption()")
    assert restore.index("RetirePrivateCaption()") < restore.index("Show()") < restore.index("ProtectedRenderBarrier.Wait(this)") < restore.index("ApplyCapturePolicy(false)")
    assert "else if(everDisplayed)return false" in restore
    assert "captureRestoreAttempts<2" in restore and 'T("capture_restore_protected")' in restore
    assert "captureRestoreRetry.Stop()" in BAR and "captureRestoreRetry.Tick" in BAR
    barrier=(D/"ProtectedRenderBarrier.cs").read_text(encoding="utf-8")
    assert "CompositionTarget.Rendering+=render" in barrier and "DispatcherPriority.ContextIdle" in barrier
    assert "rendered && !timedOut && window.IsVisible && DwmFlush()==0" in barrier
    # Do not relax backend real-HWND capture exclusion or formal approval/Guide.
    guard=(ROOT/"src/open_computeruse/foreground_guard.py").read_text(encoding="utf-8")
    assert "affinity.value != 0x11" in guard
    assert "WDA_EXCLUDEFROMCAPTURE" in (D/"GuideOverlay.cs").read_text(encoding="utf-8")
    assert "WDA_EXCLUDEFROMCAPTURE" in (D/"OAuthConsentWindow.cs").read_text(encoding="utf-8")

def test_private_prompt_never_retained_in_idle_capture():
    config=block("private void Configure()","private void SetStatus(")
    assert config.index("ApplyCapturePolicy(true)") < config.index("config.Visibility = Visibility.Visible")
    main=block("private void ShowMain()","private void DiscardIncomingRequest()")
    assert main.index("voiceCloudKey.Clear()") < main.index("config.Visibility = Visibility.Collapsed") < main.index("RestoreOrdinaryCapture()")
    assert "Display(text,true,true,true,true)" in SURFACE and "Display(text,persistent,true,false,true)" in SURFACE
    assert "surface.SetCaption(clean,complete,!sensitive)" in SURFACE and "if(!sensitive&&complete" in SURFACE
    assert "if(remember&&complete" in SURFACE
    assert "RetirePrivateCaption(){generation++;streamOwner=null;" in SURFACE
    low_guide=block("private async Task MaybePreviewGuideBriefly(","private async Task<string>")
    assert "ShowPrivateMessage(summary, StepBadge(), false)" in low_guide

def test_pick_is_explicit_visible_and_no_observe_on_timeout():
    assert 'if(phase=="pick") capsule.SetCaption(T("pick_caption"),false)' in BAR
    assert 'phase=="pick"){key="pick"' in SURFACE
    pick=block("private async Task<long> PickTarget(","private async Task Poll(")
    assert pick.index("subtitle.CancelPending()") < pick.index('SetStatus("pick")') < pick.index("await TargetWindowPicker.Select(this,token)")
    assert "GetForegroundWindow" not in pick and "capsule.ClearCaption()" in pick
    picker=(D/"TargetWindowPicker.cs").read_text(encoding="utf-8")
    assert picker.index("confirm.Click+=delegate") < picker.index("selected=choice") < picker.index("dialog.DialogResult=true")
    assert picker.index("confirmed=dialog.ShowDialog()==true") < picker.index("if(!confirmed || selected==null)") < picker.index("return await ActivateConfirmed(selected,true")
    assert "clock.ElapsedMilliseconds>=WindowSelectionMilliseconds" in picker and "clock.ElapsedMilliseconds<deadline" in picker
    assert "WindowSelectionMilliseconds=15000" in picker and "clock.ElapsedMilliseconds<activateDeadline" in picker
    assert "Pid==other.Pid" in picker and "Started==other.Started" in picker and "ThreadId==other.ThreadId" in picker and "ClassName==other.ClassName" in picker
    assert "pid==self" in picker and "GetAncestor(hwnd,2)!=hwnd" in picker
    run=block("private async Task RunMultiStep(","private async Task CloseActiveStep()")
    assert run.index("await PickTarget(token)") < run.index("TargetWindowPicker.IsCurrent(selectedTarget") < run.index('pinnedSession.Call("observe_pinned"')
    assert "TargetWindowPicker.Resume(selectedTarget,token)" in run
    assert "RejectUnsentSelection(resuming,incomingSubmission,ex.MessageKey)" in run
    reject=block("private void RejectUnsentSelection(","private async Task RunMultiStep(")
    assert "pickTimedOut=true;" in reject and "customResultText=T(reason)" in reject
    begin=block("private async void Begin(","private Task polling;")
    for text in ("questionDraftRevision==clearedDraftRevision","String.IsNullOrEmpty(instruction.Text)","!voiceQuestionPending","presentedRequestId==null","instruction.Text=entered"):
        assert text in begin
    assert "RecordPreSendSelectionTimeout()" in reject
    assert 'instruction.KeyDown += delegate' in BAR and 'args.Key == Key.Enter' in BAR and 'start.Click += delegate' in BAR
    assert 'Begin(false)' in block("private async void HandleEnterInput()","private string QuestionBlockReason()")
    for file in (D/"locales").glob("*.json"):
        lang=json.loads(file.read_bytes())
        for key in ("bar.pick_caption","bar.pick_timeout","bar.subtitle_enable","bar.excluded","capsule.pick","bar.pick_dialog","bar.pick_dialog_hint","bar.pick_refresh","bar.pick_confirm","bar.pick_cancel","bar.pick_cancelled","bar.pick_stale"):
            assert lang[key].strip(),(file,key)
