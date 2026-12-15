---
name: setpiece
description: Render GLB models to photographic product / catalogue / exploded / section / effect images with the Setpiece headless path tracer. One JSON scene in, one PNG + one JSON result (with machine QA) out. Load this before calling `python3 -m setpiece`.
---
# Setpiece for AI callers

Setpiece is a CPU path tracer (C core, `build/setpiece_core`) behind a Python front end that does the photographer's job for
you: it frames the subject exactly, picks a stage, a lighting rig, materials and a grade from presets, renders, then
measures the image (QA) because you cannot see it. Run it from the repo root as `python3 -m setpiece ...` (or `bin/setpiece`).
stdout is exactly one JSON object; progress goes to stderr.

## 90-second quick start

```sh
python3 -m setpiece info models/m16/m16.glb                      # nodes, materials, size, suggested shots
python3 -m setpiece quick models/m16/m16.glb --size 900 --out out/m16.png          # zero config: hero shot, draft
python3 -m setpiece quick models/m16/m16.glb --shot catalog_profile --dry-run      # validate only, < 1 s, nothing traced
python3 -m setpiece render examples/02_catalog_profile.json --quality draft --set 'size=[900,600]'
python3 -m setpiece spec shots        # also: scene stages sets lighting environments materials effects looks post quality qa
```

Read `status` in the result first, then `next`, then look at the PNG if you can.

## The scene (only `subject` is required)

```jsonc
{
  "subject": "models/m16/m16.glb",            // path | model name | list | [{file, position, rotation, scale, lay_flat, on_floor, hide}]
  "shot": "hero",                             // camera preset: also picks default stage, lighting and look  (setpiece spec shots)
  "view": {"azimuth": 35, "elevation": 18,    // DEGREES. 0 = camera in front (-Y side), 90 = +X side; names: front, broadside, end ...
           "fill": 0.8,                       // fraction of the frame the subject spans (exact, not approximate)
           "focal_mm": 85, "dof": "natural",  // deep | natural | shallow, or "fstop": 8
           "look_at": "trigger",              // node regex: frame this part instead of the whole subject
           "focus_on": "front_sight", "offset": [0.1, 0]},
  "stage": "seamless_grey",                   // or {"name": "plinth_museum", "height": 1.0}; "transparent" = PNG with alpha
  // "set": "workshop_bench",                 // a built 3D environment; replaces the stage (setpiece spec sets)
  "lighting": {"rig": "product_dark", "intensity": 1.2, "key_side": "left"},   // or just the rig name; "add": [core lights] appends to the rig
  "hide": ["^sling_"],                        // node regexes: not rendered, ignored for framing and floor contact
  "environment": "studio_soft_overhead",      // optional; rigs bring their own
  "materials": {"polymer_black": "polymer_black_worn",   // regex on GLB MATERIAL names -> preset
                "node:^barrel_flash_hider$": {"preset": "steel_phosphate_dark", "override": {"roughness": 0.4}},   // regex on NODE names
                "chrome_bolt": {"base": [0.55, 0.55, 0.56], "metallic": 1, "roughness": 0.12}},   // inline core material
  "explode": "auto",                          // or 0.6, or {"amount": 1, "groups": {"node regex": [x, y, z] metres}}
  "section": "auto",                          // or "x" "y" "z" "-x".. or {"axis": "y", "offset": 0.004, "cap": "plaster_white"}; caps default to light matte
  "effects": [{"type": "haze", "density": 0.5}],                 // setpiece spec effects [name]
  "look": {"name": "product_dark", "exposure": 0.3},             // grade; any post key may be overridden here
  "post": {"vignette": 0.2},                  // raw post overrides applied after the look
  "quality": "draft",                         // preview | draft | standard | final, or {"preset": "draft", "spp": 12, "denoise": "oidn"}
  "size": [1800, 1200],                       // FULL-quality pixels; draft renders half, preview a third
  "time_limit": 30,                           // optional: the best image the core can trace in 30 s (progressive, even noise)
  "seed": 1, "output": "out/m16_hero.png",
  "keep_aovs": true,                          // keep the AOV files so `setpiece regrade` / `setpiece check` work without re-tracing
  "qa": {"rounds": 2}                         // false = skip; {"autofix": false} = report only
}
```
Every key at the command line: `--set view.azimuth=60 --set 'size=[900,600]' --set lighting.intensity=1.5`.

## Choosing shot / stage / lighting / materials / look

