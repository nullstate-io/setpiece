# Lighting guide (for AI users who cannot see the viewport)

Three layers, pick the highest one that does the job:

1. **Rigs** (`setpiece/rigs.py`): `build_rig(name, center, radius, view_dir, ...)` returns ready `lights` + `env` placed
   relative to the camera and scaled to the subject. Start here.
2. **Environment presets** (`setpiece/data/envs.json`): a named `env` dict (studio, sky, interior ...) that lights the
   scene by itself or under a rig.
3. **Core lights / env types** (`core/lights.c` header comment, `docs/CORE_SCENE_FORMAT.md`): everything by hand.

Proof sheet of every rig on a matte/chrome/glass sphere trio and the test pistol: `out/lights_rigs_sheet.png`
(regenerate with `python3 tests/lights_sheet.py`, it also prints the numbers discussed below).

## 1. Rigs

```python
from setpiece import rigs
rig = rigs.build_rig("product_dark", center=bbox_centre, radius=bbox_radius, view_dir=unit(cam_pos - centre),
                     key_side="left", contrast=None, rim=1.0, warmth=0.0, intensity=1.0)
scene["lights"], scene["env"] = rig["lights"], rig["env"]      # rig["notes"]: what it does, rig["suggest"]: floor/backdrop
```

* Camera-relative: "left/right" are picture left/right; re-run `build_rig` when the camera moves.
* Scale-free: lights are defined by the irradiance they put on the subject (standard key = 3.0), so a 5 cm lens and
  a 1 m rifle expose the same. A matte 18% grey lands at about 0.18 linear at exposure 0 with `intensity=1`.
* Options: `key_side`, `contrast` (key:fill ratio; 2 = flat, 4 = normal, 8+ = dramatic), `rim` (0 = no rim/back
  lights, 2 = strong), `warmth` (-1 cool .. +1 warm), `env_strength`, `background` ("auto", "env", "blur", "black",
  "white", "transparent" or `[r,g,b]`), `intensity` (everything; +1 stop = 2.0).
* `rig["suggest"]["floor"]` is the floor tone the rig was tuned with (dark rigs want a dark floor, high-key rigs a
  white one); `rig["suggest"]["backdrop"]` is `"plane"` for outdoor rigs: a cyclorama wall blocks sun and sky.

| Rig | Look | Use for |
|---|---|---|
| `three_point` | key + fill + strip rim, grey studio | safe default, any opaque subject |
| `softbox_key` | one big softbox, soft ambient, faint kicker | matte/painted parts, natural shadows |
| `product_white` | high-key, white cove | catalogue shots, light subjects on white |
| `product_dark` | black studio, two rim strips, top gradient | dark metal, firearms, cameras, dark-on-dark |
| `clamshell` | soft key above + fill below the lens | faces/busts, labels, engraved text |
| `rembrandt` | 45/45 key, deep shadow side | busts, sculpture, relief |
| `butterfly` | high frontal key, hair light | symmetric busts, glamour |
| `split` | 90 deg side key | texture/relief, moody |
| `rim_only` | contour light on black | teasers, silhouettes |
| `top_down_soft` | huge overhead softbox + bounce | flat-lays, exploded/knolled parts, bench shots |
| `strip_pair` | two tall strips on black | glass, bottles, lenses, polished chrome |
| `light_tent` | white diffuser all around | jewellery, watches, mirror-like parts |
| `museum_spot` | warm narrow spots, dim gallery | marble/bronze sculpture, artefacts |
| `gallery_wash` | even warm wash + skylight | documentation of artefacts |
| `window_light` | big paned side window, negative fill | painterly still life, busts |
| `window_blinds` | sun through venetian blinds (gobo) | noir, late afternoon mood |
| `golden_hour` | low warm sun + glowing sky | outdoor hero shots, warm metal |
| `overcast_outdoor` | whole-sky soft light | inspection, true colour, cars |
| `noon_sun` | hard sun + blue sky | outdoor realism, hard shadows |
| `moonlight` | cool hard moon, blue ambient | night scenes (dark by design) |
| `dramatic_under` | warm up-light + cold rim | horror, campfire, villain shots |
| `tech_neon` | magenta/cyan rims | tech products, cyber look |
| `backlit_silhouette` | glowing backdrop, no front light | silhouettes, translucent/glass parts |
| `macro_ring` | ring flash on the lens axis | small parts, macro, forensic detail |
| `bench_tungsten` | warm bulb + fluorescent workshop | workbench scenes, tools |

