"""macOS native observation, Vision OCR, AXUIElement security, CGEvent input, and Esc emergency stop."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from io import BytesIO
import logging
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable


def _load_pillow():
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError(
            "缺少图像处理依赖 Pillow，无法处理 macOS 截图或 OCR。请安装 pillow 后重试（pip install pillow）。"
        ) from exc
    return Image, ImageDraw, ImageFont

from .macos_permissions import (
    MACOS_ACCESSIBILITY_DENIED,
    MACOS_ACCESSIBILITY_SETTINGS_URL,
    MACOS_SCREEN_CAPTURE_SETTINGS_URL,
    MACOS_SCREEN_RECORDING_DENIED,
    MacOSPermissionError,
    check_macos_permissions,
    macos_permission_remediation,
)
from .platform_compat import is_macos
from .tailscale_funnel import resolve_tailscale_cli

_logger = logging.getLogger(__name__)

_ESCAPE_KEYCODE = 53
_UTF16_CHUNK_LIMIT = 16

_MODIFIER_FLAGS: dict[str, int] = {
    "shift": 0x00020000,      # kCGEventFlagMaskShift
    "ctrl": 0x00040000,       # kCGEventFlagMaskControl
    "control": 0x00040000,
    "alt": 0x00080000,        # kCGEventFlagMaskAlternate
    "option": 0x00080000,
    "opt": 0x00080000,
    "cmd": 0x00100000,        # kCGEventFlagMaskCommand
    "command": 0x00100000,
    "super": 0x00100000,
    "meta": 0x00100000,
    "win": 0x00100000,
}

# Standard macOS ANSI virtual keycodes (Carbon / HIToolbox Events.h)
_MAC_KEYCODES: dict[str, int] = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05, "z": 0x06,
    "x": 0x07, "c": 0x08, "v": 0x09, "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E,
    "r": 0x0F, "y": 0x10, "t": 0x11, "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15,
    "6": 0x16, "5": 0x17, "=": 0x18, "plus": 0x18, "9": 0x19, "7": 0x1A, "-": 0x1B,
    "8": 0x1C, "0": 0x1D, "]": 0x1E, "o": 0x1F, "u": 0x20, "[": 0x21, "i": 0x22,
    "p": 0x23, "l": 0x25, "j": 0x26, "'": 0x27, "k": 0x28, ";": 0x29, "\\": 0x2A,
    ",": 0x2B, "/": 0x2C, "n": 0x2D, "m": 0x2E, ".": 0x2F, "`": 0x32,
    "return": 0x24, "enter": 0x24,
    "tab": 0x30,
    "space": 0x31, "spacebar": 0x31,
    "delete": 0x33, "backspace": 0x33, "back": 0x33,
    "escape": 0x35, "esc": 0x35,
    "forwarddelete": 0x75, "del": 0x75,
    "home": 0x73, "end": 0x77,
    "pageup": 0x74, "pgup": 0x74,
    "pagedown": 0x79, "pgdn": 0x79,
    "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76, "f5": 0x60, "f6": 0x61,
    "f7": 0x62, "f8": 0x64, "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F,
}

_MACOS_CJK_FONT_CANDIDATES = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
)


@dataclass(frozen=True)
class MacOSKeyChord:
    key_code: int
    modifier_flags: int
    normalized: str


def logical_point_to_pixels(
    x_pt: float,
    y_pt: float,
    scale_factor: float = 1.0,
    *,
    origin_pt: tuple[float, float] = (0.0, 0.0),
    origin_px: tuple[int, int] = (0, 0),
) -> tuple[int, int]:
    """Convert macOS logical point coordinates to physical pixel coordinates."""
    scale = float(scale_factor) if scale_factor and scale_factor > 0 else 1.0
    px_x = round(origin_px[0] + (float(x_pt) - float(origin_pt[0])) * scale)
    px_y = round(origin_px[1] + (float(y_pt) - float(origin_pt[1])) * scale)
    return int(px_x), int(px_y)


def pixel_to_logical_point(
    x_px: float,
    y_px: float,
    scale_factor: float = 1.0,
    *,
    origin_pt: tuple[float, float] = (0.0, 0.0),
    origin_px: tuple[int, int] = (0, 0),
) -> tuple[float, float]:
    """Convert physical pixel coordinates back to macOS logical points (CGEvent space)."""
    scale = float(scale_factor) if scale_factor and scale_factor > 0 else 1.0
    pt_x = float(origin_pt[0]) + (float(x_px) - float(origin_px[0])) / scale
    pt_y = float(origin_pt[1]) + (float(y_px) - float(origin_px[1])) / scale
    return round(pt_x, 3), round(pt_y, 3)


def rect_logical_to_pixels(
    left: float,
    top: float,
    width: float,
    height: float,
    scale_factor: float = 1.0,
) -> list[int]:
    """Convert [x, y, w, h] logical point bounds into [left, top, right, bottom] pixels."""
    left_px, top_px = logical_point_to_pixels(left, top, scale_factor)
    right_px, bottom_px = logical_point_to_pixels(left + width, top + height, scale_factor)
    return [left_px, top_px, max(left_px, right_px), max(top_px, bottom_px)]


def vision_bbox_to_pixel_rect(
    norm_x: float,
    norm_y: float,
    norm_w: float,
    norm_h: float,
    image_width: int,
    image_height: int,
) -> list[int]:
    """Convert Vision normalized bottom-left bbox into top-left pixel [left, top, right, bottom]."""
    w = max(1, int(image_width))
    h = max(1, int(image_height))
    left = max(0, min(w, round(float(norm_x) * w)))
    right = max(left, min(w, round((float(norm_x) + float(norm_w)) * w)))
    top = max(0, min(h, round((1.0 - (float(norm_y) + float(norm_h))) * h)))
    bottom = max(top, min(h, round((1.0 - float(norm_y)) * h)))
    return [left, top, right, bottom]


def parse_macos_shortcut(shortcut: str) -> MacOSKeyChord:
    """Parse a shortcut string like 'cmd+shift+p' into macOS virtual keycode & modifier flags."""
    raw = (shortcut or "").strip().lower()
    if not raw:
        raise ValueError("Shortcut must not be empty.")
    tokens = [part.strip() for part in raw.split("+") if part.strip()]
    if not tokens:
        raise ValueError(f"Invalid shortcut: {shortcut!r}")

    flags = 0
    key_token: str | None = None
    seen_mods: list[str] = []
    for token in tokens:
        if token in _MODIFIER_FLAGS:
            flags |= _MODIFIER_FLAGS[token]
            if token not in seen_mods:
                seen_mods.append(token)
        else:
            if key_token is not None:
                raise ValueError(f"Multiple primary keys in shortcut {shortcut!r}")
            key_token = token

    if key_token is None:
        raise ValueError(f"Shortcut missing non-modifier key: {shortcut!r}")
    if key_token not in _MAC_KEYCODES:
        raise ValueError(f"Unsupported macOS key name: {key_token!r}")

    norm_parts = [*seen_mods, key_token]
    return MacOSKeyChord(
        key_code=_MAC_KEYCODES[key_token],
        modifier_flags=flags,
        normalized="+".join(norm_parts),
    )


def chunk_unicode_utf16(text: str, max_units: int = _UTF16_CHUNK_LIMIT) -> list[str]:
    """Split text into chunks of <= max_units UTF-16 code units without splitting surrogate pairs."""
    if not text:
        return []
    limit = max(2, int(max_units))
    chunks: list[str] = []
    current: list[str] = []
    current_units = 0
    for ch in text:
        units = len(ch.encode("utf-16-le")) // 2
        if current and current_units + units > limit:
            chunks.append("".join(current))
            current = [ch]
            current_units = units
        else:
            current.append(ch)
            current_units += units
    if current:
        chunks.append("".join(current))
    return chunks


def is_secure_ax_node(node: dict[str, Any] | None) -> bool:
    """Return True if an AX node represents an AXSecureTextField (role or subrole)."""
    if not isinstance(node, dict):
        return False
    role = str(node.get("role") or node.get("AXRole") or node.get("control_type") or "").strip().casefold()
    subrole = str(node.get("subrole") or node.get("AXSubrole") or "").strip().casefold()
    return (
        role == "axsecuretextfield"
        or subrole == "axsecuretextfield"
        or bool(node.get("password"))
    )


def sanitize_ax_node(node: dict[str, Any]) -> dict[str, Any]:
    """Clone an AX node and redact any secret contents if it is AXSecureTextField."""
    cleaned = dict(node)
    if is_secure_ax_node(cleaned):
        cleaned["password"] = True
        cleaned["redacted"] = True
        for key in ("value", "AXValue", "text", "name", "title", "AXTitle", "automation_id", "AXIdentifier"):
            if key in cleaned:
                cleaned[key] = ""
    else:
        cleaned.setdefault("password", False)
    return cleaned


def prune_ax_tree(
    root: dict[str, Any],
    *,
    max_depth: int = 6,
    max_nodes: int = 250,
) -> dict[str, Any]:
    """Bound AX tree traversal by max_depth and max_nodes while scrubbing AXSecureTextField values."""
    count = 0

    def _walk(node: dict[str, Any], depth: int) -> dict[str, Any]:
        nonlocal count
        count += 1
        sanitized = sanitize_ax_node(node)
        raw_children = node.get("children") or []
        if is_secure_ax_node(sanitized):
            sanitized["children"] = []
            return sanitized
        if depth >= max_depth or count >= max_nodes or not isinstance(raw_children, list):
            sanitized["children"] = []
            if raw_children:
                sanitized["truncated"] = True
            return sanitized
        kept_children: list[dict[str, Any]] = []
        for child in raw_children:
            if count >= max_nodes:
                sanitized["truncated"] = True
                break
            if isinstance(child, dict):
                kept_children.append(_walk(child, depth + 1))
        sanitized["children"] = kept_children
        return sanitized

    return _walk(root, 0)


def _check_cancelled(cancelled: Any = None) -> None:
    # Desktop passes either a bool-returning interruption predicate or a
    # raising require_running callback. Never swallow either rejection.
    if cancelled is not None and cancelled():
        raise MacOSPermissionError("operation_cancelled", "macOS observation was interrupted.")


def recognize_text_from_image_bytes(
    image_bytes: bytes,
    *,
    languages: tuple[str, ...] = ("zh-Hans", "en-US"),
    region: list[int] | None = None,
    cancelled: Any = None,
) -> dict[str, Any]:
    """Run macOS Vision VNRecognizeTextRequest directly on encoded PNG/JPEG image bytes."""
    if not is_macos():
        raise RuntimeError("Vision OCR is only available on macOS.")
    _check_cancelled(cancelled)
    started = time.monotonic()
    Image, _, _ = _load_pillow()
    with Image.open(BytesIO(image_bytes)) as img:
        working = img
        offset_x, offset_y = 0, 0
        source_size = [img.width, img.height]
        if region is not None:
            if (not isinstance(region, (list, tuple)) or len(region) != 4
                    or any(type(v) is not int for v in region)):
                raise MacOSPermissionError("invalid_ocr_region", "Use a valid in-image pixel rectangle.")
            l, t, r, b = region
            if not (0 <= l < r <= img.width and 0 <= t < b <= img.height):
                raise MacOSPermissionError("invalid_ocr_region", "OCR region is outside the captured image.")
            working = img.crop((l, t, r, b))
            offset_x, offset_y = l, t
        buf = BytesIO()
        working.convert("RGB").save(buf, format="PNG")
        png_data = buf.getvalue()
        img_w, img_h = working.width, working.height

    from Foundation import NSData  # type: ignore[import-not-found]
    import Quartz  # type: ignore[import-not-found]
    import Vision  # type: ignore[import-not-found]

    ns_data = NSData.dataWithBytes_length_(png_data, len(png_data))
    cg_source = Quartz.CGImageSourceCreateWithData(ns_data, None)
    if cg_source is None:
        raise RuntimeError("Could not decode image data for Vision OCR.")
    cg_image = Quartz.CGImageSourceCreateImageAtIndex(cg_source, 0, None)
    if cg_image is None:
        raise RuntimeError("Could not create CGImage from source for Vision OCR.")

    request = Vision.VNRecognizeTextRequest.alloc().init()
    accurate = getattr(Vision, "VNRequestTextRecognitionLevelAccurate", 0)
    request.setRecognitionLevel_(accurate)
    request.setUsesLanguageCorrection_(True)
    if hasattr(request, "setAutomaticallyDetectsLanguage_"):
        with suppress(Exception):
            request.setAutomaticallyDetectsLanguage_(True)
    if hasattr(request, "setRecognitionLanguages_"):
        with suppress(Exception):
            request.setRecognitionLanguages_(list(languages))

    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg_image, None)
    _check_cancelled(cancelled)
    ok, err = handler.performRequests_error_([request], None)
    _check_cancelled(cancelled)
    if not ok:
        raise RuntimeError(f"Vision OCR failed: {err}")

    items: list[dict[str, Any]] = []
    lines: list[str] = []
    for obs in request.results() or []:
        _check_cancelled(cancelled)
        cands = obs.topCandidates_(1)
        if not cands:
            continue
        best = cands[0]
        text = str(best.string()).strip()
        if not text:
            continue
        bbox = obs.boundingBox()
        rect = vision_bbox_to_pixel_rect(
            bbox.origin.x,
            bbox.origin.y,
            bbox.size.width,
            bbox.size.height,
            img_w,
            img_h,
        )
        rect = [rect[0] + offset_x, rect[1] + offset_y, rect[2] + offset_x, rect[3] + offset_y]
        items.append({
            "text": text,
            "rect": rect,
            "confidence": round(float(best.confidence()), 4),
        })
        lines.append(text)

    _check_cancelled(cancelled)
    return {
        "engine": "apple_vision",
        "text": "\n".join(lines),
        "lines": items,
        # Vision may return multi-word line observations; do not claim
        # individual word bounding boxes. Desktop consumes this shared field.
        "words": items,
        "coordinate_space": "image_pixels",
        **({"image_region": list(region)} if region is not None else {}),
        "image_size": source_size,
        "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
    }


def _find_macos_test_font(size: int = 28) -> Any:
    _, _, ImageFont = _load_pillow()
    for candidate in _MACOS_CJK_FONT_CANDIDATES:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def run_vision_ocr_self_test() -> dict[str, Any]:
    """Synthesize a clean in-memory PNG and run Vision OCR offline without screen recording."""
    if not is_macos():
        return {"ok": False, "skipped": True, "reason": "Not running on macOS.", "elapsed_ms": 0.0}
    started = time.monotonic()
    try:
        Image, ImageDraw, _ = _load_pillow()
        img = Image.new("RGB", (720, 160), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        font = _find_macos_test_font(30)
        draw.text((24, 34), "OPEN COMPUTER USE 2026", fill=(0, 0, 0), font=font)
        buf = BytesIO()
        img.save(buf, format="PNG")
        res = recognize_text_from_image_bytes(buf.getvalue())
        recognized = res.get("text", "")
        return {
            "ok": "OPEN COMPUTER USE" in " ".join(recognized.upper().split()),
            "recognized_preview": recognized.replace("\n", " | ")[:80],
            "line_count": len(res.get("lines", [])),
            "elapsed_ms": res.get("elapsed_ms", round((time.monotonic() - started) * 1000, 2)),
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc)[:160],
            "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
        }


def build_mac_doctor_report(
    *,
    permissions_fn: Callable[[], Any] | None = None,
    ocr_fn: Callable[[], dict[str, Any]] | None = None,
    window_count_fn: Callable[[], int] | None = None,
    scale_fn: Callable[[], float] | None = None,
    tailscale_fn: Callable[[], str | None] | None = None,
) -> dict[str, Any]:
    """Collect a structured, redacted macOS diagnostic report safe for interactive and CI runs."""
    perms = (permissions_fn or check_macos_permissions)()
    if scale_fn is not None:
        scale_factor = float(scale_fn())
    else:
        scale_factor = MacOSBackend().primary_scale_factor()

    if window_count_fn is not None:
        visible_windows = int(window_count_fn())
    else:
        visible_windows = len(MacOSBackend().list_windows()) if is_macos() else 0

    ocr_result = (ocr_fn or run_vision_ocr_self_test)()
    tailscale_path = (tailscale_fn or resolve_tailscale_cli)()
    remediation = macos_permission_remediation(perms)

    return {
        "os": platform.system(),
        "sys_platform": sys.platform,
        "macos_version": platform.mac_ver()[0] or platform.release(),
        "arch": platform.machine(),
        "screen_scale_factor": scale_factor,
        "permissions": {
            "accessibility": bool(getattr(perms, "accessibility", False)),
            "screen_recording": bool(getattr(perms, "screen_recording", False)),
            "all_granted": bool(getattr(perms, "all_granted", False)),
        },
        "vision_ocr_self_test": ocr_result,
        "visible_windows_count": visible_windows,
        "tailscale_cli": tailscale_path or "not_found",
        "remediation": remediation,
    }


def format_mac_doctor_report(report: dict[str, Any]) -> str:
    """Format the --mac-doctor diagnostic dict into a clear human-readable summary."""
    perms = report.get("permissions", {})
    ocr = report.get("vision_ocr_self_test", {})
    lines = [
        "=== Open Computer Use :: Mac Doctor ===",
        f"System        : {report.get('os')} ({report.get('macos_version')}, {report.get('arch')})",
        f"Screen Scale  : {report.get('screen_scale_factor')}x",
        f"Accessibility : {'GRANTED' if perms.get('accessibility') else 'MISSING (' + MACOS_ACCESSIBILITY_DENIED + ')'}",
        f"Screen Capture: {'GRANTED' if perms.get('screen_recording') else 'MISSING (' + MACOS_SCREEN_RECORDING_DENIED + ')'}",
        f"Visible Win   : {report.get('visible_windows_count', 0)}",
        f"Vision OCR    : {'OK' if ocr.get('ok') else 'SKIPPED/FAIL'} ({ocr.get('elapsed_ms', 0)} ms)",
        f"Tailscale CLI : {report.get('tailscale_cli', 'not_found')}",
    ]
    remediation = report.get("remediation") or []
    if remediation:
        lines.append("")
        lines.append("Remediation Steps:")
        for item in remediation:
            lines.append(f"  - [{item.get('code')}] {item.get('settings_url')}")
            lines.append(f"    Run: {item.get('open_command')}")
    return "\n".join(lines)


class MacOSEscapeMonitor:
    """Global Escape emergency stop listener via Quartz CGEventTap on a daemon CFRunLoop thread."""

    def __init__(self, callback: Callable[[], None]) -> None:
        self._callback = callback
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._run_loop: Any = None
        self._tap: Any = None
        self._ready = threading.Event()
        self._active = False
        self._stopping = False

    def start(self) -> bool:
        if not is_macos():
            return False
        perms = check_macos_permissions()
        if not perms.accessibility:
            _logger.warning(
                "macOS Esc global hotkey unavailable without Accessibility permission (%s).",
                MACOS_ACCESSIBILITY_SETTINGS_URL,
            )
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._active
            self._stopping = False
            self._ready.clear()
            self._thread = threading.Thread(target=self._run, name="macos-esc-stop-tap", daemon=True)
            self._thread.start()
        self._ready.wait(2.0)
        return self._active

    def _run(self) -> None:
        try:
            import CoreFoundation  # type: ignore[import-not-found]
            import Quartz  # type: ignore[import-not-found]

            mask = Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)

            def _on_event(_proxy: Any, event_type: int, event: Any, _refcon: Any) -> Any:
                if self._stopping:
                    return event
                if event_type == Quartz.kCGEventKeyDown:
                    keycode = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
                    if int(keycode) == _ESCAPE_KEYCODE:
                        try:
                            self._callback()
                        except Exception:
                            _logger.exception("macOS Esc emergency stop callback failed.")
                return event

            tap = Quartz.CGEventTapCreate(
                Quartz.kCGSessionEventTap,
                Quartz.kCGHeadInsertEventTap,
                Quartz.kCGEventTapOptionListenOnly,
                mask,
                _on_event,
                None,
            )
            if tap is None:
                return
            source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            run_loop = CoreFoundation.CFRunLoopGetCurrent()
            with self._lock:
                self._tap = tap
                self._run_loop = run_loop
                self._active = True
            CoreFoundation.CFRunLoopAddSource(run_loop, source, CoreFoundation.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(tap, True)
            self._ready.set()
            CoreFoundation.CFRunLoopRun()
        except Exception as exc:
            _logger.warning("Failed to start macOS CGEventTap Esc monitor: %s", exc)
        finally:
            with self._lock:
                self._active = False
                self._run_loop = None
                self._tap = None
            self._ready.set()

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            run_loop = self._run_loop
            thread = self._thread
        if run_loop is not None:
            with suppress(Exception):
                import CoreFoundation  # type: ignore[import-not-found]

                CoreFoundation.CFRunLoopStop(run_loop)
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(2.0)

    def close(self) -> None:
        self.stop()


class MacOSBackend:
    """macOS Desktop observation & CGEvent/AX control backend."""

    def __init__(self) -> None:
        self.full_access = False

    def check_permissions(self) -> Any:
        return check_macos_permissions()

    def primary_scale_factor(self) -> float:
        if not is_macos():
            return 1.0
        try:
            import AppKit  # type: ignore[import-not-found]

            main_screen = AppKit.NSScreen.mainScreen()
            if main_screen is not None:
                return float(main_screen.backingScaleFactor())
            screens = AppKit.NSScreen.screens() or []
            if screens:
                return float(screens[0].backingScaleFactor())
        except Exception:
            pass
        return 1.0

    def _uniform_scale(self) -> float:
        """Only a verified uniform physical/logical mapping is supported."""
        if not is_macos():
            raise MacOSPermissionError("displays_unavailable", "macOS display geometry is unavailable.")
        try:
            import AppKit
            screens = list(AppKit.NSScreen.screens() or [])
            scales = [float(screen.backingScaleFactor()) for screen in screens]
            if not scales or any(not math.isfinite(v) or v <= 0 or v != scales[0] for v in scales):
                raise ValueError("mixed or unknown scale")
            return scales[0]
        except Exception as error:
            raise MacOSPermissionError("displays_unavailable", "Mixed-DPI or unknown macOS display geometry is unsupported.") from error

    def is_interactive(self) -> bool:
        if not is_macos():
            return False
        try:
            import Quartz  # type: ignore[import-not-found]

            session = Quartz.CGSessionCopyCurrentDictionary()
            if session:
                return bool(session.get("kCGSSessionOnConsoleKey", True))
        except Exception:
            pass
        return True

    def screen_state(self, *, include_dpi: bool = False) -> dict[str, Any]:
        scale = self.primary_scale_factor()
        if is_macos():
            try:
                scale = self._uniform_scale()
                import AppKit  # type: ignore[import-not-found]

                screens = list(AppKit.NSScreen.screens() or [])
                if screens:
                    monitors: list[dict[str, Any]] = []
                    lefts: list[int] = []
                    tops: list[int] = []
                    rights: list[int] = []
                    bottoms: list[int] = []
                    primary_h = float(screens[0].frame().size.height)
                    for idx, scr in enumerate(screens):
                        frame = scr.frame()
                        s_factor = float(scr.backingScaleFactor())
                        # Flip Cocoa bottom-left screen coordinates to top-left origin
                        top_pt = primary_h - (float(frame.origin.y) + float(frame.size.height))
                        rect_px = rect_logical_to_pixels(
                            float(frame.origin.x),
                            top_pt,
                            float(frame.size.width),
                            float(frame.size.height),
                            s_factor,
                        )
                        lefts.append(rect_px[0])
                        tops.append(rect_px[1])
                        rights.append(rect_px[2])
                        bottoms.append(rect_px[3])
                        entry: dict[str, Any] = {
                            "index": idx,
                            "rect": rect_px,
                            "scale_factor": s_factor,
                            "primary": idx == 0,
                        }
                        if include_dpi:
                            entry["dpi"] = round(96 * s_factor)
                        monitors.append(entry)
                    v_rect = [min(lefts), min(tops), max(rights), max(bottoms)]
                    result: dict[str, Any] = {
                        "virtual_rect": v_rect,
                        "monitors": monitors,
                        "scale_factor": scale,
                        "geometry_verified": True,
                        "displays": [], "interactive": False,
                    }
                    if include_dpi:
                        result["dpi"] = round(96 * scale)
                    return result
            except Exception:
                result = {"virtual_rect": [], "monitors": [], "scale_factor": None,
                          "geometry_verified": False, "displays": [], "interactive": False}
                if include_dpi:
                    result["dpi"] = None
                return result
        fallback = {"virtual_rect": [0, 0, 1920, 1080], "monitors": [{"index": 0, "rect": [0, 0, 1920, 1080], "primary": True}], "scale_factor": scale}
        if include_dpi:
            fallback["dpi"] = round(96 * scale)
        return fallback

    def list_windows(self) -> list[dict[str, Any]]:
        if not is_macos():
            return []
        import AppKit  # type: ignore[import-not-found]
        import Quartz  # type: ignore[import-not-found]

        try:
            scale = self._uniform_scale()
        except MacOSPermissionError:
            return []  # no uncertain coordinates or target grants
        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        raw_windows = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []
        front_app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        front_pid = int(front_app.processIdentifier()) if front_app is not None else -1

        windows: list[dict[str, Any]] = []
        for info in raw_windows:
            layer = int(info.get("kCGWindowLayer", 0))
            if layer != 0:
                continue
            win_id = int(info.get("kCGWindowNumber", 0))
            pid = int(info.get("kCGWindowOwnerPID", 0))
            bounds = info.get("kCGWindowBounds") or {}
            w_pt = float(bounds.get("Width", 0))
            h_pt = float(bounds.get("Height", 0))
            if win_id <= 0 or w_pt < 2 or h_pt < 2:
                continue
            x_pt = float(bounds.get("X", 0))
            y_pt = float(bounds.get("Y", 0))
            rect_px = rect_logical_to_pixels(x_pt, y_pt, w_pt, h_pt, scale)
            owner = str(info.get("kCGWindowOwnerName") or "")
            title = str(info.get("kCGWindowName") or owner)
            bundle_id = ""
            app_obj = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if app_obj is not None and app_obj.bundleIdentifier():
                bundle_id = str(app_obj.bundleIdentifier())
            windows.append({
                "hwnd": win_id,
                "pid": pid,
                "title": title,
                "process": owner,
                "bundle_id": bundle_id,
                "rect": rect_px,
                "window_visible_rect": rect_px,
                "logical_rect": [x_pt, y_pt, x_pt + w_pt, y_pt + h_pt],
                "scale_factor": scale,
                "dpi": round(96 * scale),
                "minimized": False,
                "visible": True,
                "foreground": pid == front_pid,
            })
        return windows

    def foreground_window(self, *, require_complete_identity: bool = False) -> dict[str, Any] | None:
        # Native process creation/foreground-window identity has not yet been
        # bound to Desktop's Windows-specific complete identity contract.
        # Refusal preserves the authorization gate, rather than filling in
        # invented thread/class/start identifiers or returning a background window.
        if require_complete_identity:
            return None
        return next((win for win in self.list_windows() if win.get("foreground") is True), None)

    def window_info(self, window_id: int) -> dict[str, Any] | None:
        for win in self.list_windows():
            if int(win["hwnd"]) == int(window_id):
                return win
        return None

    def window_at(self, x_px: int, y_px: int) -> dict[str, Any] | None:
        for win in self.list_windows():
            l, t, r, b = win["rect"]
            if l <= x_px < r and t <= y_px < b:
                return win
        return None

    def focus_window(self, window_id: int, *, expected: dict[str, Any] | None = None) -> bool:
        # Activation of an application is not proof of the requested CG/AX
        # window. Do not raise its first AXWindow until identity is verifiable.
        return False

    def application_identity(self, window: dict[str, Any], *, fingerprint: bool = True) -> tuple[str, str] | None:
        proc = str(window.get("process") or window.get("bundle_id") or "")
        if not proc:
            return None
        return (proc, str(window.get("bundle_id") or proc))

    def companion_browser(self, window: dict[str, Any] | None) -> Any:
        return None

    def screenshot(self, window_id: int) -> tuple[bytes, dict[str, Any]]:
        if not is_macos():
            raise RuntimeError("macOS window capture requires macOS.")
        perms = check_macos_permissions()
        if not perms.screen_recording:
            raise MacOSPermissionError(
                MACOS_SCREEN_RECORDING_DENIED,
                "macOS Screen Recording permission is required to capture windows.",
                settings_url=MACOS_SCREEN_CAPTURE_SETTINGS_URL,
            )
        win = self.window_info(window_id)
        if win is None:
            raise MacOSPermissionError("window_unavailable", "The macOS capture target cannot be verified.")
        scale = self._uniform_scale()
        if win.get("scale_factor") != scale:
            raise MacOSPermissionError("displays_unavailable", "The macOS display scale changed.")
        rect = win["rect"]
        self._require_capture_context(window_id, win)

        png_bytes: bytes | None = None
        tmp_dir = tempfile.mkdtemp(prefix="gcu-mac-cap-")
        out_path = Path(tmp_dir) / "window.png"
        try:
            proc = subprocess.run(
                ["/usr/sbin/screencapture", "-x", "-o", "-l", str(int(window_id)), str(out_path)],
                env={key: os.environ[key] for key in ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL")
                     if key in os.environ},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=8.0,
                check=False,
            )
            if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                png_bytes = out_path.read_bytes()
        finally:
            with suppress(OSError):
                out_path.unlink(missing_ok=True)
            with suppress(OSError):
                Path(tmp_dir).rmdir()

        if png_bytes is None:
            # Safe fallback for older macOS (<15); CGWindowListCreateImage is deprecated/absent on macOS 15+.
            with suppress(Exception):
                import Quartz  # type: ignore[import-not-found]

                cg_create = getattr(Quartz, "CGWindowListCreateImage", None)
                if cg_create is not None:
                    cg_img = cg_create(
                        Quartz.CGRectNull,
                        Quartz.kCGWindowListOptionIncludingWindow,
                        int(window_id),
                        Quartz.kCGWindowImageBoundsIgnoreFraming,
                    )
                    if cg_img is not None:
                        w_px = Quartz.CGImageGetWidth(cg_img)
                        h_px = Quartz.CGImageGetHeight(cg_img)
                        if w_px > 0 and h_px > 0:
                            import AppKit  # type: ignore[import-not-found]

                            rep = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(cg_img)
                            ns_png = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, None)
                            if ns_png is not None:
                                png_bytes = bytes(ns_png)

        if not png_bytes:
            raise RuntimeError(f"Failed to capture macOS window {window_id}.")

        self._require_capture_context(window_id, win)
        Image, _, _ = _load_pillow()
        with Image.open(BytesIO(png_bytes)) as img:
            w_px, h_px = img.size

        metadata = {
            "hwnd": int(window_id),
            "rect": rect,
            "width": w_px,
            "height": h_px,
            "scale_factor": scale,
            "dpi": round(96 * scale),
        }
        return png_bytes, metadata

    def screenshot_background(self, window_id: int) -> tuple[bytes, dict[str, Any]]:
        return self.screenshot(window_id)

    def ocr_image(
        self,
        image_bytes: bytes,
        metadata: dict[str, Any] | None = None,
        *,
        region: list[int] | None = None,
        cancelled: Any = None,
    ) -> dict[str, Any]:
        _check_cancelled(cancelled)
        result = recognize_text_from_image_bytes(image_bytes, region=region, cancelled=cancelled)
        _check_cancelled(cancelled)
        return result

    def ocr_window(
        self,
        window_id: int,
        *,
        region: list[int] | None = None,
        cancelled: Any = None,
    ) -> dict[str, Any]:
        _check_cancelled(cancelled)
        png_bytes, metadata = self.screenshot(window_id)
        _check_cancelled(cancelled)
        result = self.ocr_image(png_bytes, metadata, region=region, cancelled=cancelled)
        if "capture" not in result:
            result = {**result, "capture": metadata}
        return result

    def _require_ax(self) -> Any:
        perms = check_macos_permissions()
        if not perms.accessibility:
            raise MacOSPermissionError(
                MACOS_ACCESSIBILITY_DENIED,
                "macOS Accessibility permission is required to inspect UI elements.",
                settings_url=MACOS_ACCESSIBILITY_SETTINGS_URL,
            )
        import ApplicationServices  # type: ignore[import-not-found]

        return ApplicationServices

    def _ax_attr(self, ax_mod: Any, elem: Any, attr: str) -> Any:
        err, val = ax_mod.AXUIElementCopyAttributeValue(elem, attr, None)
        return val if err == 0 else None

    def _ax_checked(self, ax_mod: Any, elem: Any, attr: str, *, optional: bool = False) -> Any:
        err, value = ax_mod.AXUIElementCopyAttributeValue(elem, attr, None)
        if err == 0:
            return value
        if optional and err in (-25205, -25212):  # attribute unsupported/no value
            return None
        raise MacOSPermissionError("uia_unavailable", "macOS accessibility state could not be verified.")

    def _ax_geometry(self, ax_mod: Any, elem: Any) -> list[float]:
        try:
            position = self._ax_checked(ax_mod, elem, "AXPosition")
            size = self._ax_checked(ax_mod, elem, "AXSize")
            ok_pos, point = ax_mod.AXValueGetValue(position, ax_mod.kAXValueCGPointType, None)
            ok_size, dimensions = ax_mod.AXValueGetValue(size, ax_mod.kAXValueCGSizeType, None)
            if not ok_pos or not ok_size:
                raise ValueError("invalid AX geometry")
            x, y, w, h = float(point.x), float(point.y), float(dimensions.width), float(dimensions.height)
            if not all(math.isfinite(v) for v in (x, y, w, h)) or w <= 0 or h <= 0:
                raise ValueError("invalid AX geometry")
            return [x, y, x + w, y + h]
        except Exception as error:
            raise MacOSPermissionError("uia_unavailable", "macOS accessibility geometry could not be verified.") from error

    @staticmethod
    def _ax_pid_matches(ax_mod: Any, elem: Any, pid: int) -> bool:
        try:
            err, actual_pid = ax_mod.AXUIElementGetPid(elem, None)
            return err == 0 and int(actual_pid) == int(pid)
        except Exception:
            return False

    def _ax_window(self, ax_mod: Any, win: dict[str, Any]) -> Any:
        app = ax_mod.AXUIElementCreateApplication(int(win["pid"]))
        candidates = self._ax_checked(ax_mod, app, "AXWindows") or []
        if len(candidates) > 100:
            raise MacOSPermissionError("uia_unavailable", "The macOS accessibility window list is too large.")
        target = win.get("logical_rect")
        if not isinstance(target, (tuple, list)) or len(target) != 4 or not win.get("title"):
            raise MacOSPermissionError("window_unavailable", "The accessibility window identity is incomplete.")
        found = []
        for candidate in candidates:
            if not self._ax_pid_matches(ax_mod, candidate, win["pid"]):
                raise MacOSPermissionError("uia_unavailable", "A macOS accessibility window has unverified process identity.")
            if self._ax_checked(ax_mod, candidate, "AXRole") != "AXWindow":
                continue
            if self._ax_checked(ax_mod, candidate, "AXTitle", optional=True) != win["title"]:
                continue
            geometry = self._ax_geometry(ax_mod, candidate)
            if all(abs(float(a) - float(b)) <= 1 for a, b in zip(geometry, target)):
                found.append(candidate)
        if len(found) != 1:
            raise MacOSPermissionError("window_unavailable", "The accessibility window could not be uniquely matched.")
        return found[0]

    def _ax_element_to_dict(self, ax_mod: Any, elem: Any, scale: float) -> dict[str, Any]:
        role = self._ax_checked(ax_mod, elem, "AXRole")
        if not isinstance(role, str) or not role:
            raise MacOSPermissionError("uia_unavailable", "The accessibility role could not be verified.")
        subrole = str(self._ax_checked(ax_mod, elem, "AXSubrole", optional=True) or "")
        password = role.casefold() == "axsecuretextfield" or subrole.casefold() == "axsecuretextfield"
        # Do not read title, identifier, value or descendants of secure nodes.
        if password:
            return {"role": role, "subrole": subrole, "control_type": role, "name": "",
                    "automation_id": "", "enabled": False, "offscreen": True,
                    "runtime_id": [], "password": True, "redacted": True}
        title = str(self._ax_attr(ax_mod, elem, "AXTitle") or self._ax_attr(ax_mod, elem, "AXDescription") or "")
        ident = str(self._ax_attr(ax_mod, elem, "AXIdentifier") or "")
        enabled = self._ax_attr(ax_mod, elem, "AXEnabled")
        # Do not produce fake runtime identities or pretend unchecked elements
        # are visible/actionable. AX coordinates are not yet an input target.
        return {"role": role, "subrole": subrole, "control_type": role, "name": title[:256],
                "automation_id": ident[:128], "enabled": enabled is True,
                "offscreen": True, "runtime_id": [], "password": False,
                "editable": False}

    def _inspect_target(self, window_id: int, max_nodes: int, max_depth: int,
                        include_offscreen: bool, cancelled: Any = None) -> dict[str, Any]:
        if (type(max_nodes) is not int or not 1 <= max_nodes <= 300
                or type(max_depth) is not int or not 0 <= max_depth <= 18
                or type(include_offscreen) is not bool):
            raise MacOSPermissionError("invalid_ui_limit", "Use 1 to 300 UI nodes and a depth of 0 to 18.")
        _check_cancelled(cancelled)
        ax_mod = self._require_ax()
        win = self.window_info(window_id)
        if win is None:
            raise MacOSPermissionError("window_unavailable", "The macOS target window cannot be verified.")
        root = self._ax_window(ax_mod, win)
        scale = self._uniform_scale()
        if win.get("scale_factor") != scale:
            raise MacOSPermissionError("displays_unavailable", "The macOS display scale changed.")
        elements: list[dict[str, Any]] = []
        app = ax_mod.AXUIElementCreateApplication(int(win["pid"]))
        focused_window = self._ax_attr(ax_mod, app, "AXFocusedWindow")
        root_visible = win.get("foreground") is True and focused_window is not None and focused_window == root
        pending = [(root, 0, None, root_visible)]
        truncated = False
        visited = 0
        protected = False
        deadline = time.monotonic() + 3
        while pending and visited < max_nodes and time.monotonic() < deadline:
            _check_cancelled(cancelled)
            elem, depth, parent, ancestor_visible = pending.pop()
            visited += 1
            if not self._ax_pid_matches(ax_mod, elem, win["pid"]):
                truncated = True
                continue
            node = self._ax_element_to_dict(ax_mod, elem, scale)
            if node["password"]:
                protected = True
            # Only a known focused AX window and a bounded, explicitly
            # non-hidden descendant can establish visible observation.
            visible = False
            if ancestor_visible and not node["password"]:
                try:
                    geom = self._ax_geometry(ax_mod, elem)
                    l, t, r, b = win["logical_rect"]
                    visible = ((depth == 0 or self._ax_checked(ax_mod, elem, "AXHidden", optional=True) is False)
                               and l <= geom[0] < geom[2] <= r and t <= geom[1] < geom[3] <= b)
                    if visible:
                        node["rect"] = rect_logical_to_pixels(geom[0], geom[1], geom[2] - geom[0], geom[3] - geom[1], scale)
                except MacOSPermissionError:
                    pass
            node["offscreen"] = not visible
            node["visibility_verified"] = visible
            if include_offscreen or visible:
                node.update(index=len(elements), parent_index=parent, depth=depth, pid=win["pid"])
                parent = len(elements)
                elements.append(node)
            else:
                truncated = True
            if node["password"]:
                continue
            children = self._ax_checked(ax_mod, elem, "AXChildren", optional=True) or []
            if children and depth >= max_depth:
                truncated = True
            elif children:
                remaining = max_nodes - visited - len(pending)
                if len(children) > remaining:
                    truncated = True
                pending.extend((child, depth + 1, parent, visible) for child in reversed(children[:max(0, remaining)]))
        _check_cancelled(cancelled)
        after_focus = self._ax_attr(ax_mod, app, "AXFocusedWindow")
        if (self.window_info(window_id) != win or self._uniform_scale() != scale
                or (root_visible and after_focus != focused_window)):
            raise MacOSPermissionError("window_changed", "The macOS target changed while inspected.")
        return {"elements": elements, "truncated": bool(pending) or truncated, "password_protected": protected}

    def inspect_ui(self, window_id: int, max_nodes: int = 250, max_depth: int = 6, *,
                   include_offscreen: bool = False, cancelled: Any = None) -> dict[str, Any]:
        return self._inspect_target(window_id, max_nodes, max_depth, include_offscreen, cancelled)

    def inspect_state(self, window_id: int, max_nodes: int = 250, max_depth: int = 6, *,
                      include_offscreen: bool = False, cancelled: Any = None,
                      include_document_text: bool = True) -> dict[str, Any]:
        tree = self.inspect_ui(window_id, max_nodes=max_nodes, max_depth=max_depth,
                               include_offscreen=include_offscreen, cancelled=cancelled)
        return {**tree, "focused_element": None, "document_text": None, "selected_text": None}

    def _require_capture_context(self, window_id: int, expected: dict[str, Any]) -> None:
        # No screenshots when AX inspection cannot disprove a protected field.
        # This is a conservative gate, not OS-level secure surface masking.
        tree = self._inspect_target(window_id, 300, 18, True)
        if tree["truncated"] or tree["password_protected"] or self.window_info(window_id) != expected:
            raise MacOSPermissionError("sensitive_window", "The macOS capture security context could not be verified.")
        # Background captures lack a trustworthy scoped focus, so refuse them
        # instead of relying on another window's focused element.
        focus = self.focused_element(window_id)
        if focus is None or is_secure_ax_node(focus):
            raise MacOSPermissionError("sensitive_window", "The macOS capture focus is protected or unverified.")

    def elements_at_point(self, window_id: int, x_px: int, y_px: int) -> list[dict[str, Any]]:
        ax_mod = self._require_ax()
        win = self.window_info(window_id)
        if win is None:
            return []
        scale = float(win.get("scale_factor", 1.0))
        x_pt, y_pt = pixel_to_logical_point(x_px, y_px, self._uniform_scale())
        root = self._ax_window(ax_mod, win)
        err, elem = ax_mod.AXUIElementCopyElementAtPosition(root, x_pt, y_pt, None)
        if err != 0 or elem is None or not self._ax_pid_matches(ax_mod, elem, win["pid"]):
            raise MacOSPermissionError("uia_unavailable", "The macOS point target is unverified.")
        if self._ax_attr(ax_mod, elem, "AXWindow") != root:
            raise MacOSPermissionError("uia_unavailable", "The macOS point target is outside the approved window.")
        return [sanitize_ax_node(self._ax_element_to_dict(ax_mod, elem, scale))]

    def focused_element(self, window_id: int, *, readback: bool = False) -> dict[str, Any] | None:
        ax_mod = self._require_ax()
        win = self.window_info(window_id)
        if win is None:
            return None
        scale = float(win.get("scale_factor", 1.0))
        ax_app = ax_mod.AXUIElementCreateApplication(int(win["pid"]))
        focused = self._ax_attr(ax_mod, ax_app, "AXFocusedUIElement")
        if focused is None or not self._ax_pid_matches(ax_mod, focused, win["pid"]):
            return None
        root = self._ax_window(ax_mod, win)
        focused_window = self._ax_attr(ax_mod, focused, "AXWindow")
        if focused_window is None or focused_window != root:
            return None
        node = sanitize_ax_node(self._ax_element_to_dict(ax_mod, focused, scale))
        if not readback and "value" in node:
            node.pop("value", None)
        return node

    def reject_protected_focus(self, window_id: int) -> None:
        focused = self.focused_element(window_id, readback=False)
        if focused is None or is_secure_ax_node(focused):
            raise MacOSPermissionError(
                "sensitive_window",
                "Focused element is protected or unverified; reading or injecting input is prohibited.",
            )

    def send_click(self, x_px: int, y_px: int, *, button: str = "left", count: int = 1) -> None:
        if not is_macos():
            return
        self._require_ax()
        import Quartz  # type: ignore[import-not-found]

        scale = self._uniform_scale()
        x_pt, y_pt = pixel_to_logical_point(x_px, y_px, scale)
        btn = button.lower()
        if btn == "right":
            down_type, up_type, mouse_btn = Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight
        else:
            down_type, up_type, mouse_btn = Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft

        move_ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x_pt, y_pt), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, move_ev)
        for click_idx in range(1, max(1, int(count)) + 1):
            down_ev = Quartz.CGEventCreateMouseEvent(None, down_type, (x_pt, y_pt), mouse_btn)
            up_ev = Quartz.CGEventCreateMouseEvent(None, up_type, (x_pt, y_pt), mouse_btn)
            Quartz.CGEventSetIntegerValueField(down_ev, Quartz.kCGMouseEventClickState, click_idx)
            Quartz.CGEventSetIntegerValueField(up_ev, Quartz.kCGMouseEventClickState, click_idx)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, down_ev)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, up_ev)

    def send_drag(self, points_px: list[tuple[int, int]]) -> None:
        if not is_macos() or len(points_px) < 2:
            return
        self._require_ax()
        import Quartz  # type: ignore[import-not-found]

        scale = self._uniform_scale()
        start_pt = pixel_to_logical_point(*points_px[0], scale)
        down_ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, start_pt, Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, down_ev)
        for pt_px in points_px[1:]:
            pt = pixel_to_logical_point(*pt_px, scale)
            drag_ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDragged, pt, Quartz.kCGMouseButtonLeft)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, drag_ev)
            time.sleep(0.01)
        end_pt = pixel_to_logical_point(*points_px[-1], scale)
        up_ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, end_pt, Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, up_ev)

    def send_scroll(self, x_px: int, y_px: int, *, horizontal: int = 0, vertical: int = 0) -> None:
        if not is_macos():
            return
        self._require_ax()
        import Quartz  # type: ignore[import-not-found]

        scale = self._uniform_scale()
        x_pt, y_pt = pixel_to_logical_point(x_px, y_px, scale)
        move_ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x_pt, y_pt), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, move_ev)
        scroll_ev = Quartz.CGEventCreateScrollWheelEvent(
            None, Quartz.kCGScrollEventUnitLine, 2, int(vertical), int(horizontal),
        )
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, scroll_ev)

    def send_shortcut(self, shortcut: str) -> None:
        if not is_macos():
            return
        self._require_ax()
        import Quartz  # type: ignore[import-not-found]

        parsed = parse_macos_shortcut(shortcut)
        down_ev = Quartz.CGEventCreateKeyboardEvent(None, parsed.key_code, True)
        up_ev = Quartz.CGEventCreateKeyboardEvent(None, parsed.key_code, False)
        if parsed.modifier_flags:
            Quartz.CGEventSetFlags(down_ev, parsed.modifier_flags)
            Quartz.CGEventSetFlags(up_ev, parsed.modifier_flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, down_ev)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, up_ev)

    def send_unicode_text(self, text: str) -> None:
        if not is_macos() or not text:
            return
        self._require_ax()
        import Quartz  # type: ignore[import-not-found]

        for chunk in chunk_unicode_utf16(text, _UTF16_CHUNK_LIMIT):
            down_ev = Quartz.CGEventCreateKeyboardEvent(None, 0, True)
            up_ev = Quartz.CGEventCreateKeyboardEvent(None, 0, False)
            utf16_len = len(chunk.encode("utf-16-le")) // 2
            Quartz.CGEventKeyboardSetUnicodeString(down_ev, utf16_len, chunk)
            Quartz.CGEventKeyboardSetUnicodeString(up_ev, utf16_len, chunk)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, down_ev)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, up_ev)

    def application_image(self, window: dict[str, Any]) -> str | None:
        proc = str(window.get("process") or window.get("bundle_id") or "").strip()
        return proc or None

    def chrome_address_bar_available(self, window_id: int) -> bool:
        return False

    def focused_chrome_address(self, window_id: int) -> tuple[dict[str, Any], str] | None:
        return None

    def find_exact(self, window_id: int, name: str | None = None, automation_id: str | None = None, *,
                   top_level_only: bool = False, control_type: str | None = None) -> dict[str, Any]:
        if not name and not automation_id and control_type is None:
            raise MacOSPermissionError("invalid_ui_selector", "Supply an exact accessibility selector.")
        tree = self.inspect_ui(window_id, max_nodes=300, max_depth=18, include_offscreen=False)
        matches = [node for node in tree["elements"] if not node["password"] and node["enabled"]
                   and not node["offscreen"] and (not name or node["name"] == name)
                   and (not automation_id or node["automation_id"] == automation_id)
                   and (control_type is None or node["control_type"] == control_type)]
        # A miss is not proof of absence if visibility or traversal was
        # incomplete, or if result bounds were exceeded.
        return {"elements": matches[:16], "truncated": tree["truncated"] or len(matches) > 16}

    def focus_element(self, window_id: int, runtime_id: Any) -> bool:
        return False

    def point_matches(self, window_id: int, x: int, y: int, runtime_id: Any) -> bool:
        return False

    def match_template(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"matches": []}

    def dispatch_macos_action(
        self,
        action: tuple[Any, ...],
        *,
        x: int | None = None,
        y: int | None = None,
    ) -> None:
        kind = action[0]
        if kind == "click":
            if x is None or y is None:
                raise ValueError("Click action requires x and y coordinates.")
            button = str(action[1]) if len(action) > 1 else "left"
            count = int(action[2]) if len(action) > 2 else 1
            self.send_click(x, y, button=button, count=count)
        elif kind == "drag":
            points = list(action[1])
            self.send_drag(points)
        elif kind == "scroll":
            horizontal = int(action[1]) if len(action) > 1 else 0
            vertical = int(action[2]) if len(action) > 2 else 0
            self.send_scroll(int(x or 0), int(y or 0), horizontal=horizontal, vertical=vertical)
        elif kind == "key":
            self.send_shortcut(str(action[1]))
        elif kind == "text":
            self.send_unicode_text(str(action[1]))
        else:
            raise ValueError(f"Unsupported macOS desktop action: {kind!r}")

    def close(self) -> None:
        return None
