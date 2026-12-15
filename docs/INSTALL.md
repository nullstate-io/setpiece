# Installing Setpiece

Setpiece is a C path tracer (`core/` -> `build/setpiece_core`) driven by a Python front end (`setpiece/`, the `setpiece` command) and
an MCP server (`python3 -m setpiece.mcp_server`, see `docs/MCP.md`). Installation is: build one C binary, have two Python
packages. No GPU, no display, no network at run time.

## Requirements

| | needed | notes |
|---|---|---|
| OS / CPU | Linux x86-64 (developed there), or macOS on Apple silicon | both are tested: see "macOS" below. Linux ARM64 should build with the same commands but is untested; Windows: use WSL2 |
| C compiler | `gcc` or `clang`, plus `make` | C11 with GNU extensions (`-std=gnu11`), pthreads, libm; no other libraries. Built and tested with gcc 13.3 (Linux) and Apple clang 21 (macOS) |
| Python | >= 3.9 | |
| Python packages | `numpy`, `Pillow` | installed by `install.sh` if missing |
| optional | `pyyaml`, `opencv-python-headless`, `trimesh`, `scipy`, `scikit-image`, `oidn`, the `ffmpeg` program | see "Optional pieces" |
| disk | about 40 MB for the repository and build | the two bust models are a separate download (90 MB) |

## Install

```sh
git clone --depth 1 https://github.com/nullstate-io/setpiece.git
cd setpiece
./install.sh
```

`install.sh` is idempotent. It

1. checks for Python >= 3.9, a C compiler (`cc`, `gcc` or `clang`) and `make`;
2. builds `build/setpiece_core` with `-O3 -march=native` (one to two minutes on two cores) and writes the build record
   `build/setpiece_core.buildinfo.json`;
3. installs `numpy` and `Pillow` with pip if they are missing, then the rendering extras (`opencv-python-headless`,
   `pyyaml`, `trimesh`, `oidn`), and reports every optional package as present or missing together with what is lost
   without it;
4. runs `python3 -m setpiece doctor` (a 2-second smoke render among other checks) and stops if it reports a problem;
5. prints three commands to try.

Options (environment variables):

| variable | effect |
|---|---|
| `SETPIECE_PORTABLE=1` | portable build, see below |
| `CC=clang` | compiler to use |
| `SETPIECE_CFLAGS="-O2 -g ..."` | replace the complete flag set |
| `JOBS=4` | parallel compile jobs (default: all CPUs) |
| `PYTHON=python3.12` | interpreter to use |
| `SETPIECE_VENV=.venv` | create and use a virtual environment for the Python packages |
| `SETPIECE_OPTIONAL=0` | skip the rendering extras (`opencv-python-headless pyyaml trimesh`); `=1` also installs the modelling extras (`scipy scikit-image`) |
| `SETPIECE_OIDN=0` | skip the `oidn` wheel (Intel Open Image Denoise); the built-in denoiser is used instead |
| `SETPIECE_EDITABLE=1` | also `pip install -e .`, which puts `setpiece` and `setpiece-mcp` on `PATH` |
| `SETPIECE_SKIP_PIP=1` | never call pip, only report |

The same steps by hand:

```sh
make                      # = sh scripts/build_core.sh  ->  build/setpiece_core
python3 -m pip install numpy Pillow
python3 -m setpiece doctor    # JSON on stdout, readable summary on stderr
```

### Showcase models

The models are part of the git repository, not of the release archives: a release download is the tool only. Clone
the repository to get them.

The repository carries the sample models (`models/samples/`), the M16A1 display model and the rangefinder camera with
its lens, each with its generator script and manifest. The two marble busts are 40 to 50 MB each and are kept on
the `models` branch, which a `--depth 1` clone does not download:

```sh
sh scripts/fetch_models.sh        # downloads models/bust_a/bust_a.glb and models/bust_b/bust_b.glb
```

Any GLB of your own works; `python3 -m setpiece spec` explains the conventions, and
`python3 tests/pkg_sample_model.py out/sample/setpiece_sample.glb` writes a small test object.

## Ways to run it

| how | command |
|---|---|
| module, from the Setpiece directory | `python3 -m setpiece spec` |
| launcher, from any directory | `/path/to/setpiece/bin/setpiece spec` |
| console script | `pip install -e /path/to/setpiece` once, then `setpiece spec` and `setpiece-mcp` |
| MCP server | `python3 -m setpiece.mcp_server` with `PYTHONPATH=/path/to/setpiece`; client snippets in `docs/MCP.md` |

The Python package looks for the core binary in this order and uses the first that exists:

1. `$SETPIECE_CORE`, when set. It is then the only candidate: a wrong path is reported as an error, not silently replaced;
2. `<setpiece directory>/build/setpiece_core` (what `make` / `install.sh` produce);
3. `setpiece_core` next to the Python package (`setpiece/setpiece_core`; `make bundle-core` copies it there, which is what a
   non-editable `pip install .` needs because `build/` is not part of the installed package).

