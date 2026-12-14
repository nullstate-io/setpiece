"""Regression test for the organic material presets (setpiece/data/materials_organic.json).
    python3 tests/procs_organic_presets.py [--size 480] [--spp 4] [--only regex]
Checks: JSON structure, regexes compile, every proc layer + parameter exists in `setpiece_core procs`, required preset names
resolve, then renders every preset on a sphere + box swatch sheet (out/procs_organic_sheet_<n>.png) and fails on any
warning printed by the core or on black / non-finite swatches. Exit code 0 = pass."""
import json, os, re, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests")); sys.path.insert(0, ROOT)
if not os.environ.get("SETPIECE_CORE"):
    priv = os.path.join(ROOT, "build", "procs_organic", "setpiece_core")
    os.environ["SETPIECE_CORE"] = priv if os.path.exists(priv) else os.path.join(ROOT, "build", "setpiece_core")
import procs_organic_look as look
CORE = os.environ["SETPIECE_CORE"]
REQUIRED = ["marble_carrara", "marble_carrara_aged", "marble_carrara_base", "marble_calacatta", "marble_nero", "marble_giallo",
            "marble_verde", "marble_pentelic", "walnut", "walnut_oiled", "oak", "leather_black", "leather_brown", "leather_tan", "leatherette_black"]
RESOLVE = {"marble_carrara": "marble_carrara", "marble_carrara_base": "marble_carrara_base", "marble_giallo": "marble_giallo", "walnut": "walnut",
           "leatherette_black": "leatherette_black", "vulcanite": "leatherette_black", "body_covering": "leatherette_black", "wood": "walnut",
           "marble": "marble_carrara", "leather": "leather_black", "oak_wood": "oak", "dark_wood": "walnut", "white_marble": "marble_carrara",
           "black_marble": "marble_nero", "walnut_grip": "walnut_oiled", "sandblasted_steel": None, "handguard": None, "softbox": None,
           "ground_glass": None, "leatherette": "leatherette_black", "wood_stock": "walnut_oiled", "limestone_wall": "limestone"}

def resolve(name, P):
    """First preset (exact name wins, then file order) with a regex matching the lowercase material name."""
    n = name.lower()
    if n in P: return n
    for k, v in P.items():
        if any(re.search(rx, n) for rx in v["match"]): return k
    return None

def main():
    size, spp, only = 480, 4, None
    a = sys.argv[1:]
    for i, x in enumerate(a):
        if x == "--size": size = int(a[i + 1])
        if x == "--spp": spp = int(a[i + 1])
        if x == "--only": only = a[i + 1]
    errs = []
    P = look.presets()
    procs = {p["name"]: {q["name"] for q in p["params"]} for p in json.loads(subprocess.run([CORE, "procs"], capture_output=True, text=True, check=True).stdout)}
    if len(P) < 50: errs.append("fewer than 50 presets (%d)" % len(P))
    for name, v in P.items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name): errs.append("%s: bad preset name" % name)
        for key in ("doc", "tags", "match", "params"):
            if key not in v: errs.append("%s: missing %s" % (name, key))
        if not v.get("doc"): errs.append("%s: empty doc" % name)
        for rx in v.get("match", []):
            try: re.compile(rx)
            except re.error as e: errs.append("%s: bad regex %r (%s)" % (name, rx, e))
        if "name" in v["params"]: errs.append("%s: params must not contain name" % name)
        layers = v["params"].get("procs", [])
        if len(layers) > 6: errs.append("%s: more than 6 layers" % name)
        for l in layers:
            if l["type"] not in procs: errs.append("%s: unknown layer %s" % (name, l["type"])); continue
            for k in l:
                if k != "type" and k not in procs[l["type"]]: errs.append("%s: layer %s has no parameter %s" % (name, l["type"], k))
    for r in REQUIRED:
        if r not in P: errs.append("required preset missing: " + r)
    for mname, want in RESOLVE.items():
        got = resolve(mname, P)
        if got != want: errs.append("material name %r resolves to %r, expected %r" % (mname, got, want))
    names = [n for n in P if not only or re.search(only, n)]
    per = 24
    for s in range(0, len(names), per):
        chunk = names[s:s + per]; out = os.path.join(ROOT, "out", "procs_organic_sheet_%d.png" % (s // per))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if os.path.exists(out): os.unlink(out)
        sc = look.swatch_scene(chunk, out, size, spp, 0.05, cols=6, P=P)
        sc["output"]["prefix"] = os.path.join(ROOT, "out", "procs_organic_sheet_%d" % (s // per))
        r = look.run(sc, os.path.join(ROOT, "out", "procs_organic_sheet_%d.json" % (s // per)))
        for line in r.stderr.splitlines():
            if re.search(r"material|unknown|warning|no parameter|nan|error", line, re.I): errs.append("core: " + line.strip())
        if r.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) < 1000: errs.append("render failed for sheet %d (rc %d)" % (s // per, r.returncode)); continue
        try:
            import numpy as np
            b = np.load(sc["output"]["prefix"] + ".beauty.npy"); oid = np.load(sc["output"]["prefix"] + ".objid.npy")
            if not np.isfinite(b).all(): errs.append("sheet %d: non-finite pixels" % (s // per))
            for i, nm in enumerate(chunk):
                m = (oid == 2 * i) | (oid == 2 * i + 1)
                if m.sum() < 20: errs.append("%s: swatch not visible" % nm); continue
                lum = float(b[m].mean())
                if not (lum > 1e-4): errs.append("%s: swatch renders black (%.5f)" % (nm, lum))
        except ImportError:
            pass
        print("sheet %d: %d presets -> %s" % (s // per, len(chunk), out))
    for e in errs: print("FAIL", e)
    print("procs_organic_presets: %d presets, %d errors" % (len(P), len(errs)))
    return 1 if errs else 0

if __name__ == "__main__":
    sys.exit(main())
