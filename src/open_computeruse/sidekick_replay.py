"""Local-only task replay storage for Sidekick Mode.

No network imports and no MCP tool exposure: screenshots stay strictly on this
machine and are pruned automatically by the configured retention window.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import time
import queue
import threading
import logging

from .state_migration import get_cached_state_dir
from .subtitle_filter import sanitize_replay

_TASK_ID_RE = re.compile(r"^[0-9]{8}_[0-9]{6}_[a-f0-9]{8}$")
_SHOT_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+\.jpg$")


def default_replay_dir() -> Path:
    override = os.environ.get("OPEN_COMPUTERUSE_STATE_DIR") or os.environ.get("GEMINI_MCP_STATE_DIR")
    base = Path(override) if override else get_cached_state_dir().active_dir
    return base / "sidekick-replay"


def is_valid_task_id(task_id: str | None) -> bool:
    return isinstance(task_id, str) and bool(_TASK_ID_RE.fullmatch(task_id))


def new_task_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{stamp}_{secrets.token_hex(4)}"


_ACTION_HIDDEN = "[action hidden]"
_KEYBOARD_HIDDEN = "[keyboard input hidden]"
_ELEMENT_SELECTED = "[element selected]"
_SEMANTIC_INVOKED = "[semantic button requested]"
_ACTION_SUMMARIES = {_ACTION_HIDDEN, _KEYBOARD_HIDDEN, _ELEMENT_SELECTED, _SEMANTIC_INVOKED}


def _action_unique_pairs(pairs):
    decoded = dict(pairs)
    if len(decoded) != len(pairs):
        raise ValueError("Duplicate replay action keys")
    return decoded


def _reject_action_constant(_value):
    raise ValueError("Non-JSON replay action constant")


def sanitize_replay_action(action: str) -> str:
    """Project a strict candidate into safe, non-executable replay metadata.

    Never copy a raw or decoded string from a candidate into the replay. Even
    valid element references are opaque, and legacy free-form rows are hidden.
    Only numeric shapes from the supported action schema are reconstructed.
    """
    if not isinstance(action, str) or not action:
        return ""
    if action in _ACTION_SUMMARIES:
        return action
    if len(action) > 1024:
        return _ACTION_HIDDEN
    try:
        decoded = json.loads(action, object_pairs_hook=_action_unique_pairs,
                             parse_constant=_reject_action_constant)
    except (ValueError, TypeError, RecursionError):
        return _ACTION_HIDDEN
    if type(decoded) is not dict or len(decoded) != 1:
        return _ACTION_HIDDEN
    key, value = next(iter(decoded.items()))
    if key in {"type", "key"} and isinstance(value, str):
        return _KEYBOARD_HIDDEN
    if key == "element_ref" and isinstance(value, str) and value:
        return _ELEMENT_SELECTED
    if key == "invoke_element_ref" and isinstance(value, str) and value:
        return _SEMANTIC_INVOKED
    if key == "scroll" and type(value) is int and -20 <= value <= 20 and value != 0:
        return json.dumps({"scroll": value}, separators=(",", ":"))
    if key in {"click", "drag"} and type(value) is list:
        size = 2 if key == "click" else 4
        if len(value) == size and all(type(n) is int and 0 <= n <= 1000 for n in value):
            return json.dumps({key: value}, separators=(",", ":"))
    return _ACTION_HIDDEN


_images = queue.Queue(maxsize=8)
_writer_lock = threading.Lock()
_writer = None


def _write_images():
    while True:
        store, args, kwargs = _images.get()
        try:
            store.save_screenshot_file(*args, **kwargs)
        except Exception:
            logging.getLogger(__name__).warning("Optional replay image write failed")
        finally:
            del store, args, kwargs
            _images.task_done()


class TaskReplayStore:
    """Thread-safe-by-atomic-write local replay store."""

    def __init__(self, root_dir: Path | None = None) -> None:
        self._root_override = Path(root_dir) if root_dir is not None else None

    def root(self) -> Path:
        return self._root_override if self._root_override is not None else default_replay_dir()

    def _task_dir(self, task_id: str) -> Path:
        if not is_valid_task_id(task_id):
            raise ValueError("Invalid replay task_id")
        root = self.root().resolve()
        candidate = (root / task_id).resolve()
        if candidate.parent != root:
            raise ValueError("Replay path traversal rejected")
        return candidate

    def start_task(self, task_id: str, goal: str) -> dict:
        folder = self._task_dir(task_id)
        folder.mkdir(parents=True, exist_ok=True)
        meta = {
            "TaskId": task_id,
            "Goal": sanitize_replay(goal or "", max_chars=200),
            "StartedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "FinishedAt": "",
            "Status": "running",
            "StepCount": 0,
            "StartedEpoch": time.time(),
        }
        self._write_meta(folder, meta)
        return meta

    def enqueue_screenshot(self, task_id, step_index, image_bytes, suffix="", *, attempt_id=None):
        global _writer
        if not is_valid_task_id(task_id) or suffix not in ("", "zoom"):
            raise ValueError("Invalid replay image")
        nonce = secrets.token_hex(6)
        with _writer_lock:
            if _writer is None:
                _writer = threading.Thread(target=_write_images, daemon=True, name="replay-images")
                _writer.start()
        try:
            _images.put_nowait((self, (task_id, step_index, bytes(image_bytes), suffix),
                                {"attempt_id": attempt_id, "_nonce": nonce}))
        except queue.Full:
            logging.getLogger(__name__).warning("Optional replay image queue full")
            return ""
        return f"step_{max(1, int(step_index)):03d}_{nonce}{('_' + suffix) if suffix else ''}.jpg"

    def save_screenshot_file(self, task_id: str, step_index: int, image_bytes: bytes,
                             suffix: str = "", *, attempt_id: str | None = None, _nonce: str | None = None) -> str:
        """Publish one immutable existing replay image with its own attempt index.

        The index is written before the image so a lost response never leaves a
        published JPEG without an association. It denotes image capture only,
        not an executed/completed action. No previous recording is examined.
        """
        folder = self._task_dir(task_id)
        folder.mkdir(parents=True, exist_ok=True)
        idx = max(1, int(step_index))
        if suffix not in ("", "zoom"):
            raise ValueError("Invalid screenshot role")
        role = "zoom" if suffix else "feedback"
        attempt = secrets.token_hex(8) if attempt_id is None else attempt_id
        if not isinstance(attempt, str) or not re.fullmatch(r"[a-f0-9]{16}", attempt):
            raise ValueError("Invalid screenshot attempt")
        from io import BytesIO
        from PIL import Image

        with Image.open(BytesIO(image_bytes)) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((1280, 1280))
            buf = BytesIO()
            rgb.save(buf, format="JPEG", quality=76)

        # Exclusive reservation and non-overwriting publication. The metadata
        # remains attached to the exact unique image, even when a retry uses
        # the same displayed step number or capture role.
        if _nonce is not None and not re.fullmatch(r"[a-f0-9]{12}", _nonce):
            raise ValueError("Invalid replay nonce")
        for _ in range(1 if _nonce else 8):
            name = f"step_{idx:03d}_{_nonce or secrets.token_hex(6)}{('_' + suffix) if suffix else ''}.jpg"
            dest = folder / name
            index = folder / (name + ".json")
            if dest.exists():
                continue
            try:
                index_file = index.open("x", encoding="utf-8")
            except FileExistsError:
                continue
            tmp = folder / (name + ".tmp")
            temp_owned = False
            published = False
            try:
                with index_file:
                    json.dump({"Attempt": attempt, "Step": idx, "Role": role, "Screenshot": name}, index_file)
                    index_file.flush()
                    os.fsync(index_file.fileno())
                with tmp.open("xb") as image_file:
                    temp_owned = True
                    image_file.write(buf.getvalue())
                # Windows rename refuses an existing destination. POSIX link
                # likewise fails rather than replacing an existing recording.
                if os.name == "nt":
                    os.rename(tmp, dest)
                else:
                    os.link(tmp, dest)
                published = True
                return name
            finally:
                if temp_owned:
                    tmp.unlink(missing_ok=True)
                if not published:
                    index.unlink(missing_ok=True)
        raise FileExistsError("Replay screenshot reservation unavailable")

    def record_step(
        self,
        task_id: str,
        step_index: int,
        subtitle: str,
        action: str,
        status: str,
        evidence: str,
        screenshot: str = "",
        rescued: bool = False,
    ) -> dict:
        folder = self._task_dir(task_id)
        folder.mkdir(parents=True, exist_ok=True)
        if screenshot and not _SHOT_NAME_RE.fullmatch(screenshot):
            screenshot = ""
        entry = {
            "Step": int(step_index),
            "Time": datetime.now().strftime("%H:%M:%S"),
            "Subtitle": sanitize_replay(subtitle or "", max_chars=240),
            "Action": sanitize_replay_action(action or ""),
            "Status": sanitize_replay(status or "", max_chars=40),
            "Evidence": sanitize_replay(evidence or "", max_chars=240),
            "Screenshot": screenshot,
            "Rescued": bool(rescued),
        }
        steps_file = folder / "steps.jsonl"
        with steps_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        meta = self._read_meta(folder)
        if meta is not None:
            meta["StepCount"] = max(int(meta.get("StepCount", 0)) + 1, int(step_index))
            self._write_meta(folder, meta)
        return entry

    def finish_task(self, task_id: str, status: str) -> dict | None:
        folder = self._task_dir(task_id)
        meta = self._read_meta(folder)
        if meta is None:
            return None
        meta["Status"] = sanitize_replay(status or "finished", max_chars=40)
        meta["FinishedAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._write_meta(folder, meta)
        return meta

    def list_tasks(self, limit: int = 50) -> list[dict]:
        root = self.root()
        if not root.is_dir():
            return []
        items: list[dict] = []
        for child in root.iterdir():
            if not child.is_dir() or not is_valid_task_id(child.name):
                continue
            meta = self._read_meta(child)
            if meta is not None:
                items.append(meta)
        items.sort(key=lambda m: str(m.get("TaskId", "")), reverse=True)
        return items[: max(1, int(limit))]

    def get_task(self, task_id: str) -> dict | None:
        folder = self._task_dir(task_id)
        meta = self._read_meta(folder)
        if meta is None:
            return None
        steps: list[dict] = []
        steps_file = folder / "steps.jsonl"
        if steps_file.is_file():
            for line in steps_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                    if isinstance(record, dict):
                        for key in ("Subtitle", "Action", "Evidence", "Status", "Time"):
                            record[key] = sanitize_replay_action(record.get(key, "")) if key == "Action" else sanitize_replay(record.get(key, ""), max_chars=40 if key in {"Status","Time"} else 240)
                        steps.append(record)
                except ValueError:
                    continue
        return {"meta": meta, "steps": steps}

    def delete_task(self, task_id: str) -> bool:
        folder = self._task_dir(task_id)
        if not folder.is_dir():
            return False
        shutil.rmtree(folder, ignore_errors=True)
        return not folder.exists()

    def prune_expired(self, retention_days: int) -> int:
        days = max(1, min(90, int(retention_days)))
        root = self.root()
        if not root.is_dir():
            return 0
        cutoff = time.time() - days * 86400.0
        removed = 0
        for child in list(root.iterdir()):
            if not child.is_dir() or not is_valid_task_id(child.name):
                continue
            meta = self._read_meta(child)
            ts = float(meta.get("StartedEpoch", 0)) if meta else 0.0
            if ts <= 0:
                try:
                    ts = child.stat().st_mtime
                except OSError:
                    continue
            if ts < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                if not child.exists():
                    removed += 1
        return removed

    @staticmethod
    def _read_meta(folder: Path) -> dict | None:
        path = folder / "meta.json"
        if not path.is_file():
            return None
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                return None
            for key in ("Goal", "Status", "StartedAt", "FinishedAt"):
                meta[key] = sanitize_replay(meta.get(key, ""), max_chars=200 if key=="Goal" else 40)
            return meta
        except (OSError, ValueError):
            return None

    @staticmethod
    def _write_meta(folder: Path, meta: dict) -> None:
        path = folder / "meta.json"
        tmp = folder / f".meta.{secrets.token_hex(4)}.tmp"
        tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
