"""P1 room sync contracts: keyset cursors, ack clamping, offline durability, concurrency, idempotency."""
from __future__ import annotations

import concurrent.futures
import os
import pathlib
import sqlite3
import subprocess
import sys
import time

import pytest

from open_computeruse.core import Controls
from open_computeruse.interop import fingerprint_from_credential_material
from open_computeruse.room_bus import RoomBus, RoomError, close_all_room_buses, ensure_schema
from open_computeruse.state import LocalState

REPO_SRC = str(pathlib.Path(__file__).resolve().parents[1] / "src")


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
    import hashlib
    digest = hashlib.sha256(f"room-bus-test:{tag}".encode("utf-8")).hexdigest()
    fp = fingerprint_from_credential_material(f"bearer:{digest}")
    return f"cred:{fp}", fp


def _set_edge(bus: RoomBus, src_fp: str, dst_fp: str, level: str) -> None:
    with bus._tx() as conn:
        conn.execute(
            "INSERT INTO interop_matrix (commander_fp, target_fp, level, risk_acknowledged, approved_at, approved_by) "
            "VALUES (?, ?, ?, 1, ?, 'test') "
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
    # Local user direct add activates target and opens real message matrix edges with room members.
    bus.manage(_local_user_actor=True, action="invite", room_id=room_id, member_ref=mk)
    _bind_fp(bus, mk, fp)


def _connect(db_path) -> sqlite3.Connection:
    return sqlite3.connect(str(db_path), timeout=20.0)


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


def test_slow_room_cursor_not_skipped_by_fast_room(env):
    bus: RoomBus = env["bus"]
    r_a = bus.http_create_room({"title": "慢房 A", "instance_refs": []})["room_id"]
    r_b = bus.http_create_room({"title": "快房 B", "instance_refs": []})["room_id"]
    mk_m, fp_m = _make_member("slow-fast-M")
    mk_s, fp_s = _make_member("slow-fast-S")
    for rid in (r_a, r_b):
        _activate(bus, rid, mk_m, fp_m)
        _activate(bus, rid, mk_s, fp_s)
        _set_edge(bus, fp_s, fp_m, "message")
        _set_edge(bus, fp_m, fp_s, "message")

    # Clear baseline deliveries for M in both rooms so both start acked at their current watermark.
    s0 = bus.sync(member_key=mk_m, node_fp=fp_m, limit=200, include_context=False)
    ack_map = {}
    for rid in (r_a, r_b):
        seqs = [int(m["seq"]) for m in s0["messages"] if m["room_id"] == rid]
        ack_map[rid] = max(seqs) if seqs else 0
    # Set M's ack in room A to just before our target message, and in room B far ahead (seq=9000 equivalent).
    s_msg = bus.send(member_key=mk_s, node_fp=fp_s, room_id=r_a, text="slow-room-target-at-1000")
    seq_a = int(s_msg["seq"])
    fast_room_acked = seq_a + 8000  # e.g. 9000-equivalent high watermark in fast room B

    # Also create 9000-level high ack marker in room B and set M's per-room acks.
    with bus._tx() as conn:
        # Put a real dummy row in B at high seq? Not needed: acked_seq in B just needs to be higher than seq_a.
        conn.execute("UPDATE room_members SET agent_acked_seq=?, last_delivered_seq=? WHERE room_id=? AND member_key=?",
                     (seq_a - 1, seq_a - 1, r_a, mk_m))
        conn.execute("UPDATE room_members SET agent_acked_seq=?, last_delivered_seq=? WHERE room_id=? AND member_key=?",
                     (fast_room_acked, fast_room_acked, r_b, mk_m))

    # Omit after_seq: server must resume per-room (slow room A must deliver its unacked message).
    out = bus.sync(member_key=mk_m, node_fp=fp_m, limit=50, include_context=True)
    ids = [m["id"] for m in out["messages"]]
    assert s_msg["message_id"] in ids, f"slow room message skipped! messages={out['messages']}"
    assert any(m["room_id"] == r_a and int(m["seq"]) == seq_a for m in out["messages"])


def test_keyset_pagination_under_concurrent_ack(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "分页测试房", "instance_refs": []})["room_id"]
    mk_s, fp_s = _make_member("pg-S")
    mk_t, fp_t = _make_member("pg-T")
    _activate(bus, rid, mk_s, fp_s)
    _activate(bus, rid, mk_t, fp_t)
    _set_edge(bus, fp_s, fp_t, "message")
    _set_edge(bus, fp_t, fp_s, "message")

    # Drain and ack baseline system messages.
    s0 = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, limit=200, include_context=False)
    base_cursor = int(s0["next_cursor"])
    if s0["messages"]:
        base_cursor = max(base_cursor, max(int(m["seq"]) for m in s0["messages"]))
        bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, acks={rid: base_cursor}, limit=10, include_context=False)

    expected_texts = [f"keyset-page-msg-{i:03d}" for i in range(65)]
    fake_t = [1_000_000.0]
    bus.clock = lambda: fake_t[0]
    for i, t in enumerate(expected_texts):
        fake_t[0] += 5.0
        bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text=t, client_msg_id=f"pg-{i}")

    seen_texts: list[str] = []
    seen_ids: set[str] = set()
    cursor = base_cursor
    for _round in range(12):
        # Use after_seq=next_cursor from previous page (combined with concurrent ack of delivered page).
        out = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, after_seq=cursor, limit=20, include_context=False)
        assert out["ok"] is True
        batch = out["messages"]
        for m in batch:
            if m["text"] in expected_texts:
                assert m["id"] not in seen_ids, f"duplicate message delivered: {m['id']}"
                seen_ids.add(m["id"])
                seen_texts.append(m["text"])
        if not out["has_more"]:
            break
        assert batch, "has_more=True must deliver progress rows"
        max_delivered = max(int(m["seq"]) for m in batch)
        # Concurrent ack of page before requesting next page using after_seq=next_cursor.
        bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, acks={rid: max_delivered}, limit=10, include_context=False)
        cursor = int(out["next_cursor"])

    assert sorted(seen_texts) == sorted(expected_texts), (
        f"expected 65 unique messages, got {len(seen_texts)} total / {len(set(seen_texts))} unique"
    )


