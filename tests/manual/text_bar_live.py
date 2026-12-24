"""Windows-only. Run from the repository root on an idle interactive desktop."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import ctypes
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time

import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from desktop_smoke import Client
from open_computeruse.core import Controls
from open_computeruse.server import create_app
from open_computeruse.state import LocalState
from open_computeruse.windows import enable_per_monitor_dpi, _eligible_window
from open_computeruse.target_identity import PinnedTarget


def pin_fixture(hwnd):
    return PinnedTarget.wire_from_window(_eligible_window(hwnd))


def until(predicate, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.02)
    raise TimeoutError("Fixture did not reach its expected state")


@contextmanager
def fixture(folder, *, reuse=False):
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    exe = folder / "StepFixture.exe"
    if not reuse:
        subprocess.run([str(csc), "/nologo", "/codepage:65001", "/target:winexe", "/platform:x64", f"/out:{exe}",
                        str(Path(__file__).with_name("StepFixture.cs"))], check=True)
    for marker in ("hwnd", "command"):
        (folder / marker).unlink(missing_ok=True)
    process = subprocess.Popen([str(exe), str(folder)])
    try:
        until(lambda: (folder / "hwnd").is_file() and (folder / "hwnd").stat().st_size)
        hwnd = int((folder / "hwnd").read_text())
        until(lambda: ctypes.windll.user32.GetForegroundWindow() == hwnd, timeout=25)
        time.sleep(.35)
        yield hwnd
    finally:
        (folder / "command").write_text("close")
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=3)


@contextmanager
def hub(folder, runtime=None, interactive=False):
    # The fixture can approve its own test window only in this disposable profile.
    state = LocalState(folder, startup_config={"tool_profile": "gemini_v1_full", "approval_mode": "interactive" if interactive else "scope_only", "approval_scopes": {"window_grants": True}})
    state.initialize()
    token = secrets.token_urlsafe(32)
    controls = Controls(state, coordination_db_path=folder / "coordination.db")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        app = create_app(state, controls, port=port, hub_local_token=token,
                         oauth_clients_path=folder / "clients.json", oauth_access_tokens_path=folder / "access.json")
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        until(lambda: server.started)

        def call(op, task, **fields):
            with closing(HTTPConnection("127.0.0.1", port, timeout=38)) as conn:
                conn.request("POST", "/_hub/admin/text-step", json.dumps(dict(op=op, task=task, **fields)),
                             {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                response = conn.getresponse()
                assert response.status == 200, response.status
                return json.loads(response.read())

        call.port = port
        if runtime:
            runtime.write_text(json.dumps({"port": port, "local_token": token}))
        try:
            yield call, controls
        finally:
            server.should_exit = True
            thread.join(5)
            controls.shutdown()


def run(folder, hwnd, call, controls):
    def observe():
        task = secrets.token_hex(16)
        result = call("observe_pinned", task, hwnd=hwnd, pixels=True, target_identity=pin_fixture(hwnd))
        assert result["state"] == "planning", result
        view = result["view"]
        assert view["jpeg"]
        ref = next(e["element_ref"] for e in view["controls"] if e["name"] == "Increment")
        return task, dict(snapshot=result["snapshot"], candidate=json.dumps({"element_ref": ref}))

    events = folder / "events"
    task, proposal = observe()
    result = call("execute", task, **proposal)
    print("click", result, flush=True)
    assert result["state"] == "observed" and result["fresh"] and result["changed"]
    assert events.read_text().count("increment") == 1
    assert call("execute", task, **proposal)["state"] == "finished"
    for change in ("focus", "resize", "away"):
        task, proposal = observe()
        (folder / "command").write_text(change)
        if change == "away":
            until(lambda: ctypes.windll.user32.GetForegroundWindow() != hwnd)
            until(lambda: ctypes.windll.user32.GetForegroundWindow() == hwnd)
        else:
            time.sleep(.35)
        result = call("execute", task, **proposal)
        print(change, result, flush=True)
        assert result["state"] == "stale"
    assert events.read_text().count("increment") == 1
    task, proposal = observe()
    other = Client(call.port, controls.state.token())
    other.tool("agent_register", action="register", agent_id="other", client_type="other")
    assert other.tool("hub_lock", action="acquire", resource="foreground_input", ttl_s=30)["ok"]
    result = call("execute", task, **proposal)
    print("contender", result, flush=True)
    assert result["state"] == "busy"
    other.tool("hub_lock", action="release", resource="foreground_input")
    task, proposal = observe()
    with ThreadPoolExecutor() as pool:
        moving = pool.submit(call, "execute", task, **proposal)
        until(lambda: controls.hub.lock_status(resource="foreground_input")["count"] == 1)
        blocked = other.tool("hub_lock", action="acquire", resource="foreground_input", ttl_s=15)
        print("second client", blocked.get("error_code"), moving.result(), flush=True)
        assert blocked.get("error_code") == "LOCK_HELD" and moving.result()["state"] == "observed"
        assert events.read_text().count("increment") == 2
    other.request("DELETE")
    task, proposal = observe()
    proposal["candidate"] = json.dumps({"drag": [100, 700, 900, 700]})
    with ThreadPoolExecutor() as pool:
        moving = pool.submit(call, "execute", task, **proposal)
        until(lambda: "drag" in events.read_text() or moving.done())
        if moving.done():
            raise AssertionError(moving.result())
        start = time.monotonic()
        stop = call("stop", task)
        stop_ms = round((time.monotonic() - start) * 1000)
        print("stop", stop, stop_ms, "ms", moving.result(), flush=True)
    assert stop["state"] == "stopped"
    until(lambda: "up" in events.read_text())
    lines = events.read_text().splitlines()
    assert lines[-1].endswith("up")
    assert not any(ctypes.windll.user32.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4, 16, 17, 18))
    time.sleep(.4)
    assert events.read_text().splitlines() == lines
    print("events", lines[:3], lines[-2:], "no held input or later action", flush=True)
    return task, proposal


if __name__ == "__main__":
    enable_per_monitor_dpi()
    with TemporaryDirectory() as temp:
        root = Path(temp)
        with fixture(root) as hwnd:
            with hub(root / "profile") as (call, controls):
                task, proposal = run(root, hwnd, call, controls)
            with hub(root / "profile") as (call, controls):
                assert call("execute", task, **proposal)["state"] == "expired"
                print("restarted hub refused the old task")
