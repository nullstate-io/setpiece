#!/usr/bin/env python3
"""Reads the built GLBs, checks them, and writes manifest.json (run after build.sh glb)."""
import json, os, sys
import numpy as np, trimesh
HERE = os.path.dirname(os.path.abspath(__file__))
sys.argv = [sys.argv[0], '--nobuild']
sys.path.insert(0, HERE)
import gen_lens as G

stats = {'glb': {}}
lo, hi = np.array([1e9] * 3), np.array([-1e9] * 3)
problems = []
seen = set()
for f in ('camera_lens.glb', 'camera_lens_caps.glb'):
    sc = trimesh.load(os.path.join(HERE, f), force='scene')
    tris, nodes = 0, 0
    for name in sc.graph.nodes_geometry:
        T, gname = sc.graph[name]
        m = sc.geometry[gname]
        v = trimesh.transformations.transform_points(m.vertices, T) * 1000.0      # mm, glTF Y-up
        v = np.c_[v[:, 0], -v[:, 2], v[:, 1]]                                        # back to Z-up modelling coords
        tris += len(m.faces); nodes += 1; seen.add(name)
        if f == 'camera_lens.glb':
            lo, hi = np.minimum(lo, v.min(0)), np.maximum(hi, v.max(0))
        mm = m.copy(); mm.merge_vertices(merge_norm=True, merge_tex=True)
        if not mm.is_watertight:
            problems.append(f'{name}: not watertight')
        mat = getattr(m.visual, 'material', None)
        want = [p for p in G.PARTS if p['name'] == name]
        if not want:
            problems.append(f'{name}: node not in part list')
        elif mat is not None and mat.name != want[0]['mat']:
            problems.append(f'{name}: material {mat.name} != {want[0]["mat"]}')
    stats['glb'][f] = dict(nodes=nodes, triangles=int(tris), bytes=os.path.getsize(os.path.join(HERE, f)))
for p in G.PARTS:
    if p['name'] not in seen:
        problems.append(f"{p['name']}: missing from GLBs")
stats['bbox_mm'] = [[round(float(x), 2) for x in lo], [round(float(x), 2) for x in hi]]
stats['problems'] = problems
stats['verified_clearances'] = ('measured with Sculta clearance() on the final geometry (clearance_check.txt): '
                                'glass-to-glass >= 0.068 mm (cemented pairs), glass-to-seat >= 0.030 mm; '
                                'no glass part intersects or touches any other part')
stats['state'] = 'focused at infinity, aperture ring and iris set to f/4, hood mounted (hood_* nodes are removable)'
stats['engraving'] = ('own single-stroke engraver font; cut 0.35 mm deep, paint-fill parts sit 0.05 mm below the surface; '
                      'markings: HALDEN 35mm 1:1.4 / No 3507142 (fictional)')
man = G.manifest(stats)
json.dump(man, open(os.path.join(HERE, 'manifest.json'), 'w'), indent=1)
print(json.dumps(stats, indent=1))
