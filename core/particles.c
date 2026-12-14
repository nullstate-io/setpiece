/* particles.c - analytic particle primitives: spheres, (tapered) capsules, thin discs and quads, with their own BVH.
 * Full documentation: docs/PARTICLES.md.  Python generator: setpiece/particles.py.
 *
 * SCENE JSON  ("particles" key of the core scene; one set, a list of sets, or {"sets": [...]}):
 *   { "file": "p.npy",                    float32 (or float64) table N x K, C order, path relative to the scene file
 *     "items": [ {...}, ... ],            and/or an inline list for small counts (see below)
 *     "materials": ["name", ...],         scene materials; the per-particle material column indexes this list
 *     "radius_scale": 1, "emission_scale": 1, "color_scale": [1,1,1], "alpha_scale": 1,
 *     "scale": 1, "offset": [0,0,0],      uniform scale then translation applied to positions/sizes
 *     "min_pixels": 0.4,                  sub-pixel anti-aliasing: particles whose projected radius is smaller than this
 *                                         many pixels are grown to it and made proportionally transparent (energy
 *                                         conserving); 0 disables
 *     "emit_lights": 0,                   N > 0: all emissive particles of the set are clustered into N proxy point
 *                                         lights (appended to the scene lights) so sparks/embers/bokeh actually light
 *                                         nearby surfaces without noise; those particles then show their emission
 *                                         only to camera rays (no double counting) and cast no shadows
 *     "light_radius": -1,                 proxy light bulb radius in metres (soft shadows); <0 = auto from cluster size
 *     "light_scale": 1,                   multiplier on the proxy light intensity
 *     "palette": 64 }                     max material clones used to carry per-particle colour/emission (see below)
 *
 * NPY COLUMNS (K may be 4, 7, 8, 9, 12, 13, 14 or 15; missing columns take the default):
 *    0-2  x y z      position a (sphere centre, capsule start, disc/quad centre), metres, Z up
 *    3    radius     sphere radius / capsule radius at a / disc-quad minor half-size
 *    4-6  r g b      colour: multiplies the material base colour, and is the emission colour       (default 1 1 1)
 *    7    emission   emitted radiance = colour * emission * emission_scale                        (default 0)
 *    8    material   index into "materials"                                                       (default 0)
 *    9-11 ax ay az   axis vector: capsule end b = a + axis; disc/quad: major half-axis vector      (default 0 = sphere)
 *    12   radius2    capsule: radius at b (0 = same as radius; small value = tapered streak tail)
 *                    disc/quad: roll angle in radians of the surface normal about the major axis
 *    13   type       0 sphere, 1 capsule, 2 disc (ellipse), 3 quad (rectangle)   (default: capsule when axis != 0)
 *    14   alpha      opacity 0..1 (stochastic)                                                    (default 1)
 * INLINE ITEM: {"type": "sphere"|"capsule"|"disc"|"quad", "pos": [x,y,z], "radius": r, "b": [x,y,z] | "axis": [x,y,z],
 *               "radius2": r2, "roll": rad, "normal": [x,y,z] (disc/quad alternative to axis+roll), "color": [r,g,b],
 *               "emission": e, "material": index | "name", "alpha": a}
 *
 * SHADING: a particle hit has hit->tri == -1, hit->obj == -1 and its particle index in hit->bu / hit->bv
 * (index = (int)bu + ((int)bv << 16)). sp_particles_shade() overrides base colour and emission of the MatSample with
 * the exact per-particle values. Until sp_shade calls it, per-particle colour/emission is
 * carried by quantised clones of the material ("name#p3"), so it works either way.
 * Per-particle alpha (and the min_pixels fade) is resolved INSIDE the intersection with a deterministic hash of the
 * ray and the particle index, so it also applies to shadow rays and needs nothing from the integrator.
 */
#include "setpiece.h"
#include "third_party/cJSON.h"

typedef struct { float bmin[3]; int left; float bmax[3]; int count; } PNode; /* count>0: leaf, left = first particle; else children at left, left+1 */
typedef struct { float x, y, z, r; } PBS;   /* bounding sphere per particle (exact for spheres): compact hot data for leaves */
typedef struct { PNode *nodes; int nnodes; int cap; int built; int warned; PBS *bs; } PPriv;
typedef struct { v3 bmin, bmax; int id; } PRef;

#define PF_PROXIED 1   /* emission represented by proxy lights: hide it from indirect rays */

static cJSON *J(const cJSON *o, const char *k) { return o ? cJSON_GetObjectItemCaseSensitive(o, k) : NULL; }
static float jf(const cJSON *o, const char *k, float d) { cJSON *v = J(o, k); return cJSON_IsNumber(v) ? (float)v->valuedouble : d; }
static v3 jv3(const cJSON *o, const char *k, v3 d) {
    cJSON *v = J(o, k);
    if (cJSON_IsNumber(v)) return v3s((float)v->valuedouble);
    if (!cJSON_IsArray(v) || cJSON_GetArraySize(v) < 3) return d;
    return V3((float)cJSON_GetArrayItem(v, 0)->valuedouble, (float)cJSON_GetArrayItem(v, 1)->valuedouble, (float)cJSON_GetArrayItem(v, 2)->valuedouble);
}
static inline float ax3(v3 v, int a) { return a == 0 ? v.x : (a == 1 ? v.y : v.z); }
static inline int okf(float x) { return x == x && x > -1e18f && x < 1e18f; }

/* ------------------------------------------------------------------ primitive tests */
static inline uint32_t hash_u32(uint32_t x) { x ^= x >> 16; x *= 0x7feb352dU; x ^= x >> 15; x *= 0x846ca68bU; x ^= x >> 16; return x; }
static inline float ray_hash(const Ray *r, int idx) {
    uint32_t b[6]; memcpy(b, &r->o, 12); memcpy(b + 3, &r->d, 12);
    uint32_t h = hash_u32(b[5] + 0x9e3779b9U * (uint32_t)(idx + 1));
    h = hash_u32(b[4] ^ h); h = hash_u32(b[3] ^ h); h = hash_u32(b[2] ^ h); h = hash_u32(b[1] ^ h); h = hash_u32(b[0] ^ h);
    return (h >> 8) * (1.0f / 16777216.0f);
}

/* ternary min/max: with -fno-finite-math-only fminf/fmaxf become libm calls (NaN semantics), far too slow here */
static inline float pmin(float a, float b) { return a < b ? a : b; }
static inline float pmax(float a, float b) { return a > b ? a : b; }
static inline v3 pvmin(v3 a, v3 b) { return V3(pmin(a.x, b.x), pmin(a.y, b.y), pmin(a.z, b.z)); }
static inline v3 pvmax(v3 a, v3 b) { return V3(pmax(a.x, b.x), pmax(a.y, b.y), pmax(a.z, b.z)); }

static inline int isect_sphere(v3 o, v3 d, v3 c, float r, float tmin, float tmax, float *t) {
    v3 oc = v3sub(c, o); float tc = v3dot(oc, d);
    v3 l = v3madd(oc, d, -tc); float l2 = v3dot(l, l), r2 = r * r;
    if (l2 > r2) return 0;
    float h = sqrtf(r2 - l2), t0 = tc - h;
    if (t0 > tmin && t0 < tmax) { *t = t0; return 1; }
    t0 = tc + h;
    if (t0 > tmin && t0 < tmax) { *t = t0; return 1; }
    return 0;
}

