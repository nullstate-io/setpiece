"""Numeric image / camera / scene-geometry helpers for Setpiece QA (numpy + OpenCV only, no rendering).

Everything here is a pure function of arrays or of the resolved core scene dict. Used by `setpiece.qa` and `setpiece.autofix`.
Conventions: world metres, Z up; pixel (0,0) is the top-left corner; "display" values are sRGB-encoded 0..1.
"""
import json, math, os, re, subprocess
import numpy as np
import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LUM = np.array([0.2126, 0.7152, 0.0722], np.float32)
AOVS = ("beauty", "alpha", "albedo", "normal", "depth", "variance", "nsamples", "objid")
STAGE_RE = re.compile(r"^(backdrop|floor|ground|cyc|stage|plane|wall|sweep|shadow_catcher|setpiece_floor|studio)", re.I)

# named views: azimuth (deg, 0 = camera at -Y, positive toward +X), elevation (deg). Same convention as setpiece.quick.
VIEWS = {"front": (0, 4), "back": (180, 4), "rear": (180, 4), "right": (90, 4), "left": (-90, 4), "top": (0, 89), "bottom": (0, -89),
         "34": (35, 18), "34l": (-35, 18), "low34": (35, -8), "rear34": (145, 18), "rear34l": (-145, 18), "high34": (35, 40),
         "profile": (90, 4), "three_quarter": (35, 18)}


def core_path():
    return os.environ.get("SETPIECE_CORE", os.path.join(ROOT, "build", "setpiece_core"))


# ----------------------------------------------------------------------------------------------------------- colour
def lum(rgb):
    return np.asarray(rgb, np.float32) @ LUM


def srgb_encode(x):
    x = np.clip(np.asarray(x, np.float64), 0, 1)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def srgb_decode(v):
    v = np.clip(np.asarray(v, np.float64), 0, 1)
    return np.where(v <= 0.04045, v / 12.92, np.power((v + 0.055) / 1.055, 2.4))


def _hable(v):
    A, B, C, D, E, F = 0.22, 0.30, 0.10, 0.20, 0.01, 0.30
    return ((v * (A * v + C * B) + D * E) / (v * (A * v + B) + D * F)) - E / F


def generic_curve(x, tonemap="filmic"):
    """Display (sRGB-encoded) value of a scene-linear value under a standard curve. Used when no PNG exists and to
    extrapolate the measured tone curve outside the range of values present in the image."""
    x = np.maximum(np.asarray(x, np.float64), 0)
    if tonemap == "linear":
        y = x
    elif tonemap == "aces":
        y = (x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14)
    elif tonemap == "agx":      # grey-axis response of core/post.c tm_agx (the default tone mapper)
        l = np.clip((np.log2(np.maximum(x, 1e-10)) + 12.47393) / 16.5, 0, 1)
        l2 = l * l; l4 = l2 * l2
        sg = 15.5 * l4 * l2 - 40.14 * l4 * l + 31.96 * l4 - 6.868 * l2 * l + 0.4298 * l2 + 0.1191 * l - 0.00232
        y = np.power(np.clip(sg, 0, 1), 2.2)
    elif tonemap == "neutral":  # grey-axis response of core/post.c tm_neutral (Khronos PBR Neutral)
        off = np.where(x < 0.08, x - 6.25 * x * x, 0.04)
        c = x - off
        d = 0.24
        y = np.where(c >= 0.76, 1.0 - d * d / (c + d - 0.76), c)
    else:
        y = _hable(x * 2.0) / _hable(11.2)
    return srgb_encode(y)


_GX = np.logspace(-6, 3, 721)


def generic_inverse(d, tonemap="filmic"):
    gy = np.maximum.accumulate(generic_curve(_GX, tonemap)) + np.arange(_GX.size) * 1e-12
    return float(np.exp(np.interp(float(np.clip(d, gy[0], gy[-1])), gy, np.log(_GX))))


