/* sp_math.h - small vector / sampling toolkit shared by every core module. Header-only, C11. */
#ifndef SP_MATH_H
#define SP_MATH_H
#include <math.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>

/* The core is built with -ffast-math -fno-finite-math-only (NaN tests must keep working), which makes fmaxf / fminf
 * real libm calls: about 3 % of all instructions in a render. These inline versions keep the C semantics (a NaN
 * argument loses against a number). */
static inline float sp_fmaxf(float a, float b) { return a > b ? a : (b == b ? b : a); }
static inline float sp_fminf(float a, float b) { return a < b ? a : (b == b ? b : a); }
#undef fmaxf
#undef fminf
#define fmaxf sp_fmaxf
#define fminf sp_fminf

#define SP_PI 3.14159265358979323846f
#define SP_INV_PI 0.31830988618379067f
#define SP_INF 1e30f

typedef struct { float x, y, z; } v3;

static inline v3 V3(float x, float y, float z) { v3 r = {x, y, z}; return r; }
static inline v3 v3s(float s) { v3 r = {s, s, s}; return r; }
static inline v3 v3add(v3 a, v3 b) { return V3(a.x + b.x, a.y + b.y, a.z + b.z); }
static inline v3 v3sub(v3 a, v3 b) { return V3(a.x - b.x, a.y - b.y, a.z - b.z); }
static inline v3 v3mul(v3 a, v3 b) { return V3(a.x * b.x, a.y * b.y, a.z * b.z); }
static inline v3 v3scale(v3 a, float s) { return V3(a.x * s, a.y * s, a.z * s); }
static inline v3 v3madd(v3 a, v3 b, float s) { return V3(a.x + b.x * s, a.y + b.y * s, a.z + b.z * s); }
static inline v3 v3neg(v3 a) { return V3(-a.x, -a.y, -a.z); }
static inline float v3dot(v3 a, v3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
static inline v3 v3cross(v3 a, v3 b) { return V3(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x); }
static inline float v3len(v3 a) { return sqrtf(v3dot(a, a)); }
static inline v3 v3norm(v3 a) { float l = v3len(a); return l > 0 ? v3scale(a, 1.0f / l) : V3(0, 0, 1); }
static inline v3 v3lerp(v3 a, v3 b, float t) { return V3(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t, a.z + (b.z - a.z) * t); }
/* ternaries instead of fminf/fmaxf: with -fno-finite-math-only those are libm calls */
static inline v3 v3min(v3 a, v3 b) { return V3(a.x < b.x ? a.x : b.x, a.y < b.y ? a.y : b.y, a.z < b.z ? a.z : b.z); }
static inline v3 v3max(v3 a, v3 b) { return V3(a.x > b.x ? a.x : b.x, a.y > b.y ? a.y : b.y, a.z > b.z ? a.z : b.z); }
static inline float v3maxc(v3 a) { float m = a.x > a.y ? a.x : a.y; return m > a.z ? m : a.z; }
static inline float v3lum(v3 a) { return 0.2126f * a.x + 0.7152f * a.y + 0.0722f * a.z; }
static inline v3 v3exp(v3 a) { return V3(expf(a.x), expf(a.y), expf(a.z)); }
static inline int v3finite(v3 a) { return isfinite(a.x) && isfinite(a.y) && isfinite(a.z); }
static inline float sp_clamp(float x, float a, float b) { return x < a ? a : (x > b ? b : x); }
static inline float sp_mix(float a, float b, float t) { return a + (b - a) * t; }
static inline float sp_smoothstep(float a, float b, float x) { float t = sp_clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); }
static inline float sp_sqr(float x) { return x * x; }
static inline v3 v3reflect(v3 wo, v3 n) { return v3sub(v3scale(n, 2 * v3dot(wo, n)), wo); } /* wo points away */

/* orthonormal basis from a unit normal (Duff et al. 2017) */
static inline void sp_onb(v3 n, v3 *t, v3 *b) {
    float s = copysignf(1.0f, n.z), a = -1.0f / (s + n.z), c = n.x * n.y * a;
    *t = V3(1.0f + s * n.x * n.x * a, s * c, -s * n.x);
    *b = V3(c, s + n.y * n.y * a, -n.y);
}
static inline v3 sp_to_world(v3 l, v3 t, v3 b, v3 n) { return v3add(v3add(v3scale(t, l.x), v3scale(b, l.y)), v3scale(n, l.z)); }

