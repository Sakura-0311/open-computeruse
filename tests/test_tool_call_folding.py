"""Tests for Tool-Call Folding: select_and_observe, flat batch_actions, Fail-Fast safety, and compact post_observation."""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image
import pytest

from desktop_smoke import Client, FixtureObserver, fixture_approvals
from open_computeruse.batch_control import BatchControl
from open_computeruse.macos_permissions import (
    MACOS_SCREEN_CAPTURE_SETTINGS_URL,
    MACOS_SCREEN_RECORDING_DENIED,
    MacOSPermissionError,
)
from open_computeruse.state import LocalState
from test_multi_agent_coordination import admin_request, stage_hub


def _allow_auto_apps(root: Path, fixture: FixtureObserver) -> None:
    (root / "policy.json").write_text(
        json.dumps({
            "version": 1,
            "local_approval_mode": "policy_auto",
            "auto_approve_processes": ["Notepad.exe", "explorer.exe"],
        }),
        encoding="utf-8",
    )


def _decode_multimodal_json(raw_result: dict) -> tuple[dict, bytes | None]:
    blocks = raw_result.get("content", [])
    text_block = next(b for b in blocks if b["type"] == "text")
    meta = json.loads(text_block["text"])
    img_block = next((b for b in blocks if b["type"] == "image"), None)
    import base64

    img_bytes = base64.b64decode(img_block["data"]) if img_block else None
    return meta, img_bytes


def test_select_and_observe_foreground_match_ambiguous_and_not_found() -> None:
    with TemporaryDirectory() as tmp, socket.socket() as listener:
        root = Path(tmp)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with (
            fixture_approvals(),
            stage_hub(root, listener) as (state, controls, observer, port),
        ):
            client = Client(port, state.token())

            # 1) Default foreground binding + observation in 1 call
            raw_fg = client.result("tools/call", {
                "name": "select_and_observe",
                "arguments": {"target": "foreground", "annotate": True, "max_edge": 960},
            })
            assert not raw_fg.get("isError", False), raw_fg
            meta_fg, img_fg = _decode_multimodal_json(raw_fg)
            assert meta_fg["lease"]
            assert meta_fg["observation"]
            assert meta_fg["window"]["process"].lower() == "notepad.exe"
            # The raw UIA tree is condensed into the compact DSL; the elements array is not echoed.
            assert "accessibility" not in meta_fg
            assert meta_fg["uia_mode"] == "full"
            assert "Editor" in meta_fg["uia_dsl"]
            assert img_fg is not None
            with Image.open(BytesIO(img_fg)) as im:
                assert max(im.size) <= 960

            # 2) Match unique window by hint ("second")
            with (
                patch.object(observer, "screenshot_background", observer.screenshot, create=True),
                patch("open_computeruse.desktop.request_background", return_value={"elements": [observer.edit.copy()], "window": observer.other}),
            ):
                raw_match = client.result("tools/call", {
                    "name": "select_and_observe",
                    "arguments": {"target": "match", "window_hint": "Second", "background": True, "annotate": False},
                })
            assert not raw_match.get("isError", False), raw_match
            meta_m, _ = _decode_multimodal_json(raw_match)
            assert meta_m["window"]["title"] == observer.other["title"]
            assert meta_m["background"] is True

            # 3) Zero match -> WINDOW_NOT_FOUND with candidate list
            missing = client.tool(
                "select_and_observe",
                denied=True,
                target="match",
                window_hint="__NoSuchWindowXYZ__",
            )
            err_missing = missing["content"][0]["text"]
            assert "WINDOW_NOT_FOUND" in err_missing
            assert "notepad.exe" in err_missing.lower()

            # 4) Multiple matches -> AMBIGUOUS_WINDOW (add matching duplicate title)
            third = {
                **observer.other,
                "hwnd": 9003,
                "title": "Untitled - Notepad Extra",
                "process": "Notepad.exe",
            }
            orig_list = observer.list_windows
            with patch.object(observer, "list_windows", lambda: [*orig_list(), third]):
                ambig = client.tool(
                    "select_and_observe",
                    denied=True,
                    target="match",
                    window_hint="Notepad",
                )
            err_ambig = ambig["content"][0]["text"]
            assert "AMBIGUOUS_WINDOW" in err_ambig
            assert "Notepad Extra" in err_ambig


def test_select_and_observe_propagates_macos_tcc_error_with_deep_link() -> None:
    with TemporaryDirectory() as tmp, socket.socket() as listener:
        root = Path(tmp)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with (
            fixture_approvals(),
            stage_hub(root, listener) as (state, _controls, observer, port),
        ):
            client = Client(port, state.token())

            def deny_capture(_hwnd):
                raise MacOSPermissionError(
                    MACOS_SCREEN_RECORDING_DENIED,
                    "Screen Recording denied.",
                    settings_url=MACOS_SCREEN_CAPTURE_SETTINGS_URL,
                )

            with patch.object(observer, "screenshot", side_effect=deny_capture):
                denied = client.tool("select_and_observe", denied=True, target="foreground")
            txt = denied["content"][0]["text"]
            assert MACOS_SCREEN_RECORDING_DENIED in txt
            assert MACOS_SCREEN_CAPTURE_SETTINGS_URL in txt


