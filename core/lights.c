/* lights.c - lights + environments for Setpiece (owner: lights).
 *
 * LIGHT SELECTION  One light per shading point, chosen with probability proportional to a cheap bound of its
 *   unoccluded contribution at that point (radiance * projected solid angle, intensity / d^2, sun irradiance).
 *   The environment keeps a constant share p_env of the samples (sp_env_pdf has no shading point, so its
 *   selection probability must not depend on one); the remaining 1 - p_env is split among the lights.
 *   LightSample.pdf and the pdf returned by sp_lights_intersect / sp_env_pdf include that selection probability.
 * AREA LIGHTS  rect/disk: spherical-rectangle (solid angle) sampling when the light is large as seen from the
 *   point, area sampling when it is small; sphere: cone sampling. `spread` < 1 focuses the beam (cos^(1/spread-1)).
 *   "style": bare | softbox | strip | octa | ring | umbrella | window_panes  = emission texture (mean 1, power kept),
 *   visible in reflections; masked-out parts (octagon corners, ring hole, mullions) are holes, not black cards.
 * POINT / SPOT with radius > 0 are small spherical emitters (soft shadows, visible bulb in reflections).
 *   SPOT: smooth cone; "gobo": blinds | window | leaves | grid, "gobo_scale", "gobo_rotation" (deg), "gobo_soft" 0..1,
 *   "gobo_floor" (light leaking through the dark parts). SUN: finite disc (angle > 0.05 deg) is sampled over its
 *   cone and found by reflection/refraction rays; a gobo on a sun is a pattern in the plane perpendicular to the
 *   rays, centred on the light's "pos", one pattern unit = gobo_scale metres.
 * ENVIRONMENTS  "env": {"type": color | gradient | hdr | studio | sky | overcast | golden_hour | sunset | night |
 *   room | museum | workshop}: procedural types are rendered once into an equirect map (default 1024x512) and
 *   importance sampled (3x3-dilated luminance + uniform floor, so bilinear lookups never meet a zero pdf).
 *   Azimuths: degrees counter-clockwise from +X seen from above; elevation: degrees above the horizon.
 *   Presets are laid out for a camera on the -Y side looking toward +Y; use "rotation" (deg about Z) to turn them.
 * BACKGROUND  "background": {"mode": env | color | gradient | transparent | blur | backplate, "blur": 0..1,
 *   "strength": 1, "file": image for backplate}.
 * TEST HOOKS  SETPIECE_LIGHTS_UNIFORM=1 selects lights uniformly (baseline behaviour, for noise comparisons).  SETPIECE_LIGHTS_NEE=0 disables light sampling of every non-delta light and the environment (pdf 0), which
 *   turns the integrator into a brute-force BSDF-sampling reference (see tests/lights_furnace.py).
 * Light "style"/"gobo" keys are read here: sp_env_load walks to the sibling "lights" array of the env JSON node
 *   (scene.c does not know these keys); sp_light_parse_ext is the direct hook scene.c can call instead.
 */
#include "setpiece.h"
#include "third_party/cJSON.h"
#include <alloca.h>

static cJSON *J(const cJSON *o, const char *k) { return o ? cJSON_GetObjectItemCaseSensitive(o, k) : NULL; }
static float jf(const cJSON *o, const char *k, float d) { cJSON *v = J(o, k); return cJSON_IsNumber(v) ? (float)v->valuedouble : d; }
static int jb(const cJSON *o, const char *k, int d) { cJSON *v = J(o, k); return cJSON_IsBool(v) ? cJSON_IsTrue(v) : cJSON_IsNumber(v) ? v->valuedouble != 0 : d; }
static const char *js(const cJSON *o, const char *k, const char *d) { cJSON *v = J(o, k); return cJSON_IsString(v) ? v->valuestring : d; }
static v3 jv3(const cJSON *o, const char *k, v3 d) {
    cJSON *v = J(o, k);
    if (cJSON_IsNumber(v)) return v3s((float)v->valuedouble);
    if (!cJSON_IsArray(v) || cJSON_GetArraySize(v) < 3) return d;
    return V3((float)cJSON_GetArrayItem(v, 0)->valuedouble, (float)cJSON_GetArrayItem(v, 1)->valuedouble, (float)cJSON_GetArrayItem(v, 2)->valuedouble);
}
#define SS sp_smoothstep
#define DEG (SP_PI / 180.0f)

/* ================= private per-light data ================= */
enum { ST_BARE = 0, ST_SOFTBOX, ST_STRIP, ST_OCTA, ST_RING, ST_UMBRELLA, ST_WINDOW };
enum { GB_NONE = 0, GB_BLINDS, GB_WINDOW, GB_LEAVES, GB_GRID };
typedef struct { int style; float tex_norm; int gobo; float g_scale, g_cos, g_sin, g_soft, g_floor; float tan_outer, lum, spread_e; int delta; } LX;
typedef struct { int n; LX *x; float p_env; int nee, uniform; } LPriv;
typedef struct { float *bg; int bw, bh; float bg_strength; float *plate; int pw, ph; } EPriv;

static LX *lx_get(Scene *sc, int i) {
    LPriv *lp = sc->lights_priv;
    if (!lp) { lp = calloc(1, sizeof *lp); lp->nee = 1; sc->lights_priv = lp; }
    if (i >= lp->n) {
        lp->x = realloc(lp->x, sizeof(LX) * (size_t)(i + 1));
        for (int k = lp->n; k <= i; k++) { memset(&lp->x[k], 0, sizeof(LX)); lp->x[k].g_scale = 1; lp->x[k].g_cos = 1; lp->x[k].g_soft = 0.25f; lp->x[k].g_floor = 0.02f; lp->x[k].tex_norm = 1; }
        lp->n = i + 1;
    }
    return &lp->x[i];
}

void sp_light_parse_ext(Scene *sc, int i, void *vj) {
    const cJSON *j = vj; if (!j || i < 0 || i >= sc->nlights) return;
    LX *x = lx_get(sc, i);
    const char *s = js(j, "style", "bare");
    x->style = !strcmp(s, "softbox") ? ST_SOFTBOX : !strcmp(s, "strip") ? ST_STRIP : !strcmp(s, "octa") ? ST_OCTA : !strcmp(s, "ring") ? ST_RING :
               !strcmp(s, "umbrella") ? ST_UMBRELLA : (!strcmp(s, "window_panes") || !strcmp(s, "window")) ? ST_WINDOW : ST_BARE;
    if (x->style == ST_BARE && strcmp(s, "bare")) fprintf(stderr, "setpiece: light '%s': unknown style '%s' (bare|softbox|strip|octa|ring|umbrella|window_panes)\n", sc->lights[i].name, s);
    const char *g = js(j, "gobo", "none");
    x->gobo = !strcmp(g, "blinds") ? GB_BLINDS : !strcmp(g, "window") ? GB_WINDOW : !strcmp(g, "leaves") ? GB_LEAVES : !strcmp(g, "grid") ? GB_GRID : GB_NONE;
    if (x->gobo == GB_NONE && strcmp(g, "none")) fprintf(stderr, "setpiece: light '%s': unknown gobo '%s' (blinds|window|leaves|grid)\n", sc->lights[i].name, g);
    float sc_ = fmaxf(jf(j, "gobo_scale", 1), 1e-4f), rot = jf(j, "gobo_rotation", 0) * DEG;
    x->g_scale = sc->lights[i].type == SP_LIGHT_SUN ? 1.0f / sc_ : sc_;
    x->g_cos = cosf(rot); x->g_sin = sinf(rot);
    x->g_soft = sp_clamp(jf(j, "gobo_soft", 0.25f), 0, 1); x->g_floor = sp_clamp(jf(j, "gobo_floor", 0.02f), 0, 1);
}

