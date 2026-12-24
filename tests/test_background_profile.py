"""No UIA, screen, native process launch, or input: mocked worker protocol only."""
from io import BytesIO
import json
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from open_computeruse import background_worker as bw, capture_worker as cw
from open_computeruse.phase_timing import capture_profile, current_capture_profile
from open_computeruse.windows import WindowsObservationError


class FakePipe(BytesIO):
    def __init__(self, event):
        super().__init__();self.event=event;self.writes=[]
    def write(self,value):
        self.writes.append(value)
        if value==bw._COMMIT:self.event.set()
        return super().write(value)


class FakeReply(BytesIO):
    def __init__(self,body,event,click=False):
        super().__init__((bw._READY if click else b"")+body);self.event=event;self.click=click
    def read(self,n=-1):
        if self.click and not self.event.wait(1):raise OSError("synthetic no commit")
        return super().read(n)


class ProfileTests(TestCase):
    def request(self, operation, envelope, *, commit=None, cancelled=None):
        event=Event();click=operation=="foreground_click"
        pipe=FakePipe(event);reply=FakeReply(json.dumps(envelope).encode(),event,click)
        process=Mock(pid=9,returncode=0,stdin=pipe,stdout=reply)
        process.poll.side_effect=lambda:0 if (not click or event.is_set()) else None
        job=Mock();job.terminate.side_effect=event.set;job.wait_for_exit.return_value=True
        with patch.object(bw,"start_python_worker",return_value=process) as start,patch.object(bw,"WorkerJob",return_value=job):
            result=bw.request_background(operation,{},cancelled,commit=commit)
            return result,start.call_args.args,pipe.writes,job

    def test_default_and_profiled_read_same_response_no_new_handshake(self):
        base={"result":{"elements":[]}}
        result,args,writes,job=self.request("inspect",base)
        self.assertEqual(result,base["result"]);self.assertEqual(args,("open_computeruse.background_worker",));job.stop.assert_called_once()
        measured={**base,"profile_ns":{"background_child_init":1000000,"background_child_provider":2000000}}
        with capture_profile() as p:
            result,args,new_writes,job=self.request("inspect",measured)
            self.assertEqual(result,base["result"]);self.assertEqual(writes,new_writes)
            self.assertEqual(args,("open_computeruse.background_worker","--profile"))
            self.assertEqual(p.milliseconds()["background_child_provider_ms"],2)
            self.assertTrue({"background_start_ms","background_request_write_ms","background_reply_wait_ms","background_retire_ms"}<=set(p.milliseconds()))
            self.assertNotIn("background_ready_wait_ms",p.milliseconds());job.stop.assert_called_once()
        self.assertIsNone(current_capture_profile.get())
        for sample in ({"title":"fixture"},{"background_child_provider":True},{"background_child_provider":-1}):
            with capture_profile() as p:
                self.assertEqual(self.request("inspect",{**base,"profile_ns":sample})[0],base["result"])
                self.assertNotIn("background_child_provider_ms",p.milliseconds())
        with self.assertRaises(bw.BackgroundError):self.request("inspect",measured)

    def test_foreground_commit_exactly_once_and_pre_cancel_still_denied(self):
        calls=[]
        def commit(send):calls.append(1);send()
        with capture_profile() as p:
            result,args,writes,job=self.request("foreground_click",{"result":{"delivered":True}},commit=commit)
            self.assertEqual(result,{"delivered":True});self.assertEqual(calls,[1]);self.assertEqual(writes.count(bw._COMMIT),1)
            self.assertTrue({"background_ready_wait_ms","background_commit_gate_ms","background_retire_ms"}<=set(p.milliseconds()))
        with capture_profile(),patch.object(bw,"start_python_worker") as start,self.assertRaises(bw.BackgroundError):
            bw.request_background("foreground_click",{},cancelled=lambda:True,commit=commit)
        start.assert_not_called();self.assertEqual(calls,[1])

    def test_optional_measurements_never_use_response_budget(self):
        # Same valid baseline near the response boundary, profile header omitted.
        response={"result":{"text":"x"*60}};bound=len(bw._encode(response))
        output=BytesIO();fake_in=SimpleNamespace(buffer=BytesIO(b"{}"));fake_out=SimpleNamespace(buffer=output)
        with patch.object(bw,"_RESPONSE_LIMIT",bound),patch.object(bw,"_child_request",return_value=response),patch("open_computeruse.windows.enable_per_monitor_dpi"),patch.object(bw.sys,"stdin",fake_in),patch.object(bw.sys,"stdout",fake_out),capture_profile():
            self.assertEqual(bw._main(),0)
        self.assertEqual(output.getvalue(),bw._encode(response))

    def test_wgc_protection_before_after_and_failed_post_never_returns(self):
        expected={"hwnd":9};payload=json.dumps({"window":expected,"wgc":True,"client_only":False}).encode()
        observer=Mock();observer._capture_target.return_value=expected;observer._wgc_metadata.return_value={"fixture":True}
        with patch("open_computeruse.windows.WindowsObserver",return_value=observer),patch("open_computeruse.windows._extended_frame_bounds",return_value=[0,0,5,5]),patch.object(cw,"_wgc_frame",return_value=(b"fixture",(5,5),(5,5))) as frame:
            with capture_profile() as p:
                self.assertEqual(cw._capture(payload),(b"fixture",{"fixture":True}))
                self.assertEqual(observer._verify_wgc_protection.call_count,2)
                self.assertTrue({"wgc_protection_pre_ms","wgc_protection_post_ms"}<=set(p.milliseconds()))
            observer._verify_wgc_protection.reset_mock();frame.reset_mock()
            observer._verify_wgc_protection.side_effect=[None,WindowsObservationError("sensitive_window","protected fixture")]
            with capture_profile(),self.assertRaises(WindowsObservationError):cw._capture(payload)
            frame.assert_called_once();self.assertEqual(observer._verify_wgc_protection.call_count,2)
            observer._verify_wgc_protection.reset_mock();frame.reset_mock()
            observer._verify_wgc_protection.side_effect=WindowsObservationError("sensitive_window","protected fixture")
            with capture_profile(),self.assertRaises(WindowsObservationError):cw._capture(payload)
            frame.assert_not_called();self.assertEqual(observer._verify_wgc_protection.call_count,1)

    def test_post_commit_exception_remains_unknown_and_fallback_keeps_protection(self):
        def fail_after_send(send):send();raise RuntimeError("synthetic interruption")
        with capture_profile(),self.assertRaises(bw.BackgroundError) as caught:
            self.request("foreground_click",{"result":{"delivered":True}},commit=fail_after_send)
        self.assertEqual(caught.exception.code,"action_outcome_unknown")
        expected={"hwnd":9};payload=json.dumps({"window":expected,"wgc":True,"client_only":True}).encode()
        observer=Mock();observer._target.return_value=expected;observer._screenshot_native.return_value=(b"fixture",{"fixture":True})
        with patch("open_computeruse.windows.WindowsObserver",return_value=observer),patch("open_computeruse.windows._extended_frame_bounds",return_value=[0,0,5,5]),patch("open_computeruse.windows._client_bounds",return_value=[0,0,5,5]),patch.object(cw,"_wgc_frame",side_effect=WindowsObservationError("capture_geometry","fixture")):
            with capture_profile() as p:
                self.assertEqual(cw._capture(payload),(b"fixture",{"fixture":True,"capture_fallback":"capture_geometry"}))
                self.assertEqual(observer._verify_wgc_protection.call_count,2)
                self.assertTrue({"wgc_protection_pre_ms","wgc_protection_post_ms"}<=set(p.milliseconds()))
            observer._verify_wgc_protection.reset_mock();observer._screenshot_native.reset_mock()
            observer._verify_wgc_protection.side_effect=[None,WindowsObservationError("sensitive_window","fixture")]
            with capture_profile(),self.assertRaises(WindowsObservationError):cw._capture(payload)
            observer._screenshot_native.assert_called_once();self.assertEqual(observer._verify_wgc_protection.call_count,2)
