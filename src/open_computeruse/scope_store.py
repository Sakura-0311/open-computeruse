"""Windows approval records shared by the console and OCU workers."""

from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time

from .oauth import _atomic_write_bytes, default_user_data_dir
from .state import dpapi
from .console_pregrants import ConsolePregrants, action_for


DAYS = {"7d": 7, "30d": 30, "forever": None}
ACTIONS = {
    "observe": "观察", "click": "点击和滚动", "input": "输入", "file_read": "文件读取",
    "file_write": "文件写入", "command": "执行命令", "launch": "启动应用", "drag": "拖拽",
    "navigate": "网页导航", "window": "窗口管理", "clipboard": "剪贴板",
}


@dataclass(frozen=True)
class Scope:
    path: str
    sha256: str
    action: str
    risk: str
    source: str
    boundary: str = ""

    def __post_init__(self):
        if (self.action not in ACTIONS or self.risk not in {"L1", "L2", "L3"}
                or not Path(self.path).is_absolute() or not re.fullmatch("[a-f0-9]{64}", self.sha256)):
            raise ValueError("Unverified approval scope")

    @property
    def typed_local_launch(self):
        return (self.action == "launch" and self.risk == "L3"
                and self.boundary == "typed-installed-launch:no-args"
                and re.fullmatch(r"MCP full-access-local_http [a-f0-9]{24}", self.source) is not None)

    @property
    def reusable(self):
        # Request-local / process-local nonces are deliberately not durable
        # identities. The native confirmation receives reusable=False, and
        # the store independently rejects attempts to persist these receipts.
        ephemeral = self.source.startswith(("MCP HTTP unidentified ", "MCP stdio "))
        return (not ephemeral and self.risk in {"L1", "L2"}
                and self.action not in {"command", "drag"})


def _timestamp(now):
    return datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds")


