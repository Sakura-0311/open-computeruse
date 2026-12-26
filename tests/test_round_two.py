import io
import json
import os
from pathlib import Path
import subprocess
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from open_computeruse import sidekick_replay as replay, text_step


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def desktop_tests(tmp_path_factory):
    exe = tmp_path_factory.mktemp("desktop") / "RoundTwo.exe"
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
    refs = ["System.Xaml", "System.Drawing", "System.Windows.Forms", "System.IO.Compression.FileSystem",
            "System.IO.Compression", "System.Security", "System.Net.Http", "System.Web.Extensions",
            "WPF/WindowsBase", "WPF/PresentationCore", "WPF/PresentationFramework"]
    subprocess.run([str(framework / "csc.exe"), "/nologo", "/langversion:5", "/platform:x64",
                    "/codepage:65001", "/main:RoundTwo", "/out:" + str(exe),
                    *["/r:" + str(framework / (ref + ".dll")) for ref in refs],
                    *map(str, (ROOT / "desktop").glob("*.cs")), str(ROOT / "tests/RoundTwo.cs")],
                   check=True, timeout=30)
    return exe


@pytest.mark.parametrize("case", ["fluent", "picker", "context", "queue", "batch"])
def test_desktop_round_two(desktop_tests, case):
    subprocess.run([str(desktop_tests), case], check=True, timeout=8)


@pytest.mark.parametrize("signal, interrupted, ticks", [
    (("new", 10), False, 1), (("old", 11), False, 1),
    (("old", 10), True, 1), (("old", 10), False, 6),
])
def test_feedback_deadline(monkeypatch, signal, interrupted, ticks):
    clock = [0.0]
    waits = []

    def wait(seconds):
        waits.append(seconds)
        clock[0] += seconds
        return interrupted

    observer = Mock()
    observer.feedback_signal.return_value = signal
    step = SimpleNamespace(window={"hwnd": 1, "pid": 2}, desktop=SimpleNamespace(observer=observer),
                           monitor=SimpleNamespace(interrupted=SimpleNamespace(wait=wait)))
    monkeypatch.setattr(text_step, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    text_step.Step._wait_feedback(step, ("old", 10))
    assert len(waits) == ticks and clock[0] == pytest.approx(ticks * 0.02)
    if interrupted:
        observer.feedback_signal.assert_not_called()


def test_image_fifo(tmp_path, monkeypatch):
    store = replay.TaskReplayStore(tmp_path)
    real_save = store.save_screenshot_file
    started, release, done = Event(), Event(), Event()
    saved = []

    def slow_save(*args, **kwargs):
        started.set()
        assert release.wait(3)
        saved.append((args[0], real_save(*args, **kwargs)))
        if len(saved) == 3:
            done.set()

    monkeypatch.setattr(store, "save_screenshot_file", slow_save)
    image = io.BytesIO()
    Image.new("RGB", (6, 6)).save(image, "PNG")
    a, b = replay.new_task_id(), replay.new_task_id()
    expected = []
    try:
        for task, index in [(a, 1), (a, 2), (b, 1)]:
            expected.append((task, store.enqueue_screenshot(task, index, image.getvalue())))
        assert started.wait(1) and not saved
    finally:
        release.set()
    assert done.wait(3) and saved == expected
    for task, name in expected:
        assert (tmp_path / task / name).is_file()
        assert json.loads((tmp_path / task / (name + ".json")).read_text())["Screenshot"] == name
