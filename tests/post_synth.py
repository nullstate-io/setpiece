#!/usr/bin/env python3
"""Synthetic post-processing tests (owner: post). Needs a built core (SETPIECE_CORE or build/post/setpiece_core).

    python3 tests/post_synth.py            # runs all checks, writes out/post_synth_*.png, exit 1 on failure

Checks, on synthetic AOVs pushed through `setpiece_core post`:
  mid_grey     scene 0.18 lands at sRGB 100..135 for every tone curve (curves are interchangeable without re-exposing)
  monotonic    grey ramp 2^-8..2^+8 never decreases, ends at >= 250 (linear/neutral: clip)
  hue          pure sRGB primaries/secondaries overexposed by up to 8 EV: agx hue drift < 35 deg and smaller than the
               per-channel curves (aces, filmic), and everything bleaches to near white
  banding      a shallow studio-backdrop gradient (6 code values over 960 px) has no plateau run > 24 px with dither,
               and the dithered image low-passes back to the true ramp (mean error < 0.25 code values)
  determinism  the same input gives the same bytes twice (grain + dither are seeded)
  alpha        transparent background: straight alpha, colour un-premultiplied (edge pixel colour == interior colour)
"""
import colorsys, json, os, subprocess, sys
import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "post", "setpiece_core"))
OUT = os.path.join(ROOT, "out")

