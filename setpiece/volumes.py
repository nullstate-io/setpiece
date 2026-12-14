"""Volumetric effect presets for Setpiece: fog, haze + god rays, ground mist, smoke, steam, dust, fire, clouds.

Pure functions that return core-JSON dicts (see docs/VOLUMES.md) sized relative to the subject's bounding sphere:

    from setpiece import volumes
    fx = volumes.build_effect("god_rays", center=[0, 0, 0.05], radius=0.12, out_dir="out")
    scene["volumes"] += fx["volumes"]; scene["lights"] += fx.get("lights", [])     # fx["notes"] says how to light it

    volumes.list_effects()            -> {name: one-line doc}
    volumes.effect_options(name)      -> {option: doc}
    volumes.plume_grid(...) / wisp_grid(...) / save_grid(path, array)   simulation-free density grids (numpy)

Conventions: world metres, Z up. `center`/`radius` = the subject's bounding sphere. The ground is assumed at
center.z - radius unless `ground_z` is given. Every preset accepts `density` (multiplier on the preset's own
density, 1.0 = as designed), `albedo` ([r,g,b] override) and `seed`.
"""
import json
import math
import os

__all__ = ["list_effects", "effect_options", "build_effect", "save_grid", "plume_grid", "wisp_grid", "puff_grid", "EFFECTS"]

_COMMON = {
    "density": "multiplier on the preset's density (default 1.0; 0.5 = thinner, 2 = thicker)",
    "albedo": "[r,g,b] scattering colour override (white fog ~0.95, grey smoke ~0.5, black smoke ~0.15)",
    "ground_z": "world height of the ground (default: center.z - radius)",
}

