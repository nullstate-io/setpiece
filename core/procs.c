/* procs.c - registry of procedural shader layers + shared ray probes (baseline). A layer edits the MatSample in place.
 * Coordinates: use hit->Po (object space, metres) so textures stick to parts under exploded-view transforms. */
#include "sp_procs.h"

static const SpParamDef P_NOISE[] = { {"scale", {200, 0, 0, 0}, 1, "features per metre"}, {"color2", {0.2f, 0.2f, 0.2f, 0}, 3, "second colour"},
                                      {"amount", {0.5f, 0, 0, 0}, 1, "blend amount"}, {"roughness_var", {0.1f, 0, 0, 0}, 1, "roughness variation"} };
static void ev_noise(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float n = sp_fbm(v3scale(hit->Po, pp[0]), 4, 2.0f, 0.5f) * 0.5f + 0.5f;
    ms->base = v3lerp(ms->base, V3(pp[4], pp[5], pp[6]), n * pp[8]);
    ms->roughness = sp_clamp(ms->roughness + (n - 0.5f) * pp[12], 0.02f, 1);
}
static const SpParamDef P_CHECK[] = { {"scale", {10, 0, 0, 0}, 1, "checks per metre"}, {"color2", {0.1f, 0.1f, 0.1f, 0}, 3, "second colour"} };
static void ev_checker(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 p = v3scale(hit->Po, pp[0]);
    if (((int)floorf(p.x) + (int)floorf(p.y) + (int)floorf(p.z)) & 1) ms->base = V3(pp[4], pp[5], pp[6]);
}
static const SpProc BASE[] = {
    {"noise", "generic fbm colour/roughness variation blended over the base colour", P_NOISE, 4, ev_noise},
    {"checker", "3D checker (test pattern)", P_CHECK, 2, ev_checker},
};

static SpProc *g_all; static int g_n;
static void build(void) {
    if (g_all) return;
    int n0 = (int)(sizeof BASE / sizeof BASE[0]), n1, n2, n3;
    const SpProc *a = sp_procs_surface(&n1), *b = sp_procs_organic(&n2), *c = sp_procs_optics(&n3);
    SpProc *all = malloc(sizeof(SpProc) * (size_t)(n0 + n1 + n2 + n3 + 1));
    memcpy(all, BASE, sizeof(SpProc) * (size_t)n0);
    if (n1) memcpy(all + n0, a, sizeof(SpProc) * (size_t)n1);
    if (n2) memcpy(all + n0 + n1, b, sizeof(SpProc) * (size_t)n2);
    if (n3) memcpy(all + n0 + n1 + n2, c, sizeof(SpProc) * (size_t)n3);
    g_n = n0 + n1 + n2 + n3; g_all = all;
}
const SpProc *sp_procs(int *count) { build(); if (count) *count = g_n; return g_all; }
int sp_proc_find(const char *name) { int n; const SpProc *p = sp_procs(&n); for (int i = 0; i < n; i++) if (!strcmp(p[i].name, name)) return i; return -1; }
void sp_procs_init(Scene *sc) { build(); }

/* ---- shared ray probes ----
 * All three are deterministic given the RNG, cost 4-8 short rays, and are no-ops for hit->depth > 1.
 * They use a fixed ring of directions rotated by ONE random number per call: the integrands are continuous in the
 * ring angle, so the per-sample estimate is already smooth and converges cleanly at 8-16 spp.
 *
 * Convex probe (edge + round): the ray origin is pushed slightly INSIDE the solid and rays run parallel to the
 * surface. On a flat or concave area they stay inside the solid and hit nothing; near a convex edge they leave through
 * the adjacent face (a back-face hit) after a distance equal to the distance to that edge in that direction. */
/* Rays per probe call. Each call rotates the ring by a fresh random angle, so the directions a pixel sees are
 * rays x samples; the ring shrinks as the sample count grows and every tier still covers at least as many directions
 * per pixel as the 6-ray ring does at draft sample counts (6 spp x 6 rays). */
static inline int probe_rays(const Scene *sc, const Hit *hit) {
    int spp = sc->rs.spp, n = spp >= 64 ? 2 : spp >= 32 ? 3 : spp >= 12 ? 4 : 6;
    return hit->depth == 0 ? n : (n > 2 ? n - 1 : 2);
}
static inline v3 probe_tri_ns(const Scene *sc, const Hit *h) {   /* interpolated normal of the triangle a probe ray hit */
    const int *ix = &sc->tri[3 * h->tri]; float w = 1 - h->bu - h->bv;
    v3 ns = v3add(v3add(v3scale(sc->N[ix[0]], w), v3scale(sc->N[ix[1]], h->bu)), v3scale(sc->N[ix[2]], h->bv));
    v3 ng = sc->tri_ng[h->tri]; float l = v3len(ns);
    if (l < 1e-8f) return ng;
    ns = v3scale(ns, 1 / l); return v3dot(ns, ng) < 0 ? v3neg(ns) : ns;
}
/* returns the mean edge weight (0 on flats, 0.5 exactly on a 90 degree edge, up to 0.75 on a box corner) and the
 * weighted mean of the neighbouring faces' normals. cos_hi/cos_lo: dihedral angles below acos(cos_hi) are ignored
 * (tessellation facets), above acos(cos_lo) count fully. */
