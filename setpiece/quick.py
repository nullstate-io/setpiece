"""Quick look-dev render of one or more GLB files with automatic framing and a neutral studio rig.

    python3 -m setpiece.quick model.glb [more.glb ...] -o out.png [--view 34|front|back|left|right|top|low34|rear34]
                          [--size 900] [--spp 12] [--ortho] [--floor] [--clip x|y|z[:offset_m]] [--zoom 1.0]

Views are named from the SUBJECT's point of view in a Z-up world where the subject's front faces -Y:
front = camera at -Y looking +Y;  right = camera at +X;  34 = front-right three-quarter from slightly above.
This is a temporary helper: the full front end (`setpiece` CLI) supersedes it.
"""
import argparse, json, math, os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "setpiece_core"))

VIEWS = {  # azimuth (deg, 0 = camera at -Y, positive toward +X), elevation
    "front": (0, 4), "back": (180, 4), "right": (90, 4), "left": (-90, 4), "top": (0, 89),
    "34": (35, 18), "34l": (-35, 18), "low34": (35, -8), "rear34": (145, 18), "rear34l": (-145, 18), "high34": (35, 40),
}

def glb_info(path):
    out = subprocess.run([CORE, "info", path], capture_output=True, text=True, check=True).stdout
    return json.loads(out)

def build_scene(files, out, view="34", size=900, spp=12, ortho=False, floor=True, clip=None, zoom=1.0, aspect=1.5, extra=None):
    infos = [glb_info(f) for f in files]
    lo = [min(i["bbox"][0][k] for i in infos) for k in range(3)]
    hi = [max(i["bbox"][1][k] for i in infos) for k in range(3)]
    ctr = [(a + b) / 2 for a, b in zip(lo, hi)]
    ext = [b - a for a, b in zip(lo, hi)]
    R = 0.5 * math.sqrt(sum(e * e for e in ext))
    az, el = VIEWS.get(view, VIEWS["34"])
    az, el = math.radians(az), math.radians(el)
    d = [math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)]
    fov = 24.0
    dist = R / math.sin(math.radians(fov) / 2) * 1.05 / zoom
    cam = {"pos": [ctr[i] + d[i] * dist for i in range(3)], "target": ctr, "fov": fov}
    if ortho:
        cam.update(type="ortho", ortho_height=2 * R * 1.08 / zoom / max(1.0, 1.0))
    def L(name, daz, delev, dmul, size_mul, power):
        a = az + math.radians(daz); e = math.radians(delev)
        p = [ctr[0] + math.sin(a) * math.cos(e) * R * dmul, ctr[1] - math.cos(a) * math.cos(e) * R * dmul, ctr[2] + math.sin(e) * R * dmul]
        return {"type": "rect", "name": name, "pos": p, "target": ctr, "size": [R * size_mul, R * size_mul], "power": power * R * R}
    scene = {
        "render": {"width": int(size), "height": int(size / aspect), "spp": spp, "max_depth": 5, "adaptive": 0.03, "min_spp": 4},
        "camera": cam,
        "models": [{"file": os.path.abspath(f)} for f in files],
        "materials": [{"name": "setpiece_floor", "base": [0.42, 0.42, 0.44], "roughness": 0.55}],
        "primitives": ([{"type": "cyc", "name": "backdrop", "pos": [ctr[0], ctr[1], lo[2] - 1e-4 * R], "yaw": math.degrees(az),
                         "width": 40 * R, "depth": 5 * R, "front": 30 * R, "height": 30 * R, "radius": 3 * R, "material": "setpiece_floor"}] if floor else []),
        "lights": [L("key", -40, 45, 3.2, 2.2, 55), L("fill", 55, 15, 3.5, 3.0, 14), L("rim", 160, 40, 3.2, 1.6, 40)],
        "env": {"type": "gradient", "top": [0.9, 0.92, 1.0], "bottom": [0.25, 0.25, 0.27], "strength": 0.45,
                "background": {"mode": "env" if floor else "gradient", "top": [0.75, 0.76, 0.78], "bottom": [0.5, 0.5, 0.52]}},
        "post": {"exposure": 0.0, "tonemap": "filmic"},
        "output": {"image": os.path.abspath(out), "stats": os.path.abspath(out) + ".stats.json"},
    }
    if clip:
        axis, _, off = clip.partition(":")
        n = {"x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1], "-x": [-1, 0, 0], "-y": [0, -1, 0], "-z": [0, 0, -1]}[axis]
        o = float(off) if off else 0.0
        scene["clip_plane"] = {"normal": n, "point": [ctr[i] + n[i] * o for i in range(3)]}
    if extra:
        scene.update(extra)
    return scene

def render(scene, keep_json=None):
    path = keep_json or tempfile.mktemp(suffix=".json", prefix="setpiece_")
    with open(path, "w") as f:
        json.dump(scene, f)
    r = subprocess.run([CORE, "render", path], capture_output=True, text=True)
    sys.stderr.write(r.stderr)
    if not keep_json:
        os.unlink(path)
    return r.returncode

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+"); ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--view", default="34"); ap.add_argument("--size", type=int, default=900); ap.add_argument("--spp", type=int, default=12)
    ap.add_argument("--ortho", action="store_true"); ap.add_argument("--no-floor", action="store_true")
    ap.add_argument("--clip", default=None); ap.add_argument("--zoom", type=float, default=1.0); ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)
    sc = build_scene(a.files, a.out, a.view, a.size, a.spp, a.ortho, not a.no_floor, a.clip, a.zoom)
    return render(sc, a.json)

if __name__ == "__main__":
    sys.exit(main())
