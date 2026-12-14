"""setpiece command line (for AI callers): stdout = exactly one JSON object (except `setpiece spec`, which prints text),
stderr = progress. Exit codes: 0 ok, 1 render failed, 2 usage/scene error, 3 rendered but QA errors remain."""
import argparse, json, os, sys, time

COMMANDS = ["render", "quick", "info", "spec", "materials", "sheet", "turntable", "check", "regrade", "doctor"]


class UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError("%s: %s" % (self.prog, message))


_REAL_STDOUT = None   # stdout is reserved for the single JSON result: stray prints from any module are sent to stderr


def _out():
    return _REAL_STDOUT or sys.stdout


def _emit(obj, code=0):
    o = _out()
    o.write(json.dumps(obj, separators=(",", ":"), default=str) + "\n")
    o.flush()
    return code


def _fail(code, message, exit_code=2, **extra):
    return _emit({"ok": False, "error": dict(code=code, message=message, **extra)}, exit_code)


def _kv(text):
    """'azimuth=60,dof=deep' or JSON -> dict"""
    if not text:
        return {}
    t = text.strip()
    if t.startswith("{"):
        return json.loads(t)
    out = {}
    for part in t.split(","):
        if "=" not in part:
            raise UsageError("expected key=value[,key=value], got '%s'" % part)
        k, v = part.split("=", 1)
        try:
            out[k.strip()] = json.loads(v)
        except ValueError:
            out[k.strip()] = v
    return out


def _dry_run(SC, spec, base, quality, out):
    """resolve only (no pre-pass, no trace): validates every name / key / path in well under a second and reports
    what WOULD be rendered. Nothing is written."""
    shot = SC.S.SHOTS.get(spec.get("shot", "hero")) if isinstance(spec.get("shot", "hero"), str) else None
    sp = dict(spec, shot="macro" if shot and shot.get("grid") else spec.get("shot", "hero")) if shot and shot.get("grid") else spec
    eff = sp.get("effects")
    r = SC.resolve(dict(sp, effects=None) if eff else sp, base, quality=quality, out=out, do_prepass=False)
    warnings = list(r["warnings"])
    fx = []
    if eff:   # effect names are validated without generating particle / volume files
        known = SC.effect_names()
        for e in ([eff] if isinstance(eff, (str, dict)) else list(eff)):
            t = e.get("type", e.get("name")) if isinstance(e, dict) else e
            if t not in known:
                raise SC.unknown("effect", t, sorted(known), hint="Run `setpiece spec effects`.")
            fx.append(t)
    c = r["core"]
    return _emit({"ok": True, "dry_run": True, "image": r["output"], "size": r["size"], "shot": r["shot"], "stage": r["stage"], "lighting": r["lighting"],
                  "quality": r["quality"]["name"], "effects": fx, "camera": r["camera"], "subject": r["subject"], "materials": r["materials"], "post": c.get("post"),
                  "render": {k: c["render"].get(k) for k in ("width", "height", "spp", "max_depth", "denoise", "time_limit") if k in c["render"]},
                  **({"section": r["section"]} if r.get("section") else {}),
                  "counts": {"lights": len(c.get("lights", [])), "primitives": len(c.get("primitives", [])), "materials": len(c.get("materials", [])), "models": len(c.get("models", []))},
                  "intent": r["intent"], "warnings": warnings,
                  "status": "dry_run", "next": "nothing was rendered; drop --dry-run to render"})


def cmd_render(a):
    from . import scene as SC
    spec, base = SC.load_spec(a.scene)
    SC.apply_sets(spec, a.set)
    if a.time_limit is not None:
        spec["time_limit"] = a.time_limit
    if a.dry_run:
        return _dry_run(SC, spec, base, a.quality, a.out)
    result, code = SC.render(spec, base, quality=a.quality, out=a.out, run_qa=not a.no_qa, verbose=a.verbose)
    return _emit(result, code)


