"""Stages: the set the subject stands on. Each builder returns core primitives + materials (+ optional background).

A stage is built AFTER the subject is placed (its lowest point rests on z = floor_z) and the camera is chosen, so
sweeps always face the camera and always cover the frame. Stage materials come from the preset library when a
suitable preset exists (first of `candidates`), otherwise from the fallback constants below.
"""
import math
from . import materials as M

SEAMLESS_COLOURS = {
    "white": [0.80, 0.80, 0.79], "grey": [0.36, 0.36, 0.37], "black": [0.012, 0.012, 0.013], "charcoal": [0.07, 0.07, 0.075],
    "sand": [0.62, 0.52, 0.38], "blue": [0.10, 0.22, 0.45], "red": [0.50, 0.06, 0.05], "green": [0.12, 0.32, 0.16],
    "olive": [0.22, 0.24, 0.12], "cream": [0.78, 0.72, 0.60], "teal": [0.05, 0.30, 0.32], "orange": [0.75, 0.30, 0.06],
}


def _mat(name, candidates, fallback, override=None):
    params, used = M.first_available(candidates, fallback)
    params.update(override or {})
    params["name"] = name
    return params


def _cyc(ctx, material, radius_mul=3.0):
    R, D = ctx["radius"], ctx["cam_dist"]
    depth = 5 * R
    width = max(40 * R, 3.2 * (D + depth + 30 * R) * ctx["tan_x"])
    return {"type": "cyc", "name": "stage_backdrop", "pos": [ctx["center"][0], ctx["center"][1], ctx["floor_z"] - 1e-4 * R],
            "yaw": ctx["yaw"], "width": width, "depth": depth, "front": max(30 * R, 1.6 * D), "height": max(30 * R, 2.0 * D),
            "radius": radius_mul * R, "material": material}


def _plane(ctx, material, size_mul=400, name="stage_floor", dz=0.0):
    R = ctx["radius"]
    s = max(size_mul * R, 6 * ctx["cam_dist"])
    return {"type": "plane", "name": name, "pos": [ctx["center"][0], ctx["center"][1], ctx["floor_z"] - 1e-4 * R + dz], "size": [s, s],
            "yaw": ctx["yaw"], "material": material}


def _seamless(colour):
    def build(ctx, opts):
        base = opts.get("color") or SEAMLESS_COLOURS[colour]
        m = _mat("stage_paper", ["paper_seamless_" + colour, "seamless_paper", "paper_backdrop", "paper_matte"],
                 {"roughness": 0.62, "specular": 0.4}, {"base": base})
        return {"primitives": [_cyc(ctx, "stage_paper")], "materials": [m]}
    return build


def _bench_dark(ctx, opts):
    R = ctx["radius"]
    m = _mat("stage_bench", ["bench_dark", "workbench_dark", "rubber_mat_dark", "slate_dark", "steel_plate_dark"],
             {"base": [0.045, 0.047, 0.05], "roughness": 0.48, "specular": 0.6,
              "procs": [{"type": "noise", "scale": 60.0 / max(R, 1e-3) * 0.1, "color2": [0.02, 0.02, 0.022], "amount": 0.45, "roughness_var": 0.18}]})
    return {"primitives": [_plane(ctx, "stage_bench")], "materials": [m],
            "background": {"mode": "gradient", "top": [0.012, 0.012, 0.014], "bottom": [0.03, 0.03, 0.034]}}


def _concrete(ctx, opts):
    R = ctx["radius"]
    m = _mat("stage_concrete", ["concrete_floor", "concrete_polished", "concrete_raw", "concrete"],
             {"base": [0.33, 0.33, 0.32], "roughness": 0.72,
              "procs": [{"type": "noise", "scale": 8.0 / max(R, 1e-3), "color2": [0.22, 0.22, 0.215], "amount": 0.5, "roughness_var": 0.15}]})
    w = _mat("stage_wall", ["plaster_wall", "wall_painted_grey"], {"base": [0.30, 0.30, 0.31], "roughness": 0.8})
    wall = _cyc(ctx, "stage_wall", radius_mul=0.02)
    wall["depth"] = 9 * R
    wall["name"] = "stage_wall"
    wall["pos"] = [wall["pos"][0], wall["pos"][1], wall["pos"][2] - 2e-4 * R]
    return {"primitives": [wall, _plane(ctx, "stage_concrete", size_mul=18)], "materials": [m, w]}


