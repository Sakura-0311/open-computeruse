"""Tests for Speed & Token-Saving Phase 1: lean 10-tool profile, call_extended_tool, UIA DSL/Diff, zero-screenshot fallback, click_text/wait_text, and browser_batch."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import threading
import time
from unittest.mock import patch

import uvicorn

from desktop_smoke import Client, FixtureObserver, fixture_approvals, use_fixture_observer
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.macos_permissions import MACOS_ACCESSIBILITY_DENIED, MACOS_ACCESSIBILITY_SETTINGS_URL, MacOSPermissionError
from open_computeruse.server import create_app
from open_computeruse.state import LocalState
from open_computeruse.uia_dsl import UIADeltaCache


class RichUIAObserver(FixtureObserver):
    """FixtureObserver with >= 4 interactive controls for testing zero-screenshot uia_delta."""

    def __init__(self) -> None:
        super().__init__()
        self.controls = [
            {"name": "Save", "control_type": "Button", "automation_id": "btnSave", "runtime_id": [1, 1], "rect": [10, 10, 80, 40], "enabled": True, "editable": False, "focused": False},
            {"name": "Search", "control_type": "Edit", "automation_id": "txtSearch", "runtime_id": [1, 2], "rect": [90, 10, 260, 40], "enabled": True, "editable": True, "focused": True, "value": "hello"},
            {"name": "Secret", "control_type": "Edit", "automation_id": "txtPwd", "runtime_id": [1, 3], "rect": [90, 50, 260, 80], "enabled": True, "editable": True, "password": True, "value": "SuperSecret123!"},
            {"name": "Next", "control_type": "Hyperlink", "automation_id": "lnkNext", "runtime_id": [1, 4], "rect": [270, 10, 340, 40], "enabled": True, "editable": False},
            {"name": "", "control_type": "Pane", "automation_id": "", "runtime_id": [1, 5], "rect": [0, 0, 500, 500], "enabled": True, "editable": False},
        ]
        self.ocr_sequence: list[dict] = []
        self.ocr_calls = 0

    def list_windows(self):
        return [{**w, "rect": [0, 0, 800, 800]} for w in super().list_windows()]

    def foreground_window(self):
        fg = super().foreground_window()
        return {**fg, "rect": [0, 0, 800, 800]} if fg else fg

    def window_info(self, hwnd):
        info = super().window_info(hwnd)
        return {**info, "rect": [0, 0, 800, 800]} if info else info

    def screenshot(self, hwnd):
        return self.png, {"rect": [0, 0, 800, 800], "scope": "window_client", "width": 64, "height": 64}

    def inspect_state(self, hwnd, **_):
        return {
            "window": {"hwnd": hwnd, "title": "Notepad - Draft", "process": "Notepad.exe"},
            "elements": [dict(el) for el in self.controls],
            "focused_element": dict(self.controls[0]) if self.controls else None,
            "document_text": "hello",
        }

    def ocr_window(self, hwnd, language="eng", *, region=None, cancelled=None):
        self.ocr_calls += 1
        if self.ocr_sequence:
            idx = min(self.ocr_calls - 1, len(self.ocr_sequence) - 1)
            return self.ocr_sequence[idx]
        return {
            "words": [
                {"text": "Submit", "rect": [20, 20, 60, 40]},
                {"text": "Item", "rect": [20, 60, 60, 80]},
                {"text": "Item", "rect": [100, 60, 140, 80]},
                {"text": "Delete File", "rect": [160, 60, 240, 80]},
            ],
            "coordinate_space": "image_pixels",
            "capture": {"rect": [100, 200, 500, 600], "width": 800, "height": 800},
        }


class FakeIsolatedBrowser:
    def __init__(self) -> None:
        self.running = False
        self.default_headless = True
        self.upstream_proxy = None
        self.url = "about:blank"
        self.title = "Blank"
        self.elements = []
        self.text = ""
        self.pressed_keys: list[str] = []
        self.screenshot_calls = 0
        self.typed: list[tuple[str, str]] = []

    def start(self, profile_path=None, headless=True):
        self.running = True
        return {"started": True, "headless": headless}

    def close(self):
        self.running = False

    def validate_navigation(self, url: str):
        if "blocked.invalid" in url:
            from open_computeruse.browser import BrowserError
            raise BrowserError("Host is blocked.", code="browser_host_blocked")

    def authorization_context(self):
        from open_computeruse.browser import browser_origin
        return {"origin": browser_origin(self.url), "epoch": 0}

    def navigate(self, url: str):
        self.url = url
        self.title = "Search Page"
        self.elements = [
            {"element_ref": "e1", "role": "textbox", "name": "Query"},
            {"element_ref": "e2", "role": "button", "name": "Submit"},
            {"element_ref": "e3", "role": "textbox", "name": "Password", "password": True},
        ]
        self.text = "Welcome to search results page with plenty of readable content."
        return {"url": self.url, "title": self.title}

    def snapshot(self, include_console_errors=False, network_idle_timeout_ms=None, check=None, selector=None):
        return {
            "snapshot_id": "snap-001",
            "url": self.url,
            "title": self.title,
            "elements": list(self.elements),
            "accessibility_tree": self.text,
        }

    def bind_ref(self, snapshot_id: str, element_ref: str, action: str):
        return None

    def ref_name(self, snapshot_id: str, element_ref: str) -> str:
        for el in self.elements:
            if el.get("element_ref") == element_ref:
                return str(el.get("name") or "")
        return ""

    def release_target(self, binding):
        pass

    def click_ref(self, snapshot_id: str, element_ref: str):
        self.title = "Submitted Page"
        return {"url": self.url, "title": self.title}

    def type_ref(self, snapshot_id: str, element_ref: str, text: str):
        self.typed.append((element_ref, text))
        return {"url": self.url, "title": self.title, "verified": True}

    def press_key(self, key: str):
        self.pressed_keys.append(key)

    def scroll(self, delta_y: int, **kwargs):
        return {"scrolled": delta_y}

    def screenshot(self) -> bytes:
        self.screenshot_calls += 1
        return FixtureObserver().png

    def watchdog_mark(self):
        return 0

    def watchdog_events(self, mark):
        return []

    def watchdog_result(self, mark, action_started=False):
        return []

    def delta_state(self):
        return {"url": self.url}


@contextmanager
def _stage_lean(root: Path, *, browser=None):
    sf = root / "state"
    sf.mkdir(parents=True, exist_ok=True)
    state = LocalState(sf)
    state.initialize()
    controls = Controls(state, coordination_db_path=root / "coord.db")
    if browser is not None:
        controls.browser = browser
        controls.browser_hosts = ["example.com"]
    observer = use_fixture_observer(controls, RichUIAObserver())
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        with listener.dup() as candidate_socket:
            app = create_app(state, controls, port=port)
            server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))

            def serve():
                with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                    runner.run(server.serve(sockets=[candidate_socket]))

            worker = threading.Thread(target=serve, daemon=True)
            worker.start()
            try:
                deadline = time.monotonic() + 8.0
                while not server.started:
                    assert worker.is_alive() and time.monotonic() < deadline
                    time.sleep(0.03)
                yield state, controls, observer, port
            finally:
                server.should_exit = True
                worker.join(8)
                controls.shutdown()


def test_lean_profile_schema_reduction_and_env_switch() -> None:
    def _fetch_tools(profile_env: str | None = None, full_access: bool = False):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            sf = root / "state"
            sf.mkdir()
            state = LocalState(sf)
            state.initialize()
            fa = FullAccess.issue() if full_access else None
            env_patch = {"GEMINI_MCP_TOOL_PROFILE": profile_env} if profile_env else {}
            with patch.dict(os.environ, env_patch, clear=False):
                if profile_env is None:
                    os.environ.pop("GEMINI_MCP_TOOL_PROFILE", None)
                controls = Controls(state, coordination_db_path=root / "c.db", full_access=fa)
                controls.hotkey_registered = True
                try:
                    listener.bind(("127.0.0.1", 0))
                    listener.listen()
                    port = listener.getsockname()[1]
                    app = create_app(state, controls, port=port)
                    from starlette.testclient import TestClient
                    with TestClient(app, base_url=f"http://127.0.0.1:{port}") as c:
                        tok = fa._credential if fa is not None else state.token()
                        r = c.post(
                            "/mcp",
                            headers={"Host": f"127.0.0.1:{port}", "Authorization": f"Bearer {tok}", "Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
                            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
                        )
                        sid = r.headers["mcp-session-id"]
                        c.post("/mcp", headers={"Host": f"127.0.0.1:{port}", "Authorization": f"Bearer {tok}", "Mcp-Session-Id": sid, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
                        r2 = c.post("/mcp", headers={"Host": f"127.0.0.1:{port}", "Authorization": f"Bearer {tok}", "Mcp-Session-Id": sid, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                        for line in r2.text.splitlines():
                            if line.startswith("data:"):
                                return json.loads(line[5:])["result"]["tools"]
                finally:
                    controls.shutdown()

    full_tools = _fetch_tools("full", full_access=False)
    lean_safe_tools = _fetch_tools(None, full_access=False)
    lean_fa_tools = _fetch_tools("lean", full_access=True)

    full_bytes = len(json.dumps(full_tools, ensure_ascii=False).encode("utf-8"))
    lean_bytes = len(json.dumps(lean_safe_tools, ensure_ascii=False).encode("utf-8"))
    reduction = 1.0 - (lean_bytes / full_bytes)
    assert reduction >= 0.70, f"Expected >=70% reduction, got {reduction:.2%}"
    assert len(full_tools) == 68
    assert "gemini_subagent" in {tool["name"] for tool in full_tools}
    assert len(lean_safe_tools) == 9
    assert "gemini_subagent" not in {tool["name"] for tool in lean_safe_tools}
    assert {t["name"] for t in lean_fa_tools} == {
        "select_and_observe", "batch_actions", "click_text", "wait_text", "end_desktop_session",
        "browser_batch", "playbook", "shell_run", "filesystem", "get_status", "call_extended_tool",
    }


def _call_ext(client: Client, tool_name: str, arguments: dict | str = "{}", *, denied: bool = False):
    arg_str = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
    res = client.result("tools/call", {
        "name": "call_extended_tool",
        "arguments": {"tool_name": tool_name, "arguments_json": arg_str},
    })
    assert bool(res.get("isError", False)) is denied, res
    if denied:
        return res
    return json.loads(res["content"][0]["text"])


def test_call_extended_tool_routing_validation_anti_recursion_and_audit() -> None:
    with TemporaryDirectory() as tmp:
        with _stage_lean(Path(tmp)) as (state, controls, _obs, port):
            client = Client(port, state.token())

            status = _call_ext(client, "gemini_subagent", {"action": "status"})
            assert status["ok"] and status["max_global_concurrency"] == 1

            # 1. Valid hidden tool call
            created = _call_ext(client, "hub_task", {"action": "create", "title": "Extended task"})
            assert created["ok"] is True

            # Known but disabled tools cannot be resurrected through the folded route.
            for disabled in ("paste_text", "workspace_write", "browser_run", "background_invoke"):
                denied = _call_ext(client, disabled, {}, denied=True)
                assert "disabled" in denied["content"][0]["text"].lower()

            # 2. Audit log records actual target tool_name
            _call_ext(client, "get_audit_log", {"limit": 10})
            audit = _call_ext(client, "get_audit_log", {"limit": 10})
            logged_tools = {ev.get("tool") for ev in audit.get("events", [])}
            assert "hub_task" in logged_tools
            assert "get_audit_log" in logged_tools

            # 3. Validation error returns 1-line signature self-help
            bad_args = _call_ext(client, "hub_task", {"action": "create"}, denied=True)
            assert "Signature:" in bad_args["content"][0]["text"]
            assert "hub_task(" in bad_args["content"][0]["text"]

            # 4. Anti-recursion guard
            rec = _call_ext(client, "call_extended_tool", "{}", denied=True)
            assert "forbidden" in rec["content"][0]["text"].lower()

            # 5. Unknown tool suggestion
            unk = _call_ext(client, "hub_taks", "{}", denied=True)
            assert "hub_task" in unk["content"][0]["text"]

            # 6. Emergency stop enforcement
            controls.stop()
            stopped = _call_ext(client, "list_windows", "{}", denied=True)
            assert "Emergency stop" in stopped["content"][0]["text"]


def test_uia_dsl_compression_redaction_delta_bloat_guard_and_cleanup() -> None:
    cache = UIADeltaCache()
    raw_elements = [
        {"name": "Save", "control_type": "Button", "runtime_id": [1, 1], "rect": [10, 10, 80, 40], "enabled": True},
        {"name": "Search", "control_type": "Edit", "runtime_id": [1, 2], "rect": [90, 10, 260, 40], "enabled": True, "editable": True, "focused": True, "value": "hello"},
        {"name": "Password", "control_type": "Edit", "runtime_id": [1, 3], "rect": [90, 50, 260, 80], "enabled": True, "editable": True, "password": True, "value": "MySecretPassword!"},
        {"name": "LongTitle_" + ("X" * 120), "control_type": "Hyperlink", "runtime_id": [1, 4], "rect": [270, 10, 340, 40], "enabled": True},
        {"name": "Cancel", "control_type": "Button", "runtime_id": [1, 6], "rect": [350, 10, 420, 40], "enabled": True},
        {"name": "Help", "control_type": "Button", "runtime_id": [1, 7], "rect": [430, 10, 500, 40], "enabled": True},
        {"name": "", "control_type": "Pane", "runtime_id": [1, 5], "rect": [0, 0, 800, 600], "enabled": True},
    ]
    acc = {"window": {"hwnd": 101, "title": "Editor", "process": "App.exe"}, "elements": raw_elements}
    json_bytes = len(json.dumps(acc, ensure_ascii=False).encode("utf-8"))

    first = cache.encode("lease-1", acc)
    dsl_bytes = len(first["dsl"].encode("utf-8"))
    assert dsl_bytes <= json_bytes * 0.30, f"Expected >=70% reduction: dsl={dsl_bytes}, json={json_bytes}"
    assert "MySecretPassword!" not in first["dsl"]
    assert "[REDACTED]" in first["dsl"]
    assert "WIN:Editor|App.exe|FOCUS:e2" in first["dsl"]
    assert "…" in first["dsl"]

    # Second identical frame -> UNCHANGED
    second = cache.encode("lease-1", acc)
    assert second["unchanged"] is True
    assert "UIA_DELTA: UNCHANGED (nodes=6)" in second["dsl"]

    # Third frame: 3 diff lines / 6 nodes (50% <= 70%) -> delta lines (~, +, -)
    modified = [
        raw_elements[0],
        {**raw_elements[1], "value": "world"},
        {"name": "Toast", "control_type": "Text", "runtime_id": [1, 8], "rect": [400, 300, 500, 330]},
        raw_elements[3],
        raw_elements[4],
        raw_elements[5],
    ]
    third = cache.encode("lease-1", {**acc, "elements": modified})
    assert third["mode"] == "delta"
    assert "~e2|" in third["dsl"]
    assert "+e7|" in third["dsl"]
    assert "-e3" in third["dsl"]

    # Reverse-bloat guard: >70% lines changed -> falls back to full DSL
    replaced = [
        {"name": f"NewBtn{i}", "control_type": "Button", "runtime_id": [9, i], "rect": [10, i * 30, 80, i * 30 + 20]}
        for i in range(6)
    ]
    fourth = cache.encode("lease-1", {**acc, "elements": replaced})
    assert fourth["mode"] == "full"

    # Cache cleanup resets state so next call emits full DSL again
    cache.clear_lease("lease-1")
    after_clear = cache.encode("lease-1", acc)
    assert after_clear["mode"] == "full"


def test_zero_screenshot_default_and_smart_vision_fallback() -> None:
    with TemporaryDirectory() as tmp:
        with _stage_lean(Path(tmp)) as (state, controls, obs, port):
            client = Client(port, state.token())

            with fixture_approvals():
                # 1. Rich UIA (>=3 controls) -> zero screenshot by default
                raw1 = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                assert len(raw1["content"]) == 1
                meta1 = json.loads(raw1["content"][0]["text"])
                assert meta1["vision_fallback"] is False
                assert "WIN:" in meta1["uia_dsl"]
                lease = meta1["lease"]
                session_id = meta1["desktop_session"]

                # 2. Explicit need_vision=True -> compact WebP fallback
                raw2 = client.result("tools/call", {"name": "select_and_observe", "arguments": {"desktop_session": session_id, "need_vision": True}})
                assert any(item.get("type") == "image" for item in raw2["content"]), raw2
                meta2 = json.loads(raw2["content"][0]["text"])
                assert meta2["vision_fallback"] is True
                assert meta2["vision_fallback_reason"] == "explicit_need_vision"

                # 3. Weak UIA (<=2 controls) -> auto WebP fallback
                obs.controls = [obs.controls[0]]
                raw3 = client.result("tools/call", {"name": "select_and_observe", "arguments": {"desktop_session": session_id}})
                meta3 = json.loads(raw3["content"][0]["text"])
                assert meta3["vision_fallback"] is True
                assert meta3["vision_fallback_reason"] == "weak_uia_nodes=1"

                # 4. end_desktop_session clears UIA delta cache
                assert lease in controls.desktop.uia_delta_cache._leases
                client.tool("end_desktop_session", desktop_session=session_id)
                assert lease not in controls.desktop.uia_delta_cache._leases


def test_click_text_wait_text_coords_safety_and_batch_combo() -> None:
    with TemporaryDirectory() as tmp:
        with _stage_lean(Path(tmp)) as (state, controls, obs, port):
            client = Client(port, state.token())
            with fixture_approvals(), patch("open_computeruse.desktop.send_input", return_value=1), patch("open_computeruse.desktop.user32.SetPhysicalCursorPos", return_value=1):
                raw_sel = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                lease = json.loads(raw_sel["content"][0]["text"])["lease"]

                # 1. click_text exact match converts image_pixels [20,20,60,40] -> center (40,30) scaled 0.5 + origin (100,200) => (120, 215)
                res_ct = client.tool("click_text", lease=lease, text="Submit", match="exact")
                assert res_ct["delivered"] is True
                assert res_ct["x"] == 120 and res_ct["y"] == 215
                assert res_ct["post_observation"]["mode"] == "uia_delta"

                # 2. occurrence=2 selects second "Item" at [100,60,140,80] -> (160, 235)
                res_occ = client.tool("click_text", lease=lease, text="Item", occurrence=2)
                assert res_occ["x"] == 160 and res_occ["y"] == 235

                # 3. Zero match returns TEXT_NOT_FOUND + OCR candidates
                miss = client.tool("click_text", denied=True, lease=lease, text="__MissingText__")
                assert "TEXT_NOT_FOUND" in miss["content"][0]["text"]
                assert "Submit" in miss["content"][0]["text"]

            # 4. High-risk delete keyword invokes confirmation gate (denied when the local prompt is rejected)
            with patch("open_computeruse.desktop.confirm", return_value=False):
                denied_del = client.tool("click_text", denied=True, lease=lease, text="Delete File")
            assert denied_del.get("isError") is True
            assert "approval_unavailable" in denied_del["content"][0]["text"]

            # OCR can be the only available label; Submit must still be L3.
            with (patch("open_computeruse.desktop.confirm", return_value=False) as prompt,
                  patch("open_computeruse.desktop.send_input") as send):
                denied_submit = client.tool("click_text", denied=True, lease=lease, text="Submit")
                assert "approval_unavailable" in denied_submit["content"][0]["text"]
                assert prompt.call_args.args[3] == "L3"
                send.assert_not_called()

            # 5. wait_text appears on 2nd poll and returns early
            obs.ocr_calls = 0
            obs.ocr_sequence = [
                {"words": [{"text": "Loading", "rect": [10, 10, 50, 30]}], "coordinate_space": "screen_physical_pixels"},
                {"words": [{"text": "Ready", "rect": [30, 40, 70, 60]}], "coordinate_space": "screen_physical_pixels"},
            ]
            wt = client.tool("wait_text", lease=lease, text="Ready", timeout_s=2.0, poll_ms=50)
            assert wt["matched"] is True and wt["x"] == 50 and wt["y"] == 50

            # 6. batch_actions chaining wait_text + click_text
            obs.ocr_calls = 0
            obs.ocr_sequence = [
                {"words": [{"text": "Ready", "rect": [30, 40, 70, 60]}], "coordinate_space": "screen_physical_pixels"},
            ]
            class _FakeFG:
                def __init__(self, *_a, **_kw):
                    self.interrupted = threading.Event()
                    self.healthy = True
                    self.takeover = type("Takeover", (), {"origin": None})()

                def __enter__(self):
                    return self

                def close(self):
                    pass

            with (
                fixture_approvals(),
                patch("open_computeruse.desktop.send_input", return_value=1),
                patch("open_computeruse.desktop.user32.SetPhysicalCursorPos", return_value=1),
                patch("open_computeruse.batch_control.ForegroundGuard", _FakeFG),
            ):
                combo = client.tool(
                    "batch_actions",
                    lease=lease,
                    steps=[
                        {"action": "wait_text", "text": "Ready", "timeout_s": 1.0, "poll_ms": 50},
                        {"action": "click_text", "text": "Ready"},
                    ],
                )
            assert len(combo["completed_steps"]) == 2

            # 7. Esc emergency stop interrupts wait_text
            controls.stop()
            wt_stop = client.tool("wait_text", denied=True, lease=lease, text="Ready")
            assert wt_stop.get("isError") is True


def test_browser_batch_auto_session_dom_dsl_password_and_esc_abort() -> None:
    fake_browser = FakeIsolatedBrowser()
    with TemporaryDirectory() as tmp:
        with _stage_lean(Path(tmp), browser=fake_browser) as (state, controls, _obs, port):
            client = Client(port, state.token())

            with fixture_approvals():
                res = client.tool(
                    "browser_batch",
                    steps=[
                        {"action": "goto", "url": "https://example.com/search"},
                        {"action": "fill", "text": "Query", "value": "gemini mcp"},
                        {"action": "press", "key": "Enter"},
                        {"action": "click", "text": "Submit"},
                    ],
                )
            assert res["ok"] is True
            assert res["desktop_session"]
            assert res["vision_fallback"] is False
            assert fake_browser.screenshot_calls == 0
            assert "PAGE:Submitted Page|https://example.com/search" in res["dom_dsl"]
            assert "b1|inp|Query" in res["dom_dsl"]
            assert "b3|inp|Password|[REDACTED]" in res["dom_dsl"]

            # A browser press is individually approved even when the session already exists.
            with (patch("open_computeruse.desktop.confirm", return_value=False) as confirm,
                  patch.object(fake_browser, "press_key") as dispatch):
                denied = client.tool("browser_batch", desktop_session=res["desktop_session"],
                                     steps=[{"action": "press", "key": "Enter"}])
                assert denied["ok"] is False
                assert denied["stop_reason"]["code"] == "approval_unavailable"
                assert confirm.call_args.args[3] == "L3"
                dispatch.assert_not_called()

            # Password field fill is blocked with Fail-Fast
            with fixture_approvals():
                pwd_res = client.tool(
                    "browser_batch",
                    desktop_session=res["desktop_session"],
                    steps=[{"action": "fill", "text": "Password", "value": "secret"}],
                )
            assert pwd_res["ok"] is False
            assert pwd_res["stopped_at_index"] == 0
            assert pwd_res["stop_reason"]["code"] == "browser_password_protected"

            # Esc stop aborts browser_batch
            controls.stop()
            esc_res = client.tool(
                "browser_batch",
                denied=True,
                desktop_session=res["desktop_session"],
                steps=[{"action": "extract"}],
            )
            assert esc_res.get("isError") is True


def test_select_and_observe_propagates_macos_accessibility_tcc_error() -> None:
    with TemporaryDirectory() as tmp:
        with _stage_lean(Path(tmp)) as (state, controls, obs, port):
            client = Client(port, state.token())

            def deny_ax(*_args, **_kwargs):
                raise MacOSPermissionError(
                    MACOS_ACCESSIBILITY_DENIED,
                    "macOS Accessibility denied.",
                    settings_url=MACOS_ACCESSIBILITY_SETTINGS_URL,
                )

            with fixture_approvals(), patch.object(obs, "inspect_state", side_effect=deny_ax):
                denied = client.tool("select_and_observe", denied=True, target="foreground")
            txt = denied["content"][0]["text"]
            assert MACOS_ACCESSIBILITY_DENIED in txt
            assert MACOS_ACCESSIBILITY_SETTINGS_URL in txt


def test_uia_duplicate_ref_lifecycle_on_select_and_observe_fixture() -> None:
    with TemporaryDirectory() as tmp:
        with _stage_lean(Path(tmp)) as (state, controls, obs, port):
            client = Client(port, state.token())
            with fixture_approvals():
                original = obs.controls[0]
                obs.controls[0:1] = [original, {**original, "name":"Save as", "rect":[30,30,90,60]}]
                def observe(**arguments):
                    raw = client.result("tools/call", {"name":"select_and_observe", "arguments":arguments})
                    assert not raw.get("isError") and len(raw["content"]) == 1
                    meta = json.loads(raw["content"][0]["text"])
                    assert not meta["vision_fallback"]
                    return meta
                first = observe(target="foreground")
                lease, session = first["lease"], first["desktop_session"]
                def refs(meta):
                    return {line.split("|")[0].lstrip("+~") for line in meta["uia_dsl"].splitlines()[1:] if "|btn|Save" in line}
                before = refs(first)
                assert len(before) == 2
                # select_and_observe issues a new lease each call. Exercise the
                # same lease through the real post-action receipt endpoint,
                # replacing the action itself so there is no input or OCR.
                with patch.object(controls.desktop, "click_text", return_value={"delivered": True}) as action:
                    other = Client(port, state.token())
                    other.tool("click_text", denied=True, lease=lease, text="fixture")
                    action.assert_not_called()
                    second = client.tool("click_text", lease=lease, text="fixture")["post_observation"]
                    assert second["status"] == "ok" and len(refs(second)) == 2 and not (refs(second) & before)
                    assert before.isdisjoint(controls.desktop.uia_delta_cache._leases[lease].nodes)
                    assert before.isdisjoint(controls.desktop.uia_delta_cache._leases[lease].identity_to_ref.values())
                    obs.controls.pop(1)
                    third = client.tool("click_text", lease=lease, text="fixture")["post_observation"]
                    assert len(refs(third)) == 1 and not (refs(third) & (before | refs(second)))
                    client.tool("end_desktop_session", desktop_session=session)
                    assert lease not in controls.desktop.uia_delta_cache._leases
                    client.tool("click_text", denied=True, lease=lease, text="fixture")
                    assert action.call_count == 2
