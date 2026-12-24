"""Synthetic foreground provider protocol; never accesses real UI or services."""
import contextlib
import subprocess
import sys
from unittest.mock import Mock, patch

import pytest

from open_computeruse import background_worker as worker
from open_computeruse import background_uia as uia


def _provider(output, *, wait=False, ready=True, slow_prepare=False):
    program = (
        "import sys,time; sys.stdin.buffer.readline(); "
        + ("time.sleep(6); " if slow_prepare else "")
        + ("sys.stdout.buffer.write(b'READY\\n'); sys.stdout.buffer.flush(); "
           "assert sys.stdin.buffer.readline() == b'COMMIT\\n'; " if ready else "")
        + ("time.sleep(6); " if wait else "")
        + f"sys.stdout.buffer.write({output!r}); sys.stdout.buffer.flush()"
    )
    process = subprocess.Popen([sys.executable, "-B", "-c", program],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    job = Mock()
    job.terminate.side_effect = process.kill
    def exited(_):
        process.wait(timeout=2)
        return True
    job.wait_for_exit.side_effect = exited
    return process, job


def _run(output, commit, *, cancelled=None, wait=False, ready=True, slow_prepare=False):
    process, job = _provider(output, wait=wait, ready=ready, slow_prepare=slow_prepare)
    try:
        with patch.object(worker, "start_python_worker", return_value=process), patch.object(worker, "WorkerJob", return_value=job):
            return worker.request_background("foreground_click", {}, cancelled, commit=commit)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=2)


def test_foreground_protocol_one_commit_and_success():
    calls = []
    def gate(send):
        calls.append(1)
        send()
    assert _run(b'{"result":{"delivered":true}}', gate) == {"delivered":True}
    assert calls == [1]


def test_foreground_requires_gate_before_start():
    with patch.object(worker, "start_python_worker") as start, pytest.raises(worker.BackgroundError) as caught:
        worker.request_background("foreground_click", {})
    assert caught.value.code == "background_request"
    start.assert_not_called()


def test_foreground_denied_before_commit_is_not_unknown():
    def gate(_):
        raise worker.BackgroundError("user_takeover", "The user took over.")
    with pytest.raises(worker.BackgroundError) as caught:
        _run(b'{"result":{"delivered":true}}', gate)
    assert caught.value.code == "user_takeover"


def test_foreground_cancel_after_commit_is_unknown():
    committed = False
    def gate(send):
        nonlocal committed
        send()
        committed = True
    with pytest.raises(worker.BackgroundError) as caught:
        _run(b'{"result":{"delivered":true}}', gate, cancelled=lambda: committed, wait=True)
    assert caught.value.code == "action_outcome_unknown"


def test_foreground_duplicate_commit_is_unknown():
    def gate(send):
        send()
        send()
    with pytest.raises(worker.BackgroundError) as caught:
        _run(b'{"result":{"delivered":true}}', gate)
    assert caught.value.code == "action_outcome_unknown"


@pytest.mark.parametrize("output", [b'{"error":{"code":"uia_unavailable","message":"cleanup failed"}}', b"bad", b"", b'{"result":{"delivered":false}}'])
def test_foreground_postcommit_inconclusive_response_is_unknown(output):
    with pytest.raises(worker.BackgroundError) as caught:
        _run(output, lambda send: send())
    assert caught.value.code == "action_outcome_unknown"


def test_foreground_worker_has_no_commit_before_ready():
    gate = Mock()
    with pytest.raises(worker.BackgroundError) as caught:
        _run(b'{"result":{"delivered":true}}', gate, ready=False)
    assert caught.value.code == "background_response"
    gate.assert_not_called()


def test_foreground_com_cleanup_after_delivery_is_unknown():
    deliveries = []
    root = Mock(CurrentNativeWindowHandle=1, CurrentProcessId=2, CurrentIsPassword=False)
    automation = Mock()
    automation.ElementFromHandle.return_value = root
    @contextlib.contextmanager
    def fixture_automation(**_):
        yield automation
        raise OSError("cleanup failed after delivery")
    def invoke(*_, authorize, **kwargs):
        authorize()
        deliveries.append(True)
        return {"delivered": True}
    window = {"hwnd":1, "pid":2}
    with patch.object(uia, "_window", return_value=window), patch.object(uia, "uia_target_code", return_value=None), patch.object(uia, "_automation", fixture_automation), patch.object(uia, "_foreground_control", invoke), patch.dict(sys.modules, {"comtypes.gen": Mock(UIAutomationClient=Mock())}):
        with pytest.raises(uia.WindowsObservationError) as caught:
            uia.dispatch("foreground_click", {"runtime_id":[1], "window":window}, authorize=lambda: None)
    assert deliveries == [True]
    assert caught.value.code == "action_outcome_unknown"


