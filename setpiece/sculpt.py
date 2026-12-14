"""setpiece.sculpt : implicit-surface (signed distance field) sculpting toolkit.

Organic shapes (faces, drapery, hair) need smooth blends that polygon CSG cannot give.
Here a solid is a function d(p): negative inside, positive outside, ~metres to the surface.
You compose such functions, then `mesh()` extracts a watertight triangle mesh.

QUICK START
    from setpiece import sculpt as S
    head = S.ellipsoid((.077, .10, .086), (0, .01, .036))
    jaw  = S.tube([(0, -.09, -.10), (.05, -.01, -.08)], [.016, .012]).mirror_x()
    s    = head.union(jaw, k=.02)                     # k = blend radius in metres
    s    = s.cut(S.ellipsoid((.019, .016, .013), (.032, -.088, 0)).mirror_x(), k=.008)
    s    = s.carve(S.groove([(0, -.106, -.07), (.027, -.09, -.072)], width=.0016, depth=.0025).mirror_x())
    s    = s.inflate(S.bump((.052, -.066, -.02), radius=.02, amount=.004).mirror_x())
    V, Fc = S.mesh(s, bounds=((-.12, -.15, -.15), (.12, .13, .14)), h=.001)
    S.render_views(V, Fc, 'check.png')                # front / three-quarter / profile sheet
    S.export_glb('out.glb', [dict(name='bust_portrait', verts=V, faces=Fc, material='marble_carrara')])

CONVENTIONS
  * Points are float32 arrays of shape (N, 3); Z is up; units are metres.
  * `SDF` objects are solids. `Field` objects are scalar layers (metres) with bounded support
    that are added to a solid with `solid.inflate(field)` (adds material) or `solid.carve(field)`.
  * Every primitive carries a bounding sphere; evaluation skips points farther than `CULL`
    (3 cm) from it, so hundreds of small features stay cheap. Blend radii must stay < CULL
    for bounded parts (use `.unbounded()` on big masses that need wider blends).

SOLIDS      sphere ellipsoid rbox capsule (tapered) torus cone plane tube (spline, variable
            radius) blobs (smooth chain of spheres) lathe (revolved polygon) extrude (polygon prism)
OPERATORS   a.union(b,k) a.cut(b,k) a.intersect(b,k) union(*parts,k=) ; a|b a-b a&b (hard)
            .translate .rotate .scale .mirror_x .twist .bend .repeat .offset .shell .bounded .unbounded
LAYERS      bump (point inflate/deflate) bump_curve groove (wrinkles, creases: polyline with
            width/depth/profile) fbm (noise) locks (carved hair locks / chisel strokes in a
            user supplied (u,v) flow parametrisation) engraving (V-cut text) field(fn) (wrap any
            function p -> metres) fsum([...]); fields support + - * and .mask(fn), .mirror_x()
ON-SURFACE  project(solid, pts) / on_surface(solid, ctrl_pts) move points onto the current form;
            groove(..., on=solid), bump_curve(..., on=solid) do it for you. Control points then
            only need to be roughly right, and tubes laid with on_surface(..., offset=) become
            folds, veins, hems, rolls. gradient(solid, pts) gives the outward normal there.
DOMAIN      solid.pinch(center|curve, radius, strength) pulls the surface toward a point/curve;
            SDF(lambda p: base(warp(p))) is the general way to bend/shear/asymmetrise a form.
MESHING     mesh(solid, bounds, h | axes) : coarse-to-fine narrow band (only blocks near the
            surface are sampled at full resolution) then marching cubes. `axes` may be three
            non-uniform coordinate arrays (see graded_axis) to spend voxels where detail is
            (a face at 0.75 mm inside a bust at 2 mm). The result is closed if the bounds enclose
            the solid. taubin(V, F, weights=) smooths (optionally only part), vertex_normals(),
            decimate(), weld(), export_glb() (Z-up -> glTF Y-up, one node + material per part).
PREVIEW     render(), render_views(): orthographic z-buffer raster (small C kernel built with
            gcc, numpy fallback), key light upper-left with shadow map, cavity shading.

COST        ~9 M evaluations for a 1.5 M triangle bust; with ~150 parts that is 1-4 minutes on two
            cores. A 0.9 mm head study (0.7 M triangles) takes 15-40 s: iterate on those.

SCULPTING ADVICE (learned on a portrait bust, see models/bust_a/sculpt_bust.py)
  * Work in a local frame with named landmarks (eye line = origin, chin, nasion, canthi ...) and
    write the real measurements down first; proportions come out right the first time.
  * Block in big masses with ellipsoids/tubes and wide blends (k 1-2 cm), then facial planes with
    bump() at 2-8 mm amounts, then creases with groove(on=solid) at 0.5-3 mm. Render after each pass
    from front, 3/4 and profile and fix the three worst things.
  * Blend radius too wide = blobby mannequin; hard union = stuck-on parts. 3-8 mm suits features.
  * A feature that "floats" in front of the head (brow end, lip, lid) usually sits on a mass that is
    too small behind it: fix the mass (e.g. add the cheek beside the mouth), not the feature.
  * Eyelids: an ellipsoid slightly larger than the eyeball, cut by two planes hinged on the line
    through the canthi, gives crisp lid margins; add a skin fold tube above it for the hooded brow.
  * A layer is a function of POSITION and reaches everything in its support: always mask it to its
    region (a tunic pleat field once wrinkled the face). Keep layer amounts below the feature radius.
  * Hair: locks() in polar coordinates around the crown (u = arc length from the crown, v = arc
    around it), rows perturbed with low-frequency noise so they do not read as fish scales, masked
    by a hairline table. Drapery: pleat fields |sin|^0.55 (round crests, sharp valleys) radiating
    from the brooch, plus on-surface tubes for hems and hanging folds.
  * Features thinner than ~2 samples alias into stair-steps: widen them or refine the grid there.
  * Smooth SDF forms read as polished soap. Carved stone needs the 0.3-5 mm band: a tool-finish layer
    (two fbm noises stretched 5:1 along different stroke directions, mixed in patches by a low
    frequency noise, 0.15-0.3 mm; sparse pits), fine 'v' lines inside soft 'u' creases, and soft
    rolls of skin between creases (bump_curve). Keep texture wavelength >= 3 grid samples.
"""
from __future__ import annotations
import os, time, ctypes, subprocess, multiprocessing
import numpy as np

F = np.float32
CULL = 0.03          # metres: bounded parts are not evaluated beyond this distance from their bound