EFFECTS = {
    "haze": {"doc": "Thin uniform haze in a box around the subject: makes light beams faintly visible, softens distance. Noise-free (closed form).",
             "options": {"extent": "half-size of the haze box in subject radii (default 8)", "g": "forward scattering 0..0.9 (default 0.4)"}},
    "fog": {"doc": "Thick uniform fog around the subject; lights get soft glowing halos. Optional patchiness.",
            "options": {"extent": "half-size of the fog box in subject radii (default 8)", "patchy": "0..1 fbm patchiness (default 0 = uniform, noise-free)",
                        "g": "forward scattering (default 0.6)"}},
    "ground_mist": {"doc": "Low mist hugging the ground around the subject, with holes and a soft uneven top.",
                    "options": {"thickness": "mist height in subject radii (default 0.3)", "extent": "half-width in subject radii (default 5)",
                                "style": "'layer' (patchy, default) or 'smooth' (analytic exponential height fog, noise-free)", "time": "animation phase"}},
    "god_rays": {"doc": "Haze tuned for visible light shafts. Pair with a spot light or sun shining through/around an occluder (blinds, the subject itself), ideally aimed partly toward the camera.",
                 "options": {"extent": "half-size of the haze box in subject radii (default 8)", "g": "forward scattering (default 0.55; higher = brighter shafts when looking toward the light)"}},
    "smoke_plume": {"doc": "Rising column of grey smoke that widens and breaks up with height (chimney, smouldering, exhaust).",
                    "options": {"source": "[x,y,z] where the smoke starts (default: top of the subject)", "height": "plume height in subject radii (default 4)",
                                "width": "plume width at the top in subject radii (default 1.8)", "wind": "[x,y] sideways lean at the top as a fraction of the height (default [0.15,0])",
                                "turbulence": "0..1 (default 0.7)", "time": "animation phase (smoke scrolls upward)",
                                "method": "'grid' (default: numpy curl-noise puff generator writes a .npy into out_dir; best look) or 'procedural' (core bakes it, no files)"}},
    "smoke_wisps": {"doc": "Thin curling ribbons of smoke drifting upward (incense, cigarette, a just-extinguished candle).",
                    "options": {"source": "[x,y,z] base of the wisps (default: top of the subject)", "height": "in subject radii (default 2.5)", "width": "in subject radii (default 1.4)",
                                "wind": "[x,y] lean (default [0.1,0.05])", "time": "animation phase", "method": "'grid' (default, numpy streak-line generator) or 'procedural'"}},
    "steam": {"doc": "Soft white steam rising and dissolving quickly (hot drink, kettle, vents). Bright and diffuse (multiple scattering).",
              "options": {"source": "[x,y,z] (default: top of the subject)", "height": "in subject radii (default 2.2)", "width": "in subject radii (default 1.5)",
                          "wind": "[x,y] lean (default [0.08,0])", "time": "animation phase"}},
    "dust_cloud": {"doc": "Billowing tan dust cloud low to the ground (impact, wheels, footsteps).",
                   "options": {"source": "[x,y,z] centre of the cloud base (default: on the ground beside the subject)", "size": "cloud width in subject radii (default 2.5)"}},
    "gun_smoke": {"doc": "Small thin drifting wisp near a point, e.g. just in front of a muzzle after a shot. Give `source` = the muzzle position.",
                  "options": {"source": "[x,y,z] the point the smoke hangs around (default: center)", "size": "wisp size in subject radii (default 0.7)",
                              "wind": "[x,y] drift lean (default [0.25,0.1])", "time": "animation phase", "method": "'procedural' (default) or 'grid'"}},
    "cloud": {"doc": "Cumulus-like cloud: bright billowy top, flatter base, soft multiple scattering. Centred on `center` (use `offset` to lift it).",
              "options": {"size": "cloud width in subject radii (default 3)", "offset": "[x,y,z] shift of the cloud centre in subject radii (default [0,0,0])"}},
    "fire": {"doc": "Flame (blackbody emission) + warm companion light that illuminates the surroundings + faint glow haze around it.",
             "options": {"source": "[x,y,z] base of the flame (default: on the ground beside the subject)", "height": "flame height in subject radii (default 1.0)",
                         "intensity": "brightness multiplier of flame and light (default 1)", "temperature": "peak kelvin (default 1900; 1500 deep orange, 2400 yellow-white)",
                         "light": "true/false add the companion sphere light (default true)", "glow": "true/false add the glow haze (default true)",
                         "wind": "[x,y] lean", "time": "animation phase (flicker)"}},
    "embers_glow": {"doc": "Low orange glow of embers / hot coals: a soft emissive bed with a dim warm light, no visible flame.",
                    "options": {"source": "[x,y,z] centre of the ember bed (default: ground beside the subject)", "size": "bed width in subject radii (default 1.2)",
                                "intensity": "brightness multiplier (default 1)"}},
    "dry_ice": {"doc": "Dense white fog pouring over the floor (stage dry ice): thin, heavy, strongly lit, opaque in places.",
                "options": {"thickness": "layer height in subject radii (default 0.3)", "extent": "half-width in subject radii (default 4)", "time": "animation phase"}},
    "underwater": {"doc": "Blue-green water volume: red light is absorbed first, distance fades to teal, sun/spot beams show as shafts.",
                   "options": {"extent": "half-size of the water box in subject radii (default 10)", "visibility": "distance in subject radii at which things fade out (default 12)"}},
    "atmosphere_depth": {"doc": "Aerial perspective for large scenes: distant things get paler and bluer; thins out with height.",
                         "options": {"visibility": "distance in subject radii with ~63% fade (default 40)", "scale_height": "height in subject radii over which the air thins by e (default 15)"}},
}
for _e in EFFECTS.values():
    _e["options"] = dict(_COMMON, **_e["options"])


def list_effects():
    """{effect name: one-line description}"""
    return {k: v["doc"] for k, v in EFFECTS.items()}


def effect_options(name):
    """{option name: doc} for one effect"""
    return dict(EFFECTS[name]["options"])


# ----------------------------------------------------------------------------------------------- grid generators
def save_grid(path, array):
    """Write a density (or temperature) grid as float32 .npy with shape [nz, ny, nx] for {"type": "grid", "file": path}."""
    import numpy as np
    a = np.ascontiguousarray(np.nan_to_num(np.asarray(array, dtype=np.float32)))
    if a.ndim != 3:
        raise ValueError("grid must be 3-D, indexed [z][y][x]")
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    np.save(path, np.maximum(a, 0))
    return path