def _table(kind, cands, fallback):
    def build(ctx, opts):
        R = ctx["radius"]
        m = _mat("stage_table", cands, fallback)
        fp = ctx["footprint"]
        side = max(7 * R, 2.5 * max(fp))
        th = 0.25 * R
        top = {"type": "box", "name": "stage_table", "pos": [ctx["center"][0], ctx["center"][1], ctx["floor_z"] - th / 2 - 1e-4 * R],
               "size": [side * 1.6, side, th], "yaw": ctx["yaw"], "material": "stage_table"}
        # a plane on the top face marks the supporting surface for tools that look for the floor (QA)
        surf = {"type": "plane", "name": "stage_table_top", "pos": [ctx["center"][0], ctx["center"][1], ctx["floor_z"] - 0.5e-4 * R],
                "size": [side * 1.6, side], "yaw": ctx["yaw"], "material": "stage_table"}
        return {"primitives": [top, surf], "materials": [m],
                "background": {"mode": "gradient", "top": [0.02, 0.02, 0.022], "bottom": [0.06, 0.06, 0.065]}}
    return build


def _plinth(ctx, opts):
    R = ctx["radius"]
    fp = ctx["footprint"]
    h = float(opts.get("height", max(1.4 * R, 0.6 * max(fp))))
    side = float(opts.get("width", 1.25 * max(fp) + 0.1 * R))
    pm = _mat("stage_plinth", ["plinth_white", "plaster_white_matte", "paint_white_matte"], {"base": [0.74, 0.73, 0.71], "roughness": 0.7})
    wm = _mat("stage_wall", ["museum_wall", "plaster_wall", "wall_painted_grey"], {"base": [0.21, 0.20, 0.19], "roughness": 0.85})
    c = dict(ctx); c["floor_z"] = ctx["floor_z"] - h
    wall = _cyc(c, "stage_wall", radius_mul=0.3)
    wall["depth"] = 7 * R
    plinth = {"type": "box", "name": "stage_plinth", "pos": [ctx["center"][0], ctx["center"][1], ctx["floor_z"] - h / 2 - 1e-4 * R],
              "size": [side, side, h], "yaw": 0, "material": "stage_plinth"}
    surf = {"type": "plane", "name": "stage_plinth_top", "pos": [ctx["center"][0], ctx["center"][1], ctx["floor_z"] - 0.5e-4 * R],
            "size": [side, side], "yaw": 0, "material": "stage_plinth"}   # marks the supporting surface (QA floor detection)
    return {"primitives": [wall, plinth, surf], "materials": [pm, wm]}


def _reflective(name, cands, fallback, bg):
    def build(ctx, opts):
        m = _mat("stage_" + name, cands, fallback)
        return {"primitives": [_plane(ctx, "stage_" + name)], "materials": [m], "background": bg}
    return build


def _catcher(bg):
    def build(ctx, opts):
        m = {"name": "stage_catcher", "base": [0.8, 0.8, 0.8], "roughness": 0.7, "shadow_catcher": True}
        b = dict(bg)
        if opts.get("color"):
            b = {"mode": "color", "color": opts["color"]}
        if opts.get("top") or opts.get("bottom"):
            b = {"mode": "gradient", "top": opts.get("top", bg.get("top", [0.5] * 3)), "bottom": opts.get("bottom", bg.get("bottom", [0.2] * 3))}
        return {"primitives": [_plane(ctx, "stage_catcher")], "materials": [m], "background": b}
    return build


