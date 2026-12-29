"""Interactive Windows approval and an independent, local stop shortcut."""

import ctypes
from ctypes import wintypes
import json
import logging
import math
import os
import struct
import threading
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from . import BRAND_NAME, SERVER_NAME
from .foreground_guard import current_step
from .pending_approval import notify_pending
from .approval_theme import ApprovalDialogTheme
from .approval_locale import labels, local_locale
from .scope_prompt import render


STOP_HOTKEY_LABEL = "Esc"
FULL_ACCESS_STOP_HOTKEY_LABEL = "Esc"
_HOTKEY_BROADCAST_ENV = "OCU_STOP_BROADCAST_FILE"
_OWNER_MUTEX_PREFIX = "Local\\OpenComputerUseEscOwner"
_MUTEX_SYNCHRONIZE = 0x00100000
_ERROR_ALREADY_EXISTS = 183
_LOGGER = logging.getLogger(__name__)
_DIALOG_TITLE = f"{BRAND_NAME} — 本机授权"
_APPROVE = 100
_CANCEL = 2
_COUNTDOWN = 101
_REMEMBER = 103
_TIMER = 1
_HOTKEY_ID = 1
_WM_QUIT = 0x0012
_WM_HOTKEY = 0x0312
_WM_INITDIALOG = 0x0110
_WM_ACTIVATE = 0x0006
_WM_CLOSE = 0x0010
_WM_COMMAND = 0x0111
_WM_TIMER = 0x0113
_WS_CHILD = 0x40000000
_WS_VISIBLE = 0x10000000
_WS_TABSTOP = 0x00010000
_WS_EX_TOPMOST = 0x00000008
_WS_EX_APPWINDOW = 0x00040000

ApplicationApproval = Literal["deny", "once", "remember"]


def confirm(action: str, target: str, details: str, risk: str, timeout_seconds: int = 25,
            cancelled: Callable[[], bool] | None = None) -> bool:
    """Ask on the current Windows desktop for exactly one action.

    The caller serializes control actions and checks the original target again
    before acting. Supply only display-safe details, without credentials.
    """
    return _request_approval(action, target, details, risk, timeout_seconds, cancelled) == _APPROVE


def confirm_application(
    action: str, target: str, details: str, risk: str, timeout_seconds: int = 25,
    cancelled: Callable[[], bool] | None = None, *, allow_remember: bool = True,
) -> ApplicationApproval:
    """Ask locally whether to allow this application now or remember its identity."""
    result = _request_approval(action, target, details, risk, timeout_seconds, cancelled,
                               application=True, allow_remember=allow_remember)
    if result == _APPROVE:
        return "once"
    if result == _REMEMBER and allow_remember:
        return "remember"
    return "deny"


_DURATIONS = ("once", "session", "7d", "30d", "forever")
_DURATION_LABELS = ("仅本次", "本次会话", "7 天", "30 天", "永久")
_FIRST_DURATION = 110


def confirm_scope(action, target, details, risk, cancelled, reusable):
    if notify := notify_pending.get():
        notify()
    result = _request_approval(action, target, details, risk, 25, cancelled, durations=reusable)
    if not reusable and result == _APPROVE:
        return "once"
    index = result - _FIRST_DURATION
    return _DURATIONS[index] if reusable and 0 <= index < len(_DURATIONS) else "deny"


