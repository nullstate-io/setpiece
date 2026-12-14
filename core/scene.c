/* scene.c - resolved-scene JSON -> Scene. The JSON here is the LOW-LEVEL format written by the Python front end
 * (see docs/CORE_SCENE_FORMAT.md). Everything is explicit: no presets, no auto-framing. */
#include "setpiece.h"
#include "third_party/cJSON.h"

static cJSON *J(const cJSON *o, const char *k) { return o ? cJSON_GetObjectItemCaseSensitive(o, k) : NULL; }
static float jf(const cJSON *o, const char *k, float d) { cJSON *v = J(o, k); return cJSON_IsNumber(v) ? (float)v->valuedouble : (cJSON_IsBool(v) ? (float)cJSON_IsTrue(v) : d); }
static int ji(const cJSON *o, const char *k, int d) { cJSON *v = J(o, k); return cJSON_IsNumber(v) ? (int)v->valuedouble : (cJSON_IsBool(v) ? cJSON_IsTrue(v) : d); }
static const char *js(const cJSON *o, const char *k, const char *d) { cJSON *v = J(o, k); return cJSON_IsString(v) ? v->valuestring : d; }
static v3 jv3(const cJSON *o, const char *k, v3 d) {
    cJSON *v = J(o, k);
    if (cJSON_IsNumber(v)) return v3s((float)v->valuedouble);
    if (!cJSON_IsArray(v) || cJSON_GetArraySize(v) < 3) return d;
    return V3((float)cJSON_GetArrayItem(v, 0)->valuedouble, (float)cJSON_GetArrayItem(v, 1)->valuedouble, (float)cJSON_GetArrayItem(v, 2)->valuedouble);
}
int sp_json_m34(const cJSON *v, m34 *out) { /* 16 (row-major 4x4) or 12 (row-major 3x4) numbers */
    *out = m34_identity();
    if (!cJSON_IsArray(v)) return 0;
    int n = cJSON_GetArraySize(v);
    if (n != 16 && n != 12) return 0;
    for (int i = 0; i < 12; i++) out->m[i] = (float)cJSON_GetArrayItem(v, i)->valuedouble;
    return 1;
}

void sp_material_default(Material *m) {
    memset(m, 0, sizeof *m);
    strcpy(m->name, "default");
    m->k.base = V3(0.8f, 0.8f, 0.8f); m->k.roughness = 0.5f; m->k.specular = 1.0f; m->k.specular_tint = V3(1, 1, 1);
    m->k.ior = 1.5f; m->k.clearcoat_roughness = 0.03f; m->k.sheen_tint = V3(1, 1, 1); m->k.sheen_roughness = 0.5f;
    m->k.sss_radius = V3(0.01f, 0.01f, 0.01f); m->k.thin_film_ior = 1.38f; m->k.opacity = 1.0f; m->k.aniso_dir = V3(1, 0, 0);
    m->tex_base = -1;
}
int sp_material_find(const Scene *sc, const char *name) {
    for (int i = 0; i < sc->nmaterials; i++) if (!strcmp(sc->materials[i].name, name)) return i;
    return -1;
}
int sp_material_add(Scene *sc, const Material *m) {
    int n = sc->nmaterials;
    if (n == 0 || sc->materials == NULL) sc->materials = malloc(sizeof(Material) * 16);
    else if (n >= 16 && (n & (n - 1)) == 0) sc->materials = realloc(sc->materials, sizeof(Material) * (size_t)n * 2);
    sc->materials[n] = *m;
    return sc->nmaterials++;
}

