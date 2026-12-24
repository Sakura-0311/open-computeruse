"""Synthetic capture/transport benchmarks only: no native HWND or screen capture."""
from io import BytesIO
import json
import struct
import sys
import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from PIL import Image
from open_computeruse.capture_worker import CaptureWorker, _decode, _response, _wgc_frame
from open_computeruse.image_encoding import encode_capture
from open_computeruse.phase_timing import capture_profile, current_capture_profile, PhaseTiming, current_timing, timed
from open_computeruse.windows import WindowsObservationError

WINDOW={"hwnd":9,"dpi":96}
META={"hwnd":9,"dpi":96,"scope":"window_frame","backend":"windows_graphics_capture"}

def png():
    with Image.new("RGB",(32,16),"orange") as image, BytesIO() as b:
        image.save(b,"PNG"); return b.getvalue()

class FakeCapture:
    def __init__(self, **kwargs):
        assert kwargs["window_hwnd"] == 9
        self.events={}
    def event(self, fn): self.events[fn.__name__]=fn; return fn
    def start(self):
        frame=SimpleNamespace(width=8,height=8,frame_buffer=memoryview(bytes([20,40,80,255])*64))
        control=SimpleNamespace(stop=lambda:None)
        t=threading.Thread(target=self.events["on_frame_arrived"],args=(frame,control))
        t.start();t.join(2);assert not t.is_alive()

