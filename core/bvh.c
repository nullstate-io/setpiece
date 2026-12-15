/* bvh.c - acceleration structure (owner: accel).
 *
 * Build:     binned SAH BVH2 (16 bins, all 3 axes in one pass, leaf cost counted in 8-triangle SIMD blocks), built in
 *            parallel with a small task queue, then collapsed into an 8-wide BVH (largest-area child opened first).
 * Layout:    N8 = SoA bounds of 8 children (256 B, 64-byte aligned); every leaf is exactly one T8 block of up to
 *            8 triangles stored SoA (three vertices each), so a leaf is one 8-wide triangle test.
 * Traverse:  AVX2/FMA (x86-64) or NEON (ARM64, through sp_neon8.h): 8 child slabs per step, hit children pushed with their entry distance and sorted so the
 *            nearest is visited first, popped entries culled against the current closest hit.
 *            sp_occluded has its own any-hit loop (no ordering, leaves tested as soon as they are seen, early out).
 *            Without AVX2 or NEON the same structure is traversed with scalar loops over the 8 lanes.
 * Robust:    the triangle test is the Pluecker edge-function form on origin-relative vertices. The edge function of
 *            a shared edge is computed from bit-identical operands in both triangles, so it is exactly antisymmetric:
 *            a ray can never slip between two triangles that share an edge (no light leaks, no holes). t is derived
 *            from the barycentric hit point (well conditioned at grazing angles), and the slab test is padded by a
 *            few ulps, and in space by a few ulps of the origin distance, so no node is culled that a triangle test
 *            would accept. Edge functions that fall inside their own rounding-error bound (ray within micrometres
 *            of an edge or vertex) are re-evaluated in double (tri1_exact), which closes the last leak: rays aimed
 *            exactly at a vertex. Degenerate / non-finite triangles are dropped at build time. Hits satisfy
 *            tmin < t < tmax exactly (strict on both sides); barycentrics are clamped into the triangle.
 *            Measured: docs/PERF.md, reproduced by tests/accel_run.sh.
 *
 * Env:       SETPIECE_BVH_THREADS=n  build threads (default: min(cores, render threads if set))
 *            SETPIECE_BVH_VERBOSE=1  print build statistics to stderr
 */
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC optimize("fp-contract=off") /* edge functions must be evaluated identically everywhere (see Robust) */
#endif
#include "setpiece.h"
#include <pthread.h>
#include <stdatomic.h>
#include <unistd.h>
#include <float.h>
#if defined(__SSE2__) || defined(__AVX2__)
#include <immintrin.h>
#endif
#include "sp_neon8.h"      /* ARM64: defines SP_NEON8 and the 8-wide operations the AVX2 kernel below is written in */
#if defined(__clang__)
#pragma STDC FP_CONTRACT OFF
#endif

#define LEAF 0x80000000u
#define STACK 512          /* traversal stack entries: >= 7 * max depth; depth is bounded by MAXD + log2(n) */
#define MAXD 40            /* SAH depth after which the builder switches to median splits */
#ifndef LEAF_K
#define LEAF_K 0.75f
#endif                     /* an <=8-triangle node becomes a leaf unless a split brings the child areas below this */
#define QCAP 1024
#define CHUNK 2048
#define PAR_MIN 8192       /* subtrees larger than this are offered to other build threads */

/* ------------------------------------------------------------------------------------------------------------
 * 4-float helper for the builder (SSE when available, plain C otherwise)
 * ------------------------------------------------------------------------------------------------------------ */
#if defined(__SSE2__)
typedef __m128 f4;
#define F4LOAD(p) _mm_loadu_ps((const float *)(p))
#define F4STORE(p, v) _mm_storeu_ps((float *)(p), (v))
#define F4MIN(a, b) _mm_min_ps((a), (b))
#define F4MAX(a, b) _mm_max_ps((a), (b))
#define F4ADD(a, b) _mm_add_ps((a), (b))
#define F4SUB(a, b) _mm_sub_ps((a), (b))
#define F4MUL(a, b) _mm_mul_ps((a), (b))
#define F4SET1(x) _mm_set1_ps(x)
static inline void f4_toint(f4 v, int *out) { _mm_storeu_si128((__m128i *)out, _mm_cvttps_epi32(v)); }
/* SAH bin of a centroid sum c (per axis): intrinsics are evaluated as written, so (c - lo) * k stays below nb */
#define REF_BINS(c, lo, k, nb, ix) f4_toint(F4MUL(F4SUB((c), (lo)), (k)), (ix))
#else
typedef struct { float v[4]; } f4;
static inline f4 F4LOAD(const void *p) { f4 r; memcpy(&r, p, 16); return r; }
static inline void F4STORE(void *p, f4 v) { memcpy(p, &v, 16); }
static inline f4 F4MIN(f4 a, f4 b) { f4 r; for (int i = 0; i < 4; i++) r.v[i] = a.v[i] < b.v[i] ? a.v[i] : b.v[i]; return r; }
static inline f4 F4MAX(f4 a, f4 b) { f4 r; for (int i = 0; i < 4; i++) r.v[i] = a.v[i] > b.v[i] ? a.v[i] : b.v[i]; return r; }
static inline f4 F4ADD(f4 a, f4 b) { f4 r; for (int i = 0; i < 4; i++) r.v[i] = a.v[i] + b.v[i]; return r; }
static inline f4 F4SUB(f4 a, f4 b) { f4 r; for (int i = 0; i < 4; i++) r.v[i] = a.v[i] - b.v[i]; return r; }
static inline f4 F4MUL(f4 a, f4 b) { f4 r; for (int i = 0; i < 4; i++) r.v[i] = a.v[i] * b.v[i]; return r; }
static inline f4 F4SET1(float x) { f4 r; for (int i = 0; i < 4; i++) r.v[i] = x; return r; }
/* SAH bin of a centroid sum c (per axis), portable path (ARM64 and others). Under -ffast-math the compiler may rewrite
 * (c - lo) * k as c*k - lo*k (or contract it into a fused multiply-add); for a small node far from the origin that is
 * off by whole bins and indexed past the 16-entry bin arrays (stack smash on macOS arm64, first seen on the bust).
 * So the result is clamped to [0, nb-1], and the function is never inlined: binning and partitioning then run the same
 * machine code on the same values and always agree, which the child bounds rely on. */
