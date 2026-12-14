/* integrator.c - unidirectional path tracer with next-event estimation + MIS, film accumulation, AOVs,
 * per-pixel adaptive sampling, section (clip) plane with capped solids, transparent shadows. */
#include "setpiece.h"
#include <pthread.h>
#include <stdatomic.h>
#include <time.h>

double sp_now(void) { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return ts.tv_sec + ts.tv_nsec * 1e-9; }

static int g_simple_shadows = 1;
void sp_particles_shade(const Scene *sc, const Hit *hit, MatSample *ms) __attribute__((weak));   /* optional, particles.c */
static _Thread_local uint64_t tl_rays;

void sp_hit_finish(const Scene *sc, const Ray *ray, Hit *hit) {
    int t = hit->tri; const int *ix = &sc->tri[3 * t];
    float w = 1 - hit->bu - hit->bv, u = hit->bu, v = hit->bv;
    hit->P = v3add(v3add(v3scale(sc->P[ix[0]], w), v3scale(sc->P[ix[1]], u)), v3scale(sc->P[ix[2]], v));
    hit->Ng = sc->tri_ng[t];
    v3 ns = v3add(v3add(v3scale(sc->N[ix[0]], w), v3scale(sc->N[ix[1]], u)), v3scale(sc->N[ix[2]], v));
    float l = v3len(ns);
    hit->Ns = l > 1e-8f ? v3scale(ns, 1 / l) : hit->Ng;
    if (v3dot(hit->Ns, hit->Ng) < 0) hit->Ns = v3neg(hit->Ns);
    hit->wo = v3neg(ray->d);
    hit->front = v3dot(hit->wo, hit->Ng) > 0;
    hit->obj = sc->tri_obj[t]; hit->mat = sc->tri_mat[t];
    hit->Po = m34_point(&sc->objects[hit->obj].to_object, hit->P);
    hit->uv[0] = sc->UV[2 * ix[0]] * w + sc->UV[2 * ix[1]] * u + sc->UV[2 * ix[2]] * v;
    hit->uv[1] = sc->UV[2 * ix[0] + 1] * w + sc->UV[2 * ix[1] + 1] * u + sc->UV[2 * ix[2] + 1] * v;
    hit->footprint = 0; hit->depth = 0;
}

int sp_trace(const Scene *sc, const Ray *ray, Hit *hit) {
    Ray r = *ray; int clipped = 0;
    const Camera *c = &sc->cam;
    for (int iter = 0; iter < 256; iter++) {
        tl_rays++;
        int found = sp_intersect(sc, &r, hit);
        if (found) sp_hit_finish(sc, &r, hit);
        if (sc->nparticles) {
            Ray pr = r; if (found) pr.tmax = hit->t;
            Hit ph; if (sp_particles_intersect(sc, &pr, &ph, NULL)) { *hit = ph; found = 1; }
        }
        if (!found) return 0;
        if (c->has_clip_plane && v3dot(hit->P, c->clip_n) > c->clip_d && !(hit->tri >= 0 && sc->materials[hit->mat].no_clip)) { r.tmin = hit->t * (1 + 1e-5f) + 1e-7f; clipped = 1; continue; }
        if (clipped && !hit->front && hit->tri >= 0) {
            /* we skipped the near part of a closed solid: cap it at the section plane */
            float dn = v3dot(r.d, c->clip_n);
            if (fabsf(dn) > 1e-8f) {
                float tp = (c->clip_d - v3dot(r.o, c->clip_n)) / dn;
                if (tp > ray->tmin && tp < hit->t) {
                    hit->t = tp; hit->P = v3madd(r.o, r.d, tp); hit->Ng = hit->Ns = c->clip_n;
                    hit->front = v3dot(hit->wo, hit->Ng) > 0;
                    hit->Po = m34_point(&sc->objects[hit->obj].to_object, hit->P);
                    if (sc->materials[hit->mat].cap_mat) hit->mat = sc->materials[hit->mat].cap_mat - 1;   /* e.g. bare metal under a black coating */
                    else if (c->clip_cap_mat && sc->materials[hit->mat].k.transmission < 0.5f) hit->mat = c->clip_cap_mat - 1;   /* scene-wide cap (glass keeps its own) */
                }
            }
        }
        return 1;
    }
    return 0;
}

