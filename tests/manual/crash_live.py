"""Kill only our isolated test hub after a real click but before receiving the result."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from text_bar_live import enable_per_monitor_dpi, fixture, hub, until, pin_fixture


def server(folder):
    with hub(folder / "profile", folder / "runtime"):
        time.sleep(45)


def crash(folder, hwnd):
    runtime = folder / "runtime"
    child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(folder)])
    try:
        until(lambda: runtime.is_file() and runtime.stat().st_size)
        info = json.loads(runtime.read_text())

        def request(op, task, **values):
            with closing(HTTPConnection("127.0.0.1", info["port"], timeout=12)) as conn:
                conn.request("POST", "/_hub/admin/text-step", json.dumps(dict(op=op, task=task, **values)),
                             {"Authorization": "Bearer " + info["local_token"], "Content-Type": "application/json"})
                return json.loads(conn.getresponse().read())

        task = secrets.token_hex(16)
        result = request("observe_pinned", task, hwnd=hwnd, pixels=False, target_identity=pin_fixture(hwnd))
        ref = next(el["element_ref"] for el in result["view"]["controls"] if el["name"] == "Increment")
        proposal = dict(snapshot=result["snapshot"], candidate=json.dumps({"element_ref": ref}))
        events = folder / "events"
        with ThreadPoolExecutor() as worker:
            future = worker.submit(request, "execute", task, **proposal)
            until(lambda: events.exists() and "increment" in events.read_text())
            assert not future.done()
            child.kill()
            child.wait(timeout=5)
            assert isinstance(future.exception(timeout=5), (HTTPException, OSError))
            print("test hub killed after increment and before reply, connection lost")
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(5)
    with hub(folder / "profile") as (call, controls):
        assert call("execute", task, **proposal)["state"] == "expired"
        time.sleep(1)
        assert events.read_text().count("increment") == 1
        print("same user profile after restart, old snapshot expired, one increment, no replay")


if __name__ == "__main__":
    enable_per_monitor_dpi()
    if len(sys.argv) > 1:
        server(Path(sys.argv[1]))
    else:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with fixture(root) as hwnd:
                crash(root, hwnd)
