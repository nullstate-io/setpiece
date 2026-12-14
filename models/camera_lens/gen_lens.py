#!/usr/bin/env python3
"""HALDEN 35mm 1:1.4 -- original manual-focus rangefinder lens (fictional brand).
Generates Sculta scripts, builds GLBs, previews and manifest.

Design coordinates: every solid is built around the Z axis with z = u = distance in FRONT of the mount
flange (mm), then rotated with rot(90,0,0) so that u -> -Y.  Final scene: optical axis = Y, front element
toward -Y, flange seat at y = 0, Z up.  Pre-rotation +Y becomes final +Z (top of the lens).

usage: gen_lens.py [--section] [--noengrave] [--nobuild]
"""
import math, json, sys, os, subprocess

SECTION = '--section' in sys.argv
ENGRAVE = '--noengrave' not in sys.argv
PREVIEW = '--preview' in sys.argv      # lighter fallback colours so the flat-lit Sculta previews are readable
NOHOOD = '--nohood' in sys.argv
HERE = os.path.dirname(os.path.abspath(__file__))
SC = "node " + os.environ.get("SCULTA", "node_modules/sculta-3d/bin/sculta.mjs")   # npm install sculta-3d, or set $SCULTA

# ------------------------------------------------------------------ optics
U0 = 45.9            # u of the front vertex of element 1
STOP_S = 19.5        # aperture stop, mm behind front vertex
STOP_U = U0 - STOP_S
# R > 0: centre of curvature toward the image (rear).  s = front-vertex distance behind the first vertex.
ELS = [
    dict(n=1, R1=38.10, R2=92.43, t=4.6, d=35.0, s=0.00, ior=1.788, kind='crown', group=1),
    dict(n=2, R1=25.62, R2=60.00, t=6.0, d=28.0, s=5.00, ior=1.713, kind='crown', group=2),
    dict(n=3, R1=60.00, R2=17.00, t=1.58, d=28.0, s=11.07, ior=1.673, kind='flint', group=2, hc2=10.5),
    dict(n=4, R1=-18.00, R2=55.00, t=1.4, d=27.0, s=25.58, ior=1.728, kind='flint', group=3, hc1=10.5),
    dict(n=5, R1=55.00, R2=-35.31, t=7.18, d=27.0, s=27.05, ior=1.788, kind='crown', group=3),
    dict(n=6, R1=-90.00, R2=-43.45, t=4.0, d=27.0, s=34.53, ior=1.788, kind='crown', group=4),
    dict(n=7, R1=86.72, R2=-26.00, t=6.6, d=27.0, s=38.83, ior=1.713, kind='crown', group=5),
    dict(n=8, R1=-26.00, R2=-80.00, t=1.47, d=27.0, s=45.51, ior=1.805, kind='flint', group=5),
    dict(n=9, R1=66.65, R2=-142.69, t=3.4, d=24.0, s=47.48, ior=1.755, kind='crown', group=6),
]
E = {e['n']: e for e in ELS}
GCH = 0.15           # glass edge chamfer


def sag(R, h):
    return R - math.copysign(math.sqrt(R * R - h * h), R)


def uf(e, r):
    return U0 - (e['s'] + sag(e['R1'], min(r, e.get('hc1') or 1e9)))


def ur(e, r):
    return U0 - (e['s'] + e['t'] + sag(e['R2'], min(r, e.get('hc2') or 1e9)))


def glass_profile(e, n=56):
    Re = e['d'] / 2
    rmax = Re - GCH
    pts = []
    hc1 = min(e.get('hc1') or rmax, rmax)
    for i in range(n + 1):
        r = hc1 * i / n
        pts.append((r, uf(e, r)))
    if hc1 < rmax - 1e-6:
        pts.append((rmax, uf(e, rmax)))
    ufe, ure = uf(e, rmax), ur(e, rmax)
    pts.append((Re, ufe - GCH))
    pts.append((Re, ure + GCH))
    hc2 = min(e.get('hc2') or rmax, rmax)
    if hc2 < rmax - 1e-6:
        pts.append((rmax, ure))
    for i in range(n, -1, -1):
        r = hc2 * i / n
        pts.append((r, ur(e, r)))
    e['edge_t'] = (ufe - GCH) - (ure + GCH)
    e['u_edge'] = (ure + GCH, ufe - GCH)
    assert e['edge_t'] >= 1.0, (e['n'], e['edge_t'])
    return pts


def follow(e, which, ra, rb, clr, n=6):
    """points hugging a glass surface with clearance clr (metal on the air side)."""
    out = []
    for i in range(n + 1):
        r = ra + (rb - ra) * i / n
        out.append((r, uf(e, r) + clr) if which == 'front' else (r, ur(e, r) - clr))
    return out


def paraxial():
    surf = []
    for i, e in enumerate(ELS):
        surf.append((e['R1'], e['t'], e['ior']))
        gap = (ELS[i + 1]['s'] - (e['s'] + e['t'])) if i + 1 < len(ELS) else 0.0
        surf.append((e['R2'], gap, 1.0))
    y, u, n1 = 1.0, 0.0, 1.0
    for R, t, n2 in surf:
        u = (n1 * u - y * (n2 - n1) / R) / n2
        y += u * t
        n1 = n2
    y -= u * 0  # last gap is 0
    efl, bfl = -1.0 / u, -y / u
    # entrance pupil magnification: trace from stop centre backwards through elements 3,2,1
    rs = []
    for e in (E[3], E[2], E[1]):
        rs.append((-e['R2'], e['ior']))
        rs.append((-e['R1'], 1.0))
    ts = [E[3]['t'], E[2]['s'] + E[2]['t'] - 0 - (E[2]['s'] + E[2]['t']) + (E[3]['s'] - E[2]['s'] - E[2]['t']),
          E[2]['t'], E[2]['s'] - E[1]['t'], E[1]['t']]
    y, u, n1 = 0.0, 0.01, 1.0
    y += u * (STOP_S - (E[3]['s'] + E[3]['t']))
    for i, (R, n2) in enumerate(rs):
        u = (n1 * u - y * (n2 - n1) / R) / n2
        if i < 5:
            y += u * ts[i]
        n1 = n2
    return efl, bfl, 0.01 / u


EFL, BFL, PUPIL_MAG = paraxial()
FNUM_SET = 4.0
STOP_DIA_OPEN = (EFL / 1.4) / abs(PUPIL_MAG)
STOP_DIA_SET = (EFL / FNUM_SET) / abs(PUPIL_MAG)

# ------------------------------------------------------------------ helpers
MATS = {
    'anodized_black': 'color=(0.035,0.035,0.04), metallic=0.7, roughness=0.36',
    'anodized_black_matte': 'color=(0.015,0.015,0.016), metallic=0.2, roughness=0.9',
    'chrome_mount': 'color=(0.84,0.85,0.87), metallic=1.0, roughness=0.1',
    'brass': 'color=(0.80,0.63,0.28), metallic=1.0, roughness=0.3',
    'aluminum_machined': 'color=(0.76,0.77,0.79), metallic=1.0, roughness=0.35',
    'steel_blued_blade': 'color=(0.06,0.07,0.10), metallic=0.9, roughness=0.32',
    'steel_screw': 'color=(0.62,0.62,0.64), metallic=1.0, roughness=0.25',
    'paint_white_fill': 'color=(0.94,0.94,0.92), metallic=0.0, roughness=0.6',
    'paint_yellow_fill': 'color=(0.96,0.76,0.10), metallic=0.0, roughness=0.6',
    'plastic_black_satin': 'color=(0.03,0.03,0.03), metallic=0.0, roughness=0.5',
}
if PREVIEW or SECTION:
    MATS.update({
        'anodized_black': 'color=(0.20,0.20,0.22), metallic=0.3, roughness=0.5',
        'anodized_black_matte': 'color=(0.11,0.11,0.115), metallic=0.1, roughness=0.9',
        'steel_blued_blade': 'color=(0.22,0.25,0.36), metallic=0.6, roughness=0.4',
        'plastic_black_satin': 'color=(0.16,0.16,0.16), metallic=0.0, roughness=0.5',
    })
