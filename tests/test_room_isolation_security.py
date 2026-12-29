"""P1 room isolation, revocation, matrix truth table, cross-process emergency latch, rate limits & secret blocking."""
from __future__ import annotations

import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import time

import pytest

from open_computeruse.core import Controls
from open_computeruse.interop import fingerprint_from_credential_material
from open_computeruse.room_bus import RoomBus, RoomError, close_all_room_buses
from open_computeruse.state import LocalState

REPO_SRC = str(pathlib.Path(__file__).resolve().parents[1] / "src")


def _close_it(ctl) -> None:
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
    import hashlib
    digest = hashlib.sha256(f"room-iso-test:{tag}".encode("utf-8")).hexdigest()
    fp = fingerprint_from_credential_material(f"bearer:{digest}")
    return f"cred:{fp}", fp


def _set_edge(bus: RoomBus, src_fp: str, dst_fp: str, level: str) -> None:
    with bus._tx() as conn:
        conn.execute(
            "INSERT INTO interop_matrix (commander_fp, target_fp, level, risk_acknowledged, approved_at, approved_by) "
            "VALUES (?, ?, ?, 1, ?, 'iso-test') "
            "ON CONFLICT(commander_fp, target_fp) DO UPDATE SET level=excluded.level, approved_at=excluded.approved_at",
            (src_fp, dst_fp, level, time.time()),
        )
        conn.execute("UPDATE interop_policy SET revision=COALESCE(revision,0)+1 WHERE id=1")


def _bind_fp(bus: RoomBus, mk: str, fp: str, now: float = 1000.0) -> None:
    with bus._tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO room_identity_bindings (node_fp, member_key, member_kind, transport_kind, ingress_scope, bound_at, last_seen_at) "
            "VALUES (?, ?, 'credential', '', 'local', ?, ?)",
            (fp, mk, now, now),
        )


def _activate(bus: RoomBus, room_id: str, mk: str, fp: str) -> None:
    bus.manage(_local_user_actor=True, action="invite", room_id=room_id, member_ref=mk)
    _bind_fp(bus, mk, fp)


def _assert_err(code_expected: str, fn, *args, **kwargs):
    with pytest.raises(RoomError) as ei:
        fn(*args, **kwargs)
    assert ei.value.code == code_expected, f"expected {code_expected}, got {ei.value.code}: {ei.value}"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coordination.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc-bcast.json"))
    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, coordination_db_path=tmp_path / "coordination.db")
    with ctl.interop._tx():
        pass
    db_path = ctl.interop.db_path
    bus = RoomBus(ctl, state=state, db_path=db_path, start_daemon=False)
    try:
        yield {"tmp": tmp_path, "state": state, "ctl": ctl, "bus": bus, "db": db_path}
    finally:
        bus.close()
        close_all_room_buses()
        _close_it(ctl)