class ToneCurve:
    """Empirical global tone curve display = g(linear luminance), measured from (beauty AOV, final PNG) pixel pairs.

    Works for any tone mapper / exposure / auto-exposure / contrast setting because it is measured, not assumed.
    `fwd(x)` predicts the display value of linear luminance x; `inv(d)` gives the linear luminance that displays as d.
    Outside the measured range it follows the standard filmic+sRGB shape anchored at the nearest measured point.
    An exposure change of e EV maps linear x to x * 2**e BEFORE this curve, which is what makes closed-form EV fixes work.
    """

    def __init__(self, L=None, D=None, tonemap="filmic", scale=1.0):
        tonemap = str(tonemap or "agx")   # the extrapolation outside the measured range must follow the ACTUAL tone mapper;
        # with the filmic shape for every non-ACES curve, EV fixes for agx / neutral looks were off by several stops
        self.tonemap = tonemap if tonemap in ("linear", "aces", "neutral") else "agx" if tonemap.startswith("agx") else "filmic"
        self.measured = False
        self.xs = self.ds = None
        self.scale = scale  # used by the analytic fallback only
        if L is None or D is None:
            return
        L = np.asarray(L, np.float64).ravel(); D = np.asarray(D, np.float64).ravel()
        if L.size > 200000:
            st = L.size // 200000 + 1; L = L[::st]; D = D[::st]
        ok = np.isfinite(L) & np.isfinite(D) & (L >= 0)
        L, D = L[ok], D[ok]
        if L.size < 64 or not (L > 1e-7).any():
            return
        # bin by the DISPLAY value (denoised, clean) and average the linear value per bin. The old code binned by the
        # raw beauty AOV, which is Monte-Carlo noisy at low spp: sorting by a noisy quantity puts the unlucky dark samples of
        # mid-grey pixels in the low bins and the lucky bright ones in the high bins, which flattened the measured curve and
        # produced exposure fixes that were several EV too large (-9 EV on a slightly hot draft, +8.4 EV where +4.6 was right).
        order = np.argsort(D, kind="stable"); L, D = L[order], D[order]
        nb = int(min(64, max(4, L.size // 200)))
        edges = np.linspace(0, L.size, nb + 1).astype(int)
        xs, ds = [], []
        for a, b in zip(edges[:-1], edges[1:]):
            if b - a < 4:
                continue
            seg = L[a:b]
            xs.append(float(np.minimum(seg, np.percentile(seg, 99.5)).mean())); ds.append(float(np.median(D[a:b])))
        xs = np.maximum.accumulate(np.array(xs)); ds = np.array(ds)
        keep = np.concatenate([[xs[0] > 1e-7], (np.diff(xs) > xs[:-1] * 1e-4) & (xs[1:] > 1e-7)])
        xs, ds = xs[keep], ds[keep]
        if xs.size >= 1:
            self.xs, self.ds, self.measured = xs, ds, True

    def _anchor(self, x, xa, da):
        ga = generic_inverse(min(da, 0.985), self.tonemap)
        return generic_curve(np.asarray(x, np.float64) * (ga / max(xa, 1e-12)), self.tonemap)

    def fwd(self, x):
        x = np.maximum(np.asarray(x, np.float64), 1e-9)
        if not self.measured:
            return generic_curve(x * self.scale, self.tonemap)
        xs, ds = self.xs, self.ds
        out = np.interp(np.log(x), np.log(xs), ds)
        lo = x < xs[0]; hi = x > xs[-1]
        if np.any(lo):
            out = np.where(lo, np.minimum(self._anchor(x, xs[0], ds[0]), ds[0]), out)
        if np.any(hi):
            out = np.where(hi, np.maximum(self._anchor(x, xs[-1], ds[-1]), ds[-1]) if ds[-1] < 0.985 else 1.0, out)
        return out

    def inv(self, d):
        d = float(np.clip(d, 0.002, 0.995))
        if not self.measured:
            return generic_inverse(d, self.tonemap) / max(self.scale, 1e-12)
        xs, ds = self.xs, self.ds
        usable = np.where(ds < 0.97)[0]
        if usable.size and ds[0] <= d <= ds[usable[-1]] and usable.size > 1:
            u_d = ds[usable] + np.arange(usable.size) * 1e-9
            return float(np.exp(np.interp(d, u_d, np.log(xs[usable]))))
        if d < ds[0] or not usable.size:
            xa, da = xs[0], ds[0]
        else:
            xa, da = xs[usable[-1]], ds[usable[-1]]
        if da >= 0.985:  # everything clipped: the lowest value is at (or above) display white
            return xa * generic_inverse(d, self.tonemap) / generic_inverse(0.985, self.tonemap)
        return xa * generic_inverse(d, self.tonemap) / generic_inverse(da, self.tonemap)


# ------------------------------------------------------------------------------------------------------------- I/O
def load_aovs(prefix):
    """AOVs as read-only memory maps (callers slice / stride them, so large frames are not copied whole)."""
    out = {}
    for a in AOVS:
        p = "%s.%s.npy" % (prefix, a)
        if os.path.exists(p):
            try:
                out[a] = np.load(p, mmap_mode="r")
            except Exception:
                pass
    return out


def to_float_rgb(raw):
    """raw cv2 image (BGR/BGRA/grey, uint8 or uint16) -> RGB float32 0..1 (still sRGB-encoded)."""
    den = 65535.0 if raw.dtype == np.uint16 else 255.0
    if raw.ndim == 2:
        return np.repeat((raw.astype(np.float32) / den)[:, :, None], 3, 2)
    return np.ascontiguousarray(raw[:, :, 2::-1]).astype(np.float32) / den


def load_png(path, raw=False):
    """PNG -> (rgb float32 0..1 encoded, alpha or None); None when the file is missing/unreadable.
    raw=True returns the undecoded cv2 array instead (convert pieces of it with `to_float_rgb`)."""
    if not path or not os.path.exists(path):
        return None, None
    im = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if im is None:
        return None, None
    if raw:
        return im, None
    den = 65535.0 if im.dtype == np.uint16 else 255.0
    im = im.astype(np.float32) / den
    if im.ndim == 2:
        return np.repeat(im[:, :, None], 3, 2), None
    a = im[:, :, 3] if im.shape[2] == 4 else None
    return np.ascontiguousarray(im[:, :, 2::-1]), a


def write_png(path, rgb):
    cv2.imwrite(path, (np.clip(rgb[:, :, ::-1], 0, 1) * 255 + 0.5).astype(np.uint8))


# ---------------------------------------------------------------------------------------------------------- masks
def bbox_of(mask, min_count=2):
    """Pixel bbox [x0,y0,x1,y1] (inclusive) of rows/columns holding at least min_count set pixels, or None."""
    cols = np.where(mask.sum(0) >= min_count)[0]; rows = np.where(mask.sum(1) >= min_count)[0]
    if cols.size == 0 or rows.size == 0:
        return None
    return [int(cols[0]), int(rows[0]), int(cols[-1]), int(rows[-1])]


def per_object_bboxes(objid, n, scale=1, Wf=None, Hf=None):
    """bbox per object id in one pass: returns dict id -> [x0,y0,x1,y1] (in full-res pixels when objid is a
    `scale`-strided view of a Wf x Hf frame; accuracy is then +-scale px)."""
    H, W = objid.shape
    ids = objid.ravel().astype(np.int64) + 1
    rr = np.repeat(np.arange(H), W); cc = np.tile(np.arange(W), H)
    tr = np.zeros((n + 2, H), bool); tc = np.zeros((n + 2, W), bool)
    tr[ids, rr] = True; tc[ids, cc] = True
    out = {}
    for i in range(1, n + 1):
        r = np.where(tr[i])[0]
        if r.size:
            c = np.where(tc[i])[0]
            out[i - 1] = [int(c[0]) * scale, int(r[0]) * scale, min(int(c[-1]) * scale + scale - 1, (Wf or W * scale) - 1), min(int(r[-1]) * scale + scale - 1, (Hf or H * scale) - 1)]
    return out


def bands(mask, k):
    """(inner, outer) silhouette bands of width k px: inner = mask minus erosion, outer = dilation minus mask."""
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1))
    m8 = mask.astype(np.uint8)
    er = cv2.erode(m8, ker, borderType=cv2.BORDER_CONSTANT, borderValue=0); di = cv2.dilate(m8, ker)
    return (m8 == 1) & (er == 0), (di == 1) & (m8 == 0)


def local_std(img, k=5):
    img = np.asarray(img, np.float32)
    m = cv2.blur(img, (k, k)); m2 = cv2.blur(img * img, (k, k))
    return np.sqrt(np.maximum(m2 - m * m, 0))


def grad_mag(img):
    img = np.asarray(img, np.float32)
    gx = cv2.Sobel(img, cv2.CV_32F, 1, 0, ksize=3) / 8.0; gy = cv2.Sobel(img, cv2.CV_32F, 0, 1, ksize=3) / 8.0
    return np.sqrt(gx * gx + gy * gy)


def pct(a, q):
    a = np.asarray(a)
    return float(np.percentile(a, q)) if a.size else 0.0


# --------------------------------------------------------------------------------------------------------- camera
def _norm(v):
    v = np.asarray(v, np.float64); n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


class Camera:
    """Mirror of the core camera model (core/scene.c parse_camera + integrator.c camera_ray)."""

    def __init__(self, cam, W, H):
        cam = cam or {}
        self.W, self.H = int(W), int(H); self.aspect = W / float(H)
        self.pos = np.array(cam.get("pos", [0, -3, 1]), np.float64)
        self.target = np.array(cam.get("target", [0, 0, 0]), np.float64)
        up = np.array(cam.get("up", [0, 0, 1]), np.float64)
        self.fwd = _norm(self.target - self.pos)
        if abs(self.fwd @ _norm(up)) > 0.999:
            up = np.array([0, 1.0, 0])
        self.right = _norm(np.cross(self.fwd, up)); self.up = np.cross(self.right, self.fwd)
        roll = math.radians(cam.get("roll", 0) or 0)
        if roll:
            r = self.right * math.cos(roll) + self.up * math.sin(roll)
            self.up = np.cross(r, self.fwd); self.right = r
        self.ortho = cam.get("type", "persp") == "ortho"
        fov = cam.get("fov", 0) or 0; focal = cam.get("focal_mm", 0) or 0; self.sensor_h = cam.get("sensor_height_mm", 24) or 24
        if fov <= 0:
            fov = math.degrees(2 * math.atan(self.sensor_h * 0.5 / focal)) if focal > 0 else 35
        self.fov = fov; self.tanh = math.tan(math.radians(fov) / 2)
        self.focal_mm = focal if focal > 0 else self.sensor_h * 0.5 / self.tanh
        self.ortho_height = cam.get("ortho_height", 1) or 1
        self.lens_radius = cam.get("aperture", 0) or 0
        self.fstop = cam.get("fstop", 0) or 0
        if self.fstop > 0:
            self.lens_radius = self.focal_mm / (2 * self.fstop) * 0.001
        if self.ortho:
            self.lens_radius = 0.0  # the core ignores the lens for orthographic cameras
        self.dist = float(np.linalg.norm(self.target - self.pos))
        self.focus_dist = cam.get("focus_dist", self.dist) or self.dist
        if cam.get("focus_point") is not None:
            self.focus_dist = float((np.array(cam["focus_point"], np.float64) - self.pos) @ self.fwd)
        sh = cam.get("shift") or [0, 0]
        self.shift = (float(sh[0]), float(sh[1])) if len(sh) >= 2 else (0.0, 0.0)

    def project(self, P):
        """World points (N,3) -> (px (N,2) float, depth along view axis (N,))."""
        v = np.atleast_2d(np.asarray(P, np.float64)) - self.pos
        z = v @ self.fwd; x = v @ self.right; y = v @ self.up
        if self.ortho:
            hh = self.ortho_height * 0.5; xn, yn = x / hh, y / hh
        else:
            zz = np.where(np.abs(z) < 1e-9, 1e-9, z) * self.tanh; xn, yn = x / zz, y / zz
        sx = ((xn - self.shift[0]) / self.aspect + 1) * 0.5 * self.W
        sy = (1 - (yn - self.shift[1])) * 0.5 * self.H
        return np.stack([sx, sy], 1), z

    def unproject(self, px, py, z):
        xn = (2 * px / self.W - 1) * self.aspect + self.shift[0]; yn = (1 - 2 * py / self.H) + self.shift[1]
        s = self.ortho_height * 0.5 if self.ortho else z * self.tanh
        return self.pos + self.fwd * z + self.right * (xn * s) + self.up * (yn * s)

    def coc_px(self, z):
        """Circle-of-confusion DIAMETER in pixels for scene depth z (metres along the view axis), thin-lens model."""
        z = np.asarray(z, np.float64)
        if self.lens_radius <= 0 or self.ortho:
            return np.zeros_like(z)
        zf = max(self.focus_dist, 1e-6)
        return self.lens_radius * self.H * np.abs(z - zf) / (np.maximum(z, 1e-6) * zf * self.tanh)

    def view_angles(self, centre):
        """(azimuth, elevation) in degrees of the camera seen from `centre` (0 az = camera at -Y, + toward +X)."""
        v = self.pos - np.asarray(centre, np.float64); n = np.linalg.norm(v)
        if n < 1e-9:
            return 0.0, 0.0
        return math.degrees(math.atan2(v[0], -v[1])), math.degrees(math.asin(max(-1, min(1, v[2] / n))))

    def roll_deg(self):
        """Signed roll of the horizon: angle between the image vertical and the projection of world +Z (0 = level,
        180 = upside down). NaN-free: returns 0 when looking straight up/down."""
        z = np.array([0, 0, 1.0]); a = z @ self.right; b = z @ self.up
        if a * a + b * b < 1e-6:
            return 0.0
        return math.degrees(math.atan2(a, b))


def view_dir(az, el):
    a, e = math.radians(az), math.radians(el)
    return np.array([math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)])


