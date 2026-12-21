"""Local console checks. No MCP tools can call this editor."""
import json
import os
from pathlib import Path
import subprocess
import tomllib

from .tab_bridge import validate_origins
from .tool_profiles import REAL_TAB_PROFILE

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
    previous = path.read_bytes() if path.exists() else None
    source = (previous or b"").decode("utf-8")
    config = tomllib.loads(source)
    override = os.getenv("GEMINI_MCP_TOOL_PROFILE", "").strip()
    if full and set(config) - {"tool_profile", "real_tab_allowed_origins"}:
        raise ValueError("Unexpected setting in tabs.toml")
    if action in ("save", "disable"):
        blocked = override and (action == "disable" or override != REAL_TAB_PROFILE)
        if root.resolve() != root or path.resolve() != path or blocked:
            raise ValueError("Redirected configuration or profile override")
        updates = {"tool_profile": "gemini_v1_full"}
        if action == "save":
            values = request["sites"].replace(",", " ").split()
            try:
                validate_origins(values)
            except ValueError:
                return {"error": "invalid"}
            updates = {"tool_profile": REAL_TAB_PROFILE, "real_tab_allowed_origins": values}
        body = remove_keys(source, set(updates))
        text = "".join(f"{key} = {json.dumps(value)}\n" for key, value in updates.items()) + body
        if tomllib.loads(text) != {**config, **updates}:
            raise ValueError("Other configuration would change")
        replace(path, previous, text.encode("utf-8"))
        config.update(updates)
    if action == "register":
        if directory.resolve() != directory:
            raise ValueError("Redirected host directory")
        directory.mkdir(parents=True, exist_ok=True)
        subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
                        "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        str(project / "native_host/Install-TabFixtureHost.ps1"),
                        "-Directory", str(directory), "-Browser", browser, "-Prepare",
                        "-PreviousDirectory", str((safe if full else private) / "tab-native")],
                       check=True, capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    state = diagnose(config, registered(directory, browser), override)
    sites = config.get("real_tab_allowed_origins", [])
    state.update(browser=browser, directory=str(directory), sites=" ".join(sites) if state["origins"] else "")
    return state