PARTS = []        # dicts in emission order
HELPERS = []      # helper lines emitted before parts


def P(pts):
    return "[" + ",".join(f"({a:.4f},{b:.4f})" for a, b in pts) + "]"


def P3(pts):
    return "[" + ",".join(f"({a:.4f},{b:.4f},{c:.4f})" for a, b, c in pts) + "]"


def area(pts):
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                     for i in range(len(pts)))


def ccw(pts):
    return pts if area(pts) > 0 else pts[::-1]


def cham(pts, c):
    """chamfer every convex corner of a CCW polygon by c (skipped on short edges and on the axis)."""
    if c <= 0:
        return pts
    n = len(pts)
    out = []
    for i in range(n):
        p0, p1, p2 = pts[i - 1], pts[i], pts[(i + 1) % n]
        ax, ay = p1[0] - p0[0], p1[1] - p0[1]
        bx, by = p2[0] - p1[0], p2[1] - p1[1]
        la, lb = math.hypot(ax, ay), math.hypot(bx, by)
        cross = ax * by - ay * bx
        if p1[0] < 1e-6 or la < 2.4 * c or lb < 2.4 * c or cross / (la * lb + 1e-12) < 0.3:
            out.append(p1)
        else:
            out.append((p1[0] - ax / la * c, p1[1] - ay / la * c))
            out.append((p1[0] + bx / lb * c, p1[1] + by / lb * c))
    return out


def zig(r_even, r_odd, ua, ub, pitch):
    """thread / rib zig-zag from ua to ub; phase tied to absolute u so mating threads mesh."""
    h = pitch / 2
    k0, k1 = math.ceil(min(ua, ub) / h - 1e-9), math.floor(max(ua, ub) / h + 1e-9)
    ks = list(range(k0, k1 + 1))
    if ua > ub:
        ks.reverse()
    return [(r_even if k % 2 == 0 else r_odd, k * h) for k in ks]


def ring_at(n, r, z, a0=0.0):
    return [(r * math.cos(math.radians(a0 + 360.0 * i / n)), r * math.sin(math.radians(a0 + 360.0 * i / n)), z)
            for i in range(n)]


def part(name, expr, mat, u0, u1, note='', ex=None, host=None, final_ops='', prerot=True, glb='main', sec=None):
    PARTS.append(dict(name=name, expr=expr, mat=mat, u0=u0, u1=u1, note=note, ex=ex, host=host,
                      final_ops=final_ops, prerot=prerot, glb=glb, sec=sec))


def rev_expr(pts, segs=128):
    """Sculta's revolve closes an open (r,z) path to the axis, so a ring = outer solid minus inner plug."""
    pts = ccw(pts)
    n = len(pts)
    ax = [i for i in range(n) if pts[i][0] < 1e-6]
    if ax:
        i0 = [i for i in ax if pts[(i + 1) % n][0] > 1e-6][0]
        chain = [pts[(i0 + k) % n] for k in range(n)]
        while chain[-2][0] < 1e-6:
            chain.pop()
        if chain[0][1] > chain[-1][1]:
            chain.reverse()
        return f"revolve({P(chain)}, segs={segs})"
    ia = max(range(n), key=lambda i: (pts[i][1], -pts[i][0]))
    ib = min(range(n), key=lambda i: (pts[i][1], pts[i][0]))
    outer = [pts[(ib + k) % n] for k in range(((ia - ib) % n) + 1)]
    inner = [pts[(ia + k) % n] for k in range(((ib - ia) % n) + 1)][::-1]
    inner = [(inner[0][0], inner[0][1] - 1.0)] + inner + [(inner[-1][0], inner[-1][1] + 1.0)]
    return f"revolve({P(outer)}, segs={segs}) | cut(revolve({P(inner)}, segs={segs}))"


def rev(name, pts, mat, c=0.2, segs=128, post='', **kw):
    pts = cham(ccw(pts), c)
    us = [p[1] for p in pts]
    part(name, rev_expr(pts, segs) + post, mat, min(us), max(us), **kw)


# ------------------------------------------------------------------ glass
for e in ELS:
    prof = ccw(glass_profile(e))
    us = [p[1] for p in prof]
    part(f"glass_element_{e['n']}", rev_expr(prof, 128),
         'glass_optical_' + e['kind'], min(us), max(us), ex={1: 11, 2: 28, 3: 29, 4: 51, 5: 52, 6: 54, 7: 56, 8: 57, 9: 61}[e['n']],
         note=f"R1={e['R1']} R2={e['R2']} t={e['t']} dia={e['d']} ior={e['ior']} group {e['group']}")

# ------------------------------------------------------------------ inner optical cells, seats, baffles
MB = 'anodized_black_matte'
C = 0.04   # glass seat clearance
e1, e2, e3, e4, e5, e6, e7, e8, e9 = (E[i] for i in range(1, 10))

# front cell: seats E1 and the E2+E3 doublet, skirt encloses the iris
fc = [(17.53, 44.0), (20.35, 44.0), (20.35, 36.5), (18.6, 36.5), (18.6, 31.0), (17.3, 31.0), (17.3, 22.0),
      (16.3, 22.0), (16.3, 28.3), (11.9, 28.3), (11.0, 28.75), (11.0, 29.57), (14.03, 29.57), (14.03, 37.0),
      (15.2, 37.0), (15.2, 38.6), (15.9, 38.72), (15.5, 38.9), (16.2, 39.02), (15.8, 39.2), (16.5, 39.32)]
fc += follow(e1, 'rear', 16.5, 17.53, C)
assert fc[-len(follow(e1, 'rear', 16.5, 17.53, C))][1] > 39.4
assert abs(uf(e3, 12) - 0) > 0 and abs(ur(e3, 13.0) - 29.62) < 0.02, ur(e3, 13.0)
rev('lens_cell_front', fc, MB, c=0.15, note='front optical cell: seats G1 and G2, baffle ribs, iris skirt', ex=30)

# retaining ring for G2 (in front of element 2)
rg2 = follow(e2, 'front', 13.2, 14.0, 0.05) + [(14.0, 37.05), (15.2, 37.05), (15.2, 38.5), (13.7, 38.5), (13.2, 38.0)]
rev('lens_retainer_g2', rg2, MB, c=0.08, note='threaded retaining ring, group 2, spanner slots', ex=27,
    post=" | cut(box(1.4, 1.0, 0.9), at=[(14.45,0,38.5),(-14.45,0,38.5)])")

# name ring = retaining ring of element 1
lip_u = uf(e1, 16.9) + 0.05
nr = [(16.9, lip_u), (17.45, lip_u), (17.45, 44.15), (19.9, 44.15), (19.9, 47.0), (22.5, 47.0), (22.5, 51.0),
      (18.8, 51.0)]
