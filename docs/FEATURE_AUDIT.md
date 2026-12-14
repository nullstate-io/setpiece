# Feature audit (version 0.2.0)

Every named feature was run once, on its default settings, and checked. This page records what happened, what was
broken and fixed during the audit, and what is weak and still open. Run it yourself:

```sh
python3 scripts/audit.py            # everything, about 5 minutes on 2 cores
python3 scripts/audit.py --quick    # without the 316 material presets, about 3.5 minutes
```

It writes `out/audit/AUDIT.md`, `out/audit/audit.json` and one contact sheet per family. The sheets from this run
are in [`GALLERY.md`](GALLERY.md).

## Result

**507 features rendered in 268 seconds. 0 failed. 0 ended with a QA error.**

| family | features | failed | QA errors | clean / with warnings | seconds |
|---|---|---|---|---|---|
| shots | 18 | 0 | 0 | 17 / 1 | 16 |
| stages | 23 | 0 | 0 | 12 / 11 | 20 |
| lighting rigs | 30 | 0 | 0 | 15 / 15 | 26 |
| environments | 25 | 0 | 0 | 4 / 21 | 16 |
| looks | 22 | 0 | 0 | 19 / 3 | 19 |
| tone mappers | 8 | 0 | 0 | 8 / 0 | 7 |
| atmosphere effects | 15 | 0 | 0 | 7 / 8 | 28 |
| particle effects | 21 | 0 | 0 | 18 / 3 | 23 |
| built sets | 11 | 0 | 0 | 4 / 7 | 13 |
| sample and showcase subjects | 8 | 0 | 0 | 5 / 3 | 8 |
| assembly features | 10 | 0 | 0 | 7 / 3 | 21 |
| material presets | 316 | 0 | 0 | not QA-checked | 65 |

What each cell is checked for:

- the render succeeds and writes an image;
- no warning says a name was not understood (`unknown_*`, `name_corrected`, `*_failed`);
- the image is finite, not black and not flat;
- for stages, looks, atmosphere and particle effects: the image differs from the same scene without the feature,
  so a feature that silently does nothing fails;
- the QA report has no error.

"Failed" means one of the first four. The warnings are almost all brightness notes: 64 of them say a cell is brighter
or darker than QA's target for its mood, which is the expected result of trying 30 rigs and 25 environments on one
subject. QA reports them and leaves the image alone unless the subject is clipped or buried.

Also run for this release, outside the script:

| what | result |
|---|---|
| every command (`render`, `quick`, `regrade`, `check`, `info`, `materials`, `sheet`, `turntable`, `doctor`, all 15 `spec` topics, `--dry-run`, `--time-limit`, a YAML scene, the error message for a misspelt key) | all work |
| the MCP server, end to end | 118 of 118 checks |
| the 20 example scenes and the 22 showpiece scenes | all validate; the three hero scenes re-render to the same pictures as before the rename |
| every scene block and command in the docs | all resolve (`tests/ux_docs_commands.py`) |
| the test suite | see [`TESTING.md`](TESTING.md) |

## Broken, found by the audit, fixed

| what was wrong | how it showed | fix |
|---|---|---|
| A second particle effect in a scene was dropped silently | `sparks` + `dust_motes` rendered only sparks | every particle effect becomes its own set; three effects in one scene are in the test suite |
| QA "corrected" lighting it was asked for | sky environments darkened by a stop and tinted, `white_void` turned grey, low-key rigs brightened | exposure is auto-fixed only for real clipping or a buried subject; daylight environments are not colour casts |
| Light reflections on polished metal counted as blown-out surfaces | the gold cat ended as a QA error after two darkening rounds | clipped pixels on polished metal count as specular |
| `GLASS_BLACK` re-traced the camera again and again | a standard render of the camera traced the full image twice and still ended in error | one depth fix, then a warning; the scout pass remembers that the fix was tried |
| A subject in the `museum_vitrine` set was reported as an empty render | QA error `RENDER_EMPTY` | reported as `VIEW_BEHIND_GLASS`, a warning |
| Macro crops failed on background separation | `detail_grid` cells ended in QA errors | separation is not judged in macro crops; the grid result now has `status` and `next` |
| Noise under a time limit was an error | `--time-limit 5` at standard exited with code 3 | reported as expected for the budget |
| Smoke, steam, fire and dust effects were outside the frame | six atmosphere effects changed almost nothing in a hero shot | anchored to the subject's box instead of its bounding sphere, and the default view widens |
| The BVH test did not link after the rename | `accel` failed in the full test run | build flags corrected |

The first run of the script, with automatic fixing switched off to see the raw defaults, showed 29 QA errors. With
the fixes above and automatic fixing on, as a caller gets it, it shows none.

## Weak, verified, still open

These work and are in frame, and do not look as good as their names promise. Details and workarounds are in
[`KNOWN_ISSUES.md`](KNOWN_ISSUES.md).

- **Barely visible at defaults**: `gun_smoke`, `fireflies`, `bubbles`, `dust_settled`, `scatter`, `smoke_puffs`.
  Each changes less than 1 % of the image on average.
- **Stylised, not photographic**: `fire`, `embers_glow`.
- **Hides the subject by default**: `cloud`.
- **Stages**: `plinth_museum` shows no plinth, `wood_table` shows end grain, `marble_table` veins are coarse.
- **Rig**: `backlit_silhouette` shows the edge of its backdrop.
- **Materials**: the tinted glass and gem presets are black on a solid as thick as the test figure.
- **Denoising at draft**: Open Image Denoise invents fine texture at 6 samples; without it the built-in filter is
  blotchy.

## What the audit does not cover

- It checks that features work and are visible, not that they are beautiful. The contact sheets exist so that a
  person can judge that.
- Each feature is tested alone on one subject. Combinations are covered only by the ten "assembly features" cells.
- Material presets are rendered at preview quality without QA.
- Options of each feature beyond the defaults are covered by the unit tests and the fuzz set, not here.
