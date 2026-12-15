/* sp_noise.h - shared procedural-texture helpers for the procs_*.c files. Header-only. All noise is deterministic. */
#ifndef SP_NOISE_H
#define SP_NOISE_H
#include "setpiece.h"
#ifdef __AVX2__
#include <immintrin.h>
#endif
#include "sp_neon8.h"      /* ARM64: defines SP_NEON8 (and includes arm_neon.h) unless -DSETPIECE_NO_NEON */

static inline uint32_t sp_hash_u(uint32_t x) { x ^= x >> 16; x *= 0x7feb352dU; x ^= x >> 15; x *= 0x846ca68bU; x ^= x >> 16; return x; }
static inline uint32_t sp_hash3i(int x, int y, int z) { return sp_hash_u((uint32_t)x * 0x8da6b343U ^ sp_hash_u((uint32_t)y * 0xd8163841U ^ sp_hash_u((uint32_t)z * 0xcb1ab31fU))); }
static inline float sp_hash3f(int x, int y, int z) { return (sp_hash3i(x, y, z) >> 8) * (1.0f / 16777216.0f); }      /* 0..1 */
static inline float sp_hash1f(float x) { return (sp_hash_u((uint32_t)(int)floorf(x * 4096.0f) * 2654435761U) >> 8) * (1.0f / 16777216.0f); }
static inline v3 sp_hash3v(int x, int y, int z) { uint32_t h = sp_hash3i(x, y, z); return V3((h & 1023) / 1023.0f, ((h >> 10) & 1023) / 1023.0f, ((h >> 20) & 1023) / 1023.0f); }

/* gradient (Perlin-style) noise, range about -1..1 */
static inline float sp_grad(uint32_t h, float x, float y, float z) {
    h &= 15; float u = h < 8 ? x : y, v = h < 4 ? y : (h == 12 || h == 14 ? x : z);
    return ((h & 1) ? -u : u) + ((h & 2) ? -v : v);
}
/* The lattice hash is nested, H(x ^ H(y ^ H(z))): the z part has 2 distinct values and the y part 4 for the 8 cell
 * corners, so 14 hash rounds do the work of 24. With AVX2 the 8 outer rounds and the 8 gradients are one vector each;
 * with NEON (ARM64) they are two 4-lane vectors.
 * Both paths return the same value as the plain 8 x sp_grad(sp_hash3i(..)) formulation (to float rounding). */
