#!/usr/bin/env python3
"""Roman marble portrait bust of Julius Caesar, sculpted with setpiece.sculpt (signed distance fields).

usage:  python3 sculpt_bust.py head [NN]     quick head study  -> progress_NN.png
        python3 sculpt_bust.py bust [NN]     whole bust, medium resolution preview
        python3 sculpt_bust.py final         full resolution: bust_a.glb, manifest.json, preview_*.png

Coordinates: Z up, face looks toward -Y, metres, life size. Socle base centred on the origin.
Head-local frame (functions below marked "head coords"): origin on the eye line at the head centre;
chin z=-0.12, crown z=+0.12, glabella y=-0.10, occiput y=+0.11.
"""
import sys, os, json, time
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
from setpiece import sculpt as S

HERE = os.path.dirname(os.path.abspath(__file__))
F = np.float32

# ------------------------------------------------------------------ placement parameters
HEAD_C = np.array([0.0, -0.022, 0.500])      # world position of the head-local origin
HEAD_TURN = 7.0                              # degrees about Z (head turned slightly to its left)
HEAD_TILT = 2.0                              # degrees about X (positive = chin slightly down)


def _Rh():
    return S._rotmat(HEAD_TURN, 'z') @ S._rotmat(HEAD_TILT, 'x')


def H(p):
    """head coords -> world."""
    return np.asarray(p, float) @ _Rh().T + HEAD_C


def mx(pts):
    return [(-x, y, z) for x, y, z in pts]


EYE_OPEN = (.0078, .0052)                    # upper / lower lid margin height from the canthus line

# ------------------------------------------------------------------ HEAD (head coords)
SKULL_C = np.array([0, 0.009, 0.036])
# hairline: height of the hair edge (z) against azimuth from the face direction (deg, 0 = front, 180 = nape)
HAIRLINE = np.array([(0, .076), (14, .079), (27, .088), (40, .101), (50, .098), (60, .074), (70, .044), (78, .018),
                     (84, .010), (92, .024), (104, .022), (116, -.012), (130, -.045), (150, -.062), (180, -.066)])


def hair_layer(p):
    """Thin cap of carved locks radiating from the crown, combed forward onto the forehead."""
    q = p - SKULL_C.astype(F)
    r = S._len(q)
    qn = q / np.maximum(r, 1e-6)[:, None]
    ax = np.array([0, 0.45, 0.89]); ax /= np.linalg.norm(ax)
    e1 = np.array([0, -1.0, 0]) - ax * (-ax[1]); e1 /= np.linalg.norm(e1)
    e2 = np.cross(ax, e1)
    th = np.arccos(np.clip(qn @ ax.astype(F), -1, 1))
    ph = np.arctan2(qn @ e2.astype(F), qn @ e1.astype(F))
    R, Ln, Wd = 0.094, 0.0215, 0.0100
    u = th * R + 0.004 * np.sin(ph * 5) + 0.007 * S._vnoise(p, 38.0, 2.2) + 0.007 * S._vnoise(p, 17.0, 9.4)     # break the rows up: no fish scales
    ph = ph + 0.10 * S._vnoise(p, 30.0, 6.1)
    ui = np.floor(u / Ln)
    n = np.maximum(4, np.round(2 * np.pi * R * np.sin(np.clip((ui + 0.5) * Ln / R, 0, np.pi * 0.62)) / Wd))
    v = ph / (2 * np.pi) * n * Wd
    h = S.locks(u, v, Ln, Wd, curl=0.8, strands=3, strand_depth=0.40, seed=3, vperiod=n, tip=0.45)
    az = np.degrees(np.arctan2(np.abs(p[:, 0]), -(p[:, 1] - 0.009)))
    zh = np.interp(az, HAIRLINE[:, 0], HAIRLINE[:, 1]).astype(F)
    m = S.smoothstep(-0.003, 0.006, p[:, 2] - zh + (h - 0.55) * 0.003)
    thin = 0.62 + 0.38 * S.smoothstep(0.0, 0.07, np.abs(p[:, 0]) + np.maximum(0, p[:, 1]) * 1.2)   # thinner on top
    return (m * thin * (0.0006 + 0.0036 * h ** 0.8)).astype(F)


