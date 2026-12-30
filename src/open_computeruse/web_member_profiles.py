"""Web AI member platform registry, canonical member keys, and feature flag storage.

Pure data and helper module with zero coupling to desktop UI, OAuth internals,
or local instance identity discovery. Callback hostname matching is strictly for
UI default preselection and anti-downgrade routing — never as an authentication
bypass or replacement for explicit local human approval.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .platform_compat import get_app_state_dir

GENERIC_REMOTE_PLATFORM = "generic_remote"
WEB_MEMBER_PLATFORMS = frozenset({"gemini_web", "claude_web", "meta_muse"})
ALL_REMOTE_PLATFORMS = WEB_MEMBER_PLATFORMS | {GENERIC_REMOTE_PLATFORM}
WEB_MEMBER_SLUGS = frozenset({"gemini-web", "claude-web", "muse-web"})

WEB_MEMBER_PROFILES: dict[str, dict[str, Any]] = {
    "gemini_web": {
        "platform": "gemini_web",
        "slug": "gemini-web",
        "default_alias": "Gemini 网页",
        "icon_slug": "gemini-web",
        "callback_host_suffixes": ("googleusercontent.com",),
        "client_name_keywords": ("gemini",),
    },
    "claude_web": {
        "platform": "claude_web",
        "slug": "claude-web",
        "default_alias": "Claude 网页",
        "icon_slug": "claude-web",
        "callback_host_suffixes": ("claude.ai", "anthropic.com"),
        "client_name_keywords": ("claude",),
    },
    "meta_muse": {
        "platform": "meta_muse",
        "slug": "muse-web",
        "default_alias": "Muse 云端",
        "icon_slug": "muse-web",
        "callback_host_suffixes": ("agent.meta.ai", "muse.meta.ai"),
        "client_name_keywords": ("muse", "meta"),
    },
}

_SLUG_TO_PLATFORM = {
    str(cfg["slug"]): plat for plat, cfg in WEB_MEMBER_PROFILES.items()
}

_SETTINGS_FILENAME = "web-mcp-settings.json"


def canonical_remote_member_key(oauth_client_id: str) -> str:
    """Return the canonical room member_key for an OAuth-authenticated remote member."""
    cid = str(oauth_client_id or "").strip()
    if not cid:
        raise ValueError("oauth_client_id must be a non-empty string")
    return f"oc:{cid}"


def normalize_remote_platform(
    platform: str | None,
    *,
    default: str = GENERIC_REMOTE_PLATFORM,
) -> str:
    """Normalize and validate a remote principal platform identifier."""
    raw = str(platform or "").strip().lower()
    if not raw:
        return default
    if raw in _SLUG_TO_PLATFORM:
        raw = _SLUG_TO_PLATFORM[raw]
    if raw not in ALL_REMOTE_PLATFORMS:
        raise ValueError(f"Unsupported remote platform: {raw[:40]}")
    return raw


def is_web_member_platform(platform: str | None) -> bool:
    """Return True iff platform is one of the three web AI room member platforms."""
    return str(platform or "").strip().lower() in WEB_MEMBER_PLATFORMS


def is_web_member_slug(slug: str | None) -> bool:
    """Return True iff slug is one of gemini-web / claude-web / muse-web."""
    return str(slug or "").strip().lower() in WEB_MEMBER_SLUGS


def slug_for_platform(platform: str | None) -> str:
    """Return the UI/instance-filter slug for a remote platform."""
    raw = str(platform or "").strip().lower()
    cfg = WEB_MEMBER_PROFILES.get(raw)
    if cfg is not None:
        return str(cfg["slug"])
    return "remote"


def default_alias_for_platform(platform: str | None) -> str:
    """Return the default display alias for a remote platform."""
    raw = str(platform or "").strip().lower()
    cfg = WEB_MEMBER_PROFILES.get(raw)
    if cfg is not None:
        return str(cfg["default_alias"])
    return "远程成员"


def _host_matches_suffix(hostname: str, suffix: str) -> bool:
    h = hostname.strip().lower().rstrip(".")
    s = suffix.strip().lower().rstrip(".")
    if not h or not s:
        return False
    return h == s or h.endswith("." + s)


def match_web_platform_by_redirect_uri(redirect_uri: str | None) -> str | None:
    """Match a known web AI platform strictly by OAuth redirect_uri host suffix.

    Used only for UI default preselection and anti-downgrade routing (blocking
    known web AI callbacks from being approved as unrestricted normal clients).
    Never used to bypass explicit local human approval.
    """
    raw = str(redirect_uri or "").strip()
    if not raw:
        return None
    try:
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").strip().lower()
    except Exception:
        return None
    if not host:
        return None
    for plat in ("gemini_web", "claude_web", "meta_muse"):
        suffixes = WEB_MEMBER_PROFILES[plat]["callback_host_suffixes"]
        if any(_host_matches_suffix(host, sfx) for sfx in suffixes):
            return plat
    return None


def guess_web_platform(
    redirect_uri: str | None,
    client_name: str | None = None,
) -> str | None:
    """Guess a web AI platform from redirect_uri first, then client_name keywords."""
    matched = match_web_platform_by_redirect_uri(redirect_uri)
    if matched is not None:
        return matched
    cname = str(client_name or "").strip().lower()
    if not cname:
        return None
    for plat in ("gemini_web", "claude_web", "meta_muse"):
        kws = WEB_MEMBER_PROFILES[plat]["client_name_keywords"]
        if any(kw in cname for kw in kws):
            return plat
    return None


def web_mcp_settings_path(state: Any = None) -> Path:
    """Resolve the persistent settings file path for the web MCP experimental toggle.

    Tests using ``LocalState(tmp_path)`` stay isolated inside ``tmp_path``;
    production safe and full modes share ``get_app_state_dir() / web-mcp-settings.json``.
    """
    env_dir = str(os.environ.get("GEMINI_MCP_STATE_DIR") or "").strip()
    if env_dir:
        return (Path(env_dir) / _SETTINGS_FILENAME).resolve()

    app_dir = get_app_state_dir().resolve()
    folder = getattr(state, "folder", None) if state is not None else None
    if folder is not None:
        try:
            resolved_folder = Path(folder).resolve()
            if resolved_folder.parent.name.lower() == "opencomputeruse-fullaccess" or resolved_folder.name == ".state":
                return (app_dir / _SETTINGS_FILENAME).resolve()
            try:
                resolved_folder.relative_to(app_dir)
                return (app_dir / _SETTINGS_FILENAME).resolve()
            except ValueError:
                return (resolved_folder / _SETTINGS_FILENAME).resolve()
        except Exception:
            pass
    return (app_dir / _SETTINGS_FILENAME).resolve()


def _read_web_mcp_settings(state: Any = None) -> dict[str, Any]:
    try:
        path = web_mcp_settings_path(state)
        if path.is_file():
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
            if isinstance(data, dict):
                return dict(data)
    except Exception:
        pass
    return {}


def _write_web_mcp_settings(payload: dict[str, Any], state: Any = None) -> dict[str, Any]:
    path = web_mcp_settings_path(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    out = dict(payload)
    out["updated_at"] = time.time()
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        tmp_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp_path), str(path))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return out


def get_web_mcp_members_enabled(state: Any = None) -> bool:
    """Return whether new web AI member approvals/bindings/pulls are enabled.

    Fail-closed: defaults to False when missing, invalid, or unreadable.
    Under拍板 3.B this only gates NEW approvals, bindings, and pulls; already
    active web members keep functioning until individually revoked.
    """
    try:
        path = web_mcp_settings_path(state)
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("web_mcp_members_enabled"), bool):
                return bool(data["web_mcp_members_enabled"])
            return False
    except Exception:
        return False
    try:
        cfg = getattr(state, "config", None) if state is not None else None
        if isinstance(cfg, dict) or (cfg is not None and hasattr(cfg, "get")):
            return cfg.get("web_mcp_members_enabled") is True
    except Exception:
        return False
    return False


def set_web_mcp_members_enabled(enabled: bool, state: Any = None) -> dict[str, Any]:
    """Atomically persist the web MCP experimental toggle while preserving wake preference."""
    existing = _read_web_mcp_settings(state)
    existing["web_mcp_members_enabled"] = bool(enabled)
    if not isinstance(existing.get("web_member_wake_enabled"), bool):
        existing["web_member_wake_enabled"] = True
    return _write_web_mcp_settings(existing, state)


def get_web_member_wake_enabled(state: Any = None) -> bool:
    """Return whether lightweight web AI tab wake is enabled.

    Defaults to True when missing or unreadable; returns False only when
    explicitly set to False in ``web-mcp-settings.json`` (or ``state.config``).
    """
    try:
        path = web_mcp_settings_path(state)
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("web_member_wake_enabled"), bool):
                return bool(data["web_member_wake_enabled"])
            return True
    except Exception:
        return True
    try:
        cfg = getattr(state, "config", None) if state is not None else None
        if isinstance(cfg, dict) or (cfg is not None and hasattr(cfg, "get")):
            if isinstance(cfg.get("web_member_wake_enabled"), bool):
                return bool(cfg["web_member_wake_enabled"])
    except Exception:
        return True
    return True


def set_web_member_wake_enabled(enabled: bool, state: Any = None) -> dict[str, Any]:
    """Atomically persist the web AI lightweight wake toggle while preserving other flags."""
    existing = _read_web_mcp_settings(state)
    existing["web_member_wake_enabled"] = bool(enabled)
    if not isinstance(existing.get("web_mcp_members_enabled"), bool):
        existing["web_mcp_members_enabled"] = False
    return _write_web_mcp_settings(existing, state)
