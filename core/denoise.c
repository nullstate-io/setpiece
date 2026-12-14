/* denoise.c - feature-guided, variance-adaptive CPU denoiser (owner: post).
 *
 * sp_denoise(sc, film) filters film->beauty in place. Pipeline:
 *   1. firefly suppression   isolated pixels far brighter than the 3rd-brightest of their 5x5 neighbourhood AND with
 *                            high relative sample variance are scaled down (converged glints are left alone)
 *   2. albedo demodulation   beauty / albedo -> "illumination", so texture detail is never blurred (white albedo for
 *                            glass, lights and background means those are filtered as plain radiance)
 *   3. variance prefilter    the per-pixel variance of the mean (very noisy itself at 4 spp) is smoothed over the surface
 *   4. a-trous wavelet       N passes of a 5x5 B3 kernel with holes (step 1,2,4,8,..), SVGF-style edge stopping on
 *                            object id, shading normal, slope-compensated depth and luminance/sigma (sigma from the
 *                            propagated variance), so the blur radius follows the noise level of each pixel
 *   5. pilot run (auto/strong) the input is filtered a second time with the luminance stop taken from the first result,
 *                            so weights follow the signal, not the noise (removes most low-frequency blotches)
 *   6. remodulation + blend  illumination * albedo, blended with the input by the relative noise of the pixel:
 *                            converged pixels (relative sigma < ~0.3 %) are returned untouched (bit-exact)
 * Silhouette pixels (a neighbour has another object id) are antialiased mixtures the AOVs cannot describe; the geometric
 * stops are relaxed there. Glass and mirror-like objects get a tighter luminance stop and no wide passes (their detail
 * is not in the AOVs) unless the pixel is too noisy to have detail worth protecting.
 *
 * render.denoise:  "none" (callers skip this function; an explicit call still filters, as auto), "light",
 *                  "auto" (default; "atrous" is an alias), "strong".
 * Cost at 2.16 MP: light 1.2, auto 3.4, strong 3.9 CPU-seconds, split over the render threads. Deterministic.
 * Measured quality and the comparison with OIDN: docs/POST.md.
 */
#include "setpiece.h"
#include <pthread.h>
#include <unistd.h>

typedef struct { float nx, ny, nz, z, zx, zy, conf, sl; } Feat;
typedef void (*RowFn)(void *ctx, int y0, int y1);
typedef struct { RowFn fn; void *ctx; int h; int next; } Job;
static void *job_run(void *a) {
    Job *j = a;
    for (;;) { int y = __sync_fetch_and_add(&j->next, 8); if (y >= j->h) break; j->fn(j->ctx, y, y + 8 < j->h ? y + 8 : j->h); }
    return NULL;
}
static void par_rows(RowFn fn, void *ctx, int h, int nt) {
    Job j = {fn, ctx, h, 0}; pthread_t th[16]; int made = 0;
    if (nt > 16) nt = 16;
    for (int i = 0; i < nt - 1; i++) if (!pthread_create(&th[made], NULL, job_run, &j)) made++;
    job_run(&j);
    for (int i = 0; i < made; i++) pthread_join(th[i], NULL);
}
static inline float lum3(const float *c) { return 0.2126f * c[0] + 0.7152f * c[1] + 0.0722f * c[2]; }
static inline float fexp(float x) { float t = 1.0f - 0.125f * x; t = t > 0 ? t : 0; t *= t; t *= t; return t * t; } /* ~exp(-x), 0 beyond 8 */
static inline float sstep(float a, float b, float x) { float t = sp_clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); }

typedef struct {
    int w, h, step, nt, mode;                /* mode 0 light, 1 auto, 2 strong */
    const Film *film; const int *id; Feat *ft;
    float *a, *b;                            /* ping-pong: rgb illumination + variance, 4 floats per pixel */
    float *vf, *vt, *v0;                     /* prefiltered variance, temp, initial prefiltered variance */
    float *lum0, *alb, *orig;                /* input luminance, demodulation albedo (3), firefly-clamped input (3) */
    const float *src; float *dst;            /* current pass */
    const float *vsrc; float *vdst; int vstride;
    float sigma_l, sigma_n, eps_l, ff_k, relax, vs_mix, vs_cap, edge_l, sigma_g;
    float id_pen; int id_mode;
    const float *guide;                     /* pilot luminance (second run), NULL in the first run */
    unsigned char *spec;                     /* per object: glass / mirror-like */
    int nobj;
} DN;

static void rows_lum(void *ctx, int y0, int y1) {
    DN *D = ctx; const Film *f = D->film;
    for (size_t i = (size_t)y0 * D->w; i < (size_t)y1 * D->w; i++) D->lum0[i] = lum3(f->beauty + 3 * i);
}

