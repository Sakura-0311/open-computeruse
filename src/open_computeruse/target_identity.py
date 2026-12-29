"""Locally selected native window identity required by Sidekick's pinned observe."""
from dataclasses import dataclass
import hashlib
import json
import re


@dataclass(frozen=True, slots=True)
class PinnedTarget:
    hwnd: int
    pid: int
    thread_id: int
    process_started: int
    class_name: str
    title_sha256: str

    @classmethod
    def parse(cls, value, hwnd):
        """Strict wire format. FILETIME is decimal text to avoid JSON number rounding."""
        if not isinstance(value, dict) or set(value) != {"hwnd", "pid", "thread_id", "process_started", "class_name", "title_sha256"}:
            return None
        if type(hwnd) is not int or not 0 < hwnd < 2**63 or type(value["hwnd"]) is not int or value["hwnd"] != hwnd:
            return None
        if any(type(value[key]) is not int or not 0 < value[key] < 2**32 for key in ("pid", "thread_id")):
            return None
        started = value["process_started"]
        if not isinstance(started, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", started) or int(started) >= 2**63:
            return None
        class_name = value["class_name"]
        title_hash = value["title_sha256"]
        if not _bounded_text(class_name, 127) or "\x00" in class_name or not isinstance(title_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", title_hash):
            return None
        return cls(hwnd, value["pid"], value["thread_id"], int(started), class_name, title_hash)

    def matches(self, window, *, exact_title=True):
        if not isinstance(window, dict):
            return False
        for key in ("hwnd", "pid", "thread_id", "process_started"):
            if type(window.get(key)) is not int or window[key] != getattr(self, key):
                return False
        title_hash = _title_hash(window.get("title"))
        return window.get("class_name") == self.class_name and title_hash is not None and (not exact_title or title_hash == self.title_sha256)

    @classmethod
    def wire_from_window(cls, window):
        """Used only by the disposable native manual QA fixtures."""
        identity = {key: window[key] for key in ("hwnd", "pid", "thread_id", "class_name")}
        identity["title_sha256"] = _title_hash(window["title"])
        identity["process_started"] = str(window["process_started"])
        if cls.parse(identity, window["hwnd"]) is None:
            raise ValueError("Invalid native test fixture window identity.")
        return identity


TEXT_STEP_LIMIT = 4096
PINNED_OBSERVE_LIMIT = 16 * 1024

class TextStepTooLarge(ValueError):
    pass


def _bounded_text(value, max_units):
    try:
        return isinstance(value, str) and bool(value.strip()) and len(value.encode("utf-16-le")) // 2 <= max_units
    except UnicodeError:
        return False


def _title_hash(value):
    if not _bounded_text(value, 256) or "\x00" in value:
        return None
    return hashlib.sha256(value.encode("utf-16-le")).hexdigest()


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("Non-JSON number")


def parse_text_step_payload(raw):
    """Only pinned observe can use the larger local admin request budget."""
    if len(raw) > PINNED_OBSERVE_LIMIT:
        raise TextStepTooLarge()
    command = json.loads(raw, object_pairs_hook=_unique_fields, parse_constant=_reject_constant)
    if not isinstance(command, dict):
        raise ValueError("Text step must be a JSON object")
    if len(raw) > TEXT_STEP_LIMIT and command.get("op") != "observe_pinned":
        raise TextStepTooLarge()
    return command


def parse_pinned_observe(command):
    """Admission-level field bounds independently of the raw JSON size."""
    if command.get("op")!="observe_pinned" or not isinstance(command.get("task"),str) or not re.fullmatch(r"[a-f0-9]{32}",command["task"]) or type(command.get("pixels")) is not bool:
        return None
    if set(command) - {"op", "task", "hwnd", "pixels", "target_identity", "capsule_hwnd", "planner_id", "direct_revision", "desktop_session_id", "image_revision", "takeover_pause", "confirm_mode", "guide_required", "replay_task_id", "replay_step_index", "code", "instruction", "request_id"}:
        return None
    if "image_revision" in command and (command.get("pixels") is not True or "code" in command
            or not isinstance(command["image_revision"], str) or not re.fullmatch("[a-f0-9]{32}", command["image_revision"])):
        return None
    if "desktop_session_id" in command and ("direct_revision" not in command
            or not isinstance(command["desktop_session_id"], str)
            or not re.fullmatch("[a-f0-9]{32}", command["desktop_session_id"])):
        return None
    if "direct_revision" in command and (
            not isinstance(command["direct_revision"], str) or not re.fullmatch("[a-f0-9]{32}", command["direct_revision"])
            or command.get("guide_required") is not False or (command.get("pixels") is not False and "image_revision" not in command)
            or "code" in command or not command.get("capsule_hwnd")):
        return None
    for key in ("pixels", "takeover_pause", "guide_required"):
        if key in command and type(command[key]) is not bool:
            return None
    if "capsule_hwnd" in command and (type(command["capsule_hwnd"]) is not int or not 0 < command["capsule_hwnd"] < 2**63):
        return None
    if "replay_step_index" in command and (type(command["replay_step_index"]) is not int or not 0 <= command["replay_step_index"] < 2**31):
        return None
    for key, max_units in (("planner_id",32),("code",12),("request_id",32),("replay_task_id",64)):
        if key in command and not _bounded_text(command[key], max_units):
            return None
    if "instruction" in command and ("code" not in command or not _bounded_text(command["instruction"],1200)):
        return None
    if "request_id" in command and "code" not in command:
        return None
    if "code" in command and "instruction" not in command:
        return None
    if "confirm_mode" in command and command["confirm_mode"] not in ("dialog","subtitle_bar"):
        return None
    return PinnedTarget.parse(command.get("target_identity"),command.get("hwnd"))