class ProfileTests(TestCase):
    def test_mock_wgc_callback_cross_thread_geometry_and_identical_bytes(self):
        mod=SimpleNamespace(WindowsCapture=FakeCapture)
        geometry=([0,0,8,8],[1,1,7,7])
        with patch.dict(sys.modules,{"windows_capture":mod}), patch("open_computeruse.capture_worker.sys.getwindowsversion",return_value=SimpleNamespace(build=26100)):
            normal=_wgc_frame(9,geometry)
            with capture_profile() as p:
                profiled=_wgc_frame(9,geometry)
                self.assertEqual(normal,profiled)
                self.assertEqual(set(p.milliseconds()),{"wgc_acquisition_ms","wgc_start_to_close_ms","bgrx_conversion_ms","crop_ms","capture_resize_ms","capture_png_encode_ms"})
                self.assertTrue(all(v >= 0 for v in p.milliseconds().values()))
        self.assertIsNone(current_capture_profile.get())

    def test_framed_worker_wait_and_body_are_separate_and_profile_not_metadata(self):
        frame=png()
        profile_ns={"worker_service":2000000,"capture_png_encode":1000000}
        for enabled in (False,True):
            header={"metadata":META}
            if enabled:header["profile_ns"]=profile_ns
            payload=json.dumps(header).encode()+b"\n"+frame
            stream=BytesIO(struct.pack("!I",len(payload))+payload)
            process=SimpleNamespace(stdin=BytesIO(),stdout=stream)
            worker=CaptureWorker();worker._process=process
            with patch.object(worker,"_start"):
                if enabled:
                    with capture_profile() as p:
                        observed=worker.capture(WINDOW,wgc=True)
                        self.assertEqual(observed,(frame,META))
                        self.assertEqual(set(p.milliseconds()),{"worker_exchange_ms","ipc_request_write_ms","worker_reply_wait_ms","ipc_payload_read_ms","worker_service_ms","capture_png_encode_ms"})
                else:
                    self.assertEqual(worker.capture(WINDOW,wgc=True),(frame,META))
            request=json.loads(process.stdin.getvalue()[4:])
            self.assertEqual(request.get("profile"),True if enabled else None)

    def test_profile_request_budget_does_not_change_valid_capture(self):
        from open_computeruse.capture_worker import _INPUT_LIMIT
        frame=png()
        window={**WINDOW,"title":"x"*(_INPUT_LIMIT-100)}
        fields={"window":window,"wgc":True,"client_only":False}
        padding=_INPUT_LIMIT-len(json.dumps(fields).encode())
        window["title"]+="x"*padding
        base=json.dumps(fields).encode()
        self.assertEqual(len(base),_INPUT_LIMIT)
        self.assertGreater(len(json.dumps({**fields,"profile":True}).encode()),_INPUT_LIMIT)
        payload=json.dumps({"metadata":META}).encode()+b"\n"+frame
        for enabled in (False,True):
            process=SimpleNamespace(stdin=BytesIO(),stdout=BytesIO(struct.pack("!I",len(payload))+payload))
            worker=CaptureWorker();worker._process=process
            with patch.object(worker,"_start"):
                if enabled:
                    with capture_profile() as p:
                        self.assertEqual(worker.capture(window,wgc=True),(frame,META))
                        self.assertIn("worker_exchange_ms",p.milliseconds())
                        self.assertNotIn("worker_service_ms",p.milliseconds())
                else:
                    self.assertEqual(worker.capture(window,wgc=True),(frame,META))
            self.assertEqual(process.stdin.getvalue()[4:],base)

    def test_validated_worker_numeric_only_and_no_profile_on_normal_response(self):
        frame=png();base={"window":WINDOW,"wgc":True}
        with patch("open_computeruse.capture_worker._capture",return_value=(frame,META)):
            raw=_response(json.dumps(base).encode())
            self.assertEqual(_decode(raw,WINDOW,True,False),(frame,META))
            raw=_response(json.dumps({**base,"profile":True}).encode())
            with capture_profile() as p:
                self.assertEqual(_decode(raw,WINDOW,True,False,profile=p),(frame,META))
                self.assertIn("worker_service_ms",p.milliseconds())
            with self.assertRaises(WindowsObservationError): _decode(raw,WINDOW,True,False)
        for invalid in ({"window_title":"synthetic"},{"capture_resize":True},{"capture_resize":-1}):
            raw=json.dumps({"metadata":META,"profile_ns":invalid}).encode()+b"\n"+frame
            with capture_profile() as p:
                self.assertEqual(_decode(raw,WINDOW,True,False,profile=p),(frame,META))
                self.assertEqual(p.milliseconds(),{})

    def test_missing_profile_and_bad_sample_do_not_change_capture(self):
        frame=png();raw=json.dumps({"metadata":META}).encode()+b"\n"+frame
        with capture_profile() as p:
            self.assertEqual(_decode(raw,WINDOW,True,False,profile=p),(frame,META))
            p.record("capture_resize",-1)
            p.record("secret",1)
            self.assertEqual(p.milliseconds(),{})

    def test_transport_resize_png_and_existing_aggregate_identical(self):
        data=png();baseline=encode_capture(data,"png",80,16)
        timing=PhaseTiming();token=current_timing.set(timing)
        try:
            with capture_profile() as p:
                self.assertEqual(timed("capture_ms")(encode_capture)(data,"png",80,16),baseline)
                self.assertEqual(set(p.milliseconds()),{"transport_resize_ms","transport_png_encode_ms"})
                self.assertEqual(set(timing.milliseconds()),{"capture_ms"})
        finally:current_timing.reset(token)

    def test_profile_does_not_bypass_pin_png_limit_geometry_or_cancellation(self):
        frame=png();raw=json.dumps({"metadata":{**META,"hwnd":10},"profile_ns":{}}).encode()+b"\n"+frame
        with capture_profile() as p,self.assertRaises(WindowsObservationError):_decode(raw,WINDOW,True,False,profile=p)
        raw=json.dumps({"metadata":META,"profile_ns":{}}).encode()+b"\n"+frame
        with patch("open_computeruse.capture_worker._PNG_LIMIT",len(frame)-1),capture_profile() as p,self.assertRaises(WindowsObservationError):_decode(raw,WINDOW,True,False,profile=p)
        worker=CaptureWorker(cancelled=lambda:True)
        with patch.object(worker,"_start") as start,capture_profile(),self.assertRaises(WindowsObservationError) as err:
            worker.capture(WINDOW,wgc=True)
        start.assert_not_called();self.assertEqual(err.exception.code,"capture_cancelled")
        mod=SimpleNamespace(WindowsCapture=FakeCapture)
        with patch.dict(sys.modules,{"windows_capture":mod}),patch("open_computeruse.capture_worker.sys.getwindowsversion",return_value=SimpleNamespace(build=26100)),capture_profile(),self.assertRaises(WindowsObservationError) as err:
            _wgc_frame(9,([0,0,8,8],[0,0,9,9]))
        self.assertEqual(err.exception.code,"capture_geometry")
