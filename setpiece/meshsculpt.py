"""
setpiece.meshsculpt -- a small programmatic mesh-sculpting toolkit ("digital clay" for scripts).

The workflow it supports is the one a human sculptor uses in ZBrush/Blender sculpt mode, but
driven by code instead of a stylus:

    masses (SDF primitives / closed meshes)  --voxel remesh-->  ONE watertight base mesh
    -> regional subdivision where detail is needed
    -> brush strokes (draw, inflate, move, crease, pinch, flatten, smooth), mirrored across X
    -> displacement layers (carved hair locks, chisel/rasp micro-texture)
    -> GLB export, and a tiny z-buffer preview renderer to LOOK at the result after each pass.

Conventions
-----------
* Units are metres, Z is up, a head/figure faces -Y (so "front view" looks along +Y), X is the
  subject's left/right axis and the symmetry plane is X = 0.
* A `Mesh` is just `v` (n,3 float64) and `f` (m,3 int32, counter-clockwise seen from outside) plus
  optional per-vertex scalar attributes in `mesh.attrs` (masks, layers). Attributes survive
  subdivision (they are interpolated).
* Signed fields are positive OUTSIDE, negative inside.

Quick tour
----------
    import setpiece.meshsculpt as ms

    # 1. masses -> base mesh
    g = ms.Grid(lo=(-.12,-.14,0), hi=(.12,.14,.30), voxel=0.002)
    X, Y, Z = g.coords()
    f = ms.sdf_ellipsoid(X, Y, Z, c=(0,0,.18), r=(.078,.10,.09))
    f = ms.smin(f, ms.sdf_capsule(X, Y, Z, a=(0,.02,0), b=(0,.02,.12), ra=.055, rb=.05), k=0.02)
    head = ms.mesh_from_field(f, g)                 # watertight, outward normals
    # (closed meshes can be fused the same way: ms.voxel_union([m1, m2], voxel=0.002))

    # 2. more triangles where the detail goes
    near_face = head.v[:,1] < -0.02
    head = ms.subdivide(head, mask=near_face)       # 1->4 inside the mask, conforming outside

    # 3. brushes
    sc = ms.Sculptor(head, symmetry=True)
    p = sc.project((0.03, -1, 0.17), direction=(0,1,0))      # hit the surface from the front
    sc.draw(p, radius=0.012, strength=0.004)                 # raise a cheekbone, both sides
    stroke = sc.path([(0.02,0,.12), (0.03,0,.10)], n=16, direction=(0,1,0))
    sc.crease(stroke, radius=0.004, depth=0.0015, pinch=0.4) # nasolabial fold, both sides
    sc.move(p, radius=0.03, delta=(0,0.004,0))               # push a region back
    sc.flatten(p, radius=0.02, strength=0.6)                 # plane change
    sc.smooth(p, radius=0.01, strength=0.5)

    # 4. fine surface: carved hair locks (root -> tip polylines on the surface), rasp texture
    ms.hair_locks(head, [dict(path=stroke, width=0.006, strands=4)], height=0.002, groove=0.0005)
    ms.micro_texture(head, amp=0.00012, scale=0.0012)
    ms.twist(head, angle=-0.1, z0=0.10, z1=0.14)             # pose: turn the head on the neck (do it last)

    # 5. look at it, export it
    ms.render_views(head, "progress_01.png", views=("front","34","profile"), size=800)
    ms.export_glb([dict(name="bust_portrait", mesh=head, material="marble_carrara")], "bust.glb")

Brush semantics (all take a single point OR a polyline (k,3) as `pos`; the brush acts on every
vertex within `radius` of the polyline, weighted by a falloff of the distance to it):
    draw      displace along the (area-averaged) surface normal of the touched region; +out / -in
    inflate   displace each vertex along its own normal
    move      translate by a vector (grab)
    crease    indent along the stroke with a sharp V profile and pinch the sides toward the line
    pinch     pull vertices toward the stroke line (sharpens ridges/valleys)
    flatten   pull vertices toward the best-fit plane of the region (clay-strips/planar look)
    smooth    Laplacian relaxation inside the region
`radius` and `strength` may be scalars or per-stroke-point arrays (interpolated along the stroke),
so strokes can taper.  With `symmetry=True` every stroke is repeated mirrored across X = 0.

Also in the box
---------------
    Sculptor.sphere_fit   project a masked region onto a sphere (eyeballs)
    Sculptor.project/path/snap/region   surface addressing: ray-drop from a view direction, smooth
                          strokes through control points, nearest vertex, vertices near a stroke
    Frame                 local (e.g. head-relative, millimetre) coordinates -> world
    carve_strokes         many grooves as one non-accumulating displacement layer
    hair_locks            overlapping tapered locks with strand grooves (max-composited relief)
    micro_texture / value_noise3   rasp/chisel texture
    mesh_sdf / surface_samples / voxel_union / reproject_detail   closed meshes -> one surface
    twist                 pose deformer (turn / tilt a head on its neck)
    lathe / heightfield_box / heightfield_from_mesh   turned socles, V-cut inscription tablets,
                          baking a mesh to a depth map
    render / render_views z-buffer preview: key light upper-left, shadow map, cavity shading

Lessons from the Caesar bust (models/bust_b/sculpt_bust.py is a complete worked example)
    * Get the big masses and proportions right in the SDF stage; brushes are for forms <= 3 cm.
    * Work coarse to fine: 2 mm base -> subdivide(mask) to 1 mm on the head -> 0.5 mm on eyes,
      mouth, nose, ears and hair. A crease needs ~4 vertices across its radius to read as sharp.
    * `draw` with a `direction` uses strength * direction: to carve INTO a surface give the
      outward direction and a negative strength (or the inward direction and a positive one).
    * Wide soft strokes first (radius 15-25 mm, 2-6 mm), then creases (radius 2-6 mm, 0.5-2.5 mm).
      Finish each crease area with a light `smooth` so nothing looks cut with a knife.
    * Render after every pass and look: sausage-like ridges mean a `draw` radius is too small for
      its strength; balls mean a `sphere` falloff where `smooth` was wanted.

Performance notes: everything is vectorised numpy + scipy cKDTree; a brush on a 500k-vertex mesh
costs ~50-100 ms.  The kd-tree is rebuilt lazily (only after the surface has moved by more than
`Mesh.TREE_SLACK`), normals are recomputed lazily.
"""
from __future__ import annotations

import math
import numpy as np
from scipy import sparse
from scipy.spatial import cKDTree

__all__ = [
    "Mesh", "load_obj", "subdivide", "smooth", "twist", "Grid", "sdf_ellipsoid", "sdf_sphere", "sdf_capsule",
    "sdf_box", "smin", "smax", "mesh_from_field", "mesh_sdf", "surface_samples", "voxel_union", "reproject_detail",
    "Frame", "Sculptor", "falloff", "polyline_resample", "catmull_rom", "dist_to_polyline",
    "carve_strokes", "hair_locks", "micro_texture", "value_noise3", "lathe", "heightfield_box",
    "heightfield_from_mesh", "export_glb", "render", "render_views", "VIEWS",
]


