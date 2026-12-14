/* procs_surface.c - procedural shader layers for man-made hard surfaces + universal wear/ageing layers.
 *
 * CONVENTIONS (all layers in this file)
 *  - Sizes, radii and pitches are in METRES of object space (hit->Po). Models are real-world scale: 1e-4 = 0.1 mm.
 *  - Base-finish layers (parkerized, anodized, painted, ...) are self-contained: they SET base colour, metallic and
 *    roughness from their own parameters. A colour parameter whose first component is negative, or a scalar finish
 *    parameter that is negative, means "keep what the material / previous layer already has".
 *  - Wear layers (edge_wear, scratches, dust, grime, rust, ...) stack on anything; put them AFTER the base finish.
 *    Suggested order: finish, round_edges, edge_wear, scratches, rust/patina, grime, dust/fingerprints/oil_film/wet.
 *  - Detail finer than the pixel footprint fades out (and turns into roughness where that is physically right);
 *    bumps and the ray probes are skipped on secondary bounces.
 */
#include "sp_procs.h"

#define F(i) (pp[4 * (i)])
#define C(i) V3(pp[4 * (i)], pp[4 * (i) + 1], pp[4 * (i) + 2])
#define NP(a) ((int)(sizeof(a) / sizeof((a)[0])))
#define EV(name) static void name(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng)

static inline float sat(float x) { return sp_clamp(x, 0, 1); }
static inline v3 keepc(v3 c, v3 cur) { return c.x < 0 ? cur : c; }
static inline float keepf(float v, float cur) { return v < 0 ? cur : v; }
static inline float possz(float s, float d) { return s > 1e-7f ? s : d; }
static inline v3 axis_or(v3 a, v3 d) { float l = v3len(a); return l > 1e-6f ? v3scale(a, 1 / l) : d; }
/* visibility of a feature of `size` metres: 1 = resolved, 0 = smaller than the pixel (or deep secondary bounce) */
static inline float vis(const Hit *hit, float size) {
    if (hit->depth > 1) return 0;
    if (hit->footprint <= 0) return 1;
    return sp_smoothstep(1.2f, 3.5f, size / hit->footprint);
}
static inline int octs(const Hit *hit, float size, int want) {       /* octaves that are still larger than a pixel */
    if (hit->footprint <= 0) return hit->depth > 0 ? (want > 2 ? 2 : want) : want;
    int n = 1; float s = size * 0.5f;
    while (n < want && s > hit->footprint * 0.7f) { n++; s *= 0.5f; }
    return n;
}
static inline v3 rotp(v3 p) { return V3(0.36f * p.x + 0.48f * p.y - 0.8f * p.z, -0.8f * p.x + 0.6f * p.y, 0.48f * p.x + 0.64f * p.y + 0.6f * p.z); }
/* fbm with a rotation between octaves: hides the axis-aligned noise lattice. about -1..1 (mostly +-0.5) */
static float fbmr(v3 p, int oct) {
    float a = 0.5f, s = 0, n = 0; p = rotp(p);
    for (int i = 0; i < oct; i++) { s += a * sp_noise3(p); n += a; p = v3add(v3scale(rotp(p), 2.03f), V3(17.3f, -9.1f, 4.7f)); a *= 0.5f; }
    return s / n;
}
static inline float fbm01(v3 p, int oct) { return sat(0.5f + 0.95f * fbmr(p, oct)); }
static inline float vnoise1(float x, int seed) {
    float f = floorf(x), t = x - f; t = t * t * (3 - 2 * t); int i = (int)f;
    return sp_mix(sp_hash3f(i, seed, 3), sp_hash3f(i + 1, seed, 3), t);
}
static inline float lines1(float x, int seed) { return 0.5f * vnoise1(x, seed) + 0.3f * vnoise1(x * 2.7f + 3.1f, seed + 1) + 0.2f * vnoise1(x * 7.3f + 1.7f, seed + 2); }
static inline v3 idrand(float id) { uint32_t h = sp_hash_u((uint32_t)(id * 16777216.0f) + 0x9e3779b9U); return V3((h & 1023) / 1023.0f, ((h >> 10) & 1023) / 1023.0f, ((h >> 20) & 1023) / 1023.0f); }
static inline float tri01(float x) { x -= floorf(x); return 1 - fabsf(2 * x - 1); }   /* triangle wave 0..1, peak at 0.5 */
static inline v3 obj_normal(const Scene *sc, const Hit *hit) { return v3norm(sp_world_dir_to_obj(sc, hit, hit->front ? hit->Ng : v3neg(hit->Ng))); }
static inline void set_aniso(const Scene *sc, const Hit *hit, MatSample *ms, v3 dir_obj, float a) { (void)sc; (void)hit; ms->aniso_dir = dir_obj; ms->anisotropy = sp_clamp(a, -1, 1); }
static inline void rough_floor(MatSample *ms) { ms->roughness = sp_clamp(ms->roughness, 0.015f, 1); }

/* generic bump heights */
typedef struct { float inv, amp; int oct; v3 off; float a, b, c; v3 ax, ay, az, org; } HP;
static inline HP mkhp(float inv, float amp, int oct, v3 off, float a, float b) { HP h; memset(&h, 0, sizeof h); h.inv = inv; h.amp = amp; h.oct = oct; h.off = off; h.a = a; h.b = b; return h; }
static float h_fbm(v3 p, void *ud) { const HP *h = ud; return fbmr(v3add(v3scale(p, h->inv), h->off), h->oct) * h->amp; }
static float h_ridge(v3 p, void *ud) {      /* wrinkle finish: warped ridges */
    const HP *h = ud; v3 q = v3add(v3scale(p, h->inv), h->off); q = sp_warp(q, 0.6f, 0.7f);
    float r = 1 - fabsf(sp_noise3(rotp(q))); return r * r * h->amp;
}
static float h_pits(v3 p, void *ud) {       /* orange peel + sparse round pits */
    const HP *h = ud; v3 q = v3add(v3scale(p, h->inv), h->off);
    float f1, id; sp_voronoi(rotp(v3scale(q, 0.6f)), 1.0f, &f1, NULL, &id);
    float pit = id < h->a ? -sp_smoothstep(0.38f, 0.05f, f1) * h->b : 0;
    return (fbmr(q, h->oct) + pit) * h->amp;
}
static v3 bump(const Scene *sc, const Hit *hit, v3 N, sp_height_fn fn, HP *h, float size, float strength) {
    if (hit->depth > 0 || strength <= 0) return N;
    float eps = fmaxf(size * 0.12f, hit->footprint * 0.5f);
    return sp_bump(sc, hit, N, fn, h, eps, strength);
}

/* ---------------------------------------------------------------------------------------------------------------
 * Scratch field: every grid cell holds up to K random planes; a scratch is where such a plane cuts the surface.
 * Works on any geometry without UVs. Returns intensity 0..1; *across = object-space direction across the scratch. */
static float scratch_field(v3 p, v3 nobj, float cell, float width, float density, v3 dir, float bias, int K, int seed, float minw, v3 *across) {
    v3 q = v3scale(p, 1.0f / cell);
    int X = (int)floorf(q.x - 0.5f), Y = (int)floorf(q.y - 0.5f), Z = (int)floorf(q.z - 0.5f);
    float best = 0; v3 bg = V3(0, 0, 0);
    for (int k = 0; k < 2; k++) for (int j = 0; j < 2; j++) for (int i = 0; i < 2; i++) for (int s = 0; s < K; s++) {
        int cx = X + i, cy = Y + j, cz = Z + k;
        uint32_t h = sp_hash3i(cx + seed * 131, cy + s * 7919, cz - seed * 17);
        if ((h & 0xffff) * (1.0f / 65535.0f) > density) continue;
        float ra = ((h >> 16) & 255) / 255.0f, rb = (h >> 24) / 255.0f;
        v3 r1 = sp_hash3v(cx + s * 31 + seed, cy + 5, cz), r2 = sp_hash3v(cx - 11, cy + s * 17 + seed + 101, cz + 3);
        v3 c = V3(cx + r1.x, cy + r1.y, cz + r1.z);
        v3 m = v3norm(V3(r2.x * 2 - 1, r2.y * 2 - 1, r2.z * 2 - 1));
        if (bias > 0) { v3 m2 = v3cross(dir, m); float l = v3len(m2); if (l > 1e-3f) m = v3norm(v3lerp(m, v3scale(m2, 1 / l), bias)); }
        v3 dp = v3sub(q, c); float d2 = v3dot(dp, dp), R = 0.5f * (0.45f + 0.55f * ra);
        if (d2 > R * R) continue;
        float mn = v3dot(m, nobj), sn = sqrtf(fmaxf(1 - mn * mn, 0.04f));
        float dn = v3dot(dp, m), d = fabsf(dn) / sn * cell;
        float w = width * (0.5f + rb), we = fmaxf(w, minw);
        float a = 1 - d / we; if (a <= 0) continue;
        a *= sp_smoothstep(R * R, R * R * 0.45f, d2) * sp_smoothstep(0.97f, 0.8f, fabsf(mn)) * (0.35f + 0.65f * ra) * (w / we);
        if (a > best) { best = a; bg = v3scale(m, dn < 0 ? -1.0f : 1.0f); }
    }
    if (across) *across = bg;
    return best;
}
/* thin-film interference tint (cheap 3-wavelength model), used as a BSDF-independent fallback for oil/temper colours */
static v3 film_tint(float nm, float ior, float cosv) {
    float ct = sqrtf(fmaxf(1 - (1 - cosv * cosv) / (ior * ior), 0.0f)), opd = 2 * ior * nm * ct;
    return V3(0.5f - 0.5f * cosf(2 * SP_PI * opd / 630.0f), 0.5f - 0.5f * cosf(2 * SP_PI * opd / 540.0f), 0.5f - 0.5f * cosf(2 * SP_PI * opd / 455.0f));
}

/* ================================================= BASE FINISHES ================================================= */

static const SpParamDef P_PARK[] = {
    /*0*/ {"color", {0.055f, 0.06f, 0.055f, 0}, 3, "coating colour; manganese phosphate is charcoal with a grey-green cast, zinc phosphate lighter grey"},
    /*1*/ {"roughness", {0.62f, 0, 0, 0}, 1, "base roughness of the matte crystalline coating"},
    /*2*/ {"metallic", {0.55f, 0, 0, 0}, 1, "0 = chalky dry phosphate, 1 = dark metallic sheen"},
    /*3*/ {"mottle", {0.35f, 0, 0, 0}, 1, "strength of the large blotchy tone variation (bath/absorption unevenness)"},
    /*4*/ {"mottle_size", {0.012f, 0, 0, 0}, 1, "size of the blotches in metres"},
    /*5*/ {"grain", {0.5f, 0, 0, 0}, 1, "strength of the micro-crystalline grain (bump + speckle)"},
    /*6*/ {"grain_size", {0.00014f, 0, 0, 0}, 1, "crystal size in metres"},
    /*7*/ {"oil", {0.25f, 0, 0, 0}, 1, "oiled look: patches get darker and smoother (0 = bone dry, 1 = freshly oiled)"},
    /*8*/ {"tint2", {0.066f, 0.058f, 0.048f, 0}, 3, "second tone the mottling drifts toward (brownish grey)"},
};
EV(ev_parkerized) {
    v3 p = hit->Po; float msz = possz(F(4), 0.012f), gsz = possz(F(6), 0.00014f);
    v3 col = keepc(C(0), ms->base);
    float n1 = fbmr(v3scale(sp_warp(p, msz * 0.5f, 0.6f / msz), 1 / msz), octs(hit, msz, 4));
    float n2 = fbm01(v3add(v3scale(p, 0.37f / msz), V3(9.2f, 3.3f, -5.1f)), 3);
    col = v3lerp(col, keepc(C(8), col), sat(0.5f + n1 * 1.4f) * sat(F(3) * 1.2f));
    col = v3scale(col, 1 + F(3) * 0.9f * n1);
    float rough = keepf(F(1), ms->roughness) * (1 + 0.18f * F(3) * n1);
    float oilm = sp_smoothstep(0.62f - 0.6f * F(7), 0.95f - 0.5f * F(7), n2 + 0.25f * n1) * sat(F(7) * 1.5f);
    col = v3scale(col, 1 - 0.3f * oilm); rough *= 1 - 0.38f * oilm;
    float v = vis(hit, gsz);
    if (v > 0 && F(5) > 0) {
        float sp = fbmr(v3scale(p, 1 / gsz), 2);
        col = v3scale(col, 1 + 0.5f * F(5) * v * sp);
        HP h = mkhp(1 / gsz, gsz * 0.22f, 2, V3(0, 0, 0), 0, 0);
        ms->N = bump(sc, hit, ms->N, h_fbm, &h, gsz, F(5) * v * (1 - 0.5f * oilm));
    }
    ms->base = col; ms->metallic = keepf(F(2), ms->metallic); ms->roughness = rough; ms->specular = 0.8f; rough_floor(ms);
}