def parse_view(v):
    """intent view -> (az, el, name) or None. Accepts a name from VIEWS or {"azimuth": deg, "elevation": deg}."""
    if v is None:
        return None
    if isinstance(v, dict):
        return float(v.get("azimuth", 0)), float(v.get("elevation", 10)), "az%.0f/el%.0f" % (v.get("azimuth", 0), v.get("elevation", 10))
    k = str(v).strip().lower()
    if k in VIEWS:
        return float(VIEWS[k][0]), float(VIEWS[k][1]), k
    return None


def ang_diff(a, b):
    return (a - b + 180.0) % 360.0 - 180.0


def fit_camera(cam, W, H, pts, fill, direction=None, level=False):
    """Closed-form camera that frames world points `pts` (N,3) at `fill` (largest of width/height fraction).

    Keeps the viewing direction (or uses `direction`: unit vector from subject to camera), aims at the centre of the
    points and solves the dolly distance (perspective) or `ortho_height` (ortho) so that the tightest axis fills
    `fill` of the frame; two fixed-point passes re-centre the projected bbox. Returns the camera keys to change.
    """
    c = Camera(cam, W, H)
    pts = np.atleast_2d(np.asarray(pts, np.float64))
    centre = (pts.min(0) + pts.max(0)) / 2
    d = _norm(direction) if direction is not None else -c.fwd
    new = dict(cam)
    if level or direction is not None:
        new["up"] = [0, 0, 1]; new.pop("roll", None)
    new.pop("shift", None)
    fill = float(min(max(fill, 0.05), 0.98))
    target = centre.copy(); dist = c.dist
    for _ in range(3):
        new["target"] = [float(v) for v in target]
        new["pos"] = [float(v) for v in target + d * max(dist, 1e-6)]
        k = Camera(new, W, H)
        rel = pts - target
        x = rel @ k.right; y = rel @ k.up; zoff = rel @ d  # +zoff = toward the camera
        if k.ortho:
            hx = x.max() - x.min(); hy = y.max() - y.min()
            new["ortho_height"] = float(max(hy, hx / k.aspect, 1e-6) / fill)
            target = target + k.right * ((x.max() + x.min()) / 2) + k.up * ((y.max() + y.min()) / 2)
            dist = max(dist, float(zoff.max()) * 1.5 + 1e-3)
        else:
            dist = float(np.max(np.maximum(np.abs(x) / (fill * k.tanh * k.aspect), np.abs(y) / (fill * k.tanh)) + zoff))
            dist = max(dist, float(zoff.max()) * 1.05 + 1e-4)
            new["pos"] = [float(v) for v in target + d * dist]
            k = Camera(new, W, H)
            px, z = k.project(pts)
            cx = (px[:, 0].min() + px[:, 0].max()) / 2; cy = (px[:, 1].min() + px[:, 1].max()) / 2
            zc = float(np.median(z))
            target = target + k.right * ((2 * cx / W - 1) * k.aspect * zc * k.tanh) + k.up * ((1 - 2 * cy / H) * zc * k.tanh)
    new["target"] = [float(v) for v in target]
    new["pos"] = [float(v) for v in target + d * max(dist, 1e-6)]
    _carry_focus(cam, new, W, H)
    return new


