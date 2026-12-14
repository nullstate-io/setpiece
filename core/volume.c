/* volume.c - participating media: fog, haze + light shafts, ground mist, smoke/steam grids, clouds, flames.
 *
 * ---- JSON (entries of the scene's "volumes" array; full reference with tables: docs/VOLUMES.md) ----
 * Common keys (all types):
 *   "type": "fog" | "grid" | "procedural"        ("homogeneous" = alias of fog)
 *   "name", "density": sigma_t per metre where the density field is 1 (grid: multiplies the values; alias "density_scale")
 *   "albedo": [r,g,b] | number, "extinction_tint": [r,g,b] per-channel multiplier of sigma_t, "g": HG anisotropy -0.95..0.95
 *   "emission": [r,g,b] radiance per metre at field 1, "emission_strength": scalar, "emission_visibility": "all" | "camera"
 *   "multiscatter": 0..1 multiple-scattering approximation strength, "bmin"/"bmax": world bounds,
 *   "max_distance": padding of the scene bounds used for volumes without bounds (default: scene diagonal),
 *   "step_scale": marching step multiplier, "max_steps": 8..180 (default 64), "samples": 1..4 light samples per strategy
 *   (camera rays always take at least 2)
 * fog:        "height_falloff": k (density * exp(-k (z - height_ref)) above height_ref, constant below), "height_ref": z0,
 *             "noise_amount": 0..1, "noise_scale": metres, "noise_octaves", "seed", "noise_speed": [vx,vy,vz], "time"
 * grid:       "file": float32 .npy shape [nz,ny,nx] (C order, values >= 0; voxel centres at (i+0.5)/n across bmin..bmax),
 *             "interp": "trilinear" | "nearest", "emission_file": scalar .npy (emission = emission * value),
 *             "temperature_file": scalar .npy, "blackbody": true (kelvin -> blackbody, radiance/m = emission_strength at
 *             1500 K scaling with T^4) , "temperature_scale",
 *             "detail_noise": {"amount": 0..1, "scale": metres, "octaves", "seed", "offset": [x,y,z]} render-time fbm erosion
 * procedural: "shape": "plume" | "cloud" | "wisp" | "sphere_puff" | "layer" | "flame", "center": [x,y,z] (base centre for
 *             plume/flame/layer, centre otherwise), "size": [sx,sy,sz] | number (or bmin/bmax), "seed", "resolution": 16..160,
 *             "turbulence": 0..1, "noise_scale": fraction of the width, "time", "wind": [x,y] lean as a fraction of the
 *             height, "temperature": peak kelvin (flame; optional hot core for the other shapes), "detail_noise": {...}
 *
 * ---- Method ----
 * Every ray segment is converted into a short table of steps with (sigma_t, sigma_s, emission, g): exact optical depth per
 * step for uniform and exponential-height fog (closed form, noise free), one jittered lookup per step for noisy fog and
 * grids (tight bounds + coarse max grid skip empty space). Transmittance = exp(-sum). In-scattering: distance samples from
 * (a) the table's transmittance*scattering pdf and (b) equiangular sampling about the local lights, combined with the
 * balance heuristic; each does next-event estimation through sp_light_sample + sp_shadow with a Henyey-Greenstein phase
 * function. "multiscatter" adds 4 Wrenninge-style octaves (extinction toward the light and anisotropy halve per octave,
 * weight (0.8*multiscatter*albedo)^i, faded out where the segment is optically thin). Artistic, not energy conserving.
 * No mutable state after sp_volume_init: thread safe; all randomness comes from the caller's RNG: deterministic. */
#include "setpiece.h"
#include "sp_noise.h"
#include "third_party/cJSON.h"

enum { K_CONST = 0, K_HEIGHT, K_NOISE, K_GRID };
enum { SH_PLUME = 0, SH_CLOUD, SH_WISP, SH_PUFF, SH_LAYER, SH_FLAME };
#define MAXSTEPS 192
#define MAXSPAN 16
#define MAXPIVOT 16

typedef struct {
    int kind;
    char name[SP_NAME];
    v3 bmin, bmax;           /* clip box (tight around non-empty voxels for grids) */
    int unbounded; float max_distance;
    v3 sig_t, albedo, emission;
    float g, ms, estrength;
    int emis_cam_only;
    float hk, href;                                  /* height fog */
    float n_amount, n_freq; int n_oct; v3 n_off;     /* fog noise */
    int nx, ny, nz; float *dens, *temp, *emis;       /* grid */
    v3 gmin, ginv;                                   /* grid box origin and 1/extent */
    int nearest, blackbody; float tscale, dmax;
    float dn_amount, dn_freq; int dn_oct; v3 dn_off; /* detail noise */
    int mx, my, mz; float *maj;                      /* coarse max grid (cells of 4 voxels, dilated by 1 voxel) */
    float step; int max_steps, samples; float step_scale;
} Vol;

typedef struct { v3 pos, n; float cos_o; int kind; } Pivot;   /* kind: 0 omni, 1 spot cone, 2 one-sided emitter */
typedef struct { int nl; Pivot piv[MAXPIVOT]; int samples; } VScene;
typedef struct { float t0, dt; v3 st, ss, em; float g, ms, sig, a; v3 Tr0; } Step;
typedef struct { const Vol *v; float a, b; } Span;

/* ------------------------------------------------------------ helpers ------------------------------------------------ */
static cJSON *J(const cJSON *o, const char *k) { return o ? cJSON_GetObjectItemCaseSensitive(o, k) : NULL; }
static float jf(const cJSON *o, const char *k, float d) { cJSON *v = J(o, k); return cJSON_IsNumber(v) ? (float)v->valuedouble : (cJSON_IsBool(v) ? (float)cJSON_IsTrue(v) : d); }
static const char *js(const cJSON *o, const char *k, const char *d) { cJSON *v = J(o, k); return cJSON_IsString(v) ? v->valuestring : d; }
static v3 jv3(const cJSON *o, const char *k, v3 d) {
    cJSON *v = J(o, k);
    if (cJSON_IsNumber(v)) return v3s((float)v->valuedouble);
    if (!cJSON_IsArray(v) || cJSON_GetArraySize(v) < 3) return d;
    v3 r; float *p = &r.x;
    for (int i = 0; i < 3; i++) { cJSON *e = cJSON_GetArrayItem(v, i); p[i] = cJSON_IsNumber(e) ? (float)e->valuedouble : 0; }
    return r;
}
static float fin(float x, float d) { return isfinite(x) ? x : d; }
static v3 v3clamp(v3 a, float lo, float hi) { return V3(sp_clamp(fin(a.x, lo), lo, hi), sp_clamp(fin(a.y, lo), lo, hi), sp_clamp(fin(a.z, lo), lo, hi)); }
static inline v3 vnoise(v3 p) { return V3(sp_noise3(p), sp_noise3(v3add(p, V3(19.1f, 33.4f, 47.2f))), sp_noise3(v3add(p, V3(-74.7f, 12.3f, 8.8f)))); }
static inline float hg(float c, float g) { float d = 1 + g * g - 2 * g * c; d = fmaxf(d, 1e-6f); return (1 - g * g) / (4 * SP_PI * d * sqrtf(d)); }

