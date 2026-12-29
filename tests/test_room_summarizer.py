"""P3-A local extractive context summarization test matrix (§5.3.1)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import pathlib
import socket
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from open_computeruse.core import Controls
from open_computeruse.interop import fingerprint_from_credential_material
from open_computeruse.room_bus import RoomBus, close_all_room_buses
from open_computeruse.room_summarizer import (
    EMPTY_PUBLIC_SEGMENT_TEXT,
    SECRET_REDACTED_LINE,
    SECRET_REDACTED_SEGMENT_TEXT,
    SummaryConfig,
    ensure_summary_schema,
    estimate_tokens,
    extractive_summary,
    tick_summaries,
)
from open_computeruse.room_tools import register_room_mcp_tools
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
    digest = hashlib.sha256(f"room-sum-test:{tag}".encode("utf-8")).hexdigest()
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


def _bind_fp(bus: RoomBus, mk: str, fp: str, member_kind: str = "credential", now: float = 1000.0) -> None:
    with bus._tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO room_identity_bindings "
            "(node_fp, member_key, member_kind, transport_kind, ingress_scope, bound_at, last_seen_at) "
            "VALUES (?, ?, ?, '', ?, ?, ?)",
            (fp, mk, member_kind, "remote" if member_kind == "remote" else "local", now, now),
        )


def _activate(bus: RoomBus, room_id: str, mk: str, fp: str, *, alias: str = "") -> None:
    bus.manage(_local_user_actor=True, action="invite", room_id=room_id, member_ref=mk, alias=alias)
    _bind_fp(bus, mk, fp)


def _bulk_insert_messages(
    bus: RoomBus,
    room_id: str,
    specs: list[dict],
) -> list[int]:
    """Fast deterministic message seeding for large-seq summary tests."""
    import secrets
    batch_tag = secrets.token_hex(4)
    seqs: list[int] = []
    now = time.time()
    with bus._tx() as conn:
        for idx, sp in enumerate(specs):
            mid = sp.get("id") or f"rmsg_sum_{room_id[-4:]}_{batch_tag}_{idx:05d}"
            sender_mk = sp.get("sender_member_key", "local_user")
            sender_kind = sp.get("sender_kind", "local_user" if sender_mk == "local_user" else "agent")
            msg_type = sp.get("msg_type", "chat")
            visibility = sp.get("visibility", "room")
            text = sp["text"]
            reply_to = sp.get("reply_to_message_id")
            cur = conn.execute(
                """
                INSERT INTO room_messages (
                    id, room_id, sender_member_key, sender_kind, msg_type,
                    visibility, reply_to_message_id, text, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, room_id, sender_mk, sender_kind, msg_type, visibility, reply_to, text, now + idx * 0.001),
            )
            seq = int(cur.lastrowid)
            seqs.append(seq)
            if visibility == "targeted":
                for tmk in sp.get("targets", []):
                    conn.execute(
                        "INSERT OR IGNORE INTO room_message_targets (message_id, member_key) VALUES (?, ?)",
                        (mid, tmk),
                    )
        if seqs:
            conn.execute(
                "UPDATE room_meta SET last_seq = MAX(last_seq, ?), updated_at = ? WHERE room_id = ?",
                (max(seqs), now, room_id),
            )
    return seqs


def _ack_all(bus: RoomBus, room_id: str, mk: str, max_seq: int) -> None:
    with bus._tx() as conn:
        conn.execute(
            "UPDATE room_members SET last_delivered_seq=?, agent_acked_seq=?, ui_read_seq=? "
            "WHERE room_id=? AND member_key=?",
            (max_seq, max_seq, max_seq, room_id, mk),
        )


def _flush_summaries(bus: RoomBus, room_id: str, cfg: SummaryConfig | None = None, max_rounds: int = 30) -> list[dict]:
    out: list[dict] = []
    for _ in range(max_rounds):
        batch = bus.tick_summaries(config=cfg, room_id=room_id, max_segments_per_room=1)
        if not batch:
            break
        out.extend(batch)
    return out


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


