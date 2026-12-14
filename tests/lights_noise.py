#!/usr/bin/env python3
"""Noise of contribution-weighted light selection vs uniform selection (SETPIECE_LIGHTS_UNIFORM=1) at equal spp.
Prints mean relative standard error per pixel and render time.   SETPIECE_CORE=build/lights/setpiece_core python3 tests/lights_noise.py"""
import json, math, os, subprocess, sys, tempfile, time
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "lights", "setpiece_core"))
from setpiece import rigs

def run(sc, uniform):
    d = tempfile.mkdtemp(prefix="setpiece_noise_"); p = os.path.join(d, "n")
    sc = json.loads(json.dumps(sc)); sc["render"].update(adaptive=0, denoise="none", threads=1, spp=16, min_spp=16, clamp=0); sc["output"] = {"image": p + ".png", "prefix": p}
    json.dump(sc, open(p + ".json", "w"))
    t = time.time(); r = subprocess.run(["nice", CORE, "integrate", p + ".json"], capture_output=True, text=True, env=dict(os.environ, SETPIECE_THREADS="1", SETPIECE_LIGHTS_UNIFORM="1" if uniform else "0"))
    if r.returncode: raise RuntimeError(r.stderr)
    b = np.load(p + ".beauty.npy") @ np.array([0.2126, 0.7152, 0.0722]); v = np.load(p + ".variance.npy")
    return float(np.sqrt(np.maximum(v, 0)).mean() / b.mean()), float(b.mean()), time.time() - t

def many_bulbs():
    lights = [{"type": "sphere", "name": "b%d" % i, "pos": [-1.75 + 0.5 * (i % 8), -1.0 + 0.5 * (i // 8), 0.25], "radius": 0.03, "power": 2.0, "color": [1, 0.8 + 0.02 * (i % 5), 0.6]} for i in range(40)]
    return {"render": {"width": 160, "height": 106}, "camera": {"pos": [0, -4.5, 2.2], "target": [0, 0, 0], "fov": 40},
            "materials": [{"name": "f", "base": [0.5] * 3, "roughness": 0.7}], "primitives": [{"type": "plane", "pos": [0, 0, 0], "size": [6, 6], "material": "f"}] +
            [{"type": "sphere", "pos": [-1.5 + 0.5 * i, 0.25 * (i % 2), 0.1], "radius": 0.1, "material": "f"} for i in range(7)],
            "lights": lights, "env": {"type": "night", "strength": 0.3}}

def trio(rig):
    v = rigs._n([0.42, -0.82, 0.38]); c = [0, 0, 0.1]; R = 0.36; dist = R / math.sin(math.radians(12)) * 1.05; r = rigs.build_rig(rig, c, R, v)
    return {"render": {"width": 160, "height": 106}, "camera": {"pos": [c[i] + v[i] * dist for i in range(3)], "target": c, "fov": 24},
            "materials": [{"name": "floor", "base": [0.1] * 3, "roughness": 0.5}, {"name": "matte", "base": [0.18] * 3, "roughness": 0.9}, {"name": "chrome", "base": [0.95] * 3, "metallic": 1, "roughness": 0.15}],
            "primitives": [{"type": "plane", "pos": [0, 0, 0], "size": [12, 12], "material": "floor"}, {"type": "sphere", "pos": [-0.12, 0, 0.1], "radius": 0.1, "material": "matte"},
                           {"type": "sphere", "pos": [0.12, 0, 0.1], "radius": 0.1, "material": "chrome"}], "lights": r["lights"], "env": r["env"]}

for name, sc in (("40 small bulbs + night env", many_bulbs()), ("product_dark rig", trio("product_dark")), ("museum_spot rig", trio("museum_spot")), ("three_point rig", trio("three_point"))):
    nu, mu, tu = run(sc, True); nw, mw, tw = run(sc, False)
    print("%-28s uniform: noise %.3f mean %.4f %.1fs | weighted: noise %.3f mean %.4f %.1fs | noise ratio %.2fx (= %.1fx fewer samples)" % (name, nu, mu, tu, nw, mw, tw, nu / nw, (nu / nw) ** 2), flush=True)
