#!/usr/bin/env python3
"""Regression: the built-in denoiser must return a converged frame unchanged (owner: post).
Takes any saved AOV set, declares it converged (variance = 0, nsamples kept) and checks that light/auto/strong give a
bit-exact copy.   python3 tests/post_dn_clean.py [scene.json with output.prefix]   (default out/post_m256.json)"""
import json, os, subprocess, sys
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
scene = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "out", "post_m256.json")
s = json.load(open(scene)); src = s["output"]["prefix"]; dst = src + "_clean"
for a in ("beauty", "alpha", "albedo", "normal", "depth", "nsamples", "objid"):
    np.save(f"{dst}.{a}.npy", np.load(f"{src}.{a}.npy"))
np.save(dst + ".variance.npy", np.zeros_like(np.load(src + ".variance.npy")))
np.save(dst + ".nsamples.npy", np.maximum(np.load(src + ".nsamples.npy"), 2))
s["output"]["prefix"] = dst; js = os.path.join(ROOT, "out", "post_clean.json"); json.dump(s, open(js, "w"))
ok = True
for mode in ("light", "auto", "strong"):
    subprocess.run([os.path.join(ROOT, "build", "post", "post_denoise_cli"), js, mode], capture_output=True, check=True)
    d = float(np.abs(np.load(dst + ".beauty_cdn.npy") - np.load(dst + ".beauty.npy")).max())
    print(f"{'ok  ' if d == 0 else 'FAIL'} clean frame unchanged [{mode}]: max abs diff {d}"); ok &= d == 0
sys.exit(0 if ok else 1)
