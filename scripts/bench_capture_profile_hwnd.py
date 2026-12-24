"""Controlled synthetic HWND benchmark. Default plan-only; explicit opt-in required."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import queue
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time

ROOT=Path(__file__).resolve().parents[1]
SIZES=((640,360),(1280,720),(1920,1080))
MODES=("warm","cold")


def quantiles(rows):
    grouped=defaultdict(list)
    for row in rows:
        for key,value in row.items():
            if type(value) not in (int,float) or not math.isfinite(value) or value<0:
                raise ValueError("Non-numeric timing")
            grouped[key].append(value)
    def q(values,p):
        ordered=sorted(values);return ordered[max(0,math.ceil(p*len(ordered))-1)]
    return {key:{"n":len(vals),"p50":q(vals,.5),"p95":q(vals,.95)} for key,vals in sorted(grouped.items())}


def parse_ready(line,pid,size):
    if re.fullmatch(r"SKIP\|[0-9]+\|[0-9]+",line):
        return {"status":"display_too_small","work_area":[int(x) for x in line.split("|")[1:]]}
    m=re.fullmatch(r"READY\|([0-9]+)\|([0-9]+)\|([0-9]+)\|([0-9]+)",line)
    if not m:raise ValueError("Invalid fixture handshake")
    owner,hwnd,w,h=map(int,m.groups())
    if owner != pid or hwnd <= 0 or (w,h)!=size:raise ValueError("Fixture handshake identity mismatch")
    return {"status":"ready","hwnd":hwnd}


def verify_window(observer,process,hwnd,token,exe,size,expected=None):
    if process.poll() is not None:raise RuntimeError("Fixture exited")
    window=observer.window_info(hwnd)
    if (not isinstance(window,dict) or window.get("hwnd")!=hwnd or window.get("pid")!=process.pid
            or window.get("title")!="OCU-SYNTHETIC-"+token or not window.get("process_started")
            or not window.get("thread_id") or not window.get("class_name") or window.get("minimized") is not False
            or window.get("owner_hwnd") not in (None,0) or not isinstance(window.get("rect"),list) or len(window["rect"])!=4):
        raise RuntimeError("Fixture window identity mismatch")
    left,top,right,bottom=window["rect"]
    if (right-left,bottom-top)!=size:raise RuntimeError("Fixture geometry mismatch")
    image=observer.application_image(window)
    if not image or os.path.normcase(os.path.abspath(image))!=os.path.normcase(os.path.abspath(exe)):
        raise RuntimeError("Fixture executable identity mismatch")
    if expected is not None and window!=expected:raise RuntimeError("Fixture window changed")
    return window


@contextmanager
def fixture(exe,size):
    token=secrets.token_hex(16)
    process=subprocess.Popen([str(exe),str(size[0]),str(size[1]),token],stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding="ascii")
    lines=queue.Queue()
    reader=threading.Thread(target=lambda:lines.put(process.stdout.readline()),daemon=True);reader.start()
    try:
        try:line=lines.get(timeout=10).strip()
        except queue.Empty:raise RuntimeError("Fixture start timed out") from None
        yield process,token,parse_ready(line,process.pid,size)
    finally:
        if process.stdin:
            process.stdin.close() # EOF is the fixture's sole control message, not injected input.
        try:process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill();process.wait(timeout=5)
        if process.stdout:process.stdout.close()
        reader.join(timeout=1)


def capture_sample(observer,worker,process,hwnd,token,exe,size,expected):
    from open_computeruse.phase_timing import capture_profile, PhaseTiming, current_timing, timed
    from open_computeruse.image_encoding import encode_capture
    # Verify exact process/title/executable/geometry, then hand the complete
    # prior immutable snapshot to worker, which verifies it again before capture.
    verify_window(observer,process,hwnd,token,exe,size,expected)
    timing=PhaseTiming();timing_token=current_timing.set(timing)
    try:
        with capture_profile() as profile:
            started=time.perf_counter_ns()
            data,meta=timed("capture_ms")(worker.capture)(expected,wgc=True,client_only=False)
            wall=(time.perf_counter_ns()-started)/1e6
            if (meta.get("hwnd")!=hwnd or meta.get("backend")!="windows_graphics_capture" or meta.get("scope")!="window_frame"
                    or (meta.get("original_width"),meta.get("original_height"))!=size):
                raise RuntimeError("Captured frame identity/geometry mismatch")
            verify_window(observer,process,hwnd,token,exe,size,expected)
            started=time.perf_counter_ns()
            encoded,_=encode_capture(data,"png",80,1280)
            transport_wall=(time.perf_counter_ns()-started)/1e6
            del data,encoded # never persist, hash, print or provide pixels to downstream service.
            return {**timing.milliseconds(),**profile.milliseconds(),"request_wall_ms":round(wall,3),
                    "transport_wall_ms":round(transport_wall,3)}
    finally:current_timing.reset(timing_token)


def run(samples):
    if os.name!="nt":raise RuntimeError("Windows only")
    # The benchmark promises a fixture-only frame. Earlier WGC API versions
    # cannot explicitly disable capture of secondary windows. Do not change
    # production WGC compatibility; restrict this controlled benchmark only.
    if sys.getwindowsversion().build < 26100:
        return {"status":"inconclusive","reason":"secondary_window_control_unavailable","fixtures":[]}
    # Imported only after the explicit command-line opt-in.
    from open_computeruse.windows import WindowsObserver,enable_per_monitor_dpi
    from open_computeruse.capture_worker import CaptureWorker,wgc_available
    if not wgc_available():raise RuntimeError("WGC unavailable; no fallback is permitted")
    enable_per_monitor_dpi() # Process coordinate mode only, never a system setting.
    compiler=Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not compiler.is_file():raise RuntimeError("C# compiler unavailable")
    result={"status":"completed","samples_per_group":samples,"fixtures":[]}
    with tempfile.TemporaryDirectory(prefix="ocu-hwnd-profile-") as folder:
        exe=Path(folder)/"OCUSyntheticProfile.exe"
        subprocess.run([str(compiler),"/nologo","/target:exe","/r:System.Windows.Forms.dll","/r:System.Drawing.dll",f"/out:{exe}",str(ROOT/"tests/fixtures/capture_profile_window.cs")],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
        for size in SIZES:
            with fixture(exe,size) as (proc,token,handshake):
                report={"requested_size":list(size),"status":handshake["status"]};result["fixtures"].append(report)
                if handshake["status"]!="ready":
                    report["work_area"]=handshake["work_area"];continue
                hwnd=handshake["hwnd"];observer=WindowsObserver()
                try:
                    expected=verify_window(observer,proc,hwnd,token,exe,size)
                    report["groups"]={}
                    for mode in MODES:
                        rows=[]
                        if mode=="warm":
                            worker=CaptureWorker()
                            try:
                                worker.warm()
                                capture_sample(observer,worker,proc,hwnd,token,exe,size,expected) # discard warm-up
                                for _ in range(samples):rows.append(capture_sample(observer,worker,proc,hwnd,token,exe,size,expected))
                            finally:worker.close()
                        else:
                            for _ in range(samples):
                                worker=CaptureWorker()
                                try:rows.append(capture_sample(observer,worker,proc,hwnd,token,exe,size,expected))
                                finally:worker.close()
                        report["groups"][mode]={"sample_count":len(rows),"duration_ms":quantiles(rows)}
                finally:observer.capture_worker.close();observer.close_ocr();observer.close_template_worker()
    if not any(fixture_report["status"]=="ready" for fixture_report in result["fixtures"]):
        result["status"]="inconclusive"
        result["reason"]="no_fixture_fit_work_area"
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-controlled-hwnd",action="store_true",help="Explicitly create and capture only the private synthetic HWND")
    parser.add_argument("--samples",type=int,default=8)
    args=parser.parse_args(argv)
    if not 2<=args.samples<=20:parser.error("samples must be 2..20")
    if not args.run_controlled_hwnd:
        print(json.dumps({"status":"plan_only","sizes":SIZES,"modes":MODES,"samples_per_group":args.samples}));return 0
    try:report=run(args.samples)
    except Exception:
        print(json.dumps({"status":"aborted_fail_closed","reason":"fixture, capture, or cleanup validation failed"}));return 1
    print(json.dumps(report,indent=2,sort_keys=True));return 0 if report["status"]=="completed" else 2

if __name__=="__main__":raise SystemExit(main())