/* ================= emission textures and gobos ================= */
static float style_tex(int st, float x, float y, int disk, float aspect) {
    float ax = fabsf(x), ay = fabsf(y), r2 = x * x + y * y;
    if (disk && r2 > 1) return 0;
    switch (st) {
    case ST_SOFTBOX: { float e = disk ? SS(1.0f, 0.8f, sqrtf(r2)) : SS(1.0f, 0.84f, ax) * SS(1.0f, 0.84f, ay);
        return (0.04f + 0.96f * e) * (0.72f + 0.28f * expf(-1.8f * r2)); }
    case ST_STRIP: { float sx = ax, sy = ay; if (aspect > 1) { sx = ay; sy = ax; }
        return (0.03f + 0.97f * SS(1.0f, 0.62f, sx) * SS(1.0f, 0.95f, sy)) * (0.8f + 0.2f * expf(-2.5f * sx * sx)); }
    case ST_OCTA: { float m = fmaxf(fmaxf(ax, ay), (ax + ay) * 0.70710678f); if (m > 1) return 0;
        float rib = fabsf(sinf(4 * atan2f(y, x)));
        return SS(1.0f, 0.86f, m) * (0.62f + 0.38f * expf(-2.2f * r2)) * (1 - 0.18f * SS(0.12f, 0.0f, rib) * SS(0.15f, 0.4f, sqrtf(r2))); }
    case ST_RING: { float r = sqrtf(r2); if (r > 1 || r < 0.55f) return 0; return SS(0.55f, 0.62f, r) * SS(1.0f, 0.93f, r); }
    case ST_UMBRELLA: { float r = sqrtf(r2); if (r > 1) return 0; float rib = fabsf(sinf(4 * atan2f(y, x)));
        float f = (0.35f + expf(-3.0f * r2)) * (1 - 0.3f * SS(0.1f, 0.0f, rib)) * SS(1.0f, 0.95f, r); return r < 0.09f ? f * 0.15f : f; }
    case ST_WINDOW: { int nx = aspect > 1.3f ? 3 : 2, ny = aspect < 0.77f ? 3 : 2;
        float fx = (x * 0.5f + 0.5f) * nx, fy = (y * 0.5f + 0.5f) * ny; fx -= floorf(fx); fy -= floorf(fy);
        if (fx < 0.06f || fx > 0.94f || fy < 0.06f || fy > 0.94f) return 0;
        return 0.85f + 0.15f * y; }
    default: return 1;
    }
}
static float hash2(int x, int y) { uint32_t h = (uint32_t)x * 374761393u + (uint32_t)y * 668265263u; h = (h ^ (h >> 13)) * 1274126177u; return ((h ^ (h >> 16)) & 0xffffff) / 16777216.0f; }
static float vnoise(float x, float y) {
    float xf = floorf(x), yf = floorf(y); int xi = (int)xf, yi = (int)yf; float fx = x - xf, fy = y - yf;
    fx = fx * fx * (3 - 2 * fx); fy = fy * fy * (3 - 2 * fy);
    return sp_mix(sp_mix(hash2(xi, yi), hash2(xi + 1, yi), fx), sp_mix(hash2(xi, yi + 1), hash2(xi + 1, yi + 1), fx), fy);
}
static float gobo_eval(const LX *g, float x, float y) {
    float xr = (x * g->g_cos + y * g->g_sin) * g->g_scale, yr = (-x * g->g_sin + y * g->g_cos) * g->g_scale, s = g->g_soft, v = 1;
    switch (g->gobo) {
    case GB_BLINDS: { float f = yr * 4; f -= floorf(f); float e = 0.2f * s + 1e-3f; v = SS(0.0f, e, f) * SS(0.55f, 0.55f - e, f); break; }
    case GB_WINDOW: { float ax = fabsf(xr), ay = fabsf(yr), e = 0.08f * s + 1e-3f, mw = 0.035f;
        v = SS(0.6f, 0.6f - e, ax) * SS(0.8f, 0.8f - e, ay) * SS(mw, mw + e, ax) * SS(mw, mw + e, fabsf(ay - 0.27f)); break; }
    case GB_LEAVES: { float n = 0.6f * vnoise(xr * 3.1f + 7.3f, yr * 3.1f + 1.7f) + 0.4f * vnoise(xr * 7.3f - 2.1f, yr * 7.3f + 5.5f);
        float e = 0.02f + 0.2f * s; v = SS(0.5f - e, 0.5f + e, n); break; }
    case GB_GRID: { float fx = xr * 3, fy = yr * 3; fx -= floorf(fx); fy -= floorf(fy); float e = 0.1f * s + 1e-3f;
        v = SS(0.44f, 0.44f - e, fabsf(fx - 0.5f)) * SS(0.44f, 0.44f - e, fabsf(fy - 0.5f)); break; }
    default: return 1;
    }
    return g->g_floor + (1 - g->g_floor) * v;
}
/* cone falloff * gobo of a point/spot light toward receiver P */
static float spot_factor(const Light *L, const LX *x, v3 P, int with_gobo) {
    if (L->type != SP_LIGHT_SPOT && !(with_gobo && x->gobo)) return 1;
    v3 w = v3sub(P, L->pos); float d = v3len(w); if (d <= 1e-12f) return 0; w = v3scale(w, 1 / d);
    float c = v3dot(w, L->n), f = 1;
    if (L->type == SP_LIGHT_SPOT) {
        f = L->spot_cos_inner - L->spot_cos_outer > 1e-6f ? SS(L->spot_cos_outer, L->spot_cos_inner, c) : (c > L->spot_cos_outer ? 1.0f : 0.0f);
        if (f <= 0) return 0;
    }
    if (with_gobo && x->gobo && c > 1e-4f) { float k = 1 / (c * x->tan_outer); f *= gobo_eval(x, v3dot(w, L->u) * k, v3dot(w, L->v) * k); }
    return f;
}
static inline float sun_gobo(const Light *L, const LX *x, v3 P) { if (!x->gobo) return 1; v3 w = v3sub(P, L->pos); return gobo_eval(x, v3dot(w, L->u), v3dot(w, L->v)); }

/* radiance of a rect/disk light at local point (a,b), leaving at cosine cl to its normal; 0 = hole */
static inline float area_scale(const Light *L, const LX *x, float a, float b, float cl) {
    int disk = L->type == SP_LIGHT_DISK; float f = 1;
    if (x->style || disk) { float hh = disk ? L->hw : L->hh; f = style_tex(x->style, a / L->hw, b / hh, disk, L->hw / hh) * x->tex_norm; if (f <= 0) return 0; }
    if (x->spread_e > 0) f *= powf(cl, x->spread_e);
    return f;
}

/* ================= selection weights ================= */
static inline float light_weight(const Light *L, const LX *x, v3 P) {
    switch (L->type) {
    case SP_LIGHT_RECT: case SP_LIGHT_DISK: {
        v3 w = v3sub(P, L->pos); float h = v3dot(w, L->n); if (h <= 1e-6f) return 0;
        float d2 = v3dot(w, w), c = h / sqrtf(d2), em = 1;
        if (x->spread_e > 0) em = fmaxf(powf(c, x->spread_e), 0.03f);
        return x->lum * fminf(L->area * fmaxf(c, 0.15f) / d2, 6.28f) * em; }
    case SP_LIGHT_SPHERE: { v3 w = v3sub(P, L->pos); float d2 = v3dot(w, w), r2 = L->hw * L->hw; if (d2 <= r2 * 1.0002f) return 0;
        return x->lum * fminf(SP_PI * r2 / (d2 - r2), 6.28f); }
    case SP_LIGHT_POINT: case SP_LIGHT_SPOT: {
        float f = spot_factor(L, x, P, 0); if (f <= 0) return 0;
        v3 w = v3sub(P, L->pos); float d2 = v3dot(w, w), r2 = L->hw * L->hw; if (L->hw > 0 && d2 <= r2 * 1.0002f) return 0;
        return x->lum * fmaxf(f, 0.05f) / fmaxf(d2, 1e-12f); }
    case SP_LIGHT_SUN: return x->lum;
    }
    return 0;
}
static inline float weight_i(const Scene *sc, const LPriv *lp, int i, v3 P) {
    if (!lp->nee && !lp->x[i].delta) return 0;
    float w = light_weight(&sc->lights[i], &lp->x[i], P);
    return lp->uniform ? (w > 0 ? 1.0f : 0.0f) : w;
}

