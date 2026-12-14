#!/usr/bin/env python3
"""Julius Caesar marble portrait bust, sculpted programmatically with setpiece.meshsculpt.

    python3 sculpt_bust.py base      # masses + MediaPipe face mask -> one watertight base mesh (cached)
    python3 sculpt_bust.py sculpt    # brush passes on the cached base -> progress renders
    python3 sculpt_bust.py final     # sculpt + hair/texture detail + socle/tabula -> bust_b.tmp.glb, manifest.tmp.json, preview_*.tmp.png
    python3 sculpt_bust.py promote   # after looking at the .tmp previews: atomically move them over bust_b.glb / manifest.json / preview_*.png

Coordinates: metres, Z up, face toward -Y, +X = subject's left. Bottom of socle at z = 0.
"""
import sys, os, json, time, math
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))
import setpiece.meshsculpt as ms
from scipy import ndimage

mm = 0.001
CACHE = os.path.join(HERE, "cache")
FACE_OBJ = os.path.join(HERE, "third_party", "canonical_face_model.obj")

# ------------------------------------------------------------------------------- parameters
P = dict(
    voxel=0.0021,
    z_chin=0.380,            # menton height
    face_scale=0.0097,       # MediaPipe canonical units (cm) -> metres (nasion-menton = 123 mm)
    face_xscale=0.92,        # lean face: narrower than the generic canonical face
    face_y0=-0.0357,         # world y of canonical z = 0
    cran_c=(0, 0.0165, 0.531), cran_r=(0.0800, 0.098, 0.093),
)

LM = dict(nose_tip=4, pronasale=1, menton=152, forehead_top=10, nasion=168, glabella=9, subnasale=2,
          lip_top=0, stomion=13, lip_bottom=17, mouth_corner=291, eye_outer=263, eye_inner=362,
          lid_upper=386, lid_lower=374, tragus=454, temple=356, gonion=288, jaw=397, pogonion=199,
          brow_mid=334, brow_outer=300, brow_inner=285, cheekbone=280, cheek=425, ala=358, chin_low=175,
          forehead_mid=151, nose_bridge=6, nose_dorsum=195, under_lip=18, zygo=345)
EYE_UP = [263, 466, 388, 387, 386, 385, 384, 398, 362]     # outer -> inner corner, upper lid margin
EYE_LO = [263, 249, 390, 373, 374, 380, 381, 382, 362]     # outer -> inner corner, lower lid margin
LIP_LINE = [291, 308, 415, 310, 311, 312, 13]              # left corner -> centre (inner upper lip)
LIP_UP = [291, 409, 270, 269, 267, 0]                      # upper vermilion border, corner -> centre
LIP_LO = [291, 375, 321, 405, 314, 17]                     # lower vermilion border, corner -> centre


def face_world():
    """MediaPipe canonical face (Apache-2.0) -> world coordinates, Loop-subdivided twice."""
    m = ms.load_obj(FACE_OBJ)
    s = P["face_scale"]
    v = m.v
    wz = P["z_chin"] + (v[:, 1] + 9.403378) * s
    tj = np.clip((0.470 - wz) / 0.07, 0, 1); tj = tj * tj * (3 - 2 * tj)       # lean jaw: taper the lower face
    w = np.stack([v[:, 0] * s * P["face_xscale"] * (1 - 0.17 * tj), P["face_y0"] - v[:, 2] * s, wz], 1)
    m.v = w
    if m.face_normals()[:, 1].mean() > 0:      # make it face -Y
        m.f = m.f[:, ::-1].copy()
    lm = {k: w[i].copy() for k, i in LM.items()}
    curves = dict(eye_up=w[EYE_UP].copy(), eye_lo=w[EYE_LO].copy(), lip_line=w[LIP_LINE].copy(),
                  lip_up=w[LIP_UP].copy(), lip_lo=w[LIP_LO].copy())
    fine = ms.subdivide(ms.subdivide(m))
    return fine, lm, curves


def rot_ellipsoid(X, Y, Z, c, r, yaw=0.0, pitch=0.0, roll=0.0):
    """Ellipsoid SDF rotated by yaw (about Z), pitch (about X), roll (about Y), radians."""
    px, py, pz = X - c[0], Y - c[1], Z - c[2]
    cy, sy = math.cos(yaw), math.sin(yaw)
    qx, qy, qz = cy * px + sy * py, -sy * px + cy * py, pz + 0 * px * py
    cp, sp = math.cos(pitch), math.sin(pitch)
    qy, qz = cp * qy + sp * qz, -sp * qy + cp * qz
    cr, sr = math.cos(roll), math.sin(roll)
    qx, qz = cr * qx + sr * qz, -sr * qx + cr * qz
    return ms.sdf_ellipsoid(qx, qy, qz, (0, 0, 0), r)


