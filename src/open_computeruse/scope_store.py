"""Windows approval records shared by the console and OCU workers."""

from contextlib import contextmanager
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
    def reusable(self):
        return self.risk in {"L1", "L2"} and self.action not in {"command", "drag"}


def _timestamp(now):
    return datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds")


class ScopeStore:
    _lock = threading.RLock()

    def __init__(self, folder=None):
        self.folder = folder or default_user_data_dir()
        self.path = self.folder / "scope-grants.dpapi"
        self.audit = self.folder / "scope-grants.jsonl"
        self.sessions = {}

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
            return {"enabled": False, "revision": "", "grants": []}
        state = json.loads(dpapi(encrypted, protect=False))
        if (not isinstance(state, dict) or type(state.get("enabled")) is not bool
                or not isinstance(state.get("revision"), str) or not isinstance(state.get("grants"), list)):
            raise ValueError("Invalid grant store")
        return state

    def _save(self, state):
        data = dpapi(json.dumps(state).encode(), protect=True)
        _atomic_write_bytes(self.path, data)

    @property
    def enabled(self):
        return os.name == "nt" and self._read()["enabled"]

    def manage(self, operation="list", entry=None):
        with self._transaction() as state:
            if operation in ("enable", "disable"):
                state["enabled"] = operation == "enable"
            elif operation == "clear":
                state["grants"].clear()
            elif operation == "revoke" and entry:
                state["grants"] = [item for item in state["grants"] if item["id"] != entry]
            elif operation != "list":
                raise ValueError("Unknown grant operation")
            if operation != "list":
                state["revision"] = secrets.token_hex(16)
                self._save(state)
            return state

    def resolve(self, scope, session, prompt, check, operation):
        """Never hold the storage lock while a human is deciding."""
        with self._transaction() as state:
            if not state["enabled"]:
                raise PermissionError("Scoped approvals disabled")
            revision = state["revision"]
            if scope.reusable:
                now = time.time()
                for grant in state["grants"]:
                    if (grant["scope"] == asdict(scope) and grant["duration"] in DAYS
                            and (grant["expires"] is None or grant["expires"] > now)):
                        return self._allow(state, grant, operation, now)
                cached = self.sessions.get((session, scope))
                if cached and cached["revision"] == revision:
                    return self._allow(state, cached, operation, now)
        duration = prompt(scope)
        check()
        if duration not in {"once", "session", *DAYS} or (duration != "once" and not scope.reusable):
            raise PermissionError("Approval denied or expired")
        with self._transaction() as state:
            if not state["enabled"] or state["revision"] != revision:
                raise PermissionError("Approvals changed while waiting")
            now = time.time()
            days = DAYS.get(duration)
            grant = dict(id=secrets.token_hex(16), scope=asdict(scope), duration=duration,
                         created=now, expires=now + 86400 * days if days else None)
            if duration in DAYS:
                state["grants"] = [g for g in state["grants"] if g["scope"] != grant["scope"]]
                state["grants"].append(grant)
            elif duration == "session" and session:
                if len(self.sessions) >= 1024:
                    self.sessions.pop(next(iter(self.sessions)))
                self.sessions[session, scope] = grant
            return self._allow(state, grant, operation, now)

    def _allow(self, state, grant, operation, now):
        grant.update(last_used=now, revision=state["revision"])
        if grant["duration"] in DAYS:
            self._save(state)
        record = dict(time=_timestamp(now), grant_id=grant["id"], duration=grant["duration"],
                      operation=operation, **grant["scope"])
        with self.audit.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        return grant

    def valid(self, grant):
        state = self._read()
        if not state["enabled"]:
            return False
        if grant["duration"] not in DAYS:
            return grant["revision"] == state["revision"]
        return (grant["expires"] is None or grant["expires"] > time.time()) and any(
            row["id"] == grant["id"] and row["scope"] == grant["scope"] for row in state["grants"]
        )

    def end_session(self, session):
        with self._lock:
            for key in list(self.sessions):
                if key[0] == session:
                    self.sessions.pop(key)
