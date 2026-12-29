"""P2-A long-poll wakeup hub, presence-aware wait loop and capacity control.

Correctness always comes from ``RoomBus.sync`` and SQLite cursors.  In-process
notifications and the cross-process ``room_wake_state.epoch`` poller are wake
hints only: an awakened waiter re-checks DB state before returning any message.
"""
from __future__ import annotations

import asyncio
import inspect
import sqlite3
import threading
import time
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .room_bus import (
    EMERGENCY_STOPPED,
    RATE_LIMITED,
    REMOTE_INTEROP_DISABLED,
    ROOM_NOT_FOUND,
    ROOM_RATE_LIMITED,
    TOOL_RATE_LIMITED,
    Identity,
    RoomBus,
    RoomError,
    sanitize_for_remote,
)

_TRANSIENT_RATE_CODES = frozenset({RATE_LIMITED, TOOL_RATE_LIMITED, ROOM_RATE_LIMITED})

REMOTE_MAX_WAIT_S = 10.0
LOCAL_MAX_WAIT_S = 30.0
DEFAULT_MAX_WAITS = 16
DEFAULT_MAX_PER_MEMBER = 2
SLICE_SCHEDULE_S = (0.05, 0.1, 0.1, 0.15, 0.2, 0.25)
PRESENCE_REFRESH_S = 5.0
SAFETY_SYNC_INTERVAL_S = 1.0


@dataclass
class _Waiter:
    token: str
    member_key: str
    room_id: str | None
    event: threading.Event = field(default_factory=threading.Event)
    event_lock: threading.Lock = field(default_factory=threading.Lock)
    superseded: threading.Event = field(default_factory=threading.Event)
    close_reason: str | None = None
    started_mono: float = field(default_factory=time.monotonic)
    signal_seq: int = 0


def _set_waiter_event(w: _Waiter) -> None:
    with w.event_lock:
        w.signal_seq += 1
        w.event.set()


def _consume_waiter_event(w: _Waiter) -> bool:
    with w.event_lock:
        was_set = w.event.is_set()
        w.event.clear()
        return was_set


def compute_presence(row: sqlite3.Row | dict | None, now: float) -> str:
    """Pure DB-field-driven presence state, identical across processes."""
    return RoomBus._effective_presence(row, now)


