"""Offline safety gates for the explicit real-HWND benchmark harness."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import importlib.util
import io
import os
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("profile_harness",ROOT/"scripts/bench_capture_profile_hwnd.py")
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)

class HarnessTests(TestCase):
    def test_default_cli_plan_never_opens_fixture(self):
        with patch.object(h,"run") as run,patch("sys.stdout",new_callable=io.StringIO) as out:
            self.assertEqual(h.main([]),0);run.assert_not_called();self.assertIn("plan_only",out.getvalue())
    def test_handshake_and_quantiles(self):
        self.assertEqual(h.parse_ready("READY|4|9|640|360",4,(640,360)),{"status":"ready","hwnd":9})
        self.assertEqual(h.parse_ready("SKIP|1280|700",4,(1920,1080))["status"],"display_too_small")
        for line in ("READY|5|9|640|360","READY|4|0|640|360","READY|4|9|800|360","something"):
            with self.assertRaises(ValueError):h.parse_ready(line,4,(640,360))
        self.assertEqual(h.quantiles([{"x":1},{"x":2},{"x":3}]),{"x":{"n":3,"p50":2,"p95":3}})
        with self.assertRaises(ValueError):h.quantiles([{"x":"hidden"}])
    def test_capture_only_exact_verified_fixture_and_no_fallback(self):
        proc=Mock(pid=4);proc.poll.return_value=None;observer=Mock();worker=Mock()
        exe=Path.cwd()/"synthetic.exe";token="a"*32
        w={"hwnd":9,"pid":4,"title":"OCU-SYNTHETIC-"+token,"process_started":1,"thread_id":2,"class_name":"fixture","minimized":False,"owner_hwnd":None,"rect":[0,0,640,360]}
        observer.window_info.return_value=w;observer.application_image.return_value=str(exe)
        expected=h.verify_window(observer,proc,9,token,exe,(640,360))
        worker.capture.return_value=(b"mock-only",{"hwnd":9,"backend":"windows_graphics_capture","scope":"window_frame","original_width":640,"original_height":360})
        with patch("open_computeruse.image_encoding.encode_capture",return_value=(b"encoded",(640,360))):
            result=h.capture_sample(observer,worker,proc,9,token,exe,(640,360),expected)
        self.assertEqual(set(result),{"capture_ms","request_wall_ms","transport_wall_ms"})
        worker.capture.assert_called_once_with(expected,wgc=True,client_only=False)
        for changes in ({"pid":7},{"title":"other"},{"process_started":2},{"rect":[0,0,800,360]},{"minimized":True},{"owner_hwnd":8}):
            observer.window_info.return_value={**w,**changes};worker.reset_mock()
            with self.assertRaises(RuntimeError):h.capture_sample(observer,worker,proc,9,token,exe,(640,360),expected)
            worker.capture.assert_not_called()
        observer.window_info.return_value=w;observer.application_image.return_value=str(Path.cwd()/"different.exe")
        with self.assertRaises(RuntimeError):h.capture_sample(observer,worker,proc,9,token,exe,(640,360),expected)
        worker.capture.assert_not_called()
    def test_no_usable_fixture_and_legacy_build_are_inconclusive(self):
        @contextmanager
        def skipped(*args):
            yield None,None,{"status":"display_too_small","work_area":[320,200]}
        with patch.object(h.os,"name","nt"),patch.object(h.sys,"getwindowsversion",return_value=SimpleNamespace(build=26000)),patch.object(h,"fixture") as create:
            self.assertEqual(h.run(2)["reason"],"secondary_window_control_unavailable")
            create.assert_not_called()
        with (patch.object(h.sys,"getwindowsversion",return_value=SimpleNamespace(build=26100)),
              patch("open_computeruse.capture_worker.wgc_available",return_value=True),
              patch("open_computeruse.windows.enable_per_monitor_dpi"),
              patch.object(Path,"is_file",return_value=True),
              patch.object(h.subprocess,"run"),
              patch.object(h,"fixture",side_effect=skipped)):
            result=h.run(2)
        self.assertEqual(result["status"],"inconclusive")
        self.assertEqual(result["reason"],"no_fixture_fit_work_area")
        self.assertEqual(len(result["fixtures"]),3)
        with patch.object(h,"run",return_value=result),patch("sys.stdout",new_callable=io.StringIO):
            self.assertEqual(h.main(["--run-controlled-hwnd"]),2)

    def test_static_fixture_compiles_only(self):
        if os.name!="nt":self.skipTest("Windows compiler only")
        compiler=Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if not compiler.is_file():self.skipTest("Compiler unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            exe=Path(tmp)/"static-fixture.exe"
            subprocess.run([str(compiler),"/nologo","/target:exe","/r:System.Windows.Forms.dll","/r:System.Drawing.dll",f"/out:{exe}",str(ROOT/"tests/fixtures/capture_profile_window.cs")],check=True,capture_output=True,timeout=30)
            self.assertTrue(exe.is_file()) # never launch the compiled fixture.
