"""Offline end-to-end tests for web AI MCP group chat members (T1).

Covers:
1. Canonical member_key = oc:<oauth_client_id> + scheduled join intents + re-auth matrix inheritance
2. Atomic matrix edges & no all_required broadcast deadlock across 3 join orders
3. Atomic OAuth consent approval, DB-failure fail-closed, callback anti-downgrade
4. Experimental toggle 3.B semantics (close blocks NEW approvals/binds/pulls; active members keep working)
5. Revoke 4.B semantics (5 room tools return 403/reject; OAuth client & refresh token family survive)
6. 5-tool hard isolation across all 3 platforms + onboarding prompt JSON Schema contract
7. Offline cursor paging (25 messages) & 200-message directed backpressure
8. Legacy remote member_key migration idempotency + timestamped .bak backup
9. Quota unknown hard guards (collect_instance_quota, quota_overview, mcp_list_quota, web-mcp/members)
10. 9-language webmcp.* parity, placeholders, BOM, first-person singular, no private domains
"""
from __future__ import annotations

import json
import re
import socket
import sqlite3
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient

from open_computeruse import instance_identity
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.interop import fingerprint_from_credential_material
from open_computeruse.oauth import MCP_SCOPE, _s256_challenge
from open_computeruse.quota_collectors import collect_instance_quota
from open_computeruse.room_admin import room_admin_dispatch
from open_computeruse.room_bus import RoomBus, RoomError, close_all_room_buses, get_room_bus
from open_computeruse.room_remote_guard import REMOTE_ALLOWED_TOOL_NAMES
from open_computeruse.server import create_app
from open_computeruse.state import LocalState
from open_computeruse.web_member_profiles import (
    WEB_MEMBER_PLATFORMS,
    WEB_MEMBER_SLUGS,
    canonical_remote_member_key,
    get_web_mcp_members_enabled,
    set_web_mcp_members_enabled,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU")
PUBLIC_URL = "https://fixture.example.test/mcp"
ADMIN_TOKEN = "web-mcp-admin-token-001"
AH = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
PUBLIC_HDRS = {"Host": "fixture.example.test", "X-Forwarded-For": "203.0.113.10"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _parse_mcp_json(r) -> dict:
    body = r.text
    if body.startswith(("event:", "data:")):
        datas = [x[5:].strip() for x in body.splitlines() if x.startswith("data:")]
        body = datas[-1]
    j = json.loads(body)
    if "error" in j:
        return {"_rpc_error": j["error"]}
    res = j.get("result", {})

    def _dig(x, depth=0):
        if depth > 6:
            return x
        if isinstance(x, dict):
            sc = x.get("structuredContent")
            if isinstance(sc, dict) and sc:
                return _dig(sc, depth + 1)
            if "tools" in x and isinstance(x["tools"], list):
                return x
            content = x.get("content")
            if isinstance(content, list) and content:
                t0 = content[0]
                if isinstance(t0, dict) and isinstance(t0.get("text"), str):
                    try:
                        return _dig(json.loads(t0["text"]), depth + 1)
                    except Exception:
                        return {"_raw_text": t0["text"], "isError": x.get("isError")}
            return x
        return x

    out = _dig(res)
    return out if isinstance(out, dict) else {"_value": out}


@pytest.fixture
def web_env(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state_env"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coord.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc.json"))
    monkeypatch.setenv("GEMINI_MCP_TOOL_PROFILE", "gemini_v1_lean")
    close_all_room_buses()

    state = LocalState(tmp_path / "state_env")
    state.initialize()
    ctl = Controls(state, coordination_db_path=tmp_path / "coord.db")
    ctl.hotkey_registered = True
    port = _free_port()
    app = create_app(
        state,
        ctl,
        port=port,
        public_url=PUBLIC_URL,
        hub_local_token=ADMIN_TOKEN,
        oauth_clients_path=tmp_path / "clients.json",
        oauth_access_tokens_path=tmp_path / "oauth_access.json",
    )
    app.set_active_custom_domain(PUBLIC_URL)
    bus = get_room_bus(ctl, state)
    ctl.interop.update_limits(allow_remote_interop=True)

    with TestClient(app, base_url=f"http://127.0.0.1:{port}", client=("127.0.0.1", 43211)) as http:
        req_seq = [1]

        def oauth_connect(redirect_uri: str, client_name: str, platform: str | None = None,
                          alias: str = "", as_room_member: bool | None = True, approve_expect: int = 200):
            reg = http.post(
                "/register",
                headers=PUBLIC_HDRS,
                json={"client_name": client_name, "redirect_uris": [redirect_uri]},
            )
            assert reg.status_code == 201, reg.text
            cid = reg.json()["client_id"]
            verifier = "v" * 43
            auth_get = http.get(
                "/authorize",
                headers=PUBLIC_HDRS,
                params={
                    "response_type": "code",
                    "client_id": cid,
                    "redirect_uri": redirect_uri,
                    "code_challenge": _s256_challenge(verifier),
                    "code_challenge_method": "S256",
                    "resource": PUBLIC_URL,
                    "scope": MCP_SCOPE,
                },
            )
            assert auth_get.status_code == 200, auth_get.text
            pending = http.get("/_hub/admin/oauth-consent", headers=AH).json()["pending"]
            assert pending is not None and pending["client_id"] == cid
            body = {"req_id": pending["req_id"], "nonce": pending["nonce"], "action": "approve"}
            if as_room_member is not None:
                body["as_room_member"] = as_room_member
            if platform is not None:
                body["platform"] = platform
            if alias:
                body["alias"] = alias
            dec = http.post("/_hub/admin/oauth-consent", headers=AH, json=body)
            assert dec.status_code == approve_expect, f"{dec.status_code} {dec.text}"
            if approve_expect != 200:
                return {"cid": cid, "pending": pending, "decision": dec}
            local_code = dec.json()["local_code"]
            sub = http.post(
                "/authorize",
                headers={**PUBLIC_HDRS, "Origin": "https://fixture.example.test"},
                data={"req_id": pending["req_id"], "action": "approve", "local_code": local_code},
                follow_redirects=False,
            )
            assert sub.status_code == 302, sub.text
            code = parse_qs(urlsplit(sub.headers["location"]).query)["code"][0]
            tok = http.post(
                "/token",
                headers=PUBLIC_HDRS,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": cid,
                    "code_verifier": verifier,
                    "resource": PUBLIC_URL,
                },
            )
            assert tok.status_code == 200, tok.text
            return {"cid": cid, "tokens": tok.json(), "redirect_uri": redirect_uri}

        def mcp_init(access_token: str, label: str = "web"):
            h = {
                **PUBLIC_HDRS,
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json, text/event-stream",
            }
            r = http.post(
                "/mcp",
                headers=h,
                json={
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": label, "version": "1"}},
                },
            )
            assert r.status_code == 200, f"init {r.status_code}: {r.text[:200]}"
            h["Mcp-Session-Id"] = r.headers["mcp-session-id"]
            h["Mcp-Protocol-Version"] = "2025-11-25"
            http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
            return h

        def mcp_call(h: dict, name: str, args: dict | None = None):
            req_seq[0] += 1
            r = http.post(
                "/mcp",
                headers=h,
                json={"jsonrpc": "2.0", "id": req_seq[0], "method": "tools/call", "params": {"name": name, "arguments": args or {}}},
            )
            assert r.status_code == 200, f"tools/call {name} http {r.status_code}: {r.text[:250]}"
            return _parse_mcp_json(r)

        def mcp_list_tools(h: dict) -> list[dict]:
            req_seq[0] += 1
            r = http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": req_seq[0], "method": "tools/list", "params": {}})
            assert r.status_code == 200, r.text[:250]
            body = r.text
            if body.startswith(("event:", "data:")):
                body = [x[5:].strip() for x in body.splitlines() if x.startswith("data:")][-1]
            return json.loads(body)["result"]["tools"]

        def open_room(title: str = "Web测试群", allow_remote: bool = True) -> str:
            r = http.post("/_hub/admin/interop/room/create", headers=AH, json={"title": title, "grant_matrix_message": True})
            assert r.status_code == 200 and r.json()["ok"] is True
            rid = r.json()["room_id"]
            if allow_remote:
                ra = http.post(
                    "/_hub/admin/interop/room/remote-allow",
                    headers=AH,
                    json={"room_id": rid, "enabled": True, "confirm_remote_context_export": True},
                )
                assert ra.status_code == 200
            return rid

        yield {
            "tmp": tmp_path, "http": http, "app": app, "ctl": ctl, "state": state, "bus": bus, "port": port,
            "oauth_connect": oauth_connect, "mcp_init": mcp_init, "mcp_call": mcp_call,
            "mcp_list_tools": mcp_list_tools, "open_room": open_room,
        }

    close_all_room_buses()
    try:
        with ctl.interop._lock:
            if ctl.interop._conn is not None:
                ctl.interop._conn.close()
                ctl.interop._conn = None
    except Exception:
        pass


