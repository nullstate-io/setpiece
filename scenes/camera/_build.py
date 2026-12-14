#!/usr/bin/env python3
"""Generator for the HALDEN R1 scene files.

  python3 scenes/camera/_build.py            -> writes scenes/camera/<name>.json (final quality)
  python3 scenes/camera/_build.py draft      -> writes out/camera/d_<name>.json (draft quality, small)

The JSON files are standalone; this script only keeps the shared material block and the
camera-relative light maths in one place.
"""
import json, math, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BODY = "models/camera_body/camera_body.glb"
LENS = "models/camera_lens/camera_lens.glb"
ZOFF = 0.036          # the body's lowest point is z=-36 mm; the front end drops the group onto z=0

# ---------------------------------------------------------------- materials
IOR = {1: 1.788, 2: 1.713, 3: 1.673, 4: 1.728, 5: 1.788, 6: 1.788, 7: 1.713, 8: 1.805, 9: 1.755}
FLINT = (3, 4, 8)


def glass_mats(dust=0.04, smudges=0.03, tint_dist=0.05, coat_strength=1.0, wipe=0.03):
    out = {}
    for i, ior in IOR.items():
        flint = i in FLINT
        out["node:^glass_element_%d$" % i] = {
            "base": [1, 1, 1], "transmission": 1, "roughness": 0, "ior": ior,
            "absorption_color": [0.985, 0.975, 0.94] if flint else [0.975, 0.995, 0.985],
            "absorption_dist": tint_dist,
            "procs": [{"type": "lens_coating", "style": 1, "strength": coat_strength, "per_surface": 1, "variation": 0.04},
                      {"type": "glass_imperfections", "dust": dust, "smudges": smudges, "wipe_marks": wipe}]}
    return out


def cut_face(gain):
    """Section views: multiply the base colour by `gain` only on the cap plane (object-space x = 0), so black-anodized
    parts show a bright cut-metal face while their real surfaces stay black."""
    return {"type": "gradient", "axis": [1, 0, 0], "start": -2.0e-5, "end": -4.0e-6, "color_a": [1, 1, 1],
            "color_b": [gain, gain, gain], "target": 3, "smooth": 0}


def lens_black(lines=0.45, rough=0.30, cut=None):
    m = {"base": [0.03, 0.03, 0.032], "metallic": 0.3, "roughness": rough,
            "procs": [{"type": "anodized", "color": [0.03, 0.03, 0.032], "roughness": rough, "lines": lines, "metallic": 0.3,
                       "line_pitch": 0.00016, "line_axis": [0, 1, 0], "mottle": 0.08, "blast": 0.2},
                      {"type": "round_edges", "radius": 0.00025},
                      {"type": "edge_wear", "amount": 0.04, "radius": 0.0006, "scuff": 0, "color": [0.75, 0.76, 0.78]},
                      {"type": "fingerprints", "amount": 0.08}]}
    if cut:
        m["procs"] = m["procs"][:2] + [cut_face(cut)]
    return m


def cell_black(cut=None):
    m = {"base": [0.024, 0.024, 0.026], "metallic": 0.3, "roughness": 0.55,
         "procs": [{"type": "anodized", "color": [0.024, 0.024, 0.026], "roughness": 0.55, "metallic": 0.3, "blast": 0.7,
                    "lines": 0.12, "line_axis": [0, 1, 0]},
                   {"type": "round_edges", "radius": 0.0002}]}
    if cut:
        m["procs"].append(cut_face(cut))
    return m


def satin_chrome(rough=0.24, circ=None, aniso=0.4):
    p = {"type": "brushed_metal", "color": [0.78, 0.79, 0.80], "roughness": rough, "anisotropy": aniso,
         "streak_var": 0.22, "streak_width": 6e-05, "bump": 0.3}
    if circ:
        p.update({"circular": 1, "axis": [0, 0, 1], "center": circ})
    return {"base": [0.78, 0.79, 0.80], "metallic": 1, "roughness": rough,
            "procs": [p, {"type": "round_edges", "radius": 0.0003}, {"type": "fingerprints", "amount": 0.06}]}


