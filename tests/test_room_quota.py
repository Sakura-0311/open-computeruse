"""P3-B quota collectors, pool hygiene, alert hysteresis, circuit breaker and delegate rerouting (§5.3.2)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pathlib
import socket
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from open_computeruse.cli_dispatcher import CliDispatcher
from open_computeruse.core import Controls
from open_computeruse.interop import fingerprint_from_credential_material
from open_computeruse.quota_collectors import (
    AntigravityLsCollector,
    ClaudeLocalCollector,
    CodexJsonlCollector,
    OpenCodeDbCollector,
)
from open_computeruse.quota_monitor import (
    LOCK_GLOBAL_COLLECTOR,
    acquire_lease,
    compute_home_key_hash,
    compute_pool_key,
    ensure_quota_schema,
    evaluate_alert_hysteresis_tx,
    load_or_create_salt,
    query_daily_usage,
    report_rate_limit_tx,
    reset_stale_half_open_tx,
    upsert_daily_usage_incremental,
    upsert_daily_usage_snapshot,
    upsert_pool_tx,
    upsert_window_tx,
)
from open_computeruse.quota_router import (
    AG_HOME_REDIRECT_DISABLED,
    QUOTA_EXHAUSTED_NO_PEER,
    build_spawn_env_overrides,
    select_route,
)
from open_computeruse.room_bus import RoomBus, RoomError, close_all_room_buses
from open_computeruse.room_remote_guard import make_room_remote_tool_guard
from open_computeruse.room_tools import register_room_mcp_tools
from open_computeruse.state import LocalState

REPO_SRC = str(pathlib.Path(__file__).resolve().parents[1] / "src")


def _close_it(ctl: Controls | None) -> None:
    if ctl is None or getattr(ctl, "interop", None) is None:
        return
    try:
        with ctl.interop._lock:
            if getattr(ctl.interop, "_conn", None) is not None:
                ctl.interop._conn.close()
                ctl.interop._conn = None
    except Exception:
        pass


def _make_member(tag: str) -> tuple[str, str]:
    digest = hashlib.sha256(f"room-quota-test:{tag}".encode("utf-8")).hexdigest()
    fp = fingerprint_from_credential_material(f"bearer:{digest}")
    return f"cred:{fp}", fp


def _set_edge(bus: RoomBus, src_fp: str, dst_fp: str, level: str = "delegate") -> None:
    with bus._tx() as conn:
        conn.execute("UPDATE interop_policy SET delegate=1 WHERE id=1")
        conn.execute(
            "INSERT INTO interop_matrix (commander_fp, target_fp, level, risk_acknowledged, approved_at, approved_by) "
            "VALUES (?, ?, ?, 1, ?, 'test') "
            "ON CONFLICT(commander_fp, target_fp) DO UPDATE SET level=excluded.level, approved_at=excluded.approved_at",
            (src_fp, dst_fp, level, time.time()),
        )
        conn.execute("UPDATE interop_policy SET revision=COALESCE(revision,0)+1 WHERE id=1")


def _bind_fp(bus: RoomBus, mk: str, fp: str, member_kind: str = "credential") -> None:
    now = time.time()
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


def _seed_instance_pool(
    bus: RoomBus,
    mk: str,
    kind: str,
    pool_key: str,
    *,
    home_path: str = "",
    remaining_pct: float | None = 80.0,
    exhausted: int = 0,
    is_estimated: int = 0,
    collect_status: str = "ok",
    manual_disabled: int = 0,
    circuit_open_until: float | None = None,
    exhausted_since: float | None = None,
    resets_at: float | None = None,
    now: float | None = None,
) -> None:
    ts = float(now if now is not None else time.time())
    with bus._tx() as conn:
        ensure_quota_schema(conn)
        upsert_pool_tx(conn, pool_key=pool_key, kind=kind, now=ts)
        conn.execute(
            "UPDATE quota_pools SET exhausted=?, exhausted_since=?, manual_disabled=?, circuit_open_until=?, half_open_inflight=0, updated_at=? WHERE pool_key=?",
            (exhausted, exhausted_since if exhausted_since is not None else (ts if exhausted else None), manual_disabled, circuit_open_until, ts, pool_key),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO instance_quota (
                member_key, kind, pool_key, home_path_resolved, home_source,
                collector_kind, capability, last_collect_at, collect_status, updated_at
            ) VALUES (?, ?, ?, ?, 'profile_home', ?, 'direct_remaining', ?, ?, ?)
            """,
            (mk, kind, pool_key, home_path, f"{kind}_local", ts, collect_status, ts),
        )
        if remaining_pct is not None:
            upsert_window_tx(
                conn, pool_key=pool_key, window_key="primary_300m",
                remaining_pct=remaining_pct, resets_at=resets_at or (ts + 3600),
                is_estimated=is_estimated,
                source="estimated_budget" if is_estimated else "direct_file",
                observed_at=ts, sampled_at=ts, exhausted=exhausted, now=ts,
            )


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
    bus = RoomBus(ctl, state=state, db_path=ctl.interop.db_path, start_daemon=False)
    try:
        yield {"tmp": tmp_path, "state": state, "ctl": ctl, "bus": bus, "db": ctl.interop.db_path}
    finally:
        bus.close()
        close_all_room_buses()
        _close_it(ctl)


def test_codex_rate_limits_direct_and_byte_offset_increment(env, tmp_path):
    now = time.time()
    home = tmp_path / "codex_home"
    sdir = home / "sessions"
    sdir.mkdir(parents=True)
    jfile = sdir / "rollout-1.jsonl"
    line1 = json.dumps({
        "type": "event_msg",
        "timestamp": now,
        "payload": {
            "type": "token_count",
            "turn_id": "t1",
            "rate_limits": {"limit_id": "codex", "primary": {"used_percent": 73, "resets_at": now + 3600, "window_minutes": 300}},
            "info": {"last_token_usage": {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150}},
        },
    }) + "\n"
    jfile.write_text(line1, encoding="utf-8")

    salt = load_or_create_salt(env["state"].folder)
    col = CodexJsonlCollector()
    res1 = col.collect(member_key="inst:codex:1", home_path=str(home), salt=salt, now=now)
    assert res1["collect_status"] == "ok"
    w1 = res1["windows"][0]
    assert w1["remaining_pct"] == pytest.approx(27.0)
    assert w1["is_estimated"] == 0
    assert abs((w1["resets_at"] - now) - 3600) < 5
    bus: RoomBus = env["bus"]
    bus.get_quota_monitor().apply_collect_result(res1, now=now)

    # Append second line -> incremental cursor advances without re-reading line 1.
    line2 = json.dumps({
        "type": "event_msg",
        "timestamp": now + 10,
        "payload": {
            "type": "token_count",
            "turn_id": "t2",
            "rate_limits": {"limit_id": "codex", "primary": {"used_percent": 80, "resets_at": now + 3590, "window_minutes": 300}},
            "info": {"last_token_usage": {"input_tokens": 200, "output_tokens": 100, "total_tokens": 300}},
        },
    }) + "\n"
    with jfile.open("a", encoding="utf-8") as fh:
        fh.write(line2)
    cur_map = {c["collector_id"]: c for c in res1["cursors"]}
    res2 = col.collect(member_key="inst:codex:1", home_path=str(home), salt=salt, cursors=cur_map, now=now + 10)
    assert res2["windows"][0]["remaining_pct"] == pytest.approx(20.0)
    assert res2["cursors"][0]["byte_offset"] == jfile.stat().st_size
    bus.get_quota_monitor().apply_collect_result(res2, now=now + 10)

    with bus._tx(write=False) as conn:
        daily = query_daily_usage(conn, days=7, now=now + 10)
        assert daily["total_tokens"] == 450  # 150 + 300, never double-counted
        assert daily["cost_usd"] is None


