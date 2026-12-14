#!/usr/bin/env python3
"""procs_optics regression test + swatch sheet.

    python3 tests/procs_optics_presets.py            # validate + render every preset (pages of 12, 480 px, 8 spp)
    python3 tests/procs_optics_presets.py --only 'glass|lcd' --size 480 --spp 16 --cols 3
    python3 tests/procs_optics_presets.py --no-render   # JSON / registry / match checks only

Checks: setpiece/data/materials_optics.json loads; every preset has doc/tags/match/params; every regex compiles; the names
used by the modellers map to the intended preset; every layer of this family and each of its parameters has a doc
string; every preset renders with NO `setpiece:` warning from the core and gives a finite, non-black swatch.
Images: out/procs_optics_sheet_<n>.png (+ _image.png for the image/decal texture page).
Core binary: $SETPIECE_CORE, else build/procs_optics/setpiece_core, else build/setpiece_core.
"""
import argparse, json, math, os, re, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out")
PRESETS = os.path.join(ROOT, "setpiece", "data", "materials_optics.json")
OPTICS_LAYERS = ["lens_coating", "frosted", "glass_imperfections", "absorption_vary", "lcd_screen", "oled", "e_ink", "sensor_cmos",
                 "led_indicator", "seven_segment", "emissive_panel", "neon", "glow_strip", "blackbody", "hot_glow", "screen_glow",
                 "image", "decal", "grid", "ruler", "gradient", "stripes", "hazard", "dots", "wireframe_overlay", "normal_debug",
                 "curvature_debug", "iridescent", "holographic", "pearlescent", "mirror_ball", "glitter", "retroreflector"]
# GLB material name -> preset that automatic assignment must pick (first preset, in file order, with a matching regex)
EXPECT = {"glass_optical_crown": "glass_optical_crown", "glass_optical_flint": "glass_optical_flint", "glass_optical": "glass_optical",
          "glass_lcd": "glass_lcd", "glass_frosted": "glass_frosted", "glass_sensor_cover": "glass_sensor_cover", "lcd_panel": "lcd_panel",
          "sensor": "sensor", "glass_window": "glass_window", "glass_clear": "glass_clear", "glass_smoked": "glass_smoked", "mirror": "mirror",
          "sapphire_crystal": "sapphire_crystal", "acrylic_clear": "acrylic_clear", "water": "water", "led_red": "led_red",
          "led_green": "led_green", "led_white": "led_white", "emissive_softbox": "emissive_softbox", "prism": "prism", "diamond": "diamond",
          "half_mirror": "half_mirror", "ice": "ice", "whisky": "whisky", "oil": "oil", "polycarbonate_clear": "polycarbonate_clear"}
# names that belong to other families and must NOT be claimed by an optics preset
REJECT = ["anodized_black", "brass", "steel_blued_blade", "chrome_mount", "paint_white_fill", "winding_crown", "knurl_diamond",
          "leather_black", "rubber_grip", "steel_screw", "aluminum_machined", "wood_walnut", "plastic_black", "parkerized_steel"]

def core_path():
    for p in (os.environ.get("SETPIECE_CORE"), os.path.join(ROOT, "build", "procs_optics", "setpiece_core"), os.path.join(ROOT, "build", "setpiece_core")):
        if p and os.path.exists(p):
            return p
    sys.exit("no setpiece_core binary found (set SETPIECE_CORE)")

def match_preset(mats, name):
    """First preset (file order) with a regex matching the lowercase GLB material name, else None."""
    low = name.lower()
    if low in mats:
        return low
    for pname, p in mats.items():
        if any(re.search(rx, low) for rx in p["match"]):
            return pname
    return None

