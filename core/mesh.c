/* mesh.c - GLB loading (cgltf), built-in primitives, object table. All geometry ends up in world space in the
 * Scene's flat triangle arrays; each glTF node (per primitive) becomes one Object. */
#include "setpiece.h"
#include "third_party/cJSON.h"
#define CGLTF_IMPLEMENTATION
#include "third_party/cgltf.h"

int sp_json_m34(const cJSON *v, m34 *out);
static cJSON *J(const cJSON *o, const char *k) { return o ? cJSON_GetObjectItemCaseSensitive(o, k) : NULL; }

static int capv, capt, capo;
static void reserve(Scene *sc, int addv, int addt) {
    if (sc->P == NULL) capv = 0;
    if (sc->tri == NULL) capt = 0;
    if (sc->nv + addv > capv) {
        capv = (sc->nv + addv) * 3 / 2 + 1024;
        sc->P = realloc(sc->P, sizeof(v3) * (size_t)capv); sc->N = realloc(sc->N, sizeof(v3) * (size_t)capv);
        sc->UV = realloc(sc->UV, sizeof(float) * 2 * (size_t)capv);
    }
    if (sc->nt + addt > capt) {
        capt = (sc->nt + addt) * 3 / 2 + 1024;
        sc->tri = realloc(sc->tri, sizeof(int) * 3 * (size_t)capt);
        sc->tri_mat = realloc(sc->tri_mat, sizeof(int) * (size_t)capt); sc->tri_obj = realloc(sc->tri_obj, sizeof(int) * (size_t)capt);
    }
}
static Object *new_object(Scene *sc, const char *name, int mat) {
    if (sc->objects == NULL) capo = 0;
    if (sc->nobjects >= capo) { capo = capo ? capo * 2 : 64; sc->objects = realloc(sc->objects, sizeof(Object) * (size_t)capo); }
    Object *o = &sc->objects[sc->nobjects++];
    memset(o, 0, sizeof *o);
    snprintf(o->name, SP_NAME, "%s", name); o->mat = mat; o->tri0 = sc->nt; o->to_object = m34_identity();
    return o;
}

static int gltf_material(Scene *sc, const cgltf_material *gm, const cJSON *model) {
    const char *name = gm && gm->name ? gm->name : "default";
    const cJSON *map = J(model, "material_map");
    const cJSON *mapped = J(map, name);
    if (cJSON_IsString(mapped)) { int i = sp_material_find(sc, mapped->valuestring); if (i >= 0) return i; fprintf(stderr, "setpiece: material_map target '%s' not defined\n", mapped->valuestring); }
    int i = sp_material_find(sc, name);
    if (i >= 0) return i;
    Material m; sp_material_default(&m); snprintf(m.name, SP_NAME, "%s", name);
    if (gm) {
        if (gm->has_pbr_metallic_roughness) {
            const cgltf_pbr_metallic_roughness *p = &gm->pbr_metallic_roughness;
            m.k.base = V3(p->base_color_factor[0], p->base_color_factor[1], p->base_color_factor[2]);
            m.k.metallic = p->metallic_factor; m.k.roughness = p->roughness_factor; m.k.opacity = p->base_color_factor[3];
        }
        m.k.emission = V3(gm->emissive_factor[0], gm->emissive_factor[1], gm->emissive_factor[2]);
        if (gm->has_emissive_strength) m.k.emission = v3scale(m.k.emission, gm->emissive_strength.emissive_strength);
        if (gm->has_transmission) m.k.transmission = gm->transmission.transmission_factor;
        if (gm->has_ior) m.k.ior = gm->ior.ior;
        if (gm->has_clearcoat) { m.k.clearcoat = gm->clearcoat.clearcoat_factor; m.k.clearcoat_roughness = gm->clearcoat.clearcoat_roughness_factor; }
        if (gm->alpha_mode == cgltf_alpha_mode_opaque) m.k.opacity = 1;
    }
    return sp_material_add(sc, &m);
}

static v3 yup_to_zup(v3 p) { return V3(p.x, -p.z, p.y); }

/* tests: open + validate a GLB. cgltf_parse_file / cgltf_load_buffers accept files whose accessors point outside their
 * buffers or whose indices exceed the vertex count; reading them was a heap overflow / segfault (tests/fuzz_scene.py glb_*).
 * cgltf_validate checks every accessor, buffer view and index bound once (a linear pass over the index data). */