#if defined(__GNUC__) || defined(__clang__)
__attribute__((noinline))
#endif
static void ref_bins(f4 c, f4 lo, f4 k, int nb, int *ix) {
    for (int i = 0; i < 4; i++) {
        float f = (c.v[i] - lo.v[i]) * k.v[i];
        ix[i] = f >= 0.0f ? (f < (float)nb ? (int)f : nb - 1) : 0;      /* NaN -> 0 */
    }
}
#define REF_BINS(c, lo, k, nb, ix) ref_bins((c), (lo), (k), (nb), (ix))
#endif

/* ------------------------------------------------------------------------------------------------------------
 * data
 * ------------------------------------------------------------------------------------------------------------ */
/* Build reference. id is stored with bit 30 set so the lane is a normal float when it rides along in SIMD maths. */
typedef struct { float mn[3]; int id; float mx[3]; int pad; } Ref;
#define REF_ID(r) ((r).id & 0x3fffffff)
typedef struct { float mn[3]; int left; float mx[3]; int count; } B2; /* count>0: leaf, left = first ref; else children left, left+1 */

typedef struct { float b[6][8]; uint32_t child[8]; uint32_t pad[8]; } N8; /* b: minx maxx miny maxy minz maxz */
typedef struct { float v[9][8]; float emax[8]; int id[8]; uint32_t pad[8]; } T8; /* v: v0.xyz v1.xyz v2.xyz; emax: largest |edge component|; unused lanes all zero; 384 B */
typedef struct {
    N8 *nodes; int nnodes;
    T8 *blocks; int nblocks;
    int ntris, depth;
    float bmin[3], bmax[3]; /* bounds of all triangles */
} BVH;

/* ------------------------------------------------------------------------------------------------------------
 * parallel binned-SAH BVH2 builder
 * ------------------------------------------------------------------------------------------------------------ */
typedef struct { f4 gmn, gmx, cmn, cmx; int node, first, n, depth; } Task; /* c*: bounds of 2*centroid */
typedef struct {
    Ref *refs; B2 *nodes; atomic_int nnodes;
    Task q[QCAP]; int qn, active, nthreads;
    pthread_mutex_t mu; pthread_cond_t cv;
} Builder;
typedef struct { Builder *b; int cur, end; } TCtx;

static inline float harea(f4 mn, f4 mx) { float d[4]; F4STORE(d, F4SUB(mx, mn)); return d[0] * d[1] + d[1] * d[2] + d[2] * d[0]; }

static int alloc_pair(TCtx *t) {
    if (t->cur + 2 > t->end) { t->cur = atomic_fetch_add(&t->b->nnodes, CHUNK); t->end = t->cur + CHUNK; }
    int r = t->cur; t->cur += 2; return r;
}

static void range_bounds(const Ref *r, int first, int n, f4 *gmn, f4 *gmx, f4 *cmn, f4 *cmx) {
    f4 a = F4SET1(SP_INF), b = F4SET1(-SP_INF), c0 = a, c1 = b;
    for (int i = first; i < first + n; i++) {
        f4 mn = F4LOAD(r[i].mn), mx = F4LOAD(r[i].mx), c = F4ADD(mn, mx);
        a = F4MIN(a, mn); b = F4MAX(b, mx); c0 = F4MIN(c0, c); c1 = F4MAX(c1, c);
    }
    *gmn = a; *gmx = b; *cmn = c0; *cmx = c1;
}

static int try_push(Builder *B, const Task *t) {
    pthread_mutex_lock(&B->mu);
    int ok = B->qn < QCAP;
    if (ok) { B->q[B->qn++] = *t; pthread_cond_signal(&B->cv); }
    pthread_mutex_unlock(&B->mu);
    return ok;
}

