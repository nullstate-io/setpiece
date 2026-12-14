#!/usr/bin/env python3
"""M16A1 display model generator (Sculta DSL). mm, X forward (muzzle +X), Z up, +Y = shooter's left.
Bore axis: y=0, z=0. Buttplate rear face at x=0. Visual display asset only (no fire-control internals)."""
import math, json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m16font

HERE = os.path.dirname(os.path.abspath(__file__))
S = ["node", os.environ.get("SCULTA", "node_modules/sculta-3d/bin/sculta.mjs")]   # npm install sculta-3d, or set $SCULTA

MATS = {
    "anodized_grey_black": 'color=(0.25,0.255,0.265), metallic=0.55, roughness=0.55',
    "parkerized_steel": 'color=(0.23,0.235,0.235), metallic=0.7, roughness=0.62',
    "polymer_black": 'color=(0.075,0.075,0.08), metallic=0.0, roughness=0.48',
    "rubber_black": 'color=(0.05,0.05,0.05), metallic=0.0, roughness=0.85',
    "steel_phosphate_dark": 'color=(0.15,0.15,0.16), metallic=0.7, roughness=0.5',
    "aluminum_mag_grey": 'color=(0.40,0.405,0.41), metallic=0.65, roughness=0.5',
    "chrome_bolt": 'color=(0.78,0.78,0.80), metallic=1.0, roughness=0.22',
    "paint_white_fill": 'color=(0.92,0.92,0.9), metallic=0.0, roughness=0.6',
    "stainless_steel": 'color=(0.62,0.62,0.63), metallic=1.0, roughness=0.35',
    "spring_steel": 'color=(0.55,0.56,0.58), metallic=1.0, roughness=0.3',
    "nylon_webbing_black": 'color=(0.07,0.075,0.07), metallic=0.0, roughness=0.9',
    "aluminum_heat_shield": 'color=(0.62,0.63,0.64), metallic=0.9, roughness=0.4',
    "paint_red_fill": 'color=(0.75,0.08,0.06), metallic=0.0, roughness=0.6',
}
PREVIEW_COL = {
    "anodized_grey_black": "(0.50,0.52,0.56)", "parkerized_steel": "(0.42,0.44,0.44)", "polymer_black": "(0.30,0.30,0.33)",
    "rubber_black": "(0.22,0.22,0.22)", "steel_phosphate_dark": "(0.62,0.55,0.42)", "aluminum_mag_grey": "(0.66,0.68,0.70)",
    "chrome_bolt": "(0.9,0.9,0.92)", "stainless_steel": "(0.8,0.8,0.8)", "spring_steel": "(0.75,0.8,0.9)", "nylon_webbing_black": "(0.35,0.4,0.3)", "aluminum_heat_shield": "(0.8,0.82,0.85)", "paint_white_fill": "(1,1,1)", "paint_red_fill": "(0.9,0.1,0.1)"}
PREVIEW = False
EXPLODED = False
PARTS = []          # manifest entries
GROUPS = {}         # group -> list of DSL lines


def P(pts):
    return "[" + ",".join(f"({a:.3f},{b:.3f})" for a, b in pts) + "]"


def P3(pts):
    return "[" + ",".join(f"({a:.3f},{b:.3f},{c:.3f})" for a, b, c in pts) + "]"


def arc(cx, cz, r, a0, a1, n=8):
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cz + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


def round_poly(pts, radii, n=5):
    """Round the corners of a convex-ish polygon (list of (x,y)); radii: single value or list per corner."""
    if not isinstance(radii, (list, tuple)):
        radii = [radii] * len(pts)
    out = []
    m = len(pts)
    for i in range(m):
        p0, p1, p2 = pts[i - 1], pts[i], pts[(i + 1) % m]
        r = radii[i]
        if r <= 0:
            out.append(p1); continue
        v1 = (p0[0] - p1[0], p0[1] - p1[1]); v2 = (p2[0] - p1[0], p2[1] - p1[1])
        l1 = math.hypot(*v1); l2 = math.hypot(*v2)
        v1 = (v1[0] / l1, v1[1] / l1); v2 = (v2[0] / l2, v2[1] / l2)
        cosang = max(-1, min(1, v1[0] * v2[0] + v1[1] * v2[1]))
        ang = math.acos(cosang)
        d = min(r / math.tan(ang / 2), 0.49 * l1, 0.49 * l2)
        rr = d * math.tan(ang / 2)
        a = (p1[0] + v1[0] * d, p1[1] + v1[1] * d); b = (p1[0] + v2[0] * d, p1[1] + v2[1] * d)
        bis = (v1[0] + v2[0], v1[1] + v2[1]); bl = math.hypot(*bis)
        c = (p1[0] + bis[0] / bl * rr / math.sin(ang / 2), p1[1] + bis[1] / bl * rr / math.sin(ang / 2))
        a0 = math.atan2(a[1] - c[1], a[0] - c[0]); a1 = math.atan2(b[1] - c[1], b[0] - c[0])
        da = a1 - a0
        while da > math.pi: da -= 2 * math.pi
        while da < -math.pi: da += 2 * math.pi
        for k in range(n + 1):
            t = a0 + da * k / n
            out.append((c[0] + rr * math.cos(t), c[1] + rr * math.sin(t)))
    return out


def circ(cx, cy, r, n=20):
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def emit(group, line):
    GROUPS.setdefault(group, []).append(line)


def part(name, expr, mat, note=""):
    group = name.split("_")[0]
    m = MATS[mat]
    if PREVIEW:
        m = f'color={PREVIEW_COL[mat]}, metallic=0.0, roughness=0.7'
    mv = ""
    if EXPLODED:
        h = EXPLODE[group]
        h = h.get("per_part", {}).get(name, h)
        d = h["dir"]; n = math.sqrt(sum(c * c for c in d)); k = h["dist_mm"] / n
        mv = f' | move({d[0] * k:.2f},{d[1] * k:.2f},{d[2] * k:.2f})'
    emit(group, f'{name} = {expr}{mv}\n  | mat("{mat}", {m})')
    PARTS.append({"node": name, "group": group, "material": mat, "note": note})


def helper(group, name, expr):
    emit(group, f'{name} = {expr}')


def side(p, y0, y1, holes=None):
    """(x,z) profile extruded across y in [y0,y1]."""
    h = "" if not holes else ", holes=[" + ",".join(P(x) for x in holes) + "]"
    return f'(extrude2d({P(p)}, {-y1:.3f}, {-y0:.3f}{h}) | rot(90,0,0))'


def alongx(p, x0, x1, holes=None):
    """(y,z) profile extruded along x in [x0,x1]."""
    h = "" if not holes else ", holes=[" + ",".join(P(x) for x in holes) + "]"
    return f'(extrude2d({P(p)}, {x0:.3f}, {x1:.3f}{h}) | rot(90,0,0) | rot(0,0,90))'


def lathe_x(prof, segs=48):
    """prof: [(x, r)] -> solid of revolution about the X axis."""
    return f'(revolve({P([(r, x) for x, r in prof])}, segs={segs}) | rot(0,90,0))'


def loft_x(sections, segs=64):
    """sections: [(x, [(y,z),...])] -> loft along X."""
    s = ",".join(f"({x:.3f}, {P([(-z, y) for y, z in pts])})" for x, pts in sections)
    return f'(loft([{s}], segs={segs}) | rot(0,90,0))'


def cylx(r, x0, x1, y=0.0, z=0.0, segs=32):
    return f'cyl({r:.3f}, {x1 - x0:.3f}, axis=x, segs={segs}, at=({(x0 + x1) / 2:.3f},{y:.3f},{z:.3f}))'


def cyly(r, y0, y1, x=0.0, z=0.0, segs=32):
    return f'cyl({r:.3f}, {y1 - y0:.3f}, axis=y, segs={segs}, at=({x:.3f},{(y0 + y1) / 2:.3f},{z:.3f}))'


def cylz(r, z0, z1, x=0.0, y=0.0, segs=32):
    return f'cyl({r:.3f}, {z1 - z0:.3f}, axis=z, segs={segs}, at=({x:.3f},{y:.3f},{(z0 + z1) / 2:.3f}))'


def bx(x0, x1, y0, y1, z0, z1):
    return f'box({x1 - x0:.3f}, {y1 - y0:.3f}, {z1 - z0:.3f}, at=({(x0 + x1) / 2:.3f},{(y0 + y1) / 2:.3f},{(z0 + z1) / 2:.3f}))'


def side_r(p, y0, y1, r, holes=None, segs=1):
    """like side(), with the outline edges of both side faces broken by an r mm chamfer (forging-like edge break)."""
    h = "" if not holes else ", holes=[" + ",".join(P(x) for x in holes) + "]"
    sg = f", segs={segs}" if segs > 1 and not holes else ""
    return f'(extrude2d({P(p)}, {-y1:.3f}, {-y0:.3f}{h}) | bevel(top_rim, {r}{sg}) | bevel(bottom_rim, {r}{sg}) | rot(90,0,0))'


def P4(pts):
    return "[" + ",".join(f"({a:.4f},{b:.4f})" for a, b in pts) + "]"


def vtext(txt, h, d, track=0.07):
    """outline-font text (cap height h mm) as a union of extruded glyph polygons, z in [0,d], reading +X."""
    ps = m16font.text_polys(txt, h, track)
    es = [f"extrude2d({P4(o)}, 0, {d:.3f}" + (f", holes=[{','.join(P4(q) for q in hs)}]" if hs else "") + ")" for o, hs in ps]
    return es[0] + "".join(f" | add({e})" for e in es[1:])


def vtext_left(txt, h, xc, ysurf, zc, depth=0.3, proud=0.5):
    """outline-font text readable from the left (+Y) side; volume spans y in [ysurf-depth, ysurf+proud]."""
    return f'({vtext(txt, h, depth + proud)} | rot(90,0,0) | rot(0,0,180) | move({xc:.3f},{ysurf - depth:.3f},{zc:.3f}))'


def text_left(txt, h, xc, ysurf, zc, depth=0.35, proud=0.6):
    """Text readable from the left (+Y) side; volume spans y in [ysurf-depth, ysurf+proud]."""
    return (f'(text3d("{txt}", height={h}, depth={depth + proud:.3f}) | rot(90,0,0) | rot(0,0,180)'
            f' | move({xc:.3f},{ysurf - depth:.3f},{zc:.3f}))')


def text_right(txt, h, xc, ysurf, zc, depth=0.35, proud=0.6):
    return (f'(text3d("{txt}", height={h}, depth={depth + proud:.3f}) | rot(90,0,0)'
            f' | move({xc:.3f},{ysurf + depth:.3f},{zc:.3f}))')


