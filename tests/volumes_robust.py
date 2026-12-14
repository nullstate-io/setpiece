#!/usr/bin/env python3
"""Robustness + API checks (python3 tests/volumes_robust.py): bad volume JSON must warn, never crash; every preset builds;
grid generators produce sane arrays; a render with a deliberately broken volume list still succeeds; determinism."""
import json, os, subprocess, sys, hashlib
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from setpiece import volumes as V
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "volumes", "setpiece_core"))
if not os.path.exists(CORE): CORE = os.path.join(ROOT, "build", "setpiece_core")
OUT = os.path.join(ROOT, "out"); os.makedirs(OUT, exist_ok=True)
fails = 0
def ok(cond, msg):
    global fails
    fails += not cond; print(("PASS " if cond else "FAIL ") + msg)

names = V.list_effects()
ok(len(names) >= 15 and all(isinstance(d, str) and d for d in names.values()), "list_effects has %d documented effects" % len(names))
allv = []
for n in names:
    fx = V.build_effect(n, [0, 0, 0.5], 0.5, OUT, seed=2)
    ok(fx["volumes"] and isinstance(fx["notes"], str) and json.dumps(fx), "build_effect(%s): %d volume(s), %d light(s)" % (n, len(fx["volumes"]), len(fx.get("lights", []))))
    allv += fx["volumes"]
for fn, res in ((V.plume_grid, (32, 32, 48)), (V.wisp_grid, (32, 32, 48)), (V.puff_grid, (24, 24, 24))):
    g = fn(res, seed=3)
    ok(g.dtype == np.float32 and g.shape == (res[2], res[1], res[0]) and g.min() >= 0 and 0.5 < g.max() <= 1.5 and g[0].max() == 0 and g[:, :, 0].max() == 0,
       "%s -> shape %s, max %.2f, empty border" % (fn.__name__, g.shape, g.max()))
gp = V.save_grid(os.path.join(OUT, "volumes_r_plume.npy"), V.plume_grid((32, 32, 48), seed=3))
np.save(os.path.join(OUT, "volumes_r_bad.npy"), np.ones((3, 3), np.int64))
bad = [{"type": "nonsense"}, 5, {"type": "grid", "file": "does_not_exist.npy", "bmin": [0, 0, 0], "bmax": [1, 1, 1]},
       {"type": "grid", "file": os.path.join(OUT, "volumes_r_bad.npy"), "bmin": [0, 0, 0], "bmax": [1, 1, 1]},
       {"type": "grid", "file": gp, "bmin": [0, 0, 0], "bmax": [0, 0, 0]},
       {"type": "fog", "density": -5, "albedo": [9, -1, "x"], "g": 7, "bmin": [1, 1, 1], "bmax": [-1, -1, 0], "typo_key": 1},
       {"type": "fog", "density": 1e30, "height_falloff": 1e30, "noise_amount": 5, "noise_scale": 0},
       {"type": "procedural", "shape": "banana", "size": [0, 0, 0], "resolution": 100000, "density": 3},
       {"type": "grid", "file": gp, "bmin": [-0.3, -0.3, 0], "bmax": [0.3, 0.3, 0.9], "density_scale": 20, "detail_noise": {"amount": 9, "scale": -1},
        "temperature_file": gp, "blackbody": True, "temperature_scale": 1800, "emission_strength": 2}]
scene = {"render": {"width": 64, "height": 48, "spp": 2, "max_depth": 3, "denoise": "none", "threads": 2},
         "camera": {"pos": [0, -3, 0.6], "target": [0, 0, 0.5], "fov": 35},
         "materials": [{"name": "f", "base": [0.5, 0.5, 0.5]}], "primitives": [{"type": "plane", "pos": [0, 0, 0], "size": [8, 8], "material": "f"}],
         "lights": [{"type": "spot", "pos": [-1, -1, 2], "target": [0, 0, 0.3], "power": 300}, {"type": "sun", "dir": [0.2, 0.3, -1]}, {"type": "rect", "pos": [1, -1, 1.5], "target": [0, 0, 0.4], "power": 40}],
         "env": {"type": "color", "color": [0.1, 0.1, 0.12]}, "volumes": bad,
         "output": {"image": os.path.join(OUT, "volumes_r.png"), "prefix": os.path.join(OUT, "volumes_r")}}
def render(tag):
    sc = dict(scene); sc["output"] = {"image": os.path.join(OUT, f"volumes_r{tag}.png"), "prefix": os.path.join(OUT, f"volumes_r{tag}")}
    p = os.path.join(OUT, f"volumes_r{tag}.json"); json.dump(sc, open(p, "w"))
    r = subprocess.run([CORE, "integrate", p], capture_output=True, text=True)
    b = np.load(sc["output"]["prefix"] + ".beauty.npy") if r.returncode == 0 else None
    return r, b
r, b = render("a")
ok(r.returncode == 0, "bad volume list renders without crashing (exit %d)" % r.returncode)
ok(r.stderr.count("setpiece:") >= 6, "warnings printed for bad entries (%d lines)" % r.stderr.count("setpiece:"))
ok(b is not None and np.isfinite(b).all() and b.min() >= 0, "image finite and non-negative")
r2, b2 = render("b")
ok(b is not None and b2 is not None and np.array_equal(b, b2), "deterministic: same scene + seed -> identical image")
scene["volumes"] = allv[:]                      # every preset at once (overlapping volumes)
r, b = render("c")
ok(r.returncode == 0 and b is not None and np.isfinite(b).all(), "all %d preset volumes overlapping render OK" % len(allv))
sys.exit(1 if fails else 0)
