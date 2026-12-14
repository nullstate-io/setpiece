#!/usr/bin/env python3
"""Generates the scenes/bust/*.json scene files (museum photography of the Caesar bust).
Run: python3 scenes/bust/_build.py [model_path]      (model path is the only thing that changes between sculpts)
All lights are explicit and in world coordinates so the lighting family stays identical between views.
Azimuth convention (same as the camera): 0 = in front of the face (-Y), +90 = +X side, 180 = behind."""
import json, math, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = sys.argv[1] if len(sys.argv) > 1 else "models/bust_a/bust_a.glb"
HEAD = [0.0, -0.03, 0.50]          # centre of the head (m); lights aim here
FACE = [0.0, -0.10, 0.505]         # nose bridge / eyes

def at(az, el, dist, c=HEAD):
    a, e = math.radians(az), math.radians(el)
    return [round(c[0] + dist * math.sin(a) * math.cos(e), 4), round(c[1] - dist * math.cos(a) * math.cos(e), 4), round(c[2] + dist * math.sin(e), 4)]

def kelvin(k):
    t = k / 100.0
    r = 255.0 if t <= 66 else 329.698727446 * (t - 60) ** -0.1332047592
    g = 99.4708025861 * math.log(t) - 161.1195681661 if t <= 66 else 288.1221695283 * (t - 60) ** -0.0755148492
    b = 255.0 if t >= 66 else 138.5177312231 * math.log(t - 10) - 305.0447927307
    lin = [(max(0.0, min(255.0, c)) / 255.0) ** 2.2 for c in (r, g, b)]
    y = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    return [round(c / y, 3) for c in lin]

def rect(name, az, el, dist, size, E, k=5600, target=HEAD, **kw):
    """Soft box delivering irradiance E at the target (power = E * pi * d^2 for a lambertian panel)."""
    w, h = (size, size) if isinstance(size, (int, float)) else size
    d = dict(type="rect", name=name, pos=at(az, el, dist, target), target=list(target), size=[w, h], color=kelvin(k),
             power=round(E * math.pi * dist * dist, 3), style="softbox", camera_visible=False)
    d.update(kw); return d

# ------------------------------------------------------------------ materials
# Statuary Carrara: matte-satin (roughness 0.55, soft sheen only where the layer polishes exposed high points), warm white
# with strong low-frequency cloud drift, soft grey veins (read on chest/drapery, faint on the face), dust in the cavities
# (patina 0.9 with a near-white patina_color = dust without yellowing the whole stone), coarse-ish calcite grain. NOTE: the core's sss_radius acts much wider than the number suggests on a near-white stone (multiple
# scattering): 5-6 mm already turns the face to wax, so the radius is kept near 3 mm; veins faint and wide apart so none
# reads as a scar on the face; warm cloud drift; light patina = dust in the recesses, dulled polish.
MARBLE = {"preset": "marble_carrara", "override": {
    "base": [0.83, 0.80, 0.74], "roughness": 0.55, "subsurface": 0.6, "sss_radius": [0.0034, 0.0026, 0.0019],
    "procs": [{"type": "marble", "vein_color": [0.36, 0.37, 0.40], "vein_amount": 0.5, "vein_scale": 0.12, "vein_width": 1.7,
               "vein_fine": 0.6, "cloud_color": [0.60, 0.55, 0.46], "cloud_amount": 1.0, "cloud_scale": 0.12,
               "sparkle": 1.0, "grain_size": 0.0012, "polish": 0.45, "patina": 0.9, "patina_color": [0.94, 0.89, 0.80],
               "pits": 0.2, "seed": 4}]}}
# socle + name tablet: greyer bardiglio-like Carrara ordinario, honed
SOCLE = {"preset": "marble_carrara_base", "override": {
    "base": [0.56, 0.56, 0.565], "roughness": 0.5, "subsurface": 0.35, "sss_radius": [0.002, 0.0016, 0.0013],
    "procs": [{"type": "marble", "vein_amount": 0.5, "vein_scale": 0.07, "vein_width": 1.2, "vein_fine": 0.6,
               "cloud_amount": 0.7, "cloud_color": [0.36, 0.39, 0.44], "polish": 0.5, "patina": 0.45, "sparkle": 0.6, "seed": 3}]}}
MATERIALS = {"^marble_carrara$": MARBLE, "marble_carrara_base": SOCLE}