def build_ear():
    """Right ear (+x side) in head coords. Local ear frame: (out, back, up)."""
    def E(pts, out=0.0):
        return [(out + (p[2] if len(p) > 2 else 0), p[0], p[1]) for p in pts]
    plate = S.ellipsoid((0.0035, 0.0155, 0.031), (0.0005, 0.0135, 0.004))
    helix = S.tube(E([(0.007, 0.004), (0.002, 0.014), (0.004, 0.027), (0.013, 0.0345), (0.023, 0.030), (0.029, 0.016),
                      (0.0285, 0.000), (0.024, -0.012), (0.017, -0.021)], 0.0032),
                   [0.0022, 0.0028, 0.0031, 0.0032, 0.0032, 0.0031, 0.0029, 0.0026, 0.0024], n=28)
    anti = S.tube(E([(0.012, -0.012), (0.019, -0.004), (0.0205, 0.008), (0.017, 0.018), (0.009, 0.023)], 0.0028),
                  [0.0026, 0.003, 0.003, 0.0027, 0.0022], n=14)
    anti2 = S.tube(E([(0.0195, 0.010), (0.021, 0.019), (0.019, 0.026)], 0.0026), [0.0026, 0.0024, 0.002], n=6)
    lobe = S.ellipsoid((0.0038, 0.0075, 0.009), (0.002, 0.0105, -0.0265))
    tragus = S.ellipsoid((0.0035, 0.0035, 0.005), (0.0035, 0.0025, -0.003))
    antitr = S.ellipsoid((0.003, 0.0035, 0.003), (0.003, 0.0115, -0.0145))
    ear = S.union(plate, helix, anti, anti2, k=0.003).union(lobe, 0.005).union(tragus, 0.003).union(antitr, 0.003)
    ear = ear.cut(S.ellipsoid((0.0065, 0.0065, 0.0085), (0.006, 0.0105, -0.001)), 0.003)       # concha
    ear = ear.cut(S.ellipsoid((0.004, 0.004, 0.0045), (0.003, 0.007, -0.002)), 0.002)          # canal
    ear = ear.cut(S.tube(E([(0.010, 0.027), (0.018, 0.024), (0.0245, 0.012), (0.024, -0.002)], 0.0065),
                         0.0022, n=10), 0.002)                                                 # scapha
    ear = ear.cut(S.ellipsoid((0.004, 0.0045, 0.004), (0.0055, 0.0125, 0.0195)), 0.002)        # triangular fossa
    ear = ear.scale(1.0).rotate(-16, 'z').rotate(-14, 'x').rotate(8, 'y').translate((0.0680, 0.004, -0.013))
    return ear.bounded((0.074, 0.018, -0.010), 0.045)


