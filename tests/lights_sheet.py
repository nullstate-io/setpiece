#!/usr/bin/env python3
"""Contact sheet of every rig in setpiece/rigs.py on a sphere trio (matte 18% grey / chrome / glass) and on a GLB model.

    SETPIECE_CORE=build/lights/setpiece_core python3 tests/lights_sheet.py [--model m.glb] [--only rig,rig] [--size 216] [--spp 12] [-o out/lights_rigs_sheet.png]

Prints per rig: grey-sphere mean and p90 luminance (target p90 ~0.18 for normal-key rigs), background mean, and the
fraction of the model silhouette whose edge differs from the background by more than 8% (edge separation).
"""
import argparse, json, math, os, subprocess, sys
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
from setpiece import rigs, quick
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "lights", "setpiece_core")); quick.CORE = CORE
VIEW = [0.42, -0.82, 0.38]

def trio_scene(rig_name, size, spp, out, **opts):
    v = rigs._n(VIEW); c = [0, 0, 0.1]; R = 0.36; dist = R / math.sin(math.radians(12)) * 1.05
    rig = rigs.build_rig(rig_name, c, R, v, **opts); fl = rig["suggest"]["floor"]
    return {"render": {"width": size, "height": int(size / 1.5), "spp": spp, "min_spp": 4, "adaptive": 0.03, "max_depth": 6, "threads": 1},
            "camera": {"pos": [c[i] + v[i] * dist for i in range(3)], "target": c, "fov": 24},
            "materials": [{"name": "floor", "base": fl["base"], "roughness": fl["roughness"]}, {"name": "matte", "base": [0.18] * 3, "roughness": 0.9},
                          {"name": "chrome", "base": [0.95] * 3, "metallic": 1, "roughness": 0.04}, {"name": "glass", "base": [1, 1, 1], "transmission": 1, "ior": 1.5, "roughness": 0.0}],
            "primitives": [{"type": "plane", "pos": [0, 0, 0], "size": [12, 12], "material": "floor"},
                           {"type": "sphere", "pos": [-0.23, 0, 0.1], "radius": 0.1, "material": "matte"}, {"type": "sphere", "pos": [0, 0, 0.1], "radius": 0.1, "material": "chrome"},
                           {"type": "sphere", "pos": [0.23, 0, 0.1], "radius": 0.1, "material": "glass"}],
            "lights": rig["lights"], "env": rig["env"], "post": {"exposure": 0, "tonemap": "filmic"},
            "output": {"image": out, "prefix": out[:-4], "stats": out + ".stats.json"}}

def model_scene(rig_name, model, size, spp, out, **opts):
    sc = quick.build_scene([model], out, view="34", size=size, spp=spp)
    cam = sc["camera"]; c = cam["target"]; d = [cam["pos"][i] - c[i] for i in range(3)]; dist = math.sqrt(sum(x * x for x in d))
    R = dist * math.sin(math.radians(cam["fov"]) / 2) / 1.05
    rig = rigs.build_rig(rig_name, c, R, [x / dist for x in d], **opts); fl = rig["suggest"]["floor"]
    sc["lights"], sc["env"] = rig["lights"], rig["env"]; sc["materials"][0].update(base=fl["base"], roughness=fl["roughness"])
    if rig["suggest"]["backdrop"] == "plane":
        cyc = sc["primitives"][0]; sc["primitives"][0] = {"type": "plane", "name": "backdrop", "pos": cyc["pos"], "size": [400 * R, 400 * R], "material": "setpiece_floor"}
    sc["render"]["threads"] = 1; sc["output"]["prefix"] = out[:-4]
    return sc