/* ================= spherical rectangle (Urena et al. 2013) ================= */
typedef struct { float x0, y0, z0, x1, y1, b0, b1, k, S; } SQ;
static inline int use_solid_angle(const Light *L, v3 P, float *h_out) {
    v3 w = v3sub(P, L->pos); float h = v3dot(w, L->n), d2 = v3dot(w, w); *h_out = h;
    return L->area * h > 0.02f * d2 * sqrtf(d2);
}
static void sq_init(SQ *q, const Light *L, v3 P, float h) {
    v3 d = v3sub(L->pos, P); float hh = L->type == SP_LIGHT_DISK ? L->hw : L->hh;
    q->x0 = v3dot(d, L->u) - L->hw; q->y0 = v3dot(d, L->v) - hh; q->x1 = q->x0 + 2 * L->hw; q->y1 = q->y0 + 2 * hh; q->z0 = -h;
    double z2 = (double)h * h;
    double n0z = -q->y0 / sqrt(z2 + (double)q->y0 * q->y0), n1z = q->x1 / sqrt(z2 + (double)q->x1 * q->x1);
    double n2z = q->y1 / sqrt(z2 + (double)q->y1 * q->y1), n3z = -q->x0 / sqrt(z2 + (double)q->x0 * q->x0);
    double g0 = acos(-n0z * n1z), g1 = acos(-n1z * n2z), g2 = acos(-n2z * n3z), g3 = acos(-n3z * n0z);
    q->b0 = (float)n0z; q->b1 = (float)n2z; q->k = (float)(2 * 3.14159265358979323846 - g2 - g3); q->S = (float)(g0 + g1 + g2 + g3 - 2 * 3.14159265358979323846);
}
static void sq_sample(const SQ *q, float u, float v, float *xu, float *yv) {
    float au = u * q->S + q->k, sa = sinf(au); if (fabsf(sa) < 1e-7f) sa = 1e-7f;
    float fu = (cosf(au) * q->b0 - q->b1) / sa;
    float cu = 1 / sqrtf(fu * fu + q->b0 * q->b0) * (fu > 0 ? 1.0f : -1.0f); cu = sp_clamp(cu, -1, 1);
    float x = -(cu * q->z0) / sqrtf(fmaxf(1 - cu * cu, 1e-12f)); x = sp_clamp(x, q->x0, q->x1);
    float d = sqrtf(x * x + q->z0 * q->z0), h0 = q->y0 / sqrtf(d * d + q->y0 * q->y0), h1 = q->y1 / sqrtf(d * d + q->y1 * q->y1);
    float hv = h0 + v * (h1 - h0), hv2 = hv * hv;
    float y = hv2 < 1 - 1e-6f ? hv * d / sqrtf(1 - hv2) : q->y1;
    *xu = x; *yv = sp_clamp(y, q->y0, q->y1);
}
/* solid-angle pdf (without selection) of sampling the rect/disk L from P toward a point at distance t, cosine cl */
static inline float area_pdf(const Light *L, v3 P, float t, float cl) {
    float h;
    if (use_solid_angle(L, P, &h) && h > 1e-6f) { SQ q; sq_init(&q, L, P, h); if (q.S > 1e-6f) return 1 / q.S; }
    return t * t / (fmaxf(cl, 1e-6f) * L->area);
}
static inline float cone_pdf(float d2, float r2) { float s2 = r2 / d2, cm = sqrtf(fmaxf(0.0f, 1 - s2)); return (1 + cm) / (2 * SP_PI * s2); }

/* ================= environment ================= */
static inline void dir_to_uv(const Env *e, v3 d, float *u, float *v) {
    float th = acosf(sp_clamp(d.z, -1, 1)), ph = atan2f(d.y, d.x) - e->rotation;
    float uu = ph / (2 * SP_PI); uu -= floorf(uu);
    *u = uu; *v = th / SP_PI;
}
static v3 map_lookup(const float *rgb, int w, int h, float u, float v) {
    float fx = u * w - 0.5f, fy = v * h - 0.5f;
    if (!(fx > -1e9f && fx < 1e9f)) fx = 0;     /* huge or NaN rotation: keep the int conversion and the wrap below defined */
    if (!(fy > -1e9f && fy < 1e9f)) fy = 0;
    int x0 = (int)floorf(fx), y0 = (int)floorf(fy); float ax = fx - x0, ay = fy - y0;
    x0 = (x0 % w + w) % w; int x1 = (x0 + 1) % w; int y1 = y0 + 1 < h ? y0 + 1 : h - 1; if (y0 < 0) y0 = 0; if (y0 >= h) y0 = h - 1;
    const float *a = rgb + 3 * (y0 * w + x0), *b = rgb + 3 * (y0 * w + x1), *c = rgb + 3 * (y1 * w + x0), *dd = rgb + 3 * (y1 * w + x1);
    v3 r;
    r.x = (a[0] * (1 - ax) + b[0] * ax) * (1 - ay) + (c[0] * (1 - ax) + dd[0] * ax) * ay;
    r.y = (a[1] * (1 - ax) + b[1] * ax) * (1 - ay) + (c[1] * (1 - ax) + dd[1] * ax) * ay;
    r.z = (a[2] * (1 - ax) + b[2] * ax) * (1 - ay) + (c[2] * (1 - ax) + dd[2] * ax) * ay;
    return r;
}
v3 sp_env_eval(const Scene *sc, v3 d) {
    const Env *e = &sc->env;
    if (!e->rgb) return e->color;
    float u, v; dir_to_uv(e, d, &u, &v);
    return map_lookup(e->rgb, e->w, e->h, u, v);
}
v3 sp_env_background(const Scene *sc, v3 d, float sx, float sy, float *alpha) {
    const Env *e = &sc->env; const EPriv *ep = e->priv;
    *alpha = 1;
    switch (e->bg_mode) {
    case 1: return e->bg_color;
    case 2: return v3lerp(e->bg_top, e->bg_bottom, sy);
    case 3: *alpha = 0; return V3(0, 0, 0);
    case 4: if (ep && ep->bg) { float u, v; dir_to_uv(e, d, &u, &v); return v3scale(map_lookup(ep->bg, ep->bw, ep->bh, u, v), ep->bg_strength); } break;
    case 5: if (ep && ep->plate) return v3scale(map_lookup(ep->plate, ep->pw, ep->ph, sp_clamp(sx, 0, 0.9999f), sp_clamp(sy, 0, 1)), ep->bg_strength); break;
    }
    return ep ? v3scale(sp_env_eval(sc, d), ep->bg_strength) : sp_env_eval(sc, d);
}