def cmd_quick(a):
    from . import scene as SC
    spec = {"subject": a.models, "shot": a.shot}
    view = _kv(a.view)
    if view:
        spec["view"] = view
    for k in ("stage", "lighting", "look", "environment", "explode", "section"):
        v = getattr(a, k)
        if v is not None:
            try:
                spec[k] = json.loads(v)
            except ValueError:
                spec[k] = v
    if a.materials and a.materials != "auto":
        spec["materials"] = "none" if a.materials in ("none", "glb") else _kv(a.materials) if "=" in a.materials or a.materials.startswith("{") else a.materials
    if a.size:
        s = [int(x) for x in a.size.lower().replace("x", ",").split(",")] if a.size[0].isdigit() else a.size
        spec["size"] = s if not isinstance(s, list) or len(s) == 2 else [s[0], round(s[0] / 1.5)]
    SC.apply_sets(spec, a.set)
    spec.setdefault("quality", "draft")
    if a.time_limit is not None:
        spec["time_limit"] = a.time_limit
    if a.dry_run:
        return _dry_run(SC, spec, os.getcwd(), a.quality, a.out)
    result, code = SC.render(spec, os.getcwd(), quality=a.quality, out=a.out, run_qa=not a.no_qa, verbose=False)
    return _emit(result, code)


def cmd_info(a):
    from . import glb, materials as M, scene as SC
    path = glb.find_model(a.model, os.getcwd())
    if not path:
        return _fail("model_not_found", "model file not found: %s" % a.model, available=glb.available_models())
    meta = glb.load(path)
    lo, hi = meta["bbox"]
    assign, unmatched = {}, []
    for g in meta["materials"]:
        p, how = M.auto_assign(g)
        if p:
            assign[g] = "%s (%s)" % (p, how)
        else:
            unmatched.append(g)
    man = meta.get("manifest") or {}
    groups = glb.node_groups(meta)
    nodes = meta["nodes"]
    out = {"ok": True, "file": path, "triangles": meta.get("triangles"), "bbox": [lo, hi],
           "size_m": [round(hi[k] - lo[k], 5) for k in range(3)], "node_count": len(nodes), "materials": meta["materials"],
           "auto_materials": assign, "unmatched_materials": unmatched,
           "manifest": {k: man[k] for k in ("name", "title", "interface", "explode_hints") if k in man} if man else None}
    lim = len(nodes) if a.all else 60
    out["nodes"] = [dict(name=n["name"], material=n.get("material"), triangles=n.get("triangles"),
                         size_mm=[round((n["bbox"][1][k] - n["bbox"][0][k]) * 1000, 1) for k in range(3)],
                         **({"group": groups[n["name"]]} if groups.get(n["name"]) else {})) for n in nodes[:lim]]
    if len(nodes) > lim:
        out["nodes_truncated"] = "%d more; use --all" % (len(nodes) - lim)
    ext = out["size_m"]
    out["suggest"] = {"shots": (["portrait", "hero", "three_quarter"] if ext[2] > 1.2 * max(ext[0], ext[1]) else ["hero", "catalog_profile", "exploded"]),
                      "note": "front is -Y; `broadside` azimuth looks along the thinnest horizontal axis"}
    return _emit(out)


def cmd_spec(a):
    from . import spec
    topic = a.topic or "overview"
    if topic not in spec.TOPICS and topic != "all":
        import difflib
        close = difflib.get_close_matches(topic, spec.TOPICS, n=2, cutoff=0.4)
        return _fail("unknown_topic", "unknown spec topic '%s'%s" % (topic, "; did you mean '%s'?" % close[0] if close else ""), valid=spec.TOPICS, did_you_mean=close)
    if a.json:
        return _emit(spec.data(topic, a.term))
    _out().write(spec.text(topic, a.term).rstrip() + "\n")
    return 0


def cmd_materials(a):
    from . import materials as M
    q = " ".join(a.query)
    found = M.search(q)
    out = {"ok": True, "query": q, "count": len(found), "library_size": len(M.library()),
           "materials": {n: {"doc": e.get("doc", ""), "tags": e.get("tags", []), **({"params": e["params"]} if a.params or len(found) <= 3 else {})} for n, e in found}}
    if not found:
        out["did_you_mean"] = M.suggest(q)
    return _emit(out)