def test_atomic_consent_experimental_gate_and_anti_downgrade(web_env):
    http = web_env["http"]
    bus = web_env["bus"]

    # Default off (fail-closed)
    st = http.get("/_hub/admin/web-mcp/settings", headers=AH)
    assert st.status_code == 200 and st.json()["web_mcp_members_enabled"] is False

    # 1. With toggle OFF: as_room_member=True is rejected 403 and local_approved stays False
    res_off = web_env["oauth_connect"](
        "https://agent.meta.ai/api/hatch/oauth/callback", "Meta Muse",
        platform="meta_muse", as_room_member=True, approve_expect=403,
    )
    assert res_off["decision"].json()["error"] == "web_mcp_members_disabled"
    p_still = http.get("/_hub/admin/oauth-consent", headers=AH).json()["pending"]
    assert p_still is not None and p_still["approved"] is False
    # Deny to clear single pending slot
    http.post("/_hub/admin/oauth-consent", headers=AH, json={"req_id": p_still["req_id"], "nonce": p_still["nonce"], "action": "deny"})

    # 2. Explicit as_room_member=False on all 3 known web callbacks is allowed (preserves full desktop + chat)
    #    and MUST NOT register the client in room_remote_principals.
    assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": True}).status_code == 200
    for cb_uri in (
        "https://claude.ai/api/mcp/auth_callback",
        "https://oauth-redirect.googleusercontent.com/r/ocu",
        "https://agent.meta.ai/api/hatch/oauth/callback",
    ):
        r_full = web_env["oauth_connect"](cb_uri, "FullWebClient", as_room_member=False, approve_expect=200)
        assert "access_token" in r_full["tokens"]
        assert bus.is_active_remote_principal(r_full["cid"]) is False

    # 3. DB persistence failure -> never release local_code
    with patch.object(bus, "upsert_active_remote_principal", side_effect=RuntimeError("db_boom")):
        r_fail = web_env["oauth_connect"](
            "https://agent.meta.ai/api/hatch/oauth/callback", "Meta Muse",
            platform="meta_muse", as_room_member=True, approve_expect=409,
        )
        assert r_fail["decision"].json()["error"] == "remote_principal_persist_failed"
        assert "local_code" not in r_fail["decision"].json()
        p_cur = http.get("/_hub/admin/oauth-consent", headers=AH).json()["pending"]
        assert p_cur["approved"] is False
        http.post("/_hub/admin/oauth-consent", headers=AH, json={"req_id": p_cur["req_id"], "nonce": p_cur["nonce"], "action": "deny"})

    # 4. Non-web callback keeps existing normal client approval path
    normal = web_env["oauth_connect"]("https://other-client.example.test/cb", "NormalClient", as_room_member=False, approve_expect=200)
    assert "access_token" in normal["tokens"]


