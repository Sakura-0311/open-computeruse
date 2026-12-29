"""One foreground action for the local Windows text bar."""

import asyncio
from .target_identity import PinnedTarget
import base64
import ctypes
from ctypes import wintypes
import json
import logging
import os
import re
import secrets
import threading
import time

from .agent_planning import LocalPlanners
from .core import ExecutionError, prepare_desktop_screenshot
from .desktop import ROUTINE_KEYS, ActionRejected, control_approval_scope, focus_identity, window_identity
from .foreground_guard import ForegroundGuard, current_step
from .phase_timing import current_timing
from .semantic_policy import trusted_label_context
from .sidekick_replay import TaskReplayStore, is_valid_task_id
from .subtitle_filter import sanitize_subtitle
from .target_identity import parse_pinned_observe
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


def visible_labels(state):
    elements = state["elements"]
    if any(e.get("password") or e.get("is_pwd") for e in elements):
        return []
    if state.get("truncated", True) or any(e.get("control_type") in {"Document", "Edit"} for e in elements):
        return None
    labels = []
    for e in elements:
        name = str(e.get("name") or "").strip()[:200]
        if (name and name not in labels and not e.get("offscreen")
                and e.get("control_type") in {"Text", "Label", "ListItem", "Hyperlink"}):
            labels.append(name)
            if len(labels) >= 120 or sum(len(s)+1 for s in labels) >= 6000:
                break
    return labels


def build_step_evidence(before_title, after_title, before_refs, after_refs, image_changed, focus_changed):
    """Build structured post-observation evidence so callers never guess or blindly retry."""
    def names(refs):
        return {str(el["name"]).strip() for el in refs.values()
                if el.get("name") and not el.get("password") and not el.get("offscreen")}

    before_names = names(before_refs)
    after_names = names(after_refs)
    added = sorted(after_names - before_names)[:8]
    removed = sorted(before_names - after_names)[:8]
    title_changed = before_title != after_title

    def signature(refs):
        return [(e.get("control_type"), e.get("name"), e.get("value"), e.get("text"), e.get("enabled"))
                for e in refs.values() if not e.get("password") and not e.get("is_pwd") and not e.get("offscreen")]

    semantic_change = image_changed is None and signature(before_refs) != signature(after_refs)
    uncertain = not (image_changed or title_changed or focus_changed or added or removed or semantic_change)
    parts = []
    if image_changed:
        parts.append("画面已变化")
    if semantic_change:
        parts.append("控件内容已变化")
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
        "changed": not uncertain if image_changed is None else bool(image_changed),
        "title_before": before_title,
        "title_after": after_title,
        "title_changed": bool(title_changed),
        "focus_changed": bool(focus_changed),
        "controls_added": added,
        "controls_removed": removed,
        "uncertain": bool(uncertain),
        "summary": summary,
    }


def semantic_observation_complete(meta, saved, max_nodes=48):
    """A partial UIA tree or missing refs cannot prove a control disappeared."""
    if not isinstance(meta, dict) or not isinstance(saved, dict):
        return False
    state = meta.get("accessibility")
    refs = saved.get("element_refs")
    snapshot = meta.get("observation")
    if (not isinstance(snapshot, str) or not snapshot or saved.get("id") != snapshot
            or not isinstance(state, dict) or state.get("truncated") is not False
            or not isinstance(state.get("elements"), list) or not isinstance(refs, dict)
            or max_nodes not in (48, 80) or len(state["elements"]) >= max_nodes
            or len(refs) >= 48):
        return False
    # The accessibility metadata and the saved observation must describe the
    # same ref set, including a genuinely empty set rather than a missing one.
    annotated = {}
    runtime_ids = set()
    for element in state["elements"]:
        if not isinstance(element, dict):
            return False
        enabled, offscreen, password = (element.get(key) for key in ("enabled", "offscreen", "password"))
        if any(type(flag) is not bool for flag in (enabled, offscreen, password)):
            return False
        eligible = enabled and not offscreen and not password
        if eligible:
            # observe_window does not assign a ref when UIA's GetRuntimeId
            # returns null. The unchanged visible control must not look removed.
            runtime_id = element.get("runtime_id")
            ref = element.get("element_ref")
            if (not isinstance(runtime_id, list) or not 1 <= len(runtime_id) <= 32
                    or any(type(part) is not int or not -(1 << 31) <= part < (1 << 31) for part in runtime_id)
                    or not isinstance(ref, str) or not ref or ref in annotated
                    or tuple(runtime_id) in runtime_ids):
                return False
            runtime_ids.add(tuple(runtime_id))
            annotated[ref] = element
        elif "element_ref" in element:
            return False
    return annotated.keys() == refs.keys() and all(
        isinstance(value, dict) and value.get("runtime_id") == annotated[key].get("runtime_id")
        for key, value in refs.items()
    )


def semantic_feedback_verified(receipt):
    """Delivery alone is not evidence of effect. Fail closed on incomplete feedback."""
    if (not isinstance(receipt, dict) or receipt.get("state") != "observed"
            or receipt.get("delivered") is not True or receipt.get("unknown") is not False
            or receipt.get("fresh") is not True or receipt.get("uncertain") is not False
            or receipt.get("accessibility_complete") is not True
            or type(receipt.get("changed")) is not bool
            or not isinstance(receipt.get("after_view"), dict)):
        return False
    evidence = receipt.get("evidence")
    if (not isinstance(evidence, dict) or evidence.get("uncertain") is not False
            or evidence.get("changed") is not receipt["changed"]
            or type(evidence.get("title_changed")) is not bool
            or type(evidence.get("focus_changed")) is not bool
            or type(evidence.get("controls_added")) is not list
            or type(evidence.get("controls_removed")) is not list
            or not all(isinstance(item, str) for item in evidence["controls_added"] + evidence["controls_removed"])
            or not all(isinstance(evidence.get(key), str) for key in ("summary", "title_before", "title_after"))):
        return False
    # Pixel changes alone can be a clock, animation, or unrelated repaint.
    # Require a fresh observable UIA/title/focus structural difference.
    return bool(evidence["title_changed"] or evidence["focus_changed"]
                or evidence["controls_added"] or evidence["controls_removed"])


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate fields")
    return result


def parse_candidate(raw, refs, allow_pixels):
    if not isinstance(raw, str) or len(raw) > 1024:
        raise ValueError("Expected one action")
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw):
        raise ValueError("Invalid Unicode")
    item = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(item, dict):
        raise ValueError("Expected one action")
    # json.loads combines valid escaped pairs but retains isolated surrogates.
    if any(0xD800 <= ord(ch) <= 0xDFFF
           for value in (*item.keys(), *item.values()) if isinstance(value, str)
           for ch in value):
        raise ValueError("Invalid Unicode")
    if set(item) == {"element_ref"} and isinstance(item["element_ref"], str) and item["element_ref"] in refs:
        return "element", item["element_ref"]
    if set(item) == {"invoke_element_ref"} and isinstance(item["invoke_element_ref"], str) and item["invoke_element_ref"] in refs:
        return "invoke", item["invoke_element_ref"]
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


def _phase_totals():
    timing = current_timing.get()
    return dict(timing.durations_ns) if timing is not None else {}


def _phase_delta(ms, prefix, before):
    # Numeric-only counters. Never include window names, candidate or prompt data.
    after = _phase_totals()
    for key in ("policy_ms", "uia_ms", "capture_ms", "ocr_ms", "action_ms"):
        if key in after:
            elapsed = max(0, after[key] - before.get(key, 0))
            name = f"{prefix}_{key}"
            ms[name] = round(ms.get(name, 0) + elapsed / 1_000_000, 3)


def desktop_control_current(revision, session):
    from .oauth import default_user_data_dir
    if not direct_control_current(revision):
        return False
    try:
        raw = (default_user_data_dir() / "sidekick-settings.json").read_text("utf-8-sig")
        policy = json.loads(raw, object_pairs_hook=_unique)
        return (policy.get("DirectRevision") == revision and policy.get("Enabled") is True
                and policy.get("DirectControl") is True and (policy.get("DesktopDuration") == "always" or
                (policy.get("DesktopDuration") == "session" and isinstance(session, str)
                 and re.fullmatch("[a-f0-9]{32}", session) is not None and policy.get("DesktopSession") == session)))
    except (OSError, ValueError, TypeError, RecursionError, AttributeError):
        return False


