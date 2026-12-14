# Volumes: fog, haze, light shafts, smoke, mist, steam, fire, clouds

Core: `core/volume.c`. Python presets: `setpiece/volumes.py` (+ `setpiece/data/volumes.json`).
World metres, Z up, linear RGB. Everything here is the LOW-LEVEL core JSON: entries of the scene's `"volumes": [...]`
array. Unknown keys warn on stderr (typo guard); bad values are clamped, never fatal.

## 1. JSON format (stable: other agents may emit this)

### Keys common to every volume type

| key | default | meaning |
|---|---|---|
| `type` | required | `"fog"`, `"grid"` or `"procedural"` (`"homogeneous"` is an alias of `"fog"`) |
| `name` | type | label used in warnings |
| `density` | 1.0 | extinction coefficient sigma_t in 1/m where the density field equals 1. Mean free path = 1/density. For `grid` it multiplies the stored values (`density_scale` is an alias). |
| `albedo` | [0.9,0.9,0.9] | single-scattering albedo, number or [r,g,b], 0..1. White fog/steam/cloud ~0.95-1, grey smoke 0.4-0.7, black smoke 0.1-0.2 |
| `extinction_tint` | [1,1,1] | per-channel multiplier on sigma_t (coloured absorption, e.g. underwater `[1.0,0.35,0.2]` removes red first) |
| `g` | 0.0 | Henyey-Greenstein anisotropy, -0.95..0.95. 0 isotropic; 0.6-0.85 forward (haze, mist, clouds: bright halo toward the light) |
| `emission` | [0,0,0] | emitted radiance per metre where the field equals 1 (multiplied by density, or by the emission/temperature channel when present) |
| `emission_strength` | 1.0 | scalar on `emission` (and on blackbody emission) |
| `multiscatter` | 0.0 | 0..1 strength of the multiple-scattering approximation (4 Wrenninge-style octaves, weight (0.8·multiscatter·albedo)^i, extinction toward the light and anisotropy halved per octave, faded out in optically thin regions): softer, brighter, deeper light penetration. 0 = pure single scattering. Use 0.6-1 for clouds, steam, thick white smoke; 0.3-0.5 for grey smoke and mist |
| `bmin`, `bmax` | see type | world-space axis-aligned bounds [x,y,z] |
| `max_distance` | scene diagonal | only for volumes WITHOUT bounds: the medium is clipped to the scene bounds (+camera) padded by this many metres |
| `step_scale` | 1.0 | marching step multiplier for heterogeneous media (2 = twice as fast, softer; 0.5 = finer) |
| `max_steps` | 64 | cap on marching steps per ray segment for this volume (8..180); bounce and shadow rays use half |
| `samples` | 1 | light samples per distance-sampling strategy per path segment (1..4); camera rays always take at least 2. Raise for cleaner shafts at very low spp |
| `emission_visibility` | "all" | `"camera"` = emission is only added on camera rays (use when a companion light does the illuminating, avoids double counting) |

### `"type": "fog"`: homogeneous / exponential-height / noisy fog

```jsonc
{ "type": "fog", "density": 0.3, "albedo": [0.95,0.95,0.95], "g": 0.5,
  "bmin": [-2,-2,0], "bmax": [2,2,3],          // optional box; omitted = everywhere (see max_distance)
  "height_falloff": 2.5,                       // k in 1/m: density(z) = density * exp(-k * (z - height_ref)) for z > height_ref,
  "height_ref": 0.0,                           //   constant `density` below height_ref. k = 0 (default): uniform
  "noise_amount": 0.0,                         // 0..1 patchiness: 0 uniform, 1 = fbm-modulated between 0 and ~2x
  "noise_scale": 1.0,                          // feature size of the patches in metres
  "noise_octaves": 3, "seed": 1,
  "noise_speed": [0.2,0,0], "time": 0.0 }      // drift: the noise field is offset by noise_speed * time (metres)
```
Uniform and height fog have closed-form transmittance (zero noise from the medium itself). `noise_amount > 0` is marched.

### `"type": "grid"`: density grid from a `.npy` file