def build_base():
    t0 = time.time()
    face, lm, curves = face_world()
    vox = P["voxel"]
    g = ms.Grid((-0.245, -0.150, 0.090), (0.245, 0.170, 0.632), vox)
    X, Y, Z = g.coords()
    aX = np.abs(X)
    E, C, S = ms.sdf_ellipsoid, ms.sdf_capsule, ms.smin

    # ---- head masses ----
    cran = E(X, Y, Z, P["cran_c"], P["cran_r"])
    facev = E(X, Y, Z, (0, -0.022, 0.455), (0.054, 0.058, 0.072))
    jaw = C(aX, Y, Z, (0.042, -0.004, 0.436), (0.0, -0.062, 0.394), 0.009, 0.013)
    submental = E(X, Y, Z, (0, -0.030, 0.413), (0.040, 0.045, 0.026))
    head = S(S(S(cran, facev, 0.022), jaw, 0.012), submental, 0.015)
    # occipital bun: long head front-to-back
    head = S(head, E(X, Y, Z, (0, 0.066, 0.505), (0.056, 0.042, 0.050)), 0.03)
    # ---- neck ----
    neck = C(X, Y, Z, (0, 0.040, 0.285), (0, 0.022, 0.452), 0.058, 0.046)
    body = S(head, neck, 0.016)
    # ---- ears (flattened discs standing off the skull) ----
    ear = rot_ellipsoid(aX, Y, Z, (0.0740, 0.018, 0.491), (0.0060, 0.0165, 0.0315), yaw=-0.24, pitch=0.22)
    lobe = E(aX, Y, Z, (0.0680, 0.010, 0.4640), (0.0032, 0.0060, 0.0070))
    body = S(body, S(ear, lobe, 0.006), 0.005)

    # ---- face mask (heightfield of the MediaPipe mesh) blended onto the masses ----
    res = 0.0005
    lo = (-0.080, 0.370); hi = (0.080, 0.560)
    D, us, vs = ms.heightfield_from_mesh(face, (1, 0, 0), (0, 0, 1), (0, 1, 0), lo, hi, res)
    valid = ~np.isnan(D)
    dist_in = ndimage.distance_transform_edt(valid) * res
    idx = ndimage.distance_transform_edt(~valid, return_distances=False, return_indices=True)
    Dfill = D[tuple(idx)]
    Dfill = ndimage.gaussian_filter(Dfill, 2.5)
    gz_, gx_ = np.gradient(Dfill, res)
    gnorm = 1.0 / np.sqrt(1 + gx_ ** 2 + gz_ ** 2)            # turns the height difference into a distance
    wmap = np.clip((dist_in - 0.002) / 0.017, 0, 1); wmap = wmap * wmap * (3 - 2 * wmap)
    gx, gz = g.axes[0], g.axes[2]
    cu = (gx - lo[0]) / res - 0.5; cv = (gz - lo[1]) / res - 0.5
    CU, CV = np.meshgrid(cu, cv, indexing="ij")
    Dg = ndimage.map_coordinates(Dfill, [CV, CU], order=1, mode="nearest").astype(np.float32)   # (nx, nz)
    Wg = ndimage.map_coordinates(wmap, [CV, CU], order=1, mode="constant", cval=0).astype(np.float32)
    Gg = ndimage.map_coordinates(gnorm, [CV, CU], order=1, mode="nearest").astype(np.float32)
    f_face = (Dg[:, None, :] - Y) * Gg[:, None, :]
    wy = np.clip((Y - Dg[:, None, :] - 0.020) / 0.025, 0, 1)
    W = Wg[:, None, :] * (1 - wy * wy * (3 - 2 * wy))
    body = (body * (1 - W) + f_face * W).astype(np.float32)
    del f_face, W, wy

    # ---- bust: chest, shoulders, drapery masses, rounded termination, hollow back ----
    chest = E(X, Y, Z, (0, 0.030, 0.270), (0.196, 0.108, 0.166))
    top = (Z - (0.338 - 0.11 * aX + 0.10 * np.clip(Y - 0.03, -0.2, 0.2))).astype(np.float32)   # sloping shoulders
    chest = ms.smax(chest, top, 0.035)
    pect = E(aX, Y, Z, (0.078, -0.045, 0.245), (0.080, 0.052, 0.070))
    chest = S(chest, pect, 0.04)
    trap = C(aX, Y, Z, (0.035, 0.045, 0.365), (0.140, 0.035, 0.302), 0.030, 0.038)
    chest = S(chest, trap, 0.035)
    # paludamentum: heavy cloth mass on the subject's left shoulder (+X) and a band across the chest
    # (a 13 mm thick layer of cloth below/left of a diagonal edge from the left of the neck to the right flank)
    edge = (Z - (0.352 + 0.60 * (X - 0.045))) * 0.857
    region = np.minimum(edge, (0.050 - X) + 0 * Z).astype(np.float32) + 0 * Y          # <0 inside the cloak region
    def sm(t):
        t = np.clip(t, 0, 1); return t * t * (3 - 2 * t)
    thick = 0.012 * np.maximum(sm((0.045 - Y) / 0.085), sm(X / 0.06) * sm((0.105 - Y) / 0.05)) + 0 * Z   # cloth thins to nothing toward the back
    cloak = ms.smax(chest - thick.astype(np.float32), region, 0.005)
    chest = S(chest, cloak, 0.003)
    # tunic neckline roll
    body = S(body, chest, 0.022)
    # hollow back (keep a central pillar for the socle)
    hollow = E(X, Y, Z, (0.0, 0.178, 0.228), (0.135, 0.078, 0.085))
    body = ms.smax(body, -hollow, 0.012)
    # flat-ish bottom so it sits on the tabula/socle
    body = ms.smax(body, (0.104 - Z).astype(np.float32) + 0 * X * Y, 0.006)

    m = ms.mesh_from_field(body, g)
    print("base", m, "watertight", m.is_watertight(), "%.1fs" % (time.time() - t0))
    np.savez(os.path.join(CACHE, "base.npz"), v=m.v, f=m.f,
             lm=json.dumps({k: v.tolist() for k, v in lm.items()}),
             curves=json.dumps({k: v.tolist() for k, v in curves.items()}))
    return m


def load_base():
    d = np.load(os.path.join(CACHE, "base.npz"))
    lm = {k: np.array(v) for k, v in json.loads(str(d["lm"])).items()}
    cv = {k: np.array(v) for k, v in json.loads(str(d["curves"])).items()}
    return ms.Mesh(d["v"], d["f"]), lm, cv


HEAD_BOX = ((-0.125, -0.14, 0.355), (0.125, 0.13, 0.635))
FRONT = (0, 1, 0)
SIDE = (-1, 0, 0)       # camera direction when looking at the subject's left side (+X)


FACE_BOX = ((-0.075, -0.14, 0.385), (0.075, -0.02, 0.555))


def shots(m, name, head=True, size=800, extra=(), views=("front", "34", "profile"), box=None):
    path = os.path.join(HERE, name)
    ms.render_views(m, path, views=tuple(views) + tuple(extra), size=size, bounds=box or (HEAD_BOX if head else None))
    return path


# ------------------------------------------------------------------------------- refinement
def refine(m):
    """2 mm base -> 1 mm on the head and neck -> 0.5 mm on eyes, nose, mouth and ears."""
    ms.smooth(m, iters=12, lam=0.5, taubin=True)                      # remove marching-cubes stepping
    m = ms.subdivide(m, mask=m.v[:, 2] > 0.350)
    w = np.clip((m.v[:, 2] - 0.340) / 0.02, 0, 1)
    ms.smooth(m, iters=8, lam=0.5, mask=w, taubin=True)
    v = m.v; ax = np.abs(v[:, 0])
    eyes = (ax > 0.004) & (ax < 0.058) & (v[:, 2] > 0.476) & (v[:, 2] < 0.524) & (v[:, 1] < -0.040)
    mouth = (ax < 0.042) & (v[:, 2] > 0.402) & (v[:, 2] < 0.447) & (v[:, 1] < -0.050)
    nose = (ax < 0.024) & (v[:, 2] > 0.438) & (v[:, 2] < 0.512) & (v[:, 1] < -0.070)
    ears = (ax > 0.056) & (v[:, 1] > -0.014) & (v[:, 1] < 0.050) & (v[:, 2] > 0.448) & (v[:, 2] < 0.532)
    m = ms.subdivide(m, mask=eyes | mouth | nose | ears)
    m._proj_tol = 0.0013
    return m