void sp_shade(const Scene *sc, const Hit *hit, MatSample *ms, RNG *rng) {
    const Material *m = &sc->materials[hit->mat];
    *ms = m->k;
    ms->N = hit->front ? hit->Ns : v3neg(hit->Ns);
    ms->thin_walled = m->thin;
    if (hit->tri < 0) { if (sp_particles_shade) sp_particles_shade(sc, hit, ms); return; }   /* particles: per-particle colour/emission */
    int np; const SpProc *procs = sp_procs(&np);
    for (int i = 0; i < m->nprocs; i++) procs[m->proc[i]].eval(sc, m, m->pp[i], hit, ms, rng);
    ms->roughness = sp_clamp(ms->roughness, 0.0f, 1.0f); ms->metallic = sp_clamp(ms->metallic, 0, 1);
    ms->transmission = sp_clamp(ms->transmission, 0, 1);
    ms->N = v3norm(ms->N);
    if (ms->anisotropy != 0) { m34 ow = m34_inverse(&sc->objects[hit->obj].to_object); ms->aniso_dir = v3norm(m34_dir(&ow, ms->aniso_dir)); }   /* object -> world */
    float nv = v3dot(ms->N, hit->wo);
    if (nv < 0.02f) ms->N = v3norm(v3madd(ms->N, hit->wo, 0.02f - nv)); /* keep bumped normals visible */
}

v3 sp_shadow(const Scene *sc, v3 P, v3 Ng, v3 wi, float dist, RNG *rng) {
    float eps = 1e-5f * (1 + v3maxc(V3(fabsf(P.x), fabsf(P.y), fabsf(P.z))));
    v3 o = v3madd(P, Ng, v3dot(wi, Ng) > 0 ? eps : -eps);
    float tmax = dist < 1e29f ? dist - 2 * eps : SP_INF;
    v3 T = V3(1, 1, 1);
    if (g_simple_shadows) { tl_rays++; if (sp_occluded(sc, o, wi, tmax)) return V3(0, 0, 0); }
    else {
        Ray r = {o, wi, 0, tmax};
        for (int i = 0; i < 64; i++) {
            Hit h; if (!sp_trace(sc, &r, &h)) break;
            const Material *m = &sc->materials[h.mat];
            if (m->no_shadow) { r.tmin = h.t * (1 + 1e-5f) + 1e-7f; continue; }
            float pass = 0;
            if (m->k.transmission > 0 && m->k.metallic < 1) {
                /* straight-through approximation of refracted light (no caustics): Fresnel loss per interface */
                float c = fabsf(v3dot(wi, h.Ng)), f0 = sp_sqr((m->k.ior - 1) / (m->k.ior + 1));
                float F = f0 + (1 - f0) * powf(1 - c, 5);
                if (m->k.thin_film > 0) F *= 0.35f;   /* anti-reflection coated glass loses ~1.4 % per surface, not 4 % */
                pass = m->k.transmission * (1 - m->k.metallic) * (1 - F);
            }
            if (m->k.opacity < 1) pass = fmaxf(pass, 1 - m->k.opacity);
            if (pass <= 0) return V3(0, 0, 0);
            T = v3scale(T, pass);
            if (v3maxc(T) < 1e-3f) return V3(0, 0, 0);
            r.tmin = h.t * (1 + 1e-5f) + 1e-7f;
        }
    }
    if (sc->nvolumes) T = v3mul(T, sp_volume_transmittance(sc, o, wi, tmax, rng));
    return T;
}

static inline float mis(float a, float b) { float a2 = a * a, b2 = b * b; return a2 / (a2 + b2 + 1e-30f); }

