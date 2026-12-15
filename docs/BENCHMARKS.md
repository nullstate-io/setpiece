# Setpiece benchmarks

## Current numbers (version 0.2.0)

Wall-clock time for the whole pipeline (resolve, framing pre-pass, scout, trace, denoise, post, QA), measured with
`scripts/bench_quiet.sh` on an otherwise idle machine: 2 cores of an Intel Xeon at 2.3 GHz, no GPU, 2 render threads,
Open Image Denoise installed. Each row is `setpiece quick <model> --shot hero --size 1800 --quality <q>` (the bust uses
`--shot portrait`).

| subject | quality | output | mean spp | wall-clock | status |
|---|---|---|---|---|---|
| sample pistol (62 k triangles) | draft | 900×600 | 5.7 | 5.4 s | ok |
| M16 (85 k triangles) | draft | 900×600 | 5.7 | 8.7 s | ok |
| camera body + lens (493 k triangles, 9 glass elements) | draft | 900×600 | 5.6 | 7.4 s | ok |
| marble bust (2.0 M triangles, subsurface scattering) | draft | 900×600 | 5.3 | 5.3 s | ok |
| sample pistol | standard | 1800×1200 | 14.0 | 49 s | ok_with_warnings |
| M16 | standard | 1800×1200 | 14.4 | 36 s | ok_with_warnings |
| camera body + lens | standard | 1800×1200 | 13.4 | 64 s | ok_with_warnings |
| marble bust | standard | 1800×1200 | 11.7 | 36 s | ok_with_warnings |
| sample pistol | final (96 spp adaptive) | 1800×1200 | | 276 s | ok |

The warnings at standard quality are noise notes with the sample count to ask for. Other operations: `--dry-run`
0.1 s, preview 1.7 s, `regrade` 0.5 s, `check` 0.3 s, a 12-frame draft turntable 53 s. The three showpiece hero
scenes in `scenes/` (final preset, 25 to 48 samples, time-boxed) take 63 s (M16), 93 s (camera) and 138 s (bust).

### Apple silicon (Mac Studio, M5 Max), version 0.3.0

The same script and commands on a Mac Studio with an Apple M5 Max (18 cores: 6 performance, 12 efficiency),
macOS 27.2, Apple clang 21, `-O3 -march=native`, Open Image Denoise installed. From 0.3.0 the BVH traversal and the
noise use NEON kernels on ARM64 and every core is used by default. Load average before the run: 3.5 with no process
above 1 % CPU. `bash scripts/bench_quiet.sh out/bench_mac`, then the same with `SETPIECE_THREADS=2`.

| subject | quality | output | mean spp | cloud Xeon, 2 threads | M5 Max, 2 threads | M5 Max, 18 threads | status |
|---|---|---|---|---|---|---|---|
| sample pistol | draft | 900×600 | 5.7 | 5.4 s | 3.0 s | 0.8 s | ok |
| M16 | draft | 900×600 | 5.7 | 8.7 s | 5.1 s | 1.4 s | ok |
| camera body + lens | draft | 900×600 | 5.6 | 7.4 s | 4.6 s | 1.0 s | ok |
| marble bust | draft | 900×600 | 5.3 | 5.3 s | 2.8 s | 0.9 s | ok |
| sample pistol | standard | 1800×1200 | 14.0 | 49 s | 27.4 s | 4.9 s | ok_with_warnings |
| M16 | standard | 1800×1200 | 14.4 | 36 s | 22.4 s | 4.2 s | ok_with_warnings |
| camera body + lens | standard | 1800×1200 | 13.4 | 64 s | 38.2 s | 6.4 s | ok_with_warnings |
| marble bust | standard | 1800×1200 | 11.7 | 36 s | 19.6 s | 4.1 s | ok_with_warnings |
| sample pistol | final | 1800×1200 | 95.7 | 276 s | not measured | 22.9 s | ok |
| M16 | final | 1800×1200 | 95.9 | not measured | not measured | 17.8 s | ok_with_warnings |
| camera body + lens | final | 1800×1200 | 94.0 | not measured | not measured | 32.3 s | ok_with_warnings |
| marble bust | final | 1800×1200 | 93.6 | not measured | not measured | 18.1 s | ok |

