"""Named, camera-relative lighting rigs for Setpiece (pure functions, no I/O).

    from setpiece import rigs
    rigs.list_rigs()                      -> {name: one-line doc}
    rig = rigs.build_rig("product_dark", center=(0, 0, 0.1), radius=0.15, view_dir=(0.5, -0.8, 0.3))
    scene["lights"], scene["env"] = rig["lights"], rig["env"]        # core scene format; rig["notes"] explains the rig

`center` / `radius` are the subject's bounding sphere in metres, `view_dir` the unit vector from the subject toward the
camera. Everything is placed relative to the camera: azimuth 0 = at the camera, +90 = camera right, 180 = behind the
subject; elevation is measured from the horizontal plane of `up`. "Key side" is as seen in the picture.

Exposure contract: lights are specified by the irradiance they deliver at the subject centre and converted to watts for
their size and distance, so every rig is scale-free (power grows with radius^2). With intensity=1 a mid-grey (0.18)
matte surface facing the key renders at about 0.18 linear at exposure 0 (low-key rigs are deliberately darker).

Options (all rigs): key_side="left"|"right", warmth=-1..1 (cooler..warmer, 0 = rig default), contrast=key:fill ratio
(>1; overrides the rig's own ratio), rim=multiplier on rim/back lights (0 disables them), env_strength=multiplier on
the environment only, background="auto"|"env"|"blur"|"black"|"white"|"transparent" or an [r,g,b] colour.
"""
import math

OPTIONS = ("key_side", "warmth", "contrast", "rim", "env_strength", "background")
E_KEY = 3.0   # irradiance of a standard key: 0.18 grey -> 0.18 * 3.0 / pi = 0.17, plus fill ~ 0.18

# ---------------------------------------------------------------- helpers
def _n(v):
    l = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / l for x in v]

def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]

def kelvin(k):
    """Linear-RGB colour of a black body at k kelvin, luminance-normalised (6500 ~ white)."""
    t = max(1000.0, min(40000.0, k)) / 100.0
    r = 255.0 if t <= 66 else 329.698727446 * (t - 60) ** -0.1332047592
    g = 99.4708025861 * math.log(t) - 161.1195681661 if t <= 66 else 288.1221695283 * (t - 60) ** -0.0755148492
    b = 255.0 if t >= 66 else (0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307)
    lin = [(max(0.0, min(255.0, c)) / 255.0) ** 2.2 for c in (r, g, b)]
    y = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    return [round(c / y, 4) for c in lin]