def hair_field(v):
    """Signed 'height above the hairline' (metres) for points on the head: >0 = hair."""
    x, y, z = np.abs(v[:, 0]), v[:, 1], v[:, 2]
    # side-profile hairline z(y): fringe, temple, sideburn, over the ear, behind the ear, nape
    ys = [-0.100, -0.070, -0.045, -0.026, -0.012, -0.004, 0.040, 0.060, 0.120]
    zs = [0.558, 0.566, 0.561, 0.540, 0.506, 0.500, 0.468, 0.455, 0.452]
    zl = np.interp(y, ys, zs)
    # receding temples (the "bays" left and right of the forelock) seen from the front
    bay = 0.021 * np.exp(-((x - 0.047) / 0.019) ** 2) * np.clip((-y - 0.035) / 0.03, 0, 1)
    f = z - (zl + bay)
    e = ((y - 0.016) / 0.027) ** 2 + ((z - 0.489) / 0.043) ** 2          # no hair on / around the ear
    return np.where(x > 0.052, np.minimum(f, (e - 1.0) * 0.012), f)


# ------------------------------------------------------------------------------- the sculpt
def sculpt(m, lm, cv, upto=99):
    sc = ms.Sculptor(m, symmetry=True)

    def F(x, z):
        return sc.project((x, 0, z), FRONT)

    def Sd(y, z):
        return sc.project((0, y, z), SIDE)

    def fpath(pts, n=24):
        return sc.path([(x, 0, z) for x, z in pts], n, FRONT)

    def spath(pts, n=24):
        return sc.path([(0, y, z) for y, z in pts], n, SIDE)

    def path3(pts, n=24):
        return sc.snap(ms.catmull_rom(pts, n))

    # ---- 0. hide the join between the face mask and the skull masses -------------------------
    seam = np.vstack([F(0.0, 0.550), F(0.030, 0.548), F(0.050, 0.538), Sd(-0.040, 0.520), Sd(-0.022, 0.490),
                      Sd(-0.020, 0.455), Sd(-0.026, 0.425)])
    sc.smooth(seam, 0.016, 0.9, iters=40)
    sc.smooth(path3([Sd(-0.050, 0.530), Sd(-0.040, 0.500), Sd(-0.035, 0.470), Sd(-0.035, 0.440)], 16), 0.022, 0.8, iters=20)
    sc.smooth(Sd(-0.02, 0.43), 0.02, 0.8, iters=30)

    # ---- 1. primary forms: a lean, bony, 55-year-old skull under thin skin -------------------
    sc.draw(Sd(-0.048, 0.530), 0.026, -0.0040)                         # hollow temples
    sc.draw(F(0.048, 0.474), 0.019, 0.0031)                            # cheekbones
    sc.draw(path3([F(0.052, 0.477), Sd(-0.034, 0.480), Sd(-0.014, 0.482)], 16), 0.013, 0.0012)   # zygomatic arch
    sc.draw(F(0.040, 0.440), 0.026, -0.0058)                           # sunken cheeks
    sc.draw(Sd(-0.030, 0.445), 0.022, -0.0030)                         # ... continuing back under the arch
    sc.move(F(0.028, 0.497), 0.021, (0, 0.0035, 0))                    # deep-set orbits
    brow = fpath([(0.008, 0.5105), (0.022, 0.5150), (0.038, 0.5145), (0.052, 0.5075)], 20)
    sc.draw(brow, 0.009, 0.0019)                                       # bony brow ridge
    sc.draw(F(0.0, 0.512), 0.012, 0.0012)                              # glabella
    sc.draw(F(0.0, 0.538), 0.035, 0.0015)                              # high, slightly domed forehead
    # nose: long, straight, narrow, prominent
    tip = lm["nose_tip"]
    sc.move(tip, 0.024, (0, -0.0062, -0.0052))
    dorsum = fpath([(0, 0.503), (0, 0.490), (0, 0.476), (0, 0.463), (0, 0.453)], 20)
    sc.draw(dorsum, 0.0060, np.array([0.0020, 0.0034, 0.0038, 0.0028, 0.0008]), direction=(0, -1, 0))
    sc.pinch(dorsum, 0.012, 0.40)
    sc.smooth(dorsum, 0.0085, 0.7, iters=25)
    sc.move(F(0.017, 0.455), 0.010, (-0.0022, 0, 0))                   # narrower nostril wings
    sc.draw(F(0.013, 0.480), 0.010, -0.0012)                           # side planes of the nose
    # mouth: wide, thin, set, corners turned down
    mc = lm["mouth_corner"].copy()
    sc.symmetry = False
    sc.move(fpath([(-0.016, 0.4245), (0, 0.4215), (0.016, 0.4245)], 12), 0.0090, (0, -0.0004, 0.0044))   # close the lips
    sc.move(fpath([(-0.014, 0.4365), (0, 0.4365), (0.014, 0.4365)], 12), 0.0070, (0, 0, -0.0008))
    sc.symmetry = True
    sc.move(mc, 0.014, (0.0055, 0.0012, -0.0004))                      # wide mouth
    mc = mc + [0.0055, 0.0012, -0.0004]
    sc.move(F(0.0, 0.4335), 0.0110, (0, 0, -0.0017))                   # straighten the cupid's-bow arch of the lip line
    sc.move(mc, 0.0085, (0, 0, 0.0011))
    sc.move(F(0.0, 0.431), 0.022, (0, 0.0022, 0))                      # lips recede with age
    sc.symmetry = False
    sc.draw(F(0.0, 0.4425), 0.0120, -0.0016, direction=(0, -1, 0))                           # flatter upper lip (no muzzle)
    sc.move(F(0.0, 0.4250), 0.0090, (0, 0.0014, 0))                                          # lower lip sits behind the upper
    sc.flatten(fpath([(-0.020, 0.4305), (0, 0.431), (0.020, 0.4305)], 12), 0.0110, 0.55)     # thin lips
    sc.smooth(fpath([(-0.020, 0.4305), (0, 0.431), (0.020, 0.4305)], 12), 0.0090, 0.6, iters=6)
    sc.symmetry = True
    # chin and jaw
    sc.draw(F(0.0, 0.394), 0.013, 0.0042)                              # firm chin
    sc.move(F(0.024, 0.392), 0.018, (-0.0050, 0, 0))                   # ... somewhat pointed
    sc.move(Sd(-0.036, 0.412), 0.030, (-0.0030, 0, 0))                 # narrow jaw
    sc.draw(F(0.030, 0.403), 0.012, -0.0012)                           # no jowls: clean jaw line
    under = sc.project((0, -0.045, 0), (0, 0, 1))                      # from below: sagging skin under the jaw
    sc.draw(under, 0.022, 0.0014, direction=(0, 0, -1))
    if upto < 2:
        return m

    # ---- 2. neck: long and sinewy ------------------------------------------------------------
    scm = path3([(0.060, 0.026, 0.462), (0.050, 0.010, 0.425), (0.036, -0.008, 0.385), (0.022, -0.020, 0.345), (0.012, -0.022, 0.318)], 28)
    sc.draw(scm, 0.010, np.array([0.001, 0.0040, 0.0052, 0.0046, 0.0028]))             # sternomastoid cords
    sc.draw(path3([(0.050, 0.030, 0.400), (0.046, 0.022, 0.360), (0.045, 0.02, 0.33)], 16), 0.014, -0.0030)  # hollow behind the cord
    sc.draw(path3([(0.024, -0.030, 0.395), (0.020, -0.030, 0.360)], 12), 0.010, -0.0028)   # hollow beside the larynx
    sc.draw(F(0.0, 0.368), 0.011, 0.0050, direction=(0, -1, 0.1))                      # Adam's apple
    sc.draw(F(0.0, 0.352), 0.008, 0.0020, direction=(0, -1, 0))                        # cricoid
    sc.draw(F(0.0, 0.378), 0.010, -0.0015)                                             # notch above it
    sc.draw(F(0.0, 0.322), 0.015, -0.0045)                                             # suprasternal notch
    sc.symmetry = False
    for z0, dep in ((0.3445, 0.0010), (0.3615, 0.0008), (0.335, 0.0006)):               # horizontal skin creases
        ring = path3([(-0.050, 0.012, z0 + 0.008), (-0.036, -0.016, z0 + 0.003), (-0.014, -0.030, z0), (0.012, -0.030, z0 - 0.001),
                      (0.034, -0.018, z0 + 0.002), (0.050, 0.010, z0 + 0.007)], 40)
        sc.crease(ring, 0.0032, dep, pinch=0.25)
    sc.symmetry = True
    if upto < 3:
        return m

    # ---- 3. eyes: blank marble eyeballs between clear lids -----------------------------------
    from matplotlib.path import Path as MPath
    up, lo = cv["eye_up"], cv["eye_lo"]                               # outer -> inner corner
    ec = 0.5 * (up[0] + up[-1])
    up = up.copy(); lo = lo.copy()
    up[:, 0] = ec[0] + (up[:, 0] - ec[0]) * 1.16                      # Caesar's eyes are large
    lo[:, 0] = ec[0] + (lo[:, 0] - ec[0]) * 1.16
    def widen(c, k):                                                   # open the lids a little
        c = c.copy(); c[:, 2] = ec[2] + (c[:, 2] - ec[2]) * k; return c
    up2, lo2 = widen(up, 1.62), widen(lo, 1.30)
    poly = np.vstack([up2, lo2[-2:0:-1]])
    ys = F(ec[0], ec[2])[1]
    R = 0.0150
    ball = np.array([ec[0] + 0.0005, ys + R + 0.0003, ec[2]])
    for sgn in (1, -1):
        idx, d, t, C, T = sc.region(np.array([ec[0] * sgn, ys, ec[2]]), 0.020)
        vv = m.v[idx]
        inside = MPath(poly[:, [0, 2]] * [sgn, 1]).contains_points(vv[:, [0, 2]]) & (vv[:, 1] < ys + 0.012)
        ring = np.vstack([poly, poly[:1]]) * [sgn, 0, 1]
        dd, _, _, _ = ms.dist_to_polyline(vv * [1, 0, 1], ring)
        w = np.where(inside, np.clip(dd / 0.0009, 0, 1), 0.0)
        cx = np.clip((np.abs(vv[:, 0]) - up[-1][0]) / 0.0035, 0, 1) * np.clip((up[0][0] - np.abs(vv[:, 0])) / 0.003, 0, 1)
        w = w * (0.35 + 0.65 * cx)
        c = ball * [sgn, 1, 1]
        X = vv - c
        target = c + X / np.linalg.norm(X, axis=1, keepdims=True) * R
        m.v[idx] += (target - vv) * w[:, None]
    m.touch()
    def onlid(c, dz):                                                  # lid margin curve dropped onto the surface
        p = ms.catmull_rom(c + [0, 0, dz], 24)
        return sc.project(p, FRONT)
    sc.draw(onlid(up2, 0.0012), 0.0022, 0.0011, direction=(0, -1, -0.25))       # upper lid edge overhangs the ball
    sc.draw(onlid(lo2, -0.0010), 0.0020, 0.0008, direction=(0, -1, 0.2))        # lower lid edge
    sc.crease(onlid(up2, 0.0046), 0.0026, 0.0010, pinch=0.3)                    # upper lid fold
    sc.draw(onlid(up2, 0.0085), 0.0040, np.array([0.0005, 0.0003, 0.0000]))     # only a little loose skin under the outer brow
    bag = fpath([(0.0150, 0.4925), (0.0220, 0.4870), (0.0320, 0.4850), (0.0420, 0.4880)], 20)
    sc.crease(bag, 0.0040, 0.0006, pinch=0.1)                                   # tear trough / lower orbital groove
    sc.draw(fpath([(0.020, 0.4905), (0.030, 0.4895), (0.039, 0.4915)], 14), 0.0032, 0.0002)  # bag under the eye
    oc = up[0]
    for ang, ln, dp in ((0.30, 0.011, 0.0007), (-0.12, 0.012, 0.0008), (-0.55, 0.011, 0.0007)):   # crow's-feet
        a = (oc[0] + 0.0025, oc[2] + 0.0005)
        b = (a[0] + ln * math.cos(ang), a[1] + ln * math.sin(ang))
        sc.crease(fpath([a, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + 0.0006), b], 12), 0.0020, dp * 0.55, pinch=0.1)
    if upto < 4:
        return m

    # ---- 4. the lines of age and character ---------------------------------------------------
    sc.symmetry = False
    for z0, dep, wdt in ((0.5285, 0.0006, 0.034), (0.5385, 0.0007, 0.040), (0.5485, 0.0005, 0.030)):   # forehead creases
        pts = [(x, z0 + 0.0020 * math.cos(x / wdt * 3.2) - 0.0025 * (x / wdt) ** 2) for x in np.linspace(-wdt, wdt, 9)]
        sc.crease(fpath(pts, 40), 0.0030, dep, pinch=0.25)
    sc.symmetry = True
    sc.crease(fpath([(0.0050, 0.5065), (0.0058, 0.5140), (0.0075, 0.5215)], 12), 0.0036, 0.0011, pinch=0.2)   # frown lines
    nl = fpath([(0.0165, 0.4610), (0.0240, 0.4500), (0.0315, 0.4370), (0.0365, 0.4240), (0.0375, 0.4110)], 28)
    sc.crease(nl, 0.0060, np.array([0.0010, 0.0019, 0.0015, 0.0007, 0.0002]), pinch=0.2)       # nasolabial folds
    sc.draw(fpath([(0.0270, 0.4570), (0.0350, 0.4450), (0.0390, 0.4320)], 16), 0.0120, 0.0005)  # cheek fold hanging over it
    sc.crease(fpath([(0.0300, 0.4215), (0.0310, 0.4150), (0.0305, 0.4070)], 12),
              0.0045, 0.0003, pinch=0.0, fall="smooth")                         # marionette lines
    # mouth line: long, straight, pressed; corners pulled down
    xs_ = np.array([-0.0295, -0.0265, -0.018, -0.008, 0.0, 0.008, 0.018, 0.0265, 0.0295])
    zs_ = np.array([0.4290, 0.4298, 0.4302, 0.4303, 0.4301, 0.4303, 0.4302, 0.4298, 0.4290])
    sc.symmetry = False
    lipline = fpath(list(zip(xs_, zs_)), 48)
    sc.smooth(lipline, 0.0080, 0.8, iters=12)
    sc.crease(lipline, 0.0028, 0.0015, pinch=0.25)
    sc.draw(fpath([(-0.014, 0.4268), (0, 0.4262), (0.014, 0.4268)], 16), 0.0034, 0.0005)      # thin lower lip roll
    sc.smooth(lipline, 0.0050, 0.4, iters=3)
    sc.symmetry = True
    sc.draw(F(0.0295, 0.4282), 0.0040, -0.0005)                                 # deep corners
    sc.crease(fpath([(0.0115, 0.4690), (0.0172, 0.4630), (0.0168, 0.4545)], 12), 0.0026, 0.0008, pinch=0.2)   # alar groove
    sc.symmetry = False
    sc.crease(fpath([(-0.014, 0.4105), (0.0, 0.4125), (0.014, 0.4105)], 16), 0.0080, 0.0017, pinch=0.1, fall="smooth")  # mentolabial sulcus
    sc.crease(fpath([(0.0, 0.4510), (0.0, 0.4420)], 8), 0.0035, 0.0007, pinch=0.0, fall="smooth")                      # philtrum
    sc.symmetry = True
    sc.smooth(F(0.0315, 0.4250), 0.0085, 0.7, iters=10)                         # keep the corners soft
    sc.crease(fpath([(0.0440, 0.4630), (0.0468, 0.4450), (0.0450, 0.4260), (0.0400, 0.4080)], 20), 0.0048,
              np.array([0.0002, 0.0006, 0.0006, 0.0002]), pinch=0.1, fall="smooth")   # haggard vertical cheek furrow
    plat = path3([(0.0105, -0.058, 0.3870), (0.0125, -0.042, 0.3720), (0.0140, -0.034, 0.3520), (0.0150, -0.030, 0.3350)], 20)
    sc.draw(plat, 0.0042, np.array([0.0003, 0.0007, 0.0007, 0.0003]))           # platysma bands: loose skin under the jaw
    if upto < 5:
        return m

    # ---- 5. ears (addressed from the side view) --------------------------------------------
    m._proj_tol = 0.0016
    IN = (1, 0, 0)                                                     # for the +X ear, "+strength along IN" = outward
    sc.draw(spath([(0.0120, 0.4960), (0.0130, 0.4890), (0.0125, 0.4830)], 8), 0.0078, -0.0048, direction=IN)   # concha (bean-shaped hollow)
    sc.draw(Sd(0.0085, 0.4905), 0.0035, -0.0030, direction=IN)                                 # ear canal
    sc.draw(Sd(0.0165, 0.5075), 0.0050, -0.0016, direction=IN)                                 # triangular fossa
    helix_in = spath([(0.0070, 0.5110), (0.0170, 0.5165), (0.0270, 0.5095), (0.0300, 0.4950), (0.0270, 0.4800), (0.0200, 0.4690)], 28)
    sc.crease(helix_in, 0.0034, 0.0026, pinch=0.25, direction=IN)                               # scapha groove inside the helix rim
    anti = spath([(0.0140, 0.5120), (0.0215, 0.5010), (0.0215, 0.4870), (0.0165, 0.4770)], 20)
    sc.draw(anti, 0.0026, 0.0018, direction=IN)                                                # antihelix
    sc.draw(spath([(0.0215, 0.5010), (0.0150, 0.5040), (0.0095, 0.5050)], 10), 0.0022, 0.0012, direction=IN)   # its lower crus
    sc.draw(Sd(0.0040, 0.4890), 0.0032, 0.0020, direction=(1, 0.3, 0))                         # tragus
    sc.draw(Sd(0.0125, 0.4760), 0.0030, 0.0014, direction=IN)                                  # antitragus
    sc.crease(spath([(0.0060, 0.4730), (0.0120, 0.4705), (0.0180, 0.4720)], 10), 0.0025, 0.0010, pinch=0.1, direction=IN)   # lobe set off from the cartilage
    sc.crease(spath([(0.0005, 0.5020), (-0.0005, 0.4880), (0.0020, 0.4720)], 12), 0.0030, 0.0010, pinch=0.1)   # groove in front of the ear
    m._proj_tol = 0.0013
    # nostrils, carved up into the nose from below
    sc.draw(sc.snap((0.0068, -0.1010, 0.4545)), 0.0036, 0.0030, direction=(-0.2, 0.35, 1.0))
    if upto < 6:
        return m

    # ---- 6. hair mass (thin cap; the locks are carved in the detail stage) -------------------
    head = m.v[:, 2] > 0.44
    h = np.zeros(m.n)
    h[head] = np.clip(hair_field(m.v[head]) / 0.008 + 0.5, 0, 1)
    h = h * h * (3 - 2 * h)
    m.attrs["hair"] = h
    m.v += (0.0008 * h)[:, None] * m.vertex_normals()
    m.touch()
    if upto < 7:
        return m

    # ---- 7. drapery: tunic + paludamentum with deep folds -------------------------------------
    drapery(m, sc)
    return m


