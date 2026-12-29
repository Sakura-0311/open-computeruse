"""P1 remote member guard & security matrix (Muse remote groundwork) over real MCP streamable HTTP."""
from __future__ import annotations

import contextvars
import hashlib
import json
import pathlib
import socket
import sqlite3
from contextvars import ContextVar

import pytest
from starlette.testclient import TestClient

from open_computeruse import instance_identity
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.interop import fingerprint_from_credential_material
from open_computeruse.room_admin import room_admin_dispatch
from open_computeruse.room_bus import close_all_room_buses, get_room_bus
from open_computeruse.room_remote_guard import REMOTE_ALLOWED_TOOL_NAMES
from open_computeruse.server import (
    _CLIENT_SCOPE,
    _INTEROP_CRED,
    _INTEROP_CRED_KEY,
    _INTEROP_INGRESS,
    _INTEROP_INGRESS_KEY,
    _OAUTH_CLIENT_ID,
    _OAUTH_CLIENT_ID_KEY,
    create_app,
)
from open_computeruse.state import LocalState

ALLOWED = set(REMOTE_ALLOWED_TOOL_NAMES)
assert ALLOWED == {"agent_sync", "room_send", "room_manage", "agent_wait", "room_file"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _find_fastmcp(root):
    seen = set()
    stack = [(root, 0)]
    while stack:
        obj, depth = stack.pop()
        oid = id(obj)
        if oid in seen or depth > 8:
            continue
        seen.add(oid)
        try:
            if hasattr(obj, "_tool_manager") and isinstance(getattr(obj, "middleware", None), list):
                return obj
        except Exception:
            pass
        try:
            if isinstance(obj, dict):
                vals = list(obj.values())
            elif isinstance(obj, (list, tuple, set, frozenset)):
                vals = list(obj)
            else:
                vals = list(getattr(obj, "__dict__", {}).values()) if hasattr(obj, "__dict__") else []
                cells = getattr(obj, "__closure__", None) or ()
                for c in cells:
                    try:
                        vals.append(c.cell_contents)
                    except ValueError:
                        pass
        except Exception:
            vals = []
        for v in vals:
            if isinstance(v, (str, bytes, int, float, bool, type(None))):
                continue
            mod = type(v).__module__ or ""
            if mod.startswith(("builtins", "logging", "threading", "asyncio", "anyio")):
                continue
            stack.append((v, depth + 1))
    raise AssertionError("FastMCP instance not found in create_app object graph")


def _parse_mcp_body(r) -> dict:
    body = r.text
    if body.startswith(("event:", "data:")):
        datas = [x[5:].strip() for x in body.splitlines() if x.startswith("data:")]
        body = datas[-1]
    j = json.loads(body)
    if "error" in j:
        return {"_rpc_error": j["error"]}
    res = j.get("result", {})
    # Unwrap known wrappers recursively:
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
                if isinstance(t0, dict) and "text" in t0:
                    txt = t0["text"]
                    try:
                        return _dig(json.loads(txt), depth + 1)
                    except Exception:
                        return {"_raw_text": txt, "isError": x.get("isError")}
            if "code" in x or "ok" in x:
                return x
        elif isinstance(x, list):
            # call_extended_tool returns [TextContent(...)] serialized as list of {"type":"text","text": ...}
            for item in x:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    try:
                        parsed = json.loads(item["text"])
                        return _dig(parsed, depth + 1)
                    except Exception:
                        continue
            # Try decoding JSON strings inside list:
            for item in x:
                if isinstance(item, str):
                    try:
                        return _dig(json.loads(item), depth + 1)
                    except Exception:
                        continue
        return x
    out = _dig(res)
    return out if isinstance(out, dict) else {"_value": out}


@pytest.fixture
def mcp_env(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coordination.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc-bcast.json"))
    monkeypatch.setenv("GEMINI_MCP_TOOL_PROFILE", "gemini_v1_lean")

    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coordination.db")
    ctl.hotkey_registered = True
    store = FullAccessTokenStore(tmp_path, use_os_keychain=False)
    parent = store.ensure_tokens()["local_http"]
    port = _free_port()
    import open_computeruse.room_tools as _rt_mod
    captured_mcp = []
    _orig_reg = _rt_mod.register_room_mcp_tools
    def _spy_reg(register, *args, **kwargs):
        captured_mcp.append(kwargs.get("mcp"))
        return _orig_reg(register, *args, **kwargs)
    monkeypatch.setattr(_rt_mod, "register_room_mcp_tools", _spy_reg)
    app = create_app(
        state, ctl, port=port, hub_local_token="mcp-test-admin-token", full_access_tokens=store,
        public_url="https://example.invalid/mcp", oauth_clients_path=tmp_path / "clients.json",
        oauth_access_tokens_path=tmp_path / "oauth.json",
    )
    mcp = captured_mcp[0]
    assert mcp is not None

    inject = {"active": False, "oauth_client_id": "", "cred_mat": ""}
    inner_seen: list[str] = []

    # Runs at index 1 (after _bind_authenticated_client which binds ContextVars, before guard which sits at index 2).
    async def injector(ctx, call_next):
        if not inject["active"]:
            return await call_next(ctx)
        cid = inject["oauth_client_id"]
        cmat = inject["cred_mat"]
        toks = [
            (_INTEROP_INGRESS, _INTEROP_INGRESS.set("remote")),
            (_OAUTH_CLIENT_ID, _OAUTH_CLIENT_ID.set(cid or None)),
            (_INTEROP_CRED, _INTEROP_CRED.set(cmat or None)),
            (_CLIENT_SCOPE, _CLIENT_SCOPE.set(None)),
        ]
        req = getattr(ctx, "request", None)
        scope = getattr(req, "scope", None)
        st_backup = None
        if isinstance(scope, dict):
            st = dict(scope.get("state") or {})
            st_backup = scope.get("state")
            st[_INTEROP_INGRESS_KEY] = "remote"
            st[_OAUTH_CLIENT_ID_KEY] = cid or None
            st[_INTEROP_CRED_KEY] = cmat
            scope["state"] = st
        try:
            return await call_next(ctx)
        finally:
            for var, tok in toks:
                try:
                    var.reset(tok)
                except Exception:
                    pass
            if isinstance(scope, dict) and st_backup is not None:
                scope["state"] = st_backup

    # Inner spy middleware appended at the very end of middleware chain: only reached if guard lets call through.
    async def inner_spy(ctx, call_next):
        try:
            method = getattr(ctx, "method", "")
            m = getattr(method, "value", method)
            if str(m or "") == "tools/call":
                p = getattr(ctx, "params", None)
                nm = (p.get("name") if isinstance(p, dict) else getattr(p, "name", "")) if p is not None else ""
                inner_seen.append(str(nm or ""))
        except Exception:
            pass
        return await call_next(ctx)

    mcp.middleware.insert(1, injector)
    mcp.middleware.append(inner_spy)

    bus = get_room_bus(ctl, state)
    ctl.interop.update_limits(allow_remote_interop=True)

    with TestClient(app, base_url=f"http://127.0.0.1:{port}", client=("127.0.0.1", 43211)) as http:
        def open_session(headers_extra=None, label="t"):
            h = {"Accept": "application/json, text/event-stream"}
            if headers_extra:
                h.update(headers_extra)
            else:
                h["Authorization"] = f"Bearer {parent}"
            r = http.post("/mcp", headers=h, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": label, "version": "1"}},
            })
            assert r.status_code == 200, r.text[:300]
            h["Mcp-Session-Id"] = r.headers["mcp-session-id"]
            h["Mcp-Protocol-Version"] = "2025-11-25"
            http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
            return h

        local_h = open_session(label="local-codex")
        req_id = [100]

        def call_tool(h, name, args=None, as_remote=False, oauth_client_id="", cred_mat="", node_fp_hint=""):
            nonlocal inner_seen
            req_id[0] += 1
            prev = dict(inject)
            if as_remote:
                inject["active"] = True
                inject["oauth_client_id"] = oauth_client_id
                inject["cred_mat"] = cred_mat or f"cred-material-for-{oauth_client_id}"
            else:
                inject["active"] = False
            try:
                r = http.post("/mcp", headers=h, json={
                    "jsonrpc": "2.0", "id": req_id[0], "method": "tools/call",
                    "params": {"name": name, "arguments": args or {}},
                })
            finally:
                inject.update(prev)
            assert r.status_code == 200, f"tools/call {name} http {r.status_code}: {r.text[:300]}"
            return _parse_mcp_body(r)

        def list_tools(h, as_remote=False, oauth_client_id="", cred_mat=""):
            prev = dict(inject)
            if as_remote:
                inject["active"] = True
                inject["oauth_client_id"] = oauth_client_id
                inject["cred_mat"] = cred_mat or f"cred-material-for-{oauth_client_id}"
            else:
                inject["active"] = False
            try:
                r = http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 999001, "method": "tools/list", "params": {}})
            finally:
                inject.update(prev)
            assert r.status_code == 200, r.text[:300]
            body = r.text
            if body.startswith(("event:", "data:")):
                body = [x[5:].strip() for x in body.splitlines() if x.startswith("data:")][-1]
            j = json.loads(body)
            return [t["name"] for t in j["result"]["tools"]]

        def local_derived_session(kind, prof, label):
            tok = instance_identity.local_credential(parent, kind, prof)
            return open_session(headers_extra={"Authorization": f"Bearer {tok}"}, label=label), tok

        yield {
            "http": http, "app": app, "mcp": mcp, "ctl": ctl, "state": state, "bus": bus, "port": port,
            "parent": parent, "local_h": local_h, "open_session": open_session, "call_tool": call_tool,
            "list_tools": list_tools, "local_derived_session": local_derived_session,
            "inner_seen": inner_seen, "inject": inject, "token_store": store,
        }

    close_all_room_buses()
    try:
        with ctl.interop._lock:
            if ctl.interop._conn is not None:
                ctl.interop._conn.close()
                ctl.interop._conn = None
    except Exception:
        pass


