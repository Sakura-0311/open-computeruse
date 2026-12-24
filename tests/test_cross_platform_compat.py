"""Tests for Mac Phase 1 platform compatibility layer, dependency isolation, and desktop backend."""

from __future__ import annotations

import ast
import os
from pathlib import Path, PurePosixPath
import signal
import subprocess
import sys
import tomllib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from open_computeruse import (
    coordination,
    desktop_backend,
    full_access_shell,
    platform_compat,
    tailscale_funnel,
)
from open_computeruse.core import ActionRejected, Controls
from open_computeruse.desktop_backend import (
    DesktopBackend,
    MacOSBackend,
    TccPermissionStatus,
    WindowsBackend,
    create_desktop_backend,
)
from open_computeruse.macos_permissions import check_macos_permissions
from open_computeruse.state import LocalState


REPO_ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_os_dependency_isolation() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = pyproject["project"]["dependencies"]

    win_only = [d for d in deps if d.startswith("comtypes") or d.startswith("winrt-")]
    assert len(win_only) >= 5
    for dep in win_only:
        assert "sys_platform == 'win32'" in dep, f"Windows dependency lacks win32 marker: {dep}"

    expected_pyobjc = {
        "pyobjc-core",
        "pyobjc-framework-Quartz",
        "pyobjc-framework-Cocoa",
        "pyobjc-framework-ApplicationServices",
        "pyobjc-framework-Vision",
    }
    found_pyobjc: set[str] = set()
    for dep in deps:
        for pkg in expected_pyobjc:
            if dep.startswith(pkg):
                found_pyobjc.add(pkg)
                assert "sys_platform == 'darwin'" in dep, f"macOS dependency lacks darwin marker: {dep}"
    assert found_pyobjc == expected_pyobjc

    optional_capture = pyproject["project"]["optional-dependencies"]["capture"]
    for dep in optional_capture:
        assert "sys_platform == 'win32'" in dep


def test_core_modules_have_no_unguarded_windows_top_level_calls() -> None:
    src_dir = REPO_ROOT / "src" / "open_computeruse"
    forbidden = ("WinDLL", "windll", "WINFUNCTYPE", "msvcrt", "winreg", "comtypes", "winrt")
    offenders: list[tuple[str, str]] = []
    for path in sorted(src_dir.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, str(path))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Try)):
                continue
            if isinstance(node, ast.If):
                cond = ast.get_source_segment(source, node.test) or ""
                if any(token in cond for token in ("nt", "win32", "is_windows")):
                    continue
            if isinstance(node, ast.ClassDef):
                for member in node.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    segment = ast.get_source_segment(source, member) or ""
                    if any(sym in segment for sym in forbidden):
                        offenders.append((path.name, f"{node.name}: {segment.splitlines()[0]}"))
                continue
            segment = ast.get_source_segment(source, node) or ""
            if any(sym in segment for sym in forbidden):
                offenders.append((path.name, segment.splitlines()[0]))
    assert offenders == []


def test_get_app_state_dir_windows_and_macos(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GEMINI_MCP_STATE_DIR", raising=False)

    from open_computeruse.state_migration import reset_state_dir_cache

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    reset_state_dir_cache()
    with patch.object(platform_compat.sys, "platform", "win32"):
        win_dir = platform_compat.get_app_state_dir()
        assert win_dir == (tmp_path / "LocalAppData" / "OpenComputerUse").resolve()

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    reset_state_dir_cache()
    with (
        patch.object(platform_compat.sys, "platform", "darwin"),
        patch.object(platform_compat.Path, "home", return_value=tmp_path / "Users" / "alice"),
    ):
        mac_dir = platform_compat.get_app_state_dir()
        assert mac_dir == (
            tmp_path / "Users" / "alice" / "Library" / "Application Support" / "OpenComputerUse"
        ).resolve()

    reset_state_dir_cache()
    override = tmp_path / "custom-state"
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(override))
    with patch.object(platform_compat.sys, "platform", "darwin"):
        assert platform_compat.get_app_state_dir() == override.resolve()


