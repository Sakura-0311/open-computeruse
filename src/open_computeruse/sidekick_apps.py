"""Local Sidekick app discovery. Only verified GUI images and pinned Explorer items."""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import subprocess
import time

from . import installed_apps as apps
from .application_policy import pin_launch_executable, _PROTECTED_BASENAMES
from .window_security import operator_token_accepted

_GROUPS = (*apps._ALIASES, frozenset(("qq", "qqnt", "腾讯qq")),
           frozenset(("notepad", "记事本", "記事本")), frozenset(("mspaint", "paint", "画图")),
           frozenset(("calc", "calculator", "calculatorapp", "计算器")),
           frozenset(("explorer", "fileexplorer", "资源管理器", "文件管理器")),
           frozenset(("edge", "msedge", "microsoftedge", "微软浏览器")),
           frozenset(("chrome", "googlechrome", "谷歌浏览器")))
_BLOCKED = _PROTECTED_BASENAMES | {"命令提示符", "注册表编辑器", "任务管理器", "密码管理器", "控制面板",
                                  "lsass", "reg", "net", "schtasks", "shutdown", "powershellise"}
_UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"


def aliases(name):
    if not isinstance(name, str) or not re.fullmatch(r"[\w][\w .()-]{0,79}", name):
        return frozenset()
    key = apps._name_key(name)
    if (not key or key in _BLOCKED or apps._launcher_name(name)
            or re.search(r"\.(?:bat|cmd|ps1|vbs|js|hta|msi|lnk|url|com|scr)$", name, re.I)):
        return frozenset()
    return next((group for group in reversed(_GROUPS) if key in group), frozenset((key,)))


def _folder(csidl):
    buf = ctypes.create_unicode_buffer(260)
    if apps._folder_path(None, csidl | 0x4000, None, 0, buf) == 0 and buf.value:
        return Path(buf.value)


def _desktop_links():
    # Use the actual user and public desktop directories, including redirected locations.
    for key in (0x10, 0x19):
        root = _folder(key)
        try:
            if root and apps._local_program_folder(root):
                yield from root.glob("*.lnk")
        except OSError:
            continue


def _link_executable(link):
    try:
        if link.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return None
        with link.open("rb") as source:
            data = source.read(apps._LINK_LIMIT + 1)
        # HasArguments and RunAsUser are not eligible for local direct launch.
        if 76 <= len(data) <= apps._LINK_LIMIT and not int.from_bytes(data[20:24], "little") & (0x20 | 0x2000):
            return apps._link_target(data)
    except OSError:
        pass
    return None


def _installed(keys, check):
    reg = apps.winreg
    for hive in (reg.HKEY_CURRENT_USER, reg.HKEY_LOCAL_MACHINE):
        for view in (reg.KEY_WOW64_64KEY, reg.KEY_WOW64_32KEY):
            try:
                root = reg.OpenKey(hive, _UNINSTALL, 0, reg.KEY_READ | view)
            except OSError:
                continue
            with root:
                for index in range(apps._REGISTRY_LIMIT):
                    if index % 64 == 0:
                        check()
                    try:
                        key = reg.EnumKey(root, index)
                    except OSError:
                        break
                    try:
                        with reg.OpenKey(root, key) as sub:
                            label = reg.QueryValueEx(sub, "DisplayName")[0]
                            if not isinstance(label, str) or apps._name_key(label) not in keys:
                                continue
                            for field in ("DisplayIcon", "InstallLocation"):
                                try:
                                    value = reg.QueryValueEx(sub, field)[0]
                                except OSError:
                                    continue
                                if not isinstance(value, str):
                                    continue
                                if field == "DisplayIcon":
                                    path = apps._literal_executable(re.sub(r",\s*-?\d+$", "", value), expand=True)
                                    if path:
                                        yield path
                                else:
                                    for stem in keys:
                                        path = apps._literal_executable(str(Path(value.strip('"')) / (stem + ".exe")), expand=True)
                                        if path:
                                            yield path
                    except OSError:
                        continue


