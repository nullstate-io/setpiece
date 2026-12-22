# Setpiece render QA (`setpiece.qa`, `setpiece.autofix`): the eyes of an LLM caller

You cannot look at the image, so QA measures it for you. After every render call `setpiece.qa.analyze`; it returns a JSON
report with numeric metrics and a list of issues. Each issue has a stable `code`, a `severity`, a message with the
numbers, a machine-usable `fix` (applied by `setpiece.autofix.apply`) and a `hint` saying what to change by hand when no
automatic fix exists. Trust `ok` and the issue codes; do not chase `info` issues.

## API

```python
from setpiece import qa, autofix
report = qa.analyze(resolved_scene, prefix, stats=None, intent=None)   # dict, see "Report"
print(qa.describe(report))                                              # <= 12 lines of plain text
new_scene, rerender = autofix.apply(resolved_scene, report)             # rerender: "none" | "post" | "full"
```
CLI: `python3 -m setpiece.qa scene.core.json [--intent '{"view":"front"}'] [--describe] [--fix fixed.core.json]`
prints the JSON report (exit code 0 = ok, 1 = errors). `--fix` also writes the auto-fixed scene.

- `resolved_scene`: the core scene dict (docs/CORE_SCENE_FORMAT.md). It must have been rendered with `output.prefix`
  set, so the AOVs exist at `<prefix>.<aov>.npy`. The final PNG at `output.image` is read as well: clipping is judged on
  what the viewer sees, after tone mapping. Relative model paths resolve against `resolved_scene["_base_dir"]` (the
  CLI sets it) or the working directory.
- `stats`: the stats JSON dict (`object_names`); read from `output.stats` / `<image>.stats.json` when omitted.
- `intent` (every key optional) tells QA what you MEANT, which turns silent mistakes into errors:

| key | meaning |
|---|---|
| `shot` | free name. Words change behaviour: `macro/detail/close/crop` allow cut-off and shallow focus; `low/below/worm` allow a camera below the subject; `shallow/bokeh/portrait` allow thin depth of field; `exploded/section/float` allow detached or floating parts; `dutch/tilt` allow roll; `warm/cool/gel/neon/night` allow a colour cast |
| `view` | `"front" "back" "left" "right" "top" "bottom" "34" "34l" "low34" "rear34" "rear34l" "high34" "profile"` or `{"azimuth": deg, "elevation": deg}`. Azimuth 0 = camera at -Y of the subject (its front), +90 = camera at +X, 180 = behind. Same convention as `setpiece.quick` |
| `fill` | wanted size of the subject: the larger of bbox width/frame width and bbox height/frame height. Default 0.75 |
| `must_see` | list of node-name regexes that must be visible and lit |
| `focus_on` | node regex or world point `[x,y,z]` that must be sharp |
| `subject_nodes` | list of regexes selecting the subject. Default: every object that is not a stage object (plane/cyc primitive, or a name starting with backdrop, floor, ground, cyc, stage, plane, wall, sweep, studio) |
| `background` | `"light"`, `"dark"` or `"any"` |
| `mood` | `"neutral"` (default), `"high_key"`, `"low_key"`: moves the exposure target |

## Report

```jsonc
{ "ok": true,                 // no issue of severity "error"
  "score": 0-100,             // 100 - 30 (first error) - 14 (each further error) - 6/warn - 1/info - 0.12*(100-composition_score); capped at 59 with any error
  "summary": "one sentence",
  "metrics": { ...flat numbers, all listed below... },
  "issues": [ { "code": "EXPOSURE_BLOWN", "severity": "error|warn|info", "message": "...numbers...",
                "fix": {"action": "exposure_ev", "delta_ev": -3.4, "rerender": "post"} | null, "hint": "..." } ],   // errors first
  "objects": { "<node name>": {"pixels": n, "visible_fraction": f, "mean_luminance": l, "bbox_px": [x0,y0,x1,y1] | null, "stage": bool, "subject": bool} } }
```
`visible_fraction` = visible pixels / area of the node's projected bounding box hull inside the frame (a box is larger
than the part, so 0.3-0.7 is typical for a fully visible part; 0 = hidden). `mean_luminance` is display-referred (0..1).

Severity: `error` = the image is wrong, fix before showing anyone. `warn` = visibly sub-optimal. `info` = context only.

## The fix loop

