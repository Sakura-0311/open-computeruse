import json
import time
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from open_computeruse import desktop as d, text_step as ts
from open_computeruse.foreground_guard import ForegroundGuard, Takeover, current_step


@pytest.fixture
def setup(monkeypatch):
    window = dict(hwnd=10, pid=11, title="Demo", rect=[0, 0, 600, 400], dpi=96, process="demo.exe")
    button = dict(pid=11, runtime_id=[1], name="Help", control_type="Button",
                  rect=[10, 20, 80, 60], enabled=True, password=False, offscreen=False)
    label = dict(enabled=False, offscreen=False, password=False, control_type="Text", name="春兰花期为 1 至 3 月")
    focus = dict(button, runtime_id=[2], editable=True, control_type="Edit")
    state = dict(elements=[button, label], focused_element=focus, truncated=False)
    desktop = object.__new__(d.Desktop)
    observer = desktop.observer = Mock()
    observer.inspect_state.return_value = state
    observer.foreground_window.return_value = window
    observer.focused_element.return_value = focus
    observer.elements_at_point.return_value = [button]
    desktop.current = Mock(return_value=window)
    desktop.select = Mock(return_value={"lease": "test"})
    desktop._grant = Mock(return_value=NS(trusted_sidekick=False))
    desktop.scopes = NS(enabled=False)
    desktop._require_foreground_input_lock = Mock()
    desktop._check_point = Mock()
    desktop._approve_window_action = Mock()
    desktop._mouse = Mock()
    desktop._send_foreground = Mock()
    takeover = Takeover(-100, 0)
    guard = NS(healthy=True, interrupted=takeover.interrupted, changed=Event(),
               takeover=takeover, __enter__=Mock())
    monkeypatch.setattr(ts, "ForegroundGuard", lambda *a, **k: guard)
    monkeypatch.setattr(ts, "_window_monitor_work_rect", lambda *a: window["rect"])
    hub = NS(deliver_foreground=lambda owner, agent, action: action())
    step = ts.Step(NS(desktop=desktop, stopped=Event(), paused=Event(), cancelled=Event(), hub=hub), False)
    token = current_step.set(step)
    try:
        yield step, desktop, window, focus
    finally:
        current_step.reset(token)


@pytest.mark.parametrize("action", ["element_ref", "type", "key", "scroll"])
def test_observe_act(setup, action):
    step, desktop, window, focus = setup
    result = step.observe(10)
    assert result["view"]["visible_text"] == ["春兰花期为 1 至 3 月"]
    saved = desktop._grant("test").observation
    assert saved["image"] is None and saved["id"] == step.snapshot
    candidate = {"element_ref": next(iter(step.refs)), "type": "abc", "key": "left", "scroll": -1}
    reply = step.act(json.dumps({action: candidate[action]}))
    assert reply["state"] == "observed" and reply["fresh"] and reply["uncertain"]
    assert len(reply["after_view"]["controls"]) == 1
    assert reply["ms"]["capture_ms"] == 0
    assert desktop._mouse.call_count + desktop._send_foreground.call_count == 1
    desktop.observer.screenshot.assert_not_called()
    desktop.observer.read_window_text.assert_not_called()


def test_fresh_trust_on_each_observation(setup, monkeypatch):
    step, desktop, window, focus = setup
    for name in ("trusted_window_context", "trusted_focus_context", "trusted_tree_context"):
        monkeypatch.setattr(d, name, Mock(return_value=True))
    desktop._grant("test").trusted_sidekick = True
    assert desktop._trusted_observe_context(window)
    desktop.observe_window("test", include_screenshot=False)
    assert desktop.observer.inspect_state.call_count == 1
    d.trusted_tree_context.return_value = False
    with pytest.raises(d.ActionRejected):
        desktop.inspect_state("test")


def test_focus_and_password(setup):
    step, desktop, window, focus = setup
    step.observe(10)
    focus["password"] = True
    with pytest.raises(d.ActionRejected) as err:
        step.validate()
    assert err.value.code == "sensitive_window"
    focus.update(password=False, runtime_id=[9])
    with pytest.raises(d.ActionRejected):
        step.validate()
    assert step.receipt["stale_cause"] == "focus_changed"


