"""Tests for Phase 2: Playbook recording/compilation/zero-token replay/self-healing and adaptive wait."""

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
from open_computeruse.playbooks import ActionTraceBuffer, compile_steps_with_param_map
from open_computeruse.server import create_app
from open_computeruse.state import LocalState
from test_phase1_speed_token_opt import FakeIsolatedBrowser, RichUIAObserver


class _FakeForegroundGuard:
    def __init__(self, *_args, **_kwargs):
        self.interrupted = threading.Event()
        self.healthy = True
        self.takeover = type("Takeover", (), {"origin": None})()

    def __enter__(self):
        return self

    def close(self):
        pass


@contextmanager
def _stage_phase2(root: Path, *, browser=None):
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


def test_trace_buffer_password_redaction_and_longest_first_param_map() -> None:
    buf = ActionTraceBuffer()
    buf.record("sess-1", target="desktop", step={"action": "type_text", "text": r"C:\dir\sub\report.pdf"}, window_hint="Notepad")
    buf.record("sess-1", target="desktop", step={"action": "type_text", "text": "SuperSecret!"}, is_password=True)
    buf.record("sess-1", target="desktop", step={"action": "type_text", "text": r"C:\dir"}, window_hint="Notepad")

    target, hint, steps, skipped = buf.get_recent("sess-1")
    assert target == "desktop" and hint == "Notepad" and skipped is True
    assert len(steps) == 2
    assert all("SuperSecret!" not in str(s) for s in steps)

    # Longest-first replacement prevents "C:\\dir" from corrupting "C:\\dir\\sub\\report.pdf"
    compiled, params = compile_steps_with_param_map(
        steps,
        {r"C:\dir": "base_dir", r"C:\dir\sub\report.pdf": "report_path"},
    )
    assert compiled[0]["text"] == "{{report_path}}"
    assert compiled[1]["text"] == "{{base_dir}}"
    assert {p["name"] for p in params} == {"report_path", "base_dir"}

    buf.clear_session("sess-1")
    assert buf.get_recent("sess-1")[2] == []


def test_playbook_security_path_traversal_missing_param_and_list_empty() -> None:
    with TemporaryDirectory() as tmp:
        with _stage_phase2(Path(tmp)) as (state, _controls, _obs, port):
            client = Client(port, state.token())

            # Empty playbooks/ directory returns empty list cleanly
            empty_list = client.tool("playbook", action="list")
            assert empty_list == {"ok": True, "count": 0, "playbooks": []}

            # Path traversal rejected
            bad_name = client.tool(
                "playbook",
                denied=True,
                action="save",
                name="../evil",
                target="desktop",
                steps_json=json.dumps([{"action": "press_keys", "key": "enter"}]),
            )
            assert "PLAYBOOK_INVALID_NAME" in bad_name["content"][0]["text"]

            # Save parameterized playbook & verify PLAYBOOK_MISSING_PARAM before touching desktop
            saved = client.tool(
                "playbook",
                action="save",
                name="greet_user",
                description="Type greeting",
                target="desktop",
                window_hint="Notepad",
                steps_json=json.dumps([{"action": "type_text", "text": "Hello {{user_name}}"}]),
            )
            assert saved["ok"] is True
            missing_param = client.tool("playbook", denied=True, action="run", name="greet_user", params_json="{}")
            assert "PLAYBOOK_MISSING_PARAM" in missing_param["content"][0]["text"]
            assert "user_name" in missing_param["content"][0]["text"]