def build_head(detail=True):
    """Whole head in head coords (symmetric half built at +x and mirrored)."""
    # ---- 1. masses
    cran = S.ellipsoid((.0800, .101, .086), SKULL_C).unbounded()
    face = S.ellipsoid((.0605, .093, .066), (0, -.006, -.034)).unbounded()
    s = cran.union(face, k=.022)
    s = s.union(S.ellipsoid((.058, .054, .054), (0, -.041, .046)).unbounded(), k=.02)     # high, upright forehead
    s = s.union(S.ellipsoid((.028, .040, .014), (0, -.052, -.103)), k=.012)               # floor of the mouth
    jaw = S.tube([(-.012, -.092, -.106), (.0, -.093, -.106), (.012, -.091, -.106), (.027, -.069, -.099),
                  (.037, -.024, -.079), (.050, -.006, -.040)], [.012, .012, .0115, .010, .010, .009], n=20).mirror_x()
    s = s.union(jaw, k=.018)
    chin = S.ellipsoid((.0114, .0145, .0165), (0, -.0945, -.1035))
    s = s.union(chin, k=.010)
    muzzle = S.ellipsoid((.029, .031, .025), (0, -.0690, -.068))
    s = s.union(muzzle, k=.014)
    s = s.union(S.ellipsoid((.019, .030, .026), (.026, -.052, -.074)).mirror_x(), k=.014)       # buccal mass beside the mouth
    s = s.union(S.ellipsoid((.010, .020, .028), (.0455, -.022, -.056)).mirror_x(), k=.014)       # masseter / parotid
    # ---- 2. planes of the face
    P = []
    P.append(S.bump((.050, -.072, -.022), .029, .0036))                       # cheekbone
    P.append(S.bump_curve([(.054, -.062, -.018), (.069, -.010, -.012)], .021, .0013))   # zygomatic arch
    P.append(S.bump((.046, -.064, -.058), .041, -.0042))                      # hollow cheek
    P.append(S.bump((.066, -.040, .030), .026, -.0025))                       # temple fossa
    P.append(S.bump((.030, -.085, .058), .030, .0020))                        # frontal eminence
    P.append(S.bump((.000, -.055, -.112), .030, .0015))                       # slack skin under the jaw
    P.append(S.bump((.040, -.045, -.100), .018, -.0015))
    P.append(S.bump((.029, -.064, -.098), .017, .0024))                       # soft jowl beside the chin                      # under-jaw hollow beside it
    s = s.inflate(S.fsum(P).mirror_x())
    brow = S.tube([(-.008, -.0925, .016), (.008, -.0925, .016), (.024, -.0925, .0200), (.040, -.0850, .0198),
                   (.0505, -.0710, .0145), (.0545, -.0625, .0075)], [.0085, .0085, .0078, .0064, .0046, .003], n=20).mirror_x()
    s = s.union(brow, k=.017)
    # ---- nose: grows from the brow
    nose = S.tube([(0, -.090, .016), (0, -.0945, .005), (0, -.1085, -.010), (0, -.1195, -.025), (0, -.1262, -.0375)],
                  [.0085, .0068, .0060, .0064, .0070], n=16)
    nbody = S.tube([(0, -.086, .008), (0, -.094, -.012), (0, -.1035, -.030), (0, -.107, -.042)],
                   [.0105, .0115, .013, .013], n=12)
    tip = S.ellipsoid((.0064, .0086, .0064), (0, -.1255, -.0400))
    ala = S.ellipsoid((.0063, .0095, .0066), (.0110, -.1085, -.0432)).mirror_x()
    colu = S.capsule((0, -.1255, -.0450), (0, -.1010, -.0490), .0033, .004)
    nz = S.union(nose, nbody, k=.008).union(tip, .005).union(ala, .009).union(colu, .003)
    nz = nz.cut(S.ellipsoid((.0040, .0068, .0048), (.0068, -.1140, -.0510)).mirror_x(), .0015)
    s = s.union(nz.bounded((0, -.105, -.015), .05), k=.007)
    # ---- eye sockets, eyeballs, lids
    s = s.cut(S.ellipsoid((.0172, .017, .0125), (.0315, -.0905, -.0020)).mirror_x(), k=.011)
    EC = np.array([.0315, -.0670, .0])
    ball = S.sphere(.0125, EC)
    lid = S.ellipsoid((.0158, .0140, .0136), EC)
    inner, outer = EC + (-.0140, -.0065, -.0012), EC + (.0132, -.0077, .0014)      # canthi, on the lid surface
    um, lm = EC + (-.001, -.0139, EYE_OPEN[0]), EC + (.0, -.0139, -EYE_OPEN[1])
    hd = outer - inner
    nu = np.cross(hd, um - inner); nu /= np.linalg.norm(nu); nu *= np.sign(nu[2])
    nl = np.cross(hd, lm - inner); nl /= np.linalg.norm(nl); nl *= np.sign(nl[2])
    upper = lid.intersect(S.plane(-nu, -float(nu @ inner)), 0.0005)
    lower = lid.intersect(S.plane(nl, float(nl @ inner)), 0.0014)
    lids = upper.union(lower, .0004).intersect(S.plane((1, 0, 0), outer[0] + .0022), .002)       # no lids beyond the canthus
    eye = ball.union(lids, .0004).rotate(8, 'z', EC).bounded(EC, .02).mirror_x()
    s = s.union(eye, k=.0038)
    fold = S.tube([(.0165, -.0805, .0098), (.0300, -.0858, .0150), (.0435, -.0805, .0128), (.0505, -.0705, .0066)],
                  [.0024, .0034, .0036, .0018], n=14).mirror_x()                     # orbital skin fold over the lid
    s = s.union(fold, k=.0055)
    # ---- mouth
    ulip = S.tube([(-.010, -.0991, -.0690), (0, -.0999, -.0694), (.010, -.0991, -.0690), (.020, -.0940, -.0700),
                   (.0278, -.0870, -.0718)], [.0026, .0026, .0026, .0021, .0010], n=16)
    llip = S.tube([(-.009, -.0983, -.0748), (0, -.0989, -.0751), (.009, -.0983, -.0748), (.019, -.0935, -.0742),
                   (.0268, -.0868, -.0729)], [.0043, .0043, .0041, .0029, .0010], n=16)
    s = s.union(ulip.mirror_x(), .004).union(llip.mirror_x(), .004)
    G = []
    G.append(S.groove([(-.012, -.105, -.0713), (0, -.1055, -.0716), (.011, -.105, -.0713), (.021, -.099, -.0716),
                       (.0285, -.0905, -.0730), (.0315, -.0868, -.0752)], .0014, .0019, 'v', on=s))      # mouth slit
    G.append(S.bump((.0305, -.0860, -.0738), .006, .0012))                                               # corner pits
    G.append(S.groove([(-.012, -.0965, -.0868), (0, -.0958, -.0872), (.012, -.0965, -.0868), (.020, -.094, -.084)],
                      .006, .0022, 'u', on=s))                                                           # labiomental
    G.append(S.groove([(0, -.1005, -.0515), (0, -.1045, -.0655)], .0046, .0010, 'u', on=s))              # philtrum
    G.append(S.groove([(.0165, -.104, -.034), (.0245, -.097, -.048), (.0315, -.090, -.062), (.0345, -.084, -.077)],
                      .0075, (.0017, .0009), 'u', on=s))                                                 # nasolabial: soft roll
    G.append(S.groove([(.0175, -.104, -.036), (.0250, -.097, -.049), (.0315, -.090, -.062), (.0340, -.085, -.074)],
                      .0013, (.0008, .0004), 'v', on=s))                                                 # ... with a fine inner crease
    G.append(S.groove([(.031, -.088, -.076), (.032, -.085, -.086), (.0295, -.083, -.096)], .0060, .0008, 'u', on=s))
    G.append(S.groove([(.0085, -.117, -.0325), (.0155, -.110, -.0335), (.0185, -.103, -.041), (.0175, -.0995, -.0475)],
                      .0024, .0009, 'u', on=s))                                                          # alar crease
    G.append(S.groove([(.017, -.079, -.0045), (.026, -.084, -.0135), (.040, -.081, -.0165), (.050, -.072, -.012)],
                      .0055, .0011, 'u', on=s))                                                          # tear trough / bag
    G.append(S.bump((.031, -.083, -.0115), .011, -.0015))                                                 # (negative carve = slight bag)
    if detail:
        for z0, w, dp, bow in ((.035, .037, .0011, .0022), (.047, .041, .0012, .0012), (.059, .033, .0009, -.0008)):   # forehead creases
            G.append(S.groove([(-.006, -.09, z0 - .0012), (.008, -.09, z0 - .0008), (w * .5, -.09, z0 + bow),
                               (w * .8, -.085, z0 + bow * .6), (w, -.08, z0 - .0012)], .0030, dp, 'u', on=s))
            G.append(S.groove([(-.006, -.09, z0 - .0012), (.008, -.09, z0 - .0008), (w * .5, -.09, z0 + bow),
                               (w * .8, -.085, z0 + bow * .6), (w, -.08, z0 - .0012)], .0011, .0006, 'v', on=s))
            G.append(S.bump_curve([(-.004, -.09, z0 + .0055), (w * .45, -.09, z0 + .0062 + bow), (w * .85, -.084, z0 + .005)],
                                  .0045, -.0005, on=s))                                  # soft roll of skin between the creases
        G.append(S.groove([(.0050, -.10, .012), (.0068, -.10, .021), (.0105, -.09, .031)], .0044, .0008, 'u', on=s))  # frown
        for dz in (.007, .001, -.006):                                                                   # crow's feet
            G.append(S.groove([(.0520, -.067, .001 + dz * .45), (.0570, -.062, .001 + dz * .9), (.0630, -.054, .001 + dz * 1.5)],
                              .0017, .0008, 'v', on=s))
    if detail:
        G.append(S.groove([(.0185, -.079, .0064), (.0310, -.083, .0112), (.0450, -.075, .0088)], .0013, .0009, 'v', on=s))   # upper-lid fold
        G.append(S.groove([(.0195, -.079, -.0068), (.0310, -.083, -.0090), (.0440, -.077, -.0066)], .0013, .0006, 'v', on=s))  # lower-lid crease

        def lip_lines(p):                    # fine vertical lines on the lips
            m = np.clip(1 - ((p[:, 2] + .0722) / .0048) ** 2, 0, 1) * S.smoothstep(-.084, -.092, p[:, 1]) * S.smoothstep(.026, .018, p[:, 0])
            return (m * .00010 * (.5 + .5 * np.sin(2 * np.pi * p[:, 0] / .0023 + 2.5 * S._vnoise(p, 70.0, 3.3)))).astype(F)
        G.append(S.field(lip_lines, ((0, -.095, -.072), .035)))
    s = s.carve(S.fsum(G).mirror_x())
    s = s.inflate(S.fsum([S.bump_curve([(.024, -.094, -.040), (.038, -.084, -.058), (.042, -.076, -.074)], .014, .0016),
                          S.bump((.040, -.082, .010), .009, .0016)]).mirror_x())    # cheek fold bulge, hooded lid
    # ---- hair, ears
    s = s.inflate(S.field(hair_layer))
    s = s.union(S.ellipsoid((.0078, .0115, .024), (.0700, .0170, -.012)).rotate(-14, 'x', (.0700, .0170, -.012)).mirror_x(), k=.006)   # flesh behind the ear
    s = s.union(S.ellipsoid((.0085, .011, .013), (.0600, .0120, -.041)).mirror_x(), k=.007)                    # lobe joins the jaw / mastoid
    s = s.union(build_ear().mirror_x(), k=.005)
    if detail:                                   # break the perfect symmetry a little: a real face, a real carving
        base = s

        def asym(p):
            q = p.copy()
            w = np.clip(1 - ((p[:, 1] + .09) ** 2 + (p[:, 2] + .07) ** 2) / .06 ** 2, 0, 1) ** 2
            wb = np.clip(1 - ((p[:, 1] + .09) ** 2 + (p[:, 2] - .012) ** 2) / .05 ** 2, 0, 1) ** 2
            q[:, 2] += .028 * p[:, 0] * w - .022 * p[:, 0] * wb + .0015 * S._vnoise(p, 12.0, 5.5)
            q[:, 0] += .0015 * S._vnoise(p, 11.0, 1.7) + .0006
            q[:, 1] += .0012 * S._vnoise(p, 14.0, 3.3)
            return base(q)
        s = S.SDF(asym)
    return s


