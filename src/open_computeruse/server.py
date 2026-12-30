"""MCP transport and authorized control tools."""

import asyncio
from contextlib import asynccontextmanager, nullcontext
from contextvars import ContextVar
import difflib
from functools import partial, wraps
from hashlib import sha256
import html
import inspect
import json
import logging
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from mcp.server.mcpserver.utilities.types import Image
from mcp_types.version import MODERN_PROTOCOL_VERSIONS
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, create_model
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response

from . import SERVER_NAME, VERSION, antigravity, instance_identity
from .adapter_registry import ADAPTER_KEY
from .approval import FULL_ACCESS_STOP_HOTKEY_LABEL, STOP_HOTKEY_LABEL
from .batch_control import BatchStep, require_visible, run_batch, wait_for
from .browser import SNAPSHOT_TEXT_ROLES
from .capture_worker import wgc_available, wgc_status
from .clipboard import clipboard_text
from .core import BrowserProfile, Controls, ExecutionError, ExecutionReceipt, client_generation, prepare_desktop_screenshot
from .desktop_auth import CapabilityScope, ClientScope, DesktopAuthorizationError, DesktopTransport, MCP_SESSION_TIMEOUT_SECONDS

MCP_TRANSPORT_IDLE_SECONDS = 900
# Fan-out clients can send parallel tool calls under one JSON-RPC id. The
# transport keys per-request response streams by that id, so the second one is
# queued until the twin finishes and only then answered as [operation_busy].
MCP_DUPLICATE_ID_WAIT_SECONDS = 30.0
"""Idle lifetime (15 minutes) for both stateful MCP pools, independent of task authorization."""
from .gemini_compat import google_compatibility, is_google_client
from .full_access import FullAccess
from .full_access_tokens import RemoteSwitchConflict, TokenStorageError
from .full_access_files import TEXT_BYTES
from .request_body import RequestBodyError, buffer_request_body
from .custom_domain import (
    load_custom_domain_config,
    log_custom_domain_event,
    migrate_legacy_public_url_env,
    probe_custom_domain,
    save_custom_domain_config,
    validate_custom_domain_url,
)
from .endpoint import (
    ENDPOINT,
    load_tunnel_extension_config,
    save_tunnel_extension_config,
    validate_tailscale_public_base_url,
)
from .image_encoding import DEFAULT_IMAGE_QUALITY, ScreenshotFormat
from .input_devices import ActionRejected
from .interop import InteropError, fingerprint_from_credential_material, scan_secret_morphology
from .local_tools import PS_READ_OPERATIONS, powershell
from .pending_approval import PendingApprovals
from .oauth import OAuthEndpoints, OAuthServer, resolve_public_mcp_url
from .remote_commit import commit_capability
from .playbooks import PlaybookError, compile_steps_with_param_map, promote_trace_icons, render_playbook_steps
from .screen_marks import annotate_capture, count_effective_controls, ocr_marks, uia_marks
from .state import CLIENT_CREDENTIALS, LocalState
from .tool_profiles import REAL_TAB_PROFILE, ToolProfile
from .transport_trace import TRACE_PROTOCOLS, IdleSessionWatcher, TransportTrace
from .windows import WindowsObservationError


Token = Annotated[str, Field(min_length=12, max_length=100)]
Selector = Annotated[str, Field(min_length=1, max_length=240)]
AutomationId = Annotated[str, Field(min_length=1, max_length=128)]
CoordinateSpace = Literal["pixel", "normalized_1000"]
ElementReference = Annotated[str, Field(pattern=r"^e(?:_[A-Za-z0-9_-]{16}|[1-9]|[1-3][0-9]|4[0-8])$")]
BrowserElementReference = Annotated[str, Field(pattern=r"^e(?:[1-9]|[1-5][0-9]|6[0-4])$")]