| subject | shot | stage | lighting | look | notes |
|---|---|---|---|---|---|
| matte / parkerized / anodized metal | `hero`, `low_angle` | `seamless_grey`, `seamless_charcoal` | `product_dark` (rims), `softbox_key` | `product_clean`, `product_dark` | dark matte needs rim light or a lighter stage, else SEPARATION_LOW |
| chrome, polished steel, jewellery | `hero`, `macro` | `gloss_black`, `infinite_white` | `light_tent`, `strip_pair`, `glass_strips` | `product_dark`, `glamour` | mirrors show the room: give them big soft things to reflect, never a bare black studio |
| glass, lenses, bottles | `glamour_glass` | `gloss_black` | `strip_pair`, `glass_strips`, `backlit_silhouette` | `product_dark` | depth is raised automatically; slowest opaque-free case; judge at `standard` |
| marble, busts, statues | `portrait` | `seamless_black`, `plinth_museum`, set `museum_gallery` | `rembrandt`, `museum_spot`, `window_light` | `museum`, `noir` | SSS presets (`marble_*`, `alabaster`, `skin_*`) scale `sss_radius` with object size |
| dark subject on dark set | `hero`, `bench_flatlay` | `bench_dark`, `seamless_black` | `product_dark`, `rim_only`, `dramatic_rim` | `product_dark`, `moody` | QA mood becomes low_key automatically; expect a SEPARATION_LOW warning to judge |
| catalogue / spec sheet | `catalog_profile`, `front`, `side`, `top_down` | `seamless_white`, `infinite_white`, `transparent` | `product_white`, `catalog_even` | `catalog_white` | 200 mm lens, deep focus, soft contact shadow; needs no tuning |
| tiny objects (< 3 cm) | `macro` + `view.look_at` | `seamless_grey` | `macro_ring`, `product_dark` | `macro_crisp` | `dof: "shallow"` is razor thin at this scale: use `"dof": "deep"` to document |
| long thin objects (rifles, tools) | `catalog_profile`, `high_angle`, `bench_flatlay` | `seamless_*`, `bench_dark`, set `armory_rack` | `product_dark`, `top_down_soft` | `product_clean` | use `"size": "wide"`; `azimuth: "broadside"` finds the long side; `lay_flat` for bench shots |
| assembly documentation | `exploded`, `section`, `detail_grid` | `seamless_grey` | `softbox_key` | `neutral` | `explode: "auto"` uses the model's manifest hints; section keeps the floor |

Materials: GLB materials are auto-assigned by name (`setpiece info model.glb` shows how). Search presets with
`python3 -m setpiece materials walnut` (316 presets; `--params` prints the values). Unmatched GLB materials are listed in
`warnings[code=materials_unmatched]` with a paste-able `fix.materials` rule.

Effects that work out of the box: `haze`, `god_rays` (shafts need a hard / patterned key such as `window_blinds`,
`museum_spot` or a `spot`), `dust_motes`, `grinder_sparks`, `sparks`, `embers`, `ground_mist`, `steam`, `rain`,
`droplets`, `debris`. Particle effects share `count, amount, size, spread, ground_z, seed, time`.

## Reading the result

```jsonc
{"ok": true,                       // an image file was written. NOT a verdict.
 "status": "ok_with_warnings",     // ok | ok_with_warnings | qa_errors | unchecked   <- the verdict
 "next": "usable; review SEPARATION_LOW",
 "image": "/abs/out/x.png", "size": [500, 334], "seconds": {"render": 41.8, "qa": 1.5, "total": 43.8},
 "camera": {"azimuth": 35.0, "elevation": 18.0, "distance": 0.59, "dof": {"fstop": 22}, "framed_bounds_ndc": [-0.75, 0.75, -0.8, 0.8]},
 "materials": {"assigned": {"walnut": "walnut_oiled (rule 'walnut')"}, "unmatched": ["bushing"]},
 "qa": {"ok": true, "score": 75, "rounds": 1, "fixes": [{"round": 1, "rerender": "full", "issues": ["EXPOSURE_BLOWN"]}],
        "issues": [{"code": "SEPARATION_LOW", "severity": "warn", "message": "...numbers...",
                    "fix": {"action": "separate"}, "hint": "boost the rim light ...", "apply": "choose a contrasting \"stage\" ..."}],
        "metrics": {"fill": 0.77, "exposure_key": 0.40, "exposure_key_target": 0.32, "clip_frac": 0.0}},
 "warnings": [{"code": "name_corrected", "message": "...", "fix": "write 'product_dark'"}]}
```
- Exit codes: 0 ok, 1 render failed, 2 scene / usage error (nothing rendered), 3 rendered but QA errors remain.
- Errors: `{"ok": false, "error": {code, message, key, did_you_mean, valid, fix}}`. `fix` is paste-able when it is an object.
- QA issue severities: `error` = wrong image; `warn` = judge it; `info` = context (hidden far-side parts, draft noise).
- `apply` on an issue tells you the scene key or command; `fix` is the core-level action the autofixer uses.
- Common codes: EXPOSURE_BLOWN / HOT / UNDER / CRUSHED (post-only fix), SEPARATION_LOW (stage or rim light),
  FRAMING_CUT_OFF / TOO_SMALL / OFF_CENTRE and VIEW_WRONG_SIDE / CAMERA_INSIDE (change `view`), FOCUS_MISSED / SHALLOW
  (`dof`, `focus_on`), LIGHT_FLAT / HARSH / COLOR_CAST, NOISE_* (raise quality), GLASS_BLACK, GEOM_FLOATING / SUNK.
