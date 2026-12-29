"""Local policy, execution, auditing and cancellation, independent of MCP transport."""

import asyncio
from contextvars import copy_context
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
import logging
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time
from typing import Any, Literal
from urllib.parse import urlsplit

from .scope_prompt import PromptText
from .approval_settings import ApprovalSettings
from .background_worker import BackgroundError
from .browser import BrowserError, CdpAttachedBrowser, IsolatedBrowser, cdp_attach_allowed, validate_cdp_url
from .browser_host_client import HostedBrowser, select_browser
from .ego_backend import EgoReadOnlyBrowser, PROBE_URL, MANUAL_PREFIX, enabled_generation
from .browser_executor import BrowserExecutors, IsolatedLease
from .browser_routing import BrowserRoutes
from .cli_dispatcher import CliDispatcher
from .coordination import CoordinationHub
from .interop import AgentInteropBus
from .gemini_subagent import GeminiSubagentManager
from .endpoint import load_tunnel_extension_config
from .oauth import default_user_data_dir
from .tab_leases import TabError
from .desktop import ActionRejected, Desktop, action_delta
from .desktop_auth import ClientScope, DesktopAuthorizationError, DesktopTransport, RemoteEpochRevoked
from .desktop_backend import WindowsBackend, create_desktop_backend
from .full_access import FullAccess, SHELL_LIMITS, protected_paths
from .full_access_files import FullAccessFiles, fixed_path
from .full_access_shell import MacShellPool, ShellPool
from .platform_compat import is_macos, is_windows, is_protected_directory
from .playbooks import PlaybookStore
from .image_encoding import DEFAULT_IMAGE_MAX_EDGE, ScreenshotFormat, encode_capture, encode_capture_auto
from .local_tools import WorkspaceFiles
from .macos_permissions import MacOSPermissionError
from .phase_timing import PhaseTiming, current_timing
from .recovery import recovery_text
from .risk import is_high_risk_delete_action, is_sensitive_web_action, requires_confirmation
from .application_policy import process_file_identity
from .state import LocalState
from .tailscale_funnel import TailscaleFunnelManager
from .updater import UpdateMonitor
from .worker_job import WorkerJob, current_job
from .windows import WindowsObservationError, WindowsObserver


BrowserProfile = Literal["ephemeral", "persistent_isolated"]
ToolOutcome = Literal["success", "denied", "failed", "not_executed", "unknown"]
_CONTROL_TARGET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,59}\.exe", re.IGNORECASE | re.ASCII)
BROWSER_PROFILE_NAME = re.compile(r"[a-z0-9_-]{1,32}")
logger = logging.getLogger(__name__)


class ExecutionError(RuntimeError):
    """A sanitized local execution failure with an optional recovery hint."""


@dataclass(slots=True)
class ExecutionReceipt:
    name: str | None = None
    outcome: ToolOutcome | None = None


class Cancellation:
    """Broadcast local stop/pause while binding transport cancellation to one request."""

    def __init__(self) -> None:
        self.global_event = threading.Event()
        self.request = threading.local()

    def is_set(self) -> bool:
        local = getattr(self.request, "event", None)
        return self.global_event.is_set() or bool(local and local.is_set())


def _persistent_browser_profile_key(transport: ClientScope, hosts) -> str:
    # Persisted site data belongs to the credential, not a live remote session.
    # Reopening the master switch must neither create new directories nor
    # silently revoke explicit durable browser-profile consent.
    return sha256("\n".join([transport.label, transport.generation, *sorted(hosts)]).encode()).hexdigest()


def client_generation(token: str) -> str:
    return sha256(token.encode("ascii")).hexdigest()


