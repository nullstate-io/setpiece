"""Sets: complete, physically built 3D environments a subject can be dropped into.

    list_sets() -> {name: doc}
    build_set(name, center, radius, floor_z, out_dir=None, view_dir=None, seed=1, **opts) -> dict

A set is generated procedurally (numpy) at real-world scale AROUND the subject: `center`/`radius` are the subject's
bounding sphere, `floor_z` its lowest z. The supporting surface (plinth top, bench mat, shelf board, ground) is placed
exactly at `floor_z` under the subject, so the subject never has to move: `subject_transform` is the identity unless
noted. The set's open side faces -Y (where the camera normally is: azimuth 0); with `view_dir` (camera -> subject) and
`yaw="auto"` the set turns just enough to keep the camera inside its safe azimuth range.

Returned dict: models (GLB cached under out_dir, one node per element named `stage_set_<element>`, descriptive `set_*` material names), primitives,
materials ({"name", "preset", "override"} or inline core dicts), lights (practicals: windows, spots, lamps; watts,
already scaled by distance), env, volumes / effects (suggestions, e.g. haze for shafts), subject_transform,
camera_hints, notes, stats. Common options: subject_size [sx,sy,sz] (bbox; better fit than the sphere), yaw (deg or
"auto"), intensity (light multiplier), subject_files [(glb, 4x4 or None)] (armory_rack fits its cradles to the mesh).
Everything is deterministic for a given seed. `python3 -m setpiece.sets` lists the sets.
"""
import hashlib, json, math, os
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets", "sets")
DATA = os.path.join(ROOT, "setpiece", "data", "sets.json")
VERSION = 10          # bump to invalidate cached GLBs
NODE_PREFIX = "stage_set_"   # GLB node names start with "stage": setpiece.qa then treats set elements as stage, not subject

# ------------------------------------------------------------------------------------------------ geometry kit
# A "piece" is (V [n,3], F [m,3], N [n,3]) in Z-up metres with per-vertex normals (flat pieces have split vertices).

def _clean(V, F, N):
    V = np.asarray(V, float).reshape(-1, 3); F = np.asarray(F, int).reshape(-1, 3); N = np.asarray(N, float).reshape(-1, 3)
    P = V[F]
    a = np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)
    return V, F[a > 1e-13], N


def flat(V, F):
    """Flat-shaded piece: every triangle gets its own vertices and its face normal."""
    V = np.asarray(V, float).reshape(-1, 3); F = np.asarray(F, int).reshape(-1, 3)
    P = V[F]
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    l = np.linalg.norm(n, axis=1); k = l > 1e-13
    P = P[k]; n = n[k] / l[k, None]
    return P.reshape(-1, 3), np.arange(len(P) * 3).reshape(-1, 3), np.repeat(n, 3, axis=0)


def smooth(V, F):
    V = np.asarray(V, float).reshape(-1, 3); F = np.asarray(F, int).reshape(-1, 3)
    P = V[F]
    fn = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    N = np.zeros_like(V)
    for i in range(3):
        np.add.at(N, F[:, i], fn)
    l = np.linalg.norm(N, axis=1); l[l < 1e-20] = 1
    return _clean(V, F, N / l[:, None])


def quads(Q):
    Q = np.asarray(Q, int).reshape(-1, 4)
    return np.concatenate([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]])


def rot(deg, axis="z"):
    a = math.radians(deg); c, s = math.cos(a), math.sin(a)
    if axis == "z": return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])
    if axis == "x": return np.array([[1.0, 0, 0], [0, c, -s], [0, s, c]])
    return np.array([[c, 0, s], [0, 1.0, 0], [-s, 0, c]])


def xf(piece, t=(0, 0, 0), rz=0.0, rx=0.0, ry=0.0, R=None, s=None):
    """Transform a piece: scale s (number or [sx,sy,sz]), rotate (rx, ry, rz in that order, or matrix R), translate t."""
    V, F, N = piece
    if s is not None:
        s3 = np.ones(3) * np.asarray(s, float)
        V = V * s3; N = N / s3
        N = N / np.maximum(np.linalg.norm(N, axis=1), 1e-20)[:, None]
    if R is None:
        R = rot(rz, "z") @ rot(ry, "y") @ rot(rx, "x")
    return V @ R.T + np.asarray(t, float), F, N @ R.T


def join(*pieces):
    Vs, Fs, Ns, o = [], [], [], 0
    for p in pieces:
        if isinstance(p, list):
            p = join(*p)
        if p is None or len(p[1]) == 0:
            continue
        Vs.append(p[0]); Fs.append(p[1] + o); Ns.append(p[2]); o += len(p[0])
    if not Vs:
        return np.zeros((0, 3)), np.zeros((0, 3), int), np.zeros((0, 3))
    return np.concatenate(Vs), np.concatenate(Fs), np.concatenate(Ns)


def box(size, pos=(0, 0, 0), bevel=None, rz=0.0):
    """Chamfered box centred at pos. bevel None = small automatic chamfer, 0 = raw box (hidden / structural parts)."""
    h = [abs(float(s)) / 2 for s in size]
    m = min(h)
    bv = min(0.004 if bevel is None else float(bevel), m * 0.45)
    V, ids, F = [], {}, []

    def vid(sg, a):
        key = (tuple(sg), a if bv > 0 else 0)
        if key not in ids:
            ids[key] = len(V)
            V.append([sg[i] * (h[i] - (0.0 if i == a or bv <= 0 else bv)) for i in range(3)])
        return ids[key]

    def sgn(a, sa, b, sb, c, sc):
        s = [0, 0, 0]; s[a] = sa; s[b] = sb; s[c] = sc
        return s
    for a in range(3):
        b, c = (a + 1) % 3, (a + 2) % 3
        for s in (-1, 1):
            q = [vid(sgn(a, s, b, sb, c, sc), a) for sb, sc in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            F += [[q[0], q[1], q[2]], [q[0], q[2], q[3]]]
    if bv > 0:
        for c in range(3):
            a, b = (c + 1) % 3, (c + 2) % 3
            for sa in (-1, 1):
                for sb in (-1, 1):
                    q = [vid(sgn(a, sa, b, sb, c, -1), a), vid(sgn(a, sa, b, sb, c, 1), a), vid(sgn(a, sa, b, sb, c, 1), b), vid(sgn(a, sa, b, sb, c, -1), b)]
                    F += [[q[0], q[1], q[2]], [q[0], q[2], q[3]]]
        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    F.append([vid([sx, sy, sz], 0), vid([sx, sy, sz], 1), vid([sx, sy, sz], 2)])
    V = np.array(V, float); F = np.array(F, int)
    P = V[F]
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    flip = np.einsum("ij,ij->i", n, P.mean(axis=1)) < 0
    F[flip] = F[flip][:, ::-1]
    return xf(flat(V, F), t=pos, rz=rz)


def cbox(lo, hi, bevel=None):
    lo = np.asarray(lo, float); hi = np.asarray(hi, float)
    return box(np.abs(hi - lo), (lo + hi) / 2, bevel)


def lathe(profile, n=40, flat_sides=False, phase=0.0, smooth_deg=50.0):
    """Revolve profile [(r, z)...] about +Z. Order the profile bottom -> top along the OUTSIDE (counter-clockwise in
    the r-z half plane) so normals face out. Corners sharper than smooth_deg stay crisp. flat_sides + n=4 gives square
    mouldings (use r*sqrt(2), phase 45)."""
    P = np.asarray(profile, float)
    seg = []
    for i in range(len(P) - 1):
        d = P[i + 1] - P[i]; L = math.hypot(d[0], d[1])
        seg.append(None if L < 1e-12 else np.array([d[1] / L, -d[0] / L]))
    th = math.radians(phase) + np.arange(n + 1) * (2 * math.pi / n)
    cs, sn = np.cos(th), np.sin(th)
    cth = math.cos(math.radians(smooth_deg))
    V, N, F, base = [], [], [], 0
    for i, ns in enumerate(seg):
        if ns is None:
            continue
        n0 = n1 = ns
        if i > 0 and seg[i - 1] is not None and float(seg[i - 1] @ ns) > cth:
            n0 = seg[i - 1] + ns; n0 = n0 / np.linalg.norm(n0)
        if i + 1 < len(seg) and seg[i + 1] is not None and float(seg[i + 1] @ ns) > cth:
            n1 = seg[i + 1] + ns; n1 = n1 / np.linalg.norm(n1)
        for (r, z), nn in ((P[i], n0), (P[i + 1], n1)):
            V.append(np.stack([r * cs, r * sn, np.full(n + 1, z)], 1))
            N.append(np.stack([nn[0] * cs, nn[0] * sn, np.full(n + 1, nn[1])], 1))
        j = np.arange(n)
        a, b = base + j, base + j + 1
        c, d = base + n + 1 + j + 1, base + n + 1 + j
        F.append(np.stack([a, b, c], 1)); F.append(np.stack([a, c, d], 1))
        base += 2 * (n + 1)
    V = np.concatenate(V); N = np.concatenate(N); F = np.concatenate(F)
    if flat_sides:
        return flat(*_clean(V, F, N)[:2])
    return _clean(V, F, N)


def _zto(d):
    """Rotation matrix taking +Z to direction d."""
    d = np.asarray(d, float); d = d / np.linalg.norm(d)
    a = np.array([1.0, 0, 0]) if abs(d[0]) < 0.9 else np.array([0, 1.0, 0])
    x = np.cross(a, d); x /= np.linalg.norm(x)
    y = np.cross(d, x)
    return np.stack([x, y, d], 1)


def tube(p0, p1, r, n=12, r1=None):
    """Capped cylinder (or cone frustum with end radius r1) between two points."""
    p0 = np.asarray(p0, float); p1 = np.asarray(p1, float)
    L = float(np.linalg.norm(p1 - p0))
    if L < 1e-9:
        return None
    r1 = r if r1 is None else r1
    return xf(lathe([(0, 0), (r, 0), (r1, L), (0, L)], n), R=_zto(p1 - p0), t=p0)


def polyline_tube(points, r, n=8):
    return join(*[tube(points[i], points[i + 1], r, n) for i in range(len(points) - 1)])


def sweep(profile, path, closed=False, z=0.0, caps=True):
    """Extrude a closed profile [(out, up)...] (counter-clockwise) along an XY path; `out` is to the RIGHT of travel
    (outside for counter-clockwise closed paths). Corners are mitred. Flat shaded."""
    P = np.asarray(profile, float); Q = np.asarray(path, float)[:, :2]
    m, k = len(Q), len(P)
    pts = np.zeros((m, k, 3))
    for i in range(m):
        if closed:
            din, dout = Q[i] - Q[i - 1], Q[(i + 1) % m] - Q[i]
        else:
            din = Q[i] - Q[i - 1] if i > 0 else Q[1] - Q[0]
            dout = Q[i + 1] - Q[i] if i < m - 1 else din
        din = din / np.linalg.norm(din); dout = dout / np.linalg.norm(dout)
        r0 = np.array([din[1], -din[0]]); r1 = np.array([dout[1], -dout[0]])
        mit = (r0 + r1) / max(1.0 + float(r0 @ r1), 0.2)
        pts[i, :, 0] = Q[i, 0] + mit[0] * P[:, 0]
        pts[i, :, 1] = Q[i, 1] + mit[1] * P[:, 0]
        pts[i, :, 2] = z + P[:, 1]
    V = pts.reshape(-1, 3); Qd = []
    for i in range(m if closed else m - 1):
        i2 = (i + 1) % m
        for j in range(k):
            j2 = (j + 1) % k
            Qd.append([i * k + j, i2 * k + j, i2 * k + j2, i * k + j2])
    F = quads(Qd)
    if caps and not closed:
        cap = [[0, j, j + 1] for j in range(1, k - 1)] + [[(m - 1) * k, (m - 1) * k + j + 1, (m - 1) * k + j] for j in range(1, k - 1)]
        F = np.concatenate([F, np.array(cap, int)])
    return flat(V, F)


def ribbon(curve, x0, x1, nx=2):
    """Smooth sheet: a (y, z) curve extruded along X (paper sweeps, awnings)."""
    C = np.asarray(curve, float); xs = np.linspace(x0, x1, nx)
    V = np.array([[x, y, z] for (y, z) in C for x in xs])
    Q = [[i * nx + j, i * nx + j + 1, (i + 1) * nx + j + 1, (i + 1) * nx + j] for i in range(len(C) - 1) for j in range(nx - 1)]
    return smooth(V, quads(Q))


def arch_spandrel(width, t, n=20):
    """Fills the top of a rectangular opening so it becomes a round arch: local x across, y through the wall
    (0..t), z from the springing line (0) up to width/2."""
    r = width / 2.0
    V, Q = [], []
    for j in range(n + 1):
        a = math.pi * j / n
        x, zz = r * math.cos(a), r * math.sin(a)
        V += [[x, 0, zz], [x, 0, r], [x, t, zz], [x, t, r]]
    for j in range(n):
        a, b = 4 * j, 4 * (j + 1)
        Q += [[a, a + 1, b + 1, b], [a + 2, b + 2, b + 3, a + 3], [a, b, b + 2, a + 2]]
    return flat(V, quads(Q))


def _hash2(ix, iy, seed):
    h = (ix.astype(np.int64) * 374761393 + iy.astype(np.int64) * 668265263 + int(seed) * 2147483647) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((h ^ (h >> 16)) & 0xFFFF) / 65535.0


def vnoise(x, y, seed=0):
    ix, iy = np.floor(x), np.floor(y)
    fx, fy = x - ix, y - iy
    fx = fx * fx * (3 - 2 * fx); fy = fy * fy * (3 - 2 * fy)
    a, b = _hash2(ix, iy, seed), _hash2(ix + 1, iy, seed)
    c, d = _hash2(ix, iy + 1, seed), _hash2(ix + 1, iy + 1, seed)
    return (a + (b - a) * fx) * (1 - fy) + (c + (d - c) * fx) * fy


def fbm(x, y, seed=0, octaves=5, gain=0.5, lac=2.03):
    s, amp, f, tot = 0.0, 1.0, 1.0, 0.0
    for o in range(octaves):
        s = s + amp * (vnoise(x * f + 17.3 * o, y * f - 9.1 * o, seed + o) - 0.5)
        tot += amp; amp *= gain; f *= lac
    return s / tot * 2.0      # about -1..1


def heightfield(size, res, fn, warp=1.0):
    """Square terrain patch centred on the origin; fn(X, Y) -> Z (arrays). warp > 1 concentrates grid rows near the centre."""
    u = np.linspace(-1, 1, res)
    g = np.sign(u) * np.abs(u) ** warp * size / 2
    X, Y = np.meshgrid(g, g, indexing="xy")
    Z = fn(X, Y)
    V = np.stack([X.ravel(), Y.ravel(), Z.ravel()], 1)
    i = np.arange(res - 1)
    a = (i[None, :] + i[:, None] * res).ravel()
    return smooth(V, quads(np.stack([a, a + 1, a + res + 1, a + res], 1)))


_ICO = {}

def _icosphere(sub):
    if sub not in _ICO:
        import trimesh
        m = trimesh.creation.icosphere(subdivisions=sub, radius=1.0)
        _ICO[sub] = (np.array(m.vertices, float), np.array(m.faces, int))
    return _ICO[sub]


def rock(rng, size, sub=2, rough=0.22, squash=0.7):
    """Noisy icosphere boulder of roughly `size` metres across, flat-ish underside at z=0."""
    V, F = _icosphere(sub)
    d = np.ones(len(V))
    for o in range(4):
        k = rng.normal(size=3) * (1.4 + 1.3 * o); ph = rng.uniform(0, 6.28)
        d += rough / (1 + o) * np.sin(V @ k + ph)
    V2 = V * d[:, None] * np.array([rng.uniform(0.8, 1.3), rng.uniform(0.7, 1.1), squash * rng.uniform(0.7, 1.1)])
    V2[:, 2] = np.where(V2[:, 2] < -0.35, -0.35 + (V2[:, 2] + 0.35) * 0.25, V2[:, 2])
    V2 = V2 * (size / 2.0)
    V2[:, 2] -= V2[:, 2].min() * 0.6
    return xf(smooth(V2, F), rz=rng.uniform(0, 360))


def sphere(r, pos=(0, 0, 0), sub=2):
    V, F = _icosphere(sub)
    return (V * r + np.asarray(pos, float), F.copy(), V.copy())


def disc(r, z=0.0, n=48):
    return lathe([(r, z), (0, z)], n)


# ------------------------------------------------------------------------------------------------ profiles + parts
def _arc(cx, cz, r, a0, a1, n=6):
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)), cz + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


