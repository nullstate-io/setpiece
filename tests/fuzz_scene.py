#!/usr/bin/env python3
"""Robustness / fuzz test of the core and the front end against malformed input (owner: tests).

    python3 tests/fuzz_scene.py                 # every case (about 420 core + 75 front-end runs, 32x24 px)
    python3 tests/fuzz_scene.py --quick         # all hand-written core cases, a front-end subset, no per-proc sweep
    python3 tests/fuzz_scene.py --only 'light|glb' -v
    python3 tests/fuzz_scene.py --sanitizer     # ASan/UBSan build in $SETPIECE_CORE: sanitizer reports are failures, huge-allocation cases skipped
    python3 tests/fuzz_scene.py --strict        # SOFT results (malformed input rendered silently) also fail

The callers of Setpiece are language models: malformed input is the normal case. Contract checked for every case:
  FAIL  crash (signal / abort / sanitizer report), hang (killed after WALL_S wall seconds or more than CPU_S CPU seconds
        on a tiny scene), a "successful" render whose beauty AOV or statistics contain NaN / Inf, an error exit without
        a `setpiece` message on stderr, or (front end) a Python traceback / `internal_error` / stdout that is not one JSON line
  SOFT  unambiguously malformed input was rendered with exit 0 and no warning at all (the caller cannot know it was
        ignored). Reported, counted, but only fails the run with --strict.
  XFAIL a FAIL that is listed in tests/fuzz_known.json (an open bug in a file this suite may not edit; see
        docs/KNOWN_ISSUES.md). Does not fail the run; when the bug is fixed the case turns XPASS and asks to be delisted.
  PASS  a non-zero exit with a clear `setpiece: ...` message, or a render with a warning, or (for inputs that are merely
        unusual: width 1, fov 179, 0 lights) a clean render.
Expectation per case: "any" = unusual but legal, "warn" = malformed (must error or warn), "err" = must exit non-zero.
Work files: out/tests/fuzz/. Core binary: $SETPIECE_CORE, else build/tests/setpiece_core, else build/setpiece_core.
"""
import argparse, copy, json, os, re, resource, signal, struct, subprocess, sys, time
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out", "tests", "fuzz")
ASSETS = os.path.join(ROOT, "tests", "regress_scenes", "assets")
WALL_S, CPU_S = 120, 20
MEM_LIMIT = 4 << 30
INFO_OK = [r"setpiece: \d+ tris, load ", r"setpiece: denoise (light|auto|strong) \d+x\d+ in ", r"setpiece: denoise -> ", r"setpiece: post -> ",
           r"setpiece: auto exposure ", r"setpiece: particles: \d+ primitives", r"setpiece: bvh: \d+ tris", r"setpiece: particles: \d+ emissive particles",
           r"setpiece: \S+\.png: shot="]
SAN_RE = re.compile(r"AddressSanitizer|LeakSanitizer|ThreadSanitizer|runtime error:|UndefinedBehaviorSanitizer")
REGRESSIONS = [r"^raw_1e999$", r"^cli_post_", r"^render_(width|height)_", r"^render_huge_", r"^glb_", r"^fe_explode_", r"^camera_pos_"]   # cases that found real bugs: always in --quick
ARGS = None
INF = 1e999   # json.dumps writes Infinity (not valid JSON): used on purpose in a few raw cases


def core_path():
    c = os.environ.get("SETPIECE_CORE")
    if c: return c
    for p in ("build/tests/setpiece_core", "build/setpiece_core"):
        if os.path.exists(os.path.join(ROOT, p)): return os.path.join(ROOT, p)
    sys.exit("fuzz_scene: no core binary")


def base():
    return {"render": {"width": 32, "height": 24, "spp": 2, "min_spp": 2, "adaptive": 0, "max_depth": 4, "seed": 1, "threads": 1, "denoise": "none"},
            "camera": {"type": "persp", "pos": [0, -1.6, 0.55], "target": [0, 0, 0.12], "fov": 24},
            "materials": [{"name": "floor", "base": [0.5, 0.5, 0.5], "roughness": 0.6}, {"name": "m", "base": [0.8, 0.3, 0.2], "roughness": 0.4}],
            "primitives": [{"type": "plane", "pos": [0, 0, 0], "size": [4, 4], "material": "floor"}, {"type": "sphere", "pos": [0, 0, 0.13], "radius": 0.13, "material": "m"}],
            "lights": [{"type": "rect", "pos": [-0.9, -1.2, 1.5], "target": [0, 0, 0.1], "size": [0.8, 0.8], "power": 90}],
            "env": {"type": "color", "color": [0.05, 0.05, 0.05]}, "post": {"tonemap": "agx"}}


def setp(d, path, val):
    """setp(scene, "materials.1.roughness", -1); a missing final key is created; val == DEL removes the key."""
    ks = path.split("."); o = d
    for k in ks[:-1]: o = o[int(k)] if isinstance(o, list) else o.setdefault(k, {})
    k = ks[-1]
    if isinstance(o, list): k = int(k)
    if val is DEL: del o[k]
    else: o[k] = val
    return d
DEL = object()

CASES = []   # (name, target, payload, expect, cmd)


def C(name, mut, expect="warn", cmd="render", quick=True, big=False, slow=False, wall=None):
    CASES.append({"name": name, "target": "core", "mut": mut, "expect": expect, "cmd": cmd, "quick": quick, "big": big, "slow": slow, "wall": wall})


def P(name, path, val, expect="warn", **kw):
    C(name, lambda s, path=path, val=val: setp(s, path, val), expect, **kw)


def RAW(name, text, expect="err", **kw):
    C(name, text, expect, **kw)


def F(name, spec, expect="warn", quick=False):
    CASES.append({"name": "fe_" + name, "target": "frontend", "mut": spec, "expect": expect, "quick": quick, "big": False})


# ------------------------------------------------------------------ helper files
def write(name, data):
    p = os.path.join(OUT, name)
    with open(p, "wb") as f: f.write(data if isinstance(data, bytes) else data.encode())
    return p


def glb_bytes(gltf, bin_=b""):
    js = json.dumps(gltf).encode(); js += b" " * (-len(js) % 4); bin_ += b"\x00" * (-len(bin_) % 4)
    out = struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + (8 + len(bin_) if bin_ else 0)) + struct.pack("<II", len(js), 0x4E4F534A) + js
    if bin_: out += struct.pack("<II", len(bin_), 0x004E4942) + bin_
    return out


def tri_glb(pos, idx, extra=None, idx_count=None, pos_count=None):
    pos = np.array(pos, np.float32); idx = np.array(idx, np.uint16)
    b = pos.tobytes() + idx.tobytes()
    g = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"name": "n", "mesh": 0}],
         "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}], "materials": [{"name": "gm"}],
         "accessors": [{"bufferView": 0, "componentType": 5126, "count": pos_count or len(pos), "type": "VEC3"},
                       {"bufferView": 1, "componentType": 5123, "count": idx_count or len(idx), "type": "SCALAR"}],
         "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": pos.nbytes}, {"buffer": 0, "byteOffset": pos.nbytes, "byteLength": idx.nbytes}],
         "buffers": [{"byteLength": len(b)}]}
    if extra: extra(g)
    return glb_bytes(g, b)


