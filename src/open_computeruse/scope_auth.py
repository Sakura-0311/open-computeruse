"""Check one action against the user's Windows grants before dispatch."""

from contextlib import nullcontext
import hashlib
from pathlib import Path
import secrets
import re
import sys

from .application_policy import process_file_identity
from .approval import confirm_scope
from .batch_control import current_batch
from .desktop_auth import ClientScope
from .foreground_guard import current_step
from .input_devices import ActionRejected
from .scope_store import ACTIONS, Scope
from .approval_locale import local_locale, labels
from .scope_prompt import fixed, render, boundary_display, PromptText
from .target_identity import PinnedTarget
from .semantic_policy import trusted_window_context


MCP_CATEGORIES = {
    "workspace_read": "file_read", "workspace_create": "file_write", "workspace_move": "file_write",
    "powershell_diagnostics": "command", "app_launch": "launch", "browser_start": "launch",
    "browser_navigation": "navigate", "browser_click": "click", "browser_type": "input",
    "browser_scroll": "click", "browser_download": "file_write", "browser_close": "window",
}

WINDOW_CATEGORIES = {
    "chrome_home": "navigate", "chrome_url": "navigate", "scroll": "click", "navigation_keys": "input",
    "notepad_text": "input", "type_text": "input", "other_keys": "input", "click": "click",
    "drag": "drag", "background_invoke": "click", "background_edit": "input", "window_state": "window",
}


