"""Smoke test for setpiece.sets: builds every set around a subject and renders it through the low-level core.

    python3 tests/sets_smoke.py [set ...] [--subject standin|bust|m16|m16_flat|camera] [--size 480] [--spp 8]
                                [--zoom 0.5] [--az A] [--el E] [--fov 32] [--haze] [--opt key=json] [--tag t] [--sheet]

Images go to out/sets_<set>_<subject><tag>.png; --sheet assembles out/sets_sheet.png from every out/sets_*.png.
Run with SETPIECE_THREADS=1 nice on the shared machine. Exit code 1 when a build or render fails.
"""
import argparse, glob, json, math, os, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import numpy as np
from setpiece import sets as S, core, quick

OUT = os.path.join(ROOT, "out")
RX90 = [1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1]          # lay a model on its side (Y -> Z)


def standin(kind):
    """Small stand-in GLBs made with the set kit: bust (0.55 m), long (1 m rifle-like bar), small (14 cm camera-like)."""
    path = os.path.join(S.ASSETS, "standin_%s.glb" % kind)
    if os.path.exists(path):
        return path
    c = S._Ctx("standin", [0, 0, 0], 1, 0, 1, {})
    if kind == "bust":
        c.add("standin", "set_wall_plaster_white", S.lathe([(0, 0), (0.13, 0), (0.13, 0.03), (0.08, 0.06), (0.075, 0.1), (0.17, 0.16), (0.2, 0.25), (0.12, 0.31), (0.06, 0.34), (0.06, 0.38),
                                                           (0.09, 0.42), (0.105, 0.48), (0.09, 0.53), (0.05, 0.56), (0, 0.565)], 40))
    elif kind == "long":
        c.add("standin", "set_wall_plaster_white", S.box([1.0, 0.045, 0.06], (0.5, 0, 0.17), 0.006), S.box([0.26, 0.04, 0.12], (0.13, 0, 0.12), 0.01), S.box([0.05, 0.03, 0.17], (0.42, 0, 0.085), 0.006))
    else:
        c.add("standin", "set_wall_plaster_white", S.box([0.14, 0.06, 0.09], (0, 0.02, 0.045), 0.006), S.xf(S.lathe([(0, 0), (0.032, 0), (0.034, 0.06), (0, 0.06)], 28), rx=90, t=(0, -0.01, 0.045)))
    S._export_glb(c, path)
    return path


SUBJECTS = {
    "standin": lambda: [(standin("bust"), None)], "long": lambda: [(standin("long"), None)], "small": lambda: [(standin("small"), None)],
    "bust": lambda: [(os.path.join(ROOT, "models/bust_a/bust_a.glb"), None)],
    "m16": lambda: [(os.path.join(ROOT, "models/m16/m16.glb"), None)],
    "m16_flat": lambda: [(os.path.join(ROOT, "models/m16/m16.glb"), RX90)],
    "camera": lambda: [(os.path.join(ROOT, "models/camera_body/camera_body.glb"), None), (os.path.join(ROOT, "models/camera_lens/camera_lens.glb"), None)],
}
DEFAULT_SUBJECT = {"workshop_bench": "long", "armory_rack": "long", "desk_scene": "small", "shelf_display": "small", "museum_vitrine": "small"}


def bounds(files):
    lo, hi = np.full(3, 1e30), np.full(3, -1e30)
    for f, M in files:
        b = np.array(core.info(f)["bbox"], float)
        cs = np.array([[b[i][0], b[j][1], b[k][2]] for i in (0, 1) for j in (0, 1) for k in (0, 1)])
        if M is not None:
            M4 = np.array(M, float).reshape(4, 4); cs = cs @ M4[:3, :3].T + M4[:3, 3]
        lo = np.minimum(lo, cs.min(0)); hi = np.maximum(hi, cs.max(0))
    return lo, hi


