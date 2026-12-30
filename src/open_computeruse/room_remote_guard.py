"""MCP middleware enforcing the approved 5-tool remote allowlist and kill switches (P1/P2).

Approved remote tools (B05): ``agent_sync``, ``room_send``, ``room_manage``,
``agent_wait``, and read-only ``room_file``. ``agent_quota`` is strictly local-only.
Appended at the end of ``mcp.middleware`` so it runs INSIDE
``_bind_authenticated_client`` (where ContextVars and ``scope['state']`` are already
populated for the current HTTP request).
"""
from __future__ import annotations

import json
from typing import Any

from .interop import fingerprint_from_credential_material
from .room_bus import (
    EMERGENCY_STOPPED,
    RATE_LIMITED,
    REMOTE_INTEROP_DISABLED,
    REMOTE_TOOL_FORBIDDEN,
    RoomBus,
    get_room_bus,
)
from .web_member_profiles import is_web_member_platform

REMOTE_ALLOWED_TOOL_NAMES = frozenset({"agent_sync", "room_send", "room_manage", "agent_wait", "room_file"})

_INGRESS_KEY = "_ocu_interop_ingress_scope"
_OAUTH_KEY = "_gemini_oauth_client_id"
_CRED_KEY = "_ocu_interop_cred_material"


def _state_get(st: Any, key: str) -> Any:
    if st is None:
        return None
    if isinstance(st, dict):
        return st.get(key)
    return getattr(st, key, None)


def _var_get(var: Any) -> Any:
    if var is None:
        return None
    try:
        return var.get()
    except Exception:
        return None


def _method_name(ctx: Any) -> str:
    m = getattr(ctx, "method", "") or ""
    v = getattr(m, "value", m)
    return str(v or "")


def _tool_call_name(ctx: Any) -> str:
    params = getattr(ctx, "params", None)
    if params is None:
        return ""
    if isinstance(params, dict):
        return str(params.get("name") or "")
    return str(getattr(params, "name", "") or "")


def _wire_error(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "isError": False,
        "structuredContent": payload,
    }


def _err(code: str, message: str, retry_after_ms: int | None = None) -> dict[str, Any]:
    p: dict[str, Any] = {"ok": False, "code": code, "error_code": code, "message": message}
    if retry_after_ms is not None:
        p["retry_after_ms"] = int(retry_after_ms)
    return p


def _tool_item_name(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("name") or "")
    return str(getattr(item, "name", "") or "")


