"""macOS TCC privacy permission checks, error codes, and System Settings deep-link remediation."""

from __future__ import annotations

import logging
from typing import Any, Callable

from .platform_compat import is_macos

_logger = logging.getLogger(__name__)

MACOS_ACCESSIBILITY_DENIED = "MACOS_ACCESSIBILITY_DENIED"
MACOS_SCREEN_RECORDING_DENIED = "MACOS_SCREEN_RECORDING_DENIED"

MACOS_ACCESSIBILITY_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
)
MACOS_SCREEN_CAPTURE_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
)


class MacOSPermissionError(RuntimeError):
    """Structured error raised when required macOS TCC privacy permissions are missing."""

    def __init__(self, code: str, message: str, *, settings_url: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.settings_url = settings_url

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": str(self),
            "settings_url": self.settings_url,
        }


def _default_accessibility_granted() -> bool:
    if not is_macos():
        return False
    try:
        import ApplicationServices  # type: ignore[import-not-found]

        return bool(ApplicationServices.AXIsProcessTrusted())
    except Exception as exc:
        _logger.debug("AXIsProcessTrusted unavailable: %s", exc)
        return False


def _default_screen_recording_granted() -> bool:
    if not is_macos():
        return False
    try:
        import Quartz  # type: ignore[import-not-found]

        preflight = getattr(Quartz, "CGPreflightScreenCaptureAccess", None)
        if preflight is None:
            return False
        return bool(preflight())
    except Exception as exc:
        _logger.debug("CGPreflightScreenCaptureAccess unavailable: %s", exc)
        return False


def check_macos_permissions(
    *,
    accessibility_checker: Callable[[], bool] | None = None,
    screen_capture_checker: Callable[[], bool] | None = None,
) -> Any:
    """Safely inspect macOS Screen Recording and Accessibility TCC permissions without crashing."""
    from .desktop_backend import TccPermissionStatus

    if not is_macos() and accessibility_checker is None and screen_capture_checker is None:
        return TccPermissionStatus(
            screen_recording=False,
            accessibility=False,
            automation=False,
            detail="Not running on macOS.",
        )

    ax_fn = accessibility_checker or _default_accessibility_granted
    sc_fn = screen_capture_checker or _default_screen_recording_granted

    try:
        accessibility = bool(ax_fn())
    except Exception:
        accessibility = False

    try:
        screen_recording = bool(sc_fn())
    except Exception:
        screen_recording = False

    missing: list[str] = []
    if not accessibility:
        missing.append(f"{MACOS_ACCESSIBILITY_DENIED} ({MACOS_ACCESSIBILITY_SETTINGS_URL})")
    if not screen_recording:
        missing.append(f"{MACOS_SCREEN_RECORDING_DENIED} ({MACOS_SCREEN_CAPTURE_SETTINGS_URL})")

    detail = "All required macOS TCC permissions granted." if not missing else f"Missing: {'; '.join(missing)}"
    return TccPermissionStatus(
        screen_recording=screen_recording,
        accessibility=accessibility,
        automation=accessibility,
        detail=detail,
    )


def macos_permission_remediation(status: Any) -> list[dict[str, str]]:
    """Return structured remediation items with System Settings deep links for missing TCC permissions."""
    items: list[dict[str, str]] = []
    if not getattr(status, "accessibility", False):
        items.append({
            "permission": "accessibility",
            "code": MACOS_ACCESSIBILITY_DENIED,
            "message": "Grant Accessibility permission to enable UI tree inspection, CGEvent input, and global Esc stop.",
            "settings_url": MACOS_ACCESSIBILITY_SETTINGS_URL,
            "open_command": f'open "{MACOS_ACCESSIBILITY_SETTINGS_URL}"',
        })
    if not getattr(status, "screen_recording", False):
        items.append({
            "permission": "screen_recording",
            "code": MACOS_SCREEN_RECORDING_DENIED,
            "message": "Grant Screen Recording permission to enable window capture and window titles.",
            "settings_url": MACOS_SCREEN_CAPTURE_SETTINGS_URL,
            "open_command": f'open "{MACOS_SCREEN_CAPTURE_SETTINGS_URL}"',
        })
    return items
