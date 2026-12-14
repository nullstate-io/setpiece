#!/usr/bin/env python3
"""End-to-end regression set for Setpiece (owner: tests).

    python3 tests/regress_run.py                 # run every scene in tests/regress_scenes/, exit 1 on any failure
    python3 tests/regress_run.py --only 'glb|fe_' -v
    python3 tests/regress_run.py --update NAME[,NAME] | --update all     # store new references (LOOK at out/tests/regress/NAME.png first)
    python3 tests/regress_run.py --sanitizer     # for ASan/UBSan/TSan builds: loose image tolerances, sanitizer reports fail the test
    python3 tests/regress_run.py --sheet         # also write out/tests/regress/sheet.png (contact sheet: render | reference)

Core binary: $SETPIECE_CORE, else build/tests/setpiece_core, else build/setpiece_core.

For every scene the runner asserts:
  1. every command exits 0 within the hang limit (HANG_S wall seconds: a guard against hangs, not a speed test)
  2. no `setpiece:` warning on stderr except the informational lines in INFO_OK and the scene's own `_test.expect_warnings`
  3. no sanitizer report on stderr (always checked; only sanitizer builds can produce one)
  4. every AOV is finite (no NaN / Inf), alpha is within 0..1, nsamples >= 1, the PNG is not flat
  5. determinism: a second run (with 2 threads instead of 1) gives a bit-identical beauty AOV
  6. statistics: mean luminance, coverage and mean alpha within STAT_TOL of tests/reference/stats.json
  7. image: the PNG, box-downscaled 4x (alpha composited on grey), against tests/reference/<name>.png:
     mean absolute sRGB difference <= IMG_MEAN_TOL and 99th percentile <= IMG_P99_TOL
The scenes are deterministic, so on the same build the differences are exactly 0; the tolerances exist so that another
compiler / libm / -O level (path tracing amplifies last-bit differences into different noise) does not fail the set
while a real regression (lost light, wrong material, shifted camera, missing object) does.
"""
import argparse, json, os, re, subprocess, sys, time
import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCENES = os.path.join(ROOT, "tests", "regress_scenes")
REF = os.path.join(ROOT, "tests", "reference")
OUT = os.path.join(ROOT, "out", "tests", "regress")
HANG_S = 300
STAT_TOL = (0.06, 0.004)          # relative, absolute
IMG_MEAN_TOL, IMG_P99_TOL = 0.015, 0.10
SAN_STAT_TOL = (0.25, 0.02)
SAN_IMG_MEAN_TOL, SAN_IMG_P99_TOL = 0.05, 0.35
INFO_OK = [r"^setpiece: \d+ tris, load ", r"^setpiece: denoise (light|auto|strong) \d+x\d+ in ", r"^setpiece: denoise -> ", r"^setpiece: post -> ",
           r"^setpiece: auto exposure ", r"^setpiece: particles: \d+ primitives", r"^setpiece: bvh: \d+ tris"]
SAN_RE = re.compile(r"AddressSanitizer|LeakSanitizer|ThreadSanitizer|runtime error:|UndefinedBehaviorSanitizer|MemorySanitizer")
PATH_KEYS = ("file", "emission_file", "temperature_file")
AOVS = ("beauty", "alpha", "albedo", "normal", "depth", "variance", "nsamples")


def core_path():
    c = os.environ.get("SETPIECE_CORE")
    if c: return c
    for p in ("build/tests/setpiece_core", "build/setpiece_core"):
        if os.path.exists(os.path.join(ROOT, p)): return os.path.join(ROOT, p)
    sys.exit("regress_run: no core binary (run tests/run_all.sh or make -C core B=../build/tests)")


def abs_paths(o):
    if isinstance(o, dict):
        for k, v in o.items():
            if k in PATH_KEYS and isinstance(v, str) and v and not os.path.isabs(v): o[k] = os.path.join(SCENES, v)
            else: abs_paths(v)
    elif isinstance(o, list):
        for v in o: abs_paths(v)


def run(cmd, env_extra=None, timeout=HANG_S):
    env = dict(os.environ); env.setdefault("SETPIECE_THREADS", "1"); env.update(env_extra or {})
    t = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout, cwd=ROOT, errors="replace")
        return r.returncode, r.stdout, r.stderr, time.time() - t
    except subprocess.TimeoutExpired as e:
        return -999, "", "TIMEOUT after %ds\n%s" % (timeout, (e.stderr or b"").decode("utf8", "replace") if isinstance(e.stderr, bytes) else (e.stderr or "")), time.time() - t


def child_cpu():
    t = os.times(); return t.children_user + t.children_system