class Controls:
    def __init__(self, state: LocalState, *, headless_browser: bool | None = None,
                 full_access: FullAccess | None = None,
                 enable_update_monitor: bool = False,
                 update_state_path: Path | None = None,
                 coordination_db_path: Path | None = None):
        self.state = state
        self.full_access = full_access
        self.full_access_tokens = None
        self.full_access_oauth = None
        if coordination_db_path is None:
            env_db = os.environ.get("GEMINI_MCP_COORDINATION_DB", "").strip()
            if env_db:
                coordination_db_path = Path(env_db).expanduser().resolve()
            else:
                from .state_migration import LEGACY_FULL_ACCESS_DIR_NAME, NEW_FULL_ACCESS_DIR_NAME
                resolved_state = state.folder.resolve()
                prod_user = default_user_data_dir().resolve()
                repo_state = (Path(__file__).resolve().parents[2] / ".state").resolve()
                if (resolved_state in {prod_user, repo_state} or
                        resolved_state.parent.name in {NEW_FULL_ACCESS_DIR_NAME, LEGACY_FULL_ACCESS_DIR_NAME}):
                    coordination_db_path = prod_user / "coordination.db"
                else:
                    coordination_db_path = state.folder / "coordination.db"
        self.hub = CoordinationHub(db_path=coordination_db_path)
        self.interop = AgentInteropBus(
            db_path=self.hub.db_path.with_name("interop.db"),
            audit_fn=state.audit,
        )
        self.dispatcher = CliDispatcher(self.hub)
        self.gemini_subagents = GeminiSubagentManager(controls=self, state=state, hub=self.hub)
        self.tailscale_funnel = TailscaleFunnelManager()
        self._active_public_base_url: str | None = None
        self._funnel_owned: bool = False
        self._fallback_funnel_owned: bool = False
        self._public_url_listener = None
        self._emergency_stop_listeners: list = [self.gemini_subagents.emergency_stop]
        self._emergency_durable_listeners: dict = {}
        self._emergency_expected_durable = {"oauth_revoke"} if full_access is not None else set()
        self._emergency_durable_results: dict = {}
        self._emergency_released = 0
        self._emergency_canceled = 0
        self._emergency_finish_lock = threading.Lock()
        self._emergency_cleanup_started = False
        self._emergency_cleanup_ok = False
        self._emergency_interop_done = False
        self._emergency_interop_ok = True
        self._emergency_interop_error: str | None = None
        self._session_aliases: dict[str, str] = {}
        approval_settings = ApprovalSettings.from_config(state.config)
        self.desktop_backend = create_desktop_backend(tesseract_path=state.optional_path("tesseract_path"))
        self.observer = (
            self.desktop_backend.observer
            if isinstance(self.desktop_backend, WindowsBackend)
            else self.desktop_backend
        )
        self.observer.full_access = full_access is not None
        self._close_ocr = (self.observer.close_ocr if hasattr(self.observer, "close_ocr") else self.desktop_backend.close)
        self._close_template_worker = (
            self.observer.close_template_worker
            if hasattr(self.observer, "close_template_worker")
            else (lambda: None)
        )
        self.stopped = threading.Event()
        self.launcher_stopping = False
        self.paused = threading.Event()
        self.cancelled = Cancellation()
        self._capture_worker = getattr(self.observer, "capture_worker", None)
        if self._capture_worker is not None:
            self._capture_worker.cancelled = lambda: self.stopped.is_set() or self.paused.is_set() or self.cancelled.is_set()
        self.desktop = Desktop(
            self.observer, self.stopped, self.cancelled, state.folder / "desktop-authorization.json",
            paused=self.paused, control_target=self._set_control_target, verify_client=self.verify_client,
            remote_epoch_commit_guard=self.remote_epoch_commit_guard,
            full_access=full_access, approval_settings=approval_settings,
        )
        self.desktop.hub = self.hub
        self.files = WorkspaceFiles(
            state.folder / "workspace", self.desktop, scoped_approval=state.config.get("enable_scoped_approvals") is True,
            mounts=state.config.get("workspace_mounts"),
        )
        self.shell = None
        self.full_files = None
        if full_access is not None:
            protected = protected_paths(full_access, state.folder.absolute())
            try:
                self.full_files = FullAccessFiles(state.list_setting("data_roots"), protected)
            except (ActionRejected, OSError) as error:
                raise ValueError("A full-access data root is protected or unavailable.") from error
            limits = {key: state.config.get(key, spec[0]) for key, spec in SHELL_LIMITS.items()}
            shell_pool = MacShellPool if is_macos() else ShellPool
            self.shell = shell_pool(protected, memory_mib=limits["shell_job_memory_mib"],
                                   process_limit=limits["shell_process_limit"],
                                   default_timeout=limits["shell_default_timeout_s"],
                                   max_timeout=limits["shell_max_timeout_s"])
        self.browser_hosts = state.list_setting("browser_allowed_hosts")
        self.browser_routes = BrowserRoutes(state.config.get("browser_domain_routes", {}), self.browser_hosts)
        if headless_browser is None:
            headless_browser = state.config.get("browser_headless") is True
        browser_channel = state.config.get("browser_channel", "bundled")
        if self.browser_hosts and browser_channel not in ("bundled", "chrome", "msedge"):
            raise ValueError("Set browser_channel to bundled, chrome, or msedge in local settings.")
        self.browser_mode = state.config.get("browser_host_mode", "subprocess")
        self.browser = select_browser(
            state.config,
            self.browser_hosts,
            download_root=state.optional_path("download_directory"),
            download_boundary=state.folder.parent / "downloads",
            headless=headless_browser,
            channel=None if browser_channel == "bundled" else browser_channel,
            upstream_proxy=state.config.get("browser_upstream_proxy"),
        ) if self.browser_hosts else None
        self._builtin_browser = self.browser
        self.browser_grant: str | None = None
        self.browser_session: str | None = None
        self.browser_transport: DesktopTransport = None
        self.tab_bridge = None
        self.hotkey_registered = False
        self._worker_job = WorkerJob()
        self.desktop.private_worker_window = self._private_worker_window
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="windows-control")
        self.background_worker = ThreadPoolExecutor(max_workers=4, thread_name_prefix="windows-background")
        self.shell_worker = (ThreadPoolExecutor(max_workers=1, thread_name_prefix="full-access-shell")
                             if self.shell is not None else None)
        self._shell_running = self._front_running = False
        self._background_windows: set[int] = set()
        self.active: asyncio.Future | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self._control_changed = threading.Condition()
        self._shutting_down = False
        self._browser_cleanup_scheduled = False
        self._working = False
        self._control_target = ""
        self._discard_observations = False
        if isinstance(self.browser, HostedBrowser):
            self.browser.on_disconnect = self._schedule_browser_disconnect
        self.update_monitor = UpdateMonitor(
            enabled=enable_update_monitor,
            state_config=state.config,
            state_path=update_state_path,
        )
        self.update_monitor.start()
        self.playbooks = PlaybookStore(state.folder)
        self._cdp_browser: CdpAttachedBrowser | None = None
        self._cdp_grant: str | None = None
        self._cdp_session: str | None = None
        self._cdp_transport: DesktopTransport = None
        self._cdp_url: str | None = None
        self._cdp_tab_hint: str | None = None

    def update_status(self) -> dict:
        return self.update_monitor.status_snapshot()

    def _private_worker_window(self, pid: int) -> bool:
        return self._worker_job.contains(pid) or bool(self.shell and self.shell.contains(pid))

    @contextmanager
    def remote_epoch_commit_guard(self, principal: DesktopTransport):
        """Resource lock -> token-store lock; callers verify credentials before entry.

        Covers only a short local mutation/commit. Do not acquire another
        store/coordination/OAuth lock, wait for approval, or perform network IO
        inside it. Local/safe/stdio callers retain their existing behavior.
        """
        if not isinstance(principal, ClientScope) or not principal.label.endswith("public_tunnel"):
            yield
            return
        from .full_access_tokens import TokenStorageError
        if self.full_access_tokens is None or self.stopped.is_set():
            raise RemoteEpochRevoked("Public full-access admission was revoked or expired.")
        try:
            with self.full_access_tokens.remote_epoch_commit_guard(principal.remote_epoch):
                if self.stopped.is_set():
                    raise RemoteEpochRevoked("Public full-access admission was revoked or expired.")
                yield
        except TokenStorageError as error:
            raise RemoteEpochRevoked("Remote admission cannot be verified.") from error

    def verify_client(self, client: ClientScope) -> None:
        from .full_access_tokens import TokenStorageError
        try:
            self._verify_client(client)
        except TokenStorageError as error:
            if client.remote_epoch is not None:
                raise RemoteEpochRevoked("Remote admission cannot be verified.") from error
            raise DesktopAuthorizationError("Credential storage is unavailable.") from error

    def _verify_client(self, client: ClientScope) -> None:
        if self.full_access is not None:
            if client == self.full_access.principal():
                return
            if client.instance != self.full_access.instance:
                raise DesktopAuthorizationError("The client does not belong to the full-access instance.")
            if client.label in {"full-access-oauth-local_http", "full-access-oauth-public_tunnel", "full-access-legacy-public_tunnel"}:
                public = client.label.endswith("public_tunnel")
                if public and (self.full_access_tokens is None or not self.full_access_tokens.validate_remote_epoch(client.remote_epoch)[0]):
                    raise RemoteEpochRevoked("Public full-access admission was revoked or expired.")
                if not public and client.remote_epoch is not None:
                    raise DesktopAuthorizationError("Invalid local client epoch.")
                if client == self.full_access.public_principal(client.remote_epoch):
                    return
                if self.full_access_oauth is not None and self.full_access_oauth.validate_full_access_principal(client, instance=self.full_access.instance):
                    # Do not nest the OAuth lock with the token-store lock.
                    if public and not self.full_access_tokens.validate_remote_epoch(client.remote_epoch)[0]:
                        raise RemoteEpochRevoked("Public full-access admission was revoked or expired.")
                    return
                raise DesktopAuthorizationError("The full-access OAuth credential was revoked or expired.")
            if self.full_access_tokens is None or not self.full_access_tokens.validate_principal(client, instance=self.full_access.instance):
                if client.label == "full-access-public_tunnel" and (self.full_access_tokens is None or not self.full_access_tokens.validate_remote_epoch(client.remote_epoch)[0]):
                    raise RemoteEpochRevoked("Public full-access admission was revoked or expired.")
                raise DesktopAuthorizationError("The scoped full-access credential was revoked or is not allowed.")
            return
        value = self.state.client_token(client.label)
        if value is None or not secrets.compare_digest(client.generation, client_generation(value)):
            raise DesktopAuthorizationError("The local credential for this MCP client was revoked.")

    def _discard_revoked_authorizations(self, *, close_browser: bool = True) -> None:
        grants = self.desktop.authorizations
        with grants.lock:
            candidates = {grant.transport for grant in grants.task_grants.values() if isinstance(grant.transport, ClientScope)}
        if isinstance(self.browser_transport, ClientScope):
            candidates.add(self.browser_transport)
        for client in candidates:
            try:
                self.verify_client(client)
            except DesktopAuthorizationError:
                grants.discard_client(client)
                if close_browser and self.browser and client == self.browser_transport:
                    self._release_browser()

    def mark_launcher_stop(self) -> None:
        with self._control_changed:
            self.launcher_stopping = True
            self._control_changed.notify_all()

    def _activity(self) -> str:
        if self.stopped.is_set():
            return "paused" if self.launcher_stopping else "emergency"
        if self.paused.is_set():
            return "pausing" if self._working else "paused"
        return "active" if self._working else "idle"

    def activity(self) -> str:
        with self._control_changed:
            return self._activity()

    def _set_control_target(self, process: str) -> None:
        target = process.lower() if _CONTROL_TARGET.fullmatch(process) else ""
        with self._control_changed:
            if self._working and target != self._control_target:
                self._control_target = target
                self._control_changed.notify_all()

    def wait_for_control_display(self, previous: tuple[str, str] | None) -> tuple[str, str]:
        def display():
            activity = self._activity()
            return activity, self._control_target if activity in {"active", "pausing"} else ""

        with self._control_changed:
            self._control_changed.wait_for(lambda: display() != previous)
            return display()

    def set_paused(self, pause: bool) -> bool:
        """Handle pause and resume commands from the local launcher only."""
        with self._control_changed:
            if self.stopped.is_set():
                return False
            if pause:
                self.paused.set()
                self.cancelled.global_event.set()
                self._discard_observations = True
            elif self._working:
                # A dispatched Windows or browser input can still complete.
                return False
            else:
                self.paused.clear()
            self._control_changed.notify_all()
            return True

    def _confirm_worker_job_cleanup(self) -> bool:
        """Try to confirm the global worker Job's tree actually cleared before
        closing its handle, instead of only ever sending the kill-on-close signal.

        The Job handle is always closed by the end of this call -- an emergency
        stop requires a local restart regardless, matching the existing recovery
        hint -- but attempting terminate()+wait_for_exit() first lets a stuck
        descendant be identified in the log rather than silently assumed gone.
        """
        if os.name != "nt":
            return True  # Windows Job Object is not created on POSIX.
        confirmed = False
        try:
            self._worker_job.terminate()
            confirmed = self._worker_job.wait_for_exit(1.0)
        except OSError:
            confirmed = False
        finally:
            self._worker_job.stop()
        if not confirmed:
            logger.warning("Emergency stop: the worker job tree did not confirm exit before its Job was closed.")
        return confirmed

    def _confirm_idle_worker_cleanup(self) -> None:
        """Best-effort: release the capture/OCR workers' own python-side state
        (pipes, idle timers) once the lock they need is free, after an emergency
        stop. The OS-level process tree was already reaped by the worker Job
        above; this only clears this process's own bookkeeping so a later local
        restart starts from a clean state instead of stale handles.
        """
        if self._capture_worker is not None:
            try:
                self._capture_worker.close()
            except Exception:
                logger.warning("Emergency stop: capture worker cleanup did not confirm.")
        try:
            self._close_ocr()
        except Exception:
            logger.warning("Emergency stop: OCR worker cleanup did not confirm.")
        try:
            self._close_template_worker()
        except Exception:
            logger.warning("Emergency stop: template worker cleanup did not confirm.")

    def latch_remote_stop(self, principal: ClientScope) -> None:
        # Credential validation is outside the token-store critical section.
        self.verify_client(principal)
        # The control condition is taken before the epoch lock, matching
        # Controls.run's condition -> client verification order. Only the
        # immediate in-memory latch lives inside this critical section.
        with self._control_changed:
            with self.remote_epoch_commit_guard(principal):
                self.latch_stop()

    def latch_stop(self) -> None:
        """Stop accepting execution immediately; no storage/network work here."""
        self.stopped.set()
        self.cancelled.global_event.set()
        interop = getattr(self, "interop", None)
        if interop is not None:
            interop.latch_emergency_stop()
        if self.full_access_tokens is not None:
            self.full_access_tokens.latch_emergency_close()
        with self._control_changed:
            self._control_changed.notify_all()

    def emergency_stop_receipt(self) -> dict:
        outcomes = {name: (self._emergency_durable_results.get(name, "pending")
                           if name in self._emergency_expected_durable or name in self._emergency_durable_listeners
                           else "not_required")
                    for name in ("oauth_revoke", "remote_close")}
        interop_ok = bool(getattr(self, "_emergency_interop_ok", True))
        interop_error = getattr(self, "_emergency_interop_error", None)
        durable = all(value in {"confirmed", "not_required"} for value in outcomes.values()) and interop_ok
        error = None
        if not durable:
            error = interop_error if (not interop_ok and interop_error) else "emergency_stop_persistence_unconfirmed"
        return {"local_stopped": self.stopped.is_set(),
                "local_stop_handlers_completed": self._emergency_cleanup_ok,
                "interop_stop_confirmed": interop_ok,
                "interop_stop_error": interop_error,
                "durable_confirmed": durable,
                "durable_outcomes": outcomes,
                "in_progress": False,
                "released": self._emergency_released,
                "canceled": self._emergency_canceled,
                "restart_safe": durable,
                "retry_stop_before_restart": not durable,
                "error": error,
                "ok": self.stopped.is_set() and self._emergency_cleanup_ok and durable}

    def stop(self) -> dict:
        self.latch_stop()
        # A concurrent caller observes a pending receipt, never waits behind a
        # storage operation and never initiates a duplicate credential mutation.
        if not self._emergency_finish_lock.acquire(blocking=False):
            # Do not let a duplicate wait for secondary coordination/audit reads.
            return {**self.emergency_stop_receipt(), "in_progress": True, "ok": False}
        try:
            if not self._emergency_cleanup_started:
                self._emergency_cleanup_started = True
                cleanup_ok = True
                def cleanup(fn):
                    nonlocal cleanup_ok
                    try:
                        if fn() is False:
                            cleanup_ok = False
                    except Exception:
                        cleanup_ok = False
                        logger.warning("Emergency stop local cleanup did not confirm.")
                if self.tab_bridge is not None:
                    cleanup(lambda: self.tab_bridge.leases.revoke(stop=True))
                if self.shell is not None:
                    cleanup(self.shell.stop)
                def clear_grants():
                    with self.desktop.authorizations.lock:
                        self.desktop.authorizations.task_grants.clear()
                        self.desktop.authorizations.grants.clear()
                cleanup(clear_grants)
                def release_coordination():
                    self._emergency_released = self.hub.set_emergency_stopped(True)
                cleanup(release_coordination)
                cleanup(self._confirm_worker_job_cleanup)
                for listener in list(self._emergency_stop_listeners):
                    cleanup(listener)
                cleanup(lambda: self.tailscale_funnel.stop(on_public_url=self.set_active_public_url))
                def cancel_dispatches():
                    killed = self.dispatcher.stop_all(reason="emergency_stop")
                    self._emergency_canceled = killed
                    if killed:
                        with suppress(OSError):
                            self.state.audit("hub_dispatch_emergency_stop", "L0", "success", 0, detail=f"killed={killed}")
                cleanup(cancel_dispatches)
                if self.browser and self.loop:
                    cleanup(lambda: self.loop.call_soon_threadsafe(self._close_browser_when_idle))
                cleanup(lambda: self.worker.submit(self._confirm_idle_worker_cleanup))
                self._emergency_cleanup_ok = cleanup_ok
            interop = getattr(self, "interop", None)
            if interop is not None and not getattr(self, "_emergency_interop_done", False):
                try:
                    interop.on_emergency_stop()
                except Exception as exc:
                    self._emergency_interop_ok = False
                    self._emergency_interop_error = f"interop_emergency_stop_failed:{type(exc).__name__}"
                    logger.warning("Emergency stop interop persistence did not confirm: %s", exc)
                else:
                    self._emergency_interop_done = True
                    self._emergency_interop_ok = True
                    self._emergency_interop_error = None
            # Always try all required durable operations, even after another
            # failed. Only failed/pending entries retry on a subsequent Stop.
            for name, listener in list(self._emergency_durable_listeners.items()):
                if self._emergency_durable_results.get(name) == "confirmed":
                    continue
                self._emergency_durable_results[name] = "pending"
                try:
                    listener()
                except Exception:
                    self._emergency_durable_results[name] = "failed"
                    logger.warning("Emergency stop durable operation did not confirm: %s", name)
                else:
                    self._emergency_durable_results[name] = "confirmed"
            return self.emergency_stop_receipt()
        finally:
            self._emergency_finish_lock.release()

    def set_public_url_listener(self, listener) -> None:
        self._public_url_listener = listener

    def add_emergency_stop_listener(self, listener) -> None:
        self._emergency_stop_listeners.append(listener)

    def expect_emergency_durable(self, name: str) -> None:
        if name not in {"oauth_revoke", "remote_close"}:
            raise ValueError("Invalid emergency durable listener")
        self._emergency_expected_durable.add(name)

    def add_emergency_durable_listener(self, name: str, listener) -> None:
        if name in self._emergency_durable_listeners:
            raise ValueError("Invalid emergency durable listener")
        self.expect_emergency_durable(name)
        self._emergency_durable_listeners[name] = listener
        if self.stopped.is_set():
            self.stop()  # A late participant is never falsely considered complete.

    def set_active_public_url(self, public_base_url: str | None, *, from_funnel: bool = False) -> dict[str, Any]:
        self._active_public_base_url = public_base_url
        self._funnel_owned = bool(public_base_url) and from_funnel
        if not public_base_url:
            self._fallback_funnel_owned = False
        if self._public_url_listener is not None:
            self._public_url_listener(public_base_url)
        return self.tunnel_extension_status()

    def tunnel_extension_status(self) -> dict[str, Any]:
        cfg = load_tunnel_extension_config()
        funnel_state = self.tailscale_funnel.status()
        if self._funnel_owned and not funnel_state.get("running"):
            self._funnel_owned = False
            self.tailscale_funnel.stop(on_public_url=lambda _u: self.set_active_public_url(None))
            funnel_state = self.tailscale_funnel.status()
        active_url = self._active_public_base_url
        if active_url is None and funnel_state.get("running") and funnel_state.get("public_url"):
            active_url = funnel_state["public_url"]
        active = bool(active_url)
        mode = "tailscale_funnel" if active or cfg.get("mode") == "tailscale_funnel" else "standard"
        return {
            "mode": mode,
            "active": active,
            "public_url": active_url,
            "mcp_url": f"{active_url}/mcp" if active_url else None,
            "funnel_running": bool(funnel_state.get("running")),
            "fallback_owned": bool(self._fallback_funnel_owned and funnel_state.get("running")),
        }

    def warm_capture(self) -> None:
        if not is_windows():
            return
        token = current_job.set(self._worker_job)
        try:
            self._capture_worker.warm()
        finally:
            current_job.reset(token)

    def warm_ocr(self) -> None:
        if not is_windows():
            return
        from .winrt_ocr import _engine

        self.worker.submit(_engine)

    def _close_browser_when_idle(self) -> None:
        with self._control_changed:
            if self._shutting_down or self._browser_cleanup_scheduled:
                return
            if self.active and not self.active.done():
                self.active.add_done_callback(lambda _: self._close_browser_when_idle())
            else:
                self.active = self.loop.run_in_executor(self.worker, self._release_browser)
                self._browser_cleanup_scheduled = True

    def bind_session_alias(self, mcp_session_id: str, session_key: str) -> None:
        if mcp_session_id and session_key and mcp_session_id != session_key:
            with self._control_changed:
                if len(self._session_aliases) >= 256:
                    self._session_aliases.pop(next(iter(self._session_aliases)))
                self._session_aliases[mcp_session_id] = session_key

    def close_desktop_transport(self, transport: str) -> None:
        """Revoke a confirmed closed transport and serialize its browser teardown."""
        self.desktop.authorizations.close_transport(transport)
        alias = None
        with self._control_changed:
            alias = self._session_aliases.pop(transport, None)
            shared_alias = alias is not None and alias in self._session_aliases.values()
        for key in ("mcp:" + sha256(transport.encode()).hexdigest(), None if shared_alias else alias):
            if key:
                self.hub.unbind_session(key)
        if self.tab_bridge is not None:
            self.tab_bridge.leases.revoke(transport=transport)
            self.tab_bridge.leases.revoke(mcp_session=transport)
        with self._control_changed:
            if not self._shutting_down and self.browser is not None:
                self.worker.submit(self._close_transport_browser, transport)

    def _close_transport_browser(self, transport: str) -> None:
        if transport == self.browser_transport:
            self._release_browser()

    def _schedule_browser_disconnect(self) -> None:
        with self._control_changed:
            if not self._shutting_down:
                self.worker.submit(self._discard_disconnected_browser)

    def _discard_disconnected_browser(self) -> None:
        if self.browser_grant is not None and not self.browser.running:
            self._release_browser()

    def shutdown(self) -> None:
        with self._control_changed:
            if self._shutting_down:
                return
            self._shutting_down = True
            self.stopped.set()
            self.cancelled.global_event.set()
            if self.tab_bridge is not None:
                self.tab_bridge.leases.revoke(stop=True)
            if self.shell is not None:
                self.shell.stop()
            if self._working:
                self._worker_job.stop()
            if self.browser and not self._browser_cleanup_scheduled:
                self.worker.submit(self._release_browser)
            self._control_changed.notify_all()
        self.update_monitor.stop()
        with suppress(Exception):
            self.gemini_subagents.shutdown()
        try:
            if self.shell_worker is not None:
                self.shell_worker.shutdown(wait=True, cancel_futures=False)
            self.background_worker.shutdown(wait=True, cancel_futures=False)
            self.worker.shutdown(wait=True, cancel_futures=False)
        finally:
            try:
                if self._capture_worker is not None:
                    self._capture_worker.close()
            finally:
                try:
                    self._close_ocr()
                finally:
                    try:
                        self._close_template_worker()
                    finally:
                        try:
                            self._worker_job.stop()
                        finally:
                            try:
                                self.tailscale_funnel.stop(on_public_url=self.set_active_public_url)
                            finally:
                                try:
                                    self.dispatcher.stop_all(reason="shutdown")
                                finally:
                                    try:
                                        if self.stopped.is_set():
                                            self.hub.set_emergency_stopped(True)
                                            with suppress(Exception):
                                                self.interop.on_emergency_stop()
                                    finally:
                                        self.hub.close()
                                        with suppress(Exception):
                                            self.interop.close()

    async def run(self, name: str, risk: str, function, *args, transport: DesktopTransport = None,
                  connector_tool: ExecutionReceipt | None = None, background: bool = False,
                  session_key: str | None = None, agent_id: str | None = None):
        if connector_tool is not None:
            connector_tool.name = name  # The caller is a registered server tool, not request data.
        with self._control_changed:
            if self.stopped.is_set():
                raise ExecutionError(recovery_text("emergency_stop", "Emergency stop is active. Restart V2 locally to resume.", tool=name))
            if self.paused.is_set():
                raise ExecutionError(recovery_text(
                    "control_paused", "Computer control is paused. Resume it in the local opencomputeruse console.", tool=name,
                ))
            hwnd = self._background_hwnd(args, transport, name) if background else None
            front_busy = self.active is not None and not self.active.done()
            shell_lane = name == "shell_run" and self.shell_worker is not None
            ordinary_busy = front_busy or (
                not background and (self._front_running or self._background_windows)
            ) or (background and (hwnd in self._background_windows or len(self._background_windows) >= 4))
            lane_busy = self._shell_running if shell_lane else ordinary_busy
            if lane_busy:
                raise ExecutionError(recovery_text(
                    "operation_busy", "An operation already owns this window or the required control lane.", tool=name,
                ))
            self.loop = asyncio.get_running_loop()
            if not self._working:
                self.cancelled.global_event.clear()
            if self._discard_observations:
                self.desktop.invalidate_observations()
                self._discard_observations = False
            request_cancel = threading.Event()
            operation = partial(
                self._run, name, risk, function, args, transport, connector_tool, hwnd, request_cancel, shell_lane,
                session_key, agent_id,
            )
            executor = self.shell_worker if shell_lane else self.background_worker if background else self.worker
            operation_future = self.loop.run_in_executor(executor, copy_context().run, operation)
            if shell_lane:
                self._shell_running = True
            elif hwnd is None:
                self.active = operation_future
                self._front_running = True
            else:
                self._background_windows.add(hwnd)
            self._working = True
            self._control_changed.notify_all()
        self.update_monitor.stop()
        try:
            return await asyncio.shield(operation_future)
        except asyncio.CancelledError:
            request_cancel.set()
            operation_future.add_done_callback(lambda result: None if result.cancelled() else result.exception())
            raise

    def _background_hwnd(self, args: tuple, transport: DesktopTransport, name: str) -> int:
        try:
            if isinstance(transport, ClientScope):
                self.verify_client(transport)
            grant = self.desktop.authorizations.valid(args[0], transport)
            if not grant.background:
                raise ExecutionError(recovery_text(
                    "background_authorization_required", "Select the window with background=true.", tool=name,
                ))
            return grant.window["hwnd"]
        except DesktopAuthorizationError as error:
            if getattr(error, "code", None) == "LEASE_EXPIRED":
                raise ExecutionError(recovery_text(error.code, str(error), tool=name)) from None
            raise ExecutionError(str(error)) from None

    def _run(self, name: str, risk: str, function, args, transport,
             connector_tool: ExecutionReceipt | None, hwnd: int | None, request_cancel: threading.Event,
             shell_lane: bool = False, session_key: str | None = None, agent_id: str | None = None):
        started = time.monotonic()
        result: ToolOutcome = "failed"
        dispatched = False
        client_id = transport.label if isinstance(transport, ClientScope) else None
        self.desktop.start_request(name)
        self.desktop.transport = transport
        self.desktop.session_key = session_key or "local"
        self.desktop.agent_id = agent_id
        self.cancelled.request.event = request_cancel
        job_token = current_job.set(self._worker_job)
        timing = PhaseTiming()
        timing_token = current_timing.set(timing)
        self.desktop.used_high_risk_approval = False
        try:
            if isinstance(transport, ClientScope):
                self.verify_client(transport)
                self._discard_revoked_authorizations(close_browser=hwnd is None and not shell_lane)
            if risk in {"L2", "L3"}:
                self.state.audit(name, risk, "requested", 0, client_id=client_id)
            if self.stopped.is_set():
                raise ActionRejected("Emergency stop is active. Restart V2 locally to resume.", code="emergency_stop")
            if self.paused.is_set():
                raise ActionRejected("Computer control is paused.", code="control_paused")
            if self.cancelled.is_set():
                raise ActionRejected("The operation was cancelled before execution.", code="operation_cancelled")
            dispatched = True
            if connector_tool is not None:
                connector_tool.outcome = "unknown"
            value = function(*args)
            if isinstance(transport, ClientScope):
                try:
                    self.verify_client(transport)
                except DesktopAuthorizationError as error:
                    if risk == "L0":
                        raise
                    raise ActionRejected(
                        "The client credential was revoked during execution. Verify the result before retrying.",
                        code="action_outcome_unknown", outcome_unknown=True,
                    ) from error
            if name == "batch_actions" and value["failed_index"] is not None:
                result = "unknown" if value["failure"]["outcome"] == "unknown" or value["completed_steps"] else "denied"
                return value
            if self.stopped.is_set() or self.paused.is_set() or self.cancelled.is_set():
                raise ActionRejected(
                    "Computer control was interrupted. An action already dispatched to the app may have taken "
                    "effect. Inspect the app before retrying.",
                    code="action_outcome_unknown", outcome_unknown=True,
                )
            result = ("unknown" if (name.startswith("browser_isolated_") or name in {"browser_run", "shell_run"})
                      and isinstance(value, dict)
                      and value.get("outcome") == "unknown" else "success")
            return value
        except (ActionRejected, DesktopAuthorizationError) as error:
            result = "denied"
            if isinstance(error, RemoteEpochRevoked) and dispatched and risk != "L0":
                # Function entry is not proof of commit or non-commit. Preserve
                # uncertainty instead of replaying a possibly delivered action.
                result = "unknown"
                self.desktop.invalidate_observations()
                raise ExecutionError(recovery_text("action_outcome_unknown", "Remote admission was revoked during execution. Verify the result before retrying.", tool=name, outcome_unknown=True)) from None
            if isinstance(error, ActionRejected) and error.code:
                if error.outcome_unknown:
                    result = "unknown"
                    self.desktop.invalidate_observations()
                raise ExecutionError(recovery_text(
                    error.code, str(error), tool=name, outcome_unknown=error.outcome_unknown,
                )) from None
            if getattr(error, "code", None) == "LEASE_EXPIRED":
                raise ExecutionError(recovery_text(error.code, str(error), tool=name)) from None
            raise ExecutionError(str(error)) from None
        except (WindowsObservationError, MacOSPermissionError) as error:
            raise ExecutionError(recovery_text(error.code, str(error), tool=name)) from None
        except BackgroundError as error:
            unknown = error.code in {"background_action_unknown", "background_action_failed"}
            if unknown:
                result = "unknown"
                self.desktop.invalidate_observations()
            raise ExecutionError(recovery_text(error.code, str(error), tool=name, outcome_unknown=unknown)) from None
        except TabError as error:
            result = "denied"
            raise ExecutionError(recovery_text(error.code, str(error), tool=name)) from None
        except BrowserError as error:
            if error.code == "browser_disconnected":
                self._discard_disconnected_browser()
            if error.code:
                if error.outcome_unknown:
                    result = "unknown"
                raise ExecutionError(recovery_text(
                    error.code, str(error), tool=name, outcome_unknown=error.outcome_unknown,
                )) from None
            raise ExecutionError(str(error)) from None
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            logger.warning("%s failed with %s", name, type(error).__name__)
            raise ExecutionError("The local V2 operation failed. Check the audit and local prerequisites.") from None
        finally:
            if dispatched and (self.stopped.is_set() or self.cancelled.is_set()):
                result = "unknown"
            rollback_start = getattr(self.cancelled.request, "rollback_browser_start", None)
            if rollback_start is not None:
                del self.cancelled.request.rollback_browser_start
                if result != "success":
                    rollback_start()
            self.desktop.transport = None
            self.desktop.session_key = "local"
            self.desktop.agent_id = None
            if connector_tool is not None and dispatched:
                connector_tool.outcome = result
            try:
                effective_risk = "L3" if self.desktop.used_high_risk_approval else risk
                self.state.audit(name, effective_risk, result, round((time.monotonic() - started) * 1000),
                                 client_id=client_id, phases=timing.milliseconds())
            except OSError:
                logger.error("Unable to append the local audit event")
                self.stop()
            finally:
                del self.cancelled.request.event
                current_timing.reset(timing_token)
                current_job.reset(job_token)
                with self._control_changed:
                    if shell_lane:
                        self._shell_running = False
                    elif hwnd is not None:
                        self._background_windows.remove(hwnd)
                    else:
                        self._front_running = False
                    self._working = bool(self._front_running or self._background_windows or self._shell_running)
                    if not self._working:
                        self._control_target = ""
                    self._control_changed.notify_all()

    def start_browser(
        self, desktop_session: str | None = None, profile: BrowserProfile = "ephemeral", visible: bool | None = None,
        profile_name: str | None = None, url: str | None = None, include_snapshot: bool = False,
    ) -> dict[str, Any]:
        self.desktop.require_scope("browser")
        ego_generation = enabled_generation(self.state.folder)
        if isinstance(self.browser, EgoReadOnlyBrowser):
            if self.browser.running:
                raise ActionRejected("An EgoLite synthetic lease is already active.")
            self._release_browser()
            self.browser = self._builtin_browser
        if ego_generation is not None or url == PROBE_URL or (url and url.startswith(MANUAL_PREFIX)):
            if ego_generation is None:
                raise BrowserError("Enable EgoLite locally and acknowledge its risk before the probe.", code="ego_disabled")
            if url != PROBE_URL or profile != "ephemeral" or profile_name is not None or visible is False:
                raise BrowserError("EgoLite supports only the explicit ocu://ego-probe synthetic QA route; real website navigation and metadata are unavailable.", code="ego_unsupported")
            if not self.browser_hosts or self.browser is None:
                raise ActionRejected("Configure browser_allowed_hosts locally before using the browser probe.")
            if self.browser.running:
                raise ActionRejected("An isolated browser session is already active.")
            return self._start_ego_probe(desktop_session, include_snapshot, ego_generation)
        if include_snapshot and not url:
            raise BrowserError("Supply url to include the initial snapshot.", code="browser_start_url_required")
        if not self.browser:
            raise ActionRejected("Configure browser_allowed_hosts locally to enable the isolated browser.")
        running = self.browser.check_running() if isinstance(self.browser, HostedBrowser) else self.browser.running
        if running:
            raise ActionRejected("An isolated browser session is already active.")
        self._discard_disconnected_browser()
        if url is not None:
            self.browser.validate_navigation(url)
            route = self.browser_routes.get(url)
            if route == "real_tab":
                raise BrowserError("The local route recommends an explicit Chrome tab handoff.",
                                   code="browser_real_tab_route")
            if route is not None and profile_name is None:
                profile, profile_name = "persistent_isolated", route
        if profile_name is not None and profile != "persistent_isolated":
            raise ActionRejected("Name a persistent profile only with the persistent_isolated profile.",
                                 code="profile_name_requires_persistent")
        if profile_name is not None and not BROWSER_PROFILE_NAME.fullmatch(profile_name):
            raise ActionRejected("Use 1-32 lowercase letters, digits, dashes or underscores for the profile name.",
                                 code="invalid_profile_name")
        headless = self.browser.default_headless if visible is None else not visible
        override = headless != self.browser.default_headless
        if override and self.state.config.get("allow_browser_visibility_override") is not True:
            raise ActionRejected("The requested visibility conflicts with the local browser_headless setting.")
        profile_path = None
        target = PromptText("独立 Chromium（临时资料）")
        if profile == "persistent_isolated":
            transport = self.desktop.transport
            if self.state.config.get("enable_persistent_browser_profiles") is not True or not isinstance(transport, ClientScope):
                raise ActionRejected("Persistent browser profiles require local opt-in and an independent MCP credential.")
            base = self.state.folder.absolute() / "browser-profiles"
            key = _persistent_browser_profile_key(transport, self.browser_hosts)
            profile_path = base / key if profile_name is None else base / key / f"named-{profile_name}"
            target = (PromptText("独立 Chromium（保留此工作流的独立登录资料：{name}）", name=profile_name) if profile_name
                      else PromptText("独立 Chromium（保留此客户端的独立登录资料）"))
        hosts = ", ".join(self.browser_hosts)
        details = PromptText("无界面运行 · 允许域名 {hosts}" if headless else "显示隔离窗口 · 允许域名 {hosts}", hosts=hosts)
        if self.browser.upstream_proxy is not None:
            # The upstream resolves and connects, so record that the egress decision moved.
            self.state.audit("browser_upstream_proxy", "L2", "configured", 0,
                             detail="upstream " + self.browser.upstream_proxy[0])
        policy = self.desktop.local_policy()
        created_task = None
        start_attempted = False
        complete = False

        def remember_task(session: str) -> None:
            nonlocal created_task
            created_task = session

        def rollback() -> None:
            if start_attempted:
                try:
                    self._release_browser()
                except Exception as error:
                    logger.warning("Failed to clean up an isolated browser start (%s)", type(error).__name__)
            if created_task is not None:
                try:
                    self.desktop.end_session(created_task)
                except Exception as error:
                    logger.warning("Failed to release an isolated browser start task (%s)", type(error).__name__)

        tracking = {"on_task_created": remember_task} if url is not None else {}
        try:
            if (not self.desktop.approval_settings.scope_only and self.desktop.scopes.enabled is not True
                    and policy.auto_approves_browser_start(self.browser_hosts)):
                desktop_session = self.desktop.auto_authorize_mcp_action(desktop_session, "browser_start", **tracking)
                self.state.audit("auto_approved_browser_start", "L2", "no_prompt", 0, detail=hosts)
            else:
                desktop_session = self.desktop.authorize_mcp_action(
                    desktop_session, "browser_start", "启动隔离浏览器", target, details, **tracking,
                )
            if profile_path is not None:
                self.verify_client(transport)
                if profile_path.resolve(strict=False) != profile_path:
                    raise ActionRejected("The isolated profile directory has been redirected.")
                profile_path.mkdir(parents=True, exist_ok=True)
            start_attempted = True
            result = self.browser.start(profile_path, headless=headless) if override else self.browser.start(profile_path)
            self.browser_grant = lease = secrets.token_urlsafe(24)
            self.browser_session = desktop_session
            self.browser_transport = self.desktop.transport
            response = {"lease": lease, "desktop_session": desktop_session, "profile": profile,
                        "profile_name": profile_name, "visible": not headless, **result}
            if url is not None:
                navigation = self.browser_action(lease, self.browser_url, (url,), False)
                if navigation.get("outcome") == "unknown":
                    return {"outcome": "unknown", "navigation": navigation}
                response["navigation"] = navigation
                if include_snapshot:
                    snapshot = self._browser_navigation_snapshot(lease)
                    response["snapshot"] = {"snapshot_id": snapshot["snapshot_id"], "elements": snapshot["elements"]}
                self.desktop.require_running()
                self.scoped_browser(lease)
                if hasattr(self.cancelled.request, "event"):
                    # The dispatcher rechecks cancellation and credentials before returning.
                    self.cancelled.request.rollback_browser_start = rollback
            complete = True
            return response
        finally:
            if url is not None and not complete:
                rollback()

    def _start_ego_probe(self, desktop_session, include_snapshot, generation):
        created_task = None
        created = None
        lease = None
        transport = self.desktop.transport

        def check_owner():
            self.desktop.require_running()
            if self.desktop.transport != transport or created is None:
                raise ActionRejected("The EgoLite task transport is no longer authorized.")
            self.desktop.authorizations.valid_session(created, transport)
            if lease is not None and (self.browser_grant != lease or self.browser_transport != transport):
                raise ActionRejected("The EgoLite browser lease is no longer active.")

        probe = EgoReadOnlyBrowser(self.state.folder, self.state.audit, generation, check_owner)

        def remember_task(session):
            nonlocal created_task
            created_task = session

        def rollback():
            probe.close()
            if self.browser is probe:
                self._release_browser()
                self.browser = self._builtin_browser
            if created_task is not None:
                with suppress(Exception):
                    self.desktop.end_session(created_task)

        try:
            created = self.desktop.authorize_mcp_action(
                desktop_session, "browser_start", PromptText("EgoLite 合成测试探针"),
                PromptText("浏览器"), PromptText("读取固定离线合成测试数据；不访问网站"),
                on_task_created=remember_task, boundary="Browser Browser",
            )
            check_owner()
            self._browser_observation(created, probe, backend="egolite")
            check_owner()
            if enabled_generation(self.state.folder) != generation:
                raise BrowserError("EgoLite consent changed during authorization.", code="ego_revoked")
            response = probe.start()
            self.desktop.require_running()
            if enabled_generation(self.state.folder) != generation or not probe.running:
                raise BrowserError("EgoLite consent changed during probe.", code="ego_revoked")
            self.browser = probe
            self.browser_grant = lease = secrets.token_urlsafe(24)
            self.browser_session = created
            self.browser_transport = self.desktop.transport
            result = {"lease": lease, "desktop_session": created, "profile": "ephemeral", "profile_name": None,
                      "visible": True, **response, "capabilities": ["snapshot", "close"],
                      "synthetic_only": True, "metadata_only": False}
            if include_snapshot:
                snap = self.browser_snapshot(lease, False, None)
                result["snapshot"] = snap
            self.desktop.require_running()
            self.scoped_browser(lease)
            if hasattr(self.cancelled.request, "event"):
                self.cancelled.request.rollback_browser_start = rollback
            return result
        except BaseException:
            rollback()
            raise

    def _active_browser_session(self, lease: str) -> str | None:
        if self._cdp_grant and lease == self._cdp_grant:
            return self._cdp_session
        return self.browser_session

    def _release_cdp_browser(self) -> None:
        browser = self._cdp_browser
        if hasattr(self, "_legacy_origin_grants"):
            self._legacy_origin_grants = {grant for grant in self._legacy_origin_grants if grant[1] != self._cdp_grant}
        self._cdp_browser = None
        self._cdp_grant = None
        self._cdp_session = None
        self._cdp_transport = None
        self._cdp_url = None
        self._cdp_tab_hint = None
        if browser is not None:
            with suppress(Exception):
                browser.close()

    def _browser_context(self, browser, *, backend=None):
        if isinstance(browser, EgoReadOnlyBrowser) or backend == "egolite":
            return ("egolite", "ocu://ego-probe", 0)
        backend = backend or ("cdp" if browser is self._cdp_browser else "isolated")
        data = browser.authorization_context()
        origin, epoch = data.get("origin"), data.get("epoch")
        frames = data.get("frames", [])
        if (not isinstance(origin, str) or type(epoch) is not int or not isinstance(frames, list)
                or not all(isinstance(item, str) for item in frames)):
            raise BrowserError("Could not verify browser origin and document.", code="browser_origin_invalid")
        return backend, origin, epoch, tuple(sorted(set(frames)))

    @staticmethod
    def _browser_boundary(context):
        return f"Browser {context[0]} {context[1]}"

    def _browser_observation(self, session, browser, *, backend=None):
        context = self._browser_context(browser, backend=backend)
        origins = {context[1], *(context[3] if len(context) > 3 else ())} - {"about:blank"}
        request = self.desktop._request
        receipts = getattr(request, "receipts", ())
        for origin in sorted(origins):
            boundary = self._browser_boundary((context[0], origin))
            if self.desktop.scopes.enabled is True:
                if not any(grant["scope"]["boundary"] == boundary and grant["scope"]["action"] == "observe"
                           for grant in receipts):
                    self.desktop._authorize_scope("observe", "观察浏览器", boundary, PromptText("读取页面内容和截图"),
                                                  session=session, risk="L1", boundary=boundary)
            else:
                approved = getattr(self, "_legacy_origin_grants", None)
                if approved is None:
                    approved = self._legacy_origin_grants = set()
                lease = self._cdp_grant if browser is self._cdp_browser else self.browser_grant
                identified = isinstance(self.desktop.transport, (ClientScope, str))
                if not identified:
                    approved = getattr(request, "browser_observations", None)
                    if approved is None:
                        approved = request.browser_observations = set()
                key = (session, lease, self.desktop.transport, boundary)
                if key not in approved:
                    self.desktop.approve("Observe browser origin", boundary, "Read page content and screenshots for this browser lease only",
                                         risk="L1", scope="browser", require_confirmation=True)
                    if self._browser_context(browser, backend=backend) != context:
                        raise BrowserError("Browser document changed during authorization.", code="browser_origin_changed")
                    if len(approved) >= 1024:
                        approved.clear()
                    approved.add(key)
        if self._browser_context(browser, backend=backend) != context:
            raise BrowserError("Browser document changed during authorization.", code="browser_origin_changed")
        return context

    def _ensure_result_origin(self, browser, result):
        from .browser import browser_origin
        current = self._browser_context(browser)
        if isinstance(result, dict) and result.get("url"):
            if browser_origin(result["url"]) != current[1]:
                raise BrowserError("Browser response no longer belongs to the authorized origin.", code="browser_origin_changed")
        return current

    def _browser_recheck(self, browser, expected):
        self.desktop.require_running()
        if self._browser_context(browser) != expected:
            raise BrowserError("Browser document changed; authorize and inspect it again.", code="browser_origin_changed")


    def scoped_browser(self, lease: str, *, allow_expired_task: bool = False, allow_closed: bool = False, observe: bool = True) -> IsolatedBrowser:
        self.desktop.require_scope("browser")
        if self._cdp_grant and lease == self._cdp_grant and self._cdp_browser is not None:
            if self._cdp_transport != self.desktop.transport:
                raise ActionRejected("There is no active CDP browser session for this authorization.")
            if not allow_expired_task:
                self.desktop.authorizations.valid_session(self._cdp_session, self.desktop.transport)
                if observe:
                    self._browser_observation(self._cdp_session, self._cdp_browser)
            if not allow_closed and not self._cdp_browser.running:
                raise BrowserError.disconnected()
            return self._cdp_browser  # type: ignore[return-value]
        record = (IsolatedLease(self.browser_grant, self.browser_session, self.browser_transport)
                  if self.browser_grant and self.browser_session else None)
        browser = BrowserExecutors(self.browser, self.tab_bridge).resolve(record, lease, self.desktop.transport)
        if browser is None:
            raise ActionRejected("There is no active isolated browser session for this authorization.")
        if not allow_expired_task:
            self.desktop.authorizations.valid_session(self.browser_session, self.desktop.transport)
            if observe:
                self._browser_observation(self.browser_session, browser)
        if isinstance(browser, EgoReadOnlyBrowser) and not browser.running:
            self._release_browser()
            self.browser = self._builtin_browser
            raise BrowserError("EgoLite consent expired or was revoked.", code="ego_revoked")
        if not allow_closed and not browser.running:
            raise BrowserError.disconnected()
        return browser

    def end_session(self, desktop_session: str) -> dict:
        result = self.desktop.end_session(desktop_session)
        skey = self.desktop.session_key
        aid = self.desktop.agent_id or self.hub.resolve_agent_id(skey)
        if aid:
            self.hub.release_implicit_locks(aid, resource="foreground_input")
        if self.tab_bridge is not None:
            self.tab_bridge.leases.revoke(task=desktop_session, transport=self.desktop.transport)
        if self.shell is not None:
            self.shell.end_task(desktop_session)
        if self.browser and desktop_session == self.browser_session and self.desktop.transport == self.browser_transport:
            self._release_browser()
        if self._cdp_browser is not None and desktop_session == self._cdp_session and self.desktop.transport == self._cdp_transport:
            self._release_cdp_browser()
        return result

    def offer_fixture_tab(self, task, window_lease):
        bridge = self.tab_bridge
        if bridge is None or not isinstance(self.desktop.transport, str):
            raise ActionRejected("A private stateful MCP task is required.", code="tab_pairing_denied")
        self.desktop.require_scope("browser")
        grant = self.desktop._grant(window_lease)
        browser = self.observer.companion_browser(self.observer.window_info(grant.window["hwnd"]))
        if (grant.desktop_session != task or grant.background or browser is None
                or browser.family != bridge.fixture_browser):
            raise ActionRejected("Authorize the fixture window first.", code="tab_pairing_denied")
        owner = self.desktop.authorizations.valid_session(task, self.desktop.transport)
        return bridge.leases.offer(task, self.desktop.transport, window_lease, bridge.origin,
                                   owner.expires_at, browser=browser)

    def _authorize_tab_read(self, task, grant, origin):
        from .tab_bridge import tab_prompts
        action, description, _, _ = tab_prompts()
        self.desktop._authorize_scope("observe", action, origin, description, session=task,
                                      application=grant.application, risk="L1", boundary=Controls._browser_boundary(("real_tab", origin)))

    def bind_real_tab(self, task, window_lease, origin, mcp_session):
        bridge = self.tab_bridge
        self.desktop.require_scope("browser")
        if (bridge is None or not mcp_session or self.desktop.transport is None
                or origin not in getattr(bridge, "origins", ())):
            raise TabError("tab_pairing_denied")
        bridge.require_enabled(origin)
        grant = self.desktop._grant(window_lease)
        owner = self.desktop.authorizations.valid_session(task, self.desktop.transport)
        window = self.observer.window_info(grant.window["hwnd"])
        browser = self.observer.companion_browser(window)
        if (grant.desktop_session != task or grant.background or browser is None
                or not bridge.accepts_browser(browser)):
            raise TabError("tab_pairing_denied")
        foreground = self.observer.foreground_window()
        if not foreground or foreground.get("hwnd") != window["hwnd"]:
            raise TabError("foreground_changed")
        expires = min(owner.expires_at, grant.expires_at or owner.expires_at)
        scoped = self.desktop.scopes.enabled is True
        if scoped:
            self._authorize_tab_read(task, grant, origin)
            self.desktop._grant(window_lease)
            if (self.observer.foreground_window() or {}).get("hwnd") != window["hwnd"]:
                raise TabError("foreground_changed")
        if self.desktop.approval_settings.scope_only or scoped:
            token = bridge.request_bind(task, self.desktop.transport, window_lease, origin, expires,
                                        mcp_session, browser=browser)
            return {"state": "bound", "lease": token, "origin": origin, "browser": browser.family}
        with bridge.leases.lock:
            pairing = bridge.leases.offer(task, self.desktop.transport, window_lease, origin,
                                          expires, mcp_session, browser=browser)
            return {"state": "waiting_for_user", "lease": bridge.leases.lease.token,
                    "pairing_code": pairing, "expires_in": 60}

    def real_tab_action(self, operation, token, mcp_session, snapshot_id=None, ref=None, resume=False):
        bridge = self.tab_bridge
        if bridge is None or not mcp_session:
            raise TabError("tab_lease_revoked")
        record = bridge.leases.owned(token, self.desktop.transport, mcp_session)
        if BrowserExecutors(self.browser, bridge).resolve(record, token, self.desktop.transport) is None:
            raise TabError("tab_lease_revoked")
        if operation == "revoke":
            bridge.leases.revoke(mcp_session=mcp_session, task=record.task)
            return {"revoked": True}
        if record.connection is None:
            return {"state": "waiting_for_user", "reason": "pairing_required"}
        window = self.desktop._grant(record.window_lease).window
        def in_native_dialog(foreground):
            if not foreground or foreground.get("owner_hwnd") != window["hwnd"]:
                return False
            if foreground["class_name"] == "#32770":
                return True
            return record.browser is not None and self.observer.companion_browser(foreground) == record.browser

        foreground = self.observer.foreground_window()
        waiting = {"state": "waiting_for_user", "reason": "native_dialog", "resume_with": "snapshot"}
        if in_native_dialog(foreground):
            bridge.waiting_token = token
            bridge.snapshot_id = None
        if bridge.waiting_token == token:
            if not resume or operation != "snapshot" or not foreground or foreground["hwnd"] != window["hwnd"]:
                return waiting
            if record.browser is not None and self.observer.companion_browser(foreground) != record.browser:
                raise TabError("viewport_unverified")
            value = self.fixture_tab_action("snapshot")
            self.observer.fixture_viewport(window["hwnd"], bridge.snapshot_title, cancelled=self.cancelled.is_set)
            bridge.waiting_token = None
            return value
        result = self.fixture_tab_action(operation, snapshot_id, ref)
        if operation == "click" and in_native_dialog(self.observer.foreground_window()):
            bridge.waiting_token = token
            bridge.snapshot_id = None
            return {**result, **waiting}
        return result

    def fixture_tab_action(self, operation, snapshot_id=None, element_ref=None):
        bridge = self.tab_bridge
        if bridge is None:
            raise TabError("tab_lease_revoked")
        lease = bridge.leases.current()

        def check():
            bridge.require_enabled(lease.origin, high_risk=operation == "click")
            self.desktop.require_running()
            self.desktop.require_scope("browser")
            if self.desktop.transport != lease.transport or bridge.leases.current() != lease:
                raise TabError("tab_lease_revoked")
            self.desktop.authorizations.valid_session(lease.task, lease.transport)
            window_grant = self.desktop._grant(lease.window_lease)
            if lease.browser is not None:
                current = self.observer.window_info(window_grant.window["hwnd"])
                if self.observer.companion_browser(current) != lease.browser:
                    raise TabError("viewport_unverified")

        check()
        if operation == "snapshot":
            if bridge.title is None and self.desktop.scopes.enabled is True:
                grant = self.desktop._grant(lease.window_lease)
                self._authorize_tab_read(lease.task, grant, lease.origin)
                check()
            result = bridge.snapshot(lease)
            check()
            return result
        if operation == "revoke":
            bridge.leases.revoke(transport=lease.transport, task=lease.task)
            return {"revoked": True}
        if operation != "click":
            raise TabError("tab_protocol_error")
        bridge.check_snapshot(lease, snapshot_id, element_ref)
        if bridge.title is None:
            # Button scripts can have side effects even without an HTML form.
            from .tab_bridge import tab_prompts
            _, _, action, warning = tab_prompts()
            self.desktop.approve(action, lease.origin, f"{warning} · {element_ref} · {bridge.labels[element_ref]}",
                                 risk="L3", scope="sensitive_actions", require_confirmation=True, console_action="click")
            check()

        def commit(deliver):
            with bridge.leases.lock, bridge.commit_guard():
                bridge.require_enabled(lease.origin, high_risk=True)
                self.desktop.require_running()
                if bridge.leases.current() != lease:
                    raise TabError("tab_lease_revoked")
                return deliver()

        return self.desktop.click_fixture_tab(
            lease.window_lease, bridge.snapshot_title if bridge.title is None else bridge.title,
            lambda rect: bridge.target(lease, snapshot_id, element_ref, rect), check, commit,
            browser=lease.browser,
        )

    def _check_full_task(self, task: str) -> None:
        self.desktop.require_running()
        self.desktop._full_task(task)
        if self.cancelled.is_set():
            raise ActionRejected("The operation was cancelled.", code="operation_cancelled")

    def shell_run(self, task: str, engine: str, command: str, cwd: str | None, timeout_s: int | None) -> dict:
        if not isinstance(command, str) or len(command) > 1024:
            raise ActionRejected("Shell approval requires the complete command to fit 1024 characters.",
                                 code="shell_input_invalid")
        macos = is_macos()
        if (macos and engine != "zsh") or (not macos and engine == "zsh"):
            raise ActionRejected("engine='zsh' is required on macOS and unavailable on Windows.",
                                 code="shell_input_invalid")
        self.desktop.require_scope("shell")
        if self.full_access is None or self.shell is None:
            raise ActionRejected("Shell requires the locally activated full-access instance.", code="full_access_required")
        self._check_full_task(task)
        folder = ((Path(cwd).expanduser() if macos else fixed_path(cwd)).resolve(strict=True) if cwd is not None else
                  next(iter(self.full_files.roots), Path.home()))
        if not folder.is_dir() or (macos and is_protected_directory(folder)) or any(
            folder.is_relative_to(path) for path in self.shell.protected
        ):
            raise ActionRejected("The Shell working directory is protected or unavailable.", code="shell_cwd_denied")

        def live():
            try:
                self._check_full_task(task)
                return True
            except (ActionRejected, DesktopAuthorizationError):
                return False

        # Localize trusted risk warnings, but retain the exact original command.
        warning = PromptText("非隔离 Shell 以 OCU 系统身份执行，可访问同用户数据及网络，可能继承管理员权限；data_roots 只约束文件工具。本命令只允许本次明确批准。")
        mac_warning = PromptText("macOS：进程组清理不是沙箱；不保证约束主动脱离进程组的进程，也不具有 Windows Job 的内存及进程数限额。")
        risk_details = (PromptText("{warning}\n{mac_warning}\n{command}", warning=warning, mac_warning=mac_warning, command=command)
                        if macos else PromptText("{warning}\n{command}", warning=warning, command=command))
        if self.desktop.scopes.enabled is True:
            image = Path("/bin/zsh") if macos else Path(os.environ["SystemRoot"]) / "System32" / (
                "cmd.exe" if engine == "cmd" else "WindowsPowerShell/v1.0/powershell.exe")
            self.desktop._authorize_scope("command", "非隔离 Shell（确认风险）", str(folder), risk_details, session=task,
                                          application=process_file_identity(str(image)), risk="L3")
        else:
            self.desktop.approve(PromptText("非隔离 Shell（确认风险）"), str(folder), risk_details, risk="L3", scope="shell",
                                 require_confirmation=True)
        self._check_full_task(task)
        return self.shell.run(task, engine, command, folder, timeout_s, live)

    def filesystem(self, task: str, operation: str, path: str, destination: str | None, text: str | None) -> dict:
        self.desktop.require_scope("filesystem")
        if operation == "delete":
            self.desktop.require_scope("destructive_delete")
        if self.full_access is None or self.full_files is None:
            raise ActionRejected("File access requires the locally activated full-access instance.",
                                 code="full_access_required")
        if not self.full_files.roots:
            raise ActionRejected("Configure data_roots locally before using file tools.", code="data_roots_not_configured")

        def confirm_delete(target, category):
            started = time.monotonic()
            self.desktop.approve("一次性批准永久删除", str(target), f"{category} · 此操作不可撤销", risk="L3",
                                 scope="destructive_delete")
            return time.monotonic() - started < 25

        if self.desktop.scopes.enabled is True and operation != "delete":
            self._check_full_task(task)
            targets = [self.full_files._path(path)]
            if destination:
                targets.append(self.full_files._path(destination, change_tree=True))
            boundary = " → ".join(str(next(root for root in self.full_files.roots if item.is_relative_to(root)))
                                  for item in targets)
            reading = operation in {"list", "read"}
            self.desktop._authorize_scope("file_read" if reading else "file_write", operation, path,
                                          destination or operation, session=task, boundary=boundary,
                                          risk="L1" if reading else "L2")
        principal = self.desktop.transport
        return self.full_files.run(operation, path, destination, text, lambda: self._check_full_task(task), confirm_delete,
                                   commit_guard=lambda: self.remote_epoch_commit_guard(principal))

    def browser_url(self, lease: str, url: str) -> dict[str, Any]:
        from .browser import browser_origin
        browser = self.scoped_browser(lease, observe=False)
        browser.validate_navigation(url)
        target_context = (self._browser_context(browser)[0], browser_origin(url), 0)
        self.desktop.authorize_mcp_action(
            self._active_browser_session(lease), "browser_navigation", "打开网页",
            self._browser_boundary(target_context), url, boundary=self._browser_boundary(target_context),
            scoped_to=(self._browser_boundary(target_context),),
            always_confirm=not isinstance(self.desktop.transport, (ClientScope, str)),
            approval=lambda *args, **kwargs: self.desktop.approve(*args, **kwargs, scope="browser", require_confirmation=True),
        )
        self.desktop.require_running()
        result = self.scoped_browser(lease, observe=False).navigate(url)
        try:
            final_browser = self.scoped_browser(lease)  # authorize actual origin after redirects
            self._ensure_result_origin(final_browser, result)
        except (ActionRejected, DesktopAuthorizationError, BrowserError) as exc:
            raise BrowserError("Navigation was dispatched; redirected origin could not be authorized. Inspect before retrying.",
                               code="browser_origin_changed", outcome_unknown=True) from exc
        return result

    def _browser_navigation_snapshot(self, lease: str) -> dict:
        snapshot = self.browser_snapshot(lease, False, None)
        self.desktop.require_running()
        self.scoped_browser(lease)
        if not snapshot.get("snapshot_id"):
            raise BrowserError("The page snapshot could not bind element references.", code="browser_snapshot_failed")
        return snapshot

    def browser_navigate(self, lease: str, url: str, return_delta: bool, include_snapshot: bool) -> dict:
        navigation = self.browser_action(lease, self.browser_url, (url,), return_delta)
        if not include_snapshot or navigation.get("outcome") == "unknown":
            return navigation
        try:
            return {**navigation, "snapshot": self._browser_navigation_snapshot(lease)}
        except BrowserError as error:
            return {
                **navigation,
                "snapshot_error": {"code": error.code or "browser_snapshot_failed", "message": str(error)[:240]},
            }

    def browser_action(self, lease: str, action, args: tuple, return_delta: bool) -> dict:
        browser = self.scoped_browser(lease)
        mark = browser.watchdog_mark()
        before_context = self._browser_context(browser)
        before = browser.delta_state() if return_delta else None
        self._browser_recheck(browser, before_context)
        try:
            result = action(lease, *args)
        except BrowserError as error:
            if error.outcome_unknown:
                raise
            try:
                events = browser.watchdog_result(mark, action_started=True)
            except BrowserError as watchdog_error:
                if watchdog_error.outcome_unknown:
                    raise
                raise error from watchdog_error
            if any(event["event"] == "download" for event in events):
                raise BrowserError("A page-triggered download was blocked. Inspect the page before continuing.",
                                   code="browser_page_download_blocked", outcome_unknown=True) from error
            if events:
                raise BrowserError("A page dialog was dismissed. Inspect the page before continuing.",
                                   code="browser_dialog_dismissed", outcome_unknown=True) from error
            raise
        # A read/response after navigation or a page-triggered redirect must be authorized for the actual origin.
        try:
            self._ensure_result_origin(self.scoped_browser(lease), result)
        except (ActionRejected, DesktopAuthorizationError, BrowserError) as exc:
            raise BrowserError("The action was dispatched; current origin is not authorized. Inspect before retrying.",
                               code="browser_origin_changed", outcome_unknown=True) from exc
        if return_delta:
            time.sleep(0.15)
            try:
                next_browser = self.scoped_browser(lease)
                next_context = self._browser_context(next_browser)
                after = next_browser.delta_state()
                self._browser_recheck(next_browser, next_context)
            except (ActionRejected, DesktopAuthorizationError, BrowserError):
                after = {}
            result = {**result, "delta": action_delta(before, after)}
        try:
            events = browser.watchdog_result(mark, action_started=True)
        except BrowserError as error:
            raise BrowserError(str(error), code=error.code or "browser_watchdog_unavailable",
                               outcome_unknown=True) from error
        return {**result, "watchdog": events, "outcome": "unknown"} if events else result

    def browser_snapshot(
        self, lease: str, include_console_errors: bool, network_idle_timeout_ms: int | None,
        selector: tuple[str, str] | None = None,
    ) -> dict:
        def check():
            self.desktop.require_running()
            return self.scoped_browser(lease, observe=False)

        browser = self.scoped_browser(lease)
        expected = self._browser_context(browser)
        mark = browser.watchdog_mark()
        try:
            result = browser.snapshot(include_console_errors, network_idle_timeout_ms, check=check, selector=selector)
            self._browser_recheck(browser, expected)
            if not isinstance(browser, EgoReadOnlyBrowser):
                self._ensure_result_origin(browser, result)
            return result
        finally:
            browser.watchdog_result(mark)

    def browser_screenshot(self, lease: str) -> bytes:
        browser = self.scoped_browser(lease)
        expected = self._browser_context(browser)
        result = browser.screenshot()
        self._browser_recheck(browser, expected)
        return result

    def browser_run(self, url: str, desktop_session: str, selector: tuple[str, str] | None) -> dict:
        self.desktop.require_scope("browser")
        if self.browser is None:
            raise ActionRejected("Configure browser_allowed_hosts locally to enable the isolated browser.")
        route = self.browser_routes.get(url)
        if route == "real_tab":
            self.browser.validate_navigation(url)
            raise BrowserError("The local route recommends an explicit Chrome tab handoff.",
                               code="browser_real_tab_route")
        if route:
            self.browser.validate_navigation(url)
        started = self.start_browser(desktop_session, "persistent_isolated", profile_name=route) if route else (
            self.start_browser(desktop_session))
        lease = started["lease"]
        try:
            navigation = self.browser_action(lease, self.browser_url, (url,), False)
            if navigation.get("outcome") == "unknown":
                return navigation
            return {"navigation": navigation, "snapshot": self.browser_snapshot(lease, False, None, selector)}
        finally:
            self._release_browser()

    def browser_download(self, lease: str, url: str) -> dict[str, Any]:
        browser = self.scoped_browser(lease)
        browser.validate_download(url)
        from .browser import browser_origin
        target = self._browser_boundary((self._browser_context(browser)[0], browser_origin(url)))
        session = self.desktop.authorize_mcp_action(
            self.browser_session, "browser_download", "下载 HTTPS 文件",
            target, url, boundary=target, always_confirm=True,
            approval=lambda action, target, details, **kwargs: self.desktop.approve(
                action, target, details, risk="L3", scope="browser", require_confirmation=True),
        )
        def check():
            self.desktop.require_running()
            self.scoped_browser(lease, observe=False)

        check()
        return {**self.scoped_browser(lease, observe=False).download(url, check=check), "desktop_session": session}

    def close_browser(self, lease: str) -> dict[str, Any]:
        self.scoped_browser(lease, allow_expired_task=True, allow_closed=True, observe=False)
        try:
            self.scoped_browser(lease, allow_closed=True, observe=False)
        except DesktopAuthorizationError:
            # Only the original transport can request cleanup. Its next task must
            # not implicitly authorize closing a browser from a revoked task.
            self.desktop.approve(
                "关闭已失效任务的隔离浏览器", PromptText("独立 Chromium"), PromptText("结束会话并停止浏览器"), scope="browser", console_action="window", console_eligible=False,
            )
            self.scoped_browser(lease, allow_expired_task=True, allow_closed=True, observe=False)
        else:
            self.desktop.authorize_mcp_action(
                self.browser_session, "browser_close", "关闭隔离浏览器", PromptText("独立 Chromium"), PromptText("结束会话并停止浏览器"),
            )
            self.scoped_browser(lease, allow_closed=True, observe=False)
        self.desktop.require_running()
        return self._release_browser()

    def _release_browser(self) -> dict[str, Any]:
        if hasattr(self, "_legacy_origin_grants"):
            self._legacy_origin_grants = {grant for grant in self._legacy_origin_grants if grant[1] != self.browser_grant}
        self.browser_grant = self.browser_session = self.browser_transport = None
        browser = self.browser
        try:
            return browser.close()
        finally:
            if isinstance(browser, EgoReadOnlyBrowser):
                self.browser = self._builtin_browser

    def browser_write(self, lease: str, method: str, action: str, details: str, *args):
        browser = self.scoped_browser(lease)
        expected = self._browser_context(browser)
        target = self._browser_boundary(expected)
        if len(expected) > 3 and set(expected[3]) - {expected[1]}:
            raise BrowserError("Browser input requires a single-origin document; use human takeover.", code="browser_target_unbound")
        if method == "scroll":
            if not args or not args[0]:
                raise BrowserError("Scroll distance must be nonzero.")
            if len(expected) > 3 and set(expected[3]) - {expected[1]}:
                raise BrowserError("Unbound scrolling cannot target a document with cross-origin frames.", code="browser_target_unbound")
        binding = None
        high_risk_delete = False
        sensitive_web_action = False
        if method == "click_role":
            binding = browser.bind_role(*args)
            high_risk_delete = is_high_risk_delete_action(args[0], args[1])
            sensitive_web_action = requires_confirmation(args[1])
        elif method == "type_label":
            binding = browser.bind_label(args[0])
        elif method in {"click_ref", "type_ref"}:
            snapshot_id, element_ref = args[0], args[1]
            binding = browser.bind_ref(snapshot_id, element_ref, "click" if method == "click_ref" else "type")
            name = browser.ref_name(snapshot_id, element_ref)
            high_risk_delete = is_high_risk_delete_action(name, name)
            sensitive_web_action = requires_confirmation(name)
        try:
            capability = {
                "scroll": "browser_scroll",
                "click_role": "browser_click",
                "type_label": "browser_type",
                "click_ref": "browser_click",
                "type_ref": "browser_type",
            }.get(method)
            if high_risk_delete:
                self.desktop.approve("确认删除用户数据", target, f"{action} · {details}", risk="L3",
                                     scope="destructive_delete", console_action="click" if method in {"click_ref", "click_role"} else "input")
            elif sensitive_web_action:
                self.desktop.approve("确认敏感网页操作", target, f"{action} · {details}", risk="L3",
                                     scope="sensitive_actions", console_action="click" if method in {"click_ref", "click_role"} else "input")
            elif capability is not None:
                self.desktop.authorize_mcp_action(
                    self._active_browser_session(lease), capability, action, target, details, boundary=target,
                    scoped_to=(target,),
                    always_confirm=not isinstance(self.desktop.transport, (ClientScope, str)),
                    approval=lambda *args, **kwargs: self.desktop.approve(*args, **kwargs, scope="browser", require_confirmation=True),
                )
            else:
                raise ActionRejected("The isolated browser action is unsupported.")
            self._browser_recheck(browser, expected)
            self.scoped_browser(lease, observe=False)
            self.desktop.require_running()
            if binding is not None:
                return getattr(browser, method)(*args, binding=binding)
            if method == "scroll":
                return browser.scroll(*args, expected_origin=expected[1], expected_epoch=expected[2])
            return getattr(browser, method)(*args)
        finally:
            if binding is not None:
                try:
                    browser.release_target(binding)
                except BrowserError as error:
                    logger.warning("Failed to release an isolated browser target (%s)", error.code or "browser_failed")


    def _browser_batch_gate(self, browser: IsolatedBrowser, snapshot_id: str, element_ref: str) -> None:
        name = browser.ref_name(snapshot_id, element_ref)
        if is_high_risk_delete_action(name, name) or is_sensitive_web_action(name):
            raise BrowserError("A high-risk or sensitive web action stopped this batch.",
                               code="browser_batch_blocked")

    def _browser_wait(self, lease: str, step: dict, snapshot_id: str | None) -> dict:
        browser = self.scoped_browser(lease)
        element_ref = step.get("element_ref")
        target = step.get("text")
        if element_ref:
            target = browser.ref_name(snapshot_id, element_ref)
        if not target:
            raise BrowserError("wait_for needs text or element_ref.", code="browser_batch_invalid")
        want_appear = step.get("state", "appear") == "appear"
        deadline = time.monotonic() + step.get("timeout_ms", 3000) / 1000

        expected = self._browser_context(browser)
        def check():
            self.desktop.require_running()
            return self.scoped_browser(lease, observe=False)

        while (remaining_ms := int((deadline - time.monotonic()) * 1000)) > 0:
            browser = check()
            if element_ref:
                matched = (target in browser.snapshot(check=check)["accessibility_tree"]) == want_appear
            else:
                matched = browser.text_matches(target, want_appear, min(100, remaining_ms), check=check)
            check()
            self._browser_recheck(browser, expected)
            if matched:
                return {"matched": True, "text": target}
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        raise BrowserError("The wait condition timed out.", code="browser_batch_timeout")

    def browser_batch(self, lease: str, snapshot_id: str | None, steps: list[dict]) -> dict:
        """Run deterministic isolated-browser steps with a fail-closed circuit breaker."""
        browser = self.scoped_browser(lease, observe=False)
        if not 1 <= len(steps) <= 8:
            raise BrowserError("A browser batch needs between one and eight steps.", code="browser_batch_invalid")
        if snapshot_id is None and any(step.get("element_ref") for step in steps):
            raise BrowserError("Supply snapshot_id with referenced batch steps.", code="browser_batch_invalid")
        completed: list[dict] = []
        failed_index: int | None = None
        reason: dict | None = None
        for index, step in enumerate(steps):
            action = step["action"]
            try:
                self.desktop.require_running()
                browser = self.scoped_browser(lease, observe=action != "navigate")
                if step.get("element_ref") and snapshot_id is None:
                    raise BrowserError("Read a fresh snapshot and use its references in a new call.",
                                       code="browser_ref_stale")
                if action == "navigate":
                    if not step.get("url"):
                        raise BrowserError("A navigate step needs url.", code="browser_batch_invalid")
                    result = self.browser_action(lease, self.browser_url, (step["url"],), False)
                    snapshot_id = None
                elif action == "wait_for":
                    result = self._browser_wait(lease, step, snapshot_id)
                elif action == "click":
                    if not step.get("element_ref"):
                        raise BrowserError("A click step needs element_ref.", code="browser_batch_invalid")
                    self._browser_batch_gate(browser, snapshot_id, step["element_ref"])
                    result = self.browser_action(
                        lease, self.browser_write,
                        ("click_ref", "点击网页控件", f"ref {step['element_ref']}", snapshot_id, step["element_ref"]),
                        False,
                    )
                elif action == "type":
                    if not step.get("element_ref") or "text" not in step:
                        raise BrowserError("A type step needs element_ref and text.", code="browser_batch_invalid")
                    self._browser_batch_gate(browser, snapshot_id, step["element_ref"])
                    result = self.browser_action(
                        lease, self.browser_write,
                        ("type_ref", "填写网页输入框", f"ref {step['element_ref']}",
                         snapshot_id, step["element_ref"], step["text"]), False,
                    )
                elif action == "scroll":
                    if not step.get("delta_y"):
                        raise BrowserError("A scroll step needs a nonzero delta_y.", code="browser_batch_invalid")
                    result = self.browser_action(
                        lease, self.browser_write,
                        ("scroll", "滚动网页", str(step["delta_y"]), step["delta_y"]), False,
                    )
                elif action == "snapshot":
                    result = self.browser_snapshot(lease, False, None)
                else:
                    raise BrowserError("Unsupported batch action.", code="browser_batch_invalid")
                if result.get("outcome") == "unknown":
                    return {"completed_steps": completed, "failed_index": index, "snapshot": {},
                            "reason": {"code": "action_outcome_unknown",
                                       "message": "Inspect the page before continuing."},
                            "outcome": "unknown", "watchdog": result.get("watchdog", [])}
                completed.append({"action": action, **result})
            except (BrowserError, ActionRejected, DesktopAuthorizationError) as error:
                failed_index = index
                reason = {"code": getattr(error, "code", None) or "browser_batch_failed",
                          "message": str(error)[:240]}
                if reason["code"] == "scope_not_granted":
                    reason.update(outcome="not_executed", retryable=False, next="local_restart")
                if getattr(error, "outcome_unknown", False):
                    return {"completed_steps": completed, "failed_index": index, "reason": reason,
                            "snapshot": {}, "outcome": "unknown"}
                break
        try:
            fresh = self.browser_snapshot(lease, False, None)
        except (BrowserError, ActionRejected, DesktopAuthorizationError):
            fresh = {}
        return {"completed_steps": completed, "failed_index": failed_index,
                "reason": reason, "snapshot": fresh}

    def browser_handoff(self, lease: str, resume: bool = False, reason: str = "human_takeover") -> dict[str, Any]:
        browser = self.scoped_browser(lease, observe=not resume)
        if not resume:
            request = browser.begin_handoff(reason)
            return {**request, "paused": True}
        result = browser.finish_handoff()
        try:
            fresh = self.browser_snapshot(lease, False, None)
        except (BrowserError, ActionRejected) as error:
            fresh = {"error": getattr(error, "code", None) or "browser_snapshot_failed", "message": str(error)[:240]}
        return {**result, "paused": False, "snapshot": fresh}

    @staticmethod
    def _format_browser_dom_dsl(snap: dict[str, Any], *, max_text_chars: int = 3000) -> tuple[str, int, str]:
        role_map = {
            "button": "btn",
            "textbox": "inp",
            "searchbox": "inp",
            "combobox": "cmb",
            "spinbutton": "inp",
            "link": "lnk",
            "checkbox": "chk",
            "switch": "chk",
            "radio": "rad",
            "tab": "tab",
            "menuitem": "mnu",
            "option": "opt",
        }

        def clean_field(val: Any, limit: int = 80) -> str:
            txt = str(val or "").replace("\r", " ").replace("\n", " ").replace("|", "/").strip()
            return (txt[: limit - 1] + "…") if len(txt) > limit else txt

        title = clean_field(snap.get("title") or "")
        url = clean_field(snap.get("url") or "", 160)
        lines = [f"PAGE:{title}|{url}"]
        interactive_count = 0
        for idx, el in enumerate(snap.get("elements") or (), 1):
            role = str(el.get("role") or "")
            short_t = role_map.get(role, "el")
            if short_t != "el":
                interactive_count += 1
            name = clean_field(el.get("name") or "")
            if el.get("password"):
                lines.append(f"b{idx}|{short_t}|{name}|[REDACTED]")
            else:
                lines.append(f"b{idx}|{short_t}|{name}")

        raw_text = str(snap.get("accessibility_tree") or snap.get("text") or "").strip()
        summary = "\n".join(line.strip() for line in raw_text.splitlines() if line.strip())
        if len(summary) > max_text_chars:
            summary = summary[: max(0, max_text_chars - 1)] + "…"
        if summary:
            lines.append("---")
            lines.append(summary)
        return "\n".join(lines), interactive_count, summary

    def browser_session_batch(
        self,
        desktop_session: str | None,
        steps: list[dict[str, Any]],
        *,
        need_vision: bool = False,
        max_text_chars: int = 3000,
        max_steps: int = 10,
        record_trace: bool = True,
        mode: str = "isolated",
        cdp_url: str = "http://127.0.0.1:9222",
        tab_hint: str | None = None,
    ) -> dict[str, Any]:
        """Run browser steps in isolated sandbox or cdp_attach mode with compact DOM DSL."""
        started_clock = time.perf_counter()
        self.desktop.require_running()
        self.desktop.require_scope("browser")
        if mode not in {"isolated", "cdp_attach"}:
            raise BrowserError("mode must be 'isolated' or 'cdp_attach'.", code="browser_batch_invalid")
        if not 1 <= len(steps) <= max_steps:
            raise BrowserError(f"browser_batch accepts between 1 and {max_steps} steps.", code="browser_batch_invalid")

        if mode == "cdp_attach":
            if not cdp_attach_allowed():
                raise BrowserError(
                    "CDP attach is disabled by policy. Set browser_policy.allow_cdp_attach=true or GEMINI_MCP_ALLOW_CDP_ATTACH=1.",
                    code="CDP_ATTACH_DISABLED",
                )
            if not self.browser_hosts:
                raise BrowserError(
                    "Configure browser_allowed_hosts locally to enable CDP attach.",
                    code="CDP_ALLOWED_HOSTS_REQUIRED",
                )
            safe_cdp_url = validate_cdp_url(cdp_url)
            if (
                self._cdp_browser is not None
                and self._cdp_browser.running
                and self._cdp_transport == self.desktop.transport
                and self._cdp_url == safe_cdp_url
                and (tab_hint is None or tab_hint == self._cdp_tab_hint)
                and (desktop_session == self._cdp_session or (desktop_session is None and isinstance(self.desktop.transport, (ClientScope, str))))
            ):
                lease = self._cdp_grant
                session_id = self._cdp_session
                self.desktop.authorizations.valid_session(session_id, self.desktop.transport)
            else:
                if self._cdp_browser is not None:
                    if (not isinstance(self.desktop.transport, (ClientScope, str)) and desktop_session != self._cdp_session):
                        raise ActionRejected("An active attached browser requires its original task token.")
                    self._release_cdp_browser()
                session_id = self.desktop.authorize_mcp_action(
                    desktop_session,
                    "browser_start",
                    "连接本地浏览器 CDP",
                    safe_cdp_url,
                    f"mode=cdp_attach · tab_hint={tab_hint or 'active'}",
                )
                cdp_client = CdpAttachedBrowser(allowed_hosts=self.browser_hosts)
                cdp_client.connect(safe_cdp_url, tab_hint=tab_hint)
                self._cdp_browser = cdp_client
                self._cdp_grant = lease = secrets.token_urlsafe(24)
                self._cdp_session = session_id
                self._cdp_transport = self.desktop.transport
                self._cdp_url = safe_cdp_url
                self._cdp_tab_hint = tab_hint
            self.state.audit("browser_batch", "L2", "success", 0, detail=f"mode=cdp_attach:{safe_cdp_url}")
        else:
            if isinstance(self.browser, EgoReadOnlyBrowser) and not self.browser.running:
                self._release_browser()
            if enabled_generation(self.state.folder) is not None or isinstance(self.browser, EgoReadOnlyBrowser):
                raise BrowserError("EgoLite limited read-only routes do not support browser-session batch actions.", code="ego_unsupported")
            if not self.browser:
                raise ActionRejected("Configure browser_allowed_hosts locally to enable the isolated browser.")
            running = self.browser.check_running() if isinstance(self.browser, HostedBrowser) else self.browser.running
            if (
                self.browser_grant
                and running
                and self.browser_transport == self.desktop.transport
                and (desktop_session == self.browser_session or (desktop_session is None and isinstance(self.desktop.transport, (ClientScope, str))))
            ):
                lease = self.browser_grant
                session_id = self.browser_session
                self.desktop.authorizations.valid_session(session_id, self.desktop.transport)
            else:
                started = self.start_browser(desktop_session=desktop_session)
                lease = started["lease"]
                session_id = started["desktop_session"]

        completed: list[dict[str, Any]] = []
        stopped_at_index: int | None = None
        stop_reason: dict[str, Any] | None = None
        latest_snap: dict[str, Any] | None = None
        closed = False

        def ensure_snapshot() -> dict[str, Any]:
            nonlocal latest_snap
            if latest_snap is None or not latest_snap.get("snapshot_id"):
                latest_snap = self.browser_snapshot(lease, False, None)
            return latest_snap

        def resolve_element(snap: dict[str, Any], selector: str | None, text: str | None) -> dict[str, Any]:
            elements = snap.get("elements") or []
            if selector:
                for el in elements:
                    if el.get("element_ref") == selector or el.get("selector") == selector:
                        return el
            needle = (text or selector or "").strip().casefold()
            if not needle:
                raise BrowserError("Supply selector or text to locate the target element.", code="browser_batch_invalid")
            exact = [el for el in elements if str(el.get("name") or "").strip().casefold() == needle]
            if exact:
                return exact[0]
            partial = [el for el in elements if needle in str(el.get("name") or "").casefold()]
            if partial:
                return partial[0]
            raise BrowserError(f"No browser element matched {text or selector!r}.", code="browser_target_missing")

        def guard_password(el: dict[str, Any] | None, selector: str | None) -> None:
            if (el and el.get("password")) or (selector and "password" in selector.casefold()):
                raise BrowserError(
                    "Password input fields are protected and cannot be exposed or auto-filled.",
                    code="browser_password_protected",
                )

        for index, step in enumerate(steps):
            action = step.get("action")
            try:
                self.desktop.require_running()
                browser = self.scoped_browser(lease)
                if action == "goto":
                    url = step.get("url")
                    if not url:
                        raise BrowserError("goto requires url.", code="browser_batch_invalid")
                    res = self.browser_action(lease, self.browser_url, (url,), False)
                    latest_snap = None
                    completed.append({"action": "goto", "url": res.get("url", url), "title": res.get("title", "")})
                elif action == "click":
                    sel, txt = step.get("selector"), step.get("text")
                    if not sel and not txt:
                        raise BrowserError("click requires selector or text.", code="browser_batch_invalid")
                    snap = ensure_snapshot()
                    el = resolve_element(snap, sel, txt)
                    guard_password(el, sel)
                    ref = el["element_ref"]
                    res = self.browser_action(
                        lease, self.browser_write,
                        ("click_ref", "点击网页控件", f"ref {ref}", snap["snapshot_id"], ref),
                        False,
                    )
                    latest_snap = None
                    completed.append({"action": "click", "target": el.get("name") or ref, "url": res.get("url", "")})
                elif action == "fill":
                    sel, txt, value = step.get("selector"), step.get("text"), step.get("value")
                    if value is None or (not sel and not txt):
                        raise BrowserError("fill requires value and selector or text.", code="browser_batch_invalid")
                    snap = ensure_snapshot()
                    el = resolve_element(snap, sel, txt)
                    guard_password(el, sel)
                    ref = el["element_ref"]
                    res = self.browser_action(
                        lease, self.browser_write,
                        ("type_ref", "填写网页输入框", f"ref {ref}", snap["snapshot_id"], ref, str(value)),
                        False,
                    )
                    latest_snap = None
                    completed.append({"action": "fill", "target": el.get("name") or ref, "verified": res.get("verified", True)})
                elif action == "press":
                    key = step.get("key")
                    if not key:
                        raise BrowserError("press requires key.", code="browser_batch_invalid")
                    expected_context = self._browser_context(browser)
                    if len(expected_context) > 3 and set(expected_context[3]) - {expected_context[1]}:
                        raise BrowserError("Unbound key presses require a single-origin document.", code="browser_target_unbound")
                    self.desktop.approve("Browser key press", self._browser_boundary(expected_context), str(key), risk="L3",
                                         scope="browser", require_confirmation=True, console_action="input")
                    self._browser_recheck(browser, expected_context)
                    self.scoped_browser(lease, observe=False)
                    browser.press_key(key)
                    try:
                        self.scoped_browser(lease)
                    except (ActionRejected, DesktopAuthorizationError, BrowserError) as exc:
                        raise BrowserError("The key press was dispatched; current origin is no longer authorized.",
                                           code="browser_origin_changed", outcome_unknown=True) from exc
                    latest_snap = None
                    completed.append({"action": "press", "key": key})
                elif action == "wait":
                    sel, txt = step.get("selector"), step.get("text")
                    expected = step.get("expected", "appear")
                    timeout_s = max(0.1, min(10.0, float(step.get("timeout_s") or 5.0)))
                    if not sel and not txt:
                        raise BrowserError("wait requires selector or text.", code="browser_batch_invalid")
                    deadline = time.monotonic() + timeout_s
                    matched = False
                    while True:
                        self.desktop.require_running()
                        snap = self.browser_snapshot(lease, False, None)
                        latest_snap = snap
                        hay_tree = str(snap.get("accessibility_tree") or "").casefold()
                        needle = (txt or sel or "").strip().casefold()
                        found = (needle in hay_tree) or any(
                            needle in str(el.get("name") or "").casefold() or el.get("element_ref") == sel or el.get("selector") == sel
                            for el in (snap.get("elements") or ())
                        )
                        if (expected == "appear" and found) or (expected == "disappear" and not found):
                            matched = True
                            break
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            break
                        time.sleep(min(0.1, rem))
                    if not matched:
                        raise BrowserError(f"Timed out waiting for {txt or sel!r} to {expected}.", code="browser_batch_timeout")
                    completed.append({"action": "wait", "target": txt or sel, "expected": expected})
                elif action == "scroll":
                    delta_y = int(step.get("delta_y") or 500)
                    if delta_y == 0:
                        delta_y = 500
                    self.browser_action(lease, self.browser_write, ("scroll", "滚动网页", str(delta_y), delta_y), False)
                    latest_snap = None
                    completed.append({"action": "scroll", "delta_y": delta_y})
                elif action == "extract":
                    latest_snap = self.browser_snapshot(lease, False, None)
                    completed.append({"action": "extract", "url": latest_snap.get("url", "")})
                elif action == "close":
                    if mode == "cdp_attach":
                        self._release_cdp_browser()
                    else:
                        self._release_browser()
                    closed = True
                    latest_snap = None
                    completed.append({"action": "close"})
                    break
                else:
                    raise BrowserError(f"Unsupported browser_batch action: {action!r}.", code="browser_batch_invalid")
                if record_trace and action != "close":
                    self.desktop.trace_buffer.record(
                        session_id,
                        target="browser",
                        step=step,
                        mode=mode,
                        cdp_url=cdp_url if mode == "cdp_attach" else None,
                        tab_hint=tab_hint if mode == "cdp_attach" else None,
                        is_password=False,
                    )
            except (BrowserError, ActionRejected, DesktopAuthorizationError) as error:
                if getattr(error, "code", None) == "browser_password_protected":
                    self.desktop.trace_buffer.record(
                        session_id, target="browser", step=step, is_password=True,
                    )
                stopped_at_index = index
                stop_reason = {
                    "code": getattr(error, "code", None) or "browser_batch_failed",
                    "message": str(error)[:240],
                }
                if getattr(error, "outcome_unknown", False):
                    stop_reason["outcome"] = "unknown"
                    latest_snap = None
                break

        dom_dsl = ""
        interactive_count = 0
        body_summary = ""
        vision_payload: dict[str, Any] = {"vision_fallback": False}

        if not closed and not (stop_reason or {}).get("outcome") == "unknown":
            try:
                if latest_snap is None:
                    latest_snap = self.browser_snapshot(lease, False, None)
                dom_dsl, interactive_count, body_summary = self._format_browser_dom_dsl(
                    latest_snap, max_text_chars=max(200, min(12000, int(max_text_chars))),
                )
                fallback_reason = None
                if need_vision:
                    fallback_reason = "explicit_need_vision"
                elif interactive_count <= 1 and len(body_summary.strip()) < 40:
                    fallback_reason = f"weak_dom_elements={interactive_count}"
                if fallback_reason is not None:
                    png = self.browser_screenshot(lease)
                    webp_bytes, (w, h) = encode_capture(png, "webp", 75, 960)
                    vision_payload = {
                        "vision_fallback": True,
                        "vision_fallback_reason": fallback_reason,
                        "image_format": "webp",
                        "width": w,
                        "height": h,
                        "image_base64": base64.b64encode(webp_bytes).decode("ascii"),
                    }
            except (BrowserError, ActionRejected, DesktopAuthorizationError, OSError, ValueError):
                pass
        elif closed:
            dom_dsl = "PAGE:closed|"

        hint = (
            self.desktop.trace_buffer.consume_playbook_hint(session_id)
            if record_trace and stopped_at_index is None
            else None
        )
        return {
            "ok": stopped_at_index is None,
            "mode": mode,
            "desktop_session": session_id,
            "closed": closed,
            "completed_steps": completed,
            "elapsed_ms": round((time.perf_counter() - started_clock) * 1000, 1),
            **({"stopped_at_index": stopped_at_index, "stop_reason": stop_reason} if stopped_at_index is not None else {}),
            "dom_dsl": dom_dsl,
            "interactive_elements": interactive_count,
            **({"playbook_hint": hint} if hint else {}),
            **vision_payload,
        }


def prepare_desktop_screenshot(
    data: bytes, metadata: dict, image_format: ScreenshotFormat | None, quality: int, max_edge: int | None,
) -> tuple[bytes, dict]:
    """Encode only the outbound raster and retain the capture coordinate space for OCR."""
    edge = DEFAULT_IMAGE_MAX_EDGE if max_edge is None and image_format != "png" else max_edge
    try:
        if image_format is None:
            encoded, (width, height), image_format = encode_capture_auto(data, quality, edge)
        else:
            encoded, (width, height) = encode_capture(data, image_format, quality, edge)
    except (OSError, ValueError) as error:
        raise WindowsObservationError("capture_failed", "The approved screenshot could not be encoded.") from error
    source_width = metadata.get("width", width)
    source_height = metadata.get("height", height)
    result = {**metadata, "width": width, "height": height, "capture_size": [source_width, source_height],
              "image_format": image_format}
    if scale := metadata.get("pixel_to_screen_scale"):
        result["pixel_to_screen_scale"] = [scale[0] * source_width / width, scale[1] * source_height / height]
    return encoded, result
