"""Tests for Phase 3A: controlled CDP attach (cdp_attach) and one-time playbook_hint discovery."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import uvicorn

from desktop_smoke import Client, fixture_approvals, use_fixture_observer
from open_computeruse.browser import BrowserError, CdpAttachedBrowser, _ElementRef, _SnapshotState, validate_cdp_url
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.server import create_app
from open_computeruse.state import LocalState
from test_phase1_speed_token_opt import RichUIAObserver
from test_phase2_playbooks_and_adaptive_wait import _FakeForegroundGuard


@contextmanager
def _stage_3a(root: Path, *, allowed_hosts: list[str] | None = None):
    sf = root / "state"
    sf.mkdir(parents=True, exist_ok=True)
    state = LocalState(sf)
    state.initialize()
    controls = Controls(state, coordination_db_path=root / "coord.db")
    if allowed_hosts is not None:
        controls.browser_hosts = allowed_hosts
    use_fixture_observer(controls, RichUIAObserver())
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
                yield state, controls, port
            finally:
                server.should_exit = True
                worker.join(8)
                controls.shutdown()


def _make_fake_cdp_environment(pages_spec: list[tuple[str, str]]):
    """Build fake Playwright CDP browser/context/pages tracking close() calls."""
    fake_pages = []
    for title_val, url_val in pages_spec:
        pg = MagicMock()
        pg.url = url_val
        pg.title.return_value = title_val
        pg.locator.return_value.aria_snapshot.return_value = "Search Portal\nWelcome to dashboard"
        pg.keyboard = MagicMock()
        pg.mouse = MagicMock()
        pg.screenshot.return_value = RichUIAObserver().png
        session = MagicMock()
        def cdp(method, params=None):
            if method == "DOM.resolveNode":
                return {"object": {"objectId": str(params["backendNodeId"])}}
            if method == "DOM.describeNode":
                return {"node": {"backendNodeId": int(params["objectId"])}}
            if method == "Runtime.callFunctionOn":
                return {"result": {"value": True}}
            return {}
        session.send.side_effect = cdp
        pg.context.new_cdp_session.return_value = session
        pg.get_by_role.return_value.count.return_value = 1
        pg.get_by_role.return_value.first.click.return_value = None
        pg.get_by_role.return_value.first.fill.return_value = None
        pg.goto.side_effect = lambda u, **_kw: setattr(pg, "url", u)
        pg._fake_snapshot = {
            "snapshot_id": "cdp-snap-1",
            "url": url_val,
            "title": title_val,
            "elements": [
                {"element_ref": "e1", "role": "textbox", "name": "Query"},
                {"element_ref": "e2", "role": "button", "name": "Submit"},
                {"element_ref": "e3", "role": "textbox", "name": "Password", "password": True},
            ],
            "accessibility_tree": "Search Portal\nWelcome to dashboard",
        }
        fake_pages.append(pg)

    fake_ctx = MagicMock()
    fake_ctx.pages = fake_pages
    fake_browser = MagicMock()
    fake_browser.contexts = [fake_ctx]
    fake_pw = MagicMock()
    fake_pw.chromium.connect_over_cdp.return_value = fake_browser
    fake_sync_api = SimpleNamespace(Error=RuntimeError, sync_playwright=lambda: SimpleNamespace(start=lambda: fake_pw))
    fake_pw_pkg = SimpleNamespace(sync_api=fake_sync_api)
    modules_patch = {"playwright": fake_pw_pkg, "playwright.sync_api": fake_sync_api}
    return fake_pw, fake_browser, fake_ctx, fake_pages, modules_patch


def test_cdp_policy_gate_disabled_and_ssrf_url_validation() -> None:
    # 1. Policy disabled by default
    with TemporaryDirectory() as tmp:
        with _stage_3a(Path(tmp)) as (state, _controls, port):
            client = Client(port, state.token())
            with patch.dict(os.environ, {"GEMINI_MCP_ALLOW_CDP_ATTACH": "0"}, clear=False):
                denied = client.tool(
                    "browser_batch",
                    denied=True,
                    mode="cdp_attach",
                    steps=[{"action": "extract"}],
                )
            assert "CDP_ATTACH_DISABLED" in denied["content"][0]["text"]

    # 2. SSRF / non-loopback / userinfo bypass URLs blocked
    for bad_url in (
        "http://192.168.1.5:9222",
        "http://127.0.0.1@evil.com:9222",
        "https://127.0.0.1:9222",
        "file://127.0.0.1:9222",
    ):
        try:
            validate_cdp_url(bad_url)
            raise AssertionError(f"Expected CDP_URL_NOT_LOCAL for {bad_url}")
        except BrowserError as err:
            assert err.code == "CDP_URL_NOT_LOCAL"

    with TemporaryDirectory() as tmp:
        with _stage_3a(Path(tmp)) as (state, _controls, port):
            client = Client(port, state.token())
            with patch.dict(os.environ, {"GEMINI_MCP_ALLOW_CDP_ATTACH": "1"}, clear=False):
                bad_empty = client.tool(
                    "browser_batch",
                    denied=True,
                    mode="cdp_attach",
                    cdp_url="http://192.168.1.5:9222",
                    steps=[{"action": "extract"}],
                )
            assert "CDP_ALLOWED_HOSTS_REQUIRED" in bad_empty["content"][0]["text"]

    with TemporaryDirectory() as tmp:
        with _stage_3a(Path(tmp), allowed_hosts=["example.com"]) as (state, _controls, port):
            client = Client(port, state.token())
            with patch.dict(os.environ, {"GEMINI_MCP_ALLOW_CDP_ATTACH": "1"}, clear=False):
                bad = client.tool(
                    "browser_batch",
                    denied=True,
                    mode="cdp_attach",
                    cdp_url="http://192.168.1.5:9222",
                    steps=[{"action": "extract"}],
                )
            assert "CDP_URL_NOT_LOCAL" in bad["content"][0]["text"]


def test_cdp_tab_routing_skips_internal_pages_and_checks_allowed_hosts() -> None:
    pages_spec = [
        ("Extensions", "chrome://extensions/"),
        ("Portal Home", "https://example.com/home"),
        ("Portal Settings", "https://example.com/settings"),
        ("DevTools", "devtools://devtools/bundled/inspector.html"),
    ]
    fake_pw, fake_browser, fake_ctx, fake_pages, modules_patch = _make_fake_cdp_environment(pages_spec)

    with patch.dict(sys.modules, modules_patch):
        # 1. Exact tab_hint match
        cdp1 = CdpAttachedBrowser(allowed_hosts=["example.com"])
        info1 = cdp1.connect("http://127.0.0.1:9222", tab_hint="Settings")
        assert info1 == {"connected": True}
        assert cdp1.authorization_context()["origin"] == "https://example.com"
        cdp1.close()

        # 2. 0 match -> TAB_NOT_FOUND
        cdp2 = CdpAttachedBrowser(allowed_hosts=["example.com"])
        try:
            cdp2.connect("http://127.0.0.1:9222", tab_hint="__NoSuchTab__")
            raise AssertionError("Expected TAB_NOT_FOUND")
        except BrowserError as err:
            assert err.code == "TAB_NOT_FOUND"
            assert "Portal Home" not in str(err)

        # 3. Multiple matches -> AMBIGUOUS_TAB
        cdp3 = CdpAttachedBrowser(allowed_hosts=["example.com"])
        try:
            cdp3.connect("http://127.0.0.1:9222", tab_hint="Portal")
            raise AssertionError("Expected AMBIGUOUS_TAB")
        except BrowserError as err:
            assert err.code == "AMBIGUOUS_TAB"

        # 4. No tab_hint skips internal devtools:// / chrome:// pages and picks last real tab
        cdp4 = CdpAttachedBrowser(allowed_hosts=["example.com"])
        info4 = cdp4.connect("http://127.0.0.1:9222")
        assert info4 == {"connected": True}
        assert cdp4.authorization_context()["origin"] == "https://example.com"
        cdp4.close()

        # 5. Existing tab domain blocked by allowed_hosts even without goto
        cdp5 = CdpAttachedBrowser(allowed_hosts=["other.example.org"])
        try:
            cdp5.connect("http://127.0.0.1:9222", tab_hint="Settings")
            raise AssertionError("Expected domain check failure on existing tab")
        except BrowserError:
            pass

    # Strict non-destructive close: NEVER close context or user tabs!
    fake_ctx.close.assert_not_called()
    for pg in fake_pages:
        pg.close.assert_not_called()


def test_cdp_attach_batch_password_esc_and_non_destructive_disconnect() -> None:
    pages_spec = [("Work Tab", "https://example.com/app")]
    fake_pw, fake_browser, fake_ctx, fake_pages, modules_patch = _make_fake_cdp_environment(pages_spec)

    def _fake_snapshot(self, include_console_errors=False, network_idle_timeout_ms=None, check=None, selector=None):
        if check is not None:
            check()
        snap = dict(fake_pages[0]._fake_snapshot)
        self._snapshots[snap["snapshot_id"]] = _SnapshotState(
            snapshot_id=snap["snapshot_id"],
            url=snap["url"],
            epoch=self._page_epoch,
            created=time.monotonic(),
            refs={
                el["element_ref"]: _ElementRef(
                    ref=el["element_ref"],
                    role=el["role"],
                    name=el["name"],
                    backend_node_id=idx,
                    frame_id=None,
                    password=bool(el.get("password")),
                )
                for idx, el in enumerate(snap["elements"], 1)
            },
        )
        return snap

    with (
        patch.dict(os.environ, {"GEMINI_MCP_ALLOW_CDP_ATTACH": "1"}, clear=False),
        patch.dict(sys.modules, modules_patch),
        patch.object(CdpAttachedBrowser, "snapshot", _fake_snapshot),
    ):
        with TemporaryDirectory() as tmp:
            with _stage_3a(Path(tmp), allowed_hosts=["example.com"]) as (state, controls, port):
                client = Client(port, state.token())
                with fixture_approvals():
                    res = client.tool(
                        "browser_batch",
                        mode="cdp_attach",
                        cdp_url="http://127.0.0.1:9222",
                        tab_hint="Work Tab",
                        steps=[
                            {"action": "fill", "text": "Query", "value": "cdp test"},
                            {"action": "click", "text": "Submit"},
                        ],
                    )
                assert res["ok"] is True
                assert res["mode"] == "cdp_attach"
                assert "PAGE:Work Tab|https://example.com/app" in res["dom_dsl"]
                assert "b3|inp|Password|[REDACTED]" in res["dom_dsl"]

                # Unbound CDP keyboard events remain denied after explicit confirmation.
                with fixture_approvals():
                    key_res = client.tool("browser_batch", desktop_session=res["desktop_session"], mode="cdp_attach",
                                          steps=[{"action": "press", "key":"Enter"}])
                assert key_res["ok"] is False and key_res["stop_reason"]["code"] == "browser_target_unbound"
                fake_pages[0].keyboard.press.assert_not_called()
                # Password input blocked with Fail-Fast
                with fixture_approvals():
                    pwd_res = client.tool(
                        "browser_batch",
                        desktop_session=res["desktop_session"],
                        mode="cdp_attach",
                        steps=[{"action": "fill", "text": "Password", "value": "secret"}],
                    )
                assert pwd_res["ok"] is False
                assert pwd_res["stop_reason"]["code"] == "browser_password_protected"

                # Close & end_desktop_session disconnect ONLY (no context/page close!)
                with fixture_approvals():
                    closed = client.tool(
                        "browser_batch",
                        desktop_session=res["desktop_session"],
                        mode="cdp_attach",
                        steps=[{"action": "close"}],
                    )
                assert closed["ok"] is True and closed["closed"] is True
                assert fake_browser.close.call_count >= 1
                fake_ctx.close.assert_not_called()
                fake_pages[0].close.assert_not_called()

                # Esc emergency stop aborts cdp_attach immediately
                controls.stop()
                esc_res = client.tool(
                    "browser_batch",
                    denied=True,
                    mode="cdp_attach",
                    steps=[{"action": "extract"}],
                )
                assert esc_res.get("isError") is True


def test_playbook_hint_fires_once_at_5_steps_and_schema_stays_11_tools() -> None:
    # 1. Verify 5-step batch_actions triggers playbook_hint once, 6th step does not repeat
    with TemporaryDirectory() as tmp:
        with _stage_3a(Path(tmp)) as (state, _controls, port):
            client = Client(port, state.token())
            with (
                fixture_approvals(),
                patch("open_computeruse.desktop.send_input", return_value=1),
                patch("open_computeruse.batch_control.ForegroundGuard", _FakeForegroundGuard),
            ):
                raw_sel = client.result("tools/call", {"name": "select_and_observe", "arguments": {"target": "foreground"}})
                meta = json.loads(raw_sel["content"][0]["text"])
                lease, session_id = meta["lease"], meta["desktop_session"]

                r1 = client.tool(
                    "batch_actions",
                    lease=lease,
                    steps=[{"action": "press_keys", "key": "right"} for _ in range(3)],
                )
                assert "playbook_hint" not in r1

                r2 = client.tool(
                    "batch_actions",
                    lease=lease,
                    steps=[{"action": "press_keys", "key": "left"} for _ in range(2)],
                )
                assert "playbook_hint" in r2
                assert "5 valid steps recorded in session" in r2["playbook_hint"]

                r3 = client.tool(
                    "batch_actions",
                    lease=lease,
                    steps=[{"action": "press_keys", "key": "right"}],
                )
                assert "playbook_hint" not in r3

                # end_desktop_session resets trace buffer & hint flag
                client.tool("end_desktop_session", desktop_session=session_id)

    # 2. Verify lean stays at 11 tools and >=73% Schema reduction vs full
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
    full_bytes = len(json.dumps(full_tools, ensure_ascii=False).encode("utf-8"))
    lean_bytes = len(json.dumps(lean_fa_tools, ensure_ascii=False).encode("utf-8"))
    assert (1.0 - lean_bytes / full_bytes) >= 0.73