def cmd_sheet(a):
    from . import scene as SC
    labels = a.labels.split(",") if a.labels else None
    if labels and len(labels) != len(a.images):
        raise UsageError("--labels has %d entries for %d images" % (len(labels), len(a.images)))
    r = SC.sheet(a.images, a.out, labels=labels, cols=a.cols, cell=a.cell)
    return _emit(dict(ok=True, **r))


def cmd_turntable(a):
    from . import scene as SC
    if a.scene.lower().endswith(".glb") or not os.path.isfile(a.scene):
        spec, base = {"subject": a.scene}, os.getcwd()
    else:
        spec, base = SC.load_spec(a.scene)
    SC.apply_sets(spec, a.set)
    tt = ((spec.get("animation") or {}).get("turntable") or {}) if isinstance(spec.get("animation"), dict) else {}
    tt = tt if isinstance(tt, dict) else {}
    result, code = SC.render_turntable(spec, base, a.frames or tt.get("frames", 48), a.fps or tt.get("fps", 24), a.out or tt.get("output"), a.quality or tt.get("quality") or spec.get("quality") or "draft")
    return _emit(result, code)


def cmd_check(a):
    from . import scene as SC, core
    t = a.target
    cands = [t + ".core.json", t + ".png.core.json", t if t.endswith(".json") else ""]
    cj = next((c for c in cands if c and os.path.isfile(c)), None)
    if not cj:
        return _fail("file_not_found", "no resolved scene found for '%s' (looked for %s)" % (t, ", ".join(c for c in cands if c)),
                     fix="pass the PNG written by `setpiece render` (its .core.json must sit next to it)")
    scene = core.load_json(cj)
    prefix = scene.get("output", {}).get("prefix", "")
    warnings, timings = [], {}
    regenerated = False
    if not prefix or not os.path.exists(prefix + ".objid.npy"):
        if not prefix:
            scene["output"]["prefix"] = prefix = scene["output"]["image"][:-4]
        SC.log("AOVs missing; re-tracing %s (deterministic)" % cj)
        if SC.execute(scene, cj, "full", False, timings, warnings) != 0:
            return _fail("render_failed", "could not regenerate AOVs for QA", exit_code=1)
        regenerated = True
    res = core.load_json(scene["output"]["image"] + ".result.json", {}) or {}
    intent = json.loads(a.intent) if a.intent else res.get("intent")
    qa = SC._try_import("qa")
    if qa is None:
        return _fail("qa_unavailable", "setpiece.qa is not importable", exit_code=1)
    stats = core.load_json(scene["output"].get("stats", ""), {}) or {}
    pol = dict((intent or {}).get("policy") or {}) if isinstance(intent, dict) else {}   # same intent policy as `render`
    pol.setdefault("quality", res.get("quality"))
    report = SC._policy_report(qa.analyze(scene, prefix, stats, intent), pol)
    if regenerated and not a.keep_aovs:
        SC._cleanup_aovs(prefix)
    out = {"ok": True, "image": scene["output"]["image"], "core_scene": cj, "qa": SC._qa_summary(report, a.verbose), "warnings": warnings}
    code = SC.exit_code(out)
    out["status"], out["next"] = SC._status_next(dict(out, quality=res.get("quality")), code, True)
    return _emit(out, code)


