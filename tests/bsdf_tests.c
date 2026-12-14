/* bsdf_tests.c - standalone verification of core/bsdf.c (run tests/bsdf_run_tests.sh).
 * (a) white-furnace energy per lobe and for combined materials, (b) sample/eval/pdf consistency (weight == f/pdf,
 * mean weight == integral of eval, integral of pdf == sampling success rate, chi-square of the sampled histogram
 * against the pdf), (c) reciprocity of the reflection lobes, (d) thin-film numbers, (e) robustness fuzz,
 * (f) subsurface energy on a plane and a thin slab (analytic stub geometry). Exit code 0 = all checks passed. */
#include "../core/setpiece.h"

/* ---- stub geometry for sp_sss_sample: plane z=0 (tri 0), optional second plane z=-g_slab (tri 1) ---- */
static float g_slab = 0;
static int g_tri_obj[2] = {0, 0}; static v3 g_tri_ng[2];
int sp_intersect(const Scene *sc, const Ray *ray, Hit *hit) {
    (void)sc; float best = ray->tmax; int found = 0;
    for (int k = 0; k < (g_slab > 0 ? 2 : 1); k++) {
        float z = k ? -g_slab : 0.0f; if (fabsf(ray->d.z) < 1e-9f) continue;
        float t = (z - ray->o.z) / ray->d.z;
        if (t > ray->tmin && t < best) { best = t; hit->t = t; hit->tri = k; hit->bu = hit->bv = 0; found = 1; }
    }
    return found;
}
void sp_hit_finish(const Scene *sc, const Ray *ray, Hit *hit) {
    (void)sc; hit->P = v3madd(ray->o, ray->d, hit->t); hit->Ng = hit->Ns = g_tri_ng[hit->tri]; hit->obj = 0; hit->mat = 0;
    hit->wo = v3neg(ray->d); hit->front = 1; hit->Po = hit->P;
}

static int g_fail = 0;
#define CHECK(cond, ...) do { if (!(cond)) { g_fail++; printf("  FAIL: "); printf(__VA_ARGS__); printf("\n"); } } while (0)

static MatSample mat_default(void) {
    MatSample m; memset(&m, 0, sizeof m);
    m.base = V3(0.8f, 0.8f, 0.8f); m.roughness = 0.5f; m.specular = 1; m.specular_tint = V3(1, 1, 1); m.ior = 1.5f;
    m.clearcoat_roughness = 0.03f; m.sheen_tint = V3(1, 1, 1); m.sheen_roughness = 0.5f; m.sss_radius = V3(0.01f, 0.01f, 0.01f);
    m.thin_film_ior = 1.38f; m.opacity = 1; m.aniso_dir = V3(1, 0, 0); m.N = V3(0, 0, 1);
    return m;
}
static Hit hit_at(float mu, float phi) {
    Hit h; memset(&h, 0, sizeof h); float s = sqrtf(fmaxf(0.0f, 1 - mu * mu));
    h.Ng = h.Ns = V3(0, 0, 1); h.wo = V3(s * cosf(phi), s * sinf(phi), mu); h.front = 1; return h;
}
typedef struct { v3 total, refl, trans; float maxw; double fail; } Furnace;
static Furnace furnace(const MatSample *ms, const Hit *h, int n, uint64_t seed) {
    RNG rng; rng_seed(&rng, seed, 7); Furnace F; memset(&F, 0, sizeof F); double a[9] = {0};
    for (int i = 0; i < n; i++) {
        BsdfSample bs; if (!sp_bsdf_sample(ms, h, &rng, &bs)) { F.fail += 1.0 / n; continue; }
        int tr = (bs.flags & SP_LOBE_TRANSMIT) != 0; double *p = tr ? a + 6 : a + 3;
        p[0] += bs.weight.x; p[1] += bs.weight.y; p[2] += bs.weight.z;
        if (v3maxc(bs.weight) > F.maxw) F.maxw = v3maxc(bs.weight);
        if (!v3finite(bs.weight) || !v3finite(bs.wi)) { g_fail++; printf("  FAIL: non-finite sample\n"); }
    }
    F.refl = V3((float)(a[3] / n), (float)(a[4] / n), (float)(a[5] / n)); F.trans = V3((float)(a[6] / n), (float)(a[7] / n), (float)(a[8] / n));
    F.total = v3add(F.refl, F.trans); return F;
}

