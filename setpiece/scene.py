"""High-level scene -> resolved core scene -> image.  See docs/SCENE_SPEC.md (or `setpiece spec scene`).

    spec, base = load_spec("scene.json")
    result, code = render(spec, base)          # code: 0 ok, 1 render failed, 3 QA errors remain
    r = resolve(spec, base)                    # r["core"] is the low-level JSON for build/setpiece_core

Pipeline: subjects (GLB metadata + manifest) -> placement / lay-flat / explode -> camera (shot preset, exact frame
fit on per-node bbox corners, refined by a tiny silhouette+depth pre-pass) -> stage -> lights + environment ->
materials (preset library auto-assignment + overrides) -> effects -> look -> core JSON -> core -> QA / autofix.
"""
import copy, difflib, importlib, inspect, json, math, os, re, shutil, subprocess, sys, tempfile, time
import numpy as np
from . import core, glb, materials as M, shots as S, stages as ST

SCENE_KEYS = {
    "subject": "REQUIRED. GLB path / model name, or a list of them, or of {file, position, rotation, scale, on_floor, lay_flat, hide}",
    "shot": "camera preset name (default hero); see `setpiece spec shots`",
    "view": "overrides for the shot's view: azimuth, elevation, fill, zoom, focal_mm, fstop, dof, focus_on, look_at, roll, ortho, offset",
    "stage": "set name (see `setpiece spec stages`) or {name, ...options}",
    "set": "built 3D environment (see `setpiece spec sets`): name or {name, ...options, lights: false}; replaces the stage and supplies practical lights + environment unless `lighting` / `environment` are given",
    "lighting": "rig name (see `setpiece spec lighting`), {rig, intensity, ...rig options, add: [extra core lights]}, or a list of core lights",
    "environment": "environment preset name (see `setpiece spec environments`) or a core env dict",
    "materials": "{regex on GLB material name | \"node:<regex>\" | \"*\": preset name | {preset, override} | inline core material}",
    "auto_materials": "false = keep GLB materials unless listed in `materials` (default true: auto-assign presets by name)",
    "explode": "\"auto\" | amount | {amount, groups: {node regex: [x,y,z] metres}, auto: bool}",
    "section": "\"x\"|\"y\"|\"z\"|\"-x\"..|\"auto\" or {axis, offset (m from the subject centre), normal, point}",
    "effects": "[{type, ...options}] atmosphere / particles; see `setpiece spec effects`",
    "look": "post look name (see `setpiece spec looks`) or {name, exposure, contrast, ...post keys}",
    "post": "raw core post overrides applied after the look, e.g. {\"exposure\": 0.3, \"vignette\": 0.2}",
    "quality": "preview | draft | standard | final, or {preset, spp, max_depth, scale, adaptive, denoise}",
    "size": "[width, height] pixels at quality scale 1, or landscape | portrait | square | wide | tall",
    "seed": "integer; same scene + seed = same image",
    "output": "PNG path (default out/<model>_<shot>.png, relative to the working directory)",
    "keep_aovs": "true = keep <output minus .png>.<aov>.npy files (beauty, depth, normal, albedo, objid ...)",
    "qa": "false = skip QA; {\"rounds\": 0..3} autofix re-render budget (default: preview 1, draft 2, standard/final 3); {\"autofix\": false} = report only",
    "animation": "{turntable: {frames, fps, output, quality}}",
    "time_limit": "seconds: the best image the core can trace in that time (progressive, evenly sampled); same as quality.time_limit",
    "hide": "list of node regexes to hide, e.g. [\"^hood_\", \"sling\"]: not rendered, not counted for framing or floor contact",
    "name": "free text label (ignored)", "notes": "free text (ignored)",
}
SUBJECT_KEYS = ["file", "position", "rotation", "scale", "on_floor", "lay_flat", "hide"]
QUALITY = {
    "preview": {"doc": "third resolution, 3 spp: composition check in about a second", "scale": 0.34, "spp": 3, "min_spp": 2, "adaptive": 0.0, "max_depth": 3, "transmission_depth": 8},
    "draft": {"doc": "half resolution, 6 spp, depth 4: a few seconds", "scale": 0.5, "spp": 6, "min_spp": 4, "adaptive": 0.06, "max_depth": 4, "transmission_depth": 12},
    "standard": {"doc": "full resolution, 16 spp adaptive, depth 6", "scale": 1.0, "spp": 16, "min_spp": 4, "adaptive": 0.03, "max_depth": 6, "transmission_depth": 24},
    "final": {"doc": "full resolution, 96 spp adaptive, depth 10", "scale": 1.0, "spp": 96, "min_spp": 16, "adaptive": 0.012, "max_depth": 10, "transmission_depth": 48, "best_denoise": True},
}
QUALITY_KEYS = ["preset", "scale", "spp", "min_spp", "adaptive", "max_depth", "transmission_depth", "denoise", "clamp", "time_limit", "threads"]

BUILTIN_RIGS = {  # (name, azimuth offset from camera, elevation, distance/R, size/R (w,h), power/R^2)
    "three_point": {"doc": "built-in neutral three-point softbox rig (fallback)", "env": 0.45,
                    "lights": [("key", -40, 45, 3.2, (2.2, 2.2), 55), ("fill", 55, 15, 3.5, (3.0, 3.0), 14), ("rim", 160, 40, 3.2, (1.6, 1.6), 40)]},
    "studio_soft": {"doc": "built-in: big soft key + strong fill, low contrast", "env": 0.6,
                    "lights": [("key", -35, 50, 3.4, (3.4, 3.4), 60), ("fill", 50, 20, 3.6, (3.6, 3.6), 26), ("top", 0, 85, 3.2, (3.0, 3.0), 18)]},
    "product_dark": {"doc": "built-in: side key, weak fill, two rims; for dark metal on dark sets", "env": 0.15,
                     "lights": [("key", -50, 40, 3.0, (2.0, 2.6), 70), ("fill", 40, 10, 3.8, (3.0, 3.0), 7), ("rim_l", -150, 35, 3.2, (0.8, 3.0), 55), ("rim_r", 140, 45, 3.2, (0.8, 3.0), 45)]},
    "catalog_even": {"doc": "built-in: flat, shadow-light catalogue lighting", "env": 0.8,
                     "lights": [("left", -45, 35, 3.5, (3.5, 3.5), 42), ("right", 45, 35, 3.5, (3.5, 3.5), 42), ("top", 0, 80, 3.2, (3.5, 3.5), 22)]},
    "dramatic_rim": {"doc": "built-in: low key with hard rims from behind", "env": 0.05,
                     "lights": [("key", -65, 30, 3.0, (1.2, 2.4), 45), ("rim_l", -155, 30, 3.0, (0.6, 3.0), 80), ("rim_r", 150, 40, 3.0, (0.6, 3.0), 70)]},
    "portrait_rembrandt": {"doc": "built-in: 45/45 key, soft fill, hair light", "env": 0.12,
                           "lights": [("key", -45, 42, 3.0, (1.8, 1.8), 62), ("fill", 50, 5, 3.8, (3.2, 3.2), 8), ("hair", 165, 55, 3.0, (1.0, 1.0), 38)]},
    "glass_strips": {"doc": "built-in: two tall strip lights + top strip; clean reflections in glass and polished metal", "env": 0.03,
                     "lights": [("strip_l", -70, 20, 2.6, (0.5, 3.6), 60), ("strip_r", 75, 20, 2.6, (0.5, 3.6), 50), ("top", 0, 80, 2.8, (2.4, 0.8), 30), ("back", 180, 25, 3.2, (2.2, 1.2), 26)]},
}
BUILTIN_ENVS = {
    "soft_studio": {"doc": "built-in soft grey gradient dome", "env": {"type": "gradient", "top": [0.9, 0.92, 1.0], "bottom": [0.25, 0.25, 0.27], "strength": 0.45}},
    "black_studio": {"doc": "built-in near-black room (lights do all the work)", "env": {"type": "color", "color": [0.01, 0.01, 0.012], "strength": 1.0}},
    "white_studio": {"doc": "built-in bright white dome (flat, shadowless)", "env": {"type": "color", "color": [0.9, 0.9, 0.9], "strength": 1.0}},
    "neutral_grey": {"doc": "built-in uniform mid-grey dome", "env": {"type": "color", "color": [0.35, 0.35, 0.35], "strength": 1.0}},
}
BUILTIN_LOOKS = {
    "neutral": {"doc": "built-in: filmic tonemap, no grading", "post": {"tonemap": "filmic", "exposure": 0.0}},
    "product_clean": {"doc": "built-in: crisp product look, slight contrast and sharpening", "post": {"tonemap": "filmic", "exposure": 0.0, "contrast": 1.06, "sharpen": 0.25, "vignette": 0.12}},
    "catalog": {"doc": "built-in: bright, flat, neutral", "post": {"tonemap": "filmic", "exposure": 0.25, "contrast": 1.0, "sharpen": 0.2}},
    "moody": {"doc": "built-in: low key, strong contrast, vignette", "post": {"tonemap": "agx", "exposure": -0.2, "contrast": 1.15, "vignette": 0.35, "saturation": 0.92}},
    "portrait": {"doc": "built-in: gentle contrast, warm, soft vignette", "post": {"tonemap": "agx", "exposure": 0.1, "contrast": 1.05, "temperature": 0.05, "vignette": 0.25}},
    "glamour": {"doc": "built-in: glossy highlights with bloom", "post": {"tonemap": "agx", "exposure": 0.0, "contrast": 1.1, "bloom": 0.12, "vignette": 0.2}},
}
POST_KEYS = ["exposure", "auto_exposure", "auto_key", "tonemap", "contrast", "saturation", "temperature", "tint", "bloom", "bloom_threshold",
             "bloom_radius", "glare_streaks", "vignette", "chromatic_aberration", "grain", "sharpen", "lift", "gain"]


class SpecError(Exception):
    """A problem with the caller's scene. `.payload` is machine-readable and says what to change."""
    def __init__(self, code, message, **extra):
        Exception.__init__(self, message)
        self.payload = dict(code=code, message=message, **extra)


def log(msg):
    sys.stderr.write("setpiece: %s\n" % msg)


def unknown(kind, key, valid, hint=None):
    valid = list(valid)
    close = difflib.get_close_matches(str(key), [str(v) for v in valid], n=3, cutoff=0.4)
    msg = "unknown %s '%s'" % (kind, key)
    if close:
        msg += "; did you mean '%s'?" % close[0]
    if hint:
        msg += " " + hint
    return SpecError("unknown_" + kind.replace(" ", "_"), msg, key=key, did_you_mean=close, valid=valid if len(valid) <= 60 else valid[:60] + ["..."])


# ---------------------------------------------------------------- spec loading
_JSONC = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.S)


def parse_text(text, name="scene"):
    stripped = _JSONC.sub(lambda m: m.group(0) if m.group(0).startswith('"') else "", text)
    stripped = re.sub(r",(\s*[}\]])", r"\1", stripped)
    try:
        d = json.loads(stripped)
    except ValueError as e:
        if name.lower().endswith((".yaml", ".yml")) or not text.lstrip().startswith("{"):
            try:
                import yaml
                d = yaml.safe_load(text)
            except ImportError:
                raise SpecError("bad_scene_file", "%s is not JSON and PyYAML is not installed (%s)" % (name, e))
            except Exception as e2:
                raise SpecError("bad_scene_file", "%s: cannot parse as JSON (%s) or YAML (%s)" % (name, e, e2))
        else:
            raise SpecError("bad_scene_file", "%s: invalid JSON: %s" % (name, e), fix="// comments and trailing commas are allowed; check quotes and brackets near the reported position")
    if not isinstance(d, dict):
        raise SpecError("bad_scene_file", "%s: top level must be an object with at least {\"subject\": \"model.glb\"}" % name)
    return d


def load_spec(path):
    if path == "-":
        return parse_text(sys.stdin.read(), "stdin"), os.getcwd()
    if not os.path.isfile(path):
        raise SpecError("file_not_found", "scene file not found: %s" % path)
    with open(path) as f:
        return parse_text(f.read(), path), os.path.dirname(os.path.abspath(path))


def apply_sets(spec, sets):
    """--set a.b=value (value parsed as JSON when possible, else string)."""
    for s in sets or []:
        if "=" not in s:
            raise SpecError("bad_set", "--set expects key=value, got '%s'" % s, fix="e.g. --set shot=macro --set view.azimuth=60 --set quality=draft")
        k, v = s.split("=", 1)
        try:
            val = json.loads(v)
        except ValueError:
            val = v
        cur = spec
        parts = k.strip().split(".")
        for n_, p in enumerate(parts[:-1]):
            if isinstance(cur, list):   # list index, e.g. --set effects.0.density=0.6 / --set subject.1.hide=true
                if not p.lstrip("-").isdigit() or not -len(cur) <= int(p) < len(cur):
                    raise SpecError("bad_set", "--set %s: '%s' is not a valid index into a list of %d" % (k, p, len(cur)), fix="indices start at 0")
                if isinstance(cur[int(p)], str):
                    cur[int(p)] = {("type" if parts[n_ - 1] == "effects" else "file"): cur[int(p)]}
                cur = cur[int(p)]
                continue
            if isinstance(cur.get(p), list) and n_ + 1 < len(parts) and parts[n_ + 1].lstrip("-").isdigit():
                cur = cur[p]
                continue
            if not isinstance(cur.get(p), dict):
                wrap = {"stage": "name", "look": "name", "lighting": "rig", "quality": "preset", "set": "name"}.get(p)
                cur[p] = {wrap: cur[p]} if (wrap and isinstance(cur.get(p), str)) else {}
            cur = cur[p]
        if isinstance(cur, list):
            if not parts[-1].lstrip("-").isdigit() or not -len(cur) <= int(parts[-1]) < len(cur):
                raise SpecError("bad_set", "--set %s: '%s' is not a valid index into a list of %d" % (k, parts[-1], len(cur)), fix="indices start at 0")
            cur[int(parts[-1])] = val
        else:
            cur[parts[-1]] = val
    return spec


# ---------------------------------------------------------------- math
def _T(v):
    m = np.eye(4); m[:3, 3] = v; return m


def _Rz(deg):
    a = math.radians(deg); c, s = math.cos(a), math.sin(a)
    m = np.eye(4); m[0, 0] = c; m[0, 1] = -s; m[1, 0] = s; m[1, 1] = c; return m


def _Ry(deg):
    a = math.radians(deg); c, s = math.cos(a), math.sin(a)
    m = np.eye(4); m[0, 0] = c; m[0, 2] = s; m[2, 0] = -s; m[2, 2] = c; return m


def _Rx(deg):
    a = math.radians(deg); c, s = math.cos(a), math.sin(a)
    m = np.eye(4); m[1, 1] = c; m[1, 2] = -s; m[2, 1] = s; m[2, 2] = c; return m


def _xf(m, pts):
    pts = np.asarray(pts, float).reshape(-1, 3)
    return pts @ m[:3, :3].T + m[:3, 3]


def _flat(m):
    return [round(float(x), 9) for x in np.asarray(m).reshape(-1)]


def _v(a):
    return [round(float(x), 6) for x in a]


def _vec3(val, what):
    if not (isinstance(val, (list, tuple)) and len(val) == 3 and all(isinstance(x, (int, float)) for x in val)):
        raise SpecError("bad_value", "%s must be [x, y, z] numbers, got %s" % (what, json.dumps(val)))
    return np.array(val, float)


def basis(az_deg, el_deg, roll_deg=0.0):
    """d = unit vector subject -> camera; fwd = -d; right/up = screen axes. Valid for every elevation (incl. 90)."""
    az, el = math.radians(az_deg), math.radians(el_deg)
    d = np.array([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)])
    fwd = -d
    right = np.array([math.cos(az), math.sin(az), 0.0])
    up = np.cross(right, fwd)
    if roll_deg:
        r = math.radians(roll_deg)
        right2 = right * math.cos(r) + up * math.sin(r)
        up = np.cross(right2, fwd); right = right2
    return d, fwd, right, up


def fit_camera(P, bas, tan_x, tan_y, fill, offset=(0.0, 0.0), ortho=False):
    """Place the camera along the fixed view direction so the projected bounds of points P are centred (plus offset)
    and their larger relative extent equals `fill` of the frame. Exact for the given points (iterative)."""
    d, fwd, right, up = bas
    P = np.asarray(P, float).reshape(-1, 3)
    lo, hi = P.min(0), P.max(0)
    c = (lo + hi) / 2
    R = max(float(np.linalg.norm(hi - lo)) / 2, 1e-6)
    if ortho:
        px, py, pz = P @ right, P @ up, P @ fwd
        w, h = px.max() - px.min(), py.max() - py.min()
        oh = max(h, w * tan_y / tan_x, 1e-9) / fill
        cx = (px.max() + px.min()) / 2 - offset[0] * oh * tan_x / tan_y
        cy = (py.max() + py.min()) / 2 - offset[1] * oh
        dist = 6 * R + (pz.max() - pz.min())
        zc = float(c @ fwd)
        pos = right * cx + up * cy + fwd * (zc - dist)
        return {"pos": pos, "target": pos + fwd * dist, "up": up, "dist": dist, "ortho_height": oh, "fwd": fwd, "right": right}
    cam = c - fwd * (R / min(tan_x, tan_y) / max(fill, 0.05))
    zc = float((c - cam) @ fwd)
    for it in range(80):
        rel = P - cam
        zc = float((c - cam) @ fwd)
        z = np.maximum(rel @ fwd, 0.02 * zc)
        x, y = (rel @ right) / z, (rel @ up) / z
        ex = (x.max() + x.min()) / 2 - offset[0] * 2 * tan_x
        ey = (y.max() + y.min()) / 2 - offset[1] * 2 * tan_y
        s = max((x.max() - x.min()) / (2 * tan_x), (y.max() - y.min()) / (2 * tan_y)) / fill
        s = min(max(s, 0.2), 5.0)
        cam = cam + right * ex * zc + up * ey * zc + fwd * zc * (1 - s ** 0.9)
        if abs(s - 1) < 2e-5 and abs(ex) < 1e-5 * tan_x and abs(ey) < 1e-5 * tan_y:
            break
    zc = float((c - cam) @ fwd)
    return {"pos": cam, "target": cam + fwd * zc, "up": up, "dist": zc, "fwd": fwd, "right": right}