# ------------------------------------------------------------------ NECK, CHEST, DRAPERY (world)
FIB = np.array([.138, -.022, .298])          # brooch on the left shoulder: cloak folds radiate from here


def below(fn, zmax):
    """Evaluate a layer only for points with z < zmax (it is zero above): saves time on the head."""
    def f(p):
        m = p[:, 2] < zmax
        out = np.zeros(len(p), F)
        if m.any():
            out[m] = fn(p[m])
        return out
    return f


def cloak_layer(p):
    """Paludamentum: a heavy sheet over the left (+x) shoulder and diagonally across the chest, with pleats
    radiating from the shoulder brooch (rounded crests, sharp V valleys); behind the shoulder it hangs straight."""
    dx, dz = p[:, 0] - F(FIB[0]), p[:, 2] - F(FIB[2])
    rho = np.sqrt(dx * dx + dz * dz + (p[:, 1] - F(FIB[1])) ** 2 * 0.3) + 1e-4
    al = np.degrees(np.arctan2(-dz, -dx))                       # 0 = toward the right shoulder, 90 = straight down
    back0 = S.smoothstep(.02, .07, p[:, 1])
    back = back0 * S.smoothstep(-.03, .05, p[:, 0])
    sag = 16 * np.sin(np.clip(rho / .30, 0, 1) * np.pi)          # catenary: folds swing down across the chest
    a2 = al - sag * S.smoothstep(-100, -40, al) * (1 - back)
    edge = 9.0 + 7 * back
    tw = np.degrees(.010 / np.maximum(rho, .02))                 # hem transition ~6 mm wide everywhere
    m = np.maximum(S.smoothstep(0, tw, a2 - edge), S.smoothstep(0, 4, -150 - al))
    m = np.maximum(m, S.smoothstep(-.012, .0, dx) * S.smoothstep(-.035, -.02, dz))      # shoulder cap
    m = m * (1 - S.smoothstep(-.01, .07, p[:, 1]) * S.smoothstep(.03, -.04, p[:, 0]))   # thins out round the right flank
    n1 = S._vnoise(p, 14.0, 3.1)
    n2 = S._vnoise(p, 22.0, 8.7)
    w = (a2 - edge) / (10.5 + 2.5 * n1 + 8 * S.smoothstep(55, 110, a2)) + .14 * n2
    t = w - np.floor(w)
    crest = np.abs(np.sin(np.pi * t)) ** 0.55 * (0.75 + 0.25 * np.sin(2 * np.pi * (t - .2)))
    wb = np.degrees(np.arctan2(p[:, 1] - .02, p[:, 0])) / 8.5 + .2 * n2      # vertical folds: azimuth round the torso
    crest_b = np.abs(np.sin(np.pi * wb)) ** 0.7
    amp = (.0085 * S.smoothstep(.042, .125, rho)) * (0.85 + 0.25 * n1)      # no pleats thinner than the grid near the brooch
    roll = .0030 * np.exp(-((a2 - edge - 4.5) / 3.5) ** 2) * S.smoothstep(.03, .08, rho) * (1 - back)   # rolled upper hem
    return (m * (.0040 + amp * ((1 - back) * crest + back * .45 * crest_b) + roll)).astype(F)


