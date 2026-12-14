# Setpiece cookbook

Short recipes. Every JSON block is a complete scene: save it as `scene.json` and run
`python3 -m setpiece render scene.json` from the repo root, or try it first with `--dry-run`. All of them resolve
(`python3 tests/ux_docs_commands.py` dry-runs every block and command in the docs). Sizes are kept small for
iteration: raise `size` and use `"quality": "standard"` for the keeper.

Models used: `m16`, `camera_body`, `camera_lens`, `bust_a` (under `models/`) and the pistol
`models/samples/m1911.glb`.

## Framing and views

**1. Zero-config hero**
```sh
python3 -m setpiece quick models/m16/m16.glb --size 900 --out out/cb_hero.png
```

**2. Catalogue profile on white (soft contact shadow, deep focus)**
```json
{"subject": "m16", "shot": "catalog_profile", "size": [1200, 500], "quality": "draft", "output": "out/cb_catalog.png"}
```

**3. Cut-out with alpha, shadow kept**
```json
{"subject": "m16", "shot": "catalog_profile", "stage": {"name": "transparent", "shadow": true},
 "size": [1200, 500], "quality": "draft", "output": "out/cb_cutout.png"}
```

**4. Copy space: push the subject right, leave the left third empty**
```json
{"subject": "camera_body", "shot": "hero", "view": {"offset": [0.18, 0], "fill": 0.55},
 "size": "wide", "quality": "draft", "output": "out/cb_copyspace.png"}
```

**5. Macro on one part (node regex), everything sharp**
```json
{"subject": "m16", "shot": "macro", "view": {"look_at": "barrel_front_sight_base", "dof": "deep"},
 "size": [900, 600], "quality": "draft", "output": "out/cb_macro.png"}
```

**6. Grid of detail crops**
```json
{"subject": "m16", "shot": "detail_grid",
 "view": {"targets": ["barrel_flash_hider", "barrel_front_sight_base", "barrel_gas_tube"]},
 "size": [1200, 800], "quality": "draft", "output": "out/cb_details.png"}
```

**7. Top-down flat-lay on a bench**
```json
{"subject": "models/samples/m1911.glb", "shot": "top_down", "stage": "bench_dark", "lighting": "top_down_soft",
 "size": [900, 600], "quality": "draft", "output": "out/cb_flatlay.png"}
```

**8. Long thin subject: wide strip, broadside, slightly raised**
```json
{"subject": "m16", "shot": "three_quarter", "view": {"azimuth": "broadside", "azimuth_offset": 20, "elevation": 12, "fill": 0.92},
 "size": [1600, 600], "quality": "draft", "output": "out/cb_long.png"}
```

**9. Two models in one frame (they keep their modelled arrangement)**
```json
{"subject": ["models/camera_body/camera_body.glb", "models/camera_lens/camera_lens.glb"], "shot": "hero",
 "view": {"azimuth": 40, "fill": 0.75}, "size": [900, 600], "quality": "draft", "output": "out/cb_camera.png"}
```

## Materials

**10. Find a preset, then assign it by GLB material name**
```sh
python3 -m setpiece materials walnut
python3 -m setpiece info models/samples/m1911.glb
```
```json
{"subject": "models/samples/m1911.glb", "materials": {"parkerized.*": "parkerized_worn", "walnut": "walnut_oiled"},
 "size": [900, 600], "quality": "draft", "output": "out/cb_materials.png"}
```

**11. Tweak one parameter of a preset**
```json
{"subject": "models/samples/m1911.glb",
 "materials": {"walnut": {"preset": "walnut_oiled", "override": {"roughness": 0.35}}},
 "size": [900, 600], "quality": "draft", "output": "out/cb_override.png"}
```

**12. Material by node name (one part only)**
```json
{"subject": "m16", "materials": {"node:^barrel_flash_hider$": "steel_fire_blue"},
 "shot": "macro", "view": {"look_at": "barrel_flash_hider"}, "size": [900, 600], "quality": "draft", "output": "out/cb_node.png"}
```

