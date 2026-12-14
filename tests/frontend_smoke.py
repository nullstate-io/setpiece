#!/usr/bin/env python3
"""Front-end smoke test: renders a few tiny scenes end-to-end through the CLI and validates the JSON results.

    python3 tests/frontend_smoke.py            # exit 0 = pass
Also checks the error contract (unknown key -> exit 2 with did_you_mean) and that framing is tight and centred.
"""
import json, os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PISTOL = "models/samples/m1911.glb"
OUT = os.path.join(ROOT, "out")
fails = []


def setpiece(*args, stdin=None):
    r = subprocess.run([sys.executable, "-m", "setpiece"] + list(args), capture_output=True, text=True, cwd=ROOT, input=stdin)
    lines = [l for l in r.stdout.splitlines() if l.strip()]
    try:
        assert len(lines) == 1, "stdout must be exactly one JSON line, got %d" % len(lines)
        return r.returncode, json.loads(lines[0]), r.stderr
    except Exception as e:
        return r.returncode, {"_parse_error": str(e), "_stdout": r.stdout[:300]}, r.stderr


def check(cond, msg):
    if not cond:
        fails.append(msg)
        print("FAIL:", msg)


def render(name, scene):
    scene = dict(scene, subject=PISTOL, size=[360, 240], quality={"preset": "draft", "scale": 1.0}, output=os.path.join(OUT, "frontend_smoke_%s.png" % name))
    path = os.path.join(tempfile.gettempdir(), "setpiece_smoke_%s.json" % name)
    with open(path, "w") as f:
        json.dump(scene, f)
    code, res, err = setpiece("render", path)
    check(code in (0, 3), "%s: exit code %s (%s)" % (name, code, json.dumps(res)[:300]))
    check(res.get("ok") is True, "%s: ok is not true" % name)
    if not res.get("ok"):
        return res
    check(os.path.isfile(res["image"]) and os.path.getsize(res["image"]) > 1000, "%s: image missing/empty" % name)
    check(res["size"] == [360, 240], "%s: size %s" % (name, res.get("size")))
    check(os.path.isfile(res["core_scene"]), "%s: core scene not written" % name)
    for k in ("seconds", "camera", "materials", "warnings", "subject", "stats"):
        check(k in res, "%s: result lacks '%s'" % (name, k))
    check("assigned" in res["materials"] and "unmatched" in res["materials"], "%s: materials report incomplete" % name)
    x0, x1, y0, y1 = res["camera"]["framed_bounds_ndc"]
    fill = max((x1 - x0) / 2, (y1 - y0) / 2)
    want = res["camera"].get("fill_requested", None)
    check(abs((x0 + x1) / 2) < 0.03 and abs((y0 + y1) / 2) < 0.03, "%s: subject not centred %s" % (name, [x0, x1, y0, y1]))
    check(0.6 < fill < 0.95, "%s: fill %.3f outside 0.6..0.95" % (name, fill))
    cov = res["stats"].get("coverage", 1)
    check(cov > 0.02, "%s: coverage %.3f - subject not in frame?" % (name, cov))
    print("ok  %-16s %5.1fs  fill %.2f  qa %s  warnings %s" % (name, res["seconds"]["total"], fill, (res.get("qa") or {}).get("score"), [w["code"] for w in res["warnings"]]))
    return res


