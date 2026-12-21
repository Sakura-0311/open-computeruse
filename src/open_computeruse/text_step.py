"""One foreground action for the local Windows text bar."""

import asyncio
import base64
import ctypes
from ctypes import wintypes
import json
import os
import re
import secrets
import threading
import time

from .agent_planning import LocalPlanners
from .core import ExecutionError, prepare_desktop_screenshot
from .desktop import ActionRejected, focus_identity, window_identity
from .foreground_guard import ForegroundGuard, current_step
from .sidekick_replay import TaskReplayStore, is_valid_task_id
from .windows import WindowsObservationError


def _window_monitor_work_rect(hwnd, fallback_rect):
    """Return physical work area [left, top, right, bottom] for the monitor hosting hwnd."""
    if os.name == "nt" and hwnd:
        class _RECT(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                        ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                        ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]

        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            hmon = user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)
            if hmon:
                info = _MONITORINFO()
                info.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                    return [int(info.rcWork.left), int(info.rcWork.top),
                            int(info.rcWork.right), int(info.rcWork.bottom)]
        except OSError:
            pass
    return list(fallback_rect) if fallback_rect else [0, 0, 1920, 1080]


def normalize_zoom_region(region) -> list[int]:
    """Clamp a normalized [x1, y1, x2, y2] ROI to [0..1000] with minimum span 120."""
    default = [200, 200, 800, 800]
    if not isinstance(region, (list, tuple)) or len(region) != 4:
        return default
    try:
        vals = [max(0, min(1000, int(round(float(v))))) for v in region]
    except (TypeError, ValueError):
        return default
    x1, x2 = min(vals[0], vals[2]), max(vals[0], vals[2])
    y1, y2 = min(vals[1], vals[3]), max(vals[1], vals[3])
    if x2 - x1 < 120:
        cx = (x1 + x2) // 2
        x1 = max(0, min(880, cx - 60))
        x2 = x1 + 120
    if y2 - y1 < 120:
        cy = (y1 + y2) // 2
        y1 = max(0, min(880, cy - 60))
        y2 = y1 + 120
    return [x1, y1, x2, y2]


def map_zoom_point_to_window(point_1000, region_1000) -> list[int]:
    """Map [x, y] in 0..1000 of a zoomed ROI image back to 0..1000 of the full window."""
    rx1, ry1, rx2, ry2 = normalize_zoom_region(region_1000)
    px = max(0, min(1000, int(round(float(point_1000[0])))))
    py = max(0, min(1000, int(round(float(point_1000[1])))))
    wx = int(round(rx1 + (rx2 - rx1) * (px / 1000.0)))
    wy = int(round(ry1 + (ry2 - ry1) * (py / 1000.0)))
    return [max(0, min(1000, wx)), max(0, min(1000, wy))]


def crop_and_zoom_image(image_bytes: bytes, region, scale: float = 2.0, max_edge: int = 1280) -> tuple[bytes, list[int]]:
    """Crop the normalized ROI from a window screenshot and enlarge it with Lanczos resampling."""
    from io import BytesIO
    from PIL import Image

    roi = normalize_zoom_region(region)
    with Image.open(BytesIO(image_bytes)) as img:
        rgb = img.convert("RGB")
        w, h = rgb.size
        left = max(0, min(w - 1, int(round(w * roi[0] / 1000.0))))
        top = max(0, min(h - 1, int(round(h * roi[1] / 1000.0))))
        right = max(left + 1, min(w, int(round(w * roi[2] / 1000.0))))
        bottom = max(top + 1, min(h, int(round(h * roi[3] / 1000.0))))
        cropped = rgb.crop((left, top, right, bottom))
        cw, ch = cropped.size
        factor = max(1.0, min(4.0, float(scale)))
        tw = max(1, int(round(cw * factor)))
        th = max(1, int(round(ch * factor)))
        if max(tw, th) > max_edge:
            ratio = max_edge / float(max(tw, th))
            tw = max(1, int(round(tw * ratio)))
            th = max(1, int(round(th * ratio)))
        resampler = getattr(Image, "Resampling", Image).LANCZOS
        zoomed = cropped.resize((tw, th), resampler)
        buf = BytesIO()
        zoomed.save(buf, format="JPEG", quality=85)
        return buf.getvalue(), roi


