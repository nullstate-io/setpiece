"""`setpiece spec [topic]`: self-documentation written for an LLM caller. Compact, example-first, assembled live from
the preset tables, data files, `setpiece_core procs` and the rigs/effects modules, so it cannot go stale."""
import json, os
from . import core, glb, materials as M, shots as S, stages as ST, scene as SC

TOPICS = ["overview", "scene", "shots", "stages", "sets", "lighting", "environments", "materials", "procs", "effects", "looks", "post", "quality", "qa", "core"]


def _table(rows, width=26):
    return "\n".join("  %-*s %s" % (width, a, b) for a, b in rows)


def overview(arg=None):
    models = glb.available_models()
    return """SETPIECE - headless path tracer for AI callers. One JSON in, one image + one JSON result out.

MINIMAL SCENE (everything else has a default):
  {"subject": "models/m16/m16.glb", "shot": "hero"}
RICHER:
  {"subject": "m16", "shot": "catalog_profile", "stage": "seamless_white", "lighting": "catalog_even",
   "materials": {"walnut.*": "walnut_oiled"}, "view": {"fill": 0.9}, "quality": "draft", "output": "out/m16.png"}

COMMANDS
  setpiece render scene.json [--set key=value ...] [--quality draft] [--out x.png] [--dry-run]   render; stdout = one JSON result
  setpiece quick model.glb [--shot hero] [--view k=v,..] [--stage s] [--lighting r] [--look l] [--size 900] [--out x.png] [--no-qa]
                               zero-config render of a GLB (quality draft; --size is the full-quality width, draft halves it)
  setpiece regrade image.png [--exposure +1] [--look name] [--set contrast=1.1] [--apply-qa] [-o new.png]
                               post-only change of a finished render in 1-2 s, no re-trace (render with "keep_aovs": true)
  setpiece info model.glb          nodes, materials, bbox, manifest hints, how materials auto-assign
  setpiece spec [topic] [term]     this documentation; topics: %s
  setpiece materials [query]       search material presets
  setpiece sheet a.png b.png -o sheet.png     labelled contact sheet (look at many renders in one image)
  setpiece turntable scene.json|model.glb [--frames 48] [--fps 24] [-o turn.mp4]
  setpiece check image.png         re-run QA on a finished render
  --dry-run (render, quick)    validate every name / key / path and show what would be rendered, in under a second
  --time-limit N (render, quick)   the best image traceable in N seconds (progressive); use it on a loaded machine
  setpiece doctor                  verify the installation (build, optional modules, 2-second smoke render)

RESULT (stdout, single JSON object): ok, status, next, image, size, seconds{}, camera{azimuth,elevation,distance,dof,framed_bounds_ndc},
  materials{assigned{glb material: preset (why)}, unmatched[]}, qa{ok,score,issues[{code,severity,message,fix,hint,apply}],rounds,fixes},
  warnings[{code,message,did_you_mean,valid,fix}], core_scene (path of the resolved low-level JSON).
  READ `status` FIRST: ok | ok_with_warnings | qa_errors | unchecked. `ok: true` only means an image file was written.
  `next` is one sentence saying what to do; each qa issue's `apply` says which scene key or command fixes it.
ERRORS: {"ok": false, "error": {code, message, key, did_you_mean, valid, fix}}; nothing is rendered.
EXIT CODES: 0 ok | 1 render failed | 2 usage / scene error | 3 rendered but QA errors remain.
Human-readable progress goes to stderr only. Same scene + seed = same image.

WORKFLOW THAT SAVES TIME: --dry-run to validate; iterate with --quality preview or draft at a small "size";
read result.status / qa.issues[].apply / warnings[].fix; fix exposure and grade with `setpiece regrade` (no re-trace);
switch to standard/final only for the keeper. QA never re-traces at preview and at most once at draft.
Conventions: metres, Z up, subject front faces -Y; azimuth 0 = camera in front, 90 = camera on +X side.
Models here: %s
MORE DOCS: SKILL.md (the one file to load: choosing shot/stage/lighting/materials per subject, timings, pitfalls),
  docs/TUTORIAL.md (worked walkthrough), docs/COOKBOOK.md (recipes), docs/TROUBLESHOOTING.md (symptom -> fix), llms.txt (index).
""" % (", ".join(TOPICS), ", ".join(models) if models else "(none under models/ yet; pass any .glb path)")