def compose(name, subject="standin", size=480, spp=8, zoom=0.5, az=None, el=None, fov=32.0, haze=False, opts=None, out=None, seed=1):
    """-> (core scene dict, set dict). The subject stays where it was modelled; the set is built around it."""
    files = SUBJECTS[subject]()
    lo, hi = bounds(files)
    ctr = (lo + hi) / 2; R = float(np.linalg.norm(hi - lo) / 2)
    o = dict(opts or {}); o.setdefault("subject_size", [float(x) for x in hi - lo]); o.setdefault("subject_files", [(f, M) for f, M in files if os.path.getsize(f) < 40e6])
    vd = None
    if az is not None:          # an explicit camera azimuth exercises yaw="auto" (the set turns to keep the camera on its open side)
        vd = [-math.sin(math.radians(az)), math.cos(math.radians(az)), 0.0]
    if vd is not None:
        o.setdefault("camera_distance", R / math.sin(math.radians(fov) / 2) * 1.05 / zoom)
    st = S.build_set(name, ctr, R, float(lo[2]), view_dir=vd, seed=seed, **o)
    h = st["camera_hints"]
    az = h.get("best", {}).get("azimuth", 25) if az is None else az
    el = h.get("best", {}).get("elevation", 10) if el is None else el
    a, e = math.radians(az), math.radians(el)
    d = np.array([math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)])
    dist = min(R / math.sin(math.radians(fov) / 2) * 1.05 / zoom, h.get("max_distance", 1e9))
    out = out or os.path.join(OUT, "sets_%s_%s.png" % (name, subject))
    scene = {
        "render": {"width": int(size), "height": int(size / 1.5), "spp": spp, "max_depth": 8 if h.get("glass") else 5, "adaptive": 0.03, "min_spp": 4, "seed": seed},
        "camera": {"pos": [float(x) for x in ctr + d * dist], "target": [float(x) for x in ctr], "fov": fov},
        "models": [dict({"file": f}, **({"transform": M} if M is not None else {})) for f, M in files] + st["models"],
        "materials": S.resolve_materials(st["materials"]), "primitives": st["primitives"], "lights": st["lights"], "env": st["env"],
        "post": {"exposure": 0.0, "tonemap": "filmic"},
        "output": {"image": os.path.abspath(out), "stats": os.path.abspath(out) + ".stats.json"},
    }
    if haze and st["volumes"]:
        scene["volumes"] = st["volumes"]
    return scene, st


def render(scene, path):
    with open(path, "w") as f:
        json.dump(scene, f)
    t = time.time()
    r = subprocess.run([core.core_path(), "render", path], capture_output=True, text=True, env=dict(os.environ, SETPIECE_THREADS=os.environ.get("SETPIECE_THREADS", "1")))
    warn = [l for l in r.stderr.splitlines() if "warn" in l.lower() or "error" in l.lower()]
    return r.returncode, time.time() - t, warn


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("sets", nargs="*"); ap.add_argument("--subject", default=None); ap.add_argument("--size", type=int, default=480); ap.add_argument("--spp", type=int, default=8)
    ap.add_argument("--zoom", type=float, default=0.5); ap.add_argument("--az", type=float, default=None); ap.add_argument("--el", type=float, default=None)
    ap.add_argument("--fov", type=float, default=32.0); ap.add_argument("--haze", action="store_true"); ap.add_argument("--opt", action="append", default=[])
    ap.add_argument("--tag", default=""); ap.add_argument("--sheet", action="store_true"); ap.add_argument("--build-only", action="store_true")
    a = ap.parse_args(argv)
    opts = {}
    for kv in a.opt:
        k, _, v = kv.partition("=")
        try: opts[k] = json.loads(v)
        except ValueError: opts[k] = v
    bad = 0
    os.makedirs(OUT, exist_ok=True)
    for name in (a.sets or list(S.SETS)):
        subj = a.subject or DEFAULT_SUBJECT.get(name, "standin")
        out = os.path.join(OUT, "sets_%s_%s%s.png" % (name, subj, a.tag))
        try:
            scene, st = compose(name, subj, a.size, a.spp, a.zoom, a.az, a.el, a.fov, a.haze, opts, out)
        except Exception as e:
            print("FAIL build %s: %r" % (name, e)); bad += 1; continue
        assert st["stats"]["triangles"] <= 300000, "triangle budget exceeded"
        if a.build_only:
            print("ok   %-20s %6d tris %2d nodes %d lights" % (name, st["stats"]["triangles"], st["stats"]["nodes"], len(st["lights"]))); continue
        rc, dt, warn = render(scene, out[:-4] + ".json")
        ok = rc == 0 and os.path.exists(out)
        bad += 0 if ok else 1
        print("%s %-20s %-8s %6d tris %5.1fs %s %s" % ("ok  " if ok else "FAIL", name, subj, st["stats"]["triangles"], dt, os.path.relpath(out, ROOT), "; ".join(warn[:3])))
    if a.sheet:
        from setpiece import scene as SC
        imgs = sorted(glob.glob(os.path.join(OUT, "sets_*_*.png")))
        imgs = [i for i in imgs if not i.endswith("sets_sheet.png")]
        SC.sheet(imgs, os.path.join(OUT, "sets_sheet.png"), labels=[os.path.basename(i)[5:-4] for i in imgs], cols=4)
        print("sheet", os.path.join(OUT, "sets_sheet.png"), len(imgs))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
