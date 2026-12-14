/* setpiece.h - shared types and module interfaces of the Setpiece render core.
 *
 * World: metres, Z up, right-handed. glTF (Y-up) is converted on load: (x,y,z)gltf -> (x,-z,y).
 * Radiometry: linear RGB (sRGB primaries), scene-referred.
 *
 * MODULE MAP (one owner per file; talk to other modules only through this header):
 *   main.c        CLI: render / integrate / post / info / procs
 *   scene.c       resolved-scene JSON -> Scene
 *   mesh.c        GLB loading, built-in primitives, object table
 *   bvh.c         acceleration structure:   sp_bvh_build, sp_intersect, sp_occluded
 *   bsdf.c        principled BSDF + SSS:    sp_bsdf_eval, sp_bsdf_sample, sp_sss_sample
 *   procs.c       procedural shader library: sp_procs, sp_shade_procs (+ edge/curvature probes)
 *   lights.c      lights + environment:     sp_lights_init, sp_light_sample, sp_lights_intersect, sp_env_*
 *   volume.c      fog / smoke grids:        sp_volume_init, sp_volume_segment, sp_volume_transmittance
 *   particles.c   sphere/capsule particles: sp_particles_init, sp_particles_intersect
 *   integrator.c  path tracer, film accumulation, AOVs
 *   denoise.c     sp_denoise
 *   post.c        sp_post (exposure, tone map, bloom, lens effects) -> 8-bit
 *   film.c        npy / png / hdr I/O
 */
#ifndef SETPIECE_H
#define SETPIECE_H
#include "sp_math.h"
#include <stdio.h>

#define SP_MAX_PROCS 6     /* procedural layers per material */
#define SP_PP 64           /* float parameter slots per procedural layer (4 per declared parameter) */
#define SP_NAME 96

/* ---------- materials ---------- */
/* A fully evaluated material at one shading point. Procedural layers edit this in place. */
typedef struct {
    v3 base;                 /* base colour (albedo for dielectrics, F0 tint for metals) */
    float metallic;          /* 0..1 */
    float roughness;         /* 0..1 perceptual; alpha = roughness^2 */
    float specular;          /* dielectric specular level multiplier, 1 = physically from ior */
    v3 specular_tint;        /* multiplies dielectric F0 colour, default white */
    float ior;               /* index of refraction (dielectric + transmission) */
    float transmission;      /* 0..1 fraction of the non-metal that is refractive glass */
    v3 absorption;           /* absorption coefficient sigma_a per metre (derived from absorption_color/dist) */
    float anisotropy;        /* -1..1, tangent = object-space direction `aniso_dir` projected */
    v3 aniso_dir;            /* object-space brushing direction */
    float clearcoat, clearcoat_roughness;
    float sheen; v3 sheen_tint; float sheen_roughness;
    float subsurface;        /* 0..1 mix of diffuse replaced by subsurface scattering */
    v3 sss_radius;           /* mean free path per channel, metres */
    float thin_film;         /* thin-film thickness in nm (0 = off): lens coatings, oil, bluing colours */
    float thin_film_ior;
    v3 emission;             /* emitted radiance */
    float opacity;           /* 1 = solid; <1 = stochastic cut-out */
    v3 N;                    /* shading normal (world), may be perturbed by bump layers */
    float height;            /* optional scratch value layers can use to pass a mask along the chain */
    int thin_walled;         /* bsdf */ /* copy of Material.thin: glass without refraction bend (panes, bubbles), 0 = solid */
} MatSample;

