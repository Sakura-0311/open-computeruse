"""Offline, synthetic Sidekick benchmark; no model/API/UI/real capture or replay I/O.

Run from checkout with its Python environment:
  python scripts/bench_sidekick_synthetic.py --samples 20 --output baseline.json
Run the identical script on the candidate with --compare baseline.json.
For the zoom-only comparison, use the script from commit 1c2a7e1 in both
checkouts: its parent 6007a1a (text_step.py blob b430f89) is the baseline;
1c2a7e1 (text_step.py blob 93d932a) is the candidate. The recorded local
runs used those exact zoom implementations in an active integration
worktree, not two clean full-repository snapshots or a v3.8.0 comparison.
The --compare option checks fixture parameters, image bytes via hashes,
and non-reduced safety/operation counts; it is not a latency gate.
P50/P95 are observations only and can vary with machine load.
Fixed delays are fixture costs, not Windows/UIA or actual model latency.
"""
import argparse
import base64
from collections import Counter, defaultdict
from io import BytesIO
import hashlib
import json
import math
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

from open_computeruse import text_step as ts
from open_computeruse.phase_timing import PhaseTiming, current_timing, timed
from open_computeruse.target_identity import PinnedTarget


WINDOW = dict(hwnd=123, pid=456, thread_id=78, process_started=132000000000000000,
              class_name="Synthetic", title="Synthetic", process="fixture.exe",
              rect=[0, 0, 1280, 720], dpi=96)
FOCUS = dict(pid=456, runtime_id=[1, 2], name="focus", automation_id="focus",
             control_type="Button", password=False)
ROI = [200, 200, 800, 800]
DELAY_MS = dict(policy=2, uia=4, capture=5, action=3, plan=7)


def synthetic_image():
    im = Image.new("RGB", (1280, 720), "#17202b")
    draw = ImageDraw.Draw(im)
    for y in range(0, 720, 30):
        for x in range(0, 1280, 40):
            draw.rectangle((x, y, x + 33, y + 20), fill=((x * 3) % 255, (y * 7) % 255, (x + y) % 255))
    out = BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


IMAGE = synthetic_image()


def delay(key):
    time.sleep(DELAY_MS[key] / 1000)


