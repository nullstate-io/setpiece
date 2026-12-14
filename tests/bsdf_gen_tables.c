/* bsdf_gen_tables.c - offline generator for the constant tables embedded in core/bsdf.c
 * (GGX directional albedo split into Schlick A/B terms, their cosine-weighted averages, thin-film spectral->RGB weights).
 * Build+run: gcc -O2 tests/bsdf_gen_tables.c -lm -o /tmp/bsdf_gen && /tmp/bsdf_gen > /tmp/bsdf_tables.inc */
#include <math.h>
#include <stdio.h>
#define NR 16
#define NM 32
static double lam(double c, double a) { double c2 = c * c, t2 = (1 - c2) / fmax(c2, 1e-12); return 0.5 * (sqrt(1 + a * a * t2) - 1); }
static void vndf(double wx, double wz, double a, double u1, double u2, double *h) {
    double vx = a * wx, vz = wz, l = sqrt(vx * vx + vz * vz); vx /= l; vz /= l;
    double T1x = 0, T1y = 1, T1z = 0; if (fabs(vx) > 1e-12) { T1x = 0; T1y = vx > 0 ? 1 : -1; }
    /* T1 = (-vy, vx, 0)/len = (0, sign(vx), 0); T2 = v x T1 */
    double T2x = -vz * T1y, T2y = 0, T2z = vx * T1y;
    double r = sqrt(u1), phi = 2 * M_PI * u2, t1 = r * cos(phi), t2 = r * sin(phi), s = 0.5 * (1 + vz);
    t2 = (1 - s) * sqrt(fmax(0, 1 - t1 * t1)) + s * t2;
    double c = sqrt(fmax(0, 1 - t1 * t1 - t2 * t2));
    double nx = T1x * t1 + T2x * t2 + vx * c, ny = T1y * t1 + T2y * t2, nz = T1z * t1 + T2z * t2 + vz * c;
    nx *= a; ny *= a; nz = fmax(0, nz); l = sqrt(nx * nx + ny * ny + nz * nz); h[0] = nx / l; h[1] = ny / l; h[2] = nz / l;
}
static void albedo(double mu, double a, int n, double *A, double *B) {
    if (a < 1e-6) { double f = pow(1 - mu, 5); *A = 1 - f; *B = f; return; }
    double wx = sqrt(fmax(0, 1 - mu * mu)), wz = mu, sa = 0, sb = 0;
    for (int i = 0; i < n; i++) {
        double u1 = fmod(0.5 + i * 0.7548776662466927, 1.0), u2 = fmod(0.5 + i * 0.5698402909980532, 1.0), h[3];
        vndf(wx, wz, a, u1, u2, h);
        double oh = wx * h[0] + wz * h[2]; double ix = 2 * oh * h[0] - wx, iz = 2 * oh * h[2] - wz;
        if (iz <= 0 || oh <= 0) continue;
        double lo = lam(wz, a), li = lam(iz, a), w = (1 + lo) / (1 + lo + li), f = pow(1 - oh, 5);
        sa += w * (1 - f); sb += w * f;
    }
    *A = sa / n; *B = sb / n;
}
static double g(double l, double m, double s1, double s2) { double t = (l - m) / (l < m ? s1 : s2); return exp(-0.5 * t * t); }
int main(void) {
    static double TA[NR][NM], TB[NR][NM], AA[NR], BA[NR];
    for (int j = 0; j < NR; j++) {
        double r = j / (double)(NR - 1), a = r * r;
        for (int i = 0; i < NM; i++) { double mu = i / (double)(NM - 1); if (mu < 0.004) mu = 0.004; albedo(mu, a, 60000, &TA[j][i], &TB[j][i]); }
        double sa = 0, sb = 0; int K = 96;
        for (int k = 0; k < K; k++) { double mu = (k + 0.5) / K, A, B; albedo(mu, a, 8000, &A, &B); sa += 2 * A * mu / K; sb += 2 * B * mu / K; }
        AA[j] = sa; BA[j] = sb;
    }
    printf("#define ALB_NR %d\n#define ALB_NM %d\n", NR, NM);
    printf("static const float ALB_A[ALB_NR][ALB_NM] = {\n");
    for (int j = 0; j < NR; j++) { printf("  {"); for (int i = 0; i < NM; i++) printf("%.4ff%s", TA[j][i], i < NM - 1 ? "," : ""); printf("},\n"); }
    printf("};\nstatic const float ALB_B[ALB_NR][ALB_NM] = {\n");
    for (int j = 0; j < NR; j++) { printf("  {"); for (int i = 0; i < NM; i++) printf("%.4ff%s", TB[j][i], i < NM - 1 ? "," : ""); printf("},\n"); }
    printf("};\nstatic const float ALB_AAVG[ALB_NR] = {"); for (int j = 0; j < NR; j++) printf("%.4ff%s", AA[j], j < NR - 1 ? "," : "");
    printf("};\nstatic const float ALB_BAVG[ALB_NR] = {"); for (int j = 0; j < NR; j++) printf("%.4ff%s", BA[j], j < NR - 1 ? "," : "");
    printf("};\n");
    /* thin film: 16 wavelengths, CIE 1931 (Wyman et al. 2013 fit) -> linear sRGB, equal-energy white normalised to (1,1,1) */
    int NW = 16; double W[3][16], sum[3] = {0, 0, 0}, L[16];
    for (int k = 0; k < NW; k++) {
        double l = 395 + 20.0 * k; L[k] = l;
        double x = 1.056 * g(l, 599.8, 37.9, 31.0) + 0.362 * g(l, 442.0, 16.0, 26.7) - 0.065 * g(l, 501.1, 20.4, 26.2);
        double y = 0.821 * g(l, 568.8, 46.9, 40.5) + 0.286 * g(l, 530.9, 16.3, 31.1);
        double z = 1.217 * g(l, 437.0, 11.8, 36.0) + 0.681 * g(l, 459.0, 26.0, 13.8);
        W[0][k] = 3.2406 * x - 1.5372 * y - 0.4986 * z; W[1][k] = -0.9689 * x + 1.8758 * y + 0.0415 * z; W[2][k] = 0.0557 * x - 0.2040 * y + 1.0570 * z;
        for (int c = 0; c < 3; c++) sum[c] += W[c][k];
    }
    printf("#define TF_NW %d\nstatic const float TF_INVLAM[TF_NW] = {", NW); for (int k = 0; k < NW; k++) printf("%.7ff%s", 1.0 / L[k], k < NW - 1 ? "," : "");
    printf("};\nstatic const float TF_RGB[3][TF_NW] = {\n");
    for (int c = 0; c < 3; c++) { printf("  {"); for (int k = 0; k < NW; k++) printf("%.5ff%s", W[c][k] / sum[c], k < NW - 1 ? "," : ""); printf("},\n"); }
    printf("};\n");
    return 0;
}