typedef struct {
    char name[SP_NAME];
    MatSample k;             /* constant parameters (N unused) */
    int nprocs;
    int proc[SP_MAX_PROCS];             /* index into sp_procs() table */
    float pp[SP_MAX_PROCS][SP_PP];      /* parameters: declared param i lives at pp[layer][4*i .. 4*i+3] */
    int thin;                /* thin-walled transmission (no refraction bend): window panes, bubbles */
    int shadow_catcher;      /* renders as background * shadow */
    int no_shadow;           /* does not block shadow rays */
    int camera_invisible;    /* primary rays pass through */
    int tex_base;            /* image texture index for base colour, -1 none (uses mesh UVs) */
    int no_clip;             /* lead: not affected by the section (clip) plane: stage/backdrop geometry */
    int cap_mat;             /* lead: 1 + index of the material shown on section-plane caps of this material (0 = itself) */
    char cap_name[SP_NAME];  /* lead: "cap_material" name, resolved after all scene materials are parsed */
} Material;

/* ---------- geometry ---------- */
typedef struct {
    char name[SP_NAME];
    int mat;                 /* material index */
    int tri0, ntri;          /* triangle range in the global arrays */
    v3 bmin, bmax;           /* world bbox */
    m34 to_object;           /* world -> object (model) space, for procedural textures: stable under explode transforms */
    int hidden;
} Object;

typedef struct { v3 o, d; float tmin, tmax; } Ray;

typedef struct {
    float t;
    int tri;                 /* triangle index, or -1 when a particle primitive was hit */
    int obj, mat;
    float bu, bv;            /* barycentrics */
    v3 P;                    /* world position */
    v3 Po;                   /* object-space position (metres) */
    v3 Ng;                   /* geometric normal, unit, facing the side the ray came from when front==1 flipped? NO: true outward normal */
    v3 Ns;                   /* interpolated shading normal, unit, same hemisphere as Ng */
    v3 wo;                   /* unit vector toward where the ray came from (-ray.d) */
    float uv[2];
    int front;               /* 1 when the ray hit the outward-facing side (dot(wo,Ng) > 0) */
    int depth;               /* path depth at which this hit was shaded (0 = camera ray) */
    float footprint;         /* approx. pixel footprint radius in metres at the hit (camera rays), for texture filtering */
} Hit;

/* ---------- lights ---------- */
enum { SP_LIGHT_RECT = 0, SP_LIGHT_DISK, SP_LIGHT_SPHERE, SP_LIGHT_POINT, SP_LIGHT_SPOT, SP_LIGHT_SUN };
typedef struct {
    int type;
    char name[SP_NAME];
    v3 pos;                  /* centre */
    v3 n;                    /* emission direction (rect/disk/spot) or direction light travels (sun), unit */
    v3 u, v;                 /* unit axes of rect/disk plane */
    float hw, hh;            /* half width/height (rect) or radius in hw (disk/sphere) */
    v3 radiance;             /* emitted radiance (area lights), intensity W/sr (point/spot), irradiance (sun) */
    float spot_cos_inner, spot_cos_outer;
    float sun_cos;           /* cos of angular radius of the sun disc */
    float spread;            /* area lights: 1 = lambertian emitter, <1 focuses the beam (softbox grid), exponent form */
    int camera_visible;      /* seen directly by camera rays */
    int reflect_visible;     /* seen in reflections/refractions (default 1) */
    float area, inv_area;
} Light;

typedef struct {
    v3 L;                    /* radiance arriving from the sample */
    v3 wi;                   /* unit direction to the light */
    float dist;              /* distance to the sample (SP_INF for env/sun) */
    float pdf;               /* solid-angle pdf INCLUDING light-selection probability (for delta lights: selection prob) */
    int delta;               /* 1 for point/spot/sun with zero angular size */
} LightSample;

typedef struct {
    int w, h;
    float *rgb;              /* equirect radiance map, row 0 = +Z (up), u=0 at +X turning toward +Y; NULL = constant colour */
    v3 color;                /* constant colour when rgb == NULL (already includes strength) */
    float strength;
    float rotation;          /* radians about Z */
    /* camera-visible background */
    int bg_mode;             /* 0 = show env, 1 = solid colour, 2 = vertical gradient, 3 = transparent */
    v3 bg_color, bg_top, bg_bottom;
    /* importance sampling tables (lights.c owns these) */
    float *cdf_rows, *cdf_cols; float total;
    void *priv;
} Env;