static const SpParamDef P_ANOD[] = {
    /*0*/ {"color", {0.018f, 0.018f, 0.02f, 0}, 3, "dye colour (black default; clear anodize = [0.75,0.76,0.77])"},
    /*1*/ {"roughness", {0.4f, 0, 0, 0}, 1, "satin level: 0.25 bright-dip, 0.4 satin, 0.55 bead-blasted matte"},
    /*2*/ {"metallic", {0.9f, 0, 0, 0}, 1, "how metallic the dyed oxide reads (0.85-1)"},
    /*3*/ {"lines", {0.3f, 0, 0, 0}, 1, "visibility of the machining lines showing through the anodic layer"},
    /*4*/ {"line_pitch", {0.00025f, 0, 0, 0}, 1, "spacing of the machining lines in metres"},
    /*5*/ {"line_axis", {1, 0, 0, 0}, 3, "object-space axis the lines are stacked along (lathe axis / normal to the tool path)"},
    /*6*/ {"mottle", {0.12f, 0, 0, 0}, 1, "dye-uptake and handling variation in colour and gloss"},
    /*7*/ {"blast", {0.3f, 0, 0, 0}, 1, "bead-blast micro texture strength under the layer"},
    /*8*/ {"fade", {0, 0, 0, 0}, 1, "0..1 sun-faded dye: shifts black toward purple-bronze, colours toward pale"},
};
EV(ev_anodized) {
    v3 p = hit->Po, col = keepc(C(0), ms->base); float rough = keepf(F(1), ms->roughness);
    float pitch = possz(F(4), 0.00025f); v3 ax = axis_or(C(5), V3(1, 0, 0));
    float m = fbmr(v3scale(p, 1 / 0.02f), 3);
    col = v3scale(col, 1 + 0.6f * F(6) * m); rough *= 1 + 0.5f * F(6) * fbmr(v3add(v3scale(p, 1 / 0.008f), V3(4, 7, 1)), 3);
    if (F(8) > 0) { float l = v3lum(col); col = v3lerp(col, v3add(v3scale(col, 0.6f), V3(0.07f + 0.5f * l, 0.035f + 0.42f * l, 0.06f + 0.46f * l)), sat(F(8)) * (0.6f + 0.4f * m)); }
    float v = vis(hit, pitch * 2);
    if (v > 0 && F(3) > 0) {
        float u = v3dot(p, ax) / pitch, ln = lines1(u, 11) - 0.5f;
        rough *= 1 + 0.55f * F(3) * v * ln; col = v3scale(col, 1 + 0.35f * F(3) * v * ln);
        if (hit->depth == 0) {
            float e = 0.15f, g = (lines1(u + e, 11) - lines1(u - e, 11)) / (2 * e * pitch) * pitch * 0.06f;
            v3 aw = sp_obj_dir_to_world(sc, hit, ax); aw = v3sub(aw, v3scale(ms->N, v3dot(aw, ms->N)));
            ms->N = v3norm(v3sub(ms->N, v3scale(aw, g * F(3) * v)));
        }
        v3 dir = v3cross(ax, obj_normal(sc, hit)); if (v3len(dir) > 0.2f) set_aniso(sc, hit, ms, v3norm(dir), 0.35f * F(3));
    }
    float bs = 0.00012f, vb = vis(hit, bs);
    if (F(7) > 0) {
        if (vb > 0) { HP h = mkhp(1 / bs, bs * 0.15f, 2, V3(0, 0, 0), 0, 0); ms->N = bump(sc, hit, ms->N, h_fbm, &h, bs, F(7) * vb); }
        rough += 0.06f * F(7) * (1 - vb);
    }
    ms->base = col; ms->metallic = keepf(F(2), ms->metallic); ms->roughness = rough; rough_floor(ms);
}

static const SpParamDef P_BLUED[] = {
    /*0*/ {"color", {0.016f, 0.02f, 0.034f, 0}, 3, "oxide colour seen face-on: deep blue-black (rust blue: greyer, fire blue: [0.03,0.08,0.3])"},
    /*1*/ {"polish", {0.75f, 0, 0, 0}, 1, "0 = matte bead-blasted blue, 0.75 = commercial polish, 1 = mirror 'royal blue'"},
    /*2*/ {"sheen_color", {0.055f, 0.075f, 0.15f, 0}, 3, "colour of the bright reflections / grazing sheen (blue-violet oxide film)"},
    /*3*/ {"sheen", {0.45f, 0, 0, 0}, 1, "strength of the view-dependent blue sheen"},
    /*4*/ {"plum", {0.15f, 0, 0, 0}, 1, "patchy plum-brown drift of aged or high-nickel steel bluing"},
    /*5*/ {"polish_lines", {0.25f, 0, 0, 0}, 1, "faint directional polishing lines"},
    /*6*/ {"line_dir", {1, 0, 0, 0}, 3, "object-space direction of the polishing lines"},
    /*7*/ {"thin_film", {0, 0, 0, 0}, 1, "optional real thin-film thickness in nm handed to the BSDF (0 = use the built-in sheen model only)"},
};
EV(ev_blued) {
    v3 p = hit->Po, col = keepc(C(0), ms->base); float pol = sat(F(1));
    float rough = sp_mix(0.5f, 0.07f, powf(pol, 0.8f));
    float n = fbmr(v3scale(p, 1 / 0.025f), 3), cv = sat(v3dot(ms->N, hit->wo));
    col = v3lerp(col, V3(0.05f, 0.025f, 0.03f), sat(F(4) * (0.5f + 1.2f * n)));
    float fz = powf(1 - cv, 2.5f);
    col = v3lerp(col, keepc(C(2), col), sat(F(3) * (0.2f + 0.8f * fz)));
    col = v3scale(col, 1 + 0.25f * n);
    v3 d = axis_or(C(6), V3(1, 0, 0)), nobj = obj_normal(sc, hit);
    float lw = 0.00008f, v = vis(hit, lw * 3);
    if (F(5) > 0) {
        v3 across = v3cross(d, nobj);
        if (v3len(across) > 0.15f && v > 0) {
            across = v3norm(across);
            float u = v3dot(p, across) / lw + 3.0f * fbmr(v3scale(p, 1 / 0.004f), 2), ln = lines1(u, 23) - 0.5f;
            rough *= 1 + 0.7f * F(5) * v * ln;
        }
        set_aniso(sc, hit, ms, d, 0.3f * F(5) * pol);
    }
    ms->base = col; ms->metallic = 1; ms->roughness = rough; rough_floor(ms);
    if (F(7) > 0) { ms->thin_film = F(7); ms->thin_film_ior = 2.4f; }
}

static const SpParamDef P_BRUSH[] = {
    /*0*/ {"color", {-1, -1, -1, 0}, 3, "metal colour; negative = keep the material base colour"},
    /*1*/ {"roughness", {0.3f, 0, 0, 0}, 1, "mean roughness (0.2 fine satin, 0.4 coarse grit)"},
    /*2*/ {"direction", {1, 0, 0, 0}, 3, "object-space brushing direction (ignored when circular = 1)"},
    /*3*/ {"anisotropy", {0.7f, 0, 0, 0}, 1, "0..1 stretch of the highlight across the brushing direction"},
    /*4*/ {"streak_width", {0.00012f, 0, 0, 0}, 1, "width of individual brush lines in metres"},
    /*5*/ {"streak_length", {0.03f, 0, 0, 0}, 1, "length of brush lines in metres"},
    /*6*/ {"streak_var", {0.35f, 0, 0, 0}, 1, "roughness / brightness variation between streaks"},
    /*7*/ {"bump", {0.4f, 0, 0, 0}, 1, "depth of the fine grooves"},
    /*8*/ {"circular", {0, 0, 0, 0}, 1, "1 = circular (spun / lathe-brushed) grain around `axis` through `center`"},
    /*9*/ {"axis", {0, 0, 1, 0}, 3, "axis of the circular grain"},
    /*10*/ {"center", {0, 0, 0, 0}, 3, "a point on that axis (object space, metres)"},
    /*11*/ {"metallic", {1, 0, 0, 0}, 1, "metalness set by the layer (negative = keep)"},
};
EV(ev_brushed) {
    v3 p = hit->Po, nobj = obj_normal(sc, hit), dir;
    float sw = possz(F(4), 0.00012f), sl = possz(F(5), 0.03f), rough = keepf(F(1), ms->roughness);
    float along;
    if (F(8) > 0.5f) {
        v3 ax = axis_or(C(9), V3(0, 0, 1)), q = v3sub(p, C(10)), rad = v3sub(q, v3scale(ax, v3dot(q, ax)));
        float R = v3len(rad); dir = R > 1e-7f ? v3norm(v3cross(ax, rad)) : V3(1, 0, 0);
        along = atan2f(v3dot(rad, v3cross(ax, fabsf(ax.z) < 0.9f ? V3(0, 0, 1) : V3(1, 0, 0))), 1e-9f + v3dot(rad, v3norm(v3cross(v3cross(ax, fabsf(ax.z) < 0.9f ? V3(0, 0, 1) : V3(1, 0, 0)), ax)))) * fmaxf(R, 0.002f);
    } else { dir = axis_or(C(2), V3(1, 0, 0)); along = v3dot(p, dir); }
    v3 a1 = v3cross(dir, nobj); float l1 = v3len(a1);
    if (l1 < 0.1f) { v3 t, b; sp_onb(dir, &t, &b); a1 = t; } else a1 = v3scale(a1, 1 / l1);
    v3 a2 = v3cross(dir, a1);
    float v = vis(hit, sw * 2);
    v3 q = F(8) > 0.5f ? v3sub(p, C(10)) : p;
    float u = v3dot(q, a1) / sw, w = v3dot(q, a2) / (sw * 6), s = along / sl;
    float coarse = sp_noise3(V3(u * 0.08f, w * 0.5f + 7.7f, s * 0.6f));
    if (v > 0) {
        float n = sp_noise3(V3(u, w, s)) * 0.6f + sp_noise3(V3(u * 2.9f + 5.3f, w * 2.1f, s * 1.7f + 2.2f)) * 0.4f;
        rough *= 1 + F(6) * v * (0.9f * n);
        ms->base = v3scale(keepc(C(0), ms->base), 1 + 0.25f * F(6) * v * n);
        if (hit->depth == 0 && F(7) > 0) {
            float e = 0.2f, n2 = sp_noise3(V3(u + e, w, s)) * 0.6f + sp_noise3(V3((u + e) * 2.9f + 5.3f, w * 2.1f, s * 1.7f + 2.2f)) * 0.4f;
            v3 aw = sp_obj_dir_to_world(sc, hit, a1); aw = v3sub(aw, v3scale(ms->N, v3dot(aw, ms->N)));
            ms->N = v3norm(v3sub(ms->N, v3scale(aw, (n2 - n) / e * 0.12f * F(7) * v)));
        }
    } else ms->base = keepc(C(0), ms->base);
    rough *= 1 + 0.35f * F(6) * coarse;
    ms->roughness = rough; ms->metallic = keepf(F(11), ms->metallic);
    set_aniso(sc, hit, ms, dir, F(3)); rough_floor(ms);
}

static const SpParamDef P_POLISH[] = {
    /*0*/ {"color", {-1, -1, -1, 0}, 3, "metal colour (F0). chrome [0.55,0.56,0.57] nickel [0.66,0.61,0.53] stainless [0.6,0.6,0.6] brass [0.89,0.68,0.3] copper [0.95,0.58,0.42] gold [1.0,0.74,0.32] aluminium [0.91,0.92,0.92] titanium [0.54,0.5,0.45] silver [0.96,0.95,0.92]; negative = keep material base"},
    /*1*/ {"roughness", {0.045f, 0, 0, 0}, 1, "mirror level: 0.02 show chrome, 0.05 hand polish, 0.12 dull polish"},
    /*2*/ {"scratches", {0.35f, 0, 0, 0}, 1, "density of hairline micro-scratches (cleaning-cloth swirls)"},
    /*3*/ {"scratch_length", {0.004f, 0, 0, 0}, 1, "typical micro-scratch length in metres"},
    /*4*/ {"haze", {0.25f, 0, 0, 0}, 1, "cloudy roughness variation (polishing compound haze, handling)"},
    /*5*/ {"haze_size", {0.012f, 0, 0, 0}, 1, "size of the haze clouds in metres"},
    /*6*/ {"metallic", {1, 0, 0, 0}, 1, "metalness set by the layer (negative = keep)"},
};
EV(ev_polished) {
    v3 p = hit->Po; float rough = keepf(F(1), ms->roughness), hs = possz(F(5), 0.012f);
    ms->base = keepc(C(0), ms->base); ms->metallic = keepf(F(6), ms->metallic);
    float hz = fbm01(v3scale(p, 1 / hs), 3);
    rough += F(4) * 0.12f * sp_smoothstep(0.35f, 0.85f, hz);
    if (F(2) > 0 && hit->depth <= 1) {
        float L = possz(F(3), 0.004f); v3 ac, nobj = obj_normal(sc, hit);
        float w = 0.000012f, a = scratch_field(p, nobj, L, w, sat(0.3f + 0.7f * F(2)), V3(1, 0, 0), 0, 2, 5, hit->footprint * 0.6f, &ac);
        rough += a * 0.35f * sat(F(2) * 2);
        if (hit->footprint > 0 && w < hit->footprint) rough += 0.02f * F(2);
    }
    ms->roughness = rough; rough_floor(ms);
}

