#!/usr/bin/env python3
"""QA self-test: build a labelled set of deliberately broken renders of the M1911 model, check that every break is
detected with the right issue code, that autofix + re-render converges to a clean report in <= 3 rounds, and that
known-good renders produce no errors.  Prints a pass/fail table; exit code 0 when everything passes.

    SETPIECE_THREADS=1 nice python3 tests/qa_selftest.py [--only name[,name]] [--size 320] [--spp 16] [--fresh]

Renders are cached in out/qa/ by scene hash, so re-runs after editing thresholds take seconds.
"""
import argparse, copy, hashlib, json, os, shutil, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import numpy as np
from setpiece import quick, qa, autofix

MODEL = "models/samples/m1911.glb"
OUT = os.path.join(ROOT, "out", "qa")
ARGS = None


def base(view="34", **kw):
    sc = quick.build_scene([MODEL], os.path.join(OUT, "x.png"), view=view, size=ARGS.size, spp=ARGS.spp, **kw)
    sc["render"]["seed"] = 7
    return sc


def run_core(cmd, path):
    env = dict(os.environ); env.setdefault("SETPIECE_THREADS", "1")
    r = subprocess.run(["nice", quick.CORE, cmd, path], capture_output=True, text=True, env=env)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-400:])
    return r.returncode == 0


def render(scene, tag, mode="full", prev_prefix=None):
    """Render (or re-tonemap when mode == 'post') into out/qa/<tag>.*; returns the scene with output paths set."""
    sc = copy.deepcopy(scene)
    prefix = prev_prefix if (mode == "post" and prev_prefix) else os.path.join(OUT, tag)
    sc["output"] = {"image": os.path.join(OUT, tag + ".png"), "prefix": prefix, "stats": prefix + ".stats.json"}
    path = os.path.join(OUT, tag + ".core.json")
    key = hashlib.sha1((json.dumps({k: v for k, v in sc.items() if k != "_autofix_log"}, sort_keys=True) + quick.CORE + str(os.path.getmtime(quick.CORE))).encode()).hexdigest()
    stamp = os.path.join(OUT, tag + ".hash")
    if not ARGS.fresh and os.path.exists(stamp) and open(stamp).read() == key and os.path.exists(sc["output"]["image"]) and os.path.exists(prefix + ".beauty.npy"):
        json.dump(sc, open(path, "w"), indent=1)
        return sc
    json.dump(sc, open(path, "w"), indent=1)
    ok = run_core("post" if mode == "post" else "render", path)
    if ok:
        open(stamp, "w").write(key)
    return sc


# ------------------------------------------------------------------------------------------------- the broken scenes
def _scale_lights(sc, f):
    for l in sc["lights"]:
        l["power"] *= f
    sc["env"]["strength"] *= f

def m_blown(sc): _scale_lights(sc, 12.0)
def m_dark(sc): _scale_lights(sc, 0.04)
def m_below(sc):
    c = sc["camera"]; c["pos"][2] = sc["primitives"][0]["pos"][2] - 0.35
def m_defocus(sc): sc["camera"].update(fstop=1.4, focus_dist=1.0e4)
def m_shallow(sc): sc["camera"].update(fstop=1.2)
def m_black(sc):
    sc["materials"] += [{"name": "qa_black", "base": [0.012, 0.012, 0.012], "roughness": 0.7}]
    sc["materials"][0]["base"] = [0.012, 0.012, 0.013]; sc["models"][0]["material"] = "qa_black"
    sc["env"]["strength"] *= 0.3
def m_dark_finish(sc):
    sc["materials"] += [{"name": "qa_black", "base": [0.004, 0.004, 0.004], "roughness": 0.9}]; sc["models"][0]["material"] = "qa_black"
def m_float(sc): sc["models"][0]["transform"] = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0.09, 0, 0, 0, 1]
def m_sunk(sc): sc["models"][0]["transform"] = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, -0.035, 0, 0, 0, 1]
def m_noisy(sc): sc["render"].update(spp=1, min_spp=1, adaptive=0)
def m_upside(sc): sc["camera"]["up"] = [0, 0, -1]
def m_tilt(sc): sc["camera"]["roll"] = 17
def m_glass(sc):
    c = sc["camera"]["target"]
    sc["materials"] += [{"name": "qa_glass", "transmission": 1, "ior": 1.5, "roughness": 0}]
    sc["primitives"] += [{"type": "sphere", "name": "glass_ball", "pos": [c[0] + 0.02, c[1] - 0.1, sc["primitives"][0]["pos"][2] + 0.035], "radius": 0.035, "material": "qa_glass"}]
    sc["render"]["transmission_depth"] = 1
