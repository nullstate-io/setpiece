import math
def rrect(w, b, t, rb=0.10, rt=0.22, tuck=0.06, n=6):
    """Car cross-section (x=width, y=height): rounded, tumblehome top."""
    hw = w/2; pts=[]
    # bottom right corner -> top right -> top left -> bottom left (CCW)
    cx, cy = hw-rb, b+rb
    for i in range(n+1):
        a = -math.pi/2 + (math.pi/2)*i/n
        pts.append((cx+rb*math.cos(a), cy+rb*math.sin(a)))
    cx, cy = hw-rt-tuck, t-rt
    for i in range(n+1):
        a = (math.pi/2)*i/n
        pts.append((cx+rt*math.cos(a), cy+rt*math.sin(a)))
    pts += [(-x, y) for (x, y) in reversed(pts)]
    return pts
def fmt(pts): return "[" + ",".join(f"({x:.4f},{y:.4f})" for x,y in pts) + "]"
def loft(stations, segs=48):
    return "loft([" + ",\n  ".join(f"({s:.3f}, {fmt(p)})" for s,p in stations) + f"], segs={segs})"

body = [(0.00, rrect(1.50,0.34,0.50,0.08,0.12,0.04)),
        (0.10, rrect(1.76,0.26,0.60,0.10,0.16)),
        (0.40, rrect(1.88,0.22,0.70)),
        (0.95, rrect(1.90,0.20,0.76)),
        (1.50, rrect(1.88,0.20,0.80)),
        (2.40, rrect(1.86,0.20,0.82)),
        (3.20, rrect(1.96,0.20,0.86)),
        (3.90, rrect(1.96,0.22,0.87)),
        (4.30, rrect(1.88,0.28,0.86,0.10,0.18)),
        (4.42, rrect(1.80,0.34,0.83,0.08,0.14,0.04))]
def cab(w, top, bot=0.70):
    return rrect(w, bot, top, 0.02, min(0.18, (top-bot)/2-0.01), tuck=max(0.02,(1.86-w)/2*0.0))
cabin = [(1.40, cab(1.56,0.80)),
         (1.95, cab(1.38,1.16)),
         (2.50, cab(1.30,1.22)),
         (3.05, cab(1.30,1.17)),
         (3.40, cab(1.42,1.00)),
         (3.62, cab(1.56,0.86))]

R = "| rot(90, 0, 0) | rot(0, 0, 90)"
wb = [0.95, 3.55]
out = f'''units("m")
# Original rear-engine GT coupe. Lofted along +X, Z up.
_arches = cyl(0.39, 2.4, axis=y, segs=48)
body = {loft(body, 64)} {R}
  | cut(_arches, at=[({wb[0]}, 0, 0.33), ({wb[1]}, 0, 0.33)])
  | cut(box(0.55, 0.14, 0.16), at=[(3.05, 0.97, 0.58), (3.05, -0.97, 0.58)])
  | smooth(angle=30)
  | mat("paint", color=(0.62,0.08,0.06), metallic=0.6, roughness=0.22)
glass = {loft(cabin, 64)} {R}
  | smooth(angle=30)
  | mat("glass", color=(0.07,0.09,0.12), metallic=0.3, roughness=0.05)
roof = {loft(cabin, 64)} {R} | scale(1.01, 1.012, 1.008) | move(-0.02, 0, 0) | intersect(box(1.0, 3, 0.3, at=(2.62, 0, 1.31)))
  | smooth(angle=30)
  | mat("paint", color=(0.62,0.08,0.06), metallic=0.6, roughness=0.22)
_tire = cyl(0.34, 0.26, axis=y, segs=48) | bevel(all, 0.05, segs=2)
tires = _tire | move(0, 0, 0) | add(_tire, at=(0, 0, 0))
'''
# wheels: four explicit
wheels=[]
for x in wb:
    for y in (0.80, -0.80):
        wheels.append((x,y))