for k in range(1, 13):
    r0_, u0_ = 18.8 - 1.9 * (k - 1) / 12, 51.0 - 7.8 * (k - 1) / 12
    nr += [(r0_, 51.0 - 7.8 * k / 12), (18.8 - 1.9 * k / 12, 51.0 - 7.8 * k / 12)]
NAME_U = 51.0
# rear cell: G3, spacer, E6, spacer, G5, E9
rc = [(13.53, 24.3), (13.53, ur(e8, 13.53) - C)] + follow(e8, 'rear', 13.53, 12.5, C)[1:] + \
     [(12.5, -1.2), (11.2, -1.9)] + follow(e9, 'front', 11.2, 12.03, C) + \
     [(12.03, -5.7), (15.6, -5.7), (15.6, 22.0), (16.25, 22.0), (16.25, 24.3)]
rev('lens_cell_rear', rc, MB, c=0.15, note='rear optical cell: seats G3..G6', ex=60)

rg3 = [(10.9, uf(e4, 12.0) + 0.045), (13.9, uf(e4, 12.0) + 0.045), (13.9, 24.75), (11.7, 24.75), (10.9, 24.25)]
rev('lens_retainer_g3', rg3, MB, c=0.08, note='threaded retaining ring behind the stop, spanner slots', ex=50,
    post=" | cut(box(1.4, 1.0, 0.8), at=[(13.2,0,24.75),(-13.2,0,24.75)])")

spa = follow(e5, 'rear', 13.5, 12.4, C) + [(12.0, 12.95)] + follow(e6, 'front', 12.4, 13.5, C)
rev('lens_spacer_a', spa, MB, c=0, note='spacer ring between elements 5 and 6 with baffle rib', ex=53)
spb = follow(e6, 'rear', 13.5, 12.4, C) + [(12.4, 8.65), (11.9, 8.3), (12.4, 7.97), (11.9, 7.65), (12.4, 7.32),
                                            (11.9, 7.0), (12.4, 6.67)] + follow(e7, 'front', 12.4, 13.5, C)
rev('lens_spacer_b', spb, MB, c=0, note='spacer ring between elements 6 and 7 with baffle ribs', ex=55)

rr = follow(e9, 'rear', 11.2, 12.2, C) + [(12.2, -5.6), (11.6, -5.6), (11.2, -5.2)]
rev('lens_retainer_rear', rr, MB, c=0.06, note='threaded retaining ring of the rear element, spanner slots', ex=62,
    post=" | cut(box(1.2, 0.9, 0.7), at=[(11.9,0,-5.6),(-11.9,0,-5.6)])")

# ------------------------------------------------------------------ iris
NB = 10
RP, RB, ROUT = 14.2, 10.8, 15.45        # pivot circle, blade inner-edge radius, blade outer radius
HOUSING_R = 10.7                         # clear radius of the carrier ring
BT, BSTEP = 0.15, 0.17


def blade_open():
    pts = []
    a0, a1 = -5.0, 122.0
    n = 40
    for i in range(n + 1):
        a = math.radians(a0 + (a1 - a0) * i / n)
        pts.append((RB * math.cos(a), RB * math.sin(a)))
    for i in range(n, -1, -1):
        ad = a0 + (a1 - a0) * i / n
        ro = ROUT if ad < 70 else ROUT - (ROUT - RB - 1.6) * ((ad - 70) / (a1 - 70)) ** 1.5
        ro = min(ro, RP + 0.85 + max(0.0, ad - a0) * 0.04)
        a = math.radians(ad)
        pts.append((ro * math.cos(a), ro * math.sin(a)))
    return pts


def rot2(p, a, c=(0, 0)):
    ca, sa = math.cos(a), math.sin(a)
    x, y = p[0] - c[0], p[1] - c[1]
    return (c[0] + x * ca - y * sa, c[1] + x * sa + y * ca)


def blades_at(phi):
    base = [rot2(p, phi, (RP, 0)) for p in blade_open()]
    return [[rot2(p, math.radians(360.0 * i / NB)) for p in base] for i in range(NB)]


def iris_stats(phi):
    import numpy as np
    polys = blades_at(phi)
    g = np.linspace(-HOUSING_R, HOUSING_R, 430)
    X, Y = np.meshgrid(g, g)
    inside = X * X + Y * Y <= HOUSING_R ** 2
    covered = np.zeros_like(inside)
    for poly in polys:
        px = np.array([p[0] for p in poly]); py = np.array([p[1] for p in poly])
        c = np.zeros_like(inside)
        j = len(poly) - 1
        for i in range(len(poly)):
            cond = ((py[i] > Y) != (py[j] > Y)) & (X < (px[j] - px[i]) * (Y - py[i]) / (py[j] - py[i] + 1e-12) + px[i])
            c ^= cond
            j = i
        covered |= c
    op = inside & ~covered
    cell = (g[1] - g[0]) ** 2
    A = op.sum() * cell
    rr_ = np.sqrt(X * X + Y * Y)
    rmax_open = rr_[op].max() if op.any() else 0
    rmax_blade = max(math.hypot(*p) for poly in polys for p in poly)
    return A, rmax_open, rmax_blade


def solve_iris(target_dia):
    lo, hi = 0.0, math.radians(45)
    tgtA = math.pi * target_dia ** 2 / 4
    for _ in range(22):
        mid = (lo + hi) / 2
        A, _, _ = iris_stats(mid)
        if A > tgtA:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


PHI = solve_iris(STOP_DIA_SET)
IRIS_A, IRIS_RMAX_OPEN, IRIS_RMAX_BLADE = iris_stats(PHI)
IRIS_EQ_DIA = 2 * math.sqrt(IRIS_A / math.pi)
IRIS_INRADIUS = RB - 2 * RP * math.sin(PHI / 2)
assert IRIS_RMAX_OPEN < IRIS_INRADIUS * 1.2 + 0.2, ('iris leaks light', IRIS_RMAX_OPEN, IRIS_INRADIUS)
assert IRIS_RMAX_BLADE < 16.25, IRIS_RMAX_BLADE
BL0 = STOP_U - (NB * BSTEP - (BSTEP - BT)) / 2
for i, poly in enumerate(blades_at(PHI)):
    z0 = BL0 + i * BSTEP
    part(f"iris_blade_{i + 1:02d}", f"extrude2d({P(ccw(poly))}, {z0:.4f}, {z0 + BT:.4f})", 'steel_blued_blade',
         z0, z0 + BT, note='diaphragm leaf, pivot on the carrier ring', ex=40 + i * 0.01)
pins = [(RP * math.cos(math.radians(36 * i)), RP * math.sin(math.radians(36 * i)), (BL0 - 0.06 + 27.45) / 2) for i in range(NB)]
rev('iris_carrier_ring', [(HOUSING_R, 27.4), (16.2, 27.4), (16.2, 28.25), (HOUSING_R + 0.5, 28.25)], MB, c=0.1,
    post=f" | add(cyl(0.42, {27.45 - (BL0 - 0.06):.3f}, segs=16), at={P3(pins)})",
    note='fixed blade carrier ring with 10 pivot pins', ex=39)
rev('iris_actuator_ring', [(10.9, 24.92), (16.2, 24.92), (16.2, 25.45), (10.9, 25.45)], 'brass', c=0.08,
    post=f" | cut(cyl(0.55, 2, segs=16), at={P3(ring_at(NB, 12.7, 25.2, 18))})",
    note='rotating actuator ring (drives the blades)', ex=41)