class ScopedActions:
    def start_request(self, name):
        self._request.operation = name
        self._request.receipts = []
        self._request.browser_observations = set()
        self._request.anonymous_scope_source = secrets.token_hex(16)

    def _check_receipts(self):
        for grant in getattr(self._request, "receipts", ()):
            if not self.scopes.valid(grant) or not self._console_receipt_current(grant):
                raise ActionRejected("The approval expired or was revoked.", code="approval_unavailable")

    def _console_receipt_current(self, grant):
        if grant.get("duration") != "console_pregrant":
            return True
        scope = grant["scope"]
        return (grant.get("console_source") == self._console_source(scope["boundary"])
                and scope["source"] == self._source())

    def _source(self):
        step = current_step.get()
        if step:
            return "Text bar " + step.planner_id
        if isinstance(self.transport, ClientScope):
            marker = hashlib.sha256((str(getattr(self.transport, "instance", "")) + ":" + self.transport.generation).encode()).hexdigest()[:24]
            return f"MCP {self.transport.label} {marker}"
        if self.session_key.startswith("oauth:"):
            return "OAuth " + hashlib.sha256(self.session_key.encode()).hexdigest()[:16]
        if self.transport == "stdio":
            # Scope persistence across separate process lifetimes is not an identity.
            marker = getattr(self, "_anonymous_source", None)
            if marker is None:
                marker = self._anonymous_source = secrets.token_hex(12)
            return "MCP stdio " + marker
        if isinstance(self.transport, str):
            return "MCP HTTP " + hashlib.sha256(self.transport.encode()).hexdigest()[:24]
        # No authenticated identity: bind reusable grant to this request/task
        # rather than every unnamed HTTP client.
        marker = getattr(self, "_anonymous_source", None)
        if marker is None:
            marker = self._anonymous_source = secrets.token_hex(12)
        nonce = getattr(self._request, "anonymous_scope_source", None)
        if nonce is None:
            nonce = self._request.anonymous_scope_source = secrets.token_hex(16)
        return "MCP HTTP unidentified " + nonce

    def _console_source(self, boundary=""):
        """Resolve the runtime principal, never a label supplied by a tool caller."""
        step = current_step.get()
        transport = getattr(self, "transport", None)
        full_access = getattr(self, "full_access", None)
        verify_client = getattr(self, "verify_client", None)
        if step is not None:
            from .text_step import Step
            if (not isinstance(step, Step) or step.desktop is not self or full_access is not None
                    or transport != step.owner or boundary == "background"
                    or not isinstance(step.target_identity, PinnedTarget)):
                return None
            try:
                window = self.observer.foreground_window(require_complete_identity=True)
                return "sidekick" if self._local_pinned_sidekick(window, False) else None
            except (OSError, ValueError, RuntimeError, TypeError, AttributeError):
                return None
        if transport == "stdio" and full_access is None:
            return "local_stdio"
        if not isinstance(transport, ClientScope) or verify_client is None:
            return None
        if full_access is None:
            if transport.instance is not None or transport.label not in {"spark-web", "gemini-windows"}:
                return None
        elif (transport.instance != full_access.instance or transport.label not in {
                "full-access-local_http", "full-access-public_tunnel",
                "full-access-oauth-local_http", "full-access-oauth-public_tunnel"}):
            return None
        try:
            if verify_client(transport) is False:
                return None
        except (OSError, ValueError, RuntimeError):
            return None
        return transport.label

    def _scope_session_key(self, session):
        # Durable grants intentionally remain credential-bound. Only the
        # in-memory approval-session cache belongs to a remote admission.
        if session and isinstance(self.transport, ClientScope) and self.transport.remote_epoch is not None:
            return ("remote-epoch", session, hashlib.sha256(self.transport.remote_epoch.encode("ascii")).hexdigest())
        return session

    def _authorize_scope(self, category, action, target, details, *, session=None, application=None,
                         risk="L2", boundary="", console_action=None, console_eligible=True):
        self.require_running()
        batch = current_batch.get()
        if risk == "L3":
            if batch is not None:
                raise ActionRejected("Run this high-risk action individually.", code="batch_high_risk")
            self.used_high_risk_approval = True

        def prompt(scope):
            while not self._approval_lock.acquire(timeout=.05):
                self.require_running()
            try:
                self.require_running()
                locale = local_locale()
                t = labels(locale)
                label = fixed(ACTIONS[scope.action], locale)
                reusable = self.scopes.may_reuse(scope)
                term = t["once"] if not reusable else fixed("仅限下方所选期限内的同类操作", locale)
                message = (f"{label} · {term} · {t['source']}: {scope.source} · "
                           f"{fixed('授权范围', locale)}: {boundary_display(scope.boundary, locale)}"
                           f" · SHA-256 {scope.sha256} · {render(target, locale)} · {render(details, locale)}")
                heading = f"{fixed(action, locale)} ({label})"
                if reusable and scope.typed_local_launch:
                    heading = t["launch_action"]
                    # Preserve the exact application, target, fingerprint and source
                    # of the approved scope, without any caller-defined markup.
                    message = (f"{t['launch_warning']} · {t['launch_instance']} · {scope.source}"
                               f" · SHA-256 {scope.sha256} · {target}")
                with batch.approval_window() if batch is not None else nullcontext():
                    return confirm_scope(heading, scope.path, message, scope.risk,
                                         self._approval_interrupted, reusable)
            finally:
                self._approval_lock.release()

        try:
            image, digest = application or process_file_identity(sys.executable)
            scope = Scope(str(Path(image)), digest, category, risk, self._source(), boundary)
            if current_step.get():
                session = scope.source
            session = self._scope_session_key(session)
            operation = getattr(self._request, "operation", category)
            group = self._console_source(boundary) if console_eligible else None
            kwargs = {}
            principal = self.transport
            if isinstance(principal, ClientScope) and principal.label.endswith("public_tunnel"):
                guard = getattr(self, "remote_epoch_commit_guard", None)
                if guard is None:
                    raise ActionRejected("Remote approval admission cannot be verified.", code="approval_unavailable")
                kwargs["commit_guard"] = lambda: guard(principal)
            if group is not None:
                kwargs["console_source"] = group
                if console_action is not None:
                    kwargs["console_action"] = console_action
            grant = self.scopes.resolve(scope, session, prompt, self.require_running, operation, **kwargs)
        except (OSError, ValueError) as exc:
            raise ActionRejected("Local approval denied, expired or unavailable.", code="approval_unavailable") from exc
        if hasattr(self._request, "receipts"):
            self._request.receipts.append(grant)
        self.require_running()
        return grant

    def _local_pinned_sidekick(self, window, background):
        step = current_step.get()
        # TextSteps is authenticated console loopback only. Its actual Step
        # context and owner nonce, not any caller-supplied transport label,
        # establish the local path. Never authorize remote/background scopes.
        target = getattr(step, "target_identity", None)
        return (step is not None and getattr(step, "desktop", None) is self and self.full_access is None
                and self.transport == getattr(step, "owner", None) and not background
                and isinstance(target, PinnedTarget)
                and target.matches(window, exact_title=False))

    def _trusted_sidekick_receipt(self, application, window, category, risk, background):
        if not self._local_pinned_sidekick(window, background) or not trusted_window_context(window):
            raise ActionRejected("Trusted local Sidekick requires a verified ordinary local context.", code="approval_unavailable")
        self.require_running()
        try:
            # The source, executable fingerprint, category and foreground
            # boundary remain in the audit and are checked before dispatch.
            image, digest = application
            scope = Scope(str(Path(image)), digest, category, risk, self._source(), "foreground")
            operation = getattr(self._request, "operation", category)
            grant = self.scopes.resolve_trusted_sidekick(scope, operation)
        except (OSError, ValueError) as exc:
            raise ActionRejected("Trusted local Sidekick approval was revoked or unavailable.", code="approval_unavailable") from exc
        if hasattr(self._request, "receipts"):
            self._request.receipts.append(grant)
        self.require_running()
        return grant

    def _observe_scope(self, application, session, window, background):
        step = current_step.get()
        if step and step.observation_grant:
            if not self.scopes.valid(step.observation_grant) or not self._console_receipt_current(step.observation_grant):
                raise ActionRejected("The observation approval was revoked.", code="approval_unavailable")
            return
        boundary = "background" if background else "foreground"
        for receipt in getattr(self._request, "receipts", ()):
            scope = receipt["scope"]
            if (scope["action"] == "observe" and scope["boundary"] == boundary
                    and (scope["path"], scope["sha256"]) == application):
                return
        grant = self._authorize_scope("observe", "观察应用窗口", window["process"], PromptText("读取界面和窗口截图"),
                                      session=session, application=application, risk="L1", boundary=boundary)
        if step:
            step.observation_grant = grant

    def _mcp_scope(self, desktop_session, capability, action, target, details, on_task_created,
                   application, boundary, always_confirm):
        category = MCP_CATEGORIES[capability]
        high = always_confirm or capability in {"browser_download", "powershell_diagnostics", "app_launch"}
        # Only the typed, fixed read-only diagnostics have a script-bound
        # observation scope. Never make a general command scope reusable.
        if (capability == "powershell_diagnostics" and not always_confirm
                and details in {"version", "utc_time"}
                and re.fullmatch(r"fixed-diagnostic:" + details + r":[a-f0-9]{64}", boundary)):
            category, high = "observe", False
        risk = "L3" if high else "L1" if category in {"file_read", "observe"} else "L2"
        if self.full_access is not None:
            task = self._full_task(desktop_session)
            if capability not in task.bundled_actions:
                raise ActionRejected("This capability is unavailable in full-access Phase 1.")
            session = task.token
        else:
            session = self.existing_mcp_task(desktop_session)
            if session:
                self.authorizations.valid_session(session, self.transport)
        if category in {"file_write", "file_read"} and not boundary:
            boundary = target
        if boundary == "typed-installed-launch:no-args":
            # This marker is internal to launch_app; require a verified real local
            # token tied to this instance, never a caller-supplied source label.
            if (capability != "app_launch" or not application or current_step.get() is not None
                    or self.full_access is None or self.verify_client is None
                    or not isinstance(self.transport, ClientScope)
                    or self.transport.label != "full-access-local_http"
                    or self.transport.instance != self.full_access.instance):
                boundary = ""
            else:
                self.verify_client(self.transport)
        if capability.startswith("browser_") and not boundary:
            boundary = "Browser " + target
        policy = self.authorizations.policy()
        token = session or secrets.token_urlsafe(24)
        self._authorize_scope(category, action, target, details, session=token, risk=risk,
                              application=application, boundary=boundary,
                              console_action="browser_download" if capability == "browser_download" else None)
        if session is not None:
            self.authorizations.valid_session(session, self.transport)
        else:
            if self.authorizations.policy() != policy:
                raise ActionRejected("Desktop policy changed during approval.")
            self.authorizations.issue_session(token, self.transport, policy)
            if on_task_created:
                on_task_created(token)
        return token
