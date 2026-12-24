"""Managed per-repo git worktree isolation with path validation and per-repo locking."""

from __future__ import annotations

import asyncio
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import threading
import time
from typing import Any

from .oauth import default_user_data_dir
from .platform_compat import (
    is_protected_directory,
    is_windows,
    protected_system_roots,
    subprocess_creation_kwargs,
)

_GIT_REF_RE = re.compile(r"^(?!-)[A-Za-z0-9][A-Za-z0-9._/@^{}~-]{0,127}$")
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_GIT_TIMEOUT_SECONDS = 30.0


def default_worktrees_root(base_dir: Path | None = None) -> Path:
    override = os.environ.get("GEMINI_MCP_WORKTREES_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    parent = base_dir.resolve() if base_dir is not None else default_user_data_dir().resolve()
    return (parent / "worktrees").resolve()


def _creation_flags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_OPTIONAL_LOCKS", "0")
    return env


def _protected_roots(worktrees_root: Path) -> tuple[Path, ...]:
    return protected_system_roots(worktrees_root)


def _has_reparse_point(path: Path) -> bool:
    if os.name != "nt":
        return False
    for node in (*reversed(path.parents), path):
        try:
            attrs = node.lstat().st_file_attributes
        except OSError:
            continue
        if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return True
    return False


def validate_repo_path(raw_path: str, *, worktrees_root: Path | None = None) -> Path:
    text = (raw_path or "").strip()
    if not text:
        raise ValueError("repo_path must not be empty.")
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        raise ValueError(f"repo_path must be an absolute path (got {raw_path!r}).")
    if _has_reparse_point(candidate):
        raise ValueError("Redirected or reparse-point repo_path directories are not allowed.")
    resolved = candidate.resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError(f"repo_path is not an existing directory: {resolved}")
    if len(resolved.parts) <= 1:
        raise ValueError("Filesystem drive roots cannot be used as repo_path.")
    wt_root = (worktrees_root or default_worktrees_root()).resolve()
    if is_protected_directory(resolved, worktrees_root=wt_root):
        raise ValueError(f"Protected directory cannot be used as repo_path: {resolved}")

    proc = _run_git_sync(["rev-parse", "--show-toplevel"], cwd=resolved)
    if proc.returncode != 0 or not proc.stdout.strip():
        detail = (proc.stderr or proc.stdout or "").strip()
        raise ValueError(f"repo_path is not a valid Git repository: {detail or resolved}")
    return resolved


def validate_base_ref(base_ref: str | None) -> str | None:
    if base_ref is None:
        return None
    cleaned = base_ref.strip()
    if not cleaned:
        return None
    if ".." in cleaned or "\\" in cleaned or any(ch.isspace() for ch in cleaned) or not _GIT_REF_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid Git base_ref: {base_ref!r}")
    return cleaned


def _repo_slug(repo_path: Path) -> str:
    stem = _SAFE_SLUG_RE.sub("-", repo_path.name).strip("-.") or "repo"
    key = str(repo_path).lower() if is_windows() else str(repo_path)
    digest = sha256(key.encode("utf-8", errors="replace")).hexdigest()[:8]
    return f"{stem[:36]}-{digest}"


from .remote_commit import commit_capability, remote_commit_guard, verify_remote_mutation


def _run_git_sync(args: list[str], *, cwd: Path, timeout_s: float = _GIT_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    git_exe = shutil.which("git") or "git"
    mutation = args[:2] in (["worktree", "add"], ["worktree", "remove"], ["branch", "-d"])
    if mutation and commit_capability.get() is not None:
        verify_remote_mutation()
        # Repo lock is already held by caller; launch under epoch guard,
        # release before waiting for Git completion.
        with remote_commit_guard():
            proc = subprocess.Popen(
                [git_exe, *args], cwd=str(cwd), env=_git_env(),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace", shell=False,
                **subprocess_creation_kwargs(),
            )
        with proc:
            try:
                stdout, stderr = proc.communicate(timeout=timeout_s)
            except BaseException:
                proc.kill()
                proc.communicate()
                raise
            return subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)
    return subprocess.run(
        [git_exe, *args],
        cwd=str(cwd),
        env=_git_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        shell=False,
        **subprocess_creation_kwargs(),
    )


class WorktreeManager:
    """Thread-safe / asyncio-safe git worktree lifecycle manager."""

    def __init__(self, worktrees_root: Path | None = None) -> None:
        self.worktrees_root = default_worktrees_root() if worktrees_root is None else worktrees_root.resolve()
        self.worktrees_root.mkdir(parents=True, exist_ok=True)
        self._guard = threading.Lock()
        self._repo_locks: dict[str, asyncio.Lock] = {}

    def _get_repo_lock(self, repo_path: Path) -> asyncio.Lock:
        key = str(repo_path.resolve()).lower()
        with self._guard:
            lock = self._repo_locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._repo_locks[key] = lock
            return lock

    def _create_worktree_sync(self, repo_path: Path, task_id: str, base_ref: str | None) -> tuple[Path, str]:
        safe_task = _SAFE_SLUG_RE.sub("-", task_id).strip("-.")
        if not safe_task:
            raise ValueError("Invalid task_id for worktree.")
        target_dir = self.worktrees_root / _repo_slug(repo_path) / safe_task
        if (not target_dir.is_relative_to(self.worktrees_root)
                or _has_reparse_point(target_dir) or target_dir.is_symlink()
                or target_dir.resolve(strict=False) != target_dir):
            raise ValueError("The expected worktree path has been redirected.")
        verify_remote_mutation()
        with remote_commit_guard():
            target_dir.parent.mkdir(parents=True, exist_ok=True)
        if _has_reparse_point(target_dir) or target_dir.resolve(strict=False) != target_dir:
            raise ValueError("The expected worktree path changed before creation.")
        branch_name = f"agent/{safe_task}"

        if target_dir.exists():
            if _has_reparse_point(target_dir) or not self._registered_worktree(repo_path, target_dir, branch_name):
                raise ValueError("Worktree target exists with unknown ownership; no directory was removed.")
            return target_dir, branch_name

        # Check whether the branch already exists locally; reuse or attach cleanly.
        branch_check = _run_git_sync(["show-ref", "--verify", "--quiet", f"refs/heads/{branch_name}"], cwd=repo_path)
        if branch_check.returncode == 0:
            cmd = ["worktree", "add", str(target_dir), branch_name]
        else:
            cmd = ["worktree", "add", "-b", branch_name, str(target_dir)]
            if base_ref:
                cmd.append(base_ref)
        proc = _run_git_sync(cmd, cwd=repo_path)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "git worktree add failed").strip()
            raise RuntimeError(f"WORKTREE_CREATE_FAILED: {detail}")
        return target_dir, branch_name

    async def create_worktree_async(
        self, *, repo_path: str, task_id: str, base_ref: str | None = None,
    ) -> dict[str, str]:
        validated_repo = validate_repo_path(repo_path, worktrees_root=self.worktrees_root)
        validated_ref = validate_base_ref(base_ref)
        lock = self._get_repo_lock(validated_repo)
        async with lock:
            target_dir, branch_name = await asyncio.to_thread(
                self._create_worktree_sync, validated_repo, task_id, validated_ref,
            )
        return {
            "repo_path": str(validated_repo),
            "worktree_path": str(target_dir),
            "branch_name": branch_name,
        }

    def inspect_status_sync(self, worktree_path: Path) -> list[str]:
        if not worktree_path.is_dir():
            return []
        proc = _run_git_sync(["status", "--short"], cwd=worktree_path)
        if proc.returncode != 0:
            return []
        return [line.rstrip() for line in proc.stdout.splitlines() if line.strip()]

    def _registered_worktree(self, repo_path: Path, worktree_path: Path, branch_name: str) -> bool:
        """Match Git's actual worktree registry, not an arbitrary filesystem path."""
        registered = _run_git_sync(["worktree", "list", "--porcelain", "-z"], cwd=repo_path)
        if registered.returncode:
            return False
        for block in registered.stdout.split("\x00\x00"):
            fields = block.split("\x00")
            if any(field.startswith(("locked", "prunable")) for field in fields):
                continue
            paths = [field[9:] for field in fields if field.startswith("worktree ")]
            branches = [field[7:] for field in fields if field.startswith("branch ")]
            if (len(paths) == 1 and Path(paths[0]).absolute() == worktree_path
                    and branches == [f"refs/heads/{branch_name}"]):
                return True
        return False

    def _cleanup_worktree_sync(self, repo_path: Path, worktree_path: Path, branch_name: str, *,
                               task_id: str, verify, force: bool = False) -> dict[str, Any]:
        def denied(code, message, **extra):
            return {"ok": False, "cleaned": False, "error_code": code, "reason": message, **extra}
        verify()
        slug = _SAFE_SLUG_RE.sub("-", task_id).strip("-.")
        expected = self.worktrees_root / _repo_slug(repo_path) / slug
        if (not slug or branch_name != f"agent/{slug}" or worktree_path != expected or worktree_path == repo_path
                or _has_reparse_point(self.worktrees_root) or _has_reparse_point(worktree_path)
                or worktree_path.is_symlink() or not worktree_path.is_dir()
                or worktree_path.resolve(strict=True) != expected or not self._registered_worktree(repo_path, worktree_path, branch_name)):
            return denied("WORKTREE_UNVERIFIED", "Worktree path, branch, or Git registration could not be verified.")
        porcelain = _run_git_sync(["status", "--porcelain", "--untracked-files=all", "--ignored=matching"], cwd=worktree_path)
        if porcelain.returncode != 0:
            return denied("WORKTREE_UNVERIFIED", "Could not inspect worktree status.")
        dirty = [line.rstrip() for line in porcelain.stdout.splitlines() if line.strip()]
        if dirty:
            return denied("WORKTREE_DIRTY", "Uncommitted, untracked or ignored worktree content must be preserved; force is not permitted.",
                          dirty_files=dirty)
        verify()
        if _has_reparse_point(worktree_path) or worktree_path.resolve(strict=True) != expected or not self._registered_worktree(repo_path, worktree_path, branch_name):
            return denied("WORKTREE_UNVERIFIED", "Worktree identity changed before cleanup.")
        # Git's own non-force remove rechecks dirtiness and refuses unsafe changes.
        # Never bypass Git with recursive deletion or prune unrelated worktrees.
        remove = _run_git_sync(["worktree", "remove", str(worktree_path)], cwd=repo_path)
        if remove.returncode or worktree_path.exists():
            return denied("WORKTREE_REMOVE_FAILED", "Git did not confirm removal.", outcome_unknown=True)
        # A clean checkout may still have unmerged commits. Keep its branch
        # unless Git independently verifies that ordinary branch -d is safe.
        verify()
        deleted = _run_git_sync(["branch", "-d", "--", branch_name], cwd=repo_path)
        return {"ok": True, "cleaned": True, "worktree_path": str(worktree_path),
                "branch_name": branch_name, "branch_deleted": deleted.returncode == 0}

    async def cleanup_worktree_async(self, *, repo_path: str, worktree_path: str, branch_name: str,
                                     task_id: str, verify, force: bool = False) -> dict[str, Any]:
        verify()
        raw_repo, raw_wt = Path(repo_path), Path(worktree_path)
        if (not raw_repo.is_absolute() or not raw_wt.is_absolute() or _has_reparse_point(raw_repo)
                or _has_reparse_point(raw_wt) or raw_repo.is_symlink() or raw_wt.is_symlink()):
            return {"ok":False,"cleaned":False,"error_code":"WORKTREE_UNVERIFIED"}
        try:
            repo = validate_repo_path(repo_path, worktrees_root=self.worktrees_root)
            wt = raw_wt.absolute()
        except (OSError, ValueError):
            return {"ok": False,"cleaned":False,"error_code":"WORKTREE_UNVERIFIED"}
        lock = self._get_repo_lock(repo)
        async with lock:
            return await asyncio.to_thread(self._cleanup_worktree_sync, repo, wt, branch_name,
                                           task_id=task_id, verify=verify, force=force)
