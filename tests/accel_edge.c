/* accel_edge.c - edge cases of core/bvh.c: empty scene, one triangle, degenerate triangles, tmin/tmax limits,
 * rays starting on the surface, axis-parallel rays, zero-length direction. Prints PASS/FAIL per case; exit 1 on FAIL.
 * Built and run by tests/accel_run.sh (after the benchmark binary). */
#include "../core/setpiece.h"
static int fails = 0;
static void check(const char *name, int ok) { printf("  %-58s %s\n", name, ok ? "PASS" : "FAIL"); if (!ok) fails++; }
static Ray mkray(v3 o, v3 d, float tmin, float tmax) { Ray r; r.o = o; r.d = d; r.tmin = tmin; r.tmax = tmax; return r; }
int main(void) {
    Hit h; Ray r;
    { Scene sc; memset(&sc, 0, sizeof sc); sp_bvh_build(&sc); r = mkray(V3(0, 0, 1), V3(0, 0, -1), 0, SP_INF);
      check("empty scene: no hit, not occluded", !sp_intersect(&sc, &r, &h) && !sp_occluded(&sc, r.o, r.d, SP_INF)); }
    v3 P[9] = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}, /* degenerate: */ {2, 2, 2}, {2, 2, 2}, {3, 3, 3}, /* second, at z=-1: */ {0, 0, -1}, {1, 0, -1}, {0, 1, -1}};
    int tri[9] = {0, 1, 2, 3, 4, 5, 6, 7, 8};
    { Scene sc; memset(&sc, 0, sizeof sc); sc.P = P; sc.tri = tri; sc.nv = 9; sc.nt = 1; sp_bvh_build(&sc);
      r = mkray(V3(0.25f, 0.25f, 1), V3(0, 0, -1), 0, SP_INF);
      int f = sp_intersect(&sc, &r, &h);
      check("one triangle: hit, t=1, tri 0, bary (0.25,0.25)", f && fabsf(h.t - 1) < 1e-6f && h.tri == 0 && fabsf(h.bu - 0.25f) < 1e-6f && fabsf(h.bv - 0.25f) < 1e-6f);
      r.d = V3(0, 0, 1); check("one triangle: no hit behind the origin", !sp_intersect(&sc, &r, &h));
      r = mkray(V3(0.25f, 0.25f, -1), V3(0, 0, 1), 0, SP_INF); check("one triangle: back face is hit", sp_intersect(&sc, &r, &h) && h.tri == 0);
      r = mkray(V3(0.25f, 0.25f, 1), V3(0, 0, -1), 0, 1.0f); check("tmax == t: excluded (strict)", !sp_intersect(&sc, &r, &h));
      r = mkray(V3(0.25f, 0.25f, 1), V3(0, 0, -1), 0, nextafterf(1.0f, 2.0f)); check("tmax just above t: hit", sp_intersect(&sc, &r, &h));
      r = mkray(V3(0.25f, 0.25f, 1), V3(0, 0, -1), 1.0f, SP_INF); check("tmin == t: excluded (strict)", !sp_intersect(&sc, &r, &h));
      r = mkray(V3(0.25f, 0.25f, 1), V3(0, 0, -1), nextafterf(1.0f, 0.0f), SP_INF); check("tmin just below t: hit", sp_intersect(&sc, &r, &h));
      r = mkray(V3(0.25f, 0.25f, 1), V3(0, 0, -3), 0, SP_INF); check("unnormalised direction: t = 1/3", sp_intersect(&sc, &r, &h) && fabsf(h.t - 1.0f / 3) < 1e-6f);
      check("occluded within tmax, not beyond", sp_occluded(&sc, V3(0.25f, 0.25f, 1), V3(0, 0, -1), 2.0f) && !sp_occluded(&sc, V3(0.25f, 0.25f, 1), V3(0, 0, -1), 0.5f));
      check("ray leaving the surface (offset 1e-5): no self hit", !sp_occluded(&sc, V3(0.25f, 0.25f, 1e-5f), V3(0.3f, 0.1f, 0.9f), SP_INF));
      r = mkray(V3(0.25f, 0.25f, 0), V3(0, 0, 1), 0, SP_INF); check("ray starting exactly on the surface: no self hit", !sp_intersect(&sc, &r, &h));
      r = mkray(V3(-1, 0.25f, 0), V3(1, 0, 0), 0, SP_INF); check("ray in the triangle's plane: no hit, no crash", !sp_intersect(&sc, &r, &h));
      r = mkray(V3(0.25f, 0.25f, 1), V3(0, 0, 0), 0, SP_INF); check("zero direction: no hit, no crash", !sp_intersect(&sc, &r, &h) && !sp_occluded(&sc, r.o, r.d, SP_INF));
      r = mkray(V3(0, 0, 1), V3(0, 0, -1), 0, SP_INF); check("ray through a vertex: hit", sp_intersect(&sc, &r, &h) && h.bu >= 0 && h.bv >= 0 && h.bu + h.bv <= 1);
      r = mkray(V3(0.5f, 0, 1), V3(0, 0, -1), 0, SP_INF); check("ray through an edge: hit", sp_intersect(&sc, &r, &h)); }
    { Scene sc; memset(&sc, 0, sizeof sc); sc.P = P; sc.tri = tri + 3; sc.nv = 9; sc.nt = 1; sp_bvh_build(&sc);
      r = mkray(V3(2, 2, 5), V3(0, 0, -1), 0, SP_INF);
      check("only a degenerate triangle: never hit", !sp_intersect(&sc, &r, &h) && !sp_occluded(&sc, r.o, r.d, SP_INF)); }
    { Scene sc; memset(&sc, 0, sizeof sc); sc.P = P; sc.tri = tri; sc.nv = 9; sc.nt = 3; sp_bvh_build(&sc);
      r = mkray(V3(0.25f, 0.25f, 1), V3(0, 0, -1), 0, SP_INF);
      int f1 = sp_intersect(&sc, &r, &h), t1 = h.tri; float d1 = h.t; r.tmin = h.t;
      int f2 = sp_intersect(&sc, &r, &h), t2 = h.tri; float d2 = h.t; r.tmin = h.t;
      int f3 = sp_intersect(&sc, &r, &h);
      check("stepping by tmin: tri 0 at t=1, tri 2 at t=2, then nothing", f1 && t1 == 0 && fabsf(d1 - 1) < 1e-6f && f2 && t2 == 2 && fabsf(d2 - 2) < 1e-6f && !f3); }
    printf(fails ? "accel_edge: %d FAILED\n" : "accel_edge: all passed\n", fails);
    return fails != 0;
}