class _Ctx:
    def __init__(self, center, radius, view_dir, up, intensity, opts):
        self.c = [float(x) for x in center]; self.R = max(float(radius), 1e-6)
        self.up = _n(up); f = _n(view_dir); self.f = f
        d = sum(a * b for a, b in zip(f, self.up))
        fh = [a - d * b for a, b in zip(f, self.up)]
        if math.sqrt(sum(x * x for x in fh)) < 1e-3:      # top-down view: pick a stable horizontal reference
            ref = [1.0, 0.0, 0.0] if abs(self.up[0]) < 0.9 else [0.0, 1.0, 0.0]
            fh = _cross(_cross(self.up, ref), self.up); fh = [-x for x in _n(fh)]
        self.fh = _n(fh); self.rh = _n(_cross(self.up, self.fh))
        self.view_el = math.degrees(math.asin(max(-1.0, min(1.0, d))))
        self.cam_az = math.degrees(math.atan2(self.fh[1], self.fh[0]))       # world azimuth of the camera (Z-up envs)
        self.I = float(intensity)
        self.side = 1.0 if str(opts.get("key_side", "left")).lower().startswith("r") else -1.0
        self.warmth = max(-1.0, min(1.0, float(opts.get("warmth", 0.0))))
        self.contrast = opts.get("contrast"); self.rim = max(0.0, float(opts.get("rim", 1.0)))
        self.env_strength = float(opts.get("env_strength", 1.0)); self.background = opts.get("background", "auto")
        self.lights = []

    def temp(self, k):          # colour temperature with the warmth option applied (in mired, +-1 -> +-90 mired)
        return kelvin(1e6 / (1e6 / k + 90.0 * self.warmth))

    def dir(self, az, el):
        a, e = math.radians(az), math.radians(el)
        return [math.cos(e) * (math.cos(a) * self.fh[i] + math.sin(a) * self.rh[i]) + math.sin(e) * self.up[i] for i in range(3)]

    def pos(self, az, el, dist):
        d = self.dir(az, el)
        return [self.c[i] + d[i] * dist * self.R for i in range(3)]

    def fill_ratio(self, default):
        return max(1.0, float(self.contrast)) if self.contrast else default

    # --- light builders: E = irradiance at the subject centre (before `intensity`) ---
    def rect(self, name, az, el, dist, size, E, color=None, style="softbox", spread=1.0, roll=0.0, pos=None, **extra):
        w, h = (size, size) if isinstance(size, (int, float)) else size
        w *= self.R; h *= self.R; d = dist * self.R; a, b = w / 2, h / 2
        ra, rb = math.sqrt(d * d + a * a), math.sqrt(d * d + b * b)
        form = 2.0 * (a / ra * math.atan(b / ra) + b / rb * math.atan(a / rb))   # E = L * form, on-axis facing point
        power = E * self.I * (w * h) * math.pi / form
        L = {"type": "rect", "name": name, "pos": pos or self.pos(az, el, dist), "target": list(self.c), "size": [round(w, 6), round(h, 6)],
             "power": power, "color": color or [1, 1, 1], "style": style, "spread": spread, "roll": roll}
        L.update(extra); self.lights.append(L); return L

    def disk(self, name, az, el, dist, radius, E, color=None, style="octa", spread=1.0, pos=None, **extra):
        r, d = radius * self.R, dist * self.R
        power = E * self.I * (math.pi * r * r) * math.pi / (math.pi * r * r / (d * d + r * r))
        L = {"type": "disk", "name": name, "pos": pos or self.pos(az, el, dist), "target": list(self.c), "radius": r, "power": power,
             "color": color or [1, 1, 1], "style": style, "spread": spread}
        L.update(extra); self.lights.append(L); return L

    def spot(self, name, az, el, dist, cone, E, color=None, radius=0.04, blend=0.35, **extra):
        d = dist * self.R
        L = {"type": "spot", "name": name, "pos": self.pos(az, el, dist), "target": list(self.c), "cone": cone, "blend": blend,
             "radius": radius * self.R, "power": E * self.I * 4 * math.pi * d * d, "color": color or [1, 1, 1]}
        L.update(extra); self.lights.append(L); return L

    def bulb(self, name, az, el, dist, radius, E, color=None, **extra):
        d = dist * self.R
        L = {"type": "sphere", "name": name, "pos": self.pos(az, el, dist), "radius": radius * self.R, "power": E * self.I * 4 * math.pi * d * d,
             "color": color or [1, 1, 1]}
        L.update(extra); self.lights.append(L); return L

    def sun(self, name, az, el, E, color=None, angle=0.53, **extra):
        d = self.dir(az, el)
        L = {"type": "sun", "name": name, "dir": [-x for x in d], "pos": list(self.c), "angle": angle, "irradiance": E * self.I, "color": color or [1, 1, 1]}
        L.update(extra); self.lights.append(L); return L

    # --- environments ---
    def env(self, params, strength=1.0, bg=None):
        e = dict(params); e["strength"] = round(strength * self.I * self.env_strength * e.get("strength", 1.0), 5)
        b = self.background
        if b == "auto": b = bg
        if isinstance(b, (list, tuple)): e["background"] = {"mode": "color", "color": list(b)}
        elif b == "black": e["background"] = {"mode": "color", "color": [0.004, 0.004, 0.005]}
        elif b == "white": e["background"] = {"mode": "color", "color": [0.92, 0.92, 0.92]}
        elif b == "transparent": e["background"] = {"mode": "transparent"}
        elif b == "blur": e["background"] = {"mode": "blur", "blur": 0.6}
        elif isinstance(b, dict): e["background"] = b
        else: e["background"] = {"mode": "env"}
        return e

    def studio(self, preset=None, emitters=None, walls=0.05, floor=None, ceiling=None, strength=1.0, bg="blur"):
        p = {"type": "studio"}
        if preset: p["preset"] = preset; p["rotation"] = round(self.cam_az + 90.0, 3)
        if emitters is not None:
            p["emitters"] = emitters
            p["walls"] = [walls] * 3 if isinstance(walls, (int, float)) else walls
            p["floor"] = p["walls"] if floor is None else ([floor] * 3 if isinstance(floor, (int, float)) else floor)
            p["ceiling"] = p["walls"] if ceiling is None else ([ceiling] * 3 if isinstance(ceiling, (int, float)) else ceiling)
        return self.env(p, strength, bg)

    def em(self, az, el, size, intensity, color=None, shape="rect", soft=0.22):
        """Studio-environment emitter at a camera-relative azimuth."""
        return {"az": round(self.cam_az + az, 3), "el": el, "size": list(size) if not isinstance(size, (int, float)) else size,
                "intensity": intensity, "color": color or [1, 1, 1], "shape": shape, "soft": soft}

