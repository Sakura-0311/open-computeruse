"""Multi-agent SQLite WAL coordination store, lock arbitration, and async mailbox."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from contextlib import contextmanager
import json
from hashlib import sha256
import re
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from typing import Any

from .oauth import default_user_data_dir
from .desktop_auth import RemoteEpochRevoked
from .remote_commit import commit_capability, remote_commit_guard, verify_remote_mutation
from .platform_compat import normalize_lock_path, paths_conflict
from .worktree_manager import WorktreeManager, default_worktrees_root, validate_base_ref, validate_repo_path
from .instance_identity import KIND_TO_CLIENT_TYPE

SUPPORTED_CLIENT_TYPES = frozenset({
    *KIND_TO_CLIENT_TYPE.values(), "codex", "claude", "antigravity", "gemini", "gemini_web", "cursor", "other",
})
DEFAULT_AGENT_TTL_SECONDS = 120
DEFAULT_LOCK_TTL_SECONDS = 60
MAX_LOCK_TTL_SECONDS = 300
MAX_LOCK_WAIT_SECONDS = 15.0
DEFAULT_MAIL_WAIT_SECONDS = 20.0
MAX_MAIL_WAIT_SECONDS = 30.0
DEFAULT_TASK_WAIT_SECONDS = 20.0
MAX_TASK_WAIT_SECONDS = 30.0
IMPLICIT_FOREGROUND_TTL_SECONDS = 15
MESSAGE_RETENTION_SECONDS = 7 * 24 * 3600
MAX_STORED_MESSAGES = 2000
MAX_STORED_TERMINAL_TASKS = 500
MAX_STORED_DISPATCH_RUNS = 500
_WAL_CHECKPOINT_INTERVAL_WRITES = 100

TASK_STATUSES = frozenset({"pending", "claimed", "in_progress", "in_review", "done", "failed", "canceled"})
ACTIVE_TASK_STATUSES = frozenset({"pending", "claimed", "in_progress", "in_review"})
TERMINAL_TASK_STATUSES = frozenset({"done", "failed", "canceled"})


def default_coordination_db_path() -> Path:
    return (default_user_data_dir() / "coordination.db").resolve()


def normalize_windows_path(raw_path: str) -> tuple[str, str]:
    """Resolve and normalize an absolute path for lock collision checks."""
    return normalize_lock_path(raw_path)


def parse_lock_resource(resource: str) -> tuple[str, str, str]:
    """Validate & canonicalize a resource identifier.

    Returns ``(canonical_resource, lock_kind, normalized_key)``.
    """
    raw = (resource or "").strip()
    if raw == "foreground_input":
        return "foreground_input", "foreground_input", "foreground_input"
    if raw == "clipboard":
        return "clipboard", "clipboard", "clipboard"
    if raw == "gemini_subagent_global":
        return "gemini_subagent_global", "gemini_subagent_global", "gemini_subagent_global"
    if raw.startswith("path:"):
        display, norm_key = normalize_windows_path(raw[5:])
        return f"path:{display}", "path", norm_key
    if raw.startswith("window:"):
        hwnd_str = raw[7:].strip()
        if not hwnd_str.isdigit() or int(hwnd_str) <= 0:
            raise ValueError(f"Lock window resource requires a positive integer HWND (got {raw!r}).")
        canonical = f"window:{int(hwnd_str)}"
        return canonical, "window", canonical
    if raw.startswith("browser_tab:"):
        tab_id = raw[12:].strip().lower()
        if not tab_id or any(ch.isspace() for ch in tab_id):
            raise ValueError(f"Lock browser_tab resource requires a compact non-empty tab id (got {raw!r}).")
        if not all(ch.isalnum() or ch in "-_:" for ch in tab_id):
            raise ValueError(f"Lock browser_tab resource contains invalid characters (got {raw!r}).")
        canonical = f"browser_tab:{tab_id}"
        return canonical, "browser_tab", canonical
    if raw.startswith("browser:"):
        scope = raw[8:].strip().lower()
        if not scope or any(ch.isspace() for ch in scope):
            raise ValueError(f"Lock browser resource requires a compact non-empty scope (got {raw!r}).")
        canonical = f"browser:{scope}"
        return canonical, "browser", canonical
    if raw.startswith("gemini_account:"):
        acct = raw[15:].strip().lower()
        if not acct or any(ch.isspace() for ch in acct):
            raise ValueError(f"Lock gemini_account resource requires a non-empty account id (got {raw!r}).")
        if not all(ch.isalnum() or ch in "-_@." for ch in acct):
            raise ValueError(f"Lock gemini_account resource contains invalid characters (got {raw!r}).")
        canonical = f"gemini_account:{acct}"
        return canonical, "gemini_account", canonical
    raise ValueError(
        "Unsupported lock resource. Use 'foreground_input', 'clipboard', 'gemini_subagent_global', 'window:<hwnd>', 'browser:<scope>', 'browser_tab:<id>', 'gemini_account:<id>', or 'path:<absolute_path>'."
    )


@dataclass
class _LockWaiter:
    loop: asyncio.AbstractEventLoop
    event: asyncio.Event


@dataclass
class _MailWaiter:
    agent_id: str
    loop: asyncio.AbstractEventLoop
    event: asyncio.Event


@dataclass
class _TaskWaiter:
    task_ids: frozenset[str]
    mode: str
    loop: asyncio.AbstractEventLoop
    event: asyncio.Event


_TRANSIENT_SQLITE_OPEN_ERRORS = (
    "disk i/o error",
    "database is locked",
    "database is busy",
    "unable to open database file",
)
_SQLITE_OPEN_RETRY_DELAYS = (0.04, 0.08, 0.12, 0.16, 0.20, 0.25, 0.30)


def _is_transient_sqlite_open_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    return any(needle in msg for needle in _TRANSIENT_SQLITE_OPEN_ERRORS)


class CoordinationHub:
    """Thread-safe and asyncio-friendly SQLite WAL coordinator shared by all MCP transports."""

    def __init__(self, db_path: Path | None = None, *, worktrees_root: Path | None = None) -> None:
        self.db_path = (db_path or default_coordination_db_path()).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.worktree_manager = WorktreeManager(
            worktrees_root or default_worktrees_root(base_dir=self.db_path.parent),
        )
        self._lock = threading.RLock()
        self._conn = None
        for attempt in range(len(_SQLITE_OPEN_RETRY_DELAYS) + 1):
            conn: sqlite3.Connection | None = None
            try:
                conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                self._conn = conn
                self._init_schema()
                break
            except sqlite3.OperationalError as exc:
                self._conn = None
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                if _is_transient_sqlite_open_error(exc) and attempt < len(_SQLITE_OPEN_RETRY_DELAYS):
                    time.sleep(_SQLITE_OPEN_RETRY_DELAYS[attempt])
                    continue
                raise
            except Exception:
                self._conn = None
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                raise
        self._session_agents: dict[str, str] = {}
        self._lock_waiters: list[_LockWaiter] = []
        self._mail_waiters: list[_MailWaiter] = []
        self._task_waiters: list[_TaskWaiter] = []
        self._emergency_stopped = False
        self._swarm_paused = False
        # A pause belongs to the authenticated coordination principal and Agent
        # label that first set it. None means the local user owns the pause;
        # never expose the raw session/credential-generation key in summaries.
        self._swarm_pause_owner: tuple[str, str] | None = None
        self._reaped_agents: set[str] = set()
        self._writes_since_checkpoint = 0

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agents (
                    agent_id TEXT PRIMARY KEY,
                    client_type TEXT NOT NULL,
                    workspace TEXT,
                    capabilities_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    registered_at REAL NOT NULL,
                    last_heartbeat REAL NOT NULL,
                    ttl_s INTEGER NOT NULL,
                    expires_at REAL NOT NULL,
                    session_key TEXT
                );
                CREATE TABLE IF NOT EXISTS locks (
                    resource TEXT PRIMARY KEY,
                    norm_key TEXT NOT NULL,
                    lock_kind TEXT NOT NULL,
                    holder_agent_id TEXT NOT NULL,
                    owner_session TEXT,
                    implicit INTEGER NOT NULL DEFAULT 0,
                    acquired_at REAL NOT NULL,
                    renewed_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    from_agent TEXT NOT NULL,
                    to_agent TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    artifacts_json TEXT NOT NULL,
                    reply_to TEXT,
                    created_at REAL NOT NULL,
                    acked_by_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_locks_kind ON locks(lock_kind, expires_at);
                CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at);
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    assigned_to TEXT,
                    claimed_by TEXT,
                    depends_on_json TEXT NOT NULL,
                    repo_path TEXT,
                    worktree_mode TEXT NOT NULL DEFAULT 'none',
                    base_ref TEXT,
                    worktree_path TEXT,
                    branch_name TEXT,
                    summary TEXT NOT NULL DEFAULT '',
                    artifacts_json TEXT NOT NULL DEFAULT '[]',
                    result_json TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    started_at REAL,
                    completed_at REAL
                );
                CREATE TABLE IF NOT EXISTS task_worktrees (
                    task_id TEXT PRIMARY KEY,
                    repo_path TEXT NOT NULL,
                    worktree_path TEXT NOT NULL,
                    branch_name TEXT NOT NULL,
                    base_ref TEXT,
                    owner_agent_id TEXT,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    cleaned_at REAL
                );
                CREATE TABLE IF NOT EXISTS dispatch_runs (
                    run_id TEXT PRIMARY KEY,
                    task_id TEXT,
                    adapter TEXT NOT NULL,
                    agent_id TEXT,
                    created_by TEXT,
                    pid INTEGER,
                    cwd TEXT NOT NULL,
                    status TEXT NOT NULL,
                    exit_code INTEGER,
                    log_path TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    started_at REAL NOT NULL,
                    finished_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, updated_at);
                CREATE INDEX IF NOT EXISTS idx_dispatch_status ON dispatch_runs(status, started_at);
                """
            )
            self._conn.execute("CREATE TABLE IF NOT EXISTS agent_owners (agent_id TEXT PRIMARY KEY, owner_session TEXT NOT NULL)")
            self._conn.execute("INSERT OR IGNORE INTO agent_owners SELECT agent_id, session_key FROM agents WHERE session_key IS NOT NULL")
            self._migrate_legacy_session_ids_locked()
            self._migrate_tasks_schema_locked()
            if "owner" not in {row["name"] for row in self._conn.execute("PRAGMA table_info(dispatch_runs)")}:
                self._conn.execute("ALTER TABLE dispatch_runs ADD COLUMN owner TEXT")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_task_id, priority DESC, created_at ASC)"
            )
            # Clean any stale locks/offline state? Wait: preserve valid locks if another view exists,
            # just reap truly expired ones right away.
            self._cleanup_expired_locked(time.time())
            self._conn.commit()

    def _migrate_legacy_session_ids_locked(self) -> None:
        # Old pseudonymous Agent IDs exposed the actual SDK bearer capability.
        # Translate all known identity fields, preserving relationships.
        fields = {"agents": ("agent_id", "session_key"), "agent_owners": ("agent_id","owner_session"),
                  "locks": ("holder_agent_id","owner_session"), "messages": ("from_agent","to_agent"),
                  "tasks": ("created_by","assigned_to","claimed_by"),
                  "task_worktrees": ("owner_agent_id",), "dispatch_runs": ("created_by","agent_id")}
        for table, columns in fields.items():
            for column in columns:
                values = self._conn.execute(f"SELECT DISTINCT {column} FROM {table} WHERE {column} LIKE '%mcp:%'").fetchall()
                for row in values:
                    old = row[0]
                    match = re.fullmatch(r"(anon:)?mcp:([0-9a-fA-F]{32})", old or "")
                    if not match:
                        continue
                    new = (match[1] or "") + "mcp:" + sha256(match[2].encode()).hexdigest()
                    self._conn.execute(f"UPDATE {table} SET {column}=? WHERE {column}=?", (new,old))
                    if table == "messages":
                        self._conn.execute("UPDATE messages SET acked_by_json=replace(acked_by_json,?,?)", (old,new))

    def require_known_agent(self, agent_id: str) -> None:
        if not agent_id:
            return
        with self._lock:
            owner = self._conn.execute("SELECT 1 FROM agent_owners WHERE agent_id=?", (agent_id,)).fetchone()
            if owner is None:
                raise ValueError("Recipient or assignee must have a registered authenticated Agent identity.")

    def _migrate_tasks_schema_locked(self) -> None:
        existing = {row["name"] for row in self._conn.execute("PRAGMA table_info(tasks)").fetchall()}
        migrations = (
            ("priority", "INTEGER NOT NULL DEFAULT 0"),
            ("parent_task_id", "TEXT"),
            ("required_resources_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("retry_count", "INTEGER NOT NULL DEFAULT 0"),
            ("max_retries", "INTEGER NOT NULL DEFAULT 2"),
            ("last_error", "TEXT NOT NULL DEFAULT ''"),
            ("progress", "INTEGER NOT NULL DEFAULT 0"),
        )
        for column, ddl in migrations:
            if column not in existing:
                self._conn.execute(f"ALTER TABLE tasks ADD COLUMN {column} {ddl}")

    def close(self) -> None:
        with self._lock:
            self._notify_all_lock_waiters_locked()
            self._notify_all_task_waiters_locked()
            try:
                if not self._conn.in_transaction:
                    self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
            self._conn.close()

    @staticmethod
    def _protected_agent_session(session_key: str | None) -> bool:
        return isinstance(session_key, str) and session_key.startswith(("client:", "oauth-family:", "mcp:", "stdio:", "anonymous:"))

    def _verify_agent_owner_locked(self, session_key: str, agent_id: str, *, require_registered: bool = False) -> None:
        if not session_key or session_key.startswith("anonymous:"):
            raise ValueError("Anonymous requests cannot own coordination identities.")
        durable = self._conn.execute("SELECT owner_session FROM agent_owners WHERE agent_id = ?", (agent_id,)).fetchone()
        row = self._conn.execute("SELECT session_key, expires_at FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
        if ((durable and durable["owner_session"] != session_key) or
                (row and row["session_key"] != session_key)):
            # Old remote live identities must not inherit tasks/locks whose
            # schema has no independent claim epoch. Do not rotate IDs silently.
            pattern = r"(client:full-access-(?:oauth-|legacy-)?public_tunnel:[0-9a-f]{64}):[0-9a-f]{64}"
            current = re.fullmatch(pattern, session_key)
            prior_key = durable["owner_session"] if durable else row["session_key"]
            prior = re.fullmatch(pattern, prior_key or "")
            if current and prior and current.group(1) == prior.group(1):
                raise ValueError("Remote access was reopened. Register a new agent ID for this remote admission; previous task claims and locks cannot be inherited.")
            raise ValueError("The agent is registered to a different authenticated client. Register a different agent ID.")
        if require_registered and self._protected_agent_session(session_key) and (row is None or row["expires_at"] <= time.time()):
            raise ValueError("Register the agent ID in this authenticated client before using it.")
        if row is None:
            lock_owners = self._conn.execute(
                "SELECT DISTINCT owner_session FROM locks WHERE holder_agent_id = ? AND expires_at > ?",
                (agent_id, time.time()),
            ).fetchall()
            if any(lock["owner_session"] != session_key for lock in lock_owners):
                raise ValueError("The agent ID has active locks owned by a different authenticated client.")

    def _record_agent_owner_locked(self, session_key: str, agent_id: str) -> None:
        # Never release the identifier when a heartbeat expires or unregisters:
        # its old inbox/tasks/dispatch records still use the identifier.
        if agent_id.startswith("anon:"):
            raise ValueError("Reserved automatic Agent identifier.")
        self._verify_agent_owner_locked(session_key, agent_id)
        durable = self._conn.execute("SELECT 1 FROM agent_owners WHERE agent_id = ?", (agent_id,)).fetchone()
        if durable is None and self._protected_agent_session(session_key):
            # An old database may contain records for an already-expired
            # identifier whose real owner is unknown. Do not assign its history.
            history = self._conn.execute(
                "SELECT 1 FROM messages WHERE from_agent=? OR to_agent=? UNION ALL "
                "SELECT 1 FROM tasks WHERE created_by=? OR claimed_by=? OR assigned_to=? UNION ALL "
                "SELECT 1 FROM task_worktrees WHERE owner_agent_id=? UNION ALL "
                "SELECT 1 FROM dispatch_runs WHERE created_by=? OR agent_id=? LIMIT 1",
                (agent_id,)*8,
            ).fetchone()
            if history is not None:
                raise ValueError("An old Agent identifier has unverified ownership; choose a new identifier.")
        self._conn.execute("INSERT OR IGNORE INTO agent_owners(agent_id,owner_session) VALUES (?,?)", (agent_id,session_key))
        self._verify_agent_owner_locked(session_key, agent_id)

    def bind_session_agent(self, session_key: str, agent_id: str) -> None:
        with self._lock:
            self._verify_agent_owner_locked(session_key, agent_id, require_registered=self._protected_agent_session(session_key))
            self._session_agents[session_key] = agent_id

    def unbind_session(self, session_key: str) -> int:
        released = 0
        with self._lock:
            self._session_agents.pop(session_key, None)
            cur = self._conn.execute(
                "DELETE FROM locks WHERE owner_session = ? AND implicit = 1",
                (session_key,),
            )
            released = cur.rowcount or 0
            if released:
                self._conn.commit()
                self._notify_all_lock_waiters_locked()
        return released

    def resolve_agent_id(self, session_key: str, explicit_agent_id: str | None = None) -> str:
        with self._lock:
            explicit = explicit_agent_id.strip() if explicit_agent_id is not None else ""
            chosen = explicit or self._session_agents.get(session_key)
            if not chosen and self._protected_agent_session(session_key):
                rows = self._conn.execute("SELECT agent_id FROM agents WHERE session_key=? AND expires_at>?",
                                          (session_key,time.time())).fetchall()
                if len(rows) == 1:
                    chosen = rows[0]["agent_id"]
                    self._session_agents[session_key] = chosen
                elif len(rows) > 1:
                    raise ValueError("Choose one of this principal's registered Agent IDs explicitly.")
            if chosen:
                self._verify_agent_owner_locked(session_key, chosen, require_registered=bool(explicit))
                return chosen
            return f"anon:{session_key}"

    def _prune_history_locked(self) -> None:
        self._conn.execute(
            """
            DELETE FROM tasks
            WHERE status IN ('done', 'failed', 'canceled')
              AND id NOT IN (
                  SELECT parent_task_id FROM tasks
                  WHERE parent_task_id IS NOT NULL
                    AND status NOT IN ('done', 'failed', 'canceled')
              )
              AND id NOT IN (
                  SELECT id FROM tasks
                  WHERE status IN ('done', 'failed', 'canceled')
                  ORDER BY COALESCE(completed_at, updated_at) DESC
                  LIMIT ?
              )
              AND id NOT IN (
                  SELECT task_id FROM task_worktrees WHERE status IN ('active', 'cleaning')
              )
            """,
            (MAX_STORED_TERMINAL_TASKS,),
        )
        self._conn.execute(
            """
            DELETE FROM task_worktrees
            WHERE status NOT IN ('active', 'cleaning')
              AND task_id NOT IN (SELECT id FROM tasks)
            """
        )
        self._conn.execute(
            """
            DELETE FROM dispatch_runs
            WHERE status != 'running'
              AND run_id NOT IN (
                  SELECT run_id FROM dispatch_runs
                  WHERE status != 'running'
                  ORDER BY COALESCE(finished_at, started_at) DESC
                  LIMIT ?
              )
            """,
            (MAX_STORED_DISPATCH_RUNS,),
        )

    def _checkpoint_wal_locked(self, *, force: bool = False) -> None:
        if self._conn.in_transaction:
            return
        if not force and self._writes_since_checkpoint < _WAL_CHECKPOINT_INTERVAL_WRITES:
            return
        self._writes_since_checkpoint = 0
        try:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.OperationalError:
            pass

    def _cleanup_expired_locked(self, now: float) -> bool:
        """Must be called with self._lock held. Returns True if any lock was removed."""
        expired = [row["agent_id"] for row in self._conn.execute(
            "SELECT agent_id FROM agents WHERE expires_at <= ?", (now,),
        ).fetchall()]
        self._conn.execute("DELETE FROM agents WHERE expires_at <= ?", (now,))
        cur = self._conn.execute("DELETE FROM locks WHERE expires_at <= ?", (now,))
        lock_removed = (cur.rowcount or 0) > 0
        if expired:
            placeholders = ",".join("?" * len(expired))
            held = self._conn.execute(
                f"DELETE FROM locks WHERE holder_agent_id IN ({placeholders})",
                expired,
            )
            lock_removed = lock_removed or (held.rowcount or 0) > 0
            requeued = self._conn.execute(
                f"""
                UPDATE tasks
                SET status = 'pending',
                    assigned_to = CASE WHEN assigned_to = claimed_by THEN NULL ELSE assigned_to END,
                    claimed_by = NULL,
                    retry_count = retry_count + 1,
                    last_error = 'agent_offline',
                    updated_at = ?
                WHERE status IN ('claimed', 'in_progress')
                  AND claimed_by IN ({placeholders})
                  AND retry_count < max_retries
                """,
                (now, *expired),
            )
            failed = self._conn.execute(
                f"""
                UPDATE tasks
                SET status = 'failed',
                    last_error = 'agent_offline_max_retries',
                    completed_at = COALESCE(completed_at, ?),
                    updated_at = ?
                WHERE status IN ('claimed', 'in_progress')
                  AND claimed_by IN ({placeholders})
                  AND retry_count >= max_retries
                """,
                (now, now, *expired),
            )
            if (requeued.rowcount or 0) > 0 or (failed.rowcount or 0) > 0:
                self._notify_all_task_waiters_locked()
            self._reaped_agents.update(expired)
        cutoff = now - MESSAGE_RETENTION_SECONDS
        self._conn.execute("DELETE FROM messages WHERE created_at < ?", (cutoff,))
        self._conn.execute(
            """
            DELETE FROM messages
            WHERE id NOT IN (
                SELECT id FROM messages ORDER BY created_at DESC LIMIT ?
            )
            """,
            (MAX_STORED_MESSAGES,),
        )
        self._prune_history_locked()
        return lock_removed

    def cleanup_expired(self) -> None:
        with self._lock:
            lock_removed = self._cleanup_expired_locked(time.time())
            self._conn.commit()
            if lock_removed:
                self._notify_all_lock_waiters_locked()

    def _notify_all_lock_waiters_locked(self) -> None:
        for waiter in list(self._lock_waiters):
            try:
                waiter.loop.call_soon_threadsafe(waiter.event.set)
            except RuntimeError:
                pass

    def _notify_mail_waiters_locked(self, to_agent: str, from_agent: str) -> None:
        for waiter in list(self._mail_waiters):
            if to_agent == "all" and waiter.agent_id != from_agent:
                matches = True
            elif waiter.agent_id == to_agent:
                matches = True
            else:
                matches = False
            if matches:
                try:
                    waiter.loop.call_soon_threadsafe(waiter.event.set)
                except RuntimeError:
                    pass

    def _notify_task_waiters_locked(self, task_id: str) -> None:
        for waiter in list(self._task_waiters):
            if task_id in waiter.task_ids:
                try:
                    waiter.loop.call_soon_threadsafe(waiter.event.set)
                except RuntimeError:
                    pass

    def _notify_all_task_waiters_locked(self) -> None:
        for waiter in list(self._task_waiters):
            try:
                waiter.loop.call_soon_threadsafe(waiter.event.set)
            except RuntimeError:
                pass

    def set_emergency_stopped(self, stopped: bool) -> int:
        released = 0
        with self._lock:
            self._emergency_stopped = stopped
            if stopped:
                cur = self._conn.execute("DELETE FROM locks")
                released = cur.rowcount or 0
                self._conn.commit()
            self._notify_all_lock_waiters_locked()
        return released

    def is_swarm_paused(self) -> bool:
        with self._lock:
            return self._swarm_paused

    def set_swarm_paused(self, paused: bool) -> dict[str, Any]:
        """Local-admin control only. May take ownership or clear any pause."""
        with self._lock:
            self._swarm_paused = bool(paused)
            self._swarm_pause_owner = None
            return self.summary()

    def set_agent_swarm_paused(self, paused: bool, *, agent_id: str, session_key: str,
                               verify=None) -> dict[str, Any]:
        """An Agent can pause globally, but cannot undo another owner's pause.

        Repeated pause calls are idempotent and never transfer ownership. A
        local admin pause supersedes an Agent pause; local admin resume can
        always clear it. Emergency-stop state is completely independent.
        """
        with self._lock:
            if verify is not None:
                verify()
            if agent_id.startswith("anon:") and agent_id != f"anon:{session_key}":
                raise ValueError("Unknown coordination identity.")
            self._verify_agent_owner_locked(session_key, agent_id, require_registered=not agent_id.startswith("anon:"))
            actor = (session_key, agent_id)
            if self._swarm_paused and self._swarm_pause_owner != actor:
                if paused:
                    return {"ok": True, "changed": False, "swarm_paused": True,
                            "can_resume_swarm": False, "coordination": self.summary()}
                return {"ok": False, "changed": False, "swarm_paused": True,
                        "can_resume_swarm": False, "error_code": "SWARM_PAUSE_NOT_OWNER",
                        "reason": "Only the authenticated pause owner or local administrator may resume swarm dispatch.",
                        "coordination": self.summary()}
            changed = self._swarm_paused != bool(paused)
            if changed:
                if verify is not None:
                    verify()
                with remote_commit_guard():
                    self._swarm_paused = bool(paused)
                    self._swarm_pause_owner = actor if paused else None
            return {"ok": True, "changed": changed, "swarm_paused": self._swarm_paused,
                    "can_resume_swarm": self._swarm_paused and self._swarm_pause_owner == actor,
                    "coordination": self.summary()}

    def is_agent_active(self, agent_id: str) -> bool:
        """Return True if agent_id is currently registered and not expired."""
        if not agent_id:
            return False
        now = time.time()
        with self._lock:
            self._cleanup_expired_locked(now)
            self._conn.commit()
            row = self._conn.execute(
                "SELECT 1 FROM agents WHERE agent_id = ? AND expires_at > ?",
                (agent_id, now),
            ).fetchone()
            return row is not None

    def take_reaped_agents(self) -> list[str]:
        """Return the agent ids whose heartbeat expired since the last call."""
        with self._lock:
            reaped = sorted(self._reaped_agents)
            self._reaped_agents.clear()
            return reaped

    @contextmanager
    def _mutation(self):
        # Acquire the local hub lock and SQLite's write reservation BEFORE
        # entering the epoch guard; never hold the token store while waiting
        # on another process's SQLite writer. Local callers keep their path.
        with self._lock:
            if commit_capability.get() is None:
                yield
                return
            if self._conn.in_transaction:
                raise RuntimeError("Unexpected open coordination transaction")
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                with remote_commit_guard():
                    yield
            finally:
                if self._conn.in_transaction:
                    self._conn.rollback()

    def register_agent(
        self,
        *,
        action: str,
        session_key: str,
        agent_id: str | None = None,
        client_type: str = "other",
        workspace: str | None = None,
        capabilities: list[str] | None = None,
        ttl_s: int = DEFAULT_AGENT_TTL_SECONDS,
    ) -> dict[str, Any]:
        now = time.time()
        ttl = max(10, min(int(ttl_s), 3600))
        ctype = (client_type or "other").strip().lower()
        if ctype not in SUPPORTED_CLIENT_TYPES:
            raise ValueError(f"Unsupported client_type: {client_type!r}")
        caps = [str(item) for item in (capabilities or []) if str(item).strip()]

        with self._mutation():
            lock_removed = self._cleanup_expired_locked(now)
            if action == "list":
                rows = self._conn.execute(
                    "SELECT agent_id, client_type, workspace, capabilities_json, status, registered_at, last_heartbeat, ttl_s, expires_at "
                    "FROM agents ORDER BY last_heartbeat DESC"
                ).fetchall()
                self._conn.commit()
                if lock_removed:
                    self._notify_all_lock_waiters_locked()
                agents = [
                    {
                        "agent_id": row["agent_id"],
                        "client_type": row["client_type"],
                        "workspace": row["workspace"],
                        "capabilities": json.loads(row["capabilities_json"]),
                        "status": row["status"],
                        "registered_at": row["registered_at"],
                        "last_heartbeat": row["last_heartbeat"],
                        "expires_in_s": round(max(0.0, row["expires_at"] - now), 2),
                    }
                    for row in rows
                ]
                return {"ok": True, "agents": agents, "count": len(agents)}

            if action in {"register", "heartbeat", "unregister"}:
                explicit = agent_id.strip() if agent_id is not None else ""
                chosen_id = (explicit or f"{ctype}-{secrets.token_hex(4)}" if action == "register"
                             else explicit or self._session_agents.get(session_key) or f"anon:{session_key}")
                try:
                    # Cleanup has acquired the SQLite write transaction; verify
                    # ownership before any UPSERT, heartbeat or delete.
                    self._verify_agent_owner_locked(session_key, chosen_id)
                    if action in {"register", "heartbeat"}:
                        self._record_agent_owner_locked(session_key, chosen_id)
                    elif chosen_id.startswith("anon:") and chosen_id != f"anon:{session_key}":
                        raise ValueError("Reserved Agent identity.")
                except ValueError:
                    self._conn.commit()
                    if lock_removed:
                        self._notify_all_lock_waiters_locked()
                    raise

            if action == "register":
                expires_at = now + ttl
                self._conn.execute(
                    """
                    INSERT INTO agents (agent_id, client_type, workspace, capabilities_json, status, registered_at, last_heartbeat, ttl_s, expires_at, session_key)
                    VALUES (?, ?, ?, ?, 'online', ?, ?, ?, ?, ?)
                    ON CONFLICT(agent_id) DO UPDATE SET
                        client_type=excluded.client_type,
                        workspace=COALESCE(excluded.workspace, agents.workspace),
                        capabilities_json=excluded.capabilities_json,
                        status='online',
                        last_heartbeat=excluded.last_heartbeat,
                        ttl_s=excluded.ttl_s,
                        expires_at=excluded.expires_at,
                        session_key=excluded.session_key
                    """,
                    (chosen_id, ctype, workspace, json.dumps(caps, ensure_ascii=False), now, now, ttl, expires_at, session_key),
                )
                self._session_agents[session_key] = chosen_id
                self._conn.commit()
                if lock_removed:
                    self._notify_all_lock_waiters_locked()
                return {
                    "ok": True,
                    "agent_id": chosen_id,
                    "client_type": ctype,
                    "workspace": workspace,
                    "capabilities": caps,
                    "status": "online",
                    "ttl_s": ttl,
                }

            if action == "heartbeat":
                expires_at = now + ttl
                cur = self._conn.execute(
                    "UPDATE agents SET last_heartbeat = ?, ttl_s = ?, expires_at = ?, status = 'online', session_key = ? WHERE agent_id = ?",
                    (now, ttl, expires_at, session_key, chosen_id),
                )
                if cur.rowcount == 0:
                    self._conn.execute(
                        """
                        INSERT INTO agents (agent_id, client_type, workspace, capabilities_json, status, registered_at, last_heartbeat, ttl_s, expires_at, session_key)
                        VALUES (?, ?, ?, ?, 'online', ?, ?, ?, ?, ?)
                        """,
                        (chosen_id, ctype, workspace, json.dumps(caps, ensure_ascii=False), now, now, ttl, expires_at, session_key),
                    )
                self._session_agents[session_key] = chosen_id
                self._conn.commit()
                if lock_removed:
                    self._notify_all_lock_waiters_locked()
                return {"ok": True, "agent_id": chosen_id, "status": "online", "ttl_s": ttl, "expires_in_s": float(ttl)}

            if action == "unregister":
                self._conn.execute("DELETE FROM agents WHERE agent_id = ?", (chosen_id,))
                del_locks = self._conn.execute("DELETE FROM locks WHERE holder_agent_id = ?", (chosen_id,))
                if self._session_agents.get(session_key) == chosen_id:
                    self._session_agents.pop(session_key, None)
                released = del_locks.rowcount or 0
                self._conn.commit()
                if lock_removed or released > 0:
                    self._notify_all_lock_waiters_locked()
                return {"ok": True, "agent_id": chosen_id, "unregistered": True, "released_locks": released}

            raise ValueError(f"Unsupported agent_register action: {action!r}")

    def _find_conflicting_locks_locked(
        self,
        *,
        resource: str,
        lock_kind: str,
        norm_key: str,
        agent_id: str,
    ) -> list[sqlite3.Row]:
        if lock_kind == "path":
            rows = self._conn.execute(
                "SELECT * FROM locks WHERE lock_kind = 'path' AND holder_agent_id != ?",
                (agent_id,),
            ).fetchall()
            return [row for row in rows if paths_conflict(norm_key, row["norm_key"])]
        rows = self._conn.execute(
            "SELECT * FROM locks WHERE resource = ? AND holder_agent_id != ?",
            (resource, agent_id),
        ).fetchall()
        return list(rows)

    def try_acquire_lock(
        self,
        *,
        resource: str,
        agent_id: str,
        session_key: str,
        ttl_s: int = DEFAULT_LOCK_TTL_SECONDS,
        implicit: bool = False,
    ) -> dict[str, Any]:
        canonical, lock_kind, norm_key = parse_lock_resource(resource)
        ttl = max(1, min(int(ttl_s), MAX_LOCK_TTL_SECONDS))
        now = time.time()

        with self._mutation():
            lock_removed = self._cleanup_expired_locked(now)
            try:
                self._verify_agent_owner_locked(session_key, agent_id)
            except ValueError:
                self._conn.commit()
                if lock_removed:
                    self._notify_all_lock_waiters_locked()
                raise
            if self._emergency_stopped:
                self._conn.commit()
                if lock_removed:
                    self._notify_all_lock_waiters_locked()
                return {
                    "ok": False,
                    "acquired": False,
                    "error_code": "EMERGENCY_STOP",
                    "resource": canonical,
                    "holder_agent_id": None,
                    "expires_in_s": 0.0,
                    "reason": "Emergency stop is active; coordination locks are frozen until restart.",
                }

            if lock_kind == "path":
                cleaning = self._conn.execute("SELECT worktree_path FROM task_worktrees WHERE status='cleaning'").fetchall()
                if any(paths_conflict(norm_key, normalize_windows_path(row["worktree_path"])[1]) for row in cleaning):
                    self._conn.commit()
                    return {"ok": False, "acquired": False, "error_code": "WORKTREE_CLEANUP_PENDING",
                            "resource": canonical, "reason": "Verified worktree cleanup is in progress."}
            conflicts = self._find_conflicting_locks_locked(
                resource=canonical, lock_kind=lock_kind, norm_key=norm_key, agent_id=agent_id,
            )
            if conflicts:
                blocker = min(conflicts, key=lambda r: r["expires_at"])
                expires_in = round(max(0.0, blocker["expires_at"] - now), 2)
                self._conn.commit()
                if lock_removed:
                    self._notify_all_lock_waiters_locked()
                return {
                    "ok": False,
                    "acquired": False,
                    "error_code": "LOCK_HELD",
                    "resource": canonical,
                    "conflicting_resource": blocker["resource"],
                    "holder_agent_id": blocker["holder_agent_id"],
                    "expires_in_s": expires_in,
                    "reason": (
                        f"Resource {canonical} conflicts with active lock {blocker['resource']} "
                        f"held by {blocker['holder_agent_id']} (expires in {expires_in}s)."
                    ),
                }

            existing = self._conn.execute("SELECT * FROM locks WHERE resource = ?", (canonical,)).fetchone()
            effective_implicit = int(implicit and (existing is None or bool(existing["implicit"])))
            expires_at = now + ttl
            if implicit and existing is not None and not existing["implicit"]:
                expires_at = max(float(existing["expires_at"]), expires_at)
            if existing is not None:
                self._conn.execute(
                    "UPDATE locks SET renewed_at = ?, expires_at = ?, owner_session = ?, implicit = ? WHERE resource = ?",
                    (now, expires_at, session_key, effective_implicit, canonical),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO locks (resource, norm_key, lock_kind, holder_agent_id, owner_session, implicit, acquired_at, renewed_at, expires_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (canonical, norm_key, lock_kind, agent_id, session_key, effective_implicit, now, now, expires_at),
                )
            self._conn.commit()
            if lock_removed:
                self._notify_all_lock_waiters_locked()
            return {
                "ok": True,
                "acquired": True,
                "resource": canonical,
                "holder_agent_id": agent_id,
                "ttl_s": ttl,
                "expires_in_s": float(ttl),
            }

    async def acquire_lock_async(
        self,
        *,
        resource: str,
        agent_id: str,
        session_key: str,
        ttl_s: int = DEFAULT_LOCK_TTL_SECONDS,
        wait_timeout_s: float = 0.0,
        verify=None,
    ) -> dict[str, Any]:
        def attempt():
            if verify is not None:
                verify()
            result = self.try_acquire_lock(resource=resource, agent_id=agent_id, session_key=session_key, ttl_s=ttl_s)
            if verify is not None:
                try:
                    verify()
                except Exception:
                    if result.get("acquired") and commit_capability.get() is None:
                        self.release_lock(resource=resource, agent_id=agent_id)
                    raise
            return result
        wait_budget = max(0.0, min(float(wait_timeout_s or 0.0), MAX_LOCK_WAIT_SECONDS))
        result = await asyncio.to_thread(attempt)
        if result["ok"] or wait_budget <= 0.0 or result.get("error_code") == "EMERGENCY_STOP":
            return result

        loop = asyncio.get_running_loop()
        deadline = time.monotonic() + wait_budget
        while True:
            event = asyncio.Event()
            waiter = _LockWaiter(loop=loop, event=event)
            with self._lock:
                self._lock_waiters.append(waiter)
            try:
                # Re-check immediately after registering waiter to prevent missed notifications.
                result = await asyncio.to_thread(attempt)
                if result["ok"] or result.get("error_code") == "EMERGENCY_STOP":
                    return result
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return result
                conflict_expiry = max(0.05, float(result.get("expires_in_s") or remaining))
                sleep_slice = min(remaining, conflict_expiry)
                try:
                    await asyncio.wait_for(event.wait(), timeout=sleep_slice)
                except asyncio.TimeoutError:
                    pass
            finally:
                with self._lock:
                    if waiter in self._lock_waiters:
                        self._lock_waiters.remove(waiter)
            result = await asyncio.to_thread(attempt)
            if result["ok"] or result.get("error_code") == "EMERGENCY_STOP" or time.monotonic() >= deadline:
                return result

    def renew_lock(self, *, resource: str, agent_id: str, ttl_s: int = DEFAULT_LOCK_TTL_SECONDS) -> dict[str, Any]:
        canonical, _, _ = parse_lock_resource(resource)
        ttl = max(1, min(int(ttl_s), MAX_LOCK_TTL_SECONDS))
        now = time.time()
        with self._mutation():
            lock_removed = self._cleanup_expired_locked(now)
            if self._emergency_stopped:
                self._conn.commit()
                if lock_removed:
                    self._notify_all_lock_waiters_locked()
                return {
                    "ok": False,
                    "renewed": False,
                    "error_code": "EMERGENCY_STOP",
                    "resource": canonical,
                    "holder_agent_id": None,
                    "expires_in_s": 0.0,
                    "reason": "Emergency stop is active.",
                }
            row = self._conn.execute("SELECT * FROM locks WHERE resource = ?", (canonical,)).fetchone()
            if row is None:
                self._conn.commit()
                if lock_removed:
                    self._notify_all_lock_waiters_locked()
                return {
                    "ok": False,
                    "renewed": False,
                    "error_code": "LOCK_NOT_FOUND",
                    "resource": canonical,
                    "holder_agent_id": None,
                    "expires_in_s": 0.0,
                    "reason": f"No active lock exists for {canonical}.",
                }
            if row["holder_agent_id"] != agent_id:
                expires_in = round(max(0.0, row["expires_at"] - now), 2)
                self._conn.commit()
                return {
                    "ok": False,
                    "renewed": False,
                    "error_code": "LOCK_HELD",
                    "resource": canonical,
                    "holder_agent_id": row["holder_agent_id"],
                    "expires_in_s": expires_in,
                    "reason": f"Resource {canonical} is held by {row['holder_agent_id']}.",
                }
            self._conn.execute(
                "UPDATE locks SET renewed_at = ?, expires_at = ? WHERE resource = ?",
                (now, now + ttl, canonical),
            )
            self._conn.commit()
            return {
                "ok": True,
                "renewed": True,
                "resource": canonical,
                "holder_agent_id": agent_id,
                "ttl_s": ttl,
                "expires_in_s": float(ttl),
            }

    def release_lock(self, *, resource: str, agent_id: str) -> dict[str, Any]:
        canonical, _, _ = parse_lock_resource(resource)
        now = time.time()
        with self._mutation():
            lock_removed = self._cleanup_expired_locked(now)
            row = self._conn.execute("SELECT * FROM locks WHERE resource = ?", (canonical,)).fetchone()
            if row is None:
                self._conn.commit()
                if lock_removed:
                    self._notify_all_lock_waiters_locked()
                return {"ok": True, "released": False, "resource": canonical}
            if row["holder_agent_id"] != agent_id:
                expires_in = round(max(0.0, row["expires_at"] - now), 2)
                self._conn.commit()
                return {
                    "ok": False,
                    "released": False,
                    "error_code": "LOCK_HELD",
                    "resource": canonical,
                    "holder_agent_id": row["holder_agent_id"],
                    "expires_in_s": expires_in,
                    "reason": f"Only holder {row['holder_agent_id']} may release {canonical}.",
                }
            self._conn.execute("DELETE FROM locks WHERE resource = ?", (canonical,))
            self._conn.commit()
            self._notify_all_lock_waiters_locked()
            return {"ok": True, "released": True, "resource": canonical, "holder_agent_id": agent_id}

    def deliver_foreground(self, owner: str, session: str, deliver):
        """Keep another client from taking the lease between the last check and one input batch."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "UPDATE locks SET renewed_at = ? WHERE resource = 'foreground_input' "
                "AND holder_agent_id = ? AND owner_session = ? AND expires_at > ? RETURNING expires_at",
                (time.time(), owner, session, time.time()),
            ).fetchone()
            if not row or row[0] <= time.time() or self._emergency_stopped:
                raise PermissionError("The foreground lease is no longer owned by this session.")
            return deliver()

    def release_implicit_locks(self, agent_id: str | None = None, *, resource: str = "foreground_input") -> int:
        now = time.time()
        with self._lock:
            self._cleanup_expired_locked(now)
            if agent_id is None:
                cur = self._conn.execute("DELETE FROM locks WHERE resource = ? AND implicit = 1", (resource,))
            else:
                cur = self._conn.execute(
                    "DELETE FROM locks WHERE resource = ? AND holder_agent_id = ? AND implicit = 1",
                    (resource, agent_id),
                )
            removed = cur.rowcount or 0
            self._conn.commit()
            if removed:
                self._notify_all_lock_waiters_locked()
            return removed

    def release_all_locks(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM locks")
            removed = cur.rowcount or 0
            self._conn.commit()
            self._notify_all_lock_waiters_locked()
            return removed

    def lock_status(self, *, resource: str | None = None) -> dict[str, Any]:
        """Return a short read-only snapshot of active non-expired locks without write contention."""
        now = time.time()
        parsed = parse_lock_resource(resource) if resource else None
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM locks WHERE expires_at > ? ORDER BY acquired_at ASC",
                (now,),
            ).fetchall()
        if parsed is not None:
            canonical, lock_kind, norm_key = parsed
            matches = [
                self._serialize_lock(row, now)
                for row in rows
                if row["resource"] == canonical
                or (lock_kind == "path" and row["lock_kind"] == "path" and paths_conflict(norm_key, row["norm_key"]))
            ]
            return {"ok": True, "resource": canonical, "locks": matches, "count": len(matches)}
        locks = [self._serialize_lock(row, now) for row in rows]
        return {"ok": True, "locks": locks, "count": len(locks)}

    @staticmethod
    def _serialize_lock(row: sqlite3.Row, now: float) -> dict[str, Any]:
        return {
            "resource": row["resource"],
            "lock_kind": row["lock_kind"],
            "holder_agent_id": row["holder_agent_id"],
            "implicit": bool(row["implicit"]),
            "acquired_at": row["acquired_at"],
            "expires_in_s": round(max(0.0, row["expires_at"] - now), 2),
        }

    def send_mail(
        self,
        *,
        from_agent: str,
        to_agent: str,
        subject: str,
        body: str,
        artifacts: list[str] | None = None,
        reply_to: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        target = (to_agent or "").strip()
        if not target:
            raise ValueError("to_agent must not be empty.")
        msg_id = f"msg-{secrets.token_hex(8)}"
        clean_artifacts = [str(item) for item in (artifacts or []) if str(item).strip()]
        with self._mutation():
            self._conn.execute(
                """
                INSERT INTO messages (id, from_agent, to_agent, subject, body, artifacts_json, reply_to, created_at, acked_by_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]')
                """,
                (
                    msg_id,
                    from_agent,
                    target,
                    subject,
                    body,
                    json.dumps(clean_artifacts, ensure_ascii=False),
                    reply_to,
                    now,
                ),
            )
            self._cleanup_expired_locked(now)
            self._conn.commit()
            self._notify_mail_waiters_locked(target, from_agent)
        return {
            "ok": True,
            "message_id": msg_id,
            "from_agent": from_agent,
            "to_agent": target,
            "subject": subject,
            "created_at": now,
        }

    def list_inbox(
        self,
        *,
        agent_id: str,
        include_acked: bool = False,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        now = time.time()
        cap = max(1, min(int(limit), 200))
        with self._lock:
            self._cleanup_expired_locked(now)
            rows = self._conn.execute(
                """
                SELECT * FROM messages
                WHERE to_agent = ? OR (to_agent = 'all' AND from_agent != ?)
                ORDER BY created_at ASC
                """,
                (agent_id, agent_id),
            ).fetchall()
            self._conn.commit()

        results: list[dict[str, Any]] = []
        for row in rows:
            acked_by = json.loads(row["acked_by_json"])
            acked = agent_id in acked_by
            if acked and not include_acked:
                continue
            results.append(
                {
                    "id": row["id"],
                    "from_agent": row["from_agent"],
                    "to_agent": row["to_agent"],
                    "subject": row["subject"],
                    "body": row["body"],
                    "artifacts": json.loads(row["artifacts_json"]),
                    "reply_to": row["reply_to"],
                    "created_at": row["created_at"],
                    "acked": acked,
                }
            )
        if len(results) > cap:
            return results[-cap:]
        return results

    def ack_mail(self, *, agent_id: str, message_ids: list[str]) -> dict[str, Any]:
        ids = [str(item).strip() for item in message_ids if str(item).strip()]
        if not ids:
            return {"ok": True, "acked_count": 0}
        acked_count = 0
        with self._mutation():
            for msg_id in ids:
                row = self._conn.execute("SELECT acked_by_json FROM messages WHERE id = ?", (msg_id,)).fetchone()
                if row is None:
                    continue
                acked_by = json.loads(row["acked_by_json"])
                if agent_id not in acked_by:
                    acked_by.append(agent_id)
                    self._conn.execute(
                        "UPDATE messages SET acked_by_json = ? WHERE id = ?",
                        (json.dumps(acked_by, ensure_ascii=False), msg_id),
                    )
                    acked_count += 1
            self._conn.commit()
        return {"ok": True, "acked_count": acked_count, "agent_id": agent_id}

    async def wait_mail_async(
        self,
        *,
        agent_id: str,
        timeout_s: float = DEFAULT_MAIL_WAIT_SECONDS,
        limit: int = 50,
    ) -> dict[str, Any]:
        budget = max(0.1, min(float(timeout_s), MAX_MAIL_WAIT_SECONDS))
        messages = self.list_inbox(agent_id=agent_id, include_acked=False, limit=limit)
        if messages:
            return {"ok": True, "messages": messages, "count": len(messages), "timed_out": False}

        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        waiter = _MailWaiter(agent_id=agent_id, loop=loop, event=event)
        with self._lock:
            self._mail_waiters.append(waiter)
        try:
            # Re-check under waiter registration to guarantee zero missed notifications.
            messages = self.list_inbox(agent_id=agent_id, include_acked=False, limit=limit)
            if messages:
                return {"ok": True, "messages": messages, "count": len(messages), "timed_out": False}
            try:
                await asyncio.wait_for(event.wait(), timeout=budget)
                timed_out = False
            except asyncio.TimeoutError:
                timed_out = True
        finally:
            with self._lock:
                if waiter in self._mail_waiters:
                    self._mail_waiters.remove(waiter)
        messages = self.list_inbox(agent_id=agent_id, include_acked=False, limit=limit)
        return {
            "ok": True,
            "messages": messages,
            "count": len(messages),
            "timed_out": timed_out and not messages,
        }

    def release_agent_locks(self, agent_id: str) -> int:
        now = time.time()
        with self._lock:
            self._cleanup_expired_locked(now)
            cur = self._conn.execute("DELETE FROM locks WHERE holder_agent_id = ?", (agent_id,))
            removed = cur.rowcount or 0
            self._conn.commit()
            if removed:
                self._notify_all_lock_waiters_locked()
            return removed

    @staticmethod
    def _serialize_task(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        req_json = row["required_resources_json"] if "required_resources_json" in keys else "[]"
        return {
            "task_id": row["id"],
            "title": row["title"],
            "description": row["description"],
            "status": row["status"],
            "created_by": row["created_by"],
            "assigned_to": row["assigned_to"],
            "claimed_by": row["claimed_by"],
            "depends_on": json.loads(row["depends_on_json"]),
            "priority": int(row["priority"]) if "priority" in keys else 0,
            "parent_task_id": row["parent_task_id"] if "parent_task_id" in keys else None,
            "required_resources": json.loads(req_json) if req_json else [],
            "retry_count": int(row["retry_count"]) if "retry_count" in keys else 0,
            "max_retries": int(row["max_retries"]) if "max_retries" in keys else 2,
            "last_error": str(row["last_error"]) if "last_error" in keys and row["last_error"] is not None else "",
            "progress": int(row["progress"]) if "progress" in keys else 0,
            "repo_path": row["repo_path"],
            "worktree_mode": row["worktree_mode"],
            "base_ref": row["base_ref"],
            "worktree_path": row["worktree_path"],
            "branch_name": row["branch_name"],
            "summary": row["summary"],
            "artifacts": json.loads(row["artifacts_json"]),
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
        }

    def _blocking_deps_locked(self, depends_on: list[str]) -> list[str]:
        if not depends_on:
            return []
        placeholders = ",".join("?" for _ in depends_on)
        rows = self._conn.execute(
            f"SELECT id, status FROM tasks WHERE id IN ({placeholders})",
            tuple(depends_on),
        ).fetchall()
        statuses = {row["id"]: row["status"] for row in rows}
        return [dep for dep in depends_on if statuses.get(dep) != "done"]

    def check_task_ready(self, task_id: str) -> tuple[bool, list[str], dict[str, Any] | None]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return False, [], None
            deps = json.loads(row["depends_on_json"])
            blocking = self._blocking_deps_locked(deps)
            return len(blocking) == 0, blocking, self._serialize_task(row)

    def create_task(
        self,
        *,
        title: str,
        created_by: str,
        description: str = "",
        assigned_to: str | None = None,
        depends_on: list[str] | None = None,
        repo_path: str | None = None,
        worktree_mode: str = "none",
        base_ref: str | None = None,
        priority: int = 0,
        parent_task_id: str | None = None,
        required_resources: list[str] | None = None,
        max_retries: int = 2,
    ) -> dict[str, Any]:
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Task title must not be empty.")
        wt_mode = (worktree_mode or "none").strip().lower()
        if wt_mode not in {"none", "auto"}:
            raise ValueError("worktree_mode must be 'none' or 'auto'.")
        clean_base_ref = validate_base_ref(base_ref)
        clean_repo: str | None = None
        if wt_mode == "auto":
            if not repo_path:
                raise ValueError("repo_path is required when worktree_mode='auto'.")
            clean_repo = str(validate_repo_path(repo_path, worktrees_root=self.worktree_manager.worktrees_root))
        elif repo_path and repo_path.strip():
            clean_repo = str(Path(repo_path.strip()).expanduser().resolve())

        deps: list[str] = []
        for item in depends_on or []:
            text = str(item).strip()
            if text and text not in deps:
                deps.append(text)

        clean_resources: list[str] = []
        for item in required_resources or []:
            canonical, _, _ = parse_lock_resource(str(item))
            if canonical not in clean_resources:
                clean_resources.append(canonical)

        clean_priority = max(-100, min(int(priority), 100))
        clean_max_retries = max(0, min(int(max_retries), 10))
        clean_parent = parent_task_id.strip() if parent_task_id and parent_task_id.strip() else None

        now = time.time()
        task_id = f"task-{secrets.token_hex(6)}"
        with self._mutation():
            if clean_parent:
                parent_row = self._conn.execute("SELECT id FROM tasks WHERE id = ?", (clean_parent,)).fetchone()
                if parent_row is None:
                    raise ValueError(f"Unknown parent_task_id: {clean_parent}")
            if deps:
                placeholders = ",".join("?" for _ in deps)
                found = {
                    row["id"]
                    for row in self._conn.execute(
                        f"SELECT id FROM tasks WHERE id IN ({placeholders})", tuple(deps),
                    ).fetchall()
                }
                missing = [d for d in deps if d not in found]
                if missing:
                    raise ValueError(f"Unknown dependency task_id(s): {', '.join(missing)}")
            self._conn.execute(
                """
                INSERT INTO tasks (
                    id, title, description, status, created_by, assigned_to, claimed_by,
                    depends_on_json, priority, parent_task_id, required_resources_json,
                    retry_count, max_retries, last_error, progress,
                    repo_path, worktree_mode, base_ref, worktree_path, branch_name,
                    summary, artifacts_json, result_json, created_at, updated_at, started_at, completed_at
                )
                VALUES (?, ?, ?, 'pending', ?, ?, NULL, ?, ?, ?, ?, 0, ?, '', 0, ?, ?, ?, NULL, NULL, '', '[]', NULL, ?, ?, NULL, NULL)
                """,
                (
                    task_id,
                    clean_title,
                    description or "",
                    created_by,
                    assigned_to.strip() if assigned_to and assigned_to.strip() else None,
                    json.dumps(deps, ensure_ascii=False),
                    clean_priority,
                    clean_parent,
                    json.dumps(clean_resources, ensure_ascii=False),
                    clean_max_retries,
                    clean_repo,
                    wt_mode,
                    clean_base_ref,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        assert row is not None
        return {"ok": True, "task": self._serialize_task(row)}

    def split_tasks(
        self,
        *,
        created_by: str,
        subtasks: list[dict[str, Any]],
        parent_task_id: str | None = None,
        parent_title: str | None = None,
        parent_description: str = "",
    ) -> dict[str, Any]:
        if not subtasks:
            raise ValueError("subtasks must contain at least one item.")
        parent_task: dict[str, Any] | None = None
        resolved_parent_id = parent_task_id.strip() if parent_task_id and parent_task_id.strip() else None
        if resolved_parent_id is None:
            title = (parent_title or "").strip()
            if not title:
                raise ValueError("parent_title is required when parent_task_id is omitted.")
            parent_res = self.create_task(
                title=title,
                description=parent_description,
                created_by=created_by,
            )
            parent_task = parent_res["task"]
            resolved_parent_id = parent_task["task_id"]
        else:
            existing = self.get_task(task_id=resolved_parent_id)
            if not existing.get("ok"):
                return existing
            parent_task = existing["task"]

        created_children: list[dict[str, Any]] = []
        for entry in subtasks:
            if not isinstance(entry, dict):
                raise ValueError("Each subtask entry must be an object.")
            sub_res = self.create_task(
                title=str(entry.get("title") or ""),
                description=str(entry.get("description") or ""),
                created_by=created_by,
                assigned_to=entry.get("assigned_to"),
                depends_on=entry.get("depends_on"),
                repo_path=entry.get("repo_path"),
                worktree_mode=str(entry.get("worktree_mode") or "none"),
                base_ref=entry.get("base_ref"),
                priority=int(entry.get("priority", 0)),
                parent_task_id=resolved_parent_id,
                required_resources=entry.get("required_resources"),
                max_retries=int(entry.get("max_retries", 2)),
            )
            created_children.append(sub_res["task"])
        return {
            "ok": True,
            "parent_task": parent_task,
            "subtasks": created_children,
            "count": len(created_children),
        }

    @staticmethod
    def _may_view_task(row, viewer):
        # An unassigned pending task is the intentionally shared work queue.
        # Assigned/claimed/completed work is visible only to participants.
        return (viewer is None or viewer in {row["created_by"], row["assigned_to"], row["claimed_by"]}
                or (row["status"] == "pending" and row["assigned_to"] is None and row["claimed_by"] is None))

    def get_task(self, *, task_id: str, viewer=None) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None or not self._may_view_task(row, viewer):
                return {
                    "ok": False,
                    "error_code": "TASK_NOT_FOUND",
                    "task_id": task_id,
                    "reason": f"Task {task_id!r} does not exist.",
                }
            return {"ok": True, "task": self._serialize_task(row)}

    def list_tasks(
        self,
        *,
        status: str | None = None,
        assigned_to: str | None = None,
        claimed_by: str | None = None,
        parent_task_id: str | None = None,
        prefix: str | None = None,
        limit: int = 50,
        viewer=None,
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if viewer is not None:
            clauses.append("(created_by=? OR assigned_to=? OR claimed_by=? OR (status='pending' AND assigned_to IS NULL AND claimed_by IS NULL))")
            params.extend((viewer,viewer,viewer))
        if status:
            if status not in TASK_STATUSES:
                raise ValueError(f"Unsupported task status filter: {status!r}")
            clauses.append("status = ?")
            params.append(status)
        if assigned_to:
            clauses.append("assigned_to = ?")
            params.append(assigned_to)
        if claimed_by:
            clauses.append("claimed_by = ?")
            params.append(claimed_by)
        if parent_task_id:
            clauses.append("parent_task_id = ?")
            params.append(parent_task_id)
        if prefix:
            clauses.append("(id LIKE ? OR title LIKE ?)")
            like = f"{prefix}%"
            params.extend([like, f"%{prefix}%"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cap = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM tasks {where} ORDER BY priority DESC, created_at ASC LIMIT ?",
                (*params, cap),
            ).fetchall()
        tasks = [self._serialize_task(r) for r in rows]
        return {"ok": True, "tasks": tasks, "count": len(tasks)}

    async def claim_task_async(self, *, task_id: str, agent_id: str, session_key: str) -> dict[str, Any]:
        now = time.time()
        with self._mutation():
            if self._emergency_stopped:
                return {
                    "ok": False,
                    "claimed": False,
                    "error_code": "EMERGENCY_STOP",
                    "task_id": task_id,
                    "reason": "Emergency stop is active; tasks cannot be claimed until restart.",
                }
            if self._swarm_paused:
                return {
                    "ok": False,
                    "claimed": False,
                    "error_code": "SWARM_PAUSED",
                    "task_id": task_id,
                    "reason": "Swarm mode is paused; resume before claiming tasks.",
                }
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None or not self._may_view_task(row, agent_id):
                return {
                    "ok": False,
                    "claimed": False,
                    "error_code": "TASK_NOT_FOUND",
                    "task_id": task_id,
                    "reason": f"Task {task_id!r} does not exist.",
                }
            if row["status"] != "pending":
                return {
                    "ok": False,
                    "claimed": False,
                    "error_code": "TASK_ALREADY_CLAIMED",
                    "task_id": task_id,
                    "current_status": row["status"],
                    "claimed_by": row["claimed_by"],
                    "reason": f"Task {task_id} is already {row['status']} (claimed_by={row['claimed_by']}).",
                }
            self._verify_agent_owner_locked(session_key, agent_id)
            if row["assigned_to"] not in (None, agent_id):
                return {"ok": False, "claimed": False, "error_code": "TASK_ASSIGNED_ELSEWHERE",
                        "reason": "Task is assigned to another Agent."}
            if self._conn.execute("SELECT 1 FROM task_worktrees WHERE task_id=? AND status='cleaning'", (task_id,)).fetchone():
                raise ValueError("Task worktree cleanup is in progress.")
            deps = json.loads(row["depends_on_json"])
            blocking = self._blocking_deps_locked(deps)
            if blocking:
                return {
                    "ok": False,
                    "claimed": False,
                    "error_code": "DEPENDENCIES_UNMET",
                    "task_id": task_id,
                    "blocking_task_ids": blocking,
                    "reason": f"Task {task_id} is blocked by unfinished dependency task(s): {', '.join(blocking)}.",
                }
            cur = self._conn.execute(
                """
                UPDATE tasks
                SET status = 'claimed', claimed_by = ?, assigned_to = COALESCE(assigned_to, ?), updated_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (agent_id, agent_id, now, task_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                latest = self._conn.execute("SELECT status, claimed_by FROM tasks WHERE id = ?", (task_id,)).fetchone()
                return {
                    "ok": False,
                    "claimed": False,
                    "error_code": "TASK_ALREADY_CLAIMED",
                    "task_id": task_id,
                    "current_status": latest["status"] if latest else None,
                    "claimed_by": latest["claimed_by"] if latest else None,
                    "reason": f"Task {task_id} was claimed concurrently.",
                }
            wt_mode = row["worktree_mode"]
            repo_path = row["repo_path"]
            base_ref = row["base_ref"]
            existing_wt = row["worktree_path"]

        worktree_info: dict[str, Any] | None = None
        lock_info: dict[str, Any] | None = None
        revocation = None
        if wt_mode == "auto":
            if not repo_path:
                self._rollback_claim(task_id, agent_id)
                raise ValueError("Task has worktree_mode='auto' without repo_path.")
            try:
                if existing_wt and Path(existing_wt).is_dir():
                    worktree_info = {
                        "repo_path": repo_path,
                        "worktree_path": existing_wt,
                        "branch_name": row["branch_name"] or f"agent/{task_id}",
                    }
                else:
                    verify_remote_mutation()
                    worktree_info = await self.worktree_manager.create_worktree_async(
                        repo_path=repo_path, task_id=task_id, base_ref=base_ref,
                    )
                lock_info = self.try_acquire_lock(
                    resource=f"path:{worktree_info['worktree_path']}",
                    agent_id=agent_id,
                    session_key=session_key,
                    ttl_s=MAX_LOCK_TTL_SECONDS,
                )
                if not lock_info.get("ok"):
                    self._rollback_claim(task_id, agent_id)
                    return {
                        "ok": False,
                        "claimed": False,
                        "error_code": lock_info.get("error_code", "LOCK_HELD"),
                        "task_id": task_id,
                        "reason": lock_info.get("reason", "Could not acquire worktree path lock."),
                    }
            except RemoteEpochRevoked as exc:
                if worktree_info is None:
                    # No Git worktree was returned; the pre-launch guard denied.
                    self._rollback_claim(task_id, agent_id)
                    raise
                # Git already confirmed creation; retain claimed state and
                # record the real worktree. Do not requeue a duplicate creation.
                revocation = exc
            except Exception as exc:
                self._rollback_claim(task_id, agent_id)
                raise ValueError(f"Failed to provision isolated worktree for {task_id}: {exc}") from None

        ts = time.time()
        with self._lock:
            if worktree_info is not None:
                self._conn.execute(
                    """
                    UPDATE tasks
                    SET repo_path = ?, worktree_path = ?, branch_name = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (worktree_info["repo_path"], worktree_info["worktree_path"], worktree_info["branch_name"], ts, task_id),
                )
                self._conn.execute(
                    """
                    INSERT INTO task_worktrees (
                        task_id, repo_path, worktree_path, branch_name, base_ref, owner_agent_id, status, created_at, cleaned_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 'active', ?, NULL)
                    ON CONFLICT(task_id) DO UPDATE SET
                        repo_path=excluded.repo_path,
                        worktree_path=excluded.worktree_path,
                        branch_name=excluded.branch_name,
                        owner_agent_id=excluded.owner_agent_id,
                        status='active',
                        cleaned_at=NULL
                    """,
                    (
                        task_id,
                        worktree_info["repo_path"],
                        worktree_info["worktree_path"],
                        worktree_info["branch_name"],
                        base_ref,
                        agent_id,
                        ts,
                    ),
                )
            self._conn.commit()
            self._writes_since_checkpoint += 1
            self._prune_history_locked()
            self._conn.commit()
            self._checkpoint_wal_locked()
            updated = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            self._notify_task_waiters_locked(task_id)
        assert updated is not None
        if revocation is not None:
            raise revocation
        return {
            "ok": True,
            "claimed": True,
            "task": self._serialize_task(updated),
            "worktree": worktree_info,
            "lock": lock_info,
        }

    def _rollback_claim(self, task_id: str, agent_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE tasks SET status = 'pending', claimed_by = NULL, updated_at = ? WHERE id = ? AND status = 'claimed' AND claimed_by = ?",
                (time.time(), task_id, agent_id),
            )
            self._conn.commit()
            self._notify_task_waiters_locked(task_id)

    async def claim_next_task_async(
        self,
        *,
        agent_id: str,
        session_key: str,
        parent_task_id: str | None = None,
        auto_lock: bool = True,
        allow_creator: Callable[[str], bool] | None = None,
    ) -> dict[str, Any]:
        """Claim the highest-priority eligible pending task for agent_id, locking declared resources."""
        now = time.time()
        with self._lock:
            lock_removed = self._cleanup_expired_locked(now)
            self._conn.commit()
            if lock_removed:
                self._notify_all_lock_waiters_locked()
            if self._emergency_stopped:
                return {
                    "ok": False,
                    "claimed": False,
                    "error_code": "EMERGENCY_STOP",
                    "reason": "Emergency stop is active; tasks cannot be claimed until restart.",
                }
            if self._swarm_paused:
                return {
                    "ok": False,
                    "claimed": False,
                    "error_code": "SWARM_PAUSED",
                    "reason": "Swarm mode is paused; resume before claiming tasks.",
                }
            clauses = ["status = 'pending'", "(assigned_to IS NULL OR assigned_to = ?)"]
            params: list[Any] = [agent_id]
            if parent_task_id:
                clauses.append("parent_task_id = ?")
                params.append(parent_task_id)
            rows = self._conn.execute(
                f"SELECT * FROM tasks WHERE {' AND '.join(clauses)} ORDER BY priority DESC, created_at ASC",
                tuple(params),
            ).fetchall()

        last_lock_conflict: dict[str, Any] | None = None
        for row in rows:
            creator = row["created_by"] if "created_by" in row.keys() else None
            if allow_creator is not None and creator != agent_id:
                if not creator or not allow_creator(str(creator)):
                    continue
            task_id = row["id"]
            deps = json.loads(row["depends_on_json"])
            with self._lock:
                blocking = self._blocking_deps_locked(deps)
            if blocking:
                continue
            resources = json.loads(row["required_resources_json"]) if row["required_resources_json"] else []
            acquired_locks: list[str] = []
            if auto_lock and resources:
                conflict: dict[str, Any] | None = None
                for res_name in resources:
                    lock_res = self.try_acquire_lock(
                        resource=res_name,
                        agent_id=agent_id,
                        session_key=session_key,
                        ttl_s=MAX_LOCK_TTL_SECONDS,
                    )
                    if not lock_res.get("ok"):
                        conflict = lock_res
                        break
                    acquired_locks.append(lock_res["resource"])
                if conflict is not None:
                    for held in acquired_locks:
                        self.release_lock(resource=held, agent_id=agent_id)
                    last_lock_conflict = conflict
                    continue
            claimed = await self.claim_task_async(task_id=task_id, agent_id=agent_id, session_key=session_key)
            if claimed.get("ok"):
                claimed["locks"] = acquired_locks
                return claimed
            for held in acquired_locks:
                self.release_lock(resource=held, agent_id=agent_id)

        if last_lock_conflict is not None:
            return {
                "ok": False,
                "claimed": False,
                "error_code": "LOCK_HELD",
                "conflicting_resource": last_lock_conflict.get("conflicting_resource") or last_lock_conflict.get("resource"),
                "holder_agent_id": last_lock_conflict.get("holder_agent_id"),
                "reason": last_lock_conflict.get("reason") or "All eligible tasks are blocked by resource locks.",
            }
        return {
            "ok": True,
            "claimed": False,
            "task": None,
            "reason": "No eligible pending task available.",
        }

    def reassign_task(
        self,
        *,
        task_id: str,
        agent_id: str,
        target_agent_id: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """Return a failed/claimed/in_progress task to pending for retry or reassignment."""
        now = time.time()
        clean_target = target_agent_id.strip() if target_agent_id and target_agent_id.strip() else None
        released_locks = 0
        with self._mutation():
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return {
                    "ok": False,
                    "error_code": "TASK_NOT_FOUND",
                    "task_id": task_id,
                    "reason": f"Task {task_id!r} does not exist.",
                }
            if row["created_by"] != agent_id:
                raise ValueError("Only the task creator may reassign it.")
            if self._conn.execute("SELECT 1 FROM task_worktrees WHERE task_id=? AND status='cleaning'", (task_id,)).fetchone():
                raise ValueError("Task worktree cleanup is in progress.")
            if row["status"] in {"done", "canceled"}:
                return {
                    "ok": False,
                    "error_code": "TASK_TERMINAL",
                    "task_id": task_id,
                    "reason": f"Task {task_id} is already {row['status']} and cannot be reassigned.",
                }
            # Locks have no task-bound ownership column. Do not revoke an
            # unrelated Agent's locks by reassigning one task. The actual
            # lock owner can release its own resources or wait for expiry.
            next_error = (reason or row["last_error"] or "reassigned").strip()
            self._conn.execute(
                """
                UPDATE tasks
                SET status = 'pending',
                    claimed_by = NULL,
                    assigned_to = ?,
                    retry_count = retry_count + 1,
                    last_error = ?,
                    progress = 0,
                    completed_at = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (clean_target, next_error, now, task_id),
            )
            self._conn.commit()
            self._writes_since_checkpoint += 1
            self._prune_history_locked()
            self._conn.commit()
            self._checkpoint_wal_locked()
            updated = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            self._notify_task_waiters_locked(task_id)
            if released_locks:
                self._notify_all_lock_waiters_locked()
        assert updated is not None
        return {
            "ok": True,
            "task": self._serialize_task(updated),
            "released_locks": released_locks,
        }

    def update_task(
        self,
        *,
        task_id: str,
        agent_id: str,
        status: str | None = None,
        summary: str | None = None,
        artifacts: list[str] | None = None,
        assigned_to: str | None = None,
        result: dict[str, Any] | None = None,
        progress: int | None = None,
        last_error: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        with self._mutation():
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return {
                    "ok": False,
                    "error_code": "TASK_NOT_FOUND",
                    "task_id": task_id,
                    "reason": f"Task {task_id!r} does not exist.",
                }
            if agent_id not in {row["created_by"], row["assigned_to"], row["claimed_by"]}:
                raise ValueError("Only an authorized participant may update this task.")
            if assigned_to and assigned_to != row["assigned_to"] and row["created_by"] != agent_id:
                raise ValueError("Only the creator may change task assignment.")
            if self._conn.execute("SELECT 1 FROM task_worktrees WHERE task_id=? AND status='cleaning'", (task_id,)).fetchone():
                raise ValueError("Task worktree cleanup is in progress.")
            next_status = status or row["status"]
            if next_status not in TASK_STATUSES:
                raise ValueError(f"Unsupported task status: {next_status!r}")
            claimed_by = row["claimed_by"] or (agent_id if next_status in {"claimed", "in_progress", "in_review"} else None)
            new_assigned = assigned_to.strip() if assigned_to is not None and assigned_to.strip() else row["assigned_to"]
            new_summary = summary if summary is not None else row["summary"]
            new_artifacts = json.dumps([str(a) for a in artifacts if str(a).strip()], ensure_ascii=False) if artifacts is not None else row["artifacts_json"]
            new_result = json.dumps(result, ensure_ascii=False) if result is not None else row["result_json"]
            new_progress = int(row["progress"]) if progress is None else max(0, min(int(progress), 100))
            if next_status == "done" and progress is None:
                new_progress = 100
            new_error = row["last_error"] if last_error is None else str(last_error)
            started_at = row["started_at"] or (now if next_status == "in_progress" else None)
            completed_at = row["completed_at"] or (now if next_status in TERMINAL_TASK_STATUSES else None)
            self._conn.execute(
                """
                UPDATE tasks
                SET status = ?, claimed_by = ?, assigned_to = ?, summary = ?, artifacts_json = ?, result_json = ?,
                    progress = ?, last_error = ?, updated_at = ?, started_at = ?, completed_at = ?
                WHERE id = ?
                """,
                (next_status, claimed_by, new_assigned, new_summary, new_artifacts, new_result, new_progress, new_error, now, started_at, completed_at, task_id),
            )
            self._conn.commit()
            self._writes_since_checkpoint += 1
            self._prune_history_locked()
            self._conn.commit()
            self._checkpoint_wal_locked()
            updated = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            self._notify_task_waiters_locked(task_id)
        assert updated is not None
        return {"ok": True, "task": self._serialize_task(updated)}

    def complete_task(
        self,
        *,
        task_id: str,
        agent_id: str,
        status: str = "done",
        summary: str | None = None,
        artifacts: list[str] | None = None,
        result: dict[str, Any] | None = None,
        auto_retry: bool = False,
    ) -> dict[str, Any]:
        final_status = (status or "done").strip().lower()
        if final_status not in {"done", "failed"}:
            raise ValueError("complete_task status must be 'done' or 'failed'.")
        if final_status == "failed" and auto_retry:
            now = time.time()
            with self._mutation():
                row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                if row is not None and agent_id not in {row["created_by"], row["assigned_to"], row["claimed_by"]}:
                    raise ValueError("Only an authorized participant may complete this task.")
                if self._conn.execute("SELECT 1 FROM task_worktrees WHERE task_id=? AND status='cleaning'", (task_id,)).fetchone():
                    raise ValueError("Task worktree cleanup is in progress.")
                if row is not None and int(row["retry_count"]) < int(row["max_retries"]):
                    next_assigned = None if row["assigned_to"] == row["claimed_by"] else row["assigned_to"]
                    self._conn.execute(
                        """
                        UPDATE tasks
                        SET status = 'pending',
                            claimed_by = NULL,
                            assigned_to = ?,
                            retry_count = retry_count + 1,
                            last_error = ?,
                            summary = COALESCE(?, summary),
                            progress = 0,
                            completed_at = NULL,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (next_assigned, summary or "failed", summary, now, task_id),
                    )
                    self._conn.commit()
                    updated = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                    self._notify_task_waiters_locked(task_id)
                    assert updated is not None
                    return {"ok": True, "requeued": True, "task": self._serialize_task(updated)}
        return self.update_task(
            task_id=task_id,
            agent_id=agent_id,
            status=final_status,
            summary=summary,
            artifacts=artifacts,
            result=result,
            progress=100 if final_status == "done" else None,
            last_error=summary if final_status == "failed" and summary is not None else None,
        )

    def summarize_tasks(
        self,
        *,
        parent_task_id: str | None = None,
        task_ids: list[str] | None = None,
        viewer=None,
    ) -> dict[str, Any]:
        """Aggregate status, progress, artifacts, and results across a group of tasks."""
        clauses: list[str] = []
        params: list[Any] = []
        if viewer is not None:
            clauses.append("(created_by=? OR assigned_to=? OR claimed_by=? OR (status='pending' AND assigned_to IS NULL AND claimed_by IS NULL))")
            params.extend((viewer,viewer,viewer))
        if parent_task_id:
            clauses.append("parent_task_id = ?")
            params.append(parent_task_id)
        elif task_ids:
            clean_ids = [str(tid).strip() for tid in task_ids if str(tid).strip()]
            if not clean_ids:
                raise ValueError("task_ids must contain at least one task ID.")
            placeholders = ",".join("?" for _ in clean_ids)
            clauses.append(f"id IN ({placeholders})")
            params.extend(clean_ids)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM tasks {where} ORDER BY priority DESC, created_at ASC",
                tuple(params),
            ).fetchall()
        tasks = [self._serialize_task(r) for r in rows]
        counts = {"pending": 0, "in_progress": 0, "done": 0, "failed": 0, "canceled": 0}
        artifacts: list[str] = []
        results: list[dict[str, Any]] = []
        progress_total = 0
        for t in tasks:
            st = t["status"]
            if st in {"claimed", "in_progress", "in_review"}:
                counts["in_progress"] += 1
            elif st in counts:
                counts[st] += 1
            else:
                counts["pending"] += 1
            progress_total += 100 if st == "done" else int(t.get("progress") or 0)
            for art in t.get("artifacts") or []:
                if art not in artifacts:
                    artifacts.append(art)
            results.append({
                "task_id": t["task_id"],
                "title": t["title"],
                "status": st,
                "claimed_by": t["claimed_by"],
                "priority": t["priority"],
                "progress": 100 if st == "done" else int(t.get("progress") or 0),
                "summary": t["summary"],
                "result": t["result"],
                "last_error": t["last_error"],
            })
        total = len(tasks)
        overall_progress = int(round(progress_total / total)) if total > 0 else 0
        all_completed = total > 0 and all(t["status"] in TERMINAL_TASK_STATUSES for t in tasks)
        return {
            "ok": True,
            "parent_task_id": parent_task_id,
            "total": total,
            "counts": counts,
            "overall_progress": overall_progress,
            "all_completed": all_completed,
            "artifacts": artifacts,
            "results": results,
        }

    def cancel_task(self, *, task_id: str, agent_id: str, summary: str | None = None) -> dict[str, Any]:
        return self.update_task(
            task_id=task_id,
            agent_id=agent_id,
            status="canceled",
            summary=summary,
        )

    def _evaluate_wait_locked(self, ids: list[str], mode: str) -> tuple[bool, list[dict[str, Any]], list[str], list[str]]:
        placeholders = ",".join("?" for _ in ids)
        rows = self._conn.execute(
            f"SELECT * FROM tasks WHERE id IN ({placeholders})",
            tuple(ids),
        ).fetchall()
        by_id = {row["id"]: self._serialize_task(row) for row in rows}
        ordered = [by_id[tid] for tid in ids if tid in by_id]
        completed = [t["task_id"] for t in ordered if t["status"] in TERMINAL_TASK_STATUSES]
        pending = [tid for tid in ids if tid not in by_id or by_id[tid]["status"] not in TERMINAL_TASK_STATUSES]
        ready = (len(completed) > 0) if mode == "any" else (len(completed) == len(ids))
        return ready, ordered, completed, pending

    async def wait_tasks_async(
        self,
        *,
        task_ids: list[str],
        mode: str = "all",
        timeout_s: float = DEFAULT_TASK_WAIT_SECONDS,
    ) -> dict[str, Any]:
        ids: list[str] = []
        for item in task_ids:
            tid = str(item).strip()
            if tid and tid not in ids:
                ids.append(tid)
        if not ids:
            raise ValueError("task_ids must contain at least one task ID.")
        wait_mode = (mode or "all").strip().lower()
        if wait_mode not in {"any", "all"}:
            raise ValueError("wait mode must be 'any' or 'all'.")
        budget = max(0.1, min(float(timeout_s), MAX_TASK_WAIT_SECONDS))

        with self._lock:
            ready, ordered, completed, pending = self._evaluate_wait_locked(ids, wait_mode)
            if ready:
                return {
                    "ok": True,
                    "mode": wait_mode,
                    "timed_out": False,
                    "tasks": ordered,
                    "completed_task_ids": completed,
                    "pending_task_ids": pending,
                }

        loop = asyncio.get_running_loop()
        deadline = time.monotonic() + budget
        timed_out = False
        while True:
            event = asyncio.Event()
            waiter = _TaskWaiter(task_ids=frozenset(ids), mode=wait_mode, loop=loop, event=event)
            with self._lock:
                self._task_waiters.append(waiter)
                ready, ordered, completed, pending = self._evaluate_wait_locked(ids, wait_mode)
            if ready:
                with self._lock:
                    if waiter in self._task_waiters:
                        self._task_waiters.remove(waiter)
                return {
                    "ok": True,
                    "mode": wait_mode,
                    "timed_out": False,
                    "tasks": ordered,
                    "completed_task_ids": completed,
                    "pending_task_ids": pending,
                }
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                with self._lock:
                    if waiter in self._task_waiters:
                        self._task_waiters.remove(waiter)
                timed_out = True
                break
            try:
                try:
                    await asyncio.wait_for(event.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    timed_out = True
            finally:
                with self._lock:
                    if waiter in self._task_waiters:
                        self._task_waiters.remove(waiter)
            with self._lock:
                ready, ordered, completed, pending = self._evaluate_wait_locked(ids, wait_mode)
            if ready or timed_out or time.monotonic() >= deadline:
                break

        return {
            "ok": True,
            "mode": wait_mode,
            "timed_out": not ready,
            "tasks": ordered,
            "completed_task_ids": completed,
            "pending_task_ids": pending,
        }

    def _plan_worktree_cleanup_locked(self, task_id, agent_id, session_key):
        self._verify_agent_owner_locked(session_key, agent_id, require_registered=True)
        task = self._conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        wt = self._conn.execute("SELECT * FROM task_worktrees WHERE task_id=?", (task_id,)).fetchone()
        if (task is None or agent_id not in {task["created_by"], task["assigned_to"], task["claimed_by"]}
                or (wt is not None and wt["owner_agent_id"] != agent_id)):
            return {"ok": False, "needed": False, "cleaned": False, "error_code": "TASK_NOT_OWNED"}
        if task["status"] not in TERMINAL_TASK_STATUSES:
            return {"ok": False, "needed": False, "cleaned": False, "error_code": "TASK_NOT_TERMINAL"}
        if wt is None and not task["worktree_path"]:
            return {"ok": True, "needed": False, "cleaned": False, "reason":"No worktree attached."}
        if (wt is None or wt["status"] != "active" or not task["worktree_path"] or
                any(task[key] != wt[key] for key in ("repo_path", "worktree_path", "branch_name"))):
            return {"ok": False, "needed": False, "cleaned": False, "error_code":"WORKTREE_UNVERIFIED"}
        _, key = normalize_windows_path(wt["worktree_path"])
        if self._conn.execute("SELECT 1 FROM dispatch_runs WHERE task_id=? AND status='running'", (task_id,)).fetchone():
            return {"ok": False, "needed": False, "cleaned": False, "error_code":"WORKTREE_ACTIVE_DISPATCH"}
        locks = self._conn.execute("SELECT norm_key, lock_kind, holder_agent_id FROM locks WHERE expires_at>?", (time.time(),)).fetchall()
        if any(row["holder_agent_id"] == agent_id or
               (row["lock_kind"] == "path" and paths_conflict(key, row["norm_key"])) for row in locks):
            return {"ok": False, "needed": False, "cleaned": False, "error_code":"WORKTREE_LOCKED"}
        return {"ok": True, "needed": True, "task_id": task_id, "agent_id": agent_id,
                "status":task["status"], "updated_at":task["updated_at"], "repo_path":wt["repo_path"],
                "worktree_path":wt["worktree_path"], "branch_name":wt["branch_name"]}

    def plan_worktree_cleanup(self, *, task_id, agent_id, session_key):
        with self._lock:
            return self._plan_worktree_cleanup_locked(task_id, agent_id, session_key)

    async def cleanup_task_worktree_async(self, *, task_id, agent_id, session_key, approval_plan, verify, force=False):
        verify()
        with self._lock:
            # SQLite write reservation makes cleanup and lock acquisitions
            # mutually exclusive across hub instances, not just one thread.
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                plan = self._plan_worktree_cleanup_locked(task_id, agent_id, session_key)
                if not plan.get("needed") or plan != approval_plan:
                    self._conn.rollback()
                    return {"ok":False,"cleaned":False,"error_code":"WORKTREE_AUTH_CHANGED"}
                with remote_commit_guard():
                    self._conn.execute("UPDATE task_worktrees SET status='cleaning' WHERE task_id=?", (task_id,))
                    self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
        try:
            verify()
            result = await self.worktree_manager.cleanup_worktree_async(
                repo_path=plan["repo_path"], worktree_path=plan["worktree_path"],
                branch_name=plan["branch_name"], force=force, task_id=task_id, verify=verify,
            )
        except BaseException:
            # Unknown Git outcome: keep the reservation to block unsafe retry.
            raise
        result["task_id"] = task_id
        with self._lock:
            if result.get("ok") and result.get("cleaned"):
                self._conn.execute("UPDATE task_worktrees SET status='cleaned', cleaned_at=? WHERE task_id=?", (time.time(),task_id))
                self._conn.execute("UPDATE tasks SET worktree_path=NULL, updated_at=? WHERE id=?", (time.time(),task_id))
            else:
                status = "cleaning" if result.get("outcome_unknown") else "active"
                self._conn.execute("UPDATE task_worktrees SET status=? WHERE task_id=?", (status,task_id))
            self._conn.commit()
        return result

    def record_dispatch_run(
        self,
        *,
        run_id: str,
        task_id: str | None,
        adapter: str,
        agent_id: str,
        created_by: str,
        pid: int | None,
        cwd: str,
        log_path: str,
        started_at: float,
        owner: str | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO dispatch_runs (
                    run_id, task_id, adapter, agent_id, created_by, pid, cwd, status, exit_code, log_path, summary, started_at, finished_at, owner
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'running', NULL, ?, '', ?, NULL, ?)
                """,
                (run_id, task_id, adapter, agent_id, created_by, pid, cwd, log_path, started_at, owner),
            )
            self._conn.commit()

    def update_dispatch_run(
        self,
        *,
        run_id: str,
        status: str,
        exit_code: int | None = None,
        summary: str | None = None,
        finished_at: float | None = None,
        pid: int | None = None,
    ) -> None:
        with self._lock:
            fields: list[str] = ["status = ?"]
            params: list[Any] = [status]
            if exit_code is not None:
                fields.append("exit_code = ?")
                params.append(exit_code)
            if summary is not None:
                fields.append("summary = ?")
                params.append(summary)
            if finished_at is not None:
                fields.append("finished_at = ?")
                params.append(finished_at)
            if pid is not None:
                fields.append("pid = ?")
                params.append(pid)
            params.append(run_id)
            self._conn.execute(f"UPDATE dispatch_runs SET {', '.join(fields)} WHERE run_id = ?", tuple(params))
            self._conn.commit()
            self._writes_since_checkpoint += 1
            self._prune_history_locked()
            self._conn.commit()
            self._checkpoint_wal_locked()

    @staticmethod
    def _serialize_dispatch(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "run_id": row["run_id"],
            "task_id": row["task_id"],
            "adapter": row["adapter"],
            "agent_id": row["agent_id"],
            "created_by": row["created_by"],
            "pid": row["pid"],
            "cwd": row["cwd"],
            "status": row["status"],
            "exit_code": row["exit_code"],
            "log_path": row["log_path"],
            "summary": row["summary"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }

    def get_dispatch_run(self, run_id: str, *, owner=None) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM dispatch_runs WHERE run_id = ?", (run_id,)).fetchone()
            return self._serialize_dispatch(row) if row is not None and (owner is None or row["owner"] == owner) else None

    def list_dispatch_runs(
        self, *, status: str | None = None, task_id: str | None = None, limit: int = 50, owner=None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if owner is not None:
            clauses.append("owner = ?")
            params.append(owner)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if task_id:
            clauses.append("task_id = ?")
            params.append(task_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cap = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM dispatch_runs {where} ORDER BY started_at DESC LIMIT ?",
                (*params, cap),
            ).fetchall()
        return [self._serialize_dispatch(r) for r in rows]

    def count_running_dispatches(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM dispatch_runs WHERE status = 'running'").fetchone()
            return int(row["cnt"]) if row else 0

    def summary(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            lock_removed = self._cleanup_expired_locked(now)
            agent_rows = self._conn.execute(
                "SELECT agent_id, client_type, workspace, last_heartbeat, expires_at FROM agents ORDER BY last_heartbeat DESC"
            ).fetchall()
            lock_rows = self._conn.execute(
                "SELECT resource, lock_kind, holder_agent_id, implicit, acquired_at, expires_at FROM locks ORDER BY acquired_at ASC"
            ).fetchall()
            task_rows = self._conn.execute(
                "SELECT id, title, status, claimed_by, progress FROM tasks"
            ).fetchall()
            running_dispatches_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM dispatch_runs WHERE status = 'running'"
            ).fetchone()
            swarm_paused = self._swarm_paused
            owner = self._swarm_pause_owner
            emergency_stopped = self._emergency_stopped
            self._conn.commit()
            if lock_removed:
                self._notify_all_lock_waiters_locked()

        locks = [self._serialize_lock(r, now) for r in lock_rows]
        locks_by_agent: dict[str, list[str]] = {}
        for lk in locks:
            locks_by_agent.setdefault(lk["holder_agent_id"], []).append(lk["resource"])

        task_counts = {"pending": 0, "in_progress": 0, "done": 0, "failed": 0, "canceled": 0}
        active_task_by_agent: dict[str, sqlite3.Row] = {}
        progress_total = 0
        for tr in task_rows:
            st = tr["status"]
            if st in {"claimed", "in_progress", "in_review"}:
                task_counts["in_progress"] += 1
                holder = tr["claimed_by"]
                if holder and holder not in active_task_by_agent:
                    active_task_by_agent[holder] = tr
            elif st in task_counts:
                task_counts[st] += 1
            else:
                task_counts["pending"] += 1
            progress_total += 100 if st == "done" else int(tr["progress"] or 0)
        total_tasks = len(task_rows)
        overall_progress = int(round(progress_total / total_tasks)) if total_tasks > 0 else 0
        active_tasks = task_counts["pending"] + task_counts["in_progress"]

        agents = []
        for r in agent_rows:
            aid = r["agent_id"]
            held = locks_by_agent.get(aid, [])
            cur_task = active_task_by_agent.get(aid)
            if swarm_paused:
                state = "paused"
            elif cur_task is not None or held:
                state = "busy"
            else:
                state = "idle"
            agents.append({
                "agent_id": aid,
                "client_type": r["client_type"],
                "workspace": r["workspace"],
                "expires_in_s": round(max(0.0, r["expires_at"] - now), 2),
                "state": state,
                "current_task_id": cur_task["id"] if cur_task is not None else None,
                "current_task_title": cur_task["title"] if cur_task is not None else None,
                "current_task_progress": int(cur_task["progress"] or 0) if cur_task is not None else 0,
                "held_locks": held,
            })

        return {
            "online_count": len(agents),
            "online_agents": agents,
            "lock_count": len(locks),
            "active_locks": locks,
            "active_tasks": active_tasks,
            "running_dispatches": int(running_dispatches_row["cnt"]) if running_dispatches_row else 0,
            "emergency_stopped": emergency_stopped,
            "swarm_paused": swarm_paused,
            "swarm_pause_owner": ({"kind": "agent", "agent_id": owner[1] if not owner[1].startswith("anon:") else None}
                                  if owner is not None else {"kind": "local_user", "agent_id": None}) if swarm_paused else None,
            "task_counts": task_counts,
            "overall_progress": overall_progress,
        }
