"""Look-dev renders for the particle effects (run from the repo root):
    SETPIECE_CORE=build/particles/setpiece_core python3 tests/particles_look.py [name ...] [--size 480] [--spp 12]
Writes out/particles_<name>.png and the scene JSON next to it. Names: see SHOTS below."""
import json, math, os, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from setpiece import particles as fx
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "particles", "setpiece_core"))
GLB = os.environ.get("SETPIECE_TEST_GLB", "models/samples/m1911.glb")
OUT = os.path.join(ROOT, "out")
FXDIR = os.path.join(OUT, "particles_fx")

def glb_bounds(path):
    info = json.loads(subprocess.run([CORE, "info", path], capture_output=True, text=True, check=True).stdout)
    lo, hi = info["bbox"]
    c = [(a + b) / 2 for a, b in zip(lo, hi)]
    r = 0.5 * math.sqrt(sum((b - a) ** 2 for a, b in zip(lo, hi)))
    return c, r, lo[2]

def base(size, spp, az=35, el=14, fov=26, dist=1.15, model=True, floor_rough=0.45, floor=(0.08, 0.08, 0.09), env=0.02, aspect=1.5):
    if model and os.path.exists(GLB):
        C, R, G = glb_bounds(GLB)
    else:
        C, R, G, model = [0, 0, 0.15], 0.15, 0.0, False
    a, e = math.radians(az), math.radians(el)
    d = [math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)]
    D = R / math.sin(math.radians(fov) / 2) * dist
    cam = [C[i] + d[i] * D for i in range(3)]
    sc = {"render": {"width": size, "height": int(size / aspect), "spp": spp, "max_depth": 5, "denoise": "none"},
          "camera": {"pos": cam, "target": C, "fov": fov},
          "materials": [{"name": "floor", "base": list(floor), "roughness": floor_rough}],
          "primitives": [{"type": "plane", "pos": [C[0], C[1], G - 1e-4], "size": [60 * R, 60 * R], "material": "floor"}],
          "lights": [], "env": {"type": "color", "color": [env, env, env * 1.2]},
          "post": {"exposure": 0.0, "tonemap": "filmic"}, "output": {}}
    if model:
        sc["models"] = [{"file": GLB}]
    return sc, C, R, G, cam

def rect(pos, target, size, power, color=(1, 1, 1), name="key"):
    return {"type": "rect", "name": name, "pos": list(pos), "target": list(target), "size": [size, size], "power": power, "color": list(color)}

def shot_dust(size, spp):
    sc, C, R, G, cam = base(size, spp, az=25, el=8, env=0.004)
    lp = [C[0] - 3.2 * R, C[1] + 2.6 * R, C[2] + 3.4 * R]
    sc["lights"] = [{"type": "spot", "name": "shaft", "pos": lp, "target": C, "cone": 34, "blend": 0.25, "radius": 0.02 * R, "power": 260 * R * R * 40},
                    rect([C[0] + 3 * R, C[1] - 3 * R, C[2] + 1.5 * R], C, 2 * R, 6 * R * R * 40, name="fill")]
    sc["camera"].update(fstop=2.0, focus_point=C, blades=0)
    e = fx.build_effect("dust_motes", C, R, FXDIR, seed=4, ground_z=G, beam={"pos": lp, "target": C, "cone": 40})
    return fx.apply_to_scene(sc, e), e

def shot_sparks(size, spp):
    sc, C, R, G, cam = base(size, spp, az=30, el=12, env=0.006, floor=(0.25, 0.25, 0.26))
    sc["lights"] = [rect([C[0] - 2.5 * R, C[1] - 2.5 * R, C[2] + 3 * R], C, 2 * R, 25 * R * R * 40, color=(0.7, 0.8, 1.0))]
    org = [C[0] + 0.95 * R, C[1] - 0.5 * R, G + 0.45 * R]
    e = fx.build_effect("grinder_sparks", C, R, FXDIR, seed=2, ground_z=G, origin=org, direction=[-1.0, -0.35, -0.22], shutter=1 / 50, speed=0.6)
    sc["post"].update(bloom=0.25, bloom_threshold=1.5)
    return fx.apply_to_scene(sc, e), e

def shot_burst(size, spp):
    sc, C, R, G, cam = base(size, spp, az=30, el=12, env=0.006, floor=(0.25, 0.25, 0.26))
    sc["lights"] = [rect([C[0] - 2.5 * R, C[1] - 2.5 * R, C[2] + 3 * R], C, 2 * R, 25 * R * R * 40, color=(0.7, 0.8, 1.0))]
    e = fx.build_effect("sparks", C, R, FXDIR, seed=5, ground_z=G, origin=[C[0] + 0.9 * R, C[1] - 0.5 * R, G + 0.5 * R])
    sc["post"].update(bloom=0.25, bloom_threshold=1.5)
    return fx.apply_to_scene(sc, e), e