static const SpParamDef P_MACH[] = {
    /*0*/ {"color", {-1, -1, -1, 0}, 3, "metal colour; negative = keep the material base colour"},
    /*1*/ {"roughness", {0.28f, 0, 0, 0}, 1, "mean roughness of the cut surface"},
    /*2*/ {"mode", {0, 0, 0, 0}, 1, "0 = lathe (rings around `axis`: helical on diameters, concentric on faces), 1 = linear (shaper / fly-cut lines stacked along `axis`), 2 = face-milled arcs (cutter sweeping along `axis`)"},
    /*3*/ {"axis", {1, 0, 0, 0}, 3, "object-space lathe axis / stacking direction / feed direction"},
    /*4*/ {"center", {0, 0, 0, 0}, 3, "a point on the lathe axis (object space, metres)"},
    /*5*/ {"pitch", {0.00018f, 0, 0, 0}, 1, "feed per revolution = groove spacing in metres"},
    /*6*/ {"depth", {0.4f, 0, 0, 0}, 1, "groove depth / visibility 0..1"},
    /*7*/ {"irregularity", {0.4f, 0, 0, 0}, 1, "groove-to-groove variation (chatter, tool wear)"},
    /*8*/ {"cutter", {0.012f, 0, 0, 0}, 1, "mode 2: cutter diameter in metres (also the pass width)"},
    /*9*/ {"metallic", {1, 0, 0, 0}, 1, "metalness set by the layer (negative = keep)"},
};
EV(ev_machined) {
    v3 p = hit->Po, ax = axis_or(C(3), V3(1, 0, 0)), nobj = obj_normal(sc, hit), q = v3sub(p, C(4));
    float pitch = possz(F(5), 0.00018f), rough = keepf(F(1), ms->roughness); int mode = (int)(F(2) + 0.5f);
    float z = v3dot(q, ax); v3 rad = v3sub(q, v3scale(ax, z)); float R = v3len(rad);
    float u; v3 gdir, tdir;       /* u = groove coordinate (in pitches); gdir = d(u)/dp direction; tdir = groove tangent */
    if (mode == 0) {
        float wf = sp_smoothstep(0.5f, 0.85f, fabsf(v3dot(nobj, ax)));   /* 1 on faces (normal along the axis) */
        v3 rd = R > 1e-7f ? v3scale(rad, 1 / R) : V3(0, 0, 0);
        u = sp_mix(z, R, wf) / pitch; gdir = wf > 0.5f ? rd : ax;
        tdir = R > 1e-7f ? v3norm(v3cross(ax, rd)) : V3(0, 1, 0);
    } else if (mode == 1) { u = z / pitch; gdir = ax; tdir = v3cross(ax, nobj); tdir = v3len(tdir) > 0.1f ? v3norm(tdir) : V3(0, 1, 0);
    } else {
        float Rc = 0.5f * possz(F(8), 0.012f); v3 side = v3cross(nobj, ax); side = v3len(side) > 0.1f ? v3norm(side) : V3(0, 1, 0);
        float y = v3dot(q, side), yc = (floorf(y / (1.8f * Rc)) + 0.5f) * 1.8f * Rc, dy = y - yc;
        float arc = sqrtf(fmaxf(Rc * Rc - dy * dy, 0.0f));
        u = (z - arc) / pitch + sp_hash3f((int)floorf(y / (1.8f * Rc)), 3, 9) * 7;
        gdir = v3norm(v3add(ax, v3scale(side, dy / fmaxf(arc, Rc * 0.2f)))); tdir = v3cross(gdir, nobj); tdir = v3len(tdir) > 0.1f ? v3norm(tdir) : side;
    }
    ms->base = keepc(C(0), ms->base); ms->metallic = keepf(F(9), ms->metallic);
    float v = vis(hit, pitch), irr = sat(F(7));
    float per = floorf(u), var = sp_hash3f((int)per, 41, 7), slow = lines1(u * 0.07f, 31) - 0.5f;
    if (v > 0) {
        float prof = tri01(u), dep = F(6) * (1 - 0.6f * irr * var);
        rough *= 1 + v * F(6) * (0.5f * (var - 0.5f) * irr + 0.25f * (prof - 0.5f));
        ms->base = v3scale(ms->base, 1 + 0.12f * v * F(6) * (var - 0.5f) * irr);
        if (hit->depth == 0) {
            float f = u - per, slope = (f < 0.8f ? 1.0f : -4.0f) * 0.05f * dep;     /* saw-tooth tool profile */
            slope *= sp_smoothstep(0.0f, 0.06f, f) * sp_smoothstep(1.0f, 0.97f, f) * sp_smoothstep(0.76f, 0.8f, f) + (f < 0.8f ? sp_smoothstep(0.0f, 0.06f, f) * sp_smoothstep(0.8f, 0.76f, f) : 0);
            v3 gw = sp_obj_dir_to_world(sc, hit, gdir); gw = v3sub(gw, v3scale(ms->N, v3dot(gw, ms->N)));
            ms->N = v3norm(v3sub(ms->N, v3scale(gw, slope * v)));
        }
    }
    rough *= 1 + 0.5f * irr * F(6) * slow;
    rough += 0.05f * F(6) * (1 - v);
    ms->roughness = rough; set_aniso(sc, hit, ms, tdir, 0.3f + 0.5f * sat(F(6))); rough_floor(ms);
}

static const SpParamDef P_CAST[] = {
    /*0*/ {"color", {-1, -1, -1, 0}, 3, "metal colour; negative = keep the material base colour"},
    /*1*/ {"roughness", {0.5f, 0, 0, 0}, 1, "base roughness of the as-cast skin"},
    /*2*/ {"size", {0.0009f, 0, 0, 0}, 1, "grain size of the mould texture in metres (sand cast ~1 mm, die / investment cast ~0.3 mm)"},
    /*3*/ {"depth", {0.5f, 0, 0, 0}, 1, "relief strength of the orange-peel skin"},
    /*4*/ {"pits", {0.25f, 0, 0, 0}, 1, "fraction of grains that are open pits / porosity"},
    /*5*/ {"mottle", {0.25f, 0, 0, 0}, 1, "oxide / scale tone variation"},
    /*6*/ {"metallic", {1, 0, 0, 0}, 1, "metalness set by the layer (negative = keep)"},
};
EV(ev_cast) {
    v3 p = hit->Po; float sz = possz(F(2), 0.0009f), v = vis(hit, sz);
    ms->base = keepc(C(0), ms->base); ms->metallic = keepf(F(6), ms->metallic);
    float rough = keepf(F(1), ms->roughness), n = fbmr(v3scale(p, 1 / (sz * 9)), 3);
    ms->base = v3scale(ms->base, 1 + 0.7f * F(5) * n); rough *= 1 + 0.3f * F(5) * n;
    if (v > 0) {
        HP h = mkhp(1 / sz, sz * 0.3f, 3, V3(0, 0, 0), sat(F(4)), 1.6f);
        ms->N = bump(sc, hit, ms->N, h_pits, &h, sz, F(3) * v);
        if (F(4) > 0) { float f1, id; sp_voronoi(rotp(v3scale(p, 0.6f / sz)), 1.0f, &f1, NULL, &id); if (id < F(4)) { float pm = sp_smoothstep(0.34f, 0.08f, f1) * v; ms->base = v3scale(ms->base, 1 - 0.45f * pm); rough = sp_mix(rough, 0.8f, pm * 0.6f); } }
    }
    ms->roughness = rough + 0.1f * F(3) * (1 - v); rough_floor(ms);
}

static const SpParamDef P_BLAST[] = {
    /*0*/ {"color", {-1, -1, -1, 0}, 3, "surface colour; negative = keep (sandblasting is usually applied over a metal colour)"},
    /*1*/ {"roughness", {0.55f, 0, 0, 0}, 1, "matte level (glass bead 0.45, aluminium oxide grit 0.65)"},
    /*2*/ {"size", {0.00016f, 0, 0, 0}, 1, "dimple size in metres"},
    /*3*/ {"depth", {0.5f, 0, 0, 0}, 1, "dimple relief strength"},
    /*4*/ {"sparkle", {0.2f, 0, 0, 0}, 1, "per-dimple brightness variation (fresh blast glitter)"},
    /*5*/ {"metallic", {-1, 0, 0, 0}, 1, "metalness set by the layer (negative = keep)"},
};
EV(ev_blast) {
    v3 p = hit->Po; float sz = possz(F(2), 0.00016f), v = vis(hit, sz);
    ms->base = keepc(C(0), ms->base); ms->metallic = keepf(F(5), ms->metallic);
    float rough = keepf(F(1), ms->roughness) * (1 + 0.15f * fbmr(v3scale(p, 1 / 0.01f), 2));
    if (v > 0) {
        HP h = mkhp(1 / sz, sz * 0.28f, 2, V3(3, 1, 4), 0, 0);
        ms->N = bump(sc, hit, ms->N, h_fbm, &h, sz, F(3) * v);
        ms->base = v3scale(ms->base, 1 + 0.5f * F(4) * v * fbmr(v3scale(p, 1.7f / sz), 2));
    }
    ms->roughness = rough + 0.08f * F(3) * (1 - v); rough_floor(ms);
}

static const SpParamDef P_GALV[] = {
    /*0*/ {"color", {0.66f, 0.69f, 0.72f, 0}, 3, "zinc colour"},
    /*1*/ {"roughness", {0.3f, 0, 0, 0}, 1, "mean roughness"},
    /*2*/ {"size", {0.009f, 0, 0, 0}, 1, "spangle (zinc crystal) size in metres; 0.002 = minimised spangle"},
    /*3*/ {"contrast", {0.4f, 0, 0, 0}, 1, "brightness / gloss contrast between spangles"},
    /*4*/ {"dull", {0.2f, 0, 0, 0}, 1, "white-rust dulling: 0 = fresh bright, 1 = weathered matte grey"},
};
EV(ev_galv) {
    v3 p = hit->Po; float sz = possz(F(2), 0.009f), f1, f2, id;
    v3 q = sp_warp(v3scale(p, 1 / sz), 0.25f, 1.3f);
    sp_voronoi(q, 1.0f, &f1, &f2, &id);
    v3 r = idrand(id); float c = F(3), edge = sp_smoothstep(0.0f, 0.06f, f2 - f1);
    /* feathery crystal: brightness drifts linearly across each spangle */
    float fe = sinf(v3dot(q, V3(r.x - 0.5f, r.y - 0.5f, r.z - 0.5f)) * 9.0f) * 0.5f;
    v3 col = v3scale(keepc(C(0), ms->base), 1 + c * ((r.x - 0.5f) * 0.8f + 0.25f * fe));
    float rough = keepf(F(1), ms->roughness) * (1 + c * ((r.y - 0.5f) * 1.2f + 0.3f * fe));
    col = v3scale(col, 0.88f + 0.12f * edge);
    float d = sat(F(4)) * (0.6f + 0.8f * fbm01(v3scale(p, 1 / 0.03f), 3));
    col = v3lerp(col, V3(0.5f, 0.52f, 0.53f), sat(d) * 0.7f); rough = sp_mix(rough, 0.7f, sat(d) * 0.7f);
    ms->base = col; ms->metallic = 1 - 0.5f * sat(d); ms->roughness = rough;
    v3 dir = v3norm(V3(r.x - 0.5f, r.y - 0.5f, r.z - 0.5f + 1e-3f)); set_aniso(sc, hit, ms, dir, 0.4f * c);
    if (hit->depth == 0) { v3 t = sp_obj_dir_to_world(sc, hit, dir); t = v3sub(t, v3scale(ms->N, v3dot(t, ms->N))); ms->N = v3norm(v3madd(ms->N, t, 0.03f * c)); }
    rough_floor(ms);
}

static const SpParamDef P_PAINT[] = {
    /*0*/ {"color", {-1, -1, -1, 0}, 3, "paint colour; negative = keep the material base colour"},
    /*1*/ {"roughness", {0.3f, 0, 0, 0}, 1, "0.08 gloss enamel, 0.3 satin, 0.6 matte / flat military paint"},
    /*2*/ {"orange_peel", {0.3f, 0, 0, 0}, 1, "strength of the sprayed orange-peel waviness"},
    /*3*/ {"peel_size", {0.0016f, 0, 0, 0}, 1, "orange-peel cell size in metres"},
    /*4*/ {"flakes", {0, 0, 0, 0}, 1, "metallic flake amount 0..1 (car paint: 0.4-0.8)"},
    /*5*/ {"flake_size", {0.00006f, 0, 0, 0}, 1, "flake size in metres (resolved as glints only in extreme close-ups, otherwise as a metallic sheen)"},
    /*6*/ {"flake_color", {-1, -1, -1, 0}, 3, "flake reflection colour; negative = brightened paint colour"},
    /*7*/ {"clearcoat", {0, 0, 0, 0}, 1, "clear lacquer layer 0..1 (car paint: 1)"},
    /*8*/ {"clearcoat_roughness", {0.03f, 0, 0, 0}, 1, "gloss of the lacquer"},
    /*9*/ {"grain", {0.2f, 0, 0, 0}, 1, "fine pigment/matting-agent grain visible on matte paints in close-up"},
    /*10*/ {"variation", {0.1f, 0, 0, 0}, 1, "large-scale colour and gloss unevenness (film thickness, handling)"},
};
EV(ev_painted) {
    v3 p = hit->Po, col = keepc(C(0), ms->base); float rough = keepf(F(1), ms->roughness);
    float n = fbmr(v3scale(p, 1 / 0.03f), 3);
    col = v3scale(col, 1 + 0.5f * F(10) * n); rough *= 1 + 0.8f * F(10) * fbmr(v3add(v3scale(p, 1 / 0.011f), V3(5, 2, 8)), 3);
    float fl = sat(F(4)), metal = 0;
    if (fl > 0) {
        float fs = possz(F(5), 0.00006f), v = vis(hit, fs), f1, id;
        v3 fc = C(6).x < 0 ? v3min(v3add(v3scale(col, 2.2f), V3(0.03f, 0.03f, 0.03f)), V3(1, 1, 1)) : C(6);
        metal = 0.85f * fl; col = v3lerp(col, fc, 0.6f * fl);
        if (v > 0) {
            sp_voronoi(rotp(v3scale(p, 1 / fs)), 1.0f, &f1, NULL, &id); v3 r = idrand(id);
            if (hit->depth == 0) { v3 t, b; sp_onb(ms->N, &t, &b); ms->N = v3norm(v3add(ms->N, v3add(v3scale(t, (r.x - 0.5f) * 0.5f * fl * v), v3scale(b, (r.y - 0.5f) * 0.5f * fl * v)))); }
            col = v3scale(col, 1 + 0.5f * (r.z - 0.5f) * v * fl);
        }
        rough = sp_mix(rough, fmaxf(rough, 0.32f), fl * (1 - 0.6f * v));
    }
    float ps = possz(F(3), 0.0016f), vp = vis(hit, ps);
    if (F(2) > 0 && vp > 0) { HP h = mkhp(1 / ps, ps * 0.035f, 2, V3(1, 5, 2), 0, 0); ms->N = bump(sc, hit, ms->N, h_fbm, &h, ps, F(2) * vp); }
    float gs = 0.00009f, vg = vis(hit, gs);
    if (F(9) > 0 && vg > 0 && rough > 0.2f) { HP h = mkhp(1 / gs, gs * 0.2f, 2, V3(8, 1, 3), 0, 0); ms->N = bump(sc, hit, ms->N, h_fbm, &h, gs, F(9) * vg * sat((rough - 0.2f) * 3)); }
    ms->base = col; ms->metallic = metal; ms->roughness = rough; ms->specular = 1; ms->ior = 1.5f;
    if (F(7) > 0) { ms->clearcoat = sat(F(7)); ms->clearcoat_roughness = F(8); }
    rough_floor(ms);
}

