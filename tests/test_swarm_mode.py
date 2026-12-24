"""Tests for Swarm Mode: priority queue, resource isolation, offline reclaim, reassignment, and summary."""

from __future__ import annotations

import asyncio
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import time
import unittest

from test_multi_agent_coordination import admin_request, stage_hub
from open_computeruse.coordination import CoordinationHub


class SwarmModeTests(unittest.TestCase):
    def test_concurrent_lock_contention_window_path_and_browser_tab(self) -> None:
        async def run():
            with TemporaryDirectory() as tmp:
                hub = CoordinationHub(db_path=Path(tmp) / "coordination.db")
                try:
                    hub.register_agent(action="register", session_key="s1", agent_id="agent-a", client_type="codex")
                    hub.register_agent(action="register", session_key="s2", agent_id="agent-b", client_type="claude")

                    # Window lock contention
                    r1 = await hub.acquire_lock_async(resource="window:1001", agent_id="agent-a", session_key="s1", ttl_s=30)
                    self.assertTrue(r1["acquired"])
                    r2 = await hub.acquire_lock_async(resource="window:1001", agent_id="agent-b", session_key="s2", ttl_s=30)
                    self.assertFalse(r2["acquired"])
                    self.assertEqual(r2["error_code"], "LOCK_HELD")
                    self.assertEqual(r2["holder_agent_id"], "agent-a")

                    # Browser tab lock contention
                    t1 = await hub.acquire_lock_async(resource="browser_tab:tab-42", agent_id="agent-a", session_key="s1", ttl_s=30)
                    self.assertTrue(t1["acquired"])
                    t2 = await hub.acquire_lock_async(resource="browser_tab:tab-42", agent_id="agent-b", session_key="s2", ttl_s=30)
                    self.assertFalse(t2["acquired"])
                    self.assertEqual(t2["error_code"], "LOCK_HELD")

                    # Queued wait succeeds after release
                    async def release_soon():
                        await asyncio.sleep(0.15)
                        hub.release_lock(resource="window:1001", agent_id="agent-a")

                    releaser = asyncio.create_task(release_soon())
                    queued = await hub.acquire_lock_async(
                        resource="window:1001", agent_id="agent-b", session_key="s2", ttl_s=30, wait_timeout_s=2.0,
                    )
                    await releaser
                    self.assertTrue(queued["acquired"])
                    self.assertEqual(queued["holder_agent_id"], "agent-b")
                finally:
                    hub.close()

        asyncio.run(run())

    def test_agent_offline_reclaims_all_locks_and_requeues_task(self) -> None:
        async def run():
            with TemporaryDirectory() as tmp:
                hub = CoordinationHub(db_path=Path(tmp) / "coordination.db")
                try:
                    hub.register_agent(action="register", session_key="sa", agent_id="agent-a", client_type="codex", ttl_s=10)
                    hub.register_agent(action="register", session_key="sb", agent_id="agent-b", client_type="claude", ttl_s=120)

                    # Force agent-a to be expired in DB right after acquiring locks and claiming task
                    created = hub.create_task(
                        title="Edit doc",
                        created_by="leader",
                        required_resources=["window:2002", "browser_tab:doc-1"],
                        max_retries=2,
                    )
                    task_id = created["task"]["task_id"]
                    claimed = await hub.claim_next_task_async(agent_id="agent-a", session_key="sa")
                    self.assertTrue(claimed["claimed"])
                    self.assertEqual(claimed["task"]["task_id"], task_id)
                    self.assertEqual(set(claimed["locks"]), {"window:2002", "browser_tab:doc-1"})

                    # Simulate agent-a going offline past its heartbeat TTL
                    with hub._lock:
                        hub._conn.execute("UPDATE agents SET expires_at = ? WHERE agent_id = 'agent-a'", (time.time() - 5,))
                        hub._conn.commit()

                    # agent-b claims next -> triggers cleanup, reclaims explicit locks, requeues task
                    reclaimed = await hub.claim_next_task_async(agent_id="agent-b", session_key="sb")
                    self.assertTrue(reclaimed["claimed"])
                    self.assertEqual(reclaimed["task"]["task_id"], task_id)
                    self.assertEqual(reclaimed["task"]["claimed_by"], "agent-b")
                    self.assertEqual(reclaimed["task"]["retry_count"], 1)
                    self.assertEqual(reclaimed["task"]["last_error"], "agent_offline")
                    self.assertEqual(set(reclaimed["locks"]), {"window:2002", "browser_tab:doc-1"})
                finally:
                    hub.close()

        asyncio.run(run())

    def test_task_failure_auto_retry_and_reassign_isolated_from_other_agents(self) -> None:
        async def run():
            with TemporaryDirectory() as tmp:
                hub = CoordinationHub(db_path=Path(tmp) / "coordination.db")
                try:
                    t_fail = hub.create_task(title="Flaky task", created_by="leader", assigned_to="agent-a", max_retries=2)["task"]
                    t_ok = hub.create_task(title="Independent task", created_by="leader", assigned_to="agent-c")["task"]

                    c_a = await hub.claim_task_async(task_id=t_fail["task_id"], agent_id="agent-a", session_key="sa")
                    c_c = await hub.claim_task_async(task_id=t_ok["task_id"], agent_id="agent-c", session_key="sc")
                    self.assertTrue(c_a["claimed"] and c_c["claimed"])

                    # Agent A fails with auto_retry -> back to pending with cleared assignee
                    failed = hub.complete_task(
                        task_id=t_fail["task_id"],
                        agent_id="agent-a",
                        status="failed",
                        summary="transient timeout",
                        auto_retry=True,
                    )
                    self.assertTrue(failed["requeued"])
                    self.assertEqual(failed["task"]["status"], "pending")
                    self.assertEqual(failed["task"]["retry_count"], 1)
                    self.assertIsNone(failed["task"]["assigned_to"])

                    # Agent C completes unaffected
                    done_c = hub.complete_task(
                        task_id=t_ok["task_id"],
                        agent_id="agent-c",
                        status="done",
                        summary="ok",
                        result={"value": 42},
                    )
                    self.assertEqual(done_c["task"]["status"], "done")

                    # Agent B claims the retried task, then test explicit reassign
                    c_b = await hub.claim_next_task_async(agent_id="agent-b", session_key="sb")
                    self.assertTrue(c_b["claimed"])
                    self.assertEqual(c_b["task"]["task_id"], t_fail["task_id"])
                    hub.complete_task(task_id=t_fail["task_id"], agent_id="agent-b", status="failed", summary="bad env")
                    reassigned = hub.reassign_task(
                        task_id=t_fail["task_id"], agent_id="leader", target_agent_id="agent-c", reason="manual handoff",
                    )
                    self.assertTrue(reassigned["ok"])
                    self.assertEqual(reassigned["task"]["status"], "pending")
                    self.assertEqual(reassigned["task"]["assigned_to"], "agent-c")
                    self.assertEqual(reassigned["task"]["retry_count"], 2)
                finally:
                    hub.close()

        asyncio.run(run())

    def test_split_priority_claim_next_and_summarize(self) -> None:
        async def run():
            with TemporaryDirectory() as tmp:
                hub = CoordinationHub(db_path=Path(tmp) / "coordination.db")
                try:
                    split = hub.split_tasks(
                        created_by="leader",
                        parent_title="Batch release",
                        subtasks=[
                            {"title": "Low", "priority": 1},
                            {"title": "High", "priority": 10},
                            {"title": "Medium", "priority": 5},
                        ],
                    )
                    self.assertTrue(split["ok"])
                    parent_id = split["parent_task"]["task_id"]
                    self.assertEqual(split["count"], 3)

                    order = []
                    for agent in ("a1", "a2", "a3"):
                        c = await hub.claim_next_task_async(agent_id=agent, session_key=agent, parent_task_id=parent_id)
                        self.assertTrue(c["claimed"])
                        task = c["task"]
                        order.append(task["title"])
                        hub.update_task(task_id=task["task_id"], agent_id=agent, status="in_progress", progress=50)
                        hub.complete_task(
                            task_id=task["task_id"],
                            agent_id=agent,
                            status="done",
                            summary=f"{task['title']} finished",
                            artifacts=["shared.log", f"{task['title']}.out"],
                            result={"title": task["title"]},
                        )
                    self.assertEqual(order, ["High", "Medium", "Low"])

                    summary = hub.summarize_tasks(parent_task_id=parent_id)
                    self.assertTrue(summary["ok"])
                    self.assertEqual(summary["total"], 3)
                    self.assertEqual(summary["counts"]["done"], 3)
                    self.assertEqual(summary["overall_progress"], 100)
                    self.assertTrue(summary["all_completed"])
                    self.assertEqual(len(summary["artifacts"]), 4)  # shared.log deduplicated
                    self.assertEqual(len(summary["results"]), 3)
                finally:
                    hub.close()

        asyncio.run(run())

    def test_swarm_pause_resume_and_admin_endpoints_with_audit(self) -> None:
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with stage_hub(Path(tmp), listener, hub_local_token="swarm-admin-token") as (state, controls, _obs, port):
                controls.hub.register_agent(action="register", session_key="s1", agent_id="worker-1", client_type="codex")
                task = controls.hub.create_task(title="Paused task", created_by="leader")["task"]

                status, pause_resp = admin_request(port, "POST", "/_hub/admin/swarm/pause", "swarm-admin-token")
                self.assertEqual(status, 200)
                self.assertTrue(pause_resp["swarm_paused"])
                self.assertTrue(pause_resp["coordination"]["swarm_paused"])

                # Claiming while paused must fail with SWARM_PAUSED
                blocked = asyncio.run(controls.hub.claim_task_async(task_id=task["task_id"], agent_id="worker-1", session_key="s1"))
                self.assertFalse(blocked["ok"])
                self.assertEqual(blocked["error_code"], "SWARM_PAUSED")

                # Dispatching while paused must fail with SWARM_PAUSED
                spawn_blocked = controls.dispatcher.spawn(adapter="codex", prompt="hello", caller_agent_id="leader")
                self.assertFalse(spawn_blocked["ok"])
                self.assertEqual(spawn_blocked["error_code"], "SWARM_PAUSED")

                status, status_resp = admin_request(port, "GET", "/_hub/admin/status", "swarm-admin-token")
                self.assertEqual(status, 200)
                coord = status_resp["coordination"]
                self.assertTrue(coord["swarm_paused"])
                self.assertIn("task_counts", coord)
                self.assertIn("overall_progress", coord)
                self.assertEqual(coord["online_agents"][0]["state"], "paused")

                status, resume_resp = admin_request(port, "POST", "/_hub/admin/swarm/resume", "swarm-admin-token")
                self.assertEqual(status, 200)
                self.assertFalse(resume_resp["swarm_paused"])

                claimed = asyncio.run(controls.hub.claim_task_async(task_id=task["task_id"], agent_id="worker-1", session_key="s1"))
                self.assertTrue(claimed["claimed"])

                audit_text = (Path(tmp) / "audit.jsonl").read_text(encoding="utf-8")
                self.assertIn("hub_swarm_pause", audit_text)
                self.assertIn("hub_swarm_resume", audit_text)


if __name__ == "__main__":
    unittest.main()