def scene(arg=None):
    rows = [(k, v) for k, v in SC.SCENE_KEYS.items()]
    return "SCENE KEYS (JSON, // comments allowed; YAML accepted). Only `subject` is required.\n" + _table(rows, 15) + """

SUBJECT entries: "file" (path or model name), "position" [x,y,z] m, "rotation" [rx,ry,rz] deg, "scale", "hide",
  "on_floor" (true = drop this subject on z=0 by itself; default: the whole group is dropped together so
  assemblies modelled in one coordinate system stay assembled), "lay_flat" (rest on the largest flat side).
VIEW keys (override the shot preset):
""" + _table(S.VIEW_KEYS.items(), 15) + """

EXAMPLE
  {"subject": ["models/camera_body/camera_body.glb", "models/camera_lens/camera_lens.glb"],
   "shot": "hero", "view": {"azimuth": 40, "fill": 0.75, "focus_on": "front_ring"},
   "stage": "gloss_black", "lighting": {"rig": "glass_strips", "intensity": 1.2},
   "materials": {"leatherette.*": "leatherette_black", "node:shutter_button": "steel_polished"},
   "look": {"name": "glamour", "exposure": 0.3}, "quality": "draft", "size": [1800, 1200], "seed": 1}
--set examples: --set shot=macro --set view.look_at=trigger --set quality=draft --set 'size=[900,600]'
Files written next to the output: <output>.core.json (resolved low-level scene), <output>.stats.json, <output>.result.json.
"""


def shots(arg=None):
    rows = []
    rigs = SC.rig_names()
    for name, s in S.SHOTS.items():
        v = s["view"]
        lens = "az %s el %s %gmm fill %s dof %s" % (v.get("azimuth"), v.get("elevation"), v.get("focal_mm"), v.get("fill"), v.get("dof"))
        lt = s.get("lighting")
        lt = next((x for x in lt if x in rigs), lt[-1]) if isinstance(lt, (list, tuple)) else lt
        rows.append((name, "%s [%s | stage %s, lighting %s, look %s]" % (s["doc"], lens, s.get("stage"), lt, SC.shot_look(s))))
    return "SHOTS (\"shot\": name). Framing is solved exactly: the subject fills `fill` of the frame, centred.\n" + _table(rows, 19) + \
        "\nOverride any part with \"view\": {...} (see `setpiece spec scene`). Output aspect comes from \"size\"."


def stages(arg=None):
    rows = [(n, s["doc"]) for n, s in ST.STAGES.items()]
    return "STAGES (\"stage\": name or {\"name\": name, ...options}). The subject's lowest point rests on the stage (z = 0).\n" + _table(rows, 19)


def sets(arg=None):
    from . import sets as SE
    return SE.spec_text(arg)


def lighting(arg=None):
    rows = sorted(SC.rig_names().items())
    return "LIGHTING (\"lighting\": rig name | {\"rig\": name, \"intensity\": 1.0, \"key_side\": \"left|right\", ...} | [core lights]).\n" \
        "Rigs are placed relative to the camera and scaled to the subject. A near-miss name is corrected (warning name_corrected);\n" \
        "an unknown name falls back to 'three_point' (warning unknown_rig).\n" \
        "Options for every rig: intensity (1), key_side left|right, warmth -1..1, contrast, rim (multiplier on rim lights),\n" \
        "  env_strength (multiplier on the rig's environment), background, add: [core lights] (extra lights on top of the rig).\n" \
        "  e.g. {\"rig\": \"product_dark\", \"intensity\": 1.3, \"rim\": 2, \"key_side\": \"right\"}\n" + _table(rows, 24)


def environments(arg=None):
    rows = [(n, "%s (%s)" % (e.get("doc", ""), e.get("source", ""))) for n, e in sorted(SC.env_library().items())]
    return "ENVIRONMENTS (\"environment\": name | core env dict {type,color,top,bottom,file,strength,rotation,background}).\n" + _table(rows, 24)


def materials(arg=None):
    found = M.search(arg)
    lib = M.library()
    head = "MATERIAL PRESETS (%d total%s). Use in a scene: \"materials\": {\"<regex on GLB material>\": \"<preset>\", " \
           "\"node:<regex on node>\": {\"preset\": \"<preset>\", \"override\": {\"roughness\": 0.3}}, \"*\": \"<preset for everything>\"}\n" \
           "GLB materials are auto-assigned by name (preset `match` regexes, longest match wins); `setpiece info model.glb` shows the result.\n" % (
               len(lib), ", showing %d for '%s'" % (len(found), arg) if arg else "")
    if not arg:   # compact index: names grouped by first tag (details: `setpiece spec materials <word>`)
        groups = {}
        for name, e in found:
            tags = e.get("tags") or ["untagged"]
            groups.setdefault(str(tags[0]), []).append(name)
        lines = ["  %s (%d): %s" % (t, len(ns), ", ".join(ns)) for t, ns in sorted(groups.items())]
        return head + "\n".join(lines) + "\nDetails and docs: `setpiece spec materials <word>` (matches name, tags, doc), parameters: `setpiece materials <word> --params`.\n" \
            "Inline material keys: " + ", ".join(M._MATERIAL_KEYS[1:])
    rows = []
    for name, e in found:
        tags = ",".join(map(str, e.get("tags", [])))
        rows.append((name, "%s%s" % (e.get("doc", ""), " [%s]" % tags if tags else "")))
    if not rows:
        return head + "  (no preset matches '%s'; closest names: %s)" % (arg, ", ".join(M.suggest(arg or "")) or "-")
    return head + _table(rows, 30) + "\nInline material keys: " + ", ".join(M._MATERIAL_KEYS[1:])