static float probe_convex(const Scene *sc, const Hit *hit, float radius, RNG *rng, float cos_hi, float cos_lo, v3 *nsum) {
    v3 t, b, n = hit->front ? hit->Ng : v3neg(hit->Ng), ns = hit->front ? hit->Ns : v3neg(hit->Ns);
    sp_onb(n, &t, &b);
    const int NS = probe_rays(sc, hit);
    float rot = rnd(rng), acc = 0; v3 sum = V3(0, 0, 0);
    v3 o = v3madd(hit->P, n, -radius * 0.12f);
    for (int i = 0; i < NS; i++) {
        float ph = 2 * SP_PI * (i + rot) / NS; v3 d = v3add(v3scale(t, cosf(ph)), v3scale(b, sinf(ph)));
        Ray r = {o, d, 0, radius}; Hit h;
        if (!sp_intersect(sc, &r, &h) || h.tri < 0) continue;
        if (sc->tri_obj[h.tri] != hit->obj || v3dot(sc->tri_ng[h.tri], d) < 0.02f) continue;   /* must leave the same solid */
        v3 nn = probe_tri_ns(sc, &h);
        float x = h.t / radius, w = (1 - x * x) * sp_smoothstep(cos_hi, cos_lo, v3dot(nn, ns));
        acc += w; sum = v3madd(sum, nn, w);
    }
    if (nsum) *nsum = v3scale(sum, 1.0f / NS);
    return acc / NS;
}
/* 0..1 soft convex-edge mask: 1 on a sharp outer edge, ~0.68 at radius/4, ~0.39 at radius/2, 0 beyond `radius`. */
float sp_probe_edge(const Scene *sc, const Hit *hit, float radius, RNG *rng) {
    if (hit->depth > 1 || hit->tri < 0 || radius <= 0 || !hit->front) return 0;
    if (hit->footprint > 0 && radius < 0.2f * hit->footprint) return 0;              /* far below a pixel: nothing to show */
    float m = probe_convex(sc, hit, radius, rng, 0.966f /* 15 deg */, 0.766f /* 40 deg */, NULL);
    return sp_clamp(2.0f * m, 0, 1);
}
/* 0..1 soft concavity mask: 0 on open surfaces, ~0.8 in the root of a 90 degree inside corner, 1 in grooves/holes. */
float sp_probe_cavity(const Scene *sc, const Hit *hit, float radius, RNG *rng) {
    if (hit->depth > 1 || hit->tri < 0 || radius <= 0) return 0;
    if (hit->depth > 0 && hit->footprint > 0 && radius < 0.2f * hit->footprint) return 0;   /* behind a blurry bounce: far below the footprint */
    v3 t, b, n = hit->front ? hit->Ng : v3neg(hit->Ng); sp_onb(n, &t, &b);
    const int NS = probe_rays(sc, hit);
    float rot = rnd(rng), acc = 0;
    float eps = 1e-5f * (1 + fmaxf(fabsf(hit->P.x), fmaxf(fabsf(hit->P.y), fabsf(hit->P.z)))) + radius * 0.02f;
    v3 o = v3madd(hit->P, n, eps);
    for (int i = 0; i < NS; i++) {
        float ph = 2 * SP_PI * (i + rot) / NS, z = (i & 1) ? 0.34f : 0.72f, s = sqrtf(1 - z * z);
        v3 d = v3add(v3add(v3scale(t, cosf(ph) * s), v3scale(b, sinf(ph) * s)), v3scale(n, z));
        Ray r = {o, d, 0, radius}; Hit h;
        if (sp_intersect(sc, &r, &h)) acc += 1 - h.t / radius;
    }
    return sp_clamp(acc / NS * 1.6f, 0, 1);
}
/* Render-time rounded (bevelled) convex edges: returns N blended toward the neighbouring face normal within `radius`
 * of an edge. Both sides of a 90 degree edge meet at the 45 degree normal, so the highlight is continuous across it. */
v3 sp_probe_round(const Scene *sc, const Hit *hit, v3 N, float radius, RNG *rng) {
    if (hit->depth > 1 || hit->tri < 0 || radius <= 0 || !hit->front) return N;
    if (hit->footprint > 0 && radius < 0.2f * hit->footprint) return N;
    v3 sum; float m = probe_convex(sc, hit, radius, rng, 0.990f /* 8 deg */, 0.906f /* 25 deg */, &sum);
    if (m <= 1e-4f) return N;
    v3 r = v3add(v3scale(N, 1 - sp_clamp(m, 0, 0.75f)), sum);
    if (v3dot(r, hit->wo) < 0.02f && v3dot(N, hit->wo) > 0.02f) r = v3madd(r, hit->wo, 0.02f - v3dot(r, hit->wo));
    return v3norm(r);
}
