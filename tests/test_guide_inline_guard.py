"""Offline mocked Guide interlock. No hooks, device input, server or provider."""
import asyncio
import secrets
import time
from ctypes.wintypes import POINT
from functools import wraps
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

from open_computeruse.foreground_guard import ForegroundGuard
from open_computeruse.text_step import Step, TextSteps


def async_test(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))
    return run


@pytest.fixture
def make(monkeypatch):
    def new(*, takeover=True, required=True):
        import open_computeruse.foreground_guard as fg
        monkeypatch.setattr(fg, "_cursor", Mock(return_value=True))
        monkeypatch.setattr(fg, "_window_dpi", Mock(return_value=96))
        monkeypatch.setattr(fg, "physical_dpi_context", MagicMock())
        monkeypatch.setattr(fg, "_hit", Mock(return_value=42))
        monkeypatch.setattr(fg, "_root", Mock(return_value=42))
        guard = ForegroundGuard((0,0,800,600), overlay=False, target_hwnd=7)
        guard._ok = True
        guard._capsule_rect = lambda hwnd: (400,40,600,150) if hwnd == 42 else None
        guard.close = Mock(return_value=True)
        event = asyncio.Event()
        controls = SimpleNamespace(stopped=event, cancelled=event, paused=event,
                                   desktop=Mock(), hub=Mock(), run=AsyncMock(return_value={"state":"observed"}))
        controller = TextSteps(controls)
        task = secrets.token_hex(16)
        step = Step(controls, False, takeover_pause=takeover, capsule_hwnd=42, guide_required=required)
        controller.active[task] = step
        step.monitor = guard
        step.busy = False
        step.phase = "planning"
        step.snapshot = "snapshot"
        step.refs = {"visible": {}, "relocated": {}}
        candidate = '{"element_ref":"visible"}'
        buttons = {"confirm":[420,70,480,100], "cancel":[500,70,560,100]}
        async def call(op, **kwargs):
            return await controller.handle({"task":task,"op":op,**kwargs})
        async def begin(raw=candidate, **kwargs):
            return await call("guide_begin", snapshot=step.snapshot,candidate=raw,buttons=kwargs.get("buttons", buttons))
        async def decide(nonce, choice="confirm"):
            return await call("guide_decision", guide_nonce=nonce,decision=choice)
        def click(x=450,y=85,inject=False):
            for px,py in [(100,20),(250,40),(x,y)]:
                guard.mouse_event(0x200, POINT(px,py), injected=inject)
            guard.mouse_event(0x201, POINT(x,y), injected=inject)
            guard.mouse_event(0x202, POINT(x,y), injected=inject)
        return SimpleNamespace(guard=guard,controls=controls,step=step,controller=controller,task=task,
                               call=call,begin=begin,decide=decide,click=click,candidate=candidate,buttons=buttons)
    return new


@async_test
async def test_default_confirm_reaches_only_pinned_candidate_and_restores_takeover(make):
    d=make()
    nonce=(await d.begin())["guide_nonce"]
    assert (await d.call("status"))["state"]=="waiting"
    d.click()
    assert not d.guard.interrupted.is_set()
    assert (await d.decide(nonce))["state"]=="guide_confirmed"
    assert d.guard._inline_target is None
    assert (await d.call("execute",snapshot=d.step.snapshot,candidate=d.candidate,guide_nonce=nonce))["state"]=="observed"
    d.controls.run.assert_awaited_once()
    d.guard.mouse_event(0x200, POINT(490,85), injected=False)
    assert d.guard.interrupted.is_set()


@async_test
@pytest.mark.parametrize("action", ["outside","other_capsule","wheel","key","injected_key","away","tangential","move_window","injected","down_only","cross_button"])
async def test_only_real_target_button_down_up_allows_guide(make, action):
    d=make(takeover=False)  # even optional takeover preference cannot bypass Guide
    nonce=(await d.begin())["guide_nonce"]
    guard=d.guard
    if action=="outside":
        with patch("open_computeruse.foreground_guard._root",return_value=7):
            d.click()
    elif action=="other_capsule":
        d.click(580,85)
    elif action=="wheel":
        guard.mouse_event(0x20A,POINT(450,85),injected=False)
    elif action=="key":
        guard.keyboard_event(injected=False)
    elif action=="injected_key":
        guard.keyboard_event(injected=True)
    elif action=="tangential":
        guard.mouse_event(0x200,POINT(100,100),injected=False)
    elif action=="away":
        guard.mouse_event(0x200,POINT(-100,0),injected=False)
    elif action=="move_window":
        guard._capsule_rect=lambda hwnd: (401,40,601,150)
        d.click()
    elif action=="injected":
        d.click(inject=True)
    elif action=="down_only":
        guard.mouse_event(0x201,POINT(450,85),injected=False)
    elif action=="cross_button":
        guard.mouse_event(0x201,POINT(450,85),injected=False)
        guard.mouse_event(0x202,POINT(530,85),injected=False)
    assert (await d.decide(nonce))["state"]=="unavailable"
    assert d.step.reason in ("paused","stale")
    assert guard._inline_target is None
    d.controls.run.assert_not_awaited()