/* blackbody colour (Planck at 610/550/465 nm, luminance-normalised) times (T/1500)^4; nothing below ~700 K */
static v3 blackbody(float T) {
    if (!(T > 650.0f)) return V3(0, 0, 0);
    if (T > 12000.0f) T = 12000.0f;
    const float c2 = 1.4388e-2f;
    float r = 11.84f / (expf(c2 / (610e-9f * T)) - 1), g = 19.87f / (expf(c2 / (550e-9f * T)) - 1), b = 45.99f / (expf(c2 / (465e-9f * T)) - 1);
    float l = 0.2126f * r + 0.7152f * g + 0.0722f * b;
    if (!(l > 0)) return V3(0, 0, 0);
    float k = sp_sqr(sp_sqr(T / 1500.0f)) * sp_smoothstep(650.0f, 950.0f, T) / l;
    return V3(r * k, g * k, b * k);
}

/* integral over s in [0,len] of f(z0 + dz*s), f(z) = exp(-k*max(z,0)): exact optical depth of exponential height fog */
static float height_int(float z0, float dz, float len, float k) {
    if (k <= 0) return len;
    float z1 = z0 + dz * len;
    if (z0 <= 0 && z1 <= 0) return len;
    if (fabsf(dz) < 1e-6f) return len * expf(-k * fmaxf(0.5f * (z0 + z1), 0.0f));
    float below = 0, za = z0, zb = z1;
    if (z0 < 0) { below = -z0 / dz; za = 0; }
    else if (z1 < 0) { below = len + z0 / dz; zb = 0; }
    float la = (zb - za) / dz, e = k * (zb - za), above;
    if (fabsf(e) < 1e-3f) above = la * expf(-k * 0.5f * (za + zb));
    else above = (expf(-fminf(k * za, 80.0f)) - expf(-fminf(k * zb, 80.0f))) / (k * dz);
    return fmaxf(below, 0.0f) + fmaxf(above, 0.0f);
}

static int clip_box(v3 o, v3 d, v3 bmin, v3 bmax, float *t0, float *t1) {
    float a = *t0, b = *t1;
    const float *po = &o.x, *pd = &d.x, *lo = &bmin.x, *hi = &bmax.x;
    for (int k = 0; k < 3; k++) {
        if (fabsf(pd[k]) < 1e-12f) { if (po[k] < lo[k] || po[k] > hi[k]) return 0; continue; }
        float inv = 1.0f / pd[k], ta = (lo[k] - po[k]) * inv, tb = (hi[k] - po[k]) * inv;
        if (ta > tb) { float t = ta; ta = tb; tb = t; }
        if (ta > a) a = ta;
        if (tb < b) b = tb;
        if (!(a < b)) return 0;
    }
    *t0 = a; *t1 = b; return 1;
}

static inline float grid_at(const float *g, const Vol *v, float fx, float fy, float fz) {
    int nx = v->nx, ny = v->ny, nz = v->nz;
    if (v->nearest) {
        int x = (int)(fx + 0.5f), y = (int)(fy + 0.5f), z = (int)(fz + 0.5f);
        x = x < 0 ? 0 : (x >= nx ? nx - 1 : x); y = y < 0 ? 0 : (y >= ny ? ny - 1 : y); z = z < 0 ? 0 : (z >= nz ? nz - 1 : z);
        return g[((size_t)z * ny + y) * nx + x];
    }
    fx = sp_clamp(fx, 0.0f, (float)(nx - 1)); fy = sp_clamp(fy, 0.0f, (float)(ny - 1)); fz = sp_clamp(fz, 0.0f, (float)(nz - 1));
    int x0 = (int)fx, y0 = (int)fy, z0 = (int)fz;
    int x1 = x0 + 1 < nx ? x0 + 1 : x0, y1 = y0 + 1 < ny ? y0 + 1 : y0, z1 = z0 + 1 < nz ? z0 + 1 : z0;
    float ax = fx - x0, ay = fy - y0, az = fz - z0;
    const float *s0 = g + (size_t)z0 * ny * nx, *s1 = g + (size_t)z1 * ny * nx;
    float a = sp_mix(sp_mix(s0[(size_t)y0 * nx + x0], s0[(size_t)y0 * nx + x1], ax), sp_mix(s0[(size_t)y1 * nx + x0], s0[(size_t)y1 * nx + x1], ax), ay);
    float b = sp_mix(sp_mix(s1[(size_t)y0 * nx + x0], s1[(size_t)y0 * nx + x1], ax), sp_mix(s1[(size_t)y1 * nx + x0], s1[(size_t)y1 * nx + x1], ax), ay);
    return sp_mix(a, b, az);
}

/* density field value (mean over the step for analytic kinds, jittered point sample otherwise) + emitted radiance/metre */
static inline float vol_eval(const Vol *v, v3 o, v3 d, float s0, float ds, float u, int full, int detail, v3 *em) {
    float dens;
    switch (v->kind) {
    case K_CONST: dens = 1; break;
    case K_HEIGHT: dens = height_int(o.z + d.z * s0 - v->href, d.z, ds, v->hk) / ds; break;
    case K_NOISE: {
        v3 p = v3madd(o, d, s0 + u * ds);
        dens = v->hk > 0 ? expf(-fminf(v->hk * fmaxf(p.z - v->href, 0.0f), 80.0f)) : 1.0f;
        float n = sp_fbm(v3add(v3scale(p, v->n_freq), v->n_off), v->n_oct, 2.02f, 0.5f);
        dens *= sp_clamp(1 + v->n_amount * 2.5f * n, 0.0f, 2.5f);
        break; }
    default: {
        v3 p = v3madd(o, d, s0 + u * ds);
        float ux = (p.x - v->gmin.x) * v->ginv.x, uy = (p.y - v->gmin.y) * v->ginv.y, uz = (p.z - v->gmin.z) * v->ginv.z;
        if (ux < 0 || uy < 0 || uz < 0 || ux > 1 || uy > 1 || uz > 1) { *em = V3(0, 0, 0); return 0; }
        float fx = ux * v->nx - 0.5f, fy = uy * v->ny - 0.5f, fz = uz * v->nz - 0.5f;
        if (v->maj) {
            int cx = (int)(ux * v->nx) >> 2, cy = (int)(uy * v->ny) >> 2, cz = (int)(uz * v->nz) >> 2;
            if (cx >= v->mx) cx = v->mx - 1;
            if (cy >= v->my) cy = v->my - 1;
            if (cz >= v->mz) cz = v->mz - 1;
            if (v->maj[((size_t)cz * v->my + cy) * v->mx + cx] <= 0) { *em = V3(0, 0, 0); return 0; }
        }
        dens = grid_at(v->dens, v, fx, fy, fz);
        if (dens > 0 && v->dn_amount > 0 && dens < 0.9f * v->dmax) {
            float dn = dens / v->dmax;
            if (!detail) dn -= v->dn_amount * 0.45f * (1 - dn) * 0.9f;   /* shadow / bounce rays: mean erosion, no noise lookups */
            else { float n = 0.5f + 0.5f * sp_fbm(v3add(v3scale(p, v->dn_freq), v->dn_off), v->dn_oct, 2.1f, 0.55f) * 1.6f;
            dn -= v->dn_amount * sp_clamp(n, 0.0f, 1.0f) * (1 - dn) * 0.9f; }
            dens = dn > 0 ? dn * v->dmax : 0;
        }
        if (dens < 0) dens = 0;
        if (full) {
            if (v->temp) {
                float T = grid_at(v->temp, v, fx, fy, fz) * v->tscale;
                *em = v->blackbody ? v3scale(blackbody(T), v->estrength) : v3scale(v->emission, fmaxf(T, 0.0f));
            } else if (v->emis) *em = v3scale(v->emission, fmaxf(grid_at(v->emis, v, fx, fy, fz), 0.0f));
            else *em = v3scale(v->emission, dens);
        }
        return dens; }
    }
    if (full) *em = v3scale(v->emission, dens);
    return dens;
}

