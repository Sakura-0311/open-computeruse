"""P3-B quota-aware delegate routing and safe spawn HOME env overrides (§5.3.2).

Strict rules:
- ``reroute_policy`` defaults to ``"none"`` (never silently redirects explicit targets).
- Automatic rerouting applies ONLY to ``msg_type='delegate'``; ``chat`` is never blocked
  or rerouted due to pool exhaustion.
- Same-room, active, non-remote, same-kind, different-pool, healthy-or-half-open,
  matrix ``delegate``-approved candidates only. Never leaks tasks across rooms or to
  remote members, never bypasses the approval matrix.
- When no eligible peer exists, raises ``RoomError('QUOTA_EXHAUSTED_NO_PEER', ...)`` so
  the enclosing ``BEGIN IMMEDIATE`` transaction rolls back with 0 rows written.
- AG cross-HOME spawn redirect defaults to OFF (returns ``AG_HOME_REDIRECT_DISABLED``).
"""
from __future__ import annotations

import os
import sqlite3
import time
from typing import Any

from .quota_monitor import (
    DEFAULT_SOFT_REROUTE_THRESHOLD_PCT,
    get_setting,
    is_window_effective_authoritative,
    recompute_pool_exhaustion_tx,
    try_claim_half_open_tx,
)

QUOTA_EXHAUSTED_NO_PEER = "QUOTA_EXHAUSTED_NO_PEER"
AG_HOME_REDIRECT_DISABLED = "AG_HOME_REDIRECT_DISABLED"

_ADAPTER_TO_ENV = {
    "codex": "CODEX_HOME",
    "claude": "CLAUDE_CONFIG_DIR",
    "claude-code": "CLAUDE_CONFIG_DIR",
    "opencode": "OPENCODE_CONFIG_DIR",
}


