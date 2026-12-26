"""Local-only app launch, revocation and stop. No user apps, permissions or screenshots."""
import asyncio
from contextlib import nullcontext
import json
import os
from pathlib import Path
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from open_computeruse import oauth, sidekick_apps as apps, text_step as ts, windows
from open_computeruse.foreground_guard import ForegroundGuard, Takeover
from open_computeruse.target_identity import PinnedTarget, parse_pinned_observe

REV = "b" * 32
TASK = "a" * 32


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.setattr(oauth, "default_user_data_dir", lambda: tmp_path)
    desktop = Mock(full_access=None, application_revision=3)
    desktop.scopes.enabled = False
    desktop._app_remembered.return_value = False
    desktop.scopes.valid.return_value = True
    hub = Mock()
    hub.deliver_foreground.side_effect = lambda owner, session, send: send()
    return NS(stopped=Event(), cancelled=Event(), paused=Event(), desktop=desktop, hub=hub)


def settings(**changes):
    data = dict(Enabled=True, DirectControl=True, DirectRevision=REV)
    data.update(changes)
    (oauth.default_user_data_dir() / "sidekick-settings.json").write_text(json.dumps(data), encoding="utf-8")


def observe():
    pin = PinnedTarget.wire_from_window(dict(hwnd=1, pid=2, thread_id=3, class_name="Demo",
                                             title="Test", process_started=12345))
    return dict(task=TASK, op="observe_pinned", pixels=False, guide_required=False, hwnd=1,
                capsule_hwnd=12, target_identity=pin)


def test_guide_default_even_for_legacy_opt_out(machine):
    async def run():
        frames = ts.TextSteps(machine)
        async def observe_frame(*args, **kwargs):
            return {"state": "planning"}
        machine.run = observe_frame
        request = observe()
        await frames.handle(request)
        assert frames.active[TASK].guide_required
        await frames.handle(dict(op="stop", task=TASK))
        request.update(task="c"*32, direct_revision=REV)
        assert (await frames.handle(request))["state"] == "rejected"
        settings()
        request.update(task="d"*32)
        await frames.handle(request)
        assert not frames.active[request["task"]].guide_required
        await frames.handle(dict(op="stop", task=request["task"]))
    asyncio.run(run())


@pytest.mark.parametrize("extra", [dict(code="abc", instruction="type"), dict(pixels=True),
                                   dict(guide_required=True), dict(capsule_hwnd=0), dict(direct_revision=True)])
def test_direct_never_flows_to_paired_agent_or_invalid_window(extra):
    command = dict(observe(), direct_revision=REV)
    assert parse_pinned_observe(command)
    command.update(extra)
    assert not parse_pinned_observe(command)


@pytest.mark.parametrize("change", ["off", "master", "revision", "grant", "esc", "focus", "stop"])
def test_change_inside_commit_barrier_never_delivers(machine, change):
    settings()
    step = ts.Step(machine, False, takeover_pause=False)
    step.direct_revision = REV
    step.observation_grant = {"approved": True}
    step.window, step.lease = {}, "local"
    step.focus = lambda: ("edit", 7)
    step.focused = step.focus()
    takeover = Takeover(0, 0)
    step.monitor = NS(healthy=True, takeover=takeover, interrupted=takeover.interrupted,
                      changed=Event(), focus_dirty=Event())
    def final_check(owner, session, send):
        if change == "off":
            settings(DirectControl=False)
        elif change == "master":
            settings(Enabled=False)
        elif change == "revision":
            settings(DirectRevision="c"*32)
        elif change == "grant":
            machine.desktop.scopes.valid.return_value = False
        elif change == "esc":
            ForegroundGuard.keyboard_event(step.monitor, injected=False, key=0x1B)
        elif change == "focus":
            step.monitor.focus_dirty.set()
        elif change == "stop":
            machine.stopped.set()
        return send()
    machine.hub.deliver_foreground.side_effect = final_check
    send = Mock()
    with pytest.raises(ts.ActionRejected):
        step.commit(send)
    send.assert_not_called()
    assert not step.dispatched
    if change in ("esc", "stop"):
        assert step.reason == "stopped"
    else:
        assert step.receipt["stale_cause"] == ("focus_changed" if change == "focus" else "grant_revoked")


