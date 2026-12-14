"""Outline-font text -> list of (outer_loop, [hole_loops]) polygons in mm, centred like Sculta's text3d
(x centred on the advance width, y centred on the cap height). Font: Liberation Sans Narrow Bold (SIL OFL). Approach reused from models/camera_body/vfont.py."""
import numpy as np
from matplotlib.textpath import TextPath
from matplotlib.font_manager import FontProperties
from matplotlib.ft2font import FT2Font
from matplotlib.path import Path as MPath

FONT = "/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Bold.ttf"
_SZ = 64.0
_fp = FontProperties(fname=FONT)
_ft = FT2Font(FONT); _ft.set_size(_SZ, 72)
_cap = TextPath((0, 0), "H", size=_SZ, prop=_fp).get_extents().height
_cache = {}

def _area(p): return 0.5 * float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))

def _simplify(p, tol):
    """drop points closer than tol to the chord of their neighbours (single pass, keeps corners)"""
    keep = [p[0]]
    for i in range(1, len(p)):
        a, b, c = keep[-1], p[i], p[(i + 1) % len(p)]
        ac = c - a; n = np.hypot(*ac)
        d = abs(ac[0] * (b[1] - a[1]) - ac[1] * (b[0] - a[0])) / n if n > 1e-9 else np.hypot(*(b - a))
        if d > tol and np.hypot(*(b - a)) > tol: keep.append(b)
    return np.array(keep)

def _glyph(c):
    if c not in _cache:
        loops = []
        if not c.isspace():
            tp = TextPath((0, 0), c, size=_SZ, prop=_fp)
            loops = [np.array(q[:-1], float) for q in tp.to_polygons(closed_only=True) if len(q) > 3]
        adv = _ft.load_char(ord(c)).linearHoriAdvance / 65536.0
        _cache[c] = (loops, adv)
    return _cache[c]

def text_polys(s, h, track=0.05):
    k = h / _cap; x = 0.0; loops = []
    for c in s:
        gl, adv = _glyph(c)
        loops += [l + (x, 0.0) for l in gl]
        x += adv + track * _SZ
    w = x - track * _SZ
    loops = [(l - (w / 2, _cap / 2)) * k for l in loops]
    loops = [_simplify(l, 0.006 * h + 0.002) for l in loops]
    loops = [l for l in loops if len(l) >= 3 and abs(_area(l)) > 1e-5]
    paths = [MPath(l) for l in loops]; areas = [abs(_area(l)) for l in loops]
    parent = {}
    for i, l in enumerate(loops):
        cont = [j for j in range(len(loops)) if j != i and areas[j] > areas[i] and paths[j].contains_point(l[0])]
        if cont: parent[i] = min(cont, key=lambda j: areas[j])
    out = []
    for i, l in enumerate(loops):
        if i in parent: continue
        o = l if _area(l) > 0 else l[::-1]
        hs = [loops[j] if _area(loops[j]) < 0 else loops[j][::-1] for j in parent if parent[j] == i]
        out.append((o, hs))
    return out