- QA already knows what you intended: tinted rigs and warm looks are not "colour casts", sparks are not "fireflies",
  transparent backgrounds are not "under-exposed", draft noise is not an error.
- Defects are fixed automatically, choices are not. Exposure is corrected only when 2 % or more of the subject is
  clipped or the subject is buried in darkness; an image that is merely brighter or darker than the mood target is
  reported as a warning with `[not auto-fixed: ...]` and its `apply` string, and left alone. If you wanted it
  brighter, apply that string (`setpiece regrade --exposure`, or `post.exposure`).
- `VIEW_BEHIND_GLASS` (subject in a display case): QA could not measure the subject; look at the image.

## Iterate cheaply

1. `--dry-run`: catches every bad name, key, path and type in under a second.
2. `--quality preview` (third size, 3 spp) for composition; `draft` (half size, 6 spp) for light and materials. Keep
   `"size"` at or below `[1200, 800]` while iterating. QA never re-traces at preview and at most once at draft.
3. Render once with `"keep_aovs": true`, then change exposure and grade without tracing:
   `python3 -m setpiece regrade out/x.png --exposure +0.7`, `--look filmic_warm -o out/x_warm.png`, `--set vignette=0.3`,
   or `--apply-qa` to apply QA's own exposure / contrast / gain fixes (under a second each: the denoised image is cached).
   On a loaded machine give a time budget instead of guessing spp: `--time-limit 20` (or `"time_limit": 20`). The core
   makes progressive whole-frame passes and stops on time, so the noise is even; QA then never re-traces.
4. Compare variants in one image: `python3 -m setpiece sheet a.png b.png c.png -o sheet.png`.
5. Keeper: `--quality standard` or `final`. Same scene + seed = same image.
6. Denoising: Intel Open Image Denoise is used from draft up when the `oidn` package is installed (`setpiece doctor`
   says whether it is). At 6 samples it INVENTS plausible fine texture (checkering, leather grain, engraving): judge
   those at `standard` or in a 1:1 crop (`--set view.zoom=3`). Without `oidn` the built-in filter is blotchy at draft.

## Performance (measured on 2 cores, no GPU, machine otherwise idle; `size` 1800x1200 unless noted)

| what | pixels | wall time |
|---|---|---|
| `--dry-run` | - | 0.1 s |
| preview hero, 61 k triangles | 612x408 | 1.7 s |
| draft hero / catalogue profile / exploded / section | 900x600 | 5-6 s |
| draft glass lens (`glamour_glass`, 423 k triangles) | 900x600 | 6 s |
| draft marble bust (`portrait`, 2.0 M triangles) | 600x750 | 6 s |
| draft in a 3D set (`workshop_bench`) | 900x600 | 7 s |
| draft + `grinder_sparks` | 900x600 | 6 s |
| draft + `haze` | 900x600 | 12 s |
| draft + `god_rays` + `dust_motes` | 900x600 | 20 s |
| standard hero (16 spp adaptive), scout + one trace | 1800x1200 | 36-64 s depending on the model |
| final hero (96 spp adaptive), scout + one trace | 1800x1200 | 4.6 min |
| `regrade` / `check` / `sheet` | any | 0.3-0.5 s |
| any scene with `--time-limit N` | any | N + 2-4 s |
| turntable, 12 frames draft | 900x600 | 53 s (4.4 s per frame) |