/* firefly clamp + demodulation + features */
static void rows_prep(void *ctx, int y0, int y1) {
    DN *D = ctx; const Film *f = D->film; int w = D->w, h = D->h;
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        size_t i = (size_t)y * w + x; float L = D->lum0[i], var = f->variance[i], ns = f->nsamples[i];
        float c[3] = {f->beauty[3 * i], f->beauty[3 * i + 1], f->beauty[3 * i + 2]};
        if (!(L == L) || L < 0 || L > 1e18f) { c[0] = c[1] = c[2] = 0; L = 0; var = 0; ns = 0; }   /* NaN/Inf guard */
        if (ns < 2) var = L * L;
        int id = D->id[i];
        /* firefly: brighter than k x the 3rd-brightest neighbour in 5x5, and statistically unreliable */
        if (L > 0 && var > 0.16f * L * L) {
            float t1 = 0, t2 = 0, t3 = 0;
            for (int dy = -2; dy <= 2; dy++) { int yy = y + dy; if (yy < 0 || yy >= h) continue;
                for (int dx = -2; dx <= 2; dx++) { int xx = x + dx; if (xx < 0 || xx >= w || (!dx && !dy)) continue;
                    float v = D->lum0[(size_t)yy * w + xx];
                    if (v > t1) { t3 = t2; t2 = t1; t1 = v; } else if (v > t2) { t3 = t2; t2 = v; } else if (v > t3) t3 = v; } }
            float lim = D->ff_k * t3 + 1e-6f;
            if (L > lim) { float s = lim / L; c[0] *= s; c[1] *= s; c[2] *= s; var *= s * s; L = lim; }
        }
        D->orig[3 * i] = c[0]; D->orig[3 * i + 1] = c[1]; D->orig[3 * i + 2] = c[2];
        float *al = D->alb + 3 * i, *o = D->a + 4 * i;
        for (int k = 0; k < 3; k++) { float a = f->albedo[3 * i + k]; al[k] = a > 0.03f ? (a < 16.0f ? a : 16.0f) : 0.03f; o[k] = c[k] / al[k]; }
        float Li = lum3(o);
        o[3] = L > 1e-12f ? var * (Li / L) * (Li / L) : var / (lum3(al) * lum3(al));
        Feat *F = &D->ft[i];
        float nx = f->normal[3 * i], ny = f->normal[3 * i + 1], nz = f->normal[3 * i + 2], nl = sqrtf(nx * nx + ny * ny + nz * nz);
        if (nl > 1e-4f) { F->nx = nx / nl; F->ny = ny / nl; F->nz = nz / nl; } else { F->nx = 0; F->ny = 0; F->nz = 1; }   /* background: any constant */
        F->z = f->depth[i];
        float zc = F->z, zx = 0, zy = 0;
        if (id >= 0) {
            float a = 0, b = 0; int ha = 0, hb = 0;
            if (x + 1 < w && D->id[i + 1] == id) { a = f->depth[i + 1] - zc; ha = 1; }
            if (x > 0 && D->id[i - 1] == id) { b = zc - f->depth[i - 1]; hb = 1; }
            zx = ha && hb ? (fabsf(a) < fabsf(b) ? a : b) : ha ? a : b;
            a = b = 0; ha = hb = 0;
            if (y + 1 < h && D->id[i + w] == id) { a = f->depth[i + w] - zc; ha = 1; }
            if (y > 0 && D->id[i - w] == id) { b = zc - f->depth[i - w]; hb = 1; }
            zy = ha && hb ? (fabsf(a) < fabsf(b) ? a : b) : ha ? a : b;
        }
        F->zx = zx; F->zy = zy;
        /* Silhouette pixels are antialiased mixtures of two surfaces (the AOVs describe only one of them): relax the
           geometric stops there so they can borrow from both sides instead of staying noisy. */
        int edge = 0;
        for (int dy = -1; dy <= 1 && !edge; dy++) { int yy = y + dy; if (yy < 0 || yy >= h) continue;
            for (int dx = -1; dx <= 1; dx++) { int xx = x + dx; if (xx < 0 || xx >= w) continue; if (D->id[(size_t)yy * w + xx] != id) { edge = 1; break; } } }
        F->conf = edge ? 0.2f : 1.0f;
        F->sl = (id >= 0 && id < D->nobj && D->spec[id]) ? 2.5f : 1.0f;
    }
}

/* 3x3 binomial blur of the variance over same-object pixels, with holes */
static void rows_var(void *ctx, int y0, int y1) {
    DN *D = ctx; int w = D->w, h = D->h, s = D->step, st = D->vstride;
    static const float K[3] = {1, 2, 1};
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        size_t i = (size_t)y * w + x; int id = D->id[i]; float sum = 0, sw = 0;
        for (int dy = -1; dy <= 1; dy++) { int yy = y + dy * s; if (yy < 0 || yy >= h) continue;
            for (int dx = -1; dx <= 1; dx++) { int xx = x + dx * s; if (xx < 0 || xx >= w) continue;
                size_t j = (size_t)yy * w + xx; if (D->id[j] != id && D->ft[i].conf * D->ft[j].conf > 0.5f) continue;
                float k = K[dy + 1] * K[dx + 1]; sum += k * D->vsrc[j * st + (st == 4 ? 3 : 0)]; sw += k; } }
        D->vdst[i] = sw > 0 ? sum / sw : 0;
    }
}