class UIASelector(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Selector | None = None
    automation_id: AutomationId | None = None
    control_type: Annotated[str, Field(min_length=1, max_length=32)] | None = None

    def criteria(self) -> tuple[str | None, str | None, str | None]:
        if not (self.name or self.automation_id or self.control_type):
            raise ToolError("Provide at least one UIA selector criterion.")
        return self.name, self.automation_id, self.control_type


class BrowserTextSelector(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Annotated[str, Field(min_length=1, max_length=30)]
    name: Selector


ShortText = Annotated[str, Field(min_length=1, max_length=512)]
DesktopText = Annotated[str, Field(min_length=1, max_length=2048)]
FillText = Annotated[str, Field(min_length=1, max_length=1500)]
BrowserProfileName = Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,32}$")]


class BrowserBatchStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["navigate", "wait_for", "type", "click", "scroll", "snapshot"]
    url: Annotated[str, Field(max_length=1500)] | None = None
    text: ShortText | None = None
    element_ref: BrowserElementReference | None = None
    delta_y: Annotated[int, Field(ge=-1200, le=1200)] | None = None
    state: Literal["appear", "disappear"] = "appear"
    timeout_ms: Annotated[int, Field(ge=100, le=5000)] = 3000


class BatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


RuntimeId = Annotated[list[Annotated[int, Field(ge=-2147483648, le=2147483647)]], Field(min_length=1, max_length=32)]
OcrRegion = Annotated[list[Annotated[int, Field(strict=True, ge=0, le=1536)]], Field(min_length=4, max_length=4)]


class BatchStepInput(BatchInput):
    """Flat batch step schema (no oneOf union) covering safe sequential UI micro-actions."""

    action: Literal[
        "click",
        "click_element",
        "click_text",
        "click_icon",
        "background_invoke",
        "background_toggle",
        "background_expand_collapse",
        "background_set_value",
        "background_scroll",
        "fill_field",
        "type_text",
        "press_keys",
        "scroll",
        "wait",
        "wait_text",
        "wait_until",
        "verify_action",
        "wait_for",
        "read_window_ocr",
        "paste_text",
    ]
    # Coordinate click / scroll
    x: int | None = None
    y: int | None = None
    button: Literal["left", "right", "middle"] = "left"
    count: Literal[1, 2] = 1
    coord_space: Literal["pixel", "normalized_1000"] = "pixel"
    # Wheel steps
    steps: Annotated[int, Field(ge=-8, le=8)] = 0
    horizontal: Annotated[int, Field(ge=-8, le=8)] = 0
    # Element selector / ref
    name: Selector | None = None
    automation_id: AutomationId | None = None
    element_ref: ElementReference | None = None
    observation: Token | None = None
    runtime_id: RuntimeId | None = None
    selector: UIASelector | None = None
    # Text / fill / paste / OCR click_text & wait_text
    text: DesktopText | None = None
    match: Literal["contains", "exact"] = "contains"
    case_sensitive: bool = False
    occurrence: Annotated[int, Field(ge=1, le=20)] = 1
    method: Literal["type", "paste"] = "type"
    submit: bool = False
    verify_readback: bool = True
    # Key press
    key: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    # Wait / wait_for / wait_until / wait_text
    wait_ms: Annotated[int, Field(ge=50, le=2000)] | None = None
    timeout_ms: Annotated[int, Field(ge=50, le=8000)] = 2000
    timeout_s: Annotated[float, Field(ge=0.1, le=10.0)] = 5.0
    poll_ms: Annotated[int, Field(ge=50, le=500)] = 150
    settle_ms: Annotated[int, Field(ge=0, le=500)] = 100
    seconds: Annotated[int, Field(ge=1, le=8)] = 4
    expected: Literal["appear", "disappear"] = "appear"
    title_contains: ShortText | None = None
    # OCR region
    ocr_region: OcrRegion | None = None
    # Visual icon anchor
    icon_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    threshold: Annotated[float, Field(ge=0.6, le=0.99)] = 0.85
    # Background UIA control options
    state: Literal["expanded", "collapsed"] = "expanded"
    direction: Literal["up", "down", "left", "right"] = "down"
    amount: Literal["small", "page"] = "small"


def _ensure_json_str(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


JsonStr8K = Annotated[str, BeforeValidator(_ensure_json_str), Field(max_length=8192)]
JsonStr32K = Annotated[str, BeforeValidator(_ensure_json_str), Field(max_length=32768)]
JsonStr64K = Annotated[str, BeforeValidator(_ensure_json_str), Field(max_length=65536)]


class BrowserBatchStepInput(BatchInput):
    """Flat isolated-browser batch step schema (no oneOf union)."""

    action: Literal["goto", "click", "fill", "press", "wait", "scroll", "extract", "close"]
    url: Annotated[str, Field(max_length=1500)] | None = None
    selector: Selector | None = None
    text: DesktopText | None = None
    value: DesktopText | None = None
    key: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    expected: Literal["appear", "disappear"] = "appear"
    timeout_s: Annotated[float, Field(ge=0.1, le=10.0)] = 5.0
    delta_y: Annotated[int, Field(ge=-4000, le=4000)] = 500


PostObservationMode = Literal["compact", "delta", "uia_only", "none", "summary", "uia_delta", "ocr_region"]


class PostObservation(BatchInput):
    mode: PostObservationMode = "uia_delta"
    settle_ms: Annotated[int, Field(ge=0, le=1500)] = 250
    ocr_region: OcrRegion | None = None

    def options(self):
        if (self.ocr_region is not None) != (self.mode == "ocr_region"):
            raise ToolError("Supply ocr_region exactly when post_observation mode is ocr_region.")
        return self.mode, self.settle_ms, self.ocr_region


PostObservationInput = PostObservation | PostObservationMode | bool


def _resolve_post_observation(
    value: PostObservationInput | None,
    *,
    default_mode: PostObservationMode = "uia_delta",
    default_settle_ms: int = 250,
) -> PostObservation:
    if value is None:
        return PostObservation(mode=default_mode, settle_ms=default_settle_ms)
    if isinstance(value, PostObservation):
        return value
    if isinstance(value, bool):
        return PostObservation(mode="compact" if value else "none", settle_ms=default_settle_ms)
    return PostObservation(mode=value, settle_ms=default_settle_ms)


WheelSteps = Annotated[int, Field(ge=-8, le=8)]
DragPath = Annotated[list[tuple[int, int]], Field(min_length=2, max_length=24)]
ScreenshotQuality = Annotated[int, Field(strict=True, ge=1, le=100)]
ScreenshotEdge = Annotated[int, Field(strict=True, ge=256, le=1536)]
UIADepth = Annotated[int, Field(strict=True, ge=0, le=18)]
Filename = Annotated[str, Field(min_length=1, max_length=80)]
MountLabel = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")]
logger = logging.getLogger(__name__)
_TRACE_METHODS = {b"server/discover", b"tools/list", b"tools/call", b"ping"}
_TRACE_STATE_KEY = "_gemini_connector_tool"
_CLIENT_STATE_KEY = "_gemini_authenticated_client"
_REMOTE_EPOCH_VERIFY_KEY = "_ocu_remote_epoch_verify"
_OAUTH_CLIENT_ID_KEY = "_gemini_oauth_client_id"
_COORD_OWNER_KEY = "_gemini_coordination_owner"
_COORD_VERIFY_KEY = "_gemini_coordination_verify"
_INTEROP_CRED_KEY = "_ocu_interop_cred_material"
_INTEROP_INGRESS_KEY = "_ocu_interop_ingress_scope"
_DIRECT_CONNECTOR_TOOLS = frozenset({
    "get_status", "get_audit_log", "emergency_stop",
    "agent_register", "hub_lock", "hub_mail", "hub_task", "hub_dispatch", "gemini_subagent",
    "agent_list", "agent_send", "agent_reply",
})


_CONNECTOR_TOOL: ContextVar[ExecutionReceipt | None] = ContextVar("connector_tool", default=None)
_CLIENT_SCOPE: ContextVar[ClientScope | None] = ContextVar("client_scope", default=None)
_OAUTH_CLIENT_ID: ContextVar[str | None] = ContextVar("oauth_client_id", default=None)
_COORD_OWNER: ContextVar[str | None] = ContextVar("coord_owner", default=None)
_COORD_VERIFY: ContextVar = ContextVar("coord_verify", default=None)
_INTEROP_CRED: ContextVar[str | None] = ContextVar("interop_cred", default=None)
_INTEROP_INGRESS: ContextVar[str] = ContextVar("interop_ingress", default="local")
_REMOTE_STOP_RECEIPT: ContextVar[dict | None] = ContextVar("remote_stop_receipt", default=None)


async def _bind_authenticated_client(ctx: ServerRequestContext, call_next: CallNext) -> HandlerResult:
    scope = getattr(ctx.request, "scope", None) or {}
    state_map = scope.get("state") or {}
    client = state_map.get(_CLIENT_STATE_KEY)
    oauth_client_id = state_map.get(_OAUTH_CLIENT_ID_KEY)
    saved = _CLIENT_SCOPE.set(client if isinstance(client, ClientScope) else None)
    owner = state_map.get(_COORD_OWNER_KEY)
    saved_owner = _COORD_OWNER.set(owner if isinstance(owner, str) and owner else None)
    verifier = state_map.get(_COORD_VERIFY_KEY)
    saved_verify = _COORD_VERIFY.set(verifier if callable(verifier) else None)
    saved_oauth = _OAUTH_CLIENT_ID.set(
        oauth_client_id if isinstance(oauth_client_id, str) and oauth_client_id else None
    )
    interop_cred = state_map.get(_INTEROP_CRED_KEY)
    saved_interop_cred = _INTEROP_CRED.set(interop_cred if isinstance(interop_cred, str) and interop_cred else None)
    interop_ing = state_map.get(_INTEROP_INGRESS_KEY)
    saved_interop_ing = _INTEROP_INGRESS.set("remote" if interop_ing == "remote" else "local")
    stop_marker = {"authorized": False}
    saved_stop = _REMOTE_STOP_RECEIPT.set(stop_marker)
    try:
        remote_verify = state_map.get(_REMOTE_EPOCH_VERIFY_KEY)
        if callable(remote_verify):
            remote_verify()
        result = await call_next(ctx)
        if callable(remote_verify) and not stop_marker["authorized"]:
            # A read result from an obsolete request must not escape. A
            # mutation might already have committed: never invite blind retry.
            remote_verify(after=True)
        return result
    finally:
        _REMOTE_STOP_RECEIPT.reset(saved_stop)
        _INTEROP_INGRESS.reset(saved_interop_ing)
        _INTEROP_CRED.reset(saved_interop_cred)
        _OAUTH_CLIENT_ID.reset(saved_oauth)
        _COORD_VERIFY.reset(saved_verify)
        _COORD_OWNER.reset(saved_owner)
        _CLIENT_SCOPE.reset(saved)


async def _record_connector_tool(ctx: ServerRequestContext, call_next: CallNext) -> HandlerResult:
    if ctx.method != "tools/call":
        return await call_next(ctx)
    # Each legacy transport can dispatch requests from a long-lived session task.
    # Bind the trace from this request's HTTP metadata, never from that task's context.
    scope = getattr(ctx.request, "scope", None) or {}
    attempt = (scope.get("state") or {}).get(_TRACE_STATE_KEY)
    if not isinstance(attempt, ExecutionReceipt):
        return await call_next(ctx)
    name = (ctx.params or {}).get("name")
    direct_tool = isinstance(name, str) and name in _DIRECT_CONNECTOR_TOOLS
    # Direct tools do not enter Controls.run. A handler error on those paths
    # does not prove whether the function ran before returning the error.
    attempt.name = name if direct_tool else None
    attempt.outcome = "unknown" if direct_tool else "not_executed"
    trace_token = _CONNECTOR_TOOL.set(attempt)
    try:
        result = await call_next(ctx)
        if direct_tool and isinstance(result, dict) and not result.get("isError"):
            attempt.outcome = "success"
        return result
    finally:
        _CONNECTOR_TOOL.reset(trace_token)


class BearerGate:
    _PROXY_FORWARDING_HEADERS = frozenset({
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-forwarded-port",
        "forwarded",
        "via",
        "cf-connecting-ip",
        "true-client-ip",
        "x-real-ip",
    })

    def __init__(self, app, google_app, token: str, hosts: list[str], origins: list[str],
                 close_desktop_transport, trace=None, connector_status=None, client_credentials=None,
                 trace_tools=(), full_access: FullAccess | None = None, tab_bridge=None,
                 oauth: OAuthServer | None = None, hub_local_token: str | None = None,
                 admin_status_handler=None, admin_release_locks_handler=None,
        admin_audit_log_handler=None,
                 admin_cancel_dispatches_handler=None, admin_public_url_handler=None,
                 admin_tunnel_extension_handler=None,
                 admin_custom_domain_handler=None,
                 admin_emergency_stop_handler=None, admin_emergency_latch_handler=None,
                 admin_swarm_pause_handler=None,
                 admin_interop_handler=None,
                 admin_tokens_handler=None, text_steps=None,
                 full_access_tokens=None,
                 transport_security: TransportSecuritySettings | None = None,
                 default_public_mcp_url: str | None = None,
                 max_request_body_size: int | None = None,
                 admin_web_mcp_handler=None,
                 remote_principal_active_checker=None,
                 remote_principal_upsert_handler=None,
                 web_mcp_enabled_checker=None,
                 web_wake_worker=None):
        self.app = app
        self.google_app = google_app
        self.oauth = oauth
        self.mcp_paths = oauth.endpoints.mcp_paths if oauth is not None else frozenset({"/mcp"})
        # The SDK's own idle expiry is a confirmed session termination, the same as an
        # explicit DELETE -- so this listener must release leases whether or not
        # trace_mcp_transport (off by default in production) is enabled. It is kept
        # as its own always-on filter, independent of self.trace below.
        self.idle_watcher = IdleSessionWatcher(close_desktop_transport)

        @asynccontextmanager
        async def lifespan(_):
            # The trace consumes fixed SDK lifecycle messages before the
            # full-access filter removes raw SDK details from stderr.
            with (self.idle_watcher.session_logging(),
                  tab_bridge.listen() if tab_bridge is not None else nullcontext(),
                  self.trace.session_logging() if self.trace is not None else nullcontext(),
                  full_access.redact_sdk_logs() if full_access is not None else nullcontext()):
                async with app.router.lifespan_context(app), google_app.router.lifespan_context(google_app):
                    if web_wake_worker is not None:
                        web_wake_worker.start()
                    try:
                        yield
                    finally:
                        if web_wake_worker is not None:
                            web_wake_worker.stop()

        self.lifecycle = Starlette(lifespan=lifespan)
        self.expected = b"Bearer " + token.encode("ascii")
        self.hub_expected = b"Bearer " + hub_local_token.encode("ascii") if hub_local_token else None
        self.admin_status_handler = admin_status_handler
        self.admin_audit_log_handler = admin_audit_log_handler
        self.admin_release_locks_handler = admin_release_locks_handler
        self.admin_cancel_dispatches_handler = admin_cancel_dispatches_handler
        self.admin_public_url_handler = admin_public_url_handler
        self.admin_tunnel_extension_handler = admin_tunnel_extension_handler
        self.admin_custom_domain_handler = admin_custom_domain_handler
        self.admin_emergency_stop_handler = admin_emergency_stop_handler
        self.admin_emergency_latch_handler = admin_emergency_latch_handler
        self.admin_swarm_pause_handler = admin_swarm_pause_handler
        self.admin_interop_handler = admin_interop_handler
        self.admin_tokens_handler = admin_tokens_handler
        self.admin_web_mcp_handler = admin_web_mcp_handler
        self.remote_principal_active_checker = remote_principal_active_checker
        self.remote_principal_upsert_handler = remote_principal_upsert_handler
        self.web_mcp_enabled_checker = web_mcp_enabled_checker
        self._active_remote_cache_lock = threading.Lock()
        self._active_remote_cache: dict[str, tuple[bool, float]] = {}
        self._recent_public_oauth_401_at: float = 0.0
        self.text_steps = text_steps
        self.voice_streams = None
        self.voice_engine = None
        self.full_access_tokens = full_access_tokens
        self.transport_security = transport_security
        self.default_public_mcp_url = default_public_mcp_url or (oauth.endpoints.public_mcp_url if oauth is not None else None)
        self.full_access = full_access
        self.max_request_body_size = (max_request_body_size if max_request_body_size is not None
                                      else 6 * TEXT_BYTES + 16384 if full_access is not None else 65536)
        self.client_credentials = client_credentials
        self.client_sessions: dict[str, ClientScope] = {}
        self.coordination_sessions: dict[str, str] = {}
        self._id_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self.base_hosts = frozenset(host.encode("ascii") for host in hosts)
        self.hosts = set(self.base_hosts)
        self.base_transport_hosts = (
            list(transport_security.allowed_hosts)
            if transport_security is not None
            else [host for host in hosts]
        )
        oauth_hosts = set(self.hosts)
        if oauth is not None:
            public_netloc = oauth.endpoints.origin.split("://", 1)[-1]
            if public_netloc:
                oauth_hosts.add(public_netloc.encode("ascii"))
        self.base_oauth_hosts = frozenset(oauth_hosts)
        self.oauth_hosts = set(self.base_oauth_hosts)
        self.dynamic_public_host: bytes | None = None
        self.custom_domain_host: bytes | None = None
        self.custom_domain_mcp_url: str | None = None
        self.origins = {origin.encode("ascii") for origin in origins}
        self.close_desktop_transport = close_desktop_transport
        self.trace = TransportTrace(trace, trace_tools) if trace is not None else None
        self.connector_status = connector_status
        self._report(self.connector_status, {"stage": "waiting"})

    @staticmethod
    def _is_loopback_peer(scope) -> bool:
        client = scope.get("client")
        if not client:
            return True
        host = str(client[0]).split("%", 1)[0]
        return host in {"127.0.0.1", "::1", "testclient"}

    def _classify_request_scope(self, scope, headers: Headers) -> str:
        hosts = headers.getlist("host")
        is_local_host = len(hosts) == 1 and hosts[0].encode("latin-1") in self.base_hosts
        if self._is_loopback_peer(scope) and not self._has_proxy_forwarding_headers(headers) and is_local_host:
            return "local_http"
        return "public_tunnel"

    @staticmethod
    def _extract_rpc_tool_name(body: bytes) -> str:
        if not body:
            return "mcp"
        try:
            payload = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            return "mcp"
        if isinstance(payload, list) and payload:
            payload = payload[0]
        if not isinstance(payload, dict):
            return "mcp"
        method = str(payload.get("method") or "mcp")
        if method == "tools/call":
            params = payload.get("params")
            if isinstance(params, dict) and isinstance(params.get("name"), str) and params["name"].strip():
                return params["name"].strip()[:80]
        return method[:80]

    @staticmethod
    def _normalize_host_header(raw_host: str) -> bytes:
        normalized = raw_host.strip().lower()
        if normalized.endswith(":443") and not normalized.startswith("["):
            host_only = normalized[:-4]
            if host_only and ":" not in host_only:
                normalized = host_only
        elif normalized.startswith("[") and normalized.endswith("]:443"):
            normalized = normalized[:-4]
        return normalized.encode("latin-1")

    @staticmethod
    def _has_proxy_forwarding_headers(headers: Headers) -> bool:
        for name in headers.keys():
            lowered = name.lower()
            if lowered in BearerGate._PROXY_FORWARDING_HEADERS or lowered.startswith("tailscale-"):
                return True
        return False

    def _rebuild_allowed_hosts(self) -> None:
        """根据当前激活的公网入口重建 Host 白名单，永不修改 base_hosts（确保管理口与本地作用域隔离）。"""
        extra_host = self.dynamic_public_host or self.custom_domain_host
        if extra_host is None:
            self.hosts = set(self.base_hosts)
            self.oauth_hosts = set(self.base_oauth_hosts)
            if self.transport_security is not None:
                self.transport_security.allowed_hosts = list(self.base_transport_hosts)
            return
        host_text = extra_host.decode("ascii")
        self.hosts = set(self.base_hosts) | {extra_host}
        self.oauth_hosts = set(self.base_oauth_hosts) | {extra_host}
        if self.transport_security is not None:
            self.transport_security.allowed_hosts = list(self.base_transport_hosts) + [host_text]

    def set_active_public_url(self, public_base_url: str | None) -> str | None:
        normalized = validate_tailscale_public_base_url(public_base_url)
        if normalized is None:
            self.dynamic_public_host = None
            self._rebuild_allowed_hosts()
            if self.oauth is not None:
                fallback_url = self.custom_domain_mcp_url or self.default_public_mcp_url
                if fallback_url:
                    self.oauth.update_endpoints(OAuthEndpoints.from_public_url(fallback_url))
                    self.mcp_paths = self.oauth.endpoints.mcp_paths
            return None

        exact_host = normalized.split("://", 1)[1]
        self.dynamic_public_host = exact_host.encode("ascii")
        self._rebuild_allowed_hosts()
        if self.oauth is not None:
            self.oauth.update_endpoints(OAuthEndpoints.from_public_url(f"{normalized}/mcp"))
            self.mcp_paths = self.oauth.endpoints.mcp_paths
        return normalized

    def set_active_custom_domain(self, custom_url: str | None) -> str | None:
        """热更新自有域名 Host 白名单与 OAuth 端点，不改动 base_hosts 也不降低任何门禁。"""
        parsed = validate_custom_domain_url(custom_url)
        if parsed is None:
            self.custom_domain_host = None
            self.custom_domain_mcp_url = None
            self._rebuild_allowed_hosts()
            if self.oauth is not None and self.dynamic_public_host is None and self.default_public_mcp_url:
                self.oauth.update_endpoints(OAuthEndpoints.from_public_url(self.default_public_mcp_url))
                self.mcp_paths = self.oauth.endpoints.mcp_paths
            return None

        mcp_url, _base_url, host_header = parsed
        self.custom_domain_host = host_header.encode("ascii")
        self.custom_domain_mcp_url = mcp_url
        self._rebuild_allowed_hosts()
        if self.oauth is not None and self.dynamic_public_host is None:
            self.oauth.update_endpoints(OAuthEndpoints.from_public_url(mcp_url))
            self.mcp_paths = self.oauth.endpoints.mcp_paths
        return mcp_url

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.lifecycle(scope, receive, send)
            return
        response_started = False
        async def send_once(message):
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)
        try:
            if self.full_access is not None:
                with self.full_access.scope_logs():
                    await self._http(scope, receive, send_once)
                return
            await self._http(scope, receive, send_once)
        except RequestBodyError as exc:
            if response_started:
                raise
            if exc.status_code is not None:
                await JSONResponse({"error": exc.code}, status_code=exc.status_code)(scope, receive, send)
        except TokenStorageError:
            if response_started:
                # The response is already in flight; never send a second start.
                raise
            await JSONResponse({"error": "token_storage_unavailable"}, status_code=503)(scope, receive, send)

    async def _http(self, scope, receive, send):
        headers = Headers(scope=scope)
        if self.oauth is not None and self.oauth.handles_path(scope["path"]):
            hosts = headers.getlist("host")
            if len(hosts) > 1:
                await Response(status_code=400)(scope, receive, send)
                return
            if not hosts or self._normalize_host_header(hosts[0]) not in self.oauth_hosts:
                await Response(status_code=421)(scope, receive, send)
                return
            request_route = self._classify_request_scope(scope, headers)
            if scope["path"] in self.oauth.endpoints.authorize_paths and scope["method"] == "POST":
                origins = headers.getlist("origin")
                normalized_host_text = self._normalize_host_header(hosts[0]).decode("latin-1")
                xf_proto = (headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
                effective_scheme = xf_proto if xf_proto in ("http", "https") else scope.get("scheme", "http")
                expected_origin = (self.oauth.endpoints.origin if request_route == "public_tunnel"
                                   else f"{effective_scheme}://{normalized_host_text}")
                origin_val = origins[0].rstrip("/").lower() if len(origins) == 1 else ""
                if len(origins) > 1 or (origins and origin_val != expected_origin.rstrip("/").lower() and origin_val != "null"):
                    await Response(status_code=403)(scope, receive, send)
                    return
            scope = {**scope, "_ocu_oauth_route": request_route, "_ocu_oauth_host": hosts[0]}
            bridge_browser_redirect = (
                scope["path"] in self.oauth.endpoints.authorize_paths
                and scope["method"] == "POST"
                and "text/html" in (headers.get("accept") or "").lower()
            )
            if bridge_browser_redirect:
                orig_send = send
                intercepted_redirect = False

                async def _browser_redirect_send(message):
                    nonlocal intercepted_redirect
                    mtype = message.get("type")
                    if mtype == "http.response.start" and message.get("status") == 302:
                        loc = ""
                        for hk, hv in (message.get("headers") or []):
                            if hk.lower() == b"location":
                                loc = hv.decode("latin-1", "replace").strip()
                                break
                        if (
                            loc.startswith(("https://", "http://"))
                            and "\r" not in loc
                            and "\n" not in loc
                            and "\x00" not in loc
                        ):
                            intercepted_redirect = True
                            esc_loc = html.escape(loc, quote=True)
                            body_bytes = (
                                "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                                "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                                "<meta name=\"referrer\" content=\"no-referrer\">"
                                f"<meta http-equiv=\"refresh\" content=\"0;url={esc_loc}\">"
                                "<title>正在返回客户端</title>"
                                "<style>body{font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;"
                                "margin:0;padding:24px;display:flex;justify-content:center;align-items:center;"
                                "min-height:100vh}main{background:#1e293b;border:1px solid #334155;"
                                "border-radius:14px;max-width:460px;width:100%;padding:24px;text-align:center}"
                                "a{color:#60a5fa;font-weight:600}</style></head><body><main>"
                                "<p>授权已完成，正在返回客户端…</p>"
                                f"<p><a href=\"{esc_loc}\">继续返回客户端</a></p>"
                                "</main></body></html>"
                            ).encode("utf-8")
                            resp_headers = [
                                (b"content-type", b"text/html; charset=utf-8"),
                                (b"content-length", str(len(body_bytes)).encode("ascii")),
                                (b"cache-control", b"no-store"),
                                (b"pragma", b"no-cache"),
                                (b"referrer-policy", b"no-referrer"),
                                (b"x-frame-options", b"DENY"),
                                (b"x-content-type-options", b"nosniff"),
                                (
                                    b"content-security-policy",
                                    b"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
                                ),
                            ]
                            await orig_send({
                                "type": "http.response.start",
                                "status": 200,
                                "headers": resp_headers,
                            })
                            await orig_send({
                                "type": "http.response.body",
                                "body": body_bytes,
                                "more_body": False,
                            })
                            return
                    if mtype == "http.response.body" and intercepted_redirect:
                        return
                    await orig_send(message)

                send = _browser_redirect_send
            public_gate = (self.full_access_tokens is not None and request_route == "public_tunnel")
            if public_gate:
                status = await asyncio.to_thread(self.full_access_tokens.status)
                remote_epoch = (status.get("remote_generation"), status.get("remote_enabled_at"))
                if not status.get("remote_allowed") or remote_epoch == (None, None):
                    await JSONResponse({"error": status.get("remote_reason") or "remote_access_disabled"}, status_code=403)(scope, receive, send)
                    return

                def remote_guard():
                    current = self.full_access_tokens.status()
                    return current.get("remote_allowed") is True and (current.get("remote_generation"), current.get("remote_enabled_at")) == remote_epoch

                # Reopening the switch never restores a request admitted in its old generation.
                # OAuth handlers await the request body before registering or issuing tokens.
                # Recheck after each body read, before the handler consumes the bytes.
                class RemoteAccessClosed(Exception):
                    pass

                async def guarded_receive():
                    message = await receive()
                    if not remote_guard():
                        raise RemoteAccessClosed("remote_access_disabled_or_changed")
                    return message

                # The request can wait for CIMD metadata; revalidate the switch
                # at pending admission, local approval and code consumption.
                scope = {**scope, "_ocu_oauth_remote_guard": remote_guard}
                try:
                    await self.oauth.handle_http(scope, guarded_receive, send)
                except RemoteAccessClosed as exc:
                    await JSONResponse({"error": str(exc)}, status_code=403)(scope, receive, send)
            else:
                await self.oauth.handle_http(scope, receive, send)
            return

        values = headers.getlist("authorization")
        presented = values[0].encode("latin-1") if len(values) == 1 else b""
        is_hub_local = bool(self.hub_expected is not None and secrets.compare_digest(presented, self.hub_expected))
        if scope["path"] == "/_hub/admin" or scope["path"].startswith("/_hub/admin/"):
            if not self._is_loopback_peer(scope) or self._has_proxy_forwarding_headers(headers):
                await Response(status_code=403)(scope, receive, send)
                return
            hosts = headers.getlist("host")
            origins = headers.getlist("origin")
            if len(hosts) > 1 or len(origins) > 1:
                await Response(status_code=400)(scope, receive, send)
                return
            if not hosts or hosts[0].encode("latin-1") not in self.base_hosts:
                await Response(status_code=421)(scope, receive, send)
                return
            if origins and origins[0].encode("latin-1") not in self.origins:
                await Response(status_code=403)(scope, receive, send)
                return
            if not is_hub_local:
                await Response(
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer", "X-OCU-Service": "open-computeruse"},
                )(scope, receive, send)
                return
            method = scope["method"]
            if scope["path"] == "/_hub/admin/status":
                if method != "GET":
                    await Response(status_code=405, headers={"X-OCU-Service": "open-computeruse"})(scope, receive, send)
                    return
                payload = await asyncio.to_thread(self.admin_status_handler) if self.admin_status_handler else {"ok": True}
                await JSONResponse(payload, headers={"X-OCU-Service": "open-computeruse", "Cache-Control": "no-store"})(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/audit-log":
                if method != "GET":
                    await Response(status_code=405, headers={"X-OCU-Service": "open-computeruse"})(scope, receive, send)
                    return
                qs = scope.get("query_string") or b""
                lim = 30
                try:
                    from urllib.parse import parse_qs
                    vals = parse_qs(qs.decode("utf-8", errors="ignore")).get("limit")
                    if vals:
                        lim = max(1, min(100, int(vals[0])))
                except Exception:
                    lim = 30
                payload = await asyncio.to_thread(self.admin_audit_log_handler, lim) if self.admin_audit_log_handler else {"ok": True, "events": []}
                await JSONResponse(payload, headers={"X-OCU-Service": "open-computeruse", "Cache-Control": "no-store"})(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/oauth-consent":
                # This branch is nested under the independent local-admin bearer,
                # raw loopback peer, no-forwarding, Host and Origin gates above.
                # Never expose the nonce or verification code through MCP tools.
                private_headers = {"Cache-Control": "no-store", "Pragma": "no-cache"}
                if self.oauth is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404, headers=private_headers)(scope, receive, send)
                    return
                if method == "GET":
                    pending_item = await asyncio.to_thread(self.oauth.local_pending)
                    await JSONResponse({"pending": pending_item}, headers=private_headers)(scope, receive, send)
                    return
                if method != "POST":
                    await Response(status_code=405, headers={"Allow": "GET, POST"})(scope, receive, send)
                    return
                from .oauth import _OAuthBodyDisconnected
                from .web_member_profiles import (
                    WEB_MEMBER_PLATFORMS,
                    match_web_platform_by_redirect_uri,
                    normalize_remote_platform,
                )
                try:
                    raw = await self.oauth._read_body(receive, limit=4096)
                    command = json.loads(raw)
                except _OAuthBodyDisconnected:
                    return
                except (ValueError, RecursionError, TypeError):
                    await JSONResponse({"ok": False, "error": "invalid_request"}, status_code=400, headers=private_headers)(scope, receive, send)
                    return
                if not isinstance(command, dict):
                    await JSONResponse({"ok": False, "error": "invalid_request"}, status_code=400, headers=private_headers)(scope, receive, send)
                    return
                has_as_room = "as_room_member" in command
                as_room_member = command.get("as_room_member")
                raw_platform = command.get("platform")
                raw_alias = command.get("alias")
                # Strip only the 3 known web-member extension keys; preserve unknown keys so oauth rejects garbage.
                oauth_cmd = {k: v for k, v in command.items() if k not in {"as_room_member", "platform", "alias"}}
                if (
                    command.get("action") == "approve"
                    and isinstance(command.get("req_id"), str)
                    and isinstance(command.get("nonce"), str)
                ):
                    pending_item = await asyncio.to_thread(self.oauth.local_pending)
                    if (
                        isinstance(pending_item, dict)
                        and secrets.compare_digest(str(pending_item.get("req_id") or ""), command["req_id"])
                        and secrets.compare_digest(str(pending_item.get("nonce") or ""), command["nonce"])
                    ):
                        matched_web_platform = match_web_platform_by_redirect_uri(pending_item.get("redirect_uri"))
                        want_web_member = (as_room_member is True)
                        if want_web_member:
                            exp_on = bool(await asyncio.to_thread(self.web_mcp_enabled_checker)) if self.web_mcp_enabled_checker is not None else False
                            if not exp_on:
                                await JSONResponse(
                                    {
                                        "ok": False,
                                        "error": "web_mcp_members_disabled",
                                        "message": "网页 AI 接入群聊实验开关已关闭，请先在设置中开启。",
                                    },
                                    status_code=403,
                                    headers=private_headers,
                                )(scope, receive, send)
                                return
                            try:
                                eff_platform = normalize_remote_platform(
                                    str(raw_platform) if raw_platform is not None else None,
                                    default=matched_web_platform or "",
                                )
                            except ValueError as exc:
                                await JSONResponse(
                                    {"ok": False, "error": "invalid_platform", "message": str(exc)},
                                    status_code=400,
                                    headers=private_headers,
                                )(scope, receive, send)
                                return
                            if eff_platform not in WEB_MEMBER_PLATFORMS:
                                await JSONResponse(
                                    {
                                        "ok": False,
                                        "error": "invalid_platform",
                                        "message": "网页成员 platform 必须是 gemini_web、claude_web 或 meta_muse。",
                                    },
                                    status_code=400,
                                    headers=private_headers,
                                )(scope, receive, send)
                                return
                            if self.remote_principal_upsert_handler is None:
                                await JSONResponse(
                                    {"ok": False, "error": "remote_principal_storage_unavailable", "message": "远程主体登记不可用，未放行授权码。"},
                                    status_code=500,
                                    headers=private_headers,
                                )(scope, receive, send)
                                return
                            p_cid = str(pending_item.get("client_id") or "").strip()
                            if not p_cid:
                                await JSONResponse(
                                    {"ok": False, "error": "invalid_client_id", "message": "待审批请求缺少 client_id。"},
                                    status_code=400,
                                    headers=private_headers,
                                )(scope, receive, send)
                                return
                            p_cname = str(pending_item.get("client_name") or "").strip()
                            p_alias = str(raw_alias or "").strip()[:64]
                            try:
                                await asyncio.to_thread(
                                    self.remote_principal_upsert_handler,
                                    p_cid,
                                    p_cname,
                                    p_alias,
                                    eff_platform,
                                )
                            except Exception as exc:
                                await JSONResponse(
                                    {
                                        "ok": False,
                                        "error": "remote_principal_persist_failed",
                                        "message": f"登记网页成员主体失败，已拒绝放出授权码：{type(exc).__name__}",
                                    },
                                    status_code=409,
                                    headers=private_headers,
                                )(scope, receive, send)
                                return
                            self.invalidate_remote_principal_cache(p_cid)
                            result = await asyncio.to_thread(self.oauth.local_decision, oauth_cmd)
                            if result.get("ok"):
                                result = {
                                    **result,
                                    "as_room_member": True,
                                    "principal_key": f"oc:{p_cid}",
                                    "member_key": f"oc:{p_cid}",
                                    "platform": eff_platform,
                                }
                            await JSONResponse(result, status_code=200 if result.get("ok") else 409, headers=private_headers)(scope, receive, send)
                            return
                result = await asyncio.to_thread(self.oauth.local_decision, oauth_cmd)
                await JSONResponse(result, status_code=200 if result.get("ok") else 409, headers=private_headers)(scope, receive, send)
                return
            if scope["path"].startswith("/_hub/admin/web-mcp/"):
                private_headers = {"Cache-Control": "no-store", "Pragma": "no-cache"}
                if self.admin_web_mcp_handler is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404, headers=private_headers)(scope, receive, send)
                    return
                subpath = scope["path"][len("/_hub/admin/web-mcp/"):].strip("/")
                if subpath in {"settings", "members", "wake-queue"} and method == "GET":
                    st_code, payload = await asyncio.to_thread(self.admin_web_mcp_handler, subpath, "GET", {})
                    await JSONResponse(payload, status_code=st_code, headers=private_headers)(scope, receive, send)
                    return
                if subpath in {"settings", "revoke", "wake-now"} and method == "POST":
                    from .oauth import _OAuthBodyDisconnected
                    try:
                        raw = await self.oauth._read_body(receive, limit=8192) if self.oauth is not None else (await self._buffer_request_body(receive))[0]
                        body = json.loads(raw) if raw else {}
                        if not isinstance(body, dict):
                            raise ValueError
                    except _OAuthBodyDisconnected:
                        return
                    except (ValueError, RecursionError, TypeError):
                        await JSONResponse({"ok": False, "error": "invalid_request"}, status_code=400, headers=private_headers)(scope, receive, send)
                        return
                    st_code, payload = await asyncio.to_thread(self.admin_web_mcp_handler, subpath, "POST", body)
                    await JSONResponse(payload, status_code=st_code, headers=private_headers)(scope, receive, send)
                    return
                await Response(status_code=405, headers={"Allow": "GET, POST"})(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/oauth/clients":
                private_headers = {"Cache-Control": "no-store", "Pragma": "no-cache"}
                if method != "GET":
                    await Response(status_code=405, headers={"Allow": "GET"})(scope, receive, send)
                    return
                if self.oauth is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404, headers=private_headers)(scope, receive, send)
                    return
                clients = await asyncio.to_thread(self.oauth.list_clients)
                await JSONResponse({"ok": True, "clients": clients}, headers=private_headers)(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/oauth/clients/revoke":
                private_headers = {"Cache-Control": "no-store", "Pragma": "no-cache"}
                if method != "POST":
                    await Response(status_code=405, headers={"Allow": "POST"})(scope, receive, send)
                    return
                if self.oauth is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404, headers=private_headers)(scope, receive, send)
                    return
                from .oauth import _OAuthBodyDisconnected
                try:
                    raw = await self.oauth._read_body(receive, limit=4096)
                    command = json.loads(raw) if raw else {}
                    if not isinstance(command, dict):
                        raise ValueError
                except _OAuthBodyDisconnected:
                    return
                except (ValueError, RecursionError, TypeError):
                    await JSONResponse({"ok": False, "error": "invalid_request"}, status_code=400, headers=private_headers)(scope, receive, send)
                    return
                client_id = command.get("client_id")
                if not isinstance(client_id, str) or not client_id.strip():
                    await JSONResponse({"ok": False, "error": "invalid_client_id"}, status_code=400, headers=private_headers)(scope, receive, send)
                    return
                result = await asyncio.to_thread(self.oauth.revoke_client, client_id)
                status_code = 200 if result.get("ok") else (404 if result.get("error") == "client_not_found" else 400)
                await JSONResponse(result, status_code=status_code, headers=private_headers)(scope, receive, send)
                return
            if scope["path"] in {"/_hub/admin/tunnel-extension/status", "/_hub/admin/tunnel-extension/preflight"}:
                if method != "GET":
                    await Response(status_code=405)(scope, receive, send)
                    return
                action = scope["path"].rsplit("/", 1)[-1]
                if self.admin_tunnel_extension_handler is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404)(scope, receive, send)
                    return
                status_code, payload = await asyncio.to_thread(self.admin_tunnel_extension_handler, action, False)
                await JSONResponse(payload, status_code=status_code)(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/custom-domain/status":
                if method != "GET":
                    await Response(status_code=405)(scope, receive, send)
                    return
                if self.admin_custom_domain_handler is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404)(scope, receive, send)
                    return
                status_code, payload = await self.admin_custom_domain_handler("status", {})
                await JSONResponse(payload, status_code=status_code)(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/tokens/status":
                if method != "GET":
                    await Response(status_code=405, headers={"Allow": "GET"})(scope, receive, send)
                    return
                if self.admin_tokens_handler is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404)(scope, receive, send)
                    return
                status_code, payload = await asyncio.to_thread(self.admin_tokens_handler, "status", {})
                await JSONResponse(payload, status_code=status_code)(scope, receive, send)
                return
            if method != "POST":
                await Response(status_code=405)(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/text-step":
                if self.text_steps is None or self.full_access is not None or self.client_credentials:
                    await Response(status_code=403)(scope, receive, send)
                    return
                from .target_identity import PINNED_OBSERVE_LIMIT, TextStepTooLarge, parse_text_step_payload
                raw = bytearray()
                while True:
                    event = await receive()
                    if event["type"] != "http.request":
                        return
                    if len(raw) + len(event.get("body", b"")) > PINNED_OBSERVE_LIMIT:
                        await Response(status_code=413)(scope, receive, send)
                        return
                    raw.extend(event.get("body", b""))
                    if not event.get("more_body"):
                        break
                try:
                    command = parse_text_step_payload(raw)
                except TextStepTooLarge:
                    await Response(status_code=413)(scope, receive, send)
                    return
                except (ValueError, RecursionError):
                    await Response(status_code=400)(scope, receive, send)
                    return
                payload = await self.text_steps.handle(command)
                await JSONResponse(payload, headers={"Cache-Control": "no-store"})(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/sidekick-replay":
                if self.text_steps is None or self.full_access is not None or self.client_credentials:
                    await Response(status_code=403)(scope, receive, send)
                    return
                raw = bytearray()
                while True:
                    event = await receive()
                    if event["type"] != "http.request":
                        return
                    raw.extend(event.get("body", b""))
                    if len(raw) > 4096:
                        await Response(status_code=413)(scope, receive, send)
                        return
                    if not event.get("more_body"):
                        break
                try:
                    command = json.loads(raw) if raw else {}
                    if not isinstance(command, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    await Response(status_code=400)(scope, receive, send)
                    return
                from .sidekick_replay import TaskReplayStore
                op = command.get("op")
                def _run_replay_op():
                    store = TaskReplayStore()
                    if op == "list":
                        return {"ok": True, "tasks": store.list_tasks(int(command.get("limit", 40)))}
                    if op == "get":
                        task = store.get_task(str(command.get("task_id", "")))
                        return {"ok": task is not None, "task": task}
                    if op == "delete":
                        return {"ok": store.delete_task(str(command.get("task_id", "")))}
                    if op == "prune":
                        removed = store.prune_expired(int(command.get("retention_days", 14)))
                        return {"ok": True, "removed": removed}
                    return {"ok": False, "error": "invalid_op"}
                try:
                    payload = await asyncio.to_thread(_run_replay_op)
                except (ValueError, TypeError):
                    await JSONResponse({"ok": False, "error": "invalid_request"}, status_code=400)(scope, receive, send)
                    return
                await JSONResponse(payload, headers={"Cache-Control": "no-store"})(scope, receive, send)
                return
            if scope["path"] in {"/_hub/admin/voice-status", "/_hub/admin/voice-download", "/_hub/admin/voice-transcribe", "/_hub/admin/voice-stream"}:
                if self.text_steps is None or self.full_access is not None or self.client_credentials:
                    await Response(status_code=403)(scope, receive, send)
                    return
                limit = 10 * 1024 * 1024 if scope["path"].endswith("/voice-transcribe") else 4096
                raw = bytearray()
                while True:
                    event = await receive()
                    if event["type"] != "http.request":
                        return
                    raw.extend(event.get("body", b""))
                    if len(raw) > limit:
                        await Response(status_code=413)(scope, receive, send)
                        return
                    if not event.get("more_body"):
                        break
                try:
                    command = json.loads(raw) if raw else {}
                    if not isinstance(command, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    await Response(status_code=400)(scope, receive, send)
                    return
                if scope["path"].endswith("/voice-stream"):
                    from .voice_stream import Sessions
                    if self.voice_streams is None:
                        self.voice_streams = Sessions()
                    try:
                        payload = await asyncio.to_thread(self.voice_streams.handle, command)
                        if payload.get("stop"):
                            for live in list(self.text_steps.active.values()):
                                live.cancel("stopped")
                    except Exception:
                        payload = {"ok": False, "error": "stream_unavailable"}
                    await JSONResponse(payload, headers={"Cache-Control": "no-store"})(scope, receive, send)
                    return
                from .voice_stt import LocalWhisperEngine, decode_audio_request
                if self.voice_engine is None:
                    self.voice_engine = LocalWhisperEngine()
                model = command.get("model") if isinstance(command.get("model"), str) else "tiny"
                if scope["path"].endswith("/voice-status"):
                    payload = await asyncio.to_thread(self.voice_engine.status, model)
                elif scope["path"].endswith("/voice-download"):
                    payload = await asyncio.to_thread(self.voice_engine.download_model, model)
                else:
                    try:
                        audio_bytes, model_name, language = decode_audio_request(command)
                    except (ValueError, TypeError):
                        await JSONResponse({"ok": False, "error": "invalid_audio"}, status_code=400)(scope, receive, send)
                        return
                    payload = await asyncio.to_thread(self.voice_engine.transcribe, audio_bytes, model_name, language)
                await JSONResponse(payload, headers={"Cache-Control": "no-store"})(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/release-all-locks":
                payload = await asyncio.to_thread(self.admin_release_locks_handler) if self.admin_release_locks_handler else {"ok": True, "released": 0}
                await JSONResponse(payload)(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/cancel-all-dispatches":
                payload = await asyncio.to_thread(self.admin_cancel_dispatches_handler) if self.admin_cancel_dispatches_handler else {"ok": True, "canceled": 0}
                await JSONResponse(payload)(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/emergency-stop":
                if self.admin_emergency_stop_handler is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404)(scope, receive, send)
                    return
                if self.admin_emergency_latch_handler is not None:
                    self.admin_emergency_latch_handler()
                # A confirmed local stop command is deliberately effective even
                # if the client disconnects before the durable receipt arrives.
                payload = await asyncio.shield(asyncio.to_thread(self.admin_emergency_stop_handler))
                await JSONResponse(payload, status_code=200 if payload.get("ok") is True else 503)(scope, receive, send)
                return
            if scope["path"] in {"/_hub/admin/swarm/pause", "/_hub/admin/swarm/resume"}:
                paused = scope["path"].endswith("/pause")
                payload = (
                    await asyncio.to_thread(self.admin_swarm_pause_handler, paused)
                    if self.admin_swarm_pause_handler
                    else {"ok": True, "swarm_paused": paused}
                )
                await JSONResponse(payload)(scope, receive, send)
                return
            if scope["path"].startswith("/_hub/admin/room-attachment/"):
                from .room_attachments import handle_attachment_http
                await handle_attachment_http(scope, receive, send)
                return
            if scope["path"].startswith("/_hub/admin/interop/"):
                if self.admin_interop_handler is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404)(scope, receive, send)
                    return
                if method != "POST":
                    await Response(status_code=405)(scope, receive, send)
                    return
                chunks_io: list[bytes] = []
                total_io = 0
                while True:
                    event = await receive()
                    if event["type"] != "http.request":
                        return
                    b = event.get("body", b"")
                    total_io += len(b)
                    if total_io > 32768:
                        await JSONResponse({"ok": False, "error": "payload_too_large"}, status_code=413)(scope, receive, send)
                        return
                    chunks_io.append(b)
                    if not event.get("more_body", False):
                        break
                try:
                    raw_io = b"".join(chunks_io).decode("utf-8").strip()
                    body_io = json.loads(raw_io) if raw_io else {}
                    if not isinstance(body_io, dict):
                        raise ValueError("Expected JSON object")
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                    await JSONResponse({"ok": False, "error": str(exc)}, status_code=400)(scope, receive, send)
                    return
                subpath = scope["path"][len("/_hub/admin/interop/"):]
                status_code, payload = await asyncio.to_thread(self.admin_interop_handler, subpath, body_io)
                await JSONResponse(payload, status_code=status_code)(scope, receive, send)
                return
            if scope["path"] in {"/_hub/admin/custom-domain/configure", "/_hub/admin/custom-domain/disable",
                                  "/_hub/admin/custom-domain/probe"}:
                action = scope["path"].rsplit("/", 1)[-1]
                if self.admin_custom_domain_handler is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404)(scope, receive, send)
                    return
                chunks_cd: list[bytes] = []
                total_cd = 0
                while True:
                    event = await receive()
                    if event["type"] != "http.request":
                        return  # Incomplete/disconnected admin command never mutates state.
                    b = event.get("body", b"")
                    total_cd += len(b)
                    if total_cd > 4096:
                        await JSONResponse({"ok": False, "error": "payload_too_large"}, status_code=413)(scope, receive, send)
                        return
                    chunks_cd.append(b)
                    if not event.get("more_body", False):
                        break
                try:
                    raw_cd = b"".join(chunks_cd).decode("utf-8").strip()
                    body_cd = json.loads(raw_cd) if raw_cd else {}
                    if not isinstance(body_cd, dict):
                        raise ValueError("Expected JSON object")
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                    await JSONResponse({"ok": False, "error": str(exc)}, status_code=400)(scope, receive, send)
                    return
                status_code, payload = await self.admin_custom_domain_handler(action, body_cd)
                await JSONResponse(payload, status_code=status_code)(scope, receive, send)
                return
            if scope["path"] in {"/_hub/admin/tunnel-extension/start", "/_hub/admin/tunnel-extension/stop",
                                  "/_hub/admin/tunnel-extension/fallback-start", "/_hub/admin/tunnel-extension/fallback-stop"}:
                action = scope["path"].rsplit("/", 1)[-1]
                if self.admin_tunnel_extension_handler is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404)(scope, receive, send)
                    return
                query = scope.get("query_string", b"").decode("latin-1")
                keep_config = "keep_config=1" in query or "keep_config=true" in query.lower()
                status_code, payload = await asyncio.to_thread(self.admin_tunnel_extension_handler, action, keep_config)
                await JSONResponse(payload, status_code=status_code)(scope, receive, send)
                return
            if scope["path"].startswith("/_hub/admin/tokens/"):
                action = scope["path"].rsplit("/", 1)[-1]
                if self.admin_tokens_handler is None:
                    await JSONResponse({"ok": False, "error": "unsupported"}, status_code=404)(scope, receive, send)
                    return
                if method != "POST":
                    await Response(status_code=405)(scope, receive, send)
                    return
                chunks_tok: list[bytes] = []
                total_tok = 0
                while True:
                    event = await receive()
                    if event["type"] != "http.request":
                        return  # incomplete body/disconnect never performs a mutation
                    b = event.get("body", b"")
                    total_tok += len(b)
                    if total_tok > 4096:
                        await JSONResponse({"ok": False, "error": "payload_too_large"}, status_code=413)(scope, receive, send)
                        return
                    chunks_tok.append(b)
                    if not event.get("more_body", False):
                        break
                try:
                    body_obj = json.loads(b"".join(chunks_tok).decode("utf-8")) if chunks_tok else {}
                    if not isinstance(body_obj, dict):
                        raise ValueError("Expected JSON object")
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                    await JSONResponse({"ok": False, "error": str(exc)}, status_code=400)(scope, receive, send)
                    return
                status_code, payload = await asyncio.to_thread(self.admin_tokens_handler, action, body_obj)
                await JSONResponse(payload, status_code=status_code)(scope, receive, send)
                return
            if scope["path"] == "/_hub/admin/public-url":
                chunks: list[bytes] = []
                total = 0
                while True:
                    event = await receive()
                    if event["type"] != "http.request":
                        return  # A disconnected request cannot clear the active URL.
                    body = event.get("body", b"")
                    total += len(body)
                    if total > 8192:
                        await JSONResponse({"ok": False, "error": "payload_too_large"}, status_code=413)(scope, receive, send)
                        return
                    chunks.append(body)
                    if not event.get("more_body", False):
                        break
                try:
                    raw_obj = json.loads(b"".join(chunks).decode("utf-8")) if chunks else {}
                    if not isinstance(raw_obj, dict):
                        raise ValueError("Expected JSON object")
                    raw_url = raw_obj["public_url"] if "public_url" in raw_obj else raw_obj.get("public_base_url")
                    normalized = validate_tailscale_public_base_url(raw_url)
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                    await JSONResponse({"ok": False, "error": str(exc)}, status_code=400)(scope, receive, send)
                    return
                if self.admin_public_url_handler is not None:
                    payload = await asyncio.to_thread(self.admin_public_url_handler, normalized)
                else:
                    self.set_active_public_url(normalized)
                    payload = {"ok": True, "public_url": normalized}
                await JSONResponse(payload)(scope, receive, send)
                return
            await Response(status_code=404)(scope, receive, send)
            return

        matched_token_scope: str | None = None
        remote_epoch: str | None = None
        if self.full_access is not None:
            client = None
            bearer_valid = False
            if self.full_access_tokens is not None:
                req_scope = self._classify_request_scope(scope, headers)
                # Remote Access Master Switch blocks public tunnel traffic even when the token matches.
                if req_scope == "public_tunnel":
                    remote_epoch, remote_reason = await asyncio.to_thread(self.full_access_tokens.admit_remote_epoch)
                    if remote_epoch is None:
                        await JSONResponse(
                            {
                                "error": remote_reason,
                                "message": "远程访问总开关已关闭或已到期自动关闭，请在本机控制台重新开启。",
                            },
                            status_code=403,
                        )(scope, receive, send)
                        return
                try:
                    scoped_client, denied_reason = await asyncio.to_thread(
                        self.full_access_tokens.authenticate, presented, req_scope, instance=self.full_access.instance, expected_remote_epoch=remote_epoch)
                except TokenStorageError:
                    await JSONResponse({"error": "token_storage_unavailable"}, status_code=503)(scope, receive, send)
                    return
                if denied_reason in {"token_storage_unavailable", "scoped_token_inactive"}:
                    status_code = 503 if denied_reason == "token_storage_unavailable" else 401
                    await JSONResponse(
                        {"error": denied_reason},
                        status_code=status_code,
                        headers={"X-OCU-Service": "open-computeruse"},
                    )(scope, receive, send)
                    return
                # Closure between the first check and scoped authentication must never fall back
                # to a legacy credential or OAuth bearer token.
                if req_scope == "public_tunnel" and denied_reason in {"remote_access_disabled", "remote_access_expired", "remote_access_epoch_changed"}:
                    await JSONResponse({"error": denied_reason}, status_code=403)(scope, receive, send)
                    return
                if scoped_client is not None:
                    client = scoped_client
                    bearer_valid = True
                    matched_token_scope = req_scope
            if not bearer_valid:
                client = self.full_access.authenticate(presented)
                bearer_valid = client is not None
                if bearer_valid and self._classify_request_scope(scope, headers) == "public_tunnel":
                    client = self.full_access.public_principal(remote_epoch)
        else:
            client = self._named_client(presented) if self.client_credentials else None
            bearer_valid = client is not None if self.client_credentials else secrets.compare_digest(presented, self.expected)
        if not bearer_valid and is_hub_local and self.full_access is None and not self.client_credentials:
            bearer_valid = True
        oauth_client_id: str | None = None
        oauth_family_mat: str | None = None
        coord_owner: str | None = None
        coord_verify = None
        if not bearer_valid and self.oauth is not None:
            oauth_record = self.oauth.authenticate_bearer(presented)
            if oauth_record is not None:
                bearer_valid = True
                oauth_client_id = oauth_record.client_id
                # Current access-token generation is authenticated by OAuth on
                # every request. Stable family identity intentionally survives
                # valid rotation/reconnect, but separate grants/client/audience
                # and ingress scopes cannot inherit another Agent.
                identity = ["oauth-family", oauth_record.client_id, oauth_record.family_id,
                            oauth_record.audience, oauth_record.scope,
                            self._classify_request_scope(scope, headers)]
                oauth_family_mat = "oauth-family:" + sha256(json.dumps(identity, ensure_ascii=True).encode()).hexdigest()
                if self.full_access is None:
                    coord_owner = oauth_family_mat
                    def coord_verify():
                        current = self.oauth.authenticate_bearer(presented)
                        if (current is None or current.token_hash != oauth_record.token_hash
                                or current.family_id != oauth_record.family_id or current.client_id != oauth_record.client_id):
                            raise ActionRejected("OAuth coordination authorization was revoked or expired.")
                client = (self.oauth.full_access_principal(oauth_record, instance=self.full_access.instance,
                            request_scope=self._classify_request_scope(scope, headers), remote_epoch=remote_epoch)
                          if self.full_access is not None else None)
            elif (
                self._classify_request_scope(scope, headers) == "public_tunnel"
                and presented.startswith(b"Bearer gcu-oa.")
            ):
                self._recent_public_oauth_401_at = time.time()
        if self.full_access is not None and self._classify_request_scope(scope, headers) == "public_tunnel":
            allowed, reason = self._remote_epoch_current(remote_epoch)
            if not allowed:
                await JSONResponse({"error": reason}, status_code=403)(scope, receive, send)
                return
        google_client = is_google_client(headers)
        response, rejection = self._gate(scope["path"], headers, bearer_valid)
        if response is None and scope["path"] != "/mcp" and scope["path"] in self.mcp_paths:
            scope = {**scope, "path": "/mcp"}
        if response is None and bearer_valid:
            _ing_scope = "remote" if self._classify_request_scope(scope, headers) == "public_tunnel" else "local"
            if oauth_family_mat is not None:
                _cred_mat = f"oauth:{oauth_family_mat}"
            elif client is not None:
                _cred_mat = f"client:{client.label}:{client.generation}:{sha256(presented).hexdigest()}"
            elif coord_owner is not None:
                _cred_mat = f"oauth:{coord_owner}"
            elif presented:
                _cred_mat = f"bearer:{sha256(presented).hexdigest()}"
            else:
                _cred_mat = ""
            if _cred_mat:
                scope = {**scope, "state": {**scope.get("state", {}),
                                            _INTEROP_CRED_KEY: _cred_mat,
                                            _INTEROP_INGRESS_KEY: _ing_scope}}
        if response is None and oauth_client_id is not None:
            scope = {**scope, "state": {**scope.get("state", {}), _OAUTH_CLIENT_ID_KEY: oauth_client_id,
                                        _COORD_OWNER_KEY: coord_owner, _COORD_VERIFY_KEY: coord_verify}}
        if response is None and client is None:
            sessions = headers.getlist("mcp-session-id")
            if len(sessions) > 1 or (sessions and ((coord_owner is not None and self.coordination_sessions.get(sessions[0]) != coord_owner)
                                                   or (coord_owner is None and sessions[0] in self.coordination_sessions))):
                response, rejection = Response(status_code=404), "client_session_unavailable"
            elif coord_owner is not None:
                send = self._coordination_session_sender(send, coord_owner, scope["method"], sessions[0] if sessions else None)
        if response is None and client is not None:
            sessions = headers.getlist("mcp-session-id")
            session_key_obj: Any = client
            if self.full_access is not None and oauth_client_id is not None and oauth_record is not None:
                if await self._is_active_remote_principal_cached(oauth_client_id):
                    # 1.B: Active restricted remote/web members keep a stable MCP session across
                    # hourly access-token rotations while staying strictly bound to family, issuer,
                    # audience, access_mode, request_scope, instance, and remote_epoch.
                    req_scope_now = self._classify_request_scope(scope, headers)
                    stable_key = sha256(
                        json.dumps(
                            [
                                "oauth-family-session",
                                oauth_record.client_id,
                                oauth_record.family_id,
                                oauth_record.issuer,
                                oauth_record.audience,
                                oauth_record.access_mode,
                                req_scope_now,
                                self.full_access.instance,
                            ],
                            ensure_ascii=True,
                        ).encode()
                    ).hexdigest()
                    session_key_obj = ("remote_oauth_anchor", stable_key, client.remote_epoch)
            if sessions and (len(sessions) != 1
                             or (self.full_access is not None and not re.fullmatch(r"[a-f0-9]{32}", sessions[0]))
                             or self.client_sessions.get(sessions[0]) != session_key_obj):
                response, rejection = Response(status_code=404), "client_session_unavailable"
            else:
                extra_state = {_CLIENT_STATE_KEY: client}
                if remote_epoch is not None:
                    # Bound to this exact request, not a reused SDK session task.
                    def verify_remote(*, after=False):
                        try:
                            allowed, reason = self._remote_epoch_current(remote_epoch)
                        except TokenStorageError:
                            allowed, reason = False, "token_storage_unavailable"
                        if not allowed:
                            detail = (" An operation may already have taken effect; verify before retrying." if after else "")
                            raise ToolError(reason + detail)
                    extra_state[_REMOTE_EPOCH_VERIFY_KEY] = verify_remote
                scope = {**scope, "state": {**scope.get("state", {}), **extra_state}}
                send = self._client_session_sender(send, session_key_obj, scope["method"], sessions[0] if sessions else None)
        app = response if response is not None else self.google_app if google_client else self.app
        connector_status = self.connector_status if google_client and bearer_valid else None
        guard: tuple[asyncio.Lock, tuple[str, str]] | None = None
        if response is None and matched_token_scope is not None and self.full_access_tokens is not None:
            peer_raw = scope.get("client")
            peer_str = str(peer_raw[0]) if peer_raw else "unknown"
            host_vals = headers.getlist("host")
            source_label = host_vals[0] if (matched_token_scope == "public_tunnel" and host_vals) else peer_str
            tool_label = scope["method"]
            if scope["method"] == "POST":
                body_bytes, receive = await self._buffer_request_body(receive)
                tool_label = self._extract_rpc_tool_name(body_bytes)
            if matched_token_scope == "public_tunnel":
                allowed, reason = self._remote_epoch_current(remote_epoch)
                if not allowed:
                    await JSONResponse({"error": reason}, status_code=403)(scope, receive, send)
                    return
            if not self._scoped_client_current(client, scope):
                await JSONResponse({"error": "scoped_credential_revoked"}, status_code=401)(scope, receive, send)
                return
            self.full_access_tokens.record_usage(matched_token_scope, source=source_label, tool=tool_label)
        if response is None and scope["method"] == "POST" and scope["path"] == "/mcp":
            busy, scope, receive, guard = await self._serialize_duplicate_id(scope, headers, receive)
            if busy is not None:
                if self.full_access_tokens is not None and self._classify_request_scope(scope, headers) == "public_tunnel":
                    allowed, reason = (self._remote_epoch_current(remote_epoch) if self.full_access is not None else self.full_access_tokens.is_remote_allowed())
                    if not allowed:
                        await JSONResponse({"error": reason}, status_code=403)(scope, receive, send)
                        return
                if matched_token_scope is not None and not self._scoped_client_current(client, scope):
                    await JSONResponse({"error": "scoped_credential_revoked"}, status_code=401)(scope, receive, send)
                    return
                await busy(scope, receive, send)
                return
        try:
            if self.trace is not None:
                await self.trace.request(
                    partial(self._dispatch, app, client, rejection, connector_status),
                    scope, receive, send, pool="google" if google_client else "ordinary",
                    authorized=bearer_valid, rejection=rejection,
                )
                return
            await self._dispatch(app, client, rejection, connector_status, scope, receive, send)
        finally:
            if guard is not None:
                lock, key = guard
                lock.release()
                if not lock.locked() and not getattr(lock, "_waiters", None):
                    self._id_locks.pop(key, None)

    async def _buffer_request_body(self, receive):
        return await buffer_request_body(receive, limit=self.max_request_body_size)

    @staticmethod
    def _duplicate_id_key(headers: Headers, body: bytes) -> tuple[tuple[str, str], Any] | None:
        sessions = headers.getlist("mcp-session-id")
        if len(sessions) != 1 or not sessions[0]:
            return None
        try:
            payload = json.loads(body)
        except (UnicodeError, ValueError, RecursionError):
            return None
        if not isinstance(payload, dict):
            return None
        request_id = payload.get("id")
        if isinstance(request_id, bool) or not isinstance(request_id, (int, str)):
            return None
        return (sessions[0], str(request_id)), request_id

    async def _serialize_duplicate_id(self, scope, headers: Headers, receive):
        """Serialise POSTs that reuse one JSON-RPC id inside one MCP session.

        The downstream transport keys its per-request response stream by the
        JSON-RPC id, so a second request with the same id still in flight closes
        the first stream -- every sibling then ends as a 500 "session terminated".
        Fan-out clients and proxies do send parallel tool calls under one id, so
        wait for the twin instead of letting the streams collide; a twin that
        never clears is answered with a structured [operation_busy] error.
        """
        body, receive = await self._buffer_request_body(receive)
        parsed = self._duplicate_id_key(headers, body)
        if parsed is None:
            return None, scope, receive, None
        key, request_id = parsed
        lock = self._id_locks.get(key)
        if lock is None:
            lock = self._id_locks[key] = asyncio.Lock()
        if lock.locked():
            try:
                await asyncio.wait_for(lock.acquire(), MCP_DUPLICATE_ID_WAIT_SECONDS)
            except asyncio.TimeoutError:
                return (
                    JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": request_id,
                            "error": {
                                "code": -32001,
                                "message": "[operation_busy] Another request with this JSON-RPC id is still "
                                           "running in this session.",
                            },
                        },
                        status_code=200,
                    ),
                    scope, receive, None,
                )
        else:
            await lock.acquire()
        return None, scope, receive, (lock, key)

    def _remote_epoch_current(self, epoch: str | None) -> tuple[bool, str]:
        if self.full_access_tokens is None:
            return False, "remote_access_disabled"
        return self.full_access_tokens.validate_remote_epoch(epoch)

    def _scoped_client_current(self, client, scope) -> bool:
        if client is None or self.full_access is None or self.full_access_tokens is None:
            return False
        request_scope = self._classify_request_scope(scope, Headers(scope=scope))
        try:
            return (client.label == f"full-access-{request_scope}" and
                    self.full_access_tokens.validate_principal(client, instance=self.full_access.instance))
        except TokenStorageError:
            return False

    async def _dispatch(self, app, client, rejection, connector_status, scope, receive, send, *, request_id=None):
        # The request may have waited for its body, a duplicate-id lock or tracing.
        # Do not start a new public operation after the master switch has closed.
        # This does not forcibly cancel an operation already handed to the app.
        if rejection is None and self.full_access_tokens is not None and self._classify_request_scope(scope, Headers(scope=scope)) == "public_tunnel":
            allowed, reason = (self._remote_epoch_current(client.remote_epoch if client is not None else None) if self.full_access is not None else self.full_access_tokens.is_remote_allowed())
            if not allowed:
                await JSONResponse({"error": reason}, status_code=403)(scope, receive, send)
                return
        if rejection is None and client is not None:
            if client.label in {"full-access-local_http", "full-access-public_tunnel"}:
                if not self._scoped_client_current(client, scope):
                    await JSONResponse({"error": "scoped_credential_revoked"}, status_code=401)(scope, receive, send)
                    return
            elif client.label in {"full-access-oauth-local_http", "full-access-oauth-public_tunnel", "full-access-legacy-public_tunnel"}:
                request_scope = self._classify_request_scope(scope, Headers(scope=scope))
                if request_scope == "public_tunnel" and not self._remote_epoch_current(client.remote_epoch)[0]:
                    await JSONResponse({"error": "remote_access_disabled"}, status_code=403)(scope, receive, send)
                    return
                if client.label == "full-access-legacy-public_tunnel":
                    current = request_scope == "public_tunnel" and self.full_access is not None and client == self.full_access.public_principal(client.remote_epoch)
                else:
                    current = (client.label == f"full-access-oauth-{request_scope}" and self.full_access is not None and self.oauth is not None
                               and self.oauth.validate_full_access_principal(client, instance=self.full_access.instance))
                if request_scope == "public_tunnel" and not self._remote_epoch_current(client.remote_epoch)[0]:
                    await JSONResponse({"error": "remote_access_epoch_changed"}, status_code=403)(scope, receive, send)
                    return
                if not current:
                    await JSONResponse({"error": "full_access_credential_revoked"}, status_code=401)(scope, receive, send)
                    return
        if scope["method"] == "POST" and connector_status is not None:
            await self._report_connector_post(app, scope, receive, send, rejection, connector_status, request_id)
            return
        if rejection is None and client is None and scope["method"] == "DELETE":
            session = next((value for name, value in scope["headers"] if name.lower() == b"mcp-session-id"), None)
            if session is not None:
                async def send_and_close(message):
                    if message["type"] == "http.response.start" and message["status"] in {200, 204}:
                        self.close_desktop_transport(session.decode("ascii"))
                    await send(message)

                await app(scope, receive, send_and_close)
                return
        await app(scope, receive, send)

    def _named_client(self, presented: bytes) -> ClientScope | None:
        if len(presented) != 50 or not presented.startswith(b"Bearer "):
            return None
        matches = []
        for label in CLIENT_CREDENTIALS:
            value = self.client_credentials(label)
            if value is not None and secrets.compare_digest(presented, b"Bearer " + value.encode("ascii")):
                matches.append(ClientScope(label, client_generation(value)))
        return matches[0] if len(matches) == 1 else None

    def _coordination_session_sender(self, send, owner: str, method: str, current: str | None):
        async def wrapped(message):
            if message["type"] == "http.response.start" and message["status"] in {200, 204}:
                if method == "DELETE" and current:
                    self.coordination_sessions.pop(current, None)
                elif method == "POST" and current is None:
                    session = next((value.decode("ascii") for key, value in message.get("headers", ())
                                    if key.lower() == b"mcp-session-id"), None)
                    if session:
                        if len(self.coordination_sessions) >= 128:
                            self.coordination_sessions.pop(next(iter(self.coordination_sessions)))
                        self.coordination_sessions[session] = owner
            await send(message)
        return wrapped

    def invalidate_remote_principal_cache(self, client_id: str | None = None) -> None:
        with self._active_remote_cache_lock:
            if client_id is None:
                self._active_remote_cache.clear()
            else:
                self._active_remote_cache.pop(str(client_id).strip(), None)

    async def _is_active_remote_principal_cached(self, oauth_client_id: str) -> bool:
        if self.remote_principal_active_checker is None:
            return False
        cid = str(oauth_client_id or "").strip()
        if not cid:
            return False
        now_m = time.monotonic()
        with self._active_remote_cache_lock:
            cached = self._active_remote_cache.get(cid)
            if cached is not None and cached[1] > now_m:
                return bool(cached[0])
        try:
            active = bool(await asyncio.to_thread(self.remote_principal_active_checker, cid))
        except Exception:
            active = False
        with self._active_remote_cache_lock:
            self._active_remote_cache[cid] = (active, now_m + 5.0)
        return active

    def _client_session_sender(self, send, client_key: Any, method: str, current: str | None):
        async def wrapped(message):
            if message["type"] == "http.response.start" and message["status"] in {200, 204}:
                if method == "DELETE" and current:
                    self.client_sessions.pop(current, None)
                elif method == "POST" and current is None:
                    session = next((value.decode("ascii") for key, value in message.get("headers", ())
                                    if key.lower() == b"mcp-session-id"), None)
                    if session:
                        if len(self.client_sessions) >= 128:
                            self.client_sessions.pop(next(iter(self.client_sessions)))
                        self.client_sessions[session] = client_key
            await send(message)
        return wrapped

    def _gate(self, path: str, headers: Headers, bearer_valid: bool) -> tuple[Response | None, str | None]:
        if path not in self.mcp_paths:
            return Response(status_code=404), "path"
        if not bearer_valid:
            challenge = self.oauth.www_authenticate_header() if self.oauth is not None else "Bearer"
            return Response(
                status_code=401,
                headers={"WWW-Authenticate": challenge, "X-OCU-Service": "open-computeruse"},
            ), "bearer"
        hosts = headers.getlist("host")
        origins = headers.getlist("origin")
        if len(hosts) > 1 or len(origins) > 1:
            return Response(status_code=400), "duplicate_headers"
        if not hosts or self._normalize_host_header(hosts[0]) not in self.hosts:
            return Response(status_code=421), "host"
        if origins and origins[0].encode("latin-1") not in self.origins:
            return Response(status_code=403), "origin"
        return None, None

    @staticmethod
    def _report(callback, event: dict) -> None:
        if callback is None:
            return
        try:
            callback(event.copy())
        except OSError:
            logger.warning("Unable to write local connector diagnostics")

    async def _report_connector_post(self, app, scope, receive, send, rejection, connector_status, request_id):
        headers = dict(scope["headers"])
        protocol = headers.get(b"mcp-protocol-version")
        method = headers.get(b"mcp-method")
        send_request_id = request_id is None
        if request_id is None:
            request_id = secrets.token_hex(8)
        session_header_present = b"mcp-session-id" in headers
        event = {
            "request_id": request_id,
            "stage": "ingress",
            "reason": None,
            "path_matches": scope["path"] == "/mcp",
            "bearer_valid": True,
            "session_header_present": session_header_present,
            "protocol": protocol.decode("ascii") if protocol in TRACE_PROTOCOLS else None,
            "mcp_method": method.decode("ascii") if method in _TRACE_METHODS else None,
            "google_client": True,
            "http_status": None,
            "response_format": None,
            "response_bytes": 0,
            "complete": False,
            "disconnected": False,
            "duration_ms": None,
        }
        started = time.monotonic()
        self._report(connector_status, event)
        attempt = ExecutionReceipt() if rejection is None else None
        if attempt is not None:
            scope = {**scope, "state": {**scope.get("state", {}), _TRACE_STATE_KEY: attempt}}
        final_reported = False

        def report_final():
            nonlocal final_reported
            if final_reported:
                return
            final_reported = True
            status = event["http_status"]
            if rejection is not None:
                stage, reason = "rejected", rejection
            elif event["disconnected"] and not event["complete"]:
                stage, reason = "disconnected", "client_disconnect"
            elif not event["complete"] or status is None:
                stage, reason = "failed", "response_incomplete"
            elif status == 404 and session_header_present:
                stage, reason = "rejected", "mcp_session_unavailable"
            elif status >= 500:
                stage, reason = "failed", "mcp_error"
            elif status >= 400:
                stage, reason = "rejected", "mcp_rejected"
            else:
                stage, reason = "mcp_response", None
            event.update(stage=stage, reason=reason)
            if attempt is not None and attempt.outcome is not None:
                event.update(mcp_method="tools/call", tool_name=attempt.name, tool_outcome=attempt.outcome)
            event["duration_ms"] = round((time.monotonic() - started) * 1000)
            self._report(connector_status, event)

        async def traced_send(message):
            if message["type"] == "http.response.start" and send_request_id:
                message = {
                    **message,
                    "headers": [*message.get("headers", ()), (b"x-gemini-mcp-request-id", request_id.encode("ascii"))],
                }
            await send(message)
            if message["type"] == "http.response.start":
                event["http_status"] = message["status"]
                for name, value in message.get("headers", ()):
                    if name.lower() == b"content-type":
                        media_type = value.partition(b";")[0]
                        if media_type in {b"application/json", b"text/event-stream"}:
                            event["response_format"] = media_type.decode("ascii")
            elif message["type"] == "http.response.body":
                event["response_bytes"] += len(message.get("body", b""))
                event["complete"] = not message.get("more_body", False)
                if event["complete"]:
                    report_final()

        async def traced_receive():
            message = await receive()
            if message["type"] == "http.disconnect" and not event["complete"]:
                event["disconnected"] = True
            return message

        try:
            await app(scope, traced_receive, traced_send)
        finally:
            report_final()



def image_result(data: bytes, metadata: dict, image_format: ScreenshotFormat = "png") -> list:
    return [TextContent(type="text", text=json.dumps(metadata, ensure_ascii=False)), Image(data=data, format=image_format)]


def playbook_result(payload: dict[str, Any]) -> CallToolResult:
    """Return a playbook payload as JSON text while routing any capture into image blocks."""
    image_blocks: list[ImageContent] = []
    for holder in (payload.get("final_observation"), payload.get("heal_context")):
        if not isinstance(holder, dict):
            continue
        holder.pop("elements", None)
        data = holder.pop("image_base64", None)
        image_format = holder.pop("image_format", None) or "webp"
        if isinstance(data, str) and data:
            image_blocks.append(ImageContent(type="image", data=data, mime_type=f"image/{image_format}"))
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False)), *image_blocks],
        structured_content=payload,
    )



