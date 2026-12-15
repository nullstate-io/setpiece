# Setpiece high-level scene spec (for AI callers)

`setpiece render scene.json` turns a short declarative description into a finished image. Everything has a default; you
name intents ("hero", "seamless_grey", "walnut_oiled") and the front end computes camera, framing, lights, materials,
stage, exposure. This file is the static reference; `setpiece spec [topic]` prints the same information assembled live
from the installed presets (always current). Start with `setpiece spec`.

```bash
setpiece render scene.json [--set key=value ...] [--quality draft] [--out x.png] [--no-qa] [--verbose]
setpiece quick model.glb [more.glb] [--shot hero] [--view azimuth=60,dof=deep] [--stage s] [--lighting rig] [--size 900x600]
setpiece info model.glb            # nodes, GLB materials, bbox, manifest hints, material auto-assignment
setpiece spec [topic] [term]       # overview scene shots stages lighting environments materials procs effects looks post quality qa core
setpiece materials [words]         # search presets (name, tags, doc)
setpiece sheet a.png b.png -o sheet.png [--cols 3] [--labels a,b]
setpiece turntable scene.json|model.glb [--frames 48] [--fps 24] [-o turn.mp4|.gif] [--quality draft]
setpiece check out/x.png           # re-run QA on a render (re-traces if the AOVs were not kept)
setpiece doctor                    # build, optional modules, smoke render
```
`python3 -m setpiece ...` and `bin/setpiece ...` are equivalent. stdout is exactly one JSON object (`setpiece spec` prints text);
progress goes to stderr. Exit codes: `0` ok, `1` render failed, `2` usage / scene error, `3` rendered but QA errors remain.

## Minimal and full scene

```jsonc
{"subject": "models/m16/m16.glb"}                    // hero shot, grey sweep, auto materials, standard quality
```
```jsonc
{
  "subject": ["models/m16/m16.glb"],     // path | model name ("m16") | list | [{"file", "position", "rotation", "scale", "on_floor", "lay_flat", "hide"}]
  "shot": "hero",                        // camera preset (table below); default hero
  "view": {"azimuth": 35, "elevation": 18, "fill": 0.8, "focal_mm": 85, "dof": "natural",
           "focus_on": "trigger", "look_at": "receiver.*", "roll": 0, "offset": [0, 0], "zoom": 1},   // any subset overrides the shot
  "stage": "seamless_grey",              // or {"name": "seamless_grey", "color": [r,g,b]}
  "lighting": "product_dark",            // rig name | {"rig": name, "intensity": 1.2, "key_side": "left", ...} | [core lights]
  "environment": "black_studio",         // preset name | core env dict
  "materials": {"parkerized.*": "parkerized_worn",                       // regex on GLB material names -> preset
                "walnut": {"preset": "walnut_oiled", "override": {"roughness": 0.3}},
                "node:trigger": "steel_polished",                        // regex on node names
                "*": "plaster_white"},                                   // everything else (clay render)
  "auto_materials": true,                // false: GLB materials stay unless listed above
  "explode": {"amount": 1.0, "groups": {"upper_.*": [0, 0, 0.08], "mag_.*": [0, 0, -0.12]}},   // or "auto" | number
  "section": {"axis": "-y", "offset": 0.0},                              // or "x" | "auto" | {"normal": [..], "point": [..]}
  "effects": [{"type": "dust_motes", "amount": 1.0}, {"type": "haze", "density": 0.4}],
  "look": "product_clean",               // or {"name": "product_clean", "exposure": 0.3}
  "post": {"vignette": 0.2},             // raw post overrides after the look
  "quality": "draft",                    // preview | draft | standard | final | {"preset": "draft", "spp": 32}
  "size": [1800, 1200],                  // or landscape | portrait | square | wide | tall
  "seed": 1, "output": "out/m16_hero.png", "keep_aovs": false, "qa": true,
  "animation": {"turntable": {"frames": 48, "fps": 24, "output": "out/turn.mp4", "quality": "draft"}}
}
```
JSON may contain `//` and `/* */` comments and trailing commas. YAML is accepted when PyYAML is installed.
Unknown keys are errors that list the valid keys and the closest match; nothing is rendered on an error.

## Conventions
- Metres, Z up. The subject's front faces **-Y**. `azimuth` 0 = camera in front (on the -Y side), 90 = camera on the
  +X side, 180 = behind; `elevation` is degrees above the horizon (90 = straight down).
- Named azimuths: `front back left right`, `broadside` (look along the thinnest horizontal axis: largest silhouette),
  `broadside_back`, `end`, `end_back`, `section` (face the cut). `azimuth_offset` adds degrees to a named azimuth.
