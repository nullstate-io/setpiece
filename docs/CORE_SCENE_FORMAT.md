# Core scene format (low level)

`build/setpiece_core render scene.json` renders exactly what the JSON says: no presets, no auto-framing. The Python front
end (`setpiece` package) resolves a friendly high-level description into this format. World: metres, Z up, right-handed.
All colours linear RGB. Unknown keys are ignored (procedural layers warn about unknown parameter names).

```jsonc
{
  "render": { "width": 1800, "height": 1200, "spp": 16, "min_spp": 4, "adaptive": 0.03,   // adaptive: relative noise target, 0 = fixed spp
              "max_depth": 6, "transmission_depth": 32, "clamp": 8.0, "seed": 1, "threads": 2,
              "time_limit": 0, "transparent_bg": false, "denoise": "auto" },               // "none" disables the built-in denoiser
  "camera": { "type": "persp",            // or "ortho" (+ "ortho_height": metres)
              "pos": [x,y,z], "target": [x,y,z], "up": [0,0,1], "roll": 0,
              "fov": 24,                  // vertical degrees; or "focal_mm": 85 (+ "sensor_height_mm": 24)
              "fstop": 4.0,               // depth of field (needs focal_mm or fov); or "aperture": lens radius in metres; omit = pinhole
              "focus_dist": 1.2,          // or "focus_point": [x,y,z]; default = distance to target
              "blades": 9, "blade_rotation": 0, "shift": [0, 0], "clip_near": 0 },
  "clip_plane": { "point": [x,y,z], "normal": [nx,ny,nz] },   // section view: everything on the +normal side is removed, closed solids are capped
  "textures": [ { "file": "wood.png" } ],                      // referenced by index from procedural layer parameters
  "materials": [ {
      "name": "walnut",                   // a material with the same name as a GLB material REPLACES it
      "base": [r,g,b], "metallic": 0, "roughness": 0.5, "specular": 1, "specular_tint": [1,1,1], "ior": 1.5,
      "transmission": 0, "absorption_color": [1,1,1], "absorption_dist": 0.01,   // glass: colour reached after absorption_dist metres
      "anisotropy": 0, "aniso_dir": [1,0,0], "clearcoat": 0, "clearcoat_roughness": 0.03,
      "sheen": 0, "sheen_tint": [1,1,1], "sheen_roughness": 0.5,
      "subsurface": 0, "sss_radius": [r,g,b],                                     // mean free path in metres per channel
      "thin_film": 0, "thin_film_ior": 1.38,                                      // nm; lens coatings, oil, heat tint
      "emission": [r,g,b], "emission_strength": 1, "opacity": 1,
      "thin": false, "shadow_catcher": false, "no_shadow": false, "camera_invisible": false,
      "procs": [ { "type": "<layer name>", "<param>": value_or_array, ... } ]     // up to 6 procedural layers, applied in order
  } ],
  "models": [ { "file": "model.glb",                       // relative to the scene file or absolute
                "transform": [16 numbers, row-major 4x4],  // optional
                "material": "name",                        // optional: one material for the whole file
                "material_map": { "gltf material name": "scene material name" },
                "nodes": { "node_name": { "transform": [16 numbers], "hide": false, "material": "name" } } } ],   // per-part overrides (exploded views)
  "primitives": [ { "type": "plane", "pos": [x,y,z], "size": [sx,sy], "yaw": 0, "material": "floor" },
                  { "type": "cyc", "pos": [x,y,z], "yaw": 0, "width": 6, "depth": 2, "front": 3, "height": 3, "radius": 0.8, "material": "paper" },
                  { "type": "sphere", "pos": [x,y,z], "radius": 0.1, "material": "m" },
                  { "type": "box", "pos": [x,y,z], "size": [sx,sy,sz], "yaw": 0, "material": "m" } ],
  "lights": [ { "type": "rect", "name": "key", "pos": [x,y,z], "target": [x,y,z], "size": [w,h], "color": [1,1,1], "power": 100,
                "spread": 1.0, "roll": 0, "camera_visible": false, "reflect_visible": true },
              { "type": "disk",   "pos": .., "target": .., "radius": 0.3, "power": 100 },
              { "type": "sphere", "pos": .., "radius": 0.1, "power": 100 },
              { "type": "point",  "pos": .., "radius": 0.0, "power": 100 },
              { "type": "spot",   "pos": .., "target": .., "cone": 45, "blend": 0.15, "radius": 0.0, "power": 100 },
              { "type": "sun",    "dir": [dx,dy,dz], "angle": 0.53, "irradiance": 3.0, "color": [1,0.96,0.9] } ],   // dir = direction the light travels
  "env": { "type": "color" | "gradient" | "hdr" | ...procedural types (see `setpiece_core` docs / lights.c),
           "color": [r,g,b], "top": [..], "bottom": [..], "file": "studio.hdr", "strength": 1.0, "rotation": 0,
           "background": { "mode": "env" | "color" | "gradient" | "transparent", "color": [..], "top": [..], "bottom": [..] } },
  "volumes":   [ ... see volume.c header comment ... ],
  "particles": { ... see particles.c header comment ... },
  "post": { "exposure": 0.0, "auto_exposure": false, "auto_key": 0.18, "tonemap": "agx" | "aces" | "filmic" | "linear",
            "contrast": 1, "saturation": 1, "temperature": 0, "tint": 0, "bloom": 0, "bloom_threshold": 1, "bloom_radius": 0.02,
            "glare_streaks": 0, "vignette": 0, "chromatic_aberration": 0, "grain": 0, "sharpen": 0, "lift": [0,0,0], "gain": [1,1,1] },
  "output": { "image": "out.png", "prefix": "out/aov/shot1", "stats": "out/shot1.stats.json" }
}
```
Light `power` is in watts of radiant flux with Blender-like conventions (rect/disk/sphere: radiance = power / (area·π);
point/spot: intensity = power / 4π). A 1 m softbox 2 m from the subject at ~100 W is a sensible key at exposure 0.

