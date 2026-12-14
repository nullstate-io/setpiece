/* film.c - .npy / .png / .hdr I/O and film save/load. */
#include "setpiece.h"
#define STB_IMAGE_IMPLEMENTATION
#define STBI_NO_GIF
#define STBI_NO_PSD
#define STBI_NO_PIC
#define STBI_NO_PNM
#include "third_party/stb_image.h"
#define STB_IMAGE_WRITE_IMPLEMENTATION
#include "third_party/stb_image_write.h"

static int write_npy(const char *path, const void *data, size_t bytes, const char *descr, int h, int w, int c) {
    FILE *f = fopen(path, "wb"); if (!f) { fprintf(stderr, "setpiece: cannot write %s\n", path); return 0; }
    char hdr[256]; int n;
    if (c > 1) n = snprintf(hdr, sizeof hdr, "{'descr': '%s', 'fortran_order': False, 'shape': (%d, %d, %d), }", descr, h, w, c);
    else n = snprintf(hdr, sizeof hdr, "{'descr': '%s', 'fortran_order': False, 'shape': (%d, %d), }", descr, h, w);
    int total = 10 + n + 1, pad = (64 - total % 64) % 64;
    unsigned short hl = (unsigned short)(n + pad + 1);
    fwrite("\x93NUMPY\x01\x00", 1, 8, f); fwrite(&hl, 2, 1, f); fwrite(hdr, 1, (size_t)n, f);
    for (int i = 0; i < pad; i++) fputc(' ', f);
    fputc('\n', f); fwrite(data, 1, bytes, f); fclose(f); return 1;
}
int sp_write_npy_f32(const char *path, const float *d, int h, int w, int c) { return write_npy(path, d, sizeof(float) * (size_t)h * w * c, "<f4", h, w, c); }
int sp_write_npy_i32(const char *path, const int *d, int h, int w) { return write_npy(path, d, sizeof(int) * (size_t)h * w, "<i4", h, w, 1); }
float *sp_read_npy_f32(const char *path, int *h, int *w, int *c) {
    FILE *f = fopen(path, "rb"); if (!f) return NULL;
    unsigned char pre[10]; if (fread(pre, 1, 10, f) != 10 || memcmp(pre, "\x93NUMPY", 6)) { fclose(f); return NULL; }
    int hl = pre[8] | (pre[9] << 8); char *hdr = malloc((size_t)hl + 1);
    if (fread(hdr, 1, (size_t)hl, f) != (size_t)hl) { fclose(f); free(hdr); return NULL; } hdr[hl] = 0;
    if (!strstr(hdr, "<f4")) { fprintf(stderr, "setpiece: %s is not float32\n", path); fclose(f); free(hdr); return NULL; }
    char *s = strstr(hdr, "'shape': ("); int dims[3] = {1, 1, 1}, nd = 0;
    if (s) { s += 10; while (*s && *s != ')' && nd < 3) { while (*s == ' ' || *s == ',') s++; if (*s == ')') break; dims[nd++] = (int)strtol(s, &s, 10); } }
    free(hdr);
    *h = dims[0]; *w = dims[1]; *c = nd >= 3 ? dims[2] : 1;
    /* tests: a lying / negative / huge shape made malloc fail and fread write through NULL (fuzz: cli_post_truncated_aov) */
    if (nd < 2 || *h < 1 || *w < 1 || *c < 1 || *c > 4 || (double)(*h) * (*w) * (*c) > 1.2e9) { fprintf(stderr, "setpiece: %s: unsupported array shape\n", path); fclose(f); return NULL; }
    size_t n = (size_t)(*h) * (*w) * (*c); float *d = malloc(sizeof(float) * n);
    if (!d || fread(d, sizeof(float), n, f) != n) { fprintf(stderr, "setpiece: %s: truncated or too large\n", path); free(d); d = NULL; }
    fclose(f); return d;
}
int sp_write_png(const char *path, const unsigned char *rgba, int w, int h) {
    /* tests: a failed image write (missing directory, path is a directory, empty or over-long name) was silent and the
     * process exited 0 with no image: the caller believed the render succeeded. main.c ignores this return value, so the
     * failure is fatal here; nothing useful can follow a lost final image (AOVs and stats are written before it). */
    if (w > 0 && h > 0 && rgba && path && path[0] && stbi_write_png(path, w, h, 4, rgba, w * 4)) return 1;
    fprintf(stderr, "setpiece: cannot write image '%s' (does the output directory exist?)\n", path ? path : "");
    exit(1);
}
float *sp_load_hdr(const char *path, int *w, int *h) {
    size_t len = strlen(path);
    if (len > 4 && !strcmp(path + len - 4, ".npy")) { int c; float *d = sp_read_npy_f32(path, h, w, &c); if (d && c != 3) { free(d); return NULL; } return d; }
    int n; return stbi_loadf(path, w, h, &n, 3);
}
int sp_film_save(const Scene *sc, const Film *f, const char *prefix) {
    (void)sc; char p[600]; int ok = 1;
    snprintf(p, sizeof p, "%s.beauty.npy", prefix); ok &= sp_write_npy_f32(p, f->beauty, f->h, f->w, 3);
    snprintf(p, sizeof p, "%s.alpha.npy", prefix); ok &= sp_write_npy_f32(p, f->alpha, f->h, f->w, 1);
    snprintf(p, sizeof p, "%s.albedo.npy", prefix); ok &= sp_write_npy_f32(p, f->albedo, f->h, f->w, 3);
    snprintf(p, sizeof p, "%s.normal.npy", prefix); ok &= sp_write_npy_f32(p, f->normal, f->h, f->w, 3);
    snprintf(p, sizeof p, "%s.depth.npy", prefix); ok &= sp_write_npy_f32(p, f->depth, f->h, f->w, 1);
    snprintf(p, sizeof p, "%s.variance.npy", prefix); ok &= sp_write_npy_f32(p, f->variance, f->h, f->w, 1);
    snprintf(p, sizeof p, "%s.nsamples.npy", prefix); ok &= sp_write_npy_f32(p, f->nsamples, f->h, f->w, 1);
    snprintf(p, sizeof p, "%s.objid.npy", prefix); ok &= sp_write_npy_i32(p, f->objid, f->h, f->w);
    if (f->backface) { snprintf(p, sizeof p, "%s.backface.npy", prefix); ok &= sp_write_npy_f32(p, f->backface, f->h, f->w, 1); }
    return ok;
}
int sp_film_load(Film *f, const char *prefix) {
    char p[600]; int h, w, c;
    snprintf(p, sizeof p, "%s.beauty.npy", prefix); float *b = sp_read_npy_f32(p, &h, &w, &c);
    if (!b || c != 3) { fprintf(stderr, "setpiece: cannot read %s\n", p); return 0; }
    sp_film_alloc(f, w, h); memcpy(f->beauty, b, sizeof(float) * 3 * (size_t)w * h); free(b);
    const char *names[] = {"alpha", "albedo", "normal", "depth", "variance", "nsamples"}; float *dst[] = {f->alpha, f->albedo, f->normal, f->depth, f->variance, f->nsamples};
    for (int i = 0; i < 6; i++) {
        snprintf(p, sizeof p, "%s.%s.npy", prefix, names[i]); float *d = sp_read_npy_f32(p, &h, &w, &c);
        const int nch[] = {1, 3, 3, 1, 1, 1};   /* tests: an AOV with more channels than its buffer overflowed the heap */
        if (d && (h != f->h || w != f->w || c != nch[i])) fprintf(stderr, "setpiece: %s: shape does not match the beauty AOV (ignored)\n", p);
        if (d && h == f->h && w == f->w && c == nch[i]) memcpy(dst[i], d, sizeof(float) * (size_t)w * h * c);
        else if (i == 0) for (size_t k = 0; k < (size_t)f->w * f->h; k++) f->alpha[k] = 1;
        free(d);
    }
    snprintf(p, sizeof p, "%s.objid.npy", prefix);
    { FILE *fo = fopen(p, "rb"); unsigned char pre[10];
      if (fo) { if (fread(pre, 1, 10, fo) == 10) { fseek(fo, 10 + (pre[8] | (pre[9] << 8)), SEEK_SET);
                  if (fread(f->objid, sizeof(int), (size_t)f->w * f->h, fo) != (size_t)f->w * f->h) fprintf(stderr, "setpiece: short objid AOV\n"); }
                fclose(fo); } }
    return 1;
}
