import asyncio
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock

from open_computeruse.coordination import CoordinationHub
from open_computeruse.desktop import ActionRejected, Desktop
from open_computeruse.foreground_guard import Takeover
from open_computeruse.text_step import Step, TextSteps, parse_candidate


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