static const SpParamDef P_POWDER[] = {
    /*0*/ {"color", {-1, -1, -1, 0}, 3, "coating colour; negative = keep the material base colour"},
    /*1*/ {"roughness", {0.45f, 0, 0, 0}, 1, "0.25 gloss powder, 0.45 satin, 0.65 matte"},
    /*2*/ {"texture", {0.6f, 0, 0, 0}, 1, "relief strength"},
    /*3*/ {"size", {0.0011f, 0, 0, 0}, 1, "texture cell size in metres"},
    /*4*/ {"style", {0, 0, 0, 0}, 1, "0 = smooth orange peel, 1 = fine sand texture, 2 = wrinkle (crackle) finish"},
};
EV(ev_powder) {
    v3 p = hit->Po; float sz = possz(F(3), 0.0011f); int st = (int)(F(4) + 0.5f);
    if (st == 1) sz *= 0.35f;
    float v = vis(hit, sz), rough = keepf(F(1), ms->roughness);
    ms->base = keepc(C(0), ms->base); ms->metallic = 0; ms->specular = 1; ms->ior = 1.52f;
    if (v > 0 && F(2) > 0) {
        HP h = mkhp(1 / sz, sz * (st == 2 ? 0.16f : st == 1 ? 0.3f : 0.07f), st == 1 ? 3 : 2, V3(2, 7, 1), 0, 0);
        ms->N = bump(sc, hit, ms->N, st == 2 ? h_ridge : h_fbm, &h, sz, F(2) * v);
        if (st == 2) { float r = h_ridge(p, &h) / h.amp; ms->base = v3scale(ms->base, 0.8f + 0.25f * r * v); rough *= 1.15f - 0.3f * r * v; }
    }
    rough *= 1 + 0.12f * fbmr(v3scale(p, 1 / 0.02f), 2);
    ms->roughness = rough + (st ? 0.1f : 0.02f) * F(2) * (1 - v); rough_floor(ms);
}

static const SpParamDef P_ENAMEL[] = {
    /*0*/ {"color", {0.86f, 0.86f, 0.82f, 0}, 3, "fill paint colour (white default; red [0.6,0.03,0.02], yellow [0.85,0.6,0.05], black [0.02,0.02,0.02])"},
    /*1*/ {"roughness", {0.35f, 0, 0, 0}, 1, "gloss of the dried paint"},
    /*2*/ {"unevenness", {0.3f, 0, 0, 0}, 1, "thin / thick coverage variation (hand-filled look)"},
    /*3*/ {"dirt", {0.15f, 0, 0, 0}, 1, "grey grime worked into the paint"},
    /*4*/ {"wear", {0, 0, 0, 0}, 1, "0..1 paint missing in patches, showing the incoming material underneath"},
    /*5*/ {"size", {0.0012f, 0, 0, 0}, 1, "scale of the variation in metres"},
    /*6*/ {"glow", {0, 0, 0, 0}, 1, "self-illumination in the fill colour (luminous paint), radiance multiplier"},
};
EV(ev_enamel) {
    v3 p = hit->Po, col = keepc(C(0), ms->base); float sz = possz(F(5), 0.0012f);
    float n = fbmr(v3scale(p, 1 / sz), octs(hit, sz, 3)), n2 = fbm01(v3add(v3scale(p, 0.4f / sz), V3(3, 9, 1)), 3);
    float keep = F(4) > 0 ? sp_smoothstep(F(4) - 0.15f, F(4) + 0.15f, n2 + 0.3f * n) : 1;
    v3 c2 = v3scale(col, 1 + 0.35f * F(2) * n);
    c2 = v3lerp(c2, v3scale(c2, 0.45f), sat(F(3) * (0.4f + 1.2f * n2)));
    ms->base = v3lerp(ms->base, c2, keep); ms->metallic *= 1 - keep; ms->specular = sp_mix(ms->specular, 1, keep);
    ms->roughness = sp_mix(ms->roughness, keepf(F(1), ms->roughness) * (1 + 0.4f * F(2) * n), keep);
    ms->clearcoat *= 1 - keep; ms->anisotropy *= 1 - keep; ms->thin_film *= 1 - keep;
    if (F(6) > 0) ms->emission = v3add(ms->emission, v3scale(col, F(6) * keep));
    rough_floor(ms);
}

static const SpParamDef P_PLASTIC[] = {
    /*0*/ {"color", {-1, -1, -1, 0}, 3, "polymer colour; negative = keep the material base colour"},
    /*1*/ {"roughness", {0.42f, 0, 0, 0}, 1, "0.1 polished-tool gloss, 0.42 satin, 0.6 matte"},
    /*2*/ {"texture", {0.4f, 0, 0, 0}, 1, "spark-erosion (EDM / VDI) mould texture depth 0..1: 0 = smooth tool, 0.4 = VDI 24 fine, 1 = VDI 36 coarse"},
    /*3*/ {"grain_size", {0.00013f, 0, 0, 0}, 1, "texture grain size in metres (scaled up with `texture`)"},
    /*4*/ {"gloss_var", {0.2f, 0, 0, 0}, 1, "slow gloss variation (flow marks, handling polish)"},
    /*5*/ {"speckle", {0, 0, 0, 0}, 1, "pigment speckle for recycled / filled resins"},
};
EV(ev_plastic) {
    v3 p = hit->Po; float tx = sat(F(2)), gs = possz(F(3), 0.00013f) * (0.6f + 1.4f * tx), v = vis(hit, gs);
    ms->base = keepc(C(0), ms->base); ms->metallic = 0; ms->specular = 1; ms->ior = 1.5f; ms->anisotropy = 0;
    float rough = keepf(F(1), ms->roughness);
    float g = fbmr(v3scale(p, 1 / 0.018f), 3);
    rough *= 1 - 0.9f * F(4) * sp_smoothstep(0.05f, 0.5f, g) * 0.5f + 0.25f * F(4) * g;
    if (tx > 0) {
        if (v > 0) { HP h = mkhp(1 / gs, gs * 0.3f, 2, V3(6, 2, 9), 0, 0); ms->N = bump(sc, hit, ms->N, h_fbm, &h, gs, tx * v * 1.2f); }
        rough += 0.14f * tx * (1 - v);
    }
    if (F(5) > 0) { float ss = 0.0003f, vs = vis(hit, ss); if (vs > 0) { float f1, id; sp_voronoi(rotp(v3scale(p, 1 / ss)), 1.0f, &f1, NULL, &id); if (id < 0.12f) ms->base = v3lerp(ms->base, v3scale(v3add(ms->base, V3(0.25f, 0.25f, 0.25f)), idrand(id).x * 1.4f), F(5) * vs * sp_smoothstep(0.3f, 0.1f, f1)); } }
    ms->roughness = rough; rough_floor(ms);
}

static const SpParamDef P_FIBER[] = {
    /*0*/ {"color", {0.03f, 0.03f, 0.032f, 0}, 3, "resin colour (black default; OD green [0.09,0.1,0.06]; FDE [0.42,0.33,0.21])"},
    /*1*/ {"roughness", {0.52f, 0, 0, 0}, 1, "base roughness of the moulded surface"},
    /*2*/ {"flecks", {0.4f, 0, 0, 0}, 1, "visibility of glass-fibre flecks at the surface"},
    /*3*/ {"fleck_length", {0.0007f, 0, 0, 0}, 1, "fibre fleck length in metres"},
    /*4*/ {"fleck_color", {0.33f, 0.33f, 0.31f, 0}, 3, "colour of the exposed fibres (pale grey)"},
    /*5*/ {"texture", {0.45f, 0, 0, 0}, 1, "mould texture depth"},
    /*6*/ {"flow", {0.25f, 0, 0, 0}, 1, "swirly resin-rich / fibre-rich flow marks (gloss + tone)"},
};
EV(ev_fiber) {
    v3 p = hit->Po, col = keepc(C(0), ms->base); float rough = keepf(F(1), ms->roughness);
    v3 w = sp_warp(p, 0.006f, 1 / 0.02f); float fl = fbmr(v3scale(V3(w.x, w.y * 0.35f, w.z), 1 / 0.006f), 3);
    col = v3scale(col, 1 + 0.7f * F(6) * fl); rough *= 1 - 0.45f * F(6) * fl;
    ms->metallic = 0; ms->specular = 1; ms->ior = 1.53f; ms->anisotropy = 0;
    float L = possz(F(3), 0.0007f);
    if (F(2) > 0 && hit->depth <= 1) {
        float wd = 0.000018f, a = scratch_field(p, obj_normal(sc, hit), L * 1.6f, wd, sat(0.25f + 0.6f * F(2)), V3(1, 0, 0), 0, 2, 9, hit->footprint * 0.7f, NULL);
        a = sat(a * 1.6f) * sat(F(2) * 1.5f);
        col = v3lerp(col, C(4), a * 0.75f); rough = sp_mix(rough, 0.3f, a * 0.6f);
    }
    float gs = 0.0002f, v = vis(hit, gs);
    if (F(5) > 0) {
        if (v > 0) { HP h = mkhp(1 / gs, gs * 0.28f, 2, V3(1, 1, 7), 0, 0); ms->N = bump(sc, hit, ms->N, h_fbm, &h, gs, F(5) * v); }
        rough += 0.1f * F(5) * (1 - v);
    }
    ms->base = col; ms->roughness = rough; rough_floor(ms);
}

static const SpParamDef P_RUBBER[] = {
    /*0*/ {"color", {0.022f, 0.022f, 0.023f, 0}, 3, "rubber colour (carbon-black default)"},
    /*1*/ {"roughness", {0.72f, 0, 0, 0}, 1, "0.5 fresh moulded sheen, 0.72 typical, 0.9 aged chalky"},
    /*2*/ {"bloom", {0.25f, 0, 0, 0}, 1, "greyish wax bloom / dust haze that collects on rubber"},
    /*3*/ {"bloom_color", {0.3f, 0.29f, 0.27f, 0}, 3, "colour of the bloom"},
    /*4*/ {"texture", {0.35f, 0, 0, 0}, 1, "fine moulded micro-texture depth"},
    /*5*/ {"size", {0.00025f, 0, 0, 0}, 1, "texture grain size in metres"},
    /*6*/ {"specular", {0.6f, 0, 0, 0}, 1, "specular level (rubber is a weak reflector)"},
};
EV(ev_rubber) {
    v3 p = hit->Po, col = keepc(C(0), ms->base); float rough = keepf(F(1), ms->roughness), sz = possz(F(5), 0.00025f), v = vis(hit, sz);
    float n = fbm01(v3scale(sp_warp(p, 0.004f, 60.0f), 1 / 0.014f), 4), up = sat(0.5f + 0.5f * ms->N.z);
    float b = sat(F(2) * (0.25f + 0.9f * sp_smoothstep(0.35f, 0.8f, n)) * (0.6f + 0.6f * up));
    col = v3lerp(col, C(3), b * 0.55f); rough = sp_mix(rough, 0.9f, b * 0.7f);
    ms->metallic = 0; ms->specular = F(6) * (1 - 0.5f * b); ms->ior = 1.5f; ms->anisotropy = 0; ms->clearcoat = 0;
    if (F(4) > 0) {
        if (v > 0) { HP h = mkhp(1 / sz, sz * 0.25f, 2, V3(4, 4, 2), 0, 0); ms->N = bump(sc, hit, ms->N, h_fbm, &h, sz, F(4) * v); }
        rough += 0.06f * F(4) * (1 - v);
    }
    ms->base = col; ms->roughness = rough; rough_floor(ms);
}

