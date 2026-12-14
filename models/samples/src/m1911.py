import math
# M1911A1 (GI pattern), v3. mm. X forward (muzzle +X), Z up, +Y = left side, -Y = right side.
# Target envelope (published): length 210 mm, height 140 mm, width over grips ~32 mm, 5 in barrel.
K = math.tan(math.radians(18))            # grip rake
ZB = -14.0                                 # butt
def xf(z): return 61.0 - K * (74 - z)     # front strap
def xb(z): return xf(z) - 50              # back strap (frame)
ZH = 46.0                                  # housing / grip-safety split
def xh(z):                                 # arched mainspring housing
    return xb(z) - (3.8 * math.sin(math.pi * (z - ZB) / (ZH - ZB)) if ZB <= z <= ZH else 0)
def P(pts): return "[" + ",".join(f"({x:.2f},{z:.2f})" for x, z in pts) + "]"
def arc(cx, cz, r, a0, a1, n=10):
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cz + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]
def vcut(length, w, tx, tz, sgn):
    """V-groove cutter: long axis in the surface plane at +/-45 deg to tangent t, diamond corner along the surface normal."""
    n = math.hypot(tx, tz); tx, tz = tx / n, tz / n
    th = math.degrees(math.atan2(-tz, tx))
    return f"box({length}, {w}, {w}) | rot(45, 0, 0) | rot(0, 0, {45 * sgn}) | rot(0, {th:.3f}, 0)"
L = []
A = L.append
A('units("mm")')
A('# M1911A1, GI pattern. X forward, Z up, +Y = left side.')
A('def side(p, a, b) = extrude2d(p, a, b) | rot(90, 0, 0)')
A('def along_x(p, a, b) = extrude2d(p, a, b) | rot(90, 0, 0) | rot(0, 0, 90)')
PARK = 'color=(0.34,0.35,0.34), metallic=0.5, roughness=0.62'      # GI parkerized grey-green
PARK2 = 'color=(0.27,0.28,0.28), metallic=0.55, roughness=0.55'
SMALL = 'color=(0.22,0.225,0.23), metallic=0.6, roughness=0.5'

# ---------------- SLIDE ----------------
SW = 11.6; SB = 89.85; ST = 119.5; SF = 191.0; BZ = 109.0; PZ = 97.0
xs = [(SW, SB), (SW, 112.0)]
for i in range(1, 12):
    t = math.pi / 2 * i / 11
    xs.append((SW * math.cos(t), 112.0 + (ST - 112.0) * math.sin(t)))
xs += [(-y, z) for y, z in reversed(xs)]
A(f'_slide_x = along_x({P(xs)}, -1, {SF + 1})')
serr = [6.0 + 2.05 * i for i in range(13)]
A(f'slide = side({P([(0, SB), (SF, SB), (SF, ST), (0, ST)])}, -{SW}, {SW}) | intersect(_slide_x)')
for y in (SW, -SW):
    A(f'  | cut(box(1.0, 1.6, 23), at=[' + ",".join(f"({x:.2f},{y},101.5)" for x in serr) + '])')
A(f'  | cut(box(31, 9.5, 11.2), at=(84, -{SW - 4.0:.2f}, 106.9))')                   # ejection port (right)
A(f'  | cut(box(8, 5, 3.6), at=(108, {SW - 1.0}, {SB + 1.4}))')                       # slide-stop notch (left)
A(f'  | cut(cyl(2.6, 5, axis=y, segs=24), at=(94.5, {SW - 0.6}, {SB}))')              # disassembly notch
A(f'  | cut(cyl(9.5, 4, axis=x, segs=48), at=({SF}, 0, {BZ}))')                       # bushing counterbore
A(f'  | cut(cyl(5.1, 6, axis=x, segs=32), at=({SF}, 0, {PZ}))')                       # recoil plug hole
A(f'  | mat("parkerized", {PARK})')
A(f'barrel = cyl(7.4, {SF + 2.0 - 66}, axis=x, segs=48, at=({(66 + SF + 2.0) / 2}, 0, {BZ}))'
  f' | add(box(32, 14.0, 7, at=(83, 0, {BZ + 3.4})))'                                  # chamber hood seen in the port
  f' | cut(cyl(5.75, 30, axis=x, segs=40), at=({SF + 2.0}, 0, {BZ}))'
  f' | mat("barrel", color=(0.52,0.53,0.54), metallic=0.9, roughness=0.32)')