What makes it slow, in order: pixels x samples (draft to standard is about 10x), participating media (`haze`,
`god_rays`, `fog`, `smoke_*`: 2-4x), glass depth (each element adds bounces), subsurface scattering, reflective floors
(`gloss_black`, `mirror_floor`). Standard and final first render a small scout image and fix framing, focus, exposure
and lighting on it, so the full-size trace runs once; only an error found afterwards may trigger one more.
`"qa": {"autofix": false}` reports without changing anything. `SETPIECE_THREADS=n` sets the thread count (default: every available core):
set it to the number of cores.

## Pitfalls

- `ok: true` with `status: qa_errors` and exit code 3 is a failed image. Read `status`.
- `size` is the full-quality size: `--size 900` at draft gives 450 px.
- Angles are degrees; `view.azimuth: 1.57` is 1.57 degrees (you get an `angle_looks_like_radians` warning).
- View keys go under `"view"`, post keys under `"post"` or `"look"`; a misplaced key is an error whose `fix` shows the place.
- `materials` keys are regexes on GLB material names; use `node:<regex>` for node names. A rule that matches nothing
  gives `material_rule_unused` with the valid names.
- A misspelt rig / look / environment / effect is corrected to the closest name with a `name_corrected` warning; if
  nothing is close you get an `unknown_*` warning (rig, look, environment: a default is used) or an error (effect).
- A set (`"set": ...`) is lit by its own practical lights and QA only reports (no autofix) unless you pass `"qa": {"rounds": n}`.
  The default `fill` shows mostly the subject: use `"view": {"fill": 0.4}` to see the room.
- Environment azimuths in core env dicts are counter-clockwise from +X; camera azimuth 0 is at -Y (env_az = camera_az - 90).
  Named environments rotate with the camera for you.
- `bokeh_lights` sit far behind the subject: invisible behind a `seamless_*` sweep; use `gloss_black` or `stage: "none"`.
- Thin emissive streaks (`sparks`, `embers`, `fireflies`) can turn blocky under the built-in denoiser at low spp (a fix
  in the core denoiser is in progress): if you see blocks use `"quality": {"preset": "draft", "denoise": "none", "spp": 24}`.
- Section caps are a light neutral matte by default so the cut reads; `"section": {"cap": "<preset>"}` chooses another,
  `"cap": false` shows each solid's own material. Glass is never capped with the cap material. `result.section` reports
  the plane (`normal`, `point`) that `"auto"` chose.
- AOVs (`keep_aovs`): particle pixels have `objid == -1` with `depth > 0`; background has depth 0.
- One extra light on top of a rig: `"lighting": {"rig": "softbox_key", "add": [{"type": "spot", "pos": [x,y,z], "target": [x,y,z], "cone": 25, "power": 20}]}`
  (world metres; `result.subject.center` and `result.camera.pos` tell you where things are; light keys: `setpiece spec core`).
- `--no-qa` / `"qa": false` gives `status: unchecked`: only do that when you will look at the image yourself.
- Transparent stage: add `{"name": "transparent", "shadow": true}` to keep the contact shadow in the alpha.

## Extending

- Material preset: add an entry to `setpiece/data/materials_surface.json` under `"materials"`:
  `"my_finish": {"doc": "...", "tags": ["metal"], "match": ["regex on GLB material names"], "params": {core material keys, "procs": [...]}}`.
  Layer names and parameters: `python3 -m setpiece spec procs [name]`.
- Look: `setpiece/data/looks.json` under `"looks"`: `{"doc": "...", "post": {post keys}}`. Environment: `setpiece/data/envs.json` under `"envs"`.
- Lighting rig: a function in `setpiece/rigs.py` decorated with `@_rig`; build lights with `x.rect / x.disk / x.spot / x.bulb / x.sun`
  (azimuth relative to the camera, irradiance at the subject) and end with `x.env(...)` or `x.studio(...)`.
- Particle effect: a function in `setpiece/particles.py` decorated with `@_effect(name, doc, {option: doc})`. Volume effect:
  an entry in `setpiece/data/volumes.json` (`setpiece/volumes.py` builds it).
- After any addition run `python3 tests/ux_names_sweep.py` (every name must resolve; 210 checks in about 20 s) and
  `python3 tests/frontend_smoke.py`.

More: `docs/TUTORIAL.md` (worked walkthrough), `docs/COOKBOOK.md` (recipes), `docs/TROUBLESHOOTING.md`, `llms.txt`.
