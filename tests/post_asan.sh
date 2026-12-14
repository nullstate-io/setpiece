#!/bin/sh
# Sanitizer fuzz of denoise.c + post.c (owner: post): odd image sizes, NaN/Inf/negative pixels, every tone curve and
# effect at extreme settings, opaque and transparent. Usage: sh tests/post_asan.sh   (needs tests/post_build.sh first)
set -e
cd "$(dirname "$0")/.."
mkdir -p build/post/asan
F="-O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer -std=gnu11 -pthread -w"
cc $F -c core/post.c -o build/post/asan/post.o
cc $F -c core/denoise.c -o build/post/asan/denoise.o
OBJS=$(ls build/post/obj/*.o build/post/obj/third_party/*.o | grep -Ev '/(main|post|denoise)\.o$')
cc $F -o build/post/asan/cli tests/post_denoise_cli.c build/post/asan/post.o build/post/asan/denoise.o $OBJS -lm
ASAN_OPTIONS=detect_leaks=0 python3 - <<'PY'
import numpy as np, json, subprocess
A = "out/post_aov/"; rng = np.random.default_rng(1)
post = {"bloom": 0.3, "bloom_threshold": 0.2, "bloom_radius": 0.3, "glare_streaks": 1.0, "glare_points": 6, "glare_angle": 17, "glare_length": 1.0,
        "vignette": 0.5, "vignette_natural": True, "chromatic_aberration": 3.0, "grain": 0.5, "grain_size": 3, "sharpen": 2.0, "sharpen_radius": 5,
        "contrast": 1.3, "saturation": 1.2, "temperature": 3200, "tint": 0.3, "lift": [0.01, 0, 0], "gain": [1, 1, 1.1],
        "split_shadows": [0.5, 1, 1], "split_highlights": [1, 0.9, 0.5], "gamma": 0.2, "auto_exposure": True}
runs = 0
for (w, h) in ((5, 3), (33, 17), (2, 2), (64, 1), (1, 64), (257, 131)):
    p = A + "tiny%dx%d" % (w, h)
    b = rng.random((h, w, 3)).astype(np.float32) ** 4 * 20; b[0, 0] = [np.nan, 1, np.inf]; b[-1, -1] = -5
    np.save(p + ".beauty.npy", b); np.save(p + ".alpha.npy", rng.random((h, w)).astype(np.float32)); np.save(p + ".albedo.npy", rng.random((h, w, 3)).astype(np.float32))
    n = rng.normal(size=(h, w, 3)).astype(np.float32); np.save(p + ".normal.npy", n / np.linalg.norm(n, axis=2, keepdims=True))
    np.save(p + ".depth.npy", rng.random((h, w)).astype(np.float32) * 3); np.save(p + ".variance.npy", rng.random((h, w)).astype(np.float32))
    np.save(p + ".nsamples.npy", np.full((h, w), 4, np.float32)); np.save(p + ".objid.npy", rng.integers(-1, 3, (h, w)).astype(np.int32))
    for tb in ("env", "transparent"):
        for tm in ("agx_punchy", "aces", "filmic", "reinhard", "neutral", "linear", "bogus"):
            post["tonemap"] = tm
            s = {"render": {"width": w, "height": h, "threads": 2, "denoise": "strong"}, "camera": {"pos": [0, -3, 0], "target": [0, 0, 0], "fov": 30},
                 "env": {"type": "color", "color": [0, 0, 0], "background": {"mode": tb}}, "post": post, "output": {"image": "/tmp/post_tiny.png", "prefix": p}}
            json.dump(s, open("/tmp/post_tiny.json", "w"))
            for mode in ("light", "strong"):
                r = subprocess.run(["build/post/asan/cli", "/tmp/post_tiny.json", mode, "/tmp/post_tiny_dn.npy"], capture_output=True, text=True); runs += 1
                if r.returncode or "ERROR" in r.stderr or "runtime error" in r.stderr:
                    print(w, h, tb, tm, mode, "FAIL", r.returncode, r.stderr[-2500:]); raise SystemExit(1)
print("asan/ubsan clean: %d runs" % runs)
PY