class RoomWakeHub:
    """Per-process wakeup hub attached to one ``RoomBus`` instance.

    - Same-process commits call ``notify_local`` post-commit and set matching
      waiter ``threading.Event`` instances immediately.
    - One lazy daemon poller checks ``room_wake_state.epoch`` every <=0.25s for
      cross-process commits.
    - ``close()`` wakes every waiter and releases all bookkeeping entries so
      Windows temporary SQLite directories can be removed without WinError 32.
    """

    def __init__(
        self,
        bus: RoomBus | None = None,
        *,
        db_path: str | Path | None = None,
        max_waits: int = DEFAULT_MAX_WAITS,
        max_per_member: int = DEFAULT_MAX_PER_MEMBER,
        poll_interval_s: float = 0.2,
        l2_enabled: bool = False,
        l3_enabled: bool = False,
    ) -> None:
        self.bus = bus
        self.db_path = Path(db_path or bus.db_path).resolve() if (db_path is not None or bus is not None) else None
        self.max_waits = max(1, int(max_waits))
        self.max_per_member = max(1, int(max_per_member))
        self.poll_interval_s = max(0.05, min(0.25, float(poll_interval_s)))
        self.l2_enabled = bool(l2_enabled)
        # L3 stdin injection is intentionally configuration-only in P2 (never implemented).
        self.l3_enabled = False
        self._l3_config_reserved = bool(l3_enabled)
        self.l3_enabled_config = bool(l3_enabled)

        self._cond = threading.Condition()
        self._notify_generation = 0
        self._lock = threading.RLock()
        self._waiters: dict[str, _Waiter] = {}
        self._by_member: dict[str, list[str]] = {}
        self._closed = False
        self._close_reason = "timeout"
        self._stop_event = threading.Event()
        self._poller_thread: threading.Thread | None = None
        self._poller_epoch: int | None = None
        self._poller_room_epochs: dict[str, int] = {}
        self._push_subscribers: dict[str, Any] = {}

        if bus is not None and getattr(bus, "_wake_hub", None) is None:
            bus._wake_hub = self
        if bus is not None:
            bus.add_wake_listener(self.notify_local, self.close)

    # ------------------------------------------------------------------
    # Lifecycle and notifications
    # ------------------------------------------------------------------
    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def active_count(self) -> int:
        with self._lock:
            return sum(1 for w in self._waiters.values() if not w.superseded.is_set())

    def _read_epoch(self, conn: sqlite3.Connection | None = None) -> int | None:
        try:
            if conn is not None:
                row = conn.execute("SELECT epoch FROM room_wake_state WHERE id=1").fetchone()
                return int(row[0]) if row is not None else 0
            if self.db_path is None:
                return None
            fresh = sqlite3.connect(str(self.db_path), timeout=1.0)
            try:
                fresh.execute("PRAGMA query_only = ON")
                row = fresh.execute("SELECT epoch FROM room_wake_state WHERE id=1").fetchone()
                return int(row[0]) if row is not None else 0
            finally:
                fresh.close()
        except Exception:
            return None

    def _read_room_epochs(self) -> dict[str, int] | None:
        """Read per-room wake generations (None if table unreadable)."""
        try:
            if self.db_path is None:
                return None
            fresh = sqlite3.connect(str(self.db_path), timeout=1.0)
            try:
                fresh.execute("PRAGMA query_only = ON")
                rows = fresh.execute("SELECT room_id, epoch FROM room_wake_rooms").fetchall()
                return {str(r[0]): int(r[1]) for r in rows}
            finally:
                fresh.close()
        except Exception:
            return None

    def ensure_poller(self) -> None:
        with self._lock:
            if self._closed or self.db_path is None:
                return
            if self._poller_thread is not None and self._poller_thread.is_alive():
                return
            self._poller_epoch = self._read_epoch()
            init_rooms = self._read_room_epochs()
            self._poller_room_epochs = init_rooms if init_rooms is not None else {}
            th = threading.Thread(target=self._poller_loop, name="ocu-roomwake-poller", daemon=True)
            self._poller_thread = th
            th.start()

    def _poller_loop(self) -> None:
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=1.0)
            conn.execute("PRAGMA busy_timeout = 1000")
            conn.execute("PRAGMA query_only = ON")
            while not self._stop_event.wait(self.poll_interval_s):
                if self._closed:
                    break
                try:
                    row = conn.execute("SELECT epoch FROM room_wake_state WHERE id=1").fetchone()
                    epoch = int(row[0]) if row is not None else 0
                    prev = self._poller_epoch
                    self._poller_epoch = epoch
                    if prev is not None and epoch != prev:
                        room_epochs = self._read_room_epochs()
                        if room_epochs is None:
                            # Fallback when per-room table is unavailable.
                            self.notify_local(None, True)
                            continue
                        old_map = self._poller_room_epochs or {}
                        changed = {rid for rid, ep in room_epochs.items() if old_map.get(rid) != ep}
                        self._poller_room_epochs = room_epochs
                        # Never blast unrelated rooms: "" sentinel (emergency/matrix global) wakes all;
                        # otherwise only wake waiters of rooms that actually changed.
                        if "" in changed:
                            self.notify_local(None, True)
                        elif changed:
                            self.notify_local(set(changed), False)
                except sqlite3.Error:
                    # Never hold the poller on a busy DB; recreate connection on next tick if needed.
                    continue
                except Exception:
                    continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def notify_local(self, room_ids: Any = None, all_rooms: bool = False) -> None:
        """Post-commit or cross-process wake signal (never carries message bodies)."""
        if isinstance(room_ids, str):
            rooms = {room_ids} if room_ids else set()
        elif room_ids is None:
            rooms = set()
            all_rooms = True
        else:
            try:
                rooms = {str(r) for r in room_ids if r}
            except TypeError:
                rooms = set()
        with self._cond:
            self._notify_generation += 1
            self._cond.notify_all()
        with self._lock:
            targets = [
                w for w in self._waiters.values()
                if not w.superseded.is_set()
                and (all_rooms or w.room_id is None or w.room_id in rooms)
            ]
        for w in targets:
            _set_waiter_event(w)

    def wait_change(self, since_generation: int, timeout_s: float) -> int:
        """Condition-based helper for tests / non-async integrations."""
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        with self._cond:
            while self._notify_generation == since_generation and not self._closed:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(min(remaining, 0.25))
            return self._notify_generation

    def close(self, reason: str = "timeout") -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._close_reason = reason if reason in ("timeout", "emergency_stop") else "timeout"
            waiters = list(self._waiters.values())
            self._waiters.clear()
            self._by_member.clear()
            self._push_subscribers.clear()
            for w in waiters:
                w.close_reason = self._close_reason
        self._stop_event.set()
        with self._cond:
            self._cond.notify_all()
        for w in waiters:
            _set_waiter_event(w)
        th = self._poller_thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.0)
        if self.bus is not None:
            self.bus.remove_wake_listener(self.notify_local)

    # ------------------------------------------------------------------
    # Slot registration / release
    # ------------------------------------------------------------------
    def _register_waiter(self, member_key: str, room_id: str | None) -> tuple[_Waiter | None, dict[str, Any] | None]:
        with self._lock:
            if self._closed:
                return None, {"reason": self._close_reason}
            by_member = self._by_member.setdefault(member_key, [])
            # Keep only live tokens for this member.
            by_member[:] = [t for t in by_member if t in self._waiters and not self._waiters[t].superseded.is_set()]
            while len(by_member) >= self.max_per_member:
                victim_token = by_member.pop(0)
                victim = self._waiters.get(victim_token)
                if victim is not None:
                    victim.superseded.set()
                    _set_waiter_event(victim)
            active_global = sum(1 for w in self._waiters.values() if not w.superseded.is_set())
            if active_global >= self.max_waits:
                if not by_member:
                    self._by_member.pop(member_key, None)
                return None, {"reason": "capacity_full", "retry_after_ms": 1000}
            token = secrets.token_hex(8)
            w = _Waiter(token=token, member_key=member_key, room_id=room_id)
            self._waiters[token] = w
            by_member.append(token)
            return w, None

    def _release_waiter(self, w: _Waiter) -> None:
        with self._lock:
            self._waiters.pop(w.token, None)
            lst = self._by_member.get(w.member_key)
            if lst is not None and w.token in lst:
                lst[:] = [t for t in lst if t != w.token]
            if lst is not None and not lst:
                self._by_member.pop(w.member_key, None)
            # Also drop any stale superseded bookkeeping rows.
            for mk in list(self._by_member.keys()):
                toks = [t for t in self._by_member[mk] if t in self._waiters and not self._waiters[t].superseded.is_set()]
                if toks:
                    self._by_member[mk] = toks
                else:
                    self._by_member.pop(mk, None)

    # ------------------------------------------------------------------
    # L2 optional protocol notification (best-effort, default off)
    # ------------------------------------------------------------------
    def _send_l2_signal(self, session: Any, member_key: str, messages: list[dict[str, Any]]) -> None:
        if not self.l2_enabled or session is None or not messages:
            return
        fn = getattr(session, "send_log_message", None)
        if not callable(fn):
            return
        m0 = messages[0]
        payload = {"type": "room_wake", "room_id": m0.get("room_id"), "seq": m0.get("seq")}
        try:
            ret = fn(level="info", data=payload, logger="ocu.room")
            if inspect.isawaitable(ret):
                asyncio.run(ret)
        except BaseException:
            # L2 is purely advisory; never affect room_send / agent_wait correctness.
            pass
        _ = member_key

    def _set_push_subscription(self, member_key: str, ident: Identity, enabled: bool) -> None:
        if not self.l2_enabled or self.bus is None:
            return
        try:
            with self.bus._tx() as conn:
                conn.execute(
                    "INSERT INTO room_presence (member_key, push_subscribed, last_seen_at, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(member_key) DO UPDATE SET push_subscribed=excluded.push_subscribed, updated_at=excluded.updated_at",
                    (member_key, 1 if enabled else 0, self.bus._now(), self.bus._now()),
                )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Blocking and async entrypoints
    # ------------------------------------------------------------------
    def wait(self, **kwargs: Any) -> dict[str, Any]:
        if self.bus is None:
            raise ValueError("RoomWakeHub.wait requires a RoomBus")
        return agent_wait(self.bus, hub=self, **kwargs)

    async def wait_async(self, **kwargs: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self.wait, **kwargs)