def test_cross_room_and_targeted_isolation_sql(env):
    bus: RoomBus = env["bus"]
    r_a = bus.http_create_room({"title": "隔离房A", "grant_matrix_message": False})["room_id"]
    r_b = bus.http_create_room({"title": "隔离房B", "grant_matrix_message": False})["room_id"]
    mk_z, fp_z = _make_member("iso-Z-only-in-A")
    mk_x, fp_x = _make_member("iso-X-in-B")
    mk_y, fp_y = _make_member("iso-Y-in-B")
    mk_s, fp_s = _make_member("iso-S-in-B")

    _activate(bus, r_a, mk_z, fp_z)
    for mk, fp in ((mk_x, fp_x), (mk_y, fp_y), (mk_s, fp_s)):
        _activate(bus, r_b, mk, fp)
    _set_edge(bus, fp_s, fp_x, "message")
    _set_edge(bus, fp_s, fp_y, "message")

    secret_in_b = "B-room-confidential-content-987"
    sb = bus.send(member_key=mk_s, node_fp=fp_s, room_id=r_b, text=secret_in_b)
    targeted_b = bus.send(member_key=mk_s, node_fp=fp_s, room_id=r_b, text="targeted-only-for-X-secret-xyz", target_member_keys=[mk_x])

    # Z (not in room B) passes room B's room_id -> ROOM_NOT_FOUND (no existence leak).
    _assert_err("ROOM_NOT_FOUND", bus.sync, member_key=mk_z, node_fp=fp_z, room_id=r_b, after_seq=0, limit=50, include_context=False)
    # Z guessing room B's message_id in reply_to -> ROOM_NOT_FOUND.
    _assert_err("ROOM_NOT_FOUND", bus.send, member_key=mk_z, node_fp=fp_z, room_id=r_a, text="cross room probe reply", reply_to_message_id=sb["message_id"])
    _assert_err("ROOM_NOT_FOUND", bus.send, member_key=mk_z, node_fp=fp_z, room_id=r_b, text="cross room direct send", target_member_keys=[mk_x])

    # Z syncing all its own rooms must never include anything from B.
    z_all = bus.sync(member_key=mk_z, node_fp=fp_z, limit=200, include_context=True)
    all_z_texts = [m["text"] for m in z_all["messages"]]
    assert secret_in_b not in all_z_texts
    assert "targeted-only-for-X-secret-xyz" not in all_z_texts
    for rsum in z_all.get("active_rooms_summary", []) or []:
        assert rsum.get("room_id") != r_b

    # Y is in room B and has matrix message with S, but message was targeted to X only.
    # Y sees the room-level msg from S (broadcast), never targeted-to-X in messages or context_bundle.
    y_out = bus.sync(member_key=mk_y, node_fp=fp_y, room_id=r_b, limit=100, include_context=True)
    y_ids = [m["id"] for m in y_out["messages"]]
    assert targeted_b["message_id"] not in y_ids
    ctx_ids = [m["id"] for m in (y_out.get("context_bundle") or {}).get("recent_messages", [])]
    assert targeted_b["message_id"] not in ctx_ids
    y_all_texts = [m["text"] for m in y_out["messages"]] + [m.get("text", "") for m in (y_out.get("context_bundle") or {}).get("recent_messages", [])]
    assert "targeted-only-for-X-secret-xyz" not in y_all_texts

    # X does receive it.
    x_out = bus.sync(member_key=mk_x, node_fp=fp_x, room_id=r_b, limit=100, include_context=False)
    assert targeted_b["message_id"] in [m["id"] for m in x_out["messages"]]