def warnings_in(stderr, expect, info_extra=()):
    bad = []
    for line in stderr.splitlines():
        if SAN_RE.search(line): bad.append("SANITIZER: " + line.strip()[:160]); continue
        if "setpiece:" not in line and not line.startswith("setpiece_core"): continue
        line = line[line.index("setpiece"):]
        if any(re.search(p, line) for p in INFO_OK) or any(re.search(p, line) for p in info_extra) or any(re.search(p, line) for p in expect): continue
        bad.append(line.strip()[:160])
    return bad


def small(path):
    """PNG -> float RGB composited on mid grey, box-downscaled 4x; plus mean alpha."""
    im = Image.open(path); a = np.asarray(im.convert("RGBA"), np.float32) / 255.0
    rgb = a[..., :3] * a[..., 3:] + 0.5 * (1 - a[..., 3:])
    h, w = rgb.shape[:2]; h4, w4 = h // 4 * 4, w // 4 * 4
    s = rgb[:h4, :w4].reshape(h4 // 4, 4, w4 // 4, 4, 3).mean((1, 3))
    return s, float(a[..., 3].mean()), rgb


def check_aovs(prefix, fails, want_objid=True):
    st = {}
    for a in AOVS + (("objid",) if want_objid else ()):
        p = "%s.%s.npy" % (prefix, a)
        if not os.path.exists(p): fails.append("AOV %s missing" % a); continue
        v = np.load(p)
        if a != "objid" and not np.isfinite(v).all(): fails.append("AOV %s has %d non-finite values" % (a, int((~np.isfinite(v)).sum())))
        st[a] = v
    if "alpha" in st and (st["alpha"].min() < -1e-4 or st["alpha"].max() > 1 + 1e-4): fails.append("alpha outside 0..1 (%.3f..%.3f)" % (st["alpha"].min(), st["alpha"].max()))
    if "nsamples" in st and st["nsamples"].min() < 1: fails.append("nsamples has pixels with 0 samples")
    if "depth" in st and st["depth"].min() < 0: fails.append("negative depth")
    if "beauty" in st and st["beauty"].min() < -1e-3: fails.append("negative radiance in beauty (%.4f)" % st["beauty"].min())
    if "objid" in st and "beauty" in st and st["objid"].shape != st["beauty"].shape[:2]: fails.append("objid shape mismatch")
    return st


def stat_ok(name, key, val, ref, tol, fails):
    if ref is None or key not in ref: return
    r = ref[key]
    if abs(val - r) > tol[0] * abs(r) + tol[1]: fails.append("%s %.5f differs from reference %.5f (tolerance %.0f%% + %.3f)" % (key, val, r, tol[0] * 100, tol[1]))


def run_core_scene(name, spec, args, refstats, core):
    fails = []; t = spec.pop("_test", {}); cpu0 = child_cpu()
    abs_paths(spec)
    prefix = os.path.join(OUT, name); png = prefix + ".png"; js = prefix + ".json"
    spec["output"] = {"image": png, "prefix": prefix, "stats": prefix + ".stats.json"}
    with open(js, "w") as f: json.dump(spec, f)
    for p in [png, prefix + ".stats.json"] + ["%s.%s.npy" % (prefix, a) for a in AOVS + ("objid", "beauty_dn")]:
        if os.path.exists(p): os.remove(p)
    cmds = t.get("cmds", ["render"]); expect = t.get("expect_warnings", []); info = t.get("info_ok", [])
    for c in cmds:
        extra = [prefix + ".beauty_dn.npy"] if (c == "post" and "denoise" in cmds) else []
        rc, so, se, dt = run([core, c, js] + extra)
        if rc != 0: fails.append("`%s` exit %s: %s" % (c, rc, se.strip()[-200:])); break
        fails += ["unexpected stderr (%s): %s" % (c, w) for w in warnings_in(se, expect, info)]
        for e in expect:
            pass
    if fails: return fails, {}, child_cpu() - cpu0
    st = check_aovs(prefix, fails)
    stats = {}
    if os.path.exists(prefix + ".stats.json"):
        sj = json.load(open(prefix + ".stats.json")); stats = {"mean_luminance": sj["mean_luminance"], "coverage": sj["coverage"]}
        if not np.isfinite(sj["mean_luminance"]): fails.append("stats mean_luminance is not finite")
    else: fails.append("stats JSON not written")
    if "denoise" in cmds:
        dn = np.load(prefix + ".beauty_dn.npy")
        if not np.isfinite(dn).all(): fails.append("denoised beauty has non-finite values")
        if np.array_equal(dn, st.get("beauty")): fails.append("denoise returned the input unchanged on a 4-8 spp frame")
        r = float(dn.mean() / max(st["beauty"].mean(), 1e-9))
        if not 0.9 < r < 1.1: fails.append("denoise changed mean radiance by %.1f%%" % ((r - 1) * 100))
    if not os.path.exists(png): fails.append("PNG not written"); return fails, stats, child_cpu() - cpu0
    s, amean, full = small(png); stats["alpha_mean"] = amean; stats["png_mean"] = float(s.mean())
    if full.std() < 0.01: fails.append("PNG is flat (std %.4f)" % full.std())
    # post variants: every tone curve from the same AOVs
    for v in t.get("post_variants", []):
        sp = json.loads(json.dumps(spec)); sp.setdefault("post", {})["tonemap"] = v; vp = "%s.%s.png" % (prefix, v); sp["output"]["image"] = vp
        if v == "reinhard": sp["post"]["auto_exposure"] = True
        with open(prefix + "." + v + ".json", "w") as f: json.dump(sp, f)
        rc, so, se, dt = run([core, "post", prefix + "." + v + ".json"])
        if rc != 0 or not os.path.exists(vp): fails.append("post tonemap=%s exit %s: %s" % (v, rc, se.strip()[-160:])); continue
        fails += ["unexpected stderr (post %s): %s" % (v, w) for w in warnings_in(se, expect, info)]
        m = float(small(vp)[0].mean()); stats["png_mean_" + v] = m
        if not 0.03 < m < 0.97: fails.append("tonemap %s gives an unusable image (mean %.3f)" % (v, m))
    # determinism: second run with 2 threads must match bit for bit
    if not args.no_determinism:
        b1 = st.get("beauty")
        rc, so, se, dt = run([core, cmds[0] if cmds[0] in ("render", "integrate") else "integrate", js], {"SETPIECE_THREADS": "2"})
        b2 = np.load(prefix + ".beauty.npy") if rc == 0 else None
        if b2 is None: fails.append("second run failed (exit %s)" % rc)
        elif b1 is not None and not np.array_equal(b1, b2):
            fails.append("not deterministic: 1-thread and 2-thread runs differ in %d pixels (max diff %.4g)" % (int((b1 != b2).any(-1).sum()), float(np.abs(b1 - b2).max())))
    return fails, stats, child_cpu() - cpu0


def run_frontend_scene(name, spec, args, refstats, core):
    fails = []; t = spec.pop("_test", {}); cpu0 = child_cpu()
    png = os.path.join(OUT, name + ".png"); js = os.path.join(OUT, name + ".spec.json")
    with open(js, "w") as f: json.dump(spec, f)
    if os.path.exists(png): os.remove(png)
    beauties = []
    stats = {}
    for i in range(1 if args.no_determinism else 2):
        rc, so, se, dt = run([sys.executable, "-m", "setpiece", "render", js, "--out", png], {"SETPIECE_CORE": core, "SETPIECE_THREADS": "1" if i == 0 else "2", "SETPIECE_NO_CACHE": "1"})
        lines = [l for l in so.splitlines() if l.strip()]
        try: res = json.loads(lines[-1]); assert len(lines) == 1
        except Exception: fails.append("stdout is not exactly one JSON line (exit %s): %s | %s" % (rc, so[:120], se.strip()[-200:])); break
        if rc != 0 or not res.get("ok"): fails.append("front end exit %s: %s" % (rc, json.dumps(res.get("error", res))[:240])); break
        if i == 0:
            for w in res.get("warnings", []):
                if w.get("code") not in t.get("expect_codes", []): fails.append("front-end warning: %s: %s" % (w.get("code"), str(w.get("message"))[:140]))
            fails += ["unexpected stderr: " + w for w in warnings_in(se, t.get("expect_warnings", []), t.get("info_ok", []) + [r"^setpiece: \S+\.png: shot="])]
            if not os.path.exists(png): fails.append("PNG not written"); break
            st = check_aovs(png[:-4], fails, want_objid=False)
            cs = res.get("core_scene")
            if not cs or not os.path.exists(cs): fails.append("result.core_scene missing")
            sp = png[:-4] + ".stats.json" if os.path.exists(png[:-4] + ".stats.json") else png + ".stats.json"
            if os.path.exists(sp):
                sj = json.load(open(sp)); stats = {"mean_luminance": sj["mean_luminance"], "coverage": sj["coverage"]}
            s, amean, full = small(png); stats["alpha_mean"] = amean; stats["png_mean"] = float(s.mean())
            if full.std() < 0.01: fails.append("PNG is flat")
            fb = res.get("camera", {}).get("framed_bounds_ndc")
            if fb and (min(fb) < -1.05 or max(fb) > 1.05): fails.append("subject not inside the frame: framed_bounds_ndc %s" % fb)
        bp = png[:-4] + ".beauty.npy"
        if os.path.exists(bp): beauties.append(np.load(bp))
    if len(beauties) == 2 and not (beauties[0].shape == beauties[1].shape and np.array_equal(beauties[0], beauties[1])):
        fails.append("not deterministic: two front-end runs (1 and 2 threads) differ")
    return fails, stats, child_cpu() - cpu0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default=None); ap.add_argument("--update", default=None); ap.add_argument("--sanitizer", action="store_true")
    ap.add_argument("--no-determinism", action="store_true"); ap.add_argument("--sheet", action="store_true"); ap.add_argument("-v", action="store_true")
    args = ap.parse_args()
    os.makedirs(OUT, exist_ok=True); os.makedirs(REF, exist_ok=True)
    core = core_path()
    if args.sanitizer: args.no_determinism = True
    stat_tol = SAN_STAT_TOL if args.sanitizer else STAT_TOL
    mean_tol, p99_tol = (SAN_IMG_MEAN_TOL, SAN_IMG_P99_TOL) if args.sanitizer else (IMG_MEAN_TOL, IMG_P99_TOL)
    spath = os.path.join(REF, "stats.json")
    refstats = json.load(open(spath)) if os.path.exists(spath) else {}
    upd = None if args.update is None else (None if args.update == "all" else set(args.update.split(",")))
    names = sorted(f[:-5] for f in os.listdir(SCENES) if f.endswith(".json"))
    if args.only: names = [n for n in names if re.search(args.only, n)]
    nfail = 0; rows = []
    for name in names:
        spec = json.load(open(os.path.join(SCENES, name + ".json")))
        fe = bool(spec.get("_test", {}).get("frontend"))
        if fe and not os.path.exists(spec.get("subject", "")):
            rows.append((name, "SKIP", 0, ["model %s not found" % spec.get("subject")])); continue
        fails, stats, cpu = (run_frontend_scene if fe else run_core_scene)(name, spec, args, refstats, core)
        png = os.path.join(OUT, name + ".png"); refpng = os.path.join(REF, name + ".png")
        updating = args.update is not None and (upd is None or name in upd)
        if updating:
            if fails: print("NOT updating %s: it fails: %s" % (name, fails[0]))
            else:
                Image.open(png).save(refpng); refstats[name] = stats
        elif not fails or os.path.exists(png):
            ref = refstats.get(name)
            if ref is None or not os.path.exists(refpng): fails.append("no stored reference (run --update %s after looking at %s)" % (name, png))
            else:
                for k, v in stats.items(): stat_ok(name, k, v, ref, stat_tol, fails)
                if os.path.exists(png):
                    a, _, _ = small(png); b, _, _ = small(refpng)
                    if a.shape != b.shape: fails.append("image size differs from reference")
                    else:
                        d = np.abs(a - b).max(-1); m, p99 = float(d.mean()), float(np.percentile(d, 99))
                        if m > mean_tol or p99 > p99_tol: fails.append("image differs from reference: mean %.4f (tol %.3f), p99 %.4f (tol %.2f)" % (m, mean_tol, p99, p99_tol))
        rows.append((name, "FAIL" if fails else "PASS", cpu, fails)); nfail += bool(fails)
        print("%-28s %-4s %5.1fs cpu%s" % (name, rows[-1][1], cpu, "".join("\n      - " + f for f in fails)), flush=True)
    if args.update is not None:
        with open(spath, "w") as f: json.dump(refstats, f, indent=1, sort_keys=True)
        print("references updated in", REF)
    if args.sheet:
        cells = [(n, os.path.join(OUT, n + ".png"), os.path.join(REF, n + ".png")) for n, *_ in rows]
        cw, ch = 244, 180; cols = 3; S = Image.new("RGB", (cols * (2 * cw + 8), ((len(cells) + cols - 1) // cols) * ch), (40, 40, 40))
        from PIL import ImageDraw
        d = ImageDraw.Draw(S)
        for i, (n, a, b) in enumerate(cells):
            x, y = (i % cols) * (2 * cw + 8), (i // cols) * ch
            for k, p in enumerate((a, b)):
                if os.path.exists(p):
                    im = Image.open(p).convert("RGBA"); bg = Image.new("RGBA", im.size, (255, 0, 255, 255)); im = Image.alpha_composite(bg, im).convert("RGB")
                    im.thumbnail((cw - 4, ch - 18)); S.paste(im, (x + k * cw, y + 16))
            d.text((x + 2, y + 2), n + "   (render | reference)", fill=(255, 255, 255))
        S.save(os.path.join(OUT, "sheet.png")); print("sheet:", os.path.join(OUT, "sheet.png"))
    print("regress: %d scenes, %d failed (core %s)" % (len(rows), nfail, core))
    return 1 if nfail else 0


if __name__ == "__main__":
    sys.exit(main())
