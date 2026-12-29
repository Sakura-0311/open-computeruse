"""P1 tool catalog, profile registration, custom template fallback and local_user HTTP route contracts."""
from __future__ import annotations

import json
import pathlib
import socket

import pytest
from starlette.testclient import TestClient

from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.room_bus import close_all_room_buses
from open_computeruse.server import _build_mcp_server, create_app
from open_computeruse.state import LocalState
from open_computeruse.tool_profiles import ToolProfile

ALL_PROFILES = [
    "gemini_v1_lean",
    "gemini_v1_compact",
    "gemini_v1_full",
    "desktop_minimal",
    "background_automation",
    "web_isolated",
]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _close_it(ctl) -> None:
    try:
        with ctl.interop._lock:
            if getattr(ctl.interop, "_conn", None) is not None:
                ctl.interop._conn.close()
                ctl.interop._conn = None
    except Exception:
        pass


def test_catalog_verify_registration_all_profiles(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "global_state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "global_state" / "coordination.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc.json"))

    catalog_path = pathlib.Path(__file__).resolve().parents[1] / "src" / "open_computeruse" / "tool_descriptions.json"
    catalog_keys = set(json.loads(catalog_path.read_text(encoding="utf-8")).keys())
    assert {"agent_sync", "room_send", "room_manage"} <= catalog_keys

    for prof in ALL_PROFILES:
        sub = tmp_path / f"prof_{prof}"
        sub.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("GEMINI_MCP_TOOL_PROFILE", prof)
        state = LocalState(sub)
        state.initialize()
        ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=sub / "coordination.db")
        ctl.hotkey_registered = True
        try:
            mcp, profile, _enabled = _build_mcp_server(state, ctl, port=_free_port(), is_stdio=False)
            assert isinstance(profile, ToolProfile)
            assert profile.name == prof, f"expected loaded profile {prof}, got {profile.name}"
            # Must not raise PolicyError:
            profile.verify_registration()
            default_cat = json.loads(catalog_path.read_text(encoding="utf-8"))
            expected_keys = {k for k, v in default_cat.items() if v.get("group") != "browser_real_tab"}
            assert set(profile._seen) == expected_keys == set(profile.catalog.keys()), (
                f"profile {prof}: registered handler set != tool_descriptions.json keys "
                f"(missing={len(catalog_keys - profile._seen)}, extra={len(profile._seen - catalog_keys)})"
            )
            # All three room tool handlers are also directly present in the tool manager for folding/remote whitelisting:
            for rname in ("agent_sync", "room_send", "room_manage"):
                t = mcp._tool_manager.get_tool(rname)
                assert t is not None and callable(t.fn), f"{rname} handler not callable in tool manager for {prof}"
        finally:
            close_all_room_buses()
            _close_it(ctl)


def test_local_custom_template_missing_new_tools_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "state" / "coordination.db"))
    monkeypatch.setenv("GEMINI_MCP_TOOL_PROFILE", "gemini_v1_lean")
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc.json"))

    state = LocalState(tmp_path)
    state.initialize()
    catalog_path = pathlib.Path(__file__).resolve().parents[1] / "src" / "open_computeruse" / "tool_descriptions.json"
    catalog_default = json.loads(catalog_path.read_text(encoding="utf-8"))

    # Legacy template: override descriptions are plain strings, missing the 3 new tools entirely.
    legacy = {
        k: f"LEGACY_OVERRIDE::{k}"
        for k, v in catalog_default.items()
        if k not in ("agent_sync", "room_send", "room_manage") and v.get("group") != "browser_real_tab"
    }
    # Keep it a realistic legacy template by preserving original descriptions for a sample except one marker override:
    legacy["get_status"] = "自定义模板自定义状态说明文字"
    for k in list(legacy.keys()):
        if k != "get_status":
            legacy[k] = catalog_default[k]["description"]

    tdir = pathlib.Path(state.folder) / "tool-descriptions"
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / "legacy.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    state.config["tool_description_template"] = "legacy"

    profile = ToolProfile.load(state)  # must not raise PolicyError
    assert profile.template == "legacy"
    assert profile.catalog["get_status"]["description"] == "自定义模板自定义状态说明文字", "custom override should apply"
    for rname in ("agent_sync", "room_send", "room_manage"):
        assert profile.catalog[rname]["description"] == catalog_default[rname]["description"], (
            f"{rname} should fall back to default description from tool_descriptions.json"
        )


def test_local_user_http_routes_full_contract(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coordination.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc.json"))
    monkeypatch.delenv("GEMINI_MCP_TOOL_PROFILE", raising=False)

    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coordination.db")
    ctl.hotkey_registered = True
    store = FullAccessTokenStore(tmp_path, use_os_keychain=False)
    store.ensure_tokens()
    token = "local-user-test-admin-token"
    port = _free_port()
    app = create_app(
        state, ctl, port=port, hub_local_token=token, full_access_tokens=store,
        public_url="https://example.invalid/mcp", oauth_clients_path=tmp_path / "clients.json",
        oauth_access_tokens_path=tmp_path / "oauth.json",
    )
    headers = {"Authorization": f"Bearer {token}"}
    try:
        with TestClient(app, base_url=f"http://127.0.0.1:{port}", client=("127.0.0.1", 43211)) as http:
            # Auth gate: no token -> 401.
            assert http.post("/_hub/admin/interop/room/list", json={}).status_code == 401
            assert http.post("/_hub/admin/interop/room/create", json={"title": "x"}).status_code == 401

            r_cand = http.post("/_hub/admin/interop/room/candidate-instances", json={}, headers=headers)
            assert r_cand.status_code == 200 and r_cand.json().get("ok") is True

            r_create = http.post("/_hub/admin/interop/room/create", json={"title": "HTTP契约群", "grant_matrix_message": False}, headers=headers)
            assert r_create.status_code == 200, r_create.text[:300]
            rid = r_create.json()["room_id"]

            r_list = http.post("/_hub/admin/interop/room/list", json={}, headers=headers)
            assert r_list.status_code == 200
            rids = [r["room_id"] for r in r_list.json().get("rooms", [])]
            assert rid in rids

            r_post = http.post("/_hub/admin/interop/room/post", json={"room_id": rid, "text": "local user HTTP 发言全文"}, headers=headers)
            assert r_post.status_code == 200 and r_post.json().get("ok") is True

            r_msgs = http.post("/_hub/admin/interop/room/messages", json={"room_id": rid, "limit": 50}, headers=headers)
            assert r_msgs.status_code == 200
            msgs = r_msgs.json().get("messages") or []
            assert any(m.get("text") == "local user HTTP 发言全文" for m in msgs)

            # Unapproved direct local room with external member: post targeted to an unbound member_key must respect matrix.
            r_kick = http.post("/_hub/admin/interop/room/kick", json={"room_id": rid, "member_key": "cred:nonexistent_target_123"}, headers=headers)
            assert r_kick.status_code in (400, 404)
            assert r_kick.json().get("ok") is not True

            # Unknown room/ subroute returns 404 cleanly.
            r_unk = http.post("/_hub/admin/interop/room/definitely-not-a-route", json={}, headers=headers)
            assert r_unk.status_code == 404
    finally:
        close_all_room_buses()
        _close_it(ctl)