A(f'bushing = pipe(9.3, 7.45, 3.2) | rot(0, 90, 0) | move({SF + 0.2}, 0, {BZ})'
  f' | cut(box(3, 3, 4), at=[({SF - 0.4}, 0, {BZ + 9.6})]) | mat("bushing", {PARK2})')
A(f'plug = cyl(5.0, 4, axis=x, segs=32, at=({SF - 1.4}, 0, {PZ})) | cut(sphere(4.2), at=({SF + 3.2}, 0, {PZ})) | mat("plug", {PARK2})')
A(f'fp_stop = box(0.6, 9.5, 15, at=(-0.2, 0, 107.5)) | cut(cyl(1.4, 3, axis=x, segs=20), at=(-0.2, 0, {BZ})) | mat("fp_stop", {PARK2})')
A(f'extractor = box(0.8, 3.2, 3.2, at=(-0.3, -6.8, 112.5)) | mat("extractor", {PARK2})')
fs = [(SF - 13, 117), (SF - 5, 117), (SF - 5, 120.6), (SF - 6.8, 122.9), (SF - 10, 123.5), (SF - 12.2, 122.3)]
A(f'front_sight = side({P(fs)}, -1.4, 1.4) | mat("sight", {PARK2})')
A(f'rear_sight = side({P([(2.5,115.5),(11,115.5),(11,123.6),(4,123.6),(2.5,121.8)])}, -6.8, 6.8)'
  f' | cut(box(12, 2.4, 2.4), at=(6.5, 0, 123.6)) | cut(box(12, 4, 4) | rot(45, 0, 0), at=(6.5, 0, 125.0))'
  f' | mat("sight", {PARK2})')

# ---------------- FRAME ----------------
DC = SF - 8.0                               # dust cover front
frame = ([(xf(ZB + 0.3), ZB + 0.3), (xf(58.5), 58.5)] + arc(xf(58.5) + 3.0, 58.6, 3.0, 180, 270, 4)[1:] +
         [(96, 55.6)] + arc(96, 64.6, 9, -90, 0, 8)[1:] + [(105, 75)] + arc(97.5, 75, 7.5, 0, 60, 4)[1:] +
         [(103.0, 82.0), (DC - 5, 82.0)] + arc(DC - 5, 86.8, 4.8, -90, 0, 6)[1:] +
         [(DC, 89.6), (-7.0, 89.6), (-8.0, 85.5), (-1.0, 81.0), (xb(70) + 1.5, 70), (xb(ZB + 0.3) + 1.5, ZB + 0.3)])
guard_hole = ([(xf(62) + 1.6, 62.0), (xf(79.5) + 1.6, 79.5), (94, 79.5)] + arc(94, 75.0, 4.5, 90, 0, 5)[1:] +
              [(98.5, 66.0)] + arc(94, 66.0, 4.5, 0, -90, 5)[1:] + [(xf(62) + 4.5, 61.5)])
A(f'frame = extrude2d({P(frame)}, -9.8, 9.8, holes=[{P(guard_hole)}]) | rot(90, 0, 0)')
A(f'  | cut(box(46, 6, 26), at=[(86, 8.6, 65.5), (86, -8.6, 65.5)])')       # slim trigger guard bow
A(f'  | cut(sphere(8) | scale(0.75, 1, 1.15), at=[(61.5, 16.4, 79.5), (61.5, -16.4, 79.5)])')      # A1 finger reliefs
A(f'  | bevel(sharp, 0.6)')
zc = (ZB + 56.0) / 2; Lc = (56.0 - ZB) / math.cos(math.radians(18))
A(f'_ch_strap = box(3.4, 3.4, {Lc:.1f}) | rot(0, 0, 45) | rot(0, 18, 0)')
A(f'frame = frame | cut(_ch_strap, at=[({xf(zc):.2f}, 9.8, {zc:.2f}), ({xf(zc):.2f}, -9.8, {zc:.2f})])')
A(f'_ch_dc = box({DC - 110:.1f}, 3.2, 3.2) | rot(45, 0, 0)')
A(f'frame = frame | cut(_ch_dc, at=[({(DC + 106) / 2:.1f}, 9.8, 82.0), ({(DC + 106) / 2:.1f}, -9.8, 82.0)])')
A('_ch_gb = box(40, 2.4, 2.4) | rot(45, 0, 0)')
A('frame = frame | cut(_ch_gb, at=[(80, 5.6, 55.6), (80, -5.6, 55.6)])')
A('_ch_gf = box(2.4, 2.4, 14) | rot(0, 0, 45)')
A('frame = frame | cut(_ch_gf, at=[(105, 5.6, 70.5), (105, -5.6, 70.5)])')