def _target_quota_status(conn: sqlite3.Connection, member_key: str, now: float, soft_threshold: float) -> dict[str, Any]:
    inst = conn.execute(
        "SELECT member_key, kind, pool_key, collect_status FROM instance_quota WHERE member_key=?",
        (member_key,),
    ).fetchone()
    if inst is None:
        return {
            "has_record": False,
            "kind": "unknown",
            "pool_key": "",
            "collect_status": "pending_observation",
            "pool_state": "unknown",
            "should_reroute": False,
            "reason": "",
            "remaining_pct": None,
            "reset_in_s": None,
            "half_open_eligible": False,
        }

    kind = str(inst["kind"] or "unknown")
    pk = str(inst["pool_key"] or "")
    collect_status = str(inst["collect_status"] or "pending_observation")
    if not pk:
        return {
            "has_record": True,
            "kind": kind,
            "pool_key": "",
            "collect_status": collect_status,
            "pool_state": "unknown",
            "should_reroute": False,
            "reason": "",
            "remaining_pct": None,
            "reset_in_s": None,
            "half_open_eligible": False,
        }

    pool = conn.execute("SELECT * FROM quota_pools WHERE pool_key=?", (pk,)).fetchone()
    if pool is None:
        return {
            "has_record": True,
            "kind": kind,
            "pool_key": pk,
            "collect_status": collect_status,
            "pool_state": "unknown",
            "should_reroute": False,
            "reason": "",
            "remaining_pct": None,
            "reset_in_s": None,
            "half_open_eligible": False,
        }

    wins = conn.execute(
        "SELECT remaining_pct, resets_at, is_estimated, source, stale, exhausted, observed_at FROM quota_windows WHERE pool_key=?",
        (pk,),
    ).fetchall()
    min_auth_pct: float | None = None
    earliest_reset: float | None = None
    any_win_exhausted = False
    for wr in wins:
        resets_at = wr["resets_at"]
        expired = resets_at is not None and float(resets_at) <= now
        if resets_at is not None and not expired:
            ra = float(resets_at)
            earliest_reset = ra if earliest_reset is None else min(earliest_reset, ra)
        if is_window_effective_authoritative(wr, now):
            if wr["remaining_pct"] is not None:
                p = float(wr["remaining_pct"])
                min_auth_pct = p if min_auth_pct is None else min(min_auth_pct, p)
            if int(wr["exhausted"] or 0) or (wr["remaining_pct"] is not None and float(wr["remaining_pct"]) <= 0.0):
                any_win_exhausted = True
    reset_in_s = max(0, int(earliest_reset - now)) if earliest_reset is not None else None

    manual_disabled = bool(pool["manual_disabled"])
    override_until = float(pool["manual_override_until"]) if pool["manual_override_until"] is not None else None
    override_active = bool(override_until is not None and override_until > now)
    circ_until = float(pool["circuit_open_until"]) if pool["circuit_open_until"] is not None else None
    circ_open = bool(circ_until is not None and circ_until > now)
    circ_half_open_pending = bool(circ_until is not None and circ_until <= now and bool(pool["exhausted"]))
    pool_reason = str(pool["exhausted_reason"] or "")
    if override_active:
        exhausted = False
    elif circ_open or circ_half_open_pending:
        exhausted = True
    elif len(wins) > 0 and pool_reason != "runtime_429":
        exhausted = any_win_exhausted
    else:
        exhausted = bool(pool["exhausted"])
    half_open_inflight = bool(pool["half_open_inflight"])
    half_open_eligible = (
        exhausted
        and not manual_disabled
        and not half_open_inflight
        and (
            (circ_until is not None and circ_until <= now)
            or (circ_until is None and pool["exhausted_since"] is not None and float(pool["exhausted_since"]) <= now - 300.0)
        )
    )

    if manual_disabled:
        return {
            "has_record": True, "kind": kind, "pool_key": pk, "collect_status": collect_status,
            "pool_state": "manual_disabled", "should_reroute": True, "reason": "manual_disabled",
            "remaining_pct": min_auth_pct, "reset_in_s": reset_in_s, "half_open_eligible": False,
        }
    if circ_open:
        return {
            "has_record": True, "kind": kind, "pool_key": pk, "collect_status": collect_status,
            "pool_state": "circuit_open", "should_reroute": True, "reason": "circuit_open",
            "remaining_pct": min_auth_pct, "reset_in_s": max(0, int(circ_until - now)), "half_open_eligible": False,
        }
    if exhausted:
        return {
            "has_record": True, "kind": kind, "pool_key": pk, "collect_status": collect_status,
            "pool_state": "exhausted", "should_reroute": True, "reason": "pool_exhausted",
            "remaining_pct": min_auth_pct, "reset_in_s": reset_in_s, "half_open_eligible": half_open_eligible,
        }
    if min_auth_pct is not None and min_auth_pct <= soft_threshold:
        return {
            "has_record": True, "kind": kind, "pool_key": pk, "collect_status": collect_status,
            "pool_state": "soft_low_quota", "should_reroute": True, "reason": "soft_low_quota",
            "remaining_pct": min_auth_pct, "reset_in_s": reset_in_s, "half_open_eligible": False,
        }
    return {
        "has_record": True, "kind": kind, "pool_key": pk, "collect_status": collect_status,
        "pool_state": "ok" if min_auth_pct is not None else "unknown", "should_reroute": False, "reason": "",
        "remaining_pct": min_auth_pct, "reset_in_s": reset_in_s, "half_open_eligible": False,
    }


def _has_quota_tables(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='instance_quota'"
    ).fetchone() is not None


