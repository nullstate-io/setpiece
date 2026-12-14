#!/usr/bin/env python3
"""Writes the six M16 scene files in this directory (shared material set, one place to tune).
Run: python3 scenes/m16/gen_scenes.py   (from the project root). The JSON files are what gets rendered;
this script only keeps their shared parts (materials, explode layout) consistent."""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = "models/m16/m16.glb"

# ---------------------------------------------------------------- materials (every GLB material gets an intentional finish)
GREY = [0.085, 0.088, 0.096]      # A1 grey-black hard anodize
MAGC = [0.19, 0.195, 0.2]         # magazine: lighter grey anodize + dry-film lube
POLY = [0.015, 0.015, 0.017]      # black glass-filled furniture


def materials(wear=1.0):
    return {
        # receivers, charging handle, buffer tube, slip ring: grey-black anodize, slight edge wear
        "anodized_grey_black": {
            "base": GREY, "metallic": 0.8, "roughness": 0.37,
            "procs": [{"type": "anodized", "color": GREY, "roughness": 0.37, "metallic": 0.8, "blast": 0.6, "lines": 0.12, "mottle": 0.25},
                      {"type": "round_edges", "radius": 0.0004},
                      {"type": "edge_wear", "amount": 0.1 * wear, "radius": 0.0004, "scuff": 0.0, "color": [0.22, 0.225, 0.235], "roughness": 0.4, "contrast": 0.9},
                      {"type": "grime", "amount": 0.3}]},
        # barrel, front sight base, flash hider: parkerized, dry and matte, grey-green cast
        "parkerized_steel": {
            "base": [0.06, 0.066, 0.06], "metallic": 0.5, "roughness": 0.72,
            "procs": [{"type": "parkerized", "color": [0.06, 0.066, 0.06], "roughness": 0.72, "metallic": 0.5, "mottle": 0.35, "oil": 0.08},
                      {"type": "round_edges", "radius": 0.0004},
                      {"type": "edge_wear", "amount": 0.1 * wear, "radius": 0.0004, "color": [0.2, 0.205, 0.2], "roughness": 0.45, "contrast": 0.9},
                      {"type": "grime", "amount": 0.4}]},
        # pins, selector, sights, swivels: dark oily phosphate
        "steel_phosphate_dark": "steel_phosphate_dark",
        # furniture: black polymer, smoother and blacker than the metal (sheen difference)
        "polymer_black": {
            "base": POLY, "metallic": 0, "roughness": 0.5, "specular": 1.0, "sheen": 0.12, "sheen_roughness": 0.5,
            "procs": [{"type": "polymer_fiber", "color": POLY, "roughness": 0.5, "flecks": 0.1, "fleck_color": [0.1, 0.1, 0.1], "texture": 0.3, "flow": 0.3},
                      {"type": "round_edges", "radius": 0.0008},
                      {"type": "edge_wear", "amount": 0.04, "radius": 0.0008, "contrast": 0.1, "color": [-1, -1, -1]}]},
        "rubber_black": "rubber_black",
        # magazine: aluminium, lighter grey than the receivers, rubbed edges
        "aluminum_mag_grey": {
            "base": MAGC, "metallic": 0.85, "roughness": 0.5,
            "procs": [{"type": "anodized", "color": MAGC, "roughness": 0.5, "metallic": 0.85, "blast": 0.35, "lines": 0.05},
                      {"type": "round_edges", "radius": 0.0008},
                      {"type": "edge_wear", "amount": 0.06 * wear, "radius": 0.0004, "scuff": 0.0, "color": [0.32, 0.325, 0.33], "roughness": 0.45, "contrast": 0.9},
                      {"type": "scratches", "density": 0.1, "direction": [0, 0, 1], "reveal": 0.1, "color": [0.3, 0.3, 0.31]},
                      {"type": "grime", "amount": 0.3}]},
        # bolt carrier group: hard chrome, bright but not a mirror
        "chrome_bolt": {
            "base": [0.55, 0.56, 0.57], "metallic": 1, "roughness": 0.13,
            "procs": [{"type": "polished_metal", "color": [0.55, 0.56, 0.57], "roughness": 0.13, "haze": 0.45, "scratches": 0.5},
                      {"type": "round_edges", "radius": 0.0003}]},
        "aluminum_heat_shield": {"base": [0.55, 0.56, 0.57], "metallic": 1, "roughness": 0.5,
            "procs": [{"type": "sandblasted", "color": [0.55, 0.56, 0.57], "metallic": 1, "roughness": 0.5}, {"type": "round_edges", "radius": 0.0003}]},
        "stainless_steel": "stainless_bead_blasted",
        "spring_steel": "spring_steel",
        "paint_white_fill": "paint_white_fill",
        "paint_red_fill": "paint_red_fill",
        # sling: black nylon webbing
        "nylon_webbing.*": {
            "base": [0.022, 0.023, 0.022], "roughness": 0.8, "specular": 0.5, "sheen": 0.3, "sheen_roughness": 0.4,
            "procs": [{"type": "fabric_weave", "style": 2, "thread_size": 0.0011, "depth": 0.8, "color_var": 0.25, "fuzz": 0.2, "sheen": 0.3}]},
    }


