#!/usr/bin/env python3
"""HALDEN R1 - original full-frame digital rangefinder body. Generates camera_body.sculta (mm, Z up).
Interface: lens axis = Y through x=0,z=0; lens points to -Y; mount flange plane y=0; sensor at y=+28.
Photographer stands at +Y (their right hand = -X)."""
import math, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vfont
S = ["node", os.environ.get("SCULTA", "node_modules/sculta-3d/bin/sculta.mjs")]   # npm install sculta-3d, or set $SCULTA

# ------------------------------------------------------------------ envelope
X0, X1 = -63.0, 75.0          # body ends (138 wide), mount axis at x=0 -> left of centre seen from front
YF, YB = 2.5, 35.5            # front / rear faces (33 deep)
RC = 9.0                      # plan corner radius
ZB0, ZB1 = -36.0, -31.5       # bottom plate
ZT0, ZT1, ZT2 = 29.0, 41.9, 43.5   # top plate: skirt bottom, ledge, deck top  (79.5 tall overall)
COV = 0.15                    # covering sits this far below the plate outline
SENSOR_Y = 28.0

# ------------------------------------------------------------------ helpers
def P(pts): return "[" + ",".join(f"({a:.3f},{b:.3f})" for a, b in pts) + "]"
def A3(pts): return "[" + ",".join(f"({a:.3f},{b:.3f},{c:.3f})" for a, b, c in pts) + "]"
def rr(x0, y0, x1, y1, r, n=8):
    pts = []
    r = min(r, (x1 - x0) / 2 - 1e-3, (y1 - y0) / 2 - 1e-3)
    for cx, cy, a0 in ((x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180), (x1 - r, y0 + r, 270)):
        for i in range(n + 1):
            a = math.radians(a0 + 90 * i / n)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts
def plan(inset=0.0, n=16): return rr(X0 + inset, YF + inset, X1 - inset, YB - inset, RC - inset, n)
def XY(p, z0, z1, holes=None):
    h = f", holes=[{','.join(P(q) for q in holes)}]" if holes else ""
    return f"extrude2d({P(p)}, {z0:.3f}, {z1:.3f}{h})"
def XZ(p, y0, y1, holes=None, bev=""):      # polygon in (x,z), solid spans y0..y1; bev: top_rim = front (y0), bottom_rim = rear (y1)
    h = f", holes=[{','.join(P(q) for q in holes)}]" if holes else ""
    return f"extrude2d({P(p)}, {-y1:.3f}, {-y0:.3f}{h}){bev} | rot(90,0,0)"
def YZ(p, x0, x1):                  # polygon in (y,z), solid spans x0..x1
    return f"extrude2d({P(p)}, {x0:.3f}, {x1:.3f}) | rot(90,0,0) | rot(0,0,90)"