def m_mirror(sc): sc["models"][0]["nodes"] = {"slide": {"transform": [1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]}}
def m_empty(sc):
    c = sc["camera"]; d = [c["target"][i] - c["pos"][i] for i in range(3)]
    c["target"] = [c["pos"][0] - d[1], c["pos"][1] + d[0], c["pos"][2] + 0.1]
def m_offcentre(sc):
    c = sc["camera"]; f = np.subtract(c["target"], c["pos"]); r = np.cross(f, [0, 0, 1.0]); r /= np.linalg.norm(r)
    c["target"] = [float(v) for v in np.add(c["target"], r * 0.097)]   # pan: subject lands ~23% left of centre, still fully in frame
def m_cast(sc):
    for l in sc["lights"]:
        l["color"] = [1.0, 0.55, 0.3]
    sc["env"].update(top=[0.9, 0.5, 0.3], bottom=[0.25, 0.14, 0.08])
def m_dup(sc): sc["models"].append(copy.deepcopy(sc["models"][0]))
def m_flat(sc):
    sc["lights"] = []; sc["env"] = {"type": "color", "color": [1, 1, 1], "strength": 1.6}
    sc["materials"] += [{"name": "qa_matte", "base": [0.45, 0.45, 0.45], "roughness": 0.8}]; sc["models"][0]["material"] = "qa_matte"
def m_ortho_tiny(sc):
    c = sc["camera"]; c["ortho_height"] *= 4.0
    f = np.subtract(c["target"], c["pos"]); r = np.cross(f, [0, 0, 1.0]); r /= np.linalg.norm(r)
    c["target"] = [float(v) for v in np.add(c["target"], r * 0.12)]; c["pos"] = [float(v) for v in np.add(c["pos"], r * 0.12)]
def m_inside(sc):
    c = sc["camera"]; c["pos"] = [c["target"][0] + 0.004, c["target"][1] - 0.012, c["target"][2] + 0.005]

# name, base kwargs, mutation, intent, expected code, autofix must converge
CASES = [
    ("good_34", dict(view="34"), None, {"view": "34"}, None, False),
    ("good_front", dict(view="front"), None, {"view": "front", "must_see": ["^slide$", "grip_right"]}, None, False),
    ("good_ortho", dict(view="right", ortho=True), None, {"view": "right"}, None, False),
    ("lights_x12", dict(view="34"), m_blown, None, "EXPOSURE_BLOWN", True),
    ("lights_x0.04", dict(view="34"), m_dark, None, "EXPOSURE_UNDER", True),
    ("camera_below_floor", dict(view="34"), m_below, None, "VIEW_CAMERA_BELOW_FLOOR", True),
    ("wrong_side", dict(view="rear34l"), None, {"view": "34"}, "VIEW_WRONG_SIDE", True),
    ("profile_defocus", dict(view="front", zoom=1.3), m_defocus, {"view": "front"}, "FOCUS_MISSED", True),
    ("shallow_dof", dict(view="34", zoom=1.3), m_shallow, None, "FOCUS_SHALLOW", True),
    ("subject_tiny", dict(view="34", zoom=0.22), None, None, "FRAMING_TOO_SMALL", True),
    ("ortho_tiny", dict(view="right", ortho=True), m_ortho_tiny, {"view": "right"}, "FRAMING_TOO_SMALL", True),
    ("subject_cut_off", dict(view="34", zoom=2.6), None, None, "FRAMING_CUT_OFF", True),
    ("off_centre", dict(view="34"), m_offcentre, None, "FRAMING_OFF_CENTRE", True),
    ("black_on_black", dict(view="34"), m_black, None, "SEPARATION_LOW", True),
    ("dark_finish", dict(view="front"), m_dark_finish, None, "DETAIL_INVISIBLE", False),
    ("floating", dict(view="34"), m_float, None, "GEOM_FLOATING", True),
    ("sunk", dict(view="34"), m_sunk, None, "GEOM_SUNK", True),
    ("spp_1", dict(view="34"), m_noisy, None, "NOISE_HIGH", True),
    ("upside_down", dict(view="34"), m_upside, None, "VIEW_UPSIDE_DOWN", True),
    ("tilted", dict(view="34"), m_tilt, None, "VIEW_TILTED", True),
    ("must_see_hidden", dict(view="front"), None, {"must_see": ["^grip_left$"]}, "VISIBILITY_MUST_SEE_HIDDEN", True),
    ("black_glass", dict(view="34"), m_glass, None, "GLASS_BLACK", True),
    ("mirrored_part", dict(view="34"), m_mirror, None, "GEOM_MIRRORED_NODE", False),
    ("empty_frame", dict(view="34"), m_empty, None, "RENDER_EMPTY", True),
    ("camera_inside", dict(view="34"), m_inside, None, "VIEW_CAMERA_INSIDE", True),
    ("colour_cast", dict(view="34"), m_cast, None, "LIGHT_COLOR_CAST", False),
    ("duplicate_model", dict(view="34"), m_dup, None, "GEOM_DUPLICATE_NODE", False),
    ("flat_light", dict(view="34"), m_flat, None, "LIGHT_FLAT", True),
]