# ----------------------------------------------------------------------------------------------
# Mesh container
# ----------------------------------------------------------------------------------------------
class Mesh:
    """Triangle mesh: `v` (n,3) float64, `f` (m,3) int32, `attrs` {name: (n,) float array}."""

    TREE_SLACK = 0.002  # rebuild the kd-tree once vertices have moved further than this (metres)

    def __init__(self, v, f, attrs=None):
        self.v = np.ascontiguousarray(v, dtype=np.float64)
        self.f = np.ascontiguousarray(f, dtype=np.int32)
        self.attrs = dict(attrs or {})
        self._vn = None
        self._tree = None
        self._moved = 0.0
        self._inc = None
        self._adj = None

    # -- bookkeeping ---------------------------------------------------------------------------
    def copy(self):
        return Mesh(self.v.copy(), self.f.copy(), {k: a.copy() for k, a in self.attrs.items()})

    def touch(self, max_disp=np.inf):
        """Tell the mesh its vertices moved (by at most `max_disp`): invalidates cached normals/tree."""
        self._vn = None
        self._moved += float(max_disp)
        if self._moved > self.TREE_SLACK:
            self._tree = None

    @property
    def n(self):
        return len(self.v)

    def bounds(self):
        return self.v.min(0), self.v.max(0)

    # -- derived quantities --------------------------------------------------------------------
    def face_normals(self, normalize=True):
        a, b, c = self.v[self.f[:, 0]], self.v[self.f[:, 1]], self.v[self.f[:, 2]]
        n = np.cross(b - a, c - a)
        if normalize:
            n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-30)
        return n

    def _incidence(self):
        if self._inc is None:
            m = len(self.f)
            rows = self.f.ravel()
            cols = np.repeat(np.arange(m), 3)
            self._inc = sparse.csr_matrix((np.ones(3 * m), (rows, cols)), shape=(self.n, m))
        return self._inc

    def vertex_normals(self):
        """Area-weighted vertex normals (cached until the next `touch`)."""
        if self._vn is None:
            fn = self.face_normals(normalize=False)
            vn = self._incidence() @ fn
            vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-30)
            self._vn = vn
        return self._vn

    def tree(self):
        """cKDTree over vertices. May be slightly stale (<= TREE_SLACK); see `stale`."""
        if self._tree is None:
            self._tree = cKDTree(self.v)
            self._moved = 0.0
        return self._tree

    @property
    def stale(self):
        return self._moved

    def adjacency(self):
        """Row-normalised vertex adjacency (sparse n x n) for Laplacian smoothing."""
        if self._adj is None:
            f = self.f
            i = np.concatenate([f[:, 0], f[:, 1], f[:, 2], f[:, 1], f[:, 2], f[:, 0]])
            j = np.concatenate([f[:, 1], f[:, 2], f[:, 0], f[:, 0], f[:, 1], f[:, 2]])
            a = sparse.csr_matrix((np.ones(len(i)), (i, j)), shape=(self.n, self.n))
            a.data[:] = 1.0
            deg = np.asarray(a.sum(1)).ravel()
            self._adj = sparse.diags(1.0 / np.maximum(deg, 1)) @ a
        return self._adj

    def edges(self):
        """Unique undirected edges (k,2) and, per face, the 3 edge ids (m,3) for edges ab, bc, ca."""
        f = self.f.astype(np.int64)
        e = np.stack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]], 1).reshape(-1, 2)
        lo, hi = e.min(1), e.max(1)
        key = lo * self.n + hi
        uk, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
        ue = np.stack([uk // self.n, uk % self.n], 1)
        return ue, inv.reshape(-1, 3), cnt

    def is_watertight(self):
        _, _, cnt = self.edges()
        return bool(np.all(cnt == 2))

    def volume(self):
        a, b, c = self.v[self.f[:, 0]], self.v[self.f[:, 1]], self.v[self.f[:, 2]]
        return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)

    def mean_edge(self, mask=None):
        ue, _, _ = self.edges()
        if mask is not None:
            ue = ue[mask[ue[:, 0]] & mask[ue[:, 1]]]
        return float(np.linalg.norm(self.v[ue[:, 0]] - self.v[ue[:, 1]], axis=1).mean())

    def __repr__(self):
        return f"Mesh({self.n} verts, {len(self.f)} tris)"


def load_obj(path):
    """Minimal OBJ reader (v / f only, polygons fan-triangulated). Treats the file as plain data."""
    vs, fs = [], []
    with open(path, "r", errors="replace") as fh:
        for line in fh:
            if line.startswith("v "):
                p = line.split()
                vs.append((float(p[1]), float(p[2]), float(p[3])))
            elif line.startswith("f "):
                idx = [int(tok.split("/")[0]) - 1 for tok in line.split()[1:]]
                for k in range(1, len(idx) - 1):
                    fs.append((idx[0], idx[k], idx[k + 1]))
    return Mesh(np.array(vs), np.array(fs))


# ----------------------------------------------------------------------------------------------
# Subdivision and smoothing
# ----------------------------------------------------------------------------------------------
def subdivide(mesh, mask=None, loop=True):
    """Split triangles 1->4.

    mask=None : whole mesh; with loop=True this is true Loop subdivision (smooth limit surface,
                boundary edges handled with the crease rule).
    mask=(n,) bool per vertex : faces with ANY masked vertex are split 1->4; neighbouring faces are
                split 1->2 / 1->3 so the mesh stays conforming (watertight). New vertices use the
                Loop edge rule (smooth), old vertices stay where they are.
    Vertex attributes are interpolated. Returns a new Mesh.
    """
    v, f = mesh.v, mesh.f.astype(np.int64)
    n = len(v)
    ue, fe, cnt = mesh.edges()
    if mask is None:
        split = np.ones(len(ue), bool)
    else:
        fsel = np.asarray(mask, bool)[f].any(1)
        split = np.zeros(len(ue), bool)
        split[fe[fsel].ravel()] = True
    eid = np.full(len(ue), -1, np.int64)
    eid[split] = n + np.arange(int(split.sum()))
    a, b = ue[split, 0], ue[split, 1]
    mid = 0.5 * (v[a] + v[b])
    if loop:
        # opposite vertices of each edge (sum over adjacent faces)
        opp = np.zeros((len(ue), 3))
        for k in range(3):
            np.add.at(opp, fe[:, k], v[f[:, (k + 2) % 3]])
        interior = (cnt == 2)[split]
        mid_s = 0.375 * (v[a] + v[b]) + 0.125 * opp[split]
        mid = np.where(interior[:, None], mid_s, mid)
    newv = np.vstack([v, mid])
    if loop and mask is None:
        adj = mesh.adjacency()
        deg = np.diff(adj.indptr)
        beta = np.where(deg > 3, 3.0 / (8.0 * np.maximum(deg, 1)), 3.0 / 16.0)
        nb = adj @ v  # mean of neighbours
        moved = (1 - deg * beta)[:, None] * v + (deg * beta)[:, None] * nb
        bverts = np.zeros(n, bool)
        bverts[ue[cnt != 2].ravel()] = True
        newv[:n] = np.where(bverts[:, None], v, moved)
    attrs = {}
    for k_, arr in mesh.attrs.items():
        attrs[k_] = np.concatenate([arr, 0.5 * (arr[a] + arr[b])])
    m = eid[fe]  # (m,3) midpoint ids for ab, bc, ca or -1
    ns = (m >= 0).sum(1)
    out = [f[ns == 0]]
    # 3 splits
    s = ns == 3
    A, B, C = f[s, 0], f[s, 1], f[s, 2]
    ab, bc, ca = m[s, 0], m[s, 1], m[s, 2]
    out += [np.stack([A, ab, ca], 1), np.stack([B, bc, ab], 1), np.stack([C, ca, bc], 1), np.stack([ab, bc, ca], 1)]
    # 1 split: rotate so the split edge is ab
    s = ns == 1
    if s.any():
        r = np.argmax(m[s] >= 0, 1)
        fr = np.take_along_axis(f[s], (r[:, None] + np.arange(3)) % 3, 1)
        mr = np.take_along_axis(m[s], r[:, None], 1)[:, 0]
        out += [np.stack([fr[:, 0], mr, fr[:, 2]], 1), np.stack([mr, fr[:, 1], fr[:, 2]], 1)]
    # 2 splits: rotate so the UNSPLIT edge is ca (split edges are ab and bc)
    s = ns == 2
    if s.any():
        r = (np.argmax(m[s] < 0, 1) + 1) % 3
        fr = np.take_along_axis(f[s], (r[:, None] + np.arange(3)) % 3, 1)
        mr = np.take_along_axis(m[s], (r[:, None] + np.arange(3)) % 3, 1)
        A, B, C, ab, bc = fr[:, 0], fr[:, 1], fr[:, 2], mr[:, 0], mr[:, 1]
        out += [np.stack([ab, B, bc], 1), np.stack([A, ab, bc], 1), np.stack([A, bc, C], 1)]
    return Mesh(newv, np.vstack(out), attrs)


def smooth(mesh, iters=1, lam=0.5, mask=None, taubin=False):
    """Laplacian smoothing in place. `mask` (n,) in [0,1] scales the effect per vertex.
    taubin=True alternates a shrinking and an inflating step (volume-preserving low-pass)."""
    adj = mesh.adjacency()
    w = None if mask is None else np.asarray(mask, float)[:, None]
    v = mesh.v
    for _ in range(iters):
        for step in ((lam, -lam * 1.06) if taubin else (lam,)):
            d = adj @ v - v
            v = v + step * (d if w is None else d * w)
    mesh.v = v
    mesh.touch()
    return mesh


def twist(mesh, angle, z0, z1, pivot=(0.0, 0.0), tilt=0.0, nod=0.0):
    """Pose deformer: turn everything above z1 by `angle` radians about the vertical axis through
    `pivot` (x, y), blending smoothly from 0 at z0 to the full turn at z1 (a neck twist). Optional
    `tilt` (roll about the front-back axis) and `nod` (pitch about the left-right axis), pivoting at
    height z0. Use it last, after all symmetric sculpting, to break the frontal stiffness."""
    v = mesh.v
    t = np.clip((v[:, 2] - z0) / (z1 - z0), 0, 1)
    t = t * t * (3 - 2 * t)
    x = v[:, 0] - pivot[0]; y = v[:, 1] - pivot[1]; z = v[:, 2] - z0
    a = angle * t
    c, s_ = np.cos(a), np.sin(a)
    x, y = c * x - s_ * y, s_ * x + c * y
    r = tilt * t
    c, s_ = np.cos(r), np.sin(r)
    x, z = c * x + s_ * z, -s_ * x + c * z
    p = nod * t
    c, s_ = np.cos(p), np.sin(p)
    y, z = c * y - s_ * z, s_ * y + c * z
    mesh.v = np.stack([x + pivot[0], y + pivot[1], z + z0], 1)
    mesh.touch()
    return mesh


# ----------------------------------------------------------------------------------------------
# Signed-distance grid: masses, voxel remesh, union
# ----------------------------------------------------------------------------------------------
class Grid:
    """Regular voxel grid over [lo, hi] with spacing `voxel`. Fields are (nx, ny, nz) float32."""

    def __init__(self, lo, hi, voxel):
        self.lo = np.asarray(lo, float)
        self.voxel = float(voxel)
        self.shape = tuple(int(math.ceil((h - l) / voxel)) + 1 for l, h in zip(lo, hi))
        self.axes = [self.lo[i] + np.arange(self.shape[i]) * self.voxel for i in range(3)]

    def coords(self):
        """Broadcastable X, Y, Z (float32) so that f(X, Y, Z) evaluates a field on the grid."""
        x, y, z = (a.astype(np.float32) for a in self.axes)
        return x[:, None, None], y[None, :, None], z[None, None, :]

    def points(self):
        X, Y, Z = np.meshgrid(*self.axes, indexing="ij")
        return np.stack([X.ravel(), Y.ravel(), Z.ravel()], 1)


def sdf_ellipsoid(X, Y, Z, c, r):
    """Approximate signed distance to an axis-aligned ellipsoid (centre c, radii r)."""
    px, py, pz = X - c[0], Y - c[1], Z - c[2]
    k0 = np.sqrt((px / r[0]) ** 2 + (py / r[1]) ** 2 + (pz / r[2]) ** 2)
    k1 = np.sqrt((px / r[0] ** 2) ** 2 + (py / r[1] ** 2) ** 2 + (pz / r[2] ** 2) ** 2)
    return (k0 * (k0 - 1.0) / np.maximum(k1, 1e-9)).astype(np.float32)


def sdf_sphere(X, Y, Z, c, r):
    return (np.sqrt((X - c[0]) ** 2 + (Y - c[1]) ** 2 + (Z - c[2]) ** 2) - r).astype(np.float32)


def sdf_capsule(X, Y, Z, a, b, ra, rb=None):
    """Round cone / capsule from point a (radius ra) to point b (radius rb)."""
    rb = ra if rb is None else rb
    a = np.asarray(a, float); b = np.asarray(b, float)
    ab = b - a
    L2 = float(ab @ ab)
    px, py, pz = X - a[0], Y - a[1], Z - a[2]
    t = np.clip((px * ab[0] + py * ab[1] + pz * ab[2]) / L2, 0, 1)
    d = np.sqrt((px - t * ab[0]) ** 2 + (py - t * ab[1]) ** 2 + (pz - t * ab[2]) ** 2)
    return (d - (ra + (rb - ra) * t)).astype(np.float32)


def sdf_box(X, Y, Z, c, h, r=0.0):
    """Box with half-sizes h centred at c, rounded by r."""
    qx = np.abs(X - c[0]) - (h[0] - r); qy = np.abs(Y - c[1]) - (h[1] - r); qz = np.abs(Z - c[2]) - (h[2] - r)
    out = np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2 + np.maximum(qz, 0) ** 2)
    ins = np.minimum(np.maximum(qx, np.maximum(qy, qz)), 0)
    return (out + ins - r).astype(np.float32)


