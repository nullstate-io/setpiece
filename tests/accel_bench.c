/* accel_bench.c - speed + correctness of core/bvh.c against the original scalar BVH2 (tests/accel_baseline_bvh.c).
 *
 *   tests/accel_run.sh [model.glb | synth:NTRIS] ...        builds and runs this
 *
 * Ray sets (single thread, best of --reps runs):
 *   camera   coherent pinhole rays, 1000 x 1000, model fills the frame
 *   random   incoherent chords through the bounding sphere
 *   bounce   cosine-distributed rays leaving the camera hit points (what a path tracer mostly fires)
 *   shadow   sp_occluded on the bounce rays (unbounded) and with a short tmax (ambient-occlusion like)
 * Correctness: every ray of every set is compared (hit, tri, t) with the baseline; rays that disagree are
 * re-traced by brute force in double precision to see who is right. Plus: tmin stepping, occluded vs intersect,
 * rays aimed exactly at shared edges and vertices (leak test).
 */
#include "../core/setpiece.h"
#include <time.h>

void base_bvh_build(Scene *sc);
int base_intersect(const Scene *sc, const Ray *ray, Hit *hit);
int base_occluded(const Scene *sc, v3 o, v3 d, float tmax);

static double now(void) { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return ts.tv_sec + ts.tv_nsec * 1e-9; }
/* ray timing uses the CPU time of this thread, so that being descheduled on a busy machine does not count against
   either implementation (set ACCEL_WALL=1 for wall-clock) */
static int g_wall = 0;
static double cpu(void) { if (g_wall) return now(); struct timespec ts; clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts); return ts.tv_sec + ts.tv_nsec * 1e-9; }
static double pcpu(void) { struct timespec ts; clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &ts); return ts.tv_sec + ts.tv_nsec * 1e-9; }
static int g_nu = 0, g_nvr = 0;
static uint64_t g_s = 0x9E3779B97F4A7C15ull;
static float frnd(void) { g_s ^= g_s << 13; g_s ^= g_s >> 7; g_s ^= g_s << 17; return (float)((g_s >> 40) * (1.0 / 16777216.0)); }
static v3 rnd_sphere(void) { float z = 1 - 2 * frnd(), r = sqrtf(fmaxf(0, 1 - z * z)), p = 2 * SP_PI * frnd(); return V3(r * cosf(p), r * sinf(p), z); }

/* closed displaced sphere, ~ntris triangles: stands in for a dense sculpted mesh */
static void synth(Scene *sc, int ntris) {
    int nu = (int)sqrt(ntris / 2.0), nvr = nu; if (nu < 4) nu = nvr = 4;
    sc->nv = nu * (nvr - 1) + 2; sc->nt = 2 * nu * (nvr - 2) + 2 * nu;
    sc->P = malloc(sizeof(v3) * (size_t)sc->nv); sc->tri = malloc(sizeof(int) * 3 * (size_t)sc->nt);
    int k = 0;
    for (int j = 1; j < nvr; j++) for (int i = 0; i < nu; i++) {
        float th = SP_PI * j / nvr, ph = 2 * SP_PI * i / nu;
        v3 d = V3(sinf(th) * cosf(ph), sinf(th) * sinf(ph), cosf(th));
        float r = 1 + 0.08f * sinf(9 * d.x + 2) * sinf(11 * d.y) * sinf(7 * d.z + 1) + 0.01f * sinf(83 * d.x) * sinf(97 * d.y + 1) * sinf(71 * d.z) + 0.002f * sinf(400 * d.x * d.y + 300 * d.z);
        sc->P[k++] = v3scale(d, r);
    }
    int top = k; sc->P[k++] = V3(0, 0, 1); int bot = k; sc->P[k++] = V3(0, 0, -1);
    int t = 0;
    for (int j = 0; j < nvr - 2; j++) for (int i = 0; i < nu; i++) {
        int a = j * nu + i, b = j * nu + (i + 1) % nu, c = a + nu, d = b + nu;
        sc->tri[3 * t] = a; sc->tri[3 * t + 1] = c; sc->tri[3 * t + 2] = b; t++;
        sc->tri[3 * t] = b; sc->tri[3 * t + 1] = c; sc->tri[3 * t + 2] = d; t++;
    }
    for (int i = 0; i < nu; i++) {
        int a = i, b = (i + 1) % nu; sc->tri[3 * t] = top; sc->tri[3 * t + 1] = a; sc->tri[3 * t + 2] = b; t++;
        a = (nvr - 2) * nu + i; b = (nvr - 2) * nu + (i + 1) % nu; sc->tri[3 * t] = bot; sc->tri[3 * t + 1] = b; sc->tri[3 * t + 2] = a; t++;
    }
    sc->nt = t; g_nu = nu; g_nvr = nvr;
    sc->bmin = v3s(SP_INF); sc->bmax = v3s(-SP_INF);
    for (int i = 0; i < sc->nv; i++) { sc->bmin = v3min(sc->bmin, sc->P[i]); sc->bmax = v3max(sc->bmax, sc->P[i]); }
}

