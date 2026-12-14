/* post.c - view transform and lens/film effects: linear HDR film -> 8-bit sRGB RGBA (owner: post).
 *
 * Order of operations (docs/POST.md describes every parameter):
 *   1 exposure        2^exposure, times the auto-exposure gain when auto_exposure is on
 *   2 white balance   temperature / tint
 *   3 bloom           soft-knee threshold, multi-scale gaussian pyramid, energy-conserving redistribution
 *   4 glare streaks   star filter on very bright pixels
 *   5 chromatic aberration (radial, grows with r^2)
 *   6 vignette        cos^4 law of a virtual lens (+ the true cos^4 of the camera with vignette_natural)
 *   7 tone mapping    agx | agx_punchy | agx_golden | aces | filmic | reinhard | neutral | linear
 *                     (contrast is a log-space pivot around mid-grey applied right before the tone curve)
 *   8 grading         saturation, lift / gain / gamma, split toning        (display-linear)
 *   9 sharpening      unsharp mask on perceptual luma, clamped to the local min/max (no halos)
 *  10 film grain      luminance dependent, deterministic by seed
 *  11 sRGB encoding with TPDF dithering from a low-discrepancy (blue-noise-like) pattern; straight alpha for PNG
 *
 * Keys beyond the PostSettings fields are parsed here by sp_post_parse_ext() into PostSettings.pp[] (0 = default).
 * Threads: render.threads (0 = all cores). 2.16 MP costs ~0.17 CPU-s plain, ~0.36 with bloom + CA + sharpen + grain.
 */
#include "setpiece.h"
#include "third_party/cJSON.h"
#include <pthread.h>
#include <unistd.h>

/* ---- pp[] slots (all: 0 = default) ---- */
enum {
    PP_LOOK = 0,            /* agx look: 0 from tonemap name, 1 punchy, 2 golden, 3 none */
    PP_GLARE_POINTS,        /* star points (even: 2,4,6,8); default 4 */
    PP_GLARE_ANGLE,         /* degrees */
    PP_GLARE_LENGTH,        /* streak length as a fraction of image height; default 0.12 */
    PP_VIG_NATURAL,         /* 1 = add the physical cos^4 falloff of the scene camera */
    PP_SPLIT_AMOUNT, PP_SPLIT_BALANCE,
    PP_SPLIT_SH, PP_SPLIT_SH_G, PP_SPLIT_SH_B, PP_SPLIT_HI, PP_SPLIT_HI_G, PP_SPLIT_HI_B,
    PP_SHARPEN_RADIUS,      /* px; default 1.0 */
    PP_GRAIN_SIZE,          /* px; default 1.0 */
    PP_GRAIN_SEED,
    PP_NO_DITHER,           /* 1 = plain rounding */
    PP_PREMULT,             /* 1 = premultiplied RGBA output */
    PP_WHITE_POINT,         /* reinhard white point; default 4.0 */
    PP_GAMMA,               /* midtone gamma offset in stops-ish: >0 brightens mids */
    PP_PARSED = 31
};

static void put_v3(float *dst, const cJSON *a) {
    if (!cJSON_IsArray(a) || cJSON_GetArraySize(a) < 3) return;
    for (int k = 0; k < 3; k++) { const cJSON *e = cJSON_GetArrayItem(a, k); dst[k] = cJSON_IsNumber(e) ? (float)e->valuedouble : 0; }
}
static float num(const cJSON *o, const char *key, float def) {
    const cJSON *e = cJSON_GetObjectItemCaseSensitive(o, key);
    return cJSON_IsNumber(e) ? (float)e->valuedouble : cJSON_IsBool(e) ? (float)cJSON_IsTrue(e) : def;
}
/* Extended "post" keys. Called by scene.c right after the standard keys; a host that fills PostSettings by hand can
   leave pp[] zeroed (all defaults) or set the slots above directly. */
void sp_post_parse_ext(PostSettings *ps, const void *post_json) {
    const cJSON *p = post_json;
    ps->pp[PP_PARSED] = 1;
    if (!p || !cJSON_IsObject(p)) return;
    const cJSON *lk = cJSON_GetObjectItemCaseSensitive(p, "look");
    if (cJSON_IsString(lk) && lk->valuestring) {
        const char *s = lk->valuestring;
        ps->pp[PP_LOOK] = !strcmp(s, "punchy") ? 1 : !strcmp(s, "golden") ? 2 : (!strcmp(s, "none") || !strcmp(s, "base")) ? 3 : 0;
        if (ps->pp[PP_LOOK] == 0 && s[0]) fprintf(stderr, "setpiece: post.look '%s' unknown (none|punchy|golden)\n", s);
    }
    ps->pp[PP_GLARE_POINTS] = num(p, "glare_points", 0); ps->pp[PP_GLARE_ANGLE] = num(p, "glare_angle", 0); ps->pp[PP_GLARE_LENGTH] = num(p, "glare_length", 0);
    ps->pp[PP_VIG_NATURAL] = num(p, "vignette_natural", 0);
    ps->pp[PP_SPLIT_AMOUNT] = num(p, "split_amount", 0); ps->pp[PP_SPLIT_BALANCE] = num(p, "split_balance", 0);
    put_v3(&ps->pp[PP_SPLIT_SH], cJSON_GetObjectItemCaseSensitive(p, "split_shadows"));
    put_v3(&ps->pp[PP_SPLIT_HI], cJSON_GetObjectItemCaseSensitive(p, "split_highlights"));
    if (ps->pp[PP_SPLIT_AMOUNT] == 0 && (cJSON_GetObjectItemCaseSensitive(p, "split_shadows") || cJSON_GetObjectItemCaseSensitive(p, "split_highlights"))
        && !cJSON_GetObjectItemCaseSensitive(p, "split_amount")) ps->pp[PP_SPLIT_AMOUNT] = 1;
    ps->pp[PP_SHARPEN_RADIUS] = num(p, "sharpen_radius", 0); ps->pp[PP_GRAIN_SIZE] = num(p, "grain_size", 0); ps->pp[PP_GRAIN_SEED] = num(p, "grain_seed", 0);
    ps->pp[PP_NO_DITHER] = num(p, "dither", 1) > 0 ? 0 : 1;
    ps->pp[PP_PREMULT] = num(p, "premultiply", 0); ps->pp[PP_WHITE_POINT] = num(p, "white_point", 0);
    ps->pp[PP_GAMMA] = num(p, "gamma", 0);
}
/* ---- threading ---- */
typedef void (*RowFn)(void *ctx, int y0, int y1);
typedef struct { RowFn fn; void *ctx; int h; int next; } Job;
static void *job_run(void *a) {
    Job *j = a;
    for (;;) { int y = __sync_fetch_and_add(&j->next, 16); if (y >= j->h) break; j->fn(j->ctx, y, y + 16 < j->h ? y + 16 : j->h); }
    return NULL;
}
static void par_rows(RowFn fn, void *ctx, int h, int nt) {
    Job j = {fn, ctx, h, 0}; pthread_t th[16]; int made = 0;
    if (nt > 16) nt = 16;
    for (int i = 0; i < nt - 1; i++) if (!pthread_create(&th[made], NULL, job_run, &j)) made++;
    job_run(&j);
    for (int i = 0; i < made; i++) pthread_join(th[i], NULL);
}