# ---------------------------------------------------------------- rigs
_RIGS = {}
def _rig(fn):
    _RIGS[fn.__name__] = fn; return fn

@_rig
def three_point(x):
    """Classic key / fill / rim softboxes on a dim grey studio: the safe default for any opaque subject."""
    s, k = x.side, x.fill_ratio(3.5)
    x.rect("key", s * 42, 38, 3.2, 2.2, E_KEY, x.temp(5600))
    x.rect("fill", -s * 55, 12, 3.6, 3.2, E_KEY / k, x.temp(6200))
    if x.rim: x.rect("rim", -s * 150, 42, 3.2, (1.0, 2.2), 1.0 * E_KEY * x.rim, x.temp(6000), style="strip", spread=0.6)
    return x.studio(emitters=[x.em(0, 82, (90, 60), 0.5)], walls=0.07, floor=0.05, strength=0.6), "Key 42 deg to the key side, fill opposite at key/%.1f, strip rim from behind." % k

@_rig
def softbox_key(x):
    """One large softbox key with soft ambient fill: gentle modelling, natural shadows, good for matte and painted parts."""
    s, k = x.side, x.fill_ratio(5.0)
    x.rect("key", s * 48, 35, 2.6, 2.8, E_KEY * 1.05, x.temp(5600))
    if x.rim: x.rect("kicker", -s * 140, 40, 3.2, (0.9, 2.0), 0.6 * E_KEY * x.rim, x.temp(6000), style="strip", spread=0.5)
    return x.studio(emitters=[x.em(-s * 70, 20, (80, 70), 0.22 * 5.0 / k), x.em(0, 85, (100, 70), 0.25)], walls=0.09, strength=1.0), "Single 2.8R softbox; fill comes from a large dim wall of light opposite (env)."

@_rig
def product_white(x):
    """High-key catalogue look: big top softbox, two side softboxes, white cove environment, soft contact shadows."""
    k = x.fill_ratio(1.6)
    x.rect("top", x.side * 15, 72, 3.0, 3.6, E_KEY * 0.8, x.temp(5800))
    x.rect("side_key", x.side * 70, 22, 3.4, (2.2, 3.0), E_KEY * 0.45, x.temp(5800))
    x.rect("side_fill", -x.side * 70, 22, 3.4, (2.2, 3.0), E_KEY * 0.45 / k, x.temp(5800))
    return x.studio(preset="white_cove", strength=0.45, bg=[0.9, 0.9, 0.9]), "Shadowless high key; white subjects need exposure -0.5. Use a white floor/cyc for seamless catalogue shots."