def test_summary_never_contains_targeted_secrets_or_private_text(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "私聊隔离摘要房", "instance_refs": []})["room_id"]
    mk_a, fp_a = _make_member("priv-A")
    mk_b, fp_b = _make_member("priv-B")
    mk_c, fp_c = _make_member("priv-C")
    _activate(bus, rid, mk_a, fp_a, alias="Alice")
    _activate(bus, rid, mk_b, fp_b, alias="Bob")
    _activate(bus, rid, mk_c, fp_c, alias="Carol")
    for x, y in ((fp_a, fp_b), (fp_b, fp_a), (fp_a, fp_c), (fp_c, fp_a)):
        _set_edge(bus, x, y, "message")

    canary = "SECRET_TARGETED_CANARY_998877"
    specs: list[dict] = []
    pub_i = 0
    priv_i = 0
    # 200 public + 80 targeted interleaved.
    while pub_i < 200 or priv_i < 80:
        if pub_i < 200:
            specs.append({
                "sender_member_key": mk_a,
                "sender_kind": "agent",
                "visibility": "room",
                "text": f"决定采用方案第{pub_i}版，涉及 src/open_computeruse/room_summarizer.py 模块。",
            })
            pub_i += 1
        if priv_i < 80 and pub_i % 2 == 0:
            specs.append({
                "sender_member_key": mk_a,
                "sender_kind": "agent",
                "visibility": "targeted",
                "targets": [mk_b],
                "text": f"私聊暗号 {canary} 第{priv_i}条，仅发给 Bob。",
            })
            priv_i += 1
    assert pub_i == 200 and priv_i == 80
    seqs = _bulk_insert_messages(bus, rid, specs)

    cfg = SummaryConfig(keep_recent=40, seg_span=200, min_backlog=160)
    created = _flush_summaries(bus, rid, cfg=cfg)
    assert len(created) >= 1

    with bus._tx(write=False) as conn:
        rows = conn.execute(
            "SELECT summary_text, structured_json FROM room_context_summaries WHERE room_id=?",
            (rid,),
        ).fetchall()
    assert len(rows) >= 1
    for r in rows:
        assert canary not in r["summary_text"]
        assert canary not in r["structured_json"]

    # Bob (legal target) still receives targeted messages via sync cursor.
    bob_msgs: list[dict] = []
    after = 0
    for _ in range(10):
        res = bus.sync(member_key=mk_b, node_fp=fp_b, room_id=rid, after_seq=after, limit=100, include_context=False)
        if not res["messages"]:
            break
        bob_msgs.extend(res["messages"])
        after = res["next_cursor"]
        bus.sync(member_key=mk_b, node_fp=fp_b, room_id=rid, acks={rid: after}, limit=1, include_context=False)
        if not res["has_more"]:
            break
    bob_priv = [m for m in bob_msgs if canary in m["text"]]
    assert len(bob_priv) == 80, f"Bob should receive all 80 targeted messages, got {len(bob_priv)}"

    # Carol (non-target) never receives the canary in messages or context_bundle.
    carol_res = bus.sync(
        member_key=mk_c, node_fp=fp_c, room_id=rid, limit=200,
        include_context=True, context_mode="summary_plus_recent",
    )
    assert canary not in json.dumps(carol_res, ensure_ascii=False)
    assert max(seqs) > 0


