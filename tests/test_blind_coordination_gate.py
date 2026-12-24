"""Double-blind coordination ownership/cleanup negative regressions. Synthetic SQLite only."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import AsyncMock, Mock
import asyncio, time
from open_computeruse.coordination import CoordinationHub

class BlindCoordinationGateTests(TestCase):
    def test_owner_survives_expiry_and_unregister(self):
        with TemporaryDirectory() as tmp:
            hub=CoordinationHub(Path(tmp)/"coord.db")
            try:
                a="oauth-family:verified-a"
                b="oauth-family:verified-b"
                hub.register_agent(action="register",session_key=a,agent_id="a")
                hub.register_agent(action="register",session_key=b,agent_id="b")
                hub.send_mail(from_agent="b",to_agent="a",subject="s",body="private")
                hub.register_agent(action="unregister",session_key=a,agent_id="a")
                for action in ("register","heartbeat","unregister"):
                    with self.assertRaises(ValueError):
                        hub.register_agent(action=action,session_key=b,agent_id="a")
                hub.register_agent(action="register",session_key=a,agent_id="a")
                hub._conn.execute("UPDATE agents SET expires_at=? WHERE agent_id='a'", (time.time()-1,))
                hub._conn.commit()
                with self.assertRaises(ValueError):
                    hub.register_agent(action="register",session_key=b,agent_id="a")
                hub.register_agent(action="register",session_key=a,agent_id="a")
                self.assertEqual(hub.list_inbox(agent_id="a")[0]["body"],"private")
            finally:
                hub.close()

    def test_task_participant_and_cleanup_fail_closed(self):
        with TemporaryDirectory() as tmp:
            hub=CoordinationHub(Path(tmp)/"coord.db")
            try:
                a="client:owner:g1"; b="client:other:g1"
                hub.register_agent(action="register",session_key=a,agent_id="a")
                hub.register_agent(action="register",session_key=b,agent_id="b")
                tid=hub.create_task(title="private",created_by="a",assigned_to="a")["task"]["task_id"]
                self.assertFalse(hub.get_task(task_id=tid,viewer="b")["ok"])
                with self.assertRaises(ValueError):
                    hub.update_task(task_id=tid,agent_id="b",status="done")
                with self.assertRaises(ValueError):
                    hub.reassign_task(task_id=tid,agent_id="b",target_agent_id="b")
                self.assertFalse(asyncio.run(hub.claim_task_async(task_id=tid,agent_id="b",session_key=b))["claimed"])
                hub.worktree_manager.cleanup_worktree_async=AsyncMock()
                self.assertEqual(hub.plan_worktree_cleanup(task_id=tid,agent_id="b",session_key=b)["error_code"],"TASK_NOT_OWNED")
                self.assertEqual(hub.plan_worktree_cleanup(task_id=tid,agent_id="a",session_key=a)["error_code"],"TASK_NOT_TERMINAL")
                hub.update_task(task_id=tid,agent_id="a",status="done")
                # The plan is not authorization: a forged approval_plan is denied.
                result=asyncio.run(hub.cleanup_task_worktree_async(task_id=tid,agent_id="a",session_key=a,
                    approval_plan={"needed":True},verify=Mock(),force=True))
                self.assertFalse(result["cleaned"])
                hub.worktree_manager.cleanup_worktree_async.assert_not_called()
            finally:
                hub.close()

    def test_reassign_does_not_release_claimants_unrelated_locks(self):
        with TemporaryDirectory() as tmp:
            hub=CoordinationHub(Path(tmp)/"coord.db")
            try:
                a="client:owner:g1"; b="client:worker:g1"
                hub.register_agent(action="register",session_key=a,agent_id="creator")
                hub.register_agent(action="register",session_key=b,agent_id="worker")
                task=hub.create_task(title="task",created_by="creator",assigned_to="worker")["task"]["task_id"]
                self.assertTrue(asyncio.run(hub.claim_task_async(task_id=task,agent_id="worker",session_key=b))["claimed"])
                self.assertTrue(hub.try_acquire_lock(resource="clipboard",agent_id="worker",session_key=b)["acquired"])
                result=hub.reassign_task(task_id=task,agent_id="creator",target_agent_id="creator")
                self.assertTrue(result["ok"])
                self.assertEqual(result["released_locks"],0)
                self.assertFalse(hub.try_acquire_lock(resource="clipboard",agent_id="creator",session_key=a)["acquired"])
            finally:
                hub.close()

    def test_legacy_pseudonyms_no_longer_expose_transport_capabilities(self):
        import json
        from hashlib import sha256
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"coord.db"
            raw="1"*32
            old="anon:mcp:"+raw
            hub=CoordinationHub(path)
            tid=hub.create_task(title="fixture",created_by=old)["task"]["task_id"]
            hub.try_acquire_lock(resource="foreground_input",agent_id=old,session_key="mcp:"+raw)
            hub.close()
            hub=CoordinationHub(path)
            try:
                self.assertEqual(hub.get_task(task_id=tid)["task"]["created_by"],"anon:mcp:"+sha256(raw.encode()).hexdigest())
                self.assertNotIn(raw,json.dumps(hub.lock_status()))
            finally:
                hub.close()

    def test_revoked_async_wait_does_not_acquire_lock(self):
        with TemporaryDirectory() as tmp:
            hub=CoordinationHub(Path(tmp)/"coord.db")
            async def race():
                revoked=False
                def verify():
                    if revoked:
                        raise ValueError("revoked")
                hub.try_acquire_lock(resource="foreground_input",agent_id="a",session_key="fixture-a")
                waiter=asyncio.create_task(hub.acquire_lock_async(resource="foreground_input",agent_id="b",
                    session_key="fixture-b",wait_timeout_s=2,verify=verify))
                await asyncio.sleep(.05)
                revoked=True
                hub.release_lock(resource="foreground_input",agent_id="a")
                with self.assertRaisesRegex(ValueError,"revoked"):
                    await waiter
                self.assertTrue(hub.try_acquire_lock(resource="foreground_input",agent_id="a",session_key="fixture-a")["ok"])
            try:
                asyncio.run(race())
            finally:
                hub.close()

    def test_creator_cannot_cleanup_another_owners_worktree(self):
        with TemporaryDirectory() as tmp:
            hub=CoordinationHub(Path(tmp)/"coord.db")
            try:
                a="client:creator:g1"; b="client:worker:g1"
                hub.register_agent(action="register",session_key=a,agent_id="creator")
                hub.register_agent(action="register",session_key=b,agent_id="worker")
                tid=hub.create_task(title="fixture",created_by="creator",assigned_to="worker")["task"]["task_id"]
                repo=str(Path(tmp)/"repo")
                wt=str(Path(tmp)/"worktree")
                branch="agent/"+tid
                hub._conn.execute("UPDATE tasks SET repo_path=?,worktree_path=?,branch_name=?,status='done',claimed_by='worker' WHERE id=?",
                                  (repo,wt,branch,tid))
                hub._conn.execute("INSERT INTO task_worktrees(task_id,repo_path,worktree_path,branch_name,owner_agent_id,status,created_at) VALUES(?,?,?,?,?,'active',?)",
                    (tid,repo,wt,branch,"worker",time.time()))
                hub._conn.commit()
                self.assertEqual(hub.plan_worktree_cleanup(task_id=tid,agent_id="creator",session_key=a)["error_code"],"TASK_NOT_OWNED")
                valid=hub.plan_worktree_cleanup(task_id=tid,agent_id="worker",session_key=b)
                self.assertTrue(valid["needed"])
                hub.worktree_manager.cleanup_worktree_async=AsyncMock(return_value={"ok":True,"cleaned":True})
                result=asyncio.run(hub.cleanup_task_worktree_async(task_id=tid,agent_id="worker",session_key=b,
                    approval_plan=valid,verify=Mock(),force=False))
                self.assertTrue(result["cleaned"])
                hub.worktree_manager.cleanup_worktree_async.assert_awaited_once()
            finally:
                hub.close()
