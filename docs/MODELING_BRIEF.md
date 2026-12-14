# Modelling conventions

How to build a model that Setpiece renders well, and how the showcase models in `models/` were made. Setpiece renders
any GLB; following these conventions unlocks automatic materials, exploded views, sections and correct glass.

## Conventions for every model
- Real-world scale. Final files are GLB (glTF binary), in **metres**, glTF Y-up (Sculta does this for you:
  Sculta is Z-up and its exporter converts). In modeling coordinates: **Z up**. Setpiece loads GLB and converts back to Z-up,
  so modelling coordinates are what the renderer sees.
- One GLB node per physical part, named `group_part` in snake_case (e.g. `upper_carry_handle`, `lens_focus_ring`,
  `glass_element_3`). The renderer can move parts by name (exploded views), so parts must be whole objects,
  including the portions normally hidden inside other parts.
- Materials: give every part a glTF material with a **descriptive name** (e.g. `anodized_black`, `parkerized_steel`,
  `glass_optical`, `leatherette`, `chrome`, `brass`, `rubber_black`, `paint_white_fill`, `marble_carrara`, `walnut`).
  Setpiece maps material names to its presets; the colours in the file are only a fallback. Reuse the same name for
  the same finish. Parts with different finishes must be different nodes.
- Meshes must be closed (watertight) solids with outward normals. This is essential for glass (refraction) and
  matters for everything else. Parts may overlap/embed into each other EXCEPT glass: a glass part must not touch or
  intersect any other glass part; leave an air gap of at least 0.05 mm, and sit glass in its seat with ≥0.02 mm
  clearance or a clean shallow overlap into opaque metal only at the rim.
- A `manifest.json` next to the GLB is optional and helps exploded views: `{ "name":..., "units":"m", "up":"Z", "bbox_mm":[...],
  "parts":[{"node":"...", "group":"...", "material":"...", "note":"..."}], "explode_hints": {...optional...} }`.
- Text/engraving: no real-world brand names or logos. Model designations of historical military hardware and
  generic markings are fine.

## Sculta (CAD-style modeller) cheat sheet
Sculta is a headless polyhedral CSG engine driven by a small text DSL. It is good at hard-surface work
(profiles, lathes, lofts, booleans) and weak at organic shapes.

```
npm install sculta-3d
S="node node_modules/sculta-3d/bin/sculta.mjs"
$S eval --scene --critique file.sculta              # build + per-part stats (watertight? volume, bbox)
$S eval --scene --out model.glb file.sculta         # export GLB (one node per top-level named part)
$S render --scene --view quad --size 1000 --out q.png file.sculta   # views: quad iso front back left right top
$S spec ; $S spec --topic deform|curves|remesh|scene|uv   # DSL reference
```
Read `node_modules/sculta-3d/SKILL.md` first (full DSL), then look at the worked example
`models/samples/src/m1911.py` (a Python script that GENERATES the `.sculta` text; do it this way, it lets you
compute profiles, arcs and arrays in Python) and its output `models/samples/src/m1911.sculta`.
Sculta's own `render` is a flat-lit preview: fine for checking shape. In Sculta's `front` view the camera is at -Y
looking toward +Y.

Lessons from building the showcase models:
- A top-level assignment `name = ...` becomes a part/node named `name`. Names starting with `_` are helpers, not exported.
  A part gets its material from `| mat("material_name", color=(r,g,b), metallic=.., roughness=..)`.
- `extrude2d(profile_pts, a, b, holes=[...])` extrudes an (x,y) polygon along Z from a to b. To draw a side profile
  in (x,z) and extrude across Y: `extrude2d(p, a, b) | rot(90,0,0)` (note: this maps the extrusion range to y in [-b,-a]).
- `revolve([(r,z),...], segs=64)` lathes a profile around Z. `loft([(z, [(x,y),...]), ...], segs=N)` skins sections,
  but RESAMPLES every section to N evenly spaced points (max ~128), so sharp section features get softened.
- `cut(tool, at=[(x,y,z), ...])` subtracts the same tool at many positions in one operation. BATCH your cuts like this:
  dozens of separate `| cut(...)` on a curved body can take minutes; one batched cut takes seconds.
- `bevel(sharp, r)` / `bevel(all, r)` work on simple convex-ish solids and frequently FAIL or make a mess on bodies
  with many cuts. Bevel early (before detail cuts), or make chamfers with explicit rotated-box cuts.
- `rot(rx,ry,rz)` rotates about the origin, so rotate BEFORE `move(...)`. `box(w,d,h, at=(x,y,z))` is centred at `at`.
  `cyl(r, h, axis=x|y|z, segs=N, at=...)`, `sphere(r)`, `torus(R, r)`, `pipe(r_out, r_in, h)`, `cone(r1, r2, h)`,
  `tube(points, r=...)`, `bezier(points, segs=N)`, `text3d("TXT", height=h, depth=d)` (check orientation and
  mirroring in a render: easy to get backwards), `scale`, `mirror`, `add`, `intersect`, `smooth(angle=deg)` (normals only).
- `remesh(voxel_size=...)` merges overlapping solids but does not blend/fillet them and it is slow.
- Comprehensions work for simple lists `[(x0 + d*i, y, z) for i in range(n)]`; nested/multi-`for` ones don't.
  Generate coordinate lists in Python instead.
- Keep each `.sculta` file's build under ~60 s. Split a big model across several files/GLBs if needed and list
  all GLBs in the manifest (Setpiece loads any number of GLBs into one scene).
- For geometry Sculta cannot make, build meshes with numpy/trimesh (`trimesh` is installed) and
  export GLB with trimesh (node names + material names as above; trimesh GLB is Y-up, so convert from Z-up).

## Checking a model in the renderer

```sh
python3 -m setpiece info model.glb                       # nodes, materials, size, how materials will be assigned
python3 -m setpiece quick model.glb --out out/check.png  # a draft hero shot with the QA report
python3 -m setpiece quick model.glb --shot exploded --out out/check_exploded.png
```

For organic shapes the two helpers used for the busts are `setpiece/sculpt.py` (signed-distance sculpting, meshed
with marching cubes) and `setpiece/meshsculpt.py` (brush-style sculpting on a mesh); `models/bust_a/sculpt_bust.py`
and `models/bust_b/sculpt_bust.py` are worked examples.
