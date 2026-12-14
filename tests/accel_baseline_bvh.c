/* bvh.c - binned-SAH BVH2 over all scene triangles. Owner may replace internals freely (wide BVH, SIMD, Embree
 * backend...) as long as sp_bvh_build / sp_intersect / sp_occluded keep their contracts. */
#include "setpiece.h"

typedef struct { float bmin[3]; int left; float bmax[3]; int count; } Node; /* count>0: leaf, left = first tri slot */
typedef struct { v3 v0, e1, e2; int id; } PTri;
typedef struct { Node *nodes; int nnodes; PTri *tris; int ntris; } BVH;

typedef struct { v3 bmin, bmax, c; int id; } Ref;

static inline float area(v3 mn, v3 mx) { v3 d = v3sub(mx, mn); return d.x * d.y + d.y * d.z + d.z * d.x; }
static inline float axis(v3 v, int a) { return a == 0 ? v.x : (a == 1 ? v.y : v.z); }

static int build(BVH *b, Ref *refs, int first, int n) {
    int ni = b->nnodes++;
    v3 mn = v3s(SP_INF), mx = v3s(-SP_INF), cmn = v3s(SP_INF), cmx = v3s(-SP_INF);
    for (int i = first; i < first + n; i++) { mn = v3min(mn, refs[i].bmin); mx = v3max(mx, refs[i].bmax); cmn = v3min(cmn, refs[i].c); cmx = v3max(cmx, refs[i].c); }
    Node *nd = &b->nodes[ni];
    nd->bmin[0] = mn.x; nd->bmin[1] = mn.y; nd->bmin[2] = mn.z; nd->bmax[0] = mx.x; nd->bmax[1] = mx.y; nd->bmax[2] = mx.z;
    if (n <= 4) { nd->left = first; nd->count = n; return ni; }
    enum { NB = 16 };
    int best_axis = -1, best_split = 0; float best = SP_INF;
    for (int a = 0; a < 3; a++) {
        float lo = axis(cmn, a), hi = axis(cmx, a);
        if (hi - lo < 1e-9f) continue;
        v3 bmn[NB], bmx[NB]; int cnt[NB];
        for (int i = 0; i < NB; i++) { bmn[i] = v3s(SP_INF); bmx[i] = v3s(-SP_INF); cnt[i] = 0; }
        float k = NB * 0.9999f / (hi - lo);
        for (int i = first; i < first + n; i++) { int bi = (int)((axis(refs[i].c, a) - lo) * k); cnt[bi]++; bmn[bi] = v3min(bmn[bi], refs[i].bmin); bmx[bi] = v3max(bmx[bi], refs[i].bmax); }
        float ra[NB]; v3 rmn = v3s(SP_INF), rmx = v3s(-SP_INF); int rc = 0; int rcnt[NB];
        for (int i = NB - 1; i > 0; i--) { rmn = v3min(rmn, bmn[i]); rmx = v3max(rmx, bmx[i]); rc += cnt[i]; ra[i] = area(rmn, rmx); rcnt[i] = rc; }
        v3 lmn = v3s(SP_INF), lmx = v3s(-SP_INF); int lc = 0;
        for (int i = 0; i < NB - 1; i++) {
            lmn = v3min(lmn, bmn[i]); lmx = v3max(lmx, bmx[i]); lc += cnt[i];
            if (lc == 0 || rcnt[i + 1] == 0) continue;
            float cost = area(lmn, lmx) * lc + ra[i + 1] * rcnt[i + 1];
            if (cost < best) { best = cost; best_axis = a; best_split = i; }
        }
    }
    int mid;
    if (best_axis < 0 || (best >= area(mn, mx) * n && n <= 8)) {
        if (n <= 8) { nd->left = first; nd->count = n; return ni; }
        mid = first + n / 2; /* degenerate: median split */
    } else {
        float lo = axis(cmn, best_axis), hi = axis(cmx, best_axis), k = NB * 0.9999f / (hi - lo);
        int i = first, j = first + n - 1;
        while (i <= j) {
            if ((int)((axis(refs[i].c, best_axis) - lo) * k) <= best_split) i++;
            else { Ref t = refs[i]; refs[i] = refs[j]; refs[j] = t; j--; }
        }
        mid = i;
        if (mid == first || mid == first + n) mid = first + n / 2;
    }
    int l = build(b, refs, first, mid - first);
    int r = build(b, refs, mid, first + n - mid);
    (void)l;
    b->nodes[ni].left = r; /* left child is always ni+1; store right child */
    b->nodes[ni].count = 0;
    return ni;
}