def wire_loop(pts, r, segs=12):
    return f'tube({P3(pts + [pts[0]])}, r={r})'


def round_loop(w, h, rc, r, n=4):
    """closed round-wire loop in the YZ plane: y in [-w,w], z in [-h,0], corner radius rc."""
    pts = []
    for cy, cz, a0 in ((w - rc, -rc, 0), (-(w - rc), -rc, 90), (-(w - rc), -(h - rc), 180), (w - rc, -(h - rc), 270)):
        for k in range(n + 1):
            a = math.radians(a0 + 90 * k / n)
            pts.append((0.0, cy + rc * math.cos(a), cz + rc * math.sin(a)))
    return f'tube({P3(pts + [pts[0]])}, r={r})'


def helix_x(x0, x1, R, r, turns, y=0.0, z=0.0, n=10):
    m = int(turns * n)
    pts = [(x0 + (x1 - x0) * i / m, y + R * math.cos(2 * math.pi * i / n), z + R * math.sin(2 * math.pi * i / n)) for i in range(m + 1)]
    return f'tube({P3(pts)}, r={r})'


# =====================================================================================
# Key stations (mm)
# =====================================================================================
XR0 = 268.0      # rear face of lower receiver (stock front)
XU0 = 284.0      # rear face of upper receiver (front of extension ring)
XU1 = 465.0      # front face of upper receiver
JZ = -19.0       # upper/lower joint line
PIV = (459.5, -26.0)   # pivot pin
MX = -5.0               # shift of the magazine / well relative to first layout
TKD = (307.0, -26.0)   # takedown pin
XHG0, XHG1 = 483.0, 786.0   # handguard span
XFS0, XFS1 = 790.0, 840.0   # front sight base
XMUZ = 957.5     # barrel muzzle
XEND = 986.0     # flash hider tip
WU = 13.0        # upper half width (flat sides)
WL = 11.3        # lower half width (rear)
WM = 13.5        # magazine well half width


# =====================================================================================
# UPPER RECEIVER
# =====================================================================================
def build_upper():
    g = "upper"
    a_lo = -math.degrees(math.asin(9.33 / 16.0)); a_hi = math.degrees(math.acos(9.0 / 16.0))
    right = [(WU, JZ)] + arc(0, 0, 16.0, a_lo, a_hi, 10) + [(9.0, 19.2), (7.2, 21.0)]
    sec = right + [(-y, z) for y, z in reversed(right)]
    helper(g, "_up_body", f'(extrude2d({P(sec)}, {XU0:.3f}, {XU1:.3f}) | bevel(top_rim, 1.0, segs=2) | bevel(bottom_rim, 1.0, segs=2) | rot(90,0,0) | rot(0,0,90))')
    # carry handle side profile
    outer = ([(XU0, 14.0), (XU0, 58.0), (285.2, 65.5), (286.6, 70.0), (289.0, 72.6), (292.5, 73.6), (306.5, 73.6), (310.5, 72.8), (313.8, 71.2)]
             + arc(331.0, 77.5, 14.5, 208, 268, 6)           # scallop in front of the sight ears
             + [(360.0, 62.6), (399.0, 61.2)] + arc(399.0, 49.2, 12.0, 90, 38, 6)
             + [(431.0, 33.0), (441.5, 21.5), (446.5, 19.0), (446.5, 14.0)])
    hole = ([(326.0, 24.0)] + arc(331.0, 29.0, 5.0, 270, 180, 4)[1:] + arc(331.0, 50.2, 5.0, 180, 90, 4)
            + [(398.0, 54.2)] + arc(398.0, 48.2, 6.0, 90, 40, 4)[1:] + [(421.5, 27.5)] + arc(417.0, 27.5, 3.5, 10, -90, 4)[1:]
            )
    hole[0] = (331.0, 24.0)
    helper(g, "_up_handle_slab", side_r(outer, -9.6, 9.6, 1.4, holes=[hole]))
    hbase = [(-11.8, 12.0), (11.8, 12.0), (11.8, 17.0), (9.3, 25.0), (-9.3, 25.0), (-11.8, 17.0)]
    helper(g, "_up_handle", f"_up_handle_slab | add({alongx(hbase, XU0, 449.0)} | intersect({side(outer, -13.0, 13.0)}))")
    # forward assist housing (right side, angled out to the rear)
    ang = 22.0; ca, sa = math.cos(math.radians(ang)), math.sin(math.radians(ang))
    fx, fy, fz, fl = 332.0, -9.5, 2.5, 38.0
    rx, ry = fx - fl * ca, fy - fl * sa
    helper(g, "_up_fa", f'cyl(7.6, {fl}, axis=x, segs=32) | rot(0,0,{ang}) | move({(fx + rx) / 2:.3f},{(fy + ry) / 2:.3f},{fz})')
    helper(g, "_up_fa2", f'cone(7.6, 3.0, 22, segs=32) | rot(0,90,0) | rot(0,0,{ang}) | move({fx + 9 * ca:.3f},{fy + 9 * sa:.3f},{fz})')
    # web between the angled housing and the receiver wall (teardrop fairing)
    helper(g, "_up_fa3", f'sphere(1, segs=32) | scale(27.0, 7.2, 8.6) | rot(0,0,12.5) | move({fx - 9.5:.2f},{fy - 3.6:.2f},{fz})')
    # lugs
    helper(g, "_up_lugf", f'{bx(PIV[0] - 4.1, PIV[0] + 4.1, -5.4, 5.4, PIV[1], JZ + 1)} | add({cyly(4.1, -5.4, 5.4, PIV[0], PIV[1])})')
    helper(g, "_up_lugr", f'{bx(TKD[0] - 6, TKD[0] + 6, -5.4, 5.4, TKD[1], JZ + 1)} | add({cyly(6.0, -5.4, 5.4, TKD[0], TKD[1])})')
    # port door hinge bosses + thread boss + cam-pin bump on the left
    body = ('_up_body | add(_up_handle) | add(_up_fa) | add(_up_fa2) | add(_up_fa3) | add(_up_lugf) | add(_up_lugr)'
            f'\n  | add({cylx(15.6, XU1 - 1, XU1 + 7, segs=48)})'
            f'\n  | add({bx(358, 364, -16.2, -12, -15.5, -10.5)}) | add({bx(422, 428, -16.2, -12, -15.5, -10.5)})'
            f'\n  | add({bx(404, 432, 12.0, 15.2, 3.0, 13.0)})'
            f'\n  | add({cyly(9.4, -10.4, -8.0, 300.5, 64.0, 32)}) | add({cyly(6.4, 8.0, 10.2, 300.5, 64.0, 28)})')
    # cuts
    wedge = [(XU0 - 2, JZ - 1), (300.3, JZ - 1), (300.3, JZ), (XU0 + 0.3, -6.0), (XU0 - 2, -6.0)]
    body += (f'\n  | cut({cylx(13.0, XU0 - 5, XU1 + 10, segs=48)})'                       # carrier bore
             f'\n  | cut({bx(XU0 - 5, 446, -6.3, 6.3, 10.5, 19.6)})'                        # charging handle channel
             f'\n  | cut({side(wedge, -20, 20)})'
             f'\n  | cut({bx(360.5, 425.5, -30, -15.0, -12, 7.2)})'                            # milled flat around the port
             f'\n  | cut({bx(365, 421, -19, -9, -9.8, 4.8)})'                               # ejection port
             f'\n  | cut({bx(394.0, 455.2, -11.6, 11.6, JZ - 2, -11.0)})'                   # magazine way
             f'\n  | cut({bx(XU0 - 1, 322.0, -5.2, 5.2, 60.5, 80)})'                        # rear sight channel between ears
             f'\n  | cut({bx(318.0, 412.0, -4.6, 4.6, 60.2, 70)})'                          # handle top groove
             f'\n  | cut({cyly(2.1, -12, 12, PIV[0], PIV[1], 20)}) | cut({cyly(2.1, -12, 12, TKD[0], TKD[1], 20)})'
             f'\n  | cut({cyly(3.3, -30, 30, 300.5, 64.0, 24)})')                           # windage screw bore
    part("upper_receiver", body, "anodized_grey_black", "upper receiver with integral carry handle, forward-assist housing, lugs")
    # forward assist plunger
    px, py = rx - 3.0 * ca, ry - 3.0 * sa
    bxp, byp = rx - 8.0 * ca, ry - 8.0 * sa
    part("upper_forward_assist_plunger",
         f'(cyl(4.6, 12, axis=x, segs=24) | add(cyl(7.2, 3.6, axis=x, segs=32, at=(-6.2,0,0)))'
         f' | cut(pipe(5.2, 4.0, 1.2) | rot(0,90,0) | move(-8.2,0,0)) | cut(cyl(1.6, 1.2, axis=x, segs=16, at=(-8.2,0,0))))'
         f' | rot(0,0,{ang}) | move({rx:.3f},{ry:.3f},{fz})',
         "steel_phosphate_dark", "forward assist plunger and button")
    # rear sight: flip aperture (L shaped), windage drum on the right, screw head on the left
    part("upper_rear_sight_aperture",
         f'{bx(299.4, 301.8, -4.0, 4.0, 60.6, 71.6)} | add({bx(301.0, 311.0, -4.0, 4.0, 60.6, 63.0)})'
         f' | cut({cylx(1.15, 295, 305, 0, 67.2, 20)}) | cut({cylz(2.4, 55, 70, 306.5, 0, 20)})',
         "steel_phosphate_dark", "L-type flip rear sight aperture")
    holes = [(300.5 + 5.6 * math.cos(math.radians(72 * i)), -14.2, 64.0 + 5.6 * math.sin(math.radians(72 * i))) for i in range(5)]
    part("upper_windage_drum",
         f'{cyly(7.6, -13.4, -10.2, 300.5, 64.0, 40)} | add({cyly(3.2, -11.0, 9.7, 300.5, 64.0, 20)})'
         f' | cut(cyl(1.15, 3, axis=y, segs=12), at={P3(holes)})',
         "steel_phosphate_dark", "windage drum with detent holes and its screw shaft")
    part("upper_windage_screw_head",
         f'{cyly(4.0, 9.6, 11.9, 300.5, 64.0, 24)} | cut({bx(296, 305, 11.3, 12.5, 63.5, 64.5)})',
         "steel_phosphate_dark", "windage screw head, left side")
    # dust cover (open, hanging down) + hinge pin
    hz, hy = -13.0, -15.4
    part("upper_dust_cover_pin", cylx(1.3, 357.0, 429.0, hy, hz, 16), "steel_phosphate_dark", "ejection port cover hinge pin")
    dc = (f'({bx(-29, 29, -0.9, 0.9, -19.0, -1.0)}'
          f' | add({bx(-25, 25, -2.0, 0, -16.5, -5.0)}) | cut({bx(-22.5, 22.5, -3.0, -1.0, -14.5, -7.0)})'
          f' | add(cyl(3.0, 2.2, axis=y, segs=20, at=(0,-1.6,-11)))'
          f' | add(cyl(2.4, 12, axis=x, segs=16, at=(-22.5,0,0))) | add(cyl(2.4, 12, axis=x, segs=16, at=(22.5,0,0)))'
          f' | add(cyl(2.4, 14, axis=x, segs=16, at=(0,0,0))))'
          f' | rot(-9,0,0) | move(393.0,{hy},{hz})')
    part("upper_dust_cover", dc, "steel_phosphate_dark", "ejection port cover, shown open")
    part("upper_forward_assist_pin", cylz(1.1, fz - 5.35, fz + 5.35, (fx + rx) / 2 - 6.0 * ca + 5.6 * sa, (fy + ry) / 2 - 6.0 * sa - 5.6 * ca, 10),
         "steel_phosphate_dark", "forward assist retaining roll pin")
    part("upper_forward_assist_spring", f'({helix_x(1.0, 21.0, 5.9, 0.55, 7)}) | rot(0,0,{ang}) | move({rx:.3f},{ry:.3f},{fz})',
         "spring_steel", "forward assist return spring (inside the housing)")
    part("upper_dust_cover_spring", helix_x(400.6, 409.0, 2.1, 0.42, 7, hy, hz, 8), "spring_steel", "ejection port cover torsion spring on the hinge rod")
    part("upper_dust_cover_clip", f'pipe(2.5, 1.25, 0.8) | rot(0,90,0) | move(428.6,{hy},{hz})', "spring_steel", "hinge rod retaining clip")
    part("upper_dust_cover_latch", f'(cyl(1.7, 2.6, axis=y, segs=14, at=(0,-3.1,-11)) | add(sphere(1.7, segs=12) | move(0,-4.3,-11))) | rot(-9,0,0) | move(393.0,{hy},{hz})',
         "steel_phosphate_dark", "port cover latch plunger")
    part("upper_rear_sight_spring", bx(296.5, 309.5, -3.4, 3.4, 60.2, 60.9), "spring_steel", "rear sight flat spring under the aperture")
    part("upper_windage_detent", cyly(0.95, -11.8, -9.0, 300.5 + 5.6, 64.0, 10), "steel_phosphate_dark", "windage drum detent plunger")