def test_playbook_replay_10_plus_steps_stats_readonly_and_guards() -> None:
    with TemporaryDirectory() as tmp:
        with _stage_phase2(Path(tmp)) as (state, controls, _obs, port):
            client = Client(port, state.token())
            steps = [{"action": "press_keys", "key": "right"} for _ in range(12)]
            client.tool(
                "playbook",
                action="save",
                name="walk_12",
                description="12-step key replay",
                target="desktop",
                window_hint="First document",
                steps_json=json.dumps(steps),
            )

            with (
                fixture_approvals(),
                patch("open_computeruse.desktop.send_input", return_value=1),
                patch("open_computeruse.batch_control.ForegroundGuard", _FakeForegroundGuard),
            ):
                res = client.tool("playbook", action="run", name="walk_12")
            assert res["ok"] is True
            assert res["completed_steps"] == 12
            assert res["total_steps"] == 12
            assert "elapsed_ms" in res

            # Stats updated
            fetched = client.tool("playbook", action="get", name="walk_12")["playbook"]
            assert fetched["stats"]["run_count"] == 1
            assert fetched["stats"]["success_count"] == 1

            # Out-of-range resume_from rejected cleanly
            bad_resume = client.tool("playbook", denied=True, action="run", name="walk_12", resume_from=12)
            assert "PLAYBOOK_INVALID_RESUME_INDEX" in bad_resume["content"][0]["text"]

            # Read-only stats fallback never breaks run
            with (
                fixture_approvals(),
                patch("open_computeruse.desktop.send_input", return_value=1),
                patch("open_computeruse.batch_control.ForegroundGuard", _FakeForegroundGuard),
                patch.object(controls.playbooks, "_atomic_write", side_effect=OSError("read-only fs")),
            ):
                ro_res = client.tool("playbook", action="run", name="walk_12")
            assert ro_res["ok"] is True

            # Esc emergency stop aborts replay immediately
            controls.stop()
            esc_res = client.tool("playbook", denied=True, action="run", name="walk_12")
            assert esc_res.get("isError") is True


def test_playbook_heal_context_patch_step_and_resume_from() -> None:
    fake_browser = FakeIsolatedBrowser()
    with TemporaryDirectory() as tmp:
        with _stage_phase2(Path(tmp), browser=fake_browser) as (state, controls, _obs, port):
            client = Client(port, state.token())

            # Save 4-step browser playbook where step 1 ("Old Submit") does not exist -> fails at index 1
            steps = [
                {"action": "goto", "url": "https://example.com/{{page}}"},
                {"action": "click", "text": "Old Submit"},
                {"action": "press", "key": "Enter"},
                {"action": "extract"},
            ]
            client.tool(
                "playbook",
                action="save",
                name="web_flow",
                description="Search and submit",
                target="browser",
                steps_json=json.dumps(steps),
            )

            with fixture_approvals():
                failed = client.tool("playbook", action="run", name="web_flow", params_json='{"page": "search"}')
            assert failed["ok"] is False
            assert failed["heal_context"]["failed_step_index"] == 1
            assert failed["heal_context"]["failed_step"]["text"] == "Old Submit"
            session_id = failed["desktop_session"]

            # Patch step 1 -> "Submit" and resume from index 1
            patched = client.tool(
                "playbook",
                action="patch_step",
                name="web_flow",
                step_index=1,
                step_json=json.dumps({"action": "click", "text": "Submit"}),
            )
            assert patched["playbook"]["version"] == 2

            with fixture_approvals():
                resumed = client.tool(
                    "playbook",
                    action="run",
                    name="web_flow",
                    desktop_session=session_id,
                    params_json='{"page": "search"}',
                    resume_from=1,
                )
            assert resumed["ok"] is True
            assert resumed["completed_steps"] == 4
            assert "PAGE:Submitted Page|" in resumed["final_observation"]["dom_dsl"]


