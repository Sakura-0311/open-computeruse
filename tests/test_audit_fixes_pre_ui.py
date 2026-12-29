"""Pre-UI-freeze audit remediation regression tests (B01-B09, I01-I15, O01-O06)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from open_computeruse.core import Controls
from open_computeruse.interop import fingerprint_from_credential_material
from open_computeruse.quota_collectors import CodexJsonlCollector, collect_instance_quota
from open_computeruse.quota_monitor import (
    QuotaMonitor,
    bind_half_open_probe_msg_tx,
    compute_home_key_hash,
    compute_pool_key,
    ensure_quota_schema,
    query_daily_usage,
    query_sliding_window_tokens,
    reset_stale_half_open_tx,
    set_setting_tx,
    settle_half_open_probe_tx,
    try_claim_half_open_tx,
    upsert_pool_tx,
    upsert_window_tx,
)
from open_computeruse.quota_router import QUOTA_EXHAUSTED_NO_PEER, _target_quota_status, select_spawn_target
from open_computeruse.room_bus import (
    IDEMPOTENCY_PAYLOAD_MISMATCH,
    INVALID_ARGUMENT,
    RoomBus,
    RoomError,
    close_all_room_buses,
)
from open_computeruse.room_remote_guard import REMOTE_ALLOWED_TOOL_NAMES
from open_computeruse.room_summarizer import (
    build_summary_context,
    ensure_summary_schema,
    tick_summaries,
)
from open_computeruse.room_wake import RoomWakeHub, agent_wait
from open_computeruse.state import LocalState

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


def _make_bus(tmp_path: Path):
    st = LocalState(folder=tmp_path / "state")
    ctl = Controls(state=st)
    bus = RoomBus(controls=ctl, state=st, start_daemon=False)
    return ctl, st, bus


def _cleanup(ctl, bus):
    try:
        bus.close()
    except Exception:
        pass
    try:
        close_all_room_buses()
    except Exception:
        pass
    try:
        it = getattr(ctl, "interop", None)
        if it is not None and getattr(it, "_conn", None) is not None:
            it._conn.close()
            it._conn = None
    except Exception:
        pass


def _member(tag: str) -> tuple[str, str]:
    fp = fingerprint_from_credential_material(f"audit-cred-{tag}")
    return f"cred:{fp}", fp


def _grant_edge(bus: RoomBus, fp_a: str, fp_b: str, level: str = "message") -> None:
    with bus._tx(write=True) as conn:
        conn.execute("UPDATE interop_policy SET delegate=1 WHERE id=1")
        conn.execute(
            "INSERT INTO interop_matrix (commander_fp, target_fp, level, risk_acknowledged, approved_at, approved_by) "
            "VALUES (?, ?, ?, 1, ?, 'local_user') "
            "ON CONFLICT(commander_fp, target_fp) DO UPDATE SET level=excluded.level, risk_acknowledged=1",
            (fp_a, fp_b, level, time.time()),
        )


def _write_desktop_profile(
    state_dir: Path,
    kind: str,
    stem: str,
    *,
    isolation_root: str,
    user_data_dir: str = "",
    alias: str = "",
    display_name: str = "",
    manual: bool = True,
) -> Path:
    """Write a profile JSON matching LocalAgentConnector.Profiles.cs serialization."""
    if kind == "antigravity":
        prof_dir = state_dir / "antigravity-profiles"
        payload = {
            "home": isolation_root,
            "user_data_dir": user_data_dir,
            "alias": alias,
            "display_name": display_name or alias or "Antigravity",
        }
    else:
        prof_dir = state_dir / "agent-profiles" / kind
        payload = {
            "schema_version": 1,
            "kind": kind,
            "isolation_root": isolation_root,
            "user_data_dir": user_data_dir,
            "alias": alias,
            "display_name": display_name or alias or kind,
            "manual": manual,
        }
    prof_dir.mkdir(parents=True, exist_ok=True)
    path = prof_dir / f"{stem}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_b01_quota_auto_discovers_instances_from_empty_db(tmp_path, monkeypatch):
    for ev in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "OPENCODE_CONFIG_DIR"):
        monkeypatch.delenv(ev, raising=False)
    ctl, st, bus = _make_bus(tmp_path)
    try:
        now = time.time()
        # 1. Real Codex desktop profile using isolation_root (with sessions directly inside).
        codex_home = tmp_path / "codex_home"
        sess_dir = codex_home / "sessions"
        sess_dir.mkdir(parents=True)
        (sess_dir / "rollout-1.jsonl").write_text(
            json.dumps({
                "type": "event_msg",
                "timestamp": now,
                "payload": {
                    "type": "token_count",
                    "info": {"last_token_usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}},
                    "rate_limits": {"primary": {"used_percent": 30, "resets_at": int(now + 3600)}},
                },
            }) + "\n",
            encoding="utf-8",
        )
        stem_codex = hashlib.sha256(b"codex-prof-1").hexdigest()
        _write_desktop_profile(st.folder, "codex", stem_codex, isolation_root=str(codex_home), alias="Codex Auto")

        # 2. Real Claude desktop profile where isolation_root is the user home containing .claude/.
        claude_root = tmp_path / "claude_root"
        claude_cfg = claude_root / ".claude"
        (claude_cfg / "projects").mkdir(parents=True)
        (claude_cfg / ".credentials.json").write_text(
            json.dumps({"claudeAiOauth": {"accessToken": "tok-synth"}}),
            encoding="utf-8",
        )
        (claude_cfg / "projects" / "p1.jsonl").write_text(
            json.dumps({
                "timestamp": now,
                "requestId": "req-b01",
                "message": {"id": "msg-b01", "model": "claude-sonnet", "usage": {"input_tokens": 20, "output_tokens": 10}},
            }) + "\n",
            encoding="utf-8",
        )
        stem_claude = hashlib.sha256(b"claude-prof-1").hexdigest()
        _write_desktop_profile(st.folder, "claude-code", stem_claude, isolation_root=str(claude_root), alias="Claude Auto")

        # 3. Real OpenCode desktop profile using .config/opencode while db sits at .local/share/opencode/opencode.db.
        oc_root = tmp_path / "oc_root"
        oc_cfg = oc_root / ".config" / "opencode"
        oc_cfg.mkdir(parents=True)
        oc_db_dir = oc_root / ".local" / "share" / "opencode"
        oc_db_dir.mkdir(parents=True)
        oc_db = sqlite3.connect(str(oc_db_dir / "opencode.db"))
        oc_db.execute(
            "CREATE TABLE session_v2 (tokens_input INTEGER, tokens_output INTEGER, tokens_reasoning INTEGER, "
            "tokens_cache_read INTEGER, tokens_cache_write INTEGER, cost REAL, model TEXT, updated_at REAL)"
        )
        oc_db.execute("INSERT INTO session_v2 VALUES (10, 15, 0, 0, 0, 0.05, 'oc-model', ?)", (now,))
        oc_db.commit()
        oc_db.close()
        stem_oc = hashlib.sha256(b"oc-prof-1").hexdigest()
        _write_desktop_profile(st.folder, "opencode", stem_oc, isolation_root=str(oc_cfg), alias="OC Auto")

        # 4. Two broken empty-HOME profiles MUST remain unresolved (no blank pool collision, skipped from collect).
        stem_empty1 = hashlib.sha256(b"codex-empty-1").hexdigest()
        stem_empty2 = hashlib.sha256(b"codex-empty-2").hexdigest()
        _write_desktop_profile(st.folder, "codex", stem_empty1, isolation_root="", alias="Empty 1")
        _write_desktop_profile(st.folder, "codex", stem_empty2, isolation_root="", alias="Empty 2")

        qm = QuotaMonitor(bus)
        res = qm.collect_now(now=now, enforce_throttle=False)
        assert res["ok"] is True and res["errors"] == 0
        by_mk = {r["member_key"]: r for r in res["results"]}
        assert by_mk[f"inst:codex:{stem_codex}"]["status"] == "ok"
        assert by_mk[f"inst:claude-code:{stem_claude}"]["status"] == "ok"
        assert by_mk[f"inst:opencode:{stem_oc}"]["status"] == "ok"
        assert by_mk[f"inst:codex:{stem_empty1}"].get("skipped") is True
        assert by_mk[f"inst:codex:{stem_empty1}"]["status"] == "unresolved_home"
        assert by_mk[f"inst:codex:{stem_empty2}"].get("skipped") is True

        with bus._tx(write=False) as conn:
            codex_row = conn.execute(
                "SELECT home_path_resolved, pool_key, collect_status FROM instance_quota WHERE member_key=?",
                (f"inst:codex:{stem_codex}",),
            ).fetchone()
            assert Path(codex_row["home_path_resolved"]).resolve() == codex_home.resolve()
            assert codex_row["pool_key"].startswith("qpool_")
            w_codex = conn.execute(
                "SELECT remaining_pct FROM quota_windows WHERE pool_key=? AND window_key='codex:primary_300m'",
                (codex_row["pool_key"],),
            ).fetchone()
            assert w_codex is not None and abs(float(w_codex["remaining_pct"]) - 70.0) < 1e-6

            claude_row = conn.execute(
                "SELECT home_path_resolved, pool_key FROM instance_quota WHERE member_key=?",
                (f"inst:claude-code:{stem_claude}",),
            ).fetchone()
            assert Path(claude_row["home_path_resolved"]).resolve() == claude_cfg.resolve()

            oc_row = conn.execute(
                "SELECT home_path_resolved, pool_key FROM instance_quota WHERE member_key=?",
                (f"inst:opencode:{stem_oc}",),
            ).fetchone()
            assert Path(oc_row["home_path_resolved"]).resolve() == oc_cfg.resolve()

            for empty_stem in (stem_empty1, stem_empty2):
                er = conn.execute(
                    "SELECT home_path_resolved, pool_key, collect_status FROM instance_quota WHERE member_key=?",
                    (f"inst:codex:{empty_stem}",),
                ).fetchone()
                assert er["home_path_resolved"] == ""
                assert er["pool_key"] == ""
                assert er["collect_status"] == "pending_observation"

            usage = query_daily_usage(conn, days=7, now=now)
            by_src = {r["source"]: r["total_tokens"] for r in usage["rows"]}
            assert by_src.get("codex_jsonl") == 15
            assert by_src.get("claude_jsonl") == 30
            assert by_src.get("opencode_db") == 25

        # 5. Unresolved-HOME instance for a kind must NOT suppress default HOME discovery.
        fake_home = tmp_path / "fake_user_home"
        (fake_home / ".codex" / "sessions").mkdir(parents=True)
        monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))
        ctl2, st2, bus2 = _make_bus(tmp_path / "sub_default")
        try:
            stem_bad = hashlib.sha256(b"codex-only-empty").hexdigest()
            _write_desktop_profile(st2.folder, "codex", stem_bad, isolation_root="", alias="Only Empty")
            qm2 = QuotaMonitor(bus2)
            qm2.sync_discovered_instances(now=now, include_default_homes=True)
            with bus2._tx(write=False) as conn:
                def_row = conn.execute(
                    "SELECT home_path_resolved FROM instance_quota WHERE member_key='inst:codex:default'"
                ).fetchone()
            assert def_row is not None and Path(def_row["home_path_resolved"]).resolve() == (fake_home / ".codex").resolve()
        finally:
            _cleanup(ctl2, bus2)
    finally:
        _cleanup(ctl, bus)


def test_b02_quota_cursors_loaded_and_shared_home_deduped(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    ctl, st, bus = _make_bus(tmp_path)
    try:
        codex_home = tmp_path / "shared_codex_home"
        sess_dir = codex_home / "sessions"
        sess_dir.mkdir(parents=True)
        now = time.time()
        (sess_dir / "rollout-fixed.jsonl").write_text(
            json.dumps({
                "type": "event_msg",
                "timestamp": now,
                "payload": {
                    "type": "token_count",
                    "info": {"last_token_usage": {"input_tokens": 30, "output_tokens": 12, "total_tokens": 42}},
                    "rate_limits": {"primary": {"used_percent": 20, "resets_at": int(now + 3600)}},
                },
            }) + "\n",
            encoding="utf-8",
        )
        stem_a = hashlib.sha256(b"shared-a").hexdigest()
        stem_b = hashlib.sha256(b"shared-b").hexdigest()
        for nm, st_h in (("Shared A", stem_a), ("Shared B", stem_b)):
            _write_desktop_profile(st.folder, "codex", st_h, isolation_root=str(codex_home), alias=nm)

        # 1. Interleaved concurrent collection across TWO separate QuotaMonitor instances
        #    synchronized inside collect_instance_quota so both read the old cursor before committing.
        import open_computeruse.quota_collectors as qc_mod

        orig_collect = qc_mod.collect_instance_quota
        barrier = threading.Barrier(2)
        entered_lock = threading.Lock()
        entered = [0]

        def _sync_collect(*args, **kwargs):
            out = orig_collect(*args, **kwargs)
            with entered_lock:
                do_wait = entered[0] < 2
                entered[0] += 1
            if do_wait:
                barrier.wait(timeout=5.0)
            return out

        qm1 = QuotaMonitor(bus)
        qm2 = QuotaMonitor(bus)
        res_holder: dict[str, dict] = {}
        err_holder: list[BaseException] = []

        def _run(tag: str, qm: QuotaMonitor):
            try:
                res_holder[tag] = qm.collect_now(now=now, enforce_throttle=False)
            except BaseException as exc:
                err_holder.append(exc)

        with patch.object(qc_mod, "collect_instance_quota", side_effect=_sync_collect):
            t1 = threading.Thread(target=_run, args=("t1", qm1))
            t2 = threading.Thread(target=_run, args=("t2", qm2))
            t1.start()
            t2.start()
            t1.join(timeout=10.0)
            t2.join(timeout=10.0)

        assert not err_holder, f"unexpected thread errors: {err_holder}"
        assert res_holder["t1"]["errors"] == 0 and res_holder["t2"]["errors"] == 0
        assert res_holder["t1"]["collected"] == 2 and res_holder["t2"]["collected"] == 2

        with bus._tx(write=False) as conn:
            usage_conc = query_daily_usage(conn, days=7, now=now)
        assert usage_conc["total_tokens"] == 42, f"expected 42 under interleaved collection, got {usage_conc}"

        # 2. Serial repeated collection on same monitor + concurrent same-monitor threads.
        r_ser = qm1.collect_now(now=now + 30.0, enforce_throttle=False)
        assert r_ser["collected"] == 2 and r_ser["errors"] == 0
        with bus._tx(write=False) as conn:
            usage_ser = query_daily_usage(conn, days=7, now=now + 30.0)
        assert usage_ser["total_tokens"] == 42, f"expected 42 after serial replay, got {usage_ser}"
    finally:
        _cleanup(ctl, bus)


def test_b03_five_hour_sliding_budget_estimation_persists_across_empty_polls(tmp_path, monkeypatch):
    for ev in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(ev, raising=False)
    ctl, st, bus = _make_bus(tmp_path)
    try:
        base_t = 1766900000.0  # Fixed timestamp aligned nicely for 5h window arithmetic.
        salt = b"x" * 32

        # 1. Codex via QuotaMonitor (budget=100, initial 42 tokens at T).
        codex_home = tmp_path / "codex_est_home"
        sess_dir = codex_home / "sessions"
        sess_dir.mkdir(parents=True)
        rollout = sess_dir / "rollout-est.jsonl"
        rollout.write_text(
            json.dumps({
                "type": "event_msg",
                "timestamp": base_t,
                "payload": {
                    "type": "token_count",
                    "info": {"last_token_usage": {"input_tokens": 30, "output_tokens": 12, "total_tokens": 42}},
                },
            }) + "\n",
            encoding="utf-8",
        )
        stem_cx = hashlib.sha256(b"codex-b03").hexdigest()
        _write_desktop_profile(st.folder, "codex", stem_cx, isolation_root=str(codex_home), alias="Codex Est")
        qm = QuotaMonitor(bus)
        qm.sync_discovered_instances(now=base_t)
        pk_cx = compute_pool_key(qm._salt(), "codex", str(codex_home))
        with bus._tx(write=True) as conn:
            upsert_pool_tx(conn, pool_key=pk_cx, kind="codex", now=base_t)
            set_setting_tx(conn, f"budget:{pk_cx}", 100, base_t)

        qm.collect_now(now=base_t, enforce_throttle=False)
        qm.collect_now(now=base_t + 30.0, enforce_throttle=False)
        with bus._tx(write=False) as conn:
            pct_empty = conn.execute(
                "SELECT remaining_pct, is_estimated FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk_cx,),
            ).fetchone()
            assert pct_empty is not None and int(pct_empty["is_estimated"]) == 1
            assert abs(float(pct_empty["remaining_pct"]) - 58.0) < 1e-6, f"expected 58%, got {dict(pct_empty)}"

        # Append +10 tokens at T+60s -> remaining drops to 48%.
        with rollout.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps({
                    "type": "event_msg",
                    "timestamp": base_t + 60.0,
                    "payload": {
                        "type": "token_count",
                        "info": {"last_token_usage": {"input_tokens": 6, "output_tokens": 4, "total_tokens": 10}},
                    },
                }) + "\n"
            )
        qm.collect_now(now=base_t + 60.0, enforce_throttle=False)
        with bus._tx(write=False) as conn:
            pct_plus = conn.execute(
                "SELECT remaining_pct FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk_cx,),
            ).fetchone()[0]
            assert abs(float(pct_plus) - 48.0) < 1e-6, f"expected 48%, got {pct_plus}"

        # Advance past 5h window -> estimated remaining slides back to 100% while daily total stays 52.
        qm.collect_now(now=base_t + 5 * 3600.0 + 180.0, enforce_throttle=False)
        with bus._tx(write=False) as conn:
            pct_slid = conn.execute(
                "SELECT remaining_pct FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk_cx,),
            ).fetchone()[0]
            assert abs(float(pct_slid) - 100.0) < 1e-6
            assert query_daily_usage(conn, days=7, pool_key=pk_cx, now=base_t + 5 * 3600.0 + 180.0)["total_tokens"] == 52

        # 2. Standalone CodexJsonlCollector (cursor-backed mirror without DB).
        c_col = CodexJsonlCollector()
        sr1 = c_col.collect(member_key="inst:codex:sa", home_path=str(codex_home), salt=salt, budget_tokens=100, now=base_t + 60.0)
        cur_map = {c["collector_id"]: c for c in sr1["cursors"]}
        sr2 = c_col.collect(member_key="inst:codex:sa", home_path=str(codex_home), salt=salt, cursors=cur_map, budget_tokens=100, now=base_t + 90.0)
        assert abs(sr1["windows"][0]["remaining_pct"] - 48.0) < 1e-6
        assert abs(sr2["windows"][0]["remaining_pct"] - 48.0) < 1e-6

        # 3. Claude logged-in local budget estimation persists across empty poll.
        claude_cfg = tmp_path / "claude_b03"
        (claude_cfg / "projects").mkdir(parents=True)
        (claude_cfg / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": "tok-b03"}}), encoding="utf-8")
        (claude_cfg / "projects" / "s1.jsonl").write_text(
            json.dumps({
                "timestamp": base_t,
                "requestId": "r-b03",
                "message": {"id": "m-b03", "model": "claude-sonnet", "usage": {"input_tokens": 30, "output_tokens": 12}},
            }) + "\n",
            encoding="utf-8",
        )
        stem_cl = hashlib.sha256(b"claude-b03").hexdigest()
        _write_desktop_profile(st.folder, "claude-code", stem_cl, isolation_root=str(claude_cfg), alias="Claude Est")
        pk_cl = compute_pool_key(qm._salt(), "claude-code", str(claude_cfg))
        with bus._tx(write=True) as conn:
            upsert_pool_tx(conn, pool_key=pk_cl, kind="claude-code", now=base_t)
            set_setting_tx(conn, f"budget:{pk_cl}", 100, base_t)
        qm.collect_now(now=base_t, enforce_throttle=False)
        qm.collect_now(now=base_t + 30.0, enforce_throttle=False)
        with bus._tx(write=False) as conn:
            cl_pct = conn.execute(
                "SELECT remaining_pct, is_estimated FROM quota_windows WHERE pool_key=? AND window_key='five_hour_estimated'",
                (pk_cl,),
            ).fetchone()
            assert cl_pct is not None and int(cl_pct["is_estimated"]) == 1
            assert abs(float(cl_pct["remaining_pct"]) - 58.0) < 1e-6

        # 4. Not-logged-in Claude STILL never emits 100% or any window.
        cl_nl = tmp_path / "claude_nl"
        (cl_nl / "projects").mkdir(parents=True)
        nl_res = collect_instance_quota(
            {"member_key": "inst:claude-code:nl", "kind": "claude-code", "home_path_resolved": str(cl_nl)},
            salt=salt, budget_tokens=100, now=base_t,
        )
        assert nl_res["collect_status"] == "not_logged_in" and nl_res["windows"] == []
    finally:
        _cleanup(ctl, bus)


def test_b03_schema_helpers_preserve_open_transaction(tmp_path):
    conn = sqlite3.connect(":memory:", isolation_level=None)
    try:
        conn.execute("CREATE TABLE room_schema_migrations (component TEXT PRIMARY KEY, version INTEGER NOT NULL, applied_at REAL NOT NULL)")
        # 1. DDL inside BEGIN IMMEDIATE rolls back cleanly (proving zero implicit commit from executescript).
        conn.execute("BEGIN IMMEDIATE")
        assert conn.in_transaction is True
        ensure_quota_schema(conn)
        assert conn.in_transaction is True
        ensure_summary_schema(conn)
        assert conn.in_transaction is True
        upsert_pool_tx(conn, pool_key="qpool_rollback_test", kind="codex", now=time.time())
        conn.rollback()
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='quota_pools'").fetchone() is None

        # 2. Pre-created tables keep open tx and roll back writes atomically.
        ensure_quota_schema(conn)
        ensure_summary_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        ensure_quota_schema(conn)
        ensure_summary_schema(conn)
        assert conn.in_transaction is True
        upsert_pool_tx(conn, pool_key="qpool_rollback_row", kind="codex", now=time.time())
        conn.rollback()
        assert conn.execute("SELECT COUNT(*) FROM quota_pools WHERE pool_key='qpool_rollback_row'").fetchone()[0] == 0
    finally:
        conn.close()


def test_b04_and_o06_stop_hotkey_full_access_path_and_active_label():
    main_src = (ROOT / "src" / "open_computeruse" / "__main__.py").read_text(encoding="utf-8")
    assert "resolve_stop_hotkey_kwargs(default_user_data_dir(), full_access=True)" in main_src
    assert main_src.count("controls.active_stop_hotkey_label =") == 3
    srv_src = (ROOT / "src" / "open_computeruse" / "server.py").read_text(encoding="utf-8")
    assert "emergency_key_configured" in srv_src
    assert 'getattr(controls, "active_stop_hotkey_label", None)' in srv_src


def test_b05_remote_five_tool_contract_doc_alignment():
    assert REMOTE_ALLOWED_TOOL_NAMES == frozenset({"agent_sync", "room_send", "room_manage", "agent_wait", "room_file"})
    assert "agent_quota" not in REMOTE_ALLOWED_TOOL_NAMES
    tools_src = (ROOT / "src" / "open_computeruse" / "room_tools.py").read_text(encoding="utf-8")
    assert "approved 5-tool allowlist" in tools_src
    assert "agent_quota" in tools_src.splitlines()[11]


def test_b06_and_i12_candidate_instances_offline_fingerprint_and_bound_members(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    try:
        stem = hashlib.sha256(b"offline-inst-b06").hexdigest()
        mk = f"inst:codex:{stem}"
        fp = fingerprint_from_credential_material("offline-node-b06")
        now = time.time()
        with bus._tx(write=True) as conn:
            conn.execute(
                "INSERT INTO interop_nodes (fingerprint, display_name, client_type, status, auth_scope_summary, ingress_scope, supports_push_wake, last_seen, created_at) "
                "VALUES (?, 'Offline Codex', 'codex', 'active', ?, 'local', 0, ?, ?)",
                (fp, f"codex:{stem}", now - 600.0, now - 700.0),
            )
            conn.execute(
                "INSERT INTO room_identity_bindings (node_fp, member_key, member_kind, oauth_client_id, ingress_scope, transport_kind, bound_at, last_seen_at) "
                "VALUES (?, ?, 'instance', '', 'local', 'stdio', ?, ?)",
                (fp, mk, now - 700.0, now - 600.0),
            )
        # No profile JSON file exists -> I12 surfaces it, and B06 queries `fingerprint` without OperationalError.
        res = bus.http_candidate_instances()
        assert res["ok"] is True
        found = [it for it in res["instances"] if it["member_key"] == mk]
        assert len(found) == 1 and found[0]["online"] is False
    finally:
        _cleanup(ctl, bus)


def test_b07_remote_principal_invite_and_connect_migration(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    try:
        cid = "oauth_client_b07_xyz"
        reg = bus.upsert_active_remote_principal(cid, client_name="Muse Remote", alias="Muse")
        assert reg["principal_key"] == f"oc:{cid}"
        plist = bus.http_remote_principals({})
        item = next(p for p in plist["principals"] if p["oauth_client_id"] == cid)
        assert item["principal_key"] == f"oc:{cid}"
        assert item["invite_ref"] == f"oc:{cid}"

        room = bus.http_create_room({"title": "Remote Invite Room", "allow_remote_members": False})
        rid = room["room_id"]
        with bus._tx(write=True) as conn:
            conn.execute("UPDATE interop_config SET allow_remote_interop=1 WHERE id=1")
        bus.http_remote_allow({"room_id": rid, "enabled": True, "confirm_remote_context_export": True})
        inv = bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=item["invite_ref"])
        assert inv["ok"] is True

        # Locked decision 2A: remote member_key stays canonical oc:<cid>, decoupled from node_fp.
        fp_r = fingerprint_from_credential_material("remote-b07-fp")
        ident = bus.resolve_identity(
            fp_r, f"oauth:{cid}", ingress_scope="remote", oauth_client_id=cid, record_binding=True
        )
        assert ident.member_key == f"oc:{cid}"
        with bus._tx(write=False) as conn:
            rm = conn.execute("SELECT member_key, active FROM room_members WHERE room_id=? AND member_key=?", (rid, f"oc:{cid}")).fetchone()
            rp = conn.execute("SELECT node_fp FROM room_remote_principals WHERE oauth_client_id=?", (cid,)).fetchone()
        assert rm is not None and int(rm["active"]) == 1
        assert rp is not None and rp["node_fp"] == fp_r
    finally:
        _cleanup(ctl, bus)


def test_b08_idempotency_scoped_by_room_and_full_payload_before_reroute(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    try:
        mk_s, fp_s = _member("b08_s")
        mk_t, fp_t = _member("b08_t")
        bus.resolve_identity(fp_s, "", record_binding=True)
        bus.resolve_identity(fp_t, "", record_binding=True)
        _grant_edge(bus, fp_s, fp_t, "delegate")
        r1 = bus.manage(member_key=mk_s, node_fp=fp_s, action="create", title="Room A")["room_id"]
        r2 = bus.manage(member_key=mk_s, node_fp=fp_s, action="create", title="Room B")["room_id"]
        bus.manage(_local_user_actor=True, action="invite", room_id=r1, member_ref=mk_t)
        bus.manage(_local_user_actor=True, action="invite", room_id=r2, member_ref=mk_t)

        a1 = bus.send(member_key=mk_s, node_fp=fp_s, room_id=r1, text="same-body", client_msg_id="dup_key_1")
        b1 = bus.send(member_key=mk_s, node_fp=fp_s, room_id=r2, text="same-body", client_msg_id="dup_key_1")
        assert a1["room_id"] == r1 and b1["room_id"] == r2
        assert b1["deduplicated"] is False and a1["message_id"] != b1["message_id"]

        # Same room, same client_msg_id, different reroute_policy/deadline_s -> 409 mismatch.
        d1 = bus.send(
            member_key=mk_s, node_fp=fp_s, room_id=r1, text="task",
            msg_type="delegate", target_member_keys=[mk_t], deadline_s=120, client_msg_id="del_key_1",
        )
        d_retry = bus.send(
            member_key=mk_s, node_fp=fp_s, room_id=r1, text="task",
            msg_type="delegate", target_member_keys=[mk_t], deadline_s=120, client_msg_id="del_key_1",
        )
        assert d_retry["deduplicated"] is True and d_retry["task_ids"] == d1["task_ids"]
        with pytest.raises(RoomError) as ei:
            bus.send(
                member_key=mk_s, node_fp=fp_s, room_id=r1, text="task",
                msg_type="delegate", target_member_keys=[mk_t], deadline_s=600, client_msg_id="del_key_1",
            )
        assert ei.value.code == IDEMPOTENCY_PAYLOAD_MISMATCH
    finally:
        _cleanup(ctl, bus)


def test_b09_and_o01_summary_invalidation_and_strict_budget(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    try:
        mk_a, fp_a = _member("b09_a")
        rid = bus.manage(member_key=mk_a, node_fp=fp_a, action="create", title="Sum Room")["room_id"]
        now = time.time() - 10 * 86400.0
        secret_marker = "UNIQUE_REVOKED_MARKER_9911"
        first_msg_id = None
        with bus._tx(write=True) as conn:
            for i in range(1, 211):
                txt = f"决定：采用 {secret_marker} 方案 {i}" if i == 5 else f"正常公开讨论消息 {i}"
                mid = f"rm_b09_{i}"
                if i == 5:
                    first_msg_id = mid
                conn.execute(
                    "INSERT INTO room_messages (id, room_id, sender_member_key, sender_kind, msg_type, visibility, text, created_at) "
                    "VALUES (?, ?, ?, 'agent', 'chat', 'room', ?, ?)",
                    (mid, rid, mk_a, txt, now + i),
                )
            conn.execute("UPDATE room_meta SET last_seq=210 WHERE room_id=?", (rid,))
            conn.execute("UPDATE room_members SET agent_acked_seq=210, last_delivered_seq=210 WHERE room_id=? AND member_key=?", (rid, mk_a))

        segs = tick_summaries(bus, now=now + 300)
        assert segs
        with bus._tx(write=False) as conn:
            before_txt = " ".join(str(r[0]) for r in conn.execute("SELECT summary_text FROM room_context_summaries WHERE room_id=?", (rid,)).fetchall())
        assert secret_marker in before_txt

        # Revoke message -> overlapping summary segment must be invalidated immediately.
        bus.http_revoke_message({"room_id": rid, "message_id": first_msg_id, "reason": "test"})
        with bus._tx(write=False) as conn:
            after_rev = " ".join(str(r[0]) for r in conn.execute("SELECT summary_text FROM room_context_summaries WHERE room_id=?", (rid,)).fetchall())
        assert secret_marker not in after_rev

        # O01: single oversized newest message must be truncated within token_budget=500.
        with bus._tx(write=True) as conn:
            conn.execute(
                "INSERT INTO room_messages (id, room_id, sender_member_key, sender_kind, msg_type, visibility, text, created_at) "
                "VALUES ('rm_huge', ?, ?, 'agent', 'chat', 'room', ?, ?)",
                (rid, mk_a, "超长" * 2500, time.time()),
            )
            max_seq = int(conn.execute("SELECT MAX(seq) FROM room_messages WHERE room_id=?", (rid,)).fetchone()[0])
            rm = conn.execute("SELECT * FROM room_members WHERE room_id=? AND member_key=?", (rid, mk_a)).fetchone()
            ctx = build_summary_context(conn, rid, rm, max_seq, token_budget=500)
        assert ctx["token_estimate"] <= 500
        assert "截断" in ctx["recent_messages"][-1]["text"]
    finally:
        _cleanup(ctl, bus)


def test_i01_i02_i03_i04_wake_receipts_pagination_and_epoch(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    hub = RoomWakeHub(bus)
    try:
        mk_s, fp_s = _member("i_s")
        mk_t, fp_t = _member("i_t")
        bus.resolve_identity(fp_s, "", record_binding=True)
        bus.resolve_identity(fp_t, "", record_binding=True)
        _grant_edge(bus, fp_s, fp_t, "message")
        rid = bus.manage(member_key=mk_s, node_fp=fp_s, action="create", title="Wake Room")["room_id"]
        bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_t)

        # Prime receipt watermark for sender.
        s0 = bus.sync(member_key=mk_s, node_fp=fp_s, room_id=rid)
        assert s0["active_rooms_summary"][0]["membership_epoch"] == 1

        # Send targeted msg, receiver delivers + acks -> receipt update exists for sender.
        m1 = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="rcpt-test", target_member_keys=[mk_t])
        d_t = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid)
        bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, acks={rid: d_t["next_cursor"]})

        # I02: agent_wait must NOT consume sender's receipt_watermark.
        w_res = agent_wait(bus, hub=hub, member_key=mk_s, node_fp=fp_s, room_id=rid, wait_s=0.05)
        assert w_res["ok"] is True
        s_after = bus.sync(member_key=mk_s, node_fp=fp_s, room_id=rid)
        assert any(r["message_id"] == m1["message_id"] for r in s_after["receipt_updates"])

        # I04: stale-epoch ACK must NOT advance cursor after rejoin.
        bus.manage(member_key=mk_t, node_fp=fp_t, action="leave", room_id=rid)
        bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_t)
        m2 = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="epoch-2-msg")
        s_ep2 = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid)
        assert s_ep2["active_rooms_summary"][0]["membership_epoch"] == 2
        before_ack = s_ep2["active_rooms_summary"][0]["agent_acked_seq"]
        bus.sync(
            member_key=mk_t, node_fp=fp_t, room_id=rid,
            acks=[{"room_id": rid, "up_to_seq": m2["seq"], "membership_epoch": 1}],
        )
        s_check = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid)
        assert s_check["active_rooms_summary"][0]["agent_acked_seq"] == before_ack

        # I03: revoked targeted message ahead of visible message still delivers visible message & accurate has_more.
        m3 = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="will-be-revoked-edge", target_member_keys=[mk_t])
        m4 = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="visible-after-revoked")
        _grant_edge(bus, fp_s, fp_t, "off")
        s_page = bus.sync(member_key=mk_t, node_fp=fp_t, room_id=rid, limit=1, after_seq=m2["seq"])
        assert [m["id"] for m in s_page["messages"]] == [m4["message_id"]]
        assert s_page["has_more"] is False
    finally:
        hub.close()
        _cleanup(ctl, bus)


def test_i05_i06_i07_delegate_validation_local_user_reply_and_partial(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    try:
        mk_t, fp_t = _member("i06_t")
        room = bus.http_create_room({"title": "Delegate Room"})
        rid = room["room_id"]
        bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_t)

        # I05: broadcast delegate without target must fail with INVALID_ARGUMENT.
        with pytest.raises(RoomError) as ei:
            bus.send(_local_user_sender=True, room_id=rid, text="no assignee", msg_type="delegate")
        assert ei.value.code == INVALID_ARGUMENT

        # I06: local_user delegate -> assignee reply completes without "委派发起人已不在当前房间".
        d = bus.send(_local_user_sender=True, room_id=rid, text="do job", msg_type="delegate", target_member_keys=[mk_t])
        mid = d["message_id"]

        # I07: partial keeps state in_progress.
        r_part = bus.send(
            member_key=mk_t, node_fp=fp_t, room_id=rid, text="halfway done",
            reply_to_message_id=mid, task_status="partial",
        )
        assert r_part["ok"] is True and r_part["effective_targets"] == ["local_user"]
        with bus._tx(write=False) as conn:
            st1 = conn.execute("SELECT state, completed_at FROM room_task_states WHERE message_id=? AND assignee_member_key=?", (mid, mk_t)).fetchone()
        assert st1["state"] == "in_progress" and st1["completed_at"] is None

        # Final completion closes task.
        r_done = bus.send(
            member_key=mk_t, node_fp=fp_t, room_id=rid, text="all done",
            reply_to_message_id=mid, task_status="completed",
        )
        assert r_done["ok"] is True
        with bus._tx(write=False) as conn:
            st2 = conn.execute("SELECT state, completed_at FROM room_task_states WHERE message_id=? AND assignee_member_key=?", (mid, mk_t)).fetchone()
        assert st2["state"] == "completed" and st2["completed_at"] is not None
    finally:
        _cleanup(ctl, bus)


def test_i08_i09_i10_freshness_multi_window_and_probe_ownership(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    try:
        now = time.time()
        with bus._tx(write=True) as conn:
            # I08: expired or stale 0% window must NOT mark pool exhausted.
            upsert_pool_tx(conn, pool_key="qpool_stale", kind="codex", now=now)
            upsert_window_tx(conn, pool_key="qpool_stale", window_key="primary", remaining_pct=0.0, resets_at=now - 10.0, stale=1, now=now)
            assert conn.execute("SELECT exhausted FROM quota_pools WHERE pool_key='qpool_stale'").fetchone()[0] == 0

            # I09: order-independent multi-window aggregation (weekly=0% + 5h=80% stays exhausted).
            for pk, order in (("qpool_ord1", ("weekly", "5h")), ("qpool_ord2", ("5h", "weekly"))):
                upsert_pool_tx(conn, pool_key=pk, kind="codex", now=now)
                for wk in order:
                    pct = 0.0 if wk == "weekly" else 80.0
                    upsert_window_tx(conn, pool_key=pk, window_key=wk, remaining_pct=pct, resets_at=now + 3600.0, now=now)
                assert conn.execute("SELECT exhausted FROM quota_pools WHERE pool_key=?", (pk,)).fetchone()[0] == 1

            # I10: half-open probe bound to probe_msg_1 cannot be settled by unrelated_msg_2.
            upsert_pool_tx(conn, pool_key="qpool_ho", kind="codex", now=now)
            conn.execute(
                "INSERT INTO instance_quota (member_key, kind, pool_key, home_path_resolved, home_source, collector_kind, capability, allow_dispatch_spawn, collect_status, collect_message, updated_at) "
                "VALUES ('inst:codex:ho1', 'codex', 'qpool_ho', '', '', 'codex_jsonl', 'direct_remaining', 0, 'ok', '', ?)",
                (now,),
            )
            conn.execute("UPDATE quota_pools SET exhausted=1, exhausted_since=? WHERE pool_key='qpool_ho'", (now - 600.0,))
            assert try_claim_half_open_tx(conn, "qpool_ho", now, probe_member_key="inst:codex:ho1") is True
            assert bind_half_open_probe_msg_tx(conn, "qpool_ho", "probe_msg_1", "inst:codex:ho1", now) is True
            assert settle_half_open_probe_tx(conn, "inst:codex:ho1", now, probe_message_id="unrelated_msg_2") is False
            assert conn.execute("SELECT half_open_inflight FROM quota_pools WHERE pool_key='qpool_ho'").fetchone()[0] == 1
            assert settle_half_open_probe_tx(conn, "inst:codex:ho1", now, probe_message_id="probe_msg_1") is True
            assert conn.execute("SELECT half_open_inflight, exhausted FROM quota_pools WHERE pool_key='qpool_ho'").fetchone()[:] == (0, 0)
    finally:
        _cleanup(ctl, bus)


def test_i11_spawn_target_reroutes_or_errors_honestly(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    try:
        home_a = tmp_path / "codex_a"
        home_b = tmp_path / "codex_b"
        home_a.mkdir()
        home_b.mkdir()
        now = time.time()
        with bus._tx(write=True) as conn:
            upsert_pool_tx(conn, pool_key="qp_a", kind="codex", now=now)
            upsert_pool_tx(conn, pool_key="qp_b", kind="codex", now=now)
            conn.execute("UPDATE quota_pools SET exhausted=1, exhausted_reason='runtime_429' WHERE pool_key='qp_a'")
            conn.execute(
                "INSERT INTO instance_quota (member_key, kind, pool_key, home_path_resolved, home_source, collector_kind, capability, allow_dispatch_spawn, collect_status, collect_message, updated_at) "
                "VALUES ('inst:codex:a', 'codex', 'qp_a', ?, 'env', 'codex_jsonl', 'direct_remaining', 1, 'ok', '', ?), "
                "('inst:codex:b', 'codex', 'qp_b', ?, 'env', 'codex_jsonl', 'direct_remaining', 1, 'ok', '', ?)",
                (str(home_a), now, str(home_b), now),
            )
            upsert_window_tx(conn, pool_key="qp_b", window_key="primary", remaining_pct=80.0, resets_at=now + 3600.0, now=now)
            env_ov, err, info = select_spawn_target(conn, "inst:codex:a", "codex", reroute_policy="same_kind_other_pool", now=now)
            assert err is None and env_ov == {"CODEX_HOME": str(home_b)}
            assert info is not None and info["rerouted"] is True and info["delivered_target"] == "inst:codex:b"

            # Disallow spawn on B -> must fail with QUOTA_EXHAUSTED_NO_PEER (never silent fallback).
            conn.execute("UPDATE instance_quota SET allow_dispatch_spawn=0 WHERE member_key='inst:codex:b'")
            env_ov2, err2, _ = select_spawn_target(conn, "inst:codex:a", "codex", reroute_policy="same_kind_other_pool", now=now)
            assert env_ov2 is None and err2 is not None and err2["code"] == QUOTA_EXHAUSTED_NO_PEER

            # Unresolved explicit target -> TARGET_INSTANCE_HOME_UNRESOLVED.
            _, err3, _ = select_spawn_target(conn, "inst:codex:missing", "codex", reroute_policy="none", now=now)
            assert err3 is not None and err3["code"] == "TARGET_INSTANCE_HOME_UNRESOLVED"
    finally:
        _cleanup(ctl, bus)


def test_i01_round2_expired_and_naturally_stale_windows_clear_exhaustion(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    try:
        t0 = 1766900000.0
        with bus._tx(write=True) as conn:
            upsert_pool_tx(conn, pool_key="qpool_exp_r2", kind="codex", now=t0)
            conn.execute(
                "INSERT INTO instance_quota (member_key, kind, pool_key, home_path_resolved, home_source, collector_kind, capability, allow_dispatch_spawn, collect_status, collect_message, updated_at) "
                "VALUES ('inst:codex:expr2', 'codex', 'qpool_exp_r2', '', '', 'codex_local', 'direct_remaining', 0, 'ok', '', ?)",
                (t0,),
            )
            upsert_window_tx(
                conn,
                pool_key="qpool_exp_r2",
                window_key="codex:primary_300m",
                remaining_pct=0.0,
                resets_at=t0 + 10.0,
                source="direct_file",
                observed_at=t0,
                sampled_at=t0,
                exhausted=1,
                now=t0,
            )
            st_t0 = _target_quota_status(conn, "inst:codex:expr2", t0, 10.0)
            st_t11 = _target_quota_status(conn, "inst:codex:expr2", t0 + 11.0, 10.0)
            st_t1900 = _target_quota_status(conn, "inst:codex:expr2", t0 + 1900.0, 10.0)

        assert st_t0["remaining_pct"] == 0.0 and st_t0["pool_state"] == "exhausted" and st_t0["should_reroute"] is True
        assert st_t11["remaining_pct"] is None and st_t11["pool_state"] == "unknown" and st_t11["should_reroute"] is False
        assert st_t1900["remaining_pct"] is None and st_t1900["pool_state"] == "unknown" and st_t1900["should_reroute"] is False

        # Periodic tick clears persisted exhaustion in SQLite.
        qm = QuotaMonitor(bus)
        qm.tick(now=t0 + 11.0)
        with bus._tx(write=False) as conn:
            assert conn.execute("SELECT exhausted FROM quota_pools WHERE pool_key='qpool_exp_r2'").fetchone()[0] == 0

        # Naturally stale window without resets_at stops exhausting past 1800s TTL.
        with bus._tx(write=True) as conn:
            upsert_pool_tx(conn, pool_key="qpool_nat_stale", kind="codex", now=t0)
            conn.execute(
                "INSERT INTO instance_quota (member_key, kind, pool_key, home_path_resolved, home_source, collector_kind, capability, allow_dispatch_spawn, collect_status, collect_message, updated_at) "
                "VALUES ('inst:codex:nats', 'codex', 'qpool_nat_stale', '', '', 'codex_local', 'direct_remaining', 0, 'ok', '', ?)",
                (t0,),
            )
            upsert_window_tx(
                conn,
                pool_key="qpool_nat_stale",
                window_key="codex:primary_300m",
                remaining_pct=0.0,
                resets_at=None,
                source="direct_file",
                observed_at=t0,
                sampled_at=t0,
                exhausted=1,
                now=t0,
            )
            assert _target_quota_status(conn, "inst:codex:nats", t0 + 100.0, 10.0)["pool_state"] == "exhausted"
            st_aged = _target_quota_status(conn, "inst:codex:nats", t0 + 1900.0, 10.0)
            assert st_aged["remaining_pct"] is None and st_aged["pool_state"] == "unknown" and st_aged["should_reroute"] is False
    finally:
        _cleanup(ctl, bus)


def test_i02_round2_idempotent_retry_succeeds_after_target_leaves(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    try:
        mk_s, fp_s = _member("i02r2_s")
        mk_t, fp_t = _member("i02r2_t")
        bus.resolve_identity(fp_s, "", record_binding=True)
        bus.resolve_identity(fp_t, "", record_binding=True)
        _grant_edge(bus, fp_s, fp_t, "message")
        rid = bus.manage(member_key=mk_s, node_fp=fp_s, action="create", title="Idem After Leave")["room_id"]
        bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_t)

        r1 = bus.send(
            member_key=mk_s, node_fp=fp_s, room_id=rid, text="targeted-hello",
            target_member_keys=[mk_t], client_msg_id="idem_after_leave_1",
        )
        assert r1["deduplicated"] is False

        # Target leaves the room after message committed.
        bus.manage(member_key=mk_t, node_fp=fp_t, action="leave", room_id=rid)

        r2 = bus.send(
            member_key=mk_s, node_fp=fp_s, room_id=rid, text="targeted-hello",
            target_member_keys=[mk_t], client_msg_id="idem_after_leave_1",
        )
        assert r2["ok"] is True and r2["deduplicated"] is True and r2["message_id"] == r1["message_id"]

        with pytest.raises(RoomError) as ei:
            bus.send(
                member_key=mk_s, node_fp=fp_s, room_id=rid, text="different-body",
                target_member_keys=[mk_t], client_msg_id="idem_after_leave_1",
            )
        assert ei.value.code == IDEMPOTENCY_PAYLOAD_MISMATCH
    finally:
        _cleanup(ctl, bus)


def test_i01_round3_schema3_upgrade_backfills_5h_buckets_without_double_count(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    base_t = 1766900000.0

    # Case A: Legacy Schema 3 DB (advanced cursor without minute_buckets, daily_usage=42), JSONL still on disk.
    ctl, st, bus = _make_bus(tmp_path / "case_a")
    try:
        codex_home = tmp_path / "case_a" / "codex_home"
        sess_dir = codex_home / "sessions"
        sess_dir.mkdir(parents=True)
        rollout = sess_dir / "rollout-legacy.jsonl"
        rollout.write_text(
            json.dumps({
                "type": "event_msg",
                "timestamp": base_t,
                "payload": {
                    "type": "token_count",
                    "info": {"last_token_usage": {"input_tokens": 30, "output_tokens": 12, "total_tokens": 42}},
                },
            }) + "\n",
            encoding="utf-8",
        )
        os.utime(rollout, (base_t, base_t))
        stem = hashlib.sha256(b"codex-s3-a").hexdigest()
        _write_desktop_profile(st.folder, "codex", stem, isolation_root=str(codex_home), alias="Codex S3")

        qm = QuotaMonitor(bus)
        qm.sync_discovered_instances(now=base_t)
        pk = compute_pool_key(qm._salt(), "codex", str(codex_home))
        home_hash = compute_home_key_hash(str(codex_home))
        cid = "file:" + hashlib.sha256(os.path.normcase(os.path.realpath(str(rollout))).encode("utf-8")).hexdigest()[:16]
        raw_st = rollout.stat()

        with bus._tx(write=True) as conn:
            ensure_quota_schema(conn)
            upsert_pool_tx(conn, pool_key=pk, kind="codex", now=base_t)
            conn.execute("UPDATE instance_quota SET pool_key=? WHERE member_key=?", (pk, f"inst:codex:{stem}"))
            set_setting_tx(conn, f"budget:{pk}", 100, base_t)
            conn.execute(
                "INSERT INTO quota_daily_usage (day, source, home_key_hash, pool_key, member_key, kind, model, granularity, "
                "input_tokens, output_tokens, total_tokens, updated_at) VALUES (?, 'codex_jsonl', ?, ?, ?, 'codex', 'unknown', 'config_home', 30, 12, 42, ?)",
                (time.strftime("%Y-%m-%d", time.localtime(base_t)), home_hash, pk, f"inst:codex:{stem}", base_t),
            )
            conn.execute(
                "INSERT INTO quota_cursors (collector_id, byte_offset, file_size, mtime_ns, cursor_meta_json, updated_at) "
                "VALUES (?, ?, ?, ?, '{}', ?)",
                (cid, int(raw_st.st_size), int(raw_st.st_size), int(raw_st.st_mtime_ns), base_t),
            )
            conn.execute("UPDATE room_schema_migrations SET version=3 WHERE component='p3b'")

        # Empty poll after upgrade MUST backfill [0, byte_offset) -> 58% remaining, daily still 42.
        qm.collect_now(now=base_t + 30.0, enforce_throttle=False)
        with bus._tx(write=False) as conn:
            est = conn.execute(
                "SELECT remaining_pct, is_estimated FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk,),
            ).fetchone()
            assert est is not None and int(est["is_estimated"]) == 1
            assert abs(float(est["remaining_pct"]) - 58.0) < 1e-6, f"expected 58%, got {dict(est)}"
            assert query_daily_usage(conn, days=7, pool_key=pk, now=base_t + 30.0)["total_tokens"] == 42

        # Appending +10 tokens after backfill yields 52 daily / 48% remaining (zero double count).
        with rollout.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps({
                    "type": "event_msg",
                    "timestamp": base_t + 60.0,
                    "payload": {
                        "type": "token_count",
                        "info": {"last_token_usage": {"input_tokens": 6, "output_tokens": 4, "total_tokens": 10}},
                    },
                }) + "\n"
            )
        qm.collect_now(now=base_t + 60.0, enforce_throttle=False)
        with bus._tx(write=False) as conn:
            est2 = conn.execute(
                "SELECT remaining_pct FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk,),
            ).fetchone()[0]
            assert abs(float(est2) - 48.0) < 1e-6
            assert query_daily_usage(conn, days=7, pool_key=pk, now=base_t + 60.0)["total_tokens"] == 52
    finally:
        _cleanup(ctl, bus)

    # Case B: Legacy Schema 3 DB where JSONL was deleted before upgrade -> invalidates pre-existing
    # misleading 100% estimated window (I01-B), preserves authoritative windows, suppresses fake 100% for 5h.
    ctl2, st2, bus2 = _make_bus(tmp_path / "case_b")
    try:
        codex_home2 = tmp_path / "case_b" / "codex_gone"
        (codex_home2 / "sessions").mkdir(parents=True)
        stem2 = hashlib.sha256(b"codex-s3-b").hexdigest()
        _write_desktop_profile(st2.folder, "codex", stem2, isolation_root=str(codex_home2), alias="Codex Gone")
        qm2 = QuotaMonitor(bus2)
        qm2.sync_discovered_instances(now=base_t)
        pk2 = compute_pool_key(qm2._salt(), "codex", str(codex_home2))
        home_hash2 = compute_home_key_hash(str(codex_home2))
        with bus2._tx(write=True) as conn:
            ensure_quota_schema(conn)
            upsert_pool_tx(conn, pool_key=pk2, kind="codex", now=base_t)
            conn.execute("UPDATE instance_quota SET pool_key=? WHERE member_key=?", (pk2, f"inst:codex:{stem2}"))
            set_setting_tx(conn, f"budget:{pk2}", 100, base_t)
            conn.execute(
                "INSERT INTO quota_daily_usage (day, source, home_key_hash, pool_key, member_key, kind, model, granularity, "
                "input_tokens, output_tokens, total_tokens, updated_at) VALUES (?, 'codex_jsonl', ?, ?, ?, 'codex', 'unknown', 'config_home', 30, 12, 42, ?)",
                (time.strftime("%Y-%m-%d", time.localtime(base_t)), home_hash2, pk2, f"inst:codex:{stem2}", base_t),
            )
            # Pre-seed BOTH a misleading legacy 100% estimated window AND an authoritative window.
            upsert_window_tx(
                conn,
                pool_key=pk2,
                window_key="codex:estimated_5h",
                remaining_pct=100.0,
                resets_at=base_t + 3600.0,
                is_estimated=1,
                source="estimated_budget",
                observed_at=base_t,
                sampled_at=base_t,
                now=base_t,
            )
            upsert_window_tx(
                conn,
                pool_key=pk2,
                window_key="codex:primary_300m",
                remaining_pct=65.0,
                resets_at=base_t + 3600.0,
                is_estimated=0,
                source="direct_file",
                observed_at=base_t,
                sampled_at=base_t,
                now=base_t,
            )

        qm2.collect_now(now=base_t + 30.0, enforce_throttle=False)
        with bus2._tx(write=False) as conn:
            w_none = conn.execute(
                "SELECT remaining_pct FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk2,),
            ).fetchone()
            assert w_none is None, f"expected legacy fake 100% estimated window deleted, got {w_none}"
            w_auth = conn.execute(
                "SELECT remaining_pct, is_estimated FROM quota_windows WHERE pool_key=? AND window_key='codex:primary_300m'",
                (pk2,),
            ).fetchone()
            assert w_auth is not None and abs(float(w_auth["remaining_pct"]) - 65.0) < 1e-6 and int(w_auth["is_estimated"]) == 0

        ov = qm2.quota_overview(now=base_t + 30.0)
        p_ov = next(p for p in ov["pools"] if p["pool_key"] == pk2)
        assert not any(w["window_key"] == "codex:estimated_5h" for w in p_ov["windows"])

        # Once 5h window elapses, normal estimation resumes (note: authoritative direct_file window still wins arbitration).
        with bus2._tx(write=True) as conn:
            conn.execute("DELETE FROM quota_windows WHERE pool_key=? AND window_key='codex:primary_300m'", (pk2,))
        qm2.collect_now(now=base_t + 5 * 3600.0 + 120.0, enforce_throttle=False)
        with bus2._tx(write=False) as conn:
            w_ok = conn.execute(
                "SELECT remaining_pct FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk2,),
            ).fetchone()
            assert w_ok is not None and abs(float(w_ok["remaining_pct"]) - 100.0) < 1e-6
    finally:
        _cleanup(ctl2, bus2)

    # Case C (I01-A): JSONL larger than 4 MiB with 42 tokens before and 10 tokens after 4 MiB boundary.
    ctl3, st3, bus3 = _make_bus(tmp_path / "case_c")
    try:
        codex_home3 = tmp_path / "case_c" / "codex_big"
        sess_dir3 = codex_home3 / "sessions"
        sess_dir3.mkdir(parents=True)
        big_jsonl = sess_dir3 / "rollout-big.jsonl"
        pad_line = json.dumps({"type": "event_msg", "payload": {"type": "noop", "pad": "x" * 1024}}) + "\n"
        head_ev = json.dumps({
            "type": "event_msg",
            "timestamp": base_t,
            "payload": {"type": "token_count", "turn_id": "t1", "info": {"last_token_usage": {"input_tokens": 30, "output_tokens": 12, "total_tokens": 42}}},
        }) + "\n"
        tail_ev = json.dumps({
            "type": "event_msg",
            "timestamp": base_t + 60.0,
            "payload": {"type": "token_count", "turn_id": "t2", "info": {"last_token_usage": {"input_tokens": 6, "output_tokens": 4, "total_tokens": 10}}},
        }) + "\n"
        with big_jsonl.open("wb") as fh:
            fh.write(head_ev.encode("utf-8"))
            fh.write((pad_line * 4400).encode("utf-8"))  # > 4.5 MiB
            fh.write(tail_ev.encode("utf-8"))
        assert big_jsonl.stat().st_size > 4 * 1024 * 1024
        os.utime(big_jsonl, (base_t + 60.0, base_t + 60.0))

        stem3 = hashlib.sha256(b"codex-big-i01a").hexdigest()
        _write_desktop_profile(st3.folder, "codex", stem3, isolation_root=str(codex_home3), alias="Codex Big")
        qm3 = QuotaMonitor(bus3)
        qm3.sync_discovered_instances(now=base_t + 60.0)
        pk3 = compute_pool_key(qm3._salt(), "codex", str(codex_home3))
        hh3 = compute_home_key_hash(str(codex_home3))
        cid3 = "file:" + hashlib.sha256(os.path.normcase(os.path.realpath(str(big_jsonl))).encode("utf-8")).hexdigest()[:16]
        st_big = big_jsonl.stat()
        with bus3._tx(write=True) as conn:
            ensure_quota_schema(conn)
            upsert_pool_tx(conn, pool_key=pk3, kind="codex", now=base_t + 60.0)
            conn.execute("UPDATE instance_quota SET pool_key=? WHERE member_key=?", (pk3, f"inst:codex:{stem3}"))
            set_setting_tx(conn, f"budget:{pk3}", 100, base_t + 60.0)
            conn.execute(
                "INSERT INTO quota_daily_usage (day, source, home_key_hash, pool_key, member_key, kind, model, granularity, "
                "input_tokens, output_tokens, total_tokens, updated_at) VALUES (?, 'codex_jsonl', ?, ?, ?, 'codex', 'unknown', 'config_home', 36, 16, 52, ?)",
                (time.strftime("%Y-%m-%d", time.localtime(base_t + 60.0)), hh3, pk3, f"inst:codex:{stem3}", base_t + 60.0),
            )
            conn.execute(
                "INSERT INTO quota_cursors (collector_id, byte_offset, file_size, mtime_ns, cursor_meta_json, updated_at) "
                "VALUES (?, ?, ?, ?, '{}', ?)",
                (cid3, int(st_big.st_size), int(st_big.st_size), int(st_big.st_mtime_ns), base_t + 60.0),
            )

        qm3.collect_now(now=base_t + 90.0, enforce_throttle=False)
        with bus3._tx(write=False) as conn:
            est_big = conn.execute(
                "SELECT remaining_pct FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk3,),
            ).fetchone()
            assert est_big is not None and abs(float(est_big[0]) - 48.0) < 1e-6, f"expected 48% past 4MiB, got {est_big}"
            assert query_daily_usage(conn, days=7, pool_key=pk3, now=base_t + 90.0)["total_tokens"] == 52
    finally:
        _cleanup(ctl3, bus3)

    # Case D (I01-A incomplete backfill): file truncated smaller than legacy cursor -> insufficient_history + delete stale 100%.
    ctl4, st4, bus4 = _make_bus(tmp_path / "case_d")
    try:
        codex_home4 = tmp_path / "case_d" / "codex_trunc"
        sess_dir4 = codex_home4 / "sessions"
        sess_dir4.mkdir(parents=True)
        trunc_file = sess_dir4 / "rollout-trunc.jsonl"
        trunc_file.write_text(
            json.dumps({
                "type": "event_msg",
                "timestamp": base_t,
                "payload": {"type": "token_count", "turn_id": "tx", "info": {"last_token_usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}},
            }) + "\n",
            encoding="utf-8",
        )
        os.utime(trunc_file, (base_t, base_t))
        stem4 = hashlib.sha256(b"codex-trunc-i01a").hexdigest()
        _write_desktop_profile(st4.folder, "codex", stem4, isolation_root=str(codex_home4), alias="Codex Trunc")
        qm4 = QuotaMonitor(bus4)
        qm4.sync_discovered_instances(now=base_t)
        pk4 = compute_pool_key(qm4._salt(), "codex", str(codex_home4))
        hh4 = compute_home_key_hash(str(codex_home4))
        cid4 = "file:" + hashlib.sha256(os.path.normcase(os.path.realpath(str(trunc_file))).encode("utf-8")).hexdigest()[:16]
        st_tr = trunc_file.stat()
        with bus4._tx(write=True) as conn:
            ensure_quota_schema(conn)
            upsert_pool_tx(conn, pool_key=pk4, kind="codex", now=base_t)
            conn.execute("UPDATE instance_quota SET pool_key=? WHERE member_key=?", (pk4, f"inst:codex:{stem4}"))
            set_setting_tx(conn, f"budget:{pk4}", 100, base_t)
            conn.execute(
                "INSERT INTO quota_daily_usage (day, source, home_key_hash, pool_key, member_key, kind, model, granularity, "
                "input_tokens, output_tokens, total_tokens, updated_at) VALUES (?, 'codex_jsonl', ?, ?, ?, 'codex', 'unknown', 'config_home', 30, 12, 42, ?)",
                (time.strftime("%Y-%m-%d", time.localtime(base_t)), hh4, pk4, f"inst:codex:{stem4}", base_t),
            )
            # Legacy cursor claims more bytes were consumed than currently exist on disk.
            conn.execute(
                "INSERT INTO quota_cursors (collector_id, byte_offset, file_size, mtime_ns, cursor_meta_json, updated_at) "
                "VALUES (?, ?, ?, ?, '{}', ?)",
                (cid4, int(st_tr.st_size) + 5000, int(st_tr.st_size) + 5000, int(st_tr.st_mtime_ns), base_t),
            )
            upsert_window_tx(
                conn,
                pool_key=pk4,
                window_key="codex:estimated_5h",
                remaining_pct=100.0,
                resets_at=base_t + 3600.0,
                is_estimated=1,
                source="estimated_budget",
                observed_at=base_t,
                sampled_at=base_t,
                now=base_t,
            )

        qm4.collect_now(now=base_t + 30.0, enforce_throttle=False)
        with bus4._tx(write=False) as conn:
            bf_row = conn.execute(
                "SELECT value_json FROM quota_settings WHERE key=?",
                (f"minute_buckets_backfilled:codex_jsonl:{hh4}",),
            ).fetchone()
            assert bf_row is not None and json.loads(bf_row[0])["status"] == "insufficient_history"
            w_del = conn.execute(
                "SELECT 1 FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk4,),
            ).fetchone()
            assert w_del is None
    finally:
        _cleanup(ctl4, bus4)

    # Case E (R5-Imp 1): partial log deletion (two files 42+10=52 daily, second file deleted before upgrade)
    # MUST NOT mark 'rebuilt' or emit a partial 58% estimate; must enter insufficient_history & delete legacy window.
    ctl5, st5, bus5 = _make_bus(tmp_path / "case_e")
    try:
        codex_home5 = tmp_path / "case_e" / "codex_partial"
        sess_dir5 = codex_home5 / "sessions"
        sess_dir5.mkdir(parents=True)
        keep_file = sess_dir5 / "rollout-keep.jsonl"
        keep_file.write_text(
            json.dumps({
                "type": "event_msg",
                "timestamp": base_t,
                "payload": {"type": "token_count", "turn_id": "k1", "info": {"last_token_usage": {"input_tokens": 30, "output_tokens": 12, "total_tokens": 42}}},
            }) + "\n",
            encoding="utf-8",
        )
        os.utime(keep_file, (base_t, base_t))
        stem5 = hashlib.sha256(b"codex-partial-r5").hexdigest()
        _write_desktop_profile(st5.folder, "codex", stem5, isolation_root=str(codex_home5), alias="Codex Partial")
        qm5 = QuotaMonitor(bus5)
        qm5.sync_discovered_instances(now=base_t)
        pk5 = compute_pool_key(qm5._salt(), "codex", str(codex_home5))
        hh5 = compute_home_key_hash(str(codex_home5))
        cid5 = "file:" + hashlib.sha256(os.path.normcase(os.path.realpath(str(keep_file))).encode("utf-8")).hexdigest()[:16]
        st_k = keep_file.stat()
        with bus5._tx(write=True) as conn:
            ensure_quota_schema(conn)
            upsert_pool_tx(conn, pool_key=pk5, kind="codex", now=base_t)
            conn.execute("UPDATE instance_quota SET pool_key=? WHERE member_key=?", (pk5, f"inst:codex:{stem5}"))
            set_setting_tx(conn, f"budget:{pk5}", 100, base_t)
            conn.execute(
                "INSERT INTO quota_daily_usage (day, source, home_key_hash, pool_key, member_key, kind, model, granularity, "
                "input_tokens, output_tokens, total_tokens, updated_at) VALUES (?, 'codex_jsonl', ?, ?, ?, 'codex', 'unknown', 'config_home', 36, 16, 52, ?)",
                (time.strftime("%Y-%m-%d", time.localtime(base_t)), hh5, pk5, f"inst:codex:{stem5}", base_t),
            )
            conn.execute(
                "INSERT INTO quota_cursors (collector_id, byte_offset, file_size, mtime_ns, cursor_meta_json, updated_at) "
                "VALUES (?, ?, ?, ?, '{}', ?)",
                (cid5, int(st_k.st_size), int(st_k.st_size), int(st_k.st_mtime_ns), base_t),
            )
            upsert_window_tx(
                conn,
                pool_key=pk5,
                window_key="codex:estimated_5h",
                remaining_pct=100.0,
                resets_at=base_t + 3600.0,
                is_estimated=1,
                source="estimated_budget",
                observed_at=base_t,
                sampled_at=base_t,
                now=base_t,
            )

        qm5.collect_now(now=base_t + 30.0, enforce_throttle=False)
        with bus5._tx(write=False) as conn:
            bf5 = conn.execute(
                "SELECT value_json FROM quota_settings WHERE key=?",
                (f"minute_buckets_backfilled:codex_jsonl:{hh5}",),
            ).fetchone()
            assert bf5 is not None
            bf5_obj = json.loads(bf5[0])
            assert bf5_obj["status"] == "insufficient_history" and bf5_obj.get("windows_invalidated") is True
            assert conn.execute(
                "SELECT 1 FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk5,),
            ).fetchone() is None
    finally:
        _cleanup(ctl5, bus5)

    # Case F (R5-Opt 1): pre-existing insufficient_history state (from prior build without windows_invalidated)
    # MUST idempotently delete legacy fake 100% estimated window while preserving authoritative 65% window.
    ctl6, st6, bus6 = _make_bus(tmp_path / "case_f")
    try:
        codex_home6 = tmp_path / "case_f" / "codex_prev_ih"
        (codex_home6 / "sessions").mkdir(parents=True)
        stem6 = hashlib.sha256(b"codex-prev-ih-r5").hexdigest()
        _write_desktop_profile(st6.folder, "codex", stem6, isolation_root=str(codex_home6), alias="Codex PrevIH")
        qm6 = QuotaMonitor(bus6)
        qm6.sync_discovered_instances(now=base_t)
        pk6 = compute_pool_key(qm6._salt(), "codex", str(codex_home6))
        hh6 = compute_home_key_hash(str(codex_home6))
        with bus6._tx(write=True) as conn:
            ensure_quota_schema(conn)
            upsert_pool_tx(conn, pool_key=pk6, kind="codex", now=base_t)
            conn.execute("UPDATE instance_quota SET pool_key=? WHERE member_key=?", (pk6, f"inst:codex:{stem6}"))
            set_setting_tx(conn, f"budget:{pk6}", 100, base_t)
            set_setting_tx(
                conn,
                f"minute_buckets_backfilled:codex_jsonl:{hh6}",
                {"ts": base_t, "status": "insufficient_history", "valid_after": base_t + 5 * 3600.0},
                base_t,
            )
            upsert_window_tx(
                conn,
                pool_key=pk6,
                window_key="codex:estimated_5h",
                remaining_pct=100.0,
                resets_at=base_t + 3600.0,
                is_estimated=1,
                source="estimated_budget",
                observed_at=base_t,
                sampled_at=base_t,
                now=base_t,
            )
            upsert_window_tx(
                conn,
                pool_key=pk6,
                window_key="codex:primary_300m",
                remaining_pct=65.0,
                resets_at=base_t + 3600.0,
                is_estimated=0,
                source="direct_file",
                observed_at=base_t,
                sampled_at=base_t,
                now=base_t,
            )

        qm6.collect_now(now=base_t + 30.0, enforce_throttle=False)
        with bus6._tx(write=False) as conn:
            bf6 = json.loads(
                conn.execute(
                    "SELECT value_json FROM quota_settings WHERE key=?",
                    (f"minute_buckets_backfilled:codex_jsonl:{hh6}",),
                ).fetchone()[0]
            )
            assert bf6.get("windows_invalidated") is True
            assert conn.execute(
                "SELECT 1 FROM quota_windows WHERE pool_key=? AND window_key='codex:estimated_5h'",
                (pk6,),
            ).fetchone() is None
            w_auth6 = conn.execute(
                "SELECT remaining_pct FROM quota_windows WHERE pool_key=? AND window_key='codex:primary_300m'",
                (pk6,),
            ).fetchone()
            assert w_auth6 is not None and abs(float(w_auth6[0]) - 65.0) < 1e-6
    finally:
        _cleanup(ctl6, bus6)


def test_i06_round2_future_epoch_ack_rejected_and_legacy_omitted_accepted(tmp_path):
    ctl, st, bus = _make_bus(tmp_path)
    try:
        mk_s, fp_s = _member("i06r2_s")
        rid = bus.manage(member_key=mk_s, node_fp=fp_s, action="create", title="Epoch Strict Room")["room_id"]
        m1 = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="msg-1")
        m2 = bus.send(member_key=mk_s, node_fp=fp_s, room_id=rid, text="msg-2")
        s0 = bus.sync(member_key=mk_s, node_fp=fp_s, room_id=rid)
        assert s0["active_rooms_summary"][0]["membership_epoch"] == 1
        assert s0["active_rooms_summary"][0]["agent_acked_seq"] == 0

        # Invalid/stale/future/non-integer epochs MUST all be ignored (including 1.5, NaN, inf, bool, str).
        for bad_epoch in (2, 0, 1.5, float("nan"), float("inf"), True, "1"):
            bus.sync(
                member_key=mk_s, node_fp=fp_s, room_id=rid,
                acks=[{"room_id": rid, "up_to_seq": m2["seq"], "membership_epoch": bad_epoch}],
            )
            assert bus.sync(member_key=mk_s, node_fp=fp_s, room_id=rid)["active_rooms_summary"][0]["agent_acked_seq"] == 0, bad_epoch

        # Exact finite integer epoch (1.0 and 1) advances to m1.
        bus.sync(member_key=mk_s, node_fp=fp_s, room_id=rid, acks=[{"room_id": rid, "up_to_seq": m1["seq"], "membership_epoch": 1.0}])
        assert bus.sync(member_key=mk_s, node_fp=fp_s, room_id=rid)["active_rooms_summary"][0]["agent_acked_seq"] == m1["seq"]

        # Omitted epoch preserves legacy client compatibility and advances to m2.
        bus.sync(member_key=mk_s, node_fp=fp_s, room_id=rid, acks={rid: m2["seq"]})
        assert bus.sync(member_key=mk_s, node_fp=fp_s, room_id=rid)["active_rooms_summary"][0]["agent_acked_seq"] == m2["seq"]
    finally:
        _cleanup(ctl, bus)


def test_desktop_audit_fixes_static_csharp5_contract():
    gc = (ROOT / "desktop" / "CollaborationView.GroupChat.cs").read_text(encoding="utf-8")
    qt = (ROOT / "desktop" / "CollaborationView.Quota.cs").read_text(encoding="utf-8")
    sh = (ROOT / "desktop" / "DesktopApp.StopHotkey.cs").read_text(encoding="utf-8")

    # C# 5 redlines across all edited files.
    for label, txt in (("GroupChat", gc), ("Quota", qt), ("StopHotkey", sh)):
        for tok in ('$"', "nameof(", "?.", "=>"):
            assert tok not in txt, f"forbidden C# 5 token {tok!r} in {label}"

    # Single currentRoomId assignment site (declaration + SwitchGroupChatRoom).
    assert len(re.findall(r"\bcurrentRoomId\s*=", gc)) == 2
    assert "SwitchGroupChatRoom(" in gc
    assert "PruneSubmittedGroupChatDraft(" in gc
    assert "MarkGroupChatReadUpToRendered(" in gc
    # Still clean for test_groupchat_ui_contract.py
    assert "room/quota" not in gc and "utilization" not in gc and "QuotaPlaceholder" in gc

    # O04 in Quota.cs
    assert "quotaPendingForceRefresh" in qt and "quotaFetchSeq" in qt

    # I15, O05 in StopHotkey.cs
    assert "VoiceSettings.Read()" in sh
    assert "File.Replace(tmp, path, null)" in sh


ROUND2_WPF_HARNESS = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

class Round2GroupChatFixture
{
    static readonly BindingFlags F = BindingFlags.Instance | BindingFlags.NonPublic;
    static void Check(bool ok, string msg) { if (!ok) throw new Exception("CHECK FAILED: " + msg); }
    static void SetF(object obj, string name, object val)
    {
        var fi = obj.GetType().GetField(name, F);
        Check(fi != null, "missing field " + name);
        fi.SetValue(obj, val);
    }
    static object GetF(object obj, string name)
    {
        var fi = obj.GetType().GetField(name, F);
        Check(fi != null, "missing field " + name);
        return fi.GetValue(obj);
    }
    static void WaitUntil(Dispatcher d, Func<bool> cond, int timeoutMs, string label)
    {
        var end = DateTime.UtcNow.AddMilliseconds(timeoutMs);
        while (DateTime.UtcNow < end)
        {
            d.Invoke(DispatcherPriority.Background, new Action(delegate { }));
            if (cond()) return;
            System.Threading.Thread.Sleep(20);
        }
        throw new Exception("timeout waiting for: " + label);
    }
    static void PumpFor(Dispatcher d, int ms)
    {
        var end = DateTime.UtcNow.AddMilliseconds(ms);
        while (DateTime.UtcNow < end)
        {
            d.Invoke(DispatcherPriority.Background, new Action(delegate { }));
            System.Threading.Thread.Sleep(15);
        }
    }

    static object CreateDesktopView(Assembly asm, out Window win)
    {
        var viewType = asm.GetType("OpenComputerUseDesktop.DesktopView");
        string xamlPath = Environment.GetEnvironmentVariable("OCU_HARNESS_VIEW_XAML");
        using (var fs = File.OpenRead(xamlPath))
        {
            win = (Window)System.Windows.Markup.XamlReader.Load(fs);
        }
        var view = System.Runtime.Serialization.FormatterServices.GetUninitializedObject(viewType);
        SetF(view, "window", win);
        SetF(view, "collabViewReady", true);
        SetF(view, "lastInteropSnapshot", new Dictionary<string, object>());
        SetF(view, "roomChatTimer", new DispatcherTimer { Interval = TimeSpan.FromSeconds(30) });
        SetF(view, "roomAllRooms", new List<Dictionary<string, object>>());
        SetF(view, "roomCurrentMembers", new List<Dictionary<string, object>>());
        SetF(view, "roomKindIndexMap", new Dictionary<string, int>(StringComparer.Ordinal));
        SetF(view, "roomKindTotalMap", new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase));
        SetF(view, "roomDraftsByRoomId", Activator.CreateInstance(viewType.GetField("roomDraftsByRoomId", F).FieldType));
        SetF(view, "roomLastMarkedReadSeq", new Dictionary<string, long>(StringComparer.Ordinal));
        SetF(view, "roomPendingMarkReadSeq", new Dictionary<string, long>(StringComparer.Ordinal));
        SetF(view, "roomPendingFiles", new List<Dictionary<string, object>>());
        SetF(view, "roomForcedTargetKeys", new List<string>());
        SetF(view, "roomMessagesBySeq", new Dictionary<long, Dictionary<string, object>>());
        SetF(view, "roomBubbleByMessageId", new Dictionary<string, FrameworkElement>(StringComparer.Ordinal));
        SetF(view, "quotaPoolsByKey", new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal));
        SetF(view, "quotaInstancesByMemberKey", new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal));
        SetF(view, "quotaPoolsList", new List<Dictionary<string, object>>());
        SetF(view, "quotaInstancesList", new List<Dictionary<string, object>>());
        SetF(view, "quotaActiveAlerts", new List<Dictionary<string, object>>());
        SetF(view, "quotaOverviewDays", 7);
        SetF(view, "quotaLastFetchUtc", DateTime.MinValue);
        SetF(view, "quotaBannerAlertId", "");
        return view;
    }

    static Dictionary<string, object> MkFile(string fid, string name)
    {
        return new Dictionary<string, object> {
            { "file_id", fid },
            { "display_name", name },
            { "size_bytes", 128.0 },
            { "uploading", false }
        };
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            var asm = Assembly.LoadFrom(args[0]);
            var app = Application.Current ?? new Application();
            Window win;
            object view = CreateDesktopView(asm, out win);
            var vt = view.GetType();
            vt.GetMethod("InitializeGroupChatRoomView", F).Invoke(view, null);
            PumpFor(win.Dispatcher, 150);

            var openRoom = vt.GetMethod("OpenGroupChatRoom", F);
            var sendMsg = vt.GetMethod("SendGroupChatMessage", F);
            var refreshInc = vt.GetMethod("RefreshGroupChatIncremental", F);
            var renderList = vt.GetMethod("RenderGroupChatRoomListItems", F);
            var inputBox = (TextBox)GetF(view, "roomInputText");
            var pending = (List<Dictionary<string, object>>)GetF(view, "roomPendingFiles");
            var forced = (List<string>)GetF(view, "roomForcedTargetKeys");
            var allRooms = (List<Dictionary<string, object>>)GetF(view, "roomAllRooms");

            allRooms.Add(new Dictionary<string, object> { { "room_id", "room_a" }, { "title", "Room A" } });
            allRooms.Add(new Dictionary<string, object> { { "room_id", "room_b" }, { "title", "Room B" } });

            // I03 + I05(1): Open room_a (loads seq 1..100), marks read up to 100.
            openRoom.Invoke(view, new object[] { "room_a" });
            WaitUntil(win.Dispatcher, delegate { return (long)GetF(view, "roomMaxLoadedSeq") == 100; }, 5000, "room_a initial load");
            PumpFor(win.Dispatcher, 250);

            // I03: Draft + file + target in room_a survive switching to room_b and back.
            inputBox.Text = "Draft A";
            pending.Add(MkFile("f_a1", "a1.txt"));
            forced.Add("inst:codex:peer1");
            openRoom.Invoke(view, new object[] { "room_b" });
            Check(inputBox.Text == "", "room_b draft should start empty, got: " + inputBox.Text);
            Check(pending.Count == 0, "room_b pending files should start empty");
            Check(forced.Count == 0, "room_b forced targets should start empty");

            // Auto-select path (RenderGroupChatRoomListItems(true)) restores room_a draft cleanly.
            SetF(view, "currentRoomId", "");
            renderList.Invoke(view, new object[] { true });
            string afterAuto = (string)GetF(view, "currentRoomId");
            Check(afterAuto == "room_a", "auto-select should pick room_a, got: " + afterAuto);
            WaitUntil(win.Dispatcher, delegate { return (long)GetF(view, "roomMaxLoadedSeq") == 100; }, 5000, "room_a reload after auto-select");
            Check(inputBox.Text == "Draft A", "auto-select must restore room_a draft, got: " + inputBox.Text);
            Check(pending.Count == 1 && (string)pending[0]["file_id"] == "f_a1", "auto-select must restore room_a pending file");
            Check(forced.Count == 1 && forced[0] == "inst:codex:peer1", "auto-select must restore room_a forced target");

            // I04 + I05(2): Send "Msg A" + f_a1 while server delays /room/post; edit "Msg B" + f_a2 in flight.
            inputBox.Text = "Msg A";
            sendMsg.Invoke(view, null);
            Check((bool)GetF(view, "roomSending"), "roomSending should be true while post is in flight");
            inputBox.Text = "Msg B";
            pending.Add(MkFile("f_a2", "a2.txt"));
            WaitUntil(win.Dispatcher, delegate { return !(bool)GetF(view, "roomSending"); }, 6000, "first send completion");
            PumpFor(win.Dispatcher, 300);

            Check(inputBox.Text == "Msg B", "I04 same-room post-submit text must be preserved, got: " + inputBox.Text);
            Check(pending.Count == 1 && (string)pending[0]["file_id"] == "f_a2", "I04 only submitted f_a1 removed, f_a2 kept");
            Check(forced.Count == 0, "unchanged submitted forced target cleared");

            // O01: right after post succeeded AND first incremental refresh failed (HTTP 500),
            // roomMaxLoadedSeq must STILL be 100 and mark-read for 106 must NOT have been sent yet.
            Check((long)GetF(view, "roomMaxLoadedSeq") == 100, "O01 roomMaxLoadedSeq must stay 100 after failed refresh");
            var postRoute = vt.GetMethod("PostGroupChatRoute", BindingFlags.Static | BindingFlags.NonPublic);
            object[] auditArgs = new object[] { "_test_audit_state", new Dictionary<string, object>(), null };
            postRoute.Invoke(null, auditArgs);
            var auditResp = (Dictionary<string, object>)auditArgs[2];
            long maxMarkedMid = Convert.ToInt64(auditResp["max_marked"]);
            Check(maxMarkedMid == 100, "O01 mark-read must NOT advance past 100 while refresh failed, got: " + maxMarkedMid);

            // I05(3): RefreshIncremental succeeds returning 101..106 -> now mark-read advances to 106.
            refreshInc.Invoke(view, new object[] { true });
            WaitUntil(win.Dispatcher, delegate { return (long)GetF(view, "roomMaxLoadedSeq") == 106; }, 5000, "incremental render 106");
            PumpFor(win.Dispatcher, 250);

            // R3-I03: Delete and re-type identical text ("收到") AND clear and re-select identical target in flight.
            var clearTargetBtn = (Button)GetF(view, "roomTargetClearButton");
            forced.Add("inst:codex:peer1");
            SetF(view, "roomCurrentTargetDraftVersion", (long)GetF(view, "roomCurrentTargetDraftVersion") + 1);
            inputBox.Text = "收到";
            sendMsg.Invoke(view, null);
            inputBox.Text = "";
            inputBox.Text = "收到";
            clearTargetBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            forced.Add("inst:codex:peer1");
            SetF(view, "roomCurrentTargetDraftVersion", (long)GetF(view, "roomCurrentTargetDraftVersion") + 1);
            WaitUntil(win.Dispatcher, delegate { return !(bool)GetF(view, "roomSending"); }, 6000, "identical retype send completion");
            PumpFor(win.Dispatcher, 200);
            Check(inputBox.Text == "收到", "R3-I03 deleted+retyped identical text must be preserved, got: " + inputBox.Text);
            Check(forced.Count == 1 && forced[0] == "inst:codex:peer1", "R3-I03 cleared+reselected identical target must be preserved");

            // I04 cross-room: send "Msg C" (+ f_a2) in room_a, edit "Msg D" (+ f_a3) in flight, switch to room_b before post returns.
            inputBox.Text = "Msg C";
            sendMsg.Invoke(view, null);
            inputBox.Text = "Msg D";
            pending.Add(MkFile("f_a3", "a3.txt"));
            openRoom.Invoke(view, new object[] { "room_b" });
            WaitUntil(win.Dispatcher, delegate { return !(bool)GetF(view, "roomSending"); }, 6000, "second send completion");
            openRoom.Invoke(view, new object[] { "room_a" });
            Check(inputBox.Text == "Msg D", "I04 cross-room post-submit edit must be preserved, got: " + inputBox.Text);
            Check(pending.Count == 1 && (string)pending[0]["file_id"] == "f_a3", "I04 cross-room submitted f_a2 removed and new f_a3 kept");

            Console.WriteLine("PASS Round2+3 WPF E2E I03/I04/I05/R3-I03/O01");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.ToString());
            return 1;
        }
    }
}
'''


@pytest.mark.skipif(os.name != "nt" or not CSC.exists(), reason="Windows WPF required")
def test_desktop_round2_draft_send_and_mark_read_e2e(tmp_path):
    # Compile desktop exe into tmp_path (NEVER touch repo-root opencomputeruse.exe).
    out_exe = tmp_path / "opencomputeruse.exe"
    comp_app = subprocess.run(
        [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(ROOT / "desktop" / "build.ps1"),
            "-OutputPath", str(out_exe),
        ],
        cwd=str(ROOT), capture_output=True, text=True, errors="replace", timeout=240,
    )
    assert comp_app.returncode == 0, comp_app.stdout[-4000:] + "\n" + comp_app.stderr[-2000:]

    cs_path = tmp_path / "Round2GroupChatFixture.cs"
    fixture_exe = tmp_path / "Round2GroupChatFixture.exe"
    cs_path.write_text(ROUND2_WPF_HARNESS, encoding="utf-8")
    refs = [CSC.parent / "WPF" / x for x in ("WindowsBase.dll", "PresentationFramework.dll", "PresentationCore.dll")]
    refs.append(CSC.parent / "System.Xaml.dll")
    comp_fx = subprocess.run(
        [str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5", f"/out:{fixture_exe}",
         *[f"/reference:{r}" for r in refs], str(cs_path)],
        capture_output=True, text=True, errors="replace", timeout=90,
    )
    assert comp_fx.returncode == 0, comp_fx.stdout + "\n" + comp_fx.stderr

    token = "r2-tok-mock"
    lock = threading.Lock()
    state = {"mark_reads": [], "events": [], "fail_next_inc": True, "inc_calls": 0}

    class MockHub(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, obj: dict):
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads((self.rfile.read(ln) if ln > 0 else b"{}").decode("utf-8"))
            if self.headers.get("Authorization", "") != f"Bearer {token}":
                self._send(401, {"ok": False})
                return
            p = self.path.split("?", 1)[0]
            if p == "/_hub/admin/interop/_test_audit_state":
                with lock:
                    ra = [seq for rid, seq in state["mark_reads"] if rid == "room_a"]
                    mx = max(ra) if ra else 0
                self._send(200, {"ok": True, "max_marked": mx})
                return
            if p == "/_hub/admin/interop/room/messages":
                rid = body.get("room_id")
                after = int(body.get("after_seq") or 0)
                if rid == "room_a" and after == 0:
                    self._send(200, {
                        "ok": True, "room_id": "room_a", "title": "Room A", "has_more": False,
                        "messages": [{"id": "m100", "seq": 100, "sender_kind": "local_user", "sender_alias": "我", "msg_type": "chat", "visibility": "room", "text": "seq100", "created_at": 1766900000.0}],
                    })
                    return
                if rid == "room_a" and after == 100:
                    with lock:
                        state["inc_calls"] += 1
                        if state["fail_next_inc"]:
                            state["fail_next_inc"] = False
                            state["events"].append(("inc_fail", 100))
                            self._send(500, {"ok": False, "error": "injected_fail"})
                            return
                        state["events"].append(("inc_ok", 106))
                    self._send(200, {
                        "ok": True, "room_id": "room_a", "title": "Room A", "has_more": False,
                        "messages": [
                            {"id": "m105", "seq": 105, "sender_kind": "agent", "sender_alias": "Peer", "msg_type": "chat", "visibility": "room", "text": "seq105", "created_at": 1766900005.0},
                            {"id": "m106", "seq": 106, "sender_kind": "local_user", "sender_alias": "我", "msg_type": "chat", "visibility": "room", "text": "Msg A", "created_at": 1766900006.0},
                        ],
                    })
                    return
                self._send(200, {"ok": True, "room_id": rid, "title": rid, "has_more": False, "messages": []})
                return
            if p == "/_hub/admin/interop/room/members":
                self._send(200, {"ok": True, "members": []})
                return
            if p == "/_hub/admin/interop/room/post":
                time.sleep(0.35)
                with lock:
                    state["events"].append(("post", 106))
                self._send(200, {"ok": True, "message_id": "m106", "seq": 106, "room_id": body.get("room_id")})
                return
            if p == "/_hub/admin/interop/room/mark-read":
                seq_v = int(body.get("up_to_seq") or 0)
                with lock:
                    state["mark_reads"].append((body.get("room_id"), seq_v))
                    state["events"].append(("mark_read", seq_v))
                self._send(200, {"ok": True, "ui_read_seq": seq_v})
                return
            self._send(200, {
                "ok": True,
                "rooms": [
                    {"room_id": "room_a", "title": "Room A"},
                    {"room_id": "room_b", "title": "Room B"},
                ],
                "pending_invites": [],
            })

    srv = ThreadingHTTPServer(("127.0.0.1", 0), MockHub)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        hub_rt = tmp_path / "hub-runtime.json"
        hub_rt.write_text(json.dumps({"port": int(srv.server_address[1]), "local_token": token}), encoding="utf-8")
        env = dict(os.environ)
        for k in list(env.keys()):
            if k.startswith("GEMINI_MCP_") and k != "GEMINI_MCP_HUB_RUNTIME_PATH":
                env.pop(k, None)
        env["GEMINI_MCP_HUB_RUNTIME_PATH"] = str(hub_rt)
        env["GEMINI_MCP_STATE_DIR"] = str(tmp_path / "hstate")
        env["OCU_HARNESS_VIEW_XAML"] = str(ROOT / "desktop" / "View.xaml")
        run = subprocess.run(
            [str(fixture_exe), str(out_exe)],
            capture_output=True, text=True, errors="replace", timeout=90, env=env,
        )
        assert run.returncode == 0, "STDOUT:\n" + run.stdout[-4000:] + "\nSTDERR:\n" + run.stderr[-4000:]
        assert "PASS Round2+3 WPF E2E I03/I04/I05/R3-I03/O01" in run.stdout
        with lock:
            reads = [seq for rid, seq in state["mark_reads"] if rid == "room_a"]
            events = list(state["events"])
        # O01 strict chronological proof: post(106) -> inc_fail(100) -> inc_ok(106) -> mark_read(106).
        idx_post = events.index(("post", 106))
        idx_fail = events.index(("inc_fail", 100))
        idx_ok = events.index(("inc_ok", 106))
        idx_mark106 = events.index(("mark_read", 106))
        assert reads[0] == 100
        assert idx_post < idx_fail < idx_ok < idx_mark106, f"bad chronological order: {events}"
        assert ("mark_read", 106) not in events[:idx_ok], f"mark_read(106) fired before render: {events}"
        assert state["inc_calls"] >= 2, "expected failed first incremental refresh followed by succeeding render"
    finally:
        srv.shutdown()
        srv.server_close()