#include <sys/stat.h>
static cgltf_data *glb_open(const char *path) {
    struct stat stt;
    if (stat(path, &stt) != 0) { fprintf(stderr, "setpiece: model file not found: %s\n", path); return NULL; }
    if (!S_ISREG(stt.st_mode) || stt.st_size < 20) { fprintf(stderr, "setpiece: model %s is not a GLB file (directory, empty or truncated)\n", path); return NULL; }
    cgltf_options opt; memset(&opt, 0, sizeof opt);
    cgltf_data *d = NULL;
    if (cgltf_parse_file(&opt, path, &d) != cgltf_result_success) { fprintf(stderr, "setpiece: model %s: not a valid GLB / glTF file\n", path); return NULL; }
    if (cgltf_load_buffers(&opt, d, path) != cgltf_result_success) { fprintf(stderr, "setpiece: model %s: cannot load its buffers (truncated file or missing .bin)\n", path); cgltf_free(d); return NULL; }
    if (cgltf_validate(d) != cgltf_result_success) {
        fprintf(stderr, "setpiece: model %s: invalid glTF data (an accessor or buffer view reaches outside its buffer, or an index exceeds the vertex count)\n", path);
        cgltf_free(d); return NULL; }
    return d;
}

int sp_mesh_load_glb(Scene *sc, const char *path, const m34 *model_xf, void *vmodel) {
    const cJSON *model = vmodel;
    cgltf_data *d = glb_open(path);
    if (!d) return 0;
    const cJSON *nodes_j = J(model, "nodes");
    const char *all_mat = cJSON_IsString(J(model, "material")) ? J(model, "material")->valuestring : NULL;
    int yup = !(cJSON_IsFalse(J(model, "y_up")));
    for (cgltf_size ni = 0; ni < d->nodes_count; ni++) {
        const cgltf_node *node = &d->nodes[ni];
        if (!node->mesh) continue;
        float wm[16]; cgltf_node_transform_world(node, wm); /* column-major */
        char base[SP_NAME]; snprintf(base, SP_NAME, "%s", node->name ? node->name : (node->mesh->name ? node->mesh->name : "node"));
        const cJSON *nj = J(nodes_j, base);
        m34 node_xf; sp_json_m34(J(nj, "transform"), &node_xf);
        m34 xf = m34_mul(model_xf, &node_xf);
        int hide = cJSON_IsTrue(J(nj, "hide"));
        const char *node_mat = cJSON_IsString(J(nj, "material")) ? J(nj, "material")->valuestring : all_mat;
        for (cgltf_size pi = 0; pi < node->mesh->primitives_count; pi++) {
            const cgltf_primitive *prim = &node->mesh->primitives[pi];
            if (prim->type != cgltf_primitive_type_triangles) continue;
            const cgltf_accessor *apos = NULL, *anrm = NULL, *auv = NULL;
            for (cgltf_size a = 0; a < prim->attributes_count; a++) {
                if (prim->attributes[a].type == cgltf_attribute_type_position) apos = prim->attributes[a].data;
                else if (prim->attributes[a].type == cgltf_attribute_type_normal) anrm = prim->attributes[a].data;
                else if (prim->attributes[a].type == cgltf_attribute_type_texcoord && prim->attributes[a].index == 0) auv = prim->attributes[a].data;
            }
            if (!apos) continue;
            int nv = (int)apos->count, nt = (int)((prim->indices ? prim->indices->count : apos->count) / 3);
            if (hide) continue;
            int mat = -1;
            if (node_mat) { mat = sp_material_find(sc, node_mat); if (mat < 0) fprintf(stderr, "setpiece: node %s: material '%s' not defined\n", base, node_mat); }
            if (mat < 0) mat = gltf_material(sc, prim->material, model);
            char name[SP_NAME];
            if (node->mesh->primitives_count > 1) snprintf(name, SP_NAME, "%.80s#%d", base, (int)pi); else snprintf(name, SP_NAME, "%s", base);
            reserve(sc, nv, nt);
            Object *o = new_object(sc, name, mat);
            o->to_object = m34_inverse(&xf);
            int v0 = sc->nv;
            for (int i = 0; i < nv; i++) {
                float p[3], q[3] = {0, 0, 0}, uv[2] = {0, 0};
                cgltf_accessor_read_float(apos, (cgltf_size)i, p, 3);
                v3 w = V3(wm[0] * p[0] + wm[4] * p[1] + wm[8] * p[2] + wm[12], wm[1] * p[0] + wm[5] * p[1] + wm[9] * p[2] + wm[13], wm[2] * p[0] + wm[6] * p[1] + wm[10] * p[2] + wm[14]);
                if (yup) w = yup_to_zup(w);
                sc->P[v0 + i] = m34_point(&xf, w);
                if (anrm) {
                    cgltf_accessor_read_float(anrm, (cgltf_size)i, q, 3);
                    v3 nw = V3(wm[0] * q[0] + wm[4] * q[1] + wm[8] * q[2], wm[1] * q[0] + wm[5] * q[1] + wm[9] * q[2], wm[2] * q[0] + wm[6] * q[1] + wm[10] * q[2]);
                    if (yup) nw = yup_to_zup(nw);
                    sc->N[v0 + i] = v3norm(m34_dir(&xf, nw));
                } else sc->N[v0 + i] = V3(0, 0, 0);
                if (auv) cgltf_accessor_read_float(auv, (cgltf_size)i, uv, 2);
                sc->UV[2 * (v0 + i)] = uv[0]; sc->UV[2 * (v0 + i) + 1] = uv[1];
            }
            for (int t = 0; t < nt; t++) {
                int a, b, c;
                if (prim->indices) { a = (int)cgltf_accessor_read_index(prim->indices, (cgltf_size)t * 3); b = (int)cgltf_accessor_read_index(prim->indices, (cgltf_size)t * 3 + 1); c = (int)cgltf_accessor_read_index(prim->indices, (cgltf_size)t * 3 + 2); }
                else { a = t * 3; b = t * 3 + 1; c = t * 3 + 2; }
                if (a < 0 || b < 0 || c < 0 || a >= nv || b >= nv || c >= nv) a = b = c = 0;   /* tests: never index outside this primitive (degenerate triangle, dropped by the BVH) */
                int k = sc->nt + t;
                sc->tri[3 * k] = v0 + a; sc->tri[3 * k + 1] = v0 + b; sc->tri[3 * k + 2] = v0 + c;
                sc->tri_mat[k] = mat; sc->tri_obj[k] = sc->nobjects - 1;
                if (!anrm) { /* accumulate area-weighted face normals */
                    v3 fn = v3cross(v3sub(sc->P[v0 + b], sc->P[v0 + a]), v3sub(sc->P[v0 + c], sc->P[v0 + a]));
                    sc->N[v0 + a] = v3add(sc->N[v0 + a], fn); sc->N[v0 + b] = v3add(sc->N[v0 + b], fn); sc->N[v0 + c] = v3add(sc->N[v0 + c], fn);
                }
            }
            if (!anrm) for (int i = 0; i < nv; i++) sc->N[v0 + i] = v3norm(sc->N[v0 + i]);
            sc->nv += nv; sc->nt += nt; o->ntri = nt;
        }
    }
    cgltf_free(d);
    return 1;
}

