#!/bin/sh
# accel_run.sh - build and run the BVH benchmark / correctness check.
#   tests/accel_run.sh                      default model set
#   tests/accel_run.sh synth:2000000 a.glb  chosen models;   ARGS="--reps 7" to pass options
#   CFLAGS_ACCEL="-O3 -march=x86-64 ..."    e.g. to test the portable (non-AVX2) kernels
set -e
cd "$(dirname "$0")/.."
B=${BDIR:-build/accel_bench}
mkdir -p $B
CF="${CFLAGS_ACCEL:--O3 -march=native -ffast-math -fno-finite-math-only -std=gnu11 -pthread}"
W="-w"
for f in scene mesh bsdf procs procs_surface procs_organic procs_optics lights volume particles integrator denoise post film third_party/cJSON; do
    o=$B/$(basename $f).o
    [ $o -nt core/$f.c ] || cc $CF $W -c core/$f.c -o $o
done
cc $CF -Wall -Wextra -Wno-unused-parameter -Wno-unused-function -c core/bvh.c -o $B/bvh.o
cc $CF $W -Dsp_bvh_build=base_bvh_build -Dsp_intersect=base_intersect -Dsp_occluded=base_occluded -Icore -c tests/accel_baseline_bvh.c -o $B/base.o
cc $CF $W -c tests/accel_bench.c -o $B/bench.o
# the other core objects call sp_intersect etc.: they resolve to the new bvh.o
cc $CF -o $B/accel_bench $B/bench.o $B/bvh.o $B/base.o $B/scene.o $B/mesh.o $B/bsdf.o $B/procs.o $B/procs_surface.o $B/procs_organic.o \
   $B/procs_optics.o $B/lights.o $B/volume.o $B/particles.o $B/integrator.o $B/denoise.o $B/post.o $B/film.o $B/cJSON.o -lm -pthread
[ $# -gt 0 ] || set -- models/samples/m1911.glb synth:2000000
for m in "$@"; do $B/accel_bench "$m" $ARGS; done
cc $CF $W -c tests/accel_edge.c -o $B/edge.o
cc $CF -o $B/accel_edge $B/edge.o $B/bvh.o $B/scene.o $B/mesh.o $B/bsdf.o $B/procs.o $B/procs_surface.o $B/procs_organic.o \
   $B/procs_optics.o $B/lights.o $B/volume.o $B/particles.o $B/integrator.o $B/denoise.o $B/post.o $B/film.o $B/cJSON.o -lm -pthread
$B/accel_edge