def project_bounds(P, cam, tan_x, tan_y, ortho=False):
    """-> (xmin, xmax, ymin, ymax) of points in NDC (-1..1)."""
    rel = np.asarray(P, float) - cam["pos"]
    z = np.maximum(rel @ cam["fwd"], 1e-9)
    if ortho:
        hh = cam["ortho_height"] / 2; hw = hh * tan_x / tan_y
        x, y = (rel @ cam["right"]) / hw, (rel @ cam["up"]) / hh
    else:
        x, y = (rel @ cam["right"]) / z / tan_x, (rel @ cam["up"]) / z / tan_y
    return float(x.min()), float(x.max()), float(y.min()), float(y.max())


# ---------------------------------------------------------------- pre-pass (silhouette + depth)
def _core_camera(cam, focal, sensor_h, ortho):
    c = {"type": "ortho" if ortho else "persp", "pos": _v(cam["pos"]), "target": _v(cam["target"]), "up": _v(cam["up"]),
         "focal_mm": round(focal, 3), "sensor_height_mm": sensor_h}
    if ortho:
        c["ortho_height"] = round(float(cam["ortho_height"]), 6)
    return c


def prepass(models, clip, cam, focal, sensor_h, ortho, aspect, tan_x, tan_y, width=176):
    """Render object ids + depth of the subject alone at tiny size. -> {"objid","depth","names","W","H"} or None."""
    W = width; H = max(16, int(round(W / aspect)))
    if H > W:
        H = width; W = max(16, int(round(H * aspect)))
    tmp = tempfile.mkdtemp(prefix="setpiece_pre_")
    try:
        sc = {"render": {"width": W, "height": H, "spp": 1, "min_spp": 1, "adaptive": 0, "max_depth": 1, "denoise": "none", "threads": core.threads(), "seed": 1},
              "camera": _core_camera(cam, focal, sensor_h, ortho), "models": models, "lights": [],
              "env": {"type": "color", "color": [1, 1, 1], "strength": 1.0}, "post": {"tonemap": "linear"},
              "output": {"image": os.path.join(tmp, "p.png"), "prefix": os.path.join(tmp, "p"), "stats": os.path.join(tmp, "p.stats.json")}}
        if clip:
            sc["clip_plane"] = clip
        cache = None
        try:   # the pre-pass depends only on geometry + camera: cache it so look-dev iterations do not pay for it again
            import hashlib
            sig = json.dumps([sc["camera"], sc["models"], clip, W, H, [(m["file"], os.path.getmtime(m["file"]), os.path.getsize(m["file"])) for m in models]], sort_keys=True)
            cp = core._disk_cache_path(("prepass", sig))
            cache = cp[:-5].replace("info_", "pre_") + ".npz" if cp else None
            if cache and os.path.exists(cache):
                z = np.load(cache, allow_pickle=False)
                return {"objid": z["objid"], "depth": z["depth"], "names": [str(x) for x in z["names"]], "W": W, "H": H, "seconds": 0.0}
        except Exception:
            cache = None
        path = os.path.join(tmp, "p.json")
        with open(path, "w") as f:
            json.dump(sc, f)
        rc, err, dt = core.run("integrate", path, quiet=True, timeout=300)
        if rc != 0:
            return None
        stats = core.load_json(os.path.join(tmp, "p.stats.json"), {}) or {}
        objid = np.load(os.path.join(tmp, "p.objid.npy")); depth = np.load(os.path.join(tmp, "p.depth.npy"))
        names = stats.get("object_names", [])
        if cache:
            try:
                tmpc = "%s.%d.tmp.npz" % (cache[:-4], os.getpid())
                np.savez_compressed(tmpc, objid=objid, depth=depth, names=np.array(names, dtype=str))
                os.replace(tmpc, cache)
            except Exception:
                pass
        return {"objid": objid, "depth": depth, "names": names, "W": W, "H": H, "seconds": dt}
    except Exception as e:
        log("pre-pass failed (%s); framing from bounding boxes only" % e)
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _unproject(xs, ys, zs, cam, W, H, tan_x, tan_y, ortho):
    nx = 2 * xs / W - 1; ny = 1 - 2 * ys / H
    if ortho:
        hh = cam["ortho_height"] / 2; hw = hh * tan_x / tan_y
        return cam["pos"] + np.outer(zs, cam["fwd"]) + np.outer(nx * hw, cam["right"]) + np.outer(ny * hh, cam["up"])
    return cam["pos"] + np.outer(zs, cam["fwd"]) + np.outer(nx * tan_x * zs, cam["right"]) + np.outer(ny * tan_y * zs, cam["up"])


def mask_points(pre, mask, cam, tan_x, tan_y, ortho, boundary=True, limit=20000):
    """World points of masked pre-pass pixels. boundary=True: the four corners of every silhouette-extreme pixel."""
    depth = pre["depth"]; W, H = pre["W"], pre["H"]
    mask = mask & (depth > 0)
    if not mask.any():
        return None
    if not boundary:
        ys, xs = np.nonzero(mask)
        if len(xs) > limit:
            sel = np.linspace(0, len(xs) - 1, limit).astype(int); xs, ys = xs[sel], ys[sel]
        return _unproject(xs + 0.5, ys + 0.5, depth[ys, xs], cam, W, H, tan_x, tan_y, ortho)
    bx, by = [], []
    rows = np.nonzero(mask.any(1))[0]
    for y in rows:
        cols = np.nonzero(mask[y])[0]
        bx += [cols[0], cols[-1]]; by += [y, y]
    colsany = np.nonzero(mask.any(0))[0]
    for x in colsany:
        r = np.nonzero(mask[:, x])[0]
        bx += [x, x]; by += [r[0], r[-1]]
    bx, by = np.array(bx), np.array(by)
    z = depth[by, bx]
    out = []
    for dx in (0.0, 1.0):
        for dy in (0.0, 1.0):
            out.append(_unproject(bx + dx, by + dy, z, cam, W, H, tan_x, tan_y, ortho))
    return np.concatenate(out)


# ---------------------------------------------------------------- helpers for optional modules
def _try_import(name):
    try:
        return importlib.import_module("setpiece." + name)
    except Exception as e:
        if os.path.exists(os.path.join(core.ROOT, "setpiece", name + ".py")):
            log("setpiece.%s exists but failed to import: %s" % (name, e))
        return None


def _call_filtered(fn, positional, named):
    """Call fn with the keyword arguments it accepts (or all if it takes **kwargs)."""
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        if any(p.kind == p.VAR_KEYWORD for p in params.values()):
            return fn(*positional, **named)
        names = list(params)[len(positional):]
        return fn(*positional, **{k: v for k, v in named.items() if k in names})
    except (TypeError, ValueError):
        return fn(*positional, **named)


def _named_entries(path, keys):
    """Load {name: entry} from a data file whose top level is either the mapping or wraps it under one of `keys`."""
    d = core.load_json(path)
    if not isinstance(d, dict):
        return {}
    for k in keys:
        if isinstance(d.get(k), dict):
            d = d[k]; break
    return {k: v for k, v in d.items() if isinstance(v, dict) and not k.startswith("_")}


def env_library():
    lib = {k: dict(v, source="builtin") for k, v in BUILTIN_ENVS.items()}
    for name, e in _named_entries(os.path.join(core.DATA, "envs.json"), ["envs", "environments", "presets"]).items():
        env = e.get("env") or e.get("params") or {k: v for k, v in e.items() if k not in ("doc", "tags", "hints", "render_hints")}
        lib[name] = {"doc": str(e.get("doc", "")), "env": env, "source": "envs.json"}
    return lib


def look_library():
    lib = {k: dict(v, source="builtin") for k, v in BUILTIN_LOOKS.items()}
    for name, e in _named_entries(os.path.join(core.DATA, "looks.json"), ["looks", "presets"]).items():
        post = e.get("post") or e.get("params") or {k: v for k, v in e.items() if k in POST_KEYS}
        lib[name] = {"doc": str(e.get("doc", "")), "post": post, "source": "looks.json"}
    return lib


def rig_names(external_only=False):
    rigs = _try_import("rigs")
    out = {}
    if rigs is not None:
        try:
            lst = rigs.list_rigs() if hasattr(rigs, "list_rigs") else getattr(rigs, "RIGS", {})
            if isinstance(lst, dict):
                for k, v in lst.items():
                    out[k] = str(v.get("doc", "") if isinstance(v, dict) else v)
            else:
                for it in lst:
                    if isinstance(it, dict):
                        out[it.get("name", "?")] = str(it.get("doc", ""))
                    elif isinstance(it, (list, tuple)) and it:
                        out[str(it[0])] = str(it[1]) if len(it) > 1 else ""
                    else:
                        out[str(it)] = ""
        except Exception as e:
            log("setpiece.rigs.list_rigs failed: %s" % e)
    if external_only:
        return out
    for k, v in BUILTIN_RIGS.items():
        out.setdefault(k, v["doc"])
    return out


def effect_names():
    out = {}
    for modname in ("particles", "volumes"):
        mod = _try_import(modname)
        if mod is None:
            continue
        try:
            lst = mod.list_effects() if hasattr(mod, "list_effects") else getattr(mod, "EFFECTS", {})
            if isinstance(lst, dict):
                for k, v in lst.items():
                    out[k] = (modname, v if isinstance(v, dict) else {"doc": str(v)})
            else:
                for it in lst:
                    if isinstance(it, dict):
                        out[it.get("name", "?")] = (modname, it)
                    else:
                        out[str(it)] = (modname, {"doc": ""})
        except Exception as e:
            log("setpiece.%s.list_effects failed: %s" % (modname, e))
    return out


def _builtin_rig(name, center, R, az, intensity=1.0, key_side=None):
    rig = BUILTIN_RIGS.get(name) or BUILTIN_RIGS["three_point"]
    flip = -1.0 if key_side == "right" else 1.0
    lights = []
    for lname, daz, delev, dmul, (sw, sh), power in rig["lights"]:
        a = math.radians(az + flip * daz); e = math.radians(delev)
        p = [center[0] + math.sin(a) * math.cos(e) * R * dmul, center[1] - math.cos(a) * math.cos(e) * R * dmul, center[2] + math.sin(e) * R * dmul]
        lights.append({"type": "rect", "name": lname, "pos": _v(p), "target": _v(center), "size": [round(R * sw, 5), round(R * sh, 5)],
                       "power": round(power * R * R * intensity, 6)})
    return lights, rig["env"]


# ---------------------------------------------------------------- resolve
def _norm_subjects(spec, base_dir):
    subj = spec.get("subject", spec.get("subjects"))
    if subj is None:
        raise SpecError("missing_subject", "scene needs \"subject\": a GLB path, a model name, or a list of them",
                        fix={"subject": glb.available_models()[:8] or ["path/to/model.glb"]})
    if isinstance(subj, (str, dict)):
        subj = [subj]
    out = []
    for s in subj:
        if isinstance(s, str):
            s = {"file": s}
        if not isinstance(s, dict) or "file" not in s:
            raise SpecError("bad_subject", "each subject must be a path string or {\"file\": ...}; got %s" % json.dumps(s)[:120], valid=SUBJECT_KEYS)
        for k in s:
            if k not in SUBJECT_KEYS:
                raise unknown("subject key", k, SUBJECT_KEYS)
        path = glb.find_model(s["file"], base_dir)
        if not path:
            raise SpecError("model_not_found", "model file not found: %s" % s["file"], searched=[base_dir, os.getcwd(), core.ROOT],
                            available=glb.available_models(), fix="use an absolute path, a path relative to the scene file, or a model name from `available`")
        e = dict(s); e["path"] = path
        out.append(e)
    return out


