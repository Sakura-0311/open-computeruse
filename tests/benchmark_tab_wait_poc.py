"""Optional low-load mock benchmark (not installed/run by the application).

Measures only local bridge readiness notification versus the extension's
current fixed 60/400ms scheduling intervals. No Chromium, Native Host, pipe,
screen, or simulated click. Existing 50ms watchdog retained by wait_poll.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from statistics import median
from math import ceil
import json
import time

from open_computeruse.tab_bridge import decode
from tab_wait_poc import wait_poll
from test_tab_wait_poc import CONNECTION, ORIGIN, fixture, queue_snapshot

POLL = decode(b'{"v":1,"type":"poll"}')


def sample(active, interval, phase, event_driven):
    bridge, lease = fixture(active)
    started = Event()
    published = []
    calls = [0]
    old_message = bridge.message

    def counted(*args, **kwargs):
        calls[0] += 1
        return old_message(*args, **kwargs)

    bridge.message = counted

    def publish():
        if not started.wait(1):
            raise RuntimeError("mock benchmark worker did not start")
        time.sleep(phase)
        with bridge.changed:
            published.append(time.perf_counter())
            if active:
                queue_snapshot(bridge, lease)
            else:
                pairing = bridge.leases.offer("task-a", "transport-a", "window-a",
                                              ORIGIN, time.monotonic() + 20, "mcp-a")
                bridge.bind_request = {"id": "synthetic-bind", "pairing": pairing,
                                       "origin": ORIGIN, "sent": False}
                bridge.changed.notify_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        producer = pool.submit(publish)
        if event_driven:
            task = wait_poll(bridge, CONNECTION, epoch=bridge.epoch, expected=lease,
                             timeout=.4, entered=started.set)
        else:
            started.set()
            deadline = time.monotonic() + 1.5
            while True:
                task = bridge.message(CONNECTION, POLL)
                if task.get("request"):
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("legacy mock poll timed out")
                time.sleep(interval)
        observed = time.perf_counter()
        producer.result(timeout=1)
    if not task or task["op"] != ("snapshot" if active else "bind"):
        raise RuntimeError("mock poll missed publication")
    return (observed - published[0]) * 1000, calls[0]


def summarize(samples):
    values = sorted(latency for latency, _ in samples)
    return {"trials": len(values), "median_ms": round(median(values), 3),
            "p95_ms": round(values[ceil(.95 * len(values))-1], 3),
            "poll_dispatches": sum(count for _, count in samples)}


def main():
    result = {"scope": "mock in-process publication-to-poll; no real tab latency"}
    for name, interval in (("active", .06), ("idle", .4)):
        active = name == "active"
        # Controlled phases, identical for both modes. Never sleep
        # out-of-proportion to the real scheduler interval.
        phases = [interval * frac for frac in (.05, .2, .35, .5, .65, .8)]
        legacy = [sample(active, interval, phase, False) for phase in phases]
        waiting = [sample(active, interval, phase, True) for phase in phases]
        result[name] = {"legacy": summarize(legacy), "condition_poc": summarize(waiting)}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