def drapery(m, sc):
    """Folds are cut as V-shaped valleys of varying depth/width along catenary guide curves that
    hang from the left shoulder across the chest; the cloth between them is left as rounded ridges."""
    rng = np.random.default_rng(11)
    sc.symmetry = False
    m._proj_tol = 0.0028

    def fpath(pts, n=24):
        return sc.path([(x, 0, z) for x, z in pts], n, FRONT)

    def path3(pts, n=24):
        return sc.snap(ms.catmull_rom(pts, n))

    def fold(u, t0=0.0, t1=1.0, sag=0.0):
        S_ = (0.070 + 0.110 * u, 0.338 - 0.040 * u)
        M_ = (-0.030 + 0.105 * u, 0.292 - 0.135 * u - (0.020 + sag) * math.sin(u * math.pi))
        T_ = (-0.172 + 0.140 * u, 0.196 - 0.086 * u)
        ctrl = [S_, ((S_[0] + M_[0]) / 2 + 0.012, (S_[1] + M_[1]) / 2 - 0.004), M_, ((M_[0] + T_[0]) / 2 - 0.008, (M_[1] + T_[1]) / 2 - 0.010), T_]
        c = ms.catmull_rom([(x, 0, z) for x, z in ctrl], 60)
        c = c[int(t0 * 59):int(t1 * 59) + 1]
        return sc.project(c, FRONT)

    # a few broad swells first (groups of folds), then the valleys
    for u, r, h in ((0.16, 0.022, 0.0045), (0.50, 0.026, 0.0050), (0.83, 0.022, 0.0040)):
        sc.draw(fold(u), r, h)
    us = np.sort(np.clip(np.linspace(0.04, 0.97, 12) + rng.uniform(-0.028, 0.028, 12), 0.02, 0.985))
    for k, u in enumerate(us):
        t0 = 0.0 if k % 3 else rng.uniform(0.15, 0.45)              # some folds start below the shoulder (forks)
        t1 = 1.0 if (k + 1) % 3 else rng.uniform(0.50, 0.85)        # ... and some die out before the flank
        r = rng.uniform(0.0070, 0.0170)
        dep = rng.uniform(0.0030, 0.0100) * (1.0 if k % 2 else 0.7)
        u2 = u + (rng.uniform(-0.05, 0.05) if k % 4 == 1 else 0.0)  # a few folds run into their neighbours
        p = fold(u, t0, t1, sag=rng.uniform(-0.008, 0.012))
        if k % 4 == 1:
            q = fold(u2, t0, t1, sag=rng.uniform(-0.008, 0.012))
            w_ = np.linspace(0, 1, len(p))[:, None] ** 1.5
            p = sc.project(p * (1 - w_) + q * w_, FRONT)
        sc.crease(p, r, np.array([0.6, 1.0, 1.0, 0.8]) * dep, pinch=0.25)
        sc.crease(p, r * 0.35, dep * 0.25, pinch=0.3)                # sharpen the bottom of the valley
    edge = fpath([(0.046, 0.341), (-0.030, 0.300), (-0.110, 0.252), (-0.180, 0.212)], 40)
    sc.draw(edge - [0, 0, 0.008], 0.0090, 0.0040, fall="sphere")                         # rolled upper edge of the cloak
    sc.crease(edge - [0, 0, 0.0165], 0.0045, 0.0030, pinch=0.3)
    # round fibula pinning the cloak on the left shoulder
    fb = sc.project((0.096, 0, 0.3270), FRONT)
    sc.draw(fb, 0.0185, 0.0065, fall="plateau", direction=(0.15, -1, 0.25))
    ang = np.linspace(0, 2 * math.pi, 33)
    ring = fb + np.stack([0.0105 * np.cos(ang), 0 * ang - 0.004, 0.0105 * np.sin(ang)], 1)
    sc.crease(sc.project(ring, FRONT), 0.0022, 0.0013, pinch=0.0)
    sc.draw(sc.project(fb, FRONT), 0.0060, 0.0025, fall="sphere", direction=(0.15, -1, 0.25))
    # folds over the left shoulder, running front to back
    for i in range(6):
        x0 = 0.078 + 0.020 * i + rng.uniform(-0.004, 0.004)
        p = path3([(x0, -0.010, 0.360 - 0.014 * i), (x0 + 0.002, 0.025, 0.362 - 0.015 * i), (x0, 0.052, 0.350 - 0.015 * i)], 20)
        sc.crease(p, rng.uniform(0.007, 0.011), rng.uniform(0.0030, 0.0050), pinch=0.3)
    # tunic on the right chest: neckline band and soft folds radiating from the neck
    neckline = path3([(0.046, -0.032, 0.334), (0.010, -0.052, 0.316), (-0.025, -0.046, 0.320), (-0.055, -0.018, 0.336), (-0.066, 0.02, 0.350), (-0.05, 0.065, 0.357), (0.0, 0.092, 0.362),
                      (0.05, 0.065, 0.357), (0.064, 0.02, 0.352), (0.046, -0.032, 0.334)], 64)
    sc.draw(neckline, 0.0065, 0.0032, fall="sphere")
    sc.crease(neckline + [0, 0, 0.0068], 0.0035, 0.0020, pinch=0.2)
    sc.crease(neckline - [0, 0, 0.0075], 0.0035, 0.0012, pinch=0.1)
    for i, (x0, dep) in enumerate(((-0.020, 0.0030), (-0.048, 0.0045), (-0.078, 0.0038), (-0.108, 0.0050), (-0.140, 0.0040))):
        z1 = 0.352 + 0.60 * (x0 - 0.045)
        ztop = 0.312 + 0.20 * abs(x0 * 0.55 + 0.01)
        p = fpath([(x0 * 0.55 - 0.004, ztop), (x0 * 0.80, 0.5 * (ztop + z1) + 0.004), (x0 - 0.006, z1 + 0.016)], 20)
        sc.crease(p, 0.0105, np.array([0.5, 1.0, 0.9]) * dep, pinch=0.25)
        sc.crease(p, 0.0035, dep * 0.25, pinch=0.3)
    # right shoulder: sleeve folds running over the shoulder
    for i in range(3):
        x0 = -0.105 - 0.028 * i
        p = path3([(x0 + 0.01, -0.055, 0.315 - 0.014 * i), (x0, -0.01, 0.338 - 0.016 * i), (x0, 0.05, 0.335 - 0.017 * i)], 20)
        sc.crease(p, 0.010, 0.0035, pinch=0.25)
    sc.symmetry = True
    m._proj_tol = 0.0013