def _curl(p, rng_phase, freq, octaves=3):
    """Divergence-free pseudo-turbulence: curl of a sum-of-sines vector potential. p: (N,3) -> (N,3), magnitude ~1."""
    import numpy as np
    v = np.zeros_like(p)
    amp, f = 1.0, freq
    for o in range(octaves):
        ph = rng_phase[o]
        x, y, z = (p[:, 0] * f + ph[0]), (p[:, 1] * f + ph[1]), (p[:, 2] * f + ph[2])
        # potential A = (sin y' cos z', sin z' cos x', sin x' cos y') with rotated phases; curl computed analytically
        v[:, 0] += amp * (np.cos(y + ph[3]) * np.cos(x) - (-np.sin(z + ph[4]) * np.sin(x + ph[5])))
        v[:, 1] += amp * (np.cos(z + ph[4]) * np.cos(y) - (-np.sin(x + ph[5]) * np.sin(y + ph[3])))
        v[:, 2] += amp * (np.cos(x + ph[5]) * np.cos(z) - (-np.sin(y + ph[3]) * np.sin(z + ph[4])))
        amp *= 0.55
        f *= 2.1
    return v * 0.5


def _splat(res, pos, rad, w):
    """Splat Gaussian puffs (pos in 0..1 box coords (x,y,z), rad in box units of x) into a [nz,ny,nx] grid."""
    import numpy as np
    nx, ny, nz = res
    g = np.zeros((nz, ny, nx), np.float32)
    scale = np.array([nx, ny, nz], np.float32)
    for (px, py, pz), r, a in zip(pos, rad, w):
        c = np.array([px, py, pz]) * scale - 0.5
        rv = max(r * nx, 0.6)
        k = int(math.ceil(rv * 2.5))
        x0, x1 = max(int(c[0]) - k, 1), min(int(c[0]) + k + 2, nx - 1)
        y0, y1 = max(int(c[1]) - k, 1), min(int(c[1]) + k + 2, ny - 1)
        z0, z1 = max(int(c[2]) - k, 1), min(int(c[2]) + k + 2, nz - 1)
        if x0 >= x1 or y0 >= y1 or z0 >= z1:
            continue
        X = np.arange(x0, x1) - c[0]
        Y = np.arange(y0, y1) - c[1]
        Z = np.arange(z0, z1) - c[2]
        d2 = Z[:, None, None] ** 2 + Y[None, :, None] ** 2 + X[None, None, :] ** 2
        g[z0:z1, y0:y1, x0:x1] += (a * np.exp(-d2 / (2 * (rv * 0.6) ** 2))).astype(np.float32)
    return g


def plume_grid(res=(64, 64, 112), seed=1, puffs=700, turbulence=0.7, wind=(0.15, 0.0), spread=0.36, time=0.0):
    """Simulation-free rising smoke plume: puffs released along a leaning centre line, pushed around by a
    divergence-free (curl) turbulence field for a time proportional to their height, then splatted as Gaussians.
    Returns float32 [nz, ny, nx] with peak ~1 (a one-voxel empty border is kept). res = (nx, ny, nz), each <= 128."""
    import numpy as np
    res = tuple(int(min(max(r, 8), 128)) for r in res)
    rs = np.random.RandomState(int(seed) & 0x7FFFFFFF)
    ph = rs.uniform(0, 6.283, (4, 6))
    s = rs.uniform(0, 1, puffs) ** 0.85                       # normalised height of each puff
    ang = rs.uniform(0, 6.283, puffs)
    rr = np.sqrt(rs.uniform(0, 1, puffs)) * (0.035 + spread * 0.55 * s ** 0.8)
    h = res[2] / res[0]                                       # box height in widths
    p = np.stack([0.5 + rr * np.cos(ang) + wind[0] * h * s ** 1.4, 0.5 + rr * np.sin(ang) + wind[1] * h * s ** 1.4, 0.03 + 0.9 * s], 1)
    q = p * np.array([1, 1, h]) - np.array([0, 0, time * 0.5])  # metric coords for the turbulence lookup
    for it in range(6):                                       # advect: displacement grows with height
        v = _curl(q, ph, 5.0)
        step = (turbulence * 0.035 * (0.25 + s))[:, None]
        q = q + v * step
        p[:, :2] += (v * step)[:, :2]
        p[:, 2] += (v * step)[:, 2] / h
    rad = 0.035 + 0.075 * s + rs.uniform(0, 0.02, puffs)
    w = (1.0 / (1 + 6 * s * s)) * (1 - np.clip((s - 0.8) / 0.2, 0, 1)) * rs.uniform(0.6, 1.0, puffs)
    g = _splat(res, np.clip(p, 0.02, 0.98), rad, w)
    return (g / max(float(np.percentile(g, 99.7)), 1e-6)).clip(0, 1.5).astype(np.float32)


