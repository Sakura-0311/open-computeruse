"""Foreground-window grants and narrowly scoped Windows input."""

import base64
import hashlib
import hmac
from contextlib import nullcontext
from functools import partial
from io import BytesIO
import json
import math
from pathlib import Path
import os
import re
import secrets
import subprocess
import threading
import time
from urllib.parse import urlsplit


def _load_pil_image():
    try:
        from PIL import Image
    except ImportError as exc:
        raise ActionRejected(
            "缺少图像处理依赖 Pillow，无法处理截图像素。请安装 pillow 后重试（pip install pillow）。",
            code="pillow_unavailable",
        ) from exc
    return Image

from .scope_prompt import PromptText
from .semantic_policy import (foreground_hit_signature, semantic_button_allowed, native_context_scopes,
                              trusted_window_context, trusted_focus_context, trusted_text_focus, trusted_label_context,
                              trusted_tree_context, trusted_scroll_context)
from .adapter_registry import load_adapter_selector, requires_ocr
from .application_policy import (
    eligible_full_access_window, eligible_window, load_registered_apps, pin_launch_executable, process_file_identity,
    remember_application,
)
from .approval import confirm, confirm_application
from .approval_settings import ApprovalSettings
from .scope_store import ScopeStore
from .scope_auth import ScopedActions, WINDOW_CATEGORIES
from .background_worker import BackgroundError, request_background
from .batch_control import current_batch
from .desktop_auth import (
    AUTHORIZATION_ACTIONS, MCP_ACTIONS, WINDOW_ACTIONS, AuthorizationPolicy, ClientScope, DesktopAuthorizationError,
    DesktopTransport, WindowGrant, WindowGrants, window_identity,
)
from .foreground_guard import ForegroundGuard, InputTarget, current_step, input_target, physical_dpi_context
from .input_devices import (
    ActionRejected, NUMPAD_KEYS, PHYSICAL_INPUTS, button_events, drag_events, key_sequence, parse_key, scroll_events, send_input,
    text_events, user32,
)
from .installed_apps import resolve_installed_app, validate_installed_app
from .full_access import MODE, TASK_MINUTES, FullAccess
from .image_encoding import encode_capture
from .local_policy import LocalPolicy, load_local_policy
from .macos_permissions import MacOSPermissionError
from .phase_timing import timed
from .platform_compat import get_app_state_dir, is_macos
from .playbooks import ActionTraceBuffer
from .policy_loader import redact_text
from .recovery import no_visual_change_recovery
from .roi_diff import no_visual_change, point_roi
from .risk import (
    activation_key_targets_user_data, delete_key_targets_user_data, is_high_risk_delete_action, is_trash_target,
    requires_confirmation,
)
from .windows import WindowsObservationError, WindowsObserver, weak_uia_window
from .window_security import operator_token_accepted
from .screen_marks import count_effective_controls
from .template_match import validate_template_path
from .uia_dsl import UIADeltaCache
from .visual_anchors import (
    VisualAnchorError, VisualAnchorStore, crop_icon_slice, match_icon, validate_icon_id,
)


BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"}
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PRIVATE_SUFFIXES = {"local", "localhost", "internal", "home", "lan", "onion", "test", "invalid", "example"}
ROUTINE_KEYS = {
    "up", "down", "left", "right", "home", "end", "page_up", "page_down", "tab",
    "shift+tab", "ctrl+home", "ctrl+end", "ctrl+left", "ctrl+right",
    "shift+left", "shift+right", "shift+up", "shift+down", "ctrl+a",
}
MCP_APPROVAL_SCOPES = {
    capability: (
        "browser" if capability.startswith("browser_") else
        "filesystem" if capability.startswith("workspace_") else
        "shell" if capability == "powershell_diagnostics" else capability
    )
    for capability in MCP_ACTIONS
}


def focus_identity(element: dict) -> tuple:
    return tuple(element.get(field) for field in ("pid", "runtime_id", "name", "automation_id", "control_type"))


def element_identity(element: dict) -> tuple:
    return (*focus_identity(element), element.get("rect"))


def action_delta(before: dict, after: dict) -> dict:
    changes = {key: before[key] != after[key] if key in before and key in after else None
               for key in ("title", "focus", "frame")}
    result = {"title": after.get("title"), "focused_element": after.get("focus"),
              "title_changed": changes["title"], "focus_changed": changes["focus"], "frame_changed": changes["frame"]}
    if not any(changes.values()):
        result["verification"] = "No change was confirmed. Inspect the result before any further action."
    return result


def confirmation_control(path: list[dict]) -> dict | None:
    return next(
        (item for item in path
         if item.get("control_type") not in {"Window", "Document", "TitleBar"}
         and requires_confirmation(item.get("name"), item.get("automation_id"))),
        None,
    )


def control_approval_scope(*labels: object) -> str | None:
    if is_high_risk_delete_action(*labels):
        return "destructive_delete"
    if requires_confirmation(*labels):
        return "sensitive_actions"
    return None


def chrome_destination(url: str) -> tuple[str, bool]:
    if not url.startswith("https://") or any(not "!" <= char <= "~" or char == "\\" for char in url):
        raise ActionRejected("Provide an HTTPS address containing no whitespace or backslashes.")
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    labels = host.split(".")
    if (len(labels) < 2 or len(host) > 253 or not all(_DNS_LABEL.fullmatch(label) for label in labels)
            or len(labels[-1]) < 2 or not labels[-1][0].isalpha() or parsed.netloc.lower() != host):
        raise ActionRejected("Provide a DNS hostname without credentials, an IP address, or a port.")
    if host == "home.arpa" or host.endswith(".home.arpa") or labels[-1] in _PRIVATE_SUFFIXES:
        raise ActionRejected("Chrome navigation requires a public HTTPS hostname.")
    homepage = url.lower() in {f"https://{host}", f"https://{host}/"}
    return (f"https://{host}/" if homepage else url), homepage


def point_pixels(png: bytes, rect: list[int], x: int, y: int) -> tuple:
    left, top, right, bottom = rect
    if not (left <= x < right and top <= y < bottom):
        raise ActionRejected("Select a coordinate inside the captured client area.")
    Image = _load_pil_image()
    with Image.open(BytesIO(png)) as image:
        column = (x - left) * image.width // (right - left)
        row = (y - top) * image.height // (bottom - top)
        bounds = (max(0, column - 9), max(0, row - 9), min(image.width, column + 10), min(image.height, row + 10))
        return image.size, image.crop(bounds).tobytes()


def _is_password_target(target_path: list[dict] | None) -> bool:
    for item in target_path or ():
        if not isinstance(item, dict):
            continue
        if item.get("password") or item.get("is_password"):
            return True
        if item.get("control_type") == "AXSecureTextField":
            return True
        hint = f"{item.get('name') or ''} {item.get('automation_id') or ''}".casefold()
        if "password" in hint or "密码" in hint:
            return True
    return False


def _capture_point(image_size: tuple[int, int], rect: list[int], x: int, y: int) -> tuple[int, int]:
    """Map a screen pixel to the native capture's own pixel space.

    Uses the same column/row scaling as point_pixels so a before/after ROI pair
    always lands on the same capture-pixel grid as the rest of this module --
    never the resized/encoded bytes image_encoding.py produces for transport,
    which would silently misalign the comparison.
    """
    left, top, right, bottom = rect
    width, height = image_size
    column = (x - left) * width // (right - left)
    row = (y - top) * height // (bottom - top)
    return column, row


# A short, cancellable wait before the "after" ROI capture. Electron, Canvas and other
# custom-drawn surfaces can take one or more frames to repaint after an input event;
# capturing immediately risks comparing two frames that are both "before the repaint",
# which would wrongly report no_visual_change for an action that did take effect.
_ROI_REPAINT_WAIT_SECONDS = 0.2
_ROI_REPAINT_POLL_SECONDS = 0.02