def test_leave_cuts_history_and_rejoin_resets_cursor(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "退出断历史房", "history_visibility": "from_join", "grant_matrix_message": True})["room_id"]
    mk_s, fp_s = _make_member("leave-S")
    mk_m, fp_m = _make_member("leave-M")
    _activate(bus, rid, mk_s, fp_s)
    _set_edge(bus, fp_s, mk_m and fp_m, "message")
    _set_edge(bus, fp_m, fp_s, "message")

    pre = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="before-join-history-msg")

    # M joins (local user invite -> active), default from_join
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_m)
    _bind_fp(bus, mk_m, fp_m)
    with bus._tx() as conn:
        rm_m1 = conn.execute("SELECT history_floor_seq, membership_epoch, agent_acked_seq FROM room_members WHERE room_id=? AND member_key=?", (rid, mk_m)).fetchone()
    floor1 = int(rm_m1["history_floor_seq"])
    assert floor1 > int(pre["seq"]), f"from_join floor must be after pre-join message: floor={floor1}, pre_seq={pre['seq']}"
    # pre-join message must NOT be visible even though M ack cursor is before it (or clamped by history_floor_seq)
    got0 = bus.sync(member_key=mk_m, node_fp=fp_m, room_id=rid, limit=100, include_context=True)
    assert all(m["text"] != "before-join-history-msg" for m in got0["messages"])

    m1 = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="m1-visible-after-join")
    got1 = bus.sync(member_key=mk_m, node_fp=fp_m, room_id=rid, limit=100, include_context=False)
    assert any(m["id"] == m1["message_id"] for m in got1["messages"]), "M must receive m1 after joining"

    # M leaves -> active=0 -> cannot fetch new messages nor m1.
    r_lv = bus.manage(member_key=mk_m, node_fp=fp_m, action="leave", room_id=rid)
    assert r_lv.get("ok") is True
    c = sqlite3.connect(str(env["db"]))
    try:
        active = c.execute("SELECT active FROM room_members WHERE room_id=? AND member_key=?", (rid, mk_m)).fetchone()[0]
        assert active == 0
    finally:
        c.close()
    with pytest.raises(RoomError) as ei:
        bus.sync(member_key=mk_m, node_fp=fp_m, room_id=rid, limit=50, include_context=False)
    assert ei.value.code == "ROOM_NOT_FOUND"
    bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="during-leave-msg-not-for-M")
    got_all_left = bus.sync(member_key=mk_m, node_fp=fp_m, limit=200, include_context=True)
    assert all(m["room_id"] != rid for m in got_all_left["messages"])

    # Re-invite -> membership_epoch goes 1 -> 2, new history_floor_seq baseline, m1 still invisible.
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_m)
    c = sqlite3.connect(str(env["db"]))
    try:
        row2 = c.execute("SELECT membership_epoch, history_floor_seq, active FROM room_members WHERE room_id=? AND member_key=?", (rid, mk_m)).fetchone()
    finally:
        c.close()
    assert int(row2[0]) == 2, f"expected membership_epoch=2, got {row2[0]}"
    assert int(row2[1]) > int(m1["seq"]), f"rejoin history_floor_seq must reset to latest baseline, got {row2[1]} vs m1={m1['seq']}"
    assert int(row2[2]) == 1
    got_re = bus.sync(member_key=mk_m, node_fp=fp_m, room_id=rid, limit=100, include_context=True)
    assert all(m["id"] != m1["message_id"] and m["text"] != "m1-visible-after-join" for m in got_re["messages"])

    # Contrast: history_visibility='full' (only local_user may set) lets new joiner read m1, but leave still cuts off.
    bus.manage(_local_user_actor=True, action="settings", room_id=rid, settings={"history_visibility": "full"})
    # verify non-local user cannot escalate history_visibility:
    with pytest.raises(RoomError) as pe:
        bus.manage(member_key=mk_s, node_fp=fp_s, action="settings", room_id=rid, settings={"history_visibility": "from_join"})
    assert pe.value.code in ("PERMISSION_DENIED", "NOT_ROOM_ADMIN")
    # (agent may be allowed from_join for non-sensitive? Spec §4 says history_visibility change only local_user; accept PERMISSION_DENIED or NOT_ROOM_ADMIN or unchanged check)
    c = sqlite3.connect(str(env["db"]))
    try:
        hv_now = c.execute("SELECT history_visibility FROM room_meta WHERE room_id=?", (rid,)).fetchone()[0]
        assert hv_now == "full", f"ordinary member S must not downgrade history_visibility, got {hv_now}"
    finally:
        c.close()

    mk_n, fp_n = _make_member("leave-N-full")
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_n)
    _bind_fp(bus, mk_n, fp_n)
    got_n = bus.sync(member_key=mk_n, node_fp=fp_n, room_id=rid, limit=200, include_context=False)
    assert any(m["id"] == m1["message_id"] for m in got_n["messages"]), "history_visibility='full' joiner must see prior m1"
    bus.manage(member_key=mk_n, node_fp=fp_n, action="leave", room_id=rid)
    with pytest.raises(RoomError):
        bus.sync(member_key=mk_n, node_fp=fp_n, room_id=rid, limit=50, include_context=False)


