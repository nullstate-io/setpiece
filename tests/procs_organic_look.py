"""Look-dev helper for the organic procedural layers.
    python3 tests/procs_organic_look.py bust [view] [zoom] [size] [spp]   -> out/procs_organic_bust_<view>.png (marble bust)
    python3 tests/procs_organic_look.py swatch name1,name2,... [size] [spp] [radius_m] -> out/procs_organic_sw.png (sphere+box per preset)
Uses SETPIECE_CORE or build/procs_organic/setpiece_core.
"""
import json, os, subprocess, sys, math
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SETPIECE_CORE", os.path.join(ROOT, "build", "procs_organic", "setpiece_core"))
os.environ.setdefault("SETPIECE_THREADS", "1")
from setpiece import quick
CORE = os.environ["SETPIECE_CORE"]

def presets():
    with open(os.path.join(ROOT, "setpiece", "data", "materials_organic.json")) as f:
        return json.load(f)["materials"]

def mat(name, P=None):
    P = P or presets()
    m = dict(P[name]["params"]); m["name"] = name
    return m

def run(scene, path):
    with open(path, "w") as f:
        json.dump(scene, f)
    r = subprocess.run(["nice", CORE, "render", path], capture_output=True, text=True)
    return r

def swatch_scene(names, out, size=480, spp=8, R=0.05, cols=None, P=None):
    """One sphere (radius R) and one bevel-less box per preset on a grey floor, real-world scale."""
    P = P or presets()
    n = len(names); cols = cols or int(os.environ.get("LOOK_COLS", "2")); rows = (n + cols - 1) // cols
    dx, dy = R * 4.6, R * 3.2
    prims, mats = [], [{"name": "sw_floor", "base": [0.35, 0.35, 0.36], "roughness": 0.6}]
    for i, nm in enumerate(names):
        cx = (i % cols - (cols - 1) / 2) * dx; cy = (rows - 1 - i // cols) * dy
        m = mat(nm, P); m["name"] = "sw_%d" % i; mats.append(m)
        prims.append({"type": "sphere", "pos": [cx - R * 0.95, cy, R], "radius": R, "material": m["name"]})
        prims.append({"type": "box", "pos": [cx + R * 1.1, cy, R * 0.8], "size": [R * 1.6, R * 1.6, R * 1.6], "yaw": 25, "material": m["name"]})
    prims.append({"type": "plane", "pos": [0, 0, 0], "size": [40 * R * cols, 40 * R * cols], "material": "sw_floor"})
    W = cols * dx; H = rows * dy
    ctr = [0, (rows - 1) * dy / 2 - 0.1 * R, R * 0.8]
    el = math.radians(38)
    Hs = H * math.sin(el) + 3.4 * R                      # projected height of the grid
    aspect = min(max(1.0, W / Hs), 3.0)
    fov = 22.0
    dist = max(W * 0.53 / aspect, Hs * 0.53) / math.tan(math.radians(fov) / 2)
    cam = {"pos": [ctr[0], ctr[1] - dist * math.cos(el), ctr[2] + dist * math.sin(el)], "target": ctr, "fov": fov}
    S = max(W, H)
    def L(name, p, sz, pw):
        return {"type": "rect", "name": name, "pos": p, "target": ctr, "size": [sz, sz], "power": pw}
    return {
        "render": {"width": size, "height": int(size / aspect), "spp": spp, "max_depth": 4, "denoise": os.environ.get("LOOK_DENOISE", "auto"), "threads": int(os.environ.get("SETPIECE_THREADS", "1"))},
        "camera": cam, "materials": mats, "primitives": prims,
        "lights": [L("key", [ctr[0] - S * 0.9, ctr[1] - S * 0.7, S * 1.3], S * 0.7, 30 * S * S),
                   L("rim", [ctr[0] + S * 1.0, ctr[1] + S * 1.2, S * 0.9], S * 0.5, 14 * S * S)],
        "env": {"type": "gradient", "top": [0.9, 0.92, 1.0], "bottom": [0.25, 0.25, 0.27], "strength": 0.5},
        "post": {"exposure": 0.0, "tonemap": "filmic"},
        "output": {"image": os.path.abspath(out)},
    }

def bust_scene(view="34", zoom=1.0, size=480, spp=8, mats=None, glb=None, out=None):
    glb = glb or os.path.join(ROOT, "models", "bust_a", "bust_a.glb")
    out = out or os.path.join(ROOT, "out", "procs_organic_bust_%s.png" % view)
    sc = quick.build_scene([glb], out, view, size, spp, zoom=zoom, aspect=1.0 if zoom <= 1.2 else 1.3)
    P = presets()
    mats = mats or [mat("marble_carrara", P), mat("marble_carrara_base", P)]
    for m in mats:   # look-dev overrides: LOOK_SUB = subsurface amount, LOOK_MFP = scale on sss_radius
        if "LOOK_SUB" in os.environ: m["subsurface"] = float(os.environ["LOOK_SUB"])
        if "LOOK_MFP" in os.environ and "sss_radius" in m: m["sss_radius"] = [x * float(os.environ["LOOK_MFP"]) for x in m["sss_radius"]]
    sc["materials"] += mats
    if os.environ.get("LOOK_RIG", "museum") == "museum":   # dark gallery wall, one strong high key, weak fill
        sc["materials"][0]["base"] = [0.06, 0.055, 0.05]
        for l in sc["lights"]:
            l["power"] *= {"key": 1.5, "fill": 0.25, "rim": 0.8}.get(l["name"], 1.0)
        sc["env"]["strength"] = 0.12
    if "LOOK_OUT" in os.environ: out = os.path.join(ROOT, "out", os.environ["LOOK_OUT"]); sc["output"]["image"] = out
    sc["render"]["threads"] = int(os.environ.get("SETPIECE_THREADS", "1"))
    sc["post"]["exposure"] = float(os.environ.get("LOOK_EV", "-0.9"))
    sc["render"]["denoise"] = os.environ.get("LOOK_DENOISE", "auto"); sc["render"]["adaptive"] = 0
    return sc, out

if __name__ == "__main__":
    a = sys.argv[1:]
    os.makedirs(os.path.join(ROOT, "out"), exist_ok=True)
    if a and a[0] == "bust":
        view = a[1] if len(a) > 1 else "34"; zoom = float(a[2]) if len(a) > 2 else 1.0
        size = int(a[3]) if len(a) > 3 else 480; spp = int(a[4]) if len(a) > 4 else 8
        mats = None
        if len(a) > 5:
            P = presets(); m = mat(a[5], P); m["name"] = "marble_carrara"; b = mat(a[6] if len(a) > 6 else a[5], P); b["name"] = "marble_carrara_base"; mats = [m, b]
        sc, out = bust_scene(view, zoom, size, spp, mats)
        if len(a) > 7:
            dz = float(a[7]); sc["camera"]["target"][2] += dz; sc["camera"]["pos"][2] += dz
        r = run(sc, os.path.join(ROOT, "out", "procs_organic_bust.json"))
    else:
        names = a[1].split(",")
        size = int(a[2]) if len(a) > 2 else 480; spp = int(a[3]) if len(a) > 3 else 8; R = float(a[4]) if len(a) > 4 else 0.05
        out = os.path.join(ROOT, "out", os.environ.get("LOOK_OUT", "procs_organic_sw.png"))
        r = run(swatch_scene(names, out, size, spp, R), out[:-4] + ".json")
    sys.stderr.write(r.stderr); print(out)
    sys.exit(r.returncode)