static const float MUS[] = {1.0f, 0.8f, 0.5f, 0.2f, 0.05f};
static const float ROUGH[] = {0.0f, 0.1f, 0.3f, 0.5f, 0.75f, 1.0f};

/* (a) furnace over roughness x angle; expect lo <= energy <= hi */
static void test_furnace(const char *name, MatSample m, float lo, float hi) {
    float emin = 1e9f, emax = -1e9f, wmax = 0;
    for (unsigned r = 0; r < sizeof ROUGH / sizeof *ROUGH; r++) for (unsigned a = 0; a < sizeof MUS / sizeof *MUS; a++) {
        m.roughness = ROUGH[r]; Hit h = hit_at(MUS[a], 0.3f);
        Furnace F = furnace(&m, &h, 40000, 100 + r * 10 + a);
        float e = v3maxc(F.total), el = fminf(F.total.x, fminf(F.total.y, F.total.z));
        emax = fmaxf(emax, e); emin = fminf(emin, el); wmax = fmaxf(wmax, F.maxw);
        CHECK(e <= hi && el >= lo, "%s rough %.2f mu %.2f energy [%.4f %.4f %.4f] outside [%.3f, %.3f]", name, ROUGH[r], MUS[a], F.total.x, F.total.y, F.total.z, lo, hi);
    }
    printf("furnace %-34s energy min %.4f max %.4f   max sample weight %.2f\n", name, emin, emax, wmax);
}

/* (b) consistency for one configuration */
static void test_consistency(const char *name, const MatSample *ms, float mu) {
    Hit h = hit_at(mu, 0.7f); RNG rng; rng_seed(&rng, 4242, 3);
    enum { NB_T = 8, NB_P = 16, N = 300000 };
    static double hist[NB_T][NB_P], pint[NB_T][NB_P];
    memset(hist, 0, sizeof hist); memset(pint, 0, sizeof pint);
    double wsum[3] = {0}, maxrel = 0; int nok = 0;
    for (int i = 0; i < N; i++) {
        BsdfSample bs; if (!sp_bsdf_sample(ms, &h, &rng, &bs)) continue;
        if (bs.flags & SP_LOBE_SPECULAR) continue;
        nok++; wsum[0] += bs.weight.x; wsum[1] += bs.weight.y; wsum[2] += bs.weight.z;
        float pdf; v3 f = sp_bsdf_eval(ms, &h, bs.wi, &pdf);
        double rel = fabs(pdf - bs.pdf) / fmax(bs.pdf, 1e-9); if (rel > maxrel) maxrel = rel;
        for (int c = 0; c < 3; c++) { float fw = (&f.x)[c] / pdf, w = (&bs.weight.x)[c]; rel = fabs(fw - w) / fmax(w, 1e-3); if (rel > maxrel) maxrel = rel; }
        int it = (int)(bs.wi.z * NB_T); if (it >= NB_T) it = NB_T - 1; if (it < 0) it = 0;
        float ph = atan2f(bs.wi.y, bs.wi.x); if (ph < 0) ph += 2 * SP_PI; int ip = (int)(ph / (2 * SP_PI) * NB_P); if (ip >= NB_P) ip = NB_P - 1;
        hist[it][ip] += 1;
    }
    /* integrate eval and pdf with stratified uniform-solid-angle quadrature (uniform in cos theta and phi) */
    double fint[3] = {0}, ptot = 0; int QT = 512, QP = 1024; double dw = 2 * SP_PI / ((double)QT * QP);
    for (int a = 0; a < QT; a++) for (int b = 0; b < QP; b++) {
        float z = (a + 0.5f) / QT, ph = (b + 0.5f) / QP * 2 * SP_PI, s = sqrtf(1 - z * z); v3 wi = V3(s * cosf(ph), s * sinf(ph), z);
        float pdf; v3 f = sp_bsdf_eval(ms, &h, wi, &pdf);
        fint[0] += f.x * dw; fint[1] += f.y * dw; fint[2] += f.z * dw; ptot += pdf * dw;
        pint[a * NB_T / QT][b * NB_P / QP] += pdf * dw;
    }
    double chi2 = 0; int dof = 0;
    for (int a = 0; a < NB_T; a++) for (int b = 0; b < NB_P; b++) { double e = pint[a][b] * N; if (e > 20) { chi2 += (hist[a][b] - e) * (hist[a][b] - e) / e; dof++; } }
    double mw[3] = {wsum[0] / N, wsum[1] / N, wsum[2] / N}, erel = 0;
    for (int c = 0; c < 3; c++) { double r = fabs(mw[c] - fint[c]) / fmax(fint[c], 1e-3); if (r > erel) erel = r; }
    printf("consistency %-26s mu %.2f: mean weight %.4f vs integral eval %.4f (rel %.4f) | pdf integral %.4f vs success %.4f | chi2/dof %.2f (%d bins) | sample-vs-eval max rel %.1e\n",
           name, mu, mw[1], fint[1], erel, ptot, (double)nok / N, dof ? chi2 / dof : 0.0, dof, maxrel);
    CHECK(erel < 0.02, "%s: mean weight != integral of eval (%.4f)", name, erel);
    CHECK(fabs(ptot - (double)nok / N) < 0.01, "%s: pdf does not integrate to the sampling success rate", name);
    CHECK(maxrel < 2e-3, "%s: sample weight/pdf disagree with eval (%.2e)", name, maxrel);
    CHECK(dof == 0 || chi2 / dof < 3.0, "%s: chi-square %.2f", name, chi2 / dof);
}