/* brute force reference in double precision; returns closest t (or -1) */
static double brute(const Scene *sc, const Ray *r, int *tri_out) {
    double best = r->tmax; int bt = -1;
    double ox = r->o.x, oy = r->o.y, oz = r->o.z, dx = r->d.x, dy = r->d.y, dz = r->d.z;
    for (int t = 0; t < sc->nt; t++) {
        v3 a = sc->P[sc->tri[3 * t]], b = sc->P[sc->tri[3 * t + 1]], c = sc->P[sc->tri[3 * t + 2]];
        double e1x = (double)b.x - a.x, e1y = (double)b.y - a.y, e1z = (double)b.z - a.z, e2x = (double)c.x - a.x, e2y = (double)c.y - a.y, e2z = (double)c.z - a.z;
        double px = dy * e2z - dz * e2y, py = dz * e2x - dx * e2z, pz = dx * e2y - dy * e2x;
        double det = e1x * px + e1y * py + e1z * pz; if (det == 0) continue;
        double inv = 1 / det, sx = ox - a.x, sy = oy - a.y, sz = oz - a.z;
        double u = (sx * px + sy * py + sz * pz) * inv; if (u < 0 || u > 1) continue;
        double qx = sy * e1z - sz * e1y, qy = sz * e1x - sx * e1z, qz = sx * e1y - sy * e1x;
        double v = (dx * qx + dy * qy + dz * qz) * inv; if (v < 0 || u + v > 1) continue;
        double tt = (e2x * qx + e2y * qy + e2z * qz) * inv;
        if (tt > r->tmin && tt < best) { best = tt; bt = t; }
    }
    *tri_out = bt; return bt >= 0 ? best : -1;
}

/* every crossing along the ray (t > tmin), sorted, by brute force in double */
static int cmp_d(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return x < y ? -1 : x > y; }
static int brute_all(const Scene *sc, const Ray *r, double *out, int cap) {
    int n = 0; double ox = r->o.x, oy = r->o.y, oz = r->o.z, dx = r->d.x, dy = r->d.y, dz = r->d.z;
    for (int t = 0; t < sc->nt && n < cap; t++) {
        v3 a = sc->P[sc->tri[3 * t]], b = sc->P[sc->tri[3 * t + 1]], c = sc->P[sc->tri[3 * t + 2]];
        double e1x = (double)b.x - a.x, e1y = (double)b.y - a.y, e1z = (double)b.z - a.z, e2x = (double)c.x - a.x, e2y = (double)c.y - a.y, e2z = (double)c.z - a.z;
        double px = dy * e2z - dz * e2y, py = dz * e2x - dx * e2z, pz = dx * e2y - dy * e2x;
        double det = e1x * px + e1y * py + e1z * pz; if (det == 0) continue;
        double inv = 1 / det, sx = ox - a.x, sy = oy - a.y, sz = oz - a.z;
        double u = (sx * px + sy * py + sz * pz) * inv; if (u < 0 || u > 1) continue;
        double qx = sy * e1z - sz * e1y, qy = sz * e1x - sx * e1z, qz = sx * e1y - sy * e1x;
        double v = (dx * qx + dy * qy + dz * qz) * inv; if (v < 0 || u + v > 1) continue;
        double tt = (e2x * qx + e2y * qy + e2z * qz) * inv;
        if (tt > r->tmin && tt < r->tmax) out[n++] = tt;
    }
    qsort(out, (size_t)n, sizeof(double), cmp_d);
    return n;
}