def test_matrix_truth_table_and_offline_revoke_immediate(env):
    bus: RoomBus = env["bus"]
    ctl = env["ctl"]

    # ① effective off -> targeted send rejected MATRIX_NOT_APPROVED
    r1 = bus.http_create_room({"title": "真值表房1", "grant_matrix_message": False})["room_id"]
    mk_s, fp_s = _make_member("mtx-S")
    mk_t, fp_t = _make_member("mtx-T")
    _activate(bus, r1, mk_s, fp_s)
    _activate(bus, r1, mk_t, fp_t)
    assert bus.effective_matrix_level(fp_s, fp_t) == "off"
    _assert_err("MATRIX_NOT_APPROVED", bus.send, member_key=mk_s, node_fp=fp_s, room_id=r1, text="must-be-blocked", target_member_keys=[mk_t])

    # ② offline revoke immediate: S->T approved, S sends targeted, before T pulls user sets S->T off -> T never gets it.
    _set_edge(bus, fp_s, fp_t, "message")
    m_unread = bus.send(member_key=mk_s, node_fp=fp_s, room_id=r1, text="unread-targeted-then-revoked", target_member_keys=[mk_t])
    _set_edge(bus, fp_s, fp_t, "off")
    out_t = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=r1, limit=50, include_context=False)
    assert m_unread["message_id"] not in [m["id"] for m in out_t["messages"]], "revoked unread targeted message still delivered!"
    c = sqlite3.connect(str(env["db"]))
    try:
        rev_row = c.execute("SELECT revoked_at FROM room_message_targets WHERE message_id=? AND member_key=?", (m_unread["message_id"], mk_t)).fetchone()
        assert rev_row is not None and rev_row[0] is not None, "room_message_targets.revoked_at must be persisted on matrix off!"
    finally:
        c.close()

    # ③ delegate tier: message tier cannot delegate -> DELEGATION_NOT_APPROVED.
    _set_edge(bus, fp_s, fp_t, "message")
    with bus._tx() as conn:
        conn.execute("UPDATE interop_policy SET delegate=1 WHERE id=1")
    _assert_err("DELEGATION_NOT_APPROVED", bus.send, member_key=mk_s, node_fp=fp_s, room_id=r1, text="try-delegate-on-message-tier", msg_type="delegate", target_member_keys=[mk_t])
    # delegate matrix edge but global delegate switch OFF -> also DELEGATION_NOT_APPROVED.
    _set_edge(bus, fp_s, fp_t, "delegate")
    with bus._tx() as conn:
        conn.execute("UPDATE interop_policy SET delegate=0 WHERE id=1")
    _assert_err("DELEGATION_NOT_APPROVED", bus.send, member_key=mk_s, node_fp=fp_s, room_id=r1, text="try-delegate-global-off", msg_type="delegate", target_member_keys=[mk_t])
    with bus._tx() as conn:
        conn.execute("UPDATE interop_policy SET delegate=1 WHERE id=1")

    # ④ pure Agent-created room (local_user_matrix_granted_at IS NULL): any member off blocks all_required broadcast.
    r_agent = bus.manage(member_key=mk_s, node_fp=fp_s, action="create", title="纯Agent自建群", member_keys=[mk_t])["room_id"]
    # Activate target member in agent-created room to simulate invited member joined:
    bus.manage(member_key=mk_t, node_fp=fp_t, action="join", room_id=r_agent)
    c = sqlite3.connect(str(env["db"]))
    try:
        lu_grant_ts = c.execute("SELECT local_user_matrix_granted_at FROM room_meta WHERE room_id=?", (r_agent,)).fetchone()[0]
    finally:
        c.close()
    assert lu_grant_ts is None, "pure agent-created room must have local_user_matrix_granted_at IS NULL"
    # Ensure T bound to its fp (done via join/sync), matrix S->T off:
    _set_edge(bus, fp_s, fp_t, "off")
    _assert_err("MATRIX_NOT_APPROVED", bus.send, member_key=mk_s, node_fp=fp_s, room_id=r_agent, text="all-required-broadcast-must-fail")

    # ⑤ local_user room/create with grant_matrix_message=True writes real message edges with approved_by='local_user:room:<rid>' and revision +1 exactly.
    r5_info_before = None
    c = sqlite3.connect(str(env["db"]))
    try:
        rev_before = int(c.execute("SELECT revision FROM interop_policy WHERE id=1").fetchone()[0])
    finally:
        c.close()

    fp_a, fp_b = fp_s, fp_t
    _set_edge(bus, fp_s, fp_t, "off")  # reset so room create's grant has real work to write (+1 revision once)
    c = sqlite3.connect(str(env["db"]))
    try:
        rev_before = int(c.execute("SELECT revision FROM interop_policy WHERE id=1").fetchone()[0])
    finally:
        c.close()

    mk_extra, fp_extra = _make_member("mtx-extra-C")
    r5 = bus.http_create_room({
        "title": "local_user 授权拉群",
        "member_keys": [mk_s, mk_t, mk_extra],
        "grant_matrix_message": True,
    })["room_id"]
    c = sqlite3.connect(str(env["db"]))
    try:
        rev_after = int(c.execute("SELECT revision FROM interop_policy WHERE id=1").fetchone()[0])
        edges = c.execute(
            "SELECT level, approved_by FROM interop_matrix WHERE commander_fp IN (?,?,?) AND target_fp IN (?,?,?)",
            (fp_a, fp_b, fp_extra, fp_a, fp_b, fp_extra),
        ).fetchall()
    finally:
        c.close()
    assert rev_after == rev_before + 1, f"expected interop_policy.revision +1 exactly, got {rev_before} -> {rev_after}"
    tag = f"local_user:room:{r5}"
    tagged_edges = [e for e in edges if e[1] == tag]
    assert len(tagged_edges) >= 2 and all(e[0] == "message" for e in tagged_edges), f"expected real message edges approved_by={tag}, got {tagged_edges}"

    # Old CAS check still works after revision refresh: set_matrix_entry with fresh revision succeeds, stale revision fails.
    with ctl.interop._lock:
        cur_rev = int(ctl.interop._conn.execute("SELECT revision FROM interop_policy WHERE id=1").fetchone()[0])
    snap = ctl.interop.set_matrix_entry(fp_a, fp_extra, "message", risk_acknowledged=True, revision=cur_rev, approved_by="local_user")
    assert snap is not None
    with pytest.raises(Exception) as cei:
        ctl.interop.set_matrix_entry(fp_a, fp_extra, "off", risk_acknowledged=True, revision=cur_rev, approved_by="local_user")
    assert "STALE" in str(getattr(cei.value, "code", "")) or "STALE" in str(cei.value) or "MATRIX" in type(cei.value).__name__.upper(), f"expected stale revision rejection, got {cei.value}"