/* Spatial variance of the illumination luminance over the surface (5x5, feature-weighted). Used only to RAISE a
   temporal variance that is underestimated at very low sample counts, never beyond `vs_cap` x the local temporal value,
   so converged pixels next to real illumination edges stay protected. */
static void rows_vspatial(void *ctx, int y0, int y1) {
    DN *D = ctx; int w = D->w, h = D->h; const Feat *ft = D->ft; const float *a = D->a;
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        size_t i = (size_t)y * w + x; const Feat F = ft[i]; int id = D->id[i];
        float ns = D->film->nsamples[i], kf = D->vs_mix * sp_clamp((40.0f - ns) / 32.0f, 0, 1);
        float v = D->v0[i];
        if (kf > 0 && v > 0) {
            float s1 = 0, s2 = 0, sw = 0;
            for (int dy = -2; dy <= 2; dy++) { int yy = y + dy; if (yy < 0 || yy >= h) continue;
                for (int dx = -2; dx <= 2; dx++) { int xx = x + dx; if (xx < 0 || xx >= w) continue;
                    size_t j = (size_t)yy * w + xx; if (D->id[j] != id) continue;
                    float dn = 1.0f - (F.nx * ft[j].nx + F.ny * ft[j].ny + F.nz * ft[j].nz);
                    float wt = fexp((dn > 0 ? dn : 0) * 16.0f); float l = lum3(a + 4 * j);
                    s1 += wt * l; s2 += wt * l * l; sw += wt; } }
            if (sw > 3.0f) { float m = s1 / sw, vs = (s2 / sw - m * m) * kf; float cap = D->vs_cap * v; vs = vs < cap ? vs : cap; if (vs > v) v = vs; }
        }
        D->vt[i] = v;
    }
}

static void rows_atrous(void *ctx, int y0, int y1) {
    DN *D = ctx; int w = D->w, h = D->h, s = D->step;
    static const float K[5] = {1.0f, 4.0f, 6.0f, 4.0f, 1.0f};
    const float *src = D->src; const Feat *ft = D->ft; const int *ids = D->id;
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        size_t i = (size_t)y * w + x; const float *c = src + 4 * i; float *o = D->dst + 4 * i;
        float vp = D->vf[i]; int id = ids[i];
        if (!(vp > 1e-20f)) { o[0] = c[0]; o[1] = c[1]; o[2] = c[2]; o[3] = c[3]; continue; }
        const Feat F = ft[i];
        const float *gd = D->guide;
        float lp = gd ? gd[i] : lum3(c), sd = sqrtf(vp);
        float rel = sd / (lp + D->eps_l * 50.0f);
        /* glass / mirrors: detail behind the surface is not in the AOVs, so stop harder on luminance and skip the wide
           passes - unless the pixel is so noisy that there is no detail to protect yet */
        float sl = 1.0f + (F.sl - 1.0f) * (1.0f - sstep(0.15f, 0.6f, gd ? sqrtf(D->v0[i]) / (lp + D->eps_l * 50.0f) : rel));
        if (sl > 1.6f && s >= 8) { o[0] = c[0]; o[1] = c[1]; o[2] = c[2]; o[3] = c[3]; continue; }
        float il = gd ? sl / (D->sigma_g * sqrtf(D->v0[i]) + D->eps_l) : sl / (D->sigma_l * sd + D->eps_l);
        float relax = 1.0f / (1.0f + D->relax * rel);   /* noisier pixel -> weaker geometric stops */
        float sn = D->sigma_n * relax;
        float sw = 36.0f, sr = c[0] * sw, sg = c[1] * sw, sb = c[2] * sw, sv = c[3] * sw * sw;
        float fs = (float)s, zxs = F.zx * fs, zys = F.zy * fs, ztol = 0.004f * F.z + 1e-7f;
        for (int dy = -2; dy <= 2; dy++) {
            int yy = y + dy * s; if (yy < 0 || yy >= h) continue;
            for (int dx = -2; dx <= 2; dx++) {
                int xx = x + dx * s; if (xx < 0 || xx >= w || (!dx && !dy)) continue;
                size_t j = (size_t)yy * w + xx; const Feat *G = &ft[j]; const float *q = src + 4 * j;
                float cc = F.conf * G->conf;
                float dn = 1.0f - (F.nx * G->nx + F.ny * G->ny + F.nz * G->nz); dn = dn > 0 ? dn : 0;
                float ez = zxs * (float)dx + zys * (float)dy;
                float dz = fabsf(F.z + ez - G->z) / (fabsf(ez) + ztol); dz = dz < 8.0f ? dz : 8.0f;
                float e = fabsf((gd ? gd[j] : lum3(q)) - lp) * il + cc * (dn * sn + dz * relax) + (ids[j] != id ? D->id_pen * (D->id_mode ? sqrtf(cc) : cc) : 0.0f);
                float wt = K[dy + 2] * K[dx + 2] * fexp(e);
                sr += wt * q[0]; sg += wt * q[1]; sb += wt * q[2]; sv += wt * wt * q[3]; sw += wt;
            }
        }
        float inv = 1.0f / sw; o[0] = sr * inv; o[1] = sg * inv; o[2] = sb * inv; o[3] = sv * inv * inv;
    }
}

