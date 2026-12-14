#!/usr/bin/env python3
"""Sheet of every environment preset in setpiece/data/envs.json (chrome + matte sphere, env visible as background), plus
light styles and gobos. Writes out/lights_envs_sheet.png.   SETPIECE_CORE=build/lights/setpiece_core python3 tests/lights_envs_sheet.py"""
import json, math, os, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "lights", "setpiece_core"))
W, H, SPP = 168, 112, 8
tmp = os.path.join(ROOT, "out", "lights_sheet"); os.makedirs(tmp, exist_ok=True)

def base(env, lights, out, fov=38, floor=True):
    return {"render": {"width": W, "height": H, "spp": SPP, "min_spp": 4, "adaptive": 0.03, "max_depth": 5, "threads": 1},
            "camera": {"pos": [0.0, -1.0, 0.28], "target": [0, 0, 0.11], "fov": fov},
            "materials": [{"name": "floor", "base": [0.3] * 3, "roughness": 0.6}, {"name": "matte", "base": [0.5] * 3, "roughness": 0.9},
                          {"name": "chrome", "base": [0.95] * 3, "metallic": 1, "roughness": 0.03}],
            "primitives": ([{"type": "plane", "pos": [0, 0, 0], "size": [3, 3], "material": "floor"}] if floor else []) +
                          [{"type": "sphere", "pos": [-0.13, 0, 0.1], "radius": 0.1, "material": "matte"}, {"type": "sphere", "pos": [0.13, 0, 0.1], "radius": 0.1, "material": "chrome"}],
            "lights": lights, "env": env, "post": {"exposure": 0, "tonemap": "filmic"}, "output": {"image": out}}

def render(sc, name):
    out = os.path.join(tmp, name + ".png"); sc["output"]["image"] = out
    with open(out[:-4] + ".json", "w") as f: json.dump(sc, f)
    r = subprocess.run(["nice", CORE, "render", out[:-4] + ".json"], capture_output=True, text=True, env=dict(os.environ, SETPIECE_THREADS="1"))
    bad = [l for l in r.stderr.splitlines() if l.startswith("setpiece:") and "tris, load" not in l and "denoise" not in l]
    if bad or r.returncode: print(name, bad, r.returncode)
    return out

cells = []
envs = json.load(open(os.path.join(ROOT, "setpiece", "data", "envs.json")))["envs"]
for n, e in envs.items():
    p = dict(e["params"]); p["background"] = {"mode": "env"}
    cells.append(("env " + n, render(base(p, [], ""), "env_" + n)))
p = dict(envs["studio_three_softboxes"]["params"]); p["background"] = {"mode": "blur", "blur": 0.6}
cells.append(("bg blur", render(base(p, [], ""), "bg_blur")))
dark = {"type": "color", "color": [0.01, 0.01, 0.012]}
for st in ("bare", "softbox", "strip", "octa", "ring", "umbrella", "window_panes"):
    L = {"type": "disk" if st in ("ring", "umbrella") else "rect", "name": st, "pos": [0.25, -0.7, 0.55], "target": [0.13, 0, 0.1], "size": [0.3, 0.9] if st == "strip" else [0.6, 0.6], "radius": 0.3, "power": 14, "style": st}
    if L["type"] == "disk": del L["size"]
    else: del L["radius"]
    sc = base(dark, [L], "", fov=16); sc["camera"]["target"] = [0.13, 0, 0.1]
    cells.append(("style " + st, render(sc, "style_" + st)))
for g in ("blinds", "window", "leaves", "grid"):
    L = {"type": "spot", "name": g, "pos": [-0.6, -0.8, 1.2], "target": [0, 0, 0], "cone": 40, "blend": 0.2, "radius": 0.01, "power": 160, "gobo": g}
    cells.append(("spot gobo " + g, render(base(dark, [L], ""), "gobo_" + g)))
L = {"type": "sun", "dir": [0.5, 0.6, -0.6], "pos": [0, 0, 0], "angle": 1.0, "irradiance": 3, "gobo": "leaves", "gobo_scale": 0.5}
cells.append(("sun gobo leaves", render(base({"type": "sky", "sun_disc": False, "strength": 1.0}, [L], ""), "gobo_sun_leaves")))
from PIL import Image, ImageDraw
cols = 7; rows = (len(cells) + cols - 1) // cols; sheet = Image.new("RGB", (cols * (W + 4), rows * (H + 16)), (24, 24, 26)); dr = ImageDraw.Draw(sheet)
for i, (n, p) in enumerate(cells):
    x, y = (i % cols) * (W + 4), (i // cols) * (H + 16); dr.text((x + 3, y + 2), n, fill=(235, 235, 235))
    if os.path.exists(p): sheet.paste(Image.open(p).convert("RGB"), (x, y + 15))
o = os.path.join(ROOT, "out", "lights_envs_sheet.png"); sheet.save(o); print("sheet ->", o)
