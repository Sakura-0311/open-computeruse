from threading import RLock, Event
from types import SimpleNamespace as Obj
from unittest.mock import Mock
import pytest

from open_computeruse import foreground_guard as fg, desktop, semantic_policy as policy


def guard():
    g = fg.ForegroundGuard.__new__(fg.ForegroundGuard)
    g._inline_lock = RLock()
    g._inline_target = g._guide_rects = g.dialog = g.capsule_hwnd = None
    g.takeover = fg.Takeover(0, 0)
    g.takeover_pause = False
    g.target_hwnd = 5
    g.changed = Event()
    return g


def test_no_takeover():
    g = guard()
    for msg in (0x200, 0x200):
        g.mouse_event(msg, Obj(x=100, y=200), injected=False)
    assert g.takeover.origin == (100, 200)
    assert not g.takeover.interrupted.is_set()


def test_click_or_key_still_interrupts():
    g = guard()
    g.keyboard_event(key=65, injected=False)
    assert g.takeover.interrupted.is_set()
    g = guard()
    g.mouse_event(0x201, Obj(x=100,y=200), injected=False)
    assert g.takeover.interrupted.is_set()


def test_physical_escape():
    g = guard()
    g.keyboard_event(key=27, injected=False)
    assert g.takeover.interrupted.is_set() and g.takeover.reason == "escape"


def test_foreground_change():
    g = guard()
    g.window_event(3, 6, 0)
    assert g.changed.is_set() and g.stale_cause == "foreground_changed"


@pytest.mark.parametrize("pause,positions,error", [
    (False, [False, True], None), (False, [False, False, True], None),
    (False, [False]*3, "input_not_delivered"), (True, [False], "user_takeover"),
])
def test_pointer(monkeypatch, pause, positions, error):
    step = Mock(takeover_pause=pause)
    api = Mock()
    monkeypatch.setattr(desktop, "user32", api)
    monkeypatch.setattr(fg, "pointer_at", Mock(side_effect=positions))
    service, confirm, click = Mock(), Mock(return_value=True), Mock()

    def send(*args, verify, commit):
        verify()
        click()

    service._send_foreground = send
    token = fg.current_step.set(step)
    try:
        def run():
            desktop.Desktop._mouse(service, "lease", {}, 42, 80, [], confirm)
        if error:
            with pytest.raises(desktop.ActionRejected) as exc:
                run()
            assert exc.value.code == error
            click.assert_not_called()
        else:
            run()
            click.assert_called_once()
            assert confirm.call_count == 3
            assert step.monitor.takeover.origin == (42, 80)
        assert api.SetPhysicalCursorPos.call_count == len(positions)-1
    finally:
        fg.current_step.reset(token)


def test_named_only():
    w = dict(process="WeChat.exe", title="微信消息")
    assert not policy.trusted_window_context(w)
    token = fg.current_step.set(Obj(fluent_named=True, target_identity=Mock()))
    try:
        assert not policy.trusted_window_context(w)
        assert not policy.trusted_window_context(dict(w, is_pwd=True))
        for proc in ("cmd", "taskmgr", "powershell", "keepassxc", "bitwarden", "1password", "regedit"):
            assert not policy.trusted_window_context(dict(w, process=proc+".exe"))
        for title in ("删除", "支付", "转账", "卸载", "关机", "发送", "提交", "密码"):
            assert not policy.trusted_window_context(dict(w, title=title))
    finally:
        fg.current_step.reset(token)


def test_named_click_scope():
    window = dict(process="QQ.exe", title="聊天")
    leaf = dict(runtime_id=[7], name="搜索", automation_id="find", enabled=True,
                offscreen=False, password=False, control_type="Button")

    def risk(**changes):
        return desktop.Desktop._trusted_pointer_risk(Mock(), window, [dict(leaf, **changes)], None)

    assert risk() == "sensitive_actions"
    token = fg.current_step.set(Obj(fluent_named=True, target_identity=Mock()))
    try:
        assert risk() == "sensitive_actions"
        assert risk(is_pwd=True)
        assert risk(password=True)
        for label in ("删除", "支付", "转账", "卸载", "关机", "发送", "提交"):
            assert risk(name=label)
    finally:
        fg.current_step.reset(token)
