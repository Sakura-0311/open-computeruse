"""Unit tests for the strictly serial, Swarm-integrated Gemini subagent manager."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest

from open_computeruse.coordination import CoordinationHub, parse_lock_resource
from open_computeruse.full_access_files import FullAccessFiles
from open_computeruse.gemini_subagent import (
    GLOBAL_LOCK_RESOURCE,
    GeminiSubagentManager,
    MAX_CONCURRENCY_PER_ACCOUNT,
    MAX_GLOBAL_CONCURRENCY,
)


class _FakeState:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.audits: list[tuple[str, str, str, str]] = []

    def audit(self, action: str, risk: str, outcome: str, duration_ms: int, detail: str = "", **kwargs) -> None:
        self.audits.append((action, risk, outcome, detail))


class _FakeControls:
    def __init__(self, full_access: bool = False, full_files: FullAccessFiles | None = None) -> None:
        self.full_access = object() if full_access else None
        self.full_files = full_files


class GeminiSubagentTests(unittest.TestCase):
    def test_lock_resource_parses_global_and_gemini_account(self):
        gc, gk, gkey = parse_lock_resource("gemini_subagent_global")
        self.assertEqual((gc, gk, gkey), ("gemini_subagent_global", "gemini_subagent_global", "gemini_subagent_global"))
        canonical, kind, key = parse_lock_resource("gemini_account:Main_User@Example.COM")
        self.assertEqual(canonical, "gemini_account:main_user@example.com")
        self.assertEqual(kind, "gemini_account")
        self.assertEqual(key, "gemini_account:main_user@example.com")
        with self.assertRaises(ValueError):
            parse_lock_resource("gemini_account:   ")
        with self.assertRaises(ValueError):
            parse_lock_resource("gemini_account:bad name")

    def test_serial_queue_no_overlap_and_min_interval(self):
        self.assertEqual(MAX_GLOBAL_CONCURRENCY, 1)
        self.assertEqual(MAX_CONCURRENCY_PER_ACCOUNT, 1)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = _FakeState(root)
            hub = CoordinationHub(db_path=root / "coord.db")
            controls = _FakeControls(full_access=False)

            active_lock = threading.Lock()
            active = 0
            max_active = 0
            order: list[str] = []
            first_started = threading.Event()
            lock_blocked_other = {}

            def executor(run):
                nonlocal active, max_active
                with active_lock:
                    active += 1
                    max_active = max(max_active, active)
                    order.append(run.prompt)
                if run.prompt == "task-1":
                    first_started.set()
                    comp = hub.try_acquire_lock(
                        resource=GLOBAL_LOCK_RESOURCE,
                        agent_id="other-agent",
                        session_key="other-sess",
                        ttl_s=30,
                    )
                    lock_blocked_other["ok"] = comp["ok"]
                    lock_blocked_other["error_code"] = comp.get("error_code")
                time.sleep(0.08)
                with active_lock:
                    active -= 1
                return {"output": f"done:{run.prompt}"}

            mgr = GeminiSubagentManager(
                controls=controls,
                state=state,
                hub=hub,
                _test_min_interval_s=0.12,
                executor=executor,
            )
            try:
                r1 = mgr.enqueue(prompt="task-1", account_id="acct1")
                r2 = mgr.enqueue(prompt="task-2", account_id="acct1")
                r3 = mgr.enqueue(prompt="task-3", account_id="acct1")
                self.assertTrue(r1["ok"] and r2["ok"] and r3["ok"])

                self.assertTrue(first_started.wait(timeout=5.0))
                for rid in (r1["run"]["run_id"], r2["run"]["run_id"], r3["run"]["run_id"]):
                    w = mgr.wait(rid, timeout_s=10.0)
                    self.assertTrue(w["ok"], f"run {rid} timed out")
                    self.assertEqual(w["run"]["status"], "done")

                self.assertEqual(max_active, 1, "Concurrency exceeded 1!")
                self.assertEqual(order, ["task-1", "task-2", "task-3"])
                self.assertFalse(lock_blocked_other.get("ok"), "Competing agent acquired locked gemini_account!")
                self.assertEqual(lock_blocked_other.get("error_code"), "LOCK_HELD")

                log_path = root / "gemini-subagent-runs.jsonl"
                rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertEqual(len(rows), 3)
                for i in range(2):
                    gap = rows[i + 1]["started_at"] - rows[i]["finished_at"]
                    self.assertGreaterEqual(gap, 0.10, f"Interval too short: {gap:.4f}s")
            finally:
                mgr.shutdown()
                hub.close()

    def test_full_access_file_edit_data_roots_and_rollback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_root = root / "data"
            data_root.mkdir()
            outside = root / "outside.txt"
            outside.write_text("do-not-touch", encoding="utf-8")

            existing = data_root / "notes.txt"
            existing.write_text("original content", encoding="utf-8")
            created = data_root / "new_file.txt"

            state = _FakeState(root / "state")
            hub = CoordinationHub(db_path=root / "coord.db")

            # Safe mode rejects file edits up front.
            safe_mgr = GeminiSubagentManager(
                controls=_FakeControls(full_access=False),
                state=state,
                hub=hub,
                _test_min_interval_s=0.0,
                executor=lambda run: {"output": "ok"},
            )
            try:
                safe_res = safe_mgr.enqueue(
                    prompt="edit",
                    file_edits=[{"path": str(existing), "text": "hacked"}],
                )
                self.assertFalse(safe_res["ok"])
                self.assertEqual(safe_res["error_code"], "FULL_ACCESS_REQUIRED")
                self.assertEqual(existing.read_text(encoding="utf-8"), "original content")
            finally:
                safe_mgr.shutdown()

            # Full Access enforces data_roots strictly and supports one-click rollback.
            ff = FullAccessFiles([str(data_root)], protected=(state.folder,))
            full_mgr = GeminiSubagentManager(
                controls=_FakeControls(full_access=True, full_files=ff),
                state=state,
                hub=hub,
                _test_min_interval_s=0.0,
                executor=lambda run: {"output": "edited"},
            )
            try:
                bad = full_mgr.enqueue(
                    prompt="escape",
                    file_edits=[{"path": str(outside), "text": "nope"}],
                )
                bw = full_mgr.wait(bad["run"]["run_id"], timeout_s=5.0)
                self.assertEqual(bw["run"]["status"], "failed")
                self.assertIn("FILE_PATH_DENIED", bw["run"]["error"])
                self.assertEqual(outside.read_text(encoding="utf-8"), "do-not-touch")

                ok = full_mgr.enqueue(
                    prompt="update",
                    file_edits=[
                        {"path": str(existing), "text": "updated by subagent"},
                        {"path": str(created), "text": "hello new"},
                    ],
                )
                ow = full_mgr.wait(ok["run"]["run_id"], timeout_s=5.0)
                self.assertEqual(ow["run"]["status"], "done")
                self.assertTrue(ow["run"]["rollback_available"])
                self.assertEqual(existing.read_text(encoding="utf-8"), "updated by subagent")
                self.assertEqual(created.read_text(encoding="utf-8"), "hello new")
                self.assertTrue(any(a[0] == "gemini_subagent_file_edit" for a in state.audits))

                # Reject traversal/absolute IDs without opening snapshots.
                for invalid_id in ("../outside", "C:/outside", "gsub-abcdef01234"):
                    self.assertFalse(full_mgr.rollback(invalid_id)["ok"])
                # Refuse a forged snapshot entry outside the allowed root before
                # touching any legitimate target in the same snapshot.
                rb_path = full_mgr._rollback_dir / (ok["run"]["run_id"] + ".json")
                payload = json.loads(rb_path.read_text(encoding="utf-8"))
                forged = dict(payload["files"][0], path=str(outside))
                corrupted = dict(payload, files=[forged, *payload["files"]])
                rb_path.write_text(json.dumps(corrupted), encoding="utf-8")
                self.assertFalse(full_mgr.rollback(ok["run"]["run_id"])["ok"])
                self.assertEqual(outside.read_text(encoding="utf-8"), "do-not-touch")
                self.assertEqual(existing.read_text(encoding="utf-8"), "updated by subagent")
                self.assertTrue(created.exists())
                rb_path.write_text(json.dumps(payload), encoding="utf-8")
                self.assertFalse(full_mgr.rollback(ok["run"]["run_id"], owner="wrong")["ok"])
                self.assertFalse(full_mgr.get_run(ok["run"]["run_id"], owner="wrong")["ok"])
                rb = full_mgr.rollback(ok["run"]["run_id"])
                self.assertTrue(rb["ok"], rb)
                self.assertEqual(existing.read_text(encoding="utf-8"), "original content")
                self.assertFalse(created.exists())
                self.assertTrue(any(a[0] == "gemini_subagent_rollback" for a in state.audits))
                # Duplicate targets fail before any write; a generated edit cannot
                # ride on the original prompt approval.
                dup = full_mgr.enqueue(prompt="duplicate", file_edits=[
                    {"path": str(existing), "text": "first"},
                    {"path": str(existing), "text": "second"}])
                self.assertEqual(full_mgr.wait(dup["run"]["run_id"])["run"]["status"], "failed")
                self.assertEqual(existing.read_text(encoding="utf-8"), "original content")
                full_mgr._executor = lambda run: {"output": "candidate", "file_edits": [
                    {"path": str(existing), "text": "generated"}]}
                seen = []
                from open_computeruse.input_devices import ActionRejected
                def reject(params):
                    seen.append(params)
                    raise ActionRejected("denied", code="approval_unavailable")
                new = full_mgr.enqueue(prompt="candidate", owner="a", approve_request=seen.append,
                                       approve_edits=reject, backend="api", model="gemini-test")
                completed = full_mgr.wait(new["run"]["run_id"])["run"]
                self.assertEqual(completed["status"], "failed")
                self.assertEqual(existing.read_text(encoding="utf-8"), "original content")
                self.assertEqual(seen[0]["model"], "gemini-test")
                self.assertEqual(seen[1]["file_edits"], [{"path": str(existing), "text": "generated"}])
                self.assertFalse(full_mgr.get_run(new["run"]["run_id"], owner="b")["ok"])
                self.assertEqual(full_mgr.status(owner="b")["runs"], [])
                accepted = full_mgr.enqueue(prompt="candidate", owner="a", approve_request=seen.append,
                                            approve_edits=seen.append, backend="api", model="gemini-test")
                self.assertEqual(full_mgr.wait(accepted["run"]["run_id"])["run"]["status"], "done")
                self.assertEqual(existing.read_text(encoding="utf-8"), "generated")
                self.assertTrue(full_mgr.rollback(accepted["run"]["run_id"], owner="a")["ok"])
                # Caller revoked after approval cannot manually restore a file.
                full_mgr._executor = lambda run: {"output": "ok"}
                revoked = full_mgr.enqueue(prompt="one", owner="a", file_edits=[
                    {"path": str(existing), "text": "revocation-check"}])
                self.assertEqual(full_mgr.wait(revoked["run"]["run_id"])["run"]["status"], "done")
                def revoked_checker():
                    raise ActionRejected("revoked", code="approval_unavailable")
                self.assertFalse(full_mgr.rollback(revoked["run"]["run_id"], owner="a",
                                                  verify_owner=revoked_checker)["ok"])
                self.assertEqual(existing.read_text(encoding="utf-8"), "revocation-check")
                self.assertTrue(full_mgr.rollback(revoked["run"]["run_id"], owner="a")["ok"])
                # Change data after the journal check but before FullAccessFiles
                # takes its own lstat. A fresh lstat must not bless the new bytes.
                original_run = ff.run
                def swap_before_write(operation, path, *args, **kwargs):
                    existing.write_text("concurrent user change", encoding="utf-8")
                    return original_run(operation, path, *args, **kwargs)
                from unittest.mock import patch
                full_mgr._executor = lambda run: {"output": "ok"}
                with patch.object(ff, "run", side_effect=swap_before_write):
                    changed = full_mgr.enqueue(prompt="race", file_edits=[
                        {"path": str(existing), "text": "must not overwrite"}])
                    self.assertEqual(full_mgr.wait(changed["run"]["run_id"])["run"]["status"], "failed")
                self.assertEqual(existing.read_text(encoding="utf-8"), "concurrent user change")
                existing.write_text("original content", encoding="utf-8")
                def fake_provider_failure(run):
                    raise RuntimeError("password=FixturePass12345")
                full_mgr._executor = fake_provider_failure
                err = full_mgr.enqueue(prompt="failure")
                failed = full_mgr.wait(err["run"]["run_id"])["run"]
                self.assertEqual(failed["status"], "failed")
                self.assertNotIn("FixturePass12345", failed["error"])
                self.assertNotIn("FixturePass12345", full_mgr._runs_log_path.read_text(encoding="utf-8"))
                # Inject a second-file I/O failure after the first write. The
                # journal is already durable and the first write is compensated.
                full_mgr._executor = lambda run: {"output": "candidate"}
                from unittest.mock import patch
                original_run = ff.run
                def fail_second(operation, path, *args, **kwargs):
                    if Path(path) == created:
                        raise OSError("fixture second write failed")
                    return original_run(operation, path, *args, **kwargs)
                with patch.object(ff, "run", side_effect=fail_second):
                    partial = full_mgr.enqueue(prompt="two edits", file_edits=[
                        {"path": str(existing), "text": "modified"},
                        {"path": str(created), "text": "new"}])
                    result = full_mgr.wait(partial["run"]["run_id"])["run"]
                self.assertEqual(result["status"], "failed")
                self.assertEqual(existing.read_text(encoding="utf-8"), "original content")
                self.assertFalse(created.exists())
                self.assertTrue((full_mgr._rollback_dir / (partial["run"]["run_id"] + ".json")).is_file())
            finally:
                full_mgr.shutdown()
                hub.close()

    def test_emergency_stop_halts_queue_and_releases_lock(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = _FakeState(root)
            hub = CoordinationHub(db_path=root / "coord.db")
            started = threading.Event()
            release = threading.Event()

            def executor(run):
                started.set()
                release.wait(timeout=3.0)
                return {"output": "ok"}

            mgr = GeminiSubagentManager(
                controls=_FakeControls(full_access=False),
                state=state,
                hub=hub,
                _test_min_interval_s=0.0,
                executor=executor,
            )
            try:
                r1 = mgr.enqueue(prompt="first", account_id="acct-stop")
                r2 = mgr.enqueue(prompt="second", account_id="acct-stop")
                self.assertTrue(started.wait(timeout=5.0))

                cancelled = mgr.emergency_stop()
                self.assertGreaterEqual(cancelled, 1)
                release.set()

                w2 = mgr.wait(r2["run"]["run_id"], timeout_s=5.0)
                self.assertEqual(w2["run"]["status"], "cancelled")
                w1 = mgr.wait(r1["run"]["run_id"], timeout_s=5.0)
                self.assertIn(w1["run"]["status"], {"cancelled", "halted", "done"})

                refused = mgr.enqueue(prompt="after-stop", account_id="acct-stop")
                self.assertFalse(refused["ok"])
                self.assertEqual(refused["error_code"], "EMERGENCY_STOP")

                lk = hub.lock_status(resource=GLOBAL_LOCK_RESOURCE)
                self.assertFalse(lk.get("held"), f"Expected global lock released after emergency stop: {lk}")
            finally:
                mgr.shutdown()
                hub.close()

    def test_dual_account_tasks_strictly_serial_zero_overlap(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = _FakeState(root)
            hub = CoordinationHub(db_path=root / "coord.db")
            active_lock = threading.Lock()
            active = 0
            max_active = 0
            seen: list[tuple[str, str]] = []
            blocked_check: dict[str, object] = {}

            def executor(run):
                nonlocal active, max_active
                with active_lock:
                    active += 1
                    max_active = max(max_active, active)
                    seen.append((run.account_id, run.prompt))
                if run.prompt == "A1":
                    comp = hub.try_acquire_lock(
                        resource=GLOBAL_LOCK_RESOURCE,
                        agent_id="fixture-competing-beta",
                        session_key="competing-beta",
                        ttl_s=30,
                    )
                    blocked_check["ok"] = comp["ok"]
                    blocked_check["error_code"] = comp.get("error_code")
                time.sleep(0.06)
                with active_lock:
                    active -= 1
                return {"output": f"ok:{run.prompt}"}

            mgr = GeminiSubagentManager(
                controls=_FakeControls(full_access=False),
                state=state,
                hub=hub,
                _test_min_interval_s=0.10,
                executor=executor,
            )
            try:
                r1 = mgr.enqueue(prompt="A1", account_id="acct-alpha")
                r2 = mgr.enqueue(prompt="B1", account_id="acct-beta")
                r3 = mgr.enqueue(prompt="A2", account_id="acct-alpha")
                r4 = mgr.enqueue(prompt="B2", account_id="acct-beta")
                for r in (r1, r2, r3, r4):
                    self.assertTrue(r["ok"])
                    w = mgr.wait(r["run"]["run_id"], timeout_s=10.0)
                    self.assertTrue(w["ok"])
                    self.assertEqual(w["run"]["status"], "done")

                self.assertEqual(max_active, 1, "Dual-account tasks overlapped!")
                self.assertEqual(seen, [("acct-alpha", "A1"), ("acct-beta", "B1"), ("acct-alpha", "A2"), ("acct-beta", "B2")])
                self.assertFalse(blocked_check.get("ok"), "acct-beta must be blocked by global lock while acct-alpha runs!")
                self.assertEqual(blocked_check.get("error_code"), "LOCK_HELD")

                log_path = root / "gemini-subagent-runs.jsonl"
                rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertEqual(len(rows), 4)
                for i in range(3):
                    gap = rows[i + 1]["started_at"] - rows[i]["finished_at"]
                    self.assertGreaterEqual(gap, 0.08, f"Dual-account overlap/short gap between run {i} and {i+1}: {gap:.4f}s")
            finally:
                mgr.shutdown()
                hub.close()

    def test_new_manager_can_use_same_account_without_inheriting_old_agent(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = _FakeState(root)
            hub = CoordinationHub(db_path=root / "coord.db")
            workers = []
            try:
                for _ in range(2):
                    mgr = GeminiSubagentManager(
                        controls=_FakeControls(full_access=False), state=state, hub=hub,
                        _test_min_interval_s=0.10,
                        executor=lambda run: {"output": "fake"},
                    )
                    try:
                        queued = mgr.enqueue(prompt="test", account_id="same-fake")
                        self.assertTrue(queued["ok"])
                        done = mgr.wait(queued["run"]["run_id"], timeout_s=5.0)
                        self.assertEqual(done["run"]["status"], "done")
                        workers.append(mgr._accounts["same-fake"].agent_id)
                    finally:
                        mgr.shutdown()
                self.assertNotEqual(workers[0], workers[1])
            finally:
                hub.close()

    def test_rate_limit_and_challenge_halts_entire_queue(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = _FakeState(root)
            hub = CoordinationHub(db_path=root / "coord.db")
            calls: list[str] = []

            def executor(run):
                calls.append(run.prompt)
                if run.prompt == "hit-429":
                    raise RuntimeError("HTTP 429 RESOURCE_EXHAUSTED: quota exceeded")
                if run.prompt == "hit-captcha":
                    raise RuntimeError("Security check: please verify you are human (CAPTCHA)")
                return {"output": f"ok:{run.prompt}"}

            mgr = GeminiSubagentManager(
                controls=_FakeControls(full_access=False),
                state=state,
                hub=hub,
                _test_min_interval_s=0.0,
                executor=executor,
            )
            try:
                r1 = mgr.enqueue(prompt="hit-429", account_id="acct-rl")
                r2 = mgr.enqueue(prompt="should-not-run-1", account_id="acct-rl")
                w1 = mgr.wait(r1["run"]["run_id"], timeout_s=5.0)
                w2 = mgr.wait(r2["run"]["run_id"], timeout_s=5.0)
                self.assertEqual(w1["run"]["status"], "failed")
                self.assertEqual(w2["run"]["status"], "halted")
                self.assertEqual(calls, ["hit-429"], "No retry and no subsequent queued task allowed!")

                blocked = mgr.enqueue(prompt="blocked-while-halted", account_id="acct-rl")
                self.assertFalse(blocked["ok"])
                self.assertEqual(blocked["error_code"], "QUEUE_HALTED")

                # Explicit manual resume clears halt.
                res = mgr.resume("acct-rl")
                self.assertTrue(res["ok"])
                r3 = mgr.enqueue(prompt="hit-captcha", account_id="acct-rl")
                r4 = mgr.enqueue(prompt="should-not-run-2", account_id="acct-rl")
                w3 = mgr.wait(r3["run"]["run_id"], timeout_s=5.0)
                w4 = mgr.wait(r4["run"]["run_id"], timeout_s=5.0)
                self.assertEqual(w3["run"]["status"], "failed")
                self.assertEqual(w4["run"]["status"], "halted")
                self.assertEqual(calls, ["hit-429", "hit-captcha"])
            finally:
                mgr.shutdown()
                hub.close()


if __name__ == "__main__":
    unittest.main()