def test_foreground_timeout_before_ready_is_known_and_never_commits():
    gate = Mock()
    with patch.object(worker, "_FOREGROUND_TIMEOUT_SECONDS", 0.25):
        with pytest.raises(worker.BackgroundError) as caught:
            _run(b'{"result":{"delivered":true}}', gate, slow_prepare=True)
    assert caught.value.code == "background_timeout"
    gate.assert_not_called()


def test_foreground_timeout_after_commit_is_unknown():
    calls = []
    def gate(send):
        send()
        calls.append(1)
    with patch.object(worker, "_FOREGROUND_TIMEOUT_SECONDS", 1.25):
        with pytest.raises(worker.BackgroundError) as caught:
            _run(b'{"result":{"delivered":true}}', gate, wait=True)
    assert caught.value.code == "action_outcome_unknown"
    assert calls == [1]


from threading import Event
from open_computeruse.desktop import Desktop, ActionRejected
from open_computeruse.foreground_guard import current_step
from open_computeruse.text_step import parse_candidate


def _semantic_fixture(*, title="Show details", role="Button", blocked=False, changed=False, unknown=False, stopped=False, unpinned=False, window_title="Ordinary demo", process="sample.exe", ancestor=None):
    button = {"name":title, "automation_id":"details", "control_type":role,
              "runtime_id":[1,2], "rect":[1,1,20,20], "pid":123,
              "enabled":True, "offscreen":False, "password":False}
    window = {"hwnd":42, "pid":123, "process":process, "title":window_title}
    desktop = Mock()
    desktop.current.return_value = window
    desktop._observation.return_value = (Mock(), {"element_refs":{"e1":button}, "elements":[button]})
    desktop.observer.elements_at_point.return_value = ([button] if not blocked else [dict(button,password=True)]) + ([{"control_type":"Window","name":ancestor,"automation_id":""}] if ancestor else [])
    monitor = Mock(healthy=True, interrupted=Event())
    if stopped:
        monitor.interrupted.set()
    step = Mock(lease="lease", snapshot="snap", target_identity=None if unpinned else Mock(), monitor=monitor, dispatched=False)
    def commit(send):
        step.dispatched=True
        send()
    step.commit.side_effect = commit
    deliveries=[]
    def provider(operation, request, check, *, commit=None):
        check()
        if operation == "foreground_describe":
            return {**button, "native":True, "method":"Invoke", "name":"Other" if changed else title}
        assert operation == "foreground_click"
        assert request["semantic_only"] is True and request["expected_hit"][0]["runtime_id"] == [1,2]
        commit(lambda: deliveries.append(True))
        if unknown:
            raise worker.BackgroundError("uia_unavailable", "cleanup failed")
        return {"delivered":True}
    return desktop,step,provider,deliveries


def test_explicit_sidekick_invoke_candidate_keeps_physical_candidate_distinct():
    refs={"e1":{}}
    assert parse_candidate('{"invoke_element_ref":"e1"}',refs,False)==("invoke","e1")
    assert parse_candidate('{"element_ref":"e1"}',refs,False)==("element","e1")
    with pytest.raises(ValueError):
        parse_candidate('{"invoke_element_ref":"e1","element_ref":"e1"}',refs,False)


def test_sidekick_semantic_invoke_uses_only_step_commit_and_approval():
    desktop,step,provider,deliveries = _semantic_fixture()
    token = current_step.set(step)
    try:
        with patch("open_computeruse.desktop.request_background", side_effect=provider), patch("open_computeruse.desktop.PHYSICAL_INPUTS",set()):
            assert Desktop.invoke_observed_button(desktop, "lease", "snap","e1")=={"delivered":True}
    finally:
        current_step.reset(token)
    assert deliveries==[True]
    step.commit.assert_called_once()
    desktop._approve_pointer.assert_called_once()
    desktop._mouse.assert_not_called()
    desktop._send_foreground.assert_not_called()