/* second run setup: pilot luminance -> lum0, input illumination restored into `a` (variance = prefiltered v0) */
static void rows_pilot(void *ctx, int y0, int y1) {
    DN *D = ctx; const float *res = D->src;
    for (size_t i = (size_t)y0 * D->w; i < (size_t)y1 * D->w; i++) {
        D->lum0[i] = lum3(res + 4 * i);
        float *o = D->a + 4 * i; const float *c = D->orig + 3 * i, *al = D->alb + 3 * i;
        o[0] = c[0] / al[0]; o[1] = c[1] / al[1]; o[2] = c[2] / al[2]; o[3] = D->v0[i];
    }
}

static void rows_final(void *ctx, int y0, int y1) {
    DN *D = ctx; Film *f = (Film *)D->film; const float *res = D->src;
    float lo = D->mode == 2 ? 0.0015f : 0.003f, hi = D->mode == 2 ? 0.008f : D->mode == 0 ? 0.03f : 0.015f;
    for (size_t i = (size_t)y0 * D->w; i < (size_t)y1 * D->w; i++) {
        const float *o = D->orig + 3 * i; float *out = f->beauty + 3 * i;
        const float *r = res + 4 * i, *al = D->alb + 3 * i;
        float rel = sqrtf(D->v0[i] > 0 ? D->v0[i] : 0) / (lum3(r) + D->eps_l * 4.0f);
        float t = sstep(lo, hi, rel);
        for (int k = 0; k < 3; k++) { float v = r[k] * al[k]; out[k] = o[k] + t * (v - o[k]); }
    }
}

/* ---- emissive-particle layer ----------------------------------------------------------------------
 * Sparks, embers, fireflies and bokeh bulbs are sub-pixel, very bright and (through the min_pixels fade) stochastic:
 * at 6-16 spp they are isolated high-variance pixels, which the firefly clamp dims and the a-trous passes spread into
 * square lattices. They are, however, the one part of the image that is known analytically: sp_particles_emission()
 * gives their radiance along a camera ray with exact opacity. So before filtering, the layer E (premultiplied
 * emission) and its transmittance T are ray-cast here with the pixel filter and lens of the renderer (occluded by the
 * scene geometry, attenuated by volumes); pixels touched by the layer are in-painted from their untouched neighbours
 * (beauty, variance and the guide AOVs), the remaining image is denoised as usual, and at the end
 * beauty = T * denoised + E. Streaks stay thin, antialiased and at full brightness at any sample count.
 * Emitters that are not dark opaque bodies (transmissive or pale base: rain with a glow) are purely additive (T = 1).
 * Where the layer is faint against what is behind it (pale rain streaks or a glow halo across a lit subject) the pixel
 * is not in-painted (that would blur the subject): the expected layer is subtracted instead, (beauty - E) / T.
 * SETPIECE_DN_PARTICLES=0 disables it (old behaviour). */
float sp_particles_emission(const Scene *sc, const Ray *ray, v3 *Le, float *tnear);   /* particles.c */
void sp_particles_init(Scene *sc);
typedef struct { const Scene *sc; Film *film; float *ec, *tr; unsigned char *m0, *mask; int w, h, K; int any; int by_depth; } PL;