@_rig
def product_dark(x):
    """Low-key hero look for metal, firearms, cameras: black studio, two rim strips from behind, soft top gradient."""
    s, k = x.side, x.fill_ratio(3.0)
    if x.rim:
        x.rect("rim_key", s * 116, 32, 3.0, (0.7, 2.6), 2.0 * E_KEY * x.rim, x.temp(6200), style="strip", spread=0.38)
        x.rect("rim_off", -s * 122, 30, 3.0, (0.6, 2.6), 1.4 * E_KEY * x.rim, x.temp(6800), style="strip", spread=0.38)
    x.rect("top", s * 20, 68, 2.8, (3.4, 2.2), E_KEY * 1.0, x.temp(5600))
    x.rect("front_fill", -s * 28, 8, 3.8, 2.6, E_KEY * 1.0 / k, x.temp(5600))
    return x.studio(preset="black_studio", strength=0.7, bg=[0.006, 0.006, 0.008]), "Edges are drawn by the rim strips; the top softbox gives metal a long gradient highlight. Dark by design: dark metal lands around 0.05-0.1, do not auto-expose."

@_rig
def clamshell(x):
    """Beauty clamshell: soft key above the lens axis and a fill below it; even, flattering, shadow under the chin only."""
    k = x.fill_ratio(2.0)
    x.rect("key", 0, max(x.view_el, 0) + 42, 2.8, 2.4, E_KEY, x.temp(5600))
    x.rect("fill", 0, max(x.view_el, 0) - 32, 2.8, (2.6, 1.6), E_KEY / k, x.temp(5600))
    if x.rim: x.rect("hair", 180, 55, 3.2, (2.2, 0.9), 1.0 * E_KEY * x.rim, x.temp(6000), style="strip")
    return x.studio(emitters=[], walls=0.06, strength=1.0), "Frontal and soft: best for faces/busts and labels; little form shading."

@_rig
def rembrandt(x):
    """Portrait chiaroscuro: one medium softbox 45 deg to the side and 45 deg up, deep shadow side, faint kicker."""
    s, k = x.side, x.fill_ratio(9.0)
    x.rect("key", s * 48, 46, 2.8, 1.6, E_KEY * 1.15, x.temp(5200), spread=0.7)
    x.rect("fill", -s * 40, 5, 4.0, 3.0, E_KEY * 1.15 / k, x.temp(6500))
    if x.rim: x.rect("kicker", -s * 145, 30, 3.2, (0.8, 2.2), 0.7 * E_KEY * x.rim, x.temp(6500), style="strip")
    return x.studio(emitters=[], walls=0.02, strength=1.0, bg=[0.012, 0.011, 0.01]), "Strong modelling for busts and sculpture; raise `contrast` to 16 for near-black shadows."

@_rig
def butterfly(x):
    """Paramount/butterfly: small key high on the camera axis, symmetric shadows under features, hair light behind."""
    k = x.fill_ratio(6.0)
    x.disk("key", 0, max(x.view_el, 0) + 52, 2.8, 0.8, E_KEY * 1.1, x.temp(5600), style="octa")
    x.rect("fill", 0, max(x.view_el, 0) - 35, 3.2, (2.6, 1.4), E_KEY * 1.1 / k, x.temp(5600))
    if x.rim: x.rect("hair", 180, 58, 3.0, (2.0, 0.8), 1.2 * E_KEY * x.rim, x.temp(6200), style="strip")
    return x.studio(emitters=[], walls=0.04, strength=1.0), "Symmetric glamour light; shows cheekbones/brow ridges on busts."