# arched mainspring housing, horizontal serrations, lanyard loop
zs = [ZB + i * (ZH - ZB) / 20 for i in range(21)]
mh = [(xh(z), z) for z in zs] + [(xb(ZH) + 7, ZH), (xb(ZB) + 7, ZB)]
def dxh(z):
    if ZB <= z <= ZH: return K - 3.8 * math.pi / (ZH - ZB) * math.cos(math.pi * (z - ZB) / (ZH - ZB))
    return K
hz = [ZB - 3 + 1.9 * i for i in range(int((ZH - ZB + 6) / 1.9) + 1)]
A(f'mainspring_housing = side({P(mh)}, -9.2, 9.2)')
NB = 7
for sg in (1, -1):
    buckets = {}
    for z in hz:
        zz = min(max(z, ZB), ZH)
        x0 = xh(zz) + dxh(zz) * (z - zz)
        slope = dxh(zz)
        k = round((slope - (K - 0.25)) / 0.5 * (NB - 1))
        buckets.setdefault(k, []).append((x0, z))
    for k, pts in sorted(buckets.items()):
        slope_k = (K - 0.25) + 0.5 * k / (NB - 1)
        A(f'  | cut({vcut(28, 0.7, slope_k, 1.0, sg)}, at=[' + ",".join(f"({x:.2f},0,{z:.2f})" for x, z in pts) + '])')
A(f'  | cut(box(2.4, 2.4, 4.4) | rot(0, 0, 45) | rot(0, 18, 0), at=[' + ",".join(f"({xh(z) + 0.25:.2f},{yy},{z:.2f})" for z in [ZB + 2 + 3.6 * i for i in range(17)] for yy in (9.2, -9.2)) + '])')
A(f'  | mat("housing", {PARK})')
lx = xh(ZB + 1.5) + 4.5
A(f'lanyard_loop = torus(3.6, 1.0) | rot(90, 0, 0) | move({lx:.2f}, 0, {ZB - 2.9}) | add(box(5, 4, 3, at=({lx:.2f}, 0, {ZB + 0.4}))) | mat("loop", {SMALL})')
A(f'mag_base = side({P([(xb(ZB)+9.5,ZB+0.8),(xf(ZB)-1.5,ZB+0.8),(xf(ZB)-1.0,ZB-2.2),(xb(ZB)+9.5,ZB-2.2)])}, -6.6, 6.6) | bevel(all, 0.5) | mat("mag", color=(0.3,0.31,0.31), metallic=0.7, roughness=0.45)')

# grip safety with GI tang
gs = [(xb(ZH) - 0.6, ZH), (xb(70) - 1.2, 70), (-2.5, 79.5), (-8.5, 83.0), (-14.0, 86.0), (-17.6, 88.4), (-18.4, 90.6), (-17.2, 92.4),
      (-12.5, 92.8), (-6.5, 92.2), (-1.5, 90.6), (2, 86.5), (xb(70) + 5, 70), (xb(ZH) + 5, ZH)]
A(f'grip_safety = side({P(gs)}, -7.6, 7.6) | bevel(all, 0.6) | mat("grip_safety", {PARK2})')

# spur hammer, grooved
hammer = [(0.6, 84), (1.0, 104.5), (0.0, 109.6), (-2.6, 112.6), (-7.0, 114.0), (-12.0, 114.3), (-16.2, 115.2), (-19.0, 116.0),
          (-20.4, 114.6), (-19.8, 112.2), (-16.0, 110.0), (-12.5, 107.4), (-10.4, 103.0), (-10.0, 96), (-8.5, 84)]