def test_partial_broadcast_subset_never_leaks_to_off_member(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "部分投递降级", "grant_matrix_message": False})["room_id"]
    mk_s, fp_s = _make_member("pb-S")
    mk_a, fp_a = _make_member("pb-A-approved")
    mk_z, fp_z = _make_member("pb-Z-off")
    for mk, fp in ((mk_s, fp_s), (mk_a, fp_a), (mk_z, fp_z)):
        _activate(bus, rid, mk, fp)
    bus.manage(_local_user_actor=True, action="settings", room_id=rid, settings={"broadcast_matrix_mode": "deliver_to_approved"})
    _set_edge(bus, fp_s, fp_a, "message")
    _set_edge(bus, fp_a, fp_s, "message")
    _set_edge(bus, fp_s, fp_z, "off")
    _set_edge(bus, fp_z, fp_s, "off")

    res = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="partial-subset-broadcast-secret-body")
    assert res.get("ok") is True
    assert res.get("broadcast_downgraded_to_targeted") is True, f"expected broadcast_downgraded_to_targeted=True, got {res}"
    assert res.get("visibility") == "targeted"

    c = sqlite3.connect(str(env["db"]))
    try:
        db_vis = c.execute("SELECT visibility FROM room_messages WHERE id=?", (res["message_id"],)).fetchone()[0]
        assert db_vis == "targeted"
    finally:
        c.close()

    z_out = bus.sync(member_key=mk_z, node_fp=fp_z, room_id=rid, limit=50, include_context=True)
    assert res["message_id"] not in [m["id"] for m in z_out["messages"]]
    assert all(m["text"] != "partial-subset-broadcast-secret-body" for m in z_out["messages"])
    ctx_z = (z_out.get("context_bundle") or {}).get("recent_messages", [])
    assert all(m.get("text") != "partial-subset-broadcast-secret-body" for m in ctx_z)

    a_out = bus.sync(member_key=mk_a, node_fp=fp_a, room_id=rid, limit=50, include_context=False)
    assert res["message_id"] in [m["id"] for m in a_out["messages"]]


