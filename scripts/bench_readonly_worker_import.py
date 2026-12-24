"""Synthetic import-only one-shot worker timing. No windows or UIA providers are used."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import queue
import statistics
import subprocess
import sys
import sysconfig
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 10.0
MAX_LINE = 2048


def child() -> int:
    # No application, COM automation, observer constructor, window enumeration,
    # request context or authorization. Exactly two fixed tokens are accepted.
    first = sys.stdin.buffer.readline(16)
    if first not in (b"PRIME\n", b"RUN\n"):
        return 2
    started = time.perf_counter_ns()
    from open_computeruse.background_worker import _FOREGROUND_READS
    from open_computeruse.windows import WindowsObservationError, WindowsObserver, _window_identity
    from open_computeruse.background_uia import dispatch
    from open_computeruse.screen_marks import count_effective_controls
    import_ms = (time.perf_counter_ns() - started) / 1e6
    if first == b"PRIME\n":
        print(json.dumps({"ready": True, "import_ms": import_ms}), flush=True)
        if sys.stdin.buffer.readline(16) != b"RUN\n":
            return 2
    # Fixed fabricated data only. This pure function has no provider call.
    result = count_effective_controls([{"control_type": "Button", "runtime_id": [1], "name": "fixture"}])
    print(json.dumps({"result": result, "import_ms": import_ms}), flush=True)
    return 0


def summary(samples):
    ordered = sorted(samples)
    return {"n": len(ordered), "p50_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(ordered[math.ceil(.95 * len(ordered))-1], 3)}


def sample(warm: bool, cancel: str | None = None):
    from open_computeruse.worker_job import WorkerJob
    if os.name != "nt":
        raise RuntimeError("requires Windows Job verification")
    # Direct interpreter (not a venv launcher), private Job active before the
    # first byte enables the child's import. Child is limited to one process.
    job = WorkerJob(memory_mib=512, process_limit=1)
    process = None
    attached_to_job = False
    lines = queue.Queue(maxsize=4)
    reader = None
    started = time.perf_counter_ns()
    try:
        bootstrap = ("import runpy,sys;sys.path[:0]=list(dict.fromkeys(sys.argv[1:4]));"
                     "del sys.argv[1:4];runpy.run_path(sys.argv.pop(1),run_name='__main__')")
        process = subprocess.Popen([sys._base_executable, "-I", "-B", "-c", bootstrap,
                                    str(ROOT / "src"), sysconfig.get_path("purelib"),
                                    sysconfig.get_path("platlib"), str(__file__), "--child"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        job.add_process(process.pid)
        attached_to_job = True
        attached = time.perf_counter_ns()
        def read_lines():
            try:
                for _ in range(3):
                    line = process.stdout.readline(MAX_LINE + 1)
                    if not line:
                        break
                    lines.put_nowait(line)
            finally:
                lines.put_nowait(b"")
        reader = threading.Thread(target=read_lines, daemon=True)
        reader.start()
        def send(line):
            process.stdin.write(line); process.stdin.flush()
        def receive():
            line = lines.get(timeout=TIMEOUT)
            if not line or len(line) > MAX_LINE:
                raise RuntimeError("invalid fixture reply")
            value = json.loads(line)
            if not isinstance(value, dict):
                raise RuntimeError("invalid fixture reply")
            return value
        if cancel == "before_import":
            return {"cancel": cancel, "no_request": True}
        if warm:
            send(b"PRIME\n")
            ready = receive()
            if ready.get("ready") is not True:
                raise RuntimeError("prewarm not confirmed")
            ready_ns = time.perf_counter_ns()
            if cancel == "after_import":
                return {"cancel": cancel, "no_request": True}
        else:
            ready_ns = attached
        triggered = time.perf_counter_ns()
        send(b"RUN\n")
        result = receive()
        finished = time.perf_counter_ns()
        if result.get("result") != 1 or process.wait(timeout=TIMEOUT) != 0:
            raise RuntimeError("synthetic result mismatch")
        return {"warm": warm,
                "startup_attach_ms": (attached-started)/1e6,
                "ready_from_spawn_ms": (ready_ns-started)/1e6,
                "trigger_to_result_ms": (finished-triggered)/1e6,
                "total_from_spawn_ms": (finished-started)/1e6,
                "import_ms": result["import_ms"], "result": result["result"]}
    finally:
        # Never keep a prestaged or completed child. A failed job retirement
        # aborts the benchmark instead of allowing another process to start.
        confirmed = False
        try:
            if process is not None and process.poll() is None:
                if attached_to_job: job.terminate()
                else: process.kill()  # still awaiting the first fixed token; never imported
            confirmed = job.wait_for_exit(3.0)
            if process is not None:
                process.wait(timeout=3.0)
        finally:
            job.stop()
            if process is not None:
                for pipe in (process.stdin, process.stdout):
                    if pipe is not None:
                        pipe.close()
            if reader is not None:
                reader.join(timeout=1.0)
        if not confirmed or (reader is not None and reader.is_alive()):
            raise RuntimeError("fixture Job retirement unconfirmed; abort")


def run(reps):
    if not 1 <= reps <= 20:
        raise ValueError("bounded repetition count")
    cancellation = [sample(False, "before_import"), sample(True, "after_import")]
    samples = {"cold": [], "warm": []}
    for n in range(reps):
        for warm in ((False, True) if n % 2 == 0 else (True, False)):
            samples["warm" if warm else "cold"].append(sample(warm))
            time.sleep(.15)
    fields = ("startup_attach_ms", "ready_from_spawn_ms", "trigger_to_result_ms", "total_from_spawn_ms", "import_ms")
    return {"scope": "synthetic fixed-data import only, no real UIA/read/provider/window", "python": sys.version,
            "reps_per_arm": reps, "cancellation_no_request": cancellation,
            "summary": {arm: {field: summary([s[field] for s in rows]) for field in fields} for arm,rows in samples.items()},
            "samples": samples}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", action="store_true")
    parser.add_argument("--reps", type=int, default=12)
    args = parser.parse_args()
    if args.child:
        raise SystemExit(child())
    sys.path.insert(0, str(ROOT / "src"))
    print(json.dumps(run(args.reps), indent=2))