int sp_material_parse(Scene *sc, void *vj, Material *m) {
    (void)sc;
    const cJSON *j = vj;
    sp_material_default(m);
    snprintf(m->name, SP_NAME, "%s", js(j, "name", "unnamed"));
    MatSample *k = &m->k;
    k->base = jv3(j, "base", jv3(j, "color", k->base));
    k->metallic = jf(j, "metallic", 0); k->roughness = jf(j, "roughness", 0.5f);
    k->specular = jf(j, "specular", 1); k->specular_tint = jv3(j, "specular_tint", k->specular_tint);
    k->ior = jf(j, "ior", 1.5f); k->transmission = jf(j, "transmission", 0);
    v3 ac = jv3(j, "absorption_color", V3(1, 1, 1)); float ad = jf(j, "absorption_dist", 0.01f);
    k->absorption = V3(-logf(fmaxf(ac.x, 1e-4f)) / ad, -logf(fmaxf(ac.y, 1e-4f)) / ad, -logf(fmaxf(ac.z, 1e-4f)) / ad);
    k->anisotropy = jf(j, "anisotropy", 0); k->aniso_dir = jv3(j, "aniso_dir", k->aniso_dir);
    k->clearcoat = jf(j, "clearcoat", 0); k->clearcoat_roughness = jf(j, "clearcoat_roughness", 0.03f);
    k->sheen = jf(j, "sheen", 0); k->sheen_tint = jv3(j, "sheen_tint", k->sheen_tint); k->sheen_roughness = jf(j, "sheen_roughness", 0.5f);
    k->subsurface = jf(j, "subsurface", 0); k->sss_radius = jv3(j, "sss_radius", k->sss_radius);
    k->thin_film = jf(j, "thin_film", 0); k->thin_film_ior = jf(j, "thin_film_ior", 1.38f);
    k->emission = v3scale(jv3(j, "emission", V3(0, 0, 0)), jf(j, "emission_strength", 1));
    k->opacity = jf(j, "opacity", 1);
    m->thin = ji(j, "thin", 0); m->shadow_catcher = ji(j, "shadow_catcher", 0); m->no_shadow = ji(j, "no_shadow", 0);
    m->camera_invisible = ji(j, "camera_invisible", 0); m->no_clip = ji(j, "no_clip", 0);
    snprintf(m->cap_name, SP_NAME, "%s", js(j, "cap_material", ""));
    /* EXT:material-keys -- module owners may append parsing of NEW material keys below this line (additive only) */
    k->thin_walled = m->thin; /* bsdf: the BSDF needs the thin-walled flag at the shading point */
    cJSON *procs = J(j, "procs"), *pj;
    cJSON_ArrayForEach(pj, procs) {
        if (m->nprocs >= SP_MAX_PROCS) { fprintf(stderr, "setpiece: material %s: too many proc layers\n", m->name); break; }
        const char *type = js(pj, "type", "");
        int pi = sp_proc_find(type);
        if (pi < 0) { fprintf(stderr, "setpiece: material %s: unknown proc '%s' (ignored)\n", m->name, type); continue; }
        int nprocs; const SpProc *P = &sp_procs(&nprocs)[pi];
        float *pp = m->pp[m->nprocs];
        for (int i = 0; i < P->nparams && i < SP_PP / 4; i++) {
            memcpy(pp + 4 * i, P->params[i].def, sizeof(float) * 4);
            cJSON *v = J(pj, P->params[i].name);
            if (cJSON_IsNumber(v)) { pp[4 * i] = (float)v->valuedouble; if (P->params[i].n > 1) pp[4 * i + 1] = pp[4 * i + 2] = pp[4 * i]; }
            else if (cJSON_IsBool(v)) pp[4 * i] = (float)cJSON_IsTrue(v);
            else if (cJSON_IsArray(v)) for (int c = 0; c < 4 && c < cJSON_GetArraySize(v); c++) pp[4 * i + c] = (float)cJSON_GetArrayItem(v, c)->valuedouble;
        }
        cJSON *u; /* warn about unknown keys: catches typos made by AI callers */
        cJSON_ArrayForEach(u, pj) {
            if (!strcmp(u->string, "type")) continue;
            int ok = 0; for (int i = 0; i < P->nparams; i++) if (!strcmp(P->params[i].name, u->string)) ok = 1;
            if (!ok) fprintf(stderr, "setpiece: material %s: proc %s has no parameter '%s'\n", m->name, type, u->string);
        }
        m->proc[m->nprocs++] = pi;
    }
    return 1;
}