def smin(a, b, k):
    """Smooth union of two fields; k = blend radius (metres). k=0 -> hard min."""
    if k <= 0:
        return np.minimum(a, b)
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
    return (b + (a - b) * h - k * h * (1 - h)).astype(np.float32)


def smax(a, b, k):
    """Smooth intersection; subtract B from A with smax(A, -B, k)."""
    return -smin(-a, -b, k)


def mesh_from_field(field, grid, level=0.0):
    """Marching cubes on a Grid field (positive outside). Returns a welded, outward-facing Mesh."""
    from skimage.measure import marching_cubes
    v, f, _, _ = marching_cubes(np.ascontiguousarray(field, dtype=np.float32), level, spacing=(grid.voxel,) * 3)
    m = Mesh(v + grid.lo, f)
    if m.volume() < 0:
        m.f = m.f[:, ::-1].copy()
    return m


def surface_samples(mesh, spacing):
    """Points + normals covering the surface at least every `spacing` metres: the vertices, plus
    barycentric samples inside triangles that are larger than the spacing (coarse CAD-like parts)."""
    v, f = mesh.v, mesh.f
    P = [v]; N = [mesh.vertex_normals()]
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    fn = mesh.face_normals()
    emax = np.maximum(np.linalg.norm(b - a, axis=1), np.maximum(np.linalg.norm(c - b, axis=1), np.linalg.norm(a - c, axis=1)))
    nsub = np.minimum(np.ceil(emax / spacing).astype(int), 64)
    for n in np.unique(nsub[nsub > 1]):
        sel = np.nonzero(nsub == n)[0]
        i, j = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij")
        ok = (i + j) <= n
        u = (i[ok] / n)[None, :, None]; w = (j[ok] / n)[None, :, None]
        pts = a[sel][:, None, :] * (1 - u - w) + b[sel][:, None, :] * u + c[sel][:, None, :] * w
        P.append(pts.reshape(-1, 3)); N.append(np.repeat(fn[sel], pts.shape[1], axis=0))
    return np.vstack(P), np.vstack(N)


