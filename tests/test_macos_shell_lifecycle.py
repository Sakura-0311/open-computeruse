"""Offline synthetic Darwin shell lifecycle tests; no commands or signals run."""
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from open_computeruse import full_access_shell as shell
from open_computeruse.input_devices import ActionRejected


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    pool = shell.MacShellPool((), memory_mib=1024, process_limit=16,
                             default_timeout=3, max_timeout=5)
    out, err = shell._MacOutput(), shell._MacOutput()
    proc = SimpleNamespace(pid=123456, stdout=BytesIO(), stderr=BytesIO(), returncode=0)
    events = []
    clock = [0.]
    proc.wait = lambda timeout: events.append(("wait", timeout))
    monitor = SimpleNamespace(exited=False, open_fds={1, 2}, outputs={1: out, 2: err})
    hook = [lambda: None]

    def poll(timeout):
        clock[0] += max(timeout, 0.025)
        hook[0]()
        out.append(b"a" * 16384)
        if any(event[0] == "signal" for event in events):
            monitor.open_fds.clear()
    monitor.poll = poll
    monitor.close = lambda: events.append(("monitor-close",))

    def killpg(pid, sig):
        assert pid == proc.pid
        if sig == 0:
            raise ProcessLookupError()
        assert not any(e[0] == "wait" for e in events)
        events.append(("signal", sig))

    monkeypatch.setattr(shell.select, "kqueue", object(), raising=False)
    monkeypatch.setattr(shell.os, "killpg", killpg, raising=False)
    # SIGKILL is absent on Windows; this fixture mocks every signal delivery.
    monkeypatch.setattr(shell.signal, "SIGKILL", getattr(shell.signal, "SIGKILL", 9), raising=False)
    monkeypatch.setattr(shell.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(shell, "_MacProcessMonitor", lambda proc: monitor)
    monkeypatch.setattr(shell, "is_protected_directory", lambda p: False)
    with patch.object(shell.subprocess, "Popen", return_value=proc) as start:
        yield SimpleNamespace(pool=pool, proc=proc, start=start, hook=hook,
                              monitor=monitor, events=events, out=out, clock=clock,
                              run=lambda live=lambda: True, timeout=None: pool.run(
                                  "task", "zsh", "synthetic-only", tmp_path, timeout, live))


def test_preflight_revoke_does_not_spawn(fixture):
    with pytest.raises(ActionRejected) as e:
        fixture.run(live=lambda: False)
    assert e.value.code == "operation_cancelled"
    fixture.start.assert_not_called()


@pytest.mark.parametrize("timeout", [0, 6])
def test_timeout_bounds(fixture, timeout):
    with pytest.raises(ActionRejected) as e:
        fixture.run(timeout=timeout)
    assert e.value.code == "shell_input_invalid"
    fixture.start.assert_not_called()


@pytest.mark.parametrize("revoke", ["end", "stop", "live"])
def test_active_revocation_signals_only_registered_group(fixture, revoke):
    permitted = [True]
    def revoke_now():
        if any(event[0] == "signal" for event in fixture.events):
            return
        if revoke == "end":
            fixture.pool.end_task("different task")
            assert not fixture.events
            fixture.pool.end_task("task")
        elif revoke == "stop":
            fixture.pool.stop()
        else:
            permitted[0] = False
    fixture.hook[0] = revoke_now
    with pytest.raises(ActionRejected) as e:
        fixture.run(live=lambda: permitted[0])
    assert e.value.code == "action_outcome_unknown"
    assert [event[0] for event in fixture.events].count("signal") == 1
    assert fixture.events[0][0] == "signal"
    assert fixture.events[1][0] == "wait"
    assert fixture.pool._current is None


def test_success_cleans_group_and_bounds_output(fixture):
    def complete():
        if fixture.clock[0] >= 1:
            fixture.monitor.exited = True
    fixture.hook[0] = complete
    result = fixture.run()
    assert result["engine"] == "zsh"
    assert result["exit_code"] == 0
    assert result["truncated"] is True
    assert len(result["stdout"]) == shell._OUTPUT_BYTES
    assert fixture.events[0][0] == "signal"
    args, kwargs = fixture.start.call_args
    assert args[0] == ["/bin/zsh", "-lc", "synthetic-only"]
    assert kwargs["start_new_session"] is True
    assert kwargs["env"]["LC_ALL"] == "en_US.UTF-8"


def test_default_timeout_is_enforced(fixture):
    with pytest.raises(ActionRejected) as e:
        fixture.run()
    assert e.value.code == "shell_timeout"
    assert 3 <= fixture.clock[0] < 3.1
    assert fixture.events[0][0] == "signal"


def test_uncertain_cleanup_blocks_new_commands(fixture, monkeypatch):
    def denied(pid, sig):
        raise PermissionError()
    monkeypatch.setattr(shell.os, "killpg", denied)
    fixture.monitor.exited = True
    with pytest.raises(ActionRejected) as e:
        fixture.run()
    assert e.value.code == "action_outcome_unknown"
    assert fixture.pool._stopped
    fixture.start.assert_called_once()
    with pytest.raises(ActionRejected) as e:
        fixture.run()
    assert e.value.code == "operation_cancelled"
    fixture.start.assert_called_once()


def test_monitor_synthetic_kqueue_and_bounded_reads(monkeypatch):
    from collections import deque
    # Every native operation is mocked, including event registration and reads.
    queue = SimpleNamespace()
    registered = []
    pending = deque()
    values = {"KQ_FILTER_READ": -1, "KQ_FILTER_PROC": -5, "KQ_EV_ADD": 1,
              "KQ_EV_ONESHOT": 16, "KQ_NOTE_EXIT": 0x80000000,
              "KQ_EV_ERROR": 0x4000, "KQ_EV_DELETE": 2}
    for key, value in values.items():
        monkeypatch.setattr(shell.select, key, value, raising=False)
    def control(events, max_events, timeout=0):
        if events is not None:
            registered.extend(events)
            return []
        return [pending.popleft()] if pending else []
    queue.control = control
    queue.close = lambda: None
    monkeypatch.setattr(shell.select, "kqueue", lambda: queue, raising=False)
    monkeypatch.setattr(shell.select, "kevent", lambda ident, **kw: SimpleNamespace(ident=ident, **kw), raising=False)
    monkeypatch.setattr(shell.os, "set_blocking", lambda fd, value: None)
    data = deque([b"x" * 16384] * 10 + [b"", b""])
    def read(fd, count):
        assert fd in (11, 12) and count == 16384
        return data.popleft()
    monkeypatch.setattr(shell.os, "read", read)
    proc = SimpleNamespace(pid=4321, stdout=SimpleNamespace(fileno=lambda:11),
                           stderr=SimpleNamespace(fileno=lambda:12))
    mon = shell._MacProcessMonitor(proc)
    assert len(registered) == 3
    assert registered[2].ident == proc.pid
    for fd in [11] * 11 + [12]:
        pending.append(SimpleNamespace(ident=fd, filter=-1, flags=0))
        mon.poll(0.025)
    assert not mon.open_fds
    assert len(mon.outputs[11].data) == shell._OUTPUT_BYTES
    assert mon.outputs[11].truncated
    assert not mon.exited
    pending.append(SimpleNamespace(ident=proc.pid, filter=-5, flags=0))
    mon.poll(0.025)
    assert mon.exited
    mon.close()
