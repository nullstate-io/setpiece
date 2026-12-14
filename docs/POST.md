# Setpiece post-processing: denoising, view transform, looks

Everything that happens between the path tracer's linear HDR film and the 8-bit PNG.
Code: `core/denoise.c`, `core/post.c`, `setpiece/denoise_oidn.py`, presets in `setpiece/data/looks.json`.

```
setpiece_core render scene.json                      integrate -> built-in denoise -> post -> PNG
setpiece_core integrate scene.json                   AOVs only (needs "output": {"prefix": ...})
setpiece_core denoise scene.json                     built-in denoiser on saved AOVs -> <prefix>.beauty_dn.npy
python3 -m setpiece.denoise_oidn <prefix>            optional, better: OIDN      -> <prefix>.beauty_dn.npy (same name)
setpiece_core post scene.json <prefix>.beauty_dn.npy post only, on an already denoised buffer: ~0.1-0.2 s at 2 MP
setpiece_core post scene.json                        post from the raw AOVs; runs the built-in denoiser first unless
                                                 render.denoise is "none"
```

Re-grading never needs a re-render: keep the AOVs (`output.prefix`), denoise once, then edit the `post` block and
re-run `setpiece_core post scene.json <prefix>.beauty_dn.npy` as often as you like.

---------------------------------------------------------------------------------------------------------------------

## 1. Denoising

### Built-in denoiser — `render.denoise`

| value | what it does | use when |
|---|---|---|
| `"none"` | nothing | reference renders, >= 256 spp, or when OIDN will be run on the AOVs |
| `"light"` | 3 wavelet passes, tight edge stops, firefly clamp at 4x | 32+ spp, fine surface detail matters more than residual grain |
| `"auto"` (default) | 5 passes + pilot-guided second run, variance adaptive | everything from 4 spp up; converged pixels are left untouched |
| `"strong"` | 6 passes, wide luminance tolerance, firefly clamp at 1.8x | 2-4 spp previews, very dark or caustic-heavy scenes; softens contact shadows |

How it works (so you can predict it):

1. **Firefly suppression.** A pixel is clamped only when it is brighter than `k` x the 3rd-brightest of its 24
   neighbours *and* its own samples disagree (relative sigma > 0.4). Real 1-2 px glints that have converged survive.
2. **Albedo demodulation.** `beauty / albedo` is filtered, then multiplied back: printed text, wood grain, checkering
   colour and any other base-colour texture is never blurred. Glass, emitters and background have white albedo and are
   filtered as plain radiance.
3. **Variance guidance.** The film stores the variance of each pixel mean. It is smoothed over the surface (a 4-sample
   variance is itself very noisy) and, below ~40 spp, raised toward the local spatial variance (never by more than 4x,
   so clean pixels next to a real shadow edge stay protected).
4. **Edge-avoiding a-trous wavelet** (SVGF-style, 5x5 B3 kernel, steps 1, 2, 4, 8, 16): weights stop at object-id
   borders, at normal changes, at depth discontinuities (slope-compensated, so receding planes are fine), and at
   luminance differences larger than a few sigma. Noisy pixels get wide support; clean pixels get none.
5. **Pilot run** (`auto`, `strong`): the original image is filtered a second time with the luminance stop taken from
   the first result, so weights follow the signal instead of the noise. This removes most low-frequency blotches.
6. **Blend by confidence.** Pixels whose relative noise is under ~0.3 % are returned bit-exact; the blend ramps to full
   strength at ~1.5 %. A 1000 spp render passes through essentially unchanged.