def _control_intersects_region(ctrl_rect, win_rect, roi_1000) -> bool:
    if not isinstance(ctrl_rect, (list, tuple)) or len(ctrl_rect) != 4:
        return False
    if not isinstance(win_rect, (list, tuple)) or len(win_rect) != 4:
        return False
    ww = max(1, win_rect[2] - win_rect[0])
    wh = max(1, win_rect[3] - win_rect[1])
    ax1 = win_rect[0] + ww * roi_1000[0] / 1000.0
    ay1 = win_rect[1] + wh * roi_1000[1] / 1000.0
    ax2 = win_rect[0] + ww * roi_1000[2] / 1000.0
    ay2 = win_rect[1] + wh * roi_1000[3] / 1000.0
    return not (ctrl_rect[2] < ax1 or ctrl_rect[0] > ax2 or ctrl_rect[3] < ay1 or ctrl_rect[1] > ay2)


def _control_summary_list(refs, focused):
    items = []
    for ref, el in refs.items():
        entry = {
            "element_ref": ref,
            "name": str(el.get("name") or "")[:128],
            "role": el.get("control_type"),
            "focused": focus_identity(el) == focused,
        }
        rect = el.get("rect")
        if isinstance(rect, (list, tuple)) and len(rect) == 4:
            entry["rect"] = [int(v) for v in rect]
        items.append(entry)
    return items


def build_step_evidence(before_title, after_title, before_refs, after_refs, image_changed, focus_changed):
    """Build structured post-observation evidence so callers never guess or blindly retry."""
    before_names = {str(el.get("name") or "").strip() for el in before_refs.values() if el.get("name")}
    after_names = {str(el.get("name") or "").strip() for el in after_refs.values() if el.get("name")}
    added = sorted(after_names - before_names)[:8]
    removed = sorted(before_names - after_names)[:8]
    title_changed = before_title != after_title
    uncertain = not (image_changed or title_changed or focus_changed or added or removed)
    parts = []
    if image_changed:
        parts.append("画面已变化")
    if title_changed:
        parts.append(f"标题变为「{after_title[:40]}」")
    if focus_changed:
        parts.append("焦点已切换")
    if added:
        parts.append("新增控件：" + "、".join(added[:3]))
    if removed:
        parts.append("移除控件：" + "、".join(removed[:3]))
    summary = "；".join(parts) if parts else "未检测到明显变化，标为待确认"
    return {
        "changed": bool(image_changed),
        "title_before": before_title,
        "title_after": after_title,
        "title_changed": bool(title_changed),
        "focus_changed": bool(focus_changed),
        "controls_added": added,
        "controls_removed": removed,
        "uncertain": bool(uncertain),
        "summary": summary,
    }


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate fields")
    return result


def parse_candidate(raw, refs, allow_pixels):
    if not isinstance(raw, str) or len(raw) > 1024:
        raise ValueError("Expected one action")
    item = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(item, dict):
        raise ValueError("Expected one action")
    if set(item) == {"element_ref"} and isinstance(item["element_ref"], str) and item["element_ref"] in refs:
        return "element", item["element_ref"]
    if set(item) == {"type"} and isinstance(item["type"], str):
        value = item["type"]
        if 1 <= len(value) <= 400 and "\x00" not in value:
            return "type", value
    if set(item) == {"key"} and isinstance(item["key"], str):
        chord = item["key"].strip()
        if 1 <= len(chord) <= 40 and chord.isprintable():
            return "key", chord
    if set(item) == {"scroll"} and type(item["scroll"]) is int and -20 <= item["scroll"] <= 20 and item["scroll"] != 0:
        return "scroll", item["scroll"]
    if allow_pixels:
        for kind, size in (("click", 2), ("drag", 4)):
            if set(item) != {kind} or not isinstance(item[kind], list):
                continue
            coords = item[kind]
            if len(coords) == size and all(type(n) is int and 0 <= n <= 1000 for n in coords):
                return kind, coords
    raise ValueError("Use one visible reference or one point on this frame")


def _elapsed(start):
    return round((time.monotonic() - start) * 1000)