def make_files():
    os.makedirs(OUT, exist_ok=True)
    f = {}
    good = tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 2])
    f["good"] = write("good.glb", good)
    f["empty"] = write("empty.glb", b"")
    f["garbage"] = write("garbage.glb", bytes(range(256)) * 8)
    f["text"] = write("text.glb", "this is not a glb\n")
    f["header_only"] = write("header_only.glb", good[:12])
    f["trunc_json"] = write("trunc_json.glb", good[:60])
    f["trunc_bin"] = write("trunc_bin.glb", good[:-20])
    f["bad_len"] = write("bad_len.glb", good[:12] + struct.pack("<II", 0x7fffffff, 0x4E4F534A) + good[20:])
    f["neg_len"] = write("neg_len.glb", good[:12] + struct.pack("<II", 0xfffffff0, 0x4E4F534A) + good[20:])
    f["bad_json"] = write("bad_json.glb", struct.pack("<III", 0x46546C67, 2, 40) + struct.pack("<II", 20, 0x4E4F534A) + b'{"asset": [[[[[[[[[ ')
    f["no_meshes"] = write("no_meshes.glb", glb_bytes({"asset": {"version": "2.0"}}))
    f["empty_scene"] = write("empty_scene.glb", glb_bytes({"asset": {"version": "2.0"}, "scenes": [{"nodes": []}], "nodes": [], "meshes": []}))
    f["idx_oob"] = write("idx_oob.glb", tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 60000]))
    f["idx_count_big"] = write("idx_count_big.glb", tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 2], idx_count=3000000))
    f["pos_count_big"] = write("pos_count_big.glb", tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 2], pos_count=3000000))
    f["degenerate"] = write("degenerate.glb", tri_glb([[0, 0, 0]] * 6, [0, 1, 2, 3, 4, 5]))
    f["nan_pos"] = write("nan_pos.glb", tri_glb([[float("nan")] * 3, [0.2, float("inf"), 0], [0, 0.2, 0]], [0, 1, 2]))
    f["huge_pos"] = write("huge_pos.glb", tri_glb([[0, 0, 0], [1e30, 0, 0], [0, 1e30, 0]], [0, 1, 2]))
    f["idx_not_mult3"] = write("idx_not_mult3.glb", tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 2, 0]))
    def bv_oob(g): g["bufferViews"][0]["byteOffset"] = 1 << 30
    f["bufferview_oob"] = write("bufferview_oob.glb", tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 2], bv_oob))
    def acc_bad(g): g["meshes"][0]["primitives"][0]["attributes"]["POSITION"] = 99; g["meshes"][0]["primitives"][0]["indices"] = -4
    f["accessor_oob"] = write("accessor_oob.glb", tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 2], acc_bad))
    def mesh_bad(g): g["nodes"][0]["mesh"] = 12; g["scenes"][0]["nodes"] = [0, 7, -1]
    f["node_mesh_oob"] = write("node_mesh_oob.glb", tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 2], mesh_bad))
    def cyc(g): g["nodes"] = [{"name": "a", "children": [1]}, {"name": "b", "children": [0], "mesh": 0}]
    f["node_cycle"] = write("node_cycle.glb", tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 2], cyc))
    def mat_bad(g): g["meshes"][0]["primitives"][0]["material"] = 55; g["nodes"][0]["matrix"] = [0] * 16; g["nodes"][0]["name"] = 5
    f["mat_oob_zero_matrix"] = write("mat_oob.glb", tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 2], mat_bad))
    def types_bad(g): g["accessors"] = "x"; g["bufferViews"] = 5; g["meshes"] = {"a": 1}
    f["wrong_types"] = write("wrong_types.glb", tri_glb([[0, 0, 0], [0.2, 0, 0], [0, 0.2, 0]], [0, 1, 2], types_bad))
    # npy files
    def npy(name, arr): p = os.path.join(OUT, name); np.save(p, arr); return p
    f["grid_ok"] = npy("grid_ok.npy", np.ones((4, 4, 4), np.float32))
    f["grid_2d"] = npy("grid_2d.npy", np.ones((4, 4), np.float32))
    f["grid_4d"] = npy("grid_4d.npy", np.ones((2, 2, 2, 2), np.float32))
    f["grid_i64"] = npy("grid_i64.npy", np.ones((4, 4, 4), np.int64))
    f["grid_nan"] = npy("grid_nan.npy", np.full((4, 4, 4), np.nan, np.float32))
    f["grid_inf"] = npy("grid_inf.npy", np.full((4, 4, 4), np.inf, np.float32))
    f["grid_neg"] = npy("grid_neg.npy", np.full((4, 4, 4), -5, np.float32))
    f["grid_zero"] = npy("grid_zero.npy", np.zeros((4, 4, 4), np.float32))
    f["grid_empty"] = npy("grid_empty.npy", np.zeros((0, 4, 4), np.float32))
    f["grid_fortran"] = npy("grid_fortran.npy", np.asfortranarray(np.ones((3, 4, 5), np.float32)))
    f["grid_big_hdr"] = write("grid_big_hdr.npy", open(f["grid_ok"], "rb").read().replace(b"(4, 4, 4)", b"(400, 400, 400)"[:9]))
    f["grid_trunc"] = write("grid_trunc.npy", open(f["grid_ok"], "rb").read()[:-40])
    f["npy_garbage"] = write("garbage.npy", b"\x93NUMPY\x01\x00\xff\xff garbage")
    f["npy_text"] = write("text.npy", "hello")
    ok = np.array([[0, 0, 0.3, 0.05, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 1]], np.float32)
    f["p_ok"] = npy("p_ok.npy", ok)
    f["p_1d"] = npy("p_1d.npy", np.zeros(15, np.float32))
    f["p_3col"] = npy("p_3col.npy", np.zeros((5, 3), np.float32))
    f["p_16col"] = npy("p_16col.npy", np.ones((5, 16), np.float32) * 0.1)
    f["p_5col"] = npy("p_5col.npy", np.ones((5, 5), np.float32) * 0.1)
    f["p_empty"] = npy("p_empty.npy", np.zeros((0, 15), np.float32))
    f["p_3d"] = npy("p_3d.npy", np.zeros((2, 2, 15), np.float32))
    f["p_int"] = npy("p_int.npy", np.ones((5, 15), np.int32))
    f["p_nan"] = npy("p_nan.npy", np.full((5, 15), np.nan, np.float32))
    f["p_inf"] = npy("p_inf.npy", np.full((5, 15), np.inf, np.float32))
    bad = np.repeat(ok, 6, 0); bad[0, 3] = 0; bad[1, 3] = -1; bad[2, 3] = 1e20; bad[3, 8] = 99; bad[4, 13] = 77; bad[5, 0:3] = 1e30; bad[4, 8] = -3; bad[3, 14] = -9
    f["p_badvals"] = npy("p_badvals.npy", bad)
    f["p_fortran"] = npy("p_fortran.npy", np.asfortranarray(np.ones((5, 15), np.float32) * 0.1))
    f["p_trunc"] = write("p_trunc.npy", open(f["p_16col"], "rb").read()[:-30])
    f["txt_png"] = write("fake.png", "not a png")
    f["zero_png"] = write("zero.png", b"")
    f["trunc_png"] = write("trunc.png", open(os.path.join(ASSETS, "quad.png"), "rb").read()[:60]) if os.path.exists(os.path.join(ASSETS, "quad.png")) else f["txt_png"]
    f["hdr_garbage"] = write("garbage.hdr", b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 100000 +X 100000\n\x02\x02")
    f["hdr_neg"] = write("neg.hdr", b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y -4 +X 0\n")
    return f


# ------------------------------------------------------------------ core cases
def build_cases(f):
    # ---- raw files / CLI
    RAW("raw_empty_file", "")
    RAW("raw_not_json", "render me a pistol please")
    RAW("raw_truncated", json.dumps(base())[:200])
    RAW("raw_array", "[1, 2, 3]", "warn")
    RAW("raw_null", "null", "warn")
    RAW("raw_string", '"scene"', "warn")
    RAW("raw_number", "42", "warn")
    RAW("raw_empty_object", "{}", "any")
    RAW("raw_binary", "\x00\x01\x02{}")
    RAW("raw_deep_nesting", "[" * 5000 + "]" * 5000, "warn")
    RAW("raw_nan_literal", json.dumps(base()).replace("0.55", "NaN"))
    RAW("raw_infinity_literal", json.dumps(base()).replace("0.55", "Infinity"))
    RAW("raw_1e999", json.dumps(base()).replace("0.55", "1e999"), "warn")
    RAW("raw_dup_keys", json.dumps(base())[:-1] + ', "render": 5, "camera": [], "materials": "x", "lights": 7}', "warn")
    RAW("raw_utf8_bom", "﻿" + json.dumps(base()), "any")
    for sec in ("render", "camera", "materials", "primitives", "lights", "env", "post", "output", "volumes", "particles", "models", "textures", "clip_plane"):
        for v, tag in ((5, "number"), ("x", "string"), ([], "list"), ({}, "dict"), (None, "null"), ([[], 5, "x", None, {}], "junklist")):
            legal = (sec in ("materials", "primitives", "lights", "volumes", "models", "textures") and tag == "list") or (tag == "dict" and sec in ("render", "camera", "env", "post", "output")) \
                    or (sec in ("env", "post", "volumes", "particles", "models", "textures", "clip_plane", "output", "render", "camera") and tag == "null")
            if sec == "render" and tag != "string": continue   # a junk render section means the 960x640x16 defaults: one slow case is enough
            P("section_%s_as_%s" % (sec, tag), sec, v, "any" if legal else "warn", quick=(tag in ("string", "junklist")) and sec != "render", slow=(sec == "render"))
    for sec in ("render", "camera", "materials", "primitives", "lights", "env", "post"):
        if sec != "render": P("section_%s_missing" % sec, sec, DEL, "any")
    # ---- render settings
    for k, vals in {"width": [0, -5, 1, 2, "abc", 3.7, [64], 100000000, 2147483647, 4294967297, None, True],
                    "height": [0, -5, 1, "abc", 100000000],
                    "spp": [0, -1, 1, "many", 0.5, None], "min_spp": [0, -3, 100, "x"], "max_depth": [0, -1, 1, 100000, "deep"],
                    "transmission_depth": [0, -1, 1000000], "diffuse_depth": [-1, 0], "glossy_depth": [-1, 0],
                    "threads": [0, -3, 1000, "all"], "seed": [-1, 0, 4294967296, "x", 1.5], "clamp": [0, -1, 1e30, "x"],
                    "adaptive": [-1, 1e9, 1e-30, "x"], "time_limit": [-1, 1e-9, "x"], "transparent_bg": ["yes", 5, None],
                    "denoise": ["bogus", 5, None, "", "strong", "light"]}.items():
        for v in vals:
            big = k in ("width", "height") and isinstance(v, int) and not isinstance(v, bool) and v > 100000
            legal = (k, v) in (("width", 1), ("width", 2), ("height", 1), ("spp", 1), ("max_depth", 0), ("max_depth", 1), ("threads", 0), ("seed", 0), ("clamp", 0), ("min_spp", 100),
                               ("transmission_depth", 0), ("diffuse_depth", 0), ("glossy_depth", 0), ("denoise", "strong"), ("denoise", "light"), ("width", True), ("max_depth", 100000),
                               ("transmission_depth", 1000000), ("threads", 1000), ("clamp", 1e30), ("adaptive", 1e9), ("adaptive", 1e-30), ("time_limit", 1e-9), ("seed", 1.5), ("width", 3.7))
            P("render_%s_%s" % (k, str(v)[:12]), "render." + k, v, "any" if legal else "warn", big=big, cmd="render" if k == "denoise" else "render")
    C("render_1x1", lambda s: setp(setp(s, "render.width", 1), "render.height", 1), "any")
    C("render_1x1_denoise_post", lambda s: (setp(setp(setp(s, "render.width", 1), "render.height", 1), "render.denoise", "auto"), s["post"].update(bloom=1, sharpen=1, vignette=1, chromatic_aberration=1, glare_streaks=1, grain=1))[0], "any")
    C("render_3x1_denoise_post", lambda s: (setp(setp(setp(s, "render.width", 3), "render.height", 1), "render.denoise", "strong"), s["post"].update(bloom=1, sharpen=1))[0], "any")
    C("render_huge_spp_time_limit", lambda s: (s["render"].update(spp=2000000000, min_spp=1, time_limit=1.0),)[0] and s or s, "any", wall=45)
    C("render_huge_spp_adaptive_time_limit", lambda s: (s["render"].update(spp=1000000, min_spp=1, adaptive=1e-9, time_limit=0.5, threads=2),) and s, "any", wall=45)
    C("render_huge_minspp_time_limit", lambda s: (s["render"].update(spp=100000000, min_spp=100000000, time_limit=1.0),) and s, "any", wall=45)
    # ---- camera
    cam = {"pos": [[0, 0, 0.12], "x", 5, [1, 2], [], ["a", "b", "c"], [0, -1e30, 0], [None, None, None], [[1], [2], [3]], {"x": 1}],
           "target": [[0, -1.6, 0.55], "x", [1], [0, -1.6, 1e30]],
           "up": [[0, 0, 0], [0, 1.6, -0.43], "z", [0, 0, -1], [1e30, 0, 0]],
           "fov": [0, -10, 180, 179.99, 360, 1e9, 1e-9, "wide", [24]], "focal_mm": [0, -50, 1e9, 1e-9, "x"], "sensor_height_mm": [0, -24, 1e9],
           "fstop": [0, -2, 1e-9, 1e9, "f/2"], "aperture": [-1, 1e9, 100, "x"], "focus_dist": [0, -1, 1e-30, 1e30, "x"],
           "focus_point": [[0, -1.6, 0.55], [0, -10, 0], "x", 5], "blades": [1, 2, -3, 1000000, 2.5, "six"], "blade_rotation": [1e9, "x"],
           "shift": [[1e9, 1e9], [0], "x", 5, [None, None]], "clip_near": [-1, 1e9, "x"], "roll": [1e9, 36000000, "x"],
           "type": ["fisheye", 5, "ORTHO", None], "ortho_height": [0, -1, 1e-30, 1e30]}
    legal = {("fov", 179.99), ("fov", 1e-9), ("blades", 2.5), ("up", "[0, 0, -1]"), ("roll", 1e9), ("roll", 36000000), ("blade_rotation", 1e9), ("clip_near", 1e9), ("focus_dist", 1e30),
             ("focus_point", "[0, -10, 0]"), ("target", "[0, -1.6, 1e+30]"), ("focal_mm", 1e9), ("focal_mm", 1e-9), ("sensor_height_mm", 1e9), ("fstop", 1e9), ("ortho_height", 1e30), ("up", "[1e+30, 0, 0]")}
    for k, vals in cam.items():
        for v in vals:
            def m(s, k=k, v=v):
                if k in ("ortho_height",): s["camera"]["type"] = "ortho"
                if k in ("fstop", "focus_dist", "focus_point", "blades", "blade_rotation"): s["camera"].setdefault("fstop", 2.0)
                if k in ("focal_mm", "sensor_height_mm"): s["camera"].pop("fov", None); s["camera"].setdefault("focal_mm", 50)
                return setp(s, "camera." + k, v)
            key = (k, v if isinstance(v, (int, float, str)) else json.dumps(v))
            C("camera_%s_%s" % (k, json.dumps(v)[:16]), m, "any" if key in legal else "warn", quick=True)
    C("camera_pos_eq_target_ortho", lambda s: (s["camera"].update(type="ortho", target=s["camera"]["pos"]),) and s, "warn")
    C("camera_inside_sphere", lambda s: setp(s, "camera.pos", [0, 0, 0.13]), "any")
    C("camera_below_floor_looking_up", lambda s: setp(s, "camera.pos", [0, 0, -3]), "any")
    for v in ({"normal": [0, 0, 0]}, {"point": "x", "normal": "y"}, {}, {"normal": [1e30, 0, 0], "point": [1e30, 0, 0]}, {"normal": [0, 0, 1], "point": [0, 0, 1e9]}, {"normal": [1], "point": [1]}):
        P("clip_plane_%s" % json.dumps(v)[:30], "clip_plane", v, "any" if v.get("normal") in ([0, 0, 1], [1e30, 0, 0]) else "warn")
    # ---- materials
    mat = {"name": [5, None, "", "x" * 500, ["a"]], "base": ["red", [1, 0], [-1, -1, -1], [1e30, 1e30, 1e30], 5, [[1, 1, 1]], [None, 1, 1], {"r": 1}],
           "roughness": [-1, 0, 50, "rough", [0.5], 1e-30], "metallic": [-1, 7, "x"], "specular": [-3, 1e9, "x"], "specular_tint": [[-1, -1, -1], "x"],
           "ior": [0, -1, 1, 1e-9, 1e9, "glass", 0.5], "transmission": [-1, 5, "x"], "absorption_dist": [0, -1, 1e-30, 1e30, "x"],
           "absorption_color": [[0, 0, 0], [-1, -1, -1], [5, 5, 5], "x", [1, 1, 1]], "anisotropy": [5, -5, "x"], "aniso_dir": [[0, 0, 0], "x", [1e30, 0, 0]],
           "clearcoat": [-1, 50, "x"], "clearcoat_roughness": [0, -1, 50], "sheen": [-1, 50], "sheen_roughness": [0, -1, 50], "sheen_tint": [[-1, -1, -1]],
           "subsurface": [-1, 5, "x"], "sss_radius": [[0, 0, 0], [-1, -1, -1], [1e30, 1e30, 1e30], [1e-30] * 3, "x", 0],
           "thin_film": [-100, 1e9, 1e-9, "x"], "thin_film_ior": [0, -1, 1e9, 1],
           "emission": [[-1, -1, -1], [1e30, 1e30, 1e30], "x", [1e38, 1e38, 1e38]], "emission_strength": [-1, 1e30, "x"], "opacity": [0, -1, 5, "x", 1e-30],
           "thin": ["x", 5, None], "shadow_catcher": ["x", 5], "no_shadow": ["x"], "camera_invisible": ["x", True],
           "procs": ["x", 5, {}, [5], ["x"], [None], [{}], [{"type": 5}], [{"type": "nonexistent_layer"}], [{"type": "noise", "bogus_param": 1}],
                     [{"type": "noise", "scale": "big"}], [{"type": "noise", "scale": [1] * 100}], [{"type": "noise", "scale": []}], [{"type": "noise", "scale": 0}],
                     [{"type": "noise", "scale": [None, "x", {}]}], [{"type": "noise"}] * 7, [{"type": "noise"}] * 100, [{"type": "image", "texture": 5}],
                     [{"type": "image", "texture": -1}], [{"type": "image", "texture": 1e9}], [{"type": "image", "texture": 0.5}], [{"type": "decal", "texture": 99}],
                     [{"type": "lcd_screen", "texture": 7}], [{"type": "image"}]]}
    mlegal = {("roughness", 0), ("roughness", 1e-30), ("ior", 1), ("clearcoat_roughness", 0), ("sheen_roughness", 0), ("opacity", 0), ("opacity", 1e-30), ("camera_invisible", True),
              ("absorption_dist", 1e30), ("absorption_color", "[1, 1, 1]"), ("thin_film", 1e-9), ("thin_film_ior", 1), ("ior", 1e9), ("specular", 1e9), ("base", 5), ("sss_radius", 0),
              ("procs", '[{"type": "noise", "scale": 0}]'), ("procs", '[{"type": "image"}]'), ("procs", '[{"type": "noise", "scale": []}]'), ("thin", 5), ("shadow_catcher", 5),
              ("absorption_dist", 1e-30), ("absorption_color", "[0, 0, 0]"), ("emission", "[1e+30, 1e+30, 1e+30]"), ("emission_strength", 1e30), ("emission", "[1e+38, 1e+38, 1e+38]"),
              ("base", "[1e+30, 1e+30, 1e+30]"), ("sss_radius", "[1e+30, 1e+30, 1e+30]"), ("sss_radius", "[1e-30, 1e-30, 1e-30]"), ("aniso_dir", "[1e+30, 0, 0]"),
              ("thin_film", 1e9), ("thin_film_ior", 1e9), ("procs", "[]")}
    for k, vals in mat.items():
        for v in vals:
            def m(s, k=k, v=v):
                d = s["materials"][1]
                if k in ("absorption_dist", "absorption_color", "ior", "thin"): d["transmission"] = 1.0; d["roughness"] = 0.0
                if k in ("sss_radius",): d["subsurface"] = 1.0
                if k in ("aniso_dir",): d["anisotropy"] = 0.8; d["metallic"] = 1
                if k in ("clearcoat_roughness",): d["clearcoat"] = 1
                if k in ("sheen_roughness", "sheen_tint"): d["sheen"] = 1
                if k in ("thin_film_ior",): d["thin_film"] = 400
                if k in ("emission_strength",): d["emission"] = [1, 1, 1]
                d[k] = v; return s
            key = (k, v if isinstance(v, (int, float, str)) and not isinstance(v, bool) else json.dumps(v))
            C("material_%s_%s" % (k, json.dumps(v)[:22]), m, "any" if key in mlegal or (k, v) == ("camera_invisible", True) else "warn")
    P("material_entry_string", "materials.1", "steel"); P("material_entry_number", "materials.1", 5); P("material_entry_null", "materials.1", None)
    C("material_duplicate_names", lambda s: setp(s, "materials.1.name", "floor"), "any")
    C("material_200", lambda s: (s["materials"].extend({"name": "m%d" % i, "procs": [{"type": "noise"}]} for i in range(200)),) and s, "any")
    C("material_nan_emission_sphere_light", lambda s: (s["materials"][1].update(emission=[1e38, 1e38, 1e38], emission_strength=1e38),) and s, "any")
    # ---- textures
    for name, v in (("missing", [{"file": "nope.png"}]), ("dir", [{"file": OUT}]), ("text", [{"file": f["txt_png"]}]), ("zero_bytes", [{"file": f["zero_png"]}]), ("truncated", [{"file": f["trunc_png"]}]),
                    ("no_file_key", [{}]), ("file_number", [{"file": 5}]), ("entry_string", ["quad.png"]), ("hdr_garbage", [{"file": f["hdr_garbage"]}]), ("hdr_neg_size", [{"file": f["hdr_neg"]}]),
                    ("npy_as_texture", [{"file": f["grid_ok"]}])):
        C("texture_" + name, lambda s, v=v: (s.update(textures=v), s["materials"][1].update(procs=[{"type": "image", "texture": 0}]))[0] or s)
    # ---- models
    for name in ("empty", "garbage", "text", "header_only", "trunc_json", "trunc_bin", "bad_len", "neg_len", "bad_json", "no_meshes", "empty_scene", "idx_oob", "idx_count_big", "pos_count_big",
                 "degenerate", "nan_pos", "huge_pos", "idx_not_mult3", "bufferview_oob", "accessor_oob", "node_mesh_oob", "node_cycle", "mat_oob_zero_matrix", "wrong_types"):
        C("glb_" + name, lambda s, name=name: setp(s, "models", [{"file": f[name]}]), "warn")
        C("info_glb_" + name, f[name], "any", cmd="info", quick=False)
    C("glb_only_degenerate_nothing_else", lambda s: (s.update(models=[{"file": f["degenerate"]}], primitives=[]),) and s, "any")
    C("glb_missing_file", lambda s: setp(s, "models", [{"file": "does_not_exist.glb"}]), "err")
    C("glb_file_is_dir", lambda s: setp(s, "models", [{"file": OUT}]), "err")
    C("glb_no_file_key", lambda s: setp(s, "models", [{}]), "warn")
    C("glb_file_number", lambda s: setp(s, "models", [{"file": 5}]), "warn")
    for name, v in (("len5", [1, 2, 3, 4, 5]), ("zeros", [0] * 16), ("strings", ["a"] * 16), ("huge", [1e30] * 16), ("nulls", [None] * 16), ("scalar", 3), ("string", "identity"), ("len12", [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]),
                    ("nested", [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]), ("negscale", [-1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])):
        C("glb_transform_" + name, lambda s, v=v: setp(s, "models", [{"file": f["good"], "transform": v}]), "any" if name in ("len12", "negscale", "huge") else "warn")
        C("glb_node_transform_" + name, lambda s, v=v: setp(s, "models", [{"file": f["good"], "nodes": {"n": {"transform": v}}}]), "any" if name in ("len12", "negscale", "huge") else "warn", quick=False)
    for name, v in (("material_unknown", {"material": "nope"}), ("material_number", {"material": 5}), ("material_map_string", {"material_map": "x"}), ("material_map_unknown", {"material_map": {"gm": "nope"}}),
                    ("material_map_number", {"material_map": {"gm": 5}}), ("nodes_string", {"nodes": "x"}), ("nodes_list", {"nodes": [1, 2]}), ("node_entry_string", {"nodes": {"n": "hide"}}),
                    ("node_unknown", {"nodes": {"no_such_node": {"hide": True}}}), ("node_material_unknown", {"nodes": {"n": {"material": "nope"}}}), ("node_hide_string", {"nodes": {"n": {"hide": "yes"}}}),
                    ("all_hidden", {"nodes": {"n": {"hide": True}}})):
        C("glb_" + name, lambda s, v=v: setp(s, "models", [dict({"file": f["good"]}, **v)]), "any" if name == "all_hidden" else "warn")
    # ---- primitives
    for name, v in (("unknown_type", {"type": "torus", "pos": [0, 0, 0]}), ("no_type", {"pos": [0, 0, 0]}), ("type_number", {"type": 5}), ("string", "sphere"),
                    ("sphere_r0", {"type": "sphere", "radius": 0, "material": "m"}), ("sphere_rneg", {"type": "sphere", "radius": -1, "material": "m"}), ("sphere_rhuge", {"type": "sphere", "radius": 1e20, "material": "m"}),
                    ("sphere_rtiny", {"type": "sphere", "radius": 1e-30, "material": "m"}), ("sphere_rstr", {"type": "sphere", "radius": "big", "material": "m"}), ("sphere_no_material", {"type": "sphere", "radius": 0.1}),
                    ("sphere_bad_material", {"type": "sphere", "radius": 0.1, "material": "nope"}), ("sphere_material_num", {"type": "sphere", "radius": 0.1, "material": 5}),
                    ("sphere_pos_str", {"type": "sphere", "radius": 0.1, "pos": "origin", "material": "m"}), ("sphere_pos_huge", {"type": "sphere", "radius": 0.1, "pos": [1e30, 0, 0], "material": "m"}),
                    ("plane_size0", {"type": "plane", "size": [0, 0], "material": "m"}), ("plane_size_neg", {"type": "plane", "size": [-1, -1], "material": "m"}), ("plane_size_scalar", {"type": "plane", "size": 3, "material": "m"}),
                    ("plane_size_huge", {"type": "plane", "size": [1e30, 1e30], "material": "m"}), ("plane_size_str", {"type": "plane", "size": "big", "material": "m"}), ("plane_size_1elem", {"type": "plane", "size": [1], "material": "m"}),
                    ("box_size0", {"type": "box", "size": [0, 0, 0], "material": "m"}), ("box_size_neg", {"type": "box", "size": [-1, -1, -1], "material": "m"}), ("box_flat", {"type": "box", "size": [1, 1, 0], "material": "m"}),
                    ("box_size_2elem", {"type": "box", "size": [1, 1], "material": "m"}), ("box_yaw_str", {"type": "box", "size": [0.1, 0.1, 0.1], "yaw": "left", "material": "m"}),
                    ("cyc_zero", {"type": "cyc", "width": 0, "depth": 0, "front": 0, "height": 0, "radius": 0, "material": "m"}), ("cyc_radius_gt_size", {"type": "cyc", "width": 1, "depth": 0.1, "front": 0.1, "height": 0.1, "radius": 50, "material": "m"}),
                    ("cyc_neg", {"type": "cyc", "width": -6, "depth": -2, "front": -3, "height": -3, "radius": -0.8, "material": "m"}), ("cyc_default", {"type": "cyc", "material": "m"})):
        ok = name in ("sphere_rtiny", "plane_size_scalar", "plane_size_huge", "box_flat", "cyc_default", "sphere_pos_huge", "sphere_rhuge")
        C("prim_" + name, lambda s, v=v: (s["primitives"].append(v),) and s, "any" if ok else "warn")
    C("prim_none_at_all", lambda s: setp(s, "primitives", []), "any")
    C("prim_only_degenerate", lambda s: setp(s, "primitives", [{"type": "sphere", "radius": 0, "material": "m"}]), "warn")
    # ---- lights
    L0 = {"type": "rect", "pos": [-0.9, -1.2, 1.5], "target": [0, 0, 0.1], "size": [0.8, 0.8], "power": 90}
    lights = [("rect_size0", dict(L0, size=[0, 0])), ("rect_size_0x1", dict(L0, size=[0, 1])), ("rect_size_neg", dict(L0, size=[-1, -1])), ("rect_size_scalar0", dict(L0, size=0)), ("rect_size_str", dict(L0, size="big")),
              ("rect_size_1elem", dict(L0, size=[1])), ("rect_size_huge", dict(L0, size=[1e20, 1e20])), ("rect_size_tiny", dict(L0, size=[1e-20, 1e-20])), ("rect_pos_eq_target", dict(L0, target=L0["pos"])),
              ("rect_power0", dict(L0, power=0)), ("rect_power_neg", dict(L0, power=-100)), ("rect_power_huge", dict(L0, power=1e30)), ("rect_power_str", dict(L0, power="bright")),
              ("rect_color_neg", dict(L0, color=[-1, -1, -1])), ("rect_color_str", dict(L0, color="white")), ("rect_color_scalar", dict(L0, color=2)), ("rect_spread0", dict(L0, spread=0)),
              ("rect_spread_neg", dict(L0, spread=-1)), ("rect_spread_huge", dict(L0, spread=1e9)), ("rect_spread_tiny", dict(L0, spread=1e-9)), ("rect_style_unknown", dict(L0, style="hexagon")), ("rect_style_number", dict(L0, style=5)),
              ("rect_roll_huge", dict(L0, roll=1e9)), ("rect_pos_str", dict(L0, pos="above")), ("rect_no_pos", {"type": "rect"}), ("rect_camera_visible", dict(L0, camera_visible=True, pos=[0, 1, 0.3], target=[0, 0, 0.3])),
              ("rect_radiance_str", dict(L0, radiance="x")), ("rect_radiance_neg", dict(L0, radiance=[-5, -5, -5])),
              ("disk_r0", {"type": "disk", "pos": [0, -1, 1], "target": [0, 0, 0], "radius": 0, "power": 50}), ("disk_rneg", {"type": "disk", "pos": [0, -1, 1], "target": [0, 0, 0], "radius": -1, "power": 50}),
              ("sphere_r0", {"type": "sphere", "pos": [0, -1, 1], "radius": 0, "power": 50}), ("sphere_rneg", {"type": "sphere", "pos": [0, -1, 1], "radius": -0.5, "power": 50}),
              ("sphere_rhuge", {"type": "sphere", "pos": [0, -1, 1], "radius": 1e20, "power": 50}), ("sphere_contains_camera", {"type": "sphere", "pos": [0, -1.6, 0.55], "radius": 0.5, "power": 50}),
              ("point_r0", {"type": "point", "pos": [0, -1, 1], "power": 50}), ("point_rneg", {"type": "point", "pos": [0, -1, 1], "radius": -1, "power": 50}), ("point_on_surface", {"type": "point", "pos": [0, 0, 0], "power": 50}),
              ("point_at_camera", {"type": "point", "pos": [0, -1.6, 0.55], "power": 50}), ("point_far", {"type": "point", "pos": [1e30, 0, 0], "power": 50}),
              ("spot_cone0", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "cone": 0, "power": 50}), ("spot_cone180", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "cone": 180, "power": 50}),
              ("spot_cone360", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "cone": 360, "power": 50}), ("spot_cone_neg", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "cone": -10, "power": 50}),
              ("spot_blend5", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "blend": 5, "power": 50}), ("spot_blend_neg", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "blend": -1, "power": 50}),
              ("spot_blend0", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "blend": 0, "power": 50}), ("spot_pos_eq_target", {"type": "spot", "pos": [0, -1, 1], "target": [0, -1, 1], "power": 50}),
              ("spot_gobo_unknown", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "gobo": "dinosaur", "power": 50}), ("spot_gobo_scale0", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "gobo": "blinds", "gobo_scale": 0, "power": 50}),
              ("spot_gobo_scale_neg", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "gobo": "leaves", "gobo_scale": -1, "gobo_soft": 50, "power": 50}), ("spot_radius_neg", {"type": "spot", "pos": [0, -1, 1], "target": [0, 0, 0], "radius": -1}),
              ("sun_dir0", {"type": "sun", "dir": [0, 0, 0]}), ("sun_dir_str", {"type": "sun", "dir": "down"}), ("sun_no_dir", {"type": "sun"}), ("sun_angle0", {"type": "sun", "dir": [0, 0, -1], "angle": 0}),
              ("sun_angle180", {"type": "sun", "dir": [0, 0, -1], "angle": 180}), ("sun_angle360", {"type": "sun", "dir": [0, 0, -1], "angle": 360}), ("sun_angle_neg", {"type": "sun", "dir": [0, 0, -1], "angle": -5}),
              ("sun_irr_neg", {"type": "sun", "dir": [0, 0, -1], "irradiance": -3}), ("sun_irr_huge", {"type": "sun", "dir": [0, 0, -1], "irradiance": 1e30}), ("sun_up", {"type": "sun", "dir": [0, 0, 1]}),
              ("sun_gobo", {"type": "sun", "dir": [0, 0, -1], "gobo": "window", "gobo_scale": 0}),
              ("type_unknown", {"type": "laser", "pos": [0, 0, 1]}), ("type_number", {"type": 5}), ("no_type", {"pos": [0, -1, 1], "power": 50}), ("entry_string", "softbox"), ("entry_number", 5), ("entry_null", None), ("entry_empty", {})]
    lok = {"rect_power0", "rect_size_huge", "rect_camera_visible", "rect_roll_huge", "point_r0", "spot_cone180", "spot_blend0", "sun_angle0", "sun_up", "sun_no_dir", "rect_no_pos", "no_type", "entry_empty",
           "sphere_contains_camera", "point_on_surface", "point_at_camera", "point_far", "rect_power_huge", "sun_irr_huge", "rect_spread_huge", "rect_spread_tiny", "sphere_rhuge", "rect_size_tiny", "rect_color_scalar", "rect_size_scalar0"}
    for name, v in lights:
        C("light_" + name, lambda s, v=v: setp(s, "lights", [v]), "any" if name in lok else "warn")
        if name in ("rect_size0", "sphere_r0", "disk_r0", "spot_pos_eq_target", "sun_dir0", "rect_pos_eq_target", "spot_cone0", "sun_angle180", "sphere_rneg", "rect_spread0", "spot_gobo_scale0", "rect_size_0x1"):
            C("light_" + name + "_in_fog", lambda s, v=v: (s.update(lights=[v, L0], volumes=[{"type": "fog", "density": 0.5}]),) and s, "warn", quick=False)
            C("light_" + name + "_glossy_visible", lambda s, v=v: (s.update(lights=[dict(v, camera_visible=True)] if isinstance(v, dict) else [v]), s["materials"][0].update(metallic=1, roughness=0.05))[0] or s, "warn", quick=False)
    C("light_none_black_env", lambda s: (s.update(lights=[], env={"type": "color", "color": [0, 0, 0]}),) and s, "any")
    C("light_none_black_env_auto_exposure", lambda s: (s.update(lights=[], env={"type": "color", "color": [0, 0, 0]}, post={"auto_exposure": True, "bloom": 1}),) and s, "any")
    C("light_500", lambda s: setp(s, "lights", [dict(L0, pos=[i * 0.01 - 2, -1, 1], power=1) for i in range(500)]), "any")
    C("light_all_zero_power", lambda s: setp(s, "lights", [dict(L0, power=0), {"type": "sun", "dir": [0, 0, -1], "irradiance": 0}, {"type": "point", "power": 0}]), "any")
    # ---- env
    envs = [("type_unknown", {"type": "nebula"}), ("type_number", {"type": 5}), ("hdr_missing", {"type": "hdr", "file": "nope.hdr"}), ("hdr_no_file", {"type": "hdr"}), ("hdr_garbage", {"type": "hdr", "file": f["hdr_garbage"]}),
            ("hdr_neg_size", {"type": "hdr", "file": f["hdr_neg"]}), ("hdr_text", {"type": "hdr", "file": f["txt_png"]}), ("hdr_dir", {"type": "hdr", "file": OUT}), ("hdr_png", {"type": "hdr", "file": os.path.join(ASSETS, "quad.png")}),
            ("strength_neg", {"type": "color", "color": [1, 1, 1], "strength": -1}), ("strength_huge", {"type": "sky", "strength": 1e30}), ("strength0", {"type": "studio", "strength": 0}), ("strength_str", {"type": "sky", "strength": "bright"}),
            ("color_neg", {"type": "color", "color": [-1, -1, -1]}), ("color_str", {"type": "color", "color": "blue"}), ("color_scalar", {"type": "color", "color": 0.5}), ("gradient_neg", {"type": "gradient", "top": [-1, -1, -1], "bottom": "x"}),
            ("rotation_huge", {"type": "sky", "rotation": 1e30}), ("rotation_str", {"type": "sky", "rotation": "north"}), ("bg_mode_unknown", {"type": "sky", "background": {"mode": "plaid"}}),
            ("bg_string", {"type": "sky", "background": "white"}), ("bg_backplate_missing", {"type": "sky", "background": {"mode": "backplate", "file": "nope.png"}}), ("bg_backplate_no_file", {"type": "sky", "background": {"mode": "backplate"}}),
            ("bg_blur_huge", {"type": "sky", "background": {"mode": "blur", "blur": 1e9}}), ("bg_blur_neg", {"type": "sky", "background": {"mode": "blur", "blur": -1}}), ("bg_strength_neg", {"type": "sky", "background": {"mode": "env", "strength": -5}}),
            ("bg_transparent", {"type": "sky", "background": {"mode": "transparent"}}), ("black_no_lights", {"type": "color", "color": [0, 0, 0]}),
            ("res_zero", {"type": "sky", "resolution": 0, "width": 0, "height": 0, "size": 0}), ("res_huge", {"type": "sky", "resolution": 100000000, "width": 100000000, "height": 100000000})] + \
           [("proc_" + t, {"type": t}) for t in ("studio", "sky", "overcast", "golden_hour", "sunset", "night", "room", "museum", "workshop")] + \
           [("proc_%s_extreme" % t, {"type": t, "strength": 1e6, "rotation": -1e6, "sun_elevation": 1e9, "sun_azimuth": -1e9, "turbidity": -5, "elevation": 400, "azimuth": 1e9, "size": -1, "intensity": -1, "color": [-1, 1e9, 0]}) for t in ("studio", "sky", "sunset", "room")]
    eok = {"strength0", "color_scalar", "rotation_huge", "bg_transparent", "black_no_lights", "bg_blur_huge", "strength_huge", "hdr_png", "res_zero", "res_huge"} | {n for n, _ in envs if n.startswith("proc_")}
    for name, v in envs:
        C("env_" + name, lambda s, v=v: (s.update(env=v), s["materials"][1].update(metallic=1, roughness=0.1))[0] or s, "any" if name in eok else "warn", quick=not name.startswith("proc_") or name in ("proc_sky", "proc_studio_extreme"))
    # ---- volumes
    V0 = {"type": "fog", "density": 0.5, "albedo": 0.9}
    G0 = {"type": "grid", "file": f["grid_ok"], "density": 5, "bmin": [-0.3, -0.3, 0], "bmax": [0.3, 0.3, 0.5]}
    PR = {"type": "procedural", "shape": "plume", "center": [0, 0, 0], "size": 0.4, "resolution": 16, "density": 8}
    vols = [("type_unknown", {"type": "plasma"}), ("type_number", {"type": 5}), ("no_type", {"density": 1}), ("entry_string", "fog"), ("entry_number", 5), ("entry_null", None), ("entry_list", [1, 2]), ("entry_empty", {}),
            ("fog_density_neg", dict(V0, density=-1)), ("fog_density_huge", dict(V0, density=1e30)), ("fog_density0", dict(V0, density=0)), ("fog_density_str", dict(V0, density="thick")), ("fog_density_tiny", dict(V0, density=1e-30)),
            ("fog_albedo_5", dict(V0, albedo=5)), ("fog_albedo_neg", dict(V0, albedo=[-1, -1, -1])), ("fog_albedo_str", dict(V0, albedo="white")), ("fog_g_1", dict(V0, g=1)), ("fog_g_m1", dict(V0, g=-1)), ("fog_g_5", dict(V0, g=5)), ("fog_g_str", dict(V0, g="x")),
            ("fog_bounds_inverted", dict(V0, bmin=[1, 1, 1], bmax=[-1, -1, -1])), ("fog_bounds_empty", dict(V0, bmin=[0, 0, 0], bmax=[0, 0, 0])), ("fog_bounds_flat", dict(V0, bmin=[-1, -1, 0.2], bmax=[1, 1, 0.2])),
            ("fog_bounds_huge", dict(V0, bmin=[-1e30] * 3, bmax=[1e30] * 3)), ("fog_bounds_str", dict(V0, bmin="a", bmax="b")), ("fog_bmin_only", dict(V0, bmin=[0, 0, 0])), ("fog_bounds_2elem", dict(V0, bmin=[0, 0], bmax=[1, 1])),
            ("fog_falloff_neg", dict(V0, height_falloff=-50)), ("fog_falloff_huge", dict(V0, height_falloff=1e30)), ("fog_falloff_tiny", dict(V0, height_falloff=1e-30)), ("fog_height_ref_huge", dict(V0, height_falloff=1, height_ref=1e30)),
            ("fog_noise_scale0", dict(V0, noise_amount=1, noise_scale=0)), ("fog_noise_scale_neg", dict(V0, noise_amount=5, noise_scale=-1, noise_octaves=-3)), ("fog_noise_octaves_huge", dict(V0, noise_amount=1, noise_octaves=100000000)),
            ("fog_max_steps0", dict(V0, noise_amount=1, max_steps=0)), ("fog_max_steps_huge", dict(V0, noise_amount=1, max_steps=1000000000)), ("fog_max_steps_neg", dict(V0, noise_amount=1, max_steps=-5)),
            ("fog_step_scale0", dict(V0, noise_amount=1, step_scale=0)), ("fog_step_scale_neg", dict(V0, noise_amount=1, step_scale=-1)), ("fog_step_scale_tiny", dict(V0, noise_amount=1, step_scale=1e-30)), ("fog_step_scale_huge", dict(V0, noise_amount=1, step_scale=1e30)),
            ("fog_samples0", dict(V0, samples=0)), ("fog_samples_neg", dict(V0, samples=-4)), ("fog_samples_huge", dict(V0, samples=1000000000)), ("fog_multiscatter_huge", dict(V0, multiscatter=1e9)), ("fog_multiscatter_neg", dict(V0, multiscatter=-1)),
            ("fog_emission_neg", dict(V0, emission=[-1, -1, -1])), ("fog_emission_huge", dict(V0, emission=[1e30] * 3, emission_strength=1e30)), ("fog_emission_vis_unknown", dict(V0, emission=[1, 1, 1], emission_visibility="sometimes")),
            ("fog_ext_tint_neg", dict(V0, extinction_tint=[-1, -1, -1])), ("fog_ext_tint0", dict(V0, extinction_tint=[0, 0, 0])), ("fog_max_distance_neg", dict(V0, max_distance=-1)), ("fog_max_distance0", dict(V0, max_distance=0)),
            ("fog_time_huge", dict(V0, noise_amount=1, time=1e30, noise_speed=[1e30, 0, 0])),
            ("grid_missing_file", dict(G0, file="nope.npy")), ("grid_no_file", {"type": "grid", "bmin": [0, 0, 0], "bmax": [1, 1, 1]}), ("grid_file_number", dict(G0, file=5)), ("grid_file_dir", dict(G0, file=OUT)),
            ("grid_2d", dict(G0, file=f["grid_2d"])), ("grid_4d", dict(G0, file=f["grid_4d"])), ("grid_int64", dict(G0, file=f["grid_i64"])), ("grid_nan", dict(G0, file=f["grid_nan"])), ("grid_inf", dict(G0, file=f["grid_inf"])),
            ("grid_negative", dict(G0, file=f["grid_neg"])), ("grid_zeros", dict(G0, file=f["grid_zero"])), ("grid_empty_axis", dict(G0, file=f["grid_empty"])), ("grid_fortran", dict(G0, file=f["grid_fortran"])),
            ("grid_header_lies", dict(G0, file=f["grid_big_hdr"])), ("grid_truncated", dict(G0, file=f["grid_trunc"])), ("grid_garbage", dict(G0, file=f["npy_garbage"])), ("grid_text", dict(G0, file=f["npy_text"])), ("grid_glb", dict(G0, file=f["good"])),
            ("grid_no_bounds", {"type": "grid", "file": f["grid_ok"]}), ("grid_bounds_inverted", dict(G0, bmin=[1, 1, 1], bmax=[-1, -1, -1])), ("grid_bounds_empty", dict(G0, bmin=[0, 0, 0], bmax=[0, 0, 0])),
            ("grid_interp_unknown", dict(G0, interp="cubic")), ("grid_emission_file_missing", dict(G0, emission_file="nope.npy", emission=[1, 1, 1])), ("grid_emission_file_shape", dict(G0, emission_file=f["grid_2d"], emission=[1, 1, 1])),
            ("grid_temperature_missing", dict(G0, temperature_file="nope.npy", blackbody=True)), ("grid_blackbody_no_file", dict(G0, blackbody=True)), ("grid_temperature_nan", dict(G0, temperature_file=f["grid_nan"], blackbody=True)),
            ("grid_temperature_neg", dict(G0, temperature_file=f["grid_neg"], blackbody=True, temperature_scale=-1)), ("grid_temperature_huge", dict(G0, temperature_file=f["grid_ok"], blackbody=True, temperature_scale=1e30)),
            ("grid_detail_noise_bad", dict(G0, detail_noise={"amount": 50, "scale": 0, "octaves": -1, "offset": "x"})), ("grid_detail_noise_str", dict(G0, detail_noise="lots")),
            ("grid_density_neg", dict(G0, density=-5)), ("grid_density_huge", dict(G0, density=1e30)),
            ("proc_shape_unknown", dict(PR, shape="tornado")), ("proc_shape_number", dict(PR, shape=5)), ("proc_res0", dict(PR, resolution=0)), ("proc_res_neg", dict(PR, resolution=-16)), ("proc_res_huge", dict(PR, resolution=100000)),
            ("proc_size0", dict(PR, size=0)), ("proc_size_neg", dict(PR, size=[-1, -1, -1])), ("proc_size_str", dict(PR, size="big")), ("proc_size_huge", dict(PR, size=1e30)), ("proc_no_size", {"type": "procedural", "shape": "cloud"}),
            ("proc_turbulence_huge", dict(PR, turbulence=1e9, noise_scale=0)), ("proc_wind_huge", dict(PR, wind=[1e30, 1e30])), ("proc_wind_str", dict(PR, wind="strong")), ("proc_temperature_neg", dict(PR, shape="flame", temperature=-1000)),
            ("proc_temperature_huge", dict(PR, shape="flame", temperature=1e30)), ("proc_center_str", dict(PR, center="middle"))] + \
           [("proc_%s_ok" % sh, dict(PR, shape=sh)) for sh in ("plume", "cloud", "wisp", "sphere_puff", "layer", "flame")]
    vok = {"fog_density0", "fog_density_tiny", "fog_g_1", "fog_g_m1", "fog_bounds_huge", "fog_falloff_tiny", "fog_falloff_huge", "fog_height_ref_huge", "fog_bmin_only", "fog_ext_tint0", "fog_emission_huge", "entry_empty", "no_type",
           "grid_zeros", "fog_density_huge", "grid_density_huge", "proc_size_huge", "proc_no_size", "fog_time_huge", "fog_step_scale_huge", "fog_step_scale_tiny", "fog_noise_octaves_huge", "fog_max_steps_huge", "fog_samples_huge",
           "fog_multiscatter_huge", "proc_turbulence_huge", "proc_wind_huge", "proc_res_huge", "fog_falloff_neg", "fog_max_distance0", "proc_temperature_huge", "grid_temperature_huge"} | {n for n, _ in vols if n.endswith("_ok")}
    for name, v in vols:
        C("volume_" + name, lambda s, v=v: (s.update(volumes=[v]), s["lights"].append({"type": "spot", "pos": [0.5, -0.5, 1], "target": [0, 0, 0], "cone": 30, "power": 100}))[0] or s, "any" if name in vok else "warn")
    C("volume_40_overlapping", lambda s: setp(s, "volumes", [dict(V0, density=0.05, noise_amount=0.5)] * 40), "any")
    C("volume_camera_inside_grid", lambda s: (s.update(volumes=[dict(G0, bmin=[-3, -3, -1], bmax=[3, 3, 3])]),) and s, "any")
    # ---- particles
    parts = [("file_missing", {"file": "nope.npy"}), ("file_number", {"file": 5}), ("file_dir", {"file": OUT}), ("file_1d", {"file": f["p_1d"]}), ("file_3col", {"file": f["p_3col"]}), ("file_16col", {"file": f["p_16col"]}),
             ("file_5col", {"file": f["p_5col"]}), ("file_empty", {"file": f["p_empty"]}), ("file_3d", {"file": f["p_3d"]}), ("file_int", {"file": f["p_int"]}), ("file_nan", {"file": f["p_nan"]}), ("file_inf", {"file": f["p_inf"]}),
             ("file_bad_values", {"file": f["p_badvals"], "materials": ["m"]}), ("file_fortran", {"file": f["p_fortran"]}), ("file_truncated", {"file": f["p_trunc"]}), ("file_garbage", {"file": f["npy_garbage"]}), ("file_text", {"file": f["npy_text"]}),
             ("file_grid_shape", {"file": f["grid_ok"]}), ("file_glb", {"file": f["good"]}),
             ("materials_unknown", {"file": f["p_ok"], "materials": ["nope"]}), ("materials_string", {"file": f["p_ok"], "materials": "m"}), ("materials_numbers", {"file": f["p_ok"], "materials": [1, 2]}), ("materials_empty", {"file": f["p_ok"], "materials": []}),
             ("materials_100", {"file": f["p_ok"], "materials": ["m"] * 100}), ("emit_lights_neg", {"file": f["p_ok"], "materials": ["m"], "emit_lights": -1}), ("emit_lights_huge", {"items": [{"pos": [0, 0, 0.4], "radius": 0.02, "emission": 5}], "materials": ["m"], "emit_lights": 1000000000}),
             ("emit_lights_no_emitters", {"file": f["p_ok"], "materials": ["m"], "emit_lights": 4}), ("light_radius0", {"items": [{"pos": [0, 0, 0.4], "radius": 0.02, "emission": 5}], "emit_lights": 2, "light_radius": 0, "light_scale": -1}),
             ("palette0", {"items": [{"pos": [0, 0, 0.4], "radius": 0.05, "color": [1, 0, 0]}], "palette": 0}), ("palette_neg", {"items": [{"pos": [0, 0, 0.4], "radius": 0.05, "color": [1, 0, 0]}], "palette": -5}),
             ("palette_huge", {"items": [{"pos": [0, 0, 0.4], "radius": 0.05, "color": [1, 0, 0]}], "palette": 1000000000}), ("min_pixels_neg", {"file": f["p_ok"], "min_pixels": -1}), ("min_pixels_huge", {"file": f["p_ok"], "min_pixels": 1e9}),
             ("scale0", {"file": f["p_ok"], "scale": 0}), ("scale_neg", {"file": f["p_ok"], "scale": -1}), ("scale_huge", {"file": f["p_ok"], "scale": 1e30}), ("radius_scale0", {"file": f["p_ok"], "radius_scale": 0}), ("radius_scale_neg", {"file": f["p_ok"], "radius_scale": -1}),
             ("offset_str", {"file": f["p_ok"], "offset": "up"}), ("color_scale_neg", {"file": f["p_ok"], "color_scale": [-1, -1, -1], "alpha_scale": -1, "emission_scale": -1}),
             ("items_string", {"items": "sphere"}), ("items_number", {"items": 5}), ("items_junk", {"items": [5, "x", None, [], {}]}), ("item_type_unknown", {"items": [{"type": "cube", "pos": [0, 0, 0.3], "radius": 0.05}]}),
             ("item_no_pos", {"items": [{"type": "sphere", "radius": 0.05}]}), ("item_r0", {"items": [{"type": "sphere", "pos": [0, 0, 0.3], "radius": 0}]}), ("item_rneg", {"items": [{"type": "sphere", "pos": [0, 0, 0.3], "radius": -1}]}),
             ("item_pos_str", {"items": [{"type": "sphere", "pos": "here", "radius": 0.05}]}), ("item_capsule_zero_axis", {"items": [{"type": "capsule", "pos": [0, 0, 0.3], "b": [0, 0, 0.3], "radius": 0.05}]}),
             ("item_capsule_r2_neg", {"items": [{"type": "capsule", "pos": [0, 0, 0.3], "axis": [0, 0, 0.1], "radius": 0.05, "radius2": -1}]}), ("item_capsule_r2_huge", {"items": [{"type": "capsule", "pos": [0, 0, 0.3], "axis": [0, 0, 0.1], "radius": 0.01, "radius2": 5}]}),
             ("item_disc_zero_normal", {"items": [{"type": "disc", "pos": [0, 0, 0.3], "radius": 0.05, "normal": [0, 0, 0]}]}), ("item_quad_no_axis", {"items": [{"type": "quad", "pos": [0, 0, 0.3], "radius": 0.05}]}),
             ("item_material_oob", {"items": [{"pos": [0, 0, 0.3], "radius": 0.05, "material": 99}], "materials": ["m"]}), ("item_material_neg", {"items": [{"pos": [0, 0, 0.3], "radius": 0.05, "material": -1}], "materials": ["m"]}),
             ("item_material_unknown_name", {"items": [{"pos": [0, 0, 0.3], "radius": 0.05, "material": "nope"}], "materials": ["m"]}), ("item_alpha_neg", {"items": [{"pos": [0, 0, 0.3], "radius": 0.05, "alpha": -1}]}),
             ("item_alpha_0", {"items": [{"pos": [0, 0, 0.3], "radius": 0.05, "alpha": 0}]}), ("item_emission_neg", {"items": [{"pos": [0, 0, 0.3], "radius": 0.05, "emission": -5}]}), ("item_emission_huge", {"items": [{"pos": [0, 0, 0.3], "radius": 0.05, "emission": 1e30}], "emit_lights": 1}),
             ("item_huge", {"items": [{"pos": [0, 0, 0.3], "radius": 1e20}]}), ("item_far", {"items": [{"pos": [1e30, 0, 0], "radius": 0.05}]}), ("item_camera_inside", {"items": [{"pos": [0, -1.6, 0.55], "radius": 0.5}]}),
             ("sets_string", {"sets": "x"}), ("sets_junk", {"sets": [5, "x", None, {"file": "nope.npy"}]}), ("sets_nested", {"sets": [{"sets": [{"sets": []}]}]}), ("empty", {}), ("no_materials_in_scene_ref", {"file": f["p_ok"], "materials": ["floor", "m", "x", "y"]})]
    pok = {"file_empty", "emit_lights_no_emitters", "palette_huge", "min_pixels_huge", "scale_huge", "item_capsule_zero_axis", "item_quad_no_axis", "item_alpha_0", "item_huge", "item_far", "item_camera_inside", "empty", "materials_100",
           "item_emission_huge", "item_no_pos", "light_radius0", "item_capsule_r2_huge", "emit_lights_huge", "materials_empty", "sets_nested"}
    for name, v in parts:
        C("particles_" + name, lambda s, v=v: setp(s, "particles", v), "any" if name in pok else "warn")
    P("particles_list_junk", "particles", [5, "x", None, {}], "warn")
    # ---- post
    posts = {"tonemap": ["bogus", 5, "", None], "exposure": [1e9, -1e9, "bright", 100, -100], "auto_exposure": ["yes", 5], "auto_key": [0, -1, 1e30], "contrast": [0, -1, 1e9, "x"], "saturation": [-5, 1e9, 0],
             "temperature": [1e9, -1e9, "warm"], "tint": [1e9, -1e9], "bloom": [-1, 1e9, "x", 1], "bloom_threshold": [0, -1, 1e30], "bloom_radius": [0, -1, 100, 1e9], "glare_streaks": [-1, 1e9, 1], "vignette": [100, -100, 1e30],
             "chromatic_aberration": [1e9, -1e9, 50], "grain": [1e9, -1], "sharpen": [-5, 1e9], "lift": [[-1, -1, -1], [1e30] * 3, "x", 5], "gain": [[-1, -1, -1], [0, 0, 0], [1e30] * 3, "x"], "gamma": [0, -1, 1e9, "x"],
             "glare_points": [0, -4, 1000000, 3], "glare_length": [0, -1, 1e9], "sharpen_radius": [0, -1, 1e9], "grain_size": [0, -1, 1e9], "white_point": [0, -1, 1e30], "look": ["bogus", 5]}
    pk = {("saturation", 0), ("bloom", 1), ("glare_streaks", 1), ("exposure", 100), ("exposure", -100), ("exposure", 1e9), ("exposure", -1e9), ("bloom_threshold", 0), ("bloom_threshold", 1e30), ("gain", "[0, 0, 0]"),
          ("auto_exposure", 5), ("vignette", 100), ("chromatic_aberration", 50), ("glare_points", 3), ("lift", 5), ("contrast", 1e9), ("saturation", 1e9), ("temperature", 1e9), ("temperature", -1e9), ("tint", 1e9), ("tint", -1e9),
          ("bloom", 1e9), ("glare_streaks", 1e9), ("grain", 1e9), ("sharpen", 1e9), ("gain", "[1e+30, 1e+30, 1e+30]"), ("lift", "[1e+30, 1e+30, 1e+30]"), ("vignette", 1e30), ("chromatic_aberration", 1e9), ("bloom_radius", 100),
          ("bloom_radius", 1e9), ("auto_key", 1e30), ("glare_length", 1e9), ("sharpen_radius", 1e9), ("grain_size", 1e9), ("white_point", 1e30), ("gamma", 1e9), ("glare_points", 1000000), ("glare_points", 0), ("glare_length", 0),
          ("sharpen_radius", 0), ("grain_size", 0), ("white_point", 0), ("gamma", 0), ("bloom_radius", 0), ("auto_key", 0), ("contrast", 0)}
    for k, vals in posts.items():
        for v in vals:
            def m(s, k=k, v=v):
                p = s["post"]
                if k.startswith("bloom_"): p["bloom"] = 0.5
                if k.startswith("glare_"): p["glare_streaks"] = 0.5
                if k == "sharpen_radius": p["sharpen"] = 0.5
                if k == "grain_size": p["grain"] = 0.5
                if k == "white_point": p["tonemap"] = "reinhard"
                if k == "auto_key": p["auto_exposure"] = True
                s["render"]["denoise"] = "auto"; p[k] = v; return s
            key = (k, v if isinstance(v, (int, float, str)) and not isinstance(v, bool) else json.dumps(v))
            C("post_%s_%s" % (k, json.dumps(v)[:18]), m, "any" if key in pk else "warn")
    for tm in ("agx", "agx_punchy", "agx_golden", "aces", "filmic", "reinhard", "neutral", "linear"):
        C("post_all_effects_extreme_" + tm, lambda s, tm=tm: setp(setp(s, "post", {"tonemap": tm, "exposure": 12, "bloom": 5, "glare_streaks": 5, "vignette": 5, "chromatic_aberration": 5, "grain": 5, "sharpen": 5, "contrast": 5, "saturation": 5}), "render.denoise", "strong"), "any", quick=tm in ("agx", "linear"))
    C("post_transparent_everything", lambda s: (s["render"].update(transparent_bg=True, denoise="auto"), s["post"].update(bloom=1, glare_streaks=1, vignette=1, chromatic_aberration=1, grain=1, sharpen=1), s["materials"][0].update(shadow_catcher=True))[0] or s, "any")
    # ---- output
    for name, v, ex in (("image_dir_missing", {"image": os.path.join(OUT, "no_such_dir", "a.png")}, "err"), ("image_is_dir", {"image": OUT}, "err"), ("image_empty", {"image": ""}, "warn"), ("image_number", {"image": 5}, "warn"),
                        ("prefix_dir_missing", {"image": "@", "prefix": os.path.join(OUT, "no_such_dir", "p")}, "err"), ("stats_dir_missing", {"image": "@", "stats": os.path.join(OUT, "no_such_dir", "s.json")}, "warn"),
                        ("image_long", {"image": os.path.join(OUT, "x" * 3000 + ".png")}, "err"), ("image_no_ext", {"image": os.path.join(OUT, "noext")}, "any")):
        C("output_" + name, lambda s, v=v: setp(s, "output", v), ex)
    # ---- CLI
    C("cli_no_args", [], "err", cmd="_argv"); C("cli_unknown_command", ["frobnicate", "x.json"], "err", cmd="_argv"); C("cli_render_no_file", ["render"], "err", cmd="_argv")
    C("cli_render_missing_file", ["render", os.path.join(OUT, "nope.json")], "err", cmd="_argv"); C("cli_render_dir", ["render", OUT], "err", cmd="_argv")
    C("cli_info_missing", ["info", os.path.join(OUT, "nope.glb")], "err", cmd="_argv"); C("cli_info_no_arg", ["info"], "err", cmd="_argv"); C("cli_procs", ["procs"], "any", cmd="_argv")
    C("cli_post_without_aovs", lambda s: s, "err", cmd="post"); C("cli_denoise_without_aovs", lambda s: s, "err", cmd="denoise")
    C("cli_post_bad_override", lambda s: s, "err", cmd="post_bad_override"); C("cli_post_truncated_aov", lambda s: s, "err", cmd="post_truncated_aov"); C("cli_post_mismatched_aov", lambda s: s, "warn", cmd="post_mismatched_aov")
    C("cli_post_aov_extra_channels", lambda s: setp(s, "render.denoise", "auto"), "warn", cmd="post_aov_extra_channels"); C("cli_post_aov_bad_shape_header", lambda s: s, "err", cmd="post_aov_bad_shape_header")
    C("cli_post_objid_truncated", lambda s: s, "warn", cmd="post_objid_truncated")
    C("cli_post_nan_aov", lambda s: (s["post"].update(bloom=1, sharpen=1, auto_exposure=True, glare_streaks=1), setp(s, "render.denoise", "auto"))[1], "any", cmd="post_nan_aov")
    # ---- every procedural layer with hostile parameters (full mode)
    try:
        procs = json.loads(subprocess.run([core_path(), "procs"], capture_output=True, text=True, timeout=60).stdout)
    except Exception:
        procs = []
    for p in procs:
        for tag, val in (("zero", 0.0), ("neg", -1.0), ("huge", 1e30), ("tiny", 1e-30)):
            layer = {"type": p["name"]}
            for q in p["params"]: layer[q["name"]] = val if q["n"] == 1 else [val] * q["n"]
            C("proc_%s_all_%s" % (p["name"], tag), lambda s, layer=layer: (s["materials"][1].update(procs=[layer]), s["materials"][0].update(procs=[layer]))[0] or s, "any", quick=False)
    # ---- front end
    M = os.path.join(ASSETS, "parts.glb")
    def S(**kw):
        d = {"subject": M, "quality": {"preset": "preview", "spp": 1}, "size": [48, 32], "qa": False, "view": {"prepass": False}}
        for k, v in kw.items():
            if v is DEL: d.pop(k, None)
            elif k == "view" and isinstance(v, dict): d["view"] = dict(d["view"], **v)
            else: d[k] = v
        return d
    F("ok_baseline", S(), "any", quick=True)
    F("raw_empty", "", "err", quick=True); F("raw_garbage", "{{{{", "err", quick=True); F("raw_list", "[1,2]", "err", quick=True); F("raw_string", '"hero"', "err"); F("raw_null", "null", "err")
    F("empty_object", {}, "err", quick=True); F("no_subject", S(subject=DEL), "err")
    for name, v in (("number", 5), ("missing_file", "no_such_model.glb"), ("empty_list", []), ("null", None), ("dict_no_file", {"position": [0, 0, 0]}), ("list_junk", [5, None]), ("dir", OUT), ("empty_glb", f["empty"]),
                    ("garbage_glb", f["garbage"]), ("no_meshes_glb", f["no_meshes"]), ("degenerate_glb", f["degenerate"]), ("nan_glb", f["nan_pos"]), ("text_file", f["txt_png"]),
                    ("bad_position", [{"file": M, "position": "left", "rotation": "x", "scale": "big"}]), ("scale0", [{"file": M, "scale": 0}]), ("scale_neg", [{"file": M, "scale": -1}]), ("scale_huge", [{"file": M, "scale": 1e30}]),
                    ("hide_all", [{"file": M, "hide": [".*"]}]), ("hide_bad_regex", [{"file": M, "hide": ["["]}])):
        F("subject_" + name, S(subject=v), "warn", quick=name in ("number", "missing_file", "empty_glb", "degenerate_glb"))
    F("unknown_key", S(colour="red"), "err", quick=True)
    for k, vals in {"shot": ["heroo", 5, ["hero"], None, ""], "stage": ["moon", 5, {"color": [1, 0, 0]}, {"name": "seamless_grey", "color": "red"}, {"name": "plinth_museum", "height": -1, "width": 0}, []],
                    "lighting": ["disco", 5, [5, "x"], {"rig": "product_dark", "intensity": -1}, {"rig": "product_dark", "intensity": "bright"}, [{"type": "rect", "size": [0, 0], "power": 100}], {"intensity": 1e30}, []],
                    "environment": ["mars", 5, {"type": "nebula"}, {"type": "hdr", "file": "nope.hdr"}, []],
                    "materials": [5, "steel", ["steel"], {"[": "steel_polished"}, {".*": "no_such_preset"}, {".*": 5}, {".*": {"preset": "no_such"}}, {".*": {"override": "shiny"}}, {".*": {"override": {"roughness": "rough"}}}, {"node:[": "steel_polished"},
                                  {".*": {"base": "red", "procs": "x"}}, {".*": {"procs": [{"type": "nonexistent"}]}}],
                    "auto_materials": ["yes", 5], "explode": ["weird", -1, 1e30, {"groups": 5}, {"amount": "lots"}, {"groups": {"[": [0, 0, 1]}}, {"groups": {".*": "up"}}, {"groups": {".*": [1e30, 0, 0]}}, []],
                    "section": ["q", 5, {"axis": "q"}, {"normal": [0, 0, 0]}, {"offset": 1e30}, {"normal": "x", "point": "y"}, {"axis": "x", "offset": "far"}, []],
                    "effects": ["fog", 5, [5], ["haze"], [{"type": "no_such_effect"}], [{"type": "haze", "density": -1}], [{"type": "haze", "density": 1e30}], [{"type": "dust_motes", "amount": -5}], [{"type": "dust_motes", "amount": "many"}], [{}]],
                    "look": ["vaporwave", 5, {"name": "product_clean", "exposure": "high"}, {"exposure": 1e30}, []], "post": ["bloom", 5, {"tonemap": "bogus"}, {"bloom": "lots"}, {"vignette": 1e30}],
                    "quality": ["ultra", 5, {"preset": "preview", "spp": 0}, {"preset": "preview", "spp": -1}, {"preset": "preview", "scale": 0}, {"preset": "preview", "scale": -1}, {"preset": "preview", "max_depth": -1}, {"preset": "nope"}, {"spp": "many"}, {"preset": "preview", "denoise": "bogus"}, []],
                    "size": [[0, 0], [1, 1], [-5, 10], "banana", [48], [48, 32, 3], 5, ["a", "b"], [1e9, 1e9], [48.5, 32.2], None],
                    "seed": ["x", -1, 1.5, [1]], "output": [5, os.path.join(OUT, "no_such_dir_fe", "deep", "a.png"), "", OUT, os.path.join(OUT, "fe_noext")], "keep_aovs": ["yes"], "qa": ["yes", 5, {"rounds": -1}, {"rounds": 100}, {"rounds": "x"}],
                    "animation": ["spin", 5, {"turntable": 5}, {"turntable": {"frames": 0}}, {"turntable": {"frames": -1, "fps": 0}}]}.items():
        for v in vals:
            legal = (k == "size" and v in ([1, 1], [48.5, 32.2])) or (k == "output" and isinstance(v, str) and ("no_such_dir_fe" in v or v.endswith("noext"))) or (k == "seed" and v in (-1, 1.5)) or (k == "qa" and v == {"rounds": 100}) \
                    or (k == "explode" and v == 1e30) or (k == "section" and v == {"offset": 1e30}) or (k == "post" and v == {"vignette": 1e30}) or (k == "look" and v == {"exposure": 1e30}) or (k == "lighting" and v == {"intensity": 1e30})
            F("%s_%s" % (k, json.dumps(v)[:26]), S(**{k: v}), "any" if legal else "warn",
              quick=(k, json.dumps(v)) in (("shot", '"heroo"'), ("size", "[0, 0]"), ("size", '"banana"'), ("quality", '{"preset": "preview", "spp": 0}'), ("materials", '{"[": "steel_polished"}'), ("explode", '"weird"'), ("section", '{"normal": [0, 0, 0]}'), ("lighting", "[5, \"x\"]"), ("effects", '[{"type": "no_such_effect"}]')))
    for k, vals in {"azimuth": ["sideways", 1e30, [1], None], "elevation": [500, -500, "high"], "fill": [0, -1, 100, "full", 1e-9], "focal_mm": [0, -5, 1e9, "long", 1e-9], "dof": ["weird", 5], "fstop": [0, -1, "f/2", 1e-9],
                    "focus_on": ["no_such_node", "[", 5, [1, 2]], "look_at": ["[", "no_such_node", 5, [1e30, 0, 0]], "roll": ["x", 1e30], "offset": [5, "x", [1e9, 1e9]], "zoom": [0, -1, 1e30, "x"], "targets": [5, ["["]], "bogus_view_key": [1]}.items():
        for v in vals:
            legal = (k, v) in (("elevation", 500), ("elevation", -500), ("roll", 1e30), ("fill", 1e-9), ("focal_mm", 1e9), ("focal_mm", 1e-9), ("fstop", 1e-9), ("fill", 100), ("azimuth", 1e30), ("zoom", 1e30)) or (k == "offset" and v == [1e9, 1e9])
            F("view_%s_%s" % (k, json.dumps(v)[:20]), S(view={k: v}), "any" if legal else "warn", quick=(k, json.dumps(v)) in (("fill", "0"), ("focal_mm", "0"), ("look_at", '"["'), ("azimuth", '"sideways"'), ("zoom", "0")))
    for sh in ("hero", "exploded", "section", "macro", "detail_grid", "top_down", "portrait", "turntable", "glamour_glass", "catalog_profile", "bench_flatlay"):
        F("shot_%s_tiny_model" % sh, S(shot=sh), "any")
    F("shot_section_degenerate_model", S(subject=f["good"], shot="section"), "any"); F("shot_exploded_single_tri", S(subject=f["good"], shot="exploded"), "any")
    F("stage_transparent", S(stage="transparent"), "any"); F("stage_none", S(stage="none"), "any")
    F("quality_huge_spp", S(quality={"preset": "preview", "spp": 1000000000}), "warn")