@pytest.mark.parametrize("params", [
    {"title":"Delete"}, {"role":"CheckBox"}, {"blocked":True}, {"changed":True},
    {"stopped":True}, {"unpinned":True}, {"title":"OK","ancestor":"Delete account"},
    {"ancestor":"Delete account"}, {"ancestor":"Confirm payment"},
    {"window_title":"Password settings"}, {"window_title":"Confirm payment"},
    {"title":"OK"}, {"title":"Continue"}, {"title":"Allow"}, {"title":"Approve"},
    {"title":"Confirm"}, {"title":"Purchase"}, {"title":"Send"}, {"title":"Submit"},
    {"process":"regedit.exe"}, {"process":"consent.exe"},
    {"window_title":"Payment confirmation"}, {"window_title":"Bank transfer"},
    {"ancestor":("a"*256+" payment")[:256]},
])
def test_sidekick_semantic_rejects_unsafe_or_stale_targets_without_delivery(params):
    desktop,step,provider,deliveries = _semantic_fixture(**params)
    token = current_step.set(step)
    try:
        with patch("open_computeruse.desktop.request_background", side_effect=provider), patch("open_computeruse.desktop.PHYSICAL_INPUTS",set()):
            with pytest.raises(ActionRejected):
                Desktop.invoke_observed_button(desktop,"lease","snap","e1")
    finally:
        current_step.reset(token)
    assert not deliveries
    desktop._mouse.assert_not_called()


def test_sidekick_semantic_postcommit_failure_never_falls_back():
    desktop,step,provider,deliveries = _semantic_fixture(unknown=True)
    token = current_step.set(step)
    try:
        with patch("open_computeruse.desktop.request_background", side_effect=provider), patch("open_computeruse.desktop.PHYSICAL_INPUTS",set()):
            with pytest.raises(ActionRejected) as caught:
                Desktop.invoke_observed_button(desktop,"lease","snap","e1")
            assert caught.value.code=="action_outcome_unknown"
            assert caught.value.outcome_unknown
    finally:
        current_step.reset(token)
    assert deliveries==[True] and step.dispatched
    desktop._mouse.assert_not_called()


def _child_semantic(*, changed=False, role="Button", semantic=True, covered=False, button_name="Show details", window_title="Ordinary demo", ancestor=None, after_ancestor=None):
    window = {"hwnd":42, "pid":123, "rect":[0,0,100,100], "dpi":96, "process":"sample.exe",
              "title":window_title, "process_started":5000, "thread_id":7, "class_name":"Sample"}
    button = {"name":button_name, "automation_id":"details", "control_type":role,
              "runtime_id":[1,2], "rect":[1,1,20,20], "pid":123, "enabled":True, "offscreen":False, "password":False}
    pattern=Mock()
    raw=Mock()
    raw.QueryInterface.return_value=pattern
    element=Mock(CurrentProcessId=123,CurrentIsPassword=False)
    element.GetCurrentPattern.return_value=raw
    match=Mock(Length=1)
    match.GetElement.return_value=element
    root=Mock()
    root.FindAll.return_value=match
    automation=Mock()
    automation.GetFocusedElement.return_value=None
    automation.ElementFromPoint.return_value=element
    from open_computeruse.semantic_policy import foreground_hit_signature, semantic_button_allowed, native_context_scopes
    path=[button]
    after_path=[dict(button,name="Sensitive new label") if changed else button]
    if ancestor or after_ancestor:
        path.append(dict(button, name=ancestor or "Ordinary root", control_type="Window", runtime_id=[1]))
        after_path.append(dict(path[-1],name=after_ancestor or path[-1]["name"]))
        parent=Mock(CurrentProcessId=123,CurrentIsPassword=False)
        automation.RawViewWalker.GetParentElement.return_value=parent
        automation.CompareElements.side_effect=[False,True]
    else:
        automation.CompareElements.return_value=True
    fields=foreground_hit_signature(path)
    descriptor={key:button[key] for key in ("name","automation_id","control_type","runtime_id","rect")}
    descriptor["kind"]="foreground_click"
    expected={**descriptor,"native":True,"method":"Invoke" if role=="Button" else "Toggle"}
    request={"runtime_id":[1,2],"semantic_only":semantic,"expected":expected,"expected_hit":fields}
    authorize=Mock()
    at_point=({**window,"hwnd":99,"class_name":"Overlay"} if covered else window)
    forbidden=native_context_scopes(window,fields) is None or (semantic and not semantic_button_allowed(window, descriptor, fields))
    with patch.object(uia,"_in_window",return_value=True), patch.object(uia,"_descriptor",side_effect=lambda *a: descriptor.copy()), patch.object(uia,"_window",return_value=window), patch.object(uia,"_foreground",return_value=42), patch.object(uia,"_element_data",side_effect=after_path), patch.object(uia.WindowsObserver,"window_at",return_value=at_point):
        if changed or role!="Button" or covered or forbidden or after_ancestor:
            with pytest.raises(uia.WindowsObservationError):
                uia._foreground_control(automation,root,Mock(),window,request,perform=True,authorize=authorize)
        else:
            assert uia._foreground_control(automation,root,Mock(),window,request,perform=True,authorize=authorize)=={"delivered":True,"method":"Invoke"}
    return authorize,pattern