static void pl_ray(const Scene *sc, float sx, float sy, RNG *rng, Ray *r) {   /* = camera_ray() of integrator.c */
    const Camera *c = &sc->cam;
    float aspect = (float)sc->rs.width / sc->rs.height;
    float x = (2 * sx - 1) * aspect + c->shift_x, y = (1 - 2 * sy) + c->shift_y;
    r->tmin = c->clip_near; r->tmax = SP_INF;
    if (c->ortho) { float hh = c->ortho_height * 0.5f; r->o = v3add(c->pos, v3add(v3scale(c->right, x * hh), v3scale(c->up, y * hh))); r->d = c->fwd; return; }
    v3 d = v3norm(v3add(c->fwd, v3add(v3scale(c->right, x * c->tan_half_fov), v3scale(c->up, y * c->tan_half_fov))));
    r->o = c->pos; r->d = d;
    if (c->lens_radius > 0) {
        float lx, ly;
        if (c->blades >= 3) {
            float u1 = rnd(rng), u2 = rnd(rng); int k = (int)(rnd(rng) * c->blades); if (k >= c->blades) k = c->blades - 1;
            float a0 = c->blade_rotation + 2 * SP_PI * k / c->blades, a1 = c->blade_rotation + 2 * SP_PI * (k + 1) / c->blades;
            if (u1 + u2 > 1) { u1 = 1 - u1; u2 = 1 - u2; }
            lx = u1 * cosf(a0) + u2 * cosf(a1); ly = u1 * sinf(a0) + u2 * sinf(a1);
        } else sp_sample_disk(rnd(rng), rnd(rng), &lx, &ly);
        lx *= c->lens_radius; ly *= c->lens_radius;
        v3 pf = v3madd(c->pos, d, c->focus_dist / v3dot(d, c->fwd));
        r->o = v3add(c->pos, v3add(v3scale(c->right, lx), v3scale(c->up, ly)));
        r->d = v3norm(v3sub(pf, r->o));
    }
}

static void rows_pl_cast(void *ctx, int y0, int y1) {
    PL *P = ctx; const Scene *sc = P->sc; int w = P->w, h = P->h, K = P->K;
    int ks = (int)(sqrtf((float)K) + 0.5f); if (ks < 1) ks = 1;
    int found = 0;
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        size_t i = (size_t)y * w + x;
        RNG rng; rng_seed(&rng, 0xF00DULL * 0x9E3779B97F4A7C15ULL + i, i + 12345);
        v3 acc = V3(0, 0, 0); float ts = 0;
        for (int s = 0; s < ks * ks; s++) {
            float u1 = ((s % ks) + rnd(&rng)) / ks, u2 = ((s / ks) + rnd(&rng)) / ks;
            float jx = 0.5f + 0.75f * (u1 < 0.5f ? sqrtf(2 * u1) - 1 : 1 - sqrtf(2 - 2 * u1));
            float jy = 0.5f + 0.75f * (u2 < 0.5f ? sqrtf(2 * u2) - 1 : 1 - sqrtf(2 - 2 * u2));
            Ray ray; pl_ray(sc, (x + jx) / w, (y + jy) / h, &rng, &ray);
            v3 Le; float tn, T = sp_particles_emission(sc, &ray, &Le, &tn);
            if (tn < SP_INF && P->by_depth) {   /* `setpiece_core post|denoise`: no scene BVH, occlusion from the depth AOV */
                float zp = tn * v3dot(ray.d, sc->cam.fwd), zg = P->film->depth[i];
                if (P->film->objid[i] >= 0 && zg > 0 && zg < zp * 0.98f) { Le = V3(0, 0, 0); T = 1; }
            } else if (tn < SP_INF) {
                Hit gh; Ray gr = ray;
                if (sp_intersect(sc, &gr, &gh) && gh.t < SP_INF) {
                    if (gh.t <= tn) { Le = V3(0, 0, 0); T = 1; }
                    else { gr = ray; gr.tmax = gh.t; T = sp_particles_emission(sc, &gr, &Le, &tn); }
                }
                if (sc->nvolumes > 0 && tn < SP_INF) Le = v3mul(Le, sp_volume_transmittance(sc, ray.o, ray.d, tn, &rng));
            }
            acc = v3add(acc, Le); ts += T;
        }
        float inv = 1.0f / (ks * ks);
        P->ec[3 * i] = acc.x * inv; P->ec[3 * i + 1] = acc.y * inv; P->ec[3 * i + 2] = acc.z * inv; P->tr[i] = ts * inv;
        int hit = (ts * inv < 0.9995f) || (acc.x + acc.y + acc.z > 0);
        /* 1 = faint against the pixel (subtract), 2 = dominant (in-paint the pixel and its neighbours) */
        P->m0[i] = !hit ? 0 : (lum3(P->ec + 3 * i) > 0.3f * lum3(P->film->beauty + 3 * i) + 0.004f || ts * inv < 0.5f) ? 2 : 1;
        found |= hit;
    }
    if (found) __sync_fetch_and_or(&P->any, 1);
}