# =====================================================================================
# BOLT CARRIER GROUP + CHARGING HANDLE
# =====================================================================================
def build_bcg():
    g = "bcg"
    fa = [(314 + 3.3 * i, -12.4, 2.5) for i in range(13)]
    car = (f'{cylx(12.6, 285.0, 438.0, segs=48)}'
           f' | cut(pipe(14, 11.9, 34) | rot(0,90,0) | move(302.0,0,0))'                    # reduced rear section
           f' | cut({cylx(4.2, 280.0, 300.0, segs=24)})'
           f' | cut(sphere(1, segs=24) | scale(21, 3.6, 5.6), at=(396.0,-13.9,-2.5))'       # port-side scallop
           f' | cut({bx(370, 440, -4.6, 4.6, -14, -8.0)})'                                  # bottom slot
           f' | cut({bx(408, 440, -14, 14, -14, -9.0)})'
           f' | cut(box(1.7, 3.2, 7.5), at={P3(fa)})'                                        # forward assist serrations
           f' | cut({cyly(2.6, -14, -10.5, 367.0, -1.0, 16)})'                               # cover detent notch
           f' | cut({cylx(9.2, 428.0, 440.0, segs=32)})')
    part("bcg_carrier", car, "chrome_bolt", "bolt carrier (visual), with port-side scallop and forward assist notches")
    lugs = " ".join(f'| add(box(5.5, 4.2, 4.0, at=(446.2, 0, 8.6)) | rot({i * 360 / 8:.1f},0,0))' for i in range(1, 8))
    part("bcg_bolt",
         f'{cylx(8.9, 424.0, 444.0, segs=32)} | add({cylx(7.2, 443.0, 449.0, segs=32)}) {lugs}'
         f' | cut({cylx(4.9, 447.4, 450.0, segs=24)}) | cut({cylx(0.9, 440.0, 450.0, segs=12)})'
         f' | cut({bx(436.0, 449.5, -9.5, -7.0, -1.8, 1.8)})',
         "chrome_bolt", "bolt with locking lugs and recessed bolt face")
    part("bcg_extractor", f'{bx(436.5, 449.2, -9.1, -7.2, -1.6, 1.6)}', "steel_phosphate_dark", "extractor claw on the bolt")
    part("bcg_gas_key",
         f'{bx(366.0, 402.0, -4.0, 4.0, 10.0, 15.6)} | add({cylx(3.1, 400.0, 419.0, 0, 13.0, 20)})'
         f' | cut({cylx(1.9, 410.0, 420.0, 0, 13.0, 16)})'
         f' | cut(cyl(2.3, 2, axis=z, segs=6), at=[(374,0,15.6),(392,0,15.6)])',
         "steel_phosphate_dark", "carrier key on top of the carrier")
    part("bcg_cam_pin", f'{cylz(3.9, 8.0, 15.2, 428.5, 0, 20)} | add({bx(425.5, 431.5, -3.0, 3.0, 13.2, 15.4)})',
         "steel_phosphate_dark", "cam pin")
    part("bcg_firing_pin_retainer", f'{cyly(1.2, 8.0, 12.9, 322.0, -4.0, 12)} | add({cyly(2.0, 12.0, 12.8, 322.0, -4.0, 12)})',
         "steel_phosphate_dark", "firing pin retaining pin head, left side of carrier")

    part("bcg_firing_pin", f'{cylx(1.7, 286.0, 441.0, segs=16)} | add({cylx(0.85, 440.0, 448.6, segs=10)}) | add({cylx(3.7, 287.0, 290.0, segs=20)})',
         "chrome_bolt", "firing pin (visual, inside the carrier)")
    part("bcg_gas_key_screw_front", cylz(2.0, 13.4, 15.1, 392.0, 0, 6), "steel_phosphate_dark", "carrier key screw")
    part("bcg_gas_key_screw_rear", cylz(2.0, 13.4, 15.1, 374.0, 0, 6), "steel_phosphate_dark", "carrier key screw")
    part("bcg_ejector", cylx(1.05, 444.0, 448.3, 2.6, -2.6, 10), "steel_phosphate_dark", "ejector plunger in the bolt face")
    part("bcg_extractor_pin", cylz(0.8, -3.6, 3.6, 440.5, -8.1, 8), "steel_phosphate_dark", "extractor pivot pin")
    for i in range(3):
        part(f"bcg_gas_ring_{i + 1}", f'pipe(6.6, 5.4, 0.8) | rot(0,90,0) | move({418.0 - 1.6 * i},0,0)', "spring_steel", "bolt gas ring")
    g = "ch"
    tee = [(-23, 275.6), (-23, 281.5), (-20.5, 284.0), (-7.5, 284.0), (-6.0, 285.5), (6.0, 285.5), (7.5, 284.0), (20.5, 284.0),
           (23, 281.5), (23, 275.6), (20, 274.2), (-20, 274.2)]
    # (y,x) outline extruded in z
    part("ch_charging_handle",
         f'(extrude2d({P([(x, y) for y, x in tee])}, 16.0, 24.6) | bevel(sharp, 0.7))'
         f' | add({alongx([(-6.0, 11.0), (-4.3, 11.0), (-4.3, 16.6), (4.3, 16.6), (4.3, 11.0), (6.0, 11.0), (6.0, 19.3), (-6.0, 19.3)], 280.0, 444.0)})'
         f' | add({bx(437.0, 443.6, -5.2, 5.2, 11.3, 17.6)})'
         f' | cut({bx(276.5, 282.7, 9.5, 20.2, 19.0, 26)})'                                  # latch seat (left wing)
         f' | cut(cyl(5.5, 12, axis=z, segs=24), at=[(287.6,-15.0,20.0),(287.6,15.0,20.0)])',
         "anodized_grey_black", "charging handle, full length")
    latch = [(277.2, 10.2), (282.4, 10.2), (286.6, 13.0), (286.6, 16.0), (283.6, 16.0), (282.4, 19.8), (277.2, 19.8)]
    part("ch_latch", f'extrude2d({P(latch)}, 19.2, 24.6) | cut(box(0.8, 0.8, 8) | rot(0,0,45), at=[(277.2,12.5,22),(277.2,14.5,22),(277.2,16.5,22),(277.2,18.5,22)])',
         "steel_phosphate_dark", "charging handle latch")
    part("ch_latch_pin", cylz(1.0, 18.8, 24.9, 280.2, 17.6, 12), "steel_phosphate_dark", "latch roll pin")
    part("ch_latch_spring", helix_x(278.0, 282.2, 1.1, 0.3, 4, 12.6, 21.9, 8), "spring_steel", "charging handle latch spring")


# =====================================================================================
# LOWER RECEIVER
# =====================================================================================
GRIP_ANG = 24.0
HANDLE_BEVEL = ' | bevel(sharp, 0.8)'
MAG_BEVEL = ' | bevel(sharp, 1.0)'