def _request_approval(
    action: str, target: str, details: str, risk: str, timeout_seconds: int,
    cancelled: Callable[[], bool] | None, *, application: bool = False, allow_remember: bool = False,
    durations: bool = False,
) -> int:
    if os.name != "nt" or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 60:
        return _CANCEL
    try:
        locale = local_locale()
        action, target, details = (render(value, locale) for value in (action, target, details))
        summary = _approval_summary(
            labels(locale)["launch_action"] if risk == "L3" and durations else action,
            target, details, risk, locale)
        deadline = time.monotonic() + timeout_seconds
        prompt_info = {"action": _display_value(action, 120), "target": _display_value(target, 512),
                       "risk": _display_value(risk, 24)}
        step = current_step.get()
        # The capsule can acknowledge only a pending low/medium-risk one-shot
        # operation. L3, unknown risk, application and reusable scope approval
        # always use the existing native confirmation window. Initial target
        # selection also uses it until the foreground guard has been installed.
        if (step is not None and getattr(step, "monitor", None) is not None
                and getattr(step, "confirm_mode", "dialog") == "subtitle_bar"
                and risk in {"L1", "L2"} and not application and not allow_remember and not durations):
            decision = step.request_inline_approval(prompt_info, deadline, cancelled, durations)
            if time.monotonic() < deadline and (cancelled is None or not cancelled()):
                if decision == "once":
                    return _APPROVE
            return _CANCEL
        result = _show_confirmation(summary, deadline, cancelled, application=application,
                                    allow_remember=allow_remember, prompt_info=prompt_info, locale=locale,
                                    **({"durations": True, "default_once": risk == "L3"} if durations else {}))
        if time.monotonic() < deadline and (cancelled is None or not cancelled()):
            return result
    except Exception:
        _LOGGER.warning("Local Windows approval could not be displayed or validated")
    return _CANCEL


def _display_value(value: str, max_length: int) -> str:
    if not isinstance(value, str) or len(value) > max_length or not value.strip():
        raise ValueError("invalid approval field")
    # Display control, bidi, and whitespace characters such as a newline as
    # escapes so a parameter cannot add a line that looks like a prompt label.
    return "".join(
        char if (char == " " or unicodedata.category(char)[0] not in "CZ") else f"[U+{ord(char):04X}]"
        for char in value
    )


def _control_template(style: int, bounds: tuple[int, int, int, int], control_id: int,
                      window_class: int, title: str = "") -> bytes:
    return (
        struct.pack("<IIhhhhH", style | _WS_CHILD | _WS_VISIBLE, 0, *bounds, control_id)
        + struct.pack("<HH", 0xFFFF, window_class)
        + title.encode("utf-16-le") + b"\0\0"
        + b"\0\0"
    )


def _approval_summary(action, target, details, risk, locale):
    t = labels(locale)
    return "\r\n\r\n".join((
        f"{t['source']}　{BRAND_NAME}",
        f"{t['risk']}　{_display_value(risk, 24)}",
        f"{t['action']}　{_display_value(action, 120)}",
        f"{t['target']}　{_display_value(target, 512)}",
        f"{t['details']}　{_display_value(details, 2048)}",
    ))


def _summary_risk(summary, locale):
    prefix = labels(locale)["risk"] + "　"
    return next((line.removeprefix(prefix) for line in summary.split("\r\n")
                 if line.startswith(prefix)), "")


