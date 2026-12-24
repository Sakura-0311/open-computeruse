"""Pair a local stdio connection with the bar without giving it an input or approval API."""

from contextlib import nullcontext
import re
import secrets
import time
import threading


PAIRING_TTL = 3600


class PlannerConnection:
    def __init__(self):
        self.code = secrets.token_hex(6)
        self.expires = time.monotonic() + PAIRING_TTL
        self.generation = secrets.token_hex(16)
        self.revoked = False
        self._lock = threading.RLock()
        self.request = None
        self.last_declined_id = None
        self.frame = None
        self.result = None

    def active(self):
        return not self.revoked and time.monotonic() < self.expires

    def valid_for(self, step):
        # Called inside the Step delivery gate. The revoke flag is set before
        # the revoker waits for that gate, so no later delivery may start.
        return self.active() and self.frame is step

    def detach(self):
        with self._lock:
            self.revoked = True  # Disable admission before waiting for input barrier.
            step = self.frame
            self.request = self.last_declined_id = self.result = self.frame = None
            return step

    @staticmethod
    def cancel_detached(step):
        # Neither the registry nor planner lock may be held while waiting on
        # Step.gate. Retirement can complete the planner while owning that gate.
        if step is not None:
            step.cancel("disconnected")
        return {"state": "revoked", "unknown": bool(getattr(step, "dispatched", False))}

    def revoke(self):
        return self.cancel_detached(self.detach())

    def matches_request(self, request_id):
        with self._lock:
            return (self.active() and isinstance(request_id, str) and self.request is not None
                    and self.request[1] > time.monotonic() and self.request[2] == request_id)

    def bind(self, step, instruction, request_id=None):
        with self._lock:
            if not self.active() or self.frame or not isinstance(instruction, str) or not 1 <= len(instruction) <= 1200:
                return False
            if request_id is not None:
                if not self.matches_request(request_id):
                    return False
                self.request = None
            self.result = None  # The preceding frame's receipt cannot outlive a new frame.
            step.planner = self
            step.instruction = instruction
            self.frame = step
            return True

    def complete(self, step):
        with self._lock:
            if self.frame is step:
                self.result = (getattr(step, "snapshot", None), step.response or {
                    "state": step.reason or ("unknown" if step.dispatched else "rejected"),
                    "unknown": step.dispatched,
                }) if self.active() else None
                self.frame = None

    def handle(self, op, body):
        with self._lock:
            expired = not self.active()
            if not expired:
                reply = self._metadata_reply(op, body)
                if reply is not None:
                    return reply
                step = self.frame
        if expired:
            self.revoke()
            return {"state": "unpaired"}
        if not step:
            return {"state": "pending" if op == "collect" else "expired"}
        # Acquire the Step gate before any planner lock. The pin check may be
        # slow; revoke can detach meanwhile, so recheck after it before publish.
        with getattr(step, "gate", nullcontext()):
            if not self.valid_for(step):
                return {"state": "unpaired"}
            if not step.view:
                return {"state": "pending" if op == "collect" else "expired"}
            if getattr(step, "retiring", False):
                return {"state": "unknown", "unknown": True}
            if step.interrupted():
                return {"state": step.reason, "unknown": bool(getattr(step, "dispatched", False))}
            if op == "collect" and not step.collected:
                pin = getattr(step, "target_identity", None)
                if pin is not None:
                    try:
                        fresh = pin.matches(step.desktop.observer.foreground_window(require_complete_identity=True))
                    except Exception:
                        fresh = False
                    if not fresh:
                        step.cancel("stale")
                        return {"state": "stale"}
            if step.interrupted():
                return {"state": step.reason, "unknown": bool(getattr(step, "dispatched", False))}
            with self._lock:
                if not self.valid_for(step):
                    return {"state": "unpaired"}
                return self._frame_reply(step, op, body)

    def _metadata_reply(self, op, body):
        if op == "connect":
            # Preserve the code only for its original, still-live session.
            # Renewal is explicit and requires that session's generation; a
            # replay of the initial connect cannot extend the deadline.
            claimed = body.get("generation")
            if claimed is not None:
                if claimed != self.generation:
                    return {"state": "unpaired"}
                self.expires = time.monotonic() + PAIRING_TTL
            return {"state": "connected", "code": self.code, "generation": self.generation}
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
        if (op == "receipt" and self.result and isinstance(body.get("snapshot"), str)
                and self.result[0] == body["snapshot"]):
            return self.result[1]

        return None

    def _frame_reply(self, step, op, body):
        if op == "collect" and not step.collected:
            step.collected = True
            return {"state": "planning", "instruction": step.instruction, "snapshot": step.snapshot, **step.view}
        if not self.valid_for(step) or not step.collected or body.get("snapshot") != step.snapshot:
            return {"state": "expired"}
        if op == "receipt":
            return {"state": "pending"}
        raw = body.get("candidate")
        if op == "propose" and not step.busy and step.candidate is None and isinstance(raw, str) and 1 <= len(raw) <= 1024:
            step.candidate = raw
            return {"state": "submitted"}
        return {"state": "rejected"}


class LocalPlanners:
    def __init__(self):
        self.connections = {}
        self._lock = threading.RLock()

    def _prune_locked(self):
        frames = []
        for secret, connection in list(self.connections.items()):
            if not connection.active():
                frames.append(connection.detach())
                del self.connections[secret]
        return frames

    def _lookup_locked(self, code):
        if not isinstance(code, str) or not re.fullmatch("[a-f0-9]{12}", code):
            return None, None
        return next(((secret, c) for secret, c in self.connections.items() if c.code == code), (None, None))

    def lookup(self, code):
        with self._lock:
            frames = self._prune_locked()
            _, connection = self._lookup_locked(code)
        for frame in frames:
            PlannerConnection.cancel_detached(frame)
        return connection

    def handle(self, op, body):
        revoked = False
        invalid = False
        detached = None
        with self._lock:
            frames = self._prune_locked()
            if op in {"inbox", "decline", "revoke"}:
                secret, connection = self._lookup_locked(body.get("code"))
            else:
                secret = body.get("secret")
                invalid = not isinstance(secret, str) or not re.fullmatch("[a-f0-9]{64}", secret)
                connection = None if invalid else self.connections.get(secret)
                if (not invalid and not connection and op == "connect"
                        and body.get("generation") is None and len(self.connections) < 32):
                    connection = self.connections[secret] = PlannerConnection()
                if connection and op != "connect" and body.get("generation") != connection.generation:
                    connection = None
            if connection and op in {"revoke", "disconnect"}:
                detached = connection.detach()
                del self.connections[secret]
                revoked = True
        for frame in frames:
            PlannerConnection.cancel_detached(frame)
        if revoked:
            return PlannerConnection.cancel_detached(detached)
        if invalid:
            return {"state": "invalid"}
        return connection.handle(op, body) if connection else {"state": "unpaired"}