def test_ack_clamped_to_last_delivered_seq(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "ack钳制房", "instance_refs": []})["room_id"]
    mk_s, fp_s = _make_member("ack-S")
    mk_t, fp_t = _make_member("ack-T")
    _activate(bus, rid, mk_s, fp_s)
    _activate(bus, rid, mk_t, fp_t)
    _set_edge(bus, fp_s, fp_t, "message")
    _set_edge(bus, fp_t, fp_s, "message")

    # Drain baseline and ack.
    s0 = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, limit=200, include_context=False)
    if s0["messages"]:
        bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, acks={rid: max(int(m["seq"]) for m in s0["messages"])}, limit=10, include_context=False)

    fake_t = [2_000_000.0]
    bus.clock = lambda: fake_t[0]
    for i in range(5):
        fake_t[0] += 5.0
        bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text=f"ack-test-body-{i}")

    s1 = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, limit=2, include_context=False)
    delivered_seqs = [int(m["seq"]) for m in s1["messages"]]
    assert len(delivered_seqs) == 2, f"expected 2 delivered messages, got {len(delivered_seqs)}"
    last_delivered = max(delivered_seqs)

    # Try to ack way beyond delivered messages (999999) via acks and ack_up_to_seq.
    bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, acks={rid: 999999}, limit=10, include_context=False)
    c = _connect(env["db"])
    try:
        row = c.execute("SELECT agent_acked_seq, last_delivered_seq FROM room_members WHERE room_id=? AND member_key=?", (rid, mk_t)).fetchone()
    finally:
        c.close()
    assert int(row[0]) == last_delivered
    assert int(row[1]) > int(row[0])

    # Messages 0 and 1 WERE already delivered in s1, so clamping ACK to last_delivered legitimately acks 0 and 1;
    # crucially, messages 2, 3, 4 were NEVER delivered yet, so an unclamped 999999 ACK would have swallowed them!
    # Their survival proves ACK was clamped to last_delivered_seq instead of 999999.
    rest = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, limit=50, include_context=False)
    rest_texts = [m["text"] for m in rest["messages"]]
    for i in (2, 3, 4):
        assert f"ack-test-body-{i}" in rest_texts, f"undelivered message {i} was wrongly swallowed by ACK!"



def test_offline_survives_300s_and_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coordination.db"))
    state = LocalState(tmp_path)
    state.initialize()
    ctl0 = Controls(state, coordination_db_path=tmp_path / "coordination.db")
    with ctl0.interop._lock:
        ctl0.interop._ensure_conn_locked()
    db_path = ctl0.interop.db_path
    t0 = [10_000_000.0]
    b1 = RoomBus(ctl0, state=state, db_path=db_path, start_daemon=False, clock=lambda: t0[0])
    b2 = b3 = None
    ctl1 = ctl2 = None
    try:
        rid = b1.http_create_room({"title": "离线重启房", "instance_refs": []})["room_id"]
        mk_s, fp_s = _make_member("off-S")
        mk_r, fp_r = _make_member("off-R")
        _activate(b1, rid, mk_s, fp_s)
        # Add R to room without R ever syncing (offline).
        b1.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_r)
        _bind_fp(b1, mk_r, fp_r, now=t0[0])
        _set_edge(b1, fp_s, fp_r, "message")
        # Ensure R's membership epoch/floor and matrix visibility is established, then set last_seen far in past.
        with b1._tx() as conn:
            conn.execute("UPDATE room_members SET last_delivered_seq=0, agent_acked_seq=0 WHERE room_id=? AND member_key=?", (rid, mk_r))

        exact_body = "离线持久化正文：含 emoji 🚀、中文标点，以及精确空格  End."
        sent = b1.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text=exact_body, client_msg_id="off-persist-1")
        assert sent["ok"] is True

        # Advance simulated clock by 3600s (>300s and >old 300s session timeout).
        t0[0] += 3600.0
        b1.close()
        _close_it(ctl0)

        # Brand-new RoomBus instance (simulating process restart) without after_seq.
        ctl1 = Controls(state, coordination_db_path=tmp_path / "coordination.db")
        b2 = RoomBus(ctl1, state=state, db_path=db_path, start_daemon=False, clock=lambda: t0[0])
        got = b2.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, limit=50, include_context=False)
        found = [m for m in got["messages"] if m["text"] == exact_body]
        assert len(found) == 1, f"expected exact message after restart+3600s, got {got['messages']}"

        # Ack it and pull again -> must not be delivered again.
        b2.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, acks={rid: found[0]["seq"]}, limit=50, include_context=False)
        after_ack = b2.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, limit=50, include_context=False)
        assert all(m["text"] != exact_body for m in after_ack["messages"]), "acked message redelivered!"

        # Send another message for R, close without ACK, restart again -> must still be delivered.
        exact_body_2 = "离线未ack重启仍须收到第二条"
        b2.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text=exact_body_2)
        t0[0] += 400.0
        b2.close()
        _close_it(ctl1)

        ctl2 = Controls(state, coordination_db_path=tmp_path / "coordination.db")
        b3 = RoomBus(ctl2, state=state, db_path=db_path, start_daemon=False, clock=lambda: t0[0])
        got3 = b3.sync(member_key=mk_r, node_fp=fp_r, room_id=rid, limit=50, include_context=False)
        assert any(m["text"] == exact_body_2 for m in got3["messages"])
    finally:
        for b in (b1, b2, b3):
            if b is not None:
                b.close()
        close_all_room_buses()
        for c in (ctl0, ctl1, ctl2):
            _close_it(c)