```python
scene = resolved; rounds = 0
while True:
    render(scene)                                   # setpiece_core render
    rep = qa.analyze(scene, scene["output"]["prefix"], intent=intent)
    if rep["ok"] or rounds == 3: break
    scene, rr = autofix.apply(scene, rep); rounds += 1
    if rr == "none": break                          # nothing automatic left: read the hints
    if rr == "post": run("setpiece_core post scene.json"); ...re-analyze without rendering
```
`"post"` means only `scene["post"]` changed: `setpiece_core post scene.json` re-tonemaps the saved AOVs in milliseconds.
`"full"` needs `setpiece_core render`. Measured on the self-test set: every fixable break is clean in 1 round for camera,
focus, framing, geometry, glass and noise problems, and in at most 3 rounds for lighting/exposure problems that need a
re-measurement after the lights changed; see "Self-test" below.

`apply` never edits its input. It fixes errors and warnings (not infos), one fix per action kind per round, and writes
what it did to `new_scene["_autofix_log"]` (`[{round, action, code, detail, skipped?}]`; the core ignores the key).
Anti-oscillation: the first reversal of an exposure step is applied in full (a normal overshoot correction), every
further consecutive sign reversal halves the step; camera dolly steps are halved when the dolly
direction flips; light/material scale factors are damped (`factor ** 0.5**n` on the n-th repeat); each action kind is
skipped after its repeat limit (exposure 6, camera 6, focus 4, samples 4, others 2-3) with a `skipped` reason in the
log. When the camera is moved to a different view (empty frame, below floor, wrong side, inside geometry, must-see
orbit), image-based light/exposure fixes are deferred to the next round; when lights or the backdrop are changed
(`separate`, `scale_light`), exposure fixes other than `EXPOSURE_BLOWN` are deferred likewise (log reason `deferred`). If `post.exposure` would exceed +-5 EV the
correction is moved into the light powers instead (rerender "full").

### Fix actions (`issue["fix"]["action"]`)

| action | parameters | effect | rerender |
|---|---|---|---|
| `exposure_ev` | `delta_ev` | `post.exposure += delta_ev`. Computed in closed form from the linear beauty AOV through the MEASURED tone curve, so one pass lands on target. When the target lies outside the display range present in the image (errors above ~3 EV) the curve is extrapolated with a standard filmic shape: exact with the filmic tone map, within ~1.5 EV with others, and the second pass is exact | post |
| `contrast` | `factor` | `post.contrast *= factor` (max 2) | post |
| `post_gain` | `gain [r,g,b]` | `post.gain *= gain` (white balance; needs a post module that honours `gain`) | post |
| `set_camera` | `camera {pos,target,up,ortho_height,focus_dist}`, `remove [keys]`, optional `rotate_rig {pivot, degrees}` | absolute new camera: orbit to the intended side, level the horizon, dolly/pan to the intended fill. One shared fix for all view/framing issues of a report. When the orbit exceeds 15 deg of azimuth, `rotate_rig` turns every light and the plane/cyc backdrop about the vertical axis through the subject by the same angle, so the lighting design and the seamless background follow the camera | full |
| `add_light` | `light {...}` | append a light (`qa_key`) | full |
| `set_focus` | `focus_dist`, `fstop` (or `aperture`) | focus on `focus_on` (else the depth that balances near/far blur), stop down until the subject depth range is inside the blur limit (max f/32). Not stopped down for macro/shallow shots | full |
| `scale_light` | `light` (name), `factor` | multiply one light's power | full |
| `separate` | `scale_light {light,factor}` and/or `add_light {...rect light "qa_rim"...}`, `scale_material {material,factor}` or `scale_background {factor}` | boost the existing rim light (name matching rim/back/hair/kick/edge) or add one behind the subject, and lighten/darken the backdrop material. The light the rim throws on the floor is estimated first, so the material is lifted only by what is still missing, never into clipping, and always with its hue kept | full |
| `increase_samples` | `spp`, `adaptive`, `clamp` | more samples / lower adaptive threshold / firefly clamp | full |
| `set_render` | `transmission_depth`, `max_depth` | raise path depth limits (black glass) | full |
| `snap_to_floor` | `model` index or `primitive` name, `dz`, `follow_camera` | add `dz` to the model transform's z translation; camera and lights follow when it is the only subject | full |

## Issue codes

Display values are sRGB-encoded 0..1 read from the PNG. "Subject" = pixels of the subject objects (objid AOV).