ARM_A = 205.0
part('iris_actuator_arm',
     f"box(4.6, 1.5, 0.53, at=(18.0, 0, 25.185)) | add(box(1.0, 1.5, 14.08, at=(19.8, 0, 31.96))) | add(box(5.2, 1.5, 0.9, at=(21.9, 0, 38.55))) | rot(0, 0, {ARM_A})",
     'brass', 24.92, 39.0, note='coupling arm from the actuator ring to the aperture ring', host='iris_actuator_ring')

# ------------------------------------------------------------------ outer mechanics
AB = 'anodized_black'
rev('lens_name_ring', nr, AB, c=0.12, ex=10, note='front name ring / retaining ring of element 1',
    post=" | cut(box(1.6, 1.0, 1.2), at=[(21.4,0,51.0),(-21.4,0,51.0)])")

fb = [(20.4, 28.6), (21.05, 28.6), (21.05, 30.05), (23.6, 30.05), (23.6, 46.2), (24.6, 46.2), (24.6, 56.0), (23.0, 56.0)] + \
     zig(23.0, 22.6, 55.7, 47.2, 0.75) + [(22.6, 46.9), (20.4, 46.9)]
rev('lens_barrel_front', fb, AB, c=0.25, ex=14, note='front barrel with 46 mm filter thread (0.75 pitch ridges)')

apr = [(23.7, 37.2), (26.2, 37.2), (26.2, 41.0), (26.6, 41.3), (26.6, 45.6), (26.2, 46.0), (23.7, 46.0)]
APR_R = 26.2
rev('lens_aperture_ring', apr, AB, c=0.2, ex=16, note='aperture ring, knurled grip, full stops 1.4-16',
    post=f" | cut(cyl(0.42, 3.9, segs=8), at={P3(ring_at(120, 26.78, 43.45))})")

DOF_R = 27.0
dofp = [(23.65, 30.2), (27.0, 30.2), (27.0, 36.3), (26.4, 37.0), (23.65, 37.0)]
rev('lens_dof_ring', dofp, AB, c=0.25, ex=18, note='fixed ring with depth-of-field scale and index')

FOC_R = 27.2
fr = [(21.2, 11.2), (28.6, 11.2), (28.6, 21.8), (26.9, 21.8), (26.9, 22.4), (27.2, 22.4), (27.2, 30.0),
      (21.2, 30.0), (21.2, 28.0), (24.6, 28.0), (24.6, 13.2), (21.2, 13.2)]
NSC = 20
rev('lens_focus_ring', fr, AB, c=0.3, ex=70, note='focusing ring: scalloped grip, distance scale band',
    post=f" | cut(cyl(4.5, 8.0, segs=28), at={P3(ring_at(NSC, 32.25, 16.5, 9))})")
# focusing tab
tab = [(-6.6, -27.9), (-4.9, -35.9)]
for i in range(1, 12):
    t = math.radians(-44.0 + 88.0 * i / 12)
    tab.append((7.05 * math.sin(t), -41.0 + 7.05 * math.cos(t)))
tab += [(4.9, -35.9), (6.6, -27.9)]
TAB_A = -22.0
part('lens_focus_tab', f"extrude2d({P(ccw(tab))}, 13.9, 19.1) | bevel(sharp, 0.6) | rot(0, 0, {TAB_A})", AB,
     13.9, 19.1, note='focusing finger tab', host='lens_focus_ring')

hi_ = [(15.65, 21.6), (15.65, 3.2), (18.0, 3.2)] + zig(18.5, 18.0, 3.5, 21.4, 1.0) + [(18.0, 21.6)]
rev('lens_helicoid_inner', hi_, 'brass', c=0, ex=74, note='inner focusing helicoid (brass)')
ho = [(20.6, 3.0), (20.6, 21.0), (18.57, 21.0)] + zig(18.57, 18.07, 20.8, 3.3, 1.0) + [(18.57, 3.0)]
rev('lens_helicoid_outer', ho, 'aluminum_machined', c=0, ex=76, note='outer focusing helicoid (aluminium)')

rb = [(20.75, 2.72), (25.3, 2.72), (27.0, 5.0), (27.0, 11.0), (23.5, 11.0), (23.5, 5.5), (21.05, 5.5), (21.05, 12.6), (20.75, 12.6)]
rev('lens_barrel_rear', rb, AB, c=0.25, ex=80, note='rear fixed barrel')
IDX_A = 135.0
part('lens_mount_index', f"sphere(1.25) | scale(1, 1, 1) | move({26.5 * math.cos(math.radians(IDX_A)):.3f}, "
     f"{26.5 * math.sin(math.radians(IDX_A)):.3f}, 7.6)", 'paint_white_fill', 6.35, 8.85,
     note='mounting index bead', host='lens_barrel_rear')

rev('lens_rf_cam_ring', [(15.7, -8.0), (16.9, -8.0), (16.9, 3.3), (15.7, 3.3)], 'brass', c=0.12, ex=84, segs=96,
    post=" | cut(box(60, 60, 4) | rot(2.4, 0, 0) | move(0, 0, -9.62))", note='rangefinder coupling cam ring (sloped cam face)')

rev('lens_mount_shim', [(18.4, 2.61), (25.0, 2.61), (25.0, 2.71), (18.4, 2.71)], 'brass', c=0, ex=86,
    note='0.1 mm brass focus-adjustment shim between barrel and mount')
rev('lens_rear_baffle', [(10.9, -6.35), (15.5, -6.35), (15.5, -5.75), (11.5, -5.75)], MB, c=0.1, ex=64,
    note='rear light baffle behind the last element')


def radial(r, ln, rc, u, a, segs=16):
    return f"cyl({r}, {ln}, segs={segs}, axis=x, at=({rc}, 0, {u})) | rot(0, 0, {a})"


def secflag(a):
    c = math.cos(math.radians(a))
    return 'drop' if c > 0.12 else ('keep' if c < -0.12 else None)


part('lens_aperture_detent_ball', f"sphere(0.62) | move(23.45, 0, 44.0) | rot(0, 0, 60)", 'steel_screw', 43.38, 44.62,
     note='click-stop detent ball of the aperture ring', host='lens_barrel_front', sec='drop')
part('lens_aperture_detent_spring', radial(0.45, 2.0, 21.85, 44.0, 60), 'steel_screw', 43.55, 44.45,
     note='detent spring (simplified as a plunger)', host='lens_barrel_front', sec='drop')
part('lens_helicoid_key', f"box(1.7, 2.2, 8.0, at=(18.75, 0, 10.0)) | rot(0, 0, 300)", 'brass', 6.0, 14.0,
     note='helicoid guide key (keeps the optical unit from rotating)', host='lens_helicoid_outer', sec='drop')
for i, uu in enumerate((8.0, 12.0)):
    part(f'lens_helicoid_key_screw_{i + 1}', radial(0.65, 1.7, 20.15, uu, 300), 'steel_screw', uu - 0.65, uu + 0.65,
         note='guide key screw', host='lens_helicoid_outer', sec='drop')
part('lens_focus_stop_pin', radial(0.7, 2.6, 21.7, 12.2, 150), 'steel_screw', 11.5, 12.9,
     note='infinity / close-focus stop pin', host='lens_helicoid_outer', sec='keep')
for i, a in enumerate((30, 150, 270)):
    part(f'lens_rf_cam_screw_{i + 1}', radial(0.7, 1.3, 16.3, 1.2, a), 'steel_screw', 0.5, 1.9,
         note='screw fixing the rangefinder cam ring', host='lens_rf_cam_ring', sec=secflag(a))