# the sling is seen edge-on in side views and reads as a wire: shown only in the exploded view (laid out flat)
HIDE_SLING = ["^sling_"]

# ---------------------------------------------------------------- exploded layout (metres, model axes: X muzzle, Y left, Z up)
# Starts from manifest explode_hints (dir * dist_mm), then opened up by eye so nothing hides anything from the
# right-front three-quarter camera and the layout fills a 3:2 frame. Later patterns override earlier ones.
MYG = {"stock": [-0.17, 0, 0], "lower": [0, 0, 0], "upper": [0, 0, 0.10], "ch": [-0.08, 0, 0.22], "bcg": [-0.04, 0, 0.31],
       "barrel": [0.13, 0, 0], "hg": [0.13, 0, 0], "mag": [0.03, 0, -0.17], "sling": [0.50, -0.42, -0.13]}
MYNODE = {
    "lower_buffer_spring": [-0.14, 0, 0.10], "lower_buffer_bumper": [-0.04, 0, 0.10], "lower_buffer": [-0.02, 0, 0.10],
    "lower_pistol_grip": [-0.045, 0, -0.10], "lower_grip_cap": [-0.055, 0, -0.125],
    "lower_grip_lock_washer": [-0.063, 0, -0.143], "lower_grip_screw": [-0.07, 0, -0.158],
    "barrel_extension": [0.08, 0, 0.0], "barrel_index_pin": [0.08, 0, 0.025],
    "barrel_lock_washer": [0.165, 0, 0.0], "barrel_flash_hider": [0.195, 0, 0.0],
    "hg_heat_shield_left": [0.13, 0.10, 0.04], "hg_left": [0.13, 0.19, 0.08],
    "hg_heat_shield_right": [0.13, -0.10, -0.04], "hg_right": [0.13, -0.19, -0.08],
    "mag_follower": [0.03, 0, -0.12], "mag_spring": [0.13, 0, -0.17], "mag_floorplate": [0.03, 0, -0.21],
}


def explode_layout():
    """Group offsets chosen by eye (MYG) + my per-node overrides (MYNODE); every other small part keeps the manifest's
    per-node hint RELATIVE to its group hint (pins pulled sideways, springs lifted...). Baked per node into the scene."""
    man = json.load(open(os.path.join(HERE, "..", "..", "models", "m16", "manifest.json")))
    hints = man.get("explode_hints", {})
    out = {}
    for part in man["parts"]:
        n, g = part["node"], part["group"]
        base = MYG.get(g, [0, 0, 0])
        if n in MYNODE:
            off = MYNODE[n]
        elif isinstance(hints.get(n), list) and isinstance(hints.get(g), list):
            off = [round(base[i] + hints[n][i] - hints[g][i], 4) for i in range(3)]
        else:
            off = base
        out["^%s$" % n] = off
    return out


EXPLODE = explode_layout()
LD = "draft"   # the scene files carry their final quality; look-dev overrides it on the command line


def write(name, scene):
    scene.setdefault("seed", 1)
    scene["output"] = "out/showcase/m16/%s.png" % name
    with open(os.path.join(HERE, name + ".json"), "w") as f:
        json.dump(scene, f, indent=1)
        f.write("\n")


def FINALQ(spp, seconds):
    # preset "final" = full resolution + OIDN. The shared 2-core machine and the single final-render lock set the budget:
    # spp is the cap, time_limit (progressive, evenly sampled) bounds each render so all six fit before the deadline.
    return {"preset": "final", "spp": spp, "min_spp": 12, "adaptive": 0.02, "max_depth": 8, "clamp": 5.0, "time_limit": seconds}