### Exposure
| code | severity | fires when | fix |
|---|---|---|---|
| `EXPOSURE_BLOWN` | error | `blown_diffuse_frac_subject` > 0.03, or `exposure_key` > target + 0.24 | `exposure_ev` (also brings the 97th percentile of diffuse subject luminance under display 0.90) |
| `EXPOSURE_HOT` | warn | `blown_diffuse_frac_subject` > 0.008, or key > target + 0.14 | `exposure_ev` |
| `EXPOSURE_UNDER` | warn / error | key < target - 0.14 / - 0.24 | `exposure_ev` (limited so the background's 90th percentile stays under display 0.93) |
| `EXPOSURE_CRUSHED` | warn / error | light level is right but `crushed_frac_subject` > 0.45 / 0.70 (very dark finish), mood not low_key | `exposure_ev` +0.3..1 EV; real cure is in the hint (lighter material, reflected softbox) |
| `EXPOSURE_BACKGROUND_BLOWN` | warn / error | `clip_frac_background` > 0.2 / > 0.35 (any colour channel clipped) unless mood high_key / background light. An automatic fix that causes the error is reverted | hint |
| `EXPOSURE_LOW_CONTRAST` | warn | `dynamic_range_used` (p99 - p1) < 0.22, subject >= 3% of the frame and no pending view/framing issue | `contrast` |
| `BACKGROUND_MISMATCH` | warn | intent background light but `background_median` < 0.55, or dark but > 0.30 | hint |

`exposure_key` is an incident-light reading: the median of beauty/albedo over DIFFUSE surfaces (metallic <= 0.3, not
glass) in and around the subject bbox gives the illumination; a surface a quarter of the way from an 18% grey
card and the subject's median albedo (`0.18^0.75 * albedo^0.25`) under that illumination is pushed through the measured tone curve. Targets:
neutral 0.46 (the sRGB value of 18% grey), high_key 0.58, low_key 0.32. The stock `setpiece.quick` rig reads 0.41 with the
baseline filmic post and 0.47-0.54 with the current post module. This is why a black pistol on grey paper is not "under-exposed" and a white
bust is not "over-exposed". Clipped pixels (max channel >= 0.98) count as blown DIFFUSE only when their
beauty/albedo ratio is below 4x the illumination; brighter ones are specular highlights and are fine
(`specular_clip_frac_subject`).

### Framing
| code | severity | fires when | fix |
|---|---|---|---|
| `FRAMING_CUT_OFF` | error | subject pixels on a frame border (>= 1% of that border, min 3 px); not for macro/detail shots | `set_camera` (fit from the scene bounding boxes) |
| `FRAMING_TOO_SMALL` | warn / error | `fill` < 0.60 x target / < 0.36 x target (0.45 / 0.27 for the default 0.75) | `set_camera` (exact dolly + pan from the measured bbox) |
| `FRAMING_TOO_TIGHT` | warn | `fill` > max(0.965, target + 0.15), or > target / 0.6 when intent gives `fill` | `set_camera` |
| `FRAMING_OFF_CENTRE` | warn | bbox centre more than 20% of the frame from the centre | `set_camera` (pan) |

Perspective dolly: new distance = old x fill/target along the view axis at the subject's median depth; pan moves
`pos` and `target` together by the bbox-centre offset converted to metres at that depth. Ortho: `ortho_height` scales.

### View
| code | severity | fires when | fix |
|---|---|---|---|
| `VIEW_WRONG_SIDE` | error | intent `view` given and azimuth error > 30 deg or elevation error > 20 deg | `set_camera` (orbit + refit) |
| `VIEW_CAMERA_BELOW_FLOOR` | error | camera z below the floor/cyc primitive under the subject | `set_camera` (elevation 12 deg or the intent) |
| `VIEW_FROM_BELOW` | warn | elevation < -5 deg, no low-angle intent | `set_camera` |
| `VIEW_UPSIDE_DOWN` | error | world +Z points down in the image (roll > 90 deg) | `set_camera` (up = [0,0,1]) |
| `VIEW_TILTED` | warn | horizon roll > 2 deg (not for dutch/tilt shots) | `set_camera` |
| `VIEW_CAMERA_INSIDE` | error | camera position inside the subject's overall bounding box (`camera_inside_subject_bbox`), or > 30% of hit pixels closer than 4% of the subject distance (`near_hit_frac`), or inside one part's box with > 5% such pixels; not for macro/detail shots | `set_camera` |
| `VIEW_SUBJECT_OCCLUDED` | error | visible subject pixels < 15% of the projected bbox hull area | `set_camera` when the camera is low, else hint |
| `RENDER_EMPTY` | error | fewer than max(8, 0.002% of frame) subject pixels; the message says whether the subject is hidden behind an object (named) or outside the view | `set_camera` |

### Focus
| code | severity | fires when | fix |
|---|---|---|---|
| `FOCUS_MISSED` | error | blur circle at the subject's median depth (or the `focus_on` target) > 2 x limit and < 50% of the subject sharp | `set_focus` |
| `FOCUS_SHALLOW` | warn / error | `focus_sharp_frac` < 0.8 / < 0.5 while focus is on the subject; not for macro/shallow shots | `set_focus` (stops down) |
| `FOCUS_BLUR_MEASURED` | warn | the lens model predicts a sharp subject (or the camera is a pinhole / ortho) but measured `edge_blur_px` > 4.5: over-smoothed denoise, haze, low resolution | hint |

Blur circle diameter in pixels for depth z (thin lens, the core's model): `lens_radius * H * |z - focus| / (z * focus * tan(fov/2))`,
with `lens_radius = focal_mm / (2 * fstop) / 1000`, `focal_mm = sensor_height_mm / 2 / tan(fov/2)` (24 mm sensor default).
Limit (`coc_threshold_px`) = max(1.5, H/500) px. `edge_blur_px` is an independent measurement that uses neither the
lens model nor the object mask: the width of the steepest edge around the subject in the albedo and normal AOVs
(value range / 99.5th-percentile gradient). Measured: 1.7-2.9 on sharp renders, 5.5-7.3 on the defocused profile shot.

### Separation, visibility, detail
| code | severity | fires when | fix |
|---|---|---|---|
| `SEPARATION_LOW` | warn / error | silhouette split into 8 angular sectors; a sector is weak when inner-band vs outer-band contrast (luminance, or 0.6 x RGB distance) < 0.07; fires at >= 40% / >= 60% weak sectors; always an error when both sides of the outline are darker than 0.15 or brighter than 0.9. Message names the weak sides and the kind (dark on dark, light on light, same tone) | `separate` |
| `VISIBILITY_MUST_SEE_HIDDEN` | error | a `must_see` pattern has < max(24, 0.03% of frame) visible pixels | `set_camera` orbit toward the part when its position says which side it is on; else hint |
| `VISIBILITY_MUST_SEE_DARK` | error | `must_see` part visible but mean display luminance < 0.06 | `exposure_ev` |
| `VISIBILITY_NO_SUCH_NODE` | warn | a `must_see` pattern matches no object (message lists the names) | - |
| `VISIBILITY_PART_HIDDEN` | info | subject parts in frame with zero pixels (normal for internals) | - |
| `DETAIL_INVISIBLE` | warn | surface detail exists (top 15% local variation of the normal/albedo AOVs inside the subject) but its display contrast (`detail_contrast`: median 5x5 local std at those pixels, noise variance subtracted) < 0.022 and subject median < 0.20 (measured: 0.034-0.05 on readable renders, 0.011 on the 0.004-albedo finish): engraving on a too-dark finish | `exposure_ev` up to +0.7 EV (limited so the background stays under display 0.88); the real cure is the hint: lighter finish or a raking light |

### Lighting
| code | severity | fires when | fix |
|---|---|---|---|
| `LIGHT_FLAT` | warn | `shadow_depth` < 0.24 (the subject casts almost no shadow) AND (`shading_directionality` < 0.45 OR within-part `shading_ratio_p90_p10` < 2.0): looks pasted on. Measured: shadow depth 0.16-0.21 under a uniform environment, 0.28-0.65 under the studio rig | `add_light` (a key 40 deg off axis, 45 deg up, sized to 1.5x the current illumination; exposure is re-measured next round) |
| `LIGHT_HARSH` | warn | > 35% of the subject pure black (< 0.015) with shading ratio > 30, albedo not dark | `scale_light` fill x2.5 when a light named fill exists |
| `LIGHT_COLOR_CAST` | warn | grey-world on neutral-albedo pixels: max/min channel of beauty/albedo - 1 > 0.30 | `post_gain` |
| `LIGHT_NO_SPECULAR` | warn | a well visible glossy metal (metallic >= 0.7, roughness <= 0.35, >= 1% of frame) with p99/median luminance < 2.5 and brightest display < 0.6: reads as plastic | hint |

`shading_directionality` is the length of the least-squares gradient of log-luminance against the normal AOV, fitted
WITHIN each part (per-object means removed, so material differences do not count): 1.0 means brightness changes e-fold
per unit change of normal. `key_dir_x/y/z` is that gradient's direction, the world direction TOWARD the brighter side;
on metals it follows reflections, so treat it as a rough estimate (`shading_normal_r2` = variance explained).
`shadow_depth` = 1 - (3rd percentile / median) of beauty/albedo on the stage next to the subject: how dark the cast shadow is.

### Noise
| code | severity | fires when | fix |
|---|---|---|---|
| `NOISE_HIGH` | warn / error | `noise_sigma_display` > 0.045 / > 0.085 (measured without denoiser: 1 spp 0.14, 8 spp 0.042, 16 spp 0.03): robust sigma (1.4826 x MAD) of PNG luminance minus its 5x5 median, in flat regions (same object, no normal/albedo gradient). Measured on the final image, so it is the residual AFTER denoising | `increase_samples` (spp x (sigma/0.027)^2, max x16, max 1024; adaptive threshold lowered) |
| `NOISE_DENOISED_HEAVY` | warn / error | the final image is clean (`noise_sigma_display` <= 0.045) but the pre-denoise noise `noise_sigma_raw` is > 0.07 / > 0.11 (about 3 spp / 1-2 spp). `noise_sigma_raw` = grain of the beauty AOV seen through the tone curve, or (when the beauty AOV is itself denoised) the value expected from the sample count: 0.14 below 2 spp, 0.08 below 4 spp: the denoiser is hiding an under-sampled render, detail is blotchy | `increase_samples` |
| `NOISE_FIREFLIES` | warn | isolated pixels > 12x their 5x5 median and above display white, more than max(3, 0.01% of frame) | `increase_samples` with `clamp` <= 4 |

### Geometry (from the scene JSON + `setpiece_core info`, no pixels needed)
| code | severity | fires when | fix |
|---|---|---|---|
| `GEOM_FLOATING` | warn / error | lowest point of a model > 2% / > 8% of the subject diagonal above the floor primitive | `snap_to_floor` |
| `GEOM_SUNK` | warn / error | model > 3% / > 12% of the diagonal below the floor | `snap_to_floor` |
| `GEOM_MIRRORED_NODE` | warn | a `models[].nodes[name].transform` has a negative determinant: the part is a mirror image | hint |
| `GEOM_MIRRORED_MODEL` | warn | a `models[].transform` has a negative determinant | hint |
| `GEOM_DETACHED_PART` | warn | a node with an override transform whose bbox (padded 2%) touches no other subject node; not for exploded shots | hint |
| `GEOM_SCALE_OUTLIER` | warn | a model is < 1% of the size of the largest model (mm vs m) | hint |
| `GEOM_DUPLICATE_NODE` | warn | two nodes with identical world bbox and triangle count (model listed twice: z-fighting) | hint |
| `GEOM_FLIPPED_NORMALS` | warn | only when an optional `<prefix>.backface.npy` AOV exists: > 15% of the subject seen from its back side (`backfacing_frac`) | hint |
| `RENDER_NAN` | error | NaN/Inf pixels in the beauty AOV | `increase_samples` with clamp; see hint |
| `RENDER_MISSING` | error | no `<prefix>.beauty.npy` | - |

### Glass
| code | severity | fires when | fix |
|---|---|---|---|
| `GLASS_BLACK` | error | a transmissive object (material transmission > 0.5, or albedo AOV = 1) has > 50% of its pixels below display 0.03 while the ring around it has median > 0.15 | `set_render` (transmission_depth x4, at least 32; max_depth >= 8) |
| `GLASS_NO_REFLECTION` | info | brightest glass pixel < surroundings + 0.06: no highlight | hint |

Other: `INTENT_UNKNOWN_VIEW`, `INTENT_BAD_REGEX` (info), `QA_INTERNAL` (info: a fix could not be computed),
`QA_INTERNAL_ERROR` (error: QA itself failed on this input, the image is unverified; `analyze` never raises).

## Metrics (`report["metrics"]`, all numbers)

- Frame: `width height stride` (statistics use every `stride`-th pixel above 0.35 MP; bbox, pixel counts, noise and
  sharpness use full resolution), `nan_pixels`, `display_from_png` (0 = PNG missing, a filmic curve was assumed),
  `analysis_seconds`, `errors warnings infos`.
- Subject: `subject_pixels subject_area_frac subject_diag_m subject_expected_px subject_objects subject_objects_hidden`.
- Exposure: `exposure_key exposure_key_target exposure_ev_to_target illumination subject_albedo_median exposure_ref_diffuse
  post_exposure_ev subject_median subject_mean background_median clip_frac clip_frac_subject clip_frac_background
  blown_diffuse_frac_subject specular_clip_frac_subject crushed_frac crushed_frac_subject subject_black_frac
  display_p01 display_p50 display_p99 dynamic_range_used histogram_bimodality tone_white_linear linear_over_white_frac`.
  (`tone_white_linear` = scene-linear luminance that reaches display 0.98 under the measured tone curve;
  `linear_over_white_frac` = fraction of pixels above it; `histogram_bimodality` = (skew^2+1)/kurtosis, > 0.555 = two-peaked.)
- Framing: `fill fill_w fill_h fill_target centre_offset_x centre_offset_y margin_min edge_touch_px cut_off`.
- View: `view_azimuth view_elevation view_azimuth_error view_elevation_error camera_distance_m horizon_tilt_deg
  camera_below_floor near_hit_frac camera_inside_subject_bbox`.
- Focus: `lens_radius_mm fstop_effective focus_dist_m coc_threshold_px subject_depth_near subject_depth_median
  subject_depth_far focus_sharp_frac coc_median_px coc_target_px coc_max_px edge_blur_px subject_sharpness`.
- Separation: `separation_min separation_mean separation_weak_frac edge_inner_median edge_outer_median`.
- Detail and light: `detail_pixels_frac detail_contrast subject_local_contrast shading_directionality shadow_depth
  shading_ratio_p90_p10` (within-part luminance p90/p10) `shading_normal_r2
  key_dir_x key_dir_y key_dir_z key_elevation_deg key_azimuth_rel_camera_deg color_cast cast_r_over_g cast_b_over_g`.
- Noise: `spp_mean noise_rel_aov noise_sigma_display noise_sigma_raw flat_region_frac firefly_count`.
- Geometry: `floor_z subject_floor_gap_m subject_floor_gap_rel model_scale_ratio_min backfacing_frac` (only with the optional
  backface AOV). Glass: `glass_objects glass_black_frac`.
- Composition: `centroid_x centroid_y thirds_distance` (distance of the subject centroid to the nearest of the frame
  centre and the four rule-of-thirds points, frame units), `negative_space balance_x balance_y composition_score`
  (100 - 150 x thirds_distance - 60 x fill error beyond 0.1 - 25 if cut off - penalty above 97% negative space).

A metric is absent when it cannot be measured (for example separation without a subject); -1 means "not measurable".

## Limits you should know

- Subject geometry comes from node bounding boxes, not meshes: floating/sunk and fit-camera are exact for the lowest
  and outermost points, `visible_fraction` is approximate.
- The core flips shading normals toward the viewer, so flipped-normal / back-face detection from the normal AOV is not
  possible; camera-inside-geometry is detected from depth and bounding boxes instead.
- Mirrored parts are detected from transforms (negative determinant) only. A part authored mirrored inside the GLB
  cannot be seen numerically: name it in `must_see` and check `objects[name]`.
- `LIGHT_COLOR_CAST`'s `post_gain` fix needs a post module that implements `post.gain`.
- Thresholds were tuned on product-style renders (one subject on a backdrop). Pass `intent` for anything unusual.

## Self-test

`SETPIECE_THREADS=1 nice python3 tests/qa_selftest.py` (about 7 min cold on a loaded 2-core machine, 2 min with the render
cache in `out/qa/`) renders 3 known-good and 25 deliberately broken scenes of the M1911 model at 330x220 / 16 spp,
checks that the expected code fires, runs the autofix loop (<= 3 rounds) and prints a pass/fail table.
Before/after pairs are saved as `out/qa_before_<case>.png` / `out/qa_after_<case>.png`.

Result: 33/33 pass (28 scenes + 5 synthetic checks) with the baseline core (no denoiser, filmic post) AND with the
current core (denoiser, new post module). The table shows the baseline-core run; differences with the current core:
`spp_1` fires `NOISE_DENOISED_HEAVY` instead of `NOISE_HIGH` (the denoiser hides the grain), `lights_x0.04` needs 3 rounds
(the first EV estimate is extrapolated outside the measured tone curve and overshoots by ~1.5 EV), `black_on_black` and
`dark_finish` need 2, `flat_light` 3, and `mirrored_part` additionally fires `GEOM_FLIPPED_NORMALS` (backface AOV).

| case | break | code fired | rounds to clean | score before -> after |
|---|---|---|---|---|
| good_34 / good_front / good_ortho | none | no errors, no warnings | - | 96 / 96 / 98 |
| lights_x12 | all light powers x12 | EXPOSURE_BLOWN (fix -3.52 EV, exact value 3.58) | 1 (post only) | 59 -> 96 |
| lights_x0.04 | all light powers x0.04 | EXPOSURE_UNDER (fix +4.69 EV, exact value 4.64) | 1 (post only) | 59 -> 96 |
| camera_below_floor | camera 0.35 m under the floor | VIEW_CAMERA_BELOW_FLOOR + RENDER_EMPTY | 1 | 44 -> 97 |
| wrong_side | rendered rear34l, intent 34 | VIEW_WRONG_SIDE | 1 | 59 -> 96 |
| profile_defocus | f/1.4, focus at 10 km | FOCUS_MISSED | 1 | 59 -> 97 |
| shallow_dof | f/1.2 on a 3/4 view | FOCUS_SHALLOW | 1 | 59 -> 96 |
| subject_tiny / ortho_tiny | camera 4.5x too far / ortho_height x4 + pan | FRAMING_TOO_SMALL | 1 | 59 -> 97 / 99 |
| subject_cut_off | zoom 2.6 | FRAMING_CUT_OFF | 1 | 59 -> 96 |
| off_centre | target panned 0.1 m | FRAMING_OFF_CENTRE (warn) | 1 | 89 -> 97 |
| black_on_black | black model, black backdrop | SEPARATION_LOW | 1 | 59 -> 96 |
| dark_finish | base colour 0.004 | DETAIL_INVISIBLE (warn) | 1 (post only) | 90 -> 96 |
| floating / sunk | model +0.09 m / -0.035 m | GEOM_FLOATING / GEOM_SUNK | 1 | 46 -> 96 / 59 -> 98 |
| spp_1 | 1 sample per pixel | NOISE_HIGH (sigma 0.141) | 1 | 59 -> 96 |
| upside_down / tilted | up = -Z / roll 17 deg | VIEW_UPSIDE_DOWN / VIEW_TILTED (warn) | 1 | 59 -> 96 / 90 -> 96 |
| must_see_hidden | must_see grip_left from the right-hand side | VISIBILITY_MUST_SEE_HIDDEN | 1 (orbit to the part's face) | 59 -> 97 |
| black_glass | glass sphere, transmission_depth 1 | GLASS_BLACK | 1 | 59 -> 98 |
| empty_frame | camera aimed 90 deg away | RENDER_EMPTY | 1 | 58 -> 96 |
| camera_inside | camera inside the model's bounding box | VIEW_CAMERA_INSIDE | 1 | 38 -> 97 |
| flat_light | no lights, uniform white environment, matte subject | LIGHT_FLAT (warn) + SEPARATION_LOW | 3 | 54 -> 96 |
| mirrored_part | node transform with scale y = -1 | GEOM_MIRRORED_NODE (warn) | detect only | 90 |
| duplicate_model | model listed twice | GEOM_DUPLICATE_NODE (warn) | detect only | 90 |
| colour_cast | orange lights and environment | LIGHT_COLOR_CAST (warn) | detect only: the baseline post ignores `post.gain` | 90 |
| synthetic | NaN patch, missing AOVs, describe <= 12 lines, damping of alternating fixes, no-op apply | RENDER_NAN, RENDER_MISSING | - | - |

Also checked for false positives on `models/camera_lens`, `models/bust_a`, `models/camera_body` quick renders: no errors,
no warnings. Analysis time: 0.2-0.3 s per 330x220 frame (most of it `setpiece_core info`, cached per process afterwards);
1800x1200: 0.2 s CPU, 0.9-1.6 s wall measured while the machine ran at load 18.
