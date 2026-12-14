#!/usr/bin/env python3
"""UX sweep: every name that `setpiece spec` prints must resolve.

Iterates all shots, stages, lighting rigs, environments, looks, effects, sets and quality presets through the same
resolve path as `setpiece render --dry-run` (no pre-pass, nothing traced), plus a sample of the material presets, and
checks the error paths an LLM caller hits most (typos, misplaced keys, numbers as strings).

    python3 tests/ux_names_sweep.py [--model path.glb] [--only shots,stages,...] [--json]

Exit code 0 = every name resolves without an unknown_* / *_failed / *_skipped warning. Takes about 10-20 s.
"""
import argparse, json, os, shutil, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from setpiece import scene as SC, shots as S, stages as ST, materials as M, glb   # noqa: E402

BAD = ("unknown_", "rig_failed", "effect_skipped", "set_failed", "name_corrected", "material_rule_unused", "qa_failed")


def pick_model(arg):
    if arg:
        return arg
    for c in ("models/samples/m1911.glb",):
        if os.path.isfile(c):
            return c
    av = glb.available_models()
    if not av:
        sys.exit("no model found: pass --model path.glb")
    return os.path.join(ROOT, av[0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model"); ap.add_argument("--only", default=""); ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    model = pick_model(a.model)
    tmp = tempfile.mkdtemp(prefix="setpiece_sweep_")
    only = set(x for x in a.only.split(",") if x)
    try:
        import setpiece.sets as SETS
        set_names = sorted(SETS.SETS) + sorted(getattr(SETS, "ALIASES", {}))
    except Exception:
        set_names = []
    groups = {
        "shots": [({"shot": n}, n) for n in S.names() if not S.SHOTS[n].get("grid")],
        "stages": [({"stage": n}, n) for n in ST.names()],
        "lighting": [({"lighting": n}, n) for n in sorted(SC.rig_names())],
        "environments": [({"environment": n}, n) for n in sorted(SC.env_library())],
        "looks": [({"look": n}, n) for n in sorted(SC.look_library())],
        "quality": [({"quality": n}, n) for n in SC.QUALITY],
        "effects": [({"effects": [{"type": n}]}, n) for n in sorted(SC.effect_names())],
        "sets": [({"set": n}, n) for n in set_names],
        "azimuth_names": [({"view": {"azimuth": n}}, n) for n in S.AZIMUTH_NAMES],
        "sizes": [({"size": n}, n) for n in S.SIZE_NAMES],
    }
    rows, fails = [], []
    t_all = time.time()
    for gname, cases in groups.items():
        if only and gname not in only:
            continue
        for extra, name in cases:
            spec = dict({"subject": model, "quality": "preview", "output": os.path.join(tmp, "%s_%s.png" % (gname, name))}, **extra)
            t0 = time.time()
            try:
                r = SC.resolve(spec, ROOT, do_prepass=False)
                bad = [w for w in r["warnings"] if any(str(w.get("code", "")).startswith(b) for b in BAD)]
                used = {"lighting": str(r.get("lighting", "")).replace(" (built-in)", "")}.get(gname)
                if used is not None and used != name:
                    bad.append({"code": "fallback", "message": "asked for '%s', got '%s'" % (name, used)})
                ok, detail = not bad, "; ".join("%s: %s" % (w.get("code"), str(w.get("message"))[:140]) for w in bad)
            except SC.SpecError as e:
                ok, detail = False, "SpecError %s: %s" % (e.payload.get("code"), str(e)[:160])
            except Exception as e:
                ok, detail = False, "%s: %s" % (type(e).__name__, str(e)[:160])
            rows.append({"group": gname, "name": name, "ok": ok, "seconds": round(time.time() - t0, 2), "detail": detail})
            if not ok:
                fails.append(rows[-1])
    # material presets: every preset must expand to a core material (cheap, no resolve per preset)
    if not only or "materials" in only:
        lib = M.library()
        names = sorted(lib)
        for k in range(0, len(names), 40):
            chunk = names[k:k + 40]
            t0 = time.time()
            spec = {"subject": model, "quality": "preview", "output": os.path.join(tmp, "mat_%d.png" % k), "auto_materials": False,
                    "materials": {"*": chunk[0]}}
            try:
                for n in chunk:
                    spec["materials"] = {"*": n}
                    SC.resolve(spec, ROOT, do_prepass=False)
                rows.append({"group": "materials", "name": "%s .. %s (%d)" % (chunk[0], chunk[-1], len(chunk)), "ok": True, "seconds": round(time.time() - t0, 2), "detail": ""})
            except Exception as e:
                rows.append({"group": "materials", "name": n, "ok": False, "seconds": round(time.time() - t0, 2), "detail": "%s: %s" % (type(e).__name__, str(e)[:160])})
                fails.append(rows[-1])
    # error paths: the message must name the exact fix
    if not only or "errors" in only:
        def expect(label, spec, code, needle):
            try:
                r = SC.resolve(dict({"subject": model, "quality": "preview", "output": os.path.join(tmp, "e.png")}, **spec), ROOT, do_prepass=False)
                got = [w for w in r["warnings"] if w.get("code") == code]
                ok = bool(got) and needle in json.dumps(got)
                detail = "" if ok else "expected warning %s containing %r, got %s" % (code, needle, [w.get("code") for w in r["warnings"]])
            except SC.SpecError as e:
                ok = e.payload.get("code") == code and needle in json.dumps(e.payload)
                detail = "" if ok else "expected %s containing %r, got %s" % (code, needle, json.dumps(e.payload)[:200])
            rows.append({"group": "errors", "name": label, "ok": ok, "seconds": 0, "detail": detail})
            if not ok:
                fails.append(rows[-1])
        expect("shot typo", {"shot": "heroo"}, "unknown_shot", '"hero"')
        expect("stage typo", {"stage": "seamles_white"}, "unknown_stage", "seamless_white")
        expect("rig typo corrected", {"lighting": "product_drak"}, "name_corrected", "product_dark")
        expect("look typo corrected", {"look": "filmic-warm"}, "name_corrected", "filmic_warm")
        expect("rig unknown", {"lighting": "zzzz"}, "unknown_rig", "valid")
        expect("effect typo corrected", {"effects": [{"type": "hazee"}]}, "name_corrected", "haze")
        expect("effect unknown", {"effects": [{"type": "qqqq"}]}, "unknown_effect", "valid")
        expect("view key at top level", {"azimuth": 90}, "misplaced_scene_key", '"view"')
        expect("alias key", {"camera": {}}, "unknown_scene_key", "view")
        expect("numbers as strings", {"view": {"azimuth": "90"}, "size": ["600", "400"]}, "numbers_as_strings", "view.azimuth")
        expect("radians", {"view": {"azimuth": 1.5708}}, "angle_looks_like_radians", "90")
        expect("preset typo", {"materials": {".*": "parkerised_worn"}}, "unknown_material", "parkerized_worn")
        expect("rule matches nothing", {"materials": {"no_such_part.*": "walnut"}}, "material_rule_unused", "valid")
        expect("missing model", {"subject": "models/nope.glb"}, "model_not_found", "available")
        expect("view key typo", {"view": {"fil": 0.5}}, "unknown_view_key", "fill")
        expect("elevation out of range", {"view": {"elevation": 120}}, "bad_value", "-89..90")
    shutil.rmtree(tmp, ignore_errors=True)
    summary = {}
    for r in rows:
        g = summary.setdefault(r["group"], {"ok": 0, "fail": 0})
        g["ok" if r["ok"] else "fail"] += 1
    if a.json:
        print(json.dumps({"ok": not fails, "seconds": round(time.time() - t_all, 1), "summary": summary, "failures": fails}))
    else:
        for g, c in summary.items():
            print("%-14s %3d ok  %3d fail" % (g, c["ok"], c["fail"]))
        for f in fails:
            print("FAIL %s/%s: %s" % (f["group"], f["name"], f["detail"]))
        print("%s (%d names, %.1fs)" % ("PASS" if not fails else "FAIL", len(rows), time.time() - t_all))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