def test_disabled_click(setup):
    step, desktop, window, focus = setup
    step.observe(10)
    desktop.observer.elements_at_point.return_value = [dict(next(iter(step.refs.values())), enabled=False)]
    with pytest.raises(d.ActionRejected):
        step.run(step.act, json.dumps({"element_ref": next(iter(step.refs))}))
    assert step.receipt["stale_cause"] == "control_changed"
    desktop._mouse.assert_not_called()


def test_guard():
    guard = object.__new__(ForegroundGuard)
    guard._rect = (0, 0, 20, 30)
    guard.target_hwnd, guard.dialog, guard.capsule_hwnd = 1, 2, 3
    guard.changed = Event()
    guard.focus_dirty = Event()
    guard._capsule_rect = Mock(return_value=(1, 2, 3, 4))
    for kind, hwnd in [(0x8005, 1), (3, 2), (3, 3)]:
        guard.window_event(kind, hwnd, 0)
        assert not guard.changed.is_set()
    assert guard.focus_dirty.is_set()
    guard._capsule_rect.return_value = None
    guard.window_event(3, 3, 0)
    assert guard.changed.is_set() and guard.stale_cause == "foreground_changed"
    guard.window_event(0x800B, 1, 0)
    assert guard.stale_cause == "geometry_changed"


def test_motion(setup):
    step = setup[0]
    step.observe(10)
    positions = []
    def move(x, y):
        assert step.monitor.takeover.origin == (x, y)
        step.monitor.takeover.mouse(x, y, injected=False)
        positions.append((x, y))
        return True
    start = time.perf_counter()
    assert step.position(300, 200, move)
    elapsed = (time.perf_counter() - start) * 1000
    print("motion ms", round(elapsed, 2))
    assert 140 <= elapsed <= 175  # allow one Windows scheduler tick
    assert len(positions) == 15 and positions[-1] == (300, 200) and positions == sorted(positions)
    step.monitor.takeover.mouse(500, 300, injected=False)
    assert step.interrupted() and step.reason == "paused"


def test_escape(setup):
    step = setup[0]
    step.observe(10)
    step.takeover_pause = False
    def move(x, y):
        guard = object.__new__(ForegroundGuard)
        guard.takeover = step.monitor.takeover
        guard.keyboard_event(injected=False, key=0x1B)
        return True
    with pytest.raises(d.ActionRejected):
        step.position(200, 100, move)
    assert step.reason == "stopped"


def test_evidence():
    for key in ("name", "value", "text"):
        assert ts.build_step_evidence("a", "a", {1:{key:"a"}}, {1:{key:"b"}}, None, False)["changed"]
    assert ts.build_step_evidence("a", "a", {}, {}, None, False)["uncertain"]
    assert ts.visible_labels({"truncated":True, "elements":[]}) is None
    assert ts.visible_labels({"elements":[{"password":True}]}) == []