# ------------------------------------------------------------------ lighting family (world space)
# key: 75 cm softbox upper front-left of the FACE (45-55 deg off the nose, 40 deg up: loop / Rembrandt);
# fill: big weak panel front-right; rim: strip behind-right that edges the shadow side of the head.
def studio(cam_az=-20, key_az=-52, key_el=40, key_E=2.2, fill_E=0.12, fill_az=35, rim_az=122, rim_el=32, rim_E=2.0, kick_E=0.0,
           bg=(0.05, 0.046, 0.042), amb=0.006, key_size=0.75, key_k=5400, bg_E=1.0):
    L = [rect("key", key_az, key_el, 1.5, key_size, key_E, key_k, spread=0.6),
         rect("fill", fill_az, 4, 2.2, (1.8, 1.4), fill_E, 6200),
         rect("rim", rim_az, rim_el, 1.6, (0.3, 0.9), rim_E, 6000, spread=0.5, style="strip")]
    if kick_E:
        L.append(rect("kicker", -140, 25, 1.6, (0.3, 0.9), kick_E, 6000, spread=0.5, style="strip"))
    if bg_E:   # background light: a wide soft spot behind the bust aimed at the paper wall (2 m behind): halo behind the head
        a = math.radians(cam_az); f = [-math.sin(a), math.cos(a)]          # horizontal view direction (camera -> subject)
        pos = [round(0.45 * f[0], 3), round(0.45 * f[1], 3), 1.75]; tgt = [round(2.05 * f[0], 3), round(2.05 * f[1], 3), 0.50]
        d = math.dist(pos, tgt)
        L.append({"type": "spot", "name": "background", "pos": pos, "target": tgt, "cone": 80, "blend": 0.9, "radius": 0.08,
                  "color": kelvin(5600), "power": round(bg_E * 4 * math.pi * d * d, 2)})
    env = {"type": "color", "color": [1.0, 0.95, 0.88], "strength": amb, "background": {"mode": "color", "color": list(bg)}}
    return {"lights": L, "env": env}

# finals: OIDN path, 2 shared cores, one final at a time: about 7 s per spp at 1440x1800 on a quiet machine.
def Q(spp=32, limit=150):
    return {"preset": "final", "spp": spp, "max_depth": 6, "time_limit": limit}

def base(name, **kw):
    s = {"name": name, "subject": MODEL, "shot": "portrait", "materials": MATERIALS, "quality": Q(), "seed": 7,
         "qa": {"rounds": 0}, "output": "out/showcase/bust/%s.png" % name}
    s.update(kw); return s

# dark paper sweeps (a white shadow-catcher floor bounces far too much fill into a low-key marble portrait)
WARM_BG = {"name": "seamless_charcoal", "color": [0.085, 0.076, 0.066]}
GREY_BG = {"name": "seamless_grey", "color": [0.10, 0.10, 0.10]}
LOOK = {"name": "museum", "temperature": 0.10, "contrast": 1.08, "vignette": 0.25, "bloom": 0.03}
DOC_LOOK = {"name": "neutral", "contrast": 1.06, "temperature": 0.03}

SCENES = {}
SCENES["hero"] = base("hero",
    view={"azimuth": -20, "elevation": 1, "focal_mm": 100, "fill": 0.86, "dof": "natural", "focus_on": FACE},
    stage=WARM_BG, lighting=studio(key_az=-58, fill_E=0.07), look=LOOK, size=[1440, 1800], quality=Q(48, 240))
SCENES["front"] = base("front",
    view={"azimuth": 0, "elevation": 0, "focal_mm": 100, "fill": 0.86, "dof": "deep"},
    stage=GREY_BG, lighting=studio(cam_az=0, key_az=-45, fill_E=0.2, rim_az=140, bg_E=1.5), look=DOC_LOOK, size=[1440, 1800])
SCENES["profile"] = base("profile",
    view={"azimuth": -90, "elevation": 0, "focal_mm": 100, "fill": 0.86, "dof": "deep"},
    stage=GREY_BG, lighting=studio(cam_az=-90, key_az=-45, fill_E=0.2, fill_az=-120, rim_az=140, bg_E=1.5), look=DOC_LOOK, size=[1440, 1800])
