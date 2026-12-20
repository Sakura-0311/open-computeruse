"""Strictly serial built-in Gemini subagent queue integrated with CoordinationHub.

Hard safety invariants:
- Per-account concurrency is hardcoded to ``MAX_CONCURRENCY_PER_ACCOUNT = 1`` with
  NO parameter or configuration option to raise it.
- Every task holds a global Swarm exclusive lock ``gemini_account:<account_id>``
  so no path in the process (or across processes sharing the same coordination
  DB) can execute two tasks for the same Gemini account concurrently.
- A configurable minimum gap (``min_interval_s``) is enforced between the end of
  one task and the start of the next on the same account.
- Official interfaces only (Gemini Developer API via ``GEMINI_API_KEY`` or the
  user's installed official ``gemini`` CLI session). No simulated login, cookie
  injection, CAPTCHA bypass, or automatic account rotation.
- On HTTP 429, quota/rate-limit errors, or verification challenges (CAPTCHA,
  security check, etc.), the entire account queue halts immediately with zero
  retries and reports the reason for manual intervention.
- File edits are allowed ONLY in Full Access mode, strictly validated through
  ``FullAccessFiles._path`` (``data_roots`` + protected paths), locked via
  Swarm ``path:<abs>``, audited with before/after SHA-256 digests, and
  reversible via one-click ``rollback(run_id)``.
- Emergency stop immediately halts all account queues, cancels pending runs,
  and releases all ``gemini_account:*`` locks.
"""

from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass, field
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import queue
import secrets
import subprocess
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.request

from .input_devices import ActionRejected

logger = logging.getLogger(__name__)

# Hardcoded invariants: never expose a knob to increase global or per-account concurrency.
GLOBAL_LOCK_RESOURCE = "gemini_subagent_global"
MAX_GLOBAL_CONCURRENCY = 1
MAX_CONCURRENCY_PER_ACCOUNT = 1
DEFAULT_MIN_INTERVAL_S = 5.0
MIN_PROD_INTERVAL_S = 1.0
DEFAULT_API_MODEL = "gemini-2.5-flash"
LOCK_TTL_SECONDS = 120

_RATE_LIMIT_OR_CHALLENGE_MARKERS = (
    "resource_exhausted",
    "rate limit",
    "rate_limit",
    "quota",
    "too many requests",
    "captcha",
    "verify you are human",
    "verification challenge",
    "security check",
    "account suspended",
    "unusual traffic",
)


def _normalize_account_id(account_id: str | None) -> str:
    raw = (account_id or "default").strip().lower()
    if not raw or any(ch.isspace() for ch in raw):
        raise ValueError(f"Invalid Gemini account_id: {account_id!r}")
    if not all(ch.isalnum() or ch in "-_@." for ch in raw):
        raise ValueError(f"Invalid characters in Gemini account_id: {account_id!r}")
    return raw


def _sha256_bytes(data: bytes) -> str:
    return sha256(data).hexdigest()


def _detect_halt_marker(text: str, status_code: int | None = None) -> str | None:
    if status_code == 429:
        return "HTTP 429 rate limit / quota exhausted"
    lowered = (text or "").lower()
    for marker in _RATE_LIMIT_OR_CHALLENGE_MARKERS:
        if marker in lowered:
            return f"Detected rate limit or verification challenge ({marker})"
    return None


@dataclass
class _SubagentRun:
    run_id: str
    task_id: str
    account_id: str
    agent_id: str
    prompt: str
    backend: str
    model: str
    file_edits: list[dict[str, str]]
    status: str = "queued"  # queued | running | done | failed | cancelled | halted
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    output: str = ""
    error: str = ""
    edits: list[dict[str, Any]] = field(default_factory=list)
    rollback_available: bool = False
    done_event: threading.Event = field(default_factory=threading.Event)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "task_id": self.task_id,
            "account_id": self.account_id,
            "agent_id": self.agent_id,
            "backend": self.backend,
            "model": self.model,
            "status": self.status,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "output": self.output,
            "error": self.error,
            "edits": list(self.edits),
            "rollback_available": self.rollback_available,
            "max_global_concurrency": MAX_GLOBAL_CONCURRENCY,
            "max_concurrency_per_account": MAX_CONCURRENCY_PER_ACCOUNT,
            "global_lock_resource": GLOBAL_LOCK_RESOURCE,
        }