def reframe_measured(cam, W, H, bbox, depth_med, fill):
    """Exact dolly + pan from a MEASURED pixel bbox [x0,y0,x1,y1] of a fully visible subject at median depth depth_med.
    Pan moves camera and target together so the bbox centre lands on the frame centre; the dolly scales the subject
    by fill/fill_measured (perspective: distance to the subject scales inversely; ortho: ortho_height scales)."""
    c = Camera(cam, W, H)
    x0, y0, x1, y1 = bbox
    fm = max((x1 - x0 + 1) / W, (y1 - y0 + 1) / H, 1e-4)
    s = fm / float(min(max(fill, 0.05), 0.98))  # new distance / old distance
    cx, cy = (x0 + x1 + 1) / 2.0, (y0 + y1 + 1) / 2.0
    xn = (2 * cx / W - 1) * c.aspect + c.shift[0]; yn = (1 - 2 * cy / H) + c.shift[1]
    unit = c.ortho_height * 0.5 if c.ortho else depth_med * c.tanh
    pan = c.right * (xn * unit) + c.up * (yn * unit)
    new = dict(cam)
    if c.ortho:
        new["ortho_height"] = float(c.ortho_height * s)
        new["pos"] = [float(v) for v in c.pos + pan]; new["target"] = [float(v) for v in c.target + pan]
    else:
        pos = c.pos + pan + c.fwd * (depth_med * (1 - s))
        new["pos"] = [float(v) for v in pos]
        new["target"] = [float(v) for v in pos + c.fwd * (depth_med * s)]
    _carry_focus(cam, new, W, H)
    return new