@pytest.fixture
def launch(machine, tmp_path, monkeypatch):
    step = ts.Step(machine, False)
    image = tmp_path / "Weixin.exe"
    image.touch()
    app = apps.apps.InstalledApp("Weixin", image, "a"*64)
    monkeypatch.setattr(apps, "operator_token_accepted", lambda: True)
    monkeypatch.setattr(apps, "_hidden_main", Mock(return_value=None))
    monkeypatch.setattr(apps, "_shell_item", Mock(return_value=None))
    monkeypatch.setattr(apps, "resolve", Mock(return_value=app))
    monkeypatch.setattr(apps, "pin_launch_executable", lambda path: nullcontext())
    monkeypatch.setattr(apps.apps, "validate_installed_app", Mock())
    start = Mock()
    monkeypatch.setattr(apps, "subprocess", NS(Popen=start, DEVNULL=-3))
    return step, app, start


@pytest.mark.parametrize("name", ["cmd", "PowerShell.exe", "open x /c", "微信.lnk", r"D:\x.exe", "a.exe --arg=1"])
def test_no_shell_or_path_from_free_text(name):
    assert not apps.aliases(name)


@pytest.mark.parametrize("outcome", ["missing", "ambiguous", "timeout"])
def test_lookup_failure_is_not_a_picker_timeout(launch, outcome):
    step, _, start = launch
    apps.resolve.return_value = None
    apps.resolve.side_effect = {"missing": None, "ambiguous": apps.AmbiguousApp, "timeout": TimeoutError}[outcome]
    assert apps.launch(step, "微信")["state"] == {
        "missing": "pick_not_found", "ambiguous": "pick_ambiguous", "timeout": "pick_scan_timeout"}[outcome]
    start.assert_not_called()
    step.desktop.approve.assert_not_called()


@pytest.mark.parametrize("mode", ["ask", "remembered", "scoped", "revoke", "deny", "stop", "mutated"])
def test_launch_gates_and_identity(launch, mode):
    step, app, start = launch
    desktop = step.desktop
    settings()
    if mode != "ask":
        step.direct_revision = REV
    desktop._app_remembered.return_value = mode in ("ask", "remembered")
    desktop.scopes.enabled = mode == "scoped"
    if mode == "revoke":
        desktop.approve.side_effect = lambda *a, **kw: settings(DirectControl=False)
    if mode == "deny":
        desktop.approve.side_effect = ts.ActionRejected("denied")
    if mode == "stop":
        desktop.approve.side_effect = lambda *a, **kw: step.controls.stopped.set()
    if mode == "mutated":
        apps.apps.validate_installed_app.side_effect = ValueError("image changed")
    if mode in ("stop", "deny", "revoke"):
        with pytest.raises(ts.ActionRejected):
            step.run(lambda name: apps.launch(step, name), "微信")
        start.assert_not_called()
        return
    state = step.run(lambda name: apps.launch(step, name), "微信")
    if mode == "mutated":
        assert state["state"] == "pick_launch_failed"
        start.assert_not_called()
        return
    assert state == {"state": "launched", "image": str(app.path)}
    desktop.require_scope.assert_called_once_with("app_launch")
    assert start.call_count == 1 and start.call_args.args == ([str(app.path)],)
    assert start.call_args.kwargs["shell"] is False
    if mode == "ask":
        assert desktop.approve.call_args.kwargs["require_confirmation"] is True
    else:
        desktop.approve.assert_not_called()
    if mode == "scoped":
        assert desktop._authorize_scope.call_args.kwargs["risk"] == "L3"
    desktop.observe_window.assert_not_called()


@pytest.mark.parametrize("stale", [False, True])
def test_hidden_tray_revalidated_before_restore(launch, monkeypatch, stale):
    step, _, start = launch
    hidden = (33, 45, 56, 123, ("微信", "Class"))
    apps._hidden_main.side_effect = [hidden, None if stale else hidden]
    show = Mock(return_value=True)
    monkeypatch.setattr(windows, "_show_window", show, raising=False)
    result = apps.launch(step, "微信")
    assert result["state"] == ("pick_stale" if stale else "launched")
    if stale:
        show.assert_not_called()
    else:
        show.assert_called_once_with(33, 9)
    start.assert_not_called()


