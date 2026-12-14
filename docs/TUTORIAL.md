# Setpiece tutorial: one model, eight jobs

A worked walkthrough with the commands exactly as they were run and excerpts of what came back. The model is a
61 772-triangle M1911 pistol (`models/samples/m1911.glb`); every step works the same way with
`models/m16/m16.glb` or any other GLB. The scenes are `examples/ux_pistol_*.json`.

The result excerpts were recorded with version 0.1.0 on a heavily loaded machine, at 450 to 500 px wide. The
`seconds` in them are therefore pessimistic: on an idle 2-core machine version 0.2.0 renders each of these drafts in
5 to 20 seconds at twice that size. Verdicts can differ too: 0.2.0 reports brightness differences as warnings where
0.1.0 corrected them (see `CHANGELOG.md`).

Three rules before starting:

1. Run from the repo root. stdout is one JSON object; progress is on stderr.
2. Read `status` (the verdict) and `next` (what to do), not `ok` (a file was written).
3. Add `--dry-run` to any `render` / `quick` command to validate it in under a second.

## 0. Look at the model

```sh
python3 -m setpiece info models/samples/m1911.glb
```
Returns the size in metres, the node list, the GLB materials and how they will be auto-assigned, for example
`"parkerized_frame": "parkerized (match:parkeri[sz]ed)"`, `"walnut": "walnut (name)"`, and
`unmatched_materials` (`bushing`, `hammer`, `trigger` ... keep their GLB values until you give a rule).

## a. Product hero with zero configuration

```sh
python3 -m setpiece quick models/samples/m1911.glb --size 900 --out out/tut/a_hero.png
```
```json
{"ok": true, "status": "ok", "next": "looks right: re-render with \"quality\": \"standard\" or \"final\" for the keeper",
 "size": [450, 300], "shot": "hero", "stage": "seamless_grey", "lighting": "product_dark",
 "seconds": {"resolve": 0.19, "render": 12.07, "qa": 0.34, "total": 12.76},
 "qa": {"ok": true, "score": 77, "rounds": 0,
        "issues": [{"code": "NOISE_DENOISED_HEAVY", "severity": "info", "message": "... [not auto-fixed: expected at draft quality; render at standard or final for a clean image]"},
                   {"code": "VISIBILITY_PART_HIDDEN", "severity": "info", "message": "5 subject part(s) are inside the frame but have no visible pixel: fp_stop, mag_catch, ..."}]},
 "warnings": [{"code": "materials_unmatched", "fix": {"materials": {"^(bushing|extractor|...|trigger)$": "parkerized"}}}]}
```
13.5 s. `quick` defaults to draft quality, and `--size` is the full-quality width (draft renders half). The only
warning carries a rule you can paste into `"materials"`.

## b. Worn parkerized steel, oiled walnut, dark bench, low key

`examples/ux_pistol_bench_lowkey.json`:
```json
{"subject": "models/samples/m1911.glb",
 "shot": "bench_flatlay", "stage": "bench_dark", "lighting": "product_dark", "look": "product_dark",
 "materials": {"parkerized.*": "parkerized_worn", "walnut": "walnut_oiled",
               "^(bushing|extractor|fp_stop|grip_safety|hammer|loop|mag_catch|housing|plug|plunger|slide_stop|thumb_safety|trigger)$": "parkerized_worn"},
 "quality": "draft", "size": [1000, 667], "keep_aovs": true, "output": "out/ux_pistol_bench_lowkey.png"}
```
```sh
python3 -m setpiece materials parkerized
python3 -m setpiece render examples/ux_pistol_bench_lowkey.json --out out/tut/b_bench.png
```
```json
{"status": "ok_with_warnings", "next": "usable; review SEPARATION_LOW", "size": [500, 334], "seconds": {"render": 25.84, "total": 27.0},
 "materials": {"assigned": {"parkerized_frame": "parkerized_worn (rule 'parkerized.*')", "walnut": "walnut_oiled (rule 'walnut')"}, "unmatched": []},
 "qa": {"ok": true, "score": 75.0, "rounds": 1, "fixes": [{"round": 1, "rerender": "full", "issues": ["EXPOSURE_BLOWN", "SEPARATION_LOW"]}],
        "issues": [{"code": "SEPARATION_LOW", "severity": "warn",
                    "message": "dark subject on dark background: silhouette contrast below 0.07 on 88% of the outline ... [low-key stage/look: reported as a warning]",
                    "apply": "subject and background have the same brightness: choose a contrasting \"stage\" ..., a rig with rim lights ..."}]},
 "post": {"exposure": -2.6}}
```
27.5 s including one automatic re-render: the rig was about 2.6 EV hot for a low-key bench, QA pulled the exposure
down and strengthened the rim light. What remains is a warning to judge: a dark pistol on a dark bench is the brief.
`materials` rules are regexes on GLB material names; the result says which rule won for each.

