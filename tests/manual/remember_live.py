"""Verify persistent permission on a disposable counter with a real local approval."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import time

from text_bar_live import enable_per_monitor_dpi, fixture, hub
from open_computeruse.oauth import default_user_data_dir


def run(root):
    os.environ["GEMINI_MCP_STATE_DIR"] = str(root / "isolated")
    assert default_user_data_dir() == (root / "isolated").resolve()
    grant = default_user_data_dir() / "text-bar-approvals.dpapi"
    generation = secrets.token_hex(16)
    with fixture(root) as hwnd, ThreadPoolExecutor() as worker:
        for i in range(4):
            with hub(root / "profile", interactive=True) as (call, controls):
                task = secrets.token_hex(16)
                job = worker.submit(call, "observe", task, hwnd=hwnd, pixels=False, remember=generation)
                prompted = False
                while not job.done():
                    status = call("status", task)
                    if status["state"] == "waiting":
                        prompted = True
                        if i != 0:
                            call("stop", task)
                            break
                    time.sleep(.12)
                frame = job.result()
                print(i, "local confirmation shown", prompted, "state", frame["state"], "file", grant.exists(), flush=True)
                if i == 0:
                    assert prompted and grant.is_file()
                    call("stop", task)
                    time.sleep(1.5)
                    continue
                if i == 3:
                    assert prompted and not grant.exists()
                    break
                assert frame["state"] == "planning" and grant.is_file() and prompted == (i == 0)
                ref = next(x["element_ref"] for x in frame["view"]["controls"] if x["name"] == "Increment")
                result = call("execute", task, snapshot=frame["snapshot"], candidate=json.dumps({"element_ref": ref}))
                print("confirmed application", result, flush=True)
                assert result["state"] == "observed" and result["changed"]
            if i == 2:
                grant.unlink()
        assert (root / "events").read_text().count("increment") == 2
        print("two clicks, first approval only, revocation verified")


if __name__ == "__main__":
    enable_per_monitor_dpi()
    with TemporaryDirectory() as tmp:
        run(Path(tmp))
