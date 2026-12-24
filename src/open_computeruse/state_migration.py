"""Dual-name executable lookup and idempotent state directory migration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from contextlib import contextmanager
import hashlib
import stat
import uuid
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import threading
import time
from typing import Callable

NEW_APP_DIR_NAME = "OpenComputerUse"
LEGACY_APP_DIR_NAME = "GeminiComputerUseMCP"
NEW_FULL_ACCESS_DIR_NAME = "OpenComputerUse-FullAccess"
LEGACY_FULL_ACCESS_DIR_NAME = "GeminiComputerUse-FullAccess"
# Old profiles may still contain credentials after an upgrade. Protect both generations.
LEGACY_POLICY_DIR_NAME = "GeminiComputerUse"
PROTECTED_STATE_NAMES = (NEW_APP_DIR_NAME, NEW_FULL_ACCESS_DIR_NAME, LEGACY_APP_DIR_NAME,
                         LEGACY_FULL_ACCESS_DIR_NAME, LEGACY_POLICY_DIR_NAME, "GeminiComputerUseV2")
MIGRATION_MARKER = ".migrated-from-legacy.json"

CANONICAL_EXE_NAME = "opencomputeruse.exe"
PREVIOUS_EXE_NAME = "Open Computer Use.exe"
LEGACY_EXE_NAME = "Gemini MCP.exe"

_LOGGER = logging.getLogger(__name__)
_CACHE_LOCK = threading.Lock()
_CACHED_RESULTS: dict = {}
_FULL_ACCESS_SETTINGS = ("tabs.toml", "ego-backend.json", "tab-native")
_SKIP_SUFFIXES = (".tmp", ".lock")


@dataclass(frozen=True)
class MigrationResult:
    active_dir: Path
    migrated: bool = False
    already_migrated: bool = False
    failed: bool = False
    backup_dir: Path | None = None
    file_count: int = 0
    message: str = ""


def _default_os_base_dir() -> Path:
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support").resolve()
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
        return base.resolve()
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state) if xdg_state else (Path.home() / ".local" / "share")
    return base.resolve()


def protected_state_base() -> Path:
    """The real per-user state base, independent of per-instance overrides."""
    return _default_os_base_dir()


def migration_artifact_path(path: Path) -> bool:
    """Reserve migration sibling names, even before a concurrent migration creates them."""
    try:
        relative = path.absolute().relative_to(protected_state_base())
    except ValueError:
        return False
    if not relative.parts:
        return False
    name = relative.parts[0].casefold()
    prefixes = (LEGACY_APP_DIR_NAME + ".migration-backup-", LEGACY_FULL_ACCESS_DIR_NAME + ".migration-backup-",
                NEW_APP_DIR_NAME + ".migrating-", NEW_FULL_ACCESS_DIR_NAME + ".migrating-")
    return any(name.startswith(prefix.casefold()) for prefix in prefixes)


def _should_skip_file(path: Path) -> bool:
    name = path.name.lower()
    if name.endswith(_SKIP_SUFFIXES):
        return True
    if name in ("hub-boot.lock", MIGRATION_MARKER) or name.startswith(".tmp"):
        return True
    return False


def _redirected(path: Path) -> bool:
    try:
        info = path.lstat()
        return path.is_symlink() or bool(getattr(info, "st_file_attributes", 0) & 0x400)
    except FileNotFoundError:
        return False


def _copy_tree_verified(src_root, dst_root, *, copy_fn=None, allowed=None, native=False):
    actual_copy = copy_fn or shutil.copy2
    dst_root.mkdir(parents=True, exist_ok=False)
    count = 0
    for item in sorted(src_root.iterdir()):
        if allowed is not None and item.name not in allowed:
            continue
        if native and (item.name.casefold() in {"host.json", "instance.json"} or item.name.casefold().endswith(".exe") or item.name.casefold().startswith("connected-")):
            continue
        if _redirected(item) or _should_skip_file(item):
            continue
        target = dst_root / item.name
        if item.is_dir():
            count += _copy_tree_verified(item, target, copy_fn=copy_fn, native=native or (allowed is not None and item.name == "tab-native"))
        elif item.is_file():
            actual_copy(item, target)
            if not target.is_file() or target.stat().st_size != item.stat().st_size:
                raise OSError("State migration file verification failed")
            count += 1
    return count


def _merge_missing(stage, destination):
    if _redirected(destination) or not destination.is_dir():
        raise OSError("State migration destination is not a plain directory")
    count = 0
    for item in sorted(stage.iterdir()):
        target = destination / item.name
        if _redirected(target):
            continue
        if item.is_dir():
            if not target.exists():
                target.mkdir(exist_ok=True)
            if target.is_dir():
                count += _merge_missing(item, target)
        elif not target.exists():
            try:
                # Both files are on the same volume; hard-link creation never overwrites.
                if os.name == "nt":
                    item.rename(target)
                else:
                    os.link(item, target)
                count += 1
            except FileExistsError:
                pass
    return count


@contextmanager
def _migration_lock(new_dir):
    if os.name == "nt":
        import win32event
        import win32api
        normalized = str(new_dir).translate(str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        key = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]
        handle = win32event.CreateMutex(None, False, "Local\\OCUStateMigration_" + key)
        acquired = False
        try:
            acquired = win32event.WaitForSingleObject(handle, 60000) in (0, 0x80)
            if not acquired:
                raise TimeoutError("State migration lock timed out")
            yield
        finally:
            if acquired:
                win32event.ReleaseMutex(handle)
            win32api.CloseHandle(handle)
    else:
        import fcntl
        with (new_dir.parent / ("." + new_dir.name + ".migration.lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)


def _migrate_pair(base, new_name, legacy_name, *, copy_fn=None, allowed=None):
    new_dir, legacy_dir = base / new_name, base / legacy_name
    marker_path = new_dir / MIGRATION_MARKER
    base.mkdir(parents=True, exist_ok=True)
    with _migration_lock(new_dir):
        if _redirected(new_dir) or _redirected(legacy_dir):
            raise OSError("State migration refuses redirected directories")
        if marker_path.is_file():
            return MigrationResult(active_dir=new_dir, already_migrated=True)
        if not legacy_dir.is_dir():
            new_dir.mkdir(parents=True, exist_ok=True)
            return MigrationResult(active_dir=new_dir)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex
        backup_dir = base / f"{legacy_name}.migration-backup-{stamp}"
        staging_dir = base / f"{new_name}.migrating-{uuid.uuid4().hex}"
        try:
            _copy_tree_verified(legacy_dir, backup_dir, allowed=allowed)
            file_count = _copy_tree_verified(legacy_dir, staging_dir, copy_fn=copy_fn, allowed=allowed)
            if not new_dir.exists():
                staging_dir.rename(new_dir)
            else:
                file_count = _merge_missing(staging_dir, new_dir)
            marker_payload = {
                "schema_version": 1, "source": str(legacy_dir), "backup": str(backup_dir),
                "migrated_at": round(time.time(), 3), "file_count": file_count,
            }
            tmp_marker = new_dir / f".{MIGRATION_MARKER}.{uuid.uuid4().hex}.tmp"
            tmp_marker.write_text(json.dumps(marker_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp_marker, marker_path)
            return MigrationResult(active_dir=new_dir, migrated=True, backup_dir=backup_dir,
                                   file_count=file_count)
        except Exception as exc:
            active = new_dir if new_dir.is_dir() else legacy_dir
            msg = "\u72b6\u6001\u76ee\u5f55\u8fc1\u79fb\u5931\u8d25; retained existing state directory: " + type(exc).__name__
            _LOGGER.warning("%s", msg)
            return MigrationResult(active_dir=active, failed=True,
                                   backup_dir=backup_dir if backup_dir.exists() else None, message=msg)
        finally:
            if staging_dir.is_dir():
                shutil.rmtree(staging_dir, ignore_errors=True)


def resolve_and_migrate_state_dir(base_dir=None, *, env_override=None, copy_fn=None):
    override = env_override if env_override is not None else os.environ.get("GEMINI_MCP_STATE_DIR", "").strip()
    if override:
        return MigrationResult(active_dir=Path(override).expanduser().resolve())
    base = base_dir.resolve() if base_dir is not None else _default_os_base_dir()
    return _migrate_pair(base, NEW_APP_DIR_NAME, LEGACY_APP_DIR_NAME, copy_fn=copy_fn)


def resolve_and_migrate_full_access_dir(base_dir=None, *, copy_fn=None):
    base = base_dir.resolve() if base_dir is not None else _default_os_base_dir()
    return _migrate_pair(base, NEW_FULL_ACCESS_DIR_NAME, LEGACY_FULL_ACCESS_DIR_NAME,
                         copy_fn=copy_fn, allowed=_FULL_ACCESS_SETTINGS)


def _cached_dir(full_access=False):
    base = _default_os_base_dir()
    key = (base, full_access)
    with _CACHE_LOCK:
        if key not in _CACHED_RESULTS:
            result = resolve_and_migrate_full_access_dir(base) if full_access else resolve_and_migrate_state_dir(base, env_override="")
            if not result.failed:
                _CACHED_RESULTS[key] = result
            return result
        return _CACHED_RESULTS[key]


def get_cached_state_dir():
    override = os.environ.get("GEMINI_MCP_STATE_DIR", "").strip()
    if override:
        return MigrationResult(active_dir=Path(override).expanduser().resolve())
    return _cached_dir()


def get_cached_user_state_dir():
    """Resolve per-user state without a service-specific environment override."""
    return _cached_dir()


def get_cached_full_access_dir():
    return _cached_dir(full_access=True)


def reset_state_dir_cache():
    with _CACHE_LOCK:
        _CACHED_RESULTS.clear()


def resolve_desktop_exe(install_dir: Path) -> Path | None:
    """Locate the desktop console executable, preferring the new brand name over the legacy name."""
    root = Path(install_dir)
    for name in (CANONICAL_EXE_NAME, PREVIOUS_EXE_NAME, LEGACY_EXE_NAME):
        candidate = root / name
        if candidate.is_file():
            return candidate.resolve()
    return None
