"""Recycled HWND and protocol mismatches must never admit an unrelated window."""
import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock, AsyncMock, patch
from threading import Event
import pytest
from open_computeruse.desktop import Desktop, ActionRejected
from open_computeruse.target_identity import PinnedTarget, parse_pinned_observe, parse_text_step_payload, TextStepTooLarge
from open_computeruse.text_step import Step, TextSteps
from open_computeruse import windows


WINDOW = {"hwnd": 42, "pid": 123, "thread_id": 456, "process_started": 132754462123456789,
          "class_name": "Fixture", "title": "Synthetic selected window", "process": "fixture.exe",
          "rect": [1, 2, 400, 300], "dpi": 96}
WIRE = PinnedTarget.wire_from_window(WINDOW)
PIN = PinnedTarget.parse(WIRE, 42)
REPLACED = {**WINDOW, "pid": 999, "process_started": WINDOW["process_started"] + 1}


@pytest.mark.parametrize("key,value", [("hwnd", 43), ("pid", 999), ("thread_id", 999), ("process_started", 132754462123456790), ("class_name", "Other"), ("title", "Changed")])
def test_pinned_identity_rejects_every_changed_field(key, value):
    assert not PIN.matches({**WINDOW, key: value})
    if key == "title":
        assert PIN.matches({**WINDOW, key: value}, exact_title=False)


@pytest.mark.parametrize("change", [{"hwnd": 43}, {"pid": True}, {"thread_id": 0}, {"process_started": 132754462123456789}, {"process_started": "001"}, {"process_started": "9"*20}, {"title": ""}, {"title": "x"*257}, {"class_name": "x\x00"}, {"secret": "never"}])
def test_strict_protocol_shape(change):
    assert PinnedTarget.parse({**WIRE, **change}, 42) is None


def controls():
    desktop = Mock()
    desktop.observer.foreground_window.return_value = WINDOW
    desktop.select.return_value = {"lease": "fixture"}
    desktop.current.return_value = WINDOW
    desktop._same_target.return_value = WINDOW
    desktop.observer.focused_element.return_value = {}
    desktop.observe_window.return_value = (b"fixture", {"observation": "o1", "rect": WINDOW["rect"]})
    desktop._grant.return_value.observation = {"time": __import__("time").monotonic(), "element_refs": {}}
    return SimpleNamespace(desktop=desktop,stopped=Event(),paused=Event(),cancelled=Event())


def test_recycled_handle_before_backend_admission_has_no_selection_or_read():
    c = controls(); c.desktop.observer.foreground_window.return_value = REPLACED
    step = Step(c, False, target_identity=PIN)
    with pytest.raises(ActionRejected): step.observe(42)
    c.desktop.select.assert_not_called(); c.desktop.observe_window.assert_not_called()
    assert step.view is None


def test_recycled_handle_between_backend_check_and_authorize_is_rejected_before_prompt():
    desktop = SimpleNamespace(observer=Mock(), _authorize=Mock())
    desktop.observer.foreground_window.return_value = REPLACED
    with pytest.raises(ActionRejected): Desktop.select(desktop, expected_window=WINDOW)
    desktop._authorize.assert_not_called()


def test_recycled_handle_after_authorized_lease_rejected_before_observe():
    c = controls(); c.desktop.current.return_value = REPLACED
    step = Step(c, False, target_identity=PIN)
    with pytest.raises(ActionRejected): step.observe(42)
    c.desktop.select.assert_called_once_with(expected_window=WINDOW)
    c.desktop.observe_window.assert_not_called()
    assert step.view is None


def test_recycled_handle_before_capture_is_not_read():
    c=controls(); c.desktop.observer.foreground_window.side_effect=[WINDOW, REPLACED]
    step=Step(c,False,target_identity=PIN)
    with patch("open_computeruse.text_step.ForegroundGuard", return_value=MagicMock()), pytest.raises(ActionRejected): step.observe(42)
    c.desktop.observe_window.assert_not_called()
    assert step.view is None


def test_recycled_handle_after_capture_drops_candidate_not_expose_to_planner():
    c=controls(); c.desktop.observer.foreground_window.side_effect=[WINDOW, WINDOW, REPLACED]
    step=Step(c,False,target_identity=PIN)
    with patch("open_computeruse.text_step.ForegroundGuard",return_value=MagicMock()), patch.object(step,"validate"), pytest.raises(ActionRejected): step.observe(42)
    c.desktop.observe_window.assert_called_once()
    assert step.view is None and step.phase!="planning"