@_rig
def split(x):
    """Split light: a single side key at 90 deg, half the subject lit and half in shadow."""
    s, k = x.side, x.fill_ratio(14.0)
    x.rect("key", s * 90, 12, 2.8, (1.6, 2.6), E_KEY * 1.2, x.temp(5600))
    x.rect("fill", -s * 60, 5, 4.0, 3.0, E_KEY * 1.2 / k, x.temp(6500))
    return x.studio(emitters=[], walls=0.02, strength=1.0, bg=[0.012, 0.012, 0.012]), "Graphic and moody; reveals surface relief along the terminator."

@_rig
def rim_only(x):
    """Outline only: two strips behind the subject against black; the form reads as a glowing contour."""
    s = x.side; r = x.rim or 1.0
    x.rect("rim_key", s * 114, 30, 3.0, (0.8, 2.6), 2.6 * E_KEY * r, x.temp(6000), style="strip", spread=0.35)
    x.rect("rim_off", -s * 120, 30, 3.0, (0.8, 2.6), 2.0 * E_KEY * r, x.temp(6000), style="strip", spread=0.35)
    return x.studio(emitters=[], walls=0.003, strength=1.0, bg=[0.003, 0.003, 0.004]), "Teaser/silhouette look. Mean luminance is very low by design; do not auto-expose."

@_rig
def top_down_soft(x):
    """Bench / flat-lay light: a huge softbox overhead with white bounce all around; shadowless knolling shots."""
    k = x.fill_ratio(2.5)
    x.rect("top", 0, 86, 2.6, 4.2, E_KEY * 0.85, x.temp(5600))
    x.rect("side", x.side * 80, 30, 3.6, (3.0, 2.0), E_KEY / k, x.temp(5800))
    return x.studio(emitters=[], walls=0.35, floor=0.2, ceiling=0.5, strength=1.0), "Works from any camera angle but is made for top-down views of laid-out parts."

@_rig
def strip_pair(x):
    """Classic glass/chrome light: two tall strip boxes left and right on black, long clean edge reflections."""
    k = x.fill_ratio(1.3)
    x.rect("strip_key", x.side * 72, 18, 2.6, (0.75, 3.0), E_KEY * 1.1, x.temp(5800), style="strip")
    x.rect("strip_off", -x.side * 72, 18, 2.6, (0.75, 3.0), E_KEY * 1.1 / k, x.temp(5800), style="strip")
    if x.rim: x.rect("top_back", 180, 62, 3.0, (2.6, 0.8), 0.8 * E_KEY * x.rim, x.temp(6000), style="strip")
    return x.studio(emitters=[x.em(0, 84, (70, 10), 0.6)], walls=0.006, strength=1.0, bg=[0.008, 0.008, 0.01]), "Reflections ARE the picture here: the strips draw the silhouette of bottles, lenses, polished steel."

@_rig
def light_tent(x):
    """Light tent: the subject sits inside a white diffusing cube; reflection-free jewellery, watches and polished chrome."""
    x.rect("top", 0, 80, 3.0, 3.4, E_KEY * 0.45, x.temp(5600))
    return x.studio(preset="tent", strength=0.78, bg=[0.88, 0.88, 0.88]), "Nearly shadowless; chrome renders white with soft grey gradients. Add black cards (dark primitives) for edge definition."

@_rig
def museum_spot(x):
    """Gallery sculpture light: warm narrow spots from above on a dim warm room; pools of light, deep falloff."""
    s, k = x.side, x.fill_ratio(2.2)
    x.spot("spot_key", s * 35, 58, 5.0, 26, E_KEY * 0.95, x.temp(3200), radius=0.08)
    x.spot("spot_fill", -s * 50, 50, 5.5, 30, E_KEY * 0.95 / k, x.temp(3000), radius=0.08)
    if x.rim: x.spot("spot_back", -s * 160, 55, 5.0, 28, 0.9 * E_KEY * x.rim, x.temp(3400), radius=0.08)
    return x.env({"type": "museum", "rotation": round(x.cam_az + 90, 3)}, 0.32, "blur"), "Track spots at 3200 K; marble and bronze read well. Spots only cover ~1.2 R: keep the subject centred."