def _known_locations(keys, check):
    root = ctypes.create_unicode_buffer(260)
    if 0 < apps._windows_directory(root, len(root)) < len(root):
        for key in keys & {"notepad", "mspaint", "calc", "explorer"}:
            yield Path(root.value) / ("" if key == "explorer" else "System32") / (key + ".exe")
    local = _folder(0x1c)
    if local:
        yield from _under(local, keys)
        yield from _under(local / "Programs", keys)
    # Probe known layout patterns, never recursively crawl user volumes.
    mask = apps._kernel.GetLogicalDrives()
    for i in range(26):
        if mask & (1 << i):
            check()
            drive = Path(chr(65+i) + ":\\")
            if apps._drive_type(drive.anchor) == 3:
                for base in ("", "Program Files", "Program Files (x86)", "Programs", "Apps"):
                    yield from _under(drive / base, keys)


def _under(root, keys):
    for stem in keys:
        yield root / stem / (stem + ".exe")
        if stem in ("weixin", "wechat", "qq", "qqnt"):
            yield root / "Tencent" / stem / (stem + ".exe")
        if stem == "chrome":
            yield root / "Google/Chrome/Application/chrome.exe"
        if stem == "msedge":
            yield root / "Microsoft/Edge/Application/msedge.exe"


class AmbiguousApp(ValueError):
    pass