def cmd_regrade(a):
    """post-only re-grade of a finished render (no re-trace): exposure, look, any post key, or QA's post-only fixes.
    Needs the AOVs (`"keep_aovs": true` at render time); otherwise says so."""
    from . import scene as SC, core
    t = a.target
    cands = [t + ".core.json", t + ".png.core.json", t if t.endswith(".json") else ""]
    cj = next((c for c in cands if c and os.path.isfile(c)), None)
    if not cj:
        return _fail("file_not_found", "no resolved scene found for '%s' (looked for %s)" % (t, ", ".join(c for c in cands if c)),
                     fix="pass the PNG written by `setpiece render` (its .core.json sits next to it)")
    scene = core.load_json(cj)
    prefix = scene.get("output", {}).get("prefix", "")
    if not prefix or not os.path.exists(prefix + ".beauty.npy"):
        return _fail("aovs_missing", "the render's AOV files (%s.beauty.npy ...) are not on disk, so it cannot be re-graded without tracing again" % (prefix or "<prefix>"),
                     fix="render once with \"keep_aovs\": true (or `--set keep_aovs=true`), then `setpiece regrade` is instant; or change \"post\"/\"look\" in the scene and render again")
    src_image = scene["output"]["image"]
    res = core.load_json(src_image + ".result.json", {}) or {}
    intent = res.get("intent")
    post = dict(scene.get("post") or {})
    before = dict(post)
    lib = SC.look_library()
    warnings, timings, applied = [], {}, []
    if a.look:
        name = a.look if a.look in lib else SC._near(a.look, sorted(lib), "look", warnings)
        if name not in lib:
            raise SC.unknown("look", a.look, sorted(lib), hint="Run `setpiece spec looks`.")
        keep_exp = post.get("exposure")
        post = dict(lib[name]["post"])
        if keep_exp is not None and "exposure" not in post and not a.reset_exposure:
            post["exposure"] = keep_exp   # an exposure correction found earlier stays valid under a new grade
        applied.append("look=%s" % name)
        if isinstance(intent, dict) and isinstance(intent.get("policy"), dict):
            import re as _re
            intent["policy"]["cast_intended"] = bool(intent["policy"].get("cast_intended") or abs(float(post.get("temperature", 0) or 0)) > 0.1 or _re.search(r"warm|golden|night|teal|cool|vintage|museum|neon|noir|bleach", name))
            if intent["policy"]["cast_intended"] and "colour" not in str(intent.get("shot", "")):
                intent["shot"] = "%s colour-cast-intended" % intent.get("shot", "")
    valid = SC.post_keys(lib)
    for kv in a.set:
        for k, v in _kv(kv).items():
            if k.startswith("post."):
                k = k[5:]
            if k not in valid:
                raise SC.unknown("post key", k, valid)
            post[k] = v; applied.append("%s=%s" % (k, json.dumps(v)))
    if a.exposure is not None:
        post["exposure"] = round(float(post.get("exposure", 0) or 0) + float(a.exposure), 4); applied.append("exposure%+g EV" % float(a.exposure))
    out_image = os.path.abspath(a.out) if a.out else src_image
    if not out_image.lower().endswith(".png"):
        out_image += ".png"
    new = dict(scene, post=post, output=dict(scene["output"], image=out_image, stats=out_image + ".stats.json"))
    out_cj = out_image + ".core.json"
    t0 = time.time()

    def run(sc):
        SC._write_json(out_cj, sc)
        rc, err, dt = core.run("post", out_cj)
        timings["post"] = round(timings.get("post", 0) + dt, 2)
        return rc
    if run(new) != 0:
        return _fail("post_failed", "setpiece_core post failed; see stderr", exit_code=1, core_scene=out_cj)
    qa = SC._try_import("qa"); fixer = SC._try_import("autofix")
    report, rounds = None, 0
    if qa is not None and not a.no_qa:
        stats = core.load_json(scene["output"].get("stats", ""), {}) or {}
        pol = (intent or {}).get("policy") if isinstance(intent, dict) else None
        pol = dict(pol or {}); pol.setdefault("quality", res.get("quality"))
        report = SC._policy_report(qa.analyze(new, prefix, stats, intent), pol, post_only=True)
        while a.apply_qa and fixer is not None and rounds < 3:
            fixable = [i for i in report.get("issues", []) if i.get("fix") and i.get("severity") in ("error", "warn")]
            if not fixable:
                break
            rep_ = json.loads(json.dumps(SC._sane_report(report, warnings), default=str))
            cur_ = float((new.get("post") or {}).get("exposure", 0) or 0)
            for i in rep_.get("issues", []):   # a re-grade cannot touch the lights: keep the correction inside post.exposure (+-5 EV)
                f_ = i.get("fix") if isinstance(i.get("fix"), dict) else None
                if f_ and f_.get("action") == "exposure_ev" and isinstance(f_.get("delta_ev"), (int, float)):
                    f_["delta_ev"] = max(-4.99 - cur_, min(4.99 - cur_, float(f_["delta_ev"])))
            cand, rerender = fixer.apply(new, rep_)
            if rerender != "post":
                break
            cand["output"] = new["output"]
            if run(cand) != 0:
                break
            new = cand; rounds += 1; applied.append("qa: " + ", ".join(i["code"] for i in fixable))
            report = SC._policy_report(qa.analyze(new, prefix, stats, intent), pol, post_only=True)
    out = {"ok": True, "image": out_image, "core_scene": out_cj, "regraded_from": src_image, "applied": applied, "post_before": before, "post": new.get("post"),
           "seconds": dict(timings, total=round(time.time() - t0, 2)), "qa": dict(SC._qa_summary(report, a.verbose), rounds=rounds) if report else None, "warnings": warnings}
    code = SC.exit_code(out)
    out["status"], out["next"] = SC._status_next(dict(out, quality=res.get("quality")), code, True)
    if any(i.get("severity") != "info" and i.get("code", "").split("_")[0] not in ("EXPOSURE", "LIGHT") for i in (out["qa"] or {}).get("issues", [])):
        out["next"] += " (issues that are not exposure/colour need a re-render, not a re-grade)"
    try:
        SC._write_json(out_image + ".result.json", dict(out, intent=intent, quality=res.get("quality")))
    except Exception:
        pass
    return _emit(out, code)