```jsonc
{ "type": "grid", "file": "smoke_density.npy",    // float32 (float64/uint8 accepted), C order, shape [nz, ny, nx], values >= 0
  "bmin": [x0,y0,z0], "bmax": [x1,y1,z1],         // the grid fills this box: voxel (iz,iy,ix) centre at
                                                  //   bmin + ((ix+0.5)/nx, (iy+0.5)/ny, (iz+0.5)/nz) * (bmax-bmin)
  "density_scale": 40.0,                          // sigma_t = density_scale * value  (alias: "density")
  "albedo": [0.6,0.6,0.6], "g": 0.3, "multiscatter": 0.5,
  "interp": "trilinear",                          // or "nearest"
  "emission": [1.0,0.5,0.1], "emission_strength": 1,
  "emission_file": "glow.npy",                    // optional scalar field, same shape: emission = emission * value (not * density)
  "temperature_file": "temp.npy",                 // optional scalar field, same shape
  "blackbody": true,                              // temperature values are kelvin: emission = blackbody(T) * emission_strength
  "temperature_scale": 1.0,                       //   radiance per metre = emission_strength at 1500 K, scaling as (T/1500)^4; T < 700 K emits nothing
                                                  // blackbody false: emission = emission * temperature value
  "detail_noise": { "amount": 0.5,                // 0..1 procedural fbm EROSION evaluated at render time: eats into low-density
                    "scale": 0.05,                //   edges so a 32-64^3 grid looks detailed. scale = feature size in metres
                    "octaves": 3, "seed": 1, "offset": [0,0,0] } }
```
File paths are relative to the scene JSON (or absolute). The `.npy` must be version 1.0/2.0, little-endian,
`fortran_order: False`. A 2-D file is treated as one z-slice. Maximum 512 per axis. Write with
`numpy.save(path, array.astype(numpy.float32))` where `array.shape == (nz, ny, nx)` (i.e. indexed `[z][y][x]`),
or `setpiece.volumes.save_grid(path, array)`.

**For the `particles` agent (smoke puffs):** splat your puffs into a `[nz, ny, nx]` float32 array with peak values
around 1.0, save it, and emit `{"type":"grid","file":...,"bmin":...,"bmax":...,"density_scale": S, "albedo":..., "g":0.3,
"multiscatter":0.5, "detail_noise":{"amount":0.5,"scale": <~1/8 of a puff radius>}}`. `S` ≈ 4 / (puff diameter in metres)
gives a puff that is just opaque in the middle. Keep a one-voxel border of zeros so the box edge never shows.

### `"type": "procedural"`: built-in shapes baked to a grid at load

```jsonc
{ "type": "procedural", "shape": "plume",       // "plume" | "cloud" | "wisp" | "sphere_puff" | "layer" | "flame"
  "center": [x,y,z],                            // plume/flame/layer: centre of the BASE (bottom); cloud/wisp/sphere_puff: centre
  "size": [sx,sy,sz],                           // full extents in metres (number = cube). Alternatively give bmin/bmax directly
  "seed": 1, "density": 30, "albedo": [0.5,0.5,0.5], "g": 0.3, "multiscatter": 0.5,
  "resolution": 64,                             // bake resolution along the longest axis (16..160)
  "turbulence": 0.6,                            // 0..1 strength of the curl-noise style displacement / billowing
  "noise_scale": 0.35,                          // feature size as a fraction of the shape width
  "time": 0.0,                                  // animation phase (the noise scrolls upward for plume/flame/wisp)
  "wind": [0.3, 0.0],                           // plume/wisp/flame: sideways lean at the top, as a fraction of the height (x,y)
  "temperature": 1900,                          // flame: peak kelvin (blackbody emission, see emission_strength)
  "detail_noise": { ... } }                     // optional render-time erosion, as for grids
```
Shapes: `plume` rising smoke column that widens and breaks up with height; `cloud` cumulus-like billowy blob with a flatter
base; `wisp` thin drifting ribbons/filaments (cigarette / gun smoke); `sphere_puff` soft noisy ball (dust burst, steam
puff, explosion smoke); `layer` ground-hugging mist slab with holes and a soft top; `flame` teardrop flame with density +
temperature (emits blackbody light; add a light for strong illumination of surroundings).

## 2. What the core does (rendering model)

* `sp_volume_segment` is called once per path segment. It builds a short table of marching steps for the segment
  (exact optical depth per step for uniform/height fog; jittered samples with min-max empty-space skipping for grids),
  then takes distance samples from two strategies combined with MIS (balance heuristic):
  transmittance-proportional (good for sun / environment) and equiangular toward the local lights (point, spot, area:
  kills the 1/r² variance around a lamp and makes spot-light shafts converge at 8-16 spp). Each distance sample does one
  next-event estimation (`sp_light_sample` + `sp_shadow`) with the Henyey-Greenstein phase function.
  Emission is integrated deterministically along the table (no noise).
* `sp_volume_transmittance` (used by every shadow ray via `sp_shadow`) is the same table reduced to exp(-optical depth):
  closed form for uniform/height fog, jittered marching for heterogeneous media. Shadows of smoke on surfaces and
  light shafts behind occluders come from here.
