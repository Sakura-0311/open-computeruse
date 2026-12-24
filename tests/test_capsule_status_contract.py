"""Offline source/locale contract; real WPF rendering is covered by the Windows fixture."""
from pathlib import Path
import json
import re

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
SURFACE = (DESKTOP / "CapsuleSurface.cs").read_text(encoding="utf-8")
BAR = (DESKTOP / "TextBar.cs").read_text(encoding="utf-8")
LOCALES = {"de-DE", "en-US", "fr-FR", "it-IT", "ja-JP", "ko-KR", "ru-RU", "zh-CN", "zh-TW"}


def test_capsule_phase_and_locale_matrix():
    phase_code = SURFACE.split("internal void SetPhase(", 1)[1].split("Phase.Text=", 1)[0]
    mapping = {}
    for alternatives, label in re.findall(r'if\((phase==.*?)\)\s*\{key="(\w+)";', phase_code):
        for phase in re.findall(r'phase=="(\w+)"', alternatives):
            assert phase not in mapping
            mapping[phase] = label
    assert 'string key="unknown"' in phase_code  # unexpected states are not Ready
    expected = {
        "idle": "idle", "unknown": "unknown", "stopped": "stopped",
        "rejected": "rejected", "unpaired": "unpaired", "configure": "configure",
        "transcribing": "transcribing", "listening": "listening", "done": "complete",
        "answered": "complete", "waiting": "waiting", "planning": "executing",
        "paused": "paused", "offline": "offline", "unexpected": "unknown",
    }
    assert {phase: mapping.get(phase, "unknown") for phase in expected} == expected
    for locale in LOCALES:
        bundle = json.loads((DESKTOP / "locales" / f"{locale}.json").read_bytes())
        labels = {key: bundle["capsule." + key] for key in set(expected.values())}
        assert all(isinstance(label, str) and label.strip() for label in labels.values())
        assert len(set(labels.values())) == len(labels)
        assert bundle["capsule.stop_unconfirmed"].strip()


def test_stop_control_uses_live_state_and_pinned_session_only():
    assert "Pause.IsEnabled=canPause; Stop.IsEnabled=canStop;" in SURFACE
    pause = BAR.split("private bool CanPauseTask()", 1)[1].split("private bool CanStopWork()", 1)[0]
    assert "cancel!=null" in pause and "!cancel.IsCancellationRequested" in pause and "stopping==null" in pause
    stop = BAR.split("private bool CanStopWork()", 1)[1].split("private void RefreshCapsuleControls()", 1)[0]
    assert "retirement.CanUpgrade && !closing && !stopRequired" in stop
    assert "voiceOperation!=null" in stop
    assert "if(unconfirmedStop!=null)return !stopRetryInFlight;" in stop
    retry = BAR.split("private async Task StopFromUi()", 1)[1].split("private async Task Dismiss()", 1)[0]
    assert 'unconfirmedStop.Call("stop",CancellationToken.None)' in retry
    assert 'SidekickStopReceipt.Valid(ack,false)' in retry
    assert "new TextPlanner" not in retry and '.Call("execute"' not in retry
    assert retry.index("unconfirmedStop=null;") > retry.index("throw new InvalidDataException();")
    finish = BAR.split("private async Task Finish(", 1)[1]
    assert 'catch { MarkStopUnconfirmed(session); }' in finish
    assert finish.index('SidekickStopReceipt.Valid(ack,') < finish.index('session = null;')
    assert 'ReferenceEquals(session,unconfirmedStop)' in finish
    assert 'unconfirmedStop = original;' in BAR
    assert 'if (ack.ContainsKey("unknown") && (bool)ack["unknown"]) lastState="unknown";' in finish
    assert 'else if(phase=="unknown")text=T("unknown");' in BAR


def test_dsh_exact_version_scope_is_consistent():
    manifest = json.loads((ROOT / "dsh_host/package.json").read_bytes())
    versions = manifest["engines"]["dsh"].split(" || ")
    assert versions == ["0.1.7-alpha.1", "0.3.0-rc.3"]
    docs = (ROOT / "docs/dsh-host-companion.md").read_text(encoding="utf-8")
    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    for version in versions:
        assert f"`{version}`" in docs
        assert version in release
    assert "actual alpha.1 Host loading and full Sidekick task integration and voice on either version remain unverified" in docs
    assert "a real authenticated arithmetic reply (42) was verified on 0.3.0-rc.3 only" in docs
    assert "one live authenticated arithmetic reply (42); full task integration and voice remain unverified for both" in release
    assert "full Sidekick task integration, voice, and actual alpha.1 Host loading remain unverified" in release