def test_codex_missing_rate_limits_falls_back_estimated(env, tmp_path):
    now = time.time()
    home = tmp_path / "codex_est"
    sdir = home / "sessions"
    sdir.mkdir(parents=True)
    jfile = sdir / "rollout-est.jsonl"
    jfile.write_text(json.dumps({
        "type": "event_msg", "timestamp": now,
        "payload": {
            "type": "token_count", "turn_id": "te1",
            "info": {"last_token_usage": {"input_tokens": 5000, "output_tokens": 5000, "total_tokens": 10000}},
        },
    }) + "\n", encoding="utf-8")

    salt = load_or_create_salt(env["state"].folder)
    res = CodexJsonlCollector().collect(member_key="inst:codex:est", home_path=str(home), salt=salt, budget_tokens=5000, now=now)
    assert len(res["windows"]) == 1
    w = res["windows"][0]
    assert w["remaining_pct"] == 0.0
    assert w["is_estimated"] == 1
    assert w["source"] == "estimated_budget"
    bus: RoomBus = env["bus"]
    bus.get_quota_monitor().apply_collect_result(res, now=now)
    with bus._tx(write=False) as conn:
        exh = conn.execute("SELECT exhausted FROM quota_pools WHERE pool_key=?", (res["pool_key"],)).fetchone()[0]
    assert exh == 0, "estimated 0% must NEVER hard-exhaust pool"


def test_claude_not_logged_in_never_reports_100_and_dedups(env, tmp_path):
    now = time.time()
    home = tmp_path / "claude_home"
    pdir = home / "projects" / "proj1"
    pdir.mkdir(parents=True)
    dup_line = json.dumps({
        "timestamp": now, "requestId": "req-abc",
        "message": {"id": "msg-xyz", "model": "claude-sonnet-4", "usage": {"input_tokens": 100, "output_tokens": 50}},
    }) + "\n"
    jfile = pdir / "session.jsonl"
    jfile.write_text(dup_line * 3, encoding="utf-8")

    salt = load_or_create_salt(env["state"].folder)
    col = ClaudeLocalCollector()
    res1 = col.collect(member_key="inst:claude-code:1", home_path=str(home), salt=salt, now=now)
    assert res1["collect_status"] == "not_logged_in"
    assert res1["capability"] == "not_logged_in"
    assert res1["windows"] == []
    bus: RoomBus = env["bus"]
    bus.get_quota_monitor().apply_collect_result(res1, now=now)

    # Simulate truncation re-read with same seen_ids LRU.
    cur_map = {c["collector_id"]: {**c, "byte_offset": 0, "mtime_ns": int(jfile.stat().st_mtime_ns) + 100} for c in res1["cursors"]}
    res2 = col.collect(member_key="inst:claude-code:1", home_path=str(home), salt=salt, cursors=cur_map, now=now + 5)
    bus.get_quota_monitor().apply_collect_result(res2, now=now + 5)

    with bus._tx(write=False) as conn:
        daily = query_daily_usage(conn, days=7, now=now + 5)
        assert daily["total_tokens"] == 150, f"expected deduped 150, got {daily['total_tokens']}"
        assert daily["cost_usd"] is None
        ov = bus.get_quota_monitor().quota_overview(days=7, now=now + 5)
        pool = next(p for p in ov["pools"] if p["pool_key"] == res1["pool_key"])
        assert pool["remaining_pct_worst"] is None
        assert pool["remaining_pct_worst"] != 100.0


def test_ag_remaining_fraction_times_100_and_ls_not_running_not_exhausted(env, tmp_path):
    now = time.time()
    home = tmp_path / "ag_home"
    home.mkdir(parents=True)
    salt = load_or_create_salt(env["state"].folder)
    col = AntigravityLsCollector()
    mock_rpc = lambda _d: {"buckets": [{"bucket_id": "gemini", "window": "5h", "remaining_fraction": 0.65}]}
    res_ok = col.collect(member_key="inst:antigravity:1", home_path=str(home), salt=salt, rpc_fetcher=mock_rpc, now=now)
    assert res_ok["collect_status"] == "ok"
    assert res_ok["windows"][0]["remaining_pct"] == pytest.approx(65.0)  # NOT 35.0!

    # Now LS not running -> ls_not_running, pool exhausted remains 0.
    res_down = col.collect(member_key="inst:antigravity:1", home_path=str(home), salt=salt, rpc_fetcher=lambda _d: None, now=now + 60)
    assert res_down["collect_status"] == "ls_not_running"
    bus: RoomBus = env["bus"]
    bus.get_quota_monitor().apply_collect_result(res_down, now=now + 60)
    with bus._tx(write=False) as conn:
        exh = conn.execute("SELECT exhausted FROM quota_pools WHERE pool_key=?", (res_down["pool_key"],)).fetchone()[0]
    assert exh == 0


def test_opencode_consumption_only_cost_honest(env, tmp_path):
    now = time.time()
    oc_home = tmp_path / "oc_home"
    oc_home.mkdir()
    src_db = oc_home / "opencode.db"
    c = sqlite3.connect(str(src_db))
    c.execute("CREATE TABLE session_v2 (model TEXT, tokens_input INT, tokens_output INT, tokens_reasoning INT, tokens_cache_read INT, tokens_cache_write INT, cost REAL, updated_at REAL)")
    c.execute("INSERT INTO session_v2 VALUES ('gpt-5', 1000, 200, 0, 50, 0, 1.25, ?)", (now,))
    c.commit()
    c.close()

    salt = load_or_create_salt(env["state"].folder)
    res = OpenCodeDbCollector().collect(member_key="inst:opencode:1", home_path=str(oc_home), salt=salt, now=now)
    assert res["capability"] == "consumption_only"
    assert res["windows"] == []
    assert res["daily_usage"][0]["cost_usd"] == pytest.approx(1.25)
    bus: RoomBus = env["bus"]
    bus.get_quota_monitor().apply_collect_result(res, now=now)
    with bus._tx(write=False) as conn:
        daily = query_daily_usage(conn, days=7, now=now)
        assert daily["cost_usd"] == pytest.approx(1.25)
        assert daily["total_tokens"] == 1250


