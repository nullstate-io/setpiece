#!/usr/bin/env python3
"""Visual demo of bloom / glare / lens effects on a synthetic HDR frame (owner: post).  -> out/post_fx_*.png
    python3 tests/post_fx_demo.py"""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from post_synth import run_post
h, w = 320, 480
yy, xx = np.mgrid[0:h, 0:w]
img = np.zeros((h, w, 3)); img[:] = 0.02 + 0.06 * (yy / h)[..., None]
img[200:260, 60:200] = [0.5, 0.1, 0.05]; img[200:260, 220:300] = [0.8, 0.8, 0.8]            # diffuse patches
for (cx, cy, r, col) in [(120, 80, 3, [400, 380, 300]), (300, 110, 6, [40, 60, 200]), (400, 60, 1.5, [900, 300, 100]), (380, 230, 10, [6, 6, 6])]:
    m = (xx - cx) ** 2 + (yy - cy) ** 2 <= r * r; img[m] = col                              # lamps / LEDs
for name, post in {
    "none": {"tonemap": "agx"},
    "bloom": {"tonemap": "agx", "bloom": 0.25, "bloom_threshold": 1.0, "bloom_radius": 0.04},
    "glare4": {"tonemap": "agx", "bloom": 0.15, "glare_streaks": 1.0},
    "glare6": {"tonemap": "agx", "bloom": 0.15, "glare_streaks": 1.0, "glare_points": 6, "glare_angle": 30, "glare_length": 0.2},
    "anamorphic": {"tonemap": "agx_punchy", "bloom": 0.22, "bloom_radius": 0.05, "glare_streaks": 0.8, "glare_points": 2, "glare_length": 0.35, "chromatic_aberration": 0.25, "vignette": 0.3, "grain": 0.18},
    "lens": {"tonemap": "agx", "chromatic_aberration": 2.0, "vignette": 0.8, "grain": 0.6, "grain_size": 2.0, "sharpen": 1.0},
}.items():
    run_post("fx_" + name, img, post)
from PIL import Image
names = ["none", "bloom", "glare4", "glare6", "anamorphic", "lens"]
ims = [Image.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "out", f"post_synth_fx_{n}.png")).convert("RGB") for n in names]
sheet = Image.new("RGB", (w * 3, h * 2))
for i, im in enumerate(ims): sheet.paste(im, ((i % 3) * w, (i // 3) * h))
p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "out", "post_fx_sheet.png"); sheet.save(p); print(p)
