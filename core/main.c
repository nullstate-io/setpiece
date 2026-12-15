/* main.c - setpiece_core command line.
 *   setpiece_core render    scene.json   full pipeline: integrate -> denoise -> post -> PNG (+AOVs if output.prefix set)
 *   setpiece_core integrate scene.json   integrate only, write AOV .npy files to output.prefix
 *   setpiece_core post      scene.json [beauty.npy]   re-run post from saved AOVs (optionally with a replaced beauty buffer)
 *   setpiece_core info      model.glb    JSON description of a GLB (nodes, materials, bboxes; Z-up metres)
 *   setpiece_core procs                  JSON list of procedural shader layers and their parameters
 */
#include "setpiece.h"
#include <sys/stat.h>
#ifndef _WIN32
#include <pthread.h>
#include <stdint.h>
#include <unistd.h>
#ifdef __APPLE__
#include <sys/event.h>
#endif

/* Die with the front end. Linux does this in the front end with prctl(PR_SET_PDEATHSIG); other systems have no such call,
 * so the front end passes its pid in SETPIECE_PARENT_PID and this thread exits the core when that process is gone
 * (macOS: a kqueue exit event, no polling; elsewhere, or if kqueue fails: getppid() every 250 ms).
 * Only armed when that pid really is our parent, so a core started by hand or through a wrapper is never affected. */
static void *parent_watch(void *arg) {
    pid_t pp = (pid_t)(intptr_t)arg;
#ifdef __APPLE__
    int kq = kqueue();
    if (kq >= 0) {
        struct kevent ev, out;
        EV_SET(&ev, pp, EVFILT_PROC, EV_ADD | EV_ONESHOT, NOTE_EXIT, 0, NULL);
        if (kevent(kq, &ev, 1, NULL, 0, NULL) == 0) {
            if (getppid() != pp) _exit(137);                       /* it died before the event was registered */
            while (kevent(kq, NULL, 0, &out, 1, NULL) < 0) { }     /* blocks; retried on EINTR */
            _exit(137);
        }
        close(kq);
    }
#endif
    for (;;) { if (getppid() != pp) _exit(137); usleep(250000); }
    return NULL;
}
static void watch_parent(void) {
    const char *e = getenv("SETPIECE_PARENT_PID");
    long pp = e ? atol(e) : 0;
    if (pp <= 1 || (long)getppid() != pp) return;
    pthread_t th;
    if (!pthread_create(&th, NULL, parent_watch, (void *)(intptr_t)pp)) pthread_detach(th);
}
#else
static void watch_parent(void) { }
#endif