# ------------------------------------------------------------------ running
def limit_mem():
    if not ARGS.sanitizer:
        try: resource.setrlimit(resource.RLIMIT_AS, (MEM_LIMIT, MEM_LIMIT))
        except Exception: pass


def run(cmd, env_extra=None, wall=None):
    env = dict(os.environ); env.setdefault("SETPIECE_THREADS", "1"); env.update(env_extra or {})
    if ARGS.sanitizer:   # a refused giant malloc must return NULL (as it does without ASan) instead of aborting inside the allocator
        env["ASAN_OPTIONS"] = (env.get("ASAN_OPTIONS", "") + ":detect_leaks=0:allocator_may_return_null=1").lstrip(":")
    wall = wall or WALL_S
    r0 = resource.getrusage(resource.RUSAGE_CHILDREN); t = time.time()
    # own process group, killed as a whole on timeout: a timed-out front end must not leave its core render running
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=OUT, preexec_fn=limit_mem, start_new_session=True)
    try:
        so, se = p.communicate(timeout=wall); rc = p.returncode
    except subprocess.TimeoutExpired:
        try: os.killpg(p.pid, signal.SIGKILL)
        except Exception: p.kill()
        so, se = p.communicate(); rc = -999
    so, se = so.decode("utf8", "replace"), se.decode("utf8", "replace")
    r1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    return rc, so, se, (r1.ru_utime + r1.ru_stime) - (r0.ru_utime + r0.ru_stime), time.time() - t


