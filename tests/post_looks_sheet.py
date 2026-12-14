#!/usr/bin/env python3
"""Contact sheet of every look in setpiece/data/looks.json on a saved AOV set (owner: post).
    python3 tests/post_looks_sheet.py [scene.json] [beauty.npy] [-o out/post_looks_sheet.png]
Defaults: out/post_m16.json and its OIDN/built-in denoised beauty if present. Also validates the looks file."""
import argparse, json, os, subprocess, sys
from PIL import Image, ImageDraw
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "post", "setpiece_core"))
ap = argparse.ArgumentParser(); ap.add_argument("scene", nargs="?", default=os.path.join(ROOT, "out", "post_m16.json")); ap.add_argument("beauty", nargs="?")
ap.add_argument("-o", "--out", default=os.path.join(ROOT, "out", "post_looks_sheet.png")); ap.add_argument("--cols", type=int, default=6); ap.add_argument("--exposure", type=float, default=0.0)
a = ap.parse_args()
looks = json.load(open(os.path.join(ROOT, "setpiece", "data", "looks.json")))["looks"]
KNOWN = {"exposure", "auto_exposure", "auto_key", "tonemap", "contrast", "saturation", "temperature", "tint", "bloom", "bloom_threshold", "bloom_radius",
         "glare_streaks", "vignette", "chromatic_aberration", "grain", "sharpen", "lift", "gain", "look", "glare_points", "glare_angle", "glare_length",
         "vignette_natural", "split_shadows", "split_highlights", "split_amount", "split_balance", "sharpen_radius", "grain_size", "grain_seed", "dither",
         "premultiply", "white_point", "gamma"}
bad = [(n, k) for n, l in looks.items() for k in l["post"] if k not in KNOWN] + [(n, "doc") for n, l in looks.items() if not l.get("doc")]
if bad: print("unknown keys / missing docs:", bad); sys.exit(1)
s = json.load(open(a.scene)); prefix = s["output"]["prefix"]
beauty = a.beauty or next((p for p in (prefix + ".beauty_dn.npy", prefix + ".beauty_cdn.npy") if os.path.exists(p)), None)
tiles = []
for name, look in looks.items():
    s["post"] = dict(look["post"], exposure=a.exposure); s["output"]["image"] = os.path.join(ROOT, "out", f"post_look_{name}.png")
    js = os.path.join(ROOT, "out", "post_look_tmp.json"); json.dump(s, open(js, "w"))
    r = subprocess.run([CORE, "post", js] + ([beauty] if beauty else []), capture_output=True, text=True)
    if r.returncode: print(name, r.stderr); sys.exit(1)
    im = Image.open(s["output"]["image"]).convert("RGB"); im.thumbnail((240, 240)); ImageDraw.Draw(im).text((4, 2), name, fill=(255, 255, 0)); tiles.append(im)
w, h = tiles[0].size; rows = (len(tiles) + a.cols - 1) // a.cols; sheet = Image.new("RGB", (w * a.cols, h * rows))
for i, t in enumerate(tiles): sheet.paste(t, ((i % a.cols) * w, (i // a.cols) * h))
sheet.save(a.out); print(f"{len(tiles)} looks ok -> {a.out}")
