"""Numeric phase durations scoped to a single tool dispatch."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from time import perf_counter_ns


PHASES = frozenset({"policy_ms", "capture_ms", "uia_ms", "ocr_ms", "action_ms"})


@dataclass
class PhaseTiming:
    durations_ns: dict[str, int] = field(default_factory=dict)
    active: set[str] = field(default_factory=set)

    def milliseconds(self) -> dict[str, float]:
        return {phase: round(duration / 1_000_000, 3) for phase, duration in self.durations_ns.items()}


current_timing: ContextVar[PhaseTiming | None] = ContextVar("current_timing", default=None)


def timed(phase: str):
    if phase not in PHASES:
        raise ValueError("Unknown timing phase.")

    def decorate(function):
        @wraps(function)
        def measure(*args, **kwargs):
            timing = current_timing.get()
            if timing is None or phase in timing.active:
                return function(*args, **kwargs)
            timing.active.add(phase)
            started = perf_counter_ns()
            try:
                return function(*args, **kwargs)
            finally:
                timing.durations_ns[phase] = timing.durations_ns.get(phase, 0) + perf_counter_ns() - started
                timing.active.remove(phase)
        return measure
    return decorate


# Separate opt-in benchmark collector: never included in regular tool audit,
# response metadata, screenshots, or the existing aggregate capture_ms.
CAPTURE_WORKER_PHASES = frozenset({"wgc_acquisition", "wgc_start_to_close", "bgrx_conversion", "crop",
                                  "capture_resize", "capture_png_encode", "pillow_acquisition", "worker_service",
                                  "wgc_protection_pre", "wgc_protection_post"})
BACKGROUND_CHILD_PHASES = frozenset({"background_child_init", "background_child_request_read",
                                     "background_child_import", "background_child_provider",
                                     "background_child_commit_wait"})
BACKGROUND_PARENT_PHASES = frozenset({"background_start", "background_request_write", "background_ready_wait",
    "background_reply_wait", "background_commit_gate", "background_exit_wait", "background_retire"})
CAPTURE_PROFILE_PHASES = CAPTURE_WORKER_PHASES | BACKGROUND_CHILD_PHASES | BACKGROUND_PARENT_PHASES | frozenset({"worker_exchange", "ipc_request_write",
    "worker_reply_wait", "ipc_payload_read", "transport_resize", "transport_png_encode",
    "transport_webp_encode", "transport_jpeg_encode"})


@dataclass
class CaptureProfile:
    durations_ns: dict[str, int] = field(default_factory=dict)

    def record(self, phase, duration):
        if phase not in CAPTURE_PROFILE_PHASES or type(duration) is not int or not 0 <= duration <= 60_000_000_000:
            return  # Measurement failure must never affect capture execution.
        self.durations_ns[phase] = self.durations_ns.get(phase, 0) + duration

    def milliseconds(self):
        return {phase + "_ms": round(value / 1_000_000, 3) for phase, value in self.durations_ns.items()}


current_capture_profile: ContextVar[CaptureProfile | None] = ContextVar("capture_profile", default=None)


@contextmanager
def capture_profile():
    """Explicit benchmark/profile entry point, scoped to the calling request."""
    profile = CaptureProfile()
    token = current_capture_profile.set(profile)
    try:
        yield profile
    finally:
        current_capture_profile.reset(token)


@contextmanager
def capture_phase(phase, profile=None):
    profile = current_capture_profile.get() if profile is None else profile
    if profile is None:
        yield
        return
    started = perf_counter_ns()
    try:
        yield
    finally:
        profile.record(phase, perf_counter_ns() - started)