* Single scattering + `multiscatter` approximation; volumes do not create new path vertices.
* Light samples come from `sp_light_sample`, so gobos, light styles and weighted light selection of the lights module apply to fog automatically.
* All volumes may overlap; coefficients add.
* Quality levels: camera rays march at full resolution with `detail_noise`; bounce rays and shadow rays use doubled steps
  and the mean erosion (no noise lookups). Marching stops once a segment is opaque (optical depth > 9). Volume emission is
  integrated on every ray (it lights surfaces through bounce rays) unless `emission_visibility` is `"camera"`.
* Unbounded fog (`bmin`/`bmax` omitted) is clipped at load to the scene bounds (triangles + camera + local lights) padded
  by `max_distance` (default: the scene diagonal), so sun/environment light is attenuated over a finite, consistent
  distance. Prefer an explicit box, or `height_falloff`, for predictable results.
* Light-shaft tips: equiangular samples are confined to the part of the ray inside each spot light's cone (and in front
  of one-sided rect/disk lights), so every sample is spent where a beam can be. Shafts are clean at 8-16 spp with the
  denoiser; raise the fog's `"samples"` to 2-4 if the scene has many lights competing with the beam.
* Limits: up to 16 overlapping volumes per ray and 16 local lights used as equiangular pivots (more still render, via the
  transmittance strategy only); 192 table steps per segment; grids up to 512 per axis; procedural bakes up to 160.

## 3. Python presets: `setpiece.volumes`

```python
from setpiece import volumes
volumes.list_effects()                     # {name: doc}
volumes.effect_options("fire")             # {option: doc}
fx = volumes.build_effect("smoke_plume", center, radius, out_dir, seed=1, source=[x,y,z], height=3)
scene["volumes"] += fx["volumes"]; scene["lights"] += fx.get("lights", []); print(fx["notes"])
```
`center`/`radius` are the subject's bounding sphere; everything is sized relative to it. All presets accept `density`
(multiplier, 1 = as designed), `albedo`, `ground_z` (default `center.z - radius`). `fx["notes"]` tells the caller how to
light the effect. `setpiece/data/volumes.json` holds the same docs for `setpiece spec` (regenerate: `python3 -m setpiece.volumes`).

| effect | what it builds | main options |
|---|---|---|
| `haze` | thin uniform fog box (closed form, noise-free) | `extent`, `g` |
| `god_rays` | haze tuned for shafts; pair with a spot/sun and an occluder | `extent`, `g` |
| `fog` | thick fog, optional patchiness | `extent`, `patchy`, `g` |
| `ground_mist` | patchy low layer (`style: "smooth"` = analytic height fog) | `thickness`, `extent`, `style`, `time` |
| `dry_ice` | dense white floor fog | `thickness`, `extent`, `time` |
| `smoke_plume` | rising grey column | `source`, `height`, `width`, `wind`, `turbulence`, `time`, `method` |
| `smoke_wisps` | thin curling ribbons | `source`, `height`, `width`, `wind`, `time`, `method` |
| `gun_smoke` | small drifting wisp near a point (muzzle) | `source`, `size`, `wind`, `time`, `method` |
| `steam` | soft white, dissolving | `source`, `height`, `width`, `wind`, `time` |
| `dust_cloud` | tan billowing cloud on the ground | `source`, `size` |
| `cloud` | cumulus with multiple scattering | `size`, `offset` |
| `fire` | flame (blackbody) + companion sphere light + glow haze | `source`, `height`, `intensity`, `temperature`, `light`, `glow`, `wind`, `time` |
| `embers_glow` | emissive ember bed + dim warm up-light | `source`, `size`, `intensity` |
| `underwater` | blue-green absorbing water volume | `extent`, `visibility` |
| `atmosphere_depth` | aerial perspective, thins with height | `visibility`, `scale_height` |

Grid generators (simulation-free, numpy, each axis <= 128): `plume_grid(res=(nx,ny,nz), seed, puffs, turbulence, wind,
spread, time)`, `wisp_grid(res, seed, strands, turbulence, wind, time)`, `puff_grid(res, seed, puffs, turbulence)` return
float32 `[nz, ny, nx]` arrays with peak ~1 and an empty one-voxel border; `save_grid(path, array)` writes the `.npy`.
`method="grid"` on the smoke presets uses them and writes `setpiece_<effect>_density_<seed>.npy` into `out_dir`.

## 4. Verification

`python3 tests/volumes_energy.py` (numbers from the last run, private build):