typedef struct { v3 albedo, normal; float depth, alpha, back; int objid; int catcher; float cnum, cden; v3 cbg; } FirstHit;

static v3 radiance(const Scene *sc, Ray ray, RNG *rng, FirstHit *fh, float sx, float sy, float pix_angle) {
    const RenderSettings *rs = &sc->rs;
    v3 L = V3(0, 0, 0), T = V3(1, 1, 1), sigma = V3(0, 0, 0);
    float bsdf_pdf = 0; int specular = 1, depth = 0, tdepth = 0, passes = 0, first = 1;
    float fp_base = 0, fp_spread = pix_angle;   /* texture-filter footprint carried along the path */
    fh->alpha = 1; fh->objid = -1; fh->depth = 0; fh->albedo = V3(0, 0, 0); fh->normal = V3(0, 0, 0); fh->back = 0; fh->catcher = 0; fh->cnum = fh->cden = 0; fh->cbg = V3(0, 0, 0);
    for (;;) {
        Hit hit; int found = sp_trace(sc, &ray, &hit);
        float tmax = found ? hit.t : SP_INF;
        v3 Le; float lpdf, lt;
        int li = sc->nlights ? sp_lights_intersect(sc, ray.o, ray.d, tmax, first, &Le, &lpdf, &lt) : -1;
        if (li >= 0) { found = 0; tmax = lt; }
        if (sc->nvolumes) { v3 Ls, Tr; float vt0 = ray.tmin > 1e-4f ? ray.tmin : 0;   /* after a pass-through hit only the remaining part of the segment */
            sp_volume_segment(sc, vt0 > 0 ? v3madd(ray.o, ray.d, vt0) : ray.o, ray.d, tmax < 1e29f ? tmax - vt0 : SP_INF, rng, &Ls, &Tr); v3 c = v3mul(T, Ls);
            if (!first && rs->clamp_indirect > 0) { float l = v3lum(c); if (l > rs->clamp_indirect) c = v3scale(c, rs->clamp_indirect / l); }
            L = v3add(L, c); T = v3mul(T, Tr); }
        if (v3maxc(sigma) > 0 && tmax < 1e29f) T = v3mul(T, v3exp(v3scale(sigma, -tmax)));
        if (li >= 0) {
            float w = specular ? 1 : mis(bsdf_pdf, lpdf);
            v3 c = v3scale(v3mul(T, Le), w);
            if (!first && !specular && rs->clamp_indirect > 0) { float l = v3lum(c); if (l > rs->clamp_indirect * 4) c = v3scale(c, rs->clamp_indirect * 4 / l); }
            L = v3add(L, c);
            if (first) { fh->albedo = V3(1, 1, 1); fh->depth = 0; }
            break;
        }
        if (!found) {
            if (first) { float a; v3 bg = sp_env_background(sc, ray.d, sx, sy, &a); L = v3add(L, v3mul(T, bg)); fh->alpha = a; fh->albedo = bg; }
            else {
                float w = specular ? 1 : mis(bsdf_pdf, sp_env_pdf(sc, ray.d));
                v3 c = v3scale(v3mul(T, sp_env_eval(sc, ray.d)), w);
                if (rs->clamp_indirect > 0 && !specular) { float l = v3lum(c); if (l > rs->clamp_indirect * 4) c = v3scale(c, rs->clamp_indirect * 4 / l); }
                L = v3add(L, c);
            }
            break;
        }
        hit.depth = depth + tdepth;
        if (first) hit.footprint = sc->cam.ortho ? sc->cam.ortho_height / rs->height : hit.t * pix_angle;
        else hit.footprint = fp_base + hit.t * fp_spread;
        const Material *mat = &sc->materials[hit.mat];
        if (first && mat->camera_invisible) { ray.tmin = hit.t * (1 + 1e-5f) + 1e-7f; if (++passes > 64) break; continue; }
        MatSample ms; sp_shade(sc, &hit, &ms, rng);
        if (ms.opacity < 1 && rnd(rng) > ms.opacity) { ray.tmin = hit.t * (1 + 1e-5f) + 1e-7f; if (++passes > 64) break; continue; }
        if (first) {
            fh->albedo = ms.transmission > 0.5f ? V3(1, 1, 1) : v3lerp(ms.base, V3(1, 1, 1), ms.metallic * 0.5f);
            fh->normal = ms.N; fh->depth = v3dot(v3sub(hit.P, sc->cam.pos), sc->cam.fwd); fh->objid = hit.obj; fh->back = hit.front ? 0 : 1;
        }
        if (first && mat->shadow_catcher) {
            /* Shadow catcher: the surface shows the background, darkened by the ratio of shadowed to unshadowed direct
               light. Numerator/denominator are accumulated per pixel by the worker (ratio of means). */
            float a; fh->cbg = sp_env_background(sc, ray.d, sx, sy, &a); fh->catcher = 1; fh->objid = -1; fh->depth = 0; fh->albedo = fh->cbg;
            MatSample d = ms; d.base = V3(1, 1, 1); d.metallic = 0; d.specular = 0; d.clearcoat = 0; d.sheen = 0; d.transmission = 0; d.subsurface = 0; d.roughness = 1;
            for (int k = 0; k < 4; k++) {
                LightSample ls; float bpdf;
                if (!sp_light_sample(sc, hit.P, rng, &ls)) continue;
                v3 f = sp_bsdf_eval(&d, &hit, ls.wi, &bpdf);
                float wgt = v3lum(v3mul(f, ls.L)) / ls.pdf;
                if (!(wgt > 0)) continue;
                v3 Tr = sp_shadow(sc, hit.P, hit.Ng, ls.wi, ls.dist, rng);
                fh->cden += wgt; fh->cnum += wgt * v3lum(Tr);
            }
            return V3(0, 0, 0);
        }
        if (v3maxc(ms.emission) > 0) L = v3add(L, v3mul(T, ms.emission));
        /* subsurface: move the diffuse event to an exit point */
        if (ms.subsurface > 0 && ms.transmission < 1) {
            float frac = ms.subsurface * (1 - ms.metallic) * (1 - ms.transmission);
            float pd = sp_clamp(0.6f * frac, 0.0f, 0.6f);   /* keep enough samples for the specular lobe of marble/skin */
            if (rnd(rng) < pd) {
                Hit h2 = hit; v3 w;
                if (sp_sss_sample(sc, &h2, &ms, rng, &w)) {
                    if (v3maxc(w) <= 0) break;   /* probe found no exit: unbiased zero */
                    hit = h2; hit.wo = hit.Ns; hit.front = 1;
                    T = v3scale(v3mul(T, w), frac / pd);
                    MatSample d = ms; d.base = V3(1, 1, 1); d.metallic = 0; d.specular = 0; d.clearcoat = 0; d.sheen = 0; d.transmission = 0;
                    d.subsurface = 0; d.roughness = 1; d.N = hit.Ns; d.emission = V3(0, 0, 0); ms = d;
                } else ms.subsurface = 0;
            } else T = v3scale(T, 1.0f / (1 - pd));
        }
        /* next-event estimation */
        LightSample ls;
        if (sp_light_sample(sc, hit.P, rng, &ls)) {
            float bpdf; v3 f = sp_bsdf_eval(&ms, &hit, ls.wi, &bpdf);
            if (v3maxc(f) > 0) {
                v3 Tr = sp_shadow(sc, hit.P, hit.Ng, ls.wi, ls.dist, rng);
                if (v3maxc(Tr) > 0) {
                    float w = ls.delta ? 1 : mis(ls.pdf, bpdf);
                    v3 c = v3scale(v3mul(v3mul(T, f), v3mul(ls.L, Tr)), w / ls.pdf);
                    if (!first && rs->clamp_indirect > 0) { float l = v3lum(c); if (l > rs->clamp_indirect) c = v3scale(c, rs->clamp_indirect / l); }
                    L = v3add(L, c);
                }
            }
        }
        BsdfSample bs;
        if (!sp_bsdf_sample(&ms, &hit, rng, &bs)) break;
        T = v3mul(T, bs.weight);
        bsdf_pdf = bs.pdf; specular = (bs.flags & SP_LOBE_SPECULAR) != 0;
        fp_base = hit.footprint; fp_spread = specular ? fp_spread : fmaxf(fp_spread, 0.02f + 0.3f * ms.roughness);   /* wider after blurry bounces */
        if (bs.flags & SP_LOBE_TRANSMIT) { tdepth++; sigma = (v3dot(bs.wi, hit.Ng) < 0 && !mat->thin) ? ms.absorption : V3(0, 0, 0); }
        else depth++;
        if (depth > rs->max_depth || tdepth > rs->transmission_depth) break;
        if (depth > 3 || tdepth > 24) { float q = fminf(0.95f, v3maxc(T)); if (rnd(rng) >= q) break; T = v3scale(T, 1 / q); }   /* roulette (not on short glass chains: lenses have ~20 interfaces) */
        if (!v3finite(T) || v3maxc(T) <= 0) break;
        float eps = 1e-5f * (1 + v3maxc(V3(fabsf(hit.P.x), fabsf(hit.P.y), fabsf(hit.P.z))));
        ray.o = v3madd(hit.P, hit.Ng, v3dot(bs.wi, hit.Ng) > 0 ? eps : -eps);
        ray.d = bs.wi; ray.tmin = 0; ray.tmax = SP_INF;
        first = 0;
    }
    return L;
}