def build_lower():
    g = "lower"
    prof = ([(300.0, JZ), (PIV[0] - 6.0, JZ)] + arc(PIV[0], PIV[1], 6.0, 90, 0, 6)[1:]
            + [(PIV[0] + 6.0, -40.0), (PIV[0] + 6.0, -74.5), (PIV[0] + 3.0, -79.5),            # magwell front, chin
               (399.0 + MX, -74.0), (396.5 + MX, -76.5), (392.5 + MX, -76.5), (392.5 + MX, -52.0)]
            + arc(387.5 + MX, -51.0, 5.0, 0, 90, 4)[1:]
            + [(352.0, -46.0), (350.5, -66.0), (347.0, -71.5), (341.0, -71.5), (340.0, -56.0),
               (322.0, -62.0), (305.0, -47.0), (292.0, -37.5), (XR0, -34.0), (XR0, -8.0), (XU0, -8.0), (XU0, -6.0)])
    helper(g, "_lo_body", side_r(prof, -WL, WL, 1.5, segs=3))
    mw = ([(393.5 + MX, JZ), (PIV[0] - 6.0, JZ)] + arc(PIV[0], PIV[1], 6.0, 90, 0, 6)[1:]
          + [(PIV[0] + 6.0, -40.0), (PIV[0] + 6.0, -74.5), (PIV[0] + 3.0, -79.5), (399.0 + MX, -74.0), (393.5 + MX, -70.0)])
    helper(g, "_lo_mw", side_r(mw, -WM, WM, 1.8, segs=3))
    # magazine release fence (right side), bolt catch boss (left)
    fence = (f'{bx(392.0 + MX, 412.0 + MX, -15.8, -12.0, -47.0, -25.0)} | bevel(sharp, 1.1) | cut({bx(395.2 + MX, 408.8 + MX, -17, -14.2, -43.8, -28.2)})')
    body = ('_lo_body | add(_lo_mw)'
            f'\n  | add({fence})'
            f'\n  | add({bx(392.0 + MX, 425.0 + MX, -15.2, -13.0, -24.6, -21.0)})'                    # fence rib toward the pivot
            f'\n  | add({bx(391.5 + MX, 404.5 + MX, 13.0, 14.6, -34.0, JZ)})'                         # bolt catch boss
            f'\n  | add({bx(XR0, XU0, -WL, WL, -9.0, 4.0)})'
            f'\n  | add({cyly(5.2, -WM - 0.8, WM + 0.8, PIV[0], PIV[1], 28)})'
            f'\n  | add({cyly(6.2, -WL - 0.9, WL + 0.7, TKD[0], TKD[1], 28)})')
    mxc = 430.0 + MX + 2.0
    marks = [("PROPERTY OF", 2.1, mxc, -44.6), ("U.S. GOVT.", 2.1, mxc, -48.8), ("M16A1", 3.3, mxc, -54.8),
             ("CAL. 5.56 MM", 2.1, mxc, -60.6), ("SER. 7041933", 2.1, mxc, -65.0)]
    sel = [("SAFE", 1.9, 358.2, -29.2), ("SEMI", 1.9, 333.0, -22.6), ("AUTO", 1.9, 319.3, -27.8)]
    guard_slot = [(395.0 + MX, 0, -73.0), (345.0, 0, -68.5)]
    body += (f'\n  | cut({bx(MAG_X0 - 0.3, MAG_X0 + MAG_L + 0.3, -11.4, 11.4, -90, JZ + 2)})'             # magazine well (through)
             f'\n  | cut({bx(PIV[0] - 4.5, PIV[0] + 9, -5.7, 5.7, PIV[1] - 5.0, JZ + 2)})'             # pivot lug slot
             f'\n  | cut({bx(TKD[0] - 6.4, TKD[0] + 6.4, -5.7, 5.7, TKD[1] - 6.6, JZ + 2)})'           # takedown lug pocket
             f'\n  | cut({bx(350.0, 366.0, -2.6, 2.6, -55, -38.0)})'                                   # trigger slot
             f'\n  | cut(box(14, 9.4, 14), at={P3(guard_slot)})'                                       # trigger guard ear slots
             f'\n  | cut({cylx(15.0, XR0 - 2, XU0 + 2, segs=40)})'                                     # buffer tube thread bore
             f'\n  | cut({cylx(13.2, XU0 - 1, 301.0, segs=40)})'                                        # carrier trough in the rear shoulder
             f'\n  | cut({bx(396.0 + MX, 421.0 + MX, 12.3, 15, -39.0, -33.0)})'                        # magazine catch recess (left)
             f'\n  | cut({cyly(2.2, -20, 20, PIV[0], PIV[1], 20)}) | cut({cyly(2.2, -20, 20, TKD[0], TKD[1], 20)})'
             f'\n  | cut({cyly(4.6, -20, 20, 333.0, -31.0, 24)})')                                     # selector hole
    helper(g, "_lo_marks", " | add(".join(vtext_left(t, h, x, WM, z, depth=0.5) for t, h, x, z in marks) + ")" * (len(marks) - 1))
    helper(g, "_lo_selmarks", " | add(".join(vtext_left(t, h, x, WL, z) for t, h, x, z in sel) + ")" * (len(sel) - 1))
    body += '\n  | cut(_lo_marks) | cut(_lo_selmarks)'
    # magwell mouth flare
    xm = MAG_X0 + MAG_L / 2
    body += (f'\n  | cut(box(70, 3.2, 3.2) | rot(45,0,0) | rot(0,5.2,0), at=[({xm},11.4,-77.0),({xm},-11.4,-77.0)])'
             f'\n  | cut(box(6.6, 6.6, 44) | rot(0,0,45), at=[({PIV[0] + 6.0},{WM},-58.0),({PIV[0] + 6.0},{-WM},-58.0)])')
    part("lower_receiver", body, "anodized_grey_black", "lower receiver with magazine well, fence, engraved markings")
    for t, h, x, z in sel:
        nm = "lower_marking_fill_" + t.lower()
        part(nm, vtext_left(t, h, x, WL - 0.28, z, depth=0.0, proud=0.16), "paint_red_fill" if t == "AUTO" else "paint_white_fill",
             f"paint fill in the engraved {t} marking")
    ring = (f'{cylx(19.5, XR0, XU0, segs=56)} | cut({bx(XR0 - 1, XU0 + 1, -25, 25, 15.6, 30)})'
            f' | cut({cylx(15.0, XR0 - 2, XU0 + 2, segs=40)})'
            f' | cut(box(1.6,1.6,60) | rot(0,45,0) | rot(90,0,0), at=[({XR0},0,-19.5)])')
    part("lower_extension_ring", ring, "anodized_grey_black", "receiver extension (buffer tube) ring at the rear of the lower")
    part("lower_buffer_tube",
         f'(pipe(14.9, 12.9, 256) | rot(0,90,0) | move(156.0,0,0)) | add({cylx(14.9, 26.0, 30.0, segs=32)})'
         f' | cut({cylx(3.2, 20, 32, segs=16)})',
         "anodized_grey_black", "receiver extension / buffer tube (inside the stock)")
    part("lower_buffer", lathe_x([(202.0, 0), (202.0, 9.4), (267.0, 9.4), (269.0, 12.3), (283.3, 12.3), (284.6, 11.2), (284.6, 0)], 40),
         "anodized_grey_black", "buffer (visual) inside the receiver extension")
    part("lower_buffer_bumper", f'{cylx(8.2, 193.0, 203.0, segs=24)} | bevel(sharp, 1.0)', "polymer_black", "buffer rear bumper")
    part("lower_buffer_spring", helix_x(33.0, 267.0, 10.9, 0.85, 26, 0, 0, 9), "spring_steel", "action (recoil) spring inside the receiver extension")
    part("lower_buffer_retainer", f'{cylz(1.8, -17.5, -12.2, 288.0, 0, 14)} | add({cylz(1.0, -12.4, -10.6, 288.0, 0, 10)})', "steel_phosphate_dark", "buffer retainer plunger")
    part("lower_pivot_detent", cylx(0.9, PIV[0] - 14.0, PIV[0] - 3.4, -(WM - 2.2), PIV[1], 8), "steel_phosphate_dark", "pivot pin detent")
    part("lower_takedown_detent", cylx(0.9, XR0 + 2.0, TKD[0] - 3.4, -(WL - 2.2), TKD[1], 8), "steel_phosphate_dark", "takedown pin detent")
    part("lower_mag_catch_spring", f'({helix_x(-13.2, -6.0, 3.1, 0.4, 6, 0, 0, 8)}) | rot(0,0,90) | move({402.0 + MX},0,-36.0)', "spring_steel", "magazine catch spring")
    # pins (whole pins, heads both sides)
    part("lower_pivot_pin", f'{cyly(3.15, -WM - 1.6, WM + 1.4, PIV[0], PIV[1], 24)} | add({cyly(4.4, -WM - 2.4, -WM - 0.6, PIV[0], PIV[1], 28)})'
         f' | add({cyly(3.7, WM + 0.6, WM + 1.0, PIV[0], PIV[1], 24)}) | cut({cyly(1.5, WM + 1.0, WM + 2, PIV[0], PIV[1], 12)})',
         "steel_phosphate_dark", "pivot pin, head on the right")
    part("lower_takedown_pin", f'{cyly(3.15, -WL - 1.6, WL + 1.3, TKD[0], TKD[1], 24)} | add({cyly(4.4, -WL - 2.4, -WL - 0.7, TKD[0], TKD[1], 28)})'
         f' | add({cyly(3.7, WL + 0.5, WL + 0.9, TKD[0], TKD[1], 24)}) | cut({cyly(1.5, WL + 0.9, WL + 2, TKD[0], TKD[1], 12)})',
         "steel_phosphate_dark", "takedown pin, head on the right")
    # selector: shaft, left lever (pointing forward = SAFE), right end with index mark
    lev = [(-5.6, -2.4), (-3.0, -5.0)] + [(12.0, -2.4), (17.0, -1.6), (18.6, 0.0), (17.0, 1.6), (12.0, 2.4)] + [(-3.0, 5.0), (-5.6, 2.4)]
    part("lower_selector",
         f'{cyly(4.5, -WL - 0.8, WL + 0.5, 333.0, -31.0, 28)}'
         f' | add((extrude2d({P(lev)}, {-WL - 3.6:.2f}, {-WL - 0.3:.2f}) | bevel(sharp, 0.5) | rot(90,0,0) | move(333.0,0,-31.0)))'
         f' | add({bx(342.0, 350.0, WL + 0.3, WL + 5.0, -32.5, -29.5)})'
         f' | cut({bx(328.0, 333.0, -WL - 2, -WL - 0.3, -31.5, -30.5)})',
         "steel_phosphate_dark", "selector lever (left) with shaft and right-side index end, set to SAFE")
    # bolt catch (left)
    grooves = [(398.0 + MX, 16.9, -8.0 - 2.0 * i) for i in range(6)]
    part("lower_bolt_catch",
         f'{bx(392.5 + MX, 403.5 + MX, 13.2, 16.6, -20.0, -6.0)} | bevel(sharp, 0.6) | add({bx(394.0 + MX, 402.0 + MX, 13.6, 15.6, -33.0, -19.0)})'
         f' | add({bx(394.5 + MX, 401.5 + MX, 13.6, 17.4, -33.0, -26.0)})'
         f' | cut(box(13, 0.8, 0.8) | rot(45,0,0), at={P3(grooves)})',
         "steel_phosphate_dark", "bolt catch paddle, left side")
    part("lower_bolt_catch_pin", cylx(1.0, 390.5 + MX, 405.5 + MX, 14.4, -22.5, 12), "steel_phosphate_dark", "bolt catch roll pin")
    # magazine catch (left plate + shaft) and button (right)
    part("lower_mag_catch", f'{bx(396.4 + MX, 420.6 + MX, 12.4, 13.7, -38.6, -33.4)} | add({cyly(2.0, -15.2, 13.0, 402.0 + MX, -36.0, 16)})',
         "steel_phosphate_dark", "magazine catch bar (left) and shaft")
    bg = [(402.0 + MX, -16.4, -41.0 + 2.0 * i) for i in range(6)]
    part("lower_mag_release_button",
         f'{bx(396.0 + MX, 408.0 + MX, -16.2, -13.6, -43.0, -29.0)} | bevel(sharp, 0.6) | cut(box(14, 0.8, 0.8) | rot(45,0,0), at={P3(bg)})',
         "steel_phosphate_dark", "magazine release button, right side")
    # trigger
    trig = [(352.5, -37.0), (364.5, -37.0), (365.2, -44.0), (363.4, -49.0), (361.2, -54.0), (360.2, -59.0), (360.8, -63.0), (362.4, -66.0),
            (361.6, -67.6), (359.0, -67.0), (356.4, -63.6), (355.4, -59.0), (355.8, -54.0), (356.6, -49.0), (355.0, -44.0)]
    part("lower_trigger", side(trig, -2.2, 2.2) + " | bevel(sharp, 0.5)", "steel_phosphate_dark", "trigger blade")
    # trigger guard (hinged strip)
    tg = [(397.0 + MX, -71.6), (397.0 + MX, -74.6), (392.0 + MX, -75.2), (350.0, -71.4), (343.5, -70.8), (343.5, -67.8), (350.0, -68.4), (392.0 + MX, -72.2)]
    part("lower_trigger_guard",
         f'{side(tg, -4.4, 4.4)} | add({cyly(2.3, -4.4, 4.4, 345.2, -68.6, 16)}) | add({cyly(2.3, -4.4, 4.4, 395.0 + MX, -73.2, 16)})',
         "anodized_grey_black", "trigger guard strip")
    part("lower_trigger_guard_pin", cyly(1.1, -WL - 0.3, WL + 0.3, 345.2, -68.6, 12), "steel_phosphate_dark", "trigger guard rear roll pin")
    part("lower_trigger_guard_detent", cyly(1.3, -WM - 0.4, WM + 0.4, 395.0 + MX, -73.2, 12), "steel_phosphate_dark", "trigger guard front spring detent")
    # pistol grip (A1, smooth)
    t = math.tan(math.radians(GRIP_ANG))
    def gx(z, x_at_top):  # x along a raked line passing through (x_at_top, -46)
        return x_at_top + (z + 46.0) * t
    ZG = -131.0
    gp = ([(341.0, -47.5), (341.4, -55.5)] + [(gx(z, 341.5) + dx, z) for z, dx in ((-62, -1.3), (-80, -1.7), (-100, -1.5), (-114, -0.8))]
          + [(gx(-123.0, 341.5) + 0.6, -123.0), (gx(ZG, 341.5) + 2.4, ZG), (gx(ZG, 341.5) - 3.0, ZG - 2.8)]
          + [(gx(-119.0, 296.5) - 3.4, -119.4), (gx(-113.0, 296.5) - 4.4, -113.0), (gx(-104.0, 296.5) - 3.2, -104.0)]
          + [(gx(z, 296.5) + dx, z) for z, dx in ((-92, -2.8), (-80, -2.2), (-68, -1.0), (-58, 0.2), (-51, -0.6))]
          + [(291.6, -44.6), (292.4, -40.0), (296.0, -39.9), (305.0, -46.6), (322.0, -47.5)])
    sec = [(-1.2 + 24.2 * math.copysign(abs(math.cos(a)) ** 0.74, math.cos(a)), 13.4 * math.copysign(abs(math.sin(a)) ** 0.72, math.sin(a))) for a in [2 * math.pi * i / 40 for i in range(40)]]
    helper(g, "_grip_round", f'(extrude2d({P(sec)}, -140, 60) | rot(0,{GRIP_ANG},0) | move(318.0,0,-46.0))')
    part("lower_pistol_grip", f'{side(gp, -13.4, 13.4)} | intersect(_grip_round)', "polymer_black", "A1 pistol grip, smooth sides")
    bz = -128.6
    cap = [(gx(ZG, 341.5) - 4.0, ZG - 0.6), (gx(ZG, 341.5) - 5.4, ZG - 3.6), (gx(-119.0, 296.5) + 2.0, -122.6), (gx(-119.0, 296.5) + 3.4, -119.6)]
    part("lower_grip_cap", f'{side(cap, -9.5, 9.5)} | bevel(sharp, 0.6)', "polymer_black", "pistol grip bottom cap")
    ux, uz = math.sin(math.radians(GRIP_ANG)), math.cos(math.radians(GRIP_ANG))
    mcx = (cap[1][0] + cap[2][0]) / 2; mcz = (cap[1][1] + cap[2][1]) / 2
    part("lower_grip_screw", f'(cyl(3.4, 3.0, axis=z, segs=20) | cut(box(8,1.0,1.2, at=(0,0,-1.3))) | rot(0,{GRIP_ANG - 0.0},0)'
         f' | move({mcx + 0.4 * ux:.3f},0,{mcz + 0.4 * uz:.3f}))', "steel_phosphate_dark", "pistol grip screw head (bottom)")
    part("lower_grip_lock_washer", f'(pipe(4.6, 2.0, 0.7) | rot(0,{GRIP_ANG},0) | move({mcx + 2.2 * ux:.3f},0,{mcz + 2.2 * uz:.3f}))', "spring_steel", "grip screw lock washer")