def build_body(head, detail=True):
    neck = S.capsule((0, 0.010, 0.455), (0, 0.030, 0.295), 0.0450, 0.058).unbounded()
    torso = S.ellipsoid((.163, .098, .100), (0, .022, .240)).unbounded()
    sh = S.ellipsoid((.060, .066, .046), (.140, .029, .263)).unbounded().mirror_x()
    trap = S.tube([(.032, .050, .376), (.085, .046, .330), (.150, .035, .294)], [.017, .019, .024], n=8).unbounded().mirror_x()
    body = torso.union(sh, .04).union(trap, .03)
    s = body.union(neck, .028)
    mast = H((.057, .030, -.048)); mastL = H((-.057, .030, -.048))
    for m, sx in ((mast, 1), (mastL, -1)):
        scm = S.tube([m, (sx * .041, -.002, .374), (sx * .014, -.030, .308)], [.008, .0098, .0068], n=10)
        s = s.union(scm, .011)
    s = s.union(S.ellipsoid((.008, .009, .013), (0, -.0290, .353)), .016)                # Adam's apple
    s = s.carve(S.bump((0, -.039, .306), .017, .006))                                    # suprasternal notch
    s = s.union(S.tube([(.016, -.046, .303), (.075, -.039, .309), (.145, -.006, .309)], [.007, .0065, .008], n=8).mirror_x(), .012)
    s = s.union(S.capsule(H((0, -.042, -.104)), (0, -.020, .374), .011, .009), .022)      # slack throat under the chin
    s = s.union(head, .016)
    G = []
    for z0, dp, wd in ((.370, .0008, .028), (.351, .0011, .036)):   # Venus rings
        G.append(S.groove([(-wd, -.005, z0 + .011), (-wd * .6, -.035, z0 + .003), (0, -.045, z0 - .002), (wd * .6, -.035, z0 + .003),
                           (wd, -.005, z0 + .011)], .0034, dp, 'u', on=s))
    s = s.carve(S.fsum(G))
    for sx in (1, -1):                                                                   # platysmal bands under the chin
        s = s.inflate(S.bump_curve([H((sx * .011, -.070, -.116)), (sx * .013, -.047, .365), (sx * .012, -.044, .332)],
                                   .009, .0016, taper=True, on=s))
    # ---- drapery: tunic with neckline roll, then the cloak (paludamentum) over the left (+x) shoulder
    base = s
    cloth = body.offset(0.004)
    neckhole = S.capsule((0, -.004, 0.42), (0, .022, 0.290), 0.060, 0.067).unbounded()
    tunic = cloth.cut(neckhole, .006)
    s = s.union(tunic, .004)
    roll = S.tube(S.on_surface(tunic, [(0, -.076, .277), (.043, -.062, .291), (.071, -.02, .309), (.067, .05, .323),
                                       (0, .090, .327), (-.067, .05, .323), (-.071, -.02, .309), (-.043, -.062, .291),
                                       (0, -.076, .277)], n=40, offset=.0005), .0042, resample=False)
    s = s.union(roll, .006)
    folds = []
    # hanging V folds of the tunic between the shoulders
    for i, (zc, w, r) in enumerate(((.261, .066, .0045), (.245, .085, .0055), (.227, .098, .006))):
        pts = [(-w - .035, -.02, zc + .05), (-w * .55, -.07, zc + .018), (0.004 * i, -.09, zc), (w * .5, -.07, zc + .016), (w + .02, -.03, zc + .045)]
        P = S.on_surface(tunic, pts, n=24, offset=-.002)
        folds.append(S.tube(P, r * (0.35 + 0.65 * np.sin(np.linspace(0, np.pi, len(P)))), resample=False))
    for f in folds:
        s = s.union(f, .009)
    RS = np.array([-.150, -.010, .300])

    NS = np.array([-.058, .0, .327])

    def tunic_layer(p):                      # a few broad soft folds fanning from the neck over the right shoulder
        dx, dz = -(p[:, 0] - F(NS[0])), p[:, 2] - F(NS[2])
        rho = np.sqrt(dx * dx + dz * dz) + 1e-4
        be = np.degrees(np.arctan2(dz, dx)) - 55 * p[:, 1]
        n1 = S._vnoise(p, 12.0, 1.3)
        cr = np.abs(np.sin(np.pi * (be / 24 + .35 * n1))) ** 0.9
        m = S.smoothstep(-.02, -.065, p[:, 0]) * S.smoothstep(.0, .012, neckhole(p)) * S.smoothstep(.346, .326, p[:, 2])
        return (m * .0022 * S.smoothstep(.02, .08, rho) * cr).astype(F)
    s = s.inflate(S.field(below(tunic_layer, .35)))
    s = s.inflate(S.field(below(cloak_layer, .40)))
    fp = S.project(s, np.array([FIB + (-.004, -.030, .012)]))[0]                         # round fibula lying on the cloth
    fn_ = S.gradient(s, fp[None])[0].astype(float); fn_ /= np.linalg.norm(fn_)
    axis = np.cross([0, 0, 1.0], fn_); ang = np.degrees(np.arccos(np.clip(fn_[2], -1, 1)))
    disc = S.ellipsoid((.017, .017, .006)).union(S.sphere(.0055, (0, 0, .005)), .003).cut(S.torus(.0102, .002, (0, 0, .0053)), .001)
    s = s.union(disc.rotate(ang, axis).translate(fp + fn_ * .002), .003)
    # ---- classical termination: hollowed back with a central strut
    s = s.cut(S.ellipsoid((.134, .102, .086), (0, .152, .204)).unbounded(), .012)
    s = s.union(S.rbox((.034, .028, .085), .010, (0, .046, .190)).unbounded(), .012)
    s = s.intersect(S.plane((0, 0, -1), -0.1055).unbounded(), .003)
    return s