static const SpParamDef P_CARBON[] = {
    /*0*/ {"color", {0.02f, 0.02f, 0.022f, 0}, 3, "resin / gap colour"},
    /*1*/ {"fiber_color", {0.14f, 0.14f, 0.15f, 0}, 3, "reflection colour of the graphite fibres"},
    /*2*/ {"tow", {0.002f, 0, 0, 0}, 1, "tow (fibre bundle) width in metres; a 3K 2x2 twill is about 0.002"},
    /*3*/ {"roughness", {0.4f, 0, 0, 0}, 1, "roughness of the fibre layer under the resin"},
    /*4*/ {"relief", {0.6f, 0, 0, 0}, 1, "over/under bulge of the weave (drives the classic alternating highlights)"},
    /*5*/ {"clearcoat", {1, 0, 0, 0}, 1, "glossy resin / lacquer coat 0..1 (0 = dry matte carbon)"},
    /*6*/ {"clearcoat_roughness", {0.03f, 0, 0, 0}, 1, "gloss of the coat"},
    /*7*/ {"rotation", {0, 0, 0, 0}, 1, "weave rotation in degrees within the projection plane (45 = bias cut)"},
    /*8*/ {"anisotropy", {0.5f, 0, 0, 0}, 1, "highlight stretch across the fibre direction"},
};
EV(ev_carbon) {
    v3 p = hit->Po, nobj = obj_normal(sc, hit), an = V3(fabsf(nobj.x), fabsf(nobj.y), fabsf(nobj.z));
    v3 ea, eb;   /* projection plane axes: dominant-axis triplanar */
    if (an.x >= an.y && an.x >= an.z) { ea = V3(0, 1, 0); eb = V3(0, 0, 1); } else if (an.y >= an.z) { ea = V3(1, 0, 0); eb = V3(0, 0, 1); } else { ea = V3(1, 0, 0); eb = V3(0, 1, 0); }
    float rot = F(7) * SP_PI / 180, cr = cosf(rot), sr = sinf(rot);
    v3 eu = v3add(v3scale(ea, cr), v3scale(eb, sr)), ev = v3sub(v3scale(eb, cr), v3scale(ea, sr));
    float tw = possz(F(2), 0.002f), u = v3dot(p, eu) / tw, w = v3dot(p, ev) / tw;
    int i = (int)floorf(u), j = (int)floorf(w); int k = ((i + j) % 4 + 4) % 4;
    int warp = k < 2;                       /* warp tow (running along v) is on top in this cell */
    float t, s; v3 fd, cd;                 /* t: -1..1 along the float, s: -0.5..0.5 across the tow */
    if (warp) { float m = fmodf(w + (float)i, 4.0f); if (m < 0) m += 4; t = m - 1.0f; if (t > 1) t -= 4; s = u - i - 0.5f; fd = ev; cd = eu; }
    else { float m = fmodf(u + (float)j, 4.0f); if (m < 0) m += 4; t = m - 3.0f; s = w - j - 0.5f; fd = eu; cd = ev; }
    t = sp_clamp(t, -1, 1);
    float v = vis(hit, tw), rel = F(4);
    float gap = sp_smoothstep(0.5f, 0.42f, fabsf(s)) * sp_smoothstep(1.0f, 0.9f, fabsf(t));
    float strand = lines1((warp ? u : w) * 14.0f, warp ? 5 : 6) - 0.5f;
    v3 fc = v3scale(C(1), 1 + 0.5f * strand * vis(hit, tw / 14));
    ms->base = v3lerp(C(0), fc, sp_mix(0.8f, gap, v)); ms->metallic = 0.85f; ms->roughness = keepf(F(3), ms->roughness) * (1 + 0.25f * strand * v);
    if (hit->depth <= 1) {
        float sa = -sinf(t * SP_PI * 0.5f) * 0.38f * rel * v, sb = -s * 0.9f * rel * v;   /* slopes along / across the fibre */
        v3 fw = sp_obj_dir_to_world(sc, hit, fd), cw = sp_obj_dir_to_world(sc, hit, cd);
        fw = v3sub(fw, v3scale(ms->N, v3dot(fw, ms->N))); cw = v3sub(cw, v3scale(ms->N, v3dot(cw, ms->N)));
        v3 Nf = v3norm(v3sub(ms->N, v3add(v3scale(fw, sa), v3scale(cw, sb))));
        /* the clearcoat is flat: keep most of the weave tilt in the base only when there is no coat model for it */
        ms->N = v3norm(v3lerp(Nf, ms->N, 0.0f));
    }
    set_aniso(sc, hit, ms, fd, F(8)); ms->specular = 1;
    ms->clearcoat = sat(F(5)); ms->clearcoat_roughness = F(6); rough_floor(ms);
}

static const SpParamDef P_KNURL[] = {
    /*0*/ {"pitch", {0.001f, 0, 0, 0}, 1, "knurl pitch (tooth spacing) in metres"},
    /*1*/ {"depth", {0.6f, 0, 0, 0}, 1, "relief strength 0..1"},
    /*2*/ {"axis", {1, 0, 0, 0}, 3, "object-space axis of the knurled cylinder"},
    /*3*/ {"center", {0, 0, 0, 0}, 3, "a point on that axis (object space, metres)"},
    /*4*/ {"angle", {30, 0, 0, 0}, 1, "helix angle of the two tooth families in degrees (0 = straight knurl, 30 = diamond)"},
    /*5*/ {"shade", {0.35f, 0, 0, 0}, 1, "darkening of the valleys (ambient occlusion / dirt)"},
    /*6*/ {"flat_tops", {0.2f, 0, 0, 0}, 1, "0 = sharp pyramids, 0.5 = worn flat-topped diamonds"},
};
static float h_knurl(v3 p, void *ud) {
    const HP *h = ud; v3 q = v3sub(p, h->org);
    float z = v3dot(q, h->az), x = v3dot(q, h->ax), y = v3dot(q, h->ay), R = sqrtf(x * x + y * y);
    float n = floorf(2 * SP_PI * fmaxf(R, 1e-5f) * h->inv + 0.5f); if (n < 3) n = 3;
    float ua = atan2f(y, x) / (2 * SP_PI) * n, uz = z * h->inv * h->a;
    float hh = h->a > 0.01f ? fminf(tri01(ua + uz), tri01(ua - uz)) : tri01(ua);
    return fminf(hh, 1 - h->b) * h->amp;
}
EV(ev_knurl) {
    float pitch = possz(F(0), 0.001f), v = vis(hit, pitch * 0.5f);
    HP h; memset(&h, 0, sizeof h); h.az = axis_or(C(2), V3(1, 0, 0)); sp_onb(h.az, &h.ax, &h.ay); h.org = C(3);
    h.inv = 1 / pitch; h.a = tanf(sp_clamp(F(4), 0, 80) * SP_PI / 180); h.b = sp_clamp(F(6), 0, 0.9f); h.amp = pitch * 0.5f;
    float hv = h_knurl(hit->Po, &h) / (h.amp * (1 - h.b) + 1e-12f);
    if (v > 0) {
        if (hit->depth == 0) ms->N = sp_bump(sc, hit, ms->N, h_knurl, &h, fmaxf(pitch * 0.02f, hit->footprint * 0.35f), F(1) * v * 1.2f);
        ms->base = v3scale(ms->base, 1 - F(5) * v * (1 - hv) * 0.8f);
    }
    ms->roughness = sp_clamp(ms->roughness + 0.25f * F(1) * (1 - v), 0, 1); ms->base = v3scale(ms->base, 1 - 0.3f * F(5) * (1 - v));
}

static const SpParamDef P_CHECK2[] = {
    /*0*/ {"pitch", {0.0013f, 0, 0, 0}, 1, "line spacing in metres (20 lines/inch = 0.00127, 30 lpi = 0.00085)"},
    /*1*/ {"depth", {0.6f, 0, 0, 0}, 1, "relief strength 0..1"},
    /*2*/ {"normal", {0, 1, 0, 0}, 3, "object-space normal of the checkered panel (pattern is projected along it); [0,0,0] = automatic dominant axis"},
    /*3*/ {"direction", {0, 0, 1, 0}, 3, "object-space long axis of the diamonds"},
    /*4*/ {"angle", {30, 0, 0, 0}, 1, "half angle between the two line families in degrees (30 = classic 2:1 diamonds, 45 = square)"},
    /*5*/ {"shade", {0.35f, 0, 0, 0}, 1, "darkening of the grooves"},
    /*6*/ {"flat_tops", {0.15f, 0, 0, 0}, 1, "0 = pointed diamonds, 0.5 = flat-topped / worn"},
};
static float h_checker(v3 p, void *ud) {
    const HP *h = ud; float x = v3dot(p, h->ax), y = v3dot(p, h->ay);
    float a = (x * h->a + y * h->b) * h->inv, b = (x * h->a - y * h->b) * h->inv;
    return fminf(fminf(tri01(a), tri01(b)), 1 - h->c) * h->amp;
}
EV(ev_checkering) {
    float pitch = possz(F(0), 0.0013f), v = vis(hit, pitch * 0.5f);
    v3 n = C(2);
    if (v3len(n) < 1e-6f) { v3 o = obj_normal(sc, hit); n = fabsf(o.x) > fabsf(o.y) && fabsf(o.x) > fabsf(o.z) ? V3(1, 0, 0) : fabsf(o.y) > fabsf(o.z) ? V3(0, 1, 0) : V3(0, 0, 1); }
    n = v3norm(n);
    HP h; memset(&h, 0, sizeof h);
    v3 d = axis_or(C(3), V3(0, 0, 1)); d = v3sub(d, v3scale(n, v3dot(d, n)));
    if (v3len(d) < 1e-3f) sp_onb(n, &d, &h.ay);
    h.ay = v3norm(d); h.ax = v3cross(h.ay, n);
    float ang = sp_clamp(F(4), 5, 85) * SP_PI / 180; h.a = cosf(ang); h.b = sinf(ang); h.inv = 1 / pitch; h.c = sp_clamp(F(6), 0, 0.9f); h.amp = pitch * 0.5f;
    float hv = h_checker(hit->Po, &h) / (h.amp * (1 - h.c) + 1e-12f);
    if (v > 0) {
        if (hit->depth == 0) ms->N = sp_bump(sc, hit, ms->N, h_checker, &h, fmaxf(pitch * 0.02f, hit->footprint * 0.35f), F(1) * v * 1.3f);
        ms->base = v3scale(ms->base, 1 - F(5) * v * (1 - hv) * 0.8f);
    }
    ms->roughness = sp_clamp(ms->roughness + 0.25f * F(1) * (1 - v), 0, 1); ms->base = v3scale(ms->base, 1 - 0.3f * F(5) * (1 - v));
}

static const SpParamDef P_STAMP[] = {
    /*0*/ {"color", {-1, -1, -1, 0}, 3, "steel colour; negative = keep the material base colour"},
    /*1*/ {"roughness", {0.4f, 0, 0, 0}, 1, "mean roughness of the rolled sheet"},
    /*2*/ {"roll_dir", {1, 0, 0, 0}, 3, "object-space rolling direction of the sheet (fine grain runs along it)"},
    /*3*/ {"roll_lines", {0.35f, 0, 0, 0}, 1, "visibility of the cold-rolling grain"},
    /*4*/ {"waviness", {0.4f, 0, 0, 0}, 1, "gentle oil-canning / press distortion of large flats (breaks up perfect reflections)"},
    /*5*/ {"wave_size", {0.025f, 0, 0, 0}, 1, "size of the waviness in metres"},
    /*6*/ {"scale", {0.2f, 0, 0, 0}, 1, "blue-grey mill-scale / temper tone patches"},
    /*7*/ {"metallic", {1, 0, 0, 0}, 1, "metalness set by the layer (negative = keep)"},
};
EV(ev_stamped) {
    v3 p = hit->Po, d = axis_or(C(2), V3(1, 0, 0)), nobj = obj_normal(sc, hit);
    ms->base = keepc(C(0), ms->base); ms->metallic = keepf(F(7), ms->metallic);
    float rough = keepf(F(1), ms->roughness), ws = possz(F(5), 0.025f);
    float sc1 = fbm01(v3scale(p, 1 / 0.02f), 3);
    ms->base = v3lerp(ms->base, v3mul(ms->base, V3(0.55f, 0.62f, 0.75f)), sat(F(6) * 2 * sp_smoothstep(0.4f, 0.8f, sc1)));
    rough *= 1 + 0.3f * F(6) * (sc1 - 0.5f);
    v3 a1 = v3cross(d, nobj);
    if (v3len(a1) > 0.1f) {
        a1 = v3norm(a1); float lw = 0.0002f, v = vis(hit, lw * 2);
        if (v > 0) { float ln = sp_noise3(V3(v3dot(p, a1) / lw, v3dot(p, d) / 0.02f, v3dot(p, nobj) / 0.002f)); rough *= 1 + 0.6f * F(3) * v * ln; ms->base = v3scale(ms->base, 1 + 0.12f * F(3) * v * ln); }
    }
    set_aniso(sc, hit, ms, d, 0.35f * F(3));
    if (F(4) > 0) { HP h = mkhp(1 / ws, ws * 0.012f, 2, V3(7, 7, 7), 0, 0); ms->N = bump(sc, hit, ms->N, h_fbm, &h, ws, F(4)); }
    ms->roughness = rough; rough_floor(ms);
}

/* ================================================= WEAR / AGEING ================================================= */

static inline void to_coating_off(MatSample *ms, float m) { ms->clearcoat *= 1 - m; ms->sheen *= 1 - m; ms->thin_film *= 1 - m; }