def test_daily_usage_incremental_vs_snapshot_upsert_semantics(env):
    bus: RoomBus = env["bus"]
    now = time.time()
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    with bus._tx() as conn:
        ensure_quota_schema(conn)
        # Incremental source (codex_jsonl): two writes SUM together.
        upsert_daily_usage_incremental(conn, day=day, source="codex_jsonl", home_key_hash="h_inc", pool_key="p1", member_key="m1", kind="codex", model="m", total_tokens=100, input_tokens=100, now=now)
        upsert_daily_usage_incremental(conn, day=day, source="codex_jsonl", home_key_hash="h_inc", pool_key="p1", member_key="m1", kind="codex", model="m", total_tokens=250, input_tokens=250, now=now + 1)
        # Snapshot source (obsidian_prism_cache): second write OVERWRITES (not sums).
        upsert_daily_usage_snapshot(conn, day=day, source="obsidian_prism_cache", home_key_hash="h_snap", pool_key="device_local", member_key="", kind="antigravity", model="g", total_tokens=500, input_tokens=500, now=now)
        upsert_daily_usage_snapshot(conn, day=day, source="obsidian_prism_cache", home_key_hash="h_snap", pool_key="device_local", member_key="", kind="antigravity", model="g", total_tokens=700, input_tokens=700, now=now + 1)

        inc_tot = conn.execute("SELECT total_tokens, cost_usd FROM quota_daily_usage WHERE home_key_hash='h_inc'").fetchone()
        snap_tot = conn.execute("SELECT total_tokens, cost_usd FROM quota_daily_usage WHERE home_key_hash='h_snap'").fetchone()
    assert inc_tot[0] == 350 and inc_tot[1] is None
    assert snap_tot[0] == 700 and snap_tot[1] is None


def test_shared_home_three_instances_counted_once_and_manual_merge(env, tmp_path):
    bus: RoomBus = env["bus"]
    shared = tmp_path / "shared_codex"
    (shared / "sessions").mkdir(parents=True)
    now = time.time()
    (shared / "sessions" / "r.jsonl").write_text(json.dumps({
        "type": "event_msg", "timestamp": now,
        "payload": {"type": "token_count", "turn_id": "t", "info": {"last_token_usage": {"input_tokens": 100, "output_tokens": 0, "total_tokens": 100}}},
    }) + "\n", encoding="utf-8")

    salt = load_or_create_salt(env["state"].folder)
    col = CodexJsonlCollector()
    pks = set()
    for i in range(3):
        r = col.collect(member_key=f"inst:codex:{i}", home_path=str(shared), salt=salt, now=now)
        pks.add(r["pool_key"])
        # Same file read with fresh cursors should still collapse by home_key_hash if identical delta not double-counted in pool.
        if i == 0:
            bus.get_quota_monitor().apply_collect_result(r, now=now)
    assert len(pks) == 1

    # Manual pool merge of two distinct homes.
    pk_a = compute_pool_key(salt, "codex", str(tmp_path / "home_a"))
    pk_b = compute_pool_key(salt, "codex", str(tmp_path / "home_b"))
    _seed_instance_pool(bus, "inst:codex:a", "codex", pk_a, home_path=str(tmp_path / "home_a"))
    _seed_instance_pool(bus, "inst:codex:b", "codex", pk_b, home_path=str(tmp_path / "home_b"))
    qm = bus.get_quota_monitor()
    res = qm.quota_action({"action": "merge_pools", "pool_key": pk_a, "other_pool_key": pk_b})
    assert res["ok"] is True and res["identity_basis"] == "manual_merged"
    with bus._tx(write=False) as conn:
        pa = conn.execute("SELECT pool_key FROM instance_quota WHERE member_key='inst:codex:a'").fetchone()[0]
        pb = conn.execute("SELECT pool_key FROM instance_quota WHERE member_key='inst:codex:b'").fetchone()[0]
        basis = conn.execute("SELECT identity_basis FROM quota_pools WHERE pool_key=?", (pk_a,)).fetchone()[0]
    assert pa == pb == pk_a and basis == "manual_merged"


def test_daily_usage_all_row_not_summed_with_model_rows(env):
    bus: RoomBus = env["bus"]
    now = time.time()
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    with bus._tx() as conn:
        ensure_quota_schema(conn)
        upsert_daily_usage_snapshot(conn, day=day, source="codex_jsonl", home_key_hash="hh1", pool_key="p1", member_key="m1", kind="codex", model="__all__", total_tokens=1000, now=now)
        upsert_daily_usage_snapshot(conn, day=day, source="codex_jsonl", home_key_hash="hh1", pool_key="p1", member_key="m1", kind="codex", model="gpt-x", total_tokens=600, now=now)
        upsert_daily_usage_snapshot(conn, day=day, source="codex_jsonl", home_key_hash="hh1", pool_key="p1", member_key="m1", kind="codex", model="gpt-y", total_tokens=400, now=now)
        daily = query_daily_usage(conn, days=7, now=now)
    assert daily["total_tokens"] == 1000


def test_alert_hysteresis_20_10_15_25_and_ack(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "告警滞回房间", "instance_refs": []})["room_id"]
    now = time.time()
    pk = "qpool_hyst_0001"
    # Test full sequence [50, 19, 18, 21, 26, 9, 14, 16, 23, 26]
    seq = [50, 19, 18, 21, 26, 9, 14, 16, 23, 26]
    emitted: list[tuple[int, str]] = []
    bands: list[str] = []
    with bus._tx() as conn:
        ensure_quota_schema(conn)
        upsert_pool_tx(conn, pool_key=pk, kind="codex", now=now)
        for idx, pct in enumerate(seq):
            al = evaluate_alert_hysteresis_tx(conn, pool_key=pk, window_key="w1", remaining_pct=float(pct), is_estimated=0, now=now + idx)
            if al:
                emitted.append((pct, al["level"]))
            b = conn.execute("SELECT alert_band FROM quota_alert_state WHERE pool_key=? AND window_key='w1'", (pk,)).fetchone()[0]
            bands.append(str(b))
        # Verify zero system spam messages inserted into room_messages.
        sys_cnt = conn.execute("SELECT COUNT(*) FROM room_messages WHERE room_id=? AND msg_type='system' AND text LIKE '%额度%'", (rid,)).fetchone()[0]
    assert emitted == [(19, "20"), (9, "10")]
    assert bands == ["ok", "low_20", "low_20", "low_20", "ok", "critical_10", "critical_10", "low_20", "low_20", "ok"]
    assert sys_cnt == 0

    ov = bus.get_quota_monitor().quota_overview(now=now + 20)
    aid = ov["active_alerts"][0]["alert_id"]
    bus.get_quota_monitor().quota_action({"action": "ack_alert", "alert_id": aid})
    ov2 = bus.get_quota_monitor().quota_overview(now=now + 21)
    assert all(a["alert_id"] != aid for a in ov2["active_alerts"])