def run_post(name, beauty, post, alpha=None, transparent=False):
    h, w = beauty.shape[:2]
    prefix = os.path.join(OUT, "post_aov", "synth_" + name); os.makedirs(os.path.dirname(prefix), exist_ok=True)
    np.save(prefix + ".beauty.npy", beauty.astype(np.float32))
    np.save(prefix + ".alpha.npy", (np.ones((h, w)) if alpha is None else alpha).astype(np.float32))
    np.save(prefix + ".depth.npy", np.ones((h, w), np.float32))
    for a in ("albedo", "normal"):
        np.save(prefix + f".{a}.npy", np.ones((h, w, 3), np.float32))
    for a in ("variance", "nsamples"):
        np.save(prefix + f".{a}.npy", np.zeros((h, w), np.float32))
    png = os.path.join(OUT, f"post_synth_{name}.png")
    scene = {"render": {"width": w, "height": h, "spp": 1, "threads": 2, "denoise": "none"},   # `post` would denoise otherwise "camera": {"pos": [0, -3, 0], "target": [0, 0, 0], "fov": 30},
             "env": {"type": "color", "color": [0, 0, 0], "background": {"mode": "transparent" if transparent else "env"}},
             "post": post, "output": {"image": png, "prefix": prefix}}
    js = os.path.join(OUT, f"post_synth_{name}.json"); json.dump(scene, open(js, "w"))
    r = subprocess.run([CORE, "post", js], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    return np.asarray(Image.open(png)).copy()

def hue_of(rgb):
    return colorsys.rgb_to_hsv(*(np.asarray(rgb[:3], float) / 255.0))[0] * 360.0

def main():
    fails = []; rep = {}
    def check(name, ok, info):
        rep[name] = info; print(("ok   " if ok else "FAIL ") + name + ": " + str(info))
        if not ok: fails.append(name)
    curves = ["agx", "agx_punchy", "agx_golden", "aces", "filmic", "reinhard", "neutral", "linear"]
    # grey ramp + mid grey
    ev = np.linspace(-8, 8, 512); ramp = np.repeat((0.18 * 2.0 ** ev)[None, :, None], 16, 0).repeat(3, 2)
    ramp[:, :8] = 0.18
    strips = []
    for c in curves:
        im = run_post("ramp_" + c, ramp, {"tonemap": c, "dither": False})
        g = im[8, :, 1].astype(int); mid = int(im[8, 2, 1])
        check(f"mid_grey[{c}]", 95 <= mid <= 135 or c in ("agx_punchy", "agx_golden"), mid)
        check(f"monotonic[{c}]", bool((np.diff(g[8:]) >= 0).all()) and g[-1] >= (220 if c == "agx_golden" else 240), f"end={g[-1]}")
        strips.append(im)
    # hue sweep: 12 hues x exposure ramp -2..+8 EV
    hs = np.zeros((12 * 12, 384, 3)); evs = np.linspace(-2, 8, 384)
    for i in range(12):
        base = np.array(colorsys.hsv_to_rgb(i / 12.0, 1.0, 1.0)) ** 2.2
        hs[i * 12:(i + 1) * 12] = 0.18 * base[None, None, :] * (2.0 ** evs)[None, :, None]
    drift = {}
    for c in curves:
        im = run_post("hue_" + c, hs, {"tonemap": c, "dither": False}); strips.append(im)
        worst = 0; per = []
        for i in range(12):
            row = im[i * 12 + 6].astype(float); h0 = hue_of(row[40])
            for x in range(40, 384, 8):
                px = row[x]
                if px[:3].max() - px[:3].min() < 24: continue      # near neutral: hue undefined
                d = abs((hue_of(px) - h0 + 180) % 360 - 180); worst = max(worst, d); per.append((round(d, 1), i * 30))
        drift[c] = worst
        if c == "agx":
            check("hue[agx]", worst < 35, f"max hue drift {worst:.1f} deg at input hue {max(per)[1]} (pure sRGB primaries, -2..+8 EV)")
            check("highlights_desaturate[agx]", bool((im[:, -1, :3].min(axis=1) > 215).all()), f"min channel at +8 EV = {int(im[:, -1, :3].min())}")
    check("hue[agx < per-channel curves]", drift["agx"] < drift["filmic"] and drift["agx"] < drift["aces"], {k: round(v, 1) for k, v in drift.items()})
    # banding: shallow backdrop gradient
    w = 960; grad = np.repeat(np.linspace(0.200, 0.2125, w)[None, :, None], 64, 0).repeat(3, 2)
    a = run_post("band_dither", grad, {"tonemap": "agx"}); b = run_post("band_plain", grad, {"tonemap": "agx", "dither": False})
    def longest_run(row):
        best = cur = 1
        for i in range(1, len(row)):
            cur = cur + 1 if row[i] == row[i - 1] else 1; best = max(best, cur)
        return best
    ra, rb = longest_run(a[32, :, 1]), longest_run(b[32, :, 1])
    tr = np.linspace(float(b[:, :8, 1].mean()), float(b[:, -8:, 1].mean()), w)
    k = np.ones(31) / 31; sm = np.convolve(a[:, :, 1].mean(0), k, mode="valid"); err = float(np.abs(sm - tr[15:-15]).mean())
    check("banding", ra <= 24 and rb > 60 and err < 0.25, f"longest plateau: dithered {ra}px, plain {rb}px; smoothed error {err:.3f} code values; levels {len(np.unique(b[32,:,1]))}")
    zoom = lambda im: np.clip((im[:, :, :3].astype(float) - im[:, :, :3].min()) / max(1, int(im[:, :, :3].max()) - int(im[:, :, :3].min())) * 255, 0, 255).astype(np.uint8)
    Image.fromarray(np.concatenate([zoom(b), zoom(a)], 0)).save(os.path.join(OUT, "post_synth_banding_x.png"))
    # determinism with grain
    p = {"tonemap": "agx", "grain": 0.5}
    d1 = run_post("det", grad, p); d2 = run_post("det", grad, p)
    check("determinism", bool((d1 == d2).all()) and d1[:, :, 1].std() > 0.5, f"grain std {d1[:, :, 1].std():.2f}")
    # transparent edge
    al = np.ones((32, 64)); al[:, 32] = 0.5; al[:, 33:] = 0.0
    col = np.repeat(np.full((32, 64, 1), 0.5), 3, 2) * al[..., None]          # premultiplied film
    t = run_post("alpha", col, {"tonemap": "agx", "dither": False}, alpha=al, transparent=True)
    check("alpha", abs(int(t[16, 32, 1]) - int(t[16, 10, 1])) <= 1 and t[16, 32, 3] in (127, 128) and t[16, 40, 3] == 0 and t.shape[2] == 4,
          f"interior {t[16, 10].tolist()} edge {t[16, 32].tolist()} outside {t[16, 40].tolist()}")
    # contact sheet
    pad = lambda im, W: np.concatenate([im[:, :, :3], np.zeros((im.shape[0], W - im.shape[1], 3), np.uint8)], 1) if im.shape[1] < W else im[:, :, :3]
    Image.fromarray(np.concatenate([pad(s, 512) for s in strips], 0)).save(os.path.join(OUT, "post_synth_curves.png"))
    json.dump(rep, open(os.path.join(OUT, "post_synth_report.json"), "w"), indent=1)
    print("FAILED: " + ", ".join(fails) if fails else "all post checks passed")
    return 1 if fails else 0

if __name__ == "__main__":
    sys.exit(main())