If none exists, every command that needs the tracer fails with the list of places it looked and the build command.

Environment at run time: `SETPIECE_THREADS` (render threads; default: every core the process may use), `SETPIECE_CORE`, `SETPIECE_CACHE` (directory for the
model-info cache, default `/tmp/setpiece_cache_<uid>`), `SETPIECE_NO_CACHE=1`, `SETPIECE_OUT` (MCP server output directory).

## Portable build

`-march=native` makes the binary use every instruction set of the build machine (AVX2, AVX-512, ...). Copied to an
older CPU it dies with "Illegal instruction". For a binary that has to move between machines:

```sh
SETPIECE_PORTABLE=1 ./install.sh          # or: make portable
```

| architecture | flags | runs on |
|---|---|---|
| x86-64 | `-march=x86-64-v2` (SSE4.2, POPCNT) | any x86-64 CPU since about 2009 (Nehalem / Bulldozer and later) |
| ARM64 and others | the compiler's generic baseline (NEON is part of ARMv8) | any CPU of that architecture |

The BVH traversal has an 8-wide kernel (AVX2/FMA on x86-64, NEON on ARM64) and a scalar kernel with the same data and
semantics, chosen at compile time (`core/bvh.c`); the portable x86-64 build uses the scalar one, the portable ARM64
build still uses NEON, which every ARM64 CPU has (the BVH builder still uses SSE on x86-64). Triangle-heavy scenes
therefore trace slower with the portable build; `docs/PERF.md` has the kernel benchmarks. On the 2-second smoke scene of
`setpiece doctor` (a dozen triangles) native and portable builds measured the same within noise. Images agree up to
floating-point rounding (the core is built with `-ffast-math`, so the last bits of a pixel can differ between flag sets).
Switching between native and portable is safe at any time: the build script notices the changed flags and rebuilds
from scratch. Note the consequence: the mode is not remembered, so a later plain `./install.sh` or `make` (without
`SETPIECE_PORTABLE=1`) rebuilds the native binary. `python3 -m setpiece doctor` shows which flags the current binary was built with (`core_build`) and the
CPU's features (`cpu`).

The binary is not statically linked: it needs the C library, libm and pthreads of a system at least as new as the build
machine's glibc. Build on the oldest system you target, or build on each machine (it takes a minute).

## Optional pieces

| piece | install | without it |
|---|---|---|
| `pyyaml` | `pip install pyyaml` | YAML scene files cannot be read; JSON scenes are unaffected |
| `opencv-python-headless` | `pip install opencv-python-headless` | no image QA and auto-fix after renders (`qa` is `null` in results), `setpiece check` unavailable |
| `trimesh` | `pip install trimesh` | the `sets` library (built 3D environments) and mesh-based particle emitters are unavailable; stages still work |
| `scipy` | `pip install scipy` | the model generators (`setpiece.sculpt`, `setpiece.meshsculpt`) are unavailable; rendering existing GLBs is unaffected |
| `scikit-image` | `pip install scikit-image` | marching-cubes meshing in the model generators is unavailable |
| `oidn` | `pip install oidn` (bundles OIDN 1.4.3; on macOS also `brew install tbb`) | the built-in denoiser is used at every quality: blotchy on plain backdrops and fine texture at draft sample counts |
| `ffmpeg` | `apt install ffmpeg` / `brew install ffmpeg` | turntables keep their PNG frames but no mp4/gif is encoded |

`python3 -m setpiece doctor` lists each of these as present or missing with the same explanation.

## Verifying: `setpiece doctor`

```sh
python3 -m setpiece doctor            # summary on stderr, one JSON object on stdout; exit code 0 = usable
python3 -m setpiece doctor --json     # JSON only
```

It reports the core binary (path, which lookup rule found it, compiler and flags), the CPU model and features
(`sse4_2`, `avx2`, `avx512f`, `neon`, ...), required and optional Python packages with versions, optional Setpiece
modules, the material library, bundled models, ffmpeg, whether the output directory is writable (`--out-dir DIR`, else
`$SETPIECE_OUT`, else `./out`), and a smoke render limited to about 2 seconds with wall time and Mrays/s. `--no-smoke`
skips the render. The JSON has `ok`, `core{}`, `cpu{}`, `python_modules{}`, `smoke_render{}` and `checks[]`
(`check`, `ok`, `required`, `detail`).

Further tests: `make test` (doctor + the MCP end-to-end test), `sh tests/pkg_cleanroom.sh` (unpacks `dist/setpiece-*.tar.gz`
into a temporary directory, installs and renders there).

## macOS

Tested on a Mac Studio (Apple M5 Max, macOS 27.2, Apple clang 21, Python 3.15) with the same commands as Linux:
the quick and full test suites (including the AddressSanitizer and ThreadSanitizer builds), the MCP test, the
documentation commands and the 507-feature audit all pass.

```sh
xcode-select --install                    # once: clang and make
brew install tbb                          # once: the oidn wheel links to Homebrew's TBB (see below)
SETPIECE_VENV=.venv ./install.sh          # Homebrew's Python is externally managed, so use a virtual environment
```

