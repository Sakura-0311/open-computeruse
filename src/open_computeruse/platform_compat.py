"""Cross-platform OS abstraction layer for Windows and macOS."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
import hashlib
import ntpath
import os
from pathlib import Path
import posixpath
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable


_WAIT_OBJECT_0 = 0x00000000
_WAIT_ABANDONED = 0x00000080
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def is_windows() -> bool:
    return sys.platform == "win32"


def is_macos() -> bool:
    return sys.platform == "darwin"


def get_app_state_dir(app_name: str | None = None) -> Path:
    """Return the fixed per-user state/configuration directory for the current OS.

    Defaults to ``OpenComputerUse`` and performs one-shot idempotent migration
    from the previous state directory when present.
    """
    from .state_migration import (LEGACY_APP_DIR_NAME, NEW_APP_DIR_NAME, get_cached_state_dir,
                                  LEGACY_FULL_ACCESS_DIR_NAME, NEW_FULL_ACCESS_DIR_NAME, get_cached_full_access_dir)

    if app_name is None or app_name in (NEW_APP_DIR_NAME, LEGACY_APP_DIR_NAME):
        return get_cached_state_dir().active_dir
    if app_name in (NEW_FULL_ACCESS_DIR_NAME, LEGACY_FULL_ACCESS_DIR_NAME):
        return get_cached_full_access_dir().active_dir

    if is_macos():
        return (Path.home() / "Library" / "Application Support" / app_name).resolve()

    if is_windows():
        local_app_data = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
        return (base / app_name).resolve()

    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state) if xdg_state else (Path.home() / ".local" / "share")
    return (base / app_name).resolve()


def _mutex_name_for_path(runtime_path: Path) -> str:
    digest = hashlib.sha256(str(runtime_path.resolve()).encode("utf-8", errors="replace")).hexdigest()[:16]
    return f"Local\\OpenComputerUseHub_{digest}"


class LocalHubMutex:
    """Cross-process startup mutex (Windows Named Mutex / POSIX fcntl.flock)."""

    def __init__(self, runtime_path: Path | None = None, *, timeout_s: float = 15.0) -> None:
        default_path = get_app_state_dir() / "hub-runtime.json"
        self.runtime_path = (runtime_path or default_path).resolve()
        self.timeout_s = max(0.5, float(timeout_s))
        self.name = _mutex_name_for_path(self.runtime_path)
        self.lock_file_path = self.runtime_path.parent / "hub-boot.lock"
        self._handle: Any = None
        self._kernel32: Any = None
        self._fd: int | None = None
        self._acquired = False
        self._fallback_lock = threading.Lock()

    def __enter__(self) -> LocalHubMutex:
        if is_windows():
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
            kernel32.ReleaseMutex.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
            kernel32.CloseHandle.restype = wintypes.BOOL

            handle = kernel32.CreateMutexW(None, False, self.name)
            if not handle:
                err = ctypes.get_last_error()
                raise OSError(err, f"CreateMutexW failed for {self.name}")
            self._kernel32 = kernel32
            self._handle = handle
            wait_ms = max(1, int(self.timeout_s * 1000))
            rc = kernel32.WaitForSingleObject(handle, wait_ms)
            if rc not in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
                kernel32.CloseHandle(handle)
                self._handle = None
                raise TimeoutError(f"Timed out waiting for local hub mutex ({self.name}, rc={rc}).")
            self._acquired = True
            return self

        import fcntl

        self.lock_file_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.lock_file_path), os.O_CREAT | os.O_RDWR, 0o600)
        deadline = time.monotonic() + self.timeout_s
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._fd = fd
                self._acquired = True
                return self
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    raise TimeoutError(f"Timed out waiting for POSIX hub file lock ({self.lock_file_path}).")
                time.sleep(0.05)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if is_windows():
            if self._handle and self._kernel32 is not None:
                try:
                    if self._acquired:
                        self._kernel32.ReleaseMutex(self._handle)
                finally:
                    self._acquired = False
                    self._kernel32.CloseHandle(self._handle)
                    self._handle = None
            return

        if self._fd is not None:
            try:
                if self._acquired:
                    import fcntl

                    with suppress(OSError):
                        fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                self._acquired = False
                with suppress(OSError):
                    os.close(self._fd)
                self._fd = None


def subprocess_creation_kwargs() -> dict[str, Any]:
    """Return OS-appropriate subprocess tree isolation kwargs."""
    if is_windows():
        flags = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
        return {"creationflags": flags}
    return {"start_new_session": True}


def terminate_process_tree(
    pid: int | None = None,
    *,
    proc: Any = None,
    job: Any = None,
    runner: Callable[..., Any] = subprocess.run,
    timeout_s: float = 2.0,
) -> None:
    """Cleanly terminate a subprocess and its descendants on Windows or POSIX/macOS."""
    if is_windows():
        if proc is not None and pid is None:
            pid = getattr(proc, "pid", None)
        if proc is not None:
            with suppress(Exception):
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=timeout_s)
                    except subprocess.TimeoutExpired:
                        if pid and pid > 0:
                            with suppress(OSError, subprocess.SubprocessError):
                                runner(
                                    ["taskkill", "/T", "/F", "/PID", str(int(pid))],
                                    stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL,
                                    timeout=5.0,
                                    shell=False,
                                    creationflags=_CREATE_NO_WINDOW,
                                )
                        with suppress(Exception):
                            proc.kill()
        elif pid and pid > 0:
            with suppress(OSError, subprocess.SubprocessError):
                runner(
                    ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5.0,
                    shell=False,
                    creationflags=_CREATE_NO_WINDOW,
                )
        if job is not None:
            with suppress(Exception):
                job.close()
        return

    target_pid = pid or getattr(proc, "pid", None)
    if target_pid and int(target_pid) > 0:
        pgid = int(target_pid)
        with suppress(OSError):
            pgid = os.getpgid(int(target_pid))
        with suppress(OSError):
            os.killpg(pgid, signal.SIGTERM)
        need_kill = True
        if proc is not None:
            try:
                proc.wait(timeout=timeout_s)
                need_kill = False
            except subprocess.TimeoutExpired:
                need_kill = True
            except Exception:
                need_kill = True
        else:
            time.sleep(min(0.2, timeout_s))
        if need_kill:
            sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
            with suppress(OSError):
                os.killpg(pgid, sigkill)
    if job is not None:
        with suppress(Exception):
            job.close()


class ProcessTreeManager:
    """Unified wrapper managing a child process tree (Windows Job Object / POSIX pgid)."""

    def __init__(self, job_factory: Callable[[], Any] | None = None) -> None:
        self._job_factory = job_factory
        self._job: Any = None

    def attach(self, proc: Any) -> Any:
        if not is_windows():
            return None
        factory = self._job_factory
        if factory is None:
            from .worker_job import WorkerJob

            factory = WorkerJob
        job = factory()
        job.add_process(proc.pid)
        self._job = job
        return job

    def terminate(
        self,
        proc: Any = None,
        *,
        pid: int | None = None,
        runner: Callable[..., Any] = subprocess.run,
        timeout_s: float = 2.0,
    ) -> None:
        job = self._job
        self._job = None
        terminate_process_tree(pid, proc=proc, job=job, runner=runner, timeout_s=timeout_s)


def normalize_lock_path(raw_path: str) -> tuple[str, str]:
    """Resolve and normalize an absolute path for cross-agent lock collision checks."""
    if is_windows():
        cleaned = (raw_path or "").strip().strip('"').replace("/", "\\")
        if not cleaned:
            raise ValueError("Lock path must not be empty.")
        drive, tail = ntpath.splitdrive(cleaned)
        if not drive or not tail.startswith("\\"):
            raise ValueError(f"Lock path must be an absolute path (got {raw_path!r}).")

        probe = cleaned
        suffix_parts: list[str] = []
        while True:
            if os.path.exists(probe):
                try:
                    resolved_base = os.path.realpath(probe)
                except OSError:
                    resolved_base = ntpath.normpath(probe)
                break
            parent, leaf = ntpath.split(probe)
            if parent == probe:
                resolved_base = ntpath.normpath(probe)
                break
            if leaf:
                suffix_parts.append(leaf)
            probe = parent

        display = ntpath.join(resolved_base, *reversed(suffix_parts)) if suffix_parts else resolved_base
        display = ntpath.normpath(display)
        drive_disp, tail_disp = ntpath.splitdrive(display)
        if tail_disp and tail_disp != "\\":
            display = f"{drive_disp}{tail_disp.rstrip('\\')}"
        return display, display.lower()

    cleaned = (raw_path or "").strip().strip('"')
    if not cleaned:
        raise ValueError("Lock path must not be empty.")
    if not posixpath.isabs(cleaned):
        raise ValueError(f"Lock path must be an absolute path (got {raw_path!r}).")

    probe = cleaned
    suffix_parts = []
    while True:
        if os.name != "nt" and os.path.exists(probe):
            try:
                resolved_base = os.path.realpath(probe)
            except OSError:
                resolved_base = posixpath.normpath(probe)
            break
        parent, leaf = posixpath.split(probe)
        if parent == probe:
            resolved_base = posixpath.normpath(probe)
            break
        if leaf:
            suffix_parts.append(leaf)
        probe = parent

    display = posixpath.join(resolved_base, *reversed(suffix_parts)) if suffix_parts else resolved_base
    display = posixpath.normpath(display)
    if display != "/":
        display = display.rstrip("/")
    return display, display


def paths_conflict(norm_a: str, norm_b: str) -> bool:
    """Return True if two normalized paths are equal or ancestor/descendant."""
    if norm_a == norm_b:
        return True
    sep = "\\" if is_windows() else "/"
    prefix_a = norm_a if norm_a.endswith(sep) else f"{norm_a}{sep}"
    prefix_b = norm_b if norm_b.endswith(sep) else f"{norm_b}{sep}"
    return prefix_a.startswith(prefix_b) or prefix_b.startswith(prefix_a)


def protected_system_roots(worktrees_root: Path | None = None) -> tuple[Path, ...]:
    """Return OS-specific protected directories that must never be used as git worktree/repo targets."""
    roots: list[Path] = []
    if worktrees_root is not None:
        roots.append(worktrees_root)

    from .state_migration import PROTECTED_STATE_NAMES as app_dir_names, protected_state_base

    if is_macos():
        app_support = Path.home() / "Library" / "Application Support"
        for name in app_dir_names:
            roots.append((app_support / name).resolve())
        for posix_root in ("/System", "/Library", "/usr", "/bin", "/sbin"):
            roots.append(Path(posix_root))
    elif is_windows():
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            lad = Path(local_app_data).resolve()
            for name in app_dir_names:
                roots.append((lad / name).resolve())
        for env_key in ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
            val = os.environ.get(env_key, "").strip()
            if val:
                roots.append(Path(val).resolve())
    else:
        base = protected_state_base()
        for name in app_dir_names:
            roots.append((base / name).resolve())
        for posix_root in ("/usr", "/bin", "/sbin", "/etc"):
            roots.append(Path(posix_root))

    policy_home = os.environ.get("GEMINI_CU_HOME", "").strip()
    if policy_home and Path(policy_home).is_absolute():
        roots.append(Path(policy_home).resolve())
    return tuple(roots)


def is_protected_directory(candidate: Path, *, worktrees_root: Path | None = None) -> bool:
    """Return True if candidate is a root directory or lies inside an OS/app protected directory."""
    from .state_migration import migration_artifact_path
    if len(candidate.parts) <= 1 or migration_artifact_path(candidate):
        return True
    for protected in protected_system_roots(worktrees_root):
        if candidate == protected or candidate.is_relative_to(protected):
            return True
    return False