def lathe_steel(axis, color=(0.62, 0.62, 0.63), rough=0.2, center=(0, 0, 0)):
    return {"base": list(color), "metallic": 1, "roughness": rough,
            "procs": [{"type": "machined", "color": list(color), "axis": list(axis), "center": list(center), "pitch": 0.00012,
                       "depth": 0.3, "roughness": rough},
                      {"type": "round_edges", "radius": 0.0002}]}


HERO_LEATHER = os.environ.get("CAM_HERO_LEATHER", "fine2")
LEATHER = {
    # bold pebble grain with pale residue in the grooves: survives 8 spp + denoising on the shadowed front
    "pebble": {"base": [0.03, 0.03, 0.032], "roughness": 0.46, "specular": 1.0,
               "procs": [{"type": "leatherette", "style": 0, "size": 0.0012, "depth": 1.0, "gloss": 0.6, "dust": 0.18}]},
    # finer, blacker grain (first rear render)
    "fine": {"base": [0.022, 0.022, 0.024], "roughness": 0.55, "specular": 0.7,
             "procs": [{"type": "leatherette", "style": 0, "size": 0.00095, "depth": 0.9, "gloss": 0.4}]},
    # second-pass exploded: the rear's fine black grain, slightly deeper
    "fine3": {"base": [0.022, 0.022, 0.024], "roughness": 0.5, "specular": 0.9,
              "procs": [{"type": "leatherette", "style": 0, "size": 0.00098, "depth": 1.0, "gloss": 0.55, "dust": 0.05}]},
    # second-pass hero: the rear's fine black grain, a little deeper and glossier so it survives on the shadowed front
    "fine2": {"base": [0.026, 0.026, 0.028], "roughness": 0.46, "specular": 1.0,
              "procs": [{"type": "leatherette", "style": 0, "size": 0.0011, "depth": 1.0, "gloss": 0.6, "dust": 0.16}]},
}
def blade(kw):
    b = kw.get("blade_base", 0.10)
    if kw.get("blade_edge"):      # second pass: lighter satin blued steel, bright specular edge so the decagon reads
        return {"base": [b, b * 1.1, b * 1.45], "metallic": 1, "roughness": kw.get("blade_rough", 0.3),
                "procs": [{"type": "sandblasted", "roughness": kw.get("blade_rough", 0.3), "size": 0.00006, "depth": 0.2, "sparkle": 0.05},
                          {"type": "round_edges", "radius": 0.00006},
                          {"type": "edge_wear", "amount": kw["blade_edge"], "radius": 0.00028, "scuff": 0, "roughness": 0.2,
                           "color": [0.86, 0.88, 0.92]}]}
    return {"base": [b, b * 1.04, b * 1.15], "metallic": 1, "roughness": kw.get("blade_rough", 0.36),
            "procs": [{"type": "sandblasted", "roughness": kw.get("blade_rough", 0.36), "size": 0.00008, "depth": 0.25, "sparkle": 0.1},
                      {"type": "round_edges", "radius": 0.00005}]}


HIDDEN = {"opacity": 0, "camera_invisible": True, "no_shadow": True}