__all__ = ['SDF', 'Field', 'sphere', 'ellipsoid', 'rbox', 'capsule', 'torus', 'cone', 'plane', 'tube',
           'blobs', 'lathe', 'extrude', 'union', 'spline', 'bump', 'bump_curve', 'groove', 'fbm', 'locks',
           'engraving', 'field', 'fsum', 'project', 'on_surface', 'gradient', 'evaluate', 'weld', 'mesh', 'graded_axis', 'taubin', 'vertex_normals', 'decimate',
           'export_glb', 'render', 'render_views', 'smin', 'smax', 'smoothstep']


# ----------------------------------------------------------------------------- helpers
def _v(a):
    return np.asarray(a, dtype=F)


def _len(q):
    return np.sqrt(np.einsum('ij,ij->i', q, q))


def smin(a, b, k):
    """Polynomial smooth minimum; k = blend radius (0 -> hard min). Max deviation k/4."""
    if k <= 0:
        return np.minimum(a, b)
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
    return b + (a - b) * h - k * h * (1 - h)


def smax(a, b, k):
    if k <= 0:
        return np.maximum(a, b)
    return -smin(-a, -b, k)


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


def _rotmat(deg, axis):
    if isinstance(axis, str):
        axis = {'x': (1, 0, 0), 'y': (0, 1, 0), 'z': (0, 0, 1)}[axis]
    a = np.asarray(axis, float)
    a = a / np.linalg.norm(a)
    t = np.radians(deg)
    K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    return np.eye(3) + np.sin(t) * K + (1 - np.cos(t)) * K @ K


def _merge_bound(b1, b2, pad=0.0):
    if b1 is None or b2 is None:
        return None
    (c1, r1), (c2, r2) = b1, b2
    d = float(np.linalg.norm(c2 - c1))
    if d + r2 <= r1:
        return (c1, r1 + pad)
    if d + r1 <= r2:
        return (c2, r2 + pad)
    r = 0.5 * (d + r1 + r2)
    c = c1 + (c2 - c1) * ((r - r1) / d)
    return (c.astype(F), r + pad)


def _cull_eval(f, bound, p, outside=None):
    c, R = bound
    db = _len(p - c) - F(R)
    m = db < CULL
    n = int(np.count_nonzero(m))
    if outside is not None:
        out = np.full(len(p), outside, F)
        if n:
            out[m] = f(p[m])
        return out
    if n == 0:
        return db
    if n == len(db):
        return f(p)
    db[m] = f(p[m])
    return db