### Which rig for which material

* **Matte / parkerised / painted metal, polymer**: `three_point`, `softbox_key`; `product_dark` for a hero shot.
  Matte surfaces only show form through light direction: keep `contrast` >= 3.
* **Dark-on-dark (black gun on black)**: `product_dark` or `rim_only`. The subject is separated by rim strips, not by
  exposure: do not brighten the whole image, raise `rim` (1.5-2) instead.
* **Chrome, polished steel, mirrors**: the surface shows only reflections. Use big shaped sources: `strip_pair`
  (long edge highlights on black), `light_tent` (clean white with soft gradients), `product_white`. A chrome subject
  on a dark rig looks black with thin highlights: that is correct, widen the sources or switch rig if unwanted.
* **Glass, lenses, liquids**: `strip_pair` (bright edges on dark = "dark field" look) or `backlit_silhouette`
  (bright field, dark edges). Front softboxes alone make glass disappear. Give the render `max_depth` >= 8 and
  `transmission_depth` >= 16.
* **Marble, plaster, stone (subsurface)**: `museum_spot`, `rembrandt`, `window_light`. Side/back light shows
  translucency; frontal light flattens it.
* **Portrait-like busts**: `rembrandt` (character), `butterfly` / `clamshell` (flattering, symmetric), `split`
  (drama), `window_light` (painterly).
* **Wood, leather, fabric**: `window_light`, `softbox_key`, `bench_tungsten`; grazing light (`split`) shows grain.
* **Small parts / engraving / macro**: `macro_ring`, `top_down_soft`.

## 2. Core light features (per light JSON)

| Key | Lights | Meaning |
|---|---|---|
| `style` | rect, disk | emission texture seen in reflections, power preserved: `bare`, `softbox` (hot centre, dark rim), `strip`, `octa`, `ring`, `umbrella`, `window_panes` (mullions). Holes are real holes. |
| `spread` | rect, disk | 1 = lambertian panel, 0.3-0.6 = gridded softbox (beam narrows, less spill on floor/background) |
| `radius` | point, spot | > 0 makes a real small bulb: soft shadow edges, visible in reflections |
| `cone`, `blend` | spot | full cone angle in degrees, soft edge fraction |
| `gobo`, `gobo_scale`, `gobo_rotation`, `gobo_soft`, `gobo_floor` | spot, sun | projected pattern `blinds`, `window`, `leaves`, `grid`. Spot: pattern spans the cone, scale = repeats. Sun: one pattern unit = `gobo_scale` metres, centred on the light's `pos`. |
| `angle` | sun | disc diameter in degrees (0.53 real sun; 2-5 softer shadows). The disc is visible in reflections and through glass. |
| `camera_visible`, `reflect_visible` | area, sun | show the emitter to camera rays / to reflection rays |

`style` and `gobo` are read by lights.c from the scene's `lights` array; the scene must contain an `env` block (any
type) for them to be picked up.

## 3. Environments (`"env": {"type": ...}`)

`studio` (`preset`: `soft_overhead`, `two_strips`, `three_softboxes`, `tent`, `black_studio`, `white_cove`, or your own
`emitters` list), `sky` (clear sky: `sun_elevation`, `sun_azimuth`, `turbidity`, `ground_albedo`, `sun_disc`),
`overcast`, `golden_hour`, `sunset`, `night`, `room`, `museum`, `workshop`, `gradient`, `color`, `hdr` (`file`).
All take `strength`, `rotation` (degrees about Z) and `background`. Named, documented parameter sets are in
`setpiece/data/envs.json` (`envs[name].params`, `param_docs`).

Azimuth convention: degrees counter-clockwise from +X seen from above. Presets assume the camera stands on the -Y
side; set `rotation = camera_azimuth + 90` to keep a preset aligned with another camera (rigs do this for you).

Background (what camera rays see when they miss everything; lighting is unaffected):
`{"mode": "env"}` the environment itself, `"blur"` (+ `"blur": 0..1`) a defocused copy so emitters do not distract,
`"color"`, `"gradient"` (`top`, `bottom`, screen-space), `"transparent"` (alpha 0), `"backplate"` (`file`, screen-fit);
`strength` scales env/blur/backplate.

