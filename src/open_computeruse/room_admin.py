"""Loopback-only HTTP admin routes for group chat rooms (P1).

Dispatched from ``server.py`` ``admin_interop`` under the ``room/`` prefix, which
already enforces loopback-only BearerGate (local_token), POST method, body size
limits and thread-pool execution. Only the local desktop user reaches here.
"""
from __future__ import annotations

import hmac
import secrets
from typing import Any

from .interop import InteropError
from .room_bus import (
    FEATURE_NOT_IN_PHASE,
    INVALID_ARGUMENT,
    PERMISSION_DENIED,
    REMOTE_INTEROP_DISABLED,
    RoomBus,
    RoomError,
    get_room_bus,
)
from .web_member_profiles import (
    GENERIC_REMOTE_PLATFORM,
    get_web_mcp_members_enabled,
    is_web_member_platform,
    normalize_remote_platform,
)

_OAUTH_OVERRIDE: Any = None
_OAUTH_LAST_SEEN: Any = None


def set_room_oauth(oauth: Any) -> None:
    global _OAUTH_OVERRIDE
    _OAUTH_OVERRIDE = oauth


def _resolve_oauth(explicit: Any, controls: Any, state: Any) -> Any:
    global _OAUTH_LAST_SEEN
    for cand in (
        explicit,
        _OAUTH_OVERRIDE,
        _OAUTH_LAST_SEEN,
        getattr(controls, "oauth", None),
        getattr(getattr(controls, "full_access", None), "oauth", None),
        getattr(state, "oauth", None),
    ):
        if cand is not None and (hasattr(cand, "local_decision") or hasattr(cand, "revoke_client")):
            if explicit is not None or _OAUTH_OVERRIDE is not None:
                _OAUTH_LAST_SEEN = cand
            return cand
    return None


def _extract_member_ref(body: dict[str, Any]) -> str | None:
    for k in ("member_ref", "member_key", "target_member_key", "target", "instance_ref", "node_fp"):
        v = body.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, dict) and v.get("kind") and v.get("profile"):
            return f"inst:{v['kind']}:{v['profile']}"
    return None


def _extract_member_refs_list(body: dict[str, Any]) -> list[str] | None:
    for k in ("member_refs", "member_keys", "targets"):
        v = body.get(k)
        if isinstance(v, list):
            out: list[str] = []
            for item in v:
                if isinstance(item, str) and item.strip():
                    out.append(item.strip())
                elif isinstance(item, dict) and item.get("kind") and item.get("profile"):
                    out.append(f"inst:{item['kind']}:{item['profile']}")
            return out
    return None


def _err_payload(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "code": code, "error_code": code, "error": code, "message": message}


