# Gallery

Every image here was rendered by Setpiece on two CPU cores. The first group are finished showpieces; the sheets
after it show whole feature families side by side, so you can pick a preset by eye.

## Showpieces

Scenes in [`scenes/`](../scenes), models in [`models/`](../models).

| | |
|---|---|
| ![Camera hero](images/camera_hero.jpg) | ![Camera section](images/camera_section.jpg) |
| ![Camera exploded](images/camera_exploded.jpg) | ![Front element and coatings](images/camera_front_glass.jpg) |
| ![Top plate](images/camera_top_plate.jpg) | ![Rear with display](images/camera_rear.jpg) |
| ![M16A1 hero](images/m16_hero.jpg) | ![M16A1 exploded](images/m16_exploded.jpg) |
| ![Receiver detail](images/m16_detail.jpg) | ![M16A1 with haze and a light shaft](images/m16_atmosphere.jpg) |

![M16A1 catalogue profile](images/m16_profile.jpg)

| | | |
|---|---|---|
| ![Marble bust](images/bust_hero.jpg) | ![Profile](images/bust_profile.jpg) | ![Face](images/bust_face.jpg) |
| ![Museum gallery set](images/bust_gallery.jpg) | ![The second sculpt](images/bust_b_hero.jpg) | |

## Every feature, from the audit

These sheets are produced by `python3 scripts/audit.py`, which renders each named feature once at draft quality on
the sample pistol with its default settings. They show what you get with no tuning at all. A label starting with `!`
marks a cell whose QA report has an error. Results: [`FEATURE_AUDIT.md`](FEATURE_AUDIT.md).

**Shots (18)**
![Shots](images/audit/shots.jpg)

**Stages (23)**
![Stages](images/audit/stages.jpg)

**Lighting rigs (30)**
![Rigs](images/audit/rigs.jpg)

**Environments (25)**, on the mirror floor so the surroundings show
![Environments](images/audit/environments.jpg)

**Looks (22)**
![Looks](images/audit/looks.jpg)

**Atmosphere effects (15)**
![Volumes](images/audit/volumes.jpg)

**Particle effects (21)**
![Particles](images/audit/particles.jpg)

**Built sets (11)**
![Sets](images/audit/sets.jpg)

**Assembly features**: automatic explode, sections, hidden parts, two models in one scene, transparent background,
time limit, orthographic view, shallow depth of field, three effects at once
![Features](images/audit/features.jpg)

**All 316 material presets**, alphabetical, at preview quality
![Materials](images/audit/materials.jpg)

## Tuned sheets

These were composed by hand for the first release: each cell has a subject, stage and light chosen to show the preset
well, at 10 samples. They show what a preset can look like with a little care.

**Materials: metals**
![Metals](images/gallery/materials_metals.jpg)

**Materials: coatings and plastics**
![Coatings and plastics](images/gallery/materials_coatings_plastics.jpg)

**Materials: stone**
![Stone](images/gallery/materials_stone.jpg)

**Materials: wood, leather and fabric**
![Wood, leather and fabric](images/gallery/materials_wood_leather_fabric.jpg)

**Materials: glass and optics**
![Glass and optics](images/gallery/materials_glass_optics.jpg)

**Materials: displays and emitters**
![Displays and emitters](images/gallery/materials_displays_emissive.jpg)

**Materials: wear layers**
![Wear layers](images/gallery/materials_wear_layers.jpg)

**Particle effects**
![Particle effects](images/gallery/effects_particles.jpg)

**Atmosphere effects**
![Atmosphere effects](images/gallery/effects_volumes.jpg)

**Lighting rigs**
![Lighting rigs](images/gallery/lighting_rigs.jpg)

**Light styles and gobos**
![Light styles and gobos](images/gallery/light_styles_gobos.jpg)

**Environments**
![Environments](images/gallery/environments.jpg)

**Looks**
![Looks](images/gallery/looks.jpg)

**Stages and shots**
![Stages and shots](images/gallery/stages_shots.jpg)

**Sets**
![Sets](images/gallery/sets.jpg)

Presets that do not hold up are listed in [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md).