At draft and standard, sample counts and statuses are identical to the cloud run. Trace rate with 18 threads: 22 to
38 million rays per second there, 26 to 43 million at final. The final rows are one run each of `quick <model> --size
1800 --quality final`, wall time, measured later with a load average of 1.3 before the run. The hero scenes in
`scenes/` with their own final settings take 6.2 s (M16), 8.4 s (camera) and 13.0 s (bust), against 63, 93 and 138 s
on the cloud machine. The 507-feature audit takes 52 s.

**What the NEON kernels changed.** Version 0.2.1 ran the portable C kernels on ARM64. On the same machine and
scenes it measured, with 18 threads, 1.0 to 1.8 s at draft and 5.1 to 9.1 s at standard (pistol 6.9, M16 6.0,
camera 9.1, bust 5.1), and with 2 threads 27 to 55 s at standard. The trace phase alone is 35 to 50 % faster with
NEON (standard pistol 4.85 s to 3.38 s, M16 4.55 s to 2.99 s, camera 6.56 s to 4.70 s, bust 3.41 s to 2.53 s).
Build with `SETPIECE_CFLAGS="... -DSETPIECE_NO_NEON"` to get the portable kernels back for a comparison. The two
builds agree to noise level (mean difference 0.01 to 0.17 in 255 on these four scenes), not bit for bit.

### Before and after the 0.2.0 optimisation pass

Same machine, same commands, both runs on an idle machine.

| subject | quality | 0.1.0 | 0.2.0 | change |
|---|---|---|---|---|
| sample pistol | draft | 6.4 s | 5.4 s | 1.2× |
| M16 | draft | 10.7 s | 8.7 s | 1.2× |
| camera body + lens | draft | 17.6 s | 7.4 s | 2.4× |
| marble bust | draft | 7.0 s | 5.3 s | 1.3× |
| sample pistol | standard | 282 s | 49 s | 5.8× |
| M16 | standard | 210 s | 36 s | 5.8× |

Where the gain came from:

1. **One full-size trace instead of up to three** (standard and final). QA used to judge the finished full-size
   image and re-trace it for focus, glass depth or noise, then sometimes revert. Those problems are now found on a
   scout render about 480 px wide, which costs a few percent of the full trace, and the full image is traced once.
   This is most of the 5.8×. The 0.1.0 images had 27 to 28 samples after the re-traces and the 0.2.0 images have 14;
   side by side after denoising they are equivalent, and 0.2.0 with Open Image Denoise is visibly cleaner.
2. **Core shading, 10 to 24 % per sample** depending on the scene (fixed-sample core benchmark, 8 spp at 900×600:
   pistol 7.39 s to 5.60 s, M16 3.81 s to 3.41 s, camera 8.14 s to 7.09 s, bust 3.36 s to 2.54 s). Lattice noise
   needs 14 hash rounds instead of 24 and evaluates its eight gradients in one AVX2 vector; the BSDF set-up that ran
   twice per path vertex is cached per thread; `fmaxf`/`fminf` are inline instead of library calls; edge and cavity
   probes use fewer rays as the sample count rises and are skipped behind blurry bounces.
3. **Open Image Denoise by default** costs 0.6 s on a draft and 2.7 s at 1800×1200 and removes the blotches the
   built-in filter left, which is what made drafts hard to judge.
4. **No wasted fix rounds**: the camera draft no longer re-traces for viewfinder windows that are black by design.

Link-time optimisation was tried and gave 2 %, so the build stays simple. What remains: about a third of the
instructions are BVH traversal and the rest is spread thinly, so the next step change would be a wider change
(packet shading, a GPU back end) and not another hot spot.

### How Setpiece compares with Blender Cycles here

