"""Setpiece MCP server: exposes the renderer as Model Context Protocol tools over stdio.

    python3 -m setpiece.mcp_server            # stdio transport, newline-delimited JSON-RPC 2.0, no third-party dependency

Environment:
    SETPIECE_OUT               directory every file this server writes goes into (default ./setpiece_out)
    SETPIECE_CORE              path of the core binary (default <repo>/build/setpiece_core)
    SETPIECE_THREADS           render threads (default: every available core)
    SETPIECE_MCP_TIMEOUT       default per-call timeout in seconds when the caller gives no timeout_s (default 900)
    SETPIECE_MCP_IMAGE_MAX     long side of the preview image sent back (default 1024)
    SETPIECE_MCP_KEEP_AOVS     how many recent renders keep their AOV buffers for setpiece_post (default 3)

stdout carries protocol messages only. Renders run in a child process (own process group, so a timeout or a client
cancel kills the tracer too); the child's stderr goes to <SETPIECE_OUT>/logs/*.log and its tail is returned on failure.
Requests are handled one at a time, in arrival order. See docs/MCP.md.
"""
import base64, difflib, io, json, os, queue, signal, subprocess, sys, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTOCOLS = ["2025-06-18", "2025-03-26", "2024-11-05"]
SERVER_INFO = {"name": "setpiece", "title": "Setpiece renderer", "version": __import__("setpiece").__version__}
INSTRUCTIONS = ("Setpiece is a headless path tracer for GLB models. Start with setpiece_spec (overview), inspect a model with setpiece_info, "
                "then render with setpiece_quick (zero-config) or setpiece_render (full scene JSON). Iterate at quality 'preview' or 'draft'; "
                "read qa.issues and warnings in each result and apply their `fix` hints; use setpiece_post to re-grade without re-tracing. "
                "Every file is written under the SETPIECE_OUT directory; results give absolute paths.")

_proto_out = None          # the real stdout (binary), reserved for protocol messages
_out_lock = threading.Lock()
_state = {"seq": 0, "aovs": [], "current": None, "cancelled": set(), "initialized": False}


def _log(msg):
    sys.stderr.write("setpiece-mcp: %s\n" % msg)
    sys.stderr.flush()


# ------------------------------------------------------------------------------------------------ paths
def out_dir():
    d = os.path.realpath(os.environ.get("SETPIECE_OUT") or os.path.join(os.getcwd(), "setpiece_out"))
    os.makedirs(d, exist_ok=True)
    return d


def _inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def _safe_out(name, default_stem, ext=".png", notes=None):
    """Map a caller-supplied output name to a path inside SETPIECE_OUT (relative sub-paths are kept, escapes are not)."""
    od = out_dir()
    if name:
        name = str(name)
        cand = name if os.path.isabs(name) else os.path.join(od, name)
        if not _inside(cand, od):
            cand = os.path.join(od, os.path.basename(name.rstrip("/\\")) or default_stem)
            if notes is not None:
                notes.append({"code": "output_relocated", "message": "output '%s' is outside SETPIECE_OUT; wrote %s instead" % (name, cand)})
        p = os.path.realpath(cand)
    else:
        _state["seq"] += 1
        p = os.path.join(od, "%s_%s_%02d" % (default_stem, time.strftime("%H%M%S"), _state["seq"]))
    if ext and not p.lower().endswith(ext):
        p += ext
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _log_path(tag):
    d = os.path.join(out_dir(), "logs")
    os.makedirs(d, exist_ok=True)
    _state["seq"] += 1
    return os.path.join(d, "%s_%s_%02d.log" % (tag, time.strftime("%H%M%S"), _state["seq"]))


def _tail(path, n=1500):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - n))
            return f.read().decode("utf-8", "replace").strip()
    except OSError:
        return ""


# ------------------------------------------------------------------------------------------------ errors
class ToolError(Exception):
    """An error the calling model can act on: becomes an MCP tool result with isError = true."""
    def __init__(self, message, **extra):
        Exception.__init__(self, message)
        self.payload = dict({"message": message}, **extra)


class RpcError(Exception):
    def __init__(self, code, message, data=None):
        Exception.__init__(self, message)
        self.code, self.message, self.data = code, message, data


# ------------------------------------------------------------------------------------------------ child processes
def _run_child(argv, stdin_text, timeout, log_file, ctx, label):
    """Run a child with stdout+stderr -> log_file, in its own process group. Honours timeout and client cancellation.
    -> (returncode, seconds). Raises ToolError on timeout / cancel."""
    t0 = time.time()
    with open(log_file, "ab") as lf:
        try:
            p = subprocess.Popen(argv, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL, stdout=lf, stderr=lf,
                                 start_new_session=True, cwd=ctx.get("cwd") or None, env=ctx.get("env") or None)
        except OSError as e:
            raise ToolError("cannot start %s: %s" % (argv[0], e))
        _state["current"] = p
        try:
            if stdin_text is not None:
                try:
                    p.stdin.write(stdin_text.encode("utf-8"))
                    p.stdin.close()
                except OSError:
                    pass
            last_note = t0
            while True:
                try:
                    rc = p.wait(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    pass
                now = time.time()
                why = None
                if ctx.get("id") in _state["cancelled"]:
                    why = "cancelled by the client after %.0f s" % (now - t0)
                elif _state.get("closing"):
                    why = "server shutting down"
                elif timeout and now - t0 > timeout:
                    why = "timed out after %.0f s (timeout_s=%s)" % (now - t0, timeout)
                if why:
                    _kill(p)
                    raise ToolError("%s %s" % (label, why), code="cancelled" if "cancel" in why else "timeout", log=log_file, log_tail=_tail(log_file, 600),
                                    fix="lower the quality (preview/draft), reduce size, or pass a larger timeout_s")
                if ctx.get("progress") is not None and now - last_note > 3.0:
                    last_note = now
                    line = (_tail(log_file, 600).splitlines()[-1:] or [""])[0].strip()
                    _send({"jsonrpc": "2.0", "method": "notifications/progress",
                           "params": {"progressToken": ctx["progress"], "progress": round(now - t0, 1),
                                      "message": "%s, %.0f s%s" % (label, now - t0, (": " + line[:160]) if line else "")}})
        finally:
            _state["current"] = None
    return rc, time.time() - t0


def _kill(p):
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except OSError:
        pass
    try:
        p.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _worker(job, timeout, ctx, label):
    """Run a job in `python -m setpiece.mcp_server --worker`. -> (result dict, exit code, log file)."""
    log_file = _log_path(job["op"])
    res_file = log_file[:-4] + ".result.json"
    job = dict(job, result_file=res_file)
    env = dict(os.environ)
    env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else ROOT
    rc, dt = _run_child([sys.executable, "-m", "setpiece.mcp_server", "--worker"], json.dumps(job), timeout, log_file, dict(ctx, env=env), label)
    result = None
    try:
        with open(res_file) as f:
            result = json.load(f)
        os.remove(res_file)
    except (OSError, ValueError):
        pass
    if not isinstance(result, dict):
        raise ToolError("%s failed without a result (worker exit code %d)" % (label, rc), log=log_file, log_tail=_tail(log_file))
    return result.get("result"), result.get("code", rc), log_file


def _worker_main():
    """Child process: read one job (JSON) from stdin, run it, write {"result", "code"} to job["result_file"]."""
    job = json.loads(sys.stdin.read())
    sys.stdout = sys.stderr
    result, code = None, 1
    try:
        from . import scene as SC, core
        try:   # setpiece.sets caches the GLBs it builds under <repo>/assets/sets: keep those inside the server's cache directory too
            if os.environ.get("SETPIECE_CACHE"):
                import importlib
                importlib.import_module("setpiece.sets").ASSETS = os.path.join(os.environ["SETPIECE_CACHE"], "sets")
        except Exception:
            pass
        try:
            op = job["op"]
            if op == "render":
                result, code = SC.render(job["spec"], job.get("base_dir"), quality=job.get("quality"), out=job.get("out"), run_qa=job.get("qa", True))
            elif op == "turntable":
                result, code = SC.render_turntable(job["spec"], job.get("base_dir"), job.get("frames", 24), job.get("fps", 24), job.get("out"), job.get("quality"))
            elif op == "check":
                code, text = _cli(job["argv"])
                result = json.loads(text)
            else:
                result = {"ok": False, "error": {"code": "internal_error", "message": "unknown worker op %s" % op}}
        except SC.SpecError as e:
            result, code = {"ok": False, "error": e.payload}, 2
        except core.CoreError as e:
            result, code = {"ok": False, "error": {"code": "core_error", "message": str(e)}}, 1
    except BaseException as e:   # noqa: the worker must always leave a result behind
        import traceback
        traceback.print_exc()
        result, code = {"ok": False, "error": {"code": "bad_value" if isinstance(e, (ValueError, TypeError, KeyError)) else "internal_error",
                                                "message": "%s: %s" % (type(e).__name__, e)}}, 1
    tmp = job["result_file"] + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"result": result, "code": code}, f, default=str)
    os.replace(tmp, job["result_file"])
    return 0