/* ---- colour science ---- */
static inline float lum3(const float *c) { return 0.2126f * c[0] + 0.7152f * c[1] + 0.0722f * c[2]; }
static inline float sat01(float x) { return x < 0 ? 0 : x > 1 ? 1 : x; }

/* linear sRGB colour of a black body (Kim et al. approximation of the Planckian locus), luminance-normalised */
static v3 blackbody_rgb(float T) {
    T = sp_clamp(T, 1667.0f, 25000.0f);
    double t = T, x, y;
    if (t < 4000) x = -0.2661239e9 / (t * t * t) - 0.2343589e6 / (t * t) + 0.8776956e3 / t + 0.179910;
    else x = -3.0258469e9 / (t * t * t) + 2.1070379e6 / (t * t) + 0.2226347e3 / t + 0.240390;
    if (t < 2222) y = -1.1063814 * x * x * x - 1.34811020 * x * x + 2.18555832 * x - 0.20219683;
    else if (t < 4000) y = -0.9549476 * x * x * x - 1.37418593 * x * x + 2.09137015 * x - 0.16748867;
    else y = 3.0817580 * x * x * x - 5.87338670 * x * x + 3.75112997 * x - 0.37001483;
    double X = x / y, Y = 1.0, Z = (1 - x - y) / y;
    v3 c = V3((float)(3.2404542 * X - 1.5371385 * Y - 0.4985314 * Z), (float)(-0.9692660 * X + 1.8760108 * Y + 0.0415560 * Z),
              (float)(0.0556434 * X - 0.2040259 * Y + 1.0572252 * Z));
    c = v3max(c, V3(1e-4f, 1e-4f, 1e-4f));
    return v3scale(c, 1.0f / v3lum(c));
}
/* temperature: |t| <= 10 is a look slider (+ warmer, - cooler; 1.0 ~ 100 mired); t >= 1000 is the camera white balance in
   kelvin (set it to the colour temperature of the lights to neutralise them). tint: + magenta, - green. */
static v3 wb_gains(float temperature, float tint) {
    v3 ref = blackbody_rgb(6504.0f), g = V3(1, 1, 1);
    if (temperature >= 1000.0f) { v3 c = blackbody_rgb(temperature); g = V3(ref.x / c.x, ref.y / c.y, ref.z / c.z); }
    else if (temperature != 0) {
        float mired = 1e6f / 6504.0f + 100.0f * sp_clamp(temperature, -10, 10);
        v3 c = blackbody_rgb(1e6f / sp_clamp(mired, 40.0f, 600.0f)); g = V3(c.x / ref.x, c.y / ref.y, c.z / ref.z);
    }
    g.y *= powf(2.0f, -0.35f * sp_clamp(tint, -4, 4));
    return v3scale(g, 1.0f / v3lum(g));
}

static inline float agx_sig(float x) {
    float x2 = x * x, x4 = x2 * x2;
    return 15.5f * x4 * x2 - 40.14f * x4 * x + 31.96f * x4 - 6.868f * x2 * x + 0.4298f * x2 + 0.1191f * x - 0.00232f;
}
/* AgX (Troy Sobotka), as shipped in Blender 4 / three.js: linear sRGB -> Rec.2020 -> inset matrix (primaries rotated and
   pulled toward the achromatic axis) -> log2 over [-12.47, +4.03] EV around mid-grey -> sigmoid -> look (ASC CDL)
   -> outset matrix -> 2.2 EOTF -> back to linear sRGB. Bright saturated colours bleach to white along a stable hue path. */