def test_exhausted_blocks_delegate_reroutes_but_allows_chat(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "额度改派房间", "instance_refs": []})["room_id"]
    mk_s, fp_s = _make_member("rr-S")
    mk_a, fp_a = _make_member("rr-A")
    mk_b, fp_b = _make_member("rr-B")  # same pool as A
    mk_c, fp_c = _make_member("rr-C")  # different kind
    mk_d, fp_d = _make_member("rr-D")  # same kind, other pool, healthy
    for mk, fp in ((mk_s, fp_s), (mk_a, fp_a), (mk_b, fp_b), (mk_c, fp_c), (mk_d, fp_d)):
        _activate(bus, rid, mk, fp)
        _set_edge(bus, fp_s, fp, "delegate")
        _set_edge(bus, fp, fp_s, "message")

    _seed_instance_pool(bus, mk_a, "codex", "qpool_a", remaining_pct=0.0, exhausted=1)
    _seed_instance_pool(bus, mk_b, "codex", "qpool_a", remaining_pct=0.0, exhausted=1)
    _seed_instance_pool(bus, mk_c, "claude-code", "qpool_c", remaining_pct=95.0)
    _seed_instance_pool(bus, mk_d, "codex", "qpool_d", remaining_pct=85.0)

    res_del = bus.send(
        member_key=mk_s, node_fp=fp_s, room_id=rid, text="委派任务请执行",
        msg_type="delegate", target_member_keys=[mk_a], reroute_policy="same_kind_other_pool",
    )
    assert res_del["ok"] is True
    assert res_del["rerouted"] is True
    assert res_del["effective_targets"] == [mk_d]
    assert res_del["route_meta"]["requested_target"] == mk_a

    with bus._tx(write=False) as conn:
        tgts = [r[0] for r in conn.execute("SELECT member_key FROM room_message_targets WHERE message_id=?", (res_del["message_id"],)).fetchall()]
    assert tgts == [mk_d]

    # Plain chat to exhausted A still succeeds untouched.
    res_chat = bus.send(
        member_key=mk_s, node_fp=fp_s, room_id=rid, text="普通提醒你先休息",
        msg_type="chat", target_member_keys=[mk_a],
    )
    assert res_chat["ok"] is True and res_chat["rerouted"] is False and res_chat["effective_targets"] == [mk_a]


def test_no_peer_raises_without_writing_message(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "无备胎回滚房", "instance_refs": []})["room_id"]
    mk_s, fp_s = _make_member("np-S")
    mk_a, fp_a = _make_member("np-A")
    mk_b, fp_b = _make_member("np-B")
    mk_c, fp_c = _make_member("np-C")
    for mk, fp in ((mk_s, fp_s), (mk_a, fp_a), (mk_b, fp_b), (mk_c, fp_c)):
        _activate(bus, rid, mk, fp)
        _set_edge(bus, fp_s, fp, "delegate")

    _seed_instance_pool(bus, mk_a, "codex", "qpool_np_a", remaining_pct=0.0, exhausted=1)
    _seed_instance_pool(bus, mk_b, "codex", "qpool_np_a", remaining_pct=0.0, exhausted=1)
    _seed_instance_pool(bus, mk_c, "claude-code", "qpool_np_c", remaining_pct=90.0)

    with bus._tx(write=False) as conn:
        m_before = conn.execute("SELECT COUNT(*) FROM room_messages WHERE room_id=?", (rid,)).fetchone()[0]
        t_before = conn.execute("SELECT COUNT(*) FROM room_task_states WHERE room_id=?", (rid,)).fetchone()[0]

    with pytest.raises(RoomError) as exc_info:
        bus.send(
            member_key=mk_s, node_fp=fp_s, room_id=rid, text="应失败且不落库",
            msg_type="delegate", target_member_keys=[mk_a], reroute_policy="same_kind_other_pool",
        )
    assert exc_info.value.code == QUOTA_EXHAUSTED_NO_PEER
    rej = exc_info.value.details["candidates_rejected"]
    assert rej["same_pool"] == 1

    with bus._tx(write=False) as conn:
        m_after = conn.execute("SELECT COUNT(*) FROM room_messages WHERE room_id=?", (rid,)).fetchone()[0]
        t_after = conn.execute("SELECT COUNT(*) FROM room_task_states WHERE room_id=?", (rid,)).fetchone()[0]
    assert m_after == m_before and t_after == t_before


def test_reroute_never_bypasses_matrix_or_cross_room_boundary(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "矩阵防绕过房", "instance_refs": []})["room_id"]
    other_rid = bus.http_create_room({"title": "外房间", "instance_refs": []})["room_id"]
    mk_s, fp_s = _make_member("mx-S")
    mk_a, fp_a = _make_member("mx-A")
    mk_d, fp_d = _make_member("mx-D")  # in room, only 'message' edge (no delegate)
    mk_e, fp_e = _make_member("mx-E")  # outside room, full delegate edge
    mk_r, fp_r = _make_member("mx-R")  # remote member inside room
    for mk, fp in ((mk_s, fp_s), (mk_a, fp_a), (mk_d, fp_d), (mk_r, fp_r)):
        _activate(bus, rid, mk, fp)
    _activate(bus, other_rid, mk_e, fp_e)
    _set_edge(bus, fp_s, fp_a, "delegate")
    _set_edge(bus, fp_s, fp_d, "message")
    _set_edge(bus, fp_s, fp_e, "delegate")
    _set_edge(bus, fp_s, fp_r, "delegate")
    with bus._tx() as conn:
        conn.execute("UPDATE room_members SET member_kind='remote' WHERE room_id=? AND member_key=?", (rid, mk_r))

    _seed_instance_pool(bus, mk_a, "codex", "qpool_mx_a", remaining_pct=0.0, exhausted=1)
    _seed_instance_pool(bus, mk_d, "codex", "qpool_mx_d", remaining_pct=100.0)
    _seed_instance_pool(bus, mk_e, "codex", "qpool_mx_e", remaining_pct=100.0)
    _seed_instance_pool(bus, mk_r, "codex", "qpool_mx_r", remaining_pct=100.0)

    with pytest.raises(RoomError) as exc_info:
        bus.send(
            member_key=mk_s, node_fp=fp_s, room_id=rid, text="绝不能绕过矩阵或跨房或派给远程",
            msg_type="delegate", target_member_keys=[mk_a], reroute_policy="same_kind_other_pool",
        )
    assert exc_info.value.code == QUOTA_EXHAUSTED_NO_PEER
    rej = exc_info.value.details["candidates_rejected"]
    assert rej["matrix_denied"] == 1
    assert rej["remote_excluded"] == 1


