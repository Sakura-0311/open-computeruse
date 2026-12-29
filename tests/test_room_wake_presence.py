"""P2-A long-poll wakeup, presence, capacity and kill-switch contracts."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.interop import fingerprint_from_credential_material
from open_computeruse.room_bus import (
    EMERGENCY_STOPPED,
    REMOTE_INTEROP_DISABLED,
    Identity,
    RoomBus,
    RoomError,
    close_all_room_buses,
)
from open_computeruse.room_wake import RoomWakeHub, agent_wait, compute_presence, get_room_wake_hub
from open_computeruse.server import create_app
from open_computeruse.state import LocalState

REPO = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _close_it(ctl: Controls | None) -> None:
    if ctl is None or getattr(ctl, "interop", None) is None:
        return
    try:
        it = ctl.interop
        with it._lock:
            if getattr(it, "_conn", None) is not None:
                it._conn.close()
                it._conn = None
    except Exception:
        pass


def _make_member(tag: str) -> tuple[str, str]:
    digest = __import__("hashlib").sha256(f"room-wake-test:{tag}".encode("utf-8")).hexdigest()
    fp = fingerprint_from_credential_material(f"bearer:{digest}")
    return f"cred:{fp}", fp


def _set_edge(bus: RoomBus, src_fp: str, dst_fp: str, level: str = "message") -> None:
    with bus._tx() as conn:
        conn.execute(
            "INSERT INTO interop_matrix (commander_fp, target_fp, level, risk_acknowledged, approved_at, approved_by) "
            "VALUES (?, ?, ?, 1, ?, 'test') "
            "ON CONFLICT(commander_fp, target_fp) DO UPDATE SET level=excluded.level, approved_at=excluded.approved_at",
            (src_fp, dst_fp, level, time.time()),
        )
        conn.execute("UPDATE interop_policy SET revision=COALESCE(revision,0)+1 WHERE id=1")


def _activate(bus: RoomBus, room_id: str, mk: str, fp: str) -> None:
    bus.manage(_local_user_actor=True, action="invite", room_id=room_id, member_ref=mk)
    with bus._tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO room_identity_bindings "
            "(node_fp, member_key, member_kind, transport_kind, ingress_scope, bound_at, last_seen_at) "
            "VALUES (?, ?, 'credential', 'http_streamable', 'local', ?, ?)",
            (fp, mk, time.time(), time.time()),
        )


def _drain(bus: RoomBus, mk: str, fp: str, rid: str, *, remote: bool = False, cid: str = "") -> dict:
    base_kw = dict(member_key=mk, node_fp=fp, room_id=rid, limit=200, include_context=False, via_wait=True)
    if remote:
        base_kw.update(ingress_scope="remote", oauth_client_id=cid or None)
    last_out: dict = {}
    for _ in range(8):
        last_out = bus.sync(**base_kw)
        seqs = [int(m["seq"]) for m in last_out["messages"]]
        if not seqs:
            return last_out
        up = max(seqs)
        bus.sync(member_key=mk, node_fp=fp, room_id=rid, acks=[{"room_id": rid, "up_to_seq": up}],
                 limit=10, include_context=False, ingress_scope=base_kw.get("ingress_scope", "local"),
                 oauth_client_id=base_kw.get("oauth_client_id"))
    return last_out


def _wait_until(pred, timeout_s: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


def _start_thread(fn):
    out: dict = {}
    done = threading.Event()

    def _runner():
        try:
            out["res"] = fn()
        except BaseException as exc:  # surfaced by caller assertion
            out["exc"] = exc
        finally:
            out["done_mono"] = time.monotonic()
            done.set()

    th = threading.Thread(target=_runner, daemon=True)
    th.start()
    return th, done, out


def _thread_stack(th: threading.Thread) -> list[str]:
    import traceback
    fr = sys._current_frames().get(th.ident)
    if fr is None:
        return ["<thread-exited>"]
    return [f"{Path(x.filename).name}:{x.lineno}:{x.name}" for x in traceback.extract_stack(fr)][-6:]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coordination.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc-bcast.json"))
    monkeypatch.setenv("GEMINI_MCP_TOOL_PROFILE", "gemini_v1_lean")
    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coordination.db")
    ctl.hotkey_registered = True
    with ctl.interop._tx():
        pass
    bus = RoomBus(ctl, state=state, db_path=ctl.interop.db_path, start_daemon=False)
    try:
        yield {"tmp": tmp_path, "state": state, "ctl": ctl, "bus": bus, "db": bus.db_path}
    finally:
        close_all_room_buses()
        bus.close()
        _close_it(ctl)


def _room_with_pair(bus: RoomBus, tag: str) -> tuple[str, tuple[str, str], tuple[str, str]]:
    rid = bus.http_create_room({"title": f"唤醒测试-{tag}", "grant_matrix_message": True})["room_id"]
    a = _make_member(f"{tag}-A")
    b = _make_member(f"{tag}-B")
    _activate(bus, rid, a[0], a[1])
    _activate(bus, rid, b[0], b[1])
    _set_edge(bus, a[1], b[1], "message")
    _set_edge(bus, b[1], a[1], "message")
    return rid, a, b


def test_wait_timeout_no_auto_ack_and_explicit_ack(env):
    bus: RoomBus = env["bus"]
    rid, (mk_s, fp_s), (mk_r, fp_r) = _room_with_pair(bus, "basic")
    _drain(bus, mk_r, fp_r, rid)

    t0 = time.monotonic()
    out0 = agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=0.25)
    dt = time.monotonic() - t0
    assert out0["ok"] is True and out0["reason"] == "timeout" and out0["messages"] == []
    assert 0.20 <= dt < 1.2 and isinstance(out0["wait_ms_actual"], int)
    assert out0["wait_clamped"] is False

    sent = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="unacked-must-return-twice")
    w1 = agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=2.0)
    assert w1["reason"] == "message" and [m["text"] for m in w1["messages"]] == ["unacked-must-return-twice"]
    with bus._tx() as conn:
        ack_after_delivery = int(conn.execute(
            "SELECT agent_acked_seq FROM room_members WHERE room_id=? AND member_key=?", (rid, mk_r)
        ).fetchone()[0])
    assert ack_after_delivery < int(sent["seq"]), "agent_wait auto-acked returned messages"

    # Re-poll without ack returns same unacknowledged message; explicit list ack drains it.
    w2 = agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=0)
    assert w2["reason"] == "message" and w2["messages"][0]["id"] == sent["message_id"]
    w3 = agent_wait(
        bus, member_key=mk_r, node_fp=fp_r, room_id=rid,
        acks=[{"room_id": rid, "up_to_seq": int(sent["seq"])}], wait_s=0,
    )
    assert w3["reason"] == "timeout" and w3["messages"] == []
    # Local clamp metadata (avoid 30s sleep by delivering immediately).
    th, done, box = _start_thread(lambda: agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=55.0))
    assert _wait_until(lambda: get_room_wake_hub(bus).active_count >= 1, 2.0)
    time.sleep(0.05)
    bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="wake-after-clamp-check")
    assert done.wait(2.0), "clamped local wait did not return on message"
    assert "exc" not in box, box.get("exc")
    assert box["res"]["reason"] == "message" and box["res"]["wait_clamped"] is True
    _ = th


def test_local_same_process_fast_wakeup_p95(env):
    bus: RoomBus = env["bus"]
    rid, (mk_s, fp_s), (mk_r, fp_r) = _room_with_pair(bus, "p95")
    _drain(bus, mk_r, fp_r, rid)
    hub = get_room_wake_hub(bus)

    # Warmup one full cycle (also verifies hub post-commit listener is registered once).
    th, done, box = _start_thread(lambda: agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=3.0))
    assert _wait_until(lambda: hub.active_count == 1, 2.0)
    bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="warmup")
    assert done.wait(2.0) and "exc" not in box and box["res"]["reason"] == "message"
    max_seq = max(int(m["seq"]) for m in box["res"]["messages"])
    bus.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, acks={rid: max_seq}, include_context=False)

    latencies_ms: list[float] = []
    for i in range(8):
        th, done, box = _start_thread(lambda i=i: agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=3.0))
        assert _wait_until(lambda: hub.active_count == 1, 2.0)
        time.sleep(0.03)
        t_commit0 = time.perf_counter()
        m = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text=f"local-p95-{i}")
        t_commit = time.perf_counter()
        assert done.wait(2.0), f"local waiter {i} did not wake"
        assert "exc" not in box and box["res"]["reason"] == "message"
        latencies_ms.append((box["done_mono"] - t_commit) * 1000.0)
        # End-to-end from send completion to caller callback is also checked generously.
        assert (box["done_mono"] - t_commit) < 0.5
        _ = t_commit0, m
        bus.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, acks={rid: int(box["res"]["next_cursor"])}, include_context=False)
        assert _wait_until(lambda: hub.active_count == 0, 1.0)

    ordered = sorted(latencies_ms)
    p95 = ordered[max(0, int(round(0.95 * len(ordered))) - 1)]
    assert p95 < 50.0, f"same-process commit->return P95 too high: p95={p95:.2f}ms all={ordered}"
    print(f"[P2A_METRIC] same_process_p95_ms={p95:.2f} samples_ms={[round(x, 2) for x in ordered]}")
    # Hub tracked no token-usage model call and all waiters exited cleanly.
    assert hub.active_count == 0 and not hub._by_member


def test_cross_process_wakeup_under_700ms(env):
    bus: RoomBus = env["bus"]
    rid, (mk_s, fp_s), (mk_r, fp_r) = _room_with_pair(bus, "xproc")
    _drain(bus, mk_r, fp_r, rid)
    tmp = env["tmp"]
    stamp = tmp / "child_committed_at.txt"
    script = tmp / "child_sender.py"
    script.write_text(
        "import pathlib, sys, time\n"
        "from open_computeruse.room_bus import RoomBus\n"
        "db, rid, mk, fp, stamp = sys.argv[1:6]\n"
        "time.sleep(0.25)\n"
        "b = RoomBus(db_path=db, start_daemon=False)\n"
        "orig_notify = b._notify_wake_post_commit\n"
        "stamped = [False]\n"
        "def _notify_and_stamp(room_ids, all_rooms=False):\n"
        "    orig_notify(room_ids, all_rooms)\n"
        "    if not stamped[0]:\n"
        "        stamped[0] = True\n"
        "        pathlib.Path(stamp).write_text(repr(time.time()), encoding='utf-8')\n"
        "b._notify_wake_post_commit = _notify_and_stamp\n"
        "try:\n"
        "    r = b.send(member_key=mk, node_fp=fp, room_id=rid, text='cross-process-wake-payload')\n"
        "    assert r.get('ok') is True and stamped[0]\n"
        "finally:\n"
        "    b.close()\n",
        encoding="utf-8",
    )
    envp = {k: v for k, v in os.environ.items() if not (k.startswith("GEMINI_MCP_") or k.startswith("OCU_"))}
    envp["PYTHONDONTWRITEBYTECODE"] = "1"
    envp["PYTHONPATH"] = str(REPO / "src") + (os.pathsep + envp["PYTHONPATH"] if envp.get("PYTHONPATH") else "")
    proc = subprocess.Popen([sys.executable, "-B", str(script), str(env["db"]), rid, mk_s, fp_s, str(stamp)], env=envp,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    t0 = time.monotonic()
    try:
        res = agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=10.0)
        done_wall = time.time()
        proc.wait(timeout=10.0)
        if proc.returncode != 0:
            so, se = proc.communicate()
            raise AssertionError(f"child sender failed rc={proc.returncode}: {so}\n{se}")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
    elapsed_total = time.monotonic() - t0
    assert res["reason"] == "message", res
    assert any(m["text"] == "cross-process-wake-payload" for m in res["messages"])
    assert stamp.is_file(), "child sender never wrote commit timestamp"
    commit_ts = float(stamp.read_text(encoding="utf-8").strip())
    commit_to_return_ms = (done_wall - commit_ts) * 1000.0
    assert -20.0 < commit_to_return_ms < 700.0, f"cross-process commit->return {commit_to_return_ms:.1f}ms (total {elapsed_total:.3f}s)"
    assert any(m["files"] == [] for m in res["messages"]), "message envelope files key missing"
    print(f"[P2A_METRIC] cross_process_commit_to_return_ms={commit_to_return_ms:.2f} elapsed_total_ms={elapsed_total*1000.0:.2f}")


def test_sync_paused_filter_and_wait_pause_leave_kick_and_nonmember(env):
    bus: RoomBus = env["bus"]
    rid, (mk_s, fp_s), (mk_r, fp_r) = _room_with_pair(bus, "pause")
    _drain(bus, mk_r, fp_r, rid)

    # Undelivered/unacked message before pause: paused room delivers no new batch and preserves ack cursor.
    sent = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="written-before-pause")
    bus.manage(_local_user_actor=True, action="settings", room_id=rid, settings={"paused": True})
    while_paused = bus.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, include_context=False)
    assert while_paused["messages"] == []
    wp_wait = agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=5.0)
    assert wp_wait["reason"] == "room_paused" and wp_wait["messages"] == [] and wp_wait["wait_ms_actual"] < 500
    bus.manage(_local_user_actor=True, action="settings", room_id=rid, settings={"paused": False})
    after_unpause = bus.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, include_context=False)
    assert any(m["id"] == sent["message_id"] for m in after_unpause["messages"]), "paused room lost unacked message"
    _drain(bus, mk_r, fp_r, rid)

    # Active wait interrupted by pause -> room_paused <=1s.
    th, done, box = _start_thread(lambda: agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=5.0))
    assert _wait_until(lambda: get_room_wake_hub(bus).active_count >= 1, 2.0)
    bus.manage(_local_user_actor=True, action="settings", room_id=rid, settings={"paused": True})
    assert done.wait(1.0) and "exc" not in box
    assert box["res"]["reason"] == "room_paused" and box["res"]["messages"] == []
    bus.manage(_local_user_actor=True, action="settings", room_id=rid, settings={"paused": False})

    # Leave in cross-room wait (room_id=None) -> left_room.
    th, done, box = _start_thread(lambda: agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=None, wait_s=5.0))
    assert _wait_until(lambda: get_room_wake_hub(bus).active_count >= 1, 2.0)
    time.sleep(0.05)
    bus.manage(member_key=mk_r, node_fp=fp_r, action="leave", room_id=rid)
    assert done.wait(1.0) and "exc" not in box
    assert box["res"]["reason"] == "left_room" and box["res"]["messages"] == []
    # Re-invite and rejoin for kick scenario.
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_r)
    _drain(bus, mk_r, fp_r, rid)

    # Kick in specified room -> removed_from_room, and subsequent nonblocking wait maps 404 to reason rather than raising.
    th, done, box = _start_thread(lambda: agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=5.0))
    assert _wait_until(lambda: get_room_wake_hub(bus).active_count >= 1, 2.0)
    time.sleep(0.05)
    bus.manage(_local_user_actor=True, action="kick", room_id=rid, member_ref=mk_r)
    assert done.wait(1.0) and "exc" not in box
    assert box["res"]["reason"] == "removed_from_room" and box["res"]["messages"] == []
    after_kick = agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=0.2)
    assert after_kick["ok"] is True and after_kick["reason"] == "removed_from_room"
    never_member = agent_wait(bus, member_key="cred:never-in-room", node_fp="fp_never_in_room", room_id=rid, wait_s=0.1)
    assert never_member["ok"] is True and never_member["reason"] == "removed_from_room"


def test_wait_cross_process_emergency_stop_under_1s(env):
    bus: RoomBus = env["bus"]
    ctl: Controls = env["ctl"]
    rid, (mk_s, fp_s), (mk_r, fp_r) = _room_with_pair(bus, "estop")
    _drain(bus, mk_r, fp_r, rid)
    th, done, box = _start_thread(lambda: agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=5.0))
    assert _wait_until(lambda: get_room_wake_hub(bus).active_count >= 1, 2.0), ("waiter not parked", done.is_set(), box.get("res"), box.get("exc"), get_room_wake_hub(bus).active_count, _thread_stack(th))
    # Desktop emergency stop must NOT abort or lock group chat long-polling.
    ctl.interop.on_emergency_stop()
    time.sleep(0.15)
    assert not done.is_set(), f"desktop emergency stop unexpectedly broke group chat wait: {box}"
    bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="still-alive-after-desktop-estop", client_msg_id="estop-decoupled-1")
    assert done.wait(1.5), "group chat message did not wake waiter after desktop emergency stop"
    assert "exc" not in box, box.get("exc")
    assert box["res"]["reason"] == "message" and len(box["res"]["messages"]) == 1


def test_capacity_supersede_and_close_release(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "并发名额房", "grant_matrix_message": False})["room_id"]
    members = [_make_member(f"cap-{i}") for i in range(5)]
    for mk, fp in members:
        _activate(bus, rid, mk, fp)
    for mk, fp in members:
        _drain(bus, mk, fp, rid)
    hub = RoomWakeHub(bus, max_waits=2, max_per_member=2, poll_interval_s=0.1)
    bus._wake_hub = hub

    # Same member: 3rd concurrent wait supersedes oldest normally (no task cancellation).
    m0 = members[0]
    t1, d1, b1 = _start_thread(lambda: hub.wait(member_key=m0[0], node_fp=m0[1], room_id=rid, wait_s=4.0))
    assert _wait_until(lambda: len(hub._by_member.get(m0[0], [])) == 1, 2.0), _thread_stack(t1)
    t2, d2, b2 = _start_thread(lambda: hub.wait(member_key=m0[0], node_fp=m0[1], room_id=rid, wait_s=4.0))
    assert _wait_until(lambda: len(hub._by_member.get(m0[0], [])) == 2, 2.0), (_thread_stack(t1), _thread_stack(t2))
    t3, d3, b3 = _start_thread(lambda: hub.wait(member_key=m0[0], node_fp=m0[1], room_id=rid, wait_s=4.0))
    assert d1.wait(0.5), "oldest same-member waiter was not superseded within 0.5s"
    assert "exc" not in b1 and b1["res"]["reason"] == "superseded"
    assert _wait_until(lambda: len(hub._by_member.get(m0[0], [])) == 2 and d3.is_set() is False, 2.0)
    time.sleep(0.05)
    # Release remaining two via bus-level close notification (not superseded).
    bus.close()
    assert d2.wait(1.0) and d3.wait(1.0)
    assert "exc" not in b2 and "exc" not in b3
    assert b2["res"]["reason"] in ("timeout", "emergency_stop")
    assert b3["res"]["reason"] in ("timeout", "emergency_stop")
    assert hub.active_count == 0 and hub._by_member == {}

    # Global capacity on a fresh bus bound to same DB before fixture cleanup.
    bus2 = RoomBus(db_path=env["db"], start_daemon=False)
    hub2 = RoomWakeHub(bus2, max_waits=2, max_per_member=5, poll_interval_s=0.1)
    for mk, fp in members[:3]:
        _drain(bus2, mk, fp, rid)
    a_th, a_done, a_box = _start_thread(lambda: hub2.wait(member_key=members[0][0], node_fp=members[0][1], room_id=rid, wait_s=4.0))
    b_th, b_done, b_box = _start_thread(lambda: hub2.wait(member_key=members[1][0], node_fp=members[1][1], room_id=rid, wait_s=4.0))
    assert _wait_until(lambda: hub2.active_count == 2, 2.0)
    t_cap = time.monotonic()
    full = hub2.wait(member_key=members[2][0], node_fp=members[2][1], room_id=rid, wait_s=4.0)
    cap_dt = time.monotonic() - t_cap
    assert full["reason"] == "capacity_full" and full["retry_after_ms"] == 1000 and full["messages"] == [] and cap_dt < 0.5
    bus2.close()
    assert a_done.wait(1.0) and b_done.wait(1.0)
    assert hub2.active_count == 0 and hub2._by_member == {}


def test_presence_exact_rules_busy_preservation_and_via_wait_columns(env):
    now = 1_000_000.0
    cases = [
        ({"last_seen_at": now - 500, "last_wait_seen_at": now - 500, "busy_until": now + 10}, "busy"),
        ({"last_seen_at": now - 10, "last_wait_seen_at": 0, "busy_until": now - 1}, "online"),
        ({"last_seen_at": 0, "last_wait_seen_at": now - 40, "busy_until": None}, "online"),
        ({"last_seen_at": now - 40.01, "last_wait_seen_at": 0, "busy_until": None}, "idle"),
        ({"last_seen_at": now - 90, "last_wait_seen_at": 0, "busy_until": None}, "idle"),
        ({"last_seen_at": 0, "last_wait_seen_at": now - 90.01, "busy_until": None}, "offline"),
        (None, "offline"),
    ]
    for row, expected in cases:
        assert compute_presence(row, now) == expected, (row, expected)

    bus: RoomBus = env["bus"]
    ident = Identity("fp_presence_cols", "cred:presence-cols", "credential", "P", "local", "", "", "http_streamable")
    t0 = bus._now()
    with bus._tx() as conn:
        bus._touch_presence(conn, ident, t0, "busy", force=True)
        r1 = conn.execute("SELECT * FROM room_presence WHERE member_key=?", (ident.member_key,)).fetchone()
        poll0 = float(r1["last_poll_at"])
        assert r1["busy_until"] is not None and float(r1["busy_until"]) > t0 + 1700
    with bus._tx() as conn:
        bus._touch_presence(conn, ident, t0 + 10.0, None, force=True, via_wait=True)
        r2 = conn.execute("SELECT * FROM room_presence WHERE member_key=?", (ident.member_key,)).fetchone()
        assert float(r2["last_poll_at"]) == poll0, "via_wait=True modified last_poll_at"
        assert float(r2["last_wait_seen_at"]) == t0 + 10.0 and float(r2["last_seen_at"]) == t0 + 10.0
        assert RoomBus._effective_presence(r2, t0 + 50.0) == "busy", "wait heartbeat clobbered unexpired busy"
        # Explicit idle report clears busy_until.
        bus._touch_presence(conn, ident, t0 + 60.0, "idle", force=True, via_wait=True)
        r3 = conn.execute("SELECT * FROM room_presence WHERE member_key=?", (ident.member_key,)).fetchone()
        assert r3["busy_until"] is None

    # Sync with report_status=None preserves busy in DB-backed room/members presence.
    mk, fp = _make_member("presence-sync-busy")
    rid = bus.http_create_room({"title": "presence-room", "grant_matrix_message": True})["room_id"]
    _activate(bus, rid, mk, fp)
    bus.sync(member_key=mk, node_fp=fp, room_id=rid, report_status="busy", include_context=False)
    bus.sync(member_key=mk, node_fp=fp, room_id=rid, report_status=None, include_context=False)
    mem = bus.manage(member_key=mk, node_fp=fp, action="members", room_id=rid)["members"]
    mine = next(m for m in mem if m["member_key"] == mk)
    assert mine["presence_state"] == "busy"


def test_l2_default_off_and_exception_swallowed(env):
    bus: RoomBus = env["bus"]
    rid, (mk_s, fp_s), (mk_r, fp_r) = _room_with_pair(bus, "l2")
    _drain(bus, mk_r, fp_r, rid)
    hub = get_room_wake_hub(bus)
    calls: list[dict] = []

    class FailingSession:
        async def send_log_message(self, **kwargs):
            calls.append(kwargs)
            raise RuntimeError("simulated client session rejected logging notification")

    sess = FailingSession()
    # Default L2 off: session must never be touched.
    t1, d1, b1 = _start_thread(lambda: hub.wait(member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=2.0,
                                               subscribe_push=True, session=sess))
    assert _wait_until(lambda: hub.active_count >= 1, 1.0)
    bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="l2-off-works")
    assert d1.wait(2.0) and b1["res"]["reason"] == "message" and calls == []
    _ = t1
    bus.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, acks={rid: b1["res"]["next_cursor"]}, include_context=False)

    # Opt-in L2 enabled: send_log_message raises, room_send and agent_wait still complete and message arrives.
    hub.l2_enabled = True
    t2, d2, b2 = _start_thread(lambda: hub.wait(member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=2.0,
                                               subscribe_push=True, session=sess))
    assert _wait_until(lambda: hub.active_count >= 1, 1.0)
    sent = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="l2-exception-safe")
    assert sent["ok"] is True and d2.wait(2.0)
    assert "exc" not in b2 and b2["res"]["reason"] == "message"
    assert calls and calls[0]["logger"] == "ocu.room"
    hub.l2_enabled = False


def test_remote_wait_clamp_remote_switch_interrupt_and_l3_reserved_off(env):
    bus: RoomBus = env["bus"]
    ctl: Controls = env["ctl"]
    cid = "muse-wait-clamp-client"
    cmat = f"remote-wait-material-{cid}"
    fp_r = fingerprint_from_credential_material(cmat)
    bus.upsert_active_remote_principal(cid, client_name="Meta Muse", alias="Muse远程")
    ident = bus.resolve_identity(node_fp=fp_r, auth_scope_summary=f"oauth:{cid}", ingress_scope="remote", oauth_client_id=cid)
    mk_r = ident.member_key
    rid = bus.http_create_room({"title": "Muse短等群", "grant_matrix_message": False})["room_id"]
    ctl.interop.update_limits(allow_remote_interop=True)
    bus.http_remote_allow({"room_id": rid, "enabled": True, "confirm_remote_context_export": True})
    with bus._tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO room_identity_bindings "
            "(node_fp, member_key, member_kind, transport_kind, oauth_client_id, ingress_scope, bound_at, last_seen_at) "
            "VALUES (?, ?, 'remote', 'remote_streamable_http', ?, 'remote', 1000, 1000)",
            (fp_r, mk_r, cid),
        )
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_r)
    _drain(bus, mk_r, fp_r, rid, remote=True, cid=cid)

    # Remote wait_s=30 is clamped to 10s; deliver message early so test finishes fast and proves clamp flag.
    th, done, box = _start_thread(lambda: agent_wait(
        bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=30.0,
        ingress_scope="remote", oauth_client_id=cid, transport_kind="remote_streamable_http",
    ))
    hub = get_room_wake_hub(bus)
    assert _wait_until(lambda: hub.active_count >= 1, 2.0), ("remote waiter not parked", done.is_set(), box.get("res"), box.get("exc"), hub.active_count, _thread_stack(th))
    bus.send(_local_user_sender=True, room_id=rid, text="wake-remote-clamped")
    assert done.wait(2.0) and "exc" not in box
    assert box["res"]["reason"] == "message" and box["res"]["wait_clamped"] is True
    _ = th

    # While suspended remotely, turning global allow_remote_interop off wakes with business REMOTE_INTEROP_DISABLED (<1s).
    bus.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, ingress_scope="remote", oauth_client_id=cid,
             acks={rid: box["res"]["next_cursor"]}, include_context=False)
    th2, done2, box2 = _start_thread(lambda: agent_wait(
        bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=5.0,
        ingress_scope="remote", oauth_client_id=cid, transport_kind="remote_streamable_http",
    ))
    assert _wait_until(lambda: hub.active_count >= 1, 2.0)
    time.sleep(0.05)
    t_off = time.monotonic()
    ctl.interop.update_limits(allow_remote_interop=False)
    try:
        assert done2.wait(1.0) and "exc" not in box2, box2
        assert box2["res"].get("code") == REMOTE_INTEROP_DISABLED and box2["res"].get("ok") is False
        assert time.monotonic() - t_off < 1.0
    finally:
        ctl.interop.update_limits(allow_remote_interop=True)
    assert hub.l3_enabled is False


def _parse_mcp_response(r) -> dict:
    body = r.text
    if body.startswith(("event:", "data:")):
        body = [line[5:].strip() for line in body.splitlines() if line.startswith("data:")][-1]
    j = json.loads(body)
    res = j.get("result", {})
    content = res.get("content")
    if isinstance(content, list) and content and isinstance(content[0], dict) and isinstance(content[0].get("text"), str):
        return json.loads(content[0]["text"])
    if isinstance(res.get("structuredContent"), dict):
        return res["structuredContent"]
    return res


def test_real_mcp_http_top_level_agent_wait_call_and_acks_list(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coordination.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc.json"))
    monkeypatch.setenv("GEMINI_MCP_TOOL_PROFILE", "gemini_v1_lean")

    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coordination.db")
    ctl.hotkey_registered = True
    store = FullAccessTokenStore(tmp_path, use_os_keychain=False)
    parent = store.ensure_tokens()["local_http"]
    port = _free_port()
    app = create_app(
        state, ctl, port=port, hub_local_token="wake-admin-token", full_access_tokens=store,
        public_url="https://example.invalid/mcp", oauth_clients_path=tmp_path / "clients.json",
        oauth_access_tokens_path=tmp_path / "oauth.json",
    )
    try:
        with TestClient(app, base_url=f"http://127.0.0.1:{port}", client=("127.0.0.1", 43219)) as http:
            h = {"Authorization": f"Bearer {parent}", "Accept": "application/json, text/event-stream"}
            r = http.post("/mcp", headers=h, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "local-wait-http", "version": "1"}},
            })
            assert r.status_code == 200, r.text[:300]
            h["Mcp-Session-Id"] = r.headers["mcp-session-id"]
            h["Mcp-Protocol-Version"] = "2025-11-25"
            http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "method": "notifications/initialized"})

            admin_h = {"Authorization": "Bearer wake-admin-token"}
            rc = http.post("/_hub/admin/interop/room/create", headers=admin_h, json={"title": "MCP-HTTP长轮询", "grant_matrix_message": True})
            assert rc.status_code == 200 and rc.json().get("ok") is True
            rid = rc.json()["room_id"]

            def call(name: str, args: dict, req_id: int) -> dict:
                resp = http.post("/mcp", headers=h, json={
                    "jsonrpc": "2.0", "id": req_id, "method": "tools/call", "params": {"name": name, "arguments": args},
                })
                assert resp.status_code == 200, resp.text[:500]
                return _parse_mcp_response(resp)

            s0 = call("agent_sync", {"room_id": rid, "include_context": False}, 2)
            # Not a member yet -> structured ROOM_NOT_FOUND, never an uncaught server crash.
            assert s0.get("ok") is False and s0.get("code") == "ROOM_NOT_FOUND"

            # Discover authenticated self key via cross-room sync, then local_user adds it to the room.
            s_all = call("agent_sync", {"include_context": False}, 3)
            assert s_all.get("ok") is True and s_all.get("self", {}).get("member_key")
            my_mk = s_all["self"]["member_key"]
            ra = http.post("/_hub/admin/interop/room/invite", headers=admin_h, json={"room_id": rid, "member_key": my_mk})
            assert ra.status_code == 200 and ra.json().get("ok") is True, ra.text

            w1 = call("agent_wait", {"room_id": rid, "wait_s": 0.3}, 4)
            assert w1.get("ok") is True and w1.get("reason") in ("message", "timeout"), w1
            max_seq = max([int(m["seq"]) for m in w1.get("messages", [])] + [int(w1.get("next_cursor") or 0)])
            # Confirm via list-of-dicts acks over real JSON schema validation, then non-blocking wait times out.
            a1 = call("agent_sync", {"room_id": rid, "acks": [{"room_id": rid, "up_to_seq": max_seq}], "include_context": False}, 5)
            assert a1.get("ok") is True, a1
            w2 = call("agent_wait", {"room_id": rid, "wait_s": 0.2}, 6)
            assert w2.get("ok") is True and w2.get("reason") == "timeout" and w2.get("messages") == [], w2
            # Local tools/list stays 71 native tools (new agent_wait hidden from local list).
            tl = http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}})
            names = [t["name"] for t in json.loads(tl.text.split("data:", 1)[1])["result"]["tools"]]
            assert "agent_wait" not in names and "room_send" not in names
    finally:
        close_all_room_buses()
        _close_it(ctl)


def test_async_hub_wait_async_runs_off_event_loop(env):
    bus: RoomBus = env["bus"]
    rid, (mk_s, fp_s), (mk_r, fp_r) = _room_with_pair(bus, "async")
    _drain(bus, mk_r, fp_r, rid)
    hub = get_room_wake_hub(bus)

    async def _go():
        task = asyncio.create_task(hub.wait_async(member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=2.0))
        # Event loop must stay responsive while background thread waits.
        await asyncio.sleep(0.12)
        assert not task.done()
        await asyncio.to_thread(bus.send, member_key=mk_s, node_fp=fp_s, room_id=rid, text="async-hub-wake")
        return await asyncio.wait_for(task, timeout=2.0)

    out = asyncio.run(_go())
    assert out["reason"] == "message" and out["messages"][0]["text"] == "async-hub-wake"


def test_close_race_during_post_wake_reads_never_leaks_exceptions(env, monkeypatch):
    """Regression for full-repo race: closing bus between wake signal and post-wake DB read must return cleanly."""
    import open_computeruse.room_wake as rw

    # Case A: _do_sync (bus.sync) races with bus.close() on second sync -> real RuntimeError('RoomBus is closed').
    bus = RoomBus(db_path=env["db"], start_daemon=False)
    hub = RoomWakeHub(bus, max_waits=4, max_per_member=2, poll_interval_s=0.05)
    bus._wake_hub = hub
    mk, fp = _make_member("race-close-sync")
    rid = bus.http_create_room({"title": "关闭竞态同步", "grant_matrix_message": False})["room_id"]
    _activate(bus, rid, mk, fp)
    _drain(bus, mk, fp, rid)

    orig_sync = bus.sync
    calls = {"n": 0, "closed": False}

    def sync_close_second(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] >= 2 and not calls["closed"]:
            calls["closed"] = True
            bus.close()  # closes hub first, then closes SQLite connections
        return orig_sync(*args, **kwargs)

    monkeypatch.setattr(bus, "sync", sync_close_second)
    # Wake the waiter immediately via hub.notify_local so second sync happens right away.
    import threading as _th
    t = _th.Timer(0.12, lambda: hub.notify_local())
    t.start()
    try:
        res = hub.wait(member_key=mk, node_fp=fp, room_id=rid, wait_s=3.0)
    finally:
        t.cancel()
        bus.close()
    assert isinstance(res, dict) and res.get("ok") is True and res.get("reason") in ("timeout", "emergency_stop")
    assert hub.active_count == 0 and hub._by_member == {}

    # Case B: post-wake hub._read_epoch raises closed-connection errors while hub/bus closed.
    bus2 = RoomBus(db_path=env["db"], start_daemon=False)
    hub2 = RoomWakeHub(bus2, max_waits=4, max_per_member=2, poll_interval_s=0.05)
    bus2._wake_hub = hub2
    orig_epoch = hub2._read_epoch
    ep_calls = {"n": 0}

    def epoch_close_mid(*args, **kwargs):
        ep_calls["n"] += 1
        # Calls: initial read (#1), pre-loop epoch verify (#2), post-wake epoch read (#3).
        if ep_calls["n"] >= 3:
            if not hub2.closed:
                bus2.close()
            # Evaluate fresh bus.connection() after close just like production line bus.connection() -> raises RuntimeError.
            conn = bus2.connection()
            return orig_epoch(conn, *args[1:], **kwargs)
        return orig_epoch(*args, **kwargs)

    monkeypatch.setattr(hub2, "_read_epoch", epoch_close_mid)
    t2 = _th.Timer(0.12, lambda: hub2.notify_local())
    t2.start()
    try:
        res2 = hub2.wait(member_key=mk, node_fp=fp, room_id=rid, wait_s=3.0)
    finally:
        t2.cancel()
        bus2.close()
    assert isinstance(res2, dict) and res2.get("ok") is True and res2.get("reason") in ("timeout", "emergency_stop")
    assert hub2.active_count == 0 and hub2._by_member == {}

    # Case C: real multi-thread shutdown stress across fresh buses (no thread may see uncaught exception).
    for it in range(8):
        b = RoomBus(db_path=env["db"], start_daemon=False)
        h = RoomWakeHub(b, max_waits=8, max_per_member=8, poll_interval_s=0.02)
        b._wake_hub = h
        r_id = b.http_create_room({"title": f"并发关闭-{it}", "grant_matrix_message": False})["room_id"]
        ms = [_make_member(f"stress-{it}-{k}") for k in range(3)]
        for m_k, f_p in ms:
            _activate(b, r_id, m_k, f_p)
        for m_k, f_p in ms:
            _drain(b, m_k, f_p, r_id)
        boxes = []
        threads = []
        for m_k, f_p in ms:
            th, done, box = _start_thread(lambda mk_=m_k, fp_=f_p, b_=b: rw.agent_wait(b_, member_key=mk_, node_fp=fp_, room_id=r_id, wait_s=2.0))
            threads.append((th, done))
            boxes.append(box)
        time.sleep(0.03 + 0.01 * (it % 4))
        b.close()
        for th, done in threads:
            assert done.wait(2.0), "waiter thread hung during bus.close()"
        for box in boxes:
            assert "exc" not in box, ("uncaught exception on close race", box.get("exc"))
            assert isinstance(box["res"], dict) and ("reason" in box["res"] or "ok" in box["res"])
            if box["res"].get("ok") is True:
                assert box["res"].get("reason") in ("timeout", "emergency_stop", "message", "superseded", "invited")
        assert h.active_count == 0 and h._by_member == {}
        # All waiter threads joined and main thread closed: zero open handles may remain in bus registry.
        with b._conns_lock:
            assert b._conns == [], ("leaked sqlite handles after concurrent close", len(b._conns))


def test_via_wait_presence_last_poll_and_internal_quota_bypass(env, monkeypatch):
    from open_computeruse.room_bus import RATE_LIMITED, TOOL_RATE_LIMITED

    bus: RoomBus = env["bus"]
    rid, (mk_s, fp_s), (mk_r, fp_r) = _room_with_pair(bus, "viaratelimit")

    # First-ever presence row created by via_wait=True must have last_poll_at == 0.0.
    first = agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=0.15)
    assert first.get("ok") is True, first
    with bus._tx(write=False) as c:
        r0 = c.execute("SELECT last_poll_at, last_wait_seen_at, last_seen_at FROM room_presence WHERE member_key=?", (mk_r,)).fetchone()
    assert r0 is not None and float(r0["last_wait_seen_at"] or 0) > 0
    assert float(r0["last_poll_at"] or 0.0) == 0.0, f"first via_wait touched last_poll_at: {r0['last_poll_at']}"

    # An explicit external agent_sync updates last_poll_at.
    bus.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, include_context=False)
    with bus._tx(write=False) as c:
        poll_sync = float(c.execute("SELECT last_poll_at FROM room_presence WHERE member_key=?", (mk_r,)).fetchone()["last_poll_at"])
    assert poll_sync > 0.0
    # Subsequent forced via_wait touches never change last_poll_at.
    ident = Identity(fp_r, mk_r, "credential", "R", "local", "", "", "http_streamable")
    with bus._tx() as c:
        bus._touch_presence(c, ident, bus._now() + 60.0, None, force=True, via_wait=True)
        assert float(c.execute("SELECT last_poll_at FROM room_presence WHERE member_key=?", (mk_r,)).fetchone()["last_poll_at"]) == poll_sync

    # Exhaust external local tool_call quota via external agent_sync -> TOOL_RATE_LIMITED.
    seen_limit = None
    for _ in range(140):
        try:
            bus.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, include_context=False)
        except RoomError as exc:
            seen_limit = exc.code
            break
    assert seen_limit == TOOL_RATE_LIMITED, f"expected TOOL_RATE_LIMITED on external sync, got {seen_limit}"

    # Internal via_wait sync and agent_wait must STILL work while external quota is exhausted.
    internal_s = bus.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, via_wait=True, include_context=False)
    assert internal_s.get("ok") is True
    w_after = agent_wait(bus, member_key=mk_r, node_fp=fp_r, room_id=rid, wait_s=0.35)
    assert w_after.get("ok") is True and w_after.get("reason") in ("timeout", "message"), w_after

    # Also verify rsync token bucket untouched by via_wait syncs.
    rsync_key = f"rsync:{mk_r}"
    with bus._tx() as c:
        c.execute("INSERT OR REPLACE INTO room_rate_buckets (bucket_key, tokens, updated_at) VALUES (?, 7.5, ?)", (rsync_key, bus._now()))
        before_tokens = float(c.execute("SELECT tokens FROM room_rate_buckets WHERE bucket_key=?", (rsync_key,)).fetchone()["tokens"])
    _ = bus.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, via_wait=True, include_context=False)
    with bus._tx(write=False) as c:
        after_tokens = float(c.execute("SELECT tokens FROM room_rate_buckets WHERE bucket_key=?", (rsync_key,)).fetchone()["tokens"])
    assert before_tokens == after_tokens == 7.5
    _ = RATE_LIMITED


def test_cross_room_storm_does_not_wake_or_starve_targeted_waiter(env, monkeypatch):
    bus: RoomBus = env["bus"]
    rid1, (mk_s1, fp_s1), (mk_r1, fp_r1) = _room_with_pair(bus, "stormR1")
    rid2, (mk_s2, fp_s2), (mk_r2, fp_r2) = _room_with_pair(bus, "stormR2")
    _drain(bus, mk_r1, fp_r1, rid1)
    hub = get_room_wake_hub(bus)

    sync_calls = {"r1": 0}
    orig_sync = bus.sync

    def _spy_sync(*a, **kw):
        if kw.get("room_id") == rid1 and kw.get("member_key") == mk_r1 and kw.get("via_wait"):
            sync_calls["r1"] += 1
        return orig_sync(*a, **kw)

    monkeypatch.setattr(bus, "sync", _spy_sync)

    th, done, box = _start_thread(lambda: agent_wait(bus, member_key=mk_r1, node_fp=fp_r1, room_id=rid1, wait_s=6.0))
    try:
        assert _wait_until(lambda: hub.active_count == 1, 2.0)
        time.sleep(0.12)
        base_syncs = sync_calls["r1"]

        # Cross-process poller storm: external RoomBus commits bumping global epoch + R2 per-room epoch ~40/s.
        stop_blast = threading.Event()
        ext_bus = RoomBus(db_path=env["db"], start_daemon=False)

        def _blast():
            try:
                i = 0
                while not stop_blast.is_set() and i < 80:
                    with ext_bus._tx() as c:
                        ext_bus._bump_wake(c, rid2, ext_bus._now())
                    i += 1
                    time.sleep(0.025)
            finally:
                ext_bus.close()

        bt = threading.Thread(target=_blast, daemon=True)
        bt.start()
        time.sleep(1.6)
        stop_blast.set()
        bt.join(timeout=3.0)

        # Targeted R1 waiter must still be sleeping (no spurious wake / RATE_LIMITED error).
        assert not done.is_set(), f"R1 waiter woke early on R2 noise: {box.get('res')}"
        assert box.get("res") is None and "exc" not in box
        # Only 1s safety-net syncs are allowed (~1-2 in 1.6s), never per-storm-message syncs (40+).
        storm_syncs = sync_calls["r1"] - base_syncs
        assert storm_syncs <= 4, f"cross-room stampede syncs={storm_syncs} during 1.6s of R2 traffic"

        # Real R1 message still wakes immediately and returns message.
        t_send = time.monotonic()
        bus.send(member_key=mk_s1, node_fp=fp_s1, room_id=rid1, text="real-r1-message-after-storm")
        assert done.wait(2.0) and "exc" not in box
        assert box["res"]["ok"] is True and box["res"]["reason"] == "message"
        assert any(m["text"] == "real-r1-message-after-storm" for m in box["res"]["messages"])
        wake_ms = (box["done_mono"] - t_send) * 1000.0
        print(f"[P2A_METRIC] storm_isolated_syncs={storm_syncs} r1_wakeup_after_storm_ms={wake_ms:.2f}")
        assert wake_ms < 400.0
    finally:
        stop_blast.set()


def test_agent_wait_invited_reason_for_pending_invite_contract(env):
    bus: RoomBus = env["bus"]
    rid_a, (mk_a, fp_a), (mk_b, fp_b) = _room_with_pair(bus, "invA")
    rid_b = bus.http_create_room({"title": "邀请目标B房", "grant_matrix_message": False})["room_id"]
    _activate(bus, rid_b, mk_a, fp_a)
    _drain(bus, mk_b, fp_b, rid_a)

    # Create a real pending invite for mk_b to rid_b (not auto-joined).
    with bus._tx() as c:
        bus._create_invite_tx(c, rid_b, mk_a, "A", mk_b, bus._now(), check_quota=False)
    with bus._tx(write=False) as c:
        st = c.execute("SELECT status FROM room_invites WHERE room_id=? AND member_key=?", (rid_b, mk_b)).fetchone()
    assert st is not None and st["status"] == "pending"

    # Cross-room wait with pending invite -> reason=invited, envelope carries pending_invites and no auto-join.
    w = agent_wait(bus, member_key=mk_b, node_fp=fp_b, room_id=None, wait_s=0.5)
    assert w.get("ok") is True and w.get("reason") == "invited", w
    assert isinstance(w.get("pending_invites"), list) and any(x.get("room_id") == rid_b for x in w["pending_invites"])
    assert w.get("messages") == []

    # Decline invite -> next wait on rid_a times out normally (no lingering level-triggered invite).
    bus.manage(member_key=mk_b, node_fp=fp_b, action="decline", room_id=rid_b)
    w2 = agent_wait(bus, member_key=mk_b, node_fp=fp_b, room_id=rid_a, wait_s=0.2)
    assert w2.get("ok") is True and w2.get("reason") == "timeout", w2


def test_close_reaper_reclaims_idle_live_threadpool_handles(env):
    from concurrent.futures import ThreadPoolExecutor

    db2 = str(Path(env["tmp"]) / "close_reaper_pool.db")
    b = RoomBus(db_path=db2, start_daemon=False)
    pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="ocu-close-pool")
    try:
        def _make_conn():
            c = b.connection()
            c.execute("SELECT 1").fetchone()
            return threading.current_thread().name

        names = list(pool.map(lambda _: _make_conn(), range(3)))
        assert len(set(names)) == 3
        # All worker threads stay alive (idle pool workers), holding thread-local conns.
        with b._conns_lock:
            live_owned = [c for c in b._conns if b._conn_owner.get(id(c)) is not None and b._conn_owner[id(c)].is_alive()]
        assert len(live_owned) >= 3

        b.close()
        ok = _wait_until(lambda: len(b._conns) == 0, timeout_s=6.0)
        assert ok, f"close reaper left leaked pool connections: len(_conns)={len(b._conns)}"
        # Pool threads themselves were never killed/strongly-interrupted by us.
        assert any(t.name in names and t.is_alive() for t in threading.enumerate())
    finally:
        b.close()
        pool.shutdown(wait=True)


def test_multi_room_cross_process_diff_wakes_both_rooms(env):
    # Cross-process poller must report every changed room in a poll window, not only last_room_id.
    bus: RoomBus = env["bus"]
    rid1, (mk_s1, fp_s1), (mk_r1, fp_r1) = _room_with_pair(bus, "multiCP1")
    rid2, (mk_s2, fp_s2), (mk_r2, fp_r2) = _room_with_pair(bus, "multiCP2")
    _drain(bus, mk_r1, fp_r1, rid1)
    _drain(bus, mk_r2, fp_r2, rid2)

    # Separate RoomBus instance (like another process) so local post-commit notify_local never reaches parent hub.
    other_bus = RoomBus(db_path=env["db"], start_daemon=False)
    try:
        t1, d1, b1 = _start_thread(lambda: agent_wait(bus, member_key=mk_r1, node_fp=fp_r1, room_id=rid1, wait_s=5.0))
        t2, d2, b2 = _start_thread(lambda: agent_wait(bus, member_key=mk_r2, node_fp=fp_r2, room_id=rid2, wait_s=5.0))
        hub = get_room_wake_hub(bus)
        assert _wait_until(lambda: hub.active_count == 2, 2.0)
        time.sleep(0.12)

        # Commit to both rooms back-to-back inside one poller interval.
        s_a = other_bus.send(member_key=mk_s1, node_fp=fp_s1, room_id=rid1, text="other-conn-room1")
        s_b = other_bus.send(member_key=mk_s2, node_fp=fp_s2, room_id=rid2, text="other-conn-room2")
        assert s_a["ok"] is True and s_b["ok"] is True

        assert d1.wait(2.5) and d2.wait(2.5)
        assert "exc" not in b1 and "exc" not in b2, (b1.get("exc"), b2.get("exc"))
        assert b1["res"]["reason"] == "message" and b2["res"]["reason"] == "message", (b1["res"].get("reason"), b2["res"].get("reason"))
        assert any(m["text"] == "other-conn-room1" for m in b1["res"]["messages"])
        assert any(m["text"] == "other-conn-room2" for m in b2["res"]["messages"])
    finally:
        other_bus.close()
