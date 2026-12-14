/* sp_procs.h - glue between the procedural-shader files. procs.c owns the registry and the shared ray-probe helpers;
 * each procs_*.c file contributes a table of layers. */
#ifndef SP_PROCS_H
#define SP_PROCS_H
#include "setpiece.h"
#include "sp_noise.h"
const SpProc *sp_procs_surface(int *count);   /* procs_surface.c : metals, coatings, plastics, wear layers */
const SpProc *sp_procs_organic(int *count);   /* procs_organic.c : stone, wood, leather, fabric, ground */
const SpProc *sp_procs_optics(int *count);    /* procs_optics.c  : glass, coatings, displays, emissive, image textures */
/* Shared probes implemented in procs.c (they cast short rays; call them only when hit->depth <= 1 to stay fast):
 *   sp_probe_edge   0..1, how convex/exposed the surface is within `radius` (1 on sharp outer edges): edge wear, highlights
 *   sp_probe_cavity 0..1, how occluded/concave within `radius` (1 deep in crevices): dirt, oil, patina
 *   sp_probe_round  returns a normal smoothed across edges within `radius` (render-time bevel)                         */
float sp_probe_edge(const Scene *sc, const Hit *hit, float radius, RNG *rng);
float sp_probe_cavity(const Scene *sc, const Hit *hit, float radius, RNG *rng);
v3 sp_probe_round(const Scene *sc, const Hit *hit, v3 N, float radius, RNG *rng);
#endif