Commands: `render` (integrate → denoise → post → PNG), `integrate` (writes AOVs only), `post scene.json [beauty.npy]`
(re-runs post from saved AOVs, optionally with a replaced beauty buffer: re-expose or re-grade in milliseconds),
`info model.glb`, `procs` (JSON list of procedural layers and parameters).

AOVs written when `output.prefix` is set, as NumPy `.npy` float32 (H×W or H×W×3): `<prefix>.beauty.npy` (linear radiance),
`.alpha`, `.albedo`, `.normal` (world), `.depth` (metres along the view axis, 0 = background), `.variance`, `.nsamples`,
and `.objid` (int32 index into `object_names` of the stats JSON, -1 = background).

## Section, AOV and time-limit keys
- Material keys: `"no_clip": true` (the section plane does not cut this material: use it on stage/backdrop materials),
  `"cap_material": "<scene material name>"` (material shown on the section-plane cap of solids made of this material,
  e.g. bare aluminium under black anodizing; default: the material itself).
- AOV `<prefix>.backface.npy`: fraction of first hits on back faces. `setpiece_core denoise scene.json` writes `<prefix>.beauty_dn.npy`.
- `render.time_limit` (seconds) is honoured inside the sample loop; `render.width/height` are validated (1..32768, ≤ 400 MP).

## Progressive time limit, cap material, denoise cache
- `render.time_limit` is progressive: with a limit set the core makes passes over the whole frame (1, 1, 2, 4, 8, 8, ...
  samples per pixel) and stops between/inside passes when the time is up, so the image is evenly sampled:
  "the best image in N seconds". The first pass (1 spp everywhere) always completes. Without a limit there is a single pass.
- `clip_plane.cap_material: "<scene material>"`: scene-wide material for section caps of opaque solids (glass and other
  transmissive materials keep their own; a per-material `cap_material` still wins).
- `render` and `post` cache the denoised beauty as `<prefix>.beauty_dn.npy`; `post` without a beauty override reuses it
  when it is newer than `<prefix>.beauty.npy`, so exposure/look changes are tone mapping only.
- AOVs: particle hits have `objid = -1` but `depth > 0` (background has depth 0).