/* ---- procedural environment builders ---- */
typedef struct { v3 c, r, u, col; float tx, ty, soft; int shape; } Em;   /* shape 0 rect, 1 round, 2 window */
#define MAX_EM 24
typedef struct { Em em[MAX_EM]; int n; v3 floor, walls, ceiling; float top_glow; } Room;
static void room_add(Room *r, float az, float el, float w, float h, float I, v3 col, int shape, float soft, float roll) {
    if (r->n >= MAX_EM) return;
    Em *e = &r->em[r->n++]; az *= DEG; el *= DEG; roll *= DEG;
    e->c = V3(cosf(el) * cosf(az), cosf(el) * sinf(az), sinf(el));
    v3 rr = V3(-sinf(az), cosf(az), 0), uu = v3cross(e->c, rr);
    e->r = v3add(v3scale(rr, cosf(roll)), v3scale(uu, sinf(roll))); e->u = v3cross(e->c, e->r);
    e->tx = tanf(sp_clamp(w, 0.2f, 170) * 0.5f * DEG); e->ty = tanf(sp_clamp(h, 0.2f, 170) * 0.5f * DEG);
    e->col = v3scale(col, I); e->shape = shape; e->soft = sp_clamp(soft, 0.01f, 1);
}
static v3 room_eval(const Room *r, v3 d) {
    v3 c = d.z < 0 ? v3lerp(r->walls, r->floor, SS(0.0f, -0.12f, d.z)) : v3lerp(r->walls, r->ceiling, SS(0.35f, 0.8f, d.z));
    if (r->top_glow > 0) c = v3add(c, v3s(r->top_glow * fmaxf(d.z, 0) * fmaxf(d.z, 0)));
    for (int i = 0; i < r->n; i++) {
        const Em *e = &r->em[i]; float cz = v3dot(d, e->c); if (cz <= 0.02f) continue;
        float x = v3dot(d, e->r) / (cz * e->tx), y = v3dot(d, e->u) / (cz * e->ty), f;
        if (e->shape == 1) { float rr = sqrtf(x * x + y * y); if (rr >= 1) continue; f = SS(1.0f, 1 - e->soft, rr); }
        else {
            float ax = fabsf(x), ay = fabsf(y); if (ax >= 1 || ay >= 1) continue;
            f = SS(1.0f, 1 - e->soft, ax) * SS(1.0f, 1 - e->soft * fminf(1.0f, e->tx / e->ty), ay);
            if (e->shape == 2) { float fx = x + 1, fy = (y + 1) * 1.5f; fx -= floorf(fx); fy -= floorf(fy); if (fx < 0.05f || fx > 0.95f || fy < 0.05f || fy > 0.95f) f *= 0.03f; f *= 0.8f + 0.2f * y; }
            else f *= 0.8f + 0.2f * expf(-1.5f * (x * x + y * y));
        }
        c = v3add(c, v3scale(e->col, f));
    }
    return c;
}
static const v3 WHITE = {1, 1, 1};
static void room_preset(Room *r, const char *type, const char *preset) {
    memset(r, 0, sizeof *r);
    v3 warm = V3(1.0f, 0.82f, 0.62f), cool = V3(0.9f, 0.96f, 1.0f), day = V3(0.95f, 0.98f, 1.0f);
    if (!strcmp(type, "room")) {
        r->floor = V3(0.10f, 0.075f, 0.055f); r->walls = V3(0.16f, 0.15f, 0.135f); r->ceiling = V3(0.42f, 0.36f, 0.28f);
        room_add(r, -165, 12, 46, 52, 9.0f, day, 2, 0.06f, 0); room_add(r, 150, 10, 30, 44, 5.0f, day, 2, 0.06f, 0);
    } else if (!strcmp(type, "museum")) {
        r->floor = V3(0.035f, 0.028f, 0.022f); r->walls = V3(0.05f, 0.042f, 0.034f); r->ceiling = V3(0.07f, 0.065f, 0.06f);
        room_add(r, -90, 84, 70, 38, 3.2f, cool, 0, 0.25f, 0);
        for (int i = 0; i < 4; i++) room_add(r, -150 + 40 * i, 58, 5, 5, 26, warm, 1, 0.5f, 0);
        room_add(r, 60, 50, 5, 5, 20, warm, 1, 0.5f, 0); room_add(r, 125, 50, 5, 5, 20, warm, 1, 0.5f, 0);
    } else if (!strcmp(type, "workshop")) {
        v3 fl = V3(0.92f, 1.0f, 0.95f);
        r->floor = V3(0.11f, 0.075f, 0.045f); r->walls = V3(0.10f, 0.10f, 0.105f); r->ceiling = V3(0.16f, 0.165f, 0.16f);
        room_add(r, -90, 62, 70, 4.5f, 14, fl, 0, 0.3f, 0); room_add(r, 90, 86, 70, 4.5f, 14, fl, 0, 0.3f, 0); room_add(r, 90, 60, 70, 4.5f, 12, fl, 0, 0.3f, 0);
        room_add(r, -175, 8, 26, 30, 2.5f, day, 2, 0.06f, 0); room_add(r, -40, 35, 9, 9, 10, warm, 1, 0.6f, 0);
    } else { /* studio */
        r->floor = v3s(0.06f); r->walls = v3s(0.05f); r->ceiling = v3s(0.05f);
        if (!strcmp(preset, "two_strips")) {
            r->floor = v3s(0.03f); r->walls = v3s(0.025f); r->ceiling = v3s(0.025f);
            room_add(r, -150, 8, 16, 110, 7, WHITE, 0, 0.3f, 0); room_add(r, -30, 8, 16, 110, 7, WHITE, 0, 0.3f, 0);
        } else if (!strcmp(preset, "three_softboxes")) {
            room_add(r, -135, 38, 50, 50, 5.0f, WHITE, 0, 0.22f, 0); room_add(r, -42, 14, 62, 62, 1.3f, WHITE, 0, 0.22f, 0); room_add(r, 105, 52, 44, 30, 4.5f, WHITE, 0, 0.22f, 0);
        } else if (!strcmp(preset, "tent")) {
            r->floor = v3s(0.75f); r->walls = v3s(0.95f); r->ceiling = v3s(1.25f); r->top_glow = 0.3f;
        } else if (!strcmp(preset, "black_studio")) {
            r->floor = v3s(0.004f); r->walls = v3s(0.004f); r->ceiling = v3s(0.004f);
            room_add(r, 28, 14, 9, 105, 9, WHITE, 0, 0.35f, 0); room_add(r, 152, 14, 9, 105, 9, WHITE, 0, 0.35f, 0); room_add(r, -90, 80, 70, 9, 2.5f, WHITE, 0, 0.35f, 0);
        } else if (!strcmp(preset, "white_cove")) {
            r->floor = v3s(0.62f); r->walls = v3s(0.72f); r->ceiling = v3s(0.85f);
            room_add(r, -90, 78, 110, 70, 2.6f, WHITE, 0, 0.3f, 0); room_add(r, -140, 30, 40, 50, 1.2f, WHITE, 0, 0.3f, 0);
        } else { /* soft_overhead */
            if (strcmp(preset, "soft_overhead") && preset[0]) fprintf(stderr, "setpiece: studio preset '%s' unknown (soft_overhead|two_strips|three_softboxes|tent|black_studio|white_cove), using soft_overhead\n", preset);
            room_add(r, -90, 80, 100, 72, 4.0f, WHITE, 0, 0.25f, 0);
        }
    }
}
static void room_json(Room *r, const cJSON *j) {
    r->floor = jv3(j, "floor", r->floor); r->walls = jv3(j, "walls", r->walls); r->ceiling = jv3(j, "ceiling", r->ceiling);
    const cJSON *ems = J(j, "emitters"), *it;
    if (!cJSON_IsArray(ems)) return;
    r->n = 0;
    cJSON_ArrayForEach(it, ems) {
        float w = 30, h = 30; cJSON *sz = J(it, "size");
        if (cJSON_IsArray(sz) && cJSON_GetArraySize(sz) >= 2) { w = (float)cJSON_GetArrayItem(sz, 0)->valuedouble; h = (float)cJSON_GetArrayItem(sz, 1)->valuedouble; }
        else if (cJSON_IsNumber(sz)) w = h = (float)sz->valuedouble;
        const char *sh = js(it, "shape", "rect");
        room_add(r, jf(it, "az", -90), jf(it, "el", 45), w, h, jf(it, "intensity", 3), jv3(it, "color", WHITE), !strcmp(sh, "round") ? 1 : !strcmp(sh, "window") ? 2 : 0, jf(it, "soft", 0.22f), jf(it, "roll", 0));
    }
}