def materials(**kw):
    m = {
        # --- body
        "leatherette_black": LEATHER[kw.get("leather", "pebble")],
        "aluminum_silver_chrome": satin_chrome(),
        "chrome_polished": "chrome",
        "magnesium_chassis_black": {"preset": "aluminum_cast", "override": {"base": [0.42, 0.42, 0.43]}},
        "shutter_blade_dark": "steel_phosphate_dark",
        "shutter_blade_grey": {"base": [0.3, 0.3, 0.31], "metallic": 1, "roughness": 0.42,
                               "procs": [{"type": "sandblasted", "roughness": 0.42, "size": 0.0001, "depth": 0.3}]},
        "led_lens_green": "led_green",
        "pcb_green": {"base": [0.015, 0.16, 0.06], "roughness": 0.3, "clearcoat": 0.6, "clearcoat_roughness": 0.1},
        "ceramic_black": {"base": [0.03, 0.03, 0.034], "roughness": 0.55},
        "^lcd_panel$": "lcd_panel_off",
        "lcd_screen_active": {"preset": "lcd_panel", "override": {"procs": [{"type": "lcd_screen", "brightness": kw.get("lcd", 1.6)}]}},
        "^stainless_steel$": "stainless_brushed",
        "node:^mount_ring$": lathe_steel((0, 1, 0)),
        "node:^dial_shutter$": satin_chrome(circ=[-0.027, 0.019, 0.049]),
        "node:^dial_iso$": satin_chrome(circ=[0.0595, 0.019, 0.047]),
        "node:^rear_thumb_wheel$": satin_chrome(circ=[-0.040, 0.0295, 0.039]),
        # --- lens
        "node:^(lens_(aperture_ring|barrel_front|barrel_rear|dof_ring|focus_ring|focus_tab|name_ring)|hood_.*)$": lens_black(cut=kw.get("cut")),
        "anodized_black_matte": cell_black(cut=kw.get("cut") and kw["cut"] * 0.65),
        "steel_blued_blade": blade(kw),
        "chrome_mount": lathe_steel((0, 1, 0), color=(0.66, 0.66, 0.67), rough=0.12),
        "aluminum_machined": {"base": [0.91, 0.92, 0.92], "metallic": 1, "roughness": 0.26,
                              "procs": [{"type": "machined", "color": [0.91, 0.92, 0.92], "axis": [0, 1, 0], "pitch": 0.00015},
                                        {"type": "round_edges", "radius": 0.0002}]},
        "^brass$": {"preset": "brass", "override": {"roughness": 0.25}},
    }
    if kw.get("spring_fix"):
        # the auto preset (spring_steel) has a rainbow oil film that looks wrong on the hot-shoe spring
        m["steel_spring_blued"] = {"base": [0.20, 0.205, 0.22], "metallic": 1, "roughness": 0.3,
                                   "procs": [{"type": "brushed_metal", "roughness": 0.3, "anisotropy": 0.3, "direction": [0, 1, 0]}]}
    if kw.get("no_hood"):
        m["node:^hood_.*$"] = HIDDEN
    m.update(glass_mats(**{k: v for k, v in kw.items() if k in ("dust", "smudges", "tint_dist", "coat_strength", "wipe")}))
    return m


# ---------------------------------------------------------------- lights (camera relative)
def cam_dir(az, el):
    a, e = math.radians(az), math.radians(el)
    return [math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)]


def L(name, az, el, dist, size, power, target, cam_az=0.0, color=None, style=None, spread=None, aim=None, **extra):
    """Rect light on a sphere around `target`: az is measured from the camera azimuth (+ = camera right), el above the horizon."""
    d = cam_dir(cam_az + az, el)
    pos = [round(target[i] + d[i] * dist, 5) for i in range(3)]
    l = {"type": "rect", "name": name, "pos": pos, "target": [round(x, 5) for x in (aim or target)], "size": list(size), "power": power}
    if color: l["color"] = color
    if style: l["style"] = style
    if spread: l["spread"] = spread
    l.update(extra)
    return l


def env(strength=0.02, bg=None, top=(0.9, 0.92, 1.0), bottom=(0.25, 0.25, 0.27)):
    e = {"type": "gradient", "top": list(top), "bottom": list(bottom), "strength": strength}
    if bg is not None:
        e["background"] = bg
    return e


