"""Interactive Windows approval and an independent, local stop shortcut."""

import ctypes
from ctypes import wintypes
import logging
import math
import os
import struct
import threading
import time
import unicodedata
from collections.abc import Callable
from typing import Literal

from . import BRAND_NAME, SERVER_NAME
from .foreground_guard import current_step
from .pending_approval import notify_pending
from .approval_theme import ApprovalDialogTheme


STOP_HOTKEY_LABEL = "Ctrl+Alt+F11"
FULL_ACCESS_STOP_HOTKEY_LABEL = "Esc"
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
        summary = "\r\n\r\n".join((
            f"请求来源　{BRAND_NAME}",
            f"风险级别　{_display_value(risk, 24)}",
            f"操作　{_display_value(action, 120)}",
            f"目标　{_display_value(target, 512)}",
            f"影响及参数　{_display_value(details, 2048)}",
        ))
        deadline = time.monotonic() + timeout_seconds
        prompt_info = {"action": _display_value(action, 120), "target": _display_value(target, 512),
                       "risk": _display_value(risk, 24)}
        step = current_step.get()
        if step is not None and getattr(step, "confirm_mode", "dialog") == "subtitle_bar":
            decision = step.request_inline_approval(prompt_info, deadline, cancelled, durations)
            if time.monotonic() < deadline and (cancelled is None or not cancelled()):
                if decision == "once":
                    return _FIRST_DURATION if durations else _APPROVE
                if durations and decision in _DURATIONS:
                    return _FIRST_DURATION + _DURATIONS.index(decision)
            return _CANCEL
        result = _show_confirmation(summary, deadline, cancelled, application=application,
                                    allow_remember=allow_remember, prompt_info=prompt_info,
                                    **({"durations": True} if durations else {}))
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


def _dialog_layout(summary: str, *, application: bool = False, allow_remember: bool = False,
                   durations: bool = False):
    """Arrange the same native controls with an explicit risk and duration hierarchy."""
    width = 348
    height = 260 if durations else 237
    risk = next((line.removeprefix("风险级别　") for line in summary.split("\r\n")
                 if line.startswith("风险级别　")), "")
    risk_text = {
        "L0": "L0 · 状态读取",
        "L1": "L1 · 低风险观察",
        "L2": "L2 · 中风险操作",
        "L3": "L3 · 高风险操作 · 仅本次有效",
    }.get(risk, "请核对请求来源、目标和风险级别")
    if durations:
        title = "授权范围确认"
        footer_y = 236
        buttons = [
            (_WS_TABSTOP | 1, (174, footer_y, 76, 20), _CANCEL, 0x0080, "拒绝"),
            (_WS_TABSTOP, (258, footer_y, 76, 20), _APPROVE, 0x0080, "批准所选范围"),
        ]
        # Keep the radio group together; the native callback still selects 30 days.
        radios = [(9 | (_WS_TABSTOP | 0x20000 if index == 0 else 0),
                   (16 + index * 63, 199, 61, 16), _FIRST_DURATION + index, 0x0080, label)
                  for index, label in enumerate(_DURATION_LABELS)]
        scope = [
            (0, (14, 183, 320, 12), 106, 0x0082, "授权期限"),
            *radios,
            (0, (14, 217, 320, 13), 107, 0x0082,
             "默认 30 天。永久需主动选择；可在控制台撤销。"),
        ]
    else:
        title = "本机操作确认"
        footer_y = 212
        approve_text = "本次允许" if application else "批准此次操作"
        if allow_remember:
            buttons = [
                (_WS_TABSTOP | 1, (88, footer_y, 72, 20), _CANCEL, 0x0080, "拒绝"),
                (_WS_TABSTOP, (168, footer_y, 72, 20), _APPROVE, 0x0080, approve_text),
                (_WS_TABSTOP, (248, footer_y, 86, 20), _REMEMBER, 0x0080, "始终允许此应用"),
            ]
            hint = "仅在明确需要时，才选择始终允许此应用。"
        else:
            buttons = [
                (_WS_TABSTOP | 1, (174, footer_y, 76, 20), _CANCEL, 0x0080, "拒绝"),
                (_WS_TABSTOP, (258, footer_y, 76, 20), _APPROVE, 0x0080, approve_text),
            ]
            hint = "仅本次有效，不会写入长期授权库。"
        scope = [(0, (14, 184, 320, 16), 107, 0x0082, hint)]
    # Cancel stays the first tab stop and the only default push button.
    controls = [
        *buttons,
        (0, (14, 9, 186, 16), 104, 0x0082, title),
        (2, (202, 9, 132, 14), _COUNTDOWN, 0x0082, "超时自动拒绝"),
        (0, (14, 29, 320, 13), 105, 0x0082, risk_text),
        (0x10, (14, 44, 320, 1), 108, 0x0082, ""),
        (0, (14, 49, 320, 12), 109, 0x0082, "请求详情（可滚动、复制）"),
        (_WS_TABSTOP | 0x00800000 | 0x00200000 | 0x00000844,
         (14, 63, 320, 112), 102, 0x0081, summary),
        *scope,
    ]
    return width, height, controls


