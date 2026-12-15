#!/bin/sh
# Setpiece installer. Idempotent: run it again at any time.          ./install.sh
#
#   SETPIECE_PORTABLE=1     build without -march=native (binary runs on other machines of the same architecture)
#   CC=clang            choose the C compiler            SETPIECE_CFLAGS="..."  replace the compiler flags
#   PYTHON=python3.12   choose the Python interpreter (>= 3.9)
#   SETPIECE_VENV=.venv     create/use a virtual environment for the Python packages (use this on "externally managed" systems)
#   SETPIECE_OPTIONAL=0     skip the rendering extras (opencv-python-headless = QA, pyyaml, trimesh = 3D sets); =1 also installs
#                           the modelling extras (scipy, scikit-image)
#   SETPIECE_OIDN=0         do not install the `oidn` wheel (Intel Open Image Denoise); the built-in denoiser is used instead
#   SETPIECE_EDITABLE=1     also `pip install -e .`  ->  a `setpiece` command (and `setpiece-mcp`) on PATH
#   SETPIECE_SKIP_PIP=1     never call pip: only report what is missing
# What it does: checks compiler + Python, builds build/setpiece_core, installs numpy + Pillow if missing, reports optional
# packages, runs `python -m setpiece doctor`, prints three commands to try. Nothing is written outside this directory
# (except Python packages, by pip).
set -eu
ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT"
say() { printf '%s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }

say "== Setpiece $(cat VERSION 2>/dev/null || echo '?') installer =="

# ---- 1. Python >= 3.9
PYTHON=${PYTHON:-python3}
command -v "$PYTHON" >/dev/null 2>&1 || die "Python not found ('$PYTHON'). Install Python >= 3.9 or set PYTHON=/path/to/python3."
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
    || die "$PYTHON is $("$PYTHON" -c 'import platform; print(platform.python_version())'); Setpiece needs Python >= 3.9. Set PYTHON=/path/to/a/newer/python3."
if [ -n "${SETPIECE_VENV:-}" ]; then
    if [ ! -x "$SETPIECE_VENV/bin/python" ]; then
        say "-- creating virtual environment $SETPIECE_VENV"
        "$PYTHON" -m venv "$SETPIECE_VENV" || die "could not create the virtual environment (Debian/Ubuntu: sudo apt install python3-venv)"
    fi
    PYTHON="$SETPIECE_VENV/bin/python"
fi
say "-- Python: $("$PYTHON" -c 'import sys, platform; print(platform.python_version(), sys.executable)')"

# ---- 2. C core (checks for a compiler and make itself)
sh scripts/build_core.sh || die "the core build failed (see the compiler output above; docs/INSTALL.md has a Troubleshooting section)"

# ---- 3. Python packages
have() { "$PYTHON" -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('$1') else 1)" 2>/dev/null; }
pip_install() {
    if [ "${SETPIECE_SKIP_PIP:-0}" = "1" ]; then say "   (SETPIECE_SKIP_PIP=1: not installing $*)"; return 1; fi
    "$PYTHON" -m pip --version >/dev/null 2>&1 || { say "   pip is not available for $PYTHON: install $* yourself"; return 1; }
    say "-- pip install $*"
    if "$PYTHON" -m pip install --quiet "$@" 2>"$ROOT/build/pip_error.log"; then return 0; fi
    if grep -q "externally-managed-environment" "$ROOT/build/pip_error.log" 2>/dev/null; then
        say "   this Python is externally managed (PEP 668). Re-run with a virtual environment:  SETPIECE_VENV=.venv ./install.sh"
    else
        tail -n 5 "$ROOT/build/pip_error.log" 2>/dev/null | sed 's/^/   /'
    fi
    return 1
}
MISSING_REQ=""
for pair in numpy:numpy PIL:Pillow; do
    mod=${pair%%:*}; pkg=${pair##*:}
    if have "$mod"; then say "-- $pkg: present"; else pip_install "$pkg" || MISSING_REQ="$MISSING_REQ $pkg"; fi
done
[ -z "$MISSING_REQ" ] || die "required Python packages are missing:$MISSING_REQ. Install them (pip install$MISSING_REQ) and run ./install.sh again."

optional() {  # module, pip name, what is lost without it, install by default (1) or only with SETPIECE_OPTIONAL=1 (0)
    if have "$1"; then say "-- optional $2: present"; return 0; fi
    if [ "${SETPIECE_OPTIONAL:-$4}" = "1" ] && pip_install "$2"; then say "-- optional $2: installed"; return 0; fi
    say "-- optional $2: MISSING -> $3   [pip install $2]"
}
# the rendering extras are installed by default (SETPIECE_OPTIONAL=0 skips them); the modelling extras only on request
optional cv2 opencv-python-headless "no image QA / auto-fix pass after renders, and no 'setpiece check'" 1
optional yaml pyyaml "YAML scene files cannot be read (JSON scenes are unaffected)" 1
optional trimesh trimesh "the 'sets' library (built 3D environments) and mesh-based particle emitters are unavailable" 1
optional scipy scipy "the model generators (setpiece.sculpt, setpiece.meshsculpt) are unavailable" 0
optional skimage scikit-image "marching-cubes meshing in the model generators is unavailable" 0
if have oidn; then say "-- optional oidn: present"
elif [ "${SETPIECE_OIDN:-1}" != "0" ] && pip_install oidn; then say "-- optional oidn: installed (Open Image Denoise: the default denoiser from draft quality up)"
else say "-- optional oidn: MISSING -> built-in denoiser only (blotchier on plain backdrops at low sample counts)   [pip install oidn; x86-64 Linux, Apple-silicon macOS]"
fi
# installed is not the same as usable: the macOS wheel needs Homebrew's TBB (brew install tbb)
if have oidn; then
    WHY=$("$PYTHON" -c 'from setpiece import denoise_oidn as d; print(d.why_unavailable())' 2>/dev/null || true)
    [ -z "$WHY" ] || say "   oidn is installed but does not load -> built-in denoiser only: $WHY"
fi
command -v ffmpeg >/dev/null 2>&1 && say "-- ffmpeg: present" || say "-- ffmpeg: MISSING -> turntables keep PNG frames, no mp4/gif   [apt install ffmpeg / brew install ffmpeg]"

if [ "${SETPIECE_EDITABLE:-0}" = "1" ]; then
    pip_install -e "$ROOT" && say "-- 'setpiece' and 'setpiece-mcp' commands installed (pip install -e)" || say "   editable install failed: use 'python3 -m setpiece' or bin/setpiece instead"
fi

# ---- 4. verify
say "-- verifying: $PYTHON -m setpiece doctor"
if ! "$PYTHON" -m setpiece doctor >"$ROOT/build/doctor.json"; then
    die "setpiece doctor reported problems (JSON report: build/doctor.json). See docs/INSTALL.md, Troubleshooting."
fi

# ---- 5. what next
MODEL=$(ls models/*/*.glb 2>/dev/null | head -n 1 || true)
if [ -z "$MODEL" ]; then
    MODEL=out/sample/setpiece_sample.glb
    [ -f "$MODEL" ] || "$PYTHON" tests/pkg_sample_model.py "$MODEL" >/dev/null 2>&1 || MODEL=your_model.glb
fi
PY=$PYTHON
[ "$PY" = "python3" ] || PY="$PYTHON"
cat <<TXT

== Setpiece is installed. Try: ==
  $PY -m setpiece spec                                               # the built-in manual (start here)
  $PY -m setpiece quick $MODEL --quality preview -o out/first.png    # a first render in a few seconds
  $PY tests/mcp_client_test.py $MODEL                            # exercise the MCP server end to end (docs/MCP.md)
The launcher bin/setpiece works from any directory; 'SETPIECE_EDITABLE=1 ./install.sh' puts 'setpiece' on PATH.
TXT