/* Rounded cone (tapered capsule): envelope of spheres from (a, ra) to (b, rb). All roots are considered so rays that
 * start inside (refraction through a glass streak) find the exit. Solved in units of the primitive size, relative to a
 * point on the ray near the primitive, to keep float precision for micron-sized particles far from the origin. */
static inline int isect_cone(v3 o, v3 d, const Particle *p, float tmin, float tmax, float *tout) {
    v3 ba = v3sub(p->b, p->a);
    float m0 = v3dot(ba, ba), ra = p->r, rb = p->r2;
    float s = 1.0f / pmax(sqrtf(m0), pmax(ra, rb));
    v3 mid = v3madd(p->a, ba, 0.5f); float ts = v3dot(v3sub(mid, o), d);
    v3 ro = v3madd(o, d, ts);
    v3 oa = v3scale(v3sub(ro, p->a), s), ob = v3scale(v3sub(ro, p->b), s);
    ba = v3scale(ba, s); ra *= s; rb *= s; m0 *= s * s;
    float lo = (tmin - ts) * s, best = (tmax - ts) * s; int found = 0;
    float rr = ra - rb, m1 = v3dot(ba, oa), m2 = v3dot(ba, d), m3 = v3dot(d, oa), m5 = v3dot(oa, oa), m6 = v3dot(ob, d), m7 = v3dot(ob, ob);
    float d2 = m0 - rr * rr, yo = m1 - ra * rr, t, y, sq;
    float k2 = d2 - m2 * m2, k1 = d2 * m3 - m1 * m2 + m2 * rr * ra, k0 = d2 * m5 - m1 * m1 + m1 * rr * ra * 2 - m0 * ra * ra;
    float h = k1 * k1 - k0 * k2;
    if (h >= 0 && fabsf(k2) > 1e-12f) {
        sq = sqrtf(h);
        t = (-sq - k1) / k2; y = yo + t * m2; if (y > 0 && y < d2 && t > lo && t < best) { best = t; found = 1; }
        t = (sq - k1) / k2; y = yo + t * m2; if (y > 0 && y < d2 && t > lo && t < best) { best = t; found = 1; }
    }
    h = m3 * m3 - m5 + ra * ra;
    if (h > 0) {
        sq = sqrtf(h);
        t = -m3 - sq; y = yo + t * m2; if (y <= 0 && t > lo && t < best) { best = t; found = 1; }
        t = -m3 + sq; y = yo + t * m2; if (y <= 0 && t > lo && t < best) { best = t; found = 1; }
    }
    h = m6 * m6 - m7 + rb * rb;
    if (h > 0) {
        sq = sqrtf(h);
        t = -m6 - sq; y = yo + t * m2; if (y >= d2 && t > lo && t < best) { best = t; found = 1; }
        t = -m6 + sq; y = yo + t * m2; if (y >= d2 && t > lo && t < best) { best = t; found = 1; }
    }
    if (!found) return 0;
    *tout = best / s + ts;
    return *tout > tmin && *tout < tmax;
}

/* Thin ellipse / rectangle: centre a, major half-axis (b - a), minor half-size r, unit normal n (precomputed). */
static inline int isect_flat(v3 o, v3 d, const Particle *p, float tmin, float tmax, float *tout, float *lx, float *ly) {
    float dn = v3dot(d, p->n); if (fabsf(dn) < 1e-7f) return 0;
    float t = v3dot(v3sub(p->a, o), p->n) / dn; if (!(t > tmin && t < tmax)) return 0;
    v3 q = v3sub(v3madd(o, d, t), p->a), u = v3sub(p->b, p->a);
    float hl2 = v3dot(u, u), x = v3dot(q, u) / hl2;                 /* -1..1 along the major axis */
    float y = v3dot(q, v3cross(p->n, u)) / (sqrtf(hl2) * p->r);     /* -1..1 along the minor axis */
    if (p->type == SP_PART_QUAD ? (fabsf(x) > 1 || fabsf(y) > 1) : (x * x + y * y > 1)) return 0;
    *tout = t; *lx = x; *ly = y; return 1;
}

static inline float slab(const PNode *n, v3 o, const float *inv, float tmin, float tmax) {
    float t0 = (n->bmin[0] - o.x) * inv[0], t1 = (n->bmax[0] - o.x) * inv[0];
    float lo = pmin(t0, t1), hi = pmax(t0, t1);
    t0 = (n->bmin[1] - o.y) * inv[1]; t1 = (n->bmax[1] - o.y) * inv[1];
    lo = pmax(lo, pmin(t0, t1)); hi = pmin(hi, pmax(t0, t1));
    t0 = (n->bmin[2] - o.z) * inv[2]; t1 = (n->bmax[2] - o.z) * inv[2];
    lo = pmax(lo, pmin(t0, t1)); hi = pmin(hi, pmax(t0, t1));
    lo = pmax(lo, tmin); hi = pmin(hi, tmax);
    return lo <= hi ? lo : SP_INF;
}

void sp_particles_shade(const Scene *sc, const Hit *hit, MatSample *ms) {
    if (hit->tri >= 0 || sc->nparticles <= 0) return;
    int idx = (int)hit->bu + ((int)hit->bv << 16);
    if (idx < 0 || idx >= sc->nparticles) return;
    const Particle *p = &sc->particles[idx];
    if (p->mat0 < 0 || p->mat0 >= sc->nmaterials) return;
    const MatSample *k = &sc->materials[p->mat0].k;
    ms->base = v3mul(k->base, p->color);
    if ((p->flags & PF_PROXIED) && hit->depth > 0) {
        /* the proxy lights carry this particle's light: for indirect rays it neither emits nor exists (opacity 0 makes
           the path continue), otherwise light sampling AT a bulb that sits next to its own proxy gives 1/d^2 fireflies */
        ms->emission = V3(0, 0, 0); ms->opacity = 0;
    } else ms->emission = v3add(v3mul(k->emission, p->color), v3scale(p->color, p->emission));
}