def main():
    r = render("hero", {"shot": "hero"})
    r = render("profile_explode", {"shot": "catalog_profile", "explode": {"amount": 1.0, "groups": {"slide": [0, 0, 0.04], "mag_.*": [0, 0, -0.04]}}})
    if r.get("ok"):
        cs = json.load(open(r["core_scene"]))
        check("slide" in cs["models"][0].get("nodes", {}), "explode: no node transform for 'slide'")
        check(abs(r["camera"]["elevation"]) < 1e-6 and r["camera"]["azimuth"] in (0.0, 90.0), "catalog_profile: not a dead-on broadside view")
    r = render("section", {"shot": "section", "section": {"axis": "-y"}})
    if r.get("ok"):
        cs = json.load(open(r["core_scene"]))
        check(cs.get("clip_plane", {}).get("normal") == [0.0, -1.0, 0.0], "section: clip plane missing/wrong: %s" % cs.get("clip_plane"))
    # error contract
    code, res, _ = setpiece("render", "-", stdin=json.dumps({"subject": PISTOL, "shto": "hero"}))
    check(code == 2 and res.get("ok") is False and "shot" in res["error"].get("did_you_mean", []), "unknown key must exit 2 with did_you_mean: %s %s" % (code, res))
    code, res, _ = setpiece("render", "-", stdin=json.dumps({"subject": PISTOL, "shot": "heroo"}))
    check(code == 2 and res["error"].get("did_you_mean", [None])[0] == "hero", "unknown shot must suggest 'hero'")
    code, res, _ = setpiece("render", "-", stdin=json.dumps({"subject": PISTOL, "materials": {"walnut": "walnut_oild"}}))
    check(code == 2 and res["error"]["code"] == "unknown_material", "unknown material preset must exit 2")
    code, res, _ = setpiece("info", PISTOL)
    check(code == 0 and res.get("node_count", 0) > 5 and "auto_materials" in res, "info failed")
    code, res, _ = setpiece("materials", "walnut")
    check(code == 0 and res.get("count", 0) >= 1, "materials search failed")
    r = subprocess.run([sys.executable, "-m", "setpiece", "spec", "shots"], capture_output=True, text=True, cwd=ROOT)
    check(r.returncode == 0 and "catalog_profile" in r.stdout and "glamour_glass" in r.stdout, "spec shots incomplete")
    # several particle effects in one scene: every one of them must reach the core (the second used to be dropped)
    path = os.path.join(tempfile.gettempdir(), "setpiece_smoke_fx.json")
    with open(path, "w") as f:
        json.dump({"subject": PISTOL, "size": [240, 160], "quality": "preview", "qa": False, "output": os.path.join(OUT, "frontend_smoke_fx.png"),
                   "effects": [{"type": "sparks"}, {"type": "confetti"}, {"type": "snow"}]}, f)
    code, res, _ = setpiece("render", path)
    check(code == 0 and res.get("ok") is True, "three particle effects: render failed (%s)" % json.dumps(res)[:200])
    if res.get("ok"):
        core = json.load(open(res["core_scene"])); p_ = core.get("particles")
        n_sets = len(p_["sets"]) if isinstance(p_, dict) and "sets" in p_ else (len(p_) if isinstance(p_, list) else int(bool(p_)))
        check(n_sets == 3, "three particle effects: the core scene holds %d particle set(s)" % n_sets)
    # standard quality: problems are fixed on a small scout render, the full-size trace runs once
    path = os.path.join(tempfile.gettempdir(), "setpiece_smoke_scout.json")
    with open(path, "w") as f:
        json.dump({"subject": PISTOL, "size": [720, 480], "quality": {"preset": "standard", "spp": 2, "min_spp": 2}, "view": {"dof": "shallow"},
                   "output": os.path.join(OUT, "frontend_smoke_scout.png")}, f)
    code, res, _ = setpiece("render", path)
    check(res.get("ok") is True and "scout" in (res.get("seconds") or {}), "standard quality must run a scout pass: %s" % json.dumps(res.get("seconds")))
    if res.get("ok"):
        full = [f_ for f_ in (res.get("qa") or {}).get("fixes", []) if f_.get("rerender") == "full" and f_.get("stage") != "scout"]
        check(len(full) <= 1, "standard quality re-traced the full image %d times" % len(full))
        check(not os.path.exists(os.path.join(OUT, "frontend_smoke_scout.scout.png")), "scout image was left behind")
    print("FAILED (%d)" % len(fails) if fails else "PASS")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