def test_cross_process_emergency_stop_blocks_and_latches(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coordination.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc-bcast.json"))
    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, coordination_db_path=tmp_path / "coordination.db")
    with ctl.interop._tx():
        pass
    db_path = ctl.interop.db_path
    bus = RoomBus(ctl, state=state, db_path=db_path, start_daemon=False)

    worker_script = tmp_path / "estop_worker.py"
    worker_script.write_text(
        (
            "import sys, json\n"
            f"sys.path.insert(0, {REPO_SRC!r})\n"
            "from open_computeruse.room_bus import RoomBus, RoomError\n"
            "db_path, room_id, mk, fp = sys.argv[1:5]\n"
            "bus = RoomBus(None, db_path=db_path, start_daemon=True)\n"
            "print(json.dumps({'event': 'ready'}), flush=True)\n"
            "for line in sys.stdin:\n"
            "    cmd = line.strip()\n"
            "    if not cmd:\n"
            "        continue\n"
            "    if cmd == 'QUIT':\n"
            "        break\n"
            "    try:\n"
            "        if cmd == 'SYNC':\n"
            "            r = bus.sync(member_key=mk, node_fp=fp, room_id=room_id, limit=10, include_context=False)\n"
            "        else:\n"
            "            r = bus.send(member_key=mk, node_fp=fp, room_id=room_id, text='estop-worker-msg-' + cmd, client_msg_id='estop-cmd-' + cmd)\n"
            "        out = {'ok': bool(r.get('ok')), 'code': None}\n"
            "    except RoomError as e:\n"
            "        out = {'ok': False, 'code': e.code}\n"
            "    except Exception as e:\n"
            "        out = {'ok': False, 'code': type(e).__name__ + ': ' + str(e)[:120]}\n"
            "    print(json.dumps(out), flush=True)\n"
            "bus.close()\n"
        ),
        encoding="utf-8",
    )

    def _spawn():
        env_c = dict(os.environ)
        env_c["PYTHONDONTWRITEBYTECODE"] = "1"
        p = subprocess.Popen(
            [sys.executable, "-B", str(worker_script), str(db_path), rid, mk_s, fp_s],
            cwd=str(tmp_path),
            env=env_c,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        ready_line = p.stdout.readline()
        assert "ready" in ready_line, f"worker failed to become ready: {ready_line} stderr={p.stderr.read()[-800:]}"
        return p

    def _cmd(p, cmd: str):
        p.stdin.write(cmd + "\n")
        p.stdin.flush()
        line = p.stdout.readline()
        assert line, f"worker closed pipe unexpectedly on {cmd}; stderr={p.stderr.read()[-1000:]}"
        return json.loads(line)

    try:
        rid = bus.http_create_room({"title": "跨进程急停房", "grant_matrix_message": False})["room_id"]
        mk_s, fp_s = _make_member("estop-S")
        _activate(bus, rid, mk_s, fp_s)

        p2 = _spawn()
        try:
            # Desktop emergency stop emits emergency_stop_break into interop_timeline.
            # Group chat sending and syncing must remain decoupled and NOT lock.
            ctl.interop.on_emergency_stop()

            c0 = sqlite3.connect(str(db_path))
            try:
                cnt_before = c0.execute("SELECT COUNT(*) FROM room_messages WHERE room_id=?", (rid,)).fetchone()[0]
            finally:
                c0.close()

            r_send = _cmd(p2, "SEND1")
            assert r_send.get("ok") is True, f"group chat send must not be locked by desktop emergency stop, got {r_send}"
            r_sync = _cmd(p2, "SYNC")
            assert r_sync.get("ok") is True, f"group chat sync must not be locked by desktop emergency stop, got {r_sync}"

            c1 = sqlite3.connect(str(db_path))
            try:
                cnt_after = c1.execute("SELECT COUNT(*) FROM room_messages WHERE room_id=?", (rid,)).fetchone()[0]
            finally:
                c1.close()
            assert cnt_after == cnt_before + 1, "expected group chat message to persist normally"

            # Stale emergency_stopped_at in DB from older builds must also clear on fresh RoomBus startup.
            c_set = sqlite3.connect(str(db_path), timeout=15.0)
            try:
                c_set.execute("UPDATE room_control_state SET emergency_stopped_at=? WHERE id=1", (time.time(),))
                c_set.commit()
            finally:
                c_set.close()

            r_still_open = _cmd(p2, "SEND2_DECOUPLED")
            assert r_still_open.get("ok") is True, f"P2 must stay unlocked for group chat messaging, got {r_still_open}"
        finally:
            try:
                _cmd(p2, "QUIT")
                p2.wait(timeout=10)
            except Exception:
                p2.kill()

        # Brand new P3 process clears stale room_control_state.emergency_stopped_at and sends normally.
        p3 = _spawn()
        try:
            r_p3 = _cmd(p3, "SEND3_P3_FRESH")
            assert r_p3.get("ok") is True, f"P3 fresh process failed after stale latch cleanup: {r_p3}"
            c_chk = sqlite3.connect(str(db_path))
            try:
                stale_val = c_chk.execute("SELECT emergency_stopped_at FROM room_control_state WHERE id=1").fetchone()[0]
            finally:
                c_chk.close()
            assert stale_val is None, f"expected stale emergency_stopped_at cleared on startup, got {stale_val}"
        finally:
            try:
                _cmd(p3, "QUIT")
                p3.wait(timeout=10)
            except Exception:
                p3.kill()
    finally:
        bus.close()
        close_all_room_buses()
        _close_it(ctl)


def test_rate_limits_and_delegation_hourly_cap_separate_from_chat(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coordination.db"))
    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, coordination_db_path=tmp_path / "coordination.db")
    with ctl.interop._tx():
        pass
    db_path = ctl.interop.db_path
    t = [50_000_000.0]
    bus = RoomBus(ctl, state=state, db_path=db_path, start_daemon=False, clock=lambda: t[0])

    try:
        # (a) Burst exceeds token bucket -> RATE_LIMITED with positive retry_after_ms.
        rid1 = bus.http_create_room({"title": "限速房1", "grant_matrix_message": False})["room_id"]
        mk_s, fp_s = _make_member("rl-S")
        _activate(bus, rid1, mk_s, fp_s)
        got_rate_limit = None
        for i in range(16):
            try:
                bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid1, text=f"burst-{i}", client_msg_id=f"burst-{i}")
            except RoomError as e:
                got_rate_limit = e
                break
        assert got_rate_limit is not None and got_rate_limit.code == "RATE_LIMITED", f"expected RATE_LIMITED burst, got {got_rate_limit}"
        assert isinstance(got_rate_limit.retry_after_ms, int) and got_rate_limit.retry_after_ms > 0

        # (b) 15 consecutive plain chat messages all succeed when paced (chat NOT limited by old max_chain_messages=10).
        for i in range(15):
            t[0] += 4.0
            r = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid1, text=f"plain-chat-{i}", msg_type="chat", client_msg_id=f"chat15-{i}")
            assert r["ok"] is True and r.get("msg_type") == "chat"

        # (c) 21st delegation per hour -> DELEGATION_QUOTA_EXCEEDED, survives process restart via room_rate_buckets.
        rid2 = bus.http_create_room({"title": "委派配额房", "grant_matrix_message": False})["room_id"]
        mk_t, fp_t = _make_member("rl-T")
        _activate(bus, rid2, mk_t, fp_t)
        _activate(bus, rid2, mk_s, fp_s)
        _set_edge(bus, fp_s, fp_t, "delegate")
        with bus._tx() as conn:
            conn.execute("UPDATE interop_policy SET delegate=1 WHERE id=1")

        t_hr = [80_000_000.0]
        bus.clock = lambda: t_hr[0]
        for i in range(20):
            t_hr[0] += 61.0  # recover send token & reset 60s room_send window while staying inside 3600s window (20*61=1220 < 3600)
            r = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid2, text=f"delegation-{i}", msg_type="delegate", target_member_keys=[mk_t], deadline_s=300)
            assert r["ok"] is True, f"delegation {i+1} should succeed, got {r}"

        t_hr[0] += 61.0
        _assert_err("DELEGATION_QUOTA_EXCEEDED", bus.send, member_key=mk_s, node_fp=fp_s, room_id=rid2, text="delegation-20-over-cap", msg_type="delegate", target_member_keys=[mk_t], deadline_s=300)

        # Restart: brand-new RoomBus instance in a separate child process with the same simulated clock.
        worker = tmp_path / "quota_restart_worker.py"
        worker.write_text(
            (
                "import sys, json\n"
                f"sys.path.insert(0, {REPO_SRC!r})\n"
                "from open_computeruse.room_bus import RoomBus, RoomError\n"
                "bus = RoomBus(None, db_path=sys.argv[1], start_daemon=False, clock=lambda: float(sys.argv[6]))\n"
                "try:\n"
                "    r = bus.send(member_key=sys.argv[2], node_fp=sys.argv[3], room_id=sys.argv[4], text='delegation-after-restart', msg_type='delegate', target_member_keys=[sys.argv[5]], deadline_s=300)\n"
                "    print(json.dumps({'ok': r.get('ok'), 'code': None}))\n"
                "except RoomError as e:\n"
                "    print(json.dumps({'ok': False, 'code': e.code}))\n"
                "finally:\n"
                "    bus.close()\n"
            ),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, "-B", str(worker), str(db_path), mk_s, fp_s, rid2, mk_t, str(t_hr[0] + 1.0)],
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, proc.stderr
        last_line = proc.stdout.strip().splitlines()[-1]
        out_j = json.loads(last_line)
        assert out_j.get("code") == "DELEGATION_QUOTA_EXCEEDED", f"hourly delegation count reset after restart! got {out_j}"
    finally:
        bus.close()
        close_all_room_buses()
        _close_it(ctl)