typedef struct { float cY[5], cx[5], cy[5], Yz, xz, yz, fY, fx, fy; v3 sun; } Sky;
static float perez(const float *c, float ct, float g, float cg) { return (1 + c[0] * expf(c[1] / fmaxf(ct, 0.02f))) * (1 + c[2] * expf(c[3] * g) + c[4] * cg * cg); }
static void sky_init(Sky *s, float el, float az, float T) {
    float ts = sp_clamp(SP_PI / 2 - el, 0.0f, 1.56f), t2 = ts * ts, t3 = t2 * ts;
    s->sun = V3(cosf(el) * cosf(az), cosf(el) * sinf(az), sinf(el));
    float cY[5] = {0.1787f * T - 1.4630f, -0.3554f * T + 0.4275f, -0.0227f * T + 5.3251f, 0.1206f * T - 2.5771f, -0.0670f * T + 0.3703f};
    float cx[5] = {-0.0193f * T - 0.2592f, -0.0665f * T + 0.0008f, -0.0004f * T + 0.2125f, -0.0641f * T - 0.8989f, -0.0033f * T + 0.0452f};
    float cy[5] = {-0.0167f * T - 0.2608f, -0.0950f * T + 0.0092f, -0.0079f * T + 0.2102f, -0.0441f * T - 1.6537f, -0.0109f * T + 0.0529f};
    memcpy(s->cY, cY, sizeof cY); memcpy(s->cx, cx, sizeof cx); memcpy(s->cy, cy, sizeof cy);
    float chi = (4.0f / 9 - T / 120) * (SP_PI - 2 * ts);
    s->Yz = fmaxf((4.0453f * T - 4.9710f) * tanf(chi) - 0.2155f * T + 2.4192f, 0.2f);
    s->xz = (0.00166f * t3 - 0.00375f * t2 + 0.00209f * ts) * T * T + (-0.02903f * t3 + 0.06377f * t2 - 0.03202f * ts + 0.00394f) * T + (0.11693f * t3 - 0.21196f * t2 + 0.06052f * ts + 0.25886f);
    s->yz = (0.00275f * t3 - 0.00610f * t2 + 0.00317f * ts) * T * T + (-0.04214f * t3 + 0.08970f * t2 - 0.04153f * ts + 0.00516f) * T + (0.15346f * t3 - 0.26756f * t2 + 0.06670f * ts + 0.26688f);
    float c = cosf(ts);
    s->fY = perez(s->cY, 1, ts, c); s->fx = perez(s->cx, 1, ts, c); s->fy = perez(s->cy, 1, ts, c);
}
static v3 sky_eval(const Sky *s, v3 d) {
    float ct = fmaxf(d.z, 0.0f), cg = sp_clamp(v3dot(d, s->sun), -1, 1), g = acosf(cg);
    float Y = s->Yz * perez(s->cY, ct, g, cg) / s->fY, x = s->xz * perez(s->cx, ct, g, cg) / s->fx, y = fmaxf(s->yz * perez(s->cy, ct, g, cg) / s->fy, 0.05f);
    Y = fminf(Y, 60.0f);
    float X = x / y * Y, Z = (1 - x - y) / y * Y;
    return V3(fmaxf(0.0f, 3.2406f * X - 1.5372f * Y - 0.4986f * Z), fmaxf(0.0f, -0.9689f * X + 1.8758f * Y + 0.0415f * Z), fmaxf(0.0f, 0.0557f * X - 0.2040f * Y + 1.0570f * Z));
}
static v3 sun_tint(float el, float T) { /* atmospheric transmittance colour of the direct sun */
    float eld = fmaxf(el / DEG, 0.0f), m = 1 / (sinf(fmaxf(el, 0.0f)) + 0.15f * powf(eld + 3.885f, -1.253f)), k = 0.55f + 0.15f * T;
    return V3(expf(-0.055f * k * m) / 0.93f, expf(-0.115f * k * m) / 0.93f, expf(-0.24f * k * m) / 0.93f);
}
static void add_disc(Env *e, v3 c, float rad, v3 E) { /* disc of angular radius rad (>= 1.6 px) delivering irradiance E at normal incidence */
    float px = SP_PI / e->h; rad = fmaxf(rad, 1.6f * px);
    float cr = cosf(rad), cr2 = cosf(rad * 0.8f); double sum = 0;
    for (int pass = 0; pass < 2; pass++) {
        for (int y = 0; y < e->h; y++) {
            float th = (y + 0.5f) * px; if (fabsf(th - acosf(sp_clamp(c.z, -1, 1))) > rad + px) continue;
            for (int x = 0; x < e->w; x++) {
                float ph = (x + 0.5f) * 2 * SP_PI / e->w; v3 d = V3(sinf(th) * cosf(ph), sinf(th) * sinf(ph), cosf(th));
                float f = SS(cr, cr2, v3dot(d, c)); if (f <= 0) continue;
                if (!pass) sum += f * sinf(th) * px * (2 * SP_PI / e->w);
                else { float *p = e->rgb + 3 * (y * e->w + x); float k = f / (float)sum; p[0] += E.x * k; p[1] += E.y * k; p[2] += E.z * k; }
            }
        }
        if (sum <= 0) return;
    }
}
static void alloc_map(Env *e, int w) { e->w = w; e->h = w / 2; e->rgb = calloc((size_t)e->w * e->h * 3, sizeof(float)); }
static inline v3 pix_dir(const Env *e, int x, int y) { float th = (y + 0.5f) * SP_PI / e->h, ph = (x + 0.5f) * 2 * SP_PI / e->w; return V3(sinf(th) * cosf(ph), sinf(th) * sinf(ph), cosf(th)); }
static void fill_ground(Env *e, v3 albedo, v3 extraE) { /* lower hemisphere = albedo * E_sky / pi, soft horizon */
    double E[3] = {0, 0, 0};
    for (int y = 0; y < e->h / 2; y++) { float th = (y + 0.5f) * SP_PI / e->h, k = sinf(th) * cosf(th) * (SP_PI / e->h) * (2 * SP_PI / e->w);
        for (int x = 0; x < e->w; x++) { const float *p = e->rgb + 3 * (y * e->w + x); E[0] += p[0] * k; E[1] += p[1] * k; E[2] += p[2] * k; } }
    v3 g = v3mul(albedo, v3scale(v3add(V3((float)E[0], (float)E[1], (float)E[2]), extraE), SP_INV_PI));
    for (int y = e->h / 2 - 6; y < e->h; y++) for (int x = 0; x < e->w; x++) {
        float *p = e->rgb + 3 * (y * e->w + x); float t = SS(e->h / 2 - 6.0f, e->h / 2 + 4.0f, y + 0.5f);
        v3 c = v3lerp(V3(p[0], p[1], p[2]), g, t); p[0] = c.x; p[1] = c.y; p[2] = c.z; }
}

static void build_blur(Env *e, EPriv *ep, float blur) {
    int bw = 256, bh = 128; if (!e->rgb) return;
    float *a = calloc((size_t)bw * bh * 3, sizeof(float)), *b = calloc((size_t)bw * bh * 3, sizeof(float));
    for (int y = 0; y < bh; y++) for (int x = 0; x < bw; x++) {
        int x0 = x * e->w / bw, x1 = (x + 1) * e->w / bw, y0 = y * e->h / bh, y1 = (y + 1) * e->h / bh; if (x1 <= x0) x1 = x0 + 1; if (y1 <= y0) y1 = y0 + 1;
        float s[3] = {0, 0, 0}; int n = 0;
        for (int yy = y0; yy < y1 && yy < e->h; yy++) for (int xx = x0; xx < x1 && xx < e->w; xx++) { const float *p = e->rgb + 3 * (yy * e->w + xx); s[0] += fminf(p[0], 50.0f); s[1] += fminf(p[1], 50.0f); s[2] += fminf(p[2], 50.0f); n++; }
        if (n) for (int c = 0; c < 3; c++) a[3 * (y * bw + x) + c] = s[c] / n;
    }
    int r = (int)(sp_clamp(blur, 0, 1) * 14 + 0.5f);
    for (int pass = 0; pass < 3 && r > 0; pass++) {
        for (int y = 0; y < bh; y++) for (int x = 0; x < bw; x++) for (int c = 0; c < 3; c++) { float s = 0; for (int k = -r; k <= r; k++) s += a[3 * (y * bw + ((x + k) % bw + bw) % bw) + c]; b[3 * (y * bw + x) + c] = s / (2 * r + 1); }
        for (int y = 0; y < bh; y++) for (int x = 0; x < bw; x++) for (int c = 0; c < 3; c++) { float s = 0; int rr = r / 2 + 1; for (int k = -rr; k <= rr; k++) { int yy = y + k; yy = yy < 0 ? 0 : yy >= bh ? bh - 1 : yy; s += b[3 * (yy * bw + x) + c]; } a[3 * (y * bw + x) + c] = s / (2 * rr + 1); }
    }
    free(b); ep->bg = a; ep->bw = bw; ep->bh = bh;
}