def _cli(argv):
    """Run a `setpiece` CLI command in-process and capture the single JSON object (or text) it writes. -> (exit code, text)"""
    from . import cli
    buf, saved_out, saved_real = io.StringIO(), sys.stdout, cli._REAL_STDOUT
    cli._REAL_STDOUT = buf
    try:
        code = cli.main(list(argv))
    finally:
        cli._REAL_STDOUT = saved_real
        sys.stdout = saved_out
    return code, buf.getvalue()


def _cli_json(argv):
    code, text = _cli(argv)
    try:
        d = json.loads(text)
    except ValueError:
        raise ToolError("setpiece %s returned no JSON (exit code %d)" % (argv[0], code), output=text[-400:])
    if not d.get("ok", code == 0):
        err = d.get("error") if isinstance(d.get("error"), dict) else {"message": str(d.get("error") or d)}
        raise ToolError(err.get("message", "setpiece %s failed" % argv[0]), **{k: v for k, v in err.items() if k != "message"})
    return d


# ------------------------------------------------------------------------------------------------ content helpers
def _text(obj):
    return {"type": "text", "text": obj if isinstance(obj, str) else json.dumps(obj, indent=1, default=str)}


def _image_block(path, max_side=None):
    """PNG (base64) of the image at `path`, downscaled so the long side is <= max_side. -> (content block, [w, h])"""
    from PIL import Image
    max_side = max_side or int(os.environ.get("SETPIECE_MCP_IMAGE_MAX", "1024") or 1024)
    im = Image.open(path)
    im.load()
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.mode else "RGB")
    if max(im.size) > max_side:
        s = max_side / float(max(im.size))
        im = im.resize((max(1, int(round(im.width * s))), max(1, int(round(im.height * s)))), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return {"type": "image", "data": base64.b64encode(buf.getvalue()).decode("ascii"), "mimeType": "image/png"}, [im.width, im.height]


def _with_image(result, image_path, note="preview"):
    content = [None]
    if image_path and os.path.isfile(image_path):
        try:
            block, size = _image_block(image_path)
            result[note] = {"sent_size": size, "full_resolution_file": image_path}
            content.append(block)
        except Exception as e:
            result[note] = {"error": "could not encode %s: %s" % (image_path, e)}
    content[0] = _text(result)
    return content


def _timeout(args, default=None):
    t = args.get("timeout_s")
    if t is None:
        t = default if default is not None else float(os.environ.get("SETPIECE_MCP_TIMEOUT", "900") or 900)
    t = float(t)
    if t <= 0:
        raise ToolError("timeout_s must be a positive number of seconds, got %s" % args.get("timeout_s"))
    return t


def _need_file(path, what):
    if not isinstance(path, str) or not os.path.isfile(path):
        raise ToolError("%s not found: %s" % (what, path), code="file_not_found", cwd=os.getcwd(), fix="pass an absolute path, or a path relative to the server's working directory")
    return os.path.abspath(path)


# ------------------------------------------------------------------------------------------------ scene handling
def _load_scene(scene):
    """scene: object | JSON text | path of a .json/.yaml scene | path of a .glb. -> (spec dict, base_dir)"""
    from . import scene as SC
    if isinstance(scene, dict):
        return json.loads(json.dumps(scene)), os.getcwd()
    if not isinstance(scene, str) or not scene.strip():
        raise ToolError("`scene` must be a scene object or the path of a scene file", fix="minimal scene: {\"subject\": \"model.glb\", \"shot\": \"hero\"}; see setpiece_spec('scene')")
    s = scene.strip()
    try:
        if s.startswith("{"):
            return SC.parse_text(s, "scene"), os.getcwd()
        if s.lower().endswith((".glb", ".gltf")):
            return {"subject": s}, os.getcwd()
        return SC.load_spec(s)
    except SC.SpecError as e:
        raise ToolError(e.payload.get("message", str(e)), **{k: v for k, v in e.payload.items() if k != "message"})


def _apply_overrides(spec, overrides):
    if not overrides:
        return
    from . import scene as SC
    if not isinstance(overrides, dict):
        raise ToolError("`overrides` must be an object of dotted keys, e.g. {\"view.azimuth\": 60, \"quality\": \"draft\"}")
    try:
        SC.apply_sets(spec, ["%s=%s" % (k, json.dumps(v)) for k, v in overrides.items()])
    except SC.SpecError as e:
        raise ToolError(e.payload.get("message", str(e)))


def _confine(spec, notes, stem="render"):
    """Force every output path of a scene spec into SETPIECE_OUT."""
    subj = spec.get("subject")
    first = subj[0] if isinstance(subj, list) and subj else subj
    if isinstance(first, dict):
        first = first.get("file")
    if isinstance(first, str) and first:
        stem = os.path.splitext(os.path.basename(first))[0]
    shot = spec.get("shot") if isinstance(spec.get("shot"), str) else "hero"
    spec["output"] = _safe_out(spec.get("output"), "%s_%s" % (stem, shot), ".png", notes)
    anim = spec.get("animation")
    if isinstance(anim, dict) and isinstance(anim.get("turntable"), dict) and anim["turntable"].get("output"):
        o = str(anim["turntable"]["output"])
        anim["turntable"]["output"] = _safe_out(o, stem + "_turntable", ".gif" if o.lower().endswith(".gif") else ".mp4", notes)
    return spec["output"]


def _track_aovs(prefix):
    """Keep the AOV buffers of only the most recent renders (they are about 60 bytes per pixel)."""
    if not prefix:
        return
    keep = max(0, int(os.environ.get("SETPIECE_MCP_KEEP_AOVS", "3") or 3))
    lst = [p for p in _state["aovs"] if p != prefix] + [prefix]
    while len(lst) > keep:
        old = lst.pop(0)
        if _inside(old, out_dir()):
            import glob
            for f in glob.glob(glob.escape(old) + ".*.npy"):
                try:
                    os.remove(f)
                except OSError:
                    pass
    _state["aovs"] = lst


def _render_job(spec, base_dir, quality, args, ctx, label, notes):
    spec.setdefault("keep_aovs", True)
    out = _confine(spec, notes)
    result, code, log_file = _worker({"op": "render", "spec": spec, "base_dir": base_dir, "quality": quality, "out": out,
                                      "qa": args.get("qa", True) is not False}, _timeout(args), ctx, label)
    result = result or {"ok": False, "error": {"code": "internal_error", "message": "no result"}}
    result["log"] = log_file
    if notes:
        result["warnings"] = list(result.get("warnings") or []) + notes
    if not result.get("ok"):
        err = result.get("error") if isinstance(result.get("error"), dict) else {"message": str(result.get("error"))}
        raise ToolError(err.get("message", "render failed"), **dict({k: v for k, v in err.items() if k != "message"},
                        warnings=result.get("warnings") or [], log=log_file, log_tail=_tail(log_file)))
    if result.get("aov_prefix"):
        _track_aovs(result["aov_prefix"])
        result["post_hint"] = "setpiece_post(core_scene=%s, post_overrides={...}) re-grades this render in well under a second" % json.dumps(result.get("core_scene"))
    result["exit_code"] = code
    return _with_image(result, result.get("image"))


# ------------------------------------------------------------------------------------------------ tools
def tool_spec(args, ctx):
    from . import spec as SP
    topic = args.get("topic") or "overview"
    if topic not in SP.TOPICS and topic != "all":
        close = difflib.get_close_matches(str(topic), SP.TOPICS, n=2, cutoff=0.4)
        raise ToolError("unknown spec topic '%s'" % topic, valid=SP.TOPICS + ["all"], did_you_mean=close)
    return [_text(SP.text(topic, args.get("term")).rstrip())]


def tool_info(args, ctx):
    argv = ["info", str(args["model"])] + (["--all"] if args.get("all_nodes") else [])
    return [_text(_cli_json(argv))]


def tool_render(args, ctx):
    notes = []
    spec, base = _load_scene(args.get("scene"))
    _apply_overrides(spec, args.get("overrides"))
    return _render_job(spec, base, args.get("quality"), args, ctx, "setpiece_render", notes)


def tool_quick(args, ctx):
    models = args["models"]
    if isinstance(models, str):
        models = [models]
    if not models:
        raise ToolError("`models` needs at least one GLB path")
    spec = {"subject": list(models), "shot": args.get("shot") or "hero"}
    for k in ("view", "stage", "lighting", "look", "size", "materials", "environment"):
        v = args.get(k)
        if v is None or v == "" or v == {}:
            continue
        if k == "view" and isinstance(v, str):
            from . import cli
            try:
                v = cli._kv(v)
            except Exception as e:
                raise ToolError("bad `view`: %s" % e, fix="pass an object, e.g. {\"azimuth\": 60, \"elevation\": 20, \"fill\": 0.85}")
        spec[k] = v
    spec["quality"] = args.get("quality") or "draft"
    if args.get("output"):
        spec["output"] = args["output"]
    _apply_overrides(spec, args.get("overrides"))
    return _render_job(spec, os.getcwd(), None, args, ctx, "setpiece_quick", [])


def _find_core_scene(target):
    t = str(target)
    cands = [t] if t.endswith(".json") and not t.endswith(".result.json") else []
    cands += [t + ".core.json", t + ".png.core.json"]
    cj = next((c for c in cands if os.path.isfile(c)), None)
    if not cj:
        raise ToolError("no resolved scene found for '%s' (looked for %s)" % (t, ", ".join(cands)), code="file_not_found",
                        fix="pass the PNG written by setpiece_render / setpiece_quick (its .core.json sits next to it), or the `core_scene` path from that result")
    return os.path.abspath(cj)


def tool_check(args, ctx):
    from . import core
    target = str(args["image_or_prefix"])
    cj = _find_core_scene(target)
    scene = core.load_json(cj)
    if not isinstance(scene, dict) or not isinstance(scene.get("output"), dict):
        raise ToolError("%s is not a resolved Setpiece core scene" % cj)
    prefix = scene["output"].get("prefix") or str(scene["output"].get("image", ""))[:-4]
    notes = []
    if not os.path.exists(prefix + ".objid.npy") and not _inside(cj, out_dir()):
        # QA must re-trace the AOVs; do that on a copy inside SETPIECE_OUT instead of next to the original
        img = _safe_out(None, os.path.basename(prefix) + "_check", ".png")
        res = core.load_json(str(scene["output"].get("image", "")) + ".result.json")
        scene["output"] = {"image": img, "prefix": img[:-4], "stats": img + ".stats.json"}
        cj = img + ".core.json"
        with open(cj, "w") as f:
            json.dump(scene, f)
        if isinstance(res, dict):
            with open(img + ".result.json", "w") as f:
                json.dump(res, f)
        notes.append({"code": "checked_copy", "message": "the render is outside SETPIECE_OUT and has no AOVs: QA re-traced a copy at %s" % img})
    argv = ["check", cj] + (["--verbose"] if args.get("verbose") else []) + (["--intent", json.dumps(args["intent"])] if args.get("intent") else [])
    result, code, log_file = _worker({"op": "check", "argv": argv}, _timeout(args), ctx, "setpiece_check")
    result = result or {}
    if not result.get("ok"):
        err = result.get("error") if isinstance(result.get("error"), dict) else {"message": "QA failed"}
        raise ToolError(err.get("message", "QA failed"), **dict({k: v for k, v in err.items() if k != "message"}, log=log_file, log_tail=_tail(log_file)))
    if notes:
        result["warnings"] = list(result.get("warnings") or []) + notes
    result["exit_code"] = code
    return [_text(result)]


def tool_post(args, ctx):
    from . import core, scene as SC
    t0 = time.time()
    cj = _find_core_scene(args["core_scene"])
    scene = core.load_json(cj)
    if not isinstance(scene, dict) or not isinstance(scene.get("output"), dict):
        raise ToolError("%s is not a resolved Setpiece core scene" % cj, fix="pass the `core_scene` path from a setpiece_render / setpiece_quick result")
    over = args.get("post_overrides") or {}
    if not isinstance(over, dict):
        raise ToolError("`post_overrides` must be an object, e.g. {\"exposure\": 0.5, \"look\": \"filmic_warm\"}")
    over = dict(over)
    lib = SC.look_library()
    post = dict(scene.get("post") or {})
    look = over.pop("look", None)
    if look is not None:
        if look not in lib:
            raise ToolError("unknown look '%s'" % look, valid=sorted(lib), did_you_mean=difflib.get_close_matches(str(look), list(lib), n=3, cutoff=0.4))
        post = dict(lib[look]["post"])
    valid = SC.post_keys(lib)
    for k, v in over.items():
        if k not in valid:
            raise ToolError("unknown post key '%s'" % k, valid=valid + ["look"], did_you_mean=difflib.get_close_matches(k, valid, n=3, cutoff=0.4), fix="see setpiece_spec('post')")
        if v is None:
            post.pop(k, None)
        else:
            post[k] = v
    src_img = str(scene["output"].get("image", ""))
    prefix = scene["output"].get("prefix") or src_img[:-4]
    stem = os.path.basename(src_img)[:-4] or "render"
    notes = []
    img = _safe_out(args.get("output"), stem + "_post", ".png", notes)
    new = dict(scene, post=post)
    have_aovs = os.path.exists(prefix + ".beauty.npy")
    retraced = False
    log_file = _log_path("post")
    exe = core.core_path()
    if not os.path.isfile(exe):
        raise ToolError("core binary missing: %s" % exe, fix="run `make -C core` (or ./install.sh) in the Setpiece directory, or set SETPIECE_CORE")
    env = dict(os.environ)
    env.setdefault("SETPIECE_THREADS", str(core.threads()))
    cctx = dict(ctx, env=env)
    if have_aovs:
        new["output"] = dict(scene["output"], image=img, prefix=prefix, stats=img + ".stats.json")
        dn = prefix + ".beauty_dn.npy"
        extra = [dn] if os.path.exists(dn) and (new.get("render") or {}).get("denoise") != "none" else []
        new_cj = img + ".core.json"
        SC._write_json(new_cj, new)
        rc, dt = _run_child([exe, "post", new_cj] + extra, None, _timeout(args, 300), log_file, cctx, "setpiece_post")
    else:
        # the AOVs were pruned or never kept: trace again (deterministic), keeping the AOVs this time
        retraced = True
        new["output"] = {"image": img, "prefix": img[:-4], "stats": img + ".stats.json"}
        new_cj = img + ".core.json"
        SC._write_json(new_cj, new)
        rc, dt = _run_child([exe, "render", new_cj], None, _timeout(args), log_file, cctx, "setpiece_post (re-trace)")
        if rc == 0:
            _track_aovs(img[:-4])
    if rc != 0 or not os.path.isfile(img):
        raise ToolError("setpiece_core %s failed (exit code %d)" % ("render" if retraced else "post", rc), log=log_file, log_tail=_tail(log_file))
    result = {"ok": True, "image": img, "source_image": src_img, "core_scene": new_cj, "post": post, "retraced": retraced,
              "seconds": {"post": round(dt, 2), "total": round(time.time() - t0, 2)}, "log": log_file}
    if retraced:
        notes.append({"code": "aovs_missing", "message": "saved AOVs for %s were not found, so the scene was traced again; further setpiece_post calls on %s are instant" % (cj, new_cj)})
    if notes:
        result["warnings"] = notes
    return _with_image(result, img)


def tool_materials(args, ctx):
    q = str(args.get("query") or "").split()
    return [_text(_cli_json(["materials"] + q + (["--params"] if args.get("params") else [])))]


PRESET_KINDS = ["shots", "stages", "rigs", "envs", "looks", "effects", "sets"]


def _one_line(s):
    s = " ".join(str(s or "").split())
    return s


def tool_presets(args, ctx):
    from . import scene as SC, shots, stages
    kind = str(args.get("kind") or "")
    alias = {"shot": "shots", "stage": "stages", "rig": "rigs", "lighting": "rigs", "lights": "rigs", "env": "envs", "environments": "envs", "environment": "envs",
             "look": "looks", "effect": "effects", "set": "sets"}
    kind = alias.get(kind, kind)
    if kind not in PRESET_KINDS:
        raise ToolError("unknown preset kind '%s'" % kind, valid=PRESET_KINDS, did_you_mean=difflib.get_close_matches(kind, PRESET_KINDS, n=2, cutoff=0.4))
    note, items = None, {}
    if kind == "shots":
        items = {k: _one_line(v.get("doc")) for k, v in shots.SHOTS.items()}
        note = "scene key: \"shot\". Each shot picks a default stage, lighting rig and look; override any of them."
    elif kind == "stages":
        items = {k: _one_line(v.get("doc")) for k, v in stages.STAGES.items()}
        note = "scene key: \"stage\" (name, or {name, ...options})."
    elif kind == "rigs":
        items = {k: _one_line(v) for k, v in SC.rig_names().items()}
        note = "scene key: \"lighting\" (name, or {rig, intensity, key_side, ...}); see setpiece_spec('lighting')."
    elif kind == "envs":
        items = {k: _one_line(v.get("doc")) for k, v in SC.env_library().items()}
        note = "scene key: \"environment\"."
    elif kind == "looks":
        items = {k: _one_line(v.get("doc")) for k, v in SC.look_library().items()}
        note = "scene key: \"look\"; also usable as setpiece_post post_overrides {\"look\": name}."
    elif kind == "effects":
        items = {k: "[%s] %s" % (m, _one_line(e.get("doc") if isinstance(e, dict) else e)) for k, (m, e) in SC.effect_names().items()}
        note = "scene key: \"effects\" (list of names or {name, ...}); see setpiece_spec('effects')."
    else:
        items, note = _sets_library()
    q = str(args.get("query") or "").lower().split()
    if q:
        items = {k: v for k, v in items.items() if all(w in (k + " " + v).lower() for w in q)}
    return [_text({"ok": True, "kind": kind, "count": len(items), "presets": items, "note": note})]


def _sets_library():
    """Complete sets (stage + props + lighting bundles). Provided by setpiece/sets.py or setpiece/data/sets.json when present."""
    from . import scene as SC, core
    items = {}
    mod = SC._try_import("sets")
    if mod is not None:
        try:
            lst = mod.list_sets() if hasattr(mod, "list_sets") else (mod.names() if hasattr(mod, "names") and not hasattr(mod, "SETS") else getattr(mod, "SETS", {}))
            if isinstance(lst, dict):
                items = {k: _one_line(v.get("doc", "") if isinstance(v, dict) else v) for k, v in lst.items()}
            else:
                for it in lst:
                    if isinstance(it, dict):
                        items[str(it.get("name", "?"))] = _one_line(it.get("doc", ""))
                    elif isinstance(it, (list, tuple)) and it:
                        items[str(it[0])] = _one_line(it[1]) if len(it) > 1 else ""
                    else:
                        items[str(it)] = ""
        except Exception as e:
            _log("setpiece.sets listing failed: %s" % e)
    if not items:
        d = SC._named_entries(os.path.join(core.DATA, "sets.json"), ["sets", "presets"])
        items = {k: _one_line(v.get("doc", "")) for k, v in d.items()}
    if not items:
        return {}, "no set library is installed in this build; use a stage (setpiece_presets kind='stages') plus a lighting rig instead."
    return items, "scene key: \"set\" (see setpiece_spec('scene') / setpiece_spec('stages'))."


def tool_sheet(args, ctx):
    images = args["images"]
    if isinstance(images, str):
        images = [images]
    if not images:
        raise ToolError("`images` needs at least one PNG path")
    images = [_need_file(p, "image") for p in images]
    labels = args.get("labels")
    if labels is not None and len(labels) != len(images):
        raise ToolError("`labels` has %d entries for %d images" % (len(labels), len(images)))
    notes = []
    out = _safe_out(args.get("output"), "sheet", ".png", notes)
    argv = ["sheet"] + images + ["-o", out]
    if labels:
        argv += ["--labels", ",".join(str(x).replace(",", ";") for x in labels)]
    if args.get("cols"):
        argv += ["--cols", str(int(args["cols"]))]
    if args.get("cell"):
        argv += ["--cell", str(int(args["cell"]))]
    d = _cli_json(argv)
    if notes:
        d["warnings"] = notes
    return _with_image(d, d.get("image") or out)


def tool_turntable(args, ctx):
    notes = []
    spec, base = _load_scene(args.get("scene"))
    _apply_overrides(spec, args.get("overrides"))
    frames = int(args.get("frames") or 24)
    fps = int(args.get("fps") or 24)
    if not 2 <= frames <= 720:
        raise ToolError("frames must be between 2 and 720, got %d" % frames)
    if not 1 <= fps <= 120:
        raise ToolError("fps must be between 1 and 120, got %d" % fps)
    spec.pop("animation", None)
    still = _confine(spec, notes)
    o = str(args.get("output") or "")
    out = _safe_out(o or os.path.basename(still)[:-4] + "_turntable", "turntable", ".gif" if o.lower().endswith(".gif") else ".mp4", notes)
    result, code, log_file = _worker({"op": "turntable", "spec": spec, "base_dir": base, "frames": frames, "fps": fps, "out": out,
                                      "quality": args.get("quality") or spec.get("quality") or "draft"}, _timeout(args, 3600), ctx, "setpiece_turntable")
    result = result or {"ok": False, "error": {"message": "no result"}}
    result["log"] = log_file
    if not result.get("ok"):
        err = result.get("error") if isinstance(result.get("error"), dict) else {"message": str(result.get("error"))}
        raise ToolError(err.get("message", "turntable failed"), **dict({k: v for k, v in err.items() if k != "message"}, log=log_file, log_tail=_tail(log_file)))
    if notes:
        result["warnings"] = list(result.get("warnings") or []) + notes
    content_img = None
    try:
        from . import scene as SC
        fdir = result.get("frames_dir") or ""
        names = sorted(n for n in os.listdir(fdir) if n.startswith("frame_") and n.endswith(".png"))
        n = len(names)
        pick = sorted({int(round(k * n / 6.0)) % n for k in range(6)}) if n else []
        if pick:
            sheet_path = out[:-4] + "_sheet.png"
            sh = SC.sheet([os.path.join(fdir, names[k]) for k in pick], sheet_path, labels=["frame %d (%d deg)" % (k, round(360.0 * k / n)) for k in pick], cols=3, cell=340)
            result["contact_sheet"] = sh["image"]
            content_img = sh["image"]
    except Exception as e:
        result.setdefault("warnings", []).append({"code": "sheet_failed", "message": "could not build the frame contact sheet: %s" % e})
    return _with_image(result, content_img, note="contact_sheet_preview")


_QUALITY = {"type": "string", "enum": ["preview", "draft", "standard", "final"],
            "description": "preview ~1-3 s (noisy, framing check), draft ~5-20 s (default for iteration), standard ~1-3 min, final several minutes."}
_TIMEOUT = {"type": "number", "exclusiveMinimum": 0, "description": "Abort and return an error after this many seconds (default 900). The tracer is killed; nothing keeps running."}
_OVERRIDES = {"type": "object", "additionalProperties": True,
              "description": "Dotted scene keys to set on top of the scene, e.g. {\"view.azimuth\": 60, \"stage\": \"gloss_black\", \"size\": [480, 320]}."}

TOOLS = [
    {"name": "setpiece_spec", "fn": tool_spec, "title": "Setpiece documentation",
     "description": "Read Setpiece's built-in documentation. Call this FIRST (topic 'overview'), then 'scene' before writing a scene for setpiece_render. "
                    "Returns plain text. Instant (<0.1 s). Topics: {topics}, all.",
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "topic": {"type": "string", "description": "Documentation topic; default 'overview'."},
         "term": {"type": "string", "description": "Optional name within the topic to detail (e.g. topic 'shots', term 'macro'; topic 'materials', term 'brass')."}}}},
    {"name": "setpiece_info", "fn": tool_info, "title": "Inspect a GLB model",
     "description": "Inspect a GLB before rendering it: triangle count, bounding box and size in metres, node list (name, material, size in mm), GLB material names, "
                    "which library preset each material would auto-assign to (and which stay unmatched), manifest hints, and suggested shots. "
                    "Use it to learn node/material names for `materials`, `explode`, `section` and `view.look_at`. Returns JSON. ~0.1-3 s (cached per file).",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["model"], "properties": {
         "model": {"type": "string", "description": "Path of a .glb file (absolute, or relative to the server's working directory), or the name of a bundled model such as 'm16'."},
         "all_nodes": {"type": "boolean", "description": "List every node instead of the first 60."}}}},
    {"name": "setpiece_render", "fn": tool_render, "title": "Render a scene",
     "description": "Render a full Setpiece scene (subject GLB(s) + shot, stage, lighting, materials, view, look, effects...; see setpiece_spec('scene')). Use it when setpiece_quick's few "
                    "options are not enough. Returns (1) JSON text: image path (full resolution, under SETPIECE_OUT), size, timings, camera, material assignment, "
                    "qa {ok, score, issues[code, severity, message, fix]}, warnings, core_scene path (pass to setpiece_post / setpiece_check); and (2) the image itself as a PNG "
                    "preview (long side <= 1024 px). A bad scene returns an error naming the key and valid values; nothing is rendered. "
                    "Cost: preview 1-3 s, draft 5-20 s, standard 1-3 min, final 3-15 min for a 1800 px frame. Iterate at preview/draft.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["scene"], "properties": {
         "scene": {"type": ["object", "string"], "description": "Scene object, e.g. {\"subject\": \"/path/model.glb\", \"shot\": \"hero\", \"size\": [900, 600]}; or the path of a scene .json/.yaml file "
                                                                 "(relative model paths then resolve against that file's directory)."},
         "quality": _QUALITY, "overrides": _OVERRIDES, "timeout_s": _TIMEOUT,
         "qa": {"type": "boolean", "description": "false skips the QA / auto-fix pass (faster; no qa block). Default true."}}}},
    {"name": "setpiece_quick", "fn": tool_quick, "title": "Zero-config render of GLB models",
     "description": "Fastest way to see a model: give GLB path(s), get a well-framed, lit studio render with materials auto-assigned from names. Use it for a first look and "
                    "for simple variations (shot, view angle, stage, lighting, look). Same return shape as setpiece_render: JSON result text + PNG preview image. "
                    "Default quality 'draft' (5-20 s; 'preview' is 1-3 s). Lists of valid names: setpiece_presets.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["models"], "properties": {
         "models": {"type": "array", "minItems": 1, "items": {"type": "string"}, "description": "One or more .glb paths (rendered together as one subject)."},
         "shot": {"type": "string", "description": "Shot preset; default 'hero'. See setpiece_presets(kind='shots')."},
         "view": {"type": ["object", "string"], "description": "Camera overrides, e.g. {\"azimuth\": 60, \"elevation\": 20, \"fill\": 0.85, \"focal_mm\": 85, \"dof\": \"deep\"}. "
                                                                "azimuth 0 = camera in front (-Y side), 90 = on the +X side."},
         "stage": {"type": "string", "description": "Stage / backdrop preset; see setpiece_presets(kind='stages')."},
         "lighting": {"type": "string", "description": "Lighting rig preset; see setpiece_presets(kind='rigs')."},
         "look": {"type": "string", "description": "Colour grade preset; see setpiece_presets(kind='looks')."},
         "size": {"type": ["array", "string"], "description": "[width, height] in pixels or a name (landscape, portrait, square, wide, tall). Keep <= 640 px wide while iterating."},
         "output": {"type": "string", "description": "File name for the PNG inside SETPIECE_OUT (default: <model>_<shot>_<time>.png)."},
         "quality": _QUALITY, "overrides": _OVERRIDES, "timeout_s": _TIMEOUT}}},
    {"name": "setpiece_check", "fn": tool_check, "title": "QA an existing render",
     "description": "Re-run Setpiece's image QA on a render that already exists (framing/fill, cut-off subject, exposure, clipping, focus, noise, separation from background). "
                    "Use it after setpiece_post, or on a render made earlier, to get issues with concrete `fix` hints. Returns JSON: qa {ok, score, issues, metrics}. "
                    "~1 s when the render's AOVs are still on disk, otherwise it re-traces the scene first (about the original render time).",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["image_or_prefix"], "properties": {
         "image_or_prefix": {"type": "string", "description": "The PNG path from a render result (its .core.json must sit next to it), or that result's `core_scene` path."},
         "verbose": {"type": "boolean", "description": "Include every QA metric, not only the key ones."},
         "intent": {"type": "object", "additionalProperties": True, "description": "Optional QA intent overrides (advanced; see setpiece_spec('qa'))."},
         "timeout_s": _TIMEOUT}}},
    {"name": "setpiece_post", "fn": tool_post, "title": "Re-grade a render without re-tracing",
     "description": "Change exposure, tone mapping, contrast, saturation, white balance, bloom, vignette or the whole look of an existing render from its saved AOV buffers, "
                    "without tracing again. Use it instead of re-rendering whenever only the grade should change. Returns JSON text (new image path, the post block used) + "
                    "the new image as a PNG preview. ~0.2-2 s. The server keeps AOVs for the 3 most recent renders; for older ones it transparently re-traces "
                    "(original render time) and says so (`retraced`).",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["core_scene", "post_overrides"], "properties": {
         "core_scene": {"type": "string", "description": "The `core_scene` path from a setpiece_render / setpiece_quick result (or that render's PNG path)."},
         "post_overrides": {"type": "object", "additionalProperties": True,
                            "description": "Post keys to change, e.g. {\"exposure\": 0.7, \"contrast\": 1.1, \"saturation\": 0.9, \"temperature\": 5200}; "
                                           "{\"look\": \"<name>\"} swaps the whole grade for a look preset first; a null value removes a key. Keys: setpiece_spec('post')."},
         "output": {"type": "string", "description": "File name for the new PNG inside SETPIECE_OUT (default: <source>_post_<time>.png)."},
         "timeout_s": _TIMEOUT}}},
    {"name": "setpiece_materials", "fn": tool_materials, "title": "Search material presets",
     "description": "Search the material library (metals, woods, polymers, glass, organic, optics...) by words; all words must match the name, doc or tags. Use it to pick preset "
                    "names for a scene's `materials` mapping. Returns JSON {count, materials {name: {doc, tags}}}; parameters are included when <= 3 match or params=true. "
                    "No query lists everything (large). Instant.",
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "query": {"type": "string", "description": "Words to match, e.g. 'brushed aluminium', 'walnut', 'glass'."},
         "params": {"type": "boolean", "description": "Include each preset's full parameter block."}}}},
    {"name": "setpiece_presets", "fn": tool_presets, "title": "List presets of one kind",
     "description": "List the valid preset names of one kind with a one-line description each: shots (camera + default set), stages (backdrops), rigs (lighting), "
                    "envs (environments), looks (colour grades), effects (particles/volumes), sets (complete sets, when installed). Use it before choosing a name for "
                    "setpiece_quick / a scene. Returns JSON {presets {name: doc}}. Instant.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["kind"], "properties": {
         "kind": {"type": "string", "enum": PRESET_KINDS},
         "query": {"type": "string", "description": "Optional words to filter names and descriptions."}}}},
    {"name": "setpiece_sheet", "fn": tool_sheet, "title": "Contact sheet of several images",
     "description": "Combine several existing PNGs into one labelled, numbered contact sheet so that many renders can be compared in a single image. "
                    "Returns JSON (sheet path, grid, cells) + the sheet as a PNG preview. <1 s.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["images"], "properties": {
         "images": {"type": "array", "minItems": 1, "items": {"type": "string"}, "description": "PNG paths."},
         "labels": {"type": "array", "items": {"type": "string"}, "description": "One label per image (default: file names)."},
         "cols": {"type": "integer", "minimum": 1, "description": "Columns (default: square-ish grid)."},
         "cell": {"type": "integer", "minimum": 32, "description": "Cell width in pixels (default: up to 640)."},
         "output": {"type": "string", "description": "File name for the sheet inside SETPIECE_OUT."}}}},
    {"name": "setpiece_turntable", "fn": tool_turntable, "title": "Turntable animation",
     "description": "Render a 360-degree spin of the subject under a fixed camera and lights and encode it as an mp4 (needs ffmpeg; without it the PNG frames are kept). "
                    "Returns JSON (video path, frames_dir, timings) + a contact sheet of 6 evenly spaced frames as a PNG preview. "
                    "Cost = frames x one render: 24 draft frames at 480 px take roughly 1-4 min; start with frames=12, quality='preview'.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["scene"], "properties": {
         "scene": {"type": ["object", "string"], "description": "Scene object, scene file path, or a .glb path."},
         "frames": {"type": "integer", "minimum": 2, "maximum": 720, "description": "Frames in the full turn (default 24)."},
         "fps": {"type": "integer", "minimum": 1, "maximum": 120, "description": "Playback rate (default 24)."},
         "quality": _QUALITY, "overrides": _OVERRIDES,
         "output": {"type": "string", "description": "File name inside SETPIECE_OUT, .mp4 or .gif."},
         "timeout_s": {"type": "number", "exclusiveMinimum": 0, "description": "Abort after this many seconds (default 3600)."}}}},
]
TOOL_INDEX = {t["name"]: t for t in TOOLS}


