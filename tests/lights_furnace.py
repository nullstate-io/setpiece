#!/usr/bin/env python3
"""Unbiasedness test for core/lights.c.

A diffuse (and a glossy) plane is lit by each light type / environment and viewed straight down by an ortho camera.
Each case is rendered twice: with light sampling + MIS (the normal path) and as a brute-force reference where
SETPIECE_LIGHTS_NEE=0 switches light sampling off so only BSDF sampling finds the emitters. Delta lights are compared
with their analytic value instead. A case passes when the means agree within `tol` (relative).

    SETPIECE_CORE=build/lights/setpiece_core python3 tests/lights_furnace.py [-v] [case ...]
"""
import json, math, os, subprocess, sys, tempfile
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "lights", "setpiece_core"))
if not os.path.exists(CORE): CORE = os.path.join(ROOT, "build", "setpiece_core")
ALB = 0.8
MATS = {"diffuse": {"name": "m", "base": [ALB] * 3, "roughness": 1.0, "specular": 0.0},
        "glossy": {"name": "m", "base": [0.9] * 3, "roughness": 0.25, "metallic": 1.0}}
BLACK = {"type": "color", "color": [0, 0, 0]}

def scene(lights, env, mat, spp, prefix):
    return {"render": {"width": 24, "height": 24, "spp": spp, "min_spp": spp, "adaptive": 0, "max_depth": 2, "clamp": 0, "seed": 7, "threads": 1, "denoise": "none"},
            "camera": {"type": "ortho", "ortho_height": 0.2, "pos": [0, 0, 5], "target": [0, 0, 0], "up": [0, 1, 0]},
            "materials": [MATS[mat]], "primitives": [{"type": "plane", "pos": [0, 0, 0], "size": [4, 4], "material": "m"}],
            "lights": lights, "env": env or BLACK, "output": {"image": prefix + ".png", "prefix": prefix}}

def run(lights, env, mat, spp, brute):
    d = tempfile.mkdtemp(prefix="setpiece_furn_"); prefix = os.path.join(d, "f")
    with open(prefix + ".json", "w") as f: json.dump(scene(lights, env, mat, spp, prefix), f)
    e = dict(os.environ, SETPIECE_THREADS="1"); e["SETPIECE_LIGHTS_NEE"] = "0" if brute else "1"
    r = subprocess.run(["nice", CORE, "integrate", prefix + ".json"], capture_output=True, text=True, env=e)
    if r.returncode: raise RuntimeError(r.stderr)
    b = np.load(prefix + ".beauty.npy").astype(np.float64)
    px = b.mean(axis=2); return float(b.mean()), float(px.std() / math.sqrt(px.size))