static void write_stats(const Scene *sc, const Film *film, double t_load, double t_bvh, double t_render, double t_post) {
    if (!sc->out_stats[0]) return;
    FILE *f = fopen(sc->out_stats, "w"); if (!f) return;
    size_t n = (size_t)film->w * film->h; double cov = 0, ns = 0, lum = 0;
    for (size_t i = 0; i < n; i++) { cov += film->objid[i] >= 0; ns += film->nsamples[i]; lum += v3lum(V3(film->beauty[3 * i], film->beauty[3 * i + 1], film->beauty[3 * i + 2])); }
    fprintf(f, "{\"width\":%d,\"height\":%d,\"triangles\":%d,\"objects\":%d,\"lights\":%d,\n", film->w, film->h, sc->nt, sc->nobjects, sc->nlights);
    fprintf(f, "\"time_load\":%.3f,\"time_bvh\":%.3f,\"time_render\":%.3f,\"time_post\":%.3f,\n", t_load, t_bvh, t_render, t_post);
    fprintf(f, "\"rays\":%llu,\"mrays_per_s\":%.3f,\"mean_spp\":%.2f,\"coverage\":%.4f,\"mean_luminance\":%.5f,\n", (unsigned long long)sc->stat_rays,
            t_render > 0 ? sc->stat_rays / t_render * 1e-6 : 0, ns / (double)n, cov / (double)n, lum / (double)n);
    fprintf(f, "\"object_names\":[");
    for (int i = 0; i < sc->nobjects; i++) fprintf(f, "%s\"%s\"", i ? "," : "", sc->objects[i].name);
    fprintf(f, "]}\n"); fclose(f);
}

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "usage: setpiece_core render|integrate|denoise|post scene.json | info model.glb | procs\n"); return 2; }
    const char *cmd = argv[1];
    if (!strcmp(cmd, "info")) { if (argc > 2) return sp_mesh_info(argv[2]); fprintf(stderr, "usage: setpiece_core info model.glb\n"); return 2; }
    if (!strcmp(cmd, "procs")) {
        int n; const SpProc *p = sp_procs(&n);
        printf("[");
        for (int i = 0; i < n; i++) {
            printf("%s\n{\"name\":\"%s\",\"doc\":\"%s\",\"params\":[", i ? "," : "", p[i].name, p[i].doc ? p[i].doc : "");
            for (int k = 0; k < p[i].nparams; k++) {
                const SpParamDef *d = &p[i].params[k];
                printf("%s{\"name\":\"%s\",\"n\":%d,\"default\":[%g,%g,%g,%g],\"doc\":\"%s\"}", k ? "," : "", d->name, d->n, d->def[0], d->def[1], d->def[2], d->def[3], d->doc ? d->doc : "");
            }
            printf("]}");
        }
        printf("\n]\n"); return 0;
    }
    if (argc < 3) { fprintf(stderr, "setpiece_core %s: missing scene.json\n", cmd); return 2; }
    watch_parent();
    Scene *sc = calloc(1, sizeof(Scene));
    double t0 = sp_now();
    if (!sp_scene_load(sc, argv[2])) return 1;
    double t1 = sp_now();
    Film film;
    if (!strcmp(cmd, "denoise")) {   /* saved AOVs -> built-in denoiser -> <prefix>.beauty_dn.npy */
        if (!sc->out_prefix[0] || !sp_film_load(&film, sc->out_prefix)) { fprintf(stderr, "setpiece_core denoise: needs output.prefix with saved AOVs\n"); return 1; }
        sp_denoise(sc, &film);
        char pth[600]; snprintf(pth, sizeof pth, "%s.beauty_dn.npy", sc->out_prefix);
        sp_write_npy_f32(pth, film.beauty, film.h, film.w, 3); fprintf(stderr, "setpiece: denoise -> %s\n", pth); return 0;
    }
    if (!strcmp(cmd, "post")) {
        if (!sc->out_prefix[0] || !sp_film_load(&film, sc->out_prefix)) { fprintf(stderr, "setpiece_core post: needs output.prefix with saved AOVs\n"); return 1; }
        if (argc > 3) { int h, w, c; float *b = sp_read_npy_f32(argv[3], &h, &w, &c); if (!b || h != film.h || w != film.w || c != 3) { fprintf(stderr, "setpiece_core post: bad beauty override\n"); return 1; } memcpy(film.beauty, b, sizeof(float) * 3 * (size_t)w * h); }
        else if (strcmp(sc->rs.denoise, "none")) {   /* no override: use the cached denoised beauty when it is current, else denoise and cache it */
            char pr[600], pd[600]; struct stat sr, sd; int h, w, c; float *b = NULL;
            snprintf(pr, sizeof pr, "%s.beauty.npy", sc->out_prefix); snprintf(pd, sizeof pd, "%s.beauty_dn.npy", sc->out_prefix);
            if (!stat(pr, &sr) && !stat(pd, &sd) && sd.st_mtime >= sr.st_mtime) b = sp_read_npy_f32(pd, &h, &w, &c);
            if (b && h == film.h && w == film.w && c == 3) memcpy(film.beauty, b, sizeof(float) * 3 * (size_t)w * h);
            else { sp_denoise(sc, &film); sp_write_npy_f32(pd, film.beauty, film.h, film.w, 3); }
        }
        unsigned char *px = malloc((size_t)film.w * film.h * 4);
        sp_post(sc, &film, px); sp_write_png(sc->out_image, px, film.w, film.h);
        fprintf(stderr, "setpiece: post -> %s\n", sc->out_image); return 0;
    }
    sp_bvh_build(sc); sp_lights_init(sc); sp_volume_init(sc); sp_particles_init(sc);
    double t2 = sp_now();
    sp_film_alloc(&film, sc->rs.width, sc->rs.height);
    sp_render(sc, &film);
    double t3 = sp_now();
    if (sc->out_prefix[0]) sp_film_save(sc, &film, sc->out_prefix);
    double t4 = t3;
    if (!strcmp(cmd, "render")) {
        if (strcmp(sc->rs.denoise, "none")) {
            sp_denoise(sc, &film);
            if (sc->out_prefix[0]) { char pd[600]; snprintf(pd, sizeof pd, "%s.beauty_dn.npy", sc->out_prefix); sp_write_npy_f32(pd, film.beauty, film.h, film.w, 3); }
        }
        unsigned char *px = malloc((size_t)film.w * film.h * 4);
        sp_post(sc, &film, px); sp_write_png(sc->out_image, px, film.w, film.h);
        t4 = sp_now();
    }
    write_stats(sc, &film, t1 - t0, t2 - t1, t3 - t2, t4 - t3);
    fprintf(stderr, "setpiece: %d tris, load %.2fs, bvh %.2fs, render %.2fs (%.2f Mrays/s), post %.2fs -> %s\n", sc->nt, t1 - t0, t2 - t1, t3 - t2,
            (t3 - t2) > 0 ? sc->stat_rays / (t3 - t2) * 1e-6 : 0, t4 - t3, !strcmp(cmd, "render") ? sc->out_image : sc->out_prefix);
    return 0;
}
