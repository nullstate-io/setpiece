#!/bin/sh
# ThreadSanitizer pass (owner: tests): builds build/tests_tsan/setpiece_core with -fsanitize=thread and renders two regression
# scenes with 4 threads (materials + lights, and volumes + particles + adaptive sampling + denoise + post, i.e. every
# threaded stage). Any "WARNING: ThreadSanitizer" report fails. Usage: sh tests/regress_tsan.sh
set -e
cd "$(dirname "$0")/.."
B=build/tests_tsan
nice make -s -C core B=../$B CFLAGS="-O1 -g -fsanitize=thread -fno-omit-frame-pointer -std=gnu11 -pthread -march=native -ffast-math -fno-finite-math-only" > out/tests/tsan_build.log 2>&1 || { echo "tsan build failed, see out/tests/tsan_build.log"; exit 1; }
mkdir -p out/tests/tsan
python3 tests/regress_gen.py > /dev/null
fail=0
for n in 01_materials_rect 13_volume_fog_grid_spot 14_particles 15_post_pipeline; do
    python3 - "$n" <<'PY'
import json, os, sys
sys.path.insert(0, "tests")
import regress_run as R
n = sys.argv[1]; s = json.load(open(os.path.join(R.SCENES, n + ".json"))); s.pop("_test", None); R.abs_paths(s)
p = os.path.join(R.ROOT, "out", "tests", "tsan", n)
s["output"] = {"image": p + ".png", "prefix": p, "stats": p + ".stats.json"}
s["render"].update(width=96, height=72, spp=4, min_spp=2, adaptive=0.05, threads=4, denoise="auto")
json.dump(s, open(p + ".json", "w"))
PY
    if SETPIECE_THREADS=4 TSAN_OPTIONS="halt_on_error=0 second_deadlock_stack=1" nice $B/setpiece_core render out/tests/tsan/$n.json > out/tests/tsan/$n.log 2>&1; then :; else echo "FAIL $n: exit code $?"; fail=1; fi
    if grep -q "ThreadSanitizer" out/tests/tsan/$n.log; then echo "FAIL $n: $(grep -c 'WARNING: ThreadSanitizer' out/tests/tsan/$n.log) ThreadSanitizer report(s), first:"; grep -A12 -m1 "WARNING: ThreadSanitizer" out/tests/tsan/$n.log | cut -c1-200; fail=1
    else echo "PASS $n (4 threads, no ThreadSanitizer report)"; fi
done
exit $fail