def test_canonical_key_scheduled_join_atomic_edges_and_broadcast(web_env):
    http = web_env["http"]
    bus = web_env["bus"]
    assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": True}).status_code == 200

    # Add two local agent members to a broadcast_matrix_mode='all_required' room
    rid = web_env["open_room"]("广播不连坐房")
    loc_a_fp = fingerprint_from_credential_material("local-agent-a")
    loc_b_fp = fingerprint_from_credential_material("local-agent-b")
    ident_a = bus.resolve_identity(loc_a_fp, "local_a", ingress_scope="local")
    ident_b = bus.resolve_identity(loc_b_fp, "local_b", ingress_scope="local")
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=ident_a.member_key)
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=ident_b.member_key)

    # Order 1: pull BEFORE remote ever comes online -> scheduled intent, NO edgeless room_members row!
    conn_muse = web_env["oauth_connect"](
        "https://agent.meta.ai/api/hatch/oauth/callback", "Meta Muse",
        platform="meta_muse", alias="Muse测试", as_room_member=True,
    )
    cid = conn_muse["cid"]
    canon_mk = canonical_remote_member_key(cid)

    inv = http.post("/_hub/admin/interop/room/invite", headers=AH, json={"room_id": rid, "member_key": canon_mk})
    assert inv.status_code == 200 and inv.json()["scheduled"] is True, inv.text

    c = sqlite3.connect(str(bus.db_path))
    try:
        active_row = c.execute("SELECT 1 FROM room_members WHERE room_id=? AND member_key=? AND active=1", (rid, canon_mk)).fetchone()
        intent_row = c.execute("SELECT status FROM room_remote_join_intents WHERE room_id=? AND oauth_client_id=?", (rid, cid)).fetchone()
    finally:
        c.close()
    assert active_row is None, "Must NOT insert active room_members row before node_fp exists!"
    assert intent_row is not None and intent_row[0] == "pending"

    # Broadcast while web member is scheduled still succeeds
    b1 = bus.send(caller=ident_a, room_id=rid, text="全员广播-预约期间")
    assert b1["ok"] is True

    # First MCP agent_sync activates join intent + builds bidirectional matrix edges + sees the room IMMEDIATELY
    h_muse = web_env["mcp_init"](conn_muse["tokens"]["access_token"], label="muse")
    s1 = web_env["mcp_call"](h_muse, "agent_sync", {"limit": 20, "include_context": False})
    assert s1["ok"] is True, s1
    assert s1["self"]["member_key"] == canon_mk
    rm_list = web_env["mcp_call"](h_muse, "room_manage", {"action": "list"})
    assert any(r["room_id"] == rid for r in rm_list.get("rooms", [])), f"Expected {rid} in {rm_list}"

    # Verify broadcast under all_required succeeds right after activation (no MATRIX_NOT_APPROVED!)
    b2 = bus.send(caller=ident_a, room_id=rid, text="全员广播-激活后")
    assert b2["ok"] is True
    # Directed message both ways succeeds
    d1 = bus.send(caller=ident_a, room_id=rid, text="定向给Muse", target_member_keys=[canon_mk])
    assert d1["ok"] is True
    d2 = web_env["mcp_call"](h_muse, "room_send", {"room_id": rid, "content": "Muse定向回复A", "msg_type": "chat", "target_member_keys": [ident_a.member_key], "client_msg_id": "m-d2-1"})
    assert d2["ok"] is True, d2

    # Order 2: pull ALREADY-online Gemini into the same room -> immediate activation + edges
    conn_gem = web_env["oauth_connect"](
        "https://oauth-redirect.googleusercontent.com/r/ocu", "Gemini Web",
        platform="gemini_web", alias="Gemini测试", as_room_member=True,
    )
    h_gem = web_env["mcp_init"](conn_gem["tokens"]["access_token"], label="gemini")
    web_env["mcp_call"](h_gem, "agent_sync", {"limit": 5, "include_context": False})
    gem_mk = canonical_remote_member_key(conn_gem["cid"])
    inv_gem = http.post("/_hub/admin/interop/room/invite", headers=AH, json={"room_id": rid, "member_key": gem_mk})
    assert inv_gem.status_code == 200 and inv_gem.json()["scheduled"] is False
    b3 = bus.send(caller=ident_b, room_id=rid, text="全员广播-双网页成员")
    assert b3["ok"] is True

    # Re-auth with a brand-new node_fp (new OAuth family) keeps canonical member_key, cursors, and inherits matrix edges!
    s_before = web_env["mcp_call"](h_muse, "agent_sync", {"room_id": rid, "limit": 20, "include_context": False})
    msgs_before = s_before.get("messages", [])
    assert msgs_before
    max_seq = max(m["seq"] for m in msgs_before)
    web_env["mcp_call"](h_muse, "agent_sync", {"room_id": rid, "ack_up_to_seq": max_seq, "include_context": False})

    new_fp = fingerprint_from_credential_material(f"reauth-new-family-{cid}")
    ident_reauth = bus.resolve_identity(new_fp, f"oauth:{cid}", ingress_scope="remote", oauth_client_id=cid, record_binding=True)
    assert ident_reauth.member_key == canon_mk
    # New node_fp inherited message edges with ident_a and ident_b
    assert bus.effective_matrix_level(new_fp, loc_a_fp) in ("message", "delegate")
    assert bus.effective_matrix_level(loc_a_fp, new_fp) in ("message", "delegate")
    # Cursor survived re-auth: syncing again returns no already-acked messages
    s_after = bus.sync(caller=ident_reauth, room_id=rid, limit=20, include_context=False)
    assert all(m["seq"] > max_seq for m in s_after.get("messages", []))


