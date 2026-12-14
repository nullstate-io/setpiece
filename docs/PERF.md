# Ray traversal performance (core/bvh.c)

Reproduce: `tests/accel_run.sh [model.glb | synth:NTRIS] ...` (builds `tests/accel_bench.c` against the current
`core/bvh.c` and the original scalar BVH2 kept in `tests/accel_baseline_bvh.c`). `ARGS="--reps 5"`, `ACCEL_WALL=1`,
`CFLAGS_ACCEL="-O2 -march=x86-64 -std=gnu11 -pthread" BDIR=build/accel_bench_scalar` for the non-AVX2 kernels.

## What is in bvh.c
- Build: binned SAH BVH2 (16 bins, 3 axes in one pass, leaf cost in 8-triangle blocks), task-queue parallel,
  collapsed to an 8-wide BVH. Every leaf is one SoA block of up to 8 triangles (6.3-7.0 used on average).
- Traversal: AVX2/FMA, 8 child boxes per step, nearest-first with distance culling; separate any-hit loop for
  `sp_occluded`. Scalar kernels with the same data and semantics compile when `__AVX2__` is absent.
- Triangle test: Pluecker edge functions on origin-relative vertices (exactly antisymmetric on shared edges), with a
  double-precision re-evaluation of the few lanes whose edge function is inside its rounding-error bound.
- Memory: about 64 bytes per triangle (2.0 M triangles: 125-129 MB), plus roughly 45 bytes per triangle temporarily
  during the build.
- Env: `SETPIECE_BVH_THREADS=n`, `SETPIECE_BVH_VERBOSE=1`. Build threads default to min(cores, render threads if set).

## Measured (14 Dec, 2-core AVX-512 machine, gcc 13 -O3 -march=native)
The machine was never quiet: load average roughly 10-22 on 2 cores from other jobs for the whole session. Ray rates are
therefore taken from the CPU time of the benchmark thread (not wall clock), single thread, best of 3 passes over
1,000,000 rays per set. Cache and memory-bandwidth contention from the other processes is still in these numbers,
so absolute rates on an idle machine should be higher. Treat every figure as good to about 20%.

Mrays/s, baseline -> new (speedup):

| model | triangles | camera (coherent) | random (incoherent) | diffuse bounce | shadow, unbounded | shadow, tmax 5% |
|---|---|---|---|---|---|---|
| m1911.glb | 61,720 | 3.33 -> 18.96 (5.7x) | 1.28 -> 5.23 (4.1x) | 1.44 -> 9.54 (6.6x) | 1.47 -> 10.63 (7.2x) | 1.54 -> 10.91 (7.1x) |
| camera_lens.glb | 423,054 | 1.57 -> 10.96 (7.0x) | 0.49 -> 1.55 (3.2x) | 0.64 -> 3.53 (5.5x) | 0.81 -> 4.37 (5.4x) | 0.95 -> 6.43 (6.7x) |
| bust_a.glb | 2,008,888 | 2.39 -> 11.60 (4.9x) | 0.48 -> 1.07 (2.2x) | 0.55 -> 2.46 (4.5x) | 0.60 -> 2.17 (3.6x) | 0.67 -> 2.87 (4.3x) |
| synth:2000000 | 1,998,000 | 1.76 -> 10.40 (5.9x) | 0.33 -> 0.69 (2.1x) | 0.58 -> 3.32 (5.7x) | 0.59 -> 2.90 (4.9x) | 0.65 -> 3.29 (5.1x) |

"random" = chords through the bounding sphere, the worst case for memory: on 2 M triangles it is cache-miss bound
and gains only about 2x. "bounce" and the two shadow sets are what a path tracer fires after the first hit.

Build time:

| model | baseline wall | new wall, 1 thread | new wall, 2 threads | CPU seconds, 2-thread build |
|---|---|---|---|---|
| m1911.glb | 1.16 s | 0.27 s | 0.15 s | 0.016 |
| camera_lens.glb | 9.37 s | 1.98 s | 1.45 s | 0.14 |
| bust_a.glb | 38.9 s | 7.42 s | 4.75 s | 0.71 |
| synth:2000000 | 46.5 s | 10.1 s | 7.66 s | 0.64 |

Wall times were taken at load average about 20, where a process gets roughly a tenth of a core; they show the ratio
to the baseline (4-5x on one thread, 6-8x on two), not the speed of an idle machine. The CPU column is the total work of the build: about
0.7 CPU-seconds for 2 M triangles. A quiet-machine wall time could not be measured in this session.

Non-AVX2 kernels (`-O2 -march=x86-64`, synth:300000): 1.7-2.0x the baseline, same correctness results.

End to end (m1911, 480x320, 8 spp, 1 thread, loaded machine): render 34.7 s -> 16.7 s; 0.9% of pixels differ from
the baseline image, mean absolute difference 0.003 of 255. The whole render gains only 2x where traversal gains
5-7x, which suggests (not profiled) that shading now dominates render time.

## Correctness (same runs)
- Closest hit vs baseline, 1 M camera + 1 M random + all bounce rays per model: 99.996-99.9996% identical (tri, t).
  The rest are ties (other triangle, same t: up to 20 per million) and 1-19 per million real disagreements. Each of
  those was re-traced by brute force in double precision: the new code was right in 75 of 80, the baseline in 4,
  neither in 1 (grazing rays, where float t is ill conditioned in both).
- `sp_occluded`: 0 differences from the baseline in 2.0 M queries, and 0 differences from its own
  `sp_intersect(tmin = 1e-6)`.
- tmin stepping (raise tmin to the last t, 20,000 rays per model): no hit outside (tmin, tmax). Same surface count
  as the baseline on 19,997 and 19,999 rays for the two 2 M meshes (those 1-3 rays were not examined). m1911 gives
  18,965: the model contains exactly coincident faces, and all 300 unequal rays that were re-traced by brute force
  cross such a pair, where either implementation may report one face or both. camera_lens gives 19,662 and was not
  re-traced. The integrator should not rely on a surface count through coincident faces.
- Cracks: 1.7 M rays aimed exactly at shared edges and vertices of the closed synthetic mesh, restricted to targets
  that are not on the silhouette: baseline leaks 91,398 (5.3%), new 0. Scalar kernels, 1.6 M rays on synth:300000: 0.
- Degenerate and non-finite triangles are dropped at build (bust_a: 10).
- `tests/accel_edge.c` (run at the end of `tests/accel_run.sh`): 18 cases pass on both the AVX2 and the scalar
  kernels: empty scene, single triangle, degenerate-only scene, strict tmin/tmax limits, origin on the surface,
  ray in the triangle's plane, zero direction, rays through a vertex and an edge, stepping by tmin.

## Not done
- No Embree backend, no spatial splits.
- Incoherent rays on multi-million-triangle meshes are memory bound; node prefetch and a more compact (quantised)
  node are the next things to try.
- Top-level SAH passes are sequential per node (parallelism is across subtrees), so the 2-thread gain is below 2x.
