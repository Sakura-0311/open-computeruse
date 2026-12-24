"""Startup-only activation for a private, explicitly confirmed control instance."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
import logging
import os
from pathlib import Path, PureWindowsPath
import secrets
import stat
import tomllib
from urllib.parse import urlsplit

from .approval_settings import ApprovalSettings
from .desktop_auth import ClientScope


MODE = "policy_full_access"
CLIENT = "full-access"
TASK_MINUTES = 15
_BROWSER_SETTINGS = {
    "browser_allowed_hosts": list, "browser_headless": bool, "browser_channel": str,
    "browser_upstream_proxy": str, "allow_browser_visibility_override": bool,
    "tool_profile": str, "real_tab_allowed_origins": list,
    "allowed_origins": list, "trace_mcp_transport": bool, "disable_update_check": bool,
}
SHELL_LIMITS = {
    "shell_job_memory_mib": (1024, 256, 8192),
    "shell_process_limit": (16, 1, 64),
    "shell_default_timeout_s": (30, 1, 180),
    "shell_max_timeout_s": (180, 1, 180),
}
_SETTING_TYPES = {
    **_BROWSER_SETTINGS, **dict.fromkeys(SHELL_LIMITS, int), "data_roots": list,
    "approval_mode": str, "approval_scopes": dict,
}
_LOG_SCOPE = ContextVar("full_access_log_scope", default=None)
_SDK_LOGGERS = (
    "mcp.server.mcpserver.server", "mcp.server.lowlevel.server", "mcp.server.runner",
    "mcp.server.streamable_http", "mcp.server.streamable_http_manager",
)


@dataclass(frozen=True)
class FullAccess:
    instance: str
    _credential: str = field(repr=False)
    console_hwnd: int | None = None
    settings_path: Path | None = None

    @classmethod
    def issue(cls, *, console_hwnd: int | None = None, settings_path: Path | None = None):
        instance = secrets.token_hex(16)
        return cls(instance, f"gcu-full.{instance}.{secrets.token_urlsafe(32)}", console_hwnd, settings_path)

    def local_credential(self) -> str:
        return self._credential

    def principal(self) -> ClientScope:
        return ClientScope(CLIENT, sha256(self._credential.encode("ascii")).hexdigest(), self.instance)

    def public_principal(self, remote_epoch: str | None = None) -> ClientScope:
        # Preserve the legacy activation credential while binding any remote use to the public gate.
        digest = sha256((self.instance + "\0public_tunnel\0" + self._credential).encode("ascii")).hexdigest()
        return ClientScope("full-access-legacy-public_tunnel", digest, self.instance, remote_epoch)

    def authenticate(self, presented: bytes) -> ClientScope | None:
        if secrets.compare_digest(presented, b"Bearer " + self._credential.encode("ascii")):
            return self.principal()
        return None

    @contextmanager
    def scope_logs(self):
        token = _LOG_SCOPE.set(self)
        try:
            yield
        finally:
            _LOG_SCOPE.reset(token)

    @contextmanager
    def redact_sdk_logs(self):
        loggers = [logging.getLogger(name) for name in _SDK_LOGGERS]

        def filter_record(record):
            if _LOG_SCOPE.get() is not self:
                return True
            # SDK error arguments and exception text can include client input.
            safe = logging.makeLogRecord(record.__dict__.copy())
            safe.msg = "Full-access MCP diagnostic (details withheld)"
            safe.args = ()
            safe.exc_info = safe.exc_text = safe.stack_info = None
            return safe

        for logger in loggers:
            logger.addFilter(filter_record)
        try:
            yield
        finally:
            for logger in loggers:
                logger.removeFilter(filter_record)


def apply_tab_settings(settings, path):
    """The desktop tab editor may only configure the tab bridge."""
    if not path.is_file():
        return
    from .tab_bridge import validate_origins
    from .tool_profiles import REAL_TAB_PROFILE
    tab = tomllib.loads(path.read_text(encoding="utf-8"))
    if set(tab) - {"tool_profile", "real_tab_allowed_origins"}:
        raise ValueError("Unexpected setting in tabs.toml")
    if tab.get("tool_profile") == REAL_TAB_PROFILE:
        validate_origins(tab.get("real_tab_allowed_origins"))
        settings.update(tab)


def load_settings(path: Path | None, legacy_state: Path) -> dict:
    settings = {}
    if path is not None:
        path = path.resolve(strict=True)
        if path.is_relative_to(legacy_state.absolute()) or not path.is_file():
            raise ValueError("Full-access settings must be separate from the ordinary instance state.")
        if path.stat().st_size > 16384:
            raise ValueError("Full-access settings exceed the size limit.")
        settings = tomllib.loads(path.read_text(encoding="utf-8"))
    for name, value in settings.items():
        if type(value) is not _SETTING_TYPES.get(name):
            raise ValueError("Full-access settings contain an unknown or invalid field.")
        if isinstance(value, list) and not all(isinstance(item, str) and item for item in value):
            raise ValueError("Full-access lists require nonempty strings.")
    ApprovalSettings.from_config(settings)
    for origin in settings.get("allowed_origins", []):
        parsed = urlsplit(origin)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.path or parsed.query or parsed.fragment or "*" in origin):
            raise ValueError("Full-access connector origins must be exact HTTPS origins.")
    roots = settings.setdefault("data_roots", [])
    for value in roots:
        root = PureWindowsPath(value)
        if not root.is_absolute() or len(root.drive) != 2 or ".." in root.parts or ":" in str(root)[2:]:
            raise ValueError("File data roots must be absolute local drive paths.")
    for name, (default, minimum, maximum) in SHELL_LIMITS.items():
        if not minimum <= settings.setdefault(name, default) <= maximum:
            raise ValueError(f"{name} is outside its allowed range.")
    if settings["shell_default_timeout_s"] > settings["shell_max_timeout_s"]:
        raise ValueError("The default Shell timeout must not exceed the configured maximum.")
    from .tool_profiles import REAL_TAB_PROFILE
    profile = settings.setdefault("tool_profile", "gemini_v1_full")
    if profile not in ("gemini_v1_full", REAL_TAB_PROFILE):
        raise ValueError("Unsupported full-access tool profile.")
    if profile == REAL_TAB_PROFILE or "real_tab_allowed_origins" in settings:
        from .tab_bridge import validate_origins
        validate_origins(settings.get("real_tab_allowed_origins"))
    return settings


from .platform_compat import get_app_state_dir


def protected_paths(activation: FullAccess, instance_folder: Path) -> tuple[Path, ...]:
    project = Path(__file__).absolute().parents[2]
    from .state_migration import PROTECTED_STATE_NAMES, protected_state_base
    local_state = protected_state_base()
    override_state = get_app_state_dir()
    paths = [project, instance_folder, override_state,
             *(root / name for root in {local_state, override_state.parent} for name in PROTECTED_STATE_NAMES)]
    policy_home = os.environ.get("GEMINI_CU_HOME")
    if policy_home and Path(policy_home).is_absolute():
        paths.append(Path(policy_home))
    if activation.settings_path is not None:
        paths.append(activation.settings_path)
    return tuple(paths)


def make_state_directory(root: Path, activation: FullAccess, legacy_state: Path) -> Path:
    if not root.is_absolute() or root.is_relative_to(legacy_state.absolute()):
        raise ValueError("Full-access state must be separate from ordinary instance state.")
    # Reject existing redirected ancestors before creating or opening any state.
    for component in (*reversed(root.parents), root):
        try:
            flags = component.lstat().st_file_attributes
        except FileNotFoundError:
            continue
        if flags & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Redirected full-access state paths are unsupported.")
    root.mkdir(parents=True, exist_ok=True)
    instance_state = root / activation.instance
    instance_state.mkdir()
    return instance_state