def shot_rain(size, spp):
    sc, C, R, G, cam = base(size, spp, az=30, el=7, env=0.01, floor=(0.03, 0.03, 0.035), floor_rough=0.12)
    sc["lights"] = [rect([C[0] - 1.5 * R, C[1] + 4.5 * R, C[2] + 3 * R], C, 2.5 * R, 240 * R * R * 40, name="back"),
                    rect([C[0] + 3 * R, C[1] - 3 * R, C[2] + 2 * R], C, 2 * R, 25 * R * R * 40, color=(0.7, 0.8, 1.0), name="fill")]
    e = fx.build_effect("rain", C, R, FXDIR, seed=3, ground_z=G, time=0.5)
    return fx.apply_to_scene(sc, e), e

def shot_droplets(size, spp):
    sc, C, R, G, cam = base(size, spp, model=False, az=20, el=12, env=0.25, floor=(0.2, 0.2, 0.22), dist=1.0)
    sc["materials"].append({"name": "ball", "base": [0.55, 0.06, 0.05], "roughness": 0.25, "clearcoat": 1.0})
    sc["primitives"].append({"type": "sphere", "pos": C, "radius": R, "material": "ball"})
    sc["lights"] = [rect([C[0] - 3 * R, C[1] - 2.5 * R, C[2] + 3.5 * R], C, 2.5 * R, 60 * R * R * 40), rect([C[0] + 3 * R, C[1] + 2 * R, C[2] + 2 * R], C, 2 * R, 30 * R * R * 40, name="rim")]
    sc["render"]["max_depth"] = 8
    e = fx.build_effect("droplets", C, R, FXDIR, seed=2, ground_z=G, on="sphere", coverage=0.6)
    return fx.apply_to_scene(sc, e), e

def shot_bokeh(size, spp):
    sc, C, R, G, cam = base(size, spp, az=20, el=6, env=0.01, fov=22)
    sc["lights"] = [rect([C[0] - 2.5 * R, C[1] - 3 * R, C[2] + 3 * R], C, 2.5 * R, 45 * R * R * 40)]
    sc["camera"].update(fstop=1.4, focus_point=C, blades=0)
    e = fx.build_effect("bokeh_lights", C, R, FXDIR, seed=6, ground_z=G, camera=cam)
    return fx.apply_to_scene(sc, e), e

def multi(names, **kw):
    def f(size, spp):
        sc, C, R, G, cam = base(size, spp, az=30, el=14, env=kw.get("env", 0.3), floor=(0.3, 0.3, 0.32), dist=kw.get("dist", 1.5))
        sc["lights"] = [rect([C[0] - 3 * R, C[1] - 3 * R, C[2] + 4 * R], C, 3 * R, kw.get("key", 60) * R * R * 40)]
        es = [fx.build_effect(n, C, R, FXDIR, seed=3, ground_z=G, time=kw.get("time", 0.4), **({"mesh": GLB} if n in kw.get("mesh", ()) else {})) for n in names]
        if kw.get("bloom"):
            sc["post"].update(bloom=0.25, bloom_threshold=1.5)
        return fx.apply_to_scene(sc, *es), es[0]
    return f

SHOTS = {"dust_beam": shot_dust, "grinder": shot_sparks, "spark_burst": shot_burst, "rain": shot_rain, "droplets_sphere": shot_droplets, "bokeh": shot_bokeh,
         "snow": multi(["snow"], mesh=("snow",)), "confetti": multi(["confetti"]), "petals": multi(["petals"]), "debris_sand": multi(["debris", "sand_grains"], dist=1.2),
         "embers_fireflies": multi(["embers", "fireflies"], env=0.01, key=8, bloom=1), "bubbles": multi(["bubbles"]),
         "dust_settled": multi(["dust_settled"], mesh=("dust_settled",), dist=1.0), "droplets_mesh": multi(["droplets"], mesh=("droplets",), dist=1.0),
         "welding": multi(["welding_sparks"], env=0.01, key=8, bloom=1), "leaves_scatter": multi(["leaves", "scatter"])}

def main(argv):
    size, spp, names = 480, 12, []
    i = 0
    while i < len(argv):
        if argv[i] == "--size": size = int(argv[i + 1]); i += 2
        elif argv[i] == "--spp": spp = int(argv[i + 1]); i += 2
        else: names.append(argv[i]); i += 1
    for n in names or list(SHOTS):
        sc, e = SHOTS[n](size, spp)
        sc["output"] = {"image": os.path.join(OUT, "particles_%s.png" % n)}
        js = os.path.join(OUT, "particles_%s.json" % n)
        json.dump(sc, open(js, "w"))
        t0 = time.time()
        r = subprocess.run(["nice", CORE, "render", js], capture_output=True, text=True)
        print("%-18s %6d particles  %.1fs  %s" % (n, e["count"], time.time() - t0, r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ""))
        for line in r.stderr.splitlines()[:-1]:
            print("    " + line)
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