def tool_definitions():
    """The tools as sent to clients (the spec topic list is filled in from setpiece.spec, which other modules extend)."""
    try:
        from . import spec as SP
        topics = ", ".join(SP.TOPICS)
    except Exception:
        topics = "overview, scene, shots, stages, lighting, environments, materials, procs, effects, looks, post, quality, qa, core"
    return [dict({k: v for k, v in t.items() if k != "fn"}, description=t["description"].replace("{topics}", topics)) for t in TOOLS]

_JSON_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "number": (int, float), "integer": int, "null": type(None)}


def _validate(args, schema, where="arguments"):
    """Small JSON-Schema subset check (type, required, enum, additionalProperties, items, min/max). -> error text or None"""
    props = schema.get("properties", {})
    for r in schema.get("required", []):
        if r not in args or args[r] is None:
            return "missing required argument '%s'" % r
    for k, v in args.items():
        if k not in props:
            if schema.get("additionalProperties") is False:
                close = difflib.get_close_matches(k, list(props), n=1, cutoff=0.5)
                return "unknown argument '%s'%s; valid: %s" % (k, " (did you mean '%s'?)" % close[0] if close else "", ", ".join(props))
            continue
        if v is None and k not in schema.get("required", []):
            continue
        err = _check_value(v, props[k], "'%s'" % k)
        if err:
            return err
    return None