def test_local_hub_mutex_posix_flock(tmp_path: Path) -> None:
    calls: list[tuple[str, int]] = []
    fake_fcntl = SimpleNamespace(
        LOCK_EX=2,
        LOCK_NB=4,
        LOCK_UN=8,
        flock=lambda fd, op: calls.append(("flock", op)),
    )
    runtime_path = tmp_path / "hub-runtime.json"

    with (
        patch.object(platform_compat.sys, "platform", "darwin"),
        patch.dict(sys.modules, {"fcntl": fake_fcntl}),
    ):
        with platform_compat.LocalHubMutex(runtime_path, timeout_s=0.5) as mutex:
            assert mutex.lock_file_path == tmp_path / "hub-boot.lock"
            assert mutex.lock_file_path.exists()
            assert ("flock", fake_fcntl.LOCK_EX | fake_fcntl.LOCK_NB) in calls
        assert ("flock", fake_fcntl.LOCK_UN) in calls

        def busy_flock(fd: int, op: int) -> None:
            raise BlockingIOError("already locked")

        fake_fcntl.flock = busy_flock
        with pytest.raises(TimeoutError):
            with platform_compat.LocalHubMutex(runtime_path, timeout_s=0.5):
                pass


def test_process_tree_kwargs_and_posix_killpg() -> None:
    with patch.object(platform_compat.sys, "platform", "darwin"):
        assert platform_compat.subprocess_creation_kwargs() == {"start_new_session": True}

        mock_proc = MagicMock()
        mock_proc.pid = 43210
        mock_proc.wait.side_effect = [subprocess.TimeoutExpired(cmd="zsh", timeout=2.0), 0]

        signals: list[tuple[int, int]] = []
        sigterm = getattr(signal, "SIGTERM", 15)
        sigkill = getattr(signal, "SIGKILL", sigterm)

        with (
            patch.object(platform_compat.os, "getpgid", return_value=43210, create=True),
            patch.object(
                platform_compat.os,
                "killpg",
                side_effect=lambda pgid, sig: signals.append((pgid, sig)),
                create=True,
            ),
        ):
            platform_compat.terminate_process_tree(proc=mock_proc, timeout_s=0.1)

        assert signals == [(43210, sigterm), (43210, sigkill)]

    with patch.object(platform_compat.sys, "platform", "win32"):
        kwargs = platform_compat.subprocess_creation_kwargs()
        assert "creationflags" in kwargs
        assert kwargs["creationflags"] & platform_compat._CREATE_NO_WINDOW


def test_normalize_lock_path_and_conflict_per_os() -> None:
    with patch.object(platform_compat.sys, "platform", "darwin"):
        disp_a, key_a = coordination.normalize_windows_path("/Users/Alice/Repo/")
        disp_b, key_b = coordination.normalize_windows_path("/Users/alice/repo")
        _, key_child = coordination.normalize_windows_path("/Users/Alice/Repo/src")
        assert disp_a == "/Users/Alice/Repo"
        assert key_a == "/Users/Alice/Repo"
        assert key_b == "/Users/alice/repo"
        assert key_a != key_b
        assert coordination.paths_conflict(key_a, key_child) is True
        assert coordination.paths_conflict(key_a, key_b) is False
        with pytest.raises(ValueError):
            coordination.normalize_windows_path("relative/path")

    with patch.object(platform_compat.sys, "platform", "win32"):
        _, win_a = coordination.normalize_windows_path("C:\\Work\\Project\\")
        _, win_b = coordination.normalize_windows_path("c:/work/project/src")
        assert win_a == "c:\\work\\project"
        assert coordination.paths_conflict(win_a, win_b) is True


def test_is_protected_directory_macos_and_windows(tmp_path: Path) -> None:
    fake_home = (tmp_path / "Users" / "alice").resolve()
    with (
        patch.object(platform_compat.sys, "platform", "darwin"),
        patch.object(platform_compat.Path, "home", return_value=fake_home),
    ):
        for blocked in (
            Path("/"),
            Path("/System"),
            Path("/System/Library"),
            Path("/Library"),
            Path("/usr"),
            Path("/bin"),
            Path("/sbin"),
            fake_home / "Library" / "Application Support" / "GeminiComputerUseMCP",
        ):
            assert platform_compat.is_protected_directory(blocked) is True, f"Expected protected: {blocked}"
        assert platform_compat.is_protected_directory(fake_home / "code" / "my-app") is False


