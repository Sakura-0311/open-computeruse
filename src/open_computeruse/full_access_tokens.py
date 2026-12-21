"""Long-lived DPAPI/Keychain-encrypted scoped tokens and Remote Access Master Switch for Full Access."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Literal

from .desktop_auth import ClientScope
from .oauth import _atomic_write_bytes
from .state import dpapi

TokenScope = Literal["local_http", "public_tunnel"]
VALID_TOKEN_SCOPES = ("local_http", "public_tunnel")
TOKEN_PREFIX = {
    "local_http": "gcu-fal.",
    "public_tunnel": "gcu-fap.",
}
KEYCHAIN_SERVICE = "io.github.Sakura-0311.open-computeruse.full-access-tokens"
SECRETS_FILENAME = "full-access-tokens.dpapi"
META_FILENAME = "full-access-tokens-meta.json"
DEFAULT_AUTO_CLOSE_HOURS = 8.0
MIN_AUTO_CLOSE_HOURS = 0.01
MAX_AUTO_CLOSE_HOURS = 168.0
_USAGE_WRITE_MIN_INTERVAL_S = 1.0

_logger = logging.getLogger(__name__)


def _mask_token(token: str | None) -> str:
    if not token:
        return ""
    if "." in token:
        prefix, rest = token.split(".", 1)
        tail = rest[-4:] if len(rest) >= 4 else rest
        return f"{prefix}.••••{tail}"
    return f"••••{token[-4:]}" if len(token) >= 4 else "••••"


def _protect_secret_bytes(payload: bytes) -> bytes:
    """Encrypt token payload using Windows DPAPI (CurrentUser scope) or return bytes for Keychain/0600 storage."""
    if os.name == "nt":
        return dpapi(payload, protect=True)
    return payload


def _unprotect_secret_bytes(blob: bytes) -> bytes:
    if os.name == "nt":
        return dpapi(blob, protect=False)
    return blob


def _macos_keychain_read(account: str) -> bytes | None:
    if sys.platform != "darwin":
        return None
    try:
        res = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account, "-w"],
            capture_output=True, text=True, timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip().encode("utf-8")
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _macos_keychain_write(account: str, payload: bytes) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        res = subprocess.run(
            ["security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE, "-a", account, "-w", payload.decode("utf-8")],
            capture_output=True, text=True, timeout=5,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return False


def _issue_raw_token(scope: TokenScope) -> str:
    return f"{TOKEN_PREFIX[scope]}{secrets.token_urlsafe(32)}"


@dataclass(frozen=True)
class ScopeMeta:
    active: bool = False
    preview: str = ""
    created_at: float | None = None
    rotated_at: float | None = None
    revoked_at: float | None = None
    last_used_at: float | None = None
    last_source: str = ""
    last_tool: str = ""


class FullAccessTokenStore:
    """Manages DPAPI/Keychain-encrypted scoped Full Access tokens and the Remote Access Master Switch."""

    def __init__(
        self,
        state_dir: Path,
        *,
        audit_fn: Callable[..., None] | None = None,
        clock: Callable[[], float] = time.time,
        keychain_account: str = "default",
        use_os_keychain: bool = True,
    ) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.secrets_path = self.state_dir / SECRETS_FILENAME
        self.meta_path = self.state_dir / META_FILENAME
        self._audit_fn = audit_fn
        self._clock = clock
        self._keychain_account = keychain_account
        self._use_os_keychain = use_os_keychain
        self._lock = threading.RLock()
        self._tokens: dict[str, str | None] = {"local_http": None, "public_tunnel": None}
        self._meta: dict[str, Any] = self._default_meta()
        self._last_usage_flush: dict[str, float] = {}
        self.reload()

    @staticmethod
    def _default_meta() -> dict[str, Any]:
        return {
            "schema_version": 1,
            "remote_enabled": False,
            "remote_enabled_at": None,
            "auto_close_hours": DEFAULT_AUTO_CLOSE_HOURS,
            "remote_expires_at": None,
            "remote_auto_closed_at": None,
            "scopes": {
                "local_http": {
                    "active": False, "preview": "", "created_at": None, "rotated_at": None,
                    "revoked_at": None, "last_used_at": None, "last_source": "", "last_tool": "",
                },
                "public_tunnel": {
                    "active": False, "preview": "", "created_at": None, "rotated_at": None,
                    "revoked_at": None, "last_used_at": None, "last_source": "", "last_tool": "",
                },
            },
        }

    def _audit(self, event: str, outcome: str = "success", detail: str | None = None) -> None:
        if self._audit_fn is None:
            return
        try:
            self._audit_fn(event, "L0", outcome, 0, detail=detail)
        except Exception:
            _logger.debug("Audit callback failed for %s", event)

    def _read_secrets(self) -> dict[str, str | None]:
        raw: bytes | None = None
        if sys.platform == "darwin" and self._use_os_keychain:
            raw = _macos_keychain_read(self._keychain_account)
        if raw is None and self.secrets_path.is_file():
            blob = self.secrets_path.read_bytes()
            if blob:
                raw = _unprotect_secret_bytes(blob)
        if not raw:
            return {"local_http": None, "public_tunnel": None}
        parsed = json.loads(raw.decode("utf-8"))
        out: dict[str, str | None] = {"local_http": None, "public_tunnel": None}
        if isinstance(parsed, dict):
            for scope in VALID_TOKEN_SCOPES:
                val = parsed.get(scope)
                if isinstance(val, str) and val.startswith(TOKEN_PREFIX[scope]) and len(val) >= 24:
                    out[scope] = val
        return out

    def _write_secrets(self, tokens: dict[str, str | None]) -> None:
        payload = json.dumps(
            {scope: tokens.get(scope) for scope in VALID_TOKEN_SCOPES},
            ensure_ascii=False, separators=(",", ":"),
        ).encode("utf-8")
        if sys.platform == "darwin" and self._use_os_keychain:
            if _macos_keychain_write(self._keychain_account, payload):
                return
        protected = _protect_secret_bytes(payload)
        _atomic_write_bytes(self.secrets_path, protected)
        if os.name != "nt":
            try:
                os.chmod(self.secrets_path, 0o600)
            except OSError:
                pass

    def _read_meta(self) -> dict[str, Any]:
        meta = self._default_meta()
        if not self.meta_path.is_file():
            return meta
        try:
            loaded = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return meta
        if not isinstance(loaded, dict):
            return meta
        for key in ("remote_enabled", "remote_enabled_at", "auto_close_hours", "remote_expires_at", "remote_auto_closed_at"):
            if key in loaded:
                meta[key] = loaded[key]
        loaded_scopes = loaded.get("scopes")
        if isinstance(loaded_scopes, dict):
            for scope in VALID_TOKEN_SCOPES:
                entry = loaded_scopes.get(scope)
                if isinstance(entry, dict):
                    meta["scopes"][scope].update({
                        k: v for k, v in entry.items()
                        if k in meta["scopes"][scope]
                    })
        return meta

    def _write_meta(self, meta: dict[str, Any]) -> None:
        text = json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
        _atomic_write_bytes(self.meta_path, text.encode("utf-8"))
        if os.name != "nt":
            try:
                os.chmod(self.meta_path, 0o600)
            except OSError:
                pass

    def reload(self) -> None:
        with self._lock:
            self._meta = self._read_meta()
            try:
                self._tokens = self._read_secrets()
            except Exception as exc:
                _logger.warning("Failed to decrypt full access tokens: %s", type(exc).__name__)
                self._tokens = {"local_http": None, "public_tunnel": None}
            for scope in VALID_TOKEN_SCOPES:
                tok = self._tokens.get(scope)
                self._meta["scopes"][scope]["active"] = bool(tok)
                self._meta["scopes"][scope]["preview"] = _mask_token(tok) if tok else ""

    def ensure_tokens(self) -> dict[str, str]:
        """Generate scoped long-lived tokens once (if never issued yet, not after explicit revoke)."""
        with self._lock:
            now = self._clock()
            changed = False
            for scope in VALID_TOKEN_SCOPES:
                smeta = self._meta["scopes"][scope]
                if not self._tokens.get(scope) and smeta.get("revoked_at") is None:
                    tok = _issue_raw_token(scope)  # type: ignore[arg-type]
                    self._tokens[scope] = tok
                    smeta["active"] = True
                    smeta["preview"] = _mask_token(tok)
                    smeta["created_at"] = now
                    smeta["rotated_at"] = None
                    smeta["revoked_at"] = None
                    changed = True
                    self._audit("full_access_token_issue", "success", detail=f"scope={scope}")
            if changed:
                self._write_secrets(self._tokens)
                self._write_meta(self._meta)
            return {s: t for s, t in self._tokens.items() if t}

    def get_token(self, scope: TokenScope) -> str | None:
        if scope not in VALID_TOKEN_SCOPES:
            raise ValueError(f"Unsupported token scope: {scope!r}")
        with self._lock:
            self.reload()
            return self._tokens.get(scope)

    def rotate(self, scope: str) -> dict[str, Any]:
        targets = VALID_TOKEN_SCOPES if scope == "both" else (scope,)
        for t in targets:
            if t not in VALID_TOKEN_SCOPES:
                raise ValueError(f"Unsupported token scope: {t!r}")
        with self._lock:
            self.reload()
            now = self._clock()
            for t in targets:
                tok = _issue_raw_token(t)  # type: ignore[arg-type]
                self._tokens[t] = tok
                smeta = self._meta["scopes"][t]
                smeta["active"] = True
                smeta["preview"] = _mask_token(tok)
                if smeta.get("created_at") is None:
                    smeta["created_at"] = now
                smeta["rotated_at"] = now
                smeta["revoked_at"] = None
                self._audit("full_access_token_rotate", "success", detail=f"scope={t}")
            self._write_secrets(self._tokens)
            self._write_meta(self._meta)
            return self.status(now=now)

    def revoke(self, scope: str) -> dict[str, Any]:
        targets = VALID_TOKEN_SCOPES if scope == "both" else (scope,)
        for t in targets:
            if t not in VALID_TOKEN_SCOPES:
                raise ValueError(f"Unsupported token scope: {t!r}")
        with self._lock:
            self.reload()
            now = self._clock()
            for t in targets:
                self._tokens[t] = None
                smeta = self._meta["scopes"][t]
                smeta["active"] = False
                smeta["preview"] = ""
                smeta["revoked_at"] = now
                self._audit("full_access_token_revoke", "success", detail=f"scope={t}")
            self._write_secrets(self._tokens)
            self._write_meta(self._meta)
            return self.status(now=now)

    def set_remote_switch(self, enabled: bool, *, auto_close_hours: float | None = None) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            hours = float(auto_close_hours if auto_close_hours is not None else self._meta.get("auto_close_hours") or DEFAULT_AUTO_CLOSE_HOURS)
            hours = max(MIN_AUTO_CLOSE_HOURS, min(MAX_AUTO_CLOSE_HOURS, hours))
            self._meta["auto_close_hours"] = hours
            if enabled:
                self._meta["remote_enabled"] = True
                self._meta["remote_enabled_at"] = now
                self._meta["remote_expires_at"] = now + hours * 3600.0
                self._meta["remote_auto_closed_at"] = None
                self._audit("full_access_remote_switch", "success", detail=f"enabled=true,hours={hours}")
            else:
                self._meta["remote_enabled"] = False
                self._meta["remote_expires_at"] = None
                self._audit("full_access_remote_switch", "success", detail="enabled=false")
            self._write_meta(self._meta)
            return self.status(now=now)

    def is_remote_allowed(self, *, now: float | None = None) -> tuple[bool, str]:
        with self._lock:
            current = self._clock() if now is None else float(now)
            if not self._meta.get("remote_enabled", False):
                if self._meta.get("remote_auto_closed_at"):
                    return False, "remote_access_expired"
                return False, "remote_access_disabled"
            expires_at = self._meta.get("remote_expires_at")
            if expires_at is not None and current >= float(expires_at):
                self._meta["remote_enabled"] = False
                self._meta["remote_expires_at"] = None
                self._meta["remote_auto_closed_at"] = current
                self._write_meta(self._meta)
                self._audit("full_access_remote_auto_closed", "success", detail="reason=ttl_expired")
                return False, "remote_access_expired"
            return True, ""

    def authenticate(
        self,
        presented: bytes,
        request_scope: TokenScope,
        *,
        now: float | None = None,
    ) -> tuple[ClientScope | None, str | None]:
        """Authenticate Authorization header value strictly within request_scope.

        For ``public_tunnel``, the Remote Access Master Switch is checked FIRST; when
        closed or expired, even a valid token is rejected with ``remote_access_disabled``
        or ``remote_access_expired``.
        """
        if request_scope not in VALID_TOKEN_SCOPES:
            return None, "invalid_scope"
        with self._lock:
            if request_scope == "public_tunnel":
                allowed, reason = self.is_remote_allowed(now=now)
                if not allowed:
                    return None, reason
            expected = self._tokens.get(request_scope)
            if not expected:
                return None, None
            expected_bytes = b"Bearer " + expected.encode("ascii")
            if secrets.compare_digest(presented, expected_bytes):
                return ClientScope(f"full-access-{request_scope}", sha256(expected.encode("ascii")).hexdigest()), None
            return None, None

    def record_usage(self, scope: TokenScope, *, source: str, tool: str, force_flush: bool = False) -> None:
        if scope not in VALID_TOKEN_SCOPES:
            return
        with self._lock:
            now = self._clock()
            smeta = self._meta["scopes"][scope]
            cleaned_source = (source or "unknown").strip()[:120]
            cleaned_tool = (tool or "mcp").strip()[:120]
            smeta["last_used_at"] = now
            smeta["last_source"] = cleaned_source
            smeta["last_tool"] = cleaned_tool
            last_flush = self._last_usage_flush.get(scope, 0.0)
            if force_flush or (now - last_flush) >= _USAGE_WRITE_MIN_INTERVAL_S:
                self._write_meta(self._meta)
                self._last_usage_flush[scope] = now
            self._audit("full_access_token_use", "success", detail=f"scope={scope},tool={cleaned_tool}")

    def status(self, *, now: float | None = None) -> dict[str, Any]:
        with self._lock:
            current = self._clock() if now is None else float(now)
            # Trigger auto-close transition cleanly on status poll too.
            remote_allowed, remote_reason = self.is_remote_allowed(now=current)
            expires_at = self._meta.get("remote_expires_at")
            remaining_s = max(0, int(float(expires_at) - current)) if (remote_allowed and expires_at is not None) else 0
            scopes_out: dict[str, Any] = {}
            for scope in VALID_TOKEN_SCOPES:
                tok = self._tokens.get(scope)
                sm = self._meta["scopes"][scope]
                scopes_out[scope] = {
                    "active": bool(tok),
                    "preview": _mask_token(tok) if tok else "",
                    "created_at": sm.get("created_at"),
                    "rotated_at": sm.get("rotated_at"),
                    "revoked_at": sm.get("revoked_at"),
                    "last_used_at": sm.get("last_used_at"),
                    "last_source": sm.get("last_source") or "",
                    "last_tool": sm.get("last_tool") or "",
                }
            return {
                "remote_enabled": bool(self._meta.get("remote_enabled", False)),
                "remote_allowed": remote_allowed,
                "remote_reason": remote_reason,
                "remote_enabled_at": self._meta.get("remote_enabled_at"),
                "auto_close_hours": float(self._meta.get("auto_close_hours") or DEFAULT_AUTO_CLOSE_HOURS),
                "remote_expires_at": expires_at,
                "remote_remaining_s": remaining_s,
                "remote_auto_closed_at": self._meta.get("remote_auto_closed_at"),
                "scopes": scopes_out,
                "legacy_onetime_supported": True,
            }
