import json, os, trimesh, numpy as np
H = os.path.dirname(os.path.abspath(__file__))
meta = json.load(open(os.path.join(H, "_parts.json")))
sc = trimesh.load(os.path.join(H, "m16.glb"))
names = set(sc.graph.nodes_geometry)
tris = 0; notwt = []; bb = None
info = {}
for node in sc.graph.nodes_geometry:
    T, gname = sc.graph[node]
    g = sc.geometry[gname]
    tris += len(g.faces)
    g2 = g.copy(); g2.merge_vertices(merge_tex=True, merge_norm=True)
    if not g2.is_watertight or g2.volume <= 0: notwt.append(node)
    v = trimesh.transform_points(g.vertices, T)
    # glTF Y-up (x, y, z) -> modelling Z-up (x, -z, y), metres -> mm
    vz = np.column_stack([v[:, 0], -v[:, 2], v[:, 1]]) * 1000.0
    info[node] = (vz.min(0), vz.max(0), getattr(g.visual.material, "name", None), len(g.faces))
    bb = (vz.min(0), vz.max(0)) if bb is None else (np.minimum(bb[0], vz.min(0)), np.maximum(bb[1], vz.max(0)))
def flat_hints(ex):
    """Setpiece format: {group or node name: [dx, dy, dz] in METRES (modelling axes, Z up)}; groups first, then per-node overrides."""
    import math
    out = {}
    def vec(h):
        d = h["dir"]; l = math.sqrt(sum(c * c for c in d))
        return [round(c / l * h["dist_mm"] / 1000.0, 5) for c in d]
    for g, h in ex.items():
        out[g] = vec(h)
    for g, h in ex.items():
        for n, hh in h.get("per_part", {}).items():
            out[n] = vec(hh)
    return out


parts = []
missing = []
for p in meta["parts"]:
    if p["node"] not in info:
        missing.append(p["node"]); continue
    lo, hi, m, nf = info[p["node"]]
    q = dict(p); q["bbox_mm"] = [round(float(x), 2) for x in list(lo) + list(hi)]; q["triangles"] = nf
    if m and m != p["material"]: q["material_in_glb"] = m
    parts.append(q)
man = {"name": "M16A1 rifle (display model)", "units": "m", "up": "Z",
       "axes": "X forward (muzzle +X), Z up, +Y = shooter's left; bore axis y=0 z=0; buttplate rear face x=0 (modelling mm; GLB is metres, glTF Y-up)",
       "files": ["m16.glb"], "generator": "gen_m16.py",
       "bbox_mm": [round(float(x), 2) for x in list(bb[0]) + list(bb[1])],
       "part_count": len(parts), "triangle_count": tris,
       "groups": sorted({p["group"] for p in parts}),
       "materials": sorted({p["material"] for p in parts}),
       "parts": parts, "explode_hints": flat_hints(meta["explode"]), "explode_hints_detail": meta["explode"],
       "previews": sorted(f for f in os.listdir(H) if f.startswith("preview_") and f.endswith(".png")),
       "look_renders": sorted(f for f in os.listdir(H) if f.startswith("look_") and f.endswith(".png")),
       "source_files": ["gen_m16.py", "m16.sculta", "build.sh", "previews.sh", "make_manifest.py"],
       "notes": "Visual display asset (film/game-prop style), proportions from public overall figures, details by eye. "
                "No fire-control internals (no hammer/sear/disconnector or their pins). Dust cover modelled open, selector on SAFE. "
                "Receivers are solid apart from the carrier bore, ejection port, magazine well, trigger slot and lug pockets. "
                "Parts of one group may embed into each other; every part is a closed solid. "
                "Preview PNGs use a light false-colour palette (Sculta flat preview) so dark parts stay legible; GLB materials are the real dark finishes. "
                "explode_hints: Setpiece format, key = group or node name -> [dx,dy,dz] offset in metres (modelling axes, Z up); node keys override their group. "
                "explode_hints_detail: the same as direction vector + dist_mm per group with 'per_part' overrides. "
                "bbox_mm includes the sling (y up to +46.5); the rifle alone is 63.5 mm wide."}
json.dump(man, open(os.path.join(H, "manifest.json"), "w"), indent=1)
print("parts", len(parts), "tris", tris, "bbox", man["bbox_mm"], "not watertight:", notwt, "missing:", missing, "extra:", sorted(names - set(info)))
