#!/usr/bin/env python3
"""Write a small sample GLB (a steel block, a brass disc and a walnut ball: about 4.5 k triangles, 120 kB) for smoke tests
when no showcase model is installed.     python3 tests/pkg_sample_model.py out/sample/setpiece_sample.glb
Metres, stored Y-up as glTF requires (Setpiece shows it Z-up, 12 x 8 x 7 cm, standing on z = 0), three named nodes with
materials whose names the Setpiece material library auto-assigns. Needs only numpy."""
import json, math, os, struct, sys
import numpy as np


def box(sx, sy, sz, cz):
    V, N, F = [], [], []
    for ax in range(3):
        for sgn in (-1.0, 1.0):
            n = [0.0, 0.0, 0.0]; n[ax] = sgn
            u, v = [(1, 2), (2, 0), (0, 1)][ax]
            b = len(V)
            for du, dv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                p = [0.0, 0.0, 0.0]; p[ax] = sgn; p[u] = du; p[v] = dv
                V.append([p[0] * sx / 2, p[1] * sy / 2, p[2] * sz / 2 + cz]); N.append(n)
            F += [[b, b + 1, b + 2], [b, b + 2, b + 3]] if sgn > 0 else [[b, b + 2, b + 1], [b, b + 3, b + 2]]
    return np.array(V, np.float32), np.array(N, np.float32), np.array(F, np.uint32)


def cylinder(r, h, z0, cx=0.0, cy=0.0, seg=96):
    V, N, F = [], [], []
    for i in range(seg + 1):
        a = 2 * math.pi * i / seg
        c, s = math.cos(a), math.sin(a)
        V += [[cx + r * c, cy + r * s, z0], [cx + r * c, cy + r * s, z0 + h]]; N += [[c, s, 0], [c, s, 0]]
    for i in range(seg):
        a, b = 2 * i, 2 * i + 2
        F += [[a, b, b + 1], [a, b + 1, a + 1]]
    for z, nz in ((z0, -1.0), (z0 + h, 1.0)):
        c0 = len(V); V.append([cx, cy, z]); N.append([0, 0, nz])
        for i in range(seg + 1):
            a = 2 * math.pi * i / seg
            V.append([cx + r * math.cos(a), cy + r * math.sin(a), z]); N.append([0, 0, nz])
        for i in range(seg):
            F.append([c0, c0 + 1 + i, c0 + 2 + i] if nz > 0 else [c0, c0 + 2 + i, c0 + 1 + i])
    return np.array(V, np.float32), np.array(N, np.float32), np.array(F, np.uint32)


def sphere(r, cx, cy, cz, seg=64, rings=32):
    V, N, F = [], [], []
    for j in range(rings + 1):
        t = math.pi * j / rings
        for i in range(seg + 1):
            a = 2 * math.pi * i / seg
            n = [math.sin(t) * math.cos(a), math.sin(t) * math.sin(a), math.cos(t)]
            N.append(n); V.append([cx + r * n[0], cy + r * n[1], cz + r * n[2]])
    for j in range(rings):
        for i in range(seg):
            a = j * (seg + 1) + i; b = a + seg + 1
            F += [[a, b, b + 1], [a, b + 1, a + 1]]
    return np.array(V, np.float32), np.array(N, np.float32), np.array(F, np.uint32)


def write_glb(path, parts):
    """parts: [(node name, material name, base colour rgba, metallic, roughness, (V, N, F))]"""
    blob = bytearray()
    views, accessors, meshes, nodes, materials = [], [], [], [], []

    def add(arr, target, ctype, atype, minmax=False):
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": arr.nbytes, "target": target})
        blob.extend(arr.tobytes())
        acc = {"bufferView": len(views) - 1, "componentType": ctype, "count": int(arr.shape[0] if arr.ndim > 1 else arr.size), "type": atype}
        if minmax:
            acc["min"] = [float(x) for x in arr.min(0)]; acc["max"] = [float(x) for x in arr.max(0)]
        accessors.append(acc)
        return len(accessors) - 1

    for name, mat, col, metal, rough, (V, N, F) in parts:
        # the parts are modelled Z-up (Setpiece's convention); glTF files are Y-up: (x, y, z) -> (x, z, -y)
        V = np.ascontiguousarray(np.stack([V[:, 0], V[:, 2], -V[:, 1]], 1)); N = np.ascontiguousarray(np.stack([N[:, 0], N[:, 2], -N[:, 1]], 1))
        p = add(V, 34962, 5126, "VEC3", True); n = add(N, 34962, 5126, "VEC3"); i = add(F.reshape(-1), 34963, 5125, "SCALAR")
        materials.append({"name": mat, "pbrMetallicRoughness": {"baseColorFactor": col, "metallicFactor": metal, "roughnessFactor": rough}})
        meshes.append({"name": name, "primitives": [{"attributes": {"POSITION": p, "NORMAL": n}, "indices": i, "material": len(materials) - 1}]})
        nodes.append({"name": name, "mesh": len(meshes) - 1})
    gltf = {"asset": {"version": "2.0", "generator": "setpiece tests/pkg_sample_model.py"}, "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}],
            "nodes": nodes, "meshes": meshes, "materials": materials, "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    while len(blob) % 4:
        blob.append(0)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(blob)))
        f.write(struct.pack("<II", len(js), 0x4E4F534A)); f.write(js)
        f.write(struct.pack("<II", len(blob), 0x004E4942)); f.write(bytes(blob))
    return path


def main(argv):
    out = argv[1] if len(argv) > 1 else os.path.join("out", "sample", "setpiece_sample.glb")
    parts = [("block", "steel_brushed", [0.55, 0.56, 0.58, 1], 1.0, 0.35, box(0.12, 0.08, 0.03, 0.015)),
             ("disc", "brass", [0.85, 0.65, 0.30, 1], 1.0, 0.25, cylinder(0.028, 0.012, 0.03, cx=-0.025)),
             ("ball", "walnut", [0.35, 0.20, 0.10, 1], 0.0, 0.5, sphere(0.02, 0.035, 0.0, 0.05))]
    write_glb(out, parts)
    print(json.dumps({"ok": True, "file": os.path.abspath(out), "bytes": os.path.getsize(out), "triangles": int(sum(len(p[5][2]) for p in parts))}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