typedef int (*isect_fn)(const Scene *, const Ray *, Hit *);
typedef int (*occ_fn)(const Scene *, v3, v3, float);

static double time_isect(isect_fn f, const Scene *sc, const Ray *rays, int n, int reps, Hit *hits, int *found) {
    double best = 1e30;
    for (int r = 0; r < reps; r++) {
        double t0 = cpu();
        for (int i = 0; i < n; i++) found[i] = f(sc, &rays[i], &hits[i]);
        double dt = cpu() - t0; if (dt < best) best = dt;
    }
    return n / best * 1e-6;
}
static double time_occ(occ_fn f, const Scene *sc, const Ray *rays, int n, int reps, float tmax, int *found) {
    double best = 1e30;
    for (int r = 0; r < reps; r++) {
        double t0 = cpu();
        for (int i = 0; i < n; i++) found[i] = f(sc, rays[i].o, rays[i].d, tmax);
        double dt = cpu() - t0; if (dt < best) best = dt;
    }
    return n / best * 1e-6;
}

typedef struct { long same, tie, tdiff, hitmiss, verified, new_right, base_right, neither; double max_rel; } Cmp;
static void compare(const Scene *sc, const Ray *rays, int n, const Hit *hb, const int *fb, const Hit *hn, const int *fn, float scale, Cmp *c) {
    for (int i = 0; i < n; i++) {
        int bad = 0;
        if (!fb[i] && !fn[i]) { c->same++; continue; }
        if (fb[i] && fn[i]) {
            double dt = fabs((double)hb[i].t - hn[i].t), rel = dt / fmax(hn[i].t, 1e-3 * scale);
            if (hb[i].tri == hn[i].tri) { c->same++; if (rel > c->max_rel) c->max_rel = rel; if (rel > 1e-3) { c->tdiff++; bad = 1; } }
            else if (rel <= 2e-5) c->tie++;
            else { c->tdiff++; bad = 1; }
        } else { c->hitmiss++; bad = 1; }
        if (bad && c->verified < 400) {
            int rt; double t = brute(sc, &rays[i], &rt); c->verified++;
            double tol = 2e-5 * fmax(t, 1e-3 * scale);
            int nr = (t < 0) ? !fn[i] : (fn[i] && fabs(hn[i].t - t) <= tol), br = (t < 0) ? !fb[i] : (fb[i] && fabs(hb[i].t - t) <= tol);
            if (nr && !br) c->new_right++; else if (br && !nr) c->base_right++; else if (!nr && !br) c->neither++;
        }
    }
}
static void print_cmp(const char *name, int n, const Cmp *c) {
    printf("  check %-7s %d rays: identical %ld, tie (other tri, same t) %ld, t differs %ld, hit/miss differs %ld (max rel dt on same tri %.1e)\n",
           name, n, c->same, c->tie, c->tdiff, c->hitmiss, c->max_rel);
    if (c->verified) printf("        of %ld disagreements re-traced by double-precision brute force: new right %ld, baseline right %ld, both off (grazing) %ld, both within tol %ld\n",
                            c->verified, c->new_right, c->base_right, c->neither, c->verified - c->new_right - c->base_right - c->neither);
}