@_rig
def gallery_wash(x):
    """Even warm wall-washer light of a gallery: three wide soft sources from above-front, gentle shadows, skylight fill."""
    s = x.side
    x.rect("wash_key", s * 38, 52, 4.0, (2.6, 1.4), E_KEY * 0.7, x.temp(3600), spread=0.6)
    x.rect("wash_mid", 0, 58, 4.0, (2.6, 1.4), E_KEY * 0.3, x.temp(3800), spread=0.6)
    x.rect("wash_off", -s * 42, 52, 4.0, (2.6, 1.4), E_KEY * 0.7 / x.fill_ratio(2.0), x.temp(3600), spread=0.6)
    return x.env({"type": "museum", "rotation": round(x.cam_az + 90, 3)}, 0.6, "blur"), "Neutral documentation light for artefacts: everything visible, colour slightly warm."

@_rig
def window_light(x):
    """Large soft side window with mullions and negative fill: painterly falloff (Vermeer light), daylight colour."""
    s, k = x.side, x.fill_ratio(7.0)
    x.rect("window", s * 78, 18, 3.6, (3.0, 4.2), E_KEY * 1.5, x.temp(6500), style="window_panes")
    x.rect("bounce", -s * 70, 0, 4.0, 3.0, E_KEY * 1.5 / k, x.temp(4500))
    ems = [x.em(s * 78, 18, (44, 58), 5.0, kelvin(7000), "window", 0.06)]
    return x.studio(emitters=ems, walls=[0.035, 0.032, 0.028], floor=[0.03, 0.022, 0.016], ceiling=[0.06, 0.055, 0.045], strength=0.35), "The window reflects as a paned rectangle in glossy surfaces. Lower `contrast` to open the shadow side."

@_rig
def window_blinds(x):
    """Low sun through venetian blinds: hard warm stripes of light and shadow across the subject (noir / late afternoon)."""
    s, k = x.side, x.fill_ratio(8.0)
    x.sun("sun_blinds", s * 62, 32, E_KEY * 1.5, x.temp(4300), angle=1.2, gobo="blinds", gobo_scale=1.1 * x.R, gobo_rotation=8, gobo_soft=0.3, gobo_floor=0.03)
    x.rect("room_fill", -s * 50, 15, 4.0, 3.4, E_KEY * 1.5 / k, x.temp(5200))
    return x.studio(emitters=[x.em(s * 62, 25, (40, 50), 2.0, kelvin(4800), "window", 0.06)], walls=[0.03, 0.026, 0.022], strength=0.5), "Slat period is ~0.28 R; change gobo_scale on light 0 for wider/narrower stripes, or gobo to 'window'/'leaves'."

@_rig
def golden_hour(x):
    """Outdoor golden hour: low warm sun raking in from the side, long shadows, soft blue-magenta sky fill."""
    s = x.side; az = s * 80
    x.sun("sun", az, 10, E_KEY * 1.15, x.temp(3400), angle=1.0)
    x.rect("bounce", -s * 35, 5, 4.0, 3.4, E_KEY * 1.15 / x.fill_ratio(4.0), x.temp(4200))
    return x.env({"type": "golden_hour", "sun_azimuth": round(x.cam_az + az, 3), "sun_elevation": 9, "sun_disc": False}, 2.2, "env"), "Sun is a separate light (crisp shadows); the sky map carries the warm horizon glow for reflections."

@_rig
def overcast_outdoor(x):
    """Overcast daylight: one giant soft source (the whole sky), no hard shadows, true colours; good for inspection."""
    x.rect("sky_boost", x.side * 25, 70, 4.0, 5.0, E_KEY * 0.5, x.temp(6800), style="bare")
    return x.env({"type": "overcast"}, 2.1, "env"), "Flat by nature: use it to check shape and colour, not for drama."