def validate(mats, procs):
    errs = []
    reg = {p["name"]: p for p in procs}
    for ln in OPTICS_LAYERS:
        if ln not in reg:
            errs.append(f"layer {ln} missing from `setpiece_core procs`"); continue
        if not reg[ln]["doc"].strip():
            errs.append(f"layer {ln} has no doc")
        if len(reg[ln]["params"]) > 16:
            errs.append(f"layer {ln} has more than 16 parameters")
        for prm in reg[ln]["params"]:
            if not prm["doc"].strip():
                errs.append(f"layer {ln} param {prm['name']} has no doc")
    if len(mats) < 45:
        errs.append(f"only {len(mats)} presets (need >= 45)")
    used = set()
    for name, p in mats.items():
        if not re.fullmatch(r"[a-z0-9_]+", name):
            errs.append(f"{name}: not lowercase snake_case")
        for key, typ in (("doc", str), ("tags", list), ("match", list), ("params", dict), ("render_hints", dict)):
            if not isinstance(p.get(key), typ) or (key in ("doc", "tags", "match") and not p[key]):
                errs.append(f"{name}: missing or empty '{key}'")
        if "name" in p.get("params", {}):
            errs.append(f"{name}: params must not contain 'name'")
        for rx in p.get("match", []):
            try:
                re.compile(rx)
            except re.error as e:
                errs.append(f"{name}: bad regex {rx!r}: {e}")
            if rx != rx.lower() and not re.search(r"\\[A-Z]", rx):
                errs.append(f"{name}: regex {rx!r} is not lowercase")
        for layer in p.get("params", {}).get("procs", []):
            t = layer.get("type")
            if t not in reg:
                errs.append(f"{name}: unknown layer {t!r}"); continue
            used.add(t)
            ok = {q["name"] for q in reg[t]["params"]}
            for k in layer:
                if k != "type" and k not in ok:
                    errs.append(f"{name}: layer {t} has no parameter {k!r}")
        if len(p.get("params", {}).get("procs", [])) > 6:
            errs.append(f"{name}: more than 6 layers")
        if p.get("params", {}).get("transmission", 0) > 0 and p["render_hints"].get("transmission_depth", 0) < 32:
            errs.append(f"{name}: transmissive preset without transmission_depth hint")
    for glb, want in EXPECT.items():
        got = match_preset(mats, glb)
        if got != want:
            errs.append(f"material name {glb!r} resolves to {got!r}, expected {want!r}")
    for glb in REJECT:
        got = match_preset(mats, glb)
        if got is not None:
            errs.append(f"material name {glb!r} must not match an optics preset (got {got!r})")
    for ln in OPTICS_LAYERS:
        if ln not in used and ln != "image":
            errs.append(f"layer {ln} is not exercised by any preset")
    return errs

# ---------------------------------------------------------------- swatch scenes
CW, CH = 0.11, 0.09     # cell size (metres); swatches float in the XZ plane, ortho camera looks along +Y

def localise(params, c, shape):
    """Presets place position-dependent layers at the object origin: move them onto the swatch at centre c."""
    p = json.loads(json.dumps(params))
    front = [c[0], c[1] - (0.006 if shape == "slab" else 0.002 if shape == "panel" else 0.035), c[2]]
    for L in p.get("procs", []):
        t = L["type"]
        if t == "decal":
            L["pos"] = [front[i] + L.get("pos", [0, 0, 0])[i] for i in range(3)]
        elif t == "ruler":
            L["origin"] = [c[0] - 0.04, c[1], c[2] - 0.0285]
        elif t == "gradient":
            a = L.get("axis", [0, 0, 1]); n = math.sqrt(sum(x * x for x in a)); s = sum(a[i] * c[i] for i in range(3)) / n
            L["start"], L["end"] = s - 0.035, s + 0.035
        elif t == "hot_glow":
            a = L.get("axis", [0, -1, 0]); n = math.sqrt(sum(x * x for x in a)); s = sum(a[i] * c[i] for i in range(3)) / n
            L["start"], L["length"] = s - 0.03, 0.05
        elif t == "image":
            L["offset"] = list(c)
        elif t == "grid":
            L["origin"] = list(c)
    return p