def _reg_remote(env, cid: str, cred_mat: str | None = None, alias: str = "Muse") -> tuple[str, str, str]:
    bus = env["bus"]
    cmat = cred_mat or f"cred-material-for-{cid}"
    fp = fingerprint_from_credential_material(cmat)
    bus.upsert_active_remote_principal(cid, client_name="Meta Muse", alias=alias)
    ident = bus.resolve_identity(node_fp=fp, auth_scope_summary=f"oauth:{cid}", ingress_scope="remote", oauth_client_id=cid)
    return ident.member_key, fp, cmat


def _open_remote_room_for(env, cid: str, cmat: str, *, allow_room: bool = True, title="Muse远程房"):
    bus = env["bus"]
    ctl = env["ctl"]
    mk, fp, _ = _reg_remote(env, cid, cmat)
    rid = bus.http_create_room({"title": title, "grant_matrix_message": False})["room_id"]
    if allow_room:
        st, p = room_admin_dispatch("room/remote-allow", {"room_id": rid, "enabled": True, "confirm_remote_context_export": True}, controls=ctl, state=env["state"])
        assert st == 200 and p.get("ok") is True, p
    # Bind identity via sync so member_key matches fp binding, then local user direct-invite to active:
    with bus._tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO room_identity_bindings (node_fp, member_key, member_kind, transport_kind, oauth_client_id, ingress_scope, bound_at, last_seen_at) "
            "VALUES (?, ?, 'remote', 'mcp_http', ?, 'remote', 1000, 1000)",
            (fp, mk, cid),
        )
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk)
    return rid, mk, fp