def test_child_semantic_calls_only_invoke_once_after_one_commit():
    authorize,pattern=_child_semantic()
    authorize.assert_called_once()
    pattern.Invoke.assert_called_once()
    pattern.Toggle.assert_not_called()


def test_child_semantic_rechecks_visible_ancestry_after_commit_before_invoke():
    authorize,pattern=_child_semantic(changed=True)
    authorize.assert_called_once()
    pattern.Invoke.assert_not_called()


def test_child_semantic_refuses_noninvoke_pattern_without_commit():
    authorize,pattern=_child_semantic(role="CheckBox")
    authorize.assert_not_called()
    pattern.Invoke.assert_not_called()
    pattern.Toggle.assert_not_called()


def test_replay_semantic_action_never_stores_reference():
    from open_computeruse.sidekick_replay import sanitize_replay_action
    assert sanitize_replay_action('{"invoke_element_ref":"opaque-ref"}')=="[semantic button requested]"


def test_semantic_step_unsupported_has_no_relocation_or_physical_fallback():
    from open_computeruse.text_step import Step
    step = Mock(refs={"e1": {}}, pixels=False, dispatched=False, ms={}, _semantic_before_complete=True)
    step.desktop.invoke_observed_button.side_effect=ActionRejected("Not supported", code="semantic_invoke_unsupported")
    assert Step.act(step, '{"invoke_element_ref":"e1"}')["state"]=="semantic_unsupported"
    assert Step.act(step, '{"invoke_element_ref":"missing"}')["state"]=="semantic_unsupported"
    step.desktop.click_element.assert_not_called()


@pytest.mark.parametrize("params", [
    {"button_name":"OK","ancestor":"Delete account"}, {"ancestor":"Delete account"},
    {"ancestor":"Confirm payment"}, {"window_title":"Password settings"},
])
def test_child_semantic_rejects_sensitive_title_or_ancestor_even_before_commit(params):
    authorize,pattern=_child_semantic(**params)
    authorize.assert_not_called()
    pattern.Invoke.assert_not_called()


@pytest.mark.parametrize("semantic",[True,False])
def test_native_child_rejects_nonactivating_overlay_after_commit(semantic):
    authorize,pattern=_child_semantic(covered=True,semantic=semantic)
    authorize.assert_called_once()
    pattern.Invoke.assert_not_called()


@pytest.mark.parametrize("semantic",[True,False])
def test_native_child_rejects_ancestor_change_after_commit(semantic):
    authorize,pattern=_child_semantic(semantic=semantic,after_ancestor="Confirm payment")
    authorize.assert_called_once()
    pattern.Invoke.assert_not_called()


def test_native_ordinary_still_can_use_generic_button_with_original_authorization():
    authorize,pattern=_child_semantic(semantic=False,button_name="OK")
    authorize.assert_called_once()
    pattern.Invoke.assert_called_once()


def test_semantic_unsupported_only_catches_unsupported_not_approval_or_target_failure():
    from open_computeruse.text_step import Step
    for code in ("approval_denied", "scope_not_granted", "control_changed", "sensitive_window"):
        step = Mock(refs={"e1": {}}, pixels=False, dispatched=False, ms={}, _semantic_before_complete=True)
        step.desktop.invoke_observed_button.side_effect=ActionRejected("Rejected",code=code)
        with pytest.raises(ActionRejected) as caught:
            Step.act(step,'{"invoke_element_ref":"e1"}')
        assert caught.value.code==code
        step.desktop.click_element.assert_not_called()