def test_expand_accessibility_label_tracks_state_and_tooltip():
    action = SURFACE.split("private static Button ActionButton(", 1)[1].split("internal CapsuleSurface()", 1)[0]
    toggle = SURFACE.split("internal void SetExpanded(", 1)[1].split("private void UpdateExpandButton(", 1)[0]
    label = SURFACE.split("private void UpdateExpandButton(", 1)[1].split("internal void SetPhase(", 1)[0]
    reset = SURFACE.split("internal void ClearSensitive()", 1)[1].split("internal sealed class CapsuleSubtitle", 1)[0]
    assert "Focusable=false" in action
    assert 'AutomationProperties.SetName(b, I18n.T("capsule."+key))' in action
    assert "if(!CanRender()){ClearSensitive();return;}" in toggle
    assert toggle.index("expanded=value") < toggle.index("UpdateExpandButton(value)") < toggle.index("ExpandedChanged(value)")
    assert 'string label=I18n.T(value?"capsule.collapse":"capsule.expand");' in label
    assert "Expand.ToolTip=label;" in label
    assert "AutomationProperties.SetName(Expand,label);" in label
    assert "expanded=false;Body.Visibility=Visibility.Collapsed;UpdateExpandButton(false);" in reset
    assert "Expand.IsEnabled=false;" in reset
    for locale in LOCALES:
        bundle = json.loads((DESKTOP / "locales" / f"{locale}.json").read_bytes())
        expand, collapse = (bundle["capsule." + action] for action in ("expand", "collapse"))
        assert expand.strip() and collapse.strip() and expand != collapse


def test_stop_retirement_and_locale_contract():
    close = BAR.split("private async Task CloseActiveStep()", 1)[1].split("private static string FormatStepEvidence", 1)[0]
    assert close.index("stepPollCancel.Cancel()") < close.index('retirement.Wait(() => true, observeAdmission.Retire)')
    assert close.index("SidekickStopReceipt.Valid(ack,false)") < close.index("session = null;")
    assert "MarkStopUnconfirmed(activeSession)" in close
    assert "throw new OperationCanceledException()" in close
    force = BAR.split("internal async Task<bool> ForceStopAllAndClose()", 1)[1].split("private void HideInlineApproval", 1)[0]
    assert "await completion.Task" in force and "await StopFromUi()" in force
    assert "forceClosing" not in BAR
    app = (DESKTOP / "DesktopApp.cs").read_text(encoding="utf-8")
    retire = app.split("private async Task<bool> StopSidekickAsync()", 1)[1].split("private void ShowSubtitlePreview", 1)[0]
    assert "bar.ForceStopAllAndClose()" in retire and "textBar = null" not in retire
    assert "bool retired = false;" in app and "if (retired) window.Dispatcher.BeginInvoke(new Action(window.Close));" in app
    assert "if (textBar != null)" in app.split("private async void OnClosing",1)[1]
    assert "StopUnconfirmed" in app and "capsule.stop_unconfirmed" in app
    keys = {"bar."+k for k in ("qa_unavailable","takeover_paused","guide_stale","zoom_search","resume_observe","initial_observe","target_control","zoom_found","zoom_missing_named","zoom_missing","zoom_no_click","step_needs_review","step_completed","locate_failed","evidence_image_changed","evidence_no_change","evidence_title","evidence_focus","evidence_added","evidence_removed","step_limit","evidence_steps","evidence_completion","user_choice")}
    base = json.loads((DESKTOP / "locales/en-US.json").read_bytes())
    for locale in LOCALES:
        data = json.loads((DESKTOP / "locales" / f"{locale}.json").read_bytes())
        for key in keys:
            assert data[key].strip()
            assert re.findall(r"\{\d+\}", data[key]) == re.findall(r"\{\d+\}", base[key])
        assert set(data)==set(base)
    assert 'FormatStepEvidence(ev,changed)' in BAR
    assert 'Convert.ToString(ev["summary"])' not in BAR