def spline(points, n=24, closed=False):
    """Catmull-Rom resample of control points -> (n+1, k) array (passes through the points)."""
    P = np.asarray(points, float)
    if len(P) < 3:
        t = np.linspace(0, 1, n + 1)[:, None]
        return P[0] * (1 - t) + P[-1] * t
    if closed:
        P = np.vstack([P[-1], P, P[0], P[1]])
    else:
        P = np.vstack([2 * P[0] - P[1], P, 2 * P[-1] - P[-2]])
    m = len(P) - 3
    out = []
    for s in np.linspace(0, m, n + 1):
        i = min(int(s), m - 1)
        t = s - i
        p0, p1, p2, p3 = P[i:i + 4]
        out.append(0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                          + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
    return np.array(out)


def gradient(sdf, P, eps=4e-4):
    """Central-difference gradient of a solid at points P -> (N,3)."""
    P = _v(P)
    g = np.zeros_like(P)
    for i in range(3):
        e = np.zeros(3, F)
        e[i] = eps
        g[:, i] = (sdf(P + e) - sdf(P - e)) / (2 * eps)
    return g


def project(sdf, pts, offset=0.0, iters=8):
    """Move points onto the surface of a solid (or `offset` metres outside it). Use it to lay groove /
    fold / ridge curves exactly on the form: control points only need to be roughly right."""
    P = _v(pts).copy()
    for _ in range(iters):
        d = sdf(P) - F(offset)
        g = gradient(sdf, P)
        P -= (d / np.maximum(np.einsum('ij,ij->i', g, g), 0.25))[:, None] * g
    return P


def on_surface(sdf, points, n=None, offset=0.0):
    """Spline-resample control points and project them onto the solid: a curve lying on the surface."""
    P = np.asarray(points, float)
    if len(P) > 2:
        P = spline(P, n or 5 * (len(P) - 1))
    else:
        t = np.linspace(0, 1, (n or 8) + 1)[:, None]
        P = P[0] * (1 - t) + P[1] * t
    return project(sdf, P, offset)


def _polyline(p, pts):
    """distance from points p to polyline pts and normalised arclength parameter of closest point."""
    pts = _v(pts)
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    cum = np.concatenate([[0], np.cumsum(seg)])
    tot = max(cum[-1], 1e-9)
    best = np.full(len(p), 1e9, F)
    bt = np.zeros(len(p), F)
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        ab = b - a
        L2 = float(ab @ ab) + 1e-12
        pa = p - a
        t = np.clip(pa @ ab / F(L2), 0, 1)
        d = _len(pa - t[:, None] * ab)
        m = d < best
        best = np.where(m, d, best)
        bt = np.where(m, F(cum[i] / tot) + t * F(seg[i] / tot), bt)
    return best, bt


def _curve_bound(pts, pad):
    pts = np.asarray(pts, float)
    c = 0.5 * (pts.min(0) + pts.max(0))
    return (_v(c), float(np.linalg.norm(pts - c, axis=1).max() + pad))


# ----------------------------------------------------------------------------- SDF class
class SDF:
    """A solid: callable (N,3) float32 -> (N,) signed distance. `bound` = (centre, radius) or None."""
    __slots__ = ('f', 'bound')

    def __init__(self, f, bound=None):
        self.f = f
        self.bound = None if bound is None else (_v(bound[0]), float(bound[1]))

    def __call__(self, p):
        if self.bound is None:
            return self.f(p)
        return _cull_eval(self.f, self.bound, p)

    # --- booleans (k = blend radius) ---
    def union(self, o, k=0.0):
        a, b = self, o
        return SDF(lambda p: smin(a(p), b(p), k), _merge_bound(a.bound, b.bound, k * 0.25))

    def cut(self, o, k=0.0):
        a, b = self, o
        return SDF(lambda p: smax(a(p), -b(p), k), a.bound)

    def intersect(self, o, k=0.0):
        a, b = self, o
        return SDF(lambda p: smax(a(p), b(p), k), a.bound if a.bound is not None else b.bound)

    __or__ = lambda s, o: s.union(o)
    __sub__ = lambda s, o: s.cut(o)
    __and__ = lambda s, o: s.intersect(o)

    # --- transforms ---
    def translate(self, v):
        v = _v(v)
        a = self
        b = None if a.bound is None else (a.bound[0] + v, a.bound[1])
        return SDF(lambda p: a.f(p - v), b)

    def rotate(self, deg, axis='z', center=(0, 0, 0)):
        R = _rotmat(deg, axis).astype(F)
        c = _v(center)
        a = self
        b = None if a.bound is None else ((a.bound[0] - c) @ R.T + c, a.bound[1])
        return SDF(lambda p: a.f((p - c) @ R + c), b)       # (p-c) @ R == R^T (p-c)

    def scale(self, s, center=(0, 0, 0)):
        c = _v(center)
        a = self
        if np.isscalar(s):
            s = float(s)
            b = None if a.bound is None else ((a.bound[0] - c) * s + c, a.bound[1] * s)
            return SDF(lambda p: a.f((p - c) / F(s) + c) * F(s), b)
        s = _v(s)
        b = None if a.bound is None else ((a.bound[0] - c) * s + c, a.bound[1] * float(s.max()))
        return SDF(lambda p: a.f((p - c) / s + c) * F(s.min()), b)

    def mirror_x(self):
        """Symmetric copy across x=0 (evaluate with |x|). Build the +x half only."""
        a = self

        def f(p):
            q = p.copy()
            np.abs(q[:, 0], out=q[:, 0])
            return a(q)
        return SDF(f)

    def twist(self, deg_per_m, axis_origin=(0, 0, 0)):
        a = self
        o = _v(axis_origin)
        k = np.radians(deg_per_m)

        def f(p):
            q = p - o
            t = q[:, 2] * F(k)
            c, s = np.cos(t), np.sin(t)
            return a(np.stack([c * q[:, 0] + s * q[:, 1], -s * q[:, 0] + c * q[:, 1], q[:, 2]], 1) + o)
        return SDF(f)

    def bend(self, curvature, origin=(0, 0, 0)):
        """Bend the z axis toward +y with the given curvature (1/m)."""
        a = self
        o = _v(origin)

        def f(p):
            q = p - o
            t = q[:, 2] * F(curvature)
            c, s = np.cos(t), np.sin(t)
            return a(np.stack([q[:, 0], c * q[:, 1] - s * q[:, 2], s * q[:, 1] + c * q[:, 2]], 1) + o)
        return SDF(f)

    def repeat(self, period, count=None):
        """Domain repetition with period (px,py,pz); 0 = no repeat on that axis; count limits copies (+-)."""
        a = self
        per = _v(period)

        def f(p):
            q = p.copy()
            for i in range(3):
                if per[i] > 0:
                    n = np.round(q[:, i] / per[i])
                    if count is not None:
                        n = np.clip(n, -count, count)
                    q[:, i] -= n * per[i]
            return a(q)
        return SDF(f)

    def offset(self, r):
        a = self
        b = None if a.bound is None else (a.bound[0], a.bound[1] + max(r, 0))
        return SDF(lambda p: a.f(p) - F(r), b)

    def shell(self, t):
        a = self
        return SDF(lambda p: np.abs(a.f(p)) - F(t * 0.5), a.bound)

    def bounded(self, center, radius):
        return SDF(self.f if self.bound is None else self.__call__, (center, radius))

    def unbounded(self):
        return SDF(self.f)

    # --- layers ---
    def inflate(self, fld, scale=1.0):
        """Add material: d - field(p)*scale."""
        a = self
        b = None if a.bound is None else (a.bound[0], a.bound[1] + 0.01)
        return SDF(lambda p: a(p) - fld(p) * F(scale), b)

    def carve(self, fld, scale=1.0):
        """Remove material: d + field(p)*scale."""
        a = self
        return SDF(lambda p: a(p) + fld(p) * F(scale), a.bound)

    def pinch(self, target, radius, strength):
        """Pull the surface toward a point (3,) or polyline (n,3): strength in 0..1 (negative pushes away)."""
        a = self
        t = np.asarray(target, float)
        pts = t[None] if t.ndim == 1 else t
        pts = _v(np.vstack([pts, pts[-1] + 1e-6]) if len(pts) == 1 else pts)
        bnd = _curve_bound(pts, radius)

        def f(p):
            q = p - bnd[0]
            m = _len(q) < bnd[1]
            if not m.any():
                return a(p)
            pm = p[m]
            best = np.full(len(pm), 1e9, F)
            near = np.zeros_like(pm)
            for i in range(len(pts) - 1):
                A, B = pts[i], pts[i + 1]
                ab = B - A
                tt = np.clip((pm - A) @ ab / F(ab @ ab + 1e-12), 0, 1)
                c = A + tt[:, None] * ab
                d = _len(pm - c)
                u = d < best
                best = np.where(u, d, best)
                near[u] = c[u]
            w = np.clip(1 - (best / F(radius)) ** 2, 0, 1) ** 2 * F(strength)
            p2 = p.copy()
            p2[m] = pm + (pm - near) * w[:, None]
            return a(p2)
        return SDF(f)


def union(*parts, k=0.0):
    """Smooth union of many solids with one blend radius."""
    out = parts[0]
    for q in parts[1:]:
        out = out.union(q, k)
    return out


# ----------------------------------------------------------------------------- primitives
def sphere(r, c=(0, 0, 0)):
    c = _v(c)
    return SDF(lambda p: _len(p - c) - F(r), (c, r))


def ellipsoid(radii, c=(0, 0, 0)):
    """Ellipsoid with semi-axes radii=(rx,ry,rz). Distance is first-order accurate near the surface."""
    r = _v(radii)
    c = _v(c)
    r2 = r * r

    def f(p):
        q = p - c
        k0 = _len(q / r)
        k1 = _len(q / r2)
        return np.where(k1 > 1e-9, k0 * (k0 - 1) / np.maximum(k1, 1e-9), -float(r.min())).astype(F)
    return SDF(f, (c, float(r.max())))


def rbox(half, r=0.0, c=(0, 0, 0)):
    """Box with half-sizes `half` (outer size, including rounding) and edge radius r."""
    h = _v(half) - F(r)
    c = _v(c)

    def f(p):
        q = np.abs(p - c) - h
        return _len(np.maximum(q, 0)) + np.minimum(q.max(1), 0) - F(r)
    return SDF(f, (c, float(np.linalg.norm(_v(half)))))


def capsule(a, b, ra, rb=None):
    """Capsule from a to b; with rb != ra a tapered capsule (round cone, radius lerped along the axis)."""
    a, b = _v(a), _v(b)
    rb = ra if rb is None else rb
    ab = b - a
    L2 = float(ab @ ab) + 1e-12

    def f(p):
        pa = p - a
        t = np.clip(pa @ ab / F(L2), 0, 1)
        return _len(pa - t[:, None] * ab) - (F(ra) + t * F(rb - ra))
    return SDF(f, (0.5 * (a + b), 0.5 * np.sqrt(L2) + max(ra, rb)))


def torus(R, r, c=(0, 0, 0)):
    """Torus around the z axis: ring radius R, tube radius r."""
    c = _v(c)

    def f(p):
        q = p - c
        return np.sqrt((np.sqrt(q[:, 0] ** 2 + q[:, 1] ** 2) - F(R)) ** 2 + q[:, 2] ** 2) - F(r)
    return SDF(f, (c, R + r))


def cone(z0, z1, r0, r1, c=(0, 0, 0), r=0.0):
    """Capped cone along z from z0 (radius r0) to z1 (radius r1), optional edge rounding r."""
    return lathe([(0, z0), (r0, z0), (r1, z1), (0, z1)], r=r).translate(c)


def plane(n=(0, 0, 1), h=0.0):
    """Half-space: solid where dot(p, n) < h."""
    n = _v(n)
    n = n / np.linalg.norm(n)
    return SDF(lambda p: p @ n - F(h))


def tube(points, radii, n=None, k=0.0, resample=True):
    """Spline tube through control points with per-point radii (scalar or list). k smooths the joints."""
    P = np.asarray(points, float)
    R = np.full(len(P), radii, float) if np.isscalar(radii) else np.asarray(radii, float)
    if resample and len(P) > 2:
        n = n or 4 * (len(P) - 1)
        s = np.linspace(0, len(P) - 1, n + 1)
        R = np.interp(s, np.arange(len(P)), R)
        P = spline(P, n)
    P = _v(P)
    R = _v(R)
    segs = []
    for i in range(len(P) - 1):
        ab = P[i + 1] - P[i]
        segs.append((P[i], ab, float(ab @ ab) + 1e-12, R[i], R[i + 1] - R[i]))

    def f(p):
        d = None
        for a, ab, L2, r0, dr in segs:
            pa = p - a
            t = np.clip(pa @ ab / F(L2), 0, 1)
            di = _len(pa - t[:, None] * ab) - (r0 + t * dr)
            d = di if d is None else smin(d, di, k)
        return d
    return SDF(f, _curve_bound(P, float(R.max())))


def blobs(points, radii, k=0.01):
    """Chain of spheres smoothly merged (k): quick organic masses along a curve."""
    P = _v(points)
    R = np.full(len(P), radii, float) if np.isscalar(radii) else np.asarray(radii, float)

    def f(p):
        d = None
        for c, r in zip(P, R):
            di = _len(p - c) - F(r)
            d = di if d is None else smin(d, di, k)
        return d
    return SDF(f, _curve_bound(P, float(R.max())))


def _poly2d(x, y, poly):
    """2-D signed distance to a closed polygon (negative inside)."""
    poly = np.asarray(poly, float)
    n = len(poly)
    d = np.full(x.shape, 1e18, F)
    inside = np.zeros(x.shape, bool)
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        ex, ey = bx - ax, by - ay
        wx, wy = x - F(ax), y - F(ay)
        t = np.clip((wx * F(ex) + wy * F(ey)) / F(ex * ex + ey * ey + 1e-18), 0, 1)
        dx, dy = wx - t * F(ex), wy - t * F(ey)
        d = np.minimum(d, dx * dx + dy * dy)
        c1 = (y >= ay) != (y >= by)
        with np.errstate(divide='ignore', invalid='ignore'):
            xi = ax + (y - ay) * (ex / (ey if ey != 0 else 1e-18))
        inside ^= c1 & (x < xi)
    d = np.sqrt(d)
    return np.where(inside, -d, d).astype(F)


def lathe(profile, r=0.0):
    """Solid of revolution about z from a closed (radius, z) polygon. r rounds the arrises."""
    prof = np.asarray(profile, float)
    c = (0, 0, 0.5 * (prof[:, 1].min() + prof[:, 1].max()))
    R = float(np.hypot(prof[:, 0].max(), 0.5 * (prof[:, 1].max() - prof[:, 1].min()))) + r

    def f(p):
        return _poly2d(np.sqrt(p[:, 0] ** 2 + p[:, 1] ** 2), p[:, 2], prof) - F(r)
    return SDF(f, (c, R))


def extrude(poly, z0, z1, r=0.0):
    """Prism: closed (x, y) polygon extruded from z0 to z1, optional rounding r."""
    poly = np.asarray(poly, float)
    zc, hh = 0.5 * (z0 + z1), 0.5 * (z1 - z0)

    def f(p):
        d2 = _poly2d(p[:, 0], p[:, 1], poly) + F(r)
        dz = np.abs(p[:, 2] - F(zc)) - F(hh - r)
        return np.minimum(np.maximum(d2, dz), 0) + np.sqrt(np.maximum(d2, 0) ** 2 + np.maximum(dz, 0) ** 2) - F(r)
    return SDF(f)


# ----------------------------------------------------------------------------- fields (layers)
class Field:
    """Scalar layer in metres, zero outside its bound. Combine with + - *; apply with SDF.inflate/carve."""
    __slots__ = ('f', 'bound')

    def __init__(self, f, bound=None):
        self.f = f
        self.bound = None if bound is None else (_v(bound[0]), float(bound[1]))

    def __call__(self, p):
        if self.bound is None:
            return self.f(p)
        c, R = self.bound
        m = _len(p - c) < F(R)
        out = np.zeros(len(p), F)
        if m.any():
            out[m] = self.f(p[m])
        return out

    def __add__(self, o):
        a = self
        if isinstance(o, Field):
            return Field(lambda p: a(p) + o(p), _merge_bound(a.bound, o.bound))
        return Field(lambda p: a(p) + F(o), None)

    def __neg__(self):
        a = self
        return Field(lambda p: -a.f(p), a.bound)

    def __sub__(self, o):
        return self + (-o)

    def __mul__(self, o):
        a = self
        if isinstance(o, Field):
            return Field(lambda p: a(p) * o(p), a.bound if a.bound is not None else o.bound)
        return Field(lambda p: a.f(p) * F(o), a.bound)

    __rmul__ = __mul__

    def mask(self, fn):
        """Multiply by fn(p) -> (N,) weights (e.g. a region mask)."""
        a = self
        return Field(lambda p: a.f(p) * fn(p), a.bound)

    def mirror_x(self):
        a = self

        def f(p):
            q = p.copy()
            np.abs(q[:, 0], out=q[:, 0])
            return a(q)
        return Field(f)


def field(fn, bound=None):
    """Wrap any function p -> (N,) as a Field."""
    return Field(fn, bound)


def fsum(fields):
    """Sum of many fields (each culled by its own bound)."""
    fields = list(fields)

    def f(p):
        out = np.zeros(len(p), F)
        for g in fields:
            out += g(p)
        return out
    return Field(f)


def bump(center, radius, amount, power=2):
    """Local inflate (amount>0 with .inflate) / deflate with smooth falloff (1-(d/r)^2)^power."""
    c = _v(center)
    return Field(lambda p: F(amount) * np.clip(1 - np.einsum('ij,ij->i', p - c, p - c) / F(radius * radius), 0, 1) ** power,
                 (c, radius))


def bump_curve(points, radius, amount, power=2, taper=False, on=None):
    """Inflate/deflate along a polyline (a soft ridge or valley). taper fades the ends."""
    pts = _v(points) if on is None else on_surface(on, points)

    def f(p):
        d, t = _polyline(p, pts)
        w = np.clip(1 - (d / F(radius)) ** 2, 0, 1) ** power
        if taper:
            w = w * np.sqrt(np.clip(np.sin(np.pi * t), 0, 1))
        return F(amount) * w
    return Field(f, _curve_bound(pts, radius))


_PROFILES = {
    'v': lambda t: np.clip(1 - t, 0, 1),                              # sharp chisel cut
    'u': lambda t: np.clip(1 - t * t, 0, 1) ** 2,                     # soft crease
    'round': lambda t: np.sqrt(np.clip(1 - t * t, 0, 1)),             # gouge
}


def groove(points, width, depth, profile='v', taper=True, n=None, on=None):
    """Groove layer along a polyline/spline: half-width `width`, `depth` at the centre.
    Use with solid.carve() for wrinkles/creases, solid.inflate() for raised veins/ridges.
    on=solid projects the curve onto that solid first (a groove 2 mm off the surface cuts nothing!).
    width/depth may be (start, end) pairs. taper fades depth to zero at both ends."""
    P = np.asarray(points, float)
    if on is not None:
        P = on_surface(on, P, n)
    elif len(P) > 2:
        P = spline(P, n or 5 * (len(P) - 1))
    P = _v(P)
    w0, w1 = (width, width) if np.isscalar(width) else width
    d0, d1 = (depth, depth) if np.isscalar(depth) else depth
    prof = _PROFILES[profile]

    def f(p):
        d, t = _polyline(p, P)
        w = F(w0) + t * F(w1 - w0)
        dep = F(d0) + t * F(d1 - d0)
        if taper:
            dep = dep * np.clip(np.sin(np.pi * t) * 2.5, 0, 1)
        return dep * prof(d / w)
    return Field(f, _curve_bound(P, max(w0, w1)))


_NOISE = np.random.default_rng(7).random((32, 32, 32)).astype(F)


def _vnoise(p, freq, off):
    q = p * F(freq) + F(off)
    i = np.floor(q).astype(np.int32)
    t = q - i
    t = t * t * (3 - 2 * t)
    i0 = i & 31
    i1 = (i + 1) & 31
    x0, y0, z0 = i0[:, 0], i0[:, 1], i0[:, 2]
    x1, y1, z1 = i1[:, 0], i1[:, 1], i1[:, 2]
    tx, ty, tz = t[:, 0], t[:, 1], t[:, 2]
    N = _NOISE
    c00 = N[x0, y0, z0] * (1 - tx) + N[x1, y0, z0] * tx
    c10 = N[x0, y1, z0] * (1 - tx) + N[x1, y1, z0] * tx
    c01 = N[x0, y0, z1] * (1 - tx) + N[x1, y0, z1] * tx
    c11 = N[x0, y1, z1] * (1 - tx) + N[x1, y1, z1] * tx
    return ((c00 * (1 - ty) + c10 * ty) * (1 - tz) + (c01 * (1 - ty) + c11 * ty) * tz) * 2 - 1


def fbm(freq, amount, octaves=3, gain=0.5, seed=0, stretch=(1, 1, 1)):
    """Fractal value noise layer in [-amount, amount]; freq in cycles/metre. stretch<1 elongates along an axis
    (e.g. (1,1,.2) gives vertical rasp marks)."""
    st = _v(stretch)

    def f(p):
        q = p * st
        out = np.zeros(len(p), F)
        a, fr, tot = 1.0, freq, 0.0
        for o in range(octaves):
            out += F(a) * _vnoise(q, fr, 13.7 * seed + 5.3 * o)
            tot += a
            a *= gain
            fr *= 2.03
        return out * F(amount / tot)
    return Field(f)


def _hash(i, j, seed=0):
    h = (i.astype(np.int64) * 73856093) ^ (j.astype(np.int64) * 19349663) ^ (seed * 83492791)
    h = (h ^ (h >> 13)) * 1274126177
    return ((h ^ (h >> 16)) & 0xFFFF).astype(F) / F(65535.0)


def locks(u, v, length=0.02, width=0.009, curl=0.5, strands=3, strand_depth=0.25, seed=0, tip=0.6, vperiod=None):
    """Carved hair-lock / chisel-stroke height pattern in a flow parametrisation.
    u = distance along the flow (metres, locks point toward +u), v = distance across (metres).
    Returns height in 0..1: overlapping sickle-shaped shingles with V-cut strand grooves.
    Rows are `length` long, locks `width` wide, alternate rows staggered; curl bends each lock sideways."""
    ui = np.floor(u / F(length))
    a = u / F(length) - ui
    rh = _hash(ui.astype(np.int32), np.zeros(len(u), np.int32), seed)
    vv = v / F(width) + rh * 7.0 + 0.5 * (ui % 2)
    vj = np.floor(vv)
    b = (vv - vj) * 2 - 1
    if vperiod is not None:                 # v wraps after `vperiod` locks (closed rings around a head)
        vj = np.mod(vj, vperiod)
    ch = _hash(ui.astype(np.int32), vj.astype(np.int32), seed + 1)
    # second, half-phase layer so locks overlap like shingles
    a2 = a + (ch - 0.5) * 0.3
    side = np.where(ch > 0.5, 1.0, -1.0).astype(F) if curl else 0
    b2 = b + F(curl) * side * (np.sin(np.pi * np.clip(a2, 0, 1)) - 0.6)
    wid = np.where(a2 < tip, 1.0, np.clip(1 - (a2 - tip) / (1.02 - tip) * 0.8, 0.12, 1)).astype(F)
    t = np.abs(b2) / wid
    cross = np.sqrt(np.clip(1 - t * t, 0, 1))
    shingle = 0.45 + 0.55 * np.clip(a2 / 0.8, 0, 1)
    h = cross * shingle
    if strands:
        s = np.abs(np.sin(np.pi * strands * 0.5 * (b2 + 1)))
        h = h * (1 - F(strand_depth) * (1 - s) ** 2)
    return h.astype(F)


def engraving(text, height, depth=0.0015, font=None, origin=(0, 0), px=64, spacing=0.06):
    """V-cut text. Returns (fn(a, b) -> cut depth in metres, text_width). (a, b) are coordinates in the
    plane of the face (a = reading direction, b = up); text is centred on `origin`."""
    from PIL import Image, ImageDraw, ImageFont
    from scipy import ndimage
    font = font or '/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf'
    fnt = ImageFont.truetype(font, int(px * 1.38))
    adv = [fnt.getlength(ch) + px * spacing for ch in text]
    W, H = int(sum(adv) + px), int(px * 2)
    im = Image.new('L', (W, H), 0)
    dr = ImageDraw.Draw(im)
    x = px * 0.5
    for ch, a in zip(text, adv):
        dr.text((x, H * 0.5), ch, fill=255, font=fnt, anchor='ls' if ch != '·' else 'ls')
        x += a
    A = np.asarray(im) > 127
    ys = np.nonzero(A.any(1))[0]
    cap = (ys.max() - ys.min() + 1)
    m_per_px = height / cap
    inside = ndimage.distance_transform_edt(A).astype(F) * F(m_per_px)
    yc = 0.5 * (ys.max() + ys.min())
    width = W * m_per_px

    def fn(a, b):
        col = (a - origin[0]) / m_per_px + W * 0.5
        row = yc - (b - origin[1]) / m_per_px
        ok = (col > 1) & (col < W - 2) & (row > 1) & (row < H - 2)
        out = np.zeros(a.shape, F)
        c, r = col[ok], row[ok]
        out[ok] = ndimage.map_coordinates(inside, [r, c], order=1)
        return np.minimum(out * 1.1, depth).astype(F)
    return fn, width


# ----------------------------------------------------------------------------- meshing
def graded_axis(lo, hi, h_coarse, h_fine=None, fine=None, blend=0.03):
    """1-D sample coordinates from lo to hi with spacing h_coarse, refined to h_fine inside fine=(a,b)."""
    if h_fine is None or fine is None:
        return np.arange(lo, hi + h_coarse, h_coarse)
    xs = [lo]
    while xs[-1] < hi:
        x = xs[-1]
        w = smoothstep(fine[0] - blend, fine[0], x) * (1 - smoothstep(fine[1], fine[1] + blend, x))
        xs.append(x + h_coarse + (h_fine - h_coarse) * float(w))
    return np.array(xs)


_G = {}


def _eval_chunk(i):
    P = _G['P']
    return _G['sdf'](P[i:i + _G['n']])


def evaluate(sdf, P, workers=2, chunk=200_000):
    """Evaluate sdf on (N,3) points in chunks, across `workers` forked processes."""
    P = np.ascontiguousarray(P, F)
    if len(P) == 0:
        return np.zeros(0, F)
    starts = list(range(0, len(P), chunk))
    if workers > 1 and len(starts) > 1:
        _G.update(P=P, sdf=sdf, n=chunk)
        with multiprocessing.get_context('fork').Pool(workers) as pool:
            parts = pool.map(_eval_chunk, starts, chunksize=1)
        _G.clear()
    else:
        parts = [sdf(P[i:i + chunk]) for i in starts]
    return np.concatenate(parts).astype(F)


def mesh(sdf, bounds=None, h=0.002, axes=None, coarse=16, safety=1.4, margin=0.0, workers=2, verbose=True):
    """Extract the zero surface as (verts (n,3) float32, faces (m,3) int32), watertight, outward winding.
    bounds=((x0,y0,z0),(x1,y1,z1)) with uniform spacing h, or axes=(xs,ys,zs) coordinate arrays
    (see graded_axis). Coarse-to-fine: blocks of `coarse` samples are tested at their centre and only
    subdivided if the surface can pass through. margin = extra band (m) for strongly displaced fields."""
    from skimage import measure
    t0 = time.time()
    if axes is None:
        axes = [np.arange(bounds[0][i], bounds[1][i] + h, h) for i in range(3)]
    axes = [np.asarray(a, float) for a in axes]
    for i in range(3):                      # pad to a multiple of `coarse`
        a = axes[i]
        r = (-len(a)) % coarse
        if r:
            axes[i] = np.concatenate([a, a[-1] + (a[-1] - a[-2]) * np.arange(1, r + 1)])
    s = coarse
    L = None
    nev = 0
    while True:
        cen, half = [], []
        for a in axes:
            lo, hi = a[0::s], a[s - 1::s]
            sp = np.gradient(a)[0::s] if s == 1 else np.maximum(np.gradient(a)[0::s], np.gradient(a)[s - 1::s])
            cen.append(0.5 * (lo + hi))
            half.append(0.5 * (hi - lo) + sp)
        if L is None:
            G = np.stack(np.meshgrid(*cen, indexing='ij'), -1).reshape(-1, 3)
            L = evaluate(sdf, G, workers).reshape([len(c) for c in cen])
            nev += len(G)
        else:
            idx = np.nonzero(act)
            del act
            P = np.stack([cen[0][idx[0]], cen[1][idx[1]], cen[2][idx[2]]], 1).astype(F)
            L[idx] = evaluate(sdf, P, workers)
            nev += len(P)
            del idx, P
        if s == 1:
            break
        thr = np.sqrt(half[0][:, None, None] ** 2 + half[1][None, :, None] ** 2 + half[2][None, None, :] ** 2) * safety + margin
        act = np.abs(L) < thr
        del thr
        L = L.repeat(2, 0).repeat(2, 1).repeat(2, 2)
        act = act.repeat(2, 0).repeat(2, 1).repeat(2, 2)
        s //= 2
    t1 = time.time()
    V, Fc, _, _ = measure.marching_cubes(L, 0.0)
    shape = L.shape
    del L
    V = np.stack([np.interp(V[:, i], np.arange(shape[i]), axes[i]) for i in range(3)], 1).astype(F)
    Fc = Fc.astype(np.int32)
    a, b, c = V[Fc[:, 0]], V[Fc[:, 1]], V[Fc[:, 2]]
    if np.einsum('ij,ij->', a.astype(np.float64), np.cross(b, c)) < 0:      # signed volume < 0 -> flip winding
        Fc = Fc[:, ::-1].copy()
    if verbose:
        print(f'[sculpt.mesh] grid {shape} evals {nev/1e6:.2f}M  sdf {t1-t0:.1f}s  mc {time.time()-t1:.1f}s  '
              f'-> {len(V)} verts {len(Fc)} tris', flush=True)
    return V, Fc


def vertex_normals(V, Fc):
    """Area-weighted vertex normals."""
    n = np.cross(V[Fc[:, 1]] - V[Fc[:, 0]], V[Fc[:, 2]] - V[Fc[:, 0]])
    N = np.zeros((len(V), 3), np.float64)
    for i in range(3):
        for j in range(3):
            N[:, j] += np.bincount(Fc[:, i], n[:, j], len(V))
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-20)
    return N.astype(F)


