# Setpiece troubleshooting: symptom -> cause -> fix

Commands are run from the repo root. First aid for anything: `python3 -m setpiece doctor`, then the
same command with `--dry-run`.

## Reading the result

| symptom | cause | fix |
|---|---|---|
| `"ok": true` but the image is wrong / exit code 3 | `ok` only means a file was written | read `status` (`ok`, `ok_with_warnings`, `qa_errors`, `unchecked`) and `next` |
| `status: unchecked` | QA was skipped (`--no-qa`, `"qa": false`) | look at the image, or `python3 -m setpiece check out/x.png` |
| stdout is not JSON | you ran `setpiece spec` (text by design) or captured stderr too | parse stdout only; `setpiece spec <topic> --json` for JSON |
| a QA `fix` object mentions `scale_light`, `set_camera`, `exposure_ev` | those are core-level actions for the autofixer | read the issue's `apply` string: it names the scene key or command |
| QA lists `VISIBILITY_PART_HIDDEN` | far-side / internal parts have no visible pixel | normal (severity info); use `view.look_at` or another azimuth if a part matters |

## Scene errors (exit code 2, nothing rendered)

| error code | typical mistake | fix |
|---|---|---|
| `misplaced_scene_key` | `"azimuth": 90` at the top level | paste `error.fix`: `{"view": {"azimuth": 90}}`. View keys go in `view`, post keys in `post`/`look`, spp in `quality` |
| `unknown_scene_key` | `camera`, `background`, `lights`, `samples` | use the key named in the message (`view`, `stage`, `lighting`, `quality.spp`); `setpiece spec scene` |
| `unknown_shot`, `unknown_stage`, `unknown_quality`, `unknown_view_key`, `unknown_stage_option`, `unknown_post_key` | typo | take `error.did_you_mean[0]`; `error.valid` lists every name |
| `unknown_material` | preset typo (`parkerised_worn`) | `did_you_mean`; search with `python3 -m setpiece materials <word>` |
| `unknown_effect` | effect name not close to any known one | `python3 -m setpiece spec effects` |
| `model_not_found` | wrong path or bare name | absolute path, a path relative to the scene file, or a name from `error.available` |
| `bad_value` on `view.elevation`, `view.fill`, `size` | out of range or wrong type | the message states the range; elevation -89..90, fill 0.05..1.5, size >= 16 px |
| `bad_value` with `key` and `got` | wrong JSON type (`"intensity": "bright"`, `"stage": []`, `"scale": 0`) | `error.key` names the field, the message the expected shape |
| `bad_scene_file` | JSON syntax | `//` comments and trailing commas are allowed; check near the reported position |
| `bad_set` | `--set` without `=` or a bad list index | `--set view.azimuth=60`, `--set effects.0.density=0.6`, `--set 'size=[900,600]'` |
| `aovs_missing` (regrade) | the render was made without `keep_aovs` | render once with `"keep_aovs": true`, then `setpiece regrade` is instant |

## Warnings that mean "I rendered something other than what you wrote"

| warning code | meaning | fix |
|---|---|---|
| `name_corrected` | a rig / look / environment / effect name was a near-miss and was corrected | write the corrected name (`fix`) |
| `unknown_rig`, `unknown_look`, `unknown_environment` | no close match: `three_point` / `neutral` / `soft_studio` was used | choose from `valid` |
| `material_rule_unused` | a `materials` regex matched no GLB material (or `node:` regex no node) | names are in `valid`; `python3 -m setpiece info model.glb` shows materials and nodes |
| `materials_unmatched` | GLB materials without a preset keep their GLB values | paste `fix.materials` (a regex rule with a guessed preset) and adjust |
| `numbers_as_strings` | `"azimuth": "90"` was converted | remove the quotes |
| `angle_looks_like_radians` | `1.5708` was read as 1.57 degrees | use degrees (`fix` has the value) |
| `effect_option_ignored` | an effect option name is wrong | `python3 -m setpiece spec effects <name>` lists options and common options |
| `qa_fix_clamped`, `autofix_reverted` | autofix was limited or undone because it made the image worse | the kept image is the best round; apply `qa.issues[].apply` by hand |
| `explode_no_match` | an `explode.groups` regex matched no node in any subject | node names: `setpiece info model.glb --all` |
| `set_camera_outside_safe_zone` | the camera would see past the edge of a 3D set | stay inside the azimuth / elevation range printed by `setpiece spec sets <name>` |

## The image looks wrong