int sp_particles_intersect(const Scene *sc, const Ray *ray, Hit *hit, MatSample *ms) {
    const PPriv *pp = sc->particles_priv;
    if (!pp || !pp->built || pp->nnodes == 0) return 0;
    v3 o = ray->o, d = ray->d;
    float inv[3];
    inv[0] = 1.0f / (fabsf(d.x) > 1e-12f ? d.x : (d.x < 0 ? -1e-12f : 1e-12f));
    inv[1] = 1.0f / (fabsf(d.y) > 1e-12f ? d.y : (d.y < 0 ? -1e-12f : 1e-12f));
    inv[2] = 1.0f / (fabsf(d.z) > 1e-12f ? d.z : (d.z < 0 ? -1e-12f : 1e-12f));
    float tmin = ray->tmin, tmax = ray->tmax, bx = 0, by = 0;
    const PNode *nodes = pp->nodes; const Particle *P = sc->particles; const PBS *bs = pp->bs;
    if (slab(&nodes[0], o, inv, tmin, tmax) >= SP_INF) return 0;
    int stack[96]; float stack_t[96]; int sp = 0, ni = 0, best = -1;
    for (;;) {
        const PNode *n = &nodes[ni];
        if (n->count > 0) {
            for (int i = n->left, e = n->left + n->count; i < e; i++) {
                const PBS *q = &bs[i];
                v3 oc = V3(q->x - o.x, q->y - o.y, q->z - o.z); float tc = v3dot(oc, d);
                v3 lv = v3madd(oc, d, -tc); float l2 = v3dot(lv, lv), r2 = q->r * q->r;
                if (l2 > r2 || tc - q->r > tmax || tc + q->r < tmin) continue;
                const Particle *p = &P[i]; float t, lx = 0, ly = 0; int h;
                if (p->type == SP_PART_SPHERE) {
                    float hh = sqrtf(r2 - l2); t = tc - hh; h = t > tmin && t < tmax;
                    if (!h) { t = tc + hh; h = t > tmin && t < tmax; }
                }
                else if (p->type == SP_PART_CAPSULE) h = isect_cone(o, d, p, tmin, tmax, &t);
                else h = isect_flat(o, d, p, tmin, tmax, &t, &lx, &ly);
                if (!h) continue;
                if (p->transparency > 0 && ray_hash(ray, i) < p->transparency) continue;
                tmax = t; best = i; bx = lx; by = ly;
            }
        } else {
            int c1 = n->left, c2 = n->left + 1;
            float t1 = slab(&nodes[c1], o, inv, tmin, tmax), t2 = slab(&nodes[c2], o, inv, tmin, tmax);
            if (t1 < SP_INF && t2 < SP_INF) {
                if (t2 < t1) { int ti = c1; c1 = c2; c2 = ti; float tf = t1; t1 = t2; t2 = tf; }
                if (sp < 96) { stack[sp] = c2; stack_t[sp++] = t2; }
                ni = c1; continue;
            }
            if (t1 < SP_INF) { ni = c1; continue; }
            if (t2 < SP_INF) { ni = c2; continue; }
        }
        for (;;) { if (sp == 0) goto done; sp--; if (stack_t[sp] < tmax) { ni = stack[sp]; break; } }
    }
done:
    if (best < 0) return 0;
    const Particle *p = &P[best];
    hit->t = tmax; hit->tri = -1; hit->obj = -1; hit->mat = p->mat;
    hit->bu = (float)(best & 0xFFFF); hit->bv = (float)(best >> 16);
    hit->P = v3madd(o, d, tmax); hit->wo = v3neg(d);
    v3 N;
    if (p->type == SP_PART_SPHERE) {
        N = v3scale(v3sub(hit->P, p->a), 1.0f / p->r);
        hit->P = v3madd(p->a, N, p->r);   /* snap to the surface: removes float error for tiny spheres */
        hit->uv[0] = atan2f(N.y, N.x) * (0.5f / SP_PI) + 0.5f; hit->uv[1] = acosf(sp_clamp(N.z, -1, 1)) / SP_PI;
    } else if (p->type == SP_PART_CAPSULE) {
        v3 ba = v3sub(p->b, p->a), pa = v3sub(hit->P, p->a);
        float rr = p->r - p->r2, m0 = v3dot(ba, ba), d2 = m0 - rr * rr;
        float s = d2 > 0 ? sp_clamp((v3dot(ba, pa) - p->r * rr) / d2, 0, 1) : 0;
        N = v3sub(pa, v3scale(ba, s));
        hit->uv[0] = s; hit->uv[1] = 0.5f;
    } else {
        N = p->n; hit->uv[0] = bx * 0.5f + 0.5f; hit->uv[1] = by * 0.5f + 0.5f;
    }
    float l = v3len(N); N = l > 1e-20f ? v3scale(N, 1 / l) : hit->wo;
    hit->Ng = hit->Ns = N; hit->Po = hit->P;
    hit->front = v3dot(hit->wo, N) > 0;
    hit->depth = 0; hit->footprint = 0;
    if (ms) { *ms = sc->materials[hit->mat].k; ms->N = hit->front ? N : v3neg(N); sp_particles_shade(sc, hit, ms); }
    return 1;
}

/* Clean emissive layer (used by denoise.c): radiance of the EMISSIVE particles along a ray, composited front
 * to back with their exact opacity (no stochastic alpha, so the result is noise-free); non-emissive particles are
 * ignored. Returns the transmittance through the emissive particles (1 = none on the ray); *tnear = nearest such hit. */
float sp_particles_emission(const Scene *sc, const Ray *ray, v3 *Le_out, float *tnear) {
    const PPriv *pp = sc->particles_priv;
    *Le_out = V3(0, 0, 0); if (tnear) *tnear = SP_INF;
    if (!pp || !pp->built || pp->nnodes == 0) return 1.0f;
    v3 o = ray->o, d = ray->d; float inv[3];
    inv[0] = 1.0f / (fabsf(d.x) > 1e-12f ? d.x : (d.x < 0 ? -1e-12f : 1e-12f));
    inv[1] = 1.0f / (fabsf(d.y) > 1e-12f ? d.y : (d.y < 0 ? -1e-12f : 1e-12f));
    inv[2] = 1.0f / (fabsf(d.z) > 1e-12f ? d.z : (d.z < 0 ? -1e-12f : 1e-12f));
    float tmin = ray->tmin, tmax = ray->tmax;
    const PNode *nodes = pp->nodes; const Particle *P = sc->particles; const PBS *bs = pp->bs;
    if (slab(&nodes[0], o, inv, tmin, tmax) >= SP_INF) return 1.0f;
    enum { MAXH = 48 }; float ht[MAXH]; int hi[MAXH]; int nh = 0;
    int stack[96], sp = 0, ni = 0;
    for (;;) {
        const PNode *n = &nodes[ni];
        if (n->count > 0) {
            for (int i = n->left, e = n->left + n->count; i < e; i++) {
                const Particle *p = &P[i];
                if (!(p->emission > 0) && !(p->mat0 >= 0 && p->mat0 < sc->nmaterials && v3maxc(sc->materials[p->mat0].k.emission) > 0)) continue;
                const PBS *q = &bs[i];
                v3 oc = V3(q->x - o.x, q->y - o.y, q->z - o.z); float tc = v3dot(oc, d);
                v3 lv = v3madd(oc, d, -tc); float l2 = v3dot(lv, lv), r2 = q->r * q->r;
                if (l2 > r2 || tc - q->r > tmax || tc + q->r < tmin) continue;
                float t, lx, ly; int h;
                if (p->type == SP_PART_SPHERE) { float hh = sqrtf(r2 - l2); t = tc - hh; h = t > tmin && t < tmax; if (!h) { t = tc + hh; h = t > tmin && t < tmax; } }
                else if (p->type == SP_PART_CAPSULE) h = isect_cone(o, d, p, tmin, tmax, &t);
                else h = isect_flat(o, d, p, tmin, tmax, &t, &lx, &ly);
                if (!h) continue;
                if (nh == MAXH && t >= ht[MAXH - 1]) continue;   /* list full: keep the nearest MAXH */
                int k = nh < MAXH ? nh++ : MAXH - 1;
                while (k > 0 && ht[k - 1] > t) { ht[k] = ht[k - 1]; hi[k] = hi[k - 1]; k--; }
                ht[k] = t; hi[k] = i;
            }
        } else {
            int c1 = n->left, c2 = n->left + 1;
            float t1 = slab(&nodes[c1], o, inv, tmin, tmax), t2 = slab(&nodes[c2], o, inv, tmin, tmax);
            if (t1 < SP_INF && t2 < SP_INF) { if (sp < 96) stack[sp++] = c2; ni = c1; continue; }
            if (t1 < SP_INF) { ni = c1; continue; }
            if (t2 < SP_INF) { ni = c2; continue; }
        }
        if (sp == 0) break;
        ni = stack[--sp];
    }
    float T = 1.0f; v3 L = V3(0, 0, 0);
    for (int k = 0; k < nh && T > 1e-3f; k++) {
        const Particle *p = &P[hi[k]]; float a = 1.0f - p->transparency, occ = a;
        v3 E = v3scale(p->color, p->emission);
        if (p->mat0 >= 0 && p->mat0 < sc->nmaterials) {
            const MatSample *m = &sc->materials[p->mat0].k;
            E = v3add(E, v3mul(m->emission, p->color));
            /* only a dark, opaque body hides what is behind it; a glowing glass or pale particle (rain streak with a
               faint glow) still shows the scene through / on itself, so its emission is purely additive */
            if (m->transmission > 0.05f || v3maxc(m->base) > 0.1f) occ = 0;
        }
        L = v3madd(L, E, T * a); T *= 1.0f - occ;
    }
    if (nh > 0 && tnear) *tnear = ht[0];
    *Le_out = L;
    return T;
}

