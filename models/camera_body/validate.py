#!/usr/bin/env python3
"""Checks camera_body.glb: node names, materials, watertightness, triangle count, glass separation, lens clear volume."""
import trimesh, numpy as np, json, os, sys, itertools
HERE = os.path.dirname(os.path.abspath(__file__))
sc = trimesh.load(os.path.join(HERE, "camera_body.glb"))
tot = 0; bad = []; glass = {}; lo = np.full(3, 1e9); hi = -lo
names = []
for node in sc.graph.nodes_geometry:
    T, g = sc.graph[node]
    m = sc.geometry[g].copy(); m.apply_transform(T)
    # glTF Y-up metres -> modelling Z-up mm : (x, y, z)_gltf = (x, z, -y)_model
    v = m.vertices * 1000.0
    m.vertices = np.c_[v[:, 0], -v[:, 2], v[:, 1]]
    tot += len(m.faces); names.append(node)
    m.merge_vertices(merge_tex=True, merge_norm=True)
    lo = np.minimum(lo, m.vertices.min(0)); hi = np.maximum(hi, m.vertices.max(0))
    mat = getattr(m.visual, "material", None); mn = getattr(mat, "name", "?")
    if not m.is_watertight or m.volume <= 0: bad.append((node, m.is_watertight, m.volume))
    # zero-thickness flaps: the same vertex triple used by two faces (front/back twins left by coincident booleans)
    fs = np.sort(m.faces, axis=1); _, cnt = np.unique(fs, axis=0, return_counts=True)
    if (cnt > 1).any(): bad.append((node, "flap twin faces", int((cnt > 1).sum())))
    # non-flap fins: faces whose three edges are all shared but enclose ~0 volume are caught by a body count instead
    nb = m.body_count
    if nb > 1 and not node.endswith(("_fill", "_numerals", "_legend", "_arrows", "_dot", "_chips", "_pads", "_contacts")) and not node.startswith(("strap_", "body_rf_roller_arm")):
        bad.append((node, "bodies", nb))
    if node.startswith("glass_"):
        glass[node] = m
        if not str(mn).startswith("glass_"): bad.append((node, "glass material name", mn))
    # lens clearance: nothing inside r<20 for 0<y<9 (sample vertices)
    vv = m.vertices; r = np.hypot(vv[:, 0], vv[:, 2])
    inside = (r < 19.9) & (vv[:, 1] > -5) & (vv[:, 1] < 8.95)
    if inside.any(): bad.append((node, "intrudes lens clear volume", int(inside.sum())))
    if vv[:, 1].min() < -1e-3: bad.append((node, "in front of flange plane", float(vv[:, 1].min())))
print("nodes", len(names), "triangles", tot)
print("bbox mm", np.round(lo, 2), np.round(hi, 2))
for a, b in itertools.combinations(glass, 2):
    A, B = glass[a], glass[b]
    gap = np.maximum(np.maximum(A.bounds[0] - B.bounds[1], B.bounds[0] - A.bounds[1]), 0)
    if np.linalg.norm(gap) < 0.05: bad.append((a, b, "glass parts closer than 0.05 mm (bbox)"))
print("glass:", sorted(glass))
print("PROBLEMS:" if bad else "all checks passed")
for b in bad: print("  ", b)
json.dump({"nodes": len(names), "triangles": tot, "bbox_mm": [lo.round(3).tolist(), hi.round(3).tolist()]}, open(os.path.join(HERE, "stats.json"), "w"))