_HUB_GET_LOCK = threading.Lock()


def get_room_wake_hub(bus: RoomBus) -> RoomWakeHub:
    with _HUB_GET_LOCK:
        hub = getattr(bus, "_wake_hub", None)
        if hub is None or (hub.closed and not getattr(bus, "_closed", False)):
            hub = RoomWakeHub(bus)
            bus._wake_hub = hub
        return hub


def _removal_reason(conn: sqlite3.Connection, room_id: str, member_key: str, alias: str = "") -> str:
    rm = conn.execute(
        "SELECT alias, left_at FROM room_members WHERE room_id=? AND member_key=?",
        (room_id, member_key),
    ).fetchone()
    al = alias or (rm["alias"] if rm is not None and rm["alias"] else "")
    left_at = float(rm["left_at"] or 0.0) if rm is not None and rm["left_at"] is not None else 0.0
    rows = conn.execute(
        "SELECT text, created_at FROM room_messages WHERE room_id=? AND msg_type='system' "
        "AND (text LIKE '%被移出了房间%' OR text LIKE '%退出了房间%') ORDER BY seq DESC LIMIT 40",
        (room_id,),
    ).fetchall()
    for prefer_alias in (True, False):
        for r in rows:
            txt = r["text"] or ""
            if prefer_alias and al and not txt.startswith(al + " "):
                continue
            if left_at and float(r["created_at"] or 0.0) < left_at - 10.0 and prefer_alias:
                continue
            if "被移出了房间" in txt:
                return "removed_from_room"
            if "退出了房间" in txt:
                return "left_room"
    return "removed_from_room"


