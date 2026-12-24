"""Synthetic guard inputs only; no real device hooks or UI."""
from ctypes.wintypes import POINT
from unittest.mock import Mock

import pytest

from open_computeruse import foreground_guard as fg


@pytest.fixture
def guard(monkeypatch):
    cursor = [100, 100]
    def read(ptr):
        ptr._obj.x, ptr._obj.y = cursor
        return True
    monkeypatch.setattr(fg, '_cursor', read)
    monkeypatch.setattr(fg, '_dpi', None)
    monkeypatch.setattr(fg, '_foreground', Mock(return_value=42))
    monkeypatch.setattr(fg, '_hit', Mock(return_value=43))
    monkeypatch.setattr(fg, '_root', Mock(return_value=42))
    return fg.ForegroundGuard((0,0,800,600), overlay=False, target_hwnd=7), cursor


def test_modal_confirmation_rebases_to_actual_approval_pointer(guard):
    g, _ = guard
    g.dialog = 42
    g.mouse_event(0x200, POINT(400,320), injected=False)
    g.mouse_event(0x201, POINT(420,350), injected=False)
    assert not g.interrupted.is_set()
    g.dialog = None
    # Same-position event after dismissing the modal is not actual motion.
    g.mouse_event(0x200, POINT(420,350), injected=False)
    assert not g.interrupted.is_set()
    g.mouse_event(0x200, POINT(451,350), injected=False)
    assert g.interrupted.is_set()


def test_dialog_foreground_loss_does_not_mask_input(guard):
    g, _ = guard
    g.dialog = 42
    fg._foreground.return_value = 7
    g.mouse_event(0x200, POINT(350,350), injected=False)
    assert g.interrupted.is_set()


def test_native_dialog_click_elsewhere_is_takeover(guard):
    g, _ = guard
    g.dialog = 42
    fg._root.return_value = 7
    g.mouse_event(0x201, POINT(400,320), injected=False)
    assert g.interrupted.is_set()


def test_guard_start_samples_post_approval_pointer(guard):
    g, cursor = guard
    cursor[:] = [700,400]  # changed before actual hook installation, not during observation
    assert g._sample_initial_pointer()
    g.mouse_event(0x200, POINT(700,400), injected=False)
    assert not g.interrupted.is_set()
    g.mouse_event(0x200, POINT(731,400), injected=False)
    assert g.interrupted.is_set()


def test_keyboard_allowed_only_for_native_dialog_navigation(guard):
    g, _ = guard
    g.dialog = 42
    g.keyboard_event(injected=False, key=0x09, modified=False)
    g.keyboard_event(injected=False, key=0x0D, modified=False)
    assert not g.interrupted.is_set()
    g.dialog = None
    g.keyboard_event(injected=False, key=0x0D, modified=False)
    assert g.interrupted.is_set()


def test_native_dialog_emergency_chord_still_interrupts(guard):
    g, _ = guard
    g.dialog = 42
    g.keyboard_event(injected=False, key=0x7A, modified=True)
    assert g.interrupted.is_set()


def test_initial_observe_post_approval_pointer_not_takeover(guard, monkeypatch):
    from threading import Event
    from time import monotonic
    from types import SimpleNamespace
    from open_computeruse import text_step as ts
    from open_computeruse.target_identity import PinnedTarget
    w = {'hwnd': 7, 'pid': 123, 'thread_id': 456, 'process_started': 132754462123456789,
         'class_name': 'Fixture', 'title': 'Synthetic window', 'process': 'fixture.exe',
         'rect': [0,0,800,600], 'dpi':96}
    pin = PinnedTarget.parse(PinnedTarget.wire_from_window(w), 7)
    _, cursor = guard
    desktop = Mock()
    desktop.observer.foreground_window.return_value = w
    desktop.current.return_value = desktop._same_target.return_value = w
    desktop.observer.focused_element.return_value = {}
    desktop._grant.return_value.observation = {'time':monotonic(), 'element_refs':{}}
    step = ts.Step(SimpleNamespace(desktop=desktop, stopped=Event(), paused=Event(), cancelled=Event()),
                   False, target_identity=pin)
    def authorize(**_):
        assert step.monitor is None
        step.dialog(42, {'risk':'L2'})
        cursor[:] = [400,320]
        step.dialog(None)
        return {'lease':'fixture'}
    desktop.select.side_effect = authorize
    def start(g):
        cursor[:] = [420,350]  # final pre-hook pointer, after authorization
        assert g._sample_initial_pointer()
        g._ok = True
        return g
    monkeypatch.setattr(fg.ForegroundGuard, '__enter__', start)
    monkeypatch.setattr(ts, '_window_monitor_work_rect', lambda _,rect: list(rect))
    def observe(*_, **__):
        step.monitor.mouse_event(0x200, POINT(420,350), injected=False)
        return b'fixture', {'observation':'o1','rect':w['rect']}
    desktop.observe_window.side_effect = observe
    result = step.run(step.observe, 7)
    assert result['state'] == 'planning' and not step.interrupted()
    # Actual movement after admission remains a real takeover, and the
    # subsequent status can distinguish it from generic pause/focus loss.
    step.monitor.mouse_event(0x200, POINT(451,350), injected=False)
    assert step.interrupted() and step.reason == 'paused'
    assert step.receipt['pause_cause'] == 'mouse_motion'