def tool_finish(p):
    """Carved-stone surface: cross-hatched rasp / claw-chisel strokes in patches (two directions), a faint
    undulation, and sparse pitting on the skin. Finer on the head, broader on the drapery (coarser grid)."""
    out = S._vnoise(p, 240.0, 1.9) * F(.00010)
    lo = S._vnoise(p, 10.0, 4.2)
    head = p[:, 2] > .335
    for hm, f, amp in ((head, 430.0, .00026), (~head, 200.0, .00046)):
        if not hm.any():
            continue
        q0 = p[hm]
        acc = np.zeros(len(q0), F)
        for ang, off, sgn in ((35.0, 1.0, 1.0), (-48.0, 7.0, -1.0)):
            q = q0 @ S._rotmat(ang, 'y').astype(F)
            q[:, 2] *= F(.2)                                     # strokes ~5x longer than wide
            n = S._vnoise(q, f, off) + F(.5) * S._vnoise(q, f * 1.9, off + 3.3)
            acc += S.smoothstep(-.2, .2, sgn * lo[hm]) * n
        out[hm] += acc * F(amp / 1.5)
    pit = np.clip(S._vnoise(p, 310.0, 2.9) - .62, 0, 1)
    out -= np.where(head, pit * F(.0007), 0).astype(F)
    return out.astype(F)


