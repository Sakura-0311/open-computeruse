"""Count only physical input categories in the interactive fixture. No model or action."""

import ctypes
from ctypes import wintypes
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import time

from text_bar_live import enable_per_monitor_dpi, fixture, hub, until, pin_fixture


def run(folder, hwnd, call):
    def message(text, ready=False):
        command = folder / "command"
        until(lambda: not command.exists())
        command.write_text(("show:" if ready else "wait:") + text, encoding="utf8")

    def inside():
        point = wintypes.POINT()
        area = wintypes.RECT()
        user = ctypes.windll.user32
        if user.GetForegroundWindow() != hwnd:
            return False
        user.GetCursorPos(ctypes.byref(point))
        user.ScreenToClient(hwnd, ctypes.byref(point))
        user.GetClientRect(hwnd, ctypes.byref(area))
        return 5 < point.x < area.right - 5 and area.bottom * .50 < point.y < area.bottom - 6

    def events():
        path = folder / "events"
        return path.read_text().splitlines() if path.exists() else []

    for i, (kind, label) in enumerate([("down", "在下方白色区域单击一次左键"), ("key", "按一下普通字母键，例如 A"),
                                        ("wheel", "在下方白色区域滚动一次滚轮")], 1):
        for attempt in range(6):
            message(f"第 {i} 项 / 3   请把鼠标移到下方白色区域并静止，等绿色提示")
            until(inside, timeout=55)
            time.sleep(.6)
            task = secrets.token_hex(16)
            result = call("observe_pinned", task, hwnd=hwnd, pixels=False, target_identity=pin_fixture(hwnd))
            if result["state"] != "planning":
                print(kind, "not armed", result["state"], flush=True)
                continue
            before = len(events())
            message(f"第 {i} 项 / 3   现在请{label}", True)
            print(kind, "ready", flush=True)
            while True:
                status = call("status", task)
                if status["state"] != "planning":
                    break
                time.sleep(.08)
            time.sleep(.25)
            local = any(row.endswith(" " + kind) for row in events()[before:])
            refused = call("execute", task, snapshot=result["snapshot"], candidate="{}")
            print(kind, status, "fixture event", local, "old snapshot", refused["state"], flush=True)
            if status["state"] == "paused" and local and refused["state"] == "paused":
                message(f"第 {i} 项通过。请保持鼠标不动。")
                time.sleep(.7)
                break
        else:
            raise AssertionError(kind)
    message("三项均已暂停，测试结束。谢谢！")
    time.sleep(1.5)


if __name__ == "__main__":
    enable_per_monitor_dpi()
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "human").touch()
        with hub(folder / "profile") as (call, controls), fixture(folder) as hwnd:
            run(folder, hwnd, call)