def _dialog_layout(summary: str, *, application: bool = False, allow_remember: bool = False,
                   durations: bool = False, default_once: bool = False, locale: str = "zh-CN"):
    """Arrange native controls without changing any decision or approval scope."""
    t = labels(locale)
    width = 448
    height = 316 if durations else 258
    risk = _summary_risk(summary, locale)
    risk_key = "risk3_launch" if risk == "L3" and durations and default_once else {
        "L0": "risk0", "L1": "risk1", "L2": "risk2", "L3": "risk3",
    }.get(risk, "risk_unknown")
    risk_text = (risk + " · " if risk in {"L0", "L1", "L2", "L3"} else "") + t[risk_key]
    if durations:
        title = t["scoped_title"]
        footer_y = 288
        buttons = [
            (_WS_TABSTOP | 1, (192, footer_y, 104, 22), _CANCEL, 0x0080, t["deny"]),
            (_WS_TABSTOP, (304, footer_y, 130, 22), _APPROVE, 0x0080, t["approve_scope"]),
        ]
        radios = [(9 | (_WS_TABSTOP | 0x20000 if index == 0 else 0),
                   (16 + index * 83, 199, 81, 20), _FIRST_DURATION + index, 0x0080, t[key])
                  for index, key in enumerate(("once", "session", "seven", "thirty", "forever"))]
        scope = [
            (0, (14, 183, 420, 12), 106, 0x0082, t["duration"]),
            *radios,
            (0, (14, 224, 420, 36), 107, 0x0082,
             t["default_once" if default_once else "default30"]),
            (0, (14, 263, 420, 20), 115, 0x0082, t["launch_instance"]) if default_once else
            (0, (14, 263, 420, 20), 115, 0x0082, ""),
        ]
    else:
        title = t["one_title"]
        footer_y = 230
        approve_text = t["approve_app" if application else "approve_once"]
        if allow_remember:
            buttons = [
                (_WS_TABSTOP | 1, (86, footer_y, 90, 22), _CANCEL, 0x0080, t["deny"]),
                (_WS_TABSTOP, (184, footer_y, 104, 22), _APPROVE, 0x0080, approve_text),
                (_WS_TABSTOP, (296, footer_y, 138, 22), _REMEMBER, 0x0080, t["remember"]),
            ]
            hint = t["hint_remember"]
        else:
            buttons = [
                (_WS_TABSTOP | 1, (192, footer_y, 104, 22), _CANCEL, 0x0080, t["deny"]),
                (_WS_TABSTOP, (304, footer_y, 130, 22), _APPROVE, 0x0080, approve_text),
            ]
            hint = t["hint_once"]
        scope = [(0, (14, 184, 420, 42), 107, 0x0082, hint)]
    # Cancel stays the first tab stop and the only default push button.
    controls = [
        *buttons,
        (0, (14, 9, 230, 16), 104, 0x0082, title),
        (2, (250, 9, 184, 14), _COUNTDOWN, 0x0082, t["countdown"]),
        (0, (14, 29, 420, 20), 105, 0x0082, risk_text),
        (0x10, (14, 50, 420, 1), 108, 0x0082, ""),
        (0, (14, 53, 420, 12), 109, 0x0082, t["details"]),
        (_WS_TABSTOP | 0x00800000 | 0x00200000 | 0x00000844,
         (14, 67, 420, 108), 102, 0x0081, summary),
        *scope,
    ]
    return width, height, controls


def _dialog_template(summary: str, *, application: bool = False, allow_remember: bool = False,
                     durations: bool = False, default_once: bool = False, locale: str = "zh-CN") -> bytes:
    # Native controls retain the original IDs and callback semantics.
    width, height, layout = _dialog_layout(summary, application=application,
                                          allow_remember=allow_remember, durations=durations, default_once=default_once, locale=locale)
    controls = [_control_template(*item) for item in layout]
    # Expose the owned modal in the taskbar; Windows restores the original owner.
    extended_style = _WS_EX_TOPMOST | _WS_EX_APPWINDOW
    dialog = bytearray(struct.pack("<IIHhhhh", 0x80C808C0, extended_style, len(controls), 0, 0, width, height))
    dialog.extend(b"\0\0\0\0")
    dialog.extend((f"{BRAND_NAME} — {labels(locale)['title']}\0").encode("utf-16-le"))
    dialog.extend(struct.pack("<H", 10))
    dialog.extend("Microsoft YaHei UI\0".encode("utf-16-le"))
    for control in controls:
        dialog.extend(b"\0" * (-len(dialog) % 4))
        dialog.extend(control)
    return bytes(dialog)


