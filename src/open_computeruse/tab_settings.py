"""Local console checks. No MCP tools can call this editor."""
import json
import os
import re
from pathlib import Path
import subprocess
import tomllib

from .tab_bridge import validate_origins
from .tool_profiles import REAL_TAB_PROFILE
from .plugin_control import control_path, read_policy, update_policy

HOST = "com.gemini_mcp.tab_fixture"
EXTENSION = "chrome-extension://mlpbfolfbhdcgikodafakfpgbcghgmgf/"


def registered(directory, browser):
    import winreg
    vendor = {"edge": r"Microsoft\Edge", "chrome": r"Google\Chrome"}[browser]
    key = rf"Software\{vendor}\NativeMessagingHosts\{HOST}"
    manifest = directory / "host.json"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_32KEY) as handle:
            if Path(winreg.QueryValueEx(handle, "")[0]) != manifest:
                return False
        # A conflicting existing 64-bit view must not be hidden by a healthy 32-bit one.
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as handle:
                if Path(winreg.QueryValueEx(handle, "")[0]) != manifest:
                    return False
        except FileNotFoundError:
            pass
        data = json.loads(manifest.read_text(encoding="utf-8"))
        exe = directory / "TabFixtureHost.exe"
        return (data.get("name") == HOST and data.get("type") == "stdio"
                and data.get("allowed_origins") == [EXTENSION]
                and data.get("path") == str(exe) and exe.is_file())
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def diagnose(config, host, override=""):
    try:
        validate_origins(config.get("real_tab_allowed_origins"))
        valid = True
    except ValueError:
        valid = False
    return {"profile": (override or config.get("tool_profile")) == REAL_TAB_PROFILE,
            "origins": valid, "host": host, "override": bool(override and override != REAL_TAB_PROFILE)}


def browser_executable(browser):
    suffix = {"chrome": ("Google", "Chrome", "Application", "chrome.exe"),
              "edge": ("Microsoft", "Edge", "Application", "msedge.exe")}[browser]
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        root = os.environ.get(key)
        if root:
            path = Path(root).joinpath(*suffix)
            if path.is_file():
                return path
    return None


def browser_installed(browser):
    return browser_executable(browser) is not None


def _profile_json(path):
    # Read only the bounded browser metadata needed to verify this exact ID.
    # Never return or log profile names, unrelated extensions, or raw browser data.
    if path.resolve() != path.absolute():
        raise ValueError("Redirected browser metadata")
    with path.open("rb") as stream:
        data = stream.read(32 * 1024 * 1024 + 1)
    if len(data) > 32 * 1024 * 1024:
        raise ValueError("Browser metadata too large")
    parsed = json.loads(data)
    if not isinstance(parsed, dict):
        raise ValueError("Invalid browser metadata")
    return parsed


def extension_installation(browser, directory):
    """Advisory last-used profile record, never proof of live bridge readiness."""
    suffix = {"chrome": ("Google", "Chrome", "User Data"),
              "edge": ("Microsoft", "Edge", "User Data")}[browser]
    base = Path(os.environ["LOCALAPPDATA"]).absolute().joinpath(*suffix)
    developer = None
    try:
        try:
            last = _profile_json(base / "Local State").get("profile", {}).get("last_used", "Default")
        except FileNotFoundError:
            return "unverified", developer
        if not isinstance(last, str) or not re.fullmatch(r"Default|Profile [0-9]+", last):
            return "unverified", developer
        record = None
        seen = False
        for name in ("Preferences", "Secure Preferences"):
            try:
                metadata = _profile_json(base / last / name)
            except FileNotFoundError:
                continue
            seen = True
            settings = metadata.get("extensions", {})
            value = settings.get("ui", {}).get("developer_mode")
            if type(value) is bool:
                developer = value
            candidate = settings.get("settings", {}).get("mlpbfolfbhdcgikodafakfpgbcghgmgf")
            if isinstance(candidate, dict):
                record = candidate
        if not seen:
            return "unverified", developer
        if record is None:
            return "not_detected", developer
        version = record.get("manifest", {}).get("version")
        expected = _profile_json(directory / "manifest.json").get("version")
        path = record.get("path")
        if (version is not None and version != expected) or not isinstance(path, str) or not Path(path).is_absolute() or Path(path).resolve() != directory.resolve():
            return "update_required", developer
        if record.get("state") == 0 or bool(record.get("disable_reasons")):
            return "disabled", developer
        return "record_detected", developer
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
        return "unverified", developer