/* 3x4 affine matrix, row-major: p' = M[0..2]*p + M[3], etc. m[r*4+c] */
typedef struct { float m[12]; } m34;
static inline m34 m34_identity(void) { m34 r = {{1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0}}; return r; }
static inline v3 m34_point(const m34 *a, v3 p) {
    return V3(a->m[0] * p.x + a->m[1] * p.y + a->m[2] * p.z + a->m[3], a->m[4] * p.x + a->m[5] * p.y + a->m[6] * p.z + a->m[7],
              a->m[8] * p.x + a->m[9] * p.y + a->m[10] * p.z + a->m[11]);
}
static inline v3 m34_dir(const m34 *a, v3 p) {
    return V3(a->m[0] * p.x + a->m[1] * p.y + a->m[2] * p.z, a->m[4] * p.x + a->m[5] * p.y + a->m[6] * p.z, a->m[8] * p.x + a->m[9] * p.y + a->m[10] * p.z);
}
static inline m34 m34_mul(const m34 *a, const m34 *b) { /* a*b : apply b first */
    m34 r;
    for (int i = 0; i < 3; i++) {
        for (int j = 0; j < 4; j++)
            r.m[i * 4 + j] = a->m[i * 4 + 0] * b->m[0 * 4 + j] + a->m[i * 4 + 1] * b->m[1 * 4 + j] + a->m[i * 4 + 2] * b->m[2 * 4 + j] + (j == 3 ? a->m[i * 4 + 3] : 0);
    }
    return r;
}
static inline m34 m34_inverse(const m34 *a) {
    const float *m = a->m;
    float c00 = m[5] * m[10] - m[6] * m[9], c01 = m[6] * m[8] - m[4] * m[10], c02 = m[4] * m[9] - m[5] * m[8];
    float det = m[0] * c00 + m[1] * c01 + m[2] * c02;
    float id = fabsf(det) > 1e-30f ? 1.0f / det : 0.0f;
    m34 r;
    r.m[0] = c00 * id; r.m[1] = (m[2] * m[9] - m[1] * m[10]) * id; r.m[2] = (m[1] * m[6] - m[2] * m[5]) * id;
    r.m[4] = c01 * id; r.m[5] = (m[0] * m[10] - m[2] * m[8]) * id; r.m[6] = (m[2] * m[4] - m[0] * m[6]) * id;
    r.m[8] = c02 * id; r.m[9] = (m[1] * m[8] - m[0] * m[9]) * id; r.m[10] = (m[0] * m[5] - m[1] * m[4]) * id;
    r.m[3] = -(r.m[0] * m[3] + r.m[1] * m[7] + r.m[2] * m[11]);
    r.m[7] = -(r.m[4] * m[3] + r.m[5] * m[7] + r.m[6] * m[11]);
    r.m[11] = -(r.m[8] * m[3] + r.m[9] * m[7] + r.m[10] * m[11]);
    return r;
}

/* PCG32 random numbers. One RNG per pixel sample: deterministic for a given seed. */
typedef struct { uint64_t state, inc; } RNG;
static inline uint32_t rng_u32(RNG *r) {
    uint64_t old = r->state;
    r->state = old * 6364136223846793005ULL + r->inc;
    uint32_t xs = (uint32_t)(((old >> 18u) ^ old) >> 27u), rot = (uint32_t)(old >> 59u);
    return (xs >> rot) | (xs << ((-rot) & 31));
}
static inline void rng_seed(RNG *r, uint64_t seed, uint64_t seq) {
    r->state = 0; r->inc = (seq << 1u) | 1u; rng_u32(r); r->state += seed; rng_u32(r);
}
static inline float rnd(RNG *r) { return (rng_u32(r) >> 8) * (1.0f / 16777216.0f); }

static inline v3 sp_sample_cos_hemi(float u1, float u2) { /* local frame, z up; pdf = cos/pi */
    float r = sqrtf(u1), ph = 2 * SP_PI * u2;
    return V3(r * cosf(ph), r * sinf(ph), sqrtf(fmaxf(0.0f, 1 - u1)));
}
static inline v3 sp_sample_sphere(float u1, float u2) {
    float z = 1 - 2 * u1, r = sqrtf(fmaxf(0.0f, 1 - z * z)), ph = 2 * SP_PI * u2;
    return V3(r * cosf(ph), r * sinf(ph), z);
}
static inline void sp_sample_disk(float u1, float u2, float *x, float *y) { /* concentric map */
    float a = 2 * u1 - 1, b = 2 * u2 - 1, r, ph;
    if (a == 0 && b == 0) { *x = *y = 0; return; }
    if (fabsf(a) > fabsf(b)) { r = a; ph = (SP_PI / 4) * (b / a); } else { r = b; ph = (SP_PI / 2) - (SP_PI / 4) * (a / b); }
    *x = r * cosf(ph); *y = r * sinf(ph);
}
#endif