def _handle_oauth_consent(body: dict[str, Any], bus: RoomBus, oauth_obj: Any, *, state: Any = None) -> tuple[int, dict[str, Any]]:
    req_id = str(body.get("req_id") or body.get("request_id") or "").strip()
    nonce = str(body.get("nonce") or body.get("local_nonce") or "").strip()
    action = str(body.get("action") or "approve").strip().lower()
    as_remote_member = bool(body.get("as_remote_member", body.get("remote_member", body.get("as_room_member", False))))
    alias = str(body.get("alias") or "").strip()[:64]
    raw_platform = body.get("platform")
    try:
        platform = normalize_remote_platform(str(raw_platform) if raw_platform is not None else None, default=GENERIC_REMOTE_PLATFORM)
    except ValueError as exc:
        return 400, _err_payload(INVALID_ARGUMENT, str(exc))

    if action not in ("approve", "deny"):
        return 400, _err_payload(INVALID_ARGUMENT, "action 必须是 approve 或 deny。")
    if oauth_obj is None or not hasattr(oauth_obj, "local_pending") or not hasattr(oauth_obj, "local_decision"):
        return 404, _err_payload("OAUTH_UNAVAILABLE", "当前实例未启用 OAuth 服务。")

    pending_raw = oauth_obj.local_pending()
    pending: dict[str, Any] | None = None
    if isinstance(pending_raw, dict):
        pending = pending_raw
    elif isinstance(pending_raw, list):
        for item in pending_raw:
            if isinstance(item, dict) and str(item.get("req_id") or "") == req_id:
                pending = item
                break

    # Verify exact req_id and nonce (constant-time) before any side effect or local_decision call.
    if (
        pending is None
        or not req_id
        or not nonce
        or not hmac.compare_digest(str(pending.get("req_id") or ""), req_id)
        or not hmac.compare_digest(str(pending.get("nonce") or ""), nonce)
    ):
        return 400, _err_payload("OAUTH_PENDING_MISMATCH", "待审批 OAuth 请求不存在、已过期或 nonce 不匹配。")

    client_id = str(pending.get("client_id") or "").strip()
    client_name = str(pending.get("client_name") or "").strip()
    bound_principal = False

    if action == "approve" and as_remote_member:
        if not client_id:
            return 400, _err_payload("OAUTH_PENDING_MISMATCH", "待审批请求缺少 client_id。")
        if is_web_member_platform(platform) and not get_web_mcp_members_enabled(state):
            return 403, _err_payload("WEB_MCP_MEMBERS_DISABLED", "网页 AI 接入群聊实验开关已关闭，请先在设置中开启。")
        # Step 1: persist active remote principal in its own transaction and COMMIT first.
        p_alias = alias or client_name or "远程成员"
        bus.upsert_active_remote_principal(client_id, client_name=client_name, alias=p_alias, platform=platform)
        bound_principal = True
        # Open short onboarding window so early pre-bind traffic is still treated as restricted.
        bus.open_remote_onboarding_window(900.0)

    # Step 2: call local_decision strictly with the exact 3-key command contract.
    decision = oauth_obj.local_decision({"req_id": req_id, "nonce": nonce, "action": action})
    if not isinstance(decision, dict):
        decision = {"ok": bool(decision)}
    status_code = 200 if decision.get("ok") else 409
    payload = dict(decision)
    payload.setdefault("ok", bool(decision.get("ok")))
    payload["as_remote_member"] = bool(bound_principal)
    if bound_principal:
        payload["principal_key"] = f"oc:{client_id}"
        payload["member_key"] = f"oc:{client_id}"
        payload["platform"] = platform
        payload["remote_principal_status"] = "active"
    return status_code, payload