/* ------------------------------------------------------------------ BVH build (binned SAH, self-contained) */
static inline float barea(v3 mn, v3 mx) { v3 d = v3sub(mx, mn); return d.x * d.y + d.y * d.z + d.z * d.x; }
enum { PNB = 16, PLEAF = 8 };

static int pbuild(PPriv *b, PRef *refs, int first, int n, int ni) {
    v3 mn = v3s(SP_INF), mx = v3s(-SP_INF), cmn = v3s(SP_INF), cmx = v3s(-SP_INF);
    for (int i = first; i < first + n; i++) {
        mn = pvmin(mn, refs[i].bmin); mx = pvmax(mx, refs[i].bmax);
        v3 c = v3add(refs[i].bmin, refs[i].bmax); cmn = pvmin(cmn, c); cmx = pvmax(cmx, c);
    }
    PNode *nd = &b->nodes[ni];
    nd->bmin[0] = mn.x; nd->bmin[1] = mn.y; nd->bmin[2] = mn.z; nd->bmax[0] = mx.x; nd->bmax[1] = mx.y; nd->bmax[2] = mx.z;
    if (n <= PLEAF) { nd->left = first; nd->count = n; return ni; }
    int best_axis = -1, best_split = 0; float best = SP_INF;
    v3 ce = v3sub(cmx, cmn);
    int big = ce.x > ce.y ? (ce.x > ce.z ? 0 : 2) : (ce.y > ce.z ? 1 : 2);
    for (int a = 0; a < 3; a++) {
        if (n > 8192 && a != big) continue;   /* large nodes: longest axis only (build speed) */
        float lo = ax3(cmn, a), hi = ax3(cmx, a);
        if (!(hi - lo > 1e-12f)) continue;
        v3 bmn[PNB], bmx[PNB]; int cnt[PNB];
        for (int i = 0; i < PNB; i++) { bmn[i] = v3s(SP_INF); bmx[i] = v3s(-SP_INF); cnt[i] = 0; }
        float k = PNB * 0.9999f / (hi - lo);
        for (int i = first; i < first + n; i++) {
            int bi = (int)((ax3(refs[i].bmin, a) + ax3(refs[i].bmax, a) - lo) * k); if (bi < 0) bi = 0; if (bi >= PNB) bi = PNB - 1;
            cnt[bi]++; bmn[bi] = pvmin(bmn[bi], refs[i].bmin); bmx[bi] = pvmax(bmx[bi], refs[i].bmax);
        }
        float ra[PNB]; int rcnt[PNB]; v3 rmn = v3s(SP_INF), rmx = v3s(-SP_INF); int rc = 0;
        for (int i = PNB - 1; i > 0; i--) { rmn = pvmin(rmn, bmn[i]); rmx = pvmax(rmx, bmx[i]); rc += cnt[i]; ra[i] = rc ? barea(rmn, rmx) : 0; rcnt[i] = rc; }
        v3 lmn = v3s(SP_INF), lmx = v3s(-SP_INF); int lc = 0;
        for (int i = 0; i < PNB - 1; i++) {
            lmn = pvmin(lmn, bmn[i]); lmx = pvmax(lmx, bmx[i]); lc += cnt[i];
            if (lc == 0 || rcnt[i + 1] == 0) continue;
            float cost = barea(lmn, lmx) * lc + ra[i + 1] * rcnt[i + 1];
            if (cost < best) { best = cost; best_axis = a; best_split = i; }
        }
    }
    int mid;
    if (best_axis < 0) {
        if (n <= 16) { nd->left = first; nd->count = n; return ni; }
        mid = first + n / 2;
    } else {
        float lo = ax3(cmn, best_axis), hi = ax3(cmx, best_axis), k = PNB * 0.9999f / (hi - lo);
        int i = first, j = first + n - 1;
        while (i <= j) {
            int bi = (int)((ax3(refs[i].bmin, best_axis) + ax3(refs[i].bmax, best_axis) - lo) * k); if (bi < 0) bi = 0; if (bi >= PNB) bi = PNB - 1;
            if (bi <= best_split) i++;
            else { PRef t = refs[i]; refs[i] = refs[j]; refs[j] = t; j--; }
        }
        mid = i;
        if (mid == first || mid == first + n) mid = first + n / 2;
    }
    int c = b->nnodes; b->nnodes += 2;               /* siblings are adjacent: one cache line per pair */
    b->nodes[ni].left = c; b->nodes[ni].count = 0;
    pbuild(b, refs, first, mid - first, c);
    pbuild(b, refs, mid, first + n - mid, c + 1);
    return ni;
}

static void pbounds(const Particle *p, v3 *mn, v3 *mx) {
    if (p->type == SP_PART_SPHERE) { *mn = v3sub(p->a, v3s(p->r)); *mx = v3add(p->a, v3s(p->r)); }
    else if (p->type == SP_PART_CAPSULE) {
        *mn = pvmin(v3sub(p->a, v3s(p->r)), v3sub(p->b, v3s(p->r2))); *mx = pvmax(v3add(p->a, v3s(p->r)), v3add(p->b, v3s(p->r2)));
    } else {
        v3 u = v3sub(p->b, p->a); float hl = v3len(u);
        v3 v = v3scale(v3cross(p->n, u), hl > 0 ? p->r / hl : 0);
        v3 e = V3(fabsf(u.x) + fabsf(v.x), fabsf(u.y) + fabsf(v.y), fabsf(u.z) + fabsf(v.z));
        *mn = v3sub(p->a, e); *mx = v3add(p->a, e);
    }
    v3 pad = v3scale(v3sub(*mx, *mn), 1e-4f); pad = v3add(pad, v3s(1e-9f));
    *mn = v3sub(*mn, pad); *mx = v3add(*mx, pad);
}