static inline int is_camera_ray(const Scene *sc, v3 o, v3 d) {
    const Camera *c = &sc->cam; v3 r = v3sub(o, c->pos);
    if (c->ortho) return v3dot(d, c->fwd) > 0.99999f && fabsf(v3dot(r, c->fwd)) < 1e-4f * (1 + v3len(r));
    float lim = c->lens_radius * 1.01f + 1e-6f * (1 + v3len(c->pos));
    return v3dot(r, r) <= lim * lim;
}

/* Build the step table for [0,tmax]. full=0: only the optical depth (shadow rays). Camera rays march at full resolution
 * with detail noise; bounce and shadow rays use doubled steps and the mean erosion. Marching stops once the segment is
 * opaque (optical depth > 9). Returns the step count. */
static int build(const Scene *sc, v3 o, v3 d, float tmax, RNG *rng, int full, Step *st, v3 *tau_out) {
    int cam = full ? is_camera_ray(sc, o, d) : 0, fine = cam, opaque = 0;
    Span sp[MAXSPAN]; int ns = 0;
    v3 tau = V3(0, 0, 0); int n = 0;
    for (int i = 0; i < sc->nvolumes && ns < MAXSPAN; i++) {
        const Vol *v = sc->volumes[i].priv; if (!v) continue;
        float a = 0, b = tmax;
        if (!clip_box(o, d, v->bmin, v->bmax, &a, &b)) continue;
        if (b - a < 1e-7f * (1 + a)) continue;
        sp[ns].v = v; sp[ns].a = a; sp[ns].b = b; ns++;
    }
    if (!ns) { *tau_out = tau; return 0; }
    float bp[2 * MAXSPAN]; int nb = 0;
    for (int i = 0; i < ns; i++) { bp[nb++] = sp[i].a; bp[nb++] = sp[i].b; }
    for (int i = 1; i < nb; i++) { float x = bp[i]; int j = i - 1; while (j >= 0 && bp[j] > x) { bp[j + 1] = bp[j]; j--; } bp[j + 1] = x; }
    float u = -1;
    for (int k = 0; k + 1 < nb && !opaque; k++) {
        float p = bp[k], q = bp[k + 1], len = q - p;
        if (len < 1e-7f * (1 + p)) continue;
        float mid = 0.5f * (p + q);
        const Vol *act[MAXSPAN]; int na = 0, nst = 1;
        for (int i = 0; i < ns; i++) if (sp[i].a <= mid && sp[i].b >= mid) {
            const Vol *v = sp[i].v; act[na++] = v; int need = 1;
            if (v->kind == K_HEIGHT) need = full ? 1 + (int)fminf(v->hk * fabsf(d.z) * len * 1.5f, 11.0f) : 1;
            else if (v->kind != K_CONST) {
                float s = v->step * (fine ? 1.0f : 2.0f); int cap = fine ? v->max_steps : (v->max_steps + 1) / 2;
                float fn = len / s + 1; need = fn > (float)cap ? cap : (int)fn; if (need < 2) need = 2;
            }
            if (need > nst) nst = need;
        }
        if (!na) continue;
        if (full && n + nst > MAXSTEPS) nst = MAXSTEPS - n;
        if (nst <= 0) break;
        float ds = len / nst;
        for (int s = 0; s < nst; s++) {
            float s0 = p + s * ds;
            v3 sT = V3(0, 0, 0), sS = V3(0, 0, 0), sE = V3(0, 0, 0); float gw = 0, mw = 0, ww = 0;
            for (int i = 0; i < na; i++) {
                const Vol *v = act[i]; v3 em = V3(0, 0, 0);
                if (v->kind >= K_NOISE && u < 0) u = rng ? rnd(rng) : 0.5f;
                float dens = vol_eval(v, o, d, s0, ds, u, full, fine, &em);
                if (dens > 0) {
                    v3 t = v3scale(v->sig_t, dens); sT = v3add(sT, t);
                    if (full) { v3 ssv = v3mul(t, v->albedo); float w = v3lum(ssv); sS = v3add(sS, ssv); gw += v->g * w; mw += v->ms * w; ww += w; }
                }
                if (full && v3maxc(em) > 0) {
                    if (v->emis_cam_only && !cam) continue;
                    sE = v3add(sE, em);
                }
            }
            tau = v3madd(tau, sT, ds);
            if (fminf(tau.x, fminf(tau.y, tau.z)) > 9.0f) opaque = 1;
            if (full) {
                if (v3maxc(sT) <= 0 && v3maxc(sE) <= 0) { if (opaque) break; continue; }
                Step *e = &st[n++]; e->t0 = s0; e->dt = ds; e->st = sT; e->ss = sS; e->em = sE;
                e->g = ww > 0 ? gw / ww : 0; e->ms = ww > 0 ? mw / ww : 0;
            }
            if (opaque) break;
        }
    }
    *tau_out = tau;
    return n;
}

/* ------------------------------------------------------------ public: rendering -------------------------------------- */
v3 sp_volume_transmittance(const Scene *sc, v3 o, v3 d, float tmax, RNG *rng) {
    if (!sc->nvolumes || !sc->volume_priv || !(tmax > 0)) return V3(1, 1, 1);
    v3 tau; build(sc, o, d, tmax, rng, 0, NULL, &tau);
    return V3(expf(-fminf(tau.x, 80.0f)), expf(-fminf(tau.y, 80.0f)), expf(-fminf(tau.z, 80.0f)));
}

static inline float equi_pdf(v3 o, v3 d, v3 c, float ta, float tb, float t) {
    if (t < ta || t > tb) return 0;
    v3 oc = v3sub(c, o); float delta = v3dot(oc, d), D2 = fmaxf(v3dot(oc, oc) - delta * delta, 1e-10f), D = sqrtf(D2);
    float tha = atanf((ta - delta) / D), thb = atanf((tb - delta) / D), w = thb - tha;
    if (!(w > 1e-9f)) return 0;
    return D / (w * (D2 + sp_sqr(t - delta)));
}

/* Part of [ta,tb] that a light can illuminate at all: inside a spot's outer cone / in front of a one-sided emitter.
 * Equiangular samples are confined to it (the transmittance strategy still covers everything, so MIS stays unbiased). */
static int pivot_interval(const Pivot *p, v3 o, v3 d, float ta, float tb, float *a, float *b) {
    *a = ta; *b = tb;
    v3 co = v3sub(o, p->pos);
    if (p->kind == 2) {
        float dn = v3dot(d, p->n), on = v3dot(co, p->n);
        if (fabsf(dn) < 1e-9f) return on > 0;
        float t = -on / dn;
        if (dn > 0) { if (t > *a) *a = t; } else if (t < *b) *b = t;
        return *b > *a;
    }
    if (p->kind == 1) {
        float c2 = p->cos_o * p->cos_o, dn = v3dot(d, p->n), cn = v3dot(co, p->n), dc = v3dot(d, co), cc = v3dot(co, co);
        float A = dn * dn - c2, B = 2 * (dn * cn - c2 * dc), C = cn * cn - c2 * cc;
        float ts[4]; int k = 0; ts[k++] = ta;
        if (fabsf(A) > 1e-9f) {
            float disc = B * B - 4 * A * C;
            if (disc > 0) {
                float s = sqrtf(disc), r1 = (-B - s) / (2 * A), r2 = (-B + s) / (2 * A);
                if (r1 > r2) { float x = r1; r1 = r2; r2 = x; }
                if (r1 > ta && r1 < tb) ts[k++] = r1;
                if (r2 > ta && r2 < tb) ts[k++] = r2;
            }
        } else if (fabsf(B) > 1e-12f) { float r = -C / B; if (r > ta && r < tb) ts[k++] = r; }
        ts[k++] = tb;
        float lo = SP_INF, hi = -SP_INF;
        for (int i = 0; i + 1 < k; i++) {
            float m = 0.5f * (ts[i] + ts[i + 1]); v3 w = v3madd(co, d, m); float wn = v3dot(w, p->n);
            if (wn > 0 && wn * wn >= c2 * v3dot(w, w)) { if (ts[i] < lo) lo = ts[i]; if (ts[i + 1] > hi) hi = ts[i + 1]; }
        }
        if (!(hi > lo)) return 0;
        *a = lo; *b = hi;
    }
    return 1;
}