static void build_node(TCtx *tc, Task t) {
    Builder *B = tc->b; Ref *refs = B->refs;
    for (;;) {
        B2 *nd = &B->nodes[t.node];
        float tmp[4];
        F4STORE(tmp, t.gmn); nd->mn[0] = tmp[0]; nd->mn[1] = tmp[1]; nd->mn[2] = tmp[2];
        F4STORE(tmp, t.gmx); nd->mx[0] = tmp[0]; nd->mx[1] = tmp[1]; nd->mx[2] = tmp[2];
        const int n = t.n, first = t.first;
        const int nb = n >= 48 ? 16 : 8;
        int axis = -1, split = 0; float best = SP_INF;
        f4 bmn[3][16], bmx[3][16]; int cnt[3][16];
        float kk[4] = {0, 0, 0, 0};
        f4 lo = t.cmn, k = F4SET1(0);
        if (n > 1 && t.depth < MAXD) {
            float e[4]; F4STORE(e, F4SUB(t.cmx, t.cmn));
            int any = 0;
            for (int a = 0; a < 3; a++) if (e[a] > 1e-30f) { kk[a] = nb * 0.9999f / e[a]; any = 1; }
            if (any) {
                k = F4LOAD(kk);
                const f4 pinf = F4SET1(SP_INF), ninf = F4SET1(-SP_INF);
                for (int a = 0; a < 3; a++) for (int i = 0; i < nb; i++) { bmn[a][i] = pinf; bmx[a][i] = ninf; cnt[a][i] = 0; }
                for (int i = first; i < first + n; i++) {
                    f4 mn = F4LOAD(refs[i].mn), mx = F4LOAD(refs[i].mx);
                    int ix[4]; REF_BINS(F4ADD(mn, mx), lo, k, nb, ix);
                    bmn[0][ix[0]] = F4MIN(bmn[0][ix[0]], mn); bmx[0][ix[0]] = F4MAX(bmx[0][ix[0]], mx); cnt[0][ix[0]]++;
                    bmn[1][ix[1]] = F4MIN(bmn[1][ix[1]], mn); bmx[1][ix[1]] = F4MAX(bmx[1][ix[1]], mx); cnt[1][ix[1]]++;
                    bmn[2][ix[2]] = F4MIN(bmn[2][ix[2]], mn); bmx[2][ix[2]] = F4MAX(bmx[2][ix[2]], mx); cnt[2][ix[2]]++;
                }
                for (int a = 0; a < 3; a++) {
                    if (kk[a] == 0) continue;
                    float ra[16]; int rc[16]; f4 rmn = pinf, rmx = ninf; int c = 0;
                    for (int i = nb - 1; i > 0; i--) {
                        rmn = F4MIN(rmn, bmn[a][i]); rmx = F4MAX(rmx, bmx[a][i]); c += cnt[a][i];
                        rc[i] = c; ra[i] = c ? harea(rmn, rmx) : 0.0f;
                    }
                    f4 lmn = pinf, lmx = ninf; int lc = 0;
                    for (int i = 0; i < nb - 1; i++) {
                        lmn = F4MIN(lmn, bmn[a][i]); lmx = F4MAX(lmx, bmx[a][i]); lc += cnt[a][i];
                        if (lc == 0 || rc[i + 1] == 0) continue;
                        float cost = harea(lmn, lmx) * (float)((lc + 7) >> 3) + ra[i + 1] * (float)((rc[i + 1] + 7) >> 3);
                        if (cost < best) { best = cost; axis = a; split = i; }
                    }
                }
            }
        }
        if (n == 1 || (n <= 8 && (axis < 0 || best >= harea(t.gmn, t.gmx) * LEAF_K))) { nd->left = first; nd->count = n; return; }
        Task tl, tr; int mid = first;
        if (axis >= 0) {
            const f4 pinf = F4SET1(SP_INF), ninf = F4SET1(-SP_INF);
            f4 lc0 = pinf, lc1 = ninf, rc0 = pinf, rc1 = ninf;
            int i = first, j = first + n - 1;
            while (i <= j) {
                f4 mn = F4LOAD(refs[i].mn), mx = F4LOAD(refs[i].mx), c = F4ADD(mn, mx);
                int ix[4]; REF_BINS(c, lo, k, nb, ix);
                if (ix[axis] <= split) { lc0 = F4MIN(lc0, c); lc1 = F4MAX(lc1, c); i++; }
                else {
                    rc0 = F4MIN(rc0, c); rc1 = F4MAX(rc1, c);
                    f4 jm = F4LOAD(refs[j].mn), jM = F4LOAD(refs[j].mx);
                    F4STORE(refs[i].mn, jm); F4STORE(refs[i].mx, jM); F4STORE(refs[j].mn, mn); F4STORE(refs[j].mx, mx);
                    j--;
                }
            }
            mid = i;
            if (mid == first || mid == first + n) axis = -1;
            else {
                f4 a0 = pinf, a1 = ninf, b0 = pinf, b1 = ninf;
                for (int q = 0; q <= split; q++) { a0 = F4MIN(a0, bmn[axis][q]); a1 = F4MAX(a1, bmx[axis][q]); }
                for (int q = split + 1; q < nb; q++) { b0 = F4MIN(b0, bmn[axis][q]); b1 = F4MAX(b1, bmx[axis][q]); }
                tl.gmn = a0; tl.gmx = a1; tl.cmn = lc0; tl.cmx = lc1;
                tr.gmn = b0; tr.gmx = b1; tr.cmn = rc0; tr.cmx = rc1;
            }
        }
        if (axis < 0) { /* identical centroids or depth cap: split the range in the middle */
            mid = first + n / 2;
            range_bounds(refs, first, mid - first, &tl.gmn, &tl.gmx, &tl.cmn, &tl.cmx);
            range_bounds(refs, mid, first + n - mid, &tr.gmn, &tr.gmx, &tr.cmn, &tr.cmx);
        }
        int l = alloc_pair(tc);
        nd = &B->nodes[t.node]; nd->left = l; nd->count = 0;
        tl.node = l; tl.first = first; tl.n = mid - first; tl.depth = t.depth + 1;
        tr.node = l + 1; tr.first = mid; tr.n = first + n - mid; tr.depth = t.depth + 1;
        if (!(tr.n > PAR_MIN && B->nthreads > 1 && try_push(B, &tr))) build_node(tc, tr);
        t = tl;
    }
}

static void *build_worker(void *arg) {
    Builder *B = arg; TCtx tc = {B, 0, 0};
    pthread_mutex_lock(&B->mu);
    for (;;) {
        while (B->qn == 0 && B->active > 0) pthread_cond_wait(&B->cv, &B->mu);
        if (B->qn == 0) break;
        int bi = 0;
        for (int i = 1; i < B->qn; i++) if (B->q[i].n > B->q[bi].n) bi = i; /* largest subtree first */
        Task t = B->q[bi]; B->q[bi] = B->q[--B->qn]; B->active++;
        pthread_mutex_unlock(&B->mu);
        build_node(&tc, t);
        pthread_mutex_lock(&B->mu);
        B->active--;
        if (B->active == 0 && B->qn == 0) pthread_cond_broadcast(&B->cv);
    }
    pthread_mutex_unlock(&B->mu);
    return NULL;
}

/* ------------------------------------------------------------------------------------------------------------
 * collapse BVH2 -> BVH8
 * ------------------------------------------------------------------------------------------------------------ */
typedef struct { BVH *bvh; const B2 *n2; const Ref *refs; const Scene *sc; } Col;

static inline float b2area(const B2 *n) { float x = n->mx[0] - n->mn[0], y = n->mx[1] - n->mn[1], z = n->mx[2] - n->mn[2]; return x * y + y * z + z * x; }

static uint32_t emit_leaf(Col *c, const B2 *leaf) {
    int bi = c->bvh->nblocks++; T8 *blk = &c->bvh->blocks[bi];
    memset(blk, 0, sizeof(T8));
    for (int i = 0; i < 8; i++) blk->id[i] = -1;
    const Scene *sc = c->sc;
    for (int i = 0; i < leaf->count && i < 8; i++) {
        int t = REF_ID(c->refs[leaf->left + i]);
        for (int v = 0; v < 3; v++) {
            v3 p = sc->P[sc->tri[3 * t + v]];
            blk->v[3 * v][i] = p.x; blk->v[3 * v + 1][i] = p.y; blk->v[3 * v + 2][i] = p.z;
        }
        blk->id[i] = t;
        float em = 0;
        for (int k = 0; k < 3; k++) {
            em = fmaxf(em, fabsf(blk->v[3 + k][i] - blk->v[k][i])); em = fmaxf(em, fabsf(blk->v[6 + k][i] - blk->v[k][i])); em = fmaxf(em, fabsf(blk->v[6 + k][i] - blk->v[3 + k][i]));
        }
        blk->emax[i] = em;
    }
    return LEAF | (uint32_t)bi;
}

static void set_child_bounds(N8 *o, int i, const B2 *s) {
    if (s) { for (int a = 0; a < 3; a++) { o->b[2 * a][i] = s->mn[a]; o->b[2 * a + 1][i] = s->mx[a]; } }
    else { for (int a = 0; a < 3; a++) { o->b[2 * a][i] = SP_INF; o->b[2 * a + 1][i] = -SP_INF; } o->child[i] = 0; }
}