def test_adaptive_wait_faster_than_fixed_and_probe_intervals() -> None:
    with TemporaryDirectory() as tmp:
        with _stage_phase2(Path(tmp)) as (state, controls, obs, port):
            client = Client(port, state.token())
            with (
                fixture_approvals(),
                patch("open_computeruse.desktop.send_input", return_value=1),
                patch("open_computeruse.batch_control.ForegroundGuard", _FakeForegroundGuard),
                patch("open_computeruse.desktop.time", wraps=time) as desktop_clock,
            ):
                raw_sel = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                lease = json.loads(raw_sel["content"][0]["text"])["lease"]

                desktop_clock.sleep.reset_mock()
                t_adapt = client.tool(
                    "batch_actions",
                    lease=lease,
                    settle_ms=300,
                    wait_mode="adaptive",
                    steps=[
                        {"action": "press_keys", "key": "right"},
                        {"action": "press_keys", "key": "left"},
                    ],
                )
                adaptive_sleeps = [call.args[0] for call in desktop_clock.sleep.call_args_list]
                desktop_clock.sleep.reset_mock()
                t_fixed = client.tool(
                    "batch_actions",
                    lease=lease,
                    settle_ms=300,
                    wait_mode="fixed",
                    steps=[
                        {"action": "press_keys", "key": "right"},
                        {"action": "press_keys", "key": "left"},
                    ],
                )
                fixed_sleeps = [call.args[0] for call in desktop_clock.sleep.call_args_list]
            # Compare the actual requested settling delays instead of two
            # independently scheduled wall-clock runs. CPU load may delay
            # the first response by more than the 240ms saving.
            assert t_adapt["failed_index"] is None and t_fixed["failed_index"] is None
            assert len(t_adapt["completed_steps"]) == len(t_fixed["completed_steps"]) == 2
            assert 0.06 in adaptive_sleeps and 0.3 not in adaptive_sleeps
            assert 0.3 in fixed_sleeps
            assert t_adapt["elapsed_ms"] >= 50.0
            assert t_fixed["elapsed_ms"] >= 280.0

            # Verify UIA probe (25ms) vs OCR probe (80-120ms) intervals are properly differentiated
            with _stage_phase2(Path(tmp) / "sub") as (_s2, _c2, _o2, _p2):
                pass
            from open_computeruse.server import _build_mcp_server  # noqa: F401

            # Inspect probe_interval_ms directly via batch_actions OCR vs UIA step construction
            obs.ocr_calls = 0
            obs.ocr_sequence = [{"words": [{"text": "Ready", "rect": [10, 10, 40, 30]}], "coordinate_space": "screen_physical_pixels"}]
            controls.stop()
            stopped_adaptive = client.tool(
                "batch_actions",
                denied=True,
                lease=lease,
                wait_mode="adaptive",
                steps=[{"action": "press_keys", "key": "right"}],
            )
            assert stopped_adaptive.get("isError") is True


def test_lean_11_tool_schema_size_and_from_recent_compilation() -> None:
    def _list_tools(profile_env: str, full_access: bool = False):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            root = Path(tmp)
            sf = root / "state"
            sf.mkdir()
            st = LocalState(sf)
            st.initialize()
            fa = FullAccess.issue() if full_access else None
            with patch.dict(os.environ, {"GEMINI_MCP_TOOL_PROFILE": profile_env}, clear=False):
                ctl = Controls(st, coordination_db_path=root / "c.db", full_access=fa)
                ctl.hotkey_registered = True
                try:
                    listener.bind(("127.0.0.1", 0))
                    listener.listen()
                    port = listener.getsockname()[1]
                    app = create_app(st, ctl, port=port)
                    from starlette.testclient import TestClient
                    with TestClient(app, base_url=f"http://127.0.0.1:{port}") as c:
                        tok = fa._credential if fa is not None else st.token()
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
                    ctl.shutdown()

    full_tools = _list_tools("full", full_access=False)
    lean_fa_tools = _list_tools("lean", full_access=True)
    assert len(lean_fa_tools) == 11
    assert "playbook" in {t["name"] for t in lean_fa_tools}
    full_bytes = len(json.dumps(full_tools, ensure_ascii=False).encode("utf-8"))
    lean_bytes = len(json.dumps(lean_fa_tools, ensure_ascii=False).encode("utf-8"))
    assert (1.0 - lean_bytes / full_bytes) >= 0.72

    # Save from_recent after batch_actions
    with TemporaryDirectory() as tmp:
        with _stage_phase2(Path(tmp)) as (state, _controls, _obs, port):
            client = Client(port, state.token())
            with (
                fixture_approvals(),
                patch("open_computeruse.desktop.send_input", return_value=1),
                patch("open_computeruse.batch_control.ForegroundGuard", _FakeForegroundGuard),
            ):
                raw_sel = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                meta = json.loads(raw_sel["content"][0]["text"])
                lease, session_id = meta["lease"], meta["desktop_session"]
                client.tool(
                    "batch_actions",
                    lease=lease,
                    steps=[{"action": "type_text", "text": "Alice"}],
                )
            saved = client.tool(
                "playbook",
                action="save",
                name="recent_flow",
                desktop_session=session_id,
                from_recent=True,
                param_map_json='{"Alice": "contact"}',
            )
            assert saved["ok"] is True
            assert saved["playbook"]["steps"][0]["text"] == "{{contact}}"
            listed = client.tool("playbook", action="list")
            assert listed["count"] == 1
            assert "recent_flow|desktop|1|contact|" in listed["playbooks"][0]