class Step:
    def __init__(self, controls, pixels, takeover_pause=True, confirm_mode="dialog",
                 replay_task_id=None, replay_step_index=0):
        self.controls = controls
        self.desktop = controls.desktop
        self.owner = "bar:" + secrets.token_hex(16)
        self.pixels = pixels
        self.takeover_pause = bool(takeover_pause)
        # Never allow turning confirmation off completely; unknown values fall back to native dialog.
        self.confirm_mode = confirm_mode if confirm_mode in {"dialog", "subtitle_bar"} else "dialog"
        self.replay_task_id = replay_task_id if is_valid_task_id(replay_task_id) else None
        self.replay_step_index = max(0, int(replay_step_index or 0))
        self._replay_store = TaskReplayStore() if self.replay_task_id else None
        self.phase = "observing"
        self.reason = None
        self.monitor = None
        self.locked = False
        self.dispatched = False
        self.busy = True
        self.heartbeat = time.monotonic()
        self.deadline = self.heartbeat + 45
        self.ms = {}
        self.gate = threading.RLock()
        self.finished = asyncio.Event()
        self.receipt = {}
        self.planner = self.candidate = self.view = self.response = None
        self.collected = False
        self.planner_id = "local"
        self.observation_grant = None
        self.approval_info = None
        self.before_title = ""
        self._inline_lock = threading.Lock()
        self._inline_event = threading.Event()
        self._inline_approval_id = None
        self._inline_reusable = False
        self._inline_decision = None

    def dialog(self, hwnd, info=None):
        if self.monitor:
            self.monitor.dialog = hwnd
        self.approval_info = info if hwnd and isinstance(info, dict) else None
        self.phase = "waiting" if hwnd else ("executing" if self.locked else "observing")

    def request_inline_approval(self, prompt_info, deadline, cancelled, reusable):
        approval_id = secrets.token_hex(12)
        with self._inline_lock:
            self._inline_event.clear()
            self._inline_approval_id = approval_id
            self._inline_reusable = bool(reusable)
            self._inline_decision = None
            info = dict(prompt_info) if isinstance(prompt_info, dict) else {}
            info.update({
                "approval_id": approval_id,
                "reusable": bool(reusable),
                "mode": "subtitle_bar",
                "deadline": round(deadline, 3),
            })
            self.approval_info = info
            self.phase = "waiting"
        try:
            while time.monotonic() < deadline:
                if cancelled is not None and cancelled():
                    return "deny"
                if self.interrupted():
                    return "deny"
                if self._inline_event.wait(0.1):
                    with self._inline_lock:
                        return self._inline_decision or "deny"
            return "deny"
        finally:
            with self._inline_lock:
                self._inline_approval_id = None
                self._inline_reusable = False
                self._inline_decision = None
                self.approval_info = None
                if not self.reason:
                    self.phase = "executing" if self.locked else "observing"

    def submit_inline_decision(self, approval_id, decision):
        if not isinstance(approval_id, str) or not isinstance(decision, str):
            return False
        with self._inline_lock:
            if not self._inline_approval_id or approval_id != self._inline_approval_id:
                return False
            if self._inline_decision is not None:
                return False
            allowed = {"once", "session", "7d", "30d", "forever", "deny"} if self._inline_reusable else {"once", "deny"}
            if decision not in allowed:
                return False
            self._inline_decision = decision
            self._inline_event.set()
            return True

    def cancel(self, reason):
        with self.gate:
            if not self.reason or reason == "stopped":
                self.reason = reason
        self._inline_event.set()

    def interrupted(self):
        now = time.monotonic()
        if self.controls.stopped.is_set() or self.controls.paused.is_set() or self.controls.cancelled.is_set():
            self.cancel("stopped")
        elif now - self.heartbeat > 4:
            self.cancel("disconnected")
        elif self.takeover_pause and self.monitor and self.monitor.interrupted.is_set():
            self.cancel("paused")
        elif now >= self.deadline or (self.monitor and (not self.monitor.healthy or self.monitor.changed.is_set())):
            self.cancel("stale")
        return self.reason is not None

    def check(self):
        if self.interrupted():
            raise ActionRejected("The task stopped or its observation expired.", code="operation_cancelled",
                                 outcome_unknown=self.dispatched)

    def check_lock(self):
        locks = self.controls.hub.lock_status(resource="foreground_input")["locks"]
        if len(locks) != 1 or locks[0]["holder_agent_id"] != self.owner:
            raise ActionRejected("The foreground lock expired or was released.", code="LOCK_HELD")

    def focus(self):
        focus = self.desktop.observer.focused_element(self.window["hwnd"]) or {}
        if focus.get("password"):
            raise ActionRejected("Password fields cannot be targeted.", code="sensitive_window")
        return focus_identity(focus)

    def validate(self):
        self.check()
        self.desktop._same_target(self.lease, self.window)
        if self.observation_grant and not self.desktop.scopes.valid(self.observation_grant):
            raise ActionRejected("The saved approval was revoked.", code="approval_unavailable")
        if not self.dispatched and self.focus() != self.focused:
            self.cancel("stale")
        self.check()

    def position(self, x, y, move):
        self.validate()
        def position():
            self.monitor.takeover.origin = (x, y)
            return move(x, y)
        return self._deliver(position)

    def _deliver(self, deliver):
        def checked():
            with self.gate:
                self.check()
                return deliver()
        try:
            return self.controls.hub.deliver_foreground(self.owner, self.owner, checked)
        except PermissionError as error:
            raise ActionRejected("The foreground lease ended.", code="LOCK_HELD") from error

    def commit(self, deliver):
        self.validate()
        def send():
            self.monitor.started_input = True
            self.dispatched = True
            return deliver()
        return self._deliver(send)

    def observe(self, hwnd):
        start = time.monotonic()
        active = self.desktop.observer.foreground_window()
        if not active or active["hwnd"] != hwnd:
            raise ActionRejected("Select the target again.", code="foreground_changed")
        selected = self.desktop.select()
        self.lease = selected["lease"]
        self.window = self.desktop.current(self.lease)
        if window_identity(active) != window_identity(self.window):
            raise ActionRejected("Select the target again.", code="foreground_changed")
        self.monitor = ForegroundGuard(tuple(self.window["rect"]), overlay=False, target_hwnd=hwnd).__enter__()
        self.focused = self.focus()
        image, meta = self.desktop.observe_window(self.lease, max_nodes=48, max_depth=6)
        self.validate()
        self.snapshot = meta["observation"]
        saved = self.desktop._grant(self.lease).observation
        self.deadline = saved["time"] + 20
        self.before = image
        self.before_title = str(self.window.get("title") or "")
        self.rect = meta["rect"]
        self.refs = saved.get("element_refs", {})
        view = {
            "title": self.before_title,
            "process": str(self.window.get("process") or ""),
            "rect": [int(v) for v in self.rect],
            "dpi": int(self.window.get("dpi") or 96),
            "monitor_rect": _window_monitor_work_rect(hwnd, self.rect),
            "controls": _control_summary_list(self.refs, self.focused),
        }
        if self.pixels:
            jpeg, _ = prepare_desktop_screenshot(image, meta, "jpeg", 78, 960)
            view["jpeg"] = base64.b64encode(jpeg).decode("ascii")
        self.check()
        self.ms["observe"] = _elapsed(start)
        self.phase = "planning"
        self.plan_start = time.monotonic()
        self.view = view
        return {"state": self.phase, "snapshot": self.snapshot, "view": view}

    def zoom_observe(self, region):
        """Re-observe the same authorized window with deeper UIA scan and a 2x zoomed ROI image."""
        start = time.monotonic()
        self.validate()
        roi = normalize_zoom_region(region)
        image, meta = self.desktop.observe_window(self.lease, max_nodes=80, max_depth=8)
        self.validate()
        self.snapshot = meta["observation"]
        saved = self.desktop._grant(self.lease).observation
        self.deadline = saved["time"] + 20
        self.before = image
        self.before_title = str(self.window.get("title") or "")
        self.rect = meta["rect"]
        self.refs = saved.get("element_refs", {})
        all_controls = _control_summary_list(self.refs, self.focused)
        roi_controls = [c for c in all_controls if _control_intersects_region(c.get("rect"), self.rect, roi)]
        view = {
            "title": self.before_title,
            "process": str(self.window.get("process") or ""),
            "rect": [int(v) for v in self.rect],
            "dpi": int(self.window.get("dpi") or 96),
            "monitor_rect": _window_monitor_work_rect(self.window["hwnd"], self.rect),
            "controls": all_controls,
            "zoom_controls": roi_controls,
            "zoom_region": roi,
        }
        if self.pixels:
            zoom_jpeg, roi = crop_and_zoom_image(image, roi, scale=2.0, max_edge=1280)
            view["zoom_jpeg"] = base64.b64encode(zoom_jpeg).decode("ascii")
        self.check()
        self.ms["zoom_observe"] = _elapsed(start)
        self.phase = "planning"
        self.plan_start = time.monotonic()
        self.view = view
        resp = {"state": "planning", "snapshot": self.snapshot, "view": view, "zoom_region": roi}
        if self._replay_store and self.replay_step_index > 0:
            try:
                zoom_bytes, _ = crop_and_zoom_image(image, roi, scale=2.0, max_edge=1280)
                resp["replay_zoom_screenshot"] = self._replay_store.save_screenshot_file(
                    self.replay_task_id, self.replay_step_index, zoom_bytes, suffix="zoom"
                )
            except Exception:
                pass
        return resp

    def act(self, candidate):
        self.ms["plan"] = _elapsed(self.plan_start)
        self.phase = "executing"
        start = time.monotonic()
        try:
            kind, target = parse_candidate(candidate, self.refs, self.pixels)
        except ValueError as exc:
            try:
                parsed = json.loads(candidate) if isinstance(candidate, str) else {}
            except Exception:
                parsed = {}
            if isinstance(parsed, dict) and set(parsed) == {"element_ref"}:
                self.phase = "planning"
                return {"state": "locate_failed", "reason": "element_ref_missing", "message": str(exc)}
            raise
        self.validate()
        if kind == "element":
            try:
                self.desktop.click_element(self.lease, None, None, observation=self.snapshot, element_ref=target)
            except (ActionRejected, WindowsObservationError) as exc:
                if getattr(exc, "code", "") in {"control_not_found", "element_not_found", "not_found"}:
                    self.phase = "planning"
                    return {"state": "locate_failed", "reason": exc.code}
                raise
        elif kind == "type":
            self.desktop.type_text(self.lease, target)
        elif kind == "key":
            self.desktop.press(self.lease, target)
        elif kind == "scroll":
            self.desktop.scroll(self.lease, target)
        else:
            point = self.desktop._normalized_point(self.rect, *target[:2])
            if kind == "click":
                self.desktop.click(self.lease, self.snapshot, *point)
            else:
                end = self.desktop._normalized_point(self.rect, *target[2:])
                # Interpolate one straight drag. The input driver checks Stop between chunks.
                count = max(1, min(511, max(abs(a - b) for a, b in zip(point, end))))
                path = [tuple(round(a + (b - a) * i / count) for a, b in zip(point, end))
                        for i in range(count + 1)]
                self.desktop.drag(self.lease, self.snapshot, path)
        self.ms["execute"] = _elapsed(start)
        self.phase = "feedback"
        start = time.monotonic()
        self.monitor.interrupted.wait(0.12)
        self.check()
        image, meta = self.desktop.observe_window(self.lease, max_nodes=48, max_depth=6)
        after_grant = self.desktop._grant(self.lease).observation
        after_refs = after_grant.get("element_refs", {}) if after_grant else {}
        after_window = self.desktop.current(self.lease)
        after_title = str(after_window.get("title") or "")
        after_focus = focus_identity(self.desktop.observer.focused_element(after_window["hwnd"]) or {})
        evidence = build_step_evidence(
            self.before_title,
            after_title,
            self.refs,
            after_refs,
            image != self.before,
            after_focus != self.focused,
        )
        after_view = {
            "title": after_title,
            "process": str(after_window.get("process") or ""),
            "rect": [int(v) for v in meta["rect"]],
            "dpi": int(after_window.get("dpi") or 96),
            "monitor_rect": _window_monitor_work_rect(after_window["hwnd"], meta["rect"]),
            "controls": _control_summary_list(after_refs, after_focus),
        }
        self.ms["feedback"] = _elapsed(start)
        resp = {
            "state": "observed",
            "changed": evidence["changed"],
            "uncertain": evidence["uncertain"],
            "evidence": evidence,
            "after_view": after_view,
            "fresh": meta["observation"] != self.snapshot,
            "ms": self.ms,
        }
        if self._replay_store and self.replay_step_index > 0:
            try:
                shot_name = self._replay_store.save_screenshot_file(
                    self.replay_task_id, self.replay_step_index, image
                )
                resp["replay_screenshot"] = shot_name
            except Exception:
                pass
        return resp

    def run(self, function, arg):
        token = current_step.set(self)
        try:
            self.check()
            return function(arg)
        except (ActionRejected, WindowsObservationError) as error:
            if error.code in {"foreground_changed", "window_changed", "control_changed", "stale_observation"}:
                self.cancel("stale")
            elif error.code == "user_takeover":
                self.cancel("paused")
            elif error.code == "LOCK_HELD":
                self.cancel("busy")
            raise
        finally:
            current_step.reset(token)

    def close(self):
        if self.monitor:
            self.monitor.close()
        try:
            self.desktop.authorizations.close_transport(self.owner)
            self.controls.hub.release_implicit_locks(self.owner)
        finally:
            self.finished.set()


