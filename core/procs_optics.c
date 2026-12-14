/* procs_optics.c - procedural shader layers, optics family: glass + lens coatings, displays and sensors, emissive
 * surfaces, image/decal projection, measurement and debug overlays, special (iridescent / holographic / glitter) surfaces.
 *
 * Conventions shared by every layer in this file
 *   - positions are object space metres (hit->Po); "auto panel" layers (lcd_screen, oled, e_ink, sensor_cmos,
 *     emissive_panel, seven_segment) fit a rectangle to the hit object's bounding box: the thinnest box axis is the panel
 *     normal, "up" is +Z (or +Y for panels lying flat), u runs left->right as seen by a viewer facing the panel.
 *   - emission values are scene radiance: ~1 is as bright as a white card under a 100 W / 1 m softbox at 2 m, exposure 0.
 *   - patterns are anti-aliased with hit->footprint; micro structure (sub-pixels, Bayer cells, dust) fades out to its
 *     mean when it is smaller than a pixel, so the layers are safe at any camera distance.
 *   - thin-film coatings only set ms->thin_film (nm) / ms->thin_film_ior: the BSDF turns them into interference colour.
 * Everything is stateless and thread safe; randomness only comes from hashes of position or from the RNG passed in. */
#include "sp_procs.h"

#define PF(i) (pp[4 * (i)])
#define PV(i) V3(pp[4 * (i)], pp[4 * (i) + 1], pp[4 * (i) + 2])
#define NPAR(t) ((int)(sizeof(t) / sizeof((t)[0])))

/* ------------------------------------------------------------------ helpers */
static inline float sat(float x) { return sp_clamp(x, 0, 1); }
static inline float fract(float x) { return x - floorf(x); }
static inline v3 v3abs(v3 a) { return V3(fabsf(a.x), fabsf(a.y), fabsf(a.z)); }
static inline v3 over(v3 dst, v3 c, float a) { return v3lerp(dst, c, sat(a)); }
/* footprint in metres; secondary rays have none: use `fallback` (usually the feature size so the mean is shown) */
static inline float foot(const Hit *hit, float fallback) { return hit->footprint > 0 ? hit->footprint : fallback; }
static inline v3 obj_ng(const Scene *sc, const Hit *hit) { return v3norm(sp_world_dir_to_obj(sc, hit, hit->Ng)); }
static inline v3 spectrum(float h) {     /* smooth rainbow, h periodic in 0..1 */
    return V3(0.5f + 0.5f * cosf(6.2831853f * h), 0.5f + 0.5f * cosf(6.2831853f * (h - 0.3333f)), 0.5f + 0.5f * cosf(6.2831853f * (h - 0.6667f)));
}
/* reflectance of a single thin film (n_film, thickness nm) on a substrate, RGB, unpolarised near-normal approximation */
static v3 film_rgb(float d, float nf, float ns, float cosi) {
    static const float LAM[3][3] = {{580, 610, 650}, {520, 550, 575}, {440, 465, 490}};
    float sin2 = (1 - cosi * cosi) / (nf * nf), cosf_ = sqrtf(fmaxf(0.0f, 1 - sin2));
    float r01 = (1 - nf) / (1 + nf), r12 = (nf - ns) / (nf + ns), o[3];
    for (int c = 0; c < 3; c++) {
        float s = 0;
        for (int k = 0; k < 3; k++) { float cd = cosf(4 * SP_PI * nf * d * cosf_ / LAM[c][k]); s += (r01 * r01 + r12 * r12 + 2 * r01 * r12 * cd) / (1 + r01 * r01 * r12 * r12 + 2 * r01 * r12 * cd); }
        o[c] = s / 3;
    }
    return V3(o[0], o[1], o[2]);
}
/* black-body colour, linear sRGB, max channel = 1 (Kim/Krystek chromaticity fit; below 1667 K fades to deep red) */
static v3 blackbody_rgb(float T) {
    float t = sp_clamp(T, 1667, 25000), x, y, t2 = t * t, t3 = t2 * t;
    if (t <= 4000) x = -0.2661239e9f / t3 - 0.2343589e6f / t2 + 0.8776956e3f / t + 0.179910f;
    else x = -3.0258469e9f / t3 + 2.1070379e6f / t2 + 0.2226347e3f / t + 0.240390f;
    float x2 = x * x, x3 = x2 * x;
    if (t <= 2222) y = -1.1063814f * x3 - 1.34811020f * x2 + 2.18555832f * x - 0.20219683f;
    else if (t <= 4000) y = -0.9549476f * x3 - 1.37418593f * x2 + 2.09137015f * x - 0.16748867f;
    else y = 3.0817580f * x3 - 5.87338670f * x2 + 3.75112997f * x - 0.37001483f;
    float X = x / y, Z = (1 - x - y) / y;
    v3 c = V3(3.2406f * X - 1.5372f - 0.4986f * Z, -0.9689f * X + 1.8758f + 0.0415f * Z, 0.0557f * X - 0.2040f + 1.0570f * Z);
    c = v3max(c, V3(0, 0, 0)); c = v3scale(c, 1.0f / fmaxf(v3maxc(c), 1e-6f));
    if (T < 1667) { float k = sat((T - 600) / 1067.0f); c.y *= k; c.z *= k * k; }
    return c;
}
/* bilinear texture lookup, v up. wrap: 0 repeat, 1 clamp, 2 mirror. Returns magenta-free neutral grey when missing. */
static v3 tex_sample(const Scene *sc, int idx, float u, float v, int wrap) {
    if (idx < 0 || idx >= sc->ntextures || !sc->textures[idx].fpx || sc->textures[idx].w < 1 || sc->textures[idx].h < 1) return V3(0.5f, 0.5f, 0.5f);
    const Texture *t = &sc->textures[idx];
    if (wrap == 1) { u = sat(u); v = sat(v); }
    else if (wrap == 2) { u = fabsf(fract(u * 0.5f) * 2 - 1); v = fabsf(fract(v * 0.5f) * 2 - 1); }
    else { u = fract(u); v = fract(v); }
    float fx = u * t->w - 0.5f, fy = (1 - v) * t->h - 0.5f;
    int x0 = (int)floorf(fx), y0 = (int)floorf(fy); float ax = fx - x0, ay = fy - y0;
    int x1 = x0 + 1, y1 = y0 + 1;
    if (wrap == 0) { x0 = ((x0 % t->w) + t->w) % t->w; x1 = ((x1 % t->w) + t->w) % t->w; y0 = ((y0 % t->h) + t->h) % t->h; y1 = ((y1 % t->h) + t->h) % t->h; }
    else { x0 = x0 < 0 ? 0 : x0 >= t->w ? t->w - 1 : x0; x1 = x1 < 0 ? 0 : x1 >= t->w ? t->w - 1 : x1; y0 = y0 < 0 ? 0 : y0 >= t->h ? t->h - 1 : y0; y1 = y1 < 0 ? 0 : y1 >= t->h ? t->h - 1 : y1; }
    const float *a = t->fpx + 3 * ((size_t)y0 * t->w + x0), *b = t->fpx + 3 * ((size_t)y0 * t->w + x1), *c = t->fpx + 3 * ((size_t)y1 * t->w + x0), *d = t->fpx + 3 * ((size_t)y1 * t->w + x1);
    v3 top = v3lerp(V3(a[0], a[1], a[2]), V3(b[0], b[1], b[2]), ax), bot = v3lerp(V3(c[0], c[1], c[2]), V3(d[0], d[1], d[2]), ax);
    return v3lerp(top, bot, ay);
}
static int tex_ok(const Scene *sc, int idx) { return idx >= 0 && idx < sc->ntextures && sc->textures[idx].fpx; }

/* object-space bounding box of the hit object (world bbox corners mapped through to_object) */
static void obj_bounds(const Scene *sc, const Hit *hit, v3 *lo, v3 *hi) {
    if (hit->obj < 0 || hit->obj >= sc->nobjects) { *lo = v3sub(hit->Po, v3s(0.5f)); *hi = v3add(hit->Po, v3s(0.5f)); return; }
    const Object *o = &sc->objects[hit->obj];
    *lo = v3s(SP_INF); *hi = v3s(-SP_INF);
    for (int i = 0; i < 8; i++) {
        v3 q = m34_point(&o->to_object, V3(i & 1 ? o->bmax.x : o->bmin.x, i & 2 ? o->bmax.y : o->bmin.y, i & 4 ? o->bmax.z : o->bmin.z));
        *lo = v3min(*lo, q); *hi = v3max(*hi, q);
    }
}
/* auto panel: rectangle fitted to the object's bbox. u,v in 0..1 (v up), w,h metres, facing = |n . panel normal| */
typedef struct { v3 c, right, up, n; float w, h, u, v, facing; } Panel;
static void panel_fit(const Scene *sc, const Hit *hit, int rot, int flip, Panel *p) {
    v3 lo, hi; obj_bounds(sc, hit, &lo, &hi);
    v3 e = v3sub(hi, lo); p->c = v3scale(v3add(lo, hi), 0.5f);
    int ax = e.x < e.y ? (e.x < e.z ? 0 : 2) : (e.y < e.z ? 1 : 2);
    v3 ng = obj_ng(sc, hit);
    float nc = ax == 0 ? ng.x : ax == 1 ? ng.y : ng.z, sg = nc < 0 ? -1.0f : 1.0f;
    v3 n = ax == 0 ? V3(sg, 0, 0) : ax == 1 ? V3(0, sg, 0) : V3(0, 0, sg);
    v3 up = ax == 2 ? V3(0, 1, 0) : V3(0, 0, 1), right = v3cross(up, n);
    for (int i = 0; i < (rot & 3); i++) { v3 t = right; right = up; up = v3neg(t); }
    if (flip) right = v3neg(right);
    p->n = n; p->up = up; p->right = right; p->facing = fabsf(nc);
    p->w = fmaxf(v3dot(e, v3abs(right)), 1e-6f); p->h = fmaxf(v3dot(e, v3abs(up)), 1e-6f);
    v3 d = v3sub(hit->Po, p->c);
    p->u = v3dot(d, right) / p->w + 0.5f; p->v = v3dot(d, up) / p->h + 0.5f;
}
/* 2D shape helpers (coverage 0..1, aa = edge width in the same units) */
static inline float box2(float x, float y, float x0, float y0, float x1, float y1, float aa) {
    float d = fminf(fminf(x - x0, x1 - x), fminf(y - y0, y1 - y)); return sat(d / fmaxf(aa, 1e-7f) + 0.5f);
}
static inline float frame2(float x, float y, float x0, float y0, float x1, float y1, float t, float aa) {
    return sat(box2(x, y, x0, y0, x1, y1, aa) - box2(x, y, x0 + t, y0 + t, x1 - t, y1 - t, aa));
}
static inline float rbox2(float x, float y, float hx, float hy, float r, float aa) {   /* rounded box centred at 0 */
    float qx = fabsf(x) - hx + r, qy = fabsf(y) - hy + r;
    float d = sqrtf(sp_sqr(fmaxf(qx, 0.0f)) + sp_sqr(fmaxf(qy, 0.0f))) + fminf(fmaxf(qx, qy), 0.0f) - r;
    return sat(-d / fmaxf(aa, 1e-7f) + 0.5f);
}
/* 3x5 pixel font: digits, capitals and a few symbols. Generic UI text, no real product strings. */
static int glyph_bits(char ch) {
    switch (ch) {
    case '0': case 'O': return 0x7B6F; case '1': return 0x2C97; case '2': return 0x73E7; case '3': return 0x73CF; case '4': return 0x5BC9;
    case '5': case 'S': return 0x79CF; case '6': return 0x79EF; case '7': return 0x7249; case '8': return 0x7BEF; case '9': return 0x7BCF;
    case 'A': return 0x2BED; case 'B': return 0x6BAE; case 'C': return 0x7927; case 'D': return 0x6B6E; case 'E': return 0x79E7; case 'F': return 0x79E4;
    case 'G': return 0x796F; case 'H': return 0x5BED; case 'I': return 0x7497; case 'K': return 0x5BAD; case 'L': return 0x4927; case 'M': return 0x5FED;
    case 'N': return 0x7B6D; case 'P': return 0x7BE4; case 'R': return 0x6BAD; case 'T': return 0x7492; case 'U': return 0x5B6F; case 'V': return 0x5B6A;
    case 'W': return 0x5BFD; case 'X': return 0x5AAD; case 'Y': return 0x5A92; case 'Z': return 0x72A7;
    case '/': return 0x12A4; case '.': return 0x0002; case ':': return 0x0410; case '+': return 0x05D0; case '-': return 0x01C0;
    default: return 0;
    }
}
static float text2(float x, float y, float x0, float y0, float ch, const char *s) {   /* ch = character height */
    float cs = ch / 5, lx = (x - x0) / cs, ly = (y - y0) / cs;
    if (ly < 0 || ly >= 5 || lx < 0) return 0;
    int ci = (int)(lx / 4), col = (int)lx - ci * 4, n = (int)strlen(s);
    if (ci >= n || col >= 3) return 0;
    return (float)((glyph_bits(s[ci]) >> (14 - ((4 - (int)ly) * 3 + col))) & 1);
}
static void digits(char *buf, int n, uint32_t v) { for (int i = n - 1; i >= 0; i--) { buf[i] = (char)('0' + v % 10); v /= 10; } buf[n] = 0; }
static float noise_h(v3 p, void *ud) { float *s = ud; return sp_fbm(v3scale(p, s[0]), 3, 2.1f, 0.5f) * s[1]; }