@async_test
@pytest.mark.parametrize("reason", ["stop","pause","timeout","heartbeat","revoked","end","cancel"])
async def test_revocation_timeout_and_cancel_end_scope(make,reason):
    d=make()
    nonce=(await d.begin())["guide_nonce"]
    if reason in ("stop","pause"):
        await d.call(reason)
    elif reason=="end":
        assert (await d.decide(nonce,"end"))["state"]=="guide_ended"
    elif reason=="cancel":
        d.click(530,85)
        assert (await d.decide(nonce,"cancel"))["state"]=="guide_ended"
    elif reason=="revoked":
        d.step.observation_grant=object()
        d.controls.desktop.scopes.valid.return_value=False
        await d.call("status")
    else:
        setattr(d.step,"deadline" if reason=="timeout" else "heartbeat",time.monotonic()-5)
        await d.call("status")
    assert d.guard._inline_target is None
    assert (await d.decide(nonce))["state"]!="guide_confirmed"
    d.controls.run.assert_not_awaited()


@async_test
async def test_missing_or_forged_nonce_and_relocation_cannot_reuse(make):
    d=make()
    nonce=(await d.begin())["guide_nonce"]
    assert (await d.decide("0"*32))["state"]=="unavailable"
    d.click()
    assert (await d.decide(nonce))["state"]=="guide_confirmed"
    d.controls.run.return_value={"state":"locate_failed"}
    assert (await d.call("execute",snapshot=d.step.snapshot,candidate=d.candidate,guide_nonce=nonce))["state"]=="locate_failed"
    second='{"element_ref":"relocated"}'
    # Another candidate on the same snapshot must cross a fresh physical gate.
    nonce2=(await d.begin(second))["guide_nonce"]
    assert nonce2!=nonce
    assert (await d.decide(nonce))["state"]=="unavailable"
    d.guard.mouse_event(0x201, POINT(450,85), injected=False)
    d.guard.mouse_event(0x202, POINT(450,85), injected=False)
    assert (await d.decide(nonce2))["state"]=="guide_confirmed"
    assert (await d.call("execute",snapshot=d.step.snapshot,candidate=second,guide_nonce=nonce))["state"]=="stale"
    assert d.controls.run.await_count==1


@async_test
@pytest.mark.parametrize("case", ["no_nonce","other_candidate","old_snapshot","revoked","bad_geometry","overlap"])
async def test_execute_does_not_bypass_guide_gate(make,case):
    d=make()
    if case in ("bad_geometry","overlap"):
        d.buttons["confirm"]=[0,0,30,30] if case=="bad_geometry" else [500,75,530,90]
        assert (await d.begin())["state"]=="unavailable"
    else:
        nonce=(await d.begin())["guide_nonce"]
        d.click()
        assert (await d.decide(nonce))["state"]=="guide_confirmed"
        if case=="revoked":
            d.step.observation_grant=object()
            d.controls.desktop.scopes.valid.return_value=False
        response=await d.call("execute", snapshot="old" if case=="old_snapshot" else d.step.snapshot,
                              candidate='{"element_ref":"relocated"}' if case=="other_candidate" else d.candidate,
                              guide_nonce=None if case=="no_nonce" else nonce)
        assert response["state"]=="stale"
    assert d.guard._inline_target is None
    d.controls.run.assert_not_awaited()

@async_test
@pytest.mark.parametrize("dpi,allowed", [(96, False),(144, True),(192, True),(384, True)])
async def test_guide_dpi_motion_is_scaled_but_bounded(make, monkeypatch, dpi, allowed):
    import open_computeruse.foreground_guard as fg
    d=make()
    monkeypatch.setattr(fg, "_window_dpi", Mock(return_value=dpi))
    nonce=(await d.begin())["guide_nonce"]
    d.guard.mouse_event(0x200, POINT(100,76), injected=False)
    d.click()
    assert ((await d.decide(nonce))["state"] == "guide_confirmed") is allowed

@async_test
async def test_guide_dpi_change_and_large_detour_never_confirm(make, monkeypatch):
    import open_computeruse.foreground_guard as fg
    d=make()
    monkeypatch.setattr(fg, "_window_dpi", Mock(return_value=384))
    nonce=(await d.begin())["guide_nonce"]
    d.guard.mouse_event(0x200, POINT(100,140), injected=False)
    d.click()
    assert (await d.decide(nonce))["state"]!="guide_confirmed"
    d=make()
    nonce=(await d.begin())["guide_nonce"]
    monkeypatch.setattr(fg, "_window_dpi", Mock(return_value=144))
    d.click()
    assert (await d.decide(nonce))["state"]!="guide_confirmed"
@async_test
@pytest.mark.parametrize("bad", [None, 0, 4000, OSError("DPI unavailable")])
@pytest.mark.parametrize("phase", ["begin", "mouse", "receipt"])
async def test_guide_dpi_unavailable_fails_closed(make, monkeypatch, bad, phase):
    import open_computeruse.foreground_guard as fg
    d=make()
    read = None if bad is None else (Mock(side_effect=bad) if isinstance(bad, Exception) else Mock(return_value=bad))
    if phase == "begin":
        monkeypatch.setattr(fg, "_window_dpi", read)
        assert (await d.begin())["state"] == "unavailable"
        assert d.guard._inline_target is None
        return
    nonce=(await d.begin())["guide_nonce"]
    if phase == "mouse":
        monkeypatch.setattr(fg, "_window_dpi", read)
    d.click()
    if phase == "receipt":
        monkeypatch.setattr(fg, "_window_dpi", read)
    assert (await d.decide(nonce))["state"] != "guide_confirmed"
    d.controls.run.assert_not_awaited()