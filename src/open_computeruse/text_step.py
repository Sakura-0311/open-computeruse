"""One foreground action for the local Windows text bar."""

import asyncio
import base64
import json
import re
import secrets
import threading
import time

from .agent_planning import LocalPlanners
from .bar_approval import BarApproval
from .core import ExecutionError, prepare_desktop_screenshot
from .desktop import ActionRejected, focus_identity, window_identity
from .foreground_guard import ForegroundGuard, current_step
from .windows import WindowsObservationError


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
    def __init__(self, controls, pixels):
        self.controls = controls
        self.desktop = controls.desktop
        self.owner = "bar:" + secrets.token_hex(16)
        self.pixels = pixels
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
        self.approval = None
        self.by_ref = False

    def dialog(self, hwnd):
        if self.monitor:
            self.monitor.dialog = hwnd
        self.phase = "waiting" if hwnd else ("executing" if self.locked else "observing")

    def cancel(self, reason):
        with self.gate:
            if not self.reason or reason == "stopped":
                self.reason = reason

    def interrupted(self):
        now = time.monotonic()
        if self.controls.stopped.is_set() or self.controls.paused.is_set() or self.controls.cancelled.is_set():
            self.cancel("stopped")
        elif now - self.heartbeat > 4:
            self.cancel("disconnected")
        elif self.monitor and self.monitor.interrupted.is_set():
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
        if self.approval and not self.approval.allows():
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
        self.rect = meta["rect"]
        self.refs = saved.get("element_refs", {})
        view = {"controls": [{"element_ref": ref, "name": str(el.get("name") or "")[:128],
                              "role": el.get("control_type"), "focused": focus_identity(el) == self.focused}
                             for ref, el in self.refs.items()]}
        if self.pixels:
            jpeg, _ = prepare_desktop_screenshot(image, meta, "jpeg", 78, 960)
            view["jpeg"] = base64.b64encode(jpeg).decode("ascii")
        self.check()
        self.ms["observe"] = _elapsed(start)
        self.phase = "planning"
        self.plan_start = time.monotonic()
        self.view = view
        return {"state": self.phase, "snapshot": self.snapshot, "view": view}

    def act(self, candidate):
        self.ms["plan"] = _elapsed(self.plan_start)
        self.phase = "executing"
        start = time.monotonic()
        kind, target = parse_candidate(candidate, self.refs, self.pixels)
        self.validate()
        if kind == "element":
            self.by_ref = True
            self.desktop.click_element(self.lease, None, None, observation=self.snapshot, element_ref=target)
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
        self.ms["feedback"] = _elapsed(start)
        return {"state": "observed", "changed": image != self.before,
                "fresh": meta["observation"] != self.snapshot, "ms": self.ms}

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
        if not isinstance(task, str) or not re.fullmatch("[a-f0-9]{32}", task):
            return {"state": "invalid"}
        step = self.active.get(task)
        if op == "observe":
            if task in self.recent or step or len(self.active) >= 4:
                return {"state": "busy"}
            if type(body.get("hwnd")) is not int or type(body.get("pixels")) is not bool:
                return {"state": "invalid"}
            step = Step(self.controls, body["pixels"])
            generation = body.get("remember")
            if generation and not self.controls.desktop.approval_settings.scope_only:
                if not isinstance(generation, str) or not re.fullmatch("[a-f0-9]{32}", generation):
                    return {"state": "invalid"}
                step.approval = BarApproval(generation)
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
            return response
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
                keep = op == "observe"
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