Special cases it handles: silhouette pixels (antialiased mixtures of two surfaces: geometric stops relaxed so they
borrow from both sides); glass and mirror-like objects (`transmission > 0.5`, or metallic with roughness < 0.2: 2.5x
tighter luminance stop and no wide passes, because refracted/reflected detail is not in the AOVs); shadow-catcher and
background pixels (filtered only when they actually carry variance); transparent backgrounds (film is premultiplied,
alpha untouched); very dark frames (all thresholds are relative to the image's own mean); NaN/Inf samples (zeroed).

Known limits: geometry with very fine normal detail at 4 spp (knurling, checkering, serrations) keeps some grain because
no neighbour shares its orientation; sharp caustics and reflections of noisy objects in rough metal soften; noisy glass
interiors stay mottled. Strong depth of field at <= 8 spp is the weakest case (checked at f/0.7, 8 spp): defocused
floors and backgrounds clean up well, but defocused silhouettes come out ragged, because the id/normal/depth AOVs of
those pixels are themselves noisy mixtures. Use more samples there, or OIDN, which handles it smoothly.

`setpiece_core denoise scene.json` always filters: if the scene says `"denoise": "none"` (typical when OIDN was planned)
it uses `auto` and prints a note. `render` and `post` respect `"none"`.

Speed: multi-threaded (render threads), about 1.6 CPU-seconds per megapixel for `auto` (`light` 0.6, `strong` 1.8):
a 1800x1200 frame takes roughly 1.7 s of wall time on two idle cores.

### Intel Open Image Denoise (optional, better)

```python
from setpiece import denoise_oidn
if denoise_oidn.available():                       # False + why_unavailable() if the wheel/CPU cannot run it
    dn = denoise_oidn.denoise("out/aov/shot1")     # -> "out/aov/shot1.beauty_dn.npy"
# then: setpiece_core post scene.json out/aov/shot1.beauty_dn.npy
```

Set `"denoise": "none"` in the scene (or just use `integrate`, which never denoises), keep AOVs with `output.prefix`.
Install: `pip install --break-system-packages oidn` (wheel 0.2.1 = OIDN 1.4.3, CPU only). The wheel is broken as shipped
(`libtbb.so.12: cannot open shared object file`); `setpiece/denoise_oidn.py` works around it by preloading the bundled TBB,
so nothing needs to be configured. HDR mode, albedo + normal guides, alpha-aware (zero-coverage pixels untouched;
`denoise_alpha=True` also writes `<prefix>.alpha_dn.npy`).

### Which one? (measured, see "Evaluation" below)

Scene A: `m1911.glb` on a studio cyc, 480x320, diffuse + rough metal. Scene B: `camera_lens.glb`, 420x280, glass
elements + anodised metal, transparent background, 8 spp. PSNR in dB / SSIM, display space.
Reference = the 256 spp (A) or 96 spp (B) render cleaned by OIDN, because the raw 256 spp frame still has a median
relative noise of 4 % per pixel and caps every score near 41 dB. That reference favours OIDN somewhat, so the same
scores against the raw 256 spp frame are given in brackets.

| scene, spp | noisy input | built-in `light` | built-in `auto` | built-in `strong` | OIDN |
|---|---|---|---|---|---|
| A, 4 spp  | 24.1 / 0.27 (24.0) | 36.6 / 0.887 | **41.0 / 0.985** (38.7) | 38.4 / 0.982 | **45.2 / 0.992** (40.6) |
| A, 8 spp  | 27.4 / 0.42 (27.3) | 39.3 / 0.937 | **42.3 / 0.988** (39.5) | 39.6 / 0.985 | **46.6 / 0.994** (41.0) |
| A, 16 spp | 30.5 / 0.57 (30.3) | 41.3 / 0.956 | **43.9 / 0.991** (40.3) | 41.3 / 0.988 | **48.1 / 0.995** (41.4) |
| B, 8 spp (glass) | 34.7 / 0.959 | - | 38.1 / 0.981 | - | 41.9 / 0.992 |

| cost | 0.15 MP (480x320) | 2.16 MP (1800x1200) |
|---|---|---|
| built-in `light` / `auto` / `strong` | 0.05 / 0.13 / 0.15 CPU-s | 1.2 / 3.4 / 3.9 CPU-s (about half that in wall time on 2 idle cores) |
| OIDN (process start + model init + filter) | ~1.0 s wall | 4.5 CPU-s (about 2.5 s wall on 2 idle cores) |
| post (plain AgX / with bloom, CA, sharpen, grain) | < 0.02 CPU-s | 0.17 / 0.36 CPU-s |

Timings are CPU-seconds because the test machine was shared (load > 15) while measuring; wall time on two idle cores
is roughly half the CPU time. OIDN ran fine on this CPU (AVX-512), single- or multi-threaded.

What the numbers do not show: at 4 spp the built-in result still has faint low-frequency mottling on large flat
surfaces and visible grain on finely faceted geometry (grip checkering, slide serrations) and inside noisy glass;
OIDN is smooth there and keeps small engraved text better. `strong` scores lower than `auto` because it blurs contact
shadows; it only pays off on frames far noisier than these (1-2 spp, caustics). A frame declared converged
(variance 0) comes back bit-exact in all modes (`tests/post_dn_clean.py`).

Rule of thumb: **OIDN whenever it is available** — it is clearly better at 4, 8 and 16 spp (about +4 dB against its own
high-spp reference, +1 to +2 dB against the raw one, and visibly cleaner on fine geometric detail, glass and contact
shadows) at a similar cost (~1 s start-up, then about the same per megapixel as built-in `auto`). The built-in denoiser
needs no Python or extra package, runs inside `setpiece_core render`, never touches converged pixels, and is the fallback
when `denoise_oidn.available()` is false. The gap narrows as spp rises (5.3 dB at 4 spp... 4.2 dB at 16 spp here).

---------------------------------------------------------------------------------------------------------------------

## 2. The `post` block

All keys are optional. Order of operations is fixed and listed top to bottom.

| key | default | range / typical | meaning |
|---|---|---|---|
| `exposure` | 0 | -6..+6 EV | Gain in stops. +1 doubles the light. Applied on top of auto exposure (as compensation). |
| `auto_exposure` | false | | Meter the frame: trimmed log-average luminance of geometry pixels (alpha > 0.5, depth > 0; background ignored) is placed on `auto_key`; the gain is capped so the 97th percentile stays below display white. Prints the chosen EV. |
| `auto_key` | 0.18 | 0.09 low-key .. 0.18 normal .. 0.36 high-key | Target mid-grey for auto exposure. White product on white: 0.35-0.45. |
| `temperature` | 0 | -1..+1 look slider, or kelvin | Slider: + warmer / - cooler (1.0 = 100 mired, a strong shift; 0.2 is a typical warm-up). A value >= 1000 is the camera white balance in kelvin: set it to the colour temperature of your lights to make them neutral (3200 under tungsten light; 6504 = no change). |
| `tint` | 0 | -1..+1 | + magenta, - green. |
| `bloom` | 0 | 0.03 subtle .. 0.15 dreamy .. 0.3 heavy | Fraction of the light above the threshold that is spread into a soft multi-scale glow. Energy conserving: the core gives up what the halo gains. |
| `bloom_threshold` | 1.0 | 0.5..4 | Scene-linear level (after exposure) where bloom starts, with a soft knee. 1.0 ~ diffuse white. Lower = everything glows. |
| `bloom_radius` | 0.02 | 0.005..0.1 | Largest glow scale as a fraction of image height. |
| `glare_streaks` | 0 | 0.3..1.5 | Star-filter streaks from pixels brighter than 8x `bloom_threshold` (lamps, sun glints). |
| `glare_points`* | 4 | 2, 4, 6, 8 | Number of star points. 2 = horizontal anamorphic streak. |
| `glare_angle`* | 0 | degrees | Rotation of the star. |
| `glare_length`* | 0.12 | 0.03..0.5 | Streak length as a fraction of image height. |
| `chromatic_aberration` | 0 | 0.1..0.5 subtle, 1+ obvious | Radial red/blue fringing growing with r^2; 1.0 = 0.3 % magnification difference at the corner (about 3 px at 1800 px wide). |
| `vignette` | 0 | 0.15 subtle .. 0.3 classic .. 0.6 heavy | Corner darkening by the cos^4 law of a virtual lens: `1/(1 + v r^2)^2`, r = 1 at the corner. 0.3 is -0.75 stop in the corners. Negative values brighten corners. |
| `vignette_natural`* | false | | Also apply the true cos^4 falloff of the scene camera's field of view (only visible for wide lenses). |
| `contrast` | 1 | 0.85 flat .. 1.15 firm .. 1.4 hard | Pivot contrast around 18 % grey in log space, applied to luminance just before the tone curve (so highlights still roll off and saturation does not change). |
| `tonemap` | `"agx"` | see below | Tone curve / view transform. |
| `look`* | from name | `"none"`, `"punchy"`, `"golden"` | AgX look. Same as writing `"agx_punchy"` / `"agx_golden"` as the tonemap. |
| `white_point`* | 4.0 | 2..16 | `reinhard` only: scene luminance that maps to white. |
| `saturation` | 1 | 0 = B&W .. 1 .. 1.3 vivid | Around Rec.709 luma, display-linear. |
| `lift` | [0,0,0] | 0..0.02 per channel | Raises blacks: `v + lift*(1-v)` in display-linear light, so small numbers matter: 0.002 is a faint shadow tint, 0.015 a clearly faded matte black. Coloured lift tints shadows (e.g. `[0, 0.001, 0.004]` = cool shadows). |
| `gain` | [1,1,1] | 0.9..1.1 per channel | Multiplies everything: tints highlights (e.g. `[1.04, 1, 0.94]` = warm highlights) or clips a pale backdrop to pure white (`[1.07, 1.07, 1.07]`). |
| `gamma`* | 0 | -0.5..+0.5 | Midtone brightness without moving black or white: + brightens (0.2 ~ +1/3 stop in the mids). |
| `split_shadows`*, `split_highlights`* | none | RGB tint each | Split toning: chroma of the given colours is added to shadows / highlights without changing brightness. E.g. shadows `[0.55, 1, 1.15]` (teal), highlights `[1.2, 0.98, 0.7]` (orange). |
| `split_amount`* | 1 when colours given | 0.2..0.6 | Strength of split toning. |
| `split_balance`* | 0 | -1..+1 | Moves the shadow/highlight crossover. |
| `sharpen` | 0 | 0.3 light .. 0.5 crisp .. 1 strong | Unsharp mask on perceptual luma. Halo-limited: the result may not leave the local 3x3 min/max range by more than 15 %, and grain-level differences are left alone. |
| `sharpen_radius`* | 1.0 | 0.6..2.5 px | Gaussian sigma of the unsharp mask. Scale with resolution (1.0 at 2 MP, 0.6 at 480 px). |
| `grain` | 0 | 0.1 fine .. 0.25 film .. 0.5 gritty | Film grain: strongest in the midtones and shadows, fading into highlights; mostly monochrome. Deterministic (render seed + `grain_seed`). |
| `grain_size`* | 1.0 | 1..3 px | Grain clump size. |
| `grain_seed`* | 0 | integer | Different grain pattern for the same render (animation frames). |
| `dither`* | true | | Triangular-PDF dither of +-1 code value before 8-bit rounding (low-discrepancy R2 pattern, deterministic). Removes banding from smooth backdrops and vignettes; set false only for pixel-exact tests. |
| `premultiply`* | false | | Transparent background only: write premultiplied RGBA. Default is straight alpha, which is what the PNG format specifies and what image viewers and PIL expect. |

Keys marked * are "extended" keys parsed by `post.c` itself (`sp_post_parse_ext`); everything else is a `PostSettings`
field. Unknown tone-map names fall back to `agx` with a warning.

### Tone curves

All curves put scene 0.18 (a grey card) at roughly the same display level (sRGB 105-128), so you can switch curves
without re-exposing.

| `tonemap` | character | use for |
|---|---|---|
| `agx` | Blender 4's AgX: ~16.5 stops of range, soft filmic shoulder, saturated highlights bleach to white along a stable hue path (no neon clipping) | default; anything with bright lights or saturated emitters |
| `agx_punchy` | AgX + more contrast and saturation (darker mids) | hero shots, glossy products |
| `agx_golden` | AgX + Blender's golden look: a heavy yellow cast over the whole frame (greys turn mustard), lower contrast | stylised sunset / sepia-like images only; for realistic warm light use the `golden_hour` look |
| `aces` | ACES RRT+ODT fit (Hill): high contrast, deep blacks, reds drift toward orange and blues toward purple when overexposed | cinematic / game-engine look |
| `filmic` | Hable (Uncharted 2), per channel: long toe, gentle shoulder | soft, slightly flat film look |
| `reinhard` | luminance-only extended Reinhard: hue and saturation exact until the gamut edge | technical views where colour ratios matter |
| `neutral` | Khronos PBR Neutral: base colours reproduce exactly up to 76 % brightness, compact highlight shoulder | e-commerce / catalogue colour accuracy, brand colours |
| `linear` | plain clip at 1.0 | data, masks, compositing plates, matching another renderer |

### Transparent backgrounds

With `env.background.mode = "transparent"` (or `render.transparent_bg`) the film is premultiplied. Post divides by alpha
before the tone curve, so antialiased edge pixels have the same colour as the interior (no dark fringes), and writes
straight alpha. Bloom, glare and vignette are computed on the premultiplied image; glow that spills over fully
transparent pixels is dropped (alpha stays 0 there) — composite over a backdrop in the render if you need the halo.

---------------------------------------------------------------------------------------------------------------------

## 3. Looks — `setpiece/data/looks.json`

`{"looks": {"<name>": {"doc": "...", "post": {...}}}}`. A look is a partial `post` dict; merge it under the user's own
keys: `post = {**looks[name]["post"], **user_post}`. Looks never touch exposure.

| look | in one line | good for |
|---|---|---|
| `neutral` | AgX base, no grading | first render of anything; material checks |
| `product_clean` | colour-exact, bright mids, light sharpening | products on light/grey backdrops |
| `product_dark` | low-key, firm contrast, cool shadows, vignette | watches, metal, glass, weapons, electronics |
| `catalog_white` | pack-shot: pale backdrop clipped to paper white, crisp | e-commerce cut-outs, white sets |
| `macro_crisp` | strong fine sharpening, lively colour, slight lens character | engravings, knurling, jewellery close-ups |
| `museum` | warm, soft, low contrast, gentle vignette and glow | busts, sculpture, ceramics, antiques |
| `filmic_warm` | warm cinematic, teal-ish shadows, fine grain | interiors, wood, leather |
| `filmic_cool` | cool cinematic, bluish shadows, muted | tech, steel, clinical scenes |
| `film_warm_pastel` | pastel colour-negative: lifted creamy shadows, halation | portraits, skin, flowers |
| `film_cool_contrast` | contrasty slide film, blue shadows, saturated | cars, architecture, chrome |
| `golden_hour` | strongly warm balance, golden highlights, glow | exteriors, sunlight, brass |
| `night_blue` | moonlight: cold, muted, heavy vignette (lower exposure 1-2 EV yourself) | night scenes |
| `tech_teal_orange` | punchy teal shadows / orange highlights | gadgets, vehicles, sci-fi |
| `noir` | hard black and white with grain | dramatic single-light shots |
| `bleach_bypass` | desaturated, harsh, gritty | military, industrial |
| `matte_fade` | raised blacks, muted | editorial, lifestyle |
| `anamorphic_night` | horizontal streaks + wide bloom on lights | scenes with visible lamps / LEDs |
| `vintage_lens` | warm veil, heavy vignette, fringing, coarse grain | retro subjects |

Recipes:
- *Studio backdrop bands in the PNG* — keep `dither` on (default). Do not post-process the PNG in 8 bits afterwards.
- *Image too dark/bright and you do not know the light levels* — `"auto_exposure": true`, then nudge with `exposure`.
- *White product on white* — `catalog_white`, `auto_exposure` with `auto_key` 0.38.
- *Lamps look like flat white discs* — `bloom` 0.1-0.2; add `glare_streaks` 0.5 for a star.
- *Render looks "CG-sharp"* — `grain` 0.12, `chromatic_aberration` 0.15, `vignette` 0.2, `bloom` 0.04.
- *Noisy at low spp* — raise spp first; then OIDN; `denoise: "strong"` only for 1-2 spp previews.

---------------------------------------------------------------------------------------------------------------------

## 4. Evaluation and tests

```
sh  tests/post_build.sh                 private build (build/post/setpiece_core) + build/post/post_denoise_cli
python3 tests/post_synth.py             view-transform regression: mid-grey, monotonic ramps, hue stability, banding,
                                        determinism, transparent edges  (exit 1 on failure; writes out/post_synth_*.png)
python3 tests/post_fx_demo.py           bloom / glare / lens contact sheet -> out/post_fx_sheet.png
sh  tests/post_dn_eval.sh [mode]        built-in denoiser on saved 4/8/16 spp AOVs vs the 256 spp reference
python3 tests/post_psnr.py REF.npy A.npy B.npy [--mask REF.depth.npy]     PSNR / SSIM / relMSE of linear .npy images
python3 tests/post_view.py out.png a.npy b.npy --crop x0,y0,x1,y1 --zoom 2  side-by-side crops for eyeballing
build/post/post_denoise_cli scene.json [mode] [out.npy]     built-in denoiser on saved AOVs (+ CPU timings)
python3 tests/post_dn_clean.py          a frame declared converged must come back bit-exact in every mode
python3 tests/post_looks_sheet.py       validates looks.json keys and renders every look -> out/post_looks_sheet.png
sh  tests/post_asan.sh                  ASan/UBSan fuzz: odd sizes (1xN, 2x2..), NaN/Inf/negative pixels, all curves/effects
```

Test frames: `python3 -m setpiece.quick <model.glb> --size 480 --spp N --json out/post_t.json`, then set
`"render": {"adaptive": 0, "denoise": "none"}` and `"output": {"prefix": "out/post_aov/mN"}` and run
`setpiece_core integrate` for N = 4, 8, 16 and 256 (different seed) — `tests/post_dn_eval.sh` expects exactly these names.
Metrics are computed in display space (`x/(1+x)`, gamma 2.2).

Results of the view-transform checks on this build (`tests/post_synth.py`, all passing):
- mid-grey (scene 0.18) lands at sRGB 128 agx, 99 agx_punchy, 132 agx_golden, 127 aces, 125 filmic, 109 reinhard,
  105 neutral, 118 linear; all grey ramps are monotonic over 16 stops.
- pure sRGB primaries and secondaries pushed from -2 to +8 EV: maximum hue drift 31 deg for `agx` (green leaning
  yellow, by design of the AgX inset), 60 deg `aces`, 35 deg `filmic`, 33 deg `linear` (per-channel clipping),
  15 deg `reinhard`, 14 deg `neutral`; `agx` ends at near-white (min channel 232/255) for every hue.
- banding: a backdrop gradient spanning 3 code values over 960 px shows 336 px plateaus without dither and at most
  4 px runs with it; low-passed, the dithered image is within 0.21 code values of the true ramp.
- same input, same bytes (grain and dither are seeded); transparent edge pixels keep the interior colour with
  straight alpha.

Not covered by tests, checked by eye only: bloom/glare shapes (`out/post_fx_sheet.png`), the looks on a real frame,
alpha compositing of the lens scene over a coloured backdrop, one depth-of-field frame (f/0.7, 8 spp; see the limits
above). Not verified at all: HDR-environment backgrounds, volumes, shadow-catcher frames, adaptive-sampling frames
(all test frames used fixed spp), animation stability of the denoiser (it is spatial only, so low-spp animations
will shimmer), and frames above 2.2 MP.
