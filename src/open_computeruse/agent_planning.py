"""Pair a local stdio connection with the bar without giving it an input or approval API."""

import re
import secrets
import time


class PlannerConnection:
    def __init__(self):
        self.code = secrets.token_hex(6)
        self.expires = time.monotonic() + 3600
        self.request = None
        self.frame = None
        self.result = None

    def bind(self, step, instruction):
        if self.frame or not isinstance(instruction, str) or not 1 <= len(instruction) <= 1200:
            return False
        step.planner = self
        step.instruction = instruction
        self.frame = step
        self.request = None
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
            return {"state": "request", "instruction": self.request[0]} if self.request else {"state": "idle"}
        if op == "decline":
            self.request = None
            return {"state": "declined"}
        if op == "request":
            text = body.get("instruction")
            if self.frame or self.request:
                return {"state": "busy"}
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000 or not text.isprintable():
                return {"state": "invalid"}
            self.request = (text, time.monotonic() + 90)
            return {"state": "queued", "requires_user_start": True}
        if op == "receipt" and self.result and self.result[0] == body.get("snapshot"):
            return self.result[1]

        step = self.frame
        if not step or not step.view:
            return {"state": "pending" if op == "collect" else "expired"}
        if step.interrupted():
            return {"state": step.reason}
        if op == "collect" and not step.collected:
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