def test_protocol_probe_is_no_work_and_legacy_or_missing_pin_is_rejected_before_worker():
    c=controls(); c.run=Mock(); service=TextSteps(c)
    async def run():
        assert await service.handle({"op":"pinned_target_protocol"}) == {"state":"ready","version":2}
        assert not service.active and not service.recent
        legacy=await service.handle({"task":"a"*32,"op":"observe","hwnd":42,"pixels":False})
        assert legacy["state"]=="invalid" and legacy["upgrade_required"]
        assert await service.handle({"task":"a"*32,"op":"stop"})=={"state":"stopped","unknown":False}
        assert await service.handle({"task":"b"*32,"op":"observe_pinned","hwnd":42,"pixels":False})=={"state":"invalid"}
        assert await service.handle({"task":"b"*32,"op":"stop"})=={"state":"stopped","unknown":False}
    asyncio.run(run()); c.run.assert_not_called(); c.desktop.select.assert_not_called()


def test_client_never_downgrades_and_never_replays_unselected_goal():
    bar=(Path(__file__).resolve().parents[1]/"desktop/TextBar.cs").read_text(encoding="utf-8")
    begin=bar.split("private async void Begin(",1)[1].split("private Task polling;",1)[0]
    assert 'conversation.Add("user", goal)' not in begin and 'conversation.Add("user",goal)' not in begin
    run=bar.split("private async Task RunMultiStep(",1)[1].split("private async Task CloseActiveStep()",1)[0]
    assert run.index('Call("pinned_target_protocol"') < run.index('await PickTarget(token)') < run.index('fields["target_identity"]=targetPin.ToProtocolFields()') < run.index('pinnedSession.Call("observe_pinned"')
    assert 'pinnedSession.Call("observe"' not in run
    assert run.index('target_identity_verified') < run.index('if(!resuming && iteration==0 && view!=null)conversation.Add("user",goal)') < run.index("TextPlanner.PlanNextStep")
    assert run.count('conversation.Add("user",goal)')==1
    assert run.rindex('ViewMatchesPin(view,targetPin)',0,run.index("TextPlanner.PlanNextStep")) < run.index("TextPlanner.PlanNextStep")
    zoom=bar.split("private async Task<PlanTurnResult> TryZoomRelocate(",1)[1].split("private void RejectUnsentSelection",1)[0]
    assert zoom.index('ViewMatchesPin(zoomView,targetPin)') < zoom.index("TextPlanner.RelocateInZoom")
    qa=bar.split("private async void AnswerMidTaskQuestion(",1)[1].split("private string StepBadge()",1)[0]
    assert qa.index("ViewMatchesPin(peekView,peekPin)") < qa.index("TextPlanner.AnswerStream")


def test_full_title_hash_only_wire_and_overlong_suffix_is_rejected():
    assert "title" not in WIRE and WIRE["title_sha256"]==hashlib.sha256(WINDOW["title"].encode("utf-16-le")).hexdigest()
    prefix="汉"*256
    valid= PinnedTarget.parse(PinnedTarget.wire_from_window({**WINDOW,"title":prefix}),42)
    assert valid.matches({**WINDOW,"title":prefix})
    for text in (prefix+"A",prefix+"B","😀"*129):
        assert not valid.matches({**WINDOW,"title":text},exact_title=False)
        with pytest.raises(ValueError):PinnedTarget.wire_from_window({**WINDOW,"title":text})


def test_native_complete_title_probes_reject_prefix_truncation_and_same_length_change(monkeypatch):
    def text_reader(values):
        values=iter(values)
        def read(hwnd,buffer,size):
            value=next(values);buffer.value=value
            return len(value.encode("utf-16-le"))//2
        return read
    monkeypatch.setattr(windows,"_window_class",lambda hwnd,buffer,size: (setattr(buffer,"value","Fixture"),7)[1])
    monkeypatch.setattr(windows,"_window_title_length",lambda _hwnd:257)
    blocked=Mock();monkeypatch.setattr(windows,"_window_title",blocked)
    assert windows._complete_native_labels(42) is None;blocked.assert_not_called()
    monkeypatch.setattr(windows,"_window_title_length",lambda _hwnd:256)
    monkeypatch.setattr(windows,"_window_title",text_reader(["汉"*256,"汉"*255+"乙"]))
    assert windows._complete_native_labels(42) is None
    monkeypatch.setattr(windows,"_window_title",text_reader(["汉"*255]))
    assert windows._complete_native_labels(42) is None
    monkeypatch.setattr(windows,"_window_title",text_reader(["汉"*256,"汉"*256]))
    assert windows._complete_native_labels(42)==("汉"*256,"Fixture")