R = lambda **k: dict({"type": "rect", "pos": [0, 0, 0.6], "target": [0, 0, 0], "size": [1, 1], "power": 30}, **k)
CASES = {  # name: (lights, env, material, analytic value or None, tolerance)
    "rect_close_solid_angle": ([R()], None, "diffuse", None, 0.03),
    "rect_far_area": ([R(pos=[0.5, 0.2, 3.0], size=[0.5, 0.3], power=300)], None, "diffuse", None, 0.04),
    "rect_tilted_spread_softbox": ([R(pos=[0.7, 0.1, 0.5], spread=0.45, style="softbox")], None, "diffuse", None, 0.04),
    "rect_strip_style": ([R(pos=[0.3, 0, 0.5], size=[0.25, 1.4], style="strip")], None, "diffuse", None, 0.04),
    "rect_window_panes": ([R(pos=[0.2, 0.1, 0.7], style="window_panes")], None, "diffuse", None, 0.04),
    "disk_octa": ([{"type": "disk", "pos": [0.2, 0, 0.5], "target": [0, 0, 0], "radius": 0.5, "power": 30, "style": "octa"}], None, "diffuse", None, 0.04),
    "disk_ring_far": ([{"type": "disk", "pos": [0, 0.4, 1.6], "target": [0, 0, 0], "radius": 0.5, "power": 200, "style": "ring"}], None, "diffuse", None, 0.05),
    "sphere": ([{"type": "sphere", "pos": [0.3, 0, 0.7], "radius": 0.25, "power": 40}], None, "diffuse", None, 0.04),
    "point_radius": ([{"type": "point", "pos": [0.2, 0, 0.8], "radius": 0.2, "power": 40}], None, "diffuse", None, 0.05),
    "spot_radius_gobo": ([{"type": "spot", "pos": [0, 0, 0.9], "target": [0, 0, 0], "cone": 60, "radius": 0.2, "power": 40, "gobo": "grid", "gobo_scale": 0.02}], None, "diffuse", None, 0.05),
    "sun_wide_disc": ([{"type": "sun", "dir": [0.3, 0, -1], "angle": 24, "irradiance": 3}], None, "diffuse", None, 0.04),
    "sun_analytic": ([{"type": "sun", "dir": [0, 0, -1], "angle": 0.53, "irradiance": 3}], None, "diffuse", 3 * ALB / math.pi, 0.03),
    "point_delta_analytic": ([{"type": "point", "pos": [0, 0, 1], "power": 40}], None, "diffuse", 40 / (4 * math.pi) * ALB / math.pi, 0.03),
    "spot_delta_analytic": ([{"type": "spot", "pos": [0, 0, 1], "target": [0, 0, 0], "cone": 50, "power": 40}], None, "diffuse", 40 / (4 * math.pi) * ALB / math.pi, 0.03),
    "env_color": ([], {"type": "color", "color": [0.5, 0.5, 0.5]}, "diffuse", None, 0.03),
    "env_gradient": ([], {"type": "gradient", "top": [1, 0.9, 0.8], "bottom": [0, 0, 0]}, "diffuse", None, 0.03),
    "env_studio_two_strips": ([], {"type": "studio", "preset": "two_strips"}, "diffuse", None, 0.04),
    "env_studio_three_softboxes_rot": ([], {"type": "studio", "preset": "three_softboxes", "rotation": 70, "strength": 1.5}, "diffuse", None, 0.04),
    "env_sky_big_sun": ([], {"type": "sky", "sun_elevation": 50, "sun_angle": 14}, "diffuse", None, 0.04),
    "env_overcast": ([], {"type": "overcast"}, "diffuse", None, 0.03),
    "env_museum": ([], {"type": "museum"}, "diffuse", None, 0.05),
    "env_room": ([], {"type": "room"}, "diffuse", None, 0.04),
    "mixed_selection": ([R(pos=[0.6, 0, 0.5], power=12), {"type": "sphere", "pos": [-0.5, 0.2, 0.6], "radius": 0.2, "power": 20},
                         {"type": "disk", "pos": [0, -0.6, 0.8], "target": [0, 0, 0], "radius": 0.3, "power": 15}, R(pos=[0, 0, -1], target=[0, 0, -2])],
                        {"type": "studio", "preset": "soft_overhead", "strength": 0.3}, "diffuse", None, 0.04),
    "glossy_rect_mis": ([R(style="softbox")], None, "glossy", None, 0.04),
    "glossy_sphere_mis": ([{"type": "sphere", "pos": [0.1, 0, 0.7], "radius": 0.25, "power": 40}], None, "glossy", None, 0.04),
    "glossy_mixed_env_mis": ([R(pos=[0.2, 0, 0.6], power=10)], {"type": "studio", "preset": "three_softboxes"}, "glossy", None, 0.05),
    "glossy_sun_disc_mis": ([{"type": "sun", "dir": [0.05, 0, -1], "angle": 24, "irradiance": 3}], None, "glossy", None, 0.05),
}

def main(argv):
    verbose = "-v" in argv; names = [a for a in argv if not a.startswith("-")] or list(CASES)
    fails = 0
    for name in names:
        lights, env, mat, ref, tol = CASES[name]
        got, se = run(lights, env, mat, 96, False)
        if ref is None: ref, rse = run(lights, env, mat, 768, True); kind = "brute"
        else: rse = 0.0; kind = "analytic"
        rel = (got - ref) / ref if ref > 0 else float("inf")
        ok = abs(rel) <= tol + 3 * (se + rse) / max(ref, 1e-9)
        fails += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name:32s} mis={got:.5f} ref({kind})={ref:.5f} rel={rel:+.3%} (noise {se / max(ref, 1e-9):.2%}/{rse / max(ref, 1e-9):.2%})", flush=True)
    print("lights_furnace:", "PASS" if not fails else f"{fails} FAILED")
    return 1 if fails else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