def render(sc, out):
    with open(out[:-4] + ".json", "w") as f: json.dump(sc, f)
    r = subprocess.run(["nice", CORE, "render", out[:-4] + ".json"], capture_output=True, text=True, env=dict(os.environ, SETPIECE_THREADS="1"))
    if r.returncode or "setpiece: " in r.stderr.replace("setpiece: %d" % 0, ""): sys.stderr.write("\n".join(l for l in r.stderr.splitlines() if "tris, load" not in l) + "\n")
    b = np.load(out[:-4] + ".beauty.npy"); oid = np.load(out[:-4] + ".objid.npy"); names = json.load(open(out + ".stats.json"))["object_names"]
    return b @ np.array([0.2126, 0.7152, 0.0722]), oid, names

def edge_sep(lum, subj):
    """Fraction of subject boundary pixels whose luminance differs from the adjacent background by > 8% of display range (tone-mapped approx)."""
    t = lambda x: np.clip(x, 0, None) ** (1 / 2.2)
    n = 0; ok = 0; h, w = lum.shape
    for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0)):
        nb = np.roll(subj, (dy, dx), (0, 1)); ln = np.roll(lum, (dy, dx), (0, 1))
        m = subj & ~nb; m[0, :] = m[-1, :] = False; m[:, 0] = m[:, -1] = False
        n += m.sum(); ok += (np.abs(t(lum[m]) - t(ln[m])) > 0.08).sum()
    return ok / max(n, 1)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--model", default="models/samples/m1911.glb"); ap.add_argument("--only", default="")
    ap.add_argument("--size", type=int, default=216); ap.add_argument("--spp", type=int, default=12); ap.add_argument("-o", "--out", default=os.path.join(ROOT, "out", "lights_rigs_sheet.png"))
    ap.add_argument("--no-model", action="store_true"); a = ap.parse_args()
    names = [n for n in a.only.split(",") if n] or list(rigs.list_rigs())
    tmp = os.path.join(ROOT, "out", "lights_sheet"); os.makedirs(tmp, exist_ok=True)
    print("%-20s %7s %7s %7s | %7s %7s %7s %5s" % ("rig", "greyAvg", "greyP90", "bg", "mdlAvg", "mdlP90", "mdlBg", "edge"))
    for n in names:
        o1 = os.path.join(tmp, n + "_trio.png"); lum, oid, on = render(trio_scene(n, a.size, a.spp, o1), o1)
        g = lum[oid == on.index("sphere") if "sphere" in on else oid == 1] if False else lum[oid == 1]
        row = "%-20s %7.3f %7.3f %7.3f" % (n, g.mean(), np.percentile(g, 90), lum[oid == 0].mean())
        if not a.no_model:
            o2 = os.path.join(tmp, n + "_model.png"); lum, oid, on = render(model_scene(n, a.model, a.size, a.spp, o2), o2)
            bd = [i for i, s in enumerate(on) if "backdrop" in s or "cyc" in s]; subj = (oid >= 0) & ~np.isin(oid, bd)
            row += " | %7.3f %7.3f %7.3f %5.2f" % (lum[subj].mean(), np.percentile(lum[subj], 90), lum[~subj].mean(), edge_sep(lum, subj))
        print(row, flush=True)
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        print("PIL missing: no sheet"); return
    allr = list(rigs.list_rigs()); W, H = a.size, int(a.size / 1.5); cols = 5; cw, ch = 2 * W + 6, H + 16
    rows = (len(allr) + cols - 1) // cols; sheet = Image.new("RGB", (cols * cw, rows * ch), (24, 24, 26)); dr = ImageDraw.Draw(sheet)
    for i, n in enumerate(allr):
        x, y = (i % cols) * cw, (i // cols) * ch; dr.text((x + 4, y + 2), n, fill=(235, 235, 235))
        for k, suf in enumerate(("_trio.png", "_model.png")):
            p = os.path.join(tmp, n + suf)
            if os.path.exists(p): sheet.paste(Image.open(p).convert("RGB").resize((W, H)), (x + k * (W + 2), y + 15))
    sheet.save(a.out); print("sheet ->", a.out)

if __name__ == "__main__":
    main()