def warned(se):
    for line in se.splitlines():
        if "setpiece" in line and not any(re.search(p, line) for p in INFO_OK): return line.strip()[:140]
    return None


def judge_core(case, rc, so, se, cpu, prefix, png, check_out=True):
    """-> (status, note)"""
    if SAN_RE.search(se):
        m = [l for l in se.splitlines() if SAN_RE.search(l)][0]
        return "FAIL", "sanitizer: " + m.strip()[:200]
    if rc == -999: return "FAIL", "HANG: killed after %d s wall" % (case.get("wall") or WALL_S)
    if rc < 0 or rc in (134, 136, 139): return "FAIL", "CRASH: signal %s; stderr tail: %s" % (-rc if rc < 0 else rc - 128, se.strip()[-120:])
    if cpu > CPU_S * (15 if case.get("slow") else 1): return "FAIL", "HANG: %.0f CPU-seconds on a 32x24 scene" % cpu
    w = warned(se)
    if rc != 0:
        if "setpiece" not in se: return "FAIL", "exit %d without a `setpiece` message: %s" % (rc, se.strip()[-100:] or "(empty stderr)")
        return "PASS", "error exit %d: %s" % (rc, (w or se.strip())[-110:])
    if check_out:
        if not os.path.exists(png): return "FAIL", "exit 0 but no image written"
        try:
            from PIL import Image
            im = np.asarray(Image.open(png))
        except Exception as e:
            return "FAIL", "exit 0 but unreadable PNG (%s)" % str(e)[:60]
        bp = prefix + ".beauty.npy"
        if os.path.exists(bp):
            b = np.load(bp)
            if not np.isfinite(b).all(): return "FAIL", "exit 0 with %d non-finite beauty values%s" % (int((~np.isfinite(b)).sum()), "" if w else " and no warning")
        sp = prefix + ".stats.json"
        if os.path.exists(sp):
            txt = open(sp).read()
            if re.search(r"\bnan\b|\binf\b", txt, re.I): return "FAIL", "stats JSON contains nan/inf (invalid JSON for the caller)"
            try: json.loads(txt)
            except Exception: return "FAIL", "stats JSON does not parse"
    if case["expect"] == "err": return "SOFT", "expected an error exit, got exit 0" + (" with warning: " + w if w else " silently")
    if case["expect"] == "warn" and not w: return "SOFT", "malformed input rendered silently (no `setpiece:` warning)"
    return "PASS", ("warned: " + w) if w else "ok"