/* ================================================================== A. glass */
static const SpParamDef P_COAT[] = {
    {"style", {1, 0, 0, 0}, 1, "0 single-layer MgF2 (purple-blue, ~1.5 % reflection), 1 modern multi-coat (dark: deep green / magenta / blue residuals below ~1 %, differs per surface), 2 vintage amber, 3 blue, 4 custom thickness"},
    {"strength", {1, 0, 0, 0}, 1, "0..1 fraction of the surface response that is coated (stochastic blend)"},
    {"thickness", {0, 0, 0, 0}, 1, "film thickness in nm; 0 = from style (style 4 needs it)"},
    {"variation", {0.03f, 0, 0, 0}, 1, "relative thickness variation across the surface (hue drift toward the rim)"},
    {"variation_scale", {35, 0, 0, 0}, 1, "variation features per metre"},
    {"film_ior", {0, 0, 0, 0}, 1, "refractive index of the coating; 0 = automatic (1.38 MgF2, or the ideal sqrt(glass ior) for the low-reflectance multi-coat style)"},
    {"per_surface", {1, 0, 0, 0}, 1, "style 1: 1 = alternate green / magenta / blue-violet between elements and faces like a real multi-coated lens"},
};
static void ev_lens_coating(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float strength = sat(PF(1));
    if (strength <= 0) return;
    if (strength < 1 && rnd(rng) > strength) return;
    int style = (int)PF(0);
    float nf = 1.38f, d = style == 0 ? 100 : style == 2 ? 78 : style == 3 ? 122 : 398;
    if (style == 1) {
        /* Multi-coat stand-in built from single films the BSDF can evaluate exactly: an ideal-index quarter-wave film
         * (n = sqrt(n_glass): ~0.3 % residual, purple-magenta / amber / blue by design wavelength) and, for the classic
         * deep-green surfaces, a stochastic 28 % share of a higher-order green film (about 1 % green overall). */
        int v = PF(6) > 0.5f ? (int)(sp_hash3i(hit->obj, hit->front, 7) & 3) : 0;
        float lam = v == 2 ? 550 : v == 3 ? 605 : 545;
        nf = sqrtf(sp_clamp(ms->ior, 1.2f, 3.0f)); d = lam / (4 * nf);
        if (v < 2 && rnd(rng) < 0.28f) { nf = 1.38f; d = v == 0 ? 398 : 388; }
    }
    if (PF(5) >= 1.0f) { float n2 = sp_clamp(PF(5), 1.05f, 3.0f); d *= nf / n2; nf = n2; }   /* keep the optical thickness (hue) */
    if (PF(2) > 0) d = PF(2);
    d *= 1 + PF(3) * sp_fbm(v3scale(hit->Po, PF(4)), 2, 2.0f, 0.5f);
    ms->thin_film = sp_clamp(d, 1, 2000); ms->thin_film_ior = nf;
}

static const SpParamDef P_FROST[] = {
    {"roughness", {0.38f, 0, 0, 0}, 1, "ground-glass roughness"},
    {"grain_scale", {6000, 0, 0, 0}, 1, "grain features per metre (6000 = fine ground glass, 800 = sand-blasted)"},
    {"bump", {0.25f, 0, 0, 0}, 1, "strength of the fine normal perturbation"},
    {"variation", {0.08f, 0, 0, 0}, 1, "roughness mottling"},
    {"side", {0, 0, 0, 0}, 1, "0 both faces, 1 only the outward faces (one-side-ground screen), 2 only inward faces"},
};
static void ev_frosted(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    int side = (int)PF(4);
    if ((side == 1 && !hit->front) || (side == 2 && hit->front)) return;
    float sc_ = fmaxf(PF(1), 1.0f), feat = 1.0f / sc_, fp = foot(hit, feat * 4);
    float vis = sat(feat / (fp * 2.5f));     /* grain resolvable? otherwise fold it into roughness */
    float n = sp_noise3(v3scale(hit->Po, sc_ * 0.07f));
    ms->roughness = sp_clamp(PF(0) * (1 + PF(3) * n) + (1 - vis) * PF(2) * 0.15f, 0.02f, 1);
    if (vis > 0.02f && PF(2) > 0) { float ud[2] = {sc_, feat * 0.35f}; ms->N = sp_bump(sc, hit, ms->N, noise_h, ud, fmaxf(fp, feat * 0.2f), PF(2) * vis); }
}