def test_batch_actions_flat_schema_combo_and_post_observation() -> None:
    with TemporaryDirectory() as tmp, socket.socket() as listener:
        root = Path(tmp)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with (
            patch.object(BatchControl, "start"),
            patch("open_computeruse.desktop.send_input") as mock_send,
            patch("open_computeruse.desktop.user32") as mock_user32,
            patch("open_computeruse.foreground_guard.pointer_at", return_value=True),
            fixture_approvals(),
            stage_hub(root, listener) as (state, _controls, observer, port),
        ):
            mock_user32.SetPhysicalCursorPos.return_value = 1
            client = Client(port, state.token())

            # Verify flat step schema (no oneOf inside steps.items)
            tools = client.result("tools/list", {})["tools"]
            batch_tool = next(t for t in tools if t["name"] == "batch_actions")
            steps_schema_text = json.dumps(batch_tool["inputSchema"])
            assert '"oneOf"' not in steps_schema_text

            # Bind & observe in 1 call
            raw_fg = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
            meta_fg, _ = _decode_multimodal_json(raw_fg)
            lease = meta_fg["lease"]
            obs_token = meta_fg["observation"]

            # Execute combo: click -> type_text -> press_keys -> wait
            observer.focus = observer.edit
            observer.edit.update(editable=True, control_type="Edit", password=False, enabled=True)
            combo = client.tool(
                "batch_actions",
                lease=lease,
                observation=obs_token,
                settle_ms=50,
                steps=[
                    {"action": "click", "x": 40, "y": 40},
                    {"action": "type_text", "text": "hello"},
                    {"action": "press_keys", "key": "enter"},
                    {"action": "wait", "wait_ms": 60},
                ],
            )
            assert combo["failed_index"] is None
            assert combo["total_steps"] == 4
            assert len(combo["completed_steps"]) == 4
            assert mock_send.call_count >= 3
            post = combo["post_observation"]
            assert post["status"] == "ok"
            assert post["mode"] == "compact"
            assert post["image_format"] == "webp"
            assert max(post["width"], post["height"]) <= 960
            assert post["observation"] and post["observation"] != obs_token


def test_batch_actions_validation_limits_and_fail_fast_guards() -> None:
    with TemporaryDirectory() as tmp, socket.socket() as listener:
        root = Path(tmp)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with (
            patch.object(BatchControl, "start"),
            patch("open_computeruse.desktop.send_input") as mock_send,
            fixture_approvals(),
            stage_hub(root, listener, hub_local_token="secret-hub-token") as (state, controls, observer, port),
        ):
            client = Client(port, state.token())
            raw_fg = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
            lease = _decode_multimodal_json(raw_fg)[0]["lease"]

            # 1) > 8 steps rejected
            client.tool("batch_actions", denied=True, lease=lease, steps=[{"action": "wait", "wait_ms": 50}] * 9)
            # 2) > 5000ms cumulative wait rejected (e.g., 3 * 1800ms = 5400ms)
            client.tool("batch_actions", denied=True, lease=lease, steps=[{"action": "wait", "wait_ms": 1800}] * 3)

            # 3) Step 2 triggers Esc emergency stop -> Step 3 never executes, skips settle_ms & screenshot
            called_actions: list[str] = []

            def failing_press(_lease, key):
                called_actions.append(f"press:{key}")
                controls.stop()
                return {"delivered": True}

            def guard_step3(_lease, text):
                called_actions.append(f"type:{text}")
                return {"delivered": True}

            with (
                patch.object(controls.desktop, "press", side_effect=failing_press),
                patch.object(controls.desktop, "type_text", side_effect=guard_step3),
                patch.object(observer, "screenshot", side_effect=AssertionError("No post screenshot on emergency stop")),
            ):
                stopped_res = client.tool(
                    "batch_actions",
                    lease=lease,
                    settle_ms=1200,
                    steps=[
                        {"action": "wait", "wait_ms": 50},
                        {"action": "press_keys", "key": "enter"},
                        {"action": "type_text", "text": "must_never_run"},
                    ],
                )
            assert stopped_res["stopped_at_index"] == 1
            assert stopped_res["stop_reason"] == "emergency_stop"
            assert stopped_res["post_observation"]["reason"] == "emergency_stop"
            assert stopped_res["post_observation"]["post_observation_skipped"] is True
            assert "type:must_never_run" not in called_actions