def taubin(V, Fc, iters=5, lam=0.5, mu=-0.53, weights=None):
    """Taubin (shrink-free) Laplacian smoothing. weights = per-vertex 0..1 to smooth only part of a mesh
    (e.g. remove marching-cubes stair-steps from coarsely sampled drapery while keeping the face crisp)."""
    from scipy import sparse
    n = len(V)
    i = np.concatenate([Fc[:, 0], Fc[:, 1], Fc[:, 2], Fc[:, 1], Fc[:, 2], Fc[:, 0]])
    j = np.concatenate([Fc[:, 1], Fc[:, 2], Fc[:, 0], Fc[:, 0], Fc[:, 1], Fc[:, 2]])
    A = sparse.csr_matrix((np.ones(len(i), F), (i, j)), shape=(n, n))
    A.data[:] = 1
    deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)[:, None]
    V = V.astype(np.float64)
    w = 1.0 if weights is None else np.asarray(weights, np.float64)[:, None]
    for _ in range(iters):
        V = V + w * lam * (A @ V / deg - V)
        V = V + w * mu * (A @ V / deg - V)
    return V.astype(F)


def weld(V, Fc, tol=1e-7):
    """Merge coincident vertices and drop degenerate triangles."""
    key = np.round(V / tol).astype(np.int64)
    _, idx, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    Fc = inv.ravel()[Fc]
    ok = (Fc[:, 0] != Fc[:, 1]) & (Fc[:, 1] != Fc[:, 2]) & (Fc[:, 0] != Fc[:, 2])
    return V[idx], Fc[ok].astype(np.int32)


