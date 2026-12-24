"""Run with an isolated folder. Never replay an operation when a receipt is lost."""

import ctypes
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from text_bar_live import Client, enable_per_monitor_dpi, fixture, hub, until
from open_computeruse import approval
from open_computeruse.oauth import default_user_data_dir
from open_computeruse.scope_store import ScopeStore


def collect(client, result, other=None):
    assert result.get("status") == "pending", result.keys()
    key = result["approval_id"]
    print("pending, original request retained", flush=True)
    if other:
        assert other.tool("get_status", denied=True, approval_id=key)["status"] == "unavailable"
    deadline = time.monotonic() + 32
    while result.get("status") == "pending":
        assert time.monotonic() < deadline
        time.sleep(.16)
        result = client.tool("get_status", approval_id=key)
    assert client.tool("get_status", denied=True, approval_id=key)["status"] == "unavailable"
    return result


def dismiss(client, result, *, high=False):
    assert result["status"] == "pending"
    user32 = ctypes.windll.user32
    until(lambda: user32.FindWindowW(None, approval._DIALOG_TITLE))
    hwnd = user32.FindWindowW(None, approval._DIALOG_TITLE)
    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    assert pid.value == os.getpid()
    if high:
        assert not user32.GetDlgItem(hwnd, approval._FIRST_DURATION)
    else:
        assert user32.IsDlgButtonChecked(hwnd, approval._FIRST_DURATION + 3) == 1
    user32.PostMessageW(hwnd, 0x10, 0, 0)
    time.sleep(.6)
    response = client.result("tools/call", {"name": "get_status", "arguments": {"approval_id": result["approval_id"]}})
    assert response.get("isError"), response.keys()


def grants(store):
    rows = store.manage()["grants"]
    print("stored", [(g["scope"]["action"], g["scope"]["risk"], g["duration"]) for g in rows])
    assert {g["scope"]["action"] for g in rows} == {"observe", "click"} and len(rows) == 2
    assert all(g["duration"] == "30d" for g in rows)
    return rows


def count(root):
    return (root / "events").read_text().count("increment") if (root / "events").exists() else 0


def run(root, mode):
    root = root.resolve()
    os.environ["GEMINI_MCP_STATE_DIR"] = str(root / "isolated")
    assert default_user_data_dir() == root / "isolated"
    store = ScopeStore()
    if mode in {"prepare", "rehearse"}:
        root.mkdir(parents=True, exist_ok=True)
        assert not store.path.exists()
        store.manage("enable")
    else:
        grants(store)
        image = root / "StepFixture.exe"
        assert hashlib.file_digest(image.open("rb"), "sha256").hexdigest() == grants(store)[0]["scope"]["sha256"]
    print(mode, "Windows uptime (s)", ctypes.windll.kernel32.GetTickCount64() // 1000)
    before = count(root)
    with fixture(root, reuse=mode not in {"prepare", "rehearse"}) as hwnd, hub(root / "profile", interactive=True) as (call, controls):
        client = Client(call.port, controls.state.token(), timeout=12)
        second = Client(call.port, controls.state.token(), timeout=12)
        assert ctypes.windll.user32.GetForegroundWindow() == hwnd
        start = client.tool("select_foreground")
        if mode in {"prepare", "rehearse"}:
            start = collect(client, start, second)
        assert start.get("process", "").lower() == "stepfixture.exe", start.keys()
        lease = start["lease"]
        result = client.tool("click_element", lease=lease, name="Increment")
        if mode in {"prepare", "rehearse"}:
            result = collect(client, result, second)
        assert "status" not in result or result.get("status") != "pending"
        until(lambda: count(root) == before + 1)
        rows = grants(store)
        print("one real click, counter", count(root), "cross-client and receipt checks passed", flush=True)
        if mode == "check":
            (root / "command").write_text("sensitive")
            time.sleep(.5)
            for attempt in range(2):
                dismiss(client, client.tool("click_element", lease=lease, name="Send"), high=True)
            print("two high-risk prompts, neither offers persistence, both dismissed")
            click = next(row for row in rows if row["scope"]["action"] == "click")
            store.manage("revoke", click["id"])
            dismiss(client, client.tool("click_element", lease=lease, name="Increment"))
            print("same lease after revocation prompts, default 30 days")
            assert count(root) == before + 1
            assert store.manage("clear")["grants"] == []
            dismiss(client, client.tool("select_foreground"))
            print("cleared, observation prompts again")
    audits = [json.loads(line) for line in store.audit.read_text(encoding="utf8").splitlines()]
    print("audit", [(g["operation"], g["action"], g["grant_id"][:8]) for g in audits])
    assert all(any(row["id"] == g["grant_id"] for g in audits) for row in rows)


if __name__ == "__main__":
    enable_per_monitor_dpi()
    if len(sys.argv) == 1:
        with TemporaryDirectory() as tmp:
            def simulate(*args, **kwargs):
                time.sleep(.8)
                return approval._FIRST_DURATION + 3
            with patch.object(approval, "_show_confirmation", simulate):
                run(Path(tmp), "rehearse")
            run(Path(tmp), "check")
    else:
        assert sys.argv[1] in ("prepare", "restart", "check")
        run(Path(sys.argv[2]), sys.argv[1])