void sp_volume_segment(const Scene *sc, v3 o, v3 d, float tmax, RNG *rng, v3 *Ls, v3 *Tr) {
    *Ls = V3(0, 0, 0); *Tr = V3(1, 1, 1);
    const VScene *vs = sc->volume_priv;
    if (!vs || !sc->nvolumes || !(tmax > 0)) return;
    Step st[MAXSTEPS]; float W[MAXSTEPS]; v3 tau;
    int n = build(sc, o, d, tmax, rng, 1, st, &tau);
    if (!n) return;
    v3 T = V3(1, 1, 1), L = V3(0, 0, 0); float Ts = 1, Wsum = 0;
    for (int i = 0; i < n; i++) {
        Step *e = &st[i]; e->Tr0 = T;
        v3 x = v3scale(e->st, e->dt);
        v3 ex = V3(expf(-fminf(x.x, 80.0f)), expf(-fminf(x.y, 80.0f)), expf(-fminf(x.z, 80.0f)));
        if (v3maxc(e->em) > 0) { /* integral of Tr * emission over the step, per channel */
            v3 k = V3(x.x > 1e-4f ? (1 - ex.x) / e->st.x : e->dt * (1 - 0.5f * x.x), x.y > 1e-4f ? (1 - ex.y) / e->st.y : e->dt * (1 - 0.5f * x.y),
                      x.z > 1e-4f ? (1 - ex.z) / e->st.z : e->dt * (1 - 0.5f * x.z));
            L = v3add(L, v3mul(T, v3mul(e->em, k)));
        }
        e->sig = (e->st.x + e->st.y + e->st.z) * (1.0f / 3);
        float xs = e->sig * e->dt; e->a = xs > 1e-4f ? 1 - expf(-fminf(xs, 80.0f)) : xs * (1 - 0.5f * xs);
        float lt = v3lum(e->st), lsc = v3lum(e->ss);
        W[i] = (lsc > 0 && lt > 0) ? Ts * e->a * fminf(lsc / lt, 1.0f) : 0;
        Wsum += W[i]; Ts *= 1 - e->a; T = v3mul(T, ex);
    }
    *Tr = T;
    float tau_lum = v3lum(tau);
    if (Wsum > 1e-7f) {
        int S = vs->samples, nv = 0;
        if (S < 2 && is_camera_ray(sc, o, d)) S = 2;   /* directly visible media get two samples per strategy */
        int nT = S;
        float ta = st[0].t0, tb = st[n - 1].t0 + st[n - 1].dt, ia[MAXPIVOT], ib[MAXPIVOT]; v3 ip[MAXPIVOT];
        for (int l = 0; l < vs->nl; l++) if (pivot_interval(&vs->piv[l], o, d, ta, tb, &ia[nv], &ib[nv])) ip[nv++] = vs->piv[l].pos;
        int nE = nv > 0 ? S : 0;
        for (int k = 0; k < nT + nE; k++) {
            float t; int i = 0;
            if (k < nT) { /* transmittance * scattering proportional */
                float r = (k + rnd(rng)) / nT * Wsum, acc = 0; int last = -1;
                for (i = 0; i < n; i++) { if (W[i] <= 0) continue; last = i; acc += W[i]; if (r < acc) break; }
                if (i >= n) i = last;
                if (i < 0) break;
                const Step *e = &st[i]; float u = rnd(rng);
                t = e->sig * e->dt > 1e-4f ? e->t0 - logf(fmaxf(1 - u * e->a, 1e-30f)) / e->sig : e->t0 + u * e->dt;
                if (t > e->t0 + e->dt) t = e->t0 + e->dt;
            } else {      /* equiangular about one of the local lights, inside the part of the ray it can light */
                int li = (int)(rnd(rng) * nv); if (li >= nv) li = nv - 1;
                v3 oc = v3sub(ip[li], o); float delta = v3dot(oc, d), D = sqrtf(fmaxf(v3dot(oc, oc) - delta * delta, 1e-10f));
                float tha = atanf((ia[li] - delta) / D), thb = atanf((ib[li] - delta) / D);
                t = delta + D * tanf(sp_mix(tha, thb, (k - nT + rnd(rng)) / nE));
                if (!(t >= ia[li] && t <= ib[li])) continue;
                int lo = 0, hi = n - 1;
                while (lo < hi) { int m = (lo + hi + 1) / 2; if (st[m].t0 <= t) lo = m; else hi = m - 1; }
                i = lo;
                if (t > st[i].t0 + st[i].dt || W[i] <= 0) continue;   /* fell into a gap between media */
            }
            const Step *e = &st[i]; float lt = t - e->t0;
            float pT = W[i] / Wsum * (e->sig * e->dt > 1e-4f ? e->sig * expf(-e->sig * lt) / e->a : 1.0f / e->dt), pE = 0;
            for (int l = 0; l < nv; l++) pE += equi_pdf(o, d, ip[l], ia[l], ib[l], t);
            if (nv) pE /= nv;
            float denom = nT * pT + nE * pE;
            if (!(denom > 1e-30f)) continue;
            v3 P = v3madd(o, d, t); LightSample ls;
            if (!sp_light_sample(sc, P, rng, &ls) || !(ls.pdf > 0)) continue;
            v3 Tsh = sp_shadow(sc, P, ls.wi, ls.wi, ls.dist, rng);
            if (!(v3maxc(Tsh) > 0)) continue;
            float c = v3dot(d, ls.wi);
            v3 ph = v3scale(Tsh, hg(c, e->g));
            if (e->ms > 0) { /* multiple-scattering octaves: extinction toward the light and anisotropy halve each octave */
                v3 alb = V3(fminf(e->ss.x / fmaxf(e->st.x, 1e-20f), 1.0f), fminf(e->ss.y / fmaxf(e->st.y, 1e-20f), 1.0f), fminf(e->ss.z / fmaxf(e->st.z, 1e-20f), 1.0f));
                /* only where the medium is optically thick along this segment: thin wisps stay single-scattered */
                float thick = 1 - expf(-0.7f * tau_lum);
                v3 b = v3scale(alb, 0.8f * e->ms * thick), bw = b, Tp = Tsh; float gg = e->g;
                for (int oc = 0; oc < 4; oc++) {
                    Tp = V3(sqrtf(Tp.x), sqrtf(Tp.y), sqrtf(Tp.z)); gg *= 0.5f;
                    ph = v3add(ph, v3scale(v3mul(bw, Tp), hg(c, gg))); bw = v3mul(bw, b);
                }
            }
            v3 Tc = v3mul(e->Tr0, V3(expf(-e->st.x * lt), expf(-e->st.y * lt), expf(-e->st.z * lt)));
            v3 f = v3scale(v3mul(v3mul(Tc, e->ss), v3mul(ph, ls.L)), 1.0f / (ls.pdf * denom));
            if (v3finite(f)) L = v3add(L, f);
        }
    }
    *Ls = L;
}