def decimate(V, Fc, target_faces):
    """Reduce triangle count (quadric decimation via fast_simplification if installed; otherwise a
    vertex-clustering fallback, which may leave a few non-manifold edges)."""
    if len(Fc) <= target_faces:
        return V, Fc
    try:
        import fast_simplification
        V2, F2 = fast_simplification.simplify(V, Fc, target_count=int(target_faces))
        return V2.astype(F), F2.astype(np.int32)
    except ImportError:
        cell = np.sqrt(len(Fc) / target_faces) * np.sqrt(np.mean(
            np.linalg.norm(np.cross(V[Fc[:, 1]] - V[Fc[:, 0]], V[Fc[:, 2]] - V[Fc[:, 0]]), axis=1)))
        key = np.floor(V / cell).astype(np.int64)
        _, inv = np.unique(key, axis=0, return_inverse=True)
        inv = inv.ravel()
        cnt = np.bincount(inv)
        V2 = np.stack([np.bincount(inv, V[:, i]) / cnt for i in range(3)], 1).astype(F)
        F2 = inv[Fc]
        ok = (F2[:, 0] != F2[:, 1]) & (F2[:, 1] != F2[:, 2]) & (F2[:, 0] != F2[:, 2])
        return V2, np.unique(F2[ok], axis=0).astype(np.int32)