# =====================================================================================
# MAGAZINE (30 round, curved)
# =====================================================================================
MAG_L = 60.2
MAG_X0 = 394.8          # rear face (straight part)
MAG_TOP = -13.0
S1, S2, MAG_R, MAG_LEN = 72.0, 118.0, 250.0, 163.0   # straight / curved / straight (along the front face)


def magpt(u, s):
    """u: 0 (front face) .. MAG_L (rear face); s: distance down the front face from the top."""
    xf = MAG_X0 + MAG_L
    th_max = (S2 - S1) / MAG_R
    if s <= S1:
        return (xf - u, MAG_TOP - s)
    cx, cz = xf + MAG_R, MAG_TOP - S1
    if s <= S2:
        th = (s - S1) / MAG_R
        return (cx - (MAG_R + u) * math.cos(th), cz - (MAG_R + u) * math.sin(th))
    th = th_max
    bx_, bz_ = cx - (MAG_R + u) * math.cos(th), cz - (MAG_R + u) * math.sin(th)
    d = s - S2
    return (bx_ + d * math.sin(th), bz_ - d * math.cos(th))


def mag_strip(u0, u1, s0, s1, n=14):
    a = [magpt(u0, s0 + (s1 - s0) * i / n) for i in range(n + 1)]
    b = [magpt(u1, s0 + (s1 - s0) * i / n) for i in range(n + 1)]
    return a + b[::-1]


def build_mag():
    g = "mag"
    HW = 11.1
    body_p = mag_strip(0, MAG_L, 0, MAG_LEN, 24)
    helper(g, "_mag_body", side(body_p, -HW, HW) + MAG_BEVEL)
    ribs = ""
    for u0, u1, s0, s1 in ((9.0, 12.0, 72.0, 158.0), (30.0, 33.0, 72.0, 158.0), (46.0, 50.0, 6.0, 158.0)):
        ribs += f'\n  | add({side(mag_strip(u0, u1, s0, s1), -HW - 0.7, HW + 0.7)})'
    # rear spine + front edge rolls
    ribs += f'\n  | add({side(mag_strip(MAG_L - 2.2, MAG_L + 0.5, 4.0, MAG_LEN - 1.5), -5.0, 5.0)})'
    # horizontal stop rib near the top (just under the well)
    ribs += f'\n  | add({side(mag_strip(3.0, 42.0, 64.5, 67.0, 2), -HW - 0.55, HW + 0.55)})'
    cuts = (f'\n  | cut({bx(MAG_X0 + 1.2, MAG_X0 + MAG_L - 1.2, -HW + 1.0, HW - 1.0, MAG_TOP - 26, MAG_TOP + 2)})'  # open top
            f'\n  | cut({bx(MAG_X0 + 12.0, MAG_X0 + MAG_L + 2, -3.6, 3.6, MAG_TOP - 5.0, MAG_TOP + 2)})'            # feed lip gap / bolt path
            f'\n  | cut({bx(MAG_X0 + 30.0, MAG_X0 + MAG_L + 2, -HW - 2, HW + 2, MAG_TOP - 5.5, MAG_TOP + 2)})'      # lips relieved at the front
            f'\n  | cut({bx(MAG_X0 + 39.0, MAG_X0 + 47.0, HW - 0.5, HW + 2, -39.0, -33.6)})')                        # catch notch, left
    part("mag_body", "_mag_body" + ribs + cuts, "aluminum_mag_grey", "30-round magazine body with stamped ribs and feed lips")
    fp = mag_strip(-1.6, MAG_L + 1.6, MAG_LEN - 0.6, MAG_LEN + 2.2, 2)
    fpr = mag_strip(8.0, MAG_L - 8.0, MAG_LEN + 1.8, MAG_LEN + 3.0, 2)
    part("mag_floorplate", f'{side(fp, -HW - 1.6, HW + 1.6)} | bevel(sharp, 0.6) | add({side(fpr, -4.0, 4.0)})'
         f' | add({side(mag_strip(-1.5, 0.4, MAG_LEN - 5.5, MAG_LEN + 0.2, 2), -6.0, 6.0)}) | add({side(mag_strip(MAG_L - 0.4, MAG_L + 1.5, MAG_LEN - 5.5, MAG_LEN + 0.2, 2), -6.0, 6.0)})',
         "aluminum_mag_grey", "magazine floorplate")
    sp = []
    for k in range(4 * 13 + 1):
        ss = 27.0 + k * (MAG_LEN - 4.0 - 27.0) / (4 * 13)
        u, yy = ((10.0, -5.5), (50.0, -5.5), (50.0, 5.5), (10.0, 5.5))[k % 4]
        xx, zz = magpt(u, ss)
        sp.append((xx, yy, zz))
    part("mag_spring", f'tube({P3(sp)}, r=0.65)', "spring_steel", "magazine spring (inside the body)")
    fol = [(MAG_X0 + 2.0, MAG_TOP - 24.0), (MAG_X0 + MAG_L - 2.0, MAG_TOP - 24.0), (MAG_X0 + MAG_L - 2.0, MAG_TOP - 9.0),
           (MAG_X0 + MAG_L - 9.0, MAG_TOP - 6.5), (MAG_X0 + 6.0, MAG_TOP - 6.5), (MAG_X0 + 2.0, MAG_TOP - 8.5)]
    part("mag_follower",
         f'{side(fol, -HW + 1.4, HW - 1.4)} | add({bx(MAG_X0 + 8.0, MAG_X0 + MAG_L - 10.0, 0.5, 6.5, MAG_TOP - 8.0, MAG_TOP - 3.2)} | bevel(sharp, 1.2))',
         "polymer_black", "magazine follower, visible at the top")