def mesh_sdf(mesh, pts, spacing=None, k=6):
    """Pseudo signed distance from points to a closed mesh, positive outside.
    The surface is represented by oriented samples (see `surface_samples`; pass `spacing` ~ your
    voxel size when the mesh has triangles larger than that). Magnitude = distance to the nearest
    sample (tangent-plane distance close to the surface); sign = distance-weighted vote of the k
    nearest oriented samples, which is robust at sharp edges."""
    if spacing is None:
        S, N = mesh.v, mesh.vertex_normals()
        tree = mesh.tree()
    else:
        S, N = surface_samples(mesh, spacing)
        tree = cKDTree(S)
    d, i = tree.query(pts, k=k, workers=-1)
    if k == 1:
        d = d[:, None]; i = i[:, None]
    dots = np.einsum("nkj,nkj->nk", pts[:, None, :] - S[i], N[i])
    w = 1.0 / (d * d + 1e-12)
    s = (dots * w).sum(1) / w.sum(1)
    plane = dots[:, 0]
    d0 = d[:, 0]
    h = spacing if spacing is not None else 2.0 * float(np.median(d0[d0 > 0])) if (d0 > 0).any() else 1.0
    near = d0 < 1.5 * h
    val = np.where(near & (np.sign(plane) == np.sign(s)), plane, np.sign(s) * d0)
    return val.astype(np.float32)


def voxel_union(meshes, voxel, blend=0.0, pad=None, smooth_sigma=0.0):
    """Boolean-free union: sample every closed mesh's signed distance on one grid, (smooth-)min
    them, and extract ONE watertight surface with marching cubes. Detail finer than ~2 voxels is
    lost; put it back with `reproject_detail` or re-sculpt it."""
    pad = 3 * voxel if pad is None else pad
    lo = np.min([m.v.min(0) for m in meshes], 0) - pad
    hi = np.max([m.v.max(0) for m in meshes], 0) + pad
    g = Grid(lo, hi, voxel)
    P = g.points()
    F = None
    for m in meshes:
        d = mesh_sdf(m, P, spacing=voxel).reshape(g.shape)
        F = d if F is None else smin(F, d, blend)
    if smooth_sigma > 0:
        from scipy.ndimage import gaussian_filter
        F = gaussian_filter(F, smooth_sigma)
    return mesh_from_field(F, g)


def reproject_detail(mesh, source, max_dist=None, strength=1.0):
    """Pull vertices of a (remeshed) `mesh` onto the surface of `source` (nearest-vertex tangent
    plane) to recover detail lost by voxel remeshing. Vertices further than max_dist are left."""
    d, i = source.tree().query(mesh.v, k=1, workers=-1)
    vn = source.vertex_normals()[i]
    off = np.einsum("ij,ij->i", source.v[i] - mesh.v, vn)
    ok = np.ones(len(d), bool) if max_dist is None else d < max_dist
    mesh.v[ok] += strength * off[ok, None] * vn[ok]
    mesh.touch()
    return mesh


# ----------------------------------------------------------------------------------------------
# Strokes, frames, falloffs
# ----------------------------------------------------------------------------------------------
class Frame:
    """A local coordinate frame (e.g. head-relative, in millimetres):
    Frame(origin=(0,0,0.5), unit=0.001).pt(30, -90, 12) -> world metres."""

    def __init__(self, origin=(0, 0, 0), x=(1, 0, 0), y=(0, 1, 0), z=(0, 0, 1), unit=1.0):
        self.o = np.asarray(origin, float)
        self.R = np.stack([np.asarray(x, float), np.asarray(y, float), np.asarray(z, float)], 1)
        self.unit = unit

    def pt(self, *p):
        p = np.asarray(p[0] if len(p) == 1 else p, float)
        return self.o + (p * self.unit) @ self.R.T

    def vec(self, *d):
        d = np.asarray(d[0] if len(d) == 1 else d, float)
        return (d * self.unit) @ self.R.T


def falloff(t, kind="smooth"):
    """Brush falloff of normalised distance t in [0,1] -> weight in [1,0].
    smooth: bell (default) | sphere: round dome | linear: cone | sharp: spike | const: flat"""
    t = np.clip(t, 0, 1)
    if kind == "smooth":
        return (1 - t * t) ** 2
    if kind == "sphere":
        return np.sqrt(1 - t * t)
    if kind == "linear":
        return 1 - t
    if kind == "sharp":
        return (1 - t) ** 2
    if kind == "const":
        return np.ones_like(t)
    if kind == "plateau":
        return np.where(t < 0.5, 1.0, (1 - ((t - 0.5) * 2) ** 2) ** 2)
    raise ValueError(kind)