def make_room_remote_tool_guard(
    controls: Any,
    state: Any = None,
    ingress_var: Any = None,
    oauth_client_id_var: Any = None,
    identity_fn: Any = None,
    folded_only_room_tools: Any = (),
    bus: RoomBus | None = None,
):
    """Build the MCP middleware ``async (ctx, call_next) -> wire_result``."""

    folded_ref = folded_only_room_tools if folded_only_room_tools is not None else ()

    async def guard(ctx: Any, call_next: Any) -> Any:
        method = _method_name(ctx)
        if method not in ("tools/list", "tools/call"):
            return await call_next(ctx)

        request = getattr(ctx, "request", None) or getattr(ctx, "request_context", None)
        scope = getattr(request, "scope", None) or {}
        st = scope.get("state") if isinstance(scope, dict) else getattr(scope, "state", None)

        ingress = _state_get(st, _INGRESS_KEY) or _var_get(ingress_var) or ""
        oauth_client_id = _state_get(st, _OAUTH_KEY) or _var_get(oauth_client_id_var) or ""

        # Compute stable fingerprint of the caller (best effort, never raises).
        fp = ""
        if callable(identity_fn):
            try:
                t = identity_fn(None)
            except TypeError:
                try:
                    t = identity_fn(ctx)
                except Exception:
                    t = None
            except Exception:
                t = None
            if isinstance(t, (tuple, list)) and t:
                fp = str(t[0] or "")

        cred_mat = _state_get(st, _CRED_KEY)
        if not fp and cred_mat:
            try:
                fp = fingerprint_from_credential_material(str(cred_mat))
            except Exception:
                fp = ""
        if not fp and oauth_client_id:
            fp = fingerprint_from_credential_material(f"oauth-principal:{oauth_client_id}")

        bus_inst = bus or get_room_bus(controls, state)
        is_remote_ingress = (ingress == "remote")
        guard_lookup_failed = False
        try:
            p_status = bus_inst.is_remote_principal(
                oauth_client_id=oauth_client_id or None,
                node_fp=fp or None,
                raise_on_error=True,
            )
        except Exception:
            p_status = None
            guard_lookup_failed = True

        try:
            onboarding_active = bus_inst.remote_onboarding_active()
        except Exception:
            onboarding_active = True
            guard_lookup_failed = True

        if guard_lookup_failed and (is_remote_ingress or bool(oauth_client_id) or bool(fp)):
            # Fail-closed: never fall through as an unrestricted local caller when remote identity lookup errors.
            if method == "tools/list":
                return {"tools": []}
            return _wire_error(_err(REMOTE_TOOL_FORBIDDEN, "远程主体校验失败，已按安全策略拒绝该调用。"))

        onboarding_restricted = bool(onboarding_active and (is_remote_ingress or bool(oauth_client_id)))

        # Only bound/registered remote principals (active OR revoked — never dropping restriction on
        # revoke or experimental toggle close), or onboarding-window remote candidates, are restricted.
        # Everything else behaves as a local caller (with folded-only tools hidden from tools/list).
        restricted = (p_status is not None) or onboarding_restricted
        plat_fn = getattr(bus_inst, "get_remote_principal_platform", None)
        principal_platform = (
            plat_fn(oauth_client_id=oauth_client_id or None, node_fp=fp or None)
            if callable(plat_fn) and p_status is not None
            else None
        )
        is_web_member = is_web_member_platform(principal_platform)
        if is_web_member:
            # User policy: web AI members (Gemini/Claude/Muse) receive full MCP tool permissions
            # (desktop control + browser + group chat, governed by OCU's safe/full mode & emergency stop).
            if bus_inst._stopped_by_controls() or bus_inst.is_emergency_active():
                if method == "tools/list":
                    return {"tools": []}
                return _wire_error(_err(EMERGENCY_STOPPED, "急停已激活，远程调用已被总闸拒绝。"))
            if oauth_client_id and p_status == "active":
                touch_fn = getattr(bus_inst, "touch_remote_principal_seen", None)
                if callable(touch_fn):
                    touch_fn(oauth_client_id=oauth_client_id, node_fp=fp or "")
            restricted = False

        if not restricted:
            if not is_web_member and fp:
                hb_fn = getattr(bus_inst, "touch_local_caller_heartbeat", None)
                if callable(hb_fn):
                    try:
                        hb_fn(node_fp=fp)
                    except Exception:
                        pass
            if method == "tools/list":
                res = await call_next(ctx)
                names_to_hide = set(folded_ref) if folded_ref else set()
                if not is_web_member and names_to_hide and isinstance(res, dict) and isinstance(res.get("tools"), list):
                    filtered = [t for t in res["tools"] if _tool_item_name(t) not in names_to_hide]
                    return {**res, "tools": filtered}
                return res
            return await call_next(ctx)

        subject_key = oauth_client_id or fp or "unknown-remote"

        # Restricted remote candidate handling.
        if method == "tools/list":
            if bus_inst._stopped_by_controls() or bus_inst.is_emergency_active():
                return {"tools": []}
            # Only expose the 5 whitelisted room tools (REMOTE_ALLOWED_TOOL_NAMES) for restricted remote callers.
            res = await call_next(ctx)
            if isinstance(res, dict) and isinstance(res.get("tools"), list):
                filtered = [t for t in res["tools"] if _tool_item_name(t) in REMOTE_ALLOWED_TOOL_NAMES]
                return {**res, "tools": filtered}
            return res

        # method == "tools/call" for restricted remote candidate
        name = _tool_call_name(ctx)

        # 1. Kill switch: emergency stop always wins for remote callers.
        if bus_inst._stopped_by_controls() or bus_inst.is_emergency_active():
            return _wire_error(_err(EMERGENCY_STOPPED, "急停已激活，远程群聊调用已被总闸拒绝。"))

        # 2. Non-whitelisted tools (including call_extended_tool pass-through) are rejected BEFORE handler execution.
        if name not in REMOTE_ALLOWED_TOOL_NAMES:
            throttled_now = bus_inst.record_remote_violation(subject_key)
            st_obj = state or getattr(controls, "state", None)
            if st_obj is not None and hasattr(st_obj, "audit"):
                try:
                    safe_name = name[:48]
                    st_obj.audit("room_remote_guard", "L0", "blocked", 0, detail=f"REMOTE_TOOL_FORBIDDEN:{safe_name}"[:140])
                except Exception:
                    pass
            _ = throttled_now
            return _wire_error(_err(REMOTE_TOOL_FORBIDDEN, f"远程成员无权调用工具 {name[:40]}，仅允许群聊白名单工具。"))

        # 3. Probe-throttle cooldown: after >20 boundary violations within 5 min, even whitelisted calls pause briefly.
        cooldown_ms = bus_inst.remote_cooldown_remaining_ms(subject_key)
        if cooldown_ms > 0:
            return _wire_error(_err(RATE_LIMITED, "远程成员多次触发工具权限边界，已进入短暂限速冷却。", retry_after_ms=max(100, cooldown_ms)))

        # 4. Global remote interop switch must be enabled for whitelisted room execution.
        if not bus_inst.is_remote_interop_enabled():
            return _wire_error(_err(REMOTE_INTEROP_DISABLED, "远程互通开关未开启（allow_remote_interop=0）。"))

        # 5. Whitelisted room tool: delegate to normal handler execution.
        return await call_next(ctx)

    return guard