def test_offline_unacked_survives_global_trim(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "保留清理双条件保护", "instance_refs": []})["room_id"]
    mk_s, fp_s = _make_member("prune-S")
    mk_t, fp_t = _make_member("prune-T-online")
    mk_off, fp_off = _make_member("prune-Offline")
    _activate(bus, rid, mk_s, fp_s)
    _activate(bus, rid, mk_t, fp_t)
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_off)
    _bind_fp(bus, mk_off, fp_off)
    _set_edge(bus, fp_s, fp_t, "message")
    _set_edge(bus, fp_s, fp_off, "message")

    fake_now = 1_700_000_000.0
    bus.clock = lambda: fake_now

    # Insert 2050 expired (10 days old) room-broadcast history messages and have BOTH active members ack them.
    with bus._tx() as conn:
        for i in range(2050):
            conn.execute(
                "INSERT INTO room_messages (id, room_id, sender_member_key, sender_kind, msg_type, visibility, text, created_at) "
                "VALUES (?, ?, ?, 'agent', 'chat', 'room', ?, ?)",
                (f"bulkmsg-{i:05d}", rid, mk_s, f"bulk-prunable-{i}", fake_now - 10 * 86400.0),
            )
        max_bulk_seq = int(conn.execute("SELECT MAX(seq) AS m FROM room_messages WHERE room_id=? AND id LIKE 'bulkmsg-%'", (rid,)).fetchone()["m"])
        conn.execute("UPDATE room_members SET agent_acked_seq=?, last_delivered_seq=? WHERE room_id=?", (max_bulk_seq, max_bulk_seq, rid))
        conn.execute("UPDATE room_meta SET last_seq=? WHERE room_id=?", (max_bulk_seq, rid))

    # Now send two fresh messages; make one look expired (>7 days) in created_at, and keep BOTH unacked by M_off.
    k_old = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="unacked-expired-target")["message_id"]
    k_recent = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="unacked-recent-target")["message_id"]
    with bus._tx() as conn:
        conn.execute("UPDATE room_messages SET created_at=? WHERE id=?", (fake_now - 9 * 86400.0, k_old))
        # T has read/acked the two new ones too; M_off has NOT acked them (its ack stays at max_bulk_seq).
        conn.execute("UPDATE room_members SET agent_acked_seq=? WHERE room_id=? AND member_key=?", (max_bulk_seq + 10, rid, mk_t))
        conn.execute("UPDATE room_members SET agent_acked_seq=? WHERE room_id=? AND member_key=?", (max_bulk_seq, rid, mk_off))

    # Sanity: >1000 expired messages still remain before explicit prune (send hook already trimmed ~500 in batches of 500).
    c = _connect(env["db"])
    try:
        before_cnt = c.execute("SELECT COUNT(*) FROM room_messages WHERE room_id=? AND created_at < ?", (rid, fake_now - 7 * 86400.0)).fetchone()[0]
        assert before_cnt > 1000, f"expected >1000 expired rows, got {before_cnt}"
    finally:
        c.close()

    total_deleted = 0
    for _ in range(20):
        res = bus.prune_retention(now=fake_now)
        total_deleted += int(res["deleted_messages"])
        if int(res["deleted_messages"]) == 0:
            break
    assert total_deleted >= 1500, f"expected mass pruning of acked expired history, got {total_deleted}"

    c = _connect(env["db"])
    try:
        assert c.execute("SELECT COUNT(*) FROM room_messages WHERE id=?", (k_old,)).fetchone()[0] == 1, "expired-but-unacked message was deleted!"
        assert c.execute("SELECT COUNT(*) FROM room_messages WHERE id=?", (k_recent,)).fetchone()[0] == 1, "in-retention unacked message was deleted!"
        rem_bulk = c.execute("SELECT COUNT(*) FROM room_messages WHERE id LIKE 'bulkmsg-%'").fetchone()[0]
        assert rem_bulk == 0, f"acked expired bulk messages should be pruned, remaining={rem_bulk}"
    finally:
        c.close()


