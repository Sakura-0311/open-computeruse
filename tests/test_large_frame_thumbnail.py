"""Local synthetic coverage for the opt-in 4M-pixel transport POC."""
from contextlib import contextmanager
from io import BytesIO
import os
import random
import re
from unittest import TestCase
from unittest.mock import patch

from PIL import Image, ImageDraw, PngImagePlugin

from open_computeruse import image_encoding as enc
from open_computeruse.phase_timing import capture_profile


def png(image, **kwargs):
    with BytesIO() as out:
        image.save(out, "PNG", compress_level=3, **kwargs)
        return out.getvalue()


def patterned(size, mode="RGB", transparency=False):
    rng = random.Random(88)
    width, height = size
    if mode == "I;16":
        image = Image.frombytes(mode, size, rng.randbytes(width * height * 2))
    else:
        with Image.frombytes("RGBA", size, rng.randbytes(width * height * 4)) as rgba:
            image = rgba.convert(mode)
    with image:
        if transparency and mode in {"RGB", "P", "L"}:
            image.info["transparency"] = (1, 2, 3) if mode == "RGB" else 0
        return png(image)


def text_fixture(size):
    width, height = size
    with Image.new("RGB", size, "white") as image:
        draw = ImageDraw.Draw(image)
        for row in range(30, height-30, 18):
            for col in range(20, width-20, 14):
                if (row * 31 + col * 17) % 5:
                    draw.rectangle((col, row, col+9, row+11), fill=(20, 40, 70))
        return png(image)


def legacy_auto(data, quality, max_edge):
    """Frozen 88406856 selection oracle, independent of the new path."""
    with Image.open(BytesIO(data), formats=["PNG"]) as source:
        if max_edge is None or max(source.size) <= max_edge:
            webp = enc._encode_image(source, "webp", quality)
            if len(webp) < len(data):
                return webp, source.size, "webp"
            return data, source.size, "png"
        with source.copy() as image:
            image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            size = image.size
            webp = enc._encode_image(image, "webp", quality)
            png_data = enc._encode_image(image, "png", quality)
        if min(len(webp), len(png_data)) > len(data) and source.mode in {"RGB", "L"} and "transparency" not in source.info:
            with source.resize(size, Image.Resampling.NEAREST) as sampled:
                if sampled.getcolors(maxcolors=256) is not None:
                    with sampled.convert("P", palette=Image.Palette.ADAPTIVE, dither=Image.Dither.NONE) as indexed:
                        compact = enc._encode_image(indexed, "png", quality)
                    if len(compact) < len(png_data):
                        png_data = compact
        if len(webp) < len(png_data):
            return webp, size, "webp"
        return png_data, size, "png"


def outcome(fn, *args):
    try:
        return ("ok", fn(*args))
    except Exception as error:
        return ("error", type(error), re.sub(r"<_io.BytesIO object at 0x[0-9A-Fa-f]+>", "<_io.BytesIO object>", str(error)))


