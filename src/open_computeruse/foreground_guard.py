"""Observe local takeover during an authorized foreground input delivery."""

from contextlib import contextmanager
from contextvars import ContextVar
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
import os
from threading import Event, RLock, Thread
from typing import Callable


@dataclass(frozen=True)
class InputTarget:
    rect: tuple[int, int, int, int]
    validate: Callable[[], None]
    chunk: str | None = None
    commit: Callable[[Callable[[], int]], int] | None = None


input_target: ContextVar[InputTarget | None] = ContextVar("input_target", default=None)


current_step = ContextVar("current_step", default=None)


class Takeover:
    def __init__(self, x: int, y: int):
        self.origin = (x, y)
        self.interrupted = Event()
        self.reason = None

    def interrupt(self, reason: str) -> None:
        # Only event categories are retained; never store keyboard or pointer data.
        if self.reason is None:
            self.reason = reason
        self.interrupted.set()

    def mouse(self, x: int, y: int, *, injected: bool) -> None:
        dx, dy = x - self.origin[0], y - self.origin[1]
        if injected:
            self.origin = (x, y)
        elif dx * dx + dy * dy > 25 * 25:
            self.interrupt("mouse_motion")

    def button_or_key(self, *, injected: bool, reason: str = "physical_input") -> None:
        if not injected:
            self.interrupt(reason)

    def escape(self, *, injected: bool) -> None:
        if not injected:
            self.interrupt("escape")


class _MouseHook(ct.Structure):
    _fields_ = [
        ("point", wt.POINT), ("data", wt.DWORD), ("flags", wt.DWORD),
        ("time", wt.DWORD), ("extra", ct.c_size_t),
    ]


class _KeyHook(ct.Structure):
    _fields_ = [
        ("key", wt.DWORD), ("scan", wt.DWORD), ("flags", wt.DWORD),
        ("time", wt.DWORD), ("extra", ct.c_size_t),
    ]