| check | rendered | analytic |
|---|---|---|
| absorbing slab, sigma_t 0.5 x 2 m | 0.36786 | exp(-1) = 0.36788 |
| exponential height fog, slanted ray | 0.19270 | 0.19261 |
| white furnace, slab tau 0.25, uniform white env, g = 0 (transmitted + single scatter) | 0.93367 | 0.93393 |
| same slab as a `.npy` grid (marching path) | 0.93381 | 0.93393 |
| same slab, g = 0.7 | 0.958 | must lie in (0.934, 1] |

`python3 tests/volumes_robust.py`: malformed volume entries warn and are skipped (no crash), every preset builds, the grid
generators return sane arrays, all presets overlapping in one scene render finite, same seed gives an identical image.

Gallery (`python3 tests/volumes_gallery.py --render`; scenes are `tests/volumes_<name>.json`, 480x320, 12 spp, denoised):

| image | scene | shows |
|---|---|---|
| `out/volumes_shafts.png` / `volumes_shafts_dn.png` | `tests/volumes_shafts.json` (hand-written, primitives only) | spot light through 6 slats in uniform haze, raw 12 spp and denoised: shafts + shadow gaps |
| `out/volumes_godrays.png` | `god_rays` preset + slatted occluder + m1911 | shafts falling across the pistol, striped floor |
| `out/volumes_plume.png` | `smoke_plume` (default `method="grid"`) | curling smoke column from the muzzle, side + rim lit, shadow on the floor |
| `out/volumes_plume_procedural.png` | `smoke_plume`, `method="procedural"` | core-baked plume shape + detail noise |
| `out/volumes_wisps.png`, `volumes_wisps_procedural.png` | `smoke_wisps` | thin rising streak / ribbon sheets |
| `out/volumes_gunsmoke.png` | `gun_smoke` | thin curl hanging at the muzzle |
| `out/volumes_steam.png` | `steam` | soft white multiple-scattered puff |
| `out/volumes_mist.png` | `ground_mist` | patchy mist with holes around the pistol |
| `out/volumes_dry_ice.png` | `dry_ice` | dense billowing floor fog |
| `out/volumes_dust.png` | `dust_cloud` | tan puff casting a shadow |
| `out/volumes_fire.png` | `fire` | blackbody flame, warm light + shadow on pistol and floor, glow halo |
| `out/volumes_embers.png` | `embers_glow` | emissive ember bed with up-light |
| `out/volumes_fog.png` | `fog` + point light | thick fog, halo around the lamp |
| `out/volumes_underwater.png` | `underwater` + sun | teal absorption, red removed first |
| `out/volumes_cloud.png` | `cloud` + sun + gradient sky | white cumulus (multiscatter 1) |

Measured (private build, 2 threads; CPU seconds because the machine is shared):
* Shaft scene 240x160, raw, against a 256 spp reference (`tests/volumes_converge.py`): per-pixel relative RMSE 0.385 at
  8 spp and 0.280 at 16 spp; over 4x4 pixel blocks 0.094 and 0.069; means agree to 0.2% (unbiased). 0.3 s / 0.6 s CPU.
* Shaft scene 480x320 at 12 spp: about 1.2-1.5 s CPU. Ground mist filling half the frame around the 62k-triangle pistol,
  480x320, 12 spp: about 6 s CPU.

## 5. Known gaps

* Single scattering + octave approximation only: no true multiple scattering (would need the integrator to treat a
  volume event as a path vertex). `multiscatter` is artistic and not energy conserving: a thick white medium under
  uniform lighting can come out up to ~2x too bright at `multiscatter: 1`. With `multiscatter: 0` the energy tests above hold.
* Heterogeneous transmittance uses jittered marching, not ratio tracking: smooth and denoiser friendly, with a small
  step bias for features finer than the step (`step_scale` < 1 reduces it). Uniform/height fog is exact.
* Area lights are sampled with next-event estimation only (no phase-function sampling), so a large emitter INSIDE dense
  smoke is noisier than a point/spot light.
* Volume emission lights surfaces only through bounce rays (noisy for small flames): the `fire`/`embers_glow` presets add a
  companion light and set `emission_visibility: "camera"`.
* Camera rays are recognised by their origin (camera position within the lens radius). Behind a `camera_invisible` or
  cut-out surface the integrator currently restarts the segment at the ray origin.
* No motion blur / per-frame simulation: animate with `time`, `noise_speed`, `wind` and `seed`.
* The denoiser has no volume-specific guide, so it softens fine smoke detail at low spp; `detail_noise` survives better
  at 32+ spp.
