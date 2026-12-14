# Architecture

Setpiece is two programs: a C render core (`core/`, built to `build/setpiece_core`) and a Python front end
(`setpiece/`). The front end turns a short scene description into a fully resolved low-level scene, runs the core,
measures the image, and fixes what it can.

```
  scene.json / CLI flags / MCP call                              result JSON (stdout)
          |                                                             ^
          v                                                             |
 +--------------------------- setpiece/  (Python front end) ----------------------------+
 |  cli.py         commands: render quick regrade info spec materials sheet turntable   |
 |                 check doctor                                                         |
 |  scene.py       resolve: subject placement, explode / section, exact camera fit,     |
 |     |           stage or set, lighting, materials, effects, look -> core scene JSON  |
 |     |-- shots.py stages.py sets.py rigs.py materials.py particles.py volumes.py      |
 |     |-- data/*.json   presets: materials, looks, environments, effects, sets         |
 |     v                                                                                |
 |  scout (standard / final): a small render of the same scene, QA + fixes on it        |
 |     v                                                                                |
 |  execute  ------------------->  setpiece_core integrate -> denoise -> post           |
 |     ^                                     |                                          |
 |     |  autofix.py <- qa.py + imgstats.py <- PNG + AOVs (.npy) + stats.json           |
 |     +-- fix loop: post-only fixes re-run `post`; an error may re-trace once          |
 |  denoise_oidn.py  Intel Open Image Denoise through the `oidn` wheel (optional)       |
 |  spec.py          documentation assembled live from the preset tables                |
 |  mcp_server.py    the same operations as MCP tools        doctor.py  self-check      |
 +--------------------------------------------------------------------------------------+
                                             |
 +----------------------------- core/  (C11, pthreads, libm) ---------------------------+
 |  main.c        CLI: render | integrate | denoise | post | info | procs               |
 |  scene.c       core scene JSON -> Scene                 mesh.c   GLB loader (cgltf)  |
 |  bvh.c         8-wide BVH, AVX2 traversal, watertight triangle test                  |
 |  integrator.c  path tracing: next-event estimation + MIS, adaptive sampling,         |
 |                progressive time limit, section plane with caps, shadow catcher, AOVs |
 |  bsdf.c        layered principled BSDF: GGX with energy compensation, rough glass,   |
 |                thin film, clearcoat, sheen, subsurface scattering                    |
 |  procs*.c      98 procedural material layers; ray probes for edges and cavities      |
 |  lights.c      area / spot / sun lights, light styles, gobos, 12 procedural          |
 |                environment types                                                     |
 |  volume.c      fog, density grids, procedural volumes     particles.c  particle sets |
 |  denoise.c     built-in edge-aware denoiser                                          |
 |  post.c        tone mapping (AgX, ACES, filmic, Reinhard, neutral), grading, bloom,  |
 |                glare, vignette, grain                     film.c   AOV and image I/O |
 +--------------------------------------------------------------------------------------+
```

## Conventions

- World units are metres, Z is up, colour is linear RGB. glTF's Y-up is converted on load.
- The front end and the core talk through files only: one core scene JSON in, AOVs as `.npy` plus a stats JSON out.
  `result.core_scene` is the path of the resolved scene, so any render can be reproduced with the core alone:
  `build/setpiece_core render out/x.png.core.json`.
- `core/setpiece.h` holds the shared types and the contract of every module. One source file per module.
- Materials are constant PBR parameters plus up to six procedural layers evaluated in object space. A scene material
  with the same name as a GLB material replaces it.
- Everything the front end knows about itself (shots, rigs, presets, options) lives in tables that `setpiece spec`
  prints, so the documentation cannot drift from the code.

## Where the time goes

Measured with callgrind on the sample pistol (see [`PERF.md`](PERF.md) and [`BENCHMARKS.md`](BENCHMARKS.md)):
about a third of the instructions are ray traversal, and the rest is spread over material evaluation, light
sampling and the BSDF. The 0.2.0 pass removed the three hot spots that stood out: lattice noise (hash rounds hoisted,
AVX2 gradients), the BSDF set-up that ran twice per path vertex (now cached), and `fmaxf`/`fminf` being library
calls under the build flags. The larger win was in the front end: standard and final renders used to re-trace the
full image up to three times to satisfy QA and now trace it once.

## Adding things

- **A material preset**: add an entry to `setpiece/data/materials_*.json`. `setpiece materials <name>` shows it.
- **A procedural layer**: add an `EV(...)` function and its parameter table in a `core/procs_*.c` file and register
  it; `setpiece_core procs` lists the layers with their parameters.
- **A lighting rig**: add a function to `setpiece/rigs.py`. **A shot or stage**: a table entry in `shots.py` or
  `stages.py`.
- **An effect**: an entry in `EFFECTS` plus a branch in `build_effect` in `volumes.py` or `particles.py`.
- Run `bash tests/run_all.sh --quick` and `python3 scripts/audit.py --quick` before sending a change.