/* ---------- volumes & particles ---------- */
enum { SP_VOL_HOMOGENEOUS = 0, SP_VOL_GRID };
typedef struct {
    int type;
    char name[SP_NAME];
    v3 bmin, bmax;           /* bounds (homogeneous: box; SP_INF box = everywhere) */
    v3 sigma_s, sigma_a;     /* scattering / absorption coefficients per metre (grid: multiplied by density) */
    float g;                 /* Henyey-Greenstein anisotropy */
    v3 emission;             /* emitted radiance per metre (grid: multiplied by density or temperature channel) */
    int nx, ny, nz; float *density; float *temperature; /* grid data, x fastest */
    float density_scale, step;
    float noise_scale, noise_amount;  /* procedural detail added at render time */
    void *priv;
} Volume;

enum { SP_PART_SPHERE = 0, SP_PART_CAPSULE };
enum { SP_PART_DISC = 2, SP_PART_QUAD = 3 }; /* particles: thin ellipse / rectangle, centre a, major half-axis b-a, minor half-size r, normal n */
typedef struct { v3 a, b; float r; int mat; int type; v3 color; float emission;
    float r2; float transparency; int flags; int mat0; v3 n; /* particles: capsule tip radius at b, 1-alpha, PF_* flags, source material, flat normal */
} Particle; /* capsule a->b, or sphere at a */

/* ---------- camera / film / settings ---------- */
typedef struct {
    int ortho;
    v3 pos, fwd, right, up;  /* orthonormal */
    float tan_half_fov;      /* vertical */
    float ortho_height;      /* metres, full height */
    float lens_radius;       /* thin-lens aperture radius in metres (0 = pinhole) */
    float focus_dist;
    int blades; float blade_rotation;
    float shift_x, shift_y;  /* lens shift in units of half-height */
    float clip_near;
    /* optional section plane: geometry on the positive side is cut away for camera rays AND secondary rays */
    int has_clip_plane; v3 clip_n; float clip_d;
    int clip_cap_mat;        /* lead: 1 + material index used on section caps of opaque solids (0 = each solid's own material) */
} Camera;

typedef struct {
    int w, h;
    float *beauty;           /* w*h*3 linear radiance (mean) */
    float *alpha;            /* w*h   coverage (0 where the camera ray saw transparent background) */
    float *albedo;           /* w*h*3 first-hit base colour */
    float *normal;           /* w*h*3 first-hit shading normal (world) */
    float *depth;            /* w*h   first-hit distance along the view axis (metres; 0 = background) */
    float *variance;         /* w*h   estimated variance of the pixel mean luminance */
    int *objid;              /* w*h   first-hit object index, -1 background */
    float *nsamples;         /* w*h   samples actually taken (adaptive sampling) */
    float *backface;         /* w*h   fraction of first hits that struck a back face (inside-out mesh / camera inside geometry) */
    /* accumulation buffers (integrator-private) */
    double *acc; double *acc2;
} Film;

typedef struct {
    int width, height, spp, min_spp, max_depth, threads;
    uint32_t seed;
    float clamp_indirect;    /* firefly clamp on indirect luminance, 0 = off */
    float adaptive;          /* relative noise threshold, 0 = fixed spp */
    float time_limit;        /* seconds, 0 = none */
    int transparent_bg;
    char denoise[32];        /* "none", "atrous", "auto" ... */
    int diffuse_depth, glossy_depth, transmission_depth;
} RenderSettings;

typedef struct {
    float exposure_ev; int auto_exposure; float auto_key;
    char tonemap[32];        /* "agx", "aces", "filmic", "reinhard", "linear" */
    float contrast, saturation, temperature, tint, gamma_lift;
    float bloom, bloom_threshold, bloom_radius;
    float glare_streaks;
    float vignette, chromatic_aberration, grain, sharpen;
    v3 lift, gain;
    float pp[32];            /* spare slots for post.c */
} PostSettings;