def build_portrait(detail=True):
    head = build_head(detail).rotate(HEAD_TILT, 'x').rotate(HEAD_TURN, 'z').translate(HEAD_C).bounded(H((0, -.005, 0)), .152)
    s = build_body(head, detail)
    if detail:
        s = s.inflate(S.field(tool_finish))
    return s


# ------------------------------------------------------------------ SOCLE and TABULA
def socle_profile():
    def arc(cx, cz, r, a0, a1, n=10):
        return [(cx + r * np.cos(np.radians(a)), cz + r * np.sin(np.radians(a))) for a in np.linspace(a0, a1, n)]
    p = [(0, 0), (.086, 0), (.086, .014), (.081, .014)]
    p += arc(.074, .024, .010, -90, 90)[1:]            # lower torus
    p += [(.068, .034), (.068, .0375)]                 # fillet
    p += arc(.073, .061, .0235, 258, 102, 14)          # scotia (concave)
    p += [(.064, .0845), (.064, .088)]
    p += arc(.060, .0955, .0075, -90, 90)              # upper torus
    p += [(.057, .103), (.057, .110), (0, .110)]
    return p


def build_socle(detail=True):
    s = S.lathe(socle_profile(), r=0.0006).translate((0, 0, 0.0006)).unbounded()      # arris rounding; bottom stays at z=0
    if detail:
        rng = np.random.default_rng(5)
        for a, z, r in ((20, .001, .007), (140, .013, .0045), (215, .0, .009), (300, .014, .004), (95, .034, .003), (250, .104, .0035)):
            c = (.0865 * np.cos(np.radians(a)), .0865 * np.sin(np.radians(a)), z)
            if z > .03:
                c = (.069 * np.cos(np.radians(a)), .069 * np.sin(np.radians(a)), z) if z < .1 else (.058 * np.cos(np.radians(a)), .058 * np.sin(np.radians(a)), z)
            chip = S.ellipsoid((r, r * .8, r * .55), c).inflate(S.fbm(350, r * .35, seed=int(a)))
            s = s.cut(chip, .0004)
        s = s.inflate(S.fbm(300, .00015, seed=4))
    return s


TAB_C, TAB_H = (0, -.034, .130), (.098, .032, .026)


def build_tabula(detail=True):
    s = S.rbox(TAB_H, .0012, TAB_C).unbounded()
    yf = TAB_C[1] - TAB_H[1]
    s = s.cut(S.rbox((TAB_H[0] - .005, .0015, TAB_H[2] - .005), .0004, (0, yf, TAB_C[2])), .0006)     # recessed panel
    fn, w = S.engraving('C·IVLIVS·CAESAR', height=.0125, depth=.0017, origin=(0, TAB_C[2] - .0003))
    print('inscription width %.1f mm' % (w * 1000))

    def cutf(p):
        m = p[:, 1] < yf + .006
        out = np.zeros(len(p), F)
        out[m] = fn(p[m, 0], p[m, 2])
        return out
    s = s.carve(S.field(cutf))
    if detail:
        s = s.inflate(S.fbm(300, .00012, seed=9))
    return s


