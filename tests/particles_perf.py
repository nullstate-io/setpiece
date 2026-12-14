"""Performance check: 480 px / 8 spp render of the test model with 0, 1 and N (default 1M) sphere particles.
    SETPIECE_CORE=build/particles/setpiece_core python3 tests/particles_perf.py [N]
Prints wall and CPU seconds (CPU is the robust number on a loaded machine) and the slowdown factors for a ground
layer and for a cloud that fills the whole view volume (worst case: every ray crosses the whole cloud). (1 particle isolates the integrator's slower any-hit shadow path that is
enabled whenever particles exist; N particles adds the particle BVH cost.)"""
import json, os, re, subprocess, sys
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import particles_look as L
from setpiece import particles as fx

def run(n, tag, layer=False):
    sc, C, R, G, cam = L.base(480, 8, env=0.3, floor=(0.4, 0.4, 0.42))
    sc["lights"] = [L.rect([C[0] - 3 * R, C[1] - 3 * R, C[2] + 4 * R], C, 3 * R, 60 * R * R * 40)]
    if n > 0:
        rng = np.random.default_rng(1)
        lo, hi = np.array(C) - 2.5 * R, np.array(C) + 2.5 * R
        lo[2] = G
        if layer:   # sand-like layer on the floor around the subject
            hi[2] = G + 0.02 * R
        rad = fx._lognormal(rng, n, 0.0012 * R, 0.5)
        tb = fx.make_table(rng.uniform(lo, hi, (n, 3)) + [0, 0, 1] * rad[:, None], rad, rng.uniform(0.3, 1, (n, 3)))
        os.makedirs(L.FXDIR, exist_ok=True)
        np.save(os.path.join(L.FXDIR, "perf_%s.npy" % tag), tb)
        sc["materials"].append({"name": "pm", "base": [1, 1, 1], "roughness": 0.8})
        sc["particles"] = {"file": os.path.join(L.FXDIR, "perf_%s.npy" % tag), "materials": ["pm"]}
    sc["output"] = {"image": os.path.join(L.OUT, "particles_perf_%s.png" % tag)}
    js = os.path.join(L.OUT, "particles_perf_%s.json" % tag)
    json.dump(sc, open(js, "w"))
    env = dict(os.environ, SETPIECE_THREADS="1")
    c0 = os.times().children_user
    r = subprocess.run(["nice", L.CORE, "render", js], capture_output=True, text=True, env=env)
    cpu = os.times().children_user - c0
    m = re.search(r"load ([\d.]+)s, bvh ([\d.]+)s, render ([\d.]+)s", r.stderr)
    pb = re.search(r"BVH \d+ nodes in ([\d.]+)s", r.stderr)
    print("%-8s n=%-8d load %.2fs  init %.2fs (particle BVH %s)  render wall %.2fs  process CPU %.2fs" % (tag, n, float(m.group(1)), float(m.group(2)), pb.group(1) + "s" if pb else "-", float(m.group(3)), cpu), flush=True)
    return cpu

if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1000000
    a = run(0, "none"); b = run(1, "one"); c = run(n, "layer", layer=True); d = run(n, "cloud"); a2 = run(0, "none")
    a = min(a, a2)
    print("CPU slowdown vs no particles (whole process, 1 thread): 1 particle x%.2f | %d spheres as a ground layer x%.2f | %d spheres filling the view volume x%.2f" % (b / a, n, c / a, n, d / a))