def test_half_open_single_flight_across_processes(env):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "半开单飞房", "instance_refs": []})["room_id"]
    mk_s, fp_s = _make_member("ho-S")
    mk_a, fp_a = _make_member("ho-A")
    mk_b, fp_b = _make_member("ho-B")
    for mk, fp in ((mk_s, fp_s), (mk_a, fp_a), (mk_b, fp_b)):
        _activate(bus, rid, mk, fp)
        _set_edge(bus, fp_s, fp, "delegate")
        _set_edge(bus, fp, fp_s, "message")

    now = time.time()
    _seed_instance_pool(bus, mk_a, "codex", "qpool_ho_a", remaining_pct=0.0, exhausted=1, now=now)
    # Pool B circuit expired 1 second ago -> eligible for single-flight half-open probe.
    _seed_instance_pool(bus, mk_b, "codex", "qpool_ho_b", remaining_pct=0.0, exhausted=1, circuit_open_until=now - 1, now=now)

    db_path = str(env["db"])
    script = (
        "import sys, sqlite3, time\n"
        f"sys.path.insert(0, {REPO_SRC!r})\n"
        "from open_computeruse.quota_monitor import try_claim_half_open_tx\n"
        f"conn = sqlite3.connect({db_path!r}, timeout=20.0)\n"
        "conn.execute('PRAGMA busy_timeout=20000')\n"
        "conn.execute('BEGIN IMMEDIATE')\n"
        "ok = try_claim_half_open_tx(conn, 'qpool_ho_b', time.time())\n"
        "conn.commit()\n"
        "conn.close()\n"
        "print('CLAIMED' if ok else 'BUSY')\n"
    )
    p1 = subprocess.Popen([sys.executable, "-B", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    p2 = subprocess.Popen([sys.executable, "-B", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    o1, e1 = p1.communicate(timeout=20)
    o2, e2 = p2.communicate(timeout=20)
    assert p1.returncode == 0, e1
    assert p2.returncode == 0, e2
    results = sorted([o1.strip(), o2.strip()])
    assert results == ["BUSY", "CLAIMED"], results

    # Watchdog releases stuck half_open_inflight when no active task exists.
    with bus._tx() as conn:
        released = reset_stale_half_open_tx(conn, now=now + 400)
        ho_flag = conn.execute("SELECT half_open_inflight FROM quota_pools WHERE pool_key='qpool_ho_b'").fetchone()[0]
    assert released == 1 and ho_flag == 0

    # Successful result reply settles half_open_inflight and closes circuit breaker.
    r_del = bus.send(
        member_key=mk_s, node_fp=fp_s, room_id=rid, text="半开试探任务",
        msg_type="delegate", target_member_keys=[mk_a], reroute_policy="same_kind_other_pool",
    )
    assert r_del["half_open_probe"] is True and r_del["effective_targets"] == [mk_b]
    bus.send(
        member_key=mk_b, node_fp=fp_b, room_id=rid, text="试探完成",
        reply_to_message_id=r_del["message_id"], task_status="completed",
    )
    with bus._tx(write=False) as conn:
        pr = conn.execute("SELECT exhausted, circuit_open_until, half_open_inflight FROM quota_pools WHERE pool_key='qpool_ho_b'").fetchone()
    assert pr[0] == 0 and pr[1] is None and pr[2] == 0


def test_scheduler_lease_only_one_collector(env):
    bus: RoomBus = env["bus"]
    now = 10000.0
    with bus._tx() as conn:
        ensure_quota_schema(conn)
        got = [acquire_lease(conn, pid, now=now, lease_s=30.0) for pid in (101, 102, 103, 104)]
        assert got.count(True) == 1
        assert acquire_lease(conn, 101, now=now + 10.0, lease_s=30.0) is True
        assert acquire_lease(conn, 102, now=now + 15.0, lease_s=30.0) is False
        # After 30s expiry from last renewal (now+10 -> +40), PID 102 takes over.
        assert acquire_lease(conn, 102, now=now + 41.0, lease_s=30.0) is True
        owner = conn.execute("SELECT owner_pid FROM quota_scheduler_lease WHERE lock_name=?", (LOCK_GLOBAL_COLLECTOR,)).fetchone()[0]
        assert owner == 102


def test_cli_dispatcher_env_override_allowlist_and_default_untouched(env, tmp_path):
    custom_home = tmp_path / "codex_alt_home"
    custom_home.mkdir()
    disp = CliDispatcher(env["ctl"].hub)
    import io
    captured_envs: list[dict] = []

    def _fake_popen(*args, **kwargs):
        captured_envs.append(dict(kwargs.get("env") or {}))
        proc = MagicMock()
        proc.poll.return_value = 0
        proc.wait.return_value = 0
        proc.returncode = 0
        proc.pid = 4321
        proc.stdout = io.BytesIO(b"")
        return proc

    with (
        patch.object(disp, "_resolve_adapter_argv", return_value=["codex.exe", "exec", "hi"]),
        patch("open_computeruse.cli_dispatcher.subprocess.Popen", side_effect=_fake_popen),
        patch("open_computeruse.cli_dispatcher.WorkerJob"),
    ):
        disp.spawn(adapter="codex", prompt="hi", caller_agent_id="a1", cwd=str(tmp_path))
        disp.spawn(
            adapter="codex", prompt="hi", caller_agent_id="a1", cwd=str(tmp_path),
            child_env_overrides={
                "CODEX_HOME": str(custom_home),
                "PATH": "C:\\evil",
                "PYTHONPATH": "C:\\evil",
                "EVIL_KEY": "boom",
                "CLAUDE_CONFIG_DIR": "relative/not-abs",
            },
        )

    assert len(captured_envs) == 2
    assert captured_envs[1]["CODEX_HOME"] == str(custom_home)
    assert captured_envs[1].get("PATH") != "C:\\evil"
    assert "PYTHONPATH" not in captured_envs[1] or captured_envs[1]["PYTHONPATH"] != "C:\\evil"
    assert "EVIL_KEY" not in captured_envs[1]
    assert "CLAUDE_CONFIG_DIR" not in captured_envs[1]

    # AG cross-HOME spawn redirect defaults to OFF.
    bus: RoomBus = env["bus"]
    _seed_instance_pool(bus, "inst:antigravity:alt", "antigravity", "qpool_ag_alt", home_path=str(custom_home))
    with bus._tx(write=False) as conn:
        ov, err = build_spawn_env_overrides(conn, "inst:antigravity:alt", "agy")
    assert ov is None and err is not None and err["code"] == AG_HOME_REDIRECT_DISABLED


def test_agent_quota_mcp_hides_home_path_and_cannot_unblock(env, tmp_path):
    bus: RoomBus = env["bus"]
    secret_home = tmp_path / "private_secret_home_dir_9988"
    secret_home.mkdir()
    _seed_instance_pool(bus, "inst:codex:priv", "codex", "qpool_priv_1", home_path=str(secret_home), remaining_pct=42.0)

    mk_l, fp_l = _make_member("aq-local")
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

    import open_computeruse.room_tools as rt_mod
    orig_get = rt_mod.get_room_bus
    rt_mod.get_room_bus = lambda *_a, **_kw: bus
    try:
        register_room_mcp_tools(
            _register, mcp=_FakeMCP(), controls=env["ctl"], state=env["state"],
            identity_fn=lambda _ctx: (fp_l, "Local", "local", ""),
        )
        out = asyncio.run(registered["agent_quota"](None, action="list"))
        dump = json.dumps(out, ensure_ascii=False)
        assert out["ok"] is True
        assert str(secret_home) not in dump
        assert "private_secret_home_dir_9988" not in dump
        assert "home_path_resolved" not in dump

        # MCP cannot execute manual_unblock.
        bad = asyncio.run(registered["agent_quota"](None, action="manual_unblock"))
        assert bad["ok"] is False

        # Restricted remote middleware blocks agent_quota.
        guard = make_room_remote_tool_guard(env["ctl"], env["state"], bus=bus)
        bus.upsert_active_remote_principal("oc-remote-aq", client_name="Muse", alias="Muse")
        fake_ctx = SimpleNamespace(
            method="tools/call",
            params={"name": "agent_quota", "arguments": {}},
            request=SimpleNamespace(scope={"state": {"_ocu_interop_ingress_scope": "remote", "_gemini_oauth_client_id": "oc-remote-aq"}}),
        )
        g_out = asyncio.run(guard(fake_ctx, lambda _c: (_ for _ in ()).throw(AssertionError("should not reach handler"))))
        assert g_out["structuredContent"]["code"] == "REMOTE_TOOL_FORBIDDEN"
    finally:
        rt_mod.get_room_bus = orig_get


def test_cloud_quota_queries_disabled_by_default(env, tmp_path, monkeypatch):
    def _no_net(*args, **kwargs):
        raise AssertionError("default quota collection must NOT make outbound network calls!")

    monkeypatch.setattr(socket.socket, "connect", _no_net)
    monkeypatch.setattr(socket, "create_connection", _no_net)

    claude_home = tmp_path / "claude_cloud_off"
    claude_home.mkdir()
    (claude_home / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": "tok-dummy"}}), encoding="utf-8")
    bus: RoomBus = env["bus"]
    _seed_instance_pool(bus, "inst:claude-code:c1", "claude-code", "qpool_c1", home_path=str(claude_home))
    res = bus.get_quota_monitor().collect_now(enforce_throttle=False)
    assert res["ok"] is True and res["cloud_api_enabled"] is False


def test_quota_default_state_dir_and_antigravity_discovery(tmp_path, monkeypatch):
    from open_computeruse.core import Controls
    from open_computeruse.room_bus import RoomBus
    from open_computeruse.state import LocalState

    # Simulate production safe-mode .state dir under a repo root (outside pytest guard).
    proj = tmp_path / "repo"
    state_dir = proj / ".state"
    state_dir.mkdir(parents=True)
    (proj / "pyproject.toml").write_text('[project]\nname = "open-computeruse"\n', encoding="utf-8")

    # Simulate Full Access state dir.
    fa_root = tmp_path / "OpenComputerUse-FullAccess"
    fa_inst = fa_root / ("a" * 32)
    fa_inst.mkdir(parents=True)

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    st = LocalState(state_dir)
    st.initialize()
    ctl = Controls(st)
    bus = RoomBus(ctl, st, start_daemon=False)
    try:
        qm = bus.get_quota_monitor()
        assert qm._is_default_user_state_dir() is True
    finally:
        bus.close()
        ctl.shutdown()

    st_fa = LocalState(fa_inst)
    st_fa.initialize()
    ctl_fa = Controls(st_fa)
    bus_fa = RoomBus(ctl_fa, st_fa, start_daemon=False)
    try:
        qm_fa = bus_fa.get_quota_monitor()
        assert qm_fa._is_default_user_state_dir() is True
    finally:
        bus_fa.close()
        ctl_fa.shutdown()


def test_antigravity_nested_response_groups_and_json_rpc_fallback(tmp_path, monkeypatch):
    import io
    import json
    import urllib.error
    import urllib.request
    from open_computeruse.quota_collectors import AntigravityLsCollector

    daemon_dir = tmp_path / ".gemini" / "antigravity" / "daemon"
    daemon_dir.mkdir(parents=True)
    # Write a stale newest hub descriptor and a working older descriptor.
    older = daemon_dir / "hub_50001.json"
    newer = daemon_dir / "hub_50002.json"
    older.write_text(json.dumps({"pid": 999999, "httpPort": 50001, "csrfToken": "tok-old"}), encoding="utf-8")
    newer.write_text(json.dumps({"pid": 999998, "httpPort": 50002, "csrfToken": "tok-new"}), encoding="utf-8")
    import os
    os.utime(older, (1000.0, 1000.0))
    os.utime(newer, (2000.0, 2000.0))

    live_payload = {
        "response": {
            "groups": [
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {
                            "bucketId": "gemini-weekly",
                            "displayName": "Weekly Limit Remaining",
                            "window": "weekly",
                            "remainingFraction": 0.529568,
                            "resetTime": "2027-01-03T12:23:47Z",
                        },
                        {
                            "bucketId": "gemini-5h",
                            "displayName": "Five Hour Limit Remaining",
                            "window": "5h",
                            "remainingFraction": 1,
                            "resetTime": "2026-12-29T16:12:06Z",
                        },
                    ],
                },
                {
                    "displayName": "Claude and GPT models",
                    "buckets": [
                        {
                            "bucketId": "3p-weekly",
                            "displayName": "Weekly Limit Remaining",
                            "window": "weekly",
                            "remainingFraction": 0.31042624,
                            "resetTime": "2027-01-04T10:13:38Z",
                        },
                    ],
                },
            ]
        }
    }

    seen_calls = []

    class _FakeResp:
        def __init__(self, body: bytes):
            self._body = body

        def read(self, n=-1):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=2.0):
        ct = req.get_header("Content-type") or ""
        seen_calls.append((req.full_url, ct))
        if ":50002/" in req.full_url:
            raise urllib.error.URLError("connection refused")
        if ct != "application/json":
            raise urllib.error.HTTPError(req.full_url, 415, "Unsupported Media Type", {}, io.BytesIO(b""))
        return _FakeResp(json.dumps(live_payload).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setattr(AntigravityLsCollector, "_is_pid_alive", staticmethod(lambda pid: False))

    collector = AntigravityLsCollector()
    res = collector.collect(member_key="inst:antigravity:test", home_path=str(tmp_path), salt=b"test-salt")
    assert res["collect_status"] == "ok"
    assert seen_calls[0][1] == "application/json"
    assert any(":50001/" in u for u, _ in seen_calls)
    by_key = {w["window_key"]: w for w in res["windows"]}
    assert abs(by_key["gemini-weekly:weekly"]["remaining_pct"] - 52.9568) < 1e-3
    assert abs(by_key["gemini-5h:5h"]["remaining_pct"] - 100.0) < 1e-3
    assert abs(by_key["3p-weekly:weekly"]["remaining_pct"] - 31.042624) < 1e-3
    assert by_key["gemini-weekly:weekly"]["meta"]["group"] == "Gemini Models"
    assert by_key["3p-weekly:weekly"]["meta"]["group"] == "Claude and GPT models"


def test_opencode_time_updated_and_json_model_id_cleanup(tmp_path):
    import json
    import sqlite3
    from open_computeruse.quota_collectors import OpenCodeDbCollector

    db_dir = tmp_path / ".local" / "share" / "opencode"
    db_dir.mkdir(parents=True)
    db_file = db_dir / "opencode.db"
    con = sqlite3.connect(str(db_file))
    try:
        con.execute(
            "CREATE TABLE session_v2 ("
            "id TEXT, tokens_input INTEGER, tokens_output INTEGER, tokens_reasoning INTEGER, "
            "tokens_cache_read INTEGER, tokens_cache_write INTEGER, cost REAL, model TEXT, time_updated INTEGER)"
        )
        # Two distinct UTC days in epoch milliseconds.
        con.execute(
            "INSERT INTO session_v2 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s1", 100, 20, 5, 0, 0, 0.0, json.dumps({"id": "hy4-flash-free", "providerID": "opencode"}), 1798329600000),
        )
        con.execute(
            "INSERT INTO session_v2 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s2", 50, 10, 0, 0, 0, 0.0, json.dumps({"id": "gpt-5-mini", "providerID": "openai"}), 1798416000000),
        )
        con.commit()
    finally:
        con.close()

    res = OpenCodeDbCollector().collect(member_key="inst:opencode:default", home_path=str(db_dir), salt=b"test-salt")
    assert res["collect_status"] == "ok"
    models = {r["model"] for r in res["daily_usage"]}
    days = {r["day"] for r in res["daily_usage"]}
    assert "hy4-flash-free" in models
    assert "openai/gpt-5-mini" in models
    assert len(days) == 2


def test_codex_skips_oversized_jsonl_line_and_reads_rate_limits(env, tmp_path):
    now = time.time()
    home = tmp_path / "codex_giant"
    sdir = home / "sessions"
    sdir.mkdir(parents=True)
    jfile = sdir / "rollout-giant.jsonl"
    giant_line = json.dumps({"type": "response_item", "payload": {"blob": "A" * (5 * 1024 * 1024)}}) + "\n"
    rl_line = json.dumps({
        "type": "event_msg",
        "timestamp": now,
        "payload": {
            "type": "token_count",
            "turn_id": "tg1",
            "rate_limits": {
                "limit_id": "codex",
                "plan_type": "plus",
                "primary": {"used_percent": 44.0, "resets_at": now + 3600, "window_minutes": 300},
                "secondary": {"used_percent": 54.0, "resets_at": now + 86400 * 5, "window_minutes": 10080},
            },
            "info": {"last_token_usage": {"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}},
        },
    }) + "\n"
    jfile.write_text(giant_line + rl_line, encoding="utf-8")

    salt = load_or_create_salt(env["state"].folder)
    res = CodexJsonlCollector().collect(member_key="inst:codex:giant", home_path=str(home), salt=salt, now=now)
    assert res["collect_status"] == "ok"
    wmap = {w["window_key"]: w for w in res["windows"]}
    assert "codex:primary_300m" in wmap
    assert "codex:secondary_10080m" in wmap
    assert wmap["codex:primary_300m"]["remaining_pct"] == pytest.approx(56.0)
    assert wmap["codex:secondary_10080m"]["remaining_pct"] == pytest.approx(46.0)
    assert res["cursors"][0]["byte_offset"] == jfile.stat().st_size


def test_codex_eof_cursor_recovers_rate_limits_without_double_counting(env, tmp_path):
    now = time.time()
    home = tmp_path / "codex_eof"
    sdir = home / "sessions"
    sdir.mkdir(parents=True)
    jfile = sdir / "rollout-eof.jsonl"
    jfile.write_text(json.dumps({
        "type": "event_msg",
        "timestamp": now,
        "payload": {
            "type": "token_count",
            "turn_id": "teof1",
            "rate_limits": {
                "limit_id": "codex",
                "primary": {"used_percent": 25.0, "resets_at": now + 3600, "window_minutes": 300},
            },
            "info": {"last_token_usage": {"input_tokens": 200, "output_tokens": 50, "total_tokens": 250}},
        },
    }) + "\n", encoding="utf-8")

    salt = load_or_create_salt(env["state"].folder)
    col = CodexJsonlCollector()
    res1 = col.collect(member_key="inst:codex:eof", home_path=str(home), salt=salt, now=now)
    bus: RoomBus = env["bus"]
    bus.get_quota_monitor().apply_collect_result(res1, now=now)

    # Simulate cursor already at EOF while pool windows were cleared (e.g., salt migration).
    cur_map = {c["collector_id"]: c for c in res1["cursors"]}
    with bus._tx(write=True) as conn:
        conn.execute("DELETE FROM quota_windows WHERE pool_key=?", (res1["pool_key"],))
    res2 = col.collect(member_key="inst:codex:eof", home_path=str(home), salt=salt, cursors=cur_map, now=now + 5)
    assert res2["collect_status"] == "ok"
    assert res2["daily_usage"] == []
    assert res2["minute_buckets"] == []
    assert len(res2["windows"]) == 1
    assert res2["windows"][0]["remaining_pct"] == pytest.approx(75.0)
    bus.get_quota_monitor().apply_collect_result(res2, now=now + 5)
    with bus._tx(write=False) as conn:
        daily = query_daily_usage(conn, days=7, now=now + 5)
        assert daily["total_tokens"] == 250


def test_quota_overview_relinks_orphan_daily_usage(env, tmp_path):
    now = time.time()
    home = tmp_path / "codex_relink"
    home.mkdir(parents=True)
    bus: RoomBus = env["bus"]
    qm = bus.get_quota_monitor()
    from open_computeruse.quota_monitor import compute_home_key_hash, upsert_pool_tx

    active_pk = "qpool_active_codex"
    orphan_pk = "qpool_orphan_codex"
    hhash = compute_home_key_hash(str(home))
    with bus._tx(write=True) as conn:
        upsert_pool_tx(conn, pool_key=active_pk, kind="codex", identity_basis="home_dir_assumed", now=now)
        upsert_pool_tx(conn, pool_key=orphan_pk, kind="codex", identity_basis="home_dir_assumed", now=now)
        conn.execute(
            """
            INSERT INTO instance_quota (
                member_key, kind, profile_fingerprint, pool_key, manual_pool_key,
                home_path_resolved, home_source, collector_kind, capability,
                allow_dispatch_spawn, last_collect_at, collect_status, collect_message, updated_at
            ) VALUES (?, 'codex', '', ?, '', ?, 'default_home', 'codex_local', 'direct_when_observed', 0, ?, 'ok', '', ?)
            """,
            ("inst:codex:default", active_pk, str(home), now, now),
        )
        conn.execute(
            """
            INSERT INTO quota_daily_usage (
                day, source, home_key_hash, pool_key, member_key, kind, model, granularity,
                input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                reasoning_tokens, total_tokens, cost_usd, updated_at
            ) VALUES ('2026-12-29', 'codex_jsonl', ?, ?, 'inst:codex:default', 'codex', 'gpt-5', 'config_home', 100, 50, 0, 0, 0, 150, NULL, ?)
            """,
            (hhash, orphan_pk, now),
        )

    qm.quota_overview(days=7, now=now)
    with bus._tx(write=False) as conn:
        pools = {r[0] for r in conn.execute("SELECT pool_key FROM quota_pools").fetchall()}
        assert active_pk in pools
        assert orphan_pk not in pools
        relinked_pk = conn.execute("SELECT pool_key FROM quota_daily_usage WHERE home_key_hash=?", (hhash,)).fetchone()[0]
        assert relinked_pk == active_pk


def test_codex_midfile_stale_rate_limits_overridden_by_eof_tail(env, tmp_path):
    now = time.time()
    home = tmp_path / "codex_eof_override"
    sdir = home / "sessions"
    sdir.mkdir(parents=True)
    jfile = sdir / "rollout-override.jsonl"
    # First chunk (incremental read stops before EOF because of giant middle line) has old rate_limits.
    old_line = json.dumps({
        "type": "event_msg",
        "timestamp": now - 7200,
        "payload": {
            "type": "token_count",
            "turn_id": "t_old",
            "rate_limits": {
                "limit_id": "codex",
                "primary": {"used_percent": 62.0, "resets_at": now - 3600, "window_minutes": 300},
                "secondary": {"used_percent": 55.0, "resets_at": now + 86400 * 3, "window_minutes": 10080},
            },
            "info": {"last_token_usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}},
        },
    }) + "\n"
    pad = json.dumps({"type": "response_item", "payload": {"blob": "B" * (5 * 1024 * 1024)}}) + "\n"
    new_line = json.dumps({
        "type": "event_msg",
        "timestamp": now - 60,
        "payload": {
            "type": "token_count",
            "turn_id": "t_new",
            "rate_limits": {
                "limit_id": "codex",
                "primary": {"used_percent": 15.0, "resets_at": now + 14400, "window_minutes": 300},
                "secondary": {"used_percent": 5.0, "resets_at": now + 86400 * 6, "window_minutes": 10080},
            },
            "info": {"last_token_usage": {"input_tokens": 50, "output_tokens": 10, "total_tokens": 60}},
        },
    }) + "\n"
    jfile.write_text(old_line + pad + new_line, encoding="utf-8")

    salt = load_or_create_salt(env["state"].folder)
    res = CodexJsonlCollector().collect(member_key="inst:codex:ovr", home_path=str(home), salt=salt, now=now)
    assert res["collect_status"] == "ok"
    wmap = {w["window_key"]: w for w in res["windows"]}
    assert wmap["codex:primary_300m"]["remaining_pct"] == pytest.approx(85.0)
    assert wmap["codex:secondary_10080m"]["remaining_pct"] == pytest.approx(95.0)


def test_codex_live_oauth_usage_api_gated_and_fallback(env, tmp_path):
    now = time.time()
    home = tmp_path / "codex_oauth"
    home.mkdir(parents=True)
    (home / "auth.json").write_text(
        json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "tok-test", "account_id": "acct-1"}}),
        encoding="utf-8",
    )
    sdir = home / "sessions"
    sdir.mkdir(parents=True)
    (sdir / "rollout-local.jsonl").write_text(json.dumps({
        "type": "event_msg",
        "timestamp": now - 7200,
        "payload": {
            "type": "token_count",
            "turn_id": "tl1",
            "rate_limits": {
                "limit_id": "codex",
                "primary": {"used_percent": 62.0, "resets_at": now - 3600, "window_minutes": 300},
            },
        },
    }) + "\n", encoding="utf-8")

    calls = []

    class _FakeProbe:
        def __init__(self, resp):
            self.resp = resp

        def fetch_codex_usage(self, access_token, account_id=None):
            calls.append((access_token, account_id))
            return self.resp

    salt = load_or_create_salt(env["state"].folder)

    # Disabled: NEVER invokes probe.
    res_off = CodexJsonlCollector().collect(
        member_key="inst:codex:oa", home_path=str(home), salt=salt,
        cloud_api_enabled=False, cloud_probe=_FakeProbe({"rate_limit": {}}), now=now,
    )
    assert calls == []
    assert res_off["collect_status"] == "stale"

    # Enabled + valid response: live 88% / 98% direct_oauth_api, stale=0.
    live_payload = {
        "plan_type": "plus",
        "rate_limit": {
            "limit_reached": False,
            "primary_window": {"used_percent": 12, "limit_window_seconds": 18000, "reset_at": now + 15000},
            "secondary_window": {"used_percent": 2, "limit_window_seconds": 604800, "reset_at": now + 600000},
        },
    }
    res_on = CodexJsonlCollector().collect(
        member_key="inst:codex:oa", home_path=str(home), salt=salt,
        cloud_api_enabled=True, cloud_probe=_FakeProbe(live_payload), now=now,
    )
    assert calls == [("tok-test", "acct-1")]
    assert res_on["collect_status"] == "ok"
    assert res_on["capability"] == "direct_remaining"
    wmap = {w["window_key"]: w for w in res_on["windows"]}
    assert wmap["codex:primary_300m"]["remaining_pct"] == pytest.approx(88.0)
    assert wmap["codex:primary_300m"]["source"] == "direct_oauth_api"
    assert wmap["codex:primary_300m"]["stale"] == 0
    assert wmap["codex:secondary_10080m"]["remaining_pct"] == pytest.approx(98.0)

    # Enabled + HTTP 401: gracefully falls back to local JSONL windows.
    res_401 = CodexJsonlCollector().collect(
        member_key="inst:codex:oa", home_path=str(home), salt=salt,
        cloud_api_enabled=True, cloud_probe=_FakeProbe({"_http_status": 401}), now=now,
    )
    assert res_401["collect_status"] == "stale"
    assert res_401["windows"][0]["source"] == "direct_file"


def test_hub_lease_force_takeover_and_renew_blocks_stale_stdio(env):
    from pathlib import Path

    now = time.time()
    bus: RoomBus = env["bus"]
    qm = bus.get_quota_monitor()
    hr_path = Path(bus.db_path).resolve().parent / "hub-runtime.json"
    hr_path.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")

    with bus._tx(write=True) as conn:
        # Simulate stale stdio child currently holding an unexpired lease.
        assert acquire_lease(conn, 999999, now=now, lease_s=30.0) is True
        # Normal acquire must respect unexpired lease.
        assert acquire_lease(conn, os.getpid(), now=now + 5.0, lease_s=30.0) is False
        # Hub force_takeover immediately reclaims ownership.
        assert acquire_lease(conn, os.getpid(), now=now + 5.0, lease_s=45.0, force_takeover=True) is True
        owner = conn.execute("SELECT owner_pid FROM quota_scheduler_lease WHERE lock_name=?", (LOCK_GLOBAL_COLLECTOR,)).fetchone()[0]
        assert owner == os.getpid()

    # Heartbeat renewal keeps lease alive past 30s so stale PID cannot steal it.
    assert qm.renew_hub_lease_if_owner(now=now + 20.0, lease_s=45.0) is True
    with bus._tx(write=True) as conn:
        assert acquire_lease(conn, 999999, now=now + 60.0, lease_s=30.0) is False


def test_opencode_config_profile_merges_with_local_share_default(env, tmp_path):
    now = time.time()
    fake_home = tmp_path / "oc_user"
    cfg_dir = fake_home / ".config" / "opencode"
    data_dir = fake_home / ".local" / "share" / "opencode"
    cfg_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)
    fp = "a" * 64
    bus: RoomBus = env["bus"]
    qm = bus.get_quota_monitor()
    prof_dir = qm._state_dir() / "agent-profiles" / "opencode"
    prof_dir.mkdir(parents=True, exist_ok=True)
    (prof_dir / f"{fp}.json").write_text(
        json.dumps({"schema_version": 1, "kind": "opencode", "isolation_root": str(cfg_dir)}),
        encoding="utf-8",
    )

    # Pre-seed stale :default row and stale profile row pointing to .config/opencode.
    with bus._tx(write=True) as conn:
        conn.execute(
            """
            INSERT INTO instance_quota (
                member_key, kind, profile_fingerprint, pool_key, manual_pool_key,
                home_path_resolved, home_source, collector_kind, capability,
                allow_dispatch_spawn, last_collect_at, collect_status, collect_message, updated_at
            ) VALUES ('inst:opencode:default', 'opencode', '', 'qpool_oc_old', '', ?, 'default_home', 'opencode_local_db', 'consumption_only', 0, ?, 'ok', '', ?)
            """,
            (str(data_dir), now, now),
        )
        conn.execute(
            """
            INSERT INTO instance_quota (
                member_key, kind, profile_fingerprint, pool_key, manual_pool_key,
                home_path_resolved, home_source, collector_kind, capability,
                allow_dispatch_spawn, last_collect_at, collect_status, collect_message, updated_at
            ) VALUES (?, 'opencode', '', 'qpool_oc_cfg', '', ?, 'profile:isolation_root', 'opencode_local_db', 'consumption_only', 0, ?, 'ok', '', ?)
            """,
            (f"inst:opencode:{fp}", str(cfg_dir), now, now),
        )

    qm.sync_discovered_instances(now=now, include_default_homes=False)
    with bus._tx(write=False) as conn:
        rows = conn.execute("SELECT member_key, home_path_resolved FROM instance_quota WHERE kind='opencode'").fetchall()
        assert len(rows) == 1
        assert rows[0][0] == f"inst:opencode:{fp}"
        assert os.path.normcase(os.path.realpath(rows[0][1])) == os.path.normcase(os.path.realpath(str(data_dir)))