def test_batch_actions_fail_fast_on_lock_release_focus_drift_and_password_field() -> None:
    with TemporaryDirectory() as tmp, socket.socket() as listener:
        root = Path(tmp)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with (
            patch.object(BatchControl, "start"),
            patch("open_computeruse.desktop.send_input") as mock_send,
            fixture_approvals(),
            stage_hub(root, listener, hub_local_token="secret-hub-token") as (state, controls, observer, port),
        ):
            client = Client(port, state.token())
            raw_fg = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
            lease = _decode_multimodal_json(raw_fg)[0]["lease"]

            # 1) External /_hub/admin/release-all-locks revokes foreground_input mid-batch -> Step 2 blocked
            def release_locks_on_step0(_lease, value):
                code, _ = admin_request(port, "POST", "/_hub/admin/release-all-locks", "secret-hub-token")
                assert code == 200
                return {"delivered": True}

            with patch.object(controls.desktop, "type_text", side_effect=release_locks_on_step0):
                res_lock = client.tool(
                    "batch_actions",
                    lease=lease,
                    settle_ms=0,
                    steps=[
                        {"action": "type_text", "text": "step0"},
                        {"action": "press_keys", "key": "enter"},
                    ],
                )
            assert res_lock["stopped_at_index"] == 1
            assert res_lock["stop_reason"] == "LOCK_HELD"
            mock_send.assert_not_called()

            # 2) Window focus drift after step 0 -> Step 1 blocked immediately
            def drift_focus(_lease, value):
                observer.active = observer.other
                return {"delivered": True}

            with patch.object(controls.desktop, "type_text", side_effect=drift_focus):
                res_drift = client.tool(
                    "batch_actions",
                    lease=lease,
                    settle_ms=0,
                    steps=[
                        {"action": "type_text", "text": "step0"},
                        {"action": "press_keys", "key": "enter"},
                    ],
                )
            assert res_drift["stopped_at_index"] in (0, 1)
            assert res_drift["stop_reason"] == "foreground_changed"
            mock_send.assert_not_called()

            # 3) Password box interception mid-batch -> step 1 aborted, step 2 never runs
            observer.active = observer.editor
            observer.edit["password"] = True
            observer.edit["editable"] = True
            step2_ran = False

            def step2_probe(_lease, key):
                nonlocal step2_ran
                step2_ran = True
                return {"delivered": True}

            with patch.object(controls.desktop, "press", side_effect=step2_probe):
                res_pwd = client.tool(
                    "batch_actions",
                    lease=lease,
                    settle_ms=0,
                    steps=[
                        {"action": "wait", "wait_ms": 50},
                        {"action": "type_text", "text": "secret123"},
                        {"action": "press_keys", "key": "enter"},
                    ],
                )
            assert res_pwd["stopped_at_index"] == 1
            assert res_pwd["stop_reason"] == "focus_changed"
            assert step2_ran is False


def test_default_compact_post_observation_skip_and_graceful_degradation() -> None:
    with TemporaryDirectory() as tmp, socket.socket() as listener:
        root = Path(tmp)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with (
            patch("open_computeruse.desktop.send_input") as mock_send,
            patch("open_computeruse.desktop.user32") as mock_user32,
            patch("open_computeruse.foreground_guard.pointer_at", return_value=True),
            fixture_approvals(),
            stage_hub(root, listener) as (state, controls, observer, port),
        ):
            mock_user32.SetPhysicalCursorPos.return_value = 1
            client = Client(port, state.token())

            raw_fg = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
            meta_fg, _ = _decode_multimodal_json(raw_fg)
            lease = meta_fg["lease"]
            obs1 = meta_fg["observation"]

            # 1) Default compact post_observation returns valid new observation token + WebP <= 960
            res1 = client.tool("click", lease=lease, observation=obs1, x=40, y=40)
            assert res1["delivered"] is True
            post1 = res1["post_observation"]
            assert post1["status"] == "ok"
            assert post1["mode"] == "compact"
            assert post1["image_format"] == "webp"
            assert max(post1["width"], post1["height"]) <= 960
            obs2 = post1["observation"]
            assert obs2 and obs2 != obs1

            # 2) Use chained obs2 directly in next click without calling observe_window!
            res2 = client.tool("click", lease=lease, observation=obs2, x=42, y=42, post_observation="none")
            assert res2["delivered"] is True
            assert "post_observation" not in res2

            # 3) Graceful degradation: if screenshot fails AFTER click delivered, action still succeeds!
            orig_screenshot = observer.screenshot

            obs3 = client.result("tools/call", {"name": "observe_window", "arguments": {"lease": lease}})
            obs3_meta, _ = _decode_multimodal_json(obs3)
            calls_before = mock_send.call_count

            def fail_after_click(hwnd):
                if mock_send.call_count > calls_before:
                    raise OSError("Window closed right after click")
                return orig_screenshot(hwnd)

            with patch.object(observer, "screenshot", side_effect=fail_after_click):
                res3 = client.tool("click", lease=lease, observation=obs3_meta["observation"], x=45, y=45)
            assert res3["delivered"] is True
            assert res3["post_observation"]["post_observation_skipped"] is True
            assert mock_send.call_count > calls_before