static inline float sp_noise3(v3 p) {
    float fx = floorf(p.x), fy = floorf(p.y), fz = floorf(p.z);
    int X = (int)fx, Y = (int)fy, Z = (int)fz;      /* a huge coordinate saturates to INT_MAX on ARM (INT_MIN on x86): the +1 below is done unsigned */
    float x = p.x - fx, y = p.y - fy, z = p.z - fz;
    float u = x * x * x * (x * (x * 6 - 15) + 10), v = y * y * y * (y * (y * 6 - 15) + 10), w = z * z * z * (z * (z * 6 - 15) + 10);
    uint32_t hz0 = sp_hash_u((uint32_t)Z * 0xcb1ab31fU), hz1 = sp_hash_u(((uint32_t)Z + 1u) * 0xcb1ab31fU);
    uint32_t y0 = (uint32_t)Y * 0xd8163841U, y1 = ((uint32_t)Y + 1u) * 0xd8163841U;
    uint32_t h00 = sp_hash_u(y0 ^ hz0), h10 = sp_hash_u(y1 ^ hz0), h01 = sp_hash_u(y0 ^ hz1), h11 = sp_hash_u(y1 ^ hz1);   /* h[j][k] */
    uint32_t x0 = (uint32_t)X * 0x8da6b343U, x1 = ((uint32_t)X + 1u) * 0x8da6b343U;
    float G[8];   /* corner order: i fastest, then j, then k */
#ifdef __AVX2__
    __m256i h = _mm256_xor_si256(_mm256_setr_epi32((int)x0, (int)x1, (int)x0, (int)x1, (int)x0, (int)x1, (int)x0, (int)x1),
                                 _mm256_setr_epi32((int)h00, (int)h00, (int)h10, (int)h10, (int)h01, (int)h01, (int)h11, (int)h11));
    h = _mm256_xor_si256(h, _mm256_srli_epi32(h, 16)); h = _mm256_mullo_epi32(h, _mm256_set1_epi32((int)0x7feb352dU));
    h = _mm256_xor_si256(h, _mm256_srli_epi32(h, 15)); h = _mm256_mullo_epi32(h, _mm256_set1_epi32((int)0x846ca68bU));
    h = _mm256_xor_si256(h, _mm256_srli_epi32(h, 16));
    h = _mm256_and_si256(h, _mm256_set1_epi32(15));
    __m256 dx = _mm256_setr_ps(x, x - 1, x, x - 1, x, x - 1, x, x - 1), dy = _mm256_setr_ps(y, y, y - 1, y - 1, y, y, y - 1, y - 1),
           dz = _mm256_setr_ps(z, z, z, z, z - 1, z - 1, z - 1, z - 1);
    __m256 gu = _mm256_blendv_ps(dy, dx, _mm256_castsi256_ps(_mm256_cmpgt_epi32(_mm256_set1_epi32(8), h)));               /* h < 8 ? x : y */
    __m256i e = _mm256_or_si256(_mm256_cmpeq_epi32(h, _mm256_set1_epi32(12)), _mm256_cmpeq_epi32(h, _mm256_set1_epi32(14)));
    __m256 gv = _mm256_blendv_ps(_mm256_blendv_ps(dz, dx, _mm256_castsi256_ps(e)), dy,
                                 _mm256_castsi256_ps(_mm256_cmpgt_epi32(_mm256_set1_epi32(4), h)));                         /* h < 4 ? y : (h == 12 || h == 14 ? x : z) */
    gu = _mm256_xor_ps(gu, _mm256_castsi256_ps(_mm256_slli_epi32(h, 31)));                                                  /* (h & 1) ? -u : u */
    gv = _mm256_xor_ps(gv, _mm256_castsi256_ps(_mm256_slli_epi32(_mm256_and_si256(h, _mm256_set1_epi32(2)), 30)));          /* (h & 2) ? -v : v */
    _mm256_storeu_ps(G, _mm256_add_ps(gu, gv));
#elif defined(SP_NEON8)   /* the same 8 hashes and gradients as two 4-lane halves: lanes 0-3 use hz0 (z), lanes 4-7 hz1 (z - 1) */
    {
        const uint32_t xs[4] = {x0, x1, x0, x1}, ha[4] = {h00, h00, h10, h10}, hb[4] = {h01, h01, h11, h11};
        const float dxs[4] = {x, x - 1, x, x - 1}, dys[4] = {y, y, y - 1, y - 1};
        const uint32x4_t xv = vld1q_u32(xs), c1 = vdupq_n_u32(0x7feb352dU), c2 = vdupq_n_u32(0x846ca68bU);
        const float32x4_t dx = vld1q_f32(dxs), dy = vld1q_f32(dys);
        for (int half = 0; half < 2; half++) {
            uint32x4_t h = veorq_u32(xv, vld1q_u32(half ? hb : ha));
            h = veorq_u32(h, vshrq_n_u32(h, 16)); h = vmulq_u32(h, c1);
            h = veorq_u32(h, vshrq_n_u32(h, 15)); h = vmulq_u32(h, c2);
            h = veorq_u32(h, vshrq_n_u32(h, 16));
            h = vandq_u32(h, vdupq_n_u32(15));
            const float32x4_t dz = vdupq_n_f32(half ? z - 1 : z);
            float32x4_t gu = vbslq_f32(vcltq_u32(h, vdupq_n_u32(8)), dx, dy);                                           /* h < 8 ? x : y */
            uint32x4_t e = vorrq_u32(vceqq_u32(h, vdupq_n_u32(12)), vceqq_u32(h, vdupq_n_u32(14)));
            float32x4_t gv = vbslq_f32(vcltq_u32(h, vdupq_n_u32(4)), dy, vbslq_f32(e, dx, dz));                         /* h < 4 ? y : (h == 12 || h == 14 ? x : z) */
            gu = vreinterpretq_f32_u32(veorq_u32(vreinterpretq_u32_f32(gu), vshlq_n_u32(h, 31)));                       /* (h & 1) ? -u : u */
            gv = vreinterpretq_f32_u32(veorq_u32(vreinterpretq_u32_f32(gv), vshlq_n_u32(vandq_u32(h, vdupq_n_u32(2)), 30)));   /* (h & 2) ? -v : v */
            vst1q_f32(G + 4 * half, vaddq_f32(gu, gv));
        }
    }
#else
    G[0] = sp_grad(sp_hash_u(x0 ^ h00), x, y, z);         G[1] = sp_grad(sp_hash_u(x1 ^ h00), x - 1, y, z);
    G[2] = sp_grad(sp_hash_u(x0 ^ h10), x, y - 1, z);     G[3] = sp_grad(sp_hash_u(x1 ^ h10), x - 1, y - 1, z);
    G[4] = sp_grad(sp_hash_u(x0 ^ h01), x, y, z - 1);     G[5] = sp_grad(sp_hash_u(x1 ^ h01), x - 1, y, z - 1);
    G[6] = sp_grad(sp_hash_u(x0 ^ h11), x, y - 1, z - 1); G[7] = sp_grad(sp_hash_u(x1 ^ h11), x - 1, y - 1, z - 1);
#endif
    float a = sp_mix(sp_mix(G[0], G[1], u), sp_mix(G[2], G[3], u), v);
    float b = sp_mix(sp_mix(G[4], G[5], u), sp_mix(G[6], G[7], u), v);
    return sp_mix(a, b, w) * 0.97f;
}
static inline float sp_fbm(v3 p, int octaves, float lacunarity, float gain) {     /* about -1..1 */
    float a = 0.5f, s = 0, n = 0;
    for (int i = 0; i < octaves; i++) { s += a * sp_noise3(p); n += a; p = v3add(v3scale(p, lacunarity), V3(31.7f, -17.3f, 5.1f)); a *= gain; }
    return s / (n > 0 ? n : 1) * 1.0f;
}
static inline float sp_turbulence(v3 p, int octaves) {                              /* 0..~1, billowy */
    float a = 0.5f, s = 0;
    for (int i = 0; i < octaves; i++) { s += a * fabsf(sp_noise3(p)); p = v3add(v3scale(p, 2.03f), V3(13.1f, 7.7f, -9.2f)); a *= 0.5f; }
    return s;
}
static inline float sp_ridged(v3 p, int octaves) {                                  /* 0..1, sharp ridges (veins, cracks) */
    float a = 0.5f, s = 0, n = 0;
    for (int i = 0; i < octaves; i++) { float r = 1 - fabsf(sp_noise3(p)); s += a * r * r; n += a; p = v3add(v3scale(p, 2.07f), V3(3.3f, 11.9f, -4.4f)); a *= 0.5f; }
    return s / n;
}
static inline v3 sp_warp(v3 p, float amount, float freq) {                          /* domain warp */
    v3 q = v3scale(p, freq);
    return v3add(p, v3scale(V3(sp_noise3(q), sp_noise3(v3add(q, V3(19.1f, 33.4f, 47.2f))), sp_noise3(v3add(q, V3(-74.7f, 12.3f, 8.8f)))), amount));
}
/* Worley / Voronoi: distances to nearest (f1) and second nearest (f2) feature point, plus a random id (0..1) of the cell */
static inline void sp_voronoi(v3 p, float jitter, float *f1, float *f2, float *id) {
    int X = (int)floorf(p.x), Y = (int)floorf(p.y), Z = (int)floorf(p.z);
    float d1 = 1e9f, d2 = 1e9f; uint32_t best = 0;
    for (int k = -1; k <= 1; k++) {
        uint32_t hz = sp_hash_u((uint32_t)(Z + k) * 0xcb1ab31fU);
        for (int j = -1; j <= 1; j++) {
            uint32_t hy = sp_hash_u((uint32_t)(Y + j) * 0xd8163841U ^ hz);   /* same value as sp_hash3v, 39 hash rounds instead of 81 */
            for (int i = -1; i <= 1; i++) {
                uint32_t hh = sp_hash_u((uint32_t)(X + i) * 0x8da6b343U ^ hy);
                v3 r = V3((hh & 1023) / 1023.0f, ((hh >> 10) & 1023) / 1023.0f, ((hh >> 20) & 1023) / 1023.0f);
                v3 q = V3(X + i + 0.5f + (r.x - 0.5f) * jitter, Y + j + 0.5f + (r.y - 0.5f) * jitter, Z + k + 0.5f + (r.z - 0.5f) * jitter);
                v3 d = v3sub(q, p); float dd = v3dot(d, d);
                if (dd < d1) { d2 = d1; d1 = dd; best = sp_hash3i(X + i + 7, Y + j - 3, Z + k + 11); } else if (dd < d2) d2 = dd;
            }
        }
    }
    if (f1) *f1 = sqrtf(d1);
    if (f2) *f2 = sqrtf(d2);
    if (id) *id = (best >> 8) * (1.0f / 16777216.0f);
}