void sp_particles_init(Scene *sc) {
    PPriv *pp = sc->particles_priv;
    int n = sc->nparticles;
    if (n <= 0 || !sc->particles) return;
    if (!pp) { pp = calloc(1, sizeof *pp); sc->particles_priv = pp; }
    if (pp->built) return;
    double t0 = sp_now();
    PRef *refs = malloc(sizeof(PRef) * (size_t)n);
    pp->nodes = aligned_alloc(64, ((sizeof(PNode) * (size_t)(2 * n + 4)) + 63) / 64 * 64);
    if (!refs || !pp->nodes) { fprintf(stderr, "setpiece: particles: out of memory building BVH (%d particles dropped)\n", n); free(refs); sc->nparticles = 0; return; }
    for (int i = 0; i < n; i++) { pbounds(&sc->particles[i], &refs[i].bmin, &refs[i].bmax); refs[i].id = i; }
    pp->nnodes = 2;   /* root at 0; sibling pairs start at even indices = 64-byte aligned */
    pbuild(pp, refs, 0, n, 0);
    int *perm = malloc(sizeof(int) * (size_t)n);
    for (int i = 0; i < n; i++) perm[i] = refs[i].id;
    free(refs);
    Particle *np = malloc(sizeof(Particle) * (size_t)n);
    pp->bs = malloc(sizeof(PBS) * (size_t)n);
    if (np && perm && pp->bs) {
        for (int i = 0; i < n; i++) {
            np[i] = sc->particles[perm[i]];
            const Particle *p = &np[i]; PBS *q = &pp->bs[i]; v3 c = p->a; float r = p->r;
            if (p->type == SP_PART_CAPSULE) { c = v3madd(p->a, v3sub(p->b, p->a), 0.5f); r = 0.5f * v3len(v3sub(p->b, p->a)) + fmaxf(p->r, p->r2); }
            else if (p->type != SP_PART_SPHERE) { float hl = v3len(v3sub(p->b, p->a)); r = sqrtf(hl * hl + p->r * p->r); }
            q->x = c.x; q->y = c.y; q->z = c.z; q->r = p->type == SP_PART_SPHERE ? r : r * 1.0001f;
        }
        free(sc->particles); sc->particles = np; pp->cap = n; pp->built = 1;
    }
    else { fprintf(stderr, "setpiece: particles: out of memory (particles dropped)\n"); sc->nparticles = 0; }
    free(perm);
    if (n > 20000) fprintf(stderr, "setpiece: particles: %d primitives, BVH %d nodes in %.2fs\n", n, pp->nnodes, sp_now() - t0);
}

/* ------------------------------------------------------------------ loading */
static float *read_npy_table(const char *path, int *rows, int *cols) {
    FILE *f = fopen(path, "rb"); if (!f) return NULL;
    unsigned char hd[12]; float *out = NULL; char *h = NULL;
    if (fread(hd, 1, 10, f) != 10 || memcmp(hd, "\x93NUMPY", 6)) goto fail;
    size_t hl = hd[8] | (hd[9] << 8);
    if (hd[6] >= 2) { if (fread(hd + 10, 1, 2, f) != 2) goto fail; hl |= ((size_t)hd[10] << 16) | ((size_t)hd[11] << 24); }
    if (hl > 65536) goto fail;
    h = malloc(hl + 1); if (fread(h, 1, hl, f) != hl) goto fail; h[hl] = 0;
    int f8 = strstr(h, "<f8") != NULL;
    if (!f8 && !strstr(h, "<f4")) { fprintf(stderr, "setpiece: particles: %s must be float32 or float64 little-endian\n", path); goto fail; }
    if (strstr(h, "True")) { fprintf(stderr, "setpiece: particles: %s is Fortran-ordered (save a C-ordered array)\n", path); goto fail; }
    const char *s = strstr(h, "'shape'"); if (!s) goto fail; s = strchr(s, '('); if (!s) goto fail;
    long n = strtol(s + 1, (char **)&s, 10), k = 1;
    while (*s == ' ') s++;
    if (*s == ',') { s++; while (*s == ' ') s++; if (*s != ')') k = strtol(s, NULL, 10); }
    if (n < 0 || k < 1 || k > 64 || n > 200000000L) goto fail;
    out = malloc(sizeof(float) * (size_t)(n * k + 1));
    if (!out) goto fail;
    if (f8) {
        double buf[512]; size_t tot = (size_t)(n * k), done = 0;
        while (done < tot) { size_t c = tot - done < 512 ? tot - done : 512; if (fread(buf, 8, c, f) != c) { free(out); out = NULL; goto fail; } for (size_t i = 0; i < c; i++) out[done + i] = (float)buf[i]; done += c; }
    } else if (fread(out, 4, (size_t)(n * k), f) != (size_t)(n * k)) { free(out); out = NULL; goto fail; }
    *rows = (int)n; *cols = (int)k;
fail:
    free(h); fclose(f); return out;
}

typedef struct {
    Scene *sc; PPriv *pp;
    int mats[64]; int nmats;
    float radius_scale, emission_scale, alpha_scale, scale, min_pixels, light_scale, light_radius;
    v3 color_scale, offset;
    int emit_lights, max_pal;
    /* palette of material clones carrying quantised colour/emission */
    int *tab[64]; struct { int slot; int q[4]; int mat; } *pal; int npal;
    /* emissive particles collected for proxy lights */
    v3 *epos, *epow; int ne, ecap;
    int first, skipped;
} SetCtx;

static void dequant(const int *q, v3 *c, float *e) {
    *c = V3(sp_sqr(q[0] / 15.0f), sp_sqr(q[1] / 15.0f), sp_sqr(q[2] / 15.0f));
    *e = q[3] > 0 ? powf(2.0f, (q[3] - 31) * 0.5f) : 0;
}

