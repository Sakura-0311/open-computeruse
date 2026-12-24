# 4.0 tab readiness transport experiment (synthetic only)

**Status: experimental, not wired into the application.** No change to the
default service worker, native Host, pipe framing, protocol v1, authorization
policy, task/transport/session/origin/SID checks, or final click delivery.
The only production-code delta is notifications on the existing
PrivateTabBridge condition when a pending RPC is published or retired, and a
local close generation plus notification to retire synthetic waiters even
when the extension closes before a bind is published.
There is no installed native/wire endpoint for the experimental waiter.

## Why not turn on long polling now?

- The service worker polls idle at 400 ms and leased at 60 ms.
- Its exchange implementation has exactly one outstanding message, and
  clearLease and document lifecycle handlers wait for it to finish before
  sending revoke or document_lost.
- TabFixtureHost synchronously pipes one request then reads one reply.
- Python PeekNamedPipe uses a 10 ms wait, and the bridge uses 50 ms condition
  watchdogs in addition to notifications. These are separate layers.
- Extending a serial poll would block independent cancellation and revocation.
  Version mismatch must not silently weaken eligibility or delay a close.

The mock waiter under tests/ uses the existing condition, checks the active
epoch and current lease/connection/generation/document and policy at each
wake, keeps the 50 ms watchdog for events not notifying the condition,
and calls only the unchanged legacy v1 poll once a request is ready.
It does not dispatch on no-task, expiry, loss, cancellation or stop.
The mock cancel transition is serialized with poll; no claim, observation
or final click is introduced. No new envelope, message type or rights.

## Measurement

Run with the normal QA venv and isolated state:

    python -m unittest discover -s tests -p test_tab_wait_poc.py -v
    python tests/benchmark_tab_wait_poc.py

One Windows run, six controlled phases per mode (in-process publication to
existing poll reply, not actual browser or Native Host latency):

| Mode | Legacy median / small-sample p95 | Condition mock median / p95 |
| --- | ---: | ---: |
| Active, 60 ms scheduler | 33.870 / 57.386 ms | 0.629 / 1.067 ms |
| Idle, 400 ms scheduler | 230.083 / 379.998 ms | 0.419 / 1.102 ms |

Each legacy set issued 12 polls for 6 publications; the mock issued 6
legacy poll dispatches for 6 publications. The small sample p95 is the
maximum of six observations, not a robust production percentile.
The benchmark omits browser, native Host, named-pipe transit, policy
disk reads, UIA/DOM time and final delivery; it does not establish a
production <5 ms target or a CPU reduction.

## Forward integration gates

Keep the old transport as default. Before integrating any actual wait
capability, separately prove authenticated negotiation and rollback with
the old Host and strict v1 parser; an independent cancellation path or
short bounded exchange that cannot lengthen revoke/document_lost;
connection-loss and epoch handling; no stale response or queued action
after cancel; current policy/lease checks before every dispatch; unchanged
final click and commit guard. Measure end-to-end in an isolated browser
fixture only after those gates. No authorization result may be cached.