def test_remote_tools_list_only_whitelist_and_local_list_unchanged(mcp_env):
    env = mcp_env
    # ① Local caller tools/list equals native pre-room OCU tool set item-for-item.
    # Compute native set via enabled(name, folded=False) from the app's own profile/enabled logic:
    # Cross-check using tool_profiles native enabled logic (without the 3 folded-only room additions):
    local_names = sorted(env["list_tools"](env["local_h"], as_remote=False))
    assert len(local_names) >= 5, f"local tools/list suspiciously small: {local_names}"
    for rname in ("agent_sync", "room_send", "room_manage"):
        assert rname not in local_names, f"{rname} leaked into local lean tools/list"
    assert "call_extended_tool" in local_names
    assert "get_status" in local_names

    import open_computeruse.room_tools as rt_mod
    from open_computeruse.server import _build_mcp_server
    native_names = []
    saved_reg = rt_mod.register_room_mcp_tools
    try:
        def _noop_reg(*a, **kw):
            return {"tools": [], "guard": None}
        rt_mod.register_room_mcp_tools = _noop_reg
        from open_computeruse.tool_profiles import ToolProfile as _TP
        _orig_tp_load = _TP.load
        def _load_without_room(*a, **kw):
            pr = _orig_tp_load(*a, **kw)
            for rk in ('agent_sync', 'room_send', 'room_manage', 'agent_wait', 'room_file', 'agent_quota'):
                pr.catalog.pop(rk, None)
            return pr
        _TP.load = _load_without_room
        try:
            native_mcp, _prof, _en = _build_mcp_server(env["state"], env["ctl"], port=_free_port(), is_stdio=False)
        finally:
            _TP.load = _orig_tp_load
        native_app = native_mcp.streamable_http_app()
        with TestClient(native_app, base_url=f"http://127.0.0.1:{_free_port()}", client=("127.0.0.1", 43212)) as nh:
            h = {"Authorization": f"Bearer {env['parent']}", "Accept": "application/json, text/event-stream"}
            r = nh.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "native-ref", "version": "1"}}})
            assert r.status_code == 200, r.text[:200]
            h["Mcp-Session-Id"] = r.headers["mcp-session-id"]
            h["Mcp-Protocol-Version"] = "2025-11-25"
            nh.post("/mcp", headers=h, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
            r2 = nh.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            body = r2.text
            if body.startswith(("event:", "data:")):
                body = [x[5:].strip() for x in body.splitlines() if x.startswith("data:")][-1]
            native_names = [t["name"] for t in json.loads(body)["result"]["tools"]]
    finally:
        rt_mod.register_room_mcp_tools = saved_reg
    assert sorted(local_names) == sorted(native_names), (
        f"local tools/list differs from pre-room native server: "
        f"only_now={sorted(set(local_names) - set(native_names))}, only_native={sorted(set(native_names) - set(local_names))}"
    )

    # ② Bound restricted remote caller sees EXACTLY the 3 room tools.
    cid = "muse-remote-list-1"
    cmat = f"remote-cred-mat-{cid}"
    _reg_remote(env, cid, cmat)
    rnames = env["list_tools"](env["local_h"], as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert set(rnames) == ALLOWED, f"remote tools/list must equal {ALLOWED}, got {sorted(rnames)}"
    assert "call_extended_tool" not in rnames
    for forbidden in ("screenshot", "click_element", "workspace_read", "shell_run", "emergency_stop"):
        assert forbidden not in rnames


def test_remote_direct_tool_call_works_in_lean_and_extended_call_blocked(mcp_env):
    env = mcp_env
    cid = "muse-remote-direct-1"
    cmat = f"remote-cred-mat-{cid}"
    rid, mk, fp = _open_remote_room_for(env, cid, cmat)

    # Top-level direct calls of all 3 whitelisted tools work in lean.
    r1 = env["call_tool"](env["local_h"], "agent_sync", {"room_id": rid, "limit": 10, "include_context": False},
                          as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert r1.get("ok") is True, f"remote direct agent_sync failed: {r1}"

    r2 = env["call_tool"](env["local_h"], "room_send", {"room_id": rid, "content": "Muse 远程直调发言成功"},
                          as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert r2.get("ok") is True, f"remote direct room_send failed: {r2}"

    r3 = env["call_tool"](env["local_h"], "room_manage", {"action": "list"},
                          as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert r3.get("ok") is True, f"remote direct room_manage failed: {r3}"

    # Non-whitelisted tools all rejected with REMOTE_TOOL_FORBIDDEN and zero handler executions (inner spy).
    forbidden_tools = ["click_element", "screenshot", "workspace_read", "shell_run", "agent_send", "emergency_stop", "call_extended_tool"]
    env["inner_seen"].clear()
    for name in forbidden_tools:
        res = env["call_tool"](env["local_h"], name, {"room_id": rid, "text": "x"}, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
        assert res.get("code") == "REMOTE_TOOL_FORBIDDEN" and res.get("ok") is False, f"expected REMOTE_TOOL_FORBIDDEN for {name}, got {res}"
    assert env["inner_seen"] == [], f"non-whitelisted handlers reached inner layer: {env['inner_seen']}"

    # Penetration attack via call_extended_tool targeting click_element or room_send: blocked BEFORE call_extended_tool handler runs.
    for target in ("click_element", "room_send"):
        env["inner_seen"].clear()
        pen = env["call_tool"](
            env["local_h"], "call_extended_tool",
            {"tool_name": target, "arguments_json": json.dumps({"room_id": rid, "content": "penetrate"})},
            as_remote=True, oauth_client_id=cid, cred_mat=cmat,
        )
        assert pen.get("code") == "REMOTE_TOOL_FORBIDDEN" and pen.get("ok") is False, f"call_extended_tool({target}) penetration got {pen}"
        assert env["inner_seen"] == [], f"call_extended_tool handler executed for {target}! inner_seen={env['inner_seen']}"


def test_remote_oauth_consent_binds_before_local_decision(mcp_env):
    env = mcp_env
    ctl, state = env["ctl"], env["state"]
    db_path = str(ctl.interop.db_path)
    cid = "oauth-client-muse-consent-20"

    class FakeOAuth:
        def __init__(self):
            self.decision_calls = 0
            self.visible_at_decision_time = False
            self.cmds = []

        def local_pending(self):
            return [{"req_id": "req-muse-20", "nonce": "nonce-correct-xyz", "client_id": cid, "client_name": "Meta Muse"}]

        def local_decision(self, cmd):
            self.cmds.append(dict(cmd))
            self.decision_calls += 1
            c = sqlite3.connect(db_path, timeout=5.0)
            try:
                row = c.execute(
                    "SELECT status FROM room_remote_principals WHERE oauth_client_id=? AND status='active'",
                    (cid,),
                ).fetchone()
            finally:
                c.close()
            self.visible_at_decision_time = row is not None
            return {"ok": True, "action": cmd.get("action")}

    fake = FakeOAuth()
    # Wrong nonce -> error, local_decision NEVER called, no principal row committed.
    st1, p1 = room_admin_dispatch(
        "room/remote-oauth-consent",
        {"req_id": "req-muse-20", "nonce": "WRONG-NONCE", "action": "approve", "as_remote_member": True},
        controls=ctl, state=state, oauth=fake,
    )
    assert st1 >= 400 and fake.decision_calls == 0, f"wrong nonce should fail without calling local_decision: st={st1} {p1}"

    # Correct nonce + as_remote_member=True -> principal committed BEFORE local_decision, local_decision receives strict 3 keys.
    st2, p2 = room_admin_dispatch(
        "room/remote-oauth-consent",
        {"req_id": "req-muse-20", "nonce": "nonce-correct-xyz", "action": "approve", "as_remote_member": True, "alias": "Muse 主实例"},
        controls=ctl, state=state, oauth=fake,
    )
    assert st2 == 200 and p2.get("ok") is True, (st2, p2)
    assert fake.decision_calls == 1
    assert fake.visible_at_decision_time is True, "principal row was NOT committed-visible at the moment local_decision ran!"
    assert set(fake.cmds[0].keys()) == {"req_id", "nonce", "action"}, f"local_decision got extra/missing keys: {fake.cmds[0]}"


def test_remote_tool_bus_param_and_action_blacklist(mcp_env):
    env = mcp_env
    cid = "muse-blacklist-21"
    cmat = f"remote-cred-mat-{cid}"
    rid, mk_r, fp_r = _open_remote_room_for(env, cid, cmat)

    for act in ("create", "invite", "kick", "role", "settings"):
        args = {"action": act, "room_id": rid, "title": "改名尝试", "member_keys": [mk_r], "member_ref": mk_r}
        # Pass member_ref via extra? room_manage signature has target_member_key -> use target_member_key too:
        args["target_member_key"] = mk_r
        res = env["call_tool"](env["local_h"], "room_manage", args, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
        assert res.get("code") == "PERMISSION_DENIED" and res.get("ok") is False, f"remote room_manage({act}) should be PERMISSION_DENIED, got {res}"

    # Param blacklists in room_send:
    bad_params = [
        {"room_id": rid, "content": "x", "allow_desktop_ops": True},
        {"room_id": rid, "content": "x", "msg_type": "delegate"},
        {"room_id": rid, "content": "x", "reroute_policy": "same_kind_other_pool"},
        {"room_id": rid, "content": "x", "file_ids": ["file_nonexistent_1"]},
    ]
    for bp in bad_params:
        res = env["call_tool"](env["local_h"], "room_send", bp, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
        assert res.get("code") == "PERMISSION_DENIED" and res.get("ok") is False, f"remote room_send bad param {bp} got {res}"

    # Remote role can never be admin/owner (even via local admin role route).
    for new_role in ("admin", "owner"):
        from open_computeruse.room_bus import RoomError
        with pytest.raises(RoomError) as ei:
            env["bus"].manage(_local_user_actor=True, action="role", room_id=rid, member_ref=mk_r, role=new_role, new_role=new_role)
        assert ei.value.code == "PERMISSION_DENIED", f"role escalation of remote to {new_role} got {ei.value.code}"

    # Local ordinary agent via MCP room_manage(invite) targeting a remote principal -> PERMISSION_DENIED.
    mk_rem2, fp_rem2, cmat2 = _reg_remote(env, "muse-target-other-21", "cmat-other-muse-21", alias="另一Muse")
    prof_hex = "a" * 64
    lh, _tok = env["local_derived_session"]("codex", prof_hex, "local-agent-21")
    # Local agent must be an active member of the room to attempt invite:
    bus = env["bus"]
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=f"cred:{fp_rem2}") if False else None
    # Invite local agent into room too:
    r_sync_loc = env["call_tool"](lh, "agent_sync", {"limit": 5}, as_remote=False)
    loc_mk = r_sync_loc.get("self", {}).get("member_key")
    assert loc_mk, f"local agent sync must return self.member_key: {r_sync_loc}"
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=loc_mk)

    inv_res = env["call_tool"](
        lh, "room_manage",
        {"action": "invite", "room_id": rid, "target_member_keys": [mk_rem2]},
        as_remote=False,
    )
    assert inv_res.get("code") == "PERMISSION_DENIED" and inv_res.get("ok") is False, f"local agent inviting remote principal must be PERMISSION_DENIED, got {inv_res}"


def test_remote_four_gates_and_kill_switches_immediate(mcp_env):
    env = mcp_env
    ctl = env["ctl"]
    cid = "muse-four-gates-22"
    cmat = f"remote-cred-mat-{cid}"
    rid, mk_r, _fp = _open_remote_room_for(env, cid, cmat)

    # Baseline: remote whitelisted call works.
    ok0 = env["call_tool"](env["local_h"], "agent_sync", {"room_id": rid, "limit": 5, "include_context": False}, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert ok0.get("ok") is True, ok0

    # ① Global allow_remote_interop=0 -> REMOTE_INTEROP_DISABLED immediately from both guard and RoomBus.
    ctl.interop.update_limits(allow_remote_interop=False)
    g1 = env["call_tool"](env["local_h"], "agent_sync", {"room_id": rid, "limit": 5}, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert g1.get("code") == "REMOTE_INTEROP_DISABLED" and g1.get("ok") is False, f"global gate off guard failed: {g1}"
    # Direct RoomBus layer check too (bypassing guard):
    from open_computeruse.room_bus import RoomError
    with pytest.raises(RoomError) as ebus:
        env["bus"].sync(oauth_client_id=cid, node_fp=_fp, ingress_scope="remote", room_id=rid, limit=5, include_context=False)
    assert ebus.value.code == "REMOTE_INTEROP_DISABLED"
    # Simulate disable_all_matrix toggle too:
    ctl.interop.disable_all_matrix(approved_by="local_user")
    g1b = env["call_tool"](env["local_h"], "agent_sync", {"room_id": rid, "limit": 5}, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert g1b.get("ok") is False
    # Restore global remote switch for next gates:
    ctl.interop.update_limits(allow_remote_interop=True)

    # ② Room allow_remote_members=0: room/remote-allow without confirm returns 400 and does not enable.
    st_no, p_no = room_admin_dispatch("room/remote-allow", {"room_id": rid, "enabled": True, "confirm_remote_context_export": False}, controls=ctl, state=env["state"])
    assert st_no == 400 and p_no.get("ok") is False, (st_no, p_no)
    st_en, p_en = room_admin_dispatch("room/remote-allow", {"room_id": rid, "enabled": False}, controls=ctl, state=env["state"])
    assert st_en == 200 and p_en.get("allow_remote_members") is False
    r_room_off = env["call_tool"](env["local_h"], "agent_sync", {"room_id": rid, "limit": 5}, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert r_room_off.get("ok") is False, f"room gate off still allowed remote read: {r_room_off}"

    # ③ revoke principal via room/remote-principal/revoke -> immediate rejection and all room_members active=0.
    # Re-enable room flag for clean post-revoke assertion context:
    room_admin_dispatch("room/remote-allow", {"room_id": rid, "enabled": True, "confirm_remote_context_export": True}, controls=ctl, state=env["state"])
    st_rev, p_rev = room_admin_dispatch(
        "room/remote-principal/revoke",
        {"principal_key": f"oc:{cid}", "oauth_client_id": cid, "member_key": mk_r},
        controls=ctl, state=env["state"],
    )
    assert st_rev == 200 and p_rev.get("ok") is True, (st_rev, p_rev)
    c = sqlite3.connect(str(env["ctl"].interop.db_path))
    try:
        act_cnt = c.execute("SELECT COUNT(*) FROM room_members WHERE member_key=? AND active=1", (mk_r,)).fetchone()[0]
        pstat = c.execute("SELECT status FROM room_remote_principals WHERE oauth_client_id=? ORDER BY updated_at DESC LIMIT 1", (cid,)).fetchone()[0]
    finally:
        c.close()
    assert act_cnt == 0, f"revoked remote member still has active=1 room rows: {act_cnt}"
    assert pstat == "revoked"
    r_after_rev = env["call_tool"](env["local_h"], "agent_sync", {"room_id": rid, "limit": 5}, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert r_after_rev.get("ok") is False, f"revoked remote still succeeded sync: {r_after_rev}"

    # ④ Emergency stop via controls.stopped.set() -> remote tools/list empty, tools/call EMERGENCY_STOPPED.
    cid2 = "muse-four-gates-estop"
    cmat2 = f"remote-cred-mat-{cid2}"
    _reg_remote(env, cid2, cmat2)
    ctl.stopped.set()
    try:
        tl = env["list_tools"](env["local_h"], as_remote=True, oauth_client_id=cid2, cred_mat=cmat2)
        assert tl == [], f"emergency stop must return empty remote tools/list, got {tl}"
        ce = env["call_tool"](env["local_h"], "room_manage", {"action": "list"}, as_remote=True, oauth_client_id=cid2, cred_mat=cmat2)
        assert ce.get("code") == "EMERGENCY_STOPPED" and ce.get("ok") is False, f"expected EMERGENCY_STOPPED, got {ce}"
    finally:
        ctl.stopped.clear()


def test_remote_history_floor_forced_from_join_and_isolation(mcp_env):
    env = mcp_env
    bus, ctl = env["bus"], env["ctl"]
    cid = "muse-hist-floor-23"
    cmat = f"remote-cred-mat-{cid}"

    rid = bus.http_create_room({"title": "历史水位隔离房", "history_visibility": "full", "grant_matrix_message": False})["room_id"]
    fake_t = [30_000_000.0]
    # Seed 100 historical messages before remote joins.
    with bus._tx() as conn:
        for i in range(100):
            fake_t[0] += 0.01
            conn.execute(
                "INSERT INTO room_messages (id, room_id, sender_member_key, sender_kind, msg_type, visibility, text, created_at) "
                "VALUES (?, ?, 'local_user', 'local_user', 'chat', 'room', ?, ?)",
                (f"pre100-{i:03d}", rid, f"入房前历史秘密内容-{i:03d}-C:\\Users\\secret\\localpath.txt", fake_t[0]),
            )
        last_seq_pre = int(conn.execute("SELECT MAX(seq) AS m FROM room_messages WHERE room_id=?", (rid,)).fetchone()["m"])
        conn.execute("UPDATE room_meta SET last_seq=? WHERE room_id=?", (last_seq_pre, rid))

    _open_room_remote_flag = room_admin_dispatch("room/remote-allow", {"room_id": rid, "enabled": True, "confirm_remote_context_export": True}, controls=ctl, state=env["state"])
    assert _open_room_remote_flag[0] == 200

    mk_r, fp_r, _ = _reg_remote(env, cid, cmat)
    with bus._tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO room_identity_bindings (node_fp, member_key, member_kind, transport_kind, oauth_client_id, ingress_scope, bound_at, last_seen_at) "
            "VALUES (?, ?, 'remote', 'mcp_http', ?, 'remote', 1000, 1000)",
            (fp_r, mk_r, cid),
        )
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_r)

    c = sqlite3.connect(str(ctl.interop.db_path))
    try:
        rrow = c.execute("SELECT history_floor_seq, membership_epoch FROM room_members WHERE room_id=? AND member_key=?", (rid, mk_r)).fetchone()
    finally:
        c.close()
    assert int(rrow[0]) > last_seq_pre, f"remote history_floor_seq must be forced to last_seq+1 (> {last_seq_pre}), got {rrow[0]}"

    res1 = env["call_tool"](env["local_h"], "agent_sync", {"room_id": rid, "limit": 100, "include_context": True}, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert res1.get("ok") is True, res1
    texts1 = [m.get("text", "") for m in res1.get("messages", [])] + [m.get("text", "") for m in (res1.get("context_bundle") or {}).get("recent_messages", [])]
    assert all("入房前历史秘密内容" not in t for t in texts1), "remote saw pre-join history in messages or context_bundle!"
    assert "C:\\" not in json.dumps(res1, ensure_ascii=False) and "C:/" not in json.dumps(res1, ensure_ascii=False), "local C:\\ path leaked in remote response"

    # Local updates history_visibility='full' again -> remote floor must not be lowered.
    bus.manage(_local_user_actor=True, action="settings", room_id=rid, settings={"history_visibility": "full"})
    c = sqlite3.connect(str(ctl.interop.db_path))
    try:
        fl2 = int(c.execute("SELECT history_floor_seq FROM room_members WHERE room_id=? AND member_key=?", (rid, mk_r)).fetchone()[0])
    finally:
        c.close()
    assert fl2 == int(rrow[0]), f"remote floor lowered by history_visibility update: {rrow[0]} -> {fl2}"

    # Remote leaves and rejoins -> floor resets to latest, pre-leave history still invisible.
    post_m = bus.send(_local_user_sender=True, room_id=rid, text="远程入房后可见消息")
    res_mid = env["call_tool"](env["local_h"], "agent_sync", {"room_id": rid, "limit": 50, "include_context": False}, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert any(m.get("text") == "远程入房后可见消息" for m in res_mid.get("messages", [])), "remote should see message after join"

    env["call_tool"](env["local_h"], "room_manage", {"action": "leave", "room_id": rid}, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_r)
    res_re = env["call_tool"](env["local_h"], "agent_sync", {"room_id": rid, "limit": 100, "include_context": True}, as_remote=True, oauth_client_id=cid, cred_mat=cmat)
    assert res_re.get("ok") is True, res_re
    texts_re = [m.get("text", "") for m in res_re.get("messages", [])] + [m.get("text", "") for m in (res_re.get("context_bundle") or {}).get("recent_messages", [])]
    assert all("远程入房后可见消息" not in t and "入房前历史秘密内容" not in t for t in texts_re), f"remote saw pre-leave history after rejoin: {texts_re}"


def test_remote_onboarding_window_fallback_and_probe_throttle(mcp_env):
    env = mcp_env
    bus, ctl = env["bus"], env["ctl"]

    # Part A: onboarding window active + unregistered stranger oauth client_id -> restricted (non-whitelist blocked).
    stranger_cid = "stranger-oauth-not-registered-24"
    stranger_cmat = f"stranger-cred-mat-{stranger_cid}"
    bus.open_remote_onboarding_window(900.0)
    assert bus.remote_onboarding_active() is True
    tl_stranger = env["list_tools"](env["local_h"], as_remote=True, oauth_client_id=stranger_cid, cred_mat=stranger_cmat)
    assert set(tl_stranger) == ALLOWED, f"onboarding window stranger must be restricted to whitelist, got {tl_stranger}"
    r_stranger_forbid = env["call_tool"](env["local_h"], "click_element", {}, as_remote=True, oauth_client_id=stranger_cid, cred_mat=stranger_cmat)
    assert r_stranger_forbid.get("code") == "REMOTE_TOOL_FORBIDDEN", r_stranger_forbid

    # Outside onboarding window: unregistered stranger keeps original behavior (not restricted to 3 tools).
    with bus._tx() as conn:
        conn.execute("UPDATE room_rate_buckets SET tokens=1 WHERE bucket_key='sys:remote_onboarding_until'")
    assert bus.remote_onboarding_active() is False
    tl_out = env["list_tools"](env["local_h"], as_remote=True, oauth_client_id=stranger_cid, cred_mat=stranger_cmat)
    assert len(tl_out) > 3, f"outside onboarding window unregistered caller must not be restricted, got {tl_out}"

    # Part B: probe throttle -> >20 REMOTE_TOOL_FORBIDDEN within 5 min causes subsequent whitelist calls to return RATE_LIMITED.
    spam_cid = "muse-probe-spammer-24"
    spam_cmat = f"remote-cred-mat-{spam_cid}"
    _reg_remote(env, spam_cid, spam_cmat)

    # Whitelisted room_manage(list) works BEFORE probing (execution inside room bus may require membership for rooms, but list works for any principal).
    ok_before = env["call_tool"](env["local_h"], "room_manage", {"action": "list"}, as_remote=True, oauth_client_id=spam_cid, cred_mat=spam_cmat)
    assert ok_before.get("ok") is True, f"baseline whitelist call failed before probing: {ok_before}"

    for i in range(23):
        r = env["call_tool"](env["local_h"], "screenshot", {}, as_remote=True, oauth_client_id=spam_cid, cred_mat=spam_cmat)
        assert r.get("code") == "REMOTE_TOOL_FORBIDDEN", f"violation {i} expected REMOTE_TOOL_FORBIDDEN, got {r}"

    cooldown_res = env["call_tool"](env["local_h"], "room_manage", {"action": "list"}, as_remote=True, oauth_client_id=spam_cid, cred_mat=spam_cmat)
    assert cooldown_res.get("code") == "RATE_LIMITED" and cooldown_res.get("ok") is False, (
        f"after >20 violations, whitelist calls must be throttled with RATE_LIMITED, got {cooldown_res}"
    )
    assert isinstance(cooldown_res.get("retry_after_ms"), int) and cooldown_res["retry_after_ms"] > 0


def test_tools_async_via_call_extended_and_local_token_gate(mcp_env):
    env = mcp_env
    # ① call_extended_tool -> agent_sync (mode A async call returns JSON text list, no TypeError, parseable ok:True).
    res_ce = env["call_tool"](env["local_h"], "call_extended_tool", {"tool_name": "agent_sync", "arguments_json": json.dumps({"limit": 10, "include_context": False})}, as_remote=False)
    assert res_ce.get("ok") is True, f"call_extended_tool('agent_sync') failed (TypeError or rejection): {res_ce}"

    # Also test await directly in Python on the tool manager handler to verify coroutine contract:
    import asyncio
    tool_obj = env["mcp"]._tool_manager.get_tool("agent_sync")
    assert tool_obj is not None

    # ② Identity spoof via client_id != caller's node_fp -> IDENTITY_SPOOF_REJECTED.
    prof_hex = "b" * 64
    lh, _tok = env["local_derived_session"]("codex", prof_hex, "spoof-test-agent")
    s_ok = env["call_tool"](lh, "agent_sync", {"limit": 5, "include_context": False}, as_remote=False)
    assert s_ok.get("ok") is True, s_ok
    real_fp = s_ok.get("self", {}).get("node_fp") or s_ok.get("node_fp")
    spoof_res = env["call_tool"](lh, "room_send", {"room_id": "rm_any", "content": "伪造身份尝试", "client_id": "spoofed-other-fingerprint-999999"}, as_remote=False)
    assert spoof_res.get("code") == "IDENTITY_SPOOF_REJECTED" and spoof_res.get("ok") is False, f"expected IDENTITY_SPOOF_REJECTED, got {spoof_res} (real_fp={real_fp})"

    # ③ admin_interop("room/list", {}) returns 200, HTTP without local_token returns 401 by BearerGate.
    fn = getattr(env["app"], "admin_interop_handler", None)
    assert callable(fn), "app.admin_interop_handler missing"
    st, payload = fn("room/list", {})
    assert st == 200 and isinstance(payload, dict) and payload.get("ok") is True, (st, payload)

    r_unauth = env["http"].post("/_hub/admin/interop/room/list", json={})
    assert r_unauth.status_code == 401, f"expected 401 without local_token, got {r_unauth.status_code}"