def test_stop_receipt_csharp_fixture_on_windows():
    import os
    import subprocess
    import tempfile
    import pytest
    csc = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if os.name != "nt" or not csc.is_file():
        pytest.skip("Requires Windows C# compiler; the same pure fixture can run with local .NET on Linux")
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp)/"stop.exe"
        result = subprocess.run([str(csc),"/nologo","/target:exe","/langversion:5",f"/out:{exe}",
                                 str(DESKTOP/"SidekickStopReceipt.cs"),str(ROOT/"tests/fixtures/sidekick_stop_receipt_fixture.cs")],
                                capture_output=True,text=True)
        assert result.returncode==0,result.stdout+result.stderr
        result = subprocess.run([str(exe)],capture_output=True,text=True)
        assert result.returncode==0,result.stdout+result.stderr
        assert "PASS 23" in result.stdout


def test_mid_task_voice_draft_waits_for_fresh_observation_and_is_only_consumed_on_success():
    def block(start, end):
        return BAR.split(start, 1)[1].split(end, 1)[0]

    enter = block("private async void HandleEnterInput()", "private string QuestionBlockReason()")
    assert "cancel != null || voiceQuestionPending" in enter
    assert "AnswerMidTaskQuestion(text)" in enter
    assert "instruction.Clear()" not in enter.split("AnswerMidTaskQuestion(text)", 1)[0].split("if (cancel != null || voiceQuestionPending)", 1)[1]
    admission = block("private string QuestionBlockReason()", "private void RefreshQuestionDraft()")
    assert 'saved.IsAgent) return "voice_question_local_agent"' in admission
    assert "cancel == null || cancel.IsCancellationRequested" in admission
    assert 'IsSameQuestionTask(voiceQuestionTask, currentTaskIdentity)' in admission
    assert 'voiceQuestionTask=intent.QuestionTask;' in BAR
    begin = block("private async void Begin(bool resuming)", "private Task polling;")
    assert begin.index("if (!resuming)") < begin.index("currentTaskIdentity = new object();")
    finish = BAR.split("private async Task Finish(", 1)[1]
    assert finish.index("if (!taskPaused)") < finish.index("currentTaskIdentity = null;")
    qa_error = block("catch (PlannerConnectionException ex)\n            {\n                if (!token.IsCancellationRequested && displayGeneration", "private string StepBadge()")
    assert "FinishStream(qaGeneration, error)" in qa_error
    assert "CancelStream(qaGeneration)" in qa_error
    assert "!ReferenceEquals(session, questionObservedSession)" in admission
    qa = block("private async void AnswerMidTaskQuestion(", "private string StepBadge()")
    assert qa.index("if (blocked != null)") < qa.index('peekClient.Call("peek"') < qa.index("TextPlanner.AnswerStream")
    assert qa.index('(string)reply["state"] != "peeked"') < qa.index("TextPlanner.AnswerStream")
    assert qa.index("String.IsNullOrWhiteSpace(full)") < qa.index("if (questionDraftRevision == submittedRevision) ClearQuestionDraft();")
    assert qa.count("ClearQuestionDraft()") == 1
    assert "voiceQuestionSubmit.IsEnabled = reason == null" in BAR
    assert "if (!resuming && voiceQuestionPending)" in BAR
    observe = block("var snapshot = await admission.Observation;", "PlanTurnResult turn;")
    assert observe.index('observeState != "planning"') < observe.index("questionObservedSession =")
    close = block("private async Task CloseActiveStep()", "private static string FormatStepEvidence")
    assert close.index("questionObservedSession = null") < close.index("await")
    assert "if(voiceQuestionPending){voiceQuestionPending=false" not in BAR.split("private async Task Finish(", 1)[1]
    for locale in LOCALES:
        bundle = json.loads((DESKTOP / "locales" / f"{locale}.json").read_bytes())
        for key in ("voice_question_needs_observation", "voice_question_local_agent", "voice_question_task_ended", "voice_discard_question"):
            assert bundle["bar." + key].strip()