/* ------------------------------------------------------------ loading ------------------------------------------------- */
/* .npy reader for 2-D/3-D scalar grids: float32, float64 or uint8, C order, little endian. Returns float32 [nz][ny][nx]. */
static float *read_npy3(const char *path, int *nz, int *ny, int *nx) {
    FILE *f = fopen(path, "rb"); if (!f) return NULL;
    unsigned char h[12]; float *out = NULL; char *hdr = NULL;
    if (fread(h, 1, 10, f) != 10 || memcmp(h, "\x93NUMPY", 6)) goto done;
    size_t hl = h[8] | (h[9] << 8);
    if (h[6] >= 2) { if (fread(h + 10, 1, 2, f) != 2) goto done; hl |= ((size_t)h[10] << 16) | ((size_t)h[11] << 24); }
    if (hl < 10 || hl > 65536) goto done;
    hdr = malloc(hl + 1); if (!hdr || fread(hdr, 1, hl, f) != hl) goto done; hdr[hl] = 0;
    int kind = strstr(hdr, "f4") ? 0 : strstr(hdr, "f8") ? 1 : strstr(hdr, "u1") ? 2 : -1;
    if (kind < 0 || strstr(hdr, ">f") || strstr(hdr, "True")) { fprintf(stderr, "setpiece: volume grid %s: need little-endian float32/float64/uint8, fortran_order False\n", path); goto done; }
    const char *s = strstr(hdr, "shape"); if (!s || !(s = strchr(s, '('))) goto done;
    long dim[4] = {0, 0, 0, 0}; int nd = 0; s++;
    while (*s && *s != ')' && nd < 4) { while (*s == ' ' || *s == ',') s++; if (*s == ')' || !*s) break; char *end; dim[nd] = strtol(s, &end, 10); if (end == s) break; nd++; s = end; }
    if (nd == 2) { dim[2] = dim[1]; dim[1] = dim[0]; dim[0] = 1; nd = 3; }
    if (nd != 3 || dim[0] < 1 || dim[1] < 1 || dim[2] < 1 || dim[0] > 512 || dim[1] > 512 || dim[2] > 512) { fprintf(stderr, "setpiece: volume grid %s: shape must be [nz,ny,nx], each 1..512\n", path); goto done; }
    size_t cnt = (size_t)dim[0] * dim[1] * dim[2], es = kind == 0 ? 4 : kind == 1 ? 8 : 1;
    void *raw = malloc(cnt * es); out = malloc(cnt * sizeof(float));
    if (!raw || !out || fread(raw, es, cnt, f) != cnt) { free(raw); free(out); out = NULL; fprintf(stderr, "setpiece: volume grid %s: truncated file\n", path); goto done; }
    for (size_t i = 0; i < cnt; i++) {
        float x = kind == 0 ? ((float *)raw)[i] : kind == 1 ? (float)((double *)raw)[i] : ((unsigned char *)raw)[i] * (1.0f / 255);
        out[i] = isfinite(x) && x > 0 ? x : 0;
    }
    free(raw); *nz = (int)dim[0]; *ny = (int)dim[1]; *nx = (int)dim[2];
done:
    free(hdr); fclose(f); return out;
}

static void full_path(const Scene *sc, const char *file, char *out, size_t n) {
    if (file[0] == '/') snprintf(out, n, "%s", file); else snprintf(out, n, "%s%s", sc->base_dir, file);
}

/* tight bounds of non-empty voxels + coarse max grid + step length */
static void grid_finish(Vol *v, v3 bmin, v3 bmax) {
    int nx = v->nx, ny = v->ny, nz = v->nz;
    v->gmin = bmin; v3 ext = v3sub(bmax, bmin);
    v->ginv = V3(1 / ext.x, 1 / ext.y, 1 / ext.z);
    v->mx = (nx + 3) / 4; v->my = (ny + 3) / 4; v->mz = (nz + 3) / 4;
    v->maj = calloc((size_t)v->mx * v->my * v->mz, sizeof(float));
    int lo[3] = {nx, ny, nz}, hi[3] = {-1, -1, -1}; float dmax = 0;
    for (int z = 0; z < nz; z++) for (int y = 0; y < ny; y++) for (int x = 0; x < nx; x++) {
        float val = v->dens[((size_t)z * ny + y) * nx + x];
        if (v->temp && v->blackbody && v->temp[((size_t)z * ny + y) * nx + x] * v->tscale > 650.0f) val = fmaxf(val, 1e-6f); /* keep glowing voxels */
        if (v->emis && v->emis[((size_t)z * ny + y) * nx + x] > 0) val = fmaxf(val, 1e-6f);
        if (!(val > 0)) continue;
        if (val > dmax) dmax = val;
        if (x < lo[0]) lo[0] = x;
        if (x > hi[0]) hi[0] = x;
        if (y < lo[1]) lo[1] = y;
        if (y > hi[1]) hi[1] = y;
        if (z < lo[2]) lo[2] = z;
        if (z > hi[2]) hi[2] = z;
        if (!v->maj) continue;
        int x0 = (x > 0 ? x - 1 : 0) >> 2, x1 = (x + 1 < nx ? x + 1 : x) >> 2, y0 = (y > 0 ? y - 1 : 0) >> 2, y1 = (y + 1 < ny ? y + 1 : y) >> 2;
        int z0 = (z > 0 ? z - 1 : 0) >> 2, z1 = (z + 1 < nz ? z + 1 : z) >> 2;
        for (int c = z0; c <= z1; c++) for (int b = y0; b <= y1; b++) for (int a = x0; a <= x1; a++) {
            float *m = &v->maj[((size_t)c * v->my + b) * v->mx + a]; if (val > *m) *m = val;
        }
    }
    v->dmax = dmax > 0 ? dmax : 1;
    if (hi[0] < 0) { v->bmin = bmin; v->bmax = bmin; fprintf(stderr, "setpiece: volume %s: grid is empty\n", v->name); }
    else { /* one voxel of margin: trilinear footprint */
        v3 vox = V3(ext.x / nx, ext.y / ny, ext.z / nz);
        v->bmin = v3max(bmin, V3(bmin.x + (lo[0] - 0.5f) * vox.x, bmin.y + (lo[1] - 0.5f) * vox.y, bmin.z + (lo[2] - 0.5f) * vox.z));
        v->bmax = v3min(bmax, V3(bmin.x + (hi[0] + 1.5f) * vox.x, bmin.y + (hi[1] + 1.5f) * vox.y, bmin.z + (hi[2] + 1.5f) * vox.z));
    }
    float vox = fminf(ext.x / nx, fminf(ext.y / ny, ext.z / nz));
    v->step = 1.6f * vox * v->step_scale;
    if (v->dn_amount > 0 && v->dn_freq > 0) v->step = fminf(v->step, fmaxf(0.9f / v->dn_freq, 0.8f * vox) * v->step_scale);
}

typedef struct { int shape; v3 ext; float turb, nscale, time, tpeak; v3 wind, sv; uint32_t seed; } ProcP;