def test_new_member_from_join_cannot_read_pre_join_summaries(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "入房水位摘要隔离", "history_visibility": "from_join", "instance_refs": []})["room_id"]
    mk_a, fp_a = _make_member("fj-A")
    _activate(bus, rid, mk_a, fp_a, alias="Alice")

    specs = [
        {
            "sender_member_key": mk_a,
            "sender_kind": "agent",
            "visibility": "room",
            "text": f"拍板早期架构结论 #{i}：必须保留 src/open_computeruse/room_bus.py。",
        }
        for i in range(500)
    ]
    seqs = _bulk_insert_messages(bus, rid, specs)
    cfg = SummaryConfig(keep_recent=40, seg_span=200, min_backlog=160)
    created = _flush_summaries(bus, rid, cfg=cfg)
    assert len(created) >= 2

    # Late joiner with from_join visibility -> history_floor_seq = last_seq + 1.
    mk_new, fp_new = _make_member("fj-NEW")
    _activate(bus, rid, mk_new, fp_new, alias="Newcomer")
    with bus._tx(write=False) as conn:
        floor_new = int(conn.execute(
            "SELECT history_floor_seq FROM room_members WHERE room_id=? AND member_key=?",
            (rid, mk_new),
        ).fetchone()[0])
    assert floor_new > created[-1]["end_seq"]

    # Send 5 post-join messages and sync.
    post_specs = [
        {"sender_member_key": mk_a, "sender_kind": "agent", "visibility": "room", "text": f"入房后新讨论 {i}"}
        for i in range(5)
    ]
    post_seqs = _bulk_insert_messages(bus, rid, post_specs)
    _ack_all(bus, rid, mk_new, post_seqs[-1])

    res_new = bus.sync(
        member_key=mk_new, node_fp=fp_new, room_id=rid,
        include_context=True, context_mode="summary_plus_recent",
    )
    cb_new = res_new["context_bundle"]
    assert cb_new["mode"] == "summary_plus_recent"
    assert cb_new["summary"]["segments"] == []
    assert cb_new["summary"]["omitted_before_join"] is True
    assert all(m["seq"] >= floor_new for m in cb_new["recent_messages"])
    assert all("拍板早期架构结论" not in m["text"] for m in cb_new["recent_messages"])

    # Control: full-history member sees the generated summary segments.
    mk_full, fp_full = _make_member("fj-FULL")
    _activate(bus, rid, mk_full, fp_full, alias="Veteran")
    with bus._tx() as conn:
        conn.execute(
            "UPDATE room_members SET history_floor_seq=1 WHERE room_id=? AND member_key=?",
            (rid, mk_full),
        )
    _ack_all(bus, rid, mk_full, post_seqs[-1])
    res_full = bus.sync(
        member_key=mk_full, node_fp=fp_full, room_id=rid,
        include_context=True, context_mode="summary_plus_recent", context_token_budget=16000,
    )
    cb_full = res_full["context_bundle"]
    assert len(cb_full["summary"]["segments"]) >= 2
    assert cb_full["summary"]["omitted_before_join"] is False
    assert max(seqs) > 0