int sp_env_load(Scene *sc, void *vj) {
    const cJSON *j = vj; Env *e = &sc->env; memset(e, 0, sizeof *e);
    EPriv *ep = calloc(1, sizeof *ep); ep->bg_strength = 1; e->priv = ep;
    /* light extras (style, gobo): find the sibling "lights" array of the env node */
    if (j) {
        const cJSON *it = j, *lights = NULL;
        for (int guard = 0; it && guard < 4096; guard++) { if (it->string && !strcmp(it->string, "lights")) { lights = it; break; } it = it->next; }
        it = j;
        for (int guard = 0; !lights && it && guard < 4096; guard++) { if (it->string && !strcmp(it->string, "lights")) { lights = it; break; } if (!it->prev || !it->prev->next) break; it = it->prev; }
        if (cJSON_IsArray(lights)) {
            int k = 0; const cJSON *lj;
            cJSON_ArrayForEach(lj, lights) {
                const char *t = js(lj, "type", "rect");
                if (strcmp(t, "rect") && strcmp(t, "disk") && strcmp(t, "sphere") && strcmp(t, "point") && strcmp(t, "spot") && strcmp(t, "sun")) continue;
                if (k >= sc->nlights) break;
                sp_light_parse_ext(sc, k++, (void *)lj);
            }
        }
    }
    const char *type = js(j, "type", "color");
    e->strength = jf(j, "strength", 1); e->rotation = jf(j, "rotation", 0) * DEG;
    e->color = v3scale(jv3(j, "color", V3(0.5f, 0.5f, 0.5f)), e->strength);
    if (!j) e->color = V3(0.5f, 0.5f, 0.5f);
    int res = (int)sp_clamp(jf(j, "resolution", 1024), 64, 4096) & ~1;
    float S = e->strength;
    if (!strcmp(type, "hdr")) {
        char full[1024]; const char *file = js(j, "file", "");
        if (file[0] == '/') snprintf(full, sizeof full, "%s", file); else snprintf(full, sizeof full, "%s%s", sc->base_dir, file);
        e->rgb = sp_load_hdr(full, &e->w, &e->h);
        if (!e->rgb) fprintf(stderr, "setpiece: cannot load environment %s (using grey)\n", full);
        else for (int i = 0; i < e->w * e->h * 3; i++) e->rgb[i] *= S;
    } else if (!strcmp(type, "gradient")) {
        v3 top = v3scale(jv3(j, "top", V3(1, 1, 1)), S), bot = v3scale(jv3(j, "bottom", V3(0.1f, 0.1f, 0.1f)), S);
        v3 hor = v3scale(jv3(j, "horizon", v3scale(v3add(top, bot), 0.5f / fmaxf(S, 1e-6f))), S);
        alloc_map(e, 128);
        for (int y = 0; y < e->h; y++) for (int x = 0; x < e->w; x++) { float z = cosf(SP_PI * (y + 0.5f) / e->h); v3 c = z >= 0 ? v3lerp(hor, top, z) : v3lerp(hor, bot, -z); float *p = e->rgb + 3 * (y * e->w + x); p[0] = c.x; p[1] = c.y; p[2] = c.z; }
    } else if (!strcmp(type, "studio") || !strcmp(type, "room") || !strcmp(type, "museum") || !strcmp(type, "workshop")) {
        Room r; room_preset(&r, type, js(j, "preset", !strcmp(type, "studio") ? "soft_overhead" : "")); room_json(&r, j);
        alloc_map(e, res);
        for (int y = 0; y < e->h; y++) for (int x = 0; x < e->w; x++) { v3 c = v3scale(room_eval(&r, pix_dir(e, x, y)), S); float *p = e->rgb + 3 * (y * e->w + x); p[0] = c.x; p[1] = c.y; p[2] = c.z; }
    } else if (!strcmp(type, "sky") || !strcmp(type, "golden_hour") || !strcmp(type, "sunset")) {
        int gh = !strcmp(type, "golden_hour"), ss = !strcmp(type, "sunset");
        float el = sp_clamp(jf(j, "sun_elevation", gh ? 9.0f : ss ? 2.5f : 45.0f), -5, 90) * DEG, az = jf(j, "sun_azimuth", gh || ss ? 160.0f : -135.0f) * DEG;
        float T = sp_clamp(jf(j, "turbidity", gh || ss ? 4.0f : 3.0f), 1.7f, 10);
        Sky s; sky_init(&s, fmaxf(el, 1.0f * DEG), az, T);
        alloc_map(e, res);
        float k = 0.03f * S * (el < 4 * DEG ? 0.55f + 0.45f * fmaxf(el / (4 * DEG), -1.0f) : 1.0f);
        v3 st = sun_tint(el, T), sh = v3norm(V3(s.sun.x, s.sun.y, 0));
        for (int y = 0; y <= e->h / 2; y++) for (int x = 0; x < e->w; x++) {
            v3 d = pix_dir(e, x, y); d.z = fmaxf(d.z, 0.0f); v3 c = v3scale(sky_eval(&s, d), k);
            if (gh || ss) { /* warm horizon band toward the sun, cool magenta opposite */
                float hz = expf(-d.z * (ss ? 5.0f : 7.0f)), toward = 0.5f + 0.5f * (d.x * sh.x + d.y * sh.y);
                v3 glow = v3lerp(V3(0.20f, 0.13f, 0.22f), V3(1.0f, 0.42f, 0.12f), toward * toward);
                c = v3add(v3scale(c, ss ? 0.6f : 0.85f), v3scale(glow, hz * (ss ? 0.55f : 0.32f) * S));
            }
            float *p = e->rgb + 3 * (y * e->w + x); p[0] = c.x; p[1] = c.y; p[2] = c.z;
        }
        v3 Esun = v3scale(st, jf(j, "sun_irradiance", 3.2f) * S * fmaxf(0.0f, fminf(1.0f, (el / DEG + 1.5f) / 3.0f)));
        int disc = jb(j, "sun_disc", 1);
        fill_ground(e, jv3(j, "ground_albedo", V3(0.22f, 0.2f, 0.17f)), v3scale(Esun, fmaxf(sinf(el), 0.0f)));
        if (disc && el > -1.5f * DEG) add_disc(e, V3(cosf(fmaxf(el, 0.5f * DEG)) * cosf(az), cosf(fmaxf(el, 0.5f * DEG)) * sinf(az), sinf(fmaxf(el, 0.5f * DEG))), jf(j, "sun_angle", 0.53f) * 0.5f * DEG, Esun);
    } else if (!strcmp(type, "overcast")) {
        v3 tint = v3scale(jv3(j, "tint", V3(0.86f, 0.9f, 1.0f)), 0.75f * S);
        alloc_map(e, 256);
        for (int y = 0; y <= e->h / 2; y++) for (int x = 0; x < e->w; x++) { float z = fmaxf(cosf(SP_PI * (y + 0.5f) / e->h), 0.0f); v3 c = v3scale(tint, (1 + 2 * z) / 3); float *p = e->rgb + 3 * (y * e->w + x); p[0] = c.x; p[1] = c.y; p[2] = c.z; }
        fill_ground(e, jv3(j, "ground_albedo", V3(0.2f, 0.2f, 0.19f)), V3(0, 0, 0));
    } else if (!strcmp(type, "night")) {
        float el = sp_clamp(jf(j, "moon_elevation", 38), 1, 90) * DEG, az = jf(j, "moon_azimuth", -140) * DEG;
        v3 moon = V3(cosf(el) * cosf(az), cosf(el) * sinf(az), sinf(el)), mc = jv3(j, "moon_color", V3(0.62f, 0.76f, 1.0f));
        alloc_map(e, res);
        for (int y = 0; y < e->h; y++) for (int x = 0; x < e->w; x++) {
            v3 d = pix_dir(e, x, y); float z = d.z;
            v3 c = z >= 0 ? v3lerp(V3(0.020f, 0.028f, 0.050f), V3(0.007f, 0.012f, 0.032f), sqrtf(z)) : V3(0.006f, 0.008f, 0.012f);
            float g = fmaxf(v3dot(d, moon), 0.0f); c = v3add(c, v3scale(mc, 0.05f * powf(g, 24.0f)));
            float *p = e->rgb + 3 * (y * e->w + x); p[0] = c.x * S; p[1] = c.y * S; p[2] = c.z * S;
        }
        if (jb(j, "moon_disc", 1)) add_disc(e, moon, jf(j, "moon_angle", 1.6f) * 0.5f * DEG, v3scale(mc, jf(j, "moon_irradiance", 1.3f) * S));
    } else if (strcmp(type, "color")) fprintf(stderr, "setpiece: env type '%s' unknown (color|gradient|hdr|studio|sky|overcast|golden_hour|sunset|night|room|museum|workshop), using colour\n", type);
    const cJSON *bg = J(j, "background");
    const char *mode = js(bg, "mode", "env");
    e->bg_mode = !strcmp(mode, "color") ? 1 : !strcmp(mode, "gradient") ? 2 : !strcmp(mode, "transparent") ? 3 : !strcmp(mode, "blur") ? 4 : !strcmp(mode, "backplate") ? 5 : 0;
    if (e->bg_mode == 0 && strcmp(mode, "env")) fprintf(stderr, "setpiece: background mode '%s' unknown (env|color|gradient|transparent|blur|backplate)\n", mode);
    e->bg_color = jv3(bg, "color", V3(0.5f, 0.5f, 0.5f)); e->bg_top = jv3(bg, "top", V3(0.8f, 0.8f, 0.8f)); e->bg_bottom = jv3(bg, "bottom", V3(0.3f, 0.3f, 0.3f));
    ep->bg_strength = jf(bg, "strength", 1);
    float blur = jf(bg, "blur", e->bg_mode == 4 ? 0.5f : 0);
    if (e->bg_mode == 0 && blur > 0) e->bg_mode = 4;
    if (e->bg_mode == 4) { build_blur(e, ep, blur); if (!ep->bg) e->bg_mode = 0; }
    if (e->bg_mode == 5) {
        char full[1024]; const char *file = js(bg, "file", "");
        if (file[0] == '/') snprintf(full, sizeof full, "%s", file); else snprintf(full, sizeof full, "%s%s", sc->base_dir, file);
        ep->plate = sp_load_hdr(full, &ep->pw, &ep->ph);
        if (!ep->plate) { fprintf(stderr, "setpiece: cannot load backplate %s (showing env)\n", full); e->bg_mode = 0; }
    }
    if (sc->rs.transparent_bg) e->bg_mode = 3;
    return 1;
}

