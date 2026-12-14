#!/usr/bin/env python3
"""Generates the end-to-end regression scenes (tests/regress_scenes/*.json + assets/).

    python3 tests/regress_gen.py        # rewrite every scene file and asset (deterministic; safe to re-run)

Each scene is a complete LOW-LEVEL core scene (docs/CORE_SCENE_FORMAT.md), 160x120 px, <= 8 spp, a few CPU-seconds.
Asset paths inside the scenes are relative to tests/regress_scenes/; tests/regress_run.py rewrites them to absolute
paths and sets `output` when it runs a scene. `_test` holds metadata for the runner (ignored by the core):
    cmds              list of core commands to run in order (default ["render"])
    expect_warnings   regexes of `setpiece:` stderr lines that are EXPECTED for this scene
    doc               what the scene covers
The three front-end scenes (fe_*.json) are HIGH-LEVEL specs (docs/SCENE_SPEC.md) run through `python3 -m setpiece render`.
Edit this script, not the JSON files, then re-run it and `tests/regress_run.py --update NAME` AFTER LOOKING at the image.
"""
import json, os, struct, zlib
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "regress_scenes")
ASSETS = os.path.join(OUT, "assets")
W, H = 160, 120
PISTOL = "models/samples/m1911.glb"


def render(spp=8, **kw):
    r = {"width": W, "height": H, "spp": spp, "min_spp": spp, "adaptive": 0, "max_depth": 5, "clamp": 8.0, "seed": 3,
         "threads": 1, "denoise": "none"}
    r.update(kw)
    return r


def cam(pos=(0, -1.6, 0.55), target=(0, 0, 0.12), fov=24, **kw):
    c = {"type": "persp", "pos": list(pos), "target": list(target), "fov": fov}
    c.update(kw)
    return c


FLOOR = {"name": "floor", "base": [0.45, 0.45, 0.47], "roughness": 0.6}
DIFF = {"name": "diffuse", "base": [0.8, 0.25, 0.2], "roughness": 0.7}
METAL = {"name": "metal", "base": [0.95, 0.75, 0.45], "metallic": 1, "roughness": 0.2}
GLASS = {"name": "glass", "base": [1, 1, 1], "transmission": 1, "roughness": 0.0, "ior": 1.5, "absorption_color": [0.6, 0.9, 0.7], "absorption_dist": 0.2}
PLANE = {"type": "plane", "pos": [0, 0, 0], "size": [6, 6], "material": "floor"}
KEY = {"type": "rect", "name": "key", "pos": [-0.9, -1.2, 1.5], "target": [0, 0, 0.1], "size": [0.8, 0.8], "power": 90}
DARK = {"type": "color", "color": [0.02, 0.02, 0.025]}
POST = {"tonemap": "agx", "exposure": 0.0}


def three(m1="diffuse", m2="metal", m3="glass", r=0.13):
    return [dict(PLANE), {"type": "sphere", "pos": [-0.32, 0, r], "radius": r, "material": m1},
            {"type": "sphere", "pos": [0, 0, r], "radius": r, "material": m2},
            {"type": "sphere", "pos": [0.32, 0, r], "radius": r, "material": m3}]


def scene(doc, materials, primitives, lights, env=None, camera=None, rs=None, post=None, **extra):
    s = {"_test": {"doc": doc}, "render": rs or render(), "camera": camera or cam(), "materials": materials,
         "primitives": primitives, "lights": lights, "env": env or dict(DARK), "post": post or dict(POST)}
    t = extra.pop("_test", None)
    if t: s["_test"].update(t)
    s.update(extra)
    return s


