"""Standard MCP OAuth 2.1 (RFC 9728, RFC 8414, RFC 7591, CIMD, PKCE S256, RFC 8707/9207)."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from base64 import urlsafe_b64encode
from collections import OrderedDict, deque
import asyncio
import ipaddress
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from starlette.datastructures import Headers
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .state_migration import LEGACY_POLICY_DIR_NAME
from .endpoint import ENDPOINT
from .platform_compat import get_app_state_dir
from .private_files import read_private_bytes, write_private_bytes_posix
from .state import LocalState, dpapi
from .desktop_auth import ClientScope
from .cimd_transport import CIMD_TIMEOUT_SECONDS, fetch_cimd_document, parse_cimd_url
from . import oauth_ui


MCP_SCOPE = "mcp:tools"
ACCESS_TOKEN_TTL_SECONDS = 3600
REFRESH_TOKEN_TTL_SECONDS = 30 * 24 * 3600
# When the user opts in to persisting Full Access refresh tokens
# (DPAPI-encrypted, separate file), they live shorter than safe-mode ones:
# the credential they renew is far more powerful.
FULL_REFRESH_TOKEN_TTL_SECONDS = 7 * 24 * 3600
AUTH_CODE_TTL_SECONDS = 120
PENDING_AUTH_TTL_SECONDS = 300
MAX_PENDING_AUTH_ATTEMPTS = 5
OAUTH_BODY_TIMEOUT_SECONDS = 10
OAUTH_MAX_BODY_FRAMES = 2048
# Sliding windows cap accepted requests, not unique attacker-controlled keys.
# A tunnel may expose only its actual socket peer; therefore peers share a more
# conservative bucket. Never trust an X-Forwarded-* header for attribution.
OAUTH_RATE_LIMITS = {
    "authorize_request": (60, 30, 10),
    "register_request": (60, 60, 20),
    "authorize_post": (60, 60, 20),
    "authorize_client": (300, 12, 3),
}
MAX_PENDING_AUTHORIZATIONS = 1
OAUTH_GUESS_WINDOW_SECONDS = 300


class _OAuthBodyDisconnected(Exception):
    """Client disconnected: stop processing without trying to send a response."""

CIMD_CACHE_TTL_SECONDS = 300
MAX_CIMD_CACHE = 256
_CIMD_LOOKUP_SLOTS = threading.BoundedSemaphore(4)
MAX_REGISTERED_CLIENTS = 256
UNAUTHORIZED_DCR_CLIENT_TTL_SECONDS = 3600
UNAUTHORIZED_DCR_EVICT_AFTER_SECONDS = 300
MAX_ACTIVE_TOKENS = 512
# A client whose rotation response was lost to a network drop retries with the
# just-consumed refresh token. Within this window that reads as a retry, not a
# replay: the token redeems again inside the same family instead of revoking
# the whole session. Reuse after the window still revokes the family.
REFRESH_RETRY_GRACE_SECONDS = 60

_CODE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43,128}$")
_CODE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")
_TOKEN_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_logger = logging.getLogger(__name__)
_DCR_STORE_LOCK = threading.Lock()


@contextmanager
def _dcr_store_lock(path: Path):
    # Serialize the shared DCR registry across processes. A busy lock fails
    # quickly instead of blocking the ASGI event loop or losing active clients.
    if not _DCR_STORE_LOCK.acquire(blocking=False):
        raise OSError("DCR registry busy")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(str(path) + ".lock", "a+b") as stream:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.lockf(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB, 1)
            try:
                yield
            finally:
                stream.seek(0)
                if os.name == "nt":
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.lockf(stream.fileno(), fcntl.LOCK_UN, 1)
    finally:
        _DCR_STORE_LOCK.release()


def _hash_token(token: str) -> str:
    return sha256(token.encode("ascii")).hexdigest()


def default_user_data_dir() -> Path:
    """Return the fixed user data directory isolated from program binaries."""
    return get_app_state_dir()


def default_oauth_clients_path() -> Path:
    """Return a fixed absolute path for persisted DCR client registrations."""
    return default_user_data_dir() / "oauth-clients.json"


def default_oauth_access_tokens_path() -> Path:
    """Return a fixed absolute path for persisted SHA-256 hashed access tokens."""
    return default_user_data_dir() / "oauth-access-tokens.json"


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write bytes to path using a temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{secrets.token_hex(8)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            if os.name != "nt":
                os.fchmod(handle.fileno(), 0o600)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_oauth_private_bytes(path: Path, data: bytes) -> None:
    if os.name != "nt":
        write_private_bytes_posix(path, data, replace=True)
    else:
        _atomic_write_bytes(path, data)


def _describe_uri_diff(expected: str, actual: str) -> str:
    """Return a concise character-level mismatch summary for two URIs."""
    if expected == actual:
        return "exact_match"
    limit = min(len(expected), len(actual))
    first_diff = next((i for i in range(limit) if expected[i] != actual[i]), limit)
    return (
        f"first_diff_at={first_diff} "
        f"(expected_len={len(expected)}, actual_len={len(actual)}, "
        f"expected_tail={expected[max(0, first_diff - 8):first_diff + 24]!r}, "
        f"actual_tail={actual[max(0, first_diff - 8):first_diff + 24]!r})"
    )


@dataclass(frozen=True)
class OAuthEndpoints:
    """Canonical public URLs and local route sets for the single MCP/OAuth listener."""

    public_mcp_url: str
    origin: str
    prefix: str
    mcp_path: str
    issuer: str
    resource: str
    resource_metadata_url: str
    authorization_server_metadata_url: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str
    mcp_paths: frozenset[str]
    prm_paths: frozenset[str]
    asm_paths: frozenset[str]
    authorize_paths: frozenset[str]
    token_paths: frozenset[str]
    register_paths: frozenset[str]

    @classmethod
    def from_public_url(cls, public_url: str) -> OAuthEndpoints:
        parsed = urlsplit(public_url)
        if parsed.scheme not in {"https", "http"} or not parsed.netloc or not parsed.path or parsed.path == "/":
            raise ValueError("Public MCP URL must include scheme, host, and endpoint path.")
        origin = f"{parsed.scheme}://{parsed.netloc}"
        mcp_path = parsed.path.rstrip("/")
        if mcp_path.endswith("/mcp"):
            prefix = mcp_path[:-len("/mcp")]
        else:
            prefix = mcp_path.rsplit("/", 1)[0]
        issuer = f"{origin}{prefix}"
        resource = f"{origin}{mcp_path}"

        mcp_paths = {"/mcp", mcp_path}
        prm_paths = {
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
            f"/.well-known/oauth-protected-resource{mcp_path}",
        }
        asm_paths = {
            "/.well-known/oauth-authorization-server",
        }
        authorize_paths = {"/authorize"}
        token_paths = {"/token"}
        register_paths = {"/register"}
        if prefix:
            prm_paths.update({
                f"{prefix}/.well-known/oauth-protected-resource",
                f"{prefix}/.well-known/oauth-protected-resource/mcp",
            })
            asm_paths.update({
                f"{prefix}/.well-known/oauth-authorization-server",
                f"/.well-known/oauth-authorization-server{prefix}",
            })
            authorize_paths.add(f"{prefix}/authorize")
            token_paths.add(f"{prefix}/token")
            register_paths.add(f"{prefix}/register")

        return cls(
            public_mcp_url=resource,
            origin=origin,
            prefix=prefix,
            mcp_path=mcp_path,
            issuer=issuer,
            resource=resource,
            resource_metadata_url=f"{issuer}/.well-known/oauth-protected-resource",
            authorization_server_metadata_url=f"{issuer}/.well-known/oauth-authorization-server",
            authorization_endpoint=f"{issuer}/authorize",
            token_endpoint=f"{issuer}/token",
            registration_endpoint=f"{issuer}/register",
            mcp_paths=frozenset(mcp_paths),
            prm_paths=frozenset(prm_paths),
            asm_paths=frozenset(asm_paths),
            authorize_paths=frozenset(authorize_paths),
            token_paths=frozenset(token_paths),
            register_paths=frozenset(register_paths),
        )


def resolve_public_mcp_url(
    *,
    explicit_url: str | None = None,
    state: LocalState | None = None,
    port: int = ENDPOINT.bind_port,
    ssh_state_dir: Path | None = None,
) -> str:
    """Resolve the canonical public MCP URL without mutating any local config."""
    candidates: list[str] = []
    if explicit_url:
        candidates.append(explicit_url.strip())
    if explicit_url is None:
        from .custom_domain import load_custom_domain_config
        custom_cfg = load_custom_domain_config()
        if custom_cfg.get("enabled") and custom_cfg.get("url"):
            candidates.append(str(custom_cfg["url"]).strip())
    if state is not None:
        configured = state.config.get("public_url")
        if isinstance(configured, str) and configured.strip():
            candidates.append(configured.strip())
    for env_key in ("OPEN_COMPUTERUSE_PUBLIC_URL", "GEMINI_MCP_PUBLIC_URL"):
        env_url = os.environ.get(env_key, "").strip()
        if env_url:
            candidates.append(env_url)

    for candidate in candidates:
        parsed = urlsplit(candidate)
        if parsed.scheme in {"https", "http"} and parsed.netloc and parsed.path not in {"", "/"}:
            return candidate

    ssh_dir = ssh_state_dir or (Path(__file__).resolve().parents[2] / ".state" / "ssh-v2")
    dpapi_path = ssh_dir / "public-url.dpapi"
    if dpapi_path.is_file():
        try:
            url = dpapi(dpapi_path.read_bytes(), protect=False).decode("ascii").strip()
            parsed = urlsplit(url)
            gateway_path = ssh_dir / "gateway.json"
            if gateway_path.is_file():
                gateway = json.loads(gateway_path.read_text(encoding="utf-8-sig"))
                origin = gateway.get("origin", "").rstrip("/")
                if origin and urlsplit(origin).netloc != parsed.netloc:
                    raise ValueError("public-url.dpapi netloc does not match gateway.json")
            if parsed.scheme == "https" and parsed.netloc and parsed.path not in {"", "/"}:
                return url
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError):
            pass

    return f"http://{ENDPOINT.bind_host}:{port}{ENDPOINT.path}"


def validate_redirect_uri(uri: str) -> str:
    """Allow only HTTPS redirect URIs or HTTP loopback callbacks (no fragments)."""
    if not isinstance(uri, str) or not uri or not uri.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in uri):
        raise ValueError("Invalid redirect_uri.")
    if "#" in uri:
        raise ValueError("redirect_uri must not contain a fragment.")
    parsed = urlsplit(uri)
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("redirect_uri must not contain userinfo.")
    if parsed.scheme == "https":
        if not parsed.hostname or "*" in parsed.hostname:
            raise ValueError("HTTPS redirect_uri requires a valid hostname.")
        return uri
    if parsed.scheme == "http":
        if parsed.hostname not in _LOOPBACK_HOSTS:
            raise ValueError("HTTP redirect_uri is restricted to loopback hosts.")
        return uri
    raise ValueError("Unsupported redirect_uri scheme.")


def is_cimd_client_id(client_id: str) -> bool:
    """Return True for syntactically eligible public HTTPS CIMD URLs."""
    try:
        parse_cimd_url(client_id)
        return True
    except (ValueError, TypeError):
        return False


def default_cimd_fetcher(url: str) -> dict:
    return fetch_cimd_document(url)


@dataclass(frozen=True)
class OAuthClient:
    client_id: str
    redirect_uris: tuple[str, ...]
    client_name: str
    token_endpoint_auth_method: str = "none"
    client_secret_hash: str | None = None
    is_cimd: bool = False
    grant_types: tuple[str, ...] = ("authorization_code", "refresh_token")
    response_types: tuple[str, ...] = ("code",)
    client_id_issued_at: int = 0
    issuer: str | None = None
    authorized_at: int = 0
    last_used_at: int = 0


@dataclass
class PendingAuthorization:
    req_id: str
    client: OAuthClient
    redirect_uri: str
    code_challenge: str
    resource: str
    scope: str
    state: str = field(repr=False)
    local_code: str = field(repr=False)
    expires_at: float
    issuer: str
    source: str
    local_nonce: str = field(repr=False)
    local_approved: bool = False
    remote_guard: Callable[[], bool] | None = field(default=None, repr=False, compare=False)
    attempts: int = 0


@dataclass(frozen=True)
class AuthorizationCode:
    code: str
    client_id: str
    redirect_uri: str
    code_challenge: str
    resource: str
    scope: str
    expires_at: float
    token_endpoint_auth_method: str | None = None
    client_secret_hash: str | None = field(default=None, repr=False)
    is_cimd: bool | None = None
    remote_guard: Callable[[], bool] | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class AccessTokenRecord:
    token_hash: str
    client_id: str
    scope: str
    issuer: str
    audience: str
    family_id: str
    expires_at: float
    access_mode: str = "safe"
    token_endpoint_auth_method: str | None = None
    client_secret_hash: str | None = field(default=None, repr=False)
    is_cimd: bool | None = None
    emergency_epoch: str | None = None


@dataclass(frozen=True)
class RefreshTokenRecord:
    token: str
    client_id: str
    scope: str
    issuer: str
    audience: str
    family_id: str
    expires_at: float
    # Which mode issued this token. A refresh token must only ever redeem in
    # the mode that issued it; otherwise a safe-mode token could mint
    # Full Access credentials. Legacy persisted items have no field and are
    # treated as safe-mode only.
    access_mode: str = "safe"
    token_endpoint_auth_method: str | None = None
    client_secret_hash: str | None = field(default=None, repr=False)
    is_cimd: bool | None = None
    emergency_epoch: str | None = None


@dataclass(frozen=True)
class UsedRefreshToken:
    """A consumed refresh token, kept for replay detection and idempotent retry grace."""

    record: RefreshTokenRecord
    used_at: float
    replacement_refresh_token: str | None = field(default=None, repr=False)
    replacement_access_token: str | None = field(default=None, repr=False)
    replacement_expires_at: float = 0.0
    replacement_scope: str = ""


def _s256_challenge(verifier: str) -> str:
    return urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")


def _append_query_params(url: str, params: dict[str, str]) -> str:
    parsed = urlsplit(url)
    existing = parse_qsl(parsed.query, keep_blank_values=True)
    merged = existing + [(k, v) for k, v in params.items() if v is not None]
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(merged), parsed.fragment))


def _no_store_json(payload: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        payload,
        status_code=status_code,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _oauth_error(error: str, description: str, status_code: int = 400) -> JSONResponse:
    return _no_store_json({"error": error, "error_description": description}, status_code=status_code)


class OAuthServer:
    """In-process OAuth 2.1 Authorization Server + PRM/ASM provider for the single MCP listener."""

    def __init__(
        self,
        endpoints: OAuthEndpoints,
        *,
        state: LocalState | None = None,
        access_mode: str = "safe",
        persist_tokens: bool = True,
        persist_access_tokens: bool = True,
        clients_path: Path | None = None,
        access_tokens_path: Path | None = None,
        refresh_tokens_path: Path | None = None,
        cimd_fetcher: Callable[[str], dict] | None = None,
        on_pending_code: Callable[[PendingAuthorization], None] | None = None,
        stop_check: Callable[[], bool] | None = None,
    ) -> None:
        self.endpoints = endpoints
        self.state = state
        self.access_mode = access_mode
        self.persist_tokens = persist_tokens and state is not None
        self.persist_access_tokens = persist_access_tokens
        self._clients_path = Path(os.path.abspath(clients_path or default_oauth_clients_path()))
        if access_tokens_path is not None:
            self._access_tokens_path = Path(os.path.abspath(access_tokens_path))
        elif clients_path is not None:
            self._access_tokens_path = self._clients_path.parent / "oauth-access-tokens.json"
        else:
            self._access_tokens_path = default_oauth_access_tokens_path()
        self._refresh_tokens_path = Path(os.path.abspath(refresh_tokens_path)) if refresh_tokens_path is not None else None
        self._emergency_veto_path = self._access_tokens_path.with_name(self._access_tokens_path.name + ".full-stop.json")
        self._emergency_epoch = None
        self._emergency_epoch_valid = True
        if self.access_mode == "full" and (self.persist_access_tokens or self.persist_tokens):
            try:
                self._emergency_epoch = self._read_emergency_epoch()
            except (OSError, ValueError, TypeError):
                self._emergency_epoch_valid = False
        self.cimd_fetcher = cimd_fetcher or default_cimd_fetcher
        self.on_pending_code = on_pending_code
        self._stopped = False
        self._stop_check = stop_check
        self._progress_lock = threading.Lock()
        self._auth_progress: dict | None = None
        self._lock = threading.RLock()
        self._clients: OrderedDict[str, OAuthClient] = OrderedDict()
        self._cimd_cache: dict[str, tuple[float, OAuthClient]] = {}
        self._pending: dict[str, PendingAuthorization] = {}
        self._rate_events: dict[str, deque[tuple[float, str]]] = {}
        self._guess_failures: deque[float] = deque()
        self._codes: dict[str, AuthorizationCode] = {}
        self._access_tokens: OrderedDict[str, AccessTokenRecord] = OrderedDict()
        self._revoked_token_hashes: set[str] = set()
        self._revoked_families: set[str] = set()
        self._refresh_tokens: OrderedDict[str, RefreshTokenRecord] = OrderedDict()
        self._used_refresh_tokens: OrderedDict[str, UsedRefreshToken] = OrderedDict()
        # Startup does not replace a concurrently changing shared registry.
        try:
            with _dcr_store_lock(self._clients_path):
                self._load_persisted_clients()
        except OSError:
            _logger.warning("OAuth client registry busy; registrations unavailable until refreshed.")
        if self.persist_access_tokens:
            self._load_persisted_access_tokens()
        if self.persist_tokens:
            self._load_persisted_refresh_tokens()

    def _read_emergency_epoch(self) -> str | None:
        try:
            payload = json.loads(read_private_bytes(self._emergency_veto_path).decode("utf-8"))
        except FileNotFoundError:
            return None
        if (not isinstance(payload, dict) or payload.get("schema_version") != 1
                or not isinstance(payload.get("epoch"), str)
                or re.fullmatch(r"[0-9a-f]{32}", payload["epoch"]) is None):
            raise ValueError("invalid_emergency_veto")
        return payload["epoch"]

    def _is_stopped(self) -> bool:
        try:
            if self._stopped or (self._stop_check is not None and bool(self._stop_check())):
                return True
            if self.access_mode == "full" and (self.persist_access_tokens or self.persist_tokens):
                return not self._emergency_epoch_valid or self._read_emergency_epoch() != self._emergency_epoch
            return False
        except Exception:
            return True

    def update_endpoints(self, endpoints: OAuthEndpoints) -> OAuthEndpoints:
        with self._lock:
            if self.endpoints != endpoints:
                self._pending.clear()
            self.endpoints = endpoints
            return self.endpoints

    def www_authenticate_header(self) -> str:
        return f'Bearer resource_metadata="{self.endpoints.resource_metadata_url}", scope="{MCP_SCOPE}"'

    def protected_resource_metadata(self) -> dict:
        return {
            "resource": self.endpoints.resource,
            "authorization_servers": [self.endpoints.issuer],
            "bearer_methods_supported": ["header"],
            "scopes_supported": [MCP_SCOPE],
        }

    def authorization_server_metadata(self) -> dict:
        return {
            "issuer": self.endpoints.issuer,
            "authorization_endpoint": self.endpoints.authorization_endpoint,
            "token_endpoint": self.endpoints.token_endpoint,
            "registration_endpoint": self.endpoints.registration_endpoint,
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_post"],
            "scopes_supported": [MCP_SCOPE],
            "authorization_response_iss_parameter_supported": True,
            "client_id_metadata_document_supported": True,
        }

    def authenticate_bearer(self, presented: bytes) -> AccessTokenRecord | None:
        if not presented.startswith(b"Bearer "):
            return None
        try:
            token = presented[7:].decode("ascii")
        except UnicodeDecodeError:
            return None
        token_hash = _hash_token(token)
        now = time.time()
        with self._lock:
            if self._is_stopped():
                return None
            record = self._access_tokens.get(token_hash)
            if record is None:
                return None
            if record.expires_at <= now:
                self._access_tokens.pop(token_hash, None)
                self._revoked_token_hashes.add(token_hash)
                if self.persist_access_tokens:
                    self._save_persisted_access_tokens_locked()
                return None
            if not secrets.compare_digest(record.token_hash, token_hash):
                return None
            if (
                record.issuer != self.endpoints.issuer
                or record.audience != self.endpoints.resource
                or record.access_mode != self.access_mode
                or self._record_binding_locked(record, record.issuer) is None
            ):
                return None
            return record

    @staticmethod
    def full_access_principal(record: AccessTokenRecord, *, instance: str, request_scope: str, remote_epoch: str | None = None) -> ClientScope:
        if request_scope not in {"local_http", "public_tunnel"} or record.access_mode != "full":
            raise ValueError("Invalid full-access OAuth principal.")
        # A second digest binds the specific token, family, issuer, audience and source.
        # No bearer or bearer hash is placed in the principal or passed to tools.
        generation = sha256(json.dumps([
            instance, request_scope, record.token_hash, record.client_id, record.family_id,
            record.issuer, record.audience, record.access_mode,
        ], ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest()
        return ClientScope(f"full-access-oauth-{request_scope}", generation, instance, remote_epoch if request_scope == "public_tunnel" else None)

    def validate_full_access_principal(self, principal: ClientScope, *, instance: str) -> bool:
        if self.access_mode != "full" or principal.instance != instance:
            return False
        scope = next((s for s in ("local_http", "public_tunnel") if principal.label == f"full-access-oauth-{s}"), None)
        if scope is None:
            return False
        with self._lock:
            if self._is_stopped():
                return False
            now = time.time()
            # Bounded by MAX_ACTIVE_TOKENS. Never retain a live bearer to revalidate.
            for record in self._access_tokens.values():
                if (record.expires_at <= now or record.family_id in self._revoked_families
                        or record.token_hash in self._revoked_token_hashes
                        or record.issuer != self.endpoints.issuer or record.audience != self.endpoints.resource
                        or record.access_mode != self.access_mode
                        or self._record_binding_locked(record, record.issuer) is None):
                    continue
                real = self.full_access_principal(record, instance=instance, request_scope=scope)
                if secrets.compare_digest(real.generation, principal.generation):
                    return True
        return False

    def handles_path(self, path: str) -> bool:
        ep = self.endpoints
        return (
            path in ep.prm_paths
            or path in ep.asm_paths
            or path in ep.register_paths
            or path in ep.authorize_paths
            or path in ep.token_paths
        )

    @staticmethod
    def _peer(scope) -> str:
        try:
            address = ipaddress.ip_address(scope["client"][0])
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            return str(address)
        except (KeyError, IndexError, ValueError, TypeError):
            return "unknown"

    @classmethod
    def _request_source(cls, scope) -> str:
        route = scope.get("_ocu_oauth_route")
        if route not in {"local_http", "public_tunnel"}:
            route = "unknown"
        host = scope.get("_ocu_oauth_host")
        if not isinstance(host, str): host = "unknown"
        return f"{route} via actual socket peer {cls._peer(scope)} (Host {host})"

    def _rate_allowed_locked(self, category, key) -> bool:
        window, overall, per_key = OAUTH_RATE_LIMITS[category]
        now = time.monotonic()
        events = self._rate_events.setdefault(category, deque())
        while events and events[0][0] <= now - window:
            events.popleft()
        if len(events) >= overall or sum(item == key for _, item in events) >= per_key:
            return False
        events.append((now, key))
        return True

    def _limiter(self, category, scope) -> bool:
        with self._lock:
            return self._rate_allowed_locked(category, self._peer(scope))

    @staticmethod
    def _limited_response() -> Response:
        return JSONResponse({"error": "rate_limited", "error_description": "Too many OAuth requests; try again later."},
                            status_code=429, headers={"Retry-After": "60", "Cache-Control": "no-store"})

    @staticmethod
    def _guard_allowed(guard) -> bool:
        if guard is None:
            return True
        try:
            return guard() is True
        except Exception:
            return False

    def _consent_error(self, scope, key, status_code=400):
        # The independent locale renderer owns translation; the fallback permits
        # source-only testing before that compatible renderer is integrated.
        resolver = getattr(self, "_page_locale", None)
        if resolver is None:
            return self._render_error_page(key, status_code=status_code)
        return self._render_error_page(key, status_code=status_code, locale=resolver(scope))

    def _consent_retry(self, scope, pending):
        remaining = MAX_PENDING_AUTH_ATTEMPTS - pending.attempts
        resolver = getattr(self, "_page_locale", None)
        if resolver is None:
            return self._render_consent_page(pending, error_message=f"Code mismatch ({remaining} attempts remaining).", status_code=400)
        return self._render_consent_page(pending, error_message="code_mismatch", remaining_attempts=remaining,
                                         status_code=400, locale=resolver(scope))

    def _prune_pending_locked(self):
        if self._is_stopped():
            self._pending.clear()
            return
        now = time.time()
        for key, pending in tuple(self._pending.items()):
            if (pending.expires_at <= now or pending.issuer != self.endpoints.issuer
                    or pending.resource != self.endpoints.resource or not self._guard_allowed(pending.remote_guard)):
                self._pending.pop(key, None)

    def _guess_allowed_locked(self) -> bool:
        now = time.monotonic()
        while self._guess_failures and self._guess_failures[0] <= now - OAUTH_GUESS_WINDOW_SECONDS:
            self._guess_failures.popleft()
        return len(self._guess_failures) < MAX_PENDING_AUTH_ATTEMPTS

    def local_pending(self) -> dict | None:
        """Only the authenticated, loopback-only admin route may call this."""
        with self._lock:
            self._prune_pending_locked()
            pending = next(iter(self._pending.values()), None)
            if pending is None:
                return None
            return {"req_id": pending.req_id, "nonce": pending.local_nonce,
                    "client_id": pending.client.client_id, "client_name": pending.client.client_name,
                    "redirect_uri": pending.redirect_uri, "resource": pending.resource,
                    "issuer": pending.issuer, "source": pending.source,
                    "expires_at": pending.expires_at, "approved": pending.local_approved,
                    "access_mode": self.access_mode}

    def local_decision(self, command: dict) -> dict:
        """Approve one exact pending request after explicit local operator action.

        The nonce is delivered only by the private admin endpoint, never by the
        public consent page. The six-digit code is released only here, after a
        successful local approval. The public POST consumes the pending request.
        """
        if not isinstance(command, dict) or set(command) != {"req_id", "nonce", "action"}:
            return {"ok": False, "error": "invalid_request"}
        req_id, nonce, action = command["req_id"], command["nonce"], command["action"]
        if not (isinstance(req_id, str) and req_id.isascii() and len(req_id) == 32
                and isinstance(nonce, str) and nonce.isascii() and len(nonce) == 43
                and action in ("approve", "deny")):
            return {"ok": False, "error": "invalid_request"}
        with self._lock:
            self._prune_pending_locked()
            pending = self._pending.get(req_id)
            if pending is None or not secrets.compare_digest(nonce, pending.local_nonce):
                return {"ok": False, "error": "expired_or_mismatched_request"}
            if action == "deny":
                self._pending.pop(req_id, None)
                self._record_auth_progress("denied", client_name=pending.client.client_name)
                return {"ok": True}
            if pending.local_approved or not self._guess_allowed_locked():
                return {"ok": False, "error": "already_approved_or_rate_limited"}
            pending.local_approved = True
            return {"ok": True, "local_code": pending.local_code}

    async def _post_response(self, handler, scope, receive):
        try:
            return await handler(scope, receive)
        except _OAuthBodyDisconnected:
            return None

    async def handle_http(self, scope, receive, send) -> bool:
        """Handle an OAuth/metadata HTTP request if path matches; return True if handled."""
        path = scope["path"]
        method = scope["method"].upper()
        ep = self.endpoints

        if path in ep.prm_paths:
            resp = (
                JSONResponse(self.protected_resource_metadata())
                if method == "GET"
                else Response(status_code=405, headers={"Allow": "GET"})
            )
            await resp(scope, receive, send)
            return True

        if path in ep.asm_paths:
            resp = (
                JSONResponse(self.authorization_server_metadata())
                if method == "GET"
                else Response(status_code=405, headers={"Allow": "GET"})
            )
            await resp(scope, receive, send)
            return True

        if path in ep.register_paths:
            if self._is_stopped():
                await _oauth_error("access_denied", "OAuth service stopped. Restart locally.", 403)(scope, receive, send)
                return True
            resp = (
                await self._post_response(self._handle_register, scope, receive)
                if method == "POST" and self._limiter("register_request", scope)
                else self._limited_response() if method == "POST"
                else Response(status_code=405, headers={"Allow": "POST"})
            )
            if resp is not None:
                await resp(scope, receive, send)
            return True

        if path in ep.authorize_paths:
            if self._is_stopped():
                await self._consent_error(scope, "not_available", 403)(scope, receive, send)
                return True
            if method == "GET":
                if not self._limiter("authorize_request", scope):
                    resp = self._consent_error(scope, "rate_limited", 429)
                else:
                    with self._lock:
                        self._prune_pending_locked()
                        has_pending = bool(self._pending)
                        guess_blocked = not has_pending and not self._guess_allowed_locked()
                    if has_pending:
                        self._record_auth_progress("authorize_rejected", detail="pending_authorization_exists")
                        resp = self._consent_error(scope, "pending_authorization_exists", 429)
                    elif guess_blocked:
                        resp = self._consent_error(scope, "rate_limited", 429)
                    else:
                        resp = await self._handle_authorize_get(scope)
            elif method == "POST":
                resp = (await self._post_response(self._handle_authorize_post, scope, receive)
                        if self._limiter("authorize_post", scope) else self._consent_error(scope, "rate_limited", 429))
            else:
                resp = Response(status_code=405, headers={"Allow": "GET, POST"})
            if resp is not None:
                await resp(scope, receive, send)
            return True

        if path in ep.token_paths:
            if self._is_stopped():
                await _oauth_error("access_denied", "OAuth service stopped. Restart locally.", 403)(scope, receive, send)
                return True
            resp = (
                await self._post_response(self._handle_token, scope, receive)
                if method == "POST"
                else Response(status_code=405, headers={"Allow": "POST"})
            )
            if resp is not None:
                await resp(scope, receive, send)
            return True

        return False

    async def _read_body(self, receive, limit: int = 65536) -> bytes:
        body = bytearray()
        try:
            async with asyncio.timeout(OAUTH_BODY_TIMEOUT_SECONDS):
                for _ in range(OAUTH_MAX_BODY_FRAMES):
                    message = await receive()
                    if message.get("type") == "http.disconnect":
                        raise _OAuthBodyDisconnected()
                    if message.get("type") != "http.request":
                        raise ValueError("Unexpected ASGI message.")
                    chunk = message.get("body", b"")
                    if not isinstance(chunk, bytes) or len(body) + len(chunk) > limit:
                        raise ValueError("Request body too large or invalid.")
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        return bytes(body)
                raise ValueError("Too many request body fragments.")
        except TimeoutError:
            raise ValueError("Request body timed out.") from None

    def _resolve_client(self, client_id: str, *, allow_fetch: bool = False) -> OAuthClient | None:
        if not client_id:
            return None
        with self._lock:
            existing = self._clients.get(client_id)
            current_issuer = self.endpoints.issuer
            if existing is not None:
                if existing.issuer is not None and existing.issuer != current_issuer:
                    return None
                return existing
            cached = self._cimd_cache.get(client_id)
            if cached is not None and cached[0] > time.time():
                return cached[1]
        if not allow_fetch or not is_cimd_client_id(client_id):
            return None
        try:
            started = time.monotonic()
            doc = self.cimd_fetcher(client_id)
            if time.monotonic() - started >= CIMD_TIMEOUT_SECONDS:
                return None
            if not isinstance(doc, dict) or doc.get("client_id") != client_id:
                return None
            raw_uris = doc.get("redirect_uris")
            if not isinstance(raw_uris, list) or not raw_uris or len(raw_uris) > 16:
                return None
            validated_uris = tuple(validate_redirect_uri(u) for u in raw_uris)
            auth_method = doc.get("token_endpoint_auth_method", "none")
            if auth_method != "none":
                # CIMD has no credential-registration mechanism here. Do not
                # treat a claimed confidential client as a public client.
                return None
            name = doc.get("client_name")
            client_name = name if isinstance(name, str) and name.strip() else client_id
            client = OAuthClient(
                client_id=client_id,
                redirect_uris=validated_uris,
                client_name=client_name[:120],
                token_endpoint_auth_method=auth_method,
                is_cimd=True,
            )
        except (ValueError, TypeError, UnicodeError, OSError, json.JSONDecodeError):
            return None
        with self._lock:
            now = time.time()
            for key in [k for k, v in self._cimd_cache.items() if v[0] <= now]:
                self._cimd_cache.pop(key, None)
            while len(self._cimd_cache) >= MAX_CIMD_CACHE:
                self._cimd_cache.pop(next(iter(self._cimd_cache)))
            self._cimd_cache[client_id] = (now + CIMD_CACHE_TTL_SECONDS, client)
        return client

    async def _resolve_client_async(self, client_id: str) -> OAuthClient | None:
        """Run only uncached CIMD lookups off the ASGI loop; never queue unbounded jobs."""
        local = self._resolve_client(client_id)
        if local is not None or not is_cimd_client_id(client_id):
            return local
        slots = _CIMD_LOOKUP_SLOTS
        if not slots.acquire(blocking=False):
            return None
        result = Future()

        def lookup():
            try:
                if result.set_running_or_notify_cancel():
                    try:
                        result.set_result(self._resolve_client(client_id, allow_fetch=True))
                    except Exception:
                        result.set_result(None)
            finally:
                slots.release()

        # DNS resolution can outlast the caller's deadline on some platforms.
        # A daemon worker retains the admission slot until it really exits;
        # no unbounded queue or event-loop stalls even if DNS is stuck.
        worker = threading.Thread(target=lookup, name="ocu-cimd", daemon=True)
        try:
            worker.start()
        except RuntimeError:
            slots.release()
            return None
        try:
            return await asyncio.wait_for(asyncio.wrap_future(result), CIMD_TIMEOUT_SECONDS)
        except (TimeoutError, asyncio.TimeoutError):
            return None

    def _client_has_active_artifacts_locked(self, client_id: str, now: float | None = None) -> bool:
        ts = time.time() if now is None else now
        if any(p.client.client_id == client_id and p.expires_at > ts for p in self._pending.values()):
            return True
        if any(c.client_id == client_id and c.expires_at > ts for c in self._codes.values()):
            return True
        if any(a.client_id == client_id and a.expires_at > ts for a in self._access_tokens.values()):
            return True
        if any(r.client_id == client_id and r.expires_at > ts for r in self._refresh_tokens.values()):
            return True
        return False

    def _prune_locked(self, now: float | None = None) -> bool:
        ts = time.time() if now is None else now
        # Scrub plaintext replacement tokens once outside the retry grace window.
        for rt_key, used in tuple(self._used_refresh_tokens.items()):
            if used.record.expires_at <= ts:
                self._used_refresh_tokens.pop(rt_key, None)
            elif (
                (ts - used.used_at) > REFRESH_RETRY_GRACE_SECONDS
                or used.record.family_id in self._revoked_families
                or (used.replacement_refresh_token and used.replacement_refresh_token not in self._refresh_tokens)
            ) and (used.replacement_access_token is not None or used.replacement_refresh_token is not None):
                self._used_refresh_tokens[rt_key] = UsedRefreshToken(record=used.record, used_at=used.used_at)

        removed_clients = False
        for cid, rec in tuple(self._clients.items()):
            if rec.is_cimd or rec.authorized_at > 0 or rec.client_id_issued_at <= 0:
                continue
            if (ts - rec.client_id_issued_at) > UNAUTHORIZED_DCR_CLIENT_TTL_SECONDS and not self._client_has_active_artifacts_locked(cid, ts):
                self._clients.pop(cid, None)
                removed_clients = True
        return removed_clients

    def _evict_unauthorized_dcr_locked(self, now: float) -> bool:
        candidates = [
            rec for cid, rec in self._clients.items()
            if (
                not rec.is_cimd
                and rec.authorized_at == 0
                and rec.client_id_issued_at > 0
                and (now - rec.client_id_issued_at) >= UNAUTHORIZED_DCR_EVICT_AFTER_SECONDS
                and not self._client_has_active_artifacts_locked(cid, now)
            )
        ]
        if not candidates:
            return False
        candidates.sort(key=lambda r: (r.last_used_at or r.client_id_issued_at, r.client_id_issued_at))
        evicted = False
        for rec in candidates:
            if len(self._clients) < MAX_REGISTERED_CLIENTS:
                break
            self._clients.pop(rec.client_id, None)
            evicted = True
        return evicted

    def _mark_client_authorized_locked(self, client_id: str, now: float) -> None:
        client = self._clients.get(client_id)
        if client is None or client.is_cimd:
            return
        ts = int(now)
        new_auth = client.authorized_at if client.authorized_at > 0 else ts
        if new_auth != client.authorized_at or ts != client.last_used_at:
            self._clients[client_id] = OAuthClient(
                client_id=client.client_id,
                redirect_uris=client.redirect_uris,
                client_name=client.client_name,
                token_endpoint_auth_method=client.token_endpoint_auth_method,
                client_secret_hash=client.client_secret_hash,
                is_cimd=client.is_cimd,
                grant_types=client.grant_types,
                response_types=client.response_types,
                client_id_issued_at=client.client_id_issued_at,
                issuer=client.issuer,
                authorized_at=new_auth,
                last_used_at=ts,
            )
            self._save_persisted_clients_locked()

    def list_clients(self) -> list[dict]:
        """Return safe metadata for all registered DCR clients and active CIMD clients."""
        now = time.time()
        with self._lock:
            self._prune_pending_locked()
            if self._prune_locked(now):
                self._save_persisted_clients_locked()
            access_counts: dict[str, int] = {}
            refresh_counts: dict[str, int] = {}
            for rec in self._access_tokens.values():
                if rec.expires_at > now and rec.family_id not in self._revoked_families:
                    access_counts[rec.client_id] = access_counts.get(rec.client_id, 0) + 1
            for rec in self._refresh_tokens.values():
                if rec.expires_at > now and rec.family_id not in self._revoked_families:
                    refresh_counts[rec.client_id] = refresh_counts.get(rec.client_id, 0) + 1
            seen_ids: set[str] = set()
            items: list[dict] = []
            for rec in self._clients.values():
                seen_ids.add(rec.client_id)
                at_cnt = access_counts.get(rec.client_id, 0)
                rt_cnt = refresh_counts.get(rec.client_id, 0)
                items.append({
                    "client_id": rec.client_id,
                    "client_name": rec.client_name,
                    "redirect_uris": list(rec.redirect_uris),
                    "registered_at": rec.client_id_issued_at,
                    "authorized_at": rec.authorized_at,
                    "last_used_at": rec.last_used_at,
                    "is_cimd": bool(rec.is_cimd),
                    "token_endpoint_auth_method": rec.token_endpoint_auth_method,
                    "active_access_tokens": at_cnt,
                    "active_refresh_tokens": rt_cnt,
                    "has_active_session": (at_cnt + rt_cnt) > 0,
                    "issuer": rec.issuer or self.endpoints.issuer,
                })
            for cid in sorted((set(access_counts) | set(refresh_counts)) - seen_ids):
                at_cnt = access_counts.get(cid, 0)
                rt_cnt = refresh_counts.get(cid, 0)
                items.append({
                    "client_id": cid,
                    "client_name": cid,
                    "redirect_uris": [],
                    "registered_at": 0,
                    "authorized_at": 0,
                    "last_used_at": 0,
                    "is_cimd": is_cimd_client_id(cid),
                    "token_endpoint_auth_method": "none",
                    "active_access_tokens": at_cnt,
                    "active_refresh_tokens": rt_cnt,
                    "has_active_session": (at_cnt + rt_cnt) > 0,
                    "issuer": self.endpoints.issuer,
                })
            items.sort(key=lambda r: (not r["has_active_session"], -(r["last_used_at"] or r["authorized_at"] or r["registered_at"])))
            return items

    def revoke_client(self, client_id: str) -> dict:
        """Revoke all tokens, codes, pending consents, and DCR registration for one client."""
        cid = client_id.strip() if isinstance(client_id, str) else ""
        if not cid or len(cid) > 512:
            return {"ok": False, "error": "invalid_client_id"}
        with self._lock:
            families = {
                rec.family_id for rec in self._access_tokens.values() if rec.client_id == cid
            } | {
                rec.family_id for rec in self._refresh_tokens.values() if rec.client_id == cid
            } | {
                used.record.family_id for used in self._used_refresh_tokens.values() if used.record.client_id == cid
            }
            removed_pending = 0
            for req_id in [k for k, v in self._pending.items() if v.client.client_id == cid]:
                self._pending.pop(req_id, None)
                removed_pending += 1
            removed_codes = 0
            for code_key in [k for k, v in self._codes.items() if v.client_id == cid]:
                self._codes.pop(code_key, None)
                removed_codes += 1
            removed_at = sum(1 for v in self._access_tokens.values() if v.client_id == cid)
            removed_rt = sum(1 for v in self._refresh_tokens.values() if v.client_id == cid)
            for fam in families:
                self._revoke_family_locked(fam)
            removed_reg = self._clients.pop(cid, None) is not None
            self._cimd_cache.pop(cid, None)
            if not (removed_reg or families or removed_pending or removed_codes):
                return {"ok": False, "error": "client_not_found"}
            if removed_reg:
                self._save_persisted_clients_locked()
            if self.persist_access_tokens and (removed_at or families):
                self._save_persisted_access_tokens_locked()
            if self.persist_tokens and (removed_rt or families):
                self._save_persisted_refresh_tokens_locked()
            if self.state is not None:
                self.state.audit("oauth_client_revoke", "L1", "success", 0, client_id="local_user", detail=f"revoked={removed_at + removed_rt} reg={int(removed_reg)}")
            return {
                "ok": True,
                "client_id": cid,
                "revoked_tokens": removed_at + removed_rt,
                "revoked_codes": removed_codes,
                "revoked_pending": removed_pending,
                "removed_registration": removed_reg,
            }

    async def _handle_register(self, scope, receive) -> Response:
        try:
            raw = await self._read_body(receive)
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            return _oauth_error("invalid_client_metadata", "Request body must be valid JSON.")
        if not isinstance(payload, dict):
            return _oauth_error("invalid_client_metadata", "Client metadata must be a JSON object.")

        raw_uris = payload.get("redirect_uris")
        if not isinstance(raw_uris, list) or not raw_uris or len(raw_uris) > 16:
            return _oauth_error("invalid_redirect_uri", "redirect_uris must be a non-empty list.")
        try:
            redirect_uris = tuple(validate_redirect_uri(u) for u in raw_uris)
        except ValueError as exc:
            return _oauth_error("invalid_redirect_uri", str(exc))

        auth_method = payload.get("token_endpoint_auth_method", "none")
        if auth_method not in {"none", "client_secret_post"}:
            return _oauth_error("invalid_client_metadata", "Unsupported token_endpoint_auth_method.")

        grant_types = payload.get("grant_types", ["authorization_code", "refresh_token"])
        if not isinstance(grant_types, list) or not set(grant_types).issubset({"authorization_code", "refresh_token"}):
            return _oauth_error("invalid_client_metadata", "Unsupported grant_types.")

        response_types = payload.get("response_types", ["code"])
        if not isinstance(response_types, list) or not set(response_types).issubset({"code"}):
            return _oauth_error("invalid_client_metadata", "Unsupported response_types.")

        client_name = payload.get("client_name")
        if not isinstance(client_name, str) or not client_name.strip():
            client_name = "MCP Client"
        client_name = client_name.strip()[:120]

        client_id = f"gcu-client-{secrets.token_urlsafe(16)}"
        client_secret: str | None = None
        secret_hash: str | None = None
        if auth_method == "client_secret_post":
            client_secret = f"gcu-secret-{secrets.token_urlsafe(24)}"
            secret_hash = sha256(client_secret.encode("ascii")).hexdigest()

        issued_at = int(time.time())
        try:
            with _dcr_store_lock(self._clients_path), self._lock:
                if self._is_stopped():
                    return _oauth_error("access_denied", "OAuth service stopped. Restart locally.", 403)
                self._load_persisted_clients()
                self._prune_pending_locked()
                pruned = self._prune_locked(float(issued_at))
                if len(self._clients) >= MAX_REGISTERED_CLIENTS:
                    pruned = self._evict_unauthorized_dcr_locked(float(issued_at)) or pruned
                active_issuer = self.endpoints.issuer
                client = OAuthClient(
                    client_id=client_id,
                    redirect_uris=redirect_uris,
                    client_name=client_name,
                    token_endpoint_auth_method=auth_method,
                    client_secret_hash=secret_hash,
                    grant_types=tuple(grant_types),
                    response_types=tuple(response_types),
                    client_id_issued_at=issued_at,
                    issuer=active_issuer,
                )
                if len(self._clients) >= MAX_REGISTERED_CLIENTS:
                    if pruned:
                        self._save_persisted_clients_locked()
                    return _oauth_error("temporarily_unavailable", "Client registration capacity reached; existing clients are retained.", status_code=429)
                self._clients[client_id] = client
                if not self._save_persisted_clients_locked():
                    self._clients.pop(client_id, None)
                    return _oauth_error("server_error", "Client registration could not be persisted.", status_code=503)
        except OSError:
            return _oauth_error("temporarily_unavailable", "Client registry busy; retry later.", status_code=503)

        response_body: dict = {
            "client_id": client_id,
            "client_id_issued_at": issued_at,
            "issuer": active_issuer,
            "redirect_uris": list(redirect_uris),
            "grant_types": grant_types,
            "response_types": response_types,
            "token_endpoint_auth_method": auth_method,
            "client_name": client_name,
        }
        if client_secret is not None:
            response_body["client_secret"] = client_secret
            response_body["client_secret_expires_at"] = 0
        return _no_store_json(response_body, status_code=201)

    async def _handle_authorize_get(self, scope) -> Response:
        raw_query = scope.get("query_string", b"")
        try:
            if len(raw_query) > 16384:
                raise ValueError("Authorization query too large.")
            pairs = parse_qsl(raw_query.decode("latin-1"), keep_blank_values=True, max_num_fields=32)
            params = dict(pairs)
            if len(params) != len(pairs):
                raise ValueError("Duplicate authorization parameters.")
        except ValueError:
            return self._consent_error(scope, "invalid_request", 400)
        client_id = params.get("client_id", "")
        redirect_uri = params.get("redirect_uri", "")
        state_param = params.get("state", "")
        response_type = params.get("response_type", "")
        code_challenge = params.get("code_challenge", "")
        code_challenge_method = params.get("code_challenge_method", "")
        resource = params.get("resource", "")
        requested_scope = params.get("scope", MCP_SCOPE).strip() or MCP_SCOPE

        client = self._resolve_client(client_id)
        if client is None and is_cimd_client_id(client_id):
            # Never send network traffic (or redirect an unregistered caller)
            # for a malformed OAuth request. A registered client's exact
            # redirect still receives normal RFC error redirects below.
            try:
                validate_redirect_uri(redirect_uri)
                _ = urlsplit(redirect_uri).port
                redirect_valid = True
            except (ValueError, TypeError):
                redirect_valid = False
            if not redirect_valid:
                failure = "invalid_redirect_uri"
            elif response_type != "code":
                failure = "unsupported_response_type"
            elif code_challenge_method != "S256" or not re.fullmatch(r"[A-Za-z0-9_-]{43}", code_challenge):
                failure = "invalid_request"
            elif resource != self.endpoints.resource:
                failure = "invalid_target"
            elif not requested_scope.split() or any(part != MCP_SCOPE for part in requested_scope.split()):
                failure = "invalid_scope"
            else:
                failure = None
            if failure:
                self._record_auth_progress("authorize_rejected", detail=failure)
                return self._consent_error(scope, failure, 400)
            client = await self._resolve_client_async(client_id)
        if client is None:
            with self._lock:
                registered_count = len(self._clients)
            _logger.warning("[OAuth] invalid_client; registered_count=%d", registered_count)
            self._record_auth_progress("authorize_rejected", detail="invalid_client")
            return self._consent_error(scope, "invalid_client", 400)
        if not redirect_uri or redirect_uri not in client.redirect_uris:
            _logger.warning("[OAuth] invalid_redirect_uri")
            self._record_auth_progress("authorize_rejected", detail="invalid_redirect_uri")
            return self._consent_error(scope, "invalid_redirect_uri", 400)

        def error_redirect(code: str, desc: str) -> RedirectResponse:
            self._record_auth_progress("authorize_rejected", client_name=client.client_name, detail=code)
            target = _append_query_params(redirect_uri, {
                "error": code,
                "error_description": desc,
                "state": state_param or None,
                "iss": self.endpoints.issuer,
            })
            return RedirectResponse(target, status_code=302)

        if response_type != "code":
            return error_redirect("unsupported_response_type", "Only response_type=code is supported.")
        if code_challenge_method != "S256" or not _CODE_CHALLENGE_RE.fullmatch(code_challenge):
            return error_redirect("invalid_request", "PKCE with code_challenge_method=S256 is required.")
        if resource != self.endpoints.resource:
            return error_redirect("invalid_target", "resource must match the canonical MCP resource URL.")
        scopes = requested_scope.split()
        if not scopes or any(s != MCP_SCOPE for s in scopes):
            return error_redirect("invalid_scope", f"Only scope '{MCP_SCOPE}' is supported.")

        pending = PendingAuthorization(
            req_id=secrets.token_urlsafe(24),
            client=client,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            resource=resource,
            scope=MCP_SCOPE,
            state=state_param,
            local_code=f"{secrets.randbelow(1_000_000):06d}",
            expires_at=time.time() + PENDING_AUTH_TTL_SECONDS,
            issuer=self.endpoints.issuer, source=self._request_source(scope),
            local_nonce=secrets.token_urlsafe(32), remote_guard=scope.get("_ocu_oauth_remote_guard"),
        )
        with self._lock:
            self._prune_pending_locked()
            if (self._is_stopped() or pending.resource != self.endpoints.resource or pending.issuer != self.endpoints.issuer
                    or not self._guard_allowed(pending.remote_guard)):
                return self._consent_error(scope, "request_changed", 403)
            if len(self._pending) >= MAX_PENDING_AUTHORIZATIONS:
                self._record_auth_progress("authorize_rejected", client_name=client.client_name, detail="pending_authorization_exists")
                return self._consent_error(scope, "pending_authorization_exists", 429)
            if (not self._guess_allowed_locked()
                    or not self._rate_allowed_locked("authorize_client", client.client_id)):
                return self._consent_error(scope, "rate_limited", 429)
            self._pending[pending.req_id] = pending
            self._record_auth_progress("consent_pending", client_name=pending.client.client_name,
                                       expires_at=pending.expires_at)
        self._notify_pending_code(pending)
        return self._render_consent_page(pending, locale=self._page_locale(scope))

    def _notify_pending_code(self, pending: PendingAuthorization) -> None:
        if self.on_pending_code is not None:
            self.on_pending_code(pending)
            return
        if self.state is not None:
            try:
                # Previous versions wrote the verification code to this file.
                # The active request now reaches the UI only via local admin API.
                (self.state.folder / "oauth-pending.json").unlink(missing_ok=True)
            except OSError:
                pass

    def _record_auth_progress(self, stage: str, *, client_name: str = "", detail: str = "",
                              expires_at: float | None = None) -> None:
        """Remember how far the latest authorization attempt got.

        The desktop console reads this through the admin status (and the
        mirrored oauth-progress.json next to oauth-pending.json) so a user
        whose client only says "linking failed" can see the actual step:
        rejected up front, consent page opened, wrong code, denied, code
        accepted, or token exchanged.
        """
        record = {
            "stage": stage,
            "client_name": client_name,
            "detail": detail,
            "updated_at": int(time.time()),
            "expires_at": int(expires_at) if expires_at is not None else None,
        }
        with self._progress_lock:
            if (stage == "authorize_rejected" and self._auth_progress is not None
                    and self._auth_progress.get("stage") in {"consent_pending", "code_rejected"}
                    and (self._auth_progress.get("expires_at") or 0) > time.time()):
                return
            self._auth_progress = record
        if self.state is not None:
            try:
                self.state.folder.mkdir(parents=True, exist_ok=True)
                (self.state.folder / "oauth-progress.json").write_text(
                    json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except OSError:
                pass

    def authorization_progress(self) -> dict | None:
        """Latest authorization attempt, or None before the first one.

        `expired` is derived: a consent page that was opened but never
        completed before its code window closed reads as expired, which is
        the "the client never finished linking" support case.
        """
        with self._progress_lock:
            record = dict(self._auth_progress) if self._auth_progress is not None else None
        if record is None:
            return None
        record["expired"] = bool(
            record["stage"] == "consent_pending"
            and record.get("expires_at") is not None
            and record["expires_at"] <= int(time.time())
        )
        return record

    async def _handle_authorize_post(self, scope, receive) -> Response:
        try:
            raw = await self._read_body(receive, limit=16384)
            form = dict(parse_qsl(raw.decode("utf-8"), keep_blank_values=True))
        except (ValueError, UnicodeDecodeError):
            return self._consent_error(scope, "invalid_form")

        req_id = form.get("req_id", "")
        action = form.get("action", "")
        submitted_code = form.get("local_code", "").strip()

        with self._lock:
            self._prune_pending_locked()
            pending = self._pending.get(req_id)
            if pending is None or pending.source != self._request_source(scope):
                return self._consent_error(scope, "expired")

            if action == "deny":
                self._pending.pop(req_id, None)
                self._record_auth_progress("denied", client_name=pending.client.client_name)
                if self.state is not None:
                    self.state.audit("oauth_authorize", "L2", "denied", 0)
                target = _append_query_params(pending.redirect_uri, {
                    "error": "access_denied",
                    "state": pending.state or None,
                    "iss": self.endpoints.issuer,
                })
                return RedirectResponse(target, status_code=302)

            if action != "approve":
                return self._consent_error(scope, "invalid_action")

            if not pending.local_approved:
                return self._consent_error(scope, "local_approval_required", 403)
            if not self._guess_allowed_locked():
                self._pending.pop(req_id, None)
                return self._consent_error(scope, "rate_limited", 429)
            pending.attempts += 1
            if not (submitted_code.isascii() and len(submitted_code) == 6
                    and secrets.compare_digest(submitted_code, pending.local_code)):
                self._guess_failures.append(time.monotonic())
                self._record_auth_progress(
                    "code_rejected", client_name=pending.client.client_name,
                    detail=f"attempt {pending.attempts} of {MAX_PENDING_AUTH_ATTEMPTS}", expires_at=pending.expires_at)
                if pending.attempts >= MAX_PENDING_AUTH_ATTEMPTS or not self._guess_allowed_locked():
                    self._pending.pop(req_id, None)
                    return self._consent_error(scope, "too_many_attempts")
                return self._consent_retry(scope, pending)

            if (self._is_stopped() or not self._guard_allowed(pending.remote_guard)
                    or not self._guard_allowed(scope.get("_ocu_oauth_remote_guard"))):
                self._pending.pop(req_id, None)
                return self._consent_error(scope, "request_changed", 403)
            self._pending.pop(req_id, None)
            code_value = secrets.token_urlsafe(32)
            self._codes[code_value] = AuthorizationCode(
                code=code_value,
                client_id=pending.client.client_id,
                redirect_uri=pending.redirect_uri,
                code_challenge=pending.code_challenge,
                resource=pending.resource,
                scope=pending.scope,
                expires_at=time.time() + AUTH_CODE_TTL_SECONDS,
                token_endpoint_auth_method=pending.client.token_endpoint_auth_method,
                client_secret_hash=pending.client.client_secret_hash,
                is_cimd=pending.client.is_cimd,
                remote_guard=pending.remote_guard,
            )

        self._record_auth_progress("code_accepted", client_name=pending.client.client_name)
        if self.state is not None:
            self.state.audit("oauth_authorize", "L2", "success", 0)

        target = _append_query_params(pending.redirect_uri, {
            "code": code_value,
            "state": pending.state or None,
            "iss": self.endpoints.issuer,
        })
        return RedirectResponse(target, status_code=302)

    async def _handle_token(self, scope, receive) -> Response:
        try:
            raw = await self._read_body(receive, limit=32768)
            form = dict(parse_qsl(raw.decode("utf-8"), keep_blank_values=True))
        except (ValueError, UnicodeDecodeError):
            return _oauth_error("invalid_request", "Token request must be form-urlencoded.")

        grant_type = form.get("grant_type", "")
        if grant_type == "authorization_code":
            return self._exchange_authorization_code(form)
        if grant_type == "refresh_token":
            return self._exchange_refresh_token(form)
        return _oauth_error("unsupported_grant_type", "Supported grant_types: authorization_code, refresh_token.")

    @staticmethod
    def _client_binding(client: OAuthClient | None):
        if client is None:
            return None
        method, secret_hash = client.token_endpoint_auth_method, client.client_secret_hash
        if method == "none" and secret_hash is None:
            return method, None, client.is_cimd
        if method == "client_secret_post" and not client.is_cimd and isinstance(secret_hash, str) and _TOKEN_HASH_RE.fullmatch(secret_hash):
            return method, secret_hash, False
        return None

    def _registered_binding_locked(self, client_id: str, issuer: str):
        client = self._clients.get(client_id)
        if client is None or (client.issuer is not None and client.issuer != issuer):
            return None
        return self._client_binding(client)

    def _record_binding_locked(self, record, issuer: str):
        method, secret_hash, is_cimd = record.token_endpoint_auth_method, record.client_secret_hash, record.is_cimd
        # Historical records have no pinned metadata. They can only be recovered
        # through a still present, valid DCR registration; never presume public.
        if method is None and secret_hash is None and is_cimd is None:
            return self._registered_binding_locked(record.client_id, issuer)
        if method == "none" and secret_hash is None and is_cimd is True:
            # CIMD public clients were verified at authorization time; redemption
            # uses the pinned record (no network or mutable metadata re-resolution).
            return (method, None, True) if is_cimd_client_id(record.client_id) else None
        if is_cimd is not False:
            return None
        current = self._registered_binding_locked(record.client_id, issuer)
        if current is None or current != (method, secret_hash, False):
            return None
        return current

    @staticmethod
    def _verify_client_secret(binding, form: dict[str, str]) -> bool:
        if binding is None:
            return False
        method, secret_hash, _ = binding
        if method == "none":
            return secret_hash is None
        if method != "client_secret_post" or secret_hash is None:
            return False
        secret = form.get("client_secret", "")
        if not secret or len(secret) > 1024:
            return False
        try:
            presented_hash = sha256(secret.encode("ascii")).hexdigest()
        except UnicodeEncodeError:
            return False
        return secrets.compare_digest(presented_hash, secret_hash)

    def _exchange_authorization_code(self, form: dict[str, str]) -> Response:
        code_value = form.get("code", "")
        client_id = form.get("client_id", "")
        redirect_uri = form.get("redirect_uri", "")
        code_verifier = form.get("code_verifier", "")
        resource = form.get("resource", "")

        if not code_value or not client_id or not redirect_uri or not code_verifier:
            return _oauth_error("invalid_request", "Missing required token parameters.")
        if not _CODE_VERIFIER_RE.fullmatch(code_verifier):
            return _oauth_error("invalid_grant", "Malformed code_verifier.")

        with self._lock:
            if self._is_stopped():
                return _oauth_error("access_denied", "OAuth service stopped. Restart locally.", 403)
            record = self._codes.get(code_value)
            if record is None or record.expires_at <= time.time():
                self._codes.pop(code_value, None)
                return _oauth_error("invalid_grant", "Authorization code is invalid or expired.")
            if not self._guard_allowed(record.remote_guard):
                self._codes.pop(code_value, None)
                return _oauth_error("invalid_grant", "Remote authorization has changed.")
            if record.client_id != client_id or record.redirect_uri != redirect_uri:
                return _oauth_error("invalid_grant", "client_id or redirect_uri mismatch.")
            if record.resource != self.endpoints.resource or (resource and resource != record.resource):
                return _oauth_error("invalid_target", "resource mismatch.")
            binding = self._record_binding_locked(record, self.endpoints.issuer)
            if not self._verify_client_secret(binding, form):
                return _oauth_error("invalid_client", "Client authentication failed.", status_code=401)
            self._codes.pop(code_value, None)
            if not secrets.compare_digest(_s256_challenge(code_verifier), record.code_challenge):
                return _oauth_error("invalid_grant", "PKCE code_verifier verification failed.")
            client = self._clients.get(client_id)
            self._mark_client_authorized_locked(client_id, time.time())
            self._record_auth_progress("token_exchanged", client_name=client.client_name if client else "")
            return self._issue_token_pair(client_id, record.scope, record.resource, secrets.token_hex(16), binding=binding)

    def _exchange_refresh_token(self, form: dict[str, str]) -> Response:
        refresh_value = form.get("refresh_token", "")
        client_id = form.get("client_id", "")
        resource = form.get("resource", "")
        if not refresh_value:
            return _oauth_error("invalid_request", "Missing refresh_token.")
        with self._lock:
            if self._is_stopped():
                return _oauth_error("access_denied", "OAuth service stopped. Restart locally.", 403)
            now = time.time()
            self._prune_locked(now)
            used = self._used_refresh_tokens.get(refresh_value)
            record = self._refresh_tokens.get(refresh_value) or (used.record if used else None)
            if record is None or record.expires_at <= now:
                return _oauth_error("invalid_grant", "Refresh token is invalid or expired.")
            if record.access_mode != self.access_mode:
                return _oauth_error("invalid_grant", "Refresh token was issued for a different access mode.")
            if record.issuer != self.endpoints.issuer or record.audience != self.endpoints.resource:
                return _oauth_error("invalid_grant", "issuer or audience mismatch.")
            if client_id and client_id != record.client_id:
                return _oauth_error("invalid_grant", "client_id mismatch.")
            if resource and resource != record.audience:
                return _oauth_error("invalid_target", "resource mismatch.")
            binding = self._record_binding_locked(record, record.issuer)
            if not self._verify_client_secret(binding, form):
                return _oauth_error("invalid_client", "Client authentication failed.", status_code=401)
            # Check the client secret before consuming/revoking a refresh token,
            # so an unauthenticated attempt cannot mutate the confidential family.
            if used is not None:
                replacement_valid = (
                    record.family_id not in self._revoked_families
                    and (now - used.used_at) <= REFRESH_RETRY_GRACE_SECONDS
                    and bool(used.replacement_refresh_token)
                    and bool(used.replacement_access_token)
                    and used.replacement_refresh_token in self._refresh_tokens
                    and used.replacement_expires_at > now
                    and _hash_token(used.replacement_access_token) in self._access_tokens
                )
                if replacement_valid:
                    self._mark_client_authorized_locked(record.client_id, now)
                    return _no_store_json({
                        "access_token": used.replacement_access_token,
                        "token_type": "Bearer",
                        "expires_in": max(1, int(used.replacement_expires_at - now)),
                        "refresh_token": used.replacement_refresh_token,
                        "scope": used.replacement_scope or record.scope,
                    })
                self._used_refresh_tokens[refresh_value] = UsedRefreshToken(record=used.record, used_at=used.used_at)
                self._revoke_family_locked(record.family_id)
                if self.persist_access_tokens:
                    self._save_persisted_access_tokens_locked()
                if self.persist_tokens:
                    self._save_persisted_refresh_tokens_locked()
                return _oauth_error("invalid_grant", "Refresh token reuse detected; session revoked.")
            if record.family_id in self._revoked_families:
                return _oauth_error("invalid_grant", "Refresh token family revoked.")
            resp, minted = self._issue_token_pair_with_meta(
                record.client_id, record.scope, record.audience, record.family_id, binding=binding
            )
            if minted is not None and self._refresh_tokens.pop(refresh_value, None) is not None:
                new_access, new_refresh, new_expires_at = minted
                self._used_refresh_tokens[refresh_value] = UsedRefreshToken(
                    record=record,
                    used_at=now,
                    replacement_refresh_token=new_refresh,
                    replacement_access_token=new_access,
                    replacement_expires_at=new_expires_at,
                    replacement_scope=record.scope,
                )
                if len(self._used_refresh_tokens) > MAX_ACTIVE_TOKENS:
                    self._used_refresh_tokens.popitem(last=False)
                self._mark_client_authorized_locked(record.client_id, now)
                if self.persist_tokens:
                    self._save_persisted_refresh_tokens_locked()
            return resp

    def _revoke_family_locked(self, family_id: str) -> None:
        self._revoked_families.add(family_id)
        for tok_hash in [k for k, v in self._access_tokens.items() if v.family_id == family_id]:
            self._access_tokens.pop(tok_hash, None)
            self._revoked_token_hashes.add(tok_hash)
        for tok in [k for k, v in self._refresh_tokens.items() if v.family_id == family_id]:
            self._refresh_tokens.pop(tok, None)
        for rt_key, used in tuple(self._used_refresh_tokens.items()):
            if used.record.family_id == family_id and (
                used.replacement_access_token is not None or used.replacement_refresh_token is not None
            ):
                self._used_refresh_tokens[rt_key] = UsedRefreshToken(record=used.record, used_at=used.used_at)

    def _issue_token_pair(self, client_id: str, scope: str, audience: str, family_id: str, *, binding=None) -> Response:
        resp, _ = self._issue_token_pair_with_meta(client_id, scope, audience, family_id, binding=binding)
        return resp

    def _issue_token_pair_with_meta(
        self, client_id: str, scope: str, audience: str, family_id: str, *, binding=None
    ) -> tuple[Response, tuple[str, str, float] | None]:
        now = time.time()
        access_token = f"gcu-oa.{secrets.token_urlsafe(32)}"
        access_token_hash = _hash_token(access_token)
        refresh_token = f"gcu-rt.{secrets.token_urlsafe(32)}"
        access_expires_at = now + ACCESS_TOKEN_TTL_SECONDS
        with self._lock:
            if self._is_stopped():
                return _oauth_error("access_denied", "OAuth service stopped. Restart locally.", 403), None
            issuer = self.endpoints.issuer
            if binding is None:
                binding = self._registered_binding_locked(client_id, issuer)
            if binding is None or (binding[2] is False and binding != self._registered_binding_locked(client_id, issuer)):
                return _oauth_error("invalid_client", "Client authentication failed.", status_code=401), None
            if binding[2] is True and (binding != ("none", None, True) or not is_cimd_client_id(client_id)):
                return _oauth_error("invalid_client", "Client authentication failed.", status_code=401), None
            method, secret_hash, is_cimd = binding
            access_rec = AccessTokenRecord(
                token_hash=access_token_hash,
                client_id=client_id,
                scope=scope,
                issuer=issuer,
                audience=audience,
                family_id=family_id,
                expires_at=access_expires_at,
                access_mode=self.access_mode,
                token_endpoint_auth_method=method,
                client_secret_hash=secret_hash,
                is_cimd=is_cimd,
                emergency_epoch=self._emergency_epoch,
            )
            refresh_ttl = (
                FULL_REFRESH_TOKEN_TTL_SECONDS
                if self.access_mode == "full"
                else REFRESH_TOKEN_TTL_SECONDS
            )
            refresh_rec = RefreshTokenRecord(
                token=refresh_token,
                client_id=client_id,
                scope=scope,
                issuer=issuer,
                audience=audience,
                family_id=family_id,
                expires_at=now + refresh_ttl,
                access_mode=self.access_mode,
                token_endpoint_auth_method=method,
                client_secret_hash=secret_hash,
                is_cimd=is_cimd,
                emergency_epoch=self._emergency_epoch,
            )
            for expired_key in [k for k, v in self._access_tokens.items() if v.expires_at <= now]:
                self._access_tokens.pop(expired_key, None)
            while len(self._access_tokens) >= MAX_ACTIVE_TOKENS:
                self._access_tokens.popitem(last=False)
            while len(self._refresh_tokens) >= MAX_ACTIVE_TOKENS:
                self._refresh_tokens.popitem(last=False)
            self._revoked_token_hashes.discard(access_token_hash)
            self._access_tokens[access_token_hash] = access_rec
            self._refresh_tokens[refresh_token] = refresh_rec
            if self.persist_access_tokens:
                self._save_persisted_access_tokens_locked()
            if self.persist_tokens:
                self._save_persisted_refresh_tokens_locked()

        return _no_store_json({
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": ACCESS_TOKEN_TTL_SECONDS,
            "refresh_token": refresh_token,
            "scope": scope,
        }), (access_token, refresh_token, access_expires_at)

    def _save_persisted_clients_locked(self) -> bool:
        try:
            items = [
                {
                    "client_id": rec.client_id,
                    "redirect_uris": list(rec.redirect_uris),
                    "client_name": rec.client_name,
                    "token_endpoint_auth_method": rec.token_endpoint_auth_method,
                    "client_secret_hash": rec.client_secret_hash,
                    "grant_types": list(rec.grant_types),
                    "response_types": list(rec.response_types),
                    "client_id_issued_at": rec.client_id_issued_at,
                    **({"authorized_at": rec.authorized_at} if rec.authorized_at else {}),
                    **({"last_used_at": rec.last_used_at} if rec.last_used_at else {}),
                    **({"issuer": rec.issuer} if rec.issuer else {}),
                }
                for rec in self._clients.values()
                if not rec.is_cimd
            ]
            payload = {"schema_version": 1, "clients": items}
            raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            _write_oauth_private_bytes(self._clients_path, raw)
            return True
        except OSError as exc:
            _logger.warning("[OAuth] 保存 DCR 客户端持久化文件失败 (%s): %s", self._clients_path, exc)
            return False

    def _load_persisted_clients(self) -> None:
        sources: list[Path] = []
        if self._clients_path.is_file():
            sources.append(self._clients_path)
        if self._clients_path == default_oauth_clients_path():
            local_app_data = os.environ.get("LOCALAPPDATA")
            base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
            legacy_global = base / LEGACY_POLICY_DIR_NAME / "oauth-clients.json"
            if legacy_global.is_file() and legacy_global != self._clients_path:
                sources.append(legacy_global)
            if self.state is not None:
                legacy_state = self.state.folder / "oauth-clients.json"
                if legacy_state.is_file() and legacy_state != self._clients_path:
                    sources.append(legacy_state)
        if not sources:
            return
        migrated = False
        for src in sources:
            try:
                data = json.loads(read_private_bytes(src).decode("utf-8"))
                items = data.get("clients", []) if isinstance(data, dict) else []
                if not isinstance(items, list):
                    continue
                with self._lock:
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        client_id = item.get("client_id")
                        raw_uris = item.get("redirect_uris")
                        if not isinstance(client_id, str) or not client_id or not isinstance(raw_uris, list) or not raw_uris:
                            continue
                        if client_id in self._clients:
                            continue
                        try:
                            redirect_uris = tuple(validate_redirect_uri(u) for u in raw_uris)
                        except ValueError:
                            continue
                        auth_method = item.get("token_endpoint_auth_method", "none")
                        if auth_method not in {"none", "client_secret_post"}:
                            continue
                        grant_types = item.get("grant_types", ["authorization_code", "refresh_token"])
                        response_types = item.get("response_types", ["code"])
                        client_name = item.get("client_name")
                        if not isinstance(client_name, str) or not client_name.strip():
                            client_name = "MCP Client"
                        rec = OAuthClient(
                            client_id=client_id,
                            redirect_uris=redirect_uris,
                            client_name=client_name.strip()[:120],
                            token_endpoint_auth_method=auth_method,
                            client_secret_hash=item.get("client_secret_hash"),
                            grant_types=tuple(grant_types) if isinstance(grant_types, list) else ("authorization_code", "refresh_token"),
                            response_types=tuple(response_types) if isinstance(response_types, list) else ("code",),
                            client_id_issued_at=int(item.get("client_id_issued_at", 0) or 0),
                            issuer=item.get("issuer") if isinstance(item.get("issuer"), str) and item.get("issuer") else None,
                            authorized_at=int(item.get("authorized_at", 0) or 0),
                            last_used_at=int(item.get("last_used_at", 0) or 0),
                        )
                        if self._client_binding(rec) is None:
                            continue
                        self._clients[client_id] = rec
                        if src != self._clients_path:
                            migrated = True
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                _logger.warning("[OAuth] 读取 DCR 客户端持久化文件失败 (%s): %s", src, exc)
        if migrated:
            with self._lock:
                self._save_persisted_clients_locked()

    @staticmethod
    def _parse_access_token_item(item: object, now: float) -> AccessTokenRecord | None:
        if not isinstance(item, dict):
            return None
        token_hash = item.get("token_hash")
        client_id = item.get("client_id")
        scope = item.get("scope")
        issuer = item.get("issuer")
        audience = item.get("audience")
        family_id = item.get("family_id")
        access_mode = item.get("access_mode", "safe")
        try:
            expires_at = float(item.get("expires_at", 0) or 0)
        except (TypeError, ValueError):
            return None
        if (
            not isinstance(token_hash, str)
            or not _TOKEN_HASH_RE.fullmatch(token_hash)
            or not isinstance(client_id, str)
            or not client_id
            or not isinstance(scope, str)
            or not scope
            or not isinstance(issuer, str)
            or not issuer
            or not isinstance(audience, str)
            or not audience
            or not isinstance(family_id, str)
            or not family_id
            or access_mode not in {"safe", "full"}
            or expires_at <= now
        ):
            return None
        return AccessTokenRecord(
            token_hash=token_hash,
            client_id=client_id,
            scope=scope,
            issuer=issuer,
            audience=audience,
            family_id=family_id,
            expires_at=expires_at,
            access_mode=access_mode,
            token_endpoint_auth_method=item.get("token_endpoint_auth_method"),
            client_secret_hash=item.get("client_secret_hash"),
            is_cimd=item.get("is_cimd"),
            emergency_epoch=item.get("emergency_epoch"),
        )

    def _save_persisted_access_tokens_locked(self) -> None:
        if self.access_mode == "full" and self._is_stopped():
            return
        try:
            now = time.time()
            merged: OrderedDict[str, AccessTokenRecord] = OrderedDict()
            if self._access_tokens_path.is_file():
                try:
                    existing_data = json.loads(read_private_bytes(self._access_tokens_path).decode("utf-8"))
                    existing_items = existing_data.get("tokens", []) if isinstance(existing_data, dict) else []
                    if isinstance(existing_items, list):
                        for item in existing_items:
                            rec = self._parse_access_token_item(item, now)
                            if (
                                rec is not None
                                and rec.token_hash not in self._revoked_token_hashes
                                and rec.family_id not in self._revoked_families
                            ):
                                merged[rec.token_hash] = rec
                except (OSError, ValueError, TypeError, json.JSONDecodeError):
                    pass
            for tok_hash, rec in self._access_tokens.items():
                if rec.expires_at > now and tok_hash not in self._revoked_token_hashes:
                    merged[tok_hash] = rec
            while len(merged) > MAX_ACTIVE_TOKENS:
                merged.popitem(last=False)
            items = [
                {
                    "token_hash": rec.token_hash,
                    "client_id": rec.client_id,
                    "scope": rec.scope,
                    "issuer": rec.issuer,
                    "audience": rec.audience,
                    "family_id": rec.family_id,
                    "access_mode": rec.access_mode,
                    "expires_at": rec.expires_at,
                    "token_endpoint_auth_method": rec.token_endpoint_auth_method,
                    "client_secret_hash": rec.client_secret_hash,
                    "is_cimd": rec.is_cimd,
                    "emergency_epoch": rec.emergency_epoch,
                }
                for rec in merged.values()
            ]
            payload = {"schema_version": 1, "tokens": items}
            raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            _write_oauth_private_bytes(self._access_tokens_path, raw)
        except OSError as exc:
            _logger.warning("[OAuth] 保存 access_token 哈希持久化文件失败 (%s): %s", self._access_tokens_path, exc)

    def _load_persisted_access_tokens(self) -> None:
        if not self._access_tokens_path.is_file():
            return
        needs_prune = False
        try:
            data = json.loads(read_private_bytes(self._access_tokens_path).decode("utf-8"))
            items = data.get("tokens", []) if isinstance(data, dict) else []
            if not isinstance(items, list):
                return
            now = time.time()
            with self._lock:
                for item in items:
                    rec = self._parse_access_token_item(item, now)
                    if rec is None:
                        needs_prune = True
                        continue
                    if self.access_mode == "full" and rec.access_mode == "full" and (
                            not self.persist_access_tokens
                            or not self._emergency_epoch_valid
                            or rec.emergency_epoch != self._emergency_epoch):
                        continue
                    if len(self._access_tokens) >= MAX_ACTIVE_TOKENS and rec.token_hash not in self._access_tokens:
                        self._access_tokens.popitem(last=False)
                    self._access_tokens[rec.token_hash] = rec
                if needs_prune:
                    self._save_persisted_access_tokens_locked()
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            _logger.warning("[OAuth] 读取 access_token 哈希持久化文件失败 (%s): %s", self._access_tokens_path, exc)

    def _persist_path(self) -> Path | None:
        if self._refresh_tokens_path is not None:
            return self._refresh_tokens_path
        if self.state is None:
            return None
        # Separate files per mode: saving rewrites the whole file from memory,
        # so a shared file would let one mode wipe the other's tokens.
        name = "oauth-refresh-full.dpapi" if self.access_mode == "full" else "oauth-refresh.dpapi"
        return self.state.folder / name

    def purge_persisted_refresh_tokens(self) -> None:
        """Delete the persisted refresh-token file for this mode, if any.

        Called at startup when the user has persistence switched off, so
        turning the setting off actually removes previously stored
        credentials instead of leaving them on disk indefinitely.
        """
        path = self._persist_path()
        if path is None:
            return
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    def purge_persisted_full_access_tokens(self) -> None:
        """Remove any persisted Full Access access_token hashes from disk."""
        with self._lock:
            if not self._access_tokens_path.is_file():
                return
            try:
                raw = read_private_bytes(self._access_tokens_path)
                doc = json.loads(raw.decode("utf-8"))
                items = doc.get("tokens", []) if isinstance(doc, dict) else []
                if not isinstance(items, list):
                    return
                kept = [
                    row for row in items
                    if isinstance(row, dict) and row.get("access_mode", "safe") != "full"
                ]
                if len(kept) == len(items):
                    return
                doc["tokens"] = kept
                _write_oauth_private_bytes(
                    self._access_tokens_path,
                    json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8"),
                )
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                _logger.warning("[OAuth] 清理持久化 full access_token 失败 (%s): %s", self._access_tokens_path, exc)

    def stop_issuance(self) -> None:
        """Latch this service instance stopped; preserve existing safe-mode persisted grants."""
        with self._lock:
            self._stopped = True
            self._pending.clear()
            self._codes.clear()

    def _persist_emergency_revocation_locked(self) -> None:
        # Cross-instance marker is the durable denial boundary. Even if a stale
        # process subsequently rewrites a cached old token row, a restart cannot
        # load it under the new epoch. Do not advance a different instance's veto.
        if not self._emergency_epoch_valid:
            raise OSError("oauth_emergency_veto_unavailable")
        with _dcr_store_lock(self._emergency_veto_path):
            current = self._read_emergency_epoch()
            if current == self._emergency_epoch:
                current = secrets.token_hex(16)
                _write_oauth_private_bytes(self._emergency_veto_path,
                    json.dumps({"schema_version": 1, "epoch": current}).encode("utf-8"))
            if current is None or self._read_emergency_epoch() != current:
                raise OSError("oauth_emergency_veto_unavailable")

            # Cleanup is also checked; a successful veto with failed cleanup
            # still yields a failed receipt and is safe to retry.
            failed = False
            try:
                try:
                    raw = read_private_bytes(self._access_tokens_path)
                except FileNotFoundError:
                    raw = None  # Only initial absence proves there was nothing to revoke.
                if raw is not None:
                    doc = json.loads(raw.decode("utf-8"))
                    items = doc["tokens"]
                    if not isinstance(items, list):
                        raise ValueError("invalid_oauth_access_store")
                    doc["tokens"] = [row for row in items if isinstance(row, dict)
                        and (row.get("access_mode", "safe") != "full" or row.get("emergency_epoch") == current)]
                    _write_oauth_private_bytes(self._access_tokens_path, json.dumps(doc).encode("utf-8"))
                    if json.loads(read_private_bytes(self._access_tokens_path).decode("utf-8")) != doc:
                        raise OSError("oauth_access_revoke_unconfirmed")
            except (OSError, ValueError, TypeError, KeyError):
                failed = True
            path = self._persist_path()
            if path is not None:
                try:
                    try:
                        raw = read_private_bytes(path)
                    except FileNotFoundError:
                        raw = None  # Missing after a write/readback is a failure, not absence.
                    if raw is not None:
                        rows = json.loads(dpapi(raw, protect=False).decode("utf-8"))
                        if not isinstance(rows, list):
                            raise ValueError("invalid_oauth_refresh_store")
                        kept = [row for row in rows if isinstance(row, dict)
                            and row.get("access_mode") == "full" and row.get("emergency_epoch") == current]
                        _write_oauth_private_bytes(path, dpapi(json.dumps(kept).encode("utf-8"), protect=True))
                        if json.loads(dpapi(read_private_bytes(path), protect=False).decode("utf-8")) != kept:
                            raise OSError("oauth_refresh_revoke_unconfirmed")
                except (OSError, ValueError, TypeError, KeyError):
                    failed = True
            if failed:
                raise OSError("oauth_emergency_cleanup_unconfirmed")

    def revoke_all_sessions(self) -> None:
        """Revoke in memory and confirm durable Full Access revocation, or raise."""
        # Latch before waiting for a prior OAuth handler's lock.
        self._stopped = True
        with self._lock:
            self._pending.clear()
            self._codes.clear()
            for family_id in {rec.family_id for rec in self._access_tokens.values()} | {
                rec.family_id for rec in self._refresh_tokens.values()
            }:
                self._revoke_family_locked(family_id)
            self._access_tokens.clear()
            self._refresh_tokens.clear()
            self._used_refresh_tokens.clear()
            if self.access_mode == "full":
                if self.persist_access_tokens or self.persist_tokens:
                    self._persist_emergency_revocation_locked()
            else:
                if self.persist_access_tokens:
                    self._save_persisted_access_tokens_locked()
                if self.persist_tokens:
                    self._save_persisted_refresh_tokens_locked()

    def _save_persisted_refresh_tokens_locked(self) -> None:
        if self.access_mode == "full" and self._is_stopped():
            return
        path = self._persist_path()
        if path is None or self.state is None:
            return
        try:
            now = time.time()
            items = [
                {
                    "token": rec.token,
                    "client_id": rec.client_id,
                    "scope": rec.scope,
                    "issuer": rec.issuer,
                    "audience": rec.audience,
                    "family_id": rec.family_id,
                    "expires_at": rec.expires_at,
                    "access_mode": rec.access_mode,
                    "token_endpoint_auth_method": rec.token_endpoint_auth_method,
                    "client_secret_hash": rec.client_secret_hash,
                    "is_cimd": rec.is_cimd,
                    "emergency_epoch": rec.emergency_epoch,
                }
                for rec in self._refresh_tokens.values()
                if rec.expires_at > now
            ]
            raw = json.dumps(items).encode("utf-8")
            _write_oauth_private_bytes(path, dpapi(raw, protect=True))
        except OSError:
            pass

    def _load_persisted_refresh_tokens(self) -> None:
        path = self._persist_path()
        if path is None or not path.is_file():
            return
        try:
            items = json.loads(dpapi(read_private_bytes(path), protect=False).decode("utf-8"))
            now = time.time()
            for item in items:
                # Legacy items predate the field and were safe-mode only.
                if item.get("access_mode", "safe") != self.access_mode:
                    continue
                if self.access_mode == "full" and (
                        not self._emergency_epoch_valid or item.get("emergency_epoch") != self._emergency_epoch):
                    continue
                if item.get("expires_at", 0) > now:
                    rec = RefreshTokenRecord(
                        token=item["token"],
                        client_id=item["client_id"],
                        scope=item["scope"],
                        issuer=item["issuer"],
                        audience=item["audience"],
                        family_id=item["family_id"],
                        expires_at=float(item["expires_at"]),
                        access_mode=self.access_mode,
                        token_endpoint_auth_method=item.get("token_endpoint_auth_method"),
                        client_secret_hash=item.get("client_secret_hash"),
                        is_cimd=item.get("is_cimd"),
                        emergency_epoch=item.get("emergency_epoch"),
                    )
                    self._refresh_tokens[rec.token] = rec
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            pass

    def _page_locale(self, scope=None) -> str:
        # A local owner preference or installation locale takes precedence over
        # untrusted browser input. Language affects display only.
        accept_language = Headers(raw=scope.get("headers", [])).get("accept-language", "") if scope is not None else ""
        return oauth_ui.select_locale(self._clients_path.parent, Path(__file__).resolve().parents[2], accept_language)

    def _render_consent_page(
        self,
        pending: PendingAuthorization,
        *,
        error_message: str | None = None,
        status_code: int = 200,
        locale: str | None = None,
        remaining_attempts: int | None = None,
    ) -> HTMLResponse:
        if remaining_attempts is None:
            remaining_attempts = max(0, MAX_PENDING_AUTH_ATTEMPTS - pending.attempts)
        return oauth_ui.consent_page(
            pending, locale=locale or self._page_locale(), access_mode=self.access_mode,
            issuer=getattr(pending, "issuer", None) or self.endpoints.issuer,
            authorization_endpoint=self.endpoints.authorization_endpoint,
            error_message=error_message, remaining_attempts=remaining_attempts, status_code=status_code,
        )

    def _render_error_page(self, message: str, status_code: int = 400, *, locale: str | None = None) -> HTMLResponse:
        return oauth_ui.failure_page(message, locale=locale or self._page_locale(), status_code=status_code)