def run_case(name, kw, mut, intent, expect, must_fix):
    sc = base(**kw)
    if mut:
        mut(sc)
    sc = render(sc, name + "_r0")
    rep = qa.analyze(sc, sc["output"]["prefix"], None, intent)
    codes0 = [(i["code"], i["severity"]) for i in rep["issues"]]
    row = {"name": name, "expect": expect, "codes": codes0, "score0": rep["score"], "t": rep["metrics"].get("analysis_seconds", 0), "rounds": 0, "final": None}
    if expect is None:
        row["pass"] = rep["ok"]
        row["note"] = "warnings: " + ",".join(c for c, s in codes0 if s == "warn") if any(s == "warn" for c, s in codes0) else ""
        shutil.copy(sc["output"]["image"], os.path.join(ROOT, "out", "qa_good_%s.png" % name))
        return row, rep
    alias = {"NOISE_HIGH": ("NOISE_HIGH", "NOISE_DENOISED_HEAVY")}.get(expect, (expect,))   # with a denoising core the same break shows as the latter
    fired = any(c in alias for c, _ in codes0)
    row["fired"] = fired
    first_img = sc["output"]["image"]
    cur, r = sc, rep
    for k in range(1, 4):
        new, rr = autofix.apply(cur, r)
        if rr == "none":
            break
        new = render(new, "%s_r%d" % (name, k), rr, cur["output"]["prefix"])
        cur = new; r = qa.analyze(cur, cur["output"]["prefix"], None, intent); row["rounds"] = k
        if r["ok"] and not any(i.get("fix") for i in r["issues"] if i["severity"] != "info"):
            break
    gone = not any(i["code"] in alias for i in r["issues"])
    row["final"] = [(i["code"], i["severity"]) for i in r["issues"] if i["severity"] != "info"]
    row["score1"] = r["score"]; row["fixed"] = bool(r["ok"] and gone)
    row["pass"] = fired and (row["fixed"] or not must_fix)
    row["note"] = "" if must_fix else "detect-only" + (" (fixed anyway)" if row["fixed"] and row["rounds"] else "")
    shutil.copy(first_img, os.path.join(ROOT, "out", "qa_before_%s.png" % name))
    if row["rounds"]:
        shutil.copy(cur["output"]["image"], os.path.join(ROOT, "out", "qa_after_%s.png" % name))
    return row, r


def synthetic_checks():
    """Checks that need no render: NaN detection, missing AOVs, describe() length, autofix damping."""
    rows = []
    src = os.path.join(OUT, "good_34_r0")
    if os.path.exists(src + ".beauty.npy"):
        sc = json.load(open(src + ".core.json"))
        for a in ("beauty", "alpha", "albedo", "normal", "depth", "variance", "nsamples", "objid"):
            shutil.copy("%s.%s.npy" % (src, a), os.path.join(OUT, "nan.%s.npy" % a))
        b = np.load(os.path.join(OUT, "nan.beauty.npy")); b[40:60, 50:90] = np.nan; np.save(os.path.join(OUT, "nan.beauty.npy"), b)
        sc["output"]["prefix"] = os.path.join(OUT, "nan"); sc["output"]["stats"] = src + ".stats.json"
        r = qa.analyze(sc, sc["output"]["prefix"])
        rows.append(("synthetic_nan", any(i["code"] == "RENDER_NAN" for i in r["issues"])))
        r = qa.analyze(sc, os.path.join(OUT, "does_not_exist"))
        rows.append(("missing_aovs", any(i["code"] == "RENDER_MISSING" for i in r["issues"]) and not r["ok"]))
        sc = json.load(open(src + ".core.json")); r = qa.analyze(sc, src)
        rows.append(("describe_le_12_lines", len(qa.describe(r).splitlines()) <= 12))
        # damping: feed alternating exposure fixes, the applied step must shrink and the loop must stop
        fake = lambda d: {"issues": [{"code": "EXPOSURE_BLOWN", "severity": "error", "fix": {"action": "exposure_ev", "delta_ev": d, "rerender": "post"}}]}
        cur = sc; steps = []
        for k in range(8):
            cur, rr = autofix.apply(cur, fake(-1.0 if k % 2 == 0 else 1.0))
            steps.append((rr, cur["post"]["exposure"]))
        applied = [abs(e["detail"]["delta_ev"]) for e in cur["_autofix_log"] if not e.get("skipped")]
        rows.append(("autofix_damps_oscillation", all(a >= b for a, b in zip(applied, applied[1:])) and applied[-1] < 0.1 and steps[-1][0] == "none"))
        new, rr = autofix.apply(sc, {"issues": []}); rows.append(("autofix_noop_is_none", rr == "none" and "_autofix_log" not in sc))
    return rows