The same sample pistol at 1800×1150 took about 180 s in Cycles (36 to 40 samples, CPU, same machine). Setpiece's
standard quality gives a comparable denoised still in 49 s, and its final quality takes longer than Cycles did. The
honest summary: drafts are several times faster to get, full-quality stills are in the same range.

## Earlier study: cost by phase and by feature (version 0.1.0)

The tables below predate the optimisation pass. They remain useful for the RATIOS between features (what atmosphere,
glass depth or resolution cost relative to a plain frame); absolute times are lower now.

Measured on 2026-12-14 with version 0.1.0 by `tests/bench_render.py`.

### Read this first: what these numbers are

* **The machine was heavily loaded.** 2 CPU cores shared with many other jobs; `/proc/loadavg` was between 8.6 and 17.5
  during every measurement (recorded per run in the JSON and in the tables below). Wall-clock times measured today say
  nothing about Setpiece, so **every number here is CPU time** (user + sys of the single-threaded `setpiece_core` process, from
  `wait4`), not wall-clock.
* **"est. wall, 2 idle cores" is an estimate, not a measurement:** load + BVH + (render + denoise + post) / 2. It assumes
  the pixel work scales perfectly on 2 threads and that an idle machine gives the same CPU-seconds as a loaded one
  (contention for caches and memory bandwidth usually makes a loaded machine slower per CPU-second, so the idle figure
  is probably somewhat better; this was not measured). No 2-thread run on an idle machine was possible today.
* **Renders were measured at reduced resolution and scaled by pixel count** to the 1800x1200 target: `draft` and
  `standard` at 600x400 (factor 9), `final` at 300x200 (factor 36). Only the render, denoise and post phases are
  scaled; load and BVH build are added unscaled. Scaling is close to linear for fixed sampling; with adaptive sampling
  (`standard`, `final`) it is approximate, and a 36x extrapolation from a 60 000 pixel image deserves +-15 %.
* The core measured is version 0.1.0, before the optimisation pass described above.
* Each configuration was run **once** (two runs of the multiplier set, 25 minutes apart, agreed within 4 %).
* Scenes are what `python3 -m setpiece render {"subject": ..., "shot": "hero", "quality": ...}` resolves to: default grey
  sweep, default lighting rig, auto-assigned material presets (with their procedural layers). The front end's
  silhouette pre-pass was off (`view.prepass: false`) and QA was off: with QA on, a draft/standard render can be
  re-rendered up to 2/3 times by autofix, which multiplies the cost and is **not** included.
* The phase split (load / BVH / render / post) uses the core's own wall-clock phase timers as fractions of the measured
  CPU time. For the sub-0.1 s phases on a loaded machine that split is noisy; treat load and BVH figures as +-50 %.

### Showpiece models at the front end's quality presets (target 1800x1200)

Presets: `draft` = half resolution (900x600), 6 spp adaptive, depth 4. `standard` = 1800x1200, 16 spp adaptive, depth 6.
`final` = 1800x1200, 96 spp adaptive, depth 10. Built-in denoiser + post included in the totals.

| model | triangles (with stage) | load | BVH build | Mrays / CPU-s | preset | mean spp taken | **CPU-s at target** | **est. wall, 2 idle cores** | loadavg |
|---|---|---|---|---|---|---|---|---|---|
| m1911 (`models/samples/m1911.glb`) | 61 772 | 0.02 s | 0.03 s | 0.98 | draft | 5.7 | **11.8** | **5.9 s** | 8.6 |
| | | | | 1.05 | standard | 14.1 | **105.6** | **53 s** | 8.8 |
| | | | | 1.13 | final | 95.8 | **630** | **315 s (5.3 min)** | 15.9 |
| m16 (`models/m16/m16.glb`) | 84 840 | 0.02-0.04 s | 0.04 s | 0.97 | draft | 5.7 | **12.6** | **6.3 s** | 9.7 |
| | | | | 1.02 | standard | 14.4 | **108.1** | **54 s** | 9.7 |
| | | | | | final | | not measured | | |
| camera_body + camera_lens | 492 700 | 0.05-0.07 s | 0.18-0.25 s | 0.69 | draft | 5.6 | **19.2** | **9.7 s** | 12.4 |
| | | | | 0.74 | standard | 13.6 | **157.7** | **79 s** | 13.0 |
| | | | | | final | | not measured | | |
| bust_a (`models/bust_a/bust_a.glb`) | 1 989 980 | 0.10 s | 0.7-0.8 s | 0.93 | draft | 5.7 | **12.7** | **6.8 s** | 17.5 |
| | | | | 0.98 | standard | 14.2 | **107.1** | **54 s** | 17.4 |
| | | (1 837 906, see note) | | 1.09 | final | 95.9 | **620** | **310 s (5.2 min)** | 11.5 |