def run_core_case(case, core, idx):
    prefix = os.path.join(OUT, "c%04d" % idx); png = prefix + ".png"; js = prefix + ".json"
    for p in (png, prefix + ".beauty.npy", prefix + ".stats.json"):
        if os.path.exists(p): os.remove(p)
    cmd = case["cmd"]
    if cmd == "_argv":
        rc, so, se, cpu, wall = run([core] + case["mut"]); return judge_core(case, rc, so, se, cpu, prefix, png, check_out=False)
    if cmd == "info":
        rc, so, se, cpu, wall = run([core, "info", case["mut"]])
        st, note = judge_core(case, rc, so, se, cpu, prefix, png, check_out=False)
        if st == "PASS" and rc == 0:
            try: json.loads(so)
            except Exception: return "FAIL", "info exit 0 but stdout is not JSON: %s" % so[:60]
        return st, note
    if isinstance(case["mut"], str):
        with open(js, "wb") as fh: fh.write(case["mut"].encode("utf8", "surrogateescape"))
        if '"output"' not in case["mut"]:   # no output section: the core writes ./out.png (cwd = OUT), default 960x640
            png = os.path.join(OUT, "out.png"); prefix = os.path.join(OUT, "_none")
            if os.path.exists(png): os.remove(png)
    else:
        s = base(); s["output"] = {"image": png, "prefix": prefix, "stats": prefix + ".stats.json"}
        try:
            s = case["mut"](s) or s
        except Exception as e:
            return "FAIL", "test bug: mutation raised %r" % e
        if isinstance(s.get("output"), dict):
            for k, v in list(s["output"].items()):
                if v == "@": s["output"][k] = png
        with open(js, "w") as fh: json.dump(s, fh)
        o = s.get("output")
        if cmd == "render" and not (isinstance(o, dict) and isinstance(o.get("image"), str) and o.get("image")):   # no usable output.image: the core writes ./out.png
            png = os.path.join(OUT, "out.png"); prefix = os.path.join(OUT, "_none")
            if os.path.exists(png): os.remove(png)
        elif cmd == "render" and isinstance(o, dict) and o.get("image") != png: png = o["image"] if os.path.isabs(str(o["image"])) else os.path.join(OUT, str(o["image"]))
    if cmd in ("post", "denoise"):
        rc, so, se, cpu, wall = run([core, cmd, js]); return judge_core(case, rc, so, se, cpu, prefix, png, check_out=False)
    if cmd.startswith("post_"):
        rc, so, se, cpu, wall = run([core, "integrate", js])
        if rc != 0: return "FAIL", "integrate failed: " + se[-100:]
        extra = []
        if cmd == "post_bad_override": p = prefix + ".ov.npy"; np.save(p, np.zeros((5, 7, 3), np.float32)); extra = [p]
        if cmd == "post_truncated_aov":
            d = open(prefix + ".beauty.npy", "rb").read()
            with open(prefix + ".beauty.npy", "wb") as fh: fh.write(d[:len(d) // 2])
        if cmd == "post_mismatched_aov": np.save(prefix + ".albedo.npy", np.zeros((7, 5, 3), np.float32)); np.save(prefix + ".variance.npy", np.zeros((3, 3), np.float32))
        if cmd == "post_aov_extra_channels":
            for a_ in ("alpha", "depth", "variance", "nsamples"): np.save("%s.%s.npy" % (prefix, a_), np.ones((24, 32, 3), np.float32))
        if cmd == "post_aov_bad_shape_header":
            d = open(prefix + ".beauty.npy", "rb").read()
            with open(prefix + ".beauty.npy", "wb") as fh: fh.write(d.replace(b"(24, 32, 3)", b"(-4, 32, 3)"))
        if cmd == "post_objid_truncated":
            with open(prefix + ".objid.npy", "wb") as fh: fh.write(b"\x93NUMPY\x01\x00\xff\xff")
        if cmd == "post_nan_aov":
            b = np.load(prefix + ".beauty.npy"); b[::3, ::2] = np.nan; b[1::3, ::2] = np.inf; b[2::3, 1::2] = -1e30; np.save(prefix + ".beauty.npy", b)
            a = np.load(prefix + ".albedo.npy"); a[::2] = np.nan; np.save(prefix + ".albedo.npy", a)
        if os.path.exists(png): os.remove(png)
        rc, so, se, cpu, wall = run([core, "post", js] + extra)
        st, note = judge_core(case, rc, so, se, cpu, prefix + "_nocheck", png, check_out=(rc == 0))
        return st, note
    rc, so, se, cpu, wall = run([core, cmd, js], wall=case.get("wall"))
    return judge_core(case, rc, so, se, cpu, prefix, png)


def run_frontend_case(case, core, idx):
    js = os.path.join(OUT, "f%04d.json" % idx); png = os.path.join(OUT, "f%04d.png" % idx)
    if os.path.exists(png): os.remove(png)
    spec = case["mut"]
    with open(js, "w") as fh:
        if isinstance(spec, str): fh.write(spec)
        else:
            if "output" not in spec: spec = dict(spec, output=png)
            json.dump(spec, fh)
    rc, so, se, cpu, wall = run([sys.executable, "-m", "setpiece", "render", js], {"SETPIECE_CORE": core, "PYTHONPATH": ROOT, "SETPIECE_NO_CACHE": "1"})
    if SAN_RE.search(se): return "FAIL", "sanitizer: " + [l for l in se.splitlines() if SAN_RE.search(l)][0].strip()[:200]
    if rc == -999: return "FAIL", "HANG: killed after %d s wall" % WALL_S
    if cpu > CPU_S + 10: return "FAIL", "HANG: %.0f CPU-seconds on a 48x32 scene" % cpu
    if "Traceback (most recent call last)" in se: return "FAIL", "Python traceback: " + se.strip().splitlines()[-1][:160]
    lines = [l for l in so.splitlines() if l.strip()]
    if len(lines) != 1: return "FAIL", "stdout is %d lines, not one JSON object (exit %d): %s" % (len(lines), rc, (so or se)[-120:].strip())
    try: res = json.loads(lines[0])
    except Exception: return "FAIL", "stdout is not JSON: " + lines[0][:100]
    if rc not in (0, 1, 2, 3): return "FAIL", "unexpected exit code %d" % rc
    if not res.get("ok"):
        err = res.get("error", {}) if isinstance(res.get("error"), dict) else {}
        code, msg = err.get("code"), str(err.get("message"))[:130]
        if rc == 0: return "FAIL", "ok=false with exit 0"
        if code == "internal_error": return "FAIL", "internal_error (uncaught exception): " + msg
        if code == "bad_value" and re.match(r"(TypeError|ValueError|KeyError|AttributeError|IndexError|ZeroDivisionError|OverflowError):", msg):
            return "SOFT", "generic bad_value from an uncaught %s (no key / valid list for the caller)" % msg
        if not code or not err.get("message"): return "FAIL", "error object without code/message: " + json.dumps(res)[:120]
        return "PASS", "error %s: %s" % (code, msg[:90])
    img = res.get("image")
    if not img or not os.path.exists(img): return "FAIL", "ok=true but image missing"
    try:
        from PIL import Image
        a = np.asarray(Image.open(img).convert("RGB"), np.float32)
    except Exception as e:
        return "FAIL", "ok=true but unreadable image: %s" % str(e)[:60]
    for st_path in (img[:-4] + ".stats.json", img + ".stats.json"):
        if os.path.exists(st_path) and re.search(r"\bnan\b|\binf\b", open(st_path).read(), re.I): return "FAIL", "ok=true but stats contain nan/inf"
    warns = res.get("warnings") or []
    if case["expect"] == "err": return "SOFT", "expected an error, rendered" + (" with warnings %s" % [w.get("code") for w in warns] if warns else " silently")
    if case["expect"] == "warn" and not [w for w in warns if w.get("code") not in ("materials_unmatched",)]: return "SOFT", "malformed input rendered with no warning in the result"
    return "PASS", "ok" + (" (warnings: %s)" % ",".join(str(w.get("code")) for w in warns) if warns else "")


def main():
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true"); ap.add_argument("--only", default=None); ap.add_argument("--sanitizer", action="store_true")
    ap.add_argument("--strict", action="store_true"); ap.add_argument("-v", action="store_true"); ap.add_argument("--no-frontend", action="store_true"); ap.add_argument("--list", action="store_true")
    ap.add_argument("--report", default=os.path.join(OUT, "report.txt"))
    ARGS = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    core = core_path(); f = make_files(); build_cases(f)
    cases = CASES
    known_path = os.path.join(ROOT, "tests", "fuzz_known.json")
    known = json.load(open(known_path)) if os.path.exists(known_path) else {}
    known = {k: v for k, v in known.items() if ARGS.sanitizer or not v.startswith("[sanitizer]")}   # UBSan-only findings are invisible to the normal build
    if ARGS.quick:   # every third hand-written case + every case that has ever found a bug (tests/fuzz_known.json, REGRESSIONS)
        cases = [c for i, c in enumerate(c for c in cases if c["quick"]) if i % 3 == 0 or c["name"] in known or any(re.search(r, c["name"]) for r in REGRESSIONS)]
        cases = [c for c in cases if not (isinstance(c["mut"], str) and c["target"] == "core" and c["name"] not in ("raw_empty_file", "raw_truncated", "raw_1e999", "raw_array"))]
    if ARGS.sanitizer: cases = [c for c in cases if not c["big"]]
    if ARGS.no_frontend: cases = [c for c in cases if c["target"] == "core"]
    if ARGS.only: cases = [c for c in cases if re.search(ARGS.only, c["name"])]
    if ARGS.list:
        for c in cases: print(c["target"], c["expect"], c["name"])
        return 0
    counts = {"PASS": 0, "SOFT": 0, "FAIL": 0}; lines = []; t0 = time.time()
    for i, c in enumerate(cases):
        st, note = (run_core_case if c["target"] == "core" else run_frontend_case)(c, core, i)
        if c["name"] in known:   # open bug that this suite cannot fix (outside this suite): expected failure, see docs/KNOWN_ISSUES.md
            st, note = ("XFAIL", "known: %s | %s" % (known[c["name"]], note)) if st == "FAIL" else ("XPASS", "listed in tests/fuzz_known.json but now passes: remove it (%s)" % note)
        counts[st] = counts.get(st, 0) + 1
        line = "%-5s %-52s %s" % (st, c["name"][:52], note)
        lines.append(line)
        if st in ("FAIL", "XPASS") or ARGS.v: print(line, flush=True)
    with open(ARGS.report, "w") as fh: fh.write("\n".join(lines) + "\n")
    if counts["SOFT"] and not ARGS.v:
        groups = {}
        for l in lines:
            if l.startswith("SOFT"): g = l.split()[1].split("_")[0]; groups[g] = groups.get(g, 0) + 1
        print("soft (rendered without any warning; list in the report): " + ", ".join("%s %d" % kv for kv in sorted(groups.items())))
    print("fuzz: %d cases: %d pass, %d soft (silently accepted), %d known failures (xfail), %d xpass, %d FAIL  [core %s, %.0f s wall]  report: %s"
          % (len(cases), counts["PASS"], counts["SOFT"], counts.get("XFAIL", 0), counts.get("XPASS", 0), counts["FAIL"], core, time.time() - t0, ARGS.report))
    return 1 if counts["FAIL"] or (ARGS.strict and counts["SOFT"]) else 0


if __name__ == "__main__":
    sys.exit(main())
