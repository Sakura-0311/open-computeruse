"""Full-access web MCP member session stability & token persistence tests (T2 / 1.B).

Covers:
1. Active restricted remote/web principal in full mode survives access-token rotation on same mcp-session-id (200, not 404)
2. Normal non-restricted full OAuth client STILL returns 404 client_session_unavailable after token rotation
3. Remote master switch off->on (remote_epoch change) invalidates old session with 404 for web members too
4. Cross access_mode / issuer tokens are rejected with 401
5. PersistFullTokens=True restores refresh across restart; off purges persisted file; emergency stop revokes & clears
"""
from __future__ import annotations

import json
import socket
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from starlette.testclient import TestClient

from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.oauth import MCP_SCOPE, OAuthEndpoints, _s256_challenge
from open_computeruse.room_bus import close_all_room_buses, get_room_bus
from open_computeruse.server import create_app
from open_computeruse.state import LocalState

PUBLIC_URL = "https://full-fixture.example.test/mcp"
PUBLIC_HDRS = {"Host": "full-fixture.example.test", "X-Forwarded-For": "203.0.113.20"}
ADMIN_TOKEN = "full-web-admin-token-001"
AH = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _oauth_flow(http, redirect_uri: str, *, as_room_member: bool, platform: str | None = None):
    reg = http.post("/register", headers=PUBLIC_HDRS, json={"client_name": "FullClient", "redirect_uris": [redirect_uri]})
    assert reg.status_code == 201, reg.text
    cid = reg.json()["client_id"]
    verifier = "z" * 43
    ag = http.get(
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
    assert ag.status_code == 200, ag.text
    p = http.get("/_hub/admin/oauth-consent", headers=AH).json()["pending"]
    body = {"req_id": p["req_id"], "nonce": p["nonce"], "action": "approve", "as_room_member": as_room_member}
    if platform:
        body["platform"] = platform
    dec = http.post("/_hub/admin/oauth-consent", headers=AH, json=body)
    assert dec.status_code == 200, dec.text
    sub = http.post(
        "/authorize",
        headers={**PUBLIC_HDRS, "Origin": "https://full-fixture.example.test"},
        data={"req_id": p["req_id"], "action": "approve", "local_code": dec.json()["local_code"]},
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
    return cid, tok.json()


def _init(http, token: str):
    h = {**PUBLIC_HDRS, "Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
    r = http.post(
        "/mcp",
        headers=h,
        json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "c", "version": "1"}},
        },
    )
    assert r.status_code == 200, r.text[:250]
    h["Mcp-Session-Id"] = r.headers["mcp-session-id"]
    h["Mcp-Protocol-Version"] = "2025-11-25"
    http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    return h