class Desktop(ScopedActions):
    def __init__(self, observer: WindowsObserver, stopped, cancelled, policy_path: Path, *, paused=None,
                 control_target=None, verify_client=None, remote_epoch_commit_guard=None, full_access: FullAccess | None = None,
                 approval_settings: ApprovalSettings = ApprovalSettings()):
        # Console grants persist per mode, not per full-access instance. The
        # ordinary state override applies only to the safe-mode authorization
        # store; full access uses the same dedicated root as the console.
        self.scopes = ScopeStore(get_app_state_dir("OpenComputerUse-FullAccess")) if full_access is not None else ScopeStore()
        self.observer = observer
        self.stopped = stopped
        self.paused = paused
        self.cancelled = cancelled
        self.control_target = control_target
        self.verify_client = verify_client
        self.remote_epoch_commit_guard = remote_epoch_commit_guard
        self.full_access = full_access
        self.approval_settings = approval_settings
        self.authorizations = WindowGrants(policy_path, startup_policy=AuthorizationPolicy(
            mode="duration", minutes=TASK_MINUTES,
            bundled_actions=frozenset({*WINDOW_ACTIONS, *(name for name in MCP_ACTIONS if name.startswith("browser_"))}),
        ) if full_access is not None else None)
        self.application_policy_path = policy_path.with_name("desktop-applications.json")
        self.local_policy_path = policy_path.with_name("policy.json")
        self.application_revision = ""
        self.always_allow_apps: dict[str, str] = {}
        self.private_worker_window = None
        self._request = threading.local()
        self._approval_lock = threading.Lock()
        self.reference_key = secrets.token_bytes(32)
        self.hub = None
        self.uia_delta_cache = UIADeltaCache()
        self.trace_buffer = ActionTraceBuffer()
        self.visual_anchors = VisualAnchorStore(policy_path.parent)

    @property
    def transport(self) -> DesktopTransport:
        return getattr(self._request, "transport", None)

    @transport.setter
    def transport(self, value: DesktopTransport) -> None:
        self._request.transport = value

    @property
    def session_key(self) -> str:
        return getattr(self._request, "session_key", "local")

    @session_key.setter
    def session_key(self, value: str) -> None:
        self._request.session_key = value

    @property
    def agent_id(self) -> str | None:
        return getattr(self._request, "agent_id", None)

    @agent_id.setter
    def agent_id(self, value: str | None) -> None:
        self._request.agent_id = value

    def _caller_identity(self) -> tuple[str, str]:
        skey = self.session_key or "local"
        aid = self.agent_id
        if not aid:
            aid = self.hub.resolve_agent_id(skey) if self.hub is not None else "local"
        return aid, skey

    def release_agent_leases(self, agent_id: str) -> int:
        """Release all window leases owned by agent_id and clear their UIA delta caches."""
        if not agent_id:
            return 0
        released_tokens: list[str] = []
        with self.authorizations.lock:
            for token, grant in list(self.authorizations.grants.items()):
                if (grant.owner_agent_id or "local") == agent_id:
                    self.authorizations.grants.pop(token, None)
                    released_tokens.append(token)
        if released_tokens:
            self.uia_delta_cache.clear_leases(released_tokens)
        return len(released_tokens)

    def reap_expired_agent_leases(self) -> int:
        """Release the window leases of every agent whose heartbeat expired."""
        if self.hub is None:
            return 0
        return sum(self.release_agent_leases(agent_id) for agent_id in self.hub.take_reaped_agents())

    def _check_window_lease_conflict(self, hwnd: int, lease_mode: str, owner_agent_id: str) -> None:
        now = time.monotonic()
        stale_tokens: list[str] = []
        with self.authorizations.lock:
            for token, grant in list(self.authorizations.grants.items()):
                if grant.window.get("hwnd") != hwnd:
                    continue
                if grant.expires_at is not None and now >= grant.expires_at:
                    stale_tokens.append(token)
                    continue
                other_owner = grant.owner_agent_id or "local"
                if other_owner == owner_agent_id:
                    continue
                if self.hub is not None and other_owner != "local" and not self.hub.is_agent_active(other_owner):
                    stale_tokens.append(token)
                    continue
                if lease_mode == "exclusive" or grant.lease_mode == "exclusive":
                    for stale in stale_tokens:
                        self.authorizations.grants.pop(stale, None)
                    if stale_tokens:
                        self.uia_delta_cache.clear_leases(stale_tokens)
                    raise ActionRejected(
                        f"Window {hwnd} is currently locked ({grant.lease_mode}) by agent '{other_owner}'.",
                        code="LOCK_HELD",
                    )
            for stale in stale_tokens:
                self.authorizations.grants.pop(stale, None)
        if stale_tokens:
            self.uia_delta_cache.clear_leases(stale_tokens)

    def _require_writable_grant(self, lease: str, *, window: dict | None = None) -> WindowGrant | None:
        if window is None:
            grant = self._grant(lease)
        else:
            with self.authorizations.lock:
                grant = self.authorizations.grants.get(lease)
        if grant is not None and getattr(grant, "lease_mode", "exclusive") == "shared_read":
            raise ActionRejected(
                "Read-only shared window leases cannot perform foreground or mutating actions.",
                code="LOCK_HELD",
            )
        target_window = (getattr(grant, "window", None) if grant is not None else None) or window
        if isinstance(target_window, dict) and target_window.get("hwnd") is not None:
            caller_id, _ = self._caller_identity()
            self._check_window_lease_conflict(target_window["hwnd"], "exclusive", caller_id)
        return grant

    def _require_foreground_input_lock(self, lease: str | None = None, *, window: dict | None = None) -> None:
        if lease is not None:
            self._require_writable_grant(lease, window=window)
        if self.hub is None:
            return
        caller_id, skey = self._caller_identity()
        step = current_step.get()
        if step is not None and step.locked:
            step.check_lock()
            return
        outcome = self.hub.try_acquire_lock(
            resource="foreground_input",
            agent_id=caller_id,
            session_key=skey,
            ttl_s=15,
            implicit=True,
        )
        if step is not None and outcome.get("ok"):
            step.locked = True
        if not outcome.get("ok"):
            code = "emergency_stop" if outcome.get("error_code") == "EMERGENCY_STOP" else "LOCK_HELD"
            raise ActionRejected(
                str(outcome.get("reason") or "Foreground input lock is held by another agent."),
                code=code,
            )

    @property
    def used_high_risk_approval(self) -> bool:
        return getattr(self._request, "high_risk_approval", False)

    @used_high_risk_approval.setter
    def used_high_risk_approval(self, value: bool) -> None:
        self._request.high_risk_approval = value

    def require_running(self) -> None:
        self._check_receipts()
        if step := current_step.get():
            step.check()
        batch = current_batch.get()
        if batch is not None:
            batch.check()
        if self.full_access is not None:
            if not isinstance(self.transport, ClientScope) or self.transport.instance != self.full_access.instance:
                raise DesktopAuthorizationError("The request must belong to the active full-access instance.")
            if self.verify_client is None and self.transport != self.full_access.principal():
                raise DesktopAuthorizationError("The scoped credential cannot be verified.")
        if self.verify_client is not None and isinstance(self.transport, ClientScope):
            self.verify_client(self.transport)
        if self.stopped.is_set():
            raise ActionRejected("Emergency stop is active. Restart V2 locally to resume.", code="emergency_stop")
        if self.paused is not None and self.paused.is_set():
            raise ActionRejected(
                "Computer control is paused. Resume it in the local opencomputeruse console.", code="control_paused",
            )
        if self.cancelled.is_set():
            raise ActionRejected("The calling client cancelled the operation.", code="operation_cancelled")
        if not self.observer.is_interactive():
            raise ActionRejected("The Windows input desktop is unavailable.", code="desktop_unavailable")
        if self.full_access is not None:
            return
        with self.authorizations.lock:
            revision, applications = load_registered_apps(self.application_policy_path)
            if any(applications.get(path) != digest for path, digest in self.always_allow_apps.items()):
                self.authorizations.grants.clear()
                self.authorizations.task_grants.clear()
            self.application_revision = revision
            self.always_allow_apps = applications

    def _approval_interrupted(self) -> bool:
        # Polling a local confirmation must not keep an obsolete remote
        # request alive after the master switch has been closed/reopened.
        if isinstance(self.transport, ClientScope) and self.transport.remote_epoch is not None and self.verify_client is not None:
            if self.stopped.is_set() or self.cancelled.is_set():
                return True
            try:
                self.verify_client(self.transport)
            except (DesktopAuthorizationError, OSError):
                return True
        batch = current_batch.get()
        if step := current_step.get():
            return step.interrupted()
        return self.stopped.is_set() or self.cancelled.is_set() or (batch is not None and not batch.remaining())

    def require_scope(self, scope: str) -> None:
        settings = self.approval_settings
        if settings.scope_only and scope not in settings.scopes:
            raise ActionRejected(
                f"Select '{scope}' in the opencomputeruse console and restart the service.",
                code="scope_not_granted",
            )

    def _discard_observation_cache(self, lease: str) -> None:
        with self.authorizations.lock:
            grant = self.authorizations.grants.get(lease)
            if grant is not None:
                grant.observation = grant.semantic_observation = grant.uia_snapshot = None
        self.uia_delta_cache.clear_lease(lease)

    def _guard_mac_observation(self, lease: str, observe, *args, **kwargs):
        """Never retain earlier observations after native privacy denial."""
        try:
            result = observe(*args, **kwargs)
            if isinstance(result, dict) and result.get("password_protected") is True:
                raise MacOSPermissionError("sensitive_window", "The macOS observation contains protected content.")
            return result
        except MacOSPermissionError:
            self._discard_observation_cache(lease)
            raise

    def invalidate_observations(self) -> None:
        """Discard screenshots when entering the worker after a local pause."""
        with self.authorizations.lock:
            for grant in self.authorizations.grants.values():
                grant.observation = None
                grant.semantic_observation = None
                grant.uia_snapshot = None

    @timed("policy_ms")
    def approve(self, action: str, target: str, details: str, risk: str = "L2", *,
                scope: str = "window_grants", require_confirmation: bool = False,
                console_action: str | None = None, console_eligible: bool = True) -> None:
        self.require_scope(scope)
        batch = current_batch.get()
        if batch is not None and risk == "L3":
            raise ActionRejected("Run this high-risk action individually.", code="batch_high_risk")
        if self.scopes.enabled:
            category = {"destructive_delete": "file_write", "shell": "command",
                        "clipboard_read": "clipboard", "clipboard_write": "clipboard", "browser": "input"}.get(scope, "click")
            alias = console_action or {
                "destructive_delete": "file_delete", "clipboard_read": "clipboard_read",
                "clipboard_write": "clipboard_write",
            }.get(scope)
            self._authorize_scope(category, action, target, details, risk="L3",
                                  console_action=alias, console_eligible=console_eligible and scope != "shell")
            return
        if self.approval_settings.scope_only and not require_confirmation and risk != "L3":
            self.require_running()
            return
        while not self._approval_lock.acquire(timeout=0.05):
            self.require_running()
        try:
            self.require_running()
            if risk == "L3":
                self.used_high_risk_approval = True
            with batch.approval_window() if batch is not None else nullcontext():
                timeout = min(25, max(1, math.ceil(batch.remaining()))) if batch is not None else 25
                approved = confirm(action, target, details, risk, timeout, self._approval_interrupted)
            self.require_running()
        finally:
            self._approval_lock.release()
        if not approved:
            raise ActionRejected("Local confirmation was denied, unavailable or timed out.", code="approval_unavailable")

    @timed("policy_ms")
    def _approve_application(self, action: str, target: str, details: str, risk: str = "L2", *,
                             scope: str = "window_grants") -> str:
        self.require_scope(scope)
        if risk == "L3":
            self.approve(action, target, details, risk="L3", scope=scope, require_confirmation=True)
            return "once"
        if self.approval_settings.scope_only:
            self.require_running()
            return "once"
        while not self._approval_lock.acquire(timeout=0.05):
            self.require_running()
        try:
            self.require_running()
            if risk == "L3":
                self.used_high_risk_approval = True
            decision = confirm_application(action, target, details, risk, 25, self._approval_interrupted)
            self.require_running()
        finally:
            self._approval_lock.release()
        if decision not in {"once", "remember"}:
            raise ActionRejected("Local application approval was denied, unavailable or timed out.", code="approval_unavailable")
        return decision

    def _window_app(self, window: dict | None, *, fingerprint: bool = True) -> tuple[str, str] | None:
        if not window or not window.get("process_started") or window["pid"] == os.getpid():
            return None
        if self.full_access is not None:
            if window["hwnd"] == self.full_access.console_hwnd or not eligible_full_access_window(window):
                return None
        elif not eligible_window(window):
            return None
        try:
            if self.private_worker_window is not None and self.private_worker_window(window["pid"]):
                return None
            identity = self.observer.application_identity(window, fingerprint=fingerprint)
            if identity and self.full_access and fingerprint and self.scopes.enabled:
                return process_file_identity(identity[0])
            return identity
        except (OSError, ValueError):
            return None

    def _app_remembered(self, application: tuple[str, str]) -> bool:
        path, fingerprint = application
        return self.always_allow_apps.get(os.path.normcase(path)) == fingerprint

    def local_policy(self):
        return LocalPolicy(mode=MODE) if self.full_access is not None else load_local_policy(self.local_policy_path)

    def begin_session(self) -> dict:
        self.require_running()
        if self.full_access is None:
            raise ActionRejected("This tool requires the local full-access instance.")
        session = secrets.token_urlsafe(24)
        with self.authorizations.lock:
            self.require_running()
            policy = self.authorizations.policy()
            grant = self.authorizations.issue_session(session, self.transport, policy)
        return {"desktop_session": grant.token, "expires_in": TASK_MINUTES * 60}

    def _full_task(self, desktop_session: str | None):
        if desktop_session is None:
            raise ActionRejected("Start a full-access task and supply its desktop_session.", code="task_required")
        return self.authorizations.valid_session(desktop_session, self.transport)

    def _display_topology(self) -> tuple:
        screen = self.observer.screen_state(include_dpi=True)
        displays = screen["displays"]
        if not screen["interactive"] or not displays or any(
            not display.get("dpi_x") or not display.get("dpi_y") for display in displays
        ):
            raise WindowsObservationError("displays_unavailable", "Windows could not verify the display layout.")
        return tuple((display["device"], tuple(display["rect"]), tuple(display["work_rect"]),
                      display["primary"], display.get("dpi_x"), display.get("dpi_y")) for display in displays)

    def adapter_uses_ocr(self, lease: str) -> bool:
        grant = self._grant(lease)
        if self.full_access is not None:
            return False
        return requires_ocr(self.application_policy_path.with_name("adapter_registry.json"),
                            grant.application, grant.window["class_name"])

    def uia_snapshot(self, lease: str, metadata: dict, delta_base: str | None) -> None:
        state = metadata.get("accessibility")
        if not state or metadata.get("foreground") is False:
            return
        grant = self._grant(lease)
        previous = grant.uia_snapshot
        snapshot = secrets.token_urlsafe(16)
        elements = {
            tuple(element["runtime_id"]): {key: value for key, value in element.items() if key != "element_ref"}
            for element in state["elements"] if element.get("runtime_id")
        }
        grant.uia_snapshot = (snapshot, elements)
        metadata["uia_snapshot"] = snapshot
        if delta_base is not None:
            if previous is None or previous[0] != delta_base:
                metadata["uia_delta"] = {"status": "base_unavailable"}
            else:
                original = previous[1]
                metadata["uia_delta"] = {
                    "status": "ok",
                    "added": [element["runtime_id"] for key, element in elements.items() if key not in original],
                    "removed": [element["runtime_id"] for key, element in original.items() if key not in elements],
                    "changed": [element["runtime_id"] for key, element in elements.items()
                                if key in original and original[key] != element],
                    # Kept for callers wired to the v1.4 field names.
                    "missing": [element["runtime_id"] for key, element in original.items() if key not in elements],
                }

    def _auto_app(self, window, application) -> bool:
        return (application is not None and self._app_remembered(application)
                and window["process"].casefold() in self.local_policy().auto_approve_processes)

    def _remember_app(self, application: tuple[str, str], revision: str) -> None:
        try:
            remember_application(self.application_policy_path, application, previous_revision=revision)
        except (OSError, ValueError) as error:
            raise ActionRejected("The local remembered application list could not be updated.") from error
        self.require_running()

    def _reference(self, window: dict) -> str:
        scope = self.transport
        if isinstance(scope, ClientScope):
            scope = (scope.label, scope.generation)
        key = repr((scope, window_identity(window))).encode()
        return hmac.new(self.reference_key, key, hashlib.sha256).hexdigest()[:32]

    def list_windows(self, desktop_session: str | None = None) -> dict:
        self.require_running()
        self.require_scope("window_grants")
        full_task = self._full_task(desktop_session) if self.full_access is not None and desktop_session else None
        policy = self.authorizations.policy()
        if desktop_session is not None:
            self.authorizations.select_session(desktop_session, self.transport)
        task_apps = set().union(*(
            grant.application_approvals for grant in self.authorizations.task_grants.values()
            if grant.transport == self.transport
            and (grant.token == desktop_session or (desktop_session is None and isinstance(self.transport, str)))
        ))
        full_scope = any(
            grant.transport == self.transport
            and (grant.token == desktop_session or (desktop_session is None and isinstance(self.transport, str)))
            and policy.permission_mode == "full"
            for grant in self.authorizations.task_grants.values()
        )
        approved = {
            window_identity(grant.window): grant for grant in self.authorizations.grants.values()
            if grant.transport == self.transport and (
                grant.desktop_session == desktop_session or (desktop_session is None and isinstance(self.transport, str))
            )
        }
        foreground = self.observer.foreground_window()
        windows = []
        candidates = {}
        for window in self.observer.list_windows():
            application = self._window_app(window, fingerprint=False)
            if application is not None:
                candidates[window["hwnd"]] = (window, application)
        trusted_paths = {os.path.normcase(path) for path, _ in task_apps} | self.always_allow_apps.keys()
        for window, application in candidates.values():
            identity = window_identity(window)
            item = {
                "window": self._reference(window), "process": window["process"],
                "foreground": bool(foreground and window_identity(foreground) == identity),
                "minimized": window.get("minimized", False),
            }
            owner, _ = candidates.get(window.get("owner_hwnd"), (None, None))
            if owner and owner["pid"] == window["pid"] and owner["process_started"] == window["process_started"]:
                item["owner_window"] = self._reference(owner)
            if identity in approved and self._window_app(window) == approved[identity].application:
                item["title"] = window["title"]
                item["authorized"] = True
                item["background"] = approved[identity].background
            elif full_task is not None:
                item.update(title=window["title"], authorized=False, available_under_full_scope=True)
            elif full_scope and os.path.normcase(application[0]) in trusted_paths and (
                (verified := self._window_app(window)) is not None
                and (verified in task_apps or self._app_remembered(verified))
            ):
                item["title"] = window["title"]
                item["authorized"] = False
                item["available_under_full_scope"] = True
            windows.append(item)
        return {"windows": windows}

    def select(self, desktop_session: str | None = None, background: bool = False, lease_mode: str = "exclusive", *, expected_window: dict | None = None) -> dict:
        active = self.observer.foreground_window(require_complete_identity=True) if expected_window is not None else self.observer.foreground_window()
        if expected_window is not None:
            if not active or window_identity(active) != window_identity(expected_window) or active.get("title") != expected_window.get("title"):
                raise ActionRejected("The selected window changed. Select it again.", code="foreground_changed")
            # Pin the already-validated identity before opening any approval.
            active = expected_window
        if expected_window is not None:
            return self._authorize(active, desktop_session, foreground=True, focus=False, background=background,
                                   lease_mode=lease_mode, require_complete_identity=True)
        return self._authorize(active, desktop_session, foreground=True, focus=False, background=background, lease_mode=lease_mode)

    def select_window(
        self, reference: str, desktop_session: str | None, focus: bool | None, background: bool = False,
        lease_mode: str = "exclusive",
    ) -> dict:
        self.require_running()
        self.require_scope("window_grants")
        for window in self.observer.list_windows():
            if hmac.compare_digest(self._reference(window).encode(), reference.encode()):
                return self._authorize(
                    window, desktop_session, foreground=False,
                    focus=not background if focus is None else focus, background=background,
                    lease_mode=lease_mode,
                )
        raise ActionRejected("Window is unavailable. List windows again or select the foreground window.", code="window_unavailable")

    def select_and_observe(
        self,
        desktop_session: str | None = None,
        target: str = "foreground",
        window_hint: str | None = None,
        background: bool = False,
        lease_mode: str = "exclusive",
    ) -> dict:
        """Select a foreground or unambiguously matched window and return its authorized lease metadata."""
        if target == "foreground":
            return self.select(desktop_session, background=background, lease_mode=lease_mode)
        if target != "match":
            raise ActionRejected("target must be 'foreground' or 'match'.")
        hint = (window_hint or "").strip().casefold()
        if not hint:
            raise ActionRejected("window_hint is required when target='match'.")

        self.require_running()
        self.require_scope("window_grants")
        fg = self.observer.foreground_window()
        supported: list[dict] = []
        candidates: list[dict] = []
        for win in self.observer.list_windows():
            if self._window_app(win, fingerprint=False) is None:
                continue
            supported.append(win)
            candidates.append({
                "window": self._reference(win),
                "title": redact_text(str(win.get("title") or ""))[:120],
                "process": str(win.get("process") or ""),
                "foreground": bool(fg and window_identity(fg) == window_identity(win)),
            })

        matched: list[dict] = []
        matched_candidates: list[dict] = []
        for win, cand in zip(supported, candidates):
            title_val = str(win.get("title") or "").casefold()
            proc_val = str(win.get("process") or "").casefold()
            if hint in title_val or hint in proc_val:
                matched.append(win)
                matched_candidates.append(cand)

        if not matched:
            raise ActionRejected(
                json.dumps({
                    "code": "WINDOW_NOT_FOUND",
                    "message": f"No visible window matched {window_hint!r}.",
                    "candidates": candidates[:12],
                }, ensure_ascii=False),
                code="WINDOW_NOT_FOUND",
            )
        if len(matched) > 1:
            raise ActionRejected(
                json.dumps({
                    "code": "AMBIGUOUS_WINDOW",
                    "message": f"Multiple windows ({len(matched)}) matched {window_hint!r}.",
                    "candidates": matched_candidates[:12],
                }, ensure_ascii=False),
                code="AMBIGUOUS_WINDOW",
            )
        return self._authorize(
            matched[0],
            desktop_session,
            foreground=False,
            focus=not background,
            background=background,
            lease_mode=lease_mode,
        )

    def _verify_batch_foreground_lock(self) -> None:
        if self.stopped.is_set():
            raise ActionRejected("Emergency stop is active.", code="emergency_stop")
        if self.hub is None:
            return
        if getattr(self.hub, "_emergency_stopped", False):
            raise ActionRejected("Emergency stop is active.", code="emergency_stop")
        caller_id, _ = self._caller_identity()
        status = self.hub.lock_status(resource="foreground_input")
        locks = status.get("locks") or []
        if not locks or locks[0].get("holder_agent_id") != caller_id:
            raise ActionRejected(
                "Foreground input lock is no longer held by this agent.",
                code="LOCK_HELD",
            )

    def _authorize(
        self, window: dict | None, desktop_session: str | None, *, foreground: bool, focus: bool, background: bool,
        lease_mode: str = "exclusive", require_complete_identity=False,
    ) -> dict:
        self.require_running()
        self.require_scope("window_grants")
        if lease_mode not in {"exclusive", "shared_read"}:
            raise ActionRejected("Unsupported window lease_mode.")
        if lease_mode == "shared_read" and (not background or focus):
            raise ActionRejected("lease_mode='shared_read' requires background=True and focus=False.", code="LOCK_HELD")
        full_task = self._full_task(desktop_session) if self.full_access is not None else None
        topology = self._display_topology() if full_task is not None else None
        application = self._window_app(window)
        if application is None:
            raise ActionRejected("The target is unavailable or cannot be controlled.", code="window_unavailable")
        caller_id, _ = self._caller_identity()
        self._check_window_lease_conflict(window["hwnd"], lease_mode, caller_id)
        if focus:
            self._require_foreground_input_lock()
        if self.control_target is not None:
            self.control_target(window["process"])
        revision = self.application_revision
        session = self.authorizations.select_session(desktop_session, self.transport)
        policy = self.authorizations.policy()
        active_task = self.authorizations.task_grants.get(session)
        local = self.local_policy()
        auto_select = not background and policy.permission_mode != "full" and self._auto_app(window, application)
        same_task_window = bool(
            local.session_grant_for_unknown_process and not background and policy.permission_mode != "full"
            and active_task and active_task.transport == self.transport
            and any(grant.desktop_session == session and grant.transport == self.transport and not grant.background
                    and grant.application == application and window_identity(grant.window) == window_identity(window)
                    for grant in self.authorizations.grants.values())
        )
        app_approved = self._app_remembered(application) or (
            active_task is not None and application in active_task.application_approvals
        )
        full_task_already_approved = bool(
            policy.permission_mode == "full"
            and active_task
            and active_task.transport == self.transport
            and active_task.bundled_actions.issuperset(AUTHORIZATION_ACTIONS)
        )
        lifetime = policy.lifetime_seconds(self.transport)
        if full_task is not None:
            lifetime = max(0, int(full_task.expires_at - time.monotonic()))
        if policy.mode == "session":
            duration = "本次桌面控制会话"
            if lifetime is not None:
                duration += f"，最长 {lifetime // 60} 分钟"
        else:
            duration = f"{policy.minutes} 分钟"
        scope = (
            "本任务内已批准应用的窗口（含前台和后台）" if policy.permission_mode == "full" else
            "仅此窗口，含后台读取和控件操作" if background else "仅此窗口，前台操作"
        )
        bundled = policy.actions_for_window(window, background)
        included = "、".join(label for action, label in AUTHORIZATION_ACTIONS.items()
                             if action in policy.bundled_actions)
        decision = "once"
        scoped = self.scopes.enabled
        trust_revision = (self.scopes.trusted_sidekick_revision
                          if self._local_pinned_sidekick(window, background) else None)
        trusted_sidekick = (trust_revision is not None and self._trusted_observe_context(window))
        if trusted_sidekick:
            current_step.get().observation_grant = self._trusted_sidekick_receipt(
                application, window, "observe", "L1", background)
        elif trust_revision is not None:
            # A local trust preference is not blanket permission to observe
            # sensitive/unknown context. No remembered application or legacy
            # full task bundle can bypass this individual observation prompt.
            self.require_scope("sensitive_actions")
            if scoped:
                current_step.get().observation_grant = self._authorize_scope(
                    "observe", "观察应用窗口", window["title"] or window["process"],
                    PromptText("读取界面和窗口截图"), session=session, application=application,
                    risk="L3", boundary="foreground")
            else:
                self.approve(PromptText("观察应用窗口"), window["title"] or window["process"],
                             PromptText("读取界面和窗口截图"), risk="L3",
                             scope="sensitive_actions", require_confirmation=True)
        elif scoped:
            self._observe_scope(application, session, window, background)
        elif getattr(current_step.get(), "direct_revision", None):
            # Launch capability switches alone are not observation grants.
            self.approve(PromptText("观察应用窗口"), window["title"] or window["process"],
                         PromptText("读取界面和窗口截图"), risk="L1", require_confirmation=True)
        elif full_task is None and (not full_task_already_approved or not app_approved) and not (auto_select or same_task_window):
            if policy.permission_mode == "full":
                included = "所有可配置操作，按应用授权。识别到删除用户数据时逐次确认"
            action = "授权桌面窗口" + ("并切换到前台" if focus else "")
            target = window["title"] or window["process"]
            details = f"{application[0]} · {scope} · {duration} · 本任务一并批准：{included or '无'}。"
            risk = "L3" if policy.permission_mode == "full" else "L2"
            if app_approved:
                self.approve(action, target, details, risk)
            else:
                decision = self._approve_application(action, target, details, risk)
        selected = (self.observer.foreground_window(require_complete_identity=True) if require_complete_identity else self.observer.foreground_window()) if foreground else self.observer.window_info(window["hwnd"])
        if not selected or window_identity(selected) != window_identity(window) or selected["title"] != window["title"]:
            raise ActionRejected("The selected window changed during confirmation. Select it again.")
        self.require_running()
        if revision != self.application_revision or self._window_app(selected) != application:
            raise ActionRejected("The local application approval changed. Select the window again.")
        if (scoped != self.scopes.enabled or self.authorizations.policy() != policy
                or (trust_revision is not None and trust_revision != self.scopes.trusted_sidekick_revision)):
            raise ActionRejected("The authorization policy changed.", code="approval_unavailable")
        if decision == "remember":
            self._remember_app(application, revision)
        if topology is not None and topology != self._display_topology():
            raise WindowsObservationError("display_topology_changed", "The display layout changed. Select the window again.")
        self._check_window_lease_conflict(selected["hwnd"], lease_mode, caller_id)
        if focus:
            self._require_foreground_input_lock()
        if full_task is not None:
            if focus:
                self.observer.focus_window(selected["hwnd"], expected=selected)
            active = self.observer.foreground_window()
            if active and window_identity(active) == window_identity(selected):
                self.observer.reject_protected_focus(selected["hwnd"])
        binding = {"display_topology": topology} if topology is not None else {}
        grant = self.authorizations.issue(selected, self.transport, session, policy, background=background,
                                          application=application, owner_agent_id=caller_id,
                                          lease_mode=lease_mode, **binding)
        grant.scoped = scoped
        grant.trusted_sidekick = trusted_sidekick
        grant.trusted_sidekick_revision = trust_revision
        task = self.authorizations.valid_session(session, self.transport)
        if trust_revision is not None:
            # Trust is not the broad task permission mode, even when the
            # owner's legacy session policy is full. Keep this exact private
            # Step on action-specific checked receipts; no bundled grants.
            grant.bundled_actions = frozenset()
            task.bundled_actions = frozenset()
        if len(task.application_approvals) < 24:
            task.application_approvals.add(application)
        if focus and full_task is None:
            self.observer.focus_window(selected["hwnd"], expected=selected)
        active = self.observer.foreground_window()
        is_foreground = bool(active and window_identity(active) == window_identity(selected))
        return {
            "lease": grant.token, "desktop_session": session, "title": selected["title"], "process": selected["process"],
            "authorization": policy.mode, "expires_in": lifetime,
            "background": grant.background, "lease_mode": grant.lease_mode,
            "bundled_actions": [] if scoped or trust_revision is not None else sorted(grant.bundled_actions),
            "task_actions": [] if scoped or trust_revision is not None else sorted(policy.bundled_actions),
            "foreground": is_foreground,
            **({"activation": "focused" if is_foreground else "foreground_activation_failed"} if focus else {}),
        }

    def authorize_mcp_action(
        self, desktop_session: str | None, capability: str, action: str, target: str, details: str,
        *, always_confirm: bool = False, scoped_to: tuple[str, ...] | None = None, approval=None,
        on_task_created=None, application=None, boundary="",
    ) -> str:
        """Authorize a shared MCP task scope and apply the configured action policy."""
        if capability not in MCP_ACTIONS:
            raise ActionRejected("The requested MCP authorization category is unsupported.")
        scope = MCP_APPROVAL_SCOPES[capability]
        if self.scopes.enabled:
            self.require_running()
            self.require_scope(scope)
            return self._mcp_scope(desktop_session, capability, action, target, details, on_task_created,
                                   application, boundary, always_confirm)
        if scoped_to is not None and not always_confirm:
            details += "。同一任务下完全相同的参数可在五分钟内复用本次批准"
        self.require_running()
        self.require_scope(scope)
        approve = self.approve if approval is None else approval
        if approval is None and self.approval_settings.scope_only:
            approve = partial(self.approve, scope=scope)
        if self.full_access is not None:
            task = self._full_task(desktop_session)
            if capability not in task.bundled_actions:
                raise ActionRejected("This capability is unavailable in full-access Phase 1.")
            if always_confirm or scoped_to is not None:
                approve(action, target, details)
                self.require_running()
                self._full_task(desktop_session)
            return task.token
        policy = self.authorizations.policy()
        session = self.existing_mcp_task(desktop_session)

        if session is not None:
            task = self.authorizations.valid_session(session, self.transport)
            if not always_confirm and (capability in task.bundled_actions if scoped_to is None
                                       else task.allows_scope(capability, scoped_to)):
                return session
            approve(action, target, details)
            task = self.authorizations.valid_session(session, self.transport)
            if scoped_to is not None and not always_confirm:
                task.remember_scope(capability, scoped_to)
            return session

        session = secrets.token_urlsafe(24)
        included = "、".join(
            label for name, label in AUTHORIZATION_ACTIONS.items() if name in policy.bundled_actions
        )
        lifetime = policy.lifetime_seconds(self.transport)
        if policy.permission_mode == "full":
            included = "所有可配置的桌面、浏览器和文件操作；仅删除用户数据时逐次确认"
            if scoped_to is not None:
                included = "所有可配置的常规操作；单独绑定参数的操作须按各自的授权范围确认"
        confirmation = (
            f"本次操作：{action} · {details}。"
            f"同时为此 MCP 任务授权：{included or '无'}。"
            f"授权最长 {lifetime // 60} 分钟，到期或调用 end_desktop_session 后失效。"
        )
        approve(
            "首次授权 MCP 任务并" + action, target, confirmation,
            risk="L3" if policy.permission_mode == "full" else "L2",
        )
        task = self.authorizations.issue_session(session, self.transport, policy)
        if on_task_created is not None:
            on_task_created(session)
        if scoped_to is not None and not always_confirm:
            task.remember_scope(capability, scoped_to)
        return session

    def auto_authorize_mcp_action(
        self, desktop_session: str | None, capability: str, *, on_task_created=None,
    ) -> str:
        """Issue or reuse the MCP task scope for one action a local policy already allowed.

        Callers must decide that the prompt-free switch applies; this path never asks the owner.
        """
        if capability not in MCP_ACTIONS:
            raise ActionRejected("The requested MCP authorization category is unsupported.")
        self.require_running()
        self.require_scope(MCP_APPROVAL_SCOPES[capability])
        policy = self.authorizations.policy()
        session = self.existing_mcp_task(desktop_session)
        if session is not None:
            task = self.authorizations.valid_session(session, self.transport)
            if capability in task.bundled_actions:
                return session
            raise ActionRejected(
                "The current task scope does not include this action.", code="auto_approval_unavailable",
            )
        if capability not in policy.bundled_actions:
            raise ActionRejected(
                "The local authorization settings do not include this action.", code="auto_approval_unavailable",
            )
        session = secrets.token_urlsafe(24)
        self.authorizations.issue_session(session, self.transport, policy)
        if on_task_created is not None:
            on_task_created(session)
        return session

    def existing_mcp_task(self, desktop_session: str | None) -> str | None:
        if desktop_session is not None or not isinstance(self.transport, str):
            return desktop_session
        with self.authorizations.lock:
            selected = self.authorizations.select_session(None, self.transport)
            return selected if selected in self.authorizations.task_grants else None

    def end_session(self, desktop_session: str) -> dict:
        with self.authorizations.lock:
            session_leases = {
                lease_id
                for lease_id, grant in self.authorizations.grants.items()
                if grant.desktop_session == desktop_session
            }
        revoked = self.authorizations.end(desktop_session, self.transport)
        self.scopes.end_session(desktop_session)
        with self.authorizations.lock:
            active_leases = set(self.authorizations.grants.keys())
        stale_leases = [k for k in list(self.uia_delta_cache._leases) if k not in active_leases]
        self.uia_delta_cache.clear_leases(session_leases | set(stale_leases))
        self.trace_buffer.clear_session(desktop_session)
        return {"revoked_windows": revoked}

    @timed("policy_ms")
    def _grant(self, lease: str) -> WindowGrant:
        self.require_running()
        self.require_scope("window_grants")
        try:
            grant = self.authorizations.valid(lease, self.transport)
        except Exception:
            self.uia_delta_cache.clear_lease(lease)
            raise
        if grant.display_topology is not None and grant.display_topology != self._display_topology():
            with self.authorizations.lock:
                self.authorizations.grants.pop(lease, None)
            self.uia_delta_cache.clear_lease(lease)
            raise WindowsObservationError("display_topology_changed", "The display layout changed. Select the window again.")
        current = self.observer.window_info(grant.window["hwnd"])
        if not current or window_identity(current) != window_identity(grant.window):
            if self.full_access is not None:
                with self.authorizations.lock:
                    self.authorizations.grants.pop(lease, None)
                self.uia_delta_cache.clear_lease(lease)
            raise WindowsObservationError("window_unavailable", "The approved window closed or changed. Use list_windows.")
        if self._window_app(current) != grant.application or grant.application is None:
            if self.full_access is not None:
                with self.authorizations.lock:
                    self.authorizations.grants.pop(lease, None)
                self.uia_delta_cache.clear_lease(lease)
            raise ActionRejected("The local application or its approval changed. Select the window again.")
        trust_revision = getattr(grant, "trusted_sidekick_revision", None)
        if isinstance(trust_revision, str):
            if (not self._local_pinned_sidekick(current, grant.background)
                    or trust_revision != self.scopes.trusted_sidekick_revision):
                raise ActionRejected("Trusted local Sidekick approval was revoked.", code="approval_unavailable")
        if getattr(grant, "trusted_sidekick", False) is True:
            step = current_step.get()
            if (not self._local_pinned_sidekick(current, grant.background)
                    or not step.observation_grant or not self.scopes.valid(step.observation_grant)):
                raise ActionRejected("Trusted local Sidekick approval was revoked.", code="approval_unavailable")
            if not trusted_window_context(current):
                raise ActionRejected("The context is now sensitive or unknown. Select the window again for individual approval.",
                                     code="approval_unavailable")
        else:
            # An individually authorized sensitive observation covers only that
            # exact local context; do not re-use it for a different title.
            if isinstance(trust_revision, str) and current["title"] != grant.window["title"]:
                raise ActionRejected("The individually approved context changed. Select the window again.",
                                     code="approval_unavailable")
        if getattr(grant, "trusted_sidekick", False) is not True and self.scopes.enabled:
            self._observe_scope(grant.application, grant.desktop_session, current, grant.background)
        elif grant.scoped and getattr(grant, "trusted_sidekick", False) is not True:
            raise ActionRejected("Approval settings changed. Select the window again.", code="approval_unavailable")
        if self.control_target is not None:
            self.control_target(grant.window["process"])
        return grant

    def _trusted_live_focus(self, window):
        try:
            return self.observer.focused_element(window["hwnd"])
        except (WindowsObservationError, OSError, ValueError):
            return None

    def _trusted_observe_context(self, window):
        if not trusted_window_context(window) or not trusted_focus_context(window, self._trusted_live_focus(window)):
            return False
        try:
            tree = self.observer.inspect_ui(window["hwnd"], max_nodes=300, max_depth=18,
                                            include_offscreen=True, cancelled=self.require_running)
        except (WindowsObservationError, OSError, ValueError):
            return False
        return trusted_tree_context(window, tree)

    def _require_trusted_observe_context(self, lease, window, *, returned_tree=None):
        if current_step.get() is None:
            return
        grant = self._grant(lease)
        if getattr(grant, "trusted_sidekick", False) is True and (
                not self._trusted_observe_context(window)
                or (returned_tree is not None and not trusted_tree_context(window, returned_tree, complete=False))):
            grant.observation = None
            grant.semantic_observation = None
            raise ActionRejected("The focused context is sensitive or unknown. Select the window again for individual approval.",
                                 code="approval_unavailable")

    def _trusted_action_context(self, window, capability, details):
        if not trusted_window_context(window):
            return False
        focus = self._trusted_live_focus(window)
        if not trusted_focus_context(window, focus):
            return False
        if capability in {"notepad_text", "type_text"}:
            return trusted_text_focus(window, focus)
        if capability == "navigation_keys":
            return details in ROUTINE_KEYS
        if capability == "scroll":
            return focus.get("control_type") not in {"Slider", "Spinner", "ComboBox"}
        if capability == "window_state":
            return details in {"maximize", "minimize", "restore"}
        # A positive click has a separate fresh ancestry/identity gate.
        return capability == "click"

    @timed("policy_ms")
    def _approve_window_action(
        self, lease: str, capability: str, window: dict, action: str, details: str,
        *, high_risk_scope: str | None = None, trusted_click_checked: bool = False, trusted_scroll_checked: bool = False,
    ) -> None:
        grant = self._grant(lease)
        trusted_sidekick = getattr(grant, "trusted_sidekick", False) is True
        profile_guarded = isinstance(getattr(grant, "trusted_sidekick_revision", None), str)
        if profile_guarded and (not trusted_sidekick or not self._trusted_action_context(window, capability, details)):
            high_risk_scope = high_risk_scope or "sensitive_actions"
        if trusted_sidekick and capability == "click" and trusted_click_checked is not True:
            # Trust does not turn an arbitrary caller-supplied label into a safe
            # button. Only the internal fresh hit-path checks can set this flag.
            high_risk_scope = high_risk_scope or "sensitive_actions"
        if trusted_sidekick and capability == "scroll" and trusted_scroll_checked is not True:
            high_risk_scope = high_risk_scope or "sensitive_actions"
        batch = getattr(current_step.get(), "in_batch", False)
        if batch and (not trusted_sidekick or high_risk_scope or not self._trusted_action_context(window, capability, details)):
            raise ActionRejected("Batch requires a trusted low-risk action.", code="batch_risk")
        if self.scopes.enabled or trusted_sidekick or profile_guarded:
            if high_risk_scope:
                self.require_scope(high_risk_scope)
            high = high_risk_scope or capability in {"drag", "other_keys"} or window["process"].casefold() in {
                "systemsettings.exe", "regedit.exe", "control.exe", "mmc.exe", "powershell.exe", "pwsh.exe",
                "windowsterminal.exe", "cmd.exe", "conhost.exe", "wscript.exe", "wt.exe",
            }
            if capability in {"click", "background_invoke"}:
                high = high or requires_confirmation(details) or details == "未命名控件"
                if trusted_sidekick and (not isinstance(details, str) or not details.strip()
                        or re.search(r"支付|付款|转账|购买|删除|提交|\b(pay|purchase|submit|delete|checkout)\b", details, re.I)):
                    high = True
            risk = "L3" if high else "L2"
            if batch and high:
                raise ActionRejected("Individual approval required.", code="batch_risk")
            if trusted_sidekick and not high:
                category = WINDOW_CATEGORIES[capability]
                self._trusted_sidekick_receipt(grant.application, window, category, risk, grant.background)
                return
            if not self.scopes.enabled:
                self.approve(PromptText("确认敏感操作"), window["title"] or window["process"],
                             PromptText("{action} · {details}", action=action if isinstance(action, PromptText) else PromptText(action),
                                        details=details), risk="L3",
                             scope=high_risk_scope or "sensitive_actions", require_confirmation=True)
                return
            self._authorize_scope(WINDOW_CATEGORIES[capability], action, window["title"] or window["process"],
                                  details, session=grant.desktop_session, application=grant.application, risk=risk,
                                  boundary="background" if grant.background else "foreground")
            return
        if high_risk_scope is not None:
            self.approve(PromptText("确认敏感操作"), window["title"] or window["process"],
                         PromptText("{action} · {details}", action=action if isinstance(action, PromptText) else PromptText(action),
                                    details=details), risk="L3", scope=high_risk_scope)
        elif getattr(current_step.get(), "direct_revision", None):
            self.approve(action, window["title"] or window["process"], details, require_confirmation=True)
        elif capability not in self._grant(lease).bundled_actions:
            self.approve(action, window["title"] or window["process"], details)

    def _background_window(self, lease: str, expected_title: str | None = None) -> dict:
        grant = self._grant(lease)
        if not grant.background:
            raise ActionRejected(
                "Select this window again with background=true and approve access locally.",
                code="background_authorization_required",
            )
        window = self.observer.window_info(grant.window["hwnd"])
        if not window or window_identity(window) != window_identity(grant.window):
            raise ActionRejected("The authorized window has closed or changed identity.", code="window_unavailable")
        if window.get("minimized"):
            raise ActionRejected("Restore the authorized window locally before background control.", code="window_minimized")
        if expected_title is not None and window["title"] != expected_title:
            raise ActionRejected("The background window title changed. Inspect it again.", code="window_changed")
        return window

    @timed("uia_ms")
    def inspect_background(self, lease: str, max_nodes: int, max_depth: int, include_offscreen: bool = False) -> dict:
        window = self._background_window(lease)

        def check() -> None:
            self._background_window(lease, window["title"])

        result = request_background(
            "inspect", {"window": window, "max_nodes": max_nodes, "max_depth": max_depth,
                        "include_offscreen": include_offscreen, "service_pid": os.getpid()}, check,
        )
        return {**result, "window": self._background_window(lease, window["title"])}

    def control_background(self, lease: str, runtime_id: list[int], kind: str, args: dict) -> dict:
        self._require_writable_grant(lease)
        window = self._background_window(lease)

        def check() -> None:
            self._background_window(lease, window["title"])

        target = {"window": window, "runtime_id": runtime_id, "kind": kind, "service_pid": os.getpid()}
        control = request_background("describe", target, check)
        name = control.get("name") or control.get("automation_id") or PromptText("未命名控件")
        if kind in ("invoke", "toggle", "expand_collapse"):
            action = {
                "invoke": "后台触发控件", "toggle": "后台切换控件状态",
                "expand_collapse": "后台展开控件" if args.get("state") == "expanded" else "后台折叠控件",
            }[kind]
            high_risk_scope = control_approval_scope(name, control.get("automation_id"))
            self._approve_window_action(lease, "background_invoke", window, action, name,
                                        high_risk_scope=high_risk_scope)
        elif kind == "set_value":
            text = args["text"].replace("\r\n", "\n")
            if any(char != "\n" and not char.isprintable() for char in text):
                raise ActionRejected("Background text must be printable and may contain line breaks.")
            args = {"text": text}
            self._approve_window_action(
                lease, "background_edit", window, "后台替换控件内容", PromptText("{name} · {text}", name=name, text=text or PromptText("清空")),
                high_risk_scope="destructive_delete" if not text and control.get("has_value", True) else None,
            )
        elif kind == "scroll":
            self._approve_window_action(lease, "scroll", window, "后台滚动", name)
        check()

        def check_authorization() -> None:
            self._grant(lease)

        return request_background("perform", {**target, "expected": control, "args": args}, check_authorization)

    def focus(self, lease: str) -> dict:
        self._require_foreground_input_lock(lease)
        grant = self._grant(lease)
        target = self.observer.window_info(grant.window["hwnd"])
        if not target or window_identity(target) != window_identity(grant.window):
            raise WindowsObservationError("window_unavailable", "The approved window closed or changed. Use list_windows.")
        grant.observation = None
        if not self.observer.focus_window(target["hwnd"], expected=target):
            raise WindowsObservationError(
                "foreground_activation_failed", "Windows did not focus the approved window. Bring it forward locally.",
            )
        current = self.current(lease)
        return {"foreground": True, "title": current["title"], "process": current["process"]}

    def current(self, lease: str) -> dict:
        grant = self._grant(lease)
        window = self.observer.foreground_window()
        if not window or window_identity(window) != window_identity(grant.window):
            if not grant.background or self.full_access is not None:
                grant.observation = grant.semantic_observation = grant.uia_snapshot = None
            target = self.observer.window_info(grant.window["hwnd"])
            if not target or window_identity(target) != window_identity(grant.window):
                raise WindowsObservationError("window_unavailable", "The approved window closed or changed. Use list_windows.")
            if target.get("minimized"):
                raise WindowsObservationError("window_minimized", "The approved window is minimized. Restore and observe it again.")
            raise WindowsObservationError(
                "foreground_changed", "The approved window is in the background. Use focus_window and observe again before sending input.",
            )
        if self.full_access is not None:
            try:
                self.observer.reject_protected_focus(window["hwnd"])
            except (WindowsObservationError, MacOSPermissionError):
                self._discard_observation_cache(lease)
                raise
        return window

    def _same_target(self, lease: str, before: dict) -> dict:
        after = self.current(lease)
        self._same_geometry(before, after)
        if before["title"] != after["title"]:
            raise ActionRejected("The window title changed before input. Observe the new state again.", code="window_changed")
        return after

    def current_readonly(self, lease: str) -> dict:
        """Return the authorized window for read-only queries, tolerating a background lease."""
        try:
            return self.current(lease)
        except WindowsObservationError as error:
            if error.code != "foreground_changed":
                raise
            if not self._grant(lease).background:
                raise WindowsObservationError(
                    "foreground_changed",
                    "Read-only UI inspection requires a foreground lease or a background=true lease.",
                ) from None
            return self._background_window(lease)

    def delta_state(self, lease: str) -> dict:
        grant = self._grant(lease)
        window = self.observer.window_info(grant.window["hwnd"])
        if not window or window_identity(window) != window_identity(grant.window):
            return {}
        result = {"title": window["title"]}
        if window.get("minimized"):
            return result
        try:
            active = self.observer.foreground_window()
            if active and window_identity(active) == window_identity(window):
                focus = self.observer.focused_element(window["hwnd"])
                result["focus"] = None
                if focus and not focus.get("password"):
                    result["focus"] = {key: focus[key] for key in ("runtime_id", "name", "control_type") if key in focus}
                image, _ = self._guard_mac_observation(lease, self.observer.screenshot, window["hwnd"])
            elif grant.background:
                image, _ = self._guard_mac_observation(lease, self.observer.screenshot_background, window["hwnd"])
            else:
                return result
            self._grant(lease)
            current = self.observer.window_info(window["hwnd"])
            if current and window_identity(window) == window_identity(current):
                result["frame"] = hashlib.sha256(image).digest()
        except MacOSPermissionError:
            self._discard_observation_cache(lease)
            return {}
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError, OSError):
            pass
        return result

    def with_delta(self, lease: str, action, *args) -> dict:
        try:
            before = self.delta_state(lease)
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError, OSError):
            before = {}
        result = action(lease, *args)
        time.sleep(0.15)
        try:
            after = self.delta_state(lease)
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError, OSError):
            after = {}
        return {**result, "delta": action_delta(before, after)}

    def uia_element_ready(
        self,
        lease: str,
        *,
        name: str | None = None,
        automation_id: str | None = None,
        control_type: str | None = None,
        element_ref: str | None = None,
        runtime_id: list[int] | None = None,
    ) -> bool:
        """Lightweight readiness probe for UIA-targeted steps in adaptive wait mode."""
        try:
            window = self.current(lease)
            state = self.observer.inspect_state(
                window["hwnd"], max_nodes=48, max_depth=6, include_offscreen=False,
                cancelled=self.require_running,
            )
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError, MacOSPermissionError, OSError):
            return False
        elements = state.get("elements") or ()
        if runtime_id is not None:
            return any(el.get("runtime_id") == runtime_id for el in elements)
        if element_ref is not None:
            grant = self._grant(lease)
            saved = grant.observation or grant.semantic_observation or {}
            expected = (saved.get("element_refs") or {}).get(element_ref)
            if not expected:
                return False
            return any(
                el.get("runtime_id") == expected.get("runtime_id")
                or (el.get("name") == expected.get("name") and el.get("control_type") == expected.get("control_type"))
                for el in elements
            )
        for el in elements:
            if name and str(el.get("name") or "") != name:
                continue
            if automation_id and str(el.get("automation_id") or "") != automation_id:
                continue
            if control_type and str(el.get("control_type") or "") != control_type:
                continue
            return True
        return False

    def ocr_text_ready(
        self,
        lease: str,
        text: str,
        *,
        match: str = "contains",
        case_sensitive: bool = False,
        ocr_region: list[int] | None = None,
    ) -> bool:
        """Readiness probe for OCR-targeted steps using coarser intervals."""
        try:
            window = self.current(lease)
            ocr_result = self.observer.ocr_window(
                window["hwnd"], region=ocr_region, cancelled=self._approval_interrupted,
            )
            matches, _ = self._match_ocr_words(ocr_result, text, match=match, case_sensitive=case_sensitive)
            return bool(matches)
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError, MacOSPermissionError, OSError):
            return False

    def with_receipt(
        self, lease, action, args, mode, settle_ms, region, *, max_edge: int = 960, quality: int = 75,
        need_vision: bool = False, full_tree: bool = False, wait_mode: str = "fixed",
        include_screenshot: bool = True,
    ) -> dict:
        started = time.perf_counter()
        grant = self._grant(lease)
        try:
            before = self.current(lease)
        except WindowsObservationError as err:
            if not grant.background or err.code != "foreground_changed":
                raise
            before = self._background_window(lease)
        normalized_mode = "uia_delta" if mode in {"delta", None} else mode
        if need_vision and normalized_mode != "none":
            normalized_mode = "compact"
        if not include_screenshot and normalized_mode == "compact":
            normalized_mode = "uia_delta"
        result = action(lease, *args)
        failed = isinstance(result, dict) and result.get("failed_index") is not None
        if self.stopped.is_set():
            return {
                **result,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                "post_observation": {
                    "status": "aborted",
                    "post_observation_skipped": True,
                    "reason": "emergency_stop",
                },
            }
        if normalized_mode == "none":
            if isinstance(result, dict) and "elapsed_ms" not in result:
                return {**result, "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
            return result
        if not failed and settle_ms > 0:
            if wait_mode == "adaptive":
                # Adaptive post-action stabilization window: brief 50-80ms check instead of fixed 300ms sleep.
                cap_s = min(settle_ms, 60) / 1000.0
                time.sleep(cap_s)
            else:
                time.sleep(settle_ms / 1000)
        if normalized_mode == "compact":
            receipt = self._read_compact_receipt(lease, max_edge=max_edge, quality=quality)
            if need_vision and receipt.get("status") == "ok":
                receipt["vision_fallback"] = True
                receipt["vision_fallback_reason"] = "explicit_need_vision"
            return {**result, "elapsed_ms": round((time.perf_counter() - started) * 1000, 1), "post_observation": receipt}
        receipt = self._read_receipt(
            lease, before, normalized_mode, region,
            max_edge=max_edge, quality=quality, full_tree=full_tree, include_screenshot=include_screenshot,
        )
        return {**result, "elapsed_ms": round((time.perf_counter() - started) * 1000, 1), "post_observation": receipt}

    def _compact_element_summary(self, element: dict) -> dict:
        summary: dict = {}
        for key in ("name", "control_type", "automation_id", "element_ref", "rect", "enabled", "editable"):
            if key in element and element[key] not in ("", None):
                val = element[key]
                summary[key] = redact_text(val)[:120] if key == "name" and isinstance(val, str) else val
        if element.get("password"):
            summary["password"] = True
        return summary

    def _read_compact_receipt(self, lease: str, *, max_edge: int = 960, quality: int = 75) -> dict:
        if self.stopped.is_set():
            return {"status": "aborted", "post_observation_skipped": True, "reason": "emergency_stop"}
        try:
            window = self.current(lease)
            raw_image, meta = self.screenshot(lease)
            clamped_edge = max(256, min(960, int(max_edge)))
            clamped_quality = max(30, min(75, int(quality)))
            encoded, (width, height) = encode_capture(raw_image, "webp", clamped_quality, clamped_edge)
            obs_token = meta.get("observation")
            receipt: dict = {
                "status": "ok",
                "mode": "compact",
                "observation": obs_token,
                "title": redact_text(str(window.get("title") or ""))[:160],
                "foreground": True,
                "image_format": "webp",
                "width": width,
                "height": height,
                "image_base64": base64.b64encode(encoded).decode("ascii"),
            }
            try:
                focus = self._guard_mac_observation(lease, self.observer.focused_element, window["hwnd"], readback=True)
                if focus and not focus.get("password"):
                    receipt["focused_element"] = {
                        "name": redact_text(focus.get("name") or "")[:160],
                        "control_type": focus.get("control_type"),
                    }
            except MacOSPermissionError:
                raise
            except Exception:
                pass
            try:
                state = self._guard_mac_observation(lease, self.observer.inspect_state,
                    window["hwnd"], max_nodes=32, max_depth=6, include_offscreen=False,
                    cancelled=self.require_running,
                )
                elements = state.get("elements") or []
                compact_elems = [self._compact_element_summary(el) for el in elements[:32]]
                receipt["elements"] = compact_elems
                if obs_token:
                    with self.authorizations.lock:
                        grant = self.authorizations.grants.get(lease)
                        if grant is not None and isinstance(grant.observation, dict) and grant.observation.get("id") == obs_token:
                            grant.observation["elements"] = tuple(elements)
            except MacOSPermissionError:
                raise
            except Exception:
                pass
            return receipt
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError, MacOSPermissionError, OSError, ValueError) as error:
            return {
                "status": "skipped",
                "post_observation_skipped": True,
                "reason": getattr(error, "code", None) or "post_observation_unavailable",
                "message": str(error)[:160],
            }

    def _read_receipt(
        self, lease, before, mode, region, *, max_edge: int = 960, quality: int = 75, full_tree: bool = False,
        include_screenshot: bool = True,
    ) -> dict:
        try:
            grant = self._grant(lease)
            in_background = False
            try:
                window = self.current(lease)
            except WindowsObservationError as err:
                if not grant.background or err.code != "foreground_changed":
                    raise
                window = self._background_window(lease)
                in_background = True
            self._same_geometry(before, window)
            if in_background:
                if mode == "uia_delta":
                    try:
                        state = self.inspect_background(lease, max_nodes=48, max_depth=6, include_offscreen=False)
                    except BackgroundError as bg_err:
                        return {
                            "status": "skipped",
                            "post_observation_skipped": True,
                            "reason": bg_err.code or "background_uia_unavailable",
                            "message": str(bg_err)[:160],
                        }
                    elements = state.get("elements") or []
                    effective_count = count_effective_controls(elements)
                    encoded = self.uia_delta_cache.encode(
                        lease, state, window_meta=window, full_tree=full_tree,
                    )
                    return {
                        "status": "ok",
                        "mode": "uia_delta",
                        "title": redact_text(str(window.get("title") or ""))[:160],
                        "foreground": False,
                        "background": True,
                        "uia_dsl": encoded["dsl"],
                        "uia_mode": encoded["mode"],
                        "unchanged": encoded["unchanged"],
                        "node_count": encoded["node_count"],
                        "effective_controls": effective_count,
                        "vision_fallback": False,
                    }
                return {
                    "status": "ok",
                    "mode": "background",
                    "title": redact_text(str(window.get("title") or ""))[:160],
                    "foreground": False,
                    "background": True,
                }
            if mode == "ocr_region":
                result = self.ocr(lease, region)
                return {"status": "ok", "title": redact_text(window["title"]), "foreground": True,
                        "ocr_words": result["words"], "coordinate_space": result["coordinate_space"]}
            if mode == "uia_only":
                state = self._guard_mac_observation(lease, self.observer.inspect_state,
                    window["hwnd"], max_nodes=40, max_depth=6, include_offscreen=False,
                    cancelled=self.require_running,
                )
                return {
                    "status": "ok",
                    "mode": "uia_only",
                    "title": redact_text(window["title"])[:160],
                    "foreground": True,
                    "elements": [self._compact_element_summary(el) for el in (state.get("elements") or [])[:40]],
                }
            if mode == "uia_delta":
                try:
                    state = self._guard_mac_observation(lease, self.observer.inspect_state,
                        window["hwnd"], max_nodes=48, max_depth=6, include_offscreen=False,
                        cancelled=self.require_running,
                    )
                except WindowsObservationError as uia_err:
                    if uia_err.code not in {"uia_timeout", "uia_unavailable"}:
                        raise
                    if not include_screenshot:
                        return {
                            "status": "skipped",
                            "post_observation_skipped": True,
                            "reason": f"uia_error={uia_err.code}",
                            "vision_fallback": True,
                            "vision_fallback_reason": f"uia_error={uia_err.code}",
                        }
                    compact = self._read_compact_receipt(lease, max_edge=max_edge, quality=quality)
                    if compact.get("status") == "ok":
                        compact["vision_fallback"] = True
                        compact["vision_fallback_reason"] = f"uia_error={uia_err.code}"
                    return compact
                elements = state.get("elements") or []
                effective_count = count_effective_controls(elements)
                encoded = self.uia_delta_cache.encode(
                    lease, state, window_meta=window, full_tree=full_tree,
                )
                if effective_count <= 2:
                    if not include_screenshot:
                        return {
                            "status": "ok",
                            "mode": "uia_delta",
                            "title": redact_text(str(window["title"]))[:160],
                            "foreground": True,
                            "uia_dsl": encoded["dsl"],
                            "uia_mode": encoded["mode"],
                            "unchanged": encoded["unchanged"],
                            "node_count": encoded["node_count"],
                            "effective_controls": effective_count,
                            "vision_fallback": True,
                            "vision_fallback_reason": f"weak_uia_nodes={effective_count}",
                        }
                    compact = self._read_compact_receipt(lease, max_edge=max_edge, quality=quality)
                    if compact.get("status") == "ok":
                        compact["uia_dsl"] = encoded["dsl"]
                        compact["uia_mode"] = encoded["mode"]
                        compact["effective_controls"] = effective_count
                        compact["vision_fallback"] = True
                        compact["vision_fallback_reason"] = f"weak_uia_nodes={effective_count}"
                    return compact
                return {
                    "status": "ok",
                    "mode": "uia_delta",
                    "title": redact_text(str(window.get("title") or ""))[:160],
                    "foreground": True,
                    "uia_dsl": encoded["dsl"],
                    "uia_mode": encoded["mode"],
                    "unchanged": encoded["unchanged"],
                    "node_count": encoded["node_count"],
                    "effective_controls": effective_count,
                    "vision_fallback": False,
                }
            focus = self.observer.focused_element(window["hwnd"], readback=True)
            self._same_target(lease, window)
            result = {"status": "ok", "title": redact_text(window["title"]), "foreground": True}
            if focus and not focus.get("password"):
                result["focused_element"] = {"name": redact_text(focus.get("name") or "")[:160],
                                             "control_type": focus.get("control_type")}
                if focus.get("control_type") == "Document" and focus.get("readback"):
                    result["document_text_head"] = redact_text(focus["readback"])[:160]
            return result
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError, MacOSPermissionError, OSError) as error:
            return {
                "status": "skipped",
                "post_observation_skipped": True,
                "reason": getattr(error, "code", None) or "observation_unavailable",
                "code": getattr(error, "code", None) or "observation_unavailable",
            }

    def screenshot(self, lease: str, allow_background: bool = False) -> tuple[bytes, dict]:
        try:
            window = self.current(lease)
        except WindowsObservationError as error:
            if not allow_background or error.code != "foreground_changed":
                raise
            window = self._background_window(lease)
            self._grant(lease).observation = None
            png, metadata = self._guard_mac_observation(lease, self.observer.screenshot_background, window["hwnd"])
            after = self._background_window(lease, window["title"])
            self._same_geometry(window, after)
            return png, {**metadata, "observation": None, "foreground": False, "input_ready": False}
        self._require_trusted_observe_context(lease, window)
        png, metadata = self._guard_mac_observation(lease, self.observer.screenshot, window["hwnd"])
        after = self.current(lease)
        self._require_trusted_observe_context(lease, after)
        if window["rect"] != after["rect"] or window.get("dpi") != after.get("dpi") or window["title"] != after["title"]:
            raise ActionRejected("The window moved during capture. Capture a new observation.", code="stale_observation")
        snapshot = secrets.token_urlsafe(18)
        self._grant(lease).semantic_observation = None
        self._grant(lease).observation = {
            "id": snapshot, "time": time.monotonic(), "window": after,
            "image": png, "rect": metadata["rect"], "scope": metadata.get("scope"), "metadata": metadata,
        }
        return png, {"observation": snapshot, **metadata, "foreground": True, "input_ready": True}

    def inspect(self, lease: str, maximum: int = 100, depth: int = 8, include_offscreen: bool = False) -> dict:
        window = self.current(lease)
        self._require_trusted_observe_context(lease, window)
        tree = self._guard_mac_observation(lease, self.observer.inspect_ui,
            window["hwnd"], max_nodes=maximum, max_depth=depth,
            include_offscreen=include_offscreen, cancelled=self.require_running,
        )
        self._require_trusted_observe_context(lease, self.current(lease), returned_tree=tree)
        return tree

    def inspect_state(self, lease: str, maximum: int = 120, depth: int = 12, include_offscreen: bool = False,
                      *, include_document_text: bool = True) -> dict:
        window = self.current(lease)
        self._require_trusted_observe_context(lease, window)
        options = {} if include_document_text else {"include_document_text": False}
        result = self._guard_mac_observation(lease, self.observer.inspect_state,
            window["hwnd"], max_nodes=maximum, max_depth=depth,
            include_offscreen=include_offscreen, cancelled=self.require_running, **options,
        )
        self._require_trusted_observe_context(lease, self._same_target(lease, window), returned_tree=result)
        return {"window": window, **result}

    def observe_window(
        self, lease: str, include_screenshot: bool = True, include_text: bool = True, allow_background: bool = False,
        max_depth: int | None = None, include_offscreen: bool = False, max_nodes: int | None = None,
        *, include_document_text: bool = True,
    ) -> tuple[bytes | None, dict]:
        if not include_screenshot and not include_text:
            raise WindowsObservationError("invalid_observation", "Request a screenshot, accessibility state, or both.")
        if not include_text:
            return self.screenshot(lease, allow_background)
        try:
            window = self.current(lease)
        except WindowsObservationError as error:
            if not allow_background or error.code != "foreground_changed":
                raise
            depth = 10 if max_depth is None else max_depth
            if not include_screenshot:
                return None, {"accessibility": self.inspect_background(lease, max_nodes or 100, depth, include_offscreen)}
            try:
                state = self.inspect_background(lease, max_nodes or 100, depth, include_offscreen)
                details = {"accessibility": state}
            except BackgroundError as unavailable:
                details = {
                    "accessibility": None,
                    "accessibility_error": {"code": unavailable.code, "message": str(unavailable)},
                }
            image, metadata = self.screenshot(lease, allow_background)
            if state_window := (details["accessibility"] or {}).get("window"):
                self._background_window(lease, state_window["title"])
            return image, {**metadata, **details}
        try:
            options = {} if include_document_text else {"include_document_text": False}
            state = self.inspect_state(lease, maximum=max_nodes or 120, depth=12 if max_depth is None else max_depth,
                                       include_offscreen=include_offscreen, **options)
        except WindowsObservationError as error:
            if not include_screenshot or error.code not in {"uia_timeout", "uia_unavailable"}:
                raise
            self._same_target(lease, window)
            image, metadata = self.screenshot(lease)
            return image, {**metadata, "accessibility": None, "accessibility_error": {"code": error.code, "message": str(error)}}
        refs = {}
        annotated = []
        for element in state["elements"]:
            if (len(refs) < 48 and element.get("runtime_id") and element.get("enabled")
                    and not element.get("offscreen") and not element.get("password") and not element.get("is_pwd")):
                ref = "e_" + secrets.token_urlsafe(12)
                refs[ref] = element
                element = {**element, "element_ref": ref}
            annotated.append(element)
        state = {**state, "elements": annotated}
        semantic = {"element_refs": refs, "time": time.monotonic(), "window": window,
                    "focus": focus_identity(state.get("focused_element") or {})}
        if not include_screenshot:
            if current_step.get() is None:
                self._same_target(lease, window)
                self._grant(lease).observation = None
                self._grant(lease).semantic_observation = semantic
                return None, {"accessibility": state}
            after = self._same_target(lease, window)
            snapshot = secrets.token_urlsafe(18)
            image = None
            observation = {"observation": snapshot, "rect": list(after["rect"]), "foreground": True, "input_ready": True}
            self._grant(lease).observation = {
                **semantic, "id": snapshot, "image": None,
                "rect": observation["rect"], "metadata": observation, "scope": None,
            }
        else:
            image, observation = self.screenshot(lease)
        self._same_target(lease, window)
        grant, saved = self._observation(lease, observation["observation"], window)
        saved["elements"] = tuple(state["elements"])
        saved["element_refs"] = refs
        saved["weak_uia"] = weak_uia_window(state["window"], state["elements"])
        saved["focus"] = semantic["focus"]
        grant.semantic_observation = semantic
        return image, {**observation, "accessibility": state}

    def focus_element(self, lease: str, runtime_id: list[int]) -> dict:
        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        profile_guarded = (current_step.get() is not None and
                           isinstance(getattr(self._grant(lease), "trusted_sidekick_revision", None), str))
        if profile_guarded or (self.scopes.enabled and not any(g["scope"]["action"] == "click" for g in self._request.receipts)):
            self._approve_window_action(lease, "click", window, "聚焦输入控件", PromptText("切换键盘焦点"))
            self._same_target(lease, window)
        if not self.observer.focus_element(window["hwnd"], runtime_id):
            raise ActionRejected(
                "Windows could not verify keyboard focus on that control.", code="focus_unverified", outcome_unknown=True,
            )
        try:
            self._same_target(lease, window)
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError) as error:
            raise ActionRejected(
                "The window changed after Windows attempted to focus the control.",
                code="focus_unverified", outcome_unknown=True,
            ) from error
        return {"focused": True}

    def verify_visible(
        self, lease: str, name: str | None, timeout: int = 0, expected: bool = True, *,
        automation_id: str | None = None, control_type: str | None = None,
    ) -> dict:
        deadline = time.monotonic() + timeout
        batch = current_batch.get()
        if batch is not None:
            deadline = min(deadline, batch.deadline)
        while True:
            grant = self._grant(lease)
            try:
                window = self.current(lease)
                state = self.observer.find_exact(window["hwnd"], name, automation_id, top_level_only=True,
                                                 control_type=control_type)
                self._same_target(lease, window)
            except WindowsObservationError as err:
                if err.code != "foreground_changed":
                    raise
                if not grant.background:
                    raise WindowsObservationError(
                        "foreground_changed",
                        "Read-only UI inspection requires a foreground lease or a background=true lease.",
                    ) from None
                window = self._background_window(lease)
                state = self.inspect_background(lease, max_nodes=120, max_depth=10, include_offscreen=False)
                state.setdefault("truncated", False)
                self._background_window(lease, window["title"])
            visible = any(
                (name is None or item.get("name") == name)
                and (automation_id is None or item.get("automation_id") == automation_id)
                and (control_type is None or item.get("control_type") == control_type)
                and not item.get("offscreen")
                for item in state["elements"]
            )
            remaining = deadline - time.monotonic()
            if (visible and expected) or (not visible and not expected and not state["truncated"]) or remaining <= 0:
                return {"visible": visible, "scan_truncated": state["truncated"]}
            time.sleep(min(remaining, 0.25))

    def interact_wait(
        self, lease: str, action, args: tuple, name: str | None, seconds: int, expected: bool,
        automation_id: str | None = None, control_type: str | None = None,
    ) -> dict:
        before = self.verify_visible(lease, name, expected=expected, automation_id=automation_id,
                                     control_type=control_type)
        if before["visible"] == expected and (expected or not before["scan_truncated"]):
            return {"executed": False, "matched": True, "verification": "The requested state was already present."}
        outcome = action(lease, *args)
        try:
            after = self.verify_visible(lease, name, seconds, expected, automation_id=automation_id,
                                        control_type=control_type)
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError):
            return {"executed": True, "action": outcome, "matched": None,
                    "verification": "The action was sent. Observe the result before taking another action. "
                                    "Select a separate window if the action opened one."}
        matched = after["visible"] == expected and (expected or not after["scan_truncated"])
        result = {"executed": True, "action": outcome, "matched": matched, **after}
        if not matched:
            result["verification"] = "The requested change was not confirmed. Observe before taking another action."
        return result

    def ocr(self, lease: str, region: list[int] | None = None, observation: str | None = None) -> dict:
        window = self.current(lease)
        started = time.perf_counter()
        if observation is None:
            result = self.observer.ocr_window(window["hwnd"], region=region, cancelled=self._approval_interrupted)
        else:
            _, saved = self._observation(lease, observation, window)
            if saved["image"] is None:
                raise ActionRejected("OCR requires an image.", code="invalid_observation")
            result = self.observer.ocr_image(saved["image"], saved["metadata"], region=region,
                                             cancelled=self._approval_interrupted)
            result["capture"] = saved["metadata"]
            # Reusing a lease observation performs no screenshot; make that explicit
            # so the phase audit and callers can assert capture_ms == 0.
            result["capture_ms"] = 0
        self._same_target(lease, window)
        return {**result, "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)}

    def ocr_capture(self, lease: str, image: bytes, metadata: dict, region: list[int] | None = None) -> dict:
        foreground = metadata.get("foreground", True)
        window = self.current(lease) if foreground else self._background_window(lease)
        started = time.perf_counter()
        try:
            result = self.observer.ocr_image(image, metadata, region=region, cancelled=self._approval_interrupted)
        except WindowsObservationError as error:
            result = {"status": "unavailable", "code": error.code, "stage": error.ocr_stage or "recognize"}
        else:
            result = {"status": "ok", **result}
        result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
        if foreground:
            self._same_target(lease, window)
        else:
            if result.get("status") == "ok" and result.get("coordinate_space") != "screen_physical_pixels":
                result["coordinate_space"] = "capture_pixels"
            self._same_geometry(window, self._background_window(lease, window["title"]))
        return result

    def match_template(
        self, lease: str, image: bytes, metadata: dict, template_path: str,
        threshold: float = 0.80, scales: list[float] | None = None,
    ) -> dict:
        foreground = metadata.get("foreground", True)
        window = self.current(lease) if foreground else self._background_window(lease)
        template_bytes = validate_template_path(template_path)
        result = self.observer.match_template(
            image, metadata, template_bytes, threshold=threshold, scales=scales,
            cancelled=self._approval_interrupted,
        )
        if foreground:
            self._same_target(lease, window)
        else:
            if result.get("status") == "ok" and result.get("coordinate_space") != "screen_physical_pixels":
                result["coordinate_space"] = "capture_pixels"
            self._same_geometry(window, self._background_window(lease, window["title"]))
        return {"status": "ok", **result}

    def match(
        self, lease: str, name: str | None, automation_id: str | None, control_type: str | None = None,
        structured: bool = False,
    ) -> dict:
        if not name and not automation_id and control_type is None:
            raise ActionRejected("Specify an exact UIA name, automation ID, or control type.")
        grant = self._grant(lease)
        try:
            window = self.current(lease)
            result = self.observer.find_exact(window["hwnd"], name, automation_id,
                                              top_level_only=structured, control_type=control_type)
            self._same_target(lease, window)
        except WindowsObservationError as err:
            if err.code != "foreground_changed":
                raise
            if not grant.background:
                raise WindowsObservationError(
                    "foreground_changed",
                    "Read-only UI inspection requires a foreground lease or a background=true lease.",
                ) from None
            window = self._background_window(lease)
            result = self.inspect_background(lease, max_nodes=120, max_depth=10, include_offscreen=False)
            result.setdefault("truncated", False)
            self._background_window(lease, window["title"])
        matches = [
            element for element in result["elements"]
            if (not name or element.get("name") == name)
            and (not automation_id or element.get("automation_id") == automation_id)
            and (control_type is None or element.get("control_type") == control_type)
            and element.get("enabled") and not element.get("offscreen") and not element.get("password")
        ]
        if len(matches) == 1 and matches[0].get("runtime_id"):
            return {**matches[0], "scan_truncated": True} if result["truncated"] else matches[0]
        if result["truncated"] and not matches:
            raise ActionRejected("The UIA scan was incomplete. Use a fresh screenshot for a scoped click.", code="uia_unavailable")
        raise ActionRejected("The UIA selector must match exactly one visible, enabled element.", code="control_unavailable")

    def match_adapter(self, lease: str, key: str) -> dict:
        window = self.current(lease)
        if self.full_access is not None:
            raise ActionRejected("Use a UI Automation selector in full access.", code="adapter_selector_missing")
        grant = self._grant(lease)
        if grant.application is None:
            raise ActionRejected("The window has no verified application identity.", code="adapter_selector_missing")
        identity = grant.application
        path = self.application_policy_path.with_name("adapter_registry.json")
        selector = load_adapter_selector(path, identity, window["class_name"], key)
        self._same_target(lease, window)
        return self.match(lease, *selector, structured=True)

    def _click_element_background(
        self,
        lease: str,
        name: str | None,
        automation_id: str | None,
        runtime_id: list[int] | None,
        observation: str | None,
        element_ref: str | None,
        control_type: str | None,
    ) -> dict:
        if observation is not None:
            raise ActionRejected(
                "Background UIA element clicks do not use screenshot observations.",
                code="background_authorization_required",
            )
        window = self._background_window(lease)
        grant = self._grant(lease)
        matched_control: dict | None = None
        if element_ref is not None:
            if any(value is not None for value in (name, automation_id, runtime_id, control_type)):
                raise ActionRejected("Use an element reference without other selectors.")
            saved = grant.semantic_observation
            refs = (saved or {}).get("element_refs", {})
            matched_control = refs.get(element_ref) if saved and time.monotonic() - saved["time"] <= 20 else None
            if matched_control is None:
                raise ActionRejected("Choose a reference from the latest observation for this lease.", code="stale_observation")
            runtime_id = matched_control.get("runtime_id")
        if runtime_id is None:
            bg_state = self.inspect_background(lease, max_nodes=120, max_depth=10, include_offscreen=False)
            matches = [
                el for el in bg_state.get("elements") or ()
                if (name is None or el.get("name") == name)
                and (automation_id is None or el.get("automation_id") == automation_id)
                and (control_type is None or el.get("control_type") == control_type)
                and el.get("runtime_id")
                and el.get("enabled", True)
                and not el.get("offscreen", False)
            ]
            if not matches:
                raise ActionRejected("No matching background UIA control was found.", code="control_not_found")
            if len(matches) > 1:
                raise ActionRejected(f"Multiple ({len(matches)}) background UIA controls matched.", code="ambiguous_control")
            matched_control = matches[0]
            runtime_id = matched_control["runtime_id"]
        elif any(value is not None for value in (name, automation_id, control_type)):
            raise ActionRejected("Use a runtime ID without other selectors.")

        ctype = (control_type or (matched_control or {}).get("control_type") or "")
        if ctype == "CheckBox":
            kind, args = "toggle", {}
        elif ctype == "ComboBox":
            kind, args = "expand_collapse", {"state": "expanded"}
        else:
            kind, args = "invoke", {}
        res = self.control_background(lease, runtime_id, kind, args)
        return {**res, "background": True, "window": window}

    def click_element(
        self, lease: str, name: str | None, automation_id: str | None,
        runtime_id: list[int] | None = None, observation: str | None = None, element_ref: str | None = None,
        control_type: str | None = None,
    ) -> dict:
        grant = self._grant(lease)
        try:
            window = self.current(lease)
        except WindowsObservationError as err:
            if not grant.background or err.code != "foreground_changed":
                raise
            return self._click_element_background(
                lease, name, automation_id, runtime_id, observation, element_ref, control_type,
            )
        self._require_foreground_input_lock(lease, window=window)
        expected = None
        if element_ref is not None:
            if any(value is not None for value in (name, automation_id, runtime_id, control_type)):
                raise ActionRejected("Use an element reference without other selectors.")
            grant = self._grant(lease)
            saved = grant.observation if observation is not None else grant.semantic_observation
            refs = (saved or {}).get("element_refs", {})
            expected = refs.get(element_ref)
            if expected is None and observation is not None and re.fullmatch(r"e[1-9][0-9]?", element_ref):
                choices = list(refs.values())
                index = int(element_ref[1:]) - 1
                expected = choices[index] if index < len(choices) else None
            if expected is None or (observation is not None and saved["id"] != observation):
                raise ActionRejected("Choose a reference from the latest observation for this lease.", code="stale_observation")
            if time.monotonic() - saved["time"] > 20:
                raise ActionRejected("Observe the window again.", code="stale_observation")
            self._same_geometry(saved["window"], window)
            if saved.get("focus") and any(saved["focus"]):
                if focus_identity(self.observer.focused_element(window["hwnd"]) or {}) != saved["focus"]:
                    grant.observation = grant.semantic_observation = None
                    raise ActionRejected("Keyboard focus changed.", code="stale_observation")
            runtime_id = expected["runtime_id"]
            if current_step.get() is not None:
                # Keep this click inside the same interruptible input path as a coordinate click.
                return self._click_observed_element(lease, window, runtime_id, observation)
        if runtime_id is None:
            if observation is not None:
                raise ActionRejected("Use a runtime ID or element reference with an observation token.")
            expected = self.match(lease, name, automation_id, control_type, control_type is not None)
            runtime_id = expected["runtime_id"]
        elif any(value is not None for value in (name, automation_id, control_type)):
            raise ActionRejected("Use a runtime ID without other selectors.")

        def check():
            self._same_target(lease, window)

        grant = self._grant(lease)
        if observation is not None:
            _, saved = self._observation(lease, observation, window)
            candidates = [item for item in saved.get("elements", ()) if item.get("runtime_id") == runtime_id]
            if len(candidates) != 1:
                raise ActionRejected("Choose a runtime ID from the current observation.", code="stale_observation")
            expected = candidates[0]
        request = {"window": window, "runtime_id": runtime_id, "service_pid": os.getpid()}
        try:
            live = request_background("foreground_describe", request, check)
        except BackgroundError as error:
            raise ActionRejected(str(error), code=error.code) from error
        if expected is not None and any(
            expected.get(key) != live.get(key) for key in ("runtime_id", "name", "automation_id", "control_type")
        ):
            raise ActionRejected("The selected element changed.", code="control_changed")
        label = live["name"] or live["automation_id"] or PromptText("未命名控件")
        point = None
        hit = None
        if not live["native"] and observation is not None:
            return self._click_observed_element(lease, window, runtime_id, observation)
        left, top, right, bottom = live["rect"]
        if left >= right or top >= bottom:
            raise ActionRejected("The selected element has no clickable bounds.", code="control_unavailable")
        center = ((left + right) // 2, (top + bottom) // 2)
        self._check_point(window, *center)
        hit = self.observer.elements_at_point(window["hwnd"], *center)
        if not any(item["runtime_id"] == runtime_id for item in hit) or any(item.get("password") for item in hit):
            raise ActionRejected("Another control covers the selected element.", code="point_obscured")
        if not live["native"]:
            point = center
        grant.observation = None
        high_risk_scope = control_approval_scope(live["name"], live["automation_id"])
        covering = confirmation_control(hit or [])
        if covering is not None:
            covering_scope = control_approval_scope(covering.get("name"), covering.get("automation_id"))
            if high_risk_scope is not None and covering_scope is not None:
                self.require_scope(covering_scope)
            high_risk_scope = high_risk_scope or covering_scope
        if point is None:
            # Native delivery can act without a real pointer. Treat recognizably
            # sensitive window/ancestor labels as context for the existing L3
            # gate, without changing the original physical-candidate policy.
            context_scopes = native_context_scopes(window, hit)
            if context_scopes is None:
                raise ActionRejected("The native control context is ambiguous, sensitive, or incomplete.",
                                     code="unsupported_control")
            for context_scope in context_scopes:
                if high_risk_scope is not None and high_risk_scope != context_scope:
                    self.require_scope(context_scope)
                high_risk_scope = high_risk_scope or context_scope
        safe_tab = live["native"] and live["control_type"] == "TabItem" and window["process"].casefold() == "notepad.exe"
        if getattr(grant, "trusted_sidekick", False) is True:
            high_risk_scope = self._trusted_pointer_risk(window, hit, high_risk_scope, expected_control=live)
            # Even the pre-existing safe Notepad tab shortcut must generate a
            # checked trust receipt. It cannot skip the action audit/revocation.
            self._approve_window_action(lease, "click", window, "点击 UI 控件", label, high_risk_scope=high_risk_scope,
                                        trusted_click_checked=high_risk_scope is None)
        elif self.scopes.enabled or high_risk_scope or not (safe_tab and self._auto_app(window, grant.application)):
            self._approve_window_action(lease, "click", window, "点击 UI 控件", label, high_risk_scope=high_risk_scope)
        check()
        if point is None:
            committed = False
            try:
                # Provider preparation is inert. The actual one-shot commit stays
                # within the foreground guard and the existing lease owner gate.
                with ForegroundGuard(tuple(window["rect"]), overlay=False, target_hwnd=window["hwnd"],
                                     takeover_pause=getattr(current_step.get(), "takeover_pause", True)) as guard:
                    def check_guard():
                        if guard.interrupted.is_set():
                            raise ActionRejected("Local foreground input interrupted the action.", code="user_takeover",
                                                 pause_cause=getattr(getattr(guard, "takeover", None), "reason", None))
                        if not guard.healthy:
                            raise ActionRejected("The foreground guard stopped.", code="foreground_guard_unavailable")
                        if not committed and guard.changed.is_set():
                            raise ActionRejected("The target changed before delivery.", code="control_changed")
                        if any(user32.GetAsyncKeyState(key) & 0x8000 for key in PHYSICAL_INPUTS):
                            raise ActionRejected("Release the keys and mouse buttons before retrying.", code="physical_input_active")

                    def check_delivery():
                        self.require_running()
                        check_guard()
                        if not committed:
                            self._same_geometry(window, self.current(lease))

                    def commit_delivery(send):
                        nonlocal committed
                        self._same_target(lease, window)
                        self._check_point(window, *center)
                        if self.observer.elements_at_point(window["hwnd"], *center) != hit:
                            raise ActionRejected("The control under the pointer changed before delivery.", code="control_changed")
                        self.require_running()
                        def deliver():
                            nonlocal committed
                            check_guard()
                            guard.started_input = True
                            committed = True
                            send()
                        if self.hub is None:
                            deliver()
                        else:
                            owner, session = self._caller_identity()
                            try:
                                self.hub.deliver_foreground(owner, session, deliver)
                            except PermissionError as error:
                                if committed:
                                    raise
                                raise ActionRejected("The foreground lock is no longer owned by this session.", code="LOCK_HELD") from error
                    return request_background("foreground_click", {**request, "expected": live,
                                              "expected_hit": foreground_hit_signature(hit)}, check_delivery,
                                              commit=commit_delivery)
            except Exception as error:
                if committed or getattr(error, "code", None) == "action_outcome_unknown":
                    raise ActionRejected("The control may have received the action. Inspect before repeating it.",
                                         code="action_outcome_unknown", outcome_unknown=True) from error
                if isinstance(error, BackgroundError):
                    raise ActionRejected(str(error), code=error.code) from error
                if isinstance(error, OSError):
                    raise ActionRejected("The foreground guard could not start.", code="foreground_guard_unavailable") from error
                raise
        self._mouse(
            lease, window, *point, button_events("left", 1),
            lambda: self.observer.elements_at_point(window["hwnd"], *point) == hit,
            mac_action=("click", "left", 1),
        )
        return {"delivered": True, "method": "physical_click"}

    def invoke_observed_button(self, lease: str, observation: str, element_ref: str) -> dict:
        """A Sidekick-only, explicit semantic click; never moves the physical pointer."""
        step = current_step.get()
        if (step is None or step.lease != lease or step.snapshot != observation
                or step.target_identity is None or step.monitor is None or step.dispatched):
            raise ActionRejected("Semantic invocation needs a fresh pinned Sidekick step.", code="stale_observation")
        step.validate()
        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        _, saved = self._observation(lease, observation, window)
        target = saved.get("element_refs", {}).get(element_ref)
        if (not target or not target.get("enabled") or target.get("offscreen") or not target.get("runtime_id")
                or not semantic_button_allowed(window, target)):
            raise ActionRejected("Only named, visible, non-sensitive buttons are supported for semantic invocation.",
                                 code="semantic_invoke_unsupported")
        runtime_id = target["runtime_id"]
        if sum(item.get("runtime_id") == runtime_id for item in saved.get("elements", ())) != 1:
            raise ActionRejected("The semantic target is not unique.", code="control_changed")
        rect = target.get("rect")
        if not isinstance(rect, (list, tuple)) or len(rect) != 4 or rect[2] <= rect[0] or rect[3] <= rect[1]:
            raise ActionRejected("The button has no verified visible bounds.", code="semantic_invoke_unsupported")
        center = ((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2)

        def guard_check():
            step.check()
            if step.monitor.interrupted.is_set():
                raise ActionRejected("Local foreground input interrupted the action.", code="user_takeover",
                                     outcome_unknown=step.dispatched,
                                     pause_cause=getattr(getattr(step.monitor, "takeover", None), "reason", None))
            if not step.monitor.healthy:
                raise ActionRejected("The foreground guard stopped.", code="foreground_guard_unavailable",
                                     outcome_unknown=step.dispatched)
            if any(user32.GetAsyncKeyState(key) & 0x8000 for key in PHYSICAL_INPUTS):
                raise ActionRejected("Release the keys and mouse buttons.", code="physical_input_active",
                                     outcome_unknown=step.dispatched)

        def checked_hit():
            guard_check()
            step.validate()
            self._check_point(window, *center)
            hit = self.observer.elements_at_point(window["hwnd"], *center)
            matched = [item for item in hit if item.get("runtime_id") == runtime_id]
            if (len(matched) != 1 or element_identity(matched[0]) != element_identity(target)
                    or not matched[0].get("enabled") or matched[0].get("offscreen")
                    or any(item.get("password") for item in hit)):
                raise ActionRejected("The button changed, is obscured, or is sensitive.", code="control_changed")
            if not semantic_button_allowed(window, matched[0], hit):
                raise ActionRejected("The visible button context is not supported for semantic invocation.",
                                     code="semantic_invoke_unsupported")
            return hit

        hit = checked_hit()
        request = {"window": window, "runtime_id": runtime_id, "service_pid": os.getpid()}
        try:
            live = request_background("foreground_describe", request, guard_check)
            if (live.get("native") is not True or live.get("method") != "Invoke"
                    or live.get("control_type") != "Button"
                    or any(live.get(key) != target.get(key) for key in
                           ("runtime_id", "name", "automation_id", "control_type", "rect"))):
                raise ActionRejected("The selected button does not expose the approved Invoke pattern.",
                                     code="semantic_invoke_unsupported")
            self._approve_pointer(
                lease, window, observation, [center], "click",
                PromptText("语义触发 UI 按钮（不移动鼠标）"), target["name"], target_path=hit, expected_control=target,
            )
            if checked_hit() != hit:
                raise ActionRejected("The approved button ancestry changed.", code="control_changed")
            def commit(send):
                if checked_hit() != hit or step.dispatched:
                    raise ActionRejected("The approved button changed before dispatch.", code="control_changed")
                def gated_send():
                    # Step.commit owns the single foreground lease and delivery watermark.
                    guard_check()
                    send()
                step.commit(gated_send)
            return request_background("foreground_click",
                                      {**request, "expected": live, "semantic_only": True,
                                       "expected_hit": foreground_hit_signature(hit)},
                                      guard_check, commit=commit)
        except Exception as error:
            if step.dispatched or getattr(error, "code", None) == "action_outcome_unknown":
                raise ActionRejected("The button may have received the action. Inspect before repeating it.",
                                     code="action_outcome_unknown", outcome_unknown=True) from error
            if isinstance(error, BackgroundError):
                raise ActionRejected(str(error), code=error.code) from error
            raise

    def _click_observed_element(self, lease: str, window: dict, runtime_id: list[int], observation: str) -> dict:
        _, saved = self._observation(lease, observation, window)
        matches = [item for item in saved.get("elements", ()) if item.get("runtime_id") == runtime_id]
        if len(matches) != 1:
            raise ActionRejected(
                "Choose one runtime ID from the latest combined foreground observe_window result.", code="stale_observation",
            )
        target = matches[0]
        rect = target.get("rect")
        if not target.get("enabled") or target.get("offscreen") or target.get("password") or not rect:
            raise ActionRejected("Choose a visible enabled non-password control from observe_window.", code="control_unavailable")
        left, top, right, bottom = rect
        if left >= right or top >= bottom:
            raise ActionRejected("The observed control has no clickable bounds.", code="control_unavailable")
        x, y = (left + right) // 2, (top + bottom) // 2
        self._check_point(window, x, y)
        hit = self.observer.elements_at_point(window["hwnd"], x, y)
        live = [item for item in hit if item.get("runtime_id") == runtime_id]
        if (
            len(live) != 1 or element_identity(live[0]) != element_identity(target)
            or not live[0].get("enabled") or live[0].get("offscreen") or any(item.get("password") for item in hit)
        ):
            raise ActionRejected(
                "The observed control changed or is obscured. Capture a new observe_window result.", code="control_changed",
            )
        label = target.get("name") or target.get("automation_id") or PromptText("未命名控件")
        covering = confirmation_control(hit)
        high_risk_scope = control_approval_scope(target.get("name"), target.get("automation_id"))
        if covering is not None:
            covering_scope = control_approval_scope(covering.get("name"), covering.get("automation_id"))
            if high_risk_scope is not None and covering_scope is not None:
                self.require_scope(covering_scope)
            high_risk_scope = high_risk_scope or covering_scope
            if covering is not live[0]:
                label += f" · {covering.get('name') or covering.get('automation_id')}"
        self._approve_pointer(
            lease, window, observation, [(x, y)], "click", "点击 UI 控件", label,
            high_risk_scope=high_risk_scope, target_path=hit, expected_control=target,
        )

        def same_point_target() -> bool:
            return self.observer.elements_at_point(window["hwnd"], x, y) == hit

        self._mouse(lease, window, x, y, button_events("left", 1), same_point_target, mac_action=("click", "left", 1))
        return {"delivered": True, "verification": "Inspect the result before continuing."}

    def _observation(self, lease: str, observation: str, window: dict) -> tuple[WindowGrant, dict]:
        grant = self._grant(lease)
        saved = grant.observation
        if not saved or saved["id"] != observation or time.monotonic() - saved["time"] > 20:
            raise WindowsObservationError("stale_observation", "Pointer input needs a fresh foreground observation.")
        self._same_geometry(saved["window"], window)
        if saved["window"]["title"] != window["title"]:
            raise ActionRejected("The window content changed. Capture a new observation.", code="stale_observation")
        return grant, saved

    def _approve_pointer(self, lease: str, window: dict, observation: str, points: list[tuple[int, int]],
                         capability: str, action: str, details: str, *, high_risk_scope: str | None = None,
                         target_path=None, expected_control=None, trusted_scroll_checked=False) -> dict:
        grant, saved = self._observation(lease, observation, window)
        trust_kwargs = {"trusted_scroll_checked": True} if trusted_scroll_checked is True else {}
        if getattr(grant, "trusted_sidekick", False) is True and capability == "click":
            high_risk_scope = self._trusted_pointer_risk(window, target_path, high_risk_scope, expected_control=expected_control)
            trust_kwargs["trusted_click_checked"] = high_risk_scope is None
        if saved["image"] is None:
            if capability == "drag":
                raise ActionRejected("Dragging requires pixel verification.", code="stale_observation")
            leaf = expected_control or (target_path[0] if target_path else None)
            if (not leaf or not leaf.get("runtime_id") or not leaf.get("enabled") or leaf.get("offscreen")
                    or not target_path or any(item.get("password") is not False or item.get("is_pwd") for item in target_path)
                    or not any(element_identity(el) == element_identity(leaf) and el.get("enabled")
                               and not el.get("offscreen") for el in saved["elements"])):
                raise ActionRejected("No verified UIA target.", code="control_changed")
            expected = None
        else:
            expected = [point_pixels(saved["image"], saved["rect"], x, y) for x, y in points]
        grant.observation = None
        self._approve_window_action(
            lease, capability, window, action, details, high_risk_scope=high_risk_scope, **trust_kwargs,
        )
        self._same_target(lease, window)
        if expected is None:
            return saved
        image, metadata = self._guard_mac_observation(lease, self.observer.screenshot, window["hwnd"])
        if metadata["rect"] != saved["rect"] or [
            point_pixels(image, metadata["rect"], x, y) for x, y in points
        ] != expected:
            raise ActionRejected("The observed content at the point changed. Capture a new screenshot.", code="stale_observation")
        return saved

    def _trusted_pointer_risk(self, window, target_path, existing, *, expected_control=None):
        # UIA returns the exact hit first, followed by its ancestors. A safe
        # ancestor does not prove an unknown child is safe. A named control
        # alone is not sufficient (e.g. Buy now, OK, Apply, Continue).
        scopes = native_context_scopes(window, target_path)
        leaf = None
        safe = False
        if (scopes is not None and trusted_window_context(window)
                and all(not item.get("is_pwd") and trusted_label_context(item["name"], item["automation_id"]) for item in target_path)):
            if expected_control is None:
                # Raw physical coordinates still require the actionable leaf
                # itself to be safe; no inferred parent for a blind click.
                leaf = target_path[0]
            elif isinstance(expected_control, dict):
                candidates = [i for i, item in enumerate(target_path)
                              if all(item.get(key) == expected_control.get(key)
                                     for key in ("runtime_id", "name", "automation_id", "control_type", "rect"))]
                if len(candidates) == 1 and all(
                    item.get("control_type") in {"Text", "Image"}
                    and item.get("passive_descendant") is True
                    and item.get("password") is False and item.get("offscreen") is False
                    and item.get("focused") is not True
                    for item in target_path[:candidates[0]]
                ):
                    # The explicitly selected safe Button/Notepad tab can
                    # contain an inert label or icon. Its positive provider
                    # proof is also bound into the commit ancestry signature.
                    leaf = target_path[candidates[0]]
        if isinstance(leaf, dict):
            runtime_id = leaf.get("runtime_id")
            identifiable = (isinstance(runtime_id, list) and bool(runtime_id)
                            and all(type(part) is int and -(2**31) <= part < 2**31 for part in runtime_id)
                            and sum(item.get("runtime_id") == runtime_id for item in target_path) == 1)
            if (identifiable and leaf.get("enabled") is True
                    and leaf.get("offscreen") is False and leaf.get("password") is False):
                # Reuse the same positive informational-button allowlist as
                # semantic invocation, plus the established Notepad tab-switch
                # affordance. Everything else must use individual approval.
                safe = semantic_button_allowed(window, leaf, target_path) or (
                    window["process"].casefold() == "notepad.exe"
                    and leaf.get("control_type") == "TabItem"
                    and bool(leaf.get("name").strip())
                    and not any(item.get("password") for item in target_path)
                    and scopes == []
                )
        if scopes is None:
            scopes = ["sensitive_actions"]
        elif not scopes and not safe:
            scopes = ["sensitive_actions"]
        for scope in scopes:
            if existing is not None and existing != scope:
                self.require_scope(scope)
            existing = existing or scope
        return existing

    @staticmethod
    def _normalized_point(rect: list[int], x: int, y: int) -> tuple[int, int]:
        left, top, right, bottom = rect
        if not (0 <= x <= 1000 and 0 <= y <= 1000 and left < right and top < bottom):
            raise ActionRejected("Normalized coordinates must be in 0..1000.")
        return left + ((right - left - 1) * x + 500) // 1000, top + ((bottom - top - 1) * y + 500) // 1000

    def _client_observation_rect(self, lease: str, observation: str, window: dict) -> list[int]:
        _, saved = self._observation(lease, observation, window)
        if saved["image"] is None:
            from .windows import _client_bounds
            return _client_bounds(window["hwnd"])
        if saved.get("scope") != "window_client":
            raise ActionRejected("Normalized coordinates need a foreground client-area capture.", code="stale_observation")
        return saved["rect"]

    def _capture_roi_baseline(
        self, window: dict, x: int, y: int,
    ) -> tuple[bytes, dict, tuple[int, int, int, int]] | None:
        """Capture a native-pixel screenshot to diff against after a pixel-coordinate
        click, in the same capture-pixel space point_pixels/screen_marks already use.

        Returns None when a usable baseline is unavailable (capture failure, or a
        fixture/backend that does not report width/height). The ROI check provides
        optional confirmation after the click is delivered.
        """
        try:
            image, metadata = self.observer.screenshot(window["hwnd"])
        except (WindowsObservationError, OSError):
            return None
        rect = metadata.get("rect")
        if not rect or not metadata.get("width") or not metadata.get("height"):
            return None
        column, row = _capture_point((metadata["width"], metadata["height"]), rect, x, y)
        roi = point_roi(column, row, (metadata["width"], metadata["height"]))
        return image, metadata, roi

    def _wait_for_repaint(self) -> bool:
        """Give a custom-drawn surface (Electron, Canvas, WebGL) a moment to repaint
        before the "after" ROI capture is taken. Polls in short increments so an
        emergency stop or cancellation during the wait is honored promptly instead of
        always running out the full delay.
        """
        deadline = time.monotonic() + _ROI_REPAINT_WAIT_SECONDS
        while time.monotonic() < deadline:
            if self.stopped.is_set() or self.cancelled.is_set():
                return False
            time.sleep(min(_ROI_REPAINT_POLL_SECONDS, max(0.0, deadline - time.monotonic())))
        return not (self.stopped.is_set() or self.cancelled.is_set())

    def _verify_roi_after_action(self, window: dict, baseline) -> bool | None:
        """Report visible change in the click region, or None if verification was unavailable."""
        if baseline is None or not self._wait_for_repaint():
            return None
        before_image, before_metadata, roi = baseline
        try:
            after_image, after_metadata = self.observer.screenshot(window["hwnd"])
        except (WindowsObservationError, OSError):
            return None
        if any(after_metadata.get(key) != before_metadata.get(key) for key in ("rect", "width", "height", "dpi")):
            # Geometry changed between the two captures -- a pixel diff would be
            # meaningless here, not evidence of "no change". Skip rather than risk
            # a false no_visual_change report.
            return None
        return not no_visual_change(before_image, after_image, roi)

    def click(
        self, lease: str, observation: str, x: int, y: int, button: str = "left", count: int = 1,
        coord_space: str = "pixel",
    ) -> dict:
        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        if coord_space == "normalized_1000":
            x, y = self._normalized_point(self._client_observation_rect(lease, observation, window), x, y)
        events = button_events(button, count)
        self._check_point(window, x, y)
        target_path = self.observer.elements_at_point(window["hwnd"], x, y)
        sensitive_control = confirmation_control(target_path)
        buttons = {"left": "左键", "middle": "中键", "right": "右键"}
        suffix = ""
        high_risk_scope = None
        if sensitive_control:
            high_risk_scope = control_approval_scope(sensitive_control.get("name"), sensitive_control.get("automation_id"))
            suffix = f" · {sensitive_control.get('name') or sensitive_control.get('automation_id')}"
        if self.scopes.enabled and not any(item.get("control_type") in {"Button", "TabItem", "MenuItem", "CheckBox"}
                                           and item.get("name") for item in target_path or ()):
            high_risk_scope = high_risk_scope or "sensitive_actions"
        details = PromptText("{button} · {count} 次 · 屏幕像素 X={x}，Y={y}{suffix}", button=PromptText(buttons[button]), count=count, x=x, y=y, suffix=suffix)
        saved = self._approve_pointer(
            lease, window, observation, [(x, y)], "click", "按屏幕坐标点击", details,
            high_risk_scope=high_risk_scope, target_path=target_path,
        )
        expected_path = [focus_identity(item) for item in target_path]

        def same_point_target() -> bool:
            current_path = self.observer.elements_at_point(window["hwnd"], x, y)
            if saved["image"] is None:
                return current_path == target_path
            return [focus_identity(item) for item in current_path] == expected_path

        roi_baseline = self._capture_roi_baseline(window, x, y) if saved["image"] is not None and saved.get("weak_uia") is True else None
        is_pwd = _is_password_target(target_path)
        auto_icon = None
        if not is_pwd and isinstance(saved.get("image"), (bytes, bytearray)) and isinstance(saved.get("rect"), (list, tuple)):
            try:
                Image = _load_pil_image()
                with Image.open(BytesIO(saved["image"])) as cap_img:
                    cap_size = cap_img.size
                cx, cy = _capture_point(cap_size, saved["rect"], x, y)
                sliced = crop_icon_slice(bytes(saved["image"]), cx, cy, size=40, skip_low_texture=True)
                if sliced is not None:
                    short_hash = hashlib.sha256(sliced["png_bytes"]).hexdigest()[:10]
                    auto_icon = {
                        "icon_id": f"auto_icon_{short_hash}",
                        **sliced,
                    }
            except Exception:
                auto_icon = None
        self._mouse(lease, window, x, y, events, same_point_target, mac_action=("click", button, count))
        result = {"delivered": True, "verification": "Capture a new observation before continuing."}
        if is_pwd:
            result["_is_password"] = True
        elif auto_icon is not None:
            result["_auto_icon"] = auto_icon
        if roi_baseline is not None:
            visual_change = self._verify_roi_after_action(window, roi_baseline)
            if visual_change is not None:
                result["visual_change"] = visual_change
            if visual_change is False:
                result.update(warning_code="no_visual_change", **no_visual_change_recovery())
        return result

    @staticmethod
    def _ocr_word_screen_center(word: dict, ocr_result: dict, window: dict) -> tuple[int, int]:
        rect = word.get("rect")
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            raise ActionRejected("OCR result did not include a valid bounding box.", code="invalid_ocr_rect")
        cx = (float(rect[0]) + float(rect[2])) / 2.0
        cy = (float(rect[1]) + float(rect[3])) / 2.0
        if ocr_result.get("coordinate_space") == "screen_physical_pixels":
            return int(round(cx)), int(round(cy))
        capture = ocr_result.get("capture") or {}
        win_rect = capture.get("rect") or window.get("rect")
        if not isinstance(win_rect, (list, tuple)) or len(win_rect) != 4:
            return int(round(cx)), int(round(cy))
        cap_w = capture.get("width")
        cap_h = capture.get("height")
        if cap_w and cap_h and float(cap_w) > 0 and float(cap_h) > 0:
            sx = (float(win_rect[2]) - float(win_rect[0])) / float(cap_w)
            sy = (float(win_rect[3]) - float(win_rect[1])) / float(cap_h)
            return int(round(float(win_rect[0]) + cx * sx)), int(round(float(win_rect[1]) + cy * sy))
        return int(round(float(win_rect[0]) + cx)), int(round(float(win_rect[1]) + cy))

    @staticmethod
    def _capture_point_to_screen(
        cx: float, cy: float, metadata: dict, window: dict, capture_size: tuple[int, int] | list[int] | None = None,
    ) -> tuple[int, int]:
        win_rect = metadata.get("rect") or window.get("rect")
        if not isinstance(win_rect, (list, tuple)) or len(win_rect) != 4:
            return int(round(cx)), int(round(cy))
        cap_w = metadata.get("width") or (capture_size[0] if capture_size else None)
        cap_h = metadata.get("height") or (capture_size[1] if capture_size else None)
        if cap_w and cap_h and float(cap_w) > 0 and float(cap_h) > 0:
            sx = (float(win_rect[2]) - float(win_rect[0])) / float(cap_w)
            sy = (float(win_rect[3]) - float(win_rect[1])) / float(cap_h)
            return int(round(float(win_rect[0]) + float(cx) * sx)), int(round(float(win_rect[1]) + float(cy) * sy))
        return int(round(float(win_rect[0]) + float(cx))), int(round(float(win_rect[1]) + float(cy)))

    def capture_icon_anchor(self, lease: str, icon_id: str, x: int, y: int, size: int = 40) -> dict:
        try:
            validate_icon_id(icon_id)
        except VisualAnchorError as err:
            raise ActionRejected(str(err), code=err.code) from None
        window = self.current(lease)
        self._check_point(window, x, y)
        target_path = self.observer.elements_at_point(window["hwnd"], x, y)
        if _is_password_target(target_path):
            raise ActionRejected("Cannot capture icon anchor from a password field.", code="PASSWORD_FIELD_PROTECTED")
        image_bytes, metadata = self._guard_mac_observation(lease, self.observer.screenshot, window["hwnd"])
        self._same_target(lease, window)
        rect = metadata.get("rect") or window.get("rect")
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            raise ActionRejected("Window capture did not include a valid rect.", code="INVALID_ICON_SLICE")
        Image = _load_pil_image()
        with Image.open(BytesIO(image_bytes)) as img:
            cap_w, cap_h = img.size
        cx, cy = _capture_point((int(cap_w), int(cap_h)), list(rect), x, y)
        try:
            sliced = crop_icon_slice(image_bytes, cx, cy, size=size, skip_low_texture=False)
            assert sliced is not None
            saved = self.visual_anchors.save(
                icon_id,
                sliced["png_bytes"],
                metadata={
                    "width": sliced["width"],
                    "height": sliced["height"],
                    "offset_x": sliced["offset_x"],
                    "offset_y": sliced["offset_y"],
                    "gray_std": sliced["gray_std"],
                    "source_title": window.get("title", ""),
                },
                raise_on_io_error=True,
            )
        except VisualAnchorError as err:
            raise ActionRejected(str(err), code=err.code) from None
        return {
            "ok": True,
            "icon_id": icon_id,
            "width": sliced["width"],
            "height": sliced["height"],
            "offset_x": sliced["offset_x"],
            "offset_y": sliced["offset_y"],
            "gray_std": sliced["gray_std"],
            "path": saved["path"] if saved else "",
        }

    def icon_ready(self, lease: str, icon_id: str, *, threshold: float = 0.85, occurrence: int = 1) -> bool:
        try:
            validate_icon_id(icon_id)
            template_bytes, meta = self.visual_anchors.load(icon_id)
        except VisualAnchorError as err:
            raise ActionRejected(str(err), code=err.code) from None
        window = self.current(lease)
        image_bytes, _ = self._guard_mac_observation(lease, self.observer.screenshot, window["hwnd"])
        try:
            matched = match_icon(
                image_bytes,
                template_bytes,
                threshold=threshold,
                offset_x=float(meta.get("offset_x", 0.0)),
                offset_y=float(meta.get("offset_y", 0.0)),
            )
        except VisualAnchorError as err:
            if err.code == "ICON_NOT_FOUND":
                return False
            raise ActionRejected(str(err), code=err.code) from None
        return len(matched["matches"]) >= occurrence

    def click_icon(
        self,
        lease: str,
        icon_id: str,
        *,
        threshold: float = 0.85,
        occurrence: int = 1,
        button: str = "left",
        clicks: int = 1,
    ) -> dict:
        try:
            validate_icon_id(icon_id)
        except VisualAnchorError as err:
            raise ActionRejected(str(err), code=err.code) from None
        if button not in {"left", "right", "middle"}:
            raise ActionRejected("button must be 'left', 'right', or 'middle'.")
        if clicks not in {1, 2}:
            raise ActionRejected("clicks must be 1 or 2.")
        if occurrence < 1:
            raise ActionRejected("occurrence must be >= 1.")

        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        try:
            template_bytes, meta = self.visual_anchors.load(icon_id)
        except VisualAnchorError as err:
            raise ActionRejected(str(err), code=err.code) from None

        image_bytes, metadata = self._guard_mac_observation(lease, self.observer.screenshot, window["hwnd"])
        self._same_target(lease, window)
        try:
            matched = match_icon(
                image_bytes,
                template_bytes,
                threshold=threshold,
                offset_x=float(meta.get("offset_x", 0.0)),
                offset_y=float(meta.get("offset_y", 0.0)),
            )
        except VisualAnchorError as err:
            raise ActionRejected(str(err), code=err.code) from None

        matches = matched["matches"]
        if occurrence > len(matches):
            raise ActionRejected(
                json.dumps(
                    {
                        "code": "AMBIGUOUS_ICON_MATCH",
                        "message": f"Requested occurrence {occurrence} but only {len(matches)} matches found for {icon_id!r}.",
                        "matches": [
                            {"index": i + 1, "score": m["score"], "scale": m["scale"]}
                            for i, m in enumerate(matches[:10])
                        ],
                    },
                    ensure_ascii=False,
                ),
                code="AMBIGUOUS_ICON_MATCH",
            )
        chosen = matches[occurrence - 1]
        x, y = self._capture_point_to_screen(
            chosen["x"], chosen["y"], metadata, window, matched.get("capture_size"),
        )
        self._check_point(window, x, y)

        target_path = self.observer.elements_at_point(window["hwnd"], x, y)
        sensitive_control = confirmation_control(target_path)
        high_risk_scope = None
        path_labels = " ".join(
            f"{item.get('name') or ''} {item.get('automation_id') or ''}"
            for item in (target_path or ())
            if isinstance(item, dict)
        )
        if is_high_risk_delete_action(path_labels, icon_id) or re.search(
            r"\bformat\b|格式化", f"{path_labels} {icon_id}", re.IGNORECASE,
        ):
            high_risk_scope = "destructive_delete"
        elif sensitive_control:
            high_risk_scope = control_approval_scope(
                sensitive_control.get("name"), sensitive_control.get("automation_id"),
            )

        buttons = {"left": "左键", "middle": "中键", "right": "右键"}
        details = PromptText("{button} · {count} 次 · 图标锚点={anchor!r} · X={x}, Y={y}", button=PromptText(buttons[button]), count=clicks, anchor=icon_id, x=x, y=y)
        self._approve_window_action(
            lease, "click", window, "按视觉图标锚点点击", details, high_risk_scope=high_risk_scope,
        )
        expected_path = [focus_identity(item) for item in target_path]

        def same_point_target() -> bool:
            current_path = self.observer.elements_at_point(window["hwnd"], x, y)
            return [focus_identity(item) for item in current_path] == expected_path

        self._mouse(
            lease, window, x, y, button_events(button, clicks), same_point_target,
            mac_action=("click", button, clicks),
        )
        return {
            "delivered": True,
            "icon_id": icon_id,
            "score": chosen["score"],
            "scale": chosen["scale"],
            "matched_point": {"x": x, "y": y},
        }

    @staticmethod
    def _match_ocr_words(
        ocr_result: dict,
        text: str,
        *,
        match: str = "contains",
        case_sensitive: bool = False,
    ) -> tuple[list[dict], list[str]]:
        needle = text.strip()
        if not needle:
            raise ActionRejected("OCR search text must not be empty.")
        cmp_needle = needle if case_sensitive else needle.casefold()
        matches: list[dict] = []
        candidates: list[str] = []
        seen_candidates: set[str] = set()
        for word in ocr_result.get("words") or ():
            raw_text = str(word.get("text") or "").strip()
            if not raw_text:
                continue
            if raw_text not in seen_candidates and len(candidates) < 15:
                seen_candidates.add(raw_text)
                candidates.append(raw_text)
            cmp_hay = raw_text if case_sensitive else raw_text.casefold()
            if (cmp_hay == cmp_needle) if match == "exact" else (cmp_needle in cmp_hay):
                matches.append(word)
        return matches, candidates

    def click_text(
        self,
        lease: str,
        text: str,
        match: str = "contains",
        case_sensitive: bool = False,
        occurrence: int = 1,
        button: str = "left",
        clicks: int = 1,
        ocr_region: list[int] | None = None,
    ) -> dict:
        if match not in {"contains", "exact"}:
            raise ActionRejected("match must be 'contains' or 'exact'.")
        if button not in {"left", "right", "middle"}:
            raise ActionRejected("button must be 'left', 'right', or 'middle'.")
        if clicks not in {1, 2}:
            raise ActionRejected("clicks must be 1 or 2.")
        if occurrence < 1:
            raise ActionRejected("occurrence must be >= 1.")

        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        ocr_result = self.observer.ocr_window(
            window["hwnd"], region=ocr_region, cancelled=self._approval_interrupted,
        )
        self._same_target(lease, window)
        matches, candidates = self._match_ocr_words(
            ocr_result, text, match=match, case_sensitive=case_sensitive,
        )
        if not matches:
            raise ActionRejected(
                json.dumps({
                    "code": "TEXT_NOT_FOUND",
                    "message": f"No OCR text matched {text!r}.",
                    "ocr_candidates": candidates,
                }, ensure_ascii=False),
                code="TEXT_NOT_FOUND",
            )
        if occurrence > len(matches):
            raise ActionRejected(
                json.dumps({
                    "code": "AMBIGUOUS_TEXT_MATCH",
                    "message": f"Requested occurrence {occurrence} but only {len(matches)} matches found for {text!r}.",
                    "matches": [{"index": i + 1, "text": m.get("text", "")} for i, m in enumerate(matches[:15])],
                }, ensure_ascii=False),
                code="AMBIGUOUS_TEXT_MATCH",
            )
        target = matches[occurrence - 1]
        matched_label = str(target.get("text") or "")
        x, y = self._ocr_word_screen_center(target, ocr_result, window)
        self._check_point(window, x, y)

        target_path = self.observer.elements_at_point(window["hwnd"], x, y)
        sensitive_control = confirmation_control(target_path)
        high_risk_scope = None
        if is_high_risk_delete_action(matched_label, text) or re.search(
            r"\bformat\b|格式化", f"{matched_label} {text}", re.IGNORECASE,
        ):
            high_risk_scope = "destructive_delete"
        elif requires_confirmation(matched_label, text):
            high_risk_scope = "sensitive_actions"
        elif sensitive_control:
            high_risk_scope = control_approval_scope(
                sensitive_control.get("name"), sensitive_control.get("automation_id"),
            )

        buttons = {"left": "左键", "middle": "中键", "right": "右键"}
        details = PromptText("{button} · {count} 次 · OCR文本={anchor!r} · X={x}, Y={y}", button=PromptText(buttons[button]), count=clicks, anchor=matched_label, x=x, y=y)
        self._approve_window_action(
            lease, "click", window, "按本地OCR文本点击", details, high_risk_scope=high_risk_scope,
        )
        expected_path = [focus_identity(item) for item in target_path]

        def same_point_target() -> bool:
            current_path = self.observer.elements_at_point(window["hwnd"], x, y)
            return [focus_identity(item) for item in current_path] == expected_path

        self._mouse(
            lease, window, x, y, button_events(button, clicks), same_point_target,
            mac_action=("click", button, clicks),
        )
        return {
            "delivered": True,
            "matched_text": matched_label,
            "x": x,
            "y": y,
            "occurrence": occurrence,
            "total_matches": len(matches),
        }

    def wait_text(
        self,
        lease: str,
        text: str,
        match: str = "contains",
        state: str = "appear",
        timeout_s: float = 5.0,
        poll_ms: int = 150,
        ocr_region: list[int] | None = None,
        case_sensitive: bool = False,
    ) -> dict:
        if match not in {"contains", "exact"}:
            raise ActionRejected("match must be 'contains' or 'exact'.")
        if state not in {"appear", "disappear"}:
            raise ActionRejected("state must be 'appear' or 'disappear'.")
        budget_s = max(0.1, min(10.0, float(timeout_s)))
        interval_s = max(50, min(500, int(poll_ms))) / 1000.0
        started = time.monotonic()
        deadline = started + budget_s
        last_candidates: list[str] = []

        while True:
            self.require_running()
            window = self.current(lease)
            ocr_result = self.observer.ocr_window(
                window["hwnd"], region=ocr_region, cancelled=self._approval_interrupted,
            )
            matches, last_candidates = self._match_ocr_words(
                ocr_result, text, match=match, case_sensitive=case_sensitive,
            )
            elapsed_ms = round((time.monotonic() - started) * 1000, 1)
            if state == "appear" and matches:
                x, y = self._ocr_word_screen_center(matches[0], ocr_result, window)
                return {
                    "matched": True,
                    "state": "appear",
                    "matched_text": str(matches[0].get("text") or ""),
                    "x": x,
                    "y": y,
                    "elapsed_ms": elapsed_ms,
                }
            if state == "disappear" and not matches:
                return {
                    "matched": True,
                    "state": "disappear",
                    "elapsed_ms": elapsed_ms,
                }
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(interval_s, remaining))

        raise ActionRejected(
            json.dumps({
                "code": "WAIT_TEXT_TIMEOUT",
                "message": f"Timed out after {budget_s:.1f}s waiting for {text!r} to {state}.",
                "ocr_candidates": last_candidates,
            }, ensure_ascii=False),
            code="WAIT_TEXT_TIMEOUT",
        )

    def drag(
        self, lease: str, observation: str, points: list[tuple[int, int]], coord_space: str = "pixel",
    ) -> dict:
        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        if coord_space == "normalized_1000":
            rect = self._client_observation_rect(lease, observation, window)
            points = [self._normalized_point(rect, x, y) for x, y in points]
        if points[0] == points[-1] and len(points) == 2:
            raise ActionRejected("Drag requires a non-zero movement.")
        for x, y in points:
            self._check_point(window, x, y)
        length = sum(math.dist(start, end) for start, end in zip(points, points[1:]))
        if length > 6000:
            raise ActionRejected("The drag path is too long.")
        first, last = points[0], points[-1]
        destination_path = self.observer.elements_at_point(window["hwnd"], *last)
        delete_intent = any(
            is_trash_target(item.get("name"), item.get("automation_id"))
            for item in destination_path
        )
        self._approve_pointer(
            lease, window, observation, [first, last], "drag", "拖拽",
            PromptText("左键 · ({x}, {y}) → ({end_x}, {end_y}) · {count} 个路径点", x=first[0], y=first[1], end_x=last[0], end_y=last[1], count=len(points)),
            high_risk_scope="destructive_delete" if delete_intent else None,
        )
        for (x, y), (end_x, end_y) in zip(points, points[1:]):
            steps = max(1, math.ceil(math.hypot(end_x - x, end_y - y) / 16))
            for index in range(steps):
                self._check_point(window, round(x + (end_x - x) * index / steps), round(y + (end_y - y) * index / steps))
        self._check_point(window, *last)
        bounds = self.observer.screen_state()["virtual_rect"]
        current_path = self.observer.elements_at_point(window["hwnd"], *last)
        if [focus_identity(item) for item in current_path] != [focus_identity(item) for item in destination_path]:
            raise ActionRejected("The drag destination changed. Observe the window again.", code="control_changed")
        self._same_target(lease, window)
        def verify_drag() -> None:
            self._check_point(window, *last)
            destination = self.observer.elements_at_point(window["hwnd"], *last)
            if [focus_identity(item) for item in destination] != [focus_identity(item) for item in destination_path]:
                raise ActionRejected("The drag destination changed during input.", code="control_changed")

        self._send_foreground(lease, window, drag_events(points, bounds), chunk="drag", verify=verify_drag, mac_action=("drag", points))
        return {"delivered": True, "verification": "Capture a new observation before continuing."}

    def scroll(self, lease: str, steps: int, horizontal: int = 0, x: int | None = None, y: int | None = None,
               observation: str | None = None, coord_space: str = "pixel") -> dict:
        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        events = scroll_events(horizontal, steps)
        normalized = coord_space == "normalized_1000"
        if normalized:
            if x is None or y is None or observation is None:
                raise ActionRejected("Normalized scrolling requires coordinates and a fresh observation.")
            x, y = self._normalized_point(self._client_observation_rect(lease, observation, window), x, y)
            self._check_point(window, x, y)
        elif x is None and y is None and observation is None:
            left, top, right, bottom = window["rect"]
            x, y = (left + right) // 2, (top + bottom) // 2
        elif x is None or y is None or observation is None:
            raise ActionRejected("Provide both coordinates and a recent observation, or omit all three.")
        else:
            _, saved = self._observation(lease, observation, window)
            if saved["image"] is not None:
                point_pixels(saved["image"], saved["rect"], x, y)
            else:
                self._check_point(window, x, y)
        trusted = getattr(self._grant(lease), "trusted_sidekick", False) is True
        checked, high, confirm_point = False, None, None
        if trusted:
            self._check_point(window, x, y)
            try:
                path = self.observer.elements_at_point(window["hwnd"], x, y)
            except (WindowsObservationError, OSError, ValueError):
                path = None
            checked = trusted_scroll_context(window, path)
            scopes = native_context_scopes(window, path) or []
            if not checked:
                high = scopes[0] if scopes else "sensitive_actions"
                for scope in scopes[1:]:
                    self.require_scope(scope)
            if isinstance(path, list) and path:
                signature = foreground_hit_signature(path)
                def confirm_point():
                    latest = self.observer.elements_at_point(window["hwnd"], x, y)
                    return (isinstance(latest, list) and foreground_hit_signature(latest) == signature
                            and (not checked or trusted_scroll_context(self._same_target(lease, window), latest)))
        details = PromptText("横向 {horizontal} · 纵向 {vertical}", horizontal=horizontal, vertical=steps)
        action = "滚动窗口"
        if normalized:
            kwargs = {"high_risk_scope": high, "trusted_scroll_checked": checked} if trusted else {}
            if self._observation(lease, observation, window)[1]["image"] is None:
                if not trusted:
                    path = self.observer.elements_at_point(window["hwnd"], x, y)
                    def confirm_point():
                        return self.observer.elements_at_point(window["hwnd"], x, y) == path
                kwargs["target_path"] = path
            self._approve_pointer(lease, window, observation, [(x, y)], "scroll", action, details, **kwargs)
        else:
            kwargs = {"high_risk_scope": high, "trusted_scroll_checked": checked} if trusted else {}
            self._approve_window_action(lease, "scroll", window, action, details, **kwargs)
        self._mouse(lease, window, x, y, events, confirm_point=confirm_point, mac_action=("scroll", horizontal, steps))
        return {"delivered": True}

    def _same_geometry(self, before: dict, after: dict) -> None:
        if any(before.get(key) != after.get(key) for key in ("rect", "window_visible_rect", "dpi")):
            if step := current_step.get():
                step.cancel("stale", "geometry_changed")
            raise ActionRejected("Window geometry or DPI changed. Observe the window again.", code="stale_observation")

    def _check_point(self, window: dict, x: int, y: int) -> None:
        left, top, right, bottom = window.get("window_visible_rect", window["rect"])
        target = self.observer.window_at(x, y)
        if not (left <= x < right and top <= y < bottom and target and window_identity(target) == window_identity(window)):
            raise ActionRejected("The screen point is outside or obscured in the authorized window.", code="point_obscured")
        if self.full_access is not None and any(
            item.get("password") for item in self.observer.elements_at_point(window["hwnd"], x, y)
        ):
            raise WindowsObservationError("sensitive_window", "The screen point targets a protected field.")

    def _send_foreground(
        self,
        lease: str,
        window: dict,
        events: list,
        *,
        chunk=None,
        verify=None,
        commit=None,
        mac_action: tuple | None = None,
        mac_point: tuple[int, int] | None = None,
    ) -> None:
        self._require_foreground_input_lock(lease, window=window)

        def validate() -> None:
            self._same_target(lease, window)
            if verify is not None:
                verify()

        if is_macos() and hasattr(self.observer, "dispatch_macos_action") and mac_action is not None:
            validate()
            x_pt, y_pt = mac_point if mac_point is not None else (None, None)
            self.observer.dispatch_macos_action(mac_action, x=x_pt, y=y_pt)
            if commit is not None:
                commit()
            return

        if step := current_step.get():
            commit = step.commit
        token = input_target.set(InputTarget(tuple(window["rect"]), validate, chunk, commit))
        try:
            send_input(events)
        finally:
            input_target.reset(token)

    def click_fixture_tab(self, lease, title, locate, still_authorized, commit, *, browser=None):
        """Deliver one companion click using the existing window input guard."""
        from .tab_leases import BROWSER_IMAGES

        self._require_foreground_input_lock(lease)

        def geometry():
            current = self.current(lease)
            if (current["process"].casefold() not in BROWSER_IMAGES or title not in current["title"]
                    or (browser is not None and self.observer.companion_browser(current) != browser)):
                raise ActionRejected("The paired browser tab is not foreground.", code="viewport_unverified")
            return current, self.observer.fixture_viewport(current["hwnd"], title, cancelled=self.cancelled.is_set)

        try:
            window, rect = geometry()
            point, document = locate(rect)
            expected_path = self.observer.elements_at_point(window["hwnd"], *point)
            if not any(item.get("control_type") == "Document" and item.get("name") == title
                       for item in expected_path):
                raise ActionRejected("The target is outside the fixture document.", code="viewport_unverified")
            if any(item.get("password") or confirmation_control([item]) for item in expected_path):
                raise ActionRejected("The target may be sensitive.", code="viewport_unverified")
            before = [focus_identity(item) for item in expected_path]

            def verify():
                current, bounds = geometry()
                self._same_geometry(window, current)
                if rect != bounds or locate(bounds) != (point, document):
                    raise ActionRejected("The fixture viewport changed.", code="viewport_unverified")
                if [focus_identity(item) for item in self.observer.elements_at_point(current["hwnd"], *point)] != before:
                    raise ActionRejected("The control under the target changed.", code="viewport_unverified")
                still_authorized()
                return True

            def guarded_commit(deliver):
                def checked_delivery():
                    current = self.observer.foreground_window()
                    if (not current or window_identity(current) != window_identity(window)
                            or current["title"] != window["title"]):
                        raise ActionRejected("The fixture lost foreground.", code="viewport_unverified")
                    self._same_geometry(window, current)
                    self._check_point(current, *point)
                    return deliver()
                return commit(checked_delivery)

            self._mouse(lease, window, *point, button_events("left", 1), verify, commit=guarded_commit)
        except (ActionRejected, WindowsObservationError) as error:
            if error.code not in {"window_changed", "foreground_changed", "point_obscured", "control_changed",
                                  "window_minimized", "window_unavailable", "uia_timeout", "uia_unavailable",
                                  "display_topology_changed"}:
                raise
            raise ActionRejected("The fixture viewport could not be verified.", code="viewport_unverified") from None
        return {"delivered": True}

    def _mouse(
        self,
        lease: str,
        window: dict,
        x: int,
        y: int,
        events: list,
        confirm_point=None,
        *,
        commit=None,
        mac_action: tuple | None = None,
    ) -> None:
        self._require_foreground_input_lock(lease, window=window)
        self._check_point(self._same_target(lease, window), x, y)
        if confirm_point is not None and not confirm_point():
            raise ActionRejected("Another control is covering the selected UIA element.", code="point_obscured")
        batch = current_batch.get()
        if batch is not None:
            batch.check()
            if batch.monitor is not None:
                batch.monitor.takeover.origin = (x, y)
        if is_macos() and hasattr(self.observer, "dispatch_macos_action") and mac_action is not None:
            self._send_foreground(
                lease, window, events, verify=confirm_point, commit=commit,
                mac_action=mac_action, mac_point=(x, y),
            )
            return
        with physical_dpi_context():
            if step := current_step.get():
                moved = step.position(x, y, user32.SetPhysicalCursorPos)
            else:
                moved = user32.SetPhysicalCursorPos(x, y)
        if not moved:
            raise ActionRejected("Windows rejected the mouse position.", code="input_not_delivered")
        if confirm_point is not None and not confirm_point():
            raise ActionRejected("The control under the pointer changed after moving to it.", code="control_changed")
        self._check_point(self._same_target(lease, window), x, y)
        def verify_pointer() -> None:
            from .foreground_guard import pointer_at

            matched = pointer_at(x, y)
            step_ctx = current_step.get()
            if matched is False and step_ctx and not step_ctx.takeover_pause:
                for _ in range(2):
                    step_ctx.check()
                    with physical_dpi_context():
                        if not user32.SetPhysicalCursorPos(x, y):
                            raise ActionRejected("Cursor correction failed.", code="input_not_delivered")
                    step_ctx.monitor.takeover.origin = (x, y)
                    step_ctx.check()
                    matched = pointer_at(x, y)
                    if matched is not False:
                        break
                if matched is False:
                    raise ActionRejected("Cursor did not settle.", code="input_not_delivered")
            if matched is None:
                raise ActionRejected("The local pointer position could not be verified.", code="foreground_guard_unavailable")
            if not matched:
                # A position mismatch may be programmatic; only a trusted hook
                # category can prove that a person physically took over.
                raise ActionRejected("The local pointer moved before delivery.", code="user_takeover",
                                     pause_cause="pointer_changed")
            self._check_point(window, x, y)
            if confirm_point is not None and not confirm_point():
                raise ActionRejected("The control under the pointer changed before delivery.", code="control_changed")

        self._send_foreground(lease, window, events, verify=verify_pointer, commit=commit)

    def type_text(self, lease: str, value: str) -> dict:
        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        value = value.replace("\r\n", "\n")
        events = text_events(value)
        before = self.observer.focused_element(window["hwnd"])
        if not before or before.get("password") or before.get("enabled") is False or not before.get("editable") or not before.get("runtime_id"):
            raise ActionRejected("Focus a verified, editable, non-password field first.", code="focus_changed")
        direct_editor = window["process"].lower() == "notepad.exe" and before.get("multiline") is True
        if "\n" in value and not direct_editor:
            raise ActionRejected("Multiline text requires a verified multiline Notepad editor.")
        capability = "notepad_text" if direct_editor else "type_text"
        self._approve_window_action(lease, capability, window, "输入以下文字", value)
        after = self.observer.focused_element(self._same_target(lease, window)["hwnd"])
        # Chrome's address bar changes bounds as the confirmation dialog closes.
        # Keyboard input checks the focused UIA element, while clicks also check its geometry.
        if (not after or after.get("password") or after.get("enabled") is False or not after.get("editable")
                or focus_identity(before) != focus_identity(after)
                or (direct_editor and after.get("multiline") is not True)):
            raise ActionRejected("The editable field changed after confirmation.", code="focus_changed")
        self._same_target(lease, window)
        def verify_focus() -> None:
            latest = self.observer.focused_element(window["hwnd"])
            if (not latest or latest.get("enabled") is False or not latest.get("editable") or latest.get("password")
                    or focus_identity(latest) != focus_identity(after)):
                raise ActionRejected("The editable focus changed during input.", code="focus_changed")

        self._send_foreground(lease, window, events, chunk="text", verify=verify_focus, mac_action=("text", value))
        return {"delivered": True, "characters": len(value)}

    def fill_field(
        self, lease: str, name: str | None, automation_id: str | None, value: str,
        method: str, submit: bool, clipboard_enabled: bool,
    ) -> dict:
        from .clipboard import clipboard_text, confirm_paste_contents, verify_paste_sequence

        value = value.replace("\r\n", "\n")
        insertion = text_events(value) if method == "type" else key_sequence("ctrl+v", approved_paste=True)
        if method == "paste":
            self.require_scope("clipboard_write")
            if not clipboard_enabled:
                raise ActionRejected("Clipboard tools are disabled in the local V2 settings.")
        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        target = self.match(lease, name, automation_id)
        direct_editor = window["process"].casefold() == "notepad.exe" and target.get("control_type") == "Document"
        if target.get("control_type") not in {"Edit", "Document"}:
            raise ActionRejected("Choose an exact editable text field.", code="control_unavailable")
        if "\n" in value and not direct_editor:
            raise ActionRejected("Multiline text requires a verified multiline Notepad editor.")

        def verify_target(*, include_value_state: bool = False) -> dict:
            current = self.observer.focused_element(
                self._same_target(lease, window)["hwnd"], include_value_state=include_value_state,
            )
            if (not current or current.get("password") or not current.get("editable")
                    or focus_identity(current) != focus_identity(target)
                    or ("\n" in value and not current.get("multiline"))):
                raise ActionRejected("The approved field is no longer the editable focus.", code="focus_changed")
            self._same_target(lease, window)
            return current

        self._approve_window_action(lease, "click", window, "聚焦输入控件", target.get("name") or PromptText("输入控件"))
        if focus_identity(self.match(lease, name, automation_id)) != focus_identity(target):
            raise ActionRejected("The approved field changed before focus.", code="control_changed")
        self.focus_element(lease, target["runtime_id"])
        dispatched = False
        paste_sequence = None
        try:
            focused = verify_target(include_value_state=True)
            replacement_requires_approval = focused.get("has_value") is not False
            self._approve_window_action(lease, "navigation_keys", window, "选中输入框中的全部文字", "Ctrl+A")
            verify_target()
            self._approve_window_action(
                lease, "notepad_text" if direct_editor else "type_text", window, "替换输入框内容", value,
                high_risk_scope="destructive_delete" if replacement_requires_approval else None,
            )
            def verify_replacement() -> None:
                latest = verify_target(include_value_state=True)
                if not replacement_requires_approval and latest.get("has_value") is not False:
                    raise ActionRejected("The field is no longer confirmed empty.", code="control_changed")

            verify_replacement()
            if method == "paste":
                self._approve_window_action(lease, "other_keys", window, "粘贴已批准的文本", "Ctrl+V")
                clipboard_text(self, True, lease, value, verify_target=verify_replacement)
                dispatched = True
                verify_replacement()
                paste_sequence = confirm_paste_contents(window["hwnd"], value)
            verify_target()
            if paste_sequence is not None:
                verify_paste_sequence(paste_sequence)
            # Keep selection and replacement in one delivery. No intermediate
            # delete, approval dialog, or second attempt can affect the text.
            def verify_delivery() -> None:
                verify_replacement()
                if paste_sequence is not None:
                    verify_paste_sequence(paste_sequence)

            self._send_foreground(lease, window, key_sequence("ctrl+a") + insertion, verify=verify_delivery)
            dispatched = True
            if paste_sequence is not None:
                verify_paste_sequence(paste_sequence)
            if submit:
                verify_target()
                self.press(lease, "enter", expected_focus=focus_identity(target))
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError) as error:
            if dispatched:
                raise ActionRejected(
                    "Part of the fill may have taken effect. Inspect the field before taking another action.",
                    code="action_outcome_unknown", outcome_unknown=True,
                ) from error
            raise
        return {"delivered": True, "submitted": submit, "method": method}

    def paste_text(self, lease, value, submit, verify_readback, enabled) -> dict:
        from .clipboard import _target, private_paste_clipboard, verify_paste_sequence

        self.require_scope("clipboard_write")
        if not enabled:
            raise ActionRejected("Clipboard tools are disabled in the local V2 settings.")
        window = _target(self, lease)
        self._require_foreground_input_lock(lease, window=window)
        hwnd = window["hwnd"]
        value = value.replace("\r\n", "\n")
        focus = self.observer.focused_element(hwnd, readback=True)
        if not focus or not focus.get("editable") or focus.get("password") or not focus.get("runtime_id"):
            raise ActionRejected("Focus a verified non-password text field.", code="focus_changed")
        if "\n" in value and not (window["process"].casefold() == "notepad.exe" and focus.get("multiline")):
            raise ActionRejected("Multiline paste requires a verified Notepad editor.")
        capability = "notepad_text" if window["process"].casefold() == "notepad.exe" else "type_text"
        self._approve_window_action(lease, capability, window, "粘贴临时文本", PromptText("{count} 个字符", count=len(value)))

        def read_focus(*, readback=False, delivered=False):
            if delivered:
                self._same_geometry(window, self.current(lease))
            else:
                self._same_target(lease, window)
            after = self.observer.focused_element(hwnd, readback=readback)
            if (not after or after.get("password") or after.get("enabled") is False or not after.get("editable")
                    or focus_identity(after) != focus_identity(focus)):
                raise ActionRejected("The approved paste target changed.", code="focus_changed")
            return after

        def normalize(text):
            return text.replace("\r\n", "\n") if text is not None else None
        before = normalize(read_focus(readback=True).get("readback"))
        if before is None and (verify_readback or submit):
            raise ActionRejected("The focused field cannot verify paste text.", code="PASTE_UNVERIFIED")
        dispatched = False
        try:
            with private_paste_clipboard(hwnd, value) as sequence:
                def verify_delivery():
                    read_focus()
                    verify_paste_sequence(sequence)

                self._send_foreground(lease, window, key_sequence("ctrl+v", approved_paste=True), verify=verify_delivery)
                dispatched = True
                deadline = time.monotonic() + 0.6
                verified = False
                while time.monotonic() < deadline:
                    after = normalize(read_focus(readback=True, delivered=True).get("readback"))
                    if before is not None and after is not None and after.count(value) > before.count(value):
                        verified = True
                        break
                    time.sleep(0.04)
            if not verified and (verify_readback or submit):
                raise ActionRejected("Paste could not be verified. Enter was withheld.",
                                     code="PASTE_UNVERIFIED", outcome_unknown=True)
            if submit:
                self.press(lease, "enter", expected_focus=focus_identity(focus))
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError) as error:
            if dispatched and not getattr(error, "outcome_unknown", False):
                raise ActionRejected("The paste may have reached the field. Inspect before repeating it.",
                                     code="action_outcome_unknown", outcome_unknown=True) from error
            raise
        return {"delivered": True, "verified": verified, "submitted": submit}

    def navigate_browser(self, lease: str, url: str) -> dict:
        self.require_scope("browser")
        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        if window["process"].lower() != "chrome.exe":
            raise ActionRejected("This operation requires an authorized Chrome window in the foreground.")
        try:
            url, homepage = chrome_destination(url)
        except ValueError:
            raise ActionRejected("Provide a valid HTTPS address.") from None
        if not self.observer.chrome_address_bar_available(window["hwnd"]):
            raise ActionRejected(
                "Chrome's address bar is unavailable. If Chrome is showing its first-run profile chooser, "
                "choose a profile or Guest locally, then retry.",
                code="chrome_profile_required",
            )
        capability = "chrome_home" if homepage else "chrome_url"
        self._approve_window_action(lease, capability, window, "在 Chrome 打开此网址", url)

        hwnd = self._same_target(lease, window)["hwnd"]
        if not self.observer.chrome_address_bar_available(hwnd):
            raise ActionRejected(
                "Chrome's address bar disappeared. Finish profile selection locally, then retry.",
                code="chrome_profile_required",
            )
        focused = self.observer.focused_element(hwnd)
        if not focused or focused.get("password") or focused.get("enabled") is False or not focused.get("runtime_id"):
            raise ActionRejected("Chrome navigation requires verified, non-password keyboard focus.", code="focus_changed")
        self._same_target(lease, window)
        self._send_foreground(lease, window, key_sequence("ctrl+l", browser=True))
        try:
            address, _ = self._wait_for_address(lease, window)
            self._same_target(lease, window)
            self._send_foreground(lease, window, text_events(url))
            self._wait_for_address(lease, window, identity=focus_identity(address), value=url)
            self._same_target(lease, window)
            self._send_foreground(lease, window, key_sequence("enter", browser=True))
        except (ActionRejected, DesktopAuthorizationError, WindowsObservationError) as error:
            raise ActionRejected(
                "Chrome may have received part of the navigation input. Its final state could not be verified.",
                code="input_outcome_unknown", outcome_unknown=True,
            ) from error
        return {"delivered": True, "url": url}

    def _wait_for_address(self, lease: str, window: dict, *, identity=None, value=None) -> tuple[dict, str]:
        deadline = time.monotonic() + 0.5
        while True:
            hwnd = self._same_target(lease, window)["hwnd"]
            address = self.observer.focused_chrome_address(hwnd)
            if address is not None:
                if identity is not None and focus_identity(address[0]) != identity:
                    break
                if value is None or address[1] == value:
                    return address
            elif identity is not None:
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.025)
        raise ActionRejected("Chrome's address bar or the exact typed address could not be verified.")

    def press(self, lease: str, key: str, *, expected_focus: tuple | None = None) -> dict:
        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        process = window["process"].lower()
        chord = parse_key(key)
        events = key_sequence(chord, browser=process in BROWSERS)
        focused = self.observer.focused_element(window["hwnd"])
        if not focused or focused.get("password") or focused.get("enabled") is False or not focused.get("runtime_id"):
            raise ActionRejected(
                "Keyboard input requires a verified non-password focus in the authorized window.", code="focus_changed",
            )
        if expected_focus is not None and (focus_identity(focused) != expected_focus or not focused.get("editable")):
            raise ActionRejected("The approved field changed before submitting.", code="focus_changed")
        calculator_entry = chord.main in NUMPAD_KEYS and process in {"calc.exe", "calculatorapp.exe"}
        needs_editable = chord.needs_entry_target and not calculator_entry
        if needs_editable and not focused.get("editable"):
            raise ActionRejected("Numpad and punctuation input require verified editable focus.", code="focus_changed")
        key_name = chord.name
        capability = "navigation_keys" if key_name in ROUTINE_KEYS else "other_keys"
        sensitive_activation = activation_key_targets_user_data(
            focused, "enter" if chord.main == "numpad_enter" else key_name,
        )
        if expected_focus is not None and chord.main in {"enter", "return", "numpad_enter"}:
            sensitive_activation = sensitive_activation or process != "notepad.exe"
        high_risk_scope = "destructive_delete" if delete_key_targets_user_data(window, focused, key_name) else None
        details = key_name
        if sensitive_activation:
            high_risk_scope = control_approval_scope(focused.get("name"), focused.get("automation_id")) or "sensitive_actions"
            details += f" · {focused.get('name') or focused.get('automation_id')}"
        self._approve_window_action(
            lease, capability, window, "按下按键或组合键", details,
            high_risk_scope=high_risk_scope,
        )
        self._same_target(lease, window)
        after = self.observer.focused_element(window["hwnd"])
        if (
            not after or after.get("password") or after.get("enabled") is False or focus_identity(focused) != focus_identity(after)
                or ((needs_editable or expected_focus is not None) and not after.get("editable"))
        ):
            raise ActionRejected("Keyboard focus changed before input. Inspect the window again.", code="focus_changed")
        self._same_target(lease, window)
        def verify_focus() -> None:
            latest = self.observer.focused_element(window["hwnd"])
            if not latest or latest.get("password") or focus_identity(latest) != focus_identity(after):
                raise ActionRejected("Keyboard focus changed before guarded input.", code="focus_changed")

        self._send_foreground(lease, window, events, verify=verify_focus, mac_action=("key", key))
        return {"delivered": True}

    def launch_app(self, app: str, desktop_session: str | None = None) -> dict:
        self.require_running()
        self.require_scope("app_launch")
        if not operator_token_accepted():
            raise ActionRejected("Launch apps from an unelevated Windows MCP service.")
        try:
            installed = resolve_installed_app(app)
        except (OSError, ValueError) as error:
            raise ActionRejected(str(error) if isinstance(error, ValueError) else "The installed application is unavailable.") from None
        application = (str(installed.path), installed.fingerprint)
        revision = self.application_revision
        remembered = self._app_remembered(application)
        decision = "once"

        def approve(action, target, details, risk="L2"):
            nonlocal decision
            decision = self._approve_application(action, target, details, risk, scope="app_launch")

        session = self.authorize_mcp_action(
            desktop_session, "app_launch", "打开应用", installed.name,
            PromptText("{path} · 启动已核验的图形程序", path=installed.path),
            always_confirm=not remembered, approval=None if remembered else approve, application=application,
            boundary="typed-installed-launch:no-args",
        )
        self.require_running()
        if self.application_revision != revision:
            raise ActionRejected("The remembered application list changed before launch. Request approval again.")
        try:
            with pin_launch_executable(installed.path):
                validate_installed_app(installed)
                if decision == "remember":
                    self._remember_app(application, revision)
                task = self.authorizations.valid_session(session, self.transport)
                existing = {
                    window_identity(window) for window in self.observer.list_windows()
                    if window["process"].casefold() == "chrome.exe"
                } if installed.path.name.casefold() == "chrome.exe" else None
                self.require_running()
                self.authorizations.valid_session(session, self.transport)
                subprocess.Popen([str(installed.path)], executable=str(installed.path), cwd=installed.path.parent,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False)
        except (OSError, ValueError):
            raise ActionRejected("Windows could not start the approved application.") from None
        if len(task.application_approvals) < 24:
            task.application_approvals.add(application)
        result = {"launched": app, "process": installed.path.name, "desktop_session": session}
        if existing is not None:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                self.require_running()
                self.authorizations.valid_session(session, self.transport)
                for window in self.observer.list_windows():
                    if (window["process"].casefold() == "chrome.exe" and window_identity(window) not in existing
                            and self._window_app(window) == application):
                        return {**result, "window": self._reference(window)}
                time.sleep(.1)
        return result

    def set_window_state(self, lease: str, state: str) -> dict:
        window = self.current(lease)
        self._require_foreground_input_lock(lease, window=window)
        command = {"maximize": 3, "minimize": 6, "restore": 9}[state]
        self._approve_window_action(lease, "window_state", window, "更改窗口状态", state)
        if not user32.ShowWindowAsync(self._same_target(lease, window)["hwnd"], command):
            raise ActionRejected("Windows did not queue the requested window state.")
        return {"requested": state, "verification": "Observe the window before continuing."}