def backdrop_checks():
    """The separation fix on a dark wooden table: it must keep the wood brown and unclipped, a blown-out backdrop must be
    an error, and a fix that causes one must be reverted. (0.3.0 turned the table flat yellow and scored it 89.)"""
    from setpiece import scene as front
    rows = []; path = os.path.join(OUT, "wood_window.png")
    spec = {"subject": os.path.join(ROOT, MODEL), "shot": "hero", "stage": "wood_table", "lighting": {"rig": "window_light"},
            "quality": "draft", "size": [480, 360], "keep_aovs": True, "output": path}
    hue = lambda c: np.array(c, float) / max(c)
    stage = lambda sc: next(m for m in sc["materials"] if m["name"] == "stage_table")
    check = lambda sc: qa.analyze(sc, sc["output"]["prefix"])

    front.render(dict(spec, qa={"rounds": 0})); before = json.load(open(path + ".core.json")); first = check(before)
    res, _ = front.render(dict(spec, qa={"rounds": 2})); after = json.load(open(path + ".core.json"))
    m = check(after)["metrics"]
    rows.append(("separation_fix_ran", any("SEPARATION_LOW" in (e.get("code") or "") for e in after.get("_autofix_log", []))))
    rows.append(("separation_fix_keeps_hue", bool(np.allclose(hue(stage(before)["base"]), hue(stage(after)["base"]), atol=0.01))))
    rows.append(("separation_fix_does_not_clip", m["clip_frac_background"] < 0.1 and res["status"] != "qa_errors"))

    real = autofix.apply

    def blow(sc, report):   # what 0.3.0 did: the rim light plus a full-strength, per-channel clamped lift of the wood
        new, _ = real(sc, report); stage(new)["base"] = [0.9, 0.9, 0.52]
        return new, "full"
    blown = render(blow(before, first)[0], "wood_blown"); rep = check(blown)
    rows.append(("blown_backdrop_is_error", any(i["code"] == "EXPOSURE_BACKGROUND_BLOWN" and i["severity"] == "error" for i in rep["issues"])))
    try:
        autofix.apply = blow
        res, _ = front.render(dict(spec, qa={"rounds": 1}))
    finally:
        autofix.apply = real
    kept = json.load(open(path + ".core.json"))
    rows.append(("blown_backdrop_fix_reverted", stage(kept)["base"] == stage(before)["base"] and any(w.get("code") == "autofix_reverted" for w in res["warnings"])))
    return rows


def main():
    global ARGS
    ap = argparse.ArgumentParser(); ap.add_argument("--only", default=""); ap.add_argument("--size", type=int, default=330)
    ap.add_argument("--spp", type=int, default=16); ap.add_argument("--fresh", action="store_true"); ap.add_argument("-v", action="store_true")
    ARGS = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    only = [s for s in ARGS.only.split(",") if s]
    rows = []; t0 = time.time()
    for c in CASES:
        if only and c[0] not in only:
            continue
        row, rep = run_case(*c)
        rows.append(row)
        if ARGS.v:
            print(qa.describe(rep)); print()
        print("%-4s %-20s expect %-27s fired=%-5s rounds=%d score %s->%s %s  got0=%s  final=%s" % (
            "PASS" if row["pass"] else "FAIL", row["name"], row["expect"] or "(no errors)", row.get("fired", "-"), row["rounds"], row["score0"], row.get("score1", "-"),
            row.get("note", ""), ",".join("%s%s" % (c_, "" if s == "error" else "(" + s[0] + ")") for c_, s in row["codes"] if s != "info"),
            "-" if row["final"] is None else ",".join(c_ for c_, s in row["final"]) or "clean"), flush=True)
    syn = ([] if only else synthetic_checks()) + (backdrop_checks() if not only or "backdrop" in only else [])
    for n, ok in syn:
        print("%-4s %-20s" % ("PASS" if ok else "FAIL", n))
    npass = sum(r["pass"] for r in rows) + sum(ok for _, ok in syn); n = len(rows) + len(syn)
    print("\n%d/%d passed in %.0f s (mean analysis time %.3f s per frame)" % (npass, n, time.time() - t0, float(np.mean([r["t"] for r in rows])) if rows else 0))
    return 0 if npass == n else 1


if __name__ == "__main__":
    sys.exit(main())