static inline void tm_agx(float *c, int look) {
    float r = c[0] > 0 ? c[0] : 0, g = c[1] > 0 ? c[1] : 0, b = c[2] > 0 ? c[2] : 0;
    float w[3] = {0.6274f * r + 0.3293f * g + 0.0433f * b, 0.0691f * r + 0.9195f * g + 0.0113f * b, 0.0164f * r + 0.0880f * g + 0.8956f * b};
    float v[3] = {0.856627153315983f * w[0] + 0.0951212405381588f * w[1] + 0.0482516061458583f * w[2],
                  0.137318972929847f * w[0] + 0.761241990602591f * w[1] + 0.101439036467562f * w[2],
                  0.11189821299995f * w[0] + 0.0767994186031903f * w[1] + 0.811302368396859f * w[2]};
    for (int k = 0; k < 3; k++) {
        float l = (log2f(v[k] > 1e-10f ? v[k] : 1e-10f) + 12.47393f) * (1.0f / 16.5f);
        v[k] = sat01(agx_sig(sat01(l)));
    }
    if (look == 1 || look == 2) {   /* ASC CDL in the display-encoded domain: punchy (power 1.35, sat 1.4), golden (slope 1/.9/.5, power .8, sat 1.3) */
        static const float SL[3][3] = {{1, 1, 1}, {1, 1, 1}, {1.0f, 0.9f, 0.5f}};
        float pw = look == 1 ? 1.35f : 0.8f, st = look == 1 ? 1.4f : 1.3f;
        for (int k = 0; k < 3; k++) v[k] = powf(v[k] * SL[look][k], pw);
        float y = lum3(v);
        for (int k = 0; k < 3; k++) { v[k] = y + st * (v[k] - y); if (v[k] < 0) v[k] = 0; }
    }
    float o[3] = {1.1271005818144368f * v[0] - 0.11060664309660323f * v[1] - 0.016493938717834573f * v[2],
                  -0.1413297634984383f * v[0] + 1.157823702216272f * v[1] - 0.016493938717834257f * v[2],
                  -0.14132976349843826f * v[0] - 0.11060664309660294f * v[1] + 1.2519364065950405f * v[2]};
    for (int k = 0; k < 3; k++) o[k] = powf(o[k] > 0 ? o[k] : 0, 2.2f);
    c[0] = sat01(1.6605f * o[0] - 0.5876f * o[1] - 0.0728f * o[2]);
    c[1] = sat01(-0.1246f * o[0] + 1.1329f * o[1] - 0.0083f * o[2]);
    c[2] = sat01(-0.0182f * o[0] - 0.1006f * o[1] + 1.1187f * o[2]);
}
/* ACES: Stephen Hill's RRT+ODT fit with the sRGB->AP1-ish input and output matrices; 1/0.6 pre-gain so mid-grey matches */
static inline void tm_aces(float *c) {
    float r = c[0] / 0.6f, g = c[1] / 0.6f, b = c[2] / 0.6f;
    float v[3] = {0.59719f * r + 0.35458f * g + 0.04823f * b, 0.07600f * r + 0.90834f * g + 0.01566f * b, 0.02840f * r + 0.13383f * g + 0.83777f * b};
    for (int k = 0; k < 3; k++) { float x = v[k] > 0 ? v[k] : 0; v[k] = (x * (x + 0.0245786f) - 0.000090537f) / (x * (0.983729f * x + 0.4329510f) + 0.238081f); }
    c[0] = sat01(1.60475f * v[0] - 0.53108f * v[1] - 0.07367f * v[2]);
    c[1] = sat01(-0.10208f * v[0] + 1.10813f * v[1] - 0.00605f * v[2]);
    c[2] = sat01(-0.00327f * v[0] - 0.07276f * v[1] + 1.07602f * v[2]);
}
static inline float hable(float x) {
    const float A = 0.22f, B = 0.30f, C = 0.10f, D = 0.20f, E = 0.01f, F = 0.30f;
    return ((x * (A * x + C * B) + D * E) / (x * (A * x + B) + D * F)) - E / F;
}
static inline void tm_filmic(float *c) {   /* Hable / Uncharted 2, white point 11.2, per channel */
    const float iw = 1.0f / 0.86728f;      /* 1 / hable(11.2) */
    for (int k = 0; k < 3; k++) c[k] = sat01(hable((c[k] > 0 ? c[k] : 0) * 2.0f) * iw);
}
static inline void tm_reinhard(float *c, float wp) {   /* extended Reinhard on luminance: hue preserving, then soft gamut clip */
    for (int k = 0; k < 3; k++) if (c[k] < 0) c[k] = 0;
    float L = lum3(c); if (L <= 1e-9f) { c[0] = c[1] = c[2] = 0; return; }
    float Ld = L * (1.0f + L / (wp * wp)) / (1.0f + L), s = Ld / L;
    c[0] *= s; c[1] *= s; c[2] *= s;
    float m = fmaxf(c[0], fmaxf(c[1], c[2]));
    if (m > 1.0f) { float Y = lum3(c) < 1 ? lum3(c) : 1, t = (1.0f - Y) / (m - Y + 1e-9f); for (int k = 0; k < 3; k++) c[k] = Y + (c[k] - Y) * t; }
    for (int k = 0; k < 3; k++) c[k] = sat01(c[k]);
}
static inline void tm_neutral(float *c) {   /* Khronos PBR Neutral: colour-exact up to 0.76, then a hue-preserving shoulder */
    for (int k = 0; k < 3; k++) if (c[k] < 0) c[k] = 0;
    const float start = 0.8f - 0.04f, desat = 0.15f;
    float x = fminf(c[0], fminf(c[1], c[2])), off = x < 0.08f ? x - 6.25f * x * x : 0.04f;
    c[0] -= off; c[1] -= off; c[2] -= off;
    float peak = fmaxf(c[0], fmaxf(c[1], c[2]));
    if (peak >= start) {
        float d = 1.0f - start, np = 1.0f - d * d / (peak + d - start), s = np / peak;
        float g = 1.0f - 1.0f / (desat * (peak - np) + 1.0f);
        for (int k = 0; k < 3; k++) c[k] = c[k] * s + (np - c[k] * s) * g;
    }
    for (int k = 0; k < 3; k++) c[k] = sat01(c[k]);
}

static inline uint32_t hash_u32(uint32_t x, uint32_t y, uint32_t s) {
    uint32_t h = x * 0x9E3779B1u ^ (y * 0x85EBCA77u + 0x165667B1u) ^ (s * 0xC2B2AE3Du);
    h ^= h >> 15; h *= 0x2C1B3C6Du; h ^= h >> 12; h *= 0x297A2D39u; h ^= h >> 15; return h;
}
static inline float hash_tri(uint32_t x, uint32_t y, uint32_t s) {   /* triangular noise in (-1, 1) */
    uint32_t h = hash_u32(x, y, s);
    return ((h & 0xFFFF) + (h >> 16)) * (1.0f / 65535.0f) - 1.0f;
}

/* ---- context ---- */
typedef struct {
    const Scene *sc; const Film *film; const PostSettings *ps; unsigned char *out;
    int w, h, nt, transparent, mode, look, premult, dither;
    float scale; v3 wb;
    float *img, *tmp;                 /* w*h*3 working buffers */
    float *luma, *lblur, *ltmp;       /* sharpening */
    float contrast, saturation, gamma, wp;
    float vig, vig_nat; int do_split; v3 split_sh, split_hi; float split_amount, split_balance;
    float ca;
    float bloom, thr, knee; const float *bl; int bw, bh;      /* bloom layer (half res) */
    float glare, gthr; const float *gl;
    float sharpen, grain, grain_size; uint32_t seed;
    float srgb_lut[4097];
    int sh_rad; float sh_k[16];
} PC;