typedef struct { int w, h, n; unsigned char *px; float *fpx; char path[512]; } Texture;

/* ---------- the scene ---------- */
typedef struct Scene {
    /* triangles (world space) */
    int nv, nt;
    v3 *P, *N; float *UV; int *tri; int *tri_mat; int *tri_obj;
    v3 *tri_ng;              /* precomputed unit geometric normals */
    Object *objects; int nobjects;
    Material *materials; int nmaterials;
    Texture *textures; int ntextures;
    Light *lights; int nlights;
    Env env;
    Volume *volumes; int nvolumes;
    Particle *particles; int nparticles;
    Camera cam;
    RenderSettings rs;
    PostSettings post;
    v3 bmin, bmax;           /* bounds of all triangles */
    void *bvh;               /* bvh.c private */
    void *lights_priv, *particles_priv, *volume_priv, *procs_priv;
    char out_image[512], out_prefix[512], out_stats[512], base_dir[512];
    /* statistics */
    uint64_t stat_rays;
} Scene;

/* ---------- module interfaces ---------- */
/* scene.c */
int sp_scene_load(Scene *sc, const char *json_path);
int sp_material_find(const Scene *sc, const char *name);
void sp_material_default(Material *m);
int sp_material_add(Scene *sc, const Material *m);          /* returns index */
int sp_material_parse(Scene *sc, void *mat_json /* cJSON* */, Material *m);

/* mesh.c */
int sp_mesh_load_glb(Scene *sc, const char *path, const m34 *xf, void *model_json /* cJSON* or NULL */);
int sp_mesh_add_primitive(Scene *sc, void *prim_json /* cJSON* */);
void sp_mesh_finalize(Scene *sc);          /* geometric normals, bounds, object bboxes */
int sp_mesh_info(const char *glb_path);    /* prints JSON description of a GLB to stdout */

/* bvh.c */
void sp_bvh_build(Scene *sc);
int sp_intersect(const Scene *sc, const Ray *ray, Hit *hit);       /* closest hit; fills t, tri, bu, bv only */
int sp_occluded(const Scene *sc, v3 o, v3 d, float tmax);           /* any hit, ignores materials */

/* integrator.c */
void sp_hit_finish(const Scene *sc, const Ray *ray, Hit *hit);      /* fills P, Po, Ng, Ns, wo, uv, obj, mat, front */
int sp_trace(const Scene *sc, const Ray *ray, Hit *hit);            /* triangles + particles + clip plane, finished hit */
v3 sp_shadow(const Scene *sc, v3 P, v3 Ng, v3 wi, float dist, RNG *rng); /* transmittance toward a light (handles glass, volumes) */
void sp_shade(const Scene *sc, const Hit *hit, MatSample *ms, RNG *rng); /* constants + textures + procedural layers */
void sp_film_alloc(Film *f, int w, int h);
void sp_render(Scene *sc, Film *film);

/* bsdf.c   All directions unit, pointing away from the surface. Returned f already includes |cos(wi, Ns)|. */
enum { SP_LOBE_DIFFUSE = 1, SP_LOBE_GLOSSY = 2, SP_LOBE_SPECULAR = 4, SP_LOBE_TRANSMIT = 8, SP_LOBE_SSS = 16 };
typedef struct { v3 wi; v3 weight; float pdf; int flags; } BsdfSample;   /* weight = f*cos/pdf */
v3 sp_bsdf_eval(const MatSample *ms, const Hit *hit, v3 wi, float *pdf);
int sp_bsdf_sample(const MatSample *ms, const Hit *hit, RNG *rng, BsdfSample *out);
/* Subsurface: relocate the shading point for a diffuse event. Returns 0 if not applicable. On success `hit` is
   replaced by the exit point (P, Ng, Ns updated) and *weight multiplies the path throughput. */