/* ---- built-in primitives ---- */
static float jf(const cJSON *o, const char *k, float d) { cJSON *v = J(o, k); return cJSON_IsNumber(v) ? (float)v->valuedouble : d; }
static v3 jv3(const cJSON *o, const char *k, v3 d) {
    cJSON *v = J(o, k);
    if (cJSON_IsNumber(v)) return v3s((float)v->valuedouble);
    if (!cJSON_IsArray(v) || cJSON_GetArraySize(v) < 3) return d;
    return V3((float)cJSON_GetArrayItem(v, 0)->valuedouble, (float)cJSON_GetArrayItem(v, 1)->valuedouble, (float)cJSON_GetArrayItem(v, 2)->valuedouble);
}
static int add_vert(Scene *sc, v3 p, v3 n, float u, float v) {
    reserve(sc, 1, 0); int i = sc->nv++;
    sc->P[i] = p; sc->N[i] = n; sc->UV[2 * i] = u; sc->UV[2 * i + 1] = v; return i;
}
static void add_tri(Scene *sc, int a, int b, int c, int mat) {
    reserve(sc, 0, 1); int k = sc->nt++;
    sc->tri[3 * k] = a; sc->tri[3 * k + 1] = b; sc->tri[3 * k + 2] = c; sc->tri_mat[k] = mat; sc->tri_obj[k] = sc->nobjects - 1;
    sc->objects[sc->nobjects - 1].ntri++;
}
int sp_mesh_add_primitive(Scene *sc, void *vj) {
    const cJSON *j = vj;
    const char *type = cJSON_IsString(J(j, "type")) ? J(j, "type")->valuestring : "plane";
    const char *mname = cJSON_IsString(J(j, "material")) ? J(j, "material")->valuestring : "default";
    int mat = sp_material_find(sc, mname);
    if (mat < 0) { Material m; sp_material_default(&m); snprintf(m.name, SP_NAME, "%s", mname); mat = sp_material_add(sc, &m); }
    const char *oname = cJSON_IsString(J(j, "name")) ? J(j, "name")->valuestring : type;
    v3 pos = jv3(j, "pos", V3(0, 0, 0));
    float yaw = jf(j, "yaw", 0) * SP_PI / 180, cy = cosf(yaw), sy = sinf(yaw);
    new_object(sc, oname, mat);
#define ROT(p) V3(pos.x + (p).x * cy - (p).y * sy, pos.y + (p).x * sy + (p).y * cy, pos.z + (p).z)
#define ROTN(p) V3((p).x * cy - (p).y * sy, (p).x * sy + (p).y * cy, (p).z)
    if (!strcmp(type, "plane")) {
        v3 s = jv3(j, "size", V3(10, 10, 0)); float hx = s.x * 0.5f, hy = s.y * 0.5f;
        v3 n = V3(0, 0, 1);
        int a = add_vert(sc, ROT(V3(-hx, -hy, 0)), n, 0, 0), b = add_vert(sc, ROT(V3(hx, -hy, 0)), n, 1, 0), c = add_vert(sc, ROT(V3(hx, hy, 0)), n, 1, 1), d = add_vert(sc, ROT(V3(-hx, hy, 0)), n, 0, 1);
        add_tri(sc, a, b, c, mat); add_tri(sc, a, c, d, mat);
    } else if (!strcmp(type, "cyc")) {
        /* seamless backdrop: floor from y=-front to the sweep, quarter-circle of `radius`, wall up to `height`; wall at +y */
        float width = jf(j, "width", 6), depth = jf(j, "depth", 2), front = jf(j, "front", 3), height = jf(j, "height", 3), rad = jf(j, "radius", 0.8f);
        int na = 24, np = na + 3; float py[32], pz[32], ny[32], nz[32];
        py[0] = -front; pz[0] = 0; ny[0] = 0; nz[0] = 1;
        for (int i = 0; i <= na; i++) { float a = (SP_PI / 2) * i / na; py[1 + i] = depth - rad + rad * sinf(a); pz[1 + i] = rad - rad * cosf(a); ny[1 + i] = -sinf(a); nz[1 + i] = cosf(a); }
        py[np - 1] = depth; pz[np - 1] = height; ny[np - 1] = -1; nz[np - 1] = 0;
        int first = sc->nv;
        for (int i = 0; i < np; i++) for (int s = 0; s < 2; s++) { v3 p = V3((s ? 0.5f : -0.5f) * width, py[i], pz[i]), n = V3(0, ny[i], nz[i]); add_vert(sc, ROT(p), ROTN(n), (float)s, (float)i / np); }
        for (int i = 0; i < np - 1; i++) { int a = first + 2 * i; add_tri(sc, a, a + 1, a + 3, mat); add_tri(sc, a, a + 3, a + 2, mat); }
    } else if (!strcmp(type, "sphere")) {
        float r = jf(j, "radius", 0.5f); int nu = 64, nv = 32, first = sc->nv;
        for (int iv = 0; iv <= nv; iv++) for (int iu = 0; iu <= nu; iu++) {
            float th = SP_PI * iv / nv, ph = 2 * SP_PI * iu / nu; v3 n = V3(sinf(th) * cosf(ph), sinf(th) * sinf(ph), cosf(th));
            add_vert(sc, v3add(pos, v3scale(n, r)), n, (float)iu / nu, (float)iv / nv);
        }
        for (int iv = 0; iv < nv; iv++) for (int iu = 0; iu < nu; iu++) { int a = first + iv * (nu + 1) + iu, b = a + nu + 1; add_tri(sc, a, b, b + 1, mat); add_tri(sc, a, b + 1, a + 1, mat); }
    } else if (!strcmp(type, "box")) {
        v3 s = v3scale(jv3(j, "size", V3(1, 1, 1)), 0.5f);
        static const float F[6][3] = {{1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}, {0, 0, 1}, {0, 0, -1}};
        for (int f = 0; f < 6; f++) {
            v3 n = V3(F[f][0], F[f][1], F[f][2]), t, b; sp_onb(n, &t, &b);
            int q[4];
            for (int c = 0; c < 4; c++) { float a = (c == 0 || c == 3) ? -1.0f : 1.0f, bb = (c < 2) ? -1.0f : 1.0f; v3 l = v3add(n, v3add(v3scale(t, a), v3scale(b, bb))); q[c] = add_vert(sc, ROT(v3mul(l, s)), ROTN(n), a, bb); }
            add_tri(sc, q[0], q[1], q[2], mat); add_tri(sc, q[0], q[2], q[3], mat);
        }
    } else { fprintf(stderr, "setpiece: unknown primitive '%s'\n", type); sc->nobjects--; return 0; }
    return 1;
}