def test_3b_toggle_and_4b_revoke_semantics(web_env):
    http = web_env["http"]
    bus = web_env["bus"]
    assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": True}).status_code == 200

    rid = web_env["open_room"]("开关与撤销测试房")
    conn = web_env["oauth_connect"](
        "https://claude.ai/api/mcp/auth_callback", "Claude Web",
        platform="claude_web", alias="Claude成员", as_room_member=True,
    )
    cid = conn["cid"]
    canon_mk = canonical_remote_member_key(cid)
    h = web_env["mcp_init"](conn["tokens"]["access_token"], label="claude")
    web_env["mcp_call"](h, "agent_sync", {"limit": 5, "include_context": False})
    inv = http.post("/_hub/admin/interop/room/invite", headers=AH, json={"room_id": rid, "member_key": canon_mk})
    assert inv.status_code == 200

    # Prepare a second un-activated member with a pending join intent before flipping toggle OFF
    conn2 = web_env["oauth_connect"](
        "https://agent.meta.ai/api/hatch/oauth/callback", "Muse2",
        platform="meta_muse", alias="Muse2", as_room_member=True,
    )
    mk2 = canonical_remote_member_key(conn2["cid"])
    inv2 = http.post("/_hub/admin/interop/room/invite", headers=AH, json={"room_id": rid, "member_key": mk2})
    assert inv2.status_code == 200 and inv2.json()["scheduled"] is True

    # 3.B: turn experimental toggle OFF
    assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": False}).status_code == 200

    # Existing active web member keeps working AND receives full MCP tools (desktop control + room tools)
    ok_send = web_env["mcp_call"](h, "room_send", {"room_id": rid, "content": "开关关闭后我还能发", "msg_type": "chat", "client_msg_id": "3b-1"})
    assert ok_send["ok"] is True, ok_send
    ok_sync = web_env["mcp_call"](h, "agent_sync", {"room_id": rid, "limit": 5, "include_context": False})
    assert ok_sync["ok"] is True
    tools_active = {t["name"] for t in web_env["mcp_list_tools"](h)}
    assert set(REMOTE_ALLOWED_TOOL_NAMES).issubset(tools_active)
    assert len(tools_active) > len(REMOTE_ALLOWED_TOOL_NAMES)

    # Pending un-activated intent is cancelled rather than activated when toggle is OFF
    h2 = web_env["mcp_init"](conn2["tokens"]["access_token"], label="muse2")
    web_env["mcp_call"](h2, "agent_sync", {"limit": 5, "include_context": False})
    rm2 = web_env["mcp_call"](h2, "room_manage", {"action": "list"})
    assert all(r["room_id"] != rid for r in rm2.get("rooms", []))

    # New pull / new bind for web platform rejected while OFF
    inv_new = http.post("/_hub/admin/interop/room/invite", headers=AH, json={"room_id": rid, "member_key": mk2})
    assert inv_new.status_code == 403
    bind_new = http.post(
        "/_hub/admin/interop/room/remote-principal/bind",
        headers=AH,
        json={"oauth_client_id": "brand-new-web-cid", "platform": "gemini_web", "alias": "NewGem"},
    )
    assert bind_new.status_code == 403

    # 4.B: revoke via /_hub/admin/web-mcp/revoke -> room & matrix cut, ALL 5 tools 403, OAuth token STILL valid!
    rev = http.post(
        "/_hub/admin/web-mcp/revoke",
        headers=AH,
        json={"principal_key": canon_mk, "oauth_client_id": cid, "member_key": canon_mk},
    )
    assert rev.status_code == 200 and rev.json()["ok"] is True
    assert rev.json()["oauth_revoke"] is None

    # All 5 room tools reject with REMOTE_INTEROP_DISABLED
    for tname, targs in (
        ("agent_sync", {"room_id": rid, "limit": 5}),
        ("agent_wait", {"room_id": rid, "wait_s": 1}),
        ("room_send", {"room_id": rid, "content": "撤销后尝试", "msg_type": "chat"}),
        ("room_manage", {"action": "list"}),
        ("room_file", {"room_id": rid}),
    ):
        tr = web_env["mcp_call"](h, tname, targs)
        assert tr.get("ok") is False and tr.get("code") == "REMOTE_INTEROP_DISABLED", f"{tname}: {tr}"

    # Refresh token & MCP initialize still work (OAuth NOT revoked!) and web member keeps full non-room MCP access
    ref_res = http.post(
        "/token",
        headers=PUBLIC_HDRS,
        data={"grant_type": "refresh_token", "refresh_token": conn["tokens"]["refresh_token"], "client_id": cid},
    )
    assert ref_res.status_code == 200, f"4.B violated: refresh token was revoked! {ref_res.text}"
    h_ref = web_env["mcp_init"](ref_res.json()["access_token"], label="claude-after-revoke")
    tools_after = {t["name"] for t in web_env["mcp_list_tools"](h_ref)}
    assert set(REMOTE_ALLOWED_TOOL_NAMES).issubset(tools_after)
    assert len(tools_after) > len(REMOTE_ALLOWED_TOOL_NAMES)