static void parse_camera(Scene *sc, const cJSON *j) {
    Camera *c = &sc->cam; memset(c, 0, sizeof *c);
    c->pos = jv3(j, "pos", V3(0, -3, 1));
    v3 target = jv3(j, "target", V3(0, 0, 0)), up = jv3(j, "up", V3(0, 0, 1));
    if (!(v3len(v3sub(target, c->pos)) > 1e-9f)) { fprintf(stderr, "setpiece: camera.pos equals camera.target: no view direction (looking along +Y instead)\n"); target = v3add(c->pos, V3(0, 1, 0)); }
    c->fwd = v3norm(v3sub(target, c->pos));
    if (fabsf(v3dot(c->fwd, v3norm(up))) > 0.999f) up = V3(0, 1, 0);
    c->right = v3norm(v3cross(c->fwd, up)); c->up = v3cross(c->right, c->fwd);
    float roll = jf(j, "roll", 0) * SP_PI / 180;
    if (roll != 0) { v3 r = v3add(v3scale(c->right, cosf(roll)), v3scale(c->up, sinf(roll))); c->up = v3cross(r, c->fwd); c->right = r; }
    c->ortho = !strcmp(js(j, "type", "persp"), "ortho");
    float fov = jf(j, "fov", 0), focal = jf(j, "focal_mm", 0), sensor_h = jf(j, "sensor_height_mm", 24);
    if (fov <= 0) fov = focal > 0 ? 2 * atanf(sensor_h * 0.5f / focal) * 180 / SP_PI : 35;
    c->tan_half_fov = tanf(fov * 0.5f * SP_PI / 180);
    c->ortho_height = jf(j, "ortho_height", 1);
    c->lens_radius = jf(j, "aperture", 0);
    float fstop = jf(j, "fstop", 0);
    if (fstop > 0) { if (focal <= 0) focal = sensor_h * 0.5f / c->tan_half_fov; c->lens_radius = focal / (2 * fstop) * 0.001f; }
    c->focus_dist = jf(j, "focus_dist", v3len(v3sub(target, c->pos)));
    if (J(j, "focus_point")) c->focus_dist = v3dot(v3sub(jv3(j, "focus_point", target), c->pos), c->fwd);
    c->blades = ji(j, "blades", 0); c->blade_rotation = jf(j, "blade_rotation", 0) * SP_PI / 180;
    cJSON *sh = J(j, "shift");
    if (cJSON_IsArray(sh) && cJSON_GetArraySize(sh) >= 2) { c->shift_x = (float)cJSON_GetArrayItem(sh, 0)->valuedouble; c->shift_y = (float)cJSON_GetArrayItem(sh, 1)->valuedouble; }
    c->clip_near = jf(j, "clip_near", 0);
    cJSON *cp = J(j, "clip_plane");
    if (cp) { c->has_clip_plane = 1; c->clip_n = v3norm(jv3(cp, "normal", V3(1, 0, 0))); c->clip_d = v3dot(c->clip_n, jv3(cp, "point", V3(0, 0, 0))); }
}