static inline float bright_w(float L, float thr, float knee) {   /* fraction of a pixel above the soft threshold */
    if (L <= 1e-9f) return 0;
    float s = L - thr + knee; s = s < 0 ? 0 : s > 2 * knee ? 2 * knee : s; s = s * s / (4 * knee + 1e-6f);
    float v = L - thr > s ? L - thr : s;
    return v > 0 ? v / L : 0;
}
static inline void bilin3(const float *im, int w, int h, float x, float y, float *o) {
    x = x < 0 ? 0 : x > w - 1 ? (float)(w - 1) : x; y = y < 0 ? 0 : y > h - 1 ? (float)(h - 1) : y;
    int x0 = (int)x, y0 = (int)y, x1 = x0 + 1 < w ? x0 + 1 : x0, y1 = y0 + 1 < h ? y0 + 1 : y0; float fx = x - x0, fy = y - y0;
    const float *a = im + 3 * ((size_t)y0 * w + x0), *b = im + 3 * ((size_t)y0 * w + x1), *c = im + 3 * ((size_t)y1 * w + x0), *d = im + 3 * ((size_t)y1 * w + x1);
    for (int k = 0; k < 3; k++) o[k] = (a[k] * (1 - fx) + b[k] * fx) * (1 - fy) + (c[k] * (1 - fx) + d[k] * fx) * fy;
}

static void rows_expose(void *ctx, int y0, int y1) {
    PC *P = ctx; const float *b = P->film->beauty; float sx = P->scale * P->wb.x, sy = P->scale * P->wb.y, sz = P->scale * P->wb.z;
    for (size_t i = (size_t)y0 * P->w; i < (size_t)y1 * P->w; i++) {
        float r = b[3 * i], g = b[3 * i + 1], bb = b[3 * i + 2];
        if (!(r == r) || !(g == g) || !(bb == bb) || r > 1e18f || g > 1e18f || bb > 1e18f) r = g = bb = 0;
        P->img[3 * i] = (r > 0 ? r : 0) * sx; P->img[3 * i + 1] = (g > 0 ? g : 0) * sy; P->img[3 * i + 2] = (bb > 0 ? bb : 0) * sz;
    }
}

/* separable 5-tap binomial blur of a w*h*3 image (tmp same size) */
static void blur5(float *im, float *tmp, int w, int h) {
    static const float K[5] = {1 / 16.0f, 4 / 16.0f, 6 / 16.0f, 4 / 16.0f, 1 / 16.0f};
    for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
        float s[3] = {0, 0, 0};
        for (int d = -2; d <= 2; d++) { int xx = x + d; xx = xx < 0 ? 0 : xx >= w ? w - 1 : xx; const float *p = im + 3 * ((size_t)y * w + xx); s[0] += K[d + 2] * p[0]; s[1] += K[d + 2] * p[1]; s[2] += K[d + 2] * p[2]; }
        float *o = tmp + 3 * ((size_t)y * w + x); o[0] = s[0]; o[1] = s[1]; o[2] = s[2];
    }
    for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
        float s[3] = {0, 0, 0};
        for (int d = -2; d <= 2; d++) { int yy = y + d; yy = yy < 0 ? 0 : yy >= h ? h - 1 : yy; const float *p = tmp + 3 * ((size_t)yy * w + x); s[0] += K[d + 2] * p[0]; s[1] += K[d + 2] * p[1]; s[2] += K[d + 2] * p[2]; }
        float *o = im + 3 * ((size_t)y * w + x); o[0] = s[0]; o[1] = s[1]; o[2] = s[2];
    }
}
static void down2(const float *src, int w, int h, float *dst, int dw, int dh) {
    for (int y = 0; y < dh; y++) for (int x = 0; x < dw; x++) {
        int x0 = 2 * x, y0 = 2 * y, x1 = x0 + 1 < w ? x0 + 1 : x0, y1 = y0 + 1 < h ? y0 + 1 : y0;
        const float *a = src + 3 * ((size_t)y0 * w + x0), *b = src + 3 * ((size_t)y0 * w + x1), *c = src + 3 * ((size_t)y1 * w + x0), *d = src + 3 * ((size_t)y1 * w + x1);
        float *o = dst + 3 * ((size_t)y * dw + x);
        for (int k = 0; k < 3; k++) o[k] = 0.25f * (a[k] + b[k] + c[k] + d[k]);
    }
}