def plinth_profile(half, height, flare=None):
    """Classical pedestal silhouette [(r, z)] from z=0 to height: base block, torus, cove, die, astragal, ovolo, top
    slab. `half` = half width of the TOP surface."""
    fl = flare if flare is not None else max(0.03, min(0.09, 0.16 * half + 0.02))
    hb = min(0.18 * height, 0.12 + 1.2 * fl); ht = min(0.14 * height, 0.08 + 1.0 * fl)
    die = half - 0.7 * fl; rb = half + 0.4 * fl
    b = min(0.004, 0.1 * fl); z1 = height - ht
    tr = min(0.14 * hb, 0.5 * fl)
    p = [(0, 0), (rb - b, 0), (rb, b), (rb, 0.5 * hb), (rb - 0.15 * fl, 0.5 * hb + 0.15 * fl * 0.3)]
    p += _arc(die + 0.55 * fl, 0.66 * hb, tr, -80, 90, 7)
    p += [(die + 0.3 * fl, 0.84 * hb), (die + 0.1 * fl, 0.92 * hb), (die, hb)]
    p += [(die, z1 - 0.3 * fl), (die + 0.12 * fl, z1 - 0.26 * fl), (die + 0.12 * fl, z1 - 0.14 * fl), (die + 0.04 * fl, z1 - 0.1 * fl)]
    p += [(die + 0.25 * fl, z1), (die + 0.5 * fl, z1 + 0.2 * ht), (die + 0.66 * fl, z1 + 0.45 * ht)]
    p += [(half, z1 + 0.5 * ht), (half, height - b), (half - b, height), (0, height)]
    return p


def plinth_square(half, height, flare=None):
    pr = [(r * math.sqrt(2.0), z) for r, z in plinth_profile(half, height, flare)]
    return lathe(pr, 4, flat_sides=True, phase=45.0)


def plinth_round(radius, height, flare=None, n=56):
    return lathe(plinth_profile(radius, height, flare), n)


def cornice_profile(h=0.22, d=0.16):
    """(out, up) with up measured DOWN from the ceiling line (0 = top): attach with z = ceiling height."""
    return [(0, 0), (0, -h), (0.12 * d, -h), (0.12 * d, -0.86 * h), (0.3 * d, -0.8 * h), (0.42 * d, -0.62 * h), (0.46 * d, -0.45 * h),
            (0.6 * d, -0.4 * h), (0.6 * d, -0.3 * h), (0.86 * d, -0.2 * h), (d, -0.12 * h), (d, 0)]


def skirting_profile(h=0.16, d=0.022):
    return [(0, 0), (d, 0), (d, 0.72 * h), (0.75 * d, 0.84 * h), (0.6 * d, 0.9 * h), (0.25 * d, h), (0, h)]


def column(height, r, n=40, flutes=0):
    """Tuscan-ish column: square plinth block + torus base, shaft with entasis, necking, echinus, square abacus.
    Returns (shaft pieces, block pieces)."""
    hb, hc = 0.5 * r, 0.75 * r
    p = [(0, 0.38 * r), (1.3 * r, 0.38 * r)] + _arc(1.3 * r, 0.62 * r, 0.24 * r, -90, 90, 8)[1:] + [(1.08 * r, 0.86 * r), (1.08 * r, 0.95 * r), (r, 1.05 * r)]
    hs = height - hc - 1.05 * r
    for i in range(1, 15):
        t = i / 14.0
        p.append((r * (1.0 - 0.16 * t * t + 0.012 * math.sin(math.pi * t)), 1.05 * r + hs * t))   # entasis: slight swell, taper to 0.84 r
    rt = p[-1][0]; z = height - hc
    p += [(rt + 0.07 * r, z + 0.02 * r), (rt + 0.07 * r, z + 0.1 * r), (rt, z + 0.12 * r), (rt, z + 0.22 * r)]
    p += _arc(rt, z + 0.22 * r + 0.3 * r, 0.3 * r, -90, -5, 6)[1:] + [(rt + 0.34 * r, height - 0.2 * r), (0, height - 0.2 * r)]
    shaft = lathe(p, n)
    blocks = join(box([3.2 * r, 3.2 * r, 0.4 * r], (0, 0, 0.2 * r), 0.006), box([2.55 * r, 2.55 * r, 0.21 * r], (0, 0, height - 0.1 * r), 0.006))
    return shaft, blocks


def wall(axis, pos, a0, a1, z0, z1, t, openings=()):
    """Thick straight wall. axis 'x': runs along X at y in [pos, pos+t]; axis 'y': runs along Y at x in [pos, pos+t].
    openings: [(a_lo, a_hi, z_lo, z_hi)] rectangular holes (non-overlapping along the wall)."""
    out = []
    def blk(u0, u1, w0, w1):
        if u1 - u0 < 1e-6 or w1 - w0 < 1e-6:
            return
        lo, hi = sorted((pos, pos + t))
        if axis == "x":
            out.append(cbox([u0, lo, w0], [u1, hi, w1], 0))
        else:
            out.append(cbox([lo, u0, w0], [hi, u1, w1], 0))
    cur = a0
    for (o0, o1, oz0, oz1) in sorted(openings):
        blk(cur, o0, z0, z1); blk(o0, o1, z0, oz0); blk(o0, o1, oz1, z1); cur = o1
    blk(cur, a1, z0, z1)
    return join(*out)


def window(axis, pos, t, a0, a1, z0, z1, nx=2, nz=3, fw=0.05, depth=0.07, bar=0.028):
    """Frame + mullions + glass for a wall opening. Returns (frame piece, glass piece)."""
    lo, hi = sorted((pos, pos + t)); mid = (lo + hi) / 2
    fr = []
    def bx(u0, u1, w0, w1, d=depth, bev=0.004):
        if axis == "x": fr.append(cbox([u0, mid - d / 2, w0], [u1, mid + d / 2, w1], bev))
        else: fr.append(cbox([mid - d / 2, u0, w0], [mid + d / 2, u1, w1], bev))
    bx(a0 - 0.005, a0 + fw, z0, z1); bx(a1 - fw, a1 + 0.005, z0, z1); bx(a0, a1, z0 - 0.005, z0 + fw); bx(a0, a1, z1 - fw, z1 + 0.005)
    for i in range(1, nx):
        u = a0 + (a1 - a0) * i / nx; bx(u - bar / 2, u + bar / 2, z0, z1, depth * 0.8)
    for i in range(1, nz):
        w = z0 + (z1 - z0) * i / nz; bx(a0, a1, w - bar / 2, w + bar / 2, depth * 0.8)
    g = 0.004
    glass = cbox([a0, mid - g, z0], [a1, mid + g, z1], 0) if axis == "x" else cbox([mid - g, a0, z0], [mid + g, a1, z1], 0)
    room = -1.0 if t > 0 else 1.0          # the room is on the side the wall does NOT extend to
    slo, shi = (lo - 0.05, hi) if room < 0 else (lo, hi + 0.05)
    if axis == "x": fr.append(cbox([a0 - 0.06, slo, z0 - 0.04], [a1 + 0.06, shi, z0], 0.006))
    else: fr.append(cbox([slo, a0 - 0.06, z0 - 0.04], [shi, a1 + 0.06, z0], 0.006))
    return join(*fr), glass


def herringbone(x0, x1, y0, y1, z, pw=0.09, pl=0.45, gap=0.0015, rng=None, tones=3):
    """Herringbone parquet as individual bevelled planks (kept when their centre is inside the rectangle + margin).
    Returns 2 pieces, one per plank direction ((1,-1) and (1,1)), so each can carry wood grain along its planks."""
    rng = rng or np.random.default_rng(1)
    th = 0.012; cx0, cy0 = (x0 + x1) / 2, (y0 + y1) / 2
    span = max(x1 - x0, y1 - y0) + 2 * pl
    K = int(span / (pw * 1.414)) + 4; Mm = int(span / (pl * 1.414)) + 3
    k, m = np.meshgrid(np.arange(-K, K + 1), np.arange(-Mm, Mm + 1))
    k = k.ravel(); m = m.ravel()
    cs = math.sqrt(0.5)
    out = [[] for _ in range(tones)]
    for hx, hy, ang in ((pl / 2, pw / 2, -45.0), (pw / 2, pw + pl / 2, 45.0)):       # horizontal and vertical plank of the staircase
        ux = k * pw + m * pl + hx; uy = k * pw - m * pl + hy
        X = (ux + uy) * cs + cx0; Y = (-ux + uy) * cs + cy0                           # rotate the lattice by -45 degrees
        keep = (X > x0 - 0.01) & (X < x1 + 0.01) & (Y > y0 - 0.01) & (Y < y1 + 0.01)
        tpl = xf(box([pl - gap, pw - gap, th], (0, 0, 0), 0.0012), rz=ang)
        oi = 0 if ang < 0 else 1
        for (px, py) in zip(X[keep], Y[keep]):
            out[oi].append((tpl[0] + np.array([px, py, z - th / 2 - rng.uniform(0, 0.0006)]), tpl[1], tpl[2]))
    return [join(*o) for o in out[:2]]


def planks(x0, x1, y0, y1, z, pw=0.14, pl=1.8, gap=0.002, rng=None, tones=3, along="x"):
    """Strip floor / board wall cladding as individual boards with staggered joints. Returns `tones` pieces."""
    rng = rng or np.random.default_rng(1)
    out = [[] for _ in range(tones)]
    th = 0.015
    u0, u1, v0, v1 = (x0, x1, y0, y1) if along == "x" else (y0, y1, x0, x1)
    nrow = int(math.ceil((v1 - v0) / pw))
    for r in range(nrow):
        v = v0 + r * pw
        u = u0 - rng.uniform(0, pl)
        while u < u1:
            L = pl * rng.uniform(0.6, 1.0)
            a, b = max(u, u0), min(u + L, u1)
            if b - a > 0.02:
                sz = [b - a - gap, min(pw, v1 - v) - gap, th] if along == "x" else [min(pw, v1 - v) - gap, b - a - gap, th]
                c = ((a + b) / 2, v + min(pw, v1 - v) / 2, z - th / 2) if along == "x" else (v + min(pw, v1 - v) / 2, (a + b) / 2, z - th / 2)
                out[int(rng.integers(0, tones))].append(box(sz, c, 0.0012))
            u += L
    return [join(*o) for o in out]


def tiles(x0, x1, y0, y1, z, size=0.6, gap=0.002):
    """Checker stone tiles. Returns 2 pieces (light, dark)."""
    out = [[], []]
    nx, ny = int(math.ceil((x1 - x0) / size)), int(math.ceil((y1 - y0) / size))
    for i in range(nx):
        for j in range(ny):
            a = [x0 + i * size, y0 + j * size]; b = [min(a[0] + size, x1), min(a[1] + size, y1)]
            out[(i + j) % 2].append(cbox([a[0] + gap / 2, a[1] + gap / 2, z - 0.02], [b[0] - gap / 2, b[1] - gap / 2, z], 0.0015))
    return [join(*o) for o in out]


def light_stand(height, spread=0.45, r=0.014):
    """Photographic light stand: three splayed legs, brace, telescoping column. Origin on the floor under the column."""
    ps = [tube((0, 0, 0.12), (0, 0, height * 0.6), r), tube((0, 0, height * 0.58), (0, 0, height), r * 0.72), tube((0, 0, 0.3), (0, 0, 0.36), r * 1.7)]
    for k in range(3):
        a = math.radians(90 + 120 * k)
        foot = (spread * math.cos(a), spread * math.sin(a), 0.012)
        ps += [tube((0, 0, 0.33), foot, r * 0.7, 8), tube((0, 0, 0.13), (foot[0] * 0.55, foot[1] * 0.55, 0.19 * 0.6 + 0.012), r * 0.5, 8), sphere(r * 1.1, foot, 1)]
    return join(*ps)


def tripod(height=1.45, spread=0.5):
    """Camera tripod with a generic head and a blocky camera silhouette. Returns (legs piece, camera piece)."""
    apex = np.array([0, 0, height * 0.72]); ps = [tube(apex + [0, 0, -0.12], (0, 0, height), 0.016), sphere(0.045, apex, 1)]
    for k in range(3):
        a = math.radians(30 + 120 * k)
        foot = np.array([spread * math.cos(a), spread * math.sin(a), 0.01])
        mid = apex + (foot - apex) * 0.55
        ps += [tube(apex, mid, 0.015, 10), tube(mid, foot, 0.011, 10), sphere(0.016, foot, 1)]
    ps += [box([0.07, 0.09, 0.07], (0, 0, height + 0.03), 0.008), tube((0.02, 0, height + 0.02), (0.22, 0.1, height - 0.08), 0.007, 8)]
    cam = join(box([0.14, 0.07, 0.095], (0, 0, height + 0.113), 0.01), xf(lathe([(0, 0), (0.034, 0), (0.036, 0.07), (0.03, 0.075), (0, 0.075)], 24), rx=90, t=(0, -0.035, height + 0.11)),
               box([0.05, 0.05, 0.03], (0, 0.0, height + 0.17), 0.006))
    return join(*ps), cam


def softbox(w, h, depth=0.45):
    """Softbox housing (truncated pyramid, open front at y=0 facing -Y, apex behind at +Y) and a thin front rim.
    Returns (housing piece, rim piece, diffuser piece)."""
    a, b = 0.07, depth
    V = [[-w / 2, 0, -h / 2], [w / 2, 0, -h / 2], [w / 2, 0, h / 2], [-w / 2, 0, h / 2], [-a, b, -a], [a, b, -a], [a, b, a], [-a, b, a]]
    Q = [[0, 4, 5, 1], [1, 5, 6, 2], [2, 6, 7, 3], [3, 7, 4, 0], [4, 7, 6, 5]]
    rim = join(cbox([-w / 2 - 0.012, -0.02, -h / 2 - 0.012], [w / 2 + 0.012, 0.012, -h / 2 + 0.006]), cbox([-w / 2 - 0.012, -0.02, h / 2 - 0.006], [w / 2 + 0.012, 0.012, h / 2 + 0.012]),
               cbox([-w / 2 - 0.012, -0.02, -h / 2], [-w / 2 + 0.006, 0.012, h / 2]), cbox([w / 2 - 0.006, -0.02, -h / 2], [w / 2 + 0.012, 0.012, h / 2]))
    diff = cbox([-w / 2, 0.004, -h / 2], [w / 2, 0.008, h / 2], 0)
    return join(flat(V, quads(Q)), tube((0, b - 0.02, 0), (0, b + 0.12, 0), 0.06, 16)), rim, diff


def book(w=0.15, d=0.21, t=0.018):
    """Closed hardback lying flat, spine along -X. Returns (cover piece, pages piece)."""
    c = 0.0025
    cover = join(box([w, d, c], (0, 0, c / 2), 0.0008), box([w, d, c], (0, 0, t - c / 2), 0.0008), box([c, d, t], (-w / 2 + c / 2, 0, t / 2), 0.0008))
    pages = cbox([-w / 2 + c, -d / 2 + 0.004, c], [w / 2 - 0.004, d / 2 - 0.004, t - c], 0)
    return cover, pages


def cup(r=0.041, h=0.09):
    """Coffee mug with handle on a saucer. Returns (ceramic piece, coffee piece)."""
    w = 0.004
    p = [(0, 0.004), (r * 0.72, 0.004), (r * 0.78, 0.0), (r * 0.8, 0.004)] + [(r * (0.84 + 0.16 * math.sin(math.pi / 2 * min(1, t * 1.6))), 0.004 + (h - 0.004) * t) for t in np.linspace(0.08, 1, 9)]
    p += _arc(r - w / 2, h, w / 2, 0, 180, 6)[1:] + [(r - w, h * 0.5), (r * 0.8 - w, 0.012), (0, 0.012)]
    body = lathe(p, 40)
    hp = [(r * 0.97 + 0.030 * math.sin(a) ** 0.8, h * 0.5 + 0.027 * math.cos(a)) for a in np.linspace(0.12, math.pi - 0.12, 12)]
    handle = polyline_tube([(x, 0, z) for x, z in hp], 0.0052, 10)
    sr = r * 1.85
    saucer = lathe([(0, -0.012), (sr * 0.5, -0.012), (sr * 0.55, -0.008), (sr, -0.001), (sr, 0.002), (sr * 0.55, -0.004), (0, -0.004)], 48)
    coffee = lathe([(r - w - 0.0005, h * 0.86), (0, h * 0.86)], 32)
    return xf(join(body, handle, saucer), t=(0, 0, 0.012)), xf(coffee, t=(0, 0, 0.012))