@pytest.mark.parametrize("after_image",[b"image", b"unrelated-clock-repaint"])
def test_semantic_delivered_no_effect_returns_terminal_uncertain(after_image):
    from open_computeruse.text_step import Step
    from open_computeruse.desktop import focus_identity
    button={"name":"Show details","runtime_id":[7],"enabled":True,"offscreen":False,"password":False}
    step=Mock(refs={"e1":button}, pixels=False, dispatched=False,
              ms={}, before=b"image", before_title="Ordinary demo", focused=focus_identity({}),
              target_identity=None, snapshot="snap", lease="lease", _replay_store=None,
              _semantic_sample=(48,6), _semantic_before_complete=True)
    def delivered(*_):
        step.dispatched=True
        return {"delivered":True}
    step.desktop.invoke_observed_button.side_effect=delivered
    step.desktop.observe_window.return_value=(after_image,{"rect":[0,0,100,100],"observation":"new",
        "accessibility":{"truncated":False,"elements":[{**button,"element_ref":"e1"}]}})
    step.desktop._grant.return_value.observation={"id":"new","element_refs":step.refs}
    step.desktop.current.return_value={"title":"Ordinary demo","process":"sample.exe","hwnd":42}
    step.desktop.observer.focused_element.return_value={}
    with patch("open_computeruse.text_step._window_monitor_work_rect", return_value=[0,0,100,100]):
        result=Step.act(step,'{"invoke_element_ref":"e1"}')
    assert result["state"]=="semantic_uncertain" and result["uncertain"] is True
    assert result["delivered"] is True and result["unknown"] is False
    step.desktop.invoke_observed_button.assert_called_once()
    step.desktop.click_element.assert_not_called()


def test_semantic_malformed_delivery_receipt_never_advances_to_feedback():
    from open_computeruse.text_step import Step
    step=Mock(refs={"e1":{}},pixels=False,dispatched=False,ms={},_semantic_before_complete=True)
    step.desktop.invoke_observed_button.return_value={"delivered":"true"}
    result=Step.act(step,'{"invoke_element_ref":"e1"}')
    assert result["state"]=="unknown" and result["unknown"] is True
    step.desktop.observe_window.assert_not_called()
    step.desktop.click_element.assert_not_called()


def test_semantic_receipt_stops_before_ui_auto_relocation_or_next_model_turn():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"desktop"/"TextBar.cs").read_text(encoding="utf-8")
    blocked=source.split('if (SemanticCandidate(turn.CandidateJson) && execState == "locate_failed")',1)[1]
    before_rescue=blocked.split('if (execState == "locate_failed"',1)[0]
    assert "return;" in before_rescue
    blocked=source.split('(execState == "observed" && !GuideCandidate.SemanticFeedbackVerified(result))))',1)[1]
    before_next=blocked.split('if (execState == "observed")',1)[0]
    assert "return;" in before_next and "semantic_uncertain" in before_next
    assert 'stepHistory.Add' in before_next and '{"status", "uncertain"}' in before_next
    assert 'FormatStepEvidence(currentEvidence' in before_next and 'replayStepSeq++' not in before_next


def test_semantic_feedback_schema_requires_fresh_complete_evidence():
    from open_computeruse.text_step import semantic_feedback_verified
    evidence={"changed":True,"uncertain":False,"title_changed":False,"focus_changed":False,
              "controls_added":["Counter 2"],"controls_removed":["Counter 1"],"summary":"UIA counter changed",
              "title_before":"Fixture","title_after":"Fixture"}
    receipt={"state":"observed","delivered":True,"unknown":False,"fresh":True,"uncertain":False,
             "changed":True,"evidence":evidence,"after_view":{},"accessibility_complete":True}
    assert semantic_feedback_verified(receipt)
    repaint={**evidence,"controls_added":[],"controls_removed":[],"summary":"Image changed only"}
    assert not semantic_feedback_verified({**receipt,"evidence":repaint})
    for field in ("fresh","unknown","delivered","changed","uncertain","evidence","after_view","accessibility_complete"):
        bad=receipt.copy(); bad.pop(field)
        assert not semantic_feedback_verified(bad)
    for field in ("fresh","unknown","delivered","changed","uncertain","accessibility_complete"):
        assert not semantic_feedback_verified({**receipt,field:"true"})
    assert not semantic_feedback_verified({**receipt,"uncertain":True})
    assert not semantic_feedback_verified({**receipt,"evidence":{**evidence,"controls_added":[42]}})