Notes:
* `final` for m16 and the camera was skipped to leave the CPU to the showpiece renders. From the two models measured,
  `final` costs 5.8-6.0x `standard`; applying that to m16 and the camera gives about 630 and 930 CPU-s. Those two
  figures are extrapolations, not measurements.
* bust_a.glb was rewritten by its author between the `standard` and the `final` run (1.99 M -> 1.84 M triangles).
* Adaptive sampling saves little at these settings: `standard` takes 13.6-14.4 of 16 spp, `final` 95.8 of 96.
* Render cost is nearly independent of triangle count (2 M triangles cost the same per ray as 60 k); the camera is
  slower per ray because of its glass and dense procedural materials, not its mesh.
* Peak resident memory of the core at the measured resolutions: 38-63 MB (m1911, m16), 97-110 MB (camera),
  300-325 MB (bust_a). The film at 1800x1200 is about 130 MB (15 float channels per pixel) instead of the 4-14 MB
  included in those figures.
* Front-end resolve (Python, cached `info`): under 0.1 CPU-s. The optional silhouette pre-pass adds one extra scene
  load + BVH build (about 1 s for bust_a by the figures above); not measured separately.

### Cost multipliers

m1911 `standard` scene at 300x200, **fixed 16 spp** (adaptive off so every variant takes the same number of camera
samples), no denoiser; render phase only, CPU-seconds, single thread. loadavg 9.3-9.9.

| variant | CPU-s | factor |
|---|---|---|
| baseline: front-end auto materials (presets with procedural layers) | 2.96 | 1.00 |
| the same scene with every procedural layer removed | 1.87 | 0.63 (so the default layers cost **x1.58**) |
| heavy stack on every subject material: brushed_metal + edge_wear + scratches + dust + grime + fingerprints | 3.55 | **x1.20** of baseline (x1.90 of no layers) |
| plain dielectric subject, no layers (reference for the three rows below) | 1.84 | |
| subsurface 1.0, radius 4-10 mm, on every subject material | 2.01 | **x1.09** |
| glass subject, `transmission_depth` 4 | 2.48 | **x1.35** |
| glass subject, `transmission_depth` 12 / 32 | 2.70 / 2.67 | **x1.47 / x1.45** |
| homogeneous fog filling the scene (density 0.3) | 6.81 | **x2.30** of baseline |
| noisy fog + a 64^3 procedural plume grid | 46.0 | **x15.5** of baseline |

Glass depth on real optics: the camera `standard` scene (the front end raises it to `max_depth` 8,
`transmission_depth` 24), same method: `transmission_depth` 4 / 12 / 24 / 32 / 64 = 4.61 / 4.79 / 4.86 / 4.76 / 4.73
CPU-s, i.e. **x1.00-1.05**. In this hero view few paths travel through many lens elements, and Russian roulette ends
most long paths, so depth is nearly free here. A view straight down the lens barrel would cost more; that was not
measured.

What to take from this: volumes are the expensive feature (heterogeneous media by an order of magnitude), procedural
layers cost tens of percent, glass 35-50 % on a solid glass object, SSS under 10 % in this test. The SSS and glass rows
replace the pistol's materials wholesale; they measure the mechanism, not a realistic scene.

### Denoisers

One m1911 `standard` frame at 600x400, CPU-seconds, scaled x9 to 1800x1200. loadavg 12.8.