def room_admin_dispatch(
    subpath: str,
    body: dict[str, Any] | None = None,
    controls: Any = None,
    state: Any = None,
    oauth: Any = None,
) -> tuple[int, dict[str, Any]]:
    """Dispatch ``room/*`` admin subroutes. Returns ``(http_status, json_dict)``."""
    if controls is None and body is not None and hasattr(body, "interop"):
        # Tolerate legacy positional (subpath, controls, body) only if clearly swapped; normal is (subpath, body, controls=...).
        pass
    body = dict(body or {}) if isinstance(body, dict) else {}
    raw_route = (subpath or "").strip().strip("/")
    route = raw_route if raw_route.startswith("room/") else f"room/{raw_route}"

    try:
        bus = get_room_bus(controls, state)

        if route == "room/list":
            return 200, bus.http_list_rooms(include_archived=bool(body.get("include_archived", False)))
        if route == "room/create":
            return 200, bus.http_create_room(body)
        if route == "room/candidate-instances":
            return 200, bus.http_candidate_instances()
        if route == "room/grant-matrix":
            return 200, bus.http_grant_matrix(body)
        if route == "room/revoke-matrix":
            return 200, bus.http_revoke_matrix(body)
        if route == "room/members":
            res = bus.manage(
                _local_user_actor=True, action="members", room_id=body.get("room_id"),
            )
            res["storage_info"] = bus.storage_info()
            return 200, res
        if route == "room/messages":
            res = bus.http_room_messages(body)
            res["storage_info"] = bus.storage_info()
            return 200, res
        if route == "room/post":
            tks = body.get("target_member_keys")
            if tks is None and body.get("target_member_key"):
                tks = [body.get("target_member_key")]
            res = bus.send(
                _local_user_sender=True,
                room_id=body.get("room_id"),
                text=str(body.get("text") if body.get("text") is not None else body.get("body") or ""),
                target_member_keys=tks,
                msg_type=str(body.get("msg_type") or "chat"),
                reply_to_message_id=body.get("reply_to_message_id"),
                client_msg_id=body.get("client_msg_id"),
                file_ids=body.get("file_ids"),
                mentions=body.get("mentions"),
            )
            return 200, res
        if route == "room/invite":
            refs = _extract_member_refs_list(body)
            single_ref = _extract_member_ref(body)
            if refs and single_ref and single_ref not in refs:
                refs.append(single_ref)
            elif not refs and single_ref:
                refs = [single_ref]
            res = bus.manage(
                _local_user_actor=True, action="invite", room_id=body.get("room_id"),
                member_ref=refs[0] if refs else None,
                member_refs=(refs[1:] if len(refs) > 1 else None),
                alias=body.get("alias"),
            )
            return 200, res
        if route == "room/kick":
            res = bus.manage(
                _local_user_actor=True, action="kick", room_id=body.get("room_id"),
                member_ref=_extract_member_ref(body),
            )
            return 200, res
        if route == "room/role":
            desired_role = body.get("role") or body.get("new_role") or "member"
            res = bus.manage(
                _local_user_actor=True, action="role", room_id=body.get("room_id"),
                member_ref=_extract_member_ref(body), role=str(desired_role), new_role=str(desired_role),
            )
            return 200, res
        if route == "room/settings":
            patch = dict(body.get("settings") or {}) if isinstance(body.get("settings"), dict) else {}
            for k, v in body.items():
                if k not in ("room_id", "settings", "grant_matrix_message", "grant_matrix_delegate"):
                    patch[k] = v
            out: dict[str, Any] = {"ok": True, "room_id": body.get("room_id")}
            if "allow_remote_members" in patch:
                en = bool(patch.pop("allow_remote_members"))
                ra = bus.http_remote_allow({
                    "room_id": body.get("room_id"), "enabled": en,
                    "confirm_remote_context_export": body.get("confirm_remote_context_export"),
                })
                out["allow_remote_members"] = ra["allow_remote_members"]
            if patch:
                sr = bus.manage(_local_user_actor=True, action="settings", room_id=body.get("room_id"), settings=patch)
                out.update(sr)
            if body.get("grant_matrix_message") or body.get("grant_matrix_delegate"):
                gm = bus.http_grant_matrix({
                    "room_id": body.get("room_id"),
                    "grant_matrix_delegate": bool(body.get("grant_matrix_delegate")),
                })
                out["matrix_edges_written"] = gm["matrix_edges_written"]
                out["matrix_revision"] = gm["matrix_revision"]
                out["local_user_matrix_grant"] = gm["local_user_matrix_grant"]
            return 200, out
        if route == "room/mark-read":
            return 200, bus.http_mark_read(body)
        if route == "room/revoke-message":
            return 200, bus.http_revoke_message(body)
        if route == "room/tasks":
            return 200, bus.http_list_tasks(body)
        if route == "room/summaries":
            return 200, bus.http_list_summaries(body)
        if route == "room/control":
            return 200, bus.http_control(body)
        if route == "room/remote-oauth-consent":
            oauth_obj = _resolve_oauth(oauth, controls, state)
            return _handle_oauth_consent(body, bus, oauth_obj, state=state)
        if route == "room/remote-principals":
            return 200, bus.http_remote_principals(body)
        if route == "room/remote-principal/bind":
            return 200, bus.http_remote_principal_bind(body)
        if route == "room/remote-principal/revoke":
            oauth_obj = _resolve_oauth(oauth, controls, state)
            return 200, bus.http_remote_principal_revoke(body, oauth=oauth_obj)
        if route == "room/remote-allow":
            return 200, bus.http_remote_allow(body)
        if route == "room/file-ticket":
            from .room_attachments import issue_local_user_ticket
            return 200, issue_local_user_ticket(bus, body)
        if route == "room/quota-overview":
            qm = bus.get_quota_monitor()
            return 200, qm.quota_overview(days=int(body.get("days") or 7))
        if route == "room/quota-action":
            qm = bus.get_quota_monitor()
            return 200, qm.quota_action(body)
        if route.startswith("room/quota"):
            return 404, _err_payload("NOT_FOUND", f"未知的额度管理路由: {route[:60]}")

        return 404, _err_payload("NOT_FOUND", f"未知的群聊管理路由: {route[:60]}")
    except RoomError as exc:
        return int(exc.status_code or 400), exc.to_http_dict()
    except InteropError as exc:
        return 400, _err_payload(exc.code, exc.message)
    except Exception as exc:  # pragma: no cover - defensive admin error containment
        st = state or getattr(controls, "state", None)
        if st is not None and hasattr(st, "audit"):
            try:
                st.audit("room_admin", "L0", "error", 0, detail=type(exc).__name__)
            except Exception:
                pass
        return 500, _err_payload("INTERNAL_ERROR", "群聊管理请求处理异常，未向客户端暴露内部细节。")