/* Material index carrying (colour, emission) for a particle of material slot `slot`. */
static int palette_mat(SetCtx *cx, int slot, v3 color, float emission) {
    Scene *sc = cx->sc; int src = cx->mats[slot];
    v3 c = color; float e = emission;
    if (e > 0) { float m = v3maxc(c); if (m > 0) { c = v3scale(c, 1 / m); e *= m; } else e = 0; }
    int q[4];
    q[0] = (int)(sqrtf(sp_clamp(c.x, 0, 1)) * 15 + 0.5f); q[1] = (int)(sqrtf(sp_clamp(c.y, 0, 1)) * 15 + 0.5f); q[2] = (int)(sqrtf(sp_clamp(c.z, 0, 1)) * 15 + 0.5f);
    q[3] = e > 0 ? 1 + (int)sp_clamp(floorf(2 * log2f(e) + 30.5f), 0, 62) : 0;
    int mat_emissive = v3maxc(sc->materials[src].k.emission) > 0;
    if (q[0] == 15 && q[1] == 15 && q[2] == 15 && q[3] == 0 && !(cx->emit_lights > 0 && mat_emissive)) return src;
    uint32_t key = (uint32_t)(q[0] | (q[1] << 4) | (q[2] << 8) | (q[3] << 12));
    if (!cx->tab[slot]) { cx->tab[slot] = malloc(sizeof(int) << 18); for (int i = 0; i < (1 << 18); i++) cx->tab[slot][i] = -1; }
    int *tb = cx->tab[slot];
    if (tb[key] >= 0) return tb[key];
    if (cx->npal >= cx->max_pal) {   /* palette full: nearest existing clone of the same slot and emissive class */
        int bi = -1; float bd = SP_INF;
        for (int i = 0; i < cx->npal; i++) {
            if (cx->pal[i].slot != slot) continue;
            const int *p = cx->pal[i].q;
            float dd = sp_sqr((float)(p[0] - q[0])) + sp_sqr((float)(p[1] - q[1])) + sp_sqr((float)(p[2] - q[2])) + sp_sqr((p[3] - q[3]) * 1.5f);
            if ((p[3] > 0) != (q[3] > 0)) dd += 1e6f;
            if (dd < bd) { bd = dd; bi = i; }
        }
        if (bi >= 0 && bd < 1e6f) { tb[key] = cx->pal[bi].mat; return tb[key]; }
        if (!cx->pp->warned) { cx->pp->warned = 1; fprintf(stderr, "setpiece: particles: colour/emission palette full (%d); raise \"palette\"\n", cx->max_pal); }
        if (bi >= 0) { tb[key] = cx->pal[bi].mat; return tb[key]; }
        return src;
    }
    Material m = sc->materials[src];
    v3 qc; float qe; dequant(q, &qc, &qe);
    m.k.emission = v3add(v3mul(m.k.emission, qc), v3scale(qc, qe));
    m.k.base = v3mul(m.k.base, qc);
    if (cx->emit_lights > 0 && v3maxc(m.k.emission) > 0) m.no_shadow = 1;
    char nm[SP_NAME]; snprintf(nm, sizeof nm, "%.80s#p%d", sc->materials[src].name, cx->npal); memcpy(m.name, nm, SP_NAME);
    int mi = sp_material_add(sc, &m);
    cx->pal[cx->npal].slot = slot; memcpy(cx->pal[cx->npal].q, q, sizeof q); cx->pal[cx->npal].mat = mi; cx->npal++;
    tb[key] = mi;
    return mi;
}

static float pixel_size_at(const Scene *sc, v3 p) {   /* world size of one pixel at point p */
    const Camera *c = &sc->cam; int h = sc->rs.height > 0 ? sc->rs.height : 1;
    if (c->ortho) return c->ortho_height / h;
    if (!(c->tan_half_fov > 0)) return 0;
    float z = v3dot(v3sub(p, c->pos), c->fwd); if (z < 0) z = v3len(v3sub(p, c->pos));
    return 2 * z * c->tan_half_fov / h;
}

/* raw: a, b (= a + axis), r, r2 (or roll), type (-1 auto), color, emission, alpha; n = optional normal for flats */
static void add_particle(SetCtx *cx, Particle p, int slot, float alpha, int has_normal) {
    Scene *sc = cx->sc;
    v3 axis = v3scale(v3sub(p.b, p.a), cx->scale);
    p.a = v3add(v3scale(p.a, cx->scale), cx->offset); p.b = v3add(p.a, axis);
    p.r *= cx->radius_scale * cx->scale;
    float alen = v3len(axis);
    if (!okf(p.a.x) || !okf(p.a.y) || !okf(p.a.z) || !okf(alen) || !okf(p.r) || !(p.r > 0)) { cx->skipped++; return; }
    if (p.type < 0) p.type = alen > 0 ? SP_PART_CAPSULE : SP_PART_SPHERE;
    if (p.type > SP_PART_QUAD) p.type = SP_PART_SPHERE;
    if (p.type == SP_PART_CAPSULE) {
        p.r2 = p.r2 > 0 ? p.r2 * cx->radius_scale * cx->scale : p.r;
        if (!okf(p.r2)) p.r2 = p.r;
        if (alen <= fabsf(p.r - p.r2) * 1.0001f) {   /* one end swallows the other: it is a sphere */
            if (p.r2 > p.r) { p.a = p.b; p.r = p.r2; }
            p.type = SP_PART_SPHERE;
        }
    }
    if (p.type == SP_PART_DISC || p.type == SP_PART_QUAD) {
        float roll = okf(p.r2) ? p.r2 : 0; v3 u, t, bt;
        if (has_normal) {
            p.n = v3norm(p.n);
            if (alen > 0) { u = v3sub(axis, v3scale(p.n, v3dot(axis, p.n))); if (v3len(u) < 1e-6f * alen) { sp_onb(p.n, &u, &bt); } u = v3scale(v3norm(u), alen); }
            else { sp_onb(p.n, &u, &bt); u = v3scale(u, p.r); }
        } else {
            if (alen > 0) u = axis; else { u = V3(p.r, 0, 0); }
            v3 un = v3norm(u); sp_onb(un, &t, &bt);
            v3 v = v3add(v3scale(t, cosf(roll)), v3scale(bt, sinf(roll)));
            p.n = v3norm(v3cross(un, v));
        }
        p.b = v3add(p.a, u); alen = v3len(u); p.r2 = roll;
    }
    if (p.type == SP_PART_SPHERE) { p.b = p.a; p.r2 = p.r; alen = 0; }
    /* emissive power before any anti-aliasing growth: average projected area = surface area / 4 */
    float area;
    if (p.type == SP_PART_SPHERE) area = SP_PI * p.r * p.r;
    else if (p.type == SP_PART_CAPSULE) { float rm = 0.5f * (p.r + p.r2); area = SP_PI * rm * rm + 0.5f * SP_PI * rm * alen; }
    else area = (p.type == SP_PART_DISC ? SP_PI : 4.0f) * p.r * alen * 0.5f;
    alpha = sp_clamp(alpha * cx->alpha_scale, 0, 1);
    if (!(alpha > 0)) { cx->skipped++; return; }
    p.color = v3mul(p.color, cx->color_scale); p.emission *= cx->emission_scale;
    p.color = V3(fmaxf(p.color.x, 0), fmaxf(p.color.y, 0), fmaxf(p.color.z, 0));
    if (!okf(p.color.x) || !okf(p.color.y) || !okf(p.color.z)) p.color = V3(1, 1, 1);
    if (!okf(p.emission) || p.emission < 0) p.emission = 0;
    if (slot < 0 || slot >= cx->nmats) slot = 0;
    p.mat0 = cx->mats[slot];
    p.flags = 0;
    v3 Le = v3add(v3mul(sc->materials[p.mat0].k.emission, p.color), v3scale(p.color, p.emission));
    if (cx->emit_lights > 0 && v3maxc(Le) > 0) {
        p.flags |= PF_PROXIED;
        if (cx->ne >= cx->ecap) { cx->ecap = cx->ecap ? cx->ecap * 2 : 1024; cx->epos = realloc(cx->epos, sizeof(v3) * (size_t)cx->ecap); cx->epow = realloc(cx->epow, sizeof(v3) * (size_t)cx->ecap); }
        cx->epos[cx->ne] = v3madd(p.a, v3sub(p.b, p.a), p.type == SP_PART_CAPSULE ? 0.5f : 0.0f);
        cx->epow[cx->ne++] = v3scale(Le, area * alpha);
    }
    /* sub-pixel anti-aliasing: grow to min_pixels and fade by the projected-area ratio */
    if (cx->min_pixels > 0) {
        float rmin = cx->min_pixels * pixel_size_at(sc, v3madd(p.a, v3sub(p.b, p.a), p.type == SP_PART_CAPSULE ? 0.5f : 0.0f));
        if (p.type == SP_PART_SPHERE) { if (p.r < rmin) { alpha *= sp_sqr(p.r / rmin); p.r = p.r2 = rmin; } }
        else if (p.type == SP_PART_CAPSULE) {
            if (p.r < rmin || p.r2 < rmin) {
                float r0 = 0.5f * (p.r + p.r2), a0 = SP_PI * r0 * r0 + 2 * r0 * alen;
                float ra = fmaxf(p.r, rmin), rb = fmaxf(p.r2, rmin), r1 = 0.5f * (ra + rb), a1 = SP_PI * r1 * r1 + 2 * r1 * alen;
                alpha *= a0 / a1; p.r = ra; p.r2 = rb;
            }
        } else if (p.r < rmin || alen < rmin) {
            float r1 = fmaxf(p.r, rmin), l1 = fmaxf(alen, rmin);
            alpha *= (p.r * alen) / (r1 * l1);
            p.b = v3madd(p.a, v3sub(p.b, p.a), l1 / alen); p.r = r1;
        }
    }
    p.transparency = 1 - sp_clamp(alpha, 0, 1);
    if (p.transparency > 0.99995f) { cx->skipped++; return; }
    p.mat = palette_mat(cx, slot, p.color, p.emission);
    if (sc->nparticles >= cx->pp->cap) {
        int nc = cx->pp->cap ? cx->pp->cap * 2 : 1024;
        Particle *np = realloc(sc->particles, sizeof(Particle) * (size_t)nc);
        if (!np) { if (!cx->pp->warned) fprintf(stderr, "setpiece: particles: out of memory, some particles dropped\n"); cx->pp->warned = 1; cx->skipped++; return; }
        sc->particles = np; cx->pp->cap = nc;
    }
    sc->particles[sc->nparticles++] = p;
}