static void collapse(Col *c, int n2, int out, int depth) {
    const B2 *N = c->n2; int ch[8], nc = 2;
    ch[0] = N[n2].left; ch[1] = ch[0] + 1;
    while (nc < 8) {
        int bi = -1; float ba = -1;
        for (int i = 0; i < nc; i++) if (N[ch[i]].count == 0) { float a = b2area(&N[ch[i]]); if (a > ba) { ba = a; bi = i; } }
        if (bi < 0) break;
        int l = N[ch[bi]].left; ch[bi] = l; ch[nc++] = l + 1;
    }
    N8 *o = &c->bvh->nodes[out];
    if (depth > c->bvh->depth) c->bvh->depth = depth;
    for (int i = 0; i < 8; i++) set_child_bounds(o, i, i < nc ? &N[ch[i]] : NULL);
    for (int i = 0; i < nc; i++) o->child[i] = N[ch[i]].count ? emit_leaf(c, &N[ch[i]]) : (uint32_t)c->bvh->nnodes++;
    for (int i = 0; i < nc; i++) if (!N[ch[i]].count) collapse(c, ch[i], (int)o->child[i], depth + 1);
}

static void *alloc64(size_t bytes) {
    bytes = (bytes + 63) & ~(size_t)63; if (bytes == 0) bytes = 64;
    void *p = NULL;
    if (posix_memalign(&p, 64, bytes)) return NULL;
    return p;
}

void sp_bvh_build(Scene *sc) {
    double t0 = sp_now();
    BVH *b = calloc(1, sizeof(BVH));
    sc->bvh = b;
    int nt = sc->nt;
    if (nt <= 0 || !sc->P || !sc->tri) return;
    Ref *refs = alloc64(sizeof(Ref) * (size_t)(nt + 1));
    if (!refs) { fprintf(stderr, "setpiece: bvh: out of memory\n"); return; }
    int n = 0, dropped = 0;
    for (int t = 0; t < nt; t++) {
        v3 p0 = sc->P[sc->tri[3 * t]], p1 = sc->P[sc->tri[3 * t + 1]], p2 = sc->P[sc->tri[3 * t + 2]];
        v3 mn = v3min(p0, v3min(p1, p2)), mx = v3max(p0, v3max(p1, p2));
        double e1[3] = {(double)p1.x - p0.x, (double)p1.y - p0.y, (double)p1.z - p0.z}, e2[3] = {(double)p2.x - p0.x, (double)p2.y - p0.y, (double)p2.z - p0.z};
        double cx = e1[1] * e2[2] - e1[2] * e2[1], cy = e1[2] * e2[0] - e1[0] * e2[2], cz = e1[0] * e2[1] - e1[1] * e2[0];
        int ok = mn.x > -1e29f && mn.y > -1e29f && mn.z > -1e29f && mx.x < 1e29f && mx.y < 1e29f && mx.z < 1e29f && (cx * cx + cy * cy + cz * cz) > 0.0;
        if (!ok) { dropped++; continue; } /* degenerate or non-finite: can never be hit */
        Ref *r = &refs[n++];
        r->mn[0] = mn.x; r->mn[1] = mn.y; r->mn[2] = mn.z; r->id = t | 0x40000000;
        r->mx[0] = mx.x; r->mx[1] = mx.y; r->mx[2] = mx.z; r->pad = 0;
    }
    b->ntris = n;
    if (n == 0) { free(refs); return; }

    int nth = (int)sysconf(_SC_NPROCESSORS_ONLN);
    if (sc->rs.threads > 0 && sc->rs.threads < nth) nth = sc->rs.threads;
    if (getenv("SETPIECE_BVH_THREADS")) nth = atoi(getenv("SETPIECE_BVH_THREADS"));
    if (nth < 1) nth = 1;
    if (nth > 16) nth = 16;
    if (n < 4 * PAR_MIN) nth = 1;

    Builder *B = calloc(1, sizeof(Builder));
    size_t cap = (size_t)2 * n + (size_t)CHUNK * (nth + 1) + 16;
    B->refs = refs; B->nodes = malloc(sizeof(B2) * cap); B->nthreads = nth;
    if (!B->nodes) { fprintf(stderr, "setpiece: bvh: out of memory\n"); free(refs); free(B); b->ntris = 0; return; }
    atomic_init(&B->nnodes, 2);
    pthread_mutex_init(&B->mu, NULL); pthread_cond_init(&B->cv, NULL);
    Task root; root.node = 0; root.first = 0; root.n = n; root.depth = 0;
    range_bounds(refs, 0, n, &root.gmn, &root.gmx, &root.cmn, &root.cmx);
    { float t4[4]; F4STORE(t4, root.gmn); memcpy(b->bmin, t4, 12); F4STORE(t4, root.gmx); memcpy(b->bmax, t4, 12); }
    B->q[B->qn++] = root;
    pthread_t th[16]; int started = 0;
    for (int i = 1; i < nth; i++) if (pthread_create(&th[started], NULL, build_worker, B) == 0) started++;
    build_worker(B);
    for (int i = 0; i < started; i++) pthread_join(th[i], NULL);
    double t1 = sp_now();

    int n2 = atomic_load(&B->nnodes);
    b->nodes = alloc64(sizeof(N8) * (size_t)(n2 / 2 + 2));
    b->blocks = alloc64(sizeof(T8) * (size_t)(n2 / 2 + 2));
    if (!b->nodes || !b->blocks) { fprintf(stderr, "setpiece: bvh: out of memory\n"); b->nnodes = 0; b->ntris = 0; free(B->nodes); free(refs); free(B); return; }
    Col c = {b, B->nodes, refs, sc};
    b->nnodes = 1;
    if (B->nodes[0].count) { /* tiny scene: the root itself is a leaf */
        N8 *o = &b->nodes[0];
        for (int i = 0; i < 8; i++) set_child_bounds(o, i, i == 0 ? &B->nodes[0] : NULL);
        o->child[0] = emit_leaf(&c, &B->nodes[0]);
    } else collapse(&c, 0, 0, 1);
    if (b->depth * 7 + 16 > STACK) fprintf(stderr, "setpiece: bvh: unexpected tree depth %d\n", b->depth);
    pthread_mutex_destroy(&B->mu); pthread_cond_destroy(&B->cv);
    free(B->nodes); free(refs); free(B);
    if (getenv("SETPIECE_BVH_VERBOSE"))
        fprintf(stderr, "setpiece: bvh: %d tris (%d degenerate dropped), %d nodes8, %d leaf blocks (%.2f tris/block), depth %d, %.1f MB, sah %.3fs + collapse %.3fs, %d thread(s)\n",
                n, dropped, b->nnodes, b->nblocks, (double)n / b->nblocks, b->depth,
                (b->nnodes * sizeof(N8) + b->nblocks * sizeof(T8)) / 1048576.0, t1 - t0, sp_now() - t1, nth);
}