@pytest.mark.parametrize("goal",["汉"*1200,"\u0001"*1199+"A",'"'*600+"汉"*600,"😀"*600])
def test_legitimate_pinned_instruction_utf16_and_json_budget(goal):
    body={"op":"observe_pinned","task":"a"*32,"hwnd":42,"pixels":False,"target_identity":WIRE,"code":"a"*12,"instruction":goal}
    raw=json.dumps(body,ensure_ascii=True).encode()
    assert len(raw)<16*1024 and len(raw)>4096
    assert parse_pinned_observe(parse_text_step_payload(raw))==PIN
    assert parse_pinned_observe({**body,"instruction":"汉"*1201}) is None
    with pytest.raises(TextStepTooLarge):parse_text_step_payload(json.dumps({**body,"op":"request"},ensure_ascii=True).encode())


def test_text_step_budget_and_duplicate_shape_fail_closed():
    with pytest.raises(TextStepTooLarge):parse_text_step_payload(b" "*(16*1024+1))
    with pytest.raises(ValueError):parse_text_step_payload(b'{"op":"observe_pinned","op":"status"}')
    with pytest.raises(ValueError):parse_text_step_payload(b'{"op":"observe_pinned","target_identity":{"hwnd":1,"hwnd":2}}')
    body={"op":"observe_pinned","task":"a"*32,"hwnd":42,"pixels":False,"target_identity":WIRE}
    assert parse_pinned_observe({**body,"arbitrary":"x"*3000}) is None
    assert parse_pinned_observe({**body,"instruction":"unpaired"}) is None
    assert parse_pinned_observe({**body,"code":"z"*13,"instruction":"test"}) is None


def test_paired_collector_checks_actual_pin_before_returning_view():
    from open_computeruse.agent_planning import PlannerConnection
    c=controls();c.desktop.observer.foreground_window.return_value=REPLACED
    step=Step(c,False,target_identity=PIN);step.busy=False;step.view={"title":"private fixture"};step.snapshot="fixture"
    peer=PlannerConnection();assert peer.bind(step,"test")
    assert peer.handle("collect",{})=={"state":"stale"}
    assert not step.collected and step.reason=="stale"


def test_real_asgi_text_step_budget_does_not_widen_other_routes():
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    from open_computeruse.server import BearerGate
    text_steps=SimpleNamespace(handle=AsyncMock(return_value={"state":"planning"}))
    gate=BearerGate(Starlette(),Starlette(),"fixture-mcp",["localhost:1234"],[],lambda *_:None,hub_local_token="fixture-hub",text_steps=text_steps)
    client=TestClient(gate,base_url="http://localhost:1234",client=("127.0.0.1",12345))
    headers={"Authorization":"Bearer fixture-hub","Content-Type":"application/json"}
    path="/_hub/admin/text-step"
    body={"op":"observe_pinned","task":"a"*32,"hwnd":42,"pixels":False,"target_identity":WIRE,"code":"a"*12,"instruction":"汉"*1200}
    raw=json.dumps(body,ensure_ascii=True).encode();assert 4096<len(raw)<16*1024
    assert client.post(path,content=raw,headers=headers).status_code==200
    text_steps.handle.assert_awaited_once_with(body)
    assert client.post(path,content=json.dumps({**body,"op":"request"}),headers=headers).status_code==413
    assert client.post("/_hub/admin/sidekick-replay",content=raw,headers=headers).status_code==413
    assert client.post(path,content=b" "*(16*1024+1),headers=headers).status_code==413
    assert client.post(path,content=b'{"op":"observe_pinned","op":"request"}',headers=headers).status_code==400
    text_steps.handle.assert_awaited_once()