/* (c) reciprocity: f(wo,wi)/cos_i == f(wi,wo)/cos_o */
static void test_reciprocity(const char *name, const MatSample *ms) {
    RNG rng; rng_seed(&rng, 99, 5); double maxrel = 0, mean = 0; int n = 20000;
    for (int i = 0; i < n; i++) {
        v3 a = sp_sample_sphere(rnd(&rng), rnd(&rng)), b = sp_sample_sphere(rnd(&rng), rnd(&rng)); a.z = fabsf(a.z); b.z = fabsf(b.z);
        if (a.z < 0.03f || b.z < 0.03f) { continue; }
        Hit h1 = hit_at(1, 0), h2 = hit_at(1, 0); h1.wo = a; h2.wo = b; float p;
        v3 f1 = v3scale(sp_bsdf_eval(ms, &h1, b, &p), 1 / b.z), f2 = v3scale(sp_bsdf_eval(ms, &h2, a, &p), 1 / a.z);
        for (int c = 0; c < 3; c++) { double x = (&f1.x)[c], y = (&f2.x)[c], r = fabs(x - y) / fmax(fmax(x, y), 1e-4); if (r > maxrel) maxrel = r; mean += r / (3.0 * n); }
    }
    printf("reciprocity %-28s max rel err %.2e  mean %.2e\n", name, maxrel, mean);
    CHECK(maxrel < 5e-3, "%s: not reciprocal (%.3e)", name, maxrel);
}