def pen(length=0.14, r=0.0055):
    """Capped fountain pen lying along +X on z=0. Returns (barrel piece, trim piece)."""
    barrel = lathe([(0, 0), (r * 0.55, 0), (r * 0.95, 0.006), (r, length * 0.5), (r * 1.08, length * 0.5), (r * 1.08, length - 0.006), (r * 0.6, length), (0, length)], 20)
    trim = join(lathe([(r * 1.1, length * 0.5), (r * 1.14, length * 0.5), (r * 1.14, length * 0.5 + 0.004), (r * 1.1, length * 0.5 + 0.004)], 20),
                box([0.0022, 0.0018, length * 0.3], (r * 1.2, 0, length * 0.8), 0.0005))
    R = _zto((1, 0, 0))
    return xf(barrel, R=R, t=(-length / 2, 0, r * 1.08)), xf(trim, R=R, t=(-length / 2, 0, r * 1.08))


def rope_post(h=0.95, r=0.024):
    p = [(0, 0), (0.16, 0), (0.16, 0.012), (0.15, 0.022), (0.05, 0.04), (r, 0.07), (r, h - 0.1), (r * 1.5, h - 0.09), (r * 1.5, h - 0.07), (r, h - 0.06), (r, h - 0.04)]
    p += _arc(0, h, 0.045, -60, 90, 8)
    return lathe(p, 32)


def catenary(p0, p1, sag, r=0.016, n=14):
    p0 = np.asarray(p0, float); p1 = np.asarray(p1, float)
    pts = [p0 + (p1 - p0) * t - np.array([0, 0, sag * 4 * t * (1 - t)]) for t in np.linspace(0, 1, n)]
    return polyline_tube(pts, r, 10)


def lamp_shade(r=0.2, h=0.16):
    """Enamel pendant shade, opening downwards, top at z=0. Returns (outer piece, inner piece)."""
    outer = lathe([(r, -h), (r * 1.02, -h + 0.004), (r * 0.9, -h * 0.55), (r * 0.42, -h * 0.12), (0.035, -0.02), (0.035, 0.05), (0, 0.05)], 40)
    inner = lathe([(0, -0.025), (0.03, -0.025), (r * 0.4, -h * 0.14), (r * 0.88, -h * 0.56), (r * 0.985, -h), (r, -h)], 40)
    return outer, inner


# ------------------------------------------------------------------------------------------------ materials
# set material name -> (preset or None, override / inline core params)
MATS = {
    "set_wall_plaster_warm": ("plaster_white", {"base": [0.50, 0.45, 0.38], "subsurface": 0}),
    "set_wall_plaster_white": ("plaster_white", {"base": [0.72, 0.70, 0.66], "subsurface": 0}),
    "set_wall_dark": ("plaster_white", {"base": [0.085, 0.088, 0.095], "subsurface": 0}),
    "set_wall_niche": ("plaster_white", {"base": [0.30, 0.20, 0.16], "subsurface": 0}),
    "set_moulding_stone": ("limestone", {"subsurface": 0}),
    "set_plinth_stone": ("marble_carrara_base", {"subsurface": 0}),
    "set_plinth_dark": (None, {"base": [0.016, 0.016, 0.018], "roughness": 0.34}),
    "set_floor_oak_a": ("oak", {}, {"wood": {"axis": [0, 1, 0], "center": [7.0, 0, -5.0]}}), "set_floor_oak_b": ("oak", {"base": [0.42, 0.29, 0.16]}, {"wood": {"axis": [0, 1, 0], "center": [-6.0, 0, -6.0]}}),
    "set_floor_oak_c": ("oak", {"base": [0.36, 0.25, 0.14]}, {"wood": {"axis": [0, 1, 0], "center": [3.0, 0, -8.0]}}),
    "set_floor_oak_diag_a": ("oak", {}, {"wood": {"axis": [0.7071, -0.7071, 0], "center": [4.0, 4.0, -6.0]}}),
    "set_floor_oak_diag_b": ("oak", {"base": [0.44, 0.31, 0.17]}, {"wood": {"axis": [0.7071, 0.7071, 0], "center": [-4.0, 4.0, -6.0]}}),
    "set_floor_stone_light": ("marble_carrara", {"subsurface": 0, "roughness": 0.18}),
    "set_floor_stone_dark": ("marble_nero", {"subsurface": 0, "roughness": 0.16}),
    "set_floor_subfloor": (None, {"base": [0.02, 0.018, 0.015], "roughness": 0.9}),
    "set_floor_concrete": ("concrete_polished", {"roughness": 0.36, "specular": 0.5}),
    "set_floor_dark": (None, {"base": [0.06, 0.06, 0.065], "roughness": 0.4}),
    "set_concrete_board_formed": ("concrete_board_formed", {}),
    "set_concrete_block": ("concrete", {}),
    "set_ceiling": (None, {"base": [0.55, 0.53, 0.50], "roughness": 0.9}),
    "set_window_frame_white": ("paint_satin_white", {}),
    "set_window_frame_steel": ("powder_coat_black", {}),
    "set_glass_window": (None, {"base": [1, 1, 1], "roughness": 0.0, "transmission": 1, "ior": 1.5, "thin": True, "no_shadow": True}),
    "set_glass_vitrine": (None, {"base": [1, 1, 1], "roughness": 0.0, "transmission": 1, "ior": 1.5, "thin": True, "no_shadow": True}),
    "set_brass": ("brass_polished", {}), "set_brass_plaque": ("brass_brushed", {}),
    "set_rope_velvet": ("velvet_red", {}),
    "set_label_card": ("paper_white", {}),
    "set_metal_black": ("powder_coat_black", {}),
    "set_metal_frame": ("stainless_brushed", {}),
    "set_steel_legs": ("powder_coat_grey", {}),
    "set_cast_iron_vise": ("paint_matte_navy_grey", {}),
    "set_steel_tools": ("tool_steel_ground", {}),
    "set_tool_handle_red": ("plastic_red", {}),
    "set_tool_handle_wood": ("maple", {}, {"wood": {"axis": [0, 0, 1], "center": [0.5, 0.5, 0]}}),
    "set_fabric_riser": ("linen_natural", {"base": [0.27, 0.26, 0.24]}),
    "set_felt_pad": ("felt_grey", {"base": [0.10, 0.10, 0.11]}),
    "set_felt_green": ("felt_green", {}),
    "set_bench_wood": ("wood_weathered", {"base": [0.36, 0.26, 0.17]}, {"wood": {"axis": [1, 0, 0], "center": [0, 2.5, -3.0]}}),
    "set_bench_mat": ("cutting_mat", {}),
    "set_pegboard": ("cardboard", {"base": [0.42, 0.31, 0.2], "roughness": 0.7}),
    "set_pegboard_holes": (None, {"base": [0.02, 0.016, 0.012], "roughness": 0.9}),
    "set_lamp_enamel": (None, {"base": [0.02, 0.075, 0.045], "roughness": 0.3, "clearcoat": 0.6, "clearcoat_roughness": 0.08}),
    "set_lamp_inner_white": ("paint_gloss_white", {}),
    "set_bulb_glow": (None, {"base": [1, 1, 1], "roughness": 0.5, "emission": [1.0, 0.72, 0.42], "emission_strength": 6.0}),
    "set_cord_black": ("rubber_black", {}),
    "set_panel_walnut": ("walnut_oiled", {}, {"wood": {"axis": [0, 0, 1], "center": [3.0, 4.0, 0]}}),
    "set_wood_dark": ("oak_dark", {}, {"wood": {"axis": [1, 0, 0], "center": [0, 3.0, 4.0]}}),
    "set_desk_wood": ("walnut", {}, {"wood": {"axis": [1, 0, 0], "center": [0, 2.0, -3.5]}}),
    "set_desk_wood_legs": ("walnut", {}, {"wood": {"axis": [0, 0, 1], "center": [3.0, 3.0, 0]}}),
    "set_leather_mat": ("leather_brown", {}),
    "set_leather_pad": ("leather_black", {}),
    "set_book_cover": ("bookcloth_red", {}), "set_book_cover_b": ("bookcloth_red", {"base": [0.05, 0.12, 0.2]}), "set_book_cover_c": ("bookcloth_red", {"base": [0.16, 0.13, 0.08]}),
    "set_book_pages": ("paper_parchment", {}),
    "set_pen_black": ("plastic_gloss_black", {}), "set_pen_trim": ("gold_polished", {}),
    "set_ceramic_white": ("paint_gloss_white", {"base": [0.82, 0.8, 0.76]}),
    "set_coffee": (None, {"base": [0.03, 0.015, 0.008], "roughness": 0.03, "specular": 1.0}),
    "set_paper_sweep": ("paper_backdrop", {}),
    "set_softbox_fabric": ("backdrop_black", {}),
    "set_softbox_diffuser": (None, {"base": [0.9, 0.9, 0.9], "roughness": 0.6, "emission": [1, 1, 1], "emission_strength": 2.0, "no_shadow": True}),
    "set_vflat_white": ("paper_white", {"base": [0.85, 0.85, 0.84]}),
    "set_vflat_black": ("backdrop_black", {}),
    "set_stand_metal": ("anodized_black_matte", {}),
    "set_stand_chrome": ("chrome_satin", {}),
    "set_camera_prop": ("plastic_matte_black", {}),
    "set_led_strip": (None, {"base": [1, 1, 1], "roughness": 0.5, "emission": [1.0, 0.82, 0.6], "emission_strength": 5.0, "no_shadow": True}),
    "set_aluminum_channel": ("aluminum_brushed", {}),
    "set_shelf_wood": ("walnut", {}, {"wood": {"axis": [1, 0, 0], "center": [0, 2.0, -3.5]}}),
    "set_shelf_wood_upright": ("walnut", {}, {"wood": {"axis": [0, 0, 1], "center": [3.0, 3.0, 0]}}),
    "set_shelf_back": ("linen_natural", {"base": [0.20, 0.19, 0.17]}),
    "set_vase_ceramic": ("ceramic_bisque", {}),
    "set_marble_column": ("marble_carrara", {"subsurface": 0, "roughness": 0.3}),
    "set_marble_wall": ("travertine_filled", {"subsurface": 0}),
    "set_ground_sand": ("sand", {}), "set_rock_sandstone": ("sandstone", {}),
    "set_ground_soil": ("soil", {"procs": [{"type": "soil"}, {"type": "moss", "coverage": 0.38, "color": [0.06, 0.12, 0.03], "color2": [0.11, 0.16, 0.05]}]}), "set_rock_mossy": ("stone_mossy", {}), "set_bark": ("bark", {}),
    "set_leaf_brown": (None, {"base": [0.20, 0.10, 0.035], "roughness": 0.65}), "set_leaf_ochre": (None, {"base": [0.36, 0.22, 0.05], "roughness": 0.6}),
    "set_ground_snow": ("snow", {"subsurface": 0}), "set_rock_granite": ("granite_grey", {}),
}


def _material_dicts(used):
    out = []
    for n in sorted(used):
        ent = MATS.get(n, (None, {"base": [0.5, 0.5, 0.5], "roughness": 0.6}))
        preset, ov = ent[0], dict(ent[1])
        if preset and len(ent) > 2:          # patch parameters of the preset's procedural layers (e.g. wood grain axis per board direction)
            try:
                from . import materials as M
                procs = [dict(p) for p in (ov.get("procs") or M.library()[preset]["params"].get("procs") or [])]
                for p in procs:
                    p.update(ent[2].get(p.get("type"), {}))
                if procs:
                    ov["procs"] = procs
            except Exception:
                pass
        if preset:
            d = {"name": n, "preset": preset}
            if ov:
                d["override"] = dict(ov)
        else:
            d = dict(ov); d["name"] = n
        out.append(d)
    return out


def resolve_materials(mats):
    """Turn the `materials` list of a set into plain core material dicts (presets looked up in the library; a
    missing preset falls back to a neutral grey with the override applied)."""
    from . import materials as M
    lib = M.library()
    out = []
    for m in mats:
        if "preset" in m:
            p = dict(lib[m["preset"]]["params"]) if m["preset"] in lib else {"base": [0.5, 0.5, 0.5], "roughness": 0.6}
            p.update(m.get("override") or {}); p["name"] = m["name"]
            out.append(p)
        else:
            out.append(dict(m))
    return out


def _preview_colour(name):
    preset, ov = MATS.get(name, (None, {}))[:2]
    if "base" in ov:
        return list(ov["base"])
    try:
        from . import materials as M
        return list(M.library()[preset]["params"].get("base", [0.5, 0.5, 0.5]))
    except Exception:
        return [0.5, 0.5, 0.5]


# ------------------------------------------------------------------------------------------------ builder context
class _Ctx:
    def __init__(self, name, center, radius, floor_z, seed, opts):
        self.name = name; self.R = max(float(radius), 1e-3); self.seed = int(seed); self.o = dict(opts)
        self.h = max(2.0 * (float(center[2]) - float(floor_z)), 0.3 * self.R)
        sz = opts.get("subject_size")
        if sz:
            self.fx, self.fy = max(float(sz[0]), 0.02 * self.R), max(float(sz[1]), 0.02 * self.R)
            self.h = max(float(sz[2]), 0.02 * self.R)
        else:
            self.fx = self.fy = 1.15 * self.R
        self.fp = max(self.fx, self.fy)
        self.I = float(opts.get("intensity", 1.0))
        self.rng = np.random.default_rng(self.seed * 7919 + 13)
        self.el = []; self.idx = {}; self.used = set()
        self.lights = []; self.prims = []; self.volumes = []; self.effects = []; self.notes = []
        self.env = {"type": "color", "color": [0.02, 0.02, 0.02], "strength": 1.0}
        self.hints = {}; self.az_limit = 60.0; self.yaw_lock = False
        self.support = "floor"; self.sz = float(center[2]) - float(floor_z)     # subject centre height above the support
        self.eps = 2e-4 * self.R

    def opt(self, k, default):
        v = self.o.get(k, default)
        return default if v is None else v

    def add(self, name, mat, *pieces):
        p = join(*pieces)
        if len(p[1]) == 0:
            return
        self.used.add(mat)
        if name in self.idx:
            e = self.idx[name]; e[2] = join(e[2], p)
        else:
            e = [name, mat, p]; self.idx[name] = e; self.el.append(e)

    def tris(self):
        return int(sum(len(e[2][1]) for e in self.el))

    # ---- lights (local frame). A full key at exposure 0 is ~5.4 W per m^2 of squared distance for area lights.
    def rect(self, name, pos, target, size, stops=0.0, color=(1, 1, 1), visible=False, spread=None):
        d = max(float(np.linalg.norm(np.subtract(pos, target))), 1e-3)
        L = {"type": "rect", "name": name, "pos": [float(x) for x in pos], "target": [float(x) for x in target], "size": [float(size[0]), float(size[1])],
             "color": [float(x) for x in color], "power": 5.4 * d * d * 2.0 ** stops * self.I, "camera_visible": bool(visible), "reflect_visible": True}
        if spread is not None:
            L["spread"] = float(spread)
        self.lights.append(L); return L

    def spot(self, name, pos, target, cone=40.0, stops=0.0, color=(1, 1, 1), radius=None, blend=0.35):
        d = max(float(np.linalg.norm(np.subtract(pos, target))), 1e-3)
        L = {"type": "spot", "name": name, "pos": [float(x) for x in pos], "target": [float(x) for x in target], "cone": float(cone), "blend": blend,
             "radius": float(radius if radius is not None else 0.03 * d), "color": [float(x) for x in color], "power": 22.0 * d * d * 2.0 ** stops * self.I}
        self.lights.append(L); return L

    def point(self, name, pos, ref, stops=0.0, color=(1, 1, 1), radius=0.03):
        d = max(float(np.linalg.norm(np.subtract(pos, ref))), 1e-3)
        L = {"type": "point", "name": name, "pos": [float(x) for x in pos], "radius": float(radius), "color": [float(x) for x in color],
             "power": 22.0 * d * d * 2.0 ** stops * self.I}
        self.lights.append(L); return L

    def sun(self, direction, irradiance=2.5, color=(1.0, 0.93, 0.82), angle=1.2):
        d = np.asarray(direction, float); d = d / np.linalg.norm(d)
        self.lights.append({"type": "sun", "name": "sun", "dir": [float(x) for x in d], "angle": angle, "irradiance": irradiance * self.I, "color": [float(x) for x in color]})


