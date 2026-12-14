# Particles

Two layers:

* **Core** (`core/particles.c`): renders up to a few million analytic primitives (spheres, tapered capsules, thin
  discs and quads) through their own BVH. Per-particle colour, emission, material and opacity.
* **Python** (`setpiece/particles.py`): a small deterministic particle *system* (emitters, forces, collisions, lifetime)
  and 21 ready-made effects sized to the subject (`build_effect`). numpy only; `trimesh` is used for mesh emitters.

```python
from setpiece import particles as fx
fx.list_effects()                                           # {name: doc}
e = fx.build_effect("grinder_sparks", center, radius, "out/fx", seed=2, time=1.0,
                    ground_z=0.0, origin=[...], direction=[1, -0.3, -0.2])
fx.apply_to_scene(scene, e)        # merges e["particles"], e["materials"], e["volumes"] into a core scene dict
```

`center`, `radius` = bounding sphere of the subject (metres, Z up). `build_effect` writes `<out_dir>/<name>_s<seed>.npy`
and returns `{"particles": {...core set...}, "materials": [...], "volumes": [...], "notes": "...", "count": N}`.
Same `seed` + different `time` = consistent animation frames. `setpiece/data/particles.json` lists every preset and option
(regenerate with `python3 -m setpiece.particles spec`).

## Core scene format

`"particles"` is one set, a list of sets, or `{"sets": [...]}`. A set:

| key | default | meaning |
|---|---|---|
| `file` | - | `.npy` table, float32 (float64 accepted), C order, shape N x K. Relative to the scene file or absolute |
| `items` | - | inline list for small counts (below); may be combined with `file` |
| `materials` | default grey | list of scene material names; the per-particle material column indexes it (max 64). `material` = one name |
| `radius_scale`, `emission_scale`, `color_scale`, `alpha_scale` | 1 | multipliers applied at load |
| `scale`, `offset` | 1, [0,0,0] | uniform scale then translation of the whole set |
| `min_pixels` | 0.4 | sub-pixel anti-aliasing: a particle whose projected radius is below this many pixels is grown to it and made proportionally transparent (energy conserving, uses `camera` + `render.height`). 0 = off |
| `emit_lights` | 0 | N > 0: cluster all emissive particles of the set into N proxy point lights (appended to `lights`) so they light the scene without noise |
| `light_radius` | -1 | proxy bulb radius in metres (soft shadows); < 0 = 0.1 x cluster size |
| `light_scale` | 1 | multiplier on proxy light intensity |
| `palette` | 64 | max material clones used to carry colour/emission when the integrator does not call `sp_particles_shade` |

### Table columns

K may be 4, 7, 8, 9, 12, 13, 14 or 15; missing columns take the default.

| col | name | meaning | default |
|---|---|---|---|
| 0-2 | x y z | position `a`: sphere centre, capsule start, disc/quad centre | |
| 3 | radius | sphere radius / capsule radius at `a` / disc-quad minor half-size | |
| 4-6 | r g b | colour: multiplies the material base colour; also the emission colour | 1 1 1 |
| 7 | emission | emitted radiance = colour x emission x `emission_scale` | 0 |
| 8 | material | index into `materials` | 0 |
| 9-11 | axis | capsule: end `b = a + axis`. disc/quad: major half-axis vector | 0 (sphere) |
| 12 | radius2 / roll | capsule: radius at `b` (0 = same; small = tapered streak tail). disc/quad: roll of the normal about the major axis (radians; `flat_axes()` in Python computes it from a normal) | 0 |
| 13 | type | 0 sphere, 1 capsule, 2 disc (ellipse), 3 quad (rectangle) | capsule if axis != 0 |
| 14 | alpha | opacity 0..1, stochastic | 1 |

`fx.make_table(pos, radius, color, emission, material, axis, radius2, ptype, alpha)` builds the 15-column table.

### Inline items

```json
"particles": {"materials": ["matte", "glow"], "emit_lights": 2, "items": [
  {"type": "sphere",  "pos": [0, 0, 0.1], "radius": 0.1, "color": [0.9, 0.2, 0.2]},
  {"type": "capsule", "pos": [0.2, 0, 0.05], "axis": [0.25, 0.1, 0.25], "radius": 0.06, "radius2": 0.004},
  {"type": "disc",    "pos": [0.5, 0, 0.1], "normal": [0, 0, 1], "axis": [0.1, 0, 0], "radius": 0.06},
  {"type": "quad",    "pos": [0.6, 0, 0.1], "axis": [0.08, 0, 0], "radius": 0.04, "roll": 0.9},
  {"type": "sphere",  "pos": [0, -0.3, 0.03], "radius": 0.012, "material": 1, "color": [1, 0.5, 0.15], "emission": 400}
]}
```
Item keys: `type`, `pos`, `radius`, `b` or `axis`, `radius2`, `roll` or `normal`, `color`, `emission`,
`material` (index or name), `alpha`. See `tests/particles_prims.json`.