def test_focus_change_not_labelled_human_input(guard):
    from threading import Event
    from types import SimpleNamespace
    from open_computeruse.text_step import Step
    g, _ = guard
    g._ok = True
    s = Step(SimpleNamespace(desktop=Mock(), stopped=Event(), paused=Event(), cancelled=Event()), False)
    s.monitor = g
    g.changed.set()
    assert s.interrupted() and s.reason == 'stale'
    assert 'pause_cause' not in s.receipt


@pytest.mark.parametrize('message', [0x203, 0x20A, 0x20E])
def test_native_modal_mouse_navigation_inside_dialog(guard, message):
    g, _ = guard
    g.dialog = 42
    g.mouse_event(message, POINT(350,350), injected=False)
    assert not g.interrupted.is_set()
    g.dialog = None
    g.mouse_event(0x200, POINT(350,350), injected=False)
    assert not g.interrupted.is_set()


@pytest.mark.parametrize('message', [0x201, 0x203, 0x20A, 0x20E])
def test_native_modal_navigation_outside_dialog_still_interrupts(guard, message):
    g, _ = guard
    g.dialog = 42
    fg._root.return_value = 7
    g.mouse_event(message, POINT(350,350), injected=False)
    assert g.interrupted.is_set()


def test_modal_shift_tab_and_page_navigation(guard):
    g, _ = guard
    g.dialog = 42
    g.keyboard_event(injected=False, key=0xA0, modified=False)
    g.keyboard_event(injected=False, key=0x09, modified=False, shifted=True)
    g.keyboard_event(injected=False, key=0x21, modified=False)
    g.keyboard_event(injected=False, key=0x22, modified=False)
    assert not g.interrupted.is_set()
    g.keyboard_event(injected=False, key=0x0D, modified=False, shifted=True)
    assert g.interrupted.is_set()


def test_inner_guard_pause_category_propagated_to_outer_step(guard):
    from threading import Event
    from types import SimpleNamespace
    from open_computeruse.input_devices import ActionRejected, _guard_ready
    from open_computeruse.text_step import Step
    outer, _ = guard
    outer._ok = True
    step = Step(SimpleNamespace(desktop=Mock(), stopped=Event(), paused=Event(), cancelled=Event()), False)
    step.monitor = outer
    inner = SimpleNamespace(takeover=fg.Takeover(0, 0), healthy=True)
    inner.interrupted = inner.takeover.interrupted
    inner.takeover.mouse(40, 0, injected=False)
    with pytest.raises(ActionRejected):
        step.run(lambda _: _guard_ready(inner, 0), None)
    assert step.reason == 'paused'
    assert step.receipt['pause_cause'] == 'mouse_motion'


def test_pointer_read_failure_is_not_a_verified_mismatch(guard, monkeypatch):
    monkeypatch.setattr(fg, '_cursor', lambda _: False)
    assert fg.pointer_at(100, 100) is None


@pytest.mark.parametrize('match,code,cause', [(None,'foreground_guard_unavailable',None),
                                              (False,'user_takeover','pointer_changed')])
def test_desktop_mouse_verification_reaches_step_without_false_physical_claim(guard, monkeypatch, match, code, cause):
    from threading import Event
    from types import SimpleNamespace
    from open_computeruse import desktop as desk
    from open_computeruse.input_devices import ActionRejected
    from open_computeruse.text_step import Step
    g, _ = guard
    g._ok = True
    backend = Mock()
    backend._send_foreground.side_effect = lambda *_, **kw: kw['verify']()
    s = Step(SimpleNamespace(desktop=backend, stopped=Event(), paused=Event(), cancelled=Event()), False)
    s.monitor = g
    s.position = Mock(return_value=True)  # no real SetPhysicalCursorPos
    monkeypatch.setattr(fg, 'pointer_at', lambda *_: match)
    monkeypatch.setattr(desk, 'physical_dpi_context', __import__('contextlib').nullcontext)
    with pytest.raises(ActionRejected) as denied:
        s.run(lambda _: desk.Desktop._mouse(backend, 'fixture', {'hwnd':7}, 100,100, []), None)
    assert denied.value.code == code and denied.value.pause_cause == cause
    if cause:
        assert s.reason == 'paused' and s.receipt['pause_cause'] == cause
    else:
        assert 'pause_cause' not in s.receipt


@pytest.mark.parametrize('key,modified,shifted', [(0x1B,False,False),(0x7A,True,False),
                                                  (0x09,True,False),(0x0D,False,True)])
def test_dialog_navigation_cannot_consume_emergency_or_other_chords(guard, key, modified, shifted):
    g, _ = guard
    g.dialog = 42
    g.keyboard_event(injected=False, key=key, modified=modified, shifted=shifted)
    assert g.interrupted.is_set()