def _show_confirmation(
    summary: str, deadline: float, cancelled: Callable[[], bool] | None, *,
    application: bool = False, allow_remember: bool = False, durations=False,
    prompt_info: dict | None = None, default_once: bool = False, locale: str = "zh-CN",
) -> int:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    dialog_proc_type = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )
    user32.DialogBoxIndirectParamW.argtypes = (
        wintypes.HINSTANCE, ctypes.c_void_p, wintypes.HWND, dialog_proc_type, wintypes.LPARAM,
    )
    user32.DialogBoxIndirectParamW.restype = ctypes.c_ssize_t
    user32.GetForegroundWindow.argtypes = ()
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetTimer.argtypes = (wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
    user32.SetTimer.restype = ctypes.c_size_t
    user32.SetDlgItemTextW.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.LPCWSTR)
    user32.SetDlgItemTextW.restype = wintypes.BOOL
    user32.GetDlgItem.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.GetDlgItem.restype = wintypes.HWND
    user32.EndDialog.argtypes = (wintypes.HWND, ctypes.c_ssize_t)
    user32.EndDialog.restype = wintypes.BOOL
    user32.CheckRadioButton.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int)
    user32.IsDlgButtonChecked.argtypes = (wintypes.HWND, ctypes.c_int)
    owner = user32.GetForegroundWindow()
    if not owner:
        return _CANCEL
    activated = False
    closing = False
    affirmative = (_APPROVE, _REMEMBER) if allow_remember else (_APPROVE,)

    def finish(hwnd, result):
        nonlocal closing
        # Closing the dialog can synchronously deactivate it. The original
        # disposition must survive that nested window message.
        closing = True
        if not user32.EndDialog(hwnd, result):
            closing = False

    step = current_step.get()
    theme = None

    @dialog_proc_type
    def on_dialog(hwnd, message, wparam, lparam):
        nonlocal activated, theme
        if closing:
            return 0
        try:
            if message == _WM_INITDIALOG:
                if step is not None:
                    try:
                        step.dialog(hwnd, prompt_info)
                    except TypeError:
                        step.dialog(hwnd)
                if durations and not user32.CheckRadioButton(
                    hwnd, _FIRST_DURATION, _FIRST_DURATION + 4, _FIRST_DURATION + _DURATIONS.index("once" if default_once else "30d")
                ):
                    finish(hwnd, _CANCEL)
                    return 1
                try:
                    theme = ApprovalDialogTheme(hwnd, summary, risk=_summary_risk(summary, locale))
                except Exception:
                    theme = None
            if cancelled is not None and cancelled():
                finish(hwnd, _CANCEL)
                return 1
            if theme is not None:
                brush = theme.color(message, wparam, lparam)
                if brush is not None:
                    return brush
            if message in (_WM_INITDIALOG, _WM_TIMER):
                remaining = math.ceil(deadline - time.monotonic())
                caption = labels(locale)["countdown_live"].format(seconds=max(0, remaining))
                if remaining <= 0 or not user32.SetDlgItemTextW(hwnd, _COUNTDOWN, caption):
                    finish(hwnd, _CANCEL)
                elif message == _WM_INITDIALOG and not user32.SetTimer(hwnd, _TIMER, 200, None):
                    finish(hwnd, _CANCEL)
                return 1
            if message == _WM_ACTIVATE:
                if wparam & 0xFFFF:
                    activated = True
                elif activated:
                    finish(hwnd, _CANCEL)
                    return 1
            elif message == _WM_CLOSE:
                finish(hwnd, _CANCEL)
                return 1
            elif message == _WM_COMMAND:
                control_id = wparam & 0xFFFF
                if control_id == _CANCEL:
                    finish(hwnd, _CANCEL)
                    return 1
                if control_id in affirmative and wparam >> 16 == 0:
                    button = user32.GetDlgItem(hwnd, control_id)
                    if not button or lparam != button:
                        return 0
                    approved = user32.GetForegroundWindow() == hwnd and time.monotonic() < deadline
                    if durations:
                        control_id = next((index for index in range(_FIRST_DURATION, _FIRST_DURATION + 5)
                                           if user32.IsDlgButtonChecked(hwnd, index) == 1), _CANCEL)
                    finish(hwnd, control_id if approved else _CANCEL)
                    return 1
            return 0
        except Exception:
            finish(hwnd, _CANCEL)
            return 1

    template = ctypes.create_string_buffer(_dialog_template(summary, application=application, allow_remember=allow_remember, durations=durations, default_once=default_once, locale=locale))
    # A modal owner makes Windows restore the original application naturally on
    # dismissal. The caller retains responsibility for revalidating its target.
    try:
        return user32.DialogBoxIndirectParamW(None, template, owner, on_dialog, 0)
    finally:
        if theme is not None:
            theme.close()
        if step is not None:
            step.dialog(None)


class _Message(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", wintypes.POINT),
        ("lPrivate", wintypes.DWORD),
    ]


def _system_default_broadcast_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
    return (base / "OpenComputerUse" / "esc-stop-broadcast.json").resolve(strict=False)


def _default_broadcast_path() -> Path:
    override = os.environ.get(_HOTKEY_BROADCAST_ENV, "").strip()
    if override:
        return Path(override).expanduser().resolve(strict=False)
    state_dir = os.environ.get("GEMINI_MCP_STATE_DIR", "").strip()
    if state_dir:
        # Unified cross-process broadcast anchor so LocalState/proxy instances under
        # different LOCALAPPDATA views still share one Esc signal file and mutex.
        return (Path(state_dir).expanduser() / "esc-stop-broadcast.json").resolve(strict=False)
    return _system_default_broadcast_path()


