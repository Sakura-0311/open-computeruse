"""Regression tests for maintenance, async admin offloading, DB pruning, audit rotation, and visual states."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from starlette.testclient import TestClient

from open_computeruse.coordination import (
    CoordinationHub,
    MAX_STORED_DISPATCH_RUNS,
    MAX_STORED_TERMINAL_TASKS,
)
from open_computeruse.core import Controls
from open_computeruse.interop import (
    AgentInteropBus,
    MAX_STORED_INTEROP_CHAINS,
    STATUS_IN_PROGRESS,
)
from open_computeruse.server import create_app
from open_computeruse.state import LocalState, _AUDIT_FILE_BYTES, _EVENT_FILE_BYTES


class MaintenanceRegressionTests(unittest.TestCase):
    def test_in_progress_visual_state_is_distinct_from_delivered_flash(self):
        with tempfile.TemporaryDirectory(prefix="ocu-inprog-") as tmp:
            bus = AgentInteropBus(Path(tmp) / "interop.db")
            try:
                fp_a = "fp_" + "a" * 16
                fp_b = "fp_" + "b" * 16
                bus.touch_node(fp_a, display_name="A", client_type="codex")
                bus.touch_node(fp_b, display_name="B", client_type="claude")
                bus.set_matrix_entry(fp_a, fp_b, "message", risk_acknowledged=True)
                m = bus.send_message(fp_a, fp_b, "work item")
                bus.list_peers(fp_b, include_inbox=True)
                sig_del = next(s for s in bus.admin_snapshot()["visual_signals"] if s.get("id") == m["message_id"])
                self.assertEqual(sig_del["viz_state"], "delivered_flash")
                bus.mark_in_progress(fp_b, m["message_id"])
                sig_ip = next(s for s in bus.admin_snapshot()["visual_signals"] if s.get("id") == m["message_id"])
                self.assertEqual(sig_ip["delivery_status"], STATUS_IN_PROGRESS)
                self.assertEqual(sig_ip["viz_state"], "in_progress")
            finally:
                bus.close()

    def test_interop_chains_pruned_without_removing_active_chains(self):
        with tempfile.TemporaryDirectory(prefix="ocu-chains-") as tmp:
            bus = AgentInteropBus(Path(tmp) / "interop.db")
            try:
                with bus._tx():
                    now = time.time()
                    for i in range(MAX_STORED_INTEROP_CHAINS + 60):
                        bus._conn.execute(
                            "INSERT INTO interop_chains (chain_id, root_message_id, paused, broken_by_emergency, created_at, updated_at) VALUES (?, NULL, 0, 0, ?, ?)",
                            (f"ch_{i:04d}", now - 1000 + i, now - 1000 + i),
                        )
                    # Keep the oldest chain referenced by a message
                    bus._conn.execute(
                        """
                        INSERT INTO interop_messages (
                            id, chain_id, parent_message_id, depth, chain_path_json, from_fp, from_label,
                            sender_kind, to_fp, to_label, kind, text, attachments_json, task_spec_json,
                            delivery_status, delivery_mode, chain_broken, created_at
                        ) VALUES ('m_keep', 'ch_0000', NULL, 1, '[]', 'fp_a', 'A', 'agent', 'fp_b', 'B',
                                  'message', 'keep', '[]', '{}', 'queued', 'pull', 0, ?)
                        """,
                        (now,),
                    )
                    bus._prune_messages_locked()
                    bus._checkpoint_wal_locked(force=True)
                    count = bus._conn.execute("SELECT COUNT(*) FROM interop_chains").fetchone()[0]
                    keep = bus._conn.execute("SELECT 1 FROM interop_chains WHERE chain_id='ch_0000'").fetchone()
                self.assertLessEqual(count, MAX_STORED_INTEROP_CHAINS + 1)
                self.assertIsNotNone(keep)
            finally:
                bus.close()

    def test_coordination_prunes_terminal_tasks_and_dispatch_runs(self):
        with tempfile.TemporaryDirectory(prefix="ocu-coord-prune-") as tmp:
            hub = CoordinationHub(Path(tmp) / "coord.db")
            try:
                now = time.time()
                with hub._lock:
                    for i in range(MAX_STORED_TERMINAL_TASKS + 40):
                        hub._conn.execute(
                            """
                            INSERT INTO tasks (id, title, description, status, created_by, depends_on_json, created_at, updated_at, completed_at)
                            VALUES (?, 't', '', 'done', 'a', '[]', ?, ?, ?)
                            """,
                            (f"task_{i:04d}", now - 2000 + i, now - 2000 + i, now - 2000 + i),
                        )
                    hub._conn.execute(
                        """
                        INSERT INTO tasks (id, title, description, status, created_by, depends_on_json, created_at, updated_at)
                        VALUES ('task_active', 'active', '', 'in_progress', 'a', '[]', ?, ?)
                        """,
                        (now - 5000, now - 5000),
                    )
                    for i in range(MAX_STORED_DISPATCH_RUNS + 30):
                        hub._conn.execute(
                            """
                            INSERT INTO dispatch_runs (run_id, adapter, cwd, status, log_path, started_at, finished_at)
                            VALUES (?, 'codex', '.', 'done', 'x.log', ?, ?)
                            """,
                            (f"run_{i:04d}", now - 2000 + i, now - 2000 + i),
                        )
                    hub._conn.execute(
                        """
                        INSERT INTO dispatch_runs (run_id, adapter, cwd, status, log_path, started_at)
                        VALUES ('run_live', 'codex', '.', 'running', 'live.log', ?)
                        """,
                        (now - 5000,),
                    )
                    hub._conn.commit()
                    hub._prune_history_locked()
                    hub._conn.commit()
                    hub._checkpoint_wal_locked(force=True)
                    done_tasks = hub._conn.execute("SELECT COUNT(*) FROM tasks WHERE status='done'").fetchone()[0]
                    live_task = hub._conn.execute("SELECT 1 FROM tasks WHERE id='task_active'").fetchone()
                    done_runs = hub._conn.execute("SELECT COUNT(*) FROM dispatch_runs WHERE status!='running'").fetchone()[0]
                    live_run = hub._conn.execute("SELECT 1 FROM dispatch_runs WHERE run_id='run_live'").fetchone()
                self.assertEqual(done_tasks, MAX_STORED_TERMINAL_TASKS)
                self.assertIsNotNone(live_task)
                self.assertEqual(done_runs, MAX_STORED_DISPATCH_RUNS)
                self.assertIsNotNone(live_run)
            finally:
                hub.close()

    def test_audit_rotation_threshold_is_4mib_and_trace_stays_1mib(self):
        self.assertEqual(_EVENT_FILE_BYTES, 1024 * 1024)
        self.assertEqual(_AUDIT_FILE_BYTES, 4 * 1024 * 1024)
        with tempfile.TemporaryDirectory(prefix="ocu-audit-rot-") as tmp:
            state = LocalState(Path(tmp))
            # 1.5 MiB must NOT rotate audit.jsonl anymore.
            state.audit_path.write_bytes(b"x" * (1536 * 1024))
            state.audit("test_op", "L0", "success", 0)
            self.assertFalse(state.audit_path.with_suffix(".previous.jsonl").exists())
            # 4 MiB MUST rotate audit.jsonl.
            state.audit_path.write_bytes(b"y" * _AUDIT_FILE_BYTES)
            state.audit("test_op", "L0", "success", 0)
            self.assertTrue(state.audit_path.with_suffix(".previous.jsonl").exists())

    def test_admin_status_offloads_to_thread_and_shared_bearer_flag_in_full_access(self):
        from open_computeruse.full_access import FullAccess
        with tempfile.TemporaryDirectory(prefix="ocu-admin-async-") as tmp:
            root = Path(tmp)
            state = LocalState(root)
            state.initialize()
            fa = FullAccess("test-token-value-1234567890", "synthetic")
            controls = Controls(state, coordination_db_path=root / "coord.db", full_access=fa)
            controls.hotkey_registered = True
            try:
                app = create_app(
                    state,
                    controls,
                    port=48195,
                    hub_local_token="admin-tok-async",
                )
                # Confirm shared_bearer_single_client=True in full access legacy token mode
                # AND confirm X-OCU-Service header is emitted on both /_hub/admin/status and unauthenticated /mcp!
                with TestClient(app, base_url="http://127.0.0.1:48195", client=("127.0.0.1", 43210)) as http:
                    r_unauth_mcp = http.head("/mcp")
                    self.assertEqual(r_unauth_mcp.status_code, 401)
                    self.assertEqual(r_unauth_mcp.headers.get("x-ocu-service"), "open-computeruse")
                    self.assertIn("resource_metadata=", r_unauth_mcp.headers.get("www-authenticate", ""))

                    r_unauth_adm = http.get("/_hub/admin/status")
                    self.assertEqual(r_unauth_adm.status_code, 401)
                    self.assertEqual(r_unauth_adm.headers.get("x-ocu-service"), "open-computeruse")

                    r_status = http.get("/_hub/admin/status", headers={"Authorization": "Bearer admin-tok-async"})
                    self.assertEqual(r_status.status_code, 200)
                    self.assertEqual(r_status.headers.get("x-ocu-service"), "open-computeruse")
                    self.assertTrue(r_status.json()["interop"]["shared_bearer_single_client"])

                # Confirm admin_status_handler executes on a worker thread, not the event loop thread.
                loop_tid = []
                handler_tid = []
                orig_handler = app.admin_status_handler

                def spy_handler():
                    handler_tid.append(threading.get_ident())
                    return orig_handler()

                app.admin_status_handler = spy_handler

                async def run_check():
                    loop_tid.append(threading.get_ident())
                    sent = []

                    async def recv():
                        return {"type": "http.request", "body": b"", "more_body": False}

                    async def snd(msg):
                        sent.append(msg)

                    scope = {
                        "type": "http",
                        "asgi": {"version": "3.0"},
                        "http_version": "1.1",
                        "method": "GET",
                        "scheme": "http",
                        "path": "/_hub/admin/status",
                        "raw_path": b"/_hub/admin/status",
                        "query_string": b"",
                        "headers": [
                            (b"host", b"127.0.0.1:48195"),
                            (b"authorization", b"Bearer admin-tok-async"),
                        ],
                        "client": ("127.0.0.1", 43210),
                    }
                    await app(scope, recv, snd)
                    return sent[0]["status"]

                status = asyncio.run(run_check())
                self.assertEqual(status, 200)
                self.assertNotEqual(loop_tid[0], handler_tid[0])
            finally:
                controls.shutdown()