def catmull_rom(ctrl, n=32):
    """Smooth curve through control points (k,3), resampled to n points."""
    P = np.asarray(ctrl, float)
    if len(P) < 3:
        return polyline_resample(P, n)
    Q = np.vstack([2 * P[0] - P[1], P, 2 * P[-1] - P[-2]])
    out = []
    per = max(4, int(math.ceil(4 * n / (len(P) - 1))))
    for i in range(len(P) - 1):
        p0, p1, p2, p3 = Q[i], Q[i + 1], Q[i + 2], Q[i + 3]
        t = np.linspace(0, 1, per, endpoint=False)[:, None]
        out.append(0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t ** 2 + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
    out.append(P[-1:])
    return polyline_resample(np.vstack(out), n)


def polyline_resample(P, n):
    P = np.asarray(P, float)
    if len(P) == 1:
        return P.copy()
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    s = np.concatenate([[0], np.cumsum(seg)])
    t = np.linspace(0, s[-1], n)
    return np.stack([np.interp(t, s, P[:, k]) for k in range(3)], 1)


def dist_to_polyline(X, P):
    """For points X (n,3) and polyline P (k,3): distance d (n,), arc parameter t in [0,1] (n,),
    closest points C (n,3), unit tangent at the closest point T (n,3)."""
    P = np.asarray(P, float)
    if len(P) == 1:
        d = np.linalg.norm(X - P[0], axis=1)
        return d, np.zeros(len(X)), np.repeat(P, len(X), 0), np.tile([0.0, 0, 1], (len(X), 1))
    A, B = P[:-1], P[1:]
    AB = B - A
    L = np.linalg.norm(AB, axis=1)
    cum = np.concatenate([[0], np.cumsum(L)])
    best = np.full(len(X), np.inf); bt = np.zeros(len(X)); bc = np.zeros((len(X), 3)); bT = np.zeros((len(X), 3))
    for i in range(len(A)):
        if L[i] < 1e-12:
            continue
        u = np.clip(((X - A[i]) @ AB[i]) / (L[i] ** 2), 0, 1)
        c = A[i] + u[:, None] * AB[i]
        d = np.linalg.norm(X - c, axis=1)
        m = d < best
        best[m] = d[m]; bt[m] = (cum[i] + u[m] * L[i]); bc[m] = c[m]; bT[m] = AB[i] / L[i]
    return best, bt / max(cum[-1], 1e-12), bc, bT


def _along(val, t):
    """Scalar or per-stroke-point array -> value at arc parameter t."""
    val = np.asarray(val, float)
    if val.ndim == 0:
        return float(val)
    return np.interp(t, np.linspace(0, 1, len(val)), val)


# ----------------------------------------------------------------------------------------------
# Sculptor: scripted brushes
# ----------------------------------------------------------------------------------------------
class Sculptor:
    """Scripted sculpting brushes on a Mesh (edits in place).

    symmetry=True mirrors every stroke across X=0 (strokes lying on the mid-line are applied once).
    All positions are world coordinates; use `project`/`path` to drop points onto the surface from
    a viewing direction ("the point you would click on in the front view"), and a `Frame` if you
    prefer head-relative millimetres.
    """

    def __init__(self, mesh, symmetry=True):
        self.m = mesh
        self.symmetry = symmetry
        self.log = []

    # -- addressing ----------------------------------------------------------------------------
    def project(self, p, direction=(0, 1, 0), tol=None, fallback=True):
        """First surface hit of the ray through point(s) `p` travelling along `direction`
        (default: looking from the front, +Y). p may be (3,) or (k,3). The component of p along
        the direction is ignored (the ray starts far in front)."""
        m = self.m
        P = np.atleast_2d(np.asarray(p, float))
        d = np.asarray(direction, float); d = d / np.linalg.norm(d)
        tol = tol or 1.6 * getattr(m, "_proj_tol", 0.002)
        V = m.v
        vn = m.vertex_normals()
        facing = (vn @ d) < 0.15
        Vf = V[facing]
        tv = Vf @ d
        perp_v = Vf - tv[:, None] * d
        out = np.empty_like(P)
        for i, q in enumerate(P):
            qp = q - (q @ d) * d
            r2 = ((perp_v - qp) ** 2).sum(1)
            c = r2 < tol * tol
            if not c.any():
                if not fallback:
                    out[i] = np.nan
                    continue
                j = np.argmin(r2 + 1e-3 * (tv - tv.min()) ** 2)
                out[i] = Vf[j]
                continue
            tc = tv[c]
            t0 = tc.min()
            near = tc < t0 + 2 * tol
            w = 1.0 / (r2[c][near] + (0.25 * tol) ** 2)
            out[i] = qp + d * float((tc[near] * w).sum() / w.sum())
        return out[0] if np.ndim(p) == 1 else out

    def path(self, ctrl, n=24, direction=(0, 1, 0), lift=0.0):
        """Smooth stroke through control points, resampled to n points and projected onto the
        surface along `direction` (None = keep the points as given)."""
        P = catmull_rom(ctrl, n)
        if direction is not None:
            P = self.project(P, direction)
            if lift:
                P = P - lift * np.asarray(direction, float)
        return P

    def snap(self, p):
        """Nearest mesh vertex position to point(s) p."""
        _, i = self.m.tree().query(np.asarray(p, float))
        return self.m.v[i]

    # -- region query --------------------------------------------------------------------------
    def region(self, pos, radius):
        """Vertices within `radius` (scalar or max of array) of a point/polyline.
        Returns idx, d (distance), t (arc parameter 0..1), C (closest stroke point), T (tangent)."""
        m = self.m
        P = np.atleast_2d(np.asarray(pos, float))
        rmax = float(np.max(radius))
        if len(P) > 1:
            L = np.linalg.norm(np.diff(P, axis=0), axis=1).sum()
            S = polyline_resample(P, max(2, int(L / (0.5 * rmax)) + 2))
        else:
            S = P
        hits = m.tree().query_ball_point(S, rmax * 1.12 + m.stale)
        idx = np.unique(np.concatenate([np.asarray(h, dtype=np.int64) for h in hits])) if len(hits) else np.zeros(0, np.int64)
        if len(idx) == 0:
            z = np.zeros(0)
            return idx, z, z, np.zeros((0, 3)), np.zeros((0, 3))
        d, t, C, T = dist_to_polyline(m.v[idx], P)
        r = _along(radius, t)
        keep = d < r
        return idx[keep], d[keep], t[keep], C[keep], T[keep]

    def _each(self, pos, vec=None):
        """Yield (stroke, vec) for the stroke and (if symmetry) its X-mirror."""
        P = np.atleast_2d(np.asarray(pos, float))
        yield P, (None if vec is None else np.asarray(vec, float))
        if self.symmetry and np.abs(P[:, 0]).max() > 1e-5:
            Pm = P * [-1, 1, 1]
            yield Pm, (None if vec is None else np.asarray(vec, float) * [-1, 1, 1])

    def _apply(self, idx, disp):
        if len(idx):
            self.m.v[idx] += disp
            self.m.touch(float(np.abs(disp).max()) * 1.8)

    # -- brushes -------------------------------------------------------------------------------
    def draw(self, pos, radius, strength, fall="smooth", direction=None, mask=None):
        """Raise (strength>0) or carve (strength<0) by `strength` metres at the stroke centre,
        along the average normal of the touched region (or an explicit `direction`)."""
        for P, dvec in self._each(pos, direction):
            idx, d, t, C, T = self.region(P, radius)
            if not len(idx):
                continue
            w = falloff(d / _along(radius, t), fall) * _along(strength, t)
            if mask is not None:
                w = w * mask[idx]
            if dvec is None:
                n = self.m.vertex_normals()[idx]
                # blend per-vertex normal with region normal for stability
                navg = (n * np.abs(w)[:, None]).sum(0); navg /= max(np.linalg.norm(navg), 1e-12)
                n = 0.5 * n + 0.5 * navg
                n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
            else:
                n = dvec / np.linalg.norm(dvec)
            self._apply(idx, w[:, None] * n)
        return self

    def inflate(self, pos, radius, strength, fall="smooth", mask=None):
        """Displace each vertex along its own normal (puff up / deflate)."""
        for P, _ in self._each(pos):
            idx, d, t, C, T = self.region(P, radius)
            if not len(idx):
                continue
            w = falloff(d / _along(radius, t), fall) * _along(strength, t)
            if mask is not None:
                w = w * mask[idx]
            self._apply(idx, w[:, None] * self.m.vertex_normals()[idx])
        return self

    def move(self, pos, radius, delta, fall="smooth", mask=None):
        """Grab: translate the region by `delta` (metres vector) with falloff."""
        for P, dv in self._each(pos, delta):
            idx, d, t, C, T = self.region(P, radius)
            if not len(idx):
                continue
            w = falloff(d / _along(radius, t), fall)
            if mask is not None:
                w = w * mask[idx]
            self._apply(idx, w[:, None] * dv)
        return self

    def crease(self, pos, radius, depth, pinch=0.3, fall="sharp", direction=None, mask=None):
        """Cut a crease along the stroke: indent by `depth` (V-shaped profile) and pinch the
        flanks toward the line by `pinch` (0..1 fraction of their distance). depth<0 makes a ridge."""
        for P, dvec in self._each(pos, direction):
            idx, d, t, C, T = self.region(P, radius)
            if not len(idx):
                continue
            r = _along(radius, t)
            w = falloff(d / r, fall)
            ends = np.clip(np.minimum(t, 1 - t) * 6.0, 0, 1) if len(P) > 1 else 1.0  # fade stroke ends
            w = w * ends
            if mask is not None:
                w = w * mask[idx]
            n = self.m.vertex_normals()[idx] if dvec is None else dvec / np.linalg.norm(dvec)
            disp = -(w * _along(depth, t))[:, None] * n
            if pinch:
                toward = C - self.m.v[idx]
                if dvec is None:
                    toward -= np.einsum("ij,ij->i", toward, n)[:, None] * n
                else:
                    toward -= (toward @ n)[:, None] * n
                disp += toward * (pinch * falloff(d / r, "smooth") * (d / r) * ends if np.ndim(ends) else pinch * falloff(d / r, "smooth") * (d / r))[:, None]
            self._apply(idx, disp)
        return self

    def pinch(self, pos, radius, strength=0.5, fall="smooth"):
        """Pull vertices toward the stroke line by `strength` (fraction of their distance)."""
        for P, _ in self._each(pos):
            idx, d, t, C, T = self.region(P, radius)
            if not len(idx):
                continue
            w = falloff(d / _along(radius, t), fall) * _along(strength, t)
            self._apply(idx, (C - self.m.v[idx]) * w[:, None])
        return self

    def flatten(self, pos, radius, strength=0.5, fall="smooth", normal=None, offset=0.0):
        """Clay-strips / flatten: pull the region toward its weighted best-fit plane (plane normal
        = average normal, or `normal`), optionally offset along the normal (metres)."""
        for P, nv in self._each(pos, normal):
            idx, d, t, C, T = self.region(P, radius)
            if not len(idx):
                continue
            w = falloff(d / _along(radius, t), fall)
            X = self.m.v[idx]
            c = (X * w[:, None]).sum(0) / w.sum()
            if nv is None:
                n = (self.m.vertex_normals()[idx] * w[:, None]).sum(0)
            else:
                n = nv
            n = n / np.linalg.norm(n)
            h = (X - c) @ n - offset
            self._apply(idx, -(h * w * _along(strength, t))[:, None] * n)
        return self

    clay_strips = flatten   # alias: repeated flatten strokes with offset>0 build up planar strips of clay

    def smooth(self, pos, radius, strength=0.5, iters=2, fall="smooth"):
        """Laplacian relaxation inside the brush."""
        adj = self.m.adjacency()
        for P, _ in self._each(pos):
            idx, d, t, C, T = self.region(P, radius)
            if not len(idx):
                continue
            w = (falloff(d / _along(radius, t), fall) * _along(strength, t))[:, None]
            sub = adj[idx]
            for _ in range(iters):
                self.m.v[idx] += w * (sub @ self.m.v - self.m.v[idx])
            self.m.touch(0.0005)
        return self

    def sphere_fit(self, pos, radius, centre, sphere_r, strength=1.0, fall="plateau", mask=None):
        """Project the region onto a sphere (centre, sphere_r): eyeballs, domes."""
        for P, c in self._each(pos, centre):
            idx, d, t, C, T = self.region(P, radius)
            if not len(idx):
                continue
            w = falloff(d / _along(radius, t), fall) * strength
            if mask is not None:
                w = w * mask[idx]
            X = self.m.v[idx] - c
            L = np.linalg.norm(X, axis=1, keepdims=True)
            target = c + X / np.maximum(L, 1e-12) * sphere_r
            self._apply(idx, (target - self.m.v[idx]) * w[:, None])
        return self


# ----------------------------------------------------------------------------------------------
# Displacement layers
# ----------------------------------------------------------------------------------------------
def carve_strokes(mesh, strokes, width, depth, profile="v", mask=None, apply=True):
    """Carve grooves along many polylines as ONE displacement layer (grooves do not accumulate
    where they overlap: the deepest wins). width = half-width of the groove (scalar or per-stroke
    list), depth>0 carves, depth<0 raises ridges. profile: 'v' | 'u'. Returns the layer (n,)."""
    layer = np.zeros(mesh.n)
    sc = Sculptor(mesh, symmetry=False)
    for k, P in enumerate(strokes):
        w = width[k] if isinstance(width, (list, tuple)) else width
        dp = depth[k] if isinstance(depth, (list, tuple)) else depth
        idx, d, t, C, T = sc.region(P, w)
        if not len(idx):
            continue
        x = d / _along(w, t)
        h = (1 - x) if profile == "v" else (1 - x * x) ** 2
        h = h * np.clip(np.minimum(t, 1 - t) * 8, 0, 1) * _along(dp, t)
        if np.mean(dp) >= 0:
            layer[idx] = np.maximum(layer[idx], h)
        else:
            layer[idx] = np.minimum(layer[idx], h)
    if mask is not None:
        layer *= mask
    if apply:
        mesh.v -= layer[:, None] * mesh.vertex_normals()
        mesh.touch()
    return layer


def hair_locks(mesh, locks, height=0.002, strands=3, groove=0.0006, mask=None, apply=True, seed=0):
    """Carved hair as overlapping flat locks.

    locks: list of dict(path=(k,3) polyline on the surface from root to tip, width=half-width m).
    Each lock is a low relief strip that tapers to a point at the tip, rises from root to tip (so
    tips overlap the roots of the next row like shingles), has a rounded cross-section with steep
    sides, and `strands` engraved grooves running along it. Overlaps resolve by max height.
    Returns the layer; with apply=True displaces the mesh along its normals."""
    rng = np.random.default_rng(seed)
    layer = np.zeros(mesh.n)
    sc = Sculptor(mesh, symmetry=False)
    vn = mesh.vertex_normals()
    for lk in locks:
        P = np.asarray(lk["path"], float)
        w0 = lk["width"]
        idx, d, t, C, T = sc.region(P, w0 * 1.05)
        if len(idx) < 3:
            continue
        side = np.einsum("ij,ij->i", np.cross(T, vn[idx]), mesh.v[idx] - C)
        wt = w0 * np.clip(1.0 - t ** 3.2, 0.0, 1) ** 0.8 * np.clip(0.60 + t * 2.2, 0, 1)  # narrower root, pointed tip
        x = np.clip(np.abs(side) / np.maximum(wt, 1e-9), 0, 2)
        inside = x < 1
        body = np.where(inside, (1 - np.minimum(x, 1) ** 3) ** 0.6, 0.0)
        rise = lk.get("height", height) * (0.25 + 0.75 * np.sin(np.clip(t, 0, 1) * math.pi * 0.60))
        ns = lk.get("strands", strands)
        ph = lk.get("phase", rng.uniform(0, 1))
        g = (0.5 + 0.5 * np.cos(2 * math.pi * (ns * (side / np.maximum(wt, 1e-9)) * 0.5 + ph))) ** 5
        h = body * rise - groove * g * np.minimum(body * 1.5, 1.0)
        h = np.where(inside, h, 0.0)
        cur = layer[idx]
        better = h > cur
        cur[better] = h[better]
        layer[idx] = cur
    if mask is not None:
        layer *= mask
    if apply:
        mesh.v += layer[:, None] * vn
        mesh.touch()
    return layer


def _hash3(i, j, k, seed):
    h = (i * 374761393 + j * 668265263 + k * 2147483647 + seed * 974711) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((h ^ (h >> 16)) & 0xFFFFFF) / float(0xFFFFFF)


def value_noise3(P, scale, seed=0):
    """Smooth value noise in [-1,1] at points P (n,3); `scale` = feature size in metres
    (scalar or 3-vector for anisotropic, chisel-like streaks)."""
    Q = P / np.asarray(scale, float)
    I = np.floor(Q).astype(np.int64)
    F = Q - I
    F = F * F * (3 - 2 * F)
    out = np.zeros(len(P))
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                w = (F[:, 0] if dx else 1 - F[:, 0]) * (F[:, 1] if dy else 1 - F[:, 1]) * (F[:, 2] if dz else 1 - F[:, 2])
                out += w * _hash3(I[:, 0] + dx, I[:, 1] + dy, I[:, 2] + dz, seed)
    return out * 2 - 1


def micro_texture(mesh, amp=0.00012, scale=0.0012, mask=None, seed=1, streak=3.0, apply=True):
    """Chisel/rasp micro-texture: two octaves of fine noise plus anisotropic streaks (rasp marks
    running diagonally), displaced along the normals. amp = peak amplitude in metres."""
    v = mesh.v
    n1 = value_noise3(v, scale, seed)
    n2 = value_noise3(v, scale * 0.45, seed + 7)
    # rasp streaks: rotate into a diagonal frame, stretch along one axis
    c, s = math.cos(0.7), math.sin(0.7)
    R = np.stack([c * v[:, 0] + s * v[:, 2], v[:, 1], -s * v[:, 0] + c * v[:, 2]], 1)
    n3 = value_noise3(R, (scale * streak * 2.5, scale * 0.8, scale * 0.6), seed + 13)
    layer = amp * (0.5 * n1 + 0.25 * n2 + 0.45 * n3)
    if mask is not None:
        layer = layer * mask
    if apply:
        mesh.v += layer[:, None] * mesh.vertex_normals()
        mesh.touch()
    return layer


# ----------------------------------------------------------------------------------------------
# Hard-surface helpers (socle, inscription tablet)
# ----------------------------------------------------------------------------------------------
def lathe(profile, segs=96):
    """Revolve an (r, z) profile (listed bottom to top) around Z into a closed solid."""
    prof = np.asarray(profile, float)
    k = len(prof)
    ang = np.linspace(0, 2 * math.pi, segs, endpoint=False)
    V = np.stack([np.outer(prof[:, 0], np.cos(ang)), np.outer(prof[:, 0], np.sin(ang)), np.repeat(prof[:, 1:2], segs, 1)], 2).reshape(-1, 3)
    F = []
    j = np.arange(segs); j2 = (j + 1) % segs
    for i in range(k - 1):
        a = i * segs + j; b = i * segs + j2; c = (i + 1) * segs + j2; d = (i + 1) * segs + j
        F += [np.stack([a, b, c], 1), np.stack([a, c, d], 1)]
    cb = len(V); ct = cb + 1
    V = np.vstack([V, [[0, 0, prof[0, 1]], [0, 0, prof[-1, 1]]]])
    F.append(np.stack([np.full(segs, cb), j2, j], 1))
    top = (k - 1) * segs
    F.append(np.stack([np.full(segs, ct), top + j, top + j2], 1))
    m = Mesh(V, np.vstack(F))
    if m.volume() < 0:
        m.f = m.f[:, ::-1].copy()
    return m


def heightfield_box(H, x0, x1, z0, z1, y_front, y_back):
    """Closed slab whose FRONT face (facing -Y, at y_front) carries a height map H (nz, nx):
    positive H cuts INTO the slab (toward +Y). H[0] is the top row (z1). Used for V-cut
    inscriptions: H = min(distance_inside_letter * slope, max_depth)."""
    nz, nx = H.shape
    xs = np.linspace(x0, x1, nx); zs = np.linspace(z1, z0, nz)
    X, Z = np.meshgrid(xs, zs)
    Vf = np.stack([X.ravel(), (y_front + H).ravel(), Z.ravel()], 1)
    idx = np.arange(nz * nx).reshape(nz, nx)
    a, b, c, d = idx[:-1, :-1].ravel(), idx[:-1, 1:].ravel(), idx[1:, 1:].ravel(), idx[1:, :-1].ravel()
    F = [np.stack([a, b, c], 1), np.stack([a, c, d], 1)]
    loop = np.concatenate([idx[0, :-1], idx[:-1, -1], idx[-1, :0:-1], idx[:0:-1, 0]])
    nb = len(loop)
    Vb = Vf[loop].copy(); Vb[:, 1] = y_back
    b0 = len(Vf)
    cidx = b0 + nb
    V = np.vstack([Vf, Vb, [[0.5 * (x0 + x1), y_back, 0.5 * (z0 + z1)]]])
    k = np.arange(nb); k2 = (k + 1) % nb
    F += [np.stack([loop[k], b0 + k, b0 + k2], 1), np.stack([loop[k], b0 + k2, loop[k2]], 1)]
    F.append(np.stack([np.full(nb, cidx), b0 + k2, b0 + k], 1))
    m = Mesh(V, np.vstack(F))
    if m.volume() < 0:
        m.f = m.f[:, ::-1].copy()
    return m


# ----------------------------------------------------------------------------------------------
# Rasteriser (shared by the preview renderer and heightfield baking)
# ----------------------------------------------------------------------------------------------
def _rasterize(sx, sy, sz, faces, W, H, cull=True):
    """Z-buffer rasteriser. sx, sy in pixels, sz = depth (smaller = nearer), per vertex.
    Returns tri (H,W) int32 (-1 = empty), b0, b1 (H,W) barycentrics, depth (H,W)."""
    f = faces
    X = sx[f]; Y = sy[f]; Zd = sz[f]
    area = (X[:, 1] - X[:, 0]) * (Y[:, 2] - Y[:, 0]) - (X[:, 2] - X[:, 0]) * (Y[:, 1] - Y[:, 0])
    keep = np.abs(area) > 1e-12
    if cull:
        keep &= area < 0  # y is flipped on screen: CCW in world -> negative area here
    xmin = np.clip(np.floor(X.min(1)).astype(np.int64), 0, W - 1); xmax = np.clip(np.ceil(X.max(1)).astype(np.int64), 0, W - 1)
    ymin = np.clip(np.floor(Y.min(1)).astype(np.int64), 0, H - 1); ymax = np.clip(np.ceil(Y.max(1)).astype(np.int64), 0, H - 1)
    keep &= (X.max(1) >= 0) & (X.min(1) < W) & (Y.max(1) >= 0) & (Y.min(1) < H)
    bw = xmax - xmin + 1; bh = ymax - ymin + 1
    K = np.maximum(bw, bh)
    zbuf = np.full(H * W, np.inf); tri = np.full(H * W, -1, np.int32)
    B0 = np.zeros(H * W, np.float32); B1 = np.zeros(H * W, np.float32)
    lo = 1
    while True:
        hi = max(lo, 2 * (lo - 1)) if lo > 1 else 1
        sel = np.nonzero(keep & (K >= lo) & (K <= hi))[0]
        if len(sel):
            x0, y0, x1, y1, x2, y2 = X[sel, 0], Y[sel, 0], X[sel, 1], Y[sel, 1], X[sel, 2], Y[sel, 2]
            ar = area[sel]; z0, z1, z2 = Zd[sel, 0], Zd[sel, 1], Zd[sel, 2]
            bxs, bys, bws, bhs = xmin[sel], ymin[sel], bw[sel], bh[sel]
            for dy in range(hi):
                for dx in range(hi):
                    ok = (dx < bws) & (dy < bhs)
                    if not ok.any():
                        continue
                    px = bxs + dx; py = bys + dy
                    cx = px + 0.5; cy = py + 0.5
                    w0 = ((x1 - cx) * (y2 - cy) - (x2 - cx) * (y1 - cy)) / ar
                    w1 = ((x2 - cx) * (y0 - cy) - (x0 - cx) * (y2 - cy)) / ar
                    w2 = 1 - w0 - w1
                    ins = ok & (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
                    if not ins.any():
                        continue
                    ii = np.nonzero(ins)[0]
                    z = w0[ii] * z0[ii] + w1[ii] * z1[ii] + w2[ii] * z2[ii]
                    pix = py[ii] * W + px[ii]
                    c = z < zbuf[pix]
                    ii, z, pix = ii[c], z[c], pix[c]
                    o = np.argsort(-z, kind="stable")
                    ii, z, pix = ii[o], z[o], pix[o]
                    zbuf[pix] = z; tri[pix] = sel[ii]; B0[pix] = w0[ii]; B1[pix] = w1[ii]
        if hi >= max(W, H):
            break
        lo = hi + 1
    return tri.reshape(H, W), B0.reshape(H, W), B1.reshape(H, W), zbuf.reshape(H, W)


def heightfield_from_mesh(mesh, u_axis, v_axis, d_axis, lo, hi, res, cull=False):
    """Bake a mesh into a depth map seen along `d_axis` (nearest surface wins).
    Returns D (nv, nu) with NaN where nothing is hit, plus the u and v coordinate arrays.
    Row 0 is v = lo[1]."""
    u = mesh.v @ np.asarray(u_axis, float); v = mesh.v @ np.asarray(v_axis, float); d = mesh.v @ np.asarray(d_axis, float)
    W = int(round((hi[0] - lo[0]) / res)); H = int(round((hi[1] - lo[1]) / res))
    tri, b0, b1, z = _rasterize((u - lo[0]) / res, (v - lo[1]) / res, d, mesh.f, W, H, cull=cull)
    z = np.where(tri >= 0, z, np.nan)
    return z, lo[0] + (np.arange(W) + 0.5) * res, lo[1] + (np.arange(H) + 0.5) * res


# ----------------------------------------------------------------------------------------------
# Preview renderer
# ----------------------------------------------------------------------------------------------
VIEWS = {  # camera viewing direction (the way the camera looks), for a subject facing -Y
    "front": (0, 1, 0), "back": (0, -1, 0), "profile": (1, 0, 0), "profile_r": (-1, 0, 0),
    "34": (0.62, 0.78, 0.0), "34_r": (-0.62, 0.78, 0.0), "top": (0, 0.05, -1), "under": (0, 0.6, 0.8),
    "34_back": (0.62, -0.78, 0),
}


def render(meshes, view="front", size=800, bounds=None, light=(-0.55, -0.6, 0.6), shadows=True,
           cavity=0.5, colors=None, bg=(38, 40, 46), margin=0.06):
    """Orthographic z-buffer preview with smooth normals, a key light from upper-left, soft fill,
    optional shadow map and depth-cavity darkening. Returns a PIL.Image.

    meshes: Mesh or list of Mesh. view: name in VIEWS or a direction vector. bounds: (lo, hi) world
    box to frame (default: everything) -- pass a head-sized box for close-ups."""
    from PIL import Image
    if isinstance(meshes, Mesh):
        meshes = [meshes]
    colors = colors or [(0.86, 0.85, 0.82)] * len(meshes)
    V = np.vstack([m.v for m in meshes])
    off = np.cumsum([0] + [m.n for m in meshes])
    F = np.vstack([m.f.astype(np.int64) + off[i] for i, m in enumerate(meshes)])
    N = np.vstack([m.vertex_normals() for m in meshes])
    col = np.vstack([np.tile(colors[i], (len(m.f), 1)) for i, m in enumerate(meshes)])
    d = np.asarray(VIEWS[view] if isinstance(view, str) else view, float); d /= np.linalg.norm(d)
    up = np.array([0, 0, 1.0]) if abs(d[2]) < 0.95 else np.array([0, 1.0, 0])
    right = np.cross(d, up); right /= np.linalg.norm(right)
    upv = np.cross(right, d)
    if bounds is None:
        lo, hi = V.min(0), V.max(0)
    else:
        lo, hi = np.asarray(bounds[0], float), np.asarray(bounds[1], float)
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    cu, cv = corners @ right, corners @ upv
    ext = max(cu.max() - cu.min(), cv.max() - cv.min()) * (1 + 2 * margin)
    scale = size / ext
    cx, cy = 0.5 * (cu.max() + cu.min()), 0.5 * (cv.max() + cv.min())
    sx = (V @ right - cx) * scale + size / 2
    sy = size / 2 - (V @ upv - cy) * scale
    sz = V @ d
    tri, b0, b1, z = _rasterize(sx, sy, sz, F, size, size)
    hit = tri >= 0
    t = tri[hit]
    w0 = b0[hit][:, None]; w1 = b1[hit][:, None]; w2 = 1 - w0 - w1
    n = w0 * N[F[t, 0]] + w1 * N[F[t, 1]] + w2 * N[F[t, 2]]
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    # light is given in VIEW space (x right, y toward camera... ) -> build from camera basis so the
    # key always comes from upper-left of the image
    lv = np.asarray(light, float)
    L = lv[0] * right + lv[1] * d + lv[2] * upv
    L /= np.linalg.norm(L)
    Ldir = L  # direction from surface toward the light
    ndl = n @ Ldir
    key = np.clip(ndl, 0, 1)
    if shadows:
        ld = -Ldir
        lup = np.array([0, 0, 1.0]) if abs(ld[2]) < 0.95 else np.array([0, 1.0, 0])
        lr = np.cross(ld, lup); lr /= np.linalg.norm(lr); lu = np.cross(lr, ld)
        pu, pv, pd = V @ lr, V @ lu, V @ ld
        ssz = int(size * 1.25)
        sscale = ssz / (max(pu.max() - pu.min(), pv.max() - pv.min()) * 1.02)
        lsx = (pu - 0.5 * (pu.max() + pu.min())) * sscale + ssz / 2
        lsy = ssz / 2 - (pv - 0.5 * (pv.max() + pv.min())) * sscale
        _, _, _, lz = _rasterize(lsx, lsy, pd, F, ssz, ssz, cull=False)
        Pw = w0 * V[F[t, 0]] + w1 * V[F[t, 1]] + w2 * V[F[t, 2]]
        qx = np.clip(((Pw @ lr - 0.5 * (pu.max() + pu.min())) * sscale + ssz / 2).astype(int), 0, ssz - 1)
        qy = np.clip((ssz / 2 - (Pw @ lu - 0.5 * (pv.max() + pv.min())) * sscale).astype(int), 0, ssz - 1)
        bias = (2.5 / sscale + 0.0012) / np.clip(ndl, 0.12, 1.0)      # slope-scaled: no acne at grazing angles
        lit = np.zeros(len(t))
        for ox in (-1, 0, 1):
            for oy in (-1, 0, 1):
                lit += (Pw @ ld) <= lz[np.clip(qy + oy, 0, ssz - 1), np.clip(qx + ox, 0, ssz - 1)] + bias
        key = key * (lit / 9.0)
    fill = np.clip(n @ (0.6 * right - 0.5 * d + 0.2 * upv) / 0.81, 0, 1)
    sky = 0.5 + 0.5 * (n @ upv)
    rim = np.clip(1 + (n @ d), 0, 1) ** 3
    shade = 0.80 * key + 0.16 * fill + 0.16 * sky + 0.10 * rim + 0.04
    if cavity:
        from scipy.ndimage import gaussian_filter
        zz = np.where(hit, z, np.nan)
        zf = np.where(hit, z, np.nanmax(zz) if hit.any() else 0)
        blur = gaussian_filter(zf, size / 160.0)
        cav = np.clip((zf - blur) * scale / (size / 160.0), -1.5, 1.5)[hit]  # >0: recessed
        shade = shade * (1 - cavity * 0.22 * np.clip(cav, 0, 1.5)) + cavity * 0.05 * np.clip(-cav, 0, 1)
    rgb = np.clip(shade[:, None] * col[t], 0, 1) ** (1 / 1.9)
    img = np.empty((size, size, 3), np.uint8)
    grad = np.linspace(1.15, 0.8, size)[:, None, None]
    img[:] = np.clip(np.array(bg)[None, None, :] * grad, 0, 255)
    img[hit] = (rgb * 255).astype(np.uint8)
    return Image.fromarray(img)


def render_views(meshes, path=None, views=("front", "34", "profile"), size=800, bounds=None, **kw):
    """Render several views side by side into one image (saved to `path` if given)."""
    from PIL import Image
    ims = [render(meshes, v, size=size, bounds=bounds, **kw) for v in views]
    sheet = Image.new("RGB", (size * len(ims), size))
    for i, im in enumerate(ims):
        sheet.paste(im, (i * size, 0))
    if path:
        sheet.save(path)
    return sheet


# ----------------------------------------------------------------------------------------------
# GLB export
# ----------------------------------------------------------------------------------------------
def export_glb(parts, path):
    """Write a GLB with one node per part.

    parts: list of dict(name=..., mesh=Mesh, material="marble_carrara", color=(r,g,b[,a]) 0..1,
    roughness=0.5, metallic=0.0, normals=True). Modeling coordinates are Z-up; glTF is Y-up, so
    vertices are converted (x, y, z) -> (x, z, -y)."""
    import trimesh
    scene = trimesh.Scene()
    mats = {}
    for p in parts:
        m = p["mesh"]
        v = np.stack([m.v[:, 0], m.v[:, 2], -m.v[:, 1]], 1)
        tm = trimesh.Trimesh(vertices=v, faces=m.f, process=False)
        if p.get("normals", True):
            vn = m.vertex_normals()
            tm.vertex_normals = np.stack([vn[:, 0], vn[:, 2], -vn[:, 1]], 1)
        name = p.get("material", "default")
        if name not in mats:
            c = list(p.get("color", (0.9, 0.89, 0.86))) + [1.0]
            mats[name] = trimesh.visual.material.PBRMaterial(
                name=name, baseColorFactor=[int(255 * x) for x in c[:4]],
                metallicFactor=p.get("metallic", 0.0), roughnessFactor=p.get("roughness", 0.5))
        tm.visual = trimesh.visual.TextureVisuals(material=mats[name])
        scene.add_geometry(tm, node_name=p["name"], geom_name=p["name"])
    scene.export(path)
    return path