def cmd_doctor(a):
    """Implementation lives in setpiece/doctor.py. stdout = the JSON report; the readable summary goes to stderr unless --json."""
    from . import doctor
    report, code = doctor.run(json_only=a.json, smoke=not a.no_smoke, out_dir=a.out_dir)
    return _emit(report, code)


def build_parser():
    p = _Parser(prog="setpiece", description="Setpiece: headless path tracer for AI callers. Start with `setpiece spec`.")
    sub = p.add_subparsers(dest="cmd", parser_class=_Parser)
    r = sub.add_parser("render", help="render a scene file (JSON/YAML; '-' = stdin)")
    r.add_argument("scene"); r.add_argument("--set", action="append", default=[], metavar="key=value")
    r.add_argument("--quality"); r.add_argument("--out", "-o"); r.add_argument("--no-qa", action="store_true"); r.add_argument("--verbose", action="store_true")
    r.add_argument("--dry-run", action="store_true", help="resolve and validate only; nothing is rendered")
    r.add_argument("--time-limit", type=float, metavar="SECONDS", help="best image the core can trace in this time (progressive)")
    r.set_defaults(fn=cmd_render)
    k = sub.add_parser("quick", help="zero-config render of one or more GLB files")
    k.add_argument("models", nargs="+"); k.add_argument("--shot", default="hero"); k.add_argument("--view", default="")
    k.add_argument("--materials", default="auto"); k.add_argument("--stage"); k.add_argument("--lighting"); k.add_argument("--look"); k.add_argument("--environment")
    k.add_argument("--explode"); k.add_argument("--section"); k.add_argument("--size"); k.add_argument("--quality"); k.add_argument("--out", "-o")
    k.add_argument("--set", action="append", default=[], metavar="key=value"); k.add_argument("--no-qa", action="store_true")
    k.add_argument("--dry-run", action="store_true", help="resolve and validate only; nothing is rendered")
    k.add_argument("--time-limit", type=float, metavar="SECONDS", help="best image the core can trace in this time (progressive)")
    k.set_defaults(fn=cmd_quick)
    i = sub.add_parser("info", help="describe a GLB"); i.add_argument("model"); i.add_argument("--all", action="store_true"); i.set_defaults(fn=cmd_info)
    s = sub.add_parser("spec", help="documentation by topic"); s.add_argument("topic", nargs="?"); s.add_argument("term", nargs="?"); s.add_argument("--json", action="store_true"); s.set_defaults(fn=cmd_spec)
    m = sub.add_parser("materials", help="search material presets"); m.add_argument("query", nargs="*"); m.add_argument("--params", action="store_true"); m.set_defaults(fn=cmd_materials)
    sh = sub.add_parser("sheet", help="contact sheet"); sh.add_argument("images", nargs="+"); sh.add_argument("-o", "--out", required=True)
    sh.add_argument("--cols", type=int); sh.add_argument("--cell", type=int); sh.add_argument("--labels"); sh.set_defaults(fn=cmd_sheet)
    t = sub.add_parser("turntable", help="spin animation"); t.add_argument("scene"); t.add_argument("--frames", type=int); t.add_argument("--fps", type=int)
    t.add_argument("--out", "-o"); t.add_argument("--quality"); t.add_argument("--set", action="append", default=[], metavar="key=value"); t.set_defaults(fn=cmd_turntable)
    c = sub.add_parser("check", help="re-run QA on a render"); c.add_argument("target"); c.add_argument("--intent"); c.add_argument("--keep-aovs", action="store_true")
    c.add_argument("--verbose", action="store_true"); c.set_defaults(fn=cmd_check)
    g = sub.add_parser("regrade", help="post-only re-grade of a finished render (needs keep_aovs)"); g.add_argument("target")
    g.add_argument("--exposure", type=float, metavar="EV", help="EV added to the current exposure"); g.add_argument("--look"); g.add_argument("--set", action="append", default=[], metavar="postkey=value")
    g.add_argument("--apply-qa", action="store_true", help="apply QA's post-only fixes (exposure, contrast, gain)"); g.add_argument("--reset-exposure", action="store_true")
    g.add_argument("--out", "-o"); g.add_argument("--no-qa", action="store_true"); g.add_argument("--verbose", action="store_true"); g.set_defaults(fn=cmd_regrade)
    d = sub.add_parser("doctor", help="check the installation"); d.add_argument("--json", action="store_true", help="JSON only (no summary on stderr)")
    d.add_argument("--no-smoke", action="store_true"); d.add_argument("--out-dir"); d.set_defaults(fn=cmd_doctor)
    return p