hg = [(-8.0 - 1.5 * i, 114.25 + 0.28 * i) for i in range(8)]
A(f'hammer = side({P(hammer)}, -4.1, 4.1) | bevel(sharp, 0.4)')
for sg in (1, -1):
    A(f'  | cut({vcut(13, 0.5, -13, 2.2, sg)}, at=[' + ",".join(f"({-3.0 - 1.7 * i:.2f},0,{113.5 + 0.2 * i:.2f})" for i in range(11)) + '])')
A(f'  | mat("hammer", {SMALL})')

# short A1 trigger with grooved face
trig = [(78.0, 81.5), (78.3, 76.5), (77.9, 72.0), (76.9, 68.0), (75.6, 65.4), (73.8, 64.3), (72.6, 64.6), (72.6, 65.9), (73.5, 68.4), (74.0, 72.0), (74.1, 76.5), (74.0, 81.5)]
A(f'trigger = side({P(trig)}, -3.4, 3.4)')
A(f'  | cut(box(1.2, 0.55, 8) | rot(0, -22, 0), at=[' + ",".join(f"(73.1,{y:.2f},68.6)" for y in [-2.4, -1.2, 0, 1.2, 2.4]) + '])')
A(f'  | mat("trigger", {SMALL})')

# ---------------- GRIPS: double-diamond checkered walnut, 5 mm thick, domed edges ----------------
pz0, pz1 = ZB + 4.0, 77.0
panel = [(xb(pz0) + 3.4, pz0), (xf(pz0) - 2.8, pz0), (xf(pz1) - 2.8, pz1), (xb(pz1) + 3.4, pz1)]
cx = lambda z: (xf(z) + xb(z)) / 2 + 0.7
screws = [(cx(ZB + 11), ZB + 11), (cx(67.5), 67.5)]
def diamond(sx, sz, h=11.0, w=7.0):
    ux, uz = K / math.hypot(K, 1), 1 / math.hypot(K, 1)
    return [(sx + ux * h, sz + uz * h), (sx - w, sz), (sx - ux * h, sz - uz * h), (sx + w, sz)]
axis = math.degrees(math.atan2(1, K))
pcx, pcz = sum(p[0] for p in panel) / 4, sum(p[1] for p in panel) / 4
GT = 15.0
for side_name, ysurf, a, b in (("grip_left", GT, -GT, -9.8), ("grip_right", -GT, 9.8, GT)):
    A(f'_pl_{side_name} = side({P(panel)}, {a}, {b}) | bevel(all, 1.8, segs=3)')
    cuts = []
    for k, ang in enumerate((axis + 45, axis - 45)):
        nx, nz = -math.sin(math.radians(ang)), math.cos(math.radians(ang))
        pos = [(pcx + nx * 1.5 * i, pcz + nz * 1.5 * i) for i in range(-36, 37)]
        A(f'_g{k}_{side_name} = box(130, 1.0, 1.0) | rot(45, 0, 0) | rot(0, {-ang:.2f}, 0)')
        cuts.append(f'cut(_g{k}_{side_name}, at=[' + ",".join(f"({x:.2f},{ysurf},{z:.2f})" for x, z in pos) + '])')
    dia = " | add(".join(f"side({P(diamond(sx, sz))}, {a - 0.5}, {b + 0.5})" for sx, sz in screws) + ")"
    extra = ' | cut(cyl(6.2, 8, axis=y, segs=32), at=(55.0, 13, 77.5))' if side_name == "grip_left" else ''
    sgn = 1 if ysurf > 0 else -1
    prof = [(u, sgn * (GT + 0.15 - u * u / (2 * 170.0))) for u in [i * 1.0 for i in range(-40, 41)]] + [(40, sgn * 8.0), (-40, sgn * 8.0)]
    if sgn < 0: prof = list(reversed(prof))
    A(f'_dome_{side_name} = extrude2d(' + "[" + ",".join(f"({u:.2f},{y:.3f})" for u, y in prof) + "]" + f', -110, 110) | rot(0, 18, 0) | move({pcx:.2f}, 0, {pcz:.2f})')
    A(f'{side_name} = _pl_{side_name} | ' + " | ".join(cuts) + f' | add(_pl_{side_name} | intersect({dia})) | intersect(_dome_{side_name}){extra}')
    A(f'  | mat("walnut", color=(0.46,0.25,0.11), roughness=0.5)')