def test_concurrent_4_writers_no_seq_gap_loss(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coordination.db"))
    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, coordination_db_path=tmp_path / "coordination.db")
    with ctl.interop._tx():
        pass
    db_path = ctl.interop.db_path
    bus = RoomBus(ctl, state=state, db_path=db_path, start_daemon=False)

    try:
        rid = bus.http_create_room({"title": "并发4写者压测房", "instance_refs": []})["room_id"]
        writers = [_make_member(f"w-{i}") for i in range(4)]
        for mk, fp in writers:
            _activate(bus, rid, mk, fp)
        # Matrix edges among all writers so broadcast is allowed under all_required mode.
        mk_c, fp_c = _make_member("consumer-0")
        _activate(bus, rid, mk_c, fp_c)
        for i in range(4):
            for j in range(4):
                if i != j:
                    _set_edge(bus, writers[i][1], writers[j][1], "message")
            _set_edge(bus, fp_c, writers[i][1], "message")
            _set_edge(bus, writers[i][1], fp_c, "message")

        script_path = tmp_path / "concurrent_writer_worker.py"
        script_path.write_text(
            (
                "import sys, time\n"
                f"sys.path.insert(0, {REPO_SRC!r})\n"
                "from open_computeruse.room_bus import RoomBus\n"
                "db_path, room_id, mk, fp, wid, count = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]), int(sys.argv[6])\n"
                "bus = RoomBus(None, db_path=db_path, start_daemon=False)\n"
                "fake_now = [time.time()]\n"
                "bus.clock = lambda: fake_now[0]\n"
                "sent = 0\n"
                "try:\n"
                "    for i in range(count):\n"
                "        for attempt in range(300):\n"
                "            try:\n"
                "                fake_now[0] += 6.0\n"
                "                bus.send(member_key=mk, node_fp=fp, room_id=room_id, text=f'w{wid}-msg-{i}', client_msg_id=f'w{wid}-{i}')\n"
                "                sent += 1\n"
                "                break\n"
                "            except Exception as e:\n"
                "                code = getattr(e, 'code', '')\n"
                "                if code in ('RATE_LIMITED', 'ROOM_RATE_LIMITED', 'TOOL_RATE_LIMITED'):\n"
                "                    fake_now[0] += 120.0\n"
                "                    time.sleep(0.005)\n"
                "                    continue\n"
                "                raise\n"
                "    print(f'SENT_OK={sent}')\n"
                "finally:\n"
                "    bus.close()\n"
            ),
            encoding="utf-8",
        )

        env_child = dict(os.environ)
        env_child["PYTHONDONTWRITEBYTECODE"] = "1"
        env_child["GEMINI_MCP_STATE_DIR"] = str(tmp_path / "child_state")
        procs = []
        for i, (mk, fp) in enumerate(writers):
            p = subprocess.Popen(
                [sys.executable, "-B", str(script_path), str(db_path), rid, mk, fp, str(i), "300"],
                cwd=str(tmp_path),
                env=env_child,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            procs.append(p)

        for p in procs:
            out, err = p.communicate(timeout=150)
            assert p.returncode == 0, f"writer crashed rc={p.returncode}: stderr={err[-1500:]}"
            assert "SENT_OK=300" in out, f"unexpected stdout: {out} stderr={err[-500:]}"

        c = _connect(db_path)
        try:
            rows = c.execute(
                "SELECT seq, sender_member_key, text FROM room_messages WHERE room_id=? AND sender_kind != 'system' ORDER BY seq ASC",
                (rid,),
            ).fetchall()
            seqs = [int(r[0]) for r in rows]
            assert len(seqs) == 1200, f"expected 1200 writer messages, got {len(seqs)}"
            assert len(set(seqs)) == 1200, "duplicate seq found"
            assert seqs == sorted(seqs)
            for i in range(4):
                cnt_w = sum(1 for r in rows if r[1] == writers[i][0])
                assert cnt_w == 300, f"writer {i} lost messages: {cnt_w}"
            texts = {r[2] for r in rows}
            assert len(texts) == 1200

            # Consumer side continuously syncs and acks -> receives all 1200.
        finally:
            c.close()

        seen_c: set[str] = set()
        bus.clock = lambda: time.time() + 3600 * 24
        for _ in range(40):
            o = bus.sync(member_key=mk_c, node_fp=fp_c, room_id=rid, limit=200, include_context=False)
            for m in o["messages"]:
                if m["text"].startswith("w"):
                    seen_c.add(m["text"])
            if o["messages"]:
                mx = max(int(m["seq"]) for m in o["messages"])
                bus.sync(member_key=mk_c, node_fp=fp_c, room_id=rid, acks={rid: mx}, limit=5, include_context=False)
            if not o["has_more"] and len(seen_c) >= 1200:
                break
        assert len(seen_c) == 1200, f"consumer pulled {len(seen_c)}/1200"
    finally:
        bus.close()
        close_all_room_buses()
        _close_it(ctl)


def test_client_msg_id_idempotency_and_conflict(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "幂等测试房", "instance_refs": []})["room_id"]
    mk_s, fp_s = _make_member("idem-S")
    mk_t, fp_t = _make_member("idem-T")
    _activate(bus, rid, mk_s, fp_s)
    _activate(bus, rid, mk_t, fp_t)
    _set_edge(bus, fp_s, fp_t, "message")
    _set_edge(bus, fp_t, fp_s, "message")

    ctl, state, db = env["ctl"], env["state"], env["db"]

    def _one(i):
        b = RoomBus(ctl, state=state, db_path=db, start_daemon=False)
        try:
            return b.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="幂等正文内容", client_msg_id="dup-key-42")
        finally:
            b.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        results = list(ex.map(_one, range(10)))

    assert all(r["ok"] for r in results)
    msg_ids = {r["message_id"] for r in results}
    assert len(msg_ids) == 1, f"expected single message_id, got {msg_ids}"
    dedup_count = sum(1 for r in results if r.get("deduplicated"))
    assert dedup_count == 9, f"expected 9 deduplicated responses, got {dedup_count}: {[r.get('deduplicated') for r in results]}"

    c = _connect(db)
    try:
        rows = c.execute("SELECT id, seq FROM room_messages WHERE room_id=? AND sender_member_key=? AND text=?",
                         (rid, mk_s, "幂等正文内容")).fetchall()
        assert len(rows) == 1, f"expected 1 row in room_messages, found {len(rows)}"
    finally:
        c.close()

    with pytest.raises(RoomError) as ei:
        bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="不同正文", client_msg_id="dup-key-42")
    assert ei.value.code == "IDEMPOTENCY_PAYLOAD_MISMATCH"


def test_reply_inserts_new_row_and_broadcast_reply_visible(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "广播回复测试", "instance_refs": []})["room_id"]
    agents = [_make_member(f"reply-agent-{i}") for i in range(3)]
    for mk, fp in agents:
        _activate(bus, rid, mk, fp)
    for i in range(3):
        for j in range(3):
            if i != j:
                _set_edge(bus, agents[i][1], agents[j][1], "message")

    from open_computeruse.room_admin import room_admin_dispatch
    st, payload = room_admin_dispatch("room/post", {"room_id": rid, "text": "用户广播：请大家各自回复进度"}, controls=env["ctl"], state=env["state"])
    assert st == 200 and payload.get("ok") is True, payload
    user_msg_id = payload.get("message_id") or payload.get("id")

    c = _connect(env["db"])
    try:
        if not user_msg_id:
            user_msg_id = c.execute("SELECT id FROM room_messages WHERE room_id=? AND sender_kind='local_user' ORDER BY seq DESC LIMIT 1", (rid,)).fetchone()[0]
        before_n = c.execute("SELECT COUNT(*) FROM room_messages WHERE room_id=?", (rid,)).fetchone()[0]
    finally:
        c.close()

    replies = []
    for i, (mk, fp) in enumerate(agents):
        r = bus.send(member_key=mk, node_fp=fp, room_id=rid, text=f"Agent {i} 的完整回复正文", reply_to_message_id=user_msg_id)
        assert r["ok"] is True
        replies.append(r["message_id"])
    assert len(set(replies)) == 3

    c = _connect(env["db"])
    try:
        after_n = c.execute("SELECT COUNT(*) FROM room_messages WHERE room_id=?", (rid,)).fetchone()[0]
        assert after_n == before_n + 3, f"expected 3 new rows in room_messages, delta={after_n - before_n}"
    finally:
        c.close()

    st2, p2 = room_admin_dispatch("room/messages", {"room_id": rid, "limit": 100}, controls=env["ctl"], state=env["state"])
    assert st2 == 200 and p2.get("ok") is True
    msgs = p2.get("messages") or []
    for i in range(3):
        assert any(m.get("text") == f"Agent {i} 的完整回复正文" for m in msgs), f"user view missing full reply {i}"