# bayonet mount
mt = [(17.0, -5.6), (18.2, -5.6), (18.2, 0.0), (25.2, 0.0), (25.2, 2.6), (17.0, 2.6)]
LUGS = [42.0, 133.0, 226.0, 317.0]
lug_expr = ""
for la in LUGS:
    sec = [(17.9 * math.cos(math.radians(la + d)), 17.9 * math.sin(math.radians(la + d))) for d in range(-18, 19, 4)] + \
          [(19.5 * math.cos(math.radians(la + d)), 19.5 * math.sin(math.radians(la + d))) for d in range(17, -18, -2)]
    lug_expr += f" | add(extrude2d({P(ccw(sec))}, -5.6, -4.0))"
SCREW_A = [0.0, 90.0, 180.0, 270.0]
SCR_R = 21.7
holes = [(SCR_R * math.cos(math.radians(a)), SCR_R * math.sin(math.radians(a)), 0.5) for a in SCREW_A]
rev('lens_mount_bayonet', mt, 'chrome_mount', c=0.25, ex=90,
    post=lug_expr + f" | cut(cyl(1.42, 3.0, segs=24), at={P3(holes)})"
         f" | cut(box(3.0, 2.2, 6), at=[({25.2 * math.cos(math.radians(250)):.3f},{25.2 * math.sin(math.radians(250)):.3f},1.3)])",
    note='4-lug bayonet mount, chrome-plated brass, plain face with 4 screws, seat at y=0')
for i, a in enumerate(SCREW_A):
    x, y = SCR_R * math.cos(math.radians(a)), SCR_R * math.sin(math.radians(a))
    part(f"lens_mount_screw_{i + 1}",
         f"cyl(1.32, 1.9, segs=24, at=(0,0,1.01)) | cut(box(3.2, 0.42, 0.8, at=(0,0,0.06))) | rot(0, 0, {35 + 47 * i}) | move({x:.3f}, {y:.3f}, 0)",
         'steel_screw', 0.06, 1.96, note='slotted mount screw', host='lens_mount_bayonet')
# grub screws in the focus ring groove
for i in range(3):
    a = 60 + 120 * i
    part(f"lens_focus_grub_screw_{i + 1}",
         f"cyl(0.7, 2.4, segs=16, axis=x, at=(26.0, 0, 22.1)) | cut(box(1.0, 0.3, 1.6, at=(27.2, 0, 22.1))) | rot(0, 0, {a})",
         'steel_screw', 21.4, 22.8, note='grub screw locking the focus ring', host='lens_focus_ring')

# ------------------------------------------------------------------ hood (removable, screw-in, vented)
hm = [(21.6, 52.6), (22.53, 52.6)] + zig(22.93, 22.53, 52.9, 55.8, 0.75) + \
     [(22.5, 56.1), (25.8, 56.1), (25.8, 59.0), (21.6, 59.0)]
rev('hood_mount_ring', hm, AB, c=0.2, ex=4, note='hood base: 46 mm male thread and knurled collar',
    post=f" | cut(cyl(0.42, 1.9, segs=8), at={P3(ring_at(116, 25.98, 57.55))})")
hs = [(23.2, 59.05), (25.8, 59.05), (25.8, 59.8), (30.2, 70.0), (30.2, 71.6), (29.0, 71.6), (29.0, 70.3)]
rev('hood_shade', hs, AB, c=0.25, ex=2, note='vented round hood shade (4 vents)',
    post=" | cut(box(90, 26, 4.8, at=(0, 0, 64.8))) | cut(box(26, 90, 4.8, at=(0, 0, 64.8)))")

# ------------------------------------------------------------------ caps (second GLB)
cf = [(0, 56.5), (0, 57.7), (26.0, 57.7), (26.0, 50.4), (24.75, 50.4), (24.75, 56.5)]
rev('cap_front', cf, 'plastic_black_satin', c=0.3, glb='caps', note='push-on front cap')
cr = [(0, -10.6), (22.0, -10.6), (22.0, -2.4), (26.6, -2.4), (26.6, -0.05), (20.2, -0.05), (20.2, -9.4), (0, -9.4)]
rev('cap_rear', cr, 'plastic_black_satin', c=0.3, glb='caps', note='rear cap (occupies the body side of the flange)',
    post=f" | cut(cyl(0.6, 2.0, segs=8), at={P3(ring_at(60, 26.8, -1.2))})")

# ------------------------------------------------------------------ engravings (final coordinates)
TD = 0.65       # cutter depth


# --- single-stroke engraver font (own design): polylines in a cap-height-1 box, buffered to polygons
def _arc(cx, cy, rx, ry, a0, a1, n=12):
    return [(cx + rx * math.cos(math.radians(a0 + (a1 - a0) * i / n)), cy + ry * math.sin(math.radians(a0 + (a1 - a0) * i / n)))
            for i in range(n + 1)]


def _loop(cx, cy, rx, ry, n=22):
    return ('loop', [(cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n)) for i in range(n)])


_six_stem = [(0.50, 0.99), (0.36, 0.90), (0.20, 0.72), (0.08, 0.52), (0.02, 0.36)]
FONT = {   # char: (advance width, [strokes])   stroke = list of points | ('loop', pts) | ('dot', (x, y))
    '0': (0.60, [_loop(0.30, 0.5, 0.30, 0.5)]),
    '1': (0.36, [[(0.04, 0.74), (0.30, 1.0), (0.30, 0.0)]]),
    '2': (0.60, [_arc(0.30, 0.70, 0.30, 0.30, 165, -42, 12) + [(0.0, 0.0), (0.60, 0.0)]]),
    '3': (0.58, [_arc(0.27, 0.745, 0.27, 0.255, 155, -90, 10), _arc(0.27, 0.245, 0.31, 0.245, 90, -155, 10)]),
    '4': (0.64, [[(0.46, 0.0), (0.46, 1.0), (0.0, 0.30), (0.64, 0.30)]]),
    '5': (0.58, [[(0.54, 1.0), (0.08, 1.0), (0.05, 0.55)], _arc(0.27, 0.32, 0.31, 0.32, 138, -150, 12)]),
    '6': (0.60, [_loop(0.30, 0.31, 0.30, 0.31), _six_stem]),
    '7': (0.58, [[(0.0, 1.0), (0.58, 1.0), (0.20, 0.0)]]),
    '8': (0.60, [_loop(0.30, 0.755, 0.255, 0.245), _loop(0.30, 0.26, 0.30, 0.26)]),
    '9': (0.60, [_loop(0.30, 0.69, 0.30, 0.31), [(0.60 - x, 1.0 - y) for x, y in _six_stem]]),
    '.': (0.16, [('dot', (0.08, 0.07))]),
    ':': (0.16, [('dot', (0.08, 0.14)), ('dot', (0.08, 0.62))]),
    'H': (0.64, [[(0, 0), (0, 1)], [(0.64, 0), (0.64, 1)], [(0, 0.5), (0.64, 0.5)]]),
    'A': (0.70, [[(0, 0), (0.35, 1), (0.70, 0)], [(0.125, 0.32), (0.575, 0.32)]]),
    'L': (0.52, [[(0, 1), (0, 0), (0.52, 0)]]),
    'D': (0.64, [[(0, 0), (0, 1)], [(0, 1), (0.26, 1)] + _arc(0.26, 0.5, 0.38, 0.5, 78, -78, 12) + [(0.26, 0), (0, 0)]]),
    'E': (0.54, [[(0.54, 1), (0, 1), (0, 0), (0.54, 0)], [(0, 0.5), (0.44, 0.5)]]),
    'N': (0.64, [[(0, 0), (0, 1), (0.64, 0), (0.64, 1)]]),
    'M': (0.78, [[(0, 0), (0, 1), (0.39, 0.22), (0.78, 1), (0.78, 0)]]),
    'F': (0.52, [[(0.52, 1), (0, 1), (0, 0)], [(0, 0.5), (0.42, 0.5)]]),
    'T': (0.64, [[(0, 1), (0.64, 1)], [(0.32, 1), (0.32, 0)]]),
    'O': (0.72, [_loop(0.36, 0.5, 0.36, 0.5)]),
    'm': (0.70, [[(0, 0.64), (0, 0)], [(0, 0.44)] + _arc(0.175, 0.46, 0.175, 0.18, 170, 10, 8) + [(0.35, 0.0)],
                 [(0.35, 0.44)] + _arc(0.525, 0.46, 0.175, 0.18, 170, 10, 8) + [(0.70, 0.0)]]),
    'f': (0.34, [_arc(0.28, 0.80, 0.16, 0.19, 50, 175, 6) + [(0.12, 0.0)], [(0.0, 0.60), (0.30, 0.60)]]),
    't': (0.34, [[(0.12, 0.90), (0.12, 0.16)] + _arc(0.27, 0.16, 0.15, 0.16, 190, 290, 5), [(0.0, 0.60), (0.30, 0.60)]]),
    'o': (0.50, [_loop(0.25, 0.31, 0.25, 0.31, 18)]),
    '~': (1.14, [_loop(0.29, 0.5, 0.29, 0.25, 20), _loop(0.85, 0.5, 0.29, 0.25, 20)]),      # infinity
}


