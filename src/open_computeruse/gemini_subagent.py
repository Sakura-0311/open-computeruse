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
from contextlib import ExitStack
from dataclasses import dataclass, field
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import queue
import re
import shutil
import stat
import secrets
import subprocess
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.request

from .input_devices import ActionRejected
from .subtitle_filter import sanitize_subtitle

logger = logging.getLogger(__name__)

# Hardcoded invariants: never expose a knob to increase global or per-account concurrency.
GLOBAL_LOCK_RESOURCE = "gemini_subagent_global"
MAX_GLOBAL_CONCURRENCY = 1
MAX_CONCURRENCY_PER_ACCOUNT = 1
DEFAULT_MIN_INTERVAL_S = 5.0
MIN_PROD_INTERVAL_S = 1.0
DEFAULT_API_MODEL = "gemini-2.5-flash"
LOCK_TTL_SECONDS = 120
LOCK_RENEW_INTERVAL_SECONDS = 40.0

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


from .remote_commit import commit_capability, committed_bookkeeping, remote_commit_guard, verify_remote_mutation
from .desktop_auth import RemoteEpochRevoked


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
    owner: str = ""
    approve_edits: Any = None
    verify_owner: Any = None
    remote_capability: Any = field(default=None, repr=False)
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
        self._active_child_lock = threading.Lock()
        self._active_child: subprocess.Popen | None = None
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
            agent_id = f"gemini-subagent-{secrets.token_hex(16)}"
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
        owner: str = "",
        approve_request=None,
        approve_edits=None,
        verify_owner=None,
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

        clean_model = model or DEFAULT_API_MODEL
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", clean_model) or ".." in clean_model:
            raise ValueError("Invalid model identifier.")
        if approve_request is not None:
            if edits_in:
                edits_in = self._normalize_edits(edits_in)
            approve_request({"account_id": acct, "backend": chosen_backend, "model": clean_model,
                             "title": title or clean_prompt[:64], "priority": priority, "prompt": clean_prompt,
                             "credential_route": ("shared process GEMINI_API_KEY; account_id is only a queue label"
                                                  if chosen_backend == "api" else
                                                  "shared current Gemini CLI login; account_id is only a queue label"),
                             "file_edits": edits_in})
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
                created_by=aq.agent_id,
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
                model=clean_model,
                file_edits=edits_in,
                owner=owner,
                approve_edits=approve_edits,
                verify_owner=verify_owner,
                remote_capability=commit_capability.get(),
            )
            # Task creation is the durable enqueue boundary, already guarded
            # in the hub. Record the committed request even if it was revoked
            # afterwards; the worker revalidates the immutable capability.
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
                token = commit_capability.set(run.remote_capability)
                try:
                    verify_remote_mutation()
                    self._execute_single_run(aq, run)
                except RemoteEpochRevoked as exc:
                    run.status = "cancelled"
                    run.error = str(exc)
                    run.finished_at = time.time()
                    self._safe_complete_task(run, "failed", run.error)
                    self._append_run_log(run)
                    run.done_event.set()
                finally:
                    commit_capability.reset(token)

    def _safe_complete_task(self, run: _SubagentRun, status: str, summary: str) -> None:
        with committed_bookkeeping():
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

        renew_stop = threading.Event()

        def _renew_loop() -> None:
            while not renew_stop.wait(LOCK_RENEW_INTERVAL_SECONDS):
                if self._stopping or self._emergency_stopped or aq.halted:
                    return
                try:
                    res = self._hub.renew_lock(
                        resource=GLOBAL_LOCK_RESOURCE,
                        agent_id=aq.agent_id,
                        ttl_s=LOCK_TTL_SECONDS,
                    )
                    if not res.get("ok"):
                        logger.warning("Gemini subagent lock renew failed: %s", res.get("error_code"))
                        return
                except Exception:
                    logger.debug("Gemini subagent lock renew exception", exc_info=True)
                    return

        renew_thread = threading.Thread(
            target=_renew_loop,
            name=f"gemini-lock-renew-{run.run_id}",
            daemon=True,
        )
        renew_thread.start()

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
                if run.verify_owner is not None:
                    run.verify_owner()
                verify_remote_mutation()
                # Commit the one-shot dispatch intent; never keep the store
                # lock across network/CLI execution.
                with remote_commit_guard():
                    pass
                payload = self._invoke_backend(run)
                verify_remote_mutation()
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
                        all_edits = self._normalize_edits(all_edits)
                        if returned_edits:
                            if run.approve_edits is None:
                                raise ActionRejected("Additional edits require local confirmation.", code="approval_unavailable")
                            run.approve_edits({"run_id": run.run_id, "account_id": run.account_id,
                                               "model": run.model, "file_edits": all_edits})
                        self._apply_file_edits(aq, run, all_edits)
                    run.output = sanitize_subtitle(output, max_chars=0)
                    run.status = "done"
                    self._safe_complete_task(run, "done", sanitize_subtitle(output, max_chars=300) or "completed")
            except _RateLimitOrChallengeError as exc:
                run.status = "failed"
                run.error = sanitize_subtitle(str(exc), max_chars=512)
                self._safe_complete_task(run, "failed", run.error)
                self._halt_account_locked(aq, run.error)
            except ActionRejected as exc:
                run.status = "failed"
                run.error = sanitize_subtitle(f"{exc.code}: {exc}", max_chars=512)
                self._safe_complete_task(run, "failed", run.error)
            except Exception as exc:
                raw_message = str(exc)
                marker = _detect_halt_marker(raw_message)
                msg = sanitize_subtitle(raw_message, max_chars=512)
                run.status = "failed"
                run.error = msg
                self._safe_complete_task(run, "failed", msg)
                if marker:
                    self._halt_account_locked(aq, f"{marker} | {msg[:240]}")
        finally:
            renew_stop.set()
            renew_thread.join(timeout=1.0)
            run.finished_at = time.time()
            self._global_last_finished_at = run.finished_at
            aq.last_finished_at = run.finished_at
            with self._global_cond:
                if self._active_run is run:
                    self._active_run = None
                if aq.active_run is run:
                    aq.active_run = None
            try:
                with committed_bookkeeping():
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
            verify_remote_mutation()
            with remote_commit_guard():
                pass
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            from .subtitle_filter import sanitize_subtitle
            marker = _detect_halt_marker(err_body, status_code=exc.code)
            safe_error = sanitize_subtitle(err_body, max_chars=240)
            if marker:
                raise _RateLimitOrChallengeError(f"{marker}: HTTP {exc.code} {safe_error}") from None
            raise RuntimeError(f"Gemini API HTTP {exc.code}: {safe_error}") from None
        candidates = data.get("candidates") or []
        parts: list[str] = []
        for cand in candidates[:1]:
            content = cand.get("content") or {}
            for p in content.get("parts") or []:
                if "text" in p:
                    parts.append(str(p["text"]))
        return {"output": "\n".join(parts)}

    @staticmethod
    def _resolve_gemini_cli_argv(model: str, prompt: str) -> list[str]:
        exe = shutil.which("gemini")
        if not exe:
            raise FileNotFoundError("gemini")
        exe_path = Path(exe)
        if os.name == "nt" and exe_path.suffix.lower() in {".cmd", ".bat"}:
            # Resolve npm global wrapper to [node.exe, entrypoint.js] without shell=True.
            node_exe = shutil.which("node")
            if not node_exe:
                sibling_node = exe_path.parent / "node.exe"
                if sibling_node.is_file():
                    node_exe = str(sibling_node)
            if not node_exe:
                raise RuntimeError("Found gemini.cmd but node.exe is unavailable on PATH.")
            try:
                shim = exe_path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise RuntimeError(f"Unable to inspect gemini CLI wrapper: {exc}") from exc
            # Standard npm .cmd shim references "%dp0%\node_modules\...\gemini.js" or "%_prog%" "%dp0%\..."
            match = re.search(r'"%(?:dp0|~dp0)%\\([^"]+\.(?:c?m?js))"', shim, re.IGNORECASE)
            if not match:
                raise RuntimeError("Unsupported gemini.cmd wrapper format; install official gemini CLI or use backend='api'.")
            rel_entry = match.group(1).replace("/", "\\")
            entry = (exe_path.parent / rel_entry).resolve()
            try:
                entry.relative_to(exe_path.parent.resolve())
            except ValueError as exc:
                raise RuntimeError("Refused gemini CLI wrapper pointing outside its install directory.") from exc
            if not entry.is_file():
                raise RuntimeError(f"Resolved gemini CLI entrypoint does not exist: {entry}")
            return [node_exe, str(entry), "--model", model, "-p", prompt]
        return [str(exe_path), "--model", model, "-p", prompt]

    @staticmethod
    def _terminate_child_tree(child: subprocess.Popen | None) -> None:
        if child is None or child.poll() is not None:
            return
        try:
            if os.name == "nt":
                taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
                if taskkill.is_file():
                    subprocess.run(
                        [str(taskkill), "/PID", str(child.pid), "/T", "/F"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        check=False,
                    )
        except Exception:
            logger.debug("taskkill failed for gemini child pid=%s", getattr(child, "pid", "?"), exc_info=True)
        try:
            if child.poll() is None:
                child.kill()
        except Exception:
            pass
        try:
            child.wait(timeout=3.0)
        except Exception:
            pass

    def _call_gemini_cli(self, run: _SubagentRun) -> dict[str, Any]:
        from .private_files import filtered_child_env
        from .subtitle_filter import sanitize_subtitle
        try:
            argv = GeminiSubagentManager._resolve_gemini_cli_argv(run.model, run.prompt)
            if commit_capability.get() is not None:
                verify_remote_mutation()
                with remote_commit_guard():
                    child = subprocess.Popen(
                        argv, env=filtered_child_env(), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                    )
            else:
                child = subprocess.Popen(
                    argv, env=filtered_child_env(), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                )
            if self is not None:
                with self._active_child_lock:
                    self._active_child = child
            try:
                if self is not None and (self._emergency_stopped or self._stopping):
                    GeminiSubagentManager._terminate_child_tree(child)
                    raise ActionRejected("Gemini CLI interrupted by emergency stop or shutdown.", code="EMERGENCY_STOP")
                with child:
                    try:
                        stdout, stderr = child.communicate(timeout=120)
                    except BaseException:
                        GeminiSubagentManager._terminate_child_tree(child)
                        child.communicate()
                        raise
                    proc = subprocess.CompletedProcess(child.args, child.returncode, stdout, stderr)
            finally:
                if self is not None:
                    with self._active_child_lock:
                        if self._active_child is child:
                            self._active_child = None
        except FileNotFoundError as exc:
            raise RuntimeError("Official 'gemini' CLI not found on PATH. Install it or set GEMINI_API_KEY and use backend='api'.") from exc
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        marker = _detect_halt_marker(combined)
        if marker:
            raise _RateLimitOrChallengeError(f"{marker}: {sanitize_subtitle(combined, max_chars=240)}")
        if proc.returncode != 0:
            raise RuntimeError(f"gemini CLI exited {proc.returncode}: {sanitize_subtitle(proc.stderr or proc.stdout, max_chars=240)}")
        return {"output": (proc.stdout or "").strip()}

    def _normalize_edits(self, edits):
        full_files = self._controls.full_files
        if not self._controls.full_access or full_files is None:
            raise ActionRejected("Subagent file edits require Full Access.", code="FULL_ACCESS_REQUIRED")
        normalized, seen = [], set()
        for item in edits:
            target = full_files._path(item["path"], change_tree=True)
            key = os.path.normcase(str(target))
            if key in seen:
                raise ActionRejected("Duplicate file edit path.", code="FILE_PATH_DENIED")
            seen.add(key)
            normalized.append({"path": str(target), "text": item["text"]})
        return normalized

    def _apply_file_edits(self, aq: _AccountQueue, run: _SubagentRun, edits: list[dict[str, str]]) -> None:
        from .full_access_files import _open, _pinned_directories, _READ, _WRITE, _DELETE, TEXT_BYTES, _fingerprint
        full_files = self._controls.full_files
        edits = self._normalize_edits(edits)
        snapshots, applied = [], []
        rb_path = self._rollback_dir / f"{run.run_id}.json"
        def check():
            if self._emergency_stopped or aq.halted or self._stopping:
                raise ActionRejected("Subagent file edits interrupted.", code="operation_cancelled")
            if run.verify_owner is not None:
                run.verify_owner()

        with ExitStack() as cleanup:
            for item in edits:
                target = Path(item["path"])
                # Lock and pin every parent before any writes.
                cleanup.enter_context(full_files._directories(target.parent))
                resource = f"path:{target}"
                lk = self._hub.try_acquire_lock(resource=resource, agent_id=aq.agent_id,
                                                session_key=aq.session_key, ttl_s=60)
                if not lk.get("ok"):
                    raise ActionRejected("Could not lock edit target.", code="FILE_PATH_DENIED")
                cleanup.callback(self._hub.release_lock, resource=resource, agent_id=aq.agent_id)
                try:
                    with _open(target, _READ) as (_, source, info):
                        if not stat.S_ISREG(info.st_mode) or info.st_size > TEXT_BYTES:
                            raise ActionRejected("Edit target must be bounded text.", code="FILE_PATH_DENIED")
                        before = source.read(TEXT_BYTES + 1)
                        before_id = _fingerprint(info)
                    existed = True
                except FileNotFoundError:
                    before, existed, before_id = b"", False, None
                new = item["text"].encode("utf-8")
                if len(new) > TEXT_BYTES:
                    raise ActionRejected("Edit text exceeds file size limit.", code="FILE_SIZE_LIMIT")
                snapshots.append({"path": str(target), "existed": existed,
                                  "before_b64": base64.b64encode(before).decode("ascii") if existed else None,
                                  "before_sha256": _sha256_bytes(before) if existed else None, "before_id": before_id,
                                  "after_sha256": _sha256_bytes(new)})
            payload = {"run_id": run.run_id, "account_id": run.account_id, "created_at": time.time(),
                       "owner": run.owner, "rolled_back": False, "files": snapshots}
            check()
            self._rollback_dir.mkdir(parents=True, exist_ok=True)
            cleanup.enter_context(_pinned_directories(self._rollback_dir))
            with _open(rb_path, _READ | _WRITE | _DELETE, create=True) as (_, journal, _):
                journal.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
                journal.flush()
                os.fsync(journal.fileno())
            run.rollback_available = True
            try:
                for item, entry in zip(edits, snapshots):
                    check()
                    target = Path(item["path"])
                    try:
                        with _open(target, _READ) as (_, current, _):
                            digest = _sha256_bytes(current.read(TEXT_BYTES + 1))
                    except FileNotFoundError:
                        digest = None
                    if digest != entry["before_sha256"]:
                        raise ActionRejected("Edit target changed before write.", code="FILE_PATH_DENIED")
                    full_files.run("write", str(target), None, item["text"], check, lambda *_: False,
                                   expected_before=(entry["before_id"], entry["before_sha256"]))
                    applied.append({k: v for k, v in entry.items() if k != "before_b64"})
                    run.edits = list(applied)
                    self._audit("gemini_subagent_file_edit", "L3", "success", f"run={run.run_id}")
            except Exception:
                with committed_bookkeeping():
                    outcome = self.rollback(run.run_id, owner=run.owner, only_paths={a["path"] for a in applied})
                if outcome.get("ok"):
                    run.edits = []
                raise

    def rollback(self, run_id: str, *, owner=None, only_paths=None, verify_owner=None) -> dict[str, Any]:
        from .full_access_files import _open, _pinned_directories, _READ, _WRITE, _DELETE, _mark_deleted

        clean_id = run_id or ""
        if not re.fullmatch(r"gsub-[0-9a-f]{12}", clean_id):
            return {"ok": False, "error": "Invalid rollback run_id."}
        full_files = self._controls.full_files
        if not self._controls.full_access or full_files is None:
            return {"ok": False, "error": "Rollback requires Full Access and configured data roots."}
        rb_path = self._rollback_dir / f"{clean_id}.json"
        restored: list[str] = []
        deleted: list[str] = []
        try:
            with ExitStack() as cleanup:
                cleanup.enter_context(_pinned_directories(rb_path.parent))
                _, snapshot, _ = cleanup.enter_context(_open(rb_path, _READ | _WRITE))
                data = json.load(snapshot)
                if data.get("run_id") != clean_id or not isinstance(data.get("files"), list):
                    raise ValueError("Invalid rollback snapshot.")
                if owner is not None and data.get("owner") != owner:
                    return {"ok": False, "error": "Unknown rollback run."}
                if data.get("rolled_back"):
                    return {"ok": False, "error": f"Run {clean_id} has already been rolled back."}
                # Preflight every entry before writing anything. Pin each authorized
                # parent chain to prevent directory or junction replacement.
                entries = []
                seen = set()
                if verify_owner is not None:
                    verify_owner()
                for entry in reversed(data["files"]):
                    if only_paths is not None and entry["path"] not in only_paths:
                        continue
                    target = full_files._path(entry["path"], change_tree=True)
                    if target in seen:
                        raise ValueError("Duplicate rollback path.")
                    seen.add(target)
                    cleanup.enter_context(full_files._directories(target.parent))
                    before = (base64.b64decode(entry["before_b64"] or "", validate=True)
                              if entry["existed"] is True else None)
                    if before is not None and _sha256_bytes(before) != entry["before_sha256"]:
                        raise ValueError("Rollback snapshot checksum mismatch.")
                    try:
                        with _open(target, _READ) as (_, source, info):
                            if not stat.S_ISREG(info.st_mode):
                                raise ValueError("Rollback target is not a regular file.")
                            current = _sha256_bytes(source.read())
                        if current == entry["before_sha256"]:
                            continue
                        if current != entry["after_sha256"]:
                            raise ValueError("Rollback target changed after the recorded edit.")
                    except FileNotFoundError:
                        # A created file may already be gone; do not recreate a
                        # previously existing file that a user has since removed.
                        if before is not None:
                            raise
                    entries.append((target, before, entry["after_sha256"]))
                for target, before, after in entries:
                    # Automatic compensation is limited to recorded successful
                    # mutations; manual recovery revalidates the current caller.
                    if only_paths is None and self._emergency_stopped:
                        raise ActionRejected("Rollback interrupted by emergency stop.")
                    if verify_owner is not None:
                        verify_owner()
                    if before is not None:
                        # Stage with exclusive, non-reparse open; recheck the
                        # target immediately before replacing the directory entry.
                        tmp = target.with_name(f".{target.name}.gsub-rb-{secrets.token_hex(12)}")
                        try:
                            with _open(tmp, _READ | _WRITE, create=True) as (_, stream, _):
                                stream.write(before)
                                stream.flush()
                                os.fsync(stream.fileno())
                            with ExitStack() as target_pin:
                                _, stream, _ = target_pin.enter_context(_open(target, _READ))
                                if _sha256_bytes(stream.read()) != after:
                                    raise ValueError("Rollback target changed during rollback.")
                                if verify_owner is not None:
                                    verify_owner()
                                with remote_commit_guard():
                                    target_pin.close()
                                    os.replace(tmp, target)
                        finally:
                            tmp.unlink(missing_ok=True)
                        restored.append(str(target))
                    else:
                        try:
                            with ExitStack() as target_pin:
                                handle, stream, _ = target_pin.enter_context(_open(target, _READ | _DELETE))
                                if _sha256_bytes(stream.read()) != after:
                                    raise ValueError("Rollback target changed during rollback.")
                                if verify_owner is not None:
                                    verify_owner()
                                with remote_commit_guard():
                                    _mark_deleted(handle)
                                    target_pin.close()
                        except FileNotFoundError:
                            continue
                        deleted.append(str(target))
                if only_paths is None:
                    data["rolled_back"] = True
                    data["rolled_back_at"] = time.time()
                snapshot.seek(0)
                snapshot.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
                snapshot.truncate()
                snapshot.flush()
        except (OSError, ValueError, KeyError, TypeError, ActionRejected) as error:
            return {"ok": False, "error": f"Rollback denied: {error}", "restored": restored, "deleted": deleted}
        with self._lock:
            run = self._runs.get(clean_id)
            if run is not None and only_paths is None:
                run.rollback_available = False
        self._audit("gemini_subagent_rollback", "L3", "success", f"run={clean_id} restored={len(restored)} deleted={len(deleted)}")
        return {"ok": True, "run_id": clean_id, "restored": restored, "deleted": deleted}

    def _halt_account_locked(self, aq: _AccountQueue, reason: str) -> int:
        reason = sanitize_subtitle(reason, max_chars=512)
        cancelled_count = 0
        with self._global_cond:
            cancelled = []
            with remote_commit_guard():
                aq.halted = True
                aq.halt_reason = reason
                kept: deque[_SubagentRun] = deque()
                while self._global_pending:
                    pending_run = self._global_pending.popleft()
                    if pending_run.account_id == aq.account_id:
                        pending_run.status = "halted"
                        pending_run.error = f"Queue halted: {reason}"
                        pending_run.finished_at = time.time()
                        cancelled.append(pending_run)
                    else:
                        kept.append(pending_run)
                self._global_pending = kept
                self._global_cond.notify_all()
            for pending_run in cancelled:
                self._safe_complete_task(pending_run, "failed", pending_run.error)
                self._append_run_log(pending_run)
                pending_run.done_event.set()
                cancelled_count += 1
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
        with self._global_cond, remote_commit_guard():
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
        with self._active_child_lock:
            active_child = self._active_child
        if active_child is not None:
            self._terminate_child_tree(active_child)
        with self._lock:
            worker = self._global_worker
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=3.0)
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
        with self._active_child_lock:
            active_child = self._active_child
        if active_child is not None:
            self._terminate_child_tree(active_child)
        with self._lock:
            worker = self._global_worker
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=3.0)

    def get_run(self, run_id: str, *, owner=None) -> dict[str, Any]:
        with self._lock:
            run = self._runs.get((run_id or "").strip())
        if run is None or (owner is not None and run.owner != owner):
            return {"ok": False, "error": f"Unknown run_id: {run_id}"}
        return {"ok": True, "run": run.to_dict()}

    def wait(self, run_id: str, timeout_s: float = 60.0, *, owner=None) -> dict[str, Any]:
        with self._lock:
            run = self._runs.get((run_id or "").strip())
        if run is None or (owner is not None and run.owner != owner):
            return {"ok": False, "error": f"Unknown run_id: {run_id}"}
        done = run.done_event.wait(timeout=max(0.1, min(float(timeout_s), 600.0)))
        return {"ok": done, "timed_out": not done, "run": run.to_dict()}

    def status(self, account_id: str | None = None, *, owner=None) -> dict[str, Any]:
        with self._lock:
            accounts = list(self._accounts.values())
            runs = list(self._runs.values())
        with self._global_cond:
            pending_snapshot = list(self._global_pending)
            active_run = self._active_run
        if owner is not None:
            runs = [r for r in runs if r.owner == owner]
            pending_snapshot = [r for r in pending_snapshot if r.owner == owner]
            active_run = active_run if active_run and active_run.owner == owner else None
            # Account queue is globally shared; its halt reason and other callers'
            # run ids are administrative information, not ordinary client output.
            accounts = []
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