def _check_value(v, sch, name):
    types = sch.get("type")
    if types:
        types = types if isinstance(types, list) else [types]
        ok = False
        for t in types:
            py = _JSON_TYPES.get(t)
            if py and isinstance(v, py) and not (isinstance(v, bool) and t in ("number", "integer")):
                ok = True
            if t == "integer" and isinstance(v, float) and v == int(v):
                ok = True
        if not ok:
            return "argument %s must be of type %s, got %s" % (name, " or ".join(types), type(v).__name__)
    if "enum" in sch and v not in sch["enum"]:
        close = difflib.get_close_matches(str(v), [str(e) for e in sch["enum"]], n=1, cutoff=0.5)
        return "argument %s must be one of %s, got %r%s" % (name, ", ".join(map(str, sch["enum"])), v, " (did you mean '%s'?)" % close[0] if close else "")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in sch and v < sch["minimum"]:
            return "argument %s must be >= %s, got %s" % (name, sch["minimum"], v)
        if "maximum" in sch and v > sch["maximum"]:
            return "argument %s must be <= %s, got %s" % (name, sch["maximum"], v)
        if "exclusiveMinimum" in sch and v <= sch["exclusiveMinimum"]:
            return "argument %s must be > %s, got %s" % (name, sch["exclusiveMinimum"], v)
    if isinstance(v, list):
        if len(v) < sch.get("minItems", 0):
            return "argument %s needs at least %d item(s)" % (name, sch["minItems"])
        if isinstance(sch.get("items"), dict):
            for i, it in enumerate(v):
                err = _check_value(it, sch["items"], "%s[%d]" % (name.strip("'"), i))
                if err:
                    return err
    return None