/* Builds the half-resolution bloom layer (weights sum to 1) and, when requested, the glare-streak layer. */
static void build_bloom(PC *P, float **bloom_out, float **glare_out) {
    const PostSettings *ps = P->ps; int w = P->w, h = P->h, bw = (w + 1) / 2, bh = (h + 1) / 2;
    P->bw = bw; P->bh = bh;
    float *l0 = calloc((size_t)bw * bh * 3, sizeof(float)), *g0 = P->glare > 0 ? calloc((size_t)bw * bh * 3, sizeof(float)) : NULL;
    if (!l0) return;
    for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
        const float *c = P->img + 3 * ((size_t)y * w + x); float L = lum3(c);
        if (L <= P->thr - P->knee) continue;
        float *o = l0 + 3 * ((size_t)(y / 2) * bw + x / 2);
        float bwt = 0.25f * bright_w(L, P->thr, P->knee);
        o[0] += c[0] * bwt; o[1] += c[1] * bwt; o[2] += c[2] * bwt;
        if (g0 && L > P->gthr) { float gw = 0.25f * (L - P->gthr) / L; float *q = g0 + 3 * ((size_t)(y / 2) * bw + x / 2); q[0] += c[0] * gw; q[1] += c[1] * gw; q[2] += c[2] * gw; }
    }
    if (P->bloom > 0) {
        float rpx = sp_clamp(ps->bloom_radius > 0 ? ps->bloom_radius : 0.02f, 0.001f, 0.5f) * (float)h;
        int L = (int)ceilf(log2f(fmaxf(rpx * 0.5f, 1.0f))) + 1; L = L < 1 ? 1 : L > 8 ? 8 : L;
        float *lv[8]; int lw[8], lh[8]; lv[0] = l0; lw[0] = bw; lh[0] = bh;
        float *tmp = malloc((size_t)bw * bh * 3 * sizeof(float));
        int n = 1;
        for (int l = 0; l < L && tmp; l++) {
            blur5(lv[l], tmp, lw[l], lh[l]);
            if (l + 1 < L && lw[l] > 4 && lh[l] > 4) {
                lw[l + 1] = (lw[l] + 1) / 2; lh[l + 1] = (lh[l] + 1) / 2; lv[l + 1] = malloc((size_t)lw[l + 1] * lh[l + 1] * 3 * sizeof(float));
                if (!lv[l + 1]) break;
                down2(lv[l], lw[l], lh[l], lv[l + 1], lw[l + 1], lh[l + 1]); n = l + 2;
            } else break;
        }
        float wsum = 0, wt[8]; for (int l = 0; l < n; l++) { wt[l] = powf(0.78f, (float)l); wsum += wt[l]; }
        for (int l = n - 1; l >= 0; l--) {   /* coarse to fine: level = w*level + upsample(coarser) */
            float k = wt[l] / wsum; size_t cnt = (size_t)lw[l] * lh[l];
            if (l == n - 1) { for (size_t i = 0; i < cnt * 3; i++) lv[l][i] *= k; continue; }
            float sxr = (float)lw[l + 1] / lw[l], syr = (float)lh[l + 1] / lh[l];
            for (int y = 0; y < lh[l]; y++) for (int x = 0; x < lw[l]; x++) {
                float up[3]; bilin3(lv[l + 1], lw[l + 1], lh[l + 1], (x + 0.5f) * sxr - 0.5f, (y + 0.5f) * syr - 0.5f, up);
                float *o = lv[l] + 3 * ((size_t)y * lw[l] + x); o[0] = o[0] * k + up[0]; o[1] = o[1] * k + up[1]; o[2] = o[2] * k + up[2];
            }
            free(lv[l + 1]);
        }
        free(tmp);
        *bloom_out = l0;
    }
    if (g0) {   /* star filter: 3 passes of 7 taps with geometrically growing spacing along each streak line */
        int pts = (int)(ps->pp[PP_GLARE_POINTS] + 0.5f); if (pts <= 0) pts = 4; pts = pts < 2 ? 2 : pts > 16 ? 16 : pts; int nd = (pts + 1) / 2;
        float len = (ps->pp[PP_GLARE_LENGTH] > 0 ? sp_clamp(ps->pp[PP_GLARE_LENGTH], 0.005f, 1.0f) : 0.12f) * (float)bh;
        float base = len / 63.0f, ang0 = ps->pp[PP_GLARE_ANGLE] * 0.017453292f;
        size_t cnt = (size_t)bw * bh * 3; float *acc = calloc(cnt, sizeof(float)), *a = malloc(cnt * sizeof(float)), *b = malloc(cnt * sizeof(float));
        if (acc && a && b) {
            for (int d = 0; d < nd; d++) {
                float ang = ang0 + 3.14159265f * (float)d / (float)nd, dx = cosf(ang), dy = -sinf(ang);
                memcpy(a, g0, cnt * sizeof(float));
                for (int pass = 0; pass < 3; pass++) {
                    float step = base * powf(4.0f, (float)pass), kw[4], ks = 0;
                    for (int s = 0; s < 4; s++) { kw[s] = powf(0.5f, (float)s); ks += s ? 2 * kw[s] : kw[s]; }   /* exponential taper at every scale */
                    for (int y = 0; y < bh; y++) for (int x = 0; x < bw; x++) {
                        float sum[3] = {0, 0, 0}, t[3];
                        for (int s = -3; s <= 3; s++) { bilin3(a, bw, bh, x + dx * step * s, y + dy * step * s, t); float k = kw[s < 0 ? -s : s]; sum[0] += k * t[0]; sum[1] += k * t[1]; sum[2] += k * t[2]; }
                        float *o = b + 3 * ((size_t)y * bw + x); o[0] = sum[0] / ks; o[1] = sum[1] / ks; o[2] = sum[2] / ks;
                    }
                    float *sw = a; a = b; b = sw;
                }
                for (size_t i = 0; i < cnt; i++) acc[i] += a[i] / (float)nd;
            }
            *glare_out = acc; acc = NULL;
        }
        free(acc); free(a); free(b); free(g0);
    }
    if (!*bloom_out) free(l0);
}

/* bloom / glare composite + chromatic aberration: img -> tmp */
static void rows_lens(void *ctx, int y0, int y1) {
    PC *P = ctx; int w = P->w, h = P->h; float cx = 0.5f * (w - 1), cy = 0.5f * (h - 1), ir2 = 1.0f / (cx * cx + cy * cy + 1e-6f);
    float sxr = (float)P->bw / w, syr = (float)P->bh / h;
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        size_t i = (size_t)y * w + x; float c[3];
        if (P->ca != 0) {
            float dx = x - cx, dy = y - cy, r2 = (dx * dx + dy * dy) * ir2, k = P->ca * r2, t[3];
            bilin3(P->img, w, h, cx + dx * (1 + k), cy + dy * (1 + k), t); c[0] = t[0];
            c[1] = P->img[3 * i + 1];
            bilin3(P->img, w, h, cx + dx * (1 - k), cy + dy * (1 - k), t); c[2] = t[2];
        } else { c[0] = P->img[3 * i]; c[1] = P->img[3 * i + 1]; c[2] = P->img[3 * i + 2]; }
        if (P->bl) {
            float b[3]; bilin3(P->bl, P->bw, P->bh, (x + 0.5f) * sxr - 0.5f, (y + 0.5f) * syr - 0.5f, b);
            float keep = 1.0f - P->bloom * bright_w(lum3(c), P->thr, P->knee);    /* energy moved out of the core */
            for (int k = 0; k < 3; k++) c[k] = c[k] * keep + P->bloom * b[k];
        }
        if (P->gl) { float g[3]; bilin3(P->gl, P->bw, P->bh, (x + 0.5f) * sxr - 0.5f, (y + 0.5f) * syr - 0.5f, g); for (int k = 0; k < 3; k++) c[k] += P->glare * g[k]; }
        P->tmp[3 * i] = c[0]; P->tmp[3 * i + 1] = c[1]; P->tmp[3 * i + 2] = c[2];
    }
}