/* in-paint the pixels of the layer (and their 8-neighbours, which hold stray filter-tail samples) from clean pixels */
static void rows_pl_fill(void *ctx, int y0, int y1) {
    PL *P = ctx; Film *f = P->film; int w = P->w, h = P->h;
    static const int RR[7] = {1, 2, 3, 5, 8, 12, 18};
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        size_t i = (size_t)y * w + x; if (!P->mask[i]) continue;
        int id = f->objid[i], done = 0;
        if (P->mask[i] == 2) {   /* faint layer: remove its expected value, keep the pixel */
            float T = P->tr[i] > 0.05f ? P->tr[i] : 0.05f;
            for (int c = 0; c < 3; c++) { float v = (f->beauty[3 * i + c] - P->ec[3 * i + c]) / T; f->beauty[3 * i + c] = v > 0 ? v : 0; }
            continue;
        }
        for (int ri = 0; ri < 7 && !done; ri++) {
            int r = RR[ri]; float sw[2] = {0, 0}, sb[2][3] = {{0}}, sa[2][3] = {{0}}, sn[2][3] = {{0}}, sv[2] = {0, 0}, sd[2] = {0, 0}, sns[2] = {0, 0}, bd[2] = {1e9f, 1e9f}; int bid[2] = {-1, -1}, cnt[2] = {0, 0};
            for (int dy = -r; dy <= r; dy++) { int yy = y + dy; if (yy < 0 || yy >= h) continue;
                for (int dx = -r; dx <= r; dx++) { int xx = x + dx; if (xx < 0 || xx >= w) continue;
                    size_t j = (size_t)yy * w + xx; if (P->mask[j]) continue;   /* only untouched pixels are sources */
                    float d2 = (float)(dx * dx + dy * dy), wt = 1.0f / (d2 * d2 + 1.0f);
                    for (int k = (id >= 0 && f->objid[j] == id) ? 0 : 1; k < 2; k++) {
                        sw[k] += wt; cnt[k]++; for (int c = 0; c < 3; c++) { sb[k][c] += wt * f->beauty[3 * j + c]; sa[k][c] += wt * f->albedo[3 * j + c]; sn[k][c] += wt * f->normal[3 * j + c]; }
                        sv[k] += wt * f->variance[j]; sd[k] += wt * f->depth[j]; sns[k] += wt * f->nsamples[j];
                        if (d2 < bd[k]) { bd[k] = d2; bid[k] = f->objid[j]; }
                    } } }
            int k = cnt[0] >= 3 ? 0 : (cnt[1] >= 3 && (ri >= 1 || id < 0)) ? 1 : -1;
            if (k < 0) continue;
            float inv = 1.0f / sw[k];
            for (int c = 0; c < 3; c++) { f->beauty[3 * i + c] = sb[k][c] * inv; f->albedo[3 * i + c] = sa[k][c] * inv; f->normal[3 * i + c] = sn[k][c] * inv; }
            f->variance[i] = sv[k] * inv; f->depth[i] = sd[k] * inv; f->nsamples[i] = sns[k] * inv; f->objid[i] = bid[k];
            done = 1;
        }
        if (!done) {   /* inside a large emissive region: keep the (noisy) residual, the filter treats it like any pixel */
            float T = P->tr[i] > 0.05f ? P->tr[i] : 0.05f;
            for (int c = 0; c < 3; c++) { float v = (f->beauty[3 * i + c] - P->ec[3 * i + c]) / T; f->beauty[3 * i + c] = v > 0 ? v : 0; }
        }
    }
}

static void rows_pl_comp(void *ctx, int y0, int y1) {
    PL *P = ctx; Film *f = P->film;
    for (size_t i = (size_t)y0 * P->w; i < (size_t)y1 * P->w; i++) {
        if (!P->mask[i]) continue;
        for (int c = 0; c < 3; c++) f->beauty[3 * i + c] = f->beauty[3 * i + c] * P->tr[i] + P->ec[3 * i + c];
    }
}

/* returns 1 when a layer was separated (then call rows_pl_comp after filtering) */
static int pl_separate(PL *P, const Scene *sc, Film *film, int nt) {
    memset(P, 0, sizeof *P);
    if (sc->nparticles <= 0 || (getenv("SETPIECE_DN_PARTICLES") && !atoi(getenv("SETPIECE_DN_PARTICLES")))) return 0;
    int emissive = 0;
    for (int i = 0; i < sc->nparticles && !emissive; i++) {
        const Particle *p = &sc->particles[i];
        emissive = p->emission > 0 || (p->mat0 >= 0 && p->mat0 < sc->nmaterials && v3maxc(sc->materials[p->mat0].k.emission) > 0);
    }
    if (!emissive) return 0;
    int w = film->w, h = film->h; size_t n = (size_t)w * h;
    P->sc = sc; P->film = film; P->w = w; P->h = h; P->K = sc->cam.lens_radius > 0 ? 64 : 16;
    if (!sc->bvh) {
        /* called on saved AOVs (`setpiece_core denoise` / `post`) before the acceleration structures exist: build the
           particle BVH only (cheap) and take the occlusion by the scene from the depth AOV */
        sp_particles_init((Scene *)sc); P->by_depth = 1;
    }
    P->ec = malloc(n * 3 * sizeof(float)); P->tr = malloc(n * sizeof(float)); P->m0 = malloc(n); P->mask = malloc(n);
    if (!P->ec || !P->tr || !P->m0 || !P->mask) { free(P->ec); free(P->tr); free(P->m0); free(P->mask); memset(P, 0, sizeof *P); return 0; }
    par_rows(rows_pl_cast, P, h, nt);
    if (!P->any) { free(P->ec); free(P->tr); free(P->m0); free(P->mask); memset(P, 0, sizeof *P); return 0; }
    size_t cnt = 0;
    for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
        int m = 0;
        for (int dy = -1; dy <= 1 && !m; dy++) { int yy = y + dy; if (yy < 0 || yy >= h) continue;
            for (int dx = -1; dx <= 1; dx++) { int xx = x + dx; if (xx >= 0 && xx < w && P->m0[(size_t)yy * w + xx] == 2) { m = 1; break; } } }
        if (!m && P->m0[(size_t)y * w + x]) m = 2;
        P->mask[(size_t)y * w + x] = (unsigned char)m; cnt += m != 0;
    }
    par_rows(rows_pl_fill, P, h, nt);
    fprintf(stderr, "setpiece: denoise: emissive particle layer separated (%.1f%% of the pixels, %d rays/pixel)\n", 100.0 * cnt / n, P->K);
    return 1;
}