@pytest.mark.parametrize("semantic",[True,False])
@pytest.mark.parametrize("params", [
    {"window_title":"Payment confirmation"}, {"window_title":"Bank transfer"},
    {"ancestor":"Bank transfer"}, {"ancestor":("a"*256 + " payment")[:256]},
])
def test_native_child_refuses_unclassified_sensitive_or_truncated_context_before_commit(semantic, params):
    authorize,pattern=_child_semantic(semantic=semantic, **params)
    authorize.assert_not_called()
    pattern.Invoke.assert_not_called()


@pytest.mark.parametrize("semantic",[True,False])
def test_native_child_refuses_context_with_identical_truncated_prefix_and_sensitive_suffix(semantic):
    # The parent and child can see the same capped prefix despite different
    # original suffixes. Neither is admissible; no commit and no invocation.
    prefix="a"*256
    authorize,pattern=_child_semantic(semantic=semantic,
                                      ancestor=(prefix+" ordinary")[:256],
                                      after_ancestor=(prefix+" payment")[:256])
    authorize.assert_not_called()
    pattern.Invoke.assert_not_called()


@pytest.mark.parametrize("suffix", ["Payment confirmation", "Bank transfer"])
def test_native_and_semantic_reject_win32_title_saturated_by_astral_prefix(suffix):
    from open_computeruse.semantic_policy import native_context_scopes, semantic_button_allowed
    prefix = chr(0x1f600) * 128
    # Model GetWindowTextW returning the first 256 UTF-16 code units.
    observed = (prefix + suffix).encode("utf-16-le")[:512].decode("utf-16-le")
    assert observed == prefix and len(observed) == 128
    button = {"name":"Show details","automation_id":"details","control_type":"Button"}
    window = {"title":observed,"process":"fixture.exe"}
    assert native_context_scopes(window,[button]) is None
    assert not semantic_button_allowed(window,button,[button])


def test_native_title_utf16_boundary_and_unpaired_surrogate():
    from open_computeruse.semantic_policy import native_context_scopes
    hit = [{"name":"OK","automation_id":"ok"}]
    below = chr(0x1f600) * 127 + "a"
    saturated = below + "b"
    assert len(below.encode("utf-16-le")) // 2 == 255
    assert native_context_scopes({"title":below}, hit) == []
    assert native_context_scopes({"title":saturated}, hit) is None
    assert native_context_scopes({"title":chr(0xd83d)}, hit) is None


@pytest.mark.parametrize("bad",["unavailable","missing_refs","truncated","stale_refs","before_incomplete","focus_unavailable","zoom_unchanged","missing_runtime_id"])
def test_semantic_incomplete_or_mismatched_feedback_never_continues(bad):
    from open_computeruse.text_step import Step
    from open_computeruse.desktop import focus_identity
    old={"name":"Show details","runtime_id":[7],"pid":123,"automation_id":"details","control_type":"Button",
         "enabled":True,"offscreen":False,"password":False}
    focus=focus_identity(old)
    sample=(80,8) if bad=="zoom_unchanged" else (48,6)
    step=Mock(refs={"e1":old}, pixels=False, dispatched=False, ms={}, before=b"image",
              before_title="Ordinary demo", focused=focus, target_identity=None, snapshot="snap", lease="lease",
              _replay_store=None, _semantic_sample=sample, _semantic_before_complete=bad!="before_incomplete")
    def delivered(*_):
        step.dispatched=True
        return {"delivered":True}
    step.desktop.invoke_observed_button.side_effect=delivered
    state={"truncated":False,"elements":[{**old,"element_ref":"e2"}]}
    meta={"rect":[0,0,100,100],"observation":"new","accessibility":state}
    saved={"id":"new","element_refs":{"e2":old}}
    if bad=="unavailable": meta["accessibility"]=None; saved.pop("element_refs")
    if bad=="missing_refs": saved.pop("element_refs")
    if bad=="truncated": state["truncated"]=True
    if bad=="stale_refs": saved["id"]="other"
    if bad=="missing_runtime_id":
        state["elements"]=[{**old,"runtime_id":[]}]
        saved["element_refs"]={}
    step.desktop.observe_window.return_value=(b"image",meta)
    step.desktop._grant.return_value.observation=saved
    # A changed title is not sufficient if accessibility was incomplete.
    title="Changed title" if bad in {"unavailable","missing_refs","truncated","stale_refs","before_incomplete"} else "Ordinary demo"
    step.desktop.current.return_value={"title":title,"process":"sample.exe","hwnd":42}
    step.desktop.observer.focused_element.return_value=None if bad=="focus_unavailable" else old
    with patch("open_computeruse.text_step._window_monitor_work_rect",return_value=[0,0,100,100]):
        result=Step.act(step,'{"invoke_element_ref":"e1"}')
    if bad=="before_incomplete":
        assert result["state"]=="semantic_unsupported"
        step.desktop.invoke_observed_button.assert_not_called()
        step.desktop.observe_window.assert_not_called()
        return
    assert result["state"]=="semantic_uncertain" and result["uncertain"] is True
    assert result["evidence"]["controls_removed"]==[]
    if bad=="focus_unavailable": assert result["evidence"]["focus_changed"] is False
    step.desktop.observe_window.assert_called_once_with("lease",max_nodes=sample[0],max_depth=sample[1],include_document_text=False)
    step.desktop.invoke_observed_button.assert_called_once()
    step.desktop.click_element.assert_not_called()


