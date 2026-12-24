"""Check unfinished desktop replacement before launching a service."""
import hashlib
import json
import os
import re
from pathlib import Path
import stat

UPDATE_RECOVERY_EXIT = 24
RECOVERY_MESSAGE = (
    "An update is in progress or recovery is pending. Wait for it to finish; "
    "if recovery is pending, run .state/update-recovery/Recover.ps1 locally before starting."
)


def _exists(path: Path) -> bool:
    # A marker directory, symlink, or unreadable marker also counts as pending.
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _regular(path: Path) -> bool:
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and not (
            getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        )
    except OSError:
        return False


def _desktop_directory() -> Path | None:
    if os.name != "nt":
        return None
    import ctypes
    buffer = ctypes.create_unicode_buffer(260)
    # CSIDL_DESKTOPDIRECTORY, the same physical folder the worker obtains.
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buffer) != 0:
        return None
    return Path(buffer.value) if buffer.value else None


def _target_identity(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _safe_handoff_file(path: Path) -> bool:
    if not path.is_absolute() or str(path).startswith("\\\\") or not _regular(path):
        return False
    for parent in path.parents:
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
            return False
    return True


def _checked_open_identity(source, path: Path) -> bool:
    info = os.fstat(source.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt

        get_path = ctypes.windll.kernel32.GetFinalPathNameByHandleW
        get_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
        get_path.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        count = get_path(msvcrt.get_osfhandle(source.fileno()), buffer, len(buffer), 0)
        if not 0 < count < len(buffer) or not buffer.value.startswith("\\\\?\\"):
            return False
        return _target_identity(Path(buffer.value[4:])) == _target_identity(path)
    return os.path.samestat(info, path.lstat())


def _verified_handoff(path: Path) -> bool:
    try:
        path = path.absolute()
        if not _safe_handoff_file(path):
            return False
        with path.open("rb") as source:
            if not _checked_open_identity(source, path):
                return False
            raw = source.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            return False
        rows = json.loads(raw.decode("utf-8"))
        if not isinstance(rows, list) or not rows:
            return False
        install = path.parent.parent.parent
        canonical = _target_identity(install / "opencomputeruse.exe")
        targets: dict[str, tuple[Path, str]] = {}
        desktop_digest = None
        for row in rows:
            if not isinstance(row, dict) or row.get("attempted") is not True:
                return False
            relative = row.get("rel")
            digest = row.get("newHash")
            if not isinstance(relative, str) or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
                return False
            pieces = relative.replace("\\", "/").split("/")
            if any(not part or part.endswith((".", " ")) or re.search(r'[:<>"|?*\x00-\x1f]', part)
                   or re.match(r"(?i)^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", part)
                   for part in pieces):
                return False
            target = install.joinpath(*pieces)
            if "desktopEntry" in row:
                desktop = _desktop_directory()
                recorded = row["desktopEntry"]
                if (desktop_digest is not None or desktop is None or row.get("existed") is not True
                        or len(pieces) != 1 or relative.casefold() not in {"opencomputeruse.exe", "open computer use.exe", "gemini mcp.exe"}
                        or not isinstance(recorded, str)):
                    return False
                target = desktop / relative
                if (not target.is_absolute() or not Path(recorded).is_absolute()
                        or recorded.casefold() != str(target).casefold()
                        or Path(recorded).name.casefold() != relative.casefold()
                        or _target_identity(target).startswith(_target_identity(install).rstrip(os.sep) + os.sep)):
                    return False
                desktop_digest = digest
            identity = _target_identity(target)
            if identity in targets or not _safe_handoff_file(target):
                return False
            targets[identity] = (target, digest)
        if desktop_digest is not None and (canonical not in targets or targets[canonical][1] != desktop_digest):
            return False
        for target, digest in targets.values():
            with target.open("rb") as source:
                if not _checked_open_identity(source, target) or hashlib.file_digest(source, "sha256").hexdigest() != digest:
                    return False
        return True
    except (OSError, ValueError, TypeError, UnicodeError):
        return False



def _lock_state(lock: Path) -> str:
    if os.name == "nt":
        # The native API preserves the distinction between an exclusive sharing
        # conflict and ACL/access failures that the CRT can collapse to EACCES.
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        create.restype = wintypes.HANDLE
        close = kernel.CloseHandle
        close.argtypes = (wintypes.HANDLE,)
        close.restype = wintypes.BOOL
        handle = create(str(lock), 0x80000000, 7, None, 3, 0x00200000, None)
        if handle != ctypes.c_void_p(-1).value:
            close(handle)
            return "available"
        error = ctypes.get_last_error()
        if error in (32, 33):
            return "busy"
        if error in (2, 3):
            return "missing"
        return "unknown"
    try:
        with lock.open("rb"):
            return "available"
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unknown"


def update_recovery_pending(root: Path) -> bool:
    state = Path(root) / ".state"
    pending = state / "update-recovery" / "journal.json"
    verified = state / "update-recovery" / "journal-verified.json"
    lock = state / "update-recovery.lock"
    if _exists(pending):
        return True
    if not _exists(lock):
        return False
    if not _regular(lock):
        return True
    status = _lock_state(lock)
    if status in {"available", "missing"}:
        return _exists(pending)
    # Only a real share violation permits the verified atomic commit handoff;
    # permissions and other filesystem failures must not unlock service start.
    return _exists(pending) or status != "busy" or not _verified_handoff(verified)
