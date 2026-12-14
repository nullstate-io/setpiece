#!/usr/bin/env python3
"""Energy sanity checks for core/volume.c (run: python3 tests/volumes_energy.py). Exit code 0 = all pass.
 1. absorbing slab: emissive wall seen through 2 m of fog, sigma_t 0.5  ->  exp(-1)
 2. height fog: closed-form optical depth along a slanted ray
 3. white furnace, thin slab under a uniform white environment: transmitted + single-scattered radiance must match the
    analytic slab integral  exp(-tau) + int sigma e^(-sigma z) * 0.5 [E2(sigma z) + E2(sigma (H - z))] dz
 4. same slab as a .npy grid of ones (grid marching path) -> same number
"""
import json, math, os, subprocess, sys
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "volumes", "setpiece_core"))
if not os.path.exists(CORE): CORE = os.path.join(ROOT, "build", "setpiece_core")
OUT = os.path.join(ROOT, "out"); os.makedirs(OUT, exist_ok=True)

def run(name, scene, spp=64):
    scene["render"] = {"width": 24, "height": 24, "spp": spp, "max_depth": 2, "denoise": "none", "clamp": 0, "threads": 2}
    scene["output"] = {"image": os.path.join(OUT, f"volumes_e_{name}.png"), "prefix": os.path.join(OUT, f"volumes_e_{name}")}
    p = os.path.join(OUT, f"volumes_e_{name}.json"); json.dump(scene, open(p, "w"))
    r = subprocess.run([CORE, "integrate", p], capture_output=True, text=True)
    if r.returncode: print(r.stderr); raise SystemExit(1)
    b = np.load(os.path.join(OUT, f"volumes_e_{name}.beauty.npy"))
    return float(b[8:16, 8:16].mean())

def E2(x, n=4000):
    mu = (np.arange(n) + 0.5) / n
    return float(np.mean(np.exp(-x / mu)))

def slab_ref(sigma, H, n=2000):
    z = (np.arange(n) + 0.5) / n * H
    ins = sum(sigma * math.exp(-sigma * zz) * 0.5 * (E2(sigma * zz, 400) + E2(sigma * (H - zz), 400)) for zz in z) * H / n
    return math.exp(-sigma * H) + ins

fails = 0
def check(name, got, want, tol):
    global fails
    ok = abs(got - want) <= tol * max(abs(want), 1e-6)
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name}: got {got:.5f} expected {want:.5f} (tol {tol*100:.1f}%)")

cam = {"pos": [0, -6, 0.5], "target": [0, 0, 0.5], "fov": 4}
wall = {"materials": [{"name": "glow", "base": [0, 0, 0], "specular": 0, "emission": [1, 1, 1]}],
        "primitives": [{"type": "box", "pos": [0, 3, 0.5], "size": [8, 0.1, 8], "material": "glow"}],
        "env": {"type": "color", "color": [0, 0, 0]}, "camera": cam}
s = dict(wall); s["volumes"] = [{"type": "fog", "density": 0.5, "albedo": 0, "bmin": [-9, -1, -9], "bmax": [9, 1, 9]}]
check("absorbing slab exp(-1)", run("slab", s, 8), math.exp(-1), 0.005)

s = dict(wall); s["camera"] = {"pos": [0, -6, 0.0], "target": [0, 2.95, 3.0], "fov": 3}
k, sig = 0.8, 0.6   # ray from z=0 rising to the wall; fog above z_ref=0.5 falls off
s["volumes"] = [{"type": "fog", "density": sig, "albedo": 0, "height_falloff": k, "height_ref": 0.5, "bmin": [-9, -4, -9], "bmax": [9, 2, 9]}]
d = np.array([0, 8.95, 3.0]); d /= np.linalg.norm(d)
t0, t1 = 2 / d[1], 8 / d[1]; tt = np.linspace(t0, t1, 200001); zz = tt * d[2]
tau = float(np.sum(sig * np.exp(-k * np.maximum(zz - 0.5, 0))[:-1] * np.diff(tt)))
check("height fog closed form", run("height", s, 8), math.exp(-tau), 0.01)

furn = {"camera": cam, "env": {"type": "color", "color": [1, 1, 1]},
        "materials": [{"name": "k", "base": [0, 0, 0], "specular": 0}],
        "primitives": [{"type": "sphere", "pos": [0, -50, -50], "radius": 0.01, "material": "k"}]}
sigma, H = 0.25, 1.0
s = dict(furn); s["volumes"] = [{"type": "fog", "density": sigma, "albedo": 1, "g": 0, "bmin": [-400, -0.5, -400], "bmax": [400, 0.5, 400]}]
ref = slab_ref(sigma, H)
check("white furnace thin slab (fog)", run("furnace", s, 256), ref, 0.02)
s["volumes"][0]["g"] = 0.7
gv = run("furnace_g", s, 256)   # forward scattering favours the short paths out of the slab: brighter than isotropic, never > 1
ok = ref < gv <= 1.0 + 1e-3; fails += not ok
print(f"{'PASS' if ok else 'FAIL'} white furnace thin slab (g=0.7): got {gv:.5f}, must lie in ({ref:.5f}, 1]")
grid = os.path.join(OUT, "volumes_e_ones.npy"); np.save(grid, np.ones((4, 4, 4), np.float32))
s = dict(furn); s["volumes"] = [{"type": "grid", "file": grid, "density_scale": sigma, "albedo": 1, "bmin": [-400, -0.5, -400], "bmax": [400, 0.5, 400]}]
check("white furnace thin slab (grid)", run("furnace_grid", s, 256), ref, 0.02)
sys.exit(1 if fails else 0)