# =====================================================================================
# BARREL ASSEMBLY
# =====================================================================================
def build_barrel():
    g = "barrel"
    prof = [(452.0, 0), (452.0, 9.0), (465.5, 9.0), (465.5, 12.4), (519.0, 12.4), (523.0, 10.2), (598.0, 10.2), (602.0, 8.7),
            (XFS0 - 2, 8.7), (XFS0, 7.95), (XFS1 + 2, 7.95), (XFS1 + 6, 7.75), (942.0, 7.6), (942.0, 6.3), (XMUZ - 0.8, 6.3), (XMUZ, 5.5), (XMUZ, 0)]
    part("barrel_tube",
         f'{lathe_x(prof, 48)} | cut({cylx(2.8, 450, XMUZ + 2, segs=20)}) | cut(cone(4.9, 2.8, 14, segs=20) | rot(0,90,0) | move(458.0,0,0))'
         f' | cut(cone(3.6, 2.8, 1.6, segs=20) | rot(0,-90,0) | move({XMUZ - 0.75:.2f},0,0))',
         "parkerized_steel", "20 in barrel, stepped profile under the handguards, with chamber mouth, bore and crown")
    ext = [(440.0, 0), (440.0, 12.6), (464.0, 12.6), (464.0, 14.6), (467.5, 14.6), (467.5, 0)]
    slots = [(445.0, 10.4 * math.cos(2 * math.pi * (i + 0.5) / 8), 10.4 * math.sin(2 * math.pi * (i + 0.5) / 8)) for i in range(8)]
    part("barrel_extension",
         f'{lathe_x(ext, 48)} | cut({cylx(9.4, 438.0, 450.0, segs=32)}) | cut({cylx(8.9, 449.0, 470.0, segs=32)})'
         f' | cut(cyl(2.2, 12, axis=x, segs=10), at={P3(slots)})',
         "parkerized_steel", "barrel extension with locking-lug recesses")
    part("barrel_index_pin", bx(461.0, 466.6, -1.6, 1.6, 12.0, 15.4), "steel_phosphate_dark", "barrel index pin")
    # barrel nut (toothed) and A1 flat slip ring
    teeth = [(19.6 * math.cos(2 * math.pi * i / 20), 19.6 * math.sin(2 * math.pi * i / 20), 0) for i in range(20)]
    part("barrel_nut",
         f'((pipe(19.4, 12.5, 3.6) | cut(cyl(2.3, 9, segs=12), at={P3(teeth)})) | rot(0,90,0) | move(466.8,0,0))'
         f' | add(pipe(16.6, 12.5, 12.0) | rot(0,90,0) | move(477.0,0,0))',
         "parkerized_steel", "barrel nut with gas-tube notches")
    part("barrel_slip_ring",
         f'{lathe_x([(471.5, 21.0), (471.5, 26.2), (473.0, 27.2), (486.0, 27.2), (487.0, 26.4), (487.0, 24.9), (474.0, 24.9), (474.0, 21.0)], 64)}',
         "anodized_grey_black", "A1 flat handguard slip ring")
    part("barrel_slip_ring_spring", lathe_x([(468.7, 16.7), (468.7, 20.2), (469.2, 21.4), (469.7, 20.2), (470.1, 21.4), (470.6, 20.2), (471.0, 21.4), (471.4, 20.2), (471.4, 16.7)], 48),
         "spring_steel", "slip ring weld spring (ridged)")
    part("barrel_snap_ring", f'pipe(20.4, 16.7, 0.7) | rot(0,90,0) | move(472.0,0,0)', "spring_steel", "slip ring snap ring")
    part("barrel_front_sight_detent", cylz(0.9, 54.6, 57.7, 804.3 + 2.55, 0, 10), "steel_phosphate_dark", "front sight post detent plunger")
    # handguard cap (triangular)
    capsec = hg_section(XHG1, -1.2)
    cap_in = hg_section(XHG1, 2.6)
    part("barrel_handguard_cap",
         f'{alongx(capsec, XHG1 + 0.2, XHG1 + 3.4, holes=[circ(0, 0, 8.2, 24), circ(0, 15.3, 2.7, 12)])}'
         f' | add({alongx(capsec, XHG1 - 6.0, XHG1 + 0.4, holes=[cap_in])})',
         "parkerized_steel", "triangular handguard cap")
    # front sight base
    frame = [(XFS0, 7.0), (XFS0, 14.0), (794.6, 50.0), (814.0, 50.0), (XFS1, 14.0), (XFS1, 7.0)]
    win = [(796.4, 17.5), (832.0, 17.5), (811.6, 45.0), (800.0, 45.0)]
    helper(g, "_fsb_frame", side(frame, -4.4, 4.4, holes=[win]) + " | bevel(sharp, 0.7)")
    ear = [(794.2, 49.0), (794.2, 61.0), (796.2, 68.5), (805.4, 68.5), (807.4, 61.0), (807.4, 49.0)]
    earp = [(x + 3.5, z) for x, z in ear]
    fsb = (f'_fsb_frame | add({cylx(12.6, XFS0, 805.5, segs=40)}) | add({cylx(12.6, 824.5, XFS1, segs=40)})'
           f'\n  | add({bx(XFS0 + 0.5, 805.0, -3.4, 3.4, -19.5, -9.0)})'                              # sling swivel lug
           f'\n  | add({bx(826.0, XFS1, -4.2, 4.2, -20.0, -9.0)}) | add({bx(826.0, XFS1, -6.2, 6.2, -22.6, -19.6)})'   # bayonet lug
           f'\n  | add({bx(794.6, 814.0, -6.6, 6.6, 46.0, 57.0)} | bevel(sharp, 0.8))'
           f'\n  | add({side(earp, 4.2, 6.6)}) | add({side(earp, -6.6, -4.2)})'
           f'\n  | add({cylx(4.4, XFS0 - 1.5, 800.0, 0, 15.3, 20)})'                                  # gas tube boss
           f'\n  | cut({cylx(7.9, XFS0 - 3, XFS1 + 3, segs=32)})'
           f'\n  | cut({cylz(3.7, 53.0, 60.0, 804.3, 0, 24)})'
           f'\n  | cut({cyly(1.7, -10, 10, 797.5, -15.0, 16)})')
    part("barrel_front_sight_base", fsb, "parkerized_steel", "front sight base / gas block with A-frame tower, bayonet lug, swivel lug")
    notch = [(804.3 + 3.4 * math.cos(math.radians(a)), 3.4 * math.sin(math.radians(a)), 56.6) for a in (45, 135, 225, 315)]
    part("barrel_front_sight_post",
         f'{cylz(3.5, 52.0, 56.6, 804.3, 0, 24)} | cut(cyl(0.8, 3, segs=8), at={P3(notch)}) | add({cylz(1.05, 56.0, 66.4, 804.3, 0, 12)})',
         "steel_phosphate_dark", "front sight post")
    part("barrel_fsb_pin_rear", cyly(1.7, -11.6, 11.6, 797.5, -9.4, 12), "steel_phosphate_dark", "front sight base taper pin")
    part("barrel_fsb_pin_front", cyly(1.7, -11.6, 11.6, 832.5, -9.4, 12), "steel_phosphate_dark", "front sight base taper pin")
    part("barrel_gas_tube_pin", cyly(1.0, -4.6, 4.6, 795.0, 15.3, 10), "steel_phosphate_dark", "gas tube roll pin")
    # front sling swivel: rivet + wire loop hanging, swung slightly to the rear
    part("barrel_front_sling_swivel", f'({round_loop(16.5, 16.0, 4.5, 1.9)}) | rot(0,16,0) | move(797.5,0,-15.0)',
         "steel_phosphate_dark", "front sling swivel loop")
    part("barrel_swivel_rivet", f'{cyly(2.6, -4.4, 4.4, 797.5, -15.0, 16)}', "steel_phosphate_dark", "front swivel rivet")
    # gas tube
    part("barrel_gas_tube", f'tube({P3([(812.0, 0, 15.3), (500.0, 0, 15.3), (478.0, 0, 14.4), (441.0, 0, 14.4)])}, r=2.3)',
         "stainless_steel", "gas tube from the front sight base back into the upper receiver")
    # flash hider (A1 birdcage, 6 slots) + lock washer
    fh = [(941.5, 3.0), (941.5, 9.6), (943.0, 10.9), (949.0, 10.9), (950.5, 10.2), (952.0, 10.9), (981.5, 10.9), (984.0, 10.2), (XEND, 8.6), (XEND, 3.0)]
    slots = "".join(f' | cut(box(22.0, 3.0, 30.0, at=(969.0,0,0)) | rot({a},0,0))' for a in (0, 60, 120))
    part("barrel_flash_hider",
         f'{lathe_x(fh, 48)} | cut({cylx(6.2, 955.0, XEND + 2, segs=32)}) | cut({cylx(6.25, 940.0, 956.0, segs=24)}){slots}'
         f' | cut(box(8, 30, 4), at=[(946.0,0,11.6),(946.0,0,-11.6)])',
         "parkerized_steel", "A1 birdcage flash hider with six slots")
    part("barrel_lock_washer", f'pipe(9.4, 6.3, 1.4) | rot(0,90,0) | move(940.8,0,0)', "steel_phosphate_dark", "flash hider lock washer")


# =====================================================================================
# HANDGUARDS (triangular, two halves)
# =====================================================================================
def hg_dims(x):
    t = (x - XHG0) / (XHG1 - XHG0)
    top = 31.5 + (25.5 - 31.5) * t
    bot = -29.5 + (-22.0 + 29.5) * t
    hw = 34.5 + (27.5 - 34.5) * t
    tw = 10.5 + (9.0 - 10.5) * t
    return top, bot, hw, tw