def test_leave_rejoin_shifts_floor_and_old_summaries_hidden(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "退群重入摘要零复活", "history_visibility": "from_join", "instance_refs": []})["room_id"]
    mk_a, fp_a = _make_member("lr-A")
    mk_m, fp_m = _make_member("lr-M")
    _activate(bus, rid, mk_a, fp_a, alias="Alice")
    _activate(bus, rid, mk_m, fp_m, alias="Mover")
    with bus._tx() as conn:
        conn.execute("UPDATE room_members SET history_floor_seq=1 WHERE room_id=? AND member_key=?", (rid, mk_m))

    first_seqs = _bulk_insert_messages(bus, rid, [
        {"sender_member_key": mk_a, "sender_kind": "agent", "visibility": "room", "text": f"旧周期决策 #{i} 禁止泄露"}
        for i in range(460)
    ])
    cfg = SummaryConfig(keep_recent=40, seg_span=200, min_backlog=160)
    _flush_summaries(bus, rid, cfg=cfg)
    _ack_all(bus, rid, mk_m, first_seqs[-1])

    before = bus.sync(member_key=mk_m, node_fp=fp_m, room_id=rid, include_context=True, context_mode="summary_plus_recent")
    assert len(before["context_bundle"]["summary"]["segments"]) >= 1

    # Leave, chat past seq 600, summarize again, then rejoin.
    bus.manage(action="leave", room_id=rid, member_key=mk_m, node_fp=fp_m)
    later_seqs = _bulk_insert_messages(bus, rid, [
        {"sender_member_key": mk_a, "sender_kind": "agent", "visibility": "room", "text": f"离群期间讨论 #{i}"}
        for i in range(180)
    ])
    _flush_summaries(bus, rid, cfg=cfg)

    with bus._tx(write=False) as conn:
        epoch_before = int(conn.execute(
            "SELECT membership_epoch FROM room_members WHERE room_id=? AND member_key=?",
            (rid, mk_m),
        ).fetchone()[0])
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_m)
    with bus._tx(write=False) as conn:
        row_after = conn.execute(
            "SELECT membership_epoch, history_floor_seq FROM room_members WHERE room_id=? AND member_key=?",
            (rid, mk_m),
        ).fetchone()
    assert int(row_after["membership_epoch"]) == epoch_before + 1
    assert int(row_after["history_floor_seq"]) > later_seqs[-1]

    after_seqs = _bulk_insert_messages(bus, rid, [
        {"sender_member_key": mk_a, "sender_kind": "agent", "visibility": "room", "text": f"重入后消息 #{i}"}
        for i in range(3)
    ])
    _ack_all(bus, rid, mk_m, after_seqs[-1])
    re_res = bus.sync(member_key=mk_m, node_fp=fp_m, room_id=rid, include_context=True, context_mode="summary_plus_recent")
    cb = re_res["context_bundle"]
    assert cb["summary"]["segments"] == []
    assert cb["summary"]["omitted_before_join"] is True
    assert "旧周期决策" not in json.dumps(cb, ensure_ascii=False)
    assert "离群期间讨论" not in json.dumps(cb, ensure_ascii=False)


def test_summary_chain_contiguous_and_gap_free(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "连续无空洞摘要链", "history_visibility": "from_join", "instance_refs": []})["room_id"]
    mk_a, fp_a = _make_member("cg-A")
    mk_b, fp_b = _make_member("cg-B")
    _activate(bus, rid, mk_a, fp_a, alias="Alice")
    _activate(bus, rid, mk_b, fp_b, alias="Bob")
    with bus._tx() as conn:
        conn.execute("UPDATE room_members SET history_floor_seq=1 WHERE room_id=? AND member_key=?", (rid, mk_b))

    specs = []
    for i in range(1, 1001):
        if 201 <= i <= 599:
            specs.append({
                "sender_member_key": mk_a,
                "sender_kind": "agent",
                "visibility": "targeted",
                "targets": [mk_a],
                "text": f"纯定向私聊消息 {i} 不应进公共摘要",
            })
        else:
            specs.append({
                "sender_member_key": mk_a,
                "sender_kind": "agent",
                "visibility": "room",
                "text": f"公共消息 #{i} 决定采用方案A，引用 src/open_computeruse/room_bus.py。",
            })
    seqs = _bulk_insert_messages(bus, rid, specs)
    cfg = SummaryConfig(keep_recent=40, seg_span=200, min_backlog=160)
    _flush_summaries(bus, rid, cfg=cfg, max_rounds=20)

    with bus._tx(write=False) as conn:
        segs = conn.execute(
            "SELECT start_seq, end_seq, summary_text, structured_json FROM room_context_summaries "
            "WHERE room_id=? ORDER BY start_seq ASC",
            (rid,),
        ).fetchall()
    assert len(segs) >= 4
    # Strictly contiguous segments with zero gaps and zero overlaps.
    for prev_s, next_s in zip(segs, segs[1:]):
        assert int(prev_s["end_seq"]) + 1 == int(next_s["start_seq"])

    # Targeted-only interval produced constant placeholder segment with empty structured_json.
    placeholder_segs = [s for s in segs if s["summary_text"] == EMPTY_PUBLIC_SEGMENT_TEXT]
    assert len(placeholder_segs) >= 1
    assert all(s["structured_json"] == "{}" for s in placeholder_segs)
    assert all("纯定向私聊消息" not in s["summary_text"] for s in segs)

    # Check context_bundle contiguity & non-overlap for Bob.
    _ack_all(bus, rid, mk_b, seqs[-1])
    res = bus.sync(
        member_key=mk_b, node_fp=fp_b, room_id=rid,
        include_context=True, context_mode="summary_plus_recent", context_token_budget=32000,
    )
    cb = res["context_bundle"]
    cb_segs = cb["summary"]["segments"]
    cb_gap = cb["older_gap_messages"]
    cb_recent = cb["recent_messages"]
    assert len(cb_segs) >= 1 and len(cb_recent) >= 1

    # No overlap between summary and recent_messages.
    min_recent_seq = cb_recent[0]["seq"]
    assert cb_segs[-1]["end_seq"] < min_recent_seq
    for prev_s, next_s in zip(cb_segs, cb_segs[1:]):
        assert prev_s["end_seq"] + 1 == next_s["start_seq"]

    # Check gap-free handoff: all public messages after summary end up to min_recent_seq - 1 are in older_gap_messages.
    sum_end = cb_segs[-1]["end_seq"]
    expected_gap_seqs = [
        int(r[0])
        for r in bus._conn().execute(
            "SELECT seq FROM room_messages WHERE room_id=? AND seq BETWEEN ? AND ? AND visibility='room' AND revoked_at IS NULL ORDER BY seq ASC",
            (rid, sum_end + 1, min_recent_seq - 1),
        ).fetchall()
    ]
    assert [m["seq"] for m in cb_gap] == expected_gap_seqs