def procs(arg=None):
    out = ["PROCEDURAL LAYERS (inside a material: \"procs\": [{\"type\": name, param: value, ...}], up to 6, applied in order)."]
    allp = core.procs()
    if not arg:   # compact index; parameters on request
        out += ["  %-22s %s" % (p.get("name"), p.get("doc", "")) for p in allp]
        out.append("Parameters of a layer: `setpiece spec procs <name or word>`.")
        return "\n".join(out)
    for p in allp:
        if arg.lower() not in (p.get("name", "") + " " + p.get("doc", "")).lower():
            continue
        out.append("  %s - %s" % (p.get("name"), p.get("doc", "")))
        for d in p.get("params", []):
            n = int(d.get("n", 1))
            dv = d.get("default", [0])[:n]
            out.append("      %-18s default %-22s %s" % (d.get("name"), json.dumps(dv[0] if n == 1 else dv), d.get("doc", "")))
    if len(out) == 1:
        out.append("  (none reported by `setpiece_core procs`)")
    return "\n".join(out)


def effects(arg=None):
    names = SC.effect_names()
    rows = []
    for n, (mod, e) in sorted(names.items()):
        doc = e.get("doc", "") if isinstance(e, dict) else str(e)
        opts = e.get("options") or e.get("params") or e.get("opts") if isinstance(e, dict) else None
        if opts:
            doc += " | options: " + (", ".join(opts) if isinstance(opts, (list, tuple)) else json.dumps(opts))
        rows.append((n, "%s (setpiece.%s)" % (doc, mod)))
    if arg and arg in names:
        mod = SC._try_import(names[arg][0])
        opts = None
        try:
            if hasattr(mod, "effect_options"):
                opts = mod.effect_options(arg)
            elif hasattr(mod, "effect_spec"):
                sp = mod.effect_spec()
                sp = sp.get("effects", sp) if isinstance(sp, dict) else {}
                opts = sp.get(arg)
        except Exception as e:
            opts = {"error": str(e)}
        e = names[arg][1]
        try:   # particle effects also take the common options, which were not shown here
            common = (mod.effect_spec() or {}).get("common_options") if hasattr(mod, "effect_spec") else None
            if common and isinstance(opts, dict):
                opts = dict(opts, common_options=dict(common, seed="integer; different arrangement", time="seconds since the effect started (default per effect)"))
        except Exception:
            pass
        return "EFFECT %s (setpiece.%s): %s\nOPTIONS: %s\nUse: \"effects\": [{\"type\": \"%s\", <option>: value}]" % (
            arg, names[arg][0], e.get("doc", "") if isinstance(e, dict) else e, json.dumps(opts, indent=1, default=str)[:3000], arg)
    head = "EFFECTS (\"effects\": [{\"type\": name, ...options}], e.g. [{\"type\": \"haze\", \"density\": 0.4}]). Effects are scaled to the subject.\n"
    head += "Options of one effect: `setpiece spec effects <name>`.\n"
    return head + (_table(rows, 22) if rows else "  (no effect modules installed: setpiece.particles / setpiece.volumes missing; effects are skipped with a warning)")


def looks(arg=None):
    rows = [(n, "%s %s" % (e.get("doc", ""), json.dumps(e.get("post", {}), separators=(",", ":")))) for n, e in sorted(SC.look_library().items())]
    return "LOOKS (\"look\": name | {\"name\": name, \"exposure\": 0.3, ...post overrides}).\n" + _table(rows, 22)


def post(arg=None):
    extra = [k for k in SC.post_keys() if k not in SC.POST_KEYS]
    return ("All accepted keys: %s\n" % ", ".join(SC.post_keys())) + ("Keys added by the installed looks: %s\n" % ", ".join(extra) if extra else "") + """POST keys (\"post\": {...} or inside \"look\": {...}); re-grading does not need a re-trace.
  exposure (EV, + brighter)   auto_exposure (bool) + auto_key (0.18)   tonemap agx|aces|filmic|linear
  contrast (1)   saturation (1)   temperature (+ warm)   tint   lift [r,g,b]   gain [r,g,b]
  bloom (0..1) bloom_threshold bloom_radius   glare_streaks   vignette (0..1)   chromatic_aberration   grain   sharpen
Example: "look": {"name": "product_clean", "exposure": 0.4, "vignette": 0.2}"""


