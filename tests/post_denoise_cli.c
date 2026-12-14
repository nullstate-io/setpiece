/* tests/post_denoise_cli.c - run the built-in denoiser on saved AOVs (test tool).
 *   post_denoise_cli scene.json [mode] [out.npy]   reads <output.prefix>.*.npy, writes <prefix>.beauty_cdn.npy (or out.npy)
 * Build: see tests/post_build.sh */
#include "../core/setpiece.h"
#include <time.h>
int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "usage: post_denoise_cli scene.json [none|light|auto|strong] [out.npy]\n"); return 2; }
    Scene *sc = calloc(1, sizeof(Scene));
    if (!sp_scene_load(sc, argv[1])) return 1;
    if (argc > 2) snprintf(sc->rs.denoise, sizeof sc->rs.denoise, "%s", argv[2]);
    Film film;
    if (!sc->out_prefix[0] || !sp_film_load(&film, sc->out_prefix)) { fprintf(stderr, "needs output.prefix with saved AOVs\n"); return 1; }
    { char p[600]; int h, w, c; snprintf(p, sizeof p, "%s.objid.npy", sc->out_prefix);   /* sp_film_load does not read objid (int32) */
      FILE *f = fopen(p, "rb"); if (f) { unsigned char pre[10]; if (fread(pre, 1, 10, f) == 10) { int hl = pre[8] | (pre[9] << 8); fseek(f, 10 + hl, SEEK_SET);
        if (fread(film.objid, sizeof(int), (size_t)film.w * film.h, f) != (size_t)film.w * film.h) fprintf(stderr, "objid short read\n"); } fclose(f); }
      else fprintf(stderr, "no objid AOV\n"); (void)h; (void)w; (void)c; }
    double t0 = sp_now(); clock_t c0 = clock();
    sp_denoise(sc, &film);
    double t1 = sp_now(); clock_t c1 = clock();
    char out[600]; if (argc > 3) snprintf(out, sizeof out, "%s", argv[3]); else snprintf(out, sizeof out, "%s.beauty_cdn.npy", sc->out_prefix);
    sp_write_npy_f32(out, film.beauty, film.h, film.w, 3);
    /* also time the view transform (CPU seconds summed over threads: on an idle 2-core machine wall ~ cpu / 2) */
    unsigned char *px = malloc((size_t)film.w * film.h * 4); clock_t c2 = clock(); sp_post(sc, &film, px); clock_t c3 = clock(); free(px);
    printf("{\"denoise_wall_s\": %.3f, \"denoise_cpu_s\": %.3f, \"post_cpu_s\": %.3f, \"megapixels\": %.3f, \"out\": \"%s\"}\n", t1 - t0,
           (double)(c1 - c0) / CLOCKS_PER_SEC, (double)(c3 - c2) / CLOCKS_PER_SEC, film.w * (double)film.h * 1e-6, out);
    return 0;
}