static const SpParamDef P_IMPERF[] = {
    {"dust", {0.3f, 0, 0, 0}, 1, "0..1 amount of sparse dust specks on outward faces"},
    {"dust_size", {0.00006f, 0, 0, 0}, 1, "speck radius in metres"},
    {"smudges", {0.3f, 0, 0, 0}, 1, "0..1 faint greasy patches (roughness only)"},
    {"smudge_scale", {45, 0, 0, 0}, 1, "smudge patches per metre"},
    {"wipe_marks", {0.25f, 0, 0, 0}, 1, "0..1 faint streaks left by a cleaning cloth"},
    {"bubbles", {0, 0, 0, 0}, 1, "0..1 rare tiny bubble / inclusion hints (bright pin-points)"},
    {"dust_color", {0.55f, 0.53f, 0.5f, 0}, 3, "colour of the dust"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
static void ev_glass_imperfections(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 p = v3add(hit->Po, v3s(PF(7) * 0.371f));
    float rough = 0;
    if (PF(2) > 0) { float n = sp_fbm(v3scale(p, PF(3)), 3, 2.0f, 0.55f); rough += PF(2) * 0.06f * sp_smoothstep(0.05f, 0.55f, n); }
    if (PF(4) > 0) {   /* streaks: noise stretched along gently curving lines */
        v3 q = sp_warp(p, 0.004f, 60);
        float s = sp_noise3(V3(q.x * 2500 + q.z * 1700, q.y * 2100 - q.x * 900, (q.x + q.z) * 18));
        float env = sp_smoothstep(-0.1f, 0.5f, sp_noise3(v3scale(p, 22)));
        rough += PF(4) * 0.03f * env * sp_smoothstep(0.15f, 0.7f, s);
    }
    ms->roughness = sp_clamp(ms->roughness + rough, 0, 1);
    if (!hit->front) return;
    float r = fmaxf(PF(1), 1e-6f);
    if (PF(0) > 0) {
        float cell = r * 9, f1, id; sp_voronoi(v3scale(p, 1 / cell), 1.0f, &f1, NULL, &id);
        float present = id < PF(0) * 0.22f, size = (0.35f + 0.65f * fract(id * 57.3f)) * r / cell;
        float fp = foot(hit, cell) / cell;
        float cov = present * sat((size - f1) / fmaxf(fp, 0.02f) + 0.5f) * fminf(1.0f, sp_sqr(size / fmaxf(fp, size)));
        if (cov > 0) { ms->transmission *= 1 - cov; ms->base = v3lerp(ms->base, PV(6), cov); ms->roughness = sp_mix(ms->roughness, 0.9f, cov); ms->thin_film *= 1 - cov; }
    }
    if (PF(5) > 0) {
        float cell = r * 60, f1, id; sp_voronoi(v3scale(v3add(p, V3(1.3f, 2.1f, 0.7f)), 1 / cell), 1.0f, &f1, NULL, &id);
        if (id < PF(5) * 0.08f) {
            float rr = (1.5f + 2 * fract(id * 91.7f)) * r / cell, ring = sat(1 - fabsf(f1 - rr) / (0.35f * rr));
            ms->roughness = sp_mix(ms->roughness, 0.6f, ring * 0.8f); ms->specular = sp_mix(ms->specular, 2.0f, ring);
        }
    }
}

/* ================================================================== B. displays and sensors */
static v3 ui_scene(float x, float y, float a) {   /* a stylised dusk landscape as "live view" content */
    float h1 = 0.42f + 0.10f * sp_noise3(V3(x * 2.3f, 1.7f, 0.3f)) + 0.035f * sp_noise3(V3(x * 9, 4.2f, 0.6f));
    float h2 = 0.26f + 0.07f * sp_noise3(V3(x * 3.1f + 5, 8.7f, 0.2f)) + 0.02f * sp_noise3(V3(x * 14, 2.2f, 0.9f));
    v3 c = v3lerp(V3(0.95f, 0.50f, 0.22f), V3(0.07f, 0.17f, 0.42f), sp_smoothstep(0.3f, 1.0f, y));
    float dx = x - a * 0.66f, dy = y - 0.50f, d2 = dx * dx + dy * dy;
    c = v3add(c, v3scale(V3(1.0f, 0.75f, 0.45f), 0.9f * expf(-d2 * 45) + 1.5f * expf(-d2 * 900)));
    if (y < h1) c = v3lerp(V3(0.035f, 0.05f, 0.09f), V3(0.45f, 0.26f, 0.16f), 0.45f * sat(y / h1) * expf(-d2 * 6));
    if (y < h2) c = V3(0.012f, 0.016f, 0.022f);
    return c;
}
static v3 ui_overlay(v3 c, float x, float y, float a, float aa, v3 accent, uint32_t seed) {   /* camera live-view UI */
    const v3 W = V3(0.92f, 0.92f, 0.92f);
    /* rule-of-thirds grid, bright-line frame corners, focus box */
    float g = fmaxf(1 - fabsf(fract(x / a * 3 + 0.5f) - 0.5f) * a / 3 / 0.0025f, 1 - fabsf(fract(y * 3 + 0.5f) - 0.5f) / 3 / 0.0025f);
    if (y > 0.12f && y < 0.9f) c = over(c, W, 0.16f * sat(g));
    float fx0 = 0.09f * a, fx1 = 0.91f * a, fy0 = 0.17f, fy1 = 0.85f, L = 0.075f, t = 0.006f;
    float corner = frame2(x, y, fx0, fy0, fx1, fy1, t, aa) * ((fminf(x - fx0, fx1 - x) < L) && (fminf(y - fy0, fy1 - y) < L));
    c = over(c, W, corner);
    c = over(c, accent, frame2(x, y, a * 0.5f - 0.05f, 0.45f, a * 0.5f + 0.05f, 0.55f, 0.005f, aa));
    /* electronic level */
    float lv = box2(x, y, a * 0.5f - 0.27f, 0.4975f, a * 0.5f - 0.075f, 0.5025f, aa) + box2(x, y, a * 0.5f + 0.075f, 0.4975f, a * 0.5f + 0.27f, 0.5025f, aa)
             + box2(x, y, a * 0.5f - 0.272f, 0.485f, a * 0.5f - 0.266f, 0.515f, aa) + box2(x, y, a * 0.5f + 0.266f, 0.485f, a * 0.5f + 0.272f, 0.515f, aa);
    c = over(c, V3(0.2f, 0.95f, 0.3f), lv);
    /* info bars */
    if (y > 0.905f || y < 0.105f) c = v3scale(c, 0.22f);
    char num[8];
    float tx = text2(x, y, 0.05f * a, 0.035f, 0.04f, "1/250") + text2(x, y, 0.05f * a + 0.25f, 0.035f, 0.04f, "F2.8") + text2(x, y, 0.05f * a + 0.46f, 0.035f, 0.04f, "ISO 400")
             + text2(x, y, 0.04f * a, 0.935f, 0.034f, "M") + text2(x, y, 0.04f * a + 0.09f, 0.935f, 0.034f, "RAW");
    digits(num, 4, 1000 + seed % 8999);
    tx += text2(x, y, a - 0.36f, 0.935f, 0.034f, num);
    c = over(c, W, tx);
    c = over(c, accent, text2(x, y, 0.05f * a + 0.78f, 0.035f, 0.04f, "+0.3"));
    /* battery */
    c = over(c, W, frame2(x, y, a - 0.17f, 0.93f, a - 0.07f, 0.975f, 0.006f, aa) + box2(x, y, a - 0.07f, 0.943f, a - 0.062f, 0.962f, aa));
    c = over(c, W, box2(x, y, a - 0.16f, 0.94f, a - 0.105f, 0.965f, aa));
    /* histogram */
    float hx0 = a - 0.33f, hx1 = a - 0.05f, hy0 = 0.15f, hy1 = 0.33f;
    if (x > hx0 && x < hx1 && y > hy0 && y < hy1) {
        float tt = (x - hx0) / (hx1 - hx0); int b = (int)(tt * 48);
        float hh = 0.85f * expf(-sp_sqr(tt - 0.28f) * 14) + 0.5f * expf(-sp_sqr(tt - 0.74f) * 55) + 0.12f * sp_hash3f(b, 3, (int)(seed & 255));
        c = v3scale(c, 0.3f);
        if ((y - hy0) / (hy1 - hy0) < hh) c = V3(0.8f, 0.8f, 0.8f);
        c = over(c, W, frame2(x, y, hx0, hy0, hx1, hy1, 0.003f, aa) * 0.6f);
    }
    return c;
}
static v3 ui_page(float x, float y, float a, uint32_t seed) {   /* e-paper page: heading + paragraphs of word blocks; returns ink 0..1 in .x */
    float ink = 0, m = 0.08f;
    if (x < m || x > a - m || y < m || y > 1 - m) return V3(0, 0, 0);
    float line_h = 0.036f, ly = (1 - m - y) / line_h; int li = (int)ly; float fy = ly - li;
    if (li == 0 || li == 1) return V3((x < a * 0.6f && ly > 0.2f && ly < 1.3f && fract(x * 23) > 0.12f) ? 0.95f : 0.0f, 0, 0);   /* heading */
    if (li % 9 == 2 || fy < 0.32f) return V3(0, 0, 0);
    float wx = (x - m) / 0.021f; int wi = (int)wx;   /* words: runs of 2-7 cells then a gap */
    uint32_t h = sp_hash3i(wi / 5, li, (int)(seed & 1023));
    int len = 2 + (int)(h % 4), pos = wi % 5;
    float end = (li % 9 == 1) ? 0.55f : 1.0f;
    if (pos < len && x < m + (a - 2 * m) * end && fract(wx) > 0.1f) ink = 0.92f;
    return V3(ink, 0, 0);
}
static const SpParamDef P_LCD[] = {
    {"on", {1, 0, 0, 0}, 1, "1 = display lit, 0 = off (dark glossy panel with faint polariser sheen)"},
    {"brightness", {2.5f, 0, 0, 0}, 1, "emitted radiance of full white (1 ~ a white card under the key light)"},
    {"content", {0, 0, 0, 0}, 1, "0 procedural live-view scene, 1 image texture, 2 solid `color`, 3 colour bars, 4 text page"},
    {"texture", {-1, 0, 0, 0}, 1, "index into the scene `textures` list for content 1"},
    {"color", {0.95f, 0.6f, 0.1f, 0}, 3, "UI accent colour (focus box, exposure readout) or the solid colour for content 2"},
    {"ui", {1, 0, 0, 0}, 1, "1 = draw the procedural camera UI overlay (frame lines, level, histogram, readouts)"},
    {"pixel_pitch", {0.000085f, 0, 0, 0}, 1, "pixel size in metres; the RGB sub-pixel structure only shows in macro shots"},
    {"rotate", {0, 0, 0, 0}, 1, "quarter turns of the picture (0..3) if the auto orientation is wrong"},
    {"flip", {0, 0, 0, 0}, 1, "1 = mirror horizontally"},
    {"margin", {0.02f, 0, 0, 0}, 1, "inactive black border as a fraction of the panel height"},
    {"black_level", {0.004f, 0, 0, 0}, 1, "backlight bleed of black pixels as a fraction of white (0 for OLED)"},
    {"off_sheen", {1, 0, 0, 0}, 1, "0..1 strength of the purple-green polariser / AR sheen on the dark panel"},
    {"view_falloff", {0.5f, 0, 0, 0}, 1, "0..1 dimming at grazing view angles (TN/IPS panels lose brightness off-axis)"},
    {"seed", {0, 0, 0, 0}, 1, "varies readout numbers and histogram"},
};
/* kind: 0 lcd (RGB stripes, backlight bleed), 1 oled (diamond sub-pixels, true black), 2 e-ink (reflective, no emission) */
static void display_eval(const Scene *sc, const float *pp, const Hit *hit, MatSample *ms, int kind) {
    Panel p; panel_fit(sc, hit, (int)PF(7), PF(8) > 0.5f, &p);
    ms->transmission = 0; ms->metallic = 0;
    if (kind == 2) { ms->roughness = 0.75f; ms->specular = 0.5f; } else { ms->roughness = fminf(ms->roughness, 0.08f); ms->ior = 1.5f; }
    if (p.facing < 0.7f) { ms->base = V3(0.01f, 0.01f, 0.011f); return; }
    float a = p.w / p.h, x = p.u * a, y = p.v, mg = sp_clamp(PF(9), 0, 0.4f);
    float pitch = fmaxf(PF(6), 1e-6f), fp = foot(hit, pitch * 4), aa = fmaxf(fp / p.h, pitch / p.h * 0.5f);
    float inside = box2(x, y, mg, mg, a - mg, 1 - mg, aa);
    uint32_t seed = (uint32_t)fabsf(PF(13)) * 7919u + 12345u;
    int content = (int)PF(2), on = PF(0) > 0.5f || kind == 2;
    /* snap content to the pixel grid when pixels are resolvable so macro shots show real pixels */
    float xa = (x - mg) / (1 - 2 * mg), ya = (y - mg) / (1 - 2 * mg), aa2 = a - 2 * mg; aa2 /= (1 - 2 * mg);
    float ppx = pitch / (p.h * (1 - 2 * mg));
    if (fp < pitch * 0.6f) { xa = (floorf(xa / ppx) + 0.5f) * ppx; ya = (floorf(ya / ppx) + 0.5f) * ppx; }
    v3 c = V3(0, 0, 0);
    if (on) {
        if (kind == 2) { float ink = content == 1 ? 1 - v3lum(tex_sample(sc, (int)PF(3), xa / aa2, ya, 1)) : ui_page(xa, ya, aa2, seed).x; c = v3s(1 - ink); }
        else {
            if (content == 1) c = tex_sample(sc, (int)PF(3), xa / aa2, ya, 1);
            else if (content == 2) c = PV(4);
            else if (content == 3) { static const float B[7][3] = {{.75f, .75f, .75f}, {.75f, .75f, 0}, {0, .75f, .75f}, {0, .75f, 0}, {.75f, 0, .75f}, {.75f, 0, 0}, {0, 0, .75f}}; int i = (int)(sat(xa / aa2) * 6.999f); c = ya > 0.25f ? V3(B[i][0], B[i][1], B[i][2]) : v3s(sat(xa / aa2)); }
            else if (content == 4) c = v3s(0.9f * (1 - ui_page(xa, ya, aa2, seed).x));
            else c = ui_scene(xa, ya, aa2);
            if (PF(5) > 0.5f) c = ui_overlay(c, xa, ya, aa2, fmaxf(aa, ppx * 0.5f), PV(4), seed);
        }
    }
    if (kind == 2) {   /* reflective paper-like display */
        v3 paper = V3(0.62f, 0.63f, 0.60f), ink = V3(0.035f, 0.035f, 0.04f);
        float grain = 1 + 0.04f * sp_noise3(v3scale(hit->Po, 9000));
        ms->base = v3lerp(V3(0.02f, 0.02f, 0.02f), v3scale(v3lerp(ink, paper, sat(c.x)), grain), inside);
        return;
    }
    float bl = kind == 1 ? 0 : sp_clamp(PF(10), 0, 1);
    c = v3add(v3scale(c, 1 - bl), v3s(on ? bl : 0));
    /* sub-pixel structure */
    float vis = sat((pitch * 0.45f - fp) / (pitch * 0.25f));
    if (vis > 0 && on) {
        float px = fract((x - mg) * p.h / pitch), py = fract((y - mg) * p.h / pitch);
        v3 m;
        if (kind == 0) { int s = (int)(px * 3); float gx = fabsf(fract(px * 3) - 0.5f) < 0.36f, gy = py > 0.1f && py < 0.9f; m = v3scale(V3(s == 0, s == 1, s == 2), 3.6f * gx * gy); }
        else { float dr = hypotf(px - 0.25f, py - 0.25f), dg = fminf(hypotf(px - 0.75f, py - 0.25f), hypotf(px - 0.25f, py - 0.75f)), db = hypotf(px - 0.75f, py - 0.75f);
               m = V3(dr < 0.17f ? 11.0f : 0, dg < 0.12f ? 11.0f : 0, db < 0.2f ? 8.0f : 0); }
        c = v3lerp(c, v3mul(c, m), vis);
    }
    float nv = fabsf(v3dot(ms->N, hit->wo)), fall = sp_mix(1.0f, 0.25f + 0.75f * nv, sat(PF(12)));
    ms->emission = v3scale(c, fmaxf(PF(1), 0.0f) * inside * fall);
    ms->base = v3lerp(V3(0.004f, 0.004f, 0.005f), V3(0.012f, 0.012f, 0.014f), inside);
    float sheen = sat(PF(11));
    if (sheen > 0 && kind != 2) { ms->thin_film = sp_mix(0.0f, 118 + 6 * sp_noise3(v3scale(hit->Po, 25)), sheen > 0 ? 1.0f : 0.0f); ms->thin_film_ior = 1.38f; ms->specular = sp_mix(1.0f, 0.7f, sheen); }
}
static void ev_lcd(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) { display_eval(sc, pp, hit, ms, 0); }
static void ev_oled(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) { display_eval(sc, pp, hit, ms, 1); }
static void ev_eink(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) { display_eval(sc, pp, hit, ms, 2); }

static const SpParamDef P_SENSOR[] = {
    {"active_margin", {0.12f, 0, 0, 0}, 1, "border around the photosensitive area as a fraction of the die height"},
    {"shimmer", {0.8f, 0, 0, 0}, 1, "0..1 strength of the blue-green / magenta microlens + Bayer iridescence"},
    {"film", {255, 0, 0, 0}, 1, "equivalent thin-film thickness in nm that sets the dominant hue (255 blue-green, 220 violet, 340 magenta, 290 green-gold)"},
    {"pixel_pitch", {0.000006f, 0, 0, 0}, 1, "photosite pitch in metres (Bayer cells visible only in extreme macro)"},
    {"bond_pads", {1, 0, 0, 0}, 1, "1 = gold bond pads / wires hint along the two short edges of the border"},
    {"pad_pitch", {0.0007f, 0, 0, 0}, 1, "bond pad spacing in metres"},
    {"rotate", {0, 0, 0, 0}, 1, "quarter turns of the layout (0..3)"},
    {"border_color", {0.045f, 0.05f, 0.06f, 0}, 3, "colour of the inactive silicon border"},
};
static void ev_sensor(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    Panel p; panel_fit(sc, hit, (int)PF(6), 0, &p);
    ms->transmission = 0;
    if (p.facing < 0.7f) { ms->base = V3(0.02f, 0.02f, 0.022f); ms->roughness = 0.5f; ms->metallic = 0; return; }
    float X = (p.u - 0.5f) * p.w, Y = (p.v - 0.5f) * p.h, mg = sp_clamp(PF(0), 0, 0.45f) * p.h, fp = foot(hit, 1e-4f);
    float in = box2(X, Y, -p.w * 0.5f + mg, -p.h * 0.5f + mg, p.w * 0.5f - mg, p.h * 0.5f - mg, fp);
    /* inactive border */
    v3 bc = PV(7); float bm = 0.7f, br = 0.28f;
    if (PF(4) > 0.5f) {
        float pitch = fmaxf(PF(5), 1e-5f), ex = p.w * 0.5f - fabsf(X), band0 = mg * 0.22f, band1 = mg * 0.62f;
        float pad = sat(fminf(ex - band0, band1 - ex) / fp + 0.5f) * sat((0.28f - fabsf(fract(Y / pitch) - 0.5f)) * pitch / fp + 0.5f) * fminf(1.0f, 0.56f * pitch / fmaxf(fp, 0.56f * pitch) + 0.5f);
        float wire = (ex < band0 + (band1 - band0) * 0.5f) * (fabsf(fract(Y / pitch) - 0.5f) < 0.07f + fp / pitch) * (fabsf(Y) < p.h * 0.5f - mg * 0.5f);
        pad = fmaxf(pad * (fabsf(Y) < p.h * 0.5f - mg * 0.5f), wire * 0.9f);
        bc = v3lerp(bc, V3(1.0f, 0.74f, 0.32f), pad); bm = sp_mix(bm, 1.0f, pad); br = sp_mix(br, 0.22f, pad);
    }
    /* active area: dark, mirror-like, hue from an equivalent film + grating colours along the two pixel axes */
    v3 wo_o = v3norm(sp_world_dir_to_obj(sc, hit, hit->wo));
    float cu = v3dot(wo_o, p.right), cv = v3dot(wo_o, p.up), nv = fabsf(v3dot(wo_o, p.n));
    v3 film = film_rgb(fmaxf(PF(2), 1.0f), 1.9f, 3.9f, nv);
    film = v3scale(film, 0.42f / fmaxf(v3maxc(film), 1e-4f)); film = v3mul(film, v3scale(film, 2.2f));   /* deepen: dark, saturated */
    v3 grat = v3scale(v3add(spectrum(fabsf(cu) * 2.6f + 0.55f), spectrum(fabsf(cv) * 2.6f + 0.55f)), 0.5f);
    float sh = sat(PF(1));
    v3 ac = v3lerp(V3(0.03f, 0.055f, 0.07f), v3add(v3scale(film, 0.75f), v3scale(grat, 0.22f * (1 - nv * nv) + 0.03f)), sh);
    float pitch = fmaxf(PF(3), 1e-7f), vis = sat((pitch * 0.45f - fp) / (pitch * 0.25f));
    if (vis > 0) {   /* Bayer RGGB cells with microlens domes */
        float fx = X / pitch, fy = Y / pitch; int ix = (int)floorf(fx) & 1, iy = (int)floorf(fy) & 1;
        v3 bay = ix == iy ? V3(0.1f, 0.55f, 0.15f) : (ix ? V3(0.6f, 0.08f, 0.08f) : V3(0.08f, 0.12f, 0.65f));
        float dome = 1 - 2 * hypotf(fract(fx) - 0.5f, fract(fy) - 0.5f);
        ac = v3lerp(ac, v3scale(bay, 0.25f + 0.75f * sat(dome * 1.6f)), vis * 0.85f);
    }
    ms->base = v3lerp(bc, ac, in); ms->metallic = sp_mix(bm, 0.9f, in); ms->roughness = sp_mix(br, 0.14f, in);
    ms->thin_film = 0;   /* the hue is computed here (film + grating), so it does not depend on the BSDF film model */
}

static const SpParamDef P_LED[] = {
    {"color", {1, 0.05f, 0.03f, 0}, 3, "emission colour"},
    {"intensity", {8, 0, 0, 0}, 1, "radiance at the hot spot"},
    {"on", {1, 0, 0, 0}, 1, "1 lit, 0 off (tinted dark lens)"},
    {"hotspot", {0.6f, 0, 0, 0}, 1, "0 = uniform glow, 1 = bright whitish core where the surface faces the viewer (die seen through the lens)"},
    {"diffuse", {0.3f, 0, 0, 0}, 1, "0 water-clear lens, 1 milky diffused lens (uniform glow)"},
};
static void ev_led(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 col = PV(0); float nv = sat(v3dot(ms->N, hit->wo)), dif = sat(PF(4));
    ms->base = v3lerp(v3scale(col, 0.25f), v3add(v3scale(col, 0.5f), v3s(0.15f)), dif);
    ms->roughness = sp_mix(0.08f, 0.45f, dif);
    if (PF(2) < 0.5f) { ms->base = v3scale(ms->base, 0.35f); return; }
    float core = powf(nv, sp_mix(1.0f, 10.0f, sat(PF(3)) * (1 - dif))), hot = sat(PF(3)) * (1 - 0.6f * dif);
    v3 c = v3lerp(col, v3lerp(col, V3(1, 1, 1), 0.65f * core), hot);
    ms->emission = v3scale(c, fmaxf(PF(1), 0.0f) * sp_mix(1.0f, 0.12f + 0.88f * core, hot));
}

static float seg_d(float x, float y, float x0, float y0, float x1, float y1) {   /* distance to a segment */
    float dx = x1 - x0, dy = y1 - y0, t = sat(((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy)); return hypotf(x - x0 - t * dx, y - y0 - t * dy);
}
static const SpParamDef P_SEG[] = {
    {"value", {1234, 0, 0, 0}, 1, "non-negative integer to show"},
    {"digits", {4, 0, 0, 0}, 1, "number of digit positions (1..8), leading zeros blank unless `zeros`"},
    {"color", {1, 0.08f, 0.03f, 0}, 3, "segment colour"},
    {"intensity", {6, 0, 0, 0}, 1, "radiance of lit segments"},
    {"zeros", {0, 0, 0, 0}, 1, "1 = show leading zeros"},
    {"colon", {0, 0, 0, 0}, 1, "1 = lit colon in the middle (clock style)"},
    {"rotate", {0, 0, 0, 0}, 1, "quarter turns (0..3)"},
    {"ghost", {0.03f, 0, 0, 0}, 1, "visibility of unlit segments"},
};
static void ev_seven_segment(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    static const unsigned char SEG[10] = {0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F};   /* gfedcba */
    static const float S[7][4] = {{-0.33f, 0.9f, 0.33f, 0.9f}, {0.43f, 0.81f, 0.43f, 0.09f}, {0.43f, -0.09f, 0.43f, -0.81f}, {-0.33f, -0.9f, 0.33f, -0.9f}, {-0.43f, -0.09f, -0.43f, -0.81f}, {-0.43f, 0.81f, -0.43f, 0.09f}, {-0.33f, 0, 0.33f, 0}};
    Panel p; panel_fit(sc, hit, (int)PF(6), 0, &p);
    ms->base = V3(0.012f, 0.012f, 0.014f); ms->roughness = 0.25f; ms->metallic = 0; ms->transmission = 0;
    if (p.facing < 0.7f) return;
    int nd = (int)sp_clamp(PF(1), 1, 8); uint32_t val = (uint32_t)fmaxf(PF(0), 0.0f);
    float a = p.w / p.h, cw = a / nd, un = fminf(0.36f, cw * 0.8f), x = p.u * a, y = (p.v - 0.5f) / un;
    int di = (int)sp_clamp(x / cw, 0, nd - 1);
    float lx = (x - (di + 0.5f) * cw) / un - y * 0.08f;   /* slight italic slant */
    uint32_t div = 1; for (int i = 0; i < nd - 1 - di; i++) div *= 10;
    int digit = (int)((val / div) % 10), blank = PF(4) < 0.5f && val / div == 0 && di < nd - 1;
    float lit = 0, any = 0, aa = fmaxf(foot(hit, 0) / (p.h * un), 0.01f);
    for (int s = 0; s < 7; s++) {
        float d = seg_d(lx, y, S[s][0], S[s][1], S[s][2], S[s][3]), cov = sat((0.065f - d) / aa + 0.5f);
        any = fmaxf(any, cov); if (!blank && ((SEG[digit] >> s) & 1)) lit = fmaxf(lit, cov);
    }
    if (PF(5) > 0.5f && nd >= 2) { float cx = (x - a * 0.5f) / un; float d = fminf(hypotf(cx, y - 0.45f), hypotf(cx, y + 0.45f)); lit = fmaxf(lit, sat((0.09f - d) / aa + 0.5f)); }
    v3 col = PV(2);
    ms->emission = v3scale(col, fmaxf(PF(3), 0.0f) * lit);
    ms->base = v3add(ms->base, v3scale(col, sat(PF(7)) * any));
}

/* ================================================================== C. emissive */
static const SpParamDef P_EPANEL[] = {
    {"color", {1, 0.97f, 0.92f, 0}, 3, "emission colour"},
    {"intensity", {12, 0, 0, 0}, 1, "radiance at the centre"},
    {"hotspot", {0.35f, 0, 0, 0}, 1, "0 = perfectly even diffuser, 1 = strong central hot spot from the lamp behind the fabric"},
    {"edge_falloff", {0.3f, 0, 0, 0}, 1, "0..1 darkening toward the edges / corners"},
    {"grid", {0, 0, 0, 0}, 1, "egg-crate grid cells across the panel width (0 = none)"},
    {"fabric", {0.04f, 0, 0, 0}, 1, "0..1 subtle weave / wrinkle variation of the diffuser"},
    {"back_dark", {1, 0, 0, 0}, 1, "1 = only the front face (the +normal side of the fitted panel) emits"},
};
static void ev_emissive_panel(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    Panel p; panel_fit(sc, hit, 0, 0, &p);
    float x = (p.u - 0.5f) * 2, y = (p.v - 0.5f) * 2, r2 = x * x + y * y;
    float e = 1 - sat(PF(3)) * sat(powf(fmaxf(fabsf(x), fabsf(y)), 4) * 0.6f + r2 * 0.2f);
    e *= 1 + sat(PF(2)) * (1.6f * expf(-r2 * 3.5f) - 0.45f);
    if (PF(4) >= 1) { float g = PF(4), cell = p.w / g, lx = fabsf(fract(p.u * g) - 0.5f) * cell, ly = fabsf(fract(p.v * p.h / cell) - 0.5f) * cell; float wall = cell * 0.06f, d = cell * 0.5f - fmaxf(lx, ly); e *= sp_mix(0.03f, 1.0f, sat((d - wall) / fmaxf(foot(hit, wall), wall * 0.3f))); }
    if (PF(5) > 0) e *= 1 + PF(5) * (sp_fbm(v3scale(hit->Po, 6 / fmaxf(p.h, 1e-4f)), 3, 2, 0.5f) + 0.3f * sinf(p.u * p.w * 9000) * sinf(p.v * p.h * 9000) * sat(0.0002f / foot(hit, 1.0f)));
    if (PF(6) > 0.5f && (p.facing < 0.7f || !hit->front)) e = 0;
    ms->emission = v3scale(PV(0), fmaxf(PF(1) * e, 0.0f));
    ms->base = V3(0.75f, 0.75f, 0.75f); ms->roughness = 0.6f; ms->metallic = 0; ms->transmission = 0;
}

static const SpParamDef P_NEON[] = {
    {"color", {1, 0.12f, 0.35f, 0}, 3, "gas / phosphor colour"},
    {"intensity", {10, 0, 0, 0}, 1, "radiance of the tube"},
    {"core", {0.6f, 0, 0, 0}, 1, "0..1 whitening and brightening of the tube centre line (where the surface faces the viewer)"},
    {"flicker", {0, 0, 0, 0}, 1, "0..1 slow brightness unevenness along the tube"},
    {"flicker_scale", {30, 0, 0, 0}, 1, "unevenness features per metre"},
};
static void ev_neon(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float nv = sat(v3dot(ms->N, hit->wo)), core = sat(PF(2)), k = powf(nv, 2.5f);
    v3 col = PV(0), c = v3lerp(col, V3(1, 1, 1), core * 0.75f * k);
    float e = PF(1) * sp_mix(1.0f, 0.35f + 1.0f * k, core);
    if (PF(3) > 0) e *= 1 - sat(PF(3)) * 0.5f * (0.5f + 0.5f * sp_noise3(v3scale(hit->Po, PF(4))));
    ms->emission = v3scale(c, fmaxf(e, 0.0f)); ms->base = v3scale(col, 0.2f); ms->roughness = 0.1f;
}

static const SpParamDef P_STRIP[] = {
    {"color", {1, 0.85f, 0.65f, 0}, 3, "LED colour"},
    {"intensity", {8, 0, 0, 0}, 1, "mean radiance of the strip"},
    {"axis", {1, 0, 0, 0}, 3, "object-space direction the strip runs along"},
    {"led_pitch", {0.0167f, 0, 0, 0}, 1, "LED spacing in metres (60 per metre = 0.0167)"},
    {"dots", {0.5f, 0, 0, 0}, 1, "0 = perfectly diffused line of light, 1 = individual LED hot spots clearly visible"},
};
static void ev_glow_strip(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 ax = v3norm(PV(2)); float pitch = fmaxf(PF(3), 1e-5f), t = fract(v3dot(hit->Po, ax) / pitch) - 0.5f;
    float dots = sat(PF(4)) * sat(pitch / (foot(hit, pitch * 4) * 3)), w = sp_mix(0.5f, 0.12f, sat(PF(4)));
    float spot = expf(-t * t / (2 * w * w)) / (w * 2.5066f);        /* unit-mean bump per period */
    ms->emission = v3scale(PV(0), fmaxf(PF(1), 0.0f) * sp_mix(1.0f, spot, dots));
    ms->base = V3(0.8f, 0.8f, 0.8f); ms->roughness = 0.5f;
}

static const SpParamDef P_BB[] = {
    {"kelvin", {2700, 0, 0, 0}, 1, "temperature in kelvin: 1000 dull red ember, 1800 candle, 2700 tungsten, 5600 daylight, 9000 arc blue"},
    {"intensity", {10, 0, 0, 0}, 1, "radiance (colour is normalised, so brightness is set here, not by kelvin)"},
    {"variation", {0, 0, 0, 0}, 1, "temperature variation in kelvin (embers, uneven heating), fbm-driven"},
    {"scale", {80, 0, 0, 0}, 1, "variation features per metre"},
    {"physical", {0, 0, 0, 0}, 1, "0..1: scale brightness with temperature (T/kelvin)^4 so cooler patches go dark like real embers"},
    {"keep_base", {0, 0, 0, 0}, 1, "0 = surface becomes a black emitter, 1 = keep the underlying material's reflection"},
};
static void ev_blackbody(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float T0 = sp_clamp(PF(0), 300, 40000), T = T0;
    if (PF(2) != 0) T = fmaxf(300.0f, T0 + PF(2) * sp_fbm(v3scale(hit->Po, PF(3)), 4, 2.1f, 0.55f) * 1.6f);
    float e = PF(1);
    if (PF(4) > 0) { float r = T / T0; e *= sp_mix(1.0f, r * r * r * r, sat(PF(4))); }
    ms->emission = v3add(ms->emission, v3scale(blackbody_rgb(T), fmaxf(e, 0.0f)));
    if (PF(5) < 0.5f) { ms->base = V3(0.02f, 0.02f, 0.02f); ms->metallic = 0; ms->roughness = 0.8f; ms->transmission = 0; }
}

static const SpParamDef P_HOT[] = {
    {"axis", {0, -1, 0, 0}, 3, "object-space direction from the cool end toward the hot end"},
    {"start", {0, 0, 0, 0}, 1, "position along the axis (metres, dot(Po, axis)) where the glow begins"},
    {"length", {0.1f, 0, 0, 0}, 1, "distance over which the metal goes from cool to peak temperature"},
    {"kelvin", {1500, 0, 0, 0}, 1, "peak temperature: 900 barely visible dull red, 1200 cherry, 1500 orange, 1800 yellow-white"},
    {"intensity", {6, 0, 0, 0}, 1, "radiance at peak temperature"},
    {"noise", {0.15f, 0, 0, 0}, 1, "0..1 uneven heating"},
    {"noise_scale", {120, 0, 0, 0}, 1, "unevenness features per metre"},
    {"heat_tint", {0.5f, 0, 0, 0}, 1, "0..1 straw/purple/blue temper colours in the cooler zone ahead of the glow (thin oxide film)"},
};
static void ev_hot_glow(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 ax = v3norm(PV(0)); float len = fmaxf(PF(2), 1e-5f), t = (v3dot(hit->Po, ax) - PF(1)) / len;
    t += PF(5) * 0.35f * sp_fbm(v3scale(hit->Po, PF(6)), 3, 2, 0.5f);
    float h = sat(t), T = sp_mix(700.0f, fmaxf(PF(3), 700.0f), h);
    float vis = powf(sat((T - 750) / fmaxf(PF(3) - 750, 1.0f)), 3.2f);     /* visible glow rises very steeply with temperature */
    ms->emission = v3add(ms->emission, v3scale(blackbody_rgb(T), fmaxf(PF(4), 0.0f) * vis));
    if (PF(7) > 0 && ms->metallic > 0.3f) {   /* temper colours: oxide thickness grows toward the heat, burnt grey once glowing */
        float z = sat(t + 0.9f) * (1 - sp_smoothstep(0.0f, 0.35f, t));
        if (z > 0) { ms->thin_film = fmaxf(ms->thin_film, sat(PF(7)) * z * 2 * sp_mix(30.0f, 75.0f, sat(t + 0.9f))); ms->thin_film_ior = 2.4f; }
        ms->roughness = sp_clamp(ms->roughness + 0.25f * sp_smoothstep(0.0f, 0.5f, t), 0, 1);
        ms->base = v3lerp(ms->base, V3(0.09f, 0.085f, 0.08f), 0.7f * sp_smoothstep(0.0f, 0.5f, t));
    }
}

static const SpParamDef P_SGLOW[] = {
    {"color", {0.2f, 0.45f, 1.0f, 0}, 3, "main colour of the glowing screen"},
    {"color2", {1.0f, 0.4f, 0.12f, 0}, 3, "second colour blended in as soft blobs (suggests changing content)"},
    {"intensity", {1.5f, 0, 0, 0}, 1, "mean radiance"},
    {"contrast", {0.5f, 0, 0, 0}, 1, "0 = flat glow, 1 = strong bright/dark content blobs"},
    {"scale", {3, 0, 0, 0}, 1, "content blobs across the panel height"},
    {"vignette", {0.2f, 0, 0, 0}, 1, "0..1 darkening toward the screen edges"},
    {"seed", {0, 0, 0, 0}, 1, "content variation"},
};
static void ev_screen_glow(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    Panel p; panel_fit(sc, hit, 0, 0, &p);
    ms->base = V3(0.01f, 0.01f, 0.012f); ms->roughness = 0.1f; ms->metallic = 0; ms->transmission = 0;
    if (p.facing < 0.7f) return;
    float a = p.w / p.h; v3 q = V3(p.u * a * PF(4), p.v * PF(4), PF(6) * 3.7f);
    float n = sp_fbm(q, 3, 2, 0.5f), m = sp_noise3(v3add(v3scale(q, 0.6f), V3(9, 4, 2)));
    v3 c = v3lerp(PV(0), PV(1), sp_smoothstep(-0.25f, 0.25f, m));
    float e = sp_mix(1.0f, fmaxf(0.05f, 1 + 2.2f * n), sat(PF(3)));
    float x = p.u * 2 - 1, y = p.v * 2 - 1; e *= 1 - sat(PF(5)) * sat(powf(fmaxf(fabsf(x), fabsf(y)), 6));
    ms->emission = v3scale(c, fmaxf(PF(2), 0.0f) * e);
}

/* ================================================================== D. image based, patterns, debug */
/* planar frame for a projection axis: returns u,v axes (object space) */
static void proj_axes(int axis, v3 *U, v3 *V) {
    if (axis == 0) { *U = V3(0, 1, 0); *V = V3(0, 0, 1); } else if (axis == 1) { *U = V3(1, 0, 0); *V = V3(0, 0, 1); } else { *U = V3(1, 0, 0); *V = V3(0, 1, 0); }
}
static const SpParamDef P_IMAGE[] = {
    {"texture", {0, 0, 0, 0}, 1, "index into the scene `textures` list"},
    {"projection", {0, 0, 0, 0}, 1, "0 triplanar (no UVs needed), 1 planar along X, 2 planar along Y, 3 planar along Z, 4 mesh UVs"},
    {"size", {0.1f, 0.1f, 0, 0}, 2, "metres covered by one copy of the image [width, height] (UV mode: repeats = 1/size)"},
    {"offset", {0, 0, 0, 0}, 3, "object-space position of the image centre"},
    {"rotation", {0, 0, 0, 0}, 1, "degrees, about the projection axis"},
    {"target", {0, 0, 0, 0}, 1, "0 base colour, 1 roughness, 2 bump (luminance = height), 3 emission, 4 metallic, 5 opacity (luminance = alpha)"},
    {"blend", {1, 0, 0, 0}, 1, "0..1 mix with the underlying value"},
    {"strength", {1, 0, 0, 0}, 1, "emission radiance scale, bump height scale, or multiplier for scalar targets"},
    {"wrap", {0, 0, 0, 0}, 1, "0 repeat, 1 clamp to edge (single placement: nothing outside the image), 2 mirror"},
    {"tint", {1, 1, 1, 0}, 3, "multiplies the image colour"},
    {"sharpness", {4, 0, 0, 0}, 1, "triplanar blend sharpness (higher = narrower seams)"},
    {"invert", {0, 0, 0, 0}, 1, "1 = use 1 - value for scalar targets"},
};
static v3 image_lookup(const Scene *sc, const float *pp, const Hit *hit, int axis, int idx, int wrap, float du, float dv, float *inside) {
    float u, v, sx = fabsf(PF(2)) > 1e-9f ? PF(2) : 0.1f, sy = fabsf(pp[9]) > 1e-9f ? pp[9] : sx;
    if (axis == 3) { u = hit->uv[0] / sx; v = hit->uv[1] / sy; }
    else {
        v3 U, V; proj_axes(axis, &U, &V); v3 d = v3sub(hit->Po, PV(3));
        float a = v3dot(d, U), b = v3dot(d, V), r = PF(4) * SP_PI / 180, c = cosf(r), s = sinf(r);
        u = (a * c + b * s) / sx + 0.5f; v = (-a * s + b * c) / sy + 0.5f;
    }
    if (inside) *inside = (wrap != 1) || (u >= 0 && u <= 1 && v >= 0 && v <= 1);
    return tex_sample(sc, idx, u + du, v + dv, wrap);
}
static void ev_image(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    int idx = (int)PF(0), proj = (int)PF(1), target = (int)PF(5), wrap = (int)PF(8);
    if (!tex_ok(sc, idx)) return;
    v3 n = v3abs(obj_ng(sc, hit)), c = V3(0, 0, 0); float in = 1, wsum = 0;
    int dom = n.x > n.y ? (n.x > n.z ? 0 : 2) : (n.y > n.z ? 1 : 2);
    if (proj == 0) {
        float k = fmaxf(PF(10), 1.0f), w[3] = {powf(n.x, k), powf(n.y, k), powf(n.z, k)};
        for (int a = 0; a < 3; a++) if (w[a] > 0.02f * (w[0] + w[1] + w[2])) { c = v3add(c, v3scale(image_lookup(sc, pp, hit, a, idx, wrap, 0, 0, a == dom ? &in : NULL), w[a])); wsum += w[a]; }
        c = v3scale(c, 1 / fmaxf(wsum, 1e-6f));
    } else { dom = proj >= 4 ? 3 : proj - 1; c = image_lookup(sc, pp, hit, dom, idx, wrap, 0, 0, &in); }
    float blend = sat(PF(6)) * in, lum = v3lum(c), s = PF(11) > 0.5f ? 1 - lum : lum;
    if (blend <= 0) return;
    c = v3mul(c, PV(9));
    switch (target) {
    case 1: ms->roughness = sp_mix(ms->roughness, sat(s * PF(7)), blend); break;
    case 2: {   /* height from luminance: finite differences in texture space, pushed back to object space */
        if (dom == 3) break;
        const Texture *t = &sc->textures[idx]; float du = 1.0f / t->w, dv = 1.0f / t->h;
        float hu = v3lum(image_lookup(sc, pp, hit, dom, idx, wrap, du, 0, NULL)) - lum, hv = v3lum(image_lookup(sc, pp, hit, dom, idx, wrap, 0, dv, NULL)) - lum;
        v3 U, V; proj_axes(dom, &U, &V); float r = PF(4) * SP_PI / 180, cr = cosf(r), sr = sinf(r);
        v3 Ur = v3add(v3scale(U, cr), v3scale(V, sr)), Vr = v3add(v3scale(U, -sr), v3scale(V, cr));
        v3 g = v3add(v3scale(Ur, hu * 0.35f), v3scale(Vr, hv * 0.35f)), gw = sp_obj_dir_to_world(sc, hit, g);
        gw = v3sub(gw, v3scale(ms->N, v3dot(gw, ms->N)));
        ms->N = v3norm(v3sub(ms->N, v3scale(gw, PF(7) * blend * 12))); break; }
    case 3: ms->emission = v3add(v3scale(ms->emission, 1 - blend), v3scale(c, PF(7) * blend)); break;
    case 4: ms->metallic = sp_mix(ms->metallic, sat(s * PF(7)), blend); break;
    case 5: ms->opacity = sp_mix(ms->opacity, sat(s * PF(7)), blend); break;
    default: ms->base = v3lerp(ms->base, c, blend); break;
    }
}

static const SpParamDef P_DECAL[] = {
    {"pos", {0, 0, 0, 0}, 3, "object-space centre of the decal"},
    {"normal", {0, -1, 0, 0}, 3, "object-space direction the decal faces (it is projected along this axis onto surfaces facing it)"},
    {"size", {0.02f, 0.01f, 0, 0}, 2, "width and height in metres"},
    {"rotation", {0, 0, 0, 0}, 1, "degrees about the normal"},
    {"shape", {0, 0, 0, 0}, 1, "0 label (rounded rectangle, border, text lines), 1 disc, 2 ring, 3 warning triangle, 4 hazard-stripe sticker, 5 serial plate (digits from `seed`), 6 cross, 7 arrow, 8 generic emblem, 9 barcode, 10 plain rectangle"},
    {"texture", {-1, 0, 0, 0}, 1, "image index (>= 0 replaces the procedural shape; use alpha_mode to key the background)"},
    {"color", {0.85f, 0.85f, 0.82f, 0}, 3, "main / background colour"},
    {"color2", {0.03f, 0.03f, 0.03f, 0}, 3, "ink / detail colour"},
    {"roughness", {0.45f, 0, 0, 0}, 1, "roughness of the decal (negative = keep the surface's)"},
    {"metallic", {0, 0, 0, 0}, 1, "metallic of the decal (foil labels, engraved plates)"},
    {"opacity", {1, 0, 0, 0}, 1, "0..1 overall blend"},
    {"depth", {0.01f, 0, 0, 0}, 1, "projection reach on each side of `pos` along the normal, metres"},
    {"alpha_mode", {0, 0, 0, 0}, 1, "images: 0 opaque, 1 luminance = alpha (white ink), 2 dark = alpha (black ink tinted by color2), 3 key out near-white"},
    {"emission", {0, 0, 0, 0}, 1, "radiance added where the decal is (lit signs, glowing marks)"},
    {"ink_only", {0, 0, 0, 0}, 1, "1 = draw only the ink/detail (printed or engraved directly on the surface, no label background)"},
    {"seed", {7, 0, 0, 0}, 1, "varies serial digits, text lines and barcode"},
};
static void ev_decal(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 n = v3norm(PV(1)), d = v3sub(hit->Po, PV(0));
    if (fabsf(v3dot(d, n)) > PF(11)) return;
    float face = v3dot(obj_ng(sc, hit), n); if (!hit->front) face = -face;
    if (face < 0.15f) return;
    v3 up = fabsf(n.z) > 0.9f ? V3(0, 1, 0) : V3(0, 0, 1); v3 right = v3norm(v3cross(up, n)); up = v3cross(n, right);
    float r = PF(3) * SP_PI / 180, cr = cosf(r), sr = sinf(r), a0 = v3dot(d, right), b0 = v3dot(d, up);
    float w = fmaxf(PF(2), 1e-6f), h = fmaxf(pp[9], 1e-6f), X = a0 * cr + b0 * sr, Y = -a0 * sr + b0 * cr;
    if (fabsf(X) > w * 0.5f + hit->footprint || fabsf(Y) > h * 0.5f + hit->footprint) return;
    float aa = fmaxf(foot(hit, 0), 1e-7f), alpha = 0, ink = 0;   /* alpha: label coverage, ink: detail coverage */
    float hx = w * 0.5f, hy = h * 0.5f, m = fminf(hx, hy);
    uint32_t seed = (uint32_t)fabsf(PF(15)) * 2654435761u + 99u;
    v3 col = PV(6), col2 = PV(7);
    int tex = (int)PF(5), shape = (int)PF(4), am = (int)PF(12);
    if (tex_ok(sc, tex)) {
        v3 t = tex_sample(sc, tex, X / w + 0.5f, Y / h + 0.5f, 1); float l = v3lum(t);
        alpha = box2(X, Y, -hx, -hy, hx, hy, aa);
        if (am == 1) { alpha *= sat(l); t = col; } else if (am == 2) { alpha *= sat(1 - l); t = col2; } else if (am == 3) alpha *= sp_smoothstep(0.02f, 0.15f, 1 - fminf(t.x, fminf(t.y, t.z)));
        col = t;
    } else switch (shape) {
    case 1: alpha = sat((m - hypotf(X, Y)) / aa + 0.5f); break;
    case 2: { float rr = hypotf(X, Y); alpha = sat((m - rr) / aa + 0.5f) * sat((rr - m * 0.72f) / aa + 0.5f); break; }
    case 3: {   /* warning triangle with exclamation mark */
        float yy = Y + hy, k = 1 - yy / h, ex = hx * k - fabsf(X), dd = fminf(fminf(ex * 0.87f, yy), h - yy);
        alpha = sat(dd / aa + 0.5f);
        ink = alpha * sat((m * 0.16f - dd) / aa + 0.5f);
        ink = fmaxf(ink, box2(X, yy, -m * 0.09f, h * 0.30f, m * 0.09f, h * 0.68f, aa) + sat((m * 0.1f - hypotf(X, yy - h * 0.18f)) / aa + 0.5f));
        break; }
    case 4: alpha = rbox2(X, Y, hx, hy, m * 0.12f, aa); ink = alpha * sat((fabsf(fract((X + Y) / (m * 0.7f)) - 0.5f) - 0.25f) * (m * 0.7f) / aa + 0.5f); break;
    case 5: {   /* serial plate: border, two rivets, heading blocks and a row of digits */
        alpha = rbox2(X, Y, hx, hy, m * 0.1f, aa);
        ink = sat(rbox2(X, Y, hx - m * 0.08f, hy - m * 0.08f, m * 0.08f, aa) - rbox2(X, Y, hx - m * 0.13f, hy - m * 0.13f, m * 0.06f, aa));
        char buf[12]; buf[0] = 'N'; buf[1] = 'O'; buf[2] = ' '; digits(buf + 3, 7, seed % 9999999u);
        float chh = fminf(h * 0.3f, w * 0.8f / (10 * 0.8f));
        ink = fmaxf(ink, text2(X, Y, -chh * 0.8f * 5, -h * 0.28f, chh, buf));
        ink = fmaxf(ink, box2(X, Y, -hx * 0.6f, h * 0.16f, hx * 0.6f, h * 0.22f, aa) * (fract((X + hx) / (m * 0.33f) + 0.1f * (seed & 7)) > 0.22f));
        ink = fmaxf(ink, sat((m * 0.07f - hypotf(fabsf(X) - hx + m * 0.28f, Y - h * 0.19f)) / aa + 0.5f));
        break; }
    case 6: alpha = fmaxf(box2(X, Y, -hx, -hy * 0.3f, hx, hy * 0.3f, aa), box2(X, Y, -hx * 0.3f * h / w, -hy, hx * 0.3f * h / w, hy, aa)); break;
    case 7: { float head = hx - h * 0.9f; alpha = fmaxf(box2(X, Y, -hx, -hy * 0.35f, head, hy * 0.35f, aa), (X >= head) * sat((hy * (hx - X) / fmaxf(hx - head, 1e-7f) - fabsf(Y)) / aa + 0.5f)); break; }
    case 8: {   /* generic emblem: ring, three bars, dot */
        float rr = hypotf(X, Y);
        alpha = sat((m - rr) / aa + 0.5f);
        ink = alpha * sat((rr - m * 0.84f) / aa + 0.5f);
        for (int i = -1; i <= 1; i++) ink = fmaxf(ink, box2(X, Y, i * m * 0.34f - m * 0.1f, -m * (0.45f - 0.12f * (i + 1)), i * m * 0.34f + m * 0.1f, m * (0.2f + 0.14f * (i + 1)), aa));
        break; }
    case 9: {   /* barcode */
        alpha = box2(X, Y, -hx, -hy, hx, hy, aa);
        float mod = w * 0.9f / 60; int bi = (int)floorf((X + hx * 0.9f) / mod);
        if (bi >= 0 && bi < 60 && fabsf(Y) < hy * 0.78f) ink = (sp_hash3i(bi, 5, (int)(seed & 4095)) & 3) < 2 || bi < 2 || bi > 57 ? ((bi & 1) || (sp_hash3i(bi, 9, (int)(seed & 4095)) & 1)) : 0;
        break; }
    case 10: alpha = box2(X, Y, -hx, -hy, hx, hy, aa); break;
    default: {   /* label: rounded rect, border, heading bar and text-like lines */
        alpha = rbox2(X, Y, hx, hy, m * 0.18f, aa);
        ink = sat(rbox2(X, Y, hx - m * 0.1f, hy - m * 0.1f, m * 0.12f, aa) - rbox2(X, Y, hx - m * 0.15f, hy - m * 0.15f, m * 0.09f, aa));
        ink = fmaxf(ink, box2(X, Y, -hx + m * 0.3f, hy - m * 0.62f, hx * 0.2f, hy - m * 0.34f, aa));
        float ly = (hy - m * 0.75f - Y) / (m * 0.2f); int li = (int)floorf(ly);
        if (ly > 0 && Y > -hy + m * 0.28f && fract(ly) > 0.45f && fabsf(X) < hx - m * 0.3f) {
            float wx = (X + hx) / (m * 0.11f); uint32_t hh = sp_hash3i((int)wx / 6, li, (int)(seed & 1023));
            if ((int)wx % 6 < 2 + (int)(hh % 4) && X < hx * (0.2f + 0.7f * sp_hash3f(li, 3, (int)(seed & 255)))) ink = fmaxf(ink, 0.9f);
        }
        break; }
    }
    if (PF(14) > 0.5f && !tex_ok(sc, tex)) { alpha = (shape == 1 || shape == 2 || shape == 6 || shape == 7 || shape == 10) ? alpha : ink * alpha; col = col2; ink = 0; }
    alpha = sat(alpha) * sat(PF(10)) * sp_smoothstep(0.15f, 0.35f, face);
    if (alpha <= 0) return;
    col = v3lerp(col, col2, sat(ink));
    ms->base = v3lerp(ms->base, col, alpha);
    if (PF(8) >= 0) ms->roughness = sp_mix(ms->roughness, PF(8), alpha);
    ms->metallic = sp_mix(ms->metallic, sat(PF(9)), alpha);
    ms->transmission *= 1 - alpha; ms->thin_film *= 1 - alpha; ms->clearcoat *= 1 - alpha;
    if (PF(13) > 0) ms->emission = v3add(ms->emission, v3scale(col, PF(13) * alpha));
}

static const SpParamDef P_GRID[] = {
    {"cell", {0.01f, 0, 0, 0}, 1, "grid spacing in metres"},
    {"line_width", {0.0003f, 0, 0, 0}, 1, "minor line width in metres"},
    {"color", {0.1f, 0.3f, 0.6f, 0}, 3, "line colour"},
    {"major_every", {5, 0, 0, 0}, 1, "every Nth line is a major line (0 = none)"},
    {"major_width", {0.0007f, 0, 0, 0}, 1, "major line width in metres"},
    {"axes", {1, 1, 1, 0}, 3, "which object axes carry lines (set one to 0 for a 2D grid on a plane normal to that axis)"},
    {"blend", {1, 0, 0, 0}, 1, "0..1 line opacity"},
    {"emission", {0, 0, 0, 0}, 1, "radiance of the lines (visible unlit / holographic grid)"},
    {"origin", {0, 0, 0, 0}, 3, "object-space point a major line crossing passes through"},
};
static float grid_line(float x, float cell, float w, float fp) {   /* box-filtered line coverage */
    float d = fabsf(fract(x / cell + 0.5f) - 0.5f) * cell, ww = fmaxf(w, 1e-7f);
    return sat((ww * 0.5f - d) / fmaxf(fp, 1e-7f) + 0.5f) * fminf(1.0f, ww / fmaxf(fp, ww)) ;
}
static void ev_grid(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float cell = fmaxf(PF(0), 1e-6f), fp = foot(hit, PF(1)) * 1.2f, cov = 0; int maj = (int)PF(3);
    v3 p = v3sub(hit->Po, PV(8)), n = v3abs(obj_ng(sc, hit));
    float q[3] = {p.x, p.y, p.z}, on[3] = {PF(5), pp[21], pp[22]}, nn[3] = {n.x, n.y, n.z};
    for (int a = 0; a < 3; a++) {
        if (on[a] < 0.5f || nn[a] > 0.92f) continue;      /* lines of constant q[a] are not visible on faces normal to a */
        float fa = fp / fmaxf(sqrtf(1 - nn[a] * nn[a]), 0.2f);
        float c = grid_line(q[a], cell, PF(1), fa) * sat(cell / (fa * 3));
        if (maj > 0) c = fmaxf(c, grid_line(q[a], cell * maj, PF(4), fa) * sat(cell * maj / (fa * 3)));
        cov = fmaxf(cov, c);
    }
    cov *= sat(PF(6));
    ms->base = v3lerp(ms->base, PV(2), cov);
    if (PF(7) > 0) ms->emission = v3add(ms->emission, v3scale(PV(2), PF(7) * cov));
}

static const SpParamDef P_RULER[] = {
    {"axis", {1, 0, 0, 0}, 3, "object-space direction measured along"},
    {"across", {0, 1, 0, 0}, 3, "object-space direction of the tick marks"},
    {"origin", {0, 0, 0, 0}, 3, "object-space point of the zero mark on the ruler's graduated edge"},
    {"unit", {0.001f, 0, 0, 0}, 1, "smallest division in metres (0.001 = millimetres)"},
    {"tick", {0.003f, 0, 0, 0}, 1, "length of the smallest ticks in metres; x5 ticks are 1.5x, x10 ticks 2.2x and numbered"},
    {"line_width", {0.00012f, 0, 0, 0}, 1, "tick width in metres"},
    {"color", {0.02f, 0.02f, 0.02f, 0}, 3, "ink colour"},
    {"numbers", {1, 0, 0, 0}, 1, "1 = print the count of x10 divisions next to each major tick"},
    {"length", {0, 0, 0, 0}, 1, "graduated length in metres from the origin (0 = unlimited, both directions)"},
};
static void ev_ruler(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 ax = v3norm(PV(0)), ac = PV(1); ac = v3norm(v3sub(ac, v3scale(ax, v3dot(ac, ax))));
    v3 d = v3sub(hit->Po, PV(2)); float x = v3dot(d, ax), y = v3dot(d, ac);
    float unit = fmaxf(PF(3), 1e-7f), tick = fmaxf(PF(4), 1e-7f), fp = foot(hit, PF(5));
    if (y < -fp || y > tick * 4 || (PF(8) > 0 && (x < -unit || x > PF(8) + unit))) return;
    float k = roundf(x / unit); int i = (int)k, ai = abs(i);
    float len = ai % 10 == 0 ? tick * 2.2f : ai % 5 == 0 ? tick * 1.5f : tick;
    float cov = sat((PF(5) * 0.5f - fabsf(x - k * unit)) / fp + 0.5f) * fminf(1.0f, PF(5) / fmaxf(fp, PF(5))) * (y <= len) * sat(unit / (fp * 2.5f));
    if (unit < fp * 2.5f) { float u5 = unit * 5; float k5 = roundf(x / u5); int j = abs((int)k5); float l5 = j % 2 == 0 ? tick * 2.2f : tick * 1.5f;
        cov = fmaxf(cov, sat((PF(5) * 0.5f - fabsf(x - k5 * u5)) / fp + 0.5f) * fminf(1.0f, PF(5) / fmaxf(fp, PF(5))) * (y <= l5) * sat(u5 / (fp * 2.5f))); }
    if (PF(7) > 0.5f) {
        float u10 = unit * 10, k10 = roundf((x - u10 * 0.12f) / u10); char buf[8]; int v = abs((int)k10), nd = v >= 100 ? 3 : v >= 10 ? 2 : 1;
        digits(buf, nd, (uint32_t)v); float ch = tick * 0.9f;
        if (ch > fp * 3) cov = fmaxf(cov, text2(x, y, k10 * u10 + u10 * 0.06f, tick * 2.35f, ch, buf));
    }
    if (PF(8) > 0 && (x < -PF(5) || x > PF(8) + PF(5))) cov = 0;
    ms->base = v3lerp(ms->base, PV(6), sat(cov));
}

static const SpParamDef P_GRAD[] = {
    {"axis", {0, 0, 1, 0}, 3, "object-space direction of the ramp"},
    {"start", {0, 0, 0, 0}, 1, "position along the axis (metres) where the ramp begins (value a)"},
    {"end", {0.1f, 0, 0, 0}, 1, "position where it ends (value b)"},
    {"color_a", {0.05f, 0.05f, 0.05f, 0}, 3, "colour at start"},
    {"color_b", {0.9f, 0.9f, 0.9f, 0}, 3, "colour at end"},
    {"target", {0, 0, 0, 0}, 1, "0 base colour, 1 emission (colour x strength), 2 roughness (uses the red channel), 3 multiply base, 4 transmission (red channel), 5 opacity (red channel)"},
    {"strength", {1, 0, 0, 0}, 1, "emission radiance scale / blend amount"},
    {"smooth", {1, 0, 0, 0}, 1, "1 = smoothstep easing, 0 = linear"},
    {"radial", {0, 0, 0, 0}, 1, "1 = ramp over the distance FROM the axis line through `center` instead of along it"},
    {"center", {0, 0, 0, 0}, 3, "object-space point on the axis (radial mode)"},
};
static void ev_gradient(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 ax = v3norm(PV(0)); float s = v3dot(hit->Po, ax);
    if (PF(8) > 0.5f) { v3 d = v3sub(hit->Po, PV(9)); s = v3len(v3sub(d, v3scale(ax, v3dot(d, ax)))); }
    float den = PF(2) - PF(1); if (fabsf(den) < 1e-9f) den = 1e-9f;
    float t = sat((s - PF(1)) / den); if (PF(7) > 0.5f) t = t * t * (3 - 2 * t);
    v3 c = v3lerp(PV(3), PV(4), t); float k = sat(PF(6));
    switch ((int)PF(5)) {
    case 1: ms->emission = v3add(ms->emission, v3scale(c, PF(6))); break;
    case 2: ms->roughness = sp_mix(ms->roughness, sat(c.x), k); break;
    case 3: ms->base = v3lerp(ms->base, v3mul(ms->base, c), k); break;
    case 4: ms->transmission = sp_mix(ms->transmission, sat(c.x), k); break;
    case 5: ms->opacity = sp_mix(ms->opacity, sat(c.x), k); break;
    default: ms->base = v3lerp(ms->base, c, k); break;
    }
}

static const SpParamDef P_STRIPES[] = {
    {"axis", {1, 0, 0, 0}, 3, "object-space direction across the stripes (use [1,0,1] for diagonals)"},
    {"width", {0.01f, 0, 0, 0}, 1, "period in metres (one stripe + one gap)"},
    {"color", {0.9f, 0.9f, 0.9f, 0}, 3, "stripe colour"},
    {"duty", {0.5f, 0, 0, 0}, 1, "fraction of the period covered by the stripe"},
    {"blend", {1, 0, 0, 0}, 1, "0..1 opacity"},
    {"roughness", {-1, 0, 0, 0}, 1, "roughness of the stripes (negative = unchanged)"},
    {"offset", {0, 0, 0, 0}, 1, "shift along the axis in metres"},
};
static float stripe_cov(float s, float width, float duty, float fp) {
    float t = fract(s / width), w = fmaxf(fp / width, 1e-5f);
    if (w > 0.5f) return duty;
    return sat(sat((t) / w + 0.5f) - sat((t - duty) / w + 0.5f) + sat((t - 1) / w + 0.5f));
}
static void ev_stripes(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float width = fmaxf(PF(1), 1e-6f), cov = stripe_cov(v3dot(hit->Po, v3norm(PV(0))) + PF(6), width, sat(PF(3)), foot(hit, width * 0.02f)) * sat(PF(4));
    ms->base = v3lerp(ms->base, PV(2), cov);
    if (PF(5) >= 0) ms->roughness = sp_mix(ms->roughness, PF(5), cov);
}
static const SpParamDef P_HAZARD[] = {
    {"width", {0.03f, 0, 0, 0}, 1, "period in metres (one yellow + one black band)"},
    {"color", {0.95f, 0.72f, 0.02f, 0}, 3, "first colour (safety yellow)"},
    {"color2", {0.02f, 0.02f, 0.02f, 0}, 3, "second colour (black)"},
    {"axis", {1, 0, 1, 0}, 3, "object-space direction across the bands (default = 45 degree diagonal in XZ)"},
    {"wear", {0.15f, 0, 0, 0}, 1, "0..1 scuffed, faded paint variation"},
};
static void ev_hazard(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float width = fmaxf(PF(0), 1e-6f), cov = stripe_cov(v3dot(hit->Po, v3norm(PV(3))), width, 0.5f, foot(hit, width * 0.02f));
    v3 c = v3lerp(PV(2), PV(1), cov);
    if (PF(4) > 0) { float n = sp_fbm(v3scale(hit->Po, 3 / width), 4, 2.2f, 0.55f); c = v3lerp(c, v3s(v3lum(c) * 0.8f + 0.05f), sat(PF(4)) * sat(0.5f + n)); ms->roughness = sp_clamp(ms->roughness + PF(4) * 0.3f * n, 0.05f, 1); }
    ms->base = c;
}
static const SpParamDef P_DOTS[] = {
    {"spacing", {0.01f, 0, 0, 0}, 1, "distance between dot centres in metres"},
    {"radius", {0.3f, 0, 0, 0}, 1, "dot radius as a fraction of the spacing (0.5 = touching)"},
    {"color", {0.05f, 0.05f, 0.05f, 0}, 3, "dot colour"},
    {"hex", {0, 0, 0, 0}, 1, "1 = staggered (hexagonal) rows, 0 = square grid"},
    {"projection", {0, 0, 0, 0}, 1, "0 auto (dominant normal axis), 1 along X, 2 along Y, 3 along Z"},
    {"blend", {1, 0, 0, 0}, 1, "0..1 opacity"},
    {"bump", {0, 0, 0, 0}, 1, "raised (+) or dimpled (-) dots: strength of a normal tilt at the dot edge"},
};
static void ev_dots(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 n = v3abs(obj_ng(sc, hit)); int ax = (int)PF(4) - 1;
    if (ax < 0 || ax > 2) ax = n.x > n.y ? (n.x > n.z ? 0 : 2) : (n.y > n.z ? 1 : 2);
    v3 U, V; proj_axes(ax, &U, &V);
    float sp = fmaxf(PF(0), 1e-6f), u = v3dot(hit->Po, U) / sp, v = v3dot(hit->Po, V) / sp;
    if (PF(3) > 0.5f) { v /= 0.866f; if ((int)floorf(v) & 1) u += 0.5f; }
    float du = fract(u) - 0.5f, dv = (fract(v) - 0.5f) * (PF(3) > 0.5f ? 0.866f : 1.0f), r = hypotf(du, dv), fp = foot(hit, sp * 0.02f) / sp;
    float rad = sp_clamp(PF(1), 0, 0.5f), cov = fp > 0.5f ? SP_PI * rad * rad : sat((rad - r) / fp + 0.5f);
    cov *= sat(PF(5));
    ms->base = v3lerp(ms->base, PV(2), cov);
    if (PF(6) != 0 && fp < 0.3f && r > 1e-5f) {
        float edge = sat(1 - fabsf(r - rad) / (rad * 0.35f + 1e-6f));
        v3 g = v3add(v3scale(U, du / r), v3scale(V, dv / r)), gw = sp_obj_dir_to_world(sc, hit, g);
        ms->N = v3norm(v3madd(ms->N, v3sub(gw, v3scale(ms->N, v3dot(gw, ms->N))), PF(6) * edge * 0.6f));
    }
}

static const SpParamDef P_WIRE[] = {
    {"width_px", {1.2f, 0, 0, 0}, 1, "line width in pixels (used when width is 0)"},
    {"width", {0, 0, 0, 0}, 1, "line width in metres (0 = use width_px)"},
    {"color", {0.02f, 0.02f, 0.02f, 0}, 3, "line colour"},
    {"emission", {0, 0, 0, 0}, 1, "radiance of the lines (glowing wireframe)"},
    {"quads", {1, 0, 0, 0}, 1, "1 = hide the longest edge of every triangle so quad meshes read as quads"},
    {"fill", {-1, -1, -1, 0}, 3, "replace the surface colour between the lines (negative = keep the material)"},
    {"blend", {1, 0, 0, 0}, 1, "0..1 line opacity"},
    {"fill_opacity", {1, 0, 0, 0}, 1, "opacity of the faces between the lines (0 = see-through cage)"},
};
static void ev_wireframe(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    int t = hit->tri; if (t < 0 || t >= sc->nt) return;
    const int *ix = &sc->tri[3 * t]; v3 a = sc->P[ix[0]], b = sc->P[ix[1]], c = sc->P[ix[2]];
    float la = v3len(v3sub(c, b)), lb = v3len(v3sub(a, c)), lc = v3len(v3sub(b, a)), area2 = v3len(v3cross(v3sub(b, a), v3sub(c, a)));
    float w0 = 1 - hit->bu - hit->bv, d[3] = {w0 * area2 / fmaxf(la, 1e-12f), hit->bu * area2 / fmaxf(lb, 1e-12f), hit->bv * area2 / fmaxf(lc, 1e-12f)}, len[3] = {la, lb, lc};
    int skip = -1; if (PF(4) > 0.5f) { skip = la > lb ? (la > lc ? 0 : 2) : (lb > lc ? 1 : 2); float mx = len[skip], second = 0; for (int i = 0; i < 3; i++) if (i != skip && len[i] > second) second = len[i]; if (mx < second * 1.15f) skip = -1; }
    float dm = 1e30f; for (int i = 0; i < 3; i++) if (i != skip) dm = fminf(dm, d[i]);
    float fp = foot(hit, 0), w = PF(1) > 0 ? PF(1) : PF(0) * (fp > 0 ? fp : dm * 0 + 1e-4f);
    float cov = sat((w * 0.5f - dm) / fmaxf(fp, w * 0.25f) + 0.5f) * sat(PF(6));
    if (PF(5) >= 0) ms->base = PV(5);
    ms->opacity *= sp_mix(sat(PF(7)), 1.0f, cov);
    ms->base = v3lerp(ms->base, PV(2), cov);
    if (cov > 0) { ms->metallic *= 1 - cov; ms->transmission *= 1 - cov; ms->roughness = sp_mix(ms->roughness, 0.6f, cov); }
    if (PF(3) > 0) ms->emission = v3add(ms->emission, v3scale(PV(2), PF(3) * cov));
}

static const SpParamDef P_NDEBUG[] = {
    {"space", {0, 0, 0, 0}, 1, "0 world-space shading normal, 1 object space, 2 camera-facing ratio (white = facing), 3 geometric (face) normal, 4 mesh UVs, 5 front (green) / back (red) faces"},
    {"intensity", {1, 0, 0, 0}, 1, "radiance scale of the false colour"},
};
static void ev_normal_debug(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 c; int sp = (int)PF(0);
    if (sp == 1) c = v3add(v3scale(v3norm(sp_world_dir_to_obj(sc, hit, ms->N)), 0.5f), v3s(0.5f));
    else if (sp == 2) c = v3s(sat(v3dot(ms->N, hit->wo)));
    else if (sp == 3) c = v3add(v3scale(hit->Ng, 0.5f), v3s(0.5f));
    else if (sp == 4) c = V3(fract(hit->uv[0]), fract(hit->uv[1]), 0);
    else if (sp == 5) c = hit->front ? V3(0.1f, 0.8f, 0.15f) : V3(0.9f, 0.08f, 0.05f);
    else c = v3add(v3scale(ms->N, 0.5f), v3s(0.5f));
    c = v3mul(c, c);     /* roughly linearise so the PNG shows the familiar normal-map colours */
    ms->emission = v3scale(c, PF(1)); ms->base = V3(0, 0, 0); ms->specular = 0; ms->metallic = 0; ms->transmission = 0; ms->clearcoat = 0; ms->roughness = 1; ms->thin_film = 0;
}
static const SpParamDef P_CDEBUG[] = {
    {"radius", {0.002f, 0, 0, 0}, 1, "probe radius in metres (feature size of interest)"},
    {"intensity", {1, 0, 0, 0}, 1, "radiance scale"},
    {"mode", {0, 0, 0, 0}, 1, "0 both (convex edges green, concave cavities red, flat grey), 1 edges only, 2 cavities only"},
};
static void ev_curvature_debug(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float e = 0, c = 0, r = fmaxf(PF(0), 1e-6f); int mode = (int)PF(2);
    if (hit->depth <= 1 && hit->tri >= 0) { if (mode != 2) e = sp_probe_edge(sc, hit, r, rng); if (mode != 1) c = sp_probe_cavity(sc, hit, r, rng); }
    v3 col = v3add(v3s(0.18f * (1 - sat(e + c))), v3add(v3scale(V3(0.05f, 0.9f, 0.2f), e), v3scale(V3(0.9f, 0.08f, 0.05f), c)));
    ms->emission = v3scale(col, PF(1)); ms->base = V3(0, 0, 0); ms->specular = 0; ms->metallic = 0; ms->transmission = 0; ms->clearcoat = 0; ms->roughness = 1; ms->thin_film = 0;
}

/* ================================================================== E. special surfaces */
static const SpParamDef P_IRID[] = {
    {"thickness_min", {150, 0, 0, 0}, 1, "thinnest film in nm"},
    {"thickness_max", {650, 0, 0, 0}, 1, "thickest film in nm"},
    {"scale", {25, 0, 0, 0}, 1, "swirl features per metre"},
    {"swirl", {0.6f, 0, 0, 0}, 1, "0..1 turbulence of the colour bands"},
    {"drain_axis", {0, 0, -1, 0}, 3, "object-space direction the film thickens toward (gravity for soap films)"},
    {"drain", {0.6f, 0, 0, 0}, 1, "0..1 how much of the thickness range follows the drain gradient (0 = pure swirls)"},
    {"film_ior", {1.33f, 0, 0, 0}, 1, "film refractive index (1.33 soap water, 1.45 oil, 2.4 oxide)"},
    {"tint_base", {0, 0, 0, 0}, 1, "0..1 also tint base colour / metal reflection with the film colour (for BSDFs or materials where thin_film has no effect)"},
};
static void ev_iridescent(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 lo, hi; obj_bounds(sc, hit, &lo, &hi);
    v3 ax = v3norm(PV(4)), c = v3scale(v3add(lo, hi), 0.5f); float ext = fmaxf(v3dot(v3sub(hi, lo), v3abs(ax)), 1e-6f);
    float g = sat(v3dot(v3sub(hit->Po, c), ax) / ext + 0.5f);
    v3 q = sp_warp(v3scale(hit->Po, PF(2)), 1.2f * PF(3), 0.7f);
    float n = 0.5f + 0.5f * sp_fbm(q, 4, 2.0f, 0.5f), t = sp_mix(n, sp_mix(g, sat(g + (n - 0.5f) * 0.6f), sat(PF(3))), sat(PF(5)));
    float d = sp_mix(PF(0), PF(1), sat(t)), nf = sp_clamp(PF(6), 1.05f, 3);
    ms->thin_film = sp_clamp(d, 1, 3000); ms->thin_film_ior = nf;
    if (PF(7) > 0) {
        v3 f = film_rgb(d, nf, ms->metallic > 0.5f ? 4.5f : ms->ior, fabsf(v3dot(ms->N, hit->wo)));
        f = v3scale(f, 1.0f / fmaxf(v3maxc(f), 1e-4f)); f = v3mul(f, f);
        ms->base = v3lerp(ms->base, v3mul(v3lerp(ms->base, V3(1, 1, 1), 0.5f), f), sat(PF(7)));
        ms->specular_tint = v3lerp(ms->specular_tint, f, sat(PF(7)));
    }
}

static const SpParamDef P_HOLO[] = {
    {"pattern", {1, 0, 0, 0}, 1, "0 linear rainbow foil, 1 shattered cells (each cell its own grating direction), 2 concentric rings, 3 fine dot matrix"},
    {"cell", {0.004f, 0, 0, 0}, 1, "cell / ring size in metres"},
    {"bands", {2.5f, 0, 0, 0}, 1, "number of rainbow orders swept from normal to grazing view"},
    {"strength", {0.9f, 0, 0, 0}, 1, "0..1 saturation of the diffraction colour"},
    {"axis", {1, 0, 0, 0}, 3, "grating direction for pattern 0 (object space)"},
    {"roughness", {0.12f, 0, 0, 0}, 1, "foil roughness"},
};
static void ev_holographic(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 wo = v3norm(sp_world_dir_to_obj(sc, hit, hit->wo)), no = v3norm(sp_world_dir_to_obj(sc, hit, ms->N)), g = v3norm(PV(4));
    int pat = (int)PF(0); float cell = fmaxf(PF(1), 1e-6f), phase = 0, bright = 1;
    if (pat == 1 || pat == 3) {
        float f1, f2, id; sp_voronoi(v3scale(hit->Po, 1 / cell), pat == 3 ? 0.0f : 1.0f, &f1, &f2, &id);
        float a = id * 6.2831853f, b = fract(id * 37.7f) * 2 - 1; g = v3norm(V3(cosf(a), sinf(a), b)); phase = fract(id * 13.3f);
        bright = pat == 3 ? sat(1.4f - f1 * 2.2f) : 0.75f + 0.5f * fract(id * 91.1f);
    } else if (pat == 2) { v3 lo, hi; obj_bounds(sc, hit, &lo, &hi); v3 d = v3sub(hit->Po, v3scale(v3add(lo, hi), 0.5f)); d = v3sub(d, v3scale(no, v3dot(d, no))); float r = v3len(d); g = r > 1e-9f ? v3scale(d, 1 / r) : g; phase = r / cell; }
    g = v3sub(g, v3scale(no, v3dot(g, no))); float gl = v3len(g); if (gl > 1e-5f) g = v3scale(g, 1 / gl);
    /* grating equation: colour depends on the in-plane component of the view (and, statistically, light) direction */
    float s = v3dot(wo, g), h = s * PF(2) + phase + 0.15f * (1 - fabsf(v3dot(wo, no)));
    v3 c = v3lerp(V3(0.85f, 0.85f, 0.88f), v3scale(spectrum(h), 1.15f * bright), sat(PF(3)) * sat(0.25f + 2.5f * fabsf(s)));
    ms->base = c; ms->metallic = 1; ms->roughness = sp_clamp(PF(5), 0.02f, 1); ms->transmission = 0;
}

static const SpParamDef P_PEARL[] = {
    {"color_face", {0.95f, 0.92f, 0.88f, 0}, 3, "colour seen face-on"},
    {"color_edge", {0.75f, 0.85f, 1.0f, 0}, 3, "colour seen at grazing angles (the 'flip' colour)"},
    {"power", {2, 0, 0, 0}, 1, "falloff exponent of the face->edge shift"},
    {"film", {320, 0, 0, 0}, 1, "nm thickness of the interference layer adding a pink/green lustre (0 = none)"},
    {"lustre", {0.35f, 0, 0, 0}, 1, "0..1 strength of the interference lustre"},
    {"flakes", {0.15f, 0, 0, 0}, 1, "0..1 fine mica sparkle (tiny normal jitter)"},
    {"flake_size", {0.00008f, 0, 0, 0}, 1, "mica flake size in metres"},
    {"orange_peel", {0, 0, 0, 0}, 1, "0..1 slow waviness of the lacquer surface"},
};
static void ev_pearlescent(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float nv = sat(v3dot(ms->N, hit->wo)), k = powf(1 - nv, fmaxf(PF(2), 0.1f));
    v3 c = v3lerp(PV(0), PV(1), k);
    if (PF(3) > 0 && PF(4) > 0) {
        float d = PF(3) * (1 + 0.12f * sp_noise3(v3scale(hit->Po, 60)));
        v3 f = film_rgb(d, 2.1f, 1.5f, nv); f = v3scale(f, 1.0f / fmaxf(v3maxc(f), 1e-4f));
        c = v3lerp(c, v3mul(v3lerp(c, V3(1, 1, 1), 0.5f), v3lerp(V3(1, 1, 1), f, 0.8f)), sat(PF(4)));
    }
    ms->base = c; ms->clearcoat = fmaxf(ms->clearcoat, 0.6f);
    if (PF(5) > 0) {
        float fs = fmaxf(PF(6), 1e-6f), id; sp_voronoi(v3scale(hit->Po, 1 / fs), 1.0f, NULL, NULL, &id);
        v3 j = V3(fract(id * 13.1f) - 0.5f, fract(id * 71.7f) - 0.5f, fract(id * 197.3f) - 0.5f);
        ms->N = v3norm(v3madd(ms->N, j, 0.5f * sat(PF(5)))); ms->specular = sp_mix(ms->specular, 1.6f, sat(PF(5)));
    }
    if (PF(7) > 0) { float ud[2] = {120, 0.0004f}; ms->N = sp_bump(sc, hit, ms->N, noise_h, ud, 0.0008f, PF(7)); }
}

static const SpParamDef P_MBALL[] = {
    {"tiles", {36, 0, 0, 0}, 1, "mirror tiles around the equator"},
    {"gap", {0.06f, 0, 0, 0}, 1, "grout width as a fraction of a tile"},
    {"jitter", {0.02f, 0, 0, 0}, 1, "random tilt of each tile (radians-ish): makes the reflections scatter like a real ball"},
    {"axis", {0, 0, 1, 0}, 3, "object-space pole axis of the tile rows"},
    {"tint", {0.92f, 0.92f, 0.94f, 0}, 3, "mirror colour"},
};
static void ev_mirror_ball(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    v3 lo, hi; obj_bounds(sc, hit, &lo, &hi);
    v3 d = v3norm(v3sub(hit->Po, v3scale(v3add(lo, hi), 0.5f))), ax = v3norm(PV(3)), t, b; sp_onb(ax, &t, &b);
    float z = sp_clamp(v3dot(d, ax), -1, 1), th = acosf(z), ph = atan2f(v3dot(d, b), v3dot(d, t)) + SP_PI;
    int rows = (int)fmaxf(PF(0) * 0.5f, 2.0f); float fr = th / SP_PI * rows; int ir = (int)fminf(fr, rows - 1.0f);
    float thc = (ir + 0.5f) / rows * SP_PI; int nt = (int)fmaxf(roundf(PF(0) * sinf(thc)), 3.0f);
    float fc = ph / (2 * SP_PI) * nt; int ic = (int)fminf(fc, nt - 1.0f);
    float phc = (ic + 0.5f) / nt * 2 * SP_PI - SP_PI, gap = sp_clamp(PF(1), 0, 0.45f) * 0.5f;
    float ex = fminf(fr - ir, 1 - (fr - ir)), ey = fminf(fc - ic, 1 - (fc - ic));
    v3 nl = v3add(v3scale(ax, cosf(thc)), v3scale(v3add(v3scale(t, cosf(phc)), v3scale(b, sinf(phc))), sinf(thc)));
    v3 j = sp_hash3v(ir, ic, 17); nl = v3norm(v3madd(nl, V3(j.x - 0.5f, j.y - 0.5f, j.z - 0.5f), 2 * PF(2)));
    ms->transmission = 0;
    if (fminf(ex, ey) < gap) { ms->base = V3(0.03f, 0.03f, 0.03f); ms->metallic = 0; ms->roughness = 0.8f; return; }
    v3 nw = v3norm(sp_obj_dir_to_world(sc, hit, nl)); if (v3dot(nw, hit->wo) < 0.02f) nw = ms->N;
    ms->N = nw; ms->base = PV(4); ms->metallic = 1; ms->roughness = 0.015f;
}

static const SpParamDef P_GLITTER[] = {
    {"flake_size", {0.0004f, 0, 0, 0}, 1, "flake diameter in metres"},
    {"coverage", {0.6f, 0, 0, 0}, 1, "0..1 fraction of the surface covered by flakes"},
    {"color", {0.95f, 0.85f, 0.55f, 0}, 3, "flake colour"},
    {"hue_variation", {0.2f, 0, 0, 0}, 1, "0..1 random rainbow tint per flake (1 = holographic craft glitter)"},
    {"tilt", {0.35f, 0, 0, 0}, 1, "random flake tilt: larger = sparkle spread over a wider range of angles"},
    {"flake_roughness", {0.06f, 0, 0, 0}, 1, "roughness of a single flake"},
};
static void ev_glitter(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float fs = fmaxf(PF(0), 1e-6f), f1, f2, id; sp_voronoi(v3scale(hit->Po, 1 / fs), 1.0f, &f1, &f2, &id);
    if (fract(id * 7.31f) > sat(PF(1)) || f2 - f1 < 0.06f) return;
    v3 j = V3(fract(id * 13.1f) - 0.5f, fract(id * 71.7f) - 0.5f, fract(id * 197.3f) - 0.5f);
    v3 n = v3norm(v3madd(ms->N, j, 2 * PF(4))); if (v3dot(n, hit->wo) > 0.02f) ms->N = n;
    v3 c = PV(2); if (PF(3) > 0) c = v3lerp(c, v3mul(v3lerp(c, V3(1, 1, 1), 0.5f), v3scale(spectrum(fract(id * 3.77f)), 1.3f)), sat(PF(3)));
    ms->base = c; ms->metallic = 1; ms->roughness = sp_clamp(PF(5), 0.02f, 1); ms->transmission = 0; ms->clearcoat = 0;
}

static const SpParamDef P_RETRO[] = {
    {"strength", {0.9f, 0, 0, 0}, 1, "0..1 how much of the reflection is sent back toward the viewer (light near the camera lights it up)"},
    {"cell", {0.003f, 0, 0, 0}, 1, "honeycomb cell size in metres (0 = no cell pattern, glass-bead tape look)"},
    {"spread", {0.12f, 0, 0, 0}, 1, "roughness of the retro lobe: angular width of the returned beam"},
    {"color", {0.9f, 0.9f, 0.9f, 0}, 3, "sheeting colour"},
};
static void ev_retro(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float s = sat(PF(0)); v3 c = PV(3); float wall = 0;
    if (PF(1) > 0) {
        v3 n = v3abs(obj_ng(sc, hit)); int ax = n.x > n.y ? (n.x > n.z ? 0 : 2) : (n.y > n.z ? 1 : 2); v3 U, V; proj_axes(ax, &U, &V);
        float f1, f2; sp_voronoi(V3(v3dot(hit->Po, U) / PF(1), v3dot(hit->Po, V) / PF(1), 0.5f), 0.25f, &f1, &f2, NULL);
        wall = sat(1 - (f2 - f1) / 0.12f) * sat(PF(1) / (foot(hit, PF(1)) * 4));
    }
    if (rnd(rng) < s * (1 - wall)) { ms->N = hit->wo; ms->metallic = 1; ms->base = c; ms->roughness = sp_clamp(PF(2), 0.02f, 1); }
    else { ms->base = v3scale(c, sp_mix(0.6f, 0.25f, wall)); ms->metallic = 0; ms->roughness = 0.4f; }
    ms->transmission = 0;
}

static const SpParamDef P_ABSVAR[] = {
    {"color_a", {1, 1, 1, 0}, 3, "transmitted colour after `dist` metres where the mask is 0"},
    {"color_b", {0.6f, 0.2f, 0.05f, 0}, 3, "transmitted colour after `dist` metres where the mask is 1"},
    {"dist", {0.02f, 0, 0, 0}, 1, "reference path length in metres"},
    {"mode", {0, 0, 0, 0}, 1, "0 fbm clouds (swirled liquid, stained glass streaks), 1 gradient along `axis` across the object bounds"},
    {"scale", {40, 0, 0, 0}, 1, "cloud features per metre"},
    {"axis", {0, 0, 1, 0}, 3, "gradient direction (mode 1), from color_a to color_b"},
};
static void ev_absorption_vary(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng) {
    float t;
    if ((int)PF(3) == 1) { v3 lo, hi; obj_bounds(sc, hit, &lo, &hi); v3 ax = v3norm(PV(5)); float ext = fmaxf(v3dot(v3sub(hi, lo), v3abs(ax)), 1e-6f); t = sat(v3dot(v3sub(hit->Po, v3scale(v3add(lo, hi), 0.5f)), ax) / ext + 0.5f); }
    else t = sp_smoothstep(-0.35f, 0.35f, sp_fbm(sp_warp(v3scale(hit->Po, PF(4)), 0.6f, 0.8f), 4, 2, 0.5f));
    v3 c = v3lerp(PV(0), PV(1), t); float d = fmaxf(PF(2), 1e-6f);
    ms->absorption = V3(-logf(sp_clamp(c.x, 1e-4f, 1)) / d, -logf(sp_clamp(c.y, 1e-4f, 1)) / d, -logf(sp_clamp(c.z, 1e-4f, 1)) / d);
}

/* ================================================================== registry */
static const SpProc OPTICS[] = {
    {"lens_coating", "anti-reflection lens coating: sets thin-film thickness (nm) by style with slight variation; put on optical glass (transmission 1)", P_COAT, NPAR(P_COAT), ev_lens_coating},
    {"frosted", "ground / frosted glass: roughness plus fine grain bump (focusing screens, frame-line illumination windows, diffusers)", P_FROST, NPAR(P_FROST), ev_frosted},
    {"glass_imperfections", "sparse dust specks, faint smudges and wipe marks in roughness, optional bubble hints: makes clean glass read as real", P_IMPERF, NPAR(P_IMPERF), ev_glass_imperfections},
    {"absorption_vary", "spatially varying glass/liquid colour (absorption): clouds or a gradient across the object", P_ABSVAR, NPAR(P_ABSVAR), ev_absorption_vary},
    {"lcd_screen", "emissive LCD fitted to the object's bounding rectangle: procedural camera live-view UI, image texture, bars or text; RGB stripes in macro; off = dark glossy panel", P_LCD, NPAR(P_LCD), ev_lcd},
    {"oled", "emissive OLED panel (true black, diamond sub-pixels in macro); same parameters and content as lcd_screen", P_LCD, NPAR(P_LCD), ev_oled},
    {"e_ink", "reflective e-paper display (no emission): text page or image as grey ink on paper white; same parameters as lcd_screen", P_LCD, NPAR(P_LCD), ev_eink},
    {"sensor_cmos", "image sensor die: dark mirror-like active area with blue-green/magenta iridescent shimmer, Bayer cells in macro, grey border with gold bond pads", P_SENSOR, NPAR(P_SENSOR), ev_sensor},
    {"led_indicator", "indicator LED: coloured emission with a whitish hot core, tinted lens when off", P_LED, NPAR(P_LED), ev_led},
    {"seven_segment", "seven-segment numeric display fitted to the object's bounding rectangle", P_SEG, NPAR(P_SEG), ev_seven_segment},
    {"emissive_panel", "softbox / light-panel diffuser fitted to the object's bounding rectangle: hot spot, edge falloff, optional egg-crate grid", P_EPANEL, NPAR(P_EPANEL), ev_emissive_panel},
    {"neon", "glowing gas tube: saturated colour with a brighter, whiter core line", P_NEON, NPAR(P_NEON), ev_neon},
    {"glow_strip", "LED strip / light bar: emission with optional individual LED hot spots along an axis", P_STRIP, NPAR(P_STRIP), ev_glow_strip},
    {"blackbody", "black-body emission from a temperature in kelvin (filaments, embers, molten metal), optional fbm temperature variation", P_BB, NPAR(P_BB), ev_blackbody},
    {"hot_glow", "heat gradient along an axis: incandescent glow rising toward the hot end plus temper colours on metal (barrels, exhausts, heated tools)", P_HOT, NPAR(P_HOT), ev_hot_glow},
    {"screen_glow", "cheap glowing screen for background devices: two-colour soft content blobs with vignette, fitted to the object's bounding rectangle", P_SGLOW, NPAR(P_SGLOW), ev_screen_glow},
    {"image", "project an image texture (triplanar / planar / UV) onto base colour, roughness, bump, emission, metallic or opacity", P_IMAGE, NPAR(P_IMAGE), ev_image},
    {"decal", "one projected label at an object-space position: image with alpha keying or a procedural shape (label, disc, ring, warning triangle, hazard sticker, serial plate, cross, arrow, emblem, barcode)", P_DECAL, NPAR(P_DECAL), ev_decal},
    {"grid", "anti-aliased measurement grid in object space with major lines (graph-paper stage, scale reference)", P_GRID, NPAR(P_GRID), ev_grid},
    {"ruler", "ruler graduations along an axis: unit ticks, longer x5 and numbered x10 ticks", P_RULER, NPAR(P_RULER), ev_ruler},
    {"gradient", "linear or radial ramp between two colours/values along an object-space axis, applied to base, emission, roughness, transmission or opacity", P_GRAD, NPAR(P_GRAD), ev_gradient},
    {"stripes", "anti-aliased parallel stripes along an object-space axis", P_STRIPES, NPAR(P_STRIPES), ev_stripes},
    {"hazard", "diagonal two-colour hazard bands (yellow/black by default) with optional paint wear", P_HAZARD, NPAR(P_HAZARD), ev_hazard},
    {"dots", "anti-aliased dot pattern (square or hexagonal), optionally raised or dimpled", P_DOTS, NPAR(P_DOTS), ev_dots},
    {"wireframe_overlay", "draws the mesh's triangle (or quad) edges over the material: topology display, constant pixel or metric width", P_WIRE, NPAR(P_WIRE), ev_wireframe},
    {"normal_debug", "false-colour debug view: normals, facing ratio, UVs or front/back faces as emission", P_NDEBUG, NPAR(P_NDEBUG), ev_normal_debug},
    {"curvature_debug", "false-colour debug view of convex edges (green) and concave cavities (red) from the shared ray probes", P_CDEBUG, NPAR(P_CDEBUG), ev_curvature_debug},
    {"iridescent", "strong thin-film interference with swirling, draining thickness: soap bubbles, oil slicks, oxide films", P_IRID, NPAR(P_IRID), ev_iridescent},
    {"holographic", "diffraction-foil rainbow that shifts with view angle: linear, shattered-cell, concentric or dot-matrix gratings", P_HOLO, NPAR(P_HOLO), ev_holographic},
    {"pearlescent", "pearl / flip paint: face-to-edge colour shift with interference lustre, mica sparkle and clearcoat", P_PEARL, NPAR(P_PEARL), ev_pearlescent},
    {"mirror_ball", "disco ball: the surface is faceted into flat mirror tiles in latitude rows around the object centre", P_MBALL, NPAR(P_MBALL), ev_mirror_ball},
    {"glitter", "metallic flakes with random tilt and colour that sparkle under small lights", P_GLITTER, NPAR(P_GLITTER), ev_glitter},
    {"retroreflector", "retro-reflective sheeting: sends light back toward its source (safety tape, road signs), optional honeycomb cells", P_RETRO, NPAR(P_RETRO), ev_retro},
};
const SpProc *sp_procs_optics(int *count) { *count = NPAR(OPTICS); return OPTICS; }