def test_desktop_backend_selection_and_macos_tcc(tmp_path: Path) -> None:
    with patch.object(desktop_backend, "is_macos", return_value=True):
        backend = create_desktop_backend()
        assert isinstance(backend, MacOSBackend)
        assert isinstance(backend, DesktopBackend)
        assert isinstance(backend.is_interactive(), bool)  # console presence is environment-dependent
        tcc = backend.check_permissions()
        assert isinstance(tcc, TccPermissionStatus)
        # A CI runner may already report granted; prove the denied path explicitly.
        assert isinstance(tcc.all_granted, bool)
        denied = check_macos_permissions(accessibility_checker=lambda: False, screen_capture_checker=lambda: False)
        assert denied.all_granted is False
        assert "Missing" in denied.detail
        assert backend.list_windows() == []

    fake_observer = MagicMock()
    with (
        patch.object(desktop_backend, "is_macos", return_value=False),
        patch.object(desktop_backend, "is_windows", return_value=True),
        patch("open_computeruse.windows.WindowsObserver", return_value=fake_observer),
    ):
        backend = create_desktop_backend()
        assert isinstance(backend, WindowsBackend)
        assert isinstance(backend, DesktopBackend)


def test_resolve_tailscale_cli_macos_candidates() -> None:
    with patch.object(tailscale_funnel, "is_macos", return_value=True):
        assert (
            tailscale_funnel.resolve_tailscale_cli(
                which=lambda _: None,
                path_exists=lambda p: p == "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
            )
            == "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
        )
        assert (
            tailscale_funnel.resolve_tailscale_cli(
                which=lambda _: None,
                path_exists=lambda p: p == "/opt/homebrew/bin/tailscale",
            )
            == "/opt/homebrew/bin/tailscale"
        )
        assert tailscale_funnel.resolve_tailscale_cli(which=lambda _: None, path_exists=lambda _: False) is None


def test_macos_zsh_runner_and_controls_dispatch(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    pool = full_access_shell.MacShellPool((), memory_mib=1024, process_limit=16,
                                              default_timeout=30, max_timeout=180)
    with pytest.raises(ActionRejected) as denied:
        pool.run("task", "zsh", "rm -rf /", workspace, None, lambda: True)
    assert denied.value.code == "shell_command_denied"

    # Controls.shell_run rejects engine='zsh' on Windows and requires engine='zsh' on macOS
    state = LocalState(tmp_path / "state")
    state.initialize()
    controls = Controls(state)
    try:
        with patch("open_computeruse.core.is_macos", return_value=False):
            with pytest.raises(ActionRejected) as win_err:
                controls.shell_run("task", "zsh", "echo hi", str(workspace), 5)
            assert win_err.value.code == "shell_input_invalid"

        with patch("open_computeruse.core.is_macos", return_value=True):
            with pytest.raises(ActionRejected) as mac_err:
                controls.shell_run("task", "powershell", "echo hi", str(workspace), 5)
            assert mac_err.value.code == "shell_input_invalid"

            with patch.object(full_access_shell.MacShellPool, "run", return_value={"engine": "zsh", "exit_code": 0}) as m:
                with pytest.raises(ActionRejected) as denied:
                    controls.shell_run("task", "zsh", "pwd", str(workspace), 12)
                assert denied.value.code == "full_access_required"
                m.assert_not_called()
                with (patch.object(controls, "full_access", object()),
                      patch.object(controls, "shell", pool),
                      patch.object(controls, "_check_full_task") as lease,
                      patch.object(controls.desktop, "approve", side_effect=ActionRejected("Denied")) as approve):
                    with pytest.raises(ActionRejected):
                        controls.shell_run("task", "zsh", "pwd", str(workspace), 12)
                    m.assert_not_called()
                    assert approve.call_args.kwargs["risk"] == "L3"
                    assert approve.call_args.kwargs["require_confirmation"] is True
                    from open_computeruse.scope_prompt import render
                    warning = render(approve.call_args.args[2], "en-US")
                    assert "NON-ISOLATED SHELL" in warning
                    assert "data_roots limits only the filesystem tool" in warning
                    approve.side_effect = None
                    out = controls.shell_run("task", "zsh", "pwd", str(workspace), 12)
                    assert out["engine"] == "zsh"
                    m.assert_called_once()
                    assert lease.call_count == 3
                    args = m.call_args.args
                    assert args[:5] == ("task", "zsh", "pwd", workspace, 12)
                    assert args[5]() is True
                    lease.side_effect = ActionRejected("Revoked")
                    assert args[5]() is False
    finally:
        controls.stop()


def test_winapi_binding_survives_a_missing_windows_dll() -> None:
    """Off Windows the DLL handles are None; binding must not raise at import time."""
    from open_computeruse import windows

    stub = windows._winapi(None, "GetClipboardSequenceNumber", windows.wintypes.DWORD)
    with pytest.raises(windows.WindowsObservationError) as caught:
        stub()
    assert caught.value.code == "platform_unavailable"
    assert "GetClipboardSequenceNumber" in str(caught.value)