| denoiser | measured (0.24 MP) | scaled to 1800x1200 |
|---|---|---|
| built-in `light` | 0.19 | 1.7 CPU-s |
| built-in `auto` | 0.42 | 3.8 CPU-s |
| built-in `strong` | 0.47 | 4.3 CPU-s |
| OIDN through `setpiece.denoise_oidn` (1 thread) | 0.53 | 4.8 CPU-s |

Single measurements of a few tenths of a second that include process start and AOV load (built-in) or library and
model load (OIDN): good to perhaps +-30 %. Either way the denoiser is 1-4 % of a `standard` render and under 1 % of
`final`. Output quality of the denoisers was not evaluated here (see docs/POST.md and the open reports in
docs/KNOWN_ISSUES.md about posterised dark gradients and blocky emissive particles with the built-in denoiser at low spp).

### Compared with Blender Cycles on the same pistol: what can and cannot be said

Reference given for this write-up: the same m1911 model took about **3 minutes per 1800x1150 image at 36-40 spp in
Blender Cycles on this machine earlier today, when it was idle**.

| | Cycles (as reported) | Setpiece `standard` | Setpiece `final` |
|---|---|---|---|
| resolution | 1800x1150 (2.07 MP) | 1800x1200 (2.16 MP) | 1800x1200 |
| samples per pixel | 36-40 | 14.1 taken (16 max) | 95.8 taken (96 max) |
| max path depth | unknown (not recorded) | 6 | 10 |
| time | ~180 s wall-clock, idle machine, measured | ~53 s **estimated** (105.6 CPU-s / 2) | ~315 s **estimated** (630 CPU-s / 2) |
| time per sample per megapixel | ~2.3 s wall | ~1.7 s est. | ~1.5 s est. |

What is fair to say:
* Per sample per pixel the two are in the same range; Setpiece's estimate comes out about 25-35 % lower, which is inside
  the uncertainty of comparing an estimate (CPU-seconds / 2, loaded machine, 9-36x pixel extrapolation, one run)
  with a wall-clock measurement on an idle machine.
* Setpiece `standard` should deliver an image in roughly a third of the Cycles time **because it takes about 2.7x fewer
  samples** and leans on its denoiser, not because it traces faster.
* At a matched 38 spp, by linear interpolation of the two presets, Setpiece would need about 250-290 CPU-s, an estimated
  125-145 s on two idle cores: somewhat faster than the 180 s, with the caveats above.

What is NOT comparable, and why no "Setpiece is N times faster than Cycles" claim should be made from this:
* **Different scenes.** The Cycles render had its own lighting, materials, stage and camera; path length and shading
  cost depend on all four. Only the mesh is the same.
* **Equal samples are not equal quality.** Noise per sample depends on the sampler, light sampling and clamping
  (Setpiece clamps indirect light at 8 by default). No equal-noise or equal-time image comparison was made.
* **Different things are inside the time.** The Cycles figure is end to end (scene sync, BVH, render, any denoise,
  file save); the Setpiece figure is the core only, with QA re-renders and the front end's pre-pass excluded.
* **Measured versus estimated**, as above. The honest way to settle it is to render the same Setpiece scene with 2 threads
  on the idle machine and time it; `SETPIECE_THREADS=2 python3 -m setpiece render ... --no-qa` reports `seconds.render`.

### Reproducing

```bash
SETPIECE_THREADS=1 python3 tests/bench_render.py                   # everything (about 6 CPU-minutes; final adds ~35 s per model)
SETPIECE_THREADS=1 python3 tests/bench_render.py --only m1911 --skip-mult
SETPIECE_THREADS=1 python3 tests/bench_render.py --skip-models     # multipliers + denoisers only
```
The script starts the core under `nice`; do not wrap it in a second `nice` on a loaded machine (at nice 19 the first
attempt at the `final` runs received about 3 % of a core). The camera glass-depth figures came from a one-off variant
of the multiplier loop (the camera `standard` scene with `render.transmission_depth` overridden), stored under
`glass_depth_camera` in the results JSON.

