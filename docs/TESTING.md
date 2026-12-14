# Testing Setpiece

One entry point:

```bash
tests/run_all.sh            # --quick (default): builds build/tests/setpiece_core, runs the fast subset, prints a table
tests/run_all.sh --full     # everything: swatch sheets, QA self-test, accel check, full fuzz, ASan/UBSan + TSan passes
tests/run_all.sh --only 'regress|fuzz'      # tests whose name matches the regex
tests/run_all.sh --asan     # quick subset + regression and fuzz sets under AddressSanitizer + UBSan
tests/run_all.sh --list     # the table of tests, tiers and commands
```

Exit code 0 = everything passed. Logs: `out/tests/logs/<name>.log`. The suite builds and uses its own copy of the core
(`build/tests/`, sanitizer copies in `build/tests_asan/` and `build/tests_tsan/`), so a shared build that is being
rewritten cannot break a run; set `SETPIECE_CORE=/path/to/setpiece_core` to test another binary.

**Machine load.** Nothing asserts on wall-clock time. Every test has a generous wall-clock timeout whose only purpose is
to catch hangs, the table reports CPU seconds (user + sys of the test's process tree), and the fuzz set calls a case a
hang when it burns more than 20 CPU-seconds on a 32x24 image (or is killed after 120 s wall). Renders run with
`SETPIECE_THREADS=1` under `nice`.

## What is in the suite

| test | tier | what it checks |
|---|---|---|
| `bsdf_unit` (`bsdf_run_tests.sh`) | quick | BSDF energy conservation, reciprocity, sample/eval/pdf consistency (stand-alone C test) |
| `lights_furnace` | quick | every light type and environment: light sampling + MIS against a brute-force / analytic reference |
| `volumes_energy`, `volumes_robust` | quick | fog / grid transmittance and in-scattering against closed forms; bad volume JSON never crashes |
| `particles_test` | quick | every particle preset builds, tables are finite and deterministic, primitive scene renders |
| `post_synth` | quick | tone curves (mid grey, monotonic, hue), banding, determinism, alpha, on synthetic AOVs |
| `procs_surface_meta`, `procs_optics_meta` | quick | preset JSON / registry / doc-string consistency (no rendering) |
| `frontend_fit`, `frontend_smoke` | quick | exact frame fit for every shot; 3 end-to-end CLI renders and the error contract |
| `regress` (`regress_run.py`) | quick | **19 end-to-end scenes against stored references** (below) |
| `fuzz_quick` (`fuzz_scene.py --quick`) | quick | ~340 malformed-input cases against the core and the front end (below) |
| `accel` (`accel_run.sh`) | full | BVH against a reference implementation + edge cases (prints timings, asserts only on hits) |
| `procs_*_render` | full | every material preset renders with no `setpiece:` warning and a finite, non-black swatch |
| `qa_selftest` | full | deliberately broken renders are detected with the right QA code and autofix converges |
| `post_asan` | full | denoiser + post under ASan/UBSan with NaN/Inf pixels and extreme settings |
| `fuzz_full` | full | all ~1550 fuzz cases (adds every procedural layer with all-zero / negative / huge / tiny parameters) |
| `regress_asan`, `fuzz_asan` | asan | the regression and fuzz sets against the ASan + UBSan build; any sanitizer report fails |
| `tsan` (`regress_tsan.sh`) | asan | 4-thread renders of 4 scenes under ThreadSanitizer |

Scripts in `tests/` that are generators or look-dev sheets, not tests, and are not run: `lights_sheet.py`,
`lights_envs_sheet.py`, `lights_noise.py`, `particles_look.py`, `particles_perf.py`, `post_looks_sheet.py`,
`post_fx_demo.py`, `post_dn_eval.sh`, `post_dn_clean.py` (needs saved 256 spp AOVs), `volumes_gallery.py`,
`volumes_converge.py`, `procs_organic_look.py`, `procs_*_gen_presets*.py` / `procs_surface_make_presets.py` (these
REWRITE the preset JSON files), `bench_render.py` (docs/BENCHMARKS.md).

## Regression set (`tests/regress_run.py`, scenes in `tests/regress_scenes/`, references in `tests/reference/`)

Sixteen low-level core scenes (160x120, <= 8 spp, about half a CPU-second each) and three front-end specs (240x160):

| scene | covers |
|---|---|
| `01_materials_rect` | diffuse / metal / glass spheres, rect light, gradient environment, absorption |
| `02_spot_sun_point` | spot cone, sun, point, disk and camera-visible sphere light |
| `03_env_mis` | procedural `studio` environment + small light on rough / glossy / mirror metal (MIS) |
| `04_textures` | image texture through the `image` layer (box, planar), `checker`, `decal` |
| `05_procs_surface` | brushed_metal + edge_wear, parkerized + scratches + knurl_bump, painted + dust |
| `06_procs_organic` | marble with SSS, wood, leather, concrete |
| `07_procs_optics` | lens_coating on glass, seven_segment emission, iridescent, glitter + grid |
| `08_sss_film_coat` | subsurface, thin film, clearcoat + sheen, anisotropic metal floor |
| `09_dof_blades` | thin lens f/1.4 with 6 blades, `focal_mm`, `focus_point` |
| `10_ortho_clip` | orthographic camera, clip plane, capped solids (nested spheres, box), `no_clip` floor |
| `11_shadow_catcher_alpha` | shadow catcher on a transparent background (alpha AOV and RGBA PNG) |
| `12_glb_nodes` | GLB load, model transform, node transform / hide / material override, `material_map`, same-name replacement |
| `13_volume_fog_grid_spot` | bounded fog + `.npy` density grid with a spot-light shaft |
| `14_particles` | `.npy` table (spheres, emissive tapered capsules, proxy lights) + inline disc / quad / capsule |
| `15_post_pipeline` | `integrate` -> `denoise` -> `post` as separate commands, adaptive sampling, a look with every effect |
| `16_tonemaps` | one integrate, `post` re-run with agx / agx_punchy / aces / filmic / reinhard (+auto exposure) / neutral / linear |
| `fe_hero`, `fe_exploded`, `fe_section` | `python3 -m setpiece render` on the M1911: hero, exploded view, capped section |

For each scene the runner asserts: every command exits 0; **no `setpiece:` warning** on stderr (informational lines and a
scene's own `expect_warnings` are allow-listed) and no sanitizer report; every AOV is finite, alpha within 0..1,
nsamples >= 1; **determinism**: a second run with 2 threads instead of 1 gives a bit-identical beauty AOV; mean
luminance, coverage and mean alpha within 6 % of `tests/reference/stats.json`; and the PNG, box-downscaled 4x, within a
mean absolute sRGB difference of 0.015 (99th percentile 0.10) of `tests/reference/<scene>.png`. On an unchanged build
the difference is exactly 0; the tolerances absorb another compiler or libm while still catching a lost light, a wrong
material, a shifted camera or a missing object. Sanitizer builds (`--sanitizer`) use looser image tolerances because
`-O1` changes the noise realisation.

Changing a scene or accepting a new image:

```bash
$EDITOR tests/regress_gen.py && python3 tests/regress_gen.py     # scenes are generated; do not edit the JSON by hand
python3 tests/regress_run.py --only NAME --sheet                  # renders; out/tests/regress/sheet.png shows render | reference
python3 tests/regress_run.py --update NAME                        # ONLY after looking at out/tests/regress/NAME.png
```

Every reference was looked at when it was stored (2026-12-14): each sheet was inspected for the features in the table
(the cut caps in `10`, the absent hidden cube and the green / metal / purple overrides in `12`, the shaft and the
puff's notch in `13`, the capsule / disc / quad shapes in `14`). Two limits of that inspection, stated plainly: at
160x120 and 8 spp fine detail is noise, so `09_dof_blades` confirms that defocus and bokeh discs exist but not that the
discs are hexagons, and `fe_section` confirms a capped cut through the pistol but not its internal detail.
`fe_section`'s grip area is speckled: the default cut
plane coincides with a face of the pistol and the cap z-fights with it (open bug, `docs/KNOWN_ISSUES.md`). The reference
therefore contains that artifact; when the bug is fixed this scene will fail and must be re-stored.

## Fuzz set (`tests/fuzz_scene.py`)

The callers are language models, so malformed input is normal input. About 1350 core cases and 200 front-end cases:
unparsable / truncated / non-object JSON, every scene section replaced by a number, string, list or junk, wrong types
and absurd values for every documented key of `render`, `camera`, `materials`, `primitives`, `lights`, `env`,
`volumes`, `particles`, `post`, `output`, `clip_plane`; 24 hand-built broken GLBs (empty, truncated, lying lengths,
indices and buffer views out of range, NaN positions, node cycles); broken `.npy` grids and particle tables; missing and
fake texture / HDR files; huge `spp` with a `time_limit`; 1x1 and 3x1 images through the denoiser and every post
effect; corrupted AOVs fed to `post`; every procedural layer with all-zero / negative / 1e30 / 1e-30 parameters; and
for the front end every top-level key and `view` key with wrong types and out-of-range values.

Verdicts:

* **FAIL**: crash (signal, abort, sanitizer report), hang, a "successful" render with NaN/Inf in the beauty AOV or the
  statistics, an error exit with no `setpiece` message, and for the front end a Python traceback, `internal_error`, or
  stdout that is not exactly one JSON object.
* **XFAIL**: a FAIL listed in `tests/fuzz_known.json` (an open bug in a file the test owner may not edit). It does not
  fail the run; once fixed the case reports XPASS and asks to be delisted.
* **SOFT**: unambiguously malformed input rendered with exit 0 and no warning. Counted and listed in the report
  (`out/tests/fuzz/report.txt`); fails the run only with `--strict`. See "Known gaps".
* **PASS**: error exit with a `setpiece: ...` message, a render with a warning, or a clean render of unusual-but-legal input.

Memory is capped at 4 GB per case (`RLIMIT_AS`) so a huge-allocation bug cannot take the machine down; sanitizer runs
skip the multi-gigabyte cases and run with `allocator_may_return_null=1`.

## Sanitizers

```bash
make -C core B=../build/tests_asan CFLAGS="-O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer -std=gnu11 -pthread -march=native -ffast-math -fno-finite-math-only"
SETPIECE_CORE=$PWD/build/tests_asan/setpiece_core ASAN_OPTIONS=detect_leaks=0 python3 tests/regress_run.py --sanitizer
SETPIECE_CORE=$PWD/build/tests_asan/setpiece_core python3 tests/fuzz_scene.py --sanitizer
sh tests/regress_tsan.sh
```

The Makefile's `CFLAGS` override links as written (no adjustment was needed). Leak detection is off: the core is a
one-shot process that never frees the scene.

## Results

Run on 2026-12-15 against version 0.2.0, on an idle 2-core machine.

| what | result |
|---|---|
| `tests/run_all.sh --quick` | **13 / 13 PASS**, about one minute |
| `tests/run_all.sh --full` | **24 / 24 PASS**: the quick set plus the BVH tests, the three preset render sweeps, the QA self-test (33 / 33), the denoiser under ASan, the full fuzz set, regression and fuzz under ASan + UBSan, and ThreadSanitizer |
| `tests/mcp_client_test.py` | 118 / 118 checks |
| `tests/ux_docs_commands.py` | every scene block and command printed in `SKILL.md`, `README.md`, the guide, tutorial, cookbook and troubleshooting page resolves |
| `scripts/audit.py` | 507 features rendered, 0 failed, 0 with QA errors on default settings ([`FEATURE_AUDIT.md`](FEATURE_AUDIT.md)) |
| fuzz under ASan + UBSan | no memory errors; 7 known signed-overflow reports with absurd parameters, listed in `tests/fuzz_known.json` |

## Known gaps

* **The core validates almost nothing.** About 470 of the 1340 core fuzz cases are SOFT: a string where a number is
  expected, a scalar for a vector, a negative roughness, a 5-element transform, an unknown tonemap name are all
  rendered with exit 0 and an empty stderr (zero-size lights and `camera.pos == camera.target` do warn). Nothing crashes any more, but the caller is not told. The front
  end validates far more; callers of the low-level format get no such help.
* Reference images are 160x120 at <= 8 spp: they catch structural regressions, not subtle shading changes (a 3 %
  change in a BSDF lobe passes). The module tests (`bsdf_unit`, `lights_furnace`, `volumes_energy`) cover exact values.
* No test in `run_all.sh` covers `setpiece turntable`, `setpiece sheet`, `setpiece check` or OIDN output quality (the MCP server has its own
  test, `tests/mcp_client_test.py`, run by `make test`; `scripts/audit.py` exercises every named feature).
* Determinism is asserted across thread counts on one machine, not across compilers or CPUs.