def wisp_grid(res=(64, 64, 96), seed=1, strands=5, turbulence=0.8, wind=(0.1, 0.05), time=0.0):
    """Simulation-free thin smoke ribbons: a few streak lines released from nearby points, bent by the curl field
    into curling sheets, splatted as many small puffs. Returns float32 [nz, ny, nx], peak ~1. res = (nx, ny, nz)."""
    import numpy as np
    res = tuple(int(min(max(r, 8), 128)) for r in res)
    rs = np.random.RandomState(int(seed) & 0x7FFFFFFF)
    ph = rs.uniform(0, 6.283, (4, 6))
    h = res[2] / res[0]
    n = 260
    pts, rads, ws = [], [], []
    for k in range(int(strands)):
        s = np.linspace(0, 1, n)
        base = np.array([0.5 + rs.uniform(-0.07, 0.07), 0.5 + rs.uniform(-0.07, 0.07)])
        width = rs.uniform(0.01, 0.05)                        # ribbons: each strand is a short line of puffs across
        for off in np.linspace(-1, 1, 5):
            a = rs.uniform(0, 6.283)
            p = np.stack([base[0] + off * width * math.cos(a) + wind[0] * h * s ** 1.4, base[1] + off * width * math.sin(a) + wind[1] * h * s ** 1.4, 0.03 + 0.9 * s], 1)
            q = p * np.array([1, 1, h]) - np.array([0, 0, time * 0.4])
            for it in range(8):
                v = _curl(q, ph, 3.2, 2)
                step = (turbulence * 0.03 * (0.1 + s ** 1.3))[:, None]
                q = q + v * step
                p[:, :2] += (v * step)[:, :2]
                p[:, 2] += (v * step)[:, 2] / h
            pts.append(p)
            rads.append(np.full(n, 0.012) + 0.02 * s)
            ws.append((1 - np.clip((s - 0.75) / 0.25, 0, 1)) * (0.4 + 0.6 * np.exp(-3 * s)) * rs.uniform(0.6, 1.0))
    g = _splat(res, np.clip(np.concatenate(pts), 0.02, 0.98), np.concatenate(rads), np.concatenate(ws))
    return (g / max(float(np.percentile(g, 99.9)), 1e-6)).clip(0, 1.5).astype(np.float32)


def puff_grid(res=(48, 48, 48), seed=1, puffs=60, turbulence=0.6):
    """A lumpy ball of overlapping puffs (dust burst, explosion smoke). Returns float32 [nz, ny, nx], peak ~1."""
    import numpy as np
    res = tuple(int(min(max(r, 8), 128)) for r in res)
    rs = np.random.RandomState(int(seed) & 0x7FFFFFFF)
    d = rs.normal(size=(puffs, 3)); d /= np.linalg.norm(d, axis=1)[:, None]
    r = rs.uniform(0, 1, puffs) ** 0.5 * 0.26
    p = 0.5 + d * r[:, None] + _curl(d * 2, rs.uniform(0, 6.283, (4, 6)), 2.0, 2) * 0.03 * turbulence
    g = _splat(res, np.clip(p, 0.05, 0.95), rs.uniform(0.07, 0.13, puffs), rs.uniform(0.5, 1.0, puffs))
    return (g / max(float(g.max()), 1e-6)).astype(np.float32)