def test_task_timeout_decoupled_from_message_and_late_result(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "委派超时解耦", "instance_refs": []})["room_id"]
    mk_s, fp_s = _make_member("task-S")
    mk_t, fp_t = _make_member("task-T")
    _activate(bus, rid, mk_s, fp_s)
    _activate(bus, rid, mk_t, fp_t)
    _set_edge(bus, fp_s, fp_t, "delegate")
    _set_edge(bus, fp_t, fp_s, "message")
    with bus._tx() as conn:
        conn.execute("UPDATE interop_policy SET delegate=1 WHERE id=1")

    fake_now = [5_000_000.0]
    bus.clock = lambda: fake_now[0]
    d = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="请在 3 秒内完成委派任务", msg_type="delegate", target_member_keys=[mk_t], deadline_s=3)
    assert d["ok"] is True and d["msg_type"] == "delegate"
    del_msg_id = d["message_id"]

    got_t = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, limit=50, include_context=False)
    assert any(m["id"] == del_msg_id for m in got_t["messages"]), "delegation message not visible to assignee"

    fake_now[0] += 5.0
    bus.expire_tasks(now=fake_now[0])
    c = _connect(env["db"])
    try:
        st_row = c.execute("SELECT state FROM room_task_states WHERE message_id=? AND assignee_member_key=?", (del_msg_id, mk_t)).fetchone()
        assert st_row is not None and st_row[0] == "timed_out", f"expected timed_out, got {st_row}"
        txt_row = c.execute("SELECT text, msg_type FROM room_messages WHERE id=?", (del_msg_id,)).fetchone()
        assert txt_row[0] == "请在 3 秒内完成委派任务" and txt_row[1] == "delegate"
    finally:
        c.close()

    late = bus.send(member_key=mk_t, node_fp=fp_t, room_id=rid, text="迟到的交付结果", reply_to_message_id=del_msg_id)
    assert late["ok"] is True
    assert late.get("late") is True
    assert late.get("msg_type") == "result"



# ---------------------------------------------------------------------------
# §5.2.3.G One-click group-creation & auto-grant matrix contracts (P1 direct)
# ---------------------------------------------------------------------------

import hashlib as _hashlib
import json as _json
from open_computeruse import instance_identity as _ii
from open_computeruse.instance_identity import instance_http_scope as _inst_http_scope


def _hex_profile(tag: str) -> str:
    return _hashlib.sha256(f"room-profile:{tag}".encode("utf-8")).hexdigest()