## 4. Reading the numbers

`<image>.stats.json` has `mean_luminance` (linear, whole frame) and `coverage` (fraction of pixels on geometry).
With AOVs (`output.prefix`) compute per-object numbers from `beauty.npy` + `objid.npy`; `tests/lights_sheet.py`
shows how (subject mean, 90th percentile, background mean, edge separation).

| Number (linear, exposure 0) | Healthy | Meaning / fix when outside |
|---|---|---|
| subject mean luminance | 0.06-0.25 (0.02-0.08 for low-key rigs) | < 0.03: under-lit, raise `intensity` or lower `contrast`. > 0.4: blown, lower `intensity`. |
| subject p90 | 0.15-0.6 | > 1.0 on non-metal: highlights clip, lower `intensity` or use a larger/softer source |
| p90 / mean | 1.5-4 | < 1.3: flat (raise `contrast`, use `rembrandt`/`split`). > 6: only hot spots (chrome on a dark rig: use `light_tent`/`strip_pair`) |
| background mean vs subject edge | differ by > 8% of display range on most of the outline | "edge separation" < 0.4: subject merges with background. Raise `rim`, change background tone, or switch to `product_dark` / `product_white` |
| mean_luminance of the frame | 0.1-0.4 normal, < 0.05 low-key, > 0.6 high-key | dark rigs (`rim_only`, `moonlight`, `product_dark`, `strip_pair`, `tech_neon`) are dark on purpose: never auto-expose them to mid-grey |

## 5. Common problems and fixes

* **Subject is a dark blob**: dark material on a dark rig without rims: `rim=1.5`, or `product_dark`; check the rim
  is not blocked by a backdrop wall.
* **Flat, no shape**: fill too strong or frontal light: `contrast=6`, move to `rembrandt`, or `key_side` the other way
  so the key rakes across the detailed side.
* **Blown floor or background**: use the rig's suggested floor tone, lower `env_strength`, add `spread: 0.5` to the
  offending light.
* **Chrome looks black**: nothing bright to reflect. Use `light_tent`, `strip_pair`, `product_white`, or an env with
  large emitters (`studio` `tent` / `white_cove`).
* **Glass invisible**: needs edge lighting (`strip_pair`) or a bright background (`backlit_silhouette`).
* **Noisy shadows / speckles**: small bright sources seen through glossy bounces. Enlarge the light or the sun
  `angle`, raise spp, keep `clamp` around 8.
* **Hard, ugly shadow**: source too small or too far: size is what makes light soft. Use `softbox_key` or
  `top_down_soft`.
* **Sun or moon rig is dark**: a cyclorama or wall stands between the sun and the subject: use a plane floor.
* **Light under the floor** (`dramatic_under`, tall strips): set the floor material `no_shadow`, or raise the subject.
* **Wrong side lit**: `key_side="right"`; check `view_dir` points from the subject TO the camera.
* **Colours too warm/cool**: `warmth=-0.5..0.5` on the rig, or post `temperature`.

## 6. Correctness

`python3 tests/lights_furnace.py` renders a diffuse and a glossy plane under every light type and environment with
light sampling + MIS and again as a brute-force BSDF-sampling reference (`SETPIECE_LIGHTS_NEE=0`), or against the
analytic value for delta lights, and fails if the means differ by more than a few percent (27 cases, all within ~1%).

Other checks: `tests/lights_noise.py` (contribution-weighted light selection vs uniform at equal spp: 2.65x less noise
with 40 small bulbs, 1.15-1.3x on 3-4 light rigs), `tests/lights_sheet.py` (rig contact sheet + exposure/edge numbers),
`tests/lights_envs_sheet.py` (every `envs.json` preset, light styles, gobos -> `out/lights_envs_sheet.png`).

Known limits: light selection is O(lights) per shading point (fine to a few hundred lights, no light tree); the
environment's share of light samples is one scene-wide constant; a sun disc baked into a `sky` map is at least
~1.1 deg wide at the default 1024x512 (use a `sun` light for crisp shadows, as the outdoor rigs do); the core
environment turns about Z only, so rigs with a non-Z `up` keep their lights correct but not their env emitters.