/* vignette, un-premultiply, contrast, tone map, grade -> display-linear in img */
static void rows_tone(void *ctx, int y0, int y1) {
    PC *P = ctx; int w = P->w, h = P->h; float cx = 0.5f * (w - 1), cy = 0.5f * (h - 1), ir2 = 1.0f / (cx * cx + cy * cy + 1e-6f);
    const PostSettings *ps = P->ps; float thf = P->sc->cam.tan_half_fov / (0.5f * (float)h);
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        size_t i = (size_t)y * w + x; float *c = P->img + 3 * i;
        if (P->vig != 0 || P->vig_nat > 0) {
            float dx = x - cx, dy = y - cy, r2 = (dx * dx + dy * dy), f = 1;
            if (P->vig > 0) { float t = 1.0f + P->vig * r2 * ir2; f = 1.0f / (t * t); }
            else if (P->vig < 0) { float t = 1.0f - P->vig * r2 * ir2; f = t; }
            if (P->vig_nat > 0) { float t = 1.0f + r2 * thf * thf; f *= 1.0f / (t * t); }
            c[0] *= f; c[1] *= f; c[2] *= f;
        }
        if (P->transparent) { float a = P->film->alpha[i]; if (a > 1e-4f && a < 1.0f) { float ia = 1.0f / a; c[0] *= ia; c[1] *= ia; c[2] *= ia; } }
        if (P->contrast != 1.0f) {
            float L = lum3(c);
            if (L > 1e-7f) { float s = 0.18f * powf(L / 0.18f, P->contrast) / L; c[0] *= s; c[1] *= s; c[2] *= s; }
        }
        switch (P->mode) {
            case 0: c[0] = sat01(c[0]); c[1] = sat01(c[1]); c[2] = sat01(c[2]); break;
            case 1: tm_aces(c); break;
            case 2: tm_filmic(c); break;
            case 3: tm_reinhard(c, P->wp); break;
            case 4: tm_neutral(c); break;
            default: tm_agx(c, P->look); break;
        }
        if (P->saturation != 1.0f) { float Y = lum3(c); for (int k = 0; k < 3; k++) c[k] = Y + (c[k] - Y) * P->saturation; }
        const float lift[3] = {ps->lift.x, ps->lift.y, ps->lift.z}, gain[3] = {ps->gain.x, ps->gain.y, ps->gain.z};
        for (int k = 0; k < 3; k++) { float v = c[k] < 0 ? 0 : c[k]; v = gain[k] * (v + lift[k] * (1.0f - v)); c[k] = v < 0 ? 0 : v; }
        if (P->gamma != 1.0f) for (int k = 0; k < 3; k++) c[k] = powf(c[k], P->gamma);
        if (P->do_split) {
            float Y = sqrtf(sat01(lum3(c))), piv = 0.5f + 0.4f * P->split_balance;
            float ws = (1.0f - sp_smoothstep(0.0f, piv + 0.15f, Y)) * sqrtf(Y) * 2.0f, wh = sp_smoothstep(piv - 0.15f, 1.0f, Y) * Y;
            float lin = lum3(c) * 0.6f + 0.08f * Y;
            c[0] += P->split_amount * lin * (ws * P->split_sh.x + wh * P->split_hi.x);
            c[1] += P->split_amount * lin * (ws * P->split_sh.y + wh * P->split_hi.y);
            c[2] += P->split_amount * lin * (ws * P->split_sh.z + wh * P->split_hi.z);
        }
        c[0] = sat01(c[0]); c[1] = sat01(c[1]); c[2] = sat01(c[2]);
    }
}

static void rows_luma(void *ctx, int y0, int y1) {
    PC *P = ctx; for (size_t i = (size_t)y0 * P->w; i < (size_t)y1 * P->w; i++) P->luma[i] = sqrtf(lum3(P->img + 3 * i));
}
static void rows_blur_h(void *ctx, int y0, int y1) {
    PC *P = ctx; int w = P->w, r = P->sh_rad;
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        float s = 0; for (int d = -r; d <= r; d++) { int xx = x + d; xx = xx < 0 ? 0 : xx >= w ? w - 1 : xx; s += P->sh_k[d < 0 ? -d : d] * P->luma[(size_t)y * w + xx]; }
        P->ltmp[(size_t)y * w + x] = s;
    }
}
static void rows_blur_v(void *ctx, int y0, int y1) {
    PC *P = ctx; int w = P->w, h = P->h, r = P->sh_rad;
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        float s = 0; for (int d = -r; d <= r; d++) { int yy = y + d; yy = yy < 0 ? 0 : yy >= h ? h - 1 : yy; s += P->sh_k[d < 0 ? -d : d] * P->ltmp[(size_t)yy * w + x]; }
        P->lblur[(size_t)y * w + x] = s;
    }
}
static void rows_sharpen(void *ctx, int y0, int y1) {
    PC *P = ctx; int w = P->w, h = P->h;
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        size_t i = (size_t)y * w + x; float Y = P->luma[i]; if (Y < 1e-4f) continue;
        float d = Y - P->lblur[i], ad = fabsf(d);
        d *= ad / (ad + 0.004f);                                     /* coring: leave grain-level detail alone */
        float lo = Y, hi = Y;
        for (int dy = -1; dy <= 1; dy++) { int yy = y + dy; if (yy < 0 || yy >= h) continue;
            for (int dx = -1; dx <= 1; dx++) { int xx = x + dx; if (xx < 0 || xx >= w) continue; float v = P->luma[(size_t)yy * w + xx]; lo = v < lo ? v : lo; hi = v > hi ? v : hi; } }
        float m = 0.15f * (hi - lo), Yn = Y + P->sharpen * 1.5f * d;
        Yn = Yn < lo - m ? lo - m : Yn > hi + m ? hi + m : Yn;       /* halo limit: stay inside the local range (+15 %) */
        if (Yn < 0) Yn = 0;
        float s = (Yn / Y) * (Yn / Y); float *c = P->img + 3 * i;
        c[0] = sat01(c[0] * s); c[1] = sat01(c[1] * s); c[2] = sat01(c[2] * s);
    }
}

