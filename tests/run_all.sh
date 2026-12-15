#!/bin/bash
# tests/run_all.sh [--quick|--full] [--only REGEX] [--asan] [--no-build] [--clean] [--list]
#
# One entry point for the Setpiece test suite. Builds a private copy of the core (build/tests/setpiece_core, so a half-written
# shared build can never break the run), runs the selected tests one after another, prints a pass/fail table and exits
# non-zero when anything failed.
#
#   --quick   (default) curated fast subset: <= 3 minutes of CPU on a quiet machine
#   --full    everything, including the swatch-sheet renders, the QA self-test, the sanitizer passes and the full fuzz set
#   --only R  run only tests whose name matches the extended regex R (implies the tier that contains them)
#   --asan    additionally run the regression + fuzz sets against the ASan/UBSan build (build/tests_asan); implied by --full
#   --clean   wipe build/tests (and build/tests_asan) first. Use it when a test crashes right after someone edited
#             core/setpiece.h: an object compiled while the header was being written looks up to date to make but has the
#             old struct layout (seen on 2026-12-14: particles.o one second newer than setpiece.h, SIGSEGV in add_particle)
#   --list    print the test table and exit
#
# Robustness to machine load: nothing here asserts on wall-clock time. Every test has a generous wall-clock TIMEOUT whose
# only job is to catch hangs; the table reports CPU seconds (user+sys of the test's process tree), which is the number to
# compare between runs. Logs: out/tests/logs/<name>.log
set -u
cd "$(dirname "$0")/.."
ROOT=$(pwd)
TIER=quick; ONLY=""; ASAN=0; BUILD=1; LIST=0; CLEAN=0
while [ $# -gt 0 ]; do
    case "$1" in
        --quick) TIER=quick;; --full) TIER=full; ASAN=1;; --asan) ASAN=1;; --no-build) BUILD=0;; --list) LIST=1;; --clean) CLEAN=1;;
        --only) shift; ONLY="$1";;
        -h|--help) sed -n 2,21p "$0"; exit 0;;
        *) echo "run_all.sh: unknown option $1" >&2; exit 2;;
    esac
    shift
done
LOGS=out/tests/logs; mkdir -p "$LOGS"
export SETPIECE_CORE="${SETPIECE_CORE:-$ROOT/build/tests/setpiece_core}"
export SETPIECE_THREADS="${SETPIECE_THREADS:-1}"
export PYTHONDONTWRITEBYTECODE=1
ASAN_CORE="$ROOT/build/tests_asan/setpiece_core"
# clang's -fsanitize=undefined also includes float-cast-overflow, gcc's does not. The fuzz set feeds 1e30 and NaN parameters
# through (int)floorf(x) in the procedural shaders on purpose (docs/KNOWN_ISSUES.md, "Sanitizer findings"), so that one check
# is switched off to give both compilers the same set. ASan and every other UBSan check stay on.
ASAN_CFLAGS="-O1 -g -fsanitize=address,undefined -fno-sanitize=float-cast-overflow -fno-omit-frame-pointer -std=gnu11 -pthread -march=native -ffast-math -fno-finite-math-only"
PISTOL=models/samples/m1911.glb

# name | tier | timeout (s, hang guard only) | command
TESTS=$(cat <<'EOF'
bsdf_unit|quick|300|sh tests/bsdf_run_tests.sh
frontend_fit|quick|300|python3 tests/frontend_fit.py
procs_surface_meta|quick|300|python3 tests/procs_surface_presets.py --no-render
procs_optics_meta|quick|300|python3 tests/procs_optics_presets.py --no-render
volumes_energy|quick|600|python3 tests/volumes_energy.py
volumes_robust|quick|600|python3 tests/volumes_robust.py
particles_test|quick|600|python3 tests/particles_test.py
post_synth|quick|600|python3 tests/post_synth.py
lights_furnace|quick|900|python3 tests/lights_furnace.py
regress|quick|900|python3 tests/regress_run.py
fuzz_quick|quick|900|python3 tests/fuzz_scene.py --quick
frontend_smoke|quick|900|python3 tests/frontend_smoke.py
accel|full|1800|env ARGS="--reps 1" sh tests/accel_run.sh synth:200000
procs_surface_render|full|3600|python3 tests/procs_surface_presets.py --size 240 --spp 2
procs_optics_render|full|3600|python3 tests/procs_optics_presets.py --size 240 --spp 2
procs_organic_render|full|3600|python3 tests/procs_organic_presets.py --size 240 --spp 2
qa_selftest|full|3600|python3 tests/qa_selftest.py
post_asan|full|1800|sh -c "sh tests/post_build.sh && sh tests/post_asan.sh"
fuzz_full|full|3600|python3 tests/fuzz_scene.py
regress_asan|asan|3600|env SETPIECE_CORE=@ASAN@ ASAN_OPTIONS=detect_leaks=0:abort_on_error=1 UBSAN_OPTIONS=print_stacktrace=1 python3 tests/regress_run.py --sanitizer
fuzz_asan|asan|3600|env SETPIECE_CORE=@ASAN@ ASAN_OPTIONS=detect_leaks=0:abort_on_error=1 UBSAN_OPTIONS=print_stacktrace=1 python3 tests/fuzz_scene.py --sanitizer
tsan|asan|1800|sh tests/regress_tsan.sh
EOF
)
if [ $LIST = 1 ]; then echo "$TESTS" | awk -F'|' '{printf "%-22s %-6s timeout %5ss  %s\n",$1,$2,$3,$4}'; exit 0; fi