### Behaviour worth knowing

* A particle hit has `hit->tri == -1`, `hit->obj == -1`; the particle index is `(int)hit->bu + ((int)hit->bv << 16)`.
  `sp_particles_shade()` (called from `sp_shade`) sets the exact per-particle base colour and emission. The material
  supplies everything else (roughness, transmission, thin film ...). Procedural layers are not evaluated on particles.
* Capsules with `radius2` are true rounded cones; rays starting inside (glass streaks, droplets) find the exit.
  Discs and quads are infinitely thin and two-sided.
* **Opacity** (`alpha` column and the `min_pixels` fade) is decided inside the intersection by a hash of the ray and the
  particle index: deterministic, thread-safe, also applies to shadow rays, needs nothing from the integrator.
* **Emissive particles** are found by BSDF sampling only. With `emit_lights: N` their summed intensity
  (radiance x average projected area) is carried by N proxy point lights at power-weighted cluster centres; the particles
  then show their emission to camera rays only (no double counting, so they do not appear in mirror reflections) and
  their material clones get `no_shadow`. Every extra light adds light-selection noise in the baseline sampler: 4-8 is
  usually enough.
* Motion blur = capsules along `velocity x shutter` (`radius2` tapers the tail). There is no time sampling in the core.
* Give dust and rain materials `"no_shadow": true`: faded sub-pixel particles otherwise cast stochastic shadow speckle.
* **Denoising.** Non-emissive particles are filtered like any geometry (very fine specks soften).
  EMISSIVE particles (sparks, embers, fireflies, bokeh discs, the rain glow) are handled apart by the built-in
  denoiser (`draft` / `standard`, `denoise: light|auto|strong`): `core/denoise.c` ray-casts their radiance analytically
  (`sp_particles_emission()` in `core/particles.c`: exact opacity, pixel filter and lens of the renderer, occluded by
  the scene, attenuated by volumes), takes those pixels out of the image before filtering (in-paint from clean
  neighbours, or subtraction where the layer is faint) and composites the clean layer back afterwards. Streaks stay
  thin, antialiased and at full brightness at 6 spp. Before this the firefly clamp and the a-trous passes turned every
  spark into an 8-16 px square block. `SETPIECE_DN_PARTICLES=0` restores the old behaviour for comparison.
  Not covered: `denoise: none` (raw: sub-pixel streaks are dotted below ~24 spp), OIDN (`final`), and reflections /
  refractions of emissive particles (only camera rays are composited).

## Python particle system

```python
ps = fx.ParticleSystem(seed=1)
ps.emit(pos, vel, birth=times, life=lifetimes, size=radii)      # arrays or scalars; call repeatedly
ps.gravity = [0, 0, -9.81]; ps.drag = 0.8; ps.wind = [1, 0, 0]
ps.turbulence = (0.5, 0.2, 1.0)                                 # curl-noise amplitude m/s, eddy size m, time rate
ps.add_vortex(point, axis, strength, radius); ps.add_attractor(point, strength, radius)
ps.add_ground(z, bounce=0.4, friction=0.3, kill=False); ps.add_sphere(c, r); ps.add_box(lo, hi)
s = ps.simulate(t)     # fixed 1/120 s steps from 0 to t -> pos, vel, age, life, size, alive, hits, u, index
```

Emitters (all take the `numpy` Generator first): `emit_point`, `emit_sphere`, `emit_box`, `emit_disc`, `emit_cone`
(nozzle directions), `emit_mesh_surface(rng, n, glb_or_(V,F), up_bias, exposed="top"|"outer")` (area-uniform points +
normals on a GLB, Y-up converted like the core; `exposed` keeps only top-visible or outer-hull points). Helpers:
`blackbody(kelvin)`, `curl_noise(p, t, scale, seed)`, `flat_axes(normals, rng)`, `make_table(...)`.

## Effects (`build_effect`)