def test_native_acp(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    root = Path(__file__).resolve().parents[1]
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    exe = tmp_path / "agy.exe"
    subprocess.run([str(compiler), "/nologo", "/langversion:5", "/platform:x64",
                    "/r:System.Web.Extensions.dll", "/out:" + str(exe),
                    str(root / "desktop/AcpAgentClient.cs"), str(root / "tests/fixtures/acp_settings.cs"), str(root / "tests/AcpTest.cs")],
                   check=True, timeout=20)
    subprocess.run([str(exe)], check=True, timeout=25,
                   env=dict(os.environ, TMP=str(tmp_path.resolve()), TEMP=str(tmp_path.resolve())))


def test_no_image_click(setup):
    step, desktop, _, _ = setup
    step.observe(10)
    assert desktop.click("test", step.snapshot, 42, 36)["delivered"]
    desktop.observer.screenshot.assert_not_called()


def test_no_image_invoke(setup, monkeypatch):
    step, desktop, _, _ = setup
    step.target_identity = Mock()
    step.observe(10)
    monkeypatch.setattr(d, "PHYSICAL_INPUTS", ())
    monkeypatch.setattr(d, "semantic_button_allowed", lambda *args: True)
    def request(op, payload, guard, commit=None):
        guard()
        if op == "foreground_describe":
            return dict(next(iter(step.refs.values())), native=True, method="Invoke")
        commit(lambda: None)
        return {"delivered": True}
    monkeypatch.setattr(d, "request_background", request)
    reply = step.act(json.dumps({"invoke_element_ref": next(iter(step.refs))}))
    assert step.dispatched and reply["state"] == "semantic_uncertain"
    desktop.observer.screenshot.assert_not_called()


@pytest.mark.parametrize("capability, label, process", [
    ("click", "删除", "demo.exe"), ("click", "提交", "demo.exe"),
    ("click", "Pay now", "demo.exe"), ("click", "支付", "demo.exe"), ("click", "未命名控件", "demo.exe"),
    ("other_keys", "enter", "demo.exe"), ("click", "Help", "regedit.exe"),
    ("click", "Help", "demo.exe")])
def test_risk(setup, capability, label, process):
    _, desktop, window, _ = setup
    grant = desktop._grant("test")
    grant.trusted_sidekick = True
    grant.application = "test"
    grant.background = False
    grant.trusted_sidekick_revision = "1"
    desktop._trusted_action_context = Mock(return_value=True)
    desktop._trusted_sidekick_receipt = Mock()
    desktop.approve = Mock()
    desktop.require_scope = Mock()
    window["process"] = process
    d.Desktop._approve_window_action(desktop, "test", capability, window, "test", label, trusted_click_checked=True)
    if process == "demo.exe" and label == "Help":
        desktop._trusted_sidekick_receipt.assert_called_once()
        desktop.approve.assert_not_called()
    else:
        assert desktop.approve.call_args.kwargs["risk"] == "L3"
        assert desktop.approve.call_args.kwargs["require_confirmation"]


def test_deadline(setup):
    step = setup[0]
    step.deadline = time.monotonic()-1
    assert step.interrupted()
    assert step.receipt == {"stale_cause": "deadline_expired"}


def test_geometry_stale(setup):
    step, desktop, window, _ = setup
    step.observe(10)
    desktop.current.return_value = dict(window, rect=[1, 1, 601, 401])
    with pytest.raises(d.ActionRejected):
        step.run(step.act, '{"key":"left"}')
    assert step.receipt["stale_cause"] == "geometry_changed"
    desktop._send_foreground.assert_not_called()


def test_grant_revocation(setup):
    step, desktop, _, _ = setup
    step.observe(10)
    step.observation_grant = object()
    desktop.scopes.valid = Mock(return_value=False)
    with pytest.raises(d.ActionRejected):
        step.validate()
    assert step.receipt["stale_cause"] == "grant_revoked"


def test_document_feedback(setup):
    step, desktop, _, _ = setup
    desktop.observer.inspect_state.return_value["elements"].append(dict(control_type="Document"))
    desktop.observer.read_window_text.side_effect = [["before"], ["after"]]
    step.observe(10)
    result = step.act('{"type":"test"}')
    assert result["changed"] and not result["uncertain"]
    assert "after" not in result["evidence"]["summary"]
    desktop.observer.screenshot.assert_not_called()

@pytest.fixture
def batch_setup(setup):
    step, desktop, window, focus = setup
    focus.update(name="Search", automation_id="searchBox", focused=True)
    tree = desktop.observer.inspect_state.return_value
    for element in tree["elements"]:
        element.update(pid=11, automation_id="")
    desktop.observer.inspect_ui.return_value = tree
    step.observe(10)
    step.target_identity = Mock()
    step.target_identity.matches.return_value = True
    step.observation_grant = {"duration": "trusted_sidekick"}
    desktop.scopes.valid = Mock(return_value=True)
    grant = desktop._grant("test")
    grant.trusted_sidekick = True
    grant.application = "demo"
    grant.background = False
    desktop._trusted_sidekick_receipt = Mock()
    desktop._approve_window_action = d.Desktop._approve_window_action.__get__(desktop)
    desktop.approve = Mock()
    desktop.require_scope = Mock()
    step.busy = False
    step.view["batch_allowed"] = step.batch_allowed()
    assert step.view["batch_allowed"]
    return setup


def test_batch_three(batch_setup):
    step, desktop, _, _ = batch_setup
    ref = next(iter(step.refs))
    def delivered(*args, **kwargs):
        step.commit(lambda: True)
    desktop._send_foreground.side_effect = delivered
    desktop._mouse.side_effect = delivered
    desktop.observer.inspect_state.return_value = dict(desktop.observer.inspect_state.return_value,
        elements=[dict(step.refs[ref], name="Result")])
    import asyncio
    async def run(name, risk, func, *args, **kwargs):
        assert name == "text_bar_execute_batch"
        return func(*args)
    step.controls.run = run
    desktop.authorizations = Mock()
    step.monitor.close = Mock(return_value=True)
    step.controls.hub.release_implicit_locks = Mock()
    handler = ts.TextSteps(step.controls)
    handler.active["b"*32] = step
    result = asyncio.run(handler.handle(dict(task="b"*32, op="execute_batch", snapshot=step.snapshot,
        guide_nonce=None, candidates=['{"type":"7316"}', '{"key":"left"}', json.dumps({"element_ref": ref})])))
    assert not handler.active
    assert result["executed_count"] == 3 and result["truncated_reason"] is None
    assert result["changed"] and not result["uncertain"] and result["after_view"]
    assert desktop._send_foreground.call_count == 2 and desktop._mouse.call_count == 1
    assert desktop.observer.inspect_state.call_count == 2
    desktop.observer.screenshot.assert_not_called()
    desktop.approve.assert_not_called()


@pytest.mark.parametrize("case", ["password", "missing", "sensitive", "unnamed", "unsafe_key", "drag",
                                  "disabled", "risk_upgrade", "focus", "window"])
def test_batch_truncate(batch_setup, case):
    step, desktop, window, focus = batch_setup
    ref = next(iter(step.refs))
    second = {"element_ref": ref}
    if case == "unsafe_key":
        second = {"key": "ctrl+alt+delete"}
    if case == "drag":
        second = {"drag": [1, 2, 3, 4]}
    def delivered(*args, **kwargs):
        step.commit(lambda: True)
        if case == "password":
            focus["password"] = True
        if case == "missing":
            desktop.observer.elements_at_point.return_value = []
        if case in {"sensitive", "unnamed"}:
            step.refs[ref] = dict(step.refs[ref], name="支付" if case == "sensitive" else "")
        if case == "disabled":
            desktop.observer.elements_at_point.return_value = [dict(step.refs[ref], enabled=False)]
        if case == "risk_upgrade":
            desktop._trusted_pointer_risk = Mock(return_value="sensitive_actions")
        if case == "focus":
            focus["runtime_id"] = [998]
        if case == "window":
            desktop.current.return_value = dict(window, title="Changed")
    desktop._send_foreground.side_effect = delivered
    result = step.act_batch(['{"type":"abc"}', json.dumps(second), '{"key":"left"}'])
    assert result["executed_count"] == 1 and result["truncated_reason"]
    assert desktop._send_foreground.call_count == 1
    desktop._mouse.assert_not_called()
    desktop.approve.assert_not_called()


@pytest.mark.parametrize("guide,count", [(True, 2), (False, 0), (False, 4)])
def test_batch_admission(batch_setup, guide, count):
    import asyncio
    step = batch_setup[0]
    step.guide_required = guide
    handler = ts.TextSteps(step.controls)
    handler.active["a"*32] = step
    result = asyncio.run(handler.handle(dict(task="a"*32, op="execute_batch",
        snapshot=step.snapshot, candidates=[{"key":"left"}]*count)))
    assert result["state"] == "rejected" and result["executed_count"] == 0
    assert step.phase == "planning" and not step.busy

def test_batch_revocation(batch_setup):
    step, desktop, _, _ = batch_setup
    desktop._grant("test").trusted_sidekick = False
    result = step.act_batch(['{"key":"left"}'])
    assert result["state"] == "rejected" and result["executed_count"] == 0
    desktop._send_foreground.assert_not_called()


@pytest.mark.parametrize("cause", ["escape", "mouse_motion", "geometry_changed"])
def test_batch_interruption(batch_setup, cause):
    step, desktop, _, _ = batch_setup
    def delivered(*args, **kwargs):
        step.commit(lambda: True)
        if cause == "geometry_changed":
            step.monitor.changed.set()
        elif cause == "escape":
            step.monitor.takeover.button_or_key(injected=False, reason="escape")
        else:
            step.monitor.takeover.mouse(500, 300, injected=False)
    desktop._send_foreground.side_effect = delivered
    with pytest.raises(d.ActionRejected):
        step.act_batch(['{"type":"abc"}', '{"key":"left"}'])
    assert step.batch_count == 1 and desktop._send_foreground.call_count == 1
    assert step.reason == {"escape": "stopped", "mouse_motion": "paused", "geometry_changed": "stale"}[cause]