## c. Catalogue profile on white, and a transparent cut-out

```sh
python3 -m setpiece render examples/ux_pistol_catalog.json --out out/tut/c_catalog.png
python3 -m setpiece render examples/ux_pistol_catalog.json --set 'stage={"name":"transparent","shadow":true}' --out out/tut/c_alpha.png
```
The scene is just `{"subject": ..., "shot": "catalog_profile"}` plus size and quality: the shot brings a 200 mm lens,
the broadside azimuth, `seamless_white`, `product_white` lighting and the `catalog_white` look.
```json
{"status": "ok", "stage": "seamless_white", "lighting": "product_white", "seconds": {"total": 20.06},
 "qa": {"ok": true, "score": 98, "rounds": 0, "metrics": {"fill": 0.8563, "fill_target": 0.86, "cut_off": 0}}}
```
20.7 s for white, 13.1 s for the cut-out (`status: ok`, score 98, identical exposure: QA does not "lift" a subject
because the empty background reads as black). `--set` takes any scene key, with JSON values.

## d. Exploded view and capped section

```sh
python3 -m setpiece quick models/samples/m1911.glb --shot exploded --size 900 --out out/tut/d_exploded.png
python3 -m setpiece quick models/samples/m1911.glb --shot section --size 900 --out out/tut/d_section.png
```
Both `status: ok`, 15.9 s and 17.3 s. `explode` defaults to `"auto"` (manifest hints, else every part moves away from
the centre); refine with `"explode": {"groups": {"slide|.*sight": [0, 0, 0.05]}}`. `section` defaults to `"auto"`
(the camera faces the cut); move the plane with `"section": {"axis": "y", "offset": 0.004}`. The stage floor stays in
section views. Cut faces get a light neutral matte cap so the section reads (`"section": {"cap": "<preset>"}` for
another finish, `"cap": false` for each solid's own material), and the result reports the plane that was chosen:
`"section": {"normal": [0.0, -1.0, 0.0], "point": [0.086, 0.0, 0.073], "cap": "auto (light neutral matte)"}`.

## e. Haze with a light shaft and dust motes; a spark shower

`examples/ux_pistol_light_shaft.json` (the important lines):
```json
{"subject": "models/samples/m1911.glb", "shot": "hero", "stage": "seamless_black",
 "lighting": "window_blinds", "look": "product_dark",
 "effects": [{"type": "god_rays", "density": 0.6}, {"type": "dust_motes", "amount": 0.5, "size": 0.6}],
 "quality": "draft", "size": [1000, 667], "output": "out/ux_pistol_light_shaft.png"}
```
```sh
python3 -m setpiece spec effects god_rays
python3 -m setpiece render examples/ux_pistol_light_shaft.json --out out/tut/e_shaft.png
python3 -m setpiece render examples/ux_pistol_sparks.json --out out/tut/e_sparks.png
```
Shafts need three things: haze (`god_rays` or `haze`), a hard light that something breaks up (`window_blinds`
stripes, a `museum_spot`), and a dark background. Keep `density` at 0.5-1: above that the haze veils the subject, and
QA says so with `EXPOSURE_BLOWN ... [not auto-fixed: the scene has haze/fog/smoke ...]` instead of darkening the frame.
Volumes are the slowest feature: 81 s for this 500x334 frame (two traces, because QA strengthened the rim light once;
`status: ok_with_warnings`, the remaining warning is that veil notice).

The spark scene only adds `"effects": [{"type": "grinder_sparks"}]` on `bench_dark`:
```json
{"status": "ok", "seconds": {"render": 13.77, "post": 0.5, "total": 15.26},
 "qa": {"ok": true, "score": 96, "rounds": 2,
        "fixes": [{"round": 1, "rerender": "post", "issues": ["EXPOSURE_BLOWN"]}, {"round": 2, "rerender": "post", "issues": ["EXPOSURE_HOT"]}],
        "issues": [{"code": "NOISE_FIREFLIES", "severity": "info", "message": "671 firefly pixels ... [not auto-fixed: bright isolated pixels are expected with this effect (sparks / particles / motes)]"}]}}
```
15.7 s (re-run at 19:02 with the final core, load 5.5). Both fix rounds were post-only (0.5 s together): exposure
changes never re-trace, and QA leaves the sparks and their warm light alone.

## f. "Why is it dark?" from QA alone, fixed without re-rendering

`examples/ux_pistol_too_dark.json` has `"lighting": {"rig": "softbox_key", "intensity": 0.04}`, `"qa": {"autofix": false}`
and `"keep_aovs": true`.
```sh
python3 -m setpiece render examples/ux_pistol_too_dark.json --out out/tut/f_dark.png
```
```json
{"ok": true, "status": "qa_errors", "next": "image written but QA found errors (EXPOSURE_UNDER, SEPARATION_LOW): apply qa.issues[].apply, then render again",
 "qa": {"ok": false, "score": 54,
        "issues": [{"code": "EXPOSURE_UNDER", "severity": "error",
                    "message": "under-exposed: exposure key 0.01 vs target 0.46 for mood 'neutral' (subject median display 0.00)",
                    "fix": {"action": "exposure_ev", "delta_ev": 6.09, "rerender": "post"},
                    "apply": "post-only: `setpiece regrade IMAGE.png --exposure +6.09` (needs \"keep_aovs\": true), or add +6.09 to \"post\": {\"exposure\": ...}; to fix it at the source multiply \"lighting\": {\"intensity\": ...} by 68.03"},
                   {"code": "SEPARATION_LOW", "severity": "error", "message": "dark subject on dark background ..."}]}}
```
Exit code 3. The diagnosis is in the first issue: the exposure key is 0.01 against a target of 0.46, and it is a
post-only fix. Apply it without tracing a single ray:
```sh
python3 -m setpiece check out/tut/f_dark.png
python3 -m setpiece regrade out/tut/f_dark.png --apply-qa -o out/tut/f_fixed.png
```
```json
{"ok": true, "status": "ok", "image": ".../out/tut/f_fixed.png", "regraded_from": ".../out/tut/f_dark.png",
 "applied": ["qa: EXPOSURE_UNDER"], "post": {"tonemap": "agx", "exposure": 4.99}, "seconds": {"post": 3.22, "total": 4.34},
 "qa": {"ok": true, "score": 75.0, "rounds": 1}}
```
5 s instead of a 20 s re-render (1.6 s with the current core, which caches the denoised image), and `SEPARATION_LOW`
disappeared with the exposure. The true cause is still in the
scene: the durable fix is `lighting.intensity` (the hint gives the factor; the lights were 25x too weak and QA's
estimate from a nearly black 8-bit image is within about a stop). A re-grade is capped at 5 EV and amplifies noise,
so correct the scene for the keeper.

## g. Warm filmic grade, turntable, contact sheet

Swapping the look is also post-only when the AOVs were kept (step b used `"keep_aovs": true`):
```sh
python3 -m setpiece regrade out/tut/b_bench.png --look filmic_warm -o out/tut/g_bench_warm.png
```
```json
{"status": "ok_with_warnings", "applied": ["look=filmic_warm"], "seconds": {"post": 1.54, "total": 2.18},
 "post": {"tonemap": "filmic", "temperature": 0.22, "contrast": 1.06, "exposure": -2.6}}
```
2.9 s; the exposure found in step b carries over. For the spin, `examples/ux_pistol_warm_turntable.json` sets
`"lighting": "bench_tungsten"`, `"look": "filmic_warm"` and `"size": [720, 480]`:
```sh
python3 -m setpiece turntable examples/ux_pistol_warm_turntable.json --frames 12 --fps 12 -o out/tut/g_turn.mp4
python3 -m setpiece sheet out/tut/g_turn.mp4.frames/frame_0000.png out/tut/g_turn.mp4.frames/frame_0003.png out/tut/g_turn.mp4.frames/frame_0006.png out/tut/g_turn.mp4.frames/frame_0009.png -o out/tut/g_sheet.png
```
```json
{"ok": true, "frames": 12, "fps": 12, "size": [360, 240], "seconds": {"render": 87.3, "total": 88.39},
 "frames_dir": ".../out/tut/g_turn.mp4.frames", "first_frame": ".../out/tut/g_turn.mp4.frames/frame_0000.png", "video": ".../out/tut/g_turn.mp4"}
```
89 s for 12 frames at 360x240 (camera, lights and stage stay fixed; the subject turns; no QA per frame). The
sheet is a labelled grid: one image to look at instead of twelve.

## h. A 3D set

```sh
python3 -m setpiece spec sets
python3 -m setpiece spec sets workshop_bench
python3 -m setpiece render examples/ux_pistol_workshop_set.json --out out/tut/h_set.png
```
`"set": "workshop_bench"` replaces the stage and, unless you give `lighting`, the rig: the set brings its own pendant
lamp and shop fill. `setpiece spec sets <name>` lists options, the safe camera range and suggested shots.
```json
{"status": "ok", "next": "looks right: re-render with \"quality\": \"standard\" or \"final\" for the keeper",
 "stage": "none", "lighting": "set:workshop_bench", "size": [500, 334],
 "seconds": {"resolve": 3.11, "prepass": 0.22, "render": 17.55, "qa": 0.48, "total": 21.27}, "qa": {"ok": true, "score": 97, "rounds": 0}}
```
22.7 s (3 s of it builds the set geometry). Sets are lit by design, so QA only reports for them (no automatic fix rounds) unless you ask with
`"qa": {"rounds": 2}`. Use `"view": {"fill": 0.45}` or less to see the room rather than only the subject.

## i. When you get it wrong

| what was written | what comes back |
|---|---|
| `--shot heroo` | error `unknown_shot`: `did you mean 'hero'?` plus `valid` |
| `"lighting": "product_drak"` | renders with `product_dark`; warning `name_corrected` with `fix: "write 'product_dark'"` |
| `"azimuth": 90` at the top level | error `misplaced_scene_key` with `fix: {"view": {"azimuth": 90}}` |
| `"view": {"azimuth": "90"}` | renders; warning `numbers_as_strings` |
| `"view": {"azimuth": 1.5708}` | renders at 1.57 degrees; warning `angle_looks_like_radians` with `fix: {"view": {"azimuth": 90.0}}` |
| `"subject": "models/nope.glb"` | error `model_not_found` with `searched` and `available` |
| `"materials": {"grip_panel.*": "walnut_oiled"}` | renders; warning `material_rule_unused` with the valid material names |
| `"materials": {"walnut": "walnut_oild"}` | error `unknown_material` with `did_you_mean` |
| `"effects": [{"type": "haze", "densty": 2}]` | renders; warning `effect_option_ignored` listing the valid options |

All of these are covered by `python3 tests/ux_names_sweep.py`.

## On a loaded machine: a time budget

```sh
python3 -m setpiece quick models/samples/m1911.glb --size 900 --time-limit 10 --out out/tut/time_limited.png
```
`{"status": "ok", "seconds": {"render": 10.76, "total": 11.11}, "stats": {"mean_spp": 9.06}}`: the core traces
progressive whole-frame passes and stops on time, so the image is evenly sampled however busy the machine is, and QA
only re-grades. `"time_limit": N` in a scene does the same.

## From draft to keeper

When `status` is `ok` (or the warnings are intended), render the same scene with `--quality standard` or `final` and
the full `size`. Same scene and seed give the same image, so nothing else changes. Timings for planning are in
`SKILL.md`; more recipes are in `docs/COOKBOOK.md`; symptoms and fixes in `docs/TROUBLESHOOTING.md`.
