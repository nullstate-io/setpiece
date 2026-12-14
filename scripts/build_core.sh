#!/bin/sh
# Build the Setpiece C core with explicit, recorded flags.   Usage: sh scripts/build_core.sh
#   CC=...              compiler (default: cc, gcc or clang, whichever exists)
#   SETPIECE_PORTABLE=1     no -march=native: x86-64-v2 on x86-64 (SSE4.2; any CPU since ~2009), generic on ARM64 / others.
#                       The BVH has SSE2 and scalar fallbacks, so the portable build is slower (no AVX2) but identical.
#   SETPIECE_CFLAGS="..."   replace the whole flag set
#   SETPIECE_BUILD_DIR=dir  build directory (default <repo>/build)
#   JOBS=N              parallel compile jobs (default: number of CPUs)
# Writes <build dir>/setpiece_core and <build dir>/setpiece_core.buildinfo.json (read by `setpiece doctor`).
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
B=${SETPIECE_BUILD_DIR:-$ROOT/build}
case "$B" in /*) ;; *) B="$(pwd)/$B" ;; esac

CC=${CC:-}
if [ -z "$CC" ]; then
    for c in cc gcc clang; do
        if command -v "$c" >/dev/null 2>&1; then CC=$c; break; fi
    done
fi
if [ -z "$CC" ] || ! command -v "$CC" >/dev/null 2>&1; then
    echo "setpiece: no C compiler found (tried cc, gcc, clang)." >&2
    echo "  Debian/Ubuntu: sudo apt install build-essential   Fedora: sudo dnf install gcc make   macOS: xcode-select --install" >&2
    exit 1
fi
if ! command -v make >/dev/null 2>&1; then
    echo "setpiece: 'make' not found. Debian/Ubuntu: sudo apt install build-essential   macOS: xcode-select --install" >&2
    exit 1
fi

accepts() {  # does $CC accept these flags?
    echo 'int main(void){return 0;}' | "$CC" "$@" -x c - -o "${TMPDIR:-/tmp}/setpiece_cc_test_$$" >/dev/null 2>&1
    r=$?
    rm -f "${TMPDIR:-/tmp}/setpiece_cc_test_$$"
    return $r
}

# the default flag set lives in core/Makefile; only the -march part is chosen here
DEFAULT=$(sed -n 's/^CFLAGS *?= *//p' "$ROOT/core/Makefile" | head -n 1)
[ -n "$DEFAULT" ] || DEFAULT="-O3 -march=native -ffast-math -fno-finite-math-only -std=gnu11 -pthread"
NORM='s/  */ /g; s/^ //; s/ $//'
DEFAULT=$(printf '%s' "$DEFAULT" | sed "$NORM")
with_march() {  # the default flags with their -march=... replaced by "$1" (kept in place, so unchanged flags compare equal)
    case "$DEFAULT" in
        *-march=*) printf '%s' "$DEFAULT" | sed "s/-march=[^ ]*/$1/; $NORM" ;;
        *) printf '%s %s' "$DEFAULT" "$1" | sed "$NORM" ;;
    esac
}
ARCH=$(uname -m)
PORTABLE=false
if [ -n "${SETPIECE_CFLAGS:-}" ]; then
    CFLAGS=$(printf '%s' "$SETPIECE_CFLAGS" | sed "$NORM"); MARCH="(SETPIECE_CFLAGS)"
elif [ "${SETPIECE_PORTABLE:-0}" = "1" ]; then
    PORTABLE=true
    case "$ARCH" in
        x86_64|amd64) if accepts -march=x86-64-v2; then MARCH="-march=x86-64-v2"; else MARCH="-march=x86-64 -msse4.2 -mpopcnt"; accepts $MARCH || MARCH="-march=x86-64"; fi ;;
        *) MARCH="" ;;      # ARM64 and others: the compiler's generic baseline
    esac
    CFLAGS=$(with_march "$MARCH")
else
    if accepts -march=native; then MARCH="-march=native"
    elif accepts -mcpu=native; then MARCH="-mcpu=native"
    else MARCH=""; echo "setpiece: $CC accepts neither -march=native nor -mcpu=native; building for the generic baseline" >&2
    fi
    CFLAGS=$(with_march "$MARCH")
fi

# make does not notice a flag change: rebuild from scratch when the recorded flags differ from the wanted ones
REC="$B/setpiece_core.buildinfo.json"
if [ -f "$REC" ]; then
    if ! grep -qF "\"cflags\": \"$CFLAGS\"" "$REC" || ! grep -qF "\"cc\": \"$CC\"" "$REC"; then
        echo "setpiece: build flags changed; rebuilding the core from scratch" >&2
        rm -rf "$B/obj" "$B/setpiece_core"
    fi
elif [ -f "$B/setpiece_core" ] && [ "$CFLAGS" != "$DEFAULT" ]; then
    echo "setpiece: existing core has no build record and non-default flags were requested; rebuilding from scratch" >&2
    rm -rf "$B/obj" "$B/setpiece_core"
fi

JOBS=${JOBS:-$( (getconf _NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2) | head -n 1)}
echo "setpiece: building core with $CC $CFLAGS  (-j$JOBS) -> $B/setpiece_core" >&2
mkdir -p "$B"
make -C "$ROOT/core" -j"$JOBS" B="$B" CC="$CC" CFLAGS="$CFLAGS" >&2
[ -x "$B/setpiece_core" ] || { echo "setpiece: build finished but $B/setpiece_core is missing" >&2; exit 1; }
CCV=$("$CC" --version 2>/dev/null | head -n 1 | sed 's/["\\]//g')
cat > "$REC" <<JSON
{
 "cc": "$CC",
 "cc_version": "$CCV",
 "cflags": "$CFLAGS",
 "march": "$MARCH",
 "portable": $PORTABLE,
 "arch": "$ARCH",
 "built": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
JSON
echo "setpiece: core built: $B/setpiece_core" >&2