/* ------------------------------------------------------------------------------------------------------------
 * kernels: 8 child slabs, 8 triangles.  Two implementations with identical semantics.
 * ------------------------------------------------------------------------------------------------------------ */
/* tol = EDGE_K * eps * |d|_1 * emax * (2*max|v0 - o| + emax) bounds the rounding error of a float edge function.
 * Lanes whose three edge functions are all beyond +-tol are decided in float. Lanes with an edge function inside the
 * band (ray within micrometres of an edge: ~0.1% of leaf visits) are re-evaluated in double by tri1_exact, where the
 * sign is reliable. Without this a ray aimed (to within rounding) at a VERTEX can come out on the outside of every
 * triangle of the fan, because each float edge function is then pure noise; a fixed tolerance instead would fatten
 * silhouettes. */
#define EDGE_K 8.0f

static inline double edge_d(double ex, double ey, double ez, double sx, double sy, double sz, const float *d) {
    return (ey * sz - ez * sy) * (double)d[0] + ((ez * sx - ex * sz) * (double)d[1] + (ex * sy - ey * sx) * (double)d[2]);
}
/* one lane, double precision on the same float origin-relative vertices as the fast path */
static int tri1_exact(const float (*tv)[8], int i, const float *o, const float *d, float tmin, float tmax, float *tt, float *uu, float *vv) {
    double a[3], b[3], c[3];
    for (int k = 0; k < 3; k++) { a[k] = (double)(tv[k][i] - o[k]); b[k] = (double)(tv[3 + k][i] - o[k]); c[k] = (double)(tv[6 + k][i] - o[k]); }
    double U = edge_d(c[0] - a[0], c[1] - a[1], c[2] - a[2], c[0] + a[0], c[1] + a[1], c[2] + a[2], d);
    double V = edge_d(a[0] - b[0], a[1] - b[1], a[2] - b[2], a[0] + b[0], a[1] + b[1], a[2] + b[2], d);
    double W = edge_d(b[0] - c[0], b[1] - c[1], b[2] - c[2], b[0] + c[0], b[1] + c[1], b[2] + c[2], d);
    if (!((U >= 0 && V >= 0 && W >= 0) || (U <= 0 && V <= 0 && W <= 0))) return 0;
    double UVW = U + V + W;
    if (UVW == 0) return 0;
    double da = a[0] * d[0] + a[1] * d[1] + a[2] * d[2], db = b[0] * d[0] + b[1] * d[1] + b[2] * d[2], dc = c[0] * d[0] + c[1] * d[1] + c[2] * d[2];
    double dd = (double)d[0] * d[0] + (double)d[1] * d[1] + (double)d[2] * d[2];
    float x = (float)((W * da + U * db + V * dc) / (UVW * dd));
    if (!(x > tmin && x < tmax)) return 0;
    *tt = x; *uu = (float)(U / UVW); *vv = (float)(V / UVW);
    return 1;
}
#define NEAR_PAD 0.99999964f /* 1 - 3 ulp */
#define FAR_PAD 1.00000036f  /* 1 + 3 ulp */

/* The triangle test decides hit/miss from origin-relative vertices, so its verdict is only exact up to a few ulps of
 * the origin-to-geometry distance. A ray that passes that close to a triangle edge lying on its leaf box (every
 * vertex and every axis-aligned edge does) could be culled by the box while the neighbour's edge test sends it to
 * that very triangle: a crack. So every slab is widened in SPACE by PAD_K ulps of the largest distance from the ray
 * origin to the scene bounds (a few micrometres at metre scale): the box test is then always the more permissive. */
#define PAD_K 24.0f
static inline float ray_pad(const BVH *b, v3 o) {
    float x = fmaxf(fabsf(b->bmin[0] - o.x), fabsf(b->bmax[0] - o.x)), y = fmaxf(fabsf(b->bmin[1] - o.y), fabsf(b->bmax[1] - o.y)), z = fmaxf(fabsf(b->bmin[2] - o.z), fabsf(b->bmax[2] - o.z));
    return (x + y + z) * (PAD_K * FLT_EPSILON);
}
static inline float safe_inv(float d) { return 1.0f / (fabsf(d) > 1e-20f ? d : 1e-20f); }
static inline int ctz32(unsigned m) {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_ctz(m);
#else
    int i = 0; while (!(m & 1)) { m >>= 1; i++; } return i;
#endif
}

#if defined(__AVX2__) || defined(SP_NEON8) /* ---------------- 8-wide kernels: AVX2, or NEON through sp_neon8.h ---------------- */
typedef struct {
    __m256 ox, oy, oz, dx, dy, dz, inx, iny, inz, ifx, ify, ifz, tn0, idd, ktol;
    __m256 onx, ony, onz, ofx, ofy, ofz; /* origin shifted toward / away from the travel direction by the pad */
    int nx, fx, ny, fy, nz, fz; /* rows of N8.b holding the near / far plane per axis */
    float so[3], sd[3];         /* scalar copies for the exact path */
} RayK;

static inline void rayk_init(RayK *r, v3 o, v3 d, float tmin, float pad) {
    float ix = safe_inv(d.x), iy = safe_inv(d.y), iz = safe_inv(d.z);
    float px = ix < 0 ? -pad : pad, py = iy < 0 ? -pad : pad, pz = iz < 0 ? -pad : pad;
    r->onx = _mm256_set1_ps(o.x + px); r->ony = _mm256_set1_ps(o.y + py); r->onz = _mm256_set1_ps(o.z + pz);
    r->ofx = _mm256_set1_ps(o.x - px); r->ofy = _mm256_set1_ps(o.y - py); r->ofz = _mm256_set1_ps(o.z - pz);
    r->so[0] = o.x; r->so[1] = o.y; r->so[2] = o.z; r->sd[0] = d.x; r->sd[1] = d.y; r->sd[2] = d.z;
    r->ox = _mm256_set1_ps(o.x); r->oy = _mm256_set1_ps(o.y); r->oz = _mm256_set1_ps(o.z);
    r->dx = _mm256_set1_ps(d.x); r->dy = _mm256_set1_ps(d.y); r->dz = _mm256_set1_ps(d.z);
    r->inx = _mm256_set1_ps(ix * NEAR_PAD); r->iny = _mm256_set1_ps(iy * NEAR_PAD); r->inz = _mm256_set1_ps(iz * NEAR_PAD);
    r->ifx = _mm256_set1_ps(ix * FAR_PAD); r->ify = _mm256_set1_ps(iy * FAR_PAD); r->ifz = _mm256_set1_ps(iz * FAR_PAD);
    r->tn0 = _mm256_set1_ps(tmin > 0.0f ? tmin : 0.0f);
    r->idd = _mm256_set1_ps(d.x * d.x + d.y * d.y + d.z * d.z);
    r->ktol = _mm256_set1_ps(EDGE_K * FLT_EPSILON * (fabsf(d.x) + fabsf(d.y) + fabsf(d.z)));
    r->nx = ix < 0; r->fx = 1 - r->nx; r->ny = 2 + (iy < 0); r->fy = 5 - r->ny; r->nz = 4 + (iz < 0); r->fz = 9 - r->nz;
}

