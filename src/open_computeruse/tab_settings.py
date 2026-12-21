"""Local console checks. No MCP tools can call this editor."""
import json
import os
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


def browser_installed(browser):
    suffix = {"chrome": ("Google", "Chrome", "Application", "chrome.exe"),
              "edge": ("Microsoft", "Edge", "Application", "msedge.exe")}[browser]
    roots = {os.environ.get(key) for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")}
    return any(Path(root).joinpath(*suffix).is_file() for root in roots if root)


def configure(project, request, remove_keys, replace):
    full = request["full"]
    browser = request["browser"]
    if browser not in {"edge", "chrome"} or type(full) is not bool:
        raise ValueError("Unknown browser or mode")
    safe = Path(os.environ.get("GEMINI_MCP_STATE_DIR", "").strip() or project / ".state").absolute()
    private = Path(os.environ["LOCALAPPDATA"]) / "OpenComputerUse-FullAccess"
    root = private if full else safe
    directory = root / "tab-native"
    path = root / ("tabs.toml" if full else "config.toml")
    action = request["action"]
    if action not in {"read", "save", "disable", "register", "auto", "set_switches"}:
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
        if action not in ("read", "set_switches"):
            raise
        config, override, previous, source = {}, "", None, ""
        config_error = "mode_config_invalid"
    if action in ("save", "disable"):
        blocked = override and (action == "disable" or override != REAL_TAB_PROFILE)
        if root.resolve() != root or path.resolve() != path or blocked:
            raise ValueError("Redirected configuration or profile override")
        updates = {"tool_profile": "gemini_v1_full"}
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
        # A restrictive policy update is effective in running services without restart.
        # A failed subsequent TOML write cannot grant origins outside their frozen config.
        policy = update_policy(control, policy, replace,
                               **{("full_origins" if full else "ordinary_origins"): tuple(values)})
        body = remove_keys(source, set(updates))
        text = "".join(f"{key} = {json.dumps(value)}\n" for key, value in updates.items()) + body
        if tomllib.loads(text) != {**config, **updates}:
            raise ValueError("Other configuration would change")
        replace(path, previous, text.encode("utf-8"))
        config.update(updates)
    auto_error = ""
    installed = browser_installed(browser)
    if action == "auto" and not installed:
        auto_error = "browser_missing"
    if action == "register" or (action == "auto" and installed and not registered(directory, browser)):
        if directory.resolve() != directory:
            raise ValueError("Redirected host directory")
        directory.mkdir(parents=True, exist_ok=True)
        command = [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
                        "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        str(project / "native_host/Install-TabFixtureHost.ps1"),
                        "-Directory", str(directory), "-Browser", browser, "-Prepare"]
        # Auto discovery must never replace a host registered by a different mode.
        if action == "register":
            command.extend(["-PreviousDirectory", str((safe if full else private) / "tab-native")])
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=20,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            auto_error = "registration_failed"
    state = diagnose(config, registered(directory, browser), override)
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
    state.update(browser=browser, directory=str(directory), sites=" ".join(sites),
                 enabled=policy.enabled, full_access_enabled=policy.full_access_enabled,
                 confirmation_method=policy.confirmation_method, browser_installed=installed,
                 extension_supported_install=False, extension_status="connected" if connected else "manual_required",
                 extension_directory=str(extension_directory), extension_present=extension_present, auto_error=auto_error,
                 config_error=config_error)
    return state