@pytest.mark.parametrize(
    "platform,cb_uri",
    [
        ("gemini_web", "https://oauth-redirect.googleusercontent.com/r/ocu"),
        ("claude_web", "https://claude.ai/api/mcp/auth_callback"),
        ("meta_muse", "https://agent.meta.ai/api/hatch/oauth/callback"),
    ],
)
def test_five_tool_isolation_and_prompt_schema_contract(web_env, platform, cb_uri):
    http = web_env["http"]
    assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": True}).status_code == 200
    rid = web_env["open_room"](f"隔离测试-{platform}")
    conn = web_env["oauth_connect"](cb_uri, f"Client-{platform}", platform=platform, as_room_member=True)
    h = web_env["mcp_init"](conn["tokens"]["access_token"], label=platform)

    tools = web_env["mcp_list_tools"](h)
    schemas = {t["name"]: t["inputSchema"] for t in tools}
    assert {"agent_sync", "agent_wait", "room_send", "room_manage", "room_file"}.issubset(schemas.keys())
    assert len(schemas) > 5, "Web AI members must receive full MCP tools including desktop control"

    # Validate prompt example arguments against live JSON inputSchema
    examples = [
        ("agent_sync", {"room_id": rid, "limit": 20}),
        ("agent_sync", {"room_id": rid, "ack_up_to_seq": 1, "include_context": False}),
        ("room_send", {"room_id": rid, "content": "大家好", "msg_type": "chat", "client_msg_id": "u1"}),
        ("room_manage", {"action": "members", "room_id": rid}),
        ("agent_wait", {"room_id": rid, "wait_s": 10}),
        ("room_file", {"room_id": rid}),
    ]
    for tname, args in examples:
        props = schemas[tname].get("properties", {})
        for k in args:
            assert k in props, f"Prompt arg {k!r} missing in {tname} schema: {sorted(props.keys())}"
        assert "client_id" not in args
        assert "room_ids" not in args
        if tname == "room_send":
            assert "text" not in args

    # Emergency stop still wins as global kill switch for web AI members (rejected with 401 at BearerGate)
    web_env["ctl"].stopped.set()
    try:
        r_es_list = http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 9901, "method": "tools/list", "params": {}})
        assert r_es_list.status_code == 401, r_es_list.status_code
        r_es_call = http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 9902, "method": "tools/call", "params": {"name": "agent_sync", "arguments": {"room_id": rid}}})
        assert r_es_call.status_code == 401, r_es_call.status_code
    finally:
        web_env["ctl"].stopped.clear()

    # Activate & test param-level rejections
    web_env["mcp_call"](h, "agent_sync", {"limit": 5, "include_context": False})
    http.post("/_hub/admin/interop/room/invite", headers=AH, json={"room_id": rid, "member_key": canonical_remote_member_key(conn["cid"])})
    assert web_env["mcp_call"](h, "room_send", {"room_id": rid, "content": "x", "msg_type": "delegate"}).get("code") == "PERMISSION_DENIED"
    assert web_env["mcp_call"](h, "room_send", {"room_id": rid, "content": "x", "allow_desktop_ops": True}).get("code") == "PERMISSION_DENIED"
    assert web_env["mcp_call"](h, "room_send", {"room_id": rid, "content": "x", "file_ids": ["f1"]}).get("code") == "PERMISSION_DENIED"
    assert web_env["mcp_call"](h, "room_send", {"room_id": rid, "content": "x", "reroute_policy": "same_kind_other_pool"}).get("code") == "PERMISSION_DENIED"
    assert web_env["mcp_call"](h, "room_send", {"room_id": rid, "content": "a" * 5001}).get("ok") is False
    assert web_env["mcp_call"](h, "room_manage", {"action": "invite", "room_id": rid}).get("code") == "PERMISSION_DENIED"
    assert web_env["mcp_call"](h, "room_file", {"action": "share", "room_id": rid, "text": "x"}).get("code") == "REMOTE_INTEROP_DISABLED"