def test_capture_cancellation_does_not_discard_an_existing_question():
    def block(start, end):
        return BAR.split(start, 1)[1].split(end, 1)[0]

    cancel_capture = block("private void CancelVoiceCapture()", "private void ClearClarify()")
    assert "voiceEpoch++" in cancel_capture and "operation.Cancel()" in cancel_capture
    assert "voicePress.Cancel()" in cancel_capture and "recorder.StopAndBuildWav()" in cancel_capture
    for draft_state in ("voiceQuestionPending", "ClearQuestionDraft", "instruction.Clear", "voiceQuestionTask"):
        assert draft_state not in cancel_capture
    push_to_talk = block("private void BindPushToTalk(", "private static string VoiceFailure(")
    # Early release, loss of mouse capture, failed readiness/open, and empty read all cancel only the new capture.
    assert push_to_talk.count("CancelVoiceCapture()") >= 5
    assert "ClearQuestionDraft" not in push_to_talk
    reset = block("private void ResetPausedTask(", "private async void HandleEnterInput()")
    interrupt = block("private void Interrupt(", "private async Task<long> PickTarget(")
    assert "voiceQuestionPending && !keepQuestionDraft) ClearQuestionDraft()" in reset
    assert 'voiceQuestionPending && !keepQuestionDraft && op != "pause") ClearQuestionDraft()' in interrupt
    stop = block("private async Task StopFromUi()", "private async Task Dismiss()")
    closing = block("internal async Task<bool> ForceStopAllAndClose()", "private void HideInlineApproval()")
    assert "ClearQuestionDraft()" in stop and "ClearQuestionDraft()" in closing
    assert "voiceQuestionDiscard.Click += delegate { ClearQuestionDraft(); };" in BAR


def test_local_agent_inbox_cannot_replace_pending_question_even_if_its_text_was_cleared():
    gate = BAR.split("private bool CanDisplayIncomingRequest()", 1)[1].split("private async void CheckInbox()", 1)[0]
    assert "incoming == null && !voiceQuestionPending && instruction.Text.Length == 0" in gate
    poll = BAR.split("private async void CheckInbox()", 1)[1].split("private async Task StopFromUi()", 1)[0]
    read = poll.index('await client.Call("inbox"')
    commit = poll.index('incoming = (string)reply["instruction"]')
    assert poll.index("if (checking || !CanDisplayIncomingRequest()) return;") < read
    assert read < poll.index("if (!CanDisplayIncomingRequest()") < commit
    assert '"decline"' not in poll and "Begin(" not in poll


def source_block(start, end):
    return BAR.split(start, 1)[1].split(end, 1)[0]


def test_voice_hotkey_registers_with_windows_no_repeat_without_persisting_flag():
    bind = source_block("private void RegisterVoiceHotkey()", "private void UnregisterVoiceHotkey()")
    assert "VoiceHotkeyHelper.IsAllowed(mods, vk)" in bind
    assert "RegisterHotKey(hwnd, VoiceHotkeyId, mods | VoiceHotkeyHelper.MOD_NOREPEAT, vk)" in bind
    voice = (ROOT / "desktop" / "VoiceInput.cs").read_text(encoding="utf-8")
    assert "MOD_NOREPEAT = 0x4000" in voice
    assert voice.count("MOD_NOREPEAT") == 1


def test_stop_phrase_reuses_stop_path_and_decline_keeps_draft_on_transport_failure():
    typed = source_block("private async void HandleEnterInput()", "private string QuestionBlockReason()")
    phrase = typed.split("SubtitleSanitizer.IsStopPhrase(text)", 1)[1].split("if (cancel != null || voiceQuestionPending)", 1)[0]
    assert "await StopFromUi();" in phrase and "return;" in phrase and "Begin(" not in phrase
    stop = source_block("private async Task StopFromUi()", "private async Task Dismiss()")
    assert "else if(incoming!=null)await Dismiss();" in stop
    decline = source_block("private async Task Dismiss()", "private IntPtr WndProc(")
    assert '{ "code", code }, { "request_id", requestId }' in decline
    assert decline.index('result == "declined"') < decline.index('SetStatus("stopped")')
    assert "instruction.Clear()" not in decline
    assert "DiscardIncomingRequest" not in decline.split("} catch", 1)[1]
    recover = source_block("private void ShowDeclineFailure(", "private IntPtr WndProc(")
    assert "incomingRequestId != requestId || incomingPairingCode != code" in recover
    assert "!voiceQuestionPending && questionDraftRevision == draftRevision && instruction.Text.Length == 0" in recover
    assert "instruction.Text = incoming;" in recover
    discard = source_block("private void DiscardIncomingRequest()", "private void RefreshPlannerWhenIdle()")
    assert "incomingDraftRevision == questionDraftRevision" in discard
    run = source_block("private async Task RunMultiStep(", "private async Task CloseActiveStep(")
    assert 'iteration == 0 && presentedRequestId != null' in run
    assert 'fields["request_id"] = presentedRequestId' in run