def export_glb(path, parts):
    """Write a GLB. parts = [dict(name=, verts=, faces=, material=, color=(r,g,b), roughness=, metallic=)].
    Vertices are in metres, Z-up; they are converted to glTF Y-up (x, z, -y). One node + material per part."""
    import trimesh
    sc = trimesh.Scene()
    for p in parts:
        V = np.asarray(p['verts'], F)
        N = p.get('normals')
        if N is None:
            N = vertex_normals(V, p['faces'])
        conv = lambda A: np.stack([A[:, 0], A[:, 2], -A[:, 1]], 1)
        m = trimesh.Trimesh(conv(V), p['faces'], vertex_normals=conv(N), process=False)
        col = list(p.get('color', (0.9, 0.89, 0.86))) + [1.0]
        mat = trimesh.visual.material.PBRMaterial(name=p['material'], baseColorFactor=col,
                                                  roughnessFactor=p.get('roughness', 0.45),
                                                  metallicFactor=p.get('metallic', 0.0))
        m.visual = trimesh.visual.TextureVisuals(material=mat)
        sc.add_geometry(m, node_name=p['name'], geom_name=p['name'])
    sc.export(path)
    return path


# ----------------------------------------------------------------------------- preview renderer
_C_SRC = r"""
#include <math.h>
#include <stdint.h>
void raster(const float* v, const float* nr, const int32_t* f, int nf, int W, int H, float* zb, float* nb){
  for(int i=0;i<nf;i++){
    int ia=f[3*i], ib=f[3*i+1], ic=f[3*i+2];
    const float *a=v+3*ia,*b=v+3*ib,*c=v+3*ic;
    float minx=fminf(a[0],fminf(b[0],c[0])), maxx=fmaxf(a[0],fmaxf(b[0],c[0]));
    float miny=fminf(a[1],fminf(b[1],c[1])), maxy=fmaxf(a[1],fmaxf(b[1],c[1]));
    int x0=(int)ceilf(minx), x1=(int)floorf(maxx), y0=(int)ceilf(miny), y1=(int)floorf(maxy);
    if(x0<0)x0=0; if(y0<0)y0=0; if(x1>W-1)x1=W-1; if(y1>H-1)y1=H-1;
    float den=(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
    if(fabsf(den)<1e-12f) continue;
    float inv=1.0f/den;
    for(int y=y0;y<=y1;y++) for(int x=x0;x<=x1;x++){
      float w1=((x-a[0])*(c[1]-a[1])-(y-a[1])*(c[0]-a[0]))*inv;
      float w2=((b[0]-a[0])*(y-a[1])-(b[1]-a[1])*(x-a[0]))*inv;
      float w0=1.0f-w1-w2;
      if(w0<-1e-4f||w1<-1e-4f||w2<-1e-4f) continue;
      float z=w0*a[2]+w1*b[2]+w2*c[2];
      int k=y*W+x;
      if(z<zb[k]){ zb[k]=z; if(nb){ for(int j=0;j<3;j++) nb[3*k+j]=w0*nr[3*ia+j]+w1*nr[3*ib+j]+w2*nr[3*ic+j]; } }
    }
  }
}
"""
_LIB = None


