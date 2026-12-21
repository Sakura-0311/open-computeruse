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

from .state_migration import get_cached_state_dir
from .subtitle_filter import sanitize_subtitle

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
            "Goal": sanitize_subtitle(goal or "", max_chars=200),
            "StartedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "FinishedAt": "",
            "Status": "running",
            "StepCount": 0,
            "StartedEpoch": time.time(),
        }
        self._write_meta(folder, meta)
        return meta

    def save_screenshot_file(self, task_id: str, step_index: int, image_bytes: bytes, suffix: str = "") -> str:
        """Encode and store a local replay JPEG; never included in outbound payloads."""
        folder = self._task_dir(task_id)
        folder.mkdir(parents=True, exist_ok=True)
        idx = max(1, int(step_index))
        clean_suffix = re.sub(r"[^A-Za-z0-9_-]", "", suffix or "")[:16]
        name = f"step_{idx:03d}{('_' + clean_suffix) if clean_suffix else ''}.jpg"
        if not _SHOT_NAME_RE.fullmatch(name):
            raise ValueError("Invalid screenshot filename")
        from io import BytesIO
        from PIL import Image

        with Image.open(BytesIO(image_bytes)) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((1280, 1280))
            buf = BytesIO()
            rgb.save(buf, format="JPEG", quality=76)
        dest = folder / name
        tmp = folder / f".{name}.{secrets.token_hex(4)}.tmp"
        tmp.write_bytes(buf.getvalue())
        os.replace(tmp, dest)
        return name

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
            "Subtitle": sanitize_subtitle(subtitle or "", max_chars=240),
            "Action": sanitize_subtitle(action or "", max_chars=240),
            "Status": sanitize_subtitle(status or "", max_chars=40),
            "Evidence": sanitize_subtitle(evidence or "", max_chars=240),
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
        meta["Status"] = sanitize_subtitle(status or "finished", max_chars=40)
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
                    steps.append(json.loads(line))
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
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    @staticmethod
    def _write_meta(folder: Path, meta: dict) -> None:
        path = folder / "meta.json"
        tmp = folder / f".meta.{secrets.token_hex(4)}.tmp"
        tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
