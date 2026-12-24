"""Offline 4.0 ROI/UIA/AX benchmark. Default is correctness only.

Optional --benchmark, after other release tests are idle, prints timing distributions.
No real capture, windows, COM, browser, credentials, network, model or agent calls.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from io import BytesIO
import json
import math
from pathlib import Path
import platform
import random
import statistics
import sys
import time

from PIL import Image, ImageChops, __version__ as pillow_version

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from open_computeruse.roi_diff import _crop_gray, _small_png_roi, roi_changed, no_visual_change
from open_computeruse.uia_dsl import UIADeltaCache


def _legacy_roi(before, after, roi, *, diff_threshold=24, changed_pixel_ratio=.02):
    """Frozen b4219b7 algorithm, used as independent A/B oracle."""
    left, top, right, bottom = roi
    if right <= left or bottom <= top:
        return True
    with Image.open(BytesIO(before)) as a, Image.open(BytesIO(after)) as b:
        if a.size != b.size:
            return True
        with a.convert("L") as ag, b.convert("L") as bg:
            with ag.crop(roi) as ac, bg.crop(roi) as bc:
                with ImageChops.difference(ac, bc) as diff:
                    histogram = diff.histogram()
    total = (right-left)*(bottom-top)
    if total <= 0:
        return True
    changed = sum(n for level, n in enumerate(histogram) if level > diff_threshold)
    return changed / total >= changed_pixel_ratio


def _png(mode, size, seed, *, transparency=False):
    rng = random.Random(seed)
    count = size[0]*size[1]
    with Image.new(mode, size) as image:
        if mode == "P":
            image.putpalette([rng.randrange(256) for _ in range(768)])
        bands = len(image.getbands())
        if mode == "1":
            pixels = [rng.randrange(2)*255 for _ in range(count)]
        elif mode == "I;16":
            pixels = [rng.randrange(65536) for _ in range(count)]
        elif bands == 1:
            pixels = [rng.randrange(256) for _ in range(count)]
        else:
            pixels = [tuple(rng.randrange(256) for _ in range(bands)) for _ in range(count)]
        image.putdata(pixels)
        kwargs = {}
        if transparency:
            kwargs["transparency"] = bytes(range(256)) if mode == "P" else (0, 0, 0) if mode == "RGB" else 0
        out = BytesIO()
        image.save(out, "PNG", **kwargs)
        return out.getvalue()


def _capture_pair_for_bench(size):
    # Deterministic flat UI-like image with a bounded changed region. Fixture creation is outside timing.
    def make(color):
        with Image.new("RGB", size, (25, 55, 90)) as im:
            im.paste(color, (64,64,96,96))
            out = BytesIO(); im.save(out,"PNG",compress_level=3); return out.getvalue()
    return make((15,15,15)), make((235,235,235))


def validate_roi():
    cases = 0
    size = (23, 17)
    rois = [(2,3,8,9), (0,0,1,1), (19,14,23,17), (0,0,23,17),
            (0,0,23,4), (-2,-2,3,3), (21,15,25,21), (-6,-6,-2,-2),
            (1,1,1,1), (8,6,7,5), (1.2,2.8,7.1,8.4)]
    fixtures = [(mode,t) for mode in ("RGB","RGBA","P","L","LA","1","I;16")
                for t in ((False, True) if mode in {"P","RGB","L"} else (False,))]
    for mode, transparency in fixtures:
        a = _png(mode,size,42,transparency=transparency)
        b = _png(mode,size,47,transparency=transparency)
        # Prove grayscale pixel equality, not just coincidentally equal booleans.
        for blob in (a,b):
            for roi in rois[:8]:
                with Image.open(BytesIO(blob)) as im, im.convert("L") as gray, gray.crop(roi) as expected:
                    if _small_png_roi(im,roi):
                        with _crop_gray(im,roi) as actual:
                            assert actual.tobytes() == expected.tobytes() and actual.size == expected.size, (mode,roi)
                    elif roi in rois[:3] and mode != "I;16":
                        raise AssertionError(("expected fast path",mode,roi))
        for roi in rois:
            for threshold, ratio in ((0,0),(24,.02),(255,.01),(24,1),(127,.5)):
                for other in (b,a):
                    kw = dict(diff_threshold=threshold,changed_pixel_ratio=ratio)
                    expected = _legacy_roi(a,other,roi,**kw)
                    assert roi_changed(a,other,roi,**kw) == expected, (mode,roi,kw)
                    assert no_visual_change(a,other,roi,**kw) == (not expected), (mode,roi,kw)
                    cases += 1
        assert roi_changed(a,_png(mode,(24,17),42,transparency=transparency),(0,0,1,1))
    # Mixed grayscale/RGB/alpha/palette source modes must retain the same result.
    for a_mode,b_mode in (("RGB","RGBA"),("P","RGB"),("L","I;16"),("LA","L")):
        a=_png(a_mode,size,17); b=_png(b_mode,size,18)
        for roi in rois:
            assert roi_changed(a,b,roi)==_legacy_roi(a,b,roi)
            cases+=1
    # Concrete counterexample: palette index zero is red, while gray crop pads black.
    with Image.new("P",(8,8),0) as pal:
        pal.putpalette([255,0,0]+[0]*765)
        out=BytesIO();pal.save(out,"PNG")
    with Image.open(BytesIO(out.getvalue())) as pal, pal.convert("L") as gray, gray.crop((-1,0,2,2)) as old, _crop_gray(pal,(-1,0,2,2)) as naive:
        assert old.tobytes()!=naive.tobytes()
        assert not _small_png_roi(pal,(-1,0,2,2))
    # Explicit threshold / ratio equality: level > threshold, ratio >= criterion.
    def solid(values):
        with Image.new("L",(8,8)) as im:
            im.putdata(values); out=BytesIO(); im.save(out,"PNG"); return out.getvalue()
    a=solid([0]*64)
    b=solid([24,25]+[0]*62)
    assert not roi_changed(a,b,(0,0,2,2),diff_threshold=24,changed_pixel_ratio=.30)
    assert roi_changed(a,b,(0,0,2,2),diff_threshold=24,changed_pixel_ratio=.25)
    assert not roi_changed(a,b,(0,0,2,2),diff_threshold=25,changed_pixel_ratio=.25)
    # Invalid bytes still raise the legacy error type; degenerate never decodes.
    for invalid in (b"not an image", a[:45]):
        def raised(call):
            try: return ("value",call(a,invalid,(0,0,2,2)))
            except Exception as exc: return ("error", type(exc).__name__)
        assert raised(roi_changed)==raised(_legacy_roi)
        assert roi_changed(invalid,invalid,(0,0,0,0))
    return cases


def _uia_input():
    elements = [
        {"control_type":"Button","runtime_id":[1,1],"name":"  保存|\n🪶  ","rect":[0,0,5,5]},
        {"control_type":"Edit","runtime_id":[1,2],"name":"Search","value":"a|b\r\n字","focused":True,"rect":[3,5,4,6]},
        {"control_type":"AXSecureTextField","name":"Secret","automation_id":"pw","value":"FIXTURE_SECRET","rect":[5,0,9,2]},
        {"control_type":"Pane","name":""},
        {"control_type":"Button","name":"hidden","offscreen":True},
        {"control_type":"Text","name":"x"*79+"🪶Z","rect":[-3,-5,0,0]},
    ]
    return {"window":{"hwnd":7,"title":" 窗|口 ","process":"fake.exe"},"elements":elements}


def _gold(mode,dsl,n,unchanged=False):
    return {"mode":mode,"dsl":dsl,"node_count":n,"unchanged":unchanged}


def validate_dsl():
    from open_computeruse.core import Controls
    cache=UIADeltaCache(); acc=_uia_input()
    # Manually authored Unicode / banker's rounding / password-redaction golden.
    head="WIN:窗/口|fake.exe|FOCUS:e2"
    lines=["e1|btn|保存/ 🪶|2,2","e2|inp|Search|4,6|focused,val=a/b  字",
           "e3|inp|Secret|7,1|val=[REDACTED]","e4|txt|"+"x"*79+"…|-2,-2"]
    initial=_gold("full","\n".join([head,*lines]),4)
    assert cache.encode("a",acc)==initial
    assert cache.encode("a",acc)==_gold("delta",head+"\nUIA_DELTA: UNCHANGED (nodes=4)",4,True)
    # Change in password value cannot enter the output or force a value delta.
    changed=deepcopy(acc); changed["elements"][2]["value"]="OTHER_FIXTURE_SECRET"
    assert cache.encode("a",changed)==_gold("delta",head+"\nUIA_DELTA: UNCHANGED (nodes=4)",4,True)
    changed["elements"][1]["value"]="中文"
    assert cache.encode("a",changed)==_gold("delta",head+"\n~e2|inp|Search|4,6|focused,val=中文",4)
    # Delete/add references plus preserved stable mapping; 2/4 changes <=70%.
    changed["elements"][0]={"control_type":"Button","runtime_id":[2],"name":"new"}
    assert cache.encode("a",changed)==_gold("delta",head+"\n+e5|btn|new|0,0\n-e1",4)
    changed["elements"][0]=deepcopy(acc["elements"][0])
    assert cache.encode("a",changed)==_gold("delta",head+"\n+"+lines[0]+"\n-e5",4)
    assert cache.encode("b",acc)==initial
    cache.clear_lease("a"); assert cache.encode("a",acc)==initial
    switched=deepcopy(acc); switched["window"]["hwnd"]=8
    assert cache.encode("a",switched)==initial
    cache.clear_leases(["a","b"]); assert cache.encode("b",acc)==initial
    # Bloat guard and exact threshold 70%: 7 changed of 10 is delta, 8 is full.
    f={"window":{"hwnd":9,"title":"fixture"},"elements":[{"control_type":"Button","runtime_id":[i],"name":str(i)} for i in range(10)]}
    cache.encode("bulk",f); f7=deepcopy(f)
    for e in f7["elements"][:7]: e["name"]="changed"
    assert cache.encode("bulk",f7)["mode"]=="delta"
    f8=deepcopy(f7)
    for e in f8["elements"][:8]: e["name"]="again"
    assert cache.encode("bulk",f8)["mode"]=="full"
    assert cache.encode("bulk",f8,full_tree=True)["mode"]=="full"
    # Browser AX formatting uses sequential presentation refs, not action authority.
    snap={"title":" 页|面 ","url":"https://fixture.invalid/","elements":[
        {"role":"textbox","name":"口令|\n🪶","password":True,"value":"FIXTURE_SECRET","element_ref":"actual-e987"},
        {"role":"heading","name":"说明"}],"accessibility_tree":"  line 1\n\n  line 2"}
    assert Controls._format_browser_dom_dsl(snap)==(
        "PAGE:页/面|https://fixture.invalid/\nb1|inp|口令/ 🪶|[REDACTED]\nb2|el|说明\n---\nline 1\nline 2",1,"line 1\nline 2")
    assert Controls._format_browser_dom_dsl(snap,max_text_chars=6)[2]=="line …"
    flags={"window":{"hwnd":55},"elements":[{"control_type":"Edit","runtime_id":[1],"password":True,"value":"secret1"},
               {"control_type":"Edit","runtime_id":[2],"is_password":True,"value":"secret2"}]}
    assert cache.encode("flags",flags)==_gold("full","WIN:||FOCUS:-\ne1|inp||0,0|val=[REDACTED]\ne2|inp||0,0|val=[REDACTED]",2)
    return 16


def _summarize(values):
    """Nearest-rank p95/p99 match the controlled HWND harness."""
    values=sorted(values)
    if not values:
        raise ValueError("No timing samples")
    def nearest_rank(p): return values[math.ceil(p*len(values))-1]
    return {"median_ms":statistics.median(values),"p95_ms":nearest_rank(.95),"p99_ms":nearest_rank(.99)}


def _timings(function, count):
    wall=[]; cpu=[]
    for _ in range(count):
        start=time.perf_counter_ns(); c=time.process_time_ns(); function()
        cpu.append((time.process_time_ns()-c)/1e6); wall.append((time.perf_counter_ns()-start)/1e6)
    return {"wall":_summarize(wall),"cpu":_summarize(cpu),"samples":count}


def benchmark(samples):
    from open_computeruse.core import Controls
    results={"platform":platform.platform(),"pillow":pillow_version,"python":platform.python_version(),"roi":{},"uia":{},"ax":{}}
    for size in ((1280,720),(1920,1080),(3840,2160)):
        a,b=_capture_pair_for_bench(size); roi=(64,64,112,112)
        funcs={"legacy":lambda:_legacy_roi(a,b,roi),"candidate":lambda:roi_changed(a,b,roi)}
        # Interleave randomized paired samples to reduce phase/thermal drift.
        paired={key:{"wall":[],"cpu":[]} for key in funcs}; rng=random.Random(404)
        for fn in funcs.values(): fn()
        for _ in range(samples):
            keys=list(funcs);rng.shuffle(keys)
            for key in keys:
                t=time.perf_counter_ns();c=time.process_time_ns();funcs[key]()
                paired[key]["cpu"].append((time.process_time_ns()-c)/1e6); paired[key]["wall"].append((time.perf_counter_ns()-t)/1e6)
        results["roi"][str(size)]={k:{"samples":samples,**{metric:_summarize(values) for metric,values in m.items()}} for k,m in paired.items()}
    for n in (20,100,500):
        f={"window":{"hwnd":1,"title":"fixture"},"elements":[{"control_type":"Button","runtime_id":[i],"name":f"Node {i} 🪶","rect":[i,2,i+10,10]} for i in range(n)]}
        cache=UIADeltaCache();cache.encode("fixture",f)
        changed=deepcopy(f); changed["elements"][0]["name"]="changed"
        def delta(): cache.encode("fixture",changed);cache.encode("fixture",f)
        results["uia"][str(n)]={"full":_timings(lambda:UIADeltaCache().encode("fixture",f),samples),"unchanged":_timings(lambda:cache.encode("fixture",f),samples),"delta_pair":_timings(delta,samples)}
        snap={"title":"fixture","elements":[{"role":"button","name":f"Node {i} 🪶"} for i in range(n)]}
        results["ax"][str(n)]=_timings(lambda:Controls._format_browser_dom_dsl(snap),samples)
    return results


if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--benchmark",action="store_true");parser.add_argument("--samples",type=int,default=30)
    args=parser.parse_args(); assert 10<=args.samples<=500
    print(json.dumps({"roi_boolean_cases":validate_roi(),"dsl_checks":validate_dsl(),"correctness":"PASS"},ensure_ascii=False))
    if args.benchmark: print(json.dumps(benchmark(args.samples),indent=2))