def test_full_mode_session_stability_epoch_and_normal_client_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coord.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc.json"))
    monkeypatch.setenv("GEMINI_MCP_TOOL_PROFILE", "gemini_v1_lean")
    monkeypatch.setenv("GEMINI_MCP_PERSIST_FULL_TOKENS", "1")
    close_all_room_buses()

    state = LocalState(tmp_path / "state" / "inst1")
    state.initialize()
    ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coord.db")
    ctl.hotkey_registered = True
    store = FullAccessTokenStore(tmp_path / "fa_tokens", use_os_keychain=False)
    store.ensure_tokens()
    store.set_remote_switch(True, auto_close_hours=8.0)

    port = _free_port()
    app = create_app(
        state, ctl, port=port, public_url=PUBLIC_URL, hub_local_token=ADMIN_TOKEN,
        full_access_tokens=store,
        oauth_clients_path=tmp_path / "clients.json",
        oauth_access_tokens_path=tmp_path / "oauth_access.json",
    )
    app.set_active_custom_domain(PUBLIC_URL)
    bus = get_room_bus(ctl, state)
    ctl.interop.update_limits(allow_remote_interop=True)

    try:
        with TestClient(app, base_url=f"http://127.0.0.1:{port}", client=("127.0.0.1", 43211)) as http:
            assert http.post("/_hub/admin/web-mcp/settings", headers=AH, json={"web_mcp_members_enabled": True}).status_code == 200

            # 1. Active web member survives access-token refresh on same mcp-session-id
            web_cid, web_tok1 = _oauth_flow(http, "https://agent.meta.ai/api/hatch/oauth/callback", as_room_member=True, platform="meta_muse")
            h_web = _init(http, web_tok1["access_token"])
            ref_web = http.post(
                "/token",
                headers=PUBLIC_HDRS,
                data={"grant_type": "refresh_token", "refresh_token": web_tok1["refresh_token"], "client_id": web_cid},
            )
            assert ref_web.status_code == 200, ref_web.text
            t2 = ref_web.json()["access_token"]
            assert t2 != web_tok1["access_token"]
            h_web_t2 = {**h_web, "Authorization": f"Bearer {t2}"}
            call_t2 = http.post(
                "/mcp",
                headers=h_web_t2,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "agent_sync", "arguments": {"limit": 5, "include_context": False}}},
            )
            assert call_t2.status_code == 200, f"Expected 200 after refresh, got {call_t2.status_code}: {call_t2.text}"
            assert f"oc:{web_cid}" in call_t2.text

            # 2. Normal unrestricted full OAuth client STILL returns 404 after token refresh
            norm_cid, norm_tok1 = _oauth_flow(http, "https://normal-full.example.test/cb", as_room_member=False)
            h_norm = _init(http, norm_tok1["access_token"])
            ref_norm = http.post(
                "/token",
                headers=PUBLIC_HDRS,
                data={"grant_type": "refresh_token", "refresh_token": norm_tok1["refresh_token"], "client_id": norm_cid},
            )
            assert ref_norm.status_code == 200
            h_norm_t2 = {**h_norm, "Authorization": f"Bearer {ref_norm.json()['access_token']}"}
            call_norm = http.post(
                "/mcp",
                headers=h_norm_t2,
                json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
            )
            assert call_norm.status_code == 404, f"Normal full client should still 404 across token rotation, got {call_norm.status_code}"

            # 3. Turning remote master switch OFF then ON changes remote_epoch -> web member old session gets 404!
            store.set_remote_switch(False)
            store.set_remote_switch(True, auto_close_hours=8.0)
            call_epoch = http.post(
                "/mcp",
                headers=h_web_t2,
                json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "agent_sync", "arguments": {"limit": 5, "include_context": False}}},
            )
            assert call_epoch.status_code == 404, f"Epoch change must invalidate old session, got {call_epoch.status_code}"

            # 4. Cross-issuer token is rejected with 401
            app.oauth.update_endpoints(OAuthEndpoints.from_public_url("https://moved-domain.example.test/mcp"))
            moved_hdrs = {**PUBLIC_HDRS, "Host": "moved-domain.example.test", "Authorization": f"Bearer {t2}"}
            bad_iss = http.post("/mcp", headers=moved_hdrs, json={"jsonrpc": "2.0", "id": 5, "method": "tools/list", "params": {}})
            assert bad_iss.status_code == 401
            app.oauth.update_endpoints(OAuthEndpoints.from_public_url(PUBLIC_URL))
            persisted_refresh = ref_web.json()["refresh_token"]
            refresh_file = state.folder.parent / "oauth-refresh-full.dpapi"
            assert refresh_file.exists(), "PersistFullTokens=1 should persist oauth-refresh-full.dpapi"
    finally:
        close_all_room_buses()
        try:
            with ctl.interop._lock:
                if ctl.interop._conn is not None:
                    ctl.interop._conn.close()
                    ctl.interop._conn = None
        except Exception:
            pass

    # 5a. Restart with PersistFullTokens=1 -> refresh token still redeems!
    state2 = LocalState(tmp_path / "state" / "inst2")
    state2.initialize()
    ctl2 = Controls(state2, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coord.db")
    ctl2.hotkey_registered = True
    app2 = create_app(
        state2, ctl2, port=_free_port(), public_url=PUBLIC_URL, hub_local_token=ADMIN_TOKEN,
        full_access_tokens=store,
        oauth_clients_path=tmp_path / "clients.json",
        oauth_access_tokens_path=tmp_path / "oauth_access.json",
    )
    try:
        with TestClient(app2, base_url=f"http://127.0.0.1:{_free_port()}", client=("127.0.0.1", 43211)) as http2:
            r_keep = http2.post(
                "/token",
                headers=PUBLIC_HDRS,
                data={"grant_type": "refresh_token", "refresh_token": persisted_refresh, "client_id": web_cid},
            )
            assert r_keep.status_code == 200, f"Expected persisted full refresh to survive restart: {r_keep.status_code} {r_keep.text}"
            # Emergency stop revokes all sessions in memory and durably rejects future redemption
            ctl2.stop()
            assert not app2.oauth._refresh_tokens
            assert not app2.oauth._access_tokens
            r_after_stop = http2.post(
                "/token",
                headers=PUBLIC_HDRS,
                data={"grant_type": "refresh_token", "refresh_token": r_keep.json()["refresh_token"], "client_id": web_cid},
            )
            assert r_after_stop.status_code in (400, 401, 403)
    finally:
        close_all_room_buses()

    # 5b. Restart with PersistFullTokens=0 purges persisted refresh file
    dummy_file = tmp_path / "state" / "oauth-refresh-full.dpapi"
    dummy_file.write_bytes(b"stale-encrypted-token")
    monkeypatch.setenv("GEMINI_MCP_PERSIST_FULL_TOKENS", "0")
    state3 = LocalState(tmp_path / "state" / "inst3")
    state3.initialize()
    ctl3 = Controls(state3, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coord.db")
    ctl3.hotkey_registered = True
    create_app(
        state3, ctl3, port=_free_port(), public_url=PUBLIC_URL, hub_local_token=ADMIN_TOKEN,
        full_access_tokens=store,
        oauth_clients_path=tmp_path / "clients.json",
        oauth_access_tokens_path=tmp_path / "oauth_access.json",
    )
    try:
        assert not dummy_file.exists(), "PersistFullTokens=0 startup must purge oauth-refresh-full.dpapi"
    finally:
        close_all_room_buses()
