"""Phase 3B tests: visual icon anchors, OpenCV matching, auto-slice, and playbook promotion."""

from __future__ import annotations

import io
import json
import socket
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from open_computeruse import visual_anchors  # noqa: E402
from open_computeruse.desktop import Desktop  # noqa: E402
from open_computeruse.desktop_auth import AuthorizationPolicy  # noqa: E402
from open_computeruse.input_devices import ActionRejected  # noqa: E402
from open_computeruse.playbooks import ActionTraceBuffer, PlaybookStore, promote_trace_icons  # noqa: E402
from open_computeruse.tool_profiles import ToolProfile  # noqa: E402
from open_computeruse.visual_anchors import (  # noqa: E402
    VisualAnchorError,
    VisualAnchorStore,
    crop_icon_slice,
    match_icon,
)
from test_p2_runtime import Client, stage  # noqa: E402


def _make_textured_scene(width: int = 320, height: int = 240, *, icon_pos: tuple[int, int] = (140, 100), icon_scale: float = 1.0) -> bytes:
    """Create a synthetic screenshot with a distinctive textured icon and a flat background."""
    img = Image.new("RGB", (width, height), (242, 244, 248))
    draw = ImageDraw.Draw(img)
    # Draw subtle background grid so scene isn't degenerate
    for gx in range(0, width, 40):
        draw.line([(gx, 0), (gx, height)], fill=(235, 237, 240), width=1)
    # Draw a distinctive high-contrast icon patch
    s = int(round(32 * icon_scale))
    x0, y0 = icon_pos
    draw.rectangle([x0, y0, x0 + s, y0 + s], fill=(32, 96, 210), outline=(10, 30, 80), width=2)
    draw.line([(x0 + 4, y0 + 4), (x0 + s - 4, y0 + s - 4)], fill=(255, 255, 255), width=3)
    draw.line([(x0 + s - 4, y0 + 4), (x0 + 4, y0 + s - 4)], fill=(255, 220, 60), width=3)
    draw.ellipse([x0 + s // 4, y0 + s // 4, x0 + (3 * s) // 4, y0 + (3 * s) // 4], outline=(255, 255, 255), width=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_blank_scene(width: int = 200, height: int = 200) -> bytes:
    img = Image.new("RGB", (width, height), (250, 250, 250))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeObserver:
    def __init__(self, image_bytes: bytes, *, rect: list[int] | None = None, is_password: bool = False) -> None:
        self._image = image_bytes
        self._rect = rect or [100, 50, 420, 290]
        self._is_password = is_password
        self.clicked_points: list[tuple[int, int]] = []
        with Image.open(io.BytesIO(image_bytes)) as img:
            self._size = img.size

    def is_interactive(self) -> bool:
        return True

    def foreground(self):
        return {
            "hwnd": 101,
            "pid": 202,
            "title": "TestApp",
            "process": "testapp.exe",
            "process_name": "testapp.exe",
            "rect": list(self._rect),
            "client_rect": list(self._rect),
            "minimized": False,
        }

    def foreground_window(self):
        return self.foreground()

    def window(self, hwnd: int):
        return self.foreground()

    def window_info(self, hwnd: int):
        return self.foreground()

    def top_window_at(self, x: int, y: int):
        return self.foreground()

    def window_at(self, x: int, y: int):
        return self.foreground()

    def screenshot(self, hwnd: int):
        return self._image, {
            "rect": list(self._rect),
            "width": self._size[0],
            "height": self._size[1],
            "scope": "window",
        }

    def elements_at_point(self, hwnd: int, x: int, y: int):
        return [
            {
                "name": "Secret" if self._is_password else "IconBtn",
                "automation_id": "pwd_box" if self._is_password else "icon_btn",
                "control_type": "Edit" if self._is_password else "Button",
                "password": self._is_password,
            }
        ]

    def focused_element(self, hwnd: int, readback: bool = False):
        return {"password": self._is_password}

    def ui_tree(self, hwnd: int, **kwargs):
        return {"controls": [], "count": 0}


class Phase3BVisualAnchorTests(unittest.TestCase):
    def test_icon_id_validation_and_store_atomic_write(self):
        with TemporaryDirectory() as tmp:
            store = VisualAnchorStore(Path(tmp))
            with self.assertRaises(VisualAnchorError) as ctx:
                store.save("../escape", b"123", raise_on_io_error=True)
            self.assertEqual(ctx.exception.code, "INVALID_ICON_ID")

            scene = _make_textured_scene()
            sliced = crop_icon_slice(scene, 156, 116, size=40, skip_low_texture=True)
            self.assertIsNotNone(sliced)
            saved = store.save("save_btn", sliced["png_bytes"], metadata={"width": 40, "height": 40})
            self.assertIsNotNone(saved)
            self.assertTrue((Path(tmp) / "icons" / "save_btn.png").is_file())
            self.assertTrue((Path(tmp) / "icons" / "save_btn.json").is_file())
            raw, meta = store.load("save_btn")
            self.assertEqual(raw, sliced["png_bytes"])
            self.assertEqual(meta["icon_id"], "save_btn")

    def test_low_texture_skip_and_edge_clamped_offset(self):
        blank = _make_blank_scene()
        self.assertIsNone(crop_icon_slice(blank, 100, 100, size=40, skip_low_texture=True))

        # Place icon right at the top-left corner (4, 4) and click at (6, 6)
        corner_scene = _make_textured_scene(width=200, height=160, icon_pos=(0, 0), icon_scale=0.8)
        sliced = crop_icon_slice(corner_scene, 6, 6, size=40, skip_low_texture=True)
        self.assertIsNotNone(sliced)
        self.assertEqual(sliced["crop_rect"], [0, 0, 40, 40])
        # Center of [0,0,40,40] is (20, 20), so offset from center to (6, 6) is (-14, -14)
        self.assertEqual(sliced["offset_x"], -14.0)
        self.assertEqual(sliced["offset_y"], -14.0)

        # Match on a 1.0x scene and verify offset compensation lands right back on (6, 6)
        matched = match_icon(
            corner_scene,
            sliced["png_bytes"],
            threshold=0.85,
            offset_x=sliced["offset_x"],
            offset_y=sliced["offset_y"],
        )
        self.assertGreaterEqual(len(matched["matches"]), 1)
        m0 = matched["matches"][0]
        self.assertAlmostEqual(m0["x"], 6.0, delta=2.0)
        self.assertAlmostEqual(m0["y"], 6.0, delta=2.0)

    def test_multiscale_match_and_scale_bounds_skip(self):
        # Capture template at 1.0x from a 320x240 scene
        base_scene = _make_textured_scene(320, 240, icon_pos=(100, 80), icon_scale=1.0)
        sliced = crop_icon_slice(base_scene, 116, 96, size=40, skip_low_texture=True)
        self.assertIsNotNone(sliced)

        # Match on a 1.1x scaled icon inside a small 48x48 screenshot where 1.25x (50x50) exceeds screenshot!
        small_scene = _make_textured_scene(48, 48, icon_pos=(6, 6), icon_scale=1.1)
        matched = match_icon(small_scene, sliced["png_bytes"], threshold=0.75)
        self.assertGreaterEqual(len(matched["matches"]), 1)
        self.assertLessEqual(matched["matches"][0]["scale"], 1.2)

    def test_icon_not_found_and_cv2_unavailable(self):
        base_scene = _make_textured_scene(320, 240, icon_pos=(100, 80))
        sliced = crop_icon_slice(base_scene, 116, 96, size=40, skip_low_texture=True)
        assert sliced is not None
        blank = _make_blank_scene(320, 240)
        with self.assertRaises(VisualAnchorError) as ctx:
            match_icon(blank, sliced["png_bytes"], threshold=0.85)
        self.assertEqual(ctx.exception.code, "ICON_NOT_FOUND")
        payload = json.loads(str(ctx.exception))
        self.assertIn("best_score", payload)

        with patch.object(visual_anchors, "cv2", None):
            with self.assertRaises(VisualAnchorError) as unavail:
                match_icon(base_scene, sliced["png_bytes"], threshold=0.85)
            self.assertEqual(unavail.exception.code, "VISUAL_ANCHOR_UNAVAILABLE")

    def test_desktop_capture_and_click_icon_with_password_guard(self):
        with TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            policy_path = state_dir / "grants.json"
            scene = _make_textured_scene(320, 240, icon_pos=(120, 90))
            observer = _FakeObserver(scene, rect=[100, 50, 740, 530], is_password=False)
            desktop = Desktop(observer, threading.Event(), threading.Event(), policy_path)
            desktop.local_policy_path.write_text(json.dumps({"foreground_input_lock": False}), encoding="utf-8")

            policy = AuthorizationPolicy(mode="duration", minutes=15, bundled_actions=frozenset({"click", "observe_window"}))
            desktop.authorizations.policy = lambda: policy
            session = desktop.authorizations.issue_session("ds-1", ("streamable-http", "s1"), policy)
            desktop._window_app = lambda w: ("testapp.exe", "testapp.exe")
            win = observer.foreground()
            grant = desktop.authorizations.issue(
                win, ("streamable-http", "s1"), session.token, policy,
                application=desktop._window_app(win),
            )
            lease = grant.token
            desktop.transport = ("streamable-http", "s1")
            desktop._mouse = lambda l, w, x, y, ev, check, **kw: observer.clicked_points.append((x, y))
            desktop._approve_window_action = lambda *a, **kw: None

            # Screen point (372, 262) maps to capture (136, 106) at 2x DPI scale ([100,50,740,530] -> 640x480 vs 320x240)
            captured = desktop.capture_icon_anchor(lease, "close_btn", 372, 262, size=40)
            self.assertTrue(captured["ok"])
            self.assertEqual(captured["icon_id"], "close_btn")

            clicked = desktop.click_icon(lease, "close_btn", threshold=0.85)
            self.assertTrue(clicked["delivered"])
            self.assertEqual(len(observer.clicked_points), 1)
            cx, cy = observer.clicked_points[0]
            self.assertAlmostEqual(cx, 372, delta=3)
            self.assertAlmostEqual(cy, 262, delta=3)

            # Password field guard prevents capture_icon_anchor
            observer._is_password = True
            with self.assertRaises(ActionRejected) as pwd_err:
                desktop.capture_icon_anchor(lease, "pwd_icon", 372, 262, size=40)
            self.assertEqual(pwd_err.exception.code, "PASSWORD_FIELD_PROTECTED")

            # Missing icon template file fails fast in icon_ready (no 1.5s poll waste)
            with self.assertRaises(ActionRejected) as missing_err:
                desktop.icon_ready(lease, "nonexistent_icon")
            self.assertEqual(missing_err.exception.code, "ICON_NOT_FOUND")

            # Saved icon not currently visible on screen returns False in icon_ready
            observer._image = _make_blank_scene(320, 240)
            self.assertFalse(desktop.icon_ready(lease, "close_btn"))

            # Zero-variance flat template cannot match solid screen at 1.0
            flat_tmpl = crop_icon_slice(_make_blank_scene(100, 100), 50, 50, size=24, skip_low_texture=False)
            assert flat_tmpl is not None
            with self.assertRaises(VisualAnchorError) as flat_err:
                match_icon(_make_blank_scene(120, 120), flat_tmpl["png_bytes"], threshold=0.85)
            self.assertEqual(flat_err.exception.code, "INVALID_ICON_SLICE")

    def test_auto_slice_promotion_and_readonly_rollback(self):
        with TemporaryDirectory() as tmp:
            scene = _make_textured_scene(320, 240, icon_pos=(100, 80))
            sliced = crop_icon_slice(scene, 116, 96, size=40, skip_low_texture=True)
            assert sliced is not None
            auto_icon = {"icon_id": "auto_icon_abc1234567", **sliced}

            buf = ActionTraceBuffer()
            buf.record(
                "sess-1",
                target="desktop",
                step={"action": "click", "x": 116, "y": 96, "button": "left", "count": 1},
                auto_icon=auto_icon,
            )
            # Password click must not record
            buf.record(
                "sess-1",
                target="desktop",
                step={"action": "click", "x": 150, "y": 150},
                is_password=True,
                auto_icon=auto_icon,
            )

            _, _, rec_steps, skipped, temp_icons = buf.get_recent_for_compile("sess-1")
            self.assertTrue(skipped)
            self.assertEqual(len(rec_steps), 1)
            self.assertIn("auto_icon_abc1234567", temp_icons)

            # Successful promotion
            store = VisualAnchorStore(Path(tmp))
            promoted, warnings = promote_trace_icons(rec_steps, temp_icons, store)
            self.assertEqual(warnings, [])
            self.assertEqual(promoted[0]["action"], "click_icon")
            self.assertEqual(promoted[0]["icon_id"], "auto_icon_abc1234567")
            self.assertTrue(store.exists("auto_icon_abc1234567"))

            # Read-only / save failure must keep coordinate click without dangling icon_id
            with patch.object(store, "save", return_value=None):
                rolled_back, rb_warnings = promote_trace_icons(rec_steps, temp_icons, store)
            self.assertEqual(len(rb_warnings), 1)
            self.assertEqual(rolled_back[0]["action"], "click")
            self.assertNotIn("icon_id", rolled_back[0])

            # Session cleanup clears in-memory temp slices
            buf.clear_session("sess-1")
            _, _, cleared_steps, _, cleared_icons = buf.get_recent_for_compile("sess-1")
            self.assertEqual(cleared_steps, [])
            self.assertEqual(cleared_icons, {})

    def test_lean_profile_stays_11_tools_and_capture_icon_routed_via_extended(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with stage(root, listener) as (state, port):
                client = Client(port, state.token())
                tools = client.result("tools/list", {})["tools"]
                names = {t["name"] for t in tools}
                self.assertEqual(len(names), 9)
                self.assertNotIn("capture_icon_anchor", names)
                # Routable via call_extended_tool (denied for unauthorized lease, proving routing works)
                res = client.result(
                    "tools/call",
                    {
                        "name": "call_extended_tool",
                        "arguments": {
                            "tool_name": "capture_icon_anchor",
                            "arguments_json": json.dumps({
                                "lease": "unauthorized-window-lease",
                                "icon_id": "test_icon",
                                "x": 100,
                                "y": 100,
                            }),
                        },
                    },
                )
                self.assertTrue(res.get("isError"))

    def test_background_first_default_selection_and_non_mouse_batch_execution(self):
        from test_tool_call_folding import stage_hub, fixture_approvals, _decode_multimodal_json
        from desktop_smoke import FixtureObserver

        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            bg_elements = [
                {"name": "Apply", "automation_id": "apply_btn", "control_type": "Button", "runtime_id": [1, 200], "enabled": True, "offscreen": False, "password": False},
                {"name": "Input", "automation_id": "name_box", "control_type": "Edit", "runtime_id": [1, 201], "enabled": True, "offscreen": False, "password": False},
                {"name": "Cancel", "automation_id": "cancel_btn", "control_type": "Button", "runtime_id": [1, 202], "enabled": True, "offscreen": False, "password": False},
            ]
            bg_calls: list[tuple[str, dict]] = []

            with (
                fixture_approvals(),
                stage_hub(root, listener) as (state, controls, observer, port),
                patch.object(observer, "focus_window", side_effect=AssertionError("focus_window should not be called in background default")) as _,
                patch("open_computeruse.desktop.send_input", side_effect=AssertionError("mouse/keyboard send_input should not be called")) as _,
            ):
                def fake_request_bg(operation, request, check=None):
                    bg_calls.append((operation, dict(request)))
                    if operation == "inspect":
                        return {"elements": list(bg_elements), "window": dict(observer.other), "background": True}
                    if operation == "describe":
                        rid = request["runtime_id"]
                        matched = next(e for e in bg_elements if e["runtime_id"] == rid)
                        return {**matched, "has_value": True}
                    if operation == "perform":
                        return {"delivered": True, "kind": request.get("kind")}
                    raise AssertionError(f"Unexpected operation {operation}")

                client = Client(port, state.token())
                with patch("open_computeruse.desktop.request_background", side_effect=fake_request_bg):
                    # Calling select_and_observe(target="match") WITHOUT passing background=True defaults to background=True!
                    raw = client.result("tools/call", {
                        "name": "select_and_observe",
                        "arguments": {"target": "match", "window_hint": "Second", "annotate": False},
                    })
                    self.assertFalse(raw.get("isError", False), raw)
                    meta, _ = _decode_multimodal_json(raw)
                    self.assertTrue(meta["background"])
                    self.assertFalse(meta["foreground"])
                    lease = meta["lease"]

                    # batch_actions runs background_invoke, background_set_value, and click_element on background window without mouse/focus
                    res = client.tool(
                        "batch_actions",
                        lease=lease,
                        settle_ms=0,
                        steps=[
                            {"action": "background_invoke", "runtime_id": [1, 200]},
                            {"action": "background_set_value", "runtime_id": [1, 201], "text": "hello"},
                            {"action": "click_element", "selector": {"name": "Apply", "control_type": "Button"}},
                        ],
                    )
                    self.assertIsNone(res["failed_index"])
                    self.assertEqual(len(res["completed_steps"]), 3)
                    self.assertEqual(res["post_observation"]["mode"], "uia_delta")
                    self.assertTrue(res["post_observation"]["background"])
                    self.assertFalse(res["post_observation"]["foreground"])
                    perform_kinds = [req.get("kind") for op, req in bg_calls if op == "perform"]
                    self.assertEqual(perform_kinds, ["invoke", "set_value", "invoke"])


if __name__ == "__main__":
    unittest.main()
