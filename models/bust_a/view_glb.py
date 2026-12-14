#!/usr/bin/env python3
"""Preview renders of bust_a.glb with setpiece.sculpt's raster: python3 view_glb.py out.png view1 view2 ... [--head|--face]"""
import sys, os, numpy as np, trimesh
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
from setpiece import sculpt as S
HERE = os.path.dirname(os.path.abspath(__file__))
args = [a for a in sys.argv[1:] if not a.startswith('--')]
sc = trimesh.load(f'{HERE}/bust_a.glb', process=False)
Vs, Fs, off = [], [], 0
for name, g in sc.geometry.items():
    T = sc.graph.get(sc.graph.geometry_nodes[name][0])[0]
    v = trimesh.transform_points(g.vertices, T)
    Vs.append(np.stack([v[:, 0], -v[:, 2], v[:, 1]], 1)); Fs.append(g.faces + off); off += len(v)
V, Fc = np.vstack(Vs).astype(np.float32), np.vstack(Fs).astype(np.int32)
views = [tuple(float(x) for x in a.split(',')) if ',' in a else a for a in args[1:]] or ['front', '34', 'profile']
if '--face' in sys.argv:
    c, e = (0.005, -0.09, 0.485), 0.17
elif '--head' in sys.argv:
    c, e = (0, -0.012, 0.50), 0.30
else:
    c, e = (0, 0, 0.31), 0.66
kw = dict(light=(-0.92, 0.25, -0.28)) if '--rake' in sys.argv else {}
S.render_views(V, Fc, args[0], views=views, size=800, center=c, extent=e, **kw)
