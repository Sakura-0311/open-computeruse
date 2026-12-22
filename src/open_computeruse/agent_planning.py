"""Pair a local stdio connection with the bar without giving it an input or approval API."""

import re
import secrets
import time


class PlannerConnection:
    def __init__(self):
        self.code = secrets.token_hex(6)
        self.expires = time.monotonic() + 3600
        self.request = None
        self.last_declined_id = None
        self.frame = None
        self.result = None

    def matches_request(self, request_id):
        return (isinstance(request_id, str) and self.request is not None
                and self.request[1] > time.monotonic() and self.request[2] == request_id)

    def bind(self, step, instruction, request_id=None):
        if self.frame or not isinstance(instruction, str) or not 1 <= len(instruction) <= 1200:
            return False
        if request_id is not None:
            if not self.matches_request(request_id):
                return False
            self.request = None
        step.planner = self
        step.instruction = instruction
        self.frame = step
        return True

    def complete(self, step):
        if self.frame is step:
            self.result = (getattr(step, "snapshot", None), step.response or {
                "state": step.reason or ("unknown" if step.dispatched else "rejected"),
                "unknown": step.dispatched,
            })
            self.frame = None

    def handle(self, op, body):
        if op == "connect":
            self.expires = time.monotonic() + 3600
            return {"state": "connected", "code": self.code}
        if self.request and self.request[1] <= time.monotonic():
            self.request = None
        if op == "inbox":
            return ({"state": "request", "instruction": self.request[0], "request_id": self.request[2]}
                    if self.request else {"state": "idle"})
        if op == "decline":
            request_id = body.get("request_id")
            if not isinstance(request_id, str) or not request_id:
                return {"state": "stale"}
            if request_id == self.last_declined_id:
                return {"state": "declined", "request_id": request_id}
            if not self.matches_request(request_id):
                return {"state": "stale"}
            self.request = None
            self.last_declined_id = request_id
            return {"state": "declined", "request_id": request_id}
        if op == "request":
            text = body.get("instruction")
            if self.frame or self.request:
                return {"state": "busy"}
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000 or not text.isprintable():
                return {"state": "invalid"}
            self.request = (text, time.monotonic() + 90, secrets.token_hex(16))
            return {"state": "queued", "requires_user_start": True}
        if op == "receipt" and self.result and self.result[0] == body.get("snapshot"):
            return self.result[1]

        step = self.frame
        if not step or not step.view:
            return {"state": "pending" if op == "collect" else "expired"}
        if getattr(step, "retiring", False):
            return {"state": "unknown", "unknown": True}
        if step.interrupted():
            return {"state": step.reason}
        if op == "collect" and not step.collected:
            # The paired agent must not receive an observation of a window that
            # has recycled or changed during the IPC/model handoff.
            pin = getattr(step, "target_identity", None)
            if pin is not None:
                try:
                    fresh = pin.matches(step.desktop.observer.foreground_window(require_complete_identity=True))
                except Exception:
                    fresh = False
                if not fresh:
                    step.cancel("stale")
                    return {"state": "stale"}
            step.collected = True
            return {"state": "planning", "instruction": step.instruction, "snapshot": step.snapshot, **step.view}
        if not step.collected or body.get("snapshot") != step.snapshot:
            return {"state": "expired"}
        if op == "receipt":
            return {"state": "pending"}
        raw = body.get("candidate")
        if op == "propose" and not step.busy and step.candidate is None and isinstance(raw, str) and len(raw) <= 1024:
            step.candidate = raw
            return {"state": "submitted"}
        return {"state": "rejected"}


class LocalPlanners:
    def __init__(self):
        self.connections = {}

    def lookup(self, code):
        return next((c for c in self.connections.values() if c.code == code and c.expires > time.monotonic()), None)

    def handle(self, op, body):
        if op in {"inbox", "decline"}:
            connection = self.lookup(body.get("code"))
        else:
            secret = body.get("secret")
            if not isinstance(secret, str) or not re.fullmatch("[a-f0-9]{64}", secret):
                return {"state": "invalid"}
            self.connections = {s: c for s, c in self.connections.items() if c.expires > time.monotonic()}
            connection = self.connections.get(secret)
            if not connection and op == "connect" and len(self.connections) < 32:
                connection = self.connections[secret] = PlannerConnection()
        return connection.handle(op, body) if connection else {"state": "unpaired"}
