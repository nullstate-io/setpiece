# Changelog

## 0.3.1 (2026-12-22)

### Fixed

- **Auto-fix no longer blows out the backdrop.** The `SEPARATION_LOW` fix added a rim light and lightened the backdrop
  material at full strength at the same time, so the backdrop was brightened twice. The rim's light on the floor is now
  estimated first, and the material is lifted only by what is still missing and never into clipping.
- **Lightening a backdrop keeps its hue.** Channels were clamped one by one, which turned a dark brown table yellow.
- **QA catches a blown-out backdrop.** `EXPOSURE_BACKGROUND_BLOWN` now warns above 20 % clipped background and is an
  error above 35 % (it was a warning above 50 %, and silent next to any other exposure finding). High-key moods and
  light backgrounds are still exempt. Scenes with a mostly clipped backdrop that used to pass can now return `qa_errors`.
- An automatic fix that causes that error is reverted, even when it clears the finding it was made for.

## 0.3.0 (2026-12-15)

### Faster on Apple silicon

- **NEON kernels on ARM64.** The 8-wide BVH traversal kernel and the noise gradients, AVX2-only until now, also run
  on NEON (`core/sp_neon8.h` gives ARM64 the 8-wide operations the kernel is written in, so there is still one
  kernel). Tracing is 35 to 50 % faster on an M5 Max; a 1800×1200 standard render takes 4 to 6.5 s with 18 threads.
  `-DSETPIECE_NO_NEON` selects the portable kernels. Images agree with the portable build to noise level.

### Changed

- **Every available core is used by default.** `SETPIECE_THREADS` used to default to 2 on every machine. It now
  defaults to the CPUs the process may use (the affinity mask on Linux, so a 2-core container still gets 2).
  Set `SETPIECE_THREADS=n` to leave cores free.
- A result with `status: qa_errors` whose scene has auto-fix switched off now says so in `next` and gives the
  flag that turns it on (`--set qa.rounds=2`). The showpiece hero scenes are such scenes when rendered below their
  own final quality (see `docs/KNOWN_ISSUES.md`).
- `setpiece doctor` shows which SIMD kernels the build uses on ARM64.

## 0.2.1 (2026-12-15)

Setpiece now builds, passes its tests and is benchmarked on macOS on Apple silicon (Mac Studio, M5 Max).

### Fixed

- **Crash on ARM64 with large models.** The BVH builder's portable path could index past its bin arrays under
  `-ffast-math`; macOS aborted with a stack-protector failure on the 2.0 M triangle bust. x86-64 was not affected.
- A killed front end no longer leaves `setpiece_core` running on macOS (Linux already had this through `prctl`).
- The noise lattice and the environment map lookup no longer overflow a signed int on huge coordinates (33 fuzz
  cases under UBSan on ARM64; images unchanged).
- `tests/run_all.sh`, `scripts/bench_quiet.sh` and `tests/bench_render.py` no longer need `/proc`.

### Changed

- `setpiece doctor` reports the chip, performance and efficiency cores and SIMD features on macOS, and explains an
  `oidn` wheel that is installed but cannot load (macOS: `brew install tbb`). `install.sh` prints the same.
- CI also runs on macOS (arm64).
- Documentation: `docs/INSTALL.md` has a macOS section, `docs/BENCHMARKS.md` the M5 Max numbers.

## 0.2.0 (2026-12-15)

The project is renamed from Limn to **Setpiece**: the package, the `setpiece` command, the core binary
(`setpiece_core`), the environment variables (`SETPIECE_*`) and the MCP server.

### Faster

- Standard and final quality now trace the full-size image once. Framing, focus, exposure, lighting and glass depth
  are checked and fixed on a small scout render first. Measured on 2 cores: a 1800×1200 standard render of the sample
  pistol went from 282 s to 49 s, the M16 from 210 s to 36 s.
- The render core is 10 to 24 % faster per sample: lattice noise with hoisted hash rounds and AVX2 gradients, a
  per-thread cache for the BSDF set-up, inline `fmaxf`/`fminf`, fewer probe rays at higher sample counts and none
  behind blurry bounces.
- Drafts are 1.2 to 2.4 times faster end to end (5 to 9 s at 900×600).

### Better pictures

- Intel Open Image Denoise is the default denoiser from draft quality up when the `oidn` package is installed, and
  the installer installs it. `"quality": {"denoise": "auto|oidn|builtin|none"}` chooses explicitly.
- Smoke, steam, fire and dust effects are anchored to the subject's real bounds and the default view widens to keep
  them in frame.

### Fixed

- A second (and third) particle effect in one scene was dropped without a warning. Any number now render together.
- QA no longer "corrects" lighting choices. Exposure is fixed automatically only when 2 % or more of the subject is
  clipped or the subject is buried in darkness; otherwise it is reported as a warning with the fix attached. Sky and
  daylight environments are no longer treated as colour casts.
- Reflections of lights on polished metal are no longer counted as blown-out surfaces (gold and chrome subjects were
  darkened by a stop).
- `GLASS_BLACK` no longer re-traces repeatedly for glass in front of a dark cavity: one depth fix, then a warning.
- A subject inside a display case is reported as `VIEW_BEHIND_GLASS` (a warning) and no longer as an empty render.
- Macro crops and the detail grid no longer fail on background separation, and the detail grid result carries
  `status` and `next` like every other result.
- Noise under an explicit `time_limit` is reported as expected and no longer as an error.

### New

- `scripts/audit.py` renders every shot, stage, rig, environment, look, tone mapper, effect, set and material preset
  once and checks each: 507 features, with one contact sheet per family.
- `docs/GUIDE.md`, `docs/FEATURE_AUDIT.md`, `docs/KNOWN_ISSUES.md`, `NOTICE.md`, a CI workflow, and
  `scripts/fetch_models.sh` for the two large bust models, which live on the `models` branch.
- The installer adds the rendering extras (QA, YAML, 3D sets, denoiser) by default.

### Changed behaviour to be aware of

- An automatic QA re-trace at full size now happens at most once, and only for an error. Noise at standard quality
  is reported with the sample count to ask for, not re-traced.
- Images that 0.1.0 would have darkened or brightened toward its exposure target are now left as rendered.

## 0.1.0 (2026-12-14)

First version, under the name Limn: C path tracer with a Python front end, 18 shots, 23 stages, 11 sets, 30 rigs,
25 environments, 316 material presets, 36 effects, 22 looks, QA with automatic fixes, and an MCP server.
