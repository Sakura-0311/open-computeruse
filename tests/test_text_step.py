import asyncio
import json
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from open_computeruse.coordination import CoordinationHub
from open_computeruse.core import ExecutionError
from open_computeruse.desktop import ActionRejected, Desktop
from open_computeruse.foreground_guard import ForegroundGuard, Takeover
from open_computeruse.text_step import Step, TextSteps, parse_candidate
from open_computeruse.target_identity import PinnedTarget


def pinned_fixture(hwnd):
    return {"hwnd": hwnd, "pid": 123, "thread_id": 456, "process_started": 132000000000000000, "class_name": "Fixture", "title": "QA fixture"}


class StepTests(TestCase):
    def test_exactly_one_candidate_with_current_reference(self):
        self.assertEqual(parse_candidate('{"element_ref":"new"}', {"new"}, False), ("element", "new"))
        for raw in ('[{"element_ref":"new"}]', '{"element_ref":"old"}', '{"click":[true,10]}',
                    '{"click":[1,2],"click":[3,4]}', '{"click":[1,2],"element_ref":"new"}',
                    '{"drag":[1,2,3,1001]}', '{"steps":[]}', 'null', '{"click":[1,2]} trailing'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_candidate(raw, {"new"}, True)
        with self.assertRaises(ValueError):
            parse_candidate('{"click":[1,2]}', {}, False)

    def test_candidate_unicode_scalar_limits_and_escaped_surrogates(self):
        for char in ("a", "\U0001f600"):
            value = char * 400
            raw = json.dumps({"type": value}, ensure_ascii=False)
            self.assertEqual(parse_candidate(raw, {}, False), ("type", value))
            padded = raw.ljust(1024)
            self.assertEqual(parse_candidate(padded, {}, False), ("type", value))
            for invalid in (padded + " ", json.dumps({"type": char * 401}, ensure_ascii=False)):
                with self.assertRaises(ValueError):
                    parse_candidate(invalid, {}, False)
        for raw in (r'{"type":"\uD800"}', r'{"type":"\uDC00"}', '{"type":"\ud800"}'):
            with self.assertRaises(ValueError):
                parse_candidate(raw, {}, False)
        for raw, value in ((r'{"type":"\uD83D\uDE00"}', "\U0001f600"),
                           (r'{"type":"\\uD800"}', r"\uD800"),
                           (r'{"type":"\uFFFD"}', "\uFFFD")):
            self.assertEqual(parse_candidate(raw, {}, False), ("type", value))

    def test_signed_screen_mapping_at_different_scales(self):
        for dpi in (96, 144):
            scale = dpi / 96
            rect = [-1920, -340, -1920 + round(960 * scale), -340 + round(560 * scale)]
            self.assertEqual(Desktop._normalized_point(rect, 0, 0), (-1920, -340))
            self.assertEqual(Desktop._normalized_point(rect, 1000, 1000), (rect[2]-1, rect[3]-1))
            self.assertEqual(Desktop._normalized_point(rect, 500, 500),
                             (-1920 + round(480 * scale), -340 + round(280 * scale)))

    def test_only_physical_input_pauses(self):
        monitor = Takeover(0, 0)
        monitor.button_or_key(injected=True)
        self.assertFalse(monitor.interrupted.is_set())
        monitor.button_or_key(injected=False)
        self.assertTrue(monitor.interrupted.is_set())

    def test_session_lock_must_still_exist_at_delivery(self):
        with TemporaryDirectory() as temp:
            hub = CoordinationHub(Path(temp) / "test.db")
            deliver = Mock(return_value=1)
            try:
                hub.try_acquire_lock(resource="foreground_input", agent_id="a", session_key="one")
                self.assertEqual(hub.deliver_foreground("a", "one", deliver), 1)
                with self.assertRaises(PermissionError):
                    hub.deliver_foreground("a", "two", deliver)
                hub.release_lock(resource="foreground_input", agent_id="a")
                with self.assertRaises(PermissionError):
                    hub.deliver_foreground("a", "one", deliver)
                deliver.assert_called_once()
            finally:
                hub.close()


class LifecycleTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        event = asyncio.Event()
        self.controls = SimpleNamespace(stopped=event, cancelled=event, paused=event, desktop=Mock(), hub=Mock())
        self.controller = TextSteps(self.controls)
        self.task = secrets.token_hex(16)
        step = self.step = self.controller.active[self.task] = Step(self.controls, False)
        step.busy = False
        step.phase = "planning"
        step.snapshot = "new"

    async def test_pause_stop_and_old_snapshot_never_dispatch(self):
        for op in ("pause", "stop"):
            await self.controller.handle({"op": op, "task": self.task})
            response = await self.controller.handle({"op": "execute", "task": self.task, "snapshot": "new"})
            self.assertIn(response["state"], {"paused", "stopped"})
        self.assertFalse(self.controller.active)

    async def test_wrong_frame_consumes_the_task(self):
        response = await self.controller.handle({"op": "execute", "task": self.task, "snapshot": "old"})
        self.assertEqual(response["state"], "stale")
        self.assertTrue(self.step.finished.is_set())

    async def test_expiry_and_loss_of_heartbeat(self):
        for field, reason in (("deadline", "stale"), ("heartbeat", "disconnected")):
            step = Step(self.controls, False)
            setattr(step, field, time.monotonic() - 5)
            with self.assertRaises(ActionRejected):
                step.check()
            self.assertEqual(step.reason, reason)

    async def test_stop_waits_for_worker_cleanup(self):
        self.step.busy = True
        stop = asyncio.create_task(self.controller.handle({"op": "stop", "task": self.task}))
        await asyncio.sleep(0)
        self.assertFalse(stop.done())
        with self.assertRaises(ActionRejected):
            self.step.check()
        self.controller.finish(self.task, self.step)
        self.assertEqual((await stop)["state"], "stopped")


    async def test_stop_cleanup_failures_retain_exact_step_and_retry_idempotently(self):
        self.step.monitor = Mock()
        self.step.planner = Mock()
        self.step.dispatched = True
        stages = (
            self.controls.desktop.authorizations.close_transport,
            self.step.monitor.close,
            self.controls.hub.release_implicit_locks,
            self.step.planner.complete,
        )
        failures = (OSError("synthetic revoke failure"),
                    OSError("synthetic monitor failure"),
                    sqlite3.OperationalError("synthetic lock cleanup failure"),
                    RuntimeError("synthetic planner completion failure"))
        for staged, failure in zip(stages, failures):
            staged.side_effect = [failure, None]
        stop_request = {"op": "stop", "task": self.task}
        first = await self.controller.handle(stop_request)
        self.assertEqual(first, {"state": "unknown", "unknown": True})
        self.assertIs(self.controller.active[self.task], self.step)
        self.assertNotIn(self.task, self.controller.recent)
        self.assertFalse(self.step.finished.is_set())
        self.assertTrue(self.step.retirement_attempted.is_set())
        with self.assertRaises(ActionRejected):
            self.step.check()
        self.assertEqual([x.call_count for x in stages], [1, 1, 1, 0])
        for op in ("status", "execute", "zoom_observe", "confirm_decision"):
            self.assertEqual(await self.controller.handle({"op": op, "task": self.task}),
                             {"state": "unknown", "unknown": True})
        self.assertEqual(await self.controller.handle(stop_request), first)
        self.assertEqual([x.call_count for x in stages], [2, 2, 2, 1])
        self.assertFalse(self.step.finished.is_set())
        self.assertIs(self.controller.active[self.task], self.step)
        result = await self.controller.handle(stop_request)
        self.assertEqual(result, {"state": "stopped", "unknown": True})
        self.assertTrue(self.step.finished.is_set())
        self.assertNotIn(self.task, self.controller.active)
        self.assertEqual([x.call_count for x in stages], [2, 2, 2, 2])
        for _ in range(3):
            self.assertEqual(await self.controller.handle(stop_request), result)
        self.assertEqual([x.call_count for x in stages], [2, 2, 2, 2])

    async def test_failed_guard_startup_retains_live_guard_until_retired(self):
        self.controller.active.clear()
        window = {**pinned_fixture(42), "rect": [0, 0, 100, 100]}
        desktop = self.controls.desktop
        desktop.observer.foreground_window.return_value = window
        desktop.select.return_value = {"lease": "fixture"}
        desktop.current.return_value = window
        # Actual guard start/close implementation, fake thread and events.
        guard = ForegroundGuard.__new__(ForegroundGuard)
        guard._thread = Mock()
        guard._thread.is_alive.return_value = True
        guard._ready = Mock()
        guard._ready.wait.return_value = False
        guard._closing = Event()
        guard._finished = Event()
        guard.interrupted = Event()
        guard._ok = False
        guard._thread_id = 0

        async def run(_name, _risk, fn, *args, **kwargs):
            try:
                return fn(*args)
            except OSError as exc:
                raise ExecutionError(str(exc)) from exc

        self.controls.run = AsyncMock(side_effect=run)
        with patch("open_computeruse.text_step.ForegroundGuard", return_value=guard), \
                patch("open_computeruse.text_step.window_identity", return_value="fixture"):
            result = await self.controller.handle({"op": "observe_pinned", "task": self.task,
                                                   "hwnd": 42, "pixels": False, "target_identity": PinnedTarget.wire_from_window(window)})
        req = {"op": "stop", "task": self.task}
        unknown = {"state": "unknown", "unknown": True}
        measured = result.pop("ms")
        self.assertEqual(result, unknown)
        for key in ("observe", "observe_approval_wait_ms", "observe_without_approval_ms"):
            self.assertGreaterEqual(measured[key], 0)
        retained = self.controller.active[self.task]
        self.assertIs(retained.monitor, guard)
        self.assertFalse(retained.finished.is_set())
        self.assertTrue(guard._closing.is_set())
        self.assertEqual(guard._thread.join.call_count, 2)
        desktop.observe_window.assert_not_called()
        self.controls.run.assert_awaited_once()
        self.assertEqual(await self.controller.handle(req), {**unknown,"ms":measured})
        self.assertEqual(guard._thread.join.call_count, 3)
        self.assertIs(retained, self.controller.active[self.task])
        self.assertEqual(await self.controller.handle({"op": "execute", "task": self.task}), unknown)
        self.controls.hub.release_implicit_locks.assert_called_once_with(retained.owner)
        desktop.authorizations.close_transport.assert_called_once_with(retained.owner)
        # Retirement is verified only after the exact guard thread exits.
        guard._thread.is_alive.return_value = False
        stopped = {"state": "stopped", "unknown": False}
        self.assertEqual(await self.controller.handle(req), {**stopped,"ms":measured})
        self.assertTrue(retained.finished.is_set())
        self.assertNotIn(self.task, self.controller.active)
        self.assertEqual(await self.controller.handle(req), {**stopped,"ms":measured})
        self.assertEqual(guard._thread.join.call_count, 3)

    async def test_busy_stop_waiters_get_unknown_on_cleanup_failure_then_retry(self):
        self.step.busy = True
        self.step.monitor = Mock()
        self.step.monitor.close.side_effect = [False, True]
        req = {"op":"stop", "task":self.task}
        waits = [asyncio.create_task(self.controller.handle(req)) for _ in range(2)]
        await asyncio.sleep(0)
        self.assertTrue(all(not x.done() for x in waits))
        self.assertFalse(self.controller.finish(self.task, self.step))
        self.assertEqual(await asyncio.wait_for(asyncio.gather(*waits), 1),
                         [{"state":"unknown", "unknown":True}] * 2)
        self.assertFalse(self.step.finished.is_set())
        self.assertIs(self.controller.active[self.task], self.step)
        self.assertEqual(await self.controller.handle(req), {"state":"stopped", "unknown":False})
        self.step.monitor.close.assert_called()
        self.assertEqual(self.step.monitor.close.call_count, 2)
        self.controls.desktop.authorizations.close_transport.assert_called_once_with(self.step.owner)
        self.controls.hub.release_implicit_locks.assert_called_once_with(self.step.owner)

    async def test_unknown_stop_tombstone_denies_delayed_observe_without_false_confirmation(self):
        missing = "0" * 32
        stop = {"task": missing, "op": "stop"}
        expected = {"state": "unknown", "unknown": True}
        self.assertEqual(await self.controller.handle(stop), expected)
        self.assertEqual(await self.controller.handle(stop), expected)
        self.assertEqual(await self.controller.handle({"task": missing, "op": "observe_pinned",
                                                      "hwnd": 1, "pixels": False}), {"state": "busy"})
        self.assertEqual(await self.controller.handle({"task": missing, "op": "status"}),
                         {"state": "unknown"})

    async def test_observe_rejection_has_retirement_receipt_but_preserves_active_and_unknown_ids(self):
        base = {"op": "observe_pinned", "hwnd": 1, "pixels": False, "target_identity": PinnedTarget.wire_from_window(pinned_fixture(1))}
        for fields, expected in (({"hwnd": "invalid"}, "invalid"),
                                 ({"planner_id": "invalid"}, "invalid"),
                                 ({"code": "unpaired", "instruction": "fixture"}, "unpaired")):
            task = secrets.token_hex(16)
            self.assertEqual(await self.controller.handle({**base, **fields, "task": task}),
                             {"state": expected})
            self.assertNotIn(task, self.controller.active)
            for _ in range(2):
                self.assertEqual(await self.controller.handle({"task": task, "op": "stop"}),
                                 {"state": "stopped", "unknown": False})
            self.assertEqual(await self.controller.handle({**base, "task": task}), {"state": "busy"})
        for _ in range(3):
            self.controller.active[secrets.token_hex(16)] = Mock()
        new_task = secrets.token_hex(16)
        self.assertEqual(await self.controller.handle({**base, "task": new_task}), {"state": "busy"})
        self.assertEqual(await self.controller.handle({"task": new_task, "op": "stop"}),
                         {"state": "stopped", "unknown": False})
        self.assertEqual(await self.controller.handle({**base, "task": self.task}), {"state": "busy"})
        self.assertIs(self.controller.active[self.task], self.step)
        self.assertNotIn(self.task, self.controller.recent)
        self.controls.desktop.authorizations.close_transport.assert_not_called()

    async def test_expired_pairing_interrupts_active_step_without_agent_poll(self):
        owner = {"secret": secrets.token_hex(32)}
        pairing = self.controller.planners.handle("connect", owner)
        connection = self.controller.planners.lookup(pairing["code"])
        self.assertTrue(connection.bind(self.step, "Fixture"))
        self.step.busy = False
        connection.expires = time.monotonic() - 1
        self.assertTrue(self.step.interrupted())
        self.assertEqual(self.step.reason, "disconnected")
        with self.assertRaises(ActionRejected):
            self.step.check()
        self.assertTrue(self.controller.finish(self.task,self.step))
        self.assertIsNone(connection.result)

    async def test_observe_accepts_only_presented_request_without_consuming_a_replacement(self):
        owner = {"secret": secrets.token_hex(32)}
        planners = self.controller.planners
        with patch("open_computeruse.agent_planning.time.monotonic") as now:
            now.return_value = 100
            pairing = planners.handle("connect", owner)
            code = pairing["code"]
            owner["generation"] = pairing["generation"]
            request = {**owner, "instruction": "Identical"}
            inbox = {"code": code}
            self.assertEqual(planners.handle("request", request)["state"], "queued")
            old = planners.handle("inbox", inbox)["request_id"]
            now.return_value = 191
            self.assertEqual(planners.handle("request", request)["state"], "queued")
            current = planners.handle("inbox", inbox)["request_id"]
            def observe(step, hwnd):
                step.view = {"controls": []}
                step.snapshot = "fixture"
                return {"state": "planning"}
            async def run(_name, _level, _run, fn, arg, **_context):
                return fn(arg)
            self.controls.run = run
            fields = {"op": "observe_pinned", "hwnd": 1, "pixels": False, "code": code, "instruction": "Identical", "target_identity": PinnedTarget.wire_from_window(pinned_fixture(1))}
            task = secrets.token_hex(16)
            self.controls.desktop.observer.foreground_window.return_value=pinned_fixture(1)
            with patch.object(Step, "observe", observe):
                self.assertEqual(await self.controller.handle({**fields, "task": secrets.token_hex(16), "request_id": old}), {"state": "stale", "request_expired": True})
                self.assertEqual(planners.handle("inbox", inbox)["request_id"], current)
                self.assertEqual(await self.controller.handle({**fields, "task": task, "request_id": current}), {"state": "planning"})
                self.assertEqual(planners.handle("collect", owner)["snapshot"], "fixture")
                self.assertEqual(planners.handle("inbox", inbox), {"state": "idle"})
                await self.controller.handle({"task": task, "op": "stop"})

    async def test_retirement_acknowledges_request_preserving_prior_cause(self):
        for reason, op, dispatched in (("stale", "pause", False),
                                       ("disconnected", "pause", True),
                                       ("stale", "stop", True),
                                       ("paused", "stop", False)):
            task = secrets.token_hex(16)
            step = self.controller.active[task] = Step(self.controls, False)
            step.busy = False
            step.cancel(reason)
            step.dispatched = dispatched
            expected = {"state": "paused" if op == "pause" else "stopped", "unknown": dispatched}
            # Explicit Stop upgrades the prior reason; Pause cannot overwrite it.
            if op == "pause":
                expected["cause"] = reason
            self.assertEqual(await self.controller.handle({"task": task, "op": op}), expected)
            self.assertTrue(step.finished.is_set())
            self.assertEqual(await self.controller.handle({"task": task, "op": "stop"}),
                             {"state": "stopped", "unknown": dispatched})

    async def test_successful_execute_retirement_and_repeated_stop_preserve_observed_result(self):
        self.controls.run = AsyncMock(return_value={"state": "observed", "changed": True})
        self.step.dispatched = True
        result = await self.controller.handle({"op": "execute", "task": self.task, "snapshot": "new"})
        self.assertEqual(result, {"state": "observed", "changed": True})
        self.assertTrue(self.step.finished.is_set())
        for _ in range(2):
            self.assertEqual(await self.controller.handle({"op": "stop", "task": self.task}),
                             {"state": "stopped", "unknown": False})

    async def test_final_execute_cleanup_failure_does_not_report_observed_or_allow_reexecution(self):
        self.controls.run = AsyncMock(return_value={"state": "observed", "changed": True})
        self.controls.hub.release_implicit_locks.side_effect = [sqlite3.OperationalError("mock"), None]
        self.step.dispatched = True
        execute = {"op": "execute", "task": self.task, "snapshot": "new"}
        self.assertEqual(await self.controller.handle(execute), {"state": "unknown", "unknown": True})
        self.assertEqual(await self.controller.handle(execute), {"state": "unknown", "unknown": True})
        self.controls.run.assert_awaited_once()
        self.assertEqual(await self.controller.handle({"op": "stop", "task": self.task}),
                         {"state": "stopped", "unknown": True})

    async def test_pause_does_not_confirm_if_cleanup_raises(self):
        self.step.monitor = Mock()
        self.step.monitor.close.side_effect = [OSError("mock failure"), None]
        pause = {"op": "pause", "task": self.task}
        self.assertEqual(await self.controller.handle(pause), {"state": "unknown", "unknown": True})
        self.assertIs(self.controller.active[self.task], self.step)
        self.assertEqual(await self.controller.handle(pause), {"state": "paused", "unknown": False})
        self.assertTrue(self.step.finished.is_set())

    async def test_close_exception_does_not_drop_step_or_notify_planner(self):
        original_close = self.step.close
        self.step.close = Mock(side_effect=[OSError("synthetic close failure"), None])
        self.step.planner = Mock()
        req = {"op": "stop", "task": self.task}
        self.assertEqual(await self.controller.handle(req), {"state":"unknown", "unknown":True})
        self.step.planner.complete.assert_not_called()
        self.assertIs(self.controller.active[self.task], self.step)
        self.assertFalse(self.step.finished.is_set())
        self.step.close = original_close
        self.assertEqual(await self.controller.handle(req), {"state":"stopped", "unknown":False})
        self.step.planner.complete.assert_called_once_with(self.step)
        self.assertTrue(self.step.finished.is_set())
