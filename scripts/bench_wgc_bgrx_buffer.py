"""Synthetic-only WGC callback + transport A/B and native validation cost.

Never imports real windows_capture, opens an HWND, reads a user frame, or
loads a native PNG DLL. Run: python -B scripts/bench_wgc_bgrx_buffer.py --reps 3
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
from PIL import Image
from io import BytesIO
from open_computeruse import capture_worker as worker
from open_computeruse import image_encoding as transport
from open_computeruse import native_png
from open_computeruse.phase_timing import capture_profile


def frozen_decode(Image, buf, size):
    return Image.frombytes("RGB", size, buf.tobytes(), "raw", "BGRX")


def synthetic_frame(width, height, padding):
    rng = np.random.default_rng(24)
    tile = rng.integers(0, 256, (64, 64, 4), dtype=np.uint8)
    data = np.zeros((height, width*4+padding), dtype=np.uint8)
    frame = data[:, :width*4].reshape(height,width,4)
    for y in range(0,height,64):
        for x in range(0,width,64):
            fy,fx=min(64,height-y),min(64,width-x)
            frame[y:y+fy,x:x+fx]=tile[:fy,:fx]
    return frame


def mock_pipeline(frame,width,height,decoder):
    events={}
    stops=[]
    class MockCapture:
        def __init__(self, **kwargs):
            assert kwargs["window_hwnd"]==9
        def event(self, handler):
            events[handler.__name__]=handler
        def start(self):
            events["on_frame_arrived"](
                SimpleNamespace(width=width,height=height,frame_buffer=frame),
                SimpleNamespace(stop=lambda:stops.append(True)),
            )
    with patch.dict(sys.modules,{"windows_capture":SimpleNamespace(WindowsCapture=MockCapture)}),          patch.object(sys,"getwindowsversion",return_value=SimpleNamespace(build=26100)),          patch.object(worker,"_wgc_bgrx_image",decoder),          patch.dict(os.environ,{"OCU_EXPERIMENTAL_NATIVE_PNG":"0","OCU_LARGE_FRAME_THUMBNAIL":"0"}),          capture_profile() as profile:
        t=perf_counter()
        captures=worker._wgc_frame(9)
        capture_ms=(perf_counter()-t)*1000
        outbound=transport.encode_capture_auto(captures[0],80,1280)
        total_ms=(perf_counter()-t)*1000
    assert stops==[True]
    return (captures,outbound),{
        "conversion_ms":profile.milliseconds()["bgrx_conversion_ms"],
        "mock_capture_ms":capture_ms,
        "mock_capture_plus_transport_ms":total_ms,
        "capture_resize_ms":profile.milliseconds()["capture_resize_ms"],
        "capture_png_encode_ms":profile.milliseconds()["capture_png_encode_ms"],
    }


def summaries(samples):
    return {key:{"p50":round(median(s[key] for s in samples),3),
                 "samples":[round(s[key],3) for s in samples]} for key in samples[0]}


def run(reps):
    report={"pillow":Image.__version__,"numpy":np.__version__,"reps":reps,
            "pipeline":[],"validator":[]}
    for width,height,pad in ((1920,1080,0),(1921,1080,60),(3840,2160,0)):
        frame=synthetic_frame(width,height,pad)
        original=frozen_decode
        optimized=worker._wgc_bgrx_image
        ref=mock_pipeline(frame,width,height,original)[0]
        assert mock_pipeline(frame,width,height,optimized)[0]==ref
        arms=[[],[]]
        for i in range(reps):
            for enabled in ([0,1] if i%2==0 else [1,0]):
                result,measures=mock_pipeline(frame,width,height,[original,optimized][enabled])
                assert result==ref
                arms[enabled].append(measures)
        report["pipeline"].append({
            "size":[width,height],"row_padding_bytes":pad,"c_contiguous":bool(frame.flags.c_contiguous),
            "capture_size":ref[0][1],"original_size":ref[0][2],
            "capture_sha256":sha256(ref[0][0]).hexdigest(),"capture_bytes":len(ref[0][0]),
            "transport_sha256":sha256(ref[1][0]).hexdigest(),"transport_bytes":len(ref[1][0]),
            "transport_format":ref[1][2],"legacy":summaries(arms[0]),"optimized":summaries(arms[1]),
        })
    for kind in ("flat","dense"):
        with Image.new("RGB",(1536,864),(12,50,120)) as im:
            if kind=="dense":
                import random
                rng=random.Random(25)
                with Image.frombytes("RGB",(128,128),rng.randbytes(128*128*3)) as tile:
                    for y in range(0,864,128):
                        for x in range(0,1536,128):
                            im.paste(tile,(x,y))
            raw=im.tobytes()
            times=[]
            # Do not execute or simulate a native encoder. The validator consumes
            # strict synthetic Pillow PNG bytes so its measured cost is real.
            with patch.dict(os.environ,{"OCU_EXPERIMENTAL_NATIVE_PNG":"0"}):
                data=native_png.encode_capture_png(im)
                assert native_png._validate_png(data,raw,*im.size,im.mode)==data
                for i in range(reps):
                    t=perf_counter()
                    encoded=native_png.encode_capture_png(im)
                    encode_ms=(perf_counter()-t)*1000
                    t=perf_counter()
                    assert native_png._validate_png(encoded,raw,*im.size,im.mode)==encoded
                    validator_ms=(perf_counter()-t)*1000
                    times.append({"pillow_png_encode_ms":encode_ms,"strict_native_validator_ms":validator_ms})
            report["validator"].append({"kind":kind,"size":im.size,"png_bytes":len(data),**summaries(times)})
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--reps",type=int,default=3)
    args=parser.parse_args()
    if not 1<=args.reps<=20:
        parser.error("reps must be 1..20")
    run(args.reps)