def _split(pts, lim=58.0):
    out, cur = [], [pts[0]]
    for i in range(1, len(pts) - 1):
        cur.append(pts[i])
        a1 = math.atan2(pts[i][1] - pts[i - 1][1], pts[i][0] - pts[i - 1][0])
        a2 = math.atan2(pts[i + 1][1] - pts[i][1], pts[i + 1][0] - pts[i][0])
        d = abs((a2 - a1 + math.pi) % (2 * math.pi) - math.pi)
        if math.degrees(d) > lim:
            out.append(cur)
            cur = [pts[i]]
    cur.append(pts[-1])
    out.append(cur)
    return out


def _offsets(pts, t, closed):
    n = len(pts)

    def nrm(a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy) or 1e-9
        return (-dy / L, dx / L)
    left, right = [], []
    for i in range(n):
        n1 = nrm(pts[i - 1], pts[i]) if (closed or i > 0) else None
        n2 = nrm(pts[i], pts[(i + 1) % n]) if (closed or i < n - 1) else None
        n1 = n1 or n2
        n2 = n2 or n1
        mx, my = n1[0] + n2[0], n1[1] + n2[1]
        L = math.hypot(mx, my)
        mx, my = mx / L, my / L
        k = t / 2 / max(mx * n1[0] + my * n1[1], 0.5)
        left.append((pts[i][0] + mx * k, pts[i][1] + my * k))
        right.append((pts[i][0] - mx * k, pts[i][1] - my * k))
    return left, right


def _cap(p, q, t, n=5):
    """semicircle around end point p, bulging away from q, from the right side to the left side."""
    a = math.atan2(p[1] - q[1], p[0] - q[0])
    return [(p[0] + t / 2 * math.cos(a - math.pi / 2 + math.pi * i / n), p[1] + t / 2 * math.sin(a - math.pi / 2 + math.pi * i / n))
            for i in range(1, n)]


GLYPHS = {}


def glyph(ch, h):
    key = (ch, round(h * 100))
    if key in GLYPHS:
        return GLYPHS[key]
    w, strokes = FONT[ch]
    t = max(0.2, 0.125 * h)
    sc = lambda p: ((p[0] - w / 2) * h, (p[1] - 0.5) * h)
    polys = []
    for st in strokes:
        if isinstance(st, tuple) and st[0] == 'dot':
            c = sc(st[1])
            r = t * 0.62
            polys.append(f"extrude2d({P([(c[0] + r * math.cos(2 * math.pi * i / 12), c[1] + r * math.sin(2 * math.pi * i / 12)) for i in range(12)])}, 0, {TD})")
        elif isinstance(st, tuple):
            pts = [sc(p) for p in st[1]]
            l, r = _offsets(pts, t, True)
            outer, inner = (l, r) if abs(area(l)) > abs(area(r)) else (r, l)
            polys.append(f"extrude2d({P(ccw(outer))}, 0, {TD}, holes=[{P(ccw(inner))}])")
        else:
            for seg in _split([sc(p) for p in st]):
                l, r = _offsets(seg, t, False)
                poly = r + _cap(seg[-1], seg[-2], t) + l[::-1] + _cap(seg[0], seg[1], t)
                polys.append(f"extrude2d({P(ccw(poly))}, 0, {TD})")
    name = f"_g{ord(ch)}_{key[1]}"
    HELPERS.append(f"{name} = " + " | add(".join([polys[0]] + [q + ")" for q in polys[1:]]))
    GLYPHS[key] = name
    return name


def text_expr(s, h):
    """string as a union of glyph solids: centred on the origin, x right, y up, z in [0, TD]."""
    key = ('S' + s, round(h * 100))
    if key in GLYPHS:
        return GLYPHS[key]
    if len(s) == 1:
        return glyph(s, h)
    gap = 0.24 * h
    ws = [FONT[c][0] * h for c in s]
    total = sum(ws) + gap * (len(s) - 1)
    x = -total / 2
    items = []
    for c, w in zip(s, ws):
        items.append(f"{glyph(c, h)} | move({x + w / 2:.4f}, 0, 0)")
        x += w + gap
    name = f"_s{len(GLYPHS)}_{key[1]}"
    HELPERS.append(f"{name} = " + " | add(".join([items[0]] + [q + ")" for q in items[1:]]))
    GLYPHS[key] = name
    return name


def text_width(s, h):
    return sum(FONT[c][0] * h for c in s) + 0.24 * h * (len(s) - 1)


def cyl_txt(s, R, u, a, h, din=0.35):
    """text on the outside of a ring of radius R, centred at axial u and angle a (deg from top, + toward +X)."""
    return f"{text_expr(s, h)} | rot(0,0,180) | move(0, {-u:.3f}, {R - din:.3f}) | rot(0, {a:.3f}, 0)"


def cyl_box(w, ln, R, u, a, din=0.35):
    return f"box({w}, {ln}, {TD}, at=(0, {-u:.3f}, {R - din + TD / 2:.3f})) | rot(0, {a:.3f}, 0)"


def cyl_dot(r, R, u, a, din=0.35):
    return f"cyl({r}, {TD}, segs=20, at=(0, {-u:.3f}, {R - din + TD / 2:.3f})) | rot(0, {a:.3f}, 0)"


def cyl_inf(R, u, a, h=1.9, din=0.35):
    return cyl_txt('~', R, u, a, h, din)


def face_txt(ch, r, u_face, a, h, din=0.35):
    """one glyph on a forward-facing (-Y) flat face, tops pointing outward, at clock angle a (deg, clockwise seen from the front)."""
    return f"{glyph(ch, h)} | rot(90,0,0) | move(0, {-u_face + din:.3f}, {r:.3f}) | rot(0, {a:.3f}, 0)"