/* returns the bit mask of children whose box overlaps [tn0, tmax]; dist[i] = entry distance (>= +0) */
static inline unsigned node_hits(const N8 *n, const RayK *r, float tmax, float *dist) {
    __m256 t0 = _mm256_mul_ps(_mm256_sub_ps(_mm256_load_ps(n->b[r->nx]), r->onx), r->inx);
    __m256 t1 = _mm256_mul_ps(_mm256_sub_ps(_mm256_load_ps(n->b[r->ny]), r->ony), r->iny);
    __m256 t2 = _mm256_mul_ps(_mm256_sub_ps(_mm256_load_ps(n->b[r->nz]), r->onz), r->inz);
    __m256 f0 = _mm256_mul_ps(_mm256_sub_ps(_mm256_load_ps(n->b[r->fx]), r->ofx), r->ifx);
    __m256 f1 = _mm256_mul_ps(_mm256_sub_ps(_mm256_load_ps(n->b[r->fy]), r->ofy), r->ify);
    __m256 f2 = _mm256_mul_ps(_mm256_sub_ps(_mm256_load_ps(n->b[r->fz]), r->ofz), r->ifz);
    __m256 tn = _mm256_max_ps(_mm256_max_ps(t0, t1), _mm256_max_ps(t2, r->tn0)); /* operand order keeps +0 over -0 */
    __m256 tf = _mm256_min_ps(_mm256_min_ps(f0, f1), _mm256_min_ps(f2, _mm256_set1_ps(tmax)));
    _mm256_storeu_ps(dist, tn);
    return (unsigned)_mm256_movemask_ps(_mm256_cmp_ps(tn, tf, _CMP_LE_OQ));
}

#if defined(__FMA__) || defined(SP_NEON8)
#define MSUB(a, b, c) _mm256_fmsub_ps((a), (b), (c))
#define MADD(a, b, c) _mm256_fmadd_ps((a), (b), (c))
#else
#define MSUB(a, b, c) _mm256_sub_ps(_mm256_mul_ps((a), (b)), (c))
#define MADD(a, b, c) _mm256_add_ps(_mm256_mul_ps((a), (b)), (c))
#endif
/* dot(cross(e, s), d): negating e negates the result exactly, which is what makes shared edges watertight */
static inline __m256 edge_fn(__m256 ex, __m256 ey, __m256 ez, __m256 sx, __m256 sy, __m256 sz, const RayK *r) {
    __m256 cx = MSUB(ey, sz, _mm256_mul_ps(ez, sy));
    __m256 cy = MSUB(ez, sx, _mm256_mul_ps(ex, sz));
    __m256 cz = MSUB(ex, sy, _mm256_mul_ps(ey, sx));
    return MADD(cx, r->dx, MADD(cy, r->dy, _mm256_mul_ps(cz, r->dz)));
}

typedef struct { __m256 t, U, V, UVW; } TriOut;
/* returns the lanes hit for certain (out filled); *maybe = lanes that need tri1_exact */
static inline unsigned tri8_mask(const T8 *t, const RayK *r, float tmin, float tmax, TriOut *out, unsigned *maybe) {
    __m256 ax = _mm256_sub_ps(_mm256_load_ps(t->v[0]), r->ox), ay = _mm256_sub_ps(_mm256_load_ps(t->v[1]), r->oy), az = _mm256_sub_ps(_mm256_load_ps(t->v[2]), r->oz);
    __m256 bx = _mm256_sub_ps(_mm256_load_ps(t->v[3]), r->ox), by = _mm256_sub_ps(_mm256_load_ps(t->v[4]), r->oy), bz = _mm256_sub_ps(_mm256_load_ps(t->v[5]), r->oz);
    __m256 cx = _mm256_sub_ps(_mm256_load_ps(t->v[6]), r->ox), cy = _mm256_sub_ps(_mm256_load_ps(t->v[7]), r->oy), cz = _mm256_sub_ps(_mm256_load_ps(t->v[8]), r->oz);
    __m256 U = edge_fn(_mm256_sub_ps(cx, ax), _mm256_sub_ps(cy, ay), _mm256_sub_ps(cz, az), _mm256_add_ps(cx, ax), _mm256_add_ps(cy, ay), _mm256_add_ps(cz, az), r);
    __m256 V = edge_fn(_mm256_sub_ps(ax, bx), _mm256_sub_ps(ay, by), _mm256_sub_ps(az, bz), _mm256_add_ps(ax, bx), _mm256_add_ps(ay, by), _mm256_add_ps(az, bz), r);
    __m256 W = edge_fn(_mm256_sub_ps(bx, cx), _mm256_sub_ps(by, cy), _mm256_sub_ps(bz, cz), _mm256_add_ps(bx, cx), _mm256_add_ps(by, cy), _mm256_add_ps(bz, cz), r);
    __m256 UVW = _mm256_add_ps(_mm256_add_ps(U, V), W);
    const __m256 absmask = _mm256_castsi256_ps(_mm256_set1_epi32(0x7fffffff)), zero = _mm256_setzero_ps();
    __m256 em = _mm256_load_ps(t->emax);
    __m256 amax = _mm256_max_ps(_mm256_and_ps(ax, absmask), _mm256_max_ps(_mm256_and_ps(ay, absmask), _mm256_and_ps(az, absmask)));
    __m256 eps = _mm256_mul_ps(_mm256_mul_ps(em, r->ktol), _mm256_add_ps(_mm256_add_ps(amax, amax), em));
    __m256 mn = _mm256_min_ps(U, _mm256_min_ps(V, W)), mx = _mm256_max_ps(U, _mm256_max_ps(V, W));
    __m256 neps = _mm256_sub_ps(zero, eps);
    unsigned cand = (unsigned)_mm256_movemask_ps(_mm256_or_ps(_mm256_cmp_ps(mn, neps, _CMP_GE_OQ), _mm256_cmp_ps(mx, eps, _CMP_LE_OQ)));
    *maybe = 0;
    if (!cand) return 0;
    __m256 valid = _mm256_or_ps(_mm256_cmp_ps(mn, eps, _CMP_GE_OQ), _mm256_cmp_ps(mx, neps, _CMP_LE_OQ));
    *maybe = cand & ~(unsigned)_mm256_movemask_ps(valid);
    valid = _mm256_and_ps(valid, _mm256_cmp_ps(UVW, zero, _CMP_NEQ_OQ));
    /* t from the barycentric hit point: t = dot(W*a + U*b + V*c, d) / (UVW * dot(d,d)) */
    __m256 da = MADD(ax, r->dx, MADD(ay, r->dy, _mm256_mul_ps(az, r->dz)));
    __m256 db = MADD(bx, r->dx, MADD(by, r->dy, _mm256_mul_ps(bz, r->dz)));
    __m256 dc = MADD(cx, r->dx, MADD(cy, r->dy, _mm256_mul_ps(cz, r->dz)));
    __m256 T = MADD(W, da, MADD(U, db, _mm256_mul_ps(V, dc)));
    __m256 tt = _mm256_div_ps(T, _mm256_mul_ps(UVW, r->idd));
    valid = _mm256_and_ps(valid, _mm256_and_ps(_mm256_cmp_ps(tt, _mm256_set1_ps(tmin), _CMP_GT_OQ), _mm256_cmp_ps(tt, _mm256_set1_ps(tmax), _CMP_LT_OQ)));
    out->t = tt; out->U = U; out->V = V; out->UVW = UVW;
    return (unsigned)_mm256_movemask_ps(valid);
}