def hg_scale(x):
    """Uniform section scale about (y=0, z=zc) at station x (the handguard is a uniformly tapered rear section)."""
    top, bot, _, _ = hg_dims(XHG0); top1, bot1, _, _ = hg_dims(XHG1)
    k = (top1 - bot1) / (top - bot)
    zc = (top1 - top * k) / (1 - k)
    return 1 - (1 - k) * (x - XHG0) / (XHG1 - XHG0), zc


def hg_section(x, off=0.0, n=6):
    top, bot, hw, tw = hg_dims(XHG0)
    top -= off; bot += off; hw -= off * 1.15; tw -= off * 0.6
    pts = [(-hw, bot), (hw, bot), (tw, top), (-tw, top)]
    r = max(9.0 - off, 2)
    sc, zc = hg_scale(x)
    return [(y * sc, zc + (z - zc) * sc) for y, z in round_poly(pts, [r, r, r, r], n)]


def build_hg():
    """Halves are modelled as straight prisms (robust planar CSG) with the REAR section, then tapered with a lattice."""
    g = "hg"
    xa, xb = XHG0, XHG1
    top, bot, hw, tw = hg_dims(xa)
    top1, bot1, hw1, tw1 = hg_dims(xb)
    helper(g, "_hg_tube", alongx(hg_section(xa), xa, xb, holes=[hg_section(xa, 3.0)]))
    helper(g, "_hg_skin", alongx(hg_section(xa, 1.3), xa - 5, xb + 5))
    nrib = 34
    ribx = [(505.0 + 7.6 * i, 0, -30.0) for i in range(nrib)]
    helper(g, "_hg_comb", f'box(3.6, 90, 64.6, at={P3(ribx)}) | cut(_hg_skin)')
    helper(g, "_hg_neck", f'pipe(60, 24.6, 11.0) | rot(0,90,0) | move({xa + 3.5},0,0)')
    # aluminium heat shield liners (seen through the vents)
    MATS.setdefault("aluminum_heat_shield", 'color=(0.62,0.63,0.64), metallic=0.9, roughness=0.4')
    PREVIEW_COL.setdefault("aluminum_heat_shield", "(0.8,0.82,0.85)")
    xl0, xl1 = xa + 14.0, xb - 10.0
    liner = (f'{loft_x([(xl0, hg_section(xl0, 3.05)), (xl1, hg_section(xl1, 3.05))], 48)}'
             f' | cut({loft_x([(xl0 - 2, hg_section(xl0 - 2, 3.9)), (xl1 + 2, hg_section(xl1 + 2, 3.9))], 48)})'
             f' | intersect({bx(xa - 5, xb + 5, 0.4, 60, -60, 60)})')
    part("hg_heat_shield_left", liner, "aluminum_heat_shield", "aluminium heat shield liner, left handguard half")
    part("hg_heat_shield_right", liner + " | scale(1,-1,1)", "aluminum_heat_shield", "aluminium heat shield liner, right handguard half")
    for nm, sgn in (("hg_left", 1),):
        y0, y1 = (0.2, 40.0) if sgn > 0 else (-40.0, -0.2)
        vt = []; vb = []
        for i in range(11):
            x = 508.0 + 26.0 * i      # NOTE: other pitches tripped Sculta's self-intersection check after the lattice taper
            vt.append((x, sgn * (tw + 3.4), top - 5.0))
            vb.append((x + 1.3, sgn * 8.0, bot))
        k = (top1 - bot1) / (top - bot)   # uniform scale about (y=0, z=zc): keeps every plane parallel to X planar
        zc = (top1 - top * k) / (1 - k)
        ym = max(p[0] for p in hg_section(xa))
        ya, yb = (0.2, ym) if sgn > 0 else (-ym, -0.2)
        zb0, zt0 = bot, top
        f = lambda z: zc + (z - zc) * k
        corners = []
        for zz in (zb0, zt0):
            for yy in (ya, yb):
                for xx in (xa, xb):
                    corners.append((xx, yy if xx == xa else yy * k, zz if xx == xa else f(zz)))
        expr = (f'_hg_tube | intersect({bx(xa - 5, xb + 5, y0, y1, -60, 60)}) | cut(_hg_comb) | cut(_hg_neck)'
                f'\n  | cut(cyl(2.9, 22, segs=14) | rot({-sgn * 34},0,0), at={P3(vt)})'
                f'\n  | cut(cyl(2.9, 14, segs=14), at={P3(vb)})'
                f'\n  | deform("lattice", corners={P3(corners)})')
        part(nm, expr, "polymer_black", f"triangular handguard half ({'left' if sgn > 0 else 'right'}) with ribs and vent holes")
        part("hg_right", expr + " | scale(1,-1,1)", "polymer_black", "triangular handguard half (right) with ribs and vent holes")


# =====================================================================================
# STOCK
# =====================================================================================
def stock_sec(x, off=0.0):
    t = (268.0 - x) / (268.0 - 7.0)
    top = 19.5 + 2.0 * t - off
    bot = -32.0 + (-100.0 + 32.0) * t + off
    hw = 20.0 + 2.6 * t - off
    rt = 17.5 + 1.5 * t - off; rb = 15.0 + 3.0 * t - off
    return round_poly([(-hw, bot), (hw, bot), (hw, top), (-hw, top)], [rb, rb, rt, rt], 7)


def build_stock():
    g = "stock"
    PITCH = 4.0                                   # butt pitch: toe forward of the heel
    ZH = 21.5                                     # heel height (pivot of the slanted butt plane)
    tp = math.tan(math.radians(PITCH))
    def xface(z): return (ZH - z) * tp            # x of the buttplate rear face at height z
    TB = 7.5                                      # buttplate thickness
    helper(g, "_stock_loft", loft_x([(-12.0, stock_sec(-12.0)), (240.0, stock_sec(240.0)), (XR0, stock_sec(XR0, 0.8))], 72))
    helper(g, "_butt_loft", loft_x([(-12.0, stock_sec(-12.0)), (60.0, stock_sec(60.0))], 72))
    slab = lambda x0, x1: f'(box({x1 - x0:.2f}, 80, 400, at=({(x0 + x1) / 2:.2f},0,-60)) | rot(0,{-PITCH},0) | move(0,0,{ZH}))'
    part("stock_body",
         f'_stock_loft | cut({slab(-60.0, TB)})'
         f' | cut({cylx(15.3, 24.0, XR0 + 2, segs=40)})'
         f' | cut({cylx(5.0, -2, 26.0, segs=20)})',
         "polymer_black", "fixed A1 buttstock")
    # buttplate with crosshatch (slanted with the butt pitch)
    gz = [(xface(z) , 0, z) for z in [-95.0 + 6.0 * i for i in range(20)]]
    gy = [(xface(-40.0), -20.0 + 5.0 * i, -40.0) for i in range(9)]
    xs0 = xface(0.0)
    bp = (f'_butt_loft | intersect({slab(0.0, TB)})'
          f' | cut(box(1.4, 60, 1.4) | rot(0,45,0), at={P3(gz)})'
          f' | cut(box(1.4, 1.4, 150) | rot(0,0,45) | rot(0,{-PITCH},0), at={P3(gy)})'
          f' | cut({cylx(6.2, -1, xs0 + 2.2, segs=24)}) | cut({cylx(1.6, -1, 20, 0, -88.0, 12)})')
    part("stock_buttplate", bp, "rubber_black", "rubber buttplate with moulded crosshatch")
    part("stock_buttplate_screw", f'{cylx(5.6, xs0 + 1.4, 14.0, segs=24)} | add({cylx(3.0, 12.0, 28.0, segs=16)}) | cut({bx(0, xs0 + 2.6, -7, 7, -0.8, 0.8)})',
         "steel_phosphate_dark", "buttplate screw")
    # trap door in the buttplate (late A1 pattern), built upright then pitched with the butt
    zl = (-62.0 - ZH) / math.cos(math.radians(PITCH))
    pitch = f' | rot(0,{-PITCH},0) | move(0,0,{ZH})'
    part("stock_buttplate_door", f'(box(1.7, 25.0, 36.0, at=(0.35,0,{zl:.2f})) | bevel(sharp, 0.5) | cut(box(0.6, 19.0, 1.0), at=[(-0.5,0,{zl + 6:.2f}),(-0.5,0,{zl:.2f}),(-0.5,0,{zl - 6:.2f})])){pitch}',
         "steel_phosphate_dark", "buttplate trap door")
    part("stock_door_hinge_pin", f'cyl(1.0, 26.6, axis=y, segs=10, at=(0.3,0,{zl - 18.6:.2f})){pitch}', "steel_phosphate_dark", "trap door hinge pin")
    part("stock_door_latch", f'(box(1.5, 8.0, 5.0, at=(0.2,0,{zl + 19.6:.2f})) | bevel(sharp, 0.4)){pitch}', "steel_phosphate_dark", "trap door latch")
    # rear sling swivel under the toe
    xs = 44.0
    zs = -32.0 + (-100.0 + 32.0) * (268.0 - xs) / 261.0
    part("stock_swivel_base", f'{bx(xs - 11, xs + 11, -6.5, 6.5, zs - 2.2, zs + 3)} | bevel(sharp, 0.8) | add({cyly(3.4, -5.0, 5.0, xs, zs - 3.4, 16)})',
         "steel_phosphate_dark", "rear sling swivel base plate")
    part("stock_sling_swivel", f'({round_loop(17.0, 17.0, 4.5, 2.0)}) | rot(0,-14,0) | move({xs},0,{zs - 3.4:.2f})',
         "steel_phosphate_dark", "rear sling swivel loop")
    part("stock_swivel_screw", f'{cylz(2.6, zs - 3.0, zs + 12, xs + 8.0, 0, 12)}', "steel_phosphate_dark", "rear swivel screw")
    part("stock_swivel_screw_rear", f'{cylz(2.6, zs - 3.0, zs + 12, xs - 8.0, 0, 12)}', "steel_phosphate_dark", "rear swivel screw (second)")