static void camera_ray(const Scene *sc, float sx, float sy, RNG *rng, Ray *r) {
    const Camera *c = &sc->cam;
    float aspect = (float)sc->rs.width / sc->rs.height;
    float x = (2 * sx - 1) * aspect + c->shift_x, y = (1 - 2 * sy) + c->shift_y;
    r->tmin = c->clip_near; r->tmax = SP_INF;
    if (c->ortho) {
        float hh = c->ortho_height * 0.5f;
        r->o = v3add(c->pos, v3add(v3scale(c->right, x * hh), v3scale(c->up, y * hh))); r->d = c->fwd; return;
    }
    v3 d = v3norm(v3add(c->fwd, v3add(v3scale(c->right, x * c->tan_half_fov), v3scale(c->up, y * c->tan_half_fov))));
    r->o = c->pos; r->d = d;
    if (c->lens_radius > 0) {
        float lx, ly;
        if (c->blades >= 3) { /* uniform point in a regular polygon */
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

void sp_film_alloc(Film *f, int w, int h) {
    memset(f, 0, sizeof *f); f->w = w; f->h = h; size_t n = (size_t)w * h;
    f->beauty = calloc(n * 3, sizeof(float)); f->alpha = calloc(n, sizeof(float)); f->albedo = calloc(n * 3, sizeof(float));
    f->normal = calloc(n * 3, sizeof(float)); f->depth = calloc(n, sizeof(float)); f->variance = calloc(n, sizeof(float));
    f->objid = malloc(n * sizeof(int)); f->nsamples = calloc(n, sizeof(float)); f->backface = calloc(n, sizeof(float));
    for (size_t i = 0; i < n; i++) f->objid[i] = -1;
}

/* Per-pixel accumulator kept across progressive passes. */
typedef struct { float sr, sg, sb, sl, sl2, sa, sd, cnum, cden, sback; v3 salb, snrm, cbg; int n, nd, nc, obj; RNG rng; unsigned char done; } Pix;
typedef struct { Scene *sc; Film *film; Pix *pix; atomic_int next_row; double t0; uint64_t rays; atomic_int stop; int pass, pass_spp; } Job;

static void *worker(void *arg) {
    Job *job = arg; Scene *sc = job->sc; Film *film = job->film; const RenderSettings *rs = &sc->rs;
    int w = film->w, h = film->h;
    float pix_angle = 2 * sc->cam.tan_half_fov / h;
    tl_rays = 0;
    for (;;) {
        int y = atomic_fetch_add(&job->next_row, 1);
        if (y >= h) break;
        /* the first pass (1 sample everywhere) always completes; later passes stop at the time limit */
        if (job->pass > 0 && rs->time_limit > 0 && (atomic_load(&job->stop) || sp_now() - job->t0 > rs->time_limit)) { atomic_store(&job->stop, 1); break; }
        for (int x = 0; x < w; x++) {
            Pix *p = &job->pix[(size_t)y * w + x];
            if (p->done) continue;
            for (int s = 0; s < job->pass_spp && p->n + 0 < rs->spp; s++) {
                if (job->pass > 0 && rs->time_limit > 0 && (s & 7) == 7 && sp_now() - job->t0 > rs->time_limit) { atomic_store(&job->stop, 1); break; }
                /* tent pixel filter (radius 0.75 px) by importance sampling the jitter */
                float u1 = rnd(&p->rng), u2 = rnd(&p->rng);
                float jx = 0.5f + 0.75f * (u1 < 0.5f ? sqrtf(2 * u1) - 1 : 1 - sqrtf(2 - 2 * u1));
                float jy = 0.5f + 0.75f * (u2 < 0.5f ? sqrtf(2 * u2) - 1 : 1 - sqrtf(2 - 2 * u2));
                if (rs->spp == 1) jx = jy = 0.5f;
                float sx = (x + jx) / w, sy = (y + jy) / h;
                Ray ray; camera_ray(sc, sx, sy, &p->rng, &ray);
                FirstHit fh; v3 L = radiance(sc, ray, &p->rng, &fh, sx, sy, pix_angle);
                if (!v3finite(L)) { p->nc += 0; p->n++; p->sa += 0; continue; }   /* count it so a NaN-only pixel still terminates */
                if (fh.catcher) { p->nc++; p->cnum += fh.cnum; p->cden += fh.cden; p->cbg = v3add(p->cbg, fh.cbg); fh.alpha = 0; }
                float l = v3lum(L);
                if (fh.catcher) l = (sc->env.bg_mode == 3 ? 1.0f : v3lum(fh.cbg)) * (fh.cden > 0 ? fh.cnum / fh.cden : 1.0f);   /* for noise statistics */
                p->sr += L.x; p->sg += L.y; p->sb += L.z; p->sl += l; p->sl2 += l * l; p->sa += fh.alpha; p->n++;
                p->salb = v3add(p->salb, fh.albedo); p->snrm = v3add(p->snrm, fh.normal); p->sback += fh.back;
                if (fh.depth > 0) { p->sd += fh.depth; p->nd++; }   /* particles have depth but no object id */
                if (fh.objid >= 0 && (p->obj < 0 || p->n == 1)) p->obj = fh.objid;
                if (rs->adaptive > 0 && p->n >= rs->min_spp && (p->n & 1) == 0) {
                    double mean = (double)p->sl / p->n, var = ((double)p->sl2 / p->n - mean * mean) / (p->n - 1 > 0 ? p->n - 1 : 1);
                    if (sqrt(var > 0 ? var : 0) < rs->adaptive * (mean + 0.02)) { p->done = 1; break; }
                }
            }
            if (p->n >= rs->spp) p->done = 1;
        }
    }
    __atomic_fetch_add(&job->rays, tl_rays, __ATOMIC_RELAXED);
    return NULL;
}

static void resolve(const Scene *sc, Film *film, const Pix *pix) {
    size_t npx = (size_t)film->w * film->h;
    for (size_t i = 0; i < npx; i++) {
        const Pix *p = &pix[i];
        double sr = p->sr, sg = p->sg, sb = p->sb, sa = p->sa; int n = p->n;
        if (p->nc > 0) { /* resolve shadow-catcher samples: background * lit ratio (or black with alpha = shadow density) */
            float ratio = p->cden > 0 ? sp_clamp(p->cnum / p->cden, 0, 1) : 1;
            if (sc->env.bg_mode == 3) sa += p->nc * (1 - ratio);
            else { sr += p->cbg.x * ratio; sg += p->cbg.y * ratio; sb += p->cbg.z * ratio; sa += p->nc; }
        }
        if (n > 0) {
            float inv = 1.0f / n;
            film->beauty[3 * i] = (float)sr * inv; film->beauty[3 * i + 1] = (float)sg * inv; film->beauty[3 * i + 2] = (float)sb * inv;
            film->alpha[i] = (float)sa * inv;
            film->albedo[3 * i] = p->salb.x * inv; film->albedo[3 * i + 1] = p->salb.y * inv; film->albedo[3 * i + 2] = p->salb.z * inv;
            v3 nn = v3scale(p->snrm, inv);   /* plain mean: |n| < 1 on mixed pixels (edges, defocus) helps the denoisers */
            film->backface[i] = p->sback * inv;
            film->normal[3 * i] = nn.x; film->normal[3 * i + 1] = nn.y; film->normal[3 * i + 2] = nn.z;
            film->depth[i] = p->nd ? p->sd / p->nd : 0; film->objid[i] = p->obj;
            double mean = (double)p->sl / n; double var = n > 1 ? ((double)p->sl2 / n - mean * mean) / (n - 1) : 0;
            film->variance[i] = var > 0 ? (float)var : 0;
        }
        film->nsamples[i] = (float)n;
    }
}

void sp_render(Scene *sc, Film *film) {
    g_simple_shadows = !(sc->cam.has_clip_plane || sc->nparticles);
    for (int i = 0; i < sc->nmaterials; i++) { const Material *m = &sc->materials[i]; if (m->k.transmission > 0 || m->k.opacity < 1 || m->no_shadow) g_simple_shadows = 0; }
    int nt = sc->rs.threads > 0 ? sc->rs.threads : 2;
    if (nt > 64) nt = 64;
    const RenderSettings *rs = &sc->rs;
    size_t npx = (size_t)film->w * film->h;
    Pix *pix = calloc(npx, sizeof(Pix));
    if (!pix) { fprintf(stderr, "setpiece: out of memory for %dx%d accumulation buffers\n", film->w, film->h); return; }
    for (size_t i = 0; i < npx; i++) { rng_seed(&pix[i].rng, rs->seed * 0x9E3779B97F4A7C15ULL + i, i); pix[i].obj = -1; }
    Job job; job.sc = sc; job.film = film; job.pix = pix; atomic_init(&job.stop, 0); job.t0 = sp_now(); job.rays = 0;
    /* Without a time limit: one pass with the full budget (best cache behaviour). With a time limit: progressive passes
       over the whole frame (1, 1, 2, 4, 8, 8, ... samples) so the result is "the best image in N seconds", evenly noisy. */
    int taken = 0, pass = 0;
    while (taken < rs->spp && !atomic_load(&job.stop)) {
        int ps = rs->time_limit > 0 ? (pass < 2 ? 1 : (pass == 2 ? 2 : (pass == 3 ? 4 : 8))) : rs->spp;
        if (ps > rs->spp - taken) ps = rs->spp - taken;
        job.pass = pass; job.pass_spp = ps; atomic_store(&job.next_row, 0);
        pthread_t th[64];
        for (int i = 0; i < nt; i++) pthread_create(&th[i], NULL, worker, &job);
        for (int i = 0; i < nt; i++) pthread_join(th[i], NULL);
        taken += ps; pass++;
        if (rs->time_limit > 0 && sp_now() - job.t0 > rs->time_limit) break;
    }
    resolve(sc, film, pix);
    free(pix);
    sc->stat_rays = job.rays;
}