def _api(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


if os.name == "nt":
    _HOOK = ct.WINFUNCTYPE(ct.c_ssize_t, ct.c_int, wt.WPARAM, wt.LPARAM)
    _WIN_EVENT = ct.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
    _user = ct.WinDLL("user32", use_last_error=True)
    _watch = _api(_user, "SetWinEventHook", wt.HANDLE, wt.DWORD, wt.DWORD, wt.HMODULE,
                  _WIN_EVENT, wt.DWORD, wt.DWORD, wt.DWORD)
    _unwatch = _api(_user, "UnhookWinEvent", wt.BOOL, wt.HANDLE)
    _foreground = _api(_user, "GetForegroundWindow", wt.HWND)
    _hit = _api(_user, "WindowFromPoint", wt.HWND, wt.POINT)
    _root = _api(_user, "GetAncestor", wt.HWND, wt.HWND, wt.UINT)
    _window_rect = _api(_user, "GetWindowRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
    _window_dpi = _api(_user, "GetDpiForWindow", wt.UINT, wt.HWND) if hasattr(_user, "GetDpiForWindow") else None
    _visible = _api(_user, "IsWindowVisible", wt.BOOL, wt.HWND)
    _affinity = _api(_user, "GetWindowDisplayAffinity", wt.BOOL, wt.HWND, ct.POINTER(wt.DWORD))
    _kernel = ct.WinDLL("kernel32", use_last_error=True)
    _install = _api(_user, "SetWindowsHookExW", wt.HANDLE, ct.c_int, _HOOK, wt.HINSTANCE, wt.DWORD)
    _unhook = _api(_user, "UnhookWindowsHookEx", wt.BOOL, wt.HANDLE)
    _next = _api(_user, "CallNextHookEx", ct.c_ssize_t, wt.HANDLE, ct.c_int, wt.WPARAM, wt.LPARAM)
    _peek = _api(_user, "PeekMessageW", wt.BOOL, ct.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT)
    _get = _api(_user, "GetMessageW", ct.c_int, ct.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
    _dispatch = _api(_user, "DispatchMessageW", ct.c_ssize_t, ct.POINTER(wt.MSG))
    _post = _api(_user, "PostThreadMessageW", wt.BOOL, wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM)
    _quit = _api(_user, "PostQuitMessage", None, ct.c_int)
    _create = _api(_user, "CreateWindowExW", wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                   ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID)
    _layer = _api(_user, "SetLayeredWindowAttributes", wt.BOOL, wt.HWND, wt.DWORD, wt.BYTE, wt.DWORD)
    _position = _api(_user, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND, ct.c_int, ct.c_int,
                     ct.c_int, ct.c_int, wt.UINT)
    _destroy = _api(_user, "DestroyWindow", wt.BOOL, wt.HWND)
    _cursor = _api(_user, "GetPhysicalCursorPos", wt.BOOL, ct.POINTER(wt.POINT))
    _key_state = _api(_user, "GetAsyncKeyState", ct.c_short, ct.c_int)
    _dpi = _api(_user, "SetThreadDpiAwarenessContext", wt.HANDLE, wt.HANDLE)
    _thread_id = _api(_kernel, "GetCurrentThreadId", wt.DWORD)
    _module = _api(_kernel, "GetModuleHandleW", wt.HINSTANCE, wt.LPCWSTR)
else:
    _HOOK = _user = _kernel = None
    _install = _unhook = _next = _peek = _get = _dispatch = _post = _quit = _create = _layer = None
    _position = _destroy = _cursor = _dpi = _thread_id = _module = None
    _window_rect = _visible = _affinity = _foreground = _hit = _root = _window_dpi = _key_state = None


@contextmanager
def physical_dpi_context():
    if _dpi is None:
        yield
        return
    previous = _dpi(wt.HANDLE(-4))  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    try:
        yield
    finally:
        if previous:
            _dpi(previous)


def pointer_at(x: int, y: int) -> bool | None:
    point = wt.POINT()
    with physical_dpi_context():
        ok = bool(_cursor(ct.byref(point)))
    return (point.x, point.y) == (x, y) if ok else None


def _border(rect: tuple[int, int, int, int]):
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    size = min(3, width, height)
    if size <= 0:
        return
    yield left, top, width, size
    yield left, bottom - size, width, size
    yield left, top, size, height
    yield right - size, top, size, height


class ForegroundGuard:
    def __init__(self, rect: tuple[int, int, int, int], *, overlay: bool = True, target_hwnd=None, takeover_pause: bool = True):
        self.takeover_pause = takeover_pause
        self.target_hwnd = target_hwnd
        self.capsule_hwnd = None
        self.stale_cause = None
        self.dialog = None
        self._inline_target = None
        self._inline_lock = RLock()
        self._inline_best = None
        # Guide is a narrower use of the same inline exception. Its buttons
        # are pinned in physical pixels and a real down/up pair is required.
        self._guide_rects = None
        self._guide_window_rect = None
        self._guide_origin = None
        self._guide_dpi = None
        self._guide_down = None
        self._guide_choice = None
        self.changed = Event()
        self.focus_dirty = Event()
        self.feedback_ready = Event()
        self.feedback_seq = 0
        self.started_input = False
        point = wt.POINT()
        with physical_dpi_context():
            ok = bool(_cursor(ct.byref(point)))
        if not ok:
            raise OSError("Could not read the local pointer.")
        self.takeover = Takeover(point.x, point.y)
        self.interrupted = self.takeover.interrupted
        self._rect = rect
        self._overlay = overlay
        self._ready = Event()
        self._closing = Event()
        self._finished = Event()
        self._ok = False
        self._thread_id = 0
        self._thread = Thread(target=self._run, name="foreground-input-guard", daemon=True)

    def __enter__(self):
        try:
            self._thread.start()
        except RuntimeError as exc:
            self.close()
            raise OSError("Could not start the local foreground guard.") from exc
        if not self._ready.wait(0.5) or not self._ok:
            self.close()
            raise OSError("Could not start the local foreground guard.")
        return self

    def __exit__(self, *_):
        self.close()

    @property
    def healthy(self):
        return self._ok and not self._finished.is_set()

    def close(self) -> bool:
        self._closing.set()
        # Thread.start() can fail before the worker exists; join() would
        # then raise. An already exited guard also needs no further quit.
        if not self._thread.is_alive():
            return True
        if self._thread_id:
            _post(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
        self._thread.join(0.5)
        return not self._thread.is_alive()

    def _capsule_rect(self, hwnd):
        # Only the authenticated loopback console supplies this HWND. Check
        # the actual top-level, visible, capture-excluded window every time.
        if not hwnd or hwnd == self.target_hwnd or _root is None:
            return None
        rect, affinity = wt.RECT(), wt.DWORD()
        with physical_dpi_context():
            if (_root(hwnd, 2) != hwnd or not _visible(hwnd)
                    or not _affinity(hwnd, ct.byref(affinity)) or affinity.value != 0x11
                    or not _window_rect(hwnd, ct.byref(rect))):
                return None
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return None
        return rect.left, rect.top, rect.right, rect.bottom

    @staticmethod
    def _distance(x, y, rect):
        left, top, right, bottom = rect
        return max(left-x, 0, x-right)**2 + max(top-y, 0, y-bottom)**2

    @staticmethod
    def _effective_dpi(hwnd):
        # A missing/failed DPI lookup is not the same as a real 96 DPI.
        # Only Guide queries this value; unknown DPI invalidates admission.
        try:
            with physical_dpi_context():
                dpi = int(_window_dpi(hwnd) or 0) if _window_dpi is not None else 0
        except (OSError, ValueError, TypeError, OverflowError):
            return None
        return dpi if 48 <= dpi <= 768 else None

    def _guide_scale(self):
        # At most 2x slack; never turn high scale into an unbounded exception.
        return min(2.0, max(1.0, self._guide_dpi / 96.0))

    def begin_inline(self, hwnd, *, guide_rects=None):
        with self._inline_lock:
            rect = self._capsule_rect(hwnd)
            if not rect or self._inline_target or self.interrupted.is_set() or self.changed.is_set():
                return False
            if guide_rects is not None:
                if not isinstance(guide_rects, dict) or set(guide_rects) != {"confirm", "cancel"}:
                    return False
                for region in guide_rects.values():
                    if (not isinstance(region, (list, tuple)) or len(region) != 4
                            or any(type(v) is not int for v in region)
                            or not (rect[0] <= region[0] < region[2] <= rect[2]
                                    and rect[1] <= region[1] < region[3] <= rect[3])):
                        return False
                a, b = guide_rects["confirm"], guide_rects["cancel"]
                if max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3]):
                    return False
                dpi = self._effective_dpi(hwnd)
                if dpi is None:
                    return False
                self._guide_rects = {name: tuple(region) for name, region in guide_rects.items()}
                self._guide_window_rect = rect
                self._guide_origin = self.takeover.origin
                self._guide_dpi = dpi
                self._guide_down = self._guide_choice = None
            self._inline_target = hwnd
            self._inline_best = self._inline_distance(*self.takeover.origin, rect)
            return True

    def _inline_distance(self, x, y, rect):
        regions = self._guide_rects.values() if self._guide_rects is not None else (rect,)
        return min(self._distance(x, y, region)**0.5 for region in regions)

    def _guide_approach(self, point):
        # Only a bounded corridor from the physical starting point to either
        # visible button. A tangential excursion around the capsule is not an
        # approval approach merely because its distance does not increase.
        ox, oy = self._guide_origin
        for l, t, r, b in self._guide_rects.values():
            if l <= point.x < r and t <= point.y < b:
                return True
            vx, vy = (l+r)/2-ox, (t+b)/2-oy
            length2 = vx*vx + vy*vy
            factor = max(0, min(1, ((point.x-ox)*vx+(point.y-oy)*vy)/length2)) if length2 else 0
            if (point.x-ox-factor*vx)**2 + (point.y-oy-factor*vy)**2 <= (48 * self._guide_scale())**2:
                return True
        return False

    def _guide_panel_approach(self, point, hwnd):
        # Before pressing, the operator may read the summary and approach the
        # button row in two motions. Only the actual, pinned panel qualifies.
        # This never records a decision or extends the path outside the panel.
        if self._guide_rects is None or self._guide_down is not None or self._guide_choice is not None:
            return False
        x, y = point.x, point.y
        left, top, right, bottom = self._guide_window_rect
        if not (left <= x < right and top <= y < bottom):
            return False
        ox, oy = self._guide_origin
        pad = 48 * self._guide_scale()
        for l, t, r, b in self._guide_rects.values():
            if (min(ox, l) - pad <= x < max(ox, r) + pad
                    and min(oy, t) - pad <= y < max(oy, b) + pad):
                return _root(_hit(point), 2) == hwnd
        return False

    def _guide_hit(self, point, hwnd):
        if _root(_hit(point), 2) != hwnd:
            return None
        return next((name for name, (l,t,r,b) in self._guide_rects.items()
                     if l <= point.x < r and t <= point.y < b), None)

    def guide_clicked(self, choice):
        with self._inline_lock:
            return (self._guide_rects is not None and self._guide_choice == choice
                    and not self.interrupted.is_set() and not self.changed.is_set()
                    and self._capsule_rect(self._inline_target) == self._guide_window_rect
                    and self._effective_dpi(self._inline_target) == self._guide_dpi)

    def end_inline(self):
        with self._inline_lock:
            self._inline_target = None
            self._inline_best = None
            self._guide_rects = self._guide_window_rect = self._guide_origin = self._guide_dpi = None
            self._guide_down = self._guide_choice = None

    def mouse_event(self, message, point, *, injected):
        with self._inline_lock:
            hwnd = self._inline_target
            if message == 0x200 and hwnd is None and not getattr(self, "takeover_pause", True):
                self.takeover.origin = (point.x, point.y)
                return
            if self._guide_rects is not None and injected:
                # No agent-generated input belongs to a physical Guide gate.
                self.takeover.button_or_key(injected=False)
                return
            if hwnd and not injected:
                rect = self._capsule_rect(hwnd)
                if not rect or (self._guide_rects is not None and
                                (rect != self._guide_window_rect or self._effective_dpi(hwnd) != self._guide_dpi)):
                    self.takeover.button_or_key(injected=False)
                    return
                if self._guide_rects is not None and message in {0x201, 0x202}:
                    hit = self._guide_hit(point, hwnd)
                    if message == 0x201 and hit and self._guide_down is None and self._guide_choice is None:
                        self._guide_down = hit
                    elif message == 0x202 and hit and hit == self._guide_down and self._guide_choice is None:
                        self._guide_choice = hit
                        self._guide_down = None
                    else:
                        self.takeover.button_or_key(injected=False)
                    self.takeover.origin = (point.x, point.y)
                    return
                if message == 0x0200:
                    # Allow approaching the nonactivating capsule, including
                    # modest path corrections; never allow unlimited motion away.
                    distance = self._inline_distance(point.x, point.y, rect)
                    approaching = (
                        distance <= self._inline_best + 25 * (self._guide_scale() if self._guide_rects is not None else 1)
                        and (self._guide_rects is None or self._guide_approach(point))
                    )
                    if ((approaching or self._guide_panel_approach(point, hwnd))
                            and (self._guide_down is None or self._guide_hit(point, hwnd) == self._guide_down)
                            and (self._guide_choice is None or self._guide_hit(point, hwnd) == self._guide_choice)):
                        self._inline_best = min(self._inline_best, distance)
                        self.takeover.origin = (point.x, point.y)
                    else:
                        self.takeover.button_or_key(injected=False)
                    return
                if self._guide_rects is None and message == 0x201 and _root(_hit(point), 2) == hwnd:
                    self.takeover.origin = (point.x, point.y)
                    return
            # A native modal deliberately suspends delivery. Its own approach
            # and left-click are ordinary approval interaction, not takeover.
            # Rebase the pointer as those events arrive; a later same-position
            # WM_MOUSEMOVE (often generated when a modal closes) is not movement.
            # Never rebase at dialog *dismissal*, which could hide a real move
            # after approval; only while the exact dialog is foreground.
            dialog = self.dialog
            modal_active = bool(dialog and _foreground() == dialog and self._guide_rects is None)
            if message == 0x0200:
                self.takeover.mouse(point.x, point.y, injected=injected or modal_active)
            elif message in {0x201, 0x203, 0x204, 0x206, 0x207, 0x209, 0x20A, 0x20B, 0x20D, 0x20E}:
                if modal_active and message in {0x201, 0x203, 0x20A, 0x20E} and _root(_hit(point), 2) == dialog:
                    self.takeover.origin = (point.x, point.y)
                else:
                    self.takeover.button_or_key(injected=injected, reason="mouse_button")

    def keyboard_event(self, *, injected, key=None, modified=True, shifted=False):
        if key == 0x1B and not injected:
            self.takeover.escape(injected=False)
            return
        with self._inline_lock:
            # Native approval accepts normal keyboard navigation. The exception
            # covers only unmodified dialog keys while that exact modal owns
            # focus; never exempt Escape, emergency chords, or a Guide gesture.
            if (self._guide_rects is None and self.dialog and _foreground() == self.dialog
                    and not modified and (key in {0x09, 0x10, 0xA0, 0xA1}
                        or (not shifted and key in {0x0D, 0x20, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28}))):
                return
            self.takeover.button_or_key(injected=injected and self._guide_rects is None,
                                        reason="input_guard" if injected else "keyboard")

    def window_event(self, kind, hwnd, obj):
        if not hwnd:
            return
        if kind in (0x8005, 0x800C, 0x800E) and getattr(self, "feedback_ready", None) and self.capsule_hwnd and (
                hwnd == self.target_hwnd or hwnd != self.dialog and _root(hwnd, 2) == self.target_hwnd):
            self.feedback_seq += 1
            self.feedback_ready.set()
        if kind == 0x8005:
            # Sidekick revalidates focus identity at dispatch. Other clients
            # retain the original strict event guard.
            if self.capsule_hwnd:
                # Never call UIA on the WinEvent hook thread.
                if hwnd == self.target_hwnd or (hwnd != self.dialog and _root(hwnd, 2) == self.target_hwnd):
                    self.focus_dirty.set()
            elif (not self.started_input or self._inline_target) and not self.dialog:
                if _root(hwnd, 2) == self.target_hwnd:
                    self.changed.set()
            return
        if kind == 3 and hwnd not in (self.target_hwnd, self.dialog):
            if hwnd == self.capsule_hwnd and self._capsule_rect(hwnd):
                return
            self.stale_cause = "foreground_changed"
        elif hwnd == self.target_hwnd and obj == 0 and kind in (0x8001, 0x800B):
            if kind == 0x800B and _window_rect:
                rect = wt.RECT()
                if (_window_rect(hwnd, ct.byref(rect))
                        and (rect.left, rect.top, rect.right, rect.bottom) == self._rect):
                    return
            self.stale_cause = "geometry_changed" if kind == 0x800B else "target_closed"
        else:
            return
        self.changed.set()

    def _sample_initial_pointer(self):
        # Construction can precede actual hook startup, including after a
        # modal window grant. Sample immediately before installing the hooks,
        # on the per-monitor-aware hook thread. No grace period after admission.
        point = wt.POINT()
        if not _cursor(ct.byref(point)):
            return False
        self.takeover.origin = (point.x, point.y)
        return True

    def _run(self) -> None:
        msg = wt.MSG()
        _peek(ct.byref(msg), None, 0, 0, 0)
        self._thread_id = _thread_id()
        previous_dpi = _dpi(wt.HANDLE(-4))  # PER_MONITOR_AWARE_V2
        hooks, windows = [], []

        watches = []

        @_WIN_EVENT
        def changed(hook, kind, hwnd, obj, child, thread, when):
            self.window_event(kind, hwnd, obj)

        @_HOOK
        def mouse(code, message, data):
            if code == 0:
                event = ct.cast(data, ct.POINTER(_MouseHook)).contents
                injected = bool(event.flags & 3)
                self.mouse_event(message, event.point, injected=injected)
                if self.interrupted.is_set():
                    _quit(0)
            return _next(None, code, message, data)

        @_HOOK
        def keyboard(code, message, data):
            if code == 0 and message in {0x0100, 0x0104}:  # Key down and system key down
                event = ct.cast(data, ct.POINTER(_KeyHook)).contents
                modified = bool(event.flags & 0x20) or any(
                    _key_state(key) & 0x8000 for key in (0x11, 0x12, 0x5B, 0x5C)
                )
                self.keyboard_event(injected=bool(event.flags & 0x12), key=event.key, modified=modified,
                                    shifted=bool(_key_state(0x10) & 0x8000))
                if self.interrupted.is_set():
                    _quit(0)
            return _next(None, code, message, data)

        try:
            if not previous_dpi or self._closing.is_set():
                return
            module = _module(None)
            if not self._sample_initial_pointer():
                return
            for kind, callback in ((14, mouse), (13, keyboard)):  # Low-level mouse, then keyboard
                hook = _install(kind, callback, module, 0)
                if not hook:
                    return
                hooks.append(hook)
            if self.target_hwnd:
                for kind in (3, 0x8001, 0x8005, 0x800B, 0x800C, 0x800E):  # Foreground, keyboard focus, window geometry.
                    watch = _watch(kind, kind, None, changed, 0, 0, 2)  # Ignore our own approval dialog.
                    if not watch:
                        if kind in (0x800C, 0x800E):
                            continue
                        return
                    watches.append(watch)
            for geometry in _border(self._rect) if self._overlay else ():
                # TOOLWINDOW | NOACTIVATE | LAYERED | TRANSPARENT; popup, black static rectangle.
                hwnd = _create(0x080800A0, "STATIC", "", 0x80000004, *geometry, None, None, module, None)
                if not hwnd:
                    return
                windows.append(hwnd)
                if not _layer(hwnd, 0, 215, 2) or not _position(hwnd, wt.HWND(-1), *geometry, 0x0050):
                    return
            self._ok = not self._overlay or len(windows) == 4
            self._ready.set()
            while self._ok and not self._closing.is_set() and _get(ct.byref(msg), None, 0, 0) > 0:
                _dispatch(ct.byref(msg))
        finally:
            for watch in watches:
                _unwatch(watch)
            for hook in reversed(hooks):
                _unhook(hook)
            for hwnd in reversed(windows):
                _destroy(hwnd)
            if previous_dpi:
                _dpi(previous_dpi)
            self._finished.set()
            self._ready.set()