def test_secret_morphology_blocked_and_never_persisted(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "密钥拦截房", "grant_matrix_message": False})["room_id"]
    mk_s, fp_s = _make_member("sec-S")
    _activate(bus, rid, mk_s, fp_s)

    samples = [
        ("-----BEGIN PRIVATE KEY-----\nMIIFakeUniqueMarkerQWERTY12345XYZ\n-----END PRIVATE KEY-----", b"FakeUniqueMarkerQWERTY12345XYZ"),
        ("sk-FakeUniqueSkMarkerABCDEF1234567890", b"FakeUniqueSkMarkerABCDEF1234567890"),
        ("ghp_FakeGhPatUniqueMarker98765abcdef", b"FakeGhPatUniqueMarker98765abcdef"),
    ]
    for body, _marker in samples:
        _assert_err("SECRET_PATTERN_BLOCKED", bus.send, member_key=mk_s, node_fp=fp_s, room_id=rid, text=body)
    # Also block via local_user HTTP room/post path? Spec says room_send.text; also verify bus.send after valid baseline still works.
    ok = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="正常安全消息对照组")
    assert ok["ok"] is True

    # Close all connections cleanly so SQLite files on disk hold final state.
    bus.close()
    _close_it(env["ctl"])
    close_all_room_buses()

    db_path = pathlib.Path(str(env["db"]))
    targets = [db_path, pathlib.Path(str(db_path) + "-wal"), pathlib.Path(str(db_path) + "-shm")]
    raw_blobs = []
    for tp in targets:
        if tp.exists():
            raw_blobs.append(tp.read_bytes())
    combined = b"".join(raw_blobs)

    for _body, marker in samples:
        hits = combined.count(marker)
        assert hits == 0, f"secret substring {marker!r} found {hits} times in raw SQLite bytes (db/wal/shm)!"

    # Also check table rows via read-only fresh connection.
    rc = sqlite3.connect(str(db_path))
    try:
        rm_rows = rc.execute("SELECT text FROM room_messages").fetchall()
        tl_rows = rc.execute("SELECT * FROM interop_timeline").fetchall() if rc.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='interop_timeline'").fetchone() else []
        for _body, marker in samples:
            mstr = marker.decode("ascii")
            assert all(mstr not in (r[0] or "") for r in rm_rows)
            assert all(mstr not in " ".join(str(x or '') for x in r) for r in tl_rows)
    finally:
        rc.close()