static inline int leaf_closest(const T8 *t, const RayK *r, float tmin, float *tmax, Hit *hit) {
    TriOut o; unsigned maybe, m = tri8_mask(t, r, tmin, *tmax, &o, &maybe);
    if (!(m | maybe)) return 0;
    float ts[8], us[8], vs[8], ws[8];
    if (m) { _mm256_storeu_ps(ts, o.t); _mm256_storeu_ps(us, o.U); _mm256_storeu_ps(vs, o.V); _mm256_storeu_ps(ws, o.UVW); }
    while (maybe) {
        int i = ctz32(maybe); maybe &= maybe - 1;
        if (tri1_exact(t->v, i, r->so, r->sd, tmin, *tmax, &ts[i], &us[i], &vs[i])) { ws[i] = 1.0f; m |= 1u << i; }
    }
    if (!m) return 0;
    int best = ctz32(m); m &= m - 1;
    while (m) { int i = ctz32(m); m &= m - 1; if (ts[i] < ts[best]) best = i; }
    float inv = 1.0f / ws[best], u = us[best] * inv, v = vs[best] * inv;
    u = u < 0 ? 0 : (u > 1 ? 1 : u); v = v < 0 ? 0 : (v > 1 - u ? 1 - u : v);
    hit->t = ts[best]; hit->tri = t->id[best]; hit->bu = u; hit->bv = v;
    *tmax = ts[best];
    return 1;
}
static inline int leaf_any(const T8 *t, const RayK *r, float tmin, float tmax) {
    TriOut o; unsigned maybe;
    if (tri8_mask(t, r, tmin, tmax, &o, &maybe)) return 1;
    while (maybe) { int i = ctz32(maybe); maybe &= maybe - 1; float x, u, v; if (tri1_exact(t->v, i, r->so, r->sd, tmin, tmax, &x, &u, &v)) return 1; }
    return 0;
}

#else /* ---------------- portable scalar kernels ---------------- */
typedef struct { float o[3], on[3], of[3], d[3], in[3], ifr[3], tn0, idd, ktol; int nr[3], fr[3]; } RayK;

static inline void rayk_init(RayK *r, v3 o, v3 d, float tmin, float pad) {
    float iv[3] = {safe_inv(d.x), safe_inv(d.y), safe_inv(d.z)};
    r->o[0] = o.x; r->o[1] = o.y; r->o[2] = o.z; r->d[0] = d.x; r->d[1] = d.y; r->d[2] = d.z;
    for (int a = 0; a < 3; a++) { float p = iv[a] < 0 ? -pad : pad; r->on[a] = r->o[a] + p; r->of[a] = r->o[a] - p; r->in[a] = iv[a] * NEAR_PAD; r->ifr[a] = iv[a] * FAR_PAD; r->nr[a] = 2 * a + (iv[a] < 0); r->fr[a] = 2 * a + !(iv[a] < 0); }
    r->tn0 = tmin > 0.0f ? tmin : 0.0f;
    r->idd = d.x * d.x + d.y * d.y + d.z * d.z;
    r->ktol = EDGE_K * FLT_EPSILON * (fabsf(d.x) + fabsf(d.y) + fabsf(d.z));
}

static inline unsigned node_hits(const N8 *n, const RayK *r, float tmax, float *dist) {
    unsigned m = 0;
    for (int i = 0; i < 8; i++) {
        float tn = r->tn0, tf = tmax;
        for (int a = 0; a < 3; a++) {
            float t0 = (n->b[r->nr[a]][i] - r->on[a]) * r->in[a], t1 = (n->b[r->fr[a]][i] - r->of[a]) * r->ifr[a];
            if (t0 > tn) tn = t0;
            if (t1 < tf) tf = t1;
        }
        dist[i] = tn;
        m |= (unsigned)(tn <= tf) << i;
    }
    return m;
}