def _emergency_key_fields(state: LocalState, controls: Controls, full_access: FullAccess | None) -> dict[str, Any]:
    """Return active registered stop hotkey and optional pending configured key."""
    from .oauth import default_user_data_dir
    from .stop_hotkey_config import load_stop_hotkey_config

    default_label = FULL_ACCESS_STOP_HOTKEY_LABEL if full_access is not None else STOP_HOTKEY_LABEL
    cfg = load_stop_hotkey_config(default_user_data_dir()) or load_stop_hotkey_config(state.folder) or {}
    cfg_label = str(cfg.get("label") or "").strip() or default_label
    active = getattr(controls, "active_stop_hotkey_label", None)
    active_label = str(active).strip() if active else ""
    fields: dict[str, Any] = {
        "emergency_key": (active_label or cfg_label) if controls.hotkey_registered else None,
    }
    if active_label and cfg_label != active_label:
        fields["emergency_key_configured"] = cfg_label
    return fields


def _build_mcp_server(
    state: LocalState,
    controls: Controls,
    *,
    port: int | None = None,
    private_tab_bridge=None,
    is_stdio: bool = False,
):
    if private_tab_bridge is not None:
        from .__main__ import default_state_dir

        production = default_state_dir().resolve()
        folder = state.folder.resolve()
        if port == ENDPOINT.bind_port or folder == production or folder.is_relative_to(production):
            raise ValueError("The tab fixture requires a private listener and independent state.")
        controls.tab_bridge = private_tab_bridge
    full_access = controls.full_access
    if not is_stdio and full_access is not None and (not controls.hotkey_registered or port is None or not 1024 <= port <= 65535):
        raise ValueError("Full access requires an active emergency hotkey and a valid MCP port.")
    profile = ToolProfile.load(state)
    if profile.name == REAL_TAB_PROFILE:
        from .tab_bridge import RealTabBridge

        if private_tab_bridge is None:
            # Full-access instance folders rotate. Native Messaging needs a stable registration.
            root = state.folder.parent if full_access is not None else state.folder
            from .plugin_control import control_path
            controls.tab_bridge = RealTabBridge(state.config.get("real_tab_allowed_origins"), root / "tab-native",
                                                control_path=control_path(), full=full_access is not None)
    phase_one_excluded = {"launch_app", "navigate_browser", "browser_run", "browser_isolated_download",
                          "batch_actions", "paste_text", "workspace_read", "workspace_write"}

    def enabled(name: str, *, folded: bool = False) -> bool:
        # Lean folds catalog entries rather than granting all registered handlers.
        # The full-access-only handlers are outside the catalog.
        if name in {"begin_desktop_session", "shell_run", "filesystem"}:
            return full_access is not None
        entry = profile.catalog.get(name)
        if entry is None:
            return False
        if not profile.enabled(name):
            if not folded or profile.name != "gemini_v1_lean":
                return False
            if name in {"browser_run", "paste_text", "workspace_read", "workspace_write"}:
                if name not in profile.optional:
                    return False
            elif entry["group"] not in profile.groups and name not in {
                "get_audit_log", "emergency_stop", "agent_register", "hub_lock", "hub_mail",
                "hub_task", "hub_dispatch", "gemini_subagent",
                "agent_list", "agent_send", "agent_reply",
            }:
                return False
        if folded:
            if name in {"read_clipboard", "write_clipboard", "paste_text"} and state.config.get("enable_clipboard_tools") is not True:
                return False
            if entry["group"] == "browser_real_tab" and controls.tab_bridge is None:
                return False
        if entry["group"] == "browser_isolated" and controls.browser is None and (folded or (full_access is not None and profile.name != "gemini_v1_lean")):
            return False
        if full_access is not None and (folded or (full_access is not None and profile.name != "gemini_v1_lean")):
            if entry["group"] == "system_power":
                return name in {"get_audit_log", "emergency_stop"}
            # Preserve the directly exposed lean batch tool, but do not enable
            # the hidden Phase 1 exclusions as extended calls.
            if name in phase_one_excluded and not profile.enabled(name):
                return False
            if profile.name != "gemini_v1_lean" and name in phase_one_excluded:
                return False
        return True

    desktop_guidance = (
        " Prefer background UIA calls (background=True, background_invoke/background_set_value/background_toggle/"
        "background_expand_collapse/background_scroll, click_element on background leases, and browser_batch) over "
        "stealing foreground focus or moving the mouse. Only use click/click_text/click_icon with coordinates when "
        "background UIA is unavailable or visual targets require pointer input."
        " Use batch_actions to combine approved steps in the same leased window."
    )
    if profile.name != "gemini_v1_compact":
        desktop_guidance += (
            " To open HTTPS pages in Chrome, use navigate_browser."
            " For background UIA, select with background=true and use the registered background tools."
        )
    instructions = (
        "Start a bounded task with begin_desktop_session, then select a window using its desktop_session. "
        "Ordinary unelevated desktop windows and configured isolated browser tools are available in this phase. "
        "Shell runs with the local OS identity, not in an OS sandbox; data_roots applies to filesystem, not shell. Each command requires explicit local risk consent by default; only a matching, unexpired L3 Shell preauthorization explicitly saved in the Windows console avoids a repeat prompt. "
        "Pass each window's own lease and end the task when finished."
    ) if full_access is not None else (
        "Obtain local approval for the first task and desktop window. In full mode, that approval covers all supported"
        " windows and configured MCP actions for the task. Delete and recycle-bin actions still require local approval."
        " List allowed windows, select a window, then retain its lease"
        " and desktop_session token for the shared MCP task scope. The first approved action also authorizes configured"
        " app, isolated-browser and workspace capabilities. Pass desktop_session to continue the scope across tools,"
        " especially for stateless MCP clients. Focus a leased window before observing or acting."
        f"{desktop_guidance}"
        " Call end_desktop_session at the end of the task. Task grants have a bounded lifetime."
    )
    approval_settings = controls.desktop.approval_settings
    if approval_settings.scope_only:
        task_guidance = (
            "Start a bounded task with begin_desktop_session. " if full_access is not None else
            "Select a window or start another permitted tool to obtain a task token. "
        )
        instructions = (
            "This service uses the permission scopes selected at startup. "
            "Select any additional scopes in the local opencomputeruse console and restart the service. "
            f"{task_guidance}Use the task token and the window's own lease for subsequent tools. "
            f"{desktop_guidance} Call end_desktop_session when finished."
        )
    pending = PendingApprovals()

    async def local_approval(ctx, call_next):
        if ctx.method != "tools/call":
            return await call_next(ctx)
        headers = getattr(ctx.request, "headers", {}) or {}
        owner = (_CLIENT_SCOPE.get(), _OAUTH_CLIENT_ID.get(), headers.get("mcp-session-id"))
        params = ctx.params or {}
        arguments = params.get("arguments") or {}
        if params.get("name") == "get_status" and isinstance(arguments, dict) and "approval_id" in arguments:
            return pending.poll(arguments["approval_id"], owner)
        if controls.desktop.scopes.enabled is True:
            return await pending.run(ctx, call_next, owner)
        return await call_next(ctx)

    instructions += (" If a tool returns pending, wait for local approval by polling get_status with approval_id."
                     " The original call continues. Never submit the operation twice.")
    mcp = MCPServer(
        name=SERVER_NAME,
        title=SERVER_NAME,
        version=VERSION,
        middleware=[_bind_authenticated_client, _record_connector_tool, google_compatibility, local_approval],
        instructions=instructions,
    )
    readonly = ToolAnnotations(readOnlyHint=True)

    _all_handlers: dict[str, tuple[Any, bool]] = {}

    def register(**settings):
        def bind(function):
            entry = profile.entry(function.__name__)
            sig = inspect.signature(function)
            takes_ctx = "ctx" in sig.parameters
            _all_handlers[function.__name__] = (function, takes_ctx)
            if enabled(function.__name__):
                description = entry["description"]
                if function.__name__ == "call_extended_tool":
                    candidates = sorted(name for name in _all_handlers if name != "call_extended_tool"
                                        and enabled(name, folded=True))
                    description += " Available tools: " + ", ".join(candidates)
                mcp.tool(description=description, **settings)(function)
            return function
        return bind

    def register_tab(**settings):
        return register(**settings) if profile.name == REAL_TAB_PROFILE else lambda fn: fn

    def transport_for(ctx: Context) -> DesktopTransport:
        if is_stdio:
            return "stdio"
        if full_access is not None or state.config.get("require_distinct_client_credentials") is True:
            client = _CLIENT_SCOPE.get()
            if client is None:
                raise ToolError("A separately authenticated MCP client is required.")
            return client
        # The SDK validates stateful Streamable HTTP session IDs before dispatching tools.
        # Google's proxy can reconnect between calls. Its explicit task and window
        # capabilities use a scope separate from both ordinary transport modes.
        transport: DesktopTransport = None
        if ctx.protocol_version not in MODERN_PROTOCOL_VERSIONS:
            headers = ctx.headers or {}
            mcp_session = headers.get("mcp-session-id")
            if not mcp_session:
                raise ToolError("Desktop control requires a valid MCP transport session.")
            transport = CapabilityScope.GOOGLE if is_google_client(headers) else mcp_session
        return transport

    async def execute(name, risk, function, *args, transport=None, session_key: str | None = None, agent_id: str | None = None):
        try:
            return await controls.run(
                name, risk, function, *args, transport=transport,
                connector_tool=_CONNECTOR_TOOL.get(),
                background=profile.catalog.get(name, {}).get("group") == "background_uia",
                session_key=session_key, agent_id=agent_id,
            )
        except ExecutionError as error:
            raise ToolError(str(error)) from None

    def guarded_remote_mutation(function):
        @wraps(function)
        async def guarded(*args, **kwargs):
            principal = _CLIENT_SCOPE.get()
            if not isinstance(principal, ClientScope) or principal.remote_epoch is None:
                return await function(*args, **kwargs)
            controls.verify_client(principal)
            token = commit_capability.set((
                lambda: controls.remote_epoch_commit_guard(principal),
                lambda: controls.verify_client(principal),
            ))
            try:
                return await function(*args, **kwargs)
            finally:
                commit_capability.reset(token)
        return guarded

    instance_stdio = instance_identity.stdio_binding(os.environ) if is_stdio else None
    ag_stdio = (
        (instance_stdio.profile, instance_stdio.key)
        if instance_stdio and instance_stdio.kind == "antigravity"
        else None
    )
    stdio_agent_identity = instance_stdio.key if instance_stdio else "stdio:" + secrets.token_hex(16)

    def session_key_for(ctx: Context) -> str:
        if is_stdio:
            return stdio_agent_identity
        headers = ctx.headers or {}
        client = _CLIENT_SCOPE.get()
        owner = _COORD_OWNER.get()
        session = (headers.get("mcp-session-id") or "").strip()
        if isinstance(client, ClientScope):
            # Authentication wins over every caller-supplied bridge alias.
            skey = f"client:{client.label}:{client.generation}"
            if client.remote_epoch is not None:
                skey += ":" + sha256(client.remote_epoch.encode("ascii")).hexdigest()
        elif owner:
            skey = owner
        elif session and ctx.protocol_version not in MODERN_PROTOCOL_VERSIONS:
            # Legacy shared bearer is a capability, not a named user. Only
            # the SDK-validated transport session may own coordination state.
            skey = "mcp:" + sha256(session.encode()).hexdigest()
        else:
            return "anonymous:" + secrets.token_hex(16)
        if session:
            controls.bind_session_alias(session, skey)
        return skey

    def coordination_key_for(ctx: Context) -> str:
        principal = _CLIENT_SCOPE.get()
        if isinstance(principal, ClientScope) and principal.remote_epoch is not None:
            controls.verify_client(principal)
        key = session_key_for(ctx)
        verifier = _COORD_VERIFY.get()
        if verifier is not None:
            try:
                verifier()
            except ActionRejected as exc:
                raise ToolError("Coordination authorization was revoked or expired.") from exc
        if key.startswith("anonymous:"):
            raise ToolError("Coordination requires an authenticated client or a validated stateful transport session.")
        return key

    def coordination_verifier(ctx):
        principal = _CLIENT_SCOPE.get()
        verifier = _COORD_VERIFY.get()
        def verify():
            if verifier is not None:
                verifier()
            if isinstance(principal, ClientScope):
                controls.verify_client(principal)
        return verify

    def coordination_public_summary(ctx: Context, summary: dict[str, Any]) -> dict[str, Any]:
        # The local admin keeps its full view. MCP clients only see their own
        # detailed activity, a discoverable Agent directory and aggregate counts.
        try:
            viewer = controls.hub.resolve_agent_id(coordination_key_for(ctx))
        except (ValueError, ToolError):
            viewer = None
        agents = []
        if viewer is not None:
            for info in summary.get("online_agents", []):
                if info["agent_id"] == viewer:
                    agents.append(info)
                else:
                    agents.append({**info, "workspace": None, "current_task_id": None,
                                   "current_task_title": None, "current_task_progress": 0,
                                   "held_locks": []})
        return {**summary, "online_agents": agents,
                "active_locks": [lock for lock in summary.get("active_locks", [])
                                 if viewer is not None and lock["holder_agent_id"] == viewer]}

    async def desktop_call(ctx: Context, name: str, risk: str, function, *args):
        transport = transport_for(ctx)
        skey = session_key_for(ctx)
        return await execute(name, risk, function, *args, transport=transport, session_key=skey)

    async def desktop_action(ctx: Context, name: str, risk: str, function, lease: str, *args, return_delta=False,
                             post_observation: PostObservationInput | None = None, default_receipt=False):
        if default_receipt or post_observation is not None:
            receipt = _resolve_post_observation(post_observation)
            options = receipt.options()
            if return_delta:
                def send(window_lease, *values):
                    return controls.desktop.with_delta(window_lease, function, *values)
            else:
                send = function
            return await desktop_call(ctx, name, risk, controls.desktop.with_receipt, lease, send, args, *options)
        if return_delta:
            return await desktop_call(ctx, name, risk, controls.desktop.with_delta, lease, function, *args)
        return await desktop_call(ctx, name, risk, function, lease, *args)

    @register(annotations=readonly)
    async def get_status(ctx: Context, approval_id: str | None = None) -> dict[str, Any]:
        if approval_id is not None:
            raise ToolError("Use get_status directly to collect an approval result.")
        activity = controls.activity()
        interactive = controls.observer.is_interactive()
        available = interactive and activity not in {"emergency", "paused", "pausing"}

        def capability(scope: str, reason: str | None = None) -> dict:
            return {"enabled": reason is None, "scope": scope, "reason": reason}

        def approval_reason(scope: str, reason: str | None) -> str | None:
            if approval_settings.scope_only and scope not in approval_settings.scopes:
                return reason or "scope_not_granted"
            return reason

        unavailable = ("emergency_stop" if activity == "emergency" else
                       "control_paused" if activity in {"paused", "pausing"} else
                       "desktop_unavailable" if not interactive else None)
        if full_access is not None:
            active_reason = unavailable if activity in {"emergency", "paused", "pausing"} else None
            file_reason = active_reason or (None if controls.full_files.roots else "data_roots_not_configured")
            reserved = {
                "shell": {**capability("non_isolated_os_identity", approval_reason("shell", active_reason)),
                          "isolated": False, "data_roots_enforced": False, "requires_explicit_risk_consent": True},
                "filesystem": capability("data_roots", approval_reason("filesystem", file_reason)),
            }
        else:
            diagnostics = enabled("run_powershell") and state.config.get("enable_powershell_diagnostics") is True
            files = enabled("read_workspace_file") or enabled("workspace_read")
            reserved = {
                "shell": capability("fixed_diagnostics", approval_reason(
                    "shell", unavailable if diagnostics else "diagnostics_disabled",
                )),
                "filesystem": capability("workspace", approval_reason(
                    "filesystem", unavailable if files else "tool_profile_restricted",
                )),
            }
        update_info = controls.update_status()
        wgc_ok, wgc_err = await asyncio.to_thread(wgc_status)
        coordination_summary = await asyncio.to_thread(controls.hub.summary)
        return {
            "version": VERSION, "tool_profile": profile.name, "tool_description_template": profile.template,
            "latest_version": update_info["latest_version"],
            "update_available": update_info["update_available"],
            "release_url": update_info["release_url"],
            "policy_mode": controls.desktop.local_policy().mode,
            "approval_mode": approval_settings.mode,
            **({"approval_scopes": sorted(approval_settings.scopes)}
               if approval_settings.scope_only else {}),
            "mode": "local", "stopped": activity == "emergency",
            "paused": activity in {"paused", "pausing"}, "control_activity": activity,
            "background_window_control": True,
            "background_capture_available": wgc_ok,
            **({"background_capture_error": wgc_err} if wgc_err else {}),
            "interactive_desktop": interactive,
            "browser_configured": bool(controls.browser and controls.browser.verified),
            "browser_enabled": controls.browser is not None,
            "browser_headless": controls.browser.headless if controls.browser else None,
            "browser_channel": (controls.browser.channel or "bundled") if controls.browser else None,
            **_emergency_key_fields(state, controls, full_access),
            "coordination": coordination_public_summary(ctx, coordination_summary),
            "tunnel_extension": controls.tunnel_extension_status(),
            "effective_capabilities": {
                "desktop": capability("ordinary_user_windows" if full_access is not None else "window_scoped",
                                      approval_reason("window_grants", None if available else unavailable)),
                **reserved,
                "browser": capability("isolated_https", approval_reason("browser", unavailable if (
                    controls.browser is not None and (enabled("browser_isolated_start") or enabled("browser_run"))
                ) else "isolated_browser_unavailable")),
            },
        }

    if full_access is not None:
        async def begin_desktop_session(ctx: Context) -> dict[str, Any]:
            return await desktop_call(ctx, "begin_desktop_session", "L2", controls.desktop.begin_session)

        _all_handlers["begin_desktop_session"] = (begin_desktop_session, True)
        if profile.name != "gemini_v1_lean":
            mcp.tool(description="Begin a bounded task for this locally confirmed full-access instance.")(
                begin_desktop_session
            )

        @mcp.tool(description="Prefer for CLI/script tasks instead of GUI clicks. Run a bounded PowerShell, CMD, or zsh command (maximum 1024 characters) under the local operator token, not in an OS sandbox. Explicit local approval of the complete command is required by default; only an explicitly saved, matching, unexpired Windows console L3 Shell preauthorization avoids a repeat prompt.")
        async def shell_run(
            ctx: Context, desktop_session: Token, engine: Literal["powershell", "cmd", "zsh"],
            command: Annotated[str, Field(min_length=1, max_length=1024)],
            cwd: Annotated[str, Field(max_length=768)] | None = None,
            timeout_s: Annotated[int, Field(ge=1, le=180)] | None = None,
        ) -> dict[str, Any]:
            return await desktop_call(ctx, "shell_run", "L3", controls.shell_run, desktop_session, engine, command,
                                      cwd, timeout_s)

        _all_handlers["shell_run"] = (shell_run, True)

        @mcp.tool(description="Prefer for multi-file reads/writes instead of GUI file explorers. List, read, write, create a directory, move, or confirm deletion inside data roots.")
        async def filesystem(
            ctx: Context, desktop_session: Token, operation: Literal["list", "read", "write", "mkdir", "move", "delete"],
            path: Annotated[str, Field(min_length=1, max_length=768)],
            destination: Annotated[str, Field(max_length=768)] | None = None,
            text: Annotated[str, Field(max_length=TEXT_BYTES)] | None = None,
        ) -> dict[str, Any]:
            risk = "L0" if operation in {"list", "read"} else "L3" if operation == "delete" else "L2"
            return await desktop_call(ctx, "filesystem", risk, controls.filesystem, desktop_session, operation,
                                      path, destination, text)

        _all_handlers["filesystem"] = (filesystem, True)

    @register()
    async def select_foreground(
        ctx: Context, desktop_session: Token | None = None, background: bool = False,
        lease_mode: Literal["exclusive", "shared_read"] = "exclusive",
    ) -> dict[str, Any]:
        return await desktop_call(
            ctx, "select_foreground", "L2", controls.desktop.select, desktop_session, background, lease_mode,
        )

    @register(annotations=readonly)
    async def list_windows(ctx: Context, desktop_session: Token | None = None) -> dict[str, Any]:
        return await desktop_call(ctx, "list_windows", "L0", controls.desktop.list_windows, desktop_session)

    @register()
    async def select_window(
        ctx: Context, window: Token, desktop_session: Token | None = None,
        focus: bool | None = None, background: bool = False,
        lease_mode: Literal["exclusive", "shared_read"] = "exclusive",
    ) -> dict[str, Any]:
        return await desktop_call(
            ctx, "select_window", "L2", controls.desktop.select_window, window, desktop_session, focus, background, lease_mode,
        )

    @register(structured_output=False)
    async def select_and_observe(
        ctx: Context,
        desktop_session: Token | None = None,
        target: Literal["foreground", "match"] = "foreground",
        window_hint: ShortText | None = None,
        background: bool = True,
        annotate: bool = True,
        include_ocr: bool = False,
        max_edge: ScreenshotEdge = 960,
        need_vision: bool = False,
        full_tree: bool = False,
    ) -> list:
        clamped_edge = min(960, max(256, int(max_edge)))

        def run_combo():
            selected = controls.desktop.select_and_observe(
                desktop_session=desktop_session,
                target=target,
                window_hint=window_hint,
                background=background,
                lease_mode="exclusive",
            )
            lease = selected["lease"]
            win_summary = {"title": selected["title"], "process": selected["process"]}
            base_meta = {
                "lease": lease,
                "desktop_session": selected["desktop_session"],
                "authorization": selected["authorization"],
                "background": selected["background"],
                "foreground": selected["foreground"],
                "window": win_summary,
            }

            probe_acc = None
            if not need_vision:
                try:
                    _, uia_meta = controls.desktop.observe_window(
                        lease,
                        include_screenshot=False,
                        include_text=True,
                        allow_background=background,
                        max_depth=6,
                        include_offscreen=False,
                        max_nodes=48,
                    )
                    probe_acc = uia_meta.get("accessibility") or {}
                    effective_count = count_effective_controls(probe_acc.get("elements") or ())
                    if effective_count > 2:
                        encoded = controls.desktop.uia_delta_cache.encode(
                            lease, probe_acc, window_meta=win_summary, full_tree=full_tree,
                        )
                        fast_payload = {
                            **base_meta,
                            "window": {**win_summary, **(probe_acc.get("window") or {})},
                            "uia_dsl": encoded["dsl"],
                            "uia_mode": encoded["mode"],
                            "unchanged": encoded["unchanged"],
                            "node_count": encoded["node_count"],
                            "effective_controls": effective_count,
                            "vision_fallback": False,
                        }
                        if include_ocr:
                            try:
                                img_bytes, img_meta = controls.desktop.screenshot(lease, allow_background=background)
                                fast_payload["ocr"] = controls.desktop.ocr_capture(lease, img_bytes, img_meta, None)
                            except Exception as ocr_err:
                                fast_payload["ocr"] = {"status": "unavailable", "message": str(ocr_err)[:160]}
                        return None, fast_payload
                    fallback_reason = f"weak_uia_nodes={effective_count}"
                except WindowsObservationError as uia_err:
                    if uia_err.code not in {"uia_timeout", "uia_unavailable"}:
                        raise
                    fallback_reason = f"uia_error={uia_err.code}"
            else:
                fallback_reason = "explicit_need_vision"

            # Reuse the probe tree so the fallback frame needs no second UIA walk and exactly one
            # delta encode happens per call; otherwise a fresh run diffs against its own snapshot.
            image, metadata = controls.desktop.observe_window(
                lease,
                include_screenshot=True,
                include_text=probe_acc is None,
                allow_background=background,
                max_depth=6,
                include_offscreen=False,
                max_nodes=48,
            )
            if probe_acc is not None:
                metadata["accessibility"] = probe_acc
            acc = metadata.get("accessibility") or {}
            controls.desktop.uia_snapshot(lease, metadata, None)
            effective_count = count_effective_controls(acc.get("elements") or ())
            encoded = controls.desktop.uia_delta_cache.encode(
                lease, acc, window_meta=win_summary, full_tree=full_tree,
            )
            merged_meta = {
                **metadata,
                **base_meta,
                "window": {**win_summary, **(acc.get("window") or {})},
                "uia_dsl": encoded["dsl"],
                "uia_mode": encoded["mode"],
                "unchanged": encoded["unchanged"],
                "node_count": encoded["node_count"],
                "effective_controls": effective_count,
                "vision_fallback": True,
                "vision_fallback_reason": fallback_reason,
            }
            if image is None:
                merged_meta.pop("accessibility", None)
                return None, merged_meta
            marks = uia_marks(merged_meta) if annotate else []
            if not full_tree:
                merged_meta.pop("accessibility", None)
            ocr = {}
            if include_ocr:
                ocr = controls.desktop.ocr_capture(lease, image, merged_meta, None)
                merged_meta["ocr"] = ocr
            elif annotate and not marks and hasattr(controls.observer, "ocr_image"):
                try:
                    ocr = controls.desktop.ocr_capture(lease, image, merged_meta, None)
                except Exception:
                    ocr = {}
            if annotate:
                source = "uia" if marks else "ocr"
                image, merged_meta["marks"] = annotate_capture(
                    image, merged_meta, marks or ocr_marks(merged_meta, ocr), source,
                )
            return prepare_desktop_screenshot(image, merged_meta, "webp", DEFAULT_IMAGE_QUALITY, clamped_edge)

        data, metadata = await desktop_call(ctx, "select_and_observe", "L2", run_combo)
        if data is None:
            return [TextContent(type="text", text=json.dumps(metadata, ensure_ascii=False))]
        return image_result(data, metadata, metadata["image_format"])

    @register()
    async def focus_window(ctx: Context, lease: Token, return_delta: bool = False) -> dict[str, Any]:
        return await desktop_action(ctx, "focus_window", "L1", controls.desktop.focus, lease, return_delta=return_delta)

    @register()
    async def end_desktop_session(ctx: Context, desktop_session: Token) -> dict[str, Any]:
        return await desktop_call(ctx, "end_desktop_session", "L0", controls.end_session, desktop_session)

    @register(annotations=readonly)
    async def get_screen_state(ctx: Context, lease: Token) -> dict[str, Any]:
        def screen_state():
            current = controls.desktop.current_readonly(lease)
            displays = (controls.observer.screen_state(include_dpi=True) if full_access is not None
                        else controls.observer.screen_state())
            if full_access is not None:
                current = controls.desktop.current_readonly(lease)
            return {**displays, "window": current}
        return await desktop_call(ctx, "get_screen_state", "L0", screen_state)

    @register(annotations=readonly, structured_output=False)
    async def observe_screen(
        ctx: Context, lease: Token, allow_background: bool = False, include_ocr: bool = False,
        ocr_region: OcrRegion | None = None, image_format: ScreenshotFormat | None = None,
        quality: ScreenshotQuality = DEFAULT_IMAGE_QUALITY, max_edge: ScreenshotEdge | None = None,
    ) -> list:
        if ocr_region is not None and not include_ocr:
            raise ToolError("An OCR region requires OCR to be enabled.")

        def capture():
            image, metadata = controls.desktop.screenshot(lease, allow_background)
            if include_ocr:
                metadata["ocr"] = controls.desktop.ocr_capture(lease, image, metadata, ocr_region)
            return prepare_desktop_screenshot(image, metadata, image_format, quality, max_edge)

        data, metadata = await desktop_call(ctx, "observe_screen", "L0", capture)
        return image_result(data, metadata, metadata["image_format"])

    @register(annotations=readonly)
    async def inspect_ui(
        ctx: Context, lease: Token, max_depth: UIADepth = 8, include_offscreen: bool = False,
    ) -> dict[str, Any]:
        return await desktop_call(ctx, "inspect_ui", "L0", controls.desktop.inspect, lease, 100, max_depth, include_offscreen)

    @register(annotations=readonly)
    async def inspect_window_state(
        ctx: Context, lease: Token, max_nodes: Annotated[int, Field(ge=10, le=300)] = 120,
        max_depth: UIADepth = 12, include_offscreen: bool = False,
        include_app_context: bool = False, app_context_mount: MountLabel | None = None,
    ) -> dict[str, Any]:
        if app_context_mount is not None and not include_app_context:
            raise ToolError("The mount requires include_app_context=true.")
        if include_app_context:
            def inspect_with_context():
                ordinary = controls.desktop.inspect_state(lease, max_nodes, max_depth, include_offscreen)
                if state.config.get("enable_explorer_context") is not True:
                    return {**ordinary, "app_context": {"status": "disabled"}}
                return {**ordinary, "app_context": controls.files.explorer_context(lease, app_context_mount)}

            return await desktop_call(ctx, "inspect_window_state", "L1", inspect_with_context)
        return await desktop_call(ctx, "inspect_window_state", "L0", controls.desktop.inspect_state,
                                  lease, max_nodes, max_depth, include_offscreen)

    @register(annotations=readonly, structured_output=False)
    async def observe_window(
        ctx: Context, lease: Token, include_screenshot: bool = True, include_text: bool = True,
        allow_background: bool = False, include_ocr: bool | None = None, ocr_region: OcrRegion | None = None,
        image_format: ScreenshotFormat | None = None, quality: ScreenshotQuality = DEFAULT_IMAGE_QUALITY,
        max_edge: ScreenshotEdge | None = None, max_depth: UIADepth | None = None, include_offscreen: bool = False,
        annotate: bool = False, delta_base: Token | None = None,
        max_elements: Annotated[int, Field(ge=10, le=300)] | None = None,
        template_path: Annotated[str, Field(min_length=1, max_length=768)] | None = None,
        template_threshold: Annotated[float, Field(ge=0.5, le=0.99)] = 0.80,
        template_scales: Annotated[list[Annotated[float, Field(ge=0.5, le=2.0)]], Field(min_length=1, max_length=5)] | None = None,
    ) -> list:
        if annotate and not include_screenshot:
            raise ToolError("Set-of-Mark requires a screenshot.")
        if template_path is not None and not include_screenshot:
            raise ToolError("Template matching requires a screenshot.")
        if (include_ocr and not include_screenshot) or (ocr_region is not None and not include_ocr):
            raise ToolError("An OCR region requires a screenshot and OCR to be enabled.")

        def capture():
            image, metadata = controls.desktop.observe_window(
                lease, include_screenshot, include_text or annotate, allow_background, max_depth, include_offscreen,
                max_nodes=max_elements,
            )
            controls.desktop.uia_snapshot(lease, metadata, delta_base)
            if image is None:
                return None, metadata
            if template_path is not None:
                metadata["template_match"] = controls.desktop.match_template(
                    lease, image, metadata, template_path, template_threshold, template_scales,
                )
            marks = uia_marks(metadata) if annotate else []
            auto_ocr = False
            if include_ocr is None and state.config.get("enable_adapter_ocr") is True:
                try:
                    auto_ocr = controls.desktop.adapter_uses_ocr(lease)
                except ActionRejected as error:
                    metadata["adapter_error"] = error.code
            if include_ocr or auto_ocr or (annotate and not marks):
                ocr = controls.desktop.ocr_capture(lease, image, metadata, ocr_region)
                if include_ocr or auto_ocr:
                    metadata["ocr"] = ocr
            else:
                ocr = {}
            if annotate:
                source = "uia" if marks else "ocr"
                image, metadata["marks"] = annotate_capture(image, metadata, marks or ocr_marks(metadata, ocr), source)
                if not include_text:
                    metadata.pop("accessibility", None)
                    metadata.pop("accessibility_error", None)
            return prepare_desktop_screenshot(image, metadata, image_format, quality, max_edge)

        data, metadata = await desktop_call(ctx, "observe_window", "L0", capture)
        return image_result(data, metadata, metadata["image_format"]) if data is not None else [TextContent(
            type="text", text=json.dumps(metadata, ensure_ascii=False),
        )]

    @register(annotations=readonly)
    async def inspect_background_window(
        ctx: Context, lease: Token, max_nodes: Annotated[int, Field(ge=10, le=200)] = 100,
        max_depth: UIADepth = 10, include_offscreen: bool = False,
    ) -> dict[str, Any]:
        return await desktop_call(ctx, "inspect_background_window", "L0", controls.desktop.inspect_background,
                                  lease, max_nodes, max_depth, include_offscreen)

    @register(annotations=readonly, structured_output=False)
    async def observe_compact(
        ctx: Context, lease: Token, allow_background: bool = False,
        max_nodes: Annotated[int, Field(ge=5, le=120)] = 48, max_depth: UIADepth = 6,
        max_edge: ScreenshotEdge = 960, include_screenshot: bool = True,
        full_tree: bool = False,
    ) -> list:
        def capture():
            image, metadata = controls.desktop.observe_window(lease, include_screenshot, True, allow_background,
                                                               max_depth, False, max_nodes)
            acc = metadata.get("accessibility") or {}
            encoded = controls.desktop.uia_delta_cache.encode(lease, acc, full_tree=full_tree)
            payload = {
                **{key: value for key, value in metadata.items() if key != "accessibility"},
                "uia_dsl": encoded["dsl"],
                "uia_mode": encoded["mode"],
                "unchanged": encoded["unchanged"],
                "node_count": encoded["node_count"],
                "effective_controls": count_effective_controls(acc.get("elements") or ()),
            }
            focused = acc.get("focused_element")
            if isinstance(focused, dict) and focused and not focused.get("password"):
                payload["focused_element"] = {
                    "name": str(focused.get("name") or "")[:160],
                    "control_type": focused.get("control_type"),
                }
            if full_tree:
                payload["accessibility"] = acc
            if image is None:
                return None, payload
            return prepare_desktop_screenshot(image, payload, None, DEFAULT_IMAGE_QUALITY, max_edge)
        data, metadata = await desktop_call(ctx, "observe_compact", "L0", capture)
        if data is None:
            return [TextContent(type="text", text=json.dumps(metadata, ensure_ascii=False))]
        return image_result(data, metadata, metadata["image_format"])

    @register()
    async def fill_field(
        ctx: Context, lease: Token, text: FillText, name: Selector | None = None,
        automation_id: Selector | None = None, method: Literal["type", "paste"] = "type",
        submit: bool = False, return_delta: bool = False,
        post_observation: PostObservationInput | None = None,
    ) -> dict[str, Any]:
        return await desktop_action(
            ctx, "fill_field", "L2", controls.desktop.fill_field, lease,
            name, automation_id, text, method, submit,
            state.config.get("enable_clipboard_tools") is True,
            return_delta=return_delta, post_observation=post_observation, default_receipt=True,
        )

    def _prepare_desktop_batch_steps(
        steps: list[BatchStepInput],
        observation: str | None,
    ) -> list[BatchStep]:
        desktop = controls.desktop
        prepared: list[BatchStep] = []
        used_observations = set()
        total_wait_ms = 0
        for index, step in enumerate(steps):
            action = step.action
            ready_probe = None
            probe_interval_ms = 25
            is_bg_only = False
            is_bg_capable = False
            if action == "click":
                if step.x is None or step.y is None:
                    raise ToolError("A batch click coordinate step requires x and y.")
                obs_token = step.observation or observation
                if obs_token is None:
                    raise ToolError("A batch coordinate click requires an initial observation token.")
                operation = partial(
                    desktop.click,
                    observation=obs_token,
                    x=step.x,
                    y=step.y,
                    button=step.button,
                    count=step.count,
                    coord_space=step.coord_space,
                )
            elif action == "click_icon":
                if not step.icon_id:
                    raise ToolError("A batch click_icon step requires icon_id.")
                operation = partial(
                    desktop.click_icon,
                    icon_id=step.icon_id,
                    threshold=step.threshold,
                    occurrence=step.occurrence,
                    button=step.button,
                    clicks=step.count,
                )
                ready_probe = partial(
                    desktop.icon_ready,
                    icon_id=step.icon_id,
                    threshold=step.threshold,
                    occurrence=step.occurrence,
                )
                probe_interval_ms = 100
            elif action in {"background_invoke", "background_toggle", "background_expand_collapse", "background_set_value", "background_scroll"}:
                if not step.runtime_id:
                    raise ToolError(f"A batch {action} step requires runtime_id.")
                if action == "background_invoke":
                    bg_kind, bg_args = "invoke", {}
                elif action == "background_toggle":
                    bg_kind, bg_args = "toggle", {}
                elif action == "background_expand_collapse":
                    bg_kind, bg_args = "expand_collapse", {"state": step.state}
                elif action == "background_set_value":
                    if step.text is None:
                        raise ToolError("A batch background_set_value step requires text.")
                    bg_kind, bg_args = "set_value", {"text": step.text}
                else:
                    bg_kind, bg_args = "scroll", {"direction": step.direction, "amount": step.amount}
                operation = partial(
                    desktop.control_background,
                    runtime_id=step.runtime_id,
                    kind=bg_kind,
                    args=bg_args,
                )
                is_bg_only = True
                is_bg_capable = True
            elif action == "click_element":
                name, automation_id, control_type = step.name, step.automation_id, None
                if sum((bool(name or automation_id), step.selector is not None, step.runtime_id is not None,
                        step.element_ref is not None)) != 1:
                    raise ToolError("A batch click_element requires exactly one target.")
                if step.selector is not None:
                    name, automation_id, control_type = step.selector.criteria()
                if step.observation is not None:
                    if step.element_ref is None and step.runtime_id is None:
                        raise ToolError("A batch observation requires an element_ref or runtime_id.")
                    if step.observation in used_observations:
                        raise ToolError("An observation can only be used once per batch.")
                    used_observations.add(step.observation)
                operation = partial(
                    desktop.click_element,
                    name=name,
                    automation_id=automation_id,
                    observation=step.observation,
                    element_ref=step.element_ref,
                    runtime_id=step.runtime_id,
                    control_type=control_type,
                )
                ready_probe = partial(
                    desktop.uia_element_ready,
                    name=name,
                    automation_id=automation_id,
                    control_type=control_type,
                    element_ref=step.element_ref,
                    runtime_id=step.runtime_id,
                )
                probe_interval_ms = 25
                is_bg_capable = step.observation is None
            elif action == "fill_field":
                if not step.text or len(step.text) > 1500:
                    raise ToolError("A batch fill_field requires non-empty text (<= 1500 chars).")
                if step.selector is not None:
                    s_name, s_auto, s_ctype = step.selector.criteria()
                    f_name = step.name or s_name
                    f_auto = step.automation_id or s_auto
                else:
                    f_name, f_auto, s_ctype = step.name, step.automation_id, None
                if not (f_name or f_auto):
                    raise ToolError("A batch fill_field requires an exact name or automation ID.")
                clipboard_ok = step.method == "paste" and state.config.get("enable_clipboard_tools") is True
                operation = partial(
                    desktop.fill_field,
                    name=f_name,
                    automation_id=f_auto,
                    value=step.text,
                    method=step.method,
                    submit=step.submit,
                    clipboard_enabled=clipboard_ok,
                )
                ready_probe = partial(
                    desktop.uia_element_ready,
                    name=f_name,
                    automation_id=f_auto,
                    control_type=s_ctype,
                )
                probe_interval_ms = 25
            elif action == "type_text":
                if not step.text:
                    raise ToolError("A batch type_text step requires text.")
                operation = partial(desktop.type_text, value=step.text)
            elif action == "press_keys":
                if not step.key:
                    raise ToolError("A batch press_keys step requires key.")
                operation = partial(desktop.press, key=step.key)
            elif action == "scroll":
                if step.steps == 0 and step.horizontal == 0:
                    raise ToolError("A batch scroll step requires nonzero steps or horizontal movement.")
                obs_token = step.observation or observation
                if (step.x is not None or step.y is not None) and obs_token is None:
                    raise ToolError("Scrolling at explicit coordinates requires an observation token.")
                operation = partial(
                    desktop.scroll,
                    steps=step.steps,
                    horizontal=step.horizontal,
                    x=step.x,
                    y=step.y,
                    observation=obs_token if (step.x is not None or step.y is not None) else None,
                    coord_space=step.coord_space,
                )
            elif action == "wait":
                ms = step.wait_ms if step.wait_ms is not None else 300
                if not (50 <= ms <= 2000):
                    raise ToolError("Single wait step must be between 50ms and 2000ms.")
                total_wait_ms += ms
                if total_wait_ms > 5000:
                    raise ToolError("Cumulative wait duration across batch_actions cannot exceed 5000ms.")

                def do_wait(_lease, duration_ms=ms):
                    deadline = time.monotonic() + (duration_ms / 1000.0)
                    while time.monotonic() < deadline:
                        if desktop.stopped.is_set():
                            raise ActionRejected("Emergency stop is active.", code="emergency_stop")
                        time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
                    return {"waited_ms": duration_ms}

                operation = do_wait
            elif action == "paste_text":
                if not step.text:
                    raise ToolError("A batch paste_text step requires text.")
                operation = partial(
                    desktop.paste_text,
                    value=step.text,
                    submit=step.submit,
                    verify_readback=step.verify_readback,
                    enabled=state.config.get("enable_clipboard_tools") is True,
                )
            elif action == "wait_for":
                if step.title_contains is None and step.selector is None:
                    raise ToolError("wait_for requires title_contains or an exact selector.")
                criteria = step.selector.criteria() if step.selector else None
                operation = partial(
                    wait_for,
                    desktop,
                    title=step.title_contains,
                    selector=criteria,
                    timeout_ms=step.timeout_ms,
                    settle_ms=step.settle_ms,
                )
            elif action == "click_text":
                if not step.text:
                    raise ToolError("A batch click_text step requires text.")
                operation = partial(
                    desktop.click_text,
                    text=step.text,
                    match=step.match,
                    case_sensitive=step.case_sensitive,
                    occurrence=step.occurrence,
                    button=step.button,
                    clicks=step.count,
                    ocr_region=step.ocr_region,
                )
                ready_probe = partial(
                    desktop.ocr_text_ready,
                    text=step.text,
                    match=step.match,
                    case_sensitive=step.case_sensitive,
                    ocr_region=step.ocr_region,
                )
                probe_interval_ms = max(80, min(120, int(step.poll_ms or 100)))
            elif action == "wait_text":
                if not step.text:
                    raise ToolError("A batch wait_text step requires text.")
                total_wait_ms += int(step.timeout_s * 1000)
                if total_wait_ms > 20_000:
                    raise ToolError("Cumulative batch wait budget exceeds 20s.")
                operation = partial(
                    desktop.wait_text,
                    text=step.text,
                    match=step.match,
                    state=step.expected,
                    timeout_s=step.timeout_s,
                    poll_ms=step.poll_ms,
                    ocr_region=step.ocr_region,
                    case_sensitive=step.case_sensitive,
                )
            elif action == "read_window_ocr":
                if index != len(steps) - 1:
                    raise ToolError("read_window_ocr must be the last batch step.")
                operation = partial(desktop.ocr, region=step.ocr_region)
            else:
                if step.selector is None:
                    raise ToolError(f"{action} requires selector.")
                name, automation_id, control_type = step.selector.criteria()
                operation = partial(
                    require_visible,
                    desktop,
                    name=name,
                    automation_id=automation_id,
                    control_type=control_type,
                    seconds=step.seconds if action == "wait_until" else 0,
                    expected=step.expected == "appear",
                )
                if action == "wait_until" and step.expected == "appear":
                    ready_probe = partial(
                        desktop.uia_element_ready,
                        name=name,
                        automation_id=automation_id,
                        control_type=control_type,
                    )
                    probe_interval_ms = 25
            prepared.append(
                BatchStep(
                    action,
                    operation,
                    action not in {"wait", "wait_until", "verify_action", "wait_for", "wait_text", "read_window_ocr"},
                    ready_probe=ready_probe,
                    probe_interval_ms=probe_interval_ms,
                    background_only=is_bg_only,
                    background_capable=is_bg_capable,
                )
            )
        return prepared

    def _record_desktop_batch_trace(
        lease: str,
        steps: list[BatchStepInput],
        completed_count: int,
        completed_steps: list[dict[str, Any]] | None = None,
    ) -> None:
        with controls.desktop.authorizations.lock:
            grant = controls.desktop.authorizations.grants.get(lease)
        if grant is None:
            return
        session_id = grant.desktop_session
        win_title = str((grant.window or {}).get("title") or "") or None
        for idx in range(min(completed_count, len(steps))):
            step = steps[idx]
            completed_entry = completed_steps[idx] if completed_steps and idx < len(completed_steps) else None
            auto_icon = completed_entry.pop("_auto_icon", None) if isinstance(completed_entry, dict) else None
            entry_is_pwd = bool(completed_entry.pop("_is_password", False)) if isinstance(completed_entry, dict) else False
            if step.action in {"read_window_ocr", "verify_action"}:
                continue
            is_pwd = entry_is_pwd
            if not is_pwd and step.action in {"type_text", "fill_field", "paste_text"}:
                hint_str = f"{step.name or ''} {step.automation_id or ''}".casefold()
                if "password" in hint_str or "密码" in hint_str:
                    is_pwd = True
                else:
                    try:
                        hwnd = (grant.window or {}).get("hwnd")
                        focus = controls.observer.focused_element(hwnd, readback=False) if hwnd else None
                        if focus and (focus.get("password") or focus.get("control_type") == "AXSecureTextField"):
                            is_pwd = True
                    except Exception:
                        pass
            controls.desktop.trace_buffer.record(
                session_id,
                target="desktop",
                step=step.model_dump(exclude_none=True),
                window_hint=win_title,
                is_password=is_pwd,
                auto_icon=auto_icon,
            )

    @register()
    async def batch_actions(
        ctx: Context,
        lease: Token,
        steps: Annotated[list[BatchStepInput], Field(min_length=1, max_length=8)],
        observation: Token | None = None,
        settle_ms: Annotated[int, Field(ge=0, le=1500)] = 300,
        post_observation: PostObservationInput | None = None,
        need_vision: bool = False,
        full_tree: bool = False,
        wait_mode: Literal["adaptive", "fixed"] = "adaptive",
    ) -> dict[str, Any]:
        desktop = controls.desktop
        prepared = _prepare_desktop_batch_steps(steps, observation)
        receipt = _resolve_post_observation(post_observation, default_mode="uia_delta", default_settle_ms=settle_ms)
        mode, effective_settle, region = receipt.options()
        if post_observation is not None and isinstance(post_observation, PostObservation) and "settle_ms" in post_observation.model_fields_set:
            effective_settle = post_observation.settle_ms
        else:
            effective_settle = settle_ms
        result = await desktop_call(
            ctx, "batch_actions", "L2",
            partial(desktop.with_receipt, need_vision=need_vision, full_tree=full_tree, wait_mode=wait_mode),
            lease, partial(run_batch, desktop, wait_mode=wait_mode), (prepared,), mode, effective_settle, region,
        )
        completed_count = len(result.get("completed_steps") or ())
        if completed_count > 0:
            _record_desktop_batch_trace(lease, steps, completed_count, result.get("completed_steps"))
            with controls.desktop.authorizations.lock:
                grant = controls.desktop.authorizations.grants.get(lease)
            if grant is not None and result.get("failed_index") is None:
                hint = controls.desktop.trace_buffer.consume_playbook_hint(grant.desktop_session)
                if hint:
                    result["playbook_hint"] = hint
        return result

    @register()
    async def interact_and_wait(
        ctx: Context, lease: Token, action: Literal["click_element", "press_keys"],
        wait_name: Selector | None = None, wait_for: Literal["appear", "disappear"] = "appear",
        seconds: Annotated[int, Field(ge=1, le=8)] = 4, name: Selector | None = None,
        automation_id: Selector | None = None, key: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        return_delta: bool = False,
        wait_automation_id: AutomationId | None = None, wait_selector: UIASelector | None = None,
    ) -> dict[str, Any]:
        wait_type = None
        if wait_selector is not None:
            if wait_name is not None or wait_automation_id is not None:
                raise ToolError("Use either wait_selector or the existing wait parameters.")
            wait_name, wait_automation_id, wait_type = wait_selector.criteria()
        if not wait_name and not wait_automation_id and wait_type is None:
            raise ToolError("Supply an exact UIA name or automation ID to wait for.")
        if action == "click_element" and (name or automation_id) and key is None:
            operation, args = controls.desktop.click_element, (name, automation_id)
        elif action == "press_keys" and key and name is None and automation_id is None:
            operation, args = controls.desktop.press, (key,)
        else:
            raise ToolError("Supply the selector for a click or the key for a keyboard action.")
        return await desktop_action(ctx, "interact_and_wait", "L2", controls.desktop.interact_wait, lease,
                                    operation, args, wait_name, seconds, wait_for == "appear", wait_automation_id, wait_type,
                                    return_delta=return_delta)

    @register()
    async def background_invoke(ctx: Context, lease: Token, runtime_id: RuntimeId, return_delta: bool = False) -> dict[str, Any]:
        return await desktop_action(ctx, "background_invoke", "L2", controls.desktop.control_background,
                                    lease, runtime_id, "invoke", {}, return_delta=return_delta)

    @register()
    async def background_toggle(ctx: Context, lease: Token, runtime_id: RuntimeId, return_delta: bool = False) -> dict[str, Any]:
        return await desktop_action(ctx, "background_toggle", "L2", controls.desktop.control_background,
                                    lease, runtime_id, "toggle", {}, return_delta=return_delta)

    @register()
    async def background_expand_collapse(
        ctx: Context, lease: Token, runtime_id: RuntimeId, state: Literal["expanded", "collapsed"], return_delta: bool = False,
    ) -> dict[str, Any]:
        return await desktop_action(
            ctx, "background_expand_collapse", "L2", controls.desktop.control_background,
            lease, runtime_id, "expand_collapse", {"state": state}, return_delta=return_delta,
        )

    @register()
    async def background_set_value(
        ctx: Context, lease: Token, runtime_id: RuntimeId, text: Annotated[str, Field(max_length=1024)],
        return_delta: bool = False,
    ) -> dict[str, Any]:
        return await desktop_action(
            ctx, "background_set_value", "L2", controls.desktop.control_background,
            lease, runtime_id, "set_value", {"text": text}, return_delta=return_delta,
        )

    @register()
    async def background_scroll(
        ctx: Context, lease: Token, runtime_id: RuntimeId,
        direction: Literal["up", "down", "left", "right"], amount: Literal["small", "page"] = "small",
        return_delta: bool = False,
    ) -> dict[str, Any]:
        return await desktop_action(
            ctx, "background_scroll", "L1", controls.desktop.control_background,
            lease, runtime_id, "scroll", {"direction": direction, "amount": amount}, return_delta=return_delta,
        )

    @register()
    async def focus_element(ctx: Context, lease: Token, runtime_id: RuntimeId, return_delta: bool = False) -> dict[str, Any]:
        return await desktop_action(ctx, "focus_element", "L1", controls.desktop.focus_element,
                                    lease, runtime_id, return_delta=return_delta)

    @register(annotations=readonly)
    async def find_element(ctx: Context, lease: Token, name: Selector | None = None,
                           automation_id: Selector | None = None, selector: UIASelector | None = None,
                           adapter_key: Annotated[str, Field(pattern=ADAPTER_KEY)] | None = None) -> dict[str, Any]:
        if adapter_key is not None:
            if any(value is not None for value in (name, automation_id, selector)):
                raise ToolError("Use adapter_key without another selector.")
            return await desktop_call(ctx, "find_element", "L0", controls.desktop.match_adapter, lease, adapter_key)
        control_type = None
        if selector is not None:
            if name is not None or automation_id is not None:
                raise ToolError("Use either selector or the existing name and automation_id arguments.")
            name, automation_id, control_type = selector.criteria()
        return await desktop_call(ctx, "find_element", "L0", controls.desktop.match, lease, name,
                                  automation_id, control_type, selector is not None)

    @register(annotations=readonly)
    async def read_window_ocr(ctx: Context, lease: Token, ocr_region: OcrRegion | None = None,
                              observation: Token | None = None) -> dict[str, Any]:
        return await desktop_call(ctx, "read_window_ocr", "L0", controls.desktop.ocr, lease, ocr_region, observation)

    @register()
    async def click_element(
        ctx: Context, lease: Token, name: Selector | None = None, automation_id: Selector | None = None,
        runtime_id: RuntimeId | None = None, observation: Token | None = None, return_delta: bool = False,
        element_ref: ElementReference | None = None,
        selector: UIASelector | None = None,
        post_observation: PostObservationInput | None = None,
    ) -> dict[str, Any]:
        control_type = None
        if selector is not None:
            if name is not None or automation_id is not None:
                raise ToolError("Use selector or the legacy name and automation ID fields.")
            name, automation_id, control_type = selector.criteria()
        return await desktop_action(
            ctx, "click_element", "L2", controls.desktop.click_element, lease, name, automation_id, runtime_id, observation,
            element_ref, control_type,
            return_delta=return_delta, post_observation=post_observation, default_receipt=True,
        )

    @register()
    async def click(ctx: Context, lease: Token, observation: Token, x: int, y: int,
                    button: Literal["left", "right", "middle"] = "left", count: Literal[1, 2] = 1,
                    return_delta: bool = False, coord_space: CoordinateSpace = "pixel",
                    post_observation: PostObservationInput | None = None) -> dict[str, Any]:
        result = await desktop_action(ctx, "click", "L2", controls.desktop.click, lease, observation, x, y, button, count, coord_space,
                                      return_delta=return_delta, post_observation=post_observation, default_receipt=True)
        if isinstance(result, dict):
            auto_icon = result.pop("_auto_icon", None)
            is_pwd = bool(result.pop("_is_password", False))
            with controls.desktop.authorizations.lock:
                grant = controls.desktop.authorizations.grants.get(lease)
            if grant is not None and grant.desktop_session:
                win_title = str((grant.window or {}).get("title") or "") or None
                controls.desktop.trace_buffer.record(
                    grant.desktop_session,
                    target="desktop",
                    step={"action": "click", "x": x, "y": y, "button": button, "count": count, "coord_space": coord_space},
                    window_hint=win_title,
                    is_password=is_pwd,
                    auto_icon=auto_icon,
                )
        return result

    @register()
    async def capture_icon_anchor(
        ctx: Context,
        lease: Token,
        icon_id: Annotated[str, Field(min_length=1, max_length=64)],
        x: int,
        y: int,
        size: Annotated[int, Field(ge=16, le=128)] = 40,
    ) -> dict[str, Any]:
        return await desktop_call(
            ctx, "capture_icon_anchor", "L1", controls.desktop.capture_icon_anchor, lease, icon_id, x, y, size,
        )

    @register()
    async def drag(ctx: Context, lease: Token, observation: Token, points: DragPath, return_delta: bool = False,
                   coord_space: CoordinateSpace = "pixel",
                   post_observation: PostObservationInput | None = None) -> dict[str, Any]:
        return await desktop_action(ctx, "drag", "L2", controls.desktop.drag, lease, observation, points, coord_space,
                                    return_delta=return_delta, post_observation=post_observation, default_receipt=True)

    @register()
    async def scroll(
        ctx: Context, lease: Token, steps: WheelSteps = 0, horizontal: WheelSteps = 0,
        x: int | None = None, y: int | None = None, observation: Token | None = None, return_delta: bool = False,
        coord_space: CoordinateSpace = "pixel",
        post_observation: PostObservationInput | None = None,
    ) -> dict[str, Any]:
        return await desktop_action(ctx, "scroll", "L1", controls.desktop.scroll, lease, steps, horizontal, x, y,
                                    observation, coord_space, return_delta=return_delta,
                                    post_observation=post_observation, default_receipt=True)

    @register()
    async def type_text(
        ctx: Context, lease: Token, text: DesktopText, return_delta: bool = False,
        post_observation: PostObservationInput | None = None,
    ) -> dict[str, Any]:
        return await desktop_action(
            ctx, "type_text", "L2", controls.desktop.type_text, lease, text,
            return_delta=return_delta, post_observation=post_observation, default_receipt=True,
        )

    @register(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True))
    async def navigate_browser(ctx: Context, lease: Token,
                               url: Annotated[str, Field(min_length=10, max_length=1500)],
                               return_delta: bool = False) -> dict[str, Any]:
        return await desktop_action(ctx, "navigate_browser", "L2", controls.desktop.navigate_browser,
                                    lease, url, return_delta=return_delta)

    @register()
    async def press_keys(
        ctx: Context, lease: Token, key: Annotated[str, Field(min_length=1, max_length=64)], return_delta: bool = False,
        post_observation: PostObservationInput | None = None,
    ) -> dict[str, Any]:
        return await desktop_action(ctx, "press_keys", "L2", controls.desktop.press, lease, key,
                                    return_delta=return_delta, post_observation=post_observation, default_receipt=True)

    @register()
    async def paste_text(ctx: Context, lease: Token, text: DesktopText, submit: bool = False,
                         verify_readback: bool = True, post_observation: PostObservationInput | None = None) -> dict[str, Any]:
        return await desktop_action(ctx, "paste_text", "L2", controls.desktop.paste_text, lease, text, submit,
                                    verify_readback, state.config.get("enable_clipboard_tools") is True,
                                    post_observation=post_observation, default_receipt=True)

    @register(annotations=readonly)
    async def verify_action(ctx: Context, lease: Token, name: Selector) -> dict[str, Any]:
        return await desktop_call(ctx, "verify_action", "L0", controls.desktop.verify_visible, lease, name)

    @register(annotations=readonly)
    async def wait_until(ctx: Context, lease: Token, name: Selector,
                         seconds: Annotated[int, Field(ge=1, le=8)] = 4) -> dict[str, Any]:
        return await desktop_call(ctx, "wait_until", "L0", controls.desktop.verify_visible, lease, name, seconds)

    @register()
    async def launch_app(
        ctx: Context, app: Annotated[str, Field(min_length=1, max_length=80)] = "notepad",
        desktop_session: Token | None = None,
    ) -> dict[str, Any]:
        return await desktop_call(ctx, "launch_app", "L2", controls.desktop.launch_app, app, desktop_session)

    @register()
    async def set_window_state(ctx: Context, lease: Token,
                               state: Literal["maximize", "minimize", "restore"], return_delta: bool = False) -> dict[str, Any]:
        return await desktop_action(ctx, "set_window_state", "L2", controls.desktop.set_window_state,
                                    lease, state, return_delta=return_delta)


    @register()
    async def browser_isolated_start(
        ctx: Context, desktop_session: Token | None = None, profile: BrowserProfile = "ephemeral",
        visible: bool | None = None, profile_name: BrowserProfileName | None = None,
        url: Annotated[str, Field(min_length=1, max_length=1500)] | None = None, include_snapshot: bool = False,
    ) -> dict[str, Any]:
        return await execute(
            "browser_isolated_start", "L2", controls.start_browser, desktop_session, profile, visible, profile_name,
            url, include_snapshot,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )

    def tab_session(ctx: Context) -> str:
        headers = ctx.headers or {}
        session = headers.get("mcp-session-id")
        if (ctx.protocol_version in MODERN_PROTOCOL_VERSIONS or not session
                or re.fullmatch(r"[0-9a-f]{32}", session) is None):
            raise ToolError("Real-tab tools require an authenticated stateful MCP session.")
        return session

    @register_tab()
    async def browser_real_tab_bind(
        ctx: Context, desktop_session: Token, window_lease: Token,
        origin: Annotated[str, Field(min_length=9, max_length=270)],
    ) -> dict[str, Any]:
        return await desktop_call(ctx, "browser_real_tab_bind", "L2", controls.bind_real_tab,
                                  desktop_session, window_lease, origin, tab_session(ctx))

    @register_tab(annotations=readonly)
    async def browser_real_tab_snapshot(ctx: Context, lease: Token, resume: bool = False) -> dict[str, Any]:
        return await desktop_call(ctx, "browser_real_tab_snapshot", "L0", controls.real_tab_action,
                                  "snapshot", lease, tab_session(ctx), None, None, resume)

    @register_tab()
    async def browser_real_tab_click(
        ctx: Context, lease: Token, snapshot_id: Token, element_ref: BrowserElementReference,
    ) -> dict[str, Any]:
        return await desktop_call(ctx, "browser_real_tab_click", "L3", controls.real_tab_action,
                                  "click", lease, tab_session(ctx), snapshot_id, element_ref)

    @register_tab()
    async def browser_real_tab_release(ctx: Context, lease: Token) -> dict[str, Any]:
        return await desktop_call(ctx, "browser_real_tab_release", "L2", controls.real_tab_action,
                                  "revoke", lease, tab_session(ctx))

    @register(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True))
    async def browser_run(ctx: Context, url: Annotated[str, Field(min_length=10, max_length=1500)],
                          desktop_session: Token, selector: BrowserTextSelector | None = None) -> dict[str, Any]:
        if selector is not None and selector.role not in SNAPSHOT_TEXT_ROLES:
            raise ToolError("Use a supported text role for a targeted browser snapshot.")
        return await desktop_call(ctx, "browser_run", "L2", controls.browser_run, url, desktop_session,
                                  (selector.role, selector.name) if selector else None)

    @register()
    async def browser_isolated_navigate(
        ctx: Context, lease: Token, url: Annotated[str, Field(max_length=1500)], return_delta: bool = False,
        include_snapshot: bool = False,
    ) -> dict[str, Any]:
        return await execute(
            "browser_isolated_navigate", "L2", controls.browser_navigate, lease, url, return_delta, include_snapshot,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )

    @register(annotations=readonly)
    async def browser_isolated_snapshot(
        ctx: Context, lease: Token, include_console_errors: bool = False,
        network_idle_timeout_ms: Annotated[int, Field(ge=500, le=5000)] | None = None,
        selector: BrowserTextSelector | None = None,
    ) -> dict[str, Any]:
        if selector is not None and (selector.role not in SNAPSHOT_TEXT_ROLES or include_console_errors):
            raise ToolError("Use a supported text role without console errors for a targeted snapshot.")
        return await execute(
            "browser_isolated_snapshot", "L0", controls.browser_snapshot, lease,
            include_console_errors, network_idle_timeout_ms, (selector.role, selector.name) if selector else None,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )

    @register(annotations=readonly, structured_output=False)
    async def browser_isolated_screenshot(ctx: Context, lease: Token) -> list:
        data = await execute(
            "browser_isolated_screenshot", "L0", controls.browser_screenshot, lease,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )
        return image_result(data, {"source": "isolated_browser"})

    @register()
    async def browser_isolated_click(
        ctx: Context, lease: Token, role: Selector | None = None, name: Selector | None = None,
        element_ref: BrowserElementReference | None = None, snapshot_id: Token | None = None,
        return_delta: bool = False,
    ) -> dict[str, Any]:
        if (element_ref is None) != (snapshot_id is None):
            raise ToolError("Supply element_ref and snapshot_id together, or use the legacy role and name.")
        if element_ref is not None:
            return await execute(
                "browser_isolated_click", "L2", controls.browser_action, lease, controls.browser_write,
                ("click_ref", "点击网页控件", f"ref {element_ref}", snapshot_id, element_ref), return_delta,
                transport=transport_for(ctx), session_key=session_key_for(ctx),
            )
        if not role or not name:
            raise ToolError("Supply an exact role and name, or a snapshot_id with element_ref.")
        return await execute(
            "browser_isolated_click", "L2", controls.browser_action, lease, controls.browser_write,
            ("click_role", "点击网页控件", f"{role} · {name}", role, name), return_delta,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )

    @register()
    async def browser_isolated_type(
        ctx: Context, lease: Token, label: Selector | None = None, text: ShortText | None = None,
        element_ref: BrowserElementReference | None = None, snapshot_id: Token | None = None,
        return_delta: bool = False,
    ) -> dict[str, Any]:
        if (element_ref is None) != (snapshot_id is None):
            raise ToolError("Supply element_ref and snapshot_id together, or use the legacy label and text.")
        if element_ref is not None:
            if text is None:
                raise ToolError("Text is required for a referenced text field.")
            return await execute(
                "browser_isolated_type", "L2", controls.browser_action, lease, controls.browser_write,
                ("type_ref", "填写网页输入框", f"ref {element_ref}", snapshot_id, element_ref, text), return_delta,
                transport=transport_for(ctx), session_key=session_key_for(ctx),
            )
        if not label or text is None:
            raise ToolError("Supply an exact label and text, or a snapshot_id with element_ref.")
        return await execute(
            "browser_isolated_type", "L2", controls.browser_action, lease, controls.browser_write,
            ("type_label", "填写网页输入框", f"{label} · {text}", label, text), return_delta,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )

    @register()
    async def browser_isolated_batch_actions(
        ctx: Context, lease: Token, steps: Annotated[list[BrowserBatchStep], Field(min_length=1, max_length=8)],
        snapshot_id: Token | None = None,
    ) -> dict[str, Any]:
        payload = [step.model_dump(exclude_none=True) for step in steps]
        return await execute(
            "browser_isolated_batch_actions", "L2", controls.browser_batch, lease, snapshot_id, payload,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )

    @register()
    async def browser_isolated_request_handoff(
        ctx: Context, lease: Token, resume: bool = False,
        reason: Annotated[str, Field(min_length=1, max_length=120)] = "human_takeover",
    ) -> dict[str, Any]:
        return await execute(
            "browser_isolated_request_handoff", "L2", controls.browser_handoff, lease, resume, reason,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )

    @register()
    async def browser_isolated_scroll(
        ctx: Context, lease: Token, delta_y: Annotated[int, Field(ge=-1200, le=1200)], return_delta: bool = False,
    ) -> dict[str, Any]:
        return await execute(
            "browser_isolated_scroll", "L2", controls.browser_action, lease, controls.browser_write,
            ("scroll", "滚动网页", str(delta_y), delta_y), return_delta,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )

    @register()
    async def browser_isolated_download(
        ctx: Context, lease: Token, url: Annotated[str, Field(max_length=1500)],
    ) -> dict[str, Any]:
        return await execute(
            "browser_isolated_download", "L2", controls.browser_download, lease, url,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )

    @register()
    async def browser_isolated_close(ctx: Context, lease: Token) -> dict[str, Any]:
        return await execute(
            "browser_isolated_close", "L2", controls.close_browser, lease,
            transport=transport_for(ctx), session_key=session_key_for(ctx),
        )

    @register(annotations=readonly)
    async def list_workspace_files(ctx: Context, mount: MountLabel | None = None,
                                   desktop_session: Token | None = None) -> dict[str, Any]:
        return await desktop_call(ctx, "list_workspace_files", "L0" if mount is None else "L2",
                                  controls.files.list, mount, desktop_session)

    @register()
    async def read_workspace_file(
        ctx: Context, name: Filename, desktop_session: Token | None = None, mount: MountLabel | None = None,
    ) -> dict[str, Any]:
        return await execute(
            "read_workspace_file", "L2", controls.files.read, name, desktop_session, mount,
            transport=transport_for(ctx),
        )

    @register()
    async def create_workspace_file(
        ctx: Context, name: Filename, text: Annotated[str, Field(max_length=8192)],
        desktop_session: Token | None = None, mount: MountLabel | None = None,
    ) -> dict[str, Any]:
        return await execute(
            "create_workspace_file", "L2", controls.files.create, name, text, desktop_session, mount,
            transport=transport_for(ctx),
        )

    @register(annotations=readonly)
    async def workspace_read(ctx: Context, mount: MountLabel, name: Filename,
                             desktop_session: Token | None = None) -> dict[str, Any]:
        return await desktop_call(ctx, "workspace_read", "L2", controls.files.read, name, desktop_session, mount)

    @register()
    async def workspace_write(ctx: Context, mount: MountLabel, name: Filename,
                              text: Annotated[str, Field(max_length=8192)],
                              mode: Literal["create", "overwrite", "append"],
                              desktop_session: Token) -> dict[str, Any]:
        return await desktop_call(ctx, "workspace_write", "L2", controls.files.write,
                                  mount, name, text, mode, desktop_session)

    @register()
    async def move_workspace_file(
        ctx: Context, name: Filename, destination: Filename, desktop_session: Token | None = None,
        mount: MountLabel | None = None,
    ) -> dict[str, Any]:
        return await execute(
            "move_workspace_file", "L2", controls.files.move, name, destination, desktop_session, mount,
            transport=transport_for(ctx),
        )

    @register()
    async def run_powershell(
        ctx: Context, operation: Literal["version", "utc_time", "process_status", "service_status", "remove_workspace_file"],
        desktop_session: Token | None = None, pid: Annotated[int, Field(strict=True, ge=1, le=2147483647)] | None = None,
        service: Annotated[str, Field(min_length=1, max_length=40)] | None = None,
        name: Filename | None = None, mount: MountLabel | None = None,
    ) -> dict[str, Any]:
        if operation == "remove_workspace_file":
            if name is None or pid is not None or service is not None:
                raise ToolError("Workspace deletion requires exactly one approved filename.")
            return await desktop_call(ctx, "run_powershell", "L3", controls.files.remove,
                                      state.config.get("enable_workspace_deletion") is True, name, desktop_session, mount)
        if name is not None or mount is not None:
            raise ToolError("Filename and mount parameters apply only to workspace deletion.")
        enabled = state.config.get("enable_powershell_diagnostics") is True
        scoped = state.config.get("enable_scoped_approvals") is True
        risk = "L1" if operation in PS_READ_OPERATIONS else ("L2" if scoped else "L3")
        return await execute(
            "run_powershell", risk, partial(powershell, scoped_approval=scoped),
            controls.desktop, operation, enabled, desktop_session, pid, service,
            transport=transport_for(ctx),
        )

    @register()
    async def read_clipboard(ctx: Context, lease: Token) -> dict[str, Any]:
        return await desktop_call(ctx, "read_clipboard", "L3", clipboard_text, controls.desktop, state.config.get("enable_clipboard_tools") is True, lease)

    @register()
    async def write_clipboard(
        ctx: Context, lease: Token, text: Annotated[str, Field(min_length=1, max_length=4096)],
    ) -> dict[str, Any]:
        return await desktop_call(ctx, "write_clipboard", "L3", clipboard_text, controls.desktop, state.config.get("enable_clipboard_tools") is True, lease, text)

    @register(annotations=readonly)
    async def get_audit_log(ctx: Context, limit: Annotated[int, Field(ge=1, le=50)] = 20) -> dict[str, Any]:
        client = (transport_for(ctx) if full_access is not None or
                  state.config.get("require_distinct_client_credentials") is True else None)
        if isinstance(client, ClientScope):
            try:
                controls.verify_client(client)
            except DesktopAuthorizationError as error:
                raise ToolError(str(error)) from None
        return {"events": state.recent_audit(limit, client_id=client.label if isinstance(client, ClientScope) else None)}

    @register()
    async def emergency_stop(ctx: Context) -> dict[str, Any]:
        principal = _CLIENT_SCOPE.get()
        remote_principal = principal if isinstance(principal, ClientScope) and principal.label.endswith("public_tunnel") else None
        return await _mcp_emergency_stop_receipt(controls, state,
            lambda: coordination_public_summary(ctx, controls.hub.summary()), remote_principal=remote_principal)

    def _enforce_hub_swarm_gate(
        ctx: Context,
        *,
        target_agent: str | None = None,
        commander_agent: str | None = None,
    ) -> tuple[str, str, str, str]:
        if controls.stopped.is_set():
            raise ToolError(json.dumps(
                InteropError("EMERGENCY_STOPPED", "急停已激活，多 Agent 互通已断开。").to_dict(),
                ensure_ascii=False,
            ))
        fp, hint, ingress, scope_summary = _interop_identity(ctx)
        target_fp = None
        commander_fp = None
        if target_agent:
            target_fp = controls.interop.resolve_hub_agent_fp(target_agent)
            if target_fp is None:
                raise ToolError(json.dumps(
                    InteropError(
                        "MATRIX_NOT_APPROVED",
                        f"目标节点 {target_agent} 未绑定协同凭据指纹或未在批准矩阵中开启。",
                    ).to_dict(),
                    ensure_ascii=False,
                ))
        if commander_agent:
            commander_fp = controls.interop.resolve_hub_agent_fp(commander_agent)
            if commander_fp is None:
                raise ToolError(json.dumps(
                    InteropError(
                        "MATRIX_NOT_APPROVED",
                        f"指挥方节点 {commander_agent} 未绑定协同凭据指纹或未在批准矩阵中开启。",
                    ).to_dict(),
                    ensure_ascii=False,
                ))
        try:
            controls.interop.require_swarm_gate(
                fp,
                ingress_scope=ingress,
                target_fp=target_fp,
                commander_fp=commander_fp,
            )
        except InteropError as err:
            raise ToolError(json.dumps(err.to_dict(), ensure_ascii=False)) from None
        return fp, hint, ingress, scope_summary

    @register()
    @guarded_remote_mutation
    async def agent_register(
        ctx: Context,
        action: Literal["register", "heartbeat", "unregister", "list"],
        agent_id: Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")] | None = None,
        client_type: Literal["codex", "claude", "antigravity", "gemini", "gemini_web", "cursor", "windsurf", "trae", "trae_cn", "qoder", "qoder_cn", "vscode", "opencode", "workbuddy", "codebuddy", "kimi_code", "continue", "zed", "cline", "roo_code", "other"] = "other",
        workspace: Annotated[str, Field(max_length=512)] | None = None,
        capabilities: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = None,
        ttl_s: Annotated[int, Field(ge=10, le=3600)] = 120,
    ) -> dict[str, Any]:
        fp, hint, ingress, scope_summary = _enforce_hub_swarm_gate(ctx)
        skey = coordination_key_for(ctx)
        try:
            result = await asyncio.to_thread(
                controls.hub.register_agent,
                action=action,
                session_key=skey,
                agent_id=agent_id,
                client_type=client_type,
                workspace=workspace,
                capabilities=capabilities,
                ttl_s=ttl_s,
            )
        except ValueError as error:
            raise ToolError(str(error)) from None
        if action in {"register", "heartbeat"} and result.get("agent_id"):
            controls.interop.touch_node(
                fp,
                display_name=str(result["agent_id"]),
                client_type=client_type,
                auth_scope_summary=scope_summary,
                ingress_scope=ingress,
            )
            controls.interop.bind_hub_agent(str(result["agent_id"]), fp)
        elif action == "list" and isinstance(result.get("agents"), list):
            peer_fps = {
                p["fingerprint"]
                for p in controls.interop.list_peers(fp, include_inbox=False, include_offline=True).get("peers", [])
            }
            peer_fps.add(fp)
            filtered = []
            for item in result["agents"]:
                afp = controls.interop.resolve_hub_agent_fp(str(item.get("agent_id") or ""))
                if afp in peer_fps:
                    filtered.append(item)
            result["agents"] = filtered
            result["count"] = len(filtered)
        if action == "unregister" and result.get("agent_id"):
            released_leases = controls.desktop.release_agent_leases(str(result["agent_id"]))
            result["released_leases"] = released_leases
        expired_leases = controls.desktop.reap_expired_agent_leases()
        if expired_leases:
            result["expired_leases_released"] = expired_leases
        client = transport_for(ctx) if (
            full_access is not None or state.config.get("require_distinct_client_credentials") is True
        ) else None
        await asyncio.to_thread(
            state.audit,
            "agent_register", "L0", "success", 0,
            client_id=client.label if isinstance(client, ClientScope) else None,
            detail=f"{action}:{result.get('agent_id', '*')}",
        )
        return result

    @register()
    @guarded_remote_mutation
    async def hub_lock(
        ctx: Context,
        action: Literal["acquire", "renew", "release", "status"],
        resource: Annotated[str, Field(min_length=1, max_length=512)] | None = None,
        agent_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        ttl_s: Annotated[int, Field(ge=1, le=600)] = 60,
        wait_timeout_s: Annotated[float, Field(ge=0.0, le=30.0)] = 0.0,
    ) -> dict[str, Any]:
        _enforce_hub_swarm_gate(ctx)
        skey = coordination_key_for(ctx)
        try:
            if action == "status":
                # Short-circuit read-only lock status immediately without caller resolution or wait loops.
                result = await asyncio.to_thread(controls.hub.lock_status, resource=resource)
            else:
                caller_id = await asyncio.to_thread(controls.hub.resolve_agent_id, skey, agent_id)
                if not resource:
                    raise ToolError("resource is required for acquire, renew, and release.")
                if action == "acquire":
                    result = await controls.hub.acquire_lock_async(
                        resource=resource,
                        agent_id=caller_id,
                        session_key=skey,
                        ttl_s=ttl_s,
                        wait_timeout_s=wait_timeout_s,
                        verify=coordination_verifier(ctx),
                    )
                elif action == "renew":
                    result = await asyncio.to_thread(
                        controls.hub.renew_lock, resource=resource, agent_id=caller_id, ttl_s=ttl_s,
                    )
                elif action == "release":
                    result = await asyncio.to_thread(
                        controls.hub.release_lock, resource=resource, agent_id=caller_id,
                    )
                else:
                    raise ToolError(f"Unsupported hub_lock action: {action}")
        except ValueError as error:
            raise ToolError(str(error)) from None
        coordination_verifier(ctx)()
        client = transport_for(ctx) if (
            full_access is not None or state.config.get("require_distinct_client_credentials") is True
        ) else None
        await asyncio.to_thread(
            state.audit,
            "hub_lock", "L0", "success" if result.get("ok") else "denied", 0,
            client_id=client.label if isinstance(client, ClientScope) else None,
            detail=f"{action}:{resource or '*'}",
        )
        return result

    @register()
    @guarded_remote_mutation
    async def hub_mail(
        ctx: Context,
        action: Literal["send", "inbox", "ack", "wait"],
        to_agent: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        subject: Annotated[str, Field(max_length=240)] = "",
        body: Annotated[str, Field(max_length=16384)] | None = None,
        artifacts: list[Annotated[str, Field(max_length=512)]] | None = None,
        reply_to: Annotated[str, Field(max_length=64)] | None = None,
        message_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = None,
        include_acked: bool = False,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        timeout_s: Annotated[float, Field(ge=0.1, le=60.0)] = 20.0,
        agent_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
    ) -> dict[str, Any]:
        _enforce_hub_swarm_gate(ctx)
        skey = coordination_key_for(ctx)
        caller_id = controls.hub.resolve_agent_id(skey, agent_id)
        try:
            if action == "send":
                if not to_agent or body is None:
                    raise ToolError("to_agent and body are required for hub_mail send.")
                controls.hub.require_known_agent(to_agent)
                if to_agent != caller_id:
                    _enforce_hub_swarm_gate(ctx, target_agent=to_agent)
                scan_text = "\n".join([subject or "", body or ""] + [str(a) for a in (artifacts or [])])
                secret_hits = scan_secret_morphology(scan_text)
                if secret_hits:
                    raise ToolError(json.dumps(
                        InteropError(
                            "SECRET_PATTERN_BLOCKED",
                            f"消息包含疑似令牌/六位码/凭据（{', '.join(secret_hits)}），已拦截。",
                            details={"rules": secret_hits},
                        ).to_dict(),
                        ensure_ascii=False,
                    ))
                result = controls.hub.send_mail(
                    from_agent=caller_id,
                    to_agent=to_agent,
                    subject=subject,
                    body=body,
                    artifacts=artifacts,
                    reply_to=reply_to,
                )
            elif action == "inbox":
                msgs = controls.hub.list_inbox(agent_id=caller_id, include_acked=include_acked, limit=limit)
                result = {"ok": True, "agent_id": caller_id, "messages": msgs, "count": len(msgs)}
            elif action == "ack":
                if not message_ids:
                    raise ToolError("message_ids is required for hub_mail ack.")
                result = controls.hub.ack_mail(agent_id=caller_id, message_ids=message_ids)
            elif action == "wait":
                result = await controls.hub.wait_mail_async(agent_id=caller_id, timeout_s=timeout_s, limit=limit)
            else:
                raise ToolError(f"Unsupported hub_mail action: {action}")
        except ValueError as error:
            raise ToolError(str(error)) from None
        coordination_verifier(ctx)()
        client = transport_for(ctx) if (
            full_access is not None or state.config.get("require_distinct_client_credentials") is True
        ) else None
        state.audit(
            "hub_mail", "L0", "success", 0,
            client_id=client.label if isinstance(client, ClientScope) else None,
            detail=f"{action}:{to_agent or caller_id}",
        )
        return result

    def _interop_identity(ctx: Context) -> tuple[str, str, str, str]:
        """Return (fingerprint, display_hint, ingress_scope, auth_scope_summary) from server-bound credential."""
        cred_mat = _INTEROP_CRED.get()
        ingress = _INTEROP_INGRESS.get()
        client = _CLIENT_SCOPE.get()
        if not cred_mat:
            # Fallback for stdio or authenticated hub session without HTTP bearer header
            skey = coordination_key_for(ctx)
            cred_mat = f"session:{skey}"
        profile = client.antigravity_profile if isinstance(client, ClientScope) else None
        if ag_stdio:
            profile = ag_stdio[0]
        if profile:
            # Persist the node across server restarts, but never across a
            # credential rotation. The HTTP generation also includes the
            # transient server instance, so bind to the authenticated child
            # digest instead. stdio uses the private launcher's own material.
            if not ag_stdio:
                cred_mat = "ag1:http:" + cred_mat.rsplit(":", 1)[-1]
                scope_summary = antigravity.SCOPE + profile
            else:
                # Bind the scope summary to the real stdio transport so badges follow
                # the transport after switching; fp formula stays unchanged.
                scope_summary = instance_identity.instance_stdio_scope("antigravity", profile)
            fp = fingerprint_from_credential_material(cred_mat)
            return fp, f"Antigravity {profile[:8]}", ingress, scope_summary
        if instance_stdio is not None and instance_stdio.kind != "antigravity":
            inst_kind = instance_stdio.kind
            fp = fingerprint_from_credential_material(instance_stdio.key)
            hint = f"{instance_identity.kind_display_name(inst_kind)} {instance_stdio.profile[:8]}"
            return fp, hint, ingress, instance_stdio.auth_scope
        child_kind = client.agent_kind if isinstance(client, ClientScope) else None
        child_profile = client.agent_profile if isinstance(client, ClientScope) else None
        if child_kind and child_kind != "antigravity" and child_profile:
            # Strip transient client.generation so HTTP fingerprints survive server
            # restarts while binding strictly to sha256(presented derived bearer).
            cred_mat = f"in1:http:{child_kind}:{cred_mat.rsplit(':', 1)[-1]}"
            fp = fingerprint_from_credential_material(cred_mat)
            hint = f"{instance_identity.kind_display_name(child_kind)} {child_profile[:8]}"
            return fp, hint, ingress, instance_identity.instance_http_scope(child_kind, child_profile)
        fp = fingerprint_from_credential_material(cred_mat)
        if isinstance(client, ClientScope):
            scope_summary = f"{client.label} (gen={client.generation})"
            hint = client.label
        elif _OAUTH_CLIENT_ID.get():
            oauth_id = _OAUTH_CLIENT_ID.get() or "oauth"
            scope_summary = f"oauth:{oauth_id}"
            hint = oauth_id
        else:
            scope_summary = "local_bearer" if ingress == "local" else "remote_bearer"
            hint = f"node-{fp[-6:]}"
        return fp, hint, ingress, scope_summary

    @register()
    @guarded_remote_mutation
    async def agent_list(
        ctx: Context,
        display_name: Annotated[str, Field(max_length=64)] | None = None,
        client_type: Literal["codex", "claude", "antigravity", "gemini", "gemini_web", "cursor", "windsurf", "trae", "trae_cn", "qoder", "qoder_cn", "vscode", "opencode", "workbuddy", "codebuddy", "kimi_code", "continue", "zed", "cline", "roo_code", "other"] = "other",
        status: Literal["idle", "busy", "waiting_approval"] = "idle",
        include_inbox: bool = True,
        client_id: Annotated[str, Field(max_length=64)] | None = None,
    ) -> dict[str, Any]:
        if controls.stopped.is_set():
            raise ToolError(json.dumps(
                InteropError("EMERGENCY_STOPPED", "急停已激活，协同通道已断开。").to_dict(),
                ensure_ascii=False,
            ))
        fp, hint, ingress, scope_summary = _interop_identity(ctx)
        try:
            result = await asyncio.to_thread(
                controls.interop.list_peers,
                fp,
                claimed_client_id=client_id,
                display_name=display_name or hint,
                client_type=client_type,
                status=status,
                auth_scope_summary=scope_summary,
                ingress_scope=ingress,
                include_inbox=include_inbox,
            )
        except InteropError as err:
            raise ToolError(json.dumps(err.to_dict(), ensure_ascii=False)) from None
        return result

    @register()
    @guarded_remote_mutation
    async def agent_send(
        ctx: Context,
        to_fp: Annotated[str, Field(min_length=1, max_length=64)],
        text: Annotated[str, Field(min_length=1, max_length=16384)],
        kind: Literal["message", "delegate"] = "message",
        display_name: Annotated[str, Field(max_length=64)] | None = None,
        client_type: Literal["codex", "claude", "antigravity", "gemini", "gemini_web", "cursor", "windsurf", "trae", "trae_cn", "qoder", "qoder_cn", "vscode", "opencode", "workbuddy", "codebuddy", "kimi_code", "continue", "zed", "cline", "roo_code", "other"] = "other",
        attachments: list[Annotated[str, Field(max_length=512)]] | None = None,
        parent_message_id: Annotated[str, Field(max_length=64)] | None = None,
        chain_id: Annotated[str, Field(max_length=64)] | None = None,
        expected_artifact: Annotated[str, Field(max_length=512)] | None = None,
        deadline_s: Annotated[int, Field(ge=5, le=3600)] | None = None,
        allow_desktop_ops: bool = False,
        from_agent: Annotated[str, Field(max_length=64)] | None = None,
        client_id: Annotated[str, Field(max_length=64)] | None = None,
    ) -> dict[str, Any]:
        if controls.stopped.is_set():
            raise ToolError(json.dumps(
                InteropError("EMERGENCY_STOPPED", "急停已激活，协同通道已断开。").to_dict(),
                ensure_ascii=False,
            ))
        fp, hint, ingress, scope_summary = _interop_identity(ctx)
        # Validate BOTH from_agent and client_id when supplied so neither masks a spoofed value.
        for candidate in (from_agent, client_id):
            if candidate and candidate.strip() and candidate.strip() != fp:
                raise ToolError(json.dumps(
                    InteropError(
                        "IDENTITY_SPOOF_REJECTED",
                        f"身份校验失败：服务端已将你的身份绑定为凭据指纹 {fp}，不接受自报身份 {candidate.strip()}。",
                        details={"bound_fingerprint": fp, "claimed": candidate.strip()[:64]},
                    ).to_dict(),
                    ensure_ascii=False,
                ))
        claimed = from_agent or client_id
        try:
            if to_fp.strip() == "*":
                result = await asyncio.to_thread(
                    controls.interop.send_swarm_broadcast,
                    fp,
                    None,
                    text,
                    kind=kind,
                    claimed_client_id=claimed,
                    display_name=display_name or hint,
                    client_type=client_type,
                    auth_scope_summary=scope_summary,
                    ingress_scope=ingress,
                    attachments=attachments,
                    chain_id=chain_id,
                    expected_artifact=expected_artifact,
                    deadline_s=deadline_s,
                    allow_desktop_ops=allow_desktop_ops,
                )
                return result
            result = await asyncio.to_thread(
                controls.interop.send_message,
                fp,
                to_fp,
                text,
                kind=kind,
                claimed_client_id=claimed,
                display_name=display_name or hint,
                client_type=client_type,
                auth_scope_summary=scope_summary,
                ingress_scope=ingress,
                attachments=attachments,
                parent_message_id=parent_message_id,
                chain_id=chain_id,
                expected_artifact=expected_artifact,
                deadline_s=deadline_s,
                allow_desktop_ops=allow_desktop_ops,
            )
        except InteropError as err:
            raise ToolError(json.dumps(err.to_dict(), ensure_ascii=False)) from None
        return result

    @register()
    @guarded_remote_mutation
    async def agent_reply(
        ctx: Context,
        message_id: Annotated[str, Field(min_length=4, max_length=64)],
        result_summary: Annotated[str, Field(min_length=1, max_length=512)],
        result_full: Annotated[str, Field(max_length=16384)] | None = None,
        status: Literal["in_progress", "replied"] = "replied",
        client_id: Annotated[str, Field(max_length=64)] | None = None,
    ) -> dict[str, Any]:
        if controls.stopped.is_set():
            raise ToolError(json.dumps(
                InteropError("EMERGENCY_STOPPED", "急停已激活，协同通道已断开。").to_dict(),
                ensure_ascii=False,
            ))
        fp, _hint, ingress, _scope_summary = _interop_identity(ctx)
        try:
            if status == "in_progress":
                return await asyncio.to_thread(
                    controls.interop.mark_in_progress,
                    fp,
                    message_id,
                    claimed_client_id=client_id,
                    ingress_scope=ingress,
                )
            return await asyncio.to_thread(
                controls.interop.reply_message,
                fp,
                message_id,
                result_summary,
                result_full=result_full,
                claimed_client_id=client_id,
                ingress_scope=ingress,
            )
        except InteropError as err:
            raise ToolError(json.dumps(err.to_dict(), ensure_ascii=False)) from None

    @register()
    @guarded_remote_mutation
    async def hub_task(
        ctx: Context,
        action: Literal[
            "create", "list", "get", "claim", "claim_next", "update", "complete",
            "cancel", "wait", "cleanup_worktree", "split", "reassign", "summarize",
            "pause_swarm", "resume_swarm", "swarm_status",
        ],
        task_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        task_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = None,
        title: Annotated[str, Field(min_length=1, max_length=240)] | None = None,
        description: Annotated[str, Field(max_length=8192)] = "",
        assigned_to: Annotated[str, Field(max_length=64)] | None = None,
        target_agent_id: Annotated[str, Field(max_length=64)] | None = None,
        claimed_by: Annotated[str, Field(max_length=64)] | None = None,
        created_by: Annotated[str, Field(max_length=64)] | None = None,
        depends_on: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = None,
        repo_path: Annotated[str, Field(max_length=512)] | None = None,
        worktree_mode: Literal["none", "auto"] = "none",
        base_ref: Annotated[str, Field(max_length=128)] | None = None,
        status: Literal["pending", "claimed", "in_progress", "in_review", "done", "failed", "canceled"] | None = None,
        summary: Annotated[str, Field(max_length=4096)] | None = None,
        artifacts: list[Annotated[str, Field(max_length=512)]] | None = None,
        result: dict[str, Any] | None = None,
        prefix: Annotated[str, Field(max_length=64)] | None = None,
        parent_task_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        priority: Annotated[int, Field(ge=-100, le=100)] = 0,
        required_resources: list[Annotated[str, Field(min_length=1, max_length=512)]] | None = None,
        max_retries: Annotated[int, Field(ge=0, le=10)] = 2,
        progress: Annotated[int, Field(ge=0, le=100)] | None = None,
        subtasks: list[dict[str, Any]] | None = None,
        auto_retry: bool = False,
        auto_lock: bool = True,
        mode: Literal["any", "all"] = "all",
        force: bool = False,
        timeout_s: Annotated[float, Field(ge=0.1, le=30.0)] = 20.0,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        agent_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
    ) -> dict[str, Any]:
        caller_fp, _, caller_ingress, _ = _enforce_hub_swarm_gate(ctx)
        skey = coordination_key_for(ctx)
        caller_id = await asyncio.to_thread(controls.hub.resolve_agent_id, skey, agent_id)

        def _collect_text_values(value: Any, out: list[str], budget: list[int]) -> None:
            if budget[0] <= 0 or value is None:
                return
            if isinstance(value, str):
                out.append(value)
                budget[0] -= len(value)
            elif isinstance(value, dict):
                for k, v in value.items():
                    _collect_text_values(k, out, budget)
                    _collect_text_values(v, out, budget)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    _collect_text_values(item, out, budget)

        def _scan_task_texts(*values: Any) -> None:
            parts: list[str] = []
            budget = [65536]
            for val in values:
                _collect_text_values(val, parts, budget)
            if not parts:
                return
            hits = scan_secret_morphology("\n".join(parts))
            if hits:
                raise ToolError(json.dumps(
                    InteropError(
                        "SECRET_PATTERN_BLOCKED",
                        f"任务内容包含疑似令牌/六位码/凭据（{', '.join(hits)}），已拦截。",
                        details={"rules": hits},
                    ).to_dict(),
                    ensure_ascii=False,
                ))

        def _allow_creator(creator_id: str) -> bool:
            creator_fp = controls.interop.resolve_hub_agent_fp(creator_id)
            if creator_fp is None:
                return False
            try:
                controls.interop.require_swarm_gate(
                    caller_fp,
                    ingress_scope=caller_ingress,
                    commander_fp=creator_fp,
                    target_fp=caller_fp,
                )
            except InteropError:
                return False
            return True

        try:
            if action == "create":
                if created_by and created_by.strip() != caller_id:
                    raise ToolError("Task creator must match the authenticated Agent.")
                if not title:
                    raise ToolError("title is required for hub_task create.")
                controls.hub.require_known_agent(assigned_to)
                if assigned_to and assigned_to != caller_id:
                    _enforce_hub_swarm_gate(ctx, target_agent=assigned_to)
                _scan_task_texts(title, description, summary, base_ref, required_resources, artifacts, result, repo_path)
                if parent_task_id and not controls.hub.get_task(task_id=parent_task_id, viewer=caller_id).get("ok"):
                    raise ToolError("Unknown or unauthorized parent task.")
                res = await asyncio.to_thread(
                    controls.hub.create_task,
                    title=title,
                    created_by=caller_id,
                    description=description,
                    assigned_to=assigned_to,
                    depends_on=depends_on,
                    repo_path=repo_path,
                    worktree_mode=worktree_mode,
                    base_ref=base_ref,
                    priority=priority,
                    parent_task_id=parent_task_id,
                    required_resources=required_resources,
                    max_retries=max_retries,
                )
            elif action == "split":
                if created_by and created_by.strip() != caller_id:
                    raise ToolError("Task creator must match the authenticated Agent.")
                if not subtasks:
                    raise ToolError("subtasks is required for hub_task split.")
                for item in subtasks:
                    assignee = item.get("assigned_to")
                    controls.hub.require_known_agent(assignee)
                    if assignee and assignee != caller_id:
                        _enforce_hub_swarm_gate(ctx, target_agent=assignee)
                _scan_task_texts(title, description, subtasks, artifacts, result, repo_path)
                if parent_task_id and not controls.hub.get_task(task_id=parent_task_id, viewer=caller_id).get("ok"):
                    raise ToolError("Unknown or unauthorized parent task.")
                res = await asyncio.to_thread(
                    controls.hub.split_tasks,
                    created_by=caller_id,
                    subtasks=subtasks,
                    parent_task_id=parent_task_id,
                    parent_title=title,
                    parent_description=description,
                )
            elif action == "list":
                res = await asyncio.to_thread(
                    controls.hub.list_tasks,
                    status=status,
                    assigned_to=assigned_to,
                    claimed_by=claimed_by,
                    parent_task_id=parent_task_id,
                    prefix=prefix,
                    limit=limit, viewer=caller_id,
                )
            elif action == "get":
                if not task_id:
                    raise ToolError("task_id is required for hub_task get.")
                res = await asyncio.to_thread(controls.hub.get_task, task_id=task_id, viewer=caller_id)
            elif action == "claim":
                if not task_id:
                    raise ToolError("task_id is required for hub_task claim.")
                task_info = controls.hub.get_task(task_id=task_id, viewer=caller_id).get("task")
                if task_info and task_info.get("created_by") and task_info["created_by"] != caller_id:
                    _enforce_hub_swarm_gate(ctx, commander_agent=task_info["created_by"], target_agent=caller_id)
                res = await controls.hub.claim_task_async(task_id=task_id, agent_id=caller_id, session_key=skey)
            elif action == "claim_next":
                res = await controls.hub.claim_next_task_async(
                    agent_id=caller_id,
                    session_key=skey,
                    parent_task_id=parent_task_id,
                    auto_lock=auto_lock,
                    allow_creator=_allow_creator,
                )
            elif action == "update":
                if not task_id:
                    raise ToolError("task_id is required for hub_task update.")
                controls.hub.require_known_agent(assigned_to)
                if assigned_to and assigned_to != caller_id:
                    _enforce_hub_swarm_gate(ctx, target_agent=assigned_to)
                _scan_task_texts(title, description, summary, artifacts, result, repo_path)
                res = await asyncio.to_thread(
                    controls.hub.update_task,
                    task_id=task_id,
                    agent_id=caller_id,
                    status=status,
                    summary=summary,
                    artifacts=artifacts,
                    assigned_to=assigned_to,
                    result=result,
                    progress=progress,
                )
            elif action == "complete":
                if not task_id:
                    raise ToolError("task_id is required for hub_task complete.")
                _scan_task_texts(title, description, summary, artifacts, result, repo_path)
                res = await asyncio.to_thread(
                    controls.hub.complete_task,
                    task_id=task_id,
                    agent_id=caller_id,
                    status=status or "done",
                    summary=summary,
                    artifacts=artifacts,
                    result=result,
                    auto_retry=auto_retry,
                )
            elif action == "reassign":
                if not task_id:
                    raise ToolError("task_id is required for hub_task reassign.")
                dest_agent = target_agent_id or assigned_to
                controls.hub.require_known_agent(dest_agent)
                if dest_agent and dest_agent != caller_id:
                    _enforce_hub_swarm_gate(ctx, target_agent=dest_agent)
                _scan_task_texts(title, description, summary, artifacts, result, repo_path)
                res = await asyncio.to_thread(
                    controls.hub.reassign_task,
                    task_id=task_id,
                    agent_id=caller_id,
                    target_agent_id=dest_agent,
                    reason=summary or "",
                )
            elif action == "summarize":
                res = await asyncio.to_thread(
                    controls.hub.summarize_tasks,
                    parent_task_id=parent_task_id or task_id,
                    task_ids=task_ids, viewer=caller_id,
                )
            elif action in {"pause_swarm", "resume_swarm"}:
                res = await asyncio.to_thread(
                    controls.hub.set_agent_swarm_paused, action == "pause_swarm",
                    agent_id=caller_id, session_key=skey, verify=coordination_verifier(ctx),
                )
                res["coordination"] = coordination_public_summary(ctx, res["coordination"])
            elif action == "swarm_status":
                coord = await asyncio.to_thread(controls.hub.summary)
                res = {"ok": True, "coordination": coordination_public_summary(ctx, coord)}
            elif action == "cancel":
                if not task_id:
                    raise ToolError("task_id is required for hub_task cancel.")
                res = await asyncio.to_thread(
                    controls.hub.cancel_task, task_id=task_id, agent_id=caller_id, summary=summary,
                )
            elif action == "wait":
                if not task_ids:
                    raise ToolError("task_ids is required for hub_task wait.")
                if any(not controls.hub.get_task(task_id=tid, viewer=caller_id).get("ok") for tid in task_ids):
                    raise ToolError("Unknown or unauthorized task.")
                res = await controls.hub.wait_tasks_async(task_ids=task_ids, mode=mode, timeout_s=timeout_s)
                if any(not controls.hub.get_task(task_id=tid, viewer=caller_id).get("ok") for tid in task_ids):
                    raise ToolError("Task visibility changed while waiting.")
            elif action == "cleanup_worktree":
                if not task_id:
                    raise ToolError("task_id is required for hub_task cleanup_worktree.")
                plan = controls.hub.plan_worktree_cleanup(task_id=task_id, agent_id=caller_id, session_key=skey)
                if not plan.get("ok") or not plan.get("needed"):
                    res = plan
                else:
                    await approve_external(ctx, "Clean terminal task worktree", plan["worktree_path"],
                                           f"Task {task_id}; branch {plan['branch_name']}; repository {plan['repo_path']}. "
                                           "Only a clean Git worktree will be removed. Dirty contents are never force-deleted.")
                    res = await controls.hub.cleanup_task_worktree_async(
                        task_id=task_id, agent_id=caller_id, session_key=skey, approval_plan=plan,
                        verify=delegation_verifier(ctx), force=force,
                    )
            else:
                raise ToolError(f"Unsupported hub_task action: {action}")
        except ValueError as error:
            raise ToolError(str(error)) from None
        coordination_verifier(ctx)()
        client = transport_for(ctx) if (
            full_access is not None or state.config.get("require_distinct_client_credentials") is True
        ) else None
        target_label = task_id or ((res.get("task") or {}).get("task_id") if isinstance(res, dict) else None) or "*"
        detail = f"{action}:{target_label}"
        if action in {"pause_swarm", "resume_swarm"}:
            # Stable pseudonymous actor, not the raw transport key or untrusted label.
            actor = sha256((skey + "\0" + caller_id).encode()).hexdigest()[:16]
            detail = f"{action} actor {actor} changed {res.get('changed', False)}"
            if not res.get("ok"):
                detail += " reason swarm_pause_not_owner"
        await asyncio.to_thread(
            state.audit,
            "hub_task", "L3" if action == "cleanup_worktree" else "L0", "success" if res.get("ok") else "denied", 0,
            client_id=client.label if isinstance(client, ClientScope) else None,
            detail=detail,
        )
        return res

    async def approve_external(ctx, name, target, details):
        def check():
            controls.desktop.approve(name, target, details, risk="L3", scope="shell",
                                     require_confirmation=True)
        await desktop_call(ctx, name, "L3", check)

    def delegation_owner(ctx):
        return sha256(coordination_key_for(ctx).encode()).hexdigest()

    def delegation_verifier(ctx):
        transport = transport_for(ctx)
        coord_verify = _COORD_VERIFY.get()
        def verify():
            if coord_verify is not None:
                coord_verify()
            if controls.stopped.is_set() or controls.paused.is_set():
                raise ActionRejected("Delegation cancelled or paused.", code="operation_cancelled")
            if isinstance(transport, ClientScope):
                controls.verify_client(transport)
        return verify

    def delegation_approval(ctx, name):
        loop = asyncio.get_running_loop()
        transport, skey = transport_for(ctx), session_key_for(ctx)
        verify = delegation_verifier(ctx)
        def approve_params(params):
            details = json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            # A formal dialog must display the complete request; no digest-only
            # or truncated prompt approval.
            if len(details) > 1024:
                raise ValueError("Complete delegation approval must fit 1024 characters; shorten the request.")
            def check():
                controls.desktop.approve(name, "Delegation", details, risk="L3", scope="shell",
                                         require_confirmation=True)
            future = asyncio.run_coroutine_threadsafe(
                execute(name, "L3", check, transport=transport, session_key=skey), loop)
            future.result()
            verify()
        return approve_params

    @register()
    @guarded_remote_mutation
    async def hub_dispatch(
        ctx: Context,
        action: Literal["spawn", "status", "list", "logs", "cancel"],
        adapter: Literal["codex", "claude", "agy", "gemini"] | None = None,
        prompt: Annotated[str, Field(min_length=1, max_length=1024)] | None = None,
        task_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        run_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        cwd: Annotated[str, Field(max_length=512)] | None = None,
        timeout_s: Annotated[int, Field(ge=5, le=3600)] = 300,
        offset: Annotated[int, Field(ge=0)] = 0,
        max_bytes: Annotated[int, Field(ge=1, le=131072)] = 16384,
        status: Literal["running", "done", "failed", "canceled", "timed_out"] | None = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        agent_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        worker_agent_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        target_member_key: Annotated[str, Field(min_length=1, max_length=128)] | None = None,
        reroute_policy: Literal["none", "same_kind_other_pool"] = "none",
    ) -> dict[str, Any]:
        _enforce_hub_swarm_gate(ctx)
        skey = coordination_key_for(ctx)
        caller_id = controls.hub.resolve_agent_id(skey, agent_id)
        owner = delegation_owner(ctx)
        try:
            if action == "spawn":
                if not adapter or not prompt:
                    raise ToolError("adapter and prompt are required for hub_dispatch spawn.")
                if worker_agent_id is not None:
                    raise ToolError("Worker Agent identifiers are assigned by the server.")
                if task_id:
                    owned_task = controls.hub.get_task(task_id=task_id, viewer=caller_id).get("task")
                    if not owned_task or caller_id != owned_task["created_by"]:
                        raise ToolError("Unknown or unauthorized dispatch task.")
                spawn_kwargs: dict[str, Any] = {
                    "adapter": adapter,
                    "prompt": prompt,
                    "caller_agent_id": caller_id,
                    "task_id": task_id,
                    "cwd": cwd,
                    "timeout_s": timeout_s,
                    "worker_agent_id": worker_agent_id,
                    "owner": owner,
                    "approve_request": delegation_approval(ctx, "hub_dispatch"),
                }
                _dispatch_route_info: dict[str, Any] | None = None
                if target_member_key or reroute_policy != "none":
                    from .room_bus import get_room_bus
                    from .quota_router import select_spawn_target
                    bus = get_room_bus(controls, state)
                    with bus._tx(write=False) as qconn:
                        env_ov, env_err, _dispatch_route_info = select_spawn_target(
                            qconn,
                            target_member_key or "",
                            adapter,
                            reroute_policy=reroute_policy or "none",
                        )
                    if env_err is not None:
                        return env_err
                    if env_ov:
                        spawn_kwargs["child_env_overrides"] = env_ov
                res = await asyncio.to_thread(controls.dispatcher.spawn, **spawn_kwargs)
                if _dispatch_route_info and isinstance(res, dict):
                    res = dict(res)
                    res["route_info"] = _dispatch_route_info
            elif action == "status":
                if not run_id:
                    raise ToolError("run_id is required for hub_dispatch status.")
                if controls.hub.get_dispatch_run(run_id, owner=owner) is None:
                    raise ToolError("Unknown or unauthorized dispatch run.")
                res = controls.dispatcher.run_status(run_id=run_id)
            elif action == "list":
                res = controls.dispatcher.list_runs(status=status, task_id=task_id, limit=limit, owner=owner)
            elif action == "logs":
                if not run_id:
                    raise ToolError("run_id is required for hub_dispatch logs.")
                if controls.hub.get_dispatch_run(run_id, owner=owner) is None:
                    raise ToolError("Unknown or unauthorized dispatch run.")
                res = controls.dispatcher.read_logs(run_id=run_id, offset=offset, max_bytes=max_bytes)
            elif action == "cancel":
                if not run_id:
                    raise ToolError("run_id is required for hub_dispatch cancel.")
                if controls.hub.get_dispatch_run(run_id, owner=owner) is None:
                    raise ToolError("Unknown or unauthorized dispatch run.")
                res = controls.dispatcher.cancel_run(run_id=run_id)
            else:
                raise ToolError(f"Unsupported hub_dispatch action: {action}")
        except ValueError as error:
            raise ToolError(str(error)) from None
        coordination_verifier(ctx)()
        client = transport_for(ctx) if (
            full_access is not None or state.config.get("require_distinct_client_credentials") is True
        ) else None
        target_label = run_id or (res.get("run_id") if isinstance(res, dict) else None) or adapter or "*"
        await asyncio.to_thread(
            state.audit,
            "hub_dispatch", "L3" if action == "spawn" else "L0", "success" if res.get("ok") else "denied", 0,
            client_id=client.label if isinstance(client, ClientScope) else None,
            detail=f"{action}:{target_label}",
        )
        return res

    @register()
    @guarded_remote_mutation
    async def gemini_subagent(
        ctx: Context,
        action: Literal["enqueue", "status", "list", "wait", "rollback", "halt", "resume"],
        prompt: Annotated[str, Field(min_length=1, max_length=1024)] | None = None,
        account_id: Annotated[str, Field(min_length=1, max_length=64)] = "default",
        backend: Literal["api", "cli"] | None = None,
        model: Annotated[str, Field(min_length=1, max_length=64)] = "gemini-2.5-flash",
        title: Annotated[str, Field(max_length=128)] | None = None,
        run_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        file_edits: list[dict[str, str]] | None = None,
        priority: Annotated[int, Field(ge=-100, le=100)] = 0,
        timeout_s: Annotated[float, Field(ge=0.5, le=600.0)] = 60.0,
        reason: Annotated[str, Field(max_length=256)] | None = None,
    ) -> dict[str, Any]:
        mgr = controls.gemini_subagents
        owner = delegation_owner(ctx)
        try:
            if action == "enqueue":
                if not prompt:
                    raise ToolError("prompt is required for gemini_subagent enqueue.")
                res = await asyncio.to_thread(
                    mgr.enqueue,
                    prompt=prompt,
                    account_id=account_id,
                    backend=backend,
                    model=model,
                    title=title,
                    file_edits=file_edits,
                    priority=priority,
                    owner=owner,
                    approve_request=delegation_approval(ctx, "gemini_subagent"),
                    approve_edits=delegation_approval(ctx, "gemini_subagent additional edits"),
                    verify_owner=delegation_verifier(ctx),
                )
            elif action == "status":
                res = await asyncio.to_thread(mgr.get_run, run_id, owner=owner) if run_id else await asyncio.to_thread(mgr.status, account_id, owner=owner)
            elif action == "list":
                res = await asyncio.to_thread(mgr.status, None, owner=owner)
            elif action == "wait":
                if not run_id:
                    raise ToolError("run_id is required for gemini_subagent wait.")
                res = await asyncio.to_thread(mgr.wait, run_id, timeout_s, owner=owner)
            elif action == "rollback":
                if not run_id:
                    raise ToolError("run_id is required for gemini_subagent rollback.")
                await approve_external(ctx, "gemini_subagent", "rollback", run_id)
                res = await asyncio.to_thread(mgr.rollback, run_id, owner=owner, verify_owner=delegation_verifier(ctx))
            elif action == "halt":
                await approve_external(ctx, "gemini_subagent halt", account_id, reason or "Manual halt")
                res = await asyncio.to_thread(mgr.halt, account_id, reason or "Manual halt")
            elif action == "resume":
                await approve_external(ctx, "gemini_subagent resume", account_id, "Resume account queue")
                res = await asyncio.to_thread(mgr.resume, account_id)
            else:
                raise ToolError(f"Unsupported gemini_subagent action: {action}")
        except ValueError as error:
            raise ToolError(str(error)) from None
        coordination_verifier(ctx)()
        client = transport_for(ctx) if (
            full_access is not None or state.config.get("require_distinct_client_credentials") is True
        ) else None
        target_label = run_id or (res.get("run", {}).get("run_id") if isinstance(res, dict) else None) or account_id
        await asyncio.to_thread(
            state.audit,
            "gemini_subagent", "L3" if action in {"enqueue", "rollback"} else "L0", "success" if res.get("ok") else "denied", 0,
            client_id=client.label if isinstance(client, ClientScope) else None,
            detail=f"{action}:{target_label}",
        )
        return res

    @register()
    async def click_text(
        ctx: Context,
        lease: Token,
        text: DesktopText,
        match: Literal["contains", "exact"] = "contains",
        case_sensitive: bool = False,
        occurrence: Annotated[int, Field(ge=1, le=20)] = 1,
        button: Literal["left", "right", "middle"] = "left",
        clicks: Literal[1, 2] = 1,
        ocr_region: OcrRegion | None = None,
        post_observation: PostObservationInput | None = None,
        need_vision: bool = False,
    ) -> dict[str, Any]:
        receipt = _resolve_post_observation(post_observation, default_mode="uia_delta")
        mode, settle_ms, region = receipt.options()
        return await desktop_call(
            ctx, "click_text", "L2",
            partial(controls.desktop.with_receipt, need_vision=need_vision),
            lease, controls.desktop.click_text,
            (text, match, case_sensitive, occurrence, button, clicks, ocr_region),
            mode, settle_ms, region,
        )

    @register(annotations=readonly)
    async def wait_text(
        ctx: Context,
        lease: Token,
        text: DesktopText,
        match: Literal["contains", "exact"] = "contains",
        state: Literal["appear", "disappear"] = "appear",
        timeout_s: Annotated[float, Field(ge=0.1, le=10.0)] = 5.0,
        poll_ms: Annotated[int, Field(ge=50, le=500)] = 150,
        ocr_region: OcrRegion | None = None,
        case_sensitive: bool = False,
    ) -> dict[str, Any]:
        return await desktop_call(
            ctx, "wait_text", "L0",
            controls.desktop.wait_text,
            lease, text, match, state, timeout_s, poll_ms, ocr_region, case_sensitive,
        )

    @register(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True))
    async def browser_batch(
        ctx: Context,
        steps: Annotated[list[BrowserBatchStepInput], Field(min_length=1, max_length=10)],
        desktop_session: Token | None = None,
        need_vision: bool = False,
        max_text_chars: Annotated[int, Field(ge=200, le=12000)] = 3000,
        mode: Literal["isolated", "cdp_attach"] = "isolated",
        cdp_url: Annotated[str, Field(max_length=256)] = "http://127.0.0.1:9222",
        tab_hint: ShortText | None = None,
    ) -> dict[str, Any]:
        payload = [step.model_dump(exclude_none=True) for step in steps]
        return await desktop_call(
            ctx, "browser_batch", "L2",
            partial(
                controls.browser_session_batch,
                need_vision=need_vision,
                max_text_chars=max_text_chars,
                mode=mode,
                cdp_url=cdp_url,
                tab_hint=tab_hint,
            ),
            desktop_session, payload,
        )

    @register()
    @guarded_remote_mutation
    async def playbook(
        ctx: Context,
        action: Literal["run", "save", "list", "get", "patch_step", "delete"],
        name: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        description: Annotated[str, Field(max_length=240)] = "",
        target: Literal["desktop", "browser"] | None = None,
        window_hint: ShortText | None = None,
        steps_json: JsonStr64K | None = None,
        from_recent: bool = False,
        param_map_json: JsonStr8K | None = None,
        params_json: JsonStr8K = "{}",
        resume_from: Annotated[int, Field(ge=0, le=49)] = 0,
        step_index: Annotated[int, Field(ge=0, le=49)] | None = None,
        step_json: JsonStr8K | None = None,
        lease: Token | None = None,
        desktop_session: Token | None = None,
        wait_mode: Literal["adaptive", "fixed"] = "adaptive",
        need_vision_on_fail: bool = False,
    ) -> dict[str, Any]:
        store = controls.playbooks
        try:
            if action == "list":
                records = await asyncio.to_thread(store.list_playbooks)
                lines = []
                for rec in records:
                    param_names = ",".join(
                        p.get("name", "") for p in (rec.get("params") or ()) if isinstance(p, dict) and p.get("name")
                    ) or "-"
                    desc = str(rec.get("description") or "").replace("|", "/").strip()
                    lines.append(f"{rec['name']}|{rec.get('target', 'desktop')}|{len(rec.get('steps') or ())}|{param_names}|{desc}")
                return {"ok": True, "count": len(lines), "playbooks": lines}

            if not name:
                raise ToolError(f"name is required for playbook action={action!r}.")

            if action == "get":
                return {"ok": True, "playbook": await asyncio.to_thread(store.get, name)}

            if action == "delete":
                out = await asyncio.to_thread(store.delete, name)
                await asyncio.to_thread(state.audit, "playbook", "L2", "success", 0, detail=f"delete:{out['name']}")
                return {"ok": True, **out}

            if action == "save":
                param_defs: list[dict[str, Any]] = []
                resolved_target = target
                resolved_hint = window_hint
                rec_meta: dict[str, Any] = {}
                icon_warnings: list[str] = []
                if from_recent:
                    rec_target, rec_hint, rec_steps, skipped_sensitive, temp_icons = (
                        controls.desktop.trace_buffer.get_recent_for_compile(desktop_session)
                    )
                    rec_meta = controls.desktop.trace_buffer.get_recent_metadata(desktop_session)
                    if not rec_steps:
                        raise ToolError(
                            "No recordable steps in recent session trace"
                            + (" (password steps were redacted/skipped)." if skipped_sensitive else ".")
                        )
                    resolved_target = resolved_target or rec_target
                    resolved_hint = resolved_hint or rec_hint
                    if resolved_target == "desktop" and temp_icons:
                        raw_steps, icon_warnings = await asyncio.to_thread(
                            promote_trace_icons, rec_steps, temp_icons, controls.desktop.visual_anchors,
                        )
                    else:
                        raw_steps = [{k: v for k, v in s.items() if k != "_auto_icon_id"} for s in rec_steps]
                else:
                    if not steps_json:
                        raise ToolError("Supply steps_json or from_recent=true for playbook save.")
                    if resolved_target not in {"desktop", "browser"}:
                        raise ToolError("target ('desktop' or 'browser') is required when saving from steps_json.")
                    try:
                        raw_steps = json.loads(steps_json)
                    except json.JSONDecodeError as err:
                        raise ToolError(f"Invalid steps_json: {err.msg}") from None
                    if not isinstance(raw_steps, list) or not (1 <= len(raw_steps) <= 50):
                        raise ToolError("steps_json must be a JSON array of 1..50 steps.")

                step_model = BatchStepInput if resolved_target == "desktop" else BrowserBatchStepInput
                validated_steps = []
                for step_idx, item in enumerate(raw_steps):
                    try:
                        validated_steps.append(
                            step_model.model_validate(item).model_dump(exclude_none=True, exclude_unset=True)
                        )
                    except ValidationError as item_err:
                        details = "; ".join(
                            f"step[{step_idx}].{'.'.join(str(p) for p in e.get('loc', ())) or 'step'}: {e.get('msg')}"
                            for e in item_err.errors()[:3]
                        )
                        raise ToolError(
                            f"Playbook step validation failed: {details}. "
                            'Expected step schema e.g. [{"action":"click_text","text":"Save"}]'
                        ) from None

                if param_map_json:
                    try:
                        pmap = json.loads(param_map_json)
                    except json.JSONDecodeError as err:
                        raise ToolError(f"Invalid param_map_json: {err.msg}") from None
                    if not isinstance(pmap, dict):
                        raise ToolError("param_map_json must be a JSON object mapping literal -> param_name.")
                    validated_steps, param_defs = compile_steps_with_param_map(validated_steps, pmap)
                else:
                    validated_steps, param_defs = compile_steps_with_param_map(validated_steps, None)

                saved = await asyncio.to_thread(
                    store.save,
                    name=name,
                    target=resolved_target,
                    steps=validated_steps,
                    description=description,
                    window_hint=resolved_hint,
                    params=param_defs,
                    mode=rec_meta.get("mode"),
                    cdp_url=rec_meta.get("cdp_url"),
                    tab_hint=rec_meta.get("tab_hint"),
                )
                await asyncio.to_thread(state.audit, "playbook", "L2", "success", 0, detail=f"save:{saved['name']}")
                out: dict[str, Any] = {"ok": True, "playbook": saved}
                if icon_warnings:
                    out["warnings"] = icon_warnings
                return out

            if action == "patch_step":
                if step_index is None or not step_json:
                    raise ToolError("step_index and step_json are required for playbook patch_step.")
                existing = await asyncio.to_thread(store.get, name)
                try:
                    raw_step = json.loads(step_json)
                except json.JSONDecodeError as err:
                    raise ToolError(f"Invalid step_json: {err.msg}") from None
                step_model = BatchStepInput if existing.get("target") == "desktop" else BrowserBatchStepInput
                validated = step_model.model_validate(raw_step).model_dump(exclude_none=True, exclude_unset=True)
                updated = await asyncio.to_thread(store.patch_step, name, step_index, validated)
                await asyncio.to_thread(
                    state.audit, "playbook", "L2", "success", 0, detail=f"patch_step:{updated['name']}:{step_index}",
                )
                return {"ok": True, "playbook": updated}

            # action == "run"
            if controls.stopped.is_set():
                raise ToolError("Emergency stop is active.")
            record = await asyncio.to_thread(store.get, name)
            total_steps = len(record.get("steps") or ())
            if not (0 <= resume_from < total_steps):
                raise PlaybookError(
                    f"resume_from {resume_from} out of range (0..{total_steps - 1}).",
                    code="PLAYBOOK_INVALID_RESUME_INDEX",
                )
            try:
                run_params = json.loads(params_json) if params_json.strip() else {}
            except json.JSONDecodeError as err:
                raise ToolError(f"Invalid params_json: {err.msg}") from None
            if not isinstance(run_params, dict):
                raise ToolError("params_json must decode to a JSON object.")

            rendered_steps, rendered_hint = render_playbook_steps(record, run_params)
            slice_steps = rendered_steps[resume_from:]
            started_clock = time.perf_counter()

            if record.get("target") == "browser":
                browser_res = await desktop_call(
                    ctx, "playbook", "L2",
                    partial(
                        controls.browser_session_batch,
                        need_vision=False,
                        max_steps=50,
                        record_trace=False,
                        mode=record.get("mode", "isolated"),
                        cdp_url=record.get("cdp_url", "http://127.0.0.1:9222"),
                        tab_hint=record.get("tab_hint"),
                    ),
                    desktop_session, slice_steps,
                )
                elapsed_ms = round((time.perf_counter() - started_clock) * 1000, 1)
                ok = bool(browser_res.get("ok"))
                await asyncio.to_thread(store.record_run_stats, record["name"], success=ok, elapsed_ms=elapsed_ms)
                if not ok:
                    local_idx = int(browser_res.get("stopped_at_index") or 0)
                    global_idx = resume_from + local_idx
                    stop_info = browser_res.get("stop_reason") or {}
                    stop_code = stop_info.get("code")
                    if stop_code == "emergency_stop" or controls.stopped.is_set():
                        return playbook_result({
                            "ok": False,
                            "playbook": record["name"],
                            "aborted": True,
                            "stop_reason": "emergency_stop",
                            "elapsed_ms": elapsed_ms,
                        })
                    if need_vision_on_fail and not browser_res.get("image_base64"):
                        vision_res = await desktop_call(
                            ctx, "playbook", "L0",
                            partial(
                                controls.browser_session_batch,
                                need_vision=True,
                                max_steps=1,
                                record_trace=False,
                                mode=record.get("mode", "isolated"),
                                cdp_url=record.get("cdp_url", "http://127.0.0.1:9222"),
                                tab_hint=record.get("tab_hint"),
                            ),
                            browser_res.get("desktop_session"), [{"action": "extract"}],
                        )
                        if vision_res.get("image_base64"):
                            browser_res["image_base64"] = vision_res["image_base64"]
                            browser_res["image_format"] = vision_res.get("image_format", "webp")
                            browser_res["vision_fallback"] = True
                            browser_res["vision_fallback_reason"] = "need_vision_on_fail"
                    return playbook_result({
                        "ok": False,
                        "playbook": record["name"],
                        "desktop_session": browser_res.get("desktop_session"),
                        "completed_steps": len(browser_res.get("completed_steps") or ()),
                        "total_steps": total_steps,
                        "elapsed_ms": elapsed_ms,
                        "heal_context": {
                            "playbook": record["name"],
                            "failed_step_index": global_idx,
                            "failed_step": rendered_steps[global_idx],
                            "completed_steps": resume_from + len(browser_res.get("completed_steps") or ()),
                            "stop_reason": stop_info,
                            "resume_hint": f"Patch step {global_idx} via playbook(action='patch_step') and resume with resume_from={global_idx}.",
                        },
                        "final_observation": {
                            "dom_dsl": browser_res.get("dom_dsl", ""),
                            **({
                                "image_base64": browser_res["image_base64"],
                                "image_format": browser_res.get("image_format", "webp"),
                                "vision_fallback": True,
                                "vision_fallback_reason": browser_res.get("vision_fallback_reason", "weak_dom"),
                            } if browser_res.get("image_base64") else {"vision_fallback": False}),
                        },
                    })
                return playbook_result({
                    "ok": True,
                    "playbook": record["name"],
                    "desktop_session": browser_res.get("desktop_session"),
                    "completed_steps": total_steps,
                    "total_steps": total_steps,
                    "elapsed_ms": elapsed_ms,
                    "final_observation": {"dom_dsl": browser_res.get("dom_dsl", "")},
                })

            # target == "desktop"
            active_lease = lease
            active_session = desktop_session
            if not active_lease:
                if not rendered_hint:
                    raise ToolError("Supply lease or configure window_hint on the desktop playbook.")
                selected = await desktop_call(
                    ctx, "playbook", "L2",
                    controls.desktop.select_and_observe,
                    active_session, "match", rendered_hint, False, "exclusive",
                )
                active_lease = selected["lease"]
                active_session = selected["desktop_session"]

            step_models = [BatchStepInput.model_validate(item) for item in slice_steps]
            prepared = _prepare_desktop_batch_steps(step_models, None)
            desktop_res = await desktop_call(
                ctx, "playbook", "L2",
                partial(controls.desktop.with_receipt, need_vision=False, full_tree=False,
                        wait_mode=wait_mode, include_screenshot=False),
                active_lease, partial(run_batch, controls.desktop, wait_mode=wait_mode),
                (prepared,), "uia_delta", 300, None,
            )
            elapsed_ms = round((time.perf_counter() - started_clock) * 1000, 1)
            failed_local = desktop_res.get("failed_index")
            ok = failed_local is None
            await asyncio.to_thread(store.record_run_stats, record["name"], success=ok, elapsed_ms=elapsed_ms)

            post_obs = desktop_res.get("post_observation") or {}
            if not ok:
                global_idx = resume_from + int(failed_local)
                stop_code = desktop_res.get("stop_reason")
                if stop_code == "emergency_stop" or controls.stopped.is_set():
                    return playbook_result({
                        "ok": False,
                        "playbook": record["name"],
                        "aborted": True,
                        "stop_reason": "emergency_stop",
                        "elapsed_ms": elapsed_ms,
                    })
                if need_vision_on_fail and not post_obs.get("image_base64"):
                    try:
                        compact_obs = await desktop_call(
                            ctx, "playbook", "L0",
                            controls.desktop._read_compact_receipt,
                            active_lease,
                        )
                        if compact_obs.get("status") == "ok":
                            compact_obs["vision_fallback"] = True
                            compact_obs["vision_fallback_reason"] = "need_vision_on_fail"
                            post_obs = {**post_obs, **compact_obs}
                    except Exception:
                        pass
                return playbook_result({
                    "ok": False,
                    "playbook": record["name"],
                    "lease": active_lease,
                    "desktop_session": active_session,
                    "completed_steps": resume_from + len(desktop_res.get("completed_steps") or ()),
                    "total_steps": total_steps,
                    "elapsed_ms": elapsed_ms,
                    "heal_context": {
                        "playbook": record["name"],
                        "failed_step_index": global_idx,
                        "failed_step": rendered_steps[global_idx],
                        "completed_steps": resume_from + len(desktop_res.get("completed_steps") or ()),
                        "stop_reason": desktop_res.get("failure") or {"code": stop_code},
                        "resume_hint": f"Patch step {global_idx} via playbook(action='patch_step') and resume with resume_from={global_idx}.",
                    },
                    "final_observation": post_obs,
                })

            return playbook_result({
                "ok": True,
                "playbook": record["name"],
                "lease": active_lease,
                "desktop_session": active_session,
                "completed_steps": total_steps,
                "total_steps": total_steps,
                "elapsed_ms": elapsed_ms,
                "wait_mode": wait_mode,
                "final_observation": post_obs,
            })
        except PlaybookError as err:
            raise ToolError(f"[{err.code}] {err}") from None
        except ValidationError as err:
            details = "; ".join(
                f"{'.'.join(str(p) for p in e.get('loc', ())) or 'step'}: {e.get('msg')}"
                for e in err.errors()[:3]
            ) or str(err)
            raise ToolError(
                f"Playbook step validation failed: {details}. "
                'Expected step schema e.g. [{"action":"click_text","text":"Save"}]'
            ) from None

    _validator_cache: dict[str, Any] = {}
    _sig_cache: dict[str, str] = {}

    def _one_line_signature(fn_name: str, fn: Any) -> str:
        cached = _sig_cache.get(fn_name)
        if cached is not None:
            return cached
        sig = inspect.signature(fn)
        parts: list[str] = []
        for pname, param in sig.parameters.items():
            if pname == "ctx":
                continue
            ann = param.annotation
            origin = getattr(ann, "__origin__", None)
            if origin is Literal:
                choices = "|".join(str(x) for x in getattr(ann, "__args__", ()))
                label = f"{pname}: {choices}" if param.default is inspect.Parameter.empty else f"{pname}?: {choices}"
            else:
                label = pname if param.default is inspect.Parameter.empty else f"{pname}?"
            parts.append(label)
            if len(parts) >= 8:
                parts.append("…")
                break
        line = f"{fn_name}({', '.join(parts)})"
        _sig_cache[fn_name] = line
        return line

    def _get_arg_validator(fn_name: str, fn: Any):
        model = _validator_cache.get(fn_name)
        if model is not None:
            return model
        sig = inspect.signature(fn)
        fields: dict[str, Any] = {}
        for pname, param in sig.parameters.items():
            if pname == "ctx":
                continue
            ann = Any if param.annotation is inspect.Parameter.empty else param.annotation
            default = ... if param.default is inspect.Parameter.empty else param.default
            fields[pname] = (ann, default)
        model = create_model(f"Ext_{fn_name}", __config__=ConfigDict(extra="forbid"), **fields)
        _validator_cache[fn_name] = model
        return model

    from .room_tools import register_room_mcp_tools
    register_room_mcp_tools(register, mcp=mcp, controls=controls, state=state, full_access=full_access, identity_fn=_interop_identity, ingress_var=_INTEROP_INGRESS, oauth_client_id_var=_OAUTH_CLIENT_ID)

    @register(structured_output=False)
    async def call_extended_tool(
        ctx: Context,
        tool_name: Annotated[str, Field(min_length=1, max_length=64)],
        arguments_json: JsonStr32K = "{}",
    ) -> list:
        target = tool_name.strip()
        if target == "call_extended_tool":
            raise ToolError("Recursive invocation of call_extended_tool is forbidden.")
        entry = _all_handlers.get(target)
        if entry is not None and not enabled(target, folded=True):
            raise ToolError(f"Extended tool {target!r} is disabled by the current profile, features or mode.")
        if entry is None:
            candidates = sorted(k for k in _all_handlers.keys() if k != "call_extended_tool" and enabled(k, folded=True))
            matches = difflib.get_close_matches(target, candidates, n=4, cutoff=0.35)
            hint = f" Similar tools: {', '.join(matches)}" if matches else ""
            raise ToolError(f"Unknown extended tool {target!r}.{hint}")
        fn, takes_ctx = entry
        sig_line = _one_line_signature(target, fn)
        try:
            raw_args = json.loads(arguments_json) if arguments_json.strip() else {}
        except json.JSONDecodeError as err:
            raise ToolError(f"Invalid arguments_json ({err.msg}). Signature: {sig_line}") from None
        if not isinstance(raw_args, dict):
            raise ToolError(f"arguments_json must decode to a JSON object. Signature: {sig_line}")
        validator = _get_arg_validator(target, fn)
        try:
            parsed = validator.model_validate(raw_args)
        except ValidationError as err:
            first_msg = err.errors()[0]["msg"] if err.errors() else str(err)
            raise ToolError(f"Invalid arguments for {target}: {first_msg}. Signature: {sig_line}") from None
        kwargs = {pname: getattr(parsed, pname) for pname in parsed.model_fields_set}

        if controls.stopped.is_set() and target not in {"get_status", "get_audit_log", "emergency_stop"}:
            await asyncio.to_thread(state.audit, target, "L0", "denied", 0, detail="emergency_stop:via_extended")
            raise ToolError("Emergency stop is active.")

        try:
            result = await fn(ctx, **kwargs) if takes_ctx else await fn(**kwargs)
        except TypeError as err:
            raise ToolError(f"Argument mismatch for {target}: {err}. Signature: {sig_line}") from None
        except ToolError as err:
            msg = str(err)
            if "Signature:" not in msg and any(tok in msg.lower() for tok in ("required", "supply", "missing")):
                raise ToolError(f"{msg} Signature: {sig_line}") from None
            raise

        if target in {"get_status", "get_audit_log"}:
            client = transport_for(ctx) if (
                full_access is not None or state.config.get("require_distinct_client_credentials") is True
            ) else None
            await asyncio.to_thread(
                state.audit,
                target, "L0", "success", 0,
                client_id=client.label if isinstance(client, ClientScope) else None,
                detail="via:call_extended_tool",
            )

        if isinstance(result, (list, CallToolResult)):
            return result
        return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]

    profile.verify_registration()
    return mcp, profile, enabled


