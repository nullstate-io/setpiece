#!/usr/bin/env python3
"""Front-end unit tests that need no rendering (about 2 s):
 1. frame fit is exact and centred for every shot preset on a tall box (bust), a long thin box (rifle) and a tiny box (lens),
    for landscape, portrait and square frames;
 2. every shot x a sample of stages resolves to a core scene for a real model without warnings about unknown names;
 3. spec topics all print.
    python3 tests/frontend_fit.py
"""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from setpiece import scene as SC, shots as S, stages as ST, spec as SP

fails = []


def check(cond, msg):
    if not cond:
        fails.append(msg); print("FAIL:", msg)


def box(sx, sy, sz):
    return np.array([[x * sx / 2, y * sy / 2, z * sz] for x in (-1, 1) for y in (-1, 1) for z in (0, 1)], float)


BOXES = {"bust 0.45x0.3x0.62": box(0.45, 0.3, 0.62), "rifle 1.0x0.06x0.25": box(1.0, 0.06, 0.25), "lens 0.06x0.05x0.06": box(0.06, 0.05, 0.06)}
n = 0
for bname, P in BOXES.items():
    ext = P.max(0) - P.min(0)
    for sname, shot in S.SHOTS.items():
        v = dict(shot["view"]); v["_user"] = ()
        az = SC._azimuth(v, ext, np.array([0, -1.0, 0]))
        el = min(float(v["elevation"]), 89.99)
        for (W, H) in ((1800, 1200), (1200, 1500), (1000, 1000)):
            sensor_h = 24.0 if W >= H else 36.0
            tan_y = sensor_h / 2 / v["focal_mm"]; tan_x = tan_y * W / H
            fill = v["fill"]
            for ortho in (False, True):
                cam = SC.fit_camera(P, SC.basis(az, el), tan_x, tan_y, fill, (0, 0), ortho)
                x0, x1, y0, y1 = SC.project_bounds(P, cam, tan_x, tan_y, ortho)
                got = max((x1 - x0) / 2, (y1 - y0) / 2)
                n += 1
                check(abs(got - fill) < 2e-3, "%s / %s %dx%d ortho=%s: fill %.4f != %.2f" % (bname, sname, W, H, ortho, got, fill))
                check(abs(x0 + x1) < 2e-3 and abs(y0 + y1) < 2e-3, "%s / %s %dx%d ortho=%s: not centred %s" % (bname, sname, W, H, ortho, (x0, x1, y0, y1)))
                check(min(x0, y0) > -1.0001 and max(x1, y1) < 1.0001, "%s / %s: subject leaves the frame" % (bname, sname))
print("fit: %d camera fits checked" % n)

# offset moves the subject by the requested fraction of the frame
P = BOXES["rifle 1.0x0.06x0.25"]
cam = SC.fit_camera(P, SC.basis(35, 18), 0.2, 0.2 / 1.5, 0.6, (0.15, -0.1), False)
x0, x1, y0, y1 = SC.project_bounds(P, cam, 0.2, 0.2 / 1.5)
check(abs((x0 + x1) / 2 - 0.30) < 3e-3 and abs((y0 + y1) / 2 + 0.20) < 3e-3, "offset not honoured: %s" % ((x0 + x1) / 2,))

PISTOL = "models/samples/m1911.glb"
if os.path.isfile(PISTOL) and os.path.isfile(SC.core.core_path()):
    stages = list(ST.STAGES)
    k = 0
    for i, sname in enumerate(S.SHOTS):
        for st in (stages[i % len(stages)], stages[(i * 7 + 3) % len(stages)]):
            try:
                r = SC.resolve({"subject": PISTOL, "shot": sname, "stage": st, "quality": "draft"}, do_prepass=False)
                k += 1
                c = r["core"]
                check(c["render"]["width"] > 0 and c["models"] and c["lights"] and "pos" in c["camera"], "%s/%s: incomplete core scene" % (sname, st))
                bad = [w["code"] for w in r["warnings"] if w["code"].startswith("unknown")]
                check(not bad, "%s/%s: %s" % (sname, st, bad))
                x0, x1, y0, y1 = r["camera"]["framed_bounds_ndc"]
                if sname != "macro":
                    check(max(x1 - x0, y1 - y0) / 2 < 1.0, "%s/%s: subject overflows the frame" % (sname, st))
            except Exception as e:
                check(False, "%s/%s raised %s: %s" % (sname, st, type(e).__name__, e))
    print("resolve: %d shot x stage combinations" % k)
    # determinism
    a = SC.resolve({"subject": PISTOL, "shot": "hero", "quality": "draft"})["core"]
    b = SC.resolve({"subject": PISTOL, "shot": "hero", "quality": "draft"})["core"]
    check(a == b, "resolve is not deterministic")
import glob
for f in sorted(glob.glob(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "*"))):
    try:
        spec, base = SC.load_spec(f)
        SC.resolve(spec, base, do_prepass=False)
    except SC.SpecError as e:
        if e.payload["code"] != "model_not_found":   # the showcase models may be absent
            check(False, "example %s: %s" % (os.path.basename(f), e))
    except Exception as e:
        check(False, "example %s raised %s: %s" % (os.path.basename(f), type(e).__name__, e))
for t in SP.TOPICS:
    try:
        check(len(SP.text(t)) > 40, "spec %s is empty" % t)
    except Exception as e:
        check(False, "spec %s raised %s" % (t, e))
print("FAILED (%d)" % len(fails) if fails else "PASS")
sys.exit(1 if fails else 0)