void sp_denoise(const Scene *sc, Film *film) {
    const char *m = sc->rs.denoise;
    if (!film || !film->beauty || film->w < 3 || film->h < 3) return;
    /* "none" is honoured by the callers (main.c skips this function in `render` and `post`). Reaching here with "none"
       means an explicit request (`setpiece_core denoise` on AOVs of a scene rendered without denoising): filter with auto. */
    if (!strcmp(m, "none") || !strcmp(m, "off")) { fprintf(stderr, "setpiece: denoise: render.denoise is \"%s\" but denoising was requested explicitly; using auto\n", m); m = "auto"; }
    DN D; memset(&D, 0, sizeof D);
    PL PLy; int has_pl = 0;
    D.mode = !strcmp(m, "light") ? 0 : !strcmp(m, "strong") ? 2 : 1;
    if (D.mode == 1 && strcmp(m, "auto") && strcmp(m, "atrous") && m[0]) fprintf(stderr, "setpiece: unknown denoise mode '%s', using auto (none|light|auto|strong)\n", m);
    double t0 = sp_now();
    int w = film->w, h = film->h; size_t n = (size_t)w * h;
    D.w = w; D.h = h; D.film = film; D.id = film->objid;
    D.nt = sc->rs.threads > 0 ? sc->rs.threads : (int)sysconf(_SC_NPROCESSORS_ONLN);
    if (D.nt < 1) D.nt = 1;
    has_pl = pl_separate(&PLy, sc, film, D.nt);   /* emissive particles: taken out before filtering, composited back after */
    D.a = malloc(n * 4 * sizeof(float)); D.b = malloc(n * 4 * sizeof(float)); D.ft = malloc(n * sizeof(Feat));
    D.vf = malloc(n * sizeof(float)); D.vt = malloc(n * sizeof(float)); D.v0 = malloc(n * sizeof(float));
    D.lum0 = malloc(n * sizeof(float)); D.alb = malloc(n * 3 * sizeof(float)); D.orig = malloc(n * 3 * sizeof(float));
    D.nobj = sc->nobjects > 0 ? sc->nobjects : 0; D.spec = calloc((size_t)D.nobj + 1, 1);
    if (!D.a || !D.b || !D.ft || !D.vf || !D.vt || !D.v0 || !D.lum0 || !D.alb || !D.orig || !D.spec) {
        fprintf(stderr, "setpiece: denoise: out of memory, skipped\n"); goto done;
    }
    for (int i = 0; i < D.nobj; i++) {
        int mi = sc->objects[i].mat;
        if (mi >= 0 && mi < sc->nmaterials) { const MatSample *k = &sc->materials[mi].k; D.spec[i] = k->transmission > 0.5f || (k->metallic > 0.5f && k->roughness < 0.2f); }
    }
    static const float SL[3] = {2.0f, 4.0f, 8.0f}, SN[3] = {64.0f, 40.0f, 24.0f}, FF[3] = {4.0f, 2.5f, 1.8f};
    static const int IT[3] = {3, 5, 6};
    D.sigma_l = SL[D.mode]; D.sigma_n = SN[D.mode]; D.ff_k = FF[D.mode]; D.relax = 3.0f;
    int niter = IT[D.mode];
    D.vs_mix = 1.2f; D.vs_cap = 4.0f; D.edge_l = 1.0f;
    D.id_pen = 12.0f; D.id_mode = 0;
    if (getenv("SETPIECE_DN_EP")) D.id_mode = atoi(getenv("SETPIECE_DN_EP"));
    if (getenv("SETPIECE_DN_IP")) D.id_pen = (float)atof(getenv("SETPIECE_DN_IP"));
    int pilot = D.mode >= 1; D.sigma_g = D.mode == 2 ? 0.7f : 0.45f; float pilot_n = 0.35f;
    if (getenv("SETPIECE_DN_PN")) pilot_n = (float)atof(getenv("SETPIECE_DN_PN"));
    if (getenv("SETPIECE_DN_PILOT")) pilot = atoi(getenv("SETPIECE_DN_PILOT"));
    if (getenv("SETPIECE_DN_SG")) D.sigma_g = (float)atof(getenv("SETPIECE_DN_SG"));
    if (getenv("SETPIECE_DN_VS")) D.vs_mix = (float)atof(getenv("SETPIECE_DN_VS"));
    if (getenv("SETPIECE_DN_VC")) D.vs_cap = (float)atof(getenv("SETPIECE_DN_VC"));
    if (getenv("SETPIECE_DN_EL")) D.edge_l = (float)atof(getenv("SETPIECE_DN_EL"));
    if (getenv("SETPIECE_DN_SL")) D.sigma_l = (float)atof(getenv("SETPIECE_DN_SL"));      /* tuning hooks (undocumented) */
    if (getenv("SETPIECE_DN_SN")) D.sigma_n = (float)atof(getenv("SETPIECE_DN_SN"));
    if (getenv("SETPIECE_DN_RELAX")) D.relax = (float)atof(getenv("SETPIECE_DN_RELAX"));
    if (getenv("SETPIECE_DN_IT")) niter = sp_clamp(atoi(getenv("SETPIECE_DN_IT")), 1, 8);
    par_rows(rows_lum, &D, h, D.nt);
    par_rows(rows_prep, &D, h, D.nt);
    { double s = 0; size_t c = 0; for (size_t i = 0; i < n; i += 7) { s += lum3(D.a + 4 * i); c++; } D.eps_l = c ? (float)(s / (double)c) * 0.002f + 1e-9f : 1e-6f; }
    /* initial variance: wide smoothing (3x3 at step 1 then step 2), because a 4-sample variance is itself very noisy */
    D.step = 1; D.vsrc = D.a; D.vstride = 4; D.vdst = D.vt; par_rows(rows_var, &D, h, D.nt);
    D.step = 2; D.vsrc = D.vt; D.vstride = 1; D.vdst = D.v0; par_rows(rows_var, &D, h, D.nt);
    if (D.vs_mix > 0) { par_rows(rows_vspatial, &D, h, D.nt); memcpy(D.v0, D.vt, n * sizeof(float)); }
    memcpy(D.vf, D.v0, n * sizeof(float));
    for (size_t i = 0; i < n; i++) if (D.a[4 * i + 3] < D.v0[i]) D.a[4 * i + 3] = D.v0[i];   /* no pixel pretends to be cleaner than its surroundings */
    float *src = D.a, *dst = D.b;
    for (int it = 0; it < niter; it++) {
        if (it > 0) { D.step = 1; D.vsrc = src; D.vstride = 4; D.vdst = D.vf; par_rows(rows_var, &D, h, D.nt); }
        D.step = 1 << it; D.src = src; D.dst = dst; par_rows(rows_atrous, &D, h, D.nt);
        float *t = src; src = dst; dst = t;
    }
    /* Second run: filter the ORIGINAL illumination again, but take the luminance edge-stop from the first result (the
       "pilot"). Weights then follow the signal instead of the noise, which removes most of the blotchiness that plain
       a-trous filtering leaves at 4-8 spp. */
    if (pilot) {
        if (src == D.a) { memcpy(D.b, D.a, n * 4 * sizeof(float)); src = D.b; }   /* keep the pilot out of `a` */
        D.src = src; par_rows(rows_pilot, &D, h, D.nt);
        D.guide = D.lum0; memcpy(D.vf, D.v0, n * sizeof(float));
        D.sigma_n *= pilot_n;   /* the pilot already separates differently shaded facets, so the normal stop can loosen */
        float *s2 = D.a, *d2 = D.b;
        for (int it = 0; it < niter; it++) {
            D.step = 1 << it; D.src = s2; D.dst = d2; par_rows(rows_atrous, &D, h, D.nt);
            float *t = s2; s2 = d2; d2 = t;
        }
        src = s2; D.guide = NULL;
    }
    D.src = src; par_rows(rows_final, &D, h, D.nt);
    fprintf(stderr, "setpiece: denoise %s %dx%d in %.2fs\n", D.mode == 0 ? "light" : D.mode == 2 ? "strong" : "auto", w, h, sp_now() - t0);
done:
    if (has_pl) { par_rows(rows_pl_comp, &PLy, film->h, D.nt); free(PLy.ec); free(PLy.tr); free(PLy.m0); free(PLy.mask); }
    free(D.a); free(D.b); free(D.ft); free(D.vf); free(D.vt); free(D.v0); free(D.lum0); free(D.alb); free(D.orig); free(D.spec);
}