def _resolve_wait_identity(bus: RoomBus, caller: Any, kw: dict[str, Any]) -> Identity:
    with bus._tx(write=False) as conn:
        return bus._resolve_caller(
            conn,
            caller,
            member_key=kw.get("member_key"),
            node_fp=kw.get("node_fp"),
            ingress_scope=kw.get("ingress_scope"),
            auth_scope_summary=kw.get("auth_scope_summary") or kw.get("scope_summary"),
            oauth_client_id=kw.get("oauth_client_id"),
            transport_kind=str(kw.get("transport_kind") or ""),
            record_binding=False,
        )


def _room_removal_for_many(conn: sqlite3.Connection, room_ids: set[str], member_key: str, alias: str) -> str:
    best_seq = -1
    best_reason = "removed_from_room"
    if not room_ids:
        return best_reason
    ph = ",".join("?" for _ in room_ids)
    rows = conn.execute(
        f"SELECT seq, text FROM room_messages WHERE room_id IN ({ph}) AND msg_type='system' "
        "AND (text LIKE '%被移出了房间%' OR text LIKE '%退出了房间%') ORDER BY seq DESC LIMIT 60",
        tuple(sorted(room_ids)),
    ).fetchall()
    for prefer_alias in (True, False):
        for r in rows:
            txt = r["text"] or ""
            if prefer_alias and alias and not txt.startswith(alias + " "):
                continue
            reason = "removed_from_room" if "被移出了房间" in txt else "left_room"
            seq = int(r["seq"])
            if seq > best_seq:
                best_seq = seq
                best_reason = reason
        if best_seq >= 0:
            return best_reason
    _ = member_key
    return best_reason


