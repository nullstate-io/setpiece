#!/usr/bin/env python3
"""Builds (and with --render renders) the volume gallery scenes: tests/volumes_<name>.json -> out/volumes_<name>.png.
    python3 tests/volumes_gallery.py [--render] [name ...]
"""
import json, os, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from setpiece import volumes as V
CORE = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "volumes", "setpiece_core"))
if not os.path.exists(CORE): CORE = os.path.join(ROOT, "build", "setpiece_core")
GLB = "models/samples/m1911.glb"
OUT = os.path.join(ROOT, "out")
c = [0.086, 0.0, 0.051]; R = 0.13; gz = -0.0216      # m1911 bounding sphere and floor height
scenes = {}

def base(cam, lights, env=(0.01, 0.012, 0.016), spp=12, prims=(), exposure=0.0):
    return {"render": {"width": 480, "height": 320, "spp": spp, "max_depth": 4, "denoise": "auto"}, "camera": cam,
            "materials": [{"name": "floor", "base": [0.22, 0.22, 0.24], "roughness": 0.5}, {"name": "dark", "base": [0.04, 0.04, 0.04], "roughness": 0.7}],
            "models": [{"file": GLB}],
            "primitives": [{"type": "plane", "pos": [c[0], 0, gz], "size": [6, 6], "material": "floor"}] + list(prims),
            "lights": list(lights), "env": {"type": "color", "color": list(env)}, "volumes": [], "post": {"exposure": exposure, "tonemap": "filmic"}}

def add(name, sc, fx_list):
    for fx in fx_list:
        sc["volumes"] += fx["volumes"]; sc["lights"] += fx.get("lights", [])
    sc["output"] = {"image": os.path.join(OUT, f"volumes_{name}.png"), "stats": os.path.join(OUT, f"volumes_{name}.stats.json")}
    scenes[name] = sc

cam = {"pos": [0.42, -0.95, 0.30], "target": [0.12, 0, 0.19], "fov": 30}
cam2 = {"pos": [0.42, -0.62, 0.12], "target": [0.09, 0, 0.04], "fov": 30}
key = {"type": "rect", "pos": [-0.5, 0.25, 0.45], "target": [0.1, 0, 0.2], "size": [0.4, 0.4], "power": 28}
rim = {"type": "rect", "pos": [0.6, 0.5, 0.5], "target": [0.1, 0, 0.2], "size": [0.3, 0.3], "power": 14}
muzzle = [0.2, 0, 0.11]
add("plume", base(cam, [key, rim]), [V.build_effect("smoke_plume", c, R, OUT, seed=3, source=muzzle, height=2.6, width=1.4)])
add("plume_procedural", base(cam, [key, rim]), [V.build_effect("smoke_plume", c, R, OUT, seed=3, source=muzzle, height=2.6, width=1.4, method="procedural")])
add("steam", base(cam, [key, rim]), [V.build_effect("steam", c, R, OUT, seed=2, source=muzzle)])
add("gunsmoke", base(cam2, [key, rim]), [V.build_effect("gun_smoke", c, R, OUT, seed=5, source=[0.235, 0, 0.115], size=1.0)])
add("wisps", base(cam, [key, rim]), [V.build_effect("smoke_wisps", c, R, OUT, seed=4, source=muzzle)])
add("wisps_procedural", base(cam, [key, rim]), [V.build_effect("smoke_wisps", c, R, OUT, seed=4, source=muzzle, method="procedural")])
mist_l = [{"type": "rect", "pos": [-0.45, 0.5, 0.25], "target": [0.1, 0, 0.0], "size": [0.4, 0.3], "power": 12},
          {"type": "rect", "pos": [0.5, -0.4, 0.5], "target": [0.1, 0, 0.05], "size": [0.4, 0.4], "power": 10}]
add("mist", base({"pos": [0.5, -0.75, 0.3], "target": [0.09, 0, 0.03], "fov": 30}, mist_l), [V.build_effect("ground_mist", c, R, OUT, seed=2, ground_z=gz)])
add("dry_ice", base(cam2, mist_l), [V.build_effect("dry_ice", c, R, OUT, seed=2, ground_z=gz)])
add("dust", base(cam2, mist_l), [V.build_effect("dust_cloud", c, R, OUT, seed=2, ground_z=gz, source=[0.3, 0.05, gz], size=1.6)])
dim = [{"type": "rect", "pos": [0.5, -0.4, 0.5], "target": [0.1, 0, 0.05], "size": [0.4, 0.4], "power": 1.5}]
add("fire", base(cam2, dim), [V.build_effect("fire", c, R, OUT, seed=1, source=[-0.09, -0.06, gz], height=1.1, ground_z=gz)])
add("embers", base(cam2, dim), [V.build_effect("embers_glow", c, R, OUT, seed=1, source=[-0.1, -0.08, gz], ground_z=gz)])
# god rays: spot through a slatted occluder beside the pistol
slats = [{"type": "box", "pos": [-0.22, 0.0, 0.10 + 0.07 * i], "size": [0.012, 0.9, 0.035], "material": "dark"} for i in range(6)]
spot = {"type": "spot", "pos": [-0.75, 0.1, 0.62], "target": [0.25, -0.02, 0.0], "cone": 40, "blend": 0.2, "power": 420, "color": [1, 0.92, 0.78]}
add("godrays", base({"pos": [0.5, -0.95, 0.22], "target": [0.05, 0, 0.14], "fov": 30}, [spot], env=(0.004, 0.005, 0.008), prims=slats),
    [V.build_effect("god_rays", c, R, OUT, ground_z=gz)])
add("fog", base(cam2, mist_l + [{"type": "point", "pos": [-0.15, 0.25, 0.2], "power": 6, "color": [1, 0.6, 0.3]}]), [V.build_effect("fog", c, R, OUT, ground_z=gz)])
add("underwater", base(cam2, [{"type": "sun", "dir": [0.3, 0.3, -0.9], "irradiance": 4}], env=(0.02, 0.08, 0.1)), [V.build_effect("underwater", c, R, OUT)])
sky = {"render": {"width": 480, "height": 320, "spp": 12, "max_depth": 3, "denoise": "auto"}, "camera": {"pos": [0, -3.2, 0.3], "target": [0, 0, 0.55], "fov": 30},
       "materials": [{"name": "k", "base": [0.2, 0.2, 0.2]}], "primitives": [{"type": "sphere", "pos": [0, 0, -50], "radius": 0.1, "material": "k"}],
       "lights": [{"type": "sun", "dir": [0.5, 0.35, -0.7], "irradiance": 5.0}],
       "env": {"type": "gradient", "top": [0.25, 0.45, 0.9], "bottom": [0.6, 0.7, 0.85], "strength": 1.0}, "volumes": [], "post": {"exposure": -0.5, "tonemap": "filmic"}}
add("cloud", sky, [V.build_effect("cloud", [0, 0, 0.6], 0.5, OUT, seed=4)])

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    for name, sc in scenes.items():
        if args and name not in args: continue
        p = os.path.join(ROOT, "tests", f"volumes_{name}.json"); json.dump(sc, open(p, "w"), indent=1)
        if "--render" in sys.argv:
            r = subprocess.run(["nice", CORE, "render", p], capture_output=True, text=True)
            print(name, r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "", flush=True)