def union(name, items):
    HELPERS.append(f"{name} = " + "\n  | add(".join([items[0]] + [it + ")" for it in items[1:]]))


def paint_shell(R, u0, u1):
    return rev_expr([(R - 0.7, u0), (R - 0.05, u0), (R - 0.05, u1), (R - 0.7, u1)], 128) + " | rot(90,0,0)"


ENG = {}   # part name -> helper cutter names
if ENGRAVE:
    # --- aperture ring: full stops, 11 deg apart, ring set to f/4
    STOPS = ["1.4", "2", "2.8", "4", "5.6", "8", "11", "16"]
    items = [cyl_txt(s, APR_R, 39.1, (i - 3) * 11.0, 1.7) for i, s in enumerate(STOPS)]
    union('_t_apr', items)
    ENG['lens_aperture_ring'] = ['_t_apr']
    part('lens_paint_aperture_scale', f"_t_apr | intersect({paint_shell(APR_R, 37.3, 40.9)})", 'paint_white_fill',
         38.2, 40.0, prerot=False, host='lens_aperture_ring', note='paint fill of the aperture numbers')
    # --- DOF ring: index line + aperture index dot + DOF pairs
    k_deg = 110.0 / (EFL ** 2 / (700 - 2 * EFL)) * 0.03          # deg of focus-ring rotation per f-number (CoC 0.03)
    items = [cyl_box(0.35, 3.2, DOF_R, 31.9, 0.0), cyl_dot(0.55, DOF_R, 35.3, 0.0)]
    for N in (4, 8, 11, 16):
        for sg in (-1, 1):
            a = sg * N * k_deg
            items.append(cyl_box(0.28, 1.5, DOF_R, 31.15, a))
            items.append(cyl_txt(str(N), DOF_R, 33.3, a, 1.35))
    union('_t_dofi', items[:2])
    union('_t_dof', items[2:])
    ENG['lens_dof_ring'] = ['_t_dofi', '_t_dof']
    part('lens_paint_index', f"_t_dofi | intersect({paint_shell(DOF_R, 30.2, 36.2)})", 'paint_white_fill',
         30.3, 35.9, prerot=False, host='lens_dof_ring', note='paint fill: focus index line and aperture index dot')
    part('lens_paint_dof_scale', f"_t_dof | intersect({paint_shell(DOF_R, 30.3, 36.2)})", 'paint_white_fill',
         30.4, 35.9, prerot=False, host='lens_dof_ring', note='paint fill: depth-of-field scale (aperture number pairs and lines)')
    # --- distance scale on the focus ring (metres white, feet yellow)
    def ang_d(d_m):
        return 110.0 * (EFL ** 2 / (d_m * 1000 - 2 * EFL)) / (EFL ** 2 / (700 - 2 * EFL))
    m_marks = [("5", 5), ("3", 3), ("2", 2), ("1.5", 1.5), ("1.2", 1.2), ("1", 1.0), ("0.8", 0.8), ("0.7", 0.7)]
    items = [cyl_inf(FOC_R, 27.9, 0.0)] + [cyl_txt(s, FOC_R, 27.9, ang_d(d), 1.8) for s, d in m_marks]
    items.append(cyl_txt("m", FOC_R, 27.9, -11.0, 1.8))
    union('_t_m', items)
    ft_marks = [("15", 15), ("10", 10), ("7", 7), ("5", 5), ("4", 4), ("3", 3), ("2.5", 2.5)]
    items = [cyl_txt(s, FOC_R, 24.7, ang_d(d * 0.3048), 1.6) for s, d in ft_marks]
    items.append(cyl_txt("ft", FOC_R, 24.7, -11.0, 1.6))
    union('_t_ft', items)
    ENG['lens_focus_ring'] = ['_t_m', '_t_ft']
    part('lens_paint_distance_m', f"_t_m | intersect({paint_shell(FOC_R, 26.6, 29.2)})", 'paint_white_fill',
         26.9, 28.9, prerot=False, host='lens_focus_ring', note='paint fill: distance scale in metres')
    part('lens_paint_distance_ft', f"_t_ft | intersect({paint_shell(FOC_R, 23.6, 25.8)})", 'paint_yellow_fill',
         23.9, 25.5, prerot=False, host='lens_focus_ring', note='paint fill: distance scale in feet')
    # --- name ring (flat front face), glyphs placed one by one by angle
    NAME, SERIAL = "HALDEN 35mm 1:1.4", "No 3507142"
    HN, RN = 1.75, 20.35
    items = []
    for txt, centre in ((NAME, 0.0), (SERIAL, 180.0)):
        ws = [(FONT[ch][0] if ch != ' ' else 0.45) * HN for ch in txt]
        gap = 0.30 * HN
        x = -(sum(ws) + gap * (len(txt) - 1)) / 2
        for ch, w in zip(txt, ws):
            if ch != ' ':
                items.append(face_txt(ch, RN, NAME_U, centre + math.degrees((x + w / 2) / RN), HN))
            x += w + gap
    union('_t_name', items)
    ENG['lens_name_ring'] = ['_t_name']
    part('lens_paint_name_ring', f"_t_name | intersect(box(60, 0.6, 60, at=(0, {-(NAME_U - 0.05 - 0.3):.3f}, 0)))", 'paint_white_fill',
         NAME_U - 0.35, NAME_U - 0.05, prerot=False, host='lens_name_ring', note='paint fill: HALDEN 35MM 1:1.4 and serial number')
    # --- front cap logo
    HELPERS.append(f"_t_cap = {text_expr('HALDEN', 4.6)} | rot(90,0,0) | move(0, {-57.7 + 0.35:.3f}, 0)")
    ENG['cap_front'] = ['_t_cap']
    part('cap_front_paint_logo', f"_t_cap | intersect(box(60, 0.6, 60, at=(0, {-(57.7 - 0.05 - 0.3):.3f}, 0)))", 'paint_white_fill',
         57.35, 57.65, prerot=False, host='cap_front', glb='caps', note='paint fill of the cap lettering')


# ------------------------------------------------------------------ emit
def emit(glb, section=False):
    L = ['units("mm")', f'# HALDEN 35mm 1:1.4 -- generated by gen_lens.py ({glb})']
    if section:
        L.append('_half = box(300, 300, 300, at=(150.07, 0, 0))')
    L += HELPERS
    SEC_DROP = {'lens_mount_screw_1', 'lens_focus_grub_screw_1', 'lens_focus_grub_screw_3'}      # wholly on the removed (+X) side
    SEC_KEEP = {'lens_mount_screw_3', 'lens_focus_grub_screw_2', 'lens_focus_tab', 'lens_mount_index', 'iris_actuator_arm'}
    for p in PARTS:
        if p['glb'] != glb or (section and (p['name'] in SEC_DROP or p['sec'] == 'drop')) or ((NOHOOD or section) and p['name'].startswith('hood_')):
            continue
        s = f"{p['name']} = {p['expr']}"
        if p['prerot']:
            s += "\n  | rot(90, 0, 0)"
        for h in ENG.get(p['name'], []):
            s += f" | cut({h})"
        s += p['final_ops']
        if section and p['name'] not in SEC_KEEP and p['sec'] != 'keep':
            s += " | bisect(normal=(1,0,0), offset=0.0)"
        s += " | smooth(angle=28)"
        m = p['mat']
        if m.startswith('glass'):
            e = E[int(p['name'].split('_')[-1])]
            col = '(0.96,1.0,0.98)' if e['kind'] == 'crown' else '(1.0,0.98,0.94)'
            s += f"\n  | mat(\"{m}\", color={col}, metallic=0.0, roughness=0.0, transmission=1.0, ior={e['ior']})"
        else:
            s += f"\n  | mat(\"{m}\", {MATS[m]})"
        L.append(s)
    return "\n".join(L) + "\n"