def qarc(cy, cz, ry, rz, a0, a1, n=10):
    return [(cy + ry * math.cos(math.radians(a0 + (a1 - a0) * i / n)), cz + rz * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]
def revZ(prof, segs=64): return f"revolve({P(prof)}, segs={segs})"
def revY(prof, segs=64, bore=None):  # profile in (r, y) -> lathe around the Y axis. NOTE revolve closes open ends to the axis,
    # so rings are made as a solid of revolution minus explicit bores [(r, y0, y1), ...]
    e = f"revolve({P([(r, -y) for r, y in reversed(prof)])}, segs={segs}) | rot(90,0,0)"
    for r, a, b in (bore or []):
        e += f" | cut(cyl({r}, {b - a:.3f}, axis=y, segs={segs}), at=(0,{(a + b) / 2:.3f},0))"
    return e
def ring(cx, cy, z, r, n, a0=0.0):
    return [(cx + r * math.cos(a0 + 2 * math.pi * i / n), cy + r * math.sin(a0 + 2 * math.pi * i / n), z) for i in range(n)]
def sector(r0, r1, a0, a1, n=8):
    o = [(r1 * math.cos(math.radians(a0 + (a1 - a0) * i / n)), r1 * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]
    i_ = [(r0 * math.cos(math.radians(a1 - (a1 - a0) * i / n)), r0 * math.sin(math.radians(a1 - (a1 - a0) * i / n))) for i in range(n + 1)]
    return o + i_

MATS = {
    "chrome":    ("aluminum_silver_chrome", "color=(0.80,0.81,0.82), metallic=1.0, roughness=0.30"),
    "chrome_hi": ("chrome_polished", "color=(0.88,0.88,0.89), metallic=1.0, roughness=0.12"),
    "leather":   ("leatherette_black", "color=(0.035,0.035,0.035), metallic=0.0, roughness=0.78"),
    "steel":     ("stainless_steel", "color=(0.70,0.71,0.72), metallic=1.0, roughness=0.22"),
    "spring":    ("steel_spring_blued", "color=(0.42,0.44,0.48), metallic=1.0, roughness=0.3"),
    "anod":      ("anodized_black", "color=(0.045,0.045,0.05), metallic=0.85, roughness=0.42"),
    "matte":     ("paint_matte_black", "color=(0.012,0.012,0.012), metallic=0.0, roughness=0.95"),
    "chassis":   ("magnesium_chassis_black", "color=(0.06,0.06,0.065), metallic=0.6, roughness=0.6"),
    "plastic":   ("plastic_black", "color=(0.03,0.03,0.032), metallic=0.0, roughness=0.5"),
    "rubber":    ("rubber_black", "color=(0.02,0.02,0.02), metallic=0.0, roughness=0.85"),
    "blade_dk":  ("shutter_blade_dark", "color=(0.10,0.10,0.11), metallic=0.8, roughness=0.45"),
    "blade_lt":  ("shutter_blade_grey", "color=(0.48,0.48,0.49), metallic=0.3, roughness=0.6"),
    "brass":     ("brass", "color=(0.80,0.64,0.30), metallic=1.0, roughness=0.3"),
    "gold":      ("gold_contact", "color=(0.90,0.74,0.36), metallic=1.0, roughness=0.2"),
    "silicon":   ("sensor_silicon", "color=(0.10,0.16,0.14), metallic=0.7, roughness=0.12"),
    "ceramic":   ("ceramic_black", "color=(0.05,0.05,0.055), metallic=0.0, roughness=0.6"),
    "pcb":       ("pcb_green", "color=(0.05,0.22,0.10), metallic=0.0, roughness=0.5"),
    "lcd":       ("lcd_panel", "color=(0.008,0.008,0.012), metallic=0.0, roughness=0.25"),
    "led":       ("led_lens_green", "color=(0.25,0.85,0.35), metallic=0.0, roughness=0.3, emissive=(0.2,0.9,0.3), emissive_strength=1.5"),
    "diffuser":  ("plastic_white_diffuser", "color=(0.85,0.85,0.82), metallic=0.0, roughness=0.9"),
    "pw":        ("paint_white_fill", "color=(0.93,0.93,0.90), metallic=0.0, roughness=0.7"),
    "pb":        ("paint_black_fill", "color=(0.02,0.02,0.02), metallic=0.0, roughness=0.7"),
    "g_opt":     ("glass_optical", "color=(0.96,0.98,0.97), metallic=0.0, roughness=0.0, transmission=0.95, ior=1.52"),
    "g_lcd":     ("glass_lcd", "color=(0.95,0.96,0.97), metallic=0.0, roughness=0.02, transmission=0.9, ior=1.5"),
    "g_frost":   ("glass_frosted", "color=(0.92,0.93,0.92), metallic=0.0, roughness=0.6, transmission=0.8, ior=1.5"),
    "g_sensor":  ("glass_sensor_cover", "color=(0.90,0.97,0.95), metallic=0.0, roughness=0.0, transmission=0.95, ior=1.52"),
}
L = ['units("mm")']
PARTS = []
def helper(name, expr): L.append(f"{name} = {expr}")
def part(name, expr, m, note=""):
    mn, mp = MATS[m]
    L.append(f'{name} = {expr} | mat("{mn}", {mp})')
    PARTS.append({"node": name, "group": name.split("_")[0], "material": mn, "note": note})

# engraving: canonical frame = surface at z=0, outward +z, text reads in XY
POST_TOP = lambda x, y, z: f" | move({x:.3f},{y:.3f},{z:.3f})"
POST_BOT = lambda x, y, z: f" | rot(180,0,0) | move({x:.3f},{y:.3f},{z:.3f})"
POST_FRONT = lambda x, y, z: f" | rot(90,0,0) | move({x:.3f},{y:.3f},{z:.3f})"
POST_REAR = lambda x, y, z: f" | rot(90,0,0) | rot(0,0,180) | move({x:.3f},{y:.3f},{z:.3f})"
def txt(s, h, track=0.05):
    """engraving text as extruded outline-font polygons (Poppins Medium, OFL); h = cap height in mm"""
    if os.environ.get("NOFONT"): return lambda d: f'text3d("{s}", height={h}, depth={d:.3f})'
    ps = vfont.text_polys(s, h, track)
    def f(d):
        es = [f"extrude2d({P4(o)}, 0, {d:.3f}" + (f", holes=[{','.join(P4(q) for q in hs)}]" if hs else "") + ")" for o, hs in ps]
        return es[0] + "".join(f" | add({e})" for e in es[1:])
    return f
def P4(pts): return "[" + ",".join(f"({a:.4f},{b:.4f})" for a, b in pts) + "]"
def disc(r): return lambda d: f'cyl({r}, {d:.3f}, segs=20, z0=0)'
def poly(p): return lambda d: f'extrude2d({P(p)}, 0, {d:.3f})'
class Eng:
    """collects engraving cutters for one host part and the matching paint-fill solids"""
    def __init__(self, d=0.22): self.cuts, self.fills, self.d = [], [], d
    def add(self, shape, pre, post, d=None):
        d = d or self.d
        self.cuts.append(f" | cut({shape(d + 0.3)}{pre} | move(0,0,{-d:.3f}){post})")
        self.fills.append(f"{shape(d + 0.04)}{pre} | move(0,0,{-d - 0.09:.3f}){post}")
    def cut(self): return "".join(self.cuts)
    def fill(self): return self.fills[0] + "".join(f" | add({f})" for f in self.fills[1:])

# ================================================================== BODY SHELL
THX, THZ = 20.6, 13.4         # light-box half sizes (inner)
part("body_chassis",
     XY(plan(0.75), ZB1 - 1.0, ZT0 + 1.0)
     + f" | cut(cyl(24.7, 3.2, axis=y, segs=64), at=(0,{YF + 0.6:.2f},0))"
     + f" | cut(cyl(21.7, 15, axis=y, segs=64), at=(0,8.5,0))"
     + f" | cut(box(41.4, 17.5, 29.4), at=(0,22.6,0))"
     + f" | cut(box(72, 4, 49), at=(18.5,{YB:.2f},-3))",
     "chassis", "die-cast inner shell under the covering; throat + light-box cavity")
BW = (-54.5, 10.5, -34.5, 27.5)       # battery well under the door (x0, y0, x1, y1)
L[-1] = L[-1].replace(' | mat(', f' | cut(box(20.0, 17.0, 46.0), at=(-44.5,19.0,{ZB1 - 1.0 + 22.0:.2f})) | cut(box(3.6, 20.8, 34.0), at=(-28.0,19.0,{ZB1 - 1.0 + 16.0:.2f})) | mat(', 1)
part("body_battery",
     f"box(19.2, 16.2, 40.0, at=(-44.5,19.0,{ZB0 + 1.75 + 20.0:.2f})) | bevel(vertical, 2.2, segs=3) | bevel(bottom_rim, 0.5)"
     + f" | cut(box(6.0, 1.2, 1.2), at=[(-44.5,11.2,{ZB0 + 1.75:.2f})])",
     "plastic", "lithium battery in its well (seen with the bottom door open / exploded)")
PARTS[-1]["material"] = "plastic_dark_grey"
L[-1] = L[-1].replace('mat("plastic_black", color=(0.03,0.03,0.032)', 'mat("plastic_dark_grey", color=(0.12,0.12,0.125)')
part("body_battery_contacts", f"box(1.6, 0.5, 0.9, at=[(-48.5,26.6,{ZB0 + 2.4:.2f}),(-45.8,26.6,{ZB0 + 2.4:.2f}),(-43.1,26.6,{ZB0 + 2.4:.2f}),(-40.4,26.6,{ZB0 + 2.4:.2f})]) | add(box(11, 0.3, 0.5, at=(-44.5,26.9,{ZB0 + 2.4:.2f})))", "gold", "battery terminal strip")
part("body_memory_card", f"box(2.8, 20.0, 28.0, at=(-28.0,19.0,{ZB0 + 1.75 + 14.0:.2f})) | bevel(all, 0.3)", "plastic", "memory card in its slot beside the battery")
PARTS[-1]["material"] = "plastic_card_blue"
L[-1] = L[-1].replace('mat("plastic_black", color=(0.03,0.03,0.032)', 'mat("plastic_card_blue", color=(0.05,0.09,0.22)')
part("body_covering",
     XY(plan(COV), ZB1 + 0.25, ZT0 - 0.25, holes=[plan(0.8)])
     + f" | cut(cyl(28.2, 6, axis=y, segs=96), at=(0,{YF:.2f},0))"
     + f" | cut(box(72.3, 6, 49.3), at=(18.5,{YB:.2f},-3))",
     "leather", "wrap-around textured covering, 0.65 mm")

# ================================================================== TOP PLATE
SD = (-27.0, 19.0)            # shutter-speed dial
ID = (59.5, 19.0)             # ISO dial
SBN = (-47.0, 13.5)           # shutter release
FN = (-50.5, 29.0)            # top function button
VF = (54.0, 35.4)             # viewfinder axis (x, z)
RF = (-14.0, 35.4)            # rangefinder window
IL = (27.0, 35.4)             # illumination window
TW = (-40.0, 29.5, 39.0)      # thumb wheel
SHOE_Y0, SHOE_Y1 = 9.0, 29.0

eng_top = Eng()
eng_top.add(txt("HALDEN R1", 2.7, 0.14), " | rot(0,0,180)", POST_TOP(33, 16.6, ZT2))
eng_top.add(txt("MADE IN NOWHERE", 1.0, 0.12), " | rot(0,0,180)", POST_TOP(33, 21.6, ZT2))
eng_top.add(txt("OFF", 1.25), " | rot(0,0,180)", POST_TOP(-42.6, 24.0, ZT2))
eng_top.add(txt("ON", 1.25), " | rot(0,0,180)", POST_TOP(-51.6, 24.0, ZT2))
eng_top.add(lambda d: f"box(2.0,0.4,{d:.3f},z0=0)", "", POST_TOP(SD[0] + 13.4, SD[1], ZT2))      # shutter index
eng_top.add(lambda d: f"box(2.0,0.4,{d:.3f},z0=0)", "", POST_TOP(ID[0] - 11.8, ID[1], ZT2))      # ISO index
eng_top.add(lambda d: f"cyl(1.05, {d:.3f}, segs=32, z0=0) | cut(cyl(0.82, 3, segs=32)) | add(box(4.0, 0.23, {d:.3f}, z0=0))", "", POST_TOP(24.0, SENSOR_Y, ZT2))   # focal-plane mark
eng_front = Eng()
eng_front.add(txt("HALDEN", 2.9, 0.16), "", POST_FRONT(5.5, YF, 35.4))

helper("_top_skirt", XY(plan(0), ZT0, ZT1) + " | bevel(top_rim, 0.55, segs=2) | bevel(bottom_rim, 0.25)")
helper("_top_deck", XY(plan(1.6), ZT1 - 0.6, ZT2) + " | bevel(top_rim, 0.8, segs=3)")
part("top_plate",
     "_top_skirt | add(_top_deck)"
     + f" | cut(box(15.0, 26, 9.0), at=({VF[0]},{YF - 1 + 13:.2f},{VF[1]}))"                 # VF tunnel
     + f" | cut(cyl(5.3, 12, axis=y, segs=48), at=({VF[0]},{YB - 5:.2f},{VF[1]}))"           # eyepiece bore
     + f" | cut(cyl(3.5, 9, axis=y, segs=40), at=({RF[0]},{YF + 3.5:.2f},{RF[1]}))"          # RF pocket
     + f" | cut(box(10.5, 6, 5.7), at=({IL[0]},{YF + 2:.2f},{IL[1]}))"                       # illum pocket
     + f" | cut(cyl(11.5, 0.7, segs=72), at=({SD[0]},{SD[1]},{ZT2}))"                        # dial seats
     + f" | cut(cyl(10.0, 0.7, segs=72), at=({ID[0]},{ID[1]},{ZT2}))"
     + f" | cut(cyl(7.45, 0.7, segs=64), at=({SBN[0]},{SBN[1]},{ZT2}))"
     + f" | cut(cyl(2.85, 0.7, segs=32), at=({FN[0]},{FN[1]},{ZT2}))"
     + f" | cut(cyl(8.5, 3.9, segs=64), at=({TW[0]},{TW[1]},{TW[2]}))"                       # thumb-wheel slot
     + f" | cut(cyl(0.38, 3, segs=12), at=[(14.6,8.2,{ZT2}),(16.3,8.2,{ZT2}),(18.0,8.2,{ZT2})])"         # microphone ports
     + eng_top.cut() + eng_front.cut(),
     "chrome", "one-piece milled top plate: skirt + inset deck, window and dial seats")
part("top_engraving_fill", eng_top.fill(), "pb", "paint in the deck engravings")
part("top_front_engraving_fill", eng_front.fill(), "pb", "paint in front HALDEN engraving")

# ---- viewfinder optics
vfo = rr(VF[0] - 8.15, VF[1] - 5.25, VF[0] + 8.15, VF[1] + 5.25, 1.6, 5)
vfi = rr(VF[0] - 7.0, VF[1] - 4.1, VF[0] + 7.0, VF[1] + 4.1, 0.7, 4)
part("top_vf_bezel", XZ(vfo, YF - 0.7, YF + 1.6, holes=[vfi], bev=" | bevel(top_rim, 0.3)"), "anod", "viewfinder window frame")
part("glass_vf_window", XZ(rr(VF[0] - 6.95, VF[1] - 4.05, VF[0] + 6.95, VF[1] + 4.05, 0.65, 4), YF - 0.2, YF + 1.0), "g_opt", "viewfinder front window")
part("body_vf_tunnel",
     XZ(rr(VF[0] - 7.45, VF[1] - 4.45, VF[0] + 7.45, VF[1] + 4.45, 0.2, 2), YF + 1.6, 27.4,
        holes=[rr(VF[0] - 6.6, VF[1] - 3.7, VF[0] + 6.6, VF[1] + 3.7, 0.2, 2)]),
     "matte", "blackened viewfinder tunnel")
part("glass_vf_prism", f"box(11.6, 9.0, 6.4, at=({VF[0]},14.5,{VF[1]})) | bevel(all, 0.25)", "g_opt", "beam-splitter block in the viewfinder path")
part("body_vf_field_mask",
     XZ(rr(VF[0] - 6.7, VF[1] - 3.8, VF[0] + 6.7, VF[1] + 3.8, 0.2, 2), 21.0, 21.6,
        holes=[rr(VF[0] - 4.6, VF[1] - 3.1, VF[0] + 4.6, VF[1] + 3.1, 0.4, 3)]),
     "matte", "field stop behind the prism")
part("rear_eyepiece_bezel",
     revY([(5.0, YB - 2.0), (5.9, YB - 2.0), (5.9, YB + 0.25), (6.3, YB + 0.25), (6.3, YB + 1.9), (5.95, YB + 2.25), (5.65, YB + 2.25), (5.0, YB + 1.6)], 64, bore=[(5.0, YB - 3, YB + 3)])
     + f" | move({VF[0]},0,{VF[1]})"
     + f" | cut(cyl(0.3, 1.2, axis=y, segs=8), at={A3([(VF[0] + 6.34 * math.cos(2 * math.pi * i / 48), YB + 1.1, VF[1] + 6.34 * math.sin(2 * math.pi * i / 48)) for i in range(48)])})",
     "anod", "eyepiece ring, finely fluted")
part("glass_eyepiece",
     revY([(0, YB + 0.05), (4.96, YB + 0.3), (4.96, YB + 1.1), (3.6, YB + 1.32), (2.0, YB + 1.45), (0, YB + 1.5)], 48) + f" | move({VF[0]},0,{VF[1]})",
     "g_opt", "eyepiece lens")

# ---- rangefinder + illumination windows
part("top_rf_bezel", revY([(3.1, YF - 0.6), (4.3, YF - 0.6), (4.7, YF - 0.2), (4.7, YF + 1.2), (3.1, YF + 1.2)], 48, bore=[(3.1, YF - 2, YF + 3)]) + f" | move({RF[0]},0,{RF[1]})", "anod", "rangefinder window ring")
part("glass_rf_window", f"cyl(3.06, 1.0, axis=y, segs=48, at=({RF[0]},{YF + 0.3:.2f},{RF[1]}))", "g_opt", "rangefinder window")
part("body_rf_pocket",
     f"cyl(3.45, 6.2, axis=y, segs=40, at=({RF[0]},{YF + 4.3:.2f},{RF[1]})) | cut(cyl(2.9, 6.0, axis=y, segs=40), at=({RF[0]},{YF + 3.8:.2f},{RF[1]}))",
     "matte", "dark well behind the rangefinder window")
ilo = rr(IL[0] - 6.1, IL[1] - 3.7, IL[0] + 6.1, IL[1] + 3.7, 1.1, 4)
ili = rr(IL[0] - 5.2, IL[1] - 2.8, IL[0] + 5.2, IL[1] + 2.8, 0.5, 3)
part("top_illum_bezel", XZ(ilo, YF - 0.5, YF + 1.3, holes=[ili], bev=" | bevel(top_rim, 0.25)"), "anod", "frame-line illumination window frame")
part("glass_illum_window", XZ(rr(IL[0] - 5.15, IL[1] - 2.75, IL[0] + 5.15, IL[1] + 2.75, 0.45, 3), YF - 0.1, YF + 0.9), "g_frost", "frosted frame-line illumination window")
part("body_illum_diffuser", f"box(10.3, 2.6, 5.5, at=({IL[0]},{YF + 2.35:.2f},{IL[1]}))", "diffuser", "light-gathering block behind the frosted window")

# ---- shutter-speed dial
DZ = ZT2 - 0.3
SPEEDS = ["A", "4K", "2K", "1K", "500", "250", "125", "60", "30", "15", "8", "4", "2", "1", "B"]
eng_sd = Eng(0.2)
for k, s in enumerate(SPEEDS):
    ang = -24.0 * k
    eng_sd.add(txt(s, 1.3 if len(s) < 3 else 1.1, 0.02), f" | move(0,8.25,0) | rot(0,0,{ang - 90:.1f})", POST_TOP(SD[0], SD[1], DZ + 6.1))
part("dial_shutter",
     revZ([(0, 0), (10.5, 0), (10.5, 0.9), (11.0, 1.2), (11.0, 5.6), (10.5, 6.1), (0, 6.1)], 96)
     + f" | cut(cyl(0.34, 4.0, segs=8), at={A3(ring(0, 0, 3.4, 11.1, 80))})"
     + f" | cut(pipe(6.3, 5.95, 0.4), at=(0,0,6.1))"
     + f" | move({SD[0]},{SD[1]},{DZ})" + eng_sd.cut(),
     "chrome", "shutter-speed dial, straight-knurled rim, engraved speeds")
part("dial_shutter_numerals", eng_sd.fill(), "pb", "paint fill of the speed numerals")
part("dial_shutter_lock", revZ([(0, 0), (2.7, 0), (2.7, 0.9), (2.3, 1.3), (0, 1.3)], 40) + f" | cut(sphere(6), at=(0,0,7.05)) | move({SD[0]},{SD[1]},{DZ + 5.9})", "chrome_hi", "dial lock button")

# ---- ISO dial
ISOS = ["A", "100", "200", "400", "800", "1600", "3200", "6400", "12K", "25K", "50K"]
eng_id = Eng(0.2)
for k, s in enumerate(ISOS):
    ang = 180.0 - 30.0 * k
    eng_id.add(txt(s, 1.15 if len(s) < 3 else (1.0 if len(s) < 4 else 0.88), 0.02), f" | move(0,7.0,0) | rot(0,0,{ang - 90:.1f})", POST_TOP(ID[0], ID[1], DZ + 3.9))
eng_ic = Eng(0.2)
eng_ic.add(txt("ISO", 1.5), " | rot(0,0,180)", POST_TOP(ID[0], ID[1], DZ + 4.7))
part("dial_iso",
     revZ([(0, 0), (9.1, 0), (9.1, 0.7), (9.5, 1.0), (9.5, 3.4), (9.0, 3.9), (0, 3.9)], 96)
     + f" | cut(cyl(0.32, 2.2, segs=8), at={A3(ring(0, 0, 2.25, 9.6, 72))})"
     + f" | move({ID[0]},{ID[1]},{DZ})" + eng_id.cut(),
     "chrome", "ISO dial, low profile")
part("dial_iso_numerals", eng_id.fill(), "pb", "paint fill of ISO values")
part("dial_iso_cap",
     revZ([(0, 0), (3.9, 0), (3.9, 0.5), (3.6, 0.8), (0, 0.8)], 48) + f" | move({ID[0]},{ID[1]},{DZ + 3.9})" + eng_ic.cut(),
     "chrome_hi", "ISO dial centre cap")
part("dial_iso_cap_fill", eng_ic.fill(), "pb", "ISO legend paint")

# ---- shutter release + power collar
ta = math.radians(-118)
da = math.atan2(24.0 - SBN[1], -42.6 - SBN[0])
eng_pc = Eng(0.2)
eng_pc.add(disc(0.5), "", POST_TOP(SBN[0] + 5.9 * math.cos(da), SBN[1] + 5.9 * math.sin(da), DZ + 3.1))
part("top_power_collar",
     revZ([(0, 0), (6.6, 0), (7.0, 0.4), (7.0, 2.6), (6.5, 3.1), (5.3, 3.1), (5.3, 3.6), (4.95, 3.9), (0, 3.9)], 72)
     + f" | cut(cyl(0.3, 1.9, segs=8), at={A3(ring(0, 0, 1.5, 7.08, 52))})"
     + f" | add(box(4.6, 3.0, 2.1, at=(7.4,0,1.35)) | bevel(vertical, 0.9, segs=2) | rot(0,0,{math.degrees(ta):.1f}))"
     + f" | move({SBN[0]},{SBN[1]},{DZ})" + eng_pc.cut(),
     "chrome", "power switch collar around the release, with finger tab")
part("top_power_collar_dot", eng_pc.fill(), "pb", "collar index dot")
part("top_shutter_button",
     revZ([(0, 0), (4.3, 0), (4.3, 3.9), (3.9, 4.3), (0, 4.3)], 56)
     + " | cut(sphere(9.0), at=(0,0,12.75))"
     + " | cut(cyl(1.5, 5.0, segs=24), at=(0,0,4.0))"
     + f" | cut(cyl(1.8, 0.32, segs=24), at=[(0,0,2.2),(0,0,2.85),(0,0,3.5)])"
     + f" | move({SBN[0]},{SBN[1]},{DZ + 1.2})",
     "chrome_hi", "threaded soft-release shutter button")
part("top_fn_button", revZ([(0, 0), (2.4, 0), (2.4, 1.1), (2.0, 1.5), (0, 1.5)], 36) + f" | move({FN[0]},{FN[1]},{ZT2 - 0.5})", "chrome", "top function button")

# ---- hot shoe
SZ = ZT2 - 0.25
shoe = [(-10.6, 0), (10.6, 0), (10.6, 3.5), (10.2, 3.9), (6.3, 3.9), (6.3, 3.0), (9.35, 3.0), (9.35, 1.0),
        (-9.35, 1.0), (-9.35, 3.0), (-6.3, 3.0), (-6.3, 3.9), (-10.2, 3.9), (-10.6, 3.5)]
part("top_hotshoe_rails",
     XZ(shoe, SHOE_Y0, SHOE_Y1, bev=" | bevel(top_rim, 0.25) | bevel(bottom_rim, 0.25)") + f" | add(box(18.9, 1.5, 2.0, at=(0,{SHOE_Y0 + 0.75},2.0)))" + f" | move(0,0,{SZ})",
     "chrome", "accessory shoe: floor, rails and front stop in one piece")
part("top_hotshoe_spring",
     f"box(18.3, 17.0, 0.28, at=(0,{SHOE_Y0 + 10.6},{SZ + 1.14}))"
     + f" | cut(box(0.7, 12.5, 2), at=[(-5.2,{SHOE_Y0 + 11.5},{SZ + 1.1}),(5.2,{SHOE_Y0 + 11.5},{SZ + 1.1})])"
     + f" | cut(cyl(2.6, 2, segs=32), at=(0,{SHOE_Y0 + 10.0},{SZ + 1.1}))",
     "spring", "shoe spring plate with relief slits")
part("top_hotshoe_insulator", f"pipe(2.5, 1.3, 0.5) | move(0,{SHOE_Y0 + 10.0},{SZ + 1.05})", "plastic", "contact insulator")
part("top_hotshoe_contact", revZ([(0, 0), (1.35, 0), (1.35, 0.45), (1.1, 0.6), (0, 0.6)], 28) + f" | move(0,{SHOE_Y0 + 10.0},{SZ + 0.85})", "gold", "centre sync contact")
helper("_scr_s", "cyl(1.0, 0.5, segs=20, z0=0) | cut(box(2.4, 0.3, 0.5), at=(0,0,0.5))")
for i, (sx, sy, a) in enumerate([(-3.3, 3.6, 20), (3.3, 3.6, 75), (-3.3, 17.6, 130), (3.3, 17.6, 5)]):
    part(f"top_hotshoe_screw_{i + 1}", f"_scr_s | rot(0,0,{a}) | move({sx},{SHOE_Y0 + sy},{SZ + 1.25})", "steel", "shoe screw")

# ================================================================== BOTTOM PLATE
DOOR = (-57.0, 8.5, -21.0, 29.5)
LATCH = (-28.5, 19.0)
TRI = (0.0, 19.0)
BSCR = [(66.5, 9.0, 30), (66.5, 29.0, 100), (-12.5, 7.0, 65), (-12.5, 31.0, 150)]
eng_bot = Eng()
eng_bot.add(txt("HALDEN R1", 2.2, 0.14), "", POST_BOT(38, 13.0, ZB0))
eng_bot.add(txt("No. 0004217", 1.5, 0.1), "", POST_BOT(38, 18.4, ZB0))
eng_bot.add(txt("MADE IN NOWHERE", 1.0, 0.12), "", POST_BOT(38, 23.0, ZB0))
part("bottom_plate",
     XY(plan(0), ZB0, ZB1) + " | bevel(bottom_rim, 0.9, segs=3) | bevel(top_rim, 0.25)"
     + f" | cut({XY(rr(*DOOR, 3.2, 5), ZB0 - 1, ZB0 + 1.5)})"
     + f" | cut(box(20.4, 17.4, 12), at=(-44.5,19.0,{ZB0})) | cut(box(3.8, 21.0, 12), at=(-28.0,19.0,{ZB0}))"
     + f" | cut(cyl(5.75, 0.8, segs=48), at=({TRI[0]},{TRI[1]},{ZB0}))"
     + f" | cut(cyl(1.75, 0.9, segs=24), at={A3([(x, y, ZB0) for x, y, _ in BSCR])})"
     + eng_bot.cut(),
     "chrome", "bottom plate with battery-door recess")
part("bottom_engraving_fill", eng_bot.fill(), "pb", "paint in serial / legend engraving")
eng_door = Eng()
eng_door.add(txt("OPEN", 1.2), "", POST_BOT(-44, 12.2, ZB0 + 0.05))
tri = [(-1.6, -0.9), (1.6, 0), (-1.6, 0.9)]
eng_door.add(poly(tri), "", POST_BOT(-36.8, 12.2, ZB0 + 0.05))
part("bottom_battery_door",
     XY(rr(DOOR[0] + 0.2, DOOR[1] + 0.2, DOOR[2] - 0.2, DOOR[3] - 0.2, 3.0, 5), ZB0 + 0.05, ZB0 + 1.6) + " | bevel(bottom_rim, 0.25)"
     + f" | cut(cyl(4.6, 1.8, segs=48), at=({LATCH[0]},{LATCH[1]},{ZB0}))"
     + f" | cut(box(0.5, 0.5, 30) | rot(0,0,0) | rot(90,0,0), at=({DOOR[0] + 3.2},{(DOOR[1] + DOOR[3]) / 2},{ZB0 + 0.05}))"
     + eng_door.cut(),
     "chrome", "battery / card door, flush in the bottom plate")
part("bottom_door_fill", eng_door.fill(), "pb", "OPEN legend paint")
part("bottom_door_latch",
     revZ([(0, 0), (4.4, 0), (4.4, 0.5), (4.15, 0.75), (0, 0.75)][::-1], 48) + " | rot(180,0,0)"
     + " | add(" + XY(rr(-4.0, -1.25, 4.0, 1.25, 1.24, 5), -1.55, -0.5) + " | bevel(bottom_rim, 0.3))"
     + " | cut(box(0.35, 4, 0.5), at=[(-2.8,0,-1.55),(-2.0,0,-1.55),(-1.2,0,-1.55),(1.2,0,-1.55),(2.0,0,-1.55),(2.8,0,-1.55)])"
     + f" | rot(0,0,35) | move({LATCH[0]},{LATCH[1]},{ZB0 + 1.6})",
     "chrome_hi", "battery door latch lever")
part("bottom_tripod_bush",
     f"pipe(5.6, 2.75, 5.0) | move({TRI[0]},{TRI[1]},{ZB0 + 2.6})"
     + f" | cut(cone(3.6, 2.75, 0.9), at=({TRI[0]},{TRI[1]},{ZB0 + 0.5}))"
     + f" | cut(cyl(3.18, 0.6, segs=32), at={A3([(TRI[0], TRI[1], ZB0 + 1.5 + 1.27 * i) for i in range(3)])})",
     "steel", "1/4 in tripod bush with thread relief rings")
part("bottom_tripod_floor", f"cyl(3.2, 0.6, segs=32, at=({TRI[0]},{TRI[1]},{ZB0 + 5.2}))", "matte", "blind end of tripod socket")
helper("_scr_b", "cyl(1.6, 0.8, segs=24, z0=0) | cut(box(3.6, 0.42, 0.6), at=(0,0,0))")
for i, (sx, sy, a) in enumerate(BSCR):
    part(f"bottom_screw_{i + 1}", f"_scr_b | rot(0,0,{a}) | move({sx},{sy},{ZB0 + 0.12})", "steel", "bottom plate screw")

# ================================================================== MOUNT
MSCR = [30, 90, 150, 210, 270, 330]
LP = math.radians(196)
BAY = [(52, 96), (140, 186), (232, 272), (318, 362)]          # 4 unequal bayonet cut-outs (deg)
eng_mt = Eng(0.25)
ia = math.radians(135)   # matches the lens index bead (135 deg from +X toward +Z)
eng_mt.add(disc(0.85), "", POST_FRONT(24.6 * math.cos(ia), 0, 24.6 * math.sin(ia)))
part("mount_ring",
     revY([(22.0, 0.3), (22.3, 0.0), (26.5, 0.0), (27.0, 0.5), (27.0, 3.1), (23.6, 3.1)], 96, bore=[(22.0, -1, 1.35), (23.6, 1.35, 4)])
     + "".join(f" | cut({XZ(sector(21.0, 24.1, a0, a1, 16), -1, 1.7)})" for a0, a1 in BAY)
     + f" | cut(cyl(1.17, 0.7, axis=y, segs=20), at={A3([(25.55 * math.cos(math.radians(a)), 0, 25.55 * math.sin(math.radians(a))) for a in MSCR])})"
     + f" | cut(cyl(1.12, 3, axis=y, segs=20), at=({24.7 * math.cos(LP):.3f},0,{24.7 * math.sin(LP):.3f}))"
     + eng_mt.cut(),
     "steel", "stainless bayonet ring, flange face at y=0, OD 54 / throat 44, four cut-outs")
part("mount_index_dot", eng_mt.fill(), "pw", "white lens-alignment dot")
helper("_scr_m", "cyl(1.05, 0.6, axis=y, segs=20, at=(0,0.3,0)) | cut(box(2.6, 0.5, 0.3), at=(0,0,0))")
for i, a in enumerate(MSCR):
    x, z = 25.55 * math.cos(math.radians(a)), 25.55 * math.sin(math.radians(a))
    part(f"mount_screw_{i + 1}", f"_scr_m | rot(0,{37 * i + 11},0) | move({x:.3f},0.12,{z:.3f})", "steel", "mount ring screw")
part("mount_lock_pin", f"cyl(0.95, 2.4, axis=y, segs=20, at=({24.7 * math.cos(LP):.3f},1.3,{24.7 * math.sin(LP):.3f})) | bevel(all, 0.15)", "chrome_hi", "lens locking pin, flush with the flange")
part("mount_base_flange",
     revY([(23.6, 1.7), (27.5, 1.7), (28.0, 2.2), (28.0, 3.6), (23.6, 3.6)], 96, bore=[(23.6, 0, 5)]),
     "anod", "black seating flange between ring and covering")
part("mount_spring_ring",
     f"cyl(23.45, 0.3, axis=y, segs=96, at=(0,3.45,0)) | cut(cyl(22.15, 2, axis=y, segs=96), at=(0,3.45,0))"
     + f" | cut(box(1.2, 2, 1.6), at=[(0,3.45,23.6),(0,3.45,-23.6)]) | cut(box(1.6, 2, 1.2), at=[(23.6,3.45,0),(-23.6,3.45,0)])",
     "spring", "bayonet spring ring behind the flange")
RB = (-33.6, -12.5)
part("mount_release_collar", revY([(3.65, 1.1), (4.7, 1.1), (5.1, 1.5), (5.1, 3.2), (3.65, 3.2)], 48, bore=[(3.65, 0, 5)]) + f" | move({RB[0]},0,{RB[1]})", "anod", "lens release guard ring")
part("mount_release_button",
     revY([(0, 0.7), (3.1, 0.7), (3.5, 1.1), (3.5, 3.4), (0, 3.4)], 40) + f" | move({RB[0]},0,{RB[1]})"
     + f" | cut(sphere(7.0) , at=({RB[0]},{0.7 - 6.55:.2f},{RB[1]}))",
     "chrome_hi", "lens release button")

# ================================================================== THROAT / SHUTTER / SENSOR
part("body_light_box",
     f"cyl(21.65, 11.4, axis=y, segs=72, at=(0,9.3,0)) | add(box(41.2, 12.4, 29.2, at=(0,20.8,0)))"
     + f" | cut(cyl(20.45, 11.0, axis=y, segs=72), at=(0,8.7,0))"
     + f" | cut(box({2 * THX - 2.4:.2f}, 14.5, {2 * THZ - 0.2:.2f}), at=(0,21.0,0))"
     + f" | cut(box(4.2, 5.2, 6), at=(0,12.2,21.5))"
     + f" | add(box({2 * THX - 2.4:.2f}, 0.45, 0.55), at={A3([(0, 15.5 + 1.5 * i, s * (THZ - 0.3)) for i in range(5) for s in (1, -1)])})",
     "matte", "matte-black light box with anti-reflection ribs")
part("body_shutter_frame",
     XZ(rr(-THX + 1.3, -THZ + 0.15, THX - 1.3, THZ - 0.15, 0.3, 2), 22.4, 23.3, holes=[rr(-18.3, -12.3, 18.3, 12.3, 0.6, 3)]),
     "anod", "shutter aperture frame")
for i, zc in enumerate([9.3, 3.1, -3.1, -9.3]):
    part(f"body_shutter_blade_{i + 1}",
         f"box(37.6, 0.18, 6.9, at=(0,{23.5 + 0.22 * i:.2f},{zc}))"
         + f" | cut(cyl(0.45, 1, axis=y, segs=12), at=[(-17.6,{23.5 + 0.22 * i:.2f},{zc + 2.3}),(-17.6,{23.5 + 0.22 * i:.2f},{zc - 2.3})])",
         "blade_lt" if i in (1, 2) else "blade_dk", "focal-plane shutter blade (closed position)")
part("glass_sensor_cover", f"box(37.4, 0.6, 25.4, at=(0,{SENSOR_Y - 1.3:.2f},0))", "g_sensor", "sensor cover glass, rear face 1 mm ahead of the sensor")
part("sensor_package",
     f"box(40.8, 2.4, 28.8, at=(0,{SENSOR_Y + 0.35:.2f},0)) | cut(box(37.6, 2, 25.6), at=(0,{SENSOR_Y - 0.98:.2f},0))",
     "ceramic", "ceramic sensor carrier")
part("sensor_die", f"box(36.0, 0.5, 24.0, at=(0,{SENSOR_Y + 0.25:.2f},0))", "silicon", "36 x 24 mm image sensor, active face at y=28")
pads = [(sx * 18.4, SENSOR_Y - 0.02, -11.4 + 0.6 * i) for i in range(39) for sx in (-1, 1)]
part("sensor_bond_pads", f"box(0.5, 0.12, 0.34, at={A3(pads)})", "gold", "wire-bond pad rows either side of the die")
chips = [(-12.0, 9.0, 7.0, 7.0), (6.0, 8.0, 10.0, 8.0), (-9.0, -7.0, 5.0, 4.0), (10.0, -8.5, 6.0, 5.0), (0.0, -2.0, 3.0, 3.0)]
part("sensor_board_chips", " | add(".join(f"box({w}, 0.9, {h}, at=({x},{SENSOR_Y + 3.0:.2f},{z}))" for x, z, w, h in chips) + ")" * (len(chips) - 1), "ceramic", "ICs on the back of the sensor board")
part("sensor_board", f"box(40.8, 1.0, 28.8, at=(0,{SENSOR_Y + 2.1:.2f},0))", "pcb", "sensor board")
part("body_rf_roller", f"cyl(1.9, 3.0, axis=x, segs=28, at=(0,11.8,17.4)) | bevel(all, 0.2)", "steel", "rangefinder cam-follower roller (behind the 9 mm lens clearance)")
part("body_rf_roller_arm",
     f"box(1.6, 2.6, 7.4, at=(-2.4,12.6,20.6)) | add(box(1.6, 2.6, 7.4, at=(2.4,12.6,20.6))) | add(cyl(0.7, 6.6, axis=x, segs=16, at=(0,11.8,17.4)))",
     "brass", "rangefinder roller fork and axle")

# ================================================================== FRONT CONTROLS
LV = (36.8, 9.0)
def capsule(x0, z0, r0, x1, z1, r1, n=8):
    ang = math.atan2(z1 - z0, x1 - x0)
    pts = [(x0 + r0 * math.cos(ang + math.pi / 2 + math.pi * i / n), z0 + r0 * math.sin(ang + math.pi / 2 + math.pi * i / n)) for i in range(n + 1)]
    pts += [(x1 + r1 * math.cos(ang - math.pi / 2 + math.pi * i / n), z1 + r1 * math.sin(ang - math.pi / 2 + math.pi * i / n)) for i in range(n + 1)]
    return pts
part("body_selector_lever",
     XZ(capsule(LV[0], LV[1], 3.3, LV[0] + 1.2, LV[1] - 12.5, 1.9), 1.0, 2.2, bev=" | bevel(top_rim, 0.3)")
     + f" | add({XZ(capsule(LV[0] + 0.9, LV[1] - 9.0, 1.5, LV[0] + 1.2, LV[1] - 12.5, 1.5), 0.45, 1.2, bev=" | bevel(top_rim, 0.3)")})",
     "chrome", "frame-line / focus-assist selector lever")
part("body_selector_pivot",
     revY([(0, 0.55), (2.0, 0.55), (2.3, 0.85), (2.3, 2.9), (0, 2.9)], 32) + f" | move({LV[0]},0,{LV[1]})"
     + f" | cut(box(5, 0.5, 0.4) | rot(0,25,0), at=({LV[0]},0.55,{LV[1]}))",
     "chrome_hi", "lever pivot screw")
part("body_selector_boss", revY([(0, 2.1), (4.0, 2.1), (4.4, 2.5), (4.4, 3.2), (0, 3.2)], 40) + f" | move({LV[0]},0,{LV[1]})", "anod", "lever base washer")
FB = (37.5, -13.0)
part("body_front_fn_collar", revY([(2.75, 1.7), (3.5, 1.7), (3.9, 2.1), (3.9, 3.2), (2.75, 3.2)], 40, bore=[(2.75, 0, 5)]) + f" | move({FB[0]},0,{FB[1]})", "chrome", "front function button collar")
part("body_front_fn_button", revY([(0, 1.3), (2.3, 1.3), (2.65, 1.65), (2.65, 3.3), (0, 3.3)], 32) + f" | move({FB[0]},0,{FB[1]})", "anod", "front function button")

yf = YF + COV
fg = [(-54.0, yf + 1.0), (-41.0, yf + 1.0)]
for i in range(25):                                   # smooth raised-cosine ridge, 2.15 mm proud (stays behind the flange plane)
    u = i / 24.0
    fg.append((-41.0 - 13.0 * u, yf - 2.15 * math.sin(math.pi * u ** 0.85) ** 2))
_zb, _zt = ZB1 + 0.25, ZT0 - 0.25
fgp = [(yf + 1.0, _zb), (yf + 1.0, _zt)] + qarc(yf, _zt - 7.0, -2.4, 7.0, 90, 0) + qarc(yf, _zb + 7.0, -2.4, 7.0, 0, -90)
part("body_front_grip", XY(fg, _zb, _zt) + f" | intersect({YZ(fgp, -56, -39)})", "leather", "low finger ridge under the covering")

# ================================================================== STRAP LUGS
LZ, LY = 35.2, 19.0
for nm, xe, sg in (("left", X0, -1), ("right", X1, 1)):
    part(f"strap_lug_{nm}",
         f"cyl(1.75, 4.4, axis=x, segs=24, at=({xe + sg * 0.8},{LY},{LZ}))"
         + f" | add(torus(3.3, 1.05) | rot(90,0,0) | move({xe + sg * 5.2},{LY},{LZ}))",
         "steel", "strap lug post and eyelet")
    part(f"strap_lug_plate_{nm}",
         f"cyl(4.6, 0.7, axis=x, segs=40, at=({xe + sg * 0.3},{LY},{LZ})) | bevel(all, 0.2) | cut(cyl(1.8, 2, axis=x, segs=24), at=({xe + sg * 0.3},{LY},{LZ}))",
         "anod", "anti-scuff washer under the lug")

# ================================================================== REAR
LC = (18.5, -3.0)             # LCD centre (x, z)
lo = rr(LC[0] - 36.0, LC[1] - 24.5, LC[0] + 36.0, LC[1] + 24.5, 3.2, 6)
li = rr(LC[0] - 34.6, LC[1] - 23.1, LC[0] + 34.6, LC[1] + 23.1, 2.0, 5)
part("rear_lcd_bezel", XZ(lo, YB - 1.6, YB + 0.45, holes=[li], bev=" | bevel(bottom_rim, 0.3)"), "anod", "LCD frame, 0.45 mm proud")
part("glass_lcd", XZ(rr(LC[0] - 34.55, LC[1] - 23.05, LC[0] + 34.55, LC[1] + 23.05, 1.95, 5), YB - 0.55, YB + 0.3), "g_lcd", "LCD cover glass")
part("rear_lcd_panel", XZ(rr(LC[0] - 35.2, LC[1] - 23.7, LC[0] + 35.2, LC[1] + 23.7, 2.0, 4), YB - 1.6, YB - 0.65), "lcd", "3.0 in display panel, 0.1 mm air gap under the glass")
part("rear_lcd_active",
     XZ(rr(LC[0] - 31.7, LC[1] - 21.15, LC[0] + 31.7, LC[1] + 21.15, 0.3, 2), YB - 0.66, YB - 0.62),
     "lcd", "active area 63.4 x 42.3 mm (3 in, 3:2)")
PARTS[-1]["material"] = "lcd_screen_active"
L[-1] = L[-1].replace('mat("lcd_panel", color=(0.008,0.008,0.012)', 'mat("lcd_screen_active", color=(0.02,0.022,0.03)')

BX = 62.0
BTN = [("play", "PLAY", 13.0), ("lv", "LV", 0.0), ("menu", "MENU", -13.0)]
eng_btn = Eng(0.15)
for nm, lab, z in BTN:
    e = Eng(0.15)
    e.add(txt(lab, 1.2 if len(lab) < 4 else 0.95, 0.04), "", POST_REAR(BX, YB + 1.25, z))
    part(f"rear_button_{nm}",
         revY([(0, YB - 1.0), (3.3, YB - 1.0), (3.3, YB + 0.85), (2.9, YB + 1.25), (0, YB + 1.25)][::-1], 36) + f" | move({BX},0,{z})" + e.cut(),
         "anod", f"rear {lab} button")
    part(f"rear_button_{nm}_legend", e.fill(), "pw", "button legend paint")
    part(f"rear_button_{nm}_collar", revY([(3.42, YB - 0.6), (4.2, YB - 0.6), (4.2, YB + 0.25), (3.95, YB + 0.5), (3.42, YB + 0.5)], 36, bore=[(3.42, YB - 2, YB + 2)]) + f" | move({BX},0,{z})", "chrome", "button trim ring")

DP = (-37.5, -11.0)
eng_dp = Eng(0.18)
for k in range(4):
    eng_dp.add(poly([(-1.0, 6.0), (1.0, 6.0), (0, 7.5)]), f" | rot(0,0,{90 * k})", POST_REAR(DP[0], YB + 1.2, DP[1]))
part("rear_dpad_ring",
     revY([(4.25, YB - 1.0), (9.6, YB - 1.0), (9.6, YB + 0.8), (9.2, YB + 1.2), (4.25, YB + 1.2)], 64, bore=[(4.25, YB - 2, YB + 3)]) + f" | move({DP[0]},0,{DP[1]})" + eng_dp.cut(),
     "anod", "four-way pad")
part("rear_dpad_arrows", eng_dp.fill(), "pw", "direction arrows paint")
part("rear_dpad_center",
     revY([(0, YB - 1.0), (4.05, YB - 1.0), (4.05, YB + 1.2), (3.6, YB + 1.65), (0, YB + 1.65)][::-1], 40) + f" | move({DP[0]},0,{DP[1]})",
     "chrome", "pad centre button")
part("rear_dpad_collar", revY([(9.75, YB - 0.6), (10.6, YB - 0.6), (10.6, YB + 0.2), (10.3, YB + 0.5), (9.75, YB + 0.5)], 64, bore=[(9.75, YB - 2, YB + 2)]) + f" | move({DP[0]},0,{DP[1]})", "chrome", "pad trim ring")
part("rear_status_led", revY([(0, YB - 0.8), (1.0, YB - 0.8), (1.0, YB + 0.1), (0.7, YB + 0.3), (0, YB + 0.35)][::-1], 20) + " | move(-21.5,0,25.0)", "led", "status LED")
# thumb rest: swelling that rises toward the screen side and falls off in a hooked ledge
yb = YB - COV
tr = [(-54.0, yb - 1.0)]
for i in range(19):                                   # long convex rise toward the screen side
    u = i / 18.0
    tr.append((-54.0 + 21.5 * u, yb + 3.75 * math.sin(math.pi / 2 * u) ** 1.6))
for i in range(1, 9):                                 # short rounded fall-off = thumb ledge
    v = i / 8.0
    tr.append((-32.5 + 4.1 * math.sin(math.pi / 2 * v), yb + 3.75 * math.cos(math.pi / 2 * v) ** 0.8))
tr.append((-28.4, yb - 1.0))
part("rear_thumb_rest", XY(tr, 3.0, ZT0 - 0.25) + f" | intersect({YZ([(yb - 1.0, _zt), (yb - 1.0, 3.0)] + qarc(yb, 11.0, 4.0, 8.0, -90, 0) + [(yb + 4.0, _zt)], -56, -26)})", "leather", "sculpted thumb rest under the covering")
part("rear_thumb_wheel",
     revZ([(0, -1.6), (7.6, -1.6), (8.0, -1.2), (8.0, 1.2), (7.6, 1.6), (0, 1.6)], 72)
     + f" | cut(cyl(0.33, 4, segs=8), at={A3(ring(0, 0, 0, 8.08, 64))})"
     + f" | move({TW[0]},{TW[1]},{TW[2]})",
     "chrome", "rear thumb wheel, knurled, let into the top plate")

# ================================================================== write / build
EXPLODE = {
    "note": "offsets in mm in model coords (Z up, lens toward -Y); apply per node name prefix, most specific prefix wins",
    "prefix_offsets_mm": {
        "top_": [0, 0, 34], "dial_": [0, 0, 52], "top_hotshoe": [0, 0, 46], "top_shutter_button": [0, 0, 56], "top_power": [0, 0, 46],
        "top_vf_bezel": [0, -22, 34], "top_rf_bezel": [0, -22, 34], "top_illum_bezel": [0, -22, 34],
        "glass_vf_window": [0, -30, 34], "glass_rf_window": [0, -30, 34], "glass_illum_window": [0, -30, 34],
        "glass_vf_prism": [0, 0, 60], "glass_eyepiece": [0, 34, 34], "rear_eyepiece_bezel": [0, 26, 34],
        "body_vf": [0, 0, 48], "body_rf_pocket": [0, -10, 34], "body_illum_diffuser": [0, -12, 34],
        "bottom_": [0, 0, -30], "bottom_battery_door": [0, 0, -42], "bottom_door": [0, 0, -48], "bottom_screw": [0, 0, -40],
        "mount_ring": [0, -46, 0], "mount_screw": [0, -58, 0], "mount_index_dot": [0, -46, 0], "mount_base_flange": [0, -34, 0],
        "mount_spring_ring": [0, -24, 0], "mount_release": [0, -30, 0],
        "body_covering": [0, 0, 0], "body_chassis": [0, 0, 0],
        "body_light_box": [0, -14, 0], "body_battery": [0, 0, -62], "body_memory_card": [0, 0, -58], "body_rf_roller": [0, -14, 0], "body_shutter": [0, 60, 0],
        "glass_sensor_cover": [0, 72, 0], "sensor_": [0, 84, 0],
        "body_selector": [0, -20, 0], "body_front_fn": [0, -20, 0],
        "rear_": [0, 110, 0], "glass_lcd": [0, 122, 0], "rear_lcd_panel": [0, 102, 0], "rear_lcd_active": [0, 102, 0],
        "rear_thumb_wheel": [0, 20, 34], "rear_thumb_rest": [0, 0, 0], "body_front_grip": [0, 0, 0], "body_battery_contacts": [0, 0, 0], "strap_lug_left": [-16, 0, 34], "strap_lug_plate_left": [-10, 0, 34],
        "strap_lug_right": [16, 0, 34], "strap_lug_plate_right": [10, 0, 34],
    },
}
def main():
    if os.environ.get("EXPLODE"):       # debug/reference: write an exploded copy using the manifest's explode hints
        k = float(os.environ["EXPLODE"]); po = EXPLODE["prefix_offsets_mm"]; names = {p["node"] for p in PARTS}; out = []
        for l in L:
            n = l.split(" = ")[0]
            if n in names:
                pre = max((q for q in po if n.startswith(q)), key=len, default=None)
                if pre: l += " | move(%.2f,%.2f,%.2f)" % tuple(k * c for c in po[pre])
            out.append(l)
        open(os.environ.get("VIEWOUT", "/tmp/cbt/explode.sculta"), "w").write("\n".join(out) + "\n")
        return
    if os.environ.get("VIEWROT"):       # debug: write a rotated copy (e.g. VIEWROT=0,180,0 so Sculta's top view shows the bottom plate)
        names = {p["node"] for p in PARTS}
        open(os.environ.get("VIEWOUT", "/tmp/cbt/rot.sculta"), "w").write(
            "\n".join(l + f" | rot({os.environ['VIEWROT']})" if (l.split(" = ")[0] in names) else l for l in L) + "\n")
        return
    sc = os.path.join(HERE, "camera_body.sculta")
    open(sc, "w").write("\n".join(L) + "\n")
    glb = os.path.join(HERE, "camera_body.glb")
    r = subprocess.run(S + ["eval", "--scene", "--critique", "--out", glb, sc], capture_output=True, text=True)
    open(os.path.join(HERE, "build.log"), "w").write(r.stdout + r.stderr)
    bad = [l for l in r.stdout.splitlines() if l.startswith("- ") and ("WT=ok" not in l or "NM=0" not in l)]
    print(r.stdout.splitlines()[0] if r.stdout else r.stderr[:2000])
    if r.returncode != 0 or not r.stdout.startswith("OK"): print(r.stderr[:3000]); print(r.stdout[:3000])
    for b in bad: print("NOT WATERTIGHT:", b[:160])
    man = {"name": "camera_body", "title": "HALDEN R1 rangefinder body (original design)", "units": "m", "up": "Z",
           "files": ["camera_body.glb"], "modeling_units": "mm",
           "interface": {"lens_axis": "Y through x=0,z=0, lens toward -Y", "flange_plane_y_mm": 0.0, "mount_ring_od_mm": 54.0,
                         "throat_id_mm": 44.0, "sensor_plane_y_mm": SENSOR_Y, "sensor_mm": [36, 24],
                         "clear_volume": "r<20 mm for 0<y<9 mm is empty"},
           "bbox_mm": [[X0 - 9.6, 0.0, ZB0], [X1 + 9.6, YB + 3.6, ZT2 + 6.0]],
           "parts": PARTS, "explode_hints": EXPLODE}
    v = subprocess.run([sys.executable, os.path.join(HERE, "validate.py")], capture_output=True, text=True)
    print(v.stdout.strip().splitlines()[-1] if v.stdout.strip() else v.stderr[-800:])
    try:
        st = json.load(open(os.path.join(HERE, "stats.json")))
        man["bbox_mm"] = st["bbox_mm"]; man["stats"] = {"nodes": st["nodes"], "triangles": st["triangles"]}
    except Exception as e: print("no stats", e)
    man["previews"] = ["preview_front.png", "preview_back.png", "preview_top.png", "preview_iso.png"]
    json.dump(man, open(os.path.join(HERE, "manifest.json"), "w"), indent=1)
    print("parts:", len(PARTS))
if __name__ == "__main__":
    main()