/* Cluster the emissive particles of a set into k proxy point lights (deterministic weighted k-means). */
static void emit_proxies(SetCtx *cx) {
    Scene *sc = cx->sc; int m = cx->ne, k = cx->emit_lights;
    if (m <= 0 || k <= 0) return;
    if (k > 256) k = 256;
    if (k > m) k = m;
    v3 *cen = malloc(sizeof(v3) * (size_t)k), *acc = calloc((size_t)k, sizeof(v3)), *pw = calloc((size_t)k, sizeof(v3));
    float *wsum = calloc((size_t)k, sizeof(float)), *spread = calloc((size_t)k, sizeof(float));
    int *asg = malloc(sizeof(int) * (size_t)m);
    int stride = m / 8192 + 1;
    /* farthest-point initialisation, starting at the brightest particle */
    int bi = 0; float bw = -1;
    for (int i = 0; i < m; i += stride) { float w = v3lum(cx->epow[i]); if (w > bw) { bw = w; bi = i; } }
    cen[0] = cx->epos[bi];
    int ns = (m + stride - 1) / stride; float *md = malloc(sizeof(float) * (size_t)ns);
    for (int i = 0; i < ns; i++) md[i] = SP_INF;
    for (int c = 1; c < k; c++) {
        int best = 0; float bdv = -1;
        for (int i = 0; i < ns; i++) {
            v3 dv = v3sub(cx->epos[i * stride], cen[c - 1]); float dd = v3dot(dv, dv); if (dd < md[i]) md[i] = dd;
            float score = md[i] * sqrtf(fmaxf(v3lum(cx->epow[i * stride]), 0) / fmaxf(bw, 1e-30f) + 1e-3f);
            if (score > bdv) { bdv = score; best = i; }
        }
        cen[c] = cx->epos[best * stride];
    }
    free(md);
    for (int it = 0; it < 6; it++) {
        for (int c = 0; c < k; c++) { acc[c] = V3(0, 0, 0); wsum[c] = 0; pw[c] = V3(0, 0, 0); spread[c] = 0; }
        for (int i = 0; i < m; i++) {
            int bc = 0; float bd = SP_INF;
            for (int c = 0; c < k; c++) { v3 dv = v3sub(cx->epos[i], cen[c]); float dd = v3dot(dv, dv); if (dd < bd) { bd = dd; bc = c; } }
            float w = v3lum(cx->epow[i]) + 1e-30f;
            asg[i] = bc; acc[bc] = v3madd(acc[bc], cx->epos[i], w); wsum[bc] += w; pw[bc] = v3add(pw[bc], cx->epow[i]); spread[bc] += w * bd;
        }
        for (int c = 0; c < k; c++) if (wsum[c] > 0) cen[c] = v3scale(acc[c], 1 / wsum[c]);
    }
    int made = 0;
    for (int c = 0; c < k; c++) {
        if (!(wsum[c] > 0) || !(v3maxc(pw[c]) > 0)) continue;
        Light L; memset(&L, 0, sizeof L);
        L.type = SP_LIGHT_POINT; snprintf(L.name, SP_NAME, "particle_light_%d", sc->nlights);
        L.pos = cen[c]; L.n = V3(0, 0, -1); L.u = V3(1, 0, 0); L.v = V3(0, 1, 0);
        float rms = sqrtf(spread[c] / wsum[c]);
        L.hw = L.hh = cx->light_radius >= 0 ? cx->light_radius : 0.1f * rms;
        L.radiance = v3scale(pw[c], cx->light_scale);   /* intensity W/sr = radiance * projected area, summed */
        L.spread = 1; L.camera_visible = 0; L.reflect_visible = 0;
        Light *nl = realloc(sc->lights, sizeof(Light) * (size_t)(sc->nlights + 1));
        if (!nl) break;
        sc->lights = nl; sc->lights[sc->nlights++] = L; made++;
    }
    fprintf(stderr, "setpiece: particles: %d emissive particles -> %d proxy point lights\n", m, made);
    free(cen); free(acc); free(pw); free(wsum); free(spread); free(asg);
}