Common options: `count`, `amount` (count multiplier), `size`, `spread`, `ground_z` (default `center.z - radius`: pass
the model's lowest z), `shutter` (seconds, default 1/60), `min_pixels`, `relative_paths`.

| effect | what | notable options |
|---|---|---|
| `dust_motes` | motes drifting in air; museum light shaft; wide size range plus a few large faint "out-of-focus" discs | `beam {pos,target,cone}`, `box`, `fibers`, `soft`, `albedo` |
| `dust_settled` | dust + lint on up-facing surfaces of a mesh, or the ground | `mesh`, `albedo`, `fibers` |
| `sparks` | burst from a point: gravity, bounces, blackbody cooling; each spark is a chain of tapered capsules along its curved path (white-hot head, dim red tail). Default `origin`: on the floor in front-right of the subject | `origin`, `speed`, `duration`, `temperature`, `brightness`, `trail`, `emit_lights`, `light_scale`, `bounce`, `gravity` |
| `grinder_sparks` | continuous directional shower (steady state at any time) | + `direction`, `cone` |
| `welding_sparks` | upward fountain of hotter, whiter sparks | same |
| `embers` | rising, flickering motes, each with a soft translucent glow halo | `temperature`, `rise`, `height`, `emit_lights`, `light_scale` |
| `rain` | slanted thin streaks with a faint `glow` (readable under any rig), splash crowns and spreading ripple rings on the ground | `wind`, `speed`, `height`, `opacity`, `glow` |
| `drizzle` | finer, slower rain | same |
| `droplets` | non-overlapping water beads (spherical caps) on a mesh, the bounding sphere or the ground | `mesh`, `on`, `coverage`, `up_bias` |
| `bubbles` | thin-film soap bubbles (uses a soap material from the optics presets when one exists) | `material`, `rise`, `height` |
| `snow` | tumbling flakes + settled flakes | `wind`, `settled`, `mesh`, `height` |
| `confetti` | paper and foil rectangles | `colors`, `foil`, `settled` |
| `petals`, `leaves` | fluttering ellipses, some on the ground | `colors`, `settled`, `wind` |
| `debris` / `chips` | stone, metal or wood chips on the ground, power-law sizes | `kind`, `color`, `inner` |
| `sand_grains` | patchy grain layer on the ground | `color`, `inner` |
| `scatter` | generic spheres/capsules resting on the floor | `shape`, `radius`, `length`, `color`, `material`, `inner` |
| `bokeh_lights` | out-of-focus background lights. Default `mode: "discs"`: large translucent glowing discs placed directly (no depth of field needed, sits in front of seamless backdrops); `mode: "bulbs"`: small bulbs far behind the subject for a real fast lens | `mode`, `camera`, `colors`, `distance`, `strings`, `brightness` |
| `fireflies` | pulsing lights with curved trails | `color`, `brightness`, `emit_lights` |
| `smoke_puffs` | no primitives: a density grid + a `"type": "grid"` volume dict (docs/VOLUMES.md) | `puffs`, `resolution`, `density`, `albedo`, `origin` |

Tips: sparks/embers/fireflies want `post.bloom` ~0.25 and a dark set. `dust_motes` and `bokeh_lights` in mode `bulbs` want a fast lens (the default bokeh `discs` need none)
(`fstop` 1.4-2.8) focused on the subject. Rain reads when back-lit over a dark, glossy ground.

### Companion settings (`needs`)

`setpiece spec effects <name>` and `setpiece/data/particles.json` carry a `needs` block per effect: the camera, stage, lighting
and options that make it read. The front end does not apply them by itself; every preset is built to look reasonable
without them. The important ones:

| effect | needs |
|---|---|
| `sparks`, `grinder_sparks`, `embers` | dark stage; `origin` at the contact point; bloom ~0.3 optional. Streak length = speed x `shutter` x `trail` |
| `fireflies` | dusk lighting (`moonlight`); each fly is a tiny body plus a four-layer translucent halo |
| `rain`, `drizzle` | read under any rig through a faint `glow` (0 = purely refractive, then a back light is required). On `gloss_black` use spot or sun lights: rect lights mirror in the wet floor as hard white rectangles |
| `bokeh_lights` | none in mode `discs`; mode `bulbs` needs `view.fstop` <= 2.8 (or `view.dof: "shallow"`) and no backdrop within `distance` radii |
| `dust_motes` | a hard spot + the same cone as `beam`; `{"type": "haze"}` shows the beam; `soft` = share of large faint out-of-focus discs |
| `droplets` | macro framing (`view.fill` >= 0.9); `mesh` |
| `debris`, `sand_grains` | the stage floor height (`ground_z`, handed over by `setpiece render`); `view.elevation` >= 15 |

Any number of particle effects can be combined in one scene (`"effects": [{"type": "sparks"}, {"type": "snow"}]`): each
becomes its own particle set in the core scene.

## Tests and example renders

* `python3 tests/particles_test.py`: presets build, are deterministic, tables are valid; primitive scene renders.
* `SETPIECE_CORE=build/particles/setpiece_core python3 tests/particles_look.py [shot ...]`: look-dev shots -> `out/particles_<shot>.png`.
* `python3 tests/particles_perf.py [N]`: slowdown with N spheres (ground layer and view-filling cloud).

Renders (480 px, 10-40 spp, `denoise: none`, m1911 test model unless noted), written by `tests/particles_look.py`
together with their scene JSON (`out/particles_<shot>.json`):

| file | shows |
|---|---|
| `out/particles_prims.png` | all four primitives, glass + metal + emissive particles, proxy lights (`tests/particles_prims.json`) |
| `out/particles_dust_beam.png` | `dust_motes` inside a spot-light shaft, f/2 depth of field |
| `out/particles_grinder.png` | `grinder_sparks`: tapered streaks, floor bounces, floor lit by 6 proxy lights, bloom |
| `out/particles_spark_burst.png` | `sparks` burst at t = 0.22 s |
| `out/particles_rain.png` | `rain` back-lit over a dark glossy floor with splash droplets |
| `out/particles_droplets_sphere.png` | `droplets` (on = sphere) on a clear-coated ball |
| `out/particles_bokeh.png` | `bokeh_lights` behind the subject at f/1.4 (40 spp) |
| `out/particles_snow.png` | `snow`, settled flakes placed on the model with the mesh emitter |
| `out/particles_confetti.png` | `confetti` (quads, paper + foil, settled pieces) |
| `out/particles_droplets_mesh.png` | `droplets` on the model via the mesh-surface emitter |
| `out/particles_embers_fireflies.png` | `embers` + `fireflies` with proxy lights and bloom |
| `out/particles_debris_sand.png` | `debris` + `sand_grains` (61k primitives) |

## Performance (measured on a 2-core machine under heavy load from other jobs: CPU seconds, not wall time)

`tests/particles_perf.py`, 480 x 320, 8 spp, 1 thread, 62k-triangle model, whole-process CPU (load + BVH + render):

| case | process CPU | vs no particles |
|---|---|---|
| no particles | 1.07 s | 1.0 |
| 1 particle (integrator switches to its transparent-shadow path) | 1.19 s | 1.1 |
| 1 M sub-pixel spheres as a layer on the floor across the frame | 3.9 s | 3.7 |
| 100 k sub-pixel spheres filling the whole view volume | 6.9 s | 6.5 |
| 1 M sub-pixel spheres filling the whole view volume (every ray crosses the cloud; measured one build earlier) | 29 s | 27 |

Load + BVH build: 2 M spheres in 1.2 s CPU (binned SAH, single thread, 700k nodes).
The presets (60 to 60 000 particles) add little: `dust_motes` (3.4k motes around the subject) traces at about the
speed of the same scene without particles.

**The 2x target for 1 M spheres is not met for dense distributions** (3.7x for a floor layer, far more for a cloud that
fills the view): cost grows with the number of BVH leaves each ray crosses, every `min_pixels`-faded candidate that is
rejected continues the traversal, and hits on particles spawn further bounces through the cloud. Ideas not done:
wide/quantised BVH with SIMD leaves, stochastic pruning of dense sub-pixel particles, a shadow-ray flag so `no_shadow`
particles are skipped inside the traversal instead of being re-traced by `sp_shadow`.

Build note for other modules: with `-ffast-math -fno-finite-math-only`, `fminf`/`fmaxf` compile to libm calls. Using
them in the BVH slab test made traversal about 4x slower; `particles.c` uses ternary min/max instead (`v3min`/`v3max`
in `sp_math.h` have the same cost in hot loops).

## Known gaps

* `out/particles_bokeh.png` still shows sparse warm speckle on the glossy, out-of-focus floor at 48 spp. It is the
  defocused glossy highlight of the bulbs (present with proxies, with `light_radius: 0`, with `emit_lights: 0` and with
  `SETPIECE_LIGHTS_UNIFORM=1`; gone when the set's emission is 0): convergence noise, it needs more samples or a rougher
  floor. Verified in isolation: a proxied emissive sphere matches a real sphere light of the same radiance to 4 digits
  and `light_scale: 0` gives exactly black (no double counting).
* Proxied particles are transparent to indirect rays (they neither emit, block nor receive light at depth > 0).
* Path-traced emission without `emit_lights` measured ~25% below the equivalent sphere light in the same small test
  (high-variance estimate, possibly a firefly guard in the integrator): prefer `emit_lights` for anything that must light the scene.
* No time-sampled motion blur: streaks are straight capsules (curved trails = chains of capsules, see `fireflies`).
* Proxied emissive particles are invisible in mirror reflections; proxy lights are not camera visible.
* Emissive particles without `emit_lights` light the scene by BSDF sampling only (noisy).
* Bokeh from tiny bright sources needs many samples with `denoise: none`; with the built-in denoiser the emissive layer is ray-cast with 64 lens samples per pixel, and the default `bokeh_lights` mode (`discs`) needs no depth of field at all.
* Mesh emitters do no real visibility test (z-buffer style `exposed` filter only); droplets can sit on hidden faces.
* `rain` splash crowns are ballistic droplets, there is no water surface or ripples; no particle-particle collisions.
* Procedural material layers and textures are not evaluated on particles (constants x per-particle colour only).