def direct_control_current(revision):
    """An opt-in permits skipping Guide only. Scope receipts stay independent."""
    if not isinstance(revision, str) or not re.fullmatch("[a-f0-9]{32}", revision):
        return False
    from .oauth import default_user_data_dir
    try:
        with (default_user_data_dir() / "sidekick-settings.json").open("rb") as source:
            raw = source.read(32769)
        if len(raw) > 32768:
            return False
        settings = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
        return (isinstance(settings, dict) and settings.get("Enabled") is True
                and settings.get("DirectControl") is True and settings.get("DirectRevision") == revision)
    except (OSError, ValueError, TypeError, RecursionError):
        return False


class Step:
    def __init__(self, controls, pixels, takeover_pause=True, confirm_mode="dialog",
                 replay_task_id=None, replay_step_index=0, capsule_hwnd=None, guide_required=False, target_identity=None):
        self.controls = controls
        self.desktop = controls.desktop
        self.owner = "bar:" + secrets.token_hex(16)
        self.pixels = pixels
        self.image_revision = None
        self.takeover_pause = bool(takeover_pause)
        # Never allow turning confirmation off completely; unknown values fall back to native dialog.
        self.confirm_mode = confirm_mode if confirm_mode in {"dialog", "subtitle_bar"} else "dialog"
        self.replay_task_id = replay_task_id if is_valid_task_id(replay_task_id) else None
        self.replay_step_index = max(0, int(replay_step_index or 0))
        self._replay_store = TaskReplayStore() if self.replay_task_id else None
        self._replay_attempt_id = secrets.token_hex(8) if self._replay_store else None
        self.phase = "observing"
        self.reason = None
        self.monitor = None
        self.capsule_hwnd = capsule_hwnd
        self.target_identity = target_identity
        self.direct_revision = None
        self._next_preference_check = 0.0
        self.guide_required = guide_required is True
        self._guide_pending = None
        self._guide_confirmed = None
        self.locked = False
        self.dispatched = False
        self.in_batch = False
        self.batch_count = 0
        self.batch_committing = False
        self.busy = True
        self.heartbeat = time.monotonic()
        self.deadline = self.heartbeat + 45
        self.ms = {}
        self.checkpoint = None
        self._guide_started_at = None
        self._approval_started_at = None
        self._stage = None
        self._stage_started = None
        self._stage_phases = {}
        self._stage_approval_base = 0
        self._unknown_without_approval = set()
        self.gate = threading.RLock()
        self.finished = asyncio.Event()
        # Each attempt wakes waiting stop callers, including failed cleanup.
        # finished is set only after all retirement stages succeed.
        self.retirement_attempted = asyncio.Event()
        self.retiring = False
        self._cleanup_done = set()
        self.receipt = {}
        self.planner = self.candidate = self.view = self.response = None
        self.collected = False
        self.planner_id = "local"
        self.observation_grant = None
        self.approval_info = None
        self.before_title = ""
        self._semantic_sample = (48, 6)
        self._semantic_before_complete = False
        self._inline_lock = threading.Lock()
        self._inline_event = threading.Event()
        self._inline_approval_id = None
        self._inline_reusable = False
        self._inline_decision = None

    def _add_wait_ms(self, key, started):
        if started is not None:
            self.ms[key] = self.ms.get(key, 0) + max(0, _elapsed(started))

    def _start_stage(self, name):
        self._stage = name
        self._stage_started = time.monotonic()
        self._stage_phases = _phase_totals()
        self._stage_approval_base = self.ms.get("approval_wait_ms", 0)

    def _finish_stage(self):
        name = self._stage
        if name is None or self._stage_started is None:
            return
        wall_elapsed = max(0, _elapsed(self._stage_started))
        key = f"{name}_approval_wait_ms"
        known_wait = max(0, self.ms.get("approval_wait_ms", 0) - self._stage_approval_base)
        self.ms[name] = self.ms.get(name, 0) + wall_elapsed
        # Do not infer a net duration when an authorization dialog has not closed.
        # Overall wall time and the known completed waits remain useful.
        net = f"{name}_without_approval_ms"
        if self._approval_started_at is not None:
            self._unknown_without_approval.add(name)
            self.ms.pop(key, None)
            self.ms.pop(net, None)
        elif name not in self._unknown_without_approval:
            self.ms[key] = self.ms.get(key, 0) + known_wait
            self.ms[net] = self.ms.get(net, 0) + max(0, wall_elapsed - known_wait)
        _phase_delta(self.ms, name, self._stage_phases)
        self._stage = self._stage_started = None

    def _end_plan_gap(self):
        started = getattr(self, "plan_start", None)
        if started is not None:
            self._add_wait_ms("plan", started)
            self.plan_start = None

    def dialog(self, hwnd, info=None):
        if hwnd and self._approval_started_at is None:
            self._approval_started_at = time.monotonic()
        elif not hwnd and self._approval_started_at is not None:
            self._add_wait_ms("approval_wait_ms", self._approval_started_at)
            self._approval_started_at = None
        if self.monitor:
            self.monitor.dialog = hwnd
        self.approval_info = info if hwnd and isinstance(info, dict) else None
        self.phase = "waiting" if hwnd else ("executing" if self.locked else "observing")

    def request_inline_approval(self, prompt_info, deadline, cancelled, reusable):
        if not isinstance(prompt_info, dict) or prompt_info.get("risk") not in {"L1", "L2"} or reusable:
            return "deny"
        monitor = self.monitor
        if not monitor or not monitor.begin_inline(self.capsule_hwnd):
            return "deny"
        timing_start = time.monotonic()
        try:
            approval_id = secrets.token_hex(12)
            with self._inline_lock:
                self._inline_event.clear()
                self._inline_approval_id = approval_id
                self._inline_reusable = bool(reusable)
                self._inline_decision = None
                info = dict(prompt_info)
                info.update({
                    "approval_id": approval_id,
                    "reusable": bool(reusable),
                    "mode": "subtitle_bar",
                    "deadline": round(deadline, 3),
                })
                self.approval_info = info
                self.phase = "waiting"
            while time.monotonic() < deadline:
                if cancelled is not None and cancelled():
                    return "deny"
                if self.interrupted() or monitor.interrupted.is_set():
                    return "deny"
                if self._inline_event.wait(0.1):
                    if self.interrupted() or monitor.interrupted.is_set():
                        return "deny"
                    with self._inline_lock:
                        return self._inline_decision or "deny"
            return "deny"
        finally:
            self._add_wait_ms("approval_wait_ms", timing_start)
            monitor.end_inline()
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
            allowed = {"once", "deny"}
            if decision not in allowed:
                return False
            self._inline_decision = decision
            self._inline_event.set()
            return True

    def _clear_guide(self):
        with self.gate:
            if self._guide_pending is not None:
                self._add_wait_ms("guide_wait_ms", self._guide_started_at)
                self._guide_started_at = None
                self.monitor.end_inline()
            self._guide_pending = self._guide_confirmed = None

    def start_guide(self, body):
        with self.gate:
            if (self.interrupted() or not self.monitor or self.monitor.interrupted.is_set()
                    or body.get("snapshot") != self.snapshot or self._guide_pending is not None
                    or self._guide_confirmed is not None or self.approval_info
                    or not isinstance(body.get("buttons"), dict)
                    or (self.planner and self.candidate != body.get("candidate"))):
                return {"state": "unavailable"}
            raw = body.get("candidate")
            try:
                parse_candidate(raw, self.refs, self.pixels)
            except (ValueError, TypeError):
                return {"state": "unavailable"}
            if self.observation_grant is not None and not self.desktop.scopes.valid(self.observation_grant):
                self.cancel("stale", "grant_revoked")
                return {"state": "stale", **self.receipt}
            if not self.monitor.begin_inline(self.capsule_hwnd, guide_rects=body["buttons"]):
                return {"state": "unavailable"}
            nonce = secrets.token_hex(16)
            self._guide_pending = (nonce, self.snapshot, raw)
            self._guide_started_at = time.monotonic()
            self.guide_required = True
            return {"state": "guide_waiting", "guide_nonce": nonce}

    def decide_guide(self, body):
        with self.gate:
            if self.interrupted() or self._guide_pending is None:
                if self.reason == "stale":
                    return {"state": "stale", **self.receipt}
                return {"state": "unavailable"}
            pending = self._guide_pending
            if body.get("guide_nonce") != pending[0]:
                return {"state": "unavailable"}
            choice = body.get("decision")
            if choice == "end":
                self.cancel("stopped")
                return {"state": "guide_ended"}
            if choice not in ("confirm", "cancel") or not self.monitor.guide_clicked(choice):
                self.cancel("paused")
                return {"state": "unavailable"}
            self._clear_guide()
            if choice == "cancel":
                self.cancel("stopped")
                return {"state": "guide_ended"}
            self._guide_confirmed = pending
            return {"state": "guide_confirmed"}

    def consume_guide(self, body):
        with self.gate:
            if not self.guide_required:
                return True
            confirmed = self._guide_confirmed
            valid = not self.interrupted()
            self._clear_guide()
            return (confirmed is not None and valid
                    and confirmed == (body.get("guide_nonce"), body.get("snapshot"), body.get("candidate")))

    def cancel(self, reason, cause=None):
        with self.gate:
            if not self.reason or reason == "stopped":
                self.reason = reason
                if reason == "stale":
                    self.receipt["stale_cause"] = cause or "stale_observation"
            self._clear_guide()
        self._inline_event.set()

    def _note_input_pause(self, inner_cause=None):
        # Only classify observed physical input. Generic/Guide cancellation is
        # still a pause but cannot be presented as proof the human took over.
        if self.reason is not None:
            return
        category = getattr(getattr(self.monitor, "takeover", None), "reason", None)
        physical = {"mouse_motion", "mouse_button", "keyboard", "escape"}
        if isinstance(category, str) and category in physical:
            self.receipt["pause_cause"] = category
        elif isinstance(inner_cause, str) and inner_cause in physical | {"pointer_changed"}:
            self.receipt["pause_cause"] = inner_cause
        else:
            self.receipt["pause_cause"] = "input_guard"
        logging.getLogger(__name__).info("Sidekick input guard pause: %s", self.receipt["pause_cause"])

    def _direct_current(self, now):
        # Keep per-node UIA checks cheap. Each delivery still reads the exact
        # revision again, even if a heartbeat just checked it.
        if now < self._next_preference_check:
            return True
        if getattr(self, "whole_desktop", False) and not desktop_control_current(self.direct_revision, self.desktop_session):
            return False
        if not direct_control_current(self.direct_revision):
            return False
        self._next_preference_check = now + 0.05
        return True

    def interrupted(self):
        if self.retiring:
            return True
        now = time.monotonic()
        if self.controls.stopped.is_set() or self.controls.paused.is_set() or self.controls.cancelled.is_set():
            self.cancel("stopped")
        elif self.direct_revision is not None and not self._direct_current(now):
            self.cancel("stale", "grant_revoked")
        elif self.planner is not None and self.planner.valid_for(self) is False:
            self.cancel("disconnected")
        elif now - self.heartbeat > 4:
            self.cancel("disconnected")
        elif self.monitor and self.monitor.interrupted.is_set() and (
                self.takeover_pause or self._guide_pending is not None or getattr(getattr(self.monitor, "takeover", None), "reason", None) in {"escape", "keyboard", "mouse_button", "input_guard"}):
            self._note_input_pause()
            self.cancel("stopped" if self.receipt["pause_cause"] == "escape" else "paused")
        elif ((self._guide_pending is not None or self._guide_confirmed is not None)
              and self.observation_grant is not None and not self.desktop.scopes.valid(self.observation_grant)):
            self.cancel("stale", "grant_revoked")
        elif now >= self.deadline:
            self.cancel("stale", "deadline_expired")
        elif self.monitor and (not self.monitor.healthy or self.monitor.changed.is_set()):
            self.cancel("stale", getattr(self.monitor, "stale_cause", None) or "guard_unavailable")
        return self.reason is not None

    def check(self):
        if getattr(self, "image_revision", None):
            from .observation_privacy import consent_current
            if not consent_current(self.image_revision, self.planner_id):
                raise ActionRejected("Image consent changed.", code="stale")
        if self.interrupted():
            raise ActionRejected("The task stopped or its observation expired.", code="operation_cancelled",
                                 outcome_unknown=self.dispatched)

    def check_lock(self):
        locks = self.controls.hub.lock_status(resource="foreground_input")["locks"]
        if len(locks) != 1 or locks[0]["holder_agent_id"] != self.owner:
            raise ActionRejected("The foreground lock expired or was released.", code="LOCK_HELD")

    def focus(self):
        focus = self.desktop.observer.focused_element(self.window["hwnd"]) or {}
        if focus.get("password") or focus.get("is_pwd"):
            raise ActionRejected("Password fields cannot be targeted.", code="sensitive_window")
        return focus_identity(focus)

    def validate(self):
        self.check()
        current = self.desktop._same_target(self.lease, self.window)
        if self.target_identity is not None and (not self.target_identity.matches(current, exact_title=False)
                or not self.target_identity.matches(self.desktop.observer.foreground_window(require_complete_identity=True))):
            raise ActionRejected("The selected window changed. Select it again.", code="foreground_changed")
        if self.observation_grant and not self.desktop.scopes.valid(self.observation_grant):
            self.cancel("stale", "grant_revoked")
            self.check()
        if self.monitor and isinstance(getattr(self.monitor, "focus_dirty", None), threading.Event):
            self.monitor.focus_dirty.clear()
        if self.in_batch and self.focus() != self.batch_focus:
            raise ActionRejected("Batch focus changed.", code="focus_changed")
        if not self.in_batch and not self.dispatched and self.focus() != self.focused:
            self.cancel("stale", "focus_changed")
        self.check()

    def position(self, x, y, move):
        self.check()
        self.validate()
        ox, oy = self.monitor.takeover.origin
        started = time.monotonic()
        for i in range(1, 16):
            self.check()
            t = i / 15
            weight = t * t * (3 - 2 * t)
            point = (round(ox + (x - ox) * weight), round(oy + (y - oy) * weight))

            def position():
                self.monitor.takeover.origin = point
                self.check()
                return move(*point)

            if not self._deliver(position):
                return False
            self.monitor.interrupted.wait(max(0, started + i * 0.010 - time.monotonic()))
            self.check()
        return True

    def check_delivery(self):
        self._next_preference_check = 0.0
        self.check()

    def _deliver(self, deliver):
        def checked():
            with self.gate:
                self.check_delivery()
                return deliver()
        try:
            return self.controls.hub.deliver_foreground(self.owner, self.owner, checked)
        except PermissionError as error:
            raise ActionRejected("The foreground lease ended.", code="LOCK_HELD") from error

    def record_progress(self, state):
        cp = getattr(self, "checkpoint", None)
        if cp is None:
            return
        started = time.monotonic()
        try:
            cp.mark(state, getattr(self, "batch_index", 0))
        except (OSError, ValueError) as exc:
            self.cancel("stale", "checkpoint_failed")
            raise ActionRejected("Cannot persist task progress.", code="checkpoint_failed") from exc
        finally:
            self._add_wait_ms("checkpoint_ms", started)

    def commit(self, deliver):
        self.validate()
        self.record_progress("pending")
        def send():
            if self.direct_revision is not None:
                self.desktop._check_receipts()
                if self.observation_grant and not self.desktop.scopes.valid(self.observation_grant):
                    self.cancel("stale", "grant_revoked")
                    self.check()
            dirty = getattr(self.monitor, "focus_dirty", None)
            if isinstance(dirty, threading.Event) and dirty.is_set():
                self.cancel("stale", "focus_changed")
                self.check()
            self.monitor.started_input = True
            self.dispatched = True
            self.batch_committing = self.in_batch
            return deliver()
        result = self._deliver(send)
        self.record_progress("sent")
        return result

    def _observe_frame(self, **kwargs):
        from .observation_privacy import safe_window, approved_frame, sensitive
        restricted = getattr(self, "image_revision", None)
        if isinstance(restricted, str) and self.pixels and not safe_window(self):
            self.pixels = False
        image, meta = self.desktop.observe_window(self.lease, include_screenshot=self.pixels, **kwargs)
        if isinstance(restricted, str) and self.pixels and (not image or not approved_frame(self, image, meta)):
            self.pixels = False
            image = None
        if isinstance(getattr(self, "target_identity", None), PinnedTarget) and sensitive(meta.get("accessibility", {})):
            raise ActionRejected("Protected window.", code="sensitive_window")
        return image, meta

    def observe(self, hwnd):
        if not self.pixels:
            self.ms["capture_ms"] = 0
        self._start_stage("observe")
        active = self.desktop.observer.foreground_window(require_complete_identity=True) if self.target_identity is not None else self.desktop.observer.foreground_window()
        if not active or active["hwnd"] != hwnd or (self.target_identity is not None and not self.target_identity.matches(active)):
            raise ActionRejected("Select the target again.", code="foreground_changed")
        selected = self.desktop.select(expected_window=active) if self.target_identity is not None else self.desktop.select()
        self.lease = selected["lease"]
        self.window = self.desktop.current(self.lease)
        if window_identity(active) != window_identity(self.window) or (self.target_identity is not None and not self.target_identity.matches(self.window)):
            raise ActionRejected("Select the target again.", code="foreground_changed")
        # Own the guard before startup: __enter__ may time out while its
        # thread is still running. Retirement must keep that exact guard
        # until close confirms exit, even when observation never started.
        self.monitor = ForegroundGuard(tuple(self.window["rect"]), overlay=False, target_hwnd=hwnd, takeover_pause=self.takeover_pause)
        self.monitor.capsule_hwnd = self.capsule_hwnd
        try:
            self.monitor.__enter__()
        except OSError:
            self.cancel("rejected")
            raise
        if self.target_identity is not None and not self.target_identity.matches(self.desktop.observer.foreground_window(require_complete_identity=True)):
            raise ActionRejected("Select the target again.", code="foreground_changed")
        self.focused = self.focus()
        image, meta = Step._observe_frame(self, max_nodes=48, max_depth=6, include_document_text=False)
        self.validate()
        if self.target_identity is not None and not self.target_identity.matches(self.desktop.observer.foreground_window(require_complete_identity=True)):
            raise ActionRejected("Select the target again.", code="foreground_changed")
        self.snapshot = meta["observation"]
        saved = self.desktop._grant(self.lease).observation
        self.deadline = saved["time"] + 90
        self.pointer_deadline = saved["time"] + 20
        self.before = image
        self.before_title = str(self.window.get("title") or "")
        self.rect = meta["rect"]
        self.refs = saved.get("element_refs", {})
        self._semantic_sample = (48, 6)
        self._semantic_before_complete = semantic_observation_complete(meta, saved, 48)
        view = {
            "title": self.before_title,
            "process": str(self.window.get("process") or ""),
            "rect": [int(v) for v in self.rect],
            "dpi": int(self.window.get("dpi") or 96),
            "monitor_rect": _window_monitor_work_rect(hwnd, self.rect),
            "controls": _control_summary_list(self.refs, self.focused),
        }
        self.before_elements = saved.get("elements", ())
        visible_text = visible_labels(meta["accessibility"]) if meta.get("accessibility") else None
        self.supplemental_text = visible_text is None
        if self.supplemental_text:
            try:
                visible_text = self.desktop.observer.read_window_text(hwnd)
            except (OSError, WindowsObservationError):
                visible_text = []
        view["visible_text"] = visible_text if isinstance(visible_text, list) else []
        if self.target_identity is not None:
            from .observation_privacy import sensitive
            if sensitive(view):
                raise ActionRejected("Protected observation.", code="sensitive_window")
        if self.supplemental_text:
            self.validate()
        if self.pixels:
            jpeg, _ = prepare_desktop_screenshot(image, meta, "jpeg", 78, 960)
            view["jpeg"] = base64.b64encode(jpeg).decode("ascii")
        self.check()
        self._finish_stage()
        self.phase = "planning"
        self.plan_start = time.monotonic()
        view["batch_allowed"] = self.batch_allowed()
        self.view = view
        result = {"state": self.phase, "snapshot": self.snapshot, "view": view, "ms": dict(self.ms)}
        if self.target_identity is not None:
            result["target_identity_verified"] = True
        return result

    def zoom_observe(self, region):
        """Re-observe the same authorized window with deeper UIA scan and a 2x zoomed ROI image."""
        self._end_plan_gap()
        self._start_stage("zoom_observe")
        self.validate()
        roi = normalize_zoom_region(region)
        image, meta = Step._observe_frame(self, max_nodes=80, max_depth=8, include_document_text=False)
        self.validate()
        self.snapshot = meta["observation"]
        saved = self.desktop._grant(self.lease).observation
        self.deadline = saved["time"] + 90
        self.pointer_deadline = saved["time"] + 20
        self.before = image
        self.before_title = str(self.window.get("title") or "")
        self.rect = meta["rect"]
        self.refs = saved.get("element_refs", {})
        self.before_elements = saved.get("elements", ())
        self.supplemental_text = False
        self._semantic_sample = (80, 8)
        self._semantic_before_complete = semantic_observation_complete(meta, saved, 80)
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
        zoom_bytes = None
        if self.pixels:
            zoom_bytes, roi = crop_and_zoom_image(image, roi, scale=2.0, max_edge=1280)
            view["zoom_jpeg"] = base64.b64encode(zoom_bytes).decode("ascii")
        self.check()
        self._finish_stage()
        self.phase = "planning"
        self.plan_start = time.monotonic()
        self.view = view
        resp = {"state": "planning", "snapshot": self.snapshot, "view": view, "zoom_region": roi, "ms": dict(self.ms)}
        if self.pixels and not getattr(self, "image_revision", None) and image is not None and self._replay_store and self.replay_step_index > 0:
            try:
                # Reuse this observation's exact zoom image, not a cached or older frame.
                if zoom_bytes is None:
                    zoom_bytes, _ = crop_and_zoom_image(image, roi, scale=2.0, max_edge=1280)
                resp["replay_zoom_screenshot"] = self._replay_store.enqueue_screenshot(
                    self.replay_task_id, self.replay_step_index, zoom_bytes, suffix="zoom", attempt_id=self._replay_attempt_id
                )
            except Exception:
                pass
        return resp

    def _arm_feedback(self):
        ready = getattr(self.monitor, "feedback_ready", None)
        if isinstance(ready, threading.Event):
            self._feedback_seq = self.monitor.feedback_seq
            ready.clear()

    def _wait_feedback(self, baseline):
        deadline = time.monotonic() + 0.120
        observer = self.desktop.observer
        ready = getattr(self.monitor, "feedback_ready", None)
        is_set = getattr(self.monitor.interrupted, "is_set", None)
        event_driven = isinstance(ready, threading.Event)
        for attempt in range(7 if event_driven else 6):
            remaining = deadline - time.monotonic()
            if remaining <= 0 or (callable(is_set) and is_set()):
                return
            if event_driven:
                if self.monitor.feedback_seq != getattr(self, "_feedback_seq", 0) or (
                        attempt and ready.wait(min(0.020, remaining))):
                    self.ms["feedback_event_ms"] = (time.monotonic() - deadline + .120) * 1000
                    return
            elif self.monitor.interrupted.wait(min(0.020, remaining)):
                return
            if time.monotonic() >= deadline:
                return
            if baseline is not None:
                signal = observer.feedback_signal(self.window["hwnd"], self.window["pid"])
                if signal and (signal[0] != baseline[0] or
                               (signal[1] and baseline[1] and signal[1] != baseline[1])):
                    return
            elif not hasattr(type(observer), "feedback_signal"):
                current = observer.foreground_window()
                if not current or current.get("hwnd") != self.window["hwnd"]:
                    return
                if current.get("title", "") != self.before_title:
                    return
                focus = focus_identity(observer.focused_element(self.window["hwnd"]) or {})
                if focus[1] and self.focused[1] and focus != self.focused:
                    return

    def batch_allowed(self):
        return (not self.guide_required and not self.pixels and self.planner is None
                and self.target_identity is not None and bool(self.observation_grant)
                and self.desktop._grant(self.lease).trusted_sidekick is True
                and self.desktop.scopes.valid(self.observation_grant))

    def _batch_target(self, raw, previous):
        self.check()
        if not self.batch_allowed():
            raise ActionRejected("Individual approval required.", code="batch_untrusted")
        try:
            kind, target = parse_candidate(raw, self.refs, False)
        except ValueError as error:
            raise ActionRejected("Invalid batch candidate.", code="invalid_candidate") from error
        live = self.desktop.observer.focused_element(self.window["hwnd"]) or {}
        if (live.get("password") is not False or not live.get("runtime_id") or live.get("enabled") is not True
                or not (live.get("name") or "").strip()):
            raise ActionRejected("Unsafe focus.", code="unsafe_focus")
        focus = focus_identity(live)
        if focus != self.batch_focus and (not previous or previous.get("runtime_id") != live["runtime_id"]):
            raise ActionRejected("Unexpected focus.", code="focus_changed")
        self.batch_focus = focus
        self.validate()
        capability = {"element": "click", "type": "type_text", "key": "navigation_keys", "scroll": "scroll"}.get(kind)
        if (not capability or (kind == "key" and target not in ROUTINE_KEYS)
                or (kind == "type" and not target.isprintable())
                or not self.desktop._trusted_action_context(self.window, capability, target)):
            raise ActionRejected("Individual approval required.", code="batch_risk")
        if kind == "element":
            item = self.refs[target]
            if time.monotonic() >= self.pointer_deadline:
                raise ActionRejected("Expired batch target.", code="stale_observation")
            if (not (item.get("name") or "").strip() or item.get("enabled") is not True
                    or not trusted_label_context(item["name"], item.get("automation_id") or "")
                    or not any(all(original.get(k) == item.get(k) for k in
                                   ("runtime_id", "name", "automation_id", "control_type", "rect"))
                               for original in self.before_elements)
                    or item.get("password") or item.get("offscreen")
                    or control_approval_scope(item.get("name"), item.get("automation_id"))):
                raise ActionRejected("Unsafe target.", code="batch_risk")
            # click_element checks the original snapshot and live hit ancestry again at commit.
        self.check()
        return kind, target

    def preflight(self, raw):
        """Read only. No lock ownership, approval or observation is transferred."""
        self.validate()
        try:
            kind, target = parse_candidate(raw, self.refs, self.pixels)
        except (TypeError, ValueError):
            return {"state": "invalid"}
        self.check()
        if self.focus() != self.focused:
            return {"state": "stale"}
        entry = self.refs.get(target, {}) if kind in ("element", "invoke") else {}
        guarded = kind in ("click", "drag") or control_approval_scope(entry.get("name"), entry.get("automation_id"))
        return {"state": "checked", "individual_review": bool(guarded)}

    def act_batch(self, candidates):
        if not isinstance(candidates, list) or not 1 <= len(candidates) <= 3 or not self.batch_allowed():
            return {"state": "rejected", "executed_count": 0, "truncated_reason": "single_step_required"}
        self._end_plan_gap()
        self.phase = "executing"
        self._start_stage("execute")
        self.batch_focus = self.focused
        self.in_batch = True
        reason = previous = None
        observer = self.desktop.observer
        try:
            baseline = (observer.feedback_signal(self.window["hwnd"], self.window["pid"])
                        if hasattr(type(observer), "feedback_signal") else None)
            self._arm_feedback()
            for self.batch_index, raw in enumerate(candidates):
                if self.batch_count:
                    self.monitor.interrupted.wait(0.05)
                try:
                    kind, target = self._batch_target(raw, previous)
                    early = self._dispatch(kind, target)
                    if early is not None:
                        reason = early["reason"]
                        break
                except (ActionRejected, WindowsObservationError) as exc:
                    if (self.interrupted() or self.batch_committing or getattr(exc, "outcome_unknown", False)
                            or exc.code in {"LOCK_HELD", "user_takeover"}):
                        raise
                    reason = exc.code or "batch_rejected"
                    break
                self.batch_count += 1
                self.batch_committing = False
                previous = self.refs[target] if kind == "element" else None
        finally:
            self.in_batch = False
        if reason:
            self.receipt.update(executed_count=self.batch_count, truncated_reason=reason)
            # Never sample an unsafe focus or a different window for feedback.
            if reason in {"unsafe_focus", "sensitive_window", "batch_untrusted", "foreground_changed",
                          "window_changed", "window_unavailable", "window_minimized"}:
                self._finish_stage()
                cause = "focus_changed" if reason in {"unsafe_focus", "sensitive_window"} else reason
                return dict(self.receipt, state="stale", stale_cause=cause, unknown=self.dispatched, ms=self.ms)
        try:
            result = self._feedback("batch", baseline)
        except (ActionRejected, WindowsObservationError) as exc:
            if self.interrupted() or exc.code not in {"approval_unavailable", "foreground_changed",
                                                       "window_changed", "sensitive_window"}:
                raise
            self._finish_stage()
            return dict(state="stale", stale_cause="window_changed", unknown=self.dispatched, ms=self.ms,
                        executed_count=self.batch_count, truncated_reason=reason or exc.code)
        result.update(executed_count=self.batch_count, truncated_reason=reason)
        if reason:
            result["uncertain"] = result["evidence"]["uncertain"] = True
        return result

    def act(self, candidate):
        self._end_plan_gap()
        self.phase = "executing"
        self._start_stage("execute")
        try:
            kind, target = parse_candidate(candidate, self.refs, self.pixels)
        except ValueError as exc:
            try:
                parsed = json.loads(candidate) if isinstance(candidate, str) else {}
            except Exception:
                parsed = {}
            if isinstance(parsed, dict) and set(parsed) == {"invoke_element_ref"}:
                self._finish_stage()
                return {"state": "semantic_unsupported", "unknown": False, "ms": dict(self.ms)}
            if isinstance(parsed, dict) and set(parsed) == {"element_ref"}:
                self.phase = "planning"
                self._finish_stage()
                return {"state": "locate_failed", "reason": "element_ref_missing", "message": str(exc), "ms": dict(self.ms)}
            raise
        self.validate()
        if kind in {"element", "invoke"} and not self.pixels and time.monotonic() >= self.pointer_deadline:
            self.cancel("stale", "deadline_expired")
            self.check()
        observer = self.desktop.observer
        baseline = (observer.feedback_signal(self.window["hwnd"], self.window["pid"])
                    if hasattr(type(observer), "feedback_signal") else None)
        self._arm_feedback()
        early = self._dispatch(kind, target)
        if early is not None:
            return early
        return self._feedback(kind, baseline)

    def _dispatch(self, kind, target):
        if kind == "element":
            try:
                self.desktop.click_element(self.lease, None, None, observation=self.snapshot, element_ref=target)
            except (ActionRejected, WindowsObservationError) as exc:
                if getattr(exc, "code", "") in {"control_not_found", "element_not_found", "not_found"}:
                    self.phase = "planning"
                    self._finish_stage()
                    return {"state": "locate_failed", "reason": exc.code, "ms": dict(self.ms)}
                raise
        elif kind == "invoke":
            if self._semantic_before_complete is not True:
                self._finish_stage()
                return {"state": "semantic_unsupported", "unknown": False, "ms": dict(self.ms)}
            try:
                delivery = self.desktop.invoke_observed_button(self.lease, self.snapshot, target)
            except (ActionRejected, WindowsObservationError) as error:
                if (self.dispatched or getattr(error, "outcome_unknown", False)
                        or error.code not in {"semantic_invoke_unsupported", "unsupported_control"}):
                    raise
                self._finish_stage()
                return {"state": "semantic_unsupported", "unknown": False, "ms": dict(self.ms)}
            if not isinstance(delivery, dict) or delivery.get("delivered") is not True or not self.dispatched:
                self._finish_stage()
                return {"state": "unknown", "unknown": True, "ms": dict(self.ms)}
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

    def _feedback(self, kind, baseline):
        self._finish_stage()
        self.phase = "feedback"
        self._start_stage("feedback")
        self._wait_feedback(baseline)
        self.check()
        self.trusted_tree_context = None
        if self.target_identity is not None and not self.target_identity.matches(self.desktop.observer.foreground_window(require_complete_identity=True), exact_title=False):
            raise ActionRejected("The original target changed.", code="foreground_changed")
        sample = self._semantic_sample if kind == "invoke" else (48, 6)
        image, meta = Step._observe_frame(self, max_nodes=sample[0], max_depth=sample[1], include_document_text=False)
        if self.target_identity is not None and not self.target_identity.matches(self.desktop.observer.foreground_window(require_complete_identity=True), exact_title=False):
            raise ActionRejected("The original target changed.", code="foreground_changed")
        after_grant = self.desktop._grant(self.lease).observation
        after_refs = after_grant.get("element_refs", {}) if after_grant else {}
        complete = True
        if kind == "invoke":
            complete = self._semantic_before_complete is True and semantic_observation_complete(meta, after_grant, sample[0])
            if not complete:
                after_refs = {}
        after_window = self.desktop.current(self.lease)
        after_title = str(after_window.get("title") or "")
        after_focus = focus_identity(self.desktop.observer.focused_element(after_window["hwnd"]) or {})
        focus_changed = bool(after_focus[1] and self.focused[1] and after_focus != self.focused)
        before_refs = self.refs
        if kind == "invoke":
            focus_changed = complete and focus_changed
            if not complete:
                before_refs = {}
        control_refs = after_refs
        if (self.before is None or image is None) and kind != "invoke":
            before_refs = dict(enumerate(self.before_elements))
            after_refs = dict(enumerate(after_grant.get("elements", ())))
            if self.supplemental_text and self.view.get("visible_text") and visible_labels(meta["accessibility"]) is None:
                latest_text = self.desktop.observer.read_window_text(after_window["hwnd"])
                self.desktop._same_target(self.lease, after_window)
                if latest_text:
                    before_refs["document"] = {"text": self.view["visible_text"]}
                    after_refs["document"] = {"text": latest_text}
        evidence = build_step_evidence(
            self.before_title,
            after_title,
            before_refs,
            after_refs,
            None if image is None or self.before is None else image != self.before,
            focus_changed,
        )
        after_view = {
            "title": after_title,
            "process": str(after_window.get("process") or ""),
            "rect": [int(v) for v in meta["rect"]],
            "dpi": int(after_window.get("dpi") or 96),
            "monitor_rect": _window_monitor_work_rect(after_window["hwnd"], meta["rect"]),
            "controls": _control_summary_list(control_refs, after_focus),
        }
        self._finish_stage()
        resp = {
            "state": "observed",
            "changed": evidence["changed"],
            "uncertain": evidence["uncertain"],
            "evidence": evidence,
            "after_view": after_view,
            "fresh": meta["observation"] != self.snapshot,
            "ms": self.ms,
        }
        if kind == "invoke":
            resp.update(delivered=True, unknown=False, accessibility_complete=complete)
            if not semantic_feedback_verified(resp):
                # Do not keep the task in the model loop or guess that a click failed.
                # The UI can display the evidence; only a new user decision may continue.
                resp["state"] = "semantic_uncertain"
                resp["uncertain"] = True
                evidence["uncertain"] = True
        if self.pixels and not getattr(self, "image_revision", None) and image is not None and self._replay_store and self.replay_step_index > 0:
            replay_start = time.monotonic()
            try:
                shot_name = self._replay_store.enqueue_screenshot(
                    self.replay_task_id, self.replay_step_index, image, attempt_id=self._replay_attempt_id
                )
                resp["replay_screenshot"] = shot_name
            except Exception:
                pass
            finally:
                self.ms["replay_enqueue_ms"] = _elapsed(replay_start)
        if resp["fresh"] and not resp["uncertain"] and resp["state"] == "observed":
            self.record_progress("verified")
        return resp

    def run(self, function, arg):
        token = current_step.set(self)
        try:
            self.check()
            return function(arg)
        except (ActionRejected, WindowsObservationError) as error:
            if error.code in {"foreground_changed", "window_changed", "control_changed", "stale_observation",
                              "focus_changed", "window_unavailable", "window_minimized"}:
                cause = {"window_unavailable": "target_closed", "window_minimized": "foreground_changed"}.get(
                    error.code, error.code)
                self.cancel("stale", cause)
            elif error.code == "user_takeover":
                self._note_input_pause(getattr(error, "pause_cause", None))
                self.cancel("paused")
            elif error.code == "LOCK_HELD":
                self.cancel("busy")
            raise
        finally:
            try:
                self._finish_stage()  # partial bounded attempt duration on reject/cancel/error
            finally:
                current_step.reset(token)

    def close(self):
        # Cleanup operations are idempotent. Try every stage even if a prior
        # stage fails, so a failed monitor cannot delay revoking window grants.
        self._end_plan_gap()  # include planning until a confirmed stop, not a simulated model reply
        failures = []
        def monitor_close():
            if self.monitor and self.monitor.close() is False:
                raise RuntimeError("Foreground guard did not exit")
        for name, operation in (
            ("authorization", lambda: self.desktop.authorizations.close_transport(self.owner)),
            ("monitor", monitor_close),
            ("locks", lambda: self.controls.hub.release_implicit_locks(self.owner)),
        ):
            if name in self._cleanup_done:
                continue
            try:
                operation()
                self._cleanup_done.add(name)
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise failures[0]