def test_semantic_complete_observation_distinguishes_legitimate_empty_from_missing():
    from open_computeruse.text_step import semantic_observation_complete
    meta={"observation":"new","accessibility":{"elements":[],"truncated":False}}
    assert semantic_observation_complete(meta,{"id":"new","element_refs":{}})
    assert not semantic_observation_complete(meta,{"id":"new"})
    assert not semantic_observation_complete({**meta,"accessibility":None},{"id":"new","element_refs":{}})


@pytest.mark.parametrize("limit",[48,80])
def test_semantic_observation_rejects_saturation_at_actual_sample_limit(limit):
    from open_computeruse.text_step import semantic_observation_complete
    refs={"id":"new","element_refs":{}}
    assert semantic_observation_complete({"observation":"new","accessibility":{
        "elements":[{"enabled":False,"offscreen":False,"password":False,"runtime_id":[]} ]*(limit-1),"truncated":False}}, refs, limit)
    assert not semantic_observation_complete({"observation":"new","accessibility":{
        "elements":[{"enabled":False,"offscreen":False,"password":False,"runtime_id":[]} ]*limit,"truncated":False}}, refs, limit)


@pytest.mark.parametrize("bad_id",[[],None,[True],[2**31],[1]*33,"7"])
def test_semantic_eligible_control_without_well_formed_runtime_id_is_incomplete(bad_id):
    from open_computeruse.text_step import semantic_observation_complete
    element={"name":"Show details","enabled":True,"offscreen":False,"password":False,"runtime_id":bad_id}
    # The actual observer omits element_ref when runtime_id is empty.
    meta={"observation":"new","accessibility":{"elements":[element],"truncated":False}}
    assert not semantic_observation_complete(meta,{"id":"new","element_refs":{}})
    # A fabricated annotation does not make an invalid runtime ID usable.
    meta["accessibility"]["elements"]=[{**element,"element_ref":"e1"}]
    assert not semantic_observation_complete(meta,{"id":"new","element_refs":{"e1":element}})


def test_semantic_control_identity_must_be_unique_and_have_matching_ref():
    from open_computeruse.text_step import semantic_observation_complete
    button={"name":"Show details","runtime_id":[7],"enabled":True,"offscreen":False,"password":False}
    meta={"observation":"new","accessibility":{"elements":[{**button,"element_ref":"e1"}],"truncated":False}}
    assert semantic_observation_complete(meta,{"id":"new","element_refs":{"e1":button}})
    meta["accessibility"]["elements"]=[button]
    assert not semantic_observation_complete(meta,{"id":"new","element_refs":{}})
    meta["accessibility"]["elements"]=[{**button,"element_ref":"e1"},{**button,"element_ref":"e2"}]
    assert not semantic_observation_complete(meta,{"id":"new","element_refs":{"e1":button,"e2":button}})