def build_scene(items, out_png, cols=4, size=480, spp=8, textures=None):
    """items: [(label, params, shape)] -> core scene dict. Shapes: sphere | panel | slab."""
    rows = (len(items) + cols - 1) // cols
    W, H = cols * CW, rows * CH
    mats = [{"name": "po_wall", "base": [0.42, 0.42, 0.42], "roughness": 0.7,
             "procs": [{"type": "checker", "scale": 50, "color2": [0.1, 0.1, 0.1]}]}]
    prims = [{"type": "box", "name": "po_wall", "pos": [0, 0.16, 0], "size": [W + 0.5, 0.01, H + 0.5], "material": "po_wall"}]
    for i, (label, params, shape) in enumerate(items):
        c = [(i % cols + 0.5) * CW - W / 2, 0.0, H / 2 - (i // cols + 0.5) * CH]
        m = localise(params, c, shape); m["name"] = "sw_" + label
        mats.append(m)
        if shape == "panel":
            prims.append({"type": "box", "name": label, "pos": c, "size": [0.09, 0.004, 0.06], "material": m["name"]})
        elif shape == "slab":
            prims.append({"type": "box", "name": label, "pos": c, "size": [0.09, 0.012, 0.06], "material": m["name"]})
        else:
            prims.append({"type": "sphere", "name": label, "pos": c, "radius": 0.035, "material": m["name"]})
    R = max(W, H)
    scene = {
        "render": {"width": size, "height": max(16, int(round(size * H / W))), "spp": spp, "max_depth": 8, "transmission_depth": 32,
                   "denoise": "none", "seed": 7},
        "camera": {"type": "ortho", "pos": [0, -1.0, 0], "target": [0, 0, 0], "ortho_height": H * 1.02},
        "materials": mats, "primitives": prims,
        "lights": [{"type": "rect", "name": "key", "pos": [-0.9 * R, -1.3 * R - 0.3, 1.0 * R + 0.2], "target": [0, 0, 0], "size": [0.6, 0.6], "power": 11, "reflect_visible": True},
                   {"type": "rect", "name": "fill", "pos": [1.2 * R + 0.2, -1.0 * R - 0.3, -0.2], "target": [0, 0, 0], "size": [0.5, 0.8], "power": 3.5, "reflect_visible": True},
                   {"type": "rect", "name": "front", "pos": [0.05, -1.2, 0.08], "target": [0, 0, 0], "size": [0.25, 0.25], "power": 1.0, "reflect_visible": True}],
        "env": {"type": "gradient", "top": [0.5, 0.52, 0.56], "bottom": [0.12, 0.12, 0.13], "strength": 0.25},
        "post": {"exposure": 0.0, "tonemap": "filmic"},
        "output": {"image": out_png, "stats": out_png + ".stats.json"},
    }
    if textures:
        scene["textures"] = [{"file": t} for t in textures]
    return scene

def render(scene, json_path, core):
    with open(json_path, "w") as f:
        json.dump(scene, f)
    env = dict(os.environ); env.setdefault("SETPIECE_THREADS", "1")
    r = subprocess.run(["nice", core, "render", json_path], capture_output=True, text=True, env=env)
    lines = [l for l in r.stderr.splitlines() if l.strip()]
    warns = [l for l in lines if not re.match(r"setpiece: \d+ tris, load ", l)]
    return r.returncode, warns

def swatch_stats(png, n, cols):
    """mean / max 8-bit value per swatch cell (centre 60 % of the cell)."""
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return None
    im = np.asarray(Image.open(png).convert("RGB")).astype("float32")
    rows = (n + cols - 1) // cols; h, w = im.shape[:2]; out = []
    for i in range(n):
        x0 = int((i % cols + 0.2) * w / cols); x1 = int((i % cols + 0.8) * w / cols)
        y0 = int((i // cols + 0.2) * h / rows); y1 = int((i // cols + 0.8) * h / rows)
        cell = im[y0:y1, x0:x1]
        out.append((float(cell.mean()), float(cell.max()), bool(np.isfinite(cell).all())))
    return out

def make_test_texture(path):
    """A small generic test card (no real artwork): colour quadrants, white disc, dark border, diagonal bar."""
    import numpy as np
    from PIL import Image
    n = 128; y, x = np.mgrid[0:n, 0:n].astype("float32") / (n - 1)
    img = np.zeros((n, n, 3), "float32")
    img[..., 0] = np.where(x < 0.5, 0.85, 0.15); img[..., 1] = np.where(y < 0.5, 0.75, 0.2); img[..., 2] = 0.25 + 0.5 * x
    r = np.hypot(x - 0.5, y - 0.5); img[r < 0.22] = 1.0; img[(r > 0.26) & (r < 0.29)] = 0.02
    img[np.abs(x - y) < 0.03] = (0.95, 0.8, 0.1)
    edge = (x < 0.04) | (x > 0.96) | (y < 0.04) | (y > 0.96); img[edge] = 0.02
    Image.fromarray((img * 255).astype("uint8")).save(path)

def image_page_items():
    base = {"base": [0.5, 0.5, 0.5], "roughness": 0.5}
    img = lambda **kw: dict({"type": "image", "texture": 0, "size": [0.05, 0.05]}, **kw)
    return [
        ("image_triplanar", dict(base, procs=[img()]), "sphere"),
        ("image_planar_y_clamp", dict(base, procs=[img(projection=2, wrap=1, size=[0.06, 0.05])]), "slab"),
        ("image_bump", dict(base, metallic=1, roughness=0.25, procs=[img(projection=2, target=2, size=[0.045, 0.045], strength=1.5)]), "slab"),
        ("image_emission", dict(base, base_=0, procs=[img(projection=2, target=3, wrap=1, size=[0.07, 0.05], strength=3)]), "slab"),
        ("image_roughness", dict(base, metallic=1, roughness=0.05, procs=[img(projection=2, target=1, size=[0.045, 0.045])]), "slab"),
        ("image_lcd", {"base": [0.01, 0.01, 0.01], "roughness": 0.06, "procs": [{"type": "lcd_screen", "content": 1, "texture": 0, "ui": 1}]}, "panel"),
        ("image_decal_key", dict(base, base=[0.1, 0.25, 0.5], procs=[{"type": "decal", "texture": 0, "size": [0.05, 0.05], "alpha_mode": 1, "color": [1, 1, 1]}]), "slab"),
        ("image_eink", {"base": [0.6, 0.6, 0.6], "roughness": 0.7, "procs": [{"type": "e_ink", "content": 1, "texture": 0}]}, "panel"),
    ]

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default=None, help="regex: render only matching preset names")
    ap.add_argument("--size", type=int, default=480); ap.add_argument("--spp", type=int, default=8)
    ap.add_argument("--cols", type=int, default=4); ap.add_argument("--per-page", type=int, default=12)
    ap.add_argument("--no-render", action="store_true"); ap.add_argument("--tag", default="sheet")
    a = ap.parse_args(argv)
    a.size = min(a.size, 480); a.spp = min(a.spp, 16)       # shared-machine limits
    core = core_path(); os.makedirs(OUT, exist_ok=True)
    with open(PRESETS) as f:
        mats = json.load(f)["materials"]
    procs = json.loads(subprocess.run([core, "procs"], capture_output=True, text=True, check=True).stdout)
    errs = validate(mats, procs)
    print(f"procs_optics: {len(mats)} presets, {len(OPTICS_LAYERS)} layers, {len(errs)} validation errors")
    if not a.no_render:
        items = [(n, p["params"], p.get("swatch", "sphere")) for n, p in mats.items() if not a.only or re.search(a.only, n)]
        pages = [items[i:i + a.per_page] for i in range(0, len(items), a.per_page)]
        jobs = [(f"{a.tag}_{k + 1:02d}", pg, None) for k, pg in enumerate(pages)]
        if not a.only:
            tex = os.path.join(OUT, "procs_optics_testcard.png"); make_test_texture(tex)
            jobs.append((f"{a.tag}_image", image_page_items(), [tex]))
        for tag, pg, tex in jobs:
            png = os.path.join(OUT, f"procs_optics_{tag}.png")
            for it in pg:
                it[1].pop("base_", None)
            rc, warns = render(build_scene(pg, png, a.cols, a.size, a.spp, tex), os.path.join(OUT, f"procs_optics_{tag}.json"), core)
            if rc != 0:
                errs.append(f"{tag}: setpiece_core exited with {rc}")
            errs += [f"{tag}: core warning: {w}" for w in warns]
            st = swatch_stats(png, len(pg), a.cols) if rc == 0 else None
            for (label, _, _), s in zip(pg, st or []):
                if not s[2] or s[1] < 6:
                    errs.append(f"{tag}: swatch {label} is black or non-finite (mean {s[0]:.1f}, max {s[1]:.0f})")
            print(f"  {png}: " + ", ".join(l for l, _, _ in pg))
    for e in errs:
        print("FAIL:", e)
    print("procs_optics:", "FAILED" if errs else "OK")
    return 1 if errs else 0

if __name__ == "__main__":
    sys.exit(main())