static void parse_light(Scene *sc, const cJSON *j) {
    Light L; memset(&L, 0, sizeof L);
    const char *t = js(j, "type", "rect");
    snprintf(L.name, SP_NAME, "%s", js(j, "name", t));
    L.type = !strcmp(t, "rect") ? SP_LIGHT_RECT : !strcmp(t, "disk") ? SP_LIGHT_DISK : !strcmp(t, "sphere") ? SP_LIGHT_SPHERE :
             !strcmp(t, "point") ? SP_LIGHT_POINT : !strcmp(t, "spot") ? SP_LIGHT_SPOT : !strcmp(t, "sun") ? SP_LIGHT_SUN : -1;
    if (L.type < 0) { fprintf(stderr, "setpiece: unknown light type '%s'\n", t); return; }
    L.pos = jv3(j, "pos", V3(0, 0, 2));
    if (J(j, "dir")) L.n = v3norm(jv3(j, "dir", V3(0, 0, -1)));
    else L.n = v3norm(v3sub(jv3(j, "target", V3(0, 0, 0)), L.pos));
    v3 up = fabsf(L.n.z) > 0.999f ? V3(0, 1, 0) : V3(0, 0, 1);
    L.u = v3norm(v3cross(L.n, up)); L.v = v3cross(L.u, L.n);
    float roll = jf(j, "roll", 0) * SP_PI / 180;
    if (roll != 0) { v3 u = v3add(v3scale(L.u, cosf(roll)), v3scale(L.v, sinf(roll))); L.v = v3cross(u, L.n); L.u = u; }
    cJSON *sz = J(j, "size");
    if (cJSON_IsArray(sz) && cJSON_GetArraySize(sz) >= 2) { L.hw = 0.5f * (float)cJSON_GetArrayItem(sz, 0)->valuedouble; L.hh = 0.5f * (float)cJSON_GetArrayItem(sz, 1)->valuedouble; }
    else if (cJSON_IsNumber(sz)) L.hw = L.hh = 0.5f * (float)sz->valuedouble;
    else L.hw = L.hh = 0.5f;
    if (J(j, "radius")) L.hw = L.hh = jf(j, "radius", 0.1f);
    v3 color = jv3(j, "color", V3(1, 1, 1));
    float power = jf(j, "power", 100);
    L.spread = jf(j, "spread", 1); L.camera_visible = ji(j, "camera_visible", 0); L.reflect_visible = ji(j, "reflect_visible", 1);
    switch (L.type) {
    case SP_LIGHT_RECT: L.area = 4 * L.hw * L.hh; L.radiance = v3scale(color, power / (L.area * SP_PI)); break;
    case SP_LIGHT_DISK: L.area = SP_PI * L.hw * L.hw; L.radiance = v3scale(color, power / (L.area * SP_PI)); break;
    case SP_LIGHT_SPHERE: L.area = 4 * SP_PI * L.hw * L.hw; L.radiance = v3scale(color, power / (L.area * SP_PI)); break;
    case SP_LIGHT_POINT: L.hw = jf(j, "radius", 0); L.radiance = v3scale(color, power / (4 * SP_PI)); break;
    case SP_LIGHT_SPOT: {
        L.hw = jf(j, "radius", 0);
        float cone = jf(j, "cone", 45) * SP_PI / 180, blend = jf(j, "blend", 0.15f);
        L.spot_cos_outer = cosf(cone * 0.5f); L.spot_cos_inner = cosf(cone * 0.5f * (1 - blend));
        L.radiance = v3scale(color, power / (4 * SP_PI)); break; }
    case SP_LIGHT_SUN: L.sun_cos = cosf(jf(j, "angle", 0.53f) * 0.5f * SP_PI / 180); L.radiance = v3scale(color, jf(j, "irradiance", jf(j, "strength", 3))); break;
    }
    if (J(j, "radiance")) L.radiance = jv3(j, "radiance", L.radiance);
    if ((L.type <= SP_LIGHT_SPHERE && !(L.area > 0)) || !(v3dot(L.n, L.n) > 0.5f))
        fprintf(stderr, "setpiece: light '%s' has zero size or no direction (pos == target / dir 0): it emits nothing\n", L.name);
    L.inv_area = L.area > 0 ? 1 / L.area : 0;
    sc->lights = realloc(sc->lights, sizeof(Light) * (size_t)(sc->nlights + 1));
    sc->lights[sc->nlights++] = L;
    sp_light_parse_ext(sc, sc->nlights - 1, (void *)j);
}