# ------------------------------------------------------------------------------- detail stage
def lock_paths(m, seed=3):
    """Short sickle-shaped locks combed away from the crown: forward onto the forehead, down the
    temples and down the nape. Returns a list of dict(path, width)."""
    rng = np.random.default_rng(seed)
    h = m.attrs["hair"]
    cand = np.nonzero(h > 0.6)[0]
    P = m.v[cand]
    crown = np.array([0.0, 0.050, 0.612])
    # dart throwing for evenly spread roots
    order = rng.permutation(len(P))
    tree = ms.cKDTree(P)
    taken = np.zeros(len(P), bool); roots = []
    for j in order:
        if taken[j]:
            continue
        roots.append(j)
        taken[tree.query_ball_point(P[j], 0.0100)] = True
    vn = m.vertex_normals()
    mt = m.tree()
    locks = []
    for j in roots:
        p = P[j].copy()
        side = 1.0 if rng.uniform() < 0.5 else -1.0
        if abs(p[0]) > 0.02:                       # sickles curl toward the face on both sides
            side = -np.sign(p[0]) * (1 if p[1] < 0.02 else -1)
        L = rng.uniform(0.036, 0.054)
        kappa = side * rng.uniform(16, 36)         # rad per metre
        pts = [p.copy()]
        step = 0.0015
        ang = -kappa * L * 0.5
        for k in range(int(L / step)):
            _, vi = mt.query(p)
            n = vn[vi]
            d = p - crown
            d = d - (d @ n) * n
            nd = np.linalg.norm(d)
            if nd < 1e-6:
                break
            d /= nd
            b = np.cross(n, d)
            dirn = math.cos(ang) * d + math.sin(ang) * b
            p = p + step * dirn
            _, vi = mt.query(p)
            p = p - ((p - m.v[vi]) @ vn[vi]) * vn[vi]
            pts.append(p.copy())
            ang += kappa * step
        if len(pts) > 6:
            locks.append(dict(path=np.array(pts), width=rng.uniform(0.0062, 0.0088), strands=int(rng.integers(4, 7)),
                              height=rng.uniform(0.0019, 0.0029)))
    return locks


