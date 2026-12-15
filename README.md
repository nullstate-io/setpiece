# Setpiece

**Studio renders of 3D models from one scene file. No Blender, no GPU, no display.**

Setpiece is a headless CPU path tracer that frames, lights and dresses a model for you, then checks its own picture
and tells you, in JSON, whether it is usable. It was built for AI agents, which cannot look at what they render, and
it is just as handy from a shell or a build script.

![An original rangefinder camera rendered with Setpiece](docs/images/camera_hero.jpg)

```sh
python3 -m setpiece quick models/m16/m16.glb --out out/m16.png
```
```json
{"ok": true, "status": "ok", "next": "looks right: re-render with \"quality\": \"standard\" or \"final\" for the keeper",
 "image": "/abs/out/m16.png", "size": [900, 600], "qa": {"ok": true, "score": 97, "issues": []}}
```

## Examples of the finished product

Every picture here was rendered by Setpiece on two CPU cores, from the example models and scene files in this
repository. The file under each picture is the scene that made it: `python3 -m setpiece render <that file>`.

| | |
|---|---|
| ![Section through the lens and body](docs/images/camera_section.jpg) | ![Top plate and rear display](docs/images/camera_top_plate.jpg) |
| A cut through nine glass elements, the shutter and the sensor<br>[`scenes/camera/section.json`](scenes/camera/section.json) | Engraved dials, knurling and a lit display<br>[`scenes/camera/top_plate.json`](scenes/camera/top_plate.json) |
| ![M16A1 display model](docs/images/m16_hero.jpg) | ![The M16A1 display model exploded into 100 parts](docs/images/m16_exploded.jpg) |
| Low-key hero shot on a gloss floor<br>[`scenes/m16/hero.json`](scenes/m16/hero.json) | The same model as 100 separate parts<br>[`scenes/m16/exploded.json`](scenes/m16/exploded.json) |

| | | |
|---|---|---|
| ![Marble bust](docs/images/bust_hero.jpg) | ![Marble bust, close](docs/images/bust_face.jpg) | ![Marble bust in the museum gallery set](docs/images/bust_gallery.jpg) |
| Marble with subsurface scattering<br>[`scenes/bust/hero.json`](scenes/bust/hero.json) | Tool marks and veins up close<br>[`scenes/bust/face_closeup.json`](scenes/bust/face_closeup.json) | A built set with haze and a light shaft<br>[`scenes/bust/gallery.json`](scenes/bust/gallery.json) |

The picture at the top is [`scenes/camera/hero.json`](scenes/camera/hero.json). More in the
[gallery](docs/GALLERY.md); the models are described in [`models/`](models/README.md).

## Quick start

Linux x86-64 or macOS on Apple silicon, a C compiler, `make` and Python 3.9 or newer.

```sh
git clone --depth 1 https://github.com/nullstate-io/setpiece.git
cd setpiece
./install.sh                                                     # builds the core, installs the Python packages, self-checks
python3 -m setpiece quick models/samples/m1911.glb --out out/first.png
```

A scene is a few lines. Only `subject` is required:

```json
{
  "subject": "models/samples/m1911.glb",
  "shot": "hero",
  "stage": "bench_dark",
  "lighting": "product_dark",
  "materials": {"parkerized.*": "parkerized_worn", "walnut": "walnut_oiled"},
  "effects": [{"type": "haze"}, {"type": "sparks"}],
  "quality": "draft"
}
```

```sh
python3 -m setpiece render examples/01_minimal_hero.json --dry-run       # validate in a tenth of a second
python3 -m setpiece render examples/01_minimal_hero.json --quality standard
```

**The guide: [`docs/GUIDE.md`](docs/GUIDE.md).** AI callers: load [`SKILL.md`](SKILL.md); [`llms.txt`](llms.txt)
indexes the rest.

## What you get

- **18 shots** with exact framing from the silhouette: hero, catalogue profile, macro, detail grid, exploded,
  capped section, portrait, glass glamour, turntable and the orthogonal views.
- **23 stages and 11 built 3D sets**: seamless paper, benches, mirror and gloss floors, transparent background;
  museum gallery, workshop bench, photo studio, marble hall and more.
- **30 lighting rigs and 25 procedural environments**, placed relative to the camera and scaled to the subject, so
  the same rig lights a watch and a car.
- **316 material presets from 98 procedural layers**: metals and finishes, wood, stone with subsurface scattering,
  leather, plastics, coated optical glass, displays, and wear such as edge highlights, scratches, dust and patina.
  Materials are matched to your model by name.
- **36 effects**: haze, light shafts, fog, smoke, fire, sparks, embers, rain, snow, dust, droplets, confetti, debris.
- **22 looks** and a full post chain: AgX, ACES and filmic tone mapping, grading, bloom, glare, vignette, grain.
  Intel Open Image Denoise from draft quality up.
- **A QA pass on every image**: exposure, clipping, framing, focus, separation, noise and black glass, with stable
  issue codes and the fix for each. Real defects are corrected automatically; lighting choices are left alone.
- **Cheap iteration**: validation in a tenth of a second, two-second previews, five-second drafts, post-only
  re-grading in half a second, a "best image in N seconds" time budget, contact sheets and turntable videos.