def test_offline_paging_backpressure_and_legacy_migration(web_env, tmp_path):
    http = web_env["http"]
    bus = web_env["bus"]
    assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": True}).status_code == 200
    rid = web_env["open_room"]("离线积压房")
    conn = web_env["oauth_connect"]("https://agent.meta.ai/api/hatch/oauth/callback", "Muse", platform="meta_muse", as_room_member=True)
    h = web_env["mcp_init"](conn["tokens"]["access_token"], label="muse-offline")
    web_env["mcp_call"](h, "agent_sync", {"limit": 5, "include_context": False})
    mk = canonical_remote_member_key(conn["cid"])
    http.post("/_hub/admin/interop/room/invite", headers=AH, json={"room_id": rid, "member_key": mk})

    for i in range(25):
        bus.send(_local_user_sender=True, room_id=rid, text=f"离线消息-{i:02d}", target_member_keys=[mk])

    p1 = web_env["mcp_call"](h, "agent_sync", {"room_id": rid, "limit": 20, "include_context": False})
    assert len(p1["messages"]) == 20 and p1["has_more"] is True
    # Re-sync WITHOUT ack -> still returns from beginning (zero lost messages!)
    p1_retry = web_env["mcp_call"](h, "agent_sync", {"room_id": rid, "limit": 20, "include_context": False})
    assert p1_retry["messages"][0]["seq"] == p1["messages"][0]["seq"]
    ack1 = max(m["seq"] for m in p1["messages"])
    web_env["mcp_call"](h, "agent_sync", {"room_id": rid, "ack_up_to_seq": ack1, "include_context": False})
    p2 = web_env["mcp_call"](h, "agent_sync", {"room_id": rid, "limit": 20, "include_context": False})
    # Includes 1 join system message (from_join) + 25 directed messages = 26 total -> 20 + 6
    all_seen = p1["messages"] + p2["messages"]
    directed_seen = [m for m in all_seen if str(m.get("text", "")).startswith("离线消息-")]
    assert len(directed_seen) == 25
    ack2 = max(m["seq"] for m in p2["messages"])
    web_env["mcp_call"](h, "agent_sync", {"room_id": rid, "ack_up_to_seq": ack2, "include_context": False})
    p3 = web_env["mcp_call"](h, "agent_sync", {"room_id": rid, "limit": 20, "include_context": False})
    assert p3["messages"] == []

    # 200-message directed backpressure check (from a local agent sender; human local_user bypasses quotas)
    sender_fp = fingerprint_from_credential_material("bp-local-sender")
    ident_sender = bus.resolve_identity(sender_fp, "bp_sender", ingress_scope="local")
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=ident_sender.member_key)
    for i in range(200):
        bus.send(_local_user_sender=True, room_id=rid, text=f"压测定向-{i:03d}", target_member_keys=[mk])
    with pytest.raises(RoomError) as bp_err:
        bus.send(caller=ident_sender, room_id=rid, text="第201条应被背压", target_member_keys=[mk])
    assert bp_err.value.code == "RECIPIENT_BACKPRESSURE"

    # Legacy remote member_key migration idempotency + .bak backup
    db_file = tmp_path / "legacy_interop.db"
    mig_bus = RoomBus(db_path=db_file, start_daemon=False)
    try:
        cid_leg = "legacy-oauth-client-99"
        fp_leg = "fp_legacy123456"
        with mig_bus._tx() as c:
            c.execute(
                "INSERT INTO room_meta (room_id, title, owner_member_key, allow_remote_members, created_by, created_at, updated_at) "
                "VALUES ('rm_leg', '老库房', 'local_user', 1, 'local_user', 1, 1)"
            )
            c.execute(
                "INSERT INTO room_remote_principals (principal_key, oauth_client_id, node_fp, client_name, alias, status, created_at, updated_at) "
                "VALUES (?, ?, ?, 'OldMuse', '老Muse', 'active', 1, 1)",
                (f"oc:{cid_leg}", cid_leg, fp_leg),
            )
            c.execute(
                "INSERT INTO room_members (room_id, member_key, member_kind, role, alias, history_floor_seq, agent_acked_seq, last_delivered_seq, active, created_at, updated_at) "
                "VALUES ('rm_leg', ?, 'remote', 'member', '老Muse', 5, 10, 12, 1, 1, 1)",
                (f"cred:{fp_leg}",),
            )
        moved1 = mig_bus._migrate_legacy_remote_member_keys_if_needed()
        assert moved1 >= 1
        assert list(tmp_path.glob("legacy_interop.db.pre_oc_migrate_*.bak"))
        with mig_bus._tx(write=False) as c:
            row_new = c.execute("SELECT member_kind, history_floor_seq, agent_acked_seq, active FROM room_members WHERE room_id='rm_leg' AND member_key=?", (f"oc:{cid_leg}",)).fetchone()
            row_old = c.execute("SELECT active FROM room_members WHERE room_id='rm_leg' AND member_key=?", (f"cred:{fp_leg}",)).fetchone()
        assert row_new is not None and row_new["member_kind"] == "remote" and row_new["agent_acked_seq"] == 10 and row_new["active"] == 1
        assert row_old["active"] == 0
        # Second run is idempotent
        assert mig_bus._migrate_legacy_remote_member_keys_if_needed() == 0
    finally:
        mig_bus.close()


