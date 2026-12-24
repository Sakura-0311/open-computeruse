"""Synthetic-only transport A/B. No screen capture, network, or service access.

Run from this checkout with a Pillow 13.0.0 interpreter:
    python -B scripts/bench_large_frame_thumbnail.py --reps 7 --memory-reps 2
Windows memory samples use fresh processes and PeakWorkingSet64.
"""
from argparse import ArgumentParser
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from PIL import Image, ImageDraw
from open_computeruse import image_encoding as enc
from open_computeruse.phase_timing import capture_profile


@contextmanager
def flag(enabled):
    previous = os.environ.get(enc._LARGE_FRAME_ENV)
    os.environ[enc._LARGE_FRAME_ENV] = str(int(enabled))
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(enc._LARGE_FRAME_ENV, None)
        else:
            os.environ[enc._LARGE_FRAME_ENV] = previous


def fixture(width, height, kind):
    with Image.new("RGB", (width, height), "white") as image:
        draw = ImageDraw.Draw(image)
        if kind == "text":
            for y in range(30, height-30, 18):
                for x in range(20, width-20, 14):
                    if (y*31+x*17) % 5:
                        draw.rectangle((x, y, x+9, y+11), fill=(20, 40, 70))
        elif kind == "flat":
            draw.rectangle((0, 0, width, height), fill=(245, 247, 250))
            for y in range(40, height-30, 90):
                draw.rectangle((20, y, width-10, y+24), fill=(32, 110, 220))
        else:
            rng = random.Random(42)
            with Image.frombytes("RGB", (128, 128), rng.randbytes(128*128*3)) as tile:
                for y in range(0, height, 128):
                    for x in range(0, width, 128):
                        image.paste(tile, (x, y))
        with BytesIO() as out:
            image.save(out, "PNG", compress_level=3)
            return out.getvalue()


def measured(data, enabled):
    with flag(enabled), capture_profile() as profile:
        start = time.perf_counter()
        result = enc.encode_capture_auto(data, 80, 1280)
        elapsed = (time.perf_counter() - start) * 1000
    return result, elapsed, profile.milliseconds()


def summary(values):
    ordered = sorted(values)
    return {
        "p50": round(statistics.median(ordered), 3),
        "p95": round(ordered[round(0.95*(len(ordered)-1))], 3),
        "samples": [round(x, 3) for x in values],
    }


def child():
    stream = sys.stdin.buffer
    length = int(stream.readline())
    if not 1 <= length <= 32 * 1024 * 1024:
        raise ValueError("invalid synthetic fixture length")
    data = stream.read(length)
    if len(data) != length:
        raise EOFError("truncated fixture")
    print(json.dumps({"ready": True, "pid": os.getpid()}), flush=True)
    stream.readline()
    result, elapsed, phases = measured(data, os.environ[enc._LARGE_FRAME_ENV] == "1")
    print(json.dumps({"wall_ms": elapsed, "phases": phases, "bytes": len(result[0]),
                      "sha256": hashlib.sha256(result[0]).hexdigest(),
                      "size": result[1], "format": result[2]}), flush=True)
    stream.readline()


def process_peak(pid):
    output = subprocess.check_output(["powershell", "-NoProfile", "-Command",
                                      f"(Get-Process -Id {int(pid)}).PeakWorkingSet64"], text=True)
    return int(output.strip()) / 1048576


def memory_run(data, enabled):
    env = dict(os.environ, **{enc._LARGE_FRAME_ENV: str(int(enabled))})
    proc = subprocess.Popen([sys.executable, "-B", __file__, "--child"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env)
    try:
        proc.stdin.write(str(len(data)).encode() + b"\n" + data)
        proc.stdin.flush()
        ready = json.loads(proc.stdout.readline())
        if ready.get("ready") is not True or type(ready.get("pid")) is not int:
            raise RuntimeError("child did not become ready")
        # Windows venv launchers may spawn the real interpreter as another PID.
        # The child reports its own PID so we never measure the launcher stub.
        child_pid = ready["pid"]
        before = process_peak(child_pid)
        proc.stdin.write(b"\n")
        proc.stdin.flush()
        result = json.loads(proc.stdout.readline())
        after = process_peak(child_pid)
        proc.stdin.write(b"\n")
        proc.stdin.flush()
        if proc.wait(timeout=5):
            raise RuntimeError(proc.stderr.read().decode(errors="replace"))
        return {**result, "pre_peak_mib": round(before, 3), "post_peak_mib": round(after, 3)}
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def run(reps, memory_reps):
    report = {"pillow": Image.__version__, "interleaved_reps": reps,
              "windows_memory_reps_per_arm": memory_reps, "fixtures": []}
    for width, height, kind in ((1920, 1080, "flat"), (1920, 1080, "text"),
                                (1920, 1080, "dense"), (3840, 2160, "text"),
                                (3840, 2160, "dense"), (1281, 720, "flat")):
        data = fixture(width, height, kind)
        reference = measured(data, False)[0]
        assert measured(data, True)[0] == reference
        times = [[], []]
        resizes = [[], []]
        for i in range(reps):
            for enabled in ((False, True) if i % 2 == 0 else (True, False)):
                result, elapsed, phases = measured(data, enabled)
                assert result == reference
                times[enabled].append(elapsed)
                resizes[enabled].append(phases["transport_resize_ms"])
        record = {
            "shape": [width, height], "kind": kind, "input_bytes": len(data),
            "output_bytes": len(reference[0]), "format": reference[2],
            "sha256": hashlib.sha256(reference[0]).hexdigest(),
            "default_wall_ms": summary(times[0]), "optin_wall_ms": summary(times[1]),
            "default_resize_ms": summary(resizes[0]), "optin_resize_ms": summary(resizes[1]),
        }
        if sys.platform == "win32" and (width, height, kind) in ((1920, 1080, "text"), (3840, 2160, "dense")):
            arms = [[], []]
            for i in range(memory_reps):
                for enabled in ((False, True) if i % 2 == 0 else (True, False)):
                    sample = memory_run(data, enabled)
                    assert sample["sha256"] == record["sha256"]
                    arms[enabled].append(sample)
            record["default_windows_memory"] = arms[0]
            record["optin_windows_memory"] = arms[1]
        report["fixtures"].append(record)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--reps", type=int, default=7)
    parser.add_argument("--memory-reps", type=int, default=2)
    parser.add_argument("--child", action="store_true")
    args = parser.parse_args()
    if args.child:
        child()
    else:
        if args.reps < 1 or args.memory_reps < 0:
            parser.error("reps must be positive; memory-reps must be nonnegative")
        run(args.reps, args.memory_reps)