static inline float srgb_enc(const PC *P, float x) {
    x = !(x > 0) ? 0 : x > 1 ? 4096.0f : x * 4096.0f;   /* tests: NaN-safe (a NaN pixel from extreme grades became (int)NaN = INT_MIN: out-of-bounds LUT read, SIGSEGV) */
    int i = (int)x; if (i > 4095) i = 4095; float f = x - (float)i;
    return P->srgb_lut[i] + (P->srgb_lut[i + 1] - P->srgb_lut[i]) * f;
}
static inline float grain_at(const PC *P, int x, int y, uint32_t ch) {
    if (P->grain_size <= 1.01f) return hash_tri((uint32_t)x, (uint32_t)y, P->seed + ch);
    float fx = (float)x / P->grain_size, fy = (float)y / P->grain_size; int ix = (int)fx, iy = (int)fy; fx -= ix; fy -= iy;
    fx = fx * fx * (3 - 2 * fx); fy = fy * fy * (3 - 2 * fy);
    float a = hash_tri(ix, iy, P->seed + ch), b = hash_tri(ix + 1, iy, P->seed + ch), c = hash_tri(ix, iy + 1, P->seed + ch), d = hash_tri(ix + 1, iy + 1, P->seed + ch);
    return ((a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy) * 1.6f;
}
static void rows_encode(void *ctx, int y0, int y1) {
    PC *P = ctx; int w = P->w;
    for (int y = y0; y < y1; y++) for (int x = 0; x < w; x++) {
        size_t i = (size_t)y * w + x; const float *c = P->img + 3 * i; float e[3] = {srgb_enc(P, c[0]), srgb_enc(P, c[1]), srgb_enc(P, c[2])};
        float a = P->transparent ? sat01(P->film->alpha[i]) : 1.0f;
        if (P->grain > 0) {
            float Y = lum3(e), amp = P->grain * 0.10f * (0.25f + 0.75f * sqrtf(sat01(4.0f * Y * (1.0f - Y)))) * (0.35f + 0.65f * (1.0f - Y));
            float g = grain_at(P, x, y, 0);
            for (int k = 0; k < 3; k++) e[k] = sat01(e[k] + amp * (0.8f * g + 0.2f * grain_at(P, x, y, 11u + (uint32_t)k)));
        }
        if (P->premult) { e[0] *= a; e[1] *= a; e[2] *= a; }
        else if (P->transparent && a <= 1e-4f) { e[0] = e[1] = e[2] = 0; }
        unsigned char *o = P->out + 4 * i;
        for (int k = 0; k < 3; k++) {
            float v = e[k] * 255.0f;
            if (P->dither) {   /* TPDF dither, +-1 LSB, from the R2 low-discrepancy lattice (blue-noise-like, no visible pattern) */
                float u = (float)x * 0.7548776662f + (float)y * 0.5698402910f + (float)k * 0.3819660113f; u -= floorf(u);
                float t = u < 0.5f ? sqrtf(2.0f * u) - 1.0f : 1.0f - sqrtf(2.0f - 2.0f * u);
                if (v > 0.0f && v < 255.0f) v += t;
            }
            int q = (int)(v + 0.5f); o[k] = (unsigned char)(q < 0 ? 0 : q > 255 ? 255 : q);
        }
        o[3] = (unsigned char)(a * 255.0f + 0.5f);
    }
}

/* Auto exposure: gain that puts the trimmed log-average luminance of the subject pixels on `key`, capped so that the
   97th percentile stays below ~3 (scene-linear, i.e. just under display white for every tone curve). */
static float auto_gain(const Film *f, float key) {
    size_t n = (size_t)f->w * f->h; enum { NB = 512 }; double hist[NB]; const float lo = -24.0f, hi = 16.0f, sc = NB / (hi - lo);
    for (int pass = 0; pass < 2; pass++) {
        memset(hist, 0, sizeof hist); double cnt = 0;
        for (size_t i = 0; i < n; i++) {
            if (f->alpha[i] < 0.5f) continue;
            if (pass == 0 && !(f->depth[i] > 0)) continue;       /* first try: geometry only (background / sky excluded) */
            float L = lum3(f->beauty + 3 * i); if (!(L > 1e-7f) || L > 1e18f) continue;
            int b = (int)((log2f(L) - lo) * sc); b = b < 0 ? 0 : b >= NB ? NB - 1 : b; hist[b] += 1; cnt += 1;
        }
        if (cnt < 0.005 * (double)n) continue;
        double acc = 0, s = 0, c = 0, p97 = hi;
        int got = 0;
        for (int b = 0; b < NB; b++) {
            double v = lo + (b + 0.5) / sc, a0 = acc; acc += hist[b];
            double in = fmin(acc, 0.98 * cnt) - fmax(a0, 0.03 * cnt);   /* trim 3 % darkest, 2 % brightest */
            if (in > 0) { s += in * v; c += in; }
            if (!got && acc >= 0.97 * cnt) { p97 = v; got = 1; }
        }
        if (c <= 0) continue;
        double g = key / pow(2.0, s / c), cap = (key / 0.18) * 3.0 / pow(2.0, p97);
        if (g > cap) g = cap;
        return (float)sp_clamp((float)g, 1e-6f, 1e6f);
    }
    return 1.0f;
}

void sp_post(const Scene *sc, const Film *film, unsigned char *out) {
    const PostSettings *ps = &sc->post;   /* extended keys were stored in ps->pp[] by sp_post_parse_ext (called from scene.c) */
    int w = film->w, h = film->h; size_t n = (size_t)w * h;
    PC *P = calloc(1, sizeof(PC)); if (!P) return;
    P->sc = sc; P->film = film; P->ps = ps; P->out = out; P->w = w; P->h = h;
    P->nt = sc->rs.threads > 0 ? sc->rs.threads : (int)sysconf(_SC_NPROCESSORS_ONLN); if (P->nt < 1) P->nt = 1;
    P->transparent = sc->env.bg_mode == 3 || sc->rs.transparent_bg;
    P->img = malloc(n * 3 * sizeof(float));
    if (!P->img) { fprintf(stderr, "setpiece: post: out of memory\n"); memset(out, 0, n * 4); free(P); return; }

    /* tone curve + look */
    const char *tm = ps->tonemap; P->look = 0;
    if (!strncmp(tm, "agx", 3) || !tm[0]) { P->mode = 5; if (strstr(tm, "punchy")) P->look = 1; else if (strstr(tm, "golden")) P->look = 2; }
    else if (!strcmp(tm, "linear") || !strcmp(tm, "none") || !strcmp(tm, "standard")) P->mode = 0;
    else if (!strcmp(tm, "aces")) P->mode = 1;
    else if (!strcmp(tm, "filmic") || !strcmp(tm, "hable")) P->mode = 2;
    else if (!strcmp(tm, "reinhard")) P->mode = 3;
    else if (!strcmp(tm, "neutral") || !strcmp(tm, "khronos_neutral") || !strcmp(tm, "pbr_neutral")) P->mode = 4;
    else { fprintf(stderr, "setpiece: unknown tonemap '%s', using agx (agx|agx_punchy|agx_golden|aces|filmic|reinhard|neutral|linear)\n", tm); P->mode = 5; }
    { int l = (int)(ps->pp[PP_LOOK] + 0.5f); if (l == 1 || l == 2) P->look = l; else if (l == 3) P->look = 0; }

    /* 1-2 exposure + white balance */
    P->scale = powf(2.0f, sp_clamp(ps->exposure_ev, -30, 30));
    if (ps->auto_exposure) { float g = auto_gain(film, ps->auto_key > 0 ? ps->auto_key : 0.18f); P->scale *= g; fprintf(stderr, "setpiece: auto exposure %+.2f EV\n", log2f(g)); }
    P->wb = wb_gains(ps->temperature, ps->tint);
    par_rows(rows_expose, P, h, P->nt);

    /* 3-5 bloom, glare, chromatic aberration */
    P->bloom = sp_clamp(ps->bloom, 0, 1); P->thr = ps->bloom_threshold > 0 ? ps->bloom_threshold : 1.0f; P->knee = 0.5f * P->thr;
    P->glare = sp_clamp(ps->glare_streaks, 0, 8); P->gthr = 8.0f * P->thr;   /* streaks only from pixels 3 stops above the bloom threshold */
    P->ca = sp_clamp(ps->chromatic_aberration, -8, 8) * 0.003f;
    float *bl = NULL, *gl = NULL;
    if (P->bloom > 0 || P->glare > 0) build_bloom(P, &bl, &gl);
    P->bl = bl; P->gl = gl;
    if (bl || gl || P->ca != 0) {
        P->tmp = malloc(n * 3 * sizeof(float));
        if (P->tmp) { par_rows(rows_lens, P, h, P->nt); float *t = P->img; P->img = P->tmp; P->tmp = t; }
    }
    free(bl); free(gl); free(P->tmp); P->tmp = NULL;

    /* 6-8 vignette, tone map, grade */
    P->contrast = ps->contrast > 0 ? sp_clamp(ps->contrast, 0.1f, 4.0f) : 1.0f;
    P->saturation = sp_clamp(ps->saturation, 0, 4);
    P->gamma = powf(2.0f, -sp_clamp(ps->pp[PP_GAMMA] + ps->gamma_lift, -3, 3));
    P->wp = ps->pp[PP_WHITE_POINT] > 0 ? ps->pp[PP_WHITE_POINT] : 4.0f;
    P->vig = sp_clamp(ps->vignette, -2, 8); P->vig_nat = ps->pp[PP_VIG_NATURAL];
    P->split_amount = sp_clamp(ps->pp[PP_SPLIT_AMOUNT], 0, 4);
    if (P->split_amount > 0) {
        v3 s = V3(ps->pp[PP_SPLIT_SH], ps->pp[PP_SPLIT_SH_G], ps->pp[PP_SPLIT_SH_B]), hl = V3(ps->pp[PP_SPLIT_HI], ps->pp[PP_SPLIT_HI_G], ps->pp[PP_SPLIT_HI_B]);
        float ls = v3lum(s), lh = v3lum(hl);   /* zero-luminance chroma vectors: toning shifts colour, not brightness */
        P->split_sh = ls > 0 ? v3sub(v3scale(s, 1.0f / ls), V3(1, 1, 1)) : V3(0, 0, 0);
        P->split_hi = lh > 0 ? v3sub(v3scale(hl, 1.0f / lh), V3(1, 1, 1)) : V3(0, 0, 0);
        P->split_balance = sp_clamp(ps->pp[PP_SPLIT_BALANCE], -1, 1); P->do_split = 1;
    }
    par_rows(rows_tone, P, h, P->nt);

    /* 9 sharpen */
    P->sharpen = sp_clamp(ps->sharpen, 0, 4);
    if (P->sharpen > 0) {
        P->luma = malloc(n * sizeof(float)); P->lblur = malloc(n * sizeof(float)); P->ltmp = malloc(n * sizeof(float));
        if (P->luma && P->lblur && P->ltmp) {
            float sg = ps->pp[PP_SHARPEN_RADIUS] > 0 ? sp_clamp(ps->pp[PP_SHARPEN_RADIUS], 0.3f, 5.0f) : 1.0f;
            P->sh_rad = (int)ceilf(2.5f * sg); if (P->sh_rad > 15) P->sh_rad = 15;
            float ks = 0; for (int d = 0; d <= P->sh_rad; d++) { P->sh_k[d] = expf(-0.5f * (float)(d * d) / (sg * sg)); ks += d ? 2 * P->sh_k[d] : P->sh_k[d]; }
            for (int d = 0; d <= P->sh_rad; d++) P->sh_k[d] /= ks;
            par_rows(rows_luma, P, h, P->nt); par_rows(rows_blur_h, P, h, P->nt); par_rows(rows_blur_v, P, h, P->nt); par_rows(rows_sharpen, P, h, P->nt);
        }
        free(P->luma); free(P->lblur); free(P->ltmp);
    }

    /* 10-11 grain, encode, dither */
    P->grain = sp_clamp(ps->grain, 0, 4); P->grain_size = ps->pp[PP_GRAIN_SIZE] > 0 ? sp_clamp(ps->pp[PP_GRAIN_SIZE], 1.0f, 16.0f) : 1.0f;
    P->seed = (uint32_t)sc->rs.seed * 7919u + (uint32_t)(ps->pp[PP_GRAIN_SEED] > 0 ? ps->pp[PP_GRAIN_SEED] : 0) * 104729u;
    P->dither = ps->pp[PP_NO_DITHER] > 0.5f ? 0 : 1; P->premult = P->transparent && ps->pp[PP_PREMULT] > 0.5f;
    for (int i = 0; i <= 4096; i++) { float x = (float)i / 4096.0f; P->srgb_lut[i] = x <= 0.0031308f ? 12.92f * x : 1.055f * powf(x, 1.0f / 2.4f) - 0.055f; }
    par_rows(rows_encode, P, h, P->nt);
    free(P->img); free(P);
}