static const SpParamDef P_EDGE[] = {
    /*0*/ {"amount", {0.5f, 0, 0, 0}, 1, "0..1 how much of the edges is worn through (0.2 light use, 0.5 service wear, 0.9 heavily worn)"},
    /*1*/ {"radius", {0.0008f, 0, 0, 0}, 1, "distance from an edge that wear can reach, metres"},
    /*2*/ {"color", {0.5f, 0.5f, 0.51f, 0}, 3, "revealed colour: bare steel default; brass [0.85,0.65,0.3]; primer; negative = just brighten/polish the coating"},
    /*3*/ {"roughness", {0.3f, 0, 0, 0}, 1, "roughness of the revealed material (burnished bare metal ~0.3)"},
    /*4*/ {"metallic", {1, 0, 0, 0}, 1, "metalness of the revealed material"},
    /*5*/ {"noise_scale", {0.0012f, 0, 0, 0}, 1, "size of the breakup pattern in metres"},
    /*6*/ {"contrast", {0.6f, 0, 0, 0}, 1, "0 = soft graded rub-through, 1 = hard chipped boundary"},
    /*7*/ {"burnish", {0.5f, 0, 0, 0}, 1, "soft halo around the wear where the coating is thinned and polished smoother"},
    /*8*/ {"scuff", {0.1f, 0, 0, 0}, 1, "extra rub patches on flat areas away from edges (holster / handling wear)"},
    /*9*/ {"scuff_size", {0.012f, 0, 0, 0}, 1, "size of those patches in metres"},
    /*10*/ {"protect_cavities", {1, 0, 0, 0}, 1, "0..1 keep the finish intact in recesses next to an edge (groove bottoms, inside corners), where nothing rubs"},
};
EV(ev_edge_wear) {
    if (hit->depth > 1) return;
    v3 p = hit->Po; float amt = sat(F(0)), ns = possz(F(5), 0.0012f);
    float e = sp_probe_edge(sc, hit, possz(F(1), 0.0008f), rng);
    float sf = 0;
    if (F(8) > 0) { float ss = possz(F(9), 0.012f); sf = sp_smoothstep(0.62f, 0.9f, fbm01(v3add(v3scale(p, 1 / ss), V3(13, 5, 2)), 3) + 0.25f * F(8)) * sat(F(8) * 2) * 0.75f; }
    if (e <= 0 && sf <= 0) return;
    if (e > 0.05f && F(10) > 0) e *= 1 - sat(F(10)) * sp_smoothstep(0.15f, 0.55f, sp_probe_cavity(sc, hit, possz(F(1), 0.0008f) * 1.5f, rng));   /* grooves stay coated */
    float n = 0.6f * fbm01(v3scale(p, 1 / ns), octs(hit, ns, 3)) + 0.4f * fbm01(v3add(v3scale(p, 4.3f / ns), V3(3, 8, 1)), octs(hit, ns / 4.3f, 2));
    float drive = fmaxf(e, sf);
    float val = drive * (0.25f + 1.15f * amt) + (n - 0.5f) * 1.2f * sp_smoothstep(0.0f, 0.3f, drive);
    float w = 0.3f / (1 + 5 * sat(F(6)));
    float m = sp_smoothstep(0.55f - w, 0.55f + w, val) * sp_smoothstep(0.0f, 0.05f, amt);
    float halo = sp_smoothstep(0.1f, 0.6f, val) * sat(F(7)) * (1 - m) * sp_smoothstep(0.0f, 0.05f, amt);
    v3 c = C(2); float neg = c.x < 0;
    if (neg) { c = v3add(v3scale(ms->base, 1.8f), V3(0.02f, 0.02f, 0.02f)); }
    ms->roughness = sp_mix(ms->roughness, ms->roughness * 0.7f, halo * 0.8f);
    ms->base = v3lerp(ms->base, v3lerp(ms->base, c, 0.25f), halo * 0.6f);
    ms->base = v3lerp(ms->base, v3scale(c, 0.85f + 0.3f * n), m);
    ms->roughness = sp_mix(ms->roughness, neg ? ms->roughness * 0.6f : F(3) * (0.8f + 0.4f * n), m);
    if (!neg) { ms->metallic = sp_mix(ms->metallic, sat(F(4)), m); ms->specular = sp_mix(ms->specular, 1, m); ms->anisotropy *= 1 - m; }
    to_coating_off(ms, m); ms->height = m; rough_floor(ms);
}

static const SpParamDef P_SCR[] = {
    /*0*/ {"density", {0.4f, 0, 0, 0}, 1, "0..1 how many scratches"},
    /*1*/ {"length", {0.008f, 0, 0, 0}, 1, "typical length of the long scratches in metres"},
    /*2*/ {"width", {0.00005f, 0, 0, 0}, 1, "scratch width in metres"},
    /*3*/ {"direction", {0, 0, 0, 0}, 3, "preferred object-space direction ([0,0,0] = none): scratches line up with it by `direction_bias`"},
    /*4*/ {"direction_bias", {0.7f, 0, 0, 0}, 1, "0 = random directions, 1 = all parallel to `direction`"},
    /*5*/ {"depth", {0.5f, 0, 0, 0}, 1, "groove depth (normal perturbation)"},
    /*6*/ {"reveal", {0.3f, 0, 0, 0}, 1, "0..1 how strongly a scratch cuts through to `color` (0 = only gloss change)"},
    /*7*/ {"color", {0.55f, 0.55f, 0.56f, 0}, 3, "revealed colour (bare metal / primer / lighter plastic); negative = brightened own colour"},
    /*8*/ {"roughness", {0.3f, 0, 0, 0}, 1, "roughness inside a scratch (lower than a matte coating = shiny lines, higher than polished metal = dull lines)"},
    /*9*/ {"fine", {0.5f, 0, 0, 0}, 1, "amount of additional short hairline scratches"},
    /*10*/ {"metallic", {1, 0, 0, 0}, 1, "metalness of the revealed material (negative = keep)"},
};
EV(ev_scratches) {
    if (hit->depth > 1) return;
    v3 p = hit->Po, nobj = obj_normal(sc, hit), dir = C(3), ac = V3(0, 0, 0), ac2;
    float bias = v3len(dir) > 1e-6f ? sat(F(4)) : 0; if (bias > 0) dir = v3norm(dir);
    float L = possz(F(1), 0.008f), wd = possz(F(2), 0.00005f), dens = sat(F(0)), minw = hit->footprint * 0.6f;
    float a = scratch_field(p, nobj, L, wd, dens * 0.9f, dir, bias, 3, 1, minw, &ac);
    if (F(9) > 0) { float a2 = scratch_field(p, nobj, L * 0.27f, wd * 0.5f, sat(dens * 1.2f) * sat(F(9) * 1.5f), dir, bias * 0.7f, 2, 2, minw, &ac2) * 0.6f; if (a2 > a) { a = a2; ac = ac2; } }
    if (a <= 0) return;
    float m = sat(a * 1.5f), rv = m * sat(F(6));
    v3 c = C(7).x < 0 ? v3add(v3scale(ms->base, 1.7f), V3(0.03f, 0.03f, 0.03f)) : C(7);
    ms->base = v3lerp(ms->base, c, rv);
    if (C(7).x >= 0) ms->metallic = sp_mix(ms->metallic, keepf(F(10), ms->metallic), rv);
    ms->roughness = sp_mix(ms->roughness, F(8), m * 0.85f);
    to_coating_off(ms, rv);
    if (hit->depth == 0 && F(5) > 0 && wd > hit->footprint * 0.3f) {
        v3 aw = sp_obj_dir_to_world(sc, hit, ac); aw = v3sub(aw, v3scale(ms->N, v3dot(aw, ms->N)));
        ms->N = v3norm(v3madd(ms->N, aw, 0.6f * F(5) * a * (1 - a) * 4));
    }
    rough_floor(ms);
}

static const SpParamDef P_DUST[] = {
    /*0*/ {"amount", {0.4f, 0, 0, 0}, 1, "0..1 overall dust coverage"},
    /*1*/ {"color", {0.5f, 0.46f, 0.4f, 0}, 3, "dust colour (household grey-beige; desert [0.6,0.48,0.33])"},
    /*2*/ {"up", {0, 0, 1, 0}, 3, "world-space direction dust settles from (surfaces facing it collect most)"},
    /*3*/ {"cavity", {0.6f, 0, 0, 0}, 1, "extra dust collected in crevices and inside corners"},
    /*4*/ {"cavity_radius", {0.003f, 0, 0, 0}, 1, "crevice search radius in metres"},
    /*5*/ {"size", {0.006f, 0, 0, 0}, 1, "patchiness scale in metres"},
    /*6*/ {"roughness", {0.9f, 0, 0, 0}, 1, "roughness of dusty areas"},
    /*7*/ {"everywhere", {0.15f, 0, 0, 0}, 1, "thin film of dust on all surfaces regardless of orientation"},
};
EV(ev_dust) {
    if (hit->depth > 1) return;
    v3 p = hit->Po, up = axis_or(C(2), V3(0, 0, 1)); float amt = sat(F(0)), sz = possz(F(5), 0.006f);
    float f = sat(v3dot(ms->N, up)), n = fbm01(v3scale(p, 1 / sz), octs(hit, sz, 4)), fine = fbm01(v3scale(p, 9.0f / sz), octs(hit, sz / 9, 2));
    float m = amt * (F(7) + (1 - F(7)) * f * f) * (0.35f + 1.1f * n) * (0.75f + 0.5f * fine);
    if (F(3) > 0 && amt > 0) m += amt * F(3) * sp_smoothstep(0.15f, 0.9f, sp_probe_cavity(sc, hit, possz(F(4), 0.003f), rng)) * (0.6f + 0.6f * n);
    m = sat(m); m = m * (0.35f + 0.65f * m); if (m <= 0) return;      /* thin dust is mostly transparent */
    ms->base = v3lerp(ms->base, C(1), m * 0.8f); ms->roughness = sp_mix(ms->roughness, F(6), m);
    ms->metallic *= 1 - m * 0.9f; ms->specular = sp_mix(ms->specular, 0.5f, m); ms->transmission *= 1 - 0.7f * m;
    ms->clearcoat *= 1 - m; ms->anisotropy *= 1 - m; ms->thin_film *= 1 - m;
}

static const SpParamDef P_GRIME[] = {
    /*0*/ {"amount", {0.6f, 0, 0, 0}, 1, "0..1 strength"},
    /*1*/ {"radius", {0.0025f, 0, 0, 0}, 1, "crevice search radius in metres (how far dirt creeps out of corners)"},
    /*2*/ {"color", {0.03f, 0.026f, 0.02f, 0}, 3, "grime colour (dark brown-black oil + carbon)"},
    /*3*/ {"oily", {0.5f, 0, 0, 0}, 1, "0 = dry matte dirt, 1 = wet glossy oil/grease"},
    /*4*/ {"noise_scale", {0.003f, 0, 0, 0}, 1, "breakup size in metres"},
    /*5*/ {"contrast", {0.5f, 0, 0, 0}, 1, "0 = soft gradient, 1 = hard-edged caked dirt"},
    /*6*/ {"streaks", {0.15f, 0, 0, 0}, 1, "faint overall dirty film / wipe streaks outside the crevices"},
};
EV(ev_grime) {
    if (hit->depth > 1) return;
    v3 p = hit->Po; float amt = sat(F(0)), ns = possz(F(4), 0.003f); if (amt <= 0) return;
    float cav = sp_probe_cavity(sc, hit, possz(F(1), 0.0025f), rng);
    float n = 0.65f * fbm01(v3scale(p, 1 / ns), octs(hit, ns, 3)) + 0.35f * fbm01(v3add(v3scale(p, 3.7f / ns), V3(1, 6, 4)), octs(hit, ns / 3.7f, 2));
    float w = 0.35f / (1 + 4 * sat(F(5)));
    float val = cav * (0.5f + amt) + (n - 0.5f) * 0.5f * sp_smoothstep(0.0f, 0.25f, cav);
    float m = sp_smoothstep(0.5f - w, 0.5f + w, val) * sat(amt * 1.5f);
    m = fmaxf(m, sat(F(6) * amt * sp_smoothstep(0.35f, 0.9f, fbm01(v3add(v3scale(p, 0.3f / ns), V3(9, 9, 2)), 3) + 0.2f * n)) * 0.5f);
    if (m <= 0) return;
    float oily = sat(F(3));
    ms->base = v3lerp(ms->base, C(2), m * 0.92f); ms->metallic *= 1 - 0.8f * m;
    ms->roughness = sp_mix(ms->roughness, sp_mix(0.85f, 0.22f, oily), m * 0.9f); ms->specular = sp_mix(ms->specular, 1, m);
    ms->anisotropy *= 1 - m; ms->thin_film *= 1 - m; ms->clearcoat *= 1 - m * (1 - oily);
}