void sp_mesh_finalize(Scene *sc) {
    sc->tri_ng = realloc(sc->tri_ng, sizeof(v3) * (size_t)(sc->nt + 1));
    sc->bmin = v3s(SP_INF); sc->bmax = v3s(-SP_INF);
    for (int o = 0; o < sc->nobjects; o++) { sc->objects[o].bmin = v3s(SP_INF); sc->objects[o].bmax = v3s(-SP_INF); }
    for (int t = 0; t < sc->nt; t++) {
        v3 a = sc->P[sc->tri[3 * t]], b = sc->P[sc->tri[3 * t + 1]], c = sc->P[sc->tri[3 * t + 2]];
        sc->tri_ng[t] = v3norm(v3cross(v3sub(b, a), v3sub(c, a)));
        Object *o = &sc->objects[sc->tri_obj[t]];
        o->bmin = v3min(o->bmin, v3min(a, v3min(b, c))); o->bmax = v3max(o->bmax, v3max(a, v3max(b, c)));
    }
    for (int o = 0; o < sc->nobjects; o++) if (sc->objects[o].ntri) { sc->bmin = v3min(sc->bmin, sc->objects[o].bmin); sc->bmax = v3max(sc->bmax, sc->objects[o].bmax); }
}

int sp_mesh_info(const char *path) {
    Scene *sc = calloc(1, sizeof(Scene));
    m34 id = m34_identity();
    if (!sp_mesh_load_glb(sc, path, &id, NULL)) { fprintf(stderr, "setpiece: cannot load %s\n", path); return 1; }
    sp_mesh_finalize(sc);
    printf("{\"file\":\"%s\",\"triangles\":%d,\"vertices\":%d,\"bbox\":[[%g,%g,%g],[%g,%g,%g]],\n\"nodes\":[", path, sc->nt, sc->nv,
           sc->bmin.x, sc->bmin.y, sc->bmin.z, sc->bmax.x, sc->bmax.y, sc->bmax.z);
    for (int i = 0; i < sc->nobjects; i++) {
        Object *o = &sc->objects[i];
        printf("%s\n{\"name\":\"%s\",\"material\":\"%s\",\"triangles\":%d,\"bbox\":[[%g,%g,%g],[%g,%g,%g]]}", i ? "," : "", o->name, sc->materials[o->mat].name, o->ntri,
               o->bmin.x, o->bmin.y, o->bmin.z, o->bmax.x, o->bmax.y, o->bmax.z);
    }
    printf("],\n\"materials\":[");
    for (int i = 0; i < sc->nmaterials; i++) {
        Material *m = &sc->materials[i];
        printf("%s\n{\"name\":\"%s\",\"base\":[%g,%g,%g],\"metallic\":%g,\"roughness\":%g}", i ? "," : "", m->name, m->k.base.x, m->k.base.y, m->k.base.z, m->k.metallic, m->k.roughness);
    }
    printf("]}\n");
    return 0;
}
