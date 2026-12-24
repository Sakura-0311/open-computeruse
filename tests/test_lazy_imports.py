"""Tests for lazy loading of heavy optional dependencies (cv2, numpy, PIL, playwright)."""

from __future__ import annotations

import builtins
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from open_computeruse import browser, image_encoding, roi_diff, screen_marks, visual_anchors


def _make_png(color=(120, 140, 160), size=(48, 48)) -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(img)
    draw.rectangle((4, 4, 24, 24), fill=(255, 40, 40))
    draw.ellipse((20, 20, 42, 42), fill=(40, 255, 80))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class LazyImportTests(unittest.TestCase):
    def test_core_import_skips_heavy_dependencies(self):
        env = dict(os.environ)
        src_dir = str(Path(__file__).resolve().parents[1] / "src")
        env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        code = (
            "import sys, open_computeruse.core;"
            "heavy = [m for m in ('cv2', 'numpy', 'PIL', 'PIL.Image', 'playwright') if m in sys.modules];"
            "assert not heavy, f'unexpectedly loaded: {heavy}';"
            "print('OK')"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=15)
        self.assertEqual(res.returncode, 0, msg=res.stderr or res.stdout)
        self.assertEqual(res.stdout.strip(), "OK")

    def test_first_call_paths_work(self):
        png_a = _make_png((40, 40, 40))
        png_b = _make_png((240, 240, 240))
        encoded, size = image_encoding.encode_capture(png_a, "png", 80, 32)
        self.assertTrue(encoded.startswith(b"\x89PNG"))
        self.assertLessEqual(max(size), 32)

        self.assertTrue(roi_diff.roi_changed(png_a, png_b, (0, 0, 40, 40)))
        self.assertFalse(roi_diff.roi_changed(png_a, png_a, (0, 0, 40, 40)))
        annotated, meta = screen_marks.annotate_capture(png_a, {"width": 48, "height": 48}, [], "uia")
        self.assertTrue(annotated.startswith(b"\x89PNG"))
        self.assertEqual(meta["source"], "grid")

        sliced = visual_anchors.crop_icon_slice(png_a, 24, 24, size=24, skip_low_texture=False)
        self.assertIsNotNone(sliced)
        self.assertEqual(sliced["width"], 24)

        if visual_anchors.opencv_available():
            matched = visual_anchors.match_icon(png_a, sliced["png_bytes"], threshold=0.8)
            self.assertGreaterEqual(matched["best_score"], 0.8)

    def test_missing_dependencies_raise_friendly_errors(self):
        real_import = builtins.__import__

        def block_pkg(blocked_prefix: str):
            def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
                if name == blocked_prefix or name.startswith(blocked_prefix + "."):
                    raise ImportError(f"blocked {name}")
                return real_import(name, globals, locals, fromlist, level)
            return fake_import

        png_a = _make_png()
        with patch.object(builtins, "__import__", side_effect=block_pkg("PIL")):
            with self.assertRaises(RuntimeError) as ctx_enc:
                image_encoding.encode_capture(png_a, "png", 80, 32)
            self.assertIn("Pillow", str(ctx_enc.exception))

            with self.assertRaises(RuntimeError) as ctx_roi:
                roi_diff.roi_changed(png_a, png_a, (0, 0, 16, 16))
            self.assertIn("Pillow", str(ctx_roi.exception))

            with self.assertRaises(RuntimeError) as ctx_marks:
                screen_marks.annotate_capture(png_a, {"width": 48, "height": 48}, [], "uia")
            self.assertIn("Pillow", str(ctx_marks.exception))

            with self.assertRaises(visual_anchors.VisualAnchorError) as ctx_va:
                visual_anchors.crop_icon_slice(png_a, 24, 24, size=24)
            self.assertEqual(ctx_va.exception.code, "PILLOW_UNAVAILABLE")

        with patch.object(visual_anchors, "cv2", None):
            self.assertFalse(visual_anchors.opencv_available())
            with self.assertRaises(visual_anchors.VisualAnchorError) as ctx_cv:
                visual_anchors.match_icon(png_a, png_a)
            self.assertEqual(ctx_cv.exception.code, "VISUAL_ANCHOR_UNAVAILABLE")
            self.assertIn("OpenCV", str(ctx_cv.exception))

        with patch.object(builtins, "__import__", side_effect=block_pkg("playwright")):
            cdp = browser.CdpAttachedBrowser()
            with self.assertRaises(browser.BrowserError) as ctx_pw:
                cdp.connect("http://127.0.0.1:9222")
            self.assertEqual(ctx_pw.exception.code, "PLAYWRIGHT_UNAVAILABLE")
            self.assertIn("Playwright", str(ctx_pw.exception))


if __name__ == "__main__":
    unittest.main()