def _carry_focus(old, new, W, H):
    """Keep an explicit focus_dist on the same world plane through the old target when the camera moves."""
    if "focus_dist" in old and "focus_point" not in old:
        a = Camera(old, W, H); b = Camera(new, W, H)
        p = a.pos + a.fwd * a.focus_dist
        fd = float((p - b.pos) @ b.fwd)
        new["focus_dist"] = fd if fd > 1e-4 else b.dist


# ------------------------------------------------------------------------------------------------- scene geometry
_INFO_CACHE = {}


def glb_info(path):
    """`setpiece_core info` as a dict (cached by path + mtime); None if the core or the file is unavailable."""
    try:
        key = (os.path.abspath(path), os.path.getmtime(path))
    except OSError:
        return None
    if key not in _INFO_CACHE:
        try:
            r = subprocess.run([core_path(), "info", path], capture_output=True, text=True, timeout=60)
            _INFO_CACHE[key] = json.loads(r.stdout) if r.returncode == 0 else None
        except Exception:
            _INFO_CACHE[key] = None
    return _INFO_CACHE[key]


def _mat4(t):
    if not t or len(t) != 16:
        return np.eye(4)
    return np.array(t, np.float64).reshape(4, 4)


def _corners(lo, hi):
    lo, hi = np.asarray(lo, np.float64), np.asarray(hi, np.float64)
    return np.array([[(lo, hi)[(i >> k) & 1][k] for k in range(3)] for i in range(8)])