- `fill` is the fraction of the frame occupied by the subject's projected bounds on the tighter axis, solved exactly for
  the output aspect: first on the 8 bbox corners of every node (after transforms / explode offsets), then refined on the
  true silhouette from a tiny object-id + depth pre-pass (about 0.3 s; `"prepass": false` in `view` skips it).
- Depth of field: `dof` = `deep` (pinhole), `natural` (aperture chosen so the subject blurs at most ~0.3 % of the frame
  width), `shallow` (~2 %); or an explicit `fstop`. Focus: nearest visible point of `focus_on` (node regex or [x,y,z]),
  else of `look_at`, else the front third of the visible subject. The result reports the f-stop and worst blur in px.
- Placement: by default the whole subject group is dropped so its lowest point rests on z = 0 while parts keep their
  relative positions (assemblies such as camera body + lens stay assembled). `"on_floor": true` on one subject drops
  it individually, `false` leaves it where it was modelled. `lay_flat` rests a subject on its largest flat side.
- A `manifest.json` next to a model is used when present: `explode_hints` (node / group -> offset) for `"explode": "auto"`,
  `parts[].group` for regexes, `interface.optical_axis` for `"section": "auto"`.

## Shots
| shot | intent |
|---|---|
| hero | front three-quarter from slightly above, 85 mm, natural DOF |
| three_quarter | neutral documentation view, higher, everything sharp |
| catalog_profile | dead-on broadside, 200 mm (near-orthographic), white sweep |
| front / back / side | straight elevations, 135 mm |
| top_down | plan view; subject laid flat, long axis horizontal |
| bench_flatlay | subject lying on a dark bench, shot from above at an angle |
| low_angle | low dramatic three-quarter, 40 mm, gloss black stage |
| macro | close detail on `view.look_at`, shallow DOF |
| exploded | parts pushed apart (`explode` defaults to auto) |
| section | capped cutaway facing the camera (`section` defaults to auto axis) |
| turntable | framing that holds while the subject spins |
| portrait | busts / statues: eye level, slight 3/4, 100 mm, upright 4:5 |
| detail_grid | grid of macro crops, one per `view.targets` regex |
| glamour_glass | lenses / glass: gloss black stage, strip lights |
| high_angle, rear_three_quarter | 45 degrees from above; three-quarter from behind |

## Stages
`seamless_<white|grey|black|charcoal|sand|blue|red|green|olive|cream|teal|orange>` (paper sweep, option `color`),
`bench_dark`, `concrete_floor`, `wood_table`, `marble_table`, `plinth_museum` (options `height`, `width`),
`mirror_floor`, `gloss_black`, `infinite_white` (option `color`), `gradient_backdrop` (options `top`, `bottom`),
`transparent` (alpha PNG; option `shadow`), `none`. Stage materials come from the preset library when a suitable
preset exists. In section views with a vertical cut the stage floor is replaced by a flat backdrop colour.

## Lighting, environments, looks, effects, materials
These tables live in other modules / data files and are listed live: `setpiece spec lighting|environments|looks|effects|materials`.
Unknown rig / environment / look / effect names do not fail the render: a built-in fallback is used and the result
carries a warning with `did_you_mean` and `valid`. Unknown material presets, shots, stages and keys are errors (exit 2).
Material auto-assignment: every preset has `match` regexes; the preset matching the longest span of the GLB material
name wins; an exact name match wins outright. Every assignment and every unmatched material is reported in the result.

## Quality
| preset | resolution | sampling |
|---|---|---|
| preview | 1/3 | 3 spp, depth 3 (composition check) |
| draft | 1/2 | 6 spp adaptive, depth 4 |
| standard | full | 16 spp adaptive, depth 6 |
| final | full | 96 spp adaptive, depth 10, OIDN denoiser when available (integrate -> OIDN -> post) |

Threads default to 2 (`SETPIECE_THREADS`). Glass raises the path depth automatically.

