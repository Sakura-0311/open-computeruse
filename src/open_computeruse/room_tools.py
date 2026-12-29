"""MCP room tools (agent_sync, room_send, room_manage, agent_wait, room_file, agent_quota).

All 6 handlers are plain async functions registered through the host's
``register`` decorator so they participate in ``profile._seen`` and
``call_extended_tool`` (folded mode A) without raising TypeError. In lean
profiles they are also registered into ``mcp._tool_manager`` so a remote member
can call them at the top-level ``tools/call`` without going through
``call_extended_tool``; the room remote guard strips these folded-only entries
from local ``tools/list`` responses to keep the local catalog byte-for-byte
unchanged, and restricts remote ``tools/list`` to the approved 5-tool allowlist
(``agent_sync``, ``room_send``, ``room_manage``, ``agent_wait``, and read-only
``room_file``). ``agent_quota`` is strictly local-only and denied to remote members (B05).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from .room_bus import get_room_bus
from .room_remote_guard import make_room_remote_tool_guard

try:  # mcp >= 2.x
    from mcp.server.mcpserver import Context
except ImportError:  # pragma: no cover - older mcp layout
    from mcp.server.fastmcp import Context  # type: ignore

_ROOM_TOOL_DESCRIPTIONS: dict[str, str] = {
    "agent_sync": (
        "Synchronize your group-chat rooms incrementally from the server-managed timeline: returns new visible "
        "messages (room broadcast or targeted to you, honoring membership_epoch, history_floor_seq and the approval "
        "matrix), monotonic per-room cursor, per-room rate budget, context_bundle (summary + recent visible messages "
        "without overlap) and online presence. Omit after_seq to resume from your server-stored ack cursor; pass "
        "acks={room_id: ack_seq} to advance read receipts. Remote members must present their server-derived identity."
    ),
    "room_send": (
        "Post a chat or targeted message (or reply/result referencing reply_to_message_id) into an OCU group-chat room "
        "you belong to. Messages are stored once per room and fanned out logically to eligible members according to "
        "the room membership epoch, history floor and pairwise approval-matrix message/delegate tiers. Secret/token "
        "morphology is blocked before persistence; repeated client_msg_id with identical payload is idempotent."
    ),
    "room_manage": (
        "Manage group-chat membership and room metadata allowed to room members: list my rooms or members (action=list/"
        "members), create a room (local only), invite/kick/leave, or update room title/settings within permissions. "
        "Local creation/invitation writes real message-level matrix edges; remote members may only leave or read."
    ),
    "agent_wait": (
        "Long-poll wait for new group-chat messages or pending invitations with zero model token use while idle. "
        "After processing and replying to a returned batch, call agent_wait again with acks=[{room_id, up_to_seq}] "
        "(or a {room_id: seq} mapping). Messages are never auto-acknowledged and redeliver until acked. "
        "Local wait_s is clamped to 0..30s; restricted remote members to 0..10s (wait_clamped). "
        "Reasons: message, invited, timeout, removed_from_room, left_room, room_paused, emergency_stop, superseded, capacity_full."
    ),
    "room_file": (
        "Share and read group-chat file attachments (action=share, info, fetch, revoke). "
        "share stages a file in your room without sending a message: pass text (<=16 KiB snippet snapshot) or source_kind='workspace' "
        "with mount/name (<=4 MiB) or source_kind='full_access' with path (<=8 MiB); it never auto-posts. Then pass file_ids to room_send. "
        "Protected paths, credential names, links/hardlinks and secret/token content are always rejected. "
        "info returns metadata only (never local paths). fetch paginates text by character offset/max_chars (default 12000, max 24000) "
        "or returns a one-time local download_ticket for local members; restricted remote members are read-only (info/fetch), "
        "cannot get download_ticket, and can only read text pages or images <=1.5 MiB."
    ),
    "agent_quota": (
        "Read-only quota pool overview and delegate reroute explanation (action='list' or 'explain_route'). "
        "Returns desensitized pool labels, remaining percentages (estimated explicitly marked), reset countdowns and active alerts; "
        "never exposes local home paths, credentials or HMAC salts. Pool unblocking, merging and cloud toggles are local-user HTTP only. "
        "Restricted remote members cannot call this tool."
    ),
}


def _internal_error() -> dict[str, Any]:
    return {"ok": False, "code": "INTERNAL_ERROR", "error_code": "INTERNAL_ERROR", "message": "Internal room operation error."}


def _register_in_tool_manager(mcp: Any, name: str, fn: Any, description: str) -> bool:
    manager = getattr(mcp, "_tool_manager", None)
    if manager is None:
        return False
    try:
        existing = manager.get_tool(name)
    except Exception:
        existing = None
    if existing is not None:
        return False
    mcp.tool(name=name, description=description, structured_output=False)(fn)
    return True


def register_room_mcp_tools(
    register: Any,
    *,
    mcp: Any,
    controls: Any,
    state: Any = None,
    full_access: Any = None,
    identity_fn: Any = None,
    ingress_var: Any = None,
    oauth_client_id_var: Any = None,
) -> None:
    folded_only_room_tools: set[str] = set()
    catalog = _ROOM_TOOL_DESCRIPTIONS

    def _bus():
        return get_room_bus(controls, state)

    def _identity_kwargs(ctx: Any) -> dict[str, Any]:
        fp, scope_summary, oauth_client_id = "", None, None
        ingress = None
        if identity_fn is not None:
            for arg in (ctx, None):
                try:
                    ident = identity_fn(arg)
                except Exception:
                    continue
                if isinstance(ident, (tuple, list)) and len(ident) >= 4:
                    fp, _hint, ingress, scope_summary = ident[0], ident[1], ident[2], ident[3]
                    break
                if isinstance(ident, dict):
                    fp = ident.get("fp") or ident.get("node_fp") or ""
                    scope_summary = ident.get("auth_scope_summary") or ident.get("scope_summary")
                    ingress = ident.get("ingress_scope")
                    oauth_client_id = ident.get("oauth_client_id")
                    break
        if oauth_client_id_var is not None:
            try:
                oauth_client_id = oauth_client_id_var.get()
            except Exception:
                pass
        ingress_var_val = None
        if ingress_var is not None:
            try:
                ingress_var_val = ingress_var.get()
            except Exception:
                pass
        if ingress_var_val:
            ingress = ingress_var_val
        return {
            "node_fp": fp or None,
            "auth_scope_summary": scope_summary or None,
            "scope_summary": scope_summary or None,
            "oauth_client_id": oauth_client_id or None,
            "ingress_scope": "remote" if ingress == "remote" else "local",
            "transport_kind": "remote_streamable_http" if ingress == "remote" else "http_streamable",
        }

    @register(structured_output=False)
    async def agent_sync(
        ctx: Context,
        after_seq: int | None = None,
        room_id: str | None = None,
        limit: int = 100,
        acks: dict | list | None = None,
        include_context: bool = True,
        client_id: str | None = None,
        cursor: str | None = None,
        rooms_cursor: str | None = None,
        context_mode: str = "summary_plus_recent",
        context_token_budget: int | None = None,
        context_rounds: int | None = None,
        ack_up_to_seq: int | None = None,
    ) -> dict:
        try:
            bus = _bus()
            kw = _identity_kwargs(ctx)
            if isinstance(client_id, str) and client_id.strip() and kw.get("node_fp") and client_id.strip() != kw["node_fp"]:
                from .room_bus import RoomError
                raise RoomError("IDENTITY_SPOOF_REJECTED", "Supplied client_id does not match the authenticated identity.")
            res = await asyncio.to_thread(
                bus.sync,
                after_seq=after_seq if after_seq is not None else cursor,
                room_id=room_id,
                limit=max(1, min(int(limit or 100), 500)),
                acks=acks if isinstance(acks, (dict, list)) else None,
                ack_up_to_seq=ack_up_to_seq,
                include_context=bool(include_context),
                context_mode=context_mode or "summary_plus_recent",
                context_token_budget=context_token_budget,
                context_rounds=context_rounds,
                **kw,
            )
            return res
        except Exception as exc:
            from .room_bus import RoomError
            if isinstance(exc, RoomError):
                return exc.to_mcp_dict()
            return _internal_error()

    @register(structured_output=False)
    async def room_send(
        ctx: Context,
        room_id: str = "",
        content: str = "",
        msg_type: str = "chat",
        target_member_keys: list | None = None,
        reply_to_message_id: str | None = None,
        client_msg_id: str | None = None,
        allow_desktop_ops: bool = False,
        reroute_policy: str = "none",
        file_ids: list | None = None,
        client_id: str | None = None,
        message: str | None = None,
        mentions: list | None = None,
        mention_member_keys: list | None = None,
        task_status: str | None = None,
        deadline_s: int | None = None,
        expected_artifact: str | None = None,
    ) -> dict:
        try:
            bus = _bus()
            kw = _identity_kwargs(ctx)
            if isinstance(client_id, str) and client_id.strip() and kw.get("node_fp") and client_id.strip() != kw["node_fp"]:
                from .room_bus import RoomError
                raise RoomError("IDENTITY_SPOOF_REJECTED", "Supplied client_id does not match the authenticated identity.")
            body_text = content if content else (message or "")
            targets = target_member_keys if target_member_keys is not None else (mentions if mentions is not None else mention_member_keys)
            send_kw: dict[str, Any] = {}
            if task_status is not None:
                send_kw["task_status"] = task_status
            if deadline_s is not None:
                send_kw["deadline_s"] = deadline_s
            if expected_artifact is not None:
                send_kw["expected_artifact"] = expected_artifact
            res = await asyncio.to_thread(
                bus.send,
                room_id=room_id,
                content=body_text,
                msg_type=msg_type or "chat",
                target_member_keys=targets if isinstance(targets, list) else None,
                reply_to_message_id=reply_to_message_id,
                client_msg_id=client_msg_id,
                allow_desktop_ops=bool(allow_desktop_ops),
                reroute_policy=reroute_policy or "none",
                file_ids=file_ids if isinstance(file_ids, list) else None,
                **send_kw,
                **kw,
            )
            return res
        except Exception as exc:
            from .room_bus import RoomError
            if isinstance(exc, RoomError):
                return exc.to_mcp_dict()
            return _internal_error()

    @register(structured_output=False)
    async def room_manage(
        ctx: Context,
        action: str = "list",
        room_id: str | None = None,
        title: str | None = None,
        member_keys: list | None = None,
        target_member_keys: list | None = None,
        target_member_key: str | None = None,
        role: str | None = None,
        history_visibility: str | None = None,
        broadcast_matrix_mode: str | None = None,
        name: str | None = None,
        client_msg_id: str | None = None,
    ) -> dict:
        try:
            bus = _bus()
            kw = _identity_kwargs(ctx)
            targets = member_keys if member_keys is not None else target_member_keys
            if target_member_key and not targets:
                targets = [target_member_key]
            res = await asyncio.to_thread(
                bus.manage,
                action=action or "list",
                room_id=room_id,
                title=title if title is not None else name,
                member_keys=targets if isinstance(targets, list) else None,
                role=role,
                history_visibility=history_visibility,
                broadcast_matrix_mode=broadcast_matrix_mode,
                client_msg_id=client_msg_id,
                **kw,
            )
            return res
        except Exception as exc:
            from .room_bus import RoomError
            if isinstance(exc, RoomError):
                return exc.to_mcp_dict()
            return _internal_error()

    @register(structured_output=False)
    async def agent_wait(
        ctx: Context,
        room_id: str | None = None,
        wait_s: float = 25.0,
        acks: dict | list | None = None,
        report_status: str | None = None,
        subscribe_push: bool = False,
        client_id: str | None = None,
    ) -> dict:
        try:
            bus = _bus()
            kw = _identity_kwargs(ctx)
            if isinstance(client_id, str) and client_id.strip() and kw.get("node_fp") and client_id.strip() != kw["node_fp"]:
                from .room_bus import RoomError
                raise RoomError("IDENTITY_SPOOF_REJECTED", "Supplied client_id does not match the authenticated identity.")
            from .room_wake import get_room_wake_hub
            hub = get_room_wake_hub(bus)
            session = getattr(ctx, "session", None)
            if session is None:
                session = getattr(getattr(ctx, "request_context", None), "session", None)
            return await asyncio.to_thread(
                hub.wait,
                room_id=room_id,
                wait_s=wait_s,
                acks=acks if isinstance(acks, (dict, list)) else None,
                report_status=report_status if report_status in ("idle", "busy") else None,
                subscribe_push=bool(subscribe_push),
                client_id=client_id,
                session=session,
                **kw,
            )
        except Exception as exc:
            from .room_bus import RoomError
            if isinstance(exc, RoomError):
                return exc.to_mcp_dict()
            return _internal_error()

    @register(structured_output=False)
    async def room_file(
        ctx: Context,
        action: str = "info",
        room_id: str | None = None,
        file_id: str | None = None,
        message_id: str | None = None,
        source_kind: str = "workspace",
        mount: str | None = None,
        name: str | None = None,
        path: str | None = None,
        display_name: str | None = None,
        text: str | None = None,
        offset: int = 0,
        max_chars: int = 12000,
        task: str | None = None,
        desktop_session: str | None = None,
        client_id: str | None = None,
    ) -> Any:
        try:
            bus = _bus()
            kw = _identity_kwargs(ctx)
            if isinstance(client_id, str) and client_id.strip() and kw.get("node_fp") and client_id.strip() != kw["node_fp"]:
                from .room_bus import RoomError
                raise RoomError("IDENTITY_SPOOF_REJECTED", "Supplied client_id does not match the authenticated identity.")
            from .room_attachments import room_file_action
            res = await asyncio.to_thread(
                room_file_action,
                bus,
                action,
                room_id=room_id,
                file_id=file_id,
                message_id=message_id,
                source_kind=source_kind or "workspace",
                mount=mount,
                name=name,
                path=path,
                display_name=display_name,
                text=text,
                offset=offset,
                max_chars=max_chars,
                task=task,
                desktop_session=desktop_session,
                **kw,
            )
            if isinstance(res, dict) and isinstance(res.get("_mcp_image"), dict):
                img = res["_mcp_image"]
                meta = {k: v for k, v in res.items() if k != "_mcp_image"}
                from mcp.types import ImageContent, TextContent
                return [
                    TextContent(type="text", text=json.dumps(meta, ensure_ascii=False)),
                    ImageContent(type="image", data=str(img["data"]), mime_type=str(img["mime_type"])),
                ]
            return res
        except Exception as exc:
            from .room_bus import RoomError
            if isinstance(exc, RoomError):
                return exc.to_mcp_dict()
            return _internal_error()

    @register(structured_output=False)
    async def agent_quota(
        ctx: Context,
        action: str = "list",
        room_id: str | None = None,
        target_member_key: str | None = None,
        member_key: str | None = None,
        msg_type: str = "delegate",
        days: int = 7,
        client_id: str | None = None,
    ) -> dict:
        try:
            bus = _bus()
            kw = _identity_kwargs(ctx)
            if isinstance(client_id, str) and client_id.strip() and kw.get("node_fp") and client_id.strip() != kw["node_fp"]:
                from .room_bus import RoomError
                raise RoomError("IDENTITY_SPOOF_REJECTED", "Supplied client_id does not match the authenticated identity.")
            if kw.get("ingress_scope") == "remote":
                from .room_bus import RoomError, REMOTE_TOOL_FORBIDDEN
                raise RoomError(REMOTE_TOOL_FORBIDDEN, "远程成员无权调用 agent_quota。", status_code=403)
            act = (action or "list").strip()
            if act == "list":
                qm = bus.get_quota_monitor()
                return await asyncio.to_thread(qm.mcp_list_quota, room_id=room_id, days=max(1, min(90, int(days or 7))))
            if act == "explain_route":
                tgt = target_member_key or member_key or ""
                if not room_id or not tgt:
                    from .room_bus import INVALID_ARGUMENT, RoomError
                    raise RoomError(INVALID_ARGUMENT, "explain_route 需要 room_id 与 target_member_key。")
                def _explain():
                    from .quota_router import explain_route
                    with bus._tx(write=False) as conn:
                        ident = bus._resolve_caller(
                            conn, None, node_fp=kw.get("node_fp"),
                            ingress_scope=kw.get("ingress_scope"),
                            auth_scope_summary=kw.get("auth_scope_summary"),
                            oauth_client_id=kw.get("oauth_client_id"),
                            transport_kind=kw.get("transport_kind") or "",
                            record_binding=False,
                        )
                        return explain_route(
                            conn, bus=bus, sender_member_key=ident.member_key,
                            sender_node_fp=ident.node_fp or "", room_id=room_id,
                            target_member_key=tgt, msg_type=msg_type or "delegate",
                            now=bus._now(),
                        )
                return await asyncio.to_thread(_explain)
            from .room_bus import INVALID_ARGUMENT, RoomError
            raise RoomError(INVALID_ARGUMENT, f"不支持的 agent_quota action: {act[:40]}")
        except Exception as exc:
            from .room_bus import RoomError
            if isinstance(exc, RoomError):
                return exc.to_mcp_dict()
            return _internal_error()

    for _name, _fn in (
        ("agent_sync", agent_sync),
        ("room_send", room_send),
        ("room_manage", room_manage),
        ("agent_wait", agent_wait),
        ("room_file", room_file),
        ("agent_quota", agent_quota),
    ):
        if _register_in_tool_manager(mcp, _name, _fn, catalog[_name]):
            folded_only_room_tools.add(_name)

    # Mode A: local tools/list must remain 100% identical to pre-room OCU across all profiles
    # (hide both folded-only tools in lean and host-flattened ones in full; local callers use
    # call_extended_tool, which invokes _all_handlers directly). Remote restricted callers still
    # get the 5 whitelisted room tools top-level in tools/list and direct tools/call via _tool_manager.
    local_hidden_room_tools = set(catalog.keys()) | set(folded_only_room_tools)
    # Lazy bus: never instantiate RoomBus (or open interop.db / start daemon threads) during
    # _build_mcp_server. Guard resolves bus lazily at request time; tools call _bus() on invoke.
    guard = make_room_remote_tool_guard(
        controls,
        state,
        ingress_var=ingress_var,
        oauth_client_id_var=oauth_client_id_var,
        identity_fn=identity_fn,
        folded_only_room_tools=local_hidden_room_tools,
        bus=None,
    )
    middleware = getattr(mcp, "middleware", None)
    if isinstance(middleware, list):
        # Insert right after _bind_authenticated_client (index 0) so ContextVars are bound
        # and non-whitelisted remote tools are rejected before local_approval or handlers run.
        insert_at = 1 if middleware else 0
        middleware.insert(insert_at, guard)
    elif hasattr(mcp, "add_middleware"):
        mcp.add_middleware(guard)
    else:
        raise RuntimeError("Failed to install room_remote_guard: MCP server does not support middleware.")