@pytest.mark.skipif(os.name != "nt", reason="Windows app admission")
def test_retired_launch_never_dispatches(machine, launch):
    async def run():
        frames = ts.TextSteps(machine)
        prepare = dict(op="prepare_app", task=TASK, name="微信")
        assert (await frames.handle(prepare))["state"] == "ready"
        assert (await frames.handle(dict(op="stop", task=TASK)))["state"] == "stopped"
        assert (await frames.handle(prepare))["state"] == "busy"
        assert (await frames.handle(dict(op="launch_app", task=TASK)))["state"] == "stopped"
    asyncio.run(run())
    launch[-1].assert_not_called()


@pytest.mark.parametrize("source", ["running", "registry", "menu", "desktop", "installed", "fixed"])
def test_alias_resolution_and_duplicate_sources(monkeypatch, tmp_path, source):
    image = tmp_path / "Weixin.exe"
    image.touch()
    link = tmp_path / "微信.lnk"
    monkeypatch.setattr(apps, "_running", lambda *args: [image] if source == "running" else [])
    monkeypatch.setattr(apps.apps, "_registry_entries", lambda: [("Weixin.exe", image)] if source == "registry" else [])
    monkeypatch.setattr(apps.apps, "_menu_shortcuts", lambda: [link, link] if source == "menu" else [])
    monkeypatch.setattr(apps, "_desktop_links", lambda: [link] if source == "desktop" else [])
    monkeypatch.setattr(apps, "_installed", lambda *args: [image] if source == "installed" else [])
    monkeypatch.setattr(apps, "_known_locations", lambda *args: [image] if source == "fixed" else [])
    monkeypatch.setattr(apps, "_link_executable", lambda file: image)
    monkeypatch.setattr(apps.apps, "_local_program_folder", lambda path: True)
    monkeypatch.setattr(apps.apps, "_safe_identity", lambda path: (path, "a"*64))
    monkeypatch.setattr(apps.apps, "_version_identity", lambda path: (path.name, "", ""))
    assert apps.resolve("微信", lambda: None).path == image
    other = tmp_path / "WeChat.exe"
    other.touch()
    monkeypatch.setattr(apps, "_running", lambda *args: [image, other])
    with pytest.raises(apps.AmbiguousApp):
        apps.resolve("微信", lambda: None)


@pytest.mark.skipif(os.name != "nt", reason="Windows drive layouts")
def test_public_desktop_and_non_system_volume(tmp_path, monkeypatch):
    public = tmp_path / "public"
    public.mkdir()
    (public / "微信.lnk").touch()
    monkeypatch.setattr(apps, "_folder", lambda csidl: public if csidl == 0x19 else None)
    assert list(apps._desktop_links()) == [public / "微信.lnk"]
    monkeypatch.setattr(apps.apps, "_kernel", NS(GetLogicalDrives=lambda: 1 << 3))
    monkeypatch.setattr(apps.apps, "_drive_type", lambda root: 3)
    locations = set(apps._known_locations(apps.aliases("微信"), lambda: None))
    assert Path(r"D:\Program Files\Tencent\Weixin\Weixin.exe") in locations


@pytest.mark.parametrize("changed", [True, False])
def test_shell_item_is_pinned_and_revalidated(launch, tmp_path, changed):
    step, app, start = launch
    apps.resolve.return_value = None
    item = apps.ShellItem(123, 456, (1, 2), "微信", app, tmp_path / "微信.lnk")
    apps._shell_item.side_effect = [item, None if changed else item]
    result = apps.launch(step, "微信")
    assert result["state"] == ("pick_stale" if changed else "launched")
    assert apps._shell_item.call_args.args[2] is item
    assert step.desktop.approve.call_args.kwargs["risk"] == "L3"
    start.assert_not_called()


@pytest.mark.skipif(os.name != "nt", reason="Windows app admission")
def test_launch_frame_is_one_shot_and_no_observation(machine, launch):
    async def run():
        async def dispatch(name, risk, call, *args, **kw):
            assert name == "text_bar_launch_app"
            return call(*args)
        machine.run = dispatch
        frames = ts.TextSteps(machine)
        ready = await frames.handle(dict(op="prepare_app", task=TASK, name="微信"))
        assert ready["state"] == "ready"
        result = await frames.handle(dict(op="launch_app", task=TASK))
        assert result["state"] == "launched"
        assert (await frames.handle(dict(op="launch_app", task=TASK)))["state"] == "finished"
        ack = await frames.handle(dict(op="stop", task=TASK))
        assert ack["state"] == "stopped" and not ack["unknown"]
    asyncio.run(run())
    launch[-1].assert_called_once()
    machine.desktop.observe_window.assert_not_called()