- **Errors that say what to change**: the closest valid name, the list of valid names, and a paste-able fix.
- **An MCP server** exposing the same operations as tools ([`docs/MCP.md`](docs/MCP.md)).

![Particle effects](docs/images/gallery/effects_particles.jpg)

More sheets, one per feature family, are in [`docs/GALLERY.md`](docs/GALLERY.md).

## Speed

Measured on 2 cores with no GPU, at a 1800×1200 `size` ([`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)):

| quality | what it is | sample pistol | M16 | camera + lens | marble bust |
|---|---|---|---|---|---|
| `preview` | third size, 3 samples | 1.7 s | | | |
| `draft` | half size, 6 samples | 5.4 s | 8.7 s | 7.4 s | 5.3 s |
| `standard` | full size, 16 adaptive samples | 49 s | 36 s | 64 s | 36 s |
| `final` | full size, 96 adaptive samples | 4.6 min | | | |

It is a CPU path tracer: drafts are fast, full-quality stills take about as long as they would in Blender's Cycles
on the same CPU. What it saves is everything around the render: no scene set-up, no interface, no second look to
check the result. It scales with cores (`SETPIECE_THREADS`).

## How it works

```
 scene.json ──> front end (Python) ──────────────────────────────> result JSON
                  resolve shot, stage, lights, materials, effects        ^
                  scout render + QA fixes (standard / final)             |
                        |                                                |
                        v                                                |
                render core (C) ── path trace ── denoise ── post ── PNG + AOVs ── QA
```

The front end (`setpiece/`) turns the scene into a fully resolved low-level scene and runs the C core (`core/`,
about 9 000 lines of C11, no dependencies beyond libc and pthreads). The core traces with next-event estimation and
multiple importance sampling over an 8-wide BVH, and writes the image plus depth, normal, albedo and object-id
buffers, which the QA pass measures. [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) has the map.

## Honest limits

- It renders models; it does not make them. Bring a GLB.
- Materials are procedural. A model's texture maps are not read; its material names and colours are.
- CPU only, stills and turntables only, tested on Linux x86-64 and macOS on Apple silicon.
- Some effects and presets are weaker than others. [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) lists them
  plainly, and [`docs/FEATURE_AUDIT.md`](docs/FEATURE_AUDIT.md) records what happened when every feature was run.

## Documentation

| | |
|---|---|
| [`docs/GUIDE.md`](docs/GUIDE.md) | the guide: install to finished image |
| [`SKILL.md`](SKILL.md) | the one file for AI callers |
| [`docs/TUTORIAL.md`](docs/TUTORIAL.md), [`docs/COOKBOOK.md`](docs/COOKBOOK.md) | a worked walkthrough and 35 recipes |
| [`docs/SCENE_SPEC.md`](docs/SCENE_SPEC.md) | the scene format |
| [`docs/LIGHTING.md`](docs/LIGHTING.md), [`docs/POST.md`](docs/POST.md), [`docs/VOLUMES.md`](docs/VOLUMES.md), [`docs/PARTICLES.md`](docs/PARTICLES.md), [`docs/SETS.md`](docs/SETS.md) | reference per area |
| [`docs/QA.md`](docs/QA.md) | the QA report, issue codes and fixes |
| [`docs/MCP.md`](docs/MCP.md) | the MCP server |
| [`docs/INSTALL.md`](docs/INSTALL.md), [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) | installation and problems |
| [`docs/TESTING.md`](docs/TESTING.md) | the test suite |

The tool documents itself: `python3 -m setpiece spec` and `python3 -m setpiece spec <topic>`.

## Example models

The models in [`models/`](models/README.md) are examples, there to show what the tool produces and to give you
something to render in the first minute. Each comes with the script that generated it.

| model | what it is | render it |
|---|---|---|
| [`models/camera_body`](models/camera_body) + [`models/camera_lens`](models/camera_lens) | an original rangefinder camera: 108 body parts, a 67-part lens with nine glass elements and a ten-blade iris | `python3 -m setpiece render scenes/camera/hero.json` |
| [`models/m16`](models/m16) | an M16A1 display model in 100 parts | `python3 -m setpiece render scenes/m16/hero.json` |
| `models/bust_a`, `models/bust_b` | two marble busts of about two million triangles each; fetched with `sh scripts/fetch_models.sh` | `python3 -m setpiece render scenes/bust/hero.json` |
| [`models/samples`](models/samples) | five small objects for trying things: pistol, cat statue, plain bust, car, bat | `python3 -m setpiece quick models/samples/cat.glb` |

The camera is an original design under an invented name, and the rifle is a display model without internal
mechanism; see [`NOTICE.md`](NOTICE.md). The models are in the git repository only. The release archives contain
the tool without them: any GLB of your own works, and `python3 tests/pkg_sample_model.py out/sample/setpiece_sample.glb`
writes a small test object.

## Tests

```sh
bash tests/run_all.sh --quick      # 13 tests, about a minute
python3 scripts/audit.py --quick   # renders every shot, stage, rig, environment, look, effect and set once
```

## Licence

MIT, Copyright (c) 2026 Ian Miles Cheong. Third-party code and model notices are in [`NOTICE.md`](NOTICE.md).
