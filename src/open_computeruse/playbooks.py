"""Local Playbook storage, parameterized template compiler, and redacted session trace buffer."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
import re
import secrets
import threading
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

PLAYBOOK_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_PARAM_REF_RE = re.compile(r"\{\{([a-zA-Z0-9_]{1,64})\}\}")
_RENDERABLE_FIELDS = ("text", "value", "url", "name", "automation_id", "selector", "window_hint")


from .remote_commit import remote_commit_guard


class PlaybookError(ValueError):
    """Structured error raised by Playbook validation, rendering, or storage."""

    def __init__(self, message: str, *, code: str = "PLAYBOOK_ERROR", details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def validate_playbook_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not PLAYBOOK_NAME_RE.fullmatch(cleaned):
        raise PlaybookError(
            f"Invalid playbook name {name!r}; must match ^[a-zA-Z0-9_-]{{1,64}}$.",
            code="PLAYBOOK_INVALID_NAME",
        )
    return cleaned


@dataclass
class _SessionTrace:
    target: str
    window_hint: str | None = None
    mode: str | None = None
    cdp_url: str | None = None
    tab_hint: str | None = None
    steps: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=50))
    temp_icons: dict[str, dict[str, Any]] = field(default_factory=dict)
    contains_sensitive_skipped: bool = False


class ActionTraceBuffer:
    """Bounded per-desktop_session ring buffer of recordable non-password actions."""

    def __init__(self, maxlen: int = 50) -> None:
        self._lock = threading.Lock()
        self._maxlen = maxlen
        self._sessions: dict[str, _SessionTrace] = {}
        self._hinted_sessions: set[str] = set()

    def record(
        self,
        desktop_session: str | None,
        *,
        target: str,
        step: dict[str, Any],
        window_hint: str | None = None,
        mode: str | None = None,
        cdp_url: str | None = None,
        tab_hint: str | None = None,
        is_password: bool = False,
        auto_icon: dict[str, Any] | None = None,
    ) -> bool:
        """Record a successful step unless it touches a password field."""
        if not desktop_session:
            return False
        with self._lock:
            trace = self._sessions.get(desktop_session)
            if trace is None or trace.target != target:
                trace = _SessionTrace(
                    target=target,
                    window_hint=window_hint,
                    mode=mode,
                    cdp_url=cdp_url,
                    tab_hint=tab_hint,
                    steps=deque(maxlen=self._maxlen),
                )
                self._sessions[desktop_session] = trace
            else:
                if window_hint and not trace.window_hint:
                    trace.window_hint = window_hint
                if mode:
                    trace.mode = mode
                if cdp_url:
                    trace.cdp_url = cdp_url
                if tab_hint:
                    trace.tab_hint = tab_hint

            if is_password:
                trace.contains_sensitive_skipped = True
                return False

            sanitized = {k: v for k, v in step.items() if v is not None}
            if auto_icon and auto_icon.get("icon_id"):
                icon_id = str(auto_icon["icon_id"])
                trace.temp_icons[icon_id] = dict(auto_icon)
                sanitized["_auto_icon_id"] = icon_id
            trace.steps.append(sanitized)
            return True

    def consume_playbook_hint(self, desktop_session: str | None, *, threshold: int = 5) -> str | None:
        """Return a one-time playbook discovery hint once a session reaches threshold valid steps."""
        if not desktop_session:
            return None
        with self._lock:
            if desktop_session in self._hinted_sessions:
                return None
            trace = self._sessions.get(desktop_session)
            if trace is None or len(trace.steps) < threshold:
                return None
            self._hinted_sessions.add(desktop_session)
            count = len(trace.steps)
            return (
                f"{count} valid steps recorded in session; "
                "call playbook(action='save', from_recent=true) to compile for zero-token replay."
            )

    def get_recent(self, desktop_session: str | None) -> tuple[str, str | None, list[dict[str, Any]], bool]:
        if not desktop_session:
            return "desktop", None, [], False
        with self._lock:
            trace = self._sessions.get(desktop_session)
            if trace is None:
                return "desktop", None, [], False
            cleaned_steps = [{k: v for k, v in s.items() if k != "_auto_icon_id"} for s in trace.steps]
            return trace.target, trace.window_hint, cleaned_steps, trace.contains_sensitive_skipped

    def get_recent_for_compile(
        self, desktop_session: str | None,
    ) -> tuple[str, str | None, list[dict[str, Any]], bool, dict[str, dict[str, Any]]]:
        if not desktop_session:
            return "desktop", None, [], False, {}
        with self._lock:
            trace = self._sessions.get(desktop_session)
            if trace is None:
                return "desktop", None, [], False, {}
            return (
                trace.target,
                trace.window_hint,
                [dict(s) for s in trace.steps],
                trace.contains_sensitive_skipped,
                {k: dict(v) for k, v in trace.temp_icons.items()},
            )

    def get_recent_metadata(self, desktop_session: str | None) -> dict[str, Any]:
        if not desktop_session:
            return {}
        with self._lock:
            trace = self._sessions.get(desktop_session)
            if trace is None:
                return {}
            return {
                "mode": trace.mode,
                "cdp_url": trace.cdp_url,
                "tab_hint": trace.tab_hint,
            }

    def clear_session(self, desktop_session: str | None) -> None:
        if not desktop_session:
            return
        with self._lock:
            self._sessions.pop(desktop_session, None)
            self._hinted_sessions.discard(desktop_session)


def promote_trace_icons(
    steps: list[dict[str, Any]],
    temp_icons: dict[str, dict[str, Any]],
    icon_store: Any,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Persist temporary auto-captured slices and promote coordinate clicks to click_icon.

    If saving an icon slice fails (e.g. read-only directory), keeps the original
    coordinate click step so no dangling icon_id reference is written to the playbook.
    """
    promoted_steps: list[dict[str, Any]] = []
    warnings: list[str] = []
    for raw in steps:
        step = dict(raw)
        auto_id = step.pop("_auto_icon_id", None)
        if step.get("action") == "click" and auto_id and auto_id in temp_icons and icon_store is not None:
            icon_data = temp_icons[auto_id]
            saved = icon_store.save(
                auto_id,
                icon_data["png_bytes"],
                metadata={
                    "width": icon_data.get("width"),
                    "height": icon_data.get("height"),
                    "offset_x": icon_data.get("offset_x", 0.0),
                    "offset_y": icon_data.get("offset_y", 0.0),
                    "gray_std": icon_data.get("gray_std"),
                    "auto_promoted": True,
                },
                raise_on_io_error=False,
            )
            if saved is not None:
                promoted: dict[str, Any] = {
                    "action": "click_icon",
                    "icon_id": auto_id,
                    "threshold": 0.85,
                }
                if step.get("button") and step["button"] != "left":
                    promoted["button"] = step["button"]
                if step.get("count") and step["count"] != 1:
                    promoted["count"] = step["count"]
                promoted_steps.append(promoted)
                continue
            warnings.append(f"Icon anchor {auto_id} could not be persisted; kept coordinate click step.")
        promoted_steps.append(step)
    return promoted_steps, warnings