/* ================= init ================= */
static int bsearch_cdf(const float *cdf, int n, float x) { int lo = 0, hi = n; while (lo < hi - 1) { int m = (lo + hi) / 2; if (cdf[m] <= x) lo = m; else hi = m; } return lo; }

void sp_lights_init(Scene *sc) {
    Env *e = &sc->env;
    if (sc->nlights > 0) lx_get(sc, sc->nlights - 1); else if (!sc->lights_priv) { LPriv *z = calloc(1, sizeof *z); z->nee = 1; sc->lights_priv = z; }
    LPriv *lp = sc->lights_priv;
    const char *ev = getenv("SETPIECE_LIGHTS_NEE"); lp->nee = !(ev && ev[0] == '0');
    ev = getenv("SETPIECE_LIGHTS_UNIFORM"); lp->uniform = ev && ev[0] == '1';   /* test hook: uniform light selection, for noise comparisons */
    for (int i = 0; i < sc->nlights; i++) {
        Light *L = &sc->lights[i]; LX *x = &lp->x[i];
        if (L->type == SP_LIGHT_RECT || L->type == SP_LIGHT_DISK) {
            L->hw = fmaxf(L->hw, 1e-5f); if (L->type == SP_LIGHT_RECT) L->hh = fmaxf(L->hh, 1e-5f);
            L->area = L->type == SP_LIGHT_RECT ? 4 * L->hw * L->hh : SP_PI * L->hw * L->hw; L->inv_area = 1 / L->area;
            int disk = L->type == SP_LIGHT_DISK; float asp = disk ? 1 : L->hw / L->hh; double s = 0; int n = 0;
            if (x->style) { for (int a = 0; a < 64; a++) for (int b = 0; b < 64; b++) { float u = (a + 0.5f) / 32 - 1, v = (b + 0.5f) / 32 - 1; if (disk && u * u + v * v > 1) continue; s += style_tex(x->style, u, v, disk, asp); n++; }
                x->tex_norm = s > 0 ? (float)(n / s) : 1; } else x->tex_norm = 1;
            x->spread_e = L->spread > 0 && L->spread < 0.999f ? 1.0f / fmaxf(L->spread, 0.02f) - 1 : 0;
        } else if (L->type == SP_LIGHT_SPHERE) { L->hw = fmaxf(L->hw, 1e-5f); L->area = 4 * SP_PI * L->hw * L->hw; L->inv_area = 1 / L->area; }
        x->delta = ((L->type == SP_LIGHT_POINT || L->type == SP_LIGHT_SPOT) && L->hw <= 0) || (L->type == SP_LIGHT_SUN && L->sun_cos > 0.9999999f);
        x->tan_outer = 1;
        if (L->type == SP_LIGHT_SPOT) { float c = sp_clamp(L->spot_cos_outer, 0.02f, 0.99999f); x->tan_outer = sqrtf(1 - c * c) / c; }
        x->lum = fmaxf(v3lum(L->radiance), 0.0f);
    }
    float Eenv = 0;
    if (e->rgb) {
        int w = e->w, h = e->h; size_t np = (size_t)w * h;
        float *lum = malloc(sizeof(float) * np); double mean = 0, tot = 0;
        for (int y = 0; y < h; y++) { float st = sinf(SP_PI * (y + 0.5f) / h);
            for (int x = 0; x < w; x++) { const float *p = e->rgb + 3 * ((size_t)y * w + x); float l = fmaxf(0.2126f * p[0] + 0.7152f * p[1] + 0.0722f * p[2], 0.0f); lum[(size_t)y * w + x] = l; mean += l * st; tot += st; } }
        mean /= tot; Eenv = (float)(mean * SP_PI);
        e->cdf_cols = malloc(sizeof(float) * (size_t)(w + 1) * (size_t)h); e->cdf_rows = malloc(sizeof(float) * (size_t)(h + 1));
        e->cdf_rows[0] = 0; float floor_l = (float)(0.05 * mean) + 1e-7f;
        for (int y = 0; y < h; y++) {
            float st = sinf(SP_PI * (y + 0.5f) / h); float *c = e->cdf_cols + (size_t)y * (w + 1); c[0] = 0;
            int ya = y > 0 ? y - 1 : y, yb = y < h - 1 ? y + 1 : y;
            for (int x = 0; x < w; x++) {
                int xa = (x + w - 1) % w, xb = (x + 1) % w; float m = 0;
                for (int yy = ya; yy <= yb; yy++) { const float *r = lum + (size_t)yy * w; m = fmaxf(m, fmaxf(r[xa], fmaxf(r[x], r[xb]))); }
                c[x + 1] = c[x] + (m + floor_l) * st;
            }
            e->cdf_rows[y + 1] = e->cdf_rows[y] + c[w];
        }
        e->total = e->cdf_rows[h]; free(lum);
    } else Eenv = SP_PI * fmaxf(v3lum(e->color), 0.0f);
    /* environment share of the light samples: irradiance estimate at a few probe points around the scene */
    float El = 0;
    if (sc->nlights) {
        v3 c = V3(0, 0, 0), ext = V3(1, 1, 1);
        if (sc->nt > 0) { c = v3scale(v3add(sc->bmin, sc->bmax), 0.5f); ext = v3scale(v3sub(sc->bmax, sc->bmin), 0.15f); }
        static const float off[7][3] = {{0, 0, 0}, {1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}, {0, 0, 1}, {0, 0, -1}};
        int save = lp->nee; lp->nee = 1;
        for (int k = 0; k < 7; k++) { v3 P = V3(c.x + off[k][0] * ext.x, c.y + off[k][1] * ext.y, c.z + off[k][2] * ext.z); for (int i = 0; i < sc->nlights; i++) El += weight_i(sc, lp, i, P) / 7; }
        lp->nee = save;
    }
    if (!lp->nee || Eenv <= 0) lp->p_env = 0;
    else if (sc->nlights == 0 || El <= 0) lp->p_env = sc->nlights == 0 ? 1.0f : 0.5f;
    else lp->p_env = lp->uniform ? 1.0f / (sc->nlights + 1) : sp_clamp(Eenv / (Eenv + El), 0.08f, 0.92f);
}

static float env_pdf_dir(const Scene *sc, v3 d) { /* solid-angle pdf, without selection probability */
    const Env *e = &sc->env;
    if (!e->rgb) return 1.0f / (4 * SP_PI);
    float u, v; dir_to_uv(e, d, &u, &v);
    int x = (int)(u * e->w), y = (int)(v * e->h); if (x >= e->w) x = e->w - 1; if (y >= e->h) y = e->h - 1;
    const float *c = e->cdf_cols + (size_t)y * (e->w + 1);
    float st = sqrtf(fmaxf(1 - d.z * d.z, 1e-8f));
    return (c[x + 1] - c[x]) / e->total * e->w * e->h / (2 * SP_PI * SP_PI * st);
}
float sp_env_pdf(const Scene *sc, v3 d) { const LPriv *lp = sc->lights_priv; return lp && lp->p_env > 0 ? env_pdf_dir(sc, d) * lp->p_env : 0; }