def test_sync_latency_under_100k_history_p95(tmp_path, monkeypatch):
    """P1 perf baseline: 100k history rows in one room -> agent_sync P95 < 150ms on local machine."""
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coordination.db"))
    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, coordination_db_path=tmp_path / "coordination.db")
    with ctl.interop._tx():
        pass
    bus = RoomBus(ctl, state=state, db_path=ctl.interop.db_path, start_daemon=False)
    try:
        rid = bus.http_create_room({"title": "十万历史性能基准", "grant_matrix_message": False})["room_id"]
        mk_s, fp_s = _make_member("perf-S")
        _activate(bus, rid, mk_s, fp_s)
        fake_t = 9_000_000.0
        with bus._tx() as conn:
            rows = [
                (f"perfmsg-{i:06d}", rid, mk_s, f"历史消息正文第{i}号：用于压测增量游标查询与上下文窗口组装。", fake_t + i)
                for i in range(100_000)
            ]
            conn.executemany(
                "INSERT INTO room_messages (id, room_id, sender_member_key, sender_kind, msg_type, visibility, text, created_at) "
                "VALUES (?, ?, ?, 'agent', 'chat', 'room', ?, ?)",
                rows,
            )
            max_seq = int(conn.execute("SELECT MAX(seq) FROM room_messages WHERE room_id=?", (rid,)).fetchone()[0])
            conn.execute("UPDATE room_meta SET last_seq=? WHERE room_id=?", (max_seq, rid))
            conn.execute("UPDATE room_members SET agent_acked_seq=?, last_delivered_seq=? WHERE room_id=? AND member_key=?", (max_seq - 60, max_seq - 60, rid, mk_s))

        times = []
        cur = max_seq - 60
        for k in range(30):
            # Keep advancing ack so each call fetches fresh delta and builds context_bundle.
            t0 = time.perf_counter()
            out = bus.sync(member_key=mk_s, node_fp=fp_s, room_id=rid, after_seq=cur, limit=50, include_context=True, context_token_budget=2000)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            times.append(dt_ms)
            assert out["ok"] is True and len(out["messages"]) > 0
            cur = max(int(m["seq"]) for m in out["messages"])
            bus.sync(member_key=mk_s, node_fp=fp_s, room_id=rid, acks={rid: cur}, limit=5, include_context=False)
            # If near the end of 100k rows, jump back by acking less? Simply reset agent_acked_seq back for next batch window:
            if cur > max_seq - 55:
                with bus._tx() as conn:
                    conn.execute("UPDATE room_members SET agent_acked_seq=?, last_delivered_seq=? WHERE room_id=? AND member_key=?",
                                 (max_seq - 60, max_seq - 60, rid, mk_s))
                cur = max_seq - 60
        times_sorted = sorted(times)
        p95 = times_sorted[int(len(times_sorted) * 0.95) - 1]
        assert p95 < 150.0, f"agent_sync P95 with 100k history rows = {p95:.2f}ms (>= 150ms CI cap); times={times_sorted}"
    finally:
        bus.close()
        close_all_room_buses()
        _close_it(ctl)