def compile_steps_with_param_map(
    steps: list[dict[str, Any]],
    param_map: dict[str, str] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Replace literals using longest-first ordering and extract parameter definitions."""
    mapping = {
        str(k): str(v).strip()
        for k, v in (param_map or {}).items()
        if str(k) and str(v).strip()
    }
    # Longest-first replacement prevents shorter prefixes from corrupting longer paths or strings.
    ordered_literals = sorted(mapping.items(), key=lambda item: len(item[0]), reverse=True)
    for _, var_name in ordered_literals:
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,64}", var_name):
            raise PlaybookError(f"Invalid parameter name {var_name!r}.", code="PLAYBOOK_INVALID_PARAM")

    compiled: list[dict[str, Any]] = []
    discovered_params: dict[str, dict[str, Any]] = {}

    for step in steps:
        new_step = dict(step)
        for field_name in _RENDERABLE_FIELDS:
            val = new_step.get(field_name)
            if not isinstance(val, str):
                continue
            updated = val
            for literal, var_name in ordered_literals:
                if literal in updated:
                    updated = updated.replace(literal, f"{{{{{var_name}}}}}")
                    discovered_params.setdefault(var_name, {"name": var_name, "required": True, "default": None})
            for match in _PARAM_REF_RE.finditer(updated):
                var_name = match.group(1)
                discovered_params.setdefault(var_name, {"name": var_name, "required": True, "default": None})
            new_step[field_name] = updated
        compiled.append(new_step)

    return compiled, list(discovered_params.values())


def render_playbook_steps(
    playbook: dict[str, Any],
    params: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Validate required params and substitute {{var}} placeholders before touching desktop/browser."""
    provided = params if isinstance(params, dict) else {}
    param_defs = {
        item["name"]: item
        for item in (playbook.get("params") or ())
        if isinstance(item, dict) and item.get("name")
    }

    # Discover any {{var}} placeholders inside steps or window_hint even if omitted from param_defs.
    referenced_vars: set[str] = set()
    window_hint = playbook.get("window_hint")
    if isinstance(window_hint, str):
        referenced_vars.update(_PARAM_REF_RE.findall(window_hint))
    for step in playbook.get("steps") or ():
        for field_name in _RENDERABLE_FIELDS:
            val = step.get(field_name)
            if isinstance(val, str):
                referenced_vars.update(_PARAM_REF_RE.findall(val))

    resolved: dict[str, str] = {}
    missing: list[str] = []
    for var_name in sorted(set(param_defs.keys()) | referenced_vars):
        if var_name in provided and provided[var_name] is not None:
            resolved[var_name] = str(provided[var_name])
        else:
            pdef = param_defs.get(var_name)
            if pdef and pdef.get("default") is not None:
                resolved[var_name] = str(pdef["default"])
            elif pdef is None or pdef.get("required", True):
                missing.append(var_name)

    if missing:
        raise PlaybookError(
            f"Missing required playbook parameter(s): {', '.join(missing)}",
            code="PLAYBOOK_MISSING_PARAM",
            details={"missing_params": missing, "required_params": sorted(param_defs.keys() | referenced_vars)},
        )

    def subst(text: str) -> str:
        return _PARAM_REF_RE.sub(lambda m: resolved.get(m.group(1), m.group(0)), text)

    rendered_hint = subst(window_hint) if isinstance(window_hint, str) else window_hint
    rendered_steps: list[dict[str, Any]] = []
    for step in playbook.get("steps") or ():
        new_step = dict(step)
        for field_name in _RENDERABLE_FIELDS:
            val = new_step.get(field_name)
            if isinstance(val, str):
                new_step[field_name] = subst(val)
        rendered_steps.append(new_step)

    return rendered_steps, rendered_hint


class PlaybookStore:
    """Atomic JSON persistence for playbooks under <state.folder>/playbooks/."""

    def __init__(self, state_folder: Path) -> None:
        self.root = state_folder / "playbooks"
        self._lock = threading.Lock()

    def _path_for(self, name: str) -> Path:
        valid = validate_playbook_name(name)
        candidate = (self.root / f"{valid}.json").resolve()
        root_resolved = self.root.resolve()
        if candidate.parent != root_resolved:
            raise PlaybookError("Playbook path traversal rejected.", code="PLAYBOOK_INVALID_NAME")
        return candidate

    def list_playbooks(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        items: list[dict[str, Any]] = []
        with self._lock:
            for path in sorted(self.root.glob("*.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("name"):
                        items.append(data)
                except (OSError, UnicodeError, json.JSONDecodeError):
                    continue
        return items

    def get(self, name: str) -> dict[str, Any]:
        path = self._path_for(name)
        if not path.is_file():
            raise PlaybookError(f"Playbook {name!r} not found.", code="PLAYBOOK_NOT_FOUND")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise PlaybookError(f"Playbook {name!r} could not be read: {error}", code="PLAYBOOK_READ_ERROR") from error
        if not isinstance(data, dict):
            raise PlaybookError(f"Playbook {name!r} is malformed.", code="PLAYBOOK_READ_ERROR")
        return data

    def _atomic_write(self, path: Path, payload: dict[str, Any]) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.root / f".{path.stem}-{secrets.token_hex(6)}.tmp"
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, path)
        except OSError as error:
            raise PlaybookError(
                f"Failed to persist playbook {path.stem!r} (read-only or I/O error): {error}",
                code="PLAYBOOK_STORAGE_ERROR",
            ) from error

    def save(
        self,
        *,
        name: str,
        target: str,
        steps: list[dict[str, Any]],
        description: str = "",
        window_hint: str | None = None,
        params: list[dict[str, Any]] | None = None,
        mode: str | None = None,
        cdp_url: str | None = None,
        tab_hint: str | None = None,
    ) -> dict[str, Any]:
        valid_name = validate_playbook_name(name)
        if target not in {"desktop", "browser"}:
            raise PlaybookError("target must be 'desktop' or 'browser'.", code="PLAYBOOK_INVALID_TARGET")
        if not 1 <= len(steps) <= 50:
            raise PlaybookError("Playbook steps must contain between 1 and 50 steps.", code="PLAYBOOK_INVALID_STEPS")
        path = self._path_for(valid_name)
        now = _utc_now()
        with self._lock, remote_commit_guard():
            existing: dict[str, Any] | None = None
            if path.is_file():
                try:
                    existing = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError):
                    existing = None
            version = int(existing.get("version", 0)) + 1 if isinstance(existing, dict) else 1
            created_at = str(existing.get("created_at") or now) if isinstance(existing, dict) else now
            stats = (
                dict(existing.get("stats") or {})
                if isinstance(existing, dict) and isinstance(existing.get("stats"), dict)
                else {"run_count": 0, "success_count": 0, "avg_ms": 0.0}
            )
            record = {
                "name": valid_name,
                "description": str(description or "")[:240],
                "target": target,
                "window_hint": window_hint,
                **({"mode": mode} if mode else {}),
                **({"cdp_url": cdp_url} if cdp_url else {}),
                **({"tab_hint": tab_hint} if tab_hint else {}),
                "params": params if params is not None else [],
                "steps": steps,
                "version": version,
                "created_at": created_at,
                "updated_at": now,
                "stats": stats,
            }
            self._atomic_write(path, record)
            return record

    def patch_step(self, name: str, step_index: int, new_step: dict[str, Any]) -> dict[str, Any]:
        valid_name = validate_playbook_name(name)
        path = self._path_for(valid_name)
        with self._lock, remote_commit_guard():
            record = self.get(valid_name)
            steps = list(record.get("steps") or ())
            if not (0 <= step_index < len(steps)):
                raise PlaybookError(
                    f"step_index {step_index} out of range (0..{len(steps) - 1}).",
                    code="PLAYBOOK_INVALID_STEP_INDEX",
                )
            steps[step_index] = new_step
            record["steps"] = steps
            record["version"] = int(record.get("version", 1)) + 1
            record["updated_at"] = _utc_now()
            self._atomic_write(path, record)
            return record

    def record_run_stats(self, name: str, *, success: bool, elapsed_ms: float) -> None:
        """Update execution stats; degrade gracefully with a warning if storage is read-only."""
        try:
            valid_name = validate_playbook_name(name)
            path = self._path_for(valid_name)
            with self._lock:
                if not path.is_file():
                    return
                record = json.loads(path.read_text(encoding="utf-8"))
                stats = record.setdefault("stats", {"run_count": 0, "success_count": 0, "avg_ms": 0.0})
                prev_runs = int(stats.get("run_count", 0))
                prev_avg = float(stats.get("avg_ms", 0.0))
                new_runs = prev_runs + 1
                stats["run_count"] = new_runs
                if success:
                    stats["success_count"] = int(stats.get("success_count", 0)) + 1
                stats["avg_ms"] = round(((prev_avg * prev_runs) + float(elapsed_ms)) / new_runs, 2)
                self._atomic_write(path, record)
        except (PlaybookError, OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            _LOGGER.warning("Playbook stats update skipped for %r: %s", name, exc)

    def delete(self, name: str) -> dict[str, Any]:
        valid_name = validate_playbook_name(name)
        path = self._path_for(valid_name)
        with self._lock, remote_commit_guard():
            if not path.is_file():
                raise PlaybookError(f"Playbook {valid_name!r} not found.", code="PLAYBOOK_NOT_FOUND")
            try:
                path.unlink()
            except OSError as error:
                raise PlaybookError(f"Failed to delete playbook {valid_name!r}: {error}", code="PLAYBOOK_STORAGE_ERROR") from error
        return {"deleted": True, "name": valid_name}