A('grip_screws = ' + " | add(".join(
    f"cyl(3.4, 1.2, axis=y, segs=28, at=({sx:.2f}, {s * (GT + 0.4)}, {sz:.2f}))" for sx, sz in screws for s in (1, -1)) + ")" * 3 +
  ' | cut(box(8, 40, 0.8) | rot(0, -18, 0), at=[' + ",".join(f"({sx:.2f},0,{sz:.2f})" for sx, sz in screws) + '])'
  f' | mat("screw", {SMALL})')

# ---------------- CONTROLS (left side) ----------------
ts = [(-1.5, 83.6), (3.5, 82.0), (10, 84.4), (27, 86.4), (30.6, 88.0), (29.5, 90.0), (10, 89.8), (0, 89.6), (-3.8, 87.8)]
A(f'thumb_safety = side({P(ts)}, -12.0, -9.8) | add(box(11, 2.6, 4.6, at=(24.5, 12.8, 87.9)) | cut(box(0.6, 2, 6), at=[' +
  ",".join(f"({19.8 + 1.3 * i:.2f},14.1,87.9)" for i in range(8)) + ']))'
  f' | add(cyl(3.6, 2.6, axis=y, segs=28, at=(0.4, 11.2, 86.0))) | bevel(sharp, 0.3) | mat("thumb_safety", {SMALL})')
A(f'plunger_tube = cyl(2.4, 19, axis=x, segs=24, at=(42.5, 10.7, 88.0)) | add(sphere(2.4, at=(52, 10.7, 88.0))) | mat("plunger", {PARK2})')
ss = arc(99, 86, 4.8, -70, 90, 8) + [(80, 90.6), (73, 90.6), (66.5, 90.2), (63.6, 88.4), (63.2, 83.4), (65.2, 80.6), (69.5, 80.2), (72.5, 82.8), (80, 84.2), (97.4, 81.6)]
A(f'slide_stop = side({P(ss)}, -12.0, -9.8) | add(side([(63.6,88.0),(63.4,83.6),(65.3,81.2),(69.2,80.9),(71.6,83.2),(71.6,88.6)], -13.6, -11.6) | cut(box(9, 1.2, 0.5), at=[' +
  ",".join(f"(67.6,13.6,{81.9 + 1.1 * i:.2f})" for i in range(6)) + ']))'
  f' | add(cyl(3.3, 1.4, axis=y, segs=28, at=(99, 12.6, 86))) | bevel(sharp, 0.3) | mat("slide_stop", {SMALL})')
A(f'mag_catch = cyl(4.3, 2.6, axis=y, segs=32, at=(55.0, 10.9, 77.5))'
  f' | cut(box(10, 1.6, 0.5) | rot(0, 45, 0), at=[' + ",".join(f"({55.0 + 1.3 * i:.2f},12.2,77.5)" for i in range(-3, 4)) + '])'
  f' | cut(box(10, 1.6, 0.5) | rot(0, -45, 0), at=[' + ",".join(f"({55.0 + 1.3 * i:.2f},12.2,77.5)" for i in range(-3, 4)) + '])'
  f' | mat("mag_catch", {SMALL})')
pins = [(99, 86, 2.0), (-2.6, 86.0, 1.9), (6.0, 81.0, 1.6), (xb(ZB + 4) + 4.5, ZB + 4.0, 1.5)]
A('pins = ' + " | add(".join(f"cyl({r}, 0.8, axis=y, segs=20, at=({x:.2f}, -10.0, {z:.2f}))" for x, z, r in pins) + ")" * (len(pins) - 1) +
  f' | mat("pins", {SMALL})')

# ---------------- MARKINGS (frame right side) ----------------
marks = [("UNITED STATES PROPERTY", 150, 87.4), ("M1911 A1 U.S. ARMY", 150, 84.4), ("No. 1183224", 118, 85.9)]
for i, (txt, xx, zz) in enumerate(marks):
    A(f'_mk{i} = text3d("{txt}", height=2.0, depth=0.8) | rot(90, 0, 0) | move({xx}, -9.45, {zz})')
A('frame = frame | ' + " | ".join(f"cut(_mk{i})" for i in range(len(marks))) + f' | mat("parkerized_frame", {PARK})')
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "m1911.sculta"), "w").write("\n".join(L) + "\n")
