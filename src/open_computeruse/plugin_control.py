"""Fail-closed, user-local companion policy shared by ordinary and full access.

The GUI editor is the only application write path. No MCP operation edits it.
The opaque revision invalidates leases even across rapid off/on transitions.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import secrets
import time


@dataclass(frozen=True)
class PluginPolicy:
    enabled: bool = False
    full_access_enabled: bool = False
    confirmation_method: str = "local"
    ordinary_origins: tuple[str, ...] = ()
    full_origins: tuple[str, ...] = ()
    revision: str = ""

    def allowed(self, full):
        if not self.enabled or (full and not self.full_access_enabled):
            return frozenset()
        return frozenset(self.full_origins if full else self.ordinary_origins)


def control_path():
    # One policy per Windows user, independent of service-mode instance folders.
    from .state_migration import get_cached_user_state_dir
    return get_cached_user_state_dir().active_dir / "plugin-control.json"


def _strict_object(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("Duplicate companion setting")
        data[key] = value
    return data


@contextmanager
def policy_mutex(path):
    # Serialize GUI writes with final physical delivery across processes; never
    # hold this mutex during the approval prompt or slow browser observation.
    # No dependency on the app state migration/bootstrap path.
    path = Path(path).absolute()
    if path.resolve() != path:
        raise ValueError("Redirected companion policy")
    if os.name == "nt":
        import win32event
        name = "Local\\OCUPlugin_" + hashlib.sha256(os.path.normcase(str(path)).encode("utf-8")).hexdigest()[:32]
        mutex = win32event.CreateMutex(None, False, name)
        try:
            result = win32event.WaitForSingleObject(mutex, 2000)
            if result not in (0, 128):  # WAIT_OBJECT_0 / WAIT_ABANDONED
                raise TimeoutError("Companion settings are busy")
            try:
                yield
            finally:
                win32event.ReleaseMutex(mutex)
        finally:
            mutex.Close()
        return
    import fcntl
    lock = path.with_suffix(".lock")
    if lock.resolve() != lock:
        raise ValueError("Redirected companion lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+b") as stream:
        end = time.monotonic() + 2
        while True:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise TimeoutError("Companion settings are busy")
                time.sleep(.025)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def read_policy(path):
    from .tab_bridge import validate_origins
    try:
        path = Path(path).absolute()
        if path.resolve() != path:
            raise ValueError
        with path.open("rb") as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            raise ValueError
        data = json.loads(raw, object_pairs_hook=_strict_object)
        if type(data) is not dict or set(data) != set(PluginPolicy.__dataclass_fields__):
            raise ValueError
        if (type(data["enabled"]) is not bool or type(data["full_access_enabled"]) is not bool
                or data["confirmation_method"] not in ("local", "deny")
                or not isinstance(data["revision"], str) or len(data["revision"]) != 32
                or any(c not in "0123456789abcdef" for c in data["revision"])):
            raise ValueError
        if not data["enabled"] and data["full_access_enabled"]:
            raise ValueError
        for field in ("ordinary_origins", "full_origins"):
            if type(data[field]) is not list:
                raise ValueError
            if data[field]:
                validate_origins(data[field])
            data[field] = tuple(data[field])
        return PluginPolicy(**data)
    except (OSError, ValueError, TypeError, RuntimeError):
        return PluginPolicy()


def update_policy(path, policy, replace, **updates):
    from dataclasses import asdict, replace as amended
    path = Path(path).absolute()
    if path.resolve() != path:
        raise ValueError("Redirected companion policy")
    with policy_mutex(path):
        previous = path.read_bytes() if path.exists() else None
        if read_policy(path) != policy:
            raise OSError("Companion settings changed while saving")
        candidate = amended(policy, **updates)
        if candidate == policy:
            return candidate
        candidate = amended(candidate, revision=secrets.token_hex(16))
        encoded = json.dumps(asdict(candidate), separators=(",", ":"), sort_keys=True).encode("utf-8")
        replace(path, previous, encoded)
        if read_policy(path) != candidate:
            raise ValueError("Companion settings could not be validated")
        return candidate