def main(argv=None):
    global _REAL_STDOUT
    argv = list(sys.argv[1:] if argv is None else argv)
    if _REAL_STDOUT is None:
        _REAL_STDOUT = sys.stdout
    sys.stdout = sys.stderr
    try:   # SIGTERM (e.g. `timeout 60 setpiece render ...`) unwinds normally so the running setpiece_core is killed too
        import signal, threading
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, lambda *_a: sys.exit(143))
    except Exception:
        pass
    try:
        return _main(argv)
    finally:
        sys.stdout = _REAL_STDOUT


def _main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        from . import spec
        _out().write(spec.text("overview") + "\n")
        return 0
    try:
        if argv[0] not in COMMANDS and not argv[0].startswith("-"):
            import difflib
            close = difflib.get_close_matches(argv[0], COMMANDS, n=2, cutoff=0.4)
            return _fail("unknown_command", "unknown command '%s'%s" % (argv[0], "; did you mean '%s'?" % close[0] if close else ""), valid=COMMANDS, did_you_mean=close)
        a = build_parser().parse_args(argv)
        return a.fn(a)
    except UsageError as e:
        return _fail("usage", str(e), fix="run `setpiece spec` for commands and examples")
    except SystemExit as e:   # argparse --help
        return int(e.code or 0)
    except Exception as e:
        from . import scene as SC, core
        if isinstance(e, SC.SpecError):
            return _emit({"ok": False, "error": e.payload}, 2)
        if isinstance(e, core.CoreError):
            return _fail("core_error", str(e), exit_code=1)
        if isinstance(e, (ValueError, TypeError, KeyError)) and os.environ.get("SETPIECE_DEBUG") is None:
            return _fail("bad_value", "%s: %s" % (type(e).__name__, e), fix="check value types against `setpiece spec scene`; set SETPIECE_DEBUG=1 for a traceback")
        if os.environ.get("SETPIECE_DEBUG"):
            raise
        import traceback
        sys.stderr.write(traceback.format_exc())
        return _fail("internal_error", "%s: %s" % (type(e).__name__, e), exit_code=1)


if __name__ == "__main__":
    sys.exit(main())