## Result object
```jsonc
{"ok": true, "image": "/abs/out/m16_hero.png", "size": [900, 600], "shot": "hero", "stage": "seamless_grey",
 "lighting": "product_dark", "quality": "draft", "core_scene": "/abs/out/m16_hero.png.core.json",
 "seconds": {"resolve": 0.4, "prepass": 0.3, "render": 5.1, "qa": 0.6, "total": 6.5},
 "camera": {"azimuth": 35, "elevation": 18, "focal_mm": 85, "distance": 2.9, "pos": [..], "target": [..],
            "dof": {"mode": "natural", "fstop": 16, "focus_dist": 2.8, "max_subject_blur_px": 2.4},
            "framed_bounds_ndc": [-0.8, 0.8, -0.41, 0.41], "fit": "silhouette"},
 "subject": {"center": [..], "size": [..], "radius": 0.52, "floor_z": 0.0, "files": [..]},
 "materials": {"assigned": {"walnut": "walnut_oiled (auto match:walnut)"}, "unmatched": ["pins"], "library_size": 240},
 "qa": {"ok": true, "score": 86, "issues": [{"code": "...", "severity": "warn", "message": "...", "fix": {..}}], "rounds": 1, "fixes": [..]},
 "warnings": [{"code": "unknown_rig", "message": "...", "did_you_mean": ["..."], "valid": ["..."]}]}
```
Error: `{"ok": false, "error": {"code": "unknown_shot", "message": "unknown shot 'heroo'; did you mean 'hero'?", "key": "heroo", "did_you_mean": ["hero"], "valid": [...]}}`.

Files written next to the image: `<output>.core.json` (the resolved low-level scene, re-renderable with
`build/setpiece_core render`), `<output>.stats.json`, `<output>.result.json`; with `keep_aovs`: `<output minus .png>.<aov>.npy`.

## QA loop
After each render `setpiece.qa.analyze(resolved_scene, prefix, stats, intent)` inspects the AOVs; fixable issues are applied
by `setpiece.autofix.apply` and the scene is re-rendered (post-only when just the grade changed), at most 3 rounds.
`intent` = `{"view" (resolved numeric azimuth/elevation), "must_see", "focus_on", "fill", "shot", "stage", "section", "explode"}`.
Two guards sit between QA and autofix: an exposure fix may not exceed 2.5x the display-space ratio between the measured
exposure key and its target (warning `qa_fix_clamped`), and if a fix round lowers the QA score the best-scoring round is
restored (warning `autofix_reverted`). Default round budget: preview 1, draft 2, standard / final 3.
`"qa": false` skips QA; `"qa": {"rounds": 1}` limits autofix re-renders (0..3); `"qa": {"autofix": false}` reports only.
Each fix round costs one re-render (post-only when the denoised beauty is available), so use `{"rounds": 0}` while iterating.

## Performance notes
- `setpiece_core info` results are cached on disk per (path, mtime, size) under `/tmp/setpiece_cache_<uid>` (`SETPIECE_CACHE`, `SETPIECE_NO_CACHE=1`).
- The silhouette pre-pass costs one scene load + BVH build (0.3 s for 60k triangles, several seconds for multi-million
  triangle sculpts); skip it with `"view": {"prepass": false}` or `SETPIECE_NO_PREPASS=1` (framing then uses per-node bounding boxes).
- `SETPIECE_CORE` selects another core binary; `SETPIECE_THREADS` the thread count (default: every available core); `SETPIECE_DEBUG=1` prints tracebacks.

## Further keys and behaviour
- Result: `status` (`ok` | `ok_with_warnings` | `qa_errors` | `unchecked`) and `next` (one sentence) are the verdict; every
  QA issue carries QA's `hint` and an `apply` string in scene-key / command terms.
- New scene key `"hide": [node regexes]`; `"lighting": {"rig": ..., "add": [core lights]}`; `"quality": {"denoise": "auto|oidn|builtin|none"}` (auto = Open Image Denoise when installed).
- `setpiece render|quick --dry-run` (resolve and validate only), `setpiece regrade image.png [--exposure EV] [--look name]
  [--set key=value] [--apply-qa] [-o out.png]` (post-only; needs `"keep_aovs": true`), `--set` with list indices
  (`effects.0.density=0.6`).
- QA policy (`intent.policy`): no re-trace at preview, at most one at draft. Standard and final settle framing, focus,
  exposure and lighting on a small scout render first, so the full-size trace normally runs once; after it only an
  error may trigger one more trace, and noise is reported with the sample count to ask for;
  tinted rigs / graded looks / hot effects are not colour casts; particle effects are not fireflies; transparent
  stages are not under-exposed; haze is not over-exposure; a revert restores the saved PNG.
- Section shots keep the stage (stage materials get `no_clip`); `explode: "auto"` reads `prefix_offsets_mm` and
  `offset_y_mm` + `axis` + `hosts` manifest hints.
- Errors: `misplaced_scene_key` (with a paste-able `fix`), typed `bad_value` errors with `key` / `got`, near-miss rig /
  look / environment / effect names corrected with `name_corrected`.
See `SKILL.md`, `docs/TUTORIAL.md`, `docs/COOKBOOK.md`, `docs/TROUBLESHOOTING.md`.