/* n.xy in [-1,1], n.z in [0,1] (bottom..top). Returns density 0..~1 and temperature in kelvin (0 = none). */
static float shape_eval(const ProcP *pp, v3 n, float *temp) {
    float W = fmaxf(pp->ext.x, pp->ext.y), h = pp->ext.z / W, f = 1.0f / pp->nscale, turb = pp->turb, z = n.z;
    v3 m = V3(n.x * pp->ext.x * 0.5f / W, n.y * pp->ext.y * 0.5f / W, n.z * h), sv = pp->sv;
    v3 c = V3(n.x, n.y, 2 * n.z - 1);
    float dens = 0; *temp = 0;
    switch (pp->shape) {
    case SH_PLUME: {
        float zl = powf(z, 1.4f);
        float cx = pp->wind.x * h * zl + 0.16f * turb * z * sp_noise3(V3(sv.x, z * h * 1.3f - pp->time * 0.3f, sv.y));
        float cy = pp->wind.y * h * zl + 0.16f * turb * z * sp_noise3(V3(sv.z, sv.x + 7.7f, z * h * 1.3f - pp->time * 0.3f));
        v3 q = V3(m.x - cx, m.y - cy, m.z);
        v3 wq = v3add(v3scale(V3(q.x, q.y, q.z - pp->time * 0.5f), f), sv);
        float amp = turb * (0.03f + 0.20f * z);
        v3 w1 = vnoise(wq); q = v3madd(q, w1, amp);
        q = v3madd(q, vnoise(v3add(v3scale(wq, 2.3f), v3scale(w1, 0.8f))), amp * 0.45f);
        float r = sqrtf(q.x * q.x + q.y * q.y), R = 0.06f + 0.34f * powf(z, 0.75f);
        float billow = sp_fbm(v3add(v3scale(wq, 1.9f), v3scale(w1, 1.2f)), 4, 2.1f, 0.55f);
        float dn = 1 - r / R + turb * 1.1f * billow * (0.35f + 0.65f * z);
        dens = sp_smoothstep(0.0f, 0.5f, dn) / (1 + 2.2f * z * z);
        dens *= sp_smoothstep(0.0f, 0.03f, z) * (1 - sp_smoothstep(0.75f, 0.98f, z + 0.12f * billow));
        dens *= 1 - sp_smoothstep(0.86f, 1.0f, fmaxf(fabsf(n.x), fabsf(n.y)));
        break; }
    case SH_CLOUD: {
        float fmaxv = -1;
        for (int i = 0; i < 9; i++) {
            v3 hsh = sp_hash3v((int)pp->seed * 7 + i, i * 13 + 5, (int)pp->seed + 91);
            float hr = sp_hash3f(i, (int)pp->seed * 3 + 1, 17);
            v3 ci = V3((hsh.x - 0.5f) * 1.1f, (hsh.y - 0.5f) * 1.1f, -0.3f + hsh.z * 0.75f); float ri = 0.3f + 0.26f * hr;
            if (i == 0) { ci = V3(0, 0, -0.1f); ri = 0.55f; }
            float fi = 1 - v3len(v3sub(c, ci)) / ri; if (fi > fmaxv) fmaxv = fi;
        }
        float billow = sp_turbulence(v3add(v3scale(V3(m.x, m.y, m.z), f), sv), 4);
        float dn = fmaxv + turb * (billow - 0.3f) * 1.7f - sp_smoothstep(-0.4f, -0.75f, c.z) * 1.5f;
        dens = sp_smoothstep(0.0f, 0.3f, dn) * (1 - sp_smoothstep(0.85f, 1.0f, fmaxf(fabsf(c.x), fmaxf(fabsf(c.y), fabsf(c.z)))));
        break; }
    case SH_WISP: { /* vertically stretched noise sheets cut into strands, confined to a meandering column */
        float zl = powf(z, 1.4f);
        v3 q = V3(m.x - pp->wind.x * h * zl, m.y - pp->wind.y * h * zl, m.z);
        v3 w1 = vnoise(v3add(v3scale(V3(q.x, q.y, q.z - pp->time * 0.4f), f * 0.7f), sv));
        float amp = turb * (0.04f + 0.2f * z);
        v3 mw = V3(q.x + amp * w1.x, q.y + amp * w1.y, q.z + turb * 0.1f * w1.z);
        v3 sq = V3(mw.x, mw.y, mw.z * 0.35f);
        float s1 = sp_noise3(v3add(v3scale(sq, f * 1.6f), V3(sv.y, sv.z, sv.x)));
        float s2 = sp_noise3(v3add(v3scale(sq, f * 1.1f), V3(sv.z + 11.0f, sv.x - 5.0f, sv.y + 3.0f)));
        float ribbon = expf(-sp_sqr(s1 / 0.07f)) * sp_smoothstep(0.32f, 0.06f, fabsf(s2));
        float r = sqrtf(mw.x * mw.x + mw.y * mw.y), Renv = 0.06f + 0.24f * powf(z, 0.8f);
        dens = 1.3f * ribbon * (1 - sp_smoothstep(0.5f * Renv, Renv, r)) * sp_smoothstep(0.0f, 0.05f, z) * (1 - sp_smoothstep(0.7f, 0.97f, z));
        break; }
    case SH_PUFF: {
        float r = v3len(c), billow = sp_turbulence(v3add(v3scale(m, f), sv), 4);
        float dn = 0.78f - r + turb * 0.75f * (billow - 0.38f);
        dens = sp_smoothstep(0.0f, 0.4f, dn) * (1 - sp_smoothstep(0.88f, 1.0f, r));
        break; }
    case SH_LAYER: {
        float top = sp_clamp(0.5f + turb * 0.9f * sp_fbm(V3(m.x * f * 0.6f + sv.x, m.y * f * 0.6f + sv.y, sv.z), 3, 2.0f, 0.5f), 0.12f, 0.95f);
        float pn = sp_fbm(v3add(V3(m.x * f, m.y * f, m.z * f * 3.0f - pp->time * 0.2f), sv), 4, 2.1f, 0.5f);
        float patch = sp_mix(1.0f, 1.5f * sp_smoothstep(-0.22f, 0.3f, pn), sp_clamp(turb * 1.25f, 0.0f, 1.0f));
        float r = sqrtf(n.x * n.x + n.y * n.y) + 0.15f * sp_noise3(V3(m.x * f * 0.5f + sv.z, m.y * f * 0.5f, sv.x));
        dens = sp_smoothstep(top, top * 0.2f, z) * patch * (1 - sp_smoothstep(0.6f, 0.97f, r));
        break; }
    default: { /* flame */
        float zl = powf(z, 1.5f);
        float cx = pp->wind.x * h * zl + turb * 0.10f * z * sp_noise3(V3(sv.x, z * h * 2.0f - pp->time * 2.0f, sv.y));
        float cy = pp->wind.y * h * zl + turb * 0.10f * z * sp_noise3(V3(sv.y, sv.z, z * h * 2.0f - pp->time * 2.0f));
        v3 q = V3(m.x - cx, m.y - cy, m.z);
        v3 wq = v3add(v3scale(V3(q.x, q.y, q.z - pp->time * 1.5f), f * 1.3f), sv);
        q = v3madd(q, vnoise(wq), turb * (0.015f + 0.10f * z));
        float r = sqrtf(q.x * q.x + q.y * q.y);
        float R = 0.80f * powf(z + 0.02f, 0.45f) * powf(fmaxf(1 - z, 0.0f), 0.9f);
        float core = R > 1e-4f ? 1 - r / R : -1;
        float cc = core + sp_fbm(v3scale(wq, 1.7f), 3, 2.1f, 0.5f) * turb * 0.6f * (0.3f + z);
        float heat = sp_smoothstep(0.0f, 0.65f, cc);
        dens = heat * 0.3f;
        *temp = heat > 0 ? pp->tpeak * (0.3f + 0.7f * powf(heat, 0.6f)) * (1 - 0.22f * z) : 0;
        return dens; }
    }
    if (pp->tpeak > 0 && dens > 0) *temp = pp->tpeak * (0.3f + 0.7f * powf(fminf(dens, 1.0f), 1.5f));
    return dens;
}

