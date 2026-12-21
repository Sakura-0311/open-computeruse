"""Dual-name executable lookup and idempotent state directory migration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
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

CANONICAL_EXE_NAME = "Open Computer Use.exe"
LEGACY_EXE_NAME = "Gemini MCP.exe"

_LOGGER = logging.getLogger(__name__)
_CACHE_LOCK = threading.Lock()
_CACHED_RESULT: MigrationResult | None = None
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


def _should_skip_file(path: Path) -> bool:
    name = path.name.lower()
    if name.endswith(_SKIP_SUFFIXES):
        return True
    if name == "hub-boot.lock" or name.startswith(".tmp"):
        return True
    return False


def _copy_tree_verified(
    src_root: Path,
    dst_root: Path,
    *,
    copy_fn: Callable[[Path, Path], None] | None = None,
) -> int:
    actual_copy = copy_fn or (lambda s, d: shutil.copy2(s, d))
    dst_root.mkdir(parents=True, exist_ok=True)
    copied_files = 0
    for item in sorted(src_root.rglob("*")):
        rel = item.relative_to(src_root)
        target = dst_root / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        if _should_skip_file(item):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        actual_copy(item, target)
        if not target.is_file() or target.stat().st_size != item.stat().st_size:
            raise OSError(f"迁移校验失败：{rel} 文件大小不一致。")
        copied_files += 1
    return copied_files


def _has_real_content(directory: Path) -> bool:
    if not directory.is_dir():
        return False
    try:
        for _ in directory.iterdir():
            return True
    except OSError:
        return False
    return False


def resolve_and_migrate_state_dir(
    base_dir: Path | None = None,
    *,
    env_override: str | None = None,
    copy_fn: Callable[[Path, Path], None] | None = None,
) -> MigrationResult:
    """Resolve OpenComputerUse state dir, migrating legacy GeminiComputerUseMCP once and safely."""
    override = env_override if env_override is not None else os.environ.get("GEMINI_MCP_STATE_DIR", "").strip()
    if override:
        return MigrationResult(active_dir=Path(override).expanduser().resolve())

    base = base_dir.resolve() if base_dir is not None else _default_os_base_dir()
    new_dir = (base / NEW_APP_DIR_NAME).resolve()
    legacy_dir = (base / LEGACY_APP_DIR_NAME).resolve()
    marker_path = new_dir / MIGRATION_MARKER

    # Already migrated or new directory already populated -> idempotent no-op.
    if marker_path.is_file() or _has_real_content(new_dir):
        return MigrationResult(active_dir=new_dir, already_migrated=True)

    # Fresh install (no legacy directory).
    if not legacy_dir.is_dir():
        new_dir.mkdir(parents=True, exist_ok=True)
        return MigrationResult(active_dir=new_dir)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    backup_dir = base / f"{LEGACY_APP_DIR_NAME}.migration-backup-{stamp}"
    staging_dir = base / f"{NEW_APP_DIR_NAME}.migrating-{os.getpid()}-{int(time.time() * 1000)}"
    created_new = False

    try:
        # 1. Backup legacy state directory first.
        _copy_tree_verified(legacy_dir, backup_dir)

        # 2. Copy into staging directory and verify byte sizes.
        file_count = _copy_tree_verified(legacy_dir, staging_dir, copy_fn=copy_fn)

        # 3. Promote staging into OpenComputerUse (removing empty placeholder if present).
        if new_dir.exists() and not _has_real_content(new_dir):
            new_dir.rmdir()
        if new_dir.exists():
            # Another process populated new_dir concurrently.
            shutil.rmtree(staging_dir, ignore_errors=True)
            return MigrationResult(active_dir=new_dir, already_migrated=True, backup_dir=backup_dir)

        staging_dir.rename(new_dir)
        created_new = True

        marker_payload = {
            "schema_version": 1,
            "source": str(legacy_dir),
            "backup": str(backup_dir),
            "migrated_at": round(time.time(), 3),
            "file_count": file_count,
        }
        tmp_marker = new_dir / f".{MIGRATION_MARKER}.{os.getpid()}.tmp"
        tmp_marker.write_text(json.dumps(marker_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_marker, marker_path)

        msg = f"已将旧状态目录 {LEGACY_APP_DIR_NAME} 迁移至 {NEW_APP_DIR_NAME}（共 {file_count} 个文件，已备份至 {backup_dir.name}）。"
        _LOGGER.info("%s", msg)
        return MigrationResult(
            active_dir=new_dir,
            migrated=True,
            backup_dir=backup_dir,
            file_count=file_count,
            message=msg,
        )
    except Exception as exc:
        shutil.rmtree(staging_dir, ignore_errors=True)
        if created_new:
            shutil.rmtree(new_dir, ignore_errors=True)
        err_msg = f"状态目录迁移失败，已回滚并继续使用旧目录 {legacy_dir}：{exc}"
        _LOGGER.warning("%s", err_msg)
        return MigrationResult(
            active_dir=legacy_dir,
            failed=True,
            backup_dir=backup_dir if backup_dir.exists() else None,
            message=err_msg,
        )


def get_cached_state_dir() -> MigrationResult:
    """Process-cached resolution so migration runs at most once per process."""
    global _CACHED_RESULT
    override = os.environ.get("GEMINI_MCP_STATE_DIR", "").strip()
    if override:
        return MigrationResult(active_dir=Path(override).expanduser().resolve())
    with _CACHE_LOCK:
        if _CACHED_RESULT is None:
            _CACHED_RESULT = resolve_and_migrate_state_dir()
        return _CACHED_RESULT


def reset_state_dir_cache() -> None:
    """Clear the cached migration result (used by tests)."""
    global _CACHED_RESULT
    with _CACHE_LOCK:
        _CACHED_RESULT = None


def resolve_desktop_exe(install_dir: Path) -> Path | None:
    """Locate the desktop console executable, preferring the new brand name over the legacy name."""
    root = Path(install_dir)
    for name in (CANONICAL_EXE_NAME, LEGACY_EXE_NAME):
        candidate = root / name
        if candidate.is_file():
            return candidate.resolve()
    return None