out += "tires = cyl(0.34, 0.26, axis=y, segs=48, at=[" + ",".join(f"({x},{y},0.34)" for x,y in wheels) + '''])
  | mat("rubber", color=(0.05,0.05,0.055), roughness=0.9)
'''
out += "rims = cyl(0.24, 0.27, axis=y, segs=48, at=[" + ",".join(f"({x},{y*1.005:.3f},0.34)" for x,y in wheels) + "])\n"
# spoke holes: 5 per wheel
holes=[]
for x,y in wheels:
    for k in range(5):
        a = 2*math.pi*k/5 + 0.3
        holes.append((x+0.145*math.cos(a), y, 0.34+0.145*math.sin(a)))
out += "  | cut(cyl(0.06, 0.4, axis=y, segs=20), at=[" + ",".join(f"({a:.4f},{b},{c:.4f})" for a,b,c in holes) + "])\n"
out += '''  | mat("alloy", color=(0.72,0.74,0.77), metallic=0.95, roughness=0.2)
hubs = cyl(0.05, 0.29, axis=y, segs=24, at=[''' + ",".join(f"({x},{y},0.34)" for x,y in wheels) + '''])
  | mat("hub", color=(0.2,0.2,0.22), metallic=0.9, roughness=0.3)
calipers = box(0.16, 0.06, 0.12, at=[''' + ",".join(f"({x+0.12},{y*0.83:.3f},0.46)" for x,y in wheels) + '''])
  | mat("caliper", color=(0.95,0.75,0.1), roughness=0.4)
headlights = box(0.06, 0.40, 0.045, at=[(0.10, 0.52, 0.535), (0.10, -0.52, 0.535)])
  | mat("lamp", color=(0.95,0.97,1.0), emissive=(0.9,0.95,1.0), emissive_strength=1.5)
drl = box(0.03, 1.1, 0.025, at=(0.04, 0, 0.44)) | mat("drl", color=(0.95,0.97,1.0), emissive=(0.9,0.95,1.0), emissive_strength=2.0)
taillight = box(0.04, 1.62, 0.05, at=(4.42, 0, 0.74)) | mat("tail", color=(0.8,0.02,0.02), emissive=(1.0,0.05,0.05), emissive_strength=2.0)
diffuser = box(0.32, 1.3, 0.16, at=(4.30, 0, 0.36)) | cut(box(0.4, 0.04, 0.12), at=[(4.36, -0.45 + 0.15*i, 0.32) for i in range(7)])
  | mat("carbon", color=(0.06,0.06,0.07), roughness=0.5)
exhaust = cyl(0.045, 0.14, axis=x, segs=24, at=[(4.40, 0.16, 0.34), (4.40, -0.16, 0.34)]) | cut(cyl(0.035, 0.3, axis=x, segs=24), at=[(4.46, 0.16, 0.34), (4.46, -0.16, 0.34)])
  | mat("ti", color=(0.55,0.5,0.6), metallic=0.95, roughness=0.25)
wells = cyl(0.384, 1.5, axis=y, segs=48, at=[(0.95, 0, 0.33), (3.55, 0, 0.33)]) | mat("well", color=(0.03,0.03,0.035), roughness=0.95)
splitter = box(0.25, 1.6, 0.03, at=(0.14, 0, 0.21)) | mat("carbon2", color=(0.06,0.06,0.07), roughness=0.5)
mirrors = box(0.14, 0.16, 0.08, at=[(1.74, 0.82, 0.88), (1.74, -0.82, 0.88)]) | bevel(all, 0.02) | mat("paint", color=(0.62,0.08,0.06), metallic=0.6, roughness=0.22)
wing = box(0.26, 1.5, 0.025) | rot(0, -6, 0) | move(4.12, 0, 1.06) | mat("carbon3", color=(0.06,0.06,0.07), roughness=0.45)
uprights = box(0.1, 0.03, 0.2, at=[(4.12, 0.5, 0.95), (4.12, -0.5, 0.95)]) | mat("carbon4", color=(0.06,0.06,0.07), roughness=0.45)
'''
open("car.sculta","w").write(out)