def studio(cam_az, emitters, bg=(0.004, 0.004, 0.005), floor=(0, 0, 0), walls=(0.0, 0.0, 0.0), ceiling=(0, 0, 0)):
    """Black studio environment with soft-edged emitters at infinity (az given relative to the camera, + = camera right)."""
    ems = []
    for e in emitters:
        e = dict(e)
        # camera azimuth convention (0 = -Y, 90 = +X)  ->  env convention (CCW from +X)
        e["az"] = round((cam_az + e.pop("rel_az")) - 90.0, 3)
        ems.append(e)
    return {"type": "studio", "emitters": ems, "floor": list(floor), "walls": list(walls), "ceiling": list(ceiling),
            "strength": 1.0, "background": {"mode": "color", "color": list(bg)}}


def glow(rel_az, el, size_deg, intensity, soft=0.5, color=None, shape="rect"):
    e = {"rel_az": rel_az, "el": el, "size": list(size_deg), "intensity": intensity, "soft": soft, "shape": shape}
    if color: e["color"] = color
    return e


def lens_layout(az, el, pull=0.04, k_ring=0.28, k_glass=0.65, k_mount=0.5, gmin=0.003):
    """Explode offsets (model space, metres) along -Y for the lens, front-to-rear order and host parts from the manifest.
    The manifest hints use a constant 5 mm face-to-face gap, which overlaps in any three-quarter view; here the gap between
    neighbours is k * (r_a + r_b) * cot(theta), theta = angle between the view direction and the optical axis, so that
    consecutive discs / rings clear each other on screen (glass fully, rings mostly). Iris blades keep the hint pitch."""
    sys.path.insert(0, ROOT)
    from setpiece import glb
    man = json.load(open(os.path.join(ROOT, "models/camera_lens/manifest.json")))
    h = man["explode_hints"]
    nodes = {n["name"]: n["bbox"] for n in glb.load(os.path.join(ROOT, LENS))["nodes"]}
    cos_t = math.cos(math.radians(el)) * math.cos(math.radians(az))
    cot = cos_t / math.sqrt(1 - cos_t * cos_t)
    order = list(reversed(h["order_front_to_rear"]))          # rear (mount) first
    off, prev = {}, None
    for name in order:
        lo, hi = nodes[name]
        r = max(hi[0] - lo[0], hi[2] - lo[2]) / 2
        if prev is None:
            o = -pull
        elif name.startswith("iris_blade") and prev[0].startswith("iris_blade"):
            o = prev[3] - 0.0016
        else:
            k = k_glass if (name.startswith("glass") or prev[0].startswith("glass")) else k_ring
            if len(off) < 7:
                k = max(k, k_mount)                            # the first parts off the mount are the widest: keep them clear
            if name.startswith("iris_blade") or prev[0].startswith("iris_blade"):
                k = 0.3
            g = max(gmin, k * (r + prev[1]) * cot)
            o = prev[2] - g - hi[1]                            # rear face of this part sits g in front of the previous front face
        off[name] = o
        prev = (name, r, lo[1] + o, o)
    out = {}
    for name, o in off.items():
        out["^%s$" % name] = [0, round(o, 5), 0]
    for child, host in h["hosts"].items():
        if host in off and child in nodes:
            out["^%s$" % child] = [0, round(off[host], 5), 0]
    return out


def lens_explode(scale=1.0, pull=0.03):
    """Explode groups (metres, model space) for the lens from the manifest hints: offsets along -Y, plus an extra pull."""
    man = json.load(open(os.path.join(ROOT, "models/camera_lens/manifest.json")))
    offs = man["explode_hints"]["offset_y_mm"]
    out = {}
    for node, y in offs.items():
        if node.startswith("cap_"):
            continue
        out["^%s$" % node] = [0, round((y * scale) / 1000.0 - pull, 5), 0]
    return out


def q(mode, spp, depth=10, tdepth=40, adaptive=0.05, min_spp=None, scale=0.38, dspp=6, clamp=6.0, time_limit=1100):
    if mode == "draft":
        return {"preset": "draft", "scale": scale, "spp": dspp, "max_depth": min(depth, 8), "transmission_depth": tdepth, "threads": 1}
    return {"preset": "final", "spp": spp, "min_spp": min_spp or 3, "adaptive": adaptive, "max_depth": depth,
            "transmission_depth": tdepth, "clamp": clamp, "threads": 2, "time_limit": time_limit}