def _kelvin(k):
    try:
        from . import rigs
        return [float(x) for x in rigs.kelvin(k)]
    except Exception:
        return [1.0, 0.85, 0.7] if k < 4500 else [1.0, 1.0, 1.0]


def _shell(c, zf, W, y_back, y_front, H, wall_mat, floor_mat=None, left=True, right=True, t=0.25, left_open=(), right_open=(), back_open=(), ceiling=None, ceil_open=()):
    """Film-set style room: floor slab, back wall, optional side walls and ceiling; the -Y side stays open for the
    camera. Walls overlap each other and sink 0.15 m below the floor top (no light leaks)."""
    x0, x1 = -W / 2, W / 2
    if floor_mat:
        c.add("floor_slab", floor_mat, cbox([x0 - t, y_front, zf - 0.3], [x1 + t, y_back + t, zf], 0))
    c.add("wall_back", wall_mat, wall("x", y_back, x0 - t, x1 + t, zf - 0.15, zf + H + 0.02, t, back_open))
    if left:
        c.add("wall_left", wall_mat, wall("y", x0, y_front, y_back + 0.01, zf - 0.15, zf + H + 0.02, -t, left_open))
    if right:
        c.add("wall_right", wall_mat, wall("y", x1, y_front, y_back + 0.01, zf - 0.15, zf + H + 0.02, t, right_open))
    if ceiling:
        x_lo, x_hi = x0 - t, x1 + t
        ps = []
        cur = y_front
        for (ox0, ox1, oy0, oy1) in sorted(ceil_open, key=lambda o: o[2]):
            ps += [cbox([x_lo, cur, zf + H], [x_hi, oy0, zf + H + 0.2], 0), cbox([x_lo, oy0, zf + H], [ox0, oy1, zf + H + 0.2], 0), cbox([ox1, oy0, zf + H], [x_hi, oy1, zf + H + 0.2], 0)]
            cur = oy1
        ps.append(cbox([x_lo, cur, zf + H], [x_hi, y_back + t, zf + H + 0.2], 0))
        c.add("ceiling", ceiling, *ps)


def _trim(c, zf, W, y_back, y_front, H, mat, cornice=True, skirting=True, left=True, right=True):
    """Cornice and skirting swept around the three walls (mitred at the corners)."""
    x0, x1 = -W / 2, W / 2
    path = []
    if left: path.append((x0, y_front))
    path += [(x0, y_back), (x1, y_back)]
    if right: path.append((x1, y_front))          # this travel direction puts "right of travel" inside the room
    if cornice:
        c.add("cornice", mat, sweep(cornice_profile(), path, z=zf + H))
    if skirting:
        c.add("skirting", mat, sweep(skirting_profile(), path, z=zf))


def _floor_finish(c, kind, x0, x1, y0, y1, zf):
    if kind == "stone":
        a, b = tiles(x0, x1, y0, y1, zf, 0.6)
        c.add("floor_tiles_light", "set_floor_stone_light", a); c.add("floor_tiles_dark", "set_floor_stone_dark", b)
    elif kind == "planks":
        for i, p in enumerate(planks(x0, x1, y0, y1, zf, rng=c.rng, along="y")):
            c.add("floor_planks_" + "abc"[i], "set_floor_oak_" + "abc"[i], p)
    else:
        for i, p in enumerate(herringbone(x0, x1, y0, y1, zf, rng=c.rng)):
            c.add("floor_herringbone_" + "ab"[i], "set_floor_oak_diag_" + "ab"[i], p)


def _support_height(c, eye=1.45, lo=0.3, hi=1.15):
    """Plinth height that brings the subject's upper third to about eye level."""
    return float(c.opt("plinth_height", min(hi, max(lo, eye - 0.8 * c.h))))


# ------------------------------------------------------------------------------------------------ the sets
def _museum_gallery(c):
    k = max(1.0, c.R / 0.9)
    a = c.fp * 0.52 + 0.04
    ph = _support_height(c); zf = -ph
    W, H = 5.6 * k, 4.3 * k
    yb, yf = a + 1.5 * k, -6.5 * k
    nw = max(1.5 * k, 3.2 * a + 0.5); nh0, nd = 0.22, 0.42          # niche: width, sill height, depth
    nrect = min(2.2 * k + c.h, H - 1.4 - nw / 2)
    wy0, wy1 = -2.6 * k, -0.4 * k
    _shell(c, zf, W, yb, yf, H, "set_wall_plaster_warm", "set_floor_subfloor", t=nd, back_open=[(-nw / 2, nw / 2, zf + nh0, zf + nh0 + nrect + nw / 2)],
           left_open=[(wy0, wy1, zf + 1.0, zf + 3.5 * k)], ceiling="set_ceiling" if c.opt("ceiling", True) else None, ceil_open=[(-1.0 * k, 1.0 * k, -1.6 * k, 0.3 * k)])
    c.add("niche_back", "set_wall_niche", cbox([-nw / 2 - 0.1, yb + nd - 0.02, zf], [nw / 2 + 0.1, yb + nd + 0.15, zf + H], 0))
    c.add("niche_arch", "set_wall_plaster_warm", xf(arch_spandrel(nw, nd), t=(0, yb, zf + nh0 + nrect)))
    c.add("niche_sill", "set_moulding_stone", cbox([-nw / 2 - 0.08, yb - 0.05, zf + nh0 - 0.05], [nw / 2 + 0.08, yb + nd, zf + nh0], 0.008))
    _floor_finish(c, c.opt("floor", "herringbone"), -W / 2, W / 2, max(yf, -4.2 * k), yb, zf + 0.012)
    _trim(c, zf + 0.012, W, yb, yf, H - 0.012, "set_moulding_stone")
    # pilasters flanking the niche
    for s in (-1, 1):
        x = s * (nw / 2 + 0.38 * k); pw = 0.34 * k
        c.add("pilasters", "set_moulding_stone", cbox([x - pw / 2, yb - 0.07, zf], [x + pw / 2, yb + 0.02, zf + H - 0.2], 0.008),
              cbox([x - pw / 2 - 0.04, yb - 0.11, zf], [x + pw / 2 + 0.04, yb + 0.02, zf + 0.3], 0.01),
              cbox([x - pw / 2 - 0.05, yb - 0.12, zf + H - 0.5], [x + pw / 2 + 0.05, yb + 0.02, zf + H - 0.38], 0.01),
              cbox([x - pw / 2 - 0.025, yb - 0.095, zf + H - 0.62], [x + pw / 2 + 0.025, yb + 0.02, zf + H - 0.56], 0.008))
    fr, gl = window("y", -W / 2, -nd, wy0, wy1, zf + 1.0, zf + 3.5 * k, 2, 4)
    c.add("window_frame", "set_window_frame_white", fr); c.add("window_glass", "set_glass_window", gl)
    # plinth + label + rope barrier
    c.add("plinth", "set_plinth_stone", xf(plinth_square(a, ph - c.eps), t=(0, 0, zf)))
    lx = nw / 2 + 0.38 * k
    c.add("label_plaque", "set_brass_plaque", cbox([lx - 0.09, yb - 0.085, zf + 1.3], [lx + 0.09, yb - 0.068, zf + 1.42], 0.002))
    c.add("label_card", "set_label_card", cbox([lx - 0.078, yb - 0.088, zf + 1.31], [lx + 0.078, yb - 0.084, zf + 1.41], 0))
    if c.opt("rope", True):
        px, py = a + 0.95, -(a + 0.75)
        for s in (-1, 1):
            c.add("rope_posts", "set_brass", xf(rope_post(), t=(s * px, py, zf + 0.012)))
        c.add("rope", "set_rope_velvet", catenary((-px, py, zf + 0.012 + 0.9), (px, py, zf + 0.012 + 0.9), 0.16))
    # track + spot cans
    ty, tz = -2.0 * k, zf + H - 0.06
    c.add("light_track", "set_metal_black", cbox([-1.6 * k, ty - 0.02, tz - 0.03], [1.6 * k, ty + 0.02, tz + 0.06], 0.004))
    tgt = (0, 0, c.sz)
    warm = _kelvin(3700)
    for i, s in enumerate((-1, 1)):
        p = np.array([s * 1.25 * k, ty, tz - 0.16])
        d = np.array(tgt) - p; d /= np.linalg.norm(d)
        c.add("spot_cans", "set_metal_black", xf(lathe([(0, 0), (0.05, 0), (0.055, 0.14), (0.045, 0.14), (0.04, 0.02), (0, 0.02)], 20), R=_zto(d), t=p - d * 0.03), tube(p - d * 0.02, (p[0], ty, tz), 0.01, 8))
        c.spot("track_spot_" + "lr"[i], p + d * 0.13, tgt, cone=30, stops=0.3 if s < 0 else -1.2, color=warm)
    c.rect("skylight", (0, -0.65 * k, zf + H + 0.6), (0, -0.2, zf + 0.5), (1.9 * k, 1.8 * k), stops=-0.6, color=_kelvin(6200), spread=0.55)
    c.rect("window_light", (-W / 2 - nd - 0.7, (wy0 + wy1) / 2, zf + 2.4 * k), (W / 2, (wy0 + wy1) / 2, zf + 2.4 * k), ((wy1 - wy0) * 1.9, 4.2 * k), stops=-1.6, color=_kelvin(5600))
    c.env = {"type": "color", "color": [0.9, 0.78, 0.62], "strength": 0.035, "background": {"mode": "color", "color": [0.012, 0.011, 0.01]}}
    c.effects = [{"type": "haze", "density": 0.25, "note": "makes the skylight shaft and spot cones faintly visible"}]
    c.volumes = [{"type": "fog", "name": "gallery_haze", "density": 0.06, "albedo": 0.95, "g": 0.4, "bmin": [-W / 2, yf * 0.5, zf], "bmax": [W / 2, yb, zf + H]}]
    c.support = "plinth_top"; c.az_limit = 55
    c.hints.update(elevation=[-5, 25], best={"azimuth": 20, "elevation": 6}, max_distance=abs(yf) - 0.5, focal_mm=[50, 135], wall_clearance=min(W / 2, abs(yf)) - 0.4, side_clearance=W / 2 - 0.35)
    c.notes.append("Sculpture gallery bay %.1f m wide, %.1f m high; plinth %.2f m high, top %.2f m square; arched niche behind the subject; window on the left (-X), skylight above." % (W, H, ph, 2 * a))


def _museum_vitrine(c):
    k = max(1.0, c.R / 0.9)
    ax, ay = c.fx * 0.68 + 0.07, c.fy * 0.68 + 0.07
    rh = min(0.12, 0.03 + 0.06 * c.h)
    gh = c.h * 1.3 + 0.14 + rh
    bh = float(c.opt("base_height", min(1.0, max(0.35, 1.35 - c.h)))); zf = -rh - bh
    W, H = 6.0 * k, 3.6 * k; yb, yf = ay + 1.7 * k, -6.0 * k
    _shell(c, zf, W, yb, yf, H, "set_wall_dark", "set_floor_subfloor", left=False, right=False)
    _floor_finish(c, c.opt("floor", "planks"), -W / 2, W / 2, max(yf, -4.0 * k), yb, zf + 0.012)
    c.add("skirting", "set_plinth_dark", sweep(skirting_profile(0.12), [(-W / 2, yb), (W / 2, yb)], z=zf + 0.012))
    c.add("case_base", "set_plinth_dark", cbox([-ax - 0.02, -ay - 0.02, zf + 0.06], [ax + 0.02, ay + 0.02, -rh], 0.004), cbox([-ax + 0.02, -ay + 0.02, zf], [ax - 0.02, ay - 0.02, zf + 0.07], 0))
    c.add("case_deck", "set_fabric_riser", cbox([-ax + 0.012, -ay + 0.012, -rh - 0.002], [ax - 0.012, ay - 0.012, -rh + 0.004], 0))
    rx, ry = min(ax - 0.035, c.fx * 0.56 + 0.02), min(ay - 0.035, c.fy * 0.56 + 0.02)
    c.add("riser", "set_fabric_riser", cbox([-rx, -ry, -rh], [rx, ry, -c.eps], 0.004))
    fb = 0.012; zt = -rh + gh
    fr = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            fr.append(cbox([sx * ax - fb / 2, sy * ay - fb / 2, -rh], [sx * ax + fb / 2, sy * ay + fb / 2, zt], 0.002))
    for s in (-1, 1):
        for z in (-rh + fb / 2, zt - fb / 2):
            fr.append(cbox([-ax, s * ay - fb / 2, z - fb / 2], [ax, s * ay + fb / 2, z + fb / 2], 0.002))
            fr.append(cbox([s * ax - fb / 2, -ay, z - fb / 2], [s * ax + fb / 2, ay, z + fb / 2], 0.002))
    c.add("case_frame", "set_metal_frame", *fr)
    g = 0.003
    c.add("case_glass", "set_glass_vitrine", cbox([-ax, -ay - g, -rh], [ax, -ay + g, zt], 0), cbox([-ax, ay - g, -rh], [ax, ay + g, zt], 0),
          cbox([-ax - g, -ay, -rh], [-ax + g, ay, zt], 0), cbox([ax - g, -ay, -rh], [ax + g, ay, zt], 0))
    c.add("case_lid", "set_plinth_dark", cbox([-ax - 0.02, -ay - 0.02, zt], [ax + 0.02, ay + 0.02, zt + 0.07], 0.004))
    warm = _kelvin(4000)
    tgt = (0, 0, c.sz * 0.9)
    for i, (sx, sy) in enumerate(((-1, -1), (1, -1), (-1, 1), (1, 1))):
        p = np.array([sx * (ax - 0.05), sy * (ay - 0.05), zt - 0.012])
        c.add("case_spots", "set_metal_frame", xf(lathe([(0, 0), (0.016, 0), (0.016, 0.012), (0, 0.012)], 16), t=p))
        c.spot("case_spot_%d" % i, p - [0, 0, 0.004], tgt, cone=70, stops=(1.0 if sy < 0 else -0.4) + (0.4 if sx < 0 else 0), color=warm, radius=0.03, blend=0.6)
    c.add("case_led_strip", "set_led_strip", cbox([-ax * 0.8, -ay + 0.012, zt - 0.006], [ax * 0.8, -ay + 0.024, zt - 0.003], 0))
    c.rect("case_led_strip", (0, -ay + 0.018, zt - 0.008), tgt, (1.6 * ax, 0.012), stops=1.3, color=warm)
    c.rect("gallery_ambient", (0.5 * k, -2.5 * k, zf + H - 0.2), (0, 0, 0), (2.5 * k, 1.5 * k), stops=-2.6, color=_kelvin(4500), spread=0.6)
    c.spot("wall_wash", (0, yb - 1.6 * k, zf + H - 0.2), (0, yb, zf + 1.3), cone=75, stops=-2.2, color=warm)
    c.env = {"type": "color", "color": [0.6, 0.62, 0.7], "strength": 0.02, "background": {"mode": "color", "color": [0.008, 0.008, 0.009]}}
    c.support = "riser_top"; c.az_limit = 70
    c.hints.update(elevation=[0, 30], best={"azimuth": 25, "elevation": 10}, max_distance=abs(yf) - 0.5, focal_mm=[60, 135], glass=True, min_path_depth=8,
                   note="thin glass panes sit %.2f m in front of the subject: keep the camera outside the case" % (ay - c.fy / 2))
    c.notes.append("Glass case %.2f x %.2f x %.2f m on a %.2f m cabinet; fabric riser %.0f mm; four in-case LED spots in the lid." % (2 * ax, 2 * ay, gh, bh, rh * 1000))


