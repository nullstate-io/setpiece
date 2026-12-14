#!/usr/bin/env python3
"""Noise of the spot-light shaft scene (tests/volumes_shafts.json) at 8 and 16 spp against a 256 spp reference,
raw (no denoiser): prints relative RMSE over the image and CPU seconds. python3 tests/volumes_converge.py"""
import json, os, subprocess, sys, time, resource
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "volumes", "setpiece_core"))
if not os.path.exists(CORE): CORE = os.path.join(ROOT, "build", "setpiece_core")
OUT = os.path.join(ROOT, "out")
sc = json.load(open(os.path.join(ROOT, "tests", "volumes_shafts.json")))
def run(spp, seed=1):
    s = json.loads(json.dumps(sc)); s["render"].update(width=240, height=160, spp=spp, denoise="none", seed=seed, threads=2, adaptive=0)
    s["output"] = {"image": os.path.join(OUT, "volumes_c.png"), "prefix": os.path.join(OUT, f"volumes_c{spp}")}
    p = os.path.join(OUT, "volumes_c.json"); json.dump(s, open(p, "w"))
    u0 = resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime
    subprocess.run(["nice", CORE, "integrate", p], check=True, capture_output=True)
    cpu = resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime - u0
    return np.load(os.path.join(OUT, f"volumes_c{spp}.beauty.npy")), cpu
ref, _ = run(256, seed=7)
for spp in (8, 16):
    img, cpu = run(spp)
    lum = lambda a: a @ np.array([0.2126, 0.7152, 0.0722])
    r, x = lum(ref), lum(img)
    blk = lambda a: a.reshape(40, 4, 60, 4).mean((1, 3))          # 4x4 pixel blocks ~ what a denoiser can recover
    print(f"{spp:3d} spp: per-pixel rRMSE {np.sqrt(np.mean((x - r) ** 2)) / r.mean():.3f}, 4x4-block rRMSE {np.sqrt(np.mean((blk(x) - blk(r)) ** 2)) / r.mean():.3f}, "
          f"mean {x.mean():.4f} vs ref {r.mean():.4f}, cpu {cpu:.1f}s for 240x160")