- **Build flags.** Apple clang 21 accepts `-march=native` on ARM64, so the default flag set is used unchanged
  (`cc -O3 -march=native -ffast-math -fno-finite-math-only -std=gnu11 ...`); the script falls back to `-mcpu=native`
  on compilers that do not. clang prints one harmless warning at link time (`argument unused during compilation:
  '-fno-finite-math-only'`).
- **Speed.** On ARM64 the BVH traversal and the noise use NEON kernels (`core/sp_neon8.h`), the counterpart of the
  AVX2 kernels on x86-64; `setpiece doctor` shows which are in use (`cpu_simd`). `docs/BENCHMARKS.md` has the measured
  times. `-DSETPIECE_NO_NEON` in `SETPIECE_CFLAGS` selects the portable C kernels instead.
- **Threads.** Every core is used by default (18 on an M5 Max: 4 to 6 times faster than 2 threads). Set
  `SETPIECE_THREADS=n` to leave cores free for other work.
- **Open Image Denoise.** `pip install oidn` installs an arm64 wheel for any Python 3, but that wheel does not bundle
  TBB: its library loads `/opt/homebrew/opt/tbb/lib/libtbb.12.dylib`. Without `brew install tbb` the built-in
  denoiser is used, and `setpiece doctor` and `install.sh` say so with the fix.
- **A killed front end stops the core.** Linux uses `prctl`; on macOS the core watches its parent's pid itself.
- `setpiece doctor` reads the chip, the core counts and the SIMD features from `sysctl`.

## Troubleshooting

| symptom | cause and fix |
|---|---|
| `core binary missing: ... (looked in ...)` | the core was not built: `./install.sh` or `make`. To use a binary elsewhere: `export SETPIECE_CORE=/path/to/setpiece_core` |
| `Illegal instruction`, doctor says "built for a different CPU" | the binary was built with `-march=native` on another machine: rebuild here, or `SETPIECE_PORTABLE=1 ./install.sh` |
| `no C compiler found` | Debian/Ubuntu `sudo apt install build-essential`; Fedora `sudo dnf install gcc make`; macOS `xcode-select --install` |
| compiler rejects `-march=x86-64-v2` | old compiler (gcc < 11, clang < 12): the build script falls back to `-march=x86-64 -msse4.2 -mpopcnt` by itself; or set `SETPIECE_CFLAGS` |
| `error: externally-managed-environment` from pip | the system Python refuses pip installs: `SETPIECE_VENV=.venv ./install.sh`, then use `.venv/bin/python -m setpiece` |
| `ModuleNotFoundError: No module named 'setpiece'` | run from the Setpiece directory, use `bin/setpiece`, set `PYTHONPATH=/path/to/setpiece`, or `pip install -e .` |
| results have `"qa": null` | `opencv-python-headless` is missing (see Optional pieces) |
| `import oidn` fails with `libtbb.so.12` | known packaging quirk of the wheel; Setpiece preloads the bundled TBB itself. Trust `setpiece doctor` (`python_oidn`), not a bare import |
| doctor: `oidn is installed but does not load` (macOS) | the wheel needs Homebrew's TBB: `brew install tbb` |
| renders are slow | check `smoke_render` threads in doctor (all cores by default; `SETPIECE_THREADS=n` overrides); iterate at `--quality preview` or `draft`; check `smoke_render` Mrays/s in doctor |
| `output_dir_writable` fails | run from a writable directory, pass `-o /writable/path.png`, or set `SETPIECE_OUT` for the MCP server |
| turntable gives frames but no video | install `ffmpeg` |
| MCP client shows no tools | run the three-line shell test in `docs/MCP.md`; check the `command` is the interpreter that has numpy and Pillow, and that `PYTHONPATH` points at the Setpiece directory |

## Uninstall

Setpiece keeps everything inside its own directory, plus two caches:

```sh
pip uninstall setpiece                     # only if you ran `pip install -e .` / SETPIECE_EDITABLE=1
rm -rf /path/to/setpiece                   # sources, build/, out/, .venv if you used SETPIECE_VENV=.venv
rm -rf /tmp/setpiece_cache_$(id -u)        # model-info cache ($SETPIECE_CACHE if you set it)
rm -rf ./setpiece_out                      # MCP server output, wherever SETPIECE_OUT pointed
```

Remove the `setpiece` entry from your MCP client configuration. Python packages installed for Setpiece (`numpy`, `Pillow` and
any optional ones) are ordinary pip packages: `pip uninstall` them if nothing else needs them. `make clean` removes
only the build outputs.

## Building the archives

```sh
make package        # dist/setpiece-<version>.tar.gz and dist/setpiece-showcase-models.tar.gz
make cleanroom      # package, then the clean-room test
```

Licences: Setpiece is MIT (`LICENSE`); the vendored C libraries are listed with their licence texts in
`core/third_party/LICENSES.md`.