def _running(keys, check):
    """Find a tray process even when its installation directory is unregistered."""
    from .windows import _read_process, ordinary_user_process
    pids = (wintypes.DWORD * 8192)()
    used = wintypes.DWORD()
    enum = apps._kernel.K32EnumProcesses
    enum.argtypes = (ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    enum.restype = wintypes.BOOL
    if not enum(pids, ctypes.sizeof(pids), ctypes.byref(used)) or used.value == ctypes.sizeof(pids):
        return
    for index, pid in enumerate(pids[:used.value // ctypes.sizeof(wintypes.DWORD)]):
        if index % 32 == 0:
            check()
        path, started = _read_process(pid, full_path=True)
        if started and path and apps._name_key(Path(path).name) in keys and ordinary_user_process(pid):
            yield Path(path)


def _hidden_main(app, keys):
    """Only an unowned, normal-size main window with matching title AND image."""
    from . import windows as win
    matches = []

    @win._WINDOW_CALLBACK
    def collect(hwnd, _):
        if win._visible(hwnd) or win._owned_by(hwnd, 4) or win._window_style(hwnd, -20) & 0x08000080:
            return True
        rect = wintypes.RECT()
        if not win._window_rect(hwnd, ctypes.byref(rect)) or rect.right-rect.left < 240 or rect.bottom-rect.top < 180:
            return True
        pid = wintypes.DWORD()
        thread = win._window_owner(hwnd, ctypes.byref(pid))
        if not thread or pid.value == os.getpid():
            return True
        path, started = win._read_process(pid.value, full_path=True)
        if not started or Path(path) != app.path or not win.ordinary_user_process(pid.value):
            return True
        labels = win._complete_native_labels(hwnd)
        if labels and apps._name_key(labels[0]) in keys:
            matches.append((hwnd, thread, pid.value, started, labels))
        return True

    if not win._enum_windows(collect, 0) or len(matches) > 1:
        raise AmbiguousApp
    return matches[0] if matches else None


def resolve(name, check, *, desktop=True, desktop_only=False):
    """A unique executable is required. Repeated links to the same file are fine."""
    keys = aliases(name)
    if not keys:
        return None
    seen = set()

    def candidates():
        for i, (label, path) in enumerate(apps._registry_entries()):
            if i % 32 == 0:
                check()
            if apps._name_key(label) in keys or apps._name_key(path.name) in keys:
                yield path
        for i, link in enumerate(apps._menu_shortcuts()):
            if not i % 32:
                check()
            if apps._name_key(link.stem) in keys:
                yield _link_executable(link)
        yield from _installed(keys, check)

    def desktop_candidates():
        for link in _desktop_links():
            check()
            if apps._name_key(link.stem) in keys:
                yield _link_executable(link)

    sources = [] if desktop_only else [_running(keys, check), candidates(), _known_locations(keys, check)]
    if desktop:
        sources.append(desktop_candidates())
    for source in sources:
        found = {}
        for path in source:
            if not path or path in seen:
                continue
            seen.add(path)
            stem = apps._name_key(path.name)
            if not aliases(path.name) or stem in _BLOCKED:
                continue
            try:
                if not apps._local_program_folder(path.parent) or not path.is_file():
                    continue
                executable, digest = apps._safe_identity(path)
                original, product, description = apps._version_identity(executable)
                if not any(apps._name_key(v) in keys for v in (executable.name, original, product, description)):
                    continue
                found[executable] = apps.InstalledApp(executable.stem, executable, digest)
            except (OSError, ValueError):
                continue
        check()
        if len(found) > 1:
            raise AmbiguousApp
        if found:
            return next(iter(found.values()))
    return None


@dataclass(frozen=True)
class ShellItem:
    hwnd: int
    pid: int
    runtime_id: tuple
    label: str
    target: apps.InstalledApp
    shortcut: Path


def _shell_item(name, check, expected=None, step=None):
    """Match a real Explorer shell item to its verified local shortcut.

    Never grant the planner access to the taskbar/desktop UI tree. UIA Invoke
    targets the item identity directly; no physical coordinate guess.
    """
    from .windows import _automation, _read_process
    keys = aliases(name)
    if not keys:
        return None
    user = ctypes.WinDLL("user32", use_last_error=True)
    find = user.FindWindowW
    find.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    find.restype = wintypes.HWND
    windows = ctypes.create_unicode_buffer(260)
    if not 0 < apps._windows_directory(windows, len(windows)) < len(windows):
        return None
    approved = {}
    for folder_id in (0x1a, 0x10, 0x19):
        folder = _folder(folder_id)
        if not folder:
            continue
        pinned = folder_id == 0x1a
        if pinned:
            folder /= "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar"
        try:
            if not apps._local_program_folder(folder):
                continue
            for link in folder.glob("*.lnk"):
                if apps._name_key(link.stem) not in keys:
                    continue
                target = _link_executable(link)
                if not target or apps._name_key(target.name) not in keys:
                    continue
                exe, digest = apps._safe_identity(target)
                if aliases(exe.name) and apps._local_program_folder(exe.parent):
                    approved[pinned, link] = (apps.InstalledApp(exe.stem, exe, digest), link)
        except (OSError, ValueError):
            continue
    if not approved:
        return None
    if len({app.path for app, _ in approved.values()}) > 1:
        raise AmbiguousApp
    with _automation() as ui:
        from comtypes.gen import UIAutomationClient as uia
        for cls in ("Shell_TrayWnd", "Progman", "WorkerW"):
            check()
            pinned = cls == "Shell_TrayWnd"
            targets = [v for (kind, _), v in approved.items() if kind == pinned]
            hwnd = find(cls, None)
            if not hwnd or len(targets) != 1:
                continue
            target, link = targets[0]
            root = ui.ElementFromHandle(hwnd)
            pid = root.CurrentProcessId
            if Path(_read_process(pid, full_path=True)[0]) != Path(windows.value) / "explorer.exe":
                continue
            condition = ui.CreatePropertyCondition(uia.UIA_ControlTypePropertyId,
                uia.UIA_ButtonControlTypeId if pinned else uia.UIA_ListItemControlTypeId)
            items = root.FindAll(uia.TreeScope_Descendants, condition)
            matches = []
            for index in range(min(512, items.Length)):
                if index % 16 == 0:
                    check()
                el = items.GetElement(index)
                if (el.CurrentProcessId != pid or not el.CurrentIsEnabled or el.CurrentIsOffscreen
                        or el.CurrentIsPassword or apps._name_key(el.CurrentName or "") not in keys):
                    continue
                if el.CurrentName.casefold() != link.stem.casefold():
                    continue
                identity = ShellItem(hwnd, pid, tuple(el.GetRuntimeId()), el.CurrentName, target, link)
                matches.append((identity, el))
            if len(matches) == 1 and items.Length <= 512:
                identity, el = matches[0]
                if expected is None:
                    return identity
                if identity != expected or not identity.runtime_id:
                    return None
                raw = el.GetCurrentPattern(uia.UIA_InvokePatternId)
                if not raw:
                    return None
                invoke = raw.QueryInterface(uia.IUIAutomationInvokePattern)
                check()
                step.dispatched = True
                invoke.Invoke()
                return identity
    return None


def launch(step, name):
    """No model input, no shell association, no command-line arguments."""
    desktop = step.desktop
    if not aliases(name) or desktop.full_access is not None or not operator_token_accepted():
        return {"state": "pick_blocked"}
    desktop.require_running()
    desktop.require_scope("app_launch")
    deadline = time.monotonic() + 8

    def scan_check():
        step.check()
        if time.monotonic() >= deadline:
            raise TimeoutError

    try:
        app = resolve(name, scan_check, desktop=False)
        item = None if app else _shell_item(name, scan_check)
        if not app:
            app = item.target if item else resolve(name, scan_check, desktop_only=True)
        hidden = _hidden_main(app, aliases(name)) if app and not item else None
        scan_check()
    except TimeoutError:
        return {"state": "pick_scan_timeout"}
    except AmbiguousApp:
        return {"state": "pick_ambiguous"}
    except (OSError, ValueError):
        return {"state": "pick_blocked"}
    if not app:
        return {"state": "pick_not_found"}
    identity = (str(app.path), app.fingerprint)
    revision = desktop.application_revision
    if desktop.scopes.enabled:
        desktop._authorize_scope("launch", "打开应用", name, str(app.path), application=identity,
                                 risk="L3", boundary="sidekick-launch:no-args", console_eligible=False)
    elif not (step.direct_revision and desktop._app_remembered(identity) and not item):
        desktop.approve("打开应用", name, str(app.path), risk="L3" if item else "L2",
                        scope="app_launch", require_confirmation=True)
    desktop._require_foreground_input_lock()

    def current():
        step.check_delivery()
        desktop.require_running()
        if desktop.application_revision != revision:
            raise ValueError("Application policy changed")

    try:
        if getattr(step, "checkpoint", None):
            step.record_progress("pending")
        with pin_launch_executable(app.path):
            apps.validate_installed_app(app)
            current()
            if item:
                def before_invoke():
                    current()
                    step.check_lock()

                with pin_launch_executable(item.shortcut):
                    if not _shell_item(name, before_invoke, item, step):
                        return {"state": "pick_stale"}
            elif hidden:
                from .windows import _show_window

                def restore():
                    if _hidden_main(app, aliases(name)) != hidden:
                        return False
                    current()
                    step.dispatched = True
                    return _show_window(hidden[0], 9)  # SW_RESTORE

                if not step._deliver(restore):
                    return {"state": "pick_stale"}
            else:
                def start():
                    current()
                    step.dispatched = True
                    try:
                        subprocess.Popen([str(app.path)], executable=str(app.path), cwd=app.path.parent,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, shell=False)
                    except OSError as exc:
                        # Only a definite CreateProcess failure is safe to label unsent.
                        if getattr(exc, "winerror", None) in (2, 3, 5, 193, 740):
                            step.dispatched = False
                        raise
                step._deliver(start)
    except AmbiguousApp:
        return {"state": "pick_ambiguous"}
    except (ValueError, OSError):
        return {"state": "pick_launch_failed" if not step.dispatched else "unknown"}
    if getattr(step, "checkpoint", None):
        step.record_progress("sent")
    return {"state": "launched", "image": str(app.path)}