def create_stdio_server(state: LocalState, controls: Controls) -> MCPServer:
    """Build an MCPServer configured for local stdio transport."""
    mcp, _, _ = _build_mcp_server(state, controls, is_stdio=True)
    return mcp


async def _mcp_emergency_stop_receipt(controls, state, coordination_summary, *, remote_principal=None) -> dict[str, Any]:
    if remote_principal is not None:
        # Only this admitted request may return its own safe-action receipt
        # after the stop it initiated revokes remote admission.
        controls.latch_remote_stop(remote_principal)
        marker = _REMOTE_STOP_RECEIPT.get()
        if marker is not None:
            marker["authorized"] = True
    else:
        controls.latch_stop()
    receipt = await asyncio.shield(asyncio.to_thread(controls.stop))
    if receipt.get("in_progress") is True:
        pending = {"stopped": receipt["local_stopped"], **receipt, "audit_confirmed": False, "audit_deferred": True}
        if remote_principal is None:
            pending["coordination"] = None
        return pending
    try:
        state.audit("emergency_stop", "L0", "success" if receipt["ok"] else "error", 0)
        receipt["audit_confirmed"] = True
    except Exception:
        receipt["audit_confirmed"] = False
        receipt["ok"] = False
    if remote_principal is not None:
        # The epoch exception grants only the Stop receipt, not access to
        # coordination or any other protected state after revocation.
        return {"stopped": receipt["local_stopped"], **receipt}
    try:
        coordination = coordination_summary()
    except Exception:
        coordination = None
        receipt["ok"] = False
    return {"stopped": receipt["local_stopped"], **receipt, "coordination": coordination}