def _raster_lib():
    global _LIB
    if _LIB is None:
        d = os.path.join(os.path.expanduser('~'), '.cache', 'setpiece_sculpt')
        os.makedirs(d, exist_ok=True)
        so = os.path.join(d, 'raster.so')
        try:
            if not os.path.exists(so):
                src = os.path.join(d, 'raster.c')
                open(src, 'w').write(_C_SRC)
                subprocess.check_call(['gcc', '-O2', '-shared', '-fPIC', '-o', so, src, '-lm'])
            _LIB = ctypes.CDLL(so)
            _LIB.raster.argtypes = [ctypes.c_void_p] * 3 + [ctypes.c_int] * 3 + [ctypes.c_void_p] * 2
        except Exception:
            _LIB = False
    return _LIB


def _raster(S, N, Fc, W, H, want_normals=True):
    """S = (n,3) screen x, y, depth. Returns zbuf (H,W) and normal buffer (H,W,3)."""
    zb = np.full((H, W), 1e9, F)
    nb = np.zeros((H, W, 3), F) if want_normals else None
    lib = _raster_lib()
    S = np.ascontiguousarray(S, F)
    if lib:
        Fc = np.ascontiguousarray(Fc, np.int32)
        Nn = np.ascontiguousarray(N, F) if want_normals else None
        lib.raster(S.ctypes.data, Nn.ctypes.data if want_normals else None, Fc.ctypes.data, len(Fc), W, H,
                   zb.ctypes.data, nb.ctypes.data if want_normals else None)
    else:                                    # numpy fallback: depth-sorted vertex splats
        o = np.argsort(-S[:, 2])
        x, y = np.round(S[o, 0]).astype(int), np.round(S[o, 1]).astype(int)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                ok = (x + dx >= 0) & (x + dx < W) & (y + dy >= 0) & (y + dy < H)
                zb[y[ok] + dy, x[ok] + dx] = S[o[ok], 2]
                if want_normals:
                    nb[y[ok] + dy, x[ok] + dx] = N[o[ok]]
    return zb, nb