static inline float edge_fn(const float *e, const float *s, const float *d) {
    float cx = e[1] * s[2] - e[2] * s[1], cy = e[2] * s[0] - e[0] * s[2], cz = e[0] * s[1] - e[1] * s[0];
    return cx * d[0] + (cy * d[1] + cz * d[2]);
}
/* one lane; same formulation as the AVX2 kernel */
static inline int tri1(const T8 *t, int i, const RayK *r, float tmin, float tmax, float *tt, float *uu, float *vv) {
    float a[3], b[3], c[3], e[3], s[3];
    for (int k = 0; k < 3; k++) { a[k] = t->v[k][i] - r->o[k]; b[k] = t->v[3 + k][i] - r->o[k]; c[k] = t->v[6 + k][i] - r->o[k]; }
    for (int k = 0; k < 3; k++) { e[k] = c[k] - a[k]; s[k] = c[k] + a[k]; }
    float U = edge_fn(e, s, r->d);
    for (int k = 0; k < 3; k++) { e[k] = a[k] - b[k]; s[k] = a[k] + b[k]; }
    float V = edge_fn(e, s, r->d);
    for (int k = 0; k < 3; k++) { e[k] = b[k] - c[k]; s[k] = b[k] + c[k]; }
    float W = edge_fn(e, s, r->d);
    float UVW = U + V + W, amax = fmaxf(fabsf(a[0]), fmaxf(fabsf(a[1]), fabsf(a[2])));
    float eps = t->emax[i] * r->ktol * (amax + amax + t->emax[i]);
    float mn = U < V ? (U < W ? U : W) : (V < W ? V : W), mx = U > V ? (U > W ? U : W) : (V > W ? V : W);
    if (!(mn >= -eps || mx <= eps)) return 0;
    if (!(mn >= eps || mx <= -eps)) return tri1_exact(t->v, i, r->o, r->d, tmin, tmax, tt, uu, vv);
    if (UVW == 0.0f) return 0;
    float da = a[0] * r->d[0] + (a[1] * r->d[1] + a[2] * r->d[2]), db = b[0] * r->d[0] + (b[1] * r->d[1] + b[2] * r->d[2]), dc = c[0] * r->d[0] + (c[1] * r->d[1] + c[2] * r->d[2]);
    float T = W * da + (U * db + V * dc), x = T / (UVW * r->idd);
    if (!(x > tmin && x < tmax)) return 0;
    *tt = x; *uu = U / UVW; *vv = V / UVW;
    return 1;
}
static inline int leaf_closest(const T8 *t, const RayK *r, float tmin, float *tmax, Hit *hit) {
    int found = 0;
    for (int i = 0; i < 8 && t->id[i] >= 0; i++) {
        float x, u, v;
        if (tri1(t, i, r, tmin, *tmax, &x, &u, &v)) {
            u = u < 0 ? 0 : (u > 1 ? 1 : u); v = v < 0 ? 0 : (v > 1 - u ? 1 - u : v);
            hit->t = x; hit->tri = t->id[i]; hit->bu = u; hit->bv = v; *tmax = x; found = 1;
        }
    }
    return found;
}
static inline int leaf_any(const T8 *t, const RayK *r, float tmin, float tmax) {
    for (int i = 0; i < 8 && t->id[i] >= 0; i++) { float x, u, v; if (tri1(t, i, r, tmin, tmax, &x, &u, &v)) return 1; }
    return 0;
}
#endif

/* ------------------------------------------------------------------------------------------------------------
 * traversal
 * ------------------------------------------------------------------------------------------------------------ */
static inline uint32_t f2u(float f) { uint32_t u; memcpy(&u, &f, 4); return u; }
static inline float u2f(uint32_t u) { float f; memcpy(&f, &u, 4); return f; }
/* tests: a ray with a NaN/Inf origin or direction (camera at infinity, degenerate light, NaN transform) makes every slab
 * test "hit", including the empty child slots, so traversal walked garbage child links and overflowed the stack
 * (segfault; found by tests/fuzz_scene.py raw_1e999). Such a ray hits nothing. Bit test: immune to -ffast-math folding. */
static inline int ray_finite(v3 o, v3 d) { float s = o.x + o.y + o.z + d.x + d.y + d.z; return (f2u(s) & 0x7f800000u) != 0x7f800000u; }

int sp_intersect(const Scene *sc, const Ray *ray, Hit *hit) {
    const BVH *b = sc->bvh;
    if (!b || b->ntris == 0) return 0;
    const float tmin = ray->tmin; float tmax = ray->tmax;
    if (!(tmax > tmin)) return 0;
    if (!ray_finite(ray->o, ray->d)) return 0;
    RayK rk; rayk_init(&rk, ray->o, ray->d, tmin, ray_pad(b, ray->o));
    const N8 *nodes = b->nodes; const T8 *blocks = b->blocks;
    uint64_t stack[STACK]; int sp = 0, found = 0; /* entry = entry-distance bits << 32 | child ref; distances are >= +0 so they order as integers */
    uint32_t cur = 0;
    float dist[8];
    for (;;) {
        const N8 *n = &nodes[cur];
        unsigned m = node_hits(n, &rk, tmax, dist);
        if (m) {
            if ((m & (m - 1)) == 0) { /* single child */
                uint32_t c = n->child[ctz32(m)];
                if (!(c & LEAF)) { cur = c; continue; }
                found |= leaf_closest(&blocks[c & ~LEAF], &rk, tmin, &tmax, hit);
            } else {
                int base = sp;
                do { int i = ctz32(m); m &= m - 1; stack[sp++] = ((uint64_t)f2u(dist[i]) << 32) | n->child[i]; } while (m);
                for (int i = base + 1; i < sp; i++) { /* insertion sort, farthest first so the nearest is popped first */
                    uint64_t e = stack[i]; int j = i - 1;
                    while (j >= base && stack[j] < e) { stack[j + 1] = stack[j]; j--; }
                    stack[j + 1] = e;
                }
            }
        }
        for (;;) {
            if (sp == 0) return found;
            uint64_t e = stack[--sp];
            if (u2f((uint32_t)(e >> 32)) > tmax) continue;
            uint32_t c = (uint32_t)e;
            if (c & LEAF) { found |= leaf_closest(&blocks[c & ~LEAF], &rk, tmin, &tmax, hit); continue; }
            cur = c; break;
        }
    }
}

int sp_occluded(const Scene *sc, v3 o, v3 d, float tmax) {
    const BVH *b = sc->bvh;
    if (!b || b->ntris == 0) return 0;
    const float tmin = 1e-6f;
    if (!(tmax > tmin)) return 0;
    if (!ray_finite(o, d)) return 0;
    RayK rk; rayk_init(&rk, o, d, tmin, ray_pad(b, o));
    const N8 *nodes = b->nodes; const T8 *blocks = b->blocks;
    uint32_t stack[STACK]; int sp = 0;
    uint32_t cur = 0;
    float dist[8];
    for (;;) {
        const N8 *n = &nodes[cur];
        unsigned m = node_hits(n, &rk, tmax, dist);
        int have = 0;
        while (m) {
            int i = ctz32(m); m &= m - 1;
            uint32_t c = n->child[i];
            if (c & LEAF) { if (leaf_any(&blocks[c & ~LEAF], &rk, tmin, tmax)) return 1; }
            else { if (have) stack[sp++] = cur; cur = c; have = 1; }
        }
        if (!have) { if (sp == 0) return 0; cur = stack[--sp]; }
    }
}
