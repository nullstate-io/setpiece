"""setpiece.particles - particle systems and ready-made particle effects for the Setpiece path tracer.

numpy only (trimesh is imported lazily for mesh-surface emitters). Deterministic by seed. The only I/O is writing the
particle table (.npy) into `out_dir`; everything else is returned as JSON-able dicts in the core scene format
(see docs/PARTICLES.md and the header of core/particles.c for the table columns).

Quick use:
    from setpiece import particles as fx
    fx.list_effects()                                   # {name: doc}
    e = fx.build_effect("sparks", center=[0, 0, 0.1], radius=0.15, out_dir="out", seed=3, time=0.25)
    fx.apply_to_scene(scene, e)                         # merges particles + materials (+ volumes) into a core scene dict

Animation: call build_effect with the same seed and a different `time` per frame; states are consistent across frames
(simulated effects integrate with fixed steps from t = 0, drifting effects are closed-form in time).

Lower level: ParticleSystem (emit + forces + colliders + simulate), emit_* functions, make_table, blackbody.
"""
import json
import math
import os

import numpy as np

__all__ = ["ParticleSystem", "list_effects", "build_effect", "effect_spec", "apply_to_scene", "make_table", "blackbody",
           "emit_point", "emit_sphere", "emit_box", "emit_disc", "emit_cone", "emit_mesh_surface", "load_mesh", "curl_noise"]

UP = np.array([0.0, 0.0, 1.0])
SPHERE, CAPSULE, DISC, QUAD = 0, 1, 2, 3


# ----------------------------------------------------------------------------------------------- helpers
def _v(x):
    return np.asarray(x, dtype=np.float64)


def _unit(v):
    v = _v(v)
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.maximum(n, 1e-30)


def _lognormal(rng, n, median, sigma=0.5, lo=None, hi=None):
    r = median * np.exp(rng.normal(0.0, sigma, n))
    return np.clip(r, lo if lo is not None else median * 0.15, hi if hi is not None else median * 8.0)


def _rand_dirs(rng, n):
    z = rng.uniform(-1, 1, n)
    ph = rng.uniform(0, 2 * np.pi, n)
    r = np.sqrt(np.maximum(0, 1 - z * z))
    return np.stack([r * np.cos(ph), r * np.sin(ph), z], 1)


def blackbody(temperature_k):
    """Linear-RGB colour (max channel ~1) of a black body at the given temperature(s) in kelvin (500..40000)."""
    t = np.clip(np.asarray(temperature_k, dtype=np.float64), 500.0, 40000.0) / 100.0
    r = np.where(t <= 66, 1.0, np.clip(329.698727446 * np.maximum(t - 60, 1e-6) ** -0.1332047592 / 255, 0, 1))
    g = np.where(t <= 66, np.clip((99.4708025861 * np.log(t) - 161.1195681661) / 255, 0, 1),
                 np.clip(288.1221695283 * np.maximum(t - 60, 1e-6) ** -0.0755148492 / 255, 0, 1))
    b = np.where(t >= 66, 1.0, np.where(t <= 19, 0.0, np.clip((138.5177312231 * np.log(np.maximum(t - 10, 1e-6)) - 305.0447927307) / 255, 0, 1)))
    return np.stack([r, g, b], -1) ** 2.2


