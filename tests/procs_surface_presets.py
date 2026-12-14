#!/usr/bin/env python3
"""Regression test for the surface procedural layers and setpiece/data/materials_surface.json.

    python3 tests/procs_surface_presets.py [--no-render] [--only REGEX] [--size 480] [--spp 4] [--pistol PRESET]

Checks (exit code 1 on any failure):
  1. every surface layer and every parameter printed by `setpiece_core procs` has a doc string;
  2. the preset JSON loads, has >= 60 presets, each with doc / tags / match / params, every regex compiles,
     every proc type and parameter name exists, at most 6 layers per material;
  3. the material names used by the showcase models resolve to the intended preset through setpiece.materials.auto_assign
     (exact name, else longest regex span across ALL materials_*.json files: so this also catches other files stealing names);
  4. every preset renders on a sphere + box swatch sheet (out/procs_surface_sheet_NN.png) without ANY
     `setpiece:` warning from the core and without NaN / black swatches.
`--pistol PRESET` additionally renders the test pistol with that preset on all its metal parts.
Uses SETPIECE_CORE if set, else build/procs_surface/setpiece_core, else build/setpiece_core.
"""
import argparse, json, math, os, re, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRESETS = os.path.join(ROOT, "setpiece", "data", "materials_surface.json")
OUT = os.path.join(ROOT, "out")
SURFACE_LAYERS = ["parkerized", "anodized", "blued_steel", "brushed_metal", "polished_metal", "machined", "cast_metal", "sandblasted",
                  "galvanized", "painted", "powder_coat", "enamel_fill", "plastic_molded", "polymer_fiber", "rubber", "carbon_fiber",
                  "knurl_bump", "checkering_bump", "stamped_steel", "round_edges", "edge_wear", "scratches", "dust", "grime",
                  "fingerprints", "rust", "patina", "oil_film", "heat_tint", "wet", "mask_view"]
# names used by the showcase models -> a regex the resolved preset name must match
REQUIRED = {"anodized_grey_black": "anodized_grey", "anodized_black_matte": "anodized_black_matte", "parkerized_steel": "parkerized",
            "steel_phosphate_dark": "steel_phosphate_dark", "polymer_black": "polymer_black$", "rubber_black": "rubber_black$",
            "aluminum_mag_grey": "anodized_grey", "chrome_bolt": "^chrome$", "chrome_mount": "^chrome$",
            "aluminum_silver_chrome": "chrome_satin", "brass_black_paint": "brass_black_paint", "steel_blued_blade": "steel_blued$",
            "paint_white_fill": "paint_white_fill", "paint_yellow_fill": "paint_yellow_fill", "paint_red_fill": "paint_red_fill",
            "paint_black_fill": "paint_black_fill", "parkerized": "parkerized", "parkerized_frame": "parkerized", "anodized_black": "anodized_black$",
            "brass": "^brass$", "steel": "steel_satin", "screw": "screw", "plastic_black": "plastic_matte_black", "carbon_fiber": "carbon", "chrome_trim": "^chrome$", "stainless_steel": "stainless", "paint_red": "paint_.*red", "aluminum_receiver": "aluminum"}
MATERIAL_KEYS = {"base", "color", "metallic", "roughness", "specular", "specular_tint", "ior", "transmission", "absorption_color", "absorption_dist",
                 "anisotropy", "aniso_dir", "clearcoat", "clearcoat_roughness", "sheen", "sheen_tint", "sheen_roughness", "subsurface", "sss_radius",
                 "thin_film", "thin_film_ior", "emission", "emission_strength", "opacity", "thin", "shadow_catcher", "no_shadow", "camera_invisible", "procs"}

def core_path():
    for p in [os.environ.get("SETPIECE_CORE"), os.path.join(ROOT, "build", "procs_surface", "setpiece_core"), os.path.join(ROOT, "build", "setpiece_core")]:
        if p and os.path.exists(p): return p
    sys.exit("no setpiece_core binary found (set SETPIECE_CORE)")

def is_warning(line):
    """Core stderr lines are `setpiece: ...`; the timing summary and the denoiser progress line are informational."""
    return line.startswith("setpiece:") and "tris, load" not in line and not line.startswith("setpiece: denoise ")