def _workshop_bench(c):
    L = max(1.7, c.fx * 1.5 + 0.9); D = max(0.75, c.fy * 1.6 + 0.35)
    mt = 0.003; tt = 0.055; bh = 0.92; zf = -bh
    yb = D * 0.55; y0 = yb - D
    W, H = max(4.5, L + 2.0), 3.0
    _shell(c, zf, W, yb, -5.0, H, "set_wall_plaster_white", "set_floor_concrete", left=False, right=False)
    mx, my = max(0.45, c.fx * 1.2 + 0.1), max(0.3, min(D - 0.08, c.fy * 1.3 + 0.12))
    yc = max(y0 + my / 2 + 0.03, min(0.0, yb - my / 2 - 0.03))
    c.add("bench_mat", "set_bench_mat", cbox([-mx / 2, yc - my / 2, -mt], [mx / 2, yc + my / 2, -c.eps], 0.001))
    # top: three thick boards
    nb = 3
    for i in range(nb):
        c.add("bench_top", "set_bench_wood", cbox([-L / 2, y0 + D * i / nb + 0.001, -mt - tt], [L / 2, y0 + D * (i + 1) / nb - 0.001, -mt], 0.004))
    lg = 0.06
    for sx in (-1, 1):
        for y in (y0 + 0.06, yb - 0.06 - lg):
            c.add("bench_frame", "set_steel_legs", cbox([sx * (L / 2 - 0.1) - lg / 2, y, zf], [sx * (L / 2 - 0.1) + lg / 2, y + lg, -mt - tt], 0.004))
        c.add("bench_frame", "set_steel_legs", cbox([sx * (L / 2 - 0.1) - lg / 2, y0 + 0.06, zf + 0.18], [sx * (L / 2 - 0.1) + lg / 2, yb - 0.06, zf + 0.23], 0.004))
    c.add("bench_frame", "set_steel_legs", cbox([-L / 2 + 0.1, y0 + 0.06, -mt - tt - 0.07], [L / 2 - 0.1, y0 + 0.06 + 0.03, -mt - tt], 0.003))
    c.add("bench_shelf", "set_bench_wood", cbox([-L / 2 + 0.08, y0 + 0.05, zf + 0.23], [L / 2 - 0.08, yb - 0.05, zf + 0.255], 0.003))
    # pegboard with holes
    pz0, pz1 = 0.14, 1.15
    c.add("pegboard", "set_pegboard", cbox([-L / 2, yb - 0.012, pz0], [L / 2, yb + 0.001, pz1], 0.002))
    c.add("pegboard_frame", "set_bench_wood", cbox([-L / 2 - 0.03, yb - 0.02, pz0 - 0.03], [L / 2 + 0.03, yb, pz0], 0.003), cbox([-L / 2 - 0.03, yb - 0.02, pz1], [L / 2 + 0.03, yb, pz1 + 0.03], 0.003))
    pitch = 0.0254 * (2 if L > 2.4 else 1)
    xs = np.arange(-L / 2 + pitch, L / 2 - pitch / 2, pitch); zs = np.arange(pz0 + pitch, pz1 - pitch / 2, pitch)
    hx, hz = np.meshgrid(xs, zs)
    ang = np.arange(6) * math.pi / 3
    ring = np.stack([0.003 * np.cos(ang), np.zeros(6), 0.003 * np.sin(ang)], 1)
    cen = np.stack([hx.ravel(), np.full(hx.size, yb - 0.0124), hz.ravel()], 1)
    V = (cen[:, None, :] + ring[None, :, :]).reshape(-1, 3)
    base = np.arange(len(cen))[:, None] * 6
    F = np.concatenate([base + np.array([0, i, i + 1]) for i in range(1, 5)])
    c.add("pegboard_holes", "set_pegboard_holes", (V, F, np.tile([0.0, -1.0, 0.0], (len(V), 1))))
    # generic tool silhouettes on hooks
    def hook(x, z):
        c.add("tool_hooks", "set_steel_tools", tube((x, yb - 0.012, z), (x, yb - 0.05, z), 0.0025, 6), tube((x, yb - 0.05, z), (x, yb - 0.055, z + 0.012), 0.0025, 6))
    tx = -L / 2 + 0.22; tz = 0.95
    hook(tx, tz); c.add("tool_wrench", "set_steel_tools", cbox([tx - 0.011, yb - 0.035, tz - 0.2], [tx + 0.011, yb - 0.029, tz - 0.02], 0.002),
                        xf(lathe([(0.012, 0), (0.021, 0), (0.021, 0.007), (0.012, 0.007), (0.012, 0)], 12), rx=90, t=(tx, yb - 0.0285, tz)),
                        xf(lathe([(0.008, 0), (0.016, 0), (0.016, 0.007), (0.008, 0.007), (0.008, 0)], 12), rx=90, t=(tx, yb - 0.0285, tz - 0.215)))
    tx += 0.16; hook(tx - 0.03, tz); hook(tx + 0.03, tz)
    c.add("tool_hammer", "set_steel_tools", box([0.11, 0.03, 0.032], (tx, yb - 0.04, tz + 0.02), 0.006))
    c.add("tool_hammer_handle", "set_tool_handle_wood", tube((tx, yb - 0.04, tz + 0.01), (tx, yb - 0.04, tz - 0.27), 0.012, 12, 0.015))
    for i in range(3):
        x = tx + 0.14 + i * 0.07; ln = 0.2 - 0.03 * i
        hook(x, tz - 0.02)
        c.add("tool_screwdrivers", "set_tool_handle_red", tube((x, yb - 0.035, tz + 0.06), (x, yb - 0.035, tz - 0.03), 0.014, 12, 0.011))
        c.add("tool_screwdriver_shafts", "set_steel_tools", tube((x, yb - 0.035, tz - 0.03), (x, yb - 0.035, tz - 0.03 - ln), 0.003, 8))
    sx0 = L / 2 - 0.5
    c.add("wall_shelf", "set_bench_wood", cbox([sx0, yb - 0.16, 1.2], [L / 2 + 0.02, yb, 1.225], 0.003))
    for i in range(4):
        r = 0.035 + 0.006 * (i % 2); x = sx0 + 0.07 + i * 0.105
        c.add("shelf_tin_%d" % i, ["set_metal_frame", "set_tool_handle_red", "set_metal_black", "set_brass"][i], xf(lathe([(0, 0), (r, 0), (r, 0.1 + 0.02 * i), (r * 0.5, 0.11 + 0.02 * i), (0, 0.11 + 0.02 * i)], 24), t=(x, yb - 0.08, 1.225)))
    # vise at the left end
    vx = -L / 2 + 0.2; vy = y0 + 0.11; z0 = -mt
    if c.opt("vise", True) and vx + 0.12 < -mx / 2:
        c.add("vise", "set_cast_iron_vise", cbox([vx - 0.07, vy - 0.06, z0], [vx + 0.07, vy + 0.1, z0 + 0.02], 0.004), cbox([vx - 0.04, vy - 0.02, z0 + 0.02], [vx + 0.04, vy + 0.08, z0 + 0.09], 0.008),
              cbox([vx - 0.06, vy + 0.02, z0 + 0.09], [vx + 0.06, vy + 0.05, z0 + 0.15], 0.006), cbox([vx - 0.06, vy - 0.07, z0 + 0.05], [vx + 0.06, vy - 0.045, z0 + 0.15], 0.006),
              cbox([vx - 0.025, vy - 0.12, z0 + 0.05], [vx + 0.025, vy + 0.02, z0 + 0.085], 0.004))
        c.add("vise_jaws", "set_steel_tools", cbox([vx - 0.055, vy + 0.012, z0 + 0.125], [vx + 0.055, vy + 0.022, z0 + 0.15], 0.001), cbox([vx - 0.055, vy - 0.047, z0 + 0.125], [vx + 0.055, vy - 0.037, z0 + 0.15], 0.001),
              tube((vx, vy - 0.16, z0 + 0.068), (vx, vy - 0.07, z0 + 0.068), 0.009, 10), tube((vx - 0.07, vy - 0.15, z0 + 0.068), (vx + 0.07, vy - 0.15, z0 + 0.068), 0.005, 8),
              sphere(0.008, (vx - 0.07, vy - 0.15, z0 + 0.068), 1), sphere(0.008, (vx + 0.07, vy - 0.15, z0 + 0.068), 1))
    # hanging lamp
    lz = max(0.75, c.h + 0.45); ly = yc - 0.05; lx = -0.12 * L
    so, si = lamp_shade(0.2, 0.16)
    c.add("lamp_shade", "set_lamp_enamel", xf(so, t=(lx, ly, lz))); c.add("lamp_shade_inner", "set_lamp_inner_white", xf(si, t=(lx, ly, lz)))
    c.add("lamp_cord", "set_cord_black", tube((lx, ly, lz + 0.04), (lx, ly, zf + H), 0.004, 8))
    c.add("lamp_bulb", "set_bulb_glow", sphere(0.03, (lx, ly, lz - 0.07), 2))
    c.spot("hanging_lamp", (lx, ly, lz - 0.13), (0, yc, 0), cone=125, stops=0.9, color=_kelvin(3500), radius=0.04, blend=0.5)
    c.rect("shop_fluorescent", (0.6, -1.6, zf + H - 0.15), (0, 0, 0), (1.4, 0.3), stops=-0.9, color=_kelvin(4800))
    c.env = {"type": "color", "color": [0.7, 0.75, 0.85], "strength": 0.03, "background": {"mode": "color", "color": [0.012, 0.012, 0.014]}}
    c.support = "bench_mat"; c.az_limit = 50
    c.hints.update(elevation=[12, 60], best={"azimuth": 20, "elevation": 28}, max_distance=4.0, focal_mm=[35, 100], wall_clearance=yb,
                   note="lay long subjects flat (lay_flat) with the long axis along X; the pegboard is %.2f m behind the subject centre" % yb)
    c.notes.append("Workbench %.2f x %.2f m, top %.2f m above the floor; cutting mat %.2f x %.2f m under the subject; pegboard wall, vise, pendant lamp." % (L, D, bh, mx, my))


