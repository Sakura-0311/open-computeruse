"""Comprehensive tests for multi-session collaboration chat and context rounds."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from starlette.testclient import TestClient

from open_computeruse.core import Controls
from open_computeruse.interop import (
    AgentInteropBus,
    DEFAULT_CONTEXT_ROUNDS,
    InteropError,
    LEGACY_HISTORY_CHAIN_ID,
    STATUS_QUEUED,
)
from open_computeruse.server import create_app
from open_computeruse.state import LocalState


class CollabSessionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ocu-sessions-")
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "interop.db"
        self.audit_rows: list[tuple] = []
        self.bus = AgentInteropBus(
            self.db_path,
            audit_fn=lambda action, risk, outcome, ms, client_id=None, detail="": self.audit_rows.append(
                (action, outcome, client_id, detail)
            ),
        )
        self.fp_a1 = "fp_" + "a1" * 8
        self.fp_a2 = "fp_" + "a2" * 8
        self.fp_b1 = "fp_" + "b1" * 8
        self.fp_b2 = "fp_" + "b2" * 8
        for fp, name in (
            (self.fp_a1, "Alpha1"),
            (self.fp_a2, "Alpha2"),
            (self.fp_b1, "Beta1"),
            (self.fp_b2, "Beta2"),
        ):
            self.bus.touch_node(fp, display_name=name, client_type="codex")
        # Approve Group A (A1 <-> A2) and Group B (B1 <-> B2), keep cross-group edges OFF.
        for cmd, tgt in (
            (self.fp_a1, self.fp_a2),
            (self.fp_a2, self.fp_a1),
            (self.fp_b1, self.fp_b2),
            (self.fp_b2, self.fp_b1),
        ):
            self.bus.set_matrix_entry(cmd, tgt, "message", risk_acknowledged=True)

    def tearDown(self):
        self.bus.close()
        self.tmp.cleanup()

    def test_parallel_sessions_zero_crosstalk_and_matrix_enforced(self):
        sa = self.bus.create_session(title="Session A", participants=[self.fp_a1, self.fp_a2])
        sb = self.bus.create_session(title="Session B", participants=[self.fp_b1, self.fp_b2])
        cid_a, cid_b = sa["chain_id"], sb["chain_id"]

        m_a = self.bus.send_message(self.fp_a1, self.fp_a2, "alpha hello", chain_id=cid_a)
        m_b = self.bus.send_message(self.fp_b1, self.fp_b2, "beta hello", chain_id=cid_b)
        self.assertEqual(m_a["chain_id"], cid_a)
        self.assertEqual(m_b["chain_id"], cid_b)

        # Unapproved cross-group edge remains blocked even when placed in the same session!
        sx = self.bus.create_session(title="Cross", participants=[self.fp_a1, self.fp_b1])
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a1, self.fp_b1, "forbidden", chain_id=sx["chain_id"])
        self.assertEqual(ctx.exception.code, "MATRIX_NOT_APPROVED")

        # Non-participant cannot send into Session A
        with self.assertRaises(InteropError) as ctx2:
            self.bus.send_message(self.fp_b1, self.fp_b2, "wrong session", chain_id=cid_a)
        self.assertEqual(ctx2.exception.code, "SESSION_PARTICIPANT_MISMATCH")

        snap = self.bus.admin_snapshot()
        msgs_a = [m for m in snap["messages"] if m["chain_id"] == cid_a]
        msgs_b = [m for m in snap["messages"] if m["chain_id"] == cid_b]
        self.assertEqual([m["text"] for m in msgs_a], ["alpha hello"])
        self.assertEqual([m["text"] for m in msgs_b], ["beta hello"])

    def test_independent_pause_cancel_interject_unread_and_global_overrides(self):
        sa = self.bus.create_session(title="A", participants=[self.fp_a1, self.fp_a2])
        sb = self.bus.create_session(title="B", participants=[self.fp_b1, self.fp_b2])
        cid_a, cid_b = sa["chain_id"], sb["chain_id"]

        # Queue one message in each session
        m_a = self.bus.send_message(self.fp_a1, self.fp_a2, "a1", chain_id=cid_a)
        m_b = self.bus.send_message(self.fp_b1, self.fp_b2, "b1", chain_id=cid_b)
        self.assertEqual(m_a["delivery_status"], STATUS_QUEUED)
        self.assertEqual(m_b["delivery_status"], STATUS_QUEUED)

        # Pause Session A only: A rejects new sends, B continues normally
        self.bus.pause_chain(chain_id=cid_a, paused=True)
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a1, self.fp_a2, "blocked while paused", chain_id=cid_a)
        self.assertEqual(ctx.exception.code, "CHAIN_PAUSED")
        m_b2 = self.bus.send_message(self.fp_b1, self.fp_b2, "b2 ok", chain_id=cid_b)
        self.assertTrue(m_b2["ok"])

        # Canceling queued messages in Session A leaves Session B queued messages untouched
        canc = self.bus.cancel_session_queued(cid_a)
        self.assertEqual(canc["canceled"], 1)
        snap = self.bus.admin_snapshot()
        b_states = [m["delivery_status"] for m in snap["messages"] if m["chain_id"] == cid_b]
        self.assertEqual(b_states, [STATUS_QUEUED, STATUS_QUEUED])

        # Resume A; user interjection into A ("*") delivers ONLY to A participants, NOT B!
        self.bus.pause_chain(chain_id=cid_a, paused=False)
        self.bus.user_interject("only for session A", chain_id=cid_a, to_fp="*")
        a2_inbox = self.bus.list_peers(self.fp_a2, include_inbox=True)["inbox"]
        b2_inbox = self.bus.list_peers(self.fp_b2, include_inbox=True)["inbox"]
        self.assertTrue(any(m["text"] == "only for session A" for m in a2_inbox))
        self.assertFalse(any(m["text"] == "only for session A" for m in b2_inbox))

        # Per-session unread counts clear independently
        self.bus.send_message(self.fp_a1, self.fp_a2, "a new", chain_id=cid_a)
        self.bus.send_message(self.fp_b1, self.fp_b2, "b new", chain_id=cid_b)
        self.bus.mark_session_read(cid_a)
        chains = {c["chain_id"]: c for c in self.bus.admin_snapshot()["chains"]}
        self.assertEqual(chains[cid_a]["unread_count"], 0)
        self.assertGreater(chains[cid_b]["unread_count"], 0)

        # Global pause overrides BOTH sessions
        self.bus.pause_chain(paused=True)
        for cid, f1, f2 in ((cid_a, self.fp_a1, self.fp_a2), (cid_b, self.fp_b1, self.fp_b2)):
            with self.assertRaises(InteropError) as gctx:
                self.bus.send_message(f1, f2, "under global pause", chain_id=cid)
            self.assertEqual(gctx.exception.code, "CHAIN_PAUSED")
        self.bus.pause_chain(paused=False)

        # Emergency stop breaks BOTH sessions
        self.bus.on_emergency_stop()
        chains_em = {c["chain_id"]: c for c in self.bus.admin_snapshot()["chains"]}
        self.assertTrue(chains_em[cid_a]["broken_by_emergency"])
        self.assertTrue(chains_em[cid_b]["broken_by_emergency"])

    def test_archive_preserves_messages_timeline_and_audit(self):
        sa = self.bus.create_session(title="ArchiveMe", participants=[self.fp_a1, self.fp_a2])
        cid = sa["chain_id"]
        self.bus.send_message(self.fp_a1, self.fp_a2, "keep in archive", chain_id=cid)
        arch = self.bus.archive_session(cid, archived=True)
        self.assertTrue(arch["archived"])
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a1, self.fp_a2, "nope", chain_id=cid)
        self.assertEqual(ctx.exception.code, "SESSION_ARCHIVED")
        snap = self.bus.admin_snapshot()
        self.assertTrue(any(m["text"] == "keep in archive" for m in snap["messages"]))
        self.assertTrue(any(e["event_type"] == "session_archived" for e in snap["timeline"]))
        self.assertTrue(any(a[0] == "interop_session_archive" for a in self.audit_rows))
        # Unarchive restores usability
        self.bus.archive_session(cid, archived=False)
        res = self.bus.send_message(self.fp_a1, self.fp_a2, "back again", chain_id=cid)
        self.assertTrue(res["ok"])

    def test_legacy_single_stream_migrates_without_losing_messages(self):
        legacy_db = self.root / "legacy.db"
        conn = sqlite3.connect(str(legacy_db))
        conn.executescript(
            """
            CREATE TABLE interop_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                max_delegation_depth INTEGER NOT NULL DEFAULT 1,
                max_chain_messages INTEGER NOT NULL DEFAULT 10,
                max_delegations_per_hour INTEGER NOT NULL DEFAULT 20,
                default_timeout_s INTEGER NOT NULL DEFAULT 300,
                allow_remote_interop INTEGER NOT NULL DEFAULT 0,
                swarm_enabled INTEGER NOT NULL DEFAULT 0,
                global_paused INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO interop_config (id) VALUES (1);
            CREATE TABLE interop_nodes (
                fingerprint TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                client_type TEXT NOT NULL,
                status TEXT NOT NULL,
                auth_scope_summary TEXT NOT NULL,
                ingress_scope TEXT NOT NULL,
                supports_push_wake INTEGER NOT NULL DEFAULT 0,
                last_seen REAL NOT NULL,
                created_at REAL NOT NULL,
                last_read_ts REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE interop_matrix (
                commander_fp TEXT NOT NULL,
                target_fp TEXT NOT NULL,
                level TEXT NOT NULL,
                risk_acknowledged INTEGER NOT NULL DEFAULT 0,
                approved_at REAL,
                approved_by TEXT,
                PRIMARY KEY (commander_fp, target_fp)
            );
            CREATE TABLE interop_chains (
                chain_id TEXT PRIMARY KEY,
                root_message_id TEXT,
                paused INTEGER NOT NULL DEFAULT 0,
                broken_by_emergency INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE interop_messages (
                id TEXT PRIMARY KEY,
                chain_id TEXT NOT NULL,
                parent_message_id TEXT,
                depth INTEGER NOT NULL DEFAULT 1,
                chain_path_json TEXT NOT NULL,
                from_fp TEXT NOT NULL,
                from_label TEXT NOT NULL,
                sender_kind TEXT NOT NULL,
                to_fp TEXT NOT NULL,
                to_label TEXT NOT NULL,
                kind TEXT NOT NULL,
                text TEXT NOT NULL,
                attachments_json TEXT NOT NULL,
                task_spec_json TEXT NOT NULL,
                delivery_status TEXT NOT NULL,
                delivery_mode TEXT NOT NULL,
                chain_broken INTEGER NOT NULL DEFAULT 0,
                reply_to_id TEXT,
                result_summary TEXT,
                result_full TEXT,
                approval_level_used TEXT,
                approval_recorded_at REAL,
                status_note TEXT,
                created_at REAL NOT NULL,
                delivered_at REAL,
                completed_at REAL,
                expires_at REAL,
                broadcast_id TEXT
            );
            INSERT INTO interop_chains VALUES ('ch_old1', 'm1', 0, 0, 100.0, 101.0);
            INSERT INTO interop_chains VALUES ('ch_old2', 'm2', 0, 0, 102.0, 103.0);
            INSERT INTO interop_messages (id, chain_id, depth, chain_path_json, from_fp, from_label, sender_kind, to_fp, to_label, kind, text, attachments_json, task_spec_json, delivery_status, delivery_mode, chain_broken, created_at)
              VALUES ('m1', 'ch_old1', 1, '[]', 'fp_x', 'X', 'agent', 'fp_y', 'Y', 'message', 'legacy one', '[]', '{}', 'replied', 'direct', 0, 100.0);
            INSERT INTO interop_messages (id, chain_id, depth, chain_path_json, from_fp, from_label, sender_kind, to_fp, to_label, kind, text, attachments_json, task_spec_json, delivery_status, delivery_mode, chain_broken, created_at)
              VALUES ('m2', 'ch_old2', 1, '[]', 'fp_y', 'Y', 'agent', 'fp_x', 'X', 'message', 'legacy two', '[]', '{}', 'replied', 'direct', 0, 102.0);
            """
        )
        conn.commit()
        conn.close()

        migrated_bus = AgentInteropBus(legacy_db)
        try:
            snap = migrated_bus.admin_snapshot()
            legacy_chain = next(c for c in snap["chains"] if c["chain_id"] == LEGACY_HISTORY_CHAIN_ID)
            self.assertTrue(legacy_chain["is_legacy_history"])
            self.assertEqual(legacy_chain["message_count"], 2)
            self.assertEqual(
                {m["text"] for m in snap["messages"] if m["chain_id"] == LEGACY_HISTORY_CHAIN_ID},
                {"legacy one", "legacy two"},
            )
            self.assertEqual(len(snap["chains"]), 1)
        finally:
            migrated_bus.close()

    def test_context_rounds_0_3_50_override_secret_scan_and_restart_persistence(self):
        self.assertEqual(self.bus.get_config()["default_context_rounds"], DEFAULT_CONTEXT_ROUNDS)
        self.bus.update_limits(max_chain_messages=100, max_delegations_per_hour=200, default_context_rounds=10)

        # Create 3 sessions: s0 (override 0), s3 (override 3), s50 (override 50)
        s0 = self.bus.create_session(title="R0", participants=[self.fp_a1, self.fp_a2], context_rounds=0)
        s3 = self.bus.create_session(title="R3", participants=[self.fp_a1, self.fp_a2], context_rounds=3)
        s50 = self.bus.create_session(title="R50", participants=[self.fp_b1, self.fp_b2], context_rounds=50)
        s_def = self.bus.create_session(title="Inherit10", participants=[self.fp_a1, self.fp_a2])

        # Populate s0 with 3 turns + verify 0 attached
        self.bus.send_message(self.fp_a1, self.fp_a2, "s0-1", chain_id=s0["chain_id"])
        self.bus.send_message(self.fp_a1, self.fp_a2, "s0-2", chain_id=s0["chain_id"])
        m0_last = self.bus.send_message(self.fp_a1, self.fp_a2, "s0-last", chain_id=s0["chain_id"])

        # Populate s3 with 4 agent turns + 1 user interjection + final turn
        for i in range(4):
            self.bus.send_message(self.fp_a1, self.fp_a2, f"s3-{i}", chain_id=s3["chain_id"])
        self.bus.user_interject("user-turn-s3", chain_id=s3["chain_id"], to_fp=self.fp_a2)
        m3_last = self.bus.send_message(self.fp_a1, self.fp_a2, "s3-last", chain_id=s3["chain_id"])

        # Populate s_def with 12 prior turns + final -> inherits global 10
        for i in range(12):
            self.bus.send_message(self.fp_a1, self.fp_a2, f"def-{i}", chain_id=s_def["chain_id"])
        m_def_last = self.bus.send_message(self.fp_a1, self.fp_a2, "def-last", chain_id=s_def["chain_id"])

        inbox_a2 = {m["id"]: m for m in self.bus.list_peers(self.fp_a2, include_inbox=True)["inbox"]}
        self.assertEqual(inbox_a2[m0_last["message_id"]]["context_rounds_attached"], 0)
        self.assertEqual(inbox_a2[m0_last["message_id"]]["context_history"], [])

        ctx3 = inbox_a2[m3_last["message_id"]]["context_history"]
        self.assertEqual(len(ctx3), 3)
        self.assertEqual([c["round"] for c in ctx3], [1, 2, 3])
        self.assertTrue(any(c["source"] == "user" and c["text"] == "user-turn-s3" for c in ctx3))

        ctx_def = inbox_a2[m_def_last["message_id"]]["context_history"]
        self.assertEqual(len(ctx_def), 10)
        self.assertEqual(inbox_a2[m_def_last["message_id"]]["context_rounds_limit"], 10)

        # Populate s50 with 55 prior turns (marked replied so inbox LIMIT 50 holds m50_last) + inject a secret in one prior row
        for i in range(55):
            r = self.bus.send_message(self.fp_b1, self.fp_b2, f"s50-{i}", chain_id=s50["chain_id"])
            with self.bus._tx():
                self.bus._conn.execute(
                    "UPDATE interop_messages SET delivery_status = 'replied', completed_at = created_at WHERE id = ?",
                    (r["message_id"],),
                )
        with self.bus._tx():
            self.bus._conn.execute(
                "UPDATE interop_messages SET text = ? WHERE chain_id = ? AND text = 's50-54'",
                ("leaked sk-abcdefghijklmnopqrstuvwxyz0123", s50["chain_id"]),
            )
        m50_last = self.bus.send_message(self.fp_b1, self.fp_b2, "s50-last", chain_id=s50["chain_id"])
        inbox_b2 = {m["id"]: m for m in self.bus.list_peers(self.fp_b2, include_inbox=True)["inbox"]}
        msg50 = inbox_b2[m50_last["message_id"]]
        self.assertEqual(len(msg50["context_history"]), 50)
        self.assertEqual(msg50["context_blocked_count"], 1)
        self.assertTrue(msg50["context_blocked_notice"])
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz0123", json.dumps(msg50["context_history"], ensure_ascii=False))
        self.assertTrue(any(c["context_blocked"] for c in msg50["context_history"]))
        self.assertTrue(any(a[0] == "interop_context_secret_blocked" for a in self.audit_rows))

        # Restart persistence: sessions, unread watermarks, global & per-session rounds survive close/reopen
        self.bus.mark_session_read(s3["chain_id"])
        self.bus.close()
        reopened = AgentInteropBus(self.db_path)
        try:
            self.assertEqual(reopened.get_config()["default_context_rounds"], 10)
            chains = {c["chain_id"]: c for c in reopened.admin_snapshot()["chains"]}
            self.assertEqual(chains[s0["chain_id"]]["context_rounds"], 0)
            self.assertEqual(chains[s3["chain_id"]]["context_rounds"], 3)
            self.assertEqual(chains[s50["chain_id"]]["context_rounds"], 50)
            self.assertIsNone(chains[s_def["chain_id"]]["context_rounds"])
            self.assertEqual(chains[s_def["chain_id"]]["effective_context_rounds"], 10)
            self.assertEqual(chains[s3["chain_id"]]["unread_count"], 0)
        finally:
            reopened.close()

    def test_http_admin_session_routes_and_limits(self):
        state = LocalState(self.root)
        state.initialize()
        controls = Controls(state, coordination_db_path=self.root / "coord.db")
        try:
            app = create_app(state, controls, port=48192, hub_local_token="sess-admin-tok")
            hdrs = {"Authorization": "Bearer sess-admin-tok"}
            with TestClient(app, base_url="http://127.0.0.1:48192", client=("127.0.0.1", 43210)) as http:
                r_lim = http.post("/_hub/admin/interop/limits", headers=hdrs, json={"default_context_rounds": 7})
                self.assertEqual(r_lim.status_code, 200, r_lim.text)
                self.assertEqual(r_lim.json()["interop"]["limits"]["default_context_rounds"], 7)

                r_new = http.post("/_hub/admin/interop/session/create", headers=hdrs, json={"title": "Topic 1", "context_rounds": 4})
                self.assertEqual(r_new.status_code, 200, r_new.text)
                cid = r_new.json()["chain_id"]

                r_set = http.post("/_hub/admin/interop/session/settings", headers=hdrs, json={"chain_id": cid, "context_rounds": 12})
                self.assertEqual(r_set.status_code, 200, r_set.text)
                self.assertEqual(r_set.json()["context_rounds"], 12)

                r_arch = http.post("/_hub/admin/interop/session/archive", headers=hdrs, json={"chain_id": cid, "archived": True})
                self.assertEqual(r_arch.status_code, 200, r_arch.text)
                self.assertTrue(r_arch.json()["archived"])

                r_read = http.post("/_hub/admin/interop/session/read", headers=hdrs, json={"chain_id": cid})
                self.assertEqual(r_read.status_code, 200, r_read.text)

                r_canc = http.post("/_hub/admin/interop/session/cancel-queued", headers=hdrs, json={"chain_id": cid})
                self.assertEqual(r_canc.status_code, 200, r_canc.text)
        finally:
            controls.shutdown()