@_rig
def noon_sun(x):
    """Clear midday sun with blue sky fill: hard short shadows, high contrast, saturated colour."""
    s = x.side; az = s * 55
    x.sun("sun", az, 60, E_KEY * 1.05, x.temp(5400))
    return x.env({"type": "sky", "sun_azimuth": round(x.cam_az + az, 3), "sun_elevation": 60, "turbidity": 3, "sun_disc": False}, 1.0, "env"), "Physically plausible sun:sky ratio (~6:1). Chrome mirrors the blue sky; glass shows a small sun highlight."

@_rig
def moonlight(x):
    """Night exterior: cool hard moon key from high on the side and deep blue ambient (day-for-night exposure)."""
    s = x.side; az = s * 72
    x.sun("moon", az, 48, E_KEY * 0.9, [0.62, 0.76, 1.0], angle=1.0)
    x.rect("sky_fill", -s * 40, 30, 4.0, 3.5, E_KEY * 0.9 / x.fill_ratio(6.0), [0.45, 0.6, 1.0])
    return x.env({"type": "night", "moon_azimuth": round(x.cam_az + az, 3), "moon_elevation": 48, "moon_disc": False}, 1.0, "env"), "Deliberately dark and blue (grey lands ~0.05); do not auto-expose it back to mid-grey."

@_rig
def dramatic_under(x):
    """Horror / campfire up-light: hard warm key from below the lens, cold rim from above-behind."""
    s = x.side
    x.rect("under", s * 14, -14, 1.45, 0.7, E_KEY * 1.3, x.temp(3400))
    if x.rim: x.rect("rim", -s * 155, 50, 3.2, (0.9, 2.4), 1.3 * E_KEY * x.rim, x.temp(9000), style="strip")
    return x.studio(emitters=[], walls=0.012, strength=1.0, bg=[0.008, 0.008, 0.012]), "The up-light sits low in front (14 deg below centre); if the floor still blocks it (flat subjects), mark the floor no_shadow or raise the subject."

@_rig
def tech_neon(x):
    """Cyber / tech look: magenta and cyan rims from behind, dim cool top fill, near-black violet environment."""
    s = x.side; r = x.rim or 1.0
    x.rect("neon_magenta", s * 100, 28, 2.8, (0.7, 2.6), 2.6 * E_KEY * r, [1.0, 0.08, 0.55], style="strip", spread=0.7)
    x.rect("neon_cyan", -s * 112, 28, 2.8, (0.7, 2.6), 2.6 * E_KEY * r, [0.05, 0.75, 1.0], style="strip", spread=0.7)
    x.rect("top", 0, 70, 3.0, (3.0, 2.0), E_KEY * 0.5, [0.75, 0.8, 1.0])
    ems = [x.em(s * 150, 10, (30, 8), 3.0, [1.0, 0.1, 0.6]), x.em(-s * 150, 30, (30, 8), 3.0, [0.1, 0.8, 1.0])]
    return x.studio(emitters=ems, walls=[0.012, 0.008, 0.03], strength=1.0, bg=[0.01, 0.006, 0.022]), "Coloured rims; keep materials neutral/dark so the colours read. Great on brushed metal and glass."

@_rig
def backlit_silhouette(x):
    """Bright glowing backdrop behind the subject with almost no front light: a clean dark silhouette, glass glows."""
    x.rect("backdrop", 180, max(x.view_el, 0) * -1 + 2, 3.5, (9.0, 7.0), E_KEY * 3.2, x.temp(6000), style="bare", camera_visible=True)
    x.rect("front_whisper", x.side * 30, 25, 4.0, 3.0, E_KEY * 3.2 / x.fill_ratio(60.0), x.temp(6000))
    return x.studio(emitters=[], walls=0.004, strength=1.0, bg="env"), "The backdrop light is camera-visible and fills the frame behind the subject. Translucent/glass parts light up from behind."