def _write_profile_meta(db_path: pathlib.Path, kind: str, profile: str, alias: str, extra: dict | None = None) -> pathlib.Path:
    if kind == "antigravity":
        folder = db_path.parent / "antigravity-profiles"
    else:
        folder = db_path.parent / "agent-profiles" / kind
    folder.mkdir(parents=True, exist_ok=True)
    rec = folder / f"{profile}.json"
    body = {"kind": kind, "alias": alias}
    if extra:
        body.update(extra)
    rec.write_text(_json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return rec


def _edge_level(conn: sqlite3.Connection, src: str, dst: str):
    r = conn.execute("SELECT level, approved_by FROM interop_matrix WHERE commander_fp=? AND target_fp=?", (src, dst)).fetchone()
    return (r[0], r[1]) if r is not None else (None, None)


def _insert_queued_p2p_message(conn: sqlite3.Connection) -> str:
    cols = conn.execute("PRAGMA table_info(interop_messages)").fetchall()
    data: dict = {}
    for col in cols:
        name = col["name"]
        if col["pk"]:
            continue
        data[name] = None
    defaults = {
        "id": "pm_queued_test_1",
        "message_id": "pm_queued_test_1",
        "sender_fp": "a" * 64,
        "from_fp": "a" * 64,
        "recipient_fp": "b" * 64,
        "target_fp": "b" * 64,
        "to_fp": "b" * 64,
        "from_agent": "test-A",
        "to_agent": "test-B",
        "text": "历史 P2P 排队消息",
        "body": "历史 P2P 排队消息",
        "content": "历史 P2P 排队消息",
        "status": "queued",
        "created_at": 1700000000.0,
        "updated_at": 1700000000.0,
        "ts": 1700000000.0,
        "priority": 0,
    }
    for k, v in defaults.items():
        if k in data:
            data[k] = v
    pk_names = [col["name"] for col in cols if col["pk"]]
    if pk_names:
        data[pk_names[0]] = "pm_queued_test_1"
    if "delivery_status" in data:
        data["delivery_status"] = "queued"
    # Fill NOT NULL columns lacking defaults with sensible type defaults
    for col in cols:
        name = col["name"]
        if col["pk"]:
            continue
        if data[name] is None and col["notnull"]:
            ctype = (col["type"] or "").upper()
            data[name] = 0 if ("INT" in ctype or "REAL" in ctype) else "x"
    col_names = [k for k in data if data[k] is not None or True]
    # Only keep columns that are valid table columns
    valid_cols = [col["name"] for col in cols if col["name"] in data]
    placeholders = ",".join("?" for _ in valid_cols)
    conn.execute(
        f"INSERT OR IGNORE INTO interop_messages ({','.join(valid_cols)}) VALUES ({placeholders})",
        tuple(data[k] for k in valid_cols),
    )
    return "pm_queued_test_1"


def test_group_candidate_instances_metadata_and_no_secret_leak(env):
    from open_computeruse.room_admin import room_admin_dispatch
    db_path = pathlib.Path(env["db"])
    pa = _hex_profile("cand-codex-A")
    pb = _hex_profile("cand-ag-B")
    _write_profile_meta(db_path, "codex", pa, "Codex-主号", {"token": "super-secret-cred-abc123", "dir": str(db_path)})
    _write_profile_meta(db_path, "antigravity", pb, "AG-二号")
    # Non-hex filename must be ignored
    bad_dir = db_path.parent / "agent-profiles" / "codex"
    (bad_dir / "not-a-hex.json").write_text('{"kind":"codex","alias":"非法条目"}', encoding="utf-8")

    st, payload = room_admin_dispatch("room/candidate-instances", {}, controls=env["ctl"], state=env["state"])
    assert st == 200 and payload.get("ok") is True, payload
    by_mk = {it["member_key"]: it for it in payload.get("instances", [])}
    assert f"inst:codex:{pa}" in by_mk, by_mk.keys()
    assert f"inst:antigravity:{pb}" in by_mk
    assert by_mk[f"inst:codex:{pa}"]["alias"] == "Codex-主号"
    assert by_mk[f"inst:antigravity:{pb}"]["alias"] == "AG-二号"
    assert by_mk[f"inst:codex:{pa}"]["profile"] == pa
    assert "not-a-hex" not in _json.dumps(payload.get("instances"), ensure_ascii=False)

    ser = _json.dumps(payload, ensure_ascii=False)
    assert "agent-profiles" not in ser
    assert "antigravity-profiles" not in ser
    assert "super-secret-cred-abc123" not in ser
    assert str(db_path.parent) not in ser


def test_group_one_click_create_atomic_matrix_and_no_side_effects(env):
    bus: RoomBus = env["bus"]
    db = env["db"]
    pa, pb, pc = (_hex_profile("grp-A"), _hex_profile("grp-B"), _hex_profile("grp-C"))
    _write_profile_meta(db, "codex", pa, "小C")
    _write_profile_meta(db, "codex", pb, "小B")
    _write_profile_meta(db, "antigravity", pc, "小G")

    fp_a = bus.predict_http_node_fp("codex", pa)
    fp_b = bus.predict_http_node_fp("codex", pb)
    assert fp_a and fp_b

    # Pre-existing manual delegate edge A->B and a queued P2P message
    with bus._tx() as conn:
        conn.execute(
            "INSERT INTO interop_matrix (commander_fp, target_fp, level, risk_acknowledged, approved_at, approved_by) "
            "VALUES (?, ?, 'delegate', 1, ?, 'manual-user') "
            "ON CONFLICT(commander_fp, target_fp) DO UPDATE SET level='delegate', approved_by='manual-user'",
            (fp_a, fp_b, time.time()),
        )
        conn.execute("UPDATE interop_policy SET revision=COALESCE(revision,0)+1 WHERE id=1")
        p2p_id = _insert_queued_p2p_message(conn)
        rev_before = int(conn.execute("SELECT revision FROM interop_policy WHERE id=1").fetchone()[0] or 0)

    c0 = _connect(db)
    try:
        m_before = c0.execute("SELECT COUNT(*) FROM room_meta").fetchone()[0]
        rm_before = c0.execute("SELECT COUNT(*) FROM room_members").fetchone()[0]
        mx_before = c0.execute("SELECT COUNT(*) FROM interop_matrix").fetchone()[0]
    finally:
        c0.close()

    # Invalid instance_refs mixed in -> atomic rollback with zero partial writes
    with pytest.raises(RoomError) as ei:
        bus.http_create_room({
            "instance_refs": [
                {"kind": "codex", "profile": pa},
                {"kind": "not-a-real-kind", "profile": pb},
            ],
        })
    assert ei.value.code == "INVALID_INSTANCE_REF"

    c0 = _connect(db)
    try:
        assert c0.execute("SELECT COUNT(*) FROM room_meta").fetchone()[0] == m_before
        assert c0.execute("SELECT COUNT(*) FROM room_members").fetchone()[0] == rm_before
        assert c0.execute("SELECT COUNT(*) FROM interop_matrix").fetchone()[0] == mx_before
    finally:
        c0.close()

    # Valid one-click group creation (no title passed -> auto title)
    out = bus.http_create_room({
        "instance_refs": [
            {"kind": "codex", "profile": pa},
            {"kind": "codex", "profile": pb},
            {"kind": "antigravity", "profile": pc},
        ],
        "grant_matrix_message": True,
    })
    assert out["ok"] is True
    rid = out["room_id"]
    assert isinstance(out["title"], str) and out["title"].strip()
    assert "小C" in out["title"] or "Codex" in out["title"]

    c = _connect(db)
    try:
        active_mks = [r[0] for r in c.execute("SELECT member_key FROM room_members WHERE room_id=? AND active=1", (rid,)).fetchall()]
        assert sorted(active_mks) == sorted([f"inst:codex:{pa}", f"inst:codex:{pb}", f"inst:antigravity:{pc}"]), active_mks

        mks_in = {f"inst:codex:{pa}", f"inst:codex:{pb}", f"inst:antigravity:{pc}"}
        member_mks = [r[0] for r in c.execute("SELECT member_key FROM room_members WHERE room_id=?", (rid,)).fetchall()]
        # All members in room are our 3 instances (active), matrix pairs cover them via node_fp bindings/predicted
        assert mks_in.issubset(set(member_mks))

        # Check pairwise message edges for all bound node_fps + predicted fps of the 3 members
        fps_per_mk = {}
        for mk in mks_in:
            bound = [r[0] for r in c.execute("SELECT node_fp FROM room_identity_bindings WHERE member_key=?", (mk,)).fetchall()]
            kind, _, prof = mk[5:].partition(":")
            pred = bus.predict_http_node_fp(kind, prof)
            fps_per_mk[mk] = set(bound) | ({pred} if pred else set())
        rank = {"off": 0, "message": 1, "delegate": 2}
        for mk1 in mks_in:
            for mk2 in mks_in:
                if mk1 == mk2:
                    continue
                for f1 in fps_per_mk[mk1]:
                    for f2 in fps_per_mk[mk2]:
                        if f1 != f2:
                            lvl, _ = _edge_level(c, f1, f2)
                            assert rank.get(lvl or "off", 0) >= 1, f"missing message edge {f1}->{f2}: {lvl}"

        # Pre-existing delegate edge A->B NOT downgraded and approved_by unchanged
        lvl_ab, by_ab = _edge_level(c, fp_a, fp_b)
        assert lvl_ab == "delegate" and by_ab == "manual-user", (lvl_ab, by_ab)

        # revision bumped (exactly +1 for the create+grant batch)
        rev_after = int(c.execute("SELECT revision FROM interop_policy WHERE id=1").fetchone()[0] or 0)
        assert rev_after == rev_before + 1, f"revision {rev_before} -> {rev_after}, expected exactly +1"

        # Old queued P2P message untouched
        cols_im = [col[1] for col in c.execute("PRAGMA table_info(interop_messages)").fetchall()]
        pk_col = "id" if "id" in cols_im else cols_im[0]
        st_col = "delivery_status" if "delivery_status" in cols_im else "status"
        st_rows = [r[0] for r in c.execute(f"SELECT {st_col} FROM interop_messages WHERE {pk_col}=?", (p2p_id,)).fetchall()]
        assert st_rows and all(x == "queued" for x in st_rows), st_rows
    finally:
        c.close()


def test_group_predicted_http_node_fp_matches_real_mcp_auth(env, monkeypatch):
    from starlette.testclient import TestClient
    from open_computeruse.full_access import FullAccess
    from open_computeruse.full_access_tokens import FullAccessTokenStore
    from open_computeruse.server import create_app
    import open_computeruse.room_tools as _rt_mod

    monkeypatch.setenv("GEMINI_MCP_TOOL_PROFILE", "gemini_v1_full")
    bus: RoomBus = env["bus"]
    pa = _hex_profile("predict-http-codex")

    state = env["state"]
    ctl = env["ctl"]
    import socket as _sock
    with _sock.socket() as _s:
        _s.bind(("127.0.0.1", 0))
        port = int(_s.getsockname()[1])
    store = FullAccessTokenStore(pathlib.Path(state.folder), use_os_keychain=False)
    store.ensure_tokens()
    bus.parent_token_fn = lambda: store.get_token("local_http")
    bus._cached_local_http_token = None

    predicted = bus.predict_http_node_fp("codex", pa)
    assert predicted and isinstance(predicted, str) and predicted.startswith("fp_") and len(predicted) >= 16

    # Pure function: must never write any binding
    c = _connect(env["db"])
    try:
        before_cnt = c.execute("SELECT COUNT(*) FROM room_identity_bindings").fetchone()[0]
    finally:
        c.close()
    bus.predict_http_node_fp("codex", pa)
    c = _connect(env["db"])
    try:
        assert c.execute("SELECT COUNT(*) FROM room_identity_bindings").fetchone()[0] == before_cnt
    finally:
        c.close()

    captured = []
    orig_reg = _rt_mod.register_room_mcp_tools
    def _spy(register, *args, **kwargs):
        captured.append(kwargs.get("mcp"))
        return orig_reg(register, *args, **kwargs)
    monkeypatch.setattr(_rt_mod, "register_room_mcp_tools", _spy)

    ctl_fa = Controls(state, full_access=FullAccess.issue(), coordination_db_path=env["db"])
    ctl_fa.hotkey_registered = True
    ctl_fa.full_access_tokens = store
    app = create_app(
        state, ctl_fa, port=port, hub_local_token="synthetic-admin-token", full_access_tokens=store,
        public_url=f"http://127.0.0.1:{port}/mcp",
        oauth_clients_path=pathlib.Path(env["tmp"]) / "clients.json",
        oauth_access_tokens_path=pathlib.Path(env["tmp"]) / "oauth.json",
    )
    mcp = captured[0]
    close_bus = getattr(mcp, "close", None)

    parent_http_token = store.get_token("local_http")
    cred = _ii.local_credential(parent_http_token, "codex", pa)
    with TestClient(app, base_url=f"http://127.0.0.1:{port}", client=("127.0.0.1", 43212)) as http:
        h = {"Authorization": f"Bearer {cred}", "Accept": "application/json, text/event-stream"}
        r = http.post("/mcp", headers=h, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "pred-test", "version": "1"}},
        })
        assert r.status_code == 200, f"initialize failed {r.status_code}: {r.text[:300]}"
        if r.headers.get("mcp-session-id"):
            h["Mcp-Session-Id"] = r.headers["mcp-session-id"]
            h["Mcp-Protocol-Version"] = "2025-11-25"
            http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        r2 = http.post("/mcp", headers=h, json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "agent_sync", "arguments": {"limit": 5}},
        })
        assert r2.status_code == 200, f"agent_sync HTTP {r2.status_code}: {r2.text[:400]}"
        assert '"ok":true' in r2.text.replace(" ", "") or '"ok": true' in r2.text or "messages" in r2.text, r2.text[:500]

    c = _connect(env["db"])
    try:
        row = c.execute("SELECT node_fp, member_key FROM room_identity_bindings WHERE node_fp=?", (predicted,)).fetchone()
        assert row is not None, f"predicted node_fp {predicted} not bound; got {c.execute('SELECT node_fp, member_key FROM room_identity_bindings').fetchall()}"
        assert row[0] == predicted and row[1] == f"inst:codex:{pa}", row
    finally:
        c.close()
        _close_it(ctl_fa)
        try:
            close_all_room_buses()
        except Exception:
            pass