def detail(m):
    t0 = time.time()
    h = m.attrs["hair"]
    m2 = ms.subdivide(m, mask=(h > 0.02) & (m.mean_edge() > 0))           # hair region -> ~0.5 mm
    m2._proj_tol = 0.0013
    locks = lock_paths(m2)
    v = m2.v
    lim = np.zeros(m2.n)
    hd = v[:, 2] > 0.43
    rag = ms.value_noise3(v[hd], 0.0065, seed=5)                              # ragged fringe: overhang varies lock to lock
    ctr = np.exp(-(v[hd, 0] / 0.028) ** 2) * (v[hd, 1] < -0.04)             # longer forelock in the middle of the forehead
    nape = np.clip((v[hd, 1] - 0.045) / 0.02, 0, 1)                          # hair lies longer on the nape
    lim[hd] = np.clip((hair_field(v[hd]) + 0.0075 + 0.0065 * rag + 0.0030 * ctr + 0.0070 * nape) / 0.0035, 0, 1)
    e = ((v[:, 1] - 0.016) / 0.023) ** 2 + ((v[:, 2] - 0.489) / 0.039) ** 2
    lim[(np.abs(v[:, 0]) > 0.057) & (e < 1)] = 0                             # never on the ears
    ms.hair_locks(m2, locks, height=0.0024, strands=5, groove=0.00060, mask=lim)
    hh = m2.attrs["hair"]
    ms.smooth(m2, iters=1, lam=0.25, mask=hh)                              # soften arrises slightly
    skin = 1.0 - 0.5 * hh
    ms.micro_texture(m2, amp=0.00013, scale=0.0013, mask=skin)
    print("detail: %d locks, %s, %.1fs" % (len(locks), m2, time.time() - t0))
    return m2