def select_route(
    conn: sqlite3.Connection,
    *,
    bus: Any,
    sender_member_key: str,
    sender_node_fp: str,
    is_local_user: bool,
    room_id: str,
    target_member_keys: list[str],
    msg_type: str,
    reroute_policy: str = "none",
    now: float | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Select effective targets for a delegate send under ``reroute_policy``.

    When ``reroute_policy='none'`` or ``msg_type != 'delegate'``, returns targets untouched
    with an optional non-blocking ``delivery_hint``.
    """
    ts = float(now if now is not None else time.time())
    if not _has_quota_tables(conn) or not target_member_keys:
        return {
            "effective_targets": list(target_member_keys),
            "rerouted": False,
            "route_meta": None,
            "half_open_probe": False,
            "delivery_hint": None,
        }

    soft_thr = float(get_setting(conn, "soft_reroute_threshold_pct", DEFAULT_SOFT_REROUTE_THRESHOLD_PCT))

    # Non-reroute mode (default) or plain chat: zero redirection.
    if reroute_policy != "same_kind_other_pool" or msg_type != "delegate":
        hints = []
        for tk in target_member_keys:
            st = _target_quota_status(conn, tk, ts, soft_thr)
            if st["pool_state"] in ("exhausted", "circuit_open", "manual_disabled"):
                hints.append(f"目标 {tk} 池状态={st['pool_state']}")
        return {
            "effective_targets": list(target_member_keys),
            "rerouted": False,
            "route_meta": None,
            "half_open_probe": False,
            "delivery_hint": "；".join(hints) if hints else None,
        }

    delegate_globally_on = bus._delegate_enabled(conn) if not is_local_user else True
    room_members = conn.execute(
        "SELECT member_key, member_kind FROM room_members WHERE room_id=? AND active=1 ORDER BY member_key ASC",
        (room_id,),
    ).fetchall()

    effective: list[str] = []
    seen_eff: set[str] = set()
    mappings: list[dict[str, Any]] = []
    half_open_probes: list[tuple[str, str]] = []
    any_rerouted = False
    half_open_used = False

    for req_target in target_member_keys:
        t_status = _target_quota_status(conn, req_target, ts, soft_thr)
        if not dry_run and t_status["pool_key"]:
            recompute_pool_exhaustion_tx(conn, t_status["pool_key"], now=ts, passive_refresh=True)
        if not t_status["should_reroute"]:
            if req_target not in seen_eff:
                seen_eff.add(req_target)
                effective.append(req_target)
            continue

        req_kind = t_status["kind"]
        req_pool = t_status["pool_key"]
        rejected = {
            "same_kind_only_total": 0,
            "same_pool": 0,
            "pool_unavailable": 0,
            "matrix_denied": 0,
            "not_logged_in": 0,
            "remote_excluded": 0,
        }
        healthy_cands: list[tuple[tuple[int, float, str], str, dict[str, Any], bool]] = []
        soft_cands: list[tuple[tuple[int, float, str], str, dict[str, Any], bool]] = []
        half_open_cands: list[tuple[tuple[int, float, str], str, dict[str, Any], bool]] = []

        if req_kind not in ("unknown", "unsupported", "") and req_target != "local_user":
            for rm in room_members:
                cand_mk = str(rm["member_key"])
                cand_mk_kind = str(rm["member_kind"] or "")
                if cand_mk == req_target or cand_mk == sender_member_key:
                    continue
                # Hard rule: never reroute to remote cloud members.
                if cand_mk_kind == "remote":
                    rejected["remote_excluded"] += 1
                    continue
                c_status = _target_quota_status(conn, cand_mk, ts, soft_thr)
                # Filter 2: same kind strictly required.
                if c_status["kind"] != req_kind:
                    continue
                rejected["same_kind_only_total"] += 1
                # Filter 3: different pool_key strictly required.
                if req_pool and c_status["pool_key"] == req_pool:
                    rejected["same_pool"] += 1
                    continue
                # Filter 6: exclude not_logged_in / unsupported / ls_not_running.
                if c_status["collect_status"] in ("not_logged_in", "unsupported", "ls_not_running"):
                    rejected["not_logged_in"] += 1
                    continue
                # Filter 5: approval matrix delegate permission strictly enforced.
                if not is_local_user:
                    lvl = bus._matrix_level_from_sender_to_member(conn, sender_node_fp, sender_member_key, cand_mk)
                    if not (lvl == "delegate" and delegate_globally_on):
                        rejected["matrix_denied"] += 1
                        continue
                # Filter 4: pool availability (healthy > unknown > soft low > half-open).
                ps = c_status["pool_state"]
                if ps in ("manual_disabled", "circuit_open"):
                    rejected["pool_unavailable"] += 1
                    continue
                if ps == "exhausted":
                    if c_status["half_open_eligible"] and c_status["pool_key"]:
                        half_open_cands.append(((3, 0.0, cand_mk), cand_mk, c_status, True))
                    else:
                        rejected["pool_unavailable"] += 1
                    continue
                if ps == "soft_low_quota":
                    pct_v = float(c_status["remaining_pct"] or 0.0)
                    soft_cands.append(((2, -pct_v, cand_mk), cand_mk, c_status, False))
                    continue
                if ps == "ok":
                    pct_v = float(c_status["remaining_pct"] or 0.0)
                    healthy_cands.append(((0, -pct_v, cand_mk), cand_mk, c_status, False))
                else:
                    healthy_cands.append(((1, -50.0, cand_mk), cand_mk, c_status, False))

        # Deterministic selection order.
        winner: tuple[str, dict[str, Any], bool] | None = None
        for bucket in (healthy_cands, soft_cands, half_open_cands):
            bucket.sort(key=lambda item: item[0])
            for _key, cand_mk, c_status, is_ho in bucket:
                if is_ho and not dry_run:
                    if not try_claim_half_open_tx(conn, c_status["pool_key"], ts, probe_member_key=cand_mk):
                        rejected["pool_unavailable"] += 1
                        continue
                    half_open_probes.append((c_status["pool_key"], cand_mk))
                winner = (cand_mk, c_status, is_ho)
                break
            if winner is not None:
                break

        if winner is None:
            if dry_run:
                return {
                    "ok": True,
                    "would_reroute": False,
                    "code": QUOTA_EXHAUSTED_NO_PEER,
                    "requested_target": req_target,
                    "reason": t_status["reason"],
                    "target_status": {
                        "pool_state": t_status["pool_state"],
                        "remaining_pct": t_status["remaining_pct"],
                        "reset_in_s": t_status["reset_in_s"],
                        "collect_status": t_status["collect_status"],
                    },
                    "candidates_rejected": rejected,
                }
            from .room_bus import RoomError
            raise RoomError(
                QUOTA_EXHAUSTED_NO_PEER,
                "目标实例额度已耗尽/不可用，且本房间无满足矩阵许可的同类型其他额度池成员可接手。",
                details={
                    "target_member_key": req_target,
                    "target_status": {
                        "pool_state": t_status["pool_state"],
                        "remaining_pct": t_status["remaining_pct"],
                        "reset_in_s": t_status["reset_in_s"],
                        "collect_status": t_status["collect_status"],
                    },
                    "candidates_rejected": rejected,
                    "suggestions": [
                        "等待额度重置倒计时结束后重试",
                        "邀请同类型（同 kind）的另一账号实例加入本房间并开启矩阵 delegate 权限",
                        "由本机用户在桌面手动选择允许跨类型代执行",
                    ],
                },
                status_code=409,
            )

        win_mk, win_st, is_ho = winner
        if is_ho:
            half_open_used = True
        any_rerouted = True
        if win_mk not in seen_eff:
            seen_eff.add(win_mk)
            effective.append(win_mk)
        mappings.append({
            "rerouted": True,
            "requested_target": req_target,
            "delivered_target": win_mk,
            "requested_pool_short": req_pool[-8:] if req_pool else "",
            "delivered_pool_short": win_st["pool_key"][-8:] if win_st["pool_key"] else "",
            "reason": t_status["reason"],
            "policy": reroute_policy,
            "half_open_probe": is_ho,
            "rerouted_at": ts,
        })

    if dry_run:
        if any_rerouted:
            first = mappings[0]
            return {
                "ok": True,
                "would_reroute": True,
                "reason": first["reason"],
                "candidate_member_key": first["delivered_target"],
                "candidate_pool_short": first["delivered_pool_short"],
                "requested_target": first["requested_target"],
                "half_open_probe": half_open_used,
            }
        return {
            "ok": True,
            "would_reroute": False,
            "reason": "target_healthy",
            "candidate_member_key": target_member_keys[0],
            "requested_target": target_member_keys[0],
        }

    route_meta = None
    if any_rerouted:
        route_meta = dict(mappings[0])
        if len(mappings) > 1:
            route_meta["mappings"] = mappings
    return {
        "effective_targets": effective,
        "rerouted": any_rerouted,
        "route_meta": route_meta,
        "half_open_probe": half_open_used,
        "half_open_probes": half_open_probes,
        "delivery_hint": None,
    }


def explain_route(
    conn: sqlite3.Connection,
    *,
    bus: Any,
    sender_member_key: str,
    sender_node_fp: str,
    room_id: str,
    target_member_key: str,
    msg_type: str = "delegate",
    now: float | None = None,
) -> dict[str, Any]:
    """Dry-run explanation for ``agent_quota(action='explain_route')`` (zero DB writes)."""
    return select_route(
        conn,
        bus=bus,
        sender_member_key=sender_member_key,
        sender_node_fp=sender_node_fp,
        is_local_user=False,
        room_id=room_id,
        target_member_keys=[target_member_key],
        msg_type=msg_type,
        reroute_policy="same_kind_other_pool",
        now=now,
        dry_run=True,
    )


def build_spawn_env_overrides(
    conn: sqlite3.Connection,
    member_key: str,
    adapter: str,
    *,
    allow_ag_home_redirect: bool | None = None,
) -> tuple[dict[str, str] | None, dict[str, Any] | None]:
    """Map an instance's resolved home dir to allowlisted spawn HOME env vars.

    Returns ``(overrides_dict, error_payload)``. AG cross-HOME spawn defaults to OFF.
    """
    if not member_key:
        return None, None
    if not _has_quota_tables(conn):
        return None, None
    row = conn.execute(
        "SELECT kind, home_path_resolved FROM instance_quota WHERE member_key=?",
        (member_key,),
    ).fetchone()
    if row is None or not row["home_path_resolved"]:
        return None, None
    home = str(row["home_path_resolved"])
    clean_adapter = (adapter or "").strip().lower()
    if clean_adapter in ("agy", "antigravity"):
        if allow_ag_home_redirect is None:
            allow_ag_home_redirect = bool(get_setting(conn, "ag_home_redirect_spawn_enabled", False))
        if not allow_ag_home_redirect:
            return None, {
                "ok": False,
                "code": AG_HOME_REDIRECT_DISABLED,
                "error_code": AG_HOME_REDIRECT_DISABLED,
                "message": "AG 跨 profile HOME 自动派活默认关闭（需真机联调验证与显式开启）；你仍可把消息发给该实例的房间收件箱由其自身会话执行。",
            }
        if os.path.isabs(home) and os.path.isdir(home):
            return {"USERPROFILE": home, "OCU_AG_HOME_REDIRECT": "1"}, None
        return None, None

    env_key = _ADAPTER_TO_ENV.get(clean_adapter)
    if env_key and os.path.isabs(home) and os.path.isdir(home):
        return {env_key: home}, None
    return None, None


_ADAPTER_TO_KIND = {
    "codex": "codex",
    "claude": "claude-code",
    "claude-code": "claude-code",
    "agy": "antigravity",
    "antigravity": "antigravity",
    "opencode": "opencode",
}


def select_spawn_target(
    conn: sqlite3.Connection,
    target_member_key: str,
    adapter: str,
    *,
    reroute_policy: str = "none",
    now: float | None = None,
    allow_ag_home_redirect: bool | None = None,
) -> tuple[dict[str, str] | None, dict[str, Any] | None, dict[str, Any] | None]:
    """Perform honest quota-aware selection for ``hub_dispatch(action='spawn')`` (I11).

    Returns ``(env_overrides, error_payload, route_info)``.
    Never silently falls back to default HOME when an explicit target cannot be resolved
    or when ``reroute_policy='same_kind_other_pool'`` finds no eligible healthy peer.
    """
    ts = float(now if now is not None else time.time())
    clean_target = str(target_member_key or "").strip()
    clean_adapter = (adapter or "").strip().lower()
    expected_kind = _ADAPTER_TO_KIND.get(clean_adapter, clean_adapter)

    if not _has_quota_tables(conn):
        if clean_target:
            return None, {
                "ok": False,
                "code": "TARGET_INSTANCE_HOME_UNRESOLVED",
                "error_code": "TARGET_INSTANCE_HOME_UNRESOLVED",
                "message": "额度实例表尚未初始化，无法解析目标实例 HOME 目录。",
            }, None
        if reroute_policy == "same_kind_other_pool":
            return None, {
                "ok": False,
                "code": QUOTA_EXHAUSTED_NO_PEER,
                "error_code": QUOTA_EXHAUSTED_NO_PEER,
                "message": "当前无已登记的同类可用额度池实例可供改派。",
            }, None
        return None, None, None

    soft_thr = float(get_setting(conn, "soft_reroute_threshold_pct", DEFAULT_SOFT_REROUTE_THRESHOLD_PCT))
    chosen_mk = clean_target
    route_info: dict[str, Any] | None = None

    if reroute_policy == "same_kind_other_pool":
        need_reroute = not clean_target
        req_pool = ""
        req_reason = "no_target_specified"
        if clean_target:
            t_st = _target_quota_status(conn, clean_target, ts, soft_thr)
            if t_st["pool_key"]:
                recompute_pool_exhaustion_tx(conn, t_st["pool_key"], now=ts, passive_refresh=True)
            if not t_st["has_record"]:
                return None, {
                    "ok": False,
                    "code": "TARGET_INSTANCE_HOME_UNRESOLVED",
                    "error_code": "TARGET_INSTANCE_HOME_UNRESOLVED",
                    "message": f"未在额度实例表中找到目标实例: {clean_target}",
                }, None
            need_reroute = bool(t_st["should_reroute"])
            req_pool = str(t_st["pool_key"] or "")
            req_reason = str(t_st["reason"] or "")

        if need_reroute:
            rows = conn.execute(
                "SELECT member_key, kind, pool_key, home_path_resolved, collect_status, allow_dispatch_spawn "
                "FROM instance_quota WHERE allow_dispatch_spawn = 1 ORDER BY member_key ASC"
            ).fetchall()
            cands: list[tuple[tuple[int, float, str], str, str]] = []
            for r in rows:
                mk = str(r["member_key"])
                if clean_target and mk == clean_target:
                    continue
                if str(r["kind"] or "").lower() != expected_kind:
                    continue
                if str(r["collect_status"] or "") in ("not_logged_in", "unsupported"):
                    continue
                home = str(r["home_path_resolved"] or "")
                if not home or not os.path.isabs(home) or not os.path.isdir(home):
                    continue
                pk = str(r["pool_key"] or "")
                if req_pool and pk == req_pool:
                    continue
                c_st = _target_quota_status(conn, mk, ts, soft_thr)
                ps = c_st["pool_state"]
                if ps in ("manual_disabled", "exhausted", "circuit_open"):
                    continue
                if ps == "ok":
                    score = (0, -float(c_st["remaining_pct"] or 0.0), mk)
                elif ps == "soft_low_quota":
                    score = (2, -float(c_st["remaining_pct"] or 0.0), mk)
                else:
                    score = (1, -50.0, mk)
                cands.append((score, mk, pk))
            cands.sort(key=lambda item: item[0])
            if not cands:
                return None, {
                    "ok": False,
                    "code": QUOTA_EXHAUSTED_NO_PEER,
                    "error_code": QUOTA_EXHAUSTED_NO_PEER,
                    "message": "目标实例额度不可用，且无 allow_dispatch_spawn=1 的同类异池实例可接手。",
                    "requested_target": clean_target,
                    "reason": req_reason,
                }, None
            _, chosen_mk, chosen_pk = cands[0]
            route_info = {
                "rerouted": True,
                "requested_target": clean_target,
                "delivered_target": chosen_mk,
                "requested_pool_short": req_pool[-8:] if req_pool else "",
                "delivered_pool_short": chosen_pk[-8:] if chosen_pk else "",
                "reason": req_reason,
                "policy": reroute_policy,
            }

    if not chosen_mk:
        return None, None, route_info

    env_ov, env_err = build_spawn_env_overrides(
        conn, chosen_mk, adapter, allow_ag_home_redirect=allow_ag_home_redirect
    )
    if env_err is not None:
        return None, env_err, None
    if not env_ov:
        return None, {
            "ok": False,
            "code": "TARGET_INSTANCE_HOME_UNRESOLVED",
            "error_code": "TARGET_INSTANCE_HOME_UNRESOLVED",
            "message": f"目标实例 {chosen_mk} 缺少已解析且存在的本机 HOME 目录，拒绝回退至默认目录启动。",
        }, None
    return env_ov, None, route_info