| symptom | cause | fix |
|---|---|---|
| too dark / too bright | lights vs exposure | `EXPOSURE_UNDER/BLOWN`: `python3 -m setpiece regrade out/x.png --apply-qa` (needs `keep_aovs`), or `post.exposure`, or `lighting.intensity` |
| dark subject vanishes into a dark background (`SEPARATION_LOW`) | no rim light / same tone | `lighting: product_dark`, `rim_only`, `dramatic_rim`; or a lighter stage; on low-key stages this is a warning to judge, not an error |
| washed-out, milky image with `haze` / `god_rays` / `fog` | the volume veils the subject | lower the effect `density` (0.3-0.7); QA reports `EXPOSURE_BLOWN` as a warning and does not darken it |
| no visible light shaft | haze needs a hard, partly occluded beam | `lighting: window_blinds` or `museum_spot`, black stage, `god_rays` density 0.5-1; see `examples/ux_pistol_light_shaft.json` |
| sparks / embers look like square blocks | built-in denoiser on thin emissive streaks at low spp (core fix in progress) | `"quality": {"preset": "draft", "denoise": "none", "spp": 24}` or `"denoise": "oidn"` |
| leather grain, engravings, lens coatings smeared at draft | built-in denoiser at 6 spp | `"quality": {"preset": "draft", "denoise": "oidn"}`, or a 1:1 crop with `--set view.zoom=3` |
| black anodized parts are black holes | preset F0 was too low | fixed in the presets (18:14); an override of `base` now also reaches the finish layer |
| `{"preset": ..., "override": {"base": ...}}` changes nothing | the finish layer set its own colour | fixed: overrides of base / roughness / metallic are pushed into the layer; update and re-render |
| chrome looks black | nothing to reflect | `lighting: light_tent` or `strip_pair`, stage `infinite_white` or `gloss_black`; avoid bare black studios |
| glass is black (`GLASS_BLACK`) | path depth too low, or a truly black cavity behind a window | `"quality": {"preset": "standard", "max_depth": 12}`; ignore for windows in front of dark cavities |
| section view shows a silhouette | caps took the material of the cut solid | fixed: caps are a light neutral matte by default; `"section": {"cap": "<preset>"}` picks another, `"cap": false` restores the old behaviour; glass keeps its own material |
| the automatic section cuts the wrong way | `"section": "auto"` picked the plane | `result.section` has `normal` and `point`; set `"section": {"axis": "x", "offset": 0.004}` |
| section view has no floor | old behaviour | fixed: the stage is kept (`no_clip` stage materials) |
| exploded parts fly sideways | model manifest hints not understood | fixed for `prefix_offsets_mm` / `offset_y_mm`; otherwise give `explode.groups` |
| `debris`, `sand_grains`, settled snow invisible | effect ground was below the floor | fixed: `ground_z` follows the scene floor; or pass `"ground_z": 0` |
| `bokeh_lights` invisible | they sit behind the seamless sweep | stage `gloss_black` or `none`, or a smaller `distance` |
| transparent PNG has no shadow | default transparent stage has no floor | `"stage": {"name": "transparent", "shadow": true}` |
| cut-out looks brighter than the white-background version | old QA lifted exposure against the "black" background | fixed: no exposure lift on transparent stages |
| warm rig turned blue / sparks turned white | old QA neutralised intended colour | fixed: tinted rigs, graded looks and hot effects are marked as intended |
| a part should not be in the picture (lens hood, sling) | no per-node hide in older builds | `"hide": ["^hood_", "^sling_"]` (node regexes): not rendered, ignored for framing and floor contact |
| the rig is right but one more light is needed | `lighting` was either a rig or a full list | `"lighting": {"rig": "softbox_key", "add": [{"type": "spot", "pos": [...], "target": [...], "cone": 25, "power": 20}]}` |
| a 3D set shows only the table top | default `fill` frames the subject | `"view": {"fill": 0.4}`; suggested shots are in `setpiece spec sets <name>` |
| env light comes from the wrong side in a raw `environment` dict | env azimuth is CCW from +X, camera azimuth 0 is at -Y | env_az = camera_az - 90 (+180 for behind the subject); named environments rotate with the camera |
| time-limited render is clean at the top, noisy at the bottom | old core: `time_limit` was not progressive | fixed (core 19:03): whole-frame passes, even noise; `--time-limit N` / `"time_limit": N` gives the best image in N seconds |
| the machine is loaded and renders take unpredictably long | spp-driven quality | `--time-limit 20`: the trace stops on time; QA then only re-grades, never re-traces |

## It is slow

| symptom | cause | fix |
|---|---|---|
| draft takes minutes | default size 1800x1200 (draft 900x600), or volumes | `"size": [1000, 667]` while iterating; see the timing table in `SKILL.md` |
| two renders for one request | one QA re-trace is allowed at draft; standard / final run a small scout render first and re-trace the full image only for an error | `"qa": {"autofix": false}` to report only; preview never re-traces |
| changing exposure or look re-renders | you edited the scene | `"keep_aovs": true` once, then `setpiece regrade` (under a second: the denoised image is cached as `<prefix>.beauty_dn.npy`) |
| many `.npy` files next to the PNG | `keep_aovs` was on (or an old build left `backface.npy`) | they are needed by `regrade`; delete when done. Without `keep_aovs` only three small `.json` files remain |

## Still stuck

`SETPIECE_DEBUG=1 python3 -m setpiece ...` prints a traceback. `result.core_scene` is the resolved low-level scene: render it
directly with `build/setpiece_core render <file>` to separate front-end problems from core problems. Known problems are listed in
`docs/KNOWN_ISSUES.md`; please open an issue for anything that is not there.