def _dialog_template(summary: str, *, application: bool = False, allow_remember: bool = False,
                     durations: bool = False) -> bytes:
    # Native controls retain the original IDs and callback semantics.
    width, height, layout = _dialog_layout(summary, application=application,
                                          allow_remember=allow_remember, durations=durations)
    controls = [_control_template(*item) for item in layout]
    # Expose the owned modal in the taskbar; Windows restores the original owner.
    extended_style = _WS_EX_TOPMOST | _WS_EX_APPWINDOW
    dialog = bytearray(struct.pack("<IIHhhhh", 0x80C808C0, extended_style, len(controls), 0, 0, width, height))
    dialog.extend(b"\0\0\0\0")
    dialog.extend((_DIALOG_TITLE + "\0").encode("utf-16-le"))
    dialog.extend(struct.pack("<H", 10))
    dialog.extend("Microsoft YaHei UI\0".encode("utf-16-le"))
    for control in controls:
        dialog.extend(b"\0" * (-len(dialog) % 4))
        dialog.extend(control)
    return bytes(dialog)


def _show_confirmation(
    summary: str, deadline: float, cancelled: Callable[[], bool] | None, *,
    application: bool = False, allow_remember: bool = False, durations=False,
    prompt_info: dict | None = None,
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
                    hwnd, _FIRST_DURATION, _FIRST_DURATION + 4, _FIRST_DURATION + _DURATIONS.index("30d")
                ):
                    finish(hwnd, _CANCEL)
                    return 1
                try:
                    theme = ApprovalDialogTheme(hwnd, summary)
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
                caption = f"{max(0, remaining)} 秒后自动拒绝"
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

    template = ctypes.create_string_buffer(_dialog_template(summary, application=application, allow_remember=allow_remember, durations=durations))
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


class StopHotkey:
    """Register a global stop shortcut on an independent Windows message thread."""

    def __init__(self, callback: Callable[[], None], *, modifiers: int = 0x4003,
                 virtual_key: int = 0x7A, label: str = STOP_HOTKEY_LABEL):
        self._callback = callback
        self._modifiers = modifiers
        self._virtual_key = virtual_key
        self.label = label
        self._thread: threading.Thread | None = None
        self._started = threading.Event()
        self._closing = threading.Event()
        self._registered = False

    def start(self) -> bool:
        if os.name != "nt":
            return False
        if self._thread is None or not self._thread.is_alive():
            self._started.clear()
            self._closing.clear()
            self._thread = threading.Thread(target=self._run, name="gemini-stop-hotkey", daemon=True)
            self._thread.start()
        if not self._started.wait(2):
            self.close()
        return self._registered and not self._closing.is_set()

    def close(self) -> None:
        self._closing.set()
        thread = self._thread
        if thread is None or not thread.is_alive():
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.PostThreadMessageW.argtypes = (
            wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        )
        user32.PostThreadMessageW.restype = wintypes.BOOL
        user32.PostThreadMessageW(thread.native_id, _WM_QUIT, 0, 0)
        if thread is not threading.current_thread():
            thread.join(2)

    def _run(self) -> None:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
            user32.UnregisterHotKey.restype = wintypes.BOOL
            message_args = (ctypes.POINTER(_Message), wintypes.HWND, wintypes.UINT, wintypes.UINT)
            user32.PeekMessageW.argtypes = (*message_args, wintypes.UINT)
            user32.PeekMessageW.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = message_args
            user32.GetMessageW.restype = ctypes.c_int
            message = _Message()
            user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)
            if self._closing.is_set() or not user32.RegisterHotKey(
                None, _HOTKEY_ID, self._modifiers, self._virtual_key,
            ):
                return
            self._registered = True
            self._started.set()
            while not self._closing.is_set() and user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == _WM_HOTKEY and message.wParam == _HOTKEY_ID and not self._closing.is_set():
                    try:
                        self._callback()
                    except Exception:
                        _LOGGER.error("Local emergency stop callback failed")
        except Exception:
            _LOGGER.warning("Local Windows stop shortcut could not be registered")
        finally:
            if self._registered:
                user32.UnregisterHotKey(None, _HOTKEY_ID)
                self._registered = False
            self._started.set()
