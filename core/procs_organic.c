/* procs_organic.c - procedural shader layers for natural / organic materials: stone, wood, hides, textiles, ground.
 *
 * Conventions used by every layer in this file:
 *   - solid 3D textures in object space (hit->Po, metres) at REAL-WORLD scale; no UVs. 2D patterns (weaves, diamond
 *     embossing) are projected triplanar-style along the dominant object-space normal axis.
 *   - the material's constant `base` colour is the ground colour of the layer; extra colours are parameters.
 *   - every feature is faded out when it becomes smaller than the pixel footprint (no aliasing sparkle) and bump /
 *     probe work is skipped on secondary bounces (hit->depth > 0).
 *   - `seed` shifts the pattern so two objects made of the same material do not look identical. */
#include "sp_procs.h"

#define PF(i) (pp[4 * (i)])
#define PV(i) V3(pp[4 * (i)], pp[4 * (i) + 1], pp[4 * (i) + 2])
#define EVAL_ARGS const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng
#define NP(t) ((int)(sizeof(t) / sizeof((t)[0])))

/* ------------------------------------------------------------------ helpers */
static inline float sat(float x) { return sp_clamp(x, 0, 1); }
static inline float n01(v3 p) { return sp_noise3(p) * 0.5f + 0.5f; }
static inline float fp_of(const Hit *hit) { float f = hit->footprint; if (hit->depth > 0) f = fmaxf(f, hit->t * 2e-3f); return fmaxf(f, 1e-7f); }
/* 1 when a feature of size `feat` (metres) is resolved by the pixel footprint radius `fp`, 0 when it is sub-pixel */
static inline float fade(float feat, float fp) { return 1 - sp_smoothstep(0.22f, 0.9f, fp / fmaxf(feat, 1e-9f)); }
static inline v3 seed_off(float s) { return V3(s * 1.37f, s * -0.83f, s * 0.59f); }
static inline v3 noise3v(v3 q) { return V3(sp_noise3(q), sp_noise3(v3add(q, V3(19.1f, 33.4f, 47.2f))), sp_noise3(v3add(q, V3(-74.7f, 12.3f, 8.8f)))); }
static inline float hash_f(float id, uint32_t k) { return (sp_hash_u((uint32_t)(id * 16777216.0f) + k * 0x9e3779b9U) >> 8) * (1.0f / 16777216.0f); }
static inline v3 obj_normal(const Scene *sc, const Hit *hit) { return v3norm(sp_world_dir_to_obj(sc, hit, hit->front ? hit->Ng : v3neg(hit->Ng))); }
static inline v3 safe_axis(v3 a) { float l = v3len(a); return l > 1e-6f ? v3scale(a, 1 / l) : V3(0, 0, 1); }
static inline v3 vpow(v3 c, float e) { return V3(powf(fmaxf(c.x, 0), e), powf(fmaxf(c.y, 0), e), powf(fmaxf(c.z, 0), e)); }
static inline float cavity(const Scene *sc, const Hit *hit, float radius, RNG *rng, float fallback) {
    return (hit->depth == 0 && hit->tri >= 0) ? sp_probe_cavity(sc, hit, radius, rng) : fallback;
}
/* bump with footprint-aware step; `feat` = smallest feature size of the height field (metres) */
static inline void bump(const Scene *sc, const Hit *hit, MatSample *ms, sp_height_fn h, void *ud, float feat, float strength) {
    if (hit->depth > 0 || strength <= 0) return;
    float fp = fp_of(hit), f = fade(feat, fp);
    if (f <= 0.01f) return;
    ms->N = sp_bump(sc, hit, ms->N, h, ud, fmaxf(fp * 0.75f, feat * 0.06f), strength * f);
}
/* crystalline / granular glints: each grain tilts the normal a little and some grains are cleaner facets */
static float sparkle(const Scene *sc, const Hit *hit, MatSample *ms, v3 p, float size, float amount) {
    if (hit->depth > 0 || amount <= 0) return 0.5f;
    float f = fade(size, fp_of(hit)) * amount;
    if (f <= 0.01f) return 0.5f;
    float id; sp_voronoi(v3scale(p, 1 / size), 1, NULL, NULL, &id);
    uint32_t h = sp_hash_u((uint32_t)(id * 16777216.0f));
    v3 r = V3((h & 1023) / 511.5f - 1, ((h >> 10) & 1023) / 511.5f - 1, ((h >> 20) & 1023) / 511.5f - 1);
    ms->N = v3norm(v3madd(ms->N, sp_obj_dir_to_world(sc, hit, r), 0.10f * f));
    if ((h >> 30) == 3) ms->roughness *= 1 - 0.45f * sat(f);
    return id;
}
/* dominant-axis 2D projection for patterns that need a plane (weaves, embossing): returns u,v in metres */
static inline void planar_uv(const Scene *sc, const Hit *hit, v3 p, float *u, float *v, int *axis) {
    v3 n = obj_normal(sc, hit); float ax = fabsf(n.x), ay = fabsf(n.y), az = fabsf(n.z);
    if (az >= ax && az >= ay) { *u = p.x; *v = p.y; *axis = 2; } else if (ax >= ay) { *u = p.y; *v = p.z; *axis = 0; } else { *u = p.x; *v = p.z; *axis = 1; }
}
static inline v3 planar_p(v3 p, int axis) { return axis == 2 ? V3(p.x, p.y, 0) : axis == 0 ? V3(p.y, p.z, 0) : V3(p.x, p.z, 0); }