_VIEWS = {'front': (0, 0), '34': (-38, 5), '34r': (38, 5), 'profile': (-90, 0), 'profile_r': (90, 0),
          'back': (180, 0), 'top': (0, 80), 'low': (-20, -25)}


def render(V, Fc, view='front', size=900, center=None, extent=None, normals=None, light=(-0.55, 0.6, -0.6),
           shadows=True, color=(0.86, 0.85, 0.82)):
    """Orthographic preview -> (size,size,3) uint8 image. view = name in front/34/34r/profile/back/top/low
    or (azimuth_deg, elevation_deg): azimuth 0 looks along +Y at the front, -90 = left profile.
    center/extent choose the framed region (metres); light is in camera space (right, up, forward)."""
    from scipy import ndimage
    az, el = _VIEWS[view] if isinstance(view, str) else view
    a, e = np.radians(az), np.radians(el)
    fwd = np.array([-np.sin(a) * np.cos(e), np.cos(a) * np.cos(e), -np.sin(e)])
    right = np.array([np.cos(a), np.sin(a), 0.0])
    up = np.cross(right, fwd)
    V = np.asarray(V, F)
    N = vertex_normals(V, Fc) if normals is None else normals
    if center is None:
        center = 0.5 * (V.min(0) + V.max(0))
    if extent is None:
        extent = float(np.linalg.norm(V.max(0) - V.min(0))) * 0.75
    q = (V - _v(center)).astype(np.float64)
    W = H = size
    sc = size / extent
    S = np.stack([q @ right * sc + W / 2, H / 2 - q @ up * sc, q @ fwd], 1)
    zb, nb = _raster(S, N, Fc, W, H)
    hit = zb < 1e8
    nrm = nb / np.maximum(np.linalg.norm(nb, axis=2, keepdims=True), 1e-9)
    L = light[0] * right + light[1] * up + light[2] * fwd
    L /= np.linalg.norm(L)
    ndl = np.clip(nrm @ L.astype(F), 0, 1)
    sh = np.ones((H, W), F)
    if shadows:
        lr = np.cross(L, [0, 0, 1.0]); lr /= np.linalg.norm(lr)
        lu = np.cross(lr, L)
        ls = 2.0 * sc
        SW = int(size * 2.0)
        allq = q
        Sl = np.stack([allq @ lr * ls + SW / 2, SW / 2 - allq @ lu * ls, -(allq @ L)], 1)
        zl, _ = _raster(Sl, None, Fc, SW, SW, want_normals=False)
        ys, xs = np.nonzero(hit)
        wp = ((xs - W / 2) / sc)[:, None] * right + ((H / 2 - ys) / sc)[:, None] * up + zb[ys, xs][:, None] * fwd
        lx = np.clip(np.round(wp @ lr * ls + SW / 2).astype(int), 0, SW - 1)
        ly = np.clip(np.round(SW / 2 - wp @ lu * ls).astype(int), 0, SW - 1)
        lit = (-(wp @ L)) < zl[ly, lx] + extent * (0.004 + 0.02 * (1 - ndl[ys, xs]) ** 2)      # slope-scaled bias
        sh[ys, xs] = lit
        sh = ndimage.gaussian_filter(sh, 1.2)
    zf = np.where(hit, zb, np.nan)
    zfill = np.where(hit, zb, zb[hit].max() if hit.any() else 0)
    cav = (zfill - ndimage.gaussian_filter(zfill, size * 0.012)) / extent
    ao = np.clip(1 - 9.0 * np.clip(cav, 0, None), 0.45, 1) * np.clip(1 - 2.5 * cav, 0.9, 1.12)
    fill = np.clip(nrm @ (0.6 * right + 0.2 * up - 0.75 * fwd).astype(F), 0, 1)
    rim = np.clip(nrm @ (0.3 * up - 1.0 * fwd).astype(F) / 1.05, 0, 1)
    shade = (0.16 + 0.74 * ndl * (0.25 + 0.75 * sh) + 0.16 * fill + 0.08 * rim) * ao
    img = np.clip(shade[..., None] * _v(color) * 1.05, 0, 1) ** (1 / 1.6)
    bg = np.linspace(0.30, 0.20, H, dtype=F)[:, None, None] * np.ones((1, W, 3), F)
    img = np.where(hit[..., None], img, bg)
    return (img * 255).astype(np.uint8)


def render_views(V, Fc, path, views=('front', '34', 'profile'), size=800, center=None, extent=None, **kw):
    """Render several views side by side into one PNG (and return the path). Look at it!"""
    from PIL import Image
    N = vertex_normals(np.asarray(V, F), Fc)
    ims = [render(V, Fc, v, size, center, extent, normals=N, **kw) for v in views]
    Image.fromarray(np.concatenate(ims, 1)).save(path)
    return path