/* ================= sampling ================= */
int sp_light_sample(const Scene *sc, v3 P, RNG *rng, LightSample *ls) {
    const LPriv *lp = sc->lights_priv; if (!lp) return 0;
    float u0 = rnd(rng), u1 = rnd(rng), u2 = rnd(rng);
    ls->delta = 0;
    if (u0 < lp->p_env) { /* environment */
        const Env *e = &sc->env; v3 d;
        if (!e->rgb) d = sp_sample_sphere(u1, u2);
        else {
            int y = bsearch_cdf(e->cdf_rows, e->h + 1, u1 * e->total);
            const float *c = e->cdf_cols + (size_t)y * (e->w + 1);
            int x = bsearch_cdf(c, e->w + 1, u2 * c[e->w]);
            float fx = (x + rnd(rng)) / e->w, fy = (y + rnd(rng)) / e->h;
            float th = fy * SP_PI, ph = fx * 2 * SP_PI + e->rotation;
            d = V3(sinf(th) * cosf(ph), sinf(th) * sinf(ph), cosf(th));
        }
        ls->wi = d; ls->dist = SP_INF; ls->L = sp_env_eval(sc, d); ls->pdf = env_pdf_dir(sc, d) * lp->p_env;
        return ls->pdf > 0;
    }
    int n = sc->nlights; if (n <= 0) return 0;
    float wbuf[64], *w = n <= 64 ? wbuf : alloca(sizeof(float) * (size_t)n), sum = 0;
    for (int k = 0; k < n; k++) { w[k] = weight_i(sc, lp, k, P); sum += w[k]; }
    if (!(sum > 0)) return 0;
    float tsel = (u0 - lp->p_env) / (1 - lp->p_env) * sum, acc = 0; int i = 0;
    for (; i < n - 1; i++) { acc += w[i]; if (tsel < acc) break; }
    while (i > 0 && w[i] <= 0) i--;
    if (w[i] <= 0) return 0;
    float sel = (1 - lp->p_env) * w[i] / sum, pdf;
    const Light *L = &sc->lights[i]; const LX *x = &lp->x[i];
    switch (L->type) {
    case SP_LIGHT_RECT: case SP_LIGHT_DISK: {
        float a, b, h; int disk = L->type == SP_LIGHT_DISK; float hh = disk ? L->hw : L->hh;
        SQ q; int sa = use_solid_angle(L, P, &h) && h > 1e-6f;
        if (sa) { sq_init(&q, L, P, h); if (q.S <= 1e-6f) sa = 0; }
        if (sa) {
            float xu, yv; sq_sample(&q, u1, u2, &xu, &yv); a = xu - q.x0 - L->hw; b = yv - q.y0 - hh; pdf = 1 / q.S;
            if (disk && a * a + b * b > L->hw * L->hw) return 0;
        } else {
            if (h <= 1e-6f) return 0;
            if (!disk) { a = (2 * u1 - 1) * L->hw; b = (2 * u2 - 1) * L->hh; } else { sp_sample_disk(u1, u2, &a, &b); a *= L->hw; b *= L->hw; }
            pdf = -1;
        }
        v3 p = v3add(L->pos, v3add(v3scale(L->u, a), v3scale(L->v, b)));
        v3 wv = v3sub(p, P); float d2 = v3dot(wv, wv), d = sqrtf(d2); if (d <= 1e-9f) return 0; wv = v3scale(wv, 1 / d);
        float cl = -v3dot(wv, L->n); if (cl <= 1e-6f) return 0;
        if (pdf < 0) { pdf = d2 / (cl * L->area); /* the pdf must match area_pdf(), which may pick the solid-angle branch only by use_solid_angle */ }
        float f = area_scale(L, x, a, b, cl); if (f <= 0) return 0;
        ls->wi = wv; ls->dist = d; ls->L = v3scale(L->radiance, f); break; }
    case SP_LIGHT_SPHERE: case SP_LIGHT_POINT: case SP_LIGHT_SPOT: {
        v3 wc = v3sub(L->pos, P); float d2 = v3dot(wc, wc), dc = sqrtf(d2), r2 = L->hw * L->hw;
        float f = L->type == SP_LIGHT_SPHERE ? 1 : spot_factor(L, x, P, 1); if (f <= 0) return 0;
        if (x->delta) { if (dc <= 1e-9f) return 0; ls->wi = v3scale(wc, 1 / dc); ls->dist = dc; ls->L = v3scale(L->radiance, f / d2); ls->pdf = sel; ls->delta = 1; return 1; }
        if (d2 <= r2 * 1.0002f) return 0;
        float s2 = r2 / d2, cm = sqrtf(fmaxf(0.0f, 1 - s2)), omc = s2 / (1 + cm);
        float ct = 1 - u1 * omc, st2 = fmaxf(0.0f, 1 - ct * ct), ph = 2 * SP_PI * u2, st = sqrtf(st2);
        v3 axis = v3scale(wc, 1 / dc), t, bb; sp_onb(axis, &t, &bb);
        v3 wv = sp_to_world(V3(st * cosf(ph), st * sinf(ph), ct), t, bb, axis);
        float dist = dc * ct - sqrtf(fmaxf(0.0f, r2 - d2 * st2));
        pdf = 1 / (2 * SP_PI * omc);
        ls->wi = wv; ls->dist = fmaxf(dist, 1e-6f);
        ls->L = L->type == SP_LIGHT_SPHERE ? L->radiance : v3scale(L->radiance, f / (SP_PI * r2)); break; }
    case SP_LIGHT_SUN: {
        v3 t, b, axis = v3neg(L->n); sp_onb(axis, &t, &b);
        float g = sun_gobo(L, x, P), omc = 1 - L->sun_cos;
        float cz = 1 - u1 * omc, sz = sqrtf(fmaxf(0.0f, 1 - cz * cz)), ph = 2 * SP_PI * u2;
        ls->wi = sp_to_world(V3(sz * cosf(ph), sz * sinf(ph), cz), t, b, axis); ls->dist = SP_INF;
        if (x->delta) { ls->L = v3scale(L->radiance, g); ls->pdf = sel; ls->delta = 1; return 1; }
        pdf = 1 / (2 * SP_PI * omc); ls->L = v3scale(L->radiance, g * pdf); break; }
    default: return 0;
    }
    ls->pdf = pdf * sel;
    if (!L->reflect_visible) ls->delta = 1; /* BSDF-sampled rays never see this light: no MIS partner */
    return ls->pdf > 0 && isfinite(ls->pdf);
}

int sp_lights_intersect(const Scene *sc, v3 o, v3 d, float tmax, int camera_ray, v3 *Le, float *pdf, float *tout) {
    const LPriv *lp = sc->lights_priv; int best = -1; float bt = 0, bcl = 1;
    if (!lp) return -1;
    for (int i = 0; i < sc->nlights; i++) {
        const Light *L = &sc->lights[i]; const LX *x = &lp->x[i];
        if (camera_ray ? !L->camera_visible : !L->reflect_visible) continue;
        float t, cl = 1; v3 le;
        switch (L->type) {
        case SP_LIGHT_RECT: case SP_LIGHT_DISK: {
            float dn = v3dot(d, L->n); if (dn >= -1e-6f) continue;
            t = v3dot(v3sub(L->pos, o), L->n) / dn; if (t <= 1e-5f || t >= tmax) continue;
            v3 p = v3sub(v3madd(o, d, t), L->pos); float a = v3dot(p, L->u), b = v3dot(p, L->v);
            if (L->type == SP_LIGHT_RECT ? (fabsf(a) > L->hw || fabsf(b) > L->hh) : (a * a + b * b > L->hw * L->hw)) continue;
            cl = -dn; float f = area_scale(L, x, a, b, cl); if (f <= 0) continue;
            le = v3scale(L->radiance, f); break; }
        case SP_LIGHT_SPHERE: case SP_LIGHT_POINT: case SP_LIGHT_SPOT: {
            if (x->delta) continue;
            v3 oc = v3sub(o, L->pos); float b = v3dot(oc, d), c = v3dot(oc, oc) - L->hw * L->hw, disc = b * b - c;
            if (disc <= 0 || c <= 0) continue;
            t = -b - sqrtf(disc); if (t <= 1e-5f || t >= tmax) continue;
            if (L->type == SP_LIGHT_SPHERE) le = L->radiance;
            else { float f = spot_factor(L, x, o, 1); if (f <= 0) continue; le = v3scale(L->radiance, f / (SP_PI * L->hw * L->hw)); }
            break; }
        case SP_LIGHT_SUN: {
            if (x->delta || tmax < 1e29f || -v3dot(d, L->n) < L->sun_cos) continue;
            t = SP_INF; le = v3scale(L->radiance, sun_gobo(L, x, o) / (2 * SP_PI * (1 - L->sun_cos)));
            if (best >= 0) continue;
            best = i; bt = t; *Le = le; continue; }
        default: continue;
        }
        tmax = t; best = i; bt = t; bcl = cl; *Le = le;
    }
    if (best < 0) return -1;
    *tout = bt; *pdf = 0;
    if (!lp->nee) return best;
    float sum = 0, wb = 0;
    for (int k = 0; k < sc->nlights; k++) { float w = weight_i(sc, lp, k, o); sum += w; if (k == best) wb = w; }
    if (!(sum > 0) || wb <= 0) return best;
    const Light *L = &sc->lights[best]; float pd;
    switch (L->type) {
    case SP_LIGHT_RECT: case SP_LIGHT_DISK: pd = area_pdf(L, o, bt, bcl); break;
    case SP_LIGHT_SUN: pd = 1 / (2 * SP_PI * (1 - L->sun_cos)); break;
    default: { v3 oc = v3sub(o, L->pos); pd = cone_pdf(v3dot(oc, oc), L->hw * L->hw); break; }
    }
    *pdf = pd * (1 - lp->p_env) * wb / sum;
    return best;
}