**13. One finish for everything (clay / chrome study)**
```json
{"subject": "m16", "auto_materials": false, "materials": {"*": "wireframe_clay"},
 "shot": "three_quarter", "size": [900, 600], "quality": "draft", "output": "out/cb_clay.png"}
```

## Light and mood

**14. Low-key metal with rim lights**
```json
{"subject": "m16", "shot": "low_angle", "stage": "seamless_black", "lighting": {"rig": "product_dark", "intensity": 1.2},
 "look": "product_dark", "size": [1200, 600], "quality": "draft", "output": "out/cb_lowkey.png"}
```

**15. Polished metal: give it something to reflect**
```json
{"subject": "models/samples/m1911.glb", "auto_materials": false, "materials": {"*": "chrome"},
 "stage": "infinite_white", "lighting": "light_tent", "look": "catalog_white",
 "size": [900, 600], "quality": "draft", "output": "out/cb_chrome.png"}
```

**16. Glass and lenses**
```json
{"subject": "camera_lens", "shot": "glamour_glass", "size": [900, 600], "quality": "draft", "output": "out/cb_glass.png"}
```

**17. Marble bust, Rembrandt light**
```json
{"subject": "bust_a", "shot": "portrait", "lighting": "rembrandt", "look": "museum",
 "size": [640, 800], "quality": "draft", "output": "out/cb_bust.png"}
```

**18. Custom backdrop colour**
```json
{"subject": "camera_body", "stage": {"name": "seamless_grey", "color": [0.55, 0.12, 0.08]}, "lighting": "softbox_key",
 "size": [900, 600], "quality": "draft", "output": "out/cb_backdrop.png"}
```

**19. Museum plinth**
```json
{"subject": "bust_a", "shot": "portrait", "stage": {"name": "plinth_museum", "height": 1.0}, "lighting": "museum_spot",
 "size": [640, 800], "quality": "draft", "output": "out/cb_plinth.png"}
```

## Sets (built 3D environments)

**20. Workshop bench**
```json
{"subject": "models/samples/m1911.glb", "shot": "bench_flatlay", "set": "workshop_bench", "view": {"fill": 0.45},
 "size": [1000, 667], "quality": "draft", "output": "out/cb_workshop.png"}
```

**21. Bust in a gallery**
```json
{"subject": "bust_a", "shot": "portrait", "set": "museum_gallery", "view": {"fill": 0.5},
 "size": [640, 800], "quality": "draft", "output": "out/cb_gallery.png"}
```

**22. Outdoor ground, snow variant**
```json
{"subject": "camera_body", "shot": "hero", "set": "snow", "size": [900, 600], "quality": "draft", "output": "out/cb_snow.png"}
```

## Assemblies

**23. Exploded view (manifest hints or radial)**
```json
{"subject": "camera_lens", "shot": "exploded", "size": [1200, 600], "quality": "draft", "output": "out/cb_exploded.png"}
```

**24. Exploded with explicit groups (metres, model space)**
```json
{"subject": "models/samples/m1911.glb", "shot": "exploded",
 "explode": {"groups": {"slide|.*sight": [0, 0, 0.05], "barrel|bushing|plug": [0.06, 0, 0.02], "mag_.*": [0, 0, -0.05]}},
 "size": [900, 600], "quality": "draft", "output": "out/cb_exploded_groups.png"}
```

**25. Capped section, cut plane moved 4 mm off centre**
```json
{"subject": "camera_lens", "shot": "section", "section": {"axis": "x", "offset": 0.004},
 "size": [900, 600], "quality": "draft", "output": "out/cb_section.png"}
```
Caps are a light neutral matte by default (glass keeps its own material). Another cap finish, or the solids' own:
```json
{"subject": "models/samples/m1911.glb", "shot": "section", "section": {"axis": "auto", "cap": "paint_matte_red"},
 "size": [900, 600], "quality": "draft", "output": "out/cb_section_red.png"}
```
```json
{"subject": "models/samples/m1911.glb", "shot": "section", "section": {"axis": "auto", "cap": false},
 "size": [900, 600], "quality": "draft", "output": "out/cb_section_own.png"}
```