def _subject_points(c):
    """World-space vertices of the subject (armory_rack cradle fitting); None when unavailable."""
    files = c.o.get("subject_files")
    if not files:
        return None
    try:
        import trimesh
        P = []
        for f in files:
            path, M = (f, None) if isinstance(f, str) else (f[0], f[1])
            if os.path.getsize(path) > 40e6:
                return None
            sc = trimesh.load(path, force="scene", process=False)
            for nm in sc.graph.nodes_geometry:
                T, g = sc.graph[nm]
                v = np.asarray(sc.geometry[g].vertices, float)
                v = v @ np.asarray(T)[:3, :3].T + np.asarray(T)[:3, 3]
                v = np.stack([v[:, 0], -v[:, 2], v[:, 1]], 1)            # glTF Y-up -> Z-up
                if M is not None:
                    M4 = np.asarray(M, float).reshape(4, 4); v = v @ M4[:3, :3].T + M4[:3, 3]
                P.append(v[:: max(1, len(v) // 200000)])
        return np.concatenate(P) if P else None
    except Exception:
        return None


def _armory_rack(c):
    Lx = c.fx; fy = c.fy
    mount = float(c.opt("mount_height", 1.25)); zf = -mount
    yb = fy / 2 + 0.07
    W, H = max(4.5, Lx + 3.0), 3.2
    _shell(c, zf, W, yb + 0.03, -5.0, H, "set_wall_dark", "set_floor_subfloor", left=False, right=False)
    _floor_finish(c, "planks", -W / 2, W / 2, -3.5, yb + 0.03, zf + 0.012)
    c.add("skirting", "set_wood_dark", sweep(skirting_profile(0.14), [(-W / 2, yb + 0.03), (W / 2, yb + 0.03)], z=zf + 0.012))
    pw, pz0, pz1 = Lx * 1.25 + 0.3, -max(0.3, 0.6 * c.h), c.h + max(0.3, 0.6 * c.h)
    nsl = max(4, int(round(pw / 0.14)))
    for i in range(nsl):
        c.add("wall_panel", "set_panel_walnut", cbox([-pw / 2 + pw * i / nsl + 0.0008, yb, pz0], [-pw / 2 + pw * (i + 1) / nsl - 0.0008, yb + 0.03, pz1], 0.0025))
    fw = 0.035
    c.add("wall_panel_frame", "set_wood_dark", sweep([(0, 0), (fw, 0), (fw, 0.03), (fw * 0.4, 0.045), (0, 0.045)], [(-pw / 2, pz0), (pw / 2, pz0), (pw / 2, pz1), (-pw / 2, pz1)], closed=True))
    # the frame was swept in the XY plane: stand it up against the wall (y <- -z, z <- y)
    e = c.idx["wall_panel_frame"]; V, F, N = e[2]
    e[2] = (np.stack([V[:, 0], yb - V[:, 2] + 0.03, V[:, 1]], 1), F, np.stack([N[:, 0], -N[:, 2], N[:, 1]], 1))
    # cradles fitted to the subject underside
    P = _subject_points(c)
    fr = c.opt("cradle_positions", [0.22, 0.74])
    cw = max(0.022, min(0.05, 0.035 * Lx + 0.01))
    wc = np.array(c.o.get("_world_center", [0, 0, 0]), float)
    fitted = []
    for i, f in enumerate(fr):
        x = -Lx / 2 + Lx * float(f)
        zc, y0s, y1s = 0.0, -fy / 2, fy / 2
        if P is not None:
            loc = P - wc            # world -> set-local (yaw is locked to 0 for this set)
            m = np.abs(loc[:, 0] - x) < cw / 2
            if m.sum() > 3:
                zc = float(loc[m, 2].min()); y0s, y1s = float(loc[m, 1].min()), float(loc[m, 1].max())
        zc += float(c.opt("cradle_offset", 0.0))
        fitted.append(round(zc, 4))
        pt = 0.006; at = 0.014
        yfr = y0s - 0.012
        c.add("cradle_pads", "set_felt_pad", cbox([x - cw / 2, yfr, zc - pt], [x + cw / 2, y1s + 0.012, zc - c.eps], 0.002),
              cbox([x - cw / 2, yfr - pt, zc - pt], [x + cw / 2, yfr, zc + 0.03], 0.002))
        c.add("cradle_arms", "set_brass", cbox([x - cw / 2 - 0.002, yfr - pt - at, zc - pt - at], [x + cw / 2 + 0.002, yb + 0.002, zc - pt], 0.003),
              cbox([x - cw / 2 - 0.002, yfr - pt - at, zc - pt], [x + cw / 2 + 0.002, yfr - pt, zc + 0.034], 0.003),
              cbox([x - cw / 2 - 0.012, yb - 0.008, zc - pt - at - 0.07], [x + cw / 2 + 0.012, yb + 0.002, zc + 0.05], 0.003),
              tube((x, yfr, zc - pt - at), (x, yb - 0.004, zc - pt - at - 0.06), 0.005, 8))
    c.add("label_plaque", "set_brass_plaque", cbox([-0.07, yb - 0.004, pz0 + 0.05], [0.07, yb + 0.002, pz0 + 0.1], 0.002))
    tgt = (0, 0, c.sz)
    warm = _kelvin(4700)
    for i, s in enumerate((-1, 1)):
        p = (s * (Lx * 0.3 + 0.25), -1.3, zf + H - 0.25)
        c.spot("picture_spot_" + "lr"[i], p, (s * Lx * 0.2, 0, c.sz), cone=38 + 14 * min(Lx, 2), stops=1.1 if s < 0 else 0.5, color=warm)
    c.add("light_track", "set_metal_black", cbox([-Lx * 0.3 - 0.5, -1.33, zf + H - 0.2], [Lx * 0.3 + 0.5, -1.27, zf + H - 0.15], 0.004))
    c.rect("room_fill", (0.8, -3.0, zf + 2.0), tgt, (1.6, 1.2), stops=-2.4, color=_kelvin(5000), spread=0.6)
    c.env = {"type": "color", "color": [0.7, 0.7, 0.8], "strength": 0.02, "background": {"mode": "color", "color": [0.008, 0.008, 0.009]}}
    c.support = "cradles"; c.yaw_lock = True; c.az_limit = 65
    c.hints.update(elevation=[-5, 25], best={"azimuth": 0, "elevation": 4}, max_distance=4.5, focal_mm=[50, 135], wall_clearance=yb,
                   note="keep the subject's long axis along X (do not lay it flat); the wall panel is %.2f m behind the subject centre" % yb)
    c.notes.append("Wall rack: slatted walnut panel %.2f x %.2f m, two padded brass cradles at x fractions %s (pad heights %s m above floor_z, %s), mounted %.2f m above the floor."
                   % (pw, pz1 - pz0, list(fr), fitted, "fitted to the mesh" if P is not None else "bbox bottom: pass subject_files or cradle_offset for irregular undersides", mount))


def _photo_studio(c):
    table = c.opt("table", c.R < 0.3)
    th = 0.78 if table else 0.0; zf = -th
    pw = float(c.opt("paper_width", max(1.35 if table else 2.72, 5.0 * c.fp)))
    k = pw / 2.72 if not table else max(1.0, pw / 1.35)
    r = (0.35 if table else 0.6) * k
    back = (0.55 if table else 1.5) * k + c.fy / 2
    front = (0.5 if table else 2.2) * k + c.fy / 2
    top = (1.1 if table else 2.6) * k + (0 if table else 0) + max(0.0, c.h - (0.5 if table else 1.5))
    cur = [(-front, 0.0), (back - r, 0.0)] + [(back - r + r * math.sin(a), r - r * math.cos(a)) for a in np.linspace(0, math.pi / 2, 14)[1:]] + [(back, top)]
    c.add("paper_sweep", "set_paper_sweep", xf(ribbon(cur, -pw / 2, pw / 2, 2), t=(0, 0, -c.eps)))
    W, H = max(7.0, pw + 4.5), max(3.6, top + th + 0.8)
    yb = back + 2.2
    _shell(c, zf, W, yb, -7.0, H, "set_wall_dark", "set_floor_concrete", left=False, right=False)
    # paper roll on a crossbar between two stands
    ztop = top + 0.06
    c.add("paper_roll", "set_paper_sweep", tube((-pw / 2, back + 0.05, ztop), (pw / 2, back + 0.05, ztop), 0.055, 20))
    c.add("backdrop_crossbar", "set_stand_chrome", tube((-pw / 2 - 0.22, back + 0.05, ztop), (pw / 2 + 0.22, back + 0.05, ztop), 0.016, 12))
    for s in (-1, 1):
        c.add("backdrop_stands", "set_stand_metal", xf(light_stand(ztop + th, 0.4), t=(s * (pw / 2 + 0.2), back + 0.05, zf)))
    if table:
        tw, td = pw + 0.1, front + back * 0.75
        yc = (-front + back * 0.5) / 2 + 0.0
        c.add("table_top", "set_bench_wood", cbox([-tw / 2, -front - 0.02, -0.04], [tw / 2, back - r * 0.3, -0.0008], 0.004))
        for sx in (-1, 1):
            for y in (-front + 0.06, back - r * 0.3 - 0.1):
                c.add("table_legs", "set_stand_metal", cbox([sx * (tw / 2 - 0.08) - 0.02, y, zf], [sx * (tw / 2 - 0.08) + 0.02, y + 0.04, -0.04], 0.003))
    # softboxes: key camera-left, fill camera-right
    tgt = np.array([0, 0, c.sz])
    dist = max(1.1, 3.2 * c.R) * (1.0 if table else 1.0)
    def sbox(name, az, el, w, h, stops, d):
        a, e = math.radians(az), math.radians(el)
        p = tgt + d * np.array([math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)])
        p[2] = max(p[2], zf + h / 2 + 0.3)
        f = tgt - p; f /= np.linalg.norm(f)
        x = np.cross([0, 0, 1.0], f); x /= np.linalg.norm(x); z = np.cross(f, x)
        Rm = np.stack([x, -f, z], 1)          # local -Y -> toward the subject
        hs, rim, diff = softbox(w, h, 0.4 * max(w, h) + 0.1)
        c.add(name + "_housing", "set_softbox_fabric", xf(hs, R=Rm, t=p - f * 0.02)); c.add(name + "_rim", "set_softbox_fabric", xf(rim, R=Rm, t=p - f * 0.02))
        back_p = p - f * (0.4 * max(w, h) + 0.2)
        c.add(name + "_stand", "set_stand_metal", xf(light_stand(back_p[2] - zf, 0.5), t=(back_p[0], back_p[1], zf)), tube(back_p, p - f * (0.4 * max(w, h) + 0.08), 0.012, 8))
        c.rect(name, p + f * 0.012, tgt, (w, h), stops=stops, visible=True, spread=0.9)
    s = max(0.6, 1.6 * c.R)
    sbox("softbox_key", -48, 32, s * 1.0, s * 1.35, 0.0, dist)
    sbox("softbox_fill", 58, 12, s * 1.3, s * 1.3, -1.7, dist * 1.25)
    # v-flat camera right-back, tripod camera position, boom-less hair light
    vh, vw = max(2.0, th + top * 0.8), 1.0
    vx, vy = pw / 2 + 0.75, back * 0.2
    for i, ang in enumerate((62, 118)):
        ctr = np.array([vx, vy, zf + vh / 2]) + rot(ang) @ np.array([vw / 2, 0, 0])
        c.add("vflat_white", "set_vflat_white", xf(box([vw, 0.012, vh], (0, -0.004, 0), 0.002), rz=ang, t=ctr))
        c.add("vflat_black", "set_vflat_black", xf(box([vw, 0.008, vh], (0, 0.006, 0), 0.002), rz=ang, t=ctr))
    if c.opt("tripod", True):
        legs, cam = tripod(1.45)
        tp = (-(pw / 2 + 0.9), -front - 0.6, zf)
        yaw = math.degrees(math.atan2(-tp[0], -tp[1]))
        c.add("tripod", "set_stand_metal", xf(legs, rz=-yaw + 180, t=tp)); c.add("tripod_camera", "set_camera_prop", xf(cam, rz=-yaw + 180, t=tp))
    c.add("sandbags", "set_softbox_fabric", xf(box([0.3, 0.2, 0.07], (0, 0, 0.035), 0.03), t=(pw / 2 + 0.2, back + 0.33, zf)), xf(box([0.3, 0.2, 0.07], (0, 0, 0.035), 0.03), rz=20, t=(-pw / 2 - 0.2, back + 0.33, zf)))
    c.rect("ceiling_bounce", (0, -1.0, zf + H - 0.2), tuple(tgt), (2.0, 2.0), stops=-3.0)
    c.env = {"type": "color", "color": [0.8, 0.8, 0.85], "strength": 0.02, "background": {"mode": "color", "color": [0.01, 0.01, 0.011]}}
    c.support = "paper_sweep"; c.az_limit = 35
    c.hints.update(elevation=[0, 40], best={"azimuth": 0, "elevation": 12}, max_distance=6.0, focal_mm=[24, 135], wall_clearance=back,
                   note="tight shots see only the seamless paper; pull back (fill 0.25-0.4) or use a 24-35 mm lens to show stands, softboxes, V-flat and tripod; glossy subjects reflect the softboxes")
    c.notes.append("Studio: %.2f m paper sweep%s, key softbox %.2f x %.2f m camera-left, larger fill camera-right, V-flat, tripod, black walls." % (pw, " on a shooting table" if table else " to the floor", s, s * 1.35))


def _desk_scene(c):
    mx, my = max(0.55, c.fx * 1.6 + 0.22), max(0.34, c.fy * 1.6 + 0.16)
    L = max(1.5, mx + 0.95); D = max(0.75, my + 0.3)
    mt = 0.003; tt = 0.035; dh = 0.745; zf = -dh
    yb = D / 2 + 0.06; y0 = -D / 2
    W, H = max(4.2, L + 2.6), 2.8
    wy0, wy1 = -1.5, 0.25
    _shell(c, zf, W, yb, -4.5, H, "set_wall_plaster_white", "set_floor_subfloor", right=False, left_open=[(wy0, wy1, zf + 0.95, zf + 2.3)])
    _floor_finish(c, "planks", -W / 2, W / 2, -3.2, yb, zf + 0.012)
    _trim(c, zf + 0.012, W, yb, -4.5, H, "set_window_frame_white", cornice=False, right=False)
    fr, gl = window("y", -W / 2, -0.25, wy0, wy1, zf + 0.95, zf + 2.3, 2, 2)
    c.add("window_frame", "set_window_frame_white", fr); c.add("window_glass", "set_glass_window", gl)
    c.add("desk_top", "set_desk_wood", cbox([-L / 2, y0, -mt - tt], [L / 2, D / 2, -mt], 0.005))
    c.add("desk_apron", "set_desk_wood", cbox([-L / 2 + 0.06, y0 + 0.05, -mt - tt - 0.08], [L / 2 - 0.06, y0 + 0.07, -mt - tt], 0.002), cbox([-L / 2 + 0.06, D / 2 - 0.07, -mt - tt - 0.08], [L / 2 - 0.06, D / 2 - 0.05, -mt - tt], 0.002),
          cbox([-L / 2 + 0.05, y0 + 0.06, -mt - tt - 0.08], [-L / 2 + 0.07, D / 2 - 0.06, -mt - tt], 0.002), cbox([L / 2 - 0.07, y0 + 0.06, -mt - tt - 0.08], [L / 2 - 0.05, D / 2 - 0.06, -mt - tt], 0.002))
    for sx in (-1, 1):
        for sy in (-1, 1):
            leg = lathe([(0, 0), (0.019 * 1.414, 0), (0.03 * 1.414, dh - tt - mt), (0, dh - tt - mt)], 4, flat_sides=True, phase=45)
            c.add("desk_legs", "set_desk_wood_legs", xf(leg, t=(sx * (L / 2 - 0.075), sy * (D / 2 - 0.075), zf)))
    c.add("desk_mat", "set_leather_mat", cbox([-mx / 2, -my / 2, -mt], [mx / 2, my / 2, -c.eps], 0.0012))
    z0 = -mt
    # notebook + pen camera-left, cup camera-right (all outside the mat)
    nbx = -(mx / 2 + 0.14); nby = -0.02
    cov, pg = book(0.15, 0.21, 0.016)
    c.add("notebook_cover", "set_leather_pad", xf(cov, rz=12, t=(nbx, nby, z0))); c.add("notebook_pages", "set_book_pages", xf(pg, rz=12, t=(nbx, nby, z0)))
    pb, ptm = pen()
    c.add("pen", "set_pen_black", xf(pb, rz=68, t=(nbx + 0.015, nby - 0.005, z0 + 0.016))); c.add("pen_trim", "set_pen_trim", xf(ptm, rz=68, t=(nbx + 0.015, nby - 0.005, z0 + 0.016)))
    cx, cy = mx / 2 + 0.16, min(D / 2 - 0.12, my / 2 + 0.02)
    cer, cof = cup()
    c.add("cup", "set_ceramic_white", xf(cer, rz=-35, t=(cx, cy, z0))); c.add("coffee", "set_coffee", xf(cof, t=(cx, cy, z0)))
    # a short stack of books at the back-left
    bz = z0
    for i, (m, w, d, t, a) in enumerate((("set_book_cover_c", 0.17, 0.24, 0.028, 4), ("set_book_cover_b", 0.155, 0.225, 0.022, -7), ("set_book_cover", 0.13, 0.2, 0.018, 9))):
        cv, pg = book(w, d, t)
        c.add("book_%d_cover" % i, m, xf(cv, rz=a + 90, t=(-L / 2 + 0.2, D / 2 - 0.16, bz))); c.add("book_stack_pages", "set_book_pages", xf(pg, rz=a + 90, t=(-L / 2 + 0.2, D / 2 - 0.16, bz)))
        bz += t
    c.rect("window_light", (-W / 2 - 0.9, (wy0 + wy1) / 2, zf + 1.75), (W / 2, (wy0 + wy1) / 2, zf + 1.75), ((wy1 - wy0) * 1.8, 2.6), stops=0.5, color=_kelvin(5800))
    c.rect("room_bounce", (1.4, -1.8, zf + 2.2), (0, 0, c.sz), (1.8, 1.4), stops=-1.6, color=_kelvin(4600))
    c.env = {"type": "color", "color": [0.9, 0.85, 0.78], "strength": 0.05, "background": {"mode": "color", "color": [0.55, 0.62, 0.72]}}
    c.support = "desk_mat"; c.az_limit = 50
    c.hints.update(elevation=[10, 55], best={"azimuth": 25, "elevation": 24}, max_distance=3.5, focal_mm=[35, 100], wall_clearance=yb, side_clearance=W / 2 - 0.3,
                   note="window light comes from camera-left (-X); props sit just outside the %.2f x %.2f m leather mat" % (mx, my))
    c.notes.append("Walnut desk %.2f x %.2f m (top %.3f m above the floor), leather mat under the subject, notebook + pen left, coffee cup right, book stack back-left, window on the left wall." % (L, D, dh))


def _concrete_loft(c):
    k = max(1.0, c.R / 1.1)
    block = c.opt("support", "block" if c.R < 0.9 else "floor") == "block"
    a = max(c.fp * 0.6 + 0.04, 0.2)
    ph = _support_height(c, 1.3, 0.3, 1.0) if block else 0.0; zf = -ph
    W, H = 7.0 * k, 4.2 * k; yb, yf = 2.4 * k + c.fy / 2, -7.0 * k
    wy0, wy1 = -3.2 * k, 0.9 * k
    wz0, wz1 = zf + 0.7 * k, zf + 3.6 * k
    _shell(c, zf, W, yb, yf, H, "set_concrete_board_formed", "set_floor_concrete", t=0.3, left_open=[(wy0, wy1, wz0, wz1)], ceiling="set_concrete_block")
    fr, gl = window("y", -W / 2, -0.3, wy0, wy1, wz0, wz1, 6, 4, fw=0.045, depth=0.05, bar=0.022)
    c.add("window_frame", "set_window_frame_steel", fr); c.add("window_glass", "set_glass_window", gl)
    # beams, column, conduit
    for y in (-3.0 * k, -0.6 * k, 1.6 * k):
        if y < yb - 0.3:
            c.add("ceiling_beams", "set_concrete_block", cbox([-W / 2, y - 0.15, zf + H - 0.4], [W / 2, y + 0.15, zf + H + 0.01], 0.01))
    cxp = W / 2 - 1.3 * k
    c.add("column", "set_concrete_block", cbox([cxp - 0.2, yb - 1.2 * k - 0.2, zf - 0.05], [cxp + 0.2, yb - 1.2 * k + 0.2, zf + H], 0.012))
    cz = zf + 2.9 * k
    c.add("conduit", "set_metal_frame", tube((-W / 2, yb - 0.035, cz), (W / 2, yb - 0.035, cz), 0.014, 10), tube((1.2 * k, yb - 0.035, cz), (1.2 * k, yb - 0.035, zf + 1.2), 0.014, 10),
          box([0.09, 0.05, 0.13], (1.2 * k, yb - 0.03, zf + 1.2), 0.006))
    c.add("skirting", "set_concrete_block", cbox([-W / 2, yb - 0.02, zf], [W / 2, yb, zf + 0.1], 0.004))
    if block:
        c.add("block", "set_concrete_block", cbox([-a, -a, zf], [a, a, -c.eps], min(0.012, 0.05 * a)))
    tgt = (0, 0, c.sz)
    c.rect("window_sky", (-W / 2 - 1.0, (wy0 + wy1) / 2, (wz0 + wz1) / 2 + 0.3), (W / 2, (wy0 + wy1) / 2, (wz0 + wz1) / 2 + 0.3), ((wy1 - wy0) * 1.8, (wz1 - wz0) * 1.7), stops=-1.0, color=_kelvin(6500))
    if c.opt("sun", True):
        # low sun through the window: lands on the floor / block beside the subject and on the back wall
        src = np.array([-W / 2 - 0.3, -1.1 * k, zf + 2.9 * k]); hit = np.array([0.3, 0.3, c.sz * 0.6])
        c.sun(hit - src, irradiance=2.2, color=(1.0, 0.84, 0.64))
    c.rect("room_fill", (1.5 * k, -3.5 * k, zf + 2.6 * k), tgt, (2.0 * k, 1.6 * k), stops=-2.6, color=_kelvin(5200), spread=0.7)
    c.env = {"type": "color", "color": [0.75, 0.85, 1.0], "strength": 0.03, "background": {"mode": "color", "color": [0.55, 0.65, 0.8]}}
    c.effects = [{"type": "god_rays", "density": 0.3, "note": "shows the sun shafts through the mullions"}]
    c.volumes = [{"type": "fog", "name": "loft_haze", "density": 0.05, "albedo": 0.95, "g": 0.5, "bmin": [-W / 2, yf * 0.5, zf], "bmax": [W / 2, yb, zf + H]}]
    c.support = "concrete_block" if block else "floor"; c.az_limit = 55
    c.hints.update(elevation=[-3, 30], best={"azimuth": 25, "elevation": 8}, max_distance=abs(yf) - 0.5, focal_mm=[28, 100], wall_clearance=min(yb, W / 2) - 0.3, side_clearance=W / 2 - 0.4)
    c.notes.append("Loft %.1f x %.1f m, %.1f m high: board-formed concrete back wall, steel-mullioned window %.1f x %.1f m on the left, polished concrete floor%s." % (W, yb - yf, H, wy1 - wy0, wz1 - wz0, ", concrete block %.2f m high under the subject" % ph if block else ""))


_GROUND = {
    "desert": dict(ground="set_ground_sand", rock="set_rock_sandstone", env={"type": "sky", "sun_elevation": 24, "sun_azimuth": -125, "turbidity": 4}, amp=1.0, dunes=1.0, rocks=26, sink=0.3),
    "forest_floor": dict(ground="set_ground_soil", rock="set_rock_mossy", env={"type": "sky", "sun_elevation": 50, "sun_azimuth": -110, "turbidity": 7, "strength": 0.55}, amp=0.7, dunes=0.0, rocks=38, sink=0.35),
    "snow": dict(ground="set_ground_snow", rock="set_rock_granite", env={"type": "sky", "sun_elevation": 14, "sun_azimuth": -130, "turbidity": 2.5, "strength": 0.8}, amp=0.8, dunes=0.6, rocks=14, sink=0.5),
}


def _outdoor_ground(c):
    var = str(c.opt("variant", "desert"))
    if var not in _GROUND:
        c.notes.append("unknown variant '%s' (valid: %s); using desert" % (var, ", ".join(_GROUND))); var = "desert"
    g = _GROUND[var]
    S = max(9.0, 70.0 * c.R); res = 150
    amp = 0.16 * c.R * g["amp"] * float(c.opt("relief", 1.0)); f0 = 1.0 / max(1.6 * c.R, 0.25)
    flat_r = 0.75 * c.fp + 0.1 * c.R
    seed = c.seed
    def hfn(X, Y):
        r = np.sqrt(X * X + Y * Y)
        z = amp * fbm(X * f0, Y * f0, seed, 5) + 0.35 * amp * fbm(X * f0 * 5, Y * f0 * 5, seed + 9, 3)
        if g["dunes"]:
            z = z + g["dunes"] * 1.6 * amp * np.sin((X * 0.8 + Y * 0.55) * f0 * 1.3 + 2.5 * fbm(X * f0 * 0.5, Y * f0 * 0.5, seed + 3, 2))
        far = np.clip((r - 0.2 * S) / (0.3 * S), 0, 1)
        z = z * (1 + 4 * far) + far * far * (0.06 * S) * (0.6 + 0.5 * fbm(X * 3.0 / S, Y * 3.0 / S, seed + 5, 3))     # rising rim: a ground horizon
        w = np.clip((r - flat_r) / (2.5 * flat_r + 1e-6), 0, 1); w = w * w * (3 - 2 * w)
        return z * w - c.eps
    c.add("terrain", g["ground"], heightfield(S, res, hfn, 1.9))
    rng = c.rng
    n = int(g["rocks"] * float(c.opt("rocks", 1.0)))
    placed = 0
    for i in range(n * 3):
        if placed >= n: break
        size = c.R * min(1.4, 0.09 * (1.0 / max(rng.uniform(0, 1), 0.02)) ** 0.75)            # power-law: many pebbles, few boulders
        rr = flat_r + size * 0.8 + abs(rng.normal(0, 3.5 * c.R)) + (2.5 * c.R if size > 0.7 * c.R else 0)
        th = rng.uniform(0, 2 * math.pi)
        x, y = rr * math.cos(th), rr * math.sin(th)
        if y < -1.0 * c.R and abs(x) < 1.2 * c.R and size > 0.3 * c.R:
            continue                                # keep big rocks out of the camera's line to the subject
        z = float(hfn(np.array([[x]]), np.array([[y]]))[0, 0])
        c.add("rocks", g["rock"], xf(rock(rng, size, 2 if size > 0.25 * c.R else 1), t=(x, y, z - g["sink"] * size * 0.3)))
        placed += 1
    if var == "forest_floor":
        for i in range(14):
            th = rng.uniform(0, 6.28); rr = flat_r + abs(rng.normal(0, 2.5 * c.R)) + 0.2 * c.R
            x, y = rr * math.cos(th), rr * math.sin(th); L = c.R * rng.uniform(0.3, 1.0); a = rng.uniform(0, 3.14)
            z = float(hfn(np.array([[x]]), np.array([[y]]))[0, 0]) + 0.012 * c.R
            c.add("twigs", "set_bark", tube((x - L / 2 * math.cos(a), y - L / 2 * math.sin(a), z), (x + L / 2 * math.cos(a), y + L / 2 * math.sin(a), z + 0.02 * c.R), 0.012 * c.R, 7, 0.006 * c.R))
        leaf = lathe([(1.0, 0.0), (0.0, 0.0)], 6)
        ls = 0.035 * max(1.0, c.R / 1.5)
        for mat in ("set_leaf_brown", "set_leaf_ochre"):
            ps = []
            for i in range(int(280 * float(c.opt("rocks", 1.0)))):
                th = rng.uniform(0, 6.28); rr = 0.5 * flat_r + abs(rng.normal(0, 4.0 * c.R))
                x, y = rr * math.cos(th), rr * math.sin(th)
                z = float(hfn(np.array([[x]]), np.array([[y]]))[0, 0]) + rng.uniform(0.003, 0.008)
                ps.append(xf(leaf, s=[ls * rng.uniform(0.7, 1.3), ls * rng.uniform(0.35, 0.6), 1.0], rz=rng.uniform(0, 360), rx=rng.uniform(-14, 14), t=(x, y, z)))
            c.add("leaf_litter_" + mat[9:], mat, *ps)
        lx, ly = -2.6 * c.R - flat_r, 2.2 * c.R + flat_r
        z = float(hfn(np.array([[lx]]), np.array([[ly]]))[0, 0])
        c.add("fallen_log", "set_bark", tube((lx - 2.2 * c.R, ly + 0.5 * c.R, z + 0.25 * c.R), (lx + 2.6 * c.R, ly - 0.7 * c.R, z + 0.2 * c.R), 0.33 * c.R, 20, 0.27 * c.R))
    env = dict(g["env"]); env.update(c.o.get("sky") or {})
    env["strength"] = env.get("strength", 1.0) * c.I
    c.env = env
    c.support = "ground"; c.az_limit = 180
    c.hints.update(elevation=[4, 35], best={"azimuth": 30, "elevation": 10}, max_distance=0.3 * S, focal_mm=[35, 135], wall_clearance=0.3 * S,
                   note="the sky environment carries the sun: add no key light; keep elevation above 4 degrees so the rising terrain rim stays the horizon")
    c.notes.append("%s terrain patch %.0f m across (flat within %.2f m of the subject, rim rising to a natural horizon), %d scattered rocks." % (var, S, flat_r, placed))


def _pedestal_spotlight(c):
    r = c.fp * 0.6 + 0.05 * c.R
    ph = _support_height(c, 1.35, 0.25, 1.1); zf = -ph
    b = min(0.006, 0.08 * r)
    c.add("pedestal", "set_plinth_dark" if c.opt("pedestal", "white") == "black" else "set_wall_plaster_white",
          lathe([(0, zf), (r - b, zf), (r, zf + b), (r, -b - c.eps), (r - b, -c.eps), (0, -c.eps)], 72))
    fr = max(6.0, 16 * c.R)
    c.add("floor", "set_floor_dark", lathe([(fr, zf), (0, zf)], 64))
    hgt = max(3.0, c.h + ph + 2.2 * c.R + 1.0)
    p = (0.25 * hgt, -0.45 * hgt, zf + hgt)
    d = float(np.linalg.norm(np.subtract(p, (0, 0, zf))))
    pool = max(2.4 * r, 1.5 * c.R) + 0.25
    cone = 2 * math.degrees(math.atan(pool / d))
    c.spot("pool_spot", p, (0, 0, c.sz * 0.6), cone=max(8.0, cone), stops=0.3, color=_kelvin(4300), radius=0.04, blend=0.25)
    c.env = {"type": "color", "color": [0.5, 0.55, 0.7], "strength": 0.004, "background": {"mode": "color", "color": [0, 0, 0]}}
    c.effects = [{"type": "haze", "density": 0.3, "note": "makes the light cone visible"}]
    c.support = "pedestal_top"; c.az_limit = 180
    c.hints.update(elevation=[-5, 35], best={"azimuth": 20, "elevation": 8}, max_distance=fr * 0.8, focal_mm=[50, 135], wall_clearance=fr,
                   note="one hard-ish spot from above front-right: deep shadows; add a rim light yourself if the far side must read")
    c.notes.append("Black void: cylindrical pedestal r %.2f m, %.2f m high, satin black floor, one spot making a %.1f m pool of light." % (r, ph, 2 * pool))


def _shelf_display(c):
    iw = c.fx * 1.45 + 0.24; ih = c.h * 1.3 + 0.14; dp = c.fy * 1.25 + 0.14
    bt = max(0.022, min(0.04, 0.03 * iw + 0.012))
    mount = float(c.opt("shelf_height", min(1.3, max(0.5, 1.5 - c.h)))); zf = -mount
    cw, ch = iw + bt, ih + bt
    y0, y1 = -dp * 0.5, dp * 0.5
    W, H = max(4.5, 3 * cw + 2.5), max(3.0, mount + 2 * ch + 0.8)
    _shell(c, zf, W, y1 + 0.03, -4.5, H, "set_wall_dark", "set_floor_subfloor", left=False, right=False)
    _floor_finish(c, "planks", -W / 2, W / 2, -3.0, y1 + 0.03, zf + 0.012)
    rows = [-1, 0, 1] if mount - ch > 0.12 else [0, 1]
    xs = [-1.5 * cw, -0.5 * cw, 0.5 * cw, 1.5 * cw]; zs = [r * ch - bt for r in rows] + [(rows[-1] + 1) * ch - bt]
    zlo, zhi = zs[0], zs[-1] + bt
    for x in xs:
        c.add("shelf_uprights", "set_shelf_wood_upright", cbox([x - bt / 2, y0, zlo], [x + bt / 2, y1, zhi], 0.002))
    for z in zs:
        c.add("shelf_boards", "set_shelf_wood", cbox([xs[0] - bt / 2, y0 + 0.001, z], [xs[-1] + bt / 2, y1, z + bt - c.eps], 0.002))
    c.add("shelf_back", "set_shelf_back", cbox([xs[0], y1 - 0.008, zlo], [xs[-1], y1 + 0.004, zhi], 0))
    c.add("shelf_plinth", "set_shelf_wood", cbox([xs[0] - bt / 2, y0 + 0.03, zf], [xs[-1] + bt / 2, y1, zlo], 0.002))
    rng = c.rng
    bm = ["set_book_cover", "set_book_cover_b", "set_book_cover_c"]
    for ci in (-1, 0, 1):
        for r in rows:
            xa, xb = ci * cw - cw / 2 + bt / 2, ci * cw + cw / 2 - bt / 2; zb = r * ch
            # LED strip under the board above every cell
            c.add("led_channels", "set_aluminum_channel", cbox([xa + 0.01, y0 + 0.012, zb + ih - 0.008], [xb - 0.01, y0 + 0.03, zb + ih], 0.001))
            c.add("led_strips", "set_led_strip", cbox([xa + 0.014, y0 + 0.015, zb + ih - 0.0095], [xb - 0.014, y0 + 0.027, zb + ih - 0.008], 0))
            me = (ci == 0 and r == 0)
            c.rect("led_%d_%d" % (ci, r), ((xa + xb) / 2, y0 + 0.021, zb + ih - 0.011), ((xa + xb) / 2, (y0 + y1) / 2 + (0 if me else 0.02), zb + (c.sz if me else ih * 0.3)), (xb - xa - 0.03, 0.012),
                   stops=(0.0 if me else -1.3), color=_kelvin(3900))
            if me:
                continue
            kind = rng.integers(0, 3)
            if kind < 2:            # a row of upright books, some leaning
                x = xa + 0.006
                lim = xb - (0.3 * (xb - xa) if kind == 1 else 0.01)
                while True:
                    t = rng.uniform(0.018, 0.045); bh = min(ih * rng.uniform(0.62, 0.92), 0.33); bd = min(dp - 0.03, bh * 0.72)
                    if x + t > lim: break
                    cv, pg = book(bd, bh, t)
                    Rm = np.array([[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])     # stand the book up: local x -> Y (spine to the front), y -> Z, z -> X
                    yy = y0 + 0.02 + bd / 2 + rng.uniform(0, 0.012)
                    mi = int(rng.integers(0, 3))
                    c.add("books_" + "abc"[mi], bm[mi], xf(cv, R=Rm, t=(x, yy, zb + bh / 2))); c.add("books_pages", "set_book_pages", xf(pg, R=Rm, t=(x, yy, zb + bh / 2)))
                    x += t + 0.0015
                if kind == 1:
                    vr = min(0.05, 0.12 * (xb - xa)) ; vh = min(ih * 0.6, 0.22)
                    c.add("vases", "set_vase_ceramic", xf(lathe([(0, 0), (vr * 0.6, 0), (vr, vh * 0.35), (vr * 0.9, vh * 0.6), (vr * 0.4, vh * 0.85), (vr * 0.5, vh), (vr * 0.4, vh), (0, vh * 0.8)], 32), t=(xb - 0.15 * (xb - xa), 0, zb)))
            else:                   # flat stack + small box
                z = zb; xc = (xa + xb) / 2 - 0.05
                for j in range(int(rng.integers(2, 5))):
                    t = rng.uniform(0.02, 0.035)
                    if z + t > zb + ih - 0.05: break
                    cv, pg = book(min(0.16, dp - 0.04), min(0.23, xb - xa - 0.08), t)
                    mi = int(rng.integers(0, 3)); a = 90 + rng.uniform(-6, 6)
                    c.add("books_" + "abc"[mi], bm[mi], xf(cv, rz=a, t=(xc, 0, z))); c.add("books_pages", "set_book_pages", xf(pg, rz=a, t=(xc, 0, z)))
                    z += t
    c.rect("room_fill", (0.6, -2.5, zf + 2.0), (0, 0, c.sz), (1.6, 1.2), stops=-2.2, color=_kelvin(4000), spread=0.6)
    c.env = {"type": "color", "color": [0.8, 0.75, 0.7], "strength": 0.02, "background": {"mode": "color", "color": [0.01, 0.009, 0.008]}}
    c.support = "shelf_board"; c.yaw_lock = True; c.az_limit = 35
    c.hints.update(elevation=[-2, 18], best={"azimuth": 12, "elevation": 5}, max_distance=3.5, focal_mm=[50, 135], wall_clearance=y1,
                   note="the niche is %.2f m wide, %.2f m high, %.2f m deep: stay within +-35 degrees azimuth or the uprights hide the subject" % (iw, ih, dp))
    c.notes.append("Walnut shelving, 3 x %d cells of %.2f x %.2f x %.2f m with warm LED strips; the subject stands in the centre cell, books and ceramics fill the others." % (len(rows), iw, ih, dp))


def _marble_hall(c):
    k = max(1.0, c.R / 0.9)
    a = c.fp * 0.52 + 0.04
    ph = _support_height(c); zf = -ph
    Wc, H = 6.4 * k, 5.2 * k            # column row spacing across, clear height
    cr = 0.3 * k
    ys = [-4.6 * k, -1.5 * k, 1.6 * k, 4.7 * k]
    yb, yf = 6.4 * k, -9.0 * k
    xr = Wc / 2 + 1.9 * k
    c.add("floor_slab", "set_floor_subfloor", cbox([-Wc / 2 - 7 * k, yf, zf - 0.3], [xr + 0.3, yb + 0.3, zf], 0))
    lt, dk = tiles(-Wc / 2 - 2.6 * k, xr, max(yf, -7.0 * k), yb, zf + 0.02, 0.8 * k)
    c.add("floor_tiles_light", "set_floor_stone_light", lt); c.add("floor_tiles_dark", "set_floor_stone_dark", dk)
    c.add("wall_back", "set_marble_wall", wall("x", yb, -Wc / 2 - 7 * k, xr + 0.3, zf - 0.1, zf + H + 0.9, 0.3, [(-0.9 * k, 0.9 * k, zf, zf + 3.1 * k)]))
    c.add("doorway_dark", "set_plinth_dark", cbox([-1.2 * k, yb + 0.8, zf], [1.2 * k, yb + 0.9, zf + 3.4 * k], 0))
    c.add("door_surround", "set_marble_column", cbox([-1.08 * k, yb - 0.05, zf], [-0.9 * k, yb + 0.05, zf + 3.1 * k], 0.01), cbox([0.9 * k, yb - 0.05, zf], [1.08 * k, yb + 0.05, zf + 3.1 * k], 0.01),
          cbox([-1.2 * k, yb - 0.08, zf + 3.1 * k], [1.2 * k, yb + 0.05, zf + 3.35 * k], 0.012))
    c.add("wall_right", "set_marble_wall", wall("y", xr, yf, yb + 0.01, zf - 0.1, zf + H + 0.9, 0.3))
    sh, bl = column(H, cr, 40)
    for s in (-1, 1):
        for y in ys:
            c.add("column_shafts", "set_marble_column", xf(sh, t=(s * Wc / 2, y, zf + 0.02))); c.add("column_blocks", "set_marble_column", xf(bl, t=(s * Wc / 2, y, zf + 0.02)))
        c.add("architraves", "set_marble_column", cbox([s * Wc / 2 - 1.15 * cr, yf + 2.0, zf + H + 0.02], [s * Wc / 2 + 1.15 * cr, yb + 0.05, zf + H + 0.55 * k], 0.012),
              cbox([s * Wc / 2 - 1.4 * cr, yf + 2.0, zf + H + 0.55 * k], [s * Wc / 2 + 1.4 * cr, yb + 0.05, zf + H + 0.7 * k], 0.012))
    # coffered ceiling between the architraves + flat aisle ceilings
    zc = zf + H + 0.7 * k
    c.add("ceiling", "set_ceiling", cbox([-Wc / 2 - 2.9 * k, yf + 2.0, zc + 0.25 * k], [xr + 0.3, yb + 0.3, zc + 0.5 * k], 0), cbox([Wc / 2, yf + 2.0, zc - 0.02], [xr + 0.3, yb + 0.3, zc + 0.26 * k], 0),
          cbox([-Wc / 2 - 2.9 * k, yf + 2.0, zc - 0.02], [-Wc / 2, yb + 0.3, zc + 0.26 * k], 0))
    nx = 4; step = Wc / nx
    ribs = [cbox([-Wc / 2 + i * step - 0.09 * k, yf + 2.0, zc - 0.02], [-Wc / 2 + i * step + 0.09 * k, yb, zc + 0.26 * k], 0.01) for i in range(nx + 1)]
    y = yf + 2.0
    while y < yb:
        ribs.append(cbox([-Wc / 2, y - 0.09 * k, zc], [Wc / 2, y + 0.09 * k, zc + 0.26 * k], 0.01)); y += step
    c.add("ceiling_coffers", "set_marble_wall", *ribs)
    c.add("plinth", "set_plinth_stone", xf(plinth_square(a, ph - 0.02 - c.eps), t=(0, 0, zf + 0.02)))
    tgt = (0, 0, c.sz)
    # sun from the open colonnade on the left, striping the floor between the column shadows
    c.sun((0.74, 0.28, -0.62), irradiance=1.8, color=(1.0, 0.9, 0.76))
    c.rect("courtyard_sky", (-Wc / 2 - 3.2 * k, -1.0 * k, zf + 3.4 * k), tgt, (7.0 * k, 3.6 * k), stops=-0.1, color=_kelvin(7000), spread=0.8)
    c.rect("hall_bounce", (1.6 * k, -4.5 * k, zf + 2.6 * k), tgt, (2.6 * k, 2.0 * k), stops=-1.2, color=_kelvin(4300), spread=0.7)
    c.env = {"type": "color", "color": [0.7, 0.82, 1.0], "strength": 0.12, "background": {"mode": "color", "color": [0.5, 0.62, 0.85]}}
    c.effects = [{"type": "god_rays", "density": 0.25, "note": "sun shafts between the columns"}]
    c.volumes = [{"type": "fog", "name": "hall_haze", "density": 0.035, "albedo": 0.95, "g": 0.5, "bmin": [-Wc / 2 - 2.5 * k, yf * 0.5, zf], "bmax": [xr, yb, zf + H]}]
    c.support = "plinth_top"; c.az_limit = 40
    c.hints.update(elevation=[-8, 20], best={"azimuth": 12, "elevation": 3}, max_distance=abs(yf) - 2.5, focal_mm=[28, 100], wall_clearance=Wc / 2 - cr, side_clearance=Wc / 2 - 1.6 * cr)
    c.notes.append("Roman hall: two rows of %d Tuscan marble columns (%.1f m, entasis) %.1f m apart, coffered ceiling, checker marble floor, open colonnade to a sunlit court on the left, doorway behind; plinth %.2f m." % (len(ys), H, Wc, ph))


SETS = {
    "museum_gallery": _museum_gallery, "museum_vitrine": _museum_vitrine, "workshop_bench": _workshop_bench, "armory_rack": _armory_rack,
    "photo_studio": _photo_studio, "desk_scene": _desk_scene, "concrete_loft": _concrete_loft, "outdoor_ground": _outdoor_ground,
    "pedestal_spotlight": _pedestal_spotlight, "shelf_display": _shelf_display, "marble_hall": _marble_hall,
}
ALIASES = {"roman_atrium": "marble_hall", "desert": ("outdoor_ground", {"variant": "desert"}), "forest_floor": ("outdoor_ground", {"variant": "forest_floor"}),
           "snow": ("outdoor_ground", {"variant": "snow"})}
COMMON_OPTIONS = {
    "subject_size": "[sx, sy, sz] subject bounding box in metres: supports are sized from it (default: derived from the sphere)",
    "yaw": "degrees to turn the whole set about the subject, or \"auto\" (default): turn only as far as needed to keep the camera in the safe azimuth range",
    "intensity": "multiplier on every practical light and sky (default 1)",
    "camera_distance": "metres from the subject centre to the camera: lets yaw=\"auto\" keep a distant camera between the side walls",
    "subject_files": "[glb path or (path, 4x4)] subject meshes: lets armory_rack fit its cradles to the real underside",
}
SCENE_ONLY_OPTIONS = {   # handled by the front end (setpiece/scene.py), listed by `setpiece spec sets`
    "lights": "false = drop the set's practical lights (use your own `lighting`)",
    "materials": "{set material name: preset | {preset, override} | inline core material}, e.g. {\"set_plinth_stone\": \"marble_nero\"}",
}


def _data():
    try:
        with open(DATA) as f:
            return json.load(f).get("sets", {})
    except Exception:
        return {}


def list_sets():
    """{set name: one-line doc}."""
    d = _data()
    return {n: (d.get(n, {}).get("doc") or (SETS[n].__doc__ or n).strip()) for n in SETS}


def describe():
    """Full metadata from setpiece/data/sets.json (doc, options, good_for, suggested_shots, suggested_rigs) per set."""
    d = _data()
    return {n: d.get(n, {"doc": n, "options": {}}) for n in SETS}


def options_for(name):
    name = ALIASES.get(name, name); name = name[0] if isinstance(name, tuple) else name
    o = dict(COMMON_OPTIONS); o.update(_data().get(name, {}).get("options", {}))
    return o


def _export_glb(c, path):
    import trimesh
    sc = trimesh.Scene()
    for name, mat, (V, F, N) in c.el:
        Vy = np.stack([V[:, 0], V[:, 2], -V[:, 1]], 1); Ny = np.stack([N[:, 0], N[:, 2], -N[:, 1]], 1)
        m = trimesh.Trimesh(vertices=Vy, faces=F, vertex_normals=Ny, process=False)
        col = _preview_colour(mat)
        pm, ov = MATS.get(mat, (None, {}))[:2]
        m.visual = trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(
            name=mat, baseColorFactor=[float(col[0]), float(col[1]), float(col[2]), 1.0], roughnessFactor=float(ov.get("roughness", 0.6)), metallicFactor=float(ov.get("metallic", 0.0))))
        sc.add_geometry(m, node_name=NODE_PREFIX + name, geom_name=NODE_PREFIX + name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp.glb" % (path, os.getpid())
    data = sc.export(file_type="glb", include_normals=True)
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _jsonable(o):
    if isinstance(o, dict): return {str(k): _jsonable(v) for k, v in sorted(o.items(), key=lambda kv: str(kv[0]))}
    if isinstance(o, (list, tuple)): return [_jsonable(v) for v in o]
    if isinstance(o, (np.floating, float)): return round(float(o), 5)
    if isinstance(o, (np.integer,)): return int(o)
    if isinstance(o, np.ndarray): return _jsonable(o.tolist())
    return o


def build_set(name, center, radius, floor_z, out_dir=None, view_dir=None, seed=1, **opts):
    """Build set `name` around the subject bounding sphere (center, radius) whose lowest point is at floor_z.
    view_dir = direction the camera looks (camera -> subject), used by yaw="auto". See the module docstring for the
    returned dict. Unknown names raise KeyError listing the valid ones; unknown options are reported in "warnings"."""
    al = ALIASES.get(name)
    if al:
        name, extra = (al, {}) if isinstance(al, str) else al
        opts = dict(extra, **opts)
    if name not in SETS:
        raise KeyError("unknown set '%s'; available: %s" % (name, ", ".join(sorted(SETS))))
    center = [float(x) for x in center]; floor_z = float(floor_z)
    known = set(options_for(name)) | {"_world_center"}
    warnings = ["set option '%s' is not known for '%s' and was ignored (valid: %s)" % (k, name, ", ".join(sorted(options_for(name)))) for k in opts if k not in known]
    opts = dict(opts); opts["_world_center"] = [center[0], center[1], floor_z]
    c = _Ctx(name, center, radius, floor_z, seed, opts)
    SETS[name](c)
    # ---- yaw: keep the camera on the open side
    cam_az = None
    if view_dir is not None and (abs(view_dir[0]) + abs(view_dir[1])) > 1e-9:
        cam_az = math.degrees(math.atan2(-view_dir[0], view_dir[1]))          # azimuth of the camera: 0 = at -Y, 90 = at +X
    side, cdist = c.hints.get("side_clearance"), opts.get("camera_distance")
    if side:      # rooms with side walls: a camera at distance d must stay within asin(side / d) of the room axis
        if cdist and float(cdist) > side:
            c.az_limit = min(c.az_limit, math.degrees(math.asin(side / float(cdist))))
        else:
            c.hints["max_distance"] = round(min(c.hints.get("max_distance", 1e9), side / math.sin(math.radians(c.az_limit))), 3)
    yaw = opts.get("yaw", "auto")
    if yaw in (None, "auto"):
        yaw = 0.0
        if cam_az is not None and not c.yaw_lock and abs(cam_az) > c.az_limit:
            yaw = cam_az - math.copysign(c.az_limit, cam_az)
    yaw = 0.0 if c.yaw_lock else float(yaw)
    if c.yaw_lock and cam_az is not None and abs(cam_az) > c.az_limit:
        warnings.append("camera azimuth %.0f is outside the safe range +-%.0f of '%s' (this set cannot turn with the camera)" % (cam_az, c.az_limit, name))
    # ---- geometry -> cached GLB
    out_dir = os.path.abspath(out_dir or ASSETS)
    key = _jsonable({"v": VERSION, "name": name, "R": c.R, "h": c.h, "sz": c.sz, "fx": c.fx, "fy": c.fy, "seed": c.seed,
                     "opts": {k: v for k, v in opts.items() if k not in ("yaw", "intensity", "_world_center", "subject_files", "camera_distance")},
                     "files": [(f if isinstance(f, str) else [f[0], f[1]]) for f in (opts.get("subject_files") or [])], "wc": opts["_world_center"] if opts.get("subject_files") else 0})
    hsh = hashlib.sha1(json.dumps(key, sort_keys=True).encode()).hexdigest()[:12]
    path = os.path.join(out_dir, "%s_%s.glb" % (name, hsh))
    if not os.path.exists(path):
        _export_glb(c, path)
    Rz = rot(yaw); o = np.array([center[0], center[1], floor_z])
    def W(p): return [round(float(x), 6) for x in (Rz @ np.asarray(p, float) + o)]
    def Wd(d): return [round(float(x), 6) for x in (Rz @ np.asarray(d, float))]
    M = np.eye(4); M[:3, :3] = Rz; M[:3, 3] = o
    lights = []
    for L in c.lights:
        L = dict(L)
        for kk in ("pos", "target"):
            if kk in L: L[kk] = W(L[kk])
        if "dir" in L: L["dir"] = Wd(L["dir"])
        L["power"] = round(L["power"], 4) if "power" in L else None
        if L["power"] is None: del L["power"]
        L["name"] = "set_" + L["name"]
        lights.append(L)
    vols = []
    for v in c.volumes:
        v = dict(v)
        if yaw == 0.0:
            v["bmin"], v["bmax"] = W(v["bmin"]), W(v["bmax"])
        else:                       # axis-aligned box: use the bounding box of the rotated one
            cs = np.array([[x, y, z] for x in (v["bmin"][0], v["bmax"][0]) for y in (v["bmin"][1], v["bmax"][1]) for z in (v["bmin"][2], v["bmax"][2])]) @ Rz.T + o
            v["bmin"], v["bmax"] = [float(x) for x in cs.min(0)], [float(x) for x in cs.max(0)]
        vols.append(v)
    env = dict(c.env)
    if env.get("type") == "sky" and yaw:
        env["sun_azimuth"] = env.get("sun_azimuth", 0) + yaw
    hints = dict(c.hints)
    hints["azimuth"] = [round(yaw - c.az_limit, 1), round(yaw + c.az_limit, 1)] if c.az_limit < 180 else [-180, 180]
    hints.pop("side_clearance", None)
    if "best" in hints:
        hints["best"] = dict(hints["best"], azimuth=round(hints["best"]["azimuth"] + yaw, 1))
    hints["look_at"] = [center[0], center[1], floor_z + c.sz]
    return {
        "name": name, "models": [{"file": path, "transform": [round(float(x), 6) for x in M.ravel()]}], "primitives": list(c.prims),
        "materials": _material_dicts(c.used), "lights": lights, "env": env, "volumes": vols, "effects": list(c.effects),
        "subject_transform": {"translate": [0.0, 0.0, 0.0], "rotate_z": 0.0, "matrix": [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0],
                              "rests_on": c.support, "support_z": floor_z,
                              "note": "the set is built around the subject: its %s is exactly under the subject at z = floor_z" % c.support.replace("_", " ")},
        "camera_hints": hints, "yaw": yaw, "notes": " ".join(c.notes), "warnings": warnings,
        "stats": {"triangles": c.tris(), "nodes": len(c.el), "glb": path, "bytes": os.path.getsize(path)},
    }


def spec_text(arg=None):
    """Text for `setpiece spec sets [name]`."""
    d = describe()
    n = ALIASES.get(arg, arg) if arg else None
    n = n[0] if isinstance(n, tuple) else n
    if n and n not in d:
        import difflib
        close = difflib.get_close_matches(str(arg), list(d) + list(ALIASES), n=1, cutoff=0.4)
        return "unknown set '%s'%s; sets: %s" % (arg, "; did you mean '%s'?" % close[0] if close else "", ", ".join(list(d) + list(ALIASES)))
    if n:
        e = d[n]
        lines = ["set %s: %s" % (n, e.get("doc", "")), "", "options:"]
        lines += ["  %-18s %s" % (k, v) for k, v in options_for(n).items()]
        for k in ("good_for", "suggested_shots", "suggested_rigs"):
            if e.get(k): lines.append("%s: %s" % (k, ", ".join(e[k])))
        if e.get("camera"): lines.append("camera: %s" % e["camera"])
        lines.append('usage: {"subject": "...", "set": {"name": "%s"%s}}' % (n, "".join(', "%s": ...' % k for k in list(e.get("options", {}))[:2])))
        return "\n".join(lines)
    lines = ["Sets: complete built environments (geometry + materials + practical lights + camera-safe zone) placed around the subject.",
             'Use "set": "<name>" or {"name": "<name>", ...options} in a scene; it replaces the stage and, unless you give "lighting", the rig.', ""]
    for n, e in d.items():
        lines.append("%-20s %s" % (n, e.get("doc", "")))
        if e.get("options"): lines.append("%-20s   options: %s" % ("", ", ".join(e["options"])))
    lines += ["", "aliases: " + ", ".join("%s -> %s" % (k, v if isinstance(v, str) else "%s(%s)" % (v[0], ", ".join("%s=%s" % kv for kv in v[1].items()))) for k, v in ALIASES.items()),
              "common options: " + "; ".join("%s = %s" % kv for kv in COMMON_OPTIONS.items()),
              "in a scene also: " + "; ".join("%s = %s" % kv for kv in SCENE_ONLY_OPTIONS.items()), "`setpiece spec sets <name>` for details."]
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    print(spec_text(sys.argv[1] if len(sys.argv) > 1 else None))