static int load_set(Scene *sc, const cJSON *s) {
    PPriv *pp = sc->particles_priv;
    SetCtx cx; memset(&cx, 0, sizeof cx);
    cx.sc = sc; cx.pp = pp; cx.first = sc->nparticles;
    cx.radius_scale = jf(s, "radius_scale", 1); cx.emission_scale = jf(s, "emission_scale", 1); cx.alpha_scale = jf(s, "alpha_scale", 1);
    cx.color_scale = jv3(s, "color_scale", V3(1, 1, 1)); cx.scale = jf(s, "scale", 1); cx.offset = jv3(s, "offset", V3(0, 0, 0));
    cx.min_pixels = sp_clamp(jf(s, "min_pixels", 0.4f), 0, 16);
    cx.emit_lights = (int)sp_clamp(jf(s, "emit_lights", 0), 0, 256);
    cx.light_radius = jf(s, "light_radius", -1); cx.light_scale = fmaxf(jf(s, "light_scale", 1), 0);
    cx.max_pal = (int)sp_clamp(jf(s, "palette", 64), 0, 1024);
    cx.pal = malloc(sizeof(*cx.pal) * (size_t)(cx.max_pal + 1));
    if (!(cx.radius_scale > 0) || !okf(cx.radius_scale)) cx.radius_scale = 1;
    if (!(cx.scale > 0) || !okf(cx.scale)) cx.scale = 1;
    cJSON *mats = J(s, "materials"), *it;
    if (cJSON_IsString(J(s, "material"))) mats = J(s, "material");
    if (cJSON_IsString(mats)) { int mi = sp_material_find(sc, mats->valuestring); if (mi < 0) fprintf(stderr, "setpiece: particles: unknown material '%s'\n", mats->valuestring); else cx.mats[cx.nmats++] = mi; }
    else cJSON_ArrayForEach(it, mats) {
        if (cx.nmats >= 64) { fprintf(stderr, "setpiece: particles: more than 64 materials in one set (rest ignored)\n"); break; }
        int mi = cJSON_IsString(it) ? sp_material_find(sc, it->valuestring) : -1;
        if (mi < 0) { fprintf(stderr, "setpiece: particles: unknown material '%s' (using default)\n", cJSON_IsString(it) ? it->valuestring : "?"); }
        cx.mats[cx.nmats++] = mi;
    }
    int def = -1;
    for (int i = 0; i < cx.nmats || (cx.nmats == 0 && i == 0); i++) {
        if (cx.nmats > 0 && cx.mats[i] >= 0) continue;
        if (def < 0) { def = sp_material_find(sc, "setpiece_particle_default"); if (def < 0) { Material m; sp_material_default(&m); snprintf(m.name, SP_NAME, "setpiece_particle_default"); def = sp_material_add(sc, &m); } }
        if (cx.nmats == 0) cx.mats[cx.nmats++] = def; else cx.mats[i] = def;
    }
    const char *file = cJSON_IsString(J(s, "file")) ? J(s, "file")->valuestring : NULL;
    if (file && file[0]) {
        char full[1024];
        if (file[0] == '/') snprintf(full, sizeof full, "%s", file); else snprintf(full, sizeof full, "%s%s", sc->base_dir, file);
        int n = 0, k = 0; float *tb = read_npy_table(full, &n, &k);
        if (!tb) fprintf(stderr, "setpiece: particles: cannot read %s (expected a float32 N x K .npy table)\n", full);
        else if (k < 4) fprintf(stderr, "setpiece: particles: %s has %d columns, need at least 4 (x y z radius)\n", full, k);
        else for (int i = 0; i < n; i++) {
            const float *r = tb + (size_t)i * k; Particle p; memset(&p, 0, sizeof p);
            p.a = V3(r[0], r[1], r[2]); p.r = r[3];
            p.color = k >= 7 ? V3(r[4], r[5], r[6]) : V3(1, 1, 1);
            p.emission = k >= 8 ? r[7] : 0;
            int slot = k >= 9 ? (int)(r[8] + 0.5f) : 0;
            p.b = k >= 12 ? v3add(p.a, V3(r[9], r[10], r[11])) : p.a;
            p.r2 = k >= 13 ? r[12] : 0;
            p.type = k >= 14 ? (int)(r[13] + 0.5f) : -1;
            add_particle(&cx, p, slot, k >= 15 ? r[14] : 1.0f, 0);
        }
        free(tb);
    }
    cJSON_ArrayForEach(it, J(s, "items")) {
        Particle p; memset(&p, 0, sizeof p);
        const char *ty = cJSON_IsString(J(it, "type")) ? J(it, "type")->valuestring : "";
        p.type = !strcmp(ty, "sphere") ? SP_PART_SPHERE : !strcmp(ty, "capsule") ? SP_PART_CAPSULE : !strcmp(ty, "disc") || !strcmp(ty, "disk") ? SP_PART_DISC : !strcmp(ty, "quad") ? SP_PART_QUAD : -1;
        if (ty[0] && p.type < 0) fprintf(stderr, "setpiece: particles: unknown item type '%s' (sphere|capsule|disc|quad)\n", ty);
        p.a = jv3(it, "pos", jv3(it, "a", V3(0, 0, 0)));
        p.b = J(it, "b") ? jv3(it, "b", p.a) : v3add(p.a, jv3(it, "axis", V3(0, 0, 0)));
        p.r = jf(it, "radius", 0.01f);
        p.r2 = p.type >= SP_PART_DISC ? jf(it, "roll", 0) : jf(it, "radius2", 0);
        p.color = jv3(it, "color", V3(1, 1, 1)); p.emission = jf(it, "emission", 0);
        int has_n = J(it, "normal") != NULL; if (has_n) p.n = jv3(it, "normal", V3(0, 0, 1));
        int slot = 0; cJSON *mj = J(it, "material");
        if (cJSON_IsNumber(mj)) slot = (int)mj->valuedouble;
        else if (cJSON_IsString(mj)) {
            int mi = sp_material_find(sc, mj->valuestring); slot = -1;
            for (int i = 0; i < cx.nmats; i++) if (cx.mats[i] == mi) slot = i;
            if (slot < 0 && mi >= 0 && cx.nmats < 64) { slot = cx.nmats; cx.mats[cx.nmats++] = mi; }
            if (slot < 0) { fprintf(stderr, "setpiece: particles: unknown item material '%s'\n", mj->valuestring); slot = 0; }
        }
        add_particle(&cx, p, slot, jf(it, "alpha", 1), has_n);
    }
    emit_proxies(&cx);
    if (cx.skipped) fprintf(stderr, "setpiece: particles: %d invalid or fully transparent particles skipped\n", cx.skipped);
    for (int i = 0; i < 64; i++) free(cx.tab[i]);
    free(cx.pal); free(cx.epos); free(cx.epow);
    return sc->nparticles - cx.first;
}

int sp_particles_load(Scene *sc, void *vj) {
    const cJSON *j = vj;
    if (!j) return 0;
    if (!sc->particles_priv) sc->particles_priv = calloc(1, sizeof(PPriv));
    PPriv *pp = sc->particles_priv;
    if (!pp) return 0;
    if (pp->built) { fprintf(stderr, "setpiece: particles: cannot add particles after the BVH was built\n"); return 0; }
    int n0 = sc->nparticles; const cJSON *it;
    if (cJSON_IsArray(j)) { cJSON_ArrayForEach(it, j) load_set(sc, it); }
    else if (cJSON_IsObject(j)) {
        if (J(j, "file") || J(j, "items")) load_set(sc, j);
        cJSON_ArrayForEach(it, J(j, "sets")) load_set(sc, it);
    } else fprintf(stderr, "setpiece: particles: expected an object or a list of sets\n");
    return sc->nparticles - n0;
}
