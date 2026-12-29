"""Tests for multi-step candidates, post-observation evidence, approval prompt sync, and read-only peek."""

from __future__ import annotations

import asyncio
import secrets
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock

from open_computeruse.core import ExecutionError
from open_computeruse.desktop import ActionRejected, focus_identity
from open_computeruse.windows import WindowsObservationError
from open_computeruse.text_step import Step, TextSteps, build_step_evidence, parse_candidate


class MultiStepCandidateTests(TestCase):
    def test_single_action_type_key_scroll_candidates(self):
        self.assertEqual(parse_candidate('{"type":"你好"}', {}, False), ("type", "你好"))
        self.assertEqual(parse_candidate('{"key":"enter"}', {}, False), ("key", "enter"))
        self.assertEqual(parse_candidate('{"scroll":-3}', {}, False), ("scroll", -3))
        for bad in (
            '{"type":""}',
            '{"type":"a\\u0000b"}',
            '{"type":"hi","key":"enter"}',
            '{"key":""}',
            '{"scroll":0}',
            '{"scroll":99}',
            '{"scroll":true}',
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_candidate(bad, {}, True)

    def test_evidence_marks_uncertain_when_nothing_changes(self):
        same_refs = {"e1": {"name": "保存"}}
        ev = build_step_evidence("文档", "文档", same_refs, same_refs, False, False)
        self.assertTrue(ev["uncertain"])
        self.assertIn("待确认", ev["summary"])

        changed = build_step_evidence("文档", "文档 - 已保存", same_refs, {"e1": {"name": "保存"}, "e2": {"name": "已保存"}}, True, False)
        self.assertFalse(changed["uncertain"])
        self.assertTrue(changed["title_changed"])
        self.assertIn("已保存", changed["summary"])


class MultiStepHubTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        event = asyncio.Event()
        observer = Mock()
        observer.foreground_window.return_value = {
            "hwnd": 1001,
            "title": "测试窗口",
            "process": "fixture.exe",
            "rect": [10, 20, 410, 320],
            "dpi": 96,
        }
        observer.list_windows.return_value = [observer.foreground_window.return_value]
        observer.inspect_ui.return_value = {
            "elements": [
                {"name": "保存", "control_type": "Button", "rect": [100, 120, 180, 150]},
            ]
        }
        observer.focused_element.return_value = {}
        self.window = observer.foreground_window.return_value
        self.desktop = Mock(observer=observer)
        self.desktop.scopes.enabled = True
        self.desktop.scopes.valid.return_value = True
        self.desktop._same_target.return_value = self.window
        self.desktop.inspect_state.return_value = {"window": self.window, **observer.inspect_ui.return_value}
        self.hub = Mock()
        self.controls = SimpleNamespace(stopped=event, cancelled=event, paused=event, desktop=self.desktop, hub=self.hub, active=None)
        async def run(name, risk, worker, *args, **kw):
            self.assertEqual(name, "text_bar_peek")
            self.assertEqual(risk, "L0")
            self.assertEqual(kw, {"transport": self.step.owner, "session_key": self.step.owner, "agent_id": self.step.owner})
            try:
                return worker(*args)
            except (ActionRejected, WindowsObservationError) as exc:
                raise ExecutionError(str(exc)) from exc
        self.controls.run = run
        self.controller = TextSteps(self.controls)
        self.task = secrets.token_hex(16)
        self.step = self.controller.active[self.task] = Step(self.controls, False)
        self.step.phase = "planning"
        self.step.busy = False
        self.step.snapshot = "snap1"
        self.step.window = self.window.copy()
        self.step.lease = "fixture-lease"
        self.step.focused = focus_identity({})
        self.step.observation_grant = {"fixture": "original receipt"}
        self.step.view = {"title": "never reuse this cached view"}

    async def peek(self, **overrides):
        return await self.controller.handle({"op": "peek", "task": self.task, "hwnd": 1001, "pixels": False, **overrides})

    def assert_no_direct_observation(self):
        for name in ("foreground_window", "list_windows", "inspect_ui", "screenshot_background", "screenshot"):
            getattr(self.desktop.observer, name).assert_not_called()

    async def test_peek_is_read_only_and_does_not_disturb_active_step(self):
        res = await self.peek()
        self.assertEqual(res["state"], "peeked")
        self.assertEqual(res["view"]["title"], "测试窗口")
        self.assertEqual([c["name"] for c in res["view"]["controls"]], ["保存"])
        self.desktop.inspect_state.assert_called_once_with("fixture-lease", maximum=40, depth=5, include_document_text=True)
        self.desktop.scopes.valid.assert_called_with(self.step.observation_grant)
        self.assertIs(self.controller.active[self.task], self.step)
        self.assertEqual(self.step.snapshot, "snap1")
        self.assertFalse(self.step.busy)
        self.hub.try_acquire_lock.assert_not_called()
        self.assert_no_direct_observation()

    async def test_peek_rejects_whole_window_when_password_control_present(self):
        self.desktop.inspect_state.return_value = {
            "window": self.window,
            "elements": [
                {"name": "保存", "control_type": "Button", "rect": [100, 120, 180, 150]},
                {"name": "密码", "control_type": "Edit", "password": True, "rect": [100, 60, 240, 90]},
            ],
            "document_text": "普通正文",
        }
        self.assertEqual(await self.peek(), {"state": "unavailable"})

    async def test_unbound_wrong_window_or_pixels_never_observe(self):
        for override in ({"task": None}, {"task": "a"*32}, {"hwnd": 9999}, {"pixels": True}):
            with self.subTest(override=override):
                self.assertNotEqual((await self.peek(**override))["state"], "peeked")
        self.desktop.inspect_state.assert_not_called()
        self.assert_no_direct_observation()

    async def test_busy_executing_and_stopped_never_observe(self):
        self.step.busy = True
        self.assertEqual((await self.peek())["state"], "unavailable")
        self.step.busy = False
        self.step.phase = "executing"
        self.assertEqual((await self.peek())["state"], "unavailable")
        self.step.phase = "planning"
        self.controls.stopped.set()
        self.assertEqual((await self.peek())["state"], "unavailable")
        self.desktop.inspect_state.assert_not_called()
        self.assert_no_direct_observation()

    async def test_missing_or_revoked_receipt_never_observe(self):
        original = self.step.observation_grant
        self.step.observation_grant = None
        self.assertEqual(await self.peek(), {"state": "unavailable"})
        self.step.observation_grant = original
        self.desktop.scopes.valid.return_value = False
        self.assertEqual(await self.peek(), {"state": "unavailable"})
        self.desktop.inspect_state.assert_not_called()
        self.assert_no_direct_observation()

    async def test_closed_window_never_falls_back_to_foreground(self):
        self.desktop._same_target.side_effect = WindowsObservationError("window_unavailable", "fixture closed")
        self.assertEqual(await self.peek(), {"state": "unavailable"})
        self.desktop.inspect_state.assert_not_called()
        self.assert_no_direct_observation()

    async def test_password_focus_never_observe(self):
        self.desktop.observer.focused_element.return_value = {"password": True}
        self.assertEqual(await self.peek(), {"state": "unavailable"})
        self.desktop.inspect_state.assert_not_called()
        self.assert_no_direct_observation()

    async def test_revoked_during_inspect_discards_result(self):
        result = self.desktop.inspect_state.return_value
        def revoked(*args, **kwargs):
            self.desktop.scopes.valid.return_value = False
            return result
        self.desktop.inspect_state.side_effect = revoked
        self.assertEqual(await self.peek(), {"state": "unavailable"})
        self.assert_no_direct_observation()

    async def test_stop_during_inspect_discards_result(self):
        result = self.desktop.inspect_state.return_value
        def stopped(*args, **kwargs):
            self.controls.stopped.set()
            return result
        self.desktop.inspect_state.side_effect = stopped
        self.assertEqual(await self.peek(), {"state": "unavailable"})
        self.assert_no_direct_observation()

    async def test_mismatched_process_identity_discards_result(self):
        self.desktop.inspect_state.return_value["window"] = {**self.window, "pid": 333}
        self.assertEqual(await self.peek(), {"state": "unavailable"})
        self.assert_no_direct_observation()

    async def test_status_exposes_approval_prompt_matching_dialog(self):
        task = secrets.token_hex(16)
        step = self.controller.active[task] = Step(self.controls, False)
        step.dialog(5555, {"action": "删除文件", "target": "草稿", "risk": "L3"})
        status = await self.controller.handle({"op": "status", "task": task})
        self.assertEqual(status["state"], "waiting")
        self.assertEqual(status["approval_prompt"]["action"], "删除文件")
        self.assertEqual(status["approval_prompt"]["target"], "草稿")
        self.assertEqual(status["approval_prompt"]["risk"], "L3")
        step.dialog(None)
        status2 = await self.controller.handle({"op": "status", "task": task})
        self.assertNotIn("approval_prompt", status2)