int sp_scene_load(Scene *sc, const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "setpiece: cannot open scene %s\n", path); return 0; }
    fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
    if (n < 0 || n > (1L << 30)) { fclose(f); fprintf(stderr, "setpiece: %s is not a readable scene file\n", path); return 0; }
    char *buf = malloc((size_t)n + 1); if (fread(buf, 1, (size_t)n, f) != (size_t)n) { fclose(f); fprintf(stderr, "setpiece: %s is not a readable scene file\n", path); return 0; } buf[n] = 0; fclose(f);
    cJSON *root = cJSON_Parse(buf);
    if (!root) { fprintf(stderr, "setpiece: scene JSON parse error near: %.60s\n", cJSON_GetErrorPtr() ? cJSON_GetErrorPtr() : "?"); return 0; }
    if (!cJSON_IsObject(root)) { fprintf(stderr, "setpiece: scene file must be a JSON object\n"); return 0; }
    snprintf(sc->base_dir, sizeof sc->base_dir, "%s", path);
    char *slash = strrchr(sc->base_dir, '/'); if (slash) slash[1] = 0; else strcpy(sc->base_dir, "./");

    const cJSON *r = J(root, "render");
    RenderSettings *rs = &sc->rs;
    rs->width = ji(r, "width", 960); rs->height = ji(r, "height", 640); rs->spp = ji(r, "spp", 16); rs->min_spp = ji(r, "min_spp", 4);
    rs->max_depth = ji(r, "max_depth", 6); rs->threads = ji(r, "threads", 0); rs->seed = (uint32_t)ji(r, "seed", 1);
    rs->clamp_indirect = jf(r, "clamp", 8.0f); rs->adaptive = jf(r, "adaptive", 0); rs->time_limit = jf(r, "time_limit", 0);
    rs->transparent_bg = ji(r, "transparent_bg", 0);
    rs->diffuse_depth = ji(r, "diffuse_depth", rs->max_depth); rs->glossy_depth = ji(r, "glossy_depth", rs->max_depth);
    rs->transmission_depth = ji(r, "transmission_depth", rs->max_depth > 12 ? rs->max_depth : 12);
    snprintf(rs->denoise, sizeof rs->denoise, "%s", js(r, "denoise", "auto"));
    if (getenv("SETPIECE_THREADS")) rs->threads = atoi(getenv("SETPIECE_THREADS"));
    { cJSON *jw = J(r, "width"), *jh = J(r, "height");
      double dw = cJSON_IsNumber(jw) ? jw->valuedouble : 960, dh = cJSON_IsNumber(jh) ? jh->valuedouble : 640;
      if (!(dw >= 1 && dh >= 1 && dw <= 32768 && dh <= 32768 && dw * dh <= 4.0e8)) {
          fprintf(stderr, "setpiece: render.width x height = %g x %g is not a usable image size (1..32768 each, at most 400 MP)\n", dw, dh); return 0; }
      if (rs->spp < 1) { fprintf(stderr, "setpiece: render.spp %d < 1: using 1\n", rs->spp); rs->spp = 1; }
      if (rs->min_spp < 1) rs->min_spp = 1;
      if (rs->min_spp > rs->spp) rs->min_spp = rs->spp; }

    parse_camera(sc, J(root, "camera"));

    const cJSON *p = J(root, "post");
    PostSettings *ps = &sc->post; memset(ps, 0, sizeof *ps);
    ps->exposure_ev = jf(p, "exposure", 0); ps->auto_exposure = ji(p, "auto_exposure", 0); ps->auto_key = jf(p, "auto_key", 0.18f);
    snprintf(ps->tonemap, sizeof ps->tonemap, "%s", js(p, "tonemap", "agx"));
    ps->contrast = jf(p, "contrast", 1); ps->saturation = jf(p, "saturation", 1); ps->temperature = jf(p, "temperature", 0); ps->tint = jf(p, "tint", 0);
    ps->bloom = jf(p, "bloom", 0); ps->bloom_threshold = jf(p, "bloom_threshold", 1.0f); ps->bloom_radius = jf(p, "bloom_radius", 0.02f);
    ps->glare_streaks = jf(p, "glare_streaks", 0); ps->vignette = jf(p, "vignette", 0); ps->chromatic_aberration = jf(p, "chromatic_aberration", 0);
    ps->grain = jf(p, "grain", 0); ps->sharpen = jf(p, "sharpen", 0); ps->lift = jv3(p, "lift", V3(0, 0, 0)); ps->gain = jv3(p, "gain", V3(1, 1, 1));
    sp_post_parse_ext(ps, p);

    sp_procs_init(sc);
    cJSON *it;
    cJSON_ArrayForEach(it, J(root, "textures")) {   /* [{"file": "x.png"}], referenced by index from proc params */
        char full[1024]; const char *file = js(it, "file", "");
        if (file[0] == '/') snprintf(full, sizeof full, "%s", file); else snprintf(full, sizeof full, "%s%s", sc->base_dir, file);
        sc->textures = realloc(sc->textures, sizeof(Texture) * (size_t)(sc->ntextures + 1));
        Texture *t = &sc->textures[sc->ntextures++]; memset(t, 0, sizeof *t); snprintf(t->path, sizeof t->path, "%.*s", (int)sizeof t->path - 1, full);
        t->fpx = sp_load_hdr(full, &t->w, &t->h); t->n = 3;   /* linear float RGB (8-bit files are sRGB-decoded by the loader) */
        if (!t->fpx) fprintf(stderr, "setpiece: cannot load texture %s\n", full);
    }
    cJSON_ArrayForEach(it, J(root, "materials")) { Material m; sp_material_parse(sc, it, &m); sp_material_add(sc, &m); }
    for (int i = 0; i < sc->nmaterials; i++) if (sc->materials[i].cap_name[0]) {   /* section-cap materials */
        int ci = sp_material_find(sc, sc->materials[i].cap_name);
        if (ci < 0) fprintf(stderr, "setpiece: material %s: cap_material '%s' not defined\n", sc->materials[i].name, sc->materials[i].cap_name); else sc->materials[i].cap_mat = ci + 1;
    }
    cJSON_ArrayForEach(it, J(root, "models")) {
        char full[1024]; const char *file = js(it, "file", "");
        if (file[0] == '/') snprintf(full, sizeof full, "%s", file); else snprintf(full, sizeof full, "%s%s", sc->base_dir, file);
        m34 xf; sp_json_m34(J(it, "transform"), &xf);
        if (!sp_mesh_load_glb(sc, full, &xf, it)) { fprintf(stderr, "setpiece: failed to load model %s\n", full); return 0; }
    }
    cJSON_ArrayForEach(it, J(root, "primitives")) sp_mesh_add_primitive(sc, it);
    cJSON_ArrayForEach(it, J(root, "lights")) parse_light(sc, it);
    sp_env_load(sc, J(root, "env"));
    cJSON_ArrayForEach(it, J(root, "volumes")) sp_volume_load(sc, it);
    if (J(root, "particles")) sp_particles_load(sc, J(root, "particles"));
    if (sc->cam.has_clip_plane == 0 && J(root, "clip_plane")) {
        cJSON *cp = J(root, "clip_plane");
        sc->cam.has_clip_plane = 1; sc->cam.clip_n = v3norm(jv3(cp, "normal", V3(1, 0, 0))); sc->cam.clip_d = v3dot(sc->cam.clip_n, jv3(cp, "point", V3(0, 0, 0)));
    }
    { const cJSON *cp = J(root, "clip_plane"); if (!cp) cp = J(J(root, "camera"), "clip_plane");
      const char *cap = js(cp, "cap_material", "");
      if (cap[0]) { int ci = sp_material_find(sc, cap); if (ci < 0) fprintf(stderr, "setpiece: clip_plane.cap_material '%s' not defined\n", cap); else sc->cam.clip_cap_mat = ci + 1; } }
    const cJSON *o = J(root, "output");
    snprintf(sc->out_image, sizeof sc->out_image, "%s", js(o, "image", "out.png"));
    snprintf(sc->out_prefix, sizeof sc->out_prefix, "%s", js(o, "prefix", ""));
    snprintf(sc->out_stats, sizeof sc->out_stats, "%s", js(o, "stats", ""));
    sp_mesh_finalize(sc);
    cJSON_Delete(root); free(buf);
    return 1;
}