# ----------------------------------------------------------------------------------------------- presets
def _v(x, n=3):
    return [float(x[i]) for i in range(n)]


def _box(c, hx, hy, z0, z1):
    return [c[0] - hx, c[1] - hy, z0], [c[0] + hx, c[1] + hy, z1]


def build_effect(name, center, radius, out_dir=".", seed=1, **opts):
    """Build one named effect around a subject with bounding sphere (center, radius).

    Returns {"volumes": [core volume dicts], "lights": [core light dicts, only for fire/embers_glow],
             "notes": "how to light / use it"}. Grid files (method='grid') are written into out_dir with absolute paths.
    Unknown effect names raise ValueError listing the valid names; unknown options are reported in "notes"."""
    if name not in EFFECTS:
        raise ValueError("unknown volume effect %r; valid: %s" % (name, ", ".join(sorted(EFFECTS))))
    c = _v(center)
    R = max(float(radius), 1e-6)
    o = dict(opts)
    half = o.pop("_half", None)   # half extents of the subject's bounding box (passed by setpiece.scene)
    unknown = [k for k in o if k not in EFFECTS[name]["options"]]
    dm = max(float(o.get("density", 1.0)), 0.0)
    gz = float(o.get("ground_z", c[2] - R))
    # Anchors. The bounding SPHERE is a poor guide for long or flat subjects (a rifle's sphere reaches far above it):
    # with the box, "top of the subject" is its real top and "beside" is just clear of its real side, so the effect
    # is inside a normal hero frame instead of above or outside it.
    if half is not None and len(half) == 3:
        top = [c[0], c[1], c[2] + float(half[2])]
        beside = [c[0] + float(half[0]) + 0.3 * R, c[1], gz]
    else:
        top = [c[0], c[1], c[2] + R * 0.9]
        beside = [c[0] + 1.6 * R, c[1], gz]
    seed = int(seed)
    t = float(o.get("time", 0.0))
    vols, lights, notes = [], [], ""

    def alb(default):
        a = o.get("albedo", default)
        return [float(a)] * 3 if isinstance(a, (int, float)) else _v(a)

    def grid_file(tag, arr):
        return save_grid(os.path.abspath(os.path.join(out_dir, "setpiece_%s_%s_%d.npy" % (name, tag, seed))), arr)

    if name in ("haze", "god_rays", "fog"):
        ext = float(o.get("extent", 8)) * R
        tau = {"haze": 0.35, "god_rays": 0.8, "fog": 1.5}[name]
        g = float(o.get("g", {"haze": 0.4, "god_rays": 0.55, "fog": 0.6}[name]))
        bmin, bmax = _box(c, ext, ext, gz, gz + 2 * ext)
        v = {"type": "fog", "name": name, "density": dm * tau / (2 * ext), "albedo": alb([0.95, 0.96, 0.98]), "g": g, "bmin": bmin, "bmax": bmax}
        if name == "fog" and float(o.get("patchy", 0)) > 0:
            v.update(noise_amount=float(o["patchy"]), noise_scale=1.5 * R, seed=seed)
        vols.append(v)
        notes = {"haze": "Uniform haze box. Any spot/sun beam crossing it becomes faintly visible; raise density for more.",
                 "god_rays": "Needs a strong directional source: a spot light (cone 20-45 deg) or sun partly blocked by an occluder, placed beside/behind the subject and "
                             "aimed partly toward the camera. Keep the environment dim so the shafts read. Spot power must be several times a normal key light.",
                 "fog": "Thick fog: lights get halos, contrast drops with distance. Keep the camera inside the box."}[name]
    elif name == "ground_mist":
        ext = float(o.get("extent", 5)) * R
        th = float(o.get("thickness", 0.3)) * R
        if o.get("style", "layer") == "smooth":
            bmin, bmax = _box(c, ext, ext, gz, gz + 6 * th)
            vols.append({"type": "fog", "name": name, "density": dm * 1.2 / th, "albedo": alb([0.95, 0.96, 0.98]), "g": 0.6,
                         "height_falloff": 2.0 / th, "height_ref": gz, "bmin": bmin, "bmax": bmax, "multiscatter": 0.5})
        else:
            vols.append({"type": "procedural", "shape": "layer", "name": name, "center": [c[0], c[1], gz], "size": [2 * ext, 2 * ext, 2.0 * th],
                         "density": dm * 1.3 / th, "albedo": alb([0.95, 0.96, 0.98]), "g": 0.5, "multiscatter": 0.4, "seed": seed, "time": t,
                         "resolution": 128, "turbulence": 0.9, "noise_scale": 0.14, "max_steps": 48})
        notes = "Lit best by a low raking light or backlight; a dark background makes the mist read."
    elif name in ("smoke_plume", "steam", "smoke_wisps", "gun_smoke"):
        d = {"smoke_plume": (4.0, 1.8, [0.15, 0.0], [0.5, 0.5, 0.52], 0.3, 0.5, 0.7),
             "steam": (2.2, 1.5, [0.08, 0.0], [0.97, 0.97, 0.98], 0.6, 0.9, 0.9),
             "smoke_wisps": (2.5, 1.4, [0.1, 0.05], [0.78, 0.82, 0.9], 0.5, 0.3, 0.8),
             "gun_smoke": (0.9, 0.7, [0.25, 0.1], [0.8, 0.82, 0.86], 0.5, 0.3, 0.8)}[name]
        src = _v(o.get("source", c if name == "gun_smoke" else top))
        if name == "gun_smoke":
            W = float(o.get("size", d[1])) * R
            H = W * 1.3
            src = [src[0], src[1], src[2] - 0.25 * H]
        else:
            H = float(o.get("height", d[0])) * R
            W = float(o.get("width", d[1])) * R
        wind = [float(x) for x in o.get("wind", d[2])][:2]
        turb = float(o.get("turbulence", d[6]))
        wispy = name in ("smoke_wisps", "gun_smoke")
        dens = dm * {"smoke_plume": 14.0, "steam": 5.0, "smoke_wisps": 14.0, "gun_smoke": 9.0}[name] / W
        base = {"name": name, "albedo": alb(d[3]), "g": d[4], "multiscatter": d[5], "density": dens}
        bmin, bmax = _box(src, W / 2, W / 2, src[2], src[2] + H)
        if o.get("method", "grid" if name in ("smoke_plume", "smoke_wisps") else "procedural") == "grid":
            res = (56, 56, int(min(128, max(16, 56 * H / W))))
            arr = wisp_grid(res, seed, wind=wind, turbulence=turb, time=t) if wispy else plume_grid(res, seed, wind=wind, turbulence=turb, time=t)
            base.update(type="grid", file=grid_file("density", arr), bmin=bmin, bmax=bmax, detail_noise={"amount": 0.2 if wispy else 0.5, "scale": W / 10, "seed": seed})
        else:
            base.update(type="procedural", shape="wisp" if wispy else "plume", center=src, size=[W, W, H], seed=seed, time=t, wind=wind,
                        turbulence=turb, resolution=96 if wispy else 80, noise_scale=0.45 if wispy else (0.4 if name == "steam" else 0.35))
            if not wispy:
                base["detail_noise"] = {"amount": 0.45 if name == "smoke_plume" else 0.3, "scale": W / 9, "seed": seed}
        vols.append(base)
        notes = {"smoke_plume": "Light from the side or behind (rim light) against a darker background; front light flattens smoke.",
                 "steam": "Backlight it: steam is nearly invisible when lit from the camera side against a bright background.",
                 "smoke_wisps": "Thin: needs a dark background and a side/back light to show.",
                 "gun_smoke": "Thin: needs a dark background and a side/back light. Put `source` at the muzzle; wind sets the drift direction."}[name]
    elif name == "dust_cloud":
        W = float(o.get("size", 2.5)) * R
        src = _v(o.get("source", beside))
        vols.append({"type": "procedural", "shape": "sphere_puff", "name": name, "center": [src[0], src[1], src[2] + 0.3 * W], "size": [W, W, 0.62 * W],
                     "density": dm * 7.0 / W, "albedo": alb([0.72, 0.62, 0.48]), "g": 0.4, "multiscatter": 0.5, "seed": seed, "turbulence": 0.8,
                     "resolution": 72, "detail_noise": {"amount": 0.45, "scale": W / 10, "seed": seed}})
        notes = "Backlight or low side light gives glowing dust; pair with haze for atmosphere."
    elif name == "cloud":
        W = float(o.get("size", 3.0)) * R
        off = [float(x) * R for x in o.get("offset", [0, 0, 0])]
        vols.append({"type": "procedural", "shape": "cloud", "name": name, "center": [c[0] + off[0], c[1] + off[1], c[2] + off[2]], "size": [W, W, 0.75 * W],
                     "density": dm * 30.0 / W, "albedo": alb([1.0, 1.0, 1.0]), "g": 0.8, "multiscatter": 1.0, "seed": seed, "turbulence": 1.0,
                     "resolution": 96, "detail_noise": {"amount": 0.5, "scale": W / 14, "seed": seed}})
        notes = "Light with a sun + sky environment; the lit side goes bright white, the base grey."
    elif name == "fire":
        H = float(o.get("height", 1.0)) * R
        W = 0.55 * H
        src = _v(o.get("source", beside))
        k = float(o.get("intensity", 1.0))
        T = float(o.get("temperature", 1900))
        tf = (T / 1500.0) ** 4
        wind = [float(x) for x in o.get("wind", [0, 0])][:2]
        use_light = bool(o.get("light", True))
        vols.append({"type": "procedural", "shape": "flame", "name": "fire_flame", "center": src, "size": [W, W, H], "seed": seed, "time": t, "wind": wind,
                     "density": dm * 1.0 / W, "albedo": [0.2, 0.2, 0.2], "temperature": T, "emission_strength": k * 22.0 / (W * tf), "turbulence": 0.7,
                     "resolution": 72, "emission_visibility": "camera" if use_light else "all"})
        if use_light:
            lights.append({"type": "sphere", "name": "fire_light", "pos": [src[0] + wind[0] * H * 0.2, src[1] + wind[1] * H * 0.2, src[2] + 0.38 * H], "radius": 0.16 * W,
                           "color": [1.0, 0.48, 0.14], "power": k * 4 * math.pi * 10.0 * (0.35 * W * H), "camera_visible": False, "reflect_visible": False})
        if o.get("glow", True):
            G = 3.2 * H
            vols.append({"type": "procedural", "shape": "sphere_puff", "name": "fire_glow", "center": [src[0], src[1], src[2] + 0.45 * H], "size": [G, G, G], "seed": seed + 7,
                         "density": dm * 0.35 / G, "albedo": [1.0, 0.9, 0.8], "g": 0.2, "turbulence": 0.4, "resolution": 32})
        notes = ("The flame itself is emission seen by the camera; the companion sphere light 'fire_light' does the illuminating (clean at low spp). "
                 "Lower the scene's other lights/environment or the fire will look weak; add post bloom for a hotter look.")
    elif name == "embers_glow":
        W = float(o.get("size", 1.2)) * R
        src = _v(o.get("source", beside))
        k = float(o.get("intensity", 1.0))
        vols.append({"type": "procedural", "shape": "sphere_puff", "name": name, "center": [src[0], src[1], src[2] + 0.12 * W], "size": [W, W, 0.3 * W], "seed": seed,
                     "density": dm * 1.5 / W, "albedo": [0.3, 0.2, 0.15], "emission": [1.0, 0.33, 0.07], "emission_strength": k * 18.0 / W, "turbulence": 1.0,
                     "noise_scale": 0.18, "resolution": 64, "emission_visibility": "camera"})
        lights.append({"type": "disk", "name": "embers_light", "pos": [src[0], src[1], src[2] + 0.05 * W], "target": [src[0], src[1], src[2] + 1.0], "radius": 0.4 * W,
                       "color": [1.0, 0.36, 0.09], "power": k * 90.0 * W * W, "camera_visible": False, "reflect_visible": False})
        notes = "A warm up-light from the ember bed; works best in a dark scene."
    elif name == "dry_ice":
        ext = float(o.get("extent", 4)) * R
        th = float(o.get("thickness", 0.3)) * R
        vols.append({"type": "procedural", "shape": "layer", "name": name, "center": [c[0], c[1], gz], "size": [2 * ext, 2 * ext, 2.0 * th], "density": dm * 4.0 / th,
                     "albedo": alb([1.0, 1.0, 1.0]), "g": 0.7, "multiscatter": 0.9, "seed": seed, "time": t, "resolution": 128, "turbulence": 0.8, "noise_scale": 0.12,
                     "max_steps": 48})
        notes = "Dense floor fog; coloured rim/back lights look great in it."
    elif name == "underwater":
        ext = float(o.get("extent", 10)) * R
        vis = float(o.get("visibility", 12)) * R
        bmin, bmax = _box(c, ext, ext, c[2] - ext, c[2] + ext)
        vols.append({"type": "fog", "name": name, "density": dm * 1.0 / vis, "extinction_tint": [2.2, 0.75, 0.55], "albedo": alb([0.25, 0.62, 0.72]), "g": 0.75,
                     "bmin": bmin, "bmax": bmax})
        notes = "Add a sun or wide spot from above (through a slatted/caustic gobo if available) for underwater shafts; keep the environment dark blue-green."
    elif name == "atmosphere_depth":
        vis = float(o.get("visibility", 40)) * R
        sh = float(o.get("scale_height", 15)) * R
        vols.append({"type": "fog", "name": name, "density": dm / vis, "extinction_tint": [0.75, 0.9, 1.15], "albedo": alb([0.93, 0.96, 1.0]), "g": 0.6,
                     "height_falloff": 1.0 / sh, "height_ref": gz, "max_distance": 4 * vis})
        notes = "Unbounded: fills the scene bounds + 4x visibility. Needs sun and/or sky environment light to glow."
    if unknown:
        notes += " (ignored unknown options: %s; valid: %s)" % (", ".join(unknown), ", ".join(sorted(EFFECTS[name]["options"])))
    out = {"volumes": vols, "notes": notes}
    if lights:
        out["lights"] = lights
    return out