static const SpParamDef P_FINGER[] = {
    /*0*/ {"amount", {0.4f, 0, 0, 0}, 1, "0..1 how many prints / how greasy"},
    /*1*/ {"size", {0.016f, 0, 0, 0}, 1, "size of one print in metres"},
    /*2*/ {"roughness", {0.32f, 0, 0, 0}, 1, "roughness of the skin-oil smudge (higher than the glossy surface under it)"},
    /*3*/ {"ridges", {0.6f, 0, 0, 0}, 1, "visibility of the papillary ridge lines in close-up"},
    /*4*/ {"ridge_pitch", {0.00045f, 0, 0, 0}, 1, "ridge spacing in metres"},
    /*5*/ {"smear", {0.3f, 0, 0, 0}, 1, "large wiped smears between the prints"},
};
EV(ev_fingerprints) {
    if (hit->depth > 1) return;
    v3 p = hit->Po; float amt = sat(F(0)), sz = possz(F(1), 0.016f); if (amt <= 0) return;
    float f1, id; v3 q = sp_warp(v3scale(p, 1 / (sz * 1.5f)), 0.2f, 1.7f);
    sp_voronoi(q, 0.9f, &f1, NULL, &id);
    float m = 0;
    if (id < 0.25f + 0.6f * amt) {
        m = sp_smoothstep(0.36f, 0.22f, f1) * (0.5f + 0.5f * idrand(id).x);
        float rp = possz(F(4), 0.00045f), v = vis(hit, rp * 0.6f);
        if (v > 0 && F(3) > 0 && m > 0) {
            float wob = fbmr(v3scale(p, 1 / (sz * 0.25f)), 2) * 2.5f;
            float rd = 0.5f + 0.5f * sinf(2 * SP_PI * (f1 * sz * 1.5f / rp + wob + idrand(id).y * 3));
            m *= sp_mix(1, sp_smoothstep(0.25f, 0.75f, rd), sat(F(3)) * v);
        }
        m *= 0.6f + 0.4f * fbm01(v3scale(p, 1 / (sz * 0.12f)), 2);
    }
    if (F(5) > 0) { v3 s = v3scale(p, 1 / (sz * 4)); m = fmaxf(m, F(5) * 0.6f * sp_smoothstep(0.55f, 0.85f, fbm01(V3(s.x * 3, s.y, s.z * 0.6f), 3))); }
    m = sat(m * (0.5f + amt)); if (m <= 0) return;
    float tr = F(2);
    ms->roughness = ms->roughness < tr ? sp_mix(ms->roughness, tr, m) : sp_mix(ms->roughness, ms->roughness * 0.8f, m * 0.5f);
    if (ms->clearcoat > 0) ms->clearcoat_roughness = sp_mix(ms->clearcoat_roughness, fmaxf(ms->clearcoat_roughness, tr), m);
    ms->base = v3scale(ms->base, 1 - 0.1f * m * (1 - ms->metallic)); ms->thin_film *= 1 - 0.5f * m;
}

static const SpParamDef P_RUST[] = {
    /*0*/ {"amount", {0.4f, 0, 0, 0}, 1, "0..1 coverage (0.15 freckling, 0.4 patchy, 0.9 rusted through)"},
    /*1*/ {"color", {0.2f, 0.075f, 0.028f, 0}, 3, "fresh orange-brown rust"},
    /*2*/ {"color2", {0.06f, 0.03f, 0.018f, 0}, 3, "old dark brown rust in the centre of patches"},
    /*3*/ {"size", {0.009f, 0, 0, 0}, 1, "patch size in metres"},
    /*4*/ {"edge_bias", {0.5f, 0, 0, 0}, 1, "rust starts on exposed edges where the finish wears first"},
    /*5*/ {"cavity_bias", {0.5f, 0, 0, 0}, 1, "rust starts in crevices that hold moisture"},
    /*6*/ {"radius", {0.0015f, 0, 0, 0}, 1, "edge / crevice search radius in metres"},
    /*7*/ {"bump", {0.5f, 0, 0, 0}, 1, "scaly relief of the rust"},
    /*8*/ {"roughness", {0.85f, 0, 0, 0}, 1, "roughness of rusted areas"},
    /*9*/ {"stain", {0.4f, 0, 0, 0}, 1, "thin orange stain halo around the patches"},
};
static float h_rust(v3 p, void *ud) {
    const HP *h = ud; v3 q = v3scale(p, h->inv);
    float n = 0.78f * fbm01(sp_warp(q, 0.5f, 1.3f), h->oct) + 0.22f * fbm01(v3add(v3scale(q, 7.1f), V3(2, 2, 9)), 2);
    float m = sp_smoothstep(h->a - 0.05f, h->a + 0.05f, n + h->b);
    return m * (0.6f + fbmr(v3scale(q, 14.0f), 2)) * h->amp;
}
EV(ev_rust) {
    if (hit->depth > 1) return;
    v3 p = hit->Po; float amt = sat(F(0)), sz = possz(F(3), 0.004f); if (amt <= 0) return;
    float bias = 0, r = possz(F(6), 0.0015f);
    if (F(4) > 0) bias += F(4) * 0.35f * sp_probe_edge(sc, hit, r, rng);
    if (F(5) > 0) bias += F(5) * 0.35f * sp_probe_cavity(sc, hit, r * 1.5f, rng);
    v3 q = v3scale(p, 1 / sz);
    float n = 0.78f * fbm01(sp_warp(q, 0.5f, 1.3f), octs(hit, sz, 4)) + 0.22f * fbm01(v3add(v3scale(q, 7.1f), V3(2, 2, 9)), octs(hit, sz / 7, 2));
    float thr = 0.95f - 0.75f * amt;
    float m = sp_smoothstep(thr - 0.05f, thr + 0.05f, n + bias), st = sp_smoothstep(thr - 0.22f, thr, n + bias) * sat(F(9)) * (1 - m);
    if (m <= 0 && st <= 0) return;
    float cn = fbm01(v3add(v3scale(q, 2.3f), V3(7, 1, 3)), 3), deep = sp_smoothstep(thr + 0.02f, thr + 0.3f, n + bias);
    v3 rc = v3lerp(C(1), C(2), sat(0.2f + 0.8f * deep + 0.6f * (cn - 0.5f)));
    rc = v3scale(rc, 0.75f + 0.5f * fbm01(v3scale(q, 11.0f), 2));
    ms->base = v3lerp(ms->base, v3mul(v3add(ms->base, V3(0.15f, 0.15f, 0.15f)), V3(1.0f, 0.5f, 0.22f)), st * 0.55f);
    ms->roughness = sp_mix(ms->roughness, fmaxf(ms->roughness, 0.6f), st * 0.6f);
    ms->base = v3lerp(ms->base, rc, m); ms->metallic *= 1 - m; ms->roughness = sp_mix(ms->roughness, F(8), m); ms->specular = sp_mix(ms->specular, 0.5f, m);
    ms->anisotropy *= 1 - m; to_coating_off(ms, m);
    if (F(7) > 0 && m > 0 && hit->depth == 0) { HP h; memset(&h, 0, sizeof h); h.inv = 1 / sz; h.oct = octs(hit, sz, 4); h.a = thr; h.b = bias; h.amp = sz * 0.05f; ms->N = bump(sc, hit, ms->N, h_rust, &h, sz * 0.25f, F(7) * vis(hit, sz * 0.2f)); }
    ms->height = fmaxf(ms->height, m);
}

static const SpParamDef P_PATINA[] = {
    /*0*/ {"amount", {0.5f, 0, 0, 0}, 1, "0..1 overall age"},
    /*1*/ {"color", {0.2f, 0.4f, 0.33f, 0}, 3, "crusty patina colour: verdigris blue-green for copper alloys; silver sulphide [0.05,0.045,0.05]; aluminium oxide [0.7,0.7,0.68]"},
    /*2*/ {"tarnish_color", {0.2f, 0.11f, 0.05f, 0}, 3, "thin tarnish the metal darkens to first (brown for brass/bronze, yellow-black for silver)"},
    /*3*/ {"tarnish", {0.6f, 0, 0, 0}, 1, "strength of the overall tarnish film (stays metallic, loses gloss)"},
    /*4*/ {"cavity_bias", {0.7f, 0, 0, 0}, 1, "patina collects in recesses; exposed high spots stay rubbed bright"},
    /*5*/ {"radius", {0.002f, 0, 0, 0}, 1, "crevice search radius in metres"},
    /*6*/ {"size", {0.007f, 0, 0, 0}, 1, "patch size in metres"},
    /*7*/ {"roughness", {0.8f, 0, 0, 0}, 1, "roughness of the crusty patina"},
    /*8*/ {"coverage", {0.35f, 0, 0, 0}, 1, "0..1 how much crusty patina forms outside the recesses"},
};
EV(ev_patina) {
    if (hit->depth > 1) return;
    v3 p = hit->Po; float amt = sat(F(0)), sz = possz(F(6), 0.004f); if (amt <= 0) return;
    float cav = F(4) > 0 ? sp_probe_cavity(sc, hit, possz(F(5), 0.002f), rng) : 0;
    v3 q = v3scale(p, 1 / sz);
    float n = 0.72f * fbm01(sp_warp(q, 0.4f, 1.1f), octs(hit, sz, 4)) + 0.28f * fbm01(v3add(v3scale(q, 4.7f), V3(5, 3, 8)), octs(hit, sz / 4.7f, 2));
    float slow = fbm01(v3add(v3scale(q, 0.23f), V3(1, 1, 5)), 3);
    float t = sat(F(3) * amt * (0.55f + 0.9f * slow + 0.6f * cav * F(4)));
    ms->base = v3lerp(ms->base, v3mul(v3add(v3scale(ms->base, 0.35f), V3(0.02f, 0.02f, 0.02f)), v3scale(C(2), 4.0f)), t);
    ms->roughness = sp_mix(ms->roughness, fmaxf(ms->roughness, 0.45f), t); ms->clearcoat *= 1 - t;
    float thr = 1.05f - 0.75f * amt * (0.25f + F(8));
    float val = n + F(4) * cav * 0.7f * amt + 0.25f * (slow - 0.5f);
    float m = sp_smoothstep(thr - 0.16f, thr + 0.16f, val) * (0.75f + 0.25f * fbm01(v3scale(q, 9.0f), 2));
    if (m <= 0) return;
    v3 pc = v3scale(C(1), 0.7f + 0.6f * fbm01(v3scale(q, 7.0f), 2));
    ms->base = v3lerp(ms->base, pc, m * 0.95f); ms->metallic *= 1 - m; ms->roughness = sp_mix(ms->roughness, F(7), m); ms->specular = sp_mix(ms->specular, 0.5f, m);
    ms->anisotropy *= 1 - m; to_coating_off(ms, m);
}

static const SpParamDef P_OIL[] = {
    /*0*/ {"amount", {0.5f, 0, 0, 0}, 1, "0..1 coverage of the oily patches"},
    /*1*/ {"size", {0.012f, 0, 0, 0}, 1, "patch size in metres"},
    /*2*/ {"thickness", {380, 0, 0, 0}, 1, "mean film thickness in nm (interference colours appear from ~150 to ~700 nm)"},
    /*3*/ {"variation", {180, 0, 0, 0}, 1, "thickness variation in nm across a patch (drives the rainbow bands)"},
    /*4*/ {"gloss", {0.7f, 0, 0, 0}, 1, "how much the film smooths and wets the surface under it"},
    /*5*/ {"iridescence", {0.3f, 0, 0, 0}, 1, "strength of the built-in rainbow tint (independent of the BSDF thin-film support)"},
    /*6*/ {"darken", {0.2f, 0, 0, 0}, 1, "darkening of matte / porous finishes under the oil"},
    /*7*/ {"thin_film", {1, 0, 0, 0}, 1, "1 = also hand the film thickness to the BSDF (material thin_film), 0 = tint only"},
};
EV(ev_oil) {
    if (hit->depth > 1) return;
    v3 p = hit->Po; float amt = sat(F(0)), sz = possz(F(1), 0.012f); if (amt <= 0) return;
    v3 q = sp_warp(v3scale(p, 1 / sz), 0.6f, 0.9f);
    float n = fbm01(q, octs(hit, sz, 4)), m = sp_smoothstep(0.85f - 0.75f * amt, 1.0f - 0.6f * amt, n + 0.15f);
    if (m <= 0) return;
    float th = fmaxf(F(2) + F(3) * (2 * fbm01(v3add(v3scale(q, 1.9f), V3(4, 4, 4)), 3) - 1) * 1.6f, 0.0f), cv = sat(v3dot(ms->N, hit->wo));
    float g = sat(F(4)) * m;
    ms->base = v3scale(ms->base, 1 - F(6) * m * (1 - ms->metallic * 0.6f) * sat(ms->roughness * 2));
    if (F(5) > 0) { v3 tint = film_tint(th, 1.45f, cv); ms->base = v3lerp(ms->base, v3mul(v3add(ms->base, V3(0.04f, 0.04f, 0.04f)), v3add(V3(0.45f, 0.45f, 0.45f), v3scale(tint, 1.3f))), sat(F(5)) * m); }
    ms->roughness = sp_mix(ms->roughness, ms->roughness * 0.45f, g);
    ms->clearcoat = fmaxf(ms->clearcoat, 0.8f * g); ms->clearcoat_roughness = sp_mix(ms->clearcoat_roughness, 0.06f, g);
    if (F(7) > 0.5f) { ms->thin_film = sp_mix(ms->thin_film, th, m); ms->thin_film_ior = 1.45f; }
    rough_floor(ms);
}

static const SpParamDef P_ROUND[] = {
    /*0*/ {"radius", {0.0003f, 0, 0, 0}, 1, "bevel radius in metres (machined part edge-break 0.0002-0.0005, cast / moulded 0.001)"},
};
EV(ev_round) { ms->N = sp_probe_round(sc, hit, ms->N, F(0), rng); }

