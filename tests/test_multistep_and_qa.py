"""Tests for multi-step candidates, post-observation evidence, approval prompt sync, and read-only peek."""

from __future__ import annotations

import asyncio
import secrets
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock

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
                {"name": "密码", "control_type": "Edit", "password": True, "rect": [100, 60, 240, 90]},
            ]
        }
        self.desktop = SimpleNamespace(observer=observer)
        self.hub = Mock()
        self.controls = SimpleNamespace(stopped=event, cancelled=event, paused=event, desktop=self.desktop, hub=self.hub)
        self.controller = TextSteps(self.controls)

    async def test_peek_is_read_only_and_does_not_disturb_active_step(self):
        task = secrets.token_hex(16)
        step = self.controller.active[task] = Step(self.controls, False)
        step.phase = "executing"
        step.snapshot = "snap1"
        res = await self.controller.handle({"op": "peek", "hwnd": 1001, "pixels": False})
        self.assertEqual(res["state"], "peeked")
        self.assertEqual(res["view"]["title"], "测试窗口")
        # Password element must be excluded from peek controls.
        names = [c["name"] for c in res["view"]["controls"]]
        self.assertEqual(names, ["保存"])
        # Active step remains untouched and no foreground lock acquired.
        self.assertIs(self.controller.active[task], step)
        self.hub.try_acquire_lock.assert_not_called()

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
