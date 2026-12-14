# Sets: built 3D environments (`setpiece/sets.py`)

A *stage* is a backdrop; a *set* is a place: walls with thickness, mouldings, furniture, props, practical lights and a
camera-safe zone, generated procedurally (numpy + trimesh) at real-world scale around the subject and cached as a GLB
under `assets/sets/` (one node per element, `set_*` material names, glTF Y-up, metres).

```jsonc
{"subject": "bust_a", "shot": "portrait", "set": "museum_gallery"}
{"subject": "m16", "shot": "catalog_profile", "set": {"name": "armory_rack", "mount_height": 1.3}}
{"subject": ["camera_body", "camera_lens"], "set": "desk_scene", "view": {"azimuth": 25, "elevation": 24}}
```
`"set"` replaces the stage. Without `"lighting"` the set's own practical lights are used (with it, your rig is added
on top; `"lights": false` in the set dict drops the practicals). Without `"environment"` the set's environment is used.
`setpiece spec sets [name]` lists sets and options; `python3 -m setpiece.sets [name]` prints the same. With a set, QA still
reports but automatic fixes are off by default (a set is lit and coloured by design); `"qa": {"rounds": 2}` turns them
back on. The result's `lighting` reads `set:<name>`; a camera outside the safe zone gives `set_camera_outside_safe_zone`.
Set GLB nodes are named `stage_set_<element>` (QA treats them as stage, never as subject), materials `set_<what>`:
override any of them inside the set dict: `"set": {"name": "museum_gallery", "materials": {"set_plinth_stone": "marble_nero"}}`
(preset name, `{preset, override}` or an inline core material; the result of `build_set` lists the names in `materials`).
Examples: `examples/set_*.json`.

## API
```python
from setpiece import sets
sets.list_sets()                      # {name: doc}
s = sets.build_set("museum_gallery", center, radius, floor_z, out_dir=None, view_dir=None, seed=1,
                   subject_size=[sx, sy, sz], plinth_height=1.0)
core_materials = sets.resolve_materials(s["materials"])
```
`center` / `radius`: subject bounding sphere; `floor_z`: its lowest z. The set puts its supporting surface (plinth top,
mat, shelf board, ground) exactly at `floor_z` under the subject, so the subject never moves (`subject_transform` is the
identity and names the support in `rests_on`). The open side of every set faces -Y (camera azimuth 0). With `view_dir`
(camera -> subject) and `yaw: "auto"` the set turns just enough to keep the camera inside `camera_hints.azimuth`.

Returned keys: `models` ([{file, transform}]), `primitives`, `materials` ({name, preset, override} or inline core
dicts), `lights` (core lights named `set_*`; watts already scaled by distance: about 5.4 W per m^2 of squared distance is
a full key for an area light, 22 for a spot), `env`, `volumes` (core fog boxes, optional), `effects` (high-level
suggestions such as haze / god_rays), `subject_transform`, `camera_hints` (azimuth and elevation ranges, `best`,
`max_distance`, `focal_mm`, `wall_clearance`, notes), `yaw`, `notes`, `warnings`, `stats` (triangles, nodes, glb path).

Common options: `subject_size` (bbox, far better than the sphere for long or flat subjects), `yaw` (degrees | "auto"),
`intensity`, `subject_files` ([(glb, 4x4 | None)]: `armory_rack` fits its cradles to the real underside of the mesh).

## Sets
| set | what you get | options |
|---|---|---|
| `museum_gallery` | plaster bay, arched niche + pilasters, cornice, skirting, herringbone oak (or checker marble), moulded plinth, window + skylight, track spots, rope posts, brass label | `plinth_height`, `floor`, `rope`, `ceiling` |
| `museum_vitrine` | glass case (thin glass, steel frame) on a dark cabinet, linen riser, 4 in-case LED spots | `base_height`, `floor` |
| `workshop_bench` | plank bench on steel frame, cutting mat, pegboard with tools, vise, pendant lamp | `vise` |
| `armory_rack` | slatted walnut wall panel, two padded brass cradles fitted to the subject, picture spots | `mount_height`, `cradle_positions`, `cradle_offset` |
| `photo_studio` | paper sweep on stands, key + fill softboxes (visible, reflect in the subject), V-flat, tripod; shooting table for small subjects | `table`, `paper_width`, `tripod` |
| `desk_scene` | walnut desk, leather mat, notebook + pen, coffee cup, books, window light from the left | - |
| `concrete_loft` | board-formed concrete wall, steel-mullioned window, polished concrete floor, beams, column; concrete block support | `support`, `plinth_height`, `sun` |
| `outdoor_ground` | fbm terrain flattened under the subject with a rising horizon rim, power-law rock scatter, sky | `variant` (desert, forest_floor, snow), `relief`, `rocks`, `sky` |
| `pedestal_spotlight` | black void, cylindrical pedestal, one spot and its pool of light | `pedestal`, `plinth_height` |
| `shelf_display` | walnut shelving 3 cells wide, subject alone in the lit centre cell, books and ceramics around | `shelf_height` |
| `marble_hall` (`roman_atrium`) | Tuscan columns with entasis, architraves, coffered ceiling, checker marble, sun stripes from an open colonnade | `plinth_height` |

Aliases `desert`, `forest_floor`, `snow` select the `outdoor_ground` variants.

## Generator kit (reusable; all return pieces `(V, F, N)` in Z-up metres)
`box` (chamfered), `cbox`, `lathe` (crisp or smooth profile corners; n=4 + `flat_sides` = square mouldings), `tube`,
`polyline_tube`, `sweep` (profile along a mitred XY path), `ribbon`, `arch_spandrel`, `heightfield` + `fbm`, `rock`,
`sphere`, `wall` (thick, rectangular openings), `window` (frame, mullions, sill, glass), `herringbone`, `planks`,
`tiles`, `plinth_square` / `plinth_round` / `plinth_profile`, `column`, `cornice_profile`, `skirting_profile`,
props `light_stand`, `tripod`, `softbox`, `book`, `cup`, `pen`, `rope_post`, `catenary`, `lamp_shade`;
`xf` transforms and `join` merges pieces.

## Conventions and limits
- Film-set construction: three walls, floor, usually a ceiling; the -Y side is open for the camera and lets a dim
  environment act as fill. Walls are 0.25-0.4 m thick, overlap each other and sink below the floor (no light leaks).
- Window panes and vitrine glass are `thin` + `no_shadow` so lights outside pass; windows are lit by a large rect light
  outside (camera-invisible) plus the environment background, so they read bright but are not the key.
- Wood grain follows each board (`wood` layer axis patched per material); stone uses the presets with subsurface off.
- Triangle counts: 0.6 k (pedestal) to 48 k (terrain, gallery with parquet); budget 300 k.
- `armory_rack` and `shelf_display` do not turn with the camera (fixed fit to the subject): stay within their azimuth range.
- Sets are built at human scale and grow for subjects above about 0.9 m radius; very small subjects simply sit in a big room.
- Test: `SETPIECE_THREADS=1 nice python3 tests/sets_smoke.py [set ...] [--subject bust|m16|m16_flat|camera] [--zoom 0.3] [--sheet]`.