def _quality(spec, override=None):
    q = override if override is not None else spec.get("quality", "standard")
    if isinstance(q, str):
        q = {"preset": q}
    if not isinstance(q, dict):
        raise SpecError("bad_value", "quality must be a preset name or an object", valid=list(QUALITY))
    for k in q:
        if k not in QUALITY_KEYS:
            raise unknown("quality key", k, QUALITY_KEYS)
    name = q.get("preset", "standard")
    if name not in QUALITY:
        raise unknown("quality", name, QUALITY)
    out = {k: v for k, v in QUALITY[name].items() if k != "doc"}
    out.update({k: v for k, v in q.items() if k != "preset"})
    out["name"] = name
    # tests: range-check the numeric overrides (tests/fuzz_scene.py: spp 0 / -1 / "many", scale 0 and max_depth -1 reached the
    # core unchecked, and spp 1e9 rendered for hours because nothing bounded it)
    for key, lo, hi, kind in (("spp", 1, 65536, int), ("min_spp", 1, 65536, int), ("max_depth", 1, 64, int), ("transmission_depth", 1, 256, int),
                              ("scale", 0.02, 4.0, float), ("adaptive", 0.0, 1.0, float), ("clamp", 0.0, 1e6, float), ("time_limit", 0.0, 86400.0, float), ("threads", 0, 256, int)):
        if key not in out:
            continue
        v = _num(out[key]) if isinstance(out[key], str) else out[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not (lo <= v <= hi):
            raise SpecError("bad_value", "quality.%s must be a number within %s..%s, got %s" % (key, lo, hi, json.dumps(out[key], default=str)), key="quality." + key, valid=[lo, hi])
        out[key] = kind(v)
    tl = spec.get("time_limit") if isinstance(spec, dict) else None   # progressive time limit
    if tl is not None:
        out["time_limit"] = tl
    if out.get("time_limit") is not None:
        if not (isinstance(out["time_limit"], (int, float)) and not isinstance(out["time_limit"], bool) and 0 < out["time_limit"] <= 86400):
            raise SpecError("bad_value", "time_limit must be a number of seconds > 0", key="time_limit", got=out["time_limit"])
        if "spp" not in q:   # let the time, not the preset's sample count, decide how far the render goes
            out["spp"] = max(int(out["spp"]), 256)
    # denoiser choice. "auto" (default): Open Image Denoise when the `oidn` package is installed, at every quality
    # except preview (where its start-up time is a large part of a one-second render); otherwise the built-in filter.
    # "oidn" asks for it at any quality, "builtin" forces the built-in filter, "none" leaves the image as traced.
    # OIDN costs about 1.5 s + 2.5 s per megapixel on 2 cores and removes the blotches the built-in filter leaves on
    # plain backdrops and fine detail at low sample counts.
    dn = out.get("denoise", "auto")
    if dn == "oidn":
        out["denoise"] = "auto"; out["best_denoise"] = True
    elif dn == "builtin":
        out["denoise"] = "auto"; out["best_denoise"] = False
    elif dn == "auto" and name != "preview" and os.environ.get("SETPIECE_OIDN", "1") != "0":
        out["best_denoise"] = True
    return out


def _size(spec, shot):
    size = spec.get("size") or shot.get("size") or [1800, 1200]
    if isinstance(size, str):
        if size not in S.SIZE_NAMES:
            raise unknown("size", size, S.SIZE_NAMES)
        size = S.SIZE_NAMES[size]
    if isinstance(size, (int, float)):
        size = [size, round(size / 1.5)]
    if not (isinstance(size, (list, tuple)) and len(size) == 2 and all(isinstance(x, (int, float)) and x >= 16 for x in size)):
        raise SpecError("bad_value", "size must be [width, height] in pixels (>= 16) or one of %s" % list(S.SIZE_NAMES), got=size)
    return int(size[0]), int(size[1])


def _explode_offsets(explode, meta, warnings):
    """-> {node name: np.array offset in model space}"""
    if not explode:
        return {}
    if explode == "auto" or explode is True:
        explode = {"amount": 1.0, "auto": True}
    elif isinstance(explode, (int, float)):
        explode = {"amount": float(explode), "auto": True}
    if not isinstance(explode, dict):
        raise SpecError("bad_value", "explode must be \"auto\", a number, or {amount, groups, auto}", got=explode)
    for k in explode:
        if k not in ("amount", "groups", "auto"):
            raise unknown("explode key", k, ["amount", "groups", "auto"])
    amount = explode.get("amount", 1.0)
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):   # tests: was an uncaught ValueError / AttributeError (fuzz fe_explode_*)
        raise SpecError("bad_value", "explode.amount must be a number (1 = designed offsets), got %s" % json.dumps(amount, default=str), key="explode.amount")
    amount = float(amount)
    groups = explode.get("groups") or {}
    if not isinstance(groups, dict):
        raise SpecError("bad_value", "explode.groups must be an object {node regex: [x, y, z] offset in metres}, got %s" % json.dumps(groups, default=str), key="explode.groups")
    auto = explode.get("auto", not groups)
    out = {}
    nodes = meta["nodes"]
    lo, hi = np.array(meta["bbox"][0]), np.array(meta["bbox"][1])
    ctr = (lo + hi) / 2
    if auto:
        hints = (meta.get("manifest") or {}).get("explode_hints")
        used = False
        if isinstance(hints, dict) and hints:
            ngroups = glb.node_groups(meta)
            # the manifest hint shapes the showcase models use
            pref = hints.get("prefix_offsets_mm")
            if isinstance(pref, dict):      # {node name prefix: [x,y,z] mm}; the most specific (longest) prefix wins
                for n in nodes:
                    best = max((p_ for p_ in pref if n["name"].startswith(p_) and isinstance(pref[p_], (list, tuple)) and len(pref[p_]) == 3), key=len, default=None)
                    if best is not None:
                        out[n["name"]] = np.array(pref[best], float) * 0.001 * amount; used = True
            along = next((hints[k_] for k_ in hints if re.fullmatch(r"offsets?(_[xyz])?_mm", k_) and isinstance(hints[k_], dict)), None)
            if isinstance(along, dict):     # {node: mm along `axis`} (+ `hosts` {child: host}: children travel with their host)
                key_ = next(k_ for k_ in hints if hints[k_] is along)
                axis = hints.get("axis") or {"x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1]}.get(key_.split("_")[1] if key_.count("_") == 2 else "y")
                axis = np.array(axis, float); hosts = hints.get("hosts") if isinstance(hints.get("hosts"), dict) else {}
                for n in nodes:
                    nm = n["name"]; mm = along.get(nm, along.get(hosts.get(nm)))
                    if mm is None:
                        base_ = max((k_ for k_ in along if nm.startswith(k_)), key=len, default=None)
                        mm = along.get(base_) if base_ else None
                    if isinstance(mm, (int, float)):
                        out[nm] = axis * float(mm) * 0.001 * amount; used = True
            for key, off in hints.items():
                if not (isinstance(off, (list, tuple)) and len(off) == 3):
                    continue
                for n in nodes:
                    nm = n["name"]
                    if nm == key or ngroups.get(nm) == key or _rx_full(key, nm):
                        out[nm] = np.array(off, float) * amount; used = True
        if not used:
            for n in nodes:
                c = (np.array(n["bbox"][0]) + np.array(n["bbox"][1])) / 2
                out[n["name"]] = (c - ctr) * 0.6 * amount   # radial: every part moves away from the centre by 60% of its offset
    for pat, off in groups.items():
        off = _vec3(off, "explode.groups['%s']" % pat)
        hit = glb.match_nodes(meta, pat)
        if not hit:
            warnings.append({"code": "explode_no_match", "key": pat, "message": "explode group '%s' matches no node of %s" % (pat, os.path.basename(meta["file"])),
                             "did_you_mean": difflib.get_close_matches(pat, [n["name"] for n in nodes], n=4, cutoff=0.3)})
        for nm in hit:
            out[nm] = off * amount
    return out


def _rx_full(pat, s):
    try:
        return re.fullmatch(pat, s, re.I) is not None
    except re.error:
        return False


def _rx_search(pat, s):
    if pat == "*":
        return True
    try:
        return re.search(pat, s, re.I) is not None
    except re.error:
        return pat.lower() in s.lower()


def _section_plane(section, ctr, ext, metas, az_hint):
    """-> (normal np.array, point np.array) in world space, or None."""
    if not section:
        return None
    if isinstance(section, str):
        section = {"axis": section}
    if not isinstance(section, dict):
        raise SpecError("bad_value", "section must be an axis name or {axis, offset, normal, point}", got=section)
    for k in section:
        if k not in ("axis", "offset", "normal", "point", "cap"):
            raise unknown("section key", k, ["axis", "offset", "normal", "point", "cap"])
    axes = {"x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1], "-x": [-1, 0, 0], "-y": [0, -1, 0], "-z": [0, 0, -1]}
    if "normal" in section:
        n = _vec3(section["normal"], "section.normal")
    else:
        axis = str(section.get("axis", "auto")).lower().replace("+", "")
        if axis == "auto":
            optical = ""
            for m in metas:
                itf = (m.get("manifest") or {}).get("interface") or {}
                optical = optical or str(itf.get("optical_axis") or itf.get("lens_axis") or "")
            if optical[:1].upper() == "Y":
                cand = np.array([1.0, 0, 0])
            elif optical[:1].upper() == "X":
                cand = np.array([0, -1.0, 0])
            else:
                cand = np.array([0, -1.0, 0]) if ext[1] <= ext[0] else np.array([1.0, 0, 0])
            if az_hint is not None:   # face the camera
                a = math.radians(az_hint); dcam = np.array([math.sin(a), -math.cos(a), 0])
                if cand @ dcam < -0.2:
                    cand = -cand
            n = cand
        elif axis in axes:
            n = np.array(axes[axis], float)
        else:
            raise unknown("section axis", axis, list(axes) + ["auto"])
    n = n / max(np.linalg.norm(n), 1e-9)
    pt = _vec3(section["point"], "section.point") if "point" in section else ctr + n * float(section.get("offset", 0.0))
    return n, pt


def _azimuth(view, ext, section_n):
    az = view.get("azimuth", 35)
    off = float(view.get("azimuth_offset", 0) or 0)
    user = view.get("_user", ())
    if "azimuth" in user and "azimuth_offset" not in user:
        off = 0.0   # the shot's default offset belongs to the shot's default azimuth
    if isinstance(az, (int, float)):
        return float(az) + (off if "azimuth_offset" in user else 0.0)
    name = str(az).lower()
    broad = 0.0 if ext[1] <= ext[0] else 90.0
    table = {"front": 0.0, "right": 90.0, "back": 180.0, "left": -90.0, "broadside": broad, "broadside_back": broad + 180.0,
             "end": broad + 90.0, "end_back": broad - 90.0}
    if name == "section":
        if section_n is not None and abs(section_n[2]) < 0.9:
            return math.degrees(math.atan2(section_n[0], -section_n[1])) + off
        return 30.0 + off
    if name not in table:
        raise unknown("azimuth", az, S.AZIMUTH_NAMES, hint="(or give degrees: 0 = front, 90 = +X side)")
    return table[name] + off


_ALIAS_KEYS = {"camera": ("view", None), "model": ("subject", None), "models": ("subject", None), "file": ("subject", None), "glb": ("subject", None),
               "background": ("stage", None), "backdrop": ("stage", None), "floor": ("stage", None), "set": ("stage", None),
               "lights": ("lighting", None), "light": ("lighting", None), "rig": ("lighting", None), "env": ("environment", None), "hdri": ("environment", None),
               "material": ("materials", None), "grade": ("look", None), "tonemap": ("look", None), "effect": ("effects", None), "fx": ("effects", None),
               "resolution": ("size", None), "width": ("size", None), "height": ("size", None), "samples": ("quality", "spp"), "spp": ("quality", "spp"),
               "out": ("output", None), "image": ("output", None), "turntable": ("animation", "turntable"), "exposure": ("post", "exposure"),
               "intensity": ("lighting", "intensity"), "cutaway": ("section", None), "exploded": ("explode", None)}


def _misplaced_key(k):
    """-> (parent key, child key) when `k` is a nested key or a common alias written at the top level, else None."""
    if k in S.VIEW_KEYS:
        return ("view", k)
    if k in POST_KEYS:
        return ("post", k)
    if k in QUALITY_KEYS and k != "preset":
        return ("quality", k)
    if k in ("frames", "fps"):
        return ("animation", "turntable")
    return _ALIAS_KEYS.get(str(k).lower())


def _num(v):
    if isinstance(v, str):
        try:
            return float(v) if any(c in v for c in ".eE") else int(v)
        except ValueError:
            return v
    return v


def _coerce_numbers(spec, warnings):
    """numbers written as strings ("90", "0.5") are accepted with a warning instead of a confusing downstream error."""
    fixed = []
    view = spec.get("view")
    if isinstance(view, dict):
        for k in ("azimuth", "azimuth_offset", "elevation", "fill", "zoom", "focal_mm", "fstop", "roll"):
            if isinstance(view.get(k), str) and not isinstance(_num(view[k]), str):
                view[k] = _num(view[k]); fixed.append("view." + k)
        if isinstance(view.get("offset"), list):
            view["offset"] = [_num(x) for x in view["offset"]]
        az, el = view.get("azimuth"), view.get("elevation")
        for nm, a in (("azimuth", az), ("elevation", el)):
            if isinstance(a, float) and 0 < abs(a) <= 6.2832 and abs(a - round(a)) > 1e-9 and any(abs(abs(a) - r) < 0.012 for r in (0.5236, 0.7854, 1.0472, 1.5708, 2.3562, 3.1416, 4.7124, 6.2832)):
                warnings.append({"code": "angle_looks_like_radians", "severity": "warn", "message": "view.%s = %s is read as DEGREES; it looks like radians (%.0f deg)" % (nm, a, math.degrees(a)),
                                 "fix": {"view": {nm: round(math.degrees(a), 1)}}})
    if isinstance(spec.get("size"), list) and any(isinstance(x, str) for x in spec["size"]):
        spec["size"] = [_num(x) for x in spec["size"]]; fixed.append("size")
    for k in ("seed",):
        if isinstance(spec.get(k), str) and isinstance(_num(spec[k]), int):
            spec[k] = _num(spec[k]); fixed.append(k)
    for parent in ("post", "look", "lighting", "quality"):
        d = spec.get(parent)
        if isinstance(d, dict):
            for k, v in list(d.items()):
                if k not in ("name", "rig", "preset", "look", "tonemap", "denoise", "key_side", "background") and isinstance(v, str) and not isinstance(_num(v), str):
                    d[k] = _num(v); fixed.append("%s.%s" % (parent, k))
    if fixed:
        warnings.append({"code": "numbers_as_strings", "severity": "info", "message": "numeric strings converted to numbers: %s" % ", ".join(fixed),
                         "fix": "write numbers without quotes"})


def _check_types(spec):
    """wrong JSON types are reported with the KEY and the expected shape instead of a bare
    `ValueError: could not convert string to float`, and values that used to render silently wrong are rejected."""
    num = (int, float)

    def bad(key, expected, got):
        return SpecError("bad_value", "%s must be %s" % (key, expected), key=key, got=got if isinstance(got, (str, int, float, bool, type(None))) else json.dumps(got, default=str)[:80])

    def isnum(v):
        return isinstance(v, num) and not isinstance(v, bool) and v == v and abs(v) < 1e12
    shapes = {"subject": ((str, dict, list), "a GLB path, {\"file\": ...} or a list of them"), "shot": ((str,), "a shot name (`setpiece spec shots`)"),
              "stage": ((str, dict), "a stage name or {\"name\": ..., options}"), "set": ((str, dict), "a set name or {\"name\": ..., options}"),
              "environment": ((str, dict), "an environment name or a core env object"), "look": ((str, dict), "a look name or {\"name\": ..., post keys}"),
              "lighting": ((str, dict, list), "a rig name, {\"rig\": ..., options} or a list of core lights"), "effects": ((str, dict, list), "a list of {\"type\": name, ...options}"),
              "post": ((dict,), "an object of post keys, e.g. {\"exposure\": 0.3}"), "output": ((str,), "a PNG path"), "view": ((dict,), "an object of view keys"),
              "materials": ((dict, str), "an object {regex: preset}"), "auto_materials": ((bool,), "true or false"), "keep_aovs": ((bool,), "true or false")}
    for k, (types, expected) in shapes.items():
        v = spec.get(k)
        if v is not None and (not isinstance(v, types) or (isinstance(v, bool) and bool not in types)):
            raise bad(k, expected, v)
    if spec.get("output") == "":
        raise bad("output", "a non-empty PNG path", "")
    subj = spec.get("subject")
    for n_, s in enumerate(subj if isinstance(subj, list) else [subj]):
        if isinstance(s, dict):
            for k in ("position", "rotation"):
                if k in s and not (isinstance(s[k], list) and len(s[k]) == 3 and all(isnum(x) for x in s[k])):
                    raise bad("subject[%d].%s" % (n_, k), "[x, y, z] numbers", s[k])
            if "scale" in s and not (isnum(s["scale"]) and 1e-6 < s["scale"] < 1e6):
                raise bad("subject[%d].scale" % n_, "a positive number (1 = as modelled)", s["scale"])
        elif s is not None and not isinstance(s, str):
            raise bad("subject[%d]" % n_, "a GLB path or {\"file\": ...}", s)
    view = spec.get("view") or {}
    for k in ("elevation", "fill", "zoom", "focal_mm", "fstop", "roll", "azimuth_offset"):
        if k in view and not isnum(view[k]):
            raise bad("view." + k, "a number", view[k])
    if "fstop" in view and not 0.5 <= view["fstop"] <= 128:
        raise bad("view.fstop", "within 0.5..128", view["fstop"])
    for k in ("focus_on", "look_at"):
        if k in view and view[k] is not None and not (isinstance(view[k], str) or (isinstance(view[k], list) and len(view[k]) == 3 and all(isnum(x) for x in view[k]))):
            raise bad("view." + k, "a node regex or [x, y, z]", view[k])
    if "targets" in view and not (isinstance(view["targets"], (list, str)) and all(isinstance(t_, str) for t_ in (view["targets"] if isinstance(view["targets"], list) else [view["targets"]]))):
        raise bad("view.targets", "a list of node regexes", view["targets"])
    lg = spec.get("lighting")
    if isinstance(lg, dict) and "intensity" in lg and not isnum(lg["intensity"]):
        raise bad("lighting.intensity", "a number (1 = rig default)", lg["intensity"])
    if isinstance(lg, list) and not all(isinstance(l_, dict) for l_ in lg):   # [] is valid: environment light only
        raise bad("lighting", "a rig name or a list of core light objects (`setpiece spec core`; [] = environment light only)", lg)
    st = spec.get("stage")
    if isinstance(st, dict) and "color" in st and not (isinstance(st["color"], list) and len(st["color"]) == 3 and all(isnum(x) for x in st["color"])):
        raise bad("stage.color", "[r, g, b] numbers 0..1", st["color"])
    for parent in ("post", "look"):
        d = spec.get(parent)
        if isinstance(d, dict):
            for k, v in d.items():
                if k in ("lift", "gain", "split_shadows", "split_highlights"):
                    if not (isinstance(v, list) and len(v) == 3 and all(isnum(x) for x in v)):
                        raise bad("%s.%s" % (parent, k), "[r, g, b] numbers", v)
                elif k == "tonemap":
                    if v not in TONEMAPS:
                        raise unknown("tonemap", v, TONEMAPS)
                elif k not in ("name", "look", "preset") and isinstance(v, (str, dict)):
                    raise bad("%s.%s" % (parent, k), "a number", v)
    q = spec.get("quality")
    if isinstance(q, dict) and q.get("denoise") not in (None, "auto", "none", "oidn", "builtin"):
        raise unknown("denoise", q.get("denoise"), ["auto", "oidn", "builtin", "none"])
    qa_ = spec.get("qa")
    if isinstance(qa_, dict) and "rounds" in qa_ and not (isinstance(qa_["rounds"], int) and not isinstance(qa_["rounds"], bool) and 0 <= qa_["rounds"] <= 3):
        raise bad("qa.rounds", "an integer 0..3", qa_["rounds"])
    ex = spec.get("explode")
    if ex is not None and not (ex == "auto" or isinstance(ex, bool) or (isnum(ex) and ex >= 0) or isinstance(ex, dict)):
        raise bad("explode", "\"auto\", a number >= 0, or {amount, groups, auto}", ex)
    sec = spec.get("section")
    if sec is not None and not isinstance(sec, (str, dict, bool)):
        raise bad("section", "an axis name (\"x\", \"-y\", \"auto\") or {axis, offset, normal, point}", sec)
    if isinstance(sec, dict):
        if "offset" in sec and not isnum(sec["offset"]):
            raise bad("section.offset", "metres from the subject centre (a number)", sec["offset"])
        if "normal" in sec and not (isinstance(sec["normal"], list) and len(sec["normal"]) == 3 and all(isnum(x) for x in sec["normal"]) and any(abs(x) > 1e-9 for x in sec["normal"])):
            raise bad("section.normal", "a non-zero [x, y, z] vector", sec["normal"])
    tt = (spec.get("animation") or {}).get("turntable") if isinstance(spec.get("animation"), dict) else None
    if isinstance(tt, dict) and "frames" in tt and not (isinstance(tt["frames"], int) and tt["frames"] >= 2):
        raise bad("animation.turntable.frames", "an integer >= 2", tt["frames"])
    for e in (spec.get("effects") if isinstance(spec.get("effects"), list) else []):
        if isinstance(e, dict):
            for k in ("density", "amount", "size", "count", "spread"):
                if k in e and (isinstance(e[k], str) or (isnum(e[k]) and e[k] < 0)):
                    raise bad("effects[%s].%s" % (e.get("type", "?"), k), "a number >= 0", e[k])
        elif not isinstance(e, str):
            raise bad("effects[]", "an effect name or {\"type\": name, ...options}", e)


TONEMAPS = ["agx", "agx_punchy", "agx_golden", "aces", "filmic", "reinhard", "neutral", "linear"]


def _lay_flat_matrix(bbox):
    e = [bbox[1][k] - bbox[0][k] for k in range(3)]
    k = int(np.argmin(e))
    if k == 2 or e[k] > 0.92 * sorted(e)[1] and e[2] <= e[k] * 1.05:
        return np.eye(4)
    return _Rx(-90) if k == 1 else _Ry(-90)   # thin Y: top of the model ends up away from a camera on the -Y side (up in the picture)


def resolve(spec, base_dir=None, quality=None, out=None, sweep=False, do_prepass=True):
    """High-level spec -> {"core": core scene dict, "intent", "camera", "materials", "warnings", ...}."""
    warnings = []
    if not isinstance(spec, dict):
        raise SpecError("bad_scene_file", "scene must be an object")
    for k in spec:
        if k not in SCENE_KEYS and k != "subjects":
            home = _misplaced_key(k)   # a nested key written at the top level gets the exact place it belongs
            if home and home[1]:
                raise SpecError("misplaced_scene_key", "'%s' is not a top-level scene key: write it as \"%s\": {\"%s\": ...}" % (k, home[0], home[1]),
                                key=k, fix={home[0]: {home[1]: spec[k]}}, valid=list(SCENE_KEYS))
            if home:
                raise SpecError("unknown_scene_key", "unknown scene key '%s': the key for this is \"%s\" (see `setpiece spec scene`)" % (k, home[0]),
                                key=k, did_you_mean=[home[0]], fix="rename '%s' to '%s'" % (k, home[0]), valid=list(SCENE_KEYS))
            raise unknown("scene key", k, list(SCENE_KEYS), hint="Run `setpiece spec scene` for the full schema.")
    _coerce_numbers(spec, warnings)
    _check_types(spec)
    anim = spec.get("animation")
    if anim is not None:   # validate before anything is rendered
        if not isinstance(anim, dict):
            raise SpecError("bad_value", "animation must be an object like {\"turntable\": {\"frames\": 48, \"fps\": 24}}", got=anim)
        for k in anim:
            if k != "turntable":
                raise unknown("animation key", k, ["turntable"])
        if isinstance(anim.get("turntable"), dict):
            for k in anim["turntable"]:
                if k not in ("frames", "fps", "output", "quality"):
                    raise unknown("turntable key", k, ["frames", "fps", "output", "quality"])
    qa_opt = spec.get("qa", True)
    if isinstance(qa_opt, dict):
        for k in qa_opt:
            if k not in ("rounds", "autofix"):
                raise unknown("qa key", k, ["rounds", "autofix"])
    elif not isinstance(qa_opt, bool):
        raise SpecError("bad_value", "qa must be true, false or {\"rounds\": 0..3, \"autofix\": bool}", got=qa_opt)
    if not isinstance(spec.get("seed", 1), int):
        raise SpecError("bad_value", "seed must be an integer", got=spec.get("seed"))
    shot_name = spec.get("shot", "hero")
    if not isinstance(shot_name, str):
        raise SpecError("bad_value", "shot must be a preset name", got=shot_name, valid=S.names())
    if shot_name not in S.SHOTS:
        raise unknown("shot", shot_name, S.names(), hint="Run `setpiece spec shots`.")
    shot = S.SHOTS[shot_name]
    uview = spec.get("view") or {}
    if not isinstance(uview, dict):
        raise SpecError("bad_value", "view must be an object", valid=list(S.VIEW_KEYS))
    for k in uview:
        if k not in S.VIEW_KEYS:
            raise unknown("view key", k, list(S.VIEW_KEYS))
    view = dict(shot["view"]); view.update(uview); view["_user"] = tuple(uview.keys())
    if "fstop" in uview and "dof" not in uview:
        view.pop("dof", None)
    if view.get("dof") is not None and view["dof"] not in S.DOF_NAMES:
        raise unknown("dof", view["dof"], S.DOF_NAMES)
    q = _quality(spec, quality)
    W0, H0 = _size(spec, shot)
    W = max(16, int(round(W0 * q["scale"] / 2)) * 2); H = max(16, int(round(H0 * q["scale"] / 2)) * 2)
    aspect = W / H
    subjects = _norm_subjects(spec, base_dir)
    metas = [glb.load(s["path"]) for s in subjects]
    for s, m in zip(subjects, metas):
        if not m["nodes"]:
            raise SpecError("empty_model", "model has no mesh nodes: %s" % s["path"])

    # ---- placement
    explode = spec.get("explode", shot.get("explode"))
    section = spec.get("section", shot.get("section"))
    mats, offsets, node_pts = [], [], []
    hide_pats = spec.get("hide") or []
    if isinstance(hide_pats, str):
        hide_pats = [hide_pats]
    if not (isinstance(hide_pats, list) and all(isinstance(p_, str) for p_ in hide_pats)):
        raise SpecError("bad_value", "hide must be a list of node-name regexes, e.g. [\"^hood_\"]", key="hide", got=spec.get("hide"))
    hidden_nodes = []
    for s, m in zip(subjects, metas):
        sc_ = float(s.get("scale", 1.0))
        rot = s.get("rotation", [0, 0, 0])
        _vec3(rot, "subject.rotation")
        Mx = _Rz(rot[2]) @ _Ry(rot[1]) @ _Rx(rot[0])
        if s.get("lay_flat", shot.get("lay_flat", False)):
            Mx = Mx @ _lay_flat_matrix(m["bbox"])
        Sm = np.eye(4); Sm[0, 0] = Sm[1, 1] = Sm[2, 2] = sc_
        Mx = _T(_vec3(s.get("position", [0, 0, 0]), "subject.position")) @ Mx @ Sm
        offs = _explode_offsets(explode, m, warnings)
        pts = {}
        hid = set()   # "hide": [node regexes]
        for pat in hide_pats:
            hid.update(glb.match_nodes(m, pat))
        hidden_nodes.append(hid)
        for n in m["nodes"]:
            if n["name"] in hid:
                continue
            c = np.array(glb.corners(n["bbox"]), float) + offs.get(n["name"], 0.0)
            pts[n["name"]] = c
        if not pts:
            raise SpecError("nothing_visible", "\"hide\" hides every node of %s" % os.path.basename(s["path"]), key="hide", got=hide_pats)
        if s.get("on_floor") is True:   # individual drop
            zmin = min(float(_xf(Mx, p)[:, 2].min()) for p in pts.values())
            Mx = _T([0, 0, -zmin]) @ Mx
        mats.append(Mx); offsets.append(offs); node_pts.append(pts)
    if len(subjects) > 1:   # an explode group only has to match a node in ONE of the subjects
        miss = {}
        for w_ in warnings:
            if w_.get("code") == "explode_no_match":
                miss[w_.get("key")] = miss.get(w_.get("key"), 0) + 1
        warnings[:] = [w_ for w_ in warnings if not (w_.get("code") == "explode_no_match" and miss.get(w_.get("key"), 0) < len(subjects))]
        seen_ = set()
        for w_ in list(warnings):
            if w_.get("code") == "explode_no_match":
                if w_.get("key") in seen_:
                    warnings.remove(w_)
                else:
                    seen_.add(w_.get("key")); w_["message"] = "explode group '%s' matches no node of any subject" % w_.get("key")
    for pat in hide_pats:
        if not any(glb.match_nodes(m_, pat) for m_ in metas):
            warnings.append({"code": "hide_no_match", "severity": "warn", "message": "hide pattern '%s' matches no node" % pat,
                             "did_you_mean": difflib.get_close_matches(pat.strip("^$.*"), [n_["name"] for m_ in metas for n_ in m_["nodes"]], n=4, cutoff=0.3),
                             "fix": "node names: `setpiece info <model> --all`"})
    drop = [i for i, s in enumerate(subjects) if s.get("on_floor") is None]
    if drop:   # the group keeps its relative arrangement and rests on z = 0
        zmin = min(float(_xf(mats[i], p)[:, 2].min()) for i in drop for p in node_pts[i].values())
        for i in drop:
            mats[i] = _T([0, 0, -zmin]) @ mats[i]
    world = {}   # (subject index, node) -> 8 world points
    for i in range(len(subjects)):
        if subjects[i].get("hide"):
            continue
        for nm, p in node_pts[i].items():
            world[(i, nm)] = _xf(mats[i], p)
    if not world:
        raise SpecError("nothing_visible", "every subject is hidden")
    allp = np.concatenate(list(world.values()))
    lo, hi = allp.min(0), allp.max(0)
    ctr = (lo + hi) / 2; ext = hi - lo
    R = max(float(np.linalg.norm(ext)) / 2, 1e-5)
    floor_z = 0.0 if drop or any(s.get("on_floor") for s in subjects) else float(lo[2])

    # ---- section plane + view direction
    az_hint = float(view["azimuth"]) if isinstance(view.get("azimuth"), (int, float)) else None
    plane = _section_plane(section, ctr, ext, metas, az_hint)
    az = _azimuth(view, ext, plane[0] if plane else None)
    el = float(view.get("elevation", 18))
    if not -89.9 <= el <= 90:
        raise SpecError("bad_value", "view.elevation must be within -89..90 degrees (90 = straight down)", got=el)
    el = min(el, 89.99)
    fill = float(view.get("fill", 0.8))
    # Smoke columns, steam, fire and dust clouds stand ABOVE or BESIDE the subject, i.e. outside a frame that is fitted
    # tightly to it. Unless the caller set the framing, leave room for them.
    _fx = spec.get("effects")
    _fx = [_fx] if isinstance(_fx, (str, dict)) else (_fx if isinstance(_fx, list) else [])
    _local = sorted({str(e_.get("type") or e_.get("name") or "") if isinstance(e_, dict) else str(e_) for e_ in _fx} & LOCAL_EFFECTS)
    _user_view = spec.get("view") if isinstance(spec.get("view"), dict) else {}
    if _local and not any(k_ in _user_view for k_ in ("fill", "zoom", "look_at", "offset")) and not shot.get("grid") and shot_name not in ("macro", "detail_grid"):
        fill = round(fill * 0.62, 3)
        warnings.append({"code": "view_widened_for_effect", "severity": "info",
                         "message": "the view was widened (fill %.2f) so that %s, which stands above or beside the subject, is in frame" % (fill, ", ".join(_local)),
                         "fix": "set \"view\": {\"fill\": ...} to frame it yourself, or give the effect a \"source\" position"})
    if not 0.05 <= fill <= 1.5:
        raise SpecError("bad_value", "view.fill must be within 0.05..1.5 (0.8 = subject spans 80% of the frame)", got=fill)
    zoom = float(view.get("zoom", 1.0)) if ("zoom" in uview or not uview.get("look_at")) else 1.0
    focal = float(view.get("focal_mm", 85))
    if not 8 <= focal <= 1200:
        raise SpecError("bad_value", "view.focal_mm must be within 8..1200", got=focal)
    ortho = bool(view.get("ortho", False))
    sensor_h = 24.0 if W >= H else 36.0
    tan_y = sensor_h / 2 / focal; tan_x = tan_y * aspect
    bas = basis(az, el, float(view.get("roll", 0) or 0))
    offset = view.get("offset", [0, 0])
    if not (isinstance(offset, (list, tuple)) and len(offset) == 2):
        raise SpecError("bad_value", "view.offset must be [x, y] fractions of the frame", got=offset)

    def nodes_matching(pat):
        keys = []
        for (i, nm) in world:
            if nm in glb.match_nodes(metas[i], pat):
                keys.append((i, nm))
        return keys

    def all_node_names():
        return sorted({nm for (_, nm) in world})

    # framing target
    look_at = view.get("look_at")
    target_keys = None
    if isinstance(look_at, str):
        target_keys = nodes_matching(look_at)
        if not target_keys:
            raise unknown("look_at node", look_at, all_node_names(), hint="(view.look_at is a regex on node names)")
        frame_pts = np.concatenate([world[k] for k in target_keys])
    elif look_at is not None:
        p = _vec3(look_at, "view.look_at")
        r = 0.25 * R
        frame_pts = p + np.array([[sx * r, sy * r, sz * r] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)])
    else:
        frame_pts = allp
    if plane is not None:   # drop what the cut removes (exact for axis-aligned boxes; the pre-pass refines)
        n, pt = plane
        dn = (frame_pts - pt) @ n
        frame_pts = frame_pts - np.outer(np.maximum(dn, 0), n)
    use_sweep = sweep or bool(shot.get("sweep") and spec.get("animation"))
    if use_sweep:
        rel = frame_pts - ctr
        frame_pts = np.concatenate([rel @ _Rz(a)[:3, :3].T + ctr for a in range(0, 360, 15)])
    cam = fit_camera(frame_pts, bas, tan_x, tan_y, fill * zoom, offset, ortho)
    stage_pre = spec.get("stage", shot.get("stage", "seamless_grey"))
    stage_pre = stage_pre.get("name") if isinstance(stage_pre, dict) else stage_pre
    if spec.get("set") is not None:   # a built set replaces the stage (supports are plinths, benches...)
        stage_pre = "none"
    if stage_pre not in ("none", "transparent") and el < 12:   # keep the camera above the floor
        el0 = el
        while float(cam["pos"][2]) < floor_z + 0.04 * R and el < 12:
            el += 1.0
            bas = basis(az, el, float(view.get("roll", 0) or 0))
            cam = fit_camera(frame_pts, bas, tan_x, tan_y, fill * zoom, offset, ortho)
        if el != el0:
            warnings.append({"code": "camera_raised", "severity": "info", "message": "elevation raised from %g to %g degrees so the camera stays above the stage floor" % (el0, el),
                             "fix": {"stage": "none", "note": "or raise the subject with position [0,0,z] and on_floor false"}})

    # ---- core models
    models = []
    for i, (s, m) in enumerate(zip(subjects, metas)):
        if s.get("hide"):
            continue
        entry = {"file": s["path"], "transform": _flat(mats[i])}
        nd = {}
        for nm, off in offsets[i].items():
            if float(np.abs(off).max()) > 0:
                nd[nm] = {"transform": _flat(_T(off))}
        for nm in hidden_nodes[i]:
            nd.setdefault(nm, {})["hide"] = True
        if nd:
            entry["nodes"] = nd
        entry["_index"] = i
        models.append(entry)
    clip = {"point": _v(plane[1]), "normal": _v(plane[0])} if plane else None

    # ---- pre-pass: exact silhouette fit + focus depths
    fit_pts = frame_pts
    pre = None; depth_pts = None; focus_pts = None; pre_s = 0.0
    want_dof = (view.get("fstop") or view.get("dof", "deep") != "deep") and not ortho
    need_pre = do_prepass and view.get("prepass", True) is not False and not use_sweep and not os.environ.get("SETPIECE_NO_PREPASS")
    if need_pre:
        pm = [{k: v for k, v in e.items() if k != "_index"} for e in models]
        pre_fill = min(fill * zoom, 0.86)
        cam0 = fit_camera(frame_pts, bas, tan_x, tan_y, pre_fill, (0, 0), ortho) if (fill * zoom > 0.9 or offset != [0, 0]) else cam
        pre = prepass(pm, clip, cam0, focal, sensor_h, ortho, aspect, tan_x, tan_y)
        if pre is None:
            warnings.append({"code": "prepass_failed", "message": "silhouette pre-pass failed; framing uses bounding boxes (slightly loose)"})
        else:
            pre_s = pre["seconds"]
            names = pre["names"]; objid = pre["objid"]

            def mask_for(keys):
                if keys is None:
                    return objid >= 0
                want = {nm for (_, nm) in keys}
                ids = [j for j, nmj in enumerate(names) if nmj.split("#")[0] in want]
                return np.isin(objid, ids)
            tmask = mask_for(target_keys) if not (look_at is not None and target_keys is None) else None
            if tmask is not None:
                bp = mask_points(pre, tmask, cam0, tan_x, tan_y, ortho, True)
                if bp is not None and len(bp) >= 8:
                    cam = fit_camera(bp, bas, tan_x, tan_y, fill * zoom, offset, ortho)
                    fit_pts = bp
                elif target_keys is None:
                    warnings.append({"code": "subject_invisible", "message": "the pre-pass saw no subject pixel from this view (hidden, clipped away by the section, or degenerate geometry)",
                                     "fix": {"section": "check axis / offset", "view": "try another azimuth"}})
                elif target_keys:
                    warnings.append({"code": "target_hidden", "message": "look_at target '%s' is not visible from this view (occluded); framing uses its bounding box" % look_at,
                                     "fix": {"view.azimuth": "try the opposite side", "explode": "auto"}})
            depth_pts = mask_points(pre, objid >= 0, cam0, tan_x, tan_y, ortho, False)
            fo = view.get("focus_on")
            if isinstance(fo, str):
                fk = nodes_matching(fo)
                if not fk:
                    raise unknown("focus_on node", fo, all_node_names(), hint="(view.focus_on is a regex on node names or [x,y,z])")
                focus_pts = mask_points(pre, mask_for(fk), cam0, tan_x, tan_y, ortho, False)
                if focus_pts is None:
                    warnings.append({"code": "focus_target_hidden", "message": "focus_on target '%s' is not visible from this view; focusing on its bounding box" % fo})
                    focus_pts = np.concatenate([world[k] for k in fk])
            elif target_keys and tmask is not None:
                focus_pts = mask_points(pre, tmask, cam0, tan_x, tan_y, ortho, False)
    fo = view.get("focus_on")
    if isinstance(fo, str) and focus_pts is None:
        fk = nodes_matching(fo)
        if not fk:
            raise unknown("focus_on node", fo, all_node_names(), hint="(view.focus_on is a regex on node names or [x,y,z])")
        focus_pts = np.concatenate([world[k] for k in fk])
    if depth_pts is None:
        depth_pts = frame_pts

    # ---- lens: focus + aperture
    ccam = _core_camera(cam, focal, sensor_h, ortho)
    zs = (depth_pts - cam["pos"]) @ cam["fwd"]
    zs = zs[zs > 1e-6] if (zs > 1e-6).any() else np.array([cam["dist"]])
    z_near, z_far = float(np.percentile(zs, 2)), float(np.percentile(zs, 98))
    dof_info = {"mode": "deep"}
    if want_dof:
        mode = view.get("dof") or "natural"
        if isinstance(fo, (list, tuple)):
            z_focus = float((_vec3(fo, "view.focus_on") - cam["pos"]) @ cam["fwd"])
        elif focus_pts is not None:
            zf = (focus_pts - cam["pos"]) @ cam["fwd"]
            z_focus = float(np.percentile(zf, 8 if pre is not None else 30))
        else:
            z_focus = z_near + (0.25 if mode == "shallow" else 0.38) * (z_far - z_near)
        z_focus = max(z_focus, 1e-4)
        f_m = focal / 1000.0
        sensor_w = sensor_h * aspect / 1000.0

        def blur_frac(z, N):   # blur circle diameter as a fraction of the frame width
            return abs(f_m * f_m * (z - z_focus) / (N * z * max(z_focus - f_m, 1e-6))) / sensor_w
        if view.get("fstop"):
            N = float(view["fstop"])
            if not 0.5 <= N <= 128:
                raise SpecError("bad_value", "view.fstop must be within 0.5..128", got=N)
        else:
            target = 0.0028 if mode == "natural" else 0.02
            N = max(blur_frac(z_near, 1.0), blur_frac(z_far, 1.0)) / target
            N = min(max(N, 4.0 if mode == "natural" else 1.4), 64.0)
            N = min([1.4, 2, 2.8, 4, 5.6, 8, 11, 16, 22, 32, 45, 64], key=lambda s_: abs(math.log(s_ / N)))
        ccam["fstop"] = N; ccam["focus_dist"] = round(z_focus, 6); ccam["blades"] = 9
        worst = max(blur_frac(z_near, N), blur_frac(z_far, N))
        dof_info = {"mode": mode if not view.get("fstop") else "manual", "fstop": N, "focus_dist": round(z_focus, 5),
                    "max_subject_blur_px": round(worst * W, 1)}
        if view.get("fstop") and worst > 0.02 and view.get("dof") != "shallow":
            warnings.append({"code": "shallow_dof", "message": "f/%g blurs parts of the subject by up to %.0f px (subject depth %.3f m at %.2f m)" % (N, worst * W, z_far - z_near, z_focus),
                             "fix": {"view.dof": "natural"}})

    # ---- stage
    stage = spec.get("stage", shot.get("stage", "seamless_grey"))
    set_spec = spec.get("set")   # setpiece.sets builds a complete 3D environment around the subject; it replaces the stage
    if set_spec is not None:
        stage = "none"
    sopts = {}
    if isinstance(stage, dict):
        sopts = {k: v for k, v in stage.items() if k not in ("name", "stage")}
        stage = stage.get("name", stage.get("stage", shot.get("stage", "seamless_grey")))
    if stage not in ST.STAGES:
        m_ = re.fullmatch(r"seamless_(.+)", str(stage))
        raise unknown("stage", stage, ST.names(), hint="Seamless colours: %s; or {\"name\": \"seamless_grey\", \"color\": [r,g,b]}." % ", ".join(ST.SEAMLESS_COLOURS) if m_ else "Run `setpiece spec stages`.")
    for k in sopts:
        if k not in ST.STAGES[stage]["options"]:
            raise unknown("stage option", k, ST.STAGES[stage]["options"], hint="(stage '%s')" % stage)
    sctx = {"center": [float(ctr[0]), float(ctr[1]), float(ctr[2])], "floor_z": floor_z, "radius": R, "yaw": az, "cam_dist": float(cam["dist"]),
            "tan_x": tan_x, "footprint": (float(ext[0]), float(ext[1]))}
    st = ST.build(stage, sctx, sopts)
    primitives = list(st["primitives"]); core_mats = {m_["name"]: m_ for m_ in st["materials"]}
    background = st.get("background")
    if plane is not None and primitives:
        # the core spares materials flagged "no_clip" from the section plane, so the stage (floor, sweep, backdrop)
        # stays whole and the cut subject keeps its contact shadow (it used to be dropped: warning section_no_floor)
        for m_ in core_mats.values():
            m_["no_clip"] = True

    # ---- set
    set_out = None
    if set_spec is not None:
        from . import sets as SETS_
        set_name = set_spec.get("name") if isinstance(set_spec, dict) else set_spec
        set_opts = {k: v for k, v in set_spec.items() if k not in ("name", "lights", "materials")} if isinstance(set_spec, dict) else {}
        valid_sets = sorted(set(SETS_.SETS) | set(SETS_.ALIASES))
        if not isinstance(set_name, str) or set_name not in valid_sets:
            raise unknown("set", set_name, valid_sets, hint="Run `setpiece spec sets`.")
        for k in set_opts:
            if k not in SETS_.options_for(set_name):
                raise unknown("set option", k, list(SETS_.options_for(set_name)), hint="(set '%s')" % set_name)
        set_opts.setdefault("subject_size", [float(ext[0]), float(ext[1]), float(ext[2])])
        set_opts.setdefault("camera_distance", float(cam["dist"]))
        set_opts.setdefault("subject_files", [(e_["file"], e_.get("transform")) for e_ in models if os.path.getsize(e_["file"]) < 40e6])
        set_out = SETS_.build_set(set_name, [float(ctr[0]), float(ctr[1]), float(ctr[2])], R, floor_z,
                                  view_dir=[-float(bas[0][0]), -float(bas[0][1]), -float(bas[0][2])], seed=int(spec.get("seed", 1)), **set_opts)
        for m_ in SETS_.resolve_materials(set_out["materials"]):
            core_mats[m_["name"]] = m_
        for k, v in ((set_spec.get("materials") or {}) if isinstance(set_spec, dict) else {}).items():   # {"set_plinth_stone": "marble_nero"}
            set_mats = [m_["name"] for m_ in set_out["materials"]]
            if k not in set_mats:
                raise unknown("set material", k, set_mats, hint="(materials of set '%s')" % set_name)
            try:
                core_mats[k] = dict(M.params_for(v)[1], name=k)
            except KeyError as e_:
                raise SpecError("unknown_material", "unknown material preset '%s' (set material '%s')" % (e_.args[0], k), key=e_.args[0], did_you_mean=M.suggest(e_.args[0]))
        primitives = primitives + list(set_out["primitives"])
        for w_ in set_out["warnings"]:
            warnings.append({"code": "set_warning", "message": w_})
        ch_ = set_out["camera_hints"]
        if float(cam["dist"]) > float(ch_.get("max_distance", 1e9)) * 1.02:
            warnings.append({"code": "set_camera_far", "message": "camera is %.2f m from the subject; the set '%s' is built for at most %.2f m: the camera may sit beyond the floor or see past the walls" % (cam["dist"], set_name, ch_["max_distance"]),
                             "fix": {"view.focal_mm": "shorter lens", "view.fill": "larger"}})
        if ch_["azimuth"] != [-180, 180] and not (ch_["azimuth"][0] - 1 <= ((az - set_out["yaw"] + 180) % 360 - 180) + set_out["yaw"] <= ch_["azimuth"][1] + 1):
            warnings.append({"code": "set_camera_outside_safe_zone", "message": "camera azimuth %.0f is outside the set's safe range %s: walls or props may hide the subject" % (az, ch_["azimuth"]),
                             "fix": {"view.azimuth": ch_.get("best", {}).get("azimuth", 0)}})

    # ---- lighting + environment
    view_dir = bas[0]   # setpiece.rigs contract: unit vector from the subject toward the camera
    lighting = spec.get("lighting")
    shot_rig = shot.get("lighting", "three_point")
    if isinstance(shot_rig, (list, tuple)):   # shot presets list candidates: first rig that exists wins
        known_rigs = rig_names()
        shot_rig = next((n_ for n_ in shot_rig if n_ in known_rigs), "three_point")
    if lighting is None:
        lighting = shot_rig
    elif isinstance(lighting, dict) and not any(k in lighting for k in ("rig", "name", "lights")):
        lighting = dict(lighting, rig=shot_rig)
    add_lights = []   # {"rig": "softbox_key", "add": [core lights]} = the rig plus extra lights
    if isinstance(lighting, dict) and "add" in lighting:
        add_lights = lighting["add"] if isinstance(lighting["add"], list) else [lighting["add"]]
        if not all(isinstance(l_, dict) and l_.get("type") for l_ in add_lights):
            raise SpecError("bad_value", "lighting.add must be a list of core lights, e.g. [{\"type\": \"spot\", \"pos\": [x,y,z], \"target\": [x,y,z], \"cone\": 30, \"power\": 50}]",
                            key="lighting.add", got=lighting["add"], fix="light types and keys: `setpiece spec core`")
        lighting = {k_: v_ for k_, v_ in lighting.items() if k_ != "add"}
    lights, rig_env, rig_used = _lights(lighting, ctr, R, az, el, view_dir, cam, floor_z, warnings)
    lights = list(lights) + [dict(l_) for l_ in add_lights]
    if set_out is not None and not (isinstance(set_spec, dict) and set_spec.get("lights") is False):   # practical lights of the set
        if spec.get("lighting") is None:
            lights, rig_used = list(set_out["lights"]), "set:" + set_out["name"]
        else:
            lights = list(lights) + list(set_out["lights"])
    environment = spec.get("environment", shot.get("environment"))
    env = _environment(environment, rig_env, warnings)
    if isinstance(environment, str) and env.get("type") not in ("color", "gradient"):
        env["rotation"] = round(float(env.get("rotation", 0) or 0) + az, 3)   # named environments turn with the camera
    if background is not None and not (isinstance(spec.get("environment"), dict) and "background" in spec["environment"]):
        env = dict(env); env["background"] = background

    if set_out is not None and spec.get("environment") is None:   # the set brings its own environment
        env = dict(set_out["env"])

    # ---- materials
    mat_report, has_glass, hint_depth = _materials(spec, subjects, metas, models, core_mats, warnings)
    section_report = None
    if clip:   # scene-wide cap material so a section reads as a section (glass keeps its own material)
        cap = section.get("cap", "auto") if isinstance(section, dict) else "auto"
        cap_label = None
        if cap in (True, "auto", "default"):
            cap_params, cap_label = {"base": [0.74, 0.73, 0.70], "metallic": 0.0, "roughness": 0.55, "specular": 0.5}, "auto (light neutral matte)"
        elif cap not in (False, None, "none", "material", "off"):
            try:
                cap_label, cap_params, _h = M.params_for(cap)
            except KeyError as e_:
                raise SpecError("unknown_material", "unknown material preset '%s' (section.cap)" % e_.args[0], key=e_.args[0], did_you_mean=M.suggest(e_.args[0]),
                                fix="section.cap takes a preset name, {preset, override}, an inline material, \"auto\" or false (caps show the cut solid's own material)")
            except TypeError:
                raise SpecError("bad_value", "section.cap must be a preset name, {\"preset\": ...}, an inline material, \"auto\" or false", key="section.cap", got=str(cap)[:80])
        if cap_label:
            core_mats["section_cap"] = dict(cap_params, name="section_cap")
            clip["cap_material"] = "section_cap"
        section_report = {"normal": clip["normal"], "point": clip["point"], "cap": cap_label or "material of the cut solid",
                          "adjust": "\"section\": {\"axis\": \"x|y|z|-x|-y|-z\", \"offset\": metres, \"cap\": preset | false}"}
    if set_out is not None and set_out["camera_hints"].get("glass"):
        has_glass = True

    # ---- effects
    out_path = out or spec.get("output")
    if not out_path:
        stem = os.path.splitext(os.path.basename(subjects[0]["path"]))[0]
        out_path = os.path.join("out", "%s_%s.png" % (stem, shot_name))
    out_path = os.path.abspath(out_path)
    if not out_path.lower().endswith(".png"):
        out_path += ".png"
    stem_path = out_path[:-4]
    extra = _effects(spec.get("effects"), ctr, R, stem_path + ".fx", int(spec.get("seed", 1)), warnings, floor_z, ext)

    # ---- look / post
    post = _post(spec, shot, warnings)

    # ---- render settings
    rs = {"width": W, "height": H, "spp": int(q["spp"]), "min_spp": int(q.get("min_spp", 4)), "adaptive": q.get("adaptive", 0.03),
          "max_depth": int(q["max_depth"]), "transmission_depth": int(q.get("transmission_depth", 24)), "clamp": q.get("clamp", 8.0),
          "seed": int(spec.get("seed", 1)), "threads": int(q.get("threads", core.threads())), "denoise": q.get("denoise", "auto"),
          "transparent_bg": bool(st.get("transparent", False))}
    if q.get("time_limit"):
        rs["time_limit"] = q["time_limit"]
    if has_glass:
        rs["max_depth"] = max(rs["max_depth"], 8); rs["transmission_depth"] = max(rs["transmission_depth"], 24)
    if hint_depth:
        rs["max_depth"] = max(rs["max_depth"], min(int(hint_depth), 16))
    for e in models:
        e.pop("_index", None)
    core_scene = {"render": rs, "camera": ccam, "materials": list(core_mats.values()) + extra["materials"],
                  "models": models + (list(set_out["models"]) if set_out is not None else []),
                  "primitives": primitives, "lights": lights + extra["lights"], "env": env, "post": post,
                  "output": {"image": out_path, "prefix": stem_path, "stats": out_path + ".stats.json"}}
    if clip:
        core_scene["clip_plane"] = clip
    if extra["volumes"]:
        core_scene["volumes"] = extra["volumes"]
    if extra["particles"]:
        core_scene["particles"] = extra["particles"]
    if extra["textures"]:
        core_scene["textures"] = extra["textures"]

    x0, x1, y0, y1 = project_bounds(fit_pts, cam, tan_x, tan_y, ortho)
    must_see = [look_at] if isinstance(look_at, str) else []
    iview = {k: v for k, v in view.items() if k not in ("_user", "azimuth_offset")}
    if not isinstance(iview.get("azimuth"), (int, float)):
        iview["azimuth_name"] = iview.get("azimuth")
    iview["azimuth"] = round(az, 3); iview["elevation"] = round(el, 3)
    is_macro = bool(look_at is not None or zoom > 1.01 or shot_name in ("macro", "detail_grid"))
    look_name = spec.get("look", shot_look(shot))
    look_name = str(look_name.get("name", shot_look(shot))) if isinstance(look_name, dict) else str(look_name)
    mood = "neutral"
    if stage in ("seamless_black", "seamless_charcoal", "gloss_black", "mirror_floor", "bench_dark") or re.search(r"mood|noir|low_key|dark|glamour", look_name):
        mood = "low_key"
    elif stage in ("seamless_white", "infinite_white", "seamless_cream") or re.search(r"catalog|high_key|bright", look_name):
        mood = "high_key"
    intent = {"view": None if (is_macro or list(offset) != [0, 0]) else iview, "must_see": must_see, "macro": is_macro, "mood": mood, "focus_on": view.get("focus_on"), "fill": fill, "shot": shot_name,
              "stage": stage, "section": bool(plane), "explode": bool(explode)}
    # say what is INTENDED so QA/autofix do not "repair" a warm rig, a graded look, sparks or a cut-out background
    try:
        all_l = [l for l in list(lights) + list(extra["lights"]) if isinstance(l, dict)]
        tinted = any(isinstance(l.get("color"), list) and len(l["color"]) == 3 and max(l["color"]) > 1.6 * max(min(l["color"]), 1e-6) for l in all_l)
        graded = abs(float(post.get("temperature", 0) or 0)) > 0.1 or abs(float(post.get("tint", 0) or 0)) > 0.1 or bool(re.search(r"warm|golden|night|teal|cool|vintage|museum|neon|sunset|noir|bleach", look_name))
        env_name = spec.get("environment") if isinstance(spec.get("environment"), str) else ""
        fx_types = [str(e.get("type", "")) if isinstance(e, dict) else str(e) for e in (spec.get("effects") if isinstance(spec.get("effects"), list) else [spec.get("effects")] if spec.get("effects") else [])]
        emissive = any(re.search(r"spark|ember|fire|bokeh|neon|molten|glow|confetti|bubbles|snow|rain|drizzle|dust_motes|petals|leaves", t_) for t_ in fx_types)
        hot_fx = any(re.search(r"spark|ember|fire|molten|glow|neon|underwater|dust_cloud|sand", t_) for t_ in fx_types)   # effects that tint the light
        policy = {"quality": q["name"], "cast_intended": bool(tinted or graded or hot_fx or re.search(r"sky|overcast|golden|sunset|night|moon|workshop|museum|room|window", env_name or "")),
                  "specks_intended": bool(emissive), "transparent": bool(st.get("transparent", False)), "volumes": bool(extra["volumes"]),
                  "keep_aovs": bool(spec.get("keep_aovs")), "mood": mood, "spp": int(q["spp"]), "time_limit": q.get("time_limit"), "macro": bool(is_macro)}
        if policy["cast_intended"]:
            intent["shot"] = shot_name + " colour-cast-intended"
        intent["policy"] = policy
    except Exception:
        intent["policy"] = {"quality": q["name"]}
    if target_keys:
        intent["subject_nodes"] = ["^(%s)(#\\d+)?$" % "|".join(sorted({re.escape(nm) for (_, nm) in target_keys}))]
    if stage in ("seamless_white", "infinite_white"):
        intent["background"] = "light"
    elif stage in ("seamless_black", "gloss_black", "mirror_floor"):
        intent["background"] = "dark"
    cam_report = {"azimuth": round(az, 2), "elevation": round(el, 2), "focal_mm": focal, "distance": round(float(cam["dist"]), 4),
                  "pos": _v(cam["pos"]), "target": _v(cam["target"]), "ortho": ortho, "dof": dof_info,
                  "framed_bounds_ndc": [round(x0, 3), round(x1, 3), round(y0, 3), round(y1, 3)], "fit": "silhouette" if fit_pts is not frame_pts else "bbox"}
    return {"core": core_scene, "intent": intent, "camera": cam_report, "materials": mat_report, "warnings": warnings, "shot": shot_name,
            "stage": stage, "lighting": rig_used, "quality": q, "output": out_path, "prefix": stem_path, "size": [W, H],
            "subject": {"center": _v(ctr), "size": _v(ext), "radius": round(R, 5), "floor_z": floor_z, "files": [s["path"] for s in subjects]},
            "prepass_seconds": round(pre_s, 2), "_mats": [mats[i] for i in range(len(subjects)) if not subjects[i].get("hide")], "_ctr": ctr,
            "section": section_report}


def _near(name, pool, kind, warnings):
    """obvious typos of a preset name ('product_drak', 'filmic-warm', 'Hero') are corrected with a warning instead of
    silently falling back to a different preset. -> the corrected name or None."""
    if not isinstance(name, str):
        return None
    pool = [str(p_) for p_ in pool]
    norm = re.sub(r"[\s\-]+", "_", name.strip().lower())
    hit = norm if norm in pool else None
    if hit is None:
        close = difflib.get_close_matches(norm, pool, n=2, cutoff=0.84)
        if close and (len(close) == 1 or difflib.SequenceMatcher(None, norm, close[0]).ratio() > difflib.SequenceMatcher(None, norm, close[1]).ratio() + 0.03):
            hit = close[0]
    if hit is not None and hit != name:
        warnings.append({"code": "name_corrected", "severity": "warn", "message": "%s '%s' does not exist; used the closest match '%s'" % (kind, name, hit),
                         "fix": "write '%s'" % hit})
    return hit


def _lights(lighting, ctr, R, az, el, view_dir, cam, floor_z, warnings):
    """-> (core lights, env suggestion or None, name used)"""
    if isinstance(lighting, list):
        return lighting, None, "explicit"
    opts = {}
    if isinstance(lighting, dict):
        if isinstance(lighting.get("lights"), list):
            return lighting["lights"], lighting.get("env"), "explicit"
        opts = {k: v for k, v in lighting.items() if k not in ("rig", "name")}
        name = lighting.get("rig", lighting.get("name", "three_point"))
    else:
        name = str(lighting)
    intensity = float(opts.pop("intensity", 1.0))
    if not 0 < intensity <= 100:
        raise SpecError("bad_value", "lighting.intensity must be within 0..100 (1 = rig default)", got=intensity)
    rigs = _try_import("rigs")
    known = rig_names()
    if name not in known and name not in BUILTIN_RIGS:
        name = _near(name, sorted(set(known) | set(BUILTIN_RIGS)), "lighting rig", warnings) or name
    if rigs is not None and hasattr(rigs, "build_rig"):
        ext_names = rig_names(external_only=True)
        if name in ext_names or (name not in BUILTIN_RIGS and not ext_names):
            try:
                native = "intensity" in inspect.signature(rigs.build_rig).parameters
                named = dict(opts)
                if native:
                    named["intensity"] = intensity
                res = rigs.build_rig(name, _v(ctr), float(R), _v(view_dir), **named)
                env = None
                if isinstance(res, dict):
                    lights = res.get("lights", []); env = res.get("env") or res.get("environment")
                    for w_ in res.get("warnings", []) or []:
                        warnings.append({"code": "rig_warning", "message": str(w_)})
                elif isinstance(res, tuple):
                    lights = res[0]; env = res[1] if len(res) > 1 else None
                else:
                    lights = res
                lights = [dict(l) for l in lights]
                if intensity != 1.0 and not native:
                    for l in lights:
                        for k in ("power", "irradiance"):
                            if k in l:
                                l[k] = l[k] * intensity
                if lights:
                    return lights, env, name
            except SpecError:
                raise
            except TypeError as e:
                raise SpecError("bad_lighting_option", "lighting rig '%s' rejected the options %s: %s" % (name, sorted(opts), e),
                                fix="options common to all rigs: intensity, key_side, warmth, contrast, rim, env_strength, background; see `setpiece spec lighting`")
            except Exception as e:
                warnings.append({"code": "rig_failed", "message": "setpiece.rigs.build_rig('%s') failed: %s; using the built-in rig" % (name, e)})
    if name not in BUILTIN_RIGS:
        close = difflib.get_close_matches(name, list(known), n=3, cutoff=0.4)
        warnings.append({"code": "unknown_rig", "severity": "warn", "message": "lighting rig '%s' is not available; used built-in 'three_point'" % name,
                         "did_you_mean": close, "valid": sorted(known), "fix": "pick a name from `valid` (see `setpiece spec lighting`)"})
        use = "three_point"
    else:
        use = name
    lights, envs = _builtin_rig(use, ctr, R, az, intensity, opts.get("key_side"))
    return lights, {"type": "gradient", "top": [0.9, 0.92, 1.0], "bottom": [0.25, 0.25, 0.27], "strength": envs}, use + " (built-in)"


def _environment(environment, rig_env, warnings):
    if isinstance(environment, dict):
        return dict(environment)
    if environment is None:
        if isinstance(rig_env, dict):
            return dict(rig_env)
        if isinstance(rig_env, str):
            environment = rig_env
        else:
            return dict(BUILTIN_ENVS["soft_studio"]["env"])
    lib = env_library()
    if environment not in lib:
        environment = _near(environment, sorted(lib), "environment", warnings) or environment
    if environment in lib:
        return dict(lib[environment]["env"])
    close = difflib.get_close_matches(str(environment), list(lib), n=3, cutoff=0.4)
    warnings.append({"code": "unknown_environment", "severity": "warn", "message": "environment '%s' is not available; used 'soft_studio'" % environment, "did_you_mean": close, "valid": sorted(lib),
                     "fix": "pick a name from `valid` (see `setpiece spec environments`)"})
    return dict(BUILTIN_ENVS["soft_studio"]["env"])


def shot_look(shot, lib=None):
    """A shot's default look: the first candidate that exists in the look library."""
    lk = shot.get("look", "neutral")
    if isinstance(lk, (list, tuple)):
        lib = lib or look_library()
        lk = next((n_ for n_ in lk if n_ in lib), "neutral")
    return lk


def post_keys(lib=None):
    keys = list(POST_KEYS)
    for e in (lib or look_library()).values():
        for k in e.get("post", {}):
            if k not in keys:
                keys.append(k)
    return keys


def _post(spec, shot, warnings):
    lib = look_library()
    look = spec.get("look", shot_look(shot, lib))
    over = {}
    if isinstance(look, dict):
        over = {k: v for k, v in look.items() if k not in ("name", "look", "preset")}
        look = look.get("name", look.get("look", look.get("preset", shot_look(shot, lib))))
    if look not in lib:
        look = _near(look, sorted(lib), "look", warnings) or look
    if look in lib:
        post = dict(lib[look]["post"])
    else:
        close = difflib.get_close_matches(str(look), list(lib), n=3, cutoff=0.4)
        warnings.append({"code": "unknown_look", "severity": "warn", "message": "look '%s' is not available; used 'neutral'" % look, "did_you_mean": close, "valid": sorted(lib),
                         "fix": "pick a name from `valid` (see `setpiece spec looks`)"})
        post = dict(BUILTIN_LOOKS["neutral"]["post"])
    over.update(spec.get("post") or {})
    valid_post = post_keys(lib)
    for k, v in over.items():
        if k not in valid_post:
            raise unknown("post key", k, valid_post)
        if k == "exposure" and isinstance(v, str):
            v = float(v)
        post[k] = v
    return post


def _materials(spec, subjects, metas, models, core_mats, warnings):
    rules = spec.get("materials") or {}
    if isinstance(rules, str):
        if rules in ("auto", ""):
            rules = {}
        elif rules in ("none", "glb"):
            rules = {}; spec = dict(spec, auto_materials=False)
        else:
            rules = {"*": rules}
    if not isinstance(rules, dict):
        raise SpecError("bad_value", "materials must be an object {pattern: preset}", got=rules)
    auto = spec.get("auto_materials", True)
    counter = [0]
    hint_depth = 0
    has_glass = False
    report = {"assigned": {}, "unmatched": [], "library_size": len(M.library())}

    def emit(value, how):
        nonlocal hint_depth, has_glass
        try:
            label, params, hints = M.params_for(value)
        except KeyError as e:
            name = e.args[0]
            raise SpecError("unknown_material", "unknown material preset '%s'" % name, key=name, did_you_mean=M.suggest(name),
                            fix="run `setpiece materials <word>` to search the library (%d presets)" % len(M.library()))
        except TypeError as e:
            raise SpecError("bad_value", str(e))
        for k in params:
            if k not in M._MATERIAL_KEYS:
                raise unknown("material key", k, M._MATERIAL_KEYS)
        if label == "inline" or label.endswith("+override"):
            counter[0] += 1
            name = "%s_%d" % (label.replace("+override", "_ov"), counter[0])
        else:
            name = label
        params = dict(params); params["name"] = name
        core_mats[name] = params
        if float(params.get("transmission", 0) or 0) > 0:
            has_glass = True
        if isinstance(hints, dict):
            hint_depth = max(hint_depth, int(hints.get("min_depth", hints.get("max_depth", hints.get("min_max_depth", 0))) or 0))
        return name, label

    for k_, v_ in rules.items():   # validate every rule value up-front, even rules that match nothing
        try:
            M.params_for(v_)
        except KeyError as e:
            raise SpecError("unknown_material", "unknown material preset '%s' (materials rule '%s')" % (e.args[0], k_), key=e.args[0], did_you_mean=M.suggest(e.args[0]),
                            fix="run `setpiece materials <word>` to search the library (%d presets)" % len(M.library()))
        except TypeError as e:
            raise SpecError("bad_value", "materials rule '%s': %s" % (k_, e))
    mat_rules = [(k, v) for k, v in rules.items() if not k.startswith("node:")]
    node_rules = [(k[5:], v) for k, v in rules.items() if k.startswith("node:")]
    used = set()
    by_index = {e.get("_index"): e for e in models}
    for si, (s, meta) in enumerate(zip(subjects, metas)):
        entry = by_index.get(si)
        if entry is None:
            continue
        mm = {}
        for g in meta["materials"]:
            hit = next(((p, v) for p, v in mat_rules if _rx_search(p, g)), None)
            if hit:
                name, label = emit(hit[1], "user")
                used.add(hit[0]); mm[g] = name
                report["assigned"][g] = "%s (rule '%s')" % (label, hit[0])
            elif auto:
                preset, how = M.auto_assign(g)
                if preset:
                    name, label = emit(preset, how)
                    mm[g] = name
                    report["assigned"][g] = "%s (auto %s)" % (label, how)
                elif g not in report["unmatched"]:
                    report["unmatched"].append(g)
            elif g not in report["unmatched"]:
                report["unmatched"].append(g)
        if mm:
            entry["material_map"] = mm
        for pat, v in node_rules:
            hits = glb.match_nodes(meta, pat)
            if hits:
                used.add("node:" + pat)
                name, label = emit(v, "user")
                nd = entry.setdefault("nodes", {})
                for nm in hits:
                    nd.setdefault(nm, {})["material"] = name
                    report["assigned"]["node:" + nm] = "%s (rule 'node:%s')" % (label, pat)
    all_mats = sorted({g for m in metas for g in m["materials"]})
    all_nodes = sorted({n["name"] for m in metas for n in m["nodes"]})
    for k in rules:
        if k not in used:
            pool = all_nodes if k.startswith("node:") else all_mats
            key = k[5:] if k.startswith("node:") else k
            warnings.append({"code": "material_rule_unused", "message": "materials rule '%s' matched no %s" % (k, "node" if k.startswith("node:") else "GLB material"),
                             "did_you_mean": difflib.get_close_matches(key, pool, n=4, cutoff=0.3), "valid": pool[:80]})
    if report["unmatched"]:
        warnings.append({"code": "materials_unmatched", "severity": "info",
                         "message": "%d GLB material(s) have no preset and keep their GLB values: %s" % (len(report["unmatched"]), ", ".join(report["unmatched"][:12])),
                         "fix": {"materials": _unmatched_suggestion(report)},
                         "hint": "`fix.materials` is a ready-to-paste rule set guessed from the presets already assigned on this model; "
                                 "search others with `setpiece materials <word>`, or give everything one finish with {\"*\": \"<preset>\"}"})
    return report, has_glass, hint_depth


def _unmatched_suggestion(report):
    """a paste-able materials rule for the GLB materials that got no preset: the preset most used on the rest of the
    model (small hardware on a parkerized pistol is most likely parkerized too), else a neutral steel."""
    counts = {}
    for v in report.get("assigned", {}).values():
        p_ = str(v).split(" ")[0]
        if not re.search(r"wood|walnut|glass|rubber|leather|polymer|plastic|screw", p_):
            counts[p_] = counts.get(p_, 0) + 1
    guess = max(counts, key=counts.get) if counts else "steel_satin"
    names = report.get("unmatched", [])
    return {"^(%s)$" % "|".join(re.escape(n_) for n_ in names[:40]): guess}


def _effects(effects, ctr, R, out_dir, seed, warnings, floor_z=0.0, ext=None):
    extra = {"materials": [], "lights": [], "volumes": [], "particles": None, "textures": []}
    if not effects:
        return extra
    if isinstance(effects, (str, dict)):
        effects = [effects]
    known = effect_names()
    mods = {n: _try_import(n) for n in ("particles", "volumes")}
    for e in effects:
        if isinstance(e, str):
            e = {"type": e}
        if not isinstance(e, dict) or not (e.get("type") or e.get("name")):
            raise SpecError("bad_value", "each effect must be a name or {\"type\": name, ...options}", got=e, valid=sorted(known))
        name = e.get("type") or e.get("name")
        opts = {k: v for k, v in e.items() if k not in ("type", "name")}
        if known and name not in known:   # a misspelt effect is corrected or rejected, never silently skipped
            fixed = _near(name, sorted(known), "effect", warnings)
            if fixed is None:
                raise unknown("effect", name, sorted(known), hint="Run `setpiece spec effects`.")
            name = fixed
        order = [known[name][0]] if name in known else ["particles", "volumes"]
        res = None; err = None
        for modname in order:
            mod = mods.get(modname)
            if mod is None or not hasattr(mod, "build_effect"):
                continue
            try:
                os.makedirs(out_dir, exist_ok=True)
                kw = dict(opts)
                try:
                    eo_ = mod.effect_options(name) or {}
                    common_ = (mod.effect_spec() or {}).get("common_options", {}) if hasattr(mod, "effect_spec") else {}
                    # particle effects list ground_z under common_options; without it debris / sand /
                    # settled snow were placed at center.z - radius, i.e. below the floor for tall subjects
                    if "ground_z" not in kw and ("ground_z" in eo_ or "ground_z" in (eo_.get("options") or {}) or "ground_z" in common_):
                        kw["ground_z"] = floor_z
                except Exception:
                    pass
                if modname == "volumes" and ext is not None:
                    kw["_half"] = [float(v_) / 2 for v_ in ext]   # the subject's box, so plumes start ON it and fires stand NEXT to it
                res = mod.build_effect(name, _v(ctr), float(R), out_dir, seed=seed, **kw)
                if res:
                    break
            except Exception as ex:
                err = "%s.build_effect: %s" % (modname, ex)
        if not isinstance(res, dict):
            warnings.append({"code": "effect_skipped", "message": "effect '%s' skipped: %s" % (name, err or ("unknown effect" if known else "effects modules (setpiece.particles / setpiece.volumes) not available")),
                             "did_you_mean": difflib.get_close_matches(str(name), list(known), n=3, cutoff=0.4), "valid": sorted(known)})
            continue
        note = str(res.get("notes") or "")
        if "unknown" in note.lower():
            warnings.append({"code": "effect_option_ignored" if "ignored unknown option" in note else "effect_note", "severity": "warn",
                             "message": "effect '%s': %s" % (name, note[:300]), "fix": "see `setpiece spec effects %s` for its options" % name})
        extra["materials"] += list(res.get("materials") or [])
        extra["lights"] += list(res.get("lights") or [])
        extra["textures"] += list(res.get("textures") or [])
        vols = res.get("volumes") or []
        extra["volumes"] += vols if isinstance(vols, list) else [vols]
        p = res.get("particles")
        if p:
            # any number of particle effects per scene: the core takes one set, a list of sets or {"sets": [...]}.
            # (Before, a second particle effect was dropped without a warning: only its materials were merged.)
            as_sets = lambda q: [] if not q else (list(q["sets"]) if isinstance(q, dict) and "sets" in q and "file" not in q else (list(q) if isinstance(q, list) else [q]))
            all_sets = as_sets(extra["particles"]) + as_sets(p)
            extra["particles"] = all_sets[0] if len(all_sets) == 1 else {"sets": all_sets}
    return extra


# ---------------------------------------------------------------- render driver
AOV_NAMES = ["beauty", "beauty_dn", "alpha", "alpha_dn", "albedo", "normal", "depth", "variance", "nsamples", "objid", "backface"]


def _oidn():
    mod = _try_import("denoise_oidn")
    try:
        if mod is not None and mod.available():
            return mod
    except Exception:
        pass
    return None


def _write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def execute(scene, core_json, mode="full", use_oidn=False, timings=None, warnings=None):
    """Run the core on a resolved scene. mode: full | post. -> return code."""
    timings = timings if timings is not None else {}
    warnings = warnings if warnings is not None else []
    _write_json(core_json, scene)
    prefix = scene.get("output", {}).get("prefix", "")
    dn = prefix + ".beauty_dn.npy" if prefix else ""
    oidn = _oidn() if use_oidn else None

    def add(k, dt):
        timings[k] = round(timings.get(k, 0) + dt, 2)
    if mode == "post" and prefix and os.path.exists(prefix + ".beauty.npy"):
        if oidn is not None and os.path.exists(dn):
            rc, err, dt = core.run("post", core_json, [dn]); add("post", dt)
            return rc
        # `setpiece_core post` re-runs the built-in denoiser itself when no beauty override is given, so a
        # post-only fix (exposure / grade) never needs a re-trace. Fall through to a full render only if it fails.
        rc, err, dt = core.run("post", core_json); add("post", dt)
        if rc == 0:
            return rc
    if oidn is not None and prefix:
        rc, err, dt = core.run("integrate", core_json); add("render", dt)
        if rc != 0:
            return rc
        try:
            t = time.time()
            dn_path = oidn.denoise(prefix, threads=core.threads())
            add("denoise", time.time() - t)
            rc, err, dt = core.run("post", core_json, [dn_path or dn]); add("post", dt)
            if rc == 0:
                return 0
        except Exception as e:
            warnings.append({"code": "oidn_failed", "message": "OIDN denoise failed (%s); used the built-in denoiser" % e})
    rc, err, dt = core.run("render", core_json); add("render", dt)
    return rc


QA_ROUNDS = {"preview": 1, "draft": 2, "standard": 3, "final": 3}   # default autofix re-render budget per quality
QA_FULL_RERENDERS = {"preview": 0, "draft": 1, "standard": 1, "final": 1}   # how many of those rounds may re-trace at full size
# standard / final: composition, focus, exposure and lighting problems are found and fixed on a small "scout" render
# first (`_scout`), so the expensive trace normally runs exactly once. Before this, a standard render re-traced up to
# three times at full size (measured: 210-280 s for images whose single trace took 70-95 s).
SCOUT_QUALITIES = ("standard", "final")
LOCAL_EFFECTS = {"smoke_plume", "smoke_wisps", "steam", "dust_cloud", "fire", "embers_glow"}   # effects that stand above / beside the subject
SCOUT_LONG_EDGE = 480
SCOUT_RETRACES = 2
QA_KEY_METRICS = ["fill", "fill_target", "centre_offset_x", "centre_offset_y", "cut_off", "exposure_key", "exposure_key_target", "clip_frac",
                  "crushed_frac", "focus_sharp_frac", "separation_min", "noise_level", "subject_objects_hidden"]


def _scene_fix(issue):
    """translate a core-level QA fix into what to change in the HIGH-LEVEL scene (or which command to run)."""
    fix = issue.get("fix") if isinstance(issue.get("fix"), dict) else issue.get("suggested_fix") if isinstance(issue.get("suggested_fix"), dict) else None
    if not fix or issue.get("severity") == "info":
        return {}
    a = fix.get("action")
    if a == "exposure_ev":
        d = float(fix.get("delta_ev", 0) or 0)
        return {"apply": "post-only: `setpiece regrade IMAGE.png --exposure %+.2f` (needs \"keep_aovs\": true), or add %+.2f to \"post\": {\"exposure\": ...}; "
                         "to fix it at the source multiply \"lighting\": {\"intensity\": ...} by %.2f" % (d, d, 2.0 ** d)}
    if a == "post_gain":
        return {"apply": "post-only: `setpiece regrade IMAGE.png --set gain=%s`, or \"post\": {\"gain\": %s}; if the tint is intended ignore this" % (json.dumps(fix.get("gain"), separators=(",", ":")), json.dumps(fix.get("gain")))}
    if a == "contrast":
        return {"apply": "post-only: multiply \"post\": {\"contrast\": ...} by %s (`setpiece regrade IMAGE.png --set contrast=<value>`)" % fix.get("factor")}
    if a == "increase_samples":
        return {"apply": "\"quality\": {\"preset\": \"standard\", \"spp\": %s%s}" % (fix.get("spp", 32), ", \"clamp\": %s" % fix["clamp"] if "clamp" in fix else "")}
    if a in ("separate", "scale_light", "add_light"):
        return {"apply": "subject and background have the same brightness: choose a contrasting \"stage\" (seamless_grey / seamless_white for dark subjects, seamless_black for light ones), "
                         "a rig with rim lights (\"lighting\": \"product_dark\" | \"dramatic_rim\" | \"rim_only\"), or raise {\"rig\": ..., \"rim\": 2}"}
    if a == "set_camera":
        return {"apply": "change \"view\": {azimuth, elevation, fill, look_at}; QA proposes camera %s" % json.dumps(fix.get("camera"), separators=(",", ":"))[:160]}
    if a == "set_focus":
        return {"apply": "\"view\": {\"dof\": \"deep\"} or {\"focus_on\": \"<node regex>\"} or a larger \"fstop\""}
    if a == "set_render":
        return {"apply": "\"quality\": {\"preset\": \"standard\", \"max_depth\": %s}" % fix.get("max_depth", fix.get("transmission_depth", 12))}
    if a == "snap_to_floor":
        return {"apply": "\"subject\": [{\"file\": ..., \"on_floor\": true}]"}
    return {}


def _qa_summary(report, verbose=False):
    if not isinstance(report, dict):
        return None
    out = {"ok": bool(report.get("ok", True)), "score": report.get("score"),
           "issues": [dict({k: v for k, v in i.items() if k in ("code", "severity", "message", "fix", "hint") and v not in (None, "")}, **_scene_fix(i))
                      for i in report.get("issues", []) if isinstance(i, dict)]}
    met = report.get("metrics")
    if isinstance(met, dict):
        if verbose:
            out["metrics"] = met
        else:
            keys = [k for k in QA_KEY_METRICS if k in met] or [k for k, v in met.items() if isinstance(v, (int, float, bool))][:10]
            out["metrics"] = {k: met[k] for k in keys}
    return out


def _sane_report(report, warnings):
    """Guard between QA and autofix: an exposure correction may not exceed 2.5x the display-space ratio between the
    measured exposure key and its target (min 1 EV). Protects against tone-curve inversion errors turning a slightly
    hot image black. Returns a copy when something was clamped."""
    try:
        met = report.get("metrics") or {}
        key, tgt = float(met.get("exposure_key", 0) or 0), float(met.get("exposure_key_target", 0) or 0)
        if key <= 0 or tgt <= 0:
            return report
        bound = max(1.0, 2.5 * abs(math.log2(tgt / key)))
        out = None
        for n, i in enumerate(report.get("issues") or []):
            fix = i.get("fix") if isinstance(i, dict) else None
            if isinstance(fix, dict) and isinstance(fix.get("delta_ev"), (int, float)) and abs(fix["delta_ev"]) > bound:
                if out is None:
                    out = json.loads(json.dumps(report, default=str))
                new = math.copysign(bound, fix["delta_ev"])
                out["issues"][n]["fix"]["delta_ev"] = round(new, 3)
                warnings.append({"code": "qa_fix_clamped", "severity": "info",
                                 "message": "%s asked for %+.1f EV although the exposure key is %.2f vs target %.2f; applied %+.1f EV" % (i.get("code"), fix["delta_ev"], key, tgt, new)})
        return out or report
    except Exception:
        return report


def _policy_report(report, policy, post_only=False):
    """adapt the QA report to what the caller asked for, BEFORE autofix sees it.
      * preview/draft: noise findings are expected -> info, never a re-trace (keeps draft fast);
      * emissive / particle effects: 'fireflies' are the effect -> info, no clamp/spp fix;
      * tinted rigs / graded looks: a colour cast is intended -> no neutralising gain;
      * transparent stage: the empty background reads as black -> exposure-under / crushed findings are not auto-fixed.
    post_only=True additionally drops every fix that needs a re-trace. Recomputes `ok`."""
    if not isinstance(report, dict):
        return report
    policy = policy if isinstance(policy, dict) else {}
    low_q = policy.get("quality") in ("preview", "draft")
    for i in report.get("issues") or []:
        if not isinstance(i, dict):
            continue
        code = str(i.get("code", "")); fix = i.get("fix") if isinstance(i.get("fix"), dict) else None
        why = None
        if code.startswith("NOISE_") and policy.get("specks_intended") and code == "NOISE_FIREFLIES":
            why = "bright isolated pixels are expected with this effect (sparks / particles / motes)"
        elif code.startswith("NOISE_") and low_q:
            why = "expected at %s quality; render at standard or final for a clean image" % policy.get("quality")
        elif code.startswith("NOISE_") and policy.get("time_limit"):
            why = "this is what the %s s time limit buys; raise the limit for a cleaner image" % policy.get("time_limit")
        elif code.startswith("NOISE_") and policy.get("noise_no_retrace") and fix and fix.get("action") == "increase_samples":
            # a noise fix is a second full trace at up to 2x the samples (3x the time in total): that is the caller's
            # decision at this quality, so it is reported with the sample count to ask for and not applied
            i["suggested_fix"] = i.pop("fix"); i["suggested_spp"] = i["suggested_fix"].get("spp")
            i["message"] = "%s [not auto-fixed at %s quality: ask for \"quality\": {\"preset\": \"%s\", \"spp\": %s} or \"final\"]" % (
                i.get("message", ""), policy.get("quality"), policy.get("quality"), i["suggested_spp"])
            if i.get("severity") == "error":
                i["severity"] = "warn"
                if isinstance(report.get("score"), (int, float)):
                    report["score"] = round(min(100.0, report["score"] + 8), 1)
            continue
        elif code == "LIGHT_COLOR_CAST" and policy.get("cast_intended"):
            why = "the lighting rig / look / effect is tinted on purpose"
        elif policy.get("macro") and code == "SEPARATION_LOW":
            why = "macro crop: the frame is filled by the part and its neighbours, there is no backdrop to separate from"
        elif policy.get("transparent") and code in ("EXPOSURE_UNDER", "EXPOSURE_CRUSHED", "SEPARATION_LOW"):
            why = "transparent background: empty pixels read as black; judge exposure on the same scene with a stage"
        met_ = report.get("metrics") or {}
        if code == "GLASS_BLACK" and "GLASS_BLACK" in (policy.get("tried") or ()):
            # the depth fix has been applied once and the glass is still black: it sits in front of a dark cavity
            # (a viewfinder window, a lens seen off-axis) or absorbs the light. Another trace would only cost time.
            if i.get("severity") == "error" and isinstance(report.get("score"), (int, float)):
                report["score"] = round(min(100.0, report["score"] + 13), 1)
            i["severity"] = "warn"; i["suggested_fix"] = i.pop("fix", None)
            i["message"] = "%s [still black after the path-depth fix: glass in front of a dark cavity, or a tiny absorption_dist; not re-traced again]" % i.get("message", "")
            continue
        damage = None
        if code in ("EXPOSURE_BLOWN", "EXPOSURE_HOT") and fix and "blown_diffuse_frac_subject" in met_:
            damage = float(met_.get("blown_diffuse_frac_subject") or 0) >= 0.02
            why_ = "under 2 % of the subject is clipped: brighter than the mood target, which is a lighting choice"
        elif code == "EXPOSURE_UNDER" and fix and "subject_median" in met_:
            damage = float(met_.get("subject_median") or 0) < 0.10
            why_ = "the subject is clearly visible (median display %.2f): darker than the mood target, which is a lighting choice" % float(met_.get("subject_median") or 0)
        if damage is False:
            # QA measures brightness against one target per mood. A chosen rig, environment or set that lands away from
            # it without clipping or burying the subject is not a defect: report it, with the fix, and leave the image.
            if i.get("severity") == "error":
                i["severity"] = "warn"
                if isinstance(report.get("score"), (int, float)):
                    report["score"] = round(min(100.0, report["score"] + 8), 1)
            i["suggested_fix"] = i.pop("fix")
            i["message"] = "%s [not auto-fixed: %s]" % (i.get("message", ""), why_)
            continue
        if policy.get("volumes") and code in ("EXPOSURE_BLOWN", "EXPOSURE_HOT") and float((report.get("metrics") or {}).get("clip_frac", 0) or 0) < 0.01:
            # haze / fog adds a veil of in-scattered light over the subject, which reads as "too bright" although nothing
            # clips; pulling the exposure down turned such scenes black. Report it, leave the image alone.
            if i.get("severity") == "error" and isinstance(report.get("score"), (int, float)):
                report["score"] = round(min(100.0, report["score"] + 8), 1)
            i["severity"] = "warn"; i["suggested_fix"] = i.pop("fix", None)
            i["message"] = "%s [not auto-fixed: the scene has haze/fog/smoke, which veils the subject; lower the effect `density` or the key light if it looks washed out]" % i.get("message", "")
            continue
        if code == "EXPOSURE_BLOWN" and i.get("severity") == "error" and float((report.get("metrics") or {}).get("clip_frac", 0) or 0) < 0.003 \
                and "0.0% of the subject is clipped" in str(i.get("message", "")):
            # nothing clips; the exposure key is merely above the target for this mood. Still fixed
            # post-only when autofix is on, but not an error (exit 3) when it is off.
            i["severity"] = "warn"; i["message"] = "%s [nothing clips: brighter than the mood target, reported as a warning]" % i.get("message", "")
            if isinstance(report.get("score"), (int, float)):
                report["score"] = round(min(100.0, report["score"] + 8), 1)
        if why:
            if i.get("severity") in ("error", "warn"):
                sc_ = report.get("score")
                if isinstance(sc_, (int, float)):
                    report["score"] = round(min(100.0, sc_ + (13 if i["severity"] == "error" else 5)), 1)
            i["severity"] = "info"; i["message"] = "%s [not auto-fixed: %s]" % (i.get("message", ""), why); i["suggested_fix"] = i.pop("fix", None)
        elif post_only and fix and fix.get("rerender") != "post" and fix.get("action") not in ("exposure_ev", "contrast", "post_gain"):
            i["suggested_fix"] = i.pop("fix", None)
        elif fix and fix.get("action") == "increase_samples" and isinstance(fix.get("spp"), (int, float)) and policy.get("spp") and fix["spp"] > 2 * policy["spp"]:
            # an automatic re-trace may at most double the samples of the chosen quality. QA asked for up to 16x
            # (a 600x400 `standard` hero went from 61 s to 630 s for the fix round); more samples are the caller's decision.
            i["suggested_spp"] = fix["spp"]; fix["spp"] = int(2 * policy["spp"])
            i["message"] = "%s [auto-fix limited to %d spp; for a clean image use \"quality\": {\"preset\": \"%s\", \"spp\": %d} or \"final\"]" % (
                i.get("message", ""), fix["spp"], policy.get("quality") or "standard", int(i["suggested_spp"]))
        if code == "SEPARATION_LOW" and i.get("severity") == "error" and policy.get("mood") == "low_key":
            # dark-on-dark is the point of a low-key shot: still reported (and still auto-fixed once), but not a failed render
            i["severity"] = "warn"; i["message"] = "%s [low-key stage/look: reported as a warning]" % i.get("message", "")
            if isinstance(report.get("score"), (int, float)):
                report["score"] = round(min(100.0, report["score"] + 8), 1)
    errs = [i for i in report.get("issues") or [] if isinstance(i, dict) and i.get("severity") == "error"]
    was_ok = report.get("ok")
    report["ok"] = not errs
    if report["ok"] and not was_ok and isinstance(report.get("score"), (int, float)):
        report["score"] = max(report["score"], 75.0)
    return report


def qa_loop(scene, core_json, intent, use_oidn, timings, warnings, max_rounds=3):
    """analyze -> autofix -> re-render, at most `max_rounds` fix rounds. -> (final scene, report or None, rounds, fixes)"""
    qa = _try_import("qa")
    if qa is None or not hasattr(qa, "analyze"):
        warnings.append({"code": "qa_unavailable", "severity": "info", "message": "setpiece.qa is not importable; render was not checked"})
        return scene, None, 0, []
    fixer = _try_import("autofix")
    prefix = scene["output"]["prefix"]
    report, rounds, fixes, best = None, 0, [], None
    best_png = None
    pol_ = (intent or {}).get("policy") if isinstance(intent, dict) else None
    full_budget, full_used = (pol_ or {}).get("retrace_budget", QA_FULL_RERENDERS.get((pol_ or {}).get("quality"), 1)), 0
    if (pol_ or {}).get("time_limit"):
        full_budget = 0   # a time budget was asked for: QA may re-grade (post-only) but never spends another trace
    t0 = time.time()
    spent0 = sum(timings.get(k, 0) for k in ("render", "post", "denoise"))
    try:
        for rnd in range(max_rounds + 1):
            stats = core.load_json(scene["output"].get("stats", ""), {}) or {}
            report = _policy_report(qa.analyze(scene, prefix, stats, intent), (intent or {}).get("policy"))
            blown = any(isinstance(i, dict) and i.get("code") == "EXPOSURE_BACKGROUND_BLOWN" and i.get("severity") == "error" for i in report.get("issues") or [])
            if rnd == 0:
                blown0 = blown
            elif blown and not blown0 and best is not None and isinstance(report.get("score"), (int, float)):
                # a fix that clears its own finding by blowing out the backdrop is never an improvement: make sure it is reverted
                report["score"] = round(max(0.0, min(report["score"], best[0] - 11)), 1)
            sc_ = report.get("score")
            if isinstance(sc_, (int, float)) and (best is None or sc_ > best[0]):
                best = (sc_, scene, report, rnd)
            if best is not None and isinstance(sc_, (int, float)) and sc_ < best[0] - 10:
                break   # the fixes are making it worse: stop and let the safety net below restore the best round
            issues = [i for i in (report.get("issues") or []) if isinstance(i, dict)]
            # a sample increase that is already in effect (the 2x cap was reached) is not a fix: do not re-trace
            # the same settings again, and report the remaining noise as a warning with the spp to ask for
            cur_spp = int((scene.get("render") or {}).get("spp", 0) or 0); cur_clamp = float((scene.get("render") or {}).get("clamp", 8.0) or 8.0)
            for i in issues:
                f_ = i.get("fix") if isinstance(i.get("fix"), dict) else None
                if f_ and f_.get("action") == "increase_samples" and int(f_.get("spp", 0) or 0) <= cur_spp and float(f_.get("clamp", cur_clamp)) >= cur_clamp:
                    i["suggested_fix"] = i.pop("fix")
                    if i.get("severity") == "error":
                        i["severity"] = "warn"
                        if isinstance(report.get("score"), (int, float)):
                            report["score"] = round(min(100.0, report["score"] + 8), 1)
            if not any(i.get("severity") == "error" for i in issues) and report.get("ok") is False:
                report["ok"] = True
                if isinstance(report.get("score"), (int, float)):
                    report["score"] = max(report["score"], 70.0)
            sc_ = report.get("score")
            if isinstance(sc_, (int, float)) and (best is None or sc_ > best[0]):
                best = (sc_, scene, report, rnd)
            fixable = [i for i in issues if i.get("fix") and i.get("severity") in ("error", "warn")]
            if rnd == max_rounds or not fixable or fixer is None or not hasattr(fixer, "apply"):
                break
            # re-traces are budgeted per quality (preview 0, draft 1); post-only fixes (1-2 s) are always allowed
            fix_report = report
            _post_only = lambda f_: f_.get("rerender") == "post" or f_.get("action") in ("exposure_ev", "contrast", "post_gain")
            if (pol_ or {}).get("retrace_errors_only") and not any(i.get("severity") == "error" and not _post_only(i["fix"]) for i in fixable):
                # after a scout only an ERROR is worth another full-size trace; warnings get their post-only fixes
                full_used = max(full_used, full_budget)
            if full_used >= full_budget:
                fix_report = _policy_report(copy.deepcopy(report), pol_, post_only=True)
                fixable = [i for i in (fix_report.get("issues") or []) if isinstance(i, dict) and i.get("fix") and i.get("severity") in ("error", "warn")]
                if not fixable:
                    break
            new_scene, rerender = fixer.apply(scene, _sane_report(fix_report, warnings))
            if rerender not in ("post", "full") or not isinstance(new_scene, dict):
                break
            full_used += 1 if rerender == "full" else 0
            if isinstance(pol_, dict):
                pol_["tried"] = sorted(set(pol_.get("tried") or []) | {i["code"] for i in fixable if isinstance(i.get("fix"), dict) and i["fix"].get("action") == "set_render"})
            log("qa round %d: fixing %s (%s re-render)" % (rnd + 1, ", ".join(i["code"] for i in fixable[:6]), rerender))
            if best is not None and best[1] is scene:   # keep the best round's PNG so a revert costs nothing
                try:
                    with open(scene["output"]["image"], "rb") as f_:
                        best_png = f_.read()
                except Exception:
                    best_png = None
            new_scene.setdefault("output", scene["output"])
            rc = execute(new_scene, core_json, rerender, use_oidn, timings, warnings)
            if rc != 0:
                warnings.append({"code": "autofix_render_failed", "message": "re-render after autofix failed (rc %d); kept the previous image settings" % rc})
                execute(scene, core_json, "full", use_oidn, timings, warnings)
                break
            scene = new_scene; rounds += 1
            fixes.append({"round": rounds, "rerender": rerender, "issues": [i["code"] for i in fixable]})
    except Exception as e:
        warnings.append({"code": "qa_failed", "message": "QA raised %s: %s" % (type(e).__name__, e)})
    # safety net: automatic fixes must never leave the image worse than an earlier round
    try:
        final = report.get("score") if isinstance(report, dict) else None
        if best is not None and best[1] is not scene and (not isinstance(final, (int, float)) or final < best[0] - 0.5):
            log("qa: round %d scored %s, below round %d (%s): reverting to that round" % (rounds, final, best[3], best[0]))
            strip = lambda d_: {k_: v_ for k_, v_ in d_.items() if k_ not in ("post", "_autofix_log")}
            if best_png is not None and not (pol_ or {}).get("keep_aovs"):   # AOVs are deleted anyway: restoring the PNG is enough
                with open(best[1]["output"]["image"], "wb") as f_:
                    f_.write(best_png)
                _write_json(core_json, best[1]); rc_ = 0; how_ = "restored"
            else:
                how_ = "post" if strip(best[1]) == strip(scene) else "full"
                rc_ = execute(best[1], core_json, how_, use_oidn, timings, warnings)
            if rc_ == 0:
                warnings.append({"code": "autofix_reverted", "message": "automatic fixes lowered the QA score (%s -> %s); kept the round-%d image and its report" % (best[0], final, best[3]),
                                 "fix": "apply the remaining qa.issues[].fix hints by hand, or set \"qa\": {\"autofix\": false}"})
                scene, report = best[1], best[2]
                fixes.append({"round": rounds + 1, "rerender": how_, "issues": ["REVERT_TO_ROUND_%d" % best[3]]})
    except Exception as e:
        warnings.append({"code": "qa_failed", "message": "QA revert raised %s: %s" % (type(e).__name__, e)})
    timings["qa"] = round(max(0.0, time.time() - t0 - (sum(timings.get(k, 0) for k in ("render", "post", "denoise")) - spent0)), 2)
    return scene, report, rounds, fixes


def _cleanup_aovs(prefix):
    for a in AOV_NAMES:
        try:
            os.remove("%s.%s.npy" % (prefix, a))
        except OSError:
            pass


def exit_code(result):
    if not result.get("ok"):
        return 1
    qa = result.get("qa")
    if qa and (qa.get("ok") is False or any(i.get("severity") == "error" for i in qa.get("issues", []))):
        return 3
    return 0


def _status_next(result, code, keep_aovs=False, autofix_off=False):
    """one unambiguous verdict. `ok` only says an image was written; `status` says whether it is usable."""
    qa_ = result.get("qa") or {}
    errs = [i for i in qa_.get("issues", []) if i.get("severity") == "error"]
    warns = [i for i in qa_.get("issues", []) if i.get("severity") == "warn"]
    wcodes = [w.get("code") for w in result.get("warnings", []) if w.get("severity") in ("warn", "error") or w.get("code") in ("unknown_rig", "unknown_look", "unknown_environment", "material_rule_unused", "name_corrected")]
    if code == 3 or errs:
        nxt = "image written but QA found errors (%s): apply qa.issues[].apply, then render again" % ", ".join(i["code"] for i in errs[:4])
        if autofix_off and any(i.get("apply") for i in errs):   # e.g. a scene tuned for final with "qa": {"rounds": 0}, rendered at a lower --quality
            nxt += "; auto-fix is off for this render (qa.rounds 0, qa.autofix false, or a built set): `--set qa.rounds=2` lets Setpiece apply the fixes itself"
        return "qa_errors", nxt
    if not result.get("qa"):
        return "unchecked", "QA was skipped: look at the image or run `setpiece check %s`" % os.path.basename(str(result.get("image")))
    if warns or wcodes:
        return "ok_with_warnings", "usable; review %s" % ", ".join([i["code"] for i in warns[:4]] + [c for c in wcodes[:4] if c])
    q_ = result.get("quality")
    return "ok", ("looks right: re-render with \"quality\": \"standard\" or \"final\" for the keeper" if q_ in ("preview", "draft") else "done")


def _scout(scene, core_json, intent, timings, warnings, max_rounds):
    """Find and fix composition / focus / exposure / lighting problems on a small, cheap render of the same scene, and
    return the full-size scene with those fixes applied (render size, sample counts and output paths untouched).
    -> (scene, fixes). Costs a few percent of the full trace and replaces full-size QA re-traces."""
    rs0 = scene["render"]; W, H = int(rs0["width"]), int(rs0["height"])
    k = min(0.5, SCOUT_LONG_EDGE / float(max(W, H)))
    if max(W, H) * k < 200 or (W * H) < 4 * 320 * 240:   # the image is small anyway: the scout would not pay for itself
        return scene, []
    sc = copy.deepcopy(scene); rs = sc["render"]
    rs["width"], rs["height"] = max(32, int(round(W * k / 2)) * 2), max(32, int(round(H * k / 2)) * 2)
    rs["spp"] = max(4, min(int(rs0.get("spp", 16)), 8)); rs["min_spp"] = min(int(rs0.get("min_spp", 4) or 4), 4)
    for k_ in ("time_limit",):
        rs.pop(k_, None)
    out0 = scene["output"]; root, ext = os.path.splitext(out0["image"])
    sc["output"] = dict(out0, image=root + ".scout" + (ext or ".png"), prefix=out0["prefix"] + ".scout", stats=root + ".scout" + (ext or ".png") + ".stats.json")
    s_json = core_json + ".scout.json"
    it = copy.deepcopy(intent) if isinstance(intent, dict) else {}
    it["qa_scale"] = H / float(rs["height"])
    it["policy"] = dict(it.get("policy") or {}, quality="draft", spp=rs["spp"], retrace_budget=SCOUT_RETRACES)
    it["policy"].pop("noise_no_retrace", None); it["policy"].pop("retrace_errors_only", None)
    t_ = {}; w_ = []
    fixed, fixes = scene, []
    try:
        if execute(sc, s_json, "full", False, t_, w_) == 0:
            sc2, _rep, _rounds, fixes = qa_loop(sc, s_json, it, False, t_, w_, max_rounds)
            if it["policy"].get("tried") and isinstance(intent, dict) and isinstance(intent.get("policy"), dict):
                intent["policy"]["tried"] = list(it["policy"]["tried"])   # do not repeat a depth fix at full size
            if fixes and sc2 is not sc:
                fixed = copy.deepcopy(sc2)
                for k_ in ("width", "height", "spp", "min_spp", "adaptive", "time_limit", "threads", "seed", "denoise"):
                    if k_ in rs0:
                        fixed["render"][k_] = rs0[k_]
                    else:
                        fixed["render"].pop(k_, None)
                fixed["output"] = out0
                for w in w_:
                    if w.get("code") in ("qa_fix_clamped", "autofix_reverted"):
                        warnings.append(dict(w, message="scout: %s" % w.get("message", "")))
    except Exception as e:
        warnings.append({"code": "scout_failed", "severity": "info", "message": "scout render failed (%s: %s); QA runs on the full-size image instead" % (type(e).__name__, e)})
        fixed, fixes = scene, []
    finally:
        _cleanup_aovs(sc["output"]["prefix"])
        for f_ in (sc["output"]["image"], sc["output"]["stats"], s_json, s_json + ".tmp"):
            try:
                os.remove(f_)
            except OSError:
                pass
    timings["scout"] = round(sum(t_.get(k_, 0) for k_ in ("render", "post", "denoise")) + t_.get("qa", 0), 2)
    return fixed, [dict(f_, stage="scout") for f_ in fixes]


def render(spec, base_dir=None, quality=None, out=None, run_qa=True, verbose=False):
    """Resolve + render + QA. -> (result dict for stdout, exit code)."""
    t0 = time.time()
    shot = S.SHOTS.get(spec.get("shot", "hero"))
    if shot and shot.get("grid"):
        return render_grid(spec, base_dir, quality, out, run_qa)
    r = resolve(spec, base_dir, quality=quality, out=out)
    timings = {"resolve": round(time.time() - t0, 2), "prepass": r["prepass_seconds"]}
    warnings = r["warnings"]
    scene = r["core"]
    core_json = r["output"] + ".core.json"
    use_oidn = bool(r["quality"].get("best_denoise")) and scene["render"].get("denoise") != "none"
    log("%s: shot=%s stage=%s lighting=%s %dx%d %s" % (os.path.basename(r["output"]), r["shot"], r["stage"], r["lighting"], r["size"][0], r["size"][1], r["quality"]["name"]))
    qa_opt = spec.get("qa", True)
    if isinstance(qa_opt, dict):
        for k in qa_opt:
            if k not in ("rounds", "autofix", "scout"):
                raise unknown("qa key", k, ["rounds", "autofix", "scout"])
    max_rounds = QA_ROUNDS.get(r["quality"]["name"], 3)
    if spec.get("set") is not None:   # a built set is lit and coloured by design: QA reports, autofix only on request ("qa": {"rounds": n})
        max_rounds = 0
    if isinstance(qa_opt, dict):
        max_rounds = 0 if qa_opt.get("autofix") is False else max(0, min(3, int(qa_opt.get("rounds", max_rounds))))
    scout_fixes = []
    pol_ = r["intent"].get("policy") if isinstance(r.get("intent"), dict) else None
    if (run_qa and qa_opt is not False and max_rounds > 0 and r["quality"]["name"] in SCOUT_QUALITIES and isinstance(pol_, dict)
            and not pol_.get("time_limit") and not (isinstance(qa_opt, dict) and qa_opt.get("scout") is False) and not os.environ.get("SETPIECE_NO_SCOUT")):
        scene, scout_fixes = _scout(scene, core_json, r["intent"], timings, warnings, max_rounds)
        pol_["retrace_errors_only"] = True
        if r["quality"]["name"] == "standard":
            pol_["noise_no_retrace"] = True
        if scout_fixes:
            log("scout: fixed %s before the full trace (%.1f s)" % (", ".join(sorted({c for f_ in scout_fixes for c in f_["issues"]})), timings.get("scout", 0)))
    rc = execute(scene, core_json, "full", use_oidn, timings, warnings)
    result = {"ok": rc == 0 and os.path.exists(r["output"]), "image": r["output"], "size": r["size"], "shot": r["shot"], "stage": r["stage"],
              "lighting": r["lighting"], "quality": r["quality"]["name"], "core_scene": core_json}
    if not result["ok"]:
        result["error"] = {"code": "render_failed", "message": "setpiece_core exited with %d; see stderr. The resolved scene is at %s" % (rc, core_json)}
        result["warnings"] = warnings
        return result, 1
    report, rounds, fixes = None, 0, []
    if run_qa and qa_opt is not False:
        scene, report, rounds, fixes = qa_loop(scene, core_json, r["intent"], use_oidn, timings, warnings, max_rounds)
        fixes = scout_fixes + fixes
    stats = core.load_json(scene["output"].get("stats", ""), {}) or {}
    cam = r["camera"]
    if scene["camera"].get("pos") != cam["pos"]:
        cam = dict(cam, pos=scene["camera"].get("pos"), target=scene["camera"].get("target"), adjusted_by_qa=True)
    keep = bool(spec.get("keep_aovs"))
    if not keep:
        _cleanup_aovs(r["prefix"])
    timings["total"] = round(time.time() - t0, 2)
    result.update({"seconds": timings, "aov_prefix": r["prefix"] if keep else None,
                   "stats": {k: stats.get(k) for k in ("triangles", "mean_spp", "coverage", "mean_luminance", "mrays_per_s") if k in stats},
                   "camera": cam, "subject": r["subject"], "materials": r["materials"], "post": scene.get("post"),
                   **({"section": r["section"]} if r.get("section") else {}),
                   "qa": dict(_qa_summary(report, verbose), rounds=rounds, fixes=fixes) if report else None, "warnings": warnings})
    code = exit_code(result)
    result["status"], result["next"] = _status_next(result, code, keep, autofix_off=(max_rounds == 0))
    try:
        _write_json(r["output"] + ".result.json", dict(result, intent=r["intent"]))
    except Exception:
        pass
    anim = spec.get("animation")
    if isinstance(anim, dict) and isinstance(anim.get("turntable"), (dict, bool)) and anim.get("turntable"):
        tt = anim["turntable"] if isinstance(anim["turntable"], dict) else {}
        for k in tt:
            if k not in ("frames", "fps", "output", "quality"):
                raise unknown("turntable key", k, ["frames", "fps", "output", "quality"])
        ares, acode = render_turntable(spec, base_dir, int(tt.get("frames", 48)), int(tt.get("fps", 24)), tt.get("output"), tt.get("quality", "draft"))
        result["animation"] = ares
        if acode:
            code = code or acode
    elif anim:
        raise unknown("animation key", next(iter(anim)) if isinstance(anim, dict) else anim, ["turntable"])
    return result, code


def render_grid(spec, base_dir=None, quality=None, out=None, run_qa=True):
    """detail_grid: one macro crop per target node pattern, composited into a labelled contact sheet."""
    t0 = time.time()
    r = resolve(dict(spec, shot="three_quarter", view={}), base_dir, quality=quality, out=out, do_prepass=False)
    uview = dict(spec.get("view") or {})
    targets = uview.pop("targets", None)
    metas = [glb.load(f) for f in r["subject"]["files"]]
    if not targets:
        cand = []
        for m in metas:
            for n in m["nodes"]:
                d = float(np.linalg.norm(np.array(n["bbox"][1]) - np.array(n["bbox"][0])))
                cand.append((d, n["name"]))
        cand.sort(reverse=True)
        targets, seen = [], set()
        for d, nm in cand:
            key = re.sub(r"[_\-]?(left|right|l|r|\d+)$", "", nm)
            if key not in seen:
                seen.add(key); targets.append("^%s$" % re.escape(nm))
            if len(targets) == 4:
                break
    if isinstance(targets, str):
        targets = [targets]
    n = len(targets)
    cols = int(math.ceil(math.sqrt(n))); rows = int(math.ceil(n / cols))
    W0, H0 = _size(spec, S.SHOTS["detail_grid"])
    out_path = r["output"]
    cells, warnings, code = [], [], 0
    shot_view = dict(S.SHOTS["detail_grid"]["view"])
    for k, t in enumerate(targets):
        sub = {kk: v for kk, v in spec.items() if kk not in ("animation",)}
        sub["shot"] = "macro"
        sub["view"] = dict(shot_view, **uview); sub["view"]["look_at"] = t
        sub["size"] = [max(64, W0 // cols), max(64, H0 // rows)]
        sub["output"] = "%s.cell%d.png" % (out_path[:-4], k + 1)
        sub["keep_aovs"] = False
        res, c = render(sub, base_dir, quality=quality, run_qa=run_qa)
        cells.append({"target": t, "image": res.get("image"), "ok": res.get("ok"), "qa": {"ok": (res.get("qa") or {}).get("ok"), "issues": [i["code"] for i in (res.get("qa") or {}).get("issues", []) if i.get("severity") != "info"]}})
        for w_ in res.get("warnings", []):
            if w_ not in warnings:
                warnings.append(w_)
        code = max(code, c) if c != 3 else (code or 3)
    ok = all(c_["ok"] for c_ in cells)
    if ok:
        sheet([c_["image"] for c_ in cells], out_path, labels=[re.sub(r"[\^\$\\]", "", c_["target"]) for c_ in cells], cols=cols)
    result = {"ok": ok, "image": out_path if ok else None, "shot": "detail_grid", "cells": cells, "grid": [cols, rows],
              "seconds": {"total": round(time.time() - t0, 2)}, "warnings": warnings}
    bad_ = [c_["target"] for c_ in cells if c_["qa"].get("ok") is False]
    if not ok:
        result["status"], result["next"] = "failed", "one or more cells did not render: see cells[].ok and stderr"
    elif bad_:
        result["status"], result["next"] = "qa_errors", "sheet written but QA found errors in the cells for %s: see cells[].qa.issues" % ", ".join(bad_[:4])
    else:
        result["status"], result["next"] = "ok", "done: one labelled sheet with %d detail crops" % len(cells)
    return result, (1 if not ok else code)


def render_turntable(spec, base_dir=None, frames=48, fps=24, output=None, quality=None):
    """Spin the subject about its vertical axis under a fixed camera / lights / stage. -> (result, exit code)"""
    t0 = time.time()
    frames = max(2, min(int(frames), 720))
    sp = {k: v for k, v in spec.items() if k != "animation"}
    sp.setdefault("shot", "turntable")
    if S.SHOTS.get(sp["shot"], {}).get("grid"):
        sp["shot"] = "turntable"
    r = resolve(sp, base_dir, quality=quality or sp.get("quality", "draft"), sweep=True)
    out = os.path.abspath(output or (r["output"][:-4] + "_turntable.mp4"))
    fdir = out + ".frames"
    os.makedirs(fdir, exist_ok=True)
    base = r["core"]; ctr = r["_ctr"]
    paths, render_s = [], 0.0
    for k in range(frames):
        ang = 360.0 * k / frames
        Rm = _T(ctr) @ _Rz(ang) @ _T(-ctr)
        sc = json.loads(json.dumps(base))
        for e, Mx in zip(sc["models"], r["_mats"]):
            e["transform"] = _flat(Rm @ Mx)
        img = os.path.join(fdir, "frame_%04d.png" % k)
        sc["output"] = {"image": img}
        pj = os.path.join(fdir, "frame.core.json")
        _write_json(pj, sc)
        rc, err, dt = core.run("render", pj, quiet=True)
        render_s += dt
        if rc != 0 or not os.path.exists(img):
            sys.stderr.write(err[-400:] + "\n")
            return {"ok": False, "error": {"code": "render_failed", "message": "turntable frame %d failed (rc %d)" % (k, rc)}, "frames_dir": fdir}, 1
        log("turntable frame %d/%d (%.1fs)" % (k + 1, frames, dt))
        paths.append(img)
    result = {"ok": True, "frames": frames, "fps": fps, "frames_dir": fdir, "first_frame": paths[0], "size": r["size"],
              "seconds": {"render": round(render_s, 2)}}
    ff = shutil.which("ffmpeg")
    if not ff:
        result["video"] = None
        result["warnings"] = [{"code": "ffmpeg_missing", "message": "ffmpeg not found; frames are in %s" % fdir}]
    else:
        if out.lower().endswith(".gif"):
            cmd = [ff, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", os.path.join(fdir, "frame_%04d.png"), "-vf", "split[a][b];[a]palettegen[p];[b][p]paletteuse", out]
        else:
            cmd = [ff, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", os.path.join(fdir, "frame_%04d.png"), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17", out]
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode != 0:
            result["video"] = None
            result["warnings"] = [{"code": "ffmpeg_failed", "message": p.stderr.strip()[-300:]}]
        else:
            result["video"] = out
    result["seconds"]["total"] = round(time.time() - t0, 2)
    return result, 0


def sheet(images, out, labels=None, cols=None, cell=None, pad=6):
    """Contact sheet with labels (PIL). -> {"image", "grid", "cells"}"""
    from PIL import Image, ImageDraw, ImageFont
    ims = []
    for p in images:
        if not os.path.isfile(p):
            raise SpecError("file_not_found", "image not found: %s" % p)
        ims.append(Image.open(p).convert("RGB"))
    if not ims:
        raise SpecError("bad_value", "sheet needs at least one image")
    n = len(ims)
    cols = int(cols or math.ceil(math.sqrt(n))); rows = int(math.ceil(n / cols))
    cw = int(cell or min(640, max(i.width for i in ims)))
    ch = max(int(round(cw * i.height / i.width)) for i in ims)
    lab = 18
    sheet_im = Image.new("RGB", (cols * (cw + pad) + pad, rows * (ch + lab + pad) + pad), (24, 24, 26))
    dr = ImageDraw.Draw(sheet_im)
    try:
        font = ImageFont.load_default(size=13)
    except Exception:
        font = ImageFont.load_default()
    labels = labels or [os.path.splitext(os.path.basename(p))[0] for p in images]
    for k, im in enumerate(ims):
        h = int(round(cw * im.height / im.width))
        im = im.resize((cw, h), Image.LANCZOS)
        x = pad + (k % cols) * (cw + pad); y = pad + (k // cols) * (ch + lab + pad)
        sheet_im.paste(im, (x, y + lab + (ch - h) // 2))
        dr.text((x + 2, y + 1), "%d %s" % (k + 1, labels[k]), fill=(230, 230, 230), font=font)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    sheet_im.save(out)
    return {"image": os.path.abspath(out), "grid": [cols, rows], "cells": [{"index": k + 1, "label": labels[k], "source": images[k]} for k in range(n)]}
