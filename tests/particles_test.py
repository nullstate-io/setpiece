"""Regression test for the particle module (run from the repo root, non-interactive):
    python3 tests/particles_test.py            # SETPIECE_CORE selects the core binary (default build/setpiece_core)
Checks: every preset builds, tables are finite and well-formed, results are deterministic by seed, time changes the
state, the simulator collides and bounces, and (when a core binary exists) the primitive test scene renders."""
import json, os, subprocess, sys, tempfile
import numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from setpiece import particles as fx

def main():
    fails = []
    def check(cond, msg):
        if not cond:
            fails.append(msg)
            print("FAIL", msg)
    tmp = tempfile.mkdtemp(prefix="setpiece_particles_")
    names = fx.list_effects()
    check(len(names) >= 16, "at least 16 presets")
    for n in names:
        a = fx.build_effect(n, [0, 0, 0.15], 0.15, os.path.join(tmp, "a"), seed=3, ground_z=0.0, time=0.4)
        b = fx.build_effect(n, [0, 0, 0.15], 0.15, os.path.join(tmp, "b"), seed=3, ground_z=0.0, time=0.4)
        if a["particles"] is None:
            check(len(a["volumes"]) > 0 and os.path.exists(a["volumes"][0]["file"]), n + ": volume grid written")
            continue
        ta, tb = np.load(a["particles"]["file"]), np.load(b["particles"]["file"])
        check(ta.dtype == np.float32 and ta.ndim == 2 and ta.shape[1] == 15 and len(ta) > 0, n + ": table N x 15 float32")
        check(np.isfinite(ta).all() and (ta[:, 3] > 0).all(), n + ": finite, positive radii")
        check(ta.shape == tb.shape and np.array_equal(ta, tb), n + ": deterministic by seed")
        check(((ta[:, 13] >= 0) & (ta[:, 13] <= 3)).all() and ((ta[:, 14] >= 0) & (ta[:, 14] <= 1)).all(), n + ": type/alpha ranges")
        have = {m["name"] for m in a["materials"]}
        check(all(m in have for m in a["particles"]["materials"]) or n in ("scatter", "bubbles"), n + ": materials returned")
        json.dumps(a)   # must be JSON-able
    a = np.load(fx.build_effect("sparks", [0, 0, 0.15], 0.15, tmp, seed=1, ground_z=0.0, time=0.1)["particles"]["file"])
    b = np.load(fx.build_effect("sparks", [0, 0, 0.15], 0.15, tmp, seed=1, ground_z=0.0, time=0.3)["particles"]["file"])
    check(a.shape != b.shape or not np.array_equal(a, b), "time changes the state")
    ps = fx.ParticleSystem(1)
    ps.emit(np.zeros((50, 3)) + [0, 0, 1.0], np.random.default_rng(0).normal(0, 1, (50, 3)), life=10.0, size=0.01)
    ps.add_ground(0.0, bounce=0.5, friction=0.2)
    s1, s2 = ps.simulate(1.5), ps.simulate(1.5)
    check(np.array_equal(s1["pos"], s2["pos"]), "simulate is repeatable")
    check((s1["pos"][:, 2] >= 0.01 - 1e-9).all() and s1["hits"].sum() > 0, "ground collision keeps particles above the plane")
    n = np.array([[0.0, 0.0, 1.0], [0.6, 0.0, 0.8], [0.0, -1.0, 0.0]])
    u, roll = fx.flat_axes(n, np.random.default_rng(1))
    t, bt = fx._onb(fx._unit(u.astype(np.float32).astype(np.float64)))
    v = t * np.cos(roll)[:, None] + bt * np.sin(roll)[:, None]
    check(np.allclose(np.cross(fx._unit(u), v), n, atol=2e-3), "flat_axes roll reproduces the normal")
    core = os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "setpiece_core"))
    if os.path.exists(core):
        sc = json.load(open(os.path.join(ROOT, "tests", "particles_prims.json")))
        sc["render"].update(width=120, height=80, spp=2)
        prefix = os.path.join(tmp, "aov")
        sc["output"] = {"image": os.path.join(tmp, "prims.png"), "prefix": prefix}
        js = os.path.join(tmp, "prims.json")
        json.dump(sc, open(js, "w"))
        outs = []
        for _ in range(2):
            r = subprocess.run([core, "render", js], capture_output=True, text=True, env=dict(os.environ, SETPIECE_THREADS="2"))
            check(r.returncode == 0, "core renders the primitive scene: " + r.stderr[-200:])
            if os.path.exists(prefix + ".beauty.npy"):
                outs.append(np.load(prefix + ".beauty.npy"))
        if len(outs) == 2:
            check(np.isfinite(outs[0]).all() and outs[0].mean() > 0.01, "render is finite and not black")
            check(np.array_equal(outs[0], outs[1]), "render is deterministic")
            check("proxy point lights" in r.stderr, "emissive particles exported as proxy lights")
    else:
        print("note: no core binary at %s, render checks skipped" % core)
    print("particles_test: %s (%d presets)" % ("FAILED %d checks" % len(fails) if fails else "OK", len(names)))
    return 1 if fails else 0

if __name__ == "__main__":
    sys.exit(main())