class _AccountQueue:
    def __init__(self, account_id: str, agent_id: str, session_key: str) -> None:
        self.account_id = account_id
        self.agent_id = agent_id
        self.session_key = session_key
        self.lock_resource = GLOBAL_LOCK_RESOURCE
        self.halted: bool = False
        self.halt_reason: str = ""
        self.last_finished_at: float = 0.0
        self.active_run: _SubagentRun | None = None


class GeminiSubagentManager:
    """Manages globally serial, isolated Gemini subagent execution across all accounts."""

    GLOBAL_LOCK_RESOURCE = GLOBAL_LOCK_RESOURCE
    MAX_GLOBAL_CONCURRENCY = MAX_GLOBAL_CONCURRENCY
    MAX_CONCURRENCY_PER_ACCOUNT = MAX_CONCURRENCY_PER_ACCOUNT

    def __init__(
        self,
        *,
        controls: Any,
        state: Any,
        hub: Any,
        min_interval_s: float = DEFAULT_MIN_INTERVAL_S,
        _test_min_interval_s: float | None = None,
        executor: Callable[[_SubagentRun], dict[str, Any]] | None = None,
    ) -> None:
        self._controls = controls
        self._state = state
        self._hub = hub
        if _test_min_interval_s is not None:
            self.min_interval_s = max(0.0, float(_test_min_interval_s))
        else:
            self.min_interval_s = max(MIN_PROD_INTERVAL_S, float(min_interval_s))
        self._executor = executor
        self._lock = threading.RLock()
        self._accounts: dict[str, _AccountQueue] = {}
        self._runs: dict[str, _SubagentRun] = {}
        # Single global FIFO queue & worker thread: strictly one run across ALL accounts.
        self._global_pending: deque[_SubagentRun] = deque()
        self._global_cond = threading.Condition()
        self._global_serial_lock = threading.Lock()
        self._global_last_finished_at: float = 0.0
        self._active_run: _SubagentRun | None = None
        self._stopping = False
        self._global_worker: threading.Thread | None = None
        self._emergency_stopped = False
        self._runs_log_path: Path = Path(state.folder) / "gemini-subagent-runs.jsonl"
        self._rollback_dir: Path = Path(state.folder) / "subagent-rollbacks"

    def _ensure_global_worker(self) -> None:
        with self._lock:
            if self._global_worker is not None and self._global_worker.is_alive():
                return
            self._global_worker = threading.Thread(
                target=self._worker_loop,
                name="gemini-subagent-global",
                daemon=True,
            )
            self._global_worker.start()

    def _ensure_account(self, account_id: str) -> _AccountQueue:
        acct = _normalize_account_id(account_id)
        with self._lock:
            existing = self._accounts.get(acct)
            if existing is not None:
                self._ensure_global_worker()
                return existing
            agent_id = f"gemini-subagent-{acct}"
            session_key = f"gemini-subagent:{acct}:{secrets.token_hex(6)}"
            self._hub.register_agent(
                action="register",
                session_key=session_key,
                agent_id=agent_id,
                client_type="gemini",
                capabilities=["gemini_subagent", "global_serial_only"],
                ttl_s=3600,
            )
            aq = _AccountQueue(acct, agent_id, session_key)
            self._accounts[acct] = aq
        self._ensure_global_worker()
        return aq

    def _audit(self, action: str, risk: str, outcome: str, detail: str) -> None:
        try:
            self._state.audit(action, risk, outcome, 0, detail=detail)
        except Exception:
            logger.debug("Audit write failed for %s", action, exc_info=True)

    def _append_run_log(self, run: _SubagentRun) -> None:
        try:
            self._runs_log_path.parent.mkdir(parents=True, exist_ok=True)
            entry = {
                "run_id": run.run_id,
                "task_id": run.task_id,
                "account_id": run.account_id,
                "agent_id": run.agent_id,
                "status": run.status,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
                "error": run.error,
                "edits": [e.get("path") for e in run.edits],
            }
            with open(self._runs_log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            logger.warning("Failed to append gemini-subagent-runs.jsonl", exc_info=True)

    def enqueue(
        self,
        *,
        prompt: str,
        account_id: str = "default",
        backend: str | None = None,
        model: str = DEFAULT_API_MODEL,
        title: str | None = None,
        file_edits: list[dict[str, str]] | None = None,
        priority: int = 0,
    ) -> dict[str, Any]:
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise ValueError("Subagent prompt must not be empty.")
        acct = _normalize_account_id(account_id)
        if self._emergency_stopped:
            return {"ok": False, "error_code": "EMERGENCY_STOP", "error": "Emergency stop is active; subagent queue refused."}

        chosen_backend = (backend or "").strip().lower()
        if not chosen_backend:
            chosen_backend = "api" if os.environ.get("GEMINI_API_KEY", "").strip() else "cli"
        if chosen_backend not in {"api", "cli"} and self._executor is None:
            raise ValueError("backend must be 'api' or 'cli'.")

        edits_in: list[dict[str, str]] = []
        for item in file_edits or []:
            if not isinstance(item, dict) or not item.get("path") or "text" not in item:
                raise ValueError("Each file_edits entry requires 'path' and 'text'.")
            edits_in.append({"path": str(item["path"]), "text": str(item["text"])})

        # Reject file edits up front outside Full Access mode.
        if edits_in and (self._controls.full_access is None or self._controls.full_files is None):
            return {
                "ok": False,
                "error_code": "FULL_ACCESS_REQUIRED",
                "error": "Subagent file edits are only permitted in locally confirmed Full Access mode.",
            }

        aq = self._ensure_account(acct)
        with self._global_cond:
            if aq.halted:
                return {
                    "ok": False,
                    "error_code": "QUEUE_HALTED",
                    "account_id": acct,
                    "error": f"Account queue '{acct}' is halted: {aq.halt_reason}. Resolve manually and call resume.",
                }
            if self._stopping:
                return {"ok": False, "error_code": "QUEUE_STOPPING", "error": "Global subagent queue is shutting down."}

            run_id = f"gsub-{secrets.token_hex(6)}"
            task_res = self._hub.create_task(
                title=(title or clean_prompt[:64]),
                description=clean_prompt[:512],
                created_by="gemini-subagent-manager",
                assigned_to=aq.agent_id,
                priority=priority,
                required_resources=[GLOBAL_LOCK_RESOURCE],
                max_retries=0,  # Hard invariant: never retry rate-limit/challenge failures automatically.
            )
            task_id = task_res["task"]["task_id"]
            run = _SubagentRun(
                run_id=run_id,
                task_id=task_id,
                account_id=acct,
                agent_id=aq.agent_id,
                prompt=clean_prompt,
                backend=chosen_backend,
                model=model or DEFAULT_API_MODEL,
                file_edits=edits_in,
            )
            with self._lock:
                self._runs[run_id] = run
            self._global_pending.append(run)
            self._global_cond.notify_all()

        self._audit("gemini_subagent_enqueue", "L0", "success", f"run={run_id} account={acct} task={task_id} lock={GLOBAL_LOCK_RESOURCE}")
        return {"ok": True, "run": run.to_dict()}

    def _worker_loop(self) -> None:
        while True:
            with self._global_cond:
                while not self._global_pending and not self._stopping:
                    self._global_cond.wait(timeout=0.5)
                if self._stopping and not self._global_pending:
                    return
                run = self._global_pending.popleft()
                with self._lock:
                    aq = self._accounts[run.account_id]
                if aq.halted:
                    run.status = "halted"
                    run.error = f"Queue halted: {aq.halt_reason}"
                    run.finished_at = time.time()
                    self._safe_complete_task(run, "failed", run.error)
                    self._append_run_log(run)
                    run.done_event.set()
                    continue
                if self._emergency_stopped:
                    run.status = "cancelled"
                    run.error = "Emergency stop is active."
                    run.finished_at = time.time()
                    self._safe_complete_task(run, "failed", run.error)
                    self._append_run_log(run)
                    run.done_event.set()
                    continue
                # Enforce minimum interval globally across ALL accounts.
                wait_gap = 0.0
                if self._global_last_finished_at > 0.0 and self.min_interval_s > 0.0:
                    elapsed = time.time() - self._global_last_finished_at
                    if elapsed < self.min_interval_s:
                        wait_gap = self.min_interval_s - elapsed

            if wait_gap > 0.0:
                deadline = time.monotonic() + wait_gap
                while time.monotonic() < deadline:
                    if self._stopping or aq.halted or self._emergency_stopped:
                        break
                    time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))

            with self._global_cond:
                if aq.halted or self._stopping or self._emergency_stopped:
                    run.status = "halted" if aq.halted else "cancelled"
                    run.error = aq.halt_reason if aq.halted else "Emergency stop or shutdown."
                    run.finished_at = time.time()
                    self._safe_complete_task(run, "failed", run.error)
                    self._append_run_log(run)
                    run.done_event.set()
                    continue

            with self._global_serial_lock:
                self._execute_single_run(aq, run)

    def _safe_complete_task(self, run: _SubagentRun, status: str, summary: str) -> None:
        try:
            self._hub.update_task(task_id=run.task_id, agent_id=run.agent_id, status="in_progress", progress=10)
        except Exception:
            pass
        try:
            self._hub.complete_task(
                task_id=run.task_id,
                agent_id=run.agent_id,
                status=status,
                summary=(summary or "")[:500],
                result={"run_id": run.run_id, "status": run.status, "edits": [e.get("path") for e in run.edits]},
                auto_retry=False,
            )
        except Exception:
            logger.debug("Task completion failed for %s", run.task_id, exc_info=True)

    def _acquire_global_lock(self, aq: _AccountQueue) -> bool:
        while not (self._stopping or aq.halted or self._emergency_stopped):
            res = self._hub.try_acquire_lock(
                resource=GLOBAL_LOCK_RESOURCE,
                agent_id=aq.agent_id,
                session_key=aq.session_key,
                ttl_s=LOCK_TTL_SECONDS,
            )
            if res.get("ok"):
                return True
            if res.get("error_code") == "EMERGENCY_STOP":
                return False
            time.sleep(0.05)
        return False

    def _execute_single_run(self, aq: _AccountQueue, run: _SubagentRun) -> None:
        if not self._acquire_global_lock(aq):
            run.status = "cancelled" if self._emergency_stopped or self._stopping else "halted"
            run.error = "Could not acquire exclusive gemini_subagent_global lock."
            run.finished_at = time.time()
            self._safe_complete_task(run, "failed", run.error)
            self._append_run_log(run)
            run.done_event.set()
            return

        # Re-enforce global minimum interval strictly after lock acquisition before stamping started_at.
        if self._global_last_finished_at > 0.0 and self.min_interval_s > 0.0:
            rem = self.min_interval_s - (time.time() - self._global_last_finished_at)
            if rem > 0.0:
                time.sleep(rem)

        try:
            with self._global_cond:
                if aq.halted or self._emergency_stopped:
                    run.status = "cancelled" if self._emergency_stopped else "halted"
                    run.error = "Aborted before start."
                    run.finished_at = time.time()
                    return
                self._active_run = run
                aq.active_run = run
                run.status = "running"
                run.started_at = time.time()

            try:
                self._hub.update_task(task_id=run.task_id, agent_id=run.agent_id, status="in_progress", progress=25)
            except Exception:
                pass

            try:
                payload = self._invoke_backend(run)
                output = str(payload.get("output", ""))
                returned_edits = payload.get("file_edits") or []
                all_edits = list(run.file_edits)
                for item in returned_edits:
                    if isinstance(item, dict) and item.get("path") and "text" in item:
                        all_edits.append({"path": str(item["path"]), "text": str(item["text"])})

                if self._emergency_stopped or aq.halted:
                    run.status = "cancelled" if self._emergency_stopped else "halted"
                    run.error = "Emergency stop or queue halt occurred during execution."
                else:
                    if all_edits:
                        self._apply_file_edits(aq, run, all_edits)
                    run.output = output
                    run.status = "done"
                    self._safe_complete_task(run, "done", output[:300] or "completed")
            except _RateLimitOrChallengeError as exc:
                run.status = "failed"
                run.error = str(exc)
                self._safe_complete_task(run, "failed", run.error)
                self._halt_account_locked(aq, str(exc))
            except ActionRejected as exc:
                run.status = "failed"
                run.error = f"{exc.code}: {exc}"
                self._safe_complete_task(run, "failed", run.error)
            except Exception as exc:
                msg = str(exc)
                marker = _detect_halt_marker(msg)
                run.status = "failed"
                run.error = msg
                self._safe_complete_task(run, "failed", msg)
                if marker:
                    self._halt_account_locked(aq, f"{marker} | {msg[:240]}")
        finally:
            run.finished_at = time.time()
            self._global_last_finished_at = run.finished_at
            aq.last_finished_at = run.finished_at
            with self._global_cond:
                if self._active_run is run:
                    self._active_run = None
                if aq.active_run is run:
                    aq.active_run = None
            try:
                self._hub.release_lock(resource=GLOBAL_LOCK_RESOURCE, agent_id=aq.agent_id)
            except Exception:
                pass
            self._append_run_log(run)
            run.done_event.set()

    def _invoke_backend(self, run: _SubagentRun) -> dict[str, Any]:
        if self._executor is not None:
            return self._executor(run)
        if run.backend == "api":
            return self._call_gemini_api(run)
        return self._call_gemini_cli(run)

    def _call_gemini_api(self, run: _SubagentRun) -> dict[str, Any]:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set. Configure your official Gemini API key or use backend='cli'.")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{run.model}:generateContent"
        body = json.dumps(
            {
                "contents": [{"role": "user", "parts": [{"text": run.prompt}]}],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            marker = _detect_halt_marker(err_body, status_code=exc.code)
            if marker:
                raise _RateLimitOrChallengeError(f"{marker}: HTTP {exc.code} {err_body[:240]}") from None
            raise RuntimeError(f"Gemini API HTTP {exc.code}: {err_body[:240]}") from None
        candidates = data.get("candidates") or []
        parts: list[str] = []
        for cand in candidates[:1]:
            content = cand.get("content") or {}
            for p in content.get("parts") or []:
                if "text" in p:
                    parts.append(str(p["text"]))
        return {"output": "\n".join(parts)}

    def _call_gemini_cli(self, run: _SubagentRun) -> dict[str, Any]:
        try:
            proc = subprocess.run(
                ["gemini", "-p", run.prompt],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("Official 'gemini' CLI not found on PATH. Install it or set GEMINI_API_KEY and use backend='api'.") from exc
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        marker = _detect_halt_marker(combined)
        if marker:
            raise _RateLimitOrChallengeError(f"{marker}: {combined[:240]}")
        if proc.returncode != 0:
            raise RuntimeError(f"gemini CLI exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:240]}")
        return {"output": (proc.stdout or "").strip()}

    def _apply_file_edits(self, aq: _AccountQueue, run: _SubagentRun, edits: list[dict[str, str]]) -> None:
        full_files = self._controls.full_files
        if self._controls.full_access is None or full_files is None:
            raise ActionRejected("Subagent file edits require locally confirmed Full Access mode.", code="FULL_ACCESS_REQUIRED")

        snapshots: list[dict[str, Any]] = []
        applied: list[dict[str, Any]] = []
        for item in edits:
            # Validate strictly against data_roots and protected locations.
            target: Path = full_files._path(item["path"], change_tree=False)
            if target in getattr(full_files, "_root_identities", {}):
                raise ActionRejected("Select a file inside the data root.", code="FILE_PATH_DENIED")

            path_lock = f"path:{target}"
            lk = self._hub.try_acquire_lock(
                resource=path_lock,
                agent_id=aq.agent_id,
                session_key=aq.session_key,
                ttl_s=60,
            )
            if not lk.get("ok"):
                raise RuntimeError(f"Could not acquire lock on {target}: {lk.get('reason')}")
            try:
                existed = target.exists()
                before_bytes = target.read_bytes() if existed else b""
                before_sha = _sha256_bytes(before_bytes) if existed else None
                new_bytes = item["text"].encode("utf-8")
                after_sha = _sha256_bytes(new_bytes)

                snapshots.append(
                    {
                        "path": str(target),
                        "existed": existed,
                        "before_b64": base64.b64encode(before_bytes).decode("ascii") if existed else None,
                        "before_sha256": before_sha,
                        "after_sha256": after_sha,
                    }
                )
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(f".{target.name}.gsub-tmp-{secrets.token_hex(4)}")
                try:
                    tmp.write_bytes(new_bytes)
                    os.replace(tmp, target)
                finally:
                    if tmp.exists():
                        try:
                            tmp.unlink()
                        except OSError:
                            pass

                applied.append({"path": str(target), "existed": existed, "before_sha256": before_sha, "after_sha256": after_sha})
                self._audit(
                    "gemini_subagent_file_edit",
                    "L2",
                    "success",
                    f"run={run.run_id} path={target} before={before_sha or 'NEW'} after={after_sha}",
                )
            finally:
                try:
                    self._hub.release_lock(resource=path_lock, agent_id=aq.agent_id)
                except Exception:
                    pass

        self._rollback_dir.mkdir(parents=True, exist_ok=True)
        rb_path = self._rollback_dir / f"{run.run_id}.json"
        rb_payload = {
            "run_id": run.run_id,
            "account_id": run.account_id,
            "created_at": time.time(),
            "rolled_back": False,
            "files": snapshots,
        }
        rb_path.write_text(json.dumps(rb_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        run.edits = applied
        run.rollback_available = True

    def rollback(self, run_id: str) -> dict[str, Any]:
        clean_id = (run_id or "").strip()
        if not clean_id:
            return {"ok": False, "error": "run_id is required."}
        rb_path = self._rollback_dir / f"{clean_id}.json"
        if not rb_path.is_file():
            return {"ok": False, "error": f"No rollback snapshot found for run_id={clean_id}."}
        data = json.loads(rb_path.read_text(encoding="utf-8"))
        if data.get("rolled_back"):
            return {"ok": False, "error": f"Run {clean_id} has already been rolled back."}
        full_files = self._controls.full_files
        restored: list[str] = []
        deleted: list[str] = []
        for entry in reversed(data.get("files") or []):
            raw_path = str(entry["path"])
            target = full_files._path(raw_path, change_tree=False) if full_files is not None else Path(raw_path)
            if entry.get("existed"):
                raw_bytes = base64.b64decode(entry["before_b64"] or "")
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(f".{target.name}.gsub-rb-{secrets.token_hex(4)}")
                try:
                    tmp.write_bytes(raw_bytes)
                    os.replace(tmp, target)
                finally:
                    if tmp.exists():
                        try:
                            tmp.unlink()
                        except OSError:
                            pass
                restored.append(str(target))
            else:
                if target.exists():
                    target.unlink()
                    deleted.append(str(target))
        data["rolled_back"] = True
        data["rolled_back_at"] = time.time()
        rb_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        with self._lock:
            run = self._runs.get(clean_id)
            if run is not None:
                run.rollback_available = False
        self._audit("gemini_subagent_rollback", "L2", "success", f"run={clean_id} restored={len(restored)} deleted={len(deleted)}")
        return {"ok": True, "run_id": clean_id, "restored": restored, "deleted": deleted}

    def _halt_account_locked(self, aq: _AccountQueue, reason: str) -> int:
        cancelled_count = 0
        with self._global_cond:
            aq.halted = True
            aq.halt_reason = reason
            kept: deque[_SubagentRun] = deque()
            while self._global_pending:
                pending_run = self._global_pending.popleft()
                if pending_run.account_id == aq.account_id:
                    pending_run.status = "halted"
                    pending_run.error = f"Queue halted: {reason}"
                    pending_run.finished_at = time.time()
                    self._safe_complete_task(pending_run, "failed", pending_run.error)
                    self._append_run_log(pending_run)
                    pending_run.done_event.set()
                    cancelled_count += 1
                else:
                    kept.append(pending_run)
            self._global_pending = kept
            self._global_cond.notify_all()
        self._audit("gemini_subagent_halted", "L0", "denied", f"account={aq.account_id} cancelled={cancelled_count} reason={reason[:200]}")
        return cancelled_count

    def halt(self, account_id: str = "default", reason: str = "Manual halt") -> dict[str, Any]:
        aq = self._ensure_account(account_id)
        cancelled = self._halt_account_locked(aq, reason)
        return {"ok": True, "account_id": aq.account_id, "halted": True, "cancelled_pending": cancelled, "reason": reason}

    def resume(self, account_id: str = "default") -> dict[str, Any]:
        if self._emergency_stopped:
            return {"ok": False, "error": "Cannot resume while emergency stop is active."}
        acct = _normalize_account_id(account_id)
        with self._lock:
            aq = self._accounts.get(acct)
        if aq is None:
            return {"ok": True, "account_id": acct, "halted": False}
        with self._global_cond:
            aq.halted = False
            aq.halt_reason = ""
            self._global_cond.notify_all()
        self._audit("gemini_subagent_resumed", "L0", "success", f"account={acct}")
        return {"ok": True, "account_id": acct, "halted": False}

    def emergency_stop(self) -> int:
        self._emergency_stopped = True
        cancelled_total = 0
        with self._lock:
            accounts = list(self._accounts.values())
        with self._global_cond:
            for aq in accounts:
                aq.halted = True
                aq.halt_reason = "Emergency stop"
            while self._global_pending:
                run = self._global_pending.popleft()
                run.status = "cancelled"
                run.error = "Emergency stop"
                run.finished_at = time.time()
                self._safe_complete_task(run, "failed", "Emergency stop")
                self._append_run_log(run)
                run.done_event.set()
                cancelled_total += 1
            self._global_cond.notify_all()
        for aq in accounts:
            try:
                self._hub.release_lock(resource=GLOBAL_LOCK_RESOURCE, agent_id=aq.agent_id)
            except Exception:
                pass
        self._audit("gemini_subagent_emergency_stop", "L0", "success", f"accounts={len(accounts)} cancelled={cancelled_total}")
        return cancelled_total

    def shutdown(self) -> None:
        with self._global_cond:
            self._stopping = True
            self._global_cond.notify_all()
        with self._lock:
            worker = self._global_worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=2.0)

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            run = self._runs.get((run_id or "").strip())
        if run is None:
            return {"ok": False, "error": f"Unknown run_id: {run_id}"}
        return {"ok": True, "run": run.to_dict()}

    def wait(self, run_id: str, timeout_s: float = 60.0) -> dict[str, Any]:
        with self._lock:
            run = self._runs.get((run_id or "").strip())
        if run is None:
            return {"ok": False, "error": f"Unknown run_id: {run_id}"}
        done = run.done_event.wait(timeout=max(0.1, min(float(timeout_s), 600.0)))
        return {"ok": done, "timed_out": not done, "run": run.to_dict()}

    def status(self, account_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            accounts = list(self._accounts.values())
            runs = list(self._runs.values())
        with self._global_cond:
            pending_snapshot = list(self._global_pending)
            active_run = self._active_run
        if account_id:
            acct = _normalize_account_id(account_id)
            accounts = [a for a in accounts if a.account_id == acct]
            runs = [r for r in runs if r.account_id == acct]
        return {
            "ok": True,
            "global_lock_resource": GLOBAL_LOCK_RESOURCE,
            "max_global_concurrency": MAX_GLOBAL_CONCURRENCY,
            "max_concurrency_per_account": MAX_CONCURRENCY_PER_ACCOUNT,
            "min_interval_s": self.min_interval_s,
            "global_pending_count": len(pending_snapshot),
            "global_active_run_id": active_run.run_id if active_run else None,
            "emergency_stopped": self._emergency_stopped,
            "accounts": [
                {
                    "account_id": a.account_id,
                    "agent_id": a.agent_id,
                    "lock_resource": GLOBAL_LOCK_RESOURCE,
                    "halted": a.halted,
                    "halt_reason": a.halt_reason,
                    "pending_count": sum(1 for r in pending_snapshot if r.account_id == a.account_id),
                    "active_run_id": a.active_run.run_id if a.active_run else None,
                    "last_finished_at": a.last_finished_at or None,
                }
                for a in accounts
            ],
            "runs": [r.to_dict() for r in runs[-50:]],
        }


class _RateLimitOrChallengeError(RuntimeError):
    """Raised when an official backend signals rate limiting, quota exhaustion, or a verification challenge."""