def quality(arg=None):
    rows = [(n, "%s  [scale %s, spp %s, depth %s]" % (qd["doc"], qd["scale"], qd["spp"], qd["max_depth"])) for n, qd in SC.QUALITY.items()]
    return "QUALITY (\"quality\": name | {\"preset\": name, \"spp\": 32, \"scale\": 1.0, \"max_depth\": 8, \"denoise\": \"auto|oidn|builtin|none\"}; default standard).\n" + \
        _table(rows, 10) + "\nThreads default to every available core (env SETPIECE_THREADS=n to limit). Glass materials raise path depth automatically.\n" \
        "Denoiser: \"auto\" = Intel Open Image Denoise when the `oidn` package is installed (draft and up), else the built-in filter;\n" \
        "  \"builtin\" forces the built-in filter, \"none\" leaves the traced image. Other keys: \"min_spp\", \"adaptive\" (noise target), \"clamp\" (firefly clamp),\n" \
        "  \"time_limit\": seconds = the best image the core can trace in that time (progressive whole-frame passes, evenly sampled;\n" \
        "  also top-level \"time_limit\": N or --time-limit N). The knob for a loaded machine; QA then never re-traces.\n" \
        "QA: standard/final first render a small scout image (a few percent of the cost) and fix framing, focus, exposure and\n" \
        "  lighting on it, so the full-size trace normally runs once; after it only an ERROR may trigger one more trace.\n" \
        "  Draft allows one re-trace, preview none. Noise is reported with the sample count to ask for, not re-traced at standard.\n" \
        "Sizes: \"size\": [w, h] or " + ", ".join("%s %s" % (k, v) for k, v in S.SIZE_NAMES.items())


def qa(arg=None):
    doc = os.path.join(core.ROOT, "docs", "QA.md")
    extra = ""
    if os.path.exists(doc):
        with open(doc) as f:
            lines = f.read().splitlines()
        extra = "\nFrom docs/QA.md:\n" + "\n".join(lines[:60 if not arg else 400])
    return """QA: after every render the image is analysed (setpiece.qa.analyze on the AOVs) and fixable problems are repaired
automatically (setpiece.autofix, up to 3 rounds; exposure/grade fixes re-run post only). The final report is in
result.qa = {ok, score 0-100, issues [{code, severity error|warn|info, message, fix}], rounds, fixes}.
Exit code 3 = rendered, but error-severity issues remain: apply the `fix` hints to the scene and render again.
Disable with "qa": false. Re-check an image: setpiece check out/x.png (needs "keep_aovs": true, else it re-traces).""" + extra


def core_topic(arg=None):
    path = os.path.join(core.ROOT, "docs", "CORE_SCENE_FORMAT.md")
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return "docs/CORE_SCENE_FORMAT.md not found"


FUNCS = {"overview": overview, "scene": scene, "shots": shots, "stages": stages, "sets": sets, "lighting": lighting, "environments": environments,
         "materials": materials, "procs": procs, "effects": effects, "looks": looks, "post": post, "quality": quality, "qa": qa, "core": core_topic}


def text(topic=None, arg=None):
    topic = topic or "overview"
    if topic == "all":
        return "\n\n".join(FUNCS[t]() for t in TOPICS if t != "core")
    return FUNCS[topic](arg)


def data(topic=None, arg=None):
    """Machine-readable variant (setpiece spec --json)."""
    topic = topic or "overview"
    d = {"topic": topic}
    if topic == "shots":
        d["shots"] = S.SHOTS
    elif topic == "stages":
        d["stages"] = {n: {"doc": s["doc"], "options": s["options"]} for n, s in ST.STAGES.items()}
    elif topic == "sets":
        from . import sets as SE
        d["sets"] = SE.describe(); d["aliases"] = {k: (v if isinstance(v, str) else v[0]) for k, v in SE.ALIASES.items()}; d["common_options"] = SE.COMMON_OPTIONS
    elif topic == "lighting":
        d["rigs"] = SC.rig_names()
    elif topic == "environments":
        d["environments"] = SC.env_library()
    elif topic == "materials":
        d["materials"] = {n: {"doc": e.get("doc"), "tags": e.get("tags"), "match": e.get("match")} for n, e in M.search(arg)}
    elif topic == "procs":
        d["procs"] = core.procs()
    elif topic == "effects":
        d["effects"] = {n: dict(e if isinstance(e, dict) else {}, module=mod) for n, (mod, e) in SC.effect_names().items()}
    elif topic == "looks":
        d["looks"] = SC.look_library()
    elif topic == "quality":
        d["quality"] = SC.QUALITY; d["sizes"] = S.SIZE_NAMES
    elif topic == "scene":
        d["scene_keys"] = SC.SCENE_KEYS; d["view_keys"] = S.VIEW_KEYS; d["subject_keys"] = SC.SUBJECT_KEYS
    else:
        d["text"] = text(topic, arg)
    return d