void sp_bvh_build(Scene *sc) {
    BVH *b = calloc(1, sizeof(BVH));
    int n = sc->nt;
    Ref *refs = malloc(sizeof(Ref) * (size_t)(n + 1));
    for (int t = 0; t < n; t++) {
        v3 p0 = sc->P[sc->tri[3 * t]], p1 = sc->P[sc->tri[3 * t + 1]], p2 = sc->P[sc->tri[3 * t + 2]];
        refs[t].bmin = v3min(p0, v3min(p1, p2)); refs[t].bmax = v3max(p0, v3max(p1, p2));
        refs[t].c = v3scale(v3add(refs[t].bmin, refs[t].bmax), 0.5f); refs[t].id = t;
    }
    b->nodes = malloc(sizeof(Node) * (size_t)(2 * n + 2));
    if (n > 0) build(b, refs, 0, n);
    b->tris = malloc(sizeof(PTri) * (size_t)(n + 1)); b->ntris = n;
    for (int i = 0; i < n; i++) {
        int t = refs[i].id; v3 p0 = sc->P[sc->tri[3 * t]];
        b->tris[i].v0 = p0; b->tris[i].e1 = v3sub(sc->P[sc->tri[3 * t + 1]], p0); b->tris[i].e2 = v3sub(sc->P[sc->tri[3 * t + 2]], p0); b->tris[i].id = t;
    }
    free(refs);
    sc->bvh = b;
}

static inline int slab(const Node *n, v3 o, v3 inv, float tmax, float *tnear) {
    float t0 = (n->bmin[0] - o.x) * inv.x, t1 = (n->bmax[0] - o.x) * inv.x;
    float tmin = fminf(t0, t1), tmx = fmaxf(t0, t1);
    t0 = (n->bmin[1] - o.y) * inv.y; t1 = (n->bmax[1] - o.y) * inv.y;
    tmin = fmaxf(tmin, fminf(t0, t1)); tmx = fminf(tmx, fmaxf(t0, t1));
    t0 = (n->bmin[2] - o.z) * inv.z; t1 = (n->bmax[2] - o.z) * inv.z;
    tmin = fmaxf(tmin, fminf(t0, t1)); tmx = fminf(tmx, fmaxf(t0, t1));
    *tnear = tmin;
    return tmx >= fmaxf(tmin, 0.0f) && tmin < tmax;
}

static inline int tri_hit(const PTri *tr, v3 o, v3 d, float tmin, float tmax, float *t, float *u, float *v) {
    v3 p = v3cross(d, tr->e2); float det = v3dot(tr->e1, p);
    if (fabsf(det) < 1e-20f) return 0;
    float inv = 1.0f / det; v3 s = v3sub(o, tr->v0);
    float uu = v3dot(s, p) * inv; if (uu < 0 || uu > 1) return 0;
    v3 q = v3cross(s, tr->e1);
    float vv = v3dot(d, q) * inv; if (vv < 0 || uu + vv > 1) return 0;
    float tt = v3dot(tr->e2, q) * inv; if (tt <= tmin || tt >= tmax) return 0;
    *t = tt; *u = uu; *v = vv; return 1;
}

int sp_intersect(const Scene *sc, const Ray *ray, Hit *hit) {
    const BVH *b = sc->bvh;
    if (!b || b->ntris == 0) return 0;
    v3 o = ray->o, d = ray->d;
    v3 inv = V3(1.0f / (fabsf(d.x) > 1e-20f ? d.x : 1e-20f), 1.0f / (fabsf(d.y) > 1e-20f ? d.y : 1e-20f), 1.0f / (fabsf(d.z) > 1e-20f ? d.z : 1e-20f));
    float tmax = ray->tmax; int found = 0;
    int stack[64], sp = 0; stack[sp++] = 0;
    float tn;
    if (!slab(&b->nodes[0], o, inv, tmax, &tn)) return 0;
    while (sp) {
        const Node *n = &b->nodes[stack[--sp]];
        for (;;) {
            if (n->count) {
                for (int i = n->left; i < n->left + n->count; i++) {
                    float t, u, v;
                    if (tri_hit(&b->tris[i], o, d, ray->tmin, tmax, &t, &u, &v)) { tmax = t; hit->t = t; hit->bu = u; hit->bv = v; hit->tri = b->tris[i].id; found = 1; }
                }
                break;
            }
            int li = (int)(n - b->nodes) + 1, ri = n->left;
            float tl, tr; int hl = slab(&b->nodes[li], o, inv, tmax, &tl), hr = slab(&b->nodes[ri], o, inv, tmax, &tr);
            if (hl && hr) { if (tl < tr) { stack[sp++] = ri; n = &b->nodes[li]; } else { stack[sp++] = li; n = &b->nodes[ri]; } }
            else if (hl) n = &b->nodes[li];
            else if (hr) n = &b->nodes[ri];
            else break;
        }
    }
    return found;
}

int sp_occluded(const Scene *sc, v3 o, v3 d, float tmax) {
    const BVH *b = sc->bvh;
    if (!b || b->ntris == 0) return 0;
    v3 inv = V3(1.0f / (fabsf(d.x) > 1e-20f ? d.x : 1e-20f), 1.0f / (fabsf(d.y) > 1e-20f ? d.y : 1e-20f), 1.0f / (fabsf(d.z) > 1e-20f ? d.z : 1e-20f));
    int stack[64], sp = 0; stack[sp++] = 0; float tn;
    while (sp) {
        const Node *n = &b->nodes[stack[--sp]];
        if (!slab(n, o, inv, tmax, &tn)) continue;
        if (n->count) {
            for (int i = n->left; i < n->left + n->count; i++) { float t, u, v; if (tri_hit(&b->tris[i], o, d, 1e-6f, tmax, &t, &u, &v)) return 1; }
        } else { stack[sp++] = n->left; stack[sp++] = (int)(n - b->nodes) + 1; }
    }
    return 0;
}