def agent_wait(
    bus: RoomBus,
    *,
    hub: RoomWakeHub | None = None,
    caller: Any = None,
    member_key: str | None = None,
    node_fp: str | None = None,
    room_id: str | None = None,
    wait_s: float = 25.0,
    acks: list | dict | None = None,
    report_status: str | None = None,
    subscribe_push: bool = False,
    client_id: str | None = None,
    session: Any = None,
    ingress_scope: str | None = None,
    auth_scope_summary: str | None = None,
    scope_summary: str | None = None,
    oauth_client_id: str | None = None,
    transport_kind: str = "",
    limit: int = 50,
) -> dict[str, Any]:
    """Synchronous L1 long-poll core; call via ``asyncio.to_thread`` from async tools.

    Never auto-acks returned messages.  Every exit path releases slot counters
    and ``_by_member`` lists in ``finally``.
    """
    hub = hub or get_room_wake_hub(bus)
    start_mono = time.monotonic()
    try:
        requested_wait = float(wait_s)
    except (TypeError, ValueError):
        requested_wait = 25.0
    if report_status not in (None, "idle", "busy"):
        report_status = None

    kw = {
        "member_key": member_key,
        "node_fp": node_fp,
        "ingress_scope": ingress_scope,
        "auth_scope_summary": auth_scope_summary or scope_summary,
        "oauth_client_id": oauth_client_id,
        "transport_kind": transport_kind,
    }
    ident = _resolve_wait_identity(bus, caller, kw)
    me = ident.member_key
    is_remote = ident.member_kind == "remote" or (ident.ingress_scope == "remote" and ident.member_kind != "instance") or ingress_scope == "remote"
    max_wait = REMOTE_MAX_WAIT_S if is_remote else LOCAL_MAX_WAIT_S
    clamped_wait = min(max(requested_wait, 0.0), max_wait)
    wait_clamped = abs(clamped_wait - requested_wait) > 1e-9

    sync_kw = {
        "room_id": room_id,
        "limit": max(1, min(200, int(limit or 50))),
        "include_context": False,
        "report_status": None,
        "via_wait": True,
        "member_key": member_key,
        "node_fp": node_fp or ident.node_fp or None,
        "ingress_scope": ingress_scope or ident.ingress_scope or ("remote" if is_remote else "local"),
        "auth_scope_summary": auth_scope_summary or scope_summary or ident.auth_scope_summary,
        "oauth_client_id": oauth_client_id or ident.oauth_client_id or None,
        "transport_kind": transport_kind or ident.transport_kind,
    }

    def _do_sync(with_acks: Any = None, initial: bool = False) -> dict[str, Any]:
        call_kw = dict(sync_kw)
        for drop_key in ("room_id", "report_status", "include_context", "via_wait"):
            call_kw.pop(drop_key, None)
        if caller is not None:
            call_kw.pop("member_key", None)
        return bus.sync(
            caller,
            **call_kw,
            room_id=room_id,
            acks=(with_acks if initial else None),
            report_status=(report_status if initial else None),
            include_context=False,
            via_wait=True,
            client_id=client_id,
        )

    def _base_envelope(reason: str, last: dict[str, Any] | None = None, *, allow_messages: bool = False, error_extra: dict[str, Any] | None = None) -> dict[str, Any]:
        last = last or {}
        msgs = list(last.get("messages") or []) if allow_messages else []
        invites = list(last.get("pending_invites") or last.get("my_invites") or []) if reason not in ("emergency_stop", "removed_from_room", "left_room") else []
        try:
            server_time = bus._now()
        except Exception:
            server_time = time.time()
        out: dict[str, Any] = {
            "ok": True,
            "reason": reason,
            "messages": msgs,
            "pending_invites": invites,
            "next_cursor": int(last.get("next_cursor") or 0),
            "has_more": bool(last.get("has_more", False)),
            "server_time": server_time,
            "wait_ms_actual": max(0, int(round((time.monotonic() - start_mono) * 1000.0))),
            "wait_clamped": bool(wait_clamped),
        }
        if "self" in last:
            out["self"] = last["self"]
        if is_remote:
            out = sanitize_for_remote(out)
        if error_extra:
            out.update(error_extra)
        return out

    def _room_error_result(exc: RoomError) -> dict[str, Any]:
        if exc.code == EMERGENCY_STOPPED:
            return _base_envelope("emergency_stop")
        if exc.code == ROOM_NOT_FOUND:
            reason = "removed_from_room"
            try:
                conn = bus.connection()
                reason = _removal_reason(conn, room_id or "", me, ident.alias)
            except Exception:
                pass
            return _base_envelope(reason)
        if exc.code == REMOTE_INTEROP_DISABLED:
            payload = exc.to_mcp_dict()
            payload["wait_ms_actual"] = max(0, int(round((time.monotonic() - start_mono) * 1000.0)))
            if is_remote:
                payload = sanitize_for_remote(payload)
            return payload
        return exc.to_mcp_dict()

    def _tl_max_seq(conn: sqlite3.Connection) -> int:
        try:
            r = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM interop_timeline WHERE event_type='emergency_stop_break'").fetchone()
            return int(r[0] or 0) if r is not None else 0
        except Exception:
            return 0

    def _active_room_ids(conn: sqlite3.Connection) -> set[str]:
        rows = conn.execute(
            "SELECT m.room_id FROM room_members rm JOIN room_meta m ON m.room_id=rm.room_id "
            "WHERE rm.member_key=? AND rm.active=1 AND m.archived=0",
            (me,),
        ).fetchall()
        ids = {str(r["room_id"]) for r in rows}
        if is_remote and ids:
            ids = {
                r["room_id"] for r in conn.execute(
                    f"SELECT room_id FROM room_meta WHERE allow_remote_members=1 AND room_id IN ({','.join('?' for _ in ids)})",
                    tuple(sorted(ids)),
                ).fetchall()
            }
        return ids

    # Capture initial room set and timeline watermark before first sync.
    initial_room_ids: set[str] = set()
    start_tl_seq = 0
    try:
        c0 = bus.connection()
        initial_room_ids = _active_room_ids(c0)
        start_tl_seq = _tl_max_seq(c0)
    except Exception:
        pass

    try:
        try:
            epoch_before_initial = hub._read_epoch(bus.connection())
            last = _do_sync(acks, initial=True)
        except RoomError as exc:
            return _room_error_result(exc)
        if last.get("messages"):
            hub._send_l2_signal(session, me, last["messages"])
            return _base_envelope("message", last, allow_messages=True)
        if last.get("pending_invites"):
            return _base_envelope("invited", last, allow_messages=False)

        # Non-blocking timeout still checks paused state below before returning timeout.
        if room_id:
            try:
                c = bus.connection()
                mr = c.execute("SELECT paused FROM room_meta WHERE room_id=?", (room_id,)).fetchone()
                if mr is not None and mr["paused"]:
                    return _base_envelope("room_paused", last)
            except Exception:
                pass

        hub.ensure_poller()
        w, reg_err = hub._register_waiter(me, room_id)
        if w is None:
            if reg_err and reg_err.get("reason") == "capacity_full":
                return _base_envelope("capacity_full", last, error_extra={"retry_after_ms": 1000})
            reason = (reg_err or {}).get("reason", "timeout")
            return _base_envelope(reason, last)

        # I01: capture baseline signal_seq right at registration so notifications arriving
        # between catch-up sync and event clearing are never swallowed as stale.
        with w.event_lock:
            seen_seq = w.signal_seq

        subscribed_l2 = bool(subscribe_push and hub.l2_enabled and session is not None)
        if subscribed_l2:
            hub._push_subscribers[me] = session
            hub._set_push_subscription(me, ident, True)

        try:
            last_sync_mono = time.monotonic()
            last_presence_mono = last_sync_mono
            last_epoch_checked = epoch_before_initial
            slice_idx = 0
            deadline_mono = start_mono + clamped_wait

            # Epoch may have advanced between initial sync and slot registration; verify once.
            epoch_now = hub._read_epoch(bus.connection())
            if epoch_before_initial is not None and epoch_now is not None and epoch_now != epoch_before_initial:
                with w.event_lock:
                    seq_at_catchup = w.signal_seq
                try:
                    last = _do_sync()
                except RoomError as exc:
                    if exc.code not in _TRANSIENT_RATE_CODES:
                        return _room_error_result(exc)
                last_sync_mono = time.monotonic()
                last_epoch_checked = epoch_now
                if last.get("messages"):
                    hub._send_l2_signal(session, me, last["messages"])
                    return _base_envelope("message", last, allow_messages=True)
                if last.get("pending_invites"):
                    return _base_envelope("invited", last, allow_messages=False)
                # Only advance/clear if no newer wake signal arrived during catch-up.
                with w.event_lock:
                    if w.signal_seq == seq_at_catchup:
                        w.event.clear()
                    seen_seq = seq_at_catchup
            else:
                # Only clear if no wake signal arrived since registration.
                with w.event_lock:
                    if w.signal_seq == seen_seq:
                        w.event.clear()

            while True:
                if w.superseded.is_set():
                    return _base_envelope("superseded", last)
                if w.close_reason:
                    return _base_envelope(w.close_reason, last)
                if hub.closed or getattr(bus, "_closed", False):
                    return _base_envelope("timeout", last)

                now_mono = time.monotonic()
                if now_mono >= deadline_mono and clamped_wait == 0.0:
                    return _base_envelope("timeout", last)

                # Check controls/membership/pause/emergency before returning any pulled batch.
                try:
                    conn = bus.connection()
                    if bus._stopped_by_controls() or bus._room_emergency_latched:
                        return _base_envelope("emergency_stop", last)
                    cs = conn.execute("SELECT emergency_stopped_at FROM room_control_state WHERE id=1").fetchone()
                    if cs is not None and cs["emergency_stopped_at"] is not None:
                        bus._room_emergency_latched = True
                        return _base_envelope("emergency_stop", last)
                    if _tl_max_seq(conn) > start_tl_seq:
                        bus._room_emergency_latched = True
                        return _base_envelope("emergency_stop", last)

                    if is_remote:
                        if not bus.is_remote_interop_enabled(conn):
                            err = RoomError(REMOTE_INTEROP_DISABLED, "远程互通开关已关闭。", status_code=403).to_mcp_dict()
                            err["wait_ms_actual"] = max(0, int(round((time.monotonic() - start_mono) * 1000.0)))
                            return sanitize_for_remote(err)

                    cur_rooms = _active_room_ids(conn)
                    if room_id:
                        mr = conn.execute("SELECT paused, archived, allow_remote_members FROM room_meta WHERE room_id=?", (room_id,)).fetchone()
                        if mr is None or room_id not in cur_rooms:
                            # Membership row may exist but remote room disabled.
                            active_rm = conn.execute(
                                "SELECT 1 FROM room_members WHERE room_id=? AND member_key=? AND active=1",
                                (room_id, me),
                            ).fetchone()
                            if is_remote and active_rm is not None and mr is not None and not mr["allow_remote_members"]:
                                err = RoomError(REMOTE_INTEROP_DISABLED, "房间远程成员准入已关闭。", status_code=403).to_mcp_dict()
                                return sanitize_for_remote(err)
                            reason = _removal_reason(conn, room_id, me, ident.alias)
                            return _base_envelope(reason, last)
                        if mr["paused"]:
                            return _base_envelope("room_paused", last)
                    else:
                        if initial_room_ids and not cur_rooms:
                            reason = _room_removal_for_many(conn, initial_room_ids, me, ident.alias)
                            return _base_envelope(reason, last)
                        if cur_rooms:
                            ph = ",".join("?" for _ in cur_rooms)
                            paused_cnt = int(conn.execute(
                                f"SELECT COUNT(*) FROM room_meta WHERE paused=1 AND room_id IN ({ph})",
                                tuple(sorted(cur_rooms)),
                            ).fetchone()[0])
                            if paused_cnt == len(cur_rooms):
                                return _base_envelope("room_paused", last)
                except sqlite3.Error:
                    if hub.closed or getattr(bus, "_closed", False):
                        return _base_envelope("timeout", last)
                except RoomError as exc:
                    return _room_error_result(exc)

                now_mono = time.monotonic()
                remaining = deadline_mono - now_mono
                if remaining <= 0:
                    # I01: final check before returning timeout in case a signal/epoch landed on the boundary.
                    with w.event_lock:
                        tail_sig = w.signal_seq != seen_seq
                    tail_epoch = False
                    try:
                        ep_end = hub._read_epoch(bus.connection())
                        tail_epoch = (last_epoch_checked is not None and ep_end is not None and ep_end != last_epoch_checked)
                    except Exception:
                        pass
                    if tail_sig or tail_epoch:
                        try:
                            last = _do_sync()
                        except RoomError as exc:
                            if exc.code not in _TRANSIENT_RATE_CODES:
                                return _room_error_result(exc)
                        if last.get("messages"):
                            hub._send_l2_signal(session, me, last["messages"])
                            return _base_envelope("message", last, allow_messages=True)
                        if last.get("pending_invites"):
                            return _base_envelope("invited", last, allow_messages=False)
                    return _base_envelope("timeout", last)

                slice_s = SLICE_SCHEDULE_S[slice_idx % len(SLICE_SCHEDULE_S)]
                slice_idx += 1
                slice_s = min(slice_s, remaining)
                w.event.wait(max(0.0, slice_s))

                if w.superseded.is_set():
                    return _base_envelope("superseded", last)
                if w.close_reason or hub.closed or getattr(bus, "_closed", False):
                    return _base_envelope(w.close_reason or "timeout", last)

                with w.event_lock:
                    cur_seq = w.signal_seq
                new_signal = cur_seq != seen_seq
                now_after = time.monotonic()
                # Targeted same-process post-commit and per-room poller notifications set w.event.
                # Never re-sync on unrelated rooms' global epoch bumps; keep a 1s safety-net sync.
                should_sync = bool(new_signal or (now_after - last_sync_mono >= SAFETY_SYNC_INTERVAL_S))

                if now_after - last_presence_mono >= PRESENCE_REFRESH_S:
                    try:
                        with bus._tx() as pconn:
                            bus._touch_presence(pconn, ident, bus._now(), None, force=True, via_wait=True)
                    except Exception:
                        if hub.closed or getattr(bus, "_closed", False):
                            return _base_envelope("timeout", last)
                    last_presence_mono = now_after

                if should_sync:
                    with w.event_lock:
                        seq_at_call = w.signal_seq
                    try:
                        last = _do_sync()
                    except RoomError as exc:
                        if exc.code in _TRANSIENT_RATE_CODES:
                            # Transient rate-limit inside long-poll loop: back off and keep waiting
                            # until deadline instead of returning an early ok=False error envelope.
                            last_sync_mono = time.monotonic()
                            continue
                        return _room_error_result(exc)
                    last_sync_mono = time.monotonic()
                    with w.event_lock:
                        if w.signal_seq == seq_at_call:
                            w.event.clear()
                        seen_seq = seq_at_call
                    if last.get("messages"):
                        hub._send_l2_signal(session, me, last["messages"])
                        return _base_envelope("message", last, allow_messages=True)
                    if last.get("pending_invites"):
                        return _base_envelope("invited", last, allow_messages=False)
        finally:
            if subscribed_l2:
                hub._push_subscribers.pop(me, None)
                hub._set_push_subscription(me, ident, False)
            hub._release_waiter(w)
            try:
                close_own_fn = getattr(bus, "_close_own_local_conn_if_closed", None)
                if callable(close_own_fn):
                    close_own_fn()
            except Exception:
                pass
    except RoomError as exc:
        return _room_error_result(exc)
    except (sqlite3.Error, RuntimeError) as exc:
        # Shutdown race: bus/hub closed between wake-up and a follow-up DB read.
        # Never leak raw "RoomBus is closed" / closed-SQLite exceptions to agent_wait callers.
        loc = locals()
        hub_obj = loc.get("hub")
        w_obj = loc.get("w")
        last_val = loc.get("last")
        if bool(getattr(hub_obj, "closed", True)) or getattr(bus, "_closed", False) or "closed" in str(exc).lower():
            reason = (w_obj.close_reason if w_obj is not None else None) or "timeout"
            return _base_envelope(reason, last_val if isinstance(last_val, dict) else {})
        raise