/* object-space direction -> world space for the object that was hit (inverse-transpose of world->object) */
static inline v3 sp_obj_dir_to_world(const Scene *sc, const Hit *hit, v3 d) {
    if (hit->obj < 0 || hit->obj >= sc->nobjects) return d;
    const float *m = sc->objects[hit->obj].to_object.m;   /* rows of the 3x3 = object axes expressed in world space (for rigid xf) */
    return V3(m[0] * d.x + m[4] * d.y + m[8] * d.z, m[1] * d.x + m[5] * d.y + m[9] * d.z, m[2] * d.x + m[6] * d.y + m[10] * d.z);
}
static inline v3 sp_world_dir_to_obj(const Scene *sc, const Hit *hit, v3 d) {
    if (hit->obj < 0 || hit->obj >= sc->nobjects) return d;
    return m34_dir(&sc->objects[hit->obj].to_object, d);
}
/* Bump mapping: perturb world-space normal N by the object-space gradient of a height field h(p) (height in metres).
 * `h` is evaluated 4 times. eps = finite-difference step in metres (use ~ the hit footprint or the feature size / 8). */
typedef float (*sp_height_fn)(v3 p_obj, void *ud);
static inline v3 sp_bump(const Scene *sc, const Hit *hit, v3 N, sp_height_fn h, void *ud, float eps, float strength) {
    v3 p = hit->Po; float h0 = h(p, ud);
    v3 g = V3((h(V3(p.x + eps, p.y, p.z), ud) - h0) / eps, (h(V3(p.x, p.y + eps, p.z), ud) - h0) / eps, (h(V3(p.x, p.y, p.z + eps), ud) - h0) / eps);
    v3 gw = sp_obj_dir_to_world(sc, hit, g);
    gw = v3sub(gw, v3scale(N, v3dot(gw, N)));          /* tangential part */
    return v3norm(v3sub(N, v3scale(gw, strength)));
}
#endif