# ------------------------------------------------------------------------------- socle + tabula
def make_socle():
    prof = [(0.0, 0.0), (0.078, 0.0), (0.080, 0.002), (0.080, 0.012), (0.078, 0.014)]            # plinth
    # lower torus
    for a in np.linspace(-90, 90, 13):
        prof.append((0.068 + 0.010 * math.cos(math.radians(a)), 0.024 + 0.010 * math.sin(math.radians(a))))
    prof += [(0.066, 0.0345), (0.066, 0.037)]                                                   # fillet
    # scotia (concave)
    for a in np.linspace(0, 180, 15):
        prof.append((0.066 - 0.016 * math.sin(math.radians(a)) - 0.011 * (a / 180), 0.037 + 0.016 * (1 - math.cos(math.radians(a)))))
    prof += [(0.055, 0.0695), (0.057, 0.0705)]                                                   # fillet
    for a in np.linspace(-90, 90, 11):                                                           # upper torus
        prof.append((0.057 + 0.0065 * math.cos(math.radians(a)), 0.0775 + 0.0065 * math.sin(math.radians(a))))
    prof += [(0.054, 0.0845), (0.050, 0.086), (0.046, 0.100), (0.044, 0.122), (0.0, 0.122)]      # neck into the bust
    s = ms.lathe(prof, segs=128)
    s.v[:, :2] *= 1.22
    s.v[:, 1] += 0.030
    return s


def make_tabula(text="C·IVLIVS·CAESAR"):
    from PIL import Image, ImageDraw, ImageFont
    w, hgt, res = 0.168, 0.036, 0.00024
    nx, nz = int(w / res), int(hgt / res)
    font_path = "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"
    cap_px = int(0.0112 / res)
    font = ImageFont.truetype(font_path, int(cap_px / 0.66))
    img = Image.new("L", (nx, nz), 0)
    dr = ImageDraw.Draw(img)
    # letter-spaced capitals, centred
    gap = int(0.0008 / res)
    widths = [dr.textlength(ch, font=font) for ch in text]
    total = sum(widths) + gap * (len(text) - 1)
    x = (nx - total) / 2
    bb = dr.textbbox((0, 0), "IVLCAESR", font=font)
    y = (nz - (bb[3] + bb[1])) / 2
    for ch, cw in zip(text, widths):
        if ch == "·":
            r = cap_px * 0.09; cx_ = x + cw / 2; cy_ = nz / 2
            dr.polygon([(cx_, cy_ - 1.6 * r), (cx_ + 1.4 * r, cy_ + 1.0 * r), (cx_ - 1.4 * r, cy_ + 1.0 * r)], fill=255)   # triangular interpunct
        else:
            dr.text((x, y), ch, font=font, fill=255)
        x += cw + gap
    ins = np.array(img) > 127
    dist = ndimage.distance_transform_edt(ins) * res
    H = np.minimum(dist * 1.0, 0.0016)                        # 45 degree V-cut, max 1.6 mm deep
    # moulded frame: raised border (negative = proud of the field)
    X_, Z_ = np.meshgrid(np.arange(nx) * res, np.arange(nz) * res)
    edge = np.minimum(np.minimum(X_, w - X_), np.minimum(Z_, hgt - Z_))
    frame = np.clip((0.0045 - edge) / 0.0012, 0, 1) * 0.0018 - np.clip((0.0012 - edge) / 0.0012, 0, 1) * 0.0018
    H = H - frame + 0.0018
    print('tabula text width %.1f mm of %.1f' % (total * res * 1000, w * 1000))
    H = ndimage.gaussian_filter(H, 0.5)
    z0 = 0.086
    t = ms.heightfield_box(H, -w / 2, w / 2, z0, z0 + hgt, -0.052, 0.035)
    return t


