# Known issues

What is weak, wrong or missing in Setpiece 0.2.0. Each entry says how it shows and what to do about it. Entries
marked **verified** were reproduced in the feature audit for this release ([`FEATURE_AUDIT.md`](FEATURE_AUDIT.md));
entries marked **reported** come from the build log of the showcase scenes and were not re-tested.

## Limits by design

- **No image textures on models.** A GLB's material names, constant colours, metallic and roughness factors are read;
  its texture maps are not. Surface detail comes from the procedural material layers.
- **CPU only.** About 2 to 3.5 million rays per second on two cloud cores, 22 to 38 million on an 18-core M5 Max. A full-size standard render takes 35 seconds to
  2 minutes; atmosphere and glass cost more (see [`BENCHMARKS.md`](BENCHMARKS.md)).
- **Stills and turntables only.** No keyframe animation, no motion blur other than streaked particles.
- **Tested on Linux x86-64 and on macOS on Apple silicon** (an M5 Max; see [`INSTALL.md`](INSTALL.md), "macOS").
  Linux ARM64, Intel Macs and Windows have not been run.
- **The showpiece hero scenes are tuned for their own final settings and switch auto-fix off** (`"qa": {"rounds": 0}`).
  Rendered with `--quality draft` or `standard`, the camera hero reports `GLASS_BLACK` on the rangefinder window
  (status `qa_errors`): the lower presets cut the path depth and nothing raises it again. Add `--set qa.rounds=2` and
  it comes out `ok_with_warnings`; the result's `next` line says so.
- **Lower quality tiers render slightly darker than final** on some scenes (the bust hero: mean 65.6 at standard,
  70.5 at final, on a 0 to 255 scale). Judge exposure on the tier you will deliver.
- **The low-level scene format is barely validated.** The front end checks names, types and ranges and explains
  mistakes. The resolved core scene (`*.core.json`) given straight to `setpiece_core` accepts wrong types silently.

## Rendering

- **Without the `oidn` package, drafts are blotchy** (verified). The built-in denoiser posterises dark gradients and
  smooths fine texture at 6 samples. Install `oidn` (the installer does), or judge detail at `standard`.
- **Open Image Denoise invents plausible texture at draft sample counts** (verified). Checkering, knurling and
  engraving in a 6-sample draft are a guess. Use `standard` or a 1:1 crop to judge them.
- **Polished metal keeps speckle in reflections of lit floors at low sample counts** with the built-in denoiser
  (reported).
- **Tinted glass presets are black on thick solids** (verified). `glass_smoked`, `glass_amber`, `glass_green_bottle`,
  `glass_cobalt_blue`, `glass_red` and the gem presets absorb within 2 to 6 mm, which suits shells and thin parts.
  On a solid thicker than about 2 cm, raise `absorption_dist` with an `override`.
- **`steel_blued_matte` is too blue**, and the `catalog_white` look shifts warm metals toward olive (reported).
- **Marble veins are faint** on a white subsurface base at the preset strengths, and `sss_radius` softens detail more
  than its label suggests: 6 mm already softens eye sockets on a life-size bust (reported).
- **A rect light with `style: "softbox"` reflects as a hard-edged rectangle** in mirror-like surfaces; `umbrella` has
  the soft falloff (reported).
- **A section cap z-fights when the cut plane coincides with a model face** (reported: default section of the sample
  pistol, at the grip). Move the plane with `"section": {"axis": "y", "offset": 0.001}`.

## Effects

- **`fire` and `embers_glow` look stylised** (verified): a pale teardrop and a flat glowing patch. They light the
  scene correctly; they do not pass for photographs of flames.
- **`gun_smoke` is nearly invisible at its defaults** (verified). Give it a `source` at the muzzle, a dark backdrop
  and a back light, and raise `density`.
- **`smoke_plume`, `smoke_wisps` and `steam` start a little above the subject** rather than on it (verified). Set
  `source` to the exact point.
- **`cloud` is centred on the subject and hides it** (verified). Lift it with `"offset": [0, 0, 2]`.
- **`god_rays` with a gobo gives an even veil**, not separate shafts (reported). Shafts need a spot or sun partly
  blocked by real geometry.
- **`dust_motes` read as small solid spheres** in wide views at the default size (reported). Lower `size` and
  `amount`.
- **`bubbles` are sparse and `fireflies` small** at the defaults (verified). Raise `count`.
- **`droplets` on a mesh gather at edges** instead of covering the surface (reported).
- **Effects that sit on a mesh do not follow a rotated or scaled subject** (reported). They follow the drop to the
  floor only.
- **Atmosphere is expensive**: noisy fog plus a smoke plume costs up to 15 times the same frame without them
  (reported).

## Stages, rigs and sets

- **`plinth_museum` shows a table top, not a plinth** at hero framing (verified). Use the `museum_gallery` set, which
  has a real moulded plinth.
- **`wood_table` shows end-grain rings** like a tree stump, and `marble_table` veins are coarse for small subjects
  (verified).
- **`gradient_backdrop` bounces light like a white floor**, which fills shadows (reported). Use a dark seamless stage
  for contrast.
- **`backlit_silhouette` shows the edge of its glowing backdrop** at the top of a default hero frame (verified).
  Lower `view.elevation` or raise `view.fill`.
- **Low-key rigs light the default grey paper** (reported). `product_dark`, `rim_only` and `strip_pair` only look
  low-key on a dark stage such as `seamless_charcoal` or `gloss_black`.

## QA

- **One brightness target per mood.** QA compares exposure against a fixed target. Since 0.2.0 it only corrects real
  damage (2 % or more of the subject clipped, or the subject buried below a display value of 0.10) and reports
  everything else as a warning with the fix attached. A scene that should be brighter or darker than you got needs
  `post.exposure` or a rig `intensity`.
- **A subject behind glass is not measured** (verified, `museum_vitrine`). QA reports `VIEW_BEHIND_GLASS` and checks
  only the frame as a whole.
- **`GLASS_BLACK` fires on windows in front of dark cavities** (verified: the camera's viewfinder windows). The path
  depth is raised once, which costs one re-trace at draft; after that it is a warning.
- **Noise is not re-traced at standard quality.** `NOISE_*` warnings name the sample count to ask for.

## Showcase models

- **The M16A1 is a display model.** It has 100 separate external parts and no internal firing mechanism; dimensions
  are approximate and the surfaces are cleaner than a real rifle's.
- **The camera is an original design** (HALDEN R1, a fictional name), not a model of any real product.
- **The bust faces are stylised.** `bust_a` has harder facial planes than a Roman portrait; `bust_b` has more natural
  anatomy and less likeness.

## Code health

- **Sanitizer findings**: seven fuzz cases with absurd procedural parameters (1e30) trigger a signed-overflow report
  under UBSan. They wrap harmlessly in a normal build and are listed in `tests/fuzz_known.json`.
- **Determinism** is tested across thread counts on one machine, not across compilers or CPUs. Between Linux x86-64
  and macOS ARM64 the three hero scenes agree to noise level (mean difference of 0.2 in 255 for the bust at final
  quality against the image in `docs/images/`), not bit for bit.
- **UBSan under clang**: the sanitizer build switches `float-cast-overflow` off, because clang includes that check
  in `-fsanitize=undefined` and gcc does not, and the fuzz set converts 1e30 and NaN to int on purpose. One of the
  seven known cases (`proc_dots_all_huge`) passes on ARM64 and is reported as XPASS there.