def call_tool(name, args, ctx):
    """-> MCP CallToolResult. Never raises for tool-level problems."""
    tool = TOOL_INDEX[name]
    try:
        err = _validate(args, tool["inputSchema"])
        if err:
            raise ToolError(err, code="bad_arguments", tool=name)
        content = tool["fn"](args, ctx)
        return {"content": content, "isError": False}
    except ToolError as e:
        return {"content": [_text({"ok": False, "error": e.payload})], "isError": True}
    except Exception as e:   # a tool bug or a bad value deep inside setpiece: report it, keep serving
        payload = {"message": "%s: %s" % (type(e).__name__, e)}
        try:
            from . import scene as SC, core
            if isinstance(e, SC.SpecError):
                payload = dict(e.payload)
            elif isinstance(e, core.CoreError):
                payload = {"code": "core_error", "message": str(e), "fix": "run `python3 -m setpiece doctor`"}
            else:
                import traceback
                _log(traceback.format_exc())
        except Exception:
            pass
        return {"content": [_text({"ok": False, "error": payload})], "isError": True}


# ------------------------------------------------------------------------------------------------ resources
def _docs_dir():
    for d in (os.path.join(ROOT, "docs"), os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs")):
        if os.path.isdir(d):
            return d
    return None


def _doc_files():
    d = _docs_dir()
    return sorted(f for f in os.listdir(d) if f.endswith(".md")) if d else []


def list_resources():
    from . import spec as SP
    out = [{"uri": "setpiece://spec/%s" % t, "name": "spec/%s" % t, "title": "Setpiece spec: %s" % t, "mimeType": "text/plain",
            "description": "Built-in documentation topic '%s' (same text as the setpiece_spec tool)." % t} for t in SP.TOPICS]
    d = _docs_dir()
    for f in _doc_files():
        first = ""
        try:
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                first = fh.readline().strip().lstrip("# ").strip()
        except OSError:
            pass
        out.append({"uri": "setpiece://docs/%s" % f, "name": "docs/%s" % f, "title": first or f, "mimeType": "text/markdown",
                    "description": first or f, "size": os.path.getsize(os.path.join(d, f))})
    return out


def read_resource(uri):
    from . import spec as SP
    uri = str(uri)
    if uri.startswith("setpiece://spec/"):
        topic = uri[len("setpiece://spec/"):].strip("/") or "overview"
        parts = topic.split("/", 1)
        if parts[0] not in SP.TOPICS and parts[0] != "all":
            raise RpcError(-32002, "Resource not found: %s (topics: %s)" % (uri, ", ".join(SP.TOPICS)), {"uri": uri})
        return [{"uri": uri, "mimeType": "text/plain", "text": SP.text(parts[0], parts[1] if len(parts) > 1 else None).rstrip() + "\n"}]
    if uri.startswith("setpiece://docs/"):
        name = uri[len("setpiece://docs/"):]
        files = _doc_files()
        if name not in files and name + ".md" in files:
            name += ".md"
        if name not in files:   # only names from the listing: no path traversal
            raise RpcError(-32002, "Resource not found: %s (docs: %s)" % (uri, ", ".join(files)), {"uri": uri})
        with open(os.path.join(_docs_dir(), name), encoding="utf-8") as f:
            return [{"uri": uri, "mimeType": "text/markdown", "text": f.read()}]
    raise RpcError(-32002, "Resource not found: %s (schemes: setpiece://spec/<topic>, setpiece://docs/<file>)" % uri, {"uri": uri})


# ------------------------------------------------------------------------------------------------ protocol
def _send(msg):
    data = (json.dumps(msg, separators=(",", ":"), default=str) + "\n").encode("utf-8")
    with _out_lock:
        try:
            _proto_out.write(data)
            _proto_out.flush()
        except (OSError, ValueError):
            pass


def handle_request(method, params, ctx):
    if method == "initialize":
        want = params.get("protocolVersion")
        _state["initialized"] = True
        return {"protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {}, "resources": {}}, "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": tool_definitions()}
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or name not in TOOL_INDEX:
            close = difflib.get_close_matches(str(name), list(TOOL_INDEX), n=1, cutoff=0.4)
            raise RpcError(-32602, "Unknown tool: %s%s" % (name, " (did you mean %s?)" % close[0] if close else ""), {"tools": list(TOOL_INDEX)})
        args = params.get("arguments")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise RpcError(-32602, "tools/call params.arguments must be an object")
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        return call_tool(name, args, dict(ctx, progress=meta.get("progressToken")))
    if method == "resources/list":
        return {"resources": list_resources()}
    if method == "resources/templates/list":
        return {"resourceTemplates": [
            {"uriTemplate": "setpiece://spec/{topic}", "name": "spec", "title": "Setpiece spec topic", "mimeType": "text/plain", "description": "Built-in documentation by topic."},
            {"uriTemplate": "setpiece://docs/{file}", "name": "docs", "title": "Setpiece docs file", "mimeType": "text/markdown", "description": "A Markdown file from docs/."}]}
    if method == "resources/read":
        if not isinstance(params.get("uri"), str):
            raise RpcError(-32602, "resources/read needs params.uri (string)")
        return {"contents": read_resource(params["uri"])}
    raise RpcError(-32601, "Method not found: %s" % method)


def handle_message(msg):
    """One decoded JSON-RPC message -> response dict, or None for notifications / responses."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None, "error": {"code": -32600, "message": "Invalid Request: expected a JSON-RPC 2.0 object"}}
    method, mid = msg.get("method"), msg.get("id")
    if method is None:
        return None                                   # a response to something we never asked: ignore
    is_request = "id" in msg and mid is not None
    if not isinstance(method, str) or ("id" in msg and not isinstance(mid, (str, int, float, type(None)))):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    if not is_request:
        return None                                   # notifications (initialized, cancelled, ...) never get a reply
    params = msg.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "Invalid params: expected an object"}}
    try:
        return {"jsonrpc": "2.0", "id": mid, "result": handle_request(method, params, {"id": mid})}
    except RpcError as e:
        err = {"code": e.code, "message": e.message}
        if e.data is not None:
            err["data"] = e.data
        return {"jsonrpc": "2.0", "id": mid, "error": err}
    except Exception as e:
        import traceback
        _log(traceback.format_exc())
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": "Internal error: %s: %s" % (type(e).__name__, e)}}


def _reader(stdin, q):
    """Reader thread: decode lines, note cancellations immediately (so an in-flight render can be killed), queue the rest."""
    while True:
        try:
            line = stdin.readline()
        except (OSError, ValueError):
            line = b""
        if not line:
            q.put(None)
            return
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            q.put(("error", {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error: %s" % e}}))
            continue
        for m in (msg if isinstance(msg, list) else [msg]):
            if isinstance(m, dict) and m.get("method") == "notifications/cancelled" and isinstance(m.get("params"), dict):
                _state["cancelled"].add(m["params"].get("requestId"))
        q.put(("msg", msg))


def serve(stdin=None):
    """Serve MCP on stdio until stdin closes."""
    global _proto_out
    # Reserve the real stdout for protocol messages: point fd 1 (and sys.stdout) at stderr so that neither a stray print
    # nor a child process can ever write into the protocol stream.
    sys.stdout.flush()
    proto_fd = os.dup(1)
    os.dup2(2, 1)
    _proto_out = os.fdopen(proto_fd, "wb", buffering=0)
    sys.stdout = sys.stderr
    stdin = stdin or sys.stdin.buffer
    q = queue.Queue()
    threading.Thread(target=_reader, args=(stdin, q), daemon=True).start()
    try:
        # keep Setpiece's model-info cache inside the output directory too, unless the user chose a place for it
        os.environ.setdefault("SETPIECE_CACHE", os.path.join(out_dir(), ".cache"))
    except OSError as e:
        _log("cannot create the output directory: %s" % e)
    _log("serving on stdio (protocol %s), output dir %s" % (PROTOCOLS[0], os.environ.get("SETPIECE_OUT") or "./setpiece_out"))
    while True:
        item = q.get()
        if item is None:
            break
        kind, msg = item
        if kind == "error":
            _send(msg)
            continue
        if isinstance(msg, list):                      # JSON-RPC batch (allowed by protocol 2025-03-26)
            if not msg:
                _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: empty batch"}})
                continue
            replies = [r for r in (handle_message(m) for m in msg) if r is not None]
            if replies:
                _send(replies)
        else:
            reply = handle_message(msg)
            mid = msg.get("id") if isinstance(msg, dict) else None
            if reply is not None and (mid is None or mid not in _state["cancelled"]):
                _send(reply)                           # a cancelled request gets no response (MCP cancellation rule)
            _state["cancelled"].discard(mid)
    _state["closing"] = True
    p = _state.get("current")
    if p is not None:
        _kill(p)
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--worker" in argv:
        return _worker_main()
    if "--help" in argv or "-h" in argv:
        sys.stdout.write(__doc__ + "\n")
        return 0
    if "--list-tools" in argv:
        sys.stdout.write(json.dumps(tool_definitions(), indent=1) + "\n")
        return 0
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, lambda *_: (_state.__setitem__("closing", True), _kill(_state["current"]) if _state.get("current") else None, os._exit(0)))
        except (ValueError, OSError):
            pass
    return serve()


if __name__ == "__main__":
    sys.exit(main())