def test_group_auto_grant_new_node_fp_and_no_resurrection_on_off_or_kick(env):
    bus: RoomBus = env["bus"]
    db = env["db"]
    pa, pb = _hex_profile("autog-codex-A"), _hex_profile("autog-codex-B")
    _write_profile_meta(db, "codex", pa, "自动边A")
    _write_profile_meta(db, "codex", pb, "自动边B")
    mk_a, mk_b = f"inst:codex:{pa}", f"inst:codex:{pb}"
    fp_a1 = "11" * 32
    fp_b1 = "22" * 32

    # Pre-bind A1 and B1 so initial room grant covers them
    with bus._tx() as conn:
        for fp, mk in ((fp_a1, mk_a), (fp_b1, mk_b)):
            conn.execute(
                "INSERT OR REPLACE INTO room_identity_bindings (node_fp, member_key, member_kind, transport_kind, ingress_scope, bound_at, last_seen_at) "
                "VALUES (?, ?, 'instance', 'http', 'local', ?, ?)",
                (fp, mk, time.time(), time.time()),
            )

    rid = bus.http_create_room({
        "instance_refs": [{"kind": "codex", "profile": pa}, {"kind": "codex", "profile": pb}],
        "grant_matrix_message": True,
    })["room_id"]

    # A1 <-> B1 message edges exist from initial creation
    with bus._tx() as conn:
        assert _edge_level(conn, fp_a1, fp_b1)[0] == "message"
        assert _edge_level(conn, fp_b1, fp_a1)[0] == "message"

    # User manually turns OFF A1 -> B1
    _set_edge(bus, fp_a1, fp_b1, "off")

    # A connects with a brand-new node_fp (e.g., stdio / new credential) via first binding insert
    fp_a2 = "33" * 32
    ident_a2 = bus.resolve_identity(fp_a2, _inst_http_scope("codex", pa), transport_kind="http", record_binding=False)
    with bus._tx() as conn:
        bus._upsert_binding_and_maybe_autogrant(conn, ident_a2, "sess-a2")

    c = _connect(db)
    try:
        # New node A2 auto-granted message edges with peer B1 (both directions)
        assert _edge_level(c, fp_a2, fp_b1)[0] == "message", _edge_level(c, fp_a2, fp_b1)
        assert _edge_level(c, fp_b1, fp_a2)[0] == "message", _edge_level(c, fp_b1, fp_a2)
        # Old manually-disabled edge A1 -> B1 was NOT resurrected
        assert _edge_level(c, fp_a1, fp_b1)[0] == "off", _edge_level(c, fp_a1, fp_b1)
    finally:
        c.close()

    # Manually turn OFF A2 -> B1, then repeat ordinary sync/re-bind on the SAME node_fp -> must NOT resurrect
    _set_edge(bus, fp_a2, fp_b1, "off")
    ident_a2_again = bus.resolve_identity(fp_a2, _inst_http_scope("codex", pa), transport_kind="http", record_binding=False)
    with bus._tx() as conn:
        bus._upsert_binding_and_maybe_autogrant(conn, ident_a2_again, "sess-a2")
    bus.sync(member_key=mk_a, node_fp=fp_a2, room_id=rid, limit=10)
    c = _connect(db)
    try:
        assert _edge_level(c, fp_a2, fp_b1)[0] == "off", _edge_level(c, fp_a2, fp_b1)
    finally:
        c.close()

    # Kick A, then A connects with yet another new node_fp -> no matrix edges granted, no new room messages
    bus.manage(_local_user_actor=True, action="kick", room_id=rid, target_member_key=mk_a)
    bus.send(member_key=mk_b, node_fp=fp_b1, room_id=rid, text="踢出后的新群消息")
    fp_a3 = "44" * 32
    ident_a3 = bus.resolve_identity(fp_a3, _inst_http_scope("codex", pa), transport_kind="stdio", record_binding=False)
    with bus._tx() as conn:
        bus._upsert_binding_and_maybe_autogrant(conn, ident_a3, "sess-a3")

    c = _connect(db)
    try:
        edges_a3 = c.execute(
            "SELECT COUNT(*) FROM interop_matrix WHERE (commander_fp=? OR target_fp=?) AND level IN ('message','delegate')",
            (fp_a3, fp_a3),
        ).fetchone()[0]
        assert edges_a3 == 0, f"kicked member new node_fp got {edges_a3} active edges"
    finally:
        c.close()

    try:
        got = bus.sync(member_key=mk_a, node_fp=fp_a3, room_id=rid, limit=50)
        msgs = got.get("messages") or []
        assert not any(m.get("text") == "踢出后的新群消息" for m in msgs), f"kicked member received new room message: {msgs}"
    except RoomError:
        pass  # Rejected at membership check is equally compliant (cannot read history/new messages)