static const SpParamDef P_HEAT[] = {
    /*0*/ {"origin", {0, 0, 0, 0}, 3, "object-space point of the hottest spot (metres)"},
    /*1*/ {"axis", {1, 0, 0, 0}, 3, "object-space direction in which the part gets cooler; [0,0,0] = radial falloff around origin"},
    /*2*/ {"length", {0.05f, 0, 0, 0}, 1, "distance in metres over which the colours run from hottest to untouched metal"},
    /*3*/ {"amount", {1, 0, 0, 0}, 1, "0..1 strength of the tint"},
    /*4*/ {"peak", {1, 0, 0, 0}, 1, "how far up the temper scale the hot end gets: 0.3 straw, 0.5 bronze-purple, 0.75 blue, 1 grey-blue past blue"},
    /*5*/ {"wobble", {0.3f, 0, 0, 0}, 1, "irregularity of the colour bands"},
    /*6*/ {"thin_film", {0, 0, 0, 0}, 1, "optional: oxide thickness in nm at the hot end handed to the BSDF thin-film model (0 = painted temper colours only)"},
};
static v3 temper_color(float t, float *alpha) {
    static const float K[8][4] = { {0, 1, 1, 1}, {0.14f, 0.93f, 0.8f, 0.45f}, {0.28f, 0.82f, 0.55f, 0.2f}, {0.42f, 0.55f, 0.27f, 0.3f},
                                   {0.56f, 0.34f, 0.17f, 0.5f}, {0.72f, 0.1f, 0.17f, 0.6f}, {0.87f, 0.3f, 0.5f, 0.74f}, {1.0f, 0.42f, 0.46f, 0.48f} };
    t = sat(t); int i = 0; while (i < 6 && t > K[i + 1][0]) i++;
    float f = sp_smoothstep(K[i][0], K[i + 1][0], t);
    *alpha = sp_smoothstep(0.0f, 0.12f, t);
    return V3(sp_mix(K[i][1], K[i + 1][1], f), sp_mix(K[i][2], K[i + 1][2], f), sp_mix(K[i][3], K[i + 1][3], f));
}
EV(ev_heat) {
    v3 q = v3sub(hit->Po, C(0)), ax = C(1); float len = possz(F(2), 0.05f);
    float d = v3len(ax) > 1e-6f ? v3dot(q, v3norm(ax)) : v3len(q);
    float t = 1 - d / len + F(5) * 0.35f * fbmr(v3scale(hit->Po, 2.5f / len), 3);
    t = sat(t) * sat(F(4)); if (t <= 0) return;
    float a; v3 c = temper_color(t, &a); a *= sat(F(3));
    if (F(6) > 0) { ms->thin_film = F(6) * t; ms->thin_film_ior = 2.4f; a *= 0.35f; }
    ms->base = v3lerp(ms->base, v3mul(v3add(v3scale(ms->base, 0.6f), V3(0.3f, 0.3f, 0.3f)), c), a * (0.3f + 0.7f * ms->metallic));
    ms->roughness = sp_mix(ms->roughness, fmaxf(ms->roughness, 0.3f), a * sp_smoothstep(0.8f, 1.0f, t));
}

static const SpParamDef P_WET[] = {
    /*0*/ {"amount", {1, 0, 0, 0}, 1, "0..1 wetness"},
    /*1*/ {"darken", {0.4f, 0, 0, 0}, 1, "darkening of rough / porous (non-metal) materials when soaked"},
    /*2*/ {"clearcoat_roughness", {0.03f, 0, 0, 0}, 1, "smoothness of the water film"},
    /*3*/ {"patchy", {0, 0, 0, 0}, 1, "0 = evenly wet, 1 = wet in patches (drying surface)"},
    /*4*/ {"size", {0.02f, 0, 0, 0}, 1, "patch size in metres"},
    /*5*/ {"droplets", {0, 0, 0, 0}, 1, "0..1 beaded water droplets (bump) on top"},
    /*6*/ {"droplet_size", {0.0025f, 0, 0, 0}, 1, "droplet diameter in metres"},
};
static float h_drops(v3 p, void *ud) {
    const HP *h = ud; float f1, id; sp_voronoi(rotp(v3scale(p, h->inv)), 0.9f, &f1, NULL, &id);
    if (id > h->a) return 0;
    float r = 0.18f + 0.22f * idrand(id).x, x = f1 / r;
    return x < 1 ? sqrtf(1 - x * x) * r * h->amp : 0;
}
EV(ev_wet) {
    float amt = sat(F(0)); if (amt <= 0) return;
    v3 p = hit->Po; float m = amt;
    if (F(3) > 0 && hit->depth <= 1) { float sz = possz(F(4), 0.02f); m *= sp_mix(1, sp_smoothstep(0.35f, 0.6f, fbm01(v3scale(sp_warp(p, sz * 0.4f, 1 / sz), 1 / sz), 3)), sat(F(3))); }
    if (m <= 0) return;
    float porous = (1 - ms->metallic) * sat(ms->roughness * 1.6f) * (1 - ms->transmission);
    float dk = 1 - F(1) * m * porous;
    ms->base = V3(powf(ms->base.x, 1 + 0.6f * F(1) * m * porous) * dk, powf(ms->base.y, 1 + 0.6f * F(1) * m * porous) * dk, powf(ms->base.z, 1 + 0.6f * F(1) * m * porous) * dk);
    ms->roughness = sp_mix(ms->roughness, ms->roughness * 0.6f, m * porous);
    ms->clearcoat = fmaxf(ms->clearcoat, m); ms->clearcoat_roughness = sp_mix(ms->clearcoat_roughness, F(2), m);
    if (F(5) > 0 && hit->depth == 0) {
        float ds = possz(F(6), 0.0025f) * 2.2f, v = vis(hit, ds * 0.3f);
        if (v > 0) { HP h; memset(&h, 0, sizeof h); h.inv = 1 / ds; h.a = sat(F(5)); h.amp = ds * 0.9f; ms->N = sp_bump(sc, hit, ms->N, h_drops, &h, fmaxf(ds * 0.01f, hit->footprint * 0.4f), v * m); }
    }
}

static const SpParamDef P_MASK[] = {
    /*0*/ {"mode", {0, 0, 0, 0}, 1, "0 = edge mask (red) + cavity mask (blue), 1 = rounded normal as colour, 2 = pixel footprint vs radius"},
    /*1*/ {"radius", {0.001f, 0, 0, 0}, 1, "probe radius in metres"},
};
EV(ev_mask_view) {
    int mode = (int)(F(0) + 0.5f); v3 c;
    if (mode == 1) { v3 n = sp_probe_round(sc, hit, ms->N, F(1), rng); c = V3(0.5f + 0.5f * n.x, 0.5f + 0.5f * n.y, 0.5f + 0.5f * n.z); }
    else if (mode == 2) { float r = hit->footprint > 0 ? sat(F(1) / (hit->footprint * 8)) : 0; c = V3(r, r, r); }
    else c = V3(sp_probe_edge(sc, hit, F(1), rng), 0.05f, sp_probe_cavity(sc, hit, F(1), rng));
    ms->base = V3(0, 0, 0); ms->metallic = 0; ms->specular = 0; ms->roughness = 1; ms->clearcoat = 0; ms->emission = hit->depth == 0 ? c : V3(0, 0, 0);
}

static const SpProc SURFACE[] = {
    /* base finishes */
    {"parkerized", "manganese/zinc phosphate on steel: matte charcoal grey-green micro-crystalline coating, softly mottled, optional oiled patches (service pistols, rifles, tools)", P_PARK, NP(P_PARK), ev_parkerized},
    {"anodized", "dyed anodized aluminium: coloured satin metal with faint machining lines and bead-blast texture under the layer (AR receivers, scopes, camera bodies, flashlights)", P_ANOD, NP(P_ANOD), ev_anodized},
    {"blued_steel", "hot-salt / rust blued steel: deep blue-black polished oxide with view-dependent blue sheen and optional plum drift (revolvers, barrels, knife blades, screws)", P_BLUED, NP(P_BLUED), ev_blued},
    {"brushed_metal", "directional or circular brushed metal: anisotropic highlight, streaky roughness and fine grooves (stainless appliances, watch cases, slides flats)", P_BRUSH, NP(P_BRUSH), ev_brushed},
    {"polished_metal", "mirror-polished metal with hairline micro-scratches and faint haze; set `color` for chrome, nickel, stainless, brass, copper, gold, aluminium, titanium, silver", P_POLISH, NP(P_POLISH), ev_polished},
    {"machined", "freshly cut metal with tool marks: lathe rings, linear shaper lines or face-mill arcs at a real feed pitch, anisotropic", P_MACH, NP(P_MACH), ev_machined},
    {"cast_metal", "as-cast metal skin: orange-peel relief with pits/porosity and oxide mottling (sand, die or investment castings, forgings)", P_CAST, NP(P_CAST), ev_cast},
    {"sandblasted", "bead / grit blasted matte dimple texture; keeps the incoming colour by default so it can be put on any metal or under a coating", P_BLAST, NP(P_BLAST), ev_blast},
    {"galvanized", "hot-dip galvanized steel: zinc spangle crystals with per-crystal brightness and gloss, optional white-rust dulling", P_GALV, NP(P_GALV), ev_galv},
    {"painted", "sprayed paint: orange peel, pigment grain, optional metallic flakes and clear lacquer (set flakes + clearcoat for car paint)", P_PAINT, NP(P_PAINT), ev_painted},
    {"powder_coat", "powder coating: smooth orange peel, fine sand texture or wrinkle (crackle) finish", P_POWDER, NP(P_POWDER), ev_powder},
    {"enamel_fill", "paint filled into engravings / markings (white, red, yellow, black...): slightly uneven hand-filled enamel, optional dirt, wear and glow", P_ENAMEL, NP(P_ENAMEL), ev_enamel},
    {"plastic_molded", "injection-moulded polymer: spark-erosion mould texture (VDI levels), slow gloss variation, optional speckle (ABS, polycarbonate, polymer frames)", P_PLASTIC, NP(P_PLASTIC), ev_plastic},
    {"polymer_fiber", "glass-filled nylon (rifle furniture, power-tool housings): matte textured resin with pale fibre flecks and swirly flow marks", P_FIBER, NP(P_FIBER), ev_fiber},
    {"rubber", "moulded rubber / elastomer: matte, weak specular, greyish bloom and dust haze, fine micro-texture (grips, eyecups, tyres, gaskets)", P_RUBBER, NP(P_RUBBER), ev_rubber},
    {"carbon_fiber", "2x2 twill carbon-fibre weave under a glossy resin coat: alternating anisotropic tows, projected on the dominant object axis (no UVs needed)", P_CARBON, NP(P_CARBON), ev_carbon},
    {"knurl_bump", "diamond or straight knurling as a bump pattern around a cylinder axis, for knobs / rings / grips modelled smooth", P_KNURL, NP(P_KNURL), ev_knurl},
    {"checkering_bump", "cut diamond checkering as a bump pattern projected on a panel (pistol grips, stocks, safeties) when the geometry lacks it", P_CHECK2, NP(P_CHECK2), ev_checkering},
    {"stamped_steel", "cold-rolled, pressed sheet steel: fine rolling grain, gentle waviness of flats, blue-grey scale tones (magazines, AK receivers, brackets)", P_STAMP, NP(P_STAMP), ev_stamped},
    /* wear and ageing */
    {"round_edges", "render-time bevel: rounds every sharp convex edge within `radius` so CAD-sharp models catch a continuous highlight; put it right after the base finish", P_ROUND, NP(P_ROUND), ev_round},
    {"edge_wear", "wear on exposed edges and corners that reveals bare metal or an under-colour, broken up by noise, with a burnished halo (works on any geometry, no UVs)", P_EDGE, NP(P_EDGE), ev_edge_wear},
    {"scratches", "sparse long scratches plus fine hairlines, optionally aligned to a direction; change gloss, dent the normal and can reveal the material underneath", P_SCR, NP(P_SCR), ev_scratches},
    {"dust", "settled dust on up-facing surfaces and in crevices: desaturates, raises roughness, kills gloss", P_DUST, NP(P_DUST), ev_dust},
    {"grime", "dirt, carbon and old oil collected in crevices and inside corners (cavity-driven darkening, dry or oily)", P_GRIME, NP(P_GRIME), ev_grime},
    {"fingerprints", "greasy fingerprints and wipe smears on glossy surfaces: smudgy roughness blotches with ridge detail in close-up", P_FINGER, NP(P_FINGER), ev_fingerprints},
    {"rust", "patchy iron rust with scaly bump and orange stain halo, starting on worn edges and in moisture-holding crevices", P_RUST, NP(P_RUST), ev_rust},
    {"patina", "tarnish plus crusty patina (verdigris on brass/bronze/copper, sulphide on silver) collecting in recesses", P_PATINA, NP(P_PATINA), ev_patina},
    {"oil_film", "patches of thin oil: smoother, slightly darker, with thin-film interference colours (freshly oiled steel, fuel on water, greasy metal)", P_OIL, NP(P_OIL), ev_oil},
    {"heat_tint", "temper / heat-tint colours on metal (straw, bronze, purple, blue, grey) running along an axis or radially from a hot spot (exhausts, welds, muzzle devices, drill bits)", P_HEAT, NP(P_HEAT), ev_heat},
    {"wet", "wet surface: darkens porous materials, adds a smooth water film (clearcoat), optional drying patches and beaded droplets", P_WET, NP(P_WET), ev_wet},
    {"mask_view", "debug: shows the edge / cavity probe masks or the rounded normal as emission, to tune radii before using wear layers", P_MASK, NP(P_MASK), ev_mask_view},
};
const SpProc *sp_procs_surface(int *count) { *count = NP(SURFACE); return SURFACE; }