# ---------------------------------------------------------------- assets
def write_png(path, rgb):
    h, w, _ = rgb.shape
    raw = b"".join(b"\x00" + rgb[y].tobytes() for y in range(h))
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def write_glb(path, parts):
    """parts: [(node_name, material_name, rgba, centre, half_size)] -> one box mesh per node, Y-up glTF with node
    translations (so node transforms are exercised by the loader)."""
    bin_ = b""; views = []; accessors = []; meshes = []; nodes = []; mats = []
    def add(arr, target, typ, ctype, minmax=False):
        nonlocal bin_
        b = arr.tobytes(); off = len(bin_); bin_ += b + b"\x00" * (-len(b) % 4)
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(b), "target": target})
        a = {"bufferView": len(views) - 1, "componentType": ctype, "count": len(arr), "type": typ}
        if minmax: a["min"] = arr.min(0).tolist(); a["max"] = arr.max(0).tolist()
        accessors.append(a); return len(accessors) - 1
    faces = [((1, 0, 0), (0, 1, 0), (0, 0, 1)), ((-1, 0, 0), (0, 0, 1), (0, 1, 0)), ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
             ((0, -1, 0), (1, 0, 0), (0, 0, 1)), ((0, 0, 1), (1, 0, 0), (0, 1, 0)), ((0, 0, -1), (0, 1, 0), (1, 0, 0))]
    for name, mname, rgba, c, hs in parts:
        P = []; N = []; I = []
        for n, u, v in faces:
            n, u, v = np.array(n, float), np.array(u, float), np.array(v, float)
            b = len(P)
            for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                P.append((n + su * u + sv * v) * np.array(hs)); N.append(n)
            I += [b, b + 1, b + 2, b, b + 2, b + 3]
        P = np.array(P, np.float32); N = np.array(N, np.float32); I = np.array(I, np.uint16)
        pa = add(P, 34962, "VEC3", 5126, True); na = add(N, 34962, "VEC3", 5126); ia = add(I, 34963, "SCALAR", 5123)
        mats.append({"name": mname, "pbrMetallicRoughness": {"baseColorFactor": list(rgba), "metallicFactor": 0.0, "roughnessFactor": 0.6}})
        meshes.append({"name": name, "primitives": [{"attributes": {"POSITION": pa, "NORMAL": na}, "indices": ia, "material": len(mats) - 1}]})
        nodes.append({"name": name, "mesh": len(meshes) - 1, "translation": list(c)})
    g = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes, "meshes": meshes,
         "materials": mats, "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(bin_)}]}
    js = json.dumps(g, separators=(",", ":")).encode(); js += b" " * (-len(js) % 4)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(bin_)))
        f.write(struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(bin_), 0x004E4942) + bin_)


def make_assets():
    os.makedirs(ASSETS, exist_ok=True)
    # 64x64 texture: colour quadrants + a diagonal stripe (orientation is visible in the render)
    t = np.zeros((64, 64, 3), np.uint8)
    t[:32, :32] = (220, 40, 40); t[:32, 32:] = (40, 200, 60); t[32:, :32] = (40, 80, 220); t[32:, 32:] = (230, 210, 60)
    for i in range(64): t[i, max(0, i - 2):i + 3] = (255, 255, 255)
    write_png(os.path.join(ASSETS, "quad.png"), t)
    # density grid [nz,ny,nx]: a soft ball with a hole (asymmetric so axis order mistakes show)
    z, y, x = np.mgrid[0:24, 0:24, 0:24].astype(np.float32) / 23.0
    d = np.clip(1.0 - 2.2 * np.sqrt((x - 0.5) ** 2 + (y - 0.5) ** 2 + (z - 0.4) ** 2), 0, 1)
    d[(x > 0.6) & (z > 0.5)] = 0
    np.save(os.path.join(ASSETS, "puff.npy"), d.astype(np.float32))
    # particle table N x 15: ring of spheres (cols 0-8) + emissive capsules
    rng = np.random.default_rng(5); rows = []
    for i in range(40):
        a = i / 40 * 2 * np.pi
        rows.append([0.3 * np.cos(a), 0.3 * np.sin(a), 0.03 + 0.02 * (i % 3), 0.018, *rng.uniform(0.3, 1.0, 3), 0, 0, 0, 0, 0, 0, 0, 1])
    for i in range(14):
        p = rng.uniform(-0.25, 0.25, 3); p[2] = rng.uniform(0.08, 0.35)
        ax = rng.normal(size=3) * 0.05
        rows.append([*p, 0.006, 1.0, 0.55, 0.15, 30.0, 1, *ax, 0.002, 1, 1])
    np.save(os.path.join(ASSETS, "particles.npy"), np.array(rows, np.float32))
    write_glb(os.path.join(ASSETS, "parts.glb"),   # Y-up glTF: (x, y, z)gltf -> (x, -z, y) world
              [("base", "mat_base", (0.7, 0.7, 0.72, 1), (0, 0.04, 0), (0.3, 0.04, 0.2)),
               ("tower", "mat_tower", (0.8, 0.3, 0.2, 1), (-0.15, 0.2, 0), (0.07, 0.12, 0.07)),
               ("lid", "mat_lid", (0.2, 0.4, 0.8, 1), (0.12, 0.13, 0), (0.1, 0.05, 0.1)),
               ("hidden_part", "mat_hidden", (0, 1, 0, 1), (0.12, 0.3, 0), (0.05, 0.05, 0.05))])