def _admin_emergency_stop_receipt(controls, state) -> dict[str, Any]:
    # Controls.stop owns all mutating cleanup; duplicate admin calls cannot
    # repeat process termination or lock deletion while another call runs.
    receipt = controls.stop()
    if receipt.get("in_progress") is True:
        return {**receipt, "emergency_stopped": receipt["local_stopped"],
                "audit_confirmed": False, "audit_deferred": True,
                "coordination": None, "tunnel_extension": None}
    coord = extension = None
    try:
        coord = controls.hub.summary()
        extension = controls.tunnel_extension_status()
    except Exception:
        receipt["ok"] = False
    try:
        state.audit("hub_emergency_stop", "L0", "success" if receipt["ok"] else "error", 0,
                    detail=f"released={receipt['released']},canceled={receipt['canceled']}")
        receipt["audit_confirmed"] = True
    except Exception:
        receipt["audit_confirmed"] = False
        receipt["ok"] = False
    return {
        **receipt,
        "emergency_stopped": receipt["local_stopped"],
        "coordination": coord,
        "tunnel_extension": extension,
    }


def _admin_token_action(full_access_tokens, action: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if full_access_tokens is None:
        return 404, {"ok": False, "error": "tokens_not_enabled"}
    if action == "status":
        return 200, {"ok": True, "full_access_tokens": full_access_tokens.status()}
    if action == "rotate":
        req_scope = str(body.get("scope") or "both").strip()
        if req_scope not in {"local_http", "public_tunnel", "both"}:
            return 400, {"ok": False, "error": "invalid_scope"}
        return 200, {"ok": True, "full_access_tokens": full_access_tokens.rotate(req_scope)}
    if action == "revoke":
        req_scope = str(body.get("scope") or "both").strip()
        if req_scope not in {"local_http", "public_tunnel", "both"}:
            return 400, {"ok": False, "error": "invalid_scope"}
        return 200, {"ok": True, "full_access_tokens": full_access_tokens.revoke(req_scope)}
    if action in {"remote-switch", "remote-switch-cas"}:
        try:
            expectation = {}
            if action == "remote-switch-cas" and body.get("enabled") is True:
                if "expected_generation" not in body or "expected_allowed" not in body:
                    raise ValueError("missing_remote_expectation")
                expectation = {"expected_generation": body["expected_generation"],
                               "expected_allowed": body["expected_allowed"]}
            snapshot = full_access_tokens.set_remote_switch(
                body.get("enabled", False), auto_close_hours=body.get("auto_close_hours"),
                confirm_permanent=body.get("confirm_permanent") is True, **expectation,
            )
        except RemoteSwitchConflict:
            return 409, {"ok": False, "error": "remote_switch_changed"}
        except (ValueError, TypeError, OverflowError):
            return 400, {"ok": False, "error": "invalid_remote_switch_or_permanent_confirmation"}
        return 200, {"ok": True, "full_access_tokens": snapshot}
    return 404, {"ok": False, "error": "unknown_action"}


def create_app(
    state: LocalState,
    controls: Controls,
    *,
    port: int,
    private_tab_bridge=None,
    public_url: str | None = None,
    oauth_on_pending_code=None,
    oauth_cimd_fetcher=None,
    oauth_clients_path: Path | None = None,
    oauth_access_tokens_path: Path | None = None,
    hub_local_token: str | None = None,
    full_access_tokens=None,
):
    # The same scoped credential store is checked at HTTP dispatch and at the desktop/tool boundary.
    controls.full_access_tokens = full_access_tokens
    mcp, profile, enabled = _build_mcp_server(
        state,
        controls,
        port=port,
        private_tab_bridge=private_tab_bridge,
        is_stdio=False,
    )
    full_access = controls.full_access
    hosts = [f"{ENDPOINT.bind_host}:{port}"]
    origins = [f"http://{host}" for host in hosts] + state.list_setting("allowed_origins")
    if any("*" in origin or not origin.startswith(("https://", "http://")) for origin in origins):
        raise ValueError("allowed_origins requires exact HTTP or HTTPS origins")
    security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)
    # The Google proxy opens multiple HTTP sessions during one desktop task.
    # Keep their connections in a separate pool with the same idle lifetime.
    body_limit = 6 * TEXT_BYTES + 16384 if full_access is not None else 65536
    google_transport = mcp.streamable_http_app(
        transport_security=security, max_sessions=32, session_idle_timeout=MCP_TRANSPORT_IDLE_SECONDS,
        max_request_body_size=body_limit,
    )
    transport = mcp.streamable_http_app(
        transport_security=security, max_sessions=8, session_idle_timeout=MCP_TRANSPORT_IDLE_SECONDS,
        max_request_body_size=body_limit,
    )
    trace = state.trace_transport if state.config.get("trace_mcp_transport") is True else None
    traced_tools = {name for name in profile.catalog if enabled(name)} if trace is not None else set()
    if full_access is not None and trace is not None:
        traced_tools.update(("begin_desktop_session", "shell_run", "filesystem"))
    if public_url is None:
        migrate_legacy_public_url_env(state_config=dict(state.config))
    resolved_public_url = resolve_public_mcp_url(explicit_url=public_url, state=state, port=port)
    # Safe-mode refresh tokens always persist. Full Access persistence is
    # the user's choice (console toggle, env, or config) and defaults off:
    # the credential it renews is far more powerful. When on, tokens are
    # DPAPI-encrypted in a separate file, mode-checked on redemption, live
    # 7 days instead of 30, and are revoked by the emergency stop below.
    # The console always passes the env var for its launches, so when it is
    # present it decides; config only applies to command-line launches.
    _persist_env = os.environ.get("GEMINI_MCP_PERSIST_FULL_TOKENS")
    persist_full_tokens = (
        _persist_env.strip().lower() in {"1", "true", "yes"}
        if _persist_env is not None
        else state.config.get("persist_full_access_tokens") is True
    )
    oauth = OAuthServer(
        OAuthEndpoints.from_public_url(resolved_public_url),
        state=state,
        access_mode="full" if full_access is not None else "safe",
        persist_tokens=(full_access is None or persist_full_tokens),
        persist_access_tokens=(full_access is None or persist_full_tokens),
        clients_path=oauth_clients_path,
        access_tokens_path=oauth_access_tokens_path,
        # Full Access state folders are per-instance (random suffix), so
        # refresh tokens must live in the stable parent directory or every
        # restart would look in a fresh folder and force re-linking.
        refresh_tokens_path=(
            state.folder.parent / "oauth-refresh-full.dpapi" if full_access is not None else None
        ),
        cimd_fetcher=oauth_cimd_fetcher,
        on_pending_code=oauth_on_pending_code,
        stop_check=controls.stopped.is_set,
    )
    if full_access is None:
        controls.add_emergency_stop_listener(oauth.stop_issuance)
    if full_access is not None:
        controls.full_access_oauth = oauth
        # Esc hotkey and the admin endpoint both end in controls.stop();
        # persisted Full Access credentials must not survive either.
        controls.add_emergency_durable_listener("oauth_revoke", oauth.revoke_all_sessions)
        if full_access_tokens is not None:
            controls.add_emergency_durable_listener("remote_close", full_access_tokens.emergency_close)
        if not persist_full_tokens:
            # Setting switched off: remove anything stored while it was on.
            oauth.purge_persisted_refresh_tokens()
            oauth.purge_persisted_full_access_tokens()
    def admin_status() -> dict[str, Any]:
        interop_snap = controls.interop.admin_snapshot()
        tok_status: dict[str, Any] | None = None
        tok_error = False
        if full_access_tokens is not None:
            try:
                tok_status = full_access_tokens.status()
            except TokenStorageError:
                tok_error = True
        full_shared_bearer = False
        if full_access is not None:
            if full_access_tokens is None:
                full_shared_bearer = True
            else:
                full_shared_bearer = any(
                    isinstance(n, dict)
                    and not n.get("is_stale")
                    and not (
                        n.get("auth_scope_summary") == "antigravity"
                        or str(n.get("auth_scope_summary") or "").startswith("instance:")
                    )
                    for n in interop_snap.get("nodes", [])
                )
        interop_snap["shared_bearer_single_client"] = bool(
            (full_access is None and state.config.get("require_distinct_client_credentials") is not True)
            or full_shared_bearer
        )
        payload: dict[str, Any] = {
            "ok": True,
            "pid": os.getpid(),
            "version": VERSION,
            "access_mode": "full" if full_access is not None else "safe",
            "control_activity": controls.activity(),
            "coordination": controls.hub.summary(),
            "interop": interop_snap,
            "tunnel_extension": controls.tunnel_extension_status(),
            "custom_domain": load_custom_domain_config(),
            "oauth_authorization": oauth.authorization_progress(),
            "emergency_stop_receipt": controls.emergency_stop_receipt() if controls.stopped.is_set() else None,
            **_emergency_key_fields(state, controls, full_access),
        }
        if full_access_tokens is not None:
            if tok_error:
                payload["full_access_tokens"] = {"token_storage_error": "token_storage_unavailable"}
            elif tok_status is not None:
                payload["full_access_tokens"] = tok_status
        return payload

    def admin_tokens(action: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            return _admin_token_action(full_access_tokens, action, body)
        except TokenStorageError:
            # Do not report a successful mutation after incomplete durable storage.
            return 503, {"ok": False, "error": "token_storage_unavailable"}

    def admin_release_locks() -> dict[str, Any]:
        released = controls.hub.release_all_locks()
        state.audit("hub_release_all_locks", "L0", "success", 0, detail=f"released={released}")
        return {"ok": True, "released": released, "coordination": controls.hub.summary()}

    def admin_cancel_dispatches() -> dict[str, Any]:
        canceled = controls.dispatcher.stop_all(reason="admin_cancel_all")
        state.audit("hub_cancel_all_dispatches", "L0", "success", 0, detail=f"canceled={canceled}")
        return {"ok": True, "canceled": canceled, "coordination": controls.hub.summary()}

    def admin_swarm_pause(paused: bool) -> dict[str, Any]:
        coord = controls.hub.set_swarm_paused(paused)
        state.audit("hub_swarm_pause" if paused else "hub_swarm_resume", "L0", "success", 0, detail=f"paused {paused}")
        return {"ok": True, "swarm_paused": paused, "coordination": coord}

    def admin_interop(subpath: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            if subpath == "matrix/preset":
                return 200, {"ok": True, "interop": controls.interop.change_matrix(body)}
            if subpath == "matrix":
                if body.get("level") == "delegate" and type(body.get("revision")) is not int:
                    return 409, {"error": "MATRIX_STALE"}
                snap = controls.interop.set_matrix_entry(
                    str(body.get("commander_fp") or ""),
                    str(body.get("target_fp") or ""),
                    str(body.get("level") or "off"),
                    risk_acknowledged=body.get("risk_acknowledged") is True,
                    revision=body.get("revision"),
                    approved_by="local_user",
                )
                return 200, {"ok": True, "interop": snap}
            if subpath == "matrix/disable-all":
                return 200, controls.interop.disable_all_matrix(approved_by="local_user")
            if subpath == "node/prune":
                return 200, {"ok": True, "interop": controls.interop.prune_stale_node(str(body.get("fingerprint") or body.get("fp") or ""))}
            if subpath == "limits":
                snap = controls.interop.update_limits(
                    max_delegation_depth=body.get("max_delegation_depth"),
                    max_chain_messages=body.get("max_chain_messages"),
                    max_delegations_per_hour=body.get("max_delegations_per_hour"),
                    default_timeout_s=body.get("default_timeout_s"),
                    allow_remote_interop=body.get("allow_remote_interop") if "allow_remote_interop" in body else None,
                    default_context_rounds=body.get("default_context_rounds"),
                )
                return 200, {"ok": True, "interop": snap}
            if subpath == "session/create":
                raw_parts = body.get("participants")
                participants = [str(p) for p in raw_parts] if isinstance(raw_parts, list) else None
                return 200, controls.interop.create_session(
                    title=str(body.get("title") or ""),
                    participants=participants,
                    context_rounds=body.get("context_rounds"),
                    actor="local_user",
                )
            if subpath == "session/archive":
                cid = str(body.get("chain_id") or "").strip()
                archived = body.get("archived") is not False
                return 200, controls.interop.archive_session(cid, archived=archived, actor="local_user")
            if subpath == "session/read":
                cid = str(body.get("chain_id") or "").strip()
                return 200, controls.interop.mark_session_read(cid)
            if subpath == "session/settings":
                cid = str(body.get("chain_id") or "").strip()
                clear_ctx = body.get("clear_context_rounds") is True
                return 200, controls.interop.update_session_settings(
                    cid,
                    title=str(body["title"]) if "title" in body and body["title"] is not None else None,
                    context_rounds=body.get("context_rounds") if "context_rounds" in body and body["context_rounds"] is not None else None,
                    clear_context_rounds=clear_ctx,
                    actor="local_user",
                )
            if subpath == "session/cancel-queued":
                cid = str(body.get("chain_id") or "").strip()
                return 200, controls.interop.cancel_session_queued(cid, actor="local_user")
            if subpath == "swarm-toggle":
                snap = controls.interop.set_swarm_enabled(body.get("enabled") is True)
                return 200, {"ok": True, "interop": snap}
            if subpath == "chain/pause":
                cid = str(body.get("chain_id") or "").strip() or None
                return 200, controls.interop.pause_chain(chain_id=cid, paused=True, actor="local_user")
            if subpath == "chain/resume":
                cid = str(body.get("chain_id") or "").strip() or None
                return 200, controls.interop.pause_chain(chain_id=cid, paused=False, actor="local_user")
            if subpath == "message/cancel":
                msg_id = str(body.get("message_id") or "").strip()
                res = controls.interop.cancel_message("local_user", msg_id, is_local_admin=True)
                return 200, {**res, "interop": controls.interop.admin_snapshot()}
            if subpath == "interject":
                return 200, controls.interop.user_interject(
                    str(body.get("text") or ""),
                    chain_id=str(body.get("chain_id") or "").strip() or None,
                    to_fp=str(body.get("to_fp") or "").strip() or None,
                )
            if subpath == "mark-read":
                snap = controls.interop.mark_node_read(str(body.get("fingerprint") or ""))
                return 200, {"ok": True, "interop": snap}
            if subpath.startswith("room/"):
                from .room_admin import room_admin_dispatch
                st_r, pay_r = room_admin_dispatch(subpath, body, controls=controls, state=state, oauth=oauth)
                if gate is not None and subpath in (
                    "room/remote-oauth-consent",
                    "room/remote-principal/bind",
                    "room/remote-principal/revoke",
                ):
                    gate.invalidate_remote_principal_cache()
                return st_r, pay_r
            return 404, {"ok": False, "error": "unknown_interop_action"}
        except InteropError as err:
            return 400, err.to_dict()

    def admin_emergency_stop() -> dict[str, Any]:
        return _admin_emergency_stop_receipt(controls, state)

    gate: BearerGate | None = None

    def admin_public_url(normalized: str | None) -> dict[str, Any]:
        if gate is not None:
            gate.set_active_public_url(normalized)
        ext_status = controls.set_active_public_url(normalized)
        state.audit("hub_public_url_update", "L0", "success", 0, detail=f"public_url={normalized or 'standard'}")
        return {"ok": True, "tunnel_extension": ext_status}

    def admin_tunnel_extension(action: str, keep_config: bool = False) -> tuple[int, dict[str, Any]]:
        if action == "status":
            return 200, {
                "ok": True,
                "tunnel_extension": controls.tunnel_extension_status(),
                "config": load_tunnel_extension_config(),
                "remote_allowed": full_access_tokens is None or full_access_tokens.is_remote_allowed()[0],
                "emergency_stopped": bool(controls.hub.summary().get("emergency_stopped")),
            }
        if action == "preflight":
            check = controls.tailscale_funnel.preflight()
            return 200, {
                "ok": check.ok,
                "preflight": check.to_dict(),
                "tunnel_extension": controls.tunnel_extension_status(),
            }
        if action in {"start", "fallback-start"}:
            automatic = action == "fallback-start"
            if automatic:
                from .tunnel_network import fallback_enabled
                if not fallback_enabled():
                    return 403, {"ok": False, "error": "fallback-disabled"}
                if controls.hub.summary().get("emergency_stopped"):
                    return 403, {"ok": False, "error": "emergency-stopped"}
                if full_access_tokens is not None and not full_access_tokens.is_remote_allowed()[0]:
                    return 403, {"ok": False, "error": "remote-disabled"}
                existing = controls.tunnel_extension_status()
                if existing.get("funnel_running"):
                    # Reuse, never take ownership of or replace a manual Funnel.
                    return 200, {"ok": True, "tunnel_extension": existing}
            check = controls.tailscale_funnel.preflight()
            if not check.ok or not check.public_base_url:
                state.audit("hub_tunnel_extension_start", "L0", "denied", 0, detail=check.code)
                return 400, {
                    "ok": False,
                    "error": check.code,
                    "preflight": check.to_dict(),
                    "tunnel_extension": controls.tunnel_extension_status(),
                }
            cfg = load_tunnel_extension_config()
            https_port = 443 if automatic else int(cfg.get("tailscale_funnel", {}).get("port", 443) or 443)
            if automatic and not controls.tailscale_funnel.can_start_automatic():
                state.audit("hub_tunnel_fallback_start", "L0", "denied", 0, detail="funnel-busy")
                return 409, {"ok": False, "error": "funnel-busy"}
            try:
                controls.tailscale_funnel.start(
                    port,
                    https_port=https_port,
                    public_base_url=check.public_base_url,
                    on_public_url=lambda u: controls.set_active_public_url(u, from_funnel=bool(u)),
                )
            except Exception as exc:
                if automatic:
                    state.audit("hub_tunnel_fallback_start", "L0", "failed", 0, detail="funnel-failed")
                    return 500, {"ok": False, "error": "funnel-failed"}
                state.audit("hub_tunnel_extension_start", "L0", "failed", 0, detail=str(exc))
                return 500, {
                    "ok": False,
                    "error": str(exc),
                    "preflight": check.to_dict(),
                    "tunnel_extension": controls.tunnel_extension_status(),
                }
            controls._fallback_funnel_owned = automatic
            if automatic:
                # Recheck policy after preflight/start, which may have taken seconds.
                if controls.hub.summary().get("emergency_stopped") or (full_access_tokens is not None and not full_access_tokens.is_remote_allowed()[0]):
                    controls.tailscale_funnel.stop(on_public_url=controls.set_active_public_url)
                    return 403, {"ok": False, "error": "remote-disabled"}
                state.audit("hub_tunnel_fallback_start", "L0", "success", 0, detail="transient")
                return 200, {"ok": True, "tunnel_extension": controls.tunnel_extension_status()}
            saved = save_tunnel_extension_config({
                "mode": "tailscale_funnel",
                "tailscale_funnel": {"enabled": True, "port": https_port},
            })
            state.audit("hub_tunnel_extension_start", "L0", "success", 0, detail=check.public_base_url)
            return 200, {
                "ok": True,
                "preflight": check.to_dict(),
                "config": saved,
                "tunnel_extension": controls.tunnel_extension_status(),
            }
        if action == "fallback-stop":
            # A launcher must never stop a manually enabled/upgraded Funnel.
            if controls._fallback_funnel_owned:
                controls.tailscale_funnel.stop(on_public_url=controls.set_active_public_url)
                state.audit("hub_tunnel_fallback_stop", "L0", "success", 0)
            return 200, {"ok": True, "tunnel_extension": controls.tunnel_extension_status()}
        if action == "stop":
            controls.tailscale_funnel.stop(on_public_url=controls.set_active_public_url)
            if keep_config:
                saved = load_tunnel_extension_config()
            else:
                cfg = load_tunnel_extension_config()
                https_port = int(cfg.get("tailscale_funnel", {}).get("port", 443) or 443)
                saved = save_tunnel_extension_config({
                    "mode": "standard",
                    "tailscale_funnel": {"enabled": False, "port": https_port},
                })
            state.audit("hub_tunnel_extension_stop", "L0", "success", 0)
            return 200, {
                "ok": True,
                "config": saved,
                "tunnel_extension": controls.tunnel_extension_status(),
            }
        return 404, {"ok": False, "error": "unknown_action"}

    async def admin_custom_domain(action: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if action == "status":
            cfg = load_custom_domain_config()
            return 200, {
                "ok": True,
                "custom_domain": cfg,
                "tunnel_extension": controls.tunnel_extension_status(),
                "remote_allowed": full_access_tokens is None or full_access_tokens.is_remote_allowed()[0],
            }
        if action == "configure":
            raw_url = body.get("url")
            enabled = bool(body.get("enabled", True))
            try:
                parsed = validate_custom_domain_url(raw_url)
                if enabled and parsed is None:
                    raise ValueError("启用自有域名模式前请先填写有效的 HTTPS 域名。")
                existing = load_custom_domain_config()
                saved = save_custom_domain_config({
                    "enabled": enabled,
                    "url": parsed[0] if parsed is not None else existing.get("url", ""),
                    "migrated_from_env": False,
                    "migrated_source": "",
                })
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}
            if saved["enabled"]:
                controls.tailscale_funnel.stop(on_public_url=controls.set_active_public_url)
                ts_cfg = load_tunnel_extension_config()
                if ts_cfg.get("mode") == "tailscale_funnel":
                    save_tunnel_extension_config({
                        "mode": "standard",
                        "tailscale_funnel": {"enabled": False, "port": int(ts_cfg.get("tailscale_funnel", {}).get("port", 443) or 443)},
                    })
                if gate is not None:
                    gate.set_active_custom_domain(saved["url"])
                log_custom_domain_event(f"已启用自有域名入口：{saved['url']}")
            else:
                if gate is not None:
                    gate.set_active_custom_domain(None)
                log_custom_domain_event("已停用自有域名模式。")
            state.audit("hub_custom_domain_configure", "L0", "success", 0, detail="enabled" if saved["enabled"] else "disabled")
            return 200, {
                "ok": True,
                "custom_domain": saved,
                "tunnel_extension": controls.tunnel_extension_status(),
            }
        if action == "disable":
            existing = load_custom_domain_config()
            saved = save_custom_domain_config({
                "enabled": False,
                "url": existing.get("url", ""),
                "migrated_from_env": False,
                "migrated_source": "",
            })
            if gate is not None:
                gate.set_active_custom_domain(None)
            log_custom_domain_event("已切换回其他公网入口，停用自有域名模式。")
            state.audit("hub_custom_domain_disable", "L0", "success", 0)
            return 200, {
                "ok": True,
                "custom_domain": saved,
                "tunnel_extension": controls.tunnel_extension_status(),
            }
        if action == "probe":
            cfg = load_custom_domain_config()
            target_url = str(body.get("url") or cfg.get("url") or "").strip()
            try:
                validate_custom_domain_url(target_url)
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}
            if not target_url:
                return 400, {"ok": False, "error": "自有域名未配置。"}
            # 探测走线程池，避免自检回环经 Cloudflare/反代回到本机事件循环时阻塞
            result = await asyncio.to_thread(probe_custom_domain, target_url)
            return 200, {"ok": True, "probe": result, "custom_domain": cfg}
        return 404, {"ok": False, "error": "unknown_action"}

    text_steps = None
    if os.name == "nt" and hub_local_token and full_access is None:
        from .text_step import TextSteps
        text_steps = TextSteps(controls)

    def _web_mcp_enabled_check() -> bool:
        from .web_member_profiles import get_web_mcp_members_enabled
        return get_web_mcp_members_enabled(state)

    def _remote_principal_active_check(oauth_client_id: str) -> bool:
        from .room_bus import get_room_bus
        try:
            return get_room_bus(controls, state).is_active_remote_principal(oauth_client_id)
        except Exception:
            return False

    def _remote_principal_upsert(client_id: str, client_name: str, alias: str, platform: str) -> dict[str, Any]:
        from .room_bus import get_room_bus
        bus = get_room_bus(controls, state)
        res = bus.upsert_active_remote_principal(
            client_id,
            client_name=client_name,
            alias=alias,
            platform=platform,
            bound_by="local_user:web_room_consent",
        )
        bus.open_remote_onboarding_window(900.0)
        return res

    def _classify_web_mcp_member_status(
        m: dict[str, Any],
        *,
        emergency_active: bool,
        is_full_mode: bool,
        remote_allowed: bool,
        remote_reason: str,
        tunnel_online: bool,
        allow_global_interop: bool,
        recent_401_at: float,
        now_ts: float,
    ) -> tuple[str, str]:
        if emergency_active:
            return "emergency_stopped", "emergency_stopped"
        if is_full_mode and not remote_allowed:
            if remote_reason == "remote_access_expired":
                return "full_remote_switch_expired", "remote_access_expired"
            return "full_remote_switch_off", remote_reason or "remote_access_disabled"
        if str(m.get("status") or "") == "revoked":
            return "subject_revoked", "principal_revoked"
        if not tunnel_online:
            return "tunnel_offline", "public_url_unavailable"
        rooms = list(m.get("rooms") or [])
        if not allow_global_interop:
            return "room_gate_closed", "allow_remote_interop=0"
        if rooms and all(not bool(r.get("allow_remote_members")) for r in rooms):
            return "room_gate_closed", "allow_remote_members=0"
        if (m.get("pending_rooms") or []) and not bool(m.get("has_node_fp")):
            return "pending_join_only", "awaiting_first_sync"
        if recent_401_at > 0 and (now_ts - recent_401_at) <= 60.0 and float(m.get("last_seen_at") or 0.0) < recent_401_at:
            return "recent_timeout_error", "recent_public_oauth_401"
        last_wait = float(m.get("last_wait_seen_at") or 0.0)
        if last_wait > 0 and (now_ts - last_wait) <= 20.0:
            return "online_waiting", "waiting"
        p_state = str(m.get("presence_state") or "offline")
        if p_state == "online":
            return "online_syncing", "synced_recently"
        if p_state == "idle":
            return "idle_recent", "idle"
        return "offline_long", "not_polling"

    def admin_web_mcp(subpath: str, method: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        from .room_bus import get_room_bus
        from .web_member_profiles import (
            get_web_mcp_members_enabled,
            get_web_member_wake_enabled,
            set_web_mcp_members_enabled,
            set_web_member_wake_enabled,
        )

        access_mode = "full" if full_access is not None else "safe"
        bus = get_room_bus(controls, state)
        if subpath == "settings":
            if method == "GET":
                return 200, {
                    "ok": True,
                    "web_mcp_members_enabled": get_web_mcp_members_enabled(state),
                    "web_member_wake_enabled": get_web_member_wake_enabled(state),
                    "pending_web_wake_count": bus.pending_web_wake_count(),
                    "access_mode": access_mode,
                }
            has_members = ("web_mcp_members_enabled" in body) or ("enabled" in body)
            has_wake = "web_member_wake_enabled" in body
            if not has_members and not has_wake:
                return 400, {"ok": False, "error": "invalid_request", "message": "缺少可更新的设置字段。"}
            saved_at = time.time()
            if has_members:
                val = body.get("web_mcp_members_enabled", body.get("enabled"))
                if not isinstance(val, bool):
                    return 400, {"ok": False, "error": "invalid_request", "message": "web_mcp_members_enabled 必须是布尔值。"}
                saved = set_web_mcp_members_enabled(val, state)
                saved_at = float(saved.get("updated_at") or saved_at)
                state.audit("web_mcp_settings", "L0", "success", 0, detail=f"enabled={int(val)}")
            if has_wake:
                wval = body.get("web_member_wake_enabled")
                if not isinstance(wval, bool):
                    return 400, {"ok": False, "error": "invalid_request", "message": "web_member_wake_enabled 必须是布尔值。"}
                wsaved = set_web_member_wake_enabled(wval, state)
                saved_at = float(wsaved.get("updated_at") or saved_at)
                state.audit("web_mcp_wake_settings", "L0", "success", 0, detail=f"wake={int(wval)}")
                if wval and _web_wake_worker is not None:
                    _web_wake_worker._on_enqueued()
            return 200, {
                "ok": True,
                "web_mcp_members_enabled": get_web_mcp_members_enabled(state),
                "web_member_wake_enabled": get_web_member_wake_enabled(state),
                "pending_web_wake_count": bus.pending_web_wake_count(),
                "updated_at": saved_at,
                "access_mode": access_mode,
            }

        if subpath == "wake-queue":
            return 200, {
                "ok": True,
                "enabled": get_web_member_wake_enabled(state),
                "pending_web_wake_count": bus.pending_web_wake_count(),
                "items": bus.list_wake_queue(limit=50),
                "server_time": time.time(),
            }

        if subpath == "wake-now":
            results = _web_wake_worker.process_once() if _web_wake_worker is not None else []
            return 200, {
                "ok": True,
                "enabled": get_web_member_wake_enabled(state),
                "results": results,
                "pending_web_wake_count": bus.pending_web_wake_count(),
            }
        if subpath == "revoke":
            # 4.B: revoke room membership, matrix edges, and pending intents ONLY — never revoke OAuth token.
            revoke_body = {
                **body,
                "revoke_oauth_grant": False,
            }
            res = bus.http_remote_principal_revoke(revoke_body, oauth=None)
            if gate is not None:
                gate.invalidate_remote_principal_cache(res.get("oauth_client_id") or None)
            state.audit("web_mcp_revoke", "L0", "success", 0, detail=f"pk={res.get('principal_key','')[:32]}")
            return 200, res

        if subpath == "members":
            now_ts = time.time()
            ov = bus.http_web_mcp_members_overview(include_revoked=True, now=now_ts)
            emergency_active = bool(controls.stopped.is_set() or controls.hub.summary().get("emergency_stopped"))
            is_full = full_access is not None
            remote_allowed = True
            remote_reason = ""
            remote_switch_info: dict[str, Any] = {
                "remote_allowed": True,
                "remote_reason": "",
                "remote_expires_at": None,
                "auto_close_hours": None,
            }
            if is_full and full_access_tokens is not None:
                try:
                    tstat = full_access_tokens.status()
                    remote_allowed = bool(tstat.get("remote_allowed"))
                    remote_reason = str(tstat.get("remote_reason") or "")
                    remote_switch_info = {
                        "remote_allowed": remote_allowed,
                        "remote_reason": remote_reason,
                        "remote_expires_at": tstat.get("remote_expires_at"),
                        "auto_close_hours": tstat.get("auto_close_hours"),
                    }
                except TokenStorageError:
                    remote_allowed = False
                    remote_reason = "token_storage_unavailable"
            pub_url = ""
            if gate is not None and getattr(gate, "oauth", None) is not None:
                try:
                    pub_url = str(gate.oauth.endpoints.public_mcp_url or "")
                except Exception:
                    pub_url = ""
            if not pub_url:
                pub_url = str(resolved_public_url or "")
            tunnel_online = bool(pub_url.startswith("https://"))
            recent_401_at = float(getattr(gate, "_recent_public_oauth_401_at", 0.0)) if gate is not None else 0.0
            allow_global = bool(ov.get("allow_remote_interop"))
            members_out = []
            for m in ov.get("members") or []:
                scode, sreason = _classify_web_mcp_member_status(
                    m,
                    emergency_active=emergency_active,
                    is_full_mode=is_full,
                    remote_allowed=remote_allowed,
                    remote_reason=remote_reason,
                    tunnel_online=tunnel_online,
                    allow_global_interop=allow_global,
                    recent_401_at=recent_401_at,
                    now_ts=now_ts,
                )
                members_out.append({
                    **m,
                    "status_code": scode,
                    "reason_detail": sreason,
                    "quota": {"known": False, "remaining_pct": None, "status": "unknown"},
                })
            return 200, {
                "ok": True,
                "web_mcp_members_enabled": get_web_mcp_members_enabled(state),
                "allow_remote_interop": allow_global,
                "access_mode": access_mode,
                "emergency_stopped": emergency_active,
                "public_mcp_url": pub_url,
                "remote_switch": remote_switch_info,
                "members": members_out,
                "server_time": now_ts,
            }
        return 404, {"ok": False, "error": "not_found"}

    from .room_bus import get_room_bus as _get_boot_room_bus
    from .web_member_wake import WebWakeWorker as _WebWakeWorker
    _web_wake_worker = _WebWakeWorker(_get_boot_room_bus(controls, state), state=state, controls=controls)

    gate = BearerGate(
        transport, google_transport, state.token() if full_access is None else "", hosts, origins,
        controls.close_desktop_transport,
        trace=trace, connector_status=state.update_connector_status,
        client_credentials=state.client_token if state.config.get("require_distinct_client_credentials") is True else None,
        trace_tools=traced_tools, full_access=full_access, tab_bridge=controls.tab_bridge,
        oauth=oauth, hub_local_token=hub_local_token, text_steps=text_steps,
        admin_status_handler=admin_status, admin_release_locks_handler=admin_release_locks,
        admin_audit_log_handler=lambda limit=30: {"ok": True, "events": state.recent_audit(max(1, min(100, int(limit))))},
        admin_cancel_dispatches_handler=admin_cancel_dispatches,
        admin_public_url_handler=admin_public_url,
        admin_tunnel_extension_handler=admin_tunnel_extension,
        admin_custom_domain_handler=admin_custom_domain,
        admin_emergency_stop_handler=admin_emergency_stop, admin_emergency_latch_handler=controls.latch_stop,
        admin_swarm_pause_handler=admin_swarm_pause,
        admin_interop_handler=admin_interop,
        admin_tokens_handler=admin_tokens,
        admin_web_mcp_handler=admin_web_mcp,
        remote_principal_active_checker=_remote_principal_active_check,
        remote_principal_upsert_handler=_remote_principal_upsert,
        web_mcp_enabled_checker=_web_mcp_enabled_check,
        web_wake_worker=_web_wake_worker,
        full_access_tokens=full_access_tokens,
        transport_security=security,
        default_public_mcp_url=resolved_public_url,
        max_request_body_size=body_limit,
    )
    controls.set_public_url_listener(gate.set_active_public_url)
    if public_url is None:
        boot_custom = load_custom_domain_config()
        if boot_custom.get("enabled") and boot_custom.get("url"):
            gate.set_active_custom_domain(boot_custom["url"])
    return gate