FINAL = FINALQ(16, 60)

# ---------------------------------------------------------------- 1. hero
write("hero", {
    "name": "M16A1 hero: low-key studio, right three-quarter, long lens, rim strips on black acrylic",
    "subject": [{"file": MODEL, "rotation": [0, -12.5, 0]}],     # rests on the rear swivel / stock toe and the magazine
    "hide": HIDE_SLING,
    "shot": "hero",
    "view": {"azimuth": 38, "elevation": 10, "focal_mm": 150, "fill": 0.92, "fstop": 11},
    "stage": "gloss_black",
    "environment": "black",
    "lighting": [
        {"type": "rect", "name": "rim_top", "pos": [-0.9, 1.5, 1.08], "target": [0.5, 0.0, 0.22], "size": [2.2, 0.2], "power": 240,
         "color": [1.0, 0.99, 0.97], "style": "strip", "spread": 0.35},
        {"type": "rect", "name": "kick_muzzle", "pos": [1.7, 1.9, 0.55], "target": [0.75, 0.0, 0.2], "size": [0.25, 1.2], "power": 26,
         "color": [0.96, 0.98, 1.05], "style": "strip", "spread": 0.35},
        {"type": "rect", "name": "side_sheen", "pos": [-1.0, -1.5, 0.5], "target": [0.45, 0.0, 0.18], "size": [1.4, 1.0], "power": 22,
         "color": [1.03, 1.0, 0.95], "style": "softbox", "spread": 0.7},
        {"type": "rect", "name": "top_soft", "pos": [0.7, -0.75, 1.55], "target": [0.5, 0.0, 0.15], "size": [2.4, 1.1], "power": 30,
         "color": [1.0, 1.0, 1.0], "style": "softbox", "spread": 0.8}],
    "materials": materials(),
    "look": "product_dark",
    "size": [1800, 1200], "quality": FINALQ(48, 100), "qa": {"rounds": 0},
})

# ---------------------------------------------------------------- 2. profiles
# softbox_key rig written out (so a raking strip can be added: the magazine-well engraving is unfilled and only reads
# in grazing light); mirrored in Y for the right side.
def profile_light(side):
    s = 1.0 if side == "left" else -1.0
    return {"lights": [
        {"type": "rect", "name": "key", "pos": [1.30, 0.74 * s, 0.89], "target": [0.49, 0.0, 0.13], "size": [1.43, 1.43], "power": 24,
         "color": [1.05, 1.0, 0.95], "style": "softbox", "spread": 1.0},
        {"type": "rect", "name": "kicker", "pos": [-0.31, -0.95 * s, 1.18], "target": [0.49, 0.0, 0.13], "size": [0.46, 1.02], "power": 16,
         "color": [1.02, 1.0, 0.97], "style": "strip", "spread": 0.5},
        {"type": "rect", "name": "rake_top", "pos": [0.47, 0.40 * s, 1.15], "target": [0.43, 0.016 * s, 0.12], "size": [1.3, 0.14], "power": 16 if side == "left" else 9,   # left: unfilled magazine-well engraving needs more rake
         "color": [1.0, 1.0, 1.0], "style": "strip", "spread": 0.5}],
        "env": {"type": "studio", "emitters": [
            {"az": 160.0 * s, "el": 20, "size": [80, 70], "intensity": 0.22, "color": [1, 1, 1], "shape": "rect", "soft": 0.22},
            {"az": 90.0 * s, "el": 85, "size": [100, 70], "intensity": 0.25, "color": [1, 1, 1], "shape": "rect", "soft": 0.22}],
            "walls": [0.09, 0.09, 0.09], "floor": [0.09, 0.09, 0.09], "ceiling": [0.09, 0.09, 0.09], "strength": 1.0,
            "background": {"mode": "color", "color": [0.92, 0.92, 0.92]}}}


for side, az in (("left", 180), ("right", 0)):
    write("profile_" + side, {
        "name": "M16A1 catalogue profile, %s side, orthographic" % side,
        "subject": MODEL,
        "shot": "catalog_profile",
        "view": {"azimuth": az, "elevation": 0, "ortho": True, "fill": 0.96, "dof": "deep"},
        "hide": HIDE_SLING,
        "stage": "infinite_white",
        "lighting": profile_light(side),
        "materials": materials(),
        "look": {"name": "catalog_white", "exposure": -0.2, "contrast": 1.08},
        "size": [1800, 760], "quality": FINALQ(64, 25), "qa": {"rounds": 0},
    })