def test_token_budget_drops_oldest_summary_keeps_recent(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "预算裁剪测试", "history_visibility": "from_join", "instance_refs": []})["room_id"]
    mk_a, fp_a = _make_member("tb-A")
    _activate(bus, rid, mk_a, fp_a, alias="Alice")
    with bus._tx() as conn:
        conn.execute("UPDATE room_members SET history_floor_seq=1 WHERE room_id=? AND member_key=?", (rid, mk_a))

    # Insert 10 long summary segments totaling 20,000 tokens covering seq [1..2000].
    now = time.time()
    with bus._tx() as conn:
        ensure_summary_schema(conn)
        for idx in range(10):
            s = idx * 200 + 1
            e = s + 199
            txt = f"第{idx + 1}段长摘要 " + ("决策内容" * 1500)
            conn.execute(
                """
                INSERT INTO room_context_summaries (
                    segment_id, room_id, scope, start_seq, end_seq,
                    summary_text, structured_json, token_estimate, source, summary_version, created_at
                ) VALUES (?, ?, 'public_room', ?, ?, ?, '{}', ?, 'extractive', 1, ?)
                """,
                (f"rseg_long_{idx:02d}", rid, s, e, txt, 2000, now),
            )
        conn.execute(
            "INSERT OR REPLACE INTO room_summary_cursor (room_id, scope, next_start_seq, last_run_at, updated_at) "
            "VALUES (?, 'public_room', 2001, ?, ?)",
            (rid, now, now),
        )
        # Insert 10 short recent public messages after seq 2000.
        for j in range(10):
            seq = 2001 + j
            conn.execute(
                """
                INSERT INTO room_messages (
                    seq, id, room_id, sender_member_key, sender_kind, msg_type, visibility, text, created_at
                ) VALUES (?, ?, ?, ?, 'agent', 'chat', 'room', ?, ?)
                """,
                (seq, f"rmsg_rec_{j:03d}", rid, mk_a, f"最新原文消息-{j}", now + j),
            )
        conn.execute("UPDATE room_meta SET last_seq=2010 WHERE room_id=?", (rid,))
    _ack_all(bus, rid, mk_a, 2010)

    res = bus.sync(
        member_key=mk_a, node_fp=fp_a, room_id=rid,
        include_context=True, context_mode="summary_plus_recent", context_token_budget=3000,
    )
    cb = res["context_bundle"]
    assert len(cb["recent_messages"]) == 10
    assert [m["seq"] for m in cb["recent_messages"]] == list(range(2001, 2011))
    assert cb["token_estimate"] <= 3000
    kept = cb["summary"]["segments"]
    assert len(kept) == 1
    assert kept[0]["start_seq"] == 1801 and kept[0]["end_seq"] == 2000
    assert cb["summary"]["dropped_older_segments"] == 9
    assert cb["summary"]["dropped_older_segments"] == 10 - len(kept)