def test_quota_unknown_guards_and_web_mcp_members_api(web_env):
    http = web_env["http"]
    bus = web_env["bus"]
    for slug in WEB_MEMBER_SLUGS:
        snap = collect_instance_quota({"member_key": f"inst:{slug}:0", "kind": slug}, salt=b"0" * 16)
        assert snap["remaining_pct"] is None
        assert snap["collect_status"] == "unavailable"
        assert snap["note"] == "web_platform_quota_unknown"

    assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": True}).status_code == 200
    web_env["oauth_connect"]("https://oauth-redirect.googleusercontent.com/r/ocu", "Gemini", platform="gemini_web", alias="Gemini卡", as_room_member=True)

    ov = bus.get_quota_monitor().quota_overview()
    assert all(not str(i["member_key"]).startswith("oc:") for i in ov["instances"])

    mres = http.get("/_hub/admin/web-mcp/members", headers=AH)
    assert mres.status_code == 200
    data = mres.json()
    assert data["ok"] is True
    assert len(data["members"]) == 1
    m0 = data["members"][0]
    assert m0["platform"] == "gemini_web"
    assert m0["slug"] == "gemini-web"
    assert m0["quota"]["known"] is False
    assert m0["quota"]["remaining_pct"] is None


def test_locales_webmcp_parity_and_first_person_discipline():
    locales_dir = REPO_ROOT / "desktop" / "locales"
    loaded = {}
    for loc in LOCALES:
        p = locales_dir / f"{loc}.json"
        raw = p.read_text(encoding="utf-8")
        assert not raw.startswith("\ufeff")
        d = json.loads(raw)
        loaded[loc] = {k: v for k, v in d.items() if k.startswith("webmcp.")}

    ref_keys = set(loaded["zh-CN"].keys())
    assert len(ref_keys) >= 80
    ph_re = re.compile(r"\{\d+\}")
    for loc in LOCALES:
        assert set(loaded[loc].keys()) == ref_keys, f"Key mismatch in {loc}"
        for k, v in loaded[loc].items():
            assert sorted(ph_re.findall(v)) == sorted(ph_re.findall(loaded["zh-CN"][k])), f"Placeholder mismatch {loc}:{k}"
            if loc in ("zh-CN", "zh-TW"):
                assert "我们" not in v and "我們" not in v, f"Plural first-person in {loc}:{k}"
            if loc == "en-US":
                assert re.search(r"\b(we|our|us)\b", v, re.I) is None, f"Forbidden we/our/us in en-US:{k}: {v}"
            # Ensure no hard-coded private server/domain crept into defaults
            assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", v.replace("127.0.0.1", "")), f"Raw IP in {loc}:{k}"


def test_authorize_post_html_meta_refresh_bridge(web_env):
    http = web_env["http"]
    assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": True}).status_code == 200
    redirect_uri = "https://oauth-redirect.googleusercontent.com/r/ocu_bridge_test"
    reg = http.post(
        "/register",
        headers=PUBLIC_HDRS,
        json={"client_name": "Gemini Bridge", "redirect_uris": [redirect_uri]},
    )
    assert reg.status_code == 201
    cid = reg.json()["client_id"]
    verifier = "b" * 43
    auth_get = http.get(
        "/authorize",
        headers=PUBLIC_HDRS,
        params={
            "response_type": "code",
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "code_challenge": _s256_challenge(verifier),
            "code_challenge_method": "S256",
            "resource": PUBLIC_URL,
            "scope": MCP_SCOPE,
        },
    )
    assert auth_get.status_code == 200
    pending = http.get("/_hub/admin/oauth-consent", headers=AH).json()["pending"]
    dec = http.post(
        "/_hub/admin/oauth-consent",
        headers=AH,
        json={
            "req_id": pending["req_id"],
            "nonce": pending["nonce"],
            "action": "approve",
            "as_room_member": True,
            "platform": "gemini_web",
        },
    )
    assert dec.status_code == 200
    sub = http.post(
        "/authorize",
        headers={
            **PUBLIC_HDRS,
            "Origin": "null",
            "Accept": "text/html,application/xhtml+xml",
        },
        data={"req_id": pending["req_id"], "action": "approve", "local_code": dec.json()["local_code"]},
        follow_redirects=False,
    )
    assert sub.status_code == 200
    assert "text/html" in sub.headers["content-type"]
    assert sub.headers["cache-control"] == "no-store"
    assert sub.headers["referrer-policy"] == "no-referrer"
    assert "<script" not in sub.text.lower()
    assert '<meta http-equiv="refresh" content="0;url=https://oauth-redirect.googleusercontent.com/' in sub.text
    assert "code=" in sub.text and "iss=" in sub.text

    # Non-HTML callers still receive raw 302
    raw_res = web_env["oauth_connect"](redirect_uri, "Gemini Raw", platform="gemini_web", as_room_member=True)
    assert raw_res["tokens"].get("access_token")


def test_ghost_dedup_activity_touch_and_connected_first_sort(web_env):
    http = web_env["http"]
    bus = web_env["bus"]
    assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": True}).status_code == 200

    # Two earlier Gemini OAuth approvals that never connect
    c1 = web_env["oauth_connect"]("https://oauth-redirect.googleusercontent.com/r/g1", "Gemini 1", platform="gemini_web", as_room_member=True)
    c2 = web_env["oauth_connect"]("https://oauth-redirect.googleusercontent.com/r/g2", "Gemini 2", platform="gemini_web", as_room_member=True)
    # Third Gemini connects and calls a non-room MCP endpoint (tools/list)
    c3 = web_env["oauth_connect"]("https://oauth-redirect.googleusercontent.com/r/g3", "Gemini 3", platform="gemini_web", as_room_member=True)
    h3 = web_env["mcp_init"](c3["tokens"]["access_token"], label="g3")
    tools = web_env["mcp_list_tools"](h3)
    assert len(tools) > 5

    # One unconnected Muse approval (different platform) stays active until superseded/stale
    cm = web_env["oauth_connect"]("https://agent.meta.ai/api/hatch/oauth/callback", "Muse New", platform="meta_muse", as_room_member=True)

    ov = bus.http_web_mcp_members_overview(include_revoked=False)
    active = ov["members"]
    active_cids = [m["oauth_client_id"] for m in active]
    assert c1["cid"] not in active_cids
    assert c2["cid"] not in active_cids
    assert c3["cid"] in active_cids
    assert cm["cid"] in active_cids

    # Connected active Gemini must sort ahead of unconnected Muse
    assert active[0]["oauth_client_id"] == c3["cid"]
    assert active[0]["has_node_fp"] is True
    assert active[0]["last_seen_at"] > 0
    assert active[1]["oauth_client_id"] == cm["cid"]
    assert active[1]["has_node_fp"] is False