# ---------------------------------------------------------------- 3. exploded
write("exploded", {
    "name": "M16A1 exploded, all components, right-front three-quarter",
    "subject": MODEL,
    "shot": "exploded",
    "view": {"azimuth": 15, "elevation": 22, "focal_mm": 100, "fill": 0.95, "dof": "deep"},
    "explode": {"amount": 1.0, "auto": False, "groups": EXPLODE},
    "stage": "infinite_white",
    "lighting": {"rig": "top_down_soft"},
    "materials": materials(),
    "look": {"name": "catalog_white", "exposure": -0.4},
    "size": [1800, 1200], "quality": FINALQ(32, 45), "qa": {"rounds": 0},
})

# ---------------------------------------------------------------- 4. detail
write("detail_receiver", {
    "name": "M16A1 receiver detail: selector and SAFE/SEMI/AUTO markings, shallow depth of field, raking key",
    "subject": MODEL,
    "shot": "macro",
    "view": {"azimuth": 193, "elevation": 8, "focal_mm": 100, "look_at": "lower_(selector|marking_fill_.*|bolt_catch|trigger)$", "fill": 0.56,
             "focus_on": "lower_marking_fill_semi", "fstop": 4.5, "offset": [0.08, 0.02]},
    "stage": "seamless_charcoal",
    "environment": "black",
    "lighting": [
        {"type": "rect", "name": "rake_key", "pos": [1.05, 0.3, 0.5], "target": [0.36, 0.015, 0.16], "size": [0.5, 0.3], "power": 17,
         "color": [1.03, 1.0, 0.95], "style": "softbox", "spread": 0.6},
        {"type": "rect", "name": "soft_fill", "pos": [-0.25, 1.1, 0.55], "target": [0.36, 0.015, 0.16], "size": [0.9, 0.7], "power": 1.3,
         "color": [0.95, 0.98, 1.05], "style": "softbox", "spread": 0.9},
        {"type": "rect", "name": "rim_top", "pos": [0.5, -0.5, 0.95], "target": [0.36, 0.0, 0.2], "size": [0.9, 0.12], "power": 30,
         "color": [1.0, 1.0, 1.0], "style": "strip", "spread": 0.4}],
    "hide": HIDE_SLING,
    "materials": materials(),
    "look": {"name": "macro_crisp", "contrast": 1.22, "exposure": 0.1},
    "size": [1800, 1200], "quality": FINALQ(40, 80), "qa": {"rounds": 0},
})

# ---------------------------------------------------------------- 5. atmosphere
SHAFT = {"pos": [-0.5, 1.9, 1.7], "target": [0.5, 0.0, 0.03], "cone": 21}
write("atmosphere", {
    "name": "M16A1 on a dark wooden workbench: thin haze, one warm light shaft from behind, a few dust motes",
    "subject": [{"file": MODEL, "lay_flat": True}],
    "shot": "bench_flatlay",
    "view": {"azimuth": 22, "elevation": 19, "focal_mm": 85, "fill": 0.84, "fstop": 4, "focus_on": "lower_receiver", "offset": [0, -0.12]},
    "stage": "wood_table",
    "environment": "black",
    "lighting": [
        dict(SHAFT, type="spot", name="shaft", blend=0.2, radius=0.025, power=800, color=[1.0, 0.86, 0.66]),
        {"type": "rect", "name": "cool_fill", "pos": [1.7, -1.7, 0.9], "target": [0.5, 0.0, 0.03], "size": [1.4, 0.9], "power": 14,
         "color": [0.75, 0.88, 1.15], "style": "softbox", "spread": 0.8}],
    "effects": [{"type": "god_rays", "density": 0.32},
                {"type": "dust_motes", "amount": 0.6, "size": 0.6, "beam": SHAFT}],
    "hide": HIDE_SLING,
    "materials": materials(1.3),
    "look": {"name": "moody", "exposure": 0.0, "contrast": 1.25, "bloom": 0.06},
    "size": [1800, 1200], "quality": FINALQ(20, 100), "qa": {"rounds": 0},
})
print("wrote scenes to", HERE)