def test_extractive_quality_and_idempotency(env, monkeypatch):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "抽取质量与幂等测试", "instance_refs": []})["room_id"]
    mk_a, fp_a = _make_member("eq-A")
    _activate(bus, rid, mk_a, fp_a, alias="Lead")

    rows = [
        {"seq": 1, "id": "m1", "sender_member_key": mk_a, "sender_kind": "agent", "msg_type": "chat", "visibility": "room", "text": "拍板采用方案 B 作为默认架构"},
        {"seq": 2, "id": "m2", "sender_member_key": mk_a, "sender_kind": "agent", "msg_type": "chat", "visibility": "room", "text": "禁止修改 approval.py 与 AppPaths.cs"},
        {"seq": 3, "id": "m3", "sender_member_key": mk_a, "sender_kind": "agent", "msg_type": "chat", "visibility": "room", "text": "在 src/open_computeruse/server.py:4507 挂载房间工具"},
    ]
    for i in range(50):
        rows.append({
            "seq": 10 + i, "id": f"c{i}", "sender_member_key": mk_a, "sender_kind": "agent",
            "msg_type": "chat", "visibility": "room", "text": "好的" if i % 2 == 0 else "收到",
        })
    text, structured, tok = extractive_summary(rows, alias_resolver=lambda mk, sk: "Lead")
    assert "拍板采用方案 B" in text
    assert "禁止修改 approval.py" in text
    assert "src/open_computeruse/server.py:4507" in text
    assert "src/open_computeruse/server.py:4507" in structured["files_touched"]
    assert "好的" not in text
    assert "收到" not in text
    assert tok == estimate_tokens(text)

    # Zero outbound network calls across 100 summary runs.
    def _no_net(*args, **kwargs):
        raise AssertionError("extractive summary attempted outbound network call!")

    monkeypatch.setattr(socket.socket, "connect", _no_net)
    monkeypatch.setattr(socket, "create_connection", _no_net)
    for _ in range(100):
        t2, s2, k2 = extractive_summary(rows, alias_resolver=lambda mk, sk: "Lead")
        assert t2 == text and s2 == structured and k2 == tok

    # Multi-process concurrent tick_summaries on the same interval produces strictly 1 row.
    _bulk_insert_messages(bus, rid, [
        {"sender_member_key": mk_a, "sender_kind": "agent", "visibility": "room", "text": f"并发摘要样本 #{i} 决定采用本地抽取"}
        for i in range(250)
    ])
    db_path = str(env["db"])
    script = (
        "import sys, sqlite3\n"
        f"sys.path.insert(0, {REPO_SRC!r})\n"
        "from open_computeruse.room_summarizer import SummaryConfig, tick_summaries\n"
        f"conn = sqlite3.connect({db_path!r}, timeout=20.0)\n"
        "conn.execute('PRAGMA busy_timeout=20000')\n"
        "conn.execute('PRAGMA journal_mode=WAL')\n"
        f"tick_summaries(conn, SummaryConfig(keep_recent=40, seg_span=200, min_backlog=160), room_id={rid!r}, max_segments_per_room=1)\n"
        "conn.close()\n"
    )
    p1 = subprocess.Popen([sys.executable, "-B", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    p2 = subprocess.Popen([sys.executable, "-B", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out1, err1 = p1.communicate(timeout=30)
    out2, err2 = p2.communicate(timeout=30)
    assert p1.returncode == 0, err1.decode("utf-8", "replace")
    assert p2.returncode == 0, err2.decode("utf-8", "replace")

    with bus._tx(write=False) as conn:
        segs = conn.execute(
            "SELECT start_seq, end_seq, COUNT(*) AS c FROM room_context_summaries "
            "WHERE room_id=? GROUP BY start_seq, end_seq",
            (rid,),
        ).fetchall()
        cur = conn.execute(
            "SELECT next_start_seq FROM room_summary_cursor WHERE room_id=? AND scope='public_room'",
            (rid,),
        ).fetchone()
    assert len(segs) == 1 and int(segs[0]["c"]) == 1
    assert int(cur[0]) == int(segs[0]["end_seq"]) + 1
    with bus._tx(write=False) as conn:
        sum_txt = conn.execute(
            "SELECT summary_text FROM room_context_summaries WHERE room_id=? LIMIT 1",
            (rid,),
        ).fetchone()[0]
    assert "并发摘要样本" in sum_txt and "决定采用本地抽取" in sum_txt


def test_remote_member_summary_strictly_from_join_and_strips_local_paths(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "远程摘要隔离测试", "history_visibility": "full", "instance_refs": []})["room_id"]
    bus.http_remote_allow({"room_id": rid, "enabled": True, "confirm_remote_context_export": True})
    with bus._tx() as conn:
        conn.execute("UPDATE interop_config SET allow_remote_interop=1 WHERE id=1")

    mk_a, fp_a = _make_member("rem-A")
    _activate(bus, rid, mk_a, fp_a, alias="LocalA")
    _bulk_insert_messages(bus, rid, [
        {"sender_member_key": mk_a, "sender_kind": "agent", "visibility": "room", "text": f"入房前秘密决议 #{i} 路径 C:\\Users\\secret\\file_{i}.py"}
        for i in range(260)
    ])
    cfg = SummaryConfig(keep_recent=40, seg_span=200, min_backlog=160)
    _flush_summaries(bus, rid, cfg=cfg)

    # Bind and invite remote member (canonical 2A key oc:<client_id>, enforces member_kind='remote' & from_join).
    client_id = "oc-client-sum-remote-1"
    bus.upsert_active_remote_principal(client_id, client_name="Muse", alias="Muse")
    fp_rem = fingerprint_from_credential_material(f"oauth-principal:{client_id}")
    mk_rem = f"oc:{client_id}"
    bus.http_remote_principal_bind({"oauth_client_id": client_id, "node_fp": fp_rem, "alias": "Muse", "action": "bind"})
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_rem, alias="Muse")
    _bind_fp(bus, mk_rem, fp_rem, member_kind="remote")

    # Post post-join messages containing local Windows paths, then summarize past them.
    post_seqs = _bulk_insert_messages(bus, rid, [
        {
            "sender_member_key": mk_a,
            "sender_kind": "agent",
            "visibility": "room",
            "text": f"入房后结论 #{i} 读取 C:\\Users\\alice\\project\\mod_{i}.py 完成",
        }
        for i in range(260)
    ])
    _flush_summaries(bus, rid, cfg=cfg)
    _ack_all(bus, rid, mk_rem, post_seqs[-1])

    res = bus.sync(
        member_key=mk_rem, node_fp=fp_rem, room_id=rid,
        ingress_scope="remote", oauth_client_id=client_id,
        include_context=True, context_mode="summary_plus_recent", context_token_budget=16000,
    )
    cb = res["context_bundle"]
    dump = json.dumps(cb, ensure_ascii=False)
    assert "入房前秘密决议" not in dump
    assert "C:\\Users\\secret" not in dump
    assert "C:\\Users\\alice" not in dump
    assert cb["summary"]["omitted_before_join"] is True
    assert all(seg["start_seq"] >= int(post_seqs[0]) for seg in cb["summary"]["segments"])


def test_secret_morphology_double_guard_in_summary(env, monkeypatch):
    fake_secret = "sk-proj-" + ("AbCdEfGhIjKlMnOpQrStUvWxYz0123456789")
    rows = [
        {"seq": 1, "id": "s1", "sender_member_key": "m1", "sender_kind": "agent", "msg_type": "chat", "visibility": "room", "text": f"决定使用凭据 {fake_secret} 连接"},
        {"seq": 2, "id": "s2", "sender_member_key": "m1", "sender_kind": "agent", "msg_type": "chat", "visibility": "room", "text": "正常决策：保留房间隔离规则"},
    ]
    text, structured, _ = extractive_summary(rows, alias_resolver=lambda mk, sk: "Dev")
    assert fake_secret not in text
    assert fake_secret not in json.dumps(structured, ensure_ascii=False)
    assert SECRET_REDACTED_LINE in text
    assert "正常决策" in text

    # Also verify second-pass guard when raw scan misses but assembled summary triggers scan.
    calls = {"n": 0}

    def _second_pass_hit(sample: str) -> list[str]:
        calls["n"] += 1
        return ["fake_rule"] if "### " in sample else []

    monkeypatch.setattr("open_computeruse.room_summarizer.scan_secret_morphology", _second_pass_hit)
    text2, structured2, _ = extractive_summary(rows[1:], alias_resolver=lambda mk, sk: "Dev")
    assert text2 == SECRET_REDACTED_SEGMENT_TEXT
    assert structured2 == {}


def test_recent_mode_and_mcp_agent_sync_forwarding(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "MCP透传模式测试", "history_visibility": "from_join", "instance_refs": []})["room_id"]
    mk_a, fp_a = _make_member("mcp-A")
    _activate(bus, rid, mk_a, fp_a, alias="Alice")
    with bus._tx() as conn:
        conn.execute("UPDATE room_members SET history_floor_seq=1 WHERE room_id=? AND member_key=?", (rid, mk_a))

    seqs = _bulk_insert_messages(bus, rid, [
        {"sender_member_key": mk_a, "sender_kind": "agent", "visibility": "room", "text": f"决策要点 #{i} 采用方案C"}
        for i in range(250)
    ])
    _flush_summaries(bus, rid, cfg=SummaryConfig(keep_recent=40, seg_span=200, min_backlog=160))
    _ack_all(bus, rid, mk_a, seqs[-1])

    # Register room MCP tools on a minimal fake host to test agent_sync parameter forwarding.
    registered: dict = {}

    def _register(structured_output=False):
        def _deco(fn):
            registered[fn.__name__] = fn
            return fn
        return _deco

    class _FakeMCP:
        def __init__(self):
            self.middleware = []
            self._tool_manager = SimpleNamespace(get_tool=lambda _name: None)

        def tool(self, name=None, description=None, structured_output=False):
            return lambda fn: fn

    # Patch get_room_bus inside room_tools so agent_sync uses our isolated env bus.
    import open_computeruse.room_tools as room_tools_mod
    orig_get = room_tools_mod.get_room_bus
    room_tools_mod.get_room_bus = lambda *_a, **_kw: bus
    try:
        register_room_mcp_tools(
            _register,
            mcp=_FakeMCP(),
            controls=env["ctl"],
            state=env["state"],
            identity_fn=lambda _ctx: (fp_a, "Alice", "local", ""),
        )
        out_recent = asyncio.run(
            registered["agent_sync"](None, room_id=rid, context_mode="recent", context_token_budget=1500)
        )
        assert out_recent["ok"] is True
        assert out_recent["context_bundle"]["mode"] == "recent"
        assert out_recent["context_bundle"]["summary"] is None
        assert out_recent["context_bundle"]["token_budget"] == 1500

        out_sum = asyncio.run(
            registered["agent_sync"](None, room_id=rid, context_mode="summary_plus_recent", context_token_budget=4000)
        )
        assert out_sum["ok"] is True
        cb = out_sum["context_bundle"]
        assert cb["mode"] == "summary_plus_recent"
        assert cb["summary_available"] is True
        assert cb["token_budget"] == 4000
        assert len(cb["summary"]["segments"]) >= 1
    finally:
        room_tools_mod.get_room_bus = orig_get
