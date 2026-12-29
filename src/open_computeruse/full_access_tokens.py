"""Long-lived DPAPI/Keychain-encrypted scoped tokens and Remote Access Master Switch for Full Access."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import errno
import json
import logging
import math
import os
from pathlib import Path
import secrets
import stat
import re
import sys
import threading
import time
from typing import Any, Callable, Literal

from . import antigravity, instance_identity
from .desktop_auth import ClientScope, RemoteEpochRevoked
from .oauth import _atomic_write_bytes
from .state import dpapi
from .macos_keychain import KeychainUnavailable, native_keychain

TokenScope = Literal["local_http", "public_tunnel"]
VALID_TOKEN_SCOPES = ("local_http", "public_tunnel")
TOKEN_PREFIX = {
    "local_http": "gcu-fal.",
    "public_tunnel": "gcu-fap.",
}
KEYCHAIN_SERVICE = "io.github.Sakura-0311.open-computeruse.full-access-tokens"
SECRETS_FILENAME = "full-access-tokens.dpapi"
META_FILENAME = "full-access-tokens-meta.json"
KEYCHAIN_BINDING_FILENAME = "full-access-keychain-binding.json"
KEYCHAIN_PENDING_FILENAME = "full-access-keychain-pending.json"
DEFAULT_AUTO_CLOSE_HOURS = 8.0
MIN_AUTO_CLOSE_HOURS = 0.01
MAX_AUTO_CLOSE_HOURS = 720.0
_USAGE_WRITE_MIN_INTERVAL_S = 1.0
_LOCK_WAIT_SECONDS = 0.12
_LOCK_RETRY_SECONDS = 0.01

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


class RemoteSwitchConflict(ValueError):
    """The confirmed remote switch state no longer matches the durable state."""


_NO_REMOTE_EXPECTATION = object()


class TokenStorageError(RuntimeError):
    """Stable nonsecret administration error. No operation can report success."""
    code = "token_storage_unavailable"

    def __init__(self):
        super().__init__(self.code)


_PROCESS_LOCKS: dict[Path, threading.RLock] = {}
_PROCESS_LOCKS_LOCK = threading.Lock()
_PROCESS_DENIED: dict[Path, set[str]] = {}


def _process_lock(path: Path) -> threading.RLock:
    with _PROCESS_LOCKS_LOCK:
        return _PROCESS_LOCKS.setdefault(path, threading.RLock())


def _native_keychain_enabled() -> bool:
    return sys.platform == "darwin"


def _macos_keychain_read(account: str) -> bytes | None:
    try:
        return native_keychain().read(KEYCHAIN_SERVICE, account)
    except Exception:
        raise KeychainUnavailable("keychain_unavailable") from None


def _macos_keychain_write(account: str, payload: bytes) -> None:
    try:
        native_keychain().write(KEYCHAIN_SERVICE, account, payload)
    except Exception:
        raise KeychainUnavailable("keychain_unavailable") from None


def _token_digest(token: str) -> str:
    return sha256(token.encode("ascii")).hexdigest()


def _valid_token(scope: str, value: Any) -> bool:
    return (isinstance(value, str) and value.isascii() and value.startswith(TOKEN_PREFIX[scope])
            and 24 <= len(value) <= 256 and re.fullmatch(r"[A-Za-z0-9_-]+", value.split(".", 1)[1]) is not None)


def _keychain_state_read(path: Path) -> Any:
    # Missing is distinct from unreadable or redirected metadata.
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or info.st_nlink != 1 or info.st_size > 65536 or (os.name != "nt" and info.st_mode & 0o077)):
        raise TokenStorageError()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if ((opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino) or not stat.S_ISREG(opened.st_mode)
                or opened.st_nlink != 1 or opened.st_size > 65536 or (os.name != "nt" and opened.st_mode & 0o077)):
            raise TokenStorageError()
        data = stream.read(65537)
        if len(data) > 65536:
            raise TokenStorageError()
        return json.loads(data.decode("utf-8"))


def _keychain_state_write(path: Path, value: dict) -> None:
    # Private permissions from creation, fsync content before rename, then
    # fsync the directory on POSIX. The pending veto is never removed on error.
    tmp = path.parent / ("." + path.name + "." + secrets.token_hex(16) + ".tmp")
    try:
        data = json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("utf-8")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
        if os.name != "nt":
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        if _keychain_state_read(path) != value:
            raise TokenStorageError()
    finally:
        tmp.unlink(missing_ok=True)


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
        self._legacy_keychain_account = keychain_account
        self._keychain_account = keychain_account + ":" + sha256(os.fsencode(self.state_dir)).hexdigest()
        self._use_os_keychain = use_os_keychain
        self._native_storage = _native_keychain_enabled() and use_os_keychain
        self._binding_path = self.state_dir / KEYCHAIN_BINDING_FILENAME
        self._pending_path = self.state_dir / KEYCHAIN_PENDING_FILENAME
        self._binding: dict | None = None
        self._pending: dict | None = None
        self._keychain_error: str | None = None
        self._keychain_read_ok = False
        self._lock = _process_lock(self.state_dir)
        self._disk_lock_depth = 0
        self._emergency_closed = threading.Event()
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
            "remote_generation": None,
            "auto_close_hours": DEFAULT_AUTO_CLOSE_HOURS,
            "remote_expires_at": None,
            "remote_auto_close_mode": "timed",
            "remote_permanent_confirmed": False,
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

    def _require_file_storage(self):
        if self._native_storage or (_native_keychain_enabled() and any(path.exists() for path in (self._binding_path, self._pending_path))):
            raise TokenStorageError()  # native paths never fall back to a file

    def _read_secrets(self) -> dict[str, str | None]:
        raw: bytes | None = None
        self._require_file_storage()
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
                if _valid_token(scope, val):
                    out[scope] = val
        return out

    def _write_secrets(self, tokens: dict[str, str | None]) -> None:
        payload = json.dumps(
            {scope: tokens.get(scope) for scope in VALID_TOKEN_SCOPES},
            ensure_ascii=False, separators=(",", ":"),
        ).encode("utf-8")
        self._require_file_storage()
        protected = _protect_secret_bytes(payload)
        _atomic_write_bytes(self.secrets_path, protected)
        self._secrets_stamp = self._file_fingerprint(self.secrets_path)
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
        for key in ("remote_enabled", "remote_enabled_at", "remote_generation", "auto_close_hours", "remote_expires_at", "remote_auto_closed_at", "remote_auto_close_mode", "remote_permanent_confirmed", "credential_recovery_required"):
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
        try:
            hours = float(meta["auto_close_hours"])
            if not math.isfinite(hours) or not 0 <= hours <= MAX_AUTO_CLOSE_HOURS:
                raise ValueError()
            meta["auto_close_hours"] = hours
        except (TypeError, ValueError, OverflowError):
            meta["auto_close_hours"] = DEFAULT_AUTO_CLOSE_HOURS
            meta["remote_enabled"] = False
        return meta

    @staticmethod
    def _file_fingerprint(path):
        try:
            st = path.stat()
            return st.st_mtime_ns, st.st_size, st.st_ino
        except OSError:
            return None

    @contextmanager
    def _locked_store(self):
        # Never wait indefinitely behind a same-process writer. Nested calls
        # use the same RLock and disk lock, preserving the atomic validation.
        if not self._lock.acquire(timeout=_LOCK_WAIT_SECONDS):
            raise TokenStorageError()
        try:
            with self._disk_lock():
                yield
        finally:
            self._lock.release()

    @contextmanager
    def _disk_lock(self):
        # WPF offline writes and backend writes share the same byte-range lock.
        # RLock serializes threads and permits nested status/expiry calls.
        if self._disk_lock_depth:
            yield
            return
        self.state_dir.mkdir(parents=True, exist_ok=True)
        lock_path = Path(str(self.meta_path) + ".lock")
        if self._native_storage:
            try:
                fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
                try:
                    info = os.fstat(fd)
                    named = lock_path.lstat()
                    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                            or (named.st_dev, named.st_ino) != (info.st_dev, info.st_ino)
                            or not stat.S_ISREG(named.st_mode) or getattr(named, "st_file_attributes", 0) & 0x400):
                        raise TokenStorageError()
                    stream = os.fdopen(fd, "r+b")
                except BaseException:
                    os.close(fd)
                    raise
            except (OSError, ValueError, TokenStorageError):
                raise TokenStorageError() from None
        else:
            stream = open(lock_path, "a+b")
        with stream as lock:
            lock.seek(0)
            # Windows LK_LOCK internally waits for up to ten seconds.
            # Use nonblocking attempts and a monotonic bounded deadline instead.
            deadline = time.monotonic() + _LOCK_WAIT_SECONDS
            while True:
                try:
                    lock.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.lockf(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB, 1)
                    break
                except OSError as exc:
                    remaining = deadline - time.monotonic()
                    if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK} or remaining <= 0:
                        raise TokenStorageError() from None
                    time.sleep(min(remaining, _LOCK_RETRY_SECONDS))
            self._disk_lock_depth += 1
            try:
                yield
            finally:
                self._disk_lock_depth -= 1
                lock.seek(0)
                if os.name == "nt":
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.lockf(lock.fileno(), fcntl.LOCK_UN, 1)

    def _refresh_meta(self):
        # Observe edits made by the desktop while the backend is running.
        fingerprint = self._file_fingerprint(self.meta_path)
        if self._native_storage or fingerprint != self._meta_stamp or self._file_fingerprint(self.secrets_path) != self._secrets_stamp:
            self.reload()

    def _write_meta(self, meta: dict[str, Any]) -> None:
        text = json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
        _atomic_write_bytes(self.meta_path, text.encode("utf-8"))
        self._meta_stamp = self._file_fingerprint(self.meta_path)
        if os.name != "nt":
            try:
                os.chmod(self.meta_path, 0o600)
            except OSError:
                pass

    @staticmethod
    def _new_binding_row(state: str, digest: str | None = None) -> dict:
        return {"state": state, "generation": secrets.token_hex(32), "digest": digest}

    def _load_keychain_binding(self) -> tuple[dict, dict]:
        try:
            binding = _keychain_state_read(self._binding_path)
        except FileNotFoundError:
            # Neither a legacy plaintext fallback nor an old unbound Keychain
            # item proves its generation. Never migrate their credentials into
            # an active slot, even if the old display metadata claims active.
            try:
                _keychain_state_read(self._pending_path)
            except FileNotFoundError:
                pass
            else:
                raise TokenStorageError()  # lost binding, no automatic resurrection
            # Distinguish a confirmed absence from a locked/unknown Keychain.
            # Both reads must succeed before creating any first-issue state.
            def present(path):
                try:
                    path.lstat()  # broken/redirected paths are still evidence
                    return True
                except FileNotFoundError:
                    return False
            meta_missing = not present(self.meta_path)
            existing_file = present(self.secrets_path)
            scoped_exists = _macos_keychain_read(self._keychain_account) is not None
            legacy_exists = _macos_keychain_read(self._legacy_keychain_account) is not None
            existing = not meta_missing or existing_file or scoped_exists or legacy_exists
            state = "rotation_required" if existing else "unissued"
            if meta_missing:
                # Publish a safe metadata baseline before any binding exists.
                # A scoped-account item proves prior scoped state; never treat
                # its missing history as a clean install. Unbound legacy
                # credentials remain rotation_required, not auto-issued.
                self._meta = self._default_meta()
                if scoped_exists:
                    self._meta["credential_recovery_required"] = True
                self._write_meta(self._meta)
            binding = {"schema_version": 1, "account": self._keychain_account,
                       "scopes": {scope: self._new_binding_row(state) for scope in VALID_TOKEN_SCOPES}}
            pending = {"schema_version": 1, "account": self._keychain_account, "scopes": {}}
            # Order is important: a crash between these files leaves the store
            # unusable, never eligible to reinitialize or adopt legacy tokens.
            _keychain_state_write(self._pending_path, pending)
            _keychain_state_write(self._binding_path, binding)
        else:
            pending = _keychain_state_read(self._pending_path)
        for doc in (binding, pending):
            if (not isinstance(doc, dict) or type(doc.get("schema_version")) is not int or doc["schema_version"] != 1
                    or doc.get("account") != self._keychain_account or not isinstance(doc.get("scopes"), dict)):
                raise TokenStorageError()
        if set(binding["scopes"]) != set(VALID_TOKEN_SCOPES) or not set(pending["scopes"]).issubset(VALID_TOKEN_SCOPES):
            raise TokenStorageError()
        for scope, row in binding["scopes"].items():
            if (not isinstance(row, dict) or row.get("state") not in ("unissued", "active", "revoked", "rotation_required")
                    or not isinstance(row.get("generation"), str) or not re.fullmatch(r"[0-9a-f]{64}", row["generation"])):
                raise TokenStorageError()
            digest = row.get("digest")
            if row["state"] == "active":
                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise TokenStorageError()
            elif digest is not None:
                raise TokenStorageError()
        for value in pending["scopes"].values():
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
                raise TokenStorageError()
        return binding, pending

    def _validate_native_metadata(self) -> None:
        """Validate display/remote metadata independently of native binding.

        Pending Keychain transactions can legitimately disagree with display
        history, so this does not compare active state to the native item.
        Missing, unreadable or malformed metadata must never erase a veto.
        """
        meta = _keychain_state_read(self.meta_path)
        if (not isinstance(meta, dict) or type(meta.get("schema_version")) is not int
                or meta["schema_version"] != 1
                or type(meta.get("credential_recovery_required", False)) is not bool
                or type(meta.get("remote_enabled")) is not bool
                or not isinstance(meta.get("scopes"), dict)):
            raise TokenStorageError()
        hours = meta.get("auto_close_hours")
        generation = meta.get("remote_generation")
        expiration = meta.get("remote_expires_at")
        if (type(hours) not in (int, float) or not math.isfinite(hours)
                or not 0 <= hours <= MAX_AUTO_CLOSE_HOURS
                or generation is not None and (not isinstance(generation, str)
                                                or not re.fullmatch(r"[0-9a-f]{32}", generation))
                or expiration is not None and (type(expiration) not in (int, float)
                                               or not math.isfinite(expiration)
                                               or not 0 <= expiration <= 253402300799)):
            raise TokenStorageError()
        if meta["remote_enabled"] and (generation is None or not (
                hours == 0 and meta.get("remote_auto_close_mode") == "permanent"
                and meta.get("remote_permanent_confirmed") is True and expiration is None
                or hours > 0 and meta.get("remote_auto_close_mode") == "timed"
                and expiration is not None)):
            raise TokenStorageError()
        for scope in VALID_TOKEN_SCOPES:
            row = meta["scopes"].get(scope)
            if (not isinstance(row, dict) or type(row.get("active")) is not bool
                    or not isinstance(row.get("preview"), str)):
                raise TokenStorageError()
            for field in ("created_at", "rotated_at", "revoked_at", "last_used_at"):
                stamp = row.get(field)
                if field not in row or stamp is not None and (
                        type(stamp) not in (int, float) or not math.isfinite(stamp)):
                    raise TokenStorageError()
        if meta.get("credential_recovery_required", False):
            self._meta["credential_recovery_required"] = True

    def _load_keychain_tokens(self) -> None:
        self._tokens = {scope: None for scope in VALID_TOKEN_SCOPES}
        self._binding = self._pending = None
        self._keychain_read_ok = False
        self._keychain_error = None
        try:
            self._binding, self._pending = self._load_keychain_binding()
            raw = _macos_keychain_read(self._keychain_account)
            parsed = json.loads(raw.decode("utf-8")) if raw is not None else {"schema_version": 2, "scopes": {}}
            if (not isinstance(parsed, dict) or type(parsed.get("schema_version")) is not int or parsed["schema_version"] != 2
                    or not isinstance(parsed.get("scopes"), dict)):
                raise TokenStorageError()
            self._keychain_read_ok = True
            if self._pending["scopes"]:
                self._keychain_error = "token_storage_unavailable"
            denied = _PROCESS_DENIED.get(self.state_dir, set()) | set(self._pending["scopes"])
            for scope, row in self._binding["scopes"].items():
                if row["state"] != "active" or scope in denied:
                    continue
                actual = parsed["scopes"].get(scope)
                token = actual.get("token") if isinstance(actual, dict) else None
                if (not _valid_token(scope, token) or actual.get("generation") != row["generation"]
                        or not secrets.compare_digest(_token_digest(token), row["digest"])):
                    self._keychain_error = "keychain_binding_mismatch"
                    continue
                self._tokens[scope] = token
        except (OSError, ValueError, TypeError, KeyError, AttributeError, KeychainUnavailable, TokenStorageError):
            self._keychain_error = "token_storage_unavailable"
            self._tokens = {scope: None for scope in VALID_TOKEN_SCOPES}

    def _keychain_payload(self, rows: dict, tokens: dict) -> bytes:
        return json.dumps({"schema_version": 2, "scopes": {
            scope: {"generation": rows[scope]["generation"], "token": tokens.get(scope)}
            for scope in VALID_TOKEN_SCOPES}}, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("utf-8")

    def _persist_independent_vetoes(self, action: str, targets: tuple) -> None:
        """Best effort writes to each independently readable durable store.

        Never reinitialize a missing/corrupt file here: doing so could discard
        another scope's previously pending revocation. Existing unaffected
        entries stay byte-for-byte semantically unchanged. Either successfully
        written veto defeats stale native payloads, even after process restart.
        """
        try:
            pending = _keychain_state_read(self._pending_path)
            if (not isinstance(pending, dict) or type(pending.get("schema_version")) is not int
                    or pending["schema_version"] != 1 or pending.get("account") != self._keychain_account
                    or not isinstance(pending.get("scopes"), dict)
                    or not set(pending["scopes"]).issubset(VALID_TOKEN_SCOPES)
                    or any(not isinstance(gen, str) or not re.fullmatch(r"[0-9a-f]{64}", gen)
                           for gen in pending["scopes"].values())):
                raise TokenStorageError()
            for scope in targets:
                pending["scopes"][scope] = secrets.token_hex(32)
            _keychain_state_write(self._pending_path, pending)
        except (OSError, ValueError, TokenStorageError):
            pass
        try:
            binding = _keychain_state_read(self._binding_path)
            if (not isinstance(binding, dict) or type(binding.get("schema_version")) is not int
                    or binding["schema_version"] != 1 or binding.get("account") != self._keychain_account
                    or not isinstance(binding.get("scopes"), dict)
                    or set(binding["scopes"]) != set(VALID_TOKEN_SCOPES)):
                raise TokenStorageError()
            for scope, row in binding["scopes"].items():
                if (not isinstance(row, dict) or row.get("state") not in ("unissued", "active", "revoked", "rotation_required")
                        or not isinstance(row.get("generation"), str) or not re.fullmatch(r"[0-9a-f]{64}", row["generation"])):
                    raise TokenStorageError()
                digest = row.get("digest")
                if row["state"] == "active":
                    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                        raise TokenStorageError()
                elif digest is not None:
                    raise TokenStorageError()
            for scope in targets:
                binding["scopes"][scope] = self._new_binding_row("revoked" if action == "revoke" else "rotation_required")
            _keychain_state_write(self._binding_path, binding)
        except (OSError, ValueError, TokenStorageError):
            pass

    def _deny_without_binding(self, action: str, targets: tuple) -> None:
        # If the metadata cannot be read, refuse to activate anything. When
        # native storage is still available, tombstone only requested slots in
        # the existing raw item: this cannot confer authority on an unrelated
        # slot, but can prevent the old targeted token from reviving when disk
        # permissions/recovery later restore its old binding.
        _PROCESS_DENIED.setdefault(self.state_dir, set()).update(targets)
        self._persist_independent_vetoes(action, targets)
        try:
            raw = _macos_keychain_read(self._keychain_account)
            item = json.loads(raw.decode("utf-8")) if raw is not None else None
            if (isinstance(item, dict) and item.get("schema_version") == 2 and isinstance(item.get("scopes"), dict)):
                for scope in targets:
                    item["scopes"][scope] = {"token": None, "generation": secrets.token_hex(32)}
                payload = json.dumps(item, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("utf-8")
                _macos_keychain_write(self._keychain_account, payload)
                readback = _macos_keychain_read(self._keychain_account)
                if readback is None or not secrets.compare_digest(payload, readback):
                    raise TokenStorageError()
        except (OSError, ValueError, TypeError, KeychainUnavailable, TokenStorageError):
            pass
        self._audit("full_access_token_" + action, "error", detail="keychain_storage_failed")
        self.reload()
        raise TokenStorageError()

    def _keychain_transaction(self, action: str, targets: tuple, now: float) -> None:
        # Called under the process + cross-process lock. A durable pending veto
        # precedes the native write; a failed write or stale read cannot make an
        # old token valid, nor can an uncommitted new token become active.
        if self._binding is None or self._pending is None:
            self._deny_without_binding(action, targets)
        binding = json.loads(json.dumps(self._binding))
        pending = json.loads(json.dumps(self._pending))
        old_rows = binding["scopes"]
        tokens = dict(self._tokens)
        denied = _PROCESS_DENIED.setdefault(self.state_dir, set())
        denied.update(targets)
        desired = dict(tokens)
        for scope in targets:
            desired[scope] = None if action == "revoke" else _issue_raw_token(scope)
            row = self._new_binding_row("revoked" if desired[scope] is None else "active",
                                       _token_digest(desired[scope]) if desired[scope] is not None else None)
            old_rows[scope] = row
            pending["scopes"][scope] = row["generation"]
        # If persistence itself fails, keep an in-process denial and attempt a
        # native tombstone for the affected scopes, without touching unrelated
        # unverifiable credentials. A simultaneous failure of both durable
        # stores cannot prove a persistent revocation, and is reported as an
        # error. Never automatically reissue after a recorded pending veto.
        try:
            _keychain_state_write(self._pending_path, pending)
        except (OSError, ValueError, TokenStorageError):
            self._persist_independent_vetoes(action, targets)
            try:
                if self._keychain_read_ok and all(
                    self._binding["scopes"][scope]["state"] != "active" or tokens.get(scope) is not None or scope in targets
                    for scope in VALID_TOKEN_SCOPES):
                    tombstones = dict(tokens)
                    for scope in targets:
                        tombstones[scope] = None
                    payload = self._keychain_payload(old_rows, tombstones)
                    _macos_keychain_write(self._keychain_account, payload)
                    readback = _macos_keychain_read(self._keychain_account)
                    if readback is None or not secrets.compare_digest(payload, readback):
                        raise TokenStorageError()
            except (OSError, ValueError, KeychainUnavailable, TokenStorageError):
                pass
            self._audit("full_access_token_" + action, "error", detail="keychain_storage_failed")
            self.reload()
            raise TokenStorageError() from None
        try:
            if not self._keychain_read_ok:
                raise TokenStorageError()
            # Do not erase an unrelated active scope if we cannot prove its
            # current token. An independently pending/revoked scope stays off.
            for scope in VALID_TOKEN_SCOPES:
                if scope in targets:
                    continue
                if (self._binding["scopes"][scope]["state"] == "active" and desired[scope] is None
                        and scope not in pending["scopes"]):
                    raise TokenStorageError()
                if scope in pending["scopes"]:
                    desired[scope] = None
            payload = self._keychain_payload(old_rows, desired)
            _macos_keychain_write(self._keychain_account, payload)
            readback = _macos_keychain_read(self._keychain_account)
            if readback is None or not secrets.compare_digest(payload, readback):
                raise TokenStorageError()
            for scope in targets:
                sm = self._meta["scopes"][scope]
                tok = desired[scope]
                sm["active"] = bool(tok)
                sm["preview"] = _mask_token(tok)
                if action == "revoke":
                    sm["revoked_at"] = now
                else:
                    if sm.get("created_at") is None:
                        sm["created_at"] = now
                    sm["rotated_at"] = now if action == "rotate" else None
                    sm["revoked_at"] = None
            self._write_meta(self._meta)
            _keychain_state_write(self._binding_path, binding)
            # Final commit: remove only our target vetoes after all metadata
            # and Keychain generation/hash are durably written and verified.
            for scope in targets:
                pending["scopes"].pop(scope, None)
            _keychain_state_write(self._pending_path, pending)
        except (OSError, ValueError, KeychainUnavailable, TokenStorageError):
            # If the last atomic replacement failed after rename, restore the
            # veto best-effort; the old token already mismatches the binding.
            for scope in targets:
                pending["scopes"][scope] = old_rows[scope]["generation"]
            try:
                _keychain_state_write(self._pending_path, pending)
            except (OSError, ValueError, TokenStorageError):
                self._persist_independent_vetoes(action, targets)
            self._audit("full_access_token_" + action, "error", detail="keychain_storage_failed")
            self.reload()
            raise TokenStorageError() from None
        denied.difference_update(targets)
        self.reload()
        # A native item becoming inaccessible immediately after commit cannot
        # be presented as a successful activation.
        if not self._keychain_read_ok or any(self._tokens.get(scope) != desired.get(scope) for scope in targets):
            denied.update(targets)
            for scope in targets:
                pending["scopes"][scope] = old_rows[scope]["generation"]
            try:
                _keychain_state_write(self._pending_path, pending)
            except (OSError, ValueError, TokenStorageError):
                self._persist_independent_vetoes(action, targets)
            self.reload()
            self._audit("full_access_token_" + action, "error", detail="keychain_storage_failed")
            raise TokenStorageError()
        for scope in targets:
            self._audit("full_access_token_" + action, "success", detail=f"scope={scope}")

    def reload(self) -> None:
        with self._locked_store():
            self._meta_stamp = self._file_fingerprint(self.meta_path)
            self._secrets_stamp = self._file_fingerprint(self.secrets_path)
            try:
                self._meta = self._read_meta()
            except OSError:
                self._meta = self._default_meta()
                self._meta["credential_recovery_required"] = True
            try:
                if self._native_storage:
                    self._load_keychain_tokens()
                    try:
                        self._validate_native_metadata()
                    except (OSError, ValueError, TypeError, KeyError, OverflowError, TokenStorageError):
                        self._meta["credential_recovery_required"] = True
                        self._keychain_error = "token_storage_unavailable"
                else:
                    if self._missing_file(self.meta_path) and self._missing_file(self.secrets_path):
                        self._tokens = self._read_secrets()
                    else:
                        try:
                            _, self._tokens = self._strict_file_pair(include_tokens=True)
                        except TokenStorageError:
                            # Preserve veto through all later writes, without
                            # silently changing otherwise valid local credentials.
                            self._meta["credential_recovery_required"] = True
                            self._tokens = self._read_secrets()
            except Exception as exc:
                _logger.warning("Failed to decrypt full access tokens: %s", type(exc).__name__)
                self._tokens = {"local_http": None, "public_tunnel": None}
                if not self._native_storage:
                    self._meta["credential_recovery_required"] = True
            for scope in VALID_TOKEN_SCOPES:
                tok = self._tokens.get(scope)
                self._meta["scopes"][scope]["active"] = bool(tok)
                self._meta["scopes"][scope]["preview"] = _mask_token(tok) if tok else ""

    def _strict_file_pair(self, *, include_tokens=False):
        """Validate the actual durable pair, before the lenient reload can normalize it."""
        try:
            self._require_file_storage()
            meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
            blob = self.secrets_path.read_bytes()
            tokens = json.loads(_unprotect_secret_bytes(blob).decode("utf-8"))
            if (not isinstance(meta, dict) or type(meta.get("schema_version")) is not int
                    or meta["schema_version"] != 1 or meta.get("credential_recovery_required", False) is not False or not isinstance(tokens, dict)
                    or not isinstance(meta.get("scopes"), dict)):
                raise TokenStorageError()
            generation = meta.get("remote_generation")
            hours = meta.get("auto_close_hours")
            if (type(meta.get("remote_enabled")) is not bool or type(hours) not in (int, float)
                    or not math.isfinite(hours) or not 0 <= hours <= MAX_AUTO_CLOSE_HOURS
                    or generation is not None and (not isinstance(generation, str) or not re.fullmatch(r"[0-9a-f]{32}", generation))
                    or meta["remote_enabled"] and generation is None):
                raise TokenStorageError()
            expiry = meta.get("remote_expires_at")
            if expiry is not None and (type(expiry) not in (int, float) or not math.isfinite(expiry)
                    or not 0 <= expiry <= 253402300799 or expiry - self._clock() > MAX_AUTO_CLOSE_HOURS * 3600 + 60):
                raise TokenStorageError()
            if meta["remote_enabled"] and not (hours == 0 and meta.get("remote_auto_close_mode") == "permanent"
                    and meta.get("remote_permanent_confirmed") is True and expiry is None
                    or hours > 0 and meta.get("remote_auto_close_mode") == "timed" and expiry is not None):
                raise TokenStorageError()
            for scope in VALID_TOKEN_SCOPES:
                entry = meta["scopes"].get(scope)
                token = tokens[scope]
                if (not isinstance(entry, dict) or type(entry.get("active")) is not bool
                        or token is not None and not _valid_token(scope, token)
                        or entry["active"] != (token is not None)
                        or entry.get("preview") != _mask_token(token)):
                    raise TokenStorageError()
                for field in ("created_at", "rotated_at", "revoked_at"):
                    value = entry.get(field)
                    if field not in entry or value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                        raise TokenStorageError()
                last_used = entry.get("last_used_at")
                if last_used is not None and (type(last_used) not in (int, float) or not math.isfinite(last_used)
                        or not -62135596800 <= last_used <= 253402300799):
                    raise TokenStorageError()
                issued = entry["created_at"] is not None or entry["rotated_at"] is not None
                if (token is not None and (not issued or entry["revoked_at"] is not None)
                        or token is None and issued and entry["revoked_at"] is None):
                    raise TokenStorageError()
            return (meta, {scope: tokens[scope] for scope in VALID_TOKEN_SCOPES}) if include_tokens else meta
        except Exception as exc:
            raise TokenStorageError() from exc

    @staticmethod
    def _missing_file(path):
        try:
            path.stat()
            return False
        except FileNotFoundError:
            return True
        except OSError as exc:
            raise TokenStorageError() from exc

    def ensure_tokens(self) -> dict[str, str]:
        """Generate scoped long-lived tokens once (if never issued yet, not after explicit revoke)."""
        with self._locked_store():
            if self._emergency_closed.is_set():
                raise TokenStorageError()
            self.reload()
            if self._meta.get("credential_recovery_required", False) is not False:
                raise TokenStorageError()
            now = self._clock()
            if self._native_storage:
                if self._binding is None or self._pending is None or not self._keychain_read_ok:
                    raise TokenStorageError()
                targets = tuple(scope for scope in VALID_TOKEN_SCOPES
                                if self._binding["scopes"][scope]["state"] == "unissued"
                                and scope not in self._pending["scopes"]
                                and scope not in _PROCESS_DENIED.get(self.state_dir, set()))
                if self._emergency_closed.is_set():
                    raise TokenStorageError()
                if targets:
                    self._keychain_transaction("issue", targets, now)
                return {scope: tok for scope, tok in self._tokens.items() if tok}
            self._require_file_storage()
            first_issue = self._missing_file(self.meta_path) and self._missing_file(self.secrets_path)
            if not first_issue:
                durable = self._strict_file_pair()
                for scope in VALID_TOKEN_SCOPES:
                    history = durable["scopes"][scope]
                    if any(key not in history for key in ("created_at", "rotated_at", "revoked_at")):
                        raise TokenStorageError()
                    if not history["active"] and history["revoked_at"] is None and (history["created_at"] is not None or history["rotated_at"] is not None):
                        raise TokenStorageError()
            changed = False
            issued = []
            if self._meta.get("remote_generation") is None and self._meta.get("remote_enabled") is False:
                self._meta["remote_generation"] = secrets.token_hex(16)
                changed = True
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
                    issued.append(scope)
            if self._emergency_closed.is_set():
                # Discard uncommitted issuance; never leave generated secrets in
                # memory after a startup Esc. If a durable transaction already
                # began, finish its pair atomically before the stop acquires the lock.
                self.reload()
                raise TokenStorageError()
            if changed:
                self._write_secrets(self._tokens)
                self._write_meta(self._meta)
                for scope in issued:
                    self._audit("full_access_token_issue", "success", detail=f"scope={scope}")
            return {s: t for s, t in self._tokens.items() if t}

    def get_token(self, scope: TokenScope) -> str | None:
        if scope not in VALID_TOKEN_SCOPES:
            raise ValueError(f"Unsupported token scope: {scope!r}")
        with self._locked_store():
            self.reload()
            if self._meta.get("credential_recovery_required", False) is not False:
                return None
            return self._tokens.get(scope)

    def _persist_recovery_veto_before_secret_write(self):
        if self._native_storage or self._meta.get("credential_recovery_required", False) is False:
            return
        self._meta["credential_recovery_required"] = True
        self._meta["remote_enabled"] = False
        self._meta["remote_expires_at"] = None
        self._meta["remote_permanent_confirmed"] = False
        self._meta["remote_generation"] = secrets.token_hex(16)
        # Durable veto precedes the first secret repair. If this write fails,
        # no credential mutation takes place. Caller already holds disk lock.
        self._write_meta(self._meta)

    def rotate(self, scope: str) -> dict[str, Any]:
        targets = VALID_TOKEN_SCOPES if scope == "both" else (scope,)
        for t in targets:
            if t not in VALID_TOKEN_SCOPES:
                raise ValueError(f"Unsupported token scope: {t!r}")
        with self._locked_store():
            self.reload()
            now = self._clock()
            if self._native_storage:
                self._keychain_transaction("rotate", tuple(targets), now)
                return self.status(now=now)
            self._persist_recovery_veto_before_secret_write()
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
        with self._locked_store():
            self.reload()
            now = self._clock()
            if self._native_storage:
                self._keychain_transaction("revoke", tuple(targets), now)
                return self.status(now=now)
            self._persist_recovery_veto_before_secret_write()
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

    def set_remote_switch(self, enabled: bool, *, auto_close_hours: float | None = None,
                          confirm_permanent: bool = False,
                          expected_generation: Any = _NO_REMOTE_EXPECTATION,
                          expected_allowed: Any = _NO_REMOTE_EXPECTATION) -> dict[str, Any]:
        with self._locked_store():
            self._refresh_meta()
            if type(enabled) is not bool:
                raise ValueError("invalid_enabled")
            if enabled and self._emergency_closed.is_set():
                raise RemoteSwitchConflict("emergency_stop")
            now = self._clock()
            # New clients opt in using a separate admin action, so an old service
            # cannot silently ignore the precondition. A close never depends on CAS.
            if enabled and (expected_generation is not _NO_REMOTE_EXPECTATION or
                            expected_allowed is not _NO_REMOTE_EXPECTATION):
                if (type(expected_allowed) is not bool or
                        not (isinstance(expected_generation, str)
                             and re.fullmatch(r"[0-9a-f]{32}", expected_generation))):
                    raise ValueError("invalid_remote_expectation")
                # _read_meta is intentionally lenient for legacy callers. A CAS
                # must not mistake corrupt/missing storage for an initial null epoch.
                try:
                    if self._native_storage:
                        raise TokenStorageError()  # Windows file-pair CAS only; no claim for Keychain
                    raw_meta = self._strict_file_pair()
                    if (not isinstance(raw_meta, dict) or type(raw_meta.get("schema_version")) is not int
                            or raw_meta["schema_version"] != 1
                            or type(raw_meta.get("remote_enabled")) is not bool
                            or raw_meta.get("remote_generation") != expected_generation):
                        raise RemoteSwitchConflict("remote_switch_changed")
                    raw_hours = raw_meta.get("auto_close_hours")
                    raw_expiry = raw_meta.get("remote_expires_at")
                    if (type(raw_hours) not in (int, float) or not math.isfinite(raw_hours)
                            or not 0 <= raw_hours <= MAX_AUTO_CLOSE_HOURS
                            or raw_expiry is not None and (type(raw_expiry) not in (int, float)
                                or not math.isfinite(raw_expiry) or not 0 <= raw_expiry <= 253402300799
                                or raw_expiry - now > MAX_AUTO_CLOSE_HOURS * 3600 + 60)):
                        raise RemoteSwitchConflict("remote_switch_changed")
                    if raw_meta["remote_enabled"] and (expected_generation is None or not (
                            raw_hours == 0 and raw_meta.get("remote_auto_close_mode") == "permanent"
                            and raw_meta.get("remote_permanent_confirmed") is True and raw_expiry is None
                            or raw_hours > 0 and raw_meta.get("remote_auto_close_mode") == "timed"
                            and raw_expiry is not None)):
                        raise RemoteSwitchConflict("remote_switch_changed")
                except (OSError, json.JSONDecodeError, UnicodeError, OverflowError) as exc:
                    raise RemoteSwitchConflict("remote_switch_changed") from exc
                self.reload()  # force the persisted generation, not just a cached fingerprint
                current_allowed, _ = self.is_remote_allowed(now=now)
                if (self._meta.get("remote_generation") != expected_generation or
                        current_allowed is not expected_allowed):
                    raise RemoteSwitchConflict("remote_switch_changed")
            raw = self._meta.get("auto_close_hours", DEFAULT_AUTO_CLOSE_HOURS) if auto_close_hours is None else auto_close_hours
            if isinstance(raw, bool):
                raise ValueError("invalid_auto_close_hours")
            hours = float(raw)
            if not math.isfinite(hours) or not 0 <= hours <= MAX_AUTO_CLOSE_HOURS:
                raise ValueError("invalid_auto_close_hours")
            if 0 < hours < MIN_AUTO_CLOSE_HOURS:
                hours = MIN_AUTO_CLOSE_HOURS
            permanent = hours == 0
            if enabled and permanent and confirm_permanent is not True:
                raise ValueError("permanent_confirmation_required")
            if enabled and self._meta.get("credential_recovery_required", False) is not False:
                raise TokenStorageError()
            self._meta["auto_close_hours"] = hours
            self._meta["remote_auto_close_mode"] = "permanent" if permanent else "timed"
            self._meta["remote_permanent_confirmed"] = enabled and permanent
            self._meta["remote_enabled"] = enabled
            # A new random epoch, not clock precision, invalidates pending remote grants.
            self._meta["remote_generation"] = secrets.token_hex(16)
            self._meta["remote_auto_closed_at"] = None
            if enabled:
                self._meta["remote_enabled_at"] = now
                self._meta["remote_expires_at"] = None if permanent else now + hours * 3600.0
                self._audit("full_access_remote_switch", "success", detail=f"enabled=true,hours={hours}")
            else:
                self._meta["remote_expires_at"] = None
                self._audit("full_access_remote_switch", "success", detail="enabled=false")
            if not self._native_storage and self._missing_file(self.meta_path) and self._missing_file(self.secrets_path):
                # Fresh-store close must leave a complete, empty pair. Do not
                # repair any partial pre-existing state by inventing credentials.
                self._write_secrets({scope: None for scope in VALID_TOKEN_SCOPES})
            self._write_meta(self._meta)
            return self.status(now=now)

    def latch_emergency_close(self) -> None:
        # Local authorization veto must work even when the disk is unavailable.
        self._emergency_closed.set()

    def emergency_close(self) -> None:
        self.latch_emergency_close()
        with self._locked_store():
            snapshot = self.set_remote_switch(False)
            try:
                persisted = json.loads(self.meta_path.read_text(encoding="utf-8"))
                if (not isinstance(persisted, dict)
                        or persisted.get("remote_enabled") is not False
                        or persisted.get("remote_expires_at") is not None
                        or persisted.get("remote_permanent_confirmed") is not False
                        or persisted.get("remote_generation") != snapshot["remote_generation"]):
                    raise TokenStorageError()
            except (OSError, ValueError, TypeError, KeyError):
                raise TokenStorageError() from None

    def is_remote_allowed(self, *, now: float | None = None) -> tuple[bool, str]:
        if self._emergency_closed.is_set():
            return False, "remote_access_disabled"
        with self._locked_store():
            self._refresh_meta()
            if self._emergency_closed.is_set():
                return False, "remote_access_disabled"
            current = self._clock() if now is None else float(now)
            if self._meta.get("credential_recovery_required", False) is not False:
                return False, "remote_access_disabled"
            if self._meta.get("remote_enabled") is not True:
                if self._meta.get("remote_auto_closed_at"):
                    return False, "remote_access_expired"
                return False, "remote_access_disabled"
            expires_at = self._meta.get("remote_expires_at")
            hours = self._meta.get("auto_close_hours")
            if (hours == 0 and self._meta.get("remote_auto_close_mode") == "permanent"
                    and self._meta.get("remote_permanent_confirmed") is True and expires_at is None):
                return True, ""
            try:
                valid = (self._meta.get("remote_auto_close_mode") == "timed"
                         and hours > 0 and expires_at is not None
                         and not isinstance(expires_at, bool) and math.isfinite(float(expires_at)))
            except (TypeError, ValueError, OverflowError):
                valid = False
            if not valid:
                return False, "remote_access_disabled"
            if current >= float(expires_at):
                self._meta["remote_enabled"] = False
                self._meta["remote_expires_at"] = None
                self._meta["remote_auto_closed_at"] = current
                self._write_meta(self._meta)
                self._audit("full_access_remote_auto_closed", "success", detail="reason=ttl_expired")
                return False, "remote_access_expired"
            return True, ""

    def admit_remote_epoch(self, *, now: float | None = None) -> tuple[str | None, str]:
        """Capture the currently allowed generation under the shared store lock."""
        if self._emergency_closed.is_set():
            return None, "remote_access_disabled"
        with self._locked_store():
            allowed, reason = self.is_remote_allowed(now=now)
            epoch = self._meta.get("remote_generation")
            if not allowed or self._emergency_closed.is_set():
                return None, reason or "remote_access_disabled"
            if not isinstance(epoch, str) or len(epoch) != 32 or any(c not in "0123456789abcdef" for c in epoch):
                return None, "remote_access_disabled"
            return epoch, ""

    def validate_remote_epoch(self, expected: str | None, *, now: float | None = None) -> tuple[bool, str]:
        # The epoch is sampled from persisted switch state only while its allow
        # decision is live. An old admitted principal is never rebound.
        if self._emergency_closed.is_set():
            return False, "remote_access_disabled"
        with self._locked_store():
            current, reason = self.admit_remote_epoch(now=now)
            if current is None:
                return False, reason
            if self._emergency_closed.is_set() or not isinstance(expected, str) or expected != current:
                return False, "remote_access_epoch_changed"
            return True, ""

    @contextmanager
    def remote_epoch_commit_guard(self, expected: str | None):
        """Serialize a bounded local commit with switch changes.

        Caller owns its resource/transaction lock first. Never call other
        stores, OAuth, user interaction or network while this guard is held.
        """
        if self._emergency_closed.is_set():
            raise RemoteEpochRevoked("Public full-access admission was revoked or expired.")
        with self._locked_store():
            if not self.validate_remote_epoch(expected)[0]:
                raise RemoteEpochRevoked("Public full-access admission was revoked or expired.")
            yield

    @staticmethod
    def _principal(scope: TokenScope, credential: str, instance: str | None, remote_epoch: str | None = None) -> ClientScope:
        # Instance and domain are part of the generation as well as explicit identity.
        material = "\0".join((instance or "", scope, credential)).encode("ascii")
        return ClientScope(f"full-access-{scope}", sha256(material).hexdigest(), instance, remote_epoch)

    def validate_principal(self, principal: ClientScope, *, instance: str) -> bool:
        if principal.instance != instance:
            return False
        scope = next((s for s in VALID_TOKEN_SCOPES if principal.label == f"full-access-{s}"), None)
        if scope is None:
            return False
        if scope == "public_tunnel" and self._emergency_closed.is_set():
            return False
        with self._locked_store():
            self._refresh_meta()
            # A damaged pair may retain raw tokens solely so explicit revoke
            # can erase them. They must not authorize pending operations.
            if self._meta.get("credential_recovery_required", False) is not False:
                return False
            if scope == "public_tunnel":
                if not self.validate_remote_epoch(principal.remote_epoch)[0]:
                    return False
            elif principal.remote_epoch is not None:
                return False
            token = self._tokens.get(scope)
            if principal.antigravity_profile is not None and (
                principal.agent_kind != "antigravity" or principal.agent_profile != principal.antigravity_profile
            ):
                return False
            child_kind = principal.agent_kind
            child_profile = principal.agent_profile
            if child_profile is not None:
                if (
                    not token
                    or scope != "local_http"
                    or child_kind not in instance_identity.SUPPORTED_INSTANCE_KINDS
                ):
                    return False
                try:
                    token = instance_identity.local_credential(token, child_kind, child_profile)
                except ValueError:
                    return False
            elif principal.antigravity_profile is not None:
                return False
            return bool(token and secrets.compare_digest(principal.generation, self._principal(scope, token, instance).generation))

    def authenticate(
        self,
        presented: bytes,
        request_scope: TokenScope,
        *,
        now: float | None = None,
        instance: str | None = None,
        expected_remote_epoch: str | None = None,
    ) -> tuple[ClientScope | None, str | None]:
        """Authenticate Authorization header value strictly within request_scope.

        For ``public_tunnel``, the Remote Access Master Switch is checked FIRST; when
        closed or expired, even a valid token is rejected with ``remote_access_disabled``
        or ``remote_access_expired``.
        """
        if request_scope not in VALID_TOKEN_SCOPES:
            return None, "invalid_scope"
        if request_scope == "public_tunnel" and self._emergency_closed.is_set():
            return None, "remote_access_disabled"
        with self._locked_store():
            self._refresh_meta()
            if self._meta.get("credential_recovery_required", False) is not False:
                # Reserve both scoped prefixes even on the wrong ingress.
                # The explicit denial prevents legacy/OAuth fallback for a
                # damaged scoped credential; unrelated local bearers retain
                # their independent authorization mechanism.
                if any(presented.startswith(b"Bearer " + prefix.encode("ascii")) for prefix in TOKEN_PREFIX.values()):
                    return None, "token_storage_unavailable"
                if request_scope == "public_tunnel":
                    return None, "remote_access_disabled"
                return None, None
            if instance_identity.is_instance_http_header(presented):
                # Reserve the child namespace even on malformed, revoked or
                # cross-ingress requests. Do not fall back to OAuth or legacy.
                if request_scope != "local_http" or not self._tokens.get("local_http"):
                    return None, "scoped_token_inactive"
                try:
                    parsed_child = instance_identity.parse_http_credential(
                        presented, self._tokens.get("local_http"), request_scope=request_scope
                    )
                except ValueError:
                    return None, "scoped_token_inactive"
                if parsed_child is None:
                    return None, "scoped_token_inactive"
                child_kind, child_profile = parsed_child
                derived = instance_identity.local_credential(
                    self._tokens["local_http"], child_kind, child_profile
                )
                base = self._principal(request_scope, derived, instance)
                if child_kind == "antigravity":
                    return ClientScope(
                        base.label, base.generation, instance,
                        antigravity_profile=child_profile,
                        agent_kind=child_kind,
                        agent_profile=child_profile,
                    ), None
                return ClientScope(
                    base.label, base.generation, instance,
                    agent_kind=child_kind,
                    agent_profile=child_profile,
                ), None
            epoch = None
            if request_scope == "public_tunnel":
                epoch, reason = self.admit_remote_epoch(now=now)
                if epoch is None:
                    return None, reason
                if expected_remote_epoch is not None and epoch != expected_remote_epoch:
                    return None, "remote_access_epoch_changed"
            expected = self._tokens.get(request_scope)
            if not expected:
                if self._native_storage and any(presented.startswith(b"Bearer " + prefix.encode("ascii")) for prefix in TOKEN_PREFIX.values()):
                    return None, "token_storage_unavailable" if self._keychain_error else "scoped_token_inactive"
                return None, None
            expected_bytes = b"Bearer " + expected.encode("ascii")
            if secrets.compare_digest(presented, expected_bytes):
                return self._principal(request_scope, expected, instance, epoch), None
            if self._native_storage and any(presented.startswith(b"Bearer " + prefix.encode("ascii")) for prefix in TOKEN_PREFIX.values()):
                return None, "scoped_token_inactive"
            return None, None

    def record_usage(self, scope: TokenScope, *, source: str, tool: str, force_flush: bool = False) -> None:
        if scope not in VALID_TOKEN_SCOPES:
            return
        with self._locked_store():
            self._refresh_meta()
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
        with self._locked_store():
            current = self._clock() if now is None else float(now)
            # Trigger auto-close transition cleanly on status poll too.
            if self._emergency_closed.is_set():
                self._refresh_meta()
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
            recovery = self._meta.get("credential_recovery_required", False) is not False
            return {
                "credential_recovery_required": recovery,
                "remote_enabled": not recovery and bool(self._meta.get("remote_enabled", False)),
                "remote_allowed": remote_allowed,
                "remote_reason": remote_reason,
                "remote_enabled_at": self._meta.get("remote_enabled_at"),
                "remote_generation": self._meta.get("remote_generation"),
                "auto_close_hours": self._meta.get("auto_close_hours", DEFAULT_AUTO_CLOSE_HOURS),
                "remote_auto_close_mode": self._meta.get("remote_auto_close_mode"),
                "remote_permanent_confirmed": self._meta.get("remote_permanent_confirmed") is True,
                "remote_expires_at": expires_at,
                "remote_remaining_s": remaining_s,
                "remote_auto_closed_at": self._meta.get("remote_auto_closed_at"),
                "scopes": scopes_out,
                "legacy_onetime_supported": True,
                "token_storage_error": self._keychain_error if self._native_storage else "token_storage_unavailable" if recovery else None,
                "token_rotation_required": [scope for scope in VALID_TOKEN_SCOPES if self._native_storage and (
                    self._binding is None or self._pending is None
                    or self._binding["scopes"][scope]["state"] == "rotation_required"
                    or scope in self._pending["scopes"] or scope in _PROCESS_DENIED.get(self.state_dir, set())
                    or (self._binding["scopes"][scope]["state"] == "active" and not self._tokens.get(scope)))],
            }