class ScopeStore:
    _lock = threading.RLock()

    def __init__(self, folder=None):
        self.folder = folder or default_user_data_dir()
        self.path = self.folder / "scope-grants.dpapi"
        self.audit = self.folder / "scope-grants.jsonl"
        self.sessions = {}
        self.console_pregrants = ConsolePregrants(self.folder)

    @contextmanager
    def _transaction(self):
        if os.name != "nt":
            raise OSError("This approval store requires Windows DPAPI.")
        import msvcrt
        self.folder.mkdir(parents=True, exist_ok=True)
        with self._lock, (self.folder / "scope-grants.lock").open("a+b") as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield self._read()
            finally:
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)

    def _read(self):
        try:
            encrypted = self.path.read_bytes()
        except FileNotFoundError:
            return {"enabled": False, "revision": "", "grants": [], "allow_remembered_launch": False, "allow_trusted_sidekick": False, "console_revoke_pending": False}
        state = json.loads(dpapi(encrypted, protect=False))
        if (not isinstance(state, dict) or type(state.get("enabled")) is not bool
                or not isinstance(state.get("revision"), str) or not isinstance(state.get("grants"), list)):
            raise ValueError("Invalid grant store")
        if type(state.get("allow_remembered_launch", False)) is not bool:
            raise ValueError("Invalid remembered launch consent")
        state.setdefault("allow_remembered_launch", False)
        if type(state.get("allow_trusted_sidekick", False)) is not bool:
            raise ValueError("Invalid trusted local Sidekick consent")
        state.setdefault("allow_trusted_sidekick", False)
        if type(state.get("console_revoke_pending", False)) is not bool:
            raise ValueError("Invalid console grant revocation state")
        state.setdefault("console_revoke_pending", False)
        return state

    def _save(self, state):
        data = dpapi(json.dumps(state).encode(), protect=True)
        _atomic_write_bytes(self.path, data)

    @property
    def enabled(self):
        return os.name == "nt" and self._read()["enabled"]

    @property
    def trusted_sidekick_enabled(self):
        return os.name == "nt" and self._read()["allow_trusted_sidekick"]

    @staticmethod
    def _desktop_revision():
        from .foreground_guard import current_step
        step = current_step.get()
        if not getattr(step, "whole_desktop", False):
            return None
        from .text_step import desktop_control_current
        revision = step.direct_revision
        if desktop_control_current(revision, step.desktop_session):
            return revision
        raise PermissionError("Desktop permission expired")

    @property
    def trusted_sidekick_revision(self):
        if os.name != "nt":
            return None
        state = self._read()
        desktop = self._desktop_revision()
        if desktop and not state.get("console_revoke_pending"):
            return "desktop:" + desktop + ":" + state["revision"]
        return state["revision"] if state["allow_trusted_sidekick"] else None

    @staticmethod
    def _may_reuse(scope, state):
        return bool(scope.reusable or (scope.typed_local_launch and state["allow_remembered_launch"]))

    def may_reuse(self, scope):
        return self._may_reuse(scope, self._read())

    @staticmethod
    def _remove_launch_grants(state):
        state["grants"] = [row for row in state["grants"] if not (
            row["scope"].get("risk") == "L3" and row["scope"].get("action") == "launch")]

    def manage(self, operation="list", entry=None):
        consent_revision = None
        if operation == "enable_remembered_launch":
            # A CLI caller must not be able to silently opt in. Never hold the
            # disk lock across the native user's confirmation.
            from .approval import confirm
            with self._transaction() as state:
                consent_revision = state["revision"]
            from .approval_locale import local_locale, labels
            t = labels(local_locale())
            if not confirm(t["optin_action"], t["optin_target"], t["optin_details"], "L3"):
                raise PermissionError("Remembered launch consent denied")
        if operation == "enable_trusted_sidekick":
            from .approval import confirm
            from .approval_locale import local_locale, trusted_sidekick_text
            with self._transaction() as state:
                consent_revision = state["revision"]
            action, target, details = trusted_sidekick_text(local_locale())
            if not confirm(action, target, details, "L3"):
                raise PermissionError("Trusted local Sidekick consent denied")
        with self._transaction() as state:
            if operation in ("enable", "disable"):
                if operation == "enable" and state["console_revoke_pending"]:
                    # An interrupted or failed clear must never resurrect grants.
                    self.console_pregrants.clear()
                    state["console_revoke_pending"] = False
                state["enabled"] = operation == "enable"
                if operation == "disable":
                    state["allow_remembered_launch"] = False
                    state["allow_trusted_sidekick"] = False
                    self._remove_launch_grants(state)
            elif operation == "enable_remembered_launch":
                if state["revision"] != consent_revision or not state["enabled"]:
                    raise PermissionError("Approvals changed while waiting or are disabled")
                state["allow_remembered_launch"] = True
            elif operation == "disable_remembered_launch":
                state["allow_remembered_launch"] = False
                self._remove_launch_grants(state)
            elif operation == "enable_trusted_sidekick":
                if state["revision"] != consent_revision:
                    raise PermissionError("Approvals changed while waiting")
                state["allow_trusted_sidekick"] = True
            elif operation == "disable_trusted_sidekick":
                state["allow_trusted_sidekick"] = False
            elif operation == "clear":
                state["grants"].clear()
                state["allow_trusted_sidekick"] = False
            elif operation == "revoke" and entry:
                state["grants"] = [item for item in state["grants"] if item["id"] != entry]
            elif operation != "list":
                raise ValueError("Unknown grant operation")
            if operation != "list":
                state["revision"] = secrets.token_hex(16)
                if operation in {"clear", "disable"}:
                    # Persist the revocation barrier before touching the separate
                    # store. A crash or failed clear leaves console grants blocked.
                    state["console_revoke_pending"] = True
                    try:
                        self._save(state)
                    except (OSError, ValueError):
                        # Even if the legacy state write failed, revoke the other
                        # store when possible and report the original failure.
                        try:
                            self.console_pregrants.clear()
                        except (OSError, ValueError):
                            pass
                        raise
                    self.console_pregrants.clear()
                    state["console_revoke_pending"] = False
                self._save(state)
            return state

    def resolve(self, scope, session, prompt, check, operation, *, console_source=None, console_action=None, commit_guard=None):
        """Scope transaction -> optional remote epoch lock; never hold either during a human prompt."""
        guard = commit_guard or nullcontext
        with self._transaction() as state:
            if not state["enabled"]:
                raise PermissionError("Scoped approvals disabled")
            revision = state["revision"]
            if console_source is not None and not state["console_revoke_pending"]:
                action = action_for(scope.action, console_action, scope.risk)
                now = time.time()
                match = self.console_pregrants.match(action, console_source, scope.risk, now)
                if match is not None:
                    console_revision, rule = match
                    check()
                    grant = dict(id=rule["id"], scope=asdict(scope), duration="console_pregrant",
                                 created=rule["created"], expires=rule["expires"], console_revision=console_revision,
                                 console_source=console_source, console_action=action,
                                 console_max_risk=rule["max_risk"], console_duration=rule["duration"])
                    with guard():
                        return self._allow(state, grant, operation, now)
            reusable = self._may_reuse(scope, state)
            if reusable:
                now = time.time()
                for grant in state["grants"]:
                    if (grant["scope"] == asdict(scope) and grant["duration"] in DAYS
                            and (grant["expires"] is None or grant["expires"] > now)):
                        check()
                        with guard():
                            return self._allow(state, grant, operation, now)
                cached = self.sessions.get((session, scope))
                if cached and cached["revision"] == revision:
                    check()
                    with guard():
                        return self._allow(state, cached, operation, now)
        duration = prompt(scope)
        check()
        if duration not in {"once", "session", *DAYS} or (duration != "once" and not reusable):
            raise PermissionError("Approval denied or expired")
        with self._transaction() as state:
            if not state["enabled"] or state["revision"] != revision or (duration != "once" and not self._may_reuse(scope, state)):
                raise PermissionError("Approvals changed while waiting")
            # The transaction itself might have waited after the prompt check.
            # Do not persist a decision belonging to a revoked admission.
            check()
            with guard():
                now = time.time()
                days = DAYS.get(duration)
                grant = dict(id=secrets.token_hex(16), scope=asdict(scope), duration=duration,
                             created=now, expires=now + 86400 * days if days else None)
                if duration in DAYS:
                    state["grants"] = [g for g in state["grants"] if g["scope"] != grant["scope"]]
                    state["grants"].append(grant)
                result = self._allow(state, grant, operation, now)
                if duration == "session" and session:
                    if len(self.sessions) >= 1024:
                        self.sessions.pop(next(iter(self.sessions)))
                    self.sessions[session, scope] = grant
                return result

    def _allow(self, state, grant, operation, now):
        grant.update(last_used=now, revision=state["revision"])
        record = dict(time=_timestamp(now), grant_id=grant["id"], duration=grant["duration"],
                      phase="decision_before_commit", operation=operation, **grant["scope"])
        if grant["duration"] == "console_pregrant":
            record.update({key: grant[key] for key in ("console_revision", "console_source", "console_action",
                                                       "console_max_risk", "console_duration", "expires")})
        # Audit the decision before creating a persistent authorization. If
        # audit fails, no new grant is saved; if the atomic replacement fails,
        # this record is only an attempted decision, not a successful commit.
        if grant["duration"] in DAYS:
            record["persistence"] = "attempted"
        try:
            if hasattr(self.audit, "exists") and hasattr(self.audit, "stat") and self.audit.exists() and self.audit.stat().st_size > 1024 * 1024:
                raw = self.audit.read_bytes()
                tail = raw[-(512 * 1024):]
                nl = tail.find(b"\n")
                if nl >= 0:
                    tail = tail[nl + 1:]
                self.audit.write_bytes(tail)
        except OSError:
            pass
        with self.audit.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            if grant["duration"] in DAYS:
                stream.flush()
                os.fsync(stream.fileno())
        if grant["duration"] in DAYS:
            self._save(state)
        return grant

    @staticmethod
    def _trusted_sidekick_scope(scope):
        # A caller must also prove the actual active pinned local Step in
        # ScopedActions. Receipt labels alone are never an authorization.
        return (scope.source.startswith("Text bar ") and scope.boundary == "foreground"
                and scope.risk in {"L1", "L2"}
                and scope.action in {"observe", "click", "input", "navigate", "window"})

    def resolve_trusted_sidekick(self, scope, operation):
        """Issue an exact app/action receipt under the explicit local profile."""
        with self._transaction() as state:
            desktop = self._desktop_revision()
            if (desktop and state.get("console_revoke_pending") or not (desktop or state["allow_trusted_sidekick"])
                    or not self._trusted_sidekick_scope(scope)):
                raise PermissionError("Trusted local Sidekick consent unavailable")
            now = time.time()
            grant = dict(id=secrets.token_hex(16), scope=asdict(scope),
                         duration="desktop_direct" if desktop else "trusted_sidekick", created=now, expires=None,
                         desktop_revision=desktop)
            return self._allow(state, grant, operation, now)

    def valid(self, grant):
        state = self._read()
        if grant.get("duration") == "desktop_direct":
            try:
                return bool(not state.get("console_revoke_pending") and grant["revision"] == state["revision"]
                            and grant["desktop_revision"] and grant["desktop_revision"] == self._desktop_revision())
            except (KeyError, OSError, ValueError):
                return False
        if grant.get("duration") == "trusted_sidekick":
            return bool(state["allow_trusted_sidekick"] and grant["revision"] == state["revision"]
                        and self._trusted_sidekick_scope(Scope(**grant["scope"])))
        if not state["enabled"]:
            return False
        if grant.get("duration") == "console_pregrant":
            if state["console_revoke_pending"] or grant.get("revision") != state["revision"]:
                return False
            try:
                scope = Scope(**grant["scope"])
                action = action_for(scope.action, grant["console_action"], scope.risk)
                if action is None or action != grant["console_action"]:
                    return False
                match = self.console_pregrants.match(action, grant["console_source"], scope.risk, time.time())
                if match is None:
                    return False
                revision, rule = match
                return (revision == grant["console_revision"] and rule["id"] == grant["id"]
                        and rule["created"] == grant["created"] and rule["expires"] == grant["expires"]
                        and rule["max_risk"] == grant["console_max_risk"] and rule["duration"] == grant["console_duration"])
            except (KeyError, TypeError, ValueError):
                return False
        # Persistent/session launch receipts lose validity on opt-out.
        saved_scope = grant["scope"]
        if (grant["duration"] != "once" and saved_scope.get("risk") == "L3"
                and (not Scope(**saved_scope).typed_local_launch or not state["allow_remembered_launch"])):
            return False
        if grant["duration"] not in DAYS:
            return grant["revision"] == state["revision"]
        return (grant["expires"] is None or grant["expires"] > time.time()) and any(
            row["id"] == grant["id"] and row["scope"] == grant["scope"] for row in state["grants"]
        )

    def end_session(self, session):
        with self._lock:
            for key in list(self.sessions):
                cached_session = key[0]
                if (cached_session == session or (isinstance(cached_session, tuple)
                        and len(cached_session) == 3 and cached_session[0] == "remote-epoch"
                        and cached_session[1] == session)):
                    self.sessions.pop(key)