# ------------------------------------------------------------------ drivers
def shots(V, Fc, path, views=('front', '34', 'profile'), center=None, extent=0.30, size=800):
    center = center if center is not None else HEAD_C + np.array([0, 0.01, 0.0])
    return S.render_views(V, Fc, path, views=views, size=size, center=center, extent=extent)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'head'
    tag = sys.argv[2] if len(sys.argv) > 2 else '00'
    t0 = time.time()
    if mode == 'head':
        s = build_portrait(detail=True)
        h = float(os.environ.get('H', 0.0009))
        V, Fc = S.mesh(s, bounds=((-.20, -.165, .27), (.20, .105, .635)), h=h, margin=.004)
        shots(V, Fc, f'{HERE}/progress_{tag}.png', views=('front', '34', 'profile', '34r'))
        if os.environ.get('CLOSE'):
            S.render_views(V, Fc, f'{HERE}/progress_{tag}_close.png', views=('front', '34', (-70, 0)), size=800,
                           center=HEAD_C + np.array([0, -.07, -.02]), extent=0.17)
    elif mode == 'bust':
        h = float(os.environ.get('H', 0.0016))
        V, Fc = S.mesh(build_portrait(True), bounds=((-.25, -.17, .098), (.25, .18, .635)), h=h, margin=.004)
        V2, F2 = S.mesh(build_socle(True), bounds=((-.095, -.095, -.004), (.095, .095, .116)), h=.0012)
        V3, F3 = S.mesh(build_tabula(True), bounds=((-.103, -.07, .100), (.103, .004, .160)), h=.0006)
        Va = np.vstack([V, V2, V3]); Fa = np.vstack([Fc, F2 + len(V), F3 + len(V) + len(V2)])
        S.render_views(Va, Fa, f'{HERE}/progress_{tag}.png', views=('front', '34', 'profile', 'back'), size=800,
                       center=(0, 0, .31), extent=0.66)
    elif mode == 'final':
        import trimesh
        hf, hc = float(os.environ.get('HF', 0.00074)), float(os.environ.get('HC', 0.0020))
        axes = (S.graded_axis(-.25, .25, hc, hf, (-.09, .09), .02), S.graded_axis(-.17, .18, hc, hf, (-.17, .05), .02),
                S.graded_axis(.098, .635, hc, hf, (.345, .64), .02))
        V, Fc = S.mesh(build_portrait(True), axes=axes, margin=.004)
        V = S.taubin(V, Fc, iters=9, weights=S.smoothstep(.335, .315, V[:, 2]))        # de-stair the coarser drapery only
        V2, F2 = S.mesh(build_socle(True), bounds=((-.095, -.095, -.004), (.095, .095, .116)), h=.0011)
        tz = S.graded_axis(.100, .160, .0006)
        V3, F3 = S.mesh(build_tabula(True), axes=(S.graded_axis(-.103, .103, .00045), S.graded_axis(-.07, .004, .0012, .0003, (-.07, -.061), blend=.004), tz))
        parts = [dict(name='bust_portrait', verts=V, faces=Fc, material='marble_carrara', color=(.93, .92, .89), roughness=.42),
                 dict(name='bust_tabula', verts=V3, faces=F3, material='marble_carrara_base', color=(.86, .85, .83), roughness=.5),
                 dict(name='bust_socle', verts=V2, faces=F2, material='marble_carrara_base', color=(.86, .85, .83), roughness=.5)]
        S.export_glb(f'{HERE}/bust_a.tmp.glb', parts)
        os.replace(f'{HERE}/bust_a.tmp.glb', f'{HERE}/bust_a.glb')          # the published file is always loadable
        wt = {}
        for p in parts:
            m = trimesh.Trimesh(p['verts'], p['faces'], process=False)
            wt[p['name']] = (bool(m.is_watertight), int(len(p['faces'])), float(m.volume))
            print(p['name'], wt[p['name']], flush=True)
        Va = np.vstack([V, V2, V3]); Fa = np.vstack([Fc, F2 + len(V), F3 + len(V) + len(V2)])
        lo, hi = Va.min(0), Va.max(0)
        manifest = dict(name='bust_a', title='Portrait bust of Julius Caesar (marble)', units='m', up='Z',
                        files=['bust_a.glb'], bbox_mm=[[round(float(v) * 1000, 1) for v in lo], [round(float(v) * 1000, 1) for v in hi]],
                        parts=[dict(node='bust_portrait', group='bust', material='marble_carrara', triangles=wt['bust_portrait'][1],
                                    watertight=wt['bust_portrait'][0],
                                    note='head, neck, draped chest; hollowed back with central strut; face looks toward -Y'),
                               dict(node='bust_tabula', group='bust', material='marble_carrara_base', triangles=wt['bust_tabula'][1],
                                    watertight=wt['bust_tabula'][0], note='name tablet, V-cut inscription C.IVLIVS.CAESAR on the -Y face'),
                               dict(node='bust_socle', group='bust', material='marble_carrara_base', triangles=wt['bust_socle'][1],
                                    watertight=wt['bust_socle'][0], note='turned socle (torus / scotia / torus), base at z=0, small edge chips')],
                        explode_hints={'bust_portrait': [0, 0, 0.12], 'bust_tabula': [0, -0.08, 0.0], 'bust_socle': [0, 0, -0.06]},
                        generator='models/bust_a/sculpt_bust.py final (setpiece.sculpt SDF toolkit)')
        json.dump(manifest, open(f'{HERE}/manifest.json', 'w'), indent=1)
        N = S.vertex_normals(Va, Fa)
        from PIL import Image
        for name, view in (('front', 'front'), ('34', '34'), ('profile', 'profile'), ('back', 'back'))[:0 if os.environ.get('NOPREV') else 4]:
            Image.fromarray(S.render(Va, Fa, view, 1200, (0, 0, .31), .66, normals=N)).save(f'{HERE}/preview_{name}.png')
        shots(Va, Fa, f'{HERE}/preview_head.png', size=1000)
    print('done in %.1fs' % (time.time() - t0))


if __name__ == '__main__':
    main()