class TextSteps:
    """Only the authenticated loopback console can reach this handler."""

    def __init__(self, controls):
        self.controls = controls
        self.active = {}
        self.recent = {}
        self.planners = LocalPlanners()

    def finish(self, task, step):
        if self.active.pop(task, None) is step:
            if step.planner:
                step.planner.complete(step)
            step.close()
            self.recent[task] = step.reason or "finished"
            if len(self.recent) > 128:
                self.recent.pop(next(iter(self.recent)))

    async def refresh(self, step):
        # Recheck only the originally authorized window. Never plan or inject from this frame.
        def check():
            step.desktop.current(step.lease)
            step.desktop.observe_window(step.lease, max_nodes=48, max_depth=6)
        if hasattr(step, "lease") and step.reason not in {"paused", "stopped", "disconnected"}:
            try:
                await self.controls.run("text_bar_recheck", "L0", check, transport=step.owner,
                                        session_key=step.owner, agent_id=step.owner)
                step.receipt["rechecked"] = True
            except ExecutionError:
                step.receipt["rechecked"] = False

    async def watch(self, task, step):
        while self.active.get(task) is step:
            await asyncio.sleep(0.2)
            if step.interrupted() and not step.busy:
                step.busy = True
                try:
                    if step.reason == "stale":
                        await self.refresh(step)
                finally:
                    self.finish(task, step)

    async def handle(self, body):
        task, op = body.get("task"), body.get("op")
        if not isinstance(op, str):
            return {"state": "invalid"}
        if op in {"connect", "inbox", "decline", "request", "collect", "propose", "receipt"}:
            return self.planners.handle(op, body)
        if op == "peek":
            return await self._peek(body)
        if not isinstance(task, str) or not re.fullmatch("[a-f0-9]{32}", task):
            return {"state": "invalid"}
        step = self.active.get(task)
        if op == "observe":
            if task in self.recent or step or len(self.active) >= 4:
                return {"state": "busy"}
            if type(body.get("hwnd")) is not int or type(body.get("pixels")) is not bool:
                return {"state": "invalid"}
            takeover_pause = body.get("takeover_pause", True)
            if type(takeover_pause) is not bool:
                takeover_pause = True
            confirm_mode = body.get("confirm_mode", "dialog")
            if confirm_mode not in {"dialog", "subtitle_bar"}:
                confirm_mode = "dialog"
            replay_task_id = body.get("replay_task_id") if isinstance(body.get("replay_task_id"), str) else None
            replay_step_index = body.get("replay_step_index", 0)
            if type(replay_step_index) is not int or replay_step_index < 0:
                replay_step_index = 0
            step = Step(
                self.controls,
                body["pixels"],
                takeover_pause=takeover_pause,
                confirm_mode=confirm_mode,
                replay_task_id=replay_task_id,
                replay_step_index=replay_step_index,
            )
            generation = body.get("planner_id")
            if generation:
                if not isinstance(generation, str) or not re.fullmatch("[a-f0-9]{32}", generation):
                    return {"state": "invalid"}
                step.planner_id = generation
            if "code" in body:
                connection = self.planners.lookup(body["code"])
                if not connection or not connection.bind(step, body.get("instruction")):
                    return {"state": "unpaired"}
            self.active[task] = step
            step.watcher = asyncio.create_task(self.watch(task, step))
            function, arg = step.observe, body["hwnd"]
        elif not step:
            if op in {"pause", "stop"}:
                self.recent[task] = "stopped"
                if len(self.recent) > 128:
                    self.recent.pop(next(iter(self.recent)))
            return {"state": self.recent.get(task, "expired")}
        elif op in {"pause", "stop"}:
            step.cancel("paused" if op == "pause" else "stopped")
            if not step.busy:
                self.finish(task, step)
            await step.finished.wait()
            return {"state": step.reason, "unknown": step.dispatched}
        elif op == "status":
            step.interrupted()
            step.heartbeat = time.monotonic()
            response = {"state": step.reason or step.phase}
            if not step.reason and step.planner and step.candidate is not None:
                response["candidate"] = step.candidate
            if not step.reason and step.phase == "waiting" and step.approval_info:
                response["approval_prompt"] = step.approval_info
            return response
        elif op == "confirm_decision":
            accepted = step.submit_inline_decision(body.get("approval_id"), body.get("decision"))
            return {"state": "accepted" if accepted else "stale"}
        elif op == "zoom_observe" and not step.busy and step.phase == "planning":
            step.busy = True
            function, arg = step.zoom_observe, body.get("region")
        elif op == "execute" and not step.busy and step.phase == "planning":
            if (body.get("snapshot") != step.snapshot or
                    (step.planner and (step.candidate is None or step.candidate != body.get("candidate")))):
                step.cancel("stale")
                self.finish(task, step)
                return {"state": "stale"}
            step.busy = True
            function, arg = step.act, body.get("candidate")
        else:
            if step.reason and step.busy:
                await step.finished.wait()
            return {"state": step.reason or "rejected", **step.receipt}

        keep = False
        try:
            result = await self.controls.run("text_bar_" + op, "L2", step.run, function, arg,
                                             transport=step.owner, session_key=step.owner, agent_id=step.owner)
            if not step.interrupted():
                keep = op in {"observe", "zoom_observe"} or (op == "execute" and isinstance(result, dict) and result.get("state") == "locate_failed")
                if not keep:
                    step.response = result
                return result
        except ExecutionError:
            step.interrupted()
            if step.reason == "stale" or step.dispatched:
                await self.refresh(step)
        except asyncio.CancelledError:
            step.cancel("stopped")
            # Controls.run shields its Windows worker. Wait for release events before acknowledging Stop.
            if self.controls.active is not None:
                await asyncio.gather(asyncio.shield(self.controls.active), return_exceptions=True)
            raise
        finally:
            step.busy = False
            if not keep:
                self.finish(task, step)
        return {"state": step.reason or ("unknown" if step.dispatched else "rejected"),
                "unknown": step.dispatched, "ms": step.ms, **step.receipt}

    async def _peek(self, body):
        """Read-only window snapshot for pure Q&A and mid-task Q&A without taking the input lock."""
        want_pixels = bool(body.get("pixels", False))
        hwnd = body.get("hwnd")
        if hwnd is not None and type(hwnd) is not int:
            return {"state": "invalid"}
        owner = "peek:" + secrets.token_hex(12)

        def read_once():
            desktop = self.controls.desktop
            target = None
            if hwnd is not None:
                target = next((w for w in desktop.observer.list_windows() if w.get("hwnd") == hwnd), None)
            if target is None:
                target = desktop.observer.foreground_window()
            if not target:
                return {"state": "unavailable"}
            if target.get("password"):
                return {"state": "sensitive"}
            try:
                tree = desktop.observer.inspect_ui(target["hwnd"], max_nodes=40, max_depth=5)
                elements = tree.get("elements") or []
            except Exception:
                elements = []
            controls = []
            for idx, el in enumerate(elements[:40]):
                if el.get("password"):
                    continue
                item = {
                    "element_ref": f"p{idx}",
                    "name": str(el.get("name") or "")[:128],
                    "role": el.get("control_type"),
                }
                if isinstance(el.get("rect"), (list, tuple)) and len(el["rect"]) == 4:
                    item["rect"] = [int(v) for v in el["rect"]]
                controls.append(item)
            rect = list(target.get("rect") or [0, 0, 0, 0])
            view = {
                "title": str(target.get("title") or ""),
                "process": str(target.get("process") or ""),
                "rect": [int(v) for v in rect],
                "dpi": int(target.get("dpi") or 96),
                "monitor_rect": _window_monitor_work_rect(target["hwnd"], rect),
                "controls": controls,
            }
            if want_pixels:
                try:
                    image, meta = desktop.observer.screenshot_background(target["hwnd"])
                    jpeg, _ = prepare_desktop_screenshot(image, meta, "jpeg", 75, 960)
                    view["jpeg"] = base64.b64encode(jpeg).decode("ascii")
                except Exception:
                    pass
            return {"state": "peeked", "view": view}

        try:
            return await asyncio.to_thread(read_once)
        except Exception:
            return {"state": "unavailable"}