int main(int argc, char **argv) {
    const char *model = argc > 1 ? argv[1] : "synth:2000000";
    int reps = 5, do_base = 1, N = 1000000;
    for (int i = 2; i < argc; i++) {
        if (!strcmp(argv[i], "--reps") && i + 1 < argc) reps = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--rays") && i + 1 < argc) N = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--no-base")) do_base = 0;
    }
    Scene *sc = calloc(1, sizeof(Scene));
    int is_synth = !strncmp(model, "synth:", 6);
    if (is_synth) synth(sc, atoi(model + 6));
    else { m34 id = m34_identity(); if (!sp_mesh_load_glb(sc, model, &id, NULL)) { fprintf(stderr, "cannot load %s\n", model); return 1; } sp_mesh_finalize(sc); }
    v3 ctr = v3scale(v3add(sc->bmin, sc->bmax), 0.5f); float diag = v3len(v3sub(sc->bmax, sc->bmin));
    printf("== %s: %d triangles, diagonal %.4g m\n", model, sc->nt, diag);

    Scene sb = *sc, sn = *sc;
    double t0, c0, tb_build = 0, tn_build[3] = {0, 0, 0}, cn_build[3] = {0, 0, 0};
    g_wall = getenv("ACCEL_WALL") != NULL;
    if (do_base) { t0 = now(); base_bvh_build(&sb); tb_build = now() - t0; }
    const char *thr[3] = {"1", "2", "2"};
    for (int k = 0; k < 3; k++) { /* 1 thread, then 2 threads twice (keep the better) */
        setenv("SETPIECE_BVH_THREADS", thr[k], 1); if (k == 2) setenv("SETPIECE_BVH_VERBOSE", "1", 1);
        Scene tmp = *sc; t0 = now(); c0 = pcpu(); sp_bvh_build(&tmp); tn_build[k] = now() - t0; cn_build[k] = pcpu() - c0;
        if (k == 2) sn = tmp; /* earlier builds are leaked on purpose: no destroy call in the contract */
    }
    if (tn_build[2] < tn_build[1]) tn_build[1] = tn_build[2];
    printf("  build (wall): baseline %.3f s | new 1 thread %.3f s, 2 threads %.3f s   (cpu seconds used by the 2-thread build: %.3f)\n", tb_build, tn_build[0], tn_build[1], cn_build[2]);

    /* ---- ray sets ---- */
    int side = (int)sqrt((double)N); int nc = side * side;
    Ray *cam = malloc(sizeof(Ray) * (size_t)nc), *rr = malloc(sizeof(Ray) * (size_t)N), *bo = malloc(sizeof(Ray) * (size_t)nc);
    v3 eye = v3add(ctr, v3scale(v3norm(V3(0.9f, -1.3f, 0.6f)), diag * 1.1f)), fwd = v3norm(v3sub(ctr, eye));
    v3 right = v3norm(v3cross(fwd, V3(0, 0, 1))), up = v3cross(right, fwd); float th = 0.5f / 1.1f;
    for (int y = 0; y < side; y++) for (int x = 0; x < side; x++) {
        float sx = ((x + 0.5f) / side * 2 - 1) * th, sy = (1 - (y + 0.5f) / side * 2) * th;
        Ray *r = &cam[y * side + x]; r->o = eye; r->d = v3norm(v3add(fwd, v3add(v3scale(right, sx), v3scale(up, sy)))); r->tmin = 0; r->tmax = SP_INF;
    }
    for (int i = 0; i < N; i++) {
        v3 a = v3add(ctr, v3scale(rnd_sphere(), diag * 0.6f)), b = v3add(ctr, v3scale(rnd_sphere(), diag * 0.35f * cbrtf(frnd())));
        rr[i].o = a; rr[i].d = v3norm(v3sub(b, a)); rr[i].tmin = 0; rr[i].tmax = SP_INF;
    }
    Hit *hb = malloc(sizeof(Hit) * (size_t)N), *hn = malloc(sizeof(Hit) * (size_t)N); int *fb = calloc((size_t)N, sizeof(int)), *fn = calloc((size_t)N, sizeof(int));
    isect_fn fnew = sp_intersect; occ_fn onew = sp_occluded;

    double mb, mn; Cmp c;
    printf("  %-28s %10s %10s %8s\n", g_wall ? "Mrays/s 1 thread (wall)" : "Mrays/s 1 thread (cpu time)", "baseline", "new", "speedup");
    mn = time_isect(fnew, &sn, cam, nc, reps, hn, fn);
    mb = do_base ? time_isect(base_intersect, &sb, cam, nc, reps, hb, fb) : 0;
    long camhits = 0; for (int i = 0; i < nc; i++) camhits += fn[i];
    printf("  %-28s %10.2f %10.2f %7.2fx   (%.0f%% of rays hit)\n", "camera (coherent) closest", mb, mn, mb > 0 ? mn / mb : 0, 100.0 * camhits / nc);
    Cmp ccam; memset(&ccam, 0, sizeof ccam); if (do_base) compare(sc, cam, nc, hb, fb, hn, fn, diag, &ccam);
    /* bounce rays from the camera hits */
    int nbo = 0;
    for (int i = 0; i < nc; i++) if (fn[i]) {
        int t = hn[i].tri; v3 a = sc->P[sc->tri[3 * t]], b = sc->P[sc->tri[3 * t + 1]], cc = sc->P[sc->tri[3 * t + 2]];
        v3 ng = v3norm(v3cross(v3sub(b, a), v3sub(cc, a))); if (v3dot(ng, cam[i].d) > 0) ng = v3neg(ng);
        float w = 1 - hn[i].bu - hn[i].bv; v3 P = v3add(v3add(v3scale(a, w), v3scale(b, hn[i].bu)), v3scale(cc, hn[i].bv));
        v3 tt, bb; sp_onb(ng, &tt, &bb);
        float u1 = frnd(), u2 = frnd(), rad = sqrtf(u1), phi = 2 * SP_PI * u2; v3 l = V3(rad * cosf(phi), rad * sinf(phi), sqrtf(fmaxf(0, 1 - u1)));
        Ray *r = &bo[nbo++]; r->o = v3madd(P, ng, 1e-5f * diag); r->d = v3norm(sp_to_world(l, tt, bb, ng)); r->tmin = 0; r->tmax = SP_INF;
    }
    mn = time_isect(fnew, &sn, rr, N, reps, hn, fn);
    mb = do_base ? time_isect(base_intersect, &sb, rr, N, reps, hb, fb) : 0;
    long rh = 0; for (int i = 0; i < N; i++) rh += fn[i];
    printf("  %-28s %10.2f %10.2f %7.2fx   (%.0f%% of rays hit)\n", "random (incoherent) closest", mb, mn, mb > 0 ? mn / mb : 0, 100.0 * rh / N);
    Cmp crnd; memset(&crnd, 0, sizeof crnd); if (do_base) compare(sc, rr, N, hb, fb, hn, fn, diag, &crnd);
    Cmp cbo; memset(&cbo, 0, sizeof cbo); long occ_mis = 0, occ_self = 0;
    if (nbo > 0) {
        mn = time_isect(fnew, &sn, bo, nbo, reps, hn, fn);
        mb = do_base ? time_isect(base_intersect, &sb, bo, nbo, reps, hb, fb) : 0;
        long h = 0; for (int i = 0; i < nbo; i++) h += fn[i];
        printf("  %-28s %10.2f %10.2f %7.2fx   (%.0f%% of rays hit)\n", "bounce (diffuse) closest", mb, mn, mb > 0 ? mn / mb : 0, 100.0 * h / nbo);
        if (do_base) compare(sc, bo, nbo, hb, fb, hn, fn, diag, &cbo);
        int *ob = calloc((size_t)nbo, sizeof(int)), *on = calloc((size_t)nbo, sizeof(int));
        mn = time_occ(onew, &sn, bo, nbo, reps, SP_INF, on);
        mb = do_base ? time_occ(base_occluded, &sb, bo, nbo, reps, SP_INF, ob) : 0;
        h = 0; for (int i = 0; i < nbo; i++) { h += on[i]; if (do_base && on[i] != ob[i]) occ_mis++; }
        /* occluded must agree exactly with intersect(tmin = 1e-6) of the same structure */
        for (int i = 0; i < nbo; i++) { Ray r = bo[i]; r.tmin = 1e-6f; Hit hh; if (sp_intersect(&sn, &r, &hh) != on[i]) occ_self++; }
        printf("  %-28s %10.2f %10.2f %7.2fx   (%.0f%% occluded)\n", "bounce shadow (any hit)", mb, mn, mb > 0 ? mn / mb : 0, 100.0 * h / nbo);
        mn = time_occ(onew, &sn, bo, nbo, reps, 0.05f * diag, on);
        mb = do_base ? time_occ(base_occluded, &sb, bo, nbo, reps, 0.05f * diag, ob) : 0;
        h = 0; for (int i = 0; i < nbo; i++) { h += on[i]; if (do_base && on[i] != ob[i]) occ_mis++; }
        printf("  %-28s %10.2f %10.2f %7.2fx   (%.0f%% occluded)\n", "short shadow (tmax 5% diag)", mb, mn, mb > 0 ? mn / mb : 0, 100.0 * h / nbo);
        free(ob); free(on);
    }
    if (do_base) {
        print_cmp("camera", nc, &ccam); print_cmp("random", N, &crnd); print_cmp("bounce", nbo, &cbo);
        printf("  check occluded: %ld of %d differ from baseline (2 tmax settings); %ld differ from own sp_intersect(tmin=1e-6)  [must be 0]\n", occ_mis, 2 * nbo, occ_self);
        (void)c;
    }

    /* ---- tmin stepping: walk through every surface along a ray by raising tmin to the last t. Where the two
       implementations count differently, look for the cause: a pair of surfaces closer together than float can
       separate (coincident faces: either may or may not be reported after the other), else ask brute force. ---- */
    {
        long nrays = N < 20000 ? N : 20000, same = 0, hits_b = 0, hits_n = 0, order_bad = 0, coincident = 0, unexplained = 0, bf = 0, bf_new = 0, bf_base = 0;
        static float sb_t[260], sn_t[260];
        for (long i = 0; i < nrays; i++) {
            Ray r = rr[i]; int cb = 0, cn = 0; Hit h;
            for (int k = 0; k < 256; k++) { if (!sp_intersect(&sn, &r, &h)) break; if (!(h.t > r.tmin) || !(h.t < r.tmax)) order_bad++; r.tmin = h.t; sn_t[cn++] = h.t; }
            if (do_base) { r = rr[i]; for (int k = 0; k < 256; k++) { if (!base_intersect(&sb, &r, &h)) break; r.tmin = h.t; sb_t[cb++] = h.t; } }
            hits_b += cb; hits_n += cn; same += cb == cn;
            if (do_base && cb != cn) {
                /* reference: all crossings by brute force in double, merged when closer than 1e-5 relative */
                if (sc->nt <= 500000 && bf < 300) {
                    static double all[4096]; int total = brute_all(sc, &rr[i], all, 4096), distinct = 0;
                    for (int k = 0; k < total; k++) if (k == 0 || all[k] - all[k - 1] > 1e-5 * all[k]) distinct++;
                    bf++;
                    if (total != distinct) coincident++; else { unexplained++; if (cn == distinct) bf_new++; else if (cb == distinct) bf_base++; }
                }
            }
        }
        printf("  check tmin stepping: %ld rays, surfaces crossed: baseline %ld, new %ld; rays with equal count %ld; t outside (tmin,tmax): %ld  [must be 0]\n", nrays, hits_b, hits_n, same, order_bad);
        if (bf) printf("        of %ld rays with unequal counts re-traced by brute force: %ld cross exactly coincident surfaces (either may be reported once or twice: ambiguous); %ld do not: new matches reference on %ld, baseline on %ld\n", bf, coincident, unexplained, bf_new, bf_base);
    }
    /* ---- leak test: rays aimed exactly at points on triangle edges and at vertices. On a closed mesh every such
       ray must hit something no farther than the target (a miss = a crack between two triangles). ---- */
    {
        long n = 400000, leak_b = 0, leak_n = 0;
        for (long i = 0; i < n; i++) {
            int t = (int)(frnd() * sc->nt) % sc->nt, e = (int)(frnd() * 3) % 3;
            v3 a = sc->P[sc->tri[3 * t + e]], b = sc->P[sc->tri[3 * t + (e + 1) % 3]];
            float s = (i & 3) == 0 ? 0.0f : frnd();
            v3 p = v3lerp(a, b, s);
            v3 o = v3add(ctr, v3scale(rnd_sphere(), diag * 0.7f));
            Ray r; r.o = o; float dist = v3len(v3sub(p, o)); r.d = v3scale(v3sub(p, o), 1 / dist); r.tmin = 0; r.tmax = dist * 1.001f + 1e-4f * diag; Hit h;
            if (!sp_intersect(&sn, &r, &h)) leak_n++;
            if (do_base && !base_intersect(&sb, &r, &h)) leak_b++;
        }
        printf("  check leaks: %ld rays aimed at edge points / vertices: missed by baseline %ld, by new %ld%s\n", n, leak_b, leak_n,
               "  (informational: silhouette edges and open borders legitimately miss)");
    }
    /* ---- strict leak test (synthetic closed mesh only): aim at the interior of an edge shared by two triangles, or at
       a vertex, only when ALL triangles around the target face the ray the same way (so the target is not on the
       silhouette). Then geometry covers a full neighbourhood of the target and a miss is a genuine crack. ---- */
    if (is_synth) {
        long n = 2000000, tested = 0, leak_b = 0, leak_n = 0, leak_nv = 0, leak_bv = 0; int nu = g_nu, nvr = g_nvr;
        for (long it = 0; it < n; it++) {
            int j = (int)(frnd() * (nvr - 2)) % (nvr - 2), i = (int)(frnd() * nu) % nu;
            v3 o = v3add(ctr, v3scale(rnd_sphere(), diag * 0.7f)), p; int ok = 1, cnt = 0, vid = -1;
            int tl[8], ntl = 0;
            if (it & 1) { /* edge b-c shared by the two triangles of cell (j,i) */
                int t0i = 2 * (j * nu + i); tl[ntl++] = t0i; tl[ntl++] = t0i + 1;
                v3 b = sc->P[sc->tri[3 * t0i + 2]], c = sc->P[sc->tri[3 * t0i + 1]]; p = v3lerp(b, c, 0.02f + 0.96f * frnd());
            } else { /* vertex (j,i): all incident triangles of the four cells around it */
                vid = j * nu + i; p = sc->P[vid];
                for (int dj = -1; dj <= 0; dj++) for (int di = -1; di <= 0; di++) {
                    int jj = j + dj, ii = (i + di + nu) % nu; if (jj < 0 || jj > nvr - 3) { ok = 0; continue; }
                    tl[ntl++] = 2 * (jj * nu + ii); tl[ntl++] = 2 * (jj * nu + ii) + 1;
                }
            }
            if (!ok) continue;
            float dist = v3len(v3sub(p, o)); v3 d = v3scale(v3sub(p, o), 1 / dist); int sgn = 0;
            for (int k = 0; k < ntl && ok; k++) {
                const int *ix = &sc->tri[3 * tl[k]];
                if (vid >= 0 && ix[0] != vid && ix[1] != vid && ix[2] != vid) continue;
                v3 nn = v3norm(v3cross(v3sub(sc->P[ix[1]], sc->P[ix[0]]), v3sub(sc->P[ix[2]], sc->P[ix[0]]))); float cs = v3dot(nn, d);
                if (fabsf(cs) < 0.02f) ok = 0; else { int sg = cs > 0 ? 1 : -1; if (sgn && sg != sgn) ok = 0; sgn = sg; cnt++; }
            }
            if (!ok || cnt < 2) continue;
            tested++;
            Ray r; r.o = o; r.d = d; r.tmin = 0; r.tmax = dist * 1.001f + 1e-4f * diag; Hit h;
            if (!sp_intersect(&sn, &r, &h)) { leak_n++; leak_nv += vid >= 0; }
            if (do_base && !base_intersect(&sb, &r, &h)) { leak_b++; leak_bv += vid >= 0; }
        }
        printf("  check cracks: %ld rays aimed exactly at shared edges / vertices (non-silhouette): leaked through baseline %ld (%ld at vertices), new %ld (%ld at vertices)  [new must be 0]\n", tested, leak_b, leak_bv, leak_n, leak_nv);
    }
    return 0;
}