def test_matrix_predicted_fp_backfill_deliver_to_approved_and_l2_wake(web_env):
    from open_computeruse.room_wake import get_room_wake_hub

    bus = web_env["bus"]
    http = web_env["http"]
    assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": True}).status_code == 200

    # Create room via http_create_room -> defaults to deliver_to_approved
    room = bus.http_create_room({"title": "矩阵默认放行测试", "allow_remote_members": True})
    rid = room["room_id"]
    bus.http_remote_allow({"room_id": rid, "enabled": True, "confirm_remote_context_export": True})
    with bus._tx(write=False) as conn:
        bm = conn.execute("SELECT broadcast_matrix_mode FROM room_meta WHERE room_id=?", (rid,)).fetchone()["broadcast_matrix_mode"]
    assert bm == "deliver_to_approved"

    # Invite an Antigravity local instance (using predicted fp only — no room_identity_bindings row yet!)
    prof = "a" * 64
    ag_mk = f"inst:antigravity:{prof}"
    ag_pred_fp = bus.predict_http_node_fp("antigravity", prof)
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=ag_mk, alias="反重力")

    # Connect Muse web member and pull into room -> bidirectional message edges granted to predicted fp!
    cm = web_env["oauth_connect"]("https://agent.meta.ai/api/hatch/oauth/callback", "Muse Matrix", platform="meta_muse", as_room_member=True)
    hm = web_env["mcp_init"](cm["tokens"]["access_token"], label="muse-mat")
    web_env["mcp_call"](hm, "agent_sync", {"limit": 5, "include_context": False})
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=canonical_remote_member_key(cm["cid"]))

    # _matrix_level_from_sender_to_member must find predicted fp edge!
    muse_fps = bus._node_fps_for_member(bus._conn(), canonical_remote_member_key(cm["cid"]))
    assert muse_fps
    with bus._tx(write=False) as conn:
        lvl = bus._matrix_level_from_sender_to_member(conn, muse_fps[0], canonical_remote_member_key(cm["cid"]), ag_mk)
    assert lvl == "message"

    # Broadcast from Muse succeeds without MATRIX_NOT_APPROVED
    b1 = web_env["mcp_call"](hm, "room_send", {"room_id": rid, "content": "大家好", "msg_type": "chat", "client_msg_id": "mat-1"})
    assert b1["ok"] is True, b1

    # Add a third member and manually set edge to 'off' -> deliver_to_approved still succeeds without blocking the whole broadcast!
    cg = web_env["oauth_connect"]("https://oauth-redirect.googleusercontent.com/r/matg", "Gem Mat", platform="gemini_web", as_room_member=True)
    hg = web_env["mcp_init"](cg["tokens"]["access_token"], label="gem-mat")
    web_env["mcp_call"](hg, "agent_sync", {"limit": 5, "include_context": False})
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=canonical_remote_member_key(cg["cid"]))
    with bus._tx() as conn:
        conn.execute(
            "UPDATE interop_matrix SET level='off' WHERE commander_fp=? AND target_fp=?",
            (muse_fps[0], ag_pred_fp),
        )
    b2 = web_env["mcp_call"](hm, "room_send", {"room_id": rid, "content": "部分放行广播", "msg_type": "chat", "client_msg_id": "mat-2"})
    assert b2["ok"] is True, b2

    # L2 wake hub keeps opt-in default False (while l3_enabled stays False),
    # and L1 agent_wait wakes immediately when a message arrives.
    hub = get_room_wake_hub(bus)
    assert hub.l2_enabled is False
    assert hub.l3_enabled is False

    import threading
    import time

    pre = bus.sync(member_key=ag_mk, room_id=rid, limit=50, include_context=False)
    if pre.get("next_cursor"):
        bus.sync(member_key=ag_mk, room_id=rid, acks={rid: int(pre["next_cursor"])}, limit=50, include_context=False)

    wait_result: dict = {}

    def _waiter():
        wait_result["res"] = hub.wait(member_key=ag_mk, room_id=rid, wait_s=5.0)

    th = threading.Thread(target=_waiter, daemon=True)
    th.start()
    time.sleep(0.15)
    sent = bus.send(_local_user_sender=True, room_id=rid, text="唤醒测试", msg_type="chat", client_msg_id="wake-1")
    assert sent["ok"] is True
    th.join(timeout=4.0)
    assert not th.is_alive()
    res = wait_result.get("res") or {}
    assert res.get("ok") is True and res.get("reason") == "message", res
    assert any((m.get("text") or m.get("content")) == "唤醒测试" for m in (res.get("messages") or [])), res