def extension_manager_url(browser):
    return {"chrome": "chrome://extensions/", "edge": "edge://extensions/"}[browser]


def open_install_guide(browser, directory, locale=""):
    # Stable Chromium Windows startup ignores arbitrary chrome:// / edge://
    # command-line pages. Launch bundled local help instead, with no policy,
    # debug flags, keyboard injection or profile modification.
    exe = browser_executable(browser)
    guide = (directory / "install-guide.html").absolute()
    try:
        if exe is None or not guide.is_file() or guide.resolve() != guide:
            return False
        allowed = {"de-DE","en-US","fr-FR","it-IT","ja-JP","ko-KR","ru-RU","zh-CN","zh-TW"}
        language = locale if isinstance(locale, str) and locale in allowed else ""
        url = guide.as_uri() + "#" + browser + (":" + language if language else "")
        subprocess.Popen([str(exe), url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=subprocess.DETACHED_PROCESS |
                         subprocess.CREATE_NEW_PROCESS_GROUP)
        return True   # Launch request accepted, not evidence browser loaded it.
    except (OSError, RuntimeError):
        return False


def configure(project, request, remove_keys, replace):
    full = request["full"]
    browser = request["browser"]
    if browser not in {"edge", "chrome"} or type(full) is not bool:
        raise ValueError("Unknown browser or mode")
    safe = Path(os.environ.get("GEMINI_MCP_STATE_DIR", "").strip() or project / ".state").absolute()
    from .state_migration import get_cached_full_access_dir
    private = get_cached_full_access_dir().active_dir
    root = private if full else safe
    directory = root / "tab-native"
    path = root / ("tabs.toml" if full else "config.toml")
    action = request["action"]
    if action not in {"read", "save", "disable", "register", "auto", "set_switches", "guide"}:
        raise ValueError("Unknown companion setting action")
    control = control_path()
    policy = read_policy(control)
    if action == "set_switches":
        checked = request.get("enabled")
        full_checked = request.get("full_access_enabled")
        method = request.get("confirmation_method")
        if type(checked) is not bool or type(full_checked) is not bool or method not in ("local", "deny"):
            raise ValueError("Invalid companion switches")
        full_checked = checked and full_checked
        if full_checked and not policy.full_access_enabled and request.get("confirm_full") is not True:
            return {"error": "confirm_full"}
        policy = update_policy(control, policy, replace, enabled=checked,
                               full_access_enabled=full_checked, confirmation_method=method)
    config_error = ""
    try:
        previous = path.read_bytes() if path.exists() else None
        source = (previous or b"").decode("utf-8")
        config = tomllib.loads(source)
        override = os.getenv("GEMINI_MCP_TOOL_PROFILE", "").strip()
        if full and set(config) - {"tool_profile", "real_tab_allowed_origins"}:
            raise ValueError("Unexpected setting in tabs.toml")
    except (OSError, ValueError, RuntimeError):
        # Global switch changes cannot be blocked by a broken per-mode config.
        if action not in ("read", "set_switches", "guide"):
            raise
        config, override, previous, source = {}, "", None, ""
        config_error = "mode_config_invalid"
    if action in ("save", "disable"):
        blocked = override and (action == "disable" or override != REAL_TAB_PROFILE)
        if root.resolve() != root or path.resolve() != path or blocked:
            raise ValueError("Redirected configuration or profile override")
        updates = {"tool_profile": "gemini_v1_full" if full else "gemini_v1_lean"}
        keys_to_remove = {"tool_profile", "real_tab_allowed_origins"} if action == "disable" else set(updates)
        values = []
        if action == "save":
            values = request["sites"].replace(",", " ").split()
            try:
                if values:
                    validate_origins(values)
            except ValueError:
                return {"error": "invalid"}
            if values:
                updates = {"tool_profile": REAL_TAB_PROFILE, "real_tab_allowed_origins": values}
                keys_to_remove = set(updates)
        # A restrictive policy update is effective in running services without restart.
        # A failed subsequent TOML write cannot grant origins outside their frozen config.
        policy = update_policy(control, policy, replace,
                               **{("full_origins" if full else "ordinary_origins"): tuple(values)})
        body = remove_keys(source, keys_to_remove)
        text = "".join(f"{key} = {json.dumps(value)}\n" for key, value in updates.items()) + body
        expected = {k: v for k, v in config.items() if k not in keys_to_remove}
        expected.update(updates)
        if tomllib.loads(text) != expected:
            raise ValueError("Other configuration would change")
        replace(path, previous, text.encode("utf-8"))
        for k in keys_to_remove:
            config.pop(k, None)
        config.update(updates)
    auto_error = ""
    installed = browser_installed(browser)
    other_directory = (safe if full else private) / "tab-native"
    is_registered = registered(directory, browser)
    other_mode_host = (not is_registered) and registered(other_directory, browser)
    if action == "auto" and not installed:
        auto_error = "browser_missing"
    if action == "register" or (action == "auto" and installed and not is_registered and not other_mode_host):
        if directory.resolve() != directory:
            raise ValueError("Redirected host directory")
        directory.mkdir(parents=True, exist_ok=True)
        command = [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
                        "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        str(project / "native_host/Install-TabFixtureHost.ps1"),
                        "-Directory", str(directory), "-Browser", browser, "-Prepare"]
        # Auto discovery must never replace a host registered by a different mode.
        if action == "register":
            command.extend(["-PreviousDirectory", str(other_directory)])
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=20,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            auto_error = "registration_failed"
    is_registered = registered(directory, browser)
    other_mode_host = (not is_registered) and registered(other_directory, browser)
    state = diagnose(config, is_registered, override)
    sites = policy.full_origins if full else policy.ordinary_origins
    state["origins"] = bool(sites and state["origins"] and set(sites) <= set(config.get("real_tab_allowed_origins", [])))
    # Existing TOML alone is not consent for the newly introduced switch.
    # Stable Chrome and Edge have no signed store package bundled here.
    try:
        marker = directory / ("connected-" + browser)
        import time
        connected = (state["host"] and state["profile"] and state["origins"] and bool(policy.allowed(full))
                     and 0 <= time.time() - marker.stat().st_mtime < 5)
    except OSError:
        connected = False
    extension_directory = (project / "extension").absolute()
    extension_present = (extension_directory / "manifest.json").is_file()
    installation, developer = extension_installation(browser, extension_directory) if installed and extension_present else ("unverified", None)
    guide_present = (extension_directory / "install-guide.html").is_file()
    guide_launch_requested = action == "guide" and installed and extension_present and guide_present and open_install_guide(browser, extension_directory, request.get("locale", ""))
    state.update(browser=browser, directory=str(directory), sites=" ".join(sites),
                 enabled=policy.enabled, full_access_enabled=policy.full_access_enabled,
                 confirmation_method=policy.confirmation_method, browser_installed=installed,
                 extension_supported_install=False, extension_status="connected" if connected else "manual_required",
                 extension_directory=str(extension_directory), extension_present=extension_present, auto_error=auto_error,
                 other_mode_host=other_mode_host,
                 config_error=config_error, extension_installation=installation, developer_mode=developer, guide_present=guide_present, extension_manager_url=extension_manager_url(browser),
                 guide_launch_requested=guide_launch_requested)
    return state
