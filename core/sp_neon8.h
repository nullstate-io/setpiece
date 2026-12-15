/* sp_neon8.h - the 8-wide float operations of the AVX2 kernels, built from two 4-wide NEON registers (ARM64).
 *
 * core/bvh.c has one 8-wide traversal kernel written with AVX2 intrinsics. Instead of a second copy of that kernel,
 * this header gives ARM64 the handful of _mm256_* operations it uses, with the same semantics lane for lane:
 *   - min / max return the SECOND operand when the two compare equal or unordered (as SSE/AVX do; the slab test
 *     relies on that to keep +0 over -0), which is a compare + select here, not vminq/vmaxq;
 *   - the _CMP_*_OQ predicates are ordered and quiet: false when either operand is NaN;
 *   - fmadd / fmsub are fused (vfmaq), like -mfma on x86.
 * So the watertightness argument in bvh.c ("Robust") holds unchanged, and the kernel text exists once.
 *
 * Enabled when SP_NEON8 is defined: ARM64 with NEON (always present on ARMv8-A), unless the build sets
 * -DSETPIECE_NO_NEON, which selects the portable C kernels (for A/B measurements and as a fallback).
 * Only the operations bvh.c uses are provided. This is not a general AVX emulation layer.
 */
#ifndef SP_NEON8_H
#define SP_NEON8_H
#if defined(__aarch64__) && defined(__ARM_NEON) && !defined(__AVX2__) && !defined(SETPIECE_NO_NEON)
#define SP_NEON8 1
#include <arm_neon.h>
#include <stdint.h>

typedef struct { float32x4_t lo, hi; } __m256;
typedef struct { uint32x4_t lo, hi; } __m256i;

#define SP_N8_BIN(name, op) static inline __m256 name(__m256 a, __m256 b) { __m256 r = { op(a.lo, b.lo), op(a.hi, b.hi) }; return r; }
SP_N8_BIN(_mm256_add_ps, vaddq_f32)
SP_N8_BIN(_mm256_sub_ps, vsubq_f32)
SP_N8_BIN(_mm256_mul_ps, vmulq_f32)
SP_N8_BIN(_mm256_div_ps, vdivq_f32)
#undef SP_N8_BIN

static inline __m256 _mm256_set1_ps(float x) { __m256 r = { vdupq_n_f32(x), vdupq_n_f32(x) }; return r; }
static inline __m256 _mm256_setzero_ps(void) { return _mm256_set1_ps(0.0f); }
static inline __m256 _mm256_load_ps(const float *p) { __m256 r = { vld1q_f32(p), vld1q_f32(p + 4) }; return r; }
static inline void _mm256_storeu_ps(float *p, __m256 a) { vst1q_f32(p, a.lo); vst1q_f32(p + 4, a.hi); }

/* a > b ? a : b and a < b ? a : b: the second operand wins ties and NaNs, exactly as maxps / minps */
static inline __m256 _mm256_max_ps(__m256 a, __m256 b) { __m256 r = { vbslq_f32(vcgtq_f32(a.lo, b.lo), a.lo, b.lo), vbslq_f32(vcgtq_f32(a.hi, b.hi), a.hi, b.hi) }; return r; }
static inline __m256 _mm256_min_ps(__m256 a, __m256 b) { __m256 r = { vbslq_f32(vcltq_f32(a.lo, b.lo), a.lo, b.lo), vbslq_f32(vcltq_f32(a.hi, b.hi), a.hi, b.hi) }; return r; }

static inline __m256 sp_n8_mask(uint32x4_t lo, uint32x4_t hi) { __m256 r = { vreinterpretq_f32_u32(lo), vreinterpretq_f32_u32(hi) }; return r; }
static inline __m256 _mm256_and_ps(__m256 a, __m256 b) { return sp_n8_mask(vandq_u32(vreinterpretq_u32_f32(a.lo), vreinterpretq_u32_f32(b.lo)), vandq_u32(vreinterpretq_u32_f32(a.hi), vreinterpretq_u32_f32(b.hi))); }
static inline __m256 _mm256_or_ps(__m256 a, __m256 b) { return sp_n8_mask(vorrq_u32(vreinterpretq_u32_f32(a.lo), vreinterpretq_u32_f32(b.lo)), vorrq_u32(vreinterpretq_u32_f32(a.hi), vreinterpretq_u32_f32(b.hi))); }
static inline __m256i _mm256_set1_epi32(int x) { __m256i r = { vdupq_n_u32((uint32_t)x), vdupq_n_u32((uint32_t)x) }; return r; }
static inline __m256 _mm256_castsi256_ps(__m256i a) { return sp_n8_mask(a.lo, a.hi); }

/* ordered, quiet comparisons (false on NaN); the predicate is a compile-time constant, so the switch folds away */
#define _CMP_LT_OQ 0x11
#define _CMP_LE_OQ 0x12
#define _CMP_GE_OQ 0x1d
#define _CMP_GT_OQ 0x1e
#define _CMP_NEQ_OQ 0x0c
static inline __attribute__((always_inline)) __m256 _mm256_cmp_ps(__m256 a, __m256 b, int pred) {
    switch (pred) {
    case _CMP_LT_OQ: return sp_n8_mask(vcltq_f32(a.lo, b.lo), vcltq_f32(a.hi, b.hi));
    case _CMP_LE_OQ: return sp_n8_mask(vcleq_f32(a.lo, b.lo), vcleq_f32(a.hi, b.hi));
    case _CMP_GE_OQ: return sp_n8_mask(vcgeq_f32(a.lo, b.lo), vcgeq_f32(a.hi, b.hi));
    case _CMP_GT_OQ: return sp_n8_mask(vcgtq_f32(a.lo, b.lo), vcgtq_f32(a.hi, b.hi));
    default: /* _CMP_NEQ_OQ: less or greater, so NaN gives false */
        return sp_n8_mask(vorrq_u32(vcltq_f32(a.lo, b.lo), vcgtq_f32(a.lo, b.lo)), vorrq_u32(vcltq_f32(a.hi, b.hi), vcgtq_f32(a.hi, b.hi)));
    }
}

/* bit i = sign bit of lane i */
static inline int _mm256_movemask_ps(__m256 a) {
    static const int32_t sh[4] = {0, 1, 2, 3};
    const int32x4_t s = vld1q_s32(sh);
    uint32x4_t lo = vshlq_u32(vshrq_n_u32(vreinterpretq_u32_f32(a.lo), 31), s), hi = vshlq_u32(vshrq_n_u32(vreinterpretq_u32_f32(a.hi), 31), s);
    return (int)(vaddvq_u32(lo) | (vaddvq_u32(hi) << 4));
}

/* fused a*b + c and a*b - c */
static inline __m256 _mm256_fmadd_ps(__m256 a, __m256 b, __m256 c) { __m256 r = { vfmaq_f32(c.lo, a.lo, b.lo), vfmaq_f32(c.hi, a.hi, b.hi) }; return r; }
static inline __m256 _mm256_fmsub_ps(__m256 a, __m256 b, __m256 c) { __m256 r = { vnegq_f32(vfmsq_f32(c.lo, a.lo, b.lo)), vnegq_f32(vfmsq_f32(c.hi, a.hi, b.hi)) }; return r; }

#endif /* aarch64 NEON */
#endif