class LargeFrameThumbnailTests(TestCase):
    def assert_exact_modes(self, data, quality, edge, force_small=False):
        expected = outcome(legacy_auto, data, quality, edge)
        threshold = 1 if force_small else enc._LARGE_FRAME_PIXELS
        with patch.object(enc, "_LARGE_FRAME_PIXELS", threshold):
            for switch in ("0", "1"):
                with patch.dict(os.environ, {enc._LARGE_FRAME_ENV: switch}):
                    self.assertEqual(expected, outcome(enc.encode_capture_auto, data, quality, edge))

    def test_small_forced_path_matches_frozen_bytes_modes_and_extreme_ratios(self):
        for size in ((128, 1), (1, 128), (128, 128), (127, 69), (7, 9), (128, 17)):
            for mode in ("RGB", "RGBA", "L", "LA", "P", "1", "I;16"):
                data = patterned(size, mode, transparency=True)
                for edge in (1, 3, 32, 127, None):
                    for quality in (1, 80, 100):
                        with self.subTest(size=size, mode=mode, edge=edge, quality=quality):
                            self.assert_exact_modes(data, quality, edge, force_small=True)

    def test_4m_threshold_default_off_and_explicit_opt_in(self):
        original = PngImagePlugin.PngImageFile.copy
        for size, switch, expected_copy in (
                ((2000, 2000), None, 1), ((2000, 2000), "0", 1),
                ((2000, 2000), "true", 1), ((1999, 2000), "1", 1),
                ((2000, 2000), "1", 0), ((3840, 2160), "1", 0)):
            with Image.new("RGB", size, (30, 100, 230)) as image:
                data = png(image)
            calls = []
            def spy(obj, *args, **kwargs):
                calls.append(obj.size)
                return original(obj, *args, **kwargs)
            with self.subTest(size=size, switch=switch), patch.dict(os.environ):
                if switch is None:
                    os.environ.pop(enc._LARGE_FRAME_ENV, None)
                else:
                    os.environ[enc._LARGE_FRAME_ENV] = switch
                expected = legacy_auto(data, 80, 1280)
                with patch.object(PngImagePlugin.PngImageFile, "copy", spy):
                    actual = enc.encode_capture_auto(data, 80, 1280)
                self.assertEqual(actual, expected)
                self.assertEqual(calls.count(size), expected_copy)

    def test_4k_alpha_palette_and_index_fallback(self):
        for mode, color in (("RGBA", (230, 10, 20, 0)), ("LA", (123, 0)), ("P", 1),
                            ("RGB", (1, 2, 3)), ("L", 0)):
            with Image.new(mode, (2048, 2048), color) as image:
                if mode == "P":
                    image.putpalette([255, 255, 255, 10, 30, 140] + [0, 0, 0] * 254)
                    image.info["transparency"] = 0
                elif mode in ("L", "RGB"):
                    image.info["transparency"] = color
                self.assert_exact_modes(png(image), 80, 1280)
        data = text_fixture((2000, 2000))
        self.assert_exact_modes(data, 80, 1280)
        with patch.dict(os.environ, {enc._LARGE_FRAME_ENV: "1"}):
            actual, size, fmt = enc.encode_capture_auto(data, 80, 1280)
        with Image.open(BytesIO(actual)) as result, Image.open(BytesIO(data)) as original:
            self.assertEqual((size, fmt, result.mode), ((1280, 1280), "png", "P"))
            self.assertEqual(result.convert("RGB").tobytes(), original.resize(size, Image.Resampling.NEAREST).convert("RGB").tobytes())

    def test_4m_transparent_color_detail_and_png_metadata(self):
        rng = random.Random(24)
        with Image.frombytes("RGBA", (64, 64), rng.randbytes(64*64*4)) as tile, Image.new("RGBA", (2048, 2048)) as image:
            for y in range(0, 2048, 64):
                for x in range(0, 2048, 64):
                    image.paste(tile, (x, y))
            info = PngImagePlugin.PngInfo()
            info.add_text("fixture", "synthetic alpha color detail")
            data = png(image, dpi=(120, 120), pnginfo=info)
        self.assert_exact_modes(data, 100, 1280)

    def test_rejected_and_truncated_data_equivalent(self):
        with Image.new("RGB", (2048, 2048), "red") as image:
            data = png(image)
            out = BytesIO()
            image.save(out, "JPEG")
        for invalid in (b"", b"invalid", out.getvalue(), data[:40], data[:1000]):
            with self.subTest(length=len(invalid)):
                self.assert_exact_modes(invalid, 80, 1280)
        for edge in (0, -1):
            self.assert_exact_modes(data, 80, edge)

    def test_apng_copy_path_and_no_resize_passthrough(self):
        with Image.new("RGBA", (64, 64), "red") as first, Image.new("RGBA", (64, 64), "blue") as second:
            data = png(first, save_all=True, append_images=[second], duration=30, loop=0)
        with patch.object(enc, "_LARGE_FRAME_PIXELS", 1):
            self.assert_exact_modes(data, 80, 32, force_small=True)
            self.assert_exact_modes(data, 80, None, force_small=True)

    def test_profile_preserves_decode_boundary_and_dual_encoding(self):
        with Image.new("RGB", (2000, 2000), "blue") as image:
            data = png(image)
        expected = legacy_auto(data, 80, 1280)
        original_load = PngImagePlugin.PngImageFile.load
        original_phase = enc.capture_phase
        for enabled in ("0", "1"):
            active = []
            actual_decodes = []
            def spy_load(obj, *args, **kwargs):
                if obj.tile:
                    actual_decodes.append(tuple(active))
                return original_load(obj, *args, **kwargs)
            @contextmanager
            def spy_phase(name, *args, **kwargs):
                active.append(name)
                try:
                    with original_phase(name, *args, **kwargs):
                        yield
                finally:
                    active.pop()
            with patch.dict(os.environ, {enc._LARGE_FRAME_ENV: enabled}), capture_profile() as profile:
                with patch.object(PngImagePlugin.PngImageFile, "load", spy_load), patch.object(enc, "capture_phase", spy_phase):
                    self.assertEqual(expected, enc.encode_capture_auto(data, 80, 1280))
            self.assertTrue(actual_decodes)
            self.assertNotIn("transport_resize", actual_decodes[0])
            self.assertEqual(set(profile.milliseconds()), {"transport_resize_ms", "transport_webp_encode_ms", "transport_png_encode_ms"})

    def test_previous_dense_shortcut_regression_selects_lossless_smaller_png(self):
        rng = random.Random(42)
        with Image.new("RGB", (1536, 1536), "white") as image:
            draw = ImageDraw.Draw(image)
            for iy in range(24):
                for ix in range(24):
                    x, y = round(ix*1535/23), round(iy*1535/23)
                    draw.rectangle((x-1, y-1, x+1, y+1), fill=tuple(rng.randrange(256) for _ in range(3)))
            data = png(image)
        self.assert_exact_modes(data, 100, 384, force_small=True)
        with patch.object(enc, "_LARGE_FRAME_PIXELS", 1), patch.dict(os.environ, {enc._LARGE_FRAME_ENV: "1"}):
            out, size, fmt = enc.encode_capture_auto(data, 100, 384)
        webp, _ = enc.encode_capture(data, "webp", 100, 384)
        self.assertEqual((size, fmt), ((384, 384), "png"))
        self.assertLess(len(out), len(webp))
