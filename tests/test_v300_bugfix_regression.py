"""Regression tests for v3.0.0 live-verification bugfixes and edge-case polish."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from desktop_smoke import Client  # noqa: E402
from open_computeruse.desktop_auth import AuthorizationPolicy  # noqa: E402
from open_computeruse.screen_marks import count_effective_controls  # noqa: E402
from open_computeruse.windows import WindowsObservationError  # noqa: E402
from test_phase2_playbooks_and_adaptive_wait import _FakeForegroundGuard  # noqa: E402
from test_tool_call_folding import _decode_multimodal_json, fixture_approvals, stage_hub  # noqa: E402

LEAN_ONLY_KEYS = ("button", "horizontal", "direction", "threshold", "amount", "method", "submit",
                  "coord_space", "count", "settle_ms", "poll_ms", "match", "case_sensitive")


def _sse_payload(body: bytes) -> dict:
    for line in body.splitlines():
        if line.startswith(b"data: "):
            return json.loads(line[6:])
    raise AssertionError(f"no SSE data event in {body[:200]!r}")


def _ocr_with(words: list[str]) -> dict:
    return {
        "words": [{"text": text, "rect": [1, 1, 20, 12]} for text in words],
        "coordinate_space": "image_pixels",
        "capture": {"rect": [0, 0, 64, 64], "width": 64, "height": 64},
    }


class V300BugfixRegressionTests(unittest.TestCase):
    def test_unregister_releases_implicit_window_leases_and_reclaims_ghost_locks(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                agent_a = Client(port, state.token())
                agent_b = Client(port, state.token())
                reg_a = agent_a.tool("agent_register", action="register", agent_id="agent-alpha", client_type="codex")
                self.assertEqual(reg_a["agent_id"], "agent-alpha")
                agent_b.tool("agent_register", action="register", agent_id="agent-beta", client_type="gemini")

                raw = agent_a.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                self.assertFalse(raw.get("isError", False), raw)

                # Agent B is blocked while Agent A holds the exclusive lease
                blocked = agent_b.tool("select_and_observe", denied=True, target="foreground")
                self.assertIn("LOCK_HELD", blocked["content"][0]["text"])

                # Unregistering Agent A must release its implicit window lease
                unreg = agent_a.tool("agent_register", action="unregister", agent_id="agent-alpha")
                self.assertGreaterEqual(unreg.get("released_leases", 0), 1)

                # Now Agent B can bind cleanly
                raw_b = agent_b.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                self.assertFalse(raw_b.get("isError", False), raw_b)

                # Ghost-lock fallback: if Agent B's registration expires/disappears without unregister, Agent A reclaims
                controls.hub._conn.execute("DELETE FROM agents WHERE agent_id = 'agent-beta'")
                controls.hub._conn.commit()
                agent_a.tool("agent_register", action="register", agent_id="agent-alpha", client_type="codex")
                raw_a2 = agent_a.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                self.assertFalse(raw_a2.get("isError", False), raw_a2)

    def test_select_and_observe_honors_include_ocr_when_need_vision_false(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                client = Client(port, state.token())
                strong_uia = {
                    "elements": [
                        {"name": "Send", "automation_id": "send_btn", "control_type": "Button",
                         "runtime_id": [7, 1], "enabled": True, "offscreen": False, "password": False},
                        {"name": "Body", "automation_id": "body", "control_type": "Edit",
                         "runtime_id": [7, 2], "enabled": True, "offscreen": False, "password": False},
                        {"name": "Search", "automation_id": "search_btn", "control_type": "Button",
                         "runtime_id": [7, 3], "enabled": True, "offscreen": False, "password": False},
                    ],
                    "focused_element": None,
                }
                with (
                    patch.object(observer, "inspect_state", lambda hwnd, **_: {**strong_uia, "window": observer.editor.copy()}),
                    patch.object(
                        observer,
                        "ocr_image",
                        lambda img, meta, *, region=None, cancelled=None: {
                            "words": [{"text": "OCR-FAST-PATH"}],
                            "coordinate_space": "screen_physical_pixels",
                        },
                        create=True,
                    ),
                ):
                    raw = client.result(
                        "tools/call",
                        {
                            "name": "select_and_observe",
                            "arguments": {"target": "foreground", "need_vision": False, "include_ocr": True},
                        },
                    )
                self.assertFalse(raw.get("isError", False), raw)
                meta, img = _decode_multimodal_json(raw)
                self.assertIsNone(img)
                self.assertFalse(meta["vision_fallback"])
                self.assertEqual(meta["ocr"]["status"], "ok")
                self.assertEqual(meta["ocr"]["words"][0]["text"], "OCR-FAST-PATH")

    def test_effective_controls_excludes_system_chrome_buttons(self):
        chrome_only = [
            {"name": "最小化", "automation_id": "Minimize", "control_type": "Button", "runtime_id": [1, 1], "enabled": True, "offscreen": False},
            {"name": "向下还原", "automation_id": "Restore", "control_type": "Button", "runtime_id": [1, 2], "enabled": True, "offscreen": False},
            {"name": "关闭", "automation_id": "Close", "control_type": "Button", "runtime_id": [1, 3], "enabled": True, "offscreen": False},
        ]
        self.assertEqual(count_effective_controls(chrome_only), 0)
        with_content = chrome_only + [
            {"name": "Send", "automation_id": "send_btn", "control_type": "Button", "runtime_id": [1, 4], "enabled": True, "offscreen": False},
        ]
        self.assertEqual(count_effective_controls(with_content), 1)

    def test_playbook_validation_error_and_call_extended_tool_self_filter(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                client = Client(port, state.token())
                bad_pb = client.tool(
                    "playbook",
                    denied=True,
                    action="save",
                    name="bad_pb",
                    target="desktop",
                    steps_json="[{}]",
                )
                msg = bad_pb["content"][0]["text"]
                self.assertIn("step[0].action", msg)
                self.assertIn("Expected step schema", msg)

                bad_ext = client.result(
                    "tools/call",
                    {"name": "call_extended_tool", "arguments": {"tool_name": "call_extended_tool_typo"}},
                )
                self.assertTrue(bad_ext.get("isError", False), bad_ext)
                ext_msg = bad_ext["content"][0]["text"]
                self.assertNotIn("Similar tools: call_extended_tool", ext_msg)

    def test_background_readonly_queries_and_capture_pixels_coordinate_space(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                desktop = controls.desktop
                desktop.transport = ("streamable-http", "s1")
                policy = AuthorizationPolicy(mode="duration", minutes=15, bundled_actions=frozenset({"observe_window"}))
                desktop.authorizations.policy = lambda: policy
                sess = desktop.authorizations.issue_session("ds-bg", desktop.transport, policy)
                bg_grant = desktop.authorizations.issue(
                    observer.other, desktop.transport, sess.token, policy,
                    background=True, application=desktop._window_app(observer.other),
                )
                fg_only_grant = desktop.authorizations.issue(
                    observer.other, desktop.transport,
                    desktop.authorizations.issue_session("ds-fg", desktop.transport, policy).token, policy,
                    background=False, application=desktop._window_app(observer.other),
                )

                # Background OCR labels coordinate_space as capture_pixels
                with patch.object(
                    observer,
                    "ocr_image",
                    lambda img, meta, *, region=None, cancelled=None: {"words": [{"text": "BG"}], "coordinate_space": "image_pixels"},
                    create=True,
                ):
                    ocr_res = desktop.ocr_capture(
                        bg_grant.token,
                        b"png",
                        {"foreground": False, "width": 640, "height": 340, "capture_size": [1536, 816]},
                    )
                    self.assertEqual(ocr_res["coordinate_space"], "capture_pixels")

                # Background match & verify_visible work on background=True lease
                with patch.object(
                    desktop,
                    "inspect_background",
                    return_value={
                        "elements": [{"name": "OK", "automation_id": "ok_btn", "control_type": "Button", "runtime_id": [9, 1], "enabled": True, "offscreen": False, "password": False}],
                        "truncated": False,
                    },
                ):
                    matched = desktop.match(bg_grant.token, "OK", None, "Button")
                    self.assertEqual(matched["runtime_id"], [9, 1])
                    vis = desktop.verify_visible(bg_grant.token, "OK", 0, True, control_type="Button")
                    self.assertTrue(vis["visible"])

                # get_screen_state reads the background window instead of failing on foreground_changed
                self.assertEqual(desktop.current_readonly(bg_grant.token)["hwnd"], observer.other["hwnd"])

                # Foreground-only lease gives accurate read-only message (no 'before sending input')
                with self.assertRaises(WindowsObservationError) as err:
                    desktop.match(fg_only_grant.token, "OK", None, "Button")
                self.assertNotIn("before sending input", str(err.exception))
                with self.assertRaises(WindowsObservationError) as state_err:
                    desktop.current_readonly(fg_only_grant.token)
                self.assertNotIn("before sending input", str(state_err.exception))

    def test_heartbeat_timeout_releases_window_leases(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                agent = Client(port, state.token())
                agent.tool("agent_register", action="register", agent_id="agent-timeout", client_type="codex")
                raw = agent.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                self.assertFalse(raw.get("isError", False), raw)
                meta, _ = _decode_multimodal_json(raw)
                lease = meta["lease"]
                self.assertIn(lease, controls.desktop.authorizations.grants)

                controls.hub._conn.execute("UPDATE agents SET expires_at = 0 WHERE agent_id = 'agent-timeout'")
                controls.hub._conn.commit()

                listed = agent.tool("agent_register", action="list")
                self.assertGreaterEqual(listed.get("expired_leases_released", 0), 1)
                self.assertNotIn(lease, controls.desktop.authorizations.grants)

    def test_vision_fallback_first_frame_keeps_full_dsl_and_drops_raw_accessibility(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                client = Client(port, state.token())
                raw = client.result(
                    "tools/call",
                    {"name": "select_and_observe", "arguments": {"target": "foreground", "full_tree": False}},
                )
                self.assertFalse(raw.get("isError", False), raw)
                meta, img = _decode_multimodal_json(raw)
                # FixtureObserver exposes a single control, so the first frame falls back to vision.
                self.assertTrue(meta["vision_fallback"])
                self.assertIsNotNone(img)
                self.assertEqual(meta["uia_mode"], "full")
                self.assertFalse(meta["unchanged"])
                self.assertNotIn("UIA_DELTA: UNCHANGED", meta["uia_dsl"])
                self.assertIn("e", meta["uia_dsl"])
                self.assertNotIn("accessibility", meta)

    def test_playbook_run_splits_images_and_keeps_final_observation_lean(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                client = Client(port, state.token())
                client.tool(
                    "playbook",
                    action="save",
                    name="safe_flow",
                    target="desktop",
                    window_hint="First document",
                    steps_json=json.dumps([{"action": "press_keys", "key": "right"}]),
                )
                client.tool(
                    "playbook",
                    action="save",
                    name="failing_flow",
                    target="desktop",
                    window_hint="First document",
                    steps_json=json.dumps([{"action": "click_element", "name": "__NoSuchControl__"}]),
                )
                with (
                    fixture_approvals(),
                    patch("open_computeruse.desktop.send_input", return_value=1),
                    patch("open_computeruse.batch_control.ForegroundGuard", _FakeForegroundGuard),
                ):
                    ok_raw = client.result(
                        "tools/call", {"name": "playbook", "arguments": {"action": "run", "name": "safe_flow"}},
                    )
                    self.assertFalse(ok_raw.get("isError", False), ok_raw)
                    ok_text = next(b["text"] for b in ok_raw["content"] if b["type"] == "text")
                    self.assertEqual(len(ok_raw["content"]), 1)
                    self.assertNotIn("image_base64", ok_text)
                    self.assertNotIn('"elements"', ok_text)
                    ok_payload = json.loads(ok_text)
                    self.assertTrue(ok_payload["ok"])
                    self.assertNotIn("image_base64", ok_payload["final_observation"])
                    self.assertNotIn("elements", ok_payload["final_observation"])
                    self.assertIn("uia_dsl", ok_payload["final_observation"])
                    # A successful replay never spends image tokens.
                    self.assertFalse(any(block["type"] == "image" for block in ok_raw["content"]))
                    self.assertTrue(ok_raw["structuredContent"]["ok"])

                    fail_raw = client.result(
                        "tools/call",
                        {
                            "name": "playbook",
                            "arguments": {"action": "run", "name": "failing_flow", "need_vision_on_fail": True},
                        },
                    )
                self.assertFalse(fail_raw.get("isError", False), fail_raw)
                self.assertEqual(len(fail_raw["content"]), 2)
                fail_text = next(b["text"] for b in fail_raw["content"] if b["type"] == "text")
                self.assertNotIn("image_base64", fail_text)
                self.assertNotIn('"elements"', fail_text)
                fail_payload = json.loads(fail_text)
                self.assertFalse(fail_payload["ok"])
                self.assertNotIn("elements", fail_payload["final_observation"])
                self.assertIn("heal_context", fail_payload)
                image_blocks = [block for block in fail_raw["content"] if block["type"] == "image"]
                self.assertEqual(len(image_blocks), 1)
                self.assertTrue(image_blocks[0]["data"])
                self.assertTrue(image_blocks[0]["mimeType"].startswith("image/"))

    def test_find_element_returns_scanned_node_when_background_tree_is_truncated(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                desktop = controls.desktop
                client = Client(port, state.token())
                with (
                    patch.object(observer, "screenshot_background", observer.screenshot, create=True),
                    patch(
                        "open_computeruse.desktop.request_background",
                        return_value={"elements": [observer.edit.copy()], "window": observer.other},
                    ),
                ):
                    raw = client.result(
                        "tools/call",
                        {
                            "name": "select_and_observe",
                            "arguments": {"target": "match", "window_hint": "Second", "background": True, "annotate": False},
                        },
                    )
                self.assertFalse(raw.get("isError", False), raw)
                meta, _ = _decode_multimodal_json(raw)
                lease = meta["lease"]
                self.assertTrue(meta["background"])

                hit = {"name": "OK", "automation_id": "ok_btn", "control_type": "Button",
                       "runtime_id": [9, 1], "enabled": True, "offscreen": False, "password": False}
                with patch.object(desktop, "inspect_background", return_value={"elements": [hit], "truncated": True}):
                    found = client.tool("find_element", lease=lease, name="OK")
                self.assertEqual(found["runtime_id"], [9, 1])
                self.assertTrue(found["scan_truncated"])

                with patch.object(desktop, "inspect_background", return_value={"elements": [], "truncated": True}):
                    missed = client.tool("find_element", denied=True, lease=lease, name="OK")
                self.assertIn("[uia_unavailable]", missed["content"][0]["text"])

                with patch.object(desktop, "inspect_background", return_value={"elements": [], "truncated": False}):
                    absent = client.tool("find_element", denied=True, lease=lease, name="OK")
                self.assertIn("[control_unavailable]", absent["content"][0]["text"])

    def test_concurrent_tool_calls_on_one_session_never_terminate_it(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                client = Client(port, state.token())
                for tag in ("shared", "unique"):
                    registered = client.tool("agent_register", action="register", agent_id=f"conc-{tag}")
                    self.assertEqual(registered["agent_id"], f"conc-{tag}")
                raw = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                self.assertFalse(raw.get("isError", False), raw)
                lease = _decode_multimodal_json(raw)[0]["lease"]

                def calls(tag, resource):
                    return [
                        ("observe_compact", {"lease": lease, "include_screenshot": False}),
                        ("playbook", {"action": "list"}),
                        ("hub_lock", {"action": "acquire", "resource": resource,
                                      "agent_id": f"conc-{tag}", "ttl_s": 10}),
                        ("get_audit_log", {"limit": 5}),
                    ]

                def fire(entry, request_id):
                    name, arguments = entry
                    connection = HTTPConnection("127.0.0.1", port, timeout=30)
                    try:
                        message = {"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                                   "params": {"name": name, "arguments": arguments}}
                        connection.request("POST", "/mcp", json.dumps(message), client.headers)
                        response = connection.getresponse()
                        return response.status, response.read()
                    finally:
                        connection.close()

                async def run_all(entries, ids):
                    return await asyncio.gather(
                        *(asyncio.to_thread(fire, entry, rid) for entry, rid in zip(entries, ids)),
                    )

                for label, entries, ids in (
                    # Fan-out clients reuse one JSON-RPC id; every sibling must still answer.
                    ("shared-id", calls("shared", "path:C:/Windows"), [11, 11, 11, 11]),
                    ("unique-id", calls("unique", "path:C:/Program Files"), [21, 22, 23, 24]),
                ):
                    replies = asyncio.run(run_all(entries, ids))
                    for (name, _), (status, body) in zip(entries, replies):
                        self.assertEqual(status, 200, (label, name, body[:200]))
                        payload = _sse_payload(body)
                        self.assertNotIn("error", payload, (label, name, payload))
                        self.assertFalse(payload["result"].get("isError", False), (label, name, payload))
                        self.assertNotIn(b"terminated", body.lower(), (label, name))
                        if name == "hub_lock":
                            lock_result = json.loads(payload["result"]["content"][0]["text"])
                            self.assertTrue(lock_result["ok"], (label, lock_result))

    def test_observe_compact_returns_lean_dsl_and_full_tree_only_on_demand(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                client = Client(port, state.token())
                raw = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                lease = _decode_multimodal_json(raw)[0]["lease"]

                compact = client.tool("observe_compact", lease=lease, include_screenshot=False)
                self.assertEqual(len(compact["content"]), 1)
                meta = json.loads(compact["content"][0]["text"])
                self.assertIn("uia_dsl", meta)
                self.assertIn(meta["uia_mode"], {"full", "delta"})
                self.assertIn("effective_controls", meta)
                self.assertNotIn("accessibility", meta)
                self.assertNotIn("elements", meta)

                deeper = json.loads(client.tool(
                    "observe_compact", lease=lease, include_screenshot=False, full_tree=True,
                )["content"][0]["text"])
                self.assertIn("elements", deeper["accessibility"])

                shot = client.tool("observe_compact", lease=lease)
                self.assertTrue(any(block["type"] == "image" for block in shot["content"]))
                shot_text = next(block["text"] for block in shot["content"] if block["type"] == "text")
                self.assertNotIn("image_base64", shot_text)

    def test_playbook_failure_stop_reason_keeps_plain_text_and_native_candidates(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                client = Client(port, state.token())
                client.tool(
                    "playbook",
                    action="save",
                    name="wait_flow",
                    target="desktop",
                    window_hint="First document",
                    steps_json=json.dumps([{"action": "wait_text", "text": "__Never__", "timeout_s": 0.2}]),
                )
                with (
                    fixture_approvals(),
                    patch.object(observer, "ocr_window", lambda hwnd, language="eng", *, region=None, cancelled=None:
                                 _ocr_with(["Other"]), create=True),
                    patch("open_computeruse.desktop.send_input", return_value=1),
                    patch("open_computeruse.batch_control.ForegroundGuard", _FakeForegroundGuard),
                ):
                    result = client.tool("playbook", action="run", name="wait_flow")
                self.assertFalse(result["ok"])
                stop = result["heal_context"]["stop_reason"]
                self.assertEqual(stop["code"], "WAIT_TEXT_TIMEOUT")
                self.assertFalse(stop["message"].lstrip().startswith("{"))
                self.assertNotIn('\\"', stop["message"])
                self.assertIsInstance(stop.get("ocr_candidates"), list)
                failed_step = result["heal_context"]["failed_step"]
                self.assertEqual(failed_step["action"], "wait_text")
                for key in ("button", "horizontal", "direction", "threshold"):
                    self.assertNotIn(key, failed_step)

    def test_playbook_steps_round_trip_without_unrelated_defaults(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with fixture_approvals(), stage_hub(root, listener) as (state, controls, observer, port):
                client = Client(port, state.token())
                client.tool(
                    "playbook",
                    action="save",
                    name="lean_flow",
                    target="desktop",
                    window_hint="First document",
                    steps_json=json.dumps([{"action": "wait_text", "text": "Gemini", "timeout_s": 1}]),
                )
                saved = client.tool("playbook", action="get", name="lean_flow")["playbook"]
                step = saved["steps"][0]
                self.assertEqual(step["action"], "wait_text")
                self.assertEqual(step["text"], "Gemini")
                self.assertEqual(step["timeout_s"], 1)
                for key in LEAN_ONLY_KEYS:
                    self.assertNotIn(key, step, key)

                patched = client.tool(
                    "playbook", action="patch_step", name="lean_flow", step_index=0,
                    step_json=json.dumps({"action": "wait_text", "text": "Gemini", "timeout_s": 2}),
                )["playbook"]
                self.assertEqual(patched["steps"][0]["timeout_s"], 2)
                for key in LEAN_ONLY_KEYS:
                    self.assertNotIn(key, patched["steps"][0], key)

                client.tool(
                    "playbook",
                    action="save",
                    name="key_flow",
                    target="desktop",
                    window_hint="First document",
                    steps_json=json.dumps([{"action": "press_keys", "key": "right"}]),
                )
                with (
                    fixture_approvals(),
                    patch("open_computeruse.desktop.send_input", return_value=1),
                    patch("open_computeruse.batch_control.ForegroundGuard", _FakeForegroundGuard),
                ):
                    run = client.tool("playbook", action="run", name="key_flow")
                self.assertTrue(run["ok"])
                self.assertEqual(run["completed_steps"], 1)


if __name__ == "__main__":
    unittest.main()