def _write_spec(path=None):
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "volumes.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    spec = {"doc": "Volumetric effect presets: setpiece.volumes.build_effect(name, center, radius, out_dir, seed=1, **options) -> {'volumes': [...], 'lights': [...], 'notes': str}. "
                   "Sizes are relative to the subject's bounding sphere. Core JSON reference: docs/VOLUMES.md.",
            "effects": [{"name": k, "doc": v["doc"], "options": [{"name": n, "doc": d} for n, d in v["options"].items()]} for k, v in EFFECTS.items()],
            "core_volume_types": {
                "fog": "uniform / exponential-height / noisy fog: density, albedo, g, bmin, bmax, height_falloff, height_ref, noise_amount, noise_scale, noise_speed, time, seed",
                "grid": "density grid from float32 .npy [nz,ny,nx]: file, bmin, bmax, density_scale, albedo, g, emission, emission_file, temperature_file, blackbody, detail_noise, interp",
                "procedural": "built-in shapes baked at load: shape = plume | cloud | wisp | sphere_puff | layer | flame; center, size, seed, density, turbulence, noise_scale, wind, time, temperature, resolution",
                "common": "extinction_tint, emission_strength, emission_visibility, multiscatter, max_distance, step_scale, max_steps, samples"}}
    json.dump(spec, open(path, "w"), indent=1)
    return path


if __name__ == "__main__":
    print(_write_spec())