def resolve(name, mats):
    """Preset lookup: the front end's own resolver (setpiece.materials.auto_assign: exact name, then longest regex span over the
    merged library of all materials_*.json files). Falls back to a local re-implementation over this file only."""
    try:
        sys.path.insert(0, ROOT)
        from setpiece import materials
        return materials.auto_assign(name)[0]
    except Exception:
        n = name.lower()
        if n in mats: return n
        best = None
        for k, v in mats.items():
            for rx in v["match"]:
                m = re.search(rx, n)
                if m and m.end() > m.start() and (best is None or (m.end() - m.start(), len(rx), k) > best[0]): best = ((m.end() - m.start(), len(rx), k), k)
        return best[1] if best else None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-render", action="store_true"); ap.add_argument("--only", default=None)
    ap.add_argument("--size", type=int, default=480); ap.add_argument("--spp", type=int, default=4); ap.add_argument("--pistol", default=None)
    a = ap.parse_args()
    core = core_path(); errors = []
    def err(m): errors.append(m); print("FAIL:", m)

    # 1. layer docs
    procs = {p["name"]: p for p in json.loads(subprocess.run([core, "procs"], capture_output=True, text=True, check=True).stdout)}
    for ln in SURFACE_LAYERS:
        if ln not in procs: err(f"layer {ln} is not registered"); continue
        if len(procs[ln]["doc"]) < 15: err(f"layer {ln}: missing doc")
        for q in procs[ln]["params"]:
            if len(q["doc"]) < 8: err(f"layer {ln}.{q['name']}: missing doc")
        if len(procs[ln]["params"]) > 16: err(f"layer {ln}: more than 16 parameters")

    # 2. preset file
    mats = json.load(open(PRESETS))["materials"]
    if len(mats) < 60: err(f"only {len(mats)} presets")
    for k, v in mats.items():
        if not re.fullmatch(r"[a-z0-9_]+", k): err(f"{k}: name is not lowercase snake_case")
        for f in ("doc", "tags", "match", "params"):
            if f not in v: err(f"{k}: missing '{f}'")
        if len(v.get("doc", "")) < 10 or not v.get("tags") or not v.get("match"): err(f"{k}: empty doc/tags/match")
        for rx in v.get("match", []):
            try: re.compile(rx)
            except re.error as e: err(f"{k}: bad regex {rx!r}: {e}")
            if rx != rx.lower(): err(f"{k}: regex {rx!r} is not lowercase")
        prm = v.get("params", {})
        for key in prm:
            if key not in MATERIAL_KEYS: err(f"{k}: unknown material key '{key}'")
        if "name" in prm: err(f"{k}: params must not contain 'name'")
        layers = prm.get("procs", [])
        if len(layers) > 6: err(f"{k}: {len(layers)} layers (max 6)")
        for l in layers:
            t = l.get("type")
            if t not in procs: err(f"{k}: unknown layer '{t}'"); continue
            known = {q["name"] for q in procs[t]["params"]}
            for key in l:
                if key != "type" and key not in known: err(f"{k}: layer {t} has no parameter '{key}'")
        if resolve(k, mats) != k: err(f"{k}: does not resolve to itself")

    # 3. names used by the showcase models
    for name, want in REQUIRED.items():
        got = resolve(name, mats)
        if got is None or not re.search(want, got): err(f"material name '{name}' resolves to {got!r}, expected /{want}/")
        else: print(f"  {name:26s} -> {got}")

    # 4. swatch sheets
    if not a.no_render:
        os.makedirs(OUT, exist_ok=True)
        names = [k for k in mats if not a.only or re.search(a.only, k)]
        COLS, ROWS, CW, CH = 6, 4, 0.075, 0.056
        for s in range(0, len(names), COLS * ROWS):
            chunk = names[s:s + COLS * ROWS]; idx = s // (COLS * ROWS)
            sc_mats = [{"name": "bg", "base": [0.32, 0.32, 0.33], "roughness": 0.6}]; prims = []
            rows = math.ceil(len(chunk) / COLS)
            for i, k in enumerate(chunk):
                m = dict(mats[k]["params"]); m["name"] = k; sc_mats.append(m)
                x = (i % COLS - (COLS - 1) / 2) * CW; z = ((rows - 1) / 2 - i // COLS) * CH
                prims.append({"type": "sphere", "pos": [x - 0.012, 0, z], "radius": 0.019, "material": k})
                prims.append({"type": "box", "pos": [x + 0.02, 0.004, z - 0.006], "size": [0.02, 0.02, 0.026], "yaw": 32, "material": k})
            prims.append({"type": "plane", "pos": [0, 0.06, 0], "size": [2, 2], "material": "bg"})
            w = a.size; h = max(64, int(w * (rows * CH) / (COLS * CW)))
            img = os.path.join(OUT, f"procs_surface_sheet_{idx:02d}.png")
            scene = {"render": {"width": w, "height": h, "spp": a.spp, "max_depth": 4, "denoise": "none", "threads": int(os.environ.get("SETPIECE_THREADS", "1")), "seed": 7},
                     "camera": {"type": "ortho", "ortho_height": rows * CH, "pos": [0.1, -1.0, 0.25], "target": [0, 0, 0], "fov": 20},
                     "materials": sc_mats, "primitives": prims,
                     "lights": [{"type": "rect", "name": "key", "pos": [-0.5, -0.9, 0.9], "target": [0, 0, 0], "size": [0.7, 0.7], "power": 55},
                                {"type": "rect", "name": "rim", "pos": [0.9, -0.2, 0.3], "target": [0, 0, 0], "size": [0.3, 0.9], "power": 18}],
                     "env": {"type": "gradient", "top": [0.9, 0.92, 1.0], "bottom": [0.2, 0.2, 0.22], "strength": 0.5},
                     "post": {"exposure": 0.0, "tonemap": "filmic"}, "output": {"image": img, "prefix": os.path.join(OUT, f"procs_surface_sheet_{idx:02d}")}}
            # the wall plane faces -Y: rotate it by using a box instead (planes are horizontal)
            prims[-1] = {"type": "box", "pos": [0, 0.08, 0], "size": [3, 0.02, 3], "material": "bg"}
            sj = os.path.join(OUT, f"procs_surface_sheet_{idx:02d}.json"); json.dump(scene, open(sj, "w"))
            r = subprocess.run([core, "render", sj], capture_output=True, text=True)
            warn = [l for l in r.stderr.splitlines() if is_warning(l)]
            if r.returncode != 0: err(f"sheet {idx}: core exited with {r.returncode}: {r.stderr[-300:]}")
            for l in warn: err(f"sheet {idx}: core warning: {l}")
            try:
                import numpy as np
                b = np.load(os.path.join(OUT, f"procs_surface_sheet_{idx:02d}.beauty.npy")); oid = np.load(os.path.join(OUT, f"procs_surface_sheet_{idx:02d}.objid.npy"))
                if not np.isfinite(b).all(): err(f"sheet {idx}: non-finite pixels")
                for i, k in enumerate(chunk):
                    for o in (2 * i, 2 * i + 1):
                        px = b[oid == o]
                        if px.size == 0: continue
                        if float(px.mean()) < 1e-4: err(f"sheet {idx}: preset {k} renders black")
            except ImportError: pass
            print(f"  sheet {idx}: {len(chunk)} presets -> {img}  ({', '.join(chunk[:3])} ...)")
        if a.pistol:
            glb = "models/samples/m1911.glb"
            if os.path.exists(glb) and a.pistol in mats:
                info = json.loads(subprocess.run([core, "info", glb], capture_output=True, text=True, check=True).stdout)
                gm = sorted({n["material"] for n in info["nodes"]} - {"walnut"})
                pm = [dict(mats[a.pistol]["params"], name=g) for g in gm]
                img = os.path.join(OUT, f"procs_surface_pistol_{a.pistol}.png")
                scene = {"render": {"width": a.size, "height": a.size * 2 // 3, "spp": max(a.spp, 8), "max_depth": 5, "threads": int(os.environ.get("SETPIECE_THREADS", "1"))},
                         "camera": {"pos": [0.31, -0.36, 0.2], "target": [0.086, 0, 0.055], "fov": 24}, "materials": pm + [{"name": "floor", "base": [0.4, 0.4, 0.42], "roughness": 0.55}],
                         "models": [{"file": glb}], "primitives": [{"type": "plane", "pos": [0.086, 0, -0.0216], "size": [3, 3], "material": "floor"}],
                         "lights": [{"type": "rect", "name": "key", "pos": [0.06, -0.29, 0.35], "target": [0.086, 0, 0.05], "size": [0.29, 0.29], "power": 0.93},
                                    {"type": "rect", "name": "rim", "pos": [0.0, 0.31, 0.32], "target": [0.086, 0, 0.05], "size": [0.2, 0.2], "power": 0.68}],
                         "env": {"type": "gradient", "top": [0.9, 0.92, 1.0], "bottom": [0.25, 0.25, 0.27], "strength": 0.45}, "post": {"tonemap": "filmic"}, "output": {"image": img}}
                sj = img.replace(".png", ".json"); json.dump(scene, open(sj, "w"))
                r = subprocess.run([core, "render", sj], capture_output=True, text=True)
                for l in r.stderr.splitlines():
                    if is_warning(l): err(f"pistol: core warning: {l}")
                print("  pistol ->", img)

    print(f"{len(mats)} presets, {len(SURFACE_LAYERS)} layers checked: " + ("OK" if not errors else f"{len(errors)} FAILURES"))
    return 1 if errors else 0

if __name__ == "__main__":
    sys.exit(main())