# ---------------------------------------------------------------- scenes
PASS2 = set(filter(None, os.environ.get("CAM_PASS2", "top_plate").split(",")))   # scenes re-rendered with the later tweaks


def scenes(mode):
    S = {}
    p2 = lambda n: n in PASS2
    C = [0.006, -0.016, 0.043]          # subject centre (world, on the floor)

    # ---------- 1 hero (second pass: 22 deg off the lens axis so the iris shows, finer blacker leatherette, more samples)
    az, el = 20, 11
    tgt = [0.004, -0.02, 0.045]
    S["hero"] = {
        "name": "HALDEN R1 hero: front three-quarter on gloss black",
        "subject": [BODY, LENS], "shot": "hero",
        "view": {"azimuth": az, "elevation": el, "focal_mm": 90, "fill": 0.72, "fstop": 22, "focus_on": "lens_name_ring"},
        "stage": "gloss_black",
        "lighting": {"lights": [
            L("key_soft", -38, 52, 0.42, (0.34, 0.30), 1.5, tgt, az, style="softbox"),
            L("strip_left", -100, 14, 0.36, (0.05, 0.42), 1.0, tgt, az, style="strip"),
            L("strip_right", 50, 16, 0.36, (0.05, 0.42), 1.3, tgt, az, style="strip"),
            L("rim_top", 160, 48, 0.45, (0.30, 0.10), 0.45, tgt, az, style="strip"),
            L("front_card", -12, 26, 0.50, (0.30, 0.34), 0.60, tgt, az, style="softbox"),
            L("lens_strip", -62, 22, 0.40, (0.05, 0.36), 0.55, tgt, az, style="strip"),
            L("iris_rake", -35, 6, 0.50, (0.10, 0.10), 0.34, tgt, az, style="softbox"),
        ], "env": studio(az, [glow(180, 7, (150, 26), 0.30, soft=0.6)])},
        "materials": materials(no_hood=True, leather=HERO_LEATHER, blade_rough=0.3, blade_base=0.14, blade_edge=0.9, spring_fix=True),
        "look": {"name": "product_dark", "exposure": -0.15},
        "size": [1800, 1200], "seed": 7, "qa": {"rounds": 0},
        "quality": q(mode, 28, depth=10, tdepth=40, adaptive=0.015, min_spp=12, time_limit=200),
    }

    # ---------- 2 front_glass (second pass: lit iris, deeper focus, more samples)
    az, el = 9, 3
    tgt = [0.0, -0.051 , ZOFF]
    S["front_glass"] = {
        "name": "HALDEN 35/1.4 front element macro",
        "subject": [BODY, LENS], "shot": "macro",
        "view": {"azimuth": az, "elevation": el, "focal_mm": 100, "look_at": "lens_name_ring", "fill": 0.92, "fstop": 40,
                 "focus_on": "lens_paint_name_ring"},
        "stage": "gloss_black",
        "lighting": {"lights": [
            L("soft_left", -34, 30, 0.30, (0.13, 0.16), 1.5, tgt, az, style="softbox"),
            L("strip_right", 38, 12, 0.28, (0.025, 0.30), 1.0, tgt, az, style="strip"),
            L("top_strip", 0, 60, 0.28, (0.26, 0.035), 0.8, tgt, az, style="strip"),
            L("axis_soft", -17, 9, 0.36, (0.07, 0.09), 0.10, tgt, az, style="softbox"),
            L("axis_octa", 8, 22, 0.36, (0.06, 0.06), 0.07, tgt, az, style="octa"),
            L("iris_rake", -25, 17, 0.34, (0.05, 0.07), 0.14, tgt, az, style="softbox"),
        ], "env": studio(az, [glow(180, 10, (140, 30), 0.05, soft=0.6)])},
        "materials": materials(no_hood=True, dust=0.025, smudges=0.0, wipe=0.0, blade_rough=0.3, blade_base=0.12, blade_edge=0.9),
        "look": {"name": "macro_crisp", "exposure": -0.6, "contrast": 1.22, "chromatic_aberration": 0.05},
        "size": [1800, 1200], "seed": 11, "qa": {"rounds": 0},
        "quality": q(mode, 28, depth=10, tdepth=40, adaptive=0.03, min_spp=8, time_limit=360),
    }

    # ---------- 3 top_plate
    az, el = 196, 58
    tgt = [0.006, 0.019, 0.082]
    S["top_plate"] = {
        "name": "HALDEN R1 top plate detail",
        "subject": [BODY, LENS], "shot": "high_angle",
        "view": {"azimuth": az, "elevation": el, "focal_mm": 100, "look_at": "^top_plate$", "fill": 0.9, "fstop": 13,
                 "focus_on": "dial_shutter_numerals"},
        "stage": "gloss_black",
        "lighting": {"lights": [
            L("top_soft", -150, 58, 0.45, (0.30, 0.24), 0.20, tgt, az, style="softbox"),
            L("strip_left", -80, 28, 0.30, (0.04, 0.36), 0.7, tgt, az, style="strip"),
            L("strip_right", 75, 24, 0.30, (0.04, 0.36), 0.5, tgt, az, style="strip"),
            L("front_fill", 0, 30, 0.45, (0.30, 0.16), 0.4, tgt, az, style="softbox"),
        ], "env": studio(az, [glow(180, 55, (170, 70), 0.07, soft=0.8)])},
        "materials": materials(no_hood=True, spring_fix=p2("top_plate")),
        "look": {"name": "macro_crisp", "exposure": -0.2, "chromatic_aberration": 0.0},
        "size": [1800, 1200], "seed": 5, "qa": {"rounds": 0},
        "quality": q(mode, 14, depth=8, tdepth=24, adaptive=0.03, min_spp=6, time_limit=280) if p2("top_plate") else q(mode, 8, depth=8, tdepth=24),
    }

    # ---------- 4 rear
    az, el = 200, 12
    tgt = [0.006, 0.03, 0.045]
    S["rear"] = {
        "name": "HALDEN R1 rear: LCD on, controls, eyepiece",
        "subject": [BODY, LENS], "shot": "rear_three_quarter",
        "view": {"azimuth": az, "elevation": el, "focal_mm": 90, "fill": 0.76, "fstop": 16, "focus_on": "rear_lcd_bezel"},
        "stage": "gloss_black",
        "lighting": {"lights": [
            L("key_soft", 42, 50, 0.42, (0.34, 0.30), 1.3, tgt, az, style="softbox"),
            L("strip_left", -95, 14, 0.36, (0.05, 0.42), 0.9, tgt, az, style="strip"),
            L("strip_right", 82, 14, 0.36, (0.05, 0.42), 0.9, tgt, az, style="strip"),
            L("rim_top", 165, 48, 0.45, (0.30, 0.10), 0.45, tgt, az, style="strip"),
            L("front_soft", -40, 8, 0.50, (0.45, 0.14), 0.6, tgt, az, style="softbox"),
        ], "env": studio(az, [glow(180, 6, (150, 24), 0.26, soft=0.6)])},
        "materials": materials(no_hood=True, lcd=1.4, spring_fix=p2("rear"), leather="pebble" if p2("rear") else "fine"),
        "look": {"name": "product_dark", "exposure": -0.35},
        "size": [1800, 1200], "seed": 3, "qa": {"rounds": 0},
        "quality": q(mode, 10, depth=8, tdepth=24) if p2("rear") else q(mode, 10, depth=8, tdepth=24, adaptive=0.03, min_spp=5),
    }

    # ---------- 5 exploded (second pass: 3:2, diagonal, gaps sized so parts do not overlap in this view)
    az, el = 56, 33
    ex = lens_layout(az, el, pull=0.025)
    S["exploded"] = {
        "name": "HALDEN R1: lens removed and exploded along the optical axis",
        "subject": [BODY, LENS], "shot": "exploded",
        "explode": {"amount": 1.0, "auto": False, "groups": ex},
        "view": {"azimuth": az, "elevation": el, "focal_mm": 135, "fill": 0.95, "dof": "deep"},
        "stage": {"name": "gradient_backdrop", "top": [0.40, 0.42, 0.46], "bottom": [0.90, 0.90, 0.89]},
        "lighting": {"rig": "product_white", "intensity": 0.8},
        "materials": materials(tint_dist=0.012, leather="fine3", blade_base=0.15, blade_edge=0.6),
        "look": {"name": "product_clean", "exposure": -0.1},
        "size": [1800, 1200], "seed": 2, "qa": {"rounds": 0},
        "quality": q(mode, 24, depth=12, tdepth=48, adaptive=0.03, min_spp=8, time_limit=240, scale=0.38),
    }

    # ---------- 6 section
    az, el = 83, 7
    tgt = [0.0, -0.012, ZOFF]
    S["section"] = {
        "name": "HALDEN R1 + 35/1.4: capped section through the optical axis",
        "subject": [BODY, LENS], "shot": "section",
        # cap false = caps keep the material of the cut solid; the materials carry their own cut-face tint (cut_face())
        "section": {"normal": [1, 0, 0], "point": [0.0, 0.0, ZOFF], "cap": False},
        "view": {"azimuth": az, "elevation": el, "focal_mm": 120, "fill": 0.95, "dof": "deep"},
        "stage": {"name": "seamless_grey", "color": [0.5, 0.51, 0.53]},
        "lighting": {"lights": [
            L("key_soft", -32, 42, 0.50, (0.50, 0.40), 2.6, tgt, az, style="softbox"),
            L("fill_right", 42, 8, 0.60, (0.40, 0.50), 1.0, tgt, az, style="softbox"),
            L("rim_back", 150, 50, 0.50, (0.40, 0.14), 1.0, tgt, az, style="strip"),
            L("under_card", -5, -35, 0.45, (0.40, 0.25), 0.6, tgt, az, style="softbox"),
        ], "env": {"type": "studio", "emitters": [], "floor": [0.22, 0.22, 0.23], "walls": [0.16, 0.16, 0.17], "ceiling": [0.3, 0.3, 0.3],
                   "strength": 1.0}},
        "materials": materials(tint_dist=0.02, cut=14.0, no_hood=True),
        "look": {"name": "product_clean", "exposure": 0.0},
        "size": [1800, 1200], "seed": 4, "qa": {"rounds": 0},
        "quality": q(mode, 9, depth=12, tdepth=48),
    }
    return S


def main():
    mode = "draft" if len(sys.argv) > 1 and sys.argv[1] == "draft" else "final"
    only = [a for a in sys.argv[2:] if not a.startswith("--to=")] or None
    to = next((a[5:] for a in sys.argv[2:] if a.startswith("--to=")), None)
    png = next((a[6:] for a in sys.argv[2:] if a.startswith("--png=")), None)     # e.g. --png=out/camera/f2_%s.png
    only = [a for a in (only or []) if not a.startswith("--png=")] or None
    for name, sc in scenes(mode).items():
        if only and name not in only:
            continue
        if mode == "draft":
            sc["output"] = "out/camera/d_%s.png" % name
            path = os.path.join(ROOT, "out/camera/d_%s.json" % name)
        else:
            sc["output"] = (png % name) if png else "out/showcase/camera/%s.png" % name
            path = os.path.join(ROOT, to or "scenes/camera", "%s.json" % name)
        with open(path, "w") as f:
            json.dump(sc, f, indent=1)
        print(path)


if __name__ == "__main__":
    main()