/* ================================================================== A. STONE */
/* ---- marble: warm calcite ground, cloudy drift, sparse soft veins on warped sheets, crystal sparkle, polish/patina */
static const SpParamDef P_MARBLE[] = {
    {"vein_color", {0.40f, 0.42f, 0.46f, 0}, 3, "colour of the veins (grey-blue for Carrara, gold for Calacatta, white for Nero Marquina)"},
    {"vein_amount", {0.35f, 0, 0, 0}, 1, "0..1 how much of the stone carries veins and how strong they are (statuary 0.2, Calacatta 0.9)"},
    {"vein_scale", {0.12f, 0, 0, 0}, 1, "typical spacing between main veins in metres"},
    {"vein_width", {1.0f, 0, 0, 0}, 1, "relative vein thickness: 1 = hairline 1-3 mm with a smoky halo, 4 = bold bands"},
    {"vein_fine", {0.5f, 0, 0, 0}, 1, "0..1 strength of the secondary network of finer, fainter veins"},
    {"cloud_color", {0.60f, 0.62f, 0.66f, 0}, 3, "colour the ground drifts toward in cloudy patches"},
    {"cloud_amount", {0.30f, 0, 0, 0}, 1, "0..1 strength of the cloudy tonal drift"},
    {"cloud_scale", {0.15f, 0, 0, 0}, 1, "size of cloudy patches in metres"},
    {"warp", {1.0f, 0, 0, 0}, 1, "how strongly vein sheets are folded and warped (0 = flat parallel sheets)"},
    {"sparkle", {0.5f, 0, 0, 0}, 1, "0..1 crystalline glints of calcite grains (visible in close-ups at grazing light)"},
    {"grain_size", {0.0005f, 0, 0, 0}, 1, "calcite crystal size in metres (statuary 0.0003-0.0006, Pentelic/Thasos up to 0.002)"},
    {"polish", {0.6f, 0, 0, 0}, 1, "0..1 polish of exposed high points (1 = mirror honed); recesses found by the cavity probe stay matte"},
    {"patina", {0.0f, 0, 0, 0}, 1, "0..1 age: yellowed surface, dust and grime in recesses, dulled polish"},
    {"patina_color", {0.80f, 0.66f, 0.44f, 0}, 3, "multiplicative tint of the aged surface (warm ochre by default)"},
    {"pits", {0.0f, 0, 0, 0}, 1, "0..1 density of tiny weathering pits"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset; change to get a different block of stone"},
};
/* a family of warped, roughly parallel sheets through the volume (level sets of plane + turbulence): where the surface
 * cuts a sheet you get a long wandering vein that never closes into the loops a plain noise contour would give */
static float vein_sheet(v3 q, v3 d, float turb, float width, float minw, float *halo, float *opacity) {
    float f = v3dot(q, d) + turb * (sp_noise3(v3scale(q, 0.7f)) + 0.4f * sp_noise3(v3add(v3scale(q, 1.9f), V3(8.3f, 2.9f, 6.1f))));
    float a = fabsf(f - floorf(f + 0.5f));
    float wv = width * (0.45f + 1.1f * n01(v3add(v3scale(q, 1.7f), V3(5.2f, 1.3f, 9.1f))));
    float we = fminf(fmaxf(wv, minw), 0.45f), hl = 1 - sp_smoothstep(0, fminf(we * 4.5f, 0.5f), a);
    *opacity = fminf(wv / we, 1.0f); *halo = hl * hl;
    return 1 - sp_smoothstep(we * 0.1f, we, a);
}
static void ev_marble(EVAL_ARGS) {
    v3 vein_col = PV(0); float vamt = sat(PF(1)), vscale = fmaxf(PF(2), 1e-3f), vwidth = fmaxf(PF(3), 0.05f), vfine = sat(PF(4));
    v3 cloud_col = PV(5); float camt = sat(PF(6)), cscale = fmaxf(PF(7), 1e-3f), warp = PF(8), spark = PF(9), gsize = fmaxf(PF(10), 5e-5f);
    float polish = sat(PF(11)), patina = sat(PF(12)); v3 pat_col = PV(13); float pits = sat(PF(14));
    float fp = fp_of(hit); int primary = hit->depth == 0;
    v3 p = v3add(hit->Po, seed_off(PF(15)));
    v3 pw = v3madd(p, noise3v(v3scale(p, 0.55f / vscale)), 0.5f * vscale * warp);
    if (primary) pw = v3madd(pw, noise3v(v3scale(p, 2.3f / vscale)), 0.10f * vscale * warp);
    v3 base = ms->base;
    /* cloudy drift */
    float c = sp_fbm(v3scale(pw, 1 / cscale), primary ? 4 : 2, 2.1f, 0.55f) * 0.5f + 0.5f;
    c = sp_smoothstep(0.30f, 0.80f, c);
    float c2 = n01(v3add(v3scale(p, 0.31f / cscale), V3(3.1f, 8.2f, 1.9f)));           /* very broad tonal drift */
    base = v3lerp(base, cloud_col, camt * (0.75f * c + 0.25f * c2) * 0.6f);
    /* veins: thin bands around the zero level of an anisotropic noise = warped, roughly parallel sheets in the block */
    float v = 0;
    if (vamt > 0) {
        const v3 d = {0.287f, 0.431f, 0.855f}, d2 = {-0.704f, 0.503f, 0.503f};
        v3 q = v3scale(pw, 1 / vscale);
        float minw = 1.6f * fp / vscale, halo, op;
        float core = vein_sheet(q, d, 0.9f * warp, 0.030f * vwidth, minw, &halo, &op);
        float th = sp_mix(0.42f, -0.40f, vamt);
        float m = sp_smoothstep(th, th + 0.40f, sp_noise3(v3add(v3scale(pw, 0.45f / vscale), V3(11.3f, 4.7f, 2.2f))));
        float inten = 0.45f + 0.55f * n01(v3add(v3scale(q, 0.9f), V3(1.7f, 9.2f, 4.4f)));
        v = (core * op * 0.70f + halo * 0.30f * fminf(vwidth, 1.0f)) * m * inten * sp_mix(0.70f, 1.0f, vamt);
        if (vfine > 0) {
            v3 q2 = v3add(v3scale(pw, 2.9f / vscale), V3(7.7f, 3.1f, 5.5f));
            float core2 = vein_sheet(q2, d2, 1.1f * warp, 0.050f * vwidth, minw * 2.9f, &halo, &op);
            float m2 = sp_smoothstep(th + 0.05f, th + 0.5f, sp_noise3(v3add(v3scale(pw, 1.1f / vscale), V3(2.3f, 14.7f, 6.2f))));
            v += (core2 * op * 0.50f + halo * 0.15f * fminf(vwidth, 1.0f)) * m2 * vfine;
        }
        v = sat(v);
        base = v3lerp(base, vein_col, v);
    }
    /* calcite crystals: tiny brightness variation + facet glints */
    float gid = sparkle(sc, hit, ms, p, gsize, spark);
    base = v3scale(base, 1 + (gid - 0.5f) * 0.05f * sat(spark) * fade(gsize, fp));
    /* polish on exposed surfaces, matte in recesses */
    float cav = (polish > 0 || patina > 0) ? cavity(sc, hit, 0.012f, rng, 0.2f) : 0;
    float cm = sp_smoothstep(0.12f, 0.75f, cav);
    float rough = sp_mix(ms->roughness, 0.09f, polish);
    rough = sp_mix(rough, fmaxf(ms->roughness, 0.62f), cm) + 0.06f * v;
    float sss_k = 1 - 0.55f * v;
    if (patina > 0) {
        float n = sp_fbm(v3scale(p, 9.0f), primary ? 3 : 2, 2.0f, 0.5f) * 0.5f + 0.5f;
        float y = patina * (0.40f + 0.60f * n);
        base = v3mul(base, v3lerp(V3(1, 1, 1), pat_col, y));
        float up = sat(obj_normal(sc, hit).z);
        float dust = patina * sat(cm * 0.9f + 0.30f * up * up * n);
        base = v3lerp(base, v3mul(V3(0.34f, 0.29f, 0.22f), v3lerp(V3(1, 1, 1), base, 0.5f)), dust * 0.7f);
        rough = sp_mix(rough, fmaxf(rough, 0.55f), patina * 0.7f); rough = sp_mix(rough, 0.85f, dust * 0.8f);
        sss_k *= 1 - 0.5f * dust;
    }
    if (pits > 0 && primary) {
        const float ps = 0.0022f; float f = fade(ps * 0.4f, fp);
        if (f > 0.01f) {
            float f1, id; sp_voronoi(v3scale(p, 1 / ps), 1, &f1, NULL, &id);
            if (id < 0.30f * pits) {
                float k = (1 - sp_smoothstep(0.08f, 0.10f + 0.22f * hash_f(id, 3), f1)) * f;
                base = v3scale(base, 1 - 0.55f * k); rough = sp_mix(rough, 0.9f, k);
            }
        }
    }
    ms->base = base; ms->roughness = sp_clamp(rough, 0.03f, 1); ms->subsurface *= sss_k;
}

/* ---- granite: interlocking mineral grains (feldspar = base, quartz, dark mica/hornblende) */
static const SpParamDef P_GRANITE[] = {
    {"color2", {0.55f, 0.55f, 0.56f, 0}, 3, "second mineral (grey translucent quartz)"},
    {"color3", {0.03f, 0.03f, 0.035f, 0}, 3, "dark mineral (biotite mica / hornblende)"},
    {"grain_size", {0.003f, 0, 0, 0}, 1, "crystal size in metres (fine 0.001, coarse 0.008)"},
    {"color2_amount", {0.30f, 0, 0, 0}, 1, "0..1 fraction of grains of the second mineral"},
    {"dark_amount", {0.15f, 0, 0, 0}, 1, "0..1 fraction of dark grains"},
    {"clustering", {0.5f, 0, 0, 0}, 1, "0..1 how much minerals clump into patches"},
    {"polish", {0.8f, 0, 0, 0}, 1, "0..1 polish (0 keeps the material roughness, 1 = mirror polished slab)"},
    {"sparkle", {0.5f, 0, 0, 0}, 1, "0..1 mica glints"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
static void ev_granite(EVAL_ARGS) {
    v3 c2 = PV(0), c3 = PV(1); float gs = fmaxf(PF(2), 1e-4f), a2 = sat(PF(3)), a3 = sat(PF(4)), cl = PF(5), polish = sat(PF(6)), spark = sat(PF(7));
    v3 p = v3add(hit->Po, seed_off(PF(8))); float fp = fp_of(hit), f = fade(gs, fp);
    float a1 = fmaxf(1 - a2 - a3, 0);
    v3 avg = v3add(v3add(v3scale(ms->base, a1), v3scale(c2, a2)), v3scale(c3, a3 * 1.15f));
    float patch = sp_noise3(v3scale(p, 0.12f / gs)) * cl;
    avg = v3scale(avg, 1 + 0.12f * patch);
    float rough = sp_mix(ms->roughness, 0.07f, polish);
    if (f > 0.01f && hit->depth == 0) {
        float f1, f2, id; sp_voronoi(v3scale(p, 1 / gs), 1, &f1, &f2, &id);
        float k = id + patch * 0.35f; v3 c; int dark = 0;
        if (k < a3) { c = c3; dark = 1; } else if (k < a3 + a2) c = c2; else c = ms->base;
        c = v3scale(c, 0.82f + 0.36f * hash_f(id, 1));
        float g1, gid; sp_voronoi(v3add(v3scale(p, 2.6f / gs), V3(4.1f, 2.2f, 7.7f)), 1, &g1, NULL, &gid);
        if (gid < a3 * 0.6f) { c = v3lerp(c, c3, 0.85f); dark = 1; }
        c = v3scale(c, 0.90f + 0.10f * sp_smoothstep(0, 0.10f, f2 - f1));
        ms->base = v3lerp(avg, c, f);
        if (dark && spark > 0) { rough = sp_mix(rough, rough * 0.5f, f * spark);
            v3 r = V3(hash_f(id, 5) - 0.5f, hash_f(id, 6) - 0.5f, hash_f(id, 7) - 0.5f);
            ms->N = v3norm(v3madd(ms->N, sp_obj_dir_to_world(sc, hit, r), 0.25f * f * spark)); }
    } else ms->base = avg;
    ms->roughness = rough;
}

/* ---- sedimentary stone: bedding bands + grains + pores (registered as sandstone, limestone, travertine) */
#define SEDIMENT_PARAMS(bc0, bc1, bc2, bs, ba, gs, ga, gb, pa, ps, pf, fla, pol) { \
    {"bed_color", {bc0, bc1, bc2, 0}, 3, "colour of the darker/richer bedding layers"}, \
    {"bed_scale", {bs, 0, 0, 0}, 1, "thickness of bedding layers in metres"}, \
    {"bed_amount", {ba, 0, 0, 0}, 1, "0..1 contrast of the bedding"}, \
    {"axis", {0, 0, 1, 0}, 3, "object-space direction perpendicular to the beds (layers stack along it)"}, \
    {"grain_size", {gs, 0, 0, 0}, 1, "sand grain size in metres"}, \
    {"grain_amount", {ga, 0, 0, 0}, 1, "0..1 colour contrast between grains"}, \
    {"grain_bump", {gb, 0, 0, 0}, 1, "0..1 roughness relief of the grains"}, \
    {"pore_amount", {pa, 0, 0, 0}, 1, "0..1 density of open pores / voids (travertine)"}, \
    {"pore_size", {ps, 0, 0, 0}, 1, "pore size in metres"}, \
    {"pore_fill", {pf, 0, 0, 0}, 1, "0..1 pores filled with resin/grout (flat, lighter) instead of open dark voids"}, \
    {"fleck_color", {0.45f, 0.25f, 0.12f, 0}, 3, "colour of iron spots / shell fragments"}, \
    {"fleck_amount", {fla, 0, 0, 0}, 1, "0..1 density of flecks"}, \
    {"polish", {pol, 0, 0, 0}, 1, "0..1 honed/polished finish (0 keeps material roughness)"}, \
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"} }
static const SpParamDef P_SANDSTONE[] = SEDIMENT_PARAMS(0.55f, 0.36f, 0.22f, 0.025f, 0.45f, 0.0006f, 0.5f, 0.6f, 0.0f, 0.004f, 0.0f, 0.15f, 0.0f);
static const SpParamDef P_LIMESTONE[] = SEDIMENT_PARAMS(0.62f, 0.58f, 0.48f, 0.06f, 0.25f, 0.0004f, 0.25f, 0.3f, 0.08f, 0.003f, 0.0f, 0.25f, 0.0f);
static const SpParamDef P_TRAVERTINE[] = SEDIMENT_PARAMS(0.56f, 0.44f, 0.30f, 0.018f, 0.55f, 0.0005f, 0.15f, 0.15f, 0.55f, 0.005f, 0.0f, 0.05f, 0.4f);
typedef struct { v3 ax; float gs, gb, pa, ps, pfill, seed; } SedUD;
static float sed_pore(const SedUD *u, v3 p, float *idout) {
    float h = v3dot(p, u->ax); v3 q = v3scale(v3madd(p, u->ax, h * 1.6f), 1 / u->ps);       /* voids flattened along the beds */
    q = v3madd(q, noise3v(v3scale(q, 1.9f)), 0.25f);
    float f1, id; sp_voronoi(q, 1, &f1, NULL, &id); if (idout) *idout = id;
    float dens = u->pa * (0.35f + 1.3f * n01(v3add(v3scale(u->ax, h * 0.7f / u->ps), V3(u->seed, 3.3f, 1.1f))));
    if (id >= dens) return 0;
    float r = 0.12f + 0.33f * hash_f(id, 2);
    return 1 - sp_smoothstep(r * 0.6f, r, f1);
}
static float sed_h(v3 p, void *ud) {
    const SedUD *u = ud; float h = 0;
    if (u->gb > 0) h += u->gb * u->gs * 0.35f * sp_fbm(v3scale(p, 1 / u->gs), 2, 2.2f, 0.5f);
    if (u->pa > 0) h -= sed_pore(u, p, NULL) * u->ps * 0.5f * (1 - u->pfill);
    return h;
}
static void ev_sediment(EVAL_ARGS) {
    v3 bedc = PV(0); float bs = fmaxf(PF(1), 1e-4f), ba = sat(PF(2)); v3 ax = safe_axis(PV(3));
    float gs = fmaxf(PF(4), 5e-5f), ga = sat(PF(5)), gb = sat(PF(6)), pa = sat(PF(7)), ps = fmaxf(PF(8), 2e-4f), pfill = sat(PF(9));
    v3 flc = PV(10); float fla = sat(PF(11)), polish = sat(PF(12));
    v3 p = v3add(hit->Po, seed_off(PF(13))); float fp = fp_of(hit); int primary = hit->depth == 0;
    float h = v3dot(p, ax); v3 lat = v3madd(p, ax, -h);
    float t = h / bs + 0.5f * sp_noise3(v3scale(p, 0.35f / bs));
    v3 q = v3madd(v3scale(lat, 0.06f / bs), ax, t);
    float b = sp_fbm(q, primary ? 4 : 2, 2.3f, 0.6f) * 0.5f + 0.5f; b = sp_smoothstep(0.30f, 0.72f, b);
    float bf = fade(bs * 0.5f, fp);
    v3 base = v3lerp(ms->base, bedc, ba * sp_mix(0.5f, b, bf));
    base = v3scale(base, 1 + 0.10f * sp_noise3(v3scale(p, 7.0f)));                               /* broad blotches */
    float rough = sp_mix(ms->roughness, 0.18f, polish);
    if (primary) {
        float gf = fade(gs, fp);
        if (gf > 0.01f && ga > 0) {
            float id; sp_voronoi(v3scale(p, 1 / gs), 1, NULL, NULL, &id);
            base = v3scale(base, 1 + (id - 0.5f) * 0.45f * ga * gf);
            if (hash_f(id, 4) < 0.03f) rough *= 1 - 0.5f * gf;                                    /* quartz glints */
        }
        if (fla > 0) {
            float fs = gs * 6, ff = fade(fs * 0.5f, fp);
            if (ff > 0.01f) { float f1, id; sp_voronoi(v3add(v3scale(p, 1 / fs), V3(9.1f, 2.7f, 5.3f)), 1, &f1, NULL, &id);
                if (id < 0.12f * fla) base = v3lerp(base, flc, ff * 0.8f * (1 - sp_smoothstep(0.15f, 0.42f, f1))); }
        }
        SedUD u = {ax, gs, gb * (1 - polish), pa, ps, pfill, PF(13)};
        if (pa > 0) {
            float pf = fade(ps * 0.5f, fp), id, k = sed_pore(&u, p, &id) * pf;
            v3 open = v3scale(base, 0.28f), filled = v3add(v3scale(base, 0.80f), V3(0.08f, 0.075f, 0.06f));
            base = v3lerp(base, v3lerp(open, filled, pfill), k); rough = sp_mix(rough, sp_mix(0.9f, rough * 0.8f, pfill), k);
            base = v3scale(base, 1 - 0.08f * pa * (1 - pf));
        }
        if (u.gb > 0 || pa > 0) bump(sc, hit, ms, sed_h, &u, pa > 0 ? fminf(ps * 0.4f, gs * 2) : gs, 1.0f);
    }
    ms->base = base; ms->roughness = rough;
}

/* ---- slate: cleft foliation steps, fine lineation, colour drift, rust */
static const SpParamDef P_SLATE[] = {
    {"color2", {0.16f, 0.19f, 0.20f, 0}, 3, "second tone the slate drifts toward (green/blue/purple greys)"},
    {"variation", {0.5f, 0, 0, 0}, 1, "0..1 strength of the tonal drift"},
    {"cleft_scale", {0.05f, 0, 0, 0}, 1, "size of cleft plates in metres"},
    {"cleft_height", {0.0008f, 0, 0, 0}, 1, "height of the riven steps in metres (0 = honed flat)"},
    {"rust_color", {0.40f, 0.22f, 0.10f, 0}, 3, "iron-stain colour"},
    {"rust_amount", {0.15f, 0, 0, 0}, 1, "0..1 amount of rusty staining along cleft edges"},
    {"axis", {0, 0, 1, 0}, 3, "object-space normal of the cleavage plane"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { v3 ax; float cs, ch; } SlateUD;
static float slate_steps(const SlateUD *u, v3 p, float *edge) {
    v3 q = v3scale(v3madd(p, u->ax, -0.8f * v3dot(p, u->ax)), 1 / u->cs);
    q = v3madd(q, noise3v(v3scale(q, 0.7f)), 0.5f);
    float n = sp_fbm(q, 3, 2.0f, 0.5f) * 3.5f, fl = floorf(n), fr = n - fl;
    float s = sp_smoothstep(0.0f, 0.12f, fr);
    if (edge) *edge = 1 - sp_smoothstep(0.0f, 0.3f, fr);
    return fl + s + 0.15f * fr;
}
static float slate_h(v3 p, void *ud) {
    const SlateUD *u = ud;
    return u->ch * (slate_steps(u, p, NULL) + 0.15f * sp_noise3(v3scale(p, 14.0f / u->cs)) + 0.05f * sp_noise3(v3scale(p, 60.0f / u->cs)));
}
static void ev_slate(EVAL_ARGS) {
    v3 c2 = PV(0); float var = sat(PF(1)), cs = fmaxf(PF(2), 1e-3f), ch = fmaxf(PF(3), 0); v3 rc = PV(4); float ra = sat(PF(5));
    SlateUD u = {safe_axis(PV(6)), cs, ch}; v3 p = v3add(hit->Po, seed_off(PF(7)));
    float edge, st = slate_steps(&u, p, &edge);
    float d = sp_fbm(v3scale(p, 0.6f / cs), 3, 2.0f, 0.5f) * 0.5f + 0.5f;
    v3 base = v3lerp(ms->base, c2, var * sp_smoothstep(0.3f, 0.7f, d));
    base = v3scale(base, 1 + 0.06f * sinf(st * 2.4f));
    float rust = ra * edge * sp_smoothstep(0.45f, 0.75f, n01(v3scale(p, 1.3f / cs)));
    base = v3lerp(base, rc, sat(rust));
    ms->base = base; ms->roughness = sp_clamp(ms->roughness + 0.12f * (d - 0.5f) + 0.2f * rust, 0.05f, 1);
    if (ch > 0) bump(sc, hit, ms, slate_h, &u, cs * 0.05f, 1.0f);
}

/* ---- concrete: cement paste mottling, sand, aggregate, bug holes, formwork marks, stains */
static const SpParamDef P_CONCRETE[] = {
    {"mottle", {0.5f, 0, 0, 0}, 1, "0..1 cloudy tonal variation of the cement paste"},
    {"aggregate_color", {0.42f, 0.40f, 0.37f, 0}, 3, "colour of exposed stones"},
    {"aggregate_amount", {0.15f, 0, 0, 0}, 1, "0..1 how much aggregate shows through (0 = smooth cast face, 1 = exposed/ground)"},
    {"aggregate_size", {0.008f, 0, 0, 0}, 1, "stone size in metres"},
    {"pinholes", {0.4f, 0, 0, 0}, 1, "0..1 density of bug holes (air voids)"},
    {"pinhole_size", {0.003f, 0, 0, 0}, 1, "largest bug-hole diameter in metres"},
    {"form_spacing", {0.0f, 0, 0, 0}, 1, "spacing of formwork board lines in metres along `form_axis` (0 = none)"},
    {"form_axis", {0, 0, 1, 0}, 3, "object-space direction across the formwork boards"},
    {"form_amount", {0.5f, 0, 0, 0}, 1, "0..1 strength of board lines and board-to-board tone steps"},
    {"stain_color", {0.20f, 0.19f, 0.17f, 0}, 3, "colour of damp / dirt stains"},
    {"stain_amount", {0.2f, 0, 0, 0}, 1, "0..1 amount of vertical streak staining (runs along -Z in object space)"},
    {"grain_bump", {0.5f, 0, 0, 0}, 1, "0..1 fine sandy surface relief"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { float gb, pin, pins, fsp, fam; v3 fax; } ConcUD;
static float conc_pin(const ConcUD *u, v3 p) {
    float f1, id; sp_voronoi(v3scale(p, 1 / (u->pins * 2.5f)), 1, &f1, NULL, &id);
    if (id >= 0.35f * u->pin) return 0;
    float r = 0.06f + 0.14f * hash_f(id, 2) * hash_f(id, 3);
    return 1 - sp_smoothstep(r * 0.7f, r, f1);
}
static float conc_form(const ConcUD *u, v3 p, float *board) {
    float t = v3dot(p, u->fax) / u->fsp, fl = floorf(t), fr = t - fl; if (board) *board = fl;
    float d = fminf(fr, 1 - fr) * u->fsp;                    /* metres to the nearest joint */
    return 1 - sp_smoothstep(0.0004f, 0.0018f, d);
}
static float conc_h(v3 p, void *ud) {
    const ConcUD *u = ud;
    float h = u->gb * 6e-5f * (sp_noise3(v3scale(p, 1800.0f)) + 0.6f * sp_noise3(v3scale(p, 520.0f))) + 2.5e-4f * sp_noise3(v3scale(p, 22.0f));
    if (u->pin > 0) h -= conc_pin(u, p) * u->pins * 0.5f;
    if (u->fsp > 0) h += conc_form(u, p, NULL) * 4e-4f * u->fam;
    return h;
}
static void ev_concrete(EVAL_ARGS) {
    float mot = sat(PF(0)); v3 agc = PV(1); float aga = sat(PF(2)), ags = fmaxf(PF(3), 5e-4f), pin = sat(PF(4)), pins = fmaxf(PF(5), 3e-4f);
    float fsp = fmaxf(PF(6), 0); v3 fax = safe_axis(PV(7)); float fam = sat(PF(8)); v3 stc = PV(9); float sta = sat(PF(10)), gb = sat(PF(11));
    v3 p = v3add(hit->Po, seed_off(PF(12))); float fp = fp_of(hit); int primary = hit->depth == 0;
    float m = sp_fbm(v3scale(p, 4.0f), primary ? 4 : 2, 2.2f, 0.55f), m2 = sp_noise3(v3scale(p, 31.0f));
    v3 base = v3scale(ms->base, 1 + mot * (0.22f * m + 0.07f * m2 * fade(0.03f, fp)));
    float rough = ms->roughness + 0.1f * m * mot;
    ConcUD u = {gb, pin, pins, fsp, fam, fax};
    if (fsp > 0) { float board, line = conc_form(&u, p, &board) * fade(0.002f, fp);
        base = v3scale(base, (1 + fam * 0.10f * (sp_hash1f(board * 0.37f + 0.11f) - 0.5f)) * (1 - 0.25f * fam * line)); }
    if (sta > 0) {
        float s = sp_fbm(V3(p.x * 14.0f, p.y * 14.0f, p.z * 0.9f), 3, 2.0f, 0.5f) * 0.5f + 0.5f;
        s = sp_smoothstep(0.52f, 0.85f, s) * sta; base = v3lerp(base, stc, s * 0.7f); rough += 0.1f * s;
    }
    if (primary) {
        float af = fade(ags * 0.5f, fp);
        if (aga > 0 && af > 0.01f) {
            float f1, f2, id; sp_voronoi(v3scale(p, 1 / ags), 0.9f, &f1, &f2, &id);
            float r = 0.20f + 0.22f * hash_f(id, 1), k = (1 - sp_smoothstep(r * 0.85f, r, f1)) * af;
            k *= sp_smoothstep(1 - aga, 1 - aga + 0.25f, hash_f(id, 2) * 0.6f + 0.4f * n01(v3scale(p, 9.0f)) + aga * 0.4f);
            base = v3lerp(base, v3scale(agc, 0.6f + 0.8f * hash_f(id, 4)), k * 0.85f); rough = sp_mix(rough, rough * 0.75f, k);
        }
        if (pin > 0) { float k = conc_pin(&u, p) * fade(pins * 0.3f, fp); base = v3scale(base, 1 - 0.7f * k); rough = sp_mix(rough, 0.95f, k); }
        bump(sc, hit, ms, conc_h, &u, pin > 0 ? fminf(pins * 0.3f, 0.0006f) : 0.0006f, 1.0f);
    }
    ms->base = base; ms->roughness = sp_clamp(rough, 0.05f, 1);
}

/* ---- plaster / stucco / fired clay: trowel sweeps, burnish variation, mottling, grain, pits */
#define PLASTER_PARAMS(ts, ta, mo, m0, m1, m2, gs, ga, pi, bu) { \
    {"trowel_scale", {ts, 0, 0, 0}, 1, "length of trowel / hand strokes in metres"}, \
    {"trowel_amount", {ta, 0, 0, 0}, 1, "0..1 relief of the strokes (0 = perfectly flat, 1 = rustic hand-applied)"}, \
    {"mottle", {mo, 0, 0, 0}, 1, "0..1 cloudy colour variation"}, \
    {"mottle_color", {m0, m1, m2, 0}, 3, "colour of the mottling (darker damp patches, fire marks on terracotta)"}, \
    {"grain_size", {gs, 0, 0, 0}, 1, "sand/grog grain size in metres"}, \
    {"grain_amount", {ga, 0, 0, 0}, 1, "0..1 grain relief and speckle"}, \
    {"pits", {pi, 0, 0, 0}, 1, "0..1 density of small pits and air holes"}, \
    {"burnish", {bu, 0, 0, 0}, 1, "0..1 trowel burnishing: smoother, slightly darker glossy patches on high spots"}, \
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"} }
static const SpParamDef P_PLASTER[] = PLASTER_PARAMS(0.12f, 0.35f, 0.3f, 0.62f, 0.60f, 0.56f, 0.0004f, 0.3f, 0.1f, 0.3f);
static const SpParamDef P_TERRACOTTA[] = PLASTER_PARAMS(0.08f, 0.2f, 0.5f, 0.32f, 0.14f, 0.08f, 0.0007f, 0.6f, 0.35f, 0.15f);
typedef struct { float ts, ta, gs, ga, pits; } PlasterUD;
static float plaster_sweep(const PlasterUD *u, v3 p) {
    v3 q = v3scale(p, 1 / u->ts); v3 w = noise3v(v3scale(q, 0.6f));
    v3 s = v3add(q, v3scale(w, 1.4f));                                    /* swirling strokes: strongly warped stretched noise */
    return sp_noise3(V3(s.x * 6.0f, s.y * 1.2f, s.z * 3.0f)) * 0.6f + sp_noise3(v3scale(s, 1.1f)) * 0.8f;
}
static float plaster_pit(const PlasterUD *u, v3 p) {
    const float ps = 0.004f; float f1, id; sp_voronoi(v3scale(p, 1 / ps), 1, &f1, NULL, &id);
    if (id >= 0.3f * u->pits) return 0;
    float r = 0.05f + 0.2f * hash_f(id, 2) * hash_f(id, 5);
    return 1 - sp_smoothstep(r * 0.6f, r, f1);
}
static float plaster_h(v3 p, void *ud) {
    const PlasterUD *u = ud;
    float h = u->ta * 6e-4f * plaster_sweep(u, p) + u->ga * u->gs * 0.3f * sp_fbm(v3scale(p, 1 / u->gs), 2, 2.3f, 0.5f);
    if (u->pits > 0) h -= plaster_pit(u, p) * 6e-4f;
    return h;
}
static void ev_plaster(EVAL_ARGS) {
    PlasterUD u = {fmaxf(PF(0), 1e-3f), sat(PF(1)), fmaxf(PF(4), 5e-5f), sat(PF(5)), sat(PF(6))};
    float mot = sat(PF(2)); v3 mc = PV(3); float burn = sat(PF(7));
    v3 p = v3add(hit->Po, seed_off(PF(8))); float fp = fp_of(hit); int primary = hit->depth == 0;
    float sw = plaster_sweep(&u, p);
    float m = sp_fbm(v3scale(p, 0.8f / u.ts), primary ? 4 : 2, 2.1f, 0.55f) * 0.5f + 0.5f;
    v3 base = v3lerp(ms->base, mc, mot * sp_smoothstep(0.35f, 0.8f, m) * 0.6f);
    float b = burn * sp_smoothstep(0.1f, 0.7f, sw);
    base = v3scale(base, 1 - 0.07f * b + 0.04f * u.ta * sw);
    float rough = sp_mix(ms->roughness, ms->roughness * 0.55f, b);
    if (primary) {
        float gf = fade(u.gs, fp) * u.ga;
        if (gf > 0.01f) { float id; sp_voronoi(v3scale(p, 1 / u.gs), 1, NULL, NULL, &id); base = v3scale(base, 1 + (id - 0.5f) * 0.25f * gf); }
        if (u.pits > 0) { float k = plaster_pit(&u, p) * fade(0.0006f, fp); base = v3scale(base, 1 - 0.5f * k); rough = sp_mix(rough, 0.95f, k); }
        bump(sc, hit, ms, plaster_h, &u, fminf(u.gs * 2, 0.001f), 1.0f);
    }
    ms->base = base; ms->roughness = sp_clamp(rough, 0.05f, 1);
}

/* ---- translucent decorative stone: alabaster (milky clouds), onyx (agate bands), jade (mottling) */
#define GEM_PARAMS(a0, a1, a2, b0, b1, b2, bs, ba, bw, cs, ca, v0, v1, v2, va, pol, tv) { \
    {"color2", {a0, a1, a2, 0}, 3, "second colour (bands / mottles)"}, \
    {"color3", {b0, b1, b2, 0}, 3, "third colour (accent bands, dark inclusions)"}, \
    {"band_scale", {bs, 0, 0, 0}, 1, "thickness of a band group in metres"}, \
    {"band_amount", {ba, 0, 0, 0}, 1, "0..1 strength of agate-like banding (onyx 1, alabaster 0.15, jade 0)"}, \
    {"band_warp", {bw, 0, 0, 0}, 1, "how strongly bands swirl and fold"}, \
    {"cloud_scale", {cs, 0, 0, 0}, 1, "size of cloudy mottles in metres"}, \
    {"cloud_amount", {ca, 0, 0, 0}, 1, "0..1 strength of cloudy mottling toward color2"}, \
    {"vein_color", {v0, v1, v2, 0}, 3, "colour of fine veins / fractures"}, \
    {"vein_amount", {va, 0, 0, 0}, 1, "0..1 amount of fine veins"}, \
    {"polish", {pol, 0, 0, 0}, 1, "0..1 polish (1 = glassy)"}, \
    {"translucency_var", {tv, 0, 0, 0}, 1, "0..1 how much bands and clouds modulate the subsurface amount (opaque vs clear zones)"}, \
    {"axis", {0.2f, 0.3f, 0.93f, 0}, 3, "object-space direction across the bands"}, \
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"} }
static const SpParamDef P_ALABASTER[] = GEM_PARAMS(0.80f, 0.72f, 0.58f, 0.55f, 0.42f, 0.28f, 0.06f, 0.18f, 1.2f, 0.07f, 0.45f, 0.50f, 0.38f, 0.26f, 0.25f, 0.5f, 0.5f);
static const SpParamDef P_ONYX[] = GEM_PARAMS(0.80f, 0.52f, 0.22f, 0.36f, 0.14f, 0.05f, 0.035f, 1.0f, 1.0f, 0.05f, 0.25f, 0.90f, 0.86f, 0.78f, 0.3f, 0.9f, 0.7f);
static const SpParamDef P_JADE[] = GEM_PARAMS(0.42f, 0.62f, 0.40f, 0.03f, 0.10f, 0.05f, 0.05f, 0.0f, 1.0f, 0.03f, 0.7f, 0.75f, 0.80f, 0.70f, 0.2f, 0.85f, 0.5f);
static void ev_gemstone(EVAL_ARGS) {
    v3 c2 = PV(0), c3 = PV(1); float bs = fmaxf(PF(2), 1e-3f), ba = sat(PF(3)), bw = PF(4), cs = fmaxf(PF(5), 1e-3f), ca = sat(PF(6));
    v3 vc = PV(7); float va = sat(PF(8)), polish = sat(PF(9)), tv = sat(PF(10)); v3 ax = safe_axis(PV(11));
    v3 p = v3add(hit->Po, seed_off(PF(12))); float fp = fp_of(hit); int primary = hit->depth == 0;
    v3 pw = v3madd(p, noise3v(v3scale(p, 0.5f / bs)), 0.9f * bs * bw);
    if (primary) pw = v3madd(pw, noise3v(v3scale(p, 2.1f / bs)), 0.15f * bs * bw);
    v3 base = ms->base; float opq = 0;
    float c = sp_fbm(v3scale(pw, 1 / cs), primary ? 4 : 2, 2.1f, 0.55f) * 0.5f + 0.5f; c = sp_smoothstep(0.3f, 0.75f, c);
    base = v3lerp(base, c2, ca * c); opq += 0.5f * ca * c;
    if (ba > 0) {
        float t = v3dot(pw, ax) / bs;
        /* band groups: slow 1D noise picks the tone, a faster one adds fine laminae inside each group */
        float g = n01(V3(t, 1.7f, 4.2f)), f = n01(V3(t * 6.3f, 9.1f, 2.2f)) * fade(bs / 6.3f, fp) + 0.5f * (1 - fade(bs / 6.3f, fp));
        float k = sat(g * 0.75f + f * 0.35f);
        v3 bc = k < 0.5f ? v3lerp(base, c2, sp_smoothstep(0.25f, 0.5f, k)) : v3lerp(c2, c3, sp_smoothstep(0.55f, 0.8f, k));
        float white = sp_smoothstep(0.78f, 0.86f, n01(V3(t * 2.9f, 5.5f, 7.7f)));                  /* occasional pale calcite bands */
        bc = v3lerp(bc, V3(0.88f, 0.85f, 0.78f), white * 0.7f);
        base = v3lerp(base, bc, ba * fade(bs * 0.3f, fp) + 0); opq += ba * (0.6f * k + 0.3f * white);
    }
    if (va > 0) {
        float minw = 1.6f * fp / cs, halo, op;
        float core = vein_sheet(v3add(v3scale(pw, 0.8f / cs), V3(3.3f, 6.1f, 1.4f)), V3(0.62f, -0.48f, 0.62f), 1.2f, 0.025f, minw, &halo, &op);
        float m = sp_smoothstep(0.4f - 0.7f * va, 0.8f - 0.7f * va, sp_noise3(v3scale(pw, 0.4f / cs)));
        float v = sat((core * op + 0.2f * halo) * m); base = v3lerp(base, vc, v * 0.8f); opq += 0.5f * v;
    }
    float gid = sparkle(sc, hit, ms, p, 0.0004f, 0.25f); base = v3scale(base, 1 + (gid - 0.5f) * 0.03f * fade(0.0004f, fp));
    float cav = polish > 0 ? cavity(sc, hit, 0.008f, rng, 0.2f) : 0;
    ms->base = base;
    ms->roughness = sp_mix(sp_mix(ms->roughness, 0.05f, polish), fmaxf(ms->roughness, 0.5f), sp_smoothstep(0.2f, 0.8f, cav));
    ms->subsurface *= 1 - tv * sat(opq) * 0.6f;
}

/* ================================================================== B. WOOD */
static const SpParamDef P_WOOD[] = {
    {"axis", {0, 0, 1, 0}, 3, "object-space direction of the trunk / grain (boards: their long direction)"},
    {"center", {0.03f, -0.12f, 0, 0}, 3, "object-space point on the pith (trunk centre line); move it outside the part for flat-sawn boards, through it for end-grain bullseyes"},
    {"ring_width", {0.004f, 0, 0, 0}, 1, "average growth-ring width in metres (slow-grown 0.001, pine 0.006)"},
    {"ring_wobble", {0.6f, 0, 0, 0}, 1, "0..2 irregularity of the rings (waviness, varying width, wandering pith)"},
    {"ring_contrast", {0.7f, 0, 0, 0}, 1, "0..1 strength of the earlywood/latewood colour banding"},
    {"late_color", {0.20f, 0.10f, 0.05f, 0}, 3, "latewood (dark, dense summer growth) colour; the material base is the earlywood colour"},
    {"pore_amount", {0.4f, 0, 0, 0}, 1, "0..1 open vessels: dark dashes along the grain, dots on end grain (oak/walnut/ash high, maple/cherry low)"},
    {"pore_size", {0.00035f, 0, 0, 0}, 1, "pore diameter in metres"},
    {"ray_amount", {0.0f, 0, 0, 0}, 1, "0..1 medullary ray flecks (oak, beech; shows as shiny flakes on quarter-sawn faces)"},
    {"figure", {0.25f, 0, 0, 0}, 1, "0..1 chatoyance: curly/fiddleback shimmer that changes with view angle + anisotropic gloss along the fibres"},
    {"color_var", {0.5f, 0, 0, 0}, 1, "0..1 ring-to-ring and streak colour variation"},
    {"grain_bump", {0.5f, 0, 0, 0}, 1, "0..1 relief of pores and ring ridges (raw/open-pore finishes)"},
    {"oil", {0.0f, 0, 0, 0}, 1, "0..1 oiled / waxed finish: deeper, more saturated colour, soft satin sheen"},
    {"lacquer", {0.0f, 0, 0, 0}, 1, "0..1 film finish as clearcoat (gloss set by the material's clearcoat_roughness: 0.03 piano gloss, 0.25 satin); fills the pores"},
    {"weathering", {0.0f, 0, 0, 0}, 1, "0..1 sun/rain exposure: silver-grey colour, eroded earlywood, drying checks"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset; also varies board to board"},
};
typedef struct { v3 ax, t, b, c; float rw, wob, pa, ps, ra, gb, wea, lac, seed, fp; } WoodP;
typedef struct { float late, ring, pore, ray, streak, crack, h; v3 radial; } WoodS;
static void wood_core(const WoodP *w, v3 p, WoodS *s, int full) {
    v3 q = v3sub(p, w->c); float h = v3dot(q, w->ax), x = v3dot(q, w->t), y = v3dot(q, w->b);
    float rw = w->rw;
    x += rw * 4 * w->wob * sp_noise3(V3(h * 1.7f, 7.1f, w->seed)); y += rw * 4 * w->wob * sp_noise3(V3(h * 1.7f, w->seed, 3.9f));
    float r = sqrtf(x * x + y * y) + 1e-9f, cx = x / r, cy = y / r;
    s->radial = v3add(v3scale(w->t, cx), v3scale(w->b, cy)); s->h = h;
    v3 lw = V3(x / (rw * 14), y / (rw * 14), h / (rw * 90));
    r += w->wob * rw * (1.6f * sp_noise3(lw) + 0.45f * sp_noise3(V3(lw.x * 4.1f + 3.3f, lw.y * 4.1f, lw.z * 3.0f)));
    float t = r / rw; t += 1.6f * w->wob * sp_noise3(V3(t * 0.17f, 3.3f, w->seed + 1.5f));
    float ring = floorf(t), f = t - ring; s->ring = ring;
    float e = sp_clamp(2.5f * w->fp / rw, 0.07f, 0.5f);                    /* latewood->earlywood edge, widened to the pixel */
    float late = sp_smoothstep(0.50f, 0.93f - e * 0.3f, f); late *= late * (1 - sp_smoothstep(1 - e, 1.0f, f));
    late *= 0.45f + 0.75f * sp_hash1f(ring * 0.091f + 0.37f) + 0.25f * sp_noise3(V3(lw.x * 2.3f, lw.y * 2.3f, lw.z * 2.3f + 9.0f));   /* some years barely show */
    float rf = fade(rw, w->fp); s->late = sp_mix(0.22f, sat(late), rf);
    s->pore = s->ray = s->streak = s->crack = 0;
    if (!full) return;
    /* fibre streaks: long along the axis, fine across */
    float fs = 0.0012f, sf = fade(fs, w->fp);
    s->streak = sp_noise3(V3(x / (fs * 4), y / (fs * 4), h / (fs * 110))) * 0.7f + (sf > 0.01f ? sf * 0.5f * sp_noise3(V3(x / fs, y / fs, h / (fs * 45))) : 0);
    if (w->pa > 0) {
        float ps = w->ps * 2.2f, pf = fade(ps, w->fp);
        if (pf > 0.01f) {
            float n = sp_noise3(V3(x / ps, y / ps, h / (ps * 22)));
            float thr = sp_mix(0.62f, 0.12f, w->pa) + 0.30f * s->late;       /* ring-porous: vessels crowd the earlywood */
            s->pore = sp_smoothstep(thr, thr + 0.16f, n) * pf;
        }
    }
    if (w->ra > 0) {
        float rs = 0.0009f, K = powf(2.0f, floorf(log2f(fmaxf(r, rs) / rs))), rff = fade(rs, w->fp);
        if (rff > 0.01f) {
            float n = sp_noise3(V3(cx * K, cy * K, h / 0.006f + K));
            float m = n01(V3(r / 0.012f, h / 0.02f, cx * 3 + cy * 5));
            s->ray = sp_smoothstep(0.38f, 0.50f, n) * sp_smoothstep(0.35f, 0.6f, m) * rff;
        }
    }
    if (w->wea > 0) {                                            /* drying checks: radial splits that run along the grain */
        float K = powf(2.0f, floorf(log2f(fmaxf(r, 0.0015f) / 0.0015f))); if (K < 6) K = 6;      /* keeps checks 1-2 mm wide at any radius */
        float cf = fade(0.3f * r / K, w->fp);
        if (cf > 0.01f) {
            float n = sp_noise3(V3(cx * K, cy * K, h / 0.15f + K)), m = n01(V3(r / 0.03f, h / 0.3f, cx * 2 + cy * 3));
            s->crack = sp_smoothstep(0.52f - 0.10f * w->wea, 0.58f - 0.10f * w->wea, n) * sp_smoothstep(0.3f, 0.6f, m) * cf;
        }
    }
}
static float wood_h(v3 p, void *ud) {
    const WoodP *w = ud; WoodS s; wood_core(w, p, &s, 1);
    float open = 1 - 0.85f * w->lac;
    return open * (w->gb * (-s.pore * w->ps * 0.45f + s.late * 2.5e-5f + s.streak * 1.2e-5f) + w->wea * (s.late * 3.5e-4f + s.streak * 6e-5f) - s.crack * 7e-4f * w->wea);
}
static void ev_wood(EVAL_ARGS) {
    WoodP w; w.ax = safe_axis(PV(0)); sp_onb(w.ax, &w.t, &w.b); w.c = PV(1);
    w.rw = fmaxf(PF(2), 1e-4f); w.wob = sp_clamp(PF(3), 0, 3); float contrast = sat(PF(4)); v3 latec = PV(5);
    w.pa = sat(PF(6)); w.ps = fmaxf(PF(7), 2e-5f); w.ra = sat(PF(8)); float figure = sat(PF(9)), cv = sat(PF(10));
    w.gb = sat(PF(11)); float oil = sat(PF(12)); w.lac = sat(PF(13)); w.wea = sat(PF(14)); w.seed = PF(15); w.fp = fp_of(hit);
    int primary = hit->depth == 0;
    v3 p = v3add(hit->Po, seed_off(w.seed)); p = v3madd(p, w.ax, -1.9f * v3dot(seed_off(w.seed), w.ax) + w.seed * 0.41f);
    WoodS s; wood_core(&w, p, &s, primary);
    v3 col = v3lerp(ms->base, latec, s.late * contrast);
    col = v3scale(col, 1 + cv * 0.30f * (sp_hash1f(s.ring * 0.173f + w.seed * 0.01f + 0.5f) - 0.5f));
    float lowf = sp_noise3(V3(v3dot(p, w.t) / 0.03f, v3dot(p, w.b) / 0.03f, s.h / 0.35f));
    col = v3scale(col, (1 + cv * 0.20f * lowf) * (1 + (0.10f + 0.20f * cv) * s.streak));
    col = v3scale(col, 1 - 0.50f * s.pore);
    col = v3lerp(col, v3add(v3scale(col, 1.22f), V3(0.03f, 0.025f, 0.015f)), s.ray * w.ra);
    float rough = ms->roughness - 0.15f * s.ray * w.ra + 0.10f * s.pore - 0.06f * s.late;
    /* figure: fibres dip in and out of the surface in bands across the grain -> view-dependent lightness */
    if (figure > 0) {
        float curl = sp_noise3(V3(v3dot(p, w.t) / 0.05f, v3dot(p, w.b) / 0.05f, s.h / 0.018f)) + 0.5f * sp_noise3(V3(v3dot(p, w.t) / 0.02f, v3dot(p, w.b) / 0.02f, s.h / 0.11f));
        v3 fib = v3norm(v3madd(w.ax, s.radial, 0.5f * curl));
        v3 fw = v3norm(sp_obj_dir_to_world(sc, hit, fib));
        float k = v3dot(fw, hit->wo) - v3dot(v3norm(sp_obj_dir_to_world(sc, hit, w.ax)), hit->wo);
        col = v3scale(col, sp_clamp(1 + figure * 0.9f * k, 0.6f, 1.5f));
        ms->anisotropy = sp_clamp(ms->anisotropy + 0.6f * figure, -1, 1); ms->aniso_dir = fib;
    }
    if (w.wea > 0) {
        float l = v3lum(col); v3 grey = v3scale(V3(0.50f, 0.49f, 0.47f), 0.55f + 1.1f * l + 0.25f * s.late);
        float wm = w.wea * (0.75f + 0.25f * lowf);
        col = v3lerp(col, grey, sat(wm)); col = v3scale(col, 1 - 0.75f * sat(s.crack)); rough = sp_mix(rough, 0.85f, w.wea);
    }
    float wet = sat(0.55f * oil + 0.40f * w.lac);
    if (wet > 0) col = v3scale(vpow(col, 1 + 0.45f * wet), 1 + 0.25f * wet);
    rough = sp_mix(rough, 0.36f + 0.1f * s.pore, oil);
    if (w.lac > 0) { ms->clearcoat = fmaxf(ms->clearcoat, w.lac); rough = sp_mix(rough, 0.45f, w.lac * 0.5f); }
    ms->base = col; ms->roughness = sp_clamp(rough, 0.05f, 1);
    if (primary && (w.gb > 0 || w.wea > 0)) bump(sc, hit, ms, wood_h, &w, w.wea > 0 ? 0.0008f : w.ps * 2, 1.0f);
}

/* ================================================================== C. HIDES & TEXTILES */
/* ---- leather: irregular pebble grain, pores, creases, wear on high spots */
static const SpParamDef P_LEATHER[] = {
    {"grain_size", {0.0007f, 0, 0, 0}, 1, "pebble grain cell size in metres (calf 0.0003, full-grain cowhide 0.0007, buffalo 0.002)"},
    {"grain_depth", {0.6f, 0, 0, 0}, 1, "0..1 depth of the creases between pebbles"},
    {"pores", {0.4f, 0, 0, 0}, 1, "0..1 density of hair-follicle pores"},
    {"wrinkles", {0.3f, 0, 0, 0}, 1, "0..1 larger flex creases"},
    {"wrinkle_scale", {0.02f, 0, 0, 0}, 1, "spacing of flex creases in metres"},
    {"wear", {0.2f, 0, 0, 0}, 1, "0..1 wear: high spots and exposed edges are lightened and burnished"},
    {"wear_color", {0.42f, 0.28f, 0.16f, 0}, 3, "colour of worn leather showing through the dye"},
    {"sheen", {0.3f, 0, 0, 0}, 1, "0..1 soft grazing-angle sheen"},
    {"color_var", {0.3f, 0, 0, 0}, 1, "0..1 blotchy dye variation"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { float gs, gd, wr, ws; } LeaUD;
static float lea_cell(const LeaUD *u, v3 p, float *f1o, float *ido) {
    v3 q = v3scale(p, 1 / u->gs); q = v3madd(q, noise3v(v3scale(q, 0.45f)), 0.45f);
    float f1, f2, id; sp_voronoi(q, 1, &f1, &f2, &id); if (f1o) *f1o = f1; if (ido) *ido = id;
    return sp_smoothstep(0.0f, 0.30f, f2 - f1);
}
static float lea_wrinkle(const LeaUD *u, v3 p) {
    v3 q = v3scale(p, 1 / u->ws); q = v3madd(q, noise3v(v3scale(q, 0.6f)), 0.6f);
    return (1 - sp_smoothstep(0.0f, 0.07f, fabsf(sp_noise3(q)))) * sp_smoothstep(-0.1f, 0.4f, sp_noise3(v3add(v3scale(q, 0.4f), V3(7.7f, 1.1f, 3.3f))));
}
static float lea_h(v3 p, void *ud) {
    const LeaUD *u = ud; float h = u->gd * u->gs * 0.34f * lea_cell(u, p, NULL, NULL) + u->gs * 0.25f * sp_noise3(v3scale(p, 0.2f / u->gs));
    if (u->wr > 0) h -= u->wr * lea_wrinkle(u, p) * u->gs * 0.8f;
    return h;
}
static void ev_leather(EVAL_ARGS) {
    LeaUD u = {fmaxf(PF(0), 5e-5f), sat(PF(1)), sat(PF(3)), fmaxf(PF(4), 1e-3f)};
    float pores = sat(PF(2)), wear = sat(PF(5)); v3 wc = PV(6); float sheen = sat(PF(7)), cv = sat(PF(8));
    v3 p = v3add(hit->Po, seed_off(PF(9))); float fp = fp_of(hit); int primary = hit->depth == 0;
    v3 base = v3scale(ms->base, 1 + cv * 0.25f * sp_fbm(v3scale(p, 14.0f), primary ? 3 : 2, 2.0f, 0.5f));
    float rough = ms->roughness, top = 0.6f;
    if (primary) {
        float gf = fade(u.gs, fp);
        if (gf > 0.01f) {
            float f1, id, peb = lea_cell(&u, p, &f1, &id); top = sp_mix(0.6f, peb, gf);
            base = v3scale(base, 1 - 0.30f * u.gd * (1 - peb) * gf); rough += 0.12f * (1 - peb) * gf;
            if (hash_f(id, 3) < pores * 0.6f) { float k = (1 - sp_smoothstep(0.05f, 0.14f, f1)) * gf; base = v3scale(base, 1 - 0.5f * k); rough = sp_mix(rough, 0.9f, k); }
        }
        if (u.wr > 0) { float k = lea_wrinkle(&u, p) * u.wr * fade(u.ws * 0.05f, fp); base = v3scale(base, 1 - 0.3f * k); top *= 1 - k; }
        if (wear > 0) {
            float e = sp_probe_edge(sc, hit, 0.004f, rng);
            float k = sat(wear * (1.0f * e + top * sp_smoothstep(0.45f, 0.8f, n01(v3scale(p, 25.0f))) * 0.8f));
            base = v3lerp(base, wc, k * 0.7f); rough = sp_mix(rough, rough * 0.7f, k);
        }
        bump(sc, hit, ms, lea_h, &u, u.gs * 0.35f, 1.0f);
    }
    ms->base = base; ms->roughness = sp_clamp(rough, 0.05f, 1); ms->sheen = fmaxf(ms->sheen, sheen);
}

/* ---- leatherette: regular embossed grain of camera coverings, vulcanite, vinyl, book cloth */
static const SpParamDef P_LEATHERETTE[] = {
    {"style", {0, 0, 0, 0}, 1, "emboss pattern: 0 fine pebble (classic camera covering), 1 sharkskin (elongated pointed grain), 2 diamond (regular rhombic knurl), 3 crinkle (vulcanite / morocco wrinkle)"},
    {"size", {0.0009f, 0, 0, 0}, 1, "pattern cell size in metres"},
    {"depth", {0.6f, 0, 0, 0}, 1, "0..1 emboss depth"},
    {"gloss", {0.3f, 0, 0, 0}, 1, "0..1 extra gloss on the raised parts (handled, slightly worn covering)"},
    {"dust", {0.0f, 0, 0, 0}, 1, "0..1 pale dust / dried residue left in the grooves"},
    {"angle", {0, 0, 0, 0}, 1, "rotation of directional patterns (styles 1, 2) in degrees"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { int style, axis; float size, depth, ca, sa; } LetUD;
static float let_pat(const LetUD *u, v3 p) {
    float s = 1 / u->size;
    if (u->style == 1) {
        v3 pl = planar_p(p, u->axis); float x = (pl.x * u->ca + pl.y * u->sa) * s, y = (-pl.x * u->sa + pl.y * u->ca) * s;
        float f1, f2; sp_voronoi(V3(x * 0.45f, y, 0.5f), 0.55f, &f1, &f2, NULL);
        return sat(1.25f - 2.4f * f1) * sp_smoothstep(0.0f, 0.12f, f2 - f1);
    } else if (u->style == 2) {
        v3 pl = planar_p(p, u->axis); float x = (pl.x * u->ca + pl.y * u->sa) * s, y = (-pl.x * u->sa + pl.y * u->ca) * s;
        float a = (x * 0.6f + y) , b = (x * 0.6f - y); a -= floorf(a); b -= floorf(b);
        float d = fmaxf(fabsf(a - 0.5f), fabsf(b - 0.5f)) * 2;
        return 1 - sp_smoothstep(0.25f, 1.0f, d);
    } else if (u->style == 3) {
        v3 q = v3scale(p, s * 0.7f); q = v3madd(q, noise3v(v3scale(q, 0.5f)), 0.5f);
        float r = 1 - fabsf(sp_noise3(q)), r2 = 1 - fabsf(sp_noise3(v3add(v3scale(q, 2.1f), V3(3.1f, 7.3f, 1.9f))));
        return 1 - (0.7f * r * r * r + 0.3f * r2 * r2);
    }
    float f1, f2; sp_voronoi(v3scale(p, s), 0.8f, &f1, &f2, NULL);
    return sp_smoothstep(0.0f, 0.42f, f2 - f1) * (1.1f - 0.5f * f1);
}
static float let_h(v3 p, void *ud) { const LetUD *u = ud; return let_pat(u, p) * u->size * 0.34f * u->depth; }
static void ev_leatherette(EVAL_ARGS) {
    LetUD u; u.style = (int)(PF(0) + 0.5f); u.size = fmaxf(PF(1), 5e-5f); u.depth = sat(PF(2)); float gloss = sat(PF(3)), dust = sat(PF(4));
    float ang = PF(5) * (SP_PI / 180.0f); u.ca = cosf(ang); u.sa = sinf(ang);
    v3 p = v3add(hit->Po, seed_off(PF(6))); float uu, vv; planar_uv(sc, hit, p, &uu, &vv, &u.axis);
    if (hit->depth > 0) return;
    float f = fade(u.size, fp_of(hit)); if (f <= 0.01f) { ms->roughness = sp_clamp(ms->roughness + 0.05f, 0, 1); return; }
    float h = let_pat(&u, p);
    ms->base = v3scale(ms->base, 1 - 0.30f * u.depth * (1 - h) * f);
    if (dust > 0) ms->base = v3lerp(ms->base, V3(0.45f, 0.43f, 0.40f), dust * f * 0.6f * (1 - sp_smoothstep(0.0f, 0.45f, h)) * n01(v3scale(p, 60.0f)));
    ms->roughness = sp_clamp(ms->roughness * (1 - 0.45f * gloss * h * f) + 0.15f * (1 - h) * f, 0.05f, 1);
    bump(sc, hit, ms, let_h, &u, u.size * 0.3f, 1.0f);
}

/* ---- woven fabric: plain / twill / basket / satin weaves with real over-under thread relief */
static const SpParamDef P_WEAVE[] = {
    {"style", {0, 0, 0, 0}, 1, "0 plain weave (linen, cotton), 1 twill 2/2 (denim, suiting), 2 basket / canvas, 3 satin (long floats, glossy)"},
    {"thread_size", {0.0005f, 0, 0, 0}, 1, "thread pitch in metres (shirting 0.0002, linen 0.0005, canvas 0.001, burlap 0.002)"},
    {"depth", {0.6f, 0, 0, 0}, 1, "0..1 relief of the weave"},
    {"weft_color", {0.5f, 0.5f, 0.5f, 0}, 3, "colour of the crossing (weft) threads; the material base is the warp colour"},
    {"weft_mix", {0.0f, 0, 0, 0}, 1, "0..1 how much the weft uses weft_color (0 = same colour as the warp; denim = 1 with white weft)"},
    {"color_var", {0.3f, 0, 0, 0}, 1, "0..1 thread-to-thread colour variation (hand-dyed, slubby yarn)"},
    {"sheen", {0.3f, 0, 0, 0}, 1, "0..1 fibre sheen at grazing angles"},
    {"fuzz", {0.3f, 0, 0, 0}, 1, "0..1 loose-fibre softness that blurs the weave"},
    {"angle", {0, 0, 0, 0}, 1, "rotation of the weave in degrees (45 = bias cut)"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { int style, axis; float ts, depth, ca, sa, fuzz; } WeaveUD;
static float weave_at(const WeaveUD *u, v3 p, int *is_warp, float *tid) {
    v3 pl = planar_p(p, u->axis);
    float x = (pl.x * u->ca + pl.y * u->sa) / u->ts, y = (-pl.x * u->sa + pl.y * u->ca) / u->ts;
    x += 0.12f * sp_noise3(V3(x * 0.07f, y * 0.9f, 1.3f)); y += 0.12f * sp_noise3(V3(x * 0.9f, y * 0.07f, 5.1f));     /* yarn irregularity */
    float i = floorf(x), j = floorf(y), fx = x - i - 0.5f, fy = y - j - 0.5f; int ii = (int)i, jj = (int)j, top;
    switch (u->style) {
        case 1: top = (((ii - jj) % 4 + 4) % 4) < 2; break;
        case 2: top = ((((ii >> 1) + (jj >> 1)) & 1) == 0); break;
        case 3: top = (((ii + 2 * jj) % 5 + 5) % 5) != 0; break;
        default: top = ((ii + jj) & 1) == 0;
    }
    float across = top ? fx : fy, along = top ? fy : fx;
    float prof = sqrtf(fmaxf(0.0f, 1 - 3.6f * across * across)), bulge = 0.55f + 0.45f * cosf(along * SP_PI);
    if (is_warp) *is_warp = top;
    if (tid) *tid = top ? i : j + 4096.0f;
    return prof * bulge;
}
static float weave_h(v3 p, void *ud) { const WeaveUD *u = ud; return weave_at(u, p, NULL, NULL) * u->ts * 0.32f * u->depth + u->fuzz * u->ts * 0.08f * sp_noise3(v3scale(p, 3.3f / u->ts)); }
static void ev_weave(EVAL_ARGS) {
    WeaveUD u; u.style = (int)(PF(0) + 0.5f); u.ts = fmaxf(PF(1), 2e-5f); u.depth = sat(PF(2)); v3 wc = PV(3); float wm = sat(PF(4)), cv = sat(PF(5)), sheen = sat(PF(6));
    u.fuzz = sat(PF(7)); float ang = PF(8) * (SP_PI / 180.0f); u.ca = cosf(ang); u.sa = sinf(ang);
    v3 p = v3add(hit->Po, seed_off(PF(9))); float uu, vv; planar_uv(sc, hit, p, &uu, &vv, &u.axis);
    float fp = fp_of(hit), f = hit->depth == 0 ? fade(u.ts, fp) : 0;
    v3 warp = ms->base, weft = v3lerp(ms->base, wc, wm); float wfrac = u.style == 3 ? 0.8f : 0.5f;
    v3 avg = v3scale(v3lerp(weft, warp, wfrac), 1 - 0.14f * u.depth);
    avg = v3scale(avg, 1 + cv * 0.10f * sp_noise3(v3scale(p, 30.0f)));
    ms->sheen = fmaxf(ms->sheen, sheen);
    if (f <= 0.01f) { ms->base = avg; return; }
    int isw; float tid, h = weave_at(&u, p, &isw, &tid);
    v3 c = v3scale(isw ? warp : weft, 1 + cv * 0.5f * (sp_hash1f(tid * 0.0137f + 0.3f) - 0.5f));
    c = v3scale(c, sp_mix(1.0f, 0.50f + 0.55f * h, u.depth) * (1 + 0.08f * u.fuzz * sp_noise3(v3scale(p, 2.5f / u.ts))));
    ms->base = v3lerp(avg, c, f);
    bump(sc, hit, ms, weave_h, &u, u.ts * 0.4f, 1.0f - 0.4f * u.fuzz);
}

/* ---- pile / fibre surfaces: suede, felt, velvet */
#define FUZZ_PARAMS(ns, na, fs, fa, sh, t0, t1, t2, cv) { \
    {"nap_scale", {ns, 0, 0, 0}, 1, "size of brushed / crushed pile patches in metres"}, \
    {"nap_amount", {na, 0, 0, 0}, 1, "0..1 light/dark patches where the pile lies in different directions (finger marks)"}, \
    {"fiber_size", {fs, 0, 0, 0}, 1, "fibre thickness in metres"}, \
    {"fiber_amount", {fa, 0, 0, 0}, 1, "0..1 visibility of individual fibres (felt high, velvet low)"}, \
    {"sheen", {sh, 0, 0, 0}, 1, "0..1 grazing-angle sheen of the pile"}, \
    {"sheen_tint", {t0, t1, t2, 0}, 3, "colour of the sheen"}, \
    {"color_var", {cv, 0, 0, 0}, 1, "0..1 blotchy colour variation"}, \
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"} }
static const SpParamDef P_SUEDE[] = FUZZ_PARAMS(0.03f, 0.5f, 0.00012f, 0.3f, 0.6f, 1, 0.95f, 0.9f, 0.3f);
static const SpParamDef P_FELT[] = FUZZ_PARAMS(0.05f, 0.1f, 0.00035f, 0.9f, 0.45f, 1, 1, 1, 0.3f);
static const SpParamDef P_VELVET[] = FUZZ_PARAMS(0.04f, 0.7f, 0.0001f, 0.15f, 1.0f, 1, 1, 1, 0.1f);
typedef struct { float fs, fa; } FuzzUD;
static float fuzz_fib(const FuzzUD *u, v3 p) {
    v3 q = v3scale(p, 1 / u->fs); v3 w = noise3v(v3scale(q, 0.11f));
    float a = 1 - fabsf(sp_noise3(V3(q.x * 0.25f + w.x * 2, q.y + w.y * 2, q.z * 0.5f + w.z * 2)));
    float b = 1 - fabsf(sp_noise3(V3(q.y * 0.25f - w.z * 2, q.z + w.x * 2, q.x * 0.5f + 7.7f)));
    return fmaxf(a * a * a, b * b * b);
}
static float fuzz_h(v3 p, void *ud) { const FuzzUD *u = ud; return fuzz_fib(u, p) * u->fs * 0.6f * u->fa; }
static void ev_fuzz(EVAL_ARGS) {
    float ns = fmaxf(PF(0), 1e-3f), na = sat(PF(1)); FuzzUD u = {fmaxf(PF(2), 2e-5f), sat(PF(3))}; float sheen = sat(PF(4)); v3 tint = PV(5); float cv = sat(PF(6));
    v3 p = v3add(hit->Po, seed_off(PF(7))); float fp = fp_of(hit); int primary = hit->depth == 0;
    v3 q = v3scale(p, 1 / ns); q = v3madd(q, noise3v(v3scale(q, 0.5f)), 0.8f);
    float nap = sp_noise3(V3(q.x * 2.2f, q.y * 0.7f, q.z * 1.3f)) + 0.4f * sp_noise3(v3scale(q, 2.7f));
    nap = sp_smoothstep(-0.5f, 0.5f, nap) * 2 - 1;
    v3 base = v3scale(ms->base, (1 + 0.30f * na * nap) * (1 + cv * 0.2f * sp_noise3(v3scale(p, 11.0f))));
    if (primary) { float f = fade(u.fs * 2, fp) * u.fa; if (f > 0.01f) { base = v3scale(base, 0.85f + 0.35f * fuzz_fib(&u, p) * f + 0.15f * (1 - f)); bump(sc, hit, ms, fuzz_h, &u, u.fs, 1.0f); } }
    ms->base = base; ms->sheen = fmaxf(ms->sheen, sheen * sp_clamp(1 + 0.6f * na * nap, 0.2f, 1.6f)); ms->sheen_tint = tint;
    ms->roughness = fmaxf(ms->roughness, 0.75f);
}

/* ---- paper / cardboard */
#define PAPER_PARAMS(fa, fs, mo, fl, rs, ra) { \
    {"fiber_amount", {fa, 0, 0, 0}, 1, "0..1 visible fibre texture and tooth"}, \
    {"fiber_size", {fs, 0, 0, 0}, 1, "fibre thickness in metres"}, \
    {"mottle", {mo, 0, 0, 0}, 1, "0..1 cloudy formation (uneven pulp density)"}, \
    {"fleck_amount", {fl, 0, 0, 0}, 1, "0..1 dark flecks (recycled / kraft paper)"}, \
    {"fleck_color", {0.20f, 0.13f, 0.07f, 0}, 3, "fleck colour"}, \
    {"rib_spacing", {rs, 0, 0, 0}, 1, "spacing in metres of laid lines / corrugation show-through along rib_axis (0 = none)"}, \
    {"rib_amount", {ra, 0, 0, 0}, 1, "0..1 strength of the ribs"}, \
    {"rib_axis", {1, 0, 0, 0}, 3, "object-space direction across the ribs"}, \
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"} }
static const SpParamDef P_PAPER[] = PAPER_PARAMS(0.4f, 0.00025f, 0.2f, 0.0f, 0.0f, 0.3f);
static const SpParamDef P_CARDBOARD[] = PAPER_PARAMS(0.8f, 0.0004f, 0.5f, 0.5f, 0.006f, 0.35f);
typedef struct { float fa, fs, rs, ra; v3 rax; } PaperUD;
static float paper_h(v3 p, void *ud) {
    const PaperUD *u = ud; FuzzUD f = {u->fs, 1};
    float h = u->fa * u->fs * 0.35f * (fuzz_fib(&f, p) + 0.5f * sp_noise3(v3scale(p, 0.3f / u->fs)));
    if (u->rs > 0) h += u->ra * u->rs * 0.03f * cosf(2 * SP_PI * v3dot(p, u->rax) / u->rs);
    return h;
}
static void ev_paper(EVAL_ARGS) {
    PaperUD u = {sat(PF(0)), fmaxf(PF(1), 2e-5f), fmaxf(PF(5), 0), sat(PF(6)), safe_axis(PV(7))}; float mot = sat(PF(2)), fl = sat(PF(3)); v3 flc = PV(4);
    v3 p = v3add(hit->Po, seed_off(PF(8))); float fp = fp_of(hit); int primary = hit->depth == 0;
    v3 base = v3scale(ms->base, 1 + mot * (0.10f * sp_fbm(v3scale(p, 180.0f), primary ? 3 : 1, 2.0f, 0.5f) * fade(0.005f, fp) + 0.06f * sp_noise3(v3scale(p, 25.0f))));
    if (u.rs > 0) base = v3scale(base, 1 + 0.06f * u.ra * cosf(2 * SP_PI * v3dot(p, u.rax) / u.rs) * fade(u.rs, fp));
    if (primary) {
        float f = fade(u.fs * 2, fp) * u.fa; FuzzUD fu = {u.fs, 1};
        if (f > 0.01f) base = v3scale(base, 1 + 0.10f * f * (fuzz_fib(&fu, p) - 0.4f));
        if (fl > 0) { float fs = u.fs * 5, ff = fade(fs * 0.4f, fp);
            if (ff > 0.01f) { float f1, id; sp_voronoi(v3scale(p, 1 / fs), 1, &f1, NULL, &id); if (id < 0.25f * fl) base = v3lerp(base, flc, ff * 0.7f * (1 - sp_smoothstep(0.1f, 0.1f + 0.3f * hash_f(id, 2), f1))); } }
        bump(sc, hit, ms, paper_h, &u, u.fs, 1.0f);
    }
    ms->base = base;
}

/* ---- cork: compressed granules with dark lenticel pits */
static const SpParamDef P_CORK[] = {
    {"granule_size", {0.003f, 0, 0, 0}, 1, "granule size in metres"},
    {"color2", {0.28f, 0.16f, 0.08f, 0}, 3, "colour of the darker granules"},
    {"contrast", {0.6f, 0, 0, 0}, 1, "0..1 granule-to-granule colour contrast"},
    {"pits", {0.4f, 0, 0, 0}, 1, "0..1 density of dark pits and gaps"},
    {"relief", {0.5f, 0, 0, 0}, 1, "0..1 surface relief"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { float gs, pits, relief; } CorkUD;
static float cork_h(v3 p, void *ud) {
    const CorkUD *u = ud; float f1, f2, id; sp_voronoi(v3madd(v3scale(p, 1 / u->gs), noise3v(v3scale(p, 0.7f / u->gs)), 0.4f), 1, &f1, &f2, &id);
    float h = sp_smoothstep(0.0f, 0.2f, f2 - f1) * 0.5f + 0.5f * hash_f(id, 1);
    if (id < 0.25f * u->pits) h -= 2.0f * (1 - sp_smoothstep(0.12f, 0.30f, f1));
    return h * u->gs * 0.10f * u->relief + u->gs * 0.03f * u->relief * sp_noise3(v3scale(p, 6.0f / u->gs));
}
static void ev_cork(EVAL_ARGS) {
    CorkUD u = {fmaxf(PF(0), 2e-4f), sat(PF(3)), sat(PF(4))}; v3 c2 = PV(1); float con = sat(PF(2));
    v3 p = v3add(hit->Po, seed_off(PF(5))); float f = hit->depth == 0 ? fade(u.gs, fp_of(hit)) : 0;
    v3 avg = v3lerp(ms->base, c2, 0.4f * con);
    if (f <= 0.01f) { ms->base = v3scale(avg, 1 - 0.1f * u.pits); return; }
    float f1, f2, id; sp_voronoi(v3madd(v3scale(p, 1 / u.gs), noise3v(v3scale(p, 0.7f / u.gs)), 0.4f), 1, &f1, &f2, &id);
    v3 c = v3lerp(ms->base, c2, con * hash_f(id, 1)); c = v3scale(c, (0.75f + 0.25f * sp_smoothstep(0.0f, 0.15f, f2 - f1)) * (1 + 0.15f * sp_noise3(v3scale(p, 5.0f / u.gs))));
    if (id < 0.25f * u.pits) c = v3scale(c, 1 - 0.75f * (1 - sp_smoothstep(0.12f, 0.30f, f1)));
    ms->base = v3lerp(avg, c, f);
    bump(sc, hit, ms, cork_h, &u, u.gs * 0.2f, 1.0f);
}

/* ================================================================== D. GROUND / NATURE */
/* ---- granular ground: stones in a fine matrix (registered as soil, gravel, asphalt) */
#define AGG_PARAMS(s0, s1, s2, t0, t1, t2, ss, sa, sh, gs, ga, cl, we, sp) { \
    {"stone_color", {s0, s1, s2, 0}, 3, "colour of the stones / aggregate"}, \
    {"stone_color2", {t0, t1, t2, 0}, 3, "second stone colour (each stone picks a mix of the two)"}, \
    {"stone_size", {ss, 0, 0, 0}, 1, "stone size in metres"}, \
    {"stone_amount", {sa, 0, 0, 0}, 1, "0..1 fraction of the surface covered by stones (gravel 1, soil 0.1)"}, \
    {"stone_height", {sh, 0, 0, 0}, 1, "0..1 how far stones stand proud of the matrix"}, \
    {"grain_size", {gs, 0, 0, 0}, 1, "grain size of the fine matrix in metres"}, \
    {"grain_amount", {ga, 0, 0, 0}, 1, "0..1 speckle and relief of the fine matrix"}, \
    {"clumps", {cl, 0, 0, 0}, 1, "0..1 lumpy clods and broad tonal patches"}, \
    {"wetness", {we, 0, 0, 0}, 1, "0..1 damp patches: darker and glossier"}, \
    {"sparkle", {sp, 0, 0, 0}, 1, "0..1 mineral glints"}, \
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"} }
static const SpParamDef P_SOIL[] = AGG_PARAMS(0.30f, 0.27f, 0.23f, 0.16f, 0.12f, 0.09f, 0.012f, 0.12f, 0.8f, 0.0012f, 0.8f, 0.8f, 0.2f, 0.1f);
static const SpParamDef P_GRAVEL[] = AGG_PARAMS(0.45f, 0.43f, 0.40f, 0.22f, 0.19f, 0.16f, 0.014f, 1.0f, 1.0f, 0.001f, 0.5f, 0.2f, 0.0f, 0.2f);
static const SpParamDef P_ASPHALT[] = AGG_PARAMS(0.20f, 0.20f, 0.20f, 0.09f, 0.09f, 0.095f, 0.006f, 0.8f, 0.35f, 0.0008f, 0.6f, 0.3f, 0.1f, 0.5f);
typedef struct { float ss, sa, sh, gs, ga, cl; } AggUD;
static float agg_stone(const AggUD *u, v3 p, float *ido, float *dome) {
    v3 q = v3scale(p, 1 / u->ss); q = v3madd(q, noise3v(v3scale(q, 0.8f)), 0.25f);
    float f1, f2, id; sp_voronoi(q, 1, &f1, &f2, &id); if (ido) *ido = id;
    float e = f2 - f1, present = hash_f(id, 9) < u->sa ? 1.0f : 0.0f, sz = 0.55f + 0.45f * hash_f(id, 4);
    float m = sp_smoothstep(0.02f, 0.10f, e - (1 - sz) * 0.25f) * present;
    if (dome) *dome = m * powf(sat((e - (1 - sz) * 0.25f) * 1.6f), 0.55f);
    return m;
}
static float agg_h(v3 p, void *ud) {
    const AggUD *u = ud; float d; agg_stone(u, p, NULL, &d);
    return d * u->ss * 0.30f * u->sh + u->ga * u->gs * 0.4f * sp_fbm(v3scale(p, 1 / u->gs), 2, 2.1f, 0.5f) * (1 - 0.7f * d)
         + u->cl * u->ss * 0.5f * sp_fbm(v3scale(p, 0.12f / u->ss), 3, 2.0f, 0.5f);
}
static void ev_aggregate(EVAL_ARGS) {
    v3 s1 = PV(0), s2 = PV(1); AggUD u = {fmaxf(PF(2), 2e-4f), sat(PF(3)), sat(PF(4)), fmaxf(PF(5), 5e-5f), sat(PF(6)), sat(PF(7))}; float wet = sat(PF(8)), spark = sat(PF(9));
    v3 p = v3add(hit->Po, seed_off(PF(10))); float fp = fp_of(hit); int primary = hit->depth == 0;
    float cl = sp_fbm(v3scale(p, 0.12f / u.ss), primary ? 3 : 2, 2.0f, 0.5f);
    v3 matrix = v3scale(ms->base, 1 + 0.35f * u.cl * cl), stone_avg = v3lerp(s1, s2, 0.5f);
    v3 base = v3lerp(matrix, stone_avg, u.sa * 0.8f); float rough = ms->roughness;
    if (primary) {
        float sf = fade(u.ss * 0.6f, fp);
        if (sf > 0.01f) {
            float id, dome, m = agg_stone(&u, p, &id, &dome);
            v3 sc_ = v3scale(v3lerp(s1, s2, hash_f(id, 2)), (0.75f + 0.5f * hash_f(id, 3)) * (0.75f + 0.25f * dome) * (1 + 0.12f * sp_noise3(v3scale(p, 9.0f / u.ss))));
            v3 mt = v3scale(matrix, 1 - 0.35f * u.sa * (1 - m));                   /* gaps between stones are shadowed */
            float gf = fade(u.gs, fp) * u.ga;
            if (gf > 0.01f) { float gid; sp_voronoi(v3scale(p, 1 / u.gs), 1, NULL, NULL, &gid); mt = v3scale(mt, 1 + (gid - 0.5f) * 0.5f * gf); }
            base = v3lerp(base, v3lerp(mt, sc_, m), sf); rough = sp_mix(rough, rough * 0.8f, m * sf);
        }
        sparkle(sc, hit, ms, p, u.gs, spark);
        bump(sc, hit, ms, agg_h, &u, fminf(u.ss * 0.25f, u.gs * 3), 1.0f);
    }
    if (wet > 0) { float w = sp_smoothstep(0.55f - 0.6f * wet, 0.9f - 0.5f * wet, n01(v3add(v3scale(p, 2.2f), V3(4.4f, 1.2f, 8.8f))) - 0.15f * cl);
        base = v3scale(base, 1 - 0.45f * w); rough = sp_mix(rough, 0.18f, w * 0.85f); }
    ms->base = base; ms->roughness = sp_clamp(rough, 0.05f, 1);
}

/* ---- sand: coloured grains, wind ripples, glints */
static const SpParamDef P_SAND[] = {
    {"grain_size", {0.0005f, 0, 0, 0}, 1, "grain size in metres"},
    {"grain_contrast", {0.5f, 0, 0, 0}, 1, "0..1 colour contrast between grains"},
    {"color2", {0.30f, 0.22f, 0.15f, 0}, 3, "colour of the darker mineral grains"},
    {"ripple_length", {0.09f, 0, 0, 0}, 1, "wavelength of wind/water ripples in metres (0 = flat raked sand)"},
    {"ripple_height", {0.007f, 0, 0, 0}, 1, "ripple height in metres"},
    {"ripple_dir", {1, 0.2f, 0, 0}, 3, "object-space wind direction (ripples run across it)"},
    {"dunes", {0.3f, 0, 0, 0}, 1, "0..1 broad soft undulation"},
    {"sparkle", {0.5f, 0, 0, 0}, 1, "0..1 quartz glints"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { float gs, rl, rh, dunes; v3 dir; } SandUD;
static float sand_ripple(const SandUD *u, v3 p) {
    float t = v3dot(p, u->dir) / u->rl + 0.9f * sp_noise3(v3scale(p, 0.35f / u->rl)) + 0.25f * sp_noise3(v3scale(p, 1.3f / u->rl));
    float s = 0.5f + 0.5f * sinf(2 * SP_PI * t + 0.6f * sinf(2 * SP_PI * t));           /* skewed: gentle windward, steep lee */
    return s * (0.6f + 0.4f * n01(v3scale(p, 0.2f / u->rl)));
}
static float sand_h(v3 p, void *ud) {
    const SandUD *u = ud; float h = u->gs * 0.35f * sp_noise3(v3scale(p, 0.8f / u->gs)) + u->dunes * 0.02f * sp_fbm(v3scale(p, 1.5f), 2, 2.0f, 0.5f);
    if (u->rl > 0) h += u->rh * sand_ripple(u, p);
    return h;
}
static void ev_sand(EVAL_ARGS) {
    SandUD u = {fmaxf(PF(0), 5e-5f), fmaxf(PF(3), 0), fmaxf(PF(4), 0), sat(PF(6)), safe_axis(PV(5))}; float gc = sat(PF(1)); v3 c2 = PV(2); float spark = sat(PF(7));
    v3 p = v3add(hit->Po, seed_off(PF(8))); float fp = fp_of(hit); int primary = hit->depth == 0;
    v3 base = v3lerp(ms->base, c2, 0.12f * gc);
    if (u.rl > 0) { float r = sand_ripple(&u, p) * fade(u.rl * 0.5f, fp); base = v3scale(base, 0.93f + 0.10f * r); base = v3lerp(base, c2, 0.15f * gc * (1 - r) * fade(u.rl * 0.5f, fp)); }
    if (primary) {
        float gf = fade(u.gs, fp);
        if (gf > 0.01f) { float id; sp_voronoi(v3scale(p, 1 / u.gs), 1, NULL, NULL, &id); float k = hash_f(id, 1);
            base = v3scale(k < 0.15f * gc + 0.05f ? v3lerp(base, c2, gf) : base, 1 + (id - 0.5f) * 0.3f * gc * gf); }
        sparkle(sc, hit, ms, p, u.gs, spark);
        if (hit->depth == 0 && fade(u.rl > 0 ? u.rl * 0.3f : u.gs, fp) > 0.01f) ms->N = sp_bump(sc, hit, ms->N, sand_h, &u, fmaxf(fp * 0.75f, u.gs * 0.3f), 1.0f);
    }
    ms->base = base;
}

/* ---- snow */
static const SpParamDef P_SNOW[] = {
    {"grain_size", {0.0008f, 0, 0, 0}, 1, "ice crystal size in metres"},
    {"sparkle", {0.8f, 0, 0, 0}, 1, "0..1 crystal glints"},
    {"drift_scale", {0.3f, 0, 0, 0}, 1, "size of wind-drift undulations in metres"},
    {"drift_height", {0.012f, 0, 0, 0}, 1, "height of drifts in metres"},
    {"crust", {0.3f, 0, 0, 0}, 1, "0..1 icy wind crust: smoother, glossier patches"},
    {"shadow_tint", {0.80f, 0.88f, 1.0f, 0}, 3, "tint multiplied into hollows (blue snow shadows)"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { float gs, ds, dh; } SnowUD;
static float snow_h(v3 p, void *ud) { const SnowUD *u = ud; v3 q = v3scale(p, 1 / u->ds);
    return u->dh * (sp_fbm(V3(q.x * 0.6f, q.y * 1.4f, q.z), 3, 2.1f, 0.45f) + 0.15f * sp_noise3(v3scale(q, 9.0f))) + u->gs * 0.4f * sp_noise3(v3scale(p, 0.7f / u->gs)); }
static void ev_snow(EVAL_ARGS) {
    SnowUD u = {fmaxf(PF(0), 5e-5f), fmaxf(PF(2), 1e-3f), fmaxf(PF(3), 0)}; float spark = sat(PF(1)), crust = sat(PF(4)); v3 tint = PV(5);
    v3 p = v3add(hit->Po, seed_off(PF(6))); v3 q = v3scale(p, 1 / u.ds);
    float d = sp_fbm(V3(q.x * 0.6f, q.y * 1.4f, q.z), hit->depth == 0 ? 3 : 2, 2.1f, 0.45f);
    ms->base = v3mul(ms->base, v3lerp(V3(1, 1, 1), tint, sat(0.5f - d) * 0.6f));
    float c = crust * sp_smoothstep(0.1f, 0.5f, sp_noise3(v3add(v3scale(q, 1.7f), V3(3.3f, 9.9f, 2.2f))));
    ms->roughness = sp_clamp(sp_mix(ms->roughness, 0.3f, c), 0.05f, 1);
    if (hit->depth == 0) { sparkle(sc, hit, ms, p, u.gs, spark * 1.8f); ms->N = sp_bump(sc, hit, ms->N, snow_h, &u, fmaxf(fp_of(hit) * 0.75f, u.gs * 0.3f), 1.0f); }
}

/* ---- ice */
static const SpParamDef P_ICE[] = {
    {"frost", {0.4f, 0, 0, 0}, 1, "0..1 frosted / snow-dusted white patches (rough and opaque)"},
    {"frost_scale", {0.06f, 0, 0, 0}, 1, "size of frost patches in metres"},
    {"cracks", {0.4f, 0, 0, 0}, 1, "0..1 white internal fracture lines"},
    {"crack_scale", {0.08f, 0, 0, 0}, 1, "spacing of fractures in metres"},
    {"bubbles", {0.3f, 0, 0, 0}, 1, "0..1 trapped air bubbles (white specks)"},
    {"ripple", {0.3f, 0, 0, 0}, 1, "0..1 surface waviness of refrozen melt"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
static float ice_h(v3 p, void *ud) { float r = *(float *)ud; return r * 0.0012f * (sp_noise3(v3scale(p, 30.0f)) + 0.4f * sp_noise3(v3scale(p, 95.0f))); }
static void ev_ice(EVAL_ARGS) {
    float frost = sat(PF(0)), fsc = fmaxf(PF(1), 1e-3f), cracks = sat(PF(2)), csc = fmaxf(PF(3), 1e-3f), bub = sat(PF(4)), rip = sat(PF(5));
    v3 p = v3add(hit->Po, seed_off(PF(6))); float fp = fp_of(hit); float white = 0;
    float m = sp_fbm(v3scale(p, 1 / fsc), hit->depth == 0 ? 4 : 2, 2.1f, 0.55f) * 0.5f + 0.5f;
    white = frost * sp_smoothstep(0.75f - 0.5f * frost, 1.0f - 0.4f * frost, m + 0.15f);
    if (cracks > 0) { float halo, op; v3 q = v3madd(v3scale(p, 1 / csc), noise3v(v3scale(p, 0.4f / csc)), 0.3f);
        float c = vein_sheet(q, V3(0.58f, 0.52f, 0.63f), 0.6f, 0.012f, 1.6f * fp / csc, &halo, &op) * op + 0.15f * halo;
        white = fmaxf(white, sat(c) * cracks * sp_smoothstep(0.6f - cracks, 1.0f - 0.6f * cracks, n01(v3scale(p, 0.5f / csc)))); }
    if (bub > 0 && hit->depth <= 1) { const float bs = 0.004f; float f = fade(bs * 0.3f, fp), f1, id; sp_voronoi(v3scale(p, 1 / bs), 1, &f1, NULL, &id);
        if (id < 0.2f * bub) white = fmaxf(white, f * (1 - sp_smoothstep(0.05f, 0.08f + 0.15f * hash_f(id, 2), f1)) * 0.8f); }
    ms->base = v3lerp(ms->base, V3(0.92f, 0.95f, 0.97f), white);
    ms->transmission *= 1 - 0.9f * white; ms->roughness = sp_clamp(sp_mix(ms->roughness, 0.65f, white), 0.0f, 1);
    if (rip > 0 && hit->depth <= 3) ms->N = sp_bump(sc, hit, ms->N, ice_h, &rip, fmaxf(fp * 0.75f, 0.001f), 1.0f);
}

/* ---- moss: overlay that grows on whatever material is underneath */
static const SpParamDef P_MOSS[] = {
    {"color", {0.07f, 0.13f, 0.025f, 0}, 3, "deep moss colour"},
    {"color2", {0.11f, 0.16f, 0.04f, 0}, 3, "sun-lit tip colour"},
    {"coverage", {1.0f, 0, 0, 0}, 1, "0..1 how much of the surface is overgrown (below 1 the underlying material shows in patches)"},
    {"clump_size", {0.012f, 0, 0, 0}, 1, "size of moss cushions in metres"},
    {"height", {0.6f, 0, 0, 0}, 1, "0..1 relief of the cushions"},
    {"up_bias", {0.5f, 0, 0, 0}, 1, "0..1 preference for upward-facing surfaces and crevices when coverage < 1"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { float cs, ht; } MossUD;
static float moss_h(v3 p, void *ud) {
    const MossUD *u = ud; v3 q = v3madd(v3scale(p, 1 / u->cs), noise3v(v3scale(p, 0.6f / u->cs)), 0.5f); float f1, f2; sp_voronoi(q, 1, &f1, &f2, NULL);
    return u->ht * u->cs * (0.35f * sqrtf(sat(f2 - f1)) + 0.05f * sp_noise3(v3scale(p, 14.0f / u->cs)) + 0.025f * sp_noise3(v3scale(p, 45.0f / u->cs)));
}
static void ev_moss(EVAL_ARGS) {
    v3 c1 = PV(0), c2 = PV(1); float cov = sat(PF(2)); MossUD u = {fmaxf(PF(3), 5e-4f), sat(PF(4))}; float upb = sat(PF(5));
    v3 p = v3add(hit->Po, seed_off(PF(6))); float fp = fp_of(hit); int primary = hit->depth == 0;
    float mask = 1;
    if (cov < 1) {
        float n = sp_fbm(v3scale(p, 0.25f / u.cs), primary ? 4 : 2, 2.0f, 0.55f) * 0.5f + 0.5f;
        float bias = upb * (0.35f * obj_normal(sc, hit).z + (primary ? 0.5f * (cavity(sc, hit, u.cs, rng, 0.2f) - 0.2f) : 0));
        mask = sp_smoothstep(1 - cov - 0.08f, 1 - cov + 0.08f, n * 0.8f + 0.1f + bias);
        if (mask <= 0) return;
    }
    v3 q = v3madd(v3scale(p, 1 / u.cs), noise3v(v3scale(p, 0.6f / u.cs)), 0.5f); float f1 = 0.5f, f2 = 0.8f, id = 0.5f;
    float cf = primary ? fade(u.cs * 0.5f, fp) : 0; if (cf > 0.01f) sp_voronoi(q, 1, &f1, &f2, &id);
    float tip = sp_mix(0.4f, sqrtf(sat(f2 - f1)) * (0.6f + 0.6f * id), cf) + 0.25f * sp_noise3(v3scale(p, 0.15f / u.cs));
    v3 c = v3scale(v3lerp(c1, c2, sat(tip)), 1 + 0.25f * cf * sp_noise3(v3scale(p, 30.0f / u.cs)));
    ms->base = v3lerp(ms->base, c, mask); ms->roughness = sp_mix(ms->roughness, 0.92f, mask); ms->sheen = sp_mix(ms->sheen, 0.25f, mask);
    ms->sheen_tint = v3lerp(ms->sheen_tint, V3(0.7f, 0.9f, 0.4f), mask); ms->metallic *= 1 - mask; ms->clearcoat *= 1 - mask;
    if (primary && mask > 0.3f) bump(sc, hit, ms, moss_h, &u, u.cs * 0.03f, mask);
}

/* ---- bark */
static const SpParamDef P_BARK[] = {
    {"axis", {0, 0, 1, 0}, 3, "object-space trunk direction (furrows run along it)"},
    {"furrow_color", {0.035f, 0.025f, 0.018f, 0}, 3, "colour deep in the furrows"},
    {"plate_size", {0.025f, 0, 0, 0}, 1, "width of bark plates / ridges in metres"},
    {"elongation", {5.0f, 0, 0, 0}, 1, "how much longer than wide the plates are (1 = blocky oak/pine plates, 10 = stringy)"},
    {"depth", {0.008f, 0, 0, 0}, 1, "furrow depth in metres"},
    {"flake", {0.4f, 0, 0, 0}, 1, "0..1 plate-to-plate tone variation and flaky layering"},
    {"lichen_color", {0.45f, 0.50f, 0.38f, 0}, 3, "colour of lichen patches"},
    {"lichen_amount", {0.15f, 0, 0, 0}, 1, "0..1 lichen coverage on the ridges"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { v3 ax; float ps, el, depth, flake; } BarkUD;
static float bark_plate(const BarkUD *u, v3 p, float *ido) {
    float h = v3dot(p, u->ax); v3 q = v3scale(v3madd(p, u->ax, h * (1 / u->el - 1)), 1 / u->ps);
    q = v3madd(q, noise3v(v3scale(q, 0.5f)), 0.6f);
    float f1, f2, id; sp_voronoi(q, 1, &f1, &f2, &id); if (ido) *ido = id;
    return sp_smoothstep(0.0f, 0.45f, f2 - f1);
}
static float bark_h(v3 p, void *ud) {
    const BarkUD *u = ud; float id, pl = bark_plate(u, p, &id); float h = v3dot(p, u->ax); v3 lat = v3madd(p, u->ax, -h);
    float fib = sp_noise3(v3madd(v3scale(lat, 9.0f / u->ps), u->ax, h * 0.8f / u->ps));
    return u->depth * (pl * (0.8f + 0.4f * u->flake * id) + 0.10f * fib * pl + 0.05f * sp_noise3(v3scale(p, 20.0f / u->ps)));
}
static void ev_bark(EVAL_ARGS) {
    BarkUD u = {safe_axis(PV(0)), fmaxf(PF(2), 1e-3f), fmaxf(PF(3), 0.2f), fmaxf(PF(4), 0), sat(PF(5))}; v3 fc = PV(1), lc = PV(6); float la = sat(PF(7));
    v3 p = v3add(hit->Po, seed_off(PF(8))); float id, pl = bark_plate(&u, p, &id);
    float h = v3dot(p, u.ax); v3 lat = v3madd(p, u.ax, -h);
    float fib = sp_noise3(v3madd(v3scale(lat, 9.0f / u.ps), u.ax, h * 0.8f / u.ps)) * fade(u.ps / 9, fp_of(hit));
    v3 c = v3scale(ms->base, (1 + u.flake * 0.6f * (id - 0.5f)) * (1 + 0.2f * fib));
    c = v3lerp(fc, c, pl);
    if (la > 0) { float l = sp_smoothstep(0.75f - 0.5f * la, 0.95f - 0.4f * la, n01(v3scale(p, 0.35f / u.ps)) * 0.8f + 0.2f * n01(v3scale(p, 3.0f / u.ps))) * pl; c = v3lerp(c, lc, l * 0.85f); }
    ms->base = c; ms->roughness = fmaxf(ms->roughness, 0.8f);
    bump(sc, hit, ms, bark_h, &u, u.ps * 0.04f, 1.0f);
}

/* ---- water surface: travelling wave trains + capillary ripples as a normal perturbation */
static const SpParamDef P_WATER[] = {
    {"wave_length", {0.6f, 0, 0, 0}, 1, "wavelength of the main waves in metres (pond 0.3, lake 2, sea 20)"},
    {"wave_height", {0.012f, 0, 0, 0}, 1, "height of the main waves in metres"},
    {"ripple_length", {0.04f, 0, 0, 0}, 1, "wavelength of small wind ripples in metres"},
    {"ripple_height", {0.0012f, 0, 0, 0}, 1, "height of the small ripples in metres"},
    {"direction", {1, 0.3f, 0, 0}, 3, "object-space wind direction"},
    {"spread", {0.6f, 0, 0, 0}, 1, "0..1 directional spread of the wave trains (0 = parallel swell, 1 = confused chop)"},
    {"phase", {0, 0, 0, 0}, 1, "animation phase (advance for moving water)"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { float wl, wh, rl, rh, spread, phase; v3 dir, side; } WaterUD;
static float water_h(v3 p, void *ud) {
    const WaterUD *u = ud; float h = 0, amp = 1, k = 2 * SP_PI / u->wl, tot = 0;
    for (int i = 0; i < 5; i++) {
        float a = u->spread * 1.1f * (sp_hash1f(i * 0.371f + 0.13f) - 0.5f) * 2; v3 d = v3add(v3scale(u->dir, cosf(a)), v3scale(u->side, sinf(a)));
        float ph = k * v3dot(p, d) + 6.28f * sp_hash1f(i * 0.77f + 0.5f) + u->phase * sqrtf(k) * 3.13f, s = sinf(ph);
        h += amp * (1 - fabsf(s)) * 0.6f + amp * 0.4f * s; tot += amp; k *= 1.73f; amp *= 0.62f;
    }
    h = u->wh * h / tot;
    if (u->rh > 0) h += u->rh * (sp_noise3(v3add(v3scale(p, 2.2f / u->rl), V3(u->phase, 0, 0))) + 0.5f * sp_noise3(v3scale(p, 5.1f / u->rl)));
    return h;
}
static void ev_water(EVAL_ARGS) {
    WaterUD u; u.wl = fmaxf(PF(0), 1e-3f); u.wh = fmaxf(PF(1), 0); u.rl = fmaxf(PF(2), 1e-4f); u.rh = fmaxf(PF(3), 0); u.dir = safe_axis(PV(4)); u.spread = sat(PF(5)); u.phase = PF(6);
    v3 up = fabsf(u.dir.z) < 0.9f ? V3(0, 0, 1) : V3(1, 0, 0); u.side = v3norm(v3cross(up, u.dir));
    if (hit->depth > 4) return;
    float fp = fp_of(hit); if (fade(u.rl, fp) <= 0.01f) u.rh = 0;
    v3 po = v3add(hit->Po, seed_off(PF(7))); Hit h2 = *hit; h2.Po = po;
    ms->N = sp_bump(sc, &h2, ms->N, water_h, &u, fmaxf(fp * 0.75f, (u.rh > 0 ? u.rl : u.wl) * 0.04f), 1.0f);
}

/* ---- skin (simple): pores, fine creases, blotchy tone; SSS amounts come from the material */
static const SpParamDef P_SKIN[] = {
    {"pore_size", {0.0004f, 0, 0, 0}, 1, "pore spacing in metres"},
    {"pore_depth", {0.5f, 0, 0, 0}, 1, "0..1 relief of pores and fine creases"},
    {"blotch", {0.3f, 0, 0, 0}, 1, "0..1 red / pale blotchiness"},
    {"blotch_color", {0.62f, 0.22f, 0.17f, 0}, 3, "colour of flushed areas"},
    {"freckles", {0.0f, 0, 0, 0}, 1, "0..1 freckle density"},
    {"oiliness", {0.3f, 0, 0, 0}, 1, "0..1 sebum: glossier patches"},
    {"seed", {0, 0, 0, 0}, 1, "pattern offset"},
};
typedef struct { float ps, pd; } SkinUD;
static float skin_h(v3 p, void *ud) {
    const SkinUD *u = ud; v3 q = v3madd(v3scale(p, 1 / u->ps), noise3v(v3scale(p, 0.4f / u->ps)), 0.4f); float f1, f2; sp_voronoi(q, 1, &f1, &f2, NULL);
    return u->pd * u->ps * (0.10f * sp_smoothstep(0.0f, 0.25f, f2 - f1) - 0.08f * (1 - sp_smoothstep(0.0f, 0.2f, f1)));
}
static void ev_skin(EVAL_ARGS) {
    SkinUD u = {fmaxf(PF(0), 5e-5f), sat(PF(1))}; float bl = sat(PF(2)); v3 bc = PV(3); float fr = sat(PF(4)), oil = sat(PF(5));
    v3 p = v3add(hit->Po, seed_off(PF(6))); float fp = fp_of(hit); int primary = hit->depth == 0;
    float b = sp_fbm(v3scale(p, 45.0f), primary ? 4 : 2, 2.0f, 0.55f);
    v3 base = v3lerp(ms->base, bc, bl * 0.35f * sp_smoothstep(-0.1f, 0.6f, b)); base = v3scale(base, 1 + 0.06f * bl * sp_noise3(v3scale(p, 260.0f)) * fade(0.004f, fp));
    if (fr > 0 && primary) { const float fs = 0.004f; float f1, id; sp_voronoi(v3scale(p, 1 / fs), 1, &f1, NULL, &id);
        if (id < 0.5f * fr) base = v3lerp(base, v3mul(base, V3(0.55f, 0.38f, 0.28f)), fade(fs * 0.3f, fp) * (1 - sp_smoothstep(0.08f, 0.12f + 0.2f * hash_f(id, 2), f1)) * 0.8f); }
    ms->base = base; ms->roughness = sp_clamp(ms->roughness - 0.15f * oil * sp_smoothstep(0.0f, 0.6f, sp_noise3(v3scale(p, 20.0f))), 0.1f, 1);
    bump(sc, hit, ms, skin_h, &u, u.ps * 0.3f, 1.0f);
}

/* ================================================================== registry */
static const SpProc ORGANIC[] = {
    {"marble", "statuary marble: warm calcite ground (material base) with cloudy drift, sparse soft veins on warped sheets through the block, crystal sparkle, polished high points / matte recesses, optional age patina. Pair with subsurface ~0.7 and sss_radius ~[0.006,0.0045,0.0035]", P_MARBLE, NP(P_MARBLE), ev_marble},
    {"granite", "granite / gabbro: interlocking grains of feldspar (material base), quartz and dark mica with polish and mica glints", P_GRANITE, NP(P_GRANITE), ev_granite},
    {"sandstone", "sandstone: bedded layers, visible sand grains with relief, iron flecks", P_SANDSTONE, NP(P_SANDSTONE), ev_sediment},
    {"limestone", "limestone: pale fine-grained stone with soft bedding, shell flecks and a few pores", P_LIMESTONE, NP(P_LIMESTONE), ev_sediment},
    {"travertine", "travertine: banded sedimentary stone with elongated open (or filled) pores along the beds", P_TRAVERTINE, NP(P_TRAVERTINE), ev_sediment},
    {"slate", "slate: riven cleft steps, fine lineation, grey-green tonal drift and rusty edges", P_SLATE, NP(P_SLATE), ev_slate},
    {"concrete", "cast concrete: paste mottling, sandy relief, aggregate, bug holes, formwork board lines, streak stains", P_CONCRETE, NP(P_CONCRETE), ev_concrete},
    {"plaster", "plaster / stucco / gesso: trowel sweeps, burnished patches, mottling, fine grain, pits", P_PLASTER, NP(P_PLASTER), ev_plaster},
    {"terracotta", "fired clay / terracotta / unglazed ceramic: grog grain, fire-mark mottling, pits, hand-smoothing strokes", P_TERRACOTTA, NP(P_TERRACOTTA), ev_plaster},
    {"alabaster", "alabaster: milky translucent stone with soft clouds and faint brown veins (use subsurface ~0.9, sss_radius ~[0.02,0.014,0.009])", P_ALABASTER, NP(P_ALABASTER), ev_gemstone},
    {"onyx", "onyx marble / agate: swirling honey-brown-white banded translucent stone (use subsurface ~0.8)", P_ONYX, NP(P_ONYX), ev_gemstone},
    {"jade", "jade (nephrite/jadeite): mottled green translucent stone with pale veins and dark inclusions (use subsurface ~0.8)", P_JADE, NP(P_JADE), ev_gemstone},
    {"wood", "solid 3D wood: growth rings about an axis (end grain is correct on every face), earlywood/latewood, pores, rays, chatoyant figure, oil / lacquer / raw finish, weathering. Material base = earlywood colour", P_WOOD, NP(P_WOOD), ev_wood},
    {"leather", "natural leather: irregular pebble grain, pores, flex creases, worn/burnished high spots and edges, soft sheen", P_LEATHER, NP(P_LEATHER), ev_leather},
    {"leatherette", "embossed synthetic covering (camera leatherette, vulcanite, vinyl, book cloth): regular grain in 4 styles", P_LEATHERETTE, NP(P_LEATHERETTE), ev_leatherette},
    {"fabric_weave", "woven cloth with real over/under thread relief: plain, twill, basket/canvas, satin; warp = material base", P_WEAVE, NP(P_WEAVE), ev_weave},
    {"suede", "suede / nubuck / alcantara: brushed nap with finger-mark patches and soft sheen", P_SUEDE, NP(P_SUEDE), ev_fuzz},
    {"felt", "wool felt / baize: matted visible fibres, soft sheen", P_FELT, NP(P_FELT), ev_fuzz},
    {"velvet", "velvet / velour: strong grazing sheen with crushed-pile patches", P_VELVET, NP(P_VELVET), ev_fuzz},
    {"paper", "paper: fibre tooth, cloudy formation, optional laid lines", P_PAPER, NP(P_PAPER), ev_paper},
    {"cardboard", "kraft cardboard: coarse fibres, flecks, corrugation show-through ribs", P_CARDBOARD, NP(P_CARDBOARD), ev_paper},
    {"cork", "cork: compressed granules with dark pits", P_CORK, NP(P_CORK), ev_cork},
    {"soil", "bare soil / dirt: fine crumbly matrix with clods, a few stones, damp patches", P_SOIL, NP(P_SOIL), ev_aggregate},
    {"gravel", "gravel / pebbles: packed rounded stones of mixed colours with shadowed gaps", P_GRAVEL, NP(P_GRAVEL), ev_aggregate},
    {"asphalt", "asphalt / tarmac: dark bitumen (material base) with grey aggregate, glints, damp patches", P_ASPHALT, NP(P_ASPHALT), ev_aggregate},
    {"sand", "sand: coloured grains, wind ripples, soft dunes, quartz glints", P_SAND, NP(P_SAND), ev_sand},
    {"snow", "snow: drifted relief, crystal sparkle, wind crust, blue hollows (use subsurface ~0.9, sss_radius ~[0.010,0.014,0.018])", P_SNOW, NP(P_SNOW), ev_snow},
    {"ice", "ice: frost patches, white fracture lines, air bubbles and surface waviness over a transmissive material (transmission ~0.9, ior 1.31)", P_ICE, NP(P_ICE), ev_ice},
    {"moss", "moss overlay: green cushions growing over the underlying material, preferring tops and crevices when coverage < 1", P_MOSS, NP(P_MOSS), ev_moss},
    {"bark", "tree bark: elongated ridged plates with deep dark furrows, fibrous striation, lichen", P_BARK, NP(P_BARK), ev_bark},
    {"water_surface", "water surface normals for a ground plane: wave trains + wind ripples (use transmission 1, ior 1.33, roughness 0.02)", P_WATER, NP(P_WATER), ev_water},
    {"skin", "simple skin detail: pores, fine creases, blotchy tone, freckles (use subsurface ~0.8, sss_radius ~[0.0037,0.0014,0.0007])", P_SKIN, NP(P_SKIN), ev_skin},
};
const SpProc *sp_procs_organic(int *count) { *count = NP(ORGANIC); return ORGANIC; }