def build_sling():
    """Web sling draped along the left side: looped through both swivels, sagging beside the magazine and grip."""
    XF, ZF, XRr, ZR = 793.1, -30.4, 48.1, -110.3          # swivel bars (front, rear)
    SAG = 36.0
    sm = lambda t: t * t * (3 - 2 * t)
    def yc(x):                                            # plan view: swings out to the left around magazine and grip
        if x >= 470.0: return 30.5 * sm((XF - x) / (XF - 470.0))
        if x >= 292.0: return 30.5
        return 30.5 * sm((x - XRr) / (292.0 - XRr))
    def zc(x):                                            # side view: chord between the bars plus a parabolic sag
        t = (x - XRr) / (XF - XRr)
        return ZR - 3.0 + (ZF - ZR) * t - SAG * 4 * t * (1 - t)
    def slope(x):
        t = (x - XRr) / (XF - XRr)
        return math.degrees(math.atan(((ZF - ZR) - SAG * 4 * (1 - 2 * t)) / (XF - XRr)))
    xs = [XRr + (XF - XRr) * i / 48 for i in range(49)]
    plan = [(x, yc(x) + 16.0) for x in xs] + [(x, yc(x) - 16.0) for x in xs[::-1]]
    prof = [(x, zc(x) + 1.0) for x in xs] + [(x, zc(x) - 1.0) for x in xs[::-1]]
    wrap = lambda x, z: f'(pipe(4.6, 2.3, 33.4) | rot(90,0,0) | move({x},0,{z}))'
    part("sling_strap", f'{side(prof, -30.0, 60.0)} | intersect(extrude2d({P(plan)}, -260, 60)) | add({wrap(XF, ZF)}) | add({wrap(XRr, ZR)})',
         "nylon_webbing_black", "web sling strap draped along the left side, looped through both swivels")
    xb = 690.0; xk = 150.0
    part("sling_buckle", f'(box(15.0, 37.0, 3.4) | cut(box(3.6, 33.0, 6.0), at=[(-3.4,0,0),(3.4,0,0)]) | rot(0,{-slope(xb):.2f},0) | move({xb},{yc(xb):.2f},{zc(xb):.2f}))',
         "steel_phosphate_dark", "sling slide buckle")
    part("sling_keeper", f'(box(9.0, 36.0, 5.0) | cut(box(12.0, 33.4, 2.8)) | rot(0,{-slope(xk):.2f},0) | move({xk},{yc(xk):.2f},{zc(xk):.2f}))',
         "steel_phosphate_dark", "sling keeper")


EXPLODE = {
    "sling": {"dir": [0, 1, -0.7], "dist_mm": 150, "note": "sling drops away to the left"},
    "upper": {"dir": [0, 0, 1], "dist_mm": 70, "note": "upper receiver lifts up"},
    "ch": {"dir": [-0.35, 0, 1], "dist_mm": 150, "note": "charging handle up and back"},
    "bcg": {"dir": [-0.2, 0, 1], "dist_mm": 230, "note": "bolt carrier group above the upper"},
    "lower": {"dir": [0, 0, -1], "dist_mm": 40, "note": "lower receiver drops slightly; per_part pulls the buffer, spring and grip clear",
              "per_part": {"lower_buffer": {"dir": [-0.27, 0, 1], "dist_mm": 110}, "lower_buffer_bumper": {"dir": [-0.45, 0, 1], "dist_mm": 120},
                           "lower_buffer_spring": {"dir": [-0.2, 0, 1], "dist_mm": 190},
                           "lower_pistol_grip": {"dir": [-0.407, 0, -0.914], "dist_mm": 95}, "lower_grip_cap": {"dir": [-0.407, 0, -0.914], "dist_mm": 118},
                           "lower_grip_lock_washer": {"dir": [-0.407, 0, -0.914], "dist_mm": 132}, "lower_grip_screw": {"dir": [-0.407, 0, -0.914], "dist_mm": 144}}},
    "mag": {"dir": [0.15, 0, -1], "dist_mm": 150, "note": "magazine down out of the well; follower lifts, floorplate drops",
            "per_part": {"mag_follower": {"dir": [0.15, 0, -1], "dist_mm": 118}, "mag_floorplate": {"dir": [0.15, 0, -1], "dist_mm": 185}}},
    "stock": {"dir": [-1, 0, -0.1], "dist_mm": 150, "note": "stock slides rearwards off the buffer tube"},
    "barrel": {"dir": [1, 0, 0.22], "dist_mm": 190, "note": "barrel assembly forward; muzzle device and extension spread along the bore",
               "per_part": {"barrel_flash_hider": {"dir": [1, 0, 0.175], "dist_mm": 240}, "barrel_lock_washer": {"dir": [1, 0, 0.19], "dist_mm": 217},
                            "barrel_extension": {"dir": [1, 0, 0.27], "dist_mm": 155}, "barrel_index_pin": {"dir": [1, 0, 0.27], "dist_mm": 155}}},
    "hg": {"dir": [0.86, 0.5, 0.1], "dist_mm": 215, "note": "handguard halves follow the barrel forward and open sideways; use per_part (left +Y, right -Y)",
           "per_part": {"hg_left": {"dir": [0.86, 0.5, 0.1], "dist_mm": 215}, "hg_right": {"dir": [0.86, -0.5, 0.1], "dist_mm": 215},
                        "hg_heat_shield_left": {"dir": [0.95, 0.28, 0.12], "dist_mm": 195},
                        "hg_heat_shield_right": {"dir": [0.95, -0.28, 0.12], "dist_mm": 195}}},
}


# extra per-part offsets (mm, added to the group's own displacement) so the exploded view separates the small components
EXTRA = {
    "upper_dust_cover": (0, -45, -10), "upper_dust_cover_pin": (52, -45, -10), "upper_dust_cover_spring": (0, -45, 12),
    "upper_dust_cover_clip": (66, -45, -10), "upper_dust_cover_latch": (0, -64, -10),
    "upper_forward_assist_plunger": (-41.7, -16.9, 0), "upper_forward_assist_spring": (-20.4, -8.2, 0), "upper_forward_assist_pin": (0, 0, 24),
    "upper_windage_drum": (0, -28, 0), "upper_windage_detent": (0, -15, 0), "upper_windage_screw_head": (0, 22, 0),
    "upper_rear_sight_aperture": (0, 0, 28), "upper_rear_sight_spring": (0, 0, 14),
    "bcg_bolt": (50, 0, 0), "bcg_extractor": (50, -18, 0), "bcg_extractor_pin": (50, 0, 24), "bcg_ejector": (74, 0, 0),
    "bcg_gas_ring_1": (50, 0, 0), "bcg_gas_ring_2": (47, 0, 0), "bcg_gas_ring_3": (44, 0, 0),
    "bcg_firing_pin": (-175, 0, 0), "bcg_firing_pin_retainer": (0, 30, 0), "bcg_cam_pin": (0, 0, 30),
    "bcg_gas_key": (0, 0, 22), "bcg_gas_key_screw_front": (0, 0, 42), "bcg_gas_key_screw_rear": (0, 0, 42),
    "ch_latch": (0, 26, 0), "ch_latch_pin": (0, 26, 20), "ch_latch_spring": (0, 12, 0),
    "lower_selector": (0, 36, 0), "lower_bolt_catch": (0, 30, 0), "lower_bolt_catch_pin": (-24, 30, 0), "lower_mag_catch": (0, 34, 0),
    "lower_mag_release_button": (0, -32, 0), "lower_mag_catch_spring": (0, -18, 0), "lower_pivot_pin": (0, -42, 0), "lower_takedown_pin": (0, -42, 0),
    "lower_pivot_detent": (0, -20, 0), "lower_takedown_detent": (0, -20, 0),
    "lower_trigger_guard": (0, 0, -30), "lower_trigger_guard_pin": (0, -30, -30), "lower_trigger_guard_detent": (0, -30, -30),
    "lower_buffer_retainer": (0, 0, 26),
    "stock_buttplate": (-34, 0, 0), "stock_buttplate_door": (-52, 0, 0), "stock_door_hinge_pin": (-52, -24, 0), "stock_door_latch": (-62, 0, 0),
    "stock_buttplate_screw": (-90, 0, 0), "stock_swivel_base": (0, 0, -22), "stock_sling_swivel": (0, 0, -36),
    "stock_swivel_screw": (0, 0, -58), "stock_swivel_screw_rear": (0, 0, -58),
    "barrel_front_sight_post": (0, 0, 28), "barrel_front_sight_detent": (0, 0, 16), "barrel_fsb_pin_rear": (0, -30, 0), "barrel_fsb_pin_front": (0, -30, 0),
    "barrel_gas_tube_pin": (0, -26, 0), "barrel_swivel_rivet": (0, -28, 0), "barrel_front_sling_swivel": (0, 0, -24),
    "mag_spring": (0, 44, 0),
}
for _n, _o in EXTRA.items():
    _g = EXPLODE[_n.split("_")[0]]
    _d = _g["dir"]; _l = math.sqrt(sum(c * c for c in _d)); _v = [_d[i] / _l * _g["dist_mm"] + _o[i] for i in range(3)]
    _m = math.sqrt(sum(c * c for c in _v))
    _g.setdefault("per_part", {})[_n] = {"dir": [round(c / _m, 4) for c in _v], "dist_mm": round(_m, 1)}


def write_file(name, groups):
    lines = ['units("mm")', '# M16A1 display model. X forward (muzzle +X), Z up, +Y = left. Bore on y=0,z=0.']
    for gname in groups:
        lines += GROUPS.get(gname, [])
    path = os.path.join(HERE, name)
    open(path, "w").write("\n".join(lines) + "\n")
    return path


def build_all():
    PARTS.clear(); GROUPS.clear()
    build_upper(); build_bcg(); build_lower(); build_mag(); build_barrel(); build_hg(); build_stock(); build_sling()


def main():
    global PREVIEW
    PREVIEW = True
    build_all()
    write_file("m16_preview.sculta", ["upper", "bcg", "ch", "lower", "mag", "barrel", "hg", "stock", "sling"])
    sub = os.environ.get("M16_GROUPS")
    if sub:
        write_file("m16_preview_sub.sculta", sub.split(","))
    global EXPLODED
    EXPLODED = True
    build_all()
    write_file("m16_preview_exploded.sculta", ["upper", "bcg", "ch", "lower", "mag", "barrel", "hg", "stock", "sling"])
    EXPLODED = False
    PREVIEW = False
    build_all()
    files = {
        "m16_upper.sculta": ["upper", "bcg", "ch"],
        "m16_lower.sculta": ["lower", "mag"],
        "m16_front.sculta": ["barrel", "hg"],
        "m16_stock.sculta": ["stock", "sling"],
    }
    for f, gs in files.items():
        write_file(f, gs)
    write_file("m16.sculta", ["upper", "bcg", "ch", "lower", "mag", "barrel", "hg", "stock", "sling"])
    json.dump({"parts": PARTS, "explode": EXPLODE}, open(os.path.join(HERE, "_parts.json"), "w"), indent=1)
    print("parts:", len(PARTS))


if __name__ == "__main__":
    main()