SCENES["face_closeup"] = base("face_closeup",
    view={"azimuth": 24, "elevation": -2, "focal_mm": 105, "look_at": FACE, "fill": 0.92, "offset": [-0.05, 0.02], "fstop": 2.8, "focus_on": FACE},
    stage=WARM_BG, lighting=studio(cam_az=24, bg_E=0.5, key_az=-64, key_el=28, key_E=2.8, key_size=0.6, fill_E=0.09, fill_az=60, rim_az=150, rim_el=30, rim_E=2.5),
    look=dict(LOOK, vignette=0.2), size=[1440, 1800], quality=Q(36, 200))
# backlit: two hard-ish sources behind the head (one behind each ear), almost no front light, exposed for the light that
# comes THROUGH the stone: ear rims, nose wing, the edge of the terminator. Same marble as every other shot.
SCENES["backlit_translucency"] = base("backlit_translucency",
    view={"azimuth": -30, "elevation": 0, "focal_mm": 100, "look_at": [0.0, -0.05, 0.50], "fill": 0.78, "dof": "natural", "focus_on": FACE},
    stage={"name": "seamless_black", "color": [0.012, 0.011, 0.01]},
    lighting={"lights": [rect("back_near", -166, 8, 1.2, (0.35, 0.5), 45.0, 5000, spread=0.4),
                         rect("back_far", 148, 22, 1.3, (0.4, 0.6), 22.0, 5600, spread=0.4),
                         rect("fill", -30, 5, 2.2, (1.6, 1.2), 0.03, 6500)],
              "env": {"type": "color", "color": [1, 1, 1], "strength": 0.002, "background": {"mode": "color", "color": [0.006, 0.006, 0.006]}}},
    look={"name": "neutral", "exposure": 0.8, "contrast": 1.05, "bloom": 0.05, "vignette": 0.15}, size=[1440, 1800], quality=Q(32, 110))
# gallery: the `museum_gallery` set (niche, moulded plinth, window in the left wall at about x=-3.5, y=-1.5, z=+1.45 from
# the bust). Practicals dimmed; a low sun through that window is the key and draws the shaft in the haze; dust in the beam.
WIN = [-3.55, -1.52, 2.05]; TGT = [0.0, -0.04, 0.44]
_d = [TGT[i] - WIN[i] for i in range(3)]; _l = math.sqrt(sum(x * x for x in _d)); _d = [x / _l for x in _d]
SUN_POS = [round(WIN[i] - 4.5 * _d[i], 3) for i in range(3)]
SCENES["gallery"] = base("gallery",
    set={"name": "museum_gallery", "intensity": 0.14, "rope": False},
    view={"azimuth": 16, "elevation": 3, "focal_mm": 55, "fill": 0.38, "offset": [0.12, -0.08], "fstop": 2.8, "focus_on": FACE},
    lighting={"lights": [{"type": "spot", "name": "window_sun", "pos": SUN_POS, "target": TGT, "cone": 7.5, "blend": 0.06, "radius": 0.04,
                          "color": kelvin(4700), "power": 11000}]},
    effects=[{"type": "god_rays", "density": 1.0, "g": 0.35, "extent": 11, "ground_z": -1.2},
             {"type": "dust_motes", "amount": 0.4, "box": 2.2, "soft": 0, "fibers": 0.03, "beam": {"pos": SUN_POS, "target": TGT, "cone": 7.5}}],
    look={"name": "museum", "temperature": 0.06, "contrast": 1.08, "vignette": 0.3, "bloom": 0.06}, size=[1440, 1800], quality=Q(12, 250))

# runner-up for the record: identical scenes with only the model path swapped
SCENES["hero_bust_b"] = dict(SCENES["hero"], name="hero_bust_b", subject="models/bust_b/bust_b.glb", output="out/showcase/bust/hero_bust_b.png",
                             quality=Q(40, 360))
for _n in ("face_closeup", "front", "profile"):
    SCENES[_n + "_bust_b"] = dict(SCENES[_n], name=_n + "_bust_b", subject="models/bust_b/bust_b.glb",
                                  output="out/showcase/bust/%s_bust_b.png" % _n, quality=Q(32, 110))

if __name__ == "__main__":
    for n, s in SCENES.items():
        p = os.path.join(HERE, n + ".json")
        json.dump(s, open(p, "w"), indent=1)
        print("wrote", p)