int sp_sss_sample(const Scene *sc, Hit *hit, const MatSample *ms, RNG *rng, v3 *weight);

/* procs.c */
typedef struct { const char *name; float def[4]; int n; const char *doc; } SpParamDef;
typedef struct {
    const char *name; const char *doc;
    const SpParamDef *params; int nparams;
    void (*eval)(const Scene *sc, const Material *mat, const float *pp, const Hit *hit, MatSample *ms, RNG *rng);
} SpProc;
const SpProc *sp_procs(int *count);
int sp_proc_find(const char *name);
void sp_procs_init(Scene *sc);

/* lights.c */
void sp_lights_init(Scene *sc);
int sp_light_sample(const Scene *sc, v3 P, RNG *rng, LightSample *ls);       /* 0 = no light */
/* Does the ray hit an area light before tmax? Returns light index or -1; fills emitted radiance toward the ray origin
   and the pdf that sp_light_sample would have produced for this direction (for MIS). */
int sp_lights_intersect(const Scene *sc, v3 o, v3 d, float tmax, int camera_ray, v3 *Le, float *pdf, float *t);
v3 sp_env_eval(const Scene *sc, v3 dir);                 /* environment radiance (lighting) */
v3 sp_env_background(const Scene *sc, v3 dir, float sx, float sy, float *alpha); /* what the camera sees on a miss; sx,sy in 0..1 */
float sp_env_pdf(const Scene *sc, v3 dir);               /* pdf sp_light_sample would give for this env direction */
int sp_env_load(Scene *sc, void *env_json /* cJSON* */);  /* builds sc->env from JSON (hdr file or procedural) */

/* volume.c */
void sp_volume_init(Scene *sc);
/* Single path segment through all volumes: in-scattered radiance Ls and transmittance Tr over [0,tmax]. */
void sp_volume_segment(const Scene *sc, v3 o, v3 d, float tmax, RNG *rng, v3 *Ls, v3 *Tr);
v3 sp_volume_transmittance(const Scene *sc, v3 o, v3 d, float tmax, RNG *rng);
int sp_volume_load(Scene *sc, void *vol_json /* cJSON* */);

/* particles.c */
void sp_particles_init(Scene *sc);
int sp_particles_intersect(const Scene *sc, const Ray *ray, Hit *hit, MatSample *ms_out_opt); /* closest; fills full hit */
int sp_particles_load(Scene *sc, void *part_json /* cJSON* */);
void sp_particles_shade(const Scene *sc, const Hit *hit, MatSample *ms); /* particles: per-particle base colour + emission for hits with tri < 0 */
float sp_particles_emission(const Scene *sc, const Ray *ray, v3 *Le, float *tnear); /* emissive particles along a ray: premultiplied radiance, returns transmittance; exact alpha */

/* denoise.c / post.c / film.c */
void sp_denoise(const Scene *sc, Film *film);                                  /* filters film->beauty in place */
void sp_post(const Scene *sc, const Film *film, unsigned char *rgba8);         /* w*h*4 */
int sp_write_npy_f32(const char *path, const float *data, int h, int w, int c);
int sp_write_npy_i32(const char *path, const int *data, int h, int w);
float *sp_read_npy_f32(const char *path, int *h, int *w, int *c);
int sp_write_png(const char *path, const unsigned char *rgba, int w, int h);
float *sp_load_hdr(const char *path, int *w, int *h);     /* .hdr (Radiance) or .npy float32 HxWx3 */
int sp_film_save(const Scene *sc, const Film *film, const char *prefix);
int sp_film_load(Film *film, const char *prefix);

double sp_now(void);
void sp_light_parse_ext(Scene *sc, int light_index, void *light_json /* cJSON* */); /* lights: reads "style"/"gobo*" keys of one light; call after the light is appended */
void sp_post_parse_ext(PostSettings *ps, const void *post_json /* cJSON* of the "post" object */);   /* post: extended keys -> ps->pp[] */
#endif
