"""Tests for locate-failure zoom self-rescue in Python and C# 5."""

from __future__ import annotations

from io import BytesIO
import base64
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

from open_computeruse.text_step import (
    Step,
    crop_and_zoom_image,
    map_zoom_point_to_window,
    normalize_zoom_region,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

CS_HARNESS = r"""
using System;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop
{
    internal static class I18n { internal static string T(string k) { return k; } internal static string F(string k, params object[] a) { return k; } }
    internal static class DesktopView
    {
        internal static bool TryReadHubEndpoint(out int port, out string bearer) { port = 0; bearer = ""; return false; }
    }
}

namespace LocateTests
{
    internal static class Program
    {
        static int Main()
        {
            try
            {
                string raw = "{\"mode\":\"locate_failed\",\"target_hint\":\"保存按钮\",\"search_region\":[500,500,900,900],\"speech\":\"没找到保存按钮\"}";
                var parsed = TextPlanner.ParseTurnResult(raw);
                if (parsed.Mode != "locate_failed") throw new Exception("Expected locate_failed");
                if (parsed.TargetHint != "保存按钮") throw new Exception("Wrong TargetHint");
                if (parsed.SearchRegion == null || parsed.SearchRegion[0] != 500 || parsed.SearchRegion[3] != 900)
                    throw new Exception("Wrong SearchRegion");

                string mapped = TextPlanner.MapZoomCandidateToWindow("{\"click\":[500,500]}", new int[] { 200, 400, 600, 800 });
                if (!mapped.Contains("400") || !mapped.Contains("600"))
                    throw new Exception("Unexpected mapped candidate: " + mapped);

                // element_ref candidates pass through unchanged
                string elem = "{\"element_ref\":\"e12\"}";
                if (TextPlanner.MapZoomCandidateToWindow(elem, new int[] { 200, 400, 600, 800 }) != elem)
                    throw new Exception("element_ref candidate should not change");

                Console.WriteLine("OK");
                return 0;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine(ex.ToString());
                return 2;
            }
        }
    }
}
"""


def _png_bytes(size=(400, 300), color=(20, 120, 80)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class LocateSelfRescueTests(unittest.TestCase):
    def test_normalize_and_map_zoom_coordinates(self):
        self.assertEqual(normalize_zoom_region([10, 20, 15, 25])[2] - normalize_zoom_region([10, 20, 15, 25])[0], 120)
        self.assertEqual(normalize_zoom_region(None), [200, 200, 800, 800])
        self.assertEqual(map_zoom_point_to_window([500, 500], [200, 400, 600, 800]), [400, 600])
        self.assertEqual(map_zoom_point_to_window([0, 1000], [100, 200, 500, 600]), [100, 600])

    def test_crop_and_zoom_image_produces_larger_jpeg(self):
        src = _png_bytes((400, 300))
        jpeg, roi = crop_and_zoom_image(src, [250, 250, 750, 750], scale=2.0)
        self.assertEqual(roi, [250, 250, 750, 750])
        with Image.open(BytesIO(jpeg)) as out:
            self.assertEqual(out.format, "JPEG")
            self.assertEqual(out.size, (400, 300))

    def test_act_returns_locate_failed_for_missing_ref(self):
        controls = MagicMock()
        controls.desktop = MagicMock()
        controls.stopped = threading.Event()
        controls.paused = threading.Event()
        controls.cancelled = threading.Event()
        step = Step(controls, False)
        step.refs = {"e1": {"name": "确定", "rect": [10, 10, 60, 40]}}
        step.plan_start = 0.0
        step.phase = "planning"
        res = step.act(json.dumps({"element_ref": "missing_ref"}))
        self.assertEqual(res["state"], "locate_failed")
        self.assertEqual(res["reason"], "element_ref_missing")
        controls.desktop.click_element.assert_not_called()

    def test_zoom_observe_respects_pixels_privacy_flag(self):
        def make_step(pixels: bool, replay=False):
            controls = MagicMock()
            controls.stopped = threading.Event()
            controls.paused = threading.Event()
            controls.cancelled = threading.Event()
            controls.desktop.observer.focused_element.return_value = {"name": "OK"}
            controls.desktop.observe_window.return_value = (
                _png_bytes((400, 300)),
                {"observation": "obs-2", "rect": [0, 0, 400, 300]},
            )
            grant = MagicMock()
            grant.observation = {
                "time": 10**12,
                "element_refs": {
                    "inside": {"name": "保存", "control_type": "Button", "rect": [120, 100, 180, 130]},
                    "outside": {"name": "左上", "control_type": "Button", "rect": [0, 0, 20, 20]},
                },
            }
            controls.desktop._grant.return_value = grant
            controls.desktop._same_target.return_value = None
            step = Step(controls, pixels, replay_task_id="20261222_123456_aabbccdd" if replay else None, replay_step_index=1 if replay else 0)
            step.lease = "lease-1"
            step.window = {"hwnd": 123, "title": "Win", "process": "app.exe", "dpi": 96, "rect": [0, 0, 400, 300]}
            step.focused = step.focus()
            step.validate = lambda: None
            return step

        no_px = make_step(False).zoom_observe([200, 200, 800, 800])
        self.assertNotIn("zoom_jpeg", no_px["view"])
        self.assertEqual([c["element_ref"] for c in no_px["view"]["zoom_controls"]], ["inside"])

        with_px = make_step(True).zoom_observe([200, 200, 800, 800])
        self.assertIn("zoom_jpeg", with_px["view"])
        self.assertGreater(len(with_px["view"]["zoom_jpeg"]), 100)

        attempt_ids = set()
        for pixels in (True, False):
            step = make_step(pixels, replay=True)
            self.assertRegex(step._replay_attempt_id, r"^[a-f0-9]{16}$")
            attempt_ids.add(step._replay_attempt_id)
            step._replay_store = MagicMock()
            step._replay_store.enqueue_screenshot.return_value = "fixture-zoom"
            with patch("open_computeruse.text_step.crop_and_zoom_image", wraps=crop_and_zoom_image) as crop:
                result = step.zoom_observe([200, 200, 800, 800])
            if not pixels:
                crop.assert_not_called()
                step._replay_store.enqueue_screenshot.assert_not_called()
                self.assertNotIn("zoom_jpeg", result["view"])
                self.assertNotIn("replay_zoom_screenshot", result)
                continue
            self.assertEqual(crop.call_count, 1)
            step._replay_store.enqueue_screenshot.assert_called_once()
            saved = step._replay_store.enqueue_screenshot.call_args.args[2]
            self.assertEqual(step._replay_store.enqueue_screenshot.call_args.kwargs["attempt_id"], step._replay_attempt_id)
            self.assertEqual(saved, base64.b64decode(result["view"]["zoom_jpeg"]))
            self.assertEqual(result["replay_zoom_screenshot"], "fixture-zoom")
        self.assertEqual(len(attempt_ids), 2)

    @unittest.skipUnless(os.name == "nt" and CSC_PATH.is_file(), "Requires Windows csc.exe")
    def test_csharp_parse_locate_failed_and_map_zoom_point(self):
        framework = CSC_PATH.parent
        with TemporaryDirectory() as tmp:
            harness = Path(tmp) / "Harness.cs"
            exe = Path(tmp) / "Harness.exe"
            harness.write_text(CS_HARNESS, encoding="utf-8")
            cmd = [
                str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                "/codepage:65001", "/utf8output", f"/out:{exe}",
                f"/reference:{framework / 'System.Net.Http.dll'}",
                f"/reference:{framework / 'System.Security.dll'}",
                f"/reference:{framework / 'System.Web.Extensions.dll'}",
                str(harness),
                str(REPO_ROOT / "desktop" / "AppPaths.cs"),
                str(REPO_ROOT / "desktop" / "TextPlanner.cs"),
                str(REPO_ROOT / "desktop" / "AcpAgentClient.cs"),
                str(REPO_ROOT / "desktop" / "CandidateUnicode.cs"),
                str(REPO_ROOT / "desktop" / "DshHostClient.cs"),
            ]
            comp = subprocess.run(cmd, text=True, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(comp.returncode, 0, msg=f"csc failed: {comp.stdout}\n{comp.stderr}")
            run = subprocess.run([str(exe)], text=True, capture_output=True, encoding="utf-8", errors="replace", timeout=20)
            self.assertEqual(run.returncode, 0, msg=f"stdout={run.stdout}\nstderr={run.stderr}")
            self.assertIn("OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