int main(int argc, char **argv) {
    const char *only = argc > 1 ? argv[1] : "abcdef"; /* optional section filter, e.g. `bsdf_tests ae` */
    g_tri_ng[0] = V3(0, 0, 1); g_tri_ng[1] = V3(0, 0, -1);
    MatSample m;
    if (strchr(only, 'a')) {
    printf("== (a) white furnace ==\n");
    m = mat_default(); m.base = V3(1, 1, 1); m.metallic = 1;                         test_furnace("white metal (GGX + ms)", m, 0.975f, 1.02f);
    m = mat_default(); m.base = V3(1, 1, 1); m.metallic = 1; m.anisotropy = 0.8f;    test_furnace("white metal anisotropic 0.8", m, 0.85f, 1.03f);
    m = mat_default(); m.base = V3(1, 0.77f, 0.34f); m.metallic = 1; m.specular_tint = V3(0.6f, 0.7f, 1.0f); test_furnace("gold, F82 edge tint", m, 0.1f, 1.003f);
    m = mat_default(); m.base = V3(1, 1, 1);                                         test_furnace("white plastic (diffuse+spec)", m, 0.975f, 1.02f);
    m = mat_default(); m.base = V3(1, 1, 1); m.specular = 0;                         test_furnace("white Lambert (specular 0)", m, 0.995f, 1.005f);
    m = mat_default(); m.base = V3(1, 1, 1); m.ior = 2.4f;                           test_furnace("white dielectric ior 2.4", m, 0.97f, 1.02f);
    m = mat_default(); m.base = V3(1, 1, 1); m.clearcoat = 1;                        test_furnace("clearcoat on white plastic", m, 0.75f, 1.005f);
    m = mat_default(); m.base = V3(1, 1, 1); m.metallic = 1; m.clearcoat = 1;        test_furnace("clearcoat on white metal", m, 0.75f, 1.005f);
    m = mat_default(); m.base = V3(1, 1, 1); m.sheen = 1;                            test_furnace("sheen 1 on white plastic", m, 0.85f, 1.005f);
    m = mat_default(); m.base = V3(0, 0, 0); m.specular = 0; m.sheen = 1;            test_furnace("sheen only (black base)", m, 0.0f, 1.0f);
    m = mat_default(); m.base = V3(1, 1, 1); m.transmission = 1;                     test_furnace("clear glass (refl+trans)", m, 0.90f, 1.005f);
    m = mat_default(); m.base = V3(1, 1, 1); m.transmission = 1; m.thin_film = 100;  test_furnace("AR-coated glass (film 100 nm)", m, 0.90f, 1.005f);
    m = mat_default(); m.base = V3(1, 1, 1); m.transmission = 1; m.thin_walled = 1;  test_furnace("thin-walled glass", m, 0.85f, 1.005f);
    m = mat_default(); m.base = V3(1, 1, 1); m.thin_film = 300;                      test_furnace("oil film on white plastic", m, 0.85f, 1.025f);
    m = mat_default(); m.base = V3(1, 1, 1); m.metallic = 1; m.thin_film = 60; m.thin_film_ior = 2.4f; test_furnace("heat-tinted white metal", m, 0.0f, 1.02f);
    m = mat_default(); m.base = V3(1, 1, 1); m.metallic = 0.5f; m.transmission = 0.5f; m.clearcoat = 0.5f; m.sheen = 0.5f; m.anisotropy = 0.5f; m.thin_film = 200;
    test_furnace("everything mixed", m, 0.5f, 1.03f);
    { /* glass seen from inside (exit side): energy conserved including total internal reflection */
        m = mat_default(); m.base = V3(1, 1, 1); m.transmission = 1; float emin = 9, emax = 0;
        for (unsigned r = 0; r < 4; r++) for (unsigned a = 0; a < 5; a++) { m.roughness = ROUGH[r]; Hit h = hit_at(MUS[a], 0.1f); h.front = 0; h.Ng = h.Ns = V3(0, 0, -1);
            Furnace F = furnace(&m, &h, 40000, 900 + r * 8 + a); float e = v3maxc(F.total); if (e < emin) emin = e; if (e > emax) emax = e; }
        printf("furnace %-34s energy min %.4f max %.4f\n", "glass from inside (TIR)", emin, emax); CHECK(emax <= 1.005f && emin > 0.8f, "glass inside energy");
    }
    }
    if (strchr(only, 'd')) { /* smooth glass numbers */
        m = mat_default(); m.base = V3(1, 1, 1); m.transmission = 1; m.roughness = 0; Hit h = hit_at(1, 0);
        Furnace u = furnace(&m, &h, 400000, 1); m.thin_film = 100; Furnace c = furnace(&m, &h, 400000, 2);
        m.thin_film_ior = 1.25f; m.thin_film = 110; Furnace c2 = furnace(&m, &h, 400000, 3);
        printf("== (d) thin film on glass, normal incidence ==\n");
        printf("  uncoated ior 1.5:            R = [%.4f %.4f %.4f]  T = [%.4f %.4f %.4f]\n", u.refl.x, u.refl.y, u.refl.z, u.trans.x, u.trans.y, u.trans.z);
        printf("  MgF2 100 nm (ior 1.38):      R = [%.4f %.4f %.4f]  T = [%.4f %.4f %.4f]\n", c.refl.x, c.refl.y, c.refl.z, c.trans.x, c.trans.y, c.trans.z);
        printf("  multi-coat-like 110 nm 1.25: R = [%.4f %.4f %.4f]  T = [%.4f %.4f %.4f]\n", c2.refl.x, c2.refl.y, c2.refl.z, c2.trans.x, c2.trans.y, c2.trans.z);
        CHECK(fabsf(u.refl.y - 0.04f) < 0.003f, "uncoated glass R != 4%%"); CHECK(c.refl.y < 0.02f && c.refl.y > 0.008f, "MgF2 coating should reflect ~1.4%%");
        CHECK(fabsf(c.total.y - 1) < 0.004f && fabsf(u.total.y - 1) < 0.004f, "glass energy R+T != 1");
        for (int a = 0; a < 3; a++) { float mu[3] = {1.0f, 0.5f, 0.2f}; h = hit_at(mu[a], 0); m.thin_film = 100; m.thin_film_ior = 1.38f; Furnace x = furnace(&m, &h, 300000, 5 + a);
            printf("  MgF2 at cos %.1f: R = [%.4f %.4f %.4f]\n", mu[a], x.refl.x, x.refl.y, x.refl.z); }
        m = mat_default(); m.base = V3(0.56f, 0.57f, 0.58f); m.metallic = 1; m.roughness = 0.2f; m.thin_film_ior = 2.4f;
        for (int d = 0; d <= 4; d++) { m.thin_film = 20.0f + 20 * d; h = hit_at(0.9f, 0); Furnace x = furnace(&m, &h, 200000, 20 + d);
            printf("  steel + oxide %3.0f nm (ior 2.4): R = [%.3f %.3f %.3f]\n", m.thin_film, x.refl.x, x.refl.y, x.refl.z); }
    }
    if (strchr(only, 'b')) {
    printf("== (b) sample / eval / pdf consistency ==\n");
    m = mat_default();                                                    test_consistency("plastic r0.5", &m, 0.7f);
    m = mat_default(); m.metallic = 1; m.roughness = 0.4f;                test_consistency("metal r0.4", &m, 0.5f);
    m = mat_default(); m.metallic = 1; m.roughness = 0.5f; m.anisotropy = 0.7f; m.aniso_dir = V3(0.6f, 0.8f, 0.3f); test_consistency("aniso metal r0.5", &m, 0.6f);
    m = mat_default(); m.metallic = 1; m.roughness = 1.0f; m.base = V3(1, 0.8f, 0.4f); test_consistency("rough gold r1.0", &m, 0.3f);
    m = mat_default(); m.clearcoat = 1; m.clearcoat_roughness = 0.3f; m.sheen = 0.7f; m.sheen_tint = V3(1, 0.5f, 0.3f); test_consistency("coat+sheen plastic", &m, 0.4f);
    m = mat_default(); m.transmission = 1; m.roughness = 0.5f;            test_consistency("frosted glass refl. lobe", &m, 0.5f);
    m = mat_default(); m.thin_film = 400; m.roughness = 0.4f; m.metallic = 0.5f; test_consistency("thin film half-metal", &m, 0.8f);
    m = mat_default(); m.subsurface = 0.7f; m.roughness = 0.35f;          test_consistency("subsurface 0.7 remainder", &m, 0.9f);
    }
    if (strchr(only, 'c')) {
    printf("== (c) reciprocity ==\n");
    m = mat_default();                                                    test_reciprocity("plastic r0.5", &m);
    m = mat_default(); m.metallic = 1; m.roughness = 0.3f; m.base = V3(1, 0.8f, 0.4f); m.specular_tint = V3(0.5f, 0.8f, 1); test_reciprocity("gold r0.3 F82", &m);
    m = mat_default(); m.metallic = 1; m.roughness = 0.9f;                test_reciprocity("metal r0.9 (ms lobe)", &m);
    m = mat_default(); m.metallic = 1; m.roughness = 0.4f; m.anisotropy = -0.6f; m.aniso_dir = V3(0, 1, 0); test_reciprocity("aniso metal", &m);
    m = mat_default(); m.clearcoat = 1; m.sheen = 1; m.roughness = 0.6f;  test_reciprocity("coat + sheen plastic", &m);
    m = mat_default(); m.thin_film = 250; m.metallic = 0.5f; m.roughness = 0.5f; test_reciprocity("thin film half-metal", &m);
    m = mat_default(); m.transmission = 0.6f; m.roughness = 0.5f;         test_reciprocity("frosted glass reflection", &m);
    }
    if (strchr(only, 'e')) {
    printf("== (e) robustness fuzz ==\n");
    { RNG rng; rng_seed(&rng, 31337, 11); float maxw = 0; MatSample worst = mat_default(); float worst_mu = 0; int worst_flags = 0; long nonfinite = 0, big = 0, n = 1000000; double wsum = 0;
      for (long i = 0; i < n; i++) {
          m = mat_default(); m.base = V3(rnd(&rng), rnd(&rng), rnd(&rng));
          m.metallic = rnd(&rng) < 0.3f ? rnd(&rng) : (rnd(&rng) < 0.3f ? 1.0f : 0.0f); float rr = rnd(&rng); m.roughness = rr < 0.2f ? 0 : (rr < 0.3f ? 1e-4f : rnd(&rng));
          m.transmission = rnd(&rng) < 0.3f ? rnd(&rng) : 0; if (rnd(&rng) < 0.1f) m.transmission = 1;
          m.ior = 1 + 2 * rnd(&rng); m.specular = 2 * rnd(&rng); m.anisotropy = rnd(&rng) < 0.3f ? 2 * rnd(&rng) - 1 : 0; m.aniso_dir = sp_sample_sphere(rnd(&rng), rnd(&rng));
          m.clearcoat = rnd(&rng) < 0.3f ? rnd(&rng) : 0; m.clearcoat_roughness = rnd(&rng) * rnd(&rng); m.sheen = rnd(&rng) < 0.3f ? rnd(&rng) : 0; m.sheen_roughness = rnd(&rng);
          m.subsurface = rnd(&rng) < 0.2f ? rnd(&rng) : 0; m.thin_film = rnd(&rng) < 0.3f ? 1000 * rnd(&rng) : 0; m.thin_film_ior = 1 + 1.5f * rnd(&rng); m.thin_walled = rnd(&rng) < 0.1f;
          float mu = rnd(&rng) < 0.3f ? 1e-3f + 0.02f * rnd(&rng) : rnd(&rng); Hit h = hit_at(fminf(mu, 1.0f), 6.28f * rnd(&rng));
          if (rnd(&rng) < 0.5f) { v3 d = sp_sample_sphere(rnd(&rng), rnd(&rng)); m.N = v3norm(v3madd(V3(0, 0, 1), d, 0.9f * rnd(&rng))); float nv = v3dot(m.N, h.wo); if (nv < 0.02f) m.N = v3norm(v3madd(m.N, h.wo, 0.02f - nv)); }
          if (rnd(&rng) < 0.2f) { h.front = 0; }
          BsdfSample bs; bs.weight = V3(0, 0, 0);
          if (sp_bsdf_sample(&m, &h, &rng, &bs)) { if (!v3finite(bs.weight) || !v3finite(bs.wi) || !isfinite(bs.pdf) || fabsf(v3len(bs.wi) - 1) > 1e-3f) nonfinite++;
              float w = v3maxc(bs.weight); if (w > maxw) { maxw = w; worst = m; worst_mu = h.wo.z; worst_flags = bs.flags; } if (w > 20) big++; wsum += w; }
          v3 wi = sp_sample_sphere(rnd(&rng), rnd(&rng)); float pdf; v3 f = sp_bsdf_eval(&m, &h, wi, &pdf);
          if (!v3finite(f) || !isfinite(pdf) || pdf < 0 || f.x < 0 || f.y < 0 || f.z < 0) nonfinite++;
      }
      printf("  %ld random material/direction pairs (grazing, roughness 0, bumped normals, back faces): non-finite %ld, max weight %.2f, weights > 20: %ld, mean weight %.3f\n", n, nonfinite, maxw, big, wsum / n);
      printf("  worst case: flags %d mu %.3f base [%.2f %.2f %.2f] metallic %.2f rough %.3f transmission %.2f specular %.2f coat %.2f/%.2f sheen %.2f film %.0f aniso %.2f N.z %.2f\n", worst_flags, worst_mu, worst.base.x, worst.base.y, worst.base.z,
             worst.metallic, worst.roughness, worst.transmission, worst.specular, worst.clearcoat, worst.clearcoat_roughness, worst.sheen, worst.thin_film, worst.anisotropy, worst.N.z);
      CHECK(nonfinite == 0, "non-finite values"); CHECK(maxw < 30, "unbounded sample weight %.1f", maxw);
    }
    }
    if (strchr(only, 'f')) {
    printf("== (f) subsurface (stub geometry) ==\n");
    { Scene sc; memset(&sc, 0, sizeof sc); sc.tri_obj = g_tri_obj; sc.tri_ng = g_tri_ng;
      const float thick[] = {0, 0.02f, 0.004f, 0.001f};
      for (int g = 0; g < 4; g++) {
          g_slab = thick[g]; m = mat_default(); m.base = V3(0.9f, 0.6f, 0.3f); m.specular = 0; m.subsurface = 1; m.sss_radius = V3(0.016f, 0.008f, 0.004f);
          RNG rng; rng_seed(&rng, 77, 13); double s[3] = {0}, back[3] = {0}; float maxw = 0; int n = 300000, miss = 0; double rmean = 0;
          for (int i = 0; i < n; i++) { Hit h = hit_at(0.8f, 0.2f); h.P = V3(0, 0, 0); v3 w;
              if (!sp_sss_sample(&sc, &h, &m, &rng, &w)) { g_fail++; continue; }
              if (v3maxc(w) <= 0) { miss++; continue; }
              if (!v3finite(w) || !v3finite(h.P)) { g_fail++; continue; }
              if (v3maxc(w) > maxw) maxw = v3maxc(w);
              s[0] += w.x; s[1] += w.y; s[2] += w.z; rmean += v3len(h.P);
              if (h.P.z < -1e-6f) { back[0] += w.x; back[1] += w.y; back[2] += w.z; CHECK(h.Ng.z < 0, "exit normal on far side must face away"); } }
          if (g == 0) { printf("  half-space, sss_radius [16,8,4] mm, base [0.9 0.6 0.3]: mean weight [%.4f %.4f %.4f] (expected = base), probe miss rate %.3f, max weight %.2f, mean exit distance %.2f mm\n",
                               s[0] / n, s[1] / n, s[2] / n, (double)miss / n, maxw, 1000 * rmean / (n - miss));
              CHECK(fabs(s[0] / n - 0.9) < 0.02 && fabs(s[1] / n - 0.6) < 0.02 && fabs(s[2] / n - 0.3) < 0.02, "plane SSS energy != albedo"); CHECK(maxw <= 6.001f, "sss weight unbounded"); }
          else printf("  slab %4.1f mm: total [%.3f %.3f %.3f], exiting on the far side [%.3f %.3f %.3f], max weight %.2f\n", 1000 * thick[g], s[0] / n, s[1] / n, s[2] / n, back[0] / n, back[1] / n, back[2] / n, maxw);
      }
      g_slab = 0; m = mat_default(); m.subsurface = 1; m.sss_radius = V3(0, 0, 0); Hit h = hit_at(0.8f, 0); v3 w; RNG rng; rng_seed(&rng, 1, 1);
      int ok = sp_sss_sample(&sc, &h, &m, &rng, &w); CHECK(ok && v3maxc(w) > 0 && v3len(h.P) == 0, "zero radius must fall back to local diffuse");
    }
    }
    printf(g_fail ? "\nRESULT: %d check(s) FAILED\n" : "\nRESULT: all checks passed\n", g_fail);
    return g_fail ? 1 : 0;
}