static const char *KNOWN[] = {"type", "name", "density", "density_scale", "albedo", "extinction_tint", "g", "emission", "emission_strength",
    "emission_visibility", "multiscatter", "bmin", "bmax", "max_distance", "step_scale", "max_steps", "samples", "height_falloff", "height_ref",
    "noise_amount", "noise_scale", "noise_octaves", "seed", "noise_speed", "time", "file", "interp", "emission_file", "temperature_file",
    "blackbody", "temperature_scale", "detail_noise", "shape", "center", "size", "resolution", "turbulence", "wind", "temperature", "doc", "comment", NULL};

int sp_volume_load(Scene *sc, void *vj) {
    const cJSON *j = vj;
    if (!cJSON_IsObject(j)) { fprintf(stderr, "setpiece: volume entry is not an object (ignored)\n"); return 0; }
    const char *type = js(j, "type", "fog");
    Vol *v = calloc(1, sizeof(Vol)); if (!v) return 0;
    snprintf(v->name, SP_NAME, "%s", js(j, "name", type));
    cJSON *u;
    cJSON_ArrayForEach(u, j) { int ok = 0; for (int i = 0; KNOWN[i]; i++) if (u->string && !strcmp(KNOWN[i], u->string)) ok = 1;
        if (!ok) fprintf(stderr, "setpiece: volume %s: unknown key '%s' (ignored; see docs/VOLUMES.md)\n", v->name, u->string ? u->string : "?"); }
    float density = sp_clamp(fin(jf(j, "density", jf(j, "density_scale", 1.0f)), 1.0f), 0.0f, 1e6f);
    v3 tint = v3clamp(jv3(j, "extinction_tint", V3(1, 1, 1)), 0.0f, 100.0f);
    v->sig_t = v3scale(tint, density);
    v->albedo = v3clamp(jv3(j, "albedo", V3(0.9f, 0.9f, 0.9f)), 0.0f, 1.0f);
    v->g = sp_clamp(fin(jf(j, "g", 0), 0), -0.95f, 0.95f);
    v->ms = sp_clamp(fin(jf(j, "multiscatter", 0), 0), 0.0f, 1.0f);
    v->estrength = sp_clamp(fin(jf(j, "emission_strength", 1), 1), 0.0f, 1e9f);
    v->emission = v3scale(v3clamp(jv3(j, "emission", V3(0, 0, 0)), 0.0f, 1e9f), v->estrength);
    v->emis_cam_only = !strcmp(js(j, "emission_visibility", "all"), "camera");
    v->step_scale = sp_clamp(fin(jf(j, "step_scale", 1), 1), 0.1f, 16.0f);
    v->max_steps = (int)sp_clamp(jf(j, "max_steps", 64), 8, 180);
    v->samples = (int)sp_clamp(jf(j, "samples", 1), 1, 4);
    v->max_distance = jf(j, "max_distance", -1);
    v->tscale = fin(jf(j, "temperature_scale", 1), 1);
    v->blackbody = jf(j, "blackbody", 0) != 0;
    v3 bmin = jv3(j, "bmin", V3(-SP_INF, -SP_INF, -SP_INF)), bmax = jv3(j, "bmax", V3(SP_INF, SP_INF, SP_INF));
    int has_box = J(j, "bmin") && J(j, "bmax");
    if (has_box) { v3 a = v3min(bmin, bmax), b = v3max(bmin, bmax); bmin = a; bmax = b; }
    int seed = (int)sp_clamp(fin(jf(j, "seed", 1), 1), -1e6f, 1e6f) % 4099;
    v3 sv = V3(seed * 17.13f, seed * -9.71f, seed * 5.31f);
    const cJSON *dn = J(j, "detail_noise");
    if (cJSON_IsObject(dn)) {
        v->dn_amount = sp_clamp(jf(dn, "amount", 0.5f), 0.0f, 1.0f);
        float s = jf(dn, "scale", 0); int ds = (int)sp_clamp(fin(jf(dn, "seed", (float)seed), 1), -1e6f, 1e6f) % 4099;
        v->dn_freq = s > 1e-6f ? 1 / s : 0; v->dn_oct = (int)sp_clamp(jf(dn, "octaves", 3), 1, 6);
        v->dn_off = v3add(jv3(dn, "offset", V3(0, 0, 0)), V3(ds * 3.7f, ds * 11.3f, ds * -6.1f));
        if (v->dn_freq > 0) v->dn_off = v3scale(v->dn_off, 1.0f); else v->dn_amount = v->dn_amount > 0 ? v->dn_amount : 0;
    }
    int ok = 1, vtype = SP_VOL_GRID;
    if (!strcmp(type, "fog") || !strcmp(type, "homogeneous")) {
        vtype = SP_VOL_HOMOGENEOUS;
        v->hk = sp_clamp(fin(jf(j, "height_falloff", 0), 0), 0.0f, 1e4f); v->href = fin(jf(j, "height_ref", 0), 0);
        v->n_amount = sp_clamp(fin(jf(j, "noise_amount", 0), 0), 0.0f, 1.0f);
        float ns = fmaxf(fin(jf(j, "noise_scale", 1), 1), 1e-5f);
        v->n_freq = 1 / ns; v->n_oct = (int)sp_clamp(jf(j, "noise_octaves", 3), 1, 6);
        v3 sp = J(j, "noise_speed") && cJSON_IsNumber(J(j, "noise_speed")) ? V3(jf(j, "noise_speed", 0), 0, 0) : jv3(j, "noise_speed", V3(0, 0, 0));
        v->n_off = v3sub(sv, v3scale(sp, jf(j, "time", 0) * v->n_freq));
        v->kind = v->n_amount > 0 ? K_NOISE : (v->hk > 0 ? K_HEIGHT : K_CONST);
        v->step = 0.5f * ns * v->step_scale;
        v->bmin = bmin; v->bmax = bmax; v->unbounded = !has_box;
    } else if (!strcmp(type, "grid")) {
        v->kind = K_GRID;
        if (!has_box) { fprintf(stderr, "setpiece: volume %s: grid needs bmin and bmax (using a 1 m cube at the origin)\n", v->name); bmin = V3(-0.5f, -0.5f, 0); bmax = V3(0.5f, 0.5f, 1); }
        char full[1024]; const char *file = js(j, "file", "");
        full_path(sc, file, full, sizeof full);
        v->dens = file[0] ? read_npy3(full, &v->nz, &v->ny, &v->nx) : NULL;
        if (!v->dens) { fprintf(stderr, "setpiece: volume %s: cannot load density grid '%s' (volume skipped)\n", v->name, full); ok = 0; }
        const char *names[2] = {js(j, "temperature_file", ""), js(j, "emission_file", "")};
        for (int k = 0; k < 2 && ok; k++) if (names[k][0]) {
            int a, b, c; full_path(sc, names[k], full, sizeof full);
            float *g = read_npy3(full, &a, &b, &c);
            if (!g || a != v->nz || b != v->ny || c != v->nx) { fprintf(stderr, "setpiece: volume %s: '%s' missing or not the same shape as the density grid (ignored)\n", v->name, full); free(g); continue; }
            if (k == 0) v->temp = g; else v->emis = g;
        }
        v->nearest = !strcmp(js(j, "interp", "trilinear"), "nearest");
    } else if (!strcmp(type, "procedural")) {
        v->kind = K_GRID;
        static const char *shapes[] = {"plume", "cloud", "wisp", "sphere_puff", "layer", "flame"};
        const char *sn = js(j, "shape", "sphere_puff"); ProcP pp; memset(&pp, 0, sizeof pp); pp.shape = -1;
        for (int i = 0; i < 6; i++) if (!strcmp(sn, shapes[i])) pp.shape = i;
        if (pp.shape < 0) { fprintf(stderr, "setpiece: volume %s: unknown shape '%s' (plume|cloud|wisp|sphere_puff|layer|flame); using sphere_puff\n", v->name, sn); pp.shape = SH_PUFF; }
        if (!has_box) {
            v3 c = jv3(j, "center", V3(0, 0, 0)), s = jv3(j, "size", V3(1, 1, 1));
            s = V3(fmaxf(fabsf(fin(s.x, 1)), 1e-5f), fmaxf(fabsf(fin(s.y, 1)), 1e-5f), fmaxf(fabsf(fin(s.z, 1)), 1e-5f));
            int base = pp.shape == SH_PLUME || pp.shape == SH_FLAME || pp.shape == SH_LAYER;
            bmin = V3(c.x - s.x * 0.5f, c.y - s.y * 0.5f, base ? c.z : c.z - s.z * 0.5f);
            bmax = V3(c.x + s.x * 0.5f, c.y + s.y * 0.5f, base ? c.z + s.z : c.z + s.z * 0.5f);
        }
        pp.ext = v3max(v3sub(bmax, bmin), V3(1e-6f, 1e-6f, 1e-6f));
        pp.turb = sp_clamp(fin(jf(j, "turbulence", 0.6f), 0.6f), 0.0f, 1.5f);
        pp.nscale = sp_clamp(fin(jf(j, "noise_scale", pp.shape == SH_LAYER ? 0.25f : 0.35f), 0.35f), 0.02f, 10.0f);
        pp.time = fin(jf(j, "time", 0), 0); pp.sv = sv; pp.seed = (uint32_t)seed;
        v3 w = jv3(j, "wind", V3(0, 0, 0)); cJSON *wj = J(j, "wind");
        if (cJSON_IsArray(wj) && cJSON_GetArraySize(wj) == 2) w = V3((float)cJSON_GetArrayItem(wj, 0)->valuedouble, (float)cJSON_GetArrayItem(wj, 1)->valuedouble, 0);
        pp.wind = v3clamp(w, -2.0f, 2.0f);
        pp.tpeak = sp_clamp(fin(jf(j, "temperature", pp.shape == SH_FLAME ? 1900.0f : 0.0f), 0), 0.0f, 12000.0f);
        int res = (int)sp_clamp(jf(j, "resolution", 64), 16, 160);
        float longest = fmaxf(pp.ext.x, fmaxf(pp.ext.y, pp.ext.z));
        v->nx = (int)sp_clamp(ceilf(res * pp.ext.x / longest), 4, 160); v->ny = (int)sp_clamp(ceilf(res * pp.ext.y / longest), 4, 160);
        v->nz = (int)sp_clamp(ceilf(res * pp.ext.z / longest), 4, 160);
        size_t cnt = (size_t)v->nx * v->ny * v->nz;
        v->dens = calloc(cnt, sizeof(float));
        if (pp.tpeak > 0) { v->temp = calloc(cnt, sizeof(float)); v->blackbody = 1; v->tscale = 1; }
        if (!v->dens || (pp.tpeak > 0 && !v->temp)) ok = 0;
        for (int z = 0; z < v->nz && ok; z++) for (int y = 0; y < v->ny; y++) for (int x = 0; x < v->nx; x++) {
            v3 n = V3(2 * (x + 0.5f) / v->nx - 1, 2 * (y + 0.5f) / v->ny - 1, (z + 0.5f) / v->nz); float T;
            float dv = shape_eval(&pp, n, &T); size_t idx = ((size_t)z * v->ny + y) * v->nx + x;
            if (x == 0 || y == 0 || x == v->nx - 1 || y == v->ny - 1 || z == v->nz - 1 || (z == 0 && pp.shape != SH_LAYER && pp.shape != SH_FLAME && pp.shape != SH_PLUME)) dv = 0;
            v->dens[idx] = isfinite(dv) && dv > 0 ? dv : 0;
            if (v->temp) v->temp[idx] = v->dens[idx] > 0 && isfinite(T) ? T : 0;
        }
    } else { fprintf(stderr, "setpiece: unknown volume type '%s' (fog|grid|procedural); skipped\n", type); ok = 0; }
    if (ok && v->kind == K_GRID) {
        v3 e = v3sub(bmax, bmin);
        if (!(e.x > 1e-9f && e.y > 1e-9f && e.z > 1e-9f)) { fprintf(stderr, "setpiece: volume %s: empty bounds (skipped)\n", v->name); ok = 0; }
        else grid_finish(v, bmin, bmax);
    }
    if (!ok) { free(v->dens); free(v->temp); free(v->emis); free(v); return 0; }
    sc->volumes = realloc(sc->volumes, sizeof(Volume) * (size_t)(sc->nvolumes + 1));
    Volume *pv = &sc->volumes[sc->nvolumes++]; memset(pv, 0, sizeof *pv);
    pv->type = vtype; snprintf(pv->name, SP_NAME, "%s", v->name);
    pv->bmin = v->bmin; pv->bmax = v->bmax; pv->sigma_s = v3mul(v->sig_t, v->albedo); pv->sigma_a = v3sub(v->sig_t, pv->sigma_s);
    pv->g = v->g; pv->emission = v->emission; pv->nx = v->nx; pv->ny = v->ny; pv->nz = v->nz; pv->density = v->dens; pv->temperature = v->temp;
    pv->density_scale = density; pv->step = v->step; pv->noise_scale = v->dn_freq > 0 ? 1 / v->dn_freq : 0; pv->noise_amount = v->dn_amount; pv->priv = v;
    return 1;
}