def fixture(pixels, failure=None):
    counts = Counter()
    output = {}
    image_sha = {}
    window = dict(WINDOW)
    focus = dict(FOCUS)
    consent = [True]
    grant = SimpleNamespace(observation={}, trusted_sidekick=False)
    events = {name: threading.Event() for name in ("stopped", "paused", "cancelled")}
    guard = SimpleNamespace(healthy=True, changed=threading.Event(), interrupted=threading.Event())
    guard.__enter__ = lambda: guard
    guard.close = lambda: True

    def active(**kwargs):
        counts["identity_foreground"] += 1
        return dict(window)

    def same_target(lease, previous):
        counts["identity_same_target"] += 1
        return dict(window)

    def focused(_):
        counts["focus_password_check"] += 1
        return dict(focus)

    @timed("policy_ms")
    def scope_valid(_):
        counts["permission_scope"] += 1
        delay("policy")
        return consent[0]

    @timed("uia_ms")
    def uia(max_nodes):
        counts["uia"] += 1
        delay("uia")
        return {
            f"e{i}": dict(name=f"control-{i}", control_type="Button",
                          rect=[i * 10, i * 5, i * 10 + 8, i * 5 + 8])
            for i in range(max_nodes)
        }

    @timed("capture_ms")
    def capture():
        counts["capture"] += 1
        delay("capture")
        return IMAGE

    def observe_window(lease, max_nodes, max_depth, include_document_text, *, include_screenshot):
        assert lease == "fixture-lease" and include_document_text is False
        counts["observe_window"] += 1
        refs = uia(max_nodes)
        assert include_screenshot is pixels
        image = capture() if include_screenshot else None
        snapshot = f"fixture-{counts['observe_window']}"
        elements = list(refs.values())
        grant.observation = dict(id=snapshot, time=time.monotonic(), element_refs=refs, elements=elements)
        return image, dict(observation=snapshot, rect=window["rect"],
                           accessibility=dict(elements=elements, truncated=False))

    def deliver_foreground(owner, session, callback):
        assert owner == session
        counts["foreground_delivery_gate"] += 1
        return callback()

    @timed("action_ms")
    def click_element(lease, _x, _y, *, observation, element_ref):
        assert observation == "fixture-2" and element_ref in grant.observation["element_refs"]
        counts["candidate"] += 1
        def send():
            counts["action"] += 1
            delay("action")
        # Real Step.commit invokes validation and the scripted foreground delivery gate.
        return step.commit(send)

    def save(_, index, image, suffix="", **kwargs):
        counts["replay_" + (suffix or "after")] += 1
        image_sha[suffix or "after"] = hashlib.sha256(image).hexdigest()
        return "fixture-" + suffix

    class Observer(SimpleNamespace):
        def feedback_signal(self, hwnd, pid):
            # Deterministic change for the early wakeup path. Fresh observation
            # and evidence checks remain mandatory even after a change signal.
            counts["feedback_signal"] += 1
            return counts["feedback_signal"], None

    desktop = SimpleNamespace(
        observer=Observer(foreground_window=active, focused_element=focused, read_window_text=lambda _: []),
        scopes=SimpleNamespace(valid=scope_valid), _same_target=same_target,
        select=lambda **kwargs: {"lease": "fixture-lease"}, current=lambda _: dict(window),
        _grant=lambda _: grant, observe_window=observe_window, click_element=click_element,
        authorizations=SimpleNamespace(close_transport=lambda _: None),
    )
    hub = SimpleNamespace(deliver_foreground=deliver_foreground, release_implicit_locks=lambda _: None)
    ctl = SimpleNamespace(desktop=desktop, hub=hub, **events)
    pin = PinnedTarget.parse(PinnedTarget.wire_from_window(window), window["hwnd"])
    step = ts.Step(ctl, pixels, target_identity=pin)
    step.observation_grant = grant
    step.replay_task_id = "a" * 32
    step.replay_step_index = 1
    step._replay_store = SimpleNamespace(enqueue_screenshot=save)
    original_check, original_crop = step.check, ts.crop_and_zoom_image

    def counted_check():
        counts["cancel_check"] += 1
        return original_check()

    def counted_crop(*args, **kwargs):
        counts["crop_encode"] += 1
        return original_crop(*args, **kwargs)

    step.check = counted_check
    timing_token = current_timing.set(PhaseTiming())
    try:
        with patch.object(ts, "ForegroundGuard", return_value=guard), \
             patch.object(ts, "_window_monitor_work_rect", return_value=WINDOW["rect"]), \
             patch.object(ts, "crop_and_zoom_image", side_effect=counted_crop):
            start = time.perf_counter()
            step.run(step.observe, WINDOW["hwnd"])
            output["observe_wall"] = (time.perf_counter() - start) * 1000
            counts_before_zoom = Counter(counts)
            if failure == "revoked":
                consent[0] = False
            elif failure == "identity":
                window["process_started"] += 1
            elif failure == "password":
                focus["password"] = True
            elif failure == "stopped":
                events["stopped"].set()

            delay("plan")
            start = time.perf_counter()
            try:
                zoom = step.run(step.zoom_observe, ROI)
            except ts.ActionRejected as error:
                assert failure and error.code == {
                    "revoked": "operation_cancelled", "identity": "foreground_changed",
                    "password": "sensitive_window", "stopped": "operation_cancelled",
                }[failure], (failure, error.code)
                if failure == "revoked":
                    assert step.receipt.get("stale_cause") == "grant_revoked"
                assert counts["observe_window"] == counts_before_zoom["observe_window"]
                assert counts["action"] == 0 and counts["crop_encode"] == 0
                return {}, dict(counts), image_sha
            assert not failure
            output["zoom_wall"] = (time.perf_counter() - start) * 1000
            assert zoom["view"]["zoom_region"] == ROI
            if pixels:
                assert hashlib.sha256(base64.b64decode(zoom["view"]["zoom_jpeg"])).hexdigest() == image_sha["zoom"]
            else:
                assert "zoom_jpeg" not in zoom["view"]
            delay("plan")
            start = time.perf_counter()
            response = step.run(step.act, '{"element_ref":"e1"}')
            output["act_feedback_wall"] = (time.perf_counter() - start) * 1000
            assert response["fresh"] and response["state"] == "observed"
            assert counts["permission_scope"] >= 5 and counts["identity_foreground"] >= 8
            assert counts["focus_password_check"] >= 5 and counts["cancel_check"] >= 12
            assert counts["observe_window"] == counts["uia"] == 3
            assert counts["action"] == counts["foreground_delivery_gate"] == 1
            assert counts["feedback_signal"] == 2
            assert counts["capture"] == (3 if pixels else 0)
            assert counts["replay_zoom"] == counts["replay_after"] == int(pixels)
            assert counts["crop_encode"] == int(pixels)
            if not pixels:
                assert not image_sha and "replay_screenshot" not in response
            return {**output, **step.ms}, dict(counts), image_sha
    finally:
        current_timing.reset(timing_token)
        step.close()


def percentile(values, fraction):
    return round(sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)], 3)


def benchmark(samples):
    result = {"parameters": {"samples": samples, "delay_ms": DELAY_MS, "roi": ROI, "control_nodes": [48, 80, 48]},
              "scenarios": {}}
    for name, pixels, failure in [
        ("pixels_and_replay", True, None), ("controls_and_replay", False, None),
        ("revoked", True, "revoked"), ("identity_changed", True, "identity"),
        ("password_focus", True, "password"), ("stopped", True, "stopped"),
    ]:
        fixture(pixels, failure)  # warmup
        metrics = defaultdict(list)
        expected = None
        for _ in range(samples if not failure else 1):
            durations, counts, hashes = fixture(pixels, failure)
            signature = {"counts": counts, "image_hashes": hashes}
            if expected is not None:
                assert expected == signature, (name, expected, signature)
            expected = signature
            for key, value in durations.items():
                metrics[key].append(value)
        result["scenarios"][name] = {
            **expected,
            "duration_ms": {key: {"P50": percentile(values, 0.5), "P95": percentile(values, 0.95)}
                            for key, values in metrics.items()},
        }
    return result


def compare(before, after):
    assert before["parameters"] == after["parameters"], "fixture parameters differ"
    for name, now in after["scenarios"].items():
        old = before["scenarios"][name]
        assert old["image_hashes"] == now["image_hashes"], f"{name}: bytes changed"
        # No reduction in permission, identity, focus/password, cancellation, or fresh
        # observation/action/replay checks. Only redundant CPU crop work may decline.
        for counter, count in old["counts"].items():
            if counter != "crop_encode":
                assert now["counts"].get(counter, 0) >= count, (name, counter, count, now["counts"].get(counter, 0))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 2 <= args.samples <= 200:
        parser.error("samples must be between 2 and 200")
    report = benchmark(args.samples)
    if args.compare:
        compare(json.loads(args.compare.read_text(encoding="utf-8")), report)
    data = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(data + "\n", encoding="utf-8")
    print(data)
