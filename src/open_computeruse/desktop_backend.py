"""Cross-platform Desktop observation/input backend protocol and OS implementations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from .macos_backend import MacOSBackend
from .platform_compat import is_macos, is_windows


@dataclass(frozen=True)
class TccPermissionStatus:
    """macOS TCC privacy permission status for Screen Recording, Accessibility, and Automation."""

    screen_recording: bool
    accessibility: bool
    automation: bool
    detail: str = ""

    @property
    def all_granted(self) -> bool:
        return self.screen_recording and self.accessibility and self.automation


@runtime_checkable
class DesktopBackend(Protocol):
    """Minimal contract separating MCP server orchestration from OS GUI backends."""

    def is_interactive(self) -> bool:
        ...

    def list_windows(self) -> list[dict[str, Any]]:
        ...

    def close(self) -> None:
        ...


class WindowsBackend:
    """Windows Desktop backend delegating directly to WindowsObserver."""

    def __init__(self, tesseract_path: str | None = None) -> None:
        from .windows import WindowsObserver

        self.observer = WindowsObserver(tesseract_path)

    def is_interactive(self) -> bool:
        return self.observer.is_interactive()

    def list_windows(self) -> list[dict[str, Any]]:
        return self.observer.list_windows()

    def close(self) -> None:
        self.observer.close_ocr()
        self.observer.close_template_worker()


def create_desktop_backend(*, tesseract_path: str | None = None) -> DesktopBackend:
    if is_macos():
        return MacOSBackend()
    if is_windows():
        return WindowsBackend(tesseract_path=tesseract_path)
    return MacOSBackend()