void sp_volume_init(Scene *sc) {
    if (!sc->nvolumes) return;
    VScene *vs = calloc(1, sizeof(VScene)); vs->samples = 1;
    /* bounds for "everywhere" media: the scene (+camera) padded by max_distance */
    v3 lo = sc->bmin, hi = sc->bmax;
    if (!(sc->nt > 0) || !(hi.x >= lo.x)) { lo = hi = sc->cam.pos; }
    lo = v3min(lo, sc->cam.pos); hi = v3max(hi, sc->cam.pos);
    for (int i = 0; i < sc->nlights; i++) if (sc->lights[i].type != SP_LIGHT_SUN) { lo = v3min(lo, sc->lights[i].pos); hi = v3max(hi, sc->lights[i].pos); }
    float diag = fmaxf(v3len(v3sub(hi, lo)), 1e-3f);
    for (int i = 0; i < sc->nvolumes; i++) {
        Vol *v = sc->volumes[i].priv; if (!v) continue;
        if (v->samples > vs->samples) vs->samples = v->samples;
        if (v->unbounded) {
            float pad = v->max_distance > 0 ? v->max_distance : diag;
            v->bmin = v3sub(lo, v3s(pad)); v->bmax = v3add(hi, v3s(pad));
            sc->volumes[i].bmin = v->bmin; sc->volumes[i].bmax = v->bmax;
        }
    }
    for (int i = 0; i < sc->nlights && vs->nl < MAXPIVOT; i++) {
        const Light *L = &sc->lights[i]; if (L->type == SP_LIGHT_SUN) continue;
        Pivot *p = &vs->piv[vs->nl++]; p->pos = L->pos; p->n = L->n; p->kind = 0; p->cos_o = 0;
        if (L->type == SP_LIGHT_SPOT && L->spot_cos_outer > 0.05f && L->spot_cos_outer < 1) {  /* slightly widened cone (soft bulbs) */
            float ang = acosf(L->spot_cos_outer) * 1.04f + 0.01f; p->cos_o = cosf(ang); p->kind = p->cos_o > 0.02f ? 1 : 0;
        } else if (L->type == SP_LIGHT_RECT || L->type == SP_LIGHT_DISK) p->kind = 2;
    }
    sc->volume_priv = vs;
}