# ------------------------------------------------------------------------------- export
def export(portrait, socle, tabula):
    out = os.path.join(HERE, "bust_b.tmp.glb")
    parts = [dict(name="bust_portrait", mesh=portrait, material="marble_carrara", color=(0.93, 0.92, 0.89), roughness=0.45),
             dict(name="bust_socle", mesh=socle, material="marble_carrara_base", color=(0.80, 0.79, 0.77), roughness=0.35),
             dict(name="bust_tabula", mesh=tabula, material="marble_carrara_base", color=(0.80, 0.79, 0.77), roughness=0.35)]
    ms.export_glb(parts, out)
    allv = np.vstack([p["mesh"].v for p in parts])
    lo, hi = allv.min(0), allv.max(0)
    man = dict(name="bust_b", title="Portrait bust of Julius Caesar (Tusculum/Chiaramonti type), marble", units="m", up="Z",
               files=["bust_b.glb"], bbox_mm=[[round(float(a) * 1000, 1) for a in lo], [round(float(a) * 1000, 1) for a in hi]],
               facing="-Y", origin="centre of the socle base, z=0 at its underside",
               parts=[dict(node="bust_portrait", group="bust", material="marble_carrara", triangles=int(len(portrait.f)),
                           watertight=bool(portrait.is_watertight()),
                           note="head, neck, draped chest: one watertight sculpted surface (setpiece.meshsculpt)"),
                      dict(node="bust_socle", group="bust", material="marble_carrara_base", triangles=int(len(socle.f)),
                           watertight=bool(socle.is_watertight()), note="turned socle: plinth, torus, scotia, torus"),
                      dict(node="bust_tabula", group="bust", material="marble_carrara_base", triangles=int(len(tabula.f)),
                           watertight=bool(tabula.is_watertight()), note="name tablet, V-cut inscription C·IVLIVS·CAESAR")],
               explode_hints={"bust_portrait": [0, 0, 0.12], "bust_tabula": [0, -0.08, 0], "bust_socle": [0, 0, -0.06]},
               third_party=[dict(name="MediaPipe canonical face model (canonical_face_model.obj)",
                                 license="Apache-2.0", source="https://github.com/google-ai-edge/mediapipe (mediapipe/modules/face_geometry/data)",
                                 use="468-vertex neutral face used only as the anatomical starting surface of the face region; "
                                     "cranium, ears, neck, bust and all sculpting are original")],
               generator="models/bust_b/sculpt_bust.py + setpiece/meshsculpt.py")
    json.dump(man, open(os.path.join(HERE, "manifest.tmp.json"), "w"), indent=1)
    return out


if __name__ == "__main__":
    stage = sys.argv[1] if len(sys.argv) > 1 else "final"
    tag = sys.argv[2] if len(sys.argv) > 2 else "01"
    t0 = time.time()
    if stage == "base":
        m = build_base()
        shots(m, "progress_00_head.png")
        shots(m, "progress_00_bust.png", head=False, size=600, extra=("back",))
    elif stage == "sculpt":
        upto = int(sys.argv[3]) if len(sys.argv) > 3 else 99
        m, lm, cv = load_base()
        m = refine(m)
        print("refined", m, "%.1fs" % (time.time() - t0))
        sculpt(m, lm, cv, upto)
        print("sculpted %.1fs" % (time.time() - t0), "watertight", m.is_watertight())
        if "face" not in sys.argv:
            shots(m, "progress_%s.png" % tag)
        shots(m, "progress_%s_face.png" % tag, box=FACE_BOX, views=("front", "34", "profile"), size=800)
        if upto >= 99:
            np.savez(os.path.join(CACHE, "sculpt.npz"), v=m.v, f=m.f, hair=m.attrs.get("hair", np.zeros(m.n)))
        if "ear" in sys.argv:
            shots(m, "progress_%s_ear.png" % tag, box=((0.05, -0.03, 0.44), (0.1, 0.06, 0.54)), views=("profile", "34_back", "front"), size=600)
        if "bust" in sys.argv:
            shots(m, "progress_%s_bust.png" % tag, head=False, size=700)
    elif stage == "promote":
        pairs = [("bust_b.tmp.glb", "bust_b.glb"), ("manifest.tmp.json", "manifest.json")] + \
                [("preview_%s.tmp.png" % v, "preview_%s.png" % v) for v in ("front", "34", "profile", "back")]
        for src, dst in pairs:
            if os.path.exists(os.path.join(HERE, src)):
                os.replace(os.path.join(HERE, src), os.path.join(HERE, dst))
    elif stage == "detail":
        d = np.load(os.path.join(CACHE, "sculpt.npz"))
        m = ms.Mesh(d["v"], d["f"], {"hair": d["hair"]})
        m = detail(m)
        shots(m, "progress_%s.png" % tag)
        shots(m, "progress_%s_hair.png" % tag, box=((-0.09, -0.11, 0.50), (0.09, 0.12, 0.63)), views=("front", "34", "top"), size=800)
    elif stage == "final":
        if not os.path.exists(os.path.join(CACHE, "base.npz")) or "rebuild" in sys.argv:
            build_base()
        m, lm, cv = load_base()
        m = refine(m)
        sculpt(m, lm, cv)
        m = detail(m)
        ms.twist(m, angle=-0.105, z0=0.335, z1=0.415, pivot=(0.0, 0.03), tilt=0.018)     # slight turn of the head to his right
        print("portrait", m, "watertight", m.is_watertight(), "%.1fs" % (time.time() - t0))
        socle, tab = make_socle(), make_tabula()
        for part in (m, socle, tab):                      # the socle's axis is the model origin
            part.v[:, 1] -= 0.030
            part.touch()
        print("socle", socle, socle.is_watertight(), "tabula", tab, tab.is_watertight())
        export(m, socle, tab)
        cols = [(0.88, 0.87, 0.84), (0.74, 0.73, 0.71), (0.74, 0.73, 0.71)]
        for name, view in (("preview_front", "front"), ("preview_34", "34"), ("preview_profile", "profile"), ("preview_back", "back")):
            ms.render([m, socle, tab], view, size=1000, colors=cols).save(os.path.join(HERE, name + ".tmp.png"))
        shots(m, "progress_%s.png" % tag)
        print("done %.1fs" % (time.time() - t0))
