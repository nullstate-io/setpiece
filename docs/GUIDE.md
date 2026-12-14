# The Setpiece guide

Setpiece turns a 3D model into a finished studio picture from one short scene file. It runs on a CPU, needs no
display and no GPU, and reports in JSON whether the picture it made is usable. It was built for AI agents to drive, and
it works just as well from a shell.

This guide goes from install to finished image. For a compact reference written for AI callers, load
[`SKILL.md`](../SKILL.md). Everything in this guide can also be printed by the tool itself with
`python3 -m setpiece spec <topic>`.

Contents: [Install](#1-install) · [First render](#2-first-render) · [The scene file](#3-the-scene-file) ·
[Camera](#4-camera-shots-and-views) · [Stages and sets](#5-stages-and-sets) · [Lighting](#6-lighting-and-environments) ·
[Materials](#7-materials) · [Assemblies](#8-assemblies-explode-section-hide) · [Effects](#9-effects) ·
[Quality and speed](#10-quality-speed-and-denoising) · [QA](#11-reading-the-result-and-the-qa-report) ·
[Grading and output](#12-grading-sheets-and-turntables) · [AI agents and MCP](#13-driving-it-from-an-ai-agent) ·
[Your own models](#14-bringing-your-own-models) · [Limits](#15-what-it-does-not-do)

![An original rangefinder camera, cut open by the section shot](images/camera_section.jpg)

## 1. Install

You need Linux on x86-64, a C compiler (`gcc` or `clang`), `make` and Python 3.9 or newer.

```sh
git clone --depth 1 https://github.com/nullstate-io/setpiece.git
cd setpiece
./install.sh
```

The installer builds one C binary (`build/setpiece_core`, about 15 seconds), installs the Python packages it needs,
and finishes with a self-check. Run the self-check again at any time:

```sh
python3 -m setpiece doctor
```

What gets installed:

| package | needed for |
|---|---|
| `numpy`, `Pillow` | required |
| `opencv-python-headless` | the QA pass that checks every render |
| `oidn` | Intel Open Image Denoise, the default denoiser from draft quality up |
| `pyyaml` | YAML scene files |
| `trimesh` | the built 3D sets |
| `ffmpeg` (a program, not installed for you) | turntable videos |

Each of these is optional: without one, the feature it serves is switched off and `doctor` says so. Set
`SETPIECE_OPTIONAL=0` or `SETPIECE_OIDN=0` to skip them, `SETPIECE_VENV=.venv` to install into a virtual environment.
More in [`INSTALL.md`](INSTALL.md).

`--depth 1` fetches the `main` branch only (about 30 MB). Two of the showcase models are too large for it and live on
the `models` branch. Fetch them when you want to render the marble busts:

```sh
sh scripts/fetch_models.sh
```

## 2. First render

```sh
python3 -m setpiece quick models/samples/m1911.glb --out out/first.png
```

`quick` needs nothing but a model. It picks the hero shot, a grey paper sweep, a product lighting rig and materials
matched by name, renders a draft and prints one JSON object:

```json
{"ok": true, "status": "ok", "next": "looks right: re-render with \"quality\": \"standard\" or \"final\" for the keeper",
 "image": "/path/to/out/first.png", "size": [900, 600],
 "seconds": {"render": 4.0, "denoise": 0.6, "total": 5.1},
 "qa": {"ok": true, "score": 77, "issues": []}}
```

Three things to know about the result:

- **Read `status`, not `ok`.** `ok` only says a file was written. `status` is the verdict: `ok`, `ok_with_warnings`,
  `qa_errors` or `unchecked`.
- **`next` is one sentence** telling you what to do.
- Progress messages go to stderr. Stdout is always exactly one JSON object, so it can be piped.

Useful variations:

```sh
python3 -m setpiece quick models/m16/m16.glb --shot catalog_profile --out out/m16_profile.png
python3 -m setpiece quick models/samples/cat.glb --stage seamless_black --lighting dramatic_rim --out out/cat.png
python3 -m setpiece quick models/samples/m1911.glb --dry-run
```

`--dry-run` resolves and validates everything in under a second without rendering. Use it before every long render.

## 3. The scene file

Anything beyond a quick look goes in a scene file: JSON (comments allowed) or YAML. Only `subject` is required.

```json
{
  "subject": "models/samples/m1911.glb",
  "shot": "hero",
  "view": {"azimuth": 35, "elevation": 14, "fill": 0.8},
  "stage": "bench_dark",
  "lighting": {"rig": "product_dark", "intensity": 1.1},
  "materials": {"parkerized.*": "parkerized_worn", "walnut": "walnut_oiled"},
  "look": "product_dark",
  "quality": "draft",
  "size": [1800, 1200],
  "output": "out/pistol.png"
}
```

Save it, or start from one of the files in `examples/`:

```sh
python3 -m setpiece render examples/ux_pistol_bench_lowkey.json
python3 -m setpiece render examples/ux_pistol_bench_lowkey.json --quality standard --out out/keeper.png
python3 -m setpiece render examples/ux_pistol_bench_lowkey.json --set shot=macro --set view.look_at=trigger
```

`--set key=value` changes one key from the command line, so one scene file serves many variations.

Conventions: metres, Z is up, the subject's front faces −Y. Camera azimuth 0 looks at the front, 90 looks at the +X
side. The same scene with the same `seed` gives the same image.

A misspelt name is not a silent failure. Near misses are corrected with a warning, anything else is rejected with the
list of valid names:

```json
{"ok": false, "error": {"code": "unknown_scene_key", "message": "unknown scene key 'shott'; did you mean 'shot'? ...", "key": "shott", "did_you_mean": ["shot"]}}
```

The full schema: `python3 -m setpiece spec scene`, or [`SCENE_SPEC.md`](SCENE_SPEC.md).

## 4. Camera: shots and views

A **shot** is a camera preset with a matching default stage, rig and look. There are 18:

| shot | use it for |
|---|---|
| `hero` | the main product picture, three-quarter front |
| `three_quarter`, `rear_three_quarter` | plain three-quarter views |
| `catalog_profile` | flat side view on white, for catalogues |
| `front`, `back`, `side`, `top_down` | orthogonal views |
| `low_angle`, `high_angle` | dramatic or descriptive angles |
| `bench_flatlay` | the subject laid flat on a bench, seen from above |
| `macro` | a close-up of one part (`view.look_at`) |
| `detail_grid` | one sheet with a macro crop per part (`view.targets`) |
| `exploded` | the parts pulled apart |
| `section` | the subject cut open, with capped cut faces |
| `portrait` | busts and figures, vertical frame |
| `glamour_glass` | glass and lenses on a black gloss floor |
| `turntable` | the start frame of a spin |

Framing is solved from the subject's silhouette, not its bounding box: `"fill": 0.8` means the subject spans 80 % of
the frame. Override any part of a shot with `view`:

```json
{"subject": "models/m16/m16.glb", "shot": "hero",
 "view": {"azimuth": 40, "elevation": 10, "fill": 0.9, "focal_mm": 150, "dof": "deep"}}
```

The keys you will use most: `azimuth` (degrees, or a name such as `front`, `broadside`, `end`), `elevation`, `fill`,
`zoom`, `focal_mm`, `dof` (`deep`, `natural`, `shallow`) or an explicit `fstop`, `focus_on` and `look_at` (a part name
pattern or a point), and `offset` to leave copy space beside the subject.

## 5. Stages and sets

A **stage** is the floor and backdrop. There are 23: twelve seamless paper colours (`seamless_grey`,
`seamless_white`, `seamless_black`, `seamless_charcoal` and others), `bench_dark`, `concrete_floor`, `wood_table`,
`marble_table`, `plinth_museum`, `mirror_floor`, `gloss_black`, `infinite_white`, `gradient_backdrop`, `transparent`
(an image with an alpha channel) and `none`.

```json
{"subject": "models/samples/cat.glb", "stage": {"name": "seamless_teal"}, "shot": "three_quarter"}
```

A **set** is a complete built 3D environment with its own practical lights. It replaces the stage. There are 11:
`museum_gallery`, `museum_vitrine`, `workshop_bench`, `armory_rack`, `photo_studio`, `desk_scene`, `concrete_loft`,
`outdoor_ground`, `pedestal_spotlight`, `shelf_display` and `marble_hall`.

```json
{"subject": "models/samples/bust.glb", "set": "museum_gallery", "shot": "portrait", "quality": "draft"}
```

![A marble bust in the museum gallery set, with haze and a light shaft](images/bust_gallery.jpg)

`python3 -m setpiece spec stages` and `spec sets` list the options of each.

## 6. Lighting and environments

A **rig** is a set of lights placed relative to the camera and scaled to the subject, so it works for a watch and for
a car without changes. There are 30. The ones to reach for first:

| rig | character |
|---|---|
| `product_dark` | soft key and strong rims; the default for hero shots |
| `product_white`, `catalog_even`, `light_tent` | bright, even, shadow-light |
| `softbox_key`, `three_point` | classic studio |
| `rembrandt`, `butterfly`, `clamshell`, `split` | portrait patterns |
| `dramatic_rim`, `rim_only`, `strip_pair` | low key, edges only |
| `glass_strips` | long strip reflections for glass and polished metal |
| `window_light`, `window_blinds`, `golden_hour`, `noon_sun`, `moonlight`, `overcast_outdoor` | natural light |
| `bench_tungsten`, `museum_spot`, `gallery_wash` | location looks |
| `tech_neon` | magenta and cyan |

```json
{"subject": "models/samples/m1911.glb", "lighting": {"rig": "softbox_key", "intensity": 1.2, "key_side": "right", "rim": 1.5}}
```

Every rig takes `intensity`, `key_side`, `warmth`, `contrast`, `rim`, `env_strength` and `add` (extra lights on top of
the rig). A list of raw lights in place of a rig name gives full manual control; see [`LIGHTING.md`](LIGHTING.md).

An **environment** is what surrounds the scene and shows in reflections: 25 presets, from studio panel layouts
(`studio_two_strips`, `studio_tent`, `studio_black`) to skies (`sky_noon`, `overcast`, `golden_hour`, `sunset`,
`night_moon`) and rooms (`room_window`, `museum_gallery`, `workshop`). They are procedural, so there are no image
files to download.

```json
{"subject": "models/samples/car.glb", "stage": "mirror_floor", "environment": "sunset", "lighting": "golden_hour"}
```

## 7. Materials

Setpiece has 316 material presets built from 98 procedural layers: metals and their finishes, wood, stone with
subsurface scattering, leather, plastics, optical glass with coatings, displays, and wear such as edge highlights,
scratches, dust and patina. Nothing is a bitmap, so a material stays sharp at any distance.

**Materials are assigned by name.** If the model's material is called `walnut_grip` or `parkerized_frame`, the
matching preset is applied automatically. See what a model will get:

```sh
python3 -m setpiece info models/samples/m1911.glb
python3 -m setpiece materials brass
```

Add rules for what the names do not cover. A rule's key is a pattern matched against the model's material names; with
the prefix `node:` it matches part names instead; `"*"` matches everything.

```json
{"subject": "models/samples/m1911.glb",
 "materials": {
   "parkerized.*": "parkerized_worn",
   "walnut": "walnut_oiled",
   "node:^trigger$": "steel_polished",
   "hammer": {"preset": "steel_blued", "override": {"roughness": 0.25}}
 }}
```

When materials are left without a preset, the result carries a warning with a ready-to-paste rule set under
`warnings[].fix`. `python3 -m setpiece spec materials` lists every preset by family, and `spec procs` documents the
layers for writing your own.

![An M16A1 display model, with worn anodised and parkerized finishes](images/m16_hero.jpg)

## 8. Assemblies: explode, section, hide

A model made of named parts can be taken apart.

```json
{"subject": "models/m16/m16.glb", "shot": "exploded"}
```

`"explode": "auto"` uses the hints in the model's manifest when there is one, and a radial spread otherwise. Give
explicit offsets in metres per part pattern for full control:

```json
{"subject": "models/samples/m1911.glb", "shot": "three_quarter",
 "explode": {"auto": false, "groups": {"^slide": [0, 0, 0.05], "^barrel": [0.06, 0, 0.02]}}}
```

![The M16A1 model exploded into its 100 parts](images/m16_exploded.jpg)

A **section** cuts the subject with a plane and caps the cut solids, so the inside reads as solid material:

```json
{"subject": "models/camera_lens/camera_lens.glb", "shot": "section", "section": "x"}
```

Hide parts by name, and combine several models in one scene:

```json
{"subject": ["models/camera_body/camera_body.glb", "models/camera_lens/camera_lens.glb"],
 "hide": ["^hood_"], "shot": "hero", "stage": "gloss_black", "lighting": "glass_strips"}
```

Models listed together keep their relative positions, so parts modelled in one coordinate system stay assembled.

## 9. Effects

There are 36 effects, scaled to the subject. Any number can be combined.

- **Atmosphere** (15): `haze`, `fog`, `ground_mist`, `god_rays`, `smoke_plume`, `smoke_wisps`, `steam`,
  `dust_cloud`, `gun_smoke`, `cloud`, `fire`, `embers_glow`, `dry_ice`, `underwater`, `atmosphere_depth`.
- **Particles** (21): `dust_motes`, `dust_settled`, `sparks`, `grinder_sparks`, `welding_sparks`, `embers`, `rain`,
  `drizzle`, `droplets`, `bubbles`, `snow`, `confetti`, `petals`, `leaves`, `debris`, `chips`, `sand_grains`,
  `scatter`, `bokeh_lights`, `fireflies`, `smoke_puffs`.

```json
{"subject": "models/samples/m1911.glb", "stage": "seamless_charcoal", "lighting": "product_dark",
 "effects": [{"type": "haze", "density": 0.5}, {"type": "sparks"}, {"type": "dust_motes"}]}
```

Things that make effects work:

- Smoke, haze and light shafts need a **dark background and light from the side or behind**. Lit from the camera
  against grey paper they almost vanish.
- `god_rays` needs a strong directional light: a spot or a sun.
- Effects that stand above or beside the subject (`smoke_plume`, `steam`, `fire`, `dust_cloud`) widen the default
  view so that they are in frame. Set `view.fill` or the effect's `source` position to place them yourself.
- Atmosphere is the most expensive thing you can add: haze roughly doubles the render time, dense smoke costs more.

`python3 -m setpiece spec effects <name>` prints the options of one effect.

## 10. Quality, speed and denoising

| quality | what it is | typical time on 2 cores |
|---|---|---|
| `preview` | a third of the size, 3 samples | under 1 s |
| `draft` | half the size, 6 samples | 5 to 15 s |
| `standard` | full size, 16 adaptive samples | 35 s to 2 min |
| `final` | full size, 96 adaptive samples | several minutes |

Times are for a 1800×1200 `size`; see [`BENCHMARKS.md`](BENCHMARKS.md) for measurements. The work that pays:

1. `--dry-run` first. It catches every wrong name, key and path in under a second.
2. Compose at `preview`, judge light and materials at `draft`.
3. Fix exposure and colour without re-rendering (see section 12).
4. Render the keeper once at `standard` or `final`.

**Denoising.** With the `oidn` package installed, Intel Open Image Denoise cleans every render from draft quality up;
it adds about half a second to a draft and three seconds to a full-size image. Without it a built-in filter is used,
which leaves blotches on plain backdrops at low sample counts. Choose explicitly with
`"quality": {"preset": "draft", "denoise": "builtin"}` (`auto`, `oidn`, `builtin` or `none`).

**A time budget instead of a sample count.** `--time-limit 20` returns the best image that can be traced in 20
seconds. The frame is refined in whole passes, so the noise is even wherever it stops.

```sh
python3 -m setpiece render examples/01_minimal_hero.json --quality standard --time-limit 20
```

Any single number can be overridden: `"quality": {"preset": "standard", "spp": 48, "max_depth": 8}`. Threads default
to 2; set `SETPIECE_THREADS` to the number of cores you have.

## 11. Reading the result and the QA report

Every render is measured before it is handed back: exposure and clipping, whether the subject is in frame and in
focus, whether it separates from the background, noise, black glass, parts sunk into the floor. This exists because
an AI caller cannot look at the picture, and it is just as useful for unattended batch jobs.

```json
"qa": {"ok": true, "score": 91, "rounds": 1,
       "fixes": [{"round": 1, "rerender": "full", "issues": ["FOCUS_SHALLOW"], "stage": "scout"}],
       "issues": [{"code": "EXPOSURE_UNDER", "severity": "warn",
                   "message": "under-exposed: exposure key 0.20 vs target 0.46 ... [not auto-fixed: the subject is clearly visible ...]",
                   "apply": "post-only: `setpiece regrade IMAGE.png --exposure +0.90` ..."}]}
```

- Each issue has a stable `code`, a `severity` (`error`, `warn`, `info`), a `message`, and an `apply` string saying
  which scene key or command fixes it.
- **Defects are fixed for you; choices are not.** A blown-out subject, a subject lost in darkness, a missed focus or
  a cut-off frame is corrected automatically, and the fix is listed under `fixes`. An image that is merely brighter or
  darker than the usual target, with nothing clipped and the subject clearly visible, is reported and left alone,
  because that is what a low-key rig or a white studio is supposed to look like.
- At `standard` and `final`, problems are found on a small **scout render** first (a few percent of the cost), so the
  expensive full-size trace normally runs exactly once.
- `"qa": {"autofix": false}` reports without changing anything. `"qa": false` skips the check.

Exit codes: 0 success, 1 render failed, 2 the scene was rejected, 3 rendered but QA errors remain. The issue codes
and what they measure are in [`QA.md`](QA.md).

## 12. Grading, sheets and turntables

A **look** is a tone curve and grade: 22 presets including `neutral`, `product_clean`, `product_dark`, `filmic_warm`,
`filmic_cool`, `museum`, `noir`, `bleach_bypass`, `golden_hour`, `night_blue`, `tech_teal_orange`, `catalog_white`
and `vintage_lens`. The tone mappers are AgX (default), ACES, filmic, Reinhard and Khronos neutral.

```json
{"subject": "models/samples/cat.glb", "look": {"name": "filmic_warm", "exposure": 0.3, "vignette": 0.25}}
```

**Change the grade without re-rendering.** Render once with `"keep_aovs": true`, then:

```sh
python3 -m setpiece regrade out/pistol.png --exposure +0.5
python3 -m setpiece regrade out/pistol.png --look noir -o out/pistol_noir.png
python3 -m setpiece regrade out/pistol.png --apply-qa
```

Each takes well under a second. Other output tools:

```sh
python3 -m setpiece sheet out/a.png out/b.png out/c.png -o out/sheet.png
python3 -m setpiece turntable examples/08_turntable.json --frames 48 --fps 24 -o out/turn.mp4
python3 -m setpiece check out/pistol.png
```

`sheet` makes a labelled contact sheet for comparing variants in one image, `turntable` renders a spin (it needs
`ffmpeg` for video), and `check` re-runs QA on a finished render.

## 13. Driving it from an AI agent

Setpiece is designed for a caller that cannot see. Three things make that work:

- [`SKILL.md`](../SKILL.md) is the one file an agent needs to load: how to choose a shot, stage, rig and materials
  for a subject, how to read results, and the pitfalls.
- `python3 -m setpiece spec <topic>` prints the live documentation, assembled from the same tables the renderer
  uses, so it cannot go stale. Add `--json` for machine-readable output.
- The result JSON carries the verdict, the measured problems and the fix for each one.

**MCP.** The same operations are available as tools over the Model Context Protocol. Point your client at the server:

```json
{
  "mcpServers": {
    "setpiece": {
      "command": "python3",
      "args": ["-m", "setpiece.mcp_server"],
      "env": {"PYTHONPATH": "/absolute/path/to/setpiece", "SETPIECE_OUT": "/absolute/path/to/output", "SETPIECE_THREADS": "4"}
    }
  }
}
```

The ten tools cover rendering, quick renders, re-grading, checking, model info, material search, preset lists,
contact sheets, turntables and the documentation. Details in [`MCP.md`](MCP.md).

## 14. Bringing your own models

Setpiece renders binary glTF (`.glb`). To get the most from it:

- **Scale in metres.** A 20 cm object should measure 0.2 in the file. Lighting, depth of field and effects are all
  scaled to the subject's real size.
- **Name the materials after what they are**: `walnut`, `brass_polished`, `leather_black`, `glass_clear`. That is all
  automatic assignment needs.
- **Keep parts as separate named nodes** if you want exploded views, hiding, part close-ups or per-part materials.
- **Closed solids** give correct sections, glass and wear. Glass elements must be closed volumes with real
  thickness.
- glTF is Y-up; Setpiece converts to Z-up on load.

A `manifest.json` next to the model can carry explode hints and part groups. The showcase models in `models/` each
have one, together with the Python script that generated the model; [`MODELING_BRIEF.md`](MODELING_BRIEF.md) has the
conventions.

## 15. What it does not do

- **It is not a modeller.** It renders models; it does not make them. The showcase models were generated by
  scripts, and two sculpting helpers used for the busts ship in `setpiece/sculpt.py` and `setpiece/meshsculpt.py`.
- **No image textures on models yet.** Materials are procedural. A model's own base-colour textures are not read;
  its material names and constant colours are.
- **No GPU.** It is a CPU path tracer. A full-size standard render takes 35 seconds to 2 minutes on two cores; it
  scales with cores.
- **Stills and turntables only.** There is no animation system beyond spinning the subject.
- **Linux x86-64** is the tested platform. macOS and ARM64 should build but are untested.

Weak spots that are known and not yet fixed are listed in [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md), and the result of
exercising every feature is in [`FEATURE_AUDIT.md`](FEATURE_AUDIT.md). When something goes wrong, start with
[`TROUBLESHOOTING.md`](TROUBLESHOOTING.md).
