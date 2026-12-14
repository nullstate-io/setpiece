#!/usr/bin/env python3
"""Side-by-side viewer for linear HDR .npy images (owner: post).
    python3 tests/post_view.py out.png a.npy b.npy ... [--crop x0,y0,x1,y1] [--zoom 2] [--ev 0]
Applies a fixed filmic-ish display transform so differences are judged as a viewer would see them."""
import argparse, numpy as np
from PIL import Image
ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("imgs", nargs="+"); ap.add_argument("--crop"); ap.add_argument("--zoom", type=int, default=1); ap.add_argument("--ev", type=float, default=0); ap.add_argument("--cols", type=int, default=0)
a = ap.parse_args()
tiles = []
for p in a.imgs:
    x = np.clip(np.nan_to_num(np.load(p)), 0, None) * 2.0 ** a.ev
    if x.ndim == 2: x = np.repeat(x[..., None], 3, 2)
    if a.crop:
        x0, y0, x1, y1 = map(int, a.crop.split(",")); x = x[y0:y1, x0:x1]
    d = (x * (1 + x / 16.0) / (1 + x)) ** (1 / 2.2)
    im = (np.clip(d, 0, 1) * 255 + 0.5).astype(np.uint8)
    if a.zoom > 1: im = im.repeat(a.zoom, 0).repeat(a.zoom, 1)
    tiles.append(im)
cols = a.cols or len(tiles); rows = [np.concatenate(tiles[i:i + cols] + [np.zeros_like(tiles[0])] * (cols - len(tiles[i:i + cols])), 1) for i in range(0, len(tiles), cols)]
Image.fromarray(np.concatenate(rows, 0)).save(a.out); print(a.out)