def explode():
    order = sorted([p for p in PARTS if p['ex'] is not None and p['glb'] == 'main'], key=lambda p: p['ex'])
    off = {}
    # anchor: the mount stays put; everything else is pushed forward (-Y) in order
    cursor = None
    for p in reversed(order):
        if cursor is None:
            off[p['name']] = 0.0
            cursor = p['u1']
        else:
            gap = 0.9 if p['name'].startswith('iris_blade') else 5.0
            off[p['name']] = (cursor + gap) - p['u0']
            cursor = cursor + gap + (p['u1'] - p['u0'])
    for p in PARTS:
        if p['host']:
            off[p['name']] = off.get(p['host'], 0.0)
    off['cap_front'] = max(off.values()) + 25.0
    off['cap_front_paint_logo'] = off['cap_front']
    off['cap_rear'] = -30.0
    return [p['name'] for p in order], off


def manifest(stats=None):
    order, off = explode()
    els = []
    for e in ELS:
        els.append(dict(node=f"glass_element_{e['n']}", group=e['group'], material='glass_optical_' + e['kind'],
                        ior=e['ior'], radius_front_mm=e['R1'], radius_rear_mm=e['R2'], centre_thickness_mm=e['t'],
                        diameter_mm=e['d'], edge_thickness_mm=round(e['edge_t'], 3),
                        y_front_vertex_mm=round(-(U0 - e['s']), 3), y_rear_vertex_mm=round(-(U0 - e['s'] - e['t']), 3),
                        clear_semi_dia_front_mm=e.get('hc1'), clear_semi_dia_rear_mm=e.get('hc2')))
    man = dict(
        name='camera_lens', title='HALDEN 35mm 1:1.4 (fictional, original design)', units='m', up='Z',
        glbs=['camera_lens.glb', 'camera_lens_caps.glb'],
        interface=dict(optical_axis='Y through x=0,z=0', front='-Y', flange_seat_y_mm=0.0, sensor_y_mm=28.0,
                       rear_protrusion_max_y_mm=8.0, rear_protrusion_max_radius_mm=19.5,
                       scale_index_direction='+Z (top)', mount_index_bead_angle_deg_from_plusX_toward_plusZ=IDX_A),
        bbox_mm=(stats or {}).get('bbox_mm'),
        optics=dict(
            convention='Light travels +Y. Radius > 0: centre of curvature toward +Y (image side). '
                       'Cemented pairs are modelled with a 0.05 mm air gap.',
            layout='9 elements in 6 groups, double-Gauss derived: 1 | 2+3 | stop | 4+5 | 6 | 7+8 | 9',
            paraxial_efl_mm=round(EFL, 3), paraxial_bfl_mm=round(BFL, 3),
            rear_vertex_y_mm=round(-(U0 - ELS[-1]['s'] - ELS[-1]['t']), 3),
            paraxial_focus_y_mm=round(-(U0 - ELS[-1]['s'] - ELS[-1]['t']) + BFL, 3),
            stop_y_mm=round(-STOP_U, 3), pupil_magnification=round(abs(PUPIL_MAG), 4),
            stop_diameter_wide_open_mm=round(STOP_DIA_OPEN, 3),
            iris=dict(blades=NB, set_to_f_number=FNUM_SET, required_stop_diameter_mm=round(STOP_DIA_SET, 3),
                      modelled_opening_equivalent_diameter_mm=round(IRIS_EQ_DIA, 3),
                      decagon_across_flats_mm=round(2 * IRIS_INRADIUS, 3), blade_rotation_deg=round(math.degrees(PHI), 2),
                      blade_thickness_mm=BT, blade_axial_pitch_mm=BSTEP, pivot_circle_radius_mm=RP),
            elements=els),
        parts=[dict(node=p['name'], group=p['name'].split('_')[0], material=p['mat'], glb=p['glb'], note=p['note'])
               for p in PARTS],
        explode_hints=dict(
            axis=[0, 1, 0],
            note='Offsets are translations along Y in mm (negative = toward the front, -Y). The bayonet mount stays at y=0; '
                 'parts are listed front to rear. Paint fills, screws, tab and arm travel with their host part.',
            order_front_to_rear=order,
            offset_y_mm={k: round(-v, 2) for k, v in off.items()},
            hosts={p['name']: p['host'] for p in PARTS if p['host']}),
        notes=[
            'State: focused at infinity, aperture ring and iris at f/4. Scales read from behind the camera: index at +Z (top).',
            'f/4 stop: paraxial pupil magnification 1.40 gives a required physical opening of 6.24 mm (not 9-10 mm); '
            'the blades are rotated 31.5 deg about their pivots to give a regular decagon of that area (9-10 mm would be about f/2.8).',
            'hood_* nodes are a removable screw-in vented hood; hide them for a bare lens. cap_front (second GLB) fits the bare '
            'front barrel and collides with the hood: show one or the other. cap_rear occupies the camera side of the flange (y>0).',
            'Glass materials share two names (crown/flint); per-element IOR is in optics.elements. Cemented doublets have a 0.07 mm axial gap.',
            'Non-glass parts overlap slightly where threads engage (retaining rings, name ring, actuator arm in the barrel).',
            'Rebuild: ./build.sh glb previews section ; python3 finalize.py',
        ],
        stats=stats or {},
    )
    return man


if __name__ == '__main__':
    print(f"EFL {EFL:.3f}  BFL {BFL:.3f}  pupil mag {PUPIL_MAG:.3f}  stop f/1.4 {STOP_DIA_OPEN:.2f}  f/4 {STOP_DIA_SET:.2f}")
    print(f"iris: phi {math.degrees(PHI):.2f} deg, eq dia {IRIS_EQ_DIA:.2f}, across flats {2 * IRIS_INRADIUS:.2f}, "
          f"rmax open {IRIS_RMAX_OPEN:.2f}, blade rmax {IRIS_RMAX_BLADE:.2f}")
    for e in ELS:
        print(f"  E{e['n']} edge {e['edge_t']:.2f}  u_edge {e['u_edge'][0]:.2f}..{e['u_edge'][1]:.2f}")
    if SECTION:
        open(os.path.join(HERE, 'camera_lens_section.sculta'), 'w').write(emit('main', True))
    elif PREVIEW:
        open(os.path.join(HERE, '_preview_nohood.sculta' if NOHOOD else '_preview.sculta'), 'w').write(emit('main'))
        open(os.path.join(HERE, '_preview_caps.sculta'), 'w').write(emit('caps'))
    else:
        open(os.path.join(HERE, 'camera_lens.sculta'), 'w').write(emit('main'))
        open(os.path.join(HERE, 'camera_lens_caps.sculta'), 'w').write(emit('caps'))
        if not os.path.exists(os.path.join(HERE, 'manifest.json')):      # finalize.py writes the full manifest (with GLB stats)
            json.dump(manifest(), open(os.path.join(HERE, 'manifest.json'), 'w'), indent=1)
    print(len([p for p in PARTS if p['glb'] == 'main']), 'main parts,', len([p for p in PARTS if p['glb'] == 'caps']), 'cap parts')