# ---------------------------------------------------------------- scenes
def all_scenes():
    S = {}
    S["01_materials_rect"] = scene("diffuse / metal / glass spheres, rect key + gradient env",
        [FLOOR, DIFF, METAL, GLASS], three(), [KEY],
        env={"type": "gradient", "top": [0.25, 0.3, 0.4], "bottom": [0.1, 0.1, 0.1], "strength": 1.0}, rs=render(8, max_depth=8))
    S["02_spot_sun_point"] = scene("spot (cone edge on the floor) + sun (hard shadows) + point + disk + sphere lights",
        [FLOOR, DIFF, METAL, GLASS], three(),
        [{"type": "spot", "pos": [0, -0.6, 1.4], "target": [0, 0, 0], "cone": 35, "blend": 0.2, "power": 260, "color": [1, 0.9, 0.75]},
         {"type": "sun", "dir": [0.6, 0.5, -0.6], "angle": 0.53, "irradiance": 1.2},
         {"type": "point", "pos": [-0.6, -0.3, 0.3], "radius": 0.02, "power": 4, "color": [0.4, 0.6, 1.0]},
         {"type": "disk", "pos": [0.8, -0.6, 0.8], "target": [0.3, 0, 0.1], "radius": 0.15, "power": 20},
         {"type": "sphere", "pos": [0.16, -0.25, 0.04], "radius": 0.03, "power": 1.5, "color": [1, 0.3, 0.2], "camera_visible": True}])
    S["03_env_mis"] = scene("procedural `studio` environment + small bright light on rough / glossy / mirror spheres (MIS of env, light and BSDF sampling)",
        [FLOOR, {"name": "rough", "base": [0.9, 0.9, 0.9], "metallic": 1, "roughness": 0.5},
         {"name": "glossy", "base": [0.9, 0.9, 0.9], "metallic": 1, "roughness": 0.12},
         {"name": "mirror", "base": [0.9, 0.9, 0.9], "metallic": 1, "roughness": 0.0}], three("rough", "glossy", "mirror"),
        [{"type": "sphere", "pos": [0.5, -0.8, 0.9], "radius": 0.03, "power": 25}], env={"type": "studio", "strength": 1.0})
    S["04_textures"] = scene("image texture via the `image` layer (planar on the floor, on a box) + `checker` + `decal`",
        [{"name": "floor", "base": [0.5, 0.5, 0.5], "roughness": 0.6, "procs": [{"type": "checker", "scale": 0.1, "color2": [0.15, 0.15, 0.15]}]},
         {"name": "tex", "base": [0.8, 0.8, 0.8], "roughness": 0.5, "procs": [{"type": "image", "texture": 0, "size": [0.3, 0.3]}]},
         {"name": "decal", "base": [0.85, 0.85, 0.8], "roughness": 0.4, "procs": [{"type": "decal", "pos": [0.32, -0.13, 0.13], "normal": [0, -1, 0], "size": [0.12, 0.12], "texture": 0}]}],
        [dict(PLANE), {"type": "box", "pos": [-0.22, 0, 0.15], "size": [0.3, 0.3, 0.3], "yaw": 25, "material": "tex"},
         {"type": "sphere", "pos": [0.32, 0, 0.13], "radius": 0.13, "material": "decal"}], [KEY],
        textures=[{"file": "assets/quad.png"}])
    S["05_procs_surface"] = scene("surface procedural family: brushed_metal+edge_wear box, parkerized+scratches sphere, painted+dust sphere, knurl_bump",
        [FLOOR,
         {"name": "brushed", "base": [0.8, 0.8, 0.82], "metallic": 1, "roughness": 0.3, "procs": [{"type": "brushed_metal"}, {"type": "edge_wear", "amount": 0.8}]},
         {"name": "park", "base": [0.2, 0.2, 0.2], "metallic": 1, "roughness": 0.6, "procs": [{"type": "parkerized"}, {"type": "scratches", "density": 0.6}, {"type": "knurl_bump", "pitch": 0.01}]},
         {"name": "paint", "base": [0.7, 0.1, 0.1], "roughness": 0.3, "procs": [{"type": "painted", "color": [0.7, 0.1, 0.1], "flakes": 0.5}, {"type": "dust", "amount": 0.6}]}],
        [dict(PLANE), {"type": "box", "pos": [-0.32, 0, 0.11], "size": [0.22, 0.22, 0.22], "yaw": 30, "material": "brushed"},
         {"type": "sphere", "pos": [0, 0, 0.13], "radius": 0.13, "material": "park"},
         {"type": "sphere", "pos": [0.32, 0, 0.13], "radius": 0.13, "material": "paint"}], [KEY],
        env={"type": "gradient", "top": [0.3, 0.3, 0.35], "bottom": [0.05, 0.05, 0.05]})
    S["06_procs_organic"] = scene("organic procedural family: marble (with SSS), wood, leather, concrete floor",
        [{"name": "floor", "base": [0.5, 0.5, 0.5], "roughness": 0.7, "procs": [{"type": "concrete"}]},
         {"name": "marble", "base": [0.85, 0.84, 0.8], "roughness": 0.35, "subsurface": 0.5, "sss_radius": [0.004, 0.003, 0.002], "procs": [{"type": "marble", "vein_scale": 0.15}]},
         {"name": "wood", "base": [0.45, 0.25, 0.12], "roughness": 0.5, "procs": [{"type": "wood", "ring_width": 0.012}]},
         {"name": "leather", "base": [0.25, 0.12, 0.07], "roughness": 0.55, "procs": [{"type": "leather", "grain_size": 0.004}]}],
        [dict(PLANE), {"type": "sphere", "pos": [-0.32, 0, 0.13], "radius": 0.13, "material": "marble"},
         {"type": "box", "pos": [0, 0, 0.11], "size": [0.22, 0.22, 0.22], "yaw": 20, "material": "wood"},
         {"type": "sphere", "pos": [0.32, 0, 0.13], "radius": 0.13, "material": "leather"}], [KEY])
    S["07_procs_optics"] = scene("optics procedural family: lens_coating on glass, seven_segment + lcd_screen emissive panels, iridescent, glitter",
        [FLOOR,
         {"name": "lens", "base": [1, 1, 1], "transmission": 1, "roughness": 0, "ior": 1.6, "procs": [{"type": "lens_coating"}]},
         {"name": "seg", "base": [0.02, 0.02, 0.02], "roughness": 0.3, "procs": [{"type": "seven_segment", "value": 1234, "digits": 4, "color": [1, 0.15, 0.05]}]},
         {"name": "irid", "base": [0.1, 0.1, 0.1], "roughness": 0.2, "procs": [{"type": "iridescent"}]},
         {"name": "glit", "base": [0.1, 0.1, 0.3], "roughness": 0.4, "procs": [{"type": "glitter"}, {"type": "grid", "cell": 0.05}]}],
        [dict(PLANE, material="glit"), {"type": "sphere", "pos": [-0.32, 0, 0.13], "radius": 0.13, "material": "lens"},
         {"type": "box", "pos": [0, 0.05, 0.11], "size": [0.3, 0.04, 0.22], "material": "seg"},
         {"type": "sphere", "pos": [0.32, 0, 0.13], "radius": 0.13, "material": "irid"}], [KEY], rs=render(8, max_depth=8))
    S["08_sss_film_coat"] = scene("subsurface (skin-like, back-lit), thin-film interference on metal, clearcoat over rough paint, sheen, anisotropy on the floor",
        [dict(FLOOR, metallic=1, roughness=0.35, anisotropy=0.8),
         {"name": "sss", "base": [0.85, 0.6, 0.5], "roughness": 0.4, "subsurface": 1.0, "sss_radius": [0.05, 0.02, 0.01]},
         {"name": "film", "base": [0.9, 0.9, 0.9], "metallic": 1, "roughness": 0.15, "thin_film": 420, "thin_film_ior": 1.4},
         {"name": "coat", "base": [0.05, 0.2, 0.6], "roughness": 0.6, "clearcoat": 1.0, "clearcoat_roughness": 0.03, "sheen": 0.5}],
        three("sss", "film", "coat"),
        [KEY, {"type": "rect", "name": "rim", "pos": [-0.5, 1.2, 0.6], "target": [-0.32, 0, 0.13], "size": [0.4, 0.4], "power": 60}],
        env={"type": "gradient", "top": [0.3, 0.3, 0.3], "bottom": [0.05, 0.05, 0.05]})
    S["09_dof_blades"] = scene("thin-lens DOF: f/1.4 85 mm focused on the middle sphere, 6 aperture blades (hexagonal bokeh on the emissive beads behind)",
        [FLOOR, DIFF, METAL, {"name": "bead", "base": [0, 0, 0], "emission": [1, 0.8, 0.5], "emission_strength": 60}],
        [dict(PLANE), {"type": "sphere", "pos": [-0.1, -0.5, 0.06], "radius": 0.06, "material": "diffuse"},
         {"type": "sphere", "pos": [0, 0, 0.06], "radius": 0.06, "material": "metal"}] +
        [{"type": "sphere", "pos": [-0.45 + 0.18 * i, 1.6, 0.1 + 0.06 * (i % 3)], "radius": 0.008, "material": "bead"} for i in range(6)],
        [KEY], camera=cam(pos=(0, -1.6, 0.3), target=(0, 0, 0.08), fov=None, focal_mm=85, fstop=1.4, focus_point=[0, 0, 0.06], blades=6, blade_rotation=15))
    del S["09_dof_blades"]["camera"]["fov"]
    S["10_ortho_clip"] = scene("orthographic camera + clip plane: a glass-walled... no: a solid sphere, a box and a nested sphere cut open; caps must be closed and shaded",
        [FLOOR, DIFF, METAL, {"name": "core", "base": [0.9, 0.8, 0.2], "roughness": 0.5}],
        [dict(PLANE), {"type": "sphere", "pos": [-0.2, 0, 0.16], "radius": 0.16, "material": "diffuse"},
         {"type": "sphere", "pos": [-0.2, 0, 0.16], "radius": 0.07, "material": "core"},
         {"type": "box", "pos": [0.22, 0, 0.12], "size": [0.24, 0.24, 0.24], "yaw": 0, "material": "metal"}],
        [KEY, {"type": "rect", "pos": [0.8, -1.2, 0.8], "target": [0, 0, 0.1], "size": [0.6, 0.6], "power": 40}],
        camera={"type": "ortho", "ortho_height": 0.5, "pos": [0.3, -2, 0.7], "target": [0, 0, 0.14]},
        clip_plane={"point": [0, 0, 0], "normal": [0, -1, 0]})
    S["10_ortho_clip"]["materials"][0]["no_clip"] = True
    S["10_ortho_clip"]["_test"]["doc"] = "orthographic camera + clip plane (y < 0 removed): solid sphere with a nested core sphere and a box cut open; caps closed and shaded; floor has no_clip"
    S["11_shadow_catcher_alpha"] = scene("shadow catcher floor on a transparent background: alpha = 1 on the object, partial in the shadow, 0 elsewhere",
        [{"name": "floor", "base": [0.5, 0.5, 0.5], "roughness": 0.6, "shadow_catcher": True}, DIFF, METAL],
        [dict(PLANE), {"type": "sphere", "pos": [-0.15, 0, 0.13], "radius": 0.13, "material": "diffuse"},
         {"type": "box", "pos": [0.2, 0, 0.1], "size": [0.2, 0.2, 0.2], "yaw": 30, "material": "metal"}], [KEY],
        env={"type": "gradient", "top": [0.3, 0.3, 0.3], "bottom": [0.1, 0.1, 0.1], "background": {"mode": "transparent"}},
        rs=render(8, transparent_bg=True))
    ident = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    lift = list(ident); lift[3] = 0.18; lift[11] = 0.16     # move the lid +x and +z
    S["12_glb_nodes"] = scene("GLB load (Y-up -> Z-up) with a model transform, per-node transform (lid lifted), hide (green cube must be absent), node material override (tower -> metal), material_map, same-name replacement (mat_base)",
        [FLOOR, METAL, {"name": "mat_base", "base": [0.15, 0.5, 0.2], "roughness": 0.5}, {"name": "purple", "base": [0.5, 0.1, 0.6], "roughness": 0.4}],
        [dict(PLANE)], [KEY], camera=cam(pos=(0.6, -1.7, 0.9), target=(0, 0, 0.15)),
        models=[{"file": "assets/parts.glb", "transform": [0.9, 0, 0, 0, 0, 0.9, 0, 0, 0, 0, 0.9, 0.0, 0, 0, 0, 1],
                 "material_map": {"mat_lid": "purple"},
                 "nodes": {"lid": {"transform": lift}, "hidden_part": {"hide": True}, "tower": {"material": "metal"}}}])
    S["13_volume_fog_grid_spot"] = scene("homogeneous fog + .npy density grid lit by a spot light: visible cone shaft, puff shadows the floor",
        [FLOOR, DIFF], [dict(PLANE), {"type": "sphere", "pos": [0.3, 0.1, 0.1], "radius": 0.1, "material": "diffuse"}],
        [{"type": "spot", "pos": [-0.7, 0, 1.0], "target": [0.1, 0, 0], "cone": 28, "blend": 0.3, "power": 500},
         {"type": "rect", "pos": [0.8, -1.2, 0.9], "target": [0, 0, 0.1], "size": [0.5, 0.5], "power": 15}],
        volumes=[{"type": "fog", "name": "haze", "density": 0.6, "albedo": 0.9, "g": 0.4, "bmin": [-1.5, -1.5, 0], "bmax": [1.5, 1.5, 1.4]},
                 {"type": "grid", "name": "puff", "file": "assets/puff.npy", "density": 25, "albedo": [0.9, 0.9, 0.95], "bmin": [-0.25, -0.2, 0.05], "bmax": [0.15, 0.2, 0.45]}])
    S["14_particles"] = scene("particles: .npy table (ring of coloured spheres + emissive tapered capsules -> proxy lights) and inline items (disc, quad, capsule)",
        [FLOOR, {"name": "pm", "base": [0.8, 0.8, 0.8], "roughness": 0.5}, {"name": "spark", "base": [0, 0, 0], "roughness": 0.5}],
        [dict(PLANE)], [dict(KEY, power=25)], camera=cam(pos=(0, -1.5, 0.8), target=(0, 0, 0.1)),
        particles=[{"file": "assets/particles.npy", "materials": ["pm", "spark"], "emit_lights": 4},
                   {"materials": ["pm"], "items": [
                       {"type": "disc", "pos": [0, 0, 0.12], "radius": 0.06, "normal": [0, -1, 1], "color": [0.9, 0.2, 0.2]},
                       {"type": "quad", "pos": [0.12, 0, 0.08], "radius": 0.04, "normal": [0, -1, 0.3], "color": [0.2, 0.9, 0.2]},
                       {"type": "capsule", "pos": [-0.12, 0, 0.03], "b": [-0.12, 0, 0.2], "radius": 0.02, "color": [0.2, 0.3, 0.9]}]}])
    S["14_particles"]["_test"]["info_ok"] = [r"particles: \d+ emissive particles -> \d+ proxy"]
    S["15_post_pipeline"] = scene("integrate -> denoise -> post as three separate commands, 4 spp with adaptive sampling, look = aces + bloom + vignette + grain + sharpen + CA + glare; all AOVs written",
        [FLOOR, DIFF, METAL, GLASS, {"name": "glow", "base": [0, 0, 0], "emission": [1, 0.5, 0.2], "emission_strength": 40}],
        three() + [{"type": "sphere", "pos": [0, 0.5, 0.3], "radius": 0.03, "material": "glow"}], [KEY],
        rs=render(8, min_spp=4, adaptive=0.05, denoise="auto", max_depth=6),
        post={"tonemap": "aces", "exposure": 0.3, "contrast": 1.1, "saturation": 1.1, "temperature": 0.2, "bloom": 0.4, "bloom_threshold": 1.0,
              "glare_streaks": 0.3, "vignette": 0.4, "chromatic_aberration": 0.3, "grain": 0.2, "sharpen": 0.3, "lift": [0.0, 0.0, 0.01], "gain": [1.0, 0.98, 0.96]},
        _test={"cmds": ["integrate", "denoise", "post"]})
    S["16_tonemaps"] = scene("every tone curve from one integrate: runner re-runs `post` with agx / aces / filmic / linear / reinhard / neutral and auto exposure",
        [FLOOR, DIFF, METAL, GLASS], three(), [dict(KEY, power=300)], rs=render(4, max_depth=6),
        _test={"cmds": ["integrate", "post"], "post_variants": ["agx", "agx_punchy", "aces", "filmic", "reinhard", "neutral", "linear"]})
    # ---- front end (high-level specs)
    fe = {"quality": {"preset": "preview", "spp": 4, "scale": 1.0}, "size": [240, 160], "seed": 3, "qa": False, "keep_aovs": True, "view": {"prepass": False}}
    S["fe_hero"] = dict(fe, _test={"doc": "front end: hero shot of the M1911 (auto materials, default stage + lighting)", "frontend": True, "expect_codes": ["materials_unmatched"]}, subject=PISTOL, shot="hero")
    S["fe_exploded"] = dict(fe, _test={"doc": "front end: exploded view (auto explode offsets -> node transforms)", "frontend": True, "expect_codes": ["materials_unmatched"]}, subject=PISTOL, shot="exploded")
    S["fe_section"] = dict(fe, _test={"doc": "front end: section view (clip plane + caps)", "frontend": True, "expect_codes": ["materials_unmatched", "section_no_floor"]}, subject=PISTOL, shot="section")
    return S


def main():
    make_assets()
    for name, s in all_scenes().items():
        with open(os.path.join(OUT, name + ".json"), "w") as f:
            json.dump(s, f, indent=1)
    print("wrote %d scenes to %s" % (len(all_scenes()), OUT))


if __name__ == "__main__":
    main()