def test_group_revoke_and_regrant_matrix_preserves_manual_and_delegate(env):
    bus: RoomBus = env["bus"]
    pa, pb, pc = _hex_profile("rev-A"), _hex_profile("rev-B"), _hex_profile("rev-C")
    rid = bus.http_create_room({
        "instance_refs": [
            {"kind": "codex", "profile": pa},
            {"kind": "codex", "profile": pb},
            {"kind": "antigravity", "profile": pc},
        ],
        "grant_matrix_message": True,
    })["room_id"]
    fp_a = bus.predict_http_node_fp("codex", pa)
    fp_b = bus.predict_http_node_fp("codex", pb)
    fp_c = bus.predict_http_node_fp("antigravity", pc)
    tag = f"local_user:room:{rid}"

    c = _connect(env["db"])
    try:
        assert _edge_level(c, fp_a, fp_b)[0] == "message"
        assert _edge_level(c, fp_b, fp_a)[0] == "message"
    finally:
        c.close()

    # User manually turns off A->B; adds a manual delegate A->C and manual message C->A (approved_by='manual-user')
    _set_edge(bus, fp_a, fp_b, "off")
    with bus._tx() as conn:
        for src, dst, lvl in ((fp_a, fp_c, "delegate"), (fp_c, fp_a, "message")):
            conn.execute(
                "INSERT INTO interop_matrix (commander_fp, target_fp, level, risk_acknowledged, approved_at, approved_by) "
                "VALUES (?, ?, ?, 1, ?, 'manual-user') "
                "ON CONFLICT(commander_fp, target_fp) DO UPDATE SET level=excluded.level, approved_by='manual-user'",
                (src, dst, lvl, time.time()),
            )

    # Re-grant via explicit API route (room_admin_dispatch grant-matrix)
    from open_computeruse.room_admin import room_admin_dispatch
    st, p = room_admin_dispatch("room/grant-matrix", {"room_id": rid}, controls=env["ctl"], state=env["state"])
    assert st == 200 and p.get("ok") is True, p

    c = _connect(env["db"])
    try:
        assert _edge_level(c, fp_a, fp_b)[0] == "message", "A->B should be restored to message by grant-matrix"
        lvl_ac, _ = _edge_level(c, fp_a, fp_c)
        assert lvl_ac == "delegate", f"delegate edge A->C must NOT be downgraded, got {lvl_ac}"
        lvl_ca, _ = _edge_level(c, fp_c, fp_a)
        assert lvl_ca in ("message", "delegate")
    finally:
        c.close()

    # Restore A->B as room-granted message (it is, tag check) and revoke-matrix
    st2, p2 = room_admin_dispatch("room/revoke-matrix", {"room_id": rid}, controls=env["ctl"], state=env["state"])
    assert st2 == 200 and p2.get("ok") is True, p2

    c = _connect(env["db"])
    try:
        # All edges approved_by == tag and previously message are now 'off'
        assert _edge_level(c, fp_a, fp_b)[0] == "off", _edge_level(c, fp_a, fp_b)
        assert _edge_level(c, fp_b, fp_c)[0] == "off", _edge_level(c, fp_b, fp_c)
        # Manual delegate edge kept
        assert _edge_level(c, fp_a, fp_c)[0] == "delegate"
        # Room meta local_user_matrix_grant = 0
        gm = c.execute("SELECT local_user_matrix_grant FROM room_meta WHERE room_id=?", (rid,)).fetchone()[0]
        assert int(gm) == 0
    finally:
        c.close()