class StopHotkey:
    """Shared global Esc stop shortcut on an independent Windows message thread.

    The first instance registers Esc globally (owner). Later instances share the
    same emergency stop via a monotonic-timestamp broadcast file instead of
    failing on hotkey contention. The owner publishes the timestamp atomically
    before stopping itself, and every participant stops on any timestamp newer
    than the baseline observed at startup.
    """

    def __init__(self, callback: Callable[[], None], *, modifiers: int = 0x4000,
                 virtual_key: int = 0x1B, label: str = STOP_HOTKEY_LABEL,
                 broadcast_path: Path | str | None = None):
        self._callback = callback
        self._modifiers = modifiers
        self._virtual_key = virtual_key
        self.label = label
        self._thread: threading.Thread | None = None
        self._started = threading.Event()
        self._closing = threading.Event()
        self._admission_lock = threading.Lock()
        self._accepted_stop = threading.Event()
        self._registered = False
        self._active = False
        self._owner_mutex = None
        self._broadcast_path = Path(broadcast_path) if broadcast_path is not None else _default_broadcast_path()
        self._baseline_ts = 0.0
        self._last_published_ts = 0.0

    def _owner_mutex_name(self) -> str:
        import hashlib
        key = str(self._broadcast_path.resolve(strict=False)).lower().encode("utf-8", "replace")
        return f"{_OWNER_MUTEX_PREFIX}_{hashlib.sha256(key).hexdigest()[:16]}"

    def _owner_mutex_names(self) -> tuple[str, ...]:
        names = [self._owner_mutex_name()]
        if (
            self._virtual_key == 0x1B
            and self._modifiers == 0x4000
            and self._broadcast_path.resolve(strict=False) == _system_default_broadcast_path()
        ):
            names.append(_OWNER_MUTEX_PREFIX)
        return tuple(names)

    def _acquire_owner_mutex(self, kernel32) -> int | None:
        try:
            kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
            kernel32.ReleaseMutex.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
            kernel32.CloseHandle.restype = wintypes.BOOL
            ctypes.set_last_error(0)
            handle = kernel32.CreateMutexW(None, True, self._owner_mutex_name())
            err = ctypes.get_last_error()
            if not handle:
                return None
            if err == _ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                return None
            return handle
        except Exception:
            return None

    def _ocu_owner_mutex_alive(self, kernel32) -> bool:
        try:
            kernel32.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
            kernel32.OpenMutexW.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
            kernel32.CloseHandle.restype = wintypes.BOOL
            for name in self._owner_mutex_names():
                handle = kernel32.OpenMutexW(_MUTEX_SYNCHRONIZE, False, name)
                if handle:
                    kernel32.CloseHandle(handle)
                    return True
            return False
        except Exception:
            return False

    def _release_owner_mutex(self, kernel32) -> None:
        handle = self._owner_mutex
        self._owner_mutex = None
        if handle and kernel32 is not None:
            try:
                kernel32.ReleaseMutex(handle)
            except Exception:
                pass
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass

    def start(self) -> bool:
        if os.name != "nt":
            return False
        if self._thread is None or not self._thread.is_alive():
            self._started.clear()
            with self._admission_lock:
                self._accepted_stop.clear()
                self._closing.clear()
            self._thread = threading.Thread(target=self._run, name="gemini-stop-hotkey", daemon=True)
            self._thread.start()
        if not self._started.wait(2):
            self.close()
        return self._active and not self._closing.is_set()

    @property
    def accepted_stop(self) -> bool:
        return self._accepted_stop.is_set()

    def _dispatch_stop(self) -> None:
        # Atomically admit or reject a dequeued hotkey relative to close().
        # Record admission before calling arbitrary code; a suspended callback
        # cannot hide its accepted stop from the shutdown thread.
        with self._admission_lock:
            if self._closing.is_set():
                return
            self._accepted_stop.set()
        try:
            self._callback()
        except Exception:
            _LOGGER.error("Local emergency stop callback failed")

    def _read_signal_ts(self) -> float | None:
        try:
            data = json.loads(self._broadcast_path.read_text(encoding="utf-8"))
            ts = data.get("ts")
            return float(ts) if isinstance(ts, (int, float)) else None
        except Exception:
            return None

    def _write_signal_ts(self, ts: float) -> bool:
        path = self._broadcast_path
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{id(self):x}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"ts": ts}), encoding="utf-8")
            os.replace(tmp, path)
            return True
        except Exception:
            _LOGGER.warning("Shared emergency stop signal write failed")
            return False
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass

    def _broadcast_channel_usable(self) -> bool:
        path = self._broadcast_path
        probe = path.with_name(f".{path.name}.probe.{os.getpid()}.{id(self):x}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(probe), os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            try:
                os.close(fd)
            finally:
                try:
                    probe.unlink()
                except Exception:
                    pass
            return True
        except Exception:
            return False

    def _publish_and_stop(self) -> None:
        ts = max(time.time(), self._last_published_ts + 1e-4, self._baseline_ts + 1e-4)
        self._last_published_ts = ts
        self._baseline_ts = ts
        self._write_signal_ts(ts)
        self._dispatch_stop()

    def close(self) -> bool:
        """Close admission and report whether the message thread actually exited."""
        with self._admission_lock:
            self._closing.set()
        thread = self._thread
        if thread is None or not thread.is_alive():
            return True
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostThreadMessageW.argtypes = (
                wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            )
            user32.PostThreadMessageW.restype = wintypes.BOOL
            user32.PostThreadMessageW(thread.native_id, _WM_QUIT, 0, 0)
        except Exception:
            _LOGGER.warning("Local emergency hotkey close signal did not confirm")
        if thread is not threading.current_thread():
            thread.join(2)
        return not thread.is_alive()

    def _run(self) -> None:
        user32 = None
        kernel32 = None
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
            user32.UnregisterHotKey.restype = wintypes.BOOL
            message_args = (ctypes.POINTER(_Message), wintypes.HWND, wintypes.UINT, wintypes.UINT)
            user32.PeekMessageW.argtypes = (*message_args, wintypes.UINT)
            user32.PeekMessageW.restype = wintypes.BOOL
            message = _Message()
            user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)
            if self._closing.is_set():
                return

            baseline = self._read_signal_ts()
            self._baseline_ts = baseline if baseline is not None else 0.0
            self._last_published_ts = self._baseline_ts
            if user32.RegisterHotKey(None, _HOTKEY_ID, self._modifiers, self._virtual_key):
                self._owner_mutex = self._acquire_owner_mutex(kernel32)
                self._registered = True
                self._active = True
            elif self._ocu_owner_mutex_alive(kernel32) and self._broadcast_channel_usable():
                self._active = True
            else:
                _LOGGER.warning(
                    "Emergency stop hotkey %s is occupied by another program (no live Open Computer Use owner detected); refusing to start.",
                    self.label,
                )
            if not self._active:
                return
            self._started.set()

            last_takeover_attempt = time.monotonic()
            while not self._closing.is_set():
                while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                    if message.message == _WM_HOTKEY and message.wParam == _HOTKEY_ID and self._registered:
                        self._publish_and_stop()

                ts = self._read_signal_ts()
                if ts is not None and ts > self._baseline_ts:
                    self._baseline_ts = ts
                    self._dispatch_stop()

                if not self._registered:
                    mono = time.monotonic()
                    if mono - last_takeover_attempt >= 0.25:
                        last_takeover_attempt = mono
                        if user32.RegisterHotKey(None, _HOTKEY_ID, self._modifiers, self._virtual_key):
                            self._owner_mutex = self._acquire_owner_mutex(kernel32)
                            self._registered = True
                self._closing.wait(0.05)
        except Exception:
            _LOGGER.warning("Local Windows stop shortcut could not be registered")
        finally:
            self._release_owner_mutex(kernel32)
            if user32 is not None and self._registered:
                try:
                    user32.UnregisterHotKey(None, _HOTKEY_ID)
                except Exception:
                    pass
                self._registered = False
            self._active = False
            self._started.set()