def curl_noise(p, t=0.0, scale=1.0, seed=0, modes=8):
    """Divergence-free pseudo-turbulent velocity field (unit RMS) at points p (N,3) and time t; `scale` = eddy size in metres.
    Closed form (sum of rotating sine modes), so it is cheap, smooth and identical for every call with the same seed."""
    rng = np.random.default_rng(1000003 + int(seed))
    p = _v(p)
    out = np.zeros_like(p)
    for k in range(modes):
        kv = _rand_dirs(rng, 1)[0] * (2 * np.pi / scale) * (1.0 if k < modes // 2 else 2.1)
        a = np.cross(kv, _rand_dirs(rng, 1)[0])
        a = a / (np.linalg.norm(a) + 1e-12) * (1.0 if k < modes // 2 else 0.5)
        ph = rng.uniform(0, 2 * np.pi)
        w = rng.uniform(0.3, 1.0) * (1.0 if k < modes // 2 else 2.0)
        out += a[None, :] * np.cos(p @ kv + ph + w * t)[:, None]
    return out * (1.0 / math.sqrt(0.5 * (modes // 2) * 1.25))


def _onb(n):
    """Same orthonormal basis as sp_onb in the core (Duff et al.), vectorised."""
    s = np.copysign(1.0, n[:, 2])
    a = -1.0 / (s + n[:, 2])
    c = n[:, 0] * n[:, 1] * a
    t = np.stack([1 + s * n[:, 0] ** 2 * a, s * c, -s * n[:, 0]], 1)
    b = np.stack([c, s + n[:, 1] ** 2 * a, -n[:, 1]], 1)
    return t, b


def flat_axes(normals, rng):
    """For disc/quad particles with the given unit normals: random in-plane major axis directions (N,3) and the `roll`
    column that makes the core reconstruct exactly these normals."""
    n = _unit(normals)
    u = np.cross(n, _rand_dirs(rng, len(n)))
    bad = np.linalg.norm(u, axis=1) < 1e-6
    u[bad] = np.cross(n[bad], np.array([1.0, 0.3, 0.2]))
    u = _unit(u)
    z = u[:, 2]
    u[:, 2] = np.where(np.abs(z) < 2e-3, np.where(z < 0, -2e-3, 2e-3), z)   # keep clear of the basis sign switch at z = 0
    u = _unit(u)
    u32 = _unit(u.astype(np.float32).astype(np.float64))
    v = np.cross(n, u32)
    t, b = _onb(u32)
    roll = np.arctan2(np.einsum("ij,ij->i", v, b), np.einsum("ij,ij->i", v, t))
    return u, roll


def make_table(pos, radius, color=1.0, emission=0.0, material=0, axis=None, radius2=0.0, ptype=None, alpha=1.0):
    """Build the float32 N x 15 particle table the core reads. Scalars broadcast. `axis` (N,3): capsule end offset or
    disc/quad major half-axis. `radius2`: capsule tip radius (0 = same) or disc/quad roll. `ptype`: 0 sphere, 1 capsule,
    2 disc, 3 quad (default: capsule where axis != 0, else sphere)."""
    pos = _v(pos).reshape(-1, 3)
    n = len(pos)
    tb = np.zeros((n, 15), dtype=np.float32)
    tb[:, 0:3] = pos
    tb[:, 3] = radius
    tb[:, 4:7] = np.broadcast_to(_v(color), (n, 3)) if np.ndim(color) else color
    tb[:, 7] = emission
    tb[:, 8] = material
    if axis is not None:
        tb[:, 9:12] = axis
    tb[:, 12] = radius2
    if ptype is None:
        ptype = np.where(np.abs(tb[:, 9:12]).sum(1) > 0, CAPSULE, SPHERE)
    tb[:, 13] = ptype
    tb[:, 14] = alpha
    return tb


# ----------------------------------------------------------------------------------------------- emitters
def emit_point(rng, n, pos):
    """n particles at one point. Returns positions (N,3)."""
    return np.tile(_v(pos), (n, 1))


def emit_sphere(rng, n, center, radius, surface=False):
    """Uniform in a ball (or on its surface). Returns (positions, outward normals)."""
    d = _rand_dirs(rng, n)
    r = radius if surface else radius * rng.uniform(0, 1, n) ** (1 / 3.0)
    return _v(center) + d * np.reshape(r, (-1, 1)), d


def emit_box(rng, n, lo, hi):
    """Uniform in an axis-aligned box."""
    return rng.uniform(_v(lo), _v(hi), (n, 3))


def emit_disc(rng, n, center, normal, radius, inner=0.0):
    """Uniform on a disc (annulus when inner > 0) with the given normal."""
    nrm = _unit(_v(normal))[None, :]
    t, b = _onb(nrm)
    r = np.sqrt(rng.uniform((inner / max(radius, 1e-30)) ** 2, 1, n)) * radius
    ph = rng.uniform(0, 2 * np.pi, n)
    return _v(center) + t * (r * np.cos(ph))[:, None] + b * (r * np.sin(ph))[:, None]


def emit_cone(rng, n, direction, angle_deg, falloff=1.0):
    """Unit directions inside a cone (nozzle) around `direction`; falloff > 1 concentrates toward the axis."""
    d = _unit(_v(direction))[None, :]
    t, b = _onb(d)
    ca = math.cos(math.radians(min(max(angle_deg, 0.0), 180.0)))
    cz = 1 - (1 - ca) * rng.uniform(0, 1, n) ** falloff
    sz = np.sqrt(np.maximum(0, 1 - cz * cz))
    ph = rng.uniform(0, 2 * np.pi, n)
    return d * cz[:, None] + t * (sz * np.cos(ph))[:, None] + b * (sz * np.sin(ph))[:, None]


def load_mesh(path, transform=None):
    """Load a GLB/OBJ/PLY as (vertices (N,3) in Setpiece world space: metres, Z up, faces (M,3)). GLB is converted from
    Y-up exactly like the core does: (x, y, z) -> (x, -z, y). `transform`: optional row-major 4x4 applied afterwards."""
    import trimesh
    m = trimesh.load(path, force="mesh", process=False)
    v = np.asarray(m.vertices, dtype=np.float64)
    f = np.asarray(m.faces, dtype=np.int64)
    if str(path).lower().endswith((".glb", ".gltf")):
        v = np.stack([v[:, 0], -v[:, 2], v[:, 1]], 1)
    if transform is not None:
        M = _v(transform).reshape(-1)[:16].reshape(4, 4) if np.size(transform) >= 16 else np.vstack([_v(transform).reshape(3, 4), [0, 0, 0, 1]])
        v = v @ M[:3, :3].T + M[:3, 3]
    return v, f


def emit_mesh_surface(rng, n, mesh, up_bias=0.0, exposed=None, transform=None):
    """Area-uniform points on a triangle mesh. `mesh` = path or (vertices, faces). Returns (positions, unit normals).
    up_bias > 0 weights triangles by max(0, normal.z)^up_bias (dust and snow settle on up-facing surfaces).
    exposed = "top": keep only points visible from straight above (within a tolerance); "outer": keep points on the
    outer hull as seen from the mesh centre. Both are cheap z-buffer style filters, so n is an upper bound."""
    v, f = load_mesh(mesh, transform) if isinstance(mesh, (str, os.PathLike)) else (_v(mesh[0]), np.asarray(mesh[1]))
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    cr = np.cross(b - a, c - a)
    area = 0.5 * np.linalg.norm(cr, axis=1)
    fn = cr / np.maximum(2 * area[:, None], 1e-30)
    w = area.copy()
    if up_bias > 0:
        w = w * np.maximum(fn[:, 2], 0.0) ** up_bias
    if w.sum() <= 0:
        return np.zeros((0, 3)), np.zeros((0, 3))
    idx = rng.choice(len(f), size=n, p=w / w.sum())
    u1, u2 = rng.uniform(0, 1, n), rng.uniform(0, 1, n)
    flip = u1 + u2 > 1
    u1 = np.where(flip, 1 - u1, u1)
    u2 = np.where(flip, 1 - u2, u2)
    p = a[idx] + (b[idx] - a[idx]) * u1[:, None] + (c[idx] - a[idx]) * u2[:, None]
    nr = fn[idx]
    if exposed:
        lo, hi = v.min(0), v.max(0)
        ext = float(np.linalg.norm(hi - lo))
        res = 160
        if exposed == "top":
            ij = np.clip(((p[:, :2] - lo[:2]) / np.maximum(hi[:2] - lo[:2], 1e-9) * res).astype(int), 0, res - 1)
            key = ij[:, 0] * res + ij[:, 1]
            top = np.full(res * res, -np.inf)
            np.maximum.at(top, key, p[:, 2])
            keep = (p[:, 2] >= top[key] - 0.004 * ext) & (nr[:, 2] > 0.05)
        else:
            ctr = 0.5 * (lo + hi)
            d = p - ctr
            dist = np.linalg.norm(d, axis=1)
            dn = d / np.maximum(dist[:, None], 1e-30)
            th = np.clip((np.arccos(np.clip(dn[:, 2], -1, 1)) / np.pi * res).astype(int), 0, res - 1)
            ph = np.clip(((np.arctan2(dn[:, 1], dn[:, 0]) + np.pi) / (2 * np.pi) * 2 * res).astype(int), 0, 2 * res - 1)
            key = th * 2 * res + ph
            far = np.zeros(res * 2 * res)
            np.maximum.at(far, key, dist)
            keep = (dist >= far[key] - 0.01 * ext) & (np.einsum("ij,ij->i", nr, dn) > -0.2)
        p, nr = p[keep], nr[keep]
    return p, nr


# ----------------------------------------------------------------------------------------------- the particle system
class ParticleSystem:
    """A small deterministic particle simulator.

        ps = ParticleSystem(seed=1)
        ps.emit(pos, vel, birth=times, life=lifetimes, size=radii)       # any number of emit() calls
        ps.gravity = [0, 0, -9.81]; ps.drag = 0.5; ps.wind = [1, 0, 0]
        ps.turbulence = (amplitude_m_s, eddy_size_m, time_rate)          # curl noise
        ps.add_vortex(point, axis, strength); ps.add_attractor(point, strength, radius)
        ps.add_ground(z, bounce=0.4, friction=0.3); ps.add_sphere(center, radius, ...); ps.add_box(lo, hi, ...)
        s = ps.simulate(t)       # fixed steps from 0 to t: dict(pos, vel, age, life, size, alive, hits, u, index)

    simulate(t) always integrates from t = 0 with the same fixed step, so the state at a frame time does not depend
    on which other frames were computed. `alive` = born and not yet older than its lifetime."""

    def __init__(self, seed=1):
        self.rng = np.random.default_rng(int(seed))
        self.seed = int(seed)
        self._pos, self._vel, self._birth, self._life, self._size = [], [], [], [], []
        self.gravity = np.array([0.0, 0.0, -9.81])
        self.drag = 0.0            # linear drag coefficient 1/s (relative to wind)
        self.wind = np.zeros(3)
        self.turbulence = None     # (amplitude m/s, eddy size m, time rate)
        self.vortices, self.attractors, self.colliders = [], [], []

    def emit(self, pos, vel=None, birth=0.0, life=np.inf, size=0.001):
        pos = _v(pos).reshape(-1, 3)
        n = len(pos)
        self._pos.append(pos)
        self._vel.append(np.zeros((n, 3)) if vel is None else np.broadcast_to(_v(vel), (n, 3)).copy())
        self._birth.append(np.broadcast_to(_v(birth), (n,)).copy())
        self._life.append(np.broadcast_to(_v(life), (n,)).copy())
        self._size.append(np.broadcast_to(_v(size), (n,)).copy())
        return self

    def add_vortex(self, point, axis, strength, radius=1.0):
        self.vortices.append((_v(point), _unit(_v(axis)), float(strength), float(radius)))

    def add_attractor(self, point, strength, radius=0.1):
        """Acceleration toward `point`: strength / (d^2 + radius^2) m/s^2 (negative strength repels)."""
        self.attractors.append((_v(point), float(strength), float(radius)))

    def add_ground(self, z=0.0, bounce=0.4, friction=0.3, kill=False):
        self.colliders.append(("ground", float(z), bounce, friction, kill))

    def add_sphere(self, center, radius, bounce=0.4, friction=0.3):
        self.colliders.append(("sphere", (_v(center), float(radius)), bounce, friction, False))

    def add_box(self, lo, hi, bounce=0.4, friction=0.3):
        self.colliders.append(("box", (_v(lo), _v(hi)), bounce, friction, False))

    def _accel(self, p, v, t):
        a = np.broadcast_to(self.gravity, p.shape).copy()
        target = np.broadcast_to(_v(self.wind), p.shape)
        if self.turbulence:
            amp, sc, rate = self.turbulence
            target = target + amp * curl_noise(p, t * rate, sc, self.seed)
        for pt, ax, k, rad in self.vortices:
            d = p - pt
            d = d - ax * (d @ ax)[:, None]
            r2 = np.einsum("ij,ij->i", d, d)
            target = target + np.cross(ax, d) * (k / (r2 + rad * rad))[:, None]
        if self.drag > 0:
            a += (target - v) * self.drag
        elif self.turbulence or self.vortices:
            a += target
        for pt, k, rad in self.attractors:
            d = pt - p
            r2 = np.einsum("ij,ij->i", d, d) + rad * rad
            a += d * (k / (r2 * np.sqrt(r2)))[:, None]
        return a

    def _collide(self, p, v, r, hits, dead):
        for kind, geo, bounce, fric, kill in self.colliders:
            if kind == "ground":
                m = (p[:, 2] - r < geo) & (v[:, 2] < 0)
                if not m.any():
                    continue
                p[m, 2] = geo + r[m]
                vz = -v[m, 2] * bounce
                vz[vz < 0.15] = 0.0                      # come to rest instead of micro-bouncing
                v[m, 2] = vz
                v[m, :2] *= (1 - fric)
                hits[m] += 1
                if kill:
                    dead |= m
            elif kind == "sphere":
                c, R = geo
                d = p - c
                dist = np.linalg.norm(d, axis=1)
                m = dist < R + r
                if not m.any():
                    continue
                nrm = d[m] / np.maximum(dist[m, None], 1e-12)
                p[m] = c + nrm * (R + r[m])[:, None]
                vn = np.einsum("ij,ij->i", v[m], nrm)
                vt = v[m] - nrm * vn[:, None]
                v[m] = vt * (1 - fric) + nrm * (np.where(vn < 0, -vn * bounce, vn))[:, None]
                hits[m] += 1
            elif kind == "box":
                lo, hi = geo
                m = np.all((p > lo - r[:, None]) & (p < hi + r[:, None]), axis=1)
                if not m.any():
                    continue
                pm, rm = p[m], r[m]
                pen = np.concatenate([pm - (lo - rm[:, None]), (hi + rm[:, None]) - pm], 1)   # 6 penetration depths
                k = pen.argmin(1)
                ax, sgn = k % 3, np.where(k < 3, -1.0, 1.0)
                rows = np.arange(len(pm))
                pm[rows, ax] += sgn * pen[rows, k]
                vm = v[m]
                vn = vm[rows, ax] * sgn
                vm *= (1 - fric)
                vm[rows, ax] = np.where(vn < 0, -vn * bounce, vn / max(1 - fric, 1e-6)) * sgn
                p[m], v[m] = pm, vm
                hits[m] += 1

    def simulate(self, t, dt=1.0 / 120.0, max_steps=4000):
        if not self._pos:
            z = np.zeros((0, 3))
            return dict(pos=z, vel=z, age=np.zeros(0), life=np.zeros(0), size=np.zeros(0), alive=np.zeros(0, bool), hits=np.zeros(0, int), u=np.zeros(0), index=np.zeros(0, int))
        p = np.concatenate(self._pos).copy()
        v = np.concatenate(self._vel).copy()
        birth, life, size = np.concatenate(self._birth), np.concatenate(self._life), np.concatenate(self._size)
        n = len(p)
        t = max(float(t), 0.0)
        steps = int(math.ceil(t / dt - 1e-9))
        if steps > max_steps:
            dt = t / max_steps
            steps = max_steps
        hits = np.zeros(n, dtype=np.int64)
        dead = np.zeros(n, dtype=bool)
        for k in range(steps):
            t0 = k * dt
            t1 = min(t0 + dt, t)
            act = (birth < t1) & (birth + life > t0) & ~dead
            if not act.any():
                continue
            h = np.minimum(t1 - np.maximum(birth[act], t0), np.minimum(birth[act] + life[act], t1) - np.maximum(birth[act], t0))
            h = np.maximum(h, 0.0)[:, None]
            pa, va = p[act], v[act]
            va = va + self._accel(pa, va, t0) * h          # semi-implicit Euler
            pa = pa + va * h
            ha, da = hits[act], dead[act]
            if self.colliders:
                self._collide(pa, va, size[act], ha, da)
            p[act], v[act], hits[act], dead[act] = pa, va, ha, da
        age = t - birth
        alive = (age >= 0) & (age < life) & ~dead
        u = np.random.default_rng(self.seed + 7919).uniform(0, 1, n)     # stable per-particle random number
        return dict(pos=p, vel=v, age=age, life=life, size=size, alive=alive, hits=hits, u=u, index=np.arange(n))


# ----------------------------------------------------------------------------------------------- effect presets
_EFFECTS = {}
_COMMON_OPTS = {
    "count": "number of particles (each preset has its own default); `amount` multiplies it",
    "amount": "density multiplier on the default count (default 1)",
    "size": "multiplier on the default particle size (default 1)",
    "ground_z": "height of the ground plane in metres (default: center.z - radius)",
    "spread": "multiplier on the default horizontal extent of the effect (default 1)",
    "shutter": "exposure time in seconds used for motion-blur streaks (default 1/60; 0 = frozen)",
    "min_pixels": "sub-pixel anti-aliasing radius passed to the core (default 0.4)",
}


def _effect(name, doc, opts=None, aliases=()):
    def deco(fn):
        _EFFECTS[name] = dict(fn=fn, doc=doc, opts=dict(opts or {}), aliases=list(aliases))
        for a in aliases:
            _EFFECTS[a] = dict(fn=fn, doc="alias of `%s`: %s" % (name, doc), opts=dict(opts or {}), aliases=[], alias_of=name)
        return fn
    return deco


class _Ctx:
    def __init__(self, name, center, radius, seed, time, opts):
        self.name, self.C, self.R, self.seed, self.t = name, _v(center), float(radius), int(seed), float(time)
        self.o = dict(opts)
        self.rng = np.random.default_rng([int(seed), sum(ord(c) for c in name)])
        self.ground_given = "ground_z" in self.o
        self.G = float(self.o.pop("ground_z", self.C[2] - self.R))
        self.amount = float(self.o.pop("amount", 1.0))
        self.size = float(self.o.pop("size", 1.0))
        self.spread = float(self.o.pop("spread", 1.0))
        self.shutter = float(self.o.pop("shutter", 1.0 / 60.0))
        self.used = set()

    def opt(self, key, default):
        self.used.add(key)
        return self.o.get(key, default)

    def count(self, default):
        return max(0, int(round(float(self.opt("count", default)) * self.amount)))


def _wrap(x, lo, hi):
    return lo + np.mod(x - lo, hi - lo)


def _fall_box(cx, n, half, height, speed, wind, flutter=0.0, flutter_scale=None):
    """Closed-form endless fall inside a box above the ground: positions and velocities at time cx.t (wraps around)."""
    C, G, R, t, rng = cx.C, cx.G, cx.R, cx.t, cx.rng
    lo = np.array([C[0] - half, C[1] - half, G])
    hi = np.array([C[0] + half, C[1] + half, G + height])
    p0 = rng.uniform(lo, hi, (n, 3))
    vel = np.zeros((n, 3))
    vel[:, 2] = -speed
    vel[:, :2] = _v(wind)[:2]
    p = p0 + vel * t
    if flutter > 0:
        sc = flutter_scale or R
        p = p + flutter * sc * curl_noise(p0 + vel * t * 0.3, t * 0.7, sc * 2.0, cx.seed)
        vel = vel + flutter * 0.7 * sc * curl_noise(p0 + vel * t * 0.3, t * 0.7 + 1.3, sc * 2.0, cx.seed + 1)
    p = _wrap(p, lo, hi)
    return p, vel, lo, hi


def _streaks(pos, vel, shutter, radius, tail=0.25, max_len=None):
    """Motion-blur capsules: head at pos, tail at pos - vel*shutter (thinner). Returns (axis, radius2)."""
    ax = -vel * shutter
    ln = np.linalg.norm(ax, axis=1)
    if max_len is not None:
        s = np.minimum(1.0, max_len / np.maximum(ln, 1e-30))
        ax, ln = ax * s[:, None], ln * s
    short = ln < 0.5 * radius
    ax[short] = 0
    return ax, np.where(short, 0.0, np.maximum(radius * tail, 1e-7))


def _halo(pos, r, col, em, scales=(1.8, 3.0, 5.0, 8.0), alphas=(0.11, 0.055, 0.028, 0.014)):
    """Soft glow around small emitters: nested translucent emissive spheres (radius r*scale, opacity alpha). The core
    composites emissive particles analytically in the denoised path, so the halo is smooth at any sample count."""
    return [make_table(pos, np.asarray(r) * sc_, col, em, 0, None, 0.0, SPHERE, a_) for sc_, a_ in zip(scales, alphas)]


def _mat(name, **kw):
    d = {"name": name}
    d.update(kw)
    return d


def _mesh_xf(cx, mesh):
    """Transform for a `mesh` option. Explicit `mesh_transform` wins. Otherwise, when the caller told us the floor height
    (`setpiece render` does) and the file's lowest point is not on it, assume the scene dropped the model onto the floor and
    shift the mesh vertically by the difference (the front end does not hand its placement over)."""
    xf = cx.opt("mesh_transform", None)
    if xf is not None or not cx.ground_given or not isinstance(mesh, str):
        return xf
    try:
        dz = cx.G - float(load_mesh(mesh)[0][:, 2].min())
    except Exception:
        return None
    if abs(dz) < 1e-5 * cx.R or abs(dz) > 1.5 * cx.R:
        return None
    return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, dz, 0, 0, 0, 1]


def _settled_points(cx, n, mesh_opt=True, up_bias=2.0, exposed="top"):
    """Points + normals for things resting on a model (opt `mesh`) or, without one, on the ground around the subject."""
    mesh = cx.opt("mesh", None) if mesh_opt else None
    if mesh is not None:
        p, nr = emit_mesh_surface(cx.rng, int(n * 1.6), mesh, up_bias=up_bias, exposed=exposed, transform=_mesh_xf(cx, mesh))
        if len(p) > n:
            p, nr = p[:n], nr[:n]
        return p, nr, True
    r = cx.R * 2.2 * cx.spread
    p = emit_disc(cx.rng, n, [cx.C[0], cx.C[1], cx.G], UP, r)
    return p, np.tile(UP, (n, 1)), False


# --- dust -----------------------------------------------------------------------------------------
@_effect("dust_motes", "Dust motes floating in the air around the subject with slow Brownian drift: the museum light-shaft look. "
         "Only motes inside a light beam read; pass `beam` to keep just those. Use a dark background and a hard key/spot light.",
         {"beam": "optional {\"pos\": [x,y,z], \"target\": [x,y,z], \"cone\": degrees}: keep only motes inside this light cone",
          "box": "half-size of the dust volume in subject radii (default 2.2)", "fibers": "fraction that are short lint fibres (default 0.06)", "soft": "fraction rendered as large, faint out-of-focus discs (default 0.05; 0 = none)",
          "albedo": "dust colour (default [0.9, 0.86, 0.8])"})
def _fx_dust_motes(cx):
    n = cx.count(5200)
    R, rng, t = cx.R, cx.rng, cx.t
    half = cx.opt("box", 2.2) * R * cx.spread
    lo, hi = cx.C - half, cx.C + half
    lo[2] = max(lo[2], cx.G)
    p0 = rng.uniform(lo, hi, (n, 3))
    drift = 0.02 * R
    p = p0 + curl_noise(p0, t * 0.25, R * 1.5, cx.seed) * drift * (1 + t) ** 0.0 + np.array([0.004, 0.002, -0.003]) * R * t
    p = p + curl_noise(p0 * 3.1, t * 0.6, R * 0.5, cx.seed + 5) * drift * 0.4
    p = _wrap(p, lo, hi)
    vel = curl_noise(p0, t * 0.25 + 0.5, R * 1.5, cx.seed) * 0.02 * R
    beam = cx.opt("beam", None)
    if beam:
        bp, bt = _v(beam["pos"]), _v(beam.get("target", cx.C))
        d = _unit(bt - bp)
        w = p - bp
        along = w @ d
        cosang = along / np.maximum(np.linalg.norm(w, axis=1), 1e-9)
        keep = cosang > math.cos(math.radians(0.5 * float(beam.get("cone", 30.0))))
        p, vel, p0 = p[keep], vel[keep], p0[keep]
    m = len(p)
    r = _lognormal(rng, m, 0.0013 * R * cx.size, 0.8)     # wide size range: mostly faint specks, a few bright motes
    big = rng.uniform(0, 1, m) < 0.03                    # a few close, large, bright motes sell the depth
    r[big] *= rng.uniform(1.8, 3.2, big.sum())
    soft = (rng.uniform(0, 1, m) < float(cx.opt("soft", 0.05))) & ~big   # out-of-focus motes: large, very faint discs
    r[soft] *= rng.uniform(5.0, 10.0, soft.sum())
    alb = _v(cx.opt("albedo", [0.9, 0.86, 0.8]))
    col = alb * rng.uniform(0.6, 1.1, (m, 1)) * (1 + rng.normal(0, 0.04, (m, 3)))
    ax = np.zeros((m, 3))
    fib = (rng.uniform(0, 1, m) < cx.opt("fibers", 0.06)) & ~soft
    ax[fib] = _rand_dirs(rng, int(fib.sum())) * (r[fib] * rng.uniform(4, 14, int(fib.sum())))[:, None]
    r[fib] *= 0.35
    if cx.shutter > 0:
        s_ax, _ = _streaks(p, vel, cx.shutter, r)
        ax = np.where(fib[:, None], ax, s_ax)
    alpha = np.where(soft, rng.uniform(0.05, 0.13, m), rng.uniform(0.55, 1.0, m))
    tb = make_table(p, r, np.clip(col, 0, 1), 0.0, 0, ax, 0.0, None, alpha)
    return tb, [_mat("fx_dust", base=[1, 1, 1], roughness=1.0, specular=0.2, no_shadow=True)], {"materials": ["fx_dust"]}, \
        "Light the motes with a hard spot or rect key from the side/back against a dark background; shallow depth of field (fstop <= 2.8) turns near/far motes into soft discs."


@_effect("dust_settled", "Fine dust and lint settled on the up-facing surfaces of a model (opt `mesh` = GLB path) or on the ground around it.",
         {"mesh": "GLB path of the model to dust (same file as in the scene); omit to dust the ground", "mesh_transform": "row-major 4x4 if the model is transformed in the scene (default: the mesh is shifted vertically onto `ground_z` when that is given)",
          "albedo": "dust colour (default [0.62, 0.58, 0.52])", "fibers": "fraction of lint fibres (default 0.08)"})
def _fx_dust_settled(cx):
    n = cx.count(70000)
    rng, R = cx.rng, cx.R
    p, nr, on_mesh = _settled_points(cx, n, up_bias=2.5)
    m = len(p)
    r = _lognormal(rng, m, 0.0011 * R * cx.size, 0.5)
    clump = 0.25 + 0.75 * np.clip(curl_noise(p, 0, R * 0.4, cx.seed)[:, 0] * 0.9 + 0.5, 0, 1)   # patchy coverage
    keep = rng.uniform(0, 1, m) < clump
    p, nr, r = p[keep], nr[keep], r[keep]
    m = len(p)
    fib = rng.uniform(0, 1, m) < cx.opt("fibers", 0.08)
    ax = np.zeros((m, 3))
    tang = _unit(np.cross(nr, _rand_dirs(rng, m)) + 1e-9)
    ax[fib] = tang[fib] * (r[fib] * rng.uniform(6, 25, int(fib.sum())))[:, None]
    r[fib] *= 0.3
    alb = _v(cx.opt("albedo", [0.62, 0.58, 0.52]))
    col = np.clip(alb * rng.uniform(0.8, 1.12, (m, 1)), 0, 1)
    # a film of dust, not white specks: each grain is a translucent matte fleck (the min_pixels fade blends them into a veil)
    tb = make_table(p + nr * (r * 0.7)[:, None], r, col, 0.0, 0, ax, 0.0, None, np.where(fib, 0.9, rng.uniform(0.3, 0.6, m)))
    return tb, [_mat("fx_dust_settled", base=[1, 1, 1], roughness=1.0, specular=0.1)], {"materials": ["fx_dust_settled"]}, \
        ("dust placed on the top-facing exposed surfaces of the mesh" if on_mesh else "no `mesh` given: dust scattered on the ground disc")


# --- sparks ---------------------------------------------------------------------------------------
def _spark_table(cx, s, t_hot, t_cold, e0, r_head, light_default, trail=2.7, nseg=5):
    """Sparks as photographed: each one is a short chain of tapered capsules along its (parabolic, ground-reflected)
    path over the streak exposure, hot and thick at the head, dim, thin and redder toward the tail."""
    alive = s["alive"]
    p, v, age, life, r = s["pos"][alive], s["vel"][alive], s["age"][alive], s["life"][alive], s["size"][alive]
    u = s["u"][alive]
    a = np.clip(age / np.maximum(life, 1e-9), 0, 1)
    T = t_cold + (t_hot - t_cold) * (1 - a) ** 1.6 * (0.85 + 0.3 * u)
    flick = 0.75 + 0.5 * np.sin(u * 40 + cx.t * (30 + 50 * u)) ** 2
    em = e0 * (T / t_hot) ** 5.5 * flick                 # hot = white-yellow and clipping, old = dim deep red
    rr = r * (1 - 0.5 * a)
    sets = {"materials": ["fx_spark"], "emit_lights": int(cx.opt("emit_lights", light_default)), "light_scale": float(cx.opt("light_scale", 1.0))}
    mats = [_mat("fx_spark", base=[0.02, 0.02, 0.02], roughness=1.0, specular=0.0)]
    sh = cx.shutter * float(cx.opt("trail", trail))      # streak exposure: spark photos are long exposures
    spd = np.linalg.norm(v, axis=1)
    if sh <= 0 or len(p) == 0:
        return make_table(p, rr, blackbody(T), em, 0, None, 0.0, None, 1.0), mats, sets
    tau = np.minimum(sh, cx.R * 1.6 / np.maximum(spd, 1e-9))
    g = float(cx.opt("gravity", 9.81))
    zg = cx.G + rr

    def past(f):
        q = p - v * (tau * f)[:, None]
        q[:, 2] -= 0.5 * g * (tau * f) ** 2
        q[:, 2] = zg + np.abs(q[:, 2] - zg)                # a streak that crosses the floor shows the bounce as a V
        return q
    parts = []
    for k in range(nseg):
        f0, f1 = k / nseg, (k + 1.0) / nseg
        fm = 0.5 * (f0 + f1)
        q0, q1 = past(np.full(len(p), f0)), past(np.full(len(p), f1))
        col = blackbody(T - (T - t_cold) * 0.5 * fm)
        if k == 0:
            col = col * 0.7 + 0.3 * np.array([1.0, 0.93, 0.8])    # white-hot head
        parts.append(make_table(q0, rr * (1 - 0.75 * f0), col, em * (1 - fm) ** 2.2 * (1.6 if k == 0 else 1.0), 0, q1 - q0,
                                np.maximum(rr * (1 - 0.75 * f1), 1e-7), CAPSULE, 1.0))
    return np.concatenate(parts), mats, sets


_SPARK_OPTS = {"origin": "emission point [x,y,z] (default: sparks = on the floor in front-right of the subject; grinder/welding = subject centre)", "speed": "multiplier on launch speed (default 1)",
               "gravity": "m/s^2 downward (default 9.81)", "duration": "seconds over which sparks are emitted from t=0",
               "temperature": "initial temperature in kelvin (colour cools toward ~900 K over each spark's life)",
               "brightness": "multiplier on emitted radiance (default 1)", "emit_lights": "proxy point lights so the sparks light the scene (0 = off)",
               "light_scale": "multiplier on the proxy light intensity (default 1 = physically consistent with the streak brightness)", "bounce": "ground restitution 0..1",
               "trail": "streak exposure in shutter times (default 2.7 sparks / 1.6 grinder: streak length = speed x shutter x trail; 0 = frozen dots)"}


def _spark_system(cx, n, pos, vel, birth, life, r):
    ps = ParticleSystem(cx.seed)
    ps.gravity = np.array([0, 0, -float(cx.opt("gravity", 9.81))])
    ps.drag = 0.9
    ps.emit(pos, vel, birth, life, r)
    ps.add_ground(cx.G, bounce=float(cx.opt("bounce", 0.45)), friction=0.25)
    return ps.simulate(cx.t)


@_effect("sparks", "Burst of incandescent sparks from a point: gravity, ground bounces, blackbody cooling (white-yellow to deep red), "
         "tapered motion-blur streaks; the sparks light nearby surfaces through proxy lights.", _SPARK_OPTS)
def _fx_sparks(cx):
    n = cx.count(520)
    rng, R = cx.rng, cx.R
    # default source: on the floor just in front-right of the subject (not its centre, which is inside the model)
    origin = _v(cx.opt("origin", [cx.C[0] + 0.85 * R, cx.C[1] - 0.75 * R, cx.G + 0.12 * R]))
    dur = float(cx.opt("duration", max(cx.t, 0.05)))     # emitting from 0 to now: sparks at every distance from the source
    d = _unit(_rand_dirs(rng, n) + np.array([0, 0, 0.45]))
    spd = _lognormal(rng, n, 9.0 * R * float(cx.opt("speed", 1.0)), 0.65)
    birth = (1 - rng.uniform(0, 1, n) ** 1.6) * dur       # more young sparks: dense and hot near the source
    life = _lognormal(rng, n, 0.5, 0.55, 0.1, 2.0)
    r = _lognormal(rng, n, 0.0013 * R * cx.size, 0.5)
    s = _spark_system(cx, n, emit_point(rng, n, origin) + _rand_dirs(rng, n) * 0.01 * R, d * spd[:, None], birth, life, r)
    tb, mats, sets = _spark_table(cx, s, float(cx.opt("temperature", 2300.0)), 900.0, 85.0 * float(cx.opt("brightness", 1.0)), r, 6)
    return tb, mats, sets, "default time 0.22 s into the burst; add post bloom (~0.3) for glow. Sparks are emissive capsules: keep exposure for the subject."


@_effect("grinder_sparks", "Directional shower of grinding sparks from a nozzle point: narrow fast cone, long streaks, bouncing off the ground.",
         dict(_SPARK_OPTS, direction="shower direction (default [1, -0.35, -0.2])", cone="half-angle of the shower in degrees (default 11)"),
         aliases=("welding_sparks",))
def _fx_grinder(cx):
    weld = cx.name == "welding_sparks"
    n = cx.count(650 if not weld else 500)
    rng, R = cx.rng, cx.R
    origin = _v(cx.opt("origin", cx.C))
    dur = float(cx.opt("duration", 10.0))                 # continuous: always emitting
    direction = cx.opt("direction", [1, -0.35, -0.2] if not weld else [0.15, -0.1, 1.0])
    d = emit_cone(rng, n, direction, float(cx.opt("cone", 11.0 if not weld else 55.0)), falloff=1.6 if not weld else 1.0)
    spd = _lognormal(rng, n, (38.0 if not weld else 12.0) * R * float(cx.opt("speed", 1.0)), 0.35)
    life = _lognormal(rng, n, 0.38 if not weld else 0.5, 0.45, 0.08, 1.5)
    # steady state: a spark born at time b is seen at age t - b; choose births so every age is present at any t
    cyc = life * 1.3
    birth = cx.t - np.mod(cx.t + rng.uniform(0, 1, n) * cyc, cyc) if cx.t > 0 else -rng.uniform(0, 1, n) * cyc
    birth = np.maximum(birth, cx.t - dur)
    shift = max(0.0, -float(birth.min()))
    r = _lognormal(rng, n, (0.0012 if not weld else 0.0016) * R * cx.size, 0.4)
    cx2_t = cx.t
    cx.t = cx.t + shift
    s = _spark_system(cx, n, emit_point(rng, n, origin) + _rand_dirs(rng, n) * 0.008 * R, d * spd[:, None], birth + shift, life, r)
    tb, mats, sets = _spark_table(cx, s, float(cx.opt("temperature", 2100.0 if not weld else 3200.0)), 950.0,
                                  (190.0 if not weld else 380.0) * float(cx.opt("brightness", 1.0)), r, 6, trail=1.6, nseg=3)
    cx.t = cx2_t
    return tb, mats, sets, "continuous shower (steady state at any time); aim with `origin` + `direction`. Looks best with bloom and a dark set."


@_effect("embers", "Glowing embers rising on warm air with turbulence and flicker, a few with short streaks.",
         {"temperature": "kelvin (default 1500)", "brightness": "emission multiplier", "rise": "rise speed multiplier", "emit_lights": "proxy lights (default 6)", "light_scale": "multiplier on the proxy light intensity (default 0.25)", "height": "column height in radii (default 4)"})
def _fx_embers(cx):
    n = cx.count(240)
    rng, R, t = cx.rng, cx.R, cx.t
    H = float(cx.opt("height", 4.0)) * R
    half = 1.6 * R * cx.spread
    p0 = emit_disc(rng, n, [cx.C[0], cx.C[1], cx.G], UP, half)
    rise = _lognormal(rng, n, 1.6 * R * float(cx.opt("rise", 1.0)), 0.4)
    phase = rng.uniform(0, 1, n)
    h = np.mod(phase ** 1.5 * H + rise * t, H)            # more embers low down, thinning out as they burn up
    a = h / H
    p = p0.copy()
    p[:, 2] = cx.G + h
    sway = curl_noise(p * np.array([1, 1, 0.5]), t * 0.5, R * 1.2, cx.seed) * R * 0.5 * (0.3 + a[:, None])
    p += sway
    vel = np.zeros((n, 3))
    vel[:, 2] = rise
    vel += curl_noise(p, t * 0.5 + 0.3, R * 1.2, cx.seed + 3) * R * 0.8
    T = float(cx.opt("temperature", 1500.0)) * (1 - 0.4 * a) * rng.uniform(0.85, 1.1, n)
    flick = 0.25 + 0.75 * np.clip(np.sin(phase * 60 + t * (6 + 14 * phase)) * 0.5 + 0.5 + 0.3 * np.sin(t * 31 * phase + phase * 9), 0, 1.3)
    em = 55.0 * float(cx.opt("brightness", 1.0)) * (T / 1500.0) ** 4 * flick * (1 - a) ** 0.6
    r = _lognormal(rng, n, 0.0032 * R * cx.size, 0.5) * (1 - 0.4 * a)
    col = blackbody(T)
    ax, r2 = _streaks(p, vel, cx.shutter * 1.2, r, tail=0.5, max_len=R * 0.05)    # motes, a few with a short tail
    ax[rng.uniform(0, 1, n) < 0.7] = 0
    parts = [make_table(p, r, col * 0.75 + 0.25 * np.array([1.0, 0.9, 0.7]), em, 0, ax, r2, None, 1.0)]
    parts += _halo(p, r, col, em * 0.8)                                            # soft orange glow around each mote
    return np.concatenate(parts), [_mat("fx_spark", base=[0.02, 0.02, 0.02], roughness=1.0, specular=0.0)], \
        {"materials": ["fx_spark"], "emit_lights": int(cx.opt("emit_lights", 6)), "light_scale": float(cx.opt("light_scale", 0.25))}, "pairs well with fire / smoke_puffs and a little bloom; dark stage"


# --- water ----------------------------------------------------------------------------------------
def _rain(cx, n_default, speed, radius, splash_frac, doc_note):
    n = cx.count(n_default)
    rng, R, t = cx.rng, cx.R, cx.t
    half = 3.0 * R * cx.spread
    H = float(cx.opt("height", 6.0)) * R
    wind = _v(cx.opt("wind", [0.9, 0.3, 0.0]))
    v_fall = speed * rng.uniform(0.8, 1.15, n) * float(cx.opt("speed", 1.0))
    p, vel, lo, hi = _fall_box(cx, n, half, H, v_fall, [0, 0, 0])
    vel[:, 0], vel[:, 1] = wind[0], wind[1]
    p[:, :2] = _wrap(p[:, :2] + wind[:2] * ((p[:, 2:3] - cx.G) / np.maximum(v_fall[:, None], 1e-6)) * -1.0, lo[:2], hi[:2])
    radius = max(radius, radius / 0.0011 * 0.0016 * R)     # large subjects: keep the drops from vanishing below a pixel
    glow = float(cx.opt("glow", 0.45))                     # streaks "catch the light": a faint emission keeps rain readable under any rig
    r = _lognormal(rng, n, radius * cx.size, 0.35)
    sh = cx.shutter if cx.shutter > 0 else 1e-4
    ax, r2 = _streaks(p, vel, sh * rng.uniform(0.55, 1.25, n)[:, None], r, tail=0.45)   # drops closer than the focus distance smear less than a full frame
    ln = np.linalg.norm(ax, axis=1)
    alpha = np.clip(12.0 * r / np.maximum(ln, 1e-9), 0.12, 0.38) * float(cx.opt("opacity", 1.0)) * rng.uniform(0.35, 1.0, n) ** 1.5
    below = p[:, 2] + ax[:, 2] * 0 < cx.G + r
    tb = make_table(p[~below], r[~below], 1.0, glow * rng.uniform(0.5, 1.3, n)[~below], 0, ax[~below], r2[~below], None, np.clip(alpha[~below], 0, 1))
    parts = [tb]
    # splash crowns: droplets thrown up and outward from recent impact points on the ground plane
    ns = int(n * splash_frac)
    if ns > 0:
        c = emit_box(rng, ns, [lo[0], lo[1], 0], [hi[0], hi[1], 0])
        cyc = rng.uniform(0.09, 0.16, ns)
        age = np.mod(t + rng.uniform(0, 1, ns) * cyc, cyc)       # each impact site replays a splash every `cyc` seconds
        k = rng.integers(4, 9, ns)
        idx = np.repeat(np.arange(ns), k)
        m = len(idx)
        ang = rng.uniform(0, 2 * np.pi, m)
        sc = radius / 0.0011
        vr = rng.uniform(0.35, 0.9, m) * sc ** 0.5
        vz = rng.uniform(0.7, 1.6, m) * sc ** 0.5
        a = age[idx]
        rad = vr * a
        z = vz * a - 0.5 * 9.81 * a * a
        ok = z > 0
        sp = np.stack([c[idx, 0] + np.cos(ang) * rad, c[idx, 1] + np.sin(ang) * rad, cx.G + z], 1)
        sv = np.stack([np.cos(ang) * vr, np.sin(ang) * vr, vz - 9.81 * a], 1)
        sr = _lognormal(rng, m, radius * 0.45 * cx.size, 0.4)
        sax, sr2 = _streaks(sp, sv, sh * 0.12, sr, tail=0.6)
        parts.append(make_table(sp[ok] + [0, 0, 1e-4], sr[ok], 1.0, glow * 1.2, 0, sax[ok], sr2[ok], None, 0.7))
        # ripple rings spreading on the wet ground from each impact (thin low capsule rings, fading as they grow)
        kr = 14
        ri = np.repeat(np.arange(ns), kr)
        ra = np.tile(np.arange(kr) * (2 * np.pi / kr), ns)
        fr = age[ri] / cyc[ri]
        rho = (0.006 + 0.03 * fr) * sc * rng.uniform(0.8, 1.2, ns)[ri]
        seg = rho * (2 * np.pi / kr)
        rp = np.stack([c[ri, 0] + np.cos(ra) * rho, c[ri, 1] + np.sin(ra) * rho, np.full(len(ri), cx.G + radius * 0.3)], 1)
        rax = np.stack([-np.sin(ra), np.cos(ra), np.zeros(len(ri))], 1) * seg[:, None]
        parts.append(make_table(rp, radius * 0.3 * cx.size, 1.0, glow * 0.8, 0, rax, 0.0, CAPSULE, np.clip(0.55 * (1 - fr), 0.02, 1)))
        # the crown rim itself: a low ring of beads early in the splash
        young = age < 0.03
        if young.any():
            kk = 10
            ci = np.repeat(np.where(young)[0], kk)
            an = np.tile(np.arange(kk) * (2 * np.pi / kk), int(young.sum())) + rng.uniform(0, 6.28, len(ci))
            rr = (0.004 + age[ci] * 0.25) * sc
            rp = np.stack([c[ci, 0] + np.cos(an) * rr, c[ci, 1] + np.sin(an) * rr, np.full(len(ci), cx.G) + radius * (0.6 + age[ci] * 60)], 1)
            parts.append(make_table(rp, radius * 0.55 * cx.size, 1.0, glow * 1.5, 0, None, 0.0, None, 0.9))
    tb = np.concatenate(parts)
    mats = [_mat("fx_rain", base=[0.9, 0.94, 1.0], roughness=0.2, transmission=0.9, ior=1.33, specular=1.0, no_shadow=True)]   # nearly clear: no dark smudges on bright sets
    return tb, mats, {"materials": ["fx_rain"]}, doc_note


_RAIN_OPTS = {"wind": "horizontal wind velocity [vx, vy, 0] m/s slanting the rain", "speed": "fall-speed multiplier", "height": "height of the rain volume in radii (default 6)",
              "opacity": "streak opacity multiplier (default 1)",
              "glow": "faint self-illumination of streaks, splashes and ripples so rain reads under any lighting (default 0.45; 0 = purely refractive, needs a back light)"}


@_effect("rain", "Heavy rain: slanted refractive motion-blur streaks plus splash crowns (rings of thrown droplets) on the ground plane.", _RAIN_OPTS)
def _fx_rain(cx):
    return _rain(cx, 1700, 7.5, 0.0011, 0.14, "rain reads best back-lit against a dark background with a wet (low roughness) ground; streak length = fall speed x shutter")


@_effect("drizzle", "Light drizzle: many fine, slower, shorter streaks and small splashes.", _RAIN_OPTS)
def _fx_drizzle(cx):
    return _rain(cx, 4200, 3.2, 0.00055, 0.04, "finer and slower than `rain`; back-light it")


@_effect("droplets", "Condensation beads / water droplets on a surface: non-overlapping hemispherical water drops with a natural size distribution "
         "(many tiny, few large). On a model via opt `mesh`, otherwise on the subject's bounding sphere or the ground.",
         {"mesh": "GLB path of the model to wet (same file as in the scene)", "mesh_transform": "row-major 4x4 if the model is transformed in the scene (default: the mesh is shifted vertically onto `ground_z` when that is given)",
          "on": "\"mesh\" (default when mesh given), \"sphere\" (bounding sphere of the subject) or \"ground\"", "coverage": "0..1 wetness: scales drop count and size (default 0.5)",
          "up_bias": "0 = all around (condensation), 0.6 = default, 2 = mostly on up-facing surfaces (rain beads)"})
def _fx_droplets(cx):
    rng, R = cx.rng, cx.R
    cov = float(cx.opt("coverage", 0.5))
    n = cx.count(int(6500 * (0.4 + 1.2 * cov)))
    mesh = cx.opt("mesh", None)
    on = cx.opt("on", "mesh" if mesh else "sphere")
    ub = float(cx.opt("up_bias", 0.6))
    if on == "mesh" and mesh:
        p, nr = emit_mesh_surface(rng, int(n * 1.7), mesh, up_bias=ub, exposed="outer", transform=_mesh_xf(cx, mesh))
    elif on == "ground":
        p = emit_disc(rng, n, [cx.C[0], cx.C[1], cx.G], UP, 2.2 * R * cx.spread)
        nr = np.tile(UP, (n, 1))
    else:
        p, nr = emit_sphere(rng, n, cx.C, R, surface=True)
        if ub > 0:
            keep = rng.uniform(0, 1, n) < np.maximum(nr[:, 2], 0) ** ub
            p, nr = p[keep], nr[keep]
    p, nr = p[:n], nr[:n]
    m = len(p)
    r = _lognormal(rng, m, 0.0036 * R * cx.size * (0.7 + 0.6 * cov), 0.75, 0.0012 * R * cx.size, 0.022 * R * cx.size)   # beads, not bubbles
    # big drops first; reject overlaps with a hash grid (drops merge in reality, they never overlap)
    order = np.argsort(-r)
    p, nr, r = p[order], nr[order], r[order]
    cell = max(float(r.max()) * 2.0, 1e-9)
    grid, keep = {}, np.zeros(m, dtype=bool)
    keys = np.floor(p / cell).astype(np.int64)
    for i in range(m):
        kx, ky, kz = keys[i]
        ok = True
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in grid.get((kx + dx, ky + dy, kz + dz), ()):
                        d = p[i] - p[j]
                        if d @ d < (0.9 * (r[i] + r[j])) ** 2:
                            ok = False
                            break
                    if not ok:
                        break
                if not ok:
                    break
            if not ok:
                break
        if ok:
            keep[i] = True
            grid.setdefault((kx, ky, kz), []).append(i)
    p, nr, r = p[keep], nr[keep], r[keep]
    m = len(p)
    # sessile drop = spherical cap: sink the sphere centre below the surface (contact angle ~ 70-100 degrees)
    sink = rng.uniform(0.3, 0.75, m)                       # flattish caps: beads sit ON the surface instead of hanging off it
    rs = r / np.sqrt(1 - sink ** 2)                      # sphere radius so the wetted footprint radius stays r
    tb = make_table(p - nr * (rs * sink)[:, None], rs, 1.0, 0.0, 0, None, 0.0, None, 1.0)
    mats = [_mat("fx_water", base=[1, 1, 1], roughness=0.0, transmission=1.0, ior=1.33, specular=1.0)]
    return tb, mats, {"materials": ["fx_water"], "min_pixels": 0.0}, "%d drops kept after overlap rejection; drops are refractive spherical caps, they need a light or bright environment to catch highlights" % m


@_effect("bubbles", "Floating soap bubbles: thin-walled iridescent spheres of varied size drifting upward with a gentle wobble.",
         {"material": "name of an existing scene material to use instead of the built-in soap film", "rise": "rise speed multiplier", "height": "volume height in radii (default 3.5)"})
def _fx_bubbles(cx):
    n = cx.count(70)
    rng, R, t = cx.rng, cx.R, cx.t
    H = float(cx.opt("height", 3.5)) * R
    rise = _lognormal(rng, n, 0.25 * R * float(cx.opt("rise", 1.0)), 0.4)
    p, vel, lo, hi = _fall_box(cx, n, 2.2 * R * cx.spread, H, -rise, [0.0, 0.0, 0.0], flutter=0.25)
    r = _lognormal(rng, n, 0.055 * R * cx.size, 0.6, 0.012 * R, 0.22 * R)
    d = np.linalg.norm(p - cx.C, axis=1)
    keep = d > R * 1.05 + r                               # do not intersect the subject's bounding sphere
    p, r = p[keep], r[keep]
    custom = cx.opt("material", None)
    if custom:
        mats, names = [], [custom]
    else:
        preset = _optics_preset(("soap_bubble", "soap_film", "bubble"))
        mats, names = [], []
        for i, th in enumerate((320.0, 430.0, 560.0)):
            mdef = dict(preset) if preset else dict(base=[1, 1, 1], roughness=0.0, transmission=1.0, ior=1.33, thin=True, thin_film_ior=1.33)
            mdef.update(name="fx_soap_film_%d" % i, thin_film=th, thin=True)
            mats.append(mdef)
            names.append(mdef["name"])
    tb = make_table(p, r, 1.0, 0.0, rng.integers(0, len(names), len(p)), None, 0.0, None, 1.0)
    return tb, mats, {"materials": names, "min_pixels": 0.0}, "bubbles show the environment: give them soft boxes or an HDR to reflect"


def _optics_preset(names):
    """Look for a soap-film style material in the optics presets, if that data file exists."""
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    try:
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".json") or fn == "particles.json":
                continue
            with open(os.path.join(d, fn)) as f:
                data = json.load(f)
            pools = [data] + [v for v in data.values() if isinstance(v, dict)] if isinstance(data, dict) else []
            for pool in pools:
                for nm in names:
                    m = pool.get(nm)
                    if isinstance(m, dict) and ("transmission" in m or "thin_film" in m):
                        return {k: v for k, v in m.items() if k not in ("doc", "name")}
    except Exception:
        pass
    return None


# --- flakes ---------------------------------------------------------------------------------------
def _flakes(cx, n, r_med, aspect, speed, flutter, settled_frac, ptype, wind=(0.3, 0.1, 0.0), tumble=1.0):
    """Falling flat particles (random tumbling orientation) plus a settled fraction lying on the ground/mesh."""
    rng, R, t = cx.rng, cx.R, cx.t
    ns = int(n * settled_frac)
    nf = n - ns
    H = float(cx.opt("height", 4.5)) * R
    v_fall = speed * rng.uniform(0.6, 1.3, nf) * float(cx.opt("speed", 1.0))
    p, vel, lo, hi = _fall_box(cx, nf, 2.6 * R * cx.spread, H, v_fall, _v(cx.opt("wind", wind)), flutter=flutter)
    w = rng.uniform(1.0, 5.0, nf) * tumble                 # tumbling: normals rotate about a per-flake axis over time
    k = _rand_dirs(rng, nf)
    n0 = _rand_dirs(rng, nf)
    ang = (w * t)[:, None]
    nrm = n0 * np.cos(ang) + np.cross(k, n0) * np.sin(ang) + k * np.einsum("ij,ij->i", k, n0)[:, None] * (1 - np.cos(ang))
    sp, sn, on_mesh = _settled_points(cx, ns, up_bias=2.0) if ns > 0 else (np.zeros((0, 3)), np.zeros((0, 3)), False)
    sn = _unit(sn + rng.normal(0, 0.12, sn.shape))
    P = np.concatenate([p, sp])
    N = np.concatenate([nrm, sn])
    m = len(P)
    r = _lognormal(rng, m, r_med * cx.size, 0.35)
    u, roll = flat_axes(N, rng)
    P[len(p):] += sn * (r[len(p):, None] * 0.08 + 2e-4 * R)
    asp = aspect * rng.uniform(0.8, 1.25, m)
    return P, u * (r * asp)[:, None], r, roll, np.full(m, ptype), len(p)


@_effect("snow", "Falling snowflakes (soft flat flakes with drift and tumble, slight motion blur) plus flakes settled on the ground or on a model (opt `mesh`).",
         {"wind": "wind velocity [vx, vy, 0] m/s", "speed": "fall speed multiplier", "settled": "fraction already settled (default 0.45)", "mesh": "GLB path: settle flakes on its up-facing surfaces",
          "height": "volume height in radii (default 4.5)"})
def _fx_snow(cx):
    n = cx.count(5200)
    P, ax, r, roll, ty, nf = _flakes(cx, n, 0.011 * cx.R, 1.0, 0.9, 0.35, float(cx.opt("settled", 0.45)), DISC)
    rng = cx.rng
    col = np.clip(rng.uniform(0.88, 1.0, (len(P), 1)) * np.array([0.95, 0.97, 1.0]), 0, 1)
    alpha = np.where(np.arange(len(P)) < nf, rng.uniform(0.55, 0.95, len(P)), 1.0)
    tb = make_table(P, r, col, 0.0, 0, ax, roll, ty, alpha)
    # clumps: a few thicker round flakes among the falling ones
    k = max(1, nf // 6)
    idx = rng.choice(nf, k, replace=False) if nf > 0 else np.zeros(0, int)
    clump = make_table(P[idx] + rng.normal(0, 0.004 * cx.R, (len(idx), 3)), r[idx] * 0.55, 0.96, 0.0, 0, None, 0.0, SPHERE, 0.9)
    mats = [_mat("fx_snow", base=[0.93, 0.95, 0.98], roughness=0.9, specular=0.3, sheen=0.5, subsurface=0.0)]
    return np.concatenate([tb, clump]), mats, {"materials": ["fx_snow"]}, "soft overcast light + shallow depth of field suits snow; settled flakes need `ground_z` (or `mesh`) to match the scene"


@_effect("confetti", "Paper and foil confetti: small coloured rectangles tumbling down, some already on the ground.",
         {"colors": "list of [r,g,b] colours (default: festive palette)", "foil": "fraction of metallic foil pieces (default 0.3)", "settled": "fraction on the ground (default 0.35)",
          "wind": "wind velocity", "speed": "fall speed multiplier", "mesh": "GLB path: settle pieces on its up-facing surfaces", "height": "volume height in radii"})
def _fx_confetti(cx):
    n = cx.count(1600)
    P, ax, r, roll, ty, nf = _flakes(cx, n, 0.016 * cx.R, 1.7, 1.1, 0.45, float(cx.opt("settled", 0.35)), QUAD, tumble=2.0)
    rng = cx.rng
    pal = _v(cx.opt("colors", [[0.9, 0.08, 0.1], [0.98, 0.72, 0.05], [0.05, 0.45, 0.9], [0.1, 0.7, 0.25], [0.85, 0.15, 0.6], [0.95, 0.95, 0.95], [0.95, 0.4, 0.05]]))
    col = pal[rng.integers(0, len(pal), len(P))] * rng.uniform(0.85, 1.0, (len(P), 1))
    mat = (rng.uniform(0, 1, len(P)) < float(cx.opt("foil", 0.3))).astype(int)
    tb = make_table(P, r, col, 0.0, mat, ax, roll, ty, 1.0)
    mats = [_mat("fx_confetti_paper", base=[1, 1, 1], roughness=0.55), _mat("fx_confetti_foil", base=[1, 1, 1], metallic=1.0, roughness=0.18)]
    return tb, mats, {"materials": ["fx_confetti_paper", "fx_confetti_foil"]}, "pieces are thin two-sided quads; foil pieces need lights/environment to glint"


@_effect("petals", "Falling flower petals (thin ellipses, pink-white by default) fluttering down, some settled on the ground.",
         {"colors": "list of [r,g,b] petal colours", "settled": "fraction on the ground (default 0.4)", "wind": "wind velocity", "speed": "fall speed multiplier",
          "mesh": "GLB path: settle on its up-facing surfaces", "height": "volume height in radii"}, aliases=("leaves",))
def _fx_petals(cx):
    leaves = cx.name == "leaves"
    n = cx.count(700 if not leaves else 420)
    P, ax, r, roll, ty, nf = _flakes(cx, n, (0.03 if not leaves else 0.05) * cx.R, 1.45 if not leaves else 1.9, 0.75 if not leaves else 1.3,
                                     0.5, float(cx.opt("settled", 0.4)), DISC, tumble=0.8)
    rng = cx.rng
    dpal = [[0.95, 0.55, 0.65], [0.98, 0.75, 0.8], [0.97, 0.9, 0.9], [0.9, 0.4, 0.55]] if not leaves else \
        [[0.7, 0.25, 0.03], [0.8, 0.45, 0.04], [0.55, 0.12, 0.03], [0.75, 0.6, 0.08], [0.35, 0.3, 0.05]]
    pal = _v(cx.opt("colors", dpal))
    col = np.clip(pal[rng.integers(0, len(pal), len(P))] * rng.uniform(0.75, 1.05, (len(P), 1)), 0, 1)
    tb = make_table(P, r, col, 0.0, 0, ax, roll, ty, 1.0)
    nm = "fx_petal" if not leaves else "fx_leaf"
    mats = [_mat(nm, base=[1, 1, 1], roughness=0.6 if not leaves else 0.7, sheen=0.4 if not leaves else 0.0)]
    return tb, mats, {"materials": [nm]}, "thin two-sided ellipses; back-lighting is flattering even without translucency"


# --- things on the ground ---------------------------------------------------------------------------
def _ground_scatter(cx, n, falloff=1.5, inner=0.0):
    """Points on the ground around the subject, denser near it (radial falloff), with clumping."""
    rng, R = cx.rng, cx.R
    rmax = 2.6 * R * cx.spread
    rad = inner * R + (rmax - inner * R) * rng.uniform(0, 1, n) ** falloff
    ang = rng.uniform(0, 2 * np.pi, n)
    p = np.stack([cx.C[0] + rad * np.cos(ang), cx.C[1] + rad * np.sin(ang), np.full(n, cx.G)], 1)
    p[:, :2] += curl_noise(p, 0, R * 0.7, cx.seed)[:, :2] * R * 0.12     # break the radial symmetry
    return p


@_effect("debris", "Stone or metal chips and grit resting on the ground around the subject: power-law sizes, denser close to the subject.",
         {"kind": "\"stone\" (default), \"metal\" (bright swarf) or \"wood\"", "color": "override chip colour [r,g,b]", "inner": "keep-out radius in subject radii (default 0.5)"},
         aliases=("chips",))
def _fx_debris(cx):
    n = cx.count(700)
    rng, R = cx.rng, cx.R
    kind = cx.opt("kind", "stone")
    p = _ground_scatter(cx, n, 1.7, float(cx.opt("inner", 0.5)))
    r = np.clip(0.0075 * R * cx.size * (rng.pareto(1.5, n) + 0.55), 0.004 * R * cx.size, 0.06 * R * cx.size)   # power law: a few big chips, lots of grit
    heading = rng.uniform(0, 2 * np.pi, n)
    elong = rng.uniform(0.0, 2.6, n) * (rng.uniform(0, 1, n) < 0.75)
    ax = np.stack([np.cos(heading), np.sin(heading), rng.normal(0, 0.12, n)], 1) * (r * elong)[:, None]
    r2 = r * rng.uniform(0.45, 1.0, n)
    p[:, 2] = cx.G + r * 0.92 + np.maximum(0, -ax[:, 2])
    base = {"stone": [0.42, 0.4, 0.37], "metal": [0.75, 0.74, 0.72], "wood": [0.55, 0.38, 0.2]}.get(kind, [0.42, 0.4, 0.37])
    col = np.clip(_v(cx.opt("color", base)) * rng.uniform(0.4, 1.5, (n, 1)) * (1 + rng.normal(0, 0.05, (n, 3))), 0, 1)   # wide value range: reads on dark and light floors
    tb = make_table(p, r, col, 0.0, 0, ax, r2, None, 1.0)
    # each big chip gets a second lobe so it does not read as a pill
    big = r > np.quantile(r, 0.8)
    q = p[big] + np.stack([rng.normal(0, 1, big.sum()), rng.normal(0, 1, big.sum()), np.zeros(big.sum())], 1) * r[big, None] * 0.7
    tb2 = make_table(q - [0, 0, 1] * (r[big, None] * 0.25), r[big] * 0.7, col[big], 0.0, 0, None, 0.0, None, 1.0)
    mat = _mat("fx_chip_metal", base=[1, 1, 1], metallic=1.0, roughness=0.3) if kind == "metal" else _mat("fx_chip_" + str(kind), base=[1, 1, 1], roughness=0.85)
    return np.concatenate([tb, tb2]), [mat], {"materials": [mat["name"]], "min_pixels": 0.25}, "chips rest on z = ground_z; set it to the model's lowest point"


@_effect("sand_grains", "A thin patchy layer of sand grains on the ground around the subject (mixed quartz, tan and dark grains).",
         {"color": "main grain colour (default warm tan)", "inner": "keep-out radius in subject radii (default 0)"})
def _fx_sand(cx):
    n = cx.count(26000)
    rng, R = cx.rng, cx.R
    base = _v(cx.opt("color", [0.76, 0.62, 0.42]))
    inner = float(cx.opt("inner", 0.0))

    def drift(q):                                          # 0..1 patch mask: low drifts with ragged edges
        return np.clip(curl_noise(q, 0, R * 1.1, cx.seed + 2)[:, 2] * 0.9 + 0.5 + 0.25 * curl_noise(q * 3.0, 0, R * 1.1, cx.seed + 4)[:, 0], 0, 1)
    # 1. the body of each drift: overlapping flat discs lying on the ground (a closed, matte sand surface)
    nb = int(max(200, n * 0.07))
    pb = _ground_scatter(cx, nb * 3, 0.8, inner)
    mb = drift(pb)
    keep = mb > 0.52
    pb, mb = pb[keep][:nb], mb[keep][:nb]
    rb = 0.05 * R * cx.size * rng.uniform(0.6, 1.4, len(pb)) * np.clip((mb - 0.45) * 4, 0.35, 1.0)
    ub, rollb = flat_axes(np.tile(UP, (len(pb), 1)), rng)
    axb = ub * (rb * rng.uniform(1.0, 1.6, len(pb)))[:, None]
    pb[:, 2] = cx.G + rng.uniform(0.0004, 0.0016, len(pb)) * R
    tb_body = make_table(pb, rb, np.clip(base * rng.uniform(0.86, 1.04, (len(pb), 1)), 0, 1), 0.0, 0, axb, rollb, DISC, 1.0)
    # 2. grains: coarse enough to read as grains, dense on the drifts, a sparse fringe scattered around them
    p = _ground_scatter(cx, n * 2, 0.8, inner)
    m = drift(p)
    keep = rng.uniform(0, 1, len(p)) < np.clip((m - 0.38) * 3.0, 0.03, 1.0)
    p, m = p[keep][:n], m[keep][:n]
    k = len(p)
    r = _lognormal(rng, k, 0.0042 * R * cx.size, 0.4)
    p[:, 2] = cx.G + r * 0.8 + 0.0016 * R * (m > 0.52)
    kind = rng.uniform(0, 1, k)
    col = np.where((kind < 0.12)[:, None], [0.9, 0.88, 0.82], np.where((kind > 0.93)[:, None], [0.12, 0.1, 0.09], base))
    col = np.clip(col * rng.uniform(0.7, 1.15, (k, 1)), 0, 1)
    tb = np.concatenate([tb_body, make_table(p, r, col, 0.0, 0, None, 0.0, None, 1.0)])
    return tb, [_mat("fx_sand", base=[1, 1, 1], roughness=0.8, specular=0.3)], {"materials": ["fx_sand"], "min_pixels": 0.3}, \
        "patchy drifts (closed sand body + loose grains); raise `amount` for more cover, `size` for coarser grains; needs the real floor height (`ground_z`, set automatically by `setpiece render`)"


@_effect("scatter", "Generic scatter of small spheres or capsules resting on the ground around the subject (beads, pellets, seeds, ball bearings).",
         {"shape": "\"sphere\" (default) or \"capsule\"", "radius": "object radius in metres (default 0.02 x subject radius)", "length": "capsule length in radii of the object (default 3)",
          "color": "[r,g,b] or list of colours", "material": "core material dict (default glossy plastic) or the name of a scene material",
          "variation": "relative size variation (default 0.15)", "inner": "keep-out radius in subject radii (default 1)"})
def _fx_scatter(cx):
    n = cx.count(220)
    rng, R = cx.rng, cx.R
    p = _ground_scatter(cx, n, 1.0, float(cx.opt("inner", 1.0)))
    r = float(cx.opt("radius", 0.02 * R)) * cx.size * np.exp(rng.normal(0, float(cx.opt("variation", 0.15)), n))
    ax = None
    if cx.opt("shape", "sphere") == "capsule":
        h = rng.uniform(0, 2 * np.pi, n)
        ax = np.stack([np.cos(h), np.sin(h), np.zeros(n)], 1) * (r * float(cx.opt("length", 3.0)))[:, None]
    p[:, 2] = cx.G + r
    pal = _v(cx.opt("color", [0.8, 0.8, 0.8])).reshape(-1, 3)
    col = pal[rng.integers(0, len(pal), n)]
    m = cx.opt("material", None)
    if isinstance(m, str):
        mats, names = [], [m]
    else:
        md = dict(m) if isinstance(m, dict) else dict(base=[1, 1, 1], roughness=0.25)
        md.setdefault("name", "fx_scatter")
        mats, names = [md], [md["name"]]
    return make_table(p, r, col, 0.0, 0, ax, 0.0, None, 1.0), mats, {"materials": names, "min_pixels": 0.0}, "objects rest on z = ground_z and may interpenetrate slightly at high counts"


# --- lights ---------------------------------------------------------------------------------------
@_effect("bokeh_lights", "Out-of-focus background lights (fairy lights, city lights) behind the subject. Default mode `discs` places large soft "
         "translucent glowing discs directly, so it works with ANY camera and in front of seamless backdrops; mode `bulbs` places small bright "
         "bulbs far behind the subject for a real shallow-depth-of-field lens (view.fstop <= 2.8 or view.dof \"shallow\") to defocus.",
         {"mode": "\"discs\" (default: ready-made bokeh discs, no depth of field needed) or \"bulbs\" (small bulbs; needs view.fstop <= 2.8 and a stage without a near backdrop, e.g. gloss_black)",
          "camera": "camera position [x,y,z] (default: in front of the subject at -Y); lights are placed on the far side of the subject from it. Pass it when the view azimuth is beyond ~45 degrees",
          "colors": "list of [r,g,b] light colours (default warm white, amber, a few cool)", "brightness": "emission multiplier",
          "distance": "distance behind the subject in radii (default: discs 3.3 = in front of a seamless sweep; bulbs 9)",
          "strings": "bulbs mode: arrange lights along sagging strings instead of at random (default true)",
          "emit_lights": "proxy lights that carry their illumination of the scene noise-free (default: discs 0, bulbs 4)"})
def _fx_bokeh(cx):
    rng, R = cx.rng, cx.R
    mode = str(cx.opt("mode", "discs"))
    cam = _v(cx.opt("camera", cx.C + np.array([0, -1.0, 0.15]) * 6 * R))
    view = cx.C - cam
    D = float(np.linalg.norm(view))
    view = _unit(np.array([view[0], view[1], 0.0]) if abs(view[0]) + abs(view[1]) > 1e-9 else np.array([0.0, 1.0, 0.0]))
    right = _unit(np.cross(view, UP))
    pal = _v(cx.opt("colors", [[1.0, 0.72, 0.38], [1.0, 0.82, 0.55], [1.0, 0.55, 0.2], [1.0, 0.9, 0.75], [0.6, 0.75, 1.0]]))
    if mode != "bulbs":
        # ready-made bokeh: big translucent emissive spheres (a sphere of constant radiance IS a uniform disc from any
        # angle) on an arc behind the subject, kept above the floor and in front of a seamless sweep (wall at 5 radii)
        n = cx.count(72)
        dist = float(cx.opt("distance", 3.3)) * R
        ang = rng.uniform(-1.0, 1.0, n) * math.radians(100) * min(cx.spread, 1.5)   # wide arc: fills the frame for views within ~45 degrees of the front
        rad = dist * rng.uniform(0.55, 1.25, n)
        r = np.clip(_lognormal(rng, n, 0.2 * R * cx.size, 0.4), 0.08 * R * cx.size, 0.46 * R * cx.size)
        sweep = np.where(rad > 2 * R, 3 * R - np.sqrt(np.maximum(9 * R * R - np.minimum(rad - 2 * R, 3 * R) ** 2, 0.0)), 0.0)   # height of a 3 R cyc sweep
        z = cx.G + sweep + r + 0.05 * R + rng.uniform(0, 1, n) ** 1.2 * 3.0 * R
        p = cx.C + view * (rad * np.cos(ang))[:, None] + right * (rad * np.sin(ang))[:, None]
        p[:, 2] = z
        col = pal[rng.choice(len(pal), n)]
        em = 1.3 * float(cx.opt("brightness", 1.0)) * np.exp(rng.normal(0, 0.45, n))
        al = rng.uniform(0.3, 0.75, n)
        parts = [make_table(p, r, col, em, 0, None, 0.0, SPHERE, al),
                 make_table(p, r * 1.07, col, em * 0.5, 0, None, 0.0, SPHERE, al * 0.35)]      # soft edge
        return np.concatenate(parts), [_mat("fx_glow", base=[0, 0, 0], roughness=1.0, specular=0.0)], \
            {"materials": ["fx_glow"], "emit_lights": int(cx.opt("emit_lights", 0)), "light_scale": 0.3, "min_pixels": 0.0}, \
            "ready-made bokeh discs (no depth of field needed); they sit ~3.3 radii behind the subject as seen from -Y (pass `camera` for other azimuths). Dark stage and a low key read best. For lens-made bokeh use mode \"bulbs\" + view.fstop <= 2.8"
    n = cx.count(90)
    dist = float(cx.opt("distance", 9.0)) * R
    W = 0.45 * (D + dist) * cx.spread                     # lateral extent: fills a ~35 degree wide view at that depth
    z0, z1 = cx.C[2] + 0.9 * R, cx.C[2] + 0.32 * (D + dist)   # above the subject centre: clear of the floor for low camera angles
    if cx.opt("strings", True):
        ns = max(2, n // 14)
        a, b, c = [], [], []
        for s in range(ns):
            m = n // ns
            x = np.linspace(-1, 1, m) + rng.normal(0, 0.012, m)
            y0, slope, sag = rng.uniform(0.15, 0.95), rng.uniform(-0.12, 0.12), rng.uniform(0.04, 0.16)
            a.append(x * W)
            b.append(z0 + (y0 + slope * x - sag * (1 - x * x)) * (z1 - z0) + rng.normal(0, 0.004 * W, m))
            c.append(np.full(m, rng.uniform(0.7, 1.5)) * dist)
        a, b, c = np.concatenate(a), np.concatenate(b), np.concatenate(c)
    else:
        a, b, c = rng.uniform(-W, W, n), rng.uniform(z0, z1, n), rng.uniform(0.6, 1.6, n) * dist
    p = cx.C + view * c[:, None] + right * a[:, None]
    p[:, 2] = np.maximum(b, cx.G + 0.06 * R)
    m = len(p)
    r = _lognormal(rng, m, 0.05 * R * cx.size, 0.25)
    col = pal[rng.choice(len(pal), m, p=None)]
    em = 40.0 * float(cx.opt("brightness", 1.0)) * np.exp(rng.normal(0, 0.45, m))
    tb = make_table(p, r, col, em, 0, None, 0.0, None, 1.0)
    return tb, [_mat("fx_glow", base=[0, 0, 0], roughness=1.0, specular=0.0)], \
        {"materials": ["fx_glow"], "emit_lights": int(cx.opt("emit_lights", 4)), "light_radius": 0.0, "min_pixels": 0.6}, \
        "mode bulbs: needs a fast lens focused on the subject (view.fstop 1.4-2.8 or view.dof \"shallow\", long focal length) and NO backdrop within `distance` radii (seamless stages hide the bulbs: use gloss_black / none); disc size grows with aperture and `distance`"


@_effect("fireflies", "A loose swarm of fireflies: tiny yellow-green lights wandering around the subject, pulsing, with short curved light trails.",
         {"color": "glow colour (default [0.75, 1.0, 0.25])", "brightness": "emission multiplier", "emit_lights": "proxy lights (default 8)", "light_scale": "multiplier on the proxy light intensity (default 0.2)", "height": "swarm height in radii (default 2.5)"})
def _fx_fireflies(cx):
    n = cx.count(70)
    rng, R, t = cx.rng, cx.R, cx.t
    half = 2.4 * R * cx.spread
    lo = np.array([cx.C[0] - half, cx.C[1] - half, cx.G + 0.1 * R])
    hi = np.array([cx.C[0] + half, cx.C[1] + half, cx.G + float(cx.opt("height", 2.5)) * R])
    p0 = rng.uniform(lo, hi, (n, 3))
    ph = rng.uniform(0, 1, n)
    def at(tt):
        return p0 + curl_noise(p0, tt * 0.35, R * 2.0, cx.seed) * R * 0.6 + curl_noise(p0 * 2.3, tt * 0.9, R * 0.8, cx.seed + 9) * R * 0.15
    p = at(t)
    pulse = np.clip(np.sin(2 * np.pi * (t * (0.5 + 0.5 * ph) + ph)) * 1.4 - 0.1, 0.0, 1.0) ** 2
    on = pulse > 0.02
    r = _lognormal(rng, n, 0.0045 * R * cx.size, 0.2)
    colr = _v(cx.opt("color", [0.75, 1.0, 0.25]))
    e0 = 24.0 * float(cx.opt("brightness", 1.0)) * pulse
    parts = [make_table(p[on], r[on], colr * 0.85 + 0.15, e0[on], 0, None, 0.0, SPHERE, 1.0)]     # tiny bright body
    parts += _halo(p[on], r[on], colr, e0[on] * 0.8, scales=(2.0, 3.5, 6.0, 10.0))                 # faint halo
    sh = max(cx.shutter, 0.0) * 5.0                        # fireflies are shot with long exposures: a short faint curved trail
    k = 4
    for i in range(k if sh > 0 else 0):                   # curved trail = chain of short thin capsules
        a, b = at(t - sh * (i + 1) / k), at(t - sh * i / k)
        fade = (1 - (i + 0.5) / k) ** 1.5
        parts.append(make_table(b[on], r[on] * (0.25 + 0.35 * fade), colr, e0[on] * 0.3 * fade, 0,
                                (a - b)[on], r[on] * (0.25 + 0.35 * (1 - (i + 1.0) / k) ** 1.5), CAPSULE, 1.0))
    return np.concatenate(parts), [_mat("fx_glow", base=[0, 0, 0], roughness=1.0, specular=0.0)], \
        {"materials": ["fx_glow"], "emit_lights": int(cx.opt("emit_lights", 8)), "light_scale": float(cx.opt("light_scale", 0.2))}, "dusk lighting (dim blue environment, e.g. rig `moonlight`) makes them read; a little bloom helps"


# --- volumes --------------------------------------------------------------------------------------
@_effect("smoke_puffs", "Soft smoke / steam puffs handed to the volume renderer as a density grid (no particle primitives): a few billowing blobs drifting upward.",
         {"puffs": "number of puffs (default 7)", "wind": "sideways drift [x, y, 0] in radii per unit of puff age (default [0.6, 0.15, 0])", "resolution": "grid cells along the longest axis (default 56)", "density": "multiplier on the peak extinction (default 1 = 3.6/radius per metre)",
          "albedo": "scattering colour (default [0.8, 0.8, 0.82])", "origin": "where the smoke starts (default: top of the subject)", "rise": "rise speed multiplier"})
def _fx_smoke(cx):
    rng, R, t = cx.rng, cx.R, cx.t
    k = int(cx.opt("puffs", 7))
    res = int(np.clip(cx.opt("resolution", 56), 8, 160))
    origin = _v(cx.opt("origin", cx.C + np.array([0, 0, 0.6 * R])))
    age = np.mod(rng.uniform(0, 1, k) * 2.5 + t * 0.5 * float(cx.opt("rise", 1.0)), 2.5)
    wind = _v(cx.opt("wind", [0.6, 0.15, 0.0]))            # sideways drift in radii per unit of age: separates the puffs
    ctr = origin + np.stack([rng.normal(0, 0.1, k) * R * (1 + age) + wind[0] * R * age, rng.normal(0, 0.1, k) * R * (1 + age) + wind[1] * R * age, age * 0.8 * R], 1)
    ctr += curl_noise(ctr, t * 0.3, R * 2, cx.seed) * 0.25 * R
    rad = R * (0.11 + 0.08 * age) * cx.size * rng.uniform(0.8, 1.25, k)    # small separate billows, growing as they rise
    lo, hi = (ctr - rad[:, None] * 1.6).min(0), (ctr + rad[:, None] * 1.6).max(0)
    ext = hi - lo
    dims = np.maximum(4, np.round(ext / ext.max() * res).astype(int))
    gx, gy, gz = [np.linspace(lo[i], hi[i], dims[i]) for i in range(3)]
    Z, Y, X = np.meshgrid(gz, gy, gx, indexing="ij")
    pts = np.stack([X.ravel(), Y.ravel(), Z.ravel()], 1)
    warp = pts + curl_noise(pts, t * 0.4, R * 0.9, cx.seed + 11) * R * 0.26 + curl_noise(pts * 2.7, t * 0.7, R * 0.5, cx.seed + 12) * R * 0.11
    dens = np.zeros(len(pts))
    for i in range(k):
        d2 = ((warp - ctr[i]) ** 2).sum(1) / (rad[i] ** 2)
        dens += np.exp(-1.5 * d2) * (1.0 - 0.32 * age[i])      # soft falloff; old puffs are thin
    detail = 0.6 + 0.9 * np.clip(curl_noise(pts * 4.0, t, R * 0.6, cx.seed + 13)[:, 0] + 0.45, 0, 1.2)   # eroded, wispy
    dens = np.clip(dens * detail - 0.14, 0, 1.2).reshape(dims[2], dims[1], dims[0]).astype(np.float32)
    os.makedirs(cx.out_dir, exist_ok=True)
    path = os.path.join(cx.out_dir, "%s_density_s%d.npy" % (cx.name, cx.seed))
    np.save(path, dens)
    alb = _v(cx.opt("albedo", [0.8, 0.8, 0.82]))
    sig = 3.6 / R * float(cx.opt("density", 1.0))
    vol = {"type": "grid", "name": "fx_smoke_puffs", "file": os.path.abspath(path), "bmin": lo.tolist(), "bmax": hi.tolist(),
           "density_scale": sig, "albedo": alb.tolist(), "g": 0.35, "detail_noise": {"amount": 0.4, "scale": 0.12 * R}}
    cx.volumes.append(vol)
    return np.zeros((0, 15), np.float32), [], {}, "density grid (values ~0..1, float32 [nz, ny, nx]) written to %s; the returned volume dict follows docs/VOLUMES.md (type grid)" % path


# ----------------------------------------------------------------------------------------------- public API
_DEFAULT_TIME = {"sparks": 0.22, "grinder_sparks": 1.0, "welding_sparks": 1.0}


def list_effects():
    """{effect name: one-line doc} for every preset (aliases included)."""
    return {k: v["doc"] for k, v in _EFFECTS.items()}


# Companion settings: what each effect needs around it to read (shown by `setpiece spec effects <name>`, stored in
# setpiece/data/particles.json). The front end does not apply them automatically; every preset degrades gracefully without.
_DARK = "dark stage and environment (seamless_black / seamless_charcoal / gloss_black, environment black) and a low key"
_NEEDS = {
    "dust_motes": {"lighting": "one hard spot / narrow rect from the side or back; pass the same {pos, target, cone} as option `beam`", "stage": _DARK,
                   "pairs_with": "{\"type\": \"haze\", \"density\": 0.6-1.0} makes the beam itself visible", "camera": "optional view.fstop <= 2.8 turns near/far motes into soft discs"},
    "sparks": {"stage": _DARK, "quality": "any; with the built-in denoiser (draft/standard) the streaks are composited analytically and stay thin; `final` (OIDN) needs >= 24 spp",
               "look": "post bloom ~0.3 adds glow", "options": "`origin` = contact point (default: on the floor in front-right of the subject)"},
    "grinder_sparks": {"stage": _DARK, "options": "`origin` + `direction` = contact point and throw direction", "look": "post bloom ~0.3"},
    "embers": {"stage": _DARK, "pairs_with": "fire, smoke_puffs", "look": "post bloom ~0.2"},
    "fireflies": {"lighting": "dusk: rig `moonlight` or a dim blue environment; bright studio light hides them", "stage": "seamless_charcoal or an outdoor set"},
    "rain": {"lighting": "none required (streaks carry a faint `glow`); a back / rim light adds sparkle. On gloss_black use spot or sun lights, not rect lights: a rect light mirrors in the wet floor as a hard white rectangle",
             "stage": "gloss_black (wet ground: splash crowns and ripple rings read) or seamless_charcoal", "camera": "shutter option = streak length (default 1/60 s)"},
    "bokeh_lights": {"camera": "mode discs (default): none. mode bulbs: view.fstop <= 2.8 or view.dof \"shallow\", focal_mm >= 85, focus on the subject",
                     "stage": "mode discs: any (discs sit in front of a seamless sweep). mode bulbs: gloss_black or none (a seamless backdrop hides the bulbs)",
                     "options": "`camera` = camera position when the view azimuth is beyond ~45 degrees of the default front (-Y)", "lighting": "low key; the discs should be the brightest background element"},
    "droplets": {"camera": "macro framing: view.fill >= 0.9 or shot macro (beads are 1-10 mm on a 0.3 m subject)", "options": "`mesh` = the subject GLB, else the beads sit on its bounding sphere",
                 "lighting": "a large soft source or strip lights give each bead a highlight"},
    "debris": {"options": "`ground_z` is set to the stage floor by `setpiece render`; pass it yourself through setpiece.particles.build_effect", "camera": "view.elevation >= 15 shows the floor"},
    "sand_grains": {"camera": "view.elevation >= 20, view.fill >= 0.6: grains are ~1 % of the subject radius", "stage": "a floor that contrasts with tan sand (bench_dark, concrete_floor)"},
    "dust_settled": {"options": "`mesh` = the subject GLB (else the dust lies on the ground)", "lighting": "raking light; dust is a matte veil and reads on dark, glossy materials"},
    "smoke_puffs": {"lighting": "back / side light: smoke reads against the light on a dark background", "stage": _DARK},
    "snow": {"lighting": "back light plus a weak front fill", "stage": "seamless_charcoal or a dark set"},
    "bubbles": {"lighting": "strip lights or a bright environment to reflect in the film", "stage": "dark"},
}
_NEEDS["welding_sparks"] = _NEEDS["grinder_sparks"]
_NEEDS["drizzle"] = _NEEDS["rain"]
_NEEDS["chips"] = _NEEDS["debris"]


def effect_options(name):
    """Description of one preset: {doc, options, default_time, needs} (`needs` = companion camera / stage / lighting
    settings). The front end uses this (and common_options of effect_spec()) to know which keys an effect accepts,
    e.g. to hand the stage floor height over as `ground_z`."""
    return effect_spec()["effects"].get(name)


def effect_spec():
    """Full machine-readable description of the presets and their options (what setpiece/data/particles.json contains)."""
    out = {"doc": "Particle effect presets of setpiece.particles.build_effect(name, center, radius, out_dir, seed=1, time=None, **options). "
                  "center/radius = bounding sphere of the subject (metres, Z up). Returns {particles, materials, volumes, notes, count}.",
           "common_options": dict(_COMMON_OPTS), "effects": {}}
    for k, v in _EFFECTS.items():
        out["effects"][k] = {"doc": v["doc"], "options": v["opts"], "default_time": _DEFAULT_TIME.get(k, 0.0)}
        if v.get("alias_of"):
            out["effects"][k]["alias_of"] = v["alias_of"]
        if k in _NEEDS:
            out["effects"][k]["needs"] = dict(_NEEDS[k])
    return out


def build_effect(name, center, radius, out_dir, seed=1, time=None, **opts):
    """Build one particle effect sized to the subject's bounding sphere.

    name: see list_effects(). center [x,y,z], radius: bounding sphere of the subject in metres (Z up).
    out_dir: where the particle table `<name>_s<seed>.npy` is written (absolute path is stored in the returned JSON;
    pass relative_paths=True to store just the file name, relative to a scene JSON saved in the same directory).
    time: seconds; same seed + different time = consistent animation frames. Options: effect_spec() / setpiece spec.
    Returns {"particles": core particle set, "materials": [core material dicts], "volumes": [...], "notes": str, "count": N}."""
    if name not in _EFFECTS:
        raise ValueError("unknown particle effect '%s'; available: %s" % (name, ", ".join(sorted(_EFFECTS))))
    radius = float(radius)
    if not (radius > 0) or not np.all(np.isfinite(_v(center))):
        raise ValueError("build_effect needs a finite center and a positive radius")
    relative = bool(opts.pop("relative_paths", False))
    min_pixels = opts.pop("min_pixels", None)
    t = _DEFAULT_TIME.get(name, 0.0) if time is None else max(float(time), 0.0)
    cx = _Ctx(name, center, radius, seed, t, opts)
    cx.out_dir = str(out_dir)
    cx.volumes = []
    tb, mats, sets, notes = _EFFECTS[name]["fn"](cx)
    unknown = sorted(set(cx.o) - cx.used - set(_EFFECTS[name]["opts"]) - set(_COMMON_OPTS))
    if unknown:
        import sys
        sys.stderr.write("setpiece: particles: effect '%s' ignores unknown option(s) %s\n" % (name, ", ".join(unknown)))
    tb = np.ascontiguousarray(tb, dtype="<f4")
    tb = tb[np.all(np.isfinite(tb), axis=1) & (tb[:, 3] > 0)] if len(tb) else tb
    result = {"particles": None, "materials": mats, "volumes": cx.volumes, "notes": notes, "count": int(len(tb)), "effect": name, "time": t, "seed": int(seed)}
    if len(tb):
        os.makedirs(cx.out_dir, exist_ok=True)
        fn = "%s_s%d.npy" % (name, int(seed))
        path = os.path.join(cx.out_dir, fn)
        np.save(path, tb)
        pset = {"file": fn if relative else os.path.abspath(path)}
        pset.update(sets)
        if min_pixels is not None:
            pset["min_pixels"] = float(min_pixels)
        result["particles"] = pset
    return result


def apply_to_scene(scene, *effects):
    """Merge one or more build_effect() results into a core scene dict (in place; also returned): appends particle
    sets, adds materials that are not already defined by name, and appends volumes."""
    cur = scene.get("particles")
    sets = []
    if isinstance(cur, list):
        sets = list(cur)
    elif isinstance(cur, dict):
        sets = list(cur.get("sets", []))
        if "file" in cur or "items" in cur:
            sets.insert(0, {k: v for k, v in cur.items() if k != "sets"})
    have = {m.get("name") for m in scene.setdefault("materials", [])}
    for e in effects:
        if e.get("particles"):
            sets.append(e["particles"])
        for m in e.get("materials", []):
            if m.get("name") not in have:
                scene["materials"].append(m)
                have.add(m.get("name"))
        if e.get("volumes"):
            scene.setdefault("volumes", []).extend(e["volumes"])
    if sets:
        scene["particles"] = {"sets": sets}
    return scene


def write_spec_json(path=None):
    """Regenerate setpiece/data/particles.json from the preset registry."""
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "particles.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(effect_spec(), f, indent=1)
    return path


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "spec":
        print(write_spec_json())
    else:
        for k, v in list_effects().items():
            print("%-16s %s" % (k, v))