@_rig
def macro_ring(x):
    """Ring flash on the lens axis for macro/small parts: shadowless frontal light, ring-shaped catchlights."""
    p = [x.c[i] + x.f[i] * 3.0 * x.R for i in range(3)]
    x.disk("ring", 0, 0, 3.0, 0.75, E_KEY * 1.05, x.temp(5600), style="ring", pos=p)
    if x.rim: x.rect("back", 180, 45, 3.2, (2.4, 1.0), 0.6 * E_KEY * x.rim, x.temp(6000), style="strip")
    return x.studio(emitters=[x.em(0, 85, (90, 60), 0.3)], walls=0.05, strength=1.0), "Flat, forensic, detail-revealing; the ring shows up in every glossy curve (signature look)."

@_rig
def bench_tungsten(x):
    """Workbench under a warm tungsten lamp: small warm bulb above-side, fluorescent workshop ambience."""
    s, k = x.side, x.fill_ratio(4.0)
    x.bulb("lamp", s * 40, 55, 2.6, 0.28, E_KEY * 1.0, x.temp(2900))
    x.rect("fill", -s * 60, 25, 4.0, 3.0, E_KEY * 1.2 / k, x.temp(4200))
    return x.env({"type": "workshop", "rotation": round(x.cam_az + 90, 3)}, 0.45, "blur"), "Warm 2900 K lamp vs cool fluorescent tubes in reflections; add post temperature if it is too orange."

# suggested floor / backdrop (base grey, roughness) per rig: returned as rig["suggest"]["floor"], purely advisory
_FLOOR = {"product_white": (0.85, 0.5), "light_tent": (0.85, 0.5), "top_down_soft": (0.6, 0.6), "product_dark": (0.02, 0.7), "rim_only": (0.012, 0.55),
          "strip_pair": (0.015, 0.12), "tech_neon": (0.02, 0.35), "rembrandt": (0.08, 0.5), "split": (0.08, 0.5), "dramatic_under": (0.05, 0.4),
          "museum_spot": (0.16, 0.45), "gallery_wash": (0.3, 0.5), "moonlight": (0.2, 0.7), "backlit_silhouette": (0.1, 0.3), "window_blinds": (0.25, 0.5)}

# ---------------------------------------------------------------- public API
def list_rigs():
    """{rig name: one-line description}."""
    return {n: (f.__doc__ or "").strip() for n, f in _RIGS.items()}

def build_rig(name, center, radius, view_dir, up=(0, 0, 1), intensity=1.0, **opts):
    """Build a rig around the bounding sphere (center, radius) for a camera in direction view_dir.

    Returns {"lights": [core light dicts], "env": core env dict, "notes": str, "warnings": [str], "suggest": {...}}. Unknown names raise KeyError listing
    the valid ones. See the module docstring for options."""
    if name not in _RIGS:
        raise KeyError("unknown rig '%s'; available: %s" % (name, ", ".join(sorted(_RIGS))))
    x = _Ctx(center, radius, view_dir, up, intensity, opts)
    env, notes = _RIGS[name](x)
    unknown = sorted(k for k in opts if k not in OPTIONS)
    warnings = ["rig option '%s' is not known and was ignored (valid: %s)" % (k, ", ".join(OPTIONS)) for k in unknown]
    for L in x.lights:
        for k, v in list(L.items()):
            if isinstance(v, float): L[k] = round(v, 6)
            elif isinstance(v, list): L[k] = [round(c, 6) if isinstance(c, float) else c for c in v]
    base, rough = _FLOOR.get(name, (0.3, 0.55))
    backdrop = "plane" if name in ("golden_hour", "overcast_outdoor", "noon_sun", "moonlight") else "cyc"   # a cyc wall would block sun and sky
    return {"lights": x.lights, "env": env, "notes": notes, "warnings": warnings,
            "suggest": {"floor": {"base": [base] * 3, "roughness": rough}, "backdrop": backdrop}}

if __name__ == "__main__":
    for n, d in list_rigs().items():
        print("%-20s %s" % (n, d))