class TextSteps:
    """Only the authenticated loopback console can reach this handler."""

    def __init__(self, controls):
        self.controls = controls
        self.active = {}
        self.recent = {}
        self.planners = LocalPlanners()

    def _remember(self, task, state, *, retired, unknown=False, timing=None, pause_cause=None, stale_cause=None):
        self.recent[task] = {"state": state, "retired": retired, "unknown": unknown}
        if state == "stale":
            self.recent[task]["stale_cause"] = stale_cause or "deadline_expired"
        if state == "paused" and pause_cause:
            self.recent[task]["pause_cause"] = pause_cause
        if timing:
            self.recent[task]["ms"] = dict(timing)
        if len(self.recent) > 128:
            self.recent.pop(next(iter(self.recent)))

    def _reject_observe(self, task, state, *, request_expired=False):
        # A new frame rejected synchronously before admission cannot have
        # acquired a lease or dispatched input. Keep a bounded retirement
        # receipt so the authenticated client still completes its Stop.
        self._remember(task, state, retired=True, unknown=False)
        return {"state": state, **({"request_expired": True} if request_expired else {})}

    def finish(self, task, step):
        if self.active.get(task) is not step:
            return step.finished.is_set()
        step.retiring = True
        step.busy = False
        step.retirement_attempted.clear()
        try:
            # Revoke the local lease before notifying the planner that its
            # frame has finished. Preserve the original Step on any failure.
            step.close()
            if step.planner and "planner" not in step._cleanup_done:
                step.planner.complete(step)
                step._cleanup_done.add("planner")
        except Exception:
            # No further observation, planning or execution on this Step.
            # A subsequent authenticated stop can retry only retirement.
            step.cancel("unknown")
            return False
        else:
            self._remember(task, step.reason or "finished", retired=True,
                           unknown=step.dispatched and (step.reason is not None or step.response is None), timing=step.ms,
                           pause_cause=step.receipt.get("pause_cause"), stale_cause=step.receipt.get("stale_cause"))
            del self.active[task]
            step.finished.set()
            return True
        finally:
            step.retirement_attempted.set()

    @staticmethod
    def retirement_receipt(step, op):
        if not step.finished.is_set():
            return {"state": "unknown", "unknown": True, **({"ms": dict(step.ms)} if step.ms else {})}
        state = "paused" if op == "pause" else "stopped"
        # The response confirms retirement for the requested operation,
        # not the outcome of input that might already have been dispatched.
        receipt = {"state": state, "unknown": step.dispatched}
        if step.ms:
            receipt["ms"] = dict(step.ms)
        if step.reason and step.reason != state:
            receipt["cause"] = step.reason
        if step.reason == "stale" and step.receipt.get("stale_cause") not in (None, "stale_observation"):
            receipt["stale_cause"] = step.receipt["stale_cause"]
        return receipt

    async def refresh(self, step):
        # Recheck only the originally authorized window. Never plan or inject from this frame.
        def check():
            window = step.desktop.current(step.lease)
            if step.target_identity is not None and (not step.target_identity.matches(window, exact_title=False) or not step.target_identity.matches(step.desktop.observer.foreground_window(require_complete_identity=True), exact_title=False)):
                raise ActionRejected("The original target changed.", code="foreground_changed")
            step.desktop.observe_window(step.lease, include_screenshot=step.pixels, max_nodes=48, max_depth=6, include_document_text=False)
        if hasattr(step, "lease") and step.reason not in {"paused", "stopped", "disconnected"}:
            try:
                await self.controls.run("text_bar_recheck", "L0", check, transport=step.owner,
                                        session_key=step.owner, agent_id=step.owner)
                step.receipt["rechecked"] = True
            except ExecutionError:
                step.receipt["rechecked"] = False

    async def watch(self, task, step):
        while self.active.get(task) is step:
            await asyncio.sleep(0.05)
            if step.retiring:
                return
            if step.interrupted() and not step.busy:
                step.busy = True
                try:
                    if step.reason == "stale" and hasattr(step, "lease"):
                        await self.refresh(step)
                finally:
                    self.finish(task, step)

    async def handle(self, body):
        task, op = body.get("task"), body.get("op")
        if not isinstance(op, str):
            return {"state": "invalid"}
        if op in {"connect", "inbox", "decline", "request", "collect", "propose", "receipt", "revoke", "disconnect"}:
            return self.planners.handle(op, body)
        if op == "peek":
            return await self._peek(body)
        if op == "pinned_target_protocol":
            return {"state": "ready", "version": 2}
        if not isinstance(task, str) or not re.fullmatch("[a-f0-9]{32}", task):
            return {"state": "invalid"}
        step = self.active.get(task)
        checkpoint = None
        if op in ("observe_pinned", "prepare_app") and "checkpoint" in body:
            from .sidekick_checkpoint import Checkpoint
            body = body.copy()
            try:
                checkpoint = Checkpoint(body.pop("checkpoint"), body.pop("goal_class", None))
            except (OSError, ValueError, TypeError, KeyError):
                return {"state": "unknown", "unknown": True}
        if op == "prepare_app":
            # Pin a cancellable frame before any lookup or action. A delayed
            # start cannot resurrect a retired frame, even during approval.
            from .sidekick_apps import aliases
            if task in self.recent or step is not None or len(self.active) >= 4:
                return {"state": "busy"}
            if (os.name != "nt" or set(body) - {"task", "op", "name", "direct_revision"}
                    or not aliases(body.get("name")) or self.controls.desktop.full_access is not None):
                return self._reject_observe(task, "pick_blocked")
            step = Step(self.controls, False, guide_required=True)
            if "direct_revision" in body:
                if not direct_control_current(body["direct_revision"]):
                    return self._reject_observe(task, "pick_blocked")
                step.direct_revision = body["direct_revision"]
            step.checkpoint = checkpoint
            step.app_name = body["name"]
            step.phase = "locating"
            step.busy = False
            self.active[task] = step
            step.watcher = asyncio.create_task(self.watch(task, step))
            return {"state": "ready"}
        if op in {"observe", "observe_pinned"}:
            # Never overwrite an active frame or a previously recorded ID.
            if task in self.recent or step is not None:
                return {"state": "busy"}
            if len(self.active) >= 4:
                return self._reject_observe(task, "busy")
            if op != "observe_pinned":
                result = self._reject_observe(task, "invalid")
                result.update(upgrade_required=True, message="Update the Sidekick console and local service together; pinned window selection is required.")
                return result
            if type(body.get("hwnd")) is not int or type(body.get("pixels")) is not bool:
                return self._reject_observe(task, "invalid")
            target_identity = parse_pinned_observe(body)
            if target_identity is None:
                return self._reject_observe(task, "invalid")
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
                capsule_hwnd=body.get("capsule_hwnd") if type(body.get("capsule_hwnd")) is int else None,
                guide_required=True,
                target_identity=target_identity,
            )
            step.checkpoint = checkpoint
            if "direct_revision" in body:
                if (getattr(step.desktop, "full_access", None) is not None
                        or not direct_control_current(body["direct_revision"])):
                    return self._reject_observe(task, "rejected")
                step.direct_revision = body["direct_revision"]
                step.guide_required = False
                if "desktop_session_id" in body:
                    step.desktop_session = body["desktop_session_id"]
                    if not desktop_control_current(step.direct_revision, step.desktop_session):
                        return self._reject_observe(task, "rejected")
                    step.whole_desktop = True
            generation = body.get("planner_id")
            if generation:
                if not isinstance(generation, str) or not re.fullmatch("[a-f0-9]{32}", generation):
                    return self._reject_observe(task, "invalid")
                step.planner_id = generation
            if step.pixels:
                from .observation_privacy import consent_current
                step.image_revision = body.get("image_revision")
                if not consent_current(step.image_revision, step.planner_id) or "code" in body:
                    return self._reject_observe(task, "rejected")
            if "code" in body:
                connection = self.planners.lookup(body["code"])
                if not connection:
                    return self._reject_observe(task, "unpaired")
                request_id = body.get("request_id")
                if "request_id" in body and not connection.matches_request(request_id):
                    return self._reject_observe(task, "stale", request_expired=True)
                if not connection.bind(step, body.get("instruction"), request_id):
                    return self._reject_observe(task, "stale" if request_id is not None else "unpaired")
            self.active[task] = step
            step.watcher = asyncio.create_task(self.watch(task, step))
            function, arg = step.observe, body["hwnd"]
        elif not step:
            receipt = self.recent.get(task)
            if op in {"pause", "stop"}:
                if receipt and receipt["retired"]:
                    # An already retired frame needs no new cleanup. Preserve
                    # any uncertain action outcome across retries.
                    self._remember(task, "stopped", retired=True, unknown=receipt["unknown"], timing=receipt.get("ms"))
                    return {"state": "stopped", "unknown": receipt["unknown"], **({"ms": dict(receipt["ms"])} if receipt.get("ms") else {})}
                # Tombstone an unknown ID to prevent a delayed observe from
                # admitting a step after stop, but do not claim retirement.
                self._remember(task, "unknown", retired=False, unknown=True)
                return {"state": "unknown", "unknown": True}
            return {"state": receipt["state"] if receipt else "expired",
                    **({"stale_cause": receipt["stale_cause"], "unknown": receipt["unknown"]} if receipt and receipt.get("stale_cause") else {}),
                    **({"pause_cause": receipt["pause_cause"]} if receipt and receipt.get("pause_cause") else {})}
        elif op in {"pause", "stop"}:
            step.cancel("paused" if op == "pause" else "stopped")
            if not step.busy:
                self.finish(task, step)
            else:
                await step.retirement_attempted.wait()
            return self.retirement_receipt(step, op)
        elif step.retiring:
            return {"state": "unknown", "unknown": True}
        elif op == "status":
            step.interrupted()
            step.heartbeat = time.monotonic()
            response = {"state": step.reason or ("waiting" if step._guide_pending is not None else step.phase)}
            if step.reason == "stale":
                response.update(step.receipt)
            if step.reason == "paused" and step.receipt.get("pause_cause"):
                response["pause_cause"] = step.receipt["pause_cause"]
            if not step.reason and step.in_batch and hasattr(step, "batch_index"):
                response["batch_index"] = step.batch_index
            if not step.reason and step.planner and step.candidate is not None:
                response["candidate"] = step.candidate
            if not step.reason and step.phase == "waiting" and step.approval_info:
                response["approval_prompt"] = step.approval_info
            return response
        elif op == "launch_app" and not step.busy and step.phase == "locating":
            from .sidekick_apps import launch
            step.busy = True
            function, arg = lambda name: launch(step, name), step.app_name
        elif op == "confirm_decision":
            accepted = step.submit_inline_decision(body.get("approval_id"), body.get("decision"))
            return {"state": "accepted"} if accepted else {"state": "stale", "stale_cause": "approval_expired"}
        elif op == "guide_begin" and not step.busy and step.phase == "planning":
            if not isinstance(body.get("buttons"), dict):
                return {"state": "unavailable"}
            return step.start_guide(body)
        elif op == "guide_decision" and not step.busy and step.phase == "planning":
            return step.decide_guide(body)
        elif op == "zoom_observe" and not step.busy and step.phase == "planning":
            if step._guide_pending is not None:
                return {"state": "unavailable"}
            step._clear_guide()
            step.busy = True
            function, arg = step.zoom_observe, body.get("region")
        elif op == "execute_batch" and not step.busy and step.phase == "planning":
            candidates = body.get("candidates")
            if (not isinstance(candidates, list) or not 1 <= len(candidates) <= 3
                    or not all(isinstance(c, (str, dict)) for c in candidates)
                    or body.get("snapshot") != step.snapshot or body.get("guide_nonce") is not None
                    or step.guide_required or step.planner is not None or not step.view.get("batch_allowed")):
                return {"state": "rejected", "executed_count": 0, "truncated_reason": "single_step_required"}
            arg = [json.dumps(c, ensure_ascii=False) if isinstance(c, dict) else c for c in candidates]
            step.busy = True
            function = step.act_batch
        elif op == "preflight" and not step.busy and step.phase == "planning" and not step.planner:
            if body.get("snapshot") != step.snapshot or not isinstance(body.get("candidate"), str):
                return {"state": "invalid"}
            step.busy = True
            function, arg = step.preflight, body["candidate"]
        elif op == "execute" and not step.busy and step.phase == "planning":
            if (body.get("snapshot") != step.snapshot
                    or not step.consume_guide(body)
                    or (step.planner and (step.candidate is None or step.candidate != body.get("candidate")))):
                step.cancel("stale", "guide_target_moved" if step.guide_required else "snapshot_mismatch")
                if not self.finish(task, step):
                    return {"state": "unknown", "unknown": True}
                return {"state": step.reason, "unknown": step.dispatched, **step.receipt}
            step.busy = True
            function, arg = step.act, body.get("candidate")
        else:
            if step.reason and step.busy:
                await step.retirement_attempted.wait()
                if not step.finished.is_set():
                    return {"state": "unknown", "unknown": True}
            return {"state": step.reason or "rejected", **step.receipt}

        keep = False
        retired = True
        completed_result = None
        try:
            result = await self.controls.run("text_bar_" + ("observe" if op == "observe_pinned" else op), "L2", step.run, function, arg,
                                             transport=step.owner, session_key=step.owner, agent_id=step.owner)
            if not step.interrupted():
                keep = op in {"observe_pinned", "zoom_observe", "preflight"} or (op == "execute" and isinstance(result, dict) and result.get("state") == "locate_failed")
                if not keep:
                    step.response = result
                completed_result = result
        except ExecutionError:
            step.interrupted()
            if op != "launch_app" and (step.reason == "stale" or step.dispatched):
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
                retired = self.finish(task, step)
        if not retired:
            return {"state": "unknown", "unknown": True, **({"ms": dict(step.ms)} if step.ms else {})}
        if completed_result is not None:
            return completed_result
        if op == "execute_batch":
            step.receipt.update(executed_count=step.batch_count, truncated_reason=step.reason or "rejected")
        return {"state": step.reason or ("unknown" if step.dispatched else "rejected"),
                "unknown": step.dispatched, "ms": step.ms, **step.receipt}

    async def _peek(self, body):
        """Read-only Q&A only inside the currently authorized planning step."""
        task, hwnd = body.get("task"), body.get("hwnd")
        if (not isinstance(task, str) or not re.fullmatch("[a-f0-9]{32}", task)
                or type(hwnd) is not int or body.get("pixels", False) is not False):
            return {"state": "invalid"}
        step = self.active.get(task)
        if (step is None or step.retiring or step.busy or step.phase != "planning" or step.planner is not None
                or step._guide_pending is not None or step._guide_confirmed is not None
                or not hasattr(step, "lease") or not hasattr(step, "window")
                or step.window.get("hwnd") != hwnd or step.interrupted()):
            return {"state": "unavailable"}
        step.busy = True

        def read_once(_):
            from .observation_privacy import sensitive
            desktop = step.desktop
            # When scoped approvals are enabled this must be the original receipt,
            # not a new approval or an unrelated foreground window.
            if desktop.scopes.enabled and step.observation_grant is None:
                raise ActionRejected("No existing observation receipt.", code="approval_unavailable")
            step.validate()
            if step.window.get("password") or sensitive([step.window.get("title"), step.window.get("process")]):
                raise ActionRejected("Sensitive window.", code="sensitive_window")
            verify_wgc = getattr(getattr(desktop, "observer", None), "_verify_wgc_protection", None)
            if callable(verify_wgc):
                try:
                    verify_wgc(step.window, foreground=True)
                except WindowsObservationError as error:
                    if error.code == "sensitive_window":
                        raise ActionRejected("Protected window.", code="sensitive_window") from error
            state = desktop.inspect_state(step.lease, maximum=40, depth=5, include_document_text=True)
            step.validate()
            window = state["window"]
            if window_identity(window) != window_identity(step.window) or window.get("password") or sensitive([window.get("title"), window.get("process")]):
                raise ActionRejected("The authorized window changed.", code="window_changed")
            raw_elements = state.get("elements") or []
            for element in raw_elements:
                if isinstance(element, dict) and (element.get("password") or sensitive(element)):
                    raise ActionRejected("Sensitive window.", code="sensitive_window")
            raw_doc = state.get("document_text")
            if isinstance(raw_doc, str) and raw_doc.strip():
                if sensitive(raw_doc):
                    raise ActionRejected("Sensitive window.", code="sensitive_window")
                visible_text = sanitize_subtitle(raw_doc, max_chars=2000)
            else:
                visible_text = ""
            controls = []
            for index, element in enumerate(raw_elements[:40]):
                item = {"element_ref": f"p{index}", "name": str(element.get("name") or "")[:128],
                        "role": element.get("control_type")}
                if isinstance(element.get("rect"), (list, tuple)) and len(element["rect"]) == 4:
                    item["rect"] = [int(v) for v in element["rect"]]
                controls.append(item)
            step.validate()
            view = {"title": sanitize_subtitle(str(window.get("title") or ""), max_chars=256), "controls": controls}
            if visible_text:
                view["visible_text"] = visible_text
            return {"state": "peeked", "view": view}

        try:
            reply = await self.controls.run("text_bar_peek", "L0", step.run, read_once, None,
                                            transport=step.owner, session_key=step.owner, agent_id=step.owner)
            if self.active.get(task) is not step or step.interrupted():
                return {"state": "unavailable"}
            if step.observation_grant is not None and not step.desktop.scopes.valid(step.observation_grant):
                return {"state": "unavailable"}
            return reply
        except ExecutionError:
            return {"state": "unavailable"}
        except asyncio.CancelledError:
            step.cancel("stopped")
            if self.controls.active is not None:
                await asyncio.gather(asyncio.shield(self.controls.active), return_exceptions=True)
            raise
        finally:
            step.busy = False
            if step.interrupted():
                self.finish(task, step)
