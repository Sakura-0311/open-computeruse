"""Live app-identity separation. A human approves only the first isolated fixture."""
import ctypes
import hashlib
import os
from pathlib import Path
import subprocess
import sys

from remember_live import collect, dismiss
from text_bar_live import Client, enable_per_monitor_dpi, fixture, hub
from open_computeruse.oauth import default_user_data_dir
from open_computeruse.scope_store import ScopeStore


def main(root):
    root = root.resolve()
    qa = (Path(__file__).resolve().parents[3] / "ocu-qa" / "phase1").resolve()
    if root.parent != qa or not root.name.startswith("identity-live-"):
        raise ValueError("Use a new dedicated phase1 fixture directory")
    root.mkdir(exist_ok=False)
    a, b = root / "first", root / "different"
    a.mkdir()
    b.mkdir()
    os.environ["GEMINI_MCP_STATE_DIR"] = str(root / "isolated")
    assert default_user_data_dir() == root / "isolated"
    store = ScopeStore()
    assert not store.path.exists()
    store.manage("enable")
    # Independently built second test executable, deliberately different product and hash.
    source = Path(__file__).with_name("StepFixture.cs").read_text(encoding="utf-8-sig")
    src = b / "DifferentFixture.cs"
    src.write_text(source.replace("Desktop Test Fixture", "Different Desktop Test Fixture"),
                   encoding="utf-8")
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([str(csc), "/nologo", "/codepage:65001", "/target:winexe", "/platform:x64",
                    f"/out:{b / 'StepFixture.exe'}", str(src)], check=True)
    try:
        with hub(root / "profile", interactive=True) as (call, controls):
            client = Client(call.port, controls.state.token(), timeout=12)
            with fixture(a) as hwnd:
                assert ctypes.windll.user32.GetForegroundWindow() == hwnd
                result = collect(client, client.tool("select_foreground"))
                assert result.get("process", "").lower() == "stepfixture.exe"
            rows = store.manage()["grants"]
            assert len(rows) == 1
            row = rows[0]
            assert row["scope"]["action"] == "observe" and row["scope"]["risk"] == "L1"
            assert row["duration"] == "30d"
            image = a / "StepFixture.exe"
            second = b / "StepFixture.exe"
            digest = hashlib.file_digest(image.open("rb"), "sha256").hexdigest()
            other_digest = hashlib.file_digest(second.open("rb"), "sha256").hexdigest()
            assert Path(row["scope"]["path"]).resolve() == image.resolve()
            assert row["scope"]["sha256"] == digest and digest != other_digest
            print("First real approval stored; second app has distinct path and SHA-256.", flush=True)
            with fixture(b, reuse=True) as hwnd:
                assert ctypes.windll.user32.GetForegroundWindow() == hwnd
                pending = client.tool("select_foreground")
                assert pending.get("status") == "pending"
                dismiss(client, pending)
            rows_after = store.manage()["grants"]
            assert len(rows_after) == 1 and rows_after[0]["id"] == row["id"]
            assert not (a / "events").exists() and not (b / "events").exists()
            print("Different application prompted; denied; no second grant and no click.", flush=True)
    finally:
        assert store.folder == root / "isolated"
        store.manage("clear")
        store.manage("disable")
    print("Only isolated test grants cleared.", flush=True)


if __name__ == "__main__":
    enable_per_monitor_dpi()
    assert len(sys.argv) == 2
    main(Path(sys.argv[1]))
