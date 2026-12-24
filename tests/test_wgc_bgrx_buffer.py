"""Synthetic WGC callback and buffer coverage; never imports real WindowsCapture."""
from io import BytesIO
import os
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PIL import Image
from open_computeruse import capture_worker as worker
from open_computeruse.phase_timing import capture_profile
from open_computeruse.windows import WindowsObservationError


def packed(width, height):
    return np.arange(width*height*4, dtype=np.uint8).reshape(height, width, 4)


def legacy(image_module, buf, size):
    return image_module.frombytes("RGB", size, buf.tobytes(), "raw", "BGRX")


class WgcBufferTests(TestCase):
    def test_exact_rgb_and_independent_raster_for_repeated_frames(self):
        buf = packed(17, 13)
        for readonly in (False, True):
            candidate = buf.copy()
            if readonly:
                candidate.setflags(write=False)
            calls = []
            def spy(mode, size, data, *args):
                calls.append(type(data))
                return Image.frombytes(mode, size, data, *args)
            module = SimpleNamespace(frombytes=spy)
            with worker._wgc_bgrx_image(module, candidate, (17, 13)) as actual, legacy(Image, candidate, (17, 13)) as expected:
                first_pixels = actual.tobytes()
                self.assertEqual(actual.mode, "RGB")
                self.assertEqual(first_pixels, expected.tobytes())
                self.assertEqual(first_pixels, candidate[:, :, [2, 1, 0]].tobytes())
                if not readonly:
                    candidate[:] = 77
                    self.assertEqual(actual.tobytes(), first_pixels)
                    with worker._wgc_bgrx_image(module, candidate, (17, 13)) as second:
                        self.assertNotEqual(second.tobytes(), first_pixels)
                        self.assertEqual(second.tobytes(), bytes([77])*17*13*3)
                self.assertEqual(calls, [memoryview] * (1 if readonly else 2))

    def test_padded_rows_and_other_noncontiguous_shapes_use_legacy(self):
        width, height = 17, 13
        padded = np.full((height, width*4+20), 249, dtype=np.uint8)
        padded[:, :width*4] = packed(width, height).reshape(height, width*4)
        view = padded[:, :width*4].reshape(height, width, 4)
        for buf in (view, view[:, ::-1, :], np.asfortranarray(view), view[::-1]):
            with self.subTest(strides=buf.strides):
                calls = []
                def spy(mode, size, data, *args):
                    calls.append(type(data))
                    return Image.frombytes(mode, size, data, *args)
                with worker._wgc_bgrx_image(SimpleNamespace(frombytes=spy), buf, (width,height)) as actual, legacy(Image, buf, (width,height)) as expected:
                    self.assertEqual(actual.tobytes(), expected.tobytes())
                self.assertEqual(calls, [bytes])

    def test_flat_byte_view_fast_and_incompatible_buffer_fallback(self):
        raw = packed(5, 4)
        calls = []
        def spy(mode,size,data,*args):
            calls.append(type(data))
            return Image.frombytes(mode,size,data,*args)
        class LegacyBuffer:
            def tobytes(self):
                return raw.tobytes()
        for buf, wanted in ((memoryview(raw.tobytes()), memoryview), (raw.reshape(4,20), bytes),
                            (raw.view(np.uint32), bytes), (LegacyBuffer(), bytes)):
            calls.clear()
            with worker._wgc_bgrx_image(SimpleNamespace(frombytes=spy), buf, (5,4)) as actual, legacy(Image, buf, (5,4)) as expected:
                self.assertEqual(actual.tobytes(), expected.tobytes())
            self.assertEqual(calls, [wanted])

    def test_fast_decoder_incompatibility_retries_original_bytes_and_error(self):
        buf = packed(5, 4)
        for error in (TypeError, BufferError, ValueError):
            calls = []
            def spy(mode,size,data,*args):
                calls.append(type(data))
                if isinstance(data, memoryview):
                    raise error("unsupported synthetic fast buffer")
                return Image.frombytes(mode,size,data,*args)
            with self.subTest(error=error), worker._wgc_bgrx_image(SimpleNamespace(frombytes=spy), buf, (5,4)) as actual, legacy(Image,buf,(5,4)) as expected:
                self.assertEqual(actual.tobytes(), expected.tobytes())
            self.assertEqual(calls, [memoryview, bytes])
        too_short = np.zeros((1, 1, 4), dtype=np.uint8)
        with self.assertRaises(ValueError) as expected:
            legacy(Image, too_short, (5,4))
        with self.assertRaises(ValueError) as actual:
            worker._wgc_bgrx_image(Image, too_short, (5,4))
        self.assertEqual(str(actual.exception), str(expected.exception))

    def _frame(self, buf, size, geometry=None):
        stops = []
        events = {}
        class FakeCapture:
            def __init__(self, **kwargs):
                if kwargs["window_hwnd"] != 9 or kwargs["cursor_capture"] is not False:
                    raise AssertionError("fixture changed target API")
            def event(self, handler):
                events[handler.__name__] = handler
            def start(self):
                frame = SimpleNamespace(width=size[0], height=size[1], frame_buffer=buf)
                events["on_frame_arrived"](frame, SimpleNamespace(stop=lambda:stops.append(True)))
        with patch.dict(sys.modules, {"windows_capture":SimpleNamespace(WindowsCapture=FakeCapture)}), patch.object(sys,"getwindowsversion",return_value=SimpleNamespace(build=26100)), patch.dict(os.environ,{"OCU_EXPERIMENTAL_NATIVE_PNG":"0"}):
            try:
                return worker._wgc_frame(9,geometry)
            finally:
                self.assertEqual(stops,[True])

    def test_fake_wgc_pipeline_exact_png_client_crop_and_1536_resize(self):
        # At 1600x32 the actual pre-resize path is exercised cheaply.
        buf = packed(1600,32)
        size=(1600,32)
        geometry=([0,0,1600,32],[5,2,1599,30])
        for crop in (None, geometry):
            with self.subTest(crop=crop), capture_profile() as profile:
                actual=self._frame(buf,size,crop)
            with legacy(Image,buf,size) as full:
                img=full if crop is None else full.crop((5,2,1599,30))
                try:
                    orig=img.size
                    img.thumbnail((1536,1536),Image.Resampling.LANCZOS)
                    with BytesIO() as out:
                        img.save(out,"PNG",compress_level=3)
                        expected=(out.getvalue(),img.size,orig)
                finally:
                    if img is not full:
                        img.close()
            self.assertEqual(actual,expected)
            self.assertIn("bgrx_conversion_ms",profile.milliseconds())
            self.assertEqual("crop_ms" in profile.milliseconds(),crop is not None)

    def test_geometry_size_and_blank_fail_closed_before_or_after_conversion(self):
        for size,geometry,code in (((0,8),None,"capture_blank"),
                                   ((40_000_001,1),None,"capture_blank"),
                                   ((8,8),([0,0,7,8],[0,0,4,4]),"capture_geometry")):
            with self.subTest(size=size,geometry=geometry), patch.object(worker,"_wgc_bgrx_image") as decode:
                with self.assertRaises(WindowsObservationError) as observed:
                    self._frame(None,size,geometry)
                self.assertEqual(observed.exception.code,code)
                decode.assert_not_called()
        with self.assertRaises(WindowsObservationError) as observed:
            self._frame(np.zeros((8,8,4),dtype=np.uint8),(8,8))
        self.assertEqual(observed.exception.code,"capture_blank")