def _transparent(ctx, opts):
    out = {"primitives": [], "materials": [], "background": {"mode": "transparent"}, "transparent": True}
    if opts.get("shadow", False):
        out["materials"] = [{"name": "stage_catcher", "base": [0.8, 0.8, 0.8], "roughness": 0.7, "shadow_catcher": True}]
        out["primitives"] = [_plane(ctx, "stage_catcher")]
    return out


def _none(ctx, opts):
    return {"primitives": [], "materials": []}


STAGES = {}
for _c in SEAMLESS_COLOURS:
    STAGES["seamless_" + _c] = {"doc": "Seamless %s paper sweep (floor curving up into the wall), always facing the camera. Option: color [r,g,b]." % _c,
                                "build": _seamless(_c), "options": ["color"]}
STAGES.update({
    "bench_dark": {"doc": "Dark, slightly mottled workbench slab filling the frame; near-black backdrop. Good for flat-lays and metal.", "build": _bench_dark, "options": []},
    "concrete_floor": {"doc": "Polished concrete floor with a grey wall behind.", "build": _concrete, "options": []},
    "wood_table": {"doc": "Wooden table top under the subject, dark backdrop.",
                   "build": _table("wood", ["wood_table", "oak_table", "oak_oiled", "walnut_table", "walnut_oiled"], {"base": [0.24, 0.13, 0.07], "roughness": 0.45, "clearcoat": 0.2}), "options": []},
    "marble_table": {"doc": "Polished marble slab under the subject, dark backdrop.",
                     "build": _table("marble", ["marble_table", "marble_polished", "marble_carrara_polished", "marble_nero"], {"base": [0.78, 0.77, 0.74], "roughness": 0.12, "specular": 1.0}), "options": []},
    "plinth_museum": {"doc": "Museum plinth (box) under the subject with a warm dark-grey gallery wall. Options: height, width (metres).", "build": _plinth, "options": ["height", "width"]},
    "mirror_floor": {"doc": "Perfect mirror floor, black surround.",
                     "build": _reflective("mirror", ["mirror", "mirror_floor"], {"base": [0.9, 0.9, 0.9], "metallic": 1, "roughness": 0.01},
                                          {"mode": "color", "color": [0.004, 0.004, 0.005]}), "options": []},
    "gloss_black": {"doc": "Black acrylic sheet: soft clear reflection of the subject, black surround. Classic for glass and watches.",
                    "build": _reflective("acrylic", ["acrylic_black_gloss", "acrylic_black", "piano_black"],
                                         {"base": [0.006, 0.006, 0.007], "roughness": 0.04, "specular": 1.0, "clearcoat": 1.0, "clearcoat_roughness": 0.02},
                                         {"mode": "color", "color": [0.003, 0.003, 0.004]}), "options": []},
    "infinite_white": {"doc": "Pure white limbo: only the contact shadow shows (shadow-catcher floor + white background). Option: color.",
                       "build": _catcher({"mode": "color", "color": [0.92, 0.92, 0.92]}), "options": ["color"]},
    "gradient_backdrop": {"doc": "Shadow-catcher floor over a vertical gradient background. Options: top, bottom [r,g,b].",
                          "build": _catcher({"mode": "gradient", "top": [0.10, 0.11, 0.13], "bottom": [0.42, 0.43, 0.46]}), "options": ["top", "bottom"]},
    "transparent": {"doc": "No set; PNG with alpha (transparent background). Option: shadow true = keep a shadow-catcher floor.", "build": _transparent, "options": ["shadow"]},
    "none": {"doc": "No set at all; the environment is the background.", "build": _none, "options": []},
})


def names():
    return list(STAGES.keys())


def build(name, ctx, opts=None):
    """ctx: center [x,y,z], floor_z, radius, yaw (deg, camera azimuth), cam_dist, tan_x, footprint (sx, sy)."""
    return STAGES[name]["build"](ctx, opts or {})