FAIL=0
RESULTS=""
row() { RESULTS="$RESULTS$(printf '%-22s %-5s %8s  %s' "$1" "$2" "$3" "$4")"$'\n'; }

if [ $BUILD = 1 ]; then
    if [ $CLEAN = 1 ]; then make -s -C core B=../build/tests clean > /dev/null 2>&1; [ $ASAN = 1 ] && make -s -C core B=../build/tests_asan clean > /dev/null 2>&1; fi
    if nice make -s -C core B=../build/tests > "$LOGS/build.log" 2>&1; then row build PASS - "build/tests/setpiece_core"
    else row build FAIL - "see $LOGS/build.log"; FAIL=1; printf '%s' "$RESULTS"; exit 1; fi
    if [ $ASAN = 1 ]; then
        if nice make -s -C core B=../build/tests_asan CFLAGS="$ASAN_CFLAGS" > "$LOGS/build_asan.log" 2>&1; then row build_asan PASS - "build/tests_asan/setpiece_core"
        else row build_asan FAIL - "see $LOGS/build_asan.log"; FAIL=1; ASAN=0; fi
    fi
fi
[ -x "$SETPIECE_CORE" ] || { echo "run_all.sh: no core binary at $SETPIECE_CORE" >&2; exit 1; }

# `timeout` is GNU coreutils: present on Linux and recent macOS, `gtimeout` with Homebrew coreutils. Without either the
# tests still run, only without the hang guard.
# SETPIECE_NO_TIMEOUT=1 forces that path (to test it on a machine that has timeout).
if [ "${SETPIECE_NO_TIMEOUT:-0}" = "1" ]; then TIMEOUT=""
elif command -v timeout >/dev/null 2>&1; then TIMEOUT=timeout
elif command -v gtimeout >/dev/null 2>&1; then TIMEOUT=gtimeout
else TIMEOUT=""; fi
[ -n "$TIMEOUT" ] || echo "run_all.sh: no 'timeout' command (macOS: brew install coreutils): running without the hang guard" >&2
# CPU seconds (user+sys) of this shell's finished children, from the `times` builtin: works on Linux and macOS (no /proc).
# Must be called directly, never as $(cpu_now): a subshell has no children of its own and would report zero.
cpu_now() { times > "$LOGS/.times"; CPU=$(awk 'NR==2{split($1,a,/[ms]/); split($2,b,/[ms]/); printf "%.2f", a[1]*60+a[2]+b[1]*60+b[2]}' "$LOGS/.times"); }
loadavg() { if [ -r /proc/loadavg ]; then cut -d' ' -f1-3 /proc/loadavg; else sysctl -n vm.loadavg 2>/dev/null | tr -d '{}' | awk '{print $1, $2, $3}'; fi; }
while IFS='|' read -r name tier tmo cmd; do
    [ -n "$name" ] || continue
    if [ -n "$ONLY" ]; then echo "$name" | grep -Eq "$ONLY" || continue
    else
        case "$tier" in quick) ;; full) [ $TIER = full ] || continue;; asan) [ $ASAN = 1 ] || continue;; esac
    fi
    cmd=${cmd//@ASAN@/$ASAN_CORE}
    cpu_now; c0=$CPU
    nice ${TIMEOUT:+$TIMEOUT -k 10 "$tmo"} bash -c "$cmd" > "$LOGS/$name.log" 2>&1 < /dev/null
    rc=$?
    cpu_now; c1=$CPU; cpu=$(awk -v a="$c0" -v b="$c1" 'BEGIN{printf "%.1f",b-a}')
    if [ $rc = 0 ]; then row "$name" PASS "${cpu}s" ""
    elif [ $rc = 124 ] || [ $rc = 137 ]; then row "$name" HANG "${cpu}s" "no result after ${tmo}s wall (see $LOGS/$name.log)"; FAIL=1
    else row "$name" FAIL "${cpu}s" "exit $rc: $(grep -aiE 'fail|error|Traceback' "$LOGS/$name.log" | tail -1 | cut -c1-90)"; FAIL=1; fi
    printf '%s' "$RESULTS" | tail -1
done <<EOF
$TESTS
EOF

echo
echo "================ Setpiece test summary ($TIER, core $SETPIECE_CORE, load $(loadavg)) ================"
printf '%-22s %-5s %8s  %s\n' TEST RESULT CPU NOTE
printf '%s' "$RESULTS"
np=$(printf '%s' "$RESULTS" | grep -c ' PASS '); nf=$(printf '%s' "$RESULTS" | grep -cE ' (FAIL|HANG) ')
echo "$np passed, $nf failed"
exit $FAIL