def scene_nodes(scene):
    """World-space description of every object the core will create, in object-id order where possible:
    [{name, kind: 'node'|'primitive', model, material, triangles, corners (8,3), lo, hi, mirrored, moved, stage,
      metallic, roughness, transmission}]. Geometry comes from `setpiece_core info` bboxes transformed by the model and
    per-node override transforms (world = model_xf * node_xf * P), so it is a conservative box, not the exact mesh."""
    base = scene.get("_base_dir") or os.getcwd()
    mats = {m.get("name"): m for m in scene.get("materials", []) if isinstance(m, dict)}
    out = []
    for mi, mo in enumerate(scene.get("models", []) or []):
        f = mo.get("file", "")
        if not os.path.isabs(f):
            f = os.path.join(base, f)
        info = glb_info(f)
        if not info:
            continue
        gm = {m["name"]: m for m in info.get("materials", [])}
        M = _mat4(mo.get("transform")); over = mo.get("nodes") or {}
        for nd in info.get("nodes", []):
            name = nd["name"]; o = over.get(name.split("#")[0], {}) or {}
            if o.get("hide"):
                continue
            N = _mat4(o.get("transform")); X = M @ N
            c = _corners(*nd["bbox"]); cw = (np.c_[c, np.ones(8)] @ X.T)[:, :3]
            mname = o.get("material") or mo.get("material") or (mo.get("material_map") or {}).get(nd.get("material"), nd.get("material"))
            md = dict(gm.get(nd.get("material"), {})); md.update(mats.get(mname, {}))
            out.append({"name": name, "kind": "node", "model": mi, "material": mname, "triangles": nd.get("triangles", 0),
                        "corners": cw, "lo": cw.min(0), "hi": cw.max(0), "local_lo": np.array(nd["bbox"][0]), "local_hi": np.array(nd["bbox"][1]),
                        "mirrored": bool(np.linalg.det(X[:3, :3]) < 0), "node_mirrored": bool(np.linalg.det(N[:3, :3]) < 0),
                        "moved": "transform" in o, "stage": bool(STAGE_RE.match(name)),
                        "metallic": float(md.get("metallic", 0) or 0), "roughness": float(md.get("roughness", 0.5) if md.get("roughness") is not None else 0.5),
                        "transmission": float(md.get("transmission", 0) or 0)})
    for pr in scene.get("primitives", []) or []:
        t = pr.get("type", "plane"); name = pr.get("name", t); p = np.array(pr.get("pos", [0, 0, 0]), np.float64)
        md = mats.get(pr.get("material"), {})
        if t == "sphere":
            r = pr.get("radius", 0.1); lo, hi = p - r, p + r
        elif t == "box":
            s = np.array(pr.get("size", [1, 1, 1]), np.float64); h = np.array([max(s[0], s[1]), max(s[0], s[1]), s[2]]) / 2; lo, hi = p - h, p + h
        elif t == "cyc":
            w = pr.get("width", 6); lo = p - [w, w, 0]; hi = p + [w, w, pr.get("height", 3)]
        else:
            s = pr.get("size", [10, 10]); h = max(s) / 2 if isinstance(s, (list, tuple)) else s / 2; lo = p - [h, h, 0]; hi = p + [h, h, 0]
        c = _corners(lo, hi)
        out.append({"name": name, "kind": "primitive", "type": t, "model": -1, "material": pr.get("material"), "triangles": 0,
                    "corners": c, "lo": np.asarray(lo, np.float64), "hi": np.asarray(hi, np.float64), "mirrored": False, "node_mirrored": False,
                    "moved": False, "stage": t in ("plane", "cyc") or bool(STAGE_RE.match(name)) or bool(md.get("shadow_catcher")),
                    "metallic": float(md.get("metallic", 0) or 0), "roughness": float(md.get("roughness", 0.5) if md.get("roughness") is not None else 0.5),
                    "transmission": float(md.get("transmission", 0) or 0), "floor_z": float(p[2]) if t in ("plane", "cyc") else None})
    return out


def hull_area_in_frame(px, W, H):
    """Area (px^2) of the convex hull of projected points clipped to the frame."""
    try:
        hull = cv2.convexHull(np.asarray(px, np.float32).reshape(-1, 1, 2))
        if hull is None or len(hull) < 3:
            return 0.0
        rect = np.array([[0, 0], [W, 0], [W, H], [0, H]], np.float32).reshape(-1, 1, 2)
        a, _ = cv2.intersectConvexConvex(hull, rect)
        return float(a)
    except Exception:
        return 0.0
