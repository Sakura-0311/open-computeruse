"""Bounded execution of an allowlisted sequence of existing desktop methods."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json
from time import monotonic, sleep
from typing import Callable

from .desktop_auth import DesktopAuthorizationError
from .foreground_guard import ForegroundGuard
from .input_devices import ActionRejected
from .macos_permissions import MacOSPermissionError
from .platform_compat import is_windows
from .windows import WindowsObservationError


@dataclass(frozen=True)
class BatchStep:
    name: str
    action: Callable
    writes: bool = True
    ready_probe: Callable[[str], bool] | None = None
    probe_interval_ms: int = 25
    ready_timeout_ms: int = 1500
    background_only: bool = False
    background_capable: bool = False


class BatchControl:
    def __init__(self, window: dict, *, foreground_guard: bool = True):
        self.rect = tuple(window["rect"])
        self.deadline = monotonic() + 30
        self.monitor = None
        self._foreground_guard = foreground_guard

    def remaining(self) -> float:
        return max(0, self.deadline - monotonic())

    def start(self) -> None:
        if not self._foreground_guard or not is_windows():
            self.monitor = None
            return
        try:
            self.monitor = ForegroundGuard(self.rect, overlay=False).__enter__()
        except OSError as error:
            raise ActionRejected("The foreground batch guard could not start.",
                                 code="foreground_guard_unavailable") from error

    def close(self) -> None:
        if self.monitor is not None:
            self.monitor.close()
            self.monitor = None

    def check(self) -> None:
        if self.monitor is not None:
            if self.monitor.interrupted.is_set():
                raise ActionRejected("The local user took over the desktop.", code="USER_INTERRUPTED")
            if not self.monitor.healthy:
                raise ActionRejected("The foreground batch guard stopped.", code="foreground_guard_unavailable")
        if not self.remaining():
            raise ActionRejected("The foreground batch ran out of time.", code="batch_timeout")

    @contextmanager
    def approval_window(self):
        self.check()
        self.close()
        try:
            yield
        finally:
            if self.remaining():
                self.start()


def require_visible(desktop, lease, name, automation_id, control_type, seconds, expected):
    result = desktop.verify_visible(lease, name, seconds, expected, automation_id=automation_id,
                                    control_type=control_type)
    if result["visible"] != expected or (not expected and result["scan_truncated"]):
        raise ActionRejected("The required UI state was not confirmed.", code="batch_verification_failed")
    return result


def wait_for(desktop, lease, title, selector, timeout_ms, settle_ms):
    initial = desktop.current(lease)
    deadline = monotonic() + timeout_ms / 1000
    steady = None
    while True:
        window = desktop.current(lease)
        desktop._same_geometry(initial, window)
        ready = title is None or title.casefold() in window["title"].casefold()
        if ready and selector is not None:
            name, automation_id, control_type = selector
            result = desktop.verify_visible(lease, name, 0, True, automation_id=automation_id,
                                            control_type=control_type)
            ready = result["visible"]
        now = monotonic()
        if ready:
            if steady is None or steady[0] != window["title"]:
                steady = (window["title"], now)
            if now - steady[1] >= settle_ms / 1000:
                return {"visible": True, "title": window["title"]}
        else:
            steady = None
        if now >= deadline:
            raise ActionRejected("The expected window state did not appear in time.", code="batch_verification_failed")
        sleep(min(0.05, deadline - now))


current_batch: ContextVar[BatchControl | None] = ContextVar("current_batch", default=None)


def _failure_fields(error: Exception) -> tuple[str, dict]:
    """Split a structured rejection into readable text plus native diagnostics.

    Some tools raise ``ActionRejected(json.dumps({...}))`` so the caller can read
    ``ocr_candidates`` and friends. Dumping that whole string into
    ``stop_reason["message"]`` double-encodes the JSON, so the human text and the
    diagnostic fields are lifted out and kept as real JSON values.
    """
    text = str(error)
    if not text.lstrip().startswith("{"):
        return text[:240], {}
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError):
        return text[:240], {}
    if not isinstance(payload, dict):
        return text[:240], {}
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        message = text
    details = {
        key: value for key, value in payload.items()
        if key not in {"code", "message", "outcome"} and value is not None
    }
    return message[:240], details


def run_batch(desktop, lease: str, steps: list[BatchStep], *, wait_mode: str = "adaptive") -> dict:
    started = monotonic()
    grant = desktop._grant(lease)
    all_bg_only = bool(steps) and all(step.background_only for step in steps)
    all_bg_capable = bool(grant.background) and bool(steps) and all(step.background_capable for step in steps)
    in_background = False
    try:
        original = desktop.current(lease)
    except WindowsObservationError as err:
        if not (all_bg_only or all_bg_capable) or err.code != "foreground_changed":
            raise
        original = desktop._background_window(lease)
        in_background = True
    needs_fg_lock = any(step.writes and not step.background_only for step in steps) and not in_background
    if needs_fg_lock:
        desktop._require_foreground_input_lock(lease, window=original)
    batch = BatchControl(original, foreground_guard=not (all_bg_only or in_background))
    completed = []
    token = current_batch.set(batch)
    try:
        batch.start()
        for index, step in enumerate(steps):
            returned = False
            try:
                if desktop.stopped.is_set():
                    raise ActionRejected("Emergency stop is active.", code="emergency_stop")
                if step.writes and not step.background_only and not in_background:
                    desktop._verify_batch_foreground_lock()
                if wait_mode == "adaptive" and step.ready_probe is not None and not in_background and not step.background_only:
                    probe_deadline = monotonic() + max(0.05, min(1.5, step.ready_timeout_ms / 1000.0))
                    interval_s = max(0.01, min(0.25, step.probe_interval_ms / 1000.0))
                    while True:
                        if desktop.stopped.is_set():
                            raise ActionRejected("Emergency stop is active.", code="emergency_stop")
                        batch.check()
                        if step.ready_probe(lease):
                            break
                        rem = probe_deadline - monotonic()
                        if rem <= 0:
                            break
                        sleep(min(interval_s, rem))
                transition = step.name in {"wait_for", "wait", "wait_text"}
                next_is_wait = index + 1 < len(steps) and steps[index + 1].name in {"wait_for", "wait", "wait_text"}
                if in_background or all_bg_only:
                    desktop._background_window(lease, None if transition else original["title"])
                elif transition:
                    desktop._same_geometry(original, desktop.current(lease))
                else:
                    desktop._same_target(lease, original)
                result = step.action(lease)
                returned = True
                if desktop.stopped.is_set():
                    raise ActionRejected("Emergency stop activated during step.", code="emergency_stop")
                if in_background or all_bg_only:
                    after = desktop._background_window(lease, None if (transition or next_is_wait) else original["title"])
                    desktop._same_geometry(original, after)
                    if transition or next_is_wait:
                        original = after
                elif transition or next_is_wait:
                    after = desktop.current(lease)
                    desktop._same_geometry(original, after)
                    if step.name == "wait_for":
                        if result["title"] != after["title"]:
                            raise ActionRejected("The window changed after the wait.", code="window_changed")
                        original = after
                    else:
                        original = after
                else:
                    desktop._same_target(lease, original)
            except (ActionRejected, DesktopAuthorizationError, WindowsObservationError, MacOSPermissionError) as error:
                desktop.invalidate_observations()
                code = getattr(error, "code", None) or "batch_step_rejected"
                # An emergency stop does not roll back a write already dispatched.
                unknown = getattr(error, "outcome_unknown", False) or (returned and step.writes)
                message, details = _failure_fields(error)
                failure = {
                    "code": code,
                    "outcome": "unknown" if unknown else "not_executed",
                    "message": message,
                    **details,
                }
                if code == "scope_not_granted":
                    failure.update(retryable=False, next="local_restart", message=str(error))
                if getattr(error, "settings_url", None):
                    failure["settings_url"] = error.settings_url
                return {
                    "completed_steps": completed,
                    "total_steps": len(steps),
                    "failed_index": index,
                    "stopped_at_index": index,
                    "stop_reason": code,
                    "failure": failure,
                    "wait_mode": wait_mode,
                    "elapsed_ms": round((monotonic() - started) * 1000, 1),
                }
            auto_icon = result.pop("_auto_icon", None) if isinstance(result, dict) else None
            is_pwd = bool(result.pop("_is_password", False)) if isinstance(result, dict) else False
            completed.append({
                "index": index,
                "action": step.name,
                **(
                    {"ocr": result}
                    if step.name == "read_window_ocr"
                    else (
                        {"matched": bool(result.get("matched")), "elapsed_ms": result.get("elapsed_ms", 0)}
                        if step.name == "wait_text"
                        else (
                            {"waited_ms": result.get("waited_ms", 0)}
                            if step.name == "wait"
                            else (
                                {"icon_id": result.get("icon_id"), "score": result.get("score")}
                                if step.name == "click_icon" and isinstance(result, dict)
                                else ({} if step.writes else {"visible": result["visible"]})
                            )
                        )
                    )
                ),
                **({"_auto_icon": auto_icon} if auto_icon else {}),
                **({"_is_password": True} if is_pwd else {}),
            })
        return {
            "completed_steps": completed,
            "total_steps": len(steps),
            "failed_index": None,
            "stopped_at_index": None,
            "stop_reason": None,
            "wait_mode": wait_mode,
            "elapsed_ms": round((monotonic() - started) * 1000, 1),
        }
    finally:
        batch.close()
        current_batch.reset(token)