## Effects

**26. Haze with light shafts and dust**
```json
{"subject": "models/samples/m1911.glb", "stage": "seamless_black", "lighting": "window_blinds", "look": "product_dark",
 "effects": [{"type": "god_rays", "density": 0.6}, {"type": "dust_motes", "amount": 0.5, "size": 0.6}],
 "size": [800, 534], "quality": "draft", "output": "out/cb_shaft.png"}
```

**27. Spark shower**
```json
{"subject": "models/samples/m1911.glb", "stage": "bench_dark", "lighting": "product_dark", "look": "product_dark",
 "effects": [{"type": "grinder_sparks"}], "size": [800, 534], "quality": "draft", "output": "out/cb_sparks.png"}
```

**28. Night, ground mist**
```json
{"subject": "m16", "shot": "low_angle", "stage": "concrete_floor", "lighting": "moonlight", "look": "night_blue",
 "effects": [{"type": "ground_mist"}], "size": [1000, 500], "quality": "draft", "output": "out/cb_night.png"}
```

## Iterating without re-tracing

**29. Keep the AOVs, then re-grade in seconds**
```sh
python3 -m setpiece render examples/ux_pistol_bench_lowkey.json --out out/cb_bench.png
python3 -m setpiece regrade out/cb_bench.png --exposure +0.5 -o out/cb_bench_bright.png
python3 -m setpiece regrade out/cb_bench.png --look filmic_warm -o out/cb_bench_warm.png
python3 -m setpiece regrade out/cb_bench.png --look noir --set vignette=0.5 -o out/cb_bench_noir.png
python3 -m setpiece sheet out/cb_bench.png out/cb_bench_bright.png out/cb_bench_warm.png out/cb_bench_noir.png -o out/cb_bench_sheet.png
```

**30. Diagnose and repair exposure from QA alone**
```sh
python3 -m setpiece render examples/ux_pistol_too_dark.json --out out/cb_dark.png
python3 -m setpiece check out/cb_dark.png
python3 -m setpiece regrade out/cb_dark.png --apply-qa -o out/cb_dark_fixed.png
```

**31. Turntable video and a contact sheet of its frames**
```sh
python3 -m setpiece turntable examples/ux_pistol_warm_turntable.json --frames 12 --fps 12 -o out/cb_turn.mp4
python3 -m setpiece sheet out/cb_turn.mp4.frames/frame_0000.png out/cb_turn.mp4.frames/frame_0003.png out/cb_turn.mp4.frames/frame_0006.png out/cb_turn.mp4.frames/frame_0009.png -o out/cb_turn_sheet.png
```

**32. Clean draft for judging fine texture (OIDN when installed)**
```json
{"subject": "camera_body", "shot": "macro", "view": {"look_at": "body_covering"},
 "quality": {"preset": "draft", "denoise": "oidn", "spp": 10}, "size": [900, 600], "output": "out/cb_texture.png"}
```

**33. The best image in N seconds (loaded machine, deadline)**
```sh
python3 -m setpiece quick models/samples/m1911.glb --size 900 --time-limit 10 --out out/cb_timed.png
```
```json
{"subject": "m16", "shot": "hero", "time_limit": 20, "size": [1200, 600], "quality": "draft", "output": "out/cb_timed_m16.png"}
```
The core makes progressive whole-frame passes and stops on time (11.4 s wall for the first command, 9 spp reached).

**34. Hide parts, add one light to a rig**
```json
{"subject": "m16", "shot": "catalog_profile", "hide": ["^sling_"],
 "lighting": {"rig": "product_white", "add": [{"type": "spot", "pos": [0.6, -0.8, 0.9], "target": [0.5, 0, 0.13], "cone": 25, "power": 30}]},
 "size": [1200, 500], "quality": "draft", "output": "out/cb_hide_add.png"}
```

**35. Validate a scene, or a whole folder of scenes, without rendering**
```sh
python3 -m setpiece render examples/02_catalog_profile.json --dry-run
python3 tests/ux_names_sweep.py
```
